"""Registration of the baseline methods, before any demonstrator data (WP-LEDGER-04, ADR-D10).

A method is registered by hash. Its document's pre-registration hash is the rule of
``docs/methods/cooling_flex_baseline_method_v1.md`` section 20.1: the SHA-256 of the file with the
one line beginning ``Pre-registration hash:`` removed. The registration record is an IC-4
`EvidenceObject` of type ``baseline_method``, issuer role ``neura_self_issued`` (ADR-D10 option
b), left unverified (rule R4: Neura cannot verify its own record), one per import-reduction stream
at ``ALL_SITES``. The records live in ``registry.v1.json`` beside this module, append-only and
pinned here by the file's SHA-256, so an edit to a registered record fails the pin.

"Registered before any demonstrator data exists" is checkable three ways:

1. **By hash.** The registered ``document_hash`` recomputes from the method file, equals the hash
   the file states, and for the cooling method equals the hash WP-THERM-04 recorded at its tag.
2. **By time.** Each record states ``registered_no_later_than``, Neura's word. `anchors` lists
   who else can date the registration (GitHub events, RFC 3161 tokens) and derives the public
   bound; `anchors.require_preregistered` is the gate a consumer calls.
3. **By data.** `preregistration_verdict` compares the bound with the first live IC-14 sample a
   computation reads: earlier data makes the result "not pre-registered", stated on the result
   (method v1 section 20.6). Synthetic fixtures make it "synthetic", never evidence.

Every result names its registration and carries `SELF_ISSUED_LABEL`. Consumers admit the records
explicitly, by type (`resolve_registration`), as the IC-4 README table says.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, model_validator

from gridq.contracts._base import (
    ContractModel,
    NonEmptyStr,
    NotApplicable,
    Sha256,
    UtcInstant,
    not_applicable,
)
from gridq.contracts.evidence import (
    ALL_SITES,
    EvidenceObject,
    EvidenceRef,
    EvidenceType,
    NoExpiry,
    SelfIssuerRole,
    StreamScope,
    Unverified,
    evidence_ref,
    resolve_ref,
)
from gridq.contracts.telemetry_series import TelemetryBatch

__all__ = [
    "COOLING_METHOD_HASH",
    "COOLING_METHOD_ID",
    "COOLING_METHOD_PATH",
    "COOLING_METHOD_TAG",
    "HASH_LINE_PREFIX",
    "IMPORT_REDUCTION_METHOD_HASH",
    "IMPORT_REDUCTION_METHOD_ID",
    "IMPORT_REDUCTION_METHOD_PATH",
    "IMPORT_REDUCTION_METHOD_TAG",
    "IMPORT_REDUCTION_STREAMS",
    "REGISTRY_PATH",
    "REGISTRY_SHA256",
    "SELF_ISSUED_LABEL",
    "BaselineRegistration",
    "BaselineRegistry",
    "NotRegistered",
    "Preregistration",
    "RegistryTampered",
    "load_registry",
    "preregistration_hash",
    "preregistration_verdict",
    "registration_for",
    "resolve_registration",
    "stated_hash",
]

#: The line a method document states its own hash on, excluded from that hash (section 20.1).
HASH_LINE_PREFIX: Final = "Pre-registration hash:"

COOLING_METHOD_ID: Final = "cooling_baseline_method"
COOLING_METHOD_PATH: Final = "docs/methods/cooling_flex_baseline_method_v1.md"
COOLING_METHOD_TAG: Final = "methods/cooling-flex-baseline-v1"
#: The hash WP-THERM-04 recorded in the file, its commit message, its changelog entry and the
#: annotated tag ``methods/cooling-flex-baseline-v1`` (commit ca1644f, 2026-11-24).
COOLING_METHOD_HASH: Final = (
    "sha256:c164f04ce7c1058f41f205c263c0bef3e34c0108c8dda1a1eb615834b6f4e95a"
)

IMPORT_REDUCTION_METHOD_ID: Final = "import_reduction_baseline_method"
IMPORT_REDUCTION_METHOD_PATH: Final = "docs/methods/import_reduction_baseline_method_v1.md"
IMPORT_REDUCTION_METHOD_TAG: Final = "methods/import-reduction-baseline-v1"
#: Recorded in the file's last line; recomputed by the registration tests.
IMPORT_REDUCTION_METHOD_HASH: Final = (
    "sha256:b16346c9f47aa5c795915f994a199c11e3911937dd293fe3b7e5c5f279f0e9a2"
)

#: The import-reduction streams in GridQ's `MarketStream` vocabulary (spec B6-04). Each method is
#: registered once per stream, at ALL_SITES: IC-4 has no scope wider than one stream.
IMPORT_REDUCTION_STREAMS: Final = (
    "BALANCING_MECHANISM",
    "DFS",
    "LOCAL_FLEX_PICLO",
    "WHOLESALE_P415",
)

REGISTRY_PATH: Final = Path(__file__).with_name("registry.v1.json")
#: SHA-256 of the registry file's bytes. Appending a record changes it, with the test that pins
#: the v1 records' content hashes; editing a record cannot pass both.
REGISTRY_SHA256: Final = "sha256:9285810cdda249de026f8a034a04fe8e02dea7413196ca8f306cc569feec0b48"

SELF_ISSUED_LABEL: Final = (
    "self-issued by Neura (ADR-D10 option b): unverified; a verifier recomputes it and does not "
    "approve it"
)


def preregistration_hash(data: bytes) -> str:
    """``sha256:`` plus the SHA-256 of ``data`` without its ``Pre-registration hash:`` line(s),
    each with its newline: ``grep -v '^Pre-registration hash:' file | shasum -a 256``."""
    kept = [
        line
        for line in data.splitlines(keepends=True)
        if not line.startswith(HASH_LINE_PREFIX.encode())
    ]
    return "sha256:" + hashlib.sha256(b"".join(kept)).hexdigest()


def stated_hash(data: bytes) -> str:
    """The hash a method document states on its ``Pre-registration hash:`` line."""
    lines = [
        line.decode("utf-8")
        for line in data.splitlines()
        if line.startswith(HASH_LINE_PREFIX.encode())
    ]
    if len(lines) != 1:
        raise ValueError(f"a method document states its hash on exactly one line, not {len(lines)}")
    return lines[0].removeprefix(HASH_LINE_PREFIX).strip()


# --------------------------------------------------------------------------------------------
# The registration record
# --------------------------------------------------------------------------------------------


class BaselineRegistration(ContractModel):
    """One method version, registered by hash, with its IC-4 objects (one per stream)."""

    kind: Literal["baseline_registration"]
    method_id: Literal["cooling_baseline_method", "import_reduction_baseline_method"]
    version: Literal[1]
    document_path: NonEmptyStr
    hash_rule: Literal["sha256 of the file without its 'Pre-registration hash:' line"]
    document_hash: Sha256
    tag: NonEmptyStr
    #: A time no later than which this record existed (the commit that added it predates it).
    registered_no_later_than: UtcInstant
    decision: Literal["ADR-D10 option b"]
    evidence: tuple[EvidenceObject, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _evidence(self) -> BaselineRegistration:
        streams: list[str] = []
        for obj in self.evidence:
            if obj.evidence_type is not EvidenceType.BASELINE_METHOD:
                raise ValueError("a baseline registration holds baseline_method objects only")
            if obj.issuer.role is not SelfIssuerRole.NEURA_SELF_ISSUED:
                raise ValueError("Neura registers its own method: issuer role neura_self_issued")
            if not isinstance(obj.verification, Unverified):
                raise ValueError("a self-issued method is unverified (IC-4 rule R4)")
            if obj.record_class != "registered":
                raise ValueError("a registration is a registered record, not a fixture")
            if obj.document_hash != self.document_hash:
                raise ValueError("every object registers this record's document hash")
            if obj.issuer.reference != self.tag:
                raise ValueError("issuer.reference names the method's tag")
            if not isinstance(obj.expiry, NoExpiry):
                raise ValueError("a registered method does not lapse; it is withdrawn by record")
            if not isinstance(obj.scope, StreamScope) or obj.scope.site_id != ALL_SITES:
                raise ValueError("a method is registered per stream at ALL_SITES")
            if obj.issued_on > self.registered_no_later_than.date():
                raise ValueError("issued_on cannot be after registered_no_later_than")
            streams.append(obj.scope.stream)
        if streams != sorted(set(streams)):
            raise ValueError("one object per stream, ordered by stream")
        return self

    def content_hash(self) -> str:
        from gridq.contracts._base import content_hash

        return content_hash(self)

    def ref(self, stream: str) -> EvidenceRef:
        """The IC-4 reference an IC-11 surface or a ledger record cites for ``stream``."""
        for obj in self.evidence:
            if isinstance(obj.scope, StreamScope) and obj.scope.stream == stream:
                return evidence_ref(obj)
        raise NotRegistered(f"{self.method_id} v{self.version} is not registered for {stream}")


class BaselineRegistry(ContractModel):
    """The append-only registry file: records in the order they were registered."""

    kind: Literal["baseline_registry"]
    records: tuple[BaselineRegistration, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> BaselineRegistry:
        keys = [(r.method_id, r.version) for r in self.records]
        if len(keys) != len(set(keys)):
            raise ValueError("one registration per method version")
        return self


class RegistryTampered(ValueError):
    """The registry file's bytes are not the pinned bytes."""


class NotRegistered(LookupError):
    """No registration for the method, version or stream asked for."""


def load_registry(path: Path = REGISTRY_PATH, *, pin: str = REGISTRY_SHA256) -> BaselineRegistry:
    """The registry, after checking its bytes against the pin. Raises `RegistryTampered`."""
    raw = path.read_bytes()
    got = "sha256:" + hashlib.sha256(raw).hexdigest()
    if got != pin:
        raise RegistryTampered(f"{path.name} is {got}, pinned {pin}")
    return BaselineRegistry.model_validate_json(raw)


def registration_for(
    method_id: str, version: int = 1, registry: BaselineRegistry | None = None
) -> BaselineRegistration:
    reg = registry if registry is not None else load_registry()
    for r in reg.records:
        if (r.method_id, r.version) == (method_id, version):
            return r
    raise NotRegistered(f"{method_id} v{version} is not registered")


def resolve_registration(ref: EvidenceRef, objects: Iterable[EvidenceObject]) -> EvidenceObject:
    """Resolve a cited baseline method, admitting Neura's self-issued record for this type only
    (IC-4 README: "Registering or looking up a baseline method ... Yes, explicitly")."""
    return resolve_ref(
        ref, objects, expected_type=EvidenceType.BASELINE_METHOD, admit_self_issued=True
    )


def json_bytes(registry: BaselineRegistry) -> bytes:
    """The registry file's bytes: canonical JSON, indented for review, one trailing newline."""
    data = json.loads(registry.model_dump_json())
    return (json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


# --------------------------------------------------------------------------------------------
# The verdict on a computation's inputs (method v1 section 20.6; BL01 replica section 13)
# --------------------------------------------------------------------------------------------


class Preregistration(ContractModel):
    kind: Literal["preregistration"]
    method_id: NonEmptyStr
    document_hash: Sha256
    registration_hash: Sha256
    registered_no_later_than: UtcInstant
    status: Literal["preregistered", "not_preregistered", "synthetic"]
    first_live_sample: UtcInstant | NotApplicable
    label: NonEmptyStr

    @model_validator(mode="after")
    def _consistent(self) -> Preregistration:
        live = not isinstance(self.first_live_sample, NotApplicable)
        if live == (self.status == "synthetic"):
            raise ValueError("a synthetic verdict has no live sample; any other has one")
        if live and isinstance(self.first_live_sample, datetime):
            before = self.first_live_sample < self.registered_no_later_than
            if before != (self.status == "not_preregistered"):
                raise ValueError("not_preregistered exactly when live data predates registration")
        return self


def preregistration_verdict(
    registration: BaselineRegistration, batches: Iterable[TelemetryBatch]
) -> Preregistration:
    """Whether every live IC-14 batch a computation read starts at or after the registration.
    A computation may not mix live and synthetic records (`ValueError`)."""
    seen = list(batches)
    classes = {b.record_class for b in seen}
    if classes == {"live", "synthetic_fixture"}:
        raise ValueError("a computation reads live or synthetic records, never both")
    live = [b.origin for b in seen if b.record_class == "live"]
    first: datetime | NotApplicable
    if live:
        first = min(live)
        status: Literal["preregistered", "not_preregistered", "synthetic"] = (
            "not_preregistered"
            if first < registration.registered_no_later_than
            else "preregistered"
        )
    else:
        first = not_applicable("synthetic fixtures only: never evidence")
        status = "synthetic"
    return Preregistration(
        kind="preregistration",
        method_id=registration.method_id,
        document_hash=registration.document_hash,
        registration_hash=registration.content_hash(),
        registered_no_later_than=registration.registered_no_later_than,
        status=status,
        first_live_sample=first,
        label=SELF_ISSUED_LABEL,
    )
