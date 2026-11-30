"""IC-11 thermal flexibility v1.2.0: demand increase (pre-cooling), roadmap WP-THERM-12.

What changes (D-NEW-THERM12-1 to -5): two companion payloads that exist only at 1.2.0,
`ThermalTurnUpAvailability` (a turn-up curve per cell of a named reduction surface, each point
with a firm `Payback` bracket, or a `NoTurnUpCapability` finding, or unknown) and
`TurnUpInstruction` (``direction`` ``increase``, ``increase_kw``, and ``buys``: the reduction a
pre-cool is bought for); one new reason code, ``direction_not_offered``; and the existing three
payloads gain ``1.2.0`` in their version literal. No 1.0.0 or 1.1.0 payload, schema file or golden
hash changes, and the 1.0.0 and 1.1.0 conformance tests still run against the 1.2.0 code.

Acceptance (roadmap WP-THERM-12) evidenced here: (1) the version, its schemas and goldens, and
the unchanged 1.0.0/1.1.0 hashes; (2) no turn-up capability is valid and distinct from unknown.
(3), (4) and (5) are evidenced in ``tests/thermal/test_thermal_turn_up.py`` against the plant
model and an independent oracle, and here by the fixtures being the model's output.
"""

from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from pathlib import Path
from typing import Any

import _ic11_v120_fixtures as fx120
import pytest
from _contracts_support import (
    FIXTURES,
    FIXTURES_V110,
    GOLDEN_HASHES,
    GOLDEN_HASHES_IC11_V120,
    GOLDEN_HASHES_V110,
    IC11_V120_FIXTURES,
    dumps,
    load_ic11_v120,
    run_mutant,
)
from pydantic import ValidationError

from gridq.contracts import thermal_flex
from gridq.contracts.__main__ import ARCHIVED, FROZEN, SCHEMA_DIR
from gridq.contracts.thermal_flex import (
    CONTRACT_VERSION,
    GIT_TAG,
    SUPPORTED_VERSIONS,
    FlexAcknowledgement,
    FlexInstruction,
    NoTurnUpCapability,
    NoTurnUpReason,
    Payback,
    Rebound,
    ResponseReason,
    ThermalFlexAvailability,
    ThermalTurnUpAvailability,
    TurnUp,
    TurnUpGrid,
    TurnUpInstruction,
    TurnUpPoint,
    TurnUpStatus,
    accepted_kw,
    bind_turn_up,
    chained_rebound,
    check_pair,
    check_turn_up_instruction,
    direction_of,
    net_energy_kwh,
    query_turn_up_at,
    verify_acknowledgement,
)

MODELS = {
    "ic11_surface_": ThermalFlexAvailability,
    "ic11_turn_up_plant": ThermalTurnUpAvailability,
    "ic11_turn_up_no_": ThermalTurnUpAvailability,
    "ic11_instruction_": FlexInstruction,
    "ic11_turn_up_instruction_": TurnUpInstruction,
    "ic11_ack_": FlexAcknowledgement,
}


def _model(name: str) -> type[Any]:
    return next(m for prefix, m in MODELS.items() if name.startswith(prefix))


def _surface(name: str = fx120.SURFACE_BASE) -> ThermalFlexAvailability:
    return ThermalFlexAvailability.model_validate_json(dumps(load_ic11_v120(name)))


def _turn_up(data: dict[str, Any] | None = None) -> ThermalTurnUpAvailability:
    data = load_ic11_v120(fx120.TURN_UP_BASE) if data is None else data
    return ThermalTurnUpAvailability.model_validate_json(dumps(data))


def _pre_cool(data: dict[str, Any] | None = None) -> TurnUpInstruction:
    data = load_ic11_v120(fx120.PRE_COOL) if data is None else data
    return TurnUpInstruction.model_validate_json(dumps(data))


def _reduction() -> FlexInstruction:
    return FlexInstruction.model_validate_json(dumps(load_ic11_v120(fx120.REDUCTION)))


def _ack(name: str = fx120.ACK_PRE_COOL, **changes: Any) -> FlexAcknowledgement:
    data = load_ic11_v120(name)
    data.update(changes)
    return FlexAcknowledgement.model_validate_json(dumps(data))


# ------------------------------------------------------------------ 1. version, schemas, goldens


def test_contract_version_is_1_2_0_and_reads_1_0_0_and_1_1_0() -> None:
    assert CONTRACT_VERSION == "1.2.0"
    assert SUPPORTED_VERSIONS == ("1.0.0", "1.1.0", "1.2.0")
    assert GIT_TAG == "contracts/ic11-thermal-flex/v1.2.0"
    for model in (ThermalFlexAvailability, FlexInstruction, FlexAcknowledgement):
        assert model.model_fields["contract_version"].default == "1.2.0"
    for model in (ThermalTurnUpAvailability, TurnUpInstruction):
        # The companions exist only at 1.2.0: nothing older can carry them.
        assert model.model_fields["contract_version"].annotation.__args__ == ("1.2.0",)


def test_the_1_0_0_and_1_1_0_fixtures_keep_their_golden_hashes_under_1_2_0_code() -> None:
    ic11 = {k: v for k, v in GOLDEN_HASHES.items() if k.startswith("ic11_")}
    assert len(ic11) == 6
    for name, golden in ic11.items():
        data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        obj = _model(name).model_validate_json(dumps(data))
        assert obj.contract_version == "1.0.0", name
        assert obj.content_hash() == golden, name
    name = "ic11_surface_trialled_self_issued.synthetic.json"
    data = json.loads((FIXTURES_V110 / name).read_text(encoding="utf-8"))
    obj = ThermalFlexAvailability.model_validate_json(dumps(data))
    assert (obj.contract_version, obj.content_hash()) == ("1.1.0", GOLDEN_HASHES_V110[name])


def test_the_1_0_0_and_1_1_0_schema_files_are_archived_and_unchanged() -> None:
    for version in ("1.0.0", "1.1.0"):
        for stem in (
            "ic11_thermal_flex_availability",
            "ic11_flex_instruction",
            "ic11_flex_acknowledgement",
        ):
            name = f"{stem}.v{version}.schema.json"
            digest = hashlib.sha256((SCHEMA_DIR / name).read_bytes()).hexdigest()
            assert ARCHIVED[name] == digest, name


def test_the_1_2_0_schemas_are_frozen_live() -> None:
    live = {stem: version for stem, _, version in FROZEN if stem.startswith("ic11_")}
    assert live == {
        "ic11_thermal_flex_availability": "1.2.0",
        "ic11_flex_instruction": "1.2.0",
        "ic11_flex_acknowledgement": "1.2.0",
        "ic11_thermal_turn_up_availability": "1.2.0",
        "ic11_turn_up_instruction": "1.2.0",
    }
    for stem in live:
        assert (SCHEMA_DIR / f"{stem}.v1.2.0.schema.json").is_file(), stem


def test_the_1_2_0_reduction_schemas_differ_from_1_1_0_only_in_version_and_the_new_reason() -> None:
    def strip(stem: str, version: str) -> Any:
        schema = json.loads((SCHEMA_DIR / f"{stem}.v{version}.schema.json").read_text("utf-8"))
        schema.pop("description", None)
        props = schema["properties"]["contract_version"]
        props.pop("default"), props.pop("enum")
        reasons = schema.get("$defs", {}).get("ResponseReason")
        if reasons is not None:
            reasons["enum"] = [r for r in reasons["enum"] if r != "direction_not_offered"]
        return schema

    for stem in (
        "ic11_thermal_flex_availability",
        "ic11_flex_instruction",
        "ic11_flex_acknowledgement",
    ):
        assert strip(stem, "1.1.0") == strip(stem, "1.2.0"), stem


def test_every_1_2_0_fixture_validates_and_matches_its_golden_hash() -> None:
    assert {p.name for p in IC11_V120_FIXTURES} == set(GOLDEN_HASHES_IC11_V120)
    for path in IC11_V120_FIXTURES:
        obj = _model(path.name).model_validate_json(path.read_text(encoding="utf-8"))
        assert obj.contract_version == "1.2.0", path.name
        assert obj.content_hash() == GOLDEN_HASHES_IC11_V120[path.name], path.name


def test_the_1_2_0_fixtures_are_the_plant_model_output_and_synthetic() -> None:
    """Acceptance (5), contract side: each committed file equals a fresh build by the thermal
    plant model (WP-THERM-03), and every turn-up surface is ``modelled`` and synthetic."""
    for name, build in fx120.BUILDERS.items():
        assert (fx120.FIXTURES_IC11_V120 / name).read_text("utf-8") == fx120.render(build()), name
    for name in (fx120.TURN_UP_BASE, fx120.TURN_UP_TIGHT):
        t = _turn_up(load_ic11_v120(name))
        assert t.evidence_class.value == "modelled" and t.evidence.kind == "modelled"
        assert t.evidence.model.startswith("gridq.thermal.thermal_plant_model.turn_up")
        assert t.record_class == "synthetic_fixture" and t.site_id.startswith("SYNTHETIC-")


# ------------------------------------------------------------------ 2. no capability vs unknown


def test_no_turn_up_capability_is_valid_and_distinct_from_unknown() -> None:
    """Acceptance (2): a surface declaring no turn-up capability validates, and it is not the
    unknown surface: another hash, another query status, another refusal code."""
    surface = _surface(fx120.SURFACE_TIGHT)
    none = _turn_up(load_ic11_v120(fx120.TURN_UP_TIGHT))
    assert isinstance(none.turn_up, NoTurnUpCapability)
    assert none.turn_up.reason_code is NoTurnUpReason.NO_SPARE_CAPACITY
    bind_turn_up(surface, none)

    data = load_ic11_v120(fx120.TURN_UP_TIGHT)
    data["turn_up"] = {"kind": "unknown", "reason": "synthetic: turn-up not assessed"}
    unknown_surface = _turn_up(data)
    assert unknown_surface.content_hash() != none.content_hash()

    instruction = _pre_cool(load_ic11_v120(fx120.TURN_UP_TIGHT_INSTRUCTION))
    start, minutes = instruction.start, instruction.duration_min
    assert (
        query_turn_up_at(surface, none, start, minutes).status is TurnUpStatus.NO_TURN_UP_CAPABILITY
    )
    assert query_turn_up_at(surface, unknown_surface, start, minutes).status is TurnUpStatus.UNKNOWN
    refused = check_turn_up_instruction(surface, none, instruction)
    assert refused.reasons == (ResponseReason.DIRECTION_NOT_OFFERED,)
    data_i = load_ic11_v120(fx120.TURN_UP_TIGHT_INSTRUCTION)
    data_i["turn_up"]["turn_up_hash"] = unknown_surface.content_hash()
    unknown_check = check_turn_up_instruction(surface, unknown_surface, _pre_cool(data_i))
    assert unknown_check.reasons == (ResponseReason.AVAILABILITY_UNKNOWN,)
    ack = _ack(fx120.ACK_NOT_OFFERED)
    assert verify_acknowledgement(instruction, ack).accepted_kw == 0


def test_a_grid_cannot_stand_in_for_no_capability_or_for_unknown() -> None:
    """One form per state: a grid of only zero cells is `NoTurnUpCapability`, and a grid of only
    unknown cells is the surface-level unknown."""
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    cells = data["turn_up"]["cells"]
    zero = {"kind": "zero_turn_up", "reason": "synthetic"}
    data["turn_up"]["cells"] = [{**c, "availability": zero} for c in cells]
    with pytest.raises(ValidationError, match="declare no_turn_up_capability"):
        _turn_up(data)
    unk = {"kind": "unknown", "reason": "synthetic"}
    data["turn_up"]["cells"] = [{**c, "availability": unk} for c in cells]
    with pytest.raises(ValidationError, match="surface-level unknown"):
        _turn_up(data)
    data["turn_up"]["cells"] = [
        {**cells[0], "availability": zero},
        {**cells[1], "availability": unk},
    ]
    assert isinstance(_turn_up(data).turn_up, TurnUpGrid)


# ------------------------------------------------------------------ the payloads


def test_a_turn_up_point_is_positive_and_the_curve_has_one_encoding() -> None:
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    curve = data["turn_up"]["cells"][0]["availability"]["curve"]
    curve[0]["increase_kw"] = 0
    with pytest.raises(ValidationError):
        _turn_up(data)
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    curve = data["turn_up"]["cells"][0]["availability"]["curve"]
    curve[1]["increase_kw"] = curve[0]["increase_kw"]
    with pytest.raises(ValidationError, match="strictly decrease"):
        _turn_up(data)


def test_the_payback_bracket_is_consistent() -> None:
    assert Payback(energy_kwh=0, min_energy_kwh=0, peak_kw=0, recovery_min=0)
    with pytest.raises(ValidationError, match="bracket is inverted"):
        Payback(energy_kwh=3, min_energy_kwh=4, peak_kw=10, recovery_min=60)
    with pytest.raises(ValidationError, match="exceeds peak_kw"):
        Payback(energy_kwh=11, min_energy_kwh=0, peak_kw=10, recovery_min=60)
    with pytest.raises(ValidationError, match="has a recovery time"):
        Payback(energy_kwh=0, min_energy_kwh=0, peak_kw=5, recovery_min=0)


def test_a_turn_up_surface_extends_a_1_1_0_or_later_reduction_surface() -> None:
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    data["reduction"]["contract_version"] = "1.0.0"
    with pytest.raises(ValidationError, match="1.1.0 or later"):
        _turn_up(data)


def test_the_synthetic_rule_and_evidence_class_hold_for_turn_up() -> None:
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    data["record_class"] = "registered"
    with pytest.raises(ValidationError, match="SYNTHETIC-"):
        _turn_up(data)
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    data["evidence_class"] = "metered"
    with pytest.raises(ValidationError, match="needs evidence of kind metered"):
        _turn_up(data)


def test_a_turn_up_instruction_states_its_direction() -> None:
    data = load_ic11_v120(fx120.PRE_COOL)
    for bad in ("reduction", None):
        data["direction"] = bad
        with pytest.raises(ValidationError):
            _pre_cool(data)
    del data["direction"]
    with pytest.raises(ValidationError):
        _pre_cool(data)
    assert direction_of(_pre_cool()) == "increase"
    assert direction_of(_reduction()) == "reduction"


def test_bind_turn_up_refuses_a_companion_of_another_surface() -> None:
    surface, turn_up = _surface(), _turn_up()
    bind_turn_up(surface, turn_up)
    with pytest.raises(ValueError, match="another reduction surface"):
        bind_turn_up(_surface(fx120.SURFACE_TIGHT), turn_up)
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    data["valid_until"] = "2028-01-01T00:00:00Z"
    with pytest.raises(ValueError, match="inside the surface's"):
        bind_turn_up(surface, _turn_up(data))
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    cells = data["turn_up"]["cells"]
    cells[0], cells[1] = cells[1], cells[0]
    with pytest.raises(ValueError, match="in its order"):
        bind_turn_up(surface, _turn_up(data))


def test_bind_turn_up_refuses_an_increase_above_the_cooling_capacity() -> None:
    surface = _surface()
    assert isinstance(surface.cooling_electrical_capacity_kw, int)
    data = load_ic11_v120(fx120.TURN_UP_BASE)
    point = data["turn_up"]["cells"][0]["availability"]["curve"][0]
    point["increase_kw"] = surface.cooling_electrical_capacity_kw + 1
    with pytest.raises(ValueError, match="exceeds cooling_electrical_capacity_kw"):
        bind_turn_up(surface, _turn_up(data))


# ------------------------------------------------------------------ the check (layer 1)


def test_the_fixture_pre_cool_fits_its_surfaces() -> None:
    check = check_turn_up_instruction(_surface(), _turn_up(), _pre_cool())
    assert check.ok and check.reasons == ()
    assert check.answer.status is TurnUpStatus.TURN_UP  # type: ignore[union-attr]


def test_a_pre_cool_above_the_declared_turn_up_is_refused() -> None:
    """Acceptance (4), contract layer: an increase above the start cell's curve is refused
    (the plant's live admission is tested in ``tests/thermal/test_thermal_turn_up.py``)."""
    data = load_ic11_v120(fx120.PRE_COOL)
    data["increase_kw"] += 1
    data["buys"] = {"kind": "not_applicable", "reason": "synthetic"}
    check = check_turn_up_instruction(_surface(), _turn_up(), _pre_cool(data))
    assert check.reasons == (ResponseReason.EXCEEDS_DECLARED_AVAILABILITY,)


def test_the_turn_up_check_reads_validity_notice_and_the_whole_event() -> None:
    surface, turn_up = _surface(), _turn_up()
    data = load_ic11_v120(fx120.PRE_COOL)
    data["start"] = "2027-12-01T00:00:00Z"
    data["ack_deadline"] = "2027-11-30T23:59:00Z"
    data["issued_at"] = "2027-11-30T23:00:00Z"
    assert (
        ResponseReason.OUTSIDE_VALIDITY_WINDOW
        in check_turn_up_instruction(surface, turn_up, _pre_cool(data)).reasons
    )
    data = load_ic11_v120(fx120.PRE_COOL)
    data["issued_at"] = "2027-01-12T13:57:00Z"
    data["ack_deadline"] = "2027-01-12T13:58:00Z"
    assert check_turn_up_instruction(surface, turn_up, _pre_cool(data)).reasons == (
        ResponseReason.INSUFFICIENT_NOTICE,
    )
    # An event that runs into an unknown turn-up cell is refused, as for reductions.
    t = load_ic11_v120(fx120.TURN_UP_BASE)
    band = next(b for b in surface.bands if b.start_minute <= 14 * 60 < b.end_minute)
    nxt = next(b for b in surface.bands if b.start_minute == band.end_minute)
    for c in t["turn_up"]["cells"]:
        if (c["season_id"], c["band_id"]) == ("winter", nxt.band_id):
            c["availability"] = {"kind": "unknown", "reason": "synthetic"}
    tu = _turn_up(t)
    data = load_ic11_v120(fx120.PRE_COOL)
    data["turn_up"]["turn_up_hash"] = tu.content_hash()
    data["increase_kw"] = 1
    data["duration_min"] = band.end_minute - 14 * 60 + 1
    data["buys"] = {"kind": "not_applicable", "reason": "synthetic"}
    assert (
        ResponseReason.AVAILABILITY_UNKNOWN
        in check_turn_up_instruction(surface, tu, _pre_cool(data)).reasons
    )


def test_a_pre_cool_naming_another_surface_is_refused() -> None:
    data = load_ic11_v120(fx120.PRE_COOL)
    data["turn_up"]["turn_up_hash"] = "sha256:" + "0" * 64
    assert check_turn_up_instruction(_surface(), _turn_up(), _pre_cool(data)).reasons == (
        ResponseReason.WRONG_SITE_OR_SURFACE,
    )


# ------------------------------------------------------------------ acknowledgement, down-level


def test_the_pre_cool_is_acknowledged_in_its_own_direction() -> None:
    instruction, ack = _pre_cool(), _ack()
    check = verify_acknowledgement(instruction, ack)
    assert check.accepted_kw == instruction.increase_kw and not check.late
    assert accepted_kw(instruction, ack) == instruction.increase_kw
    partial = {
        "kind": "partially_accepted",
        "accepted_kw": instruction.increase_kw,
        "reason_code": "it_safety_limit",
        "detail": "synthetic",
    }
    with pytest.raises(ValueError, match="less than the instructed increase"):
        verify_acknowledgement(instruction, _ack(response=partial))


def test_an_acknowledgement_below_1_2_0_cannot_answer_a_turn_up() -> None:
    with pytest.raises(ValueError, match="cannot answer a turn-up"):
        verify_acknowledgement(_pre_cool(), _ack(contract_version="1.1.0"))


def test_down_level_direction_not_offered_needs_a_1_2_0_acknowledgement() -> None:
    for version in ("1.0.0", "1.1.0"):
        with pytest.raises(ValidationError, match="label the acknowledgement 1.2.0"):
            _ack(fx120.ACK_NOT_OFFERED, contract_version=version)
    assert _ack(fx120.ACK_NOT_OFFERED).response.reason_code is ResponseReason.DIRECTION_NOT_OFFERED  # type: ignore[union-attr]


# ------------------------------------------------------------------ the pair: what a pre-cool buys


def test_the_fixture_pre_cool_buys_its_reduction_chained() -> None:
    pair = check_pair(_pre_cool(), _reduction())
    assert pair.chained and pair.gap_min == 0


def test_check_pair_refuses_a_mismatch() -> None:
    reduction = _reduction()
    data = load_ic11_v120(fx120.PRE_COOL)
    data["buys"]["instruction_hash"] = "sha256:" + "1" * 64
    with pytest.raises(ValueError, match="instruction_hash"):
        check_pair(_pre_cool(data), reduction)
    data = load_ic11_v120(fx120.PRE_COOL)
    data["duration_min"] += 1
    with pytest.raises(ValueError, match="before the pre-cool ends"):
        check_pair(_pre_cool(data), reduction)
    data = load_ic11_v120(fx120.PRE_COOL)
    data["buys"] = {"kind": "not_applicable", "reason": "synthetic"}
    with pytest.raises(ValueError, match="buys no reduction"):
        check_pair(_pre_cool(data), reduction)
    data = load_ic11_v120(fx120.PRE_COOL)
    data["duration_min"] -= 1
    pair = check_pair(_pre_cool(data), reduction)
    assert not pair.chained and pair.gap_min == 1


def test_chained_rebound_and_the_net_energy_bracket() -> None:
    payback = Payback(energy_kwh=9, min_energy_kwh=2, peak_kw=114, recovery_min=27)
    rebound = Rebound(energy_kwh=7, peak_kw=60, recovery_min=40)
    assert chained_rebound(rebound, payback) == Rebound(energy_kwh=5, peak_kw=60, recovery_min=40)
    small = Rebound(energy_kwh=1, peak_kw=60, recovery_min=40)
    assert chained_rebound(small, payback).energy_kwh == 0
    point = TurnUpPoint(duration_min=15, increase_kw=25, payback=payback)
    assert net_energy_kwh(point) == (Fraction(25 * 15, 60) - 9, Fraction(25 * 15, 60) - 2)


def test_every_turn_up_point_in_the_fixture_has_a_bracket_and_a_positive_net() -> None:
    grid = _turn_up().turn_up
    assert isinstance(grid, TurnUpGrid)
    points = [
        p for c in grid.cells if isinstance(c.availability, TurnUp) for p in c.availability.curve
    ]
    assert len(points) >= 50
    for p in points:
        lo, hi = net_energy_kwh(p)
        assert lo <= hi
        assert p.payback.min_energy_kwh <= p.payback.energy_kwh
        assert p.payback.peak_kw >= 1 and p.payback.recovery_min >= 1


# ------------------------------------------------------------------ mutation checks

#: (guard, exact source text, its in-memory replacement, the test that must go red).
MUTATIONS = [
    (
        "the payback bracket is not inverted",
        "        if self.min_energy_kwh > self.energy_kwh:\n",
        "        if False:\n",
        "test_the_payback_bracket_is_consistent",
    ),
    (
        "an all-zero grid is no_turn_up_capability",
        '        if not kinds & {"turn_up", "unknown"}:\n',
        "        if False:\n",
        "test_a_grid_cannot_stand_in_for_no_capability_or_for_unknown",
    ),
    (
        "no capability is refused direction_not_offered",
        "    if isinstance(grid, NoTurnUpCapability):\n        return TurnUpCheck(ok=False",
        "    if False:\n        return TurnUpCheck(ok=False",
        "test_no_turn_up_capability_is_valid_and_distinct_from_unknown",
    ),
    (
        "an increase above the start cell's curve is refused",
        "    if isinstance(answer.deliverable_kw, int) and instruction.increase_kw > "
        "answer.deliverable_kw:\n",
        "    if False:\n",
        "test_a_pre_cool_above_the_declared_turn_up_is_refused",
    ),
    (
        "turn-up cells in the surface's order",
        "        raise ValueError(\"turn-up cells must be the surface's (season, band) cells, in "
        'its order")\n',
        "        pass\n",
        "test_bind_turn_up_refuses_a_companion_of_another_surface",
    ),
    (
        "direction_not_offered is 1.2.0 only",
        '            self.contract_version != "1.2.0"\n',
        "            False\n",
        "test_down_level_direction_not_offered_needs_a_1_2_0_acknowledgement",
    ),
    (
        "a turn-up is acknowledged at 1.2.0",
        '    if ack.contract_version != "1.2.0":\n',
        "    if False:\n",
        "test_an_acknowledgement_below_1_2_0_cannot_answer_a_turn_up",
    ),
    (
        "a reduction may not start before the pre-cool ends",
        "    if reduction.start < pre_cool.end:\n",
        "    if False:\n",
        "test_check_pair_refuses_a_mismatch",
    ),
    (
        "the chained rebound subtracts only the firm floor",
        "        energy_kwh=max(0, rebound.energy_kwh - payback.min_energy_kwh),\n",
        "        energy_kwh=max(0, rebound.energy_kwh - payback.energy_kwh),\n",
        "test_chained_rebound_and_the_net_energy_bracket",
    ),
]


def _run_mutant(old: str, new: str, test: str) -> int:
    return run_mutant(
        "gridq.contracts.thermal_flex", old, new, f"{Path(__file__).resolve()}::{test}"
    )


def test_mutation_runner_passes_on_the_unmutated_source() -> None:
    for test in sorted({m[3] for m in MUTATIONS}):
        assert _run_mutant("", "", test) == 0, test


@pytest.mark.parametrize("guard,old,new,test", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_reverting_a_guard_turns_its_test_red(guard: str, old: str, new: str, test: str) -> None:
    source = Path(thermal_flex.__file__).read_text(encoding="utf-8")
    assert source.count(old) == 1, guard
    assert _run_mutant(old, new, test) == 1, guard
