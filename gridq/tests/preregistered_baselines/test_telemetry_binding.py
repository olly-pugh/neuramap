"""WP-LEDGER-04 acceptance 2: the baselines compute from NEW-IC-14 telemetry alone.

The binding table covers exactly the cooling method's section 4 quantities; nothing the v1
computation reads is a quantity IC-14 1.0.0 cannot carry; every rule names points IC-14 accepts;
and every compute entry point takes its measured input as `Ic14Series` and nothing else numeric.
"""

from __future__ import annotations

import inspect
import itertools
import re

import pytest
from _baseline_support import ROOT

from gridq.contracts.telemetry_series import PointName
from gridq.preregistered_baselines import bl01, cooling
from gridq.preregistered_baselines.registration import COOLING_METHOD_PATH
from gridq.preregistered_baselines.telemetry_binding import (
    BL01_ENTITY,
    COOLING_BINDINGS,
    QuantityBinding,
)


def _section_4_ids() -> list[str]:
    text = (ROOT / COOLING_METHOD_PATH).read_text(encoding="utf-8")
    section = text.split("## 4. Measured quantities", 1)[1].split("## 5.", 1)[0]
    return re.findall(r"^\| ([QB]-[0-9]{2}) \|", section, flags=re.MULTILINE)


def test_binding_covers_exactly_the_method_quantities():
    ids = _section_4_ids()
    assert len(ids) == 30
    assert [b.quantity_id for b in COOLING_BINDINGS] == ids


def test_nothing_read_by_v1_is_an_ic14_gap():
    read = {b.quantity_id for b in COOLING_BINDINGS if b.read_by_v1}
    assert read == {"Q-01", "Q-03", "Q-07", "Q-10", "Q-12", "B-01", "B-02", "B-11", "B-12"} | {
        "B-14",
        "B-15",
    }
    assert all(b.source != "ic14_gap" for b in COOLING_BINDINGS if b.read_by_v1)
    gaps = {b.quantity_id for b in COOLING_BINDINGS if b.source == "ic14_gap"}
    assert {"Q-04", "Q-11", "Q-13", "Q-15", "B-03"} <= gaps
    with pytest.raises(ValueError):
        QuantityBinding(quantity_id="Q-04", source="ic14_gap", rule=None, read_by_v1=True, note="x")


def test_every_rule_names_points_ic14_accepts():
    rules = [b.rule for b in COOLING_BINDINGS if b.rule is not None] + [BL01_ENTITY]
    for rule in rules:
        for kind, role, aspect in itertools.product(rule.asset_kinds, rule.roles, rule.aspects):
            name = PointName(
                asset_kind=kind, asset_id="a1", quantity=rule.quantity, role=role, aspect=aspect
            )
            assert rule.admits(name)


ENTRY_POINTS = (
    bl01.compute_bl01,
    cooling.fit_model_card,
    cooling.same_day_adjustment,
    cooling.event_baseline,
)
#: Inputs that hold no measured value: registrations, declarations, IC-11 records, plans,
#: and the fitted card and adjustment computed from IC-14 earlier.
DECLARED = {
    "BaselineRegistration",
    "str",
    "WorkingDayCalendar",
    "EventDayNotices",
    "DispatchDeclaration",
    "CoolingPlanBinding",
    "ThermalFlexAvailability",
    "Sequence[FlexEvent]",
    "FlexEvent",
    "Sequence[PlantStateSpan]",
    "datetime",
    "datetime | None",
    "CoolingModelCard",
    "SameDayAdjustment",
    "SameDayAdjustment | None",
}


@pytest.mark.parametrize("fn", ENTRY_POINTS, ids=lambda f: f.__name__)
def test_measured_input_is_ic14_series_only(fn):
    params = inspect.signature(fn).parameters
    measured = [p for p, v in params.items() if v.annotation == "Sequence[Ic14Series]"]
    assert measured, f"{fn.__name__} reads no IC-14 series"
    other = {p: v.annotation for p, v in params.items() if p not in measured}
    assert set(other.values()) <= DECLARED, other
