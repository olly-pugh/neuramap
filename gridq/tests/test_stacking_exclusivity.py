"""WP-SIZE-03: `stacking_rules_table`, enforced in the solver for `underwriting_basis_v1`.

Acceptance (spec A5-03): **no MW is sold twice in any period**; **every rule cites its source**; the
study basis is unaffected (the golden tier, run separately, plus the byte-identity tests here).

Every site, award and evidence object below is a SYNTHETIC test fixture: no customer site data is
read (``data/sites`` is absent by design).
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from datetime import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from tests._milp_support import (
    multi_rate_site,
    ssen_awarded_site,
    synthetic_local_flex_award,
    write_hh_csv,
)
from tests.test_underwriting_basis_v1 import basis, bm_evidence, with_refs

import gridq.extensions as ext
from gridq.assumptions import load_assumptions
from gridq.constraint_library.commitments import commitment_mask, sale_bar_mask
from gridq.dispatch import DispatchProblem, dispatch_constraints_for
from gridq.optimisation.milp_solver import MilpDispatchSolver
from gridq.provenance.hashing import hash_json
from gridq.schemas import AvailabilityCommitment, MarketStream, SiteModel
from gridq.underwriting import stacking_table as t
from gridq.underwriting.engine import UnderwritingEngine
from gridq.underwriting.gate import UnderwritingGate, underwriting_registry
from gridq.underwriting.rules import RULE_TABLE_HASH, STACKING_RULES
from gridq.underwriting.sources import SOURCES
from gridq.underwriting.stacking import (
    HELD_STREAMS,
    _Cell,
    allocate,
    audit_schedule,
    compress,
)
from gridq.value_stack.registry import default_registry

BM = MarketStream.BALANCING_MECHANISM
DC = MarketStream.ANCILLARY_DC_DM_DR
DFS = MarketStream.DFS
CM = MarketStream.CAPACITY_MARKET
WM = MarketStream.WHOLESALE_P415
LF = MarketStream.LOCAL_FLEX_PICLO
R = t.Relation

LIB = load_assumptions("gb_v1_12")
POWER_KW = 200.0
ENERGY_KWH = 400.0

#: The installed tables' content hashes. A change to a rule is a NEW table version: bump
#: `STACKING_TABLE_VERSION`, re-pin here and record the decision. RULE_TABLE_HASH is WP-UW-01's and
#: WP-SIZE-03 must not move it.
STACKING_TABLE_HASH_PIN = "sha256:40ad61366ce17723e936f5dfe673960b45083abc0cd164fcfd332214c44b8435"
RULE_TABLE_HASH_PIN = "sha256:f81c34212efc39cc616985502179289675c77283982fdb73ab41b826fb73fa2f"


@pytest.fixture(scope="module", autouse=True)
def _registries_as_core_ships_them() -> Iterator[None]:
    """Building an `UnderwritingEngine` registers the plug-in; put the registries back after.

    Module-scoped (unlike `tests.test_underwriting_basis_v1`'s) because the solved MILP fixture is.
    """
    for registry in ext._ALL:
        registry._ensure_home()
    snapshots = [r._snapshot() for r in ext._ALL]
    loaded, discovered = dict(ext._loaded), ext._discovered
    try:
        yield
    finally:
        for registry, snapshot in zip(ext._ALL, snapshots, strict=True):
            registry._restore(snapshot)
        ext._loaded.clear()
        ext._loaded.update(loaded)
        ext._discovered = discovered


# ====================================================================== the table, and its sources


def test_the_table_is_hashed_and_pinned() -> None:
    assert t.STACKING_TABLE_HASH == hash_json(t.stacking_table_document())
    assert t.STACKING_TABLE_HASH == STACKING_TABLE_HASH_PIN, (
        "the stacking rules table changed: release it as a new STACKING_TABLE_VERSION"
    )
    assert t.STACKING_TABLE_VERSION == "1.0.0"


def test_the_underwriting_rule_table_is_untouched() -> None:
    assert RULE_TABLE_HASH == RULE_TABLE_HASH_PIN


@pytest.mark.parametrize(
    ("mode", "row", "column", "status"),
    [
        # Spot checks against FMR-RSR v3.0 as published (Tables 3 to 5), one per decisive cell.
        (t.Mode.JUMPING, t.SubMarket.BM, t.SubMarket.DFS, t.Status.N),
        (t.Mode.JUMPING, t.SubMarket.DFS, t.SubMarket.BM, t.Status.N),
        (t.Mode.JUMPING, t.SubMarket.BM, t.SubMarket.SA_OU_2_15, t.Status.Y),
        (t.Mode.JUMPING, t.SubMarket.OU, t.SubMarket.WM, t.Status.BLANK),
        (t.Mode.SPLITTING, t.SubMarket.DFS, t.SubMarket.CM, t.Status.Y),
        (t.Mode.SPLITTING, t.SubMarket.BM, t.SubMarket.SA_OU_2_15, t.Status.N),
        (t.Mode.SPLITTING, t.SubMarket.DFS, t.SubMarket.VA_OU_DA_WA, t.Status.Y_SD),
        (t.Mode.SPLITTING, t.SubMarket.WM, t.SubMarket.BM, t.Status.Y),
        (t.Mode.CO_DELIVERY, t.SubMarket.CM, t.SubMarket.BM, t.Status.Y),
        (t.Mode.CO_DELIVERY, t.SubMarket.BM, t.SubMarket.DC, t.Status.N),
        (t.Mode.CO_DELIVERY, t.SubMarket.DFS, t.SubMarket.SA_OU_DA_WA, t.Status.Y),
        (t.Mode.CO_DELIVERY, t.SubMarket.DFS, t.SubMarket.CM, t.Status.BLANK),
    ],
)
def test_the_transcription_matches_the_published_cells(
    mode: t.Mode, row: t.SubMarket, column: t.SubMarket, status: t.Status
) -> None:
    cell = t.fmr_cell(mode, row, column)
    assert cell.status is status
    assert cell.source_id in SOURCES


def test_every_diagonal_cell_is_not_applicable() -> None:
    for mode in t.Mode:
        for sub in t.SubMarket:
            assert t.fmr_cell(mode, sub, sub).status is t.Status.NA


def test_every_rule_cites_its_source_with_url_version_clause_and_retrieval() -> None:
    """ACCEPTANCE: each rule cites its source (URL, version, clause); each retrieval is hashed."""
    streams = list(t.STREAM_SUB_MARKETS)
    for a, b in itertools.combinations(streams, 2):
        rule = t.pair_rule(a, b)
        assert rule.cells and rule.source_ids
        for sid in rule.source_ids:
            src = SOURCES[sid]
            assert src.url.startswith("https://") and src.version and src.locator and src.quote
        for cell in rule.cells:
            assert cell.source_id in rule.source_ids
        for overlay in rule.overlays:
            assert set(overlay.source_ids) <= set(rule.source_ids)
    urls = {r.url for r in t.RETRIEVALS}
    for sid in t.stacking_table_document()["sources"]:
        assert sid["url"] in urls, f"{sid['source_id']} has no recorded retrieval"
    for r in t.RETRIEVALS:
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", r.sha256)
        assert r.retrieved_on.isoformat() == "2026-11-27" and r.method and r.version


def test_what_could_not_be_retrieved_is_an_ask_not_a_rule() -> None:
    """Data rule: Piclo's terms and the ENA Primacy Rules were not retrieved, so not invented."""
    asks = " ".join(t.UNKNOWN_ASKS)
    for who in ("Piclo", "ENA", "DNO", "Elexon"):
        assert f"DATA ASK ({who})" in asks
    assert all(sid not in SOURCES for sid in ("piclo_platform_terms", "ena_primacy_rules"))
    # A local-flex award's direction is unknown, so a same-direction-only permission never fires.
    assert t.DIRECTIONS[LF] is None


#: The relation every pair of GridQ sales resolves to (D-NEW-SIZE03-3).
EXPECTED: dict[frozenset[MarketStream], t.Relation] = {
    frozenset({CM, LF}): R.CO_DELIVER,
    frozenset({CM, DC}): R.CO_DELIVER,
    frozenset({CM, BM}): R.CO_DELIVER,
    frozenset({CM, DFS}): R.CO_DELIVER,  # FMR blank, NESO DFS Stacking List v.2 overlay (Y-SD)
    frozenset({CM, WM}): R.CO_DELIVER,
    frozenset({LF, DC}): R.JUMP,
    frozenset({LF, BM}): R.JUMP,
    # FMR Y, but NESO's DFS Stacking List v.2 says same direction only and an award's direction
    # is unknown, so the two may only take turns (D-NEW-SIZE03-8).
    frozenset({LF, DFS}): R.JUMP,
    frozenset({LF, WM}): R.JUMP,
    frozenset({DC, BM}): R.SPLIT,
    frozenset({DC, DFS}): R.EXCLUSIVE,
    frozenset({DC, WM}): R.SPLIT,
    frozenset({BM, DFS}): R.EXCLUSIVE,
    frozenset({BM, WM}): R.SPLIT,
    frozenset({DFS, WM}): R.JUMP,
}


def test_every_pair_resolves_to_its_decided_relation_in_both_orders() -> None:
    for pair, relation in EXPECTED.items():
        a, b = sorted(pair, key=str)
        assert t.pair_rule(a, b).relation is relation, (a, b)
        assert t.pair_rule(b, a).relation is relation, (b, a)


def _fmr_only(rule: t.PairRule, mode: t.Mode) -> t.Status:
    return min((c.status for c in rule.cells if c.mode is mode), key=lambda s: t._RANK[s])


def test_the_dfs_overlays_are_cited_and_state_neso_s_own_cell() -> None:
    """NESO's DFS Stacking List governs the DFS cells it states, looser or tighter.

    D-NEW-SIZE03-8."""
    cm = t.pair_rule(DFS, CM)
    assert cm.overlays and "neso_dfs_stacking_list_v2" in cm.source_ids
    assert _fmr_only(cm, t.Mode.CO_DELIVERY) is t.Status.BLANK  # loosened from a blank
    assert cm.of(t.Mode.CO_DELIVERY) is t.Status.Y_SD
    lf = t.pair_rule(DFS, LF)
    assert lf.overlays and "neso_dfs_stacking_list_v2" in lf.source_ids
    assert _fmr_only(lf, t.Mode.CO_DELIVERY) is t.Status.Y  # tightened from the FMR's Y
    assert lf.of(t.Mode.CO_DELIVERY) is t.Status.Y_SD
    assert any("co-delivery only in the same direction" in a for a in lf.data_asks)
    # The overlay is quoted in the source it cites: the DFS list's DSO and CM rows say Y-SD.
    assert "Co-delivery Y-SD" in SOURCES["neso_dfs_stacking_list_v2"].quote
    # Every overlay names a pair and mode the FMR transcription also states, so it is a
    # replacement on the record, never a cell invented where the FMR has none.
    for o in t.OVERLAYS:
        assert t.pair_rule(o.a, o.b).cells and o.status is not t.Status.BLANK


def test_a_blank_cell_that_decides_a_pair_carries_a_data_ask() -> None:
    assert any("blank" in a for a in t.pair_rule(LF, WM).data_asks)
    assert not t.pair_rule(DC, BM).data_asks  # decided by published Y cells


def test_the_table_agrees_with_every_d95_gate_rule() -> None:
    """The WP-UW-01 gate rules (D95) and the solver's table never disagree."""
    for rule in STACKING_RULES:
        relation = t.pair_rule(rule.subject, rule.partner).relation
        if rule.status == "exclusive":
            assert relation is R.EXCLUSIVE, rule.rule_id
        elif rule.status == "exclusive_until_answered":
            # FMR-RSR v3.0 answers D95's open ask: DFS and DC/DM/DR may neither jump nor split.
            assert relation is R.EXCLUSIVE, rule.rule_id
        elif rule.status == "permitted_same_direction":
            table = t.pair_rule(rule.subject, rule.partner)
            assert table.of(t.Mode.CO_DELIVERY) is t.Status.Y_SD, rule.rule_id
            known = (
                t.DIRECTIONS[rule.subject] is not None and t.DIRECTIONS[rule.partner] is not None
            )
            # Same direction known: co-deliver. A direction unknown: no looser than jumping,
            # with the direction asked for (never assumed).
            assert relation is (R.CO_DELIVER if known else R.JUMP), rule.rule_id
            assert known or table.data_asks, rule.rule_id
        else:
            assert relation in (R.CO_DELIVER, R.SPLIT), rule.rule_id


# ====================================================================== the allocator


def _site(tmp_path: Path, *, awarded: bool, consent: tuple[MarketStream, ...] = (BM,)) -> SiteModel:
    path = tmp_path / "hh.csv"
    rows, _ = write_hh_csv(path, days=7)
    site = ssen_awarded_site(path, rows=rows) if awarded else multi_rate_site(path, rows=rows)
    from gridq import schemas as s

    return site.model_copy(
        update={
            "stream_consents": tuple(
                s.RevenueStreamConsent(
                    stream=sid,
                    consented=True,
                    agreed_rate_gbp=10_000.0,
                    agreed_rate_unit=s.RateUnit.GBP_PER_MW_YEAR,
                )
                for sid in consent
            )
        }
    )


def test_no_award_one_held_sale_holds_the_envelope_all_year(tmp_path: Path) -> None:
    alloc = allocate(_site(tmp_path, awarded=False), LIB, [BM], power_kw=POWER_KW)
    bm = alloc.streams[BM]
    assert bm.claim_kw == pytest.approx(POWER_KW)
    assert bm.held_kw == {"base": pytest.approx(alloc.envelope_kw)}
    assert bm.fraction == pytest.approx(alloc.envelope_kw / POWER_KW)
    holds = [d for d in alloc.descriptors if d.kind.startswith("stacking_hold_")]
    assert {d.kind for d in holds} == {"stacking_hold_up", "stacking_hold_down"}
    for d in holds:
        assert d.parameters is not None
        (w,) = d.parameters.windows
        assert (w.months, w.days_of_week, w.start_time, w.end_time) == (
            None,
            None,
            time(0, 0),
            time(0, 0),
        )


def test_a_held_sale_takes_turns_with_a_local_flex_award(tmp_path: Path) -> None:
    alloc = allocate(_site(tmp_path, awarded=True), LIB, [BM], power_kw=POWER_KW)
    bm = alloc.streams[BM]
    lf_key = next(k for k in bm.held_kw if k != "base")
    assert bm.held_kw[lf_key] == 0.0 and bm.blocked_by[lf_key] is LF
    assert bm.held_kw["base"] == pytest.approx(alloc.envelope_kw)
    # Only January is metered, so the share is January's: 2 of every 24 hours are the award's.
    assert bm.fraction == pytest.approx(alloc.envelope_kw / POWER_KW * 22 / 24)
    # The hold's windows are exactly the complement of the award's windows.
    idx = pd.date_range("2025-01-01", "2025-12-31 23:30", freq="30min")
    award = synthetic_local_flex_award()
    hold = next(d for d in alloc.descriptors if d.kind == "stacking_hold_up")
    assert hold.parameters is not None
    np.testing.assert_array_equal(
        commitment_mask(hold.parameters, idx), ~commitment_mask(award, idx)
    )
    # Wholesale export is barred in exactly the award's windows (LF x WM may only jump).
    bar = next(
        d for d in alloc.descriptors if d.constraint_id == "stacking_sale_bar_wholesale_p415"
    )
    assert bar.parameters is not None
    np.testing.assert_array_equal(commitment_mask(bar.parameters, idx), commitment_mask(award, idx))


def test_two_splitting_sales_share_the_envelope_in_priority_order(tmp_path: Path) -> None:
    site = _site(tmp_path, awarded=False, consent=(BM, DC))
    alloc = allocate(site, LIB, [BM, DC], power_kw=POWER_KW)
    dc, bm = alloc.streams[DC], alloc.streams[BM]
    assert dc.held_kw["base"] == pytest.approx(alloc.envelope_kw)  # DC ranks first
    assert bm.held_kw["base"] == 0.0 and bm.fraction == 0.0  # nothing left: never sold twice
    held = [d for d in alloc.descriptors if d.kind == "stacking_hold_up"]
    assert sum(d.parameters.committed_power_kw for d in held if d.parameters) <= alloc.envelope_kw


def test_dfs_outside_the_floor_never_shapes_the_dispatch(tmp_path: Path) -> None:
    alloc = allocate(_site(tmp_path, awarded=False), LIB, [], power_kw=POWER_KW)
    assert DFS in alloc.bars
    bar = next(d for d in alloc.descriptors if d.constraint_id == "stacking_sale_bar_dfs")
    idx = pd.date_range("2025-01-06", periods=336, freq="30min")
    mask = sale_bar_mask([bar], DFS, idx)
    assert mask is not None and mask.all()


def test_an_admitted_dfs_is_barred_by_an_exclusive_held_sale(tmp_path: Path) -> None:
    """Hypothetical (v1 never admits DFS): BM ranks above DFS and the two are exclusive."""
    site = _site(tmp_path, awarded=False)
    assert DFS in allocate(site, LIB, [BM, DFS], power_kw=POWER_KW).bars
    alone = allocate(site, LIB, [DFS], power_kw=POWER_KW)
    assert DFS not in alone.bars
    # DFS events are not calendar windows, so wholesale (jump-only with DFS) is barred all year.
    assert alone.bars[WM][0].months is None and alone.bars[WM][0].days_of_week is None


def test_an_admitted_dfs_takes_turns_with_a_local_flex_award(tmp_path: Path) -> None:
    """Hypothetical (v1 never admits DFS): DFS x LF may only jump, so DFS is barred exactly in the
    award's windows and live everywhere else (D-NEW-SIZE03-8)."""
    site = _site(tmp_path, awarded=True)
    alloc = allocate(site, LIB, [DFS], power_kw=POWER_KW)
    idx = pd.date_range("2025-01-01", "2025-12-31 23:30", freq="30min")
    bar = next(d for d in alloc.descriptors if d.constraint_id == "stacking_sale_bar_dfs")
    assert bar.parameters is not None
    in_award = commitment_mask(synthetic_local_flex_award(), idx)
    assert in_award.any() and not in_award.all()
    np.testing.assert_array_equal(commitment_mask(bar.parameters, idx), in_award)
    assert any(n.startswith("DFS SALE BARRED inside the local-flex") for n in alloc.notes)
    # With BM held as well, the BM x DFS exclusivity bars DFS all year instead.
    both = allocate(site, LIB, [BM, DFS], power_kw=POWER_KW)
    (w,) = both.bars[DFS]
    assert (w.months, w.days_of_week, w.start_time, w.end_time) == (None, None, time(0), time(0))


def test_ids_are_candidate_independent(tmp_path: Path) -> None:
    """The seam re-resolves only ids already present, so every power must emit the same ids."""
    site = _site(tmp_path, awarded=True, consent=(BM, DC))
    ids = {
        tuple(d.constraint_id for d in allocate(site, LIB, [BM, DC], power_kw=p).descriptors)
        for p in (None, 0.5, 50.0, 200.0, 2_000.0)
    }
    assert len(ids) == 1


def test_a_site_with_no_power_to_state_still_emits_every_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No limit and no peak: the pre-candidate list keeps every id, payload-less, so a candidate
    re-resolution has a slot to fill and a payload-less bar bars nothing."""
    import gridq.underwriting.stacking as stacking_mod

    site = _site(tmp_path, awarded=True, consent=(BM, DC))
    monkeypatch.setattr(stacking_mod, "pre_candidate_power_kw", lambda _site: None)
    empty = allocate(site, LIB, [BM, DC], power_kw=None)
    full = allocate(site, LIB, [BM, DC], power_kw=POWER_KW)
    assert [d.constraint_id for d in empty.descriptors] == [
        d.constraint_id for d in full.descriptors
    ]
    assert any(d.kind == "sale_bar" for d in empty.descriptors)
    assert all(d.parameters is None for d in empty.descriptors)
    idx = pd.date_range("2025-01-06", periods=48, freq="30min")
    assert all(sale_bar_mask(empty.descriptors, s, idx) is None for s in (DFS, WM))


def test_a_sale_without_a_consented_rate_claims_nothing(tmp_path: Path) -> None:
    alloc = allocate(_site(tmp_path, awarded=False, consent=()), LIB, [BM], power_kw=POWER_KW)
    assert alloc.streams[BM].claim_kw == 0.0
    holds = [d for d in alloc.descriptors if d.kind.startswith("stacking_hold_")]
    assert holds and all(d.parameters is None for d in holds)  # the slot stays, empty


def test_window_compression_round_trips() -> None:
    cells = [
        _Cell(m, d, s, e)
        for m in (1, 2, 12)
        for d in range(5)
        for s, e in ((0, 3600), (3600, 7200), (64_800, 86_400))
    ] + [_Cell(6, 6, 7200, 10_800)]
    windows = compress(cells)
    idx = pd.date_range("2025-01-01", "2025-12-31 23:30", freq="30min")
    got = commitment_mask(
        AvailabilityCommitment(commitment_id="x", stream=BM, committed_power_kw=1, windows=windows),
        idx,
    )
    secs = idx.hour * 3600 + idx.minute * 60
    want = np.zeros(len(idx), dtype=bool)
    for c in cells:
        want |= (
            (idx.month == c.month)
            & (idx.dayofweek == c.dow)
            & (secs >= c.start_s)
            & (secs < c.end_s)
        )
    np.testing.assert_array_equal(got, want)
    assert len(windows) == 3  # 00:00-02:00 and 18:00-24:00 on weekdays; the June Sunday


# ====================================================================== the wiring


def test_the_default_registry_carries_no_stacking_descriptor(tmp_path: Path) -> None:
    """The study basis is unaffected: without the plug-in nothing new reaches the seam."""
    site = _site(tmp_path, awarded=True)
    plain = dispatch_constraints_for(list(MarketStream), site, LIB, candidate_power_kw=POWER_KW)
    kinds = {d.kind for d in plain}
    assert not kinds & {"stacking_hold_up", "stacking_hold_down", "sale_bar"}
    idx = pd.date_range("2025-01-06", periods=336, freq="30min")
    assert sale_bar_mask(plain, DFS, idx) is None and sale_bar_mask(plain, WM, idx) is None
    gated = underwriting_registry(UnderwritingGate(basis()), default_registry())
    same = dispatch_constraints_for(
        list(MarketStream), site, LIB, registry=gated, candidate_power_kw=POWER_KW
    )
    assert [d.model_dump() for d in same] == [d.model_dump() for d in plain]


def test_the_engine_wires_the_enforcer_into_every_gated_stream(tmp_path: Path) -> None:
    eng = UnderwritingEngine(basis(), engine_factory=lambda reg: reg)  # type: ignore[arg-type,return-value]
    site = _site(tmp_path, awarded=True)
    got = dispatch_constraints_for(
        list(MarketStream), site, LIB, registry=eng.registry, candidate_power_kw=POWER_KW
    )
    assert "stacking_sale_bar_dfs" in {d.constraint_id for d in got}
    assert eng.stacking.handed_out(site.site_id, POWER_KW) is not None
    assert eng.stacking.handed_out(site.site_id, POWER_KW + 1) is None


# ====================================================================== ACCEPTANCE: the real MILP


def _solve_week(site: SiteModel, registry: object) -> tuple[object, list, list[str]]:
    """One 7-day MILP at the test power, its constraints resolved from ``registry``'s seam."""
    constraints = dispatch_constraints_for(
        list(MarketStream),
        site,
        LIB,
        registry=registry,  # type: ignore[arg-type]
        candidate_power_kw=POWER_KW,
    )
    solver = MilpDispatchSolver(registry=registry, seed=0)  # type: ignore[arg-type]
    res = solver.solve(
        DispatchProblem(
            site_model=site,
            assumptions=LIB,
            power_kw=POWER_KW,
            energy_kwh=ENERGY_KWH,
            duration_hours=ENERGY_KWH / POWER_KW,
            requested_streams=list(MarketStream),
            constraints=constraints,
        )
    )
    assert res.solver_status.value == "optimal", res.warnings
    return solver.last_schedule(), constraints, list(res.warnings)


@pytest.fixture(scope="module")
def solved(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, object]]:
    """A 7-day January SYNTHETIC site with a local-flex award and an evidenced, consented BM."""
    tmp = tmp_path_factory.mktemp("stacking_milp")
    site0 = _site(tmp, awarded=True)
    objs = bm_evidence(site_id=site0.site_id)
    site = with_refs(site0, objs)
    eng = UnderwritingEngine(basis(), objs)
    assert eng.gate.verdict(BM, site).admits and not eng.gate.verdict(DFS, site).admits
    _, idx = write_hh_csv(tmp / "idx.csv", days=7)

    sched, constraints, warnings = _solve_week(site, eng.registry)
    plain, plain_constraints, _ = _solve_week(site, default_registry())
    yield {
        "eng": eng,
        "objs": objs,
        "site": site,
        "idx": idx,
        "sched": sched,
        "constraints": constraints,
        "warnings": warnings,
        "plain": plain,
        "plain_constraints": plain_constraints,
    }


def _lf_up_kw(constraints: list, idx: pd.DatetimeIndex) -> np.ndarray:
    out = np.zeros(len(idx))
    for d in constraints:
        if d.kind == "availability_window" and d.parameters is not None:
            out += np.where(commitment_mask(d.parameters, idx), d.parameters.committed_power_kw, 0)
    return out


def _audit(
    solved: dict, sched_key: str, constraints_key: str, *, sched: object | None = None
) -> list[str]:
    eng: UnderwritingEngine = solved["eng"]  # type: ignore[assignment]
    site: SiteModel = solved["site"]  # type: ignore[assignment]
    idx: pd.DatetimeIndex = solved["idx"]  # type: ignore[assignment]
    schedule: Any = solved[sched_key] if sched is None else sched
    alloc = eng.stacking.handed_out(site.site_id, POWER_KW)
    assert alloc is not None
    return audit_schedule(
        alloc,
        idx,
        charge_kw=schedule.charge_kw,
        discharge_kw=schedule.discharge_kw,
        export_kw=schedule.export_kw,
        contracted_up_kw=_lf_up_kw(solved[constraints_key], idx),
        dfs_price=schedule.dfs_price_gbp_per_kwh,
        lf_awards=site.local_flex_awards or (),
    )


def test_acceptance_no_mw_is_sold_twice_in_any_period(solved: dict) -> None:
    """ACCEPTANCE (A5-03): the underwriting dispatch, audited independently per half-hour."""
    eng: UnderwritingEngine = solved["eng"]
    alloc = eng.stacking.handed_out(solved["site"].site_id, POWER_KW)
    assert alloc is not None
    assert alloc.streams[BM].held_kw["base"] > 0  # BM really holds MW: the audit is not vacuous
    assert _audit(solved, "sched", "constraints") == []


def test_the_oracle_catches_the_double_sale_the_default_dispatch_makes(solved: dict) -> None:
    """The same audit on the plain registry's dispatch finds MW sold twice: the oracle has teeth."""
    assert _audit(solved, "plain", "plain_constraints")


def test_the_underwriting_dispatch_pays_no_dfs_price(solved: dict) -> None:
    sched = solved["sched"]
    price = sched.dfs_price_gbp_per_kwh  # type: ignore[attr-defined]
    assert price is None or not np.any(price > 0)
    plain = solved["plain"].dfs_price_gbp_per_kwh  # type: ignore[attr-defined]
    assert plain is not None and np.any(plain > 0)  # the plain dispatch chases DFS: not vacuous
    assert any(w.startswith("DFS SALE BARRED") for w in solved["warnings"])


def test_the_export_overlay_exports_nothing_in_an_award_window(
    solved: dict, tmp_path: Path
) -> None:
    from tests.test_optimisation_export import _forecast

    from gridq.schemas import ConsentState, ConsentStatus

    site: SiteModel = solved["site"]  # type: ignore[assignment]
    idx: pd.DatetimeIndex = solved["idx"]  # type: ignore[assignment]
    exporting = site.model_copy(
        update={
            "consents": ConsentState(
                g98=ConsentStatus.APPROVED,
                g99=ConsentStatus.APPROVED,
                g100=ConsentStatus.APPROVED,
                export_mpan="1900000000000",
            )
        }
    )
    # No BM evidence here, so no hold squeezes export out: only the award's bar can stop it.
    eng = UnderwritingEngine(basis())
    constraints = dispatch_constraints_for(
        list(MarketStream),
        exporting,
        LIB,
        registry=eng.registry,
        candidate_power_kw=POWER_KW,
    )
    problem = DispatchProblem(
        site_model=exporting,
        assumptions=LIB,
        power_kw=POWER_KW,
        energy_kwh=ENERGY_KWH,
        duration_hours=ENERGY_KWH / POWER_KW,
        requested_streams=list(MarketStream),
        constraints=constraints,
    )
    overlay, warn = MilpDispatchSolver(registry=eng.registry).solve_with_export(
        problem, _forecast(idx, 500.0)
    )
    assert overlay is not None, warn
    assert overlay.export_kw is not None
    in_award = commitment_mask(synthetic_local_flex_award(), idx)
    assert in_award.any()
    assert not np.any(overlay.export_kw[in_award] > 1e-6)
    assert np.any(overlay.export_kw[~in_award] > 1e-6)  # export pays elsewhere: not vacuous
    assert any(w.startswith("WHOLESALE EXPORT BARRED") for w in warn)


def test_held_sales_are_the_only_streams_the_allocator_holds() -> None:
    assert set(HELD_STREAMS) == {BM, DC}


# ====================================================================== MUTATIONS: a broken
# constraint is caught. Each case breaks one link of the enforcement, re-solves the same SYNTHETIC
# week, and the independent audit must report MW sold twice (or a barred sale made). A mutation
# the audit cannot see would make the acceptance test above vacuous.


def _hold_kinds(kinds: frozenset[str]) -> object:
    def patch(mp: pytest.MonkeyPatch) -> None:
        import gridq.constraint_library.commitments as cm

        mp.setattr(cm, "STACKING_HOLD_KINDS", kinds)

    return patch


def _no_sale_bars(mp: pytest.MonkeyPatch) -> None:
    import gridq.constraint_library.commitments as cm

    mp.setattr(cm, "sale_bar_mask", lambda *_a, **_k: None)


@pytest.mark.parametrize(
    ("mutate", "breach"),
    [
        # The compiler drops every hold row: the dispatch spends the MW BM holds.
        (_hold_kinds(frozenset()), "envelope"),
        # The compiler builds the up row only: the dispatch absorbs into BM's downward hold.
        (_hold_kinds(frozenset({"stacking_hold_up"})), "down"),
        # The solver ignores sale bars: the dispatch chases a DFS sale the basis bars.
        (_no_sale_bars, "DFS priced in a barred half-hour"),
    ],
    ids=["no_hold_rows", "no_down_row", "no_sale_bars"],
)
def test_a_broken_constraint_is_caught_by_the_audit(
    solved: dict, monkeypatch: pytest.MonkeyPatch, mutate: object, breach: str
) -> None:
    mutate(monkeypatch)  # type: ignore[operator]
    eng: UnderwritingEngine = solved["eng"]  # type: ignore[assignment]
    broken, broken_constraints, _ = _solve_week(solved["site"], eng.registry)  # type: ignore[arg-type]
    solved_broken = {**solved, "broken": broken, "broken_constraints": broken_constraints}
    found = _audit(solved_broken, "broken", "broken_constraints")
    assert any(breach in line for line in found), found[:5]


def test_an_allocator_that_ignores_the_award_is_caught(
    solved: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Break the allocator, not the compiler: BM ranked above local flex holds MW inside the
    award's windows, which the rules allow only to take turns. The audit re-reads the table."""
    import gridq.underwriting.stacking as stacking_mod

    monkeypatch.setattr(stacking_mod, "PRIORITY", (BM, *(s for s in t.PRIORITY if s is not BM)))
    eng = UnderwritingEngine(basis(), solved["objs"])  # a fresh enforcer: no cached allocation
    broken, broken_constraints, warnings = _solve_week(solved["site"], eng.registry)
    found = _audit(
        {**solved, "eng": eng, "broken": broken, "broken_constraints": broken_constraints},
        "broken",
        "broken_constraints",
    )
    assert any("holds MW inside local-flex award" in line for line in found), found[:5]
    # The compiler still keeps the contract whole: it cut the hold and said so.
    assert any(w.startswith("STACKING HOLD CUT") for w in warnings)


def _with(sched: object, **arrays: np.ndarray) -> object:
    import dataclasses

    return dataclasses.replace(sched, **arrays)  # type: ignore[type-var]


def test_the_audit_sees_a_single_half_hour_double_sale(solved: dict) -> None:
    """Point mutations of the compliant schedule: each is a single double sale, and each is seen."""
    eng: UnderwritingEngine = solved["eng"]  # type: ignore[assignment]
    site: SiteModel = solved["site"]  # type: ignore[assignment]
    sched = solved["sched"]
    alloc = eng.stacking.handed_out(site.site_id, POWER_KW)
    assert alloc is not None
    assert _audit(solved, "sched", "constraints") == []
    idx: pd.DatetimeIndex = solved["idx"]  # type: ignore[assignment]
    held_up = np.zeros(len(idx))
    for d in alloc.descriptors:
        if d.kind == "stacking_hold_up" and d.parameters is not None:
            held_up += np.where(
                commitment_mask(d.parameters, idx), d.parameters.committed_power_kw, 0.0
            )
    k = int(np.argmax(held_up))
    assert held_up[k] > 0
    bump = np.zeros(len(idx))
    bump[k] = alloc.envelope_kw + 1.0  # past the envelope whatever else runs there
    over = _with(sched, discharge_kw=sched.discharge_kw + bump)  # type: ignore[attr-defined]
    found = _audit(solved, "sched", "constraints", sched=over)
    assert len(found) == 1 and str(idx[k]) in found[0] and "up" in found[0]
    # A DFS price in one barred half-hour.
    price = np.zeros(len(idx))
    price[k] = 0.5
    priced = _with(sched, dfs_price_gbp_per_kwh=price)
    found = _audit(solved, "sched", "constraints", sched=priced)
    assert found == [f"{idx[k]}: DFS priced in a barred half-hour"]
