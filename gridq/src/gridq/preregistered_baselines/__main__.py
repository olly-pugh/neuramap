"""Verify the baseline registry offline: ``python -m gridq.preregistered_baselines``.

Checks, from the repository root: the registry file's bytes against the pin; for each record,
that the method file recomputes to the registered hash and states that hash; and that the cooling
record's hash is the one WP-THERM-04 recorded. Exits 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path

from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    COOLING_METHOD_ID,
    IMPORT_REDUCTION_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_ID,
    RegistryTampered,
    load_registry,
    preregistration_hash,
    stated_hash,
)

_PINNED = {
    COOLING_METHOD_ID: COOLING_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_ID: IMPORT_REDUCTION_METHOD_HASH,
}


def verify(root: Path) -> list[str]:
    """The failures, empty when the registry verifies."""
    try:
        registry = load_registry()
    except RegistryTampered as exc:
        return [str(exc)]
    failures: list[str] = []
    for r in registry.records:
        data = (root / r.document_path).read_bytes()
        got = preregistration_hash(data)
        if got != r.document_hash:
            failures.append(f"{r.document_path}: recomputes to {got}, registered {r.document_hash}")
        if stated_hash(data) != r.document_hash:
            failures.append(f"{r.document_path}: states another hash than the registered one")
        if _PINNED.get(r.method_id) != r.document_hash:
            failures.append(f"{r.method_id}: the registered hash is not the pinned one")
    return failures


def main() -> int:
    failures = verify(Path.cwd())
    for f in failures:
        print(f"FAIL {f}")
    if not failures:
        print("baseline registry verifies: pin, recomputed hashes, stated hashes")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
