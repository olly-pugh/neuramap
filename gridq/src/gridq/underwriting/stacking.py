"""Stacking exclusivity, enforced in the solver for `underwriting_basis_v1` (WP-SIZE-03).

`gridq.underwriting.stacking_table` says, per pair of sales, whether the same MW may serve both
(co-delivery), distinct MW may serve both at once (splitting), the two may only take turns
(jumping), or the unit may hold only one (exclusive). This module turns that answer into dispatch
constraints for one site at one candidate power, so **no MW is sold twice in any period**
(D-NEW-SIZE03-3 to D-NEW-SIZE03-5):

- **Calendar cells.** The year is cut into cells of month x day-of-week x time segment, where the
  segment boundaries are midnight and every local-flexibility award window's start and end. A
  cell's *signature* is the set of awards active in it. Every rule below is a function of the
  signature, so cells that share one are allocated together and compressed back into
  `AvailabilityWindow` rows.
- **Who holds what.** Sales are allocated in `stacking_table.PRIORITY` order. A sale is *blocked*
  in a cell when a higher-priority sale present there may only jump with it (time-exclusive) or is
  exclusive with it on the unit. Otherwise it holds ``min(claim, envelope - MW already held by
  the sales it splits with)``. A sale that co-delivers needs no room of its own.
- **What reaches the solver.** A held sale becomes a ``stacking_hold_up`` / ``stacking_hold_down``
  descriptor (library 1.2.0: summed into the reserve rows, so the dispatch cannot spend the held
  MW). A barred sale becomes a ``sale_bar`` descriptor (the DFS price is zeroed, wholesale export
  is fixed at zero, through the windows).
- **What reaches the money.** `StackingEnforcer` records every allocation it hands out at a
  candidate power, and `UnderwritingEngine` scales each held sale's GBP by the share of its claim
  the dispatch actually held (D-NEW-SIZE03-6).

Which sales are present (D-NEW-SIZE03-4): local flexibility wherever the site declares an award
(the award's windows are a contract whether or not the basis admits its GBP); the Balancing
Mechanism, frequency response and the Demand Flexibility Service only where the evidence gate
admits them; wholesale export always, because the export overlay always runs. A sale the basis
does not admit never shapes the dispatch: DFS outside the floor is barred all year.

What is not modelled here, and is stated on every allocation: the held MW's stored-energy
sustainability (`value_stack.capacity_budget` keeps that at valuation, WP-SIZE-06), whether a
downward hold can be absorbed under the import connection (WP-SIZE-09), and the direction of a
local-flexibility award (held up only, as compiled; a data ask).

Every id this module emits is a function of the site alone, never of the candidate, so the seam's
per-candidate re-resolution (`dispatch.candidate_dispatch_constraints`, which replaces only ids
already present) always finds the slot: a hold that rounds to zero at a candidate keeps its id and
carries no payload.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from typing import TYPE_CHECKING, Final

import numpy as np
import pandas as pd

from gridq.assumptions import AssumptionLibrary
from gridq.schemas import AvailabilityCommitment, AvailabilityWindow, MarketStream, SiteModel
from gridq.underwriting.stacking_table import (
    DIRECTIONS,
    PRIORITY,
    STACKING_TABLE_HASH,
    STACKING_TABLE_VERSION,
    Relation,
    pair_rule,
)
from gridq.value_stack.interface import DispatchConstraintDescriptor

if TYPE_CHECKING:
    from gridq.underwriting.gate import UnderwritingGate

__all__ = [
    "CONFIRMED_BY",
    "HELD_STREAMS",
    "LIMITATIONS",
    "Allocation",
    "StackingEnforcer",
    "StreamAllocation",
    "allocate",
    "audit_schedule",
]

#: The sales that hold MW continuously when admitted, so the allocator reserves for them.
HELD_STREAMS: Final = (MarketStream.ANCILLARY_DC_DM_DR, MarketStream.BALANCING_MECHANISM)

CONFIRMED_BY: Final = "engine:stacking_allocator (WP-SIZE-03)"
_BASIS: Final = (
    f"stacking_rules_table {STACKING_TABLE_VERSION} ({STACKING_TABLE_HASH}); not a counterparty "
    "commitment: the MW this sale may hold once the stacking rules are applied"
)
_DAY_S: Final = 86_400
_EPS_KW: Final = 1e-6

LIMITATIONS: Final = (
    "Not modelled by the stacking allocator: (1) the held MW's stored-energy sustainability (the "
    "valuation-side budget keeps it, WP-SIZE-06); (2) whether a downward hold can be absorbed "
    "under the import connection (WP-SIZE-09); (3) the direction of a local-flexibility award, "
    "held as upward response as compiled (DATA ASK to the DNO)."
)


# ---------------------------------------------------------------------- the calendar


@dataclass(frozen=True, order=True)
class _Cell:
    month: int
    dow: int
    start_s: int
    end_s: int


def _seconds(t: time, *, end: bool) -> int:
    s = t.hour * 3600 + t.minute * 60 + t.second
    return _DAY_S if (end and s == 0) else s


def _covers(w: AvailabilityWindow, month: int, dow: int, start_s: int, end_s: int) -> bool:
    if w.months is not None and month not in w.months:
        return False
    if w.days_of_week is not None and dow not in w.days_of_week:
        return False
    return _seconds(w.start_time, end=False) <= start_s and end_s <= _seconds(w.end_time, end=True)


def _lf_awards(site: SiteModel) -> list[AvailabilityCommitment]:
    return [
        a
        for a in (getattr(site, "local_flex_awards", None) or [])
        if a.stream == MarketStream.LOCAL_FLEX_PICLO
    ]


def _cells(awards: Sequence[AvailabilityCommitment]) -> dict[tuple[str, ...], list[_Cell]]:
    """Every calendar cell, grouped by the sorted ids of the awards active in it."""
    bounds = {0, _DAY_S}
    for a in awards:
        for w in a.windows:
            bounds.add(_seconds(w.start_time, end=False))
            bounds.add(_seconds(w.end_time, end=True))
    edges = sorted(bounds)
    groups: dict[tuple[str, ...], list[_Cell]] = defaultdict(list)
    for month in range(1, 13):
        for dow in range(7):
            for lo, hi in zip(edges, edges[1:], strict=False):
                sig = tuple(
                    sorted(
                        {
                            a.commitment_id
                            for a in awards
                            if any(_covers(w, month, dow, lo, hi) for w in a.windows)
                        }
                    )
                )
                groups[sig].append(_Cell(month, dow, lo, hi))
    return dict(groups)


def _time_of(s: int) -> time:
    return time(0, 0) if s >= _DAY_S else time(s // 3600, (s % 3600) // 60, s % 60)


def compress(cells: Iterable[_Cell]) -> list[AvailabilityWindow]:
    """The fewest-rows deterministic window list covering exactly ``cells``."""
    by_day: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for c in sorted(set(cells)):
        by_day[(c.month, c.dow)].append((c.start_s, c.end_s))
    runs: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
    for day, spans in by_day.items():
        spans.sort()
        lo, hi = spans[0]
        for s, e in spans[1:]:
            if s == hi:
                hi = e
            else:
                runs[(lo, hi)].add(day)
                lo, hi = s, e
        runs[(lo, hi)].add(day)
    windows: list[AvailabilityWindow] = []
    for (lo, hi), days in sorted(runs.items()):
        months_by_dows: dict[tuple[int, ...], list[int]] = defaultdict(list)
        dows_by_month: dict[int, set[int]] = defaultdict(set)
        for m, d in days:
            dows_by_month[m].add(d)
        for m, ds in sorted(dows_by_month.items()):
            months_by_dows[tuple(sorted(ds))].append(m)
        for dows, months in sorted(months_by_dows.items()):
            windows.append(
                AvailabilityWindow(
                    months=None if len(months) == 12 else sorted(months),
                    days_of_week=None if len(dows) == 7 else list(dows),
                    start_time=_time_of(lo),
                    end_time=_time_of(hi),
                )
            )
    return windows


def _day_weights(site: SiteModel) -> dict[tuple[int, int], int]:
    """Days per (month, day-of-week) in the site's metered period (the 2025 calendar if unknown)."""
    ld = site.load_data
    start = getattr(ld, "start_date", None)
    end = getattr(ld, "end_date", None)
    if start is None or end is None or end < start:
        start, end = date(2025, 1, 1), date(2025, 12, 31)
    out: dict[tuple[int, int], int] = defaultdict(int)
    d = start
    while d <= end:
        out[(d.month, d.weekday())] += 1
        d += timedelta(days=1)
    return dict(out)


def _sigkey(sig: tuple[str, ...]) -> str:
    if not sig:
        return "base"
    return "lf_" + hashlib.sha256("|".join(sig).encode()).hexdigest()[:8]


# ---------------------------------------------------------------------- the allocation


@dataclass(frozen=True)
class StreamAllocation:
    """What one held sale may hold, per signature, and the share of its claim that is."""

    stream: MarketStream
    claim_kw: float
    #: signature key -> kW held there (0.0 where blocked or squeezed out).
    held_kw: dict[str, float]
    #: signature key -> the higher-priority sale that blocks it there, if any.
    blocked_by: dict[str, MarketStream]
    #: Calendar-weighted held / claimed; 0.0 when nothing is claimed.
    fraction: float
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Allocation:
    """One site's stacking allocation at one power: holds, bars and the arithmetic behind them."""

    site_id: str
    power_kw: float
    envelope_kw: float
    present: tuple[MarketStream, ...]
    streams: dict[MarketStream, StreamAllocation]
    #: stream -> the windows its sale is barred in.
    bars: dict[MarketStream, tuple[AvailabilityWindow, ...]]
    descriptors: tuple[DispatchConstraintDescriptor, ...]
    notes: tuple[str, ...] = field(default=())

    def statement(self, stream: MarketStream) -> str:
        """The arithmetic for one held sale, for the result's notes."""
        a = self.streams[stream]
        parts = [
            f"STACKING ALLOCATION (stacking_rules_table {STACKING_TABLE_VERSION}, "
            f"{STACKING_TABLE_HASH[:19]}...): {stream.value} claimed {a.claim_kw:,.3f} kW on a "
            f"{self.envelope_kw:,.3f} kW deliverable envelope at {self.power_kw:,.3f} kW."
        ]
        for key in sorted(a.held_kw):
            where = "outside every local-flex award window" if key == "base" else f"in {key}"
            blocker = a.blocked_by.get(key)
            if blocker is not None:
                rule = pair_rule(stream, blocker)
                parts.append(
                    f"{where}: 0 kW, because {blocker.value} holds there and the rules let the two "
                    f"only {rule.relation.value} ({', '.join(rule.source_ids)})."
                )
            else:
                parts.append(f"{where}: {a.held_kw[key]:,.3f} kW held.")
        parts.append(f"Calendar-weighted share of the claim held: {a.fraction:.4%}.")
        return " ".join([*parts, *a.notes])


def _claim_kw(
    site: SiteModel, stream: MarketStream, power_kw: float
) -> tuple[float, tuple[str, ...]]:
    """The kW the valuation would price for ``stream`` at ``power_kw``: the same volume it reads.

    `optimisation.valuation` prices BM and DC/DM/DR only on a consented agreed rate, and then on
    `gb_streams.sellable_volume_mw` at the D57 portfolio aggregate. Without a rate it prices GBP 0,
    so nothing is claimed. The sell-order whole-MW truncation is not applied: holding the
    untruncated capability can only hold more, never sell twice.
    """
    from gridq.sizing.deliverability import d57_portfolio_aggregate_mw
    from gridq.value_stack import gates
    from gridq.value_stack.gb_streams import sellable_volume_mw

    if not gates.stream_consented(site, stream) or gates.agreed_rate(site, stream) is None:
        return 0.0, (
            f"{stream.value}: no consented agreed rate, so the valuation prices GBP 0 and "
            "the allocator claims nothing.",
        )
    mw, _ = sellable_volume_mw(
        stream, unit_mw=power_kw / 1000.0, portfolio_mw=d57_portfolio_aggregate_mw()
    )
    if mw is None or mw <= 0:
        return 0.0, (f"{stream.value}: not offerable at {power_kw:,.3f} kW; nothing is claimed.",)
    return float(mw) * 1000.0, ()


def pre_candidate_power_kw(site: SiteModel) -> float | None:
    """The power the seam resolves at before a candidate exists: the sizing grid's floor.

    The same pre-candidate default as `gb_streams.clamped_local_flex_awards`, so the two
    reservations are sized against one figure.
    """
    from gridq.optimisation.two_stage import (
        connection_power_limit_kw,
        load_relevant_capacity_kw,
        power_search_floor_kw,
    )

    limit_kw = connection_power_limit_kw(site)
    peak_kw = getattr(site.load_data, "max_import_kw", None)
    positives = [float(v) for v in (limit_kw, peak_kw) if v is not None and float(v) > 0]
    if not positives:
        return None
    floor = power_search_floor_kw(load_relevant_capacity_kw(site, min(positives)))
    return floor if floor > 0 else min(positives)


def _aux_kw(assumptions: AssumptionLibrary, power_kw: float) -> float:
    from gridq.optimisation._assumptions import maybe, numeric

    frac = numeric(maybe(assumptions, "battery_opex", "parasitic_load_fraction_of_power"))
    return float(frac) * power_kw if frac is not None and frac > 0 else 0.0


def allocate(
    site: SiteModel,
    assumptions: AssumptionLibrary,
    admitted: Iterable[MarketStream],
    *,
    power_kw: float | None,
) -> Allocation:
    """The stacking allocation for ``site`` at ``power_kw`` (``None``: the pre-candidate default).

    ``admitted`` is the set of streams the evidence gate admits. Pure: same inputs, same output.
    """
    admitted_set = set(admitted)
    awards = _lf_awards(site)
    present: list[MarketStream] = []
    if awards:
        present.append(MarketStream.LOCAL_FLEX_PICLO)
    for s in (*HELD_STREAMS, MarketStream.DFS):
        if s in admitted_set:
            present.append(s)
    present.append(MarketStream.WHOLESALE_P415)
    present.sort(key=PRIORITY.index)

    notes: list[str] = [LIMITATIONS]
    resolved = power_kw if power_kw is not None and power_kw > 0 else pre_candidate_power_kw(site)
    p = float(resolved) if resolved is not None else 0.0
    if resolved is None:
        notes.append(
            "No candidate power and no connection or peak import to take the pre-candidate floor "
            "from: holds and sale bars carry no payload until a candidate exists."
        )
    envelope = max(0.0, p - _aux_kw(assumptions, p))
    groups = _cells(awards)
    weights = _day_weights(site)

    def weight(cells: Iterable[_Cell]) -> float:
        return float(sum(weights.get((c.month, c.dow), 0) * (c.end_s - c.start_s) for c in cells))

    total_w = weight(c for cells in groups.values() for c in cells)

    # Which sales are live in a signature. Local flex only where an award is active; every other
    # present sale is live everywhere it is not barred.
    def live(stream: MarketStream, sig: tuple[str, ...]) -> bool:
        if stream is MarketStream.LOCAL_FLEX_PICLO:
            return bool(sig)
        return stream in present

    # DFS: barred all year when the basis does not admit it, or when a present sale above it is
    # exclusive with it on the unit (structural: presence, never a candidate-dependent claim). A
    # declared award counts as present: its windows are a contract.
    dfs_barred_reason: str | None = None
    if MarketStream.DFS not in present:
        dfs_barred_reason = (
            "the basis does not admit the Demand Flexibility Service, so it may not shape the "
            "dispatch"
        )
    else:
        for higher in PRIORITY[: PRIORITY.index(MarketStream.DFS)]:
            if higher in present:
                if pair_rule(MarketStream.DFS, higher).relation is Relation.EXCLUSIVE:
                    dfs_barred_reason = (
                        f"{higher.value} holds this unit and the rules make the two exclusive "
                        f"({', '.join(pair_rule(MarketStream.DFS, higher).source_ids)})"
                    )
                    break
    dfs_live = dfs_barred_reason is None
    # An admitted DFS that may only take turns with local flexibility (D-NEW-SIZE03-8: NESO's DFS
    # Stacking List enables DFS x DSO co-delivery and splitting in the same direction only, and an
    # award's direction is unknown) is barred inside the award windows and live everywhere else.
    dfs_lf_cells: list[_Cell] = []
    if dfs_live and awards:
        if pair_rule(MarketStream.DFS, MarketStream.LOCAL_FLEX_PICLO).relation is Relation.JUMP:
            dfs_lf_cells = [c for sig, cells in groups.items() if sig for c in cells]

    def dfs_live_in(sig: tuple[str, ...]) -> bool:
        return dfs_live and not (sig and dfs_lf_cells)

    streams: dict[MarketStream, StreamAllocation] = {}
    held_in: dict[str, dict[MarketStream, float]] = defaultdict(dict)
    descriptors: list[DispatchConstraintDescriptor] = []
    for stream in PRIORITY:
        if stream not in HELD_STREAMS or stream not in present:
            continue
        claim, claim_notes = _claim_kw(site, stream, p) if p > 0 else (0.0, ())
        held: dict[str, float] = {}
        blocked: dict[str, MarketStream] = {}
        held_w = 0.0
        for sig, cells in sorted(groups.items()):
            key = _sigkey(sig)
            blocker = None
            room = envelope
            for higher in PRIORITY[: PRIORITY.index(stream)]:
                if higher is MarketStream.DFS and not dfs_live_in(sig):
                    continue
                if not live(higher, sig):
                    continue
                rel = pair_rule(stream, higher).relation
                if rel in (Relation.JUMP, Relation.EXCLUSIVE):
                    blocker = higher
                    break
                if rel is Relation.SPLIT:
                    room -= held_in[key].get(higher, 0.0)
            if blocker is not None:
                held[key] = 0.0
                blocked[key] = blocker
                continue
            h = max(0.0, min(claim, room))
            held[key] = h
            held_in[key][stream] = h
            held_w += h * weight(cells)
            directions = DIRECTIONS[stream] or frozenset()
            for direction in sorted(directions):
                descriptors.append(
                    DispatchConstraintDescriptor(
                        constraint_id=f"stacking_hold_{stream.value.lower()}_{direction}_{key}",
                        description=(
                            f"{stream.value} holds {h:,.3f} kW of {direction}ward response "
                            f"through these windows (WP-SIZE-03 stacking allocation)."
                        ),
                        kind=f"stacking_hold_{direction}",
                        parameter_source="gridq.underwriting.stacking (stacking_rules_table)",
                        parameters=(
                            AvailabilityCommitment(
                                commitment_id=f"stacking_hold_{stream.value.lower()}_{direction}_{key}",
                                stream=stream,
                                committed_power_kw=h,
                                windows=compress(cells),
                                confirmed_by=CONFIRMED_BY,
                                basis=_BASIS,
                            )
                            if h > _EPS_KW
                            else None
                        ),
                    )
                )
        fraction = held_w / (claim * total_w) if claim > 0 and total_w > 0 else 0.0
        streams[stream] = StreamAllocation(
            stream=stream,
            claim_kw=claim,
            held_kw=held,
            blocked_by=blocked,
            fraction=min(1.0, fraction),
            notes=claim_notes,
        )

    # Sale bars. DFS: all year when barred. Wholesale export: wherever a higher-priority sale it
    # may only jump with is live (local flex in its windows; DFS, whose events are not calendar
    # windows, all year).
    bars: dict[MarketStream, tuple[AvailabilityWindow, ...]] = {}
    all_year = (AvailabilityWindow(start_time=time(0, 0), end_time=time(0, 0)),)
    if not dfs_live:
        bars[MarketStream.DFS] = all_year
        notes.append(f"DFS SALE BARRED all year: {dfs_barred_reason}.")
    elif dfs_lf_cells:
        bars[MarketStream.DFS] = tuple(compress(dfs_lf_cells))
        lf_rule = pair_rule(MarketStream.DFS, MarketStream.LOCAL_FLEX_PICLO)
        notes.append(
            "DFS SALE BARRED inside the local-flex award windows: the rules let the two only "
            f"{lf_rule.relation.value} ({', '.join(lf_rule.source_ids)})."
        )
    wm_cells: list[_Cell] = []
    wm = MarketStream.WHOLESALE_P415
    for sig, cells in groups.items():
        for higher in PRIORITY[: PRIORITY.index(wm)]:
            if higher is MarketStream.DFS and not dfs_live_in(sig):
                continue
            if higher in HELD_STREAMS or not live(higher, sig):
                continue  # held sales split with wholesale: the reserve rows carry them
            if pair_rule(wm, higher).relation in (Relation.JUMP, Relation.EXCLUSIVE):
                wm_cells.extend(cells)
                break
    if wm_cells:
        bars[wm] = tuple(compress(wm_cells))
        notes.append(
            "WHOLESALE EXPORT BARRED in the windows of every sale it may only take turns with "
            f"({', '.join(pair_rule(wm, MarketStream.LOCAL_FLEX_PICLO).source_ids)})."
        )
    # A bar's slot is emitted at every power, so its id is candidate-independent; with no power to
    # state it carries no payload, and `sale_bar_mask` reads no payload-less bar.
    for stream, windows in sorted(bars.items(), key=lambda kv: kv[0].value):
        cid = f"stacking_sale_bar_{stream.value.lower()}"
        descriptors.append(
            DispatchConstraintDescriptor(
                constraint_id=cid,
                description=f"The stacking rules bar the {stream.value} sale in these windows.",
                kind="sale_bar",
                parameter_source="gridq.underwriting.stacking (stacking_rules_table)",
                parameters=(
                    AvailabilityCommitment(
                        commitment_id=cid,
                        stream=stream,
                        committed_power_kw=p,
                        windows=list(windows),
                        confirmed_by=CONFIRMED_BY,
                        basis=_BASIS,
                    )
                    if p > 0
                    else None
                ),
            )
        )
    return Allocation(
        site_id=site.site_id,
        power_kw=p,
        envelope_kw=envelope,
        present=tuple(present),
        streams=streams,
        bars=bars,
        descriptors=tuple(descriptors),
        notes=tuple(notes),
    )


# ---------------------------------------------------------------------- the enforcer


class StackingEnforcer:
    """Resolves and remembers allocations for one `UnderwritingEngine`.

    Every evidence-gated stream asks it for the stacking descriptors (the seam de-duplicates by id,
    so whichever stream is asked first supplies them all). An allocation handed out at a candidate
    power is recorded, so the post-pass prices exactly what the dispatch held.
    """

    def __init__(self, gate: UnderwritingGate) -> None:
        self._gate = gate
        self._cache: dict[tuple[str, float | None, str], Allocation] = {}
        self._handed_out: dict[tuple[str, float], Allocation] = {}

    def admitted(self, site: SiteModel) -> list[MarketStream]:
        return [s for s in (*HELD_STREAMS, MarketStream.DFS) if self._gate.verdict(s, site).admits]

    def allocation(
        self,
        site: SiteModel,
        assumptions: AssumptionLibrary,
        *,
        candidate_power_kw: float | None,
    ) -> Allocation:
        power = None if candidate_power_kw is None else round(float(candidate_power_kw), 6)
        key = (site.site_id, power, assumptions.metadata.version)
        found = self._cache.get(key)
        if found is None:
            found = allocate(site, assumptions, self.admitted(site), power_kw=power)
            self._cache[key] = found
        if power is not None:
            self._handed_out[(site.site_id, power)] = found
        return found

    def descriptors(
        self,
        site: SiteModel,
        assumptions: AssumptionLibrary,
        *,
        candidate_power_kw: float | None,
    ) -> list[DispatchConstraintDescriptor]:
        return list(
            self.allocation(site, assumptions, candidate_power_kw=candidate_power_kw).descriptors
        )

    def handed_out(self, site_id: str, power_kw: float | None) -> Allocation | None:
        """The allocation the dispatch at ``power_kw`` was built with; ``None`` if never asked."""
        if power_kw is None:
            return None
        return self._handed_out.get((site_id, round(float(power_kw), 6)))


# ---------------------------------------------------------------------- the independent oracle


def audit_schedule(
    allocation: Allocation,
    timestamps: pd.DatetimeIndex,
    *,
    charge_kw: np.ndarray,
    discharge_kw: np.ndarray,
    export_kw: np.ndarray | None = None,
    contracted_up_kw: np.ndarray | None = None,
    dfs_price: np.ndarray | None = None,
    lf_awards: Sequence[AvailabilityCommitment] = (),
    tol_kw: float = 1e-4,
) -> list[str]:
    """Every period in which some MW is sold twice, recomputed from the schedule (D-NEW-SIZE03-7).

    Independent of the compiler: it re-reads the allocation's windows and checks, per half-hour,

    - up: ``discharge + export - charge + contracted up kW + held up kW <= envelope``;
    - down: ``charge - discharge - export + held down kW <= envelope``;
    - no two sales the rules only let jump, or make exclusive, both hold MW at once, and no held
      sale holds MW inside a local-flex award window it may only take turns with;
    - a barred DFS half-hour pays no DFS price and a barred wholesale half-hour exports nothing.

    Returns one line per breach; an empty list is the acceptance criterion.
    """
    from gridq.constraint_library.commitments import commitment_mask

    n = len(timestamps)
    export = export_kw if export_kw is not None else np.zeros(n)
    held: dict[tuple[MarketStream, str], np.ndarray] = defaultdict(lambda: np.zeros(n))
    for d in allocation.descriptors:
        if d.parameters is None or not d.kind.startswith("stacking_hold_"):
            continue
        direction = d.kind.removeprefix("stacking_hold_")
        held[(d.parameters.stream, direction)] += np.where(
            commitment_mask(d.parameters, timestamps), d.parameters.committed_power_kw, 0.0
        )
    up_held = sum((v for (s, dr), v in held.items() if dr == "up"), np.zeros(n))
    down_held = sum((v for (s, dr), v in held.items() if dr == "down"), np.zeros(n))
    contracted = contracted_up_kw if contracted_up_kw is not None else np.zeros(n)
    env = allocation.envelope_kw
    breaches: list[str] = []
    up = discharge_kw + export - charge_kw + contracted + up_held
    for k in np.flatnonzero(up > env + tol_kw):
        breaches.append(f"{timestamps[k]}: up {up[k]:.4f} kW > envelope {env:.4f} kW")
    down = charge_kw - discharge_kw - export + down_held
    for k in np.flatnonzero(down > env + tol_kw):
        breaches.append(f"{timestamps[k]}: down {down[k]:.4f} kW > envelope {env:.4f} kW")
    holders = sorted({s for (s, _dr) in held})
    for i, a in enumerate(holders):
        for b in holders[i + 1 :]:
            if pair_rule(a, b).relation not in (Relation.JUMP, Relation.EXCLUSIVE):
                continue
            both = (held[(a, "up")] + held[(a, "down")] > tol_kw) & (
                held[(b, "up")] + held[(b, "down")] > tol_kw
            )
            for j in np.flatnonzero(both):
                breaches.append(f"{timestamps[j]}: {a.value} and {b.value} both hold MW")
    lf = MarketStream.LOCAL_FLEX_PICLO
    for award in lf_awards:
        in_window = commitment_mask(award, timestamps)
        for s in holders:
            if pair_rule(s, lf).relation not in (Relation.JUMP, Relation.EXCLUSIVE):
                continue
            both = in_window & (held[(s, "up")] + held[(s, "down")] > tol_kw)
            for j in np.flatnonzero(both):
                breaches.append(
                    f"{timestamps[j]}: {s.value} holds MW inside local-flex award "
                    f"{award.commitment_id}"
                )
    for stream, windows in allocation.bars.items():
        mask = commitment_mask(
            AvailabilityCommitment(
                commitment_id="audit", stream=stream, committed_power_kw=1.0, windows=list(windows)
            ),
            timestamps,
        )
        if stream is MarketStream.DFS and dfs_price is not None:
            for j in np.flatnonzero(mask & (dfs_price > 0)):
                breaches.append(f"{timestamps[j]}: DFS priced in a barred half-hour")
        if stream is MarketStream.WHOLESALE_P415:
            for j in np.flatnonzero(mask & (export > tol_kw)):
                breaches.append(f"{timestamps[j]}: {export[j]:.4f} kW exported while barred")
    return breaches
