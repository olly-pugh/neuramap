"""An independent oracle for WP-THERM-12 (turn-up, pre-cooling), in the manner of
``_thermal_oracle.py``: a naive forward-Euler simulation of the SYNTHETIC fixture plant written
from the physics, importing nothing from ``gridq.thermal``. A separate file, so the reduction
oracle is untouched.

One run is a minute schedule of an electrical offset from baseline: ``+kW`` while an increase
is held, ``-kW`` while a reduction is held, ``0`` otherwise; the hold ends at ``hold_until``. It
may start from a measured state ``(w0, a0)`` (deviations from the setpoint and from the baseline
inlet). The plant's own staging runs ``min(n, max(1, ceil(x / q)) + standby)`` units; a held
offset sets ``P = P(x, T) + offset`` and the extraction that gives it is found by bisection
inside what the running units can do (``[x, run q]`` up, ``[run r q, x]`` down). After the hold
the controller returns the stored energy ``E = C_loop w + C_hall a`` to zero: heat at
``min(spare, u_cap)`` (spare running capacity, all units after ``min_off``), cold at
``min(x - run r q, u_cap_up)``. Error bound as in ``_thermal_oracle.py``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

H_SEC = 2.0
SUB = 30


def _magnus_hpa(t: float) -> float:
    return 6.112 * math.exp(17.62 * t / (243.12 + t))


def rh_percent(t: float, dew: float) -> float:
    return 100.0 * _magnus_hpa(dew) / _magnus_hpa(t)


def power(raw: dict[str, Any], x: np.ndarray, t: np.ndarray) -> np.ndarray:
    lo, hi = (np.array(c) for c in raw["coeffs"])
    c = np.where((t >= raw["t_star"])[..., None], hi, lo)
    return c[..., 0] + c[..., 1] * x + c[..., 2] * t + c[..., 3] * x * t


def n_on(raw: dict[str, Any], x: np.ndarray) -> np.ndarray:
    return np.minimum(raw["n"], np.maximum(1, np.ceil(x / raw["q_unit"] - 1e-12)) + raw["standby"])


@dataclass
class Runs:
    """``n`` runs; ``x``, ``t`` and ``offset`` are (n, horizon) minute arrays."""

    x: np.ndarray
    t: np.ndarray
    offset: np.ndarray
    hold_until: np.ndarray
    u_cap: float
    u_cap_up: float
    w0: np.ndarray
    a0: np.ndarray


@dataclass
class Result:
    held: np.ndarray
    loop_min: np.ndarray
    loop_max: np.ndarray
    inlet_dev_min: np.ndarray
    inlet_dev_max: np.ndarray
    rate60: np.ndarray
    rate15: np.ndarray
    recovered_by: np.ndarray
    above_kwh: np.ndarray  # electricity above baseline after the hold
    above_peak_kw: np.ndarray
    below_kwh: np.ndarray  # electricity below baseline after the hold
    below_peak_kw: np.ndarray
    surplus_kj: np.ndarray  # extra heat extracted during the hold (signed: + is cold stored)
    returned_kj: np.ndarray  # net heat let back after the hold (+ is cold returned)
    stored_end_kj: np.ndarray
    tol_k: float


def simulate(raw: dict[str, Any], b: Runs) -> Result:
    n, horizon = b.x.shape
    q, r = raw["q_unit"], raw["min_plr"]
    cw, ca, ua = raw["c_loop"], raw["c_hall"], raw["ua"]
    w = b.w0.astype(float).copy()
    a = b.a0.astype(float).copy()
    held = np.ones(n, dtype=bool)
    loop_min, loop_max = w.copy(), w.copy()
    a_min, a_max = a.copy(), a.copy()
    a_hist = np.zeros((n, horizon + 1))
    a_hist[:, 0] = a
    recovered = np.full(n, np.inf)
    above = np.zeros(n)
    above_peak = np.zeros(n)
    below = np.zeros(n)
    below_peak = np.zeros(n)
    surplus = np.zeros(n)
    returned = np.zeros(n)
    ddot_max = 0.0
    for m in range(horizon):
        x, t, k = b.x[:, m], b.t[:, m], b.offset[:, m]
        in_hold = m < b.hold_until
        base = power(raw, x, t)
        run = n_on(raw, x)
        target = base + k
        up = k > 0
        lo_q = np.where(up, x, run * r * q)
        hi_q = np.where(up, run * q, x)
        ok = np.where(
            up,
            power(raw, run * q, t) >= target - 1e-9,
            (power(raw, run * r * q, t) <= target + 1e-9) & (run * r * q <= x),
        )
        lo_b, hi_b = lo_q.copy(), hi_q.copy()
        for _ in range(60):
            mid = 0.5 * (lo_b + hi_b)
            over = power(raw, mid, t) > target
            hi_b = np.where(over, mid, hi_b)
            lo_b = np.where(over, lo_b, mid)
        extract = np.where(k == 0, x, 0.5 * (lo_b + hi_b))
        held &= ~in_hold | (k == 0) | ok
        f_hold = np.where(in_hold, x - extract, 0.0)  # deficit: + heat, - cold
        after = ~in_hold
        spare = np.where(m < raw["min_off"], run * q - x, raw["n"] * q - x)
        heat_rate = np.clip(np.minimum(spare, b.u_cap), 0.0, None)
        cold_rate = np.clip(np.minimum(x - run * r * q, b.u_cap_up), 0.0, None)
        for _ in range(SUB):
            e = cw * w + ca * a
            u_heat = np.where(after & (e > 0), np.minimum(heat_rate, e / H_SEC), 0.0)
            u_cold = np.where(after & (e < 0), np.minimum(cold_rate, -e / H_SEC), 0.0)
            done = after & (np.abs(e) <= 1e-6) & ~np.isfinite(recovered)
            recovered = np.where(done, m - b.hold_until, recovered)
            f = f_hold - u_heat + u_cold
            dw = (f + ua * (a - w)) / cw
            da = ua * (w - a) / ca
            ddot_max = max(ddot_max, float(np.max(np.abs(da - dw))))
            w = w + H_SEC * dw
            a = a + H_SEC * da
            extra = power(raw, x + u_heat - u_cold, t) - base
            above += np.where(after, np.maximum(extra, 0.0), 0.0) * H_SEC / 3600.0
            below += np.where(after, np.maximum(-extra, 0.0), 0.0) * H_SEC / 3600.0
            above_peak = np.maximum(above_peak, np.where(after, extra, 0.0))
            below_peak = np.maximum(below_peak, np.where(after, -extra, 0.0))
            surplus -= f_hold * H_SEC
            returned += (u_cold - u_heat) * H_SEC
            loop_min, loop_max = np.minimum(loop_min, w), np.maximum(loop_max, w)
            a_min, a_max = np.minimum(a_min, a), np.maximum(a_max, a)
        a_hist[:, m + 1] = a
    e_end = cw * w + ca * a
    done = ~np.isfinite(recovered) & (np.abs(e_end) <= 1e-6)
    recovered = np.where(done, horizon - b.hold_until, recovered)
    rate60 = np.max(np.abs(a_hist[:, 60:] - a_hist[:, :-60]), axis=1) if horizon > 60 else 0 * w
    rate15 = np.max(np.abs(a_hist[:, 15:] - a_hist[:, :-15]), axis=1)
    return Result(
        held=held,
        loop_min=loop_min,
        loop_max=loop_max,
        inlet_dev_min=a_min,
        inlet_dev_max=a_max,
        rate60=rate60,
        rate15=rate15,
        recovered_by=recovered,
        above_kwh=above,
        above_peak_kw=above_peak,
        below_kwh=below,
        below_peak_kw=below_peak,
        surplus_kj=surplus,
        returned_kj=returned,
        stored_end_kj=e_end,
        tol_k=2.0 * H_SEC / 2.0 * ddot_max,
    )
