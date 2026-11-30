"""WP-LEDGER-04 acceptance 2, by the code itself: the baseline computations can read nothing but
the IC-14 series they are handed.

`test_telemetry_binding.py` checks the signatures. This file checks the source: the compute modules
import only the standard library's pure parts, numpy, pydantic, four contract modules and this
package; they open no file (one exception: the cooling module hashes its own source for the
code hash its results carry); they name no data directory. At run time, a measured input that is
not a sequence of `Ic14Series` is refused before anything is computed.
"""

from __future__ import annotations

import ast
import inspect
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from gridq.preregistered_baselines import bl01, cooling, telemetry_binding
from gridq.preregistered_baselines.registration import (
    IMPORT_REDUCTION_METHOD_ID,
    registration_for,
)
from gridq.preregistered_baselines.telemetry_binding import NotIc14, require_ic14

MODULES = (bl01, cooling, telemetry_binding)
#: Contract modules a computation may import: shapes and hashing, never I/O.
CONTRACTS = {
    "gridq.contracts._base",
    "gridq.contracts.evidence",
    "gridq.contracts.telemetry_series",
    "gridq.contracts.thermal_flex",
}
#: Package modules a computation may import.
PACKAGE = {
    "gridq.preregistered_baselines.registration",
    "gridq.preregistered_baselines.telemetry_binding",
}
#: Standard-library modules that reach outside the process (files, network, processes, stores).
STDLIB_IO = {
    "ftplib",
    "glob",
    "http",
    "io",
    "os",
    "pickle",
    "shelve",
    "shutil",
    "socket",
    "sqlite3",
    "subprocess",
    "tempfile",
    "urllib",
    "csv",
}
READS = {"open", "read_text", "read_bytes", "loadtxt", "genfromtxt", "load", "fromfile"}


def _tree(module) -> ast.Module:
    return ast.parse(Path(inspect.getfile(module)).read_text(encoding="utf-8"))


def _imports(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative imports hide what is read"
            assert node.module is not None
            found.add(node.module)
    return found


def _allowed(name: str) -> bool:
    top = name.split(".")[0]
    if name == "__future__":
        return True
    if top in sys.stdlib_module_names:
        return top not in STDLIB_IO
    if top in ("numpy", "pydantic"):
        return True
    return name in CONTRACTS or name in PACKAGE


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.__name__.rsplit(".", 1)[1])
def test_compute_modules_import_nothing_that_reads_data(module):
    imported = _imports(_tree(module))
    refused = sorted(n for n in imported if not _allowed(n))
    assert not refused, refused


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.__name__.rsplit(".", 1)[1])
def test_compute_modules_open_no_file(module):
    calls = []
    for node in ast.walk(_tree(module)):
        if isinstance(node, ast.Call):
            f = node.func
            name = (
                f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            )
            if name in READS or name in ("__import__", "import_module", "eval", "exec"):
                calls.append((name, ast.unparse(node)))
    allowed = [("read_bytes", "Path(__file__).read_bytes()")] if module is cooling else []
    assert calls == allowed


@pytest.mark.parametrize("module", MODULES, ids=lambda m: m.__name__.rsplit(".", 1)[1])
def test_compute_modules_name_no_data_directory(module):
    strings = [
        n.value
        for n in ast.walk(_tree(module))
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert not [s for s in strings if "data/" in s or "examples/real" in s or ".csv" in s]


def test_the_allow_list_refuses_what_it_should():
    assert not _allowed("os")
    assert not _allowed("urllib.request")
    assert not _allowed("pandas")
    assert not _allowed("gridq.contracts.site_registry")
    assert not _allowed("gridq.ingestion")
    assert _allowed("fractions") and _allowed("numpy") and _allowed("gridq.contracts._base")


# --------------------------------------------------------------------------------------------
# At run time
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "a string",
        [{"kind": "ic14_series"}],
        [[1.0, 2.0, 3.0]],
        (1.0, 2.0),
        {"series": []},
    ],
    ids=["str", "dict", "list", "floats", "mapping"],
)
def test_measured_input_that_is_not_ic14_is_refused(bad):
    with pytest.raises(NotIc14):
        require_ic14(bad, "test input")


def test_compute_bl01_refuses_a_non_ic14_entity_before_computing():
    with pytest.raises(NotIc14):
        bl01.compute_bl01(
            registration=registration_for(IMPORT_REDUCTION_METHOD_ID),
            stream="DFS",
            entity=[{"t": datetime(2026, 1, 1, tzinfo=UTC), "kw": 1.0}],  # type: ignore[list-item]
            calendar=None,  # type: ignore[arg-type]
            event_days=None,  # type: ignore[arg-type]
            dispatch=None,  # type: ignore[arg-type]
        )


def test_every_cooling_entry_point_reads_telemetry_through_the_guard():
    guarded = inspect.getsource(cooling._drivers)
    assert "require_ic14(telemetry" in guarded
    for fn in (cooling.fit_model_card, cooling.same_day_adjustment, cooling.event_baseline):
        src = inspect.getsource(fn)
        assert "_drivers(plan, telemetry)" in src, fn.__name__
        # telemetry reaches nothing before the guard: the first use of it is the _drivers call
        body = src.split('"""', 2)[-1]
        assert body.index("telemetry") == body.index("_drivers(plan, telemetry)") + len(
            "_drivers(plan, "
        ), fn.__name__


def test_cooling_drivers_refuse_a_non_ic14_series():
    with pytest.raises(NotIc14):
        cooling._drivers(None, [date(2026, 1, 1)])  # type: ignore[arg-type,list-item]
