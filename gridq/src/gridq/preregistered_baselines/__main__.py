"""Verify the baseline registry offline: ``python -m gridq.preregistered_baselines``.

Checks, from the repository root: the registry file's bytes against the pin; for each record,
that the method file recomputes to the registered hash and states that hash; and that the cooling
record's hash is the one WP-THERM-04 recorded; the P376 source record against its pin; and that
each record's stated bound is backed by a third-party time anchor. Prints the public bound (the
earliest time a stranger can check the registration). Exits 0 when every check passes, 1
otherwise. The RFC 3161 tokens are verified by the tests, with openssl.
"""

from __future__ import annotations

import sys
from pathlib import Path

from gridq.preregistered_baselines.anchors import Unanchored, load_anchors, public_bound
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
from gridq.preregistered_baselines.sources import SourcesTampered, load_sources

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
        try:
            anchored = public_bound(load_anchors(), r.document_hash, public=False)
        except Unanchored as exc:
            failures.append(f"{r.method_id}: {exc}")
        else:
            if anchored > r.registered_no_later_than:
                failures.append(
                    f"{r.method_id}: no third-party anchor by {r.registered_no_later_than}"
                )
    try:
        load_sources()
    except SourcesTampered as exc:
        failures.append(str(exc))
    return failures


def main() -> int:
    failures = verify(Path.cwd())
    for f in failures:
        print(f"FAIL {f}")
    if not failures:
        print(
            "baseline registry verifies: pin, recomputed hashes, stated hashes, "
            "third-party anchors, P376 source record"
        )
        anchors = load_anchors()
        for r in load_registry().records:
            bound = public_bound(anchors, r.document_hash)
            print(f"{r.method_id}: publicly checkable from {bound.isoformat()}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
