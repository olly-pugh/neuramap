"""Live admission of a pre-cool (D-NEW-THERM12-3, layer 2): refuse an increase that would take
the **measured** point outside the binding band.

The contract check (`check_turn_up_instruction`, layer 1) judges an instruction against the
declared curve, which is certified from rest (the plant on its baseline). A plant that is already
cold (a pre-cool just ended, a payback under way, a cold measured inlet) has less room. Admission
adds the plant's live state:

1. the contract check, whose reasons are kept;
2. telemetry unknown or older than the controller's `STALE_AFTER` (WP-THERM-05, two minutes; one
   staleness rule for both directions, D-NEW-THERM12-6): ``telemetry_loss``;
3. a start before the current payback ends: ``rebound_recovery_in_progress``;
4. a prediction by superposition (the plant is linear): the forced response to the dominating
   surplus of the start slot, from rest (the certificate's own recursion), plus the free decay
   of the measured state. The baseline inlet is not measured, so both ends of its band are
   tried and the worse taken for each node;
5. ``it_safety_limit`` if the predicted loop at any minute end of the hold, or its bound after
   the hold, falls below the loop band minimum plus the settle margin; if the inlet bound
   ``min(a0, lowest predicted loop)`` (the hall is cooled only through the loop) falls below
   the binding-band and humidity floor plus the margin; or if the free decay's inlet rate plus
   the forced rate can exceed the rate-of-change limit. For the rate the free decay is that of
   the departure the measurement proves, from the nearest end of the baseline band (none when
   the inlet reads inside it): a hall resting at the top of its band is not a 2 K disturbance,
   and the certificate likewise bounds only the rate an event adds to the baseline's own.

From rest the prediction is the certificate's, so admission at rest agrees with the contract
check (tested). Admission never widens what the contract allows.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

from gridq.contracts._base import NotApplicable, Unknown
from gridq.contracts.thermal_flex import (
    CLOCK,
    ResponseReason,
    ThermalFlexAvailability,
    ThermalTurnUpAvailability,
    TurnUpCheck,
    TurnUpInstruction,
    check_turn_up_instruction,
)
from gridq.thermal.certificate import SLOTS_PER_DAY
from gridq.thermal.controller import STALE_AFTER
from gridq.thermal.plant import SETTLE_MARGIN_K
from gridq.thermal.turn_up import TurnUpCertificate

__all__ = ["STALE_AFTER", "MeasuredState", "admit", "predicted_minima"]


@dataclass(frozen=True)
class MeasuredState:
    """The plant's measured point: the IT inlet (at the binding band's point) and the
    chilled-water loop, in tenths of a degree, at ``at`` (UTC)."""

    at: datetime
    inlet_tenths_c: int
    loop_tenths_c: int


@dataclass(frozen=True)
class Minima:
    """Lowest predicted absolute loop and inlet (°C), and the largest inlet rate (°C/h)."""

    loop_c: float
    inlet_c: float
    rate_c_per_h: float


def _slot_index(surface: ThermalFlexAvailability, start: datetime) -> int:
    local = start.astimezone(ZoneInfo(CLOCK))
    si = next(i for i, s in enumerate(surface.seasons) if local.month in s.months)
    return si * SLOTS_PER_DAY + (local.hour * 60 + local.minute) // 30


def predicted_minima(
    surface: ThermalFlexAvailability,
    certificate: TurnUpCertificate,
    instruction: TurnUpInstruction,
    state: MeasuredState,
) -> Minima | None:
    """The prediction of step 4, or ``None`` when the start slot was not certified."""
    index = _slot_index(surface, instruction.start)
    if index not in certificate.certified:
        return None
    p = certificate.plant
    g = certificate.surplus_path(index, instruction.duration_min, instruction.increase_kw)
    c, ca, cw, lam = p.c_total, p.c_hall, p.c_loop, p.lam
    decay = math.exp(-lam * 60.0)
    # Forced response from rest (magnitudes: stored cold e, imbalance d >= 0): the loop's cold at
    # each minute end, exactly as the certificate's sweep.
    e, d = 0.0, 0.0
    loop_cold = np.zeros(g.size + 1)
    for m, gm in enumerate(g):
        e += gm * 60.0
        d_inf = gm / (cw * lam)
        d = d_inf + (d - d_inf) * decay
        loop_cold[m + 1] = (e + ca * d) / c
    minutes = np.arange(g.size + 1)
    w0 = state.loop_tenths_c / 10.0 - p.setpoint_c
    worst_loop, worst_inlet = math.inf, math.inf
    for baseline in (p.inlet_lo_c, p.inlet_hi_c):
        a0 = state.inlet_tenths_c / 10.0 - baseline
        e0 = cw * w0 + ca * a0
        d0 = a0 - w0
        w_free = (e0 - ca * d0 * np.exp(-lam * 60.0 * minutes)) / c
        w = w_free - loop_cold
        # After the hold the forced cold only falls; the free part moves monotonically to e0 / C.
        tail = min(float(w_free[-1]), e0 / c) - float(loop_cold[-1])
        w_low = min(float(w.min()), tail)
        worst_loop = min(worst_loop, p.setpoint_c + w_low)
        worst_inlet = min(worst_inlet, baseline + min(a0, w_low))
    inlet = state.inlet_tenths_c / 10.0
    proven = inlet - min(max(inlet, p.inlet_lo_c), p.inlet_hi_c)
    free_rate = p.ua * abs(proven - w0) / ca * 3600.0
    worst_rate = free_rate + float(g.max(initial=0.0)) * 3600.0 / c
    return Minima(worst_loop, worst_inlet, worst_rate)


def admit(
    surface: ThermalFlexAvailability,
    turn_up: ThermalTurnUpAvailability,
    certificate: TurnUpCertificate,
    instruction: TurnUpInstruction,
    state: MeasuredState | Unknown,
    recovering_until: datetime | NotApplicable,
    now: datetime,
) -> TurnUpCheck:
    """Admit or refuse an increase on the plant's live state (module docstring)."""
    check = check_turn_up_instruction(surface, turn_up, instruction)
    if ResponseReason.WRONG_SITE_OR_SURFACE in check.reasons:
        return check
    reasons = set(check.reasons)
    if isinstance(state, Unknown) or now - state.at > STALE_AFTER:
        reasons.add(ResponseReason.TELEMETRY_LOSS)
    if isinstance(recovering_until, datetime) and instruction.start < recovering_until:
        reasons.add(ResponseReason.REBOUND_RECOVERY_IN_PROGRESS)
    if isinstance(state, MeasuredState) and ResponseReason.TELEMETRY_LOSS not in reasons:
        low = predicted_minima(surface, certificate, instruction, state)
        p = certificate.plant
        if low is None or (
            low.loop_c < p.loop_min_c + SETTLE_MARGIN_K
            or low.inlet_c < p.hall_floor_c + SETTLE_MARGIN_K
            or low.rate_c_per_h > p.rate_c_per_h
        ):
            reasons.add(ResponseReason.IT_SAFETY_LIMIT)
    return TurnUpCheck(ok=not reasons, reasons=tuple(sorted(reasons)), answer=check.answer)
