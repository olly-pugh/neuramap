"""WP-THERM-12 acceptance (2) to (5), against the plant model and an independent oracle.

For every turn-up cell of the SYNTHETIC base fixture and every point on its curve, increases
start at seeded instants across the cell on seven kinds of driver path (`_turn_up_support`), and
the oracle (`_thermal_oracle_up.py`, naive forward Euler, imports nothing from ``gridq.thermal``)
checks that the declared kW is added for the declared minutes (3: firm in the same sense as a
reduction kW), that no path leaves the binding band, the humidity floor, the loop band or the
rate limit, and that the payback stays inside its declared bracket. The live admission
(`gridq.thermal.admission`) refuses a pre-cool that would take the measured point outside the
binding limits (4). The surfaces are the plant model's (5).
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import _thermal_fixture as fx
import _turn_up_support as tu
import numpy as np
import pytest
from _thermal_oracle_up import Runs, simulate

from gridq.contracts._base import not_applicable, unknown
from gridq.contracts.thermal_flex import (
    EvidenceClass,
    Flex,
    InstructionIssuer,
    NoTurnUpCapability,
    NoTurnUpReason,
    ResponseReason,
    TurnUp,
    TurnUpGrid,
    TurnUpInstruction,
    availability_ref,
    bind_turn_up,
    chained_rebound,
    check_turn_up_instruction,
    turn_up_ref,
)
from gridq.thermal.admission import STALE_AFTER, MeasuredState, admit, predicted_minima
from gridq.thermal.plant import SETTLE_MARGIN_K
from gridq.thermal.turn_up import u_cap_up

QUICK = ("slot_light_low_t", "slot_heavy_high_t")


def _results() -> tuple[list[tu.Run], Any]:
    return tu.results("base", tu.MODES, 1)


# ------------------------------------------------------------------ (5) and (2): the surfaces


def test_the_turn_up_surface_is_the_plant_models_and_modelled() -> None:
    """Acceptance (5): the turn-up surface is produced by the WP-THERM-03 plant model from its
    SYNTHETIC fixture, extends that model's reduction surface, and carries evidence class
    modelled."""
    res, reduction = tu.built_up("base"), fx.built("base")
    t = res.turn_up
    bind_turn_up(reduction.surface, t)
    assert t.evidence_class is EvidenceClass.MODELLED and t.evidence.kind == "modelled"
    assert t.record_class == "synthetic_fixture" and t.site_id.startswith("SYNTHETIC-")
    assert t.reduction == availability_ref(reduction.surface)
    grid = t.turn_up
    assert isinstance(grid, TurnUpGrid)
    assert all(isinstance(c.availability, TurnUp) for c in grid.cells)


def test_the_tight_plant_declares_no_turn_up_capability_and_the_oracle_agrees() -> None:
    """Acceptance (2) from the model: the tight variant (every chiller running, 1 kWth above the
    load) is assessed and found to have no turn-up, which is not unknown. The oracle confirms the
    claim cell by cell: in every (season, band) cell some start, on its own heaviest load, cannot
    add 1 kW for 15 minutes (its eight heaviest-load starts are tried), so no cell could have
    declared a firm turn-up."""
    t = tu.built_up("tight").turn_up
    assert isinstance(t.turn_up, NoTurnUpCapability)
    assert t.turn_up.reason_code is NoTurnUpReason.NO_SPARE_CAPACITY
    surface = fx.built("tight").surface
    bands = {b.band_id: b for b in surface.bands}
    drv = fx.variant_drivers("tight")
    starts, cell_of = [], []
    for j, c in enumerate(surface.cells):
        b = bands[c.band_id]
        idx = tu.cell_starts(c.season_id, b.start_minute, b.end_minute)
        idx = idx[np.argsort(-drv.heat_hi_kwth[idx], kind="stable")[:8]]  # its heaviest loads
        starts.extend(int(i) for i in idx)
        cell_of.extend([j] * len(idx))
    s_arr = np.array(starts)
    x = np.repeat(drv.heat_hi_kwth[s_arr], 15).reshape(len(s_arr), 15)
    x = np.concatenate([x, np.repeat(drv.heat_hi_kwth[s_arr + 1], 45).reshape(len(s_arr), 45)], 1)
    temp = np.repeat(drv.temperature_lo_c[s_arr], 60).reshape(len(s_arr), 60)
    cert = fx.built("tight").certificate
    assert cert is not None
    plant = cert.plant
    zero = np.zeros(len(s_arr))
    out = simulate(
        fx.RAW_TIGHT,
        Runs(
            x=x,
            t=temp,
            offset=np.where(np.arange(60)[None, :] < 15, 1.0, 0.0) * np.ones((len(s_arr), 1)),
            hold_until=np.full(len(s_arr), 15),
            u_cap=plant.u_cap,
            u_cap_up=u_cap_up(plant),
            w0=zero,
            a0=zero,
        ),
    )
    broken = {cell_of[i] for i in np.flatnonzero(~out.held)}
    assert broken == set(range(len(surface.cells)))


# ------------------------------------------------------------------ (3) firm in the same sense


def test_the_sampler_reaches_every_turn_up_point_on_every_path_kind() -> None:
    runs, out = _results()
    grid = tu.built_up("base").turn_up.turn_up
    assert isinstance(grid, TurnUpGrid)
    points = {
        (c.season_id, c.band_id, p.duration_min)
        for c in grid.cells
        if isinstance(c.availability, TurnUp)
        for p in c.availability.curve
    }
    assert {(r.season, r.band, r.duration) for r in runs} == points
    assert {r.mode for r in runs} == set(tu.MODES)
    assert len(runs) >= 700
    assert out.tol_k < 0.05


def test_every_declared_turn_up_kw_is_held_for_its_minutes() -> None:
    """Acceptance (3): the declared increase is added for the declared minutes at every sampled
    start, worst-case load and ambient included."""
    runs, out = _results()
    assert out.held.all(), tu.fail(runs, ~out.held, "the plant could not add the declared kW")


def test_no_pre_cool_leaves_the_binding_limits() -> None:
    """Acceptance (3): no path takes the IT inlet below the binding minimum or the maximum-RH
    floor, the loop below its band, or the inlet faster than the rate limit; nor, while the cold
    is paid back, above the binding maximum or the loop band."""
    runs, out = _results()
    v = tu.violations("base", runs, out)
    for what in (
        "inlet below binding min",
        "inlet RH above the maximum",
        "loop band left",
        "rate above limit",
        "inlet above binding max",
    ):
        assert not v[what].any(), tu.fail(runs, v[what], what)
    # Not vacuous: the loop band binds, to within a tenth of its allowance.
    raw = fx.RAW
    assert out.loop_min.min() < raw["loop_min"] - raw["setpoint"] + 0.1


def test_the_payback_stays_inside_its_declared_bracket() -> None:
    """D-NEW-THERM12-2: after release demand is never above baseline, below it by at most the
    declared peak, in total between ``min_energy_kwh`` and ``energy_kwh``, and back on baseline
    within ``recovery_min``."""
    runs, out = _results()
    v = tu.violations("base", runs, out)
    for what in (
        "payback late",
        "payback peak above declared",
        "payback energy above declared",
        "payback energy below the firm floor",
        "demand above baseline during payback",
    ):
        assert not v[what].any(), tu.fail(runs, v[what], what)
    assert any(r.min_energy > 0 for r in runs), "the floor is not vacuous on some points"


def test_first_law_closes_on_every_turn_up_run() -> None:
    runs, out = _results()
    residual = np.abs(out.surplus_kj - out.returned_kj + out.stored_end_kj)
    assert (residual <= 1e-6 * np.maximum(np.abs(out.surplus_kj), 1.0)).all()
    assert (np.abs(out.stored_end_kj) <= 1e-3).all(), "every run ends fully paid back"


@pytest.mark.parametrize("excess", [1, 5])
def test_more_than_the_declared_increase_is_not_firm_somewhere(excess: int) -> None:
    """The oracle is not vacuous: asking for more than a cell's last point, for four times as
    long, leaves the band or is not held on most worst-case paths."""
    runs, _ = _results()
    grid = tu.built_up("base").turn_up.turn_up
    assert isinstance(grid, TurnUpGrid)
    last = {
        (c.season_id, c.band_id): c.availability.curve[-1]
        for c in grid.cells
        if isinstance(c.availability, TurnUp)
    }
    chosen = [
        r
        for r in runs
        if r.mode == "slot_light_low_t" and r.duration == last[(r.season, r.band)].duration_min
    ]
    kw = np.array([float(r.kw + excess) for r in chosen])
    dur = np.minimum(np.array([r.duration * 4 for r in chosen]), 1440)
    out = simulate(fx.RAW, tu.runs_for("base", chosen, kw, dur, 1440 + 120))
    raw = fx.RAW
    broke = (
        ~out.held
        | (raw["setpoint"] + out.loop_min < raw["loop_min"])
        | (raw["inlet_lo"] + out.inlet_dev_min < raw["binding_min"])
    )
    assert broke.mean() > 0.5


def test_quick_turn_up_firmness_check() -> None:
    """A smaller draw (the slot-worst paths, one start per point) of every check at once: the
    node the turn-up mutation checks run against."""
    runs = tu.sample("base", QUICK, 1)
    horizon = min(2880, max(r.duration + r.recovery for r in runs) + 90)
    kw = np.array([float(r.kw) for r in runs])
    dur = np.array([r.duration for r in runs])
    out = simulate(fx.RAW, tu.runs_for("base", runs, kw, dur, horizon))
    for what, bad in tu.violations("base", runs, out).items():
        assert not bad.any(), tu.fail(runs, bad, what)


# ------------------------------------------------------------------ the chained reduction


def test_a_reduction_chained_to_its_pre_cool_stays_firm_within_the_chained_rebound() -> None:
    """D-NEW-THERM12-2: a reduction that starts exactly as its pre-cool ends is held within
    every limit, and its rebound stays within `chained_rebound` (energy less the pre-cool's
    firm floor; peak and recovery unchanged)."""
    reduction, up = fx.built("base"), tu.built_up("base")
    surface, cert = reduction.surface, reduction.certificate
    assert cert is not None
    grid = up.turn_up.turn_up
    assert isinstance(grid, TurnUpGrid)
    bands = {b.band_id: b for b in surface.bands}
    seasons = {s.season_id: i for i, s in enumerate(surface.seasons)}
    rng = np.random.default_rng(tu.SEED + 7)
    drv = fx.drivers()
    _, minutes = tu.calendar()
    cases: list[tuple[int, int, int, int, int, Any, Any]] = []
    for cell in grid.cells:
        a = cell.availability
        assert isinstance(a, TurnUp)
        b = bands[cell.band_id]
        starts = tu.cell_starts(cell.season_id, b.start_minute, b.end_minute)
        for p in a.curve:
            for _ in range(3):
                s = int(rng.choice(starts))
                local_end = minutes[s] + p.duration_min
                if local_end >= 1440:
                    continue
                band = next(x for x in surface.bands if x.start_minute <= local_end < x.end_minute)
                red = next(
                    c.availability
                    for c in surface.cells
                    if (c.season_id, c.band_id) == (cell.season_id, band.band_id)
                )
                if not isinstance(red, Flex):
                    continue
                q = red.curve[int(rng.integers(0, len(red.curve)))]
                idx = seasons[cell.season_id] * 48 + local_end // 30
                if cert.strategy_for(idx, q.duration_min, q.reduction_kw) != "unload":
                    continue
                cases.append(
                    (s, p.duration_min, p.increase_kw, q.duration_min, q.reduction_kw, p, q)
                )
    assert len(cases) >= 100
    horizon = max(c[1] + c[3] + c[6].rebound.recovery_min for c in cases) + 90
    n = len(cases)
    x = np.zeros((n, horizon))
    t = np.zeros((n, horizon))
    offset = np.zeros((n, horizon))
    m = np.arange(horizon)
    for j, (s, d_up, k_up, d_red, k_red, _, _) in enumerate(cases):
        hh = s + m // 30
        hold = d_up + d_red
        x[j] = np.where(m < hold, drv.heat_lo_kwth[hh], drv.heat_hi_kwth[hh])
        t[j] = drv.temperature_lo_c[hh] if j % 2 else drv.temperature_hi_c[hh]
        offset[j] = np.where(m < d_up, k_up, np.where(m < hold, -k_red, 0.0))
    plant = cert.plant
    zero = np.zeros(n)
    out = simulate(
        fx.RAW,
        Runs(
            x=x,
            t=t,
            offset=offset,
            hold_until=np.array([c[1] + c[3] for c in cases]),
            u_cap=plant.u_cap,
            u_cap_up=u_cap_up(plant),
            w0=zero,
            a0=zero,
        ),
    )
    raw, tol = fx.RAW, out.tol_k
    assert out.held.all()
    assert not (raw["inlet_hi"] + out.inlet_dev_max > raw["binding_max"] + tol).any()
    assert not (raw["inlet_lo"] + out.inlet_dev_min < raw["binding_min"] - tol).any()
    assert not (raw["setpoint"] + out.loop_max > raw["loop_max"] + tol).any()
    assert not (raw["setpoint"] + out.loop_min < raw["loop_min"] - tol).any()
    bound = [chained_rebound(c[6].rebound, c[5].payback) for c in cases]
    assert (out.above_kwh <= np.array([b.energy_kwh for b in bound]) + 1e-6).all()
    assert (out.above_peak_kw <= np.array([b.peak_kw for b in bound]) + 1e-6).all()
    assert (out.recovered_by <= np.array([b.recovery_min for b in bound])).all()


# ------------------------------------------------------------------ (4) live admission

_TZ = ZoneInfo("Europe/London")


def _instruction(s_index: int, offset: int, duration: int, kw: int) -> TurnUpInstruction:
    """A pre-cool at the local wall time of series half-hour ``s_index`` (+ ``offset`` min),
    moved into the surface's validity window (the same date in 2027)."""
    surface, t = fx.built("base").surface, tu.built_up("base").turn_up
    local = (fx.START + timedelta(minutes=30 * s_index + offset)).astimezone(_TZ)
    start = local.replace(year=2027 if local.month < 12 else 2026, tzinfo=None)
    start_utc = start.replace(tzinfo=_TZ).astimezone(UTC)
    return TurnUpInstruction(
        instruction_id="SYNTHETIC-ADMIT-0001",
        site_id=surface.site_id,
        availability=availability_ref(surface),
        turn_up=turn_up_ref(t),
        issued_at=start_utc - timedelta(hours=1),
        issuer_role=InstructionIssuer.NEURA_DISPATCH,
        issuer_id="SYNTHETIC-b2",
        on_behalf_of=not_applicable("synthetic"),
        stream=not_applicable("synthetic"),
        direction="increase",
        increase_kw=kw,
        start=start_utc,
        duration_min=duration,
        ack_deadline=start_utc - timedelta(minutes=30),
        buys=not_applicable("synthetic"),
    )


def _admit(i: TurnUpInstruction, inlet_c: float, loop_c: float) -> Any:
    surface, up = fx.built("base").surface, tu.built_up("base")
    assert up.certificate is not None
    state = MeasuredState(
        at=i.start - timedelta(minutes=1),
        inlet_tenths_c=round(inlet_c * 10),
        loop_tenths_c=round(loop_c * 10),
    )
    return admit(surface, up.turn_up, up.certificate, i, state, not_applicable("none"), state.at)


def _starts(n: int, seed: int) -> list[tuple[tu.Run, int]]:
    runs = [r for r in tu.sample("base", ("slot_light_low_t",), 1) if r.start_index > 0]
    rng = np.random.default_rng(seed)
    size = min(n, len(runs))
    return [(runs[int(i)], int(i)) for i in rng.choice(len(runs), size=size, replace=False)]


def _safe_start(run: tu.Run) -> bool:
    # Keep the event inside its local day (no clock-change day), as the surface reads it.
    local = (fx.START + timedelta(minutes=30 * run.start_index + run.offset)).astimezone(_TZ)
    return local.hour * 60 + local.minute + run.duration < 1440 and local.month not in (3, 10)


def test_admission_at_rest_agrees_with_the_contract_check() -> None:
    """From rest (the loop at its setpoint, the inlet on its baseline at the top of the band)
    admission predicts exactly what the certificate certified, so it admits what the contract
    admits and refuses what it refuses."""
    surface, t = fx.built("base").surface, tu.built_up("base").turn_up
    raw = fx.RAW
    seen = 0
    for run, _ in _starts(80, 1):
        if not _safe_start(run):
            continue
        for kw in (run.kw, run.kw + 3):
            i = _instruction(run.start_index, run.offset, run.duration, kw)
            check = check_turn_up_instruction(surface, t, i)
            got = _admit(i, raw["inlet_hi"], raw["setpoint"])
            assert got.ok == check.ok, (run, kw, check.reasons, got.reasons)
            assert set(check.reasons) <= set(got.reasons)
            seen += 1
    assert seen >= 60


def test_a_pre_cool_that_would_take_the_measured_point_below_the_band_is_refused() -> None:
    """Acceptance (4): a pre-cool the contract allows (on the curve) is refused
    ``it_safety_limit`` when the measured plant is already cold, and the oracle confirms that
    the same pre-cool from that state takes the loop out of its band."""
    raw = fx.RAW
    picked = [(r, j) for r, j in _starts(60, 2) if _safe_start(r)][:30]
    surface, t = fx.built("base").surface, tu.built_up("base").turn_up
    w0, a0 = -0.6, -0.6
    for run, _ in picked:
        i = _instruction(run.start_index, run.offset, run.duration, run.kw)
        assert check_turn_up_instruction(surface, t, i).ok
        got = _admit(i, raw["inlet_hi"] + a0, raw["setpoint"] + w0)
        assert got.reasons == (ResponseReason.IT_SAFETY_LIMIT,), (run, got.reasons)
    runs = [r for r, _ in picked]
    kw = np.array([float(r.kw) for r in runs])
    dur = np.array([r.duration for r in runs])
    horizon = max(r.duration for r in runs) + 120
    n = len(runs)
    out = simulate(
        fx.RAW,
        tu.runs_for("base", runs, kw, dur, horizon, np.full(n, w0), np.full(n, a0)),
    )
    breach = raw["setpoint"] + out.loop_min < raw["loop_min"]
    assert breach.mean() > 0.5


#: A binding floor 0.55 K under the baseline band (SYNTHETIC: a stricter SLA floor than the
#: fixture's 18.0 °C), and a loop band widened to 7.0 °C so that the loop cannot bind first.
TIGHT_FLOOR_C = 21.45
WIDE_LOOP_MIN_C = 7.0


def test_a_pre_cool_that_would_take_the_inlet_below_the_binding_floor_is_refused() -> None:
    """Acceptance (4) on the measured point itself. In the base plant the loop band binds before
    the inlet, so here admission reads the base certificate with the binding floor raised to
    `TIGHT_FLOOR_C` and the loop band widened: the inlet guard is the only one that can bind.
    From a cold hall (inlet 22.0 °C, loop 10.5 °C) each on-curve pre-cool whose predicted inlet
    crosses the floor is refused ``it_safety_limit`` and every other one is admitted; from rest
    all are admitted. The oracle, from the same state at the worse end of the baseline band,
    confirms that some refused pre-cool takes the inlet below the floor and that no admitted
    one does."""
    surface, up = fx.built("base").surface, tu.built_up("base")
    assert up.certificate is not None
    cert = dataclasses.replace(
        up.certificate,
        plant=dataclasses.replace(
            up.certificate.plant, hall_floor_c=TIGHT_FLOOR_C, loop_min_c=WIDE_LOOP_MIN_C
        ),
    )
    raw = fx.RAW
    picked = [r for r, _ in _starts(60, 2) if _safe_start(r)][:30]
    w0, inlet = 0.5, raw["inlet_lo"]
    refused: list[tu.Run] = []
    admitted: list[tu.Run] = []
    for run in picked:
        i = _instruction(run.start_index, run.offset, run.duration, run.kw)
        assert check_turn_up_instruction(surface, up.turn_up, i).ok
        rest = MeasuredState(
            at=i.start,
            inlet_tenths_c=round(raw["inlet_hi"] * 10),
            loop_tenths_c=round(raw["setpoint"] * 10),
        )
        cold = MeasuredState(
            at=i.start,
            inlet_tenths_c=round(inlet * 10),
            loop_tenths_c=round((raw["setpoint"] + w0) * 10),
        )
        none = not_applicable("none")
        assert admit(surface, up.turn_up, cert, i, rest, none, i.start).ok
        got = admit(surface, up.turn_up, cert, i, cold, none, i.start)
        low = predicted_minima(surface, cert, i, cold)
        assert low is not None and low.loop_c > WIDE_LOOP_MIN_C + SETTLE_MARGIN_K
        if low.inlet_c < TIGHT_FLOOR_C + SETTLE_MARGIN_K:
            assert got.reasons == (ResponseReason.IT_SAFETY_LIMIT,), (run, got.reasons)
            refused.append(run)
        else:
            assert got.ok, (run, got.reasons)
            admitted.append(run)
    assert len(refused) >= 5 and len(admitted) >= 5

    def inlet_min(runs: list[tu.Run]) -> np.ndarray:
        n = len(runs)
        kw = np.array([float(r.kw) for r in runs])
        dur = np.array([r.duration for r in runs])
        a0 = np.full(n, inlet - raw["inlet_lo"])
        out = simulate(
            raw, tu.runs_for("base", runs, kw, dur, int(dur.max()) + 240, np.full(n, w0), a0)
        )
        return np.asarray(raw["inlet_lo"] + out.inlet_dev_min - out.tol_k)

    assert (inlet_min(refused) < TIGHT_FLOOR_C).any()
    assert (inlet_min(admitted) + 2 * SETTLE_MARGIN_K >= TIGHT_FLOOR_C).all()


def test_admitted_pre_cools_from_cold_measured_states_stay_inside_the_band() -> None:
    """Admission is sound: from seeded cold measured states, every pre-cool it admits stays
    within the loop band, the binding minimum, the humidity floor and the rate limit in the
    oracle (worst load and ambient of the slot); and it is not vacuous, admitting some and
    refusing others."""
    raw = fx.RAW
    rng = np.random.default_rng(3)
    picked = [(r, j) for r, j in _starts(160, 3) if _safe_start(r)][:100]
    admitted: list[tu.Run] = []
    w0s, a0s, bases = [], [], []
    refused = 0
    for run, _ in picked:
        w0 = float(rng.uniform(-0.9, 0.0))
        a0 = float(rng.uniform(-1.5, 0.0))
        base = float(rng.uniform(raw["inlet_lo"], raw["inlet_hi"]))
        kw = int(rng.integers(1, run.kw + 1))
        i = _instruction(run.start_index, run.offset, run.duration, kw)
        got = _admit(i, base + a0, raw["setpoint"] + w0)
        # Admission reads tenths: the oracle starts from the state admission saw.
        w_seen = round((raw["setpoint"] + w0) * 10) / 10 - raw["setpoint"]
        a_seen = round((base + a0) * 10) / 10 - base
        if got.ok:
            admitted.append(tu.Run(**{**run.__dict__, "kw": kw}))
            w0s.append(w_seen)
            a0s.append(a_seen)
            bases.append(base)
        else:
            assert got.reasons == (ResponseReason.IT_SAFETY_LIMIT,)
            refused += 1
    assert len(admitted) >= 10 and refused >= 10
    kw = np.array([float(r.kw) for r in admitted])
    dur = np.array([r.duration for r in admitted])
    horizon = max(r.duration for r in admitted) + 240
    out = simulate(
        fx.RAW,
        tu.runs_for("base", admitted, kw, dur, horizon, np.array(w0s), np.array(a0s)),
    )
    tol = out.tol_k
    assert out.held.all()
    assert not (raw["setpoint"] + out.loop_min < raw["loop_min"] - tol).any()
    inlet_min = np.array(bases) + out.inlet_dev_min
    assert not (inlet_min < raw["binding_min"] - tol).any()
    rh = np.array(
        [
            tu.rh_at({**raw, "inlet_lo": b}, d - tol)
            for b, d in zip(bases, out.inlet_dev_min, strict=True)
        ]
    )
    assert not (rh > raw["max_rh"]).any()
    assert not (out.rate60 > raw["rate_c_per_h"] + tol).any()
    assert not (out.rate15 > raw["rate_c_per_h"] / 4 + tol).any()


def test_unknown_or_stale_telemetry_and_a_running_payback_are_refused() -> None:
    surface, up = fx.built("base").surface, tu.built_up("base")
    assert up.certificate is not None
    run, _ = next((r, j) for r, j in _starts(40, 4) if _safe_start(r))
    i = _instruction(run.start_index, run.offset, run.duration, run.kw)
    raw = fx.RAW
    lost = admit(
        surface,
        up.turn_up,
        up.certificate,
        i,
        unknown("no BMS feed"),
        not_applicable("none"),
        i.issued_at,
    )
    assert lost.reasons == (ResponseReason.TELEMETRY_LOSS,)
    old = MeasuredState(
        at=i.issued_at,
        inlet_tenths_c=round(raw["inlet_hi"] * 10),
        loop_tenths_c=round(raw["setpoint"] * 10),
    )
    stale = admit(
        surface,
        up.turn_up,
        up.certificate,
        i,
        old,
        not_applicable("none"),
        i.issued_at + STALE_AFTER + timedelta(minutes=1),
    )
    assert stale.reasons == (ResponseReason.TELEMETRY_LOSS,)
    fresh = MeasuredState(
        at=i.start,
        inlet_tenths_c=round(raw["inlet_hi"] * 10),
        loop_tenths_c=round(raw["setpoint"] * 10),
    )
    busy = admit(
        surface, up.turn_up, up.certificate, i, fresh, i.start + timedelta(minutes=1), i.start
    )
    assert busy.reasons == (ResponseReason.REBOUND_RECOVERY_IN_PROGRESS,)
