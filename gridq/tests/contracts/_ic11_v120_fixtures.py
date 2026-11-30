"""IC-11 1.2.0 synthetic fixtures (WP-THERM-12): demand increase, produced by the thermal plant
model (WP-THERM-03) from its SYNTHETIC fixture plant (``tests/thermal/_thermal_fixture.py``).

- ``ic11_surface_plant_model_base``: the reduction surface of the base fixture plant (IC-11
  1.2.0, evidence class ``modelled``).
- ``ic11_turn_up_plant_model_base``: its turn-up companion, a `TurnUpGrid` with a curve and a
  payback bracket in every cell (``gridq.thermal.turn_up.build_turn_up``).
- ``ic11_surface_plant_model_tight`` and ``ic11_turn_up_no_capability_tight``: the tight variant
  (every chiller running, 1 kWth above the load), whose turn-up surface is a
  `NoTurnUpCapability` finding (``no_spare_capacity``), distinct from unknown.
- ``ic11_instruction_bought_reduction``: a reduction on the base surface, and
  ``ic11_turn_up_instruction_pre_cool``: the pre-cool that buys it, ending exactly as it starts.
- ``ic11_ack_turn_up_accepted``: the pre-cool accepted.
- ``ic11_turn_up_instruction_tight`` and ``ic11_ack_direction_not_offered``: an increase asked of
  the tight plant, rejected ``direction_not_offered``.

Every figure comes from the model run on invented inputs; site ids start ``SYNTHETIC-``. The
instants and ids of the instructions and acknowledgements are invented. ``test_ic11_v120``
asserts the committed files equal a fresh build. Regenerate with
``python tests/contracts/_ic11_v120_fixtures.py``.
"""

from __future__ import annotations

import functools
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
FIXTURES_IC11_V120 = HERE / "fixtures" / "ic11_v120"
THERMAL_TESTS = HERE.parent / "thermal"

SURFACE_BASE = "ic11_surface_plant_model_base.synthetic.json"
TURN_UP_BASE = "ic11_turn_up_plant_model_base.synthetic.json"
SURFACE_TIGHT = "ic11_surface_plant_model_tight.synthetic.json"
TURN_UP_TIGHT = "ic11_turn_up_no_capability_tight.synthetic.json"
REDUCTION = "ic11_instruction_bought_reduction.synthetic.json"
PRE_COOL = "ic11_turn_up_instruction_pre_cool.synthetic.json"
ACK_PRE_COOL = "ic11_ack_turn_up_accepted.synthetic.json"
TURN_UP_TIGHT_INSTRUCTION = "ic11_turn_up_instruction_tight.synthetic.json"
ACK_NOT_OFFERED = "ic11_ack_direction_not_offered.synthetic.json"


def render(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


@functools.cache
def _built(variant: str) -> tuple[Any, Any]:
    if str(THERMAL_TESTS) not in sys.path:
        sys.path.insert(0, str(THERMAL_TESTS))
    import _thermal_fixture as fx

    from gridq.thermal.turn_up import build_turn_up

    reduction = fx.built(variant)
    turn_up = build_turn_up(fx.plant(fx.raw(variant), fx.MEDIA[variant]), fx.request(), reduction)
    return reduction.surface, turn_up.turn_up


def _dump(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = obj.model_dump(mode="json")
    return out


def build_surface_base() -> dict[str, Any]:
    return _dump(_built("base")[0])


def build_turn_up_base() -> dict[str, Any]:
    return _dump(_built("base")[1])


def build_surface_tight() -> dict[str, Any]:
    return _dump(_built("tight")[0])


def build_turn_up_tight() -> dict[str, Any]:
    return _dump(_built("tight")[1])


def _instruction_common(instruction_id: str, surface: Any) -> dict[str, Any]:
    from gridq.contracts.thermal_flex import availability_ref

    return {
        "contract": "IC-11",
        "contract_version": "1.2.0",
        "instruction_id": instruction_id,
        "site_id": surface.site_id,
        "availability": _dump(availability_ref(surface)),
        "issued_at": "2027-01-12T13:00:00Z",
        "issuer_role": "neura_dispatch",
        "issuer_id": "SYNTHETIC-b2-dispatch",
        "on_behalf_of": {"kind": "not_applicable", "reason": "synthetic: the site's own cost"},
        "stream": {"kind": "not_applicable", "reason": "synthetic: no revenue stream"},
        "ack_deadline": "2027-01-12T13:30:00Z",
    }


def _first_point(surface: Any, cells: Any, minute: int) -> Any:
    """The first curve point of the winter cell holding ``minute`` (local time = UTC in January)."""
    band = next(b for b in surface.bands if b.start_minute <= minute < b.end_minute)
    cell = next(c for c in cells if (c.season_id, c.band_id) == ("winter", band.band_id))
    return cell.availability.curve[0]


def build_reduction() -> dict[str, Any]:
    surface, turn_up = _built("base")
    up = _first_point(surface, turn_up.turn_up.cells, 14 * 60)
    start_min = 14 * 60 + up.duration_min
    p = _first_point(surface, surface.cells, start_min)
    return {
        **_instruction_common("SYNTHETIC-IC11-V120-REDUCTION-0001", surface),
        "reduction_kw": p.reduction_kw,
        "start": f"2027-01-12T{start_min // 60:02d}:{start_min % 60:02d}:00Z",
        "duration_min": p.duration_min,
    }


def build_pre_cool() -> dict[str, Any]:
    from gridq.contracts.thermal_flex import FlexInstruction, flex_instruction_ref, turn_up_ref

    surface, turn_up = _built("base")
    up = _first_point(surface, turn_up.turn_up.cells, 14 * 60)
    reduction = FlexInstruction.model_validate_json(json.dumps(build_reduction()))
    return {
        **_instruction_common("SYNTHETIC-IC11-V120-PRE-COOL-0001", surface),
        "turn_up": _dump(turn_up_ref(turn_up)),
        "direction": "increase",
        "increase_kw": up.increase_kw,
        "start": "2027-01-12T14:00:00Z",
        "duration_min": up.duration_min,
        "buys": _dump(flex_instruction_ref(reduction)),
    }


def build_turn_up_tight_instruction() -> dict[str, Any]:
    from gridq.contracts.thermal_flex import turn_up_ref

    surface, turn_up = _built("tight")
    return {
        **_instruction_common("SYNTHETIC-IC11-V120-TURN-UP-TIGHT-0001", surface),
        "turn_up": _dump(turn_up_ref(turn_up)),
        "direction": "increase",
        "increase_kw": 5,
        "start": "2027-01-12T14:00:00Z",
        "duration_min": 30,
        "buys": {"kind": "not_applicable", "reason": "synthetic: a turn-up for a price trough"},
    }


def _ack(ack_id: str, instruction: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
    from gridq.contracts.thermal_flex import TurnUpInstruction

    obj = TurnUpInstruction.model_validate_json(json.dumps(instruction))
    return {
        "contract": "IC-11",
        "contract_version": "1.2.0",
        "ack_id": ack_id,
        "instruction_id": obj.instruction_id,
        "instruction_hash": obj.content_hash(),
        "acknowledged_at": "2027-01-12T13:01:00Z",
        "responder_id": "SYNTHETIC-thermal-controller",
        "response": response,
    }


def build_ack_pre_cool() -> dict[str, Any]:
    return _ack("SYNTHETIC-IC11-V120-ACK-0001", build_pre_cool(), {"kind": "accepted"})


def build_ack_not_offered() -> dict[str, Any]:
    return _ack(
        "SYNTHETIC-IC11-V120-ACK-0002",
        build_turn_up_tight_instruction(),
        {
            "kind": "rejected",
            "reason_code": "direction_not_offered",
            "detail": "synthetic: the surface declares no turn-up capability (no_spare_capacity)",
        },
    )


BUILDERS = {
    SURFACE_BASE: build_surface_base,
    TURN_UP_BASE: build_turn_up_base,
    SURFACE_TIGHT: build_surface_tight,
    TURN_UP_TIGHT: build_turn_up_tight,
    REDUCTION: build_reduction,
    PRE_COOL: build_pre_cool,
    ACK_PRE_COOL: build_ack_pre_cool,
    TURN_UP_TIGHT_INSTRUCTION: build_turn_up_tight_instruction,
    ACK_NOT_OFFERED: build_ack_not_offered,
}


def main() -> None:
    FIXTURES_IC11_V120.mkdir(parents=True, exist_ok=True)
    for name, build in BUILDERS.items():
        (FIXTURES_IC11_V120 / name).write_text(render(build()), encoding="utf-8")
        print(f"wrote {name}")


if __name__ == "__main__":
    main()
