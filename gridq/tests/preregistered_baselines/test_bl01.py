"""WP-LEDGER-04: the BL01 replica (``docs/methods/import_reduction_baseline_method_v1.md``).

Every rule is checked against a synthetic IC-14 series whose half-hour volumes are known in
closed form (`watts`), so each expected figure below is computed from the method's rule, not from
the code under test. All records are synthetic fixtures built in `_baseline_support`.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction

import pytest
from _baseline_support import SITE, series
from pydantic import ValidationError

from gridq.contracts._base import NotApplicable
from gridq.contracts.telemetry_series import settlement_period_of
from gridq.preregistered_baselines.bl01 import (
    CalendarGap,
    DispatchDeclaration,
    EventDayNotices,
    WorkingDayCalendar,
    compute_bl01,
    corresponding_period,
    periods_in_day,
)
from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_ID,
    IMPORT_REDUCTION_METHOD_ID,
    NotRegistered,
    registration_for,
)

POINT = "site_boundary.main.active_power.revenue_meter.whole"
START = datetime(2026, 11, 30, tzinfo=UTC)  # local midnight (GMT), a Monday
END = datetime(2027, 4, 20, tzinfo=UTC)

#: Weekdays the synthetic calendar marks bank-closed.
CLOSED = (
    date(2026, 12, 25),
    date(2026, 12, 28),
    date(2027, 1, 1),
    date(2027, 3, 26),
    date(2027, 3, 29),
)
X = 1_200_000
#: Days whose level is set outright, in W at period 0 (see `watts`).
LEVEL = {
    date(2027, 2, 20): X,
    date(2027, 2, 21): X,  # ties 2027-02-20 on daily total, with another shape
    date(2027, 2, 27): X + 100_000,
    date(2027, 2, 28): X + 200_000,
}
SHIFT = {date(2027, 2, 17): 40_000, date(2027, 2, 24): -3_000_000}
TILTED = {date(2027, 2, 21)}
GAP = (date(2027, 2, 10), 20)  # one minute missing in this Settlement Period
UNSYNC_DAY = date(2027, 2, 3)  # one half-hour stamped on an unsynchronised clock


def base(d: date) -> int:
    return LEVEL.get(d, 1_000_000 + 10_000 * (d.toordinal() % 37)) + SHIFT.get(d, 0)


def watts(d: date, p: int) -> int:
    """The constant power of Settlement Period ``p`` of day ``d``. A tilt sums to zero over 48
    periods, so it changes a day's shape and not its total."""
    tilt = 1_000 * (2 * p - 49) if d in TILTED else 0
    return base(d) + 1_000 * p + tilt


def m(d: date, p: int) -> Fraction:
    """M(d, p) in Wh: constant W over half an hour."""
    return Fraction(watts(d, p), 2)


def _sample(t: datetime) -> int | None:
    sp_start = t.replace(minute=t.minute - t.minute % 30)
    d, p = settlement_period_of(sp_start)
    if (d, p) == GAP and t == sp_start:
        return None
    return watts(d, p)


def _unsync_block() -> datetime:
    return datetime(2027, 2, 3, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def entity():
    blocks = (END - START) // timedelta(minutes=30)
    return [series(POINT, START, blocks, _sample, unsynchronised=[_unsync_block()])]


@pytest.fixture(scope="module")
def registration():
    return registration_for(IMPORT_REDUCTION_METHOD_ID)


CALENDAR = WorkingDayCalendar.model_validate_json(
    json.dumps(
        {
            "kind": "working_day_calendar",
            "record_class": "synthetic_fixture",
            "source": "synthetic fixture calendar for tests",
            "covers_from": "2026-10-01",
            "covers_to": "2027-05-31",
            "bank_closed_weekdays": [d.isoformat() for d in CLOSED],
        }
    )
)


def events(*days: date) -> EventDayNotices:
    return EventDayNotices.model_validate_json(
        json.dumps(
            {
                "kind": "event_day_notices",
                "days": [
                    {"settlement_date": d.isoformat(), "reason": "delivery_of_a_balancing_service"}
                    for d in days
                ],
            }
        )
    )


def dispatch(d: date, acceptances=(), notifications=()) -> DispatchDeclaration:
    return DispatchDeclaration.model_validate_json(
        json.dumps(
            {
                "kind": "dispatch_declaration",
                "settlement_date": d.isoformat(),
                "acceptance_periods": list(acceptances),
                "wholesale_notification_periods": list(notifications),
            }
        )
    )


def run(entity, registration, d, *, acc=(), notif=(), event_days=(), calendar=CALENDAR):
    return compute_bl01(
        registration=registration,
        stream="BALANCING_MECHANISM",
        entity=entity,
        calendar=calendar,
        event_days=events(*event_days),
        dispatch=dispatch(d, acc, notif),
    )


def q(s: str | NotApplicable) -> Fraction:
    assert isinstance(s, str), s
    return Fraction(s)


def mean_unadjusted(used: list[date], p: int) -> Fraction:
    return sum((m(x, p) for x in used), Fraction(0)) / len(used)


# --------------------------------------------------------------------------------------------
# Step 1 and Step 2
# --------------------------------------------------------------------------------------------

#: D = 2027-02-17 (Wednesday). Of the working days before it, 2027-02-15 is a notified Event Day,
#: 2027-02-10 misses one minute, and 2027-02-03 has an unsynchronised half-hour: none is eligible.
D_WED = date(2027, 2, 17)
USED_WED = [
    date(2027, 1, 29),
    date(2027, 2, 1),
    date(2027, 2, 2),
    date(2027, 2, 4),
    date(2027, 2, 5),
    date(2027, 2, 8),
    date(2027, 2, 9),
    date(2027, 2, 11),
    date(2027, 2, 12),
    date(2027, 2, 16),
]


def test_working_day_ten_most_recent_eligible_days(entity, registration):
    r = run(entity, registration, D_WED, acc=(30,), event_days=(date(2027, 2, 15),))
    assert r.day_type == "working" and r.sufficient_data
    assert list(r.days_used) == USED_WED
    for excluded in (date(2027, 2, 15), date(2027, 2, 10), UNSYNC_DAY):
        assert excluded not in r.eligible_days
    assert len(r.eligible_days) > 10
    for per in r.periods:
        assert q(per.unadjusted_wh) == mean_unadjusted(USED_WED, per.period)


def test_working_day_five_to_nine_all_used(entity, registration):
    # Data starts 2026-11-30: seven working days before 2026-12-09.
    r = run(entity, registration, date(2026, 12, 9))
    expected = [date(2026, 11, 30)] + [date(2026, 12, k) for k in (1, 2, 3, 4, 7, 8)]
    assert list(r.days_used) == expected and r.sufficient_data
    assert q(r.periods[0].unadjusted_wh) == mean_unadjusted(expected, 1)


def test_fewer_than_five_working_days_is_insufficient_and_baseline_is_metered(entity, registration):
    d = date(2026, 12, 3)
    r = run(entity, registration, d, acc=(20,))
    assert not r.sufficient_data and r.in_day_basis == "insufficient_data"
    assert r.days_used == ()
    assert isinstance(r.in_day_adjustment_wh, NotApplicable)
    for per in r.periods:
        assert isinstance(per.unadjusted_wh, NotApplicable)
        assert q(per.baseline_wh) == m(d, per.period)


def test_non_working_day_middle_two_of_four_by_daily_total(entity, registration):
    d = date(2027, 2, 20)  # Saturday
    r = run(entity, registration, d)
    four = [date(2027, 2, 6), date(2027, 2, 7), date(2027, 2, 13), date(2027, 2, 14)]
    assert list(r.days_used) == four and r.day_type == "non_working"
    ranked = sorted(four, key=lambda x: sum(watts(x, p) for p in range(1, 49)))
    for per in r.periods:
        assert q(per.unadjusted_wh) == mean_unadjusted(ranked[1:3], per.period)


def test_non_working_tie_on_daily_total_ranks_the_earlier_date_lower(entity, registration):
    # 2027-02-20 and 2027-02-21 have equal totals and different shapes. Ranked
    # 02-20 < 02-21 < 02-27 < 02-28, the middle two are 02-21 and 02-27.
    r = run(entity, registration, date(2027, 3, 6))
    assert list(r.days_used) == [date(2027, 2, k) for k in (20, 21, 27, 28)]
    middle = [date(2027, 2, 21), date(2027, 2, 27)]
    other = [date(2027, 2, 20), date(2027, 2, 27)]
    p1 = r.periods[0]
    assert q(p1.unadjusted_wh) == mean_unadjusted(middle, 1)
    assert mean_unadjusted(middle, 1) != mean_unadjusted(other, 1)


def test_short_clock_change_day_maps_periods_3_to_46_onto_5_to_48(entity, registration):
    d = date(2027, 3, 28)  # BST starts: 46 periods
    assert periods_in_day(d) == 46
    r = run(entity, registration, d)
    assert r.periods_in_day == 46 and len(r.periods) == 46
    used = list(r.days_used)
    # 2027-03-26 is Good Friday: bank-closed, so a Non-Working Day.
    assert used == [date(2027, 3, 20), date(2027, 3, 21), date(2027, 3, 26), date(2027, 3, 27)]
    ranked = sorted(used, key=lambda x: sum(watts(x, p) for p in range(1, 49)))
    for p, h in ((1, 1), (2, 2), (3, 5), (46, 48)):
        assert q(r.periods[p - 1].unadjusted_wh) == mean_unadjusted(ranked[1:3], h)


def test_clock_change_day_is_never_eligible(entity, registration):
    r = run(entity, registration, date(2027, 4, 3))  # Saturday
    assert date(2027, 3, 28) not in r.eligible_days
    assert list(r.days_used) == [
        date(2027, 3, 21),
        date(2027, 3, 26),
        date(2027, 3, 27),
        date(2027, 3, 29),
    ]


def test_corresponding_period_on_a_long_day():
    assert periods_in_day(date(2027, 10, 31)) == 50
    assert [corresponding_period(p, 50) for p in (1, 2, 3, 4, 5, 50)] == [1, 2, 1, 2, 3, 48]
    assert [corresponding_period(p, 46) for p in (1, 2, 3, 46)] == [1, 2, 5, 48]
    with pytest.raises(ValueError):
        corresponding_period(47, 46)


# --------------------------------------------------------------------------------------------
# Step 3 and Step 4
# --------------------------------------------------------------------------------------------


def test_in_day_adjustment_over_the_three_hours_to_gate_closure(entity, registration):
    r = run(entity, registration, D_WED, acc=(30, 34), event_days=(date(2027, 2, 15),))
    # Period 30 starts 14:30Z (GMT); Gate Closure 13:30Z; the window is 10:30Z to 13:30Z.
    start = datetime(2027, 2, 17, 10, 30, tzinfo=UTC)
    assert list(r.reference_window) == [start + k * timedelta(minutes=30) for k in range(6)]
    assert r.in_day_basis == "acceptance"
    mean_base = Fraction(sum(base(x) for x in USED_WED), len(USED_WED))
    expected = (base(D_WED) - mean_base) / 2
    assert q(r.in_day_adjustment_wh) == expected
    # The shift on D is uniform, so U + A recovers M in every period, the later dispatch too.
    for per in r.periods:
        assert q(per.baseline_wh) == q(per.unadjusted_wh) + expected
        assert q(per.baseline_wh) == m(D_WED, per.period)


def test_in_day_window_reaches_into_the_previous_day(entity, registration):
    r = run(entity, registration, D_WED, acc=(3,), event_days=(date(2027, 2, 15),))
    d1 = date(2027, 2, 16)
    assert [settlement_period_of(t) for t in r.reference_window] == [(d1, p) for p in range(43, 49)]
    used_d1 = [
        date(2027, 1, 28),
        date(2027, 1, 29),
        date(2027, 2, 1),
        date(2027, 2, 2),
        date(2027, 2, 4),
        date(2027, 2, 5),
        date(2027, 2, 8),
        date(2027, 2, 9),
        date(2027, 2, 11),
        date(2027, 2, 12),
    ]
    mean_base = Fraction(sum(base(x) for x in used_d1), len(used_d1))
    assert q(r.in_day_adjustment_wh) == (base(d1) - mean_base) / 2


def test_unavailable_window_data_gives_zero_adjustment(entity, registration):
    d, missing = GAP
    r = run(entity, registration, d, acc=(24,))  # window: periods 16 to 21
    assert r.in_day_basis == "acceptance_window_unavailable"
    assert q(r.in_day_adjustment_wh) == 0
    assert isinstance(r.periods[missing - 1].metered_wh, NotApplicable)
    assert q(r.periods[missing - 1].baseline_wh) == q(r.periods[missing - 1].unadjusted_wh)


def test_previous_day_without_a_baseline_gives_zero_adjustment(entity, registration):
    # 2026-12-07 has five eligible working days; Sunday 2026-12-06 has one non-working day.
    r = run(entity, registration, date(2026, 12, 7), acc=(2,))
    assert r.sufficient_data
    assert r.in_day_basis == "acceptance_window_unavailable"
    assert q(r.in_day_adjustment_wh) == 0


def test_wholesale_notification_without_acceptance_gives_zero(entity, registration):
    r = run(entity, registration, D_WED, notif=(30,), event_days=(date(2027, 2, 15),))
    assert r.in_day_basis == "wholesale_notification"
    assert q(r.in_day_adjustment_wh) == 0
    assert all(isinstance(p.assurance_adjustment_wh, NotApplicable) for p in r.periods)
    assert all(q(p.baseline_wh) == q(p.unadjusted_wh) for p in r.periods)


def test_no_activity_reports_assurance_adjustments_and_uses_zero(entity, registration):
    r = run(entity, registration, D_WED, event_days=(date(2027, 2, 15),))
    assert r.in_day_basis == "no_activity" and q(r.in_day_adjustment_wh) == 0
    mean_base = Fraction(sum(base(x) for x in USED_WED), len(USED_WED))
    assert q(r.periods[29].assurance_adjustment_wh) == (base(D_WED) - mean_base) / 2
    assert all(q(p.baseline_wh) == q(p.unadjusted_wh) for p in r.periods)


def test_import_and_export_split(entity, registration):
    d = date(2027, 2, 24)  # metered negative all day: net export
    r = run(entity, registration, d, acc=(30,))
    for per in r.periods:
        b = q(per.baseline_wh)
        assert b == m(d, per.period) < 0
        assert q(per.import_wh) == 0 and q(per.export_wh) == -b
    r2 = run(entity, registration, D_WED, acc=(30,), event_days=(date(2027, 2, 15),))
    for per in r2.periods:
        assert q(per.import_wh) == q(per.baseline_wh) > 0 and q(per.export_wh) == 0


# --------------------------------------------------------------------------------------------
# Inputs, registration and record
# --------------------------------------------------------------------------------------------


def test_a_day_outside_the_calendar_is_refused(entity, registration):
    short = CALENDAR.model_copy(update={"covers_from": date(2027, 1, 1)})
    with pytest.raises(CalendarGap):
        run(entity, registration, D_WED, calendar=short)


def test_calendar_lists_weekdays_only():
    with pytest.raises(ValidationError):
        WorkingDayCalendar.model_validate_json(
            CALENDAR.model_dump_json().replace("2026-12-28", "2026-12-26")
        )


def test_dispatch_periods_must_exist_on_the_day():
    with pytest.raises(ValidationError):
        dispatch(date(2027, 3, 28), (47,))
    dispatch(date(2027, 10, 31), (50,))


def test_only_the_registered_import_reduction_method_runs(entity, registration):
    with pytest.raises(ValueError, match="import_reduction_baseline_method v1 only"):
        run(entity, registration_for(COOLING_METHOD_ID), D_WED)
    with pytest.raises(NotRegistered):
        compute_bl01(
            registration=registration,
            stream="CAPACITY_MARKET",
            entity=entity,
            calendar=CALENDAR,
            event_days=events(),
            dispatch=dispatch(D_WED),
        )


def test_entity_must_be_active_power_on_a_meter(registration):
    scada = series(
        "site_boundary.main.active_power.scada.whole",
        datetime(2027, 2, 17, tzinfo=UTC),
        2,
        lambda t: 1_000_000,
    )
    with pytest.raises(ValueError, match="Baselined Entity"):
        run([scada], registration, D_WED)


def test_result_names_its_registration_inputs_and_verdict(entity, registration):
    r = run(entity, registration, D_WED, acc=(30,), event_days=(date(2027, 2, 15),))
    assert r.document_hash == registration.document_hash
    assert r.registration == registration.ref("BALANCING_MECHANISM")
    assert r.site_id == SITE and r.entity == (entity[0].descriptor.series_id,)
    assert r.preregistration.status == "synthetic"
    assert r.preregistration.registration_hash == registration.content_hash()
    assert "self-issued" in r.label
    assert len(r.curated) == len(set(r.curated)) >= 61
    again = run(entity, registration, D_WED, acc=(30,), event_days=(date(2027, 2, 15),))
    assert again.content_hash() == r.content_hash()
