"""Turn-up (pre-cooling) from the plant model: the IC-11 1.2.0 companion surface (WP-THERM-12).

**The mirror (D-NEW-THERM12-4).** The two-node plant is linear, so an increase of ``K`` kW above
the baseline ``P(x0, T)`` is a reduction with every sign turned over. The chillers extract
``x0 + delta`` where ``P(x0 + delta, T) - P(x0, T) = K``; with ``S = dP/dx(x0)``::

    delta_up = 2 K / (S + sqrt(S^2 + 4 b4 K))            (delta_up = K / S when b4 = 0)

``delta_up`` falls as ``x0`` rises, so over a box it is largest at ``x_lo`` and a temperature
corner: the **dominating surplus** ``G_dom(m)``. The surplus enters the loop-hall system with the
opposite sign to a deficit, and the comparison principle bounds every real path's cold from
above by the state under ``G_dom``. In magnitudes (stored cold ``e = -E >= 0``, imbalance
``d = a - w >= 0`` under a surplus from rest)::

    loop cold = (e + C_a d) / C        hall cold = (e - C_w d) / C <= e / C

Checks per event minute, in the order of `_REASONS_UP`, each monotone in duration and kW:

- **capacity**: ``K <= P(c, T) - P(x0, T)`` for the running capacity ``c`` at every load the
  envelope allows (least at the top of each staging step: ``x_hi`` and every edge ``kq``);
- **rate**: ``G_dom <= rho (C_w + C_a) / 3600``;
- **loop band**: the exact minute-end loop cold against ``setpoint - loop_min``;
- **hall band**: ``e / C`` against ``inlet_lo - hall_floor`` (the binding band minimum with the
  maximum-RH floor at the highest dew point). The hall is coldest while ``d >= 0``, so ``e(D)``
  bounds it through the payback too;
- **payback**: the stored cold is returned within ``HORIZON_MIN`` of the start, at the room
  the running units leave above their minimum part load, capped by the rate and by the loop
  and hall overshoot above baseline while the cold is returned.

**Strategy.** ``load_up``: the units the plant's own staging already runs absorb the increase.
Starting units (``stage_up``, D-NEW-THERM12-4 (2)) is not built here: recorded as a deviation.

**Payback (D-NEW-THERM12-2, -5).** A firm bracket: energy below baseline at most
``ceil(max_slope x e_max)`` and at least ``floor(min_slope x e_min)``, where ``e_min`` is the
least surplus the hold can store (``delta_up`` at ``x_hi``, the steepest corner). Peak at most
``ceil(max_slope x u_max)``, where ``u_max`` is the most the controller can ever return per
minute. Recovery until the cold is returned at the certified rate, plus the settle tail.

**Bands.** The turn-up cells sit on the reduction surface's grid (`bind_turn_up`); a cell's curve
is its lowest slot's, as for reductions. Proposing bands for both directions jointly would move
the reduction surface, so it is not done (recorded with D-NEW-THERM12-4).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np

from gridq.contracts._base import Unknown, unknown
from gridq.contracts.thermal_flex import (
    EvidenceClass,
    ModelledBasis,
    NoTurnUpCapability,
    NoTurnUpReason,
    Payback,
    ThermalFlexAvailability,
    ThermalTurnUpAvailability,
    TurnUp,
    TurnUpCell,
    TurnUpGrid,
    TurnUpPoint,
    Unavailable,
    ZeroTurnUp,
    availability_ref,
)
from gridq.thermal.certificate import (
    HORIZON_MIN,
    K_GRID_MAX,
    MAX_DURATION_MIN,
    MIN_DURATION_MIN,
    SLOTS_PER_DAY,
    SlotAnswer,
    SlotEnvelope,
    _kw_by_duration,
)
from gridq.thermal.inputs import PlantInputs, SurfaceRequest
from gridq.thermal.plant import SETTLE_MARGIN_K, NumericPlant, max_slope, settle_minutes
from gridq.thermal.surface import MODEL, SurfaceResult, staircase

__all__ = [
    "TURN_UP_METHOD_VERSION",
    "TURN_UP_MODEL",
    "TurnUpCertificate",
    "TurnUpResult",
    "build_turn_up",
    "certify_turn_up",
    "dominating_surplus",
    "loop_down",
    "hall_down",
    "min_slope",
    "u_cap_up",
]

TURN_UP_MODEL: Final = f"{MODEL}.turn_up"
TURN_UP_METHOD_VERSION: Final = "1.0.0"

ReasonUp = Literal["capacity", "rate", "loop_band", "hall_band", "payback"]
_REASONS_UP: Final[tuple[ReasonUp, ...]] = ("capacity", "rate", "loop_band", "hall_band", "payback")
_WORDS_UP: Final = {
    "capacity": "the running chillers' capacity binds",
    "rate": "the IT-inlet rate-of-change limit binds",
    "loop_band": "the chilled-water setpoint band minimum binds",
    "hall_band": "the IT-inlet lower limit (binding band minimum, with the maximum-RH floor) binds",
    "payback": "the stored cold cannot be returned within the 48 h horizon: the running "
    "chillers' minimum part load leaves no room",
}
_CODE_UP: Final = {
    "capacity": NoTurnUpReason.NO_SPARE_CAPACITY,
    "rate": NoTurnUpReason.RATE_OF_CHANGE_LIMIT,
    "loop_band": NoTurnUpReason.NO_HEADROOM_ABOVE_LOWER_LIMITS,
    "hall_band": NoTurnUpReason.NO_HEADROOM_ABOVE_LOWER_LIMITS,
    "payback": NoTurnUpReason.NO_RETURN_WITHIN_HORIZON,
}


# --------------------------------------------------------------------------------------------
# Plant figures for the lower side
# --------------------------------------------------------------------------------------------


def loop_down(plant: NumericPlant) -> float:
    """How far the loop may fall below the setpoint (K), less the settle margin."""
    return plant.setpoint_c - plant.loop_min_c - SETTLE_MARGIN_K


def hall_down(plant: NumericPlant) -> float:
    """How far the IT inlet may fall below its lowest baseline (K), less the settle margin."""
    return plant.inlet_lo_c - plant.hall_floor_c - SETTLE_MARGIN_K


def u_cap_up(plant: NumericPlant) -> float:
    """Payback cap (kW): the rate limit, and the overshoot bound above baseline while the cold is
    returned, ``C_a^2 u / (UA C^2) <= over_allow`` (the mirror of `NumericPlant.u_cap`)."""
    over = min(plant.loop_max_c - plant.setpoint_c, plant.hall_ceiling_c - plant.inlet_hi_c)
    over = max(over - SETTLE_MARGIN_K, 0.0)
    return min(plant.f_rate, over * plant.ua * plant.c_total**2 / plant.c_hall**2)


def min_slope(plant: NumericPlant, t_lo: float, t_hi: float) -> float:
    """``min dP/dx`` over ``[0, capacity] x [t_lo, t_hi]``: at ``x = 0`` (``b4 >= 0``) and a
    temperature corner (``dP/dx`` is linear in ``T`` within a regime)."""
    best = math.inf
    for t, reg, mask in plant.curve.corners(np.array([t_lo]), np.array([t_hi])):
        if mask[0]:
            best = min(best, float(plant.curve.dp_dx(np.array(0.0), t, reg)[0]))
    return best


def _up_delta(
    plant: NumericPlant, x0: np.ndarray, t: np.ndarray, reg: np.ndarray, k: np.ndarray
) -> np.ndarray:
    """``delta_up`` with ``P(x0 + delta) - P(x0) = K``; ``inf`` where the slope is not positive."""
    b4 = plant.curve.coefficients[reg][..., 4]
    s = plant.curve.dp_dx(x0, t, reg)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = 2.0 * k / (s + np.sqrt(s * s + 4.0 * b4 * k))
    return np.where(s <= 0, np.inf, out)


def dominating_surplus(
    plant: NumericPlant, xl: np.ndarray, tl: np.ndarray, th: np.ndarray, k: np.ndarray
) -> np.ndarray:
    """``G_dom`` for rows (S,) at one minute and kW levels ``k`` (1, K) -> (S, K): the largest
    surplus over the temperature corners at the lowest load."""
    best = np.zeros((xl.shape[0], k.shape[1]))
    for t, reg, mask in plant.curve.corners(tl, th):
        g = _up_delta(plant, xl[:, None], t[:, None], reg[:, None], k)
        best = np.where(mask[:, None], np.maximum(best, g), best)
    return best


def _least_surplus(
    plant: NumericPlant, xh: np.ndarray, tl: np.ndarray, th: np.ndarray, k: float
) -> np.ndarray:
    """The smallest surplus a hold of ``k`` kW can store per minute: at the highest load and the
    steepest corner (the payback floor)."""
    best = np.full(xh.shape, np.inf)
    kk = np.full(xh.shape, k)
    for t, reg, mask in plant.curve.corners(tl, th):
        g = _up_delta(plant, xh, t, reg, kk)
        best = np.where(mask, np.minimum(best, g), best)
    return np.where(np.isfinite(best), best, 0.0)


# --------------------------------------------------------------------------------------------
# Capacity head and payback room (load_up)
# --------------------------------------------------------------------------------------------


def _min_head_up(
    plant: NumericPlant, x0: np.ndarray, cap: np.ndarray, t_lo: np.ndarray, t_hi: np.ndarray
) -> np.ndarray:
    best = np.full(np.shape(x0), np.inf)
    for t, reg, mask in plant.curve.corners(t_lo, t_hi):
        # P(cap) - P(x0) is `headroom` read the other way round.
        h = plant.curve.headroom(cap, x0, t, reg)
        best = np.where(mask, np.minimum(best, h), best)
    return best


def _load_up_bounds(
    plant: NumericPlant, env: SlotEnvelope
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Event head (1440,), certified payback rate (2880,) and the most the controller can ever
    return per minute (2880,), for the running units of the plant's own staging."""
    assert env.x_lo is not None and env.x_hi is not None
    assert env.t_lo is not None and env.t_hi is not None
    q, r, n_max = plant.unit_kwth, plant.min_plr, plant.n_chillers
    sl = slice(0, MAX_DURATION_MIN)
    xl, xh, tl, th = env.x_lo[sl], env.x_hi[sl], env.t_lo[sl], env.t_hi[sl]
    head = _min_head_up(plant, xh, plant.n_on(xh) * q, tl, th)
    for k in range(1, n_max + 1):
        kq = k * q
        inside = (xl <= kq) & (kq <= xh)
        cap = np.full(xl.shape, min(n_max, k + plant.standby) * q)
        h = _min_head_up(plant, np.full(xl.shape, kq), cap, tl, th)
        head = np.where(inside, np.minimum(head, h), head)
    head = np.where(xh > plant.capacity_kwth, -np.inf, head)

    # Payback room: extraction may fall to the running units' minimum part load. Least at the
    # bottom of each staging step (x_lo, and just above every edge kq).
    xl, xh = env.x_lo, env.x_hi
    room = xl - plant.n_on(xl) * r * q
    for k in range(1, n_max):
        kq = k * q
        inside = (xl <= kq) & (kq < xh)
        room = np.where(
            inside, np.minimum(room, kq - min(n_max, k + 1 + plant.standby) * r * q), room
        )
    cap_u = u_cap_up(plant)
    rate = np.minimum(np.maximum(room, 0.0), cap_u)
    most = np.minimum(np.maximum(xh - plant.n_on(xl) * r * q, 0.0), cap_u)
    return head, rate, most


# --------------------------------------------------------------------------------------------
# The sweep
# --------------------------------------------------------------------------------------------


def _held(a: np.ndarray | None) -> np.ndarray:
    if a is None:
        raise ValueError("only a known envelope is certified")
    return a


def _sweep_up(
    plant: NumericPlant,
    envs: Sequence[SlotEnvelope],
    head: np.ndarray,
    rcum: np.ndarray,
    kgrid: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """``dmax[s, j]``: the longest certified turn-up at ``kgrid[j]`` in slot ``s``, and the index
    into `_REASONS_UP` of the check that ended it."""
    x_lo = np.stack([_held(e.x_lo) for e in envs])
    t_lo = np.stack([_held(e.t_lo) for e in envs])
    t_hi = np.stack([_held(e.t_hi) for e in envs])
    s_n, k_n = len(envs), len(kgrid)
    k = kgrid[None, :].astype(float)
    c, ca, cw = plant.c_total, plant.c_hall, plant.c_loop
    lam = plant.lam
    decay = math.exp(-lam * 60.0)
    room_left = rcum[:, -1:] - rcum
    l_down, h_down = loop_down(plant), hall_down(plant)
    e = np.zeros((s_n, k_n))
    d = np.zeros((s_n, k_n))
    alive = np.ones((s_n, k_n), dtype=bool)
    dmax = np.full((s_n, k_n), MAX_DURATION_MIN, dtype=np.int32)
    why = np.full((s_n, k_n), -1, dtype=np.int8)
    for m in range(MAX_DURATION_MIN):
        g = dominating_surplus(plant, x_lo[:, m], t_lo[:, m], t_hi[:, m], k)
        bad_g = ~np.isfinite(g)
        g = np.where(bad_g, 0.0, g)
        e = e + g * 60.0
        d_inf = g / (cw * lam)
        d = d_inf + (d - d_inf) * decay
        checks = (
            bad_g | (k > head[:, m : m + 1]),
            g > plant.f_rate,
            (e + ca * d) / c > l_down,
            e / c > h_down,
            e > room_left[:, m + 1 : m + 2],
        )
        fail = np.zeros_like(alive)
        code = np.full((s_n, k_n), -1, dtype=np.int8)
        for i, chk in reversed(list(enumerate(checks))):
            code = np.where(chk, i, code)
            fail |= chk
        new = fail & alive
        if new.any():
            dmax[new] = m
            why[new] = code[new]
            alive &= ~fail
            if not alive.any():
                break
    dmax = np.minimum.accumulate(dmax, axis=1)
    return dmax, why


# --------------------------------------------------------------------------------------------
# The certificate
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class TurnUpCertificate:
    """The certified turn-up slots of one plant, on the reduction certificate's envelopes."""

    plant: NumericPlant
    envelopes: tuple[SlotEnvelope, ...]
    answers: tuple[SlotAnswer, ...]
    #: Per slot: the code (into `_REASONS_UP`) that ended the 15-minute 1 kW hold, or -1.
    why: tuple[int, ...]
    kw: np.ndarray  # (certified, 1441)
    rcum: np.ndarray  # (certified, 2881) cumulative certified payback, kJ
    most: np.ndarray  # (certified, 2880) most the controller can return per minute, kW
    certified: tuple[int, ...]

    def answer(self, season_index: int, slot: int) -> SlotAnswer:
        return self.answers[season_index * SLOTS_PER_DAY + slot]

    def surplus_path(self, index: int, duration_min: int, kw: int) -> np.ndarray:
        """``G_dom`` minute by minute for a hold of ``kw`` from a start in slot ``index``."""
        env = self.envelopes[index]
        sl = slice(0, duration_min)
        return dominating_surplus(
            self.plant,
            _held(env.x_lo)[sl],
            _held(env.t_lo)[sl],
            _held(env.t_hi)[sl],
            np.array([[float(kw)]]),
        )[:, 0]

    def payback(
        self, season_index: int, slots: Sequence[int], duration_min: int, kw: int
    ) -> Payback:
        """The declared payback for an increase of ``kw`` for ``duration_min`` from any start in
        ``slots``: the bracket, peak and recovery described in the module docstring."""
        p = self.plant
        e_max, e_min, g_peak, u_peak, rec = 0.0, math.inf, 0.0, 0.0, 0
        t_lo, t_hi = math.inf, -math.inf
        for s in slots:
            i = season_index * SLOTS_PER_DAY + s
            env = self.envelopes[i]
            assert env.x_hi is not None and env.t_lo is not None and env.t_hi is not None
            t_lo, t_hi = min(t_lo, float(env.t_lo.min())), max(t_hi, float(env.t_hi.max()))
            row = self.certified.index(i)
            g = self.surplus_path(i, duration_min, kw)
            e = float(np.cumsum(g * 60.0)[-1])
            sl = slice(0, duration_min)
            low = _least_surplus(p, env.x_hi[sl], env.t_lo[sl], env.t_hi[sl], float(kw))
            e_low = float(np.sum(low * 60.0))
            rcum = self.rcum[row]
            need = rcum[duration_min] + e
            t_clear = int(np.searchsorted(rcum, need - 1e-9, side="left"))
            if t_clear > HORIZON_MIN:
                raise AssertionError("a certified turn-up point must pay back within the horizon")
            most = self.most[row][duration_min:t_clear]
            u_max = float(most.max()) if most.size else 0.0
            ret = np.diff(rcum)[duration_min:t_clear] / 60.0
            r_max = float(ret.max()) if ret.size else 0.0
            d0 = max(float(g.max()), r_max) * p.c_hall / (p.ua * p.c_total)
            rec = max(rec, t_clear - duration_min + settle_minutes(p, d0))
            e_max, e_min = max(e_max, e), min(e_min, e_low)
            g_peak, u_peak = max(g_peak, float(g.max())), max(u_peak, u_max)
        hi_slope, lo_slope = max_slope(p, t_lo, t_hi), min_slope(p, t_lo, t_hi)
        energy = math.ceil(e_max / 3600.0 * hi_slope)
        floor_kwh = min(energy, max(0, math.floor(e_min / 3600.0 * lo_slope)))
        peak = max(1, math.ceil(u_peak * hi_slope))
        rec = max(rec, 1)
        while energy * 60 > peak * rec + 59:
            rec += 1
        return Payback(energy_kwh=energy, min_energy_kwh=floor_kwh, peak_kw=peak, recovery_min=rec)


def certify_turn_up(
    plant: NumericPlant, envelopes: Sequence[SlotEnvelope], unknown_at: Sequence[str | None]
) -> TurnUpCertificate:
    """Certify turn-up on every slot the reduction certificate certified (``unknown_at[i]`` is
    the reduction certificate's unknown reason for slot ``i``, or ``None``)."""
    good = [i for i, why in enumerate(unknown_at) if why is None]
    answers: list[SlotAnswer] = [
        SlotAnswer("unknown", None, why) if why is not None else SlotAnswer("zero_flex", None, None)
        for why in unknown_at
    ]
    whys = [-1] * len(envelopes)
    kw = np.zeros((len(good), MAX_DURATION_MIN + 1), dtype=np.int64)
    rcum = np.zeros((len(good), HORIZON_MIN + 1))
    most = np.zeros((len(good), HORIZON_MIN))
    if good:
        envs = [envelopes[i] for i in good]
        bounds = [_load_up_bounds(plant, env) for env in envs]
        head = np.stack([b[0] for b in bounds])
        rate = np.stack([b[1] for b in bounds])
        most = np.stack([b[2] for b in bounds])
        rcum = np.concatenate([np.zeros((len(envs), 1)), np.cumsum(rate * 60.0, axis=1)], axis=1)
        k_top = math.floor(min(float(np.max(head[:, :MIN_DURATION_MIN].min(axis=1))), 1e9))
        if k_top >= 1:
            step = max(1, math.ceil(k_top / K_GRID_MAX))
            kgrid = np.arange(step, k_top + 1, step, dtype=np.int64)
            dmax, why = _sweep_up(plant, envs, head, rcum, kgrid)
            kw = _kw_by_duration(dmax, kgrid)
            first = why[:, 0]
        else:
            first = np.zeros(len(envs), dtype=np.int8)
        for row, i in enumerate(good):
            if kw[row, MIN_DURATION_MIN] >= 1:
                answers[i] = SlotAnswer("flex", kw[row], None)
                continue
            code = int(first[row]) if int(first[row]) >= 0 else 0
            whys[i] = code
            answers[i] = SlotAnswer(
                "zero_flex",
                None,
                f"no 1 kW turn-up of {MIN_DURATION_MIN} min is firm from every start: "
                f"{_WORDS_UP[_REASONS_UP[code]]}",
            )
    return TurnUpCertificate(
        plant=plant,
        envelopes=tuple(envelopes),
        answers=tuple(answers),
        why=tuple(whys),
        kw=kw,
        rcum=rcum,
        most=most,
        certified=tuple(good),
    )


# --------------------------------------------------------------------------------------------
# The companion surface
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnUpResult:
    turn_up: ThermalTurnUpAvailability
    certificate: TurnUpCertificate | None


def _turn_up_hash(surface: ThermalFlexAvailability) -> str:
    payload = {
        "model": TURN_UP_MODEL,
        "method_version": TURN_UP_METHOD_VERSION,
        "reduction": surface.content_hash(),
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cell(
    cert: TurnUpCertificate,
    si: int,
    slots: Sequence[int],
    reduction_cell: object,
) -> TurnUp | ZeroTurnUp | Unavailable | Unknown:
    if isinstance(reduction_cell, Unavailable):
        return reduction_cell
    answers = [cert.answer(si, s) for s in slots]
    for kind in ("unknown", "zero_flex"):
        hit = sorted({a.reason or kind for a in answers if a.status == kind})
        if hit:
            words = "; ".join(hit)
            return (
                unknown(words)
                if kind == "unknown"
                else ZeroTurnUp(kind="zero_turn_up", reason=words)
            )
    curve = np.min(
        np.stack([a.kw_by_duration for a in answers if a.kw_by_duration is not None]), axis=0
    )
    pts = staircase(curve)
    if not pts:
        return ZeroTurnUp(
            kind="zero_turn_up",
            reason=(
                f"no 1 kW turn-up of {MIN_DURATION_MIN} min is firm from every start in the band"
            ),
        )
    return TurnUp(
        kind="turn_up",
        curve=tuple(
            TurnUpPoint(duration_min=d, increase_kw=k, payback=cert.payback(si, slots, d, k))
            for d, k in pts
        ),
    )


def build_turn_up(
    inputs: PlantInputs, request: SurfaceRequest, reduction: SurfaceResult
) -> TurnUpResult:
    """The IC-11 1.2.0 turn-up surface that extends ``reduction.surface``, from the same plant,
    drivers and envelopes. Evidence class ``modelled``; synthetic exactly when the reduction
    surface is. An unresolved plant gives an ``unknown`` turn-up; a plant with turn-up in no
    cell gives `NoTurnUpCapability` with the reason of its most common binding check."""
    surface = reduction.surface
    if inputs.site_id != surface.site_id and not surface.site_id.startswith("SYNTHETIC-"):
        raise ValueError("the plant inputs name another site")
    cert: TurnUpCertificate | None = None
    turn_up: TurnUpGrid | NoTurnUpCapability | Unknown
    base = reduction.certificate
    if base is None:
        turn_up = unknown("the plant is not resolved, so turn-up is not assessed")
    else:
        unknown_at = [a.reason if a.status == "unknown" else None for a in base.answers]
        cert = certify_turn_up(base.plant, base.envelopes, unknown_at)
        bands = {b.band_id: b for b in surface.bands}
        seasons = {s.season_id: i for i, s in enumerate(surface.seasons)}
        cells = []
        for c in surface.cells:
            b = bands[c.band_id]
            slots = range(b.start_minute // 30, b.end_minute // 30)
            cells.append(
                TurnUpCell(
                    season_id=c.season_id,
                    band_id=c.band_id,
                    availability=_cell(cert, seasons[c.season_id], slots, c.availability),
                )
            )
        kinds = {c.availability.kind for c in cells}
        if kinds == {"unknown"}:
            turn_up = unknown(
                "; ".join(
                    sorted(
                        {
                            c.availability.reason
                            for c in cells
                            if isinstance(c.availability, Unknown)
                        }
                    )
                )
            )
        elif not kinds & {"turn_up", "unknown"}:
            codes = Counter(cert.why[i] for i in cert.certified if cert.why[i] >= 0)
            if codes:
                top = _REASONS_UP[codes.most_common(1)[0][0]]
                turn_up = NoTurnUpCapability(
                    kind="no_turn_up_capability",
                    reason_code=_CODE_UP[top],
                    detail=f"no 1 kW turn-up of {MIN_DURATION_MIN} min is firm from any start "
                    f"in any offered cell: {_WORDS_UP[top]}",
                )
            else:
                turn_up = NoTurnUpCapability(
                    kind="no_turn_up_capability",
                    reason_code=NoTurnUpReason.NO_CONTROLLABLE_INCREASE,
                    detail="no cell is offered",
                )
        else:
            turn_up = TurnUpGrid(kind="turn_up_grid", response=inputs.response, cells=tuple(cells))
    assert isinstance(surface.evidence, ModelledBasis)
    model = TURN_UP_MODEL
    if reduction.stand_ins:
        model = f"{model} [stand-ins: {', '.join(reduction.stand_ins)}]"
    out = ThermalTurnUpAvailability(
        turn_up_id=f"{request.surface_id}-TURN-UP",
        site_id=surface.site_id,
        record_class=surface.record_class,
        reduction=availability_ref(surface),
        issued_at=surface.issued_at,
        valid_from=surface.valid_from,
        valid_until=surface.valid_until,
        evidence_class=EvidenceClass.MODELLED,
        evidence=ModelledBasis(
            kind="modelled",
            model=model,
            model_version=TURN_UP_METHOD_VERSION,
            input_hash=_turn_up_hash(surface),
            calibration_evidence=surface.evidence.calibration_evidence,
        ),
        turn_up=turn_up,
    )
    return TurnUpResult(out, cert)
