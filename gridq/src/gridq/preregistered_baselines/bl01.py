"""The BL01 replica: a P376 import-reduction baseline from IC-14 telemetry (WP-LEDGER-04).

Implements ``docs/methods/import_reduction_baseline_method_v1.md``, which replicates Elexon's
Approved Baselining Methodology BL01 as the Baselining Methodology Document v3.0 states it
(sections 3.4.1 to 3.4.4), with BSC Annex X-1's Gate Closure, Settlement Day and Working Day.
Section numbers below are the method document's unless they name [S1].

The only measured input is IC-14: each series of the Baselined Entity is curated from its raw
batches to ``settlement_30min`` by `CURATION`, and a Settlement Period's volume is the summed mean
power over the half-hour, in watt-hours, exactly (`fractions.Fraction`). The other inputs carry no
measured value: the Working Day calendar, the notified Event Days, and the dispatch declaration.

A result is a replica. SVAA's Baseline Value settles; where it is known it governs, and the
difference is a variance (spec B6-03).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from typing import Annotated, Final, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator

from gridq.contracts._base import (
    ContractModel,
    IsoDate,
    NonEmptyStr,
    NotApplicable,
    Sha256,
    UtcInstant,
    content_hash,
    not_applicable,
)
from gridq.contracts.evidence import EvidenceRef
from gridq.contracts.telemetry_series import (
    Aggregate,
    CurationMethod,
    TelemetryBatch,
    ValueQuality,
    curate,
    settlement_period_of,
)
from gridq.preregistered_baselines.registration import (
    IMPORT_REDUCTION_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_ID,
    SELF_ISSUED_LABEL,
    BaselineRegistration,
    Preregistration,
    preregistration_verdict,
)
from gridq.preregistered_baselines.telemetry_binding import (
    BL01_ENTITY,
    Ic14Series,
    require_ic14,
    require_point,
)

__all__ = [
    "CURATION",
    "HISTORY_DAYS",
    "Bl01Period",
    "Bl01Result",
    "CalendarGap",
    "DispatchDeclaration",
    "EventDay",
    "EventDayNotices",
    "EventDayReason",
    "WorkingDayCalendar",
    "compute_bl01",
    "corresponding_period",
    "periods_in_day",
]

_LONDON: Final = ZoneInfo("Europe/London")
_SP: Final = timedelta(minutes=30)
_DAY: Final = timedelta(days=1)

#: [S1] 3.4.1: the sixty Settlement Days D-60 to D-1.
HISTORY_DAYS: Final = 60
#: [S1] Table 2.
_WORKING_MAX, _WORKING_MIN, _NON_WORKING_USED = 10, 5, 4

#: Section 4.2: every minute of the half-hour good, the mean to the whole watt, nothing filled.
CURATION: Final = CurationMethod(
    kind="curation_method",
    method_id="ledger04-bl01-settlement-mean-v1",
    aggregation="mean",
    min_usable_ms=1_800_000,
    usable=(ValueQuality.GOOD,),
    applied_findings=(),
    rounding="half_even",
)

Rational = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]*)(/[1-9][0-9]*)?$")]


def _r(x: Fraction) -> str:
    return str(x)


def _midnight(d: date) -> datetime:
    """Local midnight starting Settlement Day ``d``, in UTC."""
    return datetime(d.year, d.month, d.day, tzinfo=_LONDON).astimezone(UTC)


def periods_in_day(d: date) -> int:
    """48, or 46 or 50 on a clock-change day."""
    return (_midnight(d + _DAY) - _midnight(d)) // _SP


def corresponding_period(period: int, periods: int) -> int:
    """The period of a 48-period historical day that period ``period`` of a ``periods``-period
    day D corresponds to ([S1] 3.4.2, treatment of clock change days)."""
    if not 1 <= period <= periods:
        raise ValueError(f"period {period} is not in a {periods}-period day")
    if periods == 48 or period <= 2:
        return period
    if periods == 50:
        return period - 2  # 3-4 -> 1-2, 5-50 -> 3-48
    if periods == 46:
        return period + 2  # 3-46 -> 5-48
    raise ValueError(f"a Settlement Day has 46, 48 or 50 periods, not {periods}")


# --------------------------------------------------------------------------------------------
# Declared inputs (section 5): none holds a measured value
# --------------------------------------------------------------------------------------------


class CalendarGap(ValueError):
    """The Working Day calendar does not cover a day the calculation needs."""


class WorkingDayCalendar(ContractModel):
    """Working Day has the meaning of Business Day [S2]: not a Saturday or Sunday, and banks open
    in London. The calendar lists the weekdays banks are closed, over the range it covers."""

    kind: Literal["working_day_calendar"]
    record_class: Literal["registered", "synthetic_fixture"]
    source: NonEmptyStr
    covers_from: IsoDate
    covers_to: IsoDate
    bank_closed_weekdays: tuple[IsoDate, ...]

    @model_validator(mode="after")
    def _consistent(self) -> WorkingDayCalendar:
        if self.covers_to < self.covers_from:
            raise ValueError("covers_to is before covers_from")
        days = list(self.bank_closed_weekdays)
        if days != sorted(set(days)):
            raise ValueError("bank_closed_weekdays are ordered, without repeats")
        for d in days:
            if not self.covers_from <= d <= self.covers_to:
                raise ValueError(f"{d} is outside the calendar's range")
            if d.weekday() >= 5:
                raise ValueError(f"{d} is a weekend day: list weekdays only")
        return self

    def is_working(self, d: date) -> bool:
        if not self.covers_from <= d <= self.covers_to:
            raise CalendarGap(f"the Working Day calendar does not cover {d}")
        return d.weekday() < 5 and d not in self.bank_closed_weekdays


class EventDayReason(StrEnum):
    """[S1] Appendix A."""

    BALANCING_SERVICE = "delivery_of_a_balancing_service"
    VIRTUAL_TRADING = "virtual_trading"
    SITE_OUTAGE = "site_outage"
    EQUIPMENT_FAILURE = "equipment_failure"
    SITE_DISCONNECTION = "site_disconnection"


class EventDay(ContractModel):
    settlement_date: IsoDate
    reason: EventDayReason


class EventDayNotices(ContractModel):
    kind: Literal["event_day_notices"]
    days: tuple[EventDay, ...]

    @model_validator(mode="after")
    def _ordered(self) -> EventDayNotices:
        ds = [d.settlement_date for d in self.days]
        if ds != sorted(set(ds)):
            raise ValueError("one notice per day, in date order")
        return self


class DispatchDeclaration(ContractModel):
    """The Settlement Periods of ``settlement_date`` with an Acceptance, and those with a
    Wholesale Market Activity Notification (section 5). Whether a Replacement Reserve
    Instruction counts as an Acceptance is the declarer's statement (section 8.6)."""

    kind: Literal["dispatch_declaration"]
    settlement_date: IsoDate
    acceptance_periods: tuple[Annotated[int, Field(ge=1, le=50)], ...]
    wholesale_notification_periods: tuple[Annotated[int, Field(ge=1, le=50)], ...]

    @model_validator(mode="after")
    def _in_day(self) -> DispatchDeclaration:
        n = periods_in_day(self.settlement_date)
        for name in ("acceptance_periods", "wholesale_notification_periods"):
            ps = list(getattr(self, name))
            if ps != sorted(set(ps)):
                raise ValueError(f"{name} are ordered, without repeats")
            if any(p > n for p in ps):
                raise ValueError(f"{self.settlement_date} has {n} Settlement Periods")
        return self


# --------------------------------------------------------------------------------------------
# The result
# --------------------------------------------------------------------------------------------


def _na(reason: str) -> NotApplicable:
    return not_applicable(reason)


class Bl01Period(ContractModel):
    period: Annotated[int, Field(ge=1, le=50)]
    start: UtcInstant
    metered_wh: Rational | NotApplicable
    unadjusted_wh: Rational | NotApplicable
    baseline_wh: Rational | NotApplicable
    import_wh: Rational | NotApplicable
    export_wh: Rational | NotApplicable
    #: [S1] 3.4.3.1: reported for assurance on a day with no Acceptance and no notification.
    assurance_adjustment_wh: Rational | NotApplicable


InDayBasis = Literal[
    "acceptance",
    "acceptance_window_unavailable",
    "wholesale_notification",
    "no_activity",
    "insufficient_data",
]


class Bl01Result(ContractModel):
    kind: Literal["bl01_baseline"]
    method_id: Literal["import_reduction_baseline_method"]
    document_hash: Sha256
    registration: EvidenceRef
    stream: NonEmptyStr
    site_id: NonEmptyStr
    entity: tuple[NonEmptyStr, ...] = Field(min_length=1)
    settlement_date: IsoDate
    day_type: Literal["working", "non_working"]
    periods_in_day: Annotated[int, Field(ge=46, le=50)]
    sufficient_data: bool
    eligible_days: tuple[IsoDate, ...]
    days_used: tuple[IsoDate, ...]
    in_day_adjustment_wh: Rational | NotApplicable
    in_day_basis: InDayBasis
    reference_window: tuple[UtcInstant, ...]
    periods: tuple[Bl01Period, ...]
    curated: tuple[Sha256, ...]
    calendar_hash: Sha256
    event_days_hash: Sha256
    dispatch_hash: Sha256
    preregistration: Preregistration
    label: NonEmptyStr

    def content_hash(self) -> str:
        return content_hash(self)


# --------------------------------------------------------------------------------------------
# Metered volumes from IC-14 (section 4)
# --------------------------------------------------------------------------------------------

_Key = tuple[date, int]


def _volumes(
    entity: Sequence[Ic14Series], first: date, last: date
) -> tuple[dict[_Key, Fraction], tuple[str, ...], list[TelemetryBatch]]:
    """M(d, p) for every Settlement Period of the local days ``first`` to ``last`` where every
    series has a value; the curated records read; the raw batches read."""
    per_series: list[dict[_Key, int]] = []
    curated: list[str] = []
    read: list[TelemetryBatch] = []
    start = datetime(first.year, first.month, first.day, tzinfo=UTC) - _DAY
    blocks = [start + k * _DAY for k in range((last - first).days + 3)]
    for s in entity:
        values: dict[_Key, int] = {}
        by_day: dict[date, list[TelemetryBatch]] = {}
        for b in s.batches:
            by_day.setdefault(b.origin.astimezone(UTC).date(), []).append(b)
        for origin in blocks:
            inside = by_day.get(origin.date(), [])
            read.extend(inside)
            # Section 4.2: a sample counts only when stamped on a synchronised clock. A
            # standard_1min block is one half-hour, so an unsynchronised block leaves that
            # half-hour without a value; nothing is filled.
            trusted = [b for b in inside if b.clock.clock_state == "synchronised"]
            if not trusted:
                continue
            rec = curate(
                s.descriptor,
                trusted,
                [],
                CURATION,
                origin,
                "settlement_30min",
                not_applicable("first revision"),
            )
            curated.append(rec.content_hash())
            for i in rec.intervals:
                if isinstance(i, Aggregate):
                    d, p = settlement_period_of(origin + i.slot * _SP)
                    if first <= d <= last:
                        values[(d, p)] = i.value
        per_series.append(values)
    common = set.intersection(*(set(v) for v in per_series))
    vols = {k: Fraction(sum(v[k] for v in per_series), 2) for k in common}
    return vols, tuple(sorted(curated)), read


# --------------------------------------------------------------------------------------------
# Steps 1 and 2 (sections 6 and 7)
# --------------------------------------------------------------------------------------------


class _Day:
    def __init__(
        self,
        working: bool,
        eligible: tuple[date, ...],
        used: tuple[date, ...],
        unadjusted: dict[int, Fraction] | None,
    ) -> None:
        self.working = working
        self.eligible = eligible
        self.used = used
        self.unadjusted = unadjusted


def _has_data(vols: dict[_Key, Fraction], d: date) -> bool:
    return all((d, p) in vols for p in range(1, periods_in_day(d) + 1))


def _unadjusted(
    d: date,
    vols: dict[_Key, Fraction],
    calendar: WorkingDayCalendar,
    events: frozenset[date],
) -> _Day:
    working = calendar.is_working(d)
    window = [d - timedelta(days=k) for k in range(1, HISTORY_DAYS + 1)]  # most recent first
    eligible = [
        x
        for x in window
        if calendar.is_working(x) == working
        and periods_in_day(x) == 48
        and x not in events
        and _has_data(vols, x)
    ]
    used: list[date]
    if working:
        used = eligible[:_WORKING_MAX] if len(eligible) >= _WORKING_MIN else []
        averaged = used
    else:
        used = eligible[:_NON_WORKING_USED] if len(eligible) >= _NON_WORKING_USED else []
        ranked = sorted(used, key=lambda x: (sum(vols[(x, p)] for p in range(1, 49)), x))
        averaged = ranked[1:3]
    eligible_t = tuple(sorted(eligible))
    if not used:
        return _Day(working, eligible_t, (), None)
    n = periods_in_day(d)
    u = {
        p: sum((vols[(x, corresponding_period(p, n))] for x in averaged), Fraction(0))
        / len(averaged)
        for p in range(1, n + 1)
    }
    return _Day(working, eligible_t, tuple(sorted(used)), u)


# --------------------------------------------------------------------------------------------
# The calculation
# --------------------------------------------------------------------------------------------


def _check_entity(entity: Sequence[Ic14Series]) -> None:
    require_ic14(entity, "a Baselined Entity")
    if not entity:
        raise ValueError("a Baselined Entity has at least one series")
    ids = [s.descriptor.series_id for s in entity]
    if len(ids) != len(set(ids)):
        raise ValueError("a series is listed twice in the entity")
    if len({s.descriptor.tenant for s in entity}) != 1:
        raise ValueError("a Baselined Entity is at one site, of one tenant")
    for s in entity:
        require_point(s.point_key(), BL01_ENTITY, "a Baselined Entity series")
        if s.descriptor.resolution != "standard_1min":
            raise ValueError(f"{s.point_key()}: section 4.2 curates standard_1min series only")


def _check_registration(registration: BaselineRegistration) -> None:
    if registration.method_id != IMPORT_REDUCTION_METHOD_ID or registration.version != 1:
        raise ValueError("compute_bl01 implements import_reduction_baseline_method v1 only")
    if registration.document_hash != IMPORT_REDUCTION_METHOD_HASH:
        raise ValueError("the registration names another document than this code implements")


def _window(gate_for: datetime) -> list[datetime]:
    """The six period starts of the three hours ending at Gate Closure for the period starting
    at ``gate_for``: Gate Closure is one hour before it [S2], so ``[s - 4 h, s - 1 h)``."""
    gate_closure = gate_for - timedelta(hours=1)
    return [gate_closure - timedelta(hours=3) + k * _SP for k in range(6)]


def _adjustment(
    window: list[datetime], vols: dict[_Key, Fraction], days: dict[date, _Day]
) -> Fraction | None:
    total = Fraction(0)
    for t in window:
        d, p = settlement_period_of(t)
        day = days.get(d)
        m = vols.get((d, p))
        if day is None or day.unadjusted is None or m is None:
            return None
        total += m - day.unadjusted[p]
    return total / 6


def compute_bl01(
    *,
    registration: BaselineRegistration,
    stream: str,
    entity: Sequence[Ic14Series],
    calendar: WorkingDayCalendar,
    event_days: EventDayNotices,
    dispatch: DispatchDeclaration,
) -> Bl01Result:
    """BL01 Baseline Values for the entity on ``dispatch.settlement_date`` (sections 6 to 9).

    The calendar must cover ``D - 61`` to ``D`` (`CalendarGap` otherwise): ``D - 1``'s own
    Unadjusted Baseline Value may be needed for the In Day Reference Window."""
    _check_registration(registration)
    ref = registration.ref(stream)
    _check_entity(entity)
    d = dispatch.settlement_date
    first = d - timedelta(days=HISTORY_DAYS + 1)
    vols, curated, read = _volumes(entity, first, d)
    verdict = preregistration_verdict(registration, read)
    if verdict.status != "synthetic" and calendar.record_class == "synthetic_fixture":
        raise ValueError("live telemetry is never baselined on a synthetic calendar")
    events = frozenset(e.settlement_date for e in event_days.days)
    today = _unadjusted(d, vols, calendar, events)
    days: dict[date, _Day] = {d: today}
    if today.unadjusted is not None:
        days[d - _DAY] = _unadjusted(d - _DAY, vols, calendar, events)
    n = periods_in_day(d)
    starts = [_midnight(d) + k * _SP for k in range(n)]

    adjustment: Fraction | None
    window: list[datetime] = []
    assurance: dict[int, Fraction | None] = {}
    if today.unadjusted is None:
        basis: InDayBasis = "insufficient_data"
        adjustment = None
    elif dispatch.acceptance_periods:
        window = _window(starts[dispatch.acceptance_periods[0] - 1])
        got = _adjustment(window, vols, days)
        basis = "acceptance" if got is not None else "acceptance_window_unavailable"
        adjustment = got if got is not None else Fraction(0)
    elif dispatch.wholesale_notification_periods:
        basis, adjustment = "wholesale_notification", Fraction(0)
    else:
        basis, adjustment = "no_activity", Fraction(0)
        assurance = {p: _adjustment(_window(starts[p - 1]), vols, days) for p in range(1, n + 1)}

    periods: list[Bl01Period] = []
    for p, start in enumerate(starts, start=1):
        m = vols.get((d, p))
        u = today.unadjusted[p] if today.unadjusted is not None else None
        if u is not None and adjustment is not None:
            b: Fraction | None = u + adjustment
        else:
            b = m  # [S1] 3.4: insufficient data, the baseline defaults to out-turn
        a = assurance.get(p)
        periods.append(
            Bl01Period(
                period=p,
                start=start,
                metered_wh=_r(m) if m is not None else _na("no metered value for the period"),
                unadjusted_wh=_r(u) if u is not None else _na("insufficient data"),
                baseline_wh=_r(b)
                if b is not None
                else _na("insufficient data and no metered value: missing, never zero"),
                import_wh=_r(max(b, Fraction(0))) if b is not None else _na("no baseline"),
                export_wh=_r(-min(b, Fraction(0))) if b is not None else _na("no baseline"),
                assurance_adjustment_wh=(
                    _r(a)
                    if a is not None
                    else _na("only on a day with no Acceptance and no notification, with data")
                ),
            )
        )
    return Bl01Result(
        kind="bl01_baseline",
        method_id="import_reduction_baseline_method",
        document_hash=registration.document_hash,
        registration=ref,
        stream=stream,
        site_id=entity[0].descriptor.site_id,
        entity=tuple(sorted(s.descriptor.series_id for s in entity)),
        settlement_date=d,
        day_type="working" if today.working else "non_working",
        periods_in_day=n,
        sufficient_data=today.unadjusted is not None,
        eligible_days=today.eligible,
        days_used=today.used,
        in_day_adjustment_wh=(
            _r(adjustment) if adjustment is not None else _na("insufficient data")
        ),
        in_day_basis=basis,
        reference_window=tuple(window),
        periods=tuple(periods),
        curated=curated,
        calendar_hash=content_hash(calendar),
        event_days_hash=content_hash(event_days),
        dispatch_hash=content_hash(dispatch),
        preregistration=verdict,
        label=SELF_ISSUED_LABEL,
    )
