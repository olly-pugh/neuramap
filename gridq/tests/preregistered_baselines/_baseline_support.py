"""Builders for WP-LEDGER-04's tests. **Every record here is a synthetic fixture.**

Tenants and sites start ``SYNTHETIC-``, every IC-14 record is ``record_class: synthetic_fixture``
with source protocol ``simulated``, every IC-11 record is ``synthetic_fixture``, and every value is
an arithmetic pattern computed in code, never a measurement. Nothing is written to disk.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gridq.contracts.audit import GENESIS_PREV_HASH
from gridq.contracts.telemetry_series import SeriesDescriptor, TelemetryBatch
from gridq.preregistered_baselines.telemetry_binding import Ic14Series

ROOT = Path(__file__).resolve().parents[2]
ORG = "SYNTHETIC-ORG-LEDGER04"
SITE = "SYNTHETIC-DC-LEDGER04"
BLOCK = timedelta(minutes=30)
MIN = timedelta(minutes=1)

#: A sample: a value in canonical units, ``None`` for a comms_lost gap, or a (value, quality)
#: pair for a value of another quality.
Sample = int | None | tuple[int, str]


def iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _na(reason: str) -> dict[str, str]:
    return {"kind": "not_applicable", "reason": f"synthetic fixture: {reason}"}


def _unknown(reason: str) -> dict[str, str]:
    return {"kind": "unknown", "reason": f"synthetic fixture: {reason}"}


def _head(point: str) -> dict[str, Any]:
    return {
        "contract": "IC-14",
        "contract_version": "1.0.0",
        "tenant": {"kind": "tenant_key", "org_id": ORG, "org_kind": "customer", "site_id": SITE},
        "site_id": SITE,
        "series_id": f"{ORG}/{SITE}/{point}",
        "data_class": "customer_commercial",
        "record_class": "synthetic_fixture",
    }


def descriptor(point: str) -> SeriesDescriptor:
    kind, asset_id, quantity, role, aspect = point.split(".")
    temperature = quantity == "temperature"
    metered = role in ("revenue_meter", "operational_meter")
    data = {
        **_head(point),
        "kind": "series_descriptor",
        "name": {
            "asset_kind": kind,
            "asset_id": asset_id,
            "quantity": quantity,
            "role": role,
            "aspect": aspect,
        },
        "unit": "millidegree_C" if temperature else "W",
        "resolution": "standard_1min",
        "source": {"kind": "source_address", "protocol": "simulated", "address": f"sim:{point}"},
        "source_scaling": {
            "kind": "source_scaling",
            "source_unit_ucum": "Cel" if temperature else "W",
            "scale_num": 1000 if temperature else 1,
            "scale_den": 1,
            "offset": 0,
        },
        "brick_class": _na("no Brick class chosen"),
        "plausible_min": -60_000 if temperature else -1_000_000_000,
        "plausible_max": 80_000 if temperature else 1_000_000_000,
        "meter": _unknown("no meter certificate") if metered else _na("not metered"),
        "freshness": {
            "kind": "freshness_policy",
            "stale_after_ms": 3_600_000,
            "lost_after_ms": 7_200_000,
        },
        "max_batch_bytes": 65_536,
    }
    return SeriesDescriptor.model_validate_json(json.dumps(data))


def _segments(samples: list[Sample]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for slot, s in enumerate(samples):
        if s is None:
            if out and out[-1]["kind"] == "gap":
                out[-1]["last_slot"] = slot
            else:
                out.append({"kind": "gap", "first_slot": slot, "last_slot": slot})
                out[-1]["reason"] = "comms_lost"
            continue
        value, quality = s if isinstance(s, tuple) else (s, "good")
        last = out[-1] if out else None
        if last is not None and last["kind"] == "values" and last["quality"] == quality:
            last["values"].append(value)
        else:
            out.append(
                {"kind": "values", "first_slot": slot, "values": [value], "quality": quality}
            )
    return out


def series(
    point: str,
    start: datetime,
    blocks: int,
    sample: Callable[[datetime], Sample],
    *,
    unsynchronised: Iterable[datetime] = (),
    offset_ms: dict[datetime, int] | None = None,
) -> Ic14Series:
    """One standard_1min series of ``blocks`` half-hour batches from ``start``, sample by sample.
    Blocks starting at an instant in ``unsynchronised`` are stamped on an unsynchronised clock;
    blocks in ``offset_ms`` state that clock offset bound instead of 20 ms."""
    d = descriptor(point)
    dh = d.content_hash()
    loose = set(unsynchronised)
    head = _head(point)
    prev = GENESIS_PREV_HASH
    batches: list[TelemetryBatch] = []
    for k in range(blocks):
        origin = start + k * BLOCK
        synced = origin not in loose
        mono = k * 1_800_000
        data = {
            **head,
            "kind": "telemetry_batch",
            "descriptor_hash": dh,
            "sender_id": "SYNTHETIC-EDGE-LEDGER04",
            "stream_epoch": 0,
            "seq": k,
            "prev_batch_hash": prev,
            "prior_epoch_head": _na("stream epoch 0"),
            "origin": iso(origin),
            "resolution": "standard_1min",
            "slot_count": 30,
            "segments": _segments([sample(origin + i * MIN) for i in range(30)]),
            "clock": {
                "kind": "clock_statement",
                "stamped_by": "edge_acquisition",
                "clock_state": "synchronised" if synced else "unsynchronised",
                "clock_offset_bound_ms": (
                    (offset_ms or {}).get(origin, 20)
                    if synced
                    else _unknown("not yet synchronised")
                ),
                "boot_id": "SYNTHETIC-BOOT-0",
                "mono_origin_ms": mono,
                "mono_end_ms": mono + 1_740_000,
                "receipt_lag_ms": _na("stamped by the edge"),
            },
            "sealed_at": iso(origin + BLOCK + timedelta(seconds=1)),
            "ic5": _na("no IC-5 link in this fixture"),
        }
        b = TelemetryBatch.model_validate_json(json.dumps(data))
        batches.append(b)
        prev = b.content_hash()
    return Ic14Series(kind="ic14_series", descriptor=d, batches=tuple(batches))


def ic11_surface(**changes: Any) -> dict[str, Any]:
    """The IC-11 chilled-water synthetic surface fixture, re-sited to this module's site."""
    path = ROOT / "tests/contracts/fixtures/ic11_surface_chilled_water_modelled.synthetic.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    data.update(
        surface_id="ic11-synthetic-ledger04",
        site_id=SITE,
        topology=["air_cooled_chillers", "crah_crac", "free_cooling"],
    )
    data.update(changes)
    return data
