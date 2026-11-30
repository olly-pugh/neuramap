"""Shared sampler for the WP-THERM-12 turn-up tests: the SYNTHETIC fixture's turn-up surface,
seeded starts across each turn-up cell, and driver paths for the independent oracle
(`_thermal_oracle_up.py`). Path kinds:

- ``random``: every minute's heat load and dry bulb drawn inside its half-hour bounds;
- ``light_low_t`` / ``light_high_t``: the lowest load during the hold and after it (the largest
  surplus per kW, the least room to return the cold), at either dry-bulb extreme;
- ``heavy_low_t`` / ``heavy_high_t``: the highest load during the hold (the least capacity above
  it) and the lowest after it;
- ``slot_light_low_t`` / ``slot_heavy_high_t``: the same over the worst the start's whole slot
  covers in that season, computed here from the raw series.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import _thermal_fixture as fx
import numpy as np
from _thermal_oracle_up import Result, Runs, simulate

from gridq.contracts.thermal_flex import TurnUp, TurnUpGrid
from gridq.thermal.turn_up import TurnUpResult, build_turn_up, u_cap_up

SEED = 20261126
MODES = (
    "random",
    "light_low_t",
    "light_high_t",
    "heavy_low_t",
    "heavy_high_t",
    "slot_light_low_t",
    "slot_heavy_high_t",
)


@dataclass
class Run:
    season: str
    band: str
    duration: int
    kw: int
    energy: int
    min_energy: int
    peak: int
    recovery: int
    start_index: int
    offset: int
    mode: str


@functools.cache
def built_up(variant: str = "base") -> TurnUpResult:
    return build_turn_up(
        fx.plant(fx.raw(variant), fx.MEDIA[variant]), fx.request(), fx.built(variant)
    )


@functools.cache
def calendar() -> tuple[np.ndarray, np.ndarray]:
    tz = ZoneInfo("Europe/London")
    months, minutes = [], []
    t = fx.START
    for _ in range(fx.N_HALF_HOURS):
        loc = t.astimezone(tz)
        months.append(loc.month)
        minutes.append(loc.hour * 60 + loc.minute)
        t += timedelta(minutes=30)
    return np.array(months), np.array(minutes)


LAST = fx.N_HALF_HOURS - 97


def cell_starts(season_id: str, band_start: int, band_end: int) -> np.ndarray:
    months, minutes = calendar()
    season = next(s for s in fx.SEASONS if s.season_id == season_id)
    return np.flatnonzero(
        np.isin(months, season.months)
        & (minutes >= band_start)
        & (minutes < band_end)
        & (np.arange(len(months)) <= LAST)
    )


def paths(
    drv: Any, runs: list[Run], horizon: int, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    months, minutes = calendar()
    x = np.zeros((len(runs), horizon))
    t = np.zeros((len(runs), horizon))
    m = np.arange(horizon)
    for j, run in enumerate(runs):
        hh = run.start_index + (run.offset + m) // 30
        xl, xh = drv.heat_lo_kwth[hh], drv.heat_hi_kwth[hh]
        tl, th = drv.temperature_lo_c[hh], drv.temperature_hi_c[hh]
        if run.mode == "random":
            x[j] = rng.uniform(xl, xh)
            t[j] = rng.uniform(tl, th)
            continue
        if run.mode.startswith("slot_"):
            season = next(s for s in fx.SEASONS if s.season_id == run.season)
            same = np.flatnonzero(
                np.isin(months, season.months)
                & (minutes == minutes[run.start_index])
                & (np.arange(len(months)) <= LAST)
            )
            idx = same[:, None] + (m // 30)[None, :]
            xl = np.minimum(drv.heat_lo_kwth[idx], drv.heat_lo_kwth[idx + 1]).min(axis=0)
            xh = np.maximum(drv.heat_hi_kwth[idx], drv.heat_hi_kwth[idx + 1]).max(axis=0)
            tl = np.minimum(drv.temperature_lo_c[idx], drv.temperature_lo_c[idx + 1]).min(axis=0)
            th = np.maximum(drv.temperature_hi_c[idx], drv.temperature_hi_c[idx + 1]).max(axis=0)
        during = xh if "heavy" in run.mode else xl
        x[j] = np.where(m < run.duration, during, xl)
        t[j] = tl if run.mode.endswith("low_t") else th
    return x, t


def sample(variant: str, modes: tuple[str, ...], per: int) -> list[Run]:
    res = built_up(variant)
    grid = res.turn_up.turn_up
    assert isinstance(grid, TurnUpGrid)
    surface = fx.built(variant).surface
    bands = {b.band_id: b for b in surface.bands}
    rng = np.random.default_rng(SEED)
    runs: list[Run] = []
    for cell in grid.cells:
        a = cell.availability
        if not isinstance(a, TurnUp):
            continue
        b = bands[cell.band_id]
        starts = cell_starts(cell.season_id, b.start_minute, b.end_minute)
        for p in a.curve:
            for mode in modes:
                for _ in range(per):
                    runs.append(
                        Run(
                            cell.season_id,
                            cell.band_id,
                            p.duration_min,
                            p.increase_kw,
                            p.payback.energy_kwh,
                            p.payback.min_energy_kwh,
                            p.payback.peak_kw,
                            p.payback.recovery_min,
                            int(rng.choice(starts)),
                            int(rng.integers(0, 30)),
                            mode,
                        )
                    )
    return runs


def runs_for(
    variant: str,
    runs: list[Run],
    kw: np.ndarray,
    duration: np.ndarray,
    horizon: int,
    w0: np.ndarray | None = None,
    a0: np.ndarray | None = None,
) -> Runs:
    res = built_up(variant)
    assert res.certificate is not None
    plant = res.certificate.plant
    x, t = paths(fx.variant_drivers(variant), runs, horizon, np.random.default_rng(SEED + 1))
    m = np.arange(horizon)[None, :]
    offset = np.where(m < duration[:, None], kw[:, None], 0.0)
    zero = np.zeros(len(runs))
    return Runs(
        x=x,
        t=t,
        offset=offset,
        hold_until=duration,
        u_cap=plant.u_cap,
        u_cap_up=u_cap_up(plant),
        w0=zero if w0 is None else w0,
        a0=zero if a0 is None else a0,
    )


@functools.cache
def results(
    variant: str = "base", modes: tuple[str, ...] = MODES, per: int = 2
) -> tuple[list[Run], Result]:
    runs = sample(variant, modes, per)
    horizon = min(2880, max(r.duration + r.recovery for r in runs) + 90)
    kw = np.array([float(r.kw) for r in runs])
    dur = np.array([r.duration for r in runs])
    return runs, simulate(fx.raw(variant), runs_for(variant, runs, kw, dur, horizon))


def violations(variant: str, runs: list[Run], out: Result) -> dict[str, np.ndarray]:
    """Every turn-up acceptance check, as a mask of the runs that break it."""
    raw, tol = fx.raw(variant), out.tol_k
    dec = np.array([[r.energy, r.min_energy, r.peak, r.recovery] for r in runs], dtype=float)
    return {
        "kW not held": ~out.held,
        "inlet below binding min": raw["inlet_lo"] + out.inlet_dev_min < raw["binding_min"] - tol,
        "inlet above binding max": raw["inlet_hi"] + out.inlet_dev_max > raw["binding_max"] + tol,
        "inlet RH above the maximum": np.array([rh_at(raw, d - tol) for d in out.inlet_dev_min])
        > raw["max_rh"],
        "loop band left": (raw["setpoint"] + out.loop_min < raw["loop_min"] - tol)
        | (raw["setpoint"] + out.loop_max > raw["loop_max"] + tol),
        "rate above limit": (out.rate60 > raw["rate_c_per_h"] + tol)
        | (out.rate15 > raw["rate_c_per_h"] / 4 + tol),
        "payback late": ~(out.recovered_by <= dec[:, 3]),
        "payback peak above declared": out.below_peak_kw > dec[:, 2] + 1e-6,
        "payback energy above declared": out.below_kwh > dec[:, 0] + 1e-6,
        "payback energy below the firm floor": out.below_kwh < dec[:, 1] - 1e-6,
        "demand above baseline during payback": out.above_kwh > 1e-9,
    }


def rh_at(raw: dict[str, Any], inlet_dev: float) -> float:
    from _thermal_oracle_up import rh_percent

    return rh_percent(raw["inlet_lo"] + inlet_dev, raw["dew_hi"])


def fail(runs: list[Any], bad: np.ndarray, what: str) -> str:
    ex = [runs[i] for i in np.flatnonzero(bad)[:3]]
    return f"{int(bad.sum())} of {len(runs)} runs: {what}; e.g. {ex}"
