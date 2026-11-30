"""The cooling counterfactual, Path E, from IC-14 telemetry (WP-LEDGER-04).

Implements, of ``docs/methods/cooling_flex_baseline_method_v1.md`` (WP-THERM-04, registered by
hash), the parts that make a pre-registered baseline: the time base (section 2), the Path E model
(6.1, 6.2, 6.4), fitting, folds and selection (7), the accuracy gates G1 to G4 (8.1 to 8.3), the
model card (14.1), and for an event the same-day adjustment (10.2), the adjusted baseline (10.1)
and the coverage gate G5 (8.4). Section numbers below are the method's.

Path T needs chilled-water flow (Q-04), which IC-14 1.0.0 cannot carry (`COOLING_BINDINGS`), so a
plan on Path T is refused. Delivered kW and kWh, rebound, IT safety, uncertainty, non-routine
adjustments and the minimum verifiable kW (sections 9, 11 to 13) are the event record's,
WP-THERM-09's, and are not computed here.

Measured values come only from IC-14 series named in the plan. A sample is valid when its value
run's quality is ``good`` (B-15) and its batch was stamped on a synchronised clock whose offset
bound is at most 30 s (B-14). Records with no measured value complete the inputs: the IC-11
surface and the flex events (B-11, B-12), and declared plant-state spans for B-07 to B-10, which
IC-14 1.0.0 has no quantity for. Internal arithmetic is IEEE 754 double precision (section 2).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

import numpy as np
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
    PERIOD_MS,
    GapRun,
    TelemetryBatch,
    ValueQuality,
)
from gridq.contracts.thermal_flex import (
    CoolingTopology,
    FlexAcknowledgement,
    FlexInstruction,
    Rebound,
    Rejected,
    ThermalFlexAvailability,
    query_at,
    verify_acknowledgement,
)
from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    COOLING_METHOD_ID,
    SELF_ISSUED_LABEL,
    BaselineRegistration,
    Preregistration,
    preregistration_verdict,
)
from gridq.preregistered_baselines.telemetry_binding import (
    IT_LOAD,
    OUTDOOR_TEMPERATURE,
    PLANT_POWER,
    SETPOINT_ECHO,
    Ic14Series,
    require_ic14,
    require_point,
)

__all__ = [
    "CandidateFit",
    "CellGate",
    "CoolingModelCard",
    "CoolingPlanBinding",
    "DriverRange",
    "EventBaseline",
    "FlexEvent",
    "GateResult",
    "PlantStateSpan",
    "RegimeFit",
    "SameDayAdjustment",
    "SetpointBound",
    "event_baseline",
    "fit_model_card",
    "fold_of",
    "same_day_adjustment",
]

_LONDON: Final = ZoneInfo("Europe/London")
_MIN: Final = timedelta(minutes=1)
_INTERVAL: Final = timedelta(minutes=15)
_HOUR: Final = timedelta(hours=1)
_EPOCH_DAY: Final = date(1970, 1, 1)

# Section 2 and B-14 [M]
_SAMPLES_PER_INTERVAL: Final = 15
MIN_VALID_SAMPLES: Final = 13
MAX_CLOCK_OFFSET_MS: Final = 30_000
# Section 7 [M]
TRAINING_CUTOFF: Final = timedelta(hours=72)
TRAINING_SPAN: Final = timedelta(days=365)
G1_MIN_INTERVALS: Final = 2_688
FOLDS: Final = 5
FOLD_BLOCK_DAYS: Final = 7
SELECTION_MARGIN_PP: Final = 0.5
# Section 6.4 [M]
REGIME_MIN_INTERVALS: Final = 672
T_STAR_GRID_C: Final = tuple(k / 2 for k in range(51))  # 0.0 to 25.0 in steps of 0.5
# Section 8.2 [2ry], [M]
CV_RMSE_MAX_PCT: Final = 30.0
NMBE_MAX_PCT: Final = 10.0
CELL_MIN_HOURS: Final = 24
# Section 8.4
IT_LOAD_COVERAGE: Final = (0.9, 1.1)
TEMPERATURE_COVERAGE_K: Final = 1.0
# Section 10.2 [M]
REFERENCE_WINDOW: Final = (timedelta(minutes=240), timedelta(minutes=60))
REFERENCE_MIN_VALID: Final = 8
ADJUSTMENT_CAP: Final = 0.10
# Section 11.4 [M]
RECOVERY_FLOOR_MIN: Final = 180

Form = Literal["C1", "C2", "C3"]
_FORMS: Final[tuple[Form, ...]] = ("C1", "C2", "C3")
_N_COEF: Final[dict[str, int]] = {"C1": 3, "C2": 4, "C3": 5}

_CODE_HASH: Final = "sha256:" + hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


# --------------------------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------------------------


class SetpointBound(ContractModel):
    """The registered baseline schedule of one commanded setpoint (B-01 or B-02), as bounds on
    its IC-14 echo (section 10.2, condition 3)."""

    point: NonEmptyStr
    min_millidegree_c: int
    max_millidegree_c: int

    @model_validator(mode="after")
    def _ordered(self) -> SetpointBound:
        require_point(self.point, SETPOINT_ECHO, "a setpoint echo")
        if self.max_millidegree_c < self.min_millidegree_c:
            raise ValueError("max is below min")
        return self


class CoolingPlanBinding(ContractModel):
    """The part of a site measurement plan (section 5) the computation reads: which IC-14 series
    are P, L, D and T, the path, and the baseline setpoint schedule. The full plan is hashed and
    registered per site before its first training window; ``plan_hash`` on the card names it."""

    kind: Literal["cooling_plan_binding"]
    record_class: Literal["registered", "synthetic_fixture"]
    site_id: NonEmptyStr
    method_hash: Sha256
    path: Literal["E", "T"]
    plant_power: tuple[NonEmptyStr, ...] = Field(min_length=1)
    it_load: tuple[NonEmptyStr, ...] = Field(min_length=1)
    dry_bulb: NonEmptyStr
    driving_ambient: NonEmptyStr
    heat_rejection_evaporative: bool
    differential_pressure_controlled: bool
    setpoint_bounds: tuple[SetpointBound, ...]
    first_valid_day: IsoDate

    @model_validator(mode="after")
    def _points(self) -> CoolingPlanBinding:
        if self.path == "T":
            raise ValueError(
                "Path T needs chilled-water flow (Q-04), which IC-14 1.0.0 cannot carry"
            )
        for name in ("plant_power", "it_load"):
            v = list(getattr(self, name))
            if v != sorted(set(v)):
                raise ValueError(f"{name} points are ordered, without repeats")
        for p in self.plant_power:
            require_point(p, PLANT_POWER, "Q-01 cooling-plant power")
        for p in self.it_load:
            require_point(p, IT_LOAD, "Q-03 IT load")
        require_point(self.dry_bulb, OUTDOOR_TEMPERATURE, "Q-10 dry bulb")
        require_point(self.driving_ambient, OUTDOOR_TEMPERATURE, "the driving ambient")
        pts = [b.point for b in self.setpoint_bounds]
        if pts != sorted(set(pts)):
            raise ValueError("setpoint bounds are ordered by point, without repeats")
        return self

    def series_points(self) -> tuple[str, ...]:
        pts = {*self.plant_power, *self.it_load, self.dry_bulb, self.driving_ambient}
        pts.update(b.point for b in self.setpoint_bounds)
        return tuple(sorted(pts))


PlantState = Literal["b10_not_baseline", "b07_fault", "b08_override", "b09_maintenance"]


class PlantStateSpan(ContractModel):
    """A declared span of controller or BMS state (B-07 to B-10). IC-14 1.0.0 has no
    discrete-state quantity, so these are records, never measured values."""

    kind: Literal["plant_state_span"]
    state: PlantState
    start: UtcInstant
    end: UtcInstant
    source: NonEmptyStr

    @model_validator(mode="after")
    def _ordered(self) -> PlantStateSpan:
        if self.end <= self.start:
            raise ValueError("a span ends after it starts")
        return self


class FlexEvent(ContractModel):
    """An accepted or partially accepted IC-11 instruction (section 2: a rejected one is not an
    event)."""

    kind: Literal["flex_event"]
    instruction: FlexInstruction
    acknowledgement: FlexAcknowledgement

    @model_validator(mode="after")
    def _answered(self) -> FlexEvent:
        verify_acknowledgement(self.instruction, self.acknowledgement)
        if isinstance(self.acknowledgement.response, Rejected):
            raise ValueError("a rejected instruction is not an event")
        return self

    def recovery_min(self, surface: ThermalFlexAvailability) -> int:
        """R = max(declared recovery_min, 180) (section 11.4)."""
        ans = query_at(surface, self.instruction.start, self.instruction.duration_min)
        declared = ans.rebound.recovery_min if isinstance(ans.rebound, Rebound) else 0
        return max(declared, RECOVERY_FLOOR_MIN)

    def contaminated(self, surface: ThermalFlexAvailability) -> tuple[datetime, datetime]:
        """``[t0, end + R)`` (section 7.3). B-10 is not in IC-14 1.0.0, so ``t0`` is the earlier
        of ``start`` and ``issued_at``: never later than the method's ``t0``."""
        i = self.instruction
        t0 = min(i.start, i.issued_at)
        return t0, i.end + timedelta(minutes=self.recovery_min(surface))


# --------------------------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------------------------


class RegimeFit(ContractModel):
    regime: Literal["single", "below_t_star", "at_or_above_t_star"]
    coefficients: tuple[float, ...] = Field(min_length=3, max_length=5)


class CandidateFit(ContractModel):
    form: Form
    fitted: bool
    admissible: bool
    t_star_c: float | NotApplicable
    mean_slope: float | NotApplicable
    oof_cv_rmse_pct: float | NotApplicable


class GateResult(ContractModel):
    gate: Literal["G1", "G2", "G3"]
    passed: bool
    count: int
    cv_rmse_pct: float | NotApplicable
    nmbe_pct: float | NotApplicable


class CellGate(ContractModel):
    season_id: NonEmptyStr
    band_id: NonEmptyStr
    hours: int
    nmbe_pct: float | NotApplicable
    passed: bool


class DriverRange(ContractModel):
    driver: Literal["L", "D", "T"]
    minimum: float
    maximum: float


class CoolingModelCard(ContractModel):
    """Section 14.1, as far as this work package computes it."""

    kind: Literal["cooling_model_card"]
    method_id: Literal["cooling_baseline_method"]
    document_hash: Sha256
    registration: EvidenceRef
    plan_hash: Sha256
    surface_hash: Sha256
    code_hash: Sha256
    site_id: NonEmptyStr
    epoch_start: UtcInstant
    training_cutoff: UtcInstant
    window_start: UtcInstant
    window_end: UtcInstant
    eligible_intervals: int
    eligible_intervals_hash: Sha256
    path: Literal["E"]
    driving_ambient: Literal["Q-10", "Q-12"]
    capacity_cap_kw: int | NotApplicable
    candidates: tuple[CandidateFit, ...]
    status: Literal["model", "no_model"]
    reasons: tuple[NonEmptyStr, ...]
    chosen_form: Form | NotApplicable
    t_star_c: float | NotApplicable
    regimes: tuple[RegimeFit, ...]
    gates: tuple[GateResult, ...]
    cells: tuple[CellGate, ...]
    training_ranges: tuple[DriverRange, ...]
    minimum_verifiable_kw: NotApplicable
    preregistration: Preregistration
    label: NonEmptyStr

    def content_hash(self) -> str:
        return content_hash(self)


class SameDayAdjustment(ContractModel):
    """Section 10.2."""

    kind: Literal["same_day_adjustment"]
    model_card_hash: Sha256
    instruction_hash: Sha256
    reference_start: UtcInstant
    reference_end: UtcInstant
    status: Literal["applied", "zero", "reused"]
    adjustment_kw: float
    raw_kw: float | NotApplicable
    cap_kw: float | NotApplicable
    valid_reference_intervals: int
    baseline_suspect: bool
    reused_from: Sha256 | NotApplicable
    reasons: tuple[NonEmptyStr, ...]
    label: NonEmptyStr

    def content_hash(self) -> str:
        return content_hash(self)


class AdjustedInterval(ContractModel):
    start: UtcInstant
    p_hat_kw: float | NotApplicable
    p_adj_kw: float | NotApplicable


class EventBaseline(ContractModel):
    """Section 10.1 with the adjustment applied, over the event and its recovery window, and the
    coverage gate G5 over the event and its reference window."""

    kind: Literal["event_baseline"]
    model_card_hash: Sha256
    adjustment_hash: Sha256
    instruction_hash: Sha256
    recovery_min: int
    intervals: tuple[AdjustedInterval, ...]
    out_of_coverage: bool
    reasons: tuple[NonEmptyStr, ...]
    label: NonEmptyStr


# --------------------------------------------------------------------------------------------
# Time base (section 2)
# --------------------------------------------------------------------------------------------


def _floor(t: datetime, step: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return epoch + ((t - epoch) // step) * step


def fold_of(interval_start: datetime) -> int:
    """Section 7.4: ``floor(n / 7) mod 5``, ``n`` the days from 1970-01-01 to the UTC date."""
    n = (interval_start.astimezone(UTC).date() - _EPOCH_DAY).days
    return (n // FOLD_BLOCK_DAYS) % FOLDS


@dataclass(frozen=True)
class _Samples:
    """Valid one-minute samples of one series, in canonical units, by minute start."""

    values: dict[datetime, int]


def _samples(series: Ic14Series) -> _Samples:
    if series.descriptor.resolution != "standard_1min":
        raise ValueError(f"{series.point_key()}: the method reads one sample a minute (section 2)")
    period = PERIOD_MS["standard_1min"]
    out: dict[datetime, int] = {}
    seen: set[datetime] = set()
    for b in series.batches:
        c = b.clock
        trusted = (
            c.clock_state == "synchronised"
            and isinstance(c.clock_offset_bound_ms, int)
            and c.clock_offset_bound_ms <= MAX_CLOCK_OFFSET_MS
        )
        for s in b.segments:
            last = s.last_slot if isinstance(s, GapRun) else s.first_slot + len(s.values) - 1
            for k in range(s.first_slot, last + 1):
                t = b.origin + timedelta(milliseconds=k * period)
                if t in seen:
                    raise ValueError(f"{series.point_key()}: two batches cover {t.isoformat()}")
                seen.add(t)
            if isinstance(s, GapRun) or not trusted or s.quality is not ValueQuality.GOOD:
                continue
            for k, v in enumerate(s.values):
                out[b.origin + (s.first_slot + k) * _MIN] = v
    return _Samples(out)


def _interval_means(samples: _Samples, scale: float) -> dict[datetime, float]:
    """Interval means of the valid samples, for intervals with at least 13 of 15 valid."""
    acc: dict[datetime, list[int]] = {}
    for t, v in samples.values.items():
        a = acc.setdefault(_floor(t, _INTERVAL), [0, 0])
        a[0] += 1
        a[1] += v
    return {k: s / n / scale for k, (n, s) in acc.items() if n >= MIN_VALID_SAMPLES}


def _summed(parts: Sequence[dict[datetime, float]]) -> dict[datetime, float]:
    keys = set.intersection(*(set(p) for p in parts))
    return {k: sum(p[k] for p in parts) for k in keys}


@dataclass(frozen=True)
class _Drivers:
    p: dict[datetime, float]  # kW
    l: dict[datetime, float]  # noqa: E741  kW
    d: dict[datetime, float]  # degrees C
    t: dict[datetime, float]  # degrees C
    setpoints: dict[str, _Samples]
    batches: tuple[TelemetryBatch, ...]


def _drivers(plan: CoolingPlanBinding, telemetry: Sequence[Ic14Series]) -> _Drivers:
    require_ic14(telemetry, "the cooling telemetry")
    by_point: dict[str, Ic14Series] = {}
    for s in telemetry:
        if s.descriptor.site_id != plan.site_id:
            raise ValueError(f"{s.descriptor.series_id} is not at {plan.site_id}")
        if s.point_key() in by_point:
            raise ValueError(f"{s.point_key()} is given twice")
        by_point[s.point_key()] = s
    if len({s.descriptor.tenant for s in telemetry}) > 1:
        raise ValueError("one site, one tenant")
    missing = [p for p in plan.series_points() if p not in by_point]
    if missing:
        raise ValueError(f"the plan's series are missing: {missing}")
    extra = sorted(set(by_point) - set(plan.series_points()))
    if extra:
        raise ValueError(f"series the plan does not name: {extra}")
    samples = {p: _samples(s) for p, s in by_point.items()}

    def kw(points: Sequence[str]) -> dict[datetime, float]:
        return _summed([_interval_means(samples[p], 1000.0) for p in points])

    return _Drivers(
        p=kw(plan.plant_power),
        l=kw(plan.it_load),
        d=_interval_means(samples[plan.dry_bulb], 1000.0),
        t=_interval_means(samples[plan.driving_ambient], 1000.0),
        setpoints={b.point: samples[b.point] for b in plan.setpoint_bounds},
        batches=tuple(b for s in telemetry for b in s.batches),
    )


def _wet_bulb_driven(plan: CoolingPlanBinding, surface: ThermalFlexAvailability) -> bool:
    return (
        plan.heat_rejection_evaporative
        or CoolingTopology.WATER_COOLED_CHILLERS_WITH_TOWERS in surface.topology
    )


def _check(
    registration: BaselineRegistration,
    plan: CoolingPlanBinding,
    surface: ThermalFlexAvailability,
) -> None:
    if registration.method_id != COOLING_METHOD_ID or registration.version != 1:
        raise ValueError("this code implements cooling_baseline_method v1 only")
    if registration.document_hash != COOLING_METHOD_HASH:
        raise ValueError("the registration names another document than this code implements")
    if plan.method_hash != registration.document_hash:
        raise ValueError("the plan names another method version")
    if surface.site_id != plan.site_id:
        raise ValueError("the surface is of another site")
    wet = _wet_bulb_driven(plan, surface)
    if wet == (plan.driving_ambient == plan.dry_bulb):
        raise ValueError(
            "section 6.2: T is the wet bulb (Q-12) where heat rejection is evaporative or the "
            "topology has cooling towers, and the dry bulb (Q-10) otherwise"
        )
    if (plan.record_class == "synthetic_fixture") != (surface.record_class == "synthetic_fixture"):
        raise ValueError("plan and surface are both synthetic fixtures or both registered")


# --------------------------------------------------------------------------------------------
# The model (sections 6.4 and 7)
# --------------------------------------------------------------------------------------------


def _design(form: str, x: np.ndarray, t: np.ndarray) -> np.ndarray:
    cols = [np.ones_like(x), x, t]
    if form in ("C2", "C3"):
        cols.append(x * t)
    if form == "C3":
        cols.append(x * x)
    return np.column_stack(cols)


def _ols(form: str, x: np.ndarray, t: np.ndarray, y: np.ndarray) -> np.ndarray | None:
    k = _N_COEF[form]
    if len(y) < k:
        return None
    coef, _, rank, _ = np.linalg.lstsq(_design(form, x, t), y, rcond=None)
    return coef if rank == k else None


@dataclass(frozen=True)
class _Model:
    form: str
    t_star: float | None
    coefs: tuple[np.ndarray, ...]  # (single,) or (below, at_or_above)

    def raw(self, x: np.ndarray, t: np.ndarray) -> np.ndarray:
        if self.t_star is None:
            return _design(self.form, x, t) @ self.coefs[0]
        lo = _design(self.form, x, t) @ self.coefs[0]
        hi = _design(self.form, x, t) @ self.coefs[1]
        return np.where(t < self.t_star, lo, hi)

    def predict(self, x: np.ndarray, t: np.ndarray, cap: float | None) -> np.ndarray:
        p = np.maximum(self.raw(x, t), 0.0)
        return np.minimum(p, cap) if cap is not None else p

    def slope(self, x: np.ndarray, t: np.ndarray) -> np.ndarray:
        def d(c: np.ndarray) -> np.ndarray:
            out = np.full_like(x, c[1])
            if self.form in ("C2", "C3"):
                out = out + c[3] * t
            if self.form == "C3":
                out = out + 2 * c[4] * x
            return out

        if self.t_star is None:
            return d(self.coefs[0])
        return np.where(t < self.t_star, d(self.coefs[0]), d(self.coefs[1]))

    @property
    def n_params(self) -> int:
        return _N_COEF[self.form] * len(self.coefs)


def _fit_split(
    form: str, t_star: float | None, x: np.ndarray, t: np.ndarray, y: np.ndarray
) -> _Model | None:
    if t_star is None:
        c = _ols(form, x, t, y)
        return None if c is None else _Model(form, None, (c,))
    lo = t < t_star
    c_lo = _ols(form, x[lo], t[lo], y[lo])
    c_hi = _ols(form, x[~lo], t[~lo], y[~lo])
    if c_lo is None or c_hi is None:
        return None
    return _Model(form, t_star, (c_lo, c_hi))


def _fit(
    form: str, x: np.ndarray, t: np.ndarray, y: np.ndarray, regimes: bool, cap: float | None
) -> _Model | None:
    """Section 6.4: with free cooling, the admissible T* of lowest end-to-end SSE in P (a tie
    takes the lower T*); with none admissible, or without free cooling, one regime."""
    best: tuple[float, _Model] | None = None
    if regimes:
        for ts in T_STAR_GRID_C:
            n_lo = int(np.count_nonzero(t < ts))
            if n_lo < REGIME_MIN_INTERVALS or len(t) - n_lo < REGIME_MIN_INTERVALS:
                continue
            m = _fit_split(form, ts, x, t, y)
            if m is None:
                continue
            sse = float(np.sum((y - m.predict(x, t, cap)) ** 2))
            if best is None or sse < best[0]:
                best = (sse, m)
    if best is not None:
        return best[1]
    return _fit_split(form, None, x, t, y)


def _hourly(
    starts: Sequence[datetime], y: np.ndarray, yhat: np.ndarray
) -> tuple[list[datetime], np.ndarray, np.ndarray]:
    """Hours whose four intervals are all present, with the means of y and y_hat."""
    groups: dict[datetime, list[int]] = {}
    for i, s in enumerate(starts):
        groups.setdefault(_floor(s, _HOUR), []).append(i)
    hours = sorted(h for h, idx in groups.items() if len(idx) == 4)
    hy = np.array([float(np.mean(y[groups[h]])) for h in hours])
    hp = np.array([float(np.mean(yhat[groups[h]])) for h in hours])
    return hours, hy, hp


def _cv(y: np.ndarray, yhat: np.ndarray, p: int) -> float | None:
    n = len(y)
    if n - p <= 0 or float(np.mean(y)) <= 0:
        return None
    return 100.0 * math.sqrt(float(np.sum((y - yhat) ** 2)) / (n - p)) / float(np.mean(y))


def _nmbe(y: np.ndarray, yhat: np.ndarray) -> float | None:
    total = float(np.sum(y))
    return None if total == 0 else 100.0 * float(np.sum(yhat - y)) / total


def _oof(
    model: _Model,
    folds: np.ndarray,
    x: np.ndarray,
    t: np.ndarray,
    y: np.ndarray,
    cap: float | None,
) -> np.ndarray | None:
    """Section 7.4: each interval predicted by the model fitted on the other four folds, with
    the same form and T*."""
    out = np.empty_like(y)
    for f in range(FOLDS):
        test = folds == f
        if not test.any():
            continue
        m = _fit_split(model.form, model.t_star, x[~test], t[~test], y[~test])
        if m is None:
            return None
        out[test] = m.predict(x[test], t[test], cap)
    return out


def _f(v: float | None, why: str) -> float | NotApplicable:
    return not_applicable(why) if v is None else v


def _ranges(l_: np.ndarray, d: np.ndarray, t: np.ndarray) -> tuple[DriverRange, ...]:
    return (
        DriverRange(driver="L", minimum=float(l_.min()), maximum=float(l_.max())),
        DriverRange(driver="D", minimum=float(d.min()), maximum=float(d.max())),
        DriverRange(driver="T", minimum=float(t.min()), maximum=float(t.max())),
    )


def _intervals_hash(starts: Sequence[datetime]) -> str:
    text = json.dumps([s.strftime("%Y-%m-%dT%H:%M:%SZ") for s in starts], separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def _cells(
    surface: ThermalFlexAvailability, hours: list[datetime], hy: np.ndarray, hp: np.ndarray
) -> tuple[CellGate, ...]:
    """G4 on out-of-fold hours, each hour in the (season, band) cell of its local start [M]."""
    idx: dict[tuple[str, str], list[int]] = {}
    for i, h in enumerate(hours):
        local = h.astimezone(_LONDON)
        minute = local.hour * 60 + local.minute
        season = next(s for s in surface.seasons if local.month in s.months)
        band = next(b for b in surface.bands if b.start_minute <= minute < b.end_minute)
        idx.setdefault((season.season_id, band.band_id), []).append(i)
    out: list[CellGate] = []
    for s in surface.seasons:
        for b in surface.bands:
            sel = idx.get((s.season_id, b.band_id), [])
            nmbe = _nmbe(hy[sel], hp[sel]) if sel else None
            out.append(
                CellGate(
                    season_id=s.season_id,
                    band_id=b.band_id,
                    hours=len(sel),
                    nmbe_pct=_f(nmbe, "no hours in the cell"),
                    passed=len(sel) >= CELL_MIN_HOURS
                    and nmbe is not None
                    and abs(nmbe) <= NMBE_MAX_PCT,
                )
            )
    return tuple(out)


def _overlaps(a: datetime, b: datetime, spans: Sequence[tuple[datetime, datetime]]) -> bool:
    return any(a < s1 and s0 < b for s0, s1 in spans)


def _surface_hash(surface: ThermalFlexAvailability) -> str:
    return content_hash(surface)


def fit_model_card(
    *,
    registration: BaselineRegistration,
    stream: str,
    plan: CoolingPlanBinding,
    surface: ThermalFlexAvailability,
    telemetry: Sequence[Ic14Series],
    events: Sequence[FlexEvent],
    plant_states: Sequence[PlantStateSpan],
    epoch_start: datetime,
    rebaselined_at: datetime | None = None,
) -> CoolingModelCard:
    """Fit, select and gate the model for one epoch (one UTC month), sections 6 to 8."""
    _check(registration, plan, surface)
    ref = registration.ref(stream)
    epoch_start = epoch_start.astimezone(UTC)
    if (epoch_start.day, epoch_start.hour, epoch_start.minute, epoch_start.second) != (1, 0, 0, 0):
        raise ValueError("an epoch is a UTC calendar month and starts at 00:00Z on the 1st")
    cutoff = epoch_start - TRAINING_CUTOFF
    first_day = datetime(
        plan.first_valid_day.year, plan.first_valid_day.month, plan.first_valid_day.day, tzinfo=UTC
    )
    starts_at = [cutoff - TRAINING_SPAN, first_day]
    if rebaselined_at is not None:
        starts_at.append(rebaselined_at.astimezone(UTC))
    window_start = _floor(max(starts_at), _INTERVAL)
    if window_start != max(starts_at):
        window_start += _INTERVAL

    drv = _drivers(plan, telemetry)
    verdict = preregistration_verdict(registration, drv.batches)
    if verdict.status != "synthetic" and plan.record_class == "synthetic_fixture":
        raise ValueError("live telemetry is never fitted under a synthetic plan")
    contaminated = [e.contaminated(surface) for e in events]
    flagged = [(s.start, s.end) for s in plant_states]
    eligible = sorted(
        s
        for s in drv.p
        if window_start <= s
        and s + _INTERVAL <= cutoff
        and s in drv.l
        and s in drv.d
        and s in drv.t
        and not _overlaps(s, s + _INTERVAL, contaminated)
        and not _overlaps(s, s + _INTERVAL, flagged)
    )
    cap = (
        float(surface.cooling_electrical_capacity_kw)
        if isinstance(surface.cooling_electrical_capacity_kw, int)
        else None
    )
    common: dict[str, Any] = {
        "kind": "cooling_model_card",
        "method_id": COOLING_METHOD_ID,
        "document_hash": registration.document_hash,
        "registration": ref,
        "plan_hash": content_hash(plan),
        "surface_hash": _surface_hash(surface),
        "code_hash": _CODE_HASH,
        "site_id": plan.site_id,
        "epoch_start": epoch_start,
        "training_cutoff": cutoff,
        "window_start": window_start,
        "window_end": cutoff,
        "eligible_intervals": len(eligible),
        "eligible_intervals_hash": _intervals_hash(eligible),
        "path": "E",
        "driving_ambient": "Q-12" if _wet_bulb_driven(plan, surface) else "Q-10",
        "capacity_cap_kw": (
            surface.cooling_electrical_capacity_kw
            if isinstance(surface.cooling_electrical_capacity_kw, int)
            else not_applicable("the surface declares no cooling electrical capacity")
        ),
        "minimum_verifiable_kw": not_applicable(
            "section 12 (placebo uncertainty) is the event record's, WP-THERM-09"
        ),
        "preregistration": verdict,
        "label": SELF_ISSUED_LABEL,
    }
    no_t = not_applicable("no model")
    g1 = GateResult(
        gate="G1",
        passed=len(eligible) >= G1_MIN_INTERVALS,
        count=len(eligible),
        cv_rmse_pct=not_applicable("G1 counts intervals"),
        nmbe_pct=not_applicable("G1 counts intervals"),
    )
    if not g1.passed:
        return CoolingModelCard(
            **common,
            candidates=(),
            status="no_model",
            reasons=(f"G1: {len(eligible)} eligible intervals, fewer than {G1_MIN_INTERVALS}",),
            chosen_form=no_t,
            t_star_c=no_t,
            regimes=(),
            gates=(g1,),
            cells=(),
            training_ranges=(),
        )

    x = np.array([drv.l[s] for s in eligible])
    t = np.array([drv.t[s] for s in eligible])
    d = np.array([drv.d[s] for s in eligible])
    y = np.array([drv.p[s] for s in eligible])
    folds = np.array([fold_of(s) for s in eligible])
    regimes = CoolingTopology.FREE_COOLING in surface.topology

    fits: dict[str, _Model] = {}
    cands: list[CandidateFit] = []
    oof_cv: dict[str, float] = {}
    oof_pred: dict[str, np.ndarray] = {}
    for form in _FORMS:
        m = _fit(form, x, t, y, regimes, cap)
        if m is None:
            cands.append(
                CandidateFit(
                    form=form,
                    fitted=False,
                    admissible=False,
                    t_star_c=not_applicable("not fitted: too few intervals or rank-deficient"),
                    mean_slope=not_applicable("not fitted"),
                    oof_cv_rmse_pct=not_applicable("not fitted"),
                )
            )
            continue
        slope = float(np.mean(m.slope(x, t)))
        admissible = slope > 0
        cv = None
        if admissible:
            pred = _oof(m, folds, x, t, y, cap)
            if pred is not None:
                _, hy, hp = _hourly(eligible, y, pred)
                cv = _cv(hy, hp, 0)
                if cv is not None:
                    oof_cv[form], oof_pred[form] = cv, pred
        fits[form] = m
        cands.append(
            CandidateFit(
                form=form,
                fitted=True,
                admissible=admissible,
                t_star_c=_f(m.t_star, "one regime"),
                mean_slope=slope,
                oof_cv_rmse_pct=_f(cv, "inadmissible, or a fold could not be fitted"),
            )
        )

    # Section 7.5.
    chosen: str | None = None
    for form in _FORMS:
        if form not in oof_cv:
            continue
        if chosen is None:
            chosen = form
        elif oof_cv[form] <= oof_cv[chosen] - SELECTION_MARGIN_PP:
            chosen = form
    ranges = _ranges(x, d, t)
    if chosen is None:
        return CoolingModelCard(
            **common,
            candidates=tuple(cands),
            status="no_model",
            reasons=("section 7.5: no admissible candidate",),
            chosen_form=no_t,
            t_star_c=no_t,
            regimes=(),
            gates=(g1,),
            cells=(),
            training_ranges=ranges,
        )
    model = fits[chosen]
    fitted = model.predict(x, t, cap)
    _, hy, hp = _hourly(eligible, y, fitted)
    in_cv, in_nmbe = _cv(hy, hp, model.n_params), _nmbe(hy, hp)
    hours, oy, op = _hourly(eligible, y, oof_pred[chosen])
    out_cv, out_nmbe = _cv(oy, op, 0), _nmbe(oy, op)

    def gate(name: Literal["G2", "G3"], cv: float | None, nmbe: float | None, n: int) -> GateResult:
        ok = cv is not None and nmbe is not None and cv <= CV_RMSE_MAX_PCT
        ok = ok and nmbe is not None and abs(nmbe) <= NMBE_MAX_PCT
        return GateResult(
            gate=name,
            passed=ok,
            count=n,
            cv_rmse_pct=_f(cv, "fewer hours than coefficients, or a zero mean"),
            nmbe_pct=_f(nmbe, "zero total"),
        )

    g2 = gate("G2", in_cv, in_nmbe, len(hy))
    g3 = gate("G3", out_cv, out_nmbe, len(oy))
    reasons = tuple(f"{g.gate} failed" for g in (g2, g3) if not g.passed)
    names: tuple[Literal["single", "below_t_star", "at_or_above_t_star"], ...] = (
        ("single",) if model.t_star is None else ("below_t_star", "at_or_above_t_star")
    )
    return CoolingModelCard(
        **common,
        candidates=tuple(cands),
        status="no_model" if reasons else "model",
        reasons=reasons,
        chosen_form=chosen,  # type: ignore[arg-type]
        t_star_c=_f(model.t_star, "one regime"),
        regimes=tuple(
            RegimeFit(regime=n, coefficients=tuple(float(v) for v in c))
            for n, c in zip(names, model.coefs, strict=True)
        ),
        gates=(g1, g2, g3),
        cells=_cells(surface, hours, oy, op),
        training_ranges=ranges,
    )


# --------------------------------------------------------------------------------------------
# An event: same-day adjustment (10.2), adjusted baseline (10.1), coverage (8.4)
# --------------------------------------------------------------------------------------------


def _card_model(card: CoolingModelCard) -> _Model:
    if card.status != "model" or isinstance(card.chosen_form, NotApplicable):
        raise ValueError("the epoch has no registered model; the event is unverified")
    t_star = None if isinstance(card.t_star_c, NotApplicable) else card.t_star_c
    return _Model(card.chosen_form, t_star, tuple(np.array(r.coefficients) for r in card.regimes))


def _cap(card: CoolingModelCard) -> float | None:
    return float(card.capacity_cap_kw) if isinstance(card.capacity_cap_kw, int) else None


def _event_inputs(
    card: CoolingModelCard,
    plan: CoolingPlanBinding,
    surface: ThermalFlexAvailability,
    event: FlexEvent,
) -> None:
    if card.plan_hash != content_hash(plan) or card.surface_hash != _surface_hash(surface):
        raise ValueError("the card was fitted under another plan or surface")
    if event.instruction.availability.availability_hash != _surface_hash(surface):
        raise ValueError("the instruction names another surface")
    start = event.instruction.start
    if not card.epoch_start <= start or start.astimezone(UTC).month != card.epoch_start.month:
        raise ValueError("the event is outside the card's epoch")


def same_day_adjustment(
    *,
    card: CoolingModelCard,
    plan: CoolingPlanBinding,
    surface: ThermalFlexAvailability,
    telemetry: Sequence[Ic14Series],
    event: FlexEvent,
    other_events: Sequence[FlexEvent],
    plant_states: Sequence[PlantStateSpan],
    earlier_same_day: SameDayAdjustment | None = None,
) -> SameDayAdjustment:
    """Section 10.2. ``earlier_same_day`` is the adjustment of an earlier event on the same local
    day, reused when condition 4 fails only because of that event."""
    _event_inputs(card, plan, surface, event)
    model = _card_model(card)
    start = event.instruction.start
    s = _floor(start, _INTERVAL)
    ref_start, ref_end = s - REFERENCE_WINDOW[0], s - REFERENCE_WINDOW[1]
    drv = _drivers(plan, telemetry)
    reasons: list[str] = []

    # Condition 1.
    refs = [ref_start + k * _INTERVAL for k in range(12)]
    valid = [r for r in refs if r in drv.p and r in drv.l and r in drv.t]
    if len(valid) < REFERENCE_MIN_VALID:
        reasons.append(f"condition 1: {len(valid)} valid reference intervals, fewer than 8")
    # Condition 2.
    states = {
        k: [(p.start, p.end) for p in plant_states if p.state == k]
        for k in ("b10_not_baseline", "b07_fault", "b08_override", "b09_maintenance")
    }
    if _overlaps(ref_start, start, states["b10_not_baseline"]):
        reasons.append("condition 2: B-10 was not baseline before the event")
    # Condition 3.
    if plan.differential_pressure_controlled:
        reasons.append(
            "condition 3: the plan declares differential-pressure control and B-03 is not in "
            "IC-14 1.0.0"
        )
    for bound in plan.setpoint_bounds:
        vals = drv.setpoints[bound.point].values
        m = ref_start
        while m < start:
            v = vals.get(m)
            if v is None or not bound.min_millidegree_c <= v <= bound.max_millidegree_c:
                reasons.append(f"condition 3: {bound.point} not shown inside its bounds at {m}")
                break
            m += _MIN
    # Condition 4.
    flags = states["b07_fault"] + states["b08_override"] + states["b09_maintenance"]
    if _overlaps(ref_start, start, flags):
        reasons.append("condition 4: a B-07, B-08 or B-09 flag")
    day = start.astimezone(_LONDON).date()
    same_day_earlier: list[FlexEvent] = []
    for o in other_events:
        if o.instruction.content_hash() == event.instruction.content_hash():
            continue
        if not _overlaps(ref_start, start, [o.contaminated(surface)]):
            continue
        if o.instruction.start < start and o.instruction.start.astimezone(_LONDON).date() == day:
            same_day_earlier.append(o)
        else:
            reasons.append("condition 4: another event's contaminated span")
    if same_day_earlier and not reasons:
        if earlier_same_day is not None:
            hashes = {o.instruction.content_hash() for o in same_day_earlier}
            if earlier_same_day.instruction_hash not in hashes:
                raise ValueError("earlier_same_day is not the adjustment of that earlier event")
        if earlier_same_day is not None and earlier_same_day.status in ("applied", "reused"):
            return _adjustment(
                card,
                event,
                ref_start,
                ref_end,
                "reused",
                earlier_same_day.adjustment_kw,
                None,
                None,
                len(valid),
                False,
                earlier_same_day.content_hash(),
                ("condition 4 failed only for an earlier event on the same day: its A reused",),
            )
        reasons.append("condition 4: an earlier event on the same day had no valid adjustment")
    elif same_day_earlier:
        reasons.append("condition 4: an earlier event on the same day")
    if reasons:
        return _adjustment(
            card,
            event,
            ref_start,
            ref_end,
            "zero",
            0.0,
            None,
            None,
            len(valid),
            False,
            None,
            tuple(reasons),
        )
    p = np.array([drv.p[r] for r in valid])
    phat = model.predict(
        np.array([drv.l[r] for r in valid]), np.array([drv.t[r] for r in valid]), _cap(card)
    )
    raw = float(np.mean(p - phat))
    cap = ADJUSTMENT_CAP * float(np.mean(phat))
    a = min(cap, max(-cap, raw))
    return _adjustment(
        card,
        event,
        ref_start,
        ref_end,
        "applied",
        a,
        raw,
        cap,
        len(valid),
        abs(raw) > 2 * cap,
        None,
        (),
    )


def _adjustment(
    card: CoolingModelCard,
    event: FlexEvent,
    ref_start: datetime,
    ref_end: datetime,
    status: Literal["applied", "zero", "reused"],
    a: float,
    raw: float | None,
    cap: float | None,
    n_valid: int,
    suspect: bool,
    reused_from: str | None,
    reasons: tuple[str, ...],
) -> SameDayAdjustment:
    return SameDayAdjustment(
        kind="same_day_adjustment",
        model_card_hash=card.content_hash(),
        instruction_hash=event.instruction.content_hash(),
        reference_start=ref_start,
        reference_end=ref_end,
        status=status,
        adjustment_kw=a,
        raw_kw=_f(raw, "not computed"),
        cap_kw=_f(cap, "not computed"),
        valid_reference_intervals=n_valid,
        baseline_suspect=suspect,
        reused_from=reused_from if reused_from is not None else not_applicable("not reused"),
        reasons=reasons,
        label=SELF_ISSUED_LABEL,
    )


def event_baseline(
    *,
    card: CoolingModelCard,
    plan: CoolingPlanBinding,
    surface: ThermalFlexAvailability,
    telemetry: Sequence[Ic14Series],
    event: FlexEvent,
    adjustment: SameDayAdjustment,
) -> EventBaseline:
    """``P_adj = max(0, P_hat + A)`` for every interval of the event and its recovery window
    (section 10.1), and G5 over the event and its reference window (section 8.4)."""
    _event_inputs(card, plan, surface, event)
    if adjustment.model_card_hash != card.content_hash() or (
        adjustment.instruction_hash != event.instruction.content_hash()
    ):
        raise ValueError("the adjustment is of another card or event")
    model, cap = _card_model(card), _cap(card)
    drv = _drivers(plan, telemetry)
    r = event.recovery_min(surface)
    s = _floor(event.instruction.start, _INTERVAL)
    end = event.instruction.end + timedelta(minutes=r)
    out: list[AdjustedInterval] = []
    k = s
    while k < end:
        if k in drv.l and k in drv.t:
            ph = float(model.predict(np.array([drv.l[k]]), np.array([drv.t[k]]), cap)[0])
            out.append(
                AdjustedInterval(
                    start=k, p_hat_kw=ph, p_adj_kw=max(0.0, ph + adjustment.adjustment_kw)
                )
            )
        else:
            missing = not_applicable("a driver is missing (section 13.2 is WP-THERM-09's)")
            out.append(AdjustedInterval(start=k, p_hat_kw=missing, p_adj_kw=missing))
        k += _INTERVAL
    rng = {g.driver: g for g in card.training_ranges}
    reasons: list[str] = []
    k = adjustment.reference_start
    while k < event.instruction.end:
        if adjustment.reference_end <= k < s:
            k += _INTERVAL
            continue
        for name, series, lo, hi in (
            (
                "L",
                drv.l,
                IT_LOAD_COVERAGE[0] * rng["L"].minimum,
                IT_LOAD_COVERAGE[1] * rng["L"].maximum,
            ),
            (
                "D",
                drv.d,
                rng["D"].minimum - TEMPERATURE_COVERAGE_K,
                rng["D"].maximum + TEMPERATURE_COVERAGE_K,
            ),
            (
                "T",
                drv.t,
                rng["T"].minimum - TEMPERATURE_COVERAGE_K,
                rng["T"].maximum + TEMPERATURE_COVERAGE_K,
            ),
        ):
            v = series.get(k)
            if v is None:
                reasons.append(f"{k:%Y-%m-%dT%H:%MZ}: {name} missing, coverage not shown")
            elif not lo <= v <= hi:
                reasons.append(f"{k:%Y-%m-%dT%H:%MZ}: {name} out_of_coverage")
        k += _INTERVAL
    return EventBaseline(
        kind="event_baseline",
        model_card_hash=card.content_hash(),
        adjustment_hash=adjustment.content_hash(),
        instruction_hash=event.instruction.content_hash(),
        recovery_min=r,
        intervals=tuple(out),
        out_of_coverage=bool(reasons),
        reasons=tuple(reasons),
        label=SELF_ISSUED_LABEL,
    )
