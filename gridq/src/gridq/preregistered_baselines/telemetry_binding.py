"""The baselines' measured inputs: IC-14 series, and where each method quantity binds.

WP-THERM-04's acceptance 2 says the cooling method enumerates the metered and BMS quantities it
needs (its section 4, Q-01 to Q-15 and B-01 to B-15) and WP-LEDGER-04 binds them to
telemetry-contract fields. `COOLING_BINDINGS` is that binding, one row per quantity, against IC-14
1.0.0 as frozen. Where IC-14 1.0.0 cannot carry a quantity the row says ``ic14_gap`` and why; no
quantity is bound to a field that means something else. Every measured value a baseline reads
comes from an `Ic14Series`: a descriptor and the raw batches bound to it by hash.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Annotated, Final, Literal

from pydantic import Field, model_validator

from gridq.contracts._base import ContractModel, NonEmptyStr
from gridq.contracts.telemetry_series import (
    Aspect,
    AssetKind,
    BatchRefused,
    MeasurementRole,
    PointName,
    Quantity,
    SeriesDescriptor,
    TelemetryBatch,
    check_batch,
    parse_point_key,
)

__all__ = [
    "BL01_ENTITY",
    "COOLING_BINDINGS",
    "Ic14Series",
    "NotIc14",
    "PointRule",
    "QuantityBinding",
    "require_ic14",
    "require_point",
]

_METER_ROLES: Final = (MeasurementRole.OPERATIONAL_METER, MeasurementRole.REVENUE_METER)


class Ic14Series(ContractModel):
    """One IC-14 series as a baseline reads it: its descriptor and its raw batches. Each batch is
    checked against the descriptor (`check_batch`: bound by hash, same tenant, series, class and
    resolution, no implausible good value), and batches are in time order."""

    kind: Literal["ic14_series"]
    descriptor: SeriesDescriptor
    batches: tuple[TelemetryBatch, ...]

    @model_validator(mode="after")
    def _bound(self) -> Ic14Series:
        for b in self.batches:
            try:
                check_batch(self.descriptor, b)
            except BatchRefused as exc:
                raise ValueError(f"a batch is not this series': {exc}") from exc
        origins = [(b.origin, b.stream_epoch, b.seq) for b in self.batches]
        if origins != sorted(origins):
            raise ValueError("batches are in time order")
        return self

    def point(self) -> PointName:
        return self.descriptor.name

    def point_key(self) -> str:
        return self.descriptor.series_id.removeprefix(self.descriptor.tenant.canonical() + "/")


class PointRule(ContractModel):
    """The IC-14 points a method quantity may be read from."""

    asset_kinds: tuple[AssetKind, ...] = Field(min_length=1)
    quantity: Quantity
    roles: tuple[MeasurementRole, ...] = Field(min_length=1)
    aspects: tuple[Aspect, ...] = Field(min_length=1)

    def admits(self, name: PointName) -> bool:
        return (
            name.asset_kind in self.asset_kinds
            and name.quantity is self.quantity
            and name.role in self.roles
            and name.aspect in self.aspects
        )

    def pattern(self) -> str:
        def alt(xs: Iterable[str]) -> str:
            v = list(xs)
            return v[0] if len(v) == 1 else "{" + ",".join(v) + "}"

        return ".".join(
            (
                alt(k.value for k in self.asset_kinds),
                "<id>",
                self.quantity.value,
                alt(r.value for r in self.roles),
                alt(a.value for a in self.aspects),
            )
        )


class NotIc14(TypeError):
    """A baseline was handed measured input that is not IC-14 telemetry."""


def require_ic14(series: object, what: str) -> Sequence[Ic14Series]:
    """Refuse any measured input but a sequence of `Ic14Series` (WP-LEDGER-04 acceptance 2, at
    run time: the signatures say it, this enforces it for a caller that ignores them)."""
    if isinstance(series, str | bytes) or not isinstance(series, Sequence):
        raise NotIc14(f"{what} is a sequence of Ic14Series, not {type(series).__name__}")
    for s in series:
        if not isinstance(s, Ic14Series):
            raise NotIc14(f"{what} reads IC-14 series only, not {type(s).__name__}")
    return series


def require_point(key: str, rule: PointRule, what: str) -> PointName:
    """Parse ``key`` and refuse it unless ``rule`` admits it."""
    name = parse_point_key(key)
    if not rule.admits(name):
        raise ValueError(f"{what} is read from {rule.pattern()}, not {key}")
    return name


def _rule(
    kinds: tuple[AssetKind, ...],
    quantity: Quantity,
    roles: tuple[MeasurementRole, ...],
    aspects: tuple[Aspect, ...],
) -> PointRule:
    return PointRule(asset_kinds=kinds, quantity=quantity, roles=roles, aspects=aspects)


_AK, _Q, _MR, _AS = AssetKind, Quantity, MeasurementRole, Aspect

#: A BL01 Baselined Entity: active power at the boundary (an MSID Pair) or at one asset (an AMSID
#: Pair), on a meter (import reduction method, section 4.1).
BL01_ENTITY: Final = _rule(tuple(_AK), _Q.ACTIVE_POWER, _METER_ROLES, (_AS.WHOLE,))

#: Cooling-method quantities the v1 computation reads, by rule.
PLANT_POWER: Final = _rule((_AK.CHILLER, _AK.CRAH), _Q.ACTIVE_POWER, _METER_ROLES, (_AS.WHOLE,))
IT_LOAD: Final = _rule((_AK.IT_LOAD, _AK.UPS), _Q.ACTIVE_POWER, _METER_ROLES, (_AS.WHOLE,))
OUTDOOR_TEMPERATURE: Final = _rule(
    (_AK.SITE_BOUNDARY,),
    _Q.TEMPERATURE,
    (_MR.DEVICE_REPORTED, _MR.OPERATIONAL_METER, _MR.SCADA),
    (_AS.AMBIENT,),
)
SETPOINT_ECHO: Final = _rule(
    (_AK.CHILLER, _AK.CRAH), _Q.TEMPERATURE, (_MR.SETPOINT_ECHO,), (_AS.SUPPLY,)
)

Source = Literal[
    "ic14_series", "ic14_clock_statement", "ic14_quality", "ic11_record", "site_plan", "ic14_gap"
]


class QuantityBinding(ContractModel):
    quantity_id: Annotated[str, Field(pattern=r"^[QB]-[0-9]{2}$")]
    source: Source
    #: The IC-14 point pattern, for an ``ic14_series`` row.
    rule: PointRule | None
    #: Whether WP-LEDGER-04's v1 computation reads it (the rest serve WP-THERM-09's event record).
    read_by_v1: bool
    note: NonEmptyStr

    @model_validator(mode="after")
    def _rule_iff_series(self) -> QuantityBinding:
        if (self.rule is not None) != (self.source == "ic14_series"):
            raise ValueError("an ic14_series row names its point rule; no other row does")
        if self.source == "ic14_gap" and self.read_by_v1:
            raise ValueError("a quantity IC-14 cannot carry is not read from IC-14")
        return self


def _b(
    qid: str, source: Source, note: str, rule: PointRule | None = None, *, read: bool = False
) -> QuantityBinding:
    return QuantityBinding(quantity_id=qid, source=source, rule=rule, read_by_v1=read, note=note)


_NO_STATE = (
    "IC-14 1.0.0 has no discrete-state quantity, so an IC-14 minor must add one; until then the "
    "computation reads it as a declared PlantStateSpan record, never as a measured value"
)

COOLING_BINDINGS: Final[tuple[QuantityBinding, ...]] = (
    _b("Q-01", "ic14_series", "P, summed over the plan's feeders", PLANT_POWER, read=True),
    _b(
        "Q-02",
        "ic14_series",
        "energy register, for gap recovery (method section 13), not read by v1",
        _rule((_AK.CHILLER, _AK.CRAH), _Q.ENERGY_IMPORT, _METER_ROLES, (_AS.WHOLE,)),
    ),
    _b("Q-03", "ic14_series", "L, summed over the plan's IT-load meters", IT_LOAD, read=True),
    _b(
        "Q-04",
        "ic14_gap",
        "IC-14 1.0.0 has no flow quantity, so Path T (method section 6.3) cannot run; v1 runs "
        "Path E only until an IC-14 minor adds one",
    ),
    _b(
        "Q-05",
        "ic14_series",
        "Path T and diagnostics only",
        _rule((_AK.CHILLER,), _Q.TEMPERATURE, (_MR.DEVICE_REPORTED, _MR.SCADA), (_AS.SUPPLY,)),
    ),
    _b(
        "Q-06",
        "ic14_series",
        "Path T and diagnostics only",
        _rule((_AK.CHILLER,), _Q.TEMPERATURE, (_MR.DEVICE_REPORTED, _MR.SCADA), (_AS.RETURN,)),
    ),
    _b("Q-07", "ic14_series", "the BL01 replica's boundary entity", BL01_ENTITY, read=True),
    _b(
        "Q-08",
        "ic14_series",
        "battery contribution in the dual report (WP-THERM-09)",
        _rule((_AK.BESS, _AK.PCS), _Q.ACTIVE_POWER, _METER_ROLES, (_AS.WHOLE,)),
    ),
    _b(
        "Q-09",
        "ic14_series",
        "generation contribution in the dual report (WP-THERM-09)",
        _rule((_AK.GENSET, _AK.PV), _Q.ACTIVE_POWER, _METER_ROLES, (_AS.WHOLE,)),
    ),
    _b(
        "Q-10",
        "ic14_series",
        "D: the plan names the dry-bulb point",
        OUTDOOR_TEMPERATURE,
        read=True,
    ),
    _b("Q-11", "ic14_gap", "IC-14 1.0.0 has no humidity quantity"),
    _b(
        "Q-12",
        "ic14_series",
        "T where heat rejection is evaporative: IC-14 1.0.0 has no wet-bulb aspect, so the plan "
        "names which ambient point is the wet bulb",
        OUTDOOR_TEMPERATURE,
        read=True,
    ),
    _b(
        "Q-13",
        "ic14_gap",
        "IC-14 1.0.0 has no IT-inlet aspect (supply, return, ambient, internal only); read by the "
        "IT-safety check of WP-THERM-09, not by the baseline",
    ),
    _b(
        "Q-14",
        "ic14_series",
        "IT-safety check (WP-THERM-09)",
        _rule((_AK.CRAH,), _Q.TEMPERATURE, (_MR.DEVICE_REPORTED, _MR.SCADA), (_AS.SUPPLY,)),
    ),
    _b("Q-15", "ic14_gap", "IC-14 1.0.0 has no humidity or dew-point quantity"),
    _b(
        "B-01",
        "ic14_series",
        "chilled-water setpoint echo, checked against the plan's bounds (method 10.2.3)",
        _rule((_AK.CHILLER,), _Q.TEMPERATURE, (_MR.SETPOINT_ECHO,), (_AS.SUPPLY,)),
        read=True,
    ),
    _b(
        "B-02",
        "ic14_series",
        "supply-air setpoint echo, checked against the plan's bounds (method 10.2.3)",
        _rule((_AK.CRAH,), _Q.TEMPERATURE, (_MR.SETPOINT_ECHO,), (_AS.SUPPLY,)),
        read=True,
    ),
    _b(
        "B-03",
        "ic14_gap",
        "IC-14 1.0.0 has no pressure quantity; a site whose plan declares differential-pressure "
        "control gets no same-day adjustment (A = 0) until an IC-14 minor adds one",
    ),
    _b("B-04", "ic14_gap", _NO_STATE),
    _b("B-05", "ic14_gap", _NO_STATE),
    _b("B-06", "ic14_gap", "IC-14 1.0.0 has no speed quantity; diagnostic only"),
    _b("B-07", "ic14_gap", _NO_STATE),
    _b("B-08", "ic14_gap", _NO_STATE),
    _b("B-09", "ic14_gap", _NO_STATE),
    _b("B-10", "ic14_gap", _NO_STATE),
    _b(
        "B-11",
        "ic11_record",
        "IC-11 FlexInstruction and FlexAcknowledgement, read by hash",
        read=True,
    ),
    _b("B-12", "ic11_record", "IC-11 ThermalFlexAvailability, read by hash", read=True),
    _b("B-13", "site_plan", "a static-factor change in the plan's register (method 9.2)"),
    _b(
        "B-14",
        "ic14_clock_statement",
        "each batch's ClockStatement: synchronised with clock_offset_bound_ms <= 30000",
        read=True,
    ),
    _b("B-15", "ic14_quality", "each ValueRun's quality: valid means good", read=True),
)
