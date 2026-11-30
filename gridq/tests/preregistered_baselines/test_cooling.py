"""WP-LEDGER-04: the cooling counterfactual, Path E (``cooling_flex_baseline_method_v1.md``).

A synthetic site whose plant power follows a known two-regime law in IT load and dry bulb, with
a regime change at 10 C and deterministic noise. The tests check that the fit recovers the law and
the change point, that every exclusion and validity rule removes exactly what the method says,
and the same-day adjustment, its cap and its reuse. All records are synthetic fixtures.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest
from _baseline_support import SITE, ic11_surface, iso, series
from pydantic import ValidationError

from gridq.contracts._base import NotApplicable
from gridq.contracts.thermal_flex import (
    FlexAcknowledgement,
    FlexInstruction,
    ThermalFlexAvailability,
    availability_ref,
)
from gridq.preregistered_baselines.cooling import (
    CoolingPlanBinding,
    FlexEvent,
    PlantStateSpan,
    event_baseline,
    fit_model_card,
    fold_of,
    same_day_adjustment,
)
from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    COOLING_METHOD_ID,
    IMPORT_REDUCTION_METHOD_ID,
    registration_for,
)

P_PT = "chiller.ch-1.active_power.operational_meter.whole"
L_PT = "it_load.hall-1.active_power.operational_meter.whole"
T_PT = "site_boundary.wx.temperature.scada.ambient"
SP_PT = "chiller.ch-1.temperature.setpoint_echo.supply"

START = datetime(2027, 1, 26, tzinfo=UTC)
END = datetime(2027, 3, 4, tzinfo=UTC)
MINUTES = (END - START) // timedelta(minutes=1)
EPOCH = datetime(2027, 3, 1, tzinfo=UTC)
T_STAR = 10.0
#: The law, continuous at T*: below, P = 50 + 0.2 L + 2 T; at or above, P = -10 + 0.2 L + 8 T
#: (kW, C). Free cooling flattens the temperature response below T*.
LOW, HIGH = (50.0, 0.2, 2.0), (-10.0, 0.2, 8.0)
#: A level shift on the event days, in kW, that the same-day adjustment should see.
SHIFT = {date(2027, 3, 1): 15.0, date(2027, 3, 2): 40.0, date(2027, 3, 3): 80.0}

UNSYNC_P = datetime(2027, 2, 13, 4, tzinfo=UTC)  # 2 intervals lost on P
LOOSE_L = datetime(2027, 2, 15, 6, tzinfo=UTC)  # clock bound 40 s: 2 intervals lost on L
BAD3 = datetime(2027, 2, 14, 10, tzinfo=UTC)  # 3 inaccurate minutes: interval lost
BAD2 = datetime(2027, 2, 14, 11, tzinfo=UTC)  # 2 inaccurate minutes: 13 valid, kept
P_GAP = (datetime(2027, 3, 3, 16, tzinfo=UTC), datetime(2027, 3, 3, 17, 15, tzinfo=UTC))


def _truth(load: np.ndarray, temp: np.ndarray) -> np.ndarray:
    lo = LOW[0] + LOW[1] * load + LOW[2] * temp
    hi = HIGH[0] + HIGH[1] * load + HIGH[2] * temp
    return np.where(temp < T_STAR, lo, hi)


def _signals() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    k = np.arange(MINUTES)
    hours = k / 60.0
    days = hours / 24.0
    rng = np.random.default_rng(20261126)  # deterministic synthetic noise
    load = 800 + 100 * np.sin(2 * math.pi * hours / 24) + 50 * np.sin(2 * math.pi * days / 7)
    temp = 9 + 6 * np.sin(2 * math.pi * (hours - 9) / 24) + 3 * np.sin(2 * math.pi * days / 5.3)
    power = _truth(load, temp) + rng.normal(0.0, 5.0, MINUTES)
    for d, kw in SHIFT.items():
        lo = (datetime(d.year, d.month, d.day, tzinfo=UTC) - START) // timedelta(minutes=1)
        power[lo : lo + 1440] += kw
    return power, load, temp


@pytest.fixture(scope="module")
def telemetry():
    power, load, temp = _signals()
    blocks = MINUTES // 30

    def idx(t: datetime) -> int:
        return (t - START) // timedelta(minutes=1)

    def p(t: datetime):
        w = round(power[idx(t)] * 1000)
        if P_GAP[0] <= t < P_GAP[1]:
            return None
        if BAD3 <= t < BAD3 + timedelta(minutes=3) or BAD2 <= t < BAD2 + timedelta(minutes=2):
            return (w, "inaccurate")
        return w

    return [
        series(P_PT, START, blocks, p, unsynchronised=[UNSYNC_P]),
        series(
            L_PT, START, blocks, lambda t: round(load[idx(t)] * 1000), offset_ms={LOOSE_L: 40_000}
        ),
        series(T_PT, START, blocks, lambda t: round(temp[idx(t)] * 1000)),
        series(SP_PT, START, blocks, lambda t: 7_000),
    ]


def plan(**changes) -> CoolingPlanBinding:
    data = {
        "kind": "cooling_plan_binding",
        "record_class": "synthetic_fixture",
        "site_id": SITE,
        "method_hash": COOLING_METHOD_HASH,
        "path": "E",
        "plant_power": [P_PT],
        "it_load": [L_PT],
        "dry_bulb": T_PT,
        "driving_ambient": T_PT,
        "heat_rejection_evaporative": False,
        "differential_pressure_controlled": False,
        "setpoint_bounds": [
            {"point": SP_PT, "min_millidegree_c": 6_500, "max_millidegree_c": 7_500}
        ],
        "first_valid_day": "2027-01-26",
    }
    data.update(changes)
    return CoolingPlanBinding.model_validate_json(json.dumps(data))


def surface(**changes) -> ThermalFlexAvailability:
    return ThermalFlexAvailability.model_validate_json(json.dumps(ic11_surface(**changes)))


SURFACE = surface()
REG = registration_for(COOLING_METHOD_ID)


def event(n: int, start: datetime, minutes: int, issued: datetime, s=SURFACE, response=None):
    instruction = FlexInstruction.model_validate_json(
        json.dumps(
            {
                "contract": "IC-11",
                "contract_version": "1.0.0",
                "instruction_id": f"ic11-synthetic-ledger04-{n}",
                "site_id": SITE,
                "availability": availability_ref(s).model_dump(mode="json"),
                "issued_at": iso(issued),
                "issuer_role": "neura_dispatch",
                "issuer_id": "svc-synthetic-dispatch",
                "on_behalf_of": "dno",
                "stream": "LOCAL_FLEX_PICLO",
                "reduction_kw": 200,
                "start": iso(start),
                "duration_min": minutes,
                "ack_deadline": iso(start),
            }
        )
    )
    ack = FlexAcknowledgement.model_validate_json(
        json.dumps(
            {
                "contract": "IC-11",
                "contract_version": "1.0.0",
                "ack_id": f"ic11-synthetic-ledger04-ack-{n}",
                "instruction_id": instruction.instruction_id,
                "instruction_hash": instruction.content_hash(),
                "acknowledged_at": iso(issued + timedelta(minutes=1)),
                "responder_id": "thermaflex-synthetic",
                "response": response or {"kind": "accepted"},
            }
        )
    )
    return FlexEvent(kind="flex_event", instruction=instruction, acknowledgement=ack)


def _t(month: int, day: int, h: int, mi: int = 0) -> datetime:
    return datetime(2027, month, day, h, mi, tzinfo=UTC)


#: In training: 11:30Z issue, 12:00Z start, 60 min; winter afternoon declares a 90 min recovery.
TRAINING_EVENT = event(1, _t(2, 10, 12), 60, _t(2, 10, 11, 30))
MAINTENANCE = PlantStateSpan(
    kind="plant_state_span",
    state="b09_maintenance",
    start=_t(2, 12, 8),
    end=_t(2, 12, 10),
    source="synthetic fixture: BMS maintenance flag",
)
EV_MAR1 = event(2, _t(3, 1, 14), 60, _t(3, 1, 13, 30))
EV_MAR1_LATER = event(3, _t(3, 1, 16), 10, _t(3, 1, 15, 55))
EV_MAR2 = event(4, _t(3, 2, 14), 60, _t(3, 2, 13, 30))
EV_MAR3 = event(5, _t(3, 3, 14), 60, _t(3, 3, 13, 30))
EV_MAR3_GAP = event(6, _t(3, 3, 20), 60, _t(3, 3, 19, 30))


def fit(telemetry, p=None, s=SURFACE, **kw):
    args = {
        "registration": REG,
        "stream": "LOCAL_FLEX_PICLO",
        "plan": p or plan(),
        "surface": s,
        "telemetry": telemetry,
        "events": [TRAINING_EVENT],
        "plant_states": [MAINTENANCE],
        "epoch_start": EPOCH,
    }
    args.update(kw)
    return fit_model_card(**args)


@pytest.fixture(scope="module")
def card(telemetry):
    return fit(telemetry)


def adjust(card, telemetry, ev, others=(), states=(), p=None, earlier=None):
    return same_day_adjustment(
        card=card,
        plan=p or plan(),
        surface=SURFACE,
        telemetry=telemetry,
        event=ev,
        other_events=list(others),
        plant_states=list(states),
        earlier_same_day=earlier,
    )


# --------------------------------------------------------------------------------------------
# Fit, selection and gates (sections 6 to 8)
# --------------------------------------------------------------------------------------------


def test_training_window_and_eligible_intervals(card):
    assert card.training_cutoff == EPOCH - timedelta(hours=72)
    assert card.window_start == START
    total = (card.training_cutoff - START) // timedelta(minutes=15)
    recovery = TRAINING_EVENT.recovery_min(SURFACE)
    assert recovery == 180  # declared 90, floored at 180 (section 11.4)
    contaminated = (_t(2, 10, 13) + timedelta(minutes=recovery) - _t(2, 10, 11, 30)) // timedelta(
        minutes=15
    )
    assert contaminated == 18
    lost = contaminated + 8 + 2 + 2 + 1  # event, maintenance, unsynchronised, loose clock, BAD3
    assert card.eligible_intervals == total - lost


def test_fit_recovers_the_law_and_the_change_point(card):
    assert card.status == "model" and card.reasons == ()
    assert card.chosen_form == "C1"
    assert card.t_star_c == T_STAR
    below, above = card.regimes
    assert below.regime == "below_t_star" and above.regime == "at_or_above_t_star"
    for fitted, true in ((below.coefficients, LOW), (above.coefficients, HIGH)):
        assert fitted[1] == pytest.approx(true[1], abs=0.01)
        assert fitted[2] == pytest.approx(true[2], abs=0.2)
    assert [g.gate for g in card.gates] == ["G1", "G2", "G3"]
    assert all(g.passed for g in card.gates)
    assert card.driving_ambient == "Q-10" and card.capacity_cap_kw == 1800
    assert isinstance(card.minimum_verifiable_kw, NotApplicable)
    assert card.preregistration.status == "synthetic"


def test_candidates_and_cells_are_reported(card):
    assert [c.form for c in card.candidates] == ["C1", "C2", "C3"]
    assert all(c.fitted and c.admissible for c in card.candidates)
    winter = [c for c in card.cells if c.season_id == "winter"]
    assert len(winter) == 5 and all(c.passed for c in winter)
    assert all(c.hours == 0 and not c.passed for c in card.cells if c.season_id != "winter")


def test_without_free_cooling_there_is_one_regime(telemetry):
    s = surface(topology=["air_cooled_chillers", "crah_crac"])
    c = fit(telemetry, s=s, events=[event(1, _t(2, 10, 12), 60, _t(2, 10, 11, 30), s=s)])
    assert isinstance(c.t_star_c, NotApplicable)
    assert [r.regime for r in c.regimes] == ["single"]


def test_g1_refuses_a_short_window(telemetry):
    c = fit(telemetry, epoch_start=datetime(2027, 2, 1, tzinfo=UTC))
    assert c.status == "no_model" and c.reasons[0].startswith("G1")
    assert isinstance(c.chosen_form, NotApplicable)


def test_fit_is_deterministic(telemetry, card):
    assert fit(telemetry).content_hash() == card.content_hash()


def test_fold_assignment():
    assert fold_of(datetime(1970, 1, 1, tzinfo=UTC)) == 0
    assert fold_of(datetime(1970, 1, 8, tzinfo=UTC)) == 1
    assert fold_of(datetime(1970, 2, 5, tzinfo=UTC)) == 0


# --------------------------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------------------------


def test_path_t_and_wrong_points_are_refused():
    with pytest.raises(ValidationError, match="Path T"):
        plan(path="T")
    with pytest.raises(ValidationError, match="IT load"):
        plan(it_load=[P_PT])


def test_ambient_must_match_heat_rejection(telemetry):
    with pytest.raises(ValueError, match="wet bulb"):
        fit(telemetry, p=plan(heat_rejection_evaporative=True))


def test_only_the_registered_cooling_method_runs(telemetry):
    with pytest.raises(ValueError, match="cooling_baseline_method v1 only"):
        fit(telemetry, registration=registration_for(IMPORT_REDUCTION_METHOD_ID))
    with pytest.raises(ValueError, match="another method version"):
        fit(telemetry, p=plan(method_hash="sha256:" + "1" * 64))


def test_the_plan_names_every_series_read(telemetry):
    with pytest.raises(ValueError, match="missing"):
        fit(telemetry[:3])


def test_a_rejected_instruction_is_not_an_event():
    rejected = {
        "kind": "rejected",
        "reason_code": "it_safety_limit",
        "detail": "synthetic: refused",
    }
    with pytest.raises(ValidationError, match="not an event"):
        event(9, _t(3, 1, 14), 60, _t(3, 1, 13, 30), response=rejected)


# --------------------------------------------------------------------------------------------
# Same-day adjustment (10.2) and the adjusted baseline (10.1, 8.4)
# --------------------------------------------------------------------------------------------


def test_adjustment_is_the_mean_reference_residual(card, telemetry):
    a = adjust(card, telemetry, EV_MAR1)
    assert a.status == "applied" and a.reasons == ()
    assert a.reference_start == _t(3, 1, 10) and a.reference_end == _t(3, 1, 13)
    assert a.valid_reference_intervals == 12
    assert a.adjustment_kw == pytest.approx(SHIFT[date(2027, 3, 1)], abs=1.5)
    assert not a.baseline_suspect


def test_adjustment_is_capped_at_ten_percent(card, telemetry):
    a = adjust(card, telemetry, EV_MAR2)
    assert a.status == "applied"
    assert a.raw_kw == pytest.approx(40.0, abs=5.0)
    assert a.adjustment_kw == a.cap_kw < a.raw_kw
    assert not a.baseline_suspect


def test_more_than_twice_the_cap_is_suspect(card, telemetry):
    a = adjust(card, telemetry, EV_MAR3)
    assert a.adjustment_kw == a.cap_kw and a.baseline_suspect


def test_fewer_than_eight_valid_reference_intervals_gives_zero(card, telemetry):
    a = adjust(card, telemetry, EV_MAR3_GAP)
    assert a.status == "zero" and a.adjustment_kw == 0
    assert a.valid_reference_intervals == 7
    assert "condition 1" in a.reasons[0]


def test_controller_not_in_baseline_or_a_flag_gives_zero(card, telemetry):
    for state in ("b10_not_baseline", "b07_fault", "b08_override", "b09_maintenance"):
        span = PlantStateSpan(
            kind="plant_state_span",
            state=state,
            start=_t(3, 1, 11),
            end=_t(3, 1, 11, 5),
            source="synthetic fixture",
        )
        a = adjust(card, telemetry, EV_MAR1, states=[span])
        assert a.status == "zero" and a.adjustment_kw == 0, state


def test_setpoint_outside_its_bounds_gives_zero(telemetry):
    p = plan(
        setpoint_bounds=[{"point": SP_PT, "min_millidegree_c": 7_100, "max_millidegree_c": 7_500}]
    )
    c = fit(telemetry, p=p)
    a = adjust(c, telemetry, EV_MAR1, p=p)
    assert a.status == "zero" and "condition 3" in a.reasons[0]


def test_differential_pressure_control_gives_zero(telemetry):
    p = plan(differential_pressure_controlled=True)
    c = fit(telemetry, p=p)
    a = adjust(c, telemetry, EV_MAR1, p=p)
    assert a.status == "zero" and "B-03" in a.reasons[0]


def test_another_events_span_gives_zero(card, telemetry):
    later_but_issued_early = event(7, _t(3, 1, 18), 30, _t(3, 1, 11))
    a = adjust(card, telemetry, EV_MAR1, others=[later_but_issued_early])
    assert a.status == "zero" and "another event" in a.reasons[0]


def test_second_event_on_a_day_reuses_the_first_adjustment(card, telemetry):
    first = adjust(card, telemetry, EV_MAR1)
    second = adjust(card, telemetry, EV_MAR1_LATER, others=[EV_MAR1], earlier=first)
    assert second.status == "reused"
    assert second.adjustment_kw == first.adjustment_kw
    assert second.reused_from == first.content_hash()
    alone = adjust(card, telemetry, EV_MAR1_LATER, others=[EV_MAR1])
    assert alone.status == "zero"


def test_event_baseline_applies_the_adjustment(card, telemetry):
    a = adjust(card, telemetry, EV_MAR1)
    eb = event_baseline(
        card=card,
        plan=plan(),
        surface=SURFACE,
        telemetry=telemetry,
        event=EV_MAR1,
        adjustment=a,
    )
    assert eb.recovery_min == 180
    assert [i.start for i in eb.intervals] == [
        _t(3, 1, 14) + k * timedelta(minutes=15) for k in range(16)
    ]
    for i in eb.intervals:
        assert i.p_adj_kw == pytest.approx(max(0.0, i.p_hat_kw + a.adjustment_kw))
    assert not eb.out_of_coverage


def test_coverage_gate_flags_drivers_outside_training(card, telemetry):
    narrow = card.model_copy(
        update={
            "training_ranges": tuple(
                r.model_copy(update={"maximum": r.minimum + 0.5}) if r.driver == "T" else r
                for r in card.training_ranges
            )
        }
    )
    a = adjust(narrow, telemetry, EV_MAR1)
    eb = event_baseline(
        card=narrow,
        plan=plan(),
        surface=SURFACE,
        telemetry=telemetry,
        event=EV_MAR1,
        adjustment=a,
    )
    assert eb.out_of_coverage and any("T out_of_coverage" in r for r in eb.reasons)


def test_an_adjustment_of_another_event_is_refused(card, telemetry):
    a = adjust(card, telemetry, EV_MAR2)
    with pytest.raises(ValueError, match="another card or event"):
        event_baseline(
            card=card,
            plan=plan(),
            surface=SURFACE,
            telemetry=telemetry,
            event=EV_MAR1,
            adjustment=a,
        )
