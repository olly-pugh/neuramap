"""Mutation checks for WP-THERM-12: each guard on the turn-up certificate and the live admission is
weakened in memory, in a fresh interpreter, and the test named beside it must go red (pytest exit
1). Each test node has a control (same node, same finder, source unmutated: exit 0). The runner is
the IC-11 one (``tests/contracts/_contracts_support.run_mutant``).

Covered: the loop band (it binds on the base fixture, to within a tenth of its allowance), the
capacity head (it is what makes the tight fixture declare no turn-up capability; the mutant
widens the head itself, because on the tight fixture the head is below 1 kW before the sweep
starts, so the sweep's own capacity check is never reached there), the three payback bounds
(ceiling, floor and peak) and admission's loop, inlet and staleness guards.

Left out on purpose: the hall band, the rate of change and the payback-room check never bind on
the SYNTHETIC fixtures (the loop band binds first, and the rate limit is 631 kW of surplus), so no
fixture can make their mutants differ; the oracle still checks all three limits on every run.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "contracts"))
from _contracts_support import run_mutant  # noqa: E402

UP = "gridq.thermal.turn_up"
ADMIT = "gridq.thermal.admission"
FILE = TESTS / "test_thermal_turn_up.py"
QUICK = "test_quick_turn_up_firmness_check"

#: (guard, module, exact source text, its in-memory replacement, test file, test).
MUTATIONS: list[tuple[str, str, str, str, Path, str]] = [
    (
        "loop band",
        UP,
        "            (e + ca * d) / c > l_down,\n",
        "            (e + ca * d) / c > l_down + 0.5,\n",
        FILE,
        QUICK,
    ),
    (
        "capacity head (tight fixture)",
        UP,
        "    head = np.where(xh > plant.capacity_kwth, -np.inf, head)\n",
        "    head = np.where(xh > plant.capacity_kwth, -np.inf, head) + 20.0\n",
        FILE,
        "test_the_tight_plant_declares_no_turn_up_capability_and_the_oracle_agrees",
    ),
    (
        "payback energy ceiling",
        UP,
        "        energy = math.ceil(e_max / 3600.0 * hi_slope)\n",
        "        energy = math.ceil(e_max / 3600.0 * hi_slope * 0.5)\n",
        FILE,
        QUICK,
    ),
    (
        "payback energy floor",
        UP,
        "        floor_kwh = min(energy, max(0, math.floor(e_min / 3600.0 * lo_slope)))\n",
        "        floor_kwh = min(energy, max(0, math.floor(e_min / 3600.0 * lo_slope * 2)))\n",
        FILE,
        QUICK,
    ),
    (
        "payback peak",
        UP,
        "        peak = max(1, math.ceil(u_peak * hi_slope))\n",
        "        peak = max(1, math.ceil(u_peak * hi_slope * 0.5))\n",
        FILE,
        QUICK,
    ),
    (
        "admission loop guard",
        ADMIT,
        "            low.loop_c < p.loop_min_c + SETTLE_MARGIN_K\n",
        "            low.loop_c < p.loop_min_c - 5.0\n",
        FILE,
        "test_admitted_pre_cools_from_cold_measured_states_stay_inside_the_band",
    ),
    (
        "admission inlet guard",
        ADMIT,
        "            or low.inlet_c < p.hall_floor_c + SETTLE_MARGIN_K\n",
        "            or low.inlet_c < p.hall_floor_c - 5.0\n",
        FILE,
        "test_a_pre_cool_that_would_take_the_inlet_below_the_binding_floor_is_refused",
    ),
    (
        "admission staleness",
        ADMIT,
        "    if isinstance(state, Unknown) or now - state.at > STALE_AFTER:\n",
        "    if isinstance(state, Unknown):\n",
        FILE,
        "test_unknown_or_stale_telemetry_and_a_running_payback_are_refused",
    ),
]
IDS = [m[0] for m in MUTATIONS]


def _source(module: str) -> str:
    spec = importlib.util.find_spec(module)
    assert spec is not None and spec.origin is not None
    return Path(spec.origin).read_text(encoding="utf-8")


#: One control per distinct (module, test node).
CONTROLS = sorted({(m[1], m[4], m[5]) for m in MUTATIONS})


@pytest.mark.parametrize("module,file,test", CONTROLS, ids=[f"{c[0]}:{c[2]}" for c in CONTROLS])
def test_the_control_passes_on_the_unmutated_source(module: str, file: Path, test: str) -> None:
    assert run_mutant(module, "", "", f"{file}::{test}") == 0, test


@pytest.mark.parametrize("guard,module,old,new,file,test", MUTATIONS, ids=IDS)
def test_weakening_a_guard_turns_its_test_red(
    guard: str, module: str, old: str, new: str, file: Path, test: str
) -> None:
    assert _source(module).count(old) == 1, guard
    assert run_mutant(module, old, new, f"{file}::{test}") == 1, guard
