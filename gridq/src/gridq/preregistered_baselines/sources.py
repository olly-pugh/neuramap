"""The P376 source record: what the BL01 replica was checked against, fetched and hashed
(WP-LEDGER-04; ``docs/methods/import_reduction_baseline_method_v1.md`` section 3).

The method document is frozen at its pre-registration hash, so a later reading of its sources
cannot edit it. This record sits beside it instead. For each source it holds the URL asked for and
the URL served, the retrieval time, the SHA-256 of the bytes served, the extraction rule and the
SHA-256 of the extracted text, the version and effective date the publisher states, and one
`ClauseCheck` per clause the method relies on: a verbatim quote, found in the extracted text, and
the method sections it supports. What could still not be read stays in ``unconfirmed`` with the ask
that would settle it. Nothing in this record changes a rule of the method; a disagreement found
here would be a new method version (method section 14.4), never an edit.

The record is written by ``scripts/ledger04_capture_sources.py`` (network, run by a person or an
agent) and read offline here. ``p376_sources.v1.json`` is pinned by its file SHA-256, as the
registry is, so a later capture is a new file, not an overwrite.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, model_validator

from gridq.contracts._base import (
    ContractModel,
    IsoDate,
    NonEmptyStr,
    NotApplicable,
    Sha256,
    UtcInstant,
)

__all__ = [
    "SOURCES_PATH",
    "SOURCES_SHA256",
    "ClauseCheck",
    "P376SourceRecord",
    "SourceCapture",
    "SourcesTampered",
    "UnconfirmedPoint",
    "load_sources",
]

SOURCES_PATH: Final = Path(__file__).with_name("p376_sources.v1.json")
#: SHA-256 of the record file's bytes. A re-capture is ``p376_sources.v2.json``, never an edit.
SOURCES_SHA256: Final = "sha256:aa6e444b407f94a9ad161d91bc8af577a731167879bb5df77e71c1bf967d3be8"


class ClauseCheck(ContractModel):
    """One clause the method relies on, quoted verbatim from the extracted text."""

    clause: NonEmptyStr
    quote: NonEmptyStr
    #: True when ``quote`` occurred in the extracted text at capture, whitespace ignored (the
    #: publisher's markup splits words at glossary links, so spacing is not evidence).
    found: bool
    #: The method sections (or parameter register rows) this clause supports.
    supports: tuple[NonEmptyStr, ...] = Field(min_length=1)
    #: ``confirmed``: the source says what the method takes from it. ``discrepancy_recorded``:
    #: the source disagrees with itself here and the method records which reading it takes.
    #: ``resolves_unconfirmed``: the clause settles a point the method marked [U].
    reading: Literal["confirmed", "discrepancy_recorded", "resolves_unconfirmed"]
    note: NonEmptyStr | NotApplicable


class SourceCapture(ContractModel):
    """One document as served on one retrieval."""

    ref: NonEmptyStr
    title: NonEmptyStr
    publisher: NonEmptyStr
    url_requested: NonEmptyStr
    url_served: NonEmptyStr
    retrieved_at: UtcInstant
    http_status: Literal[200]
    content_type: NonEmptyStr
    sha256_bytes: Sha256
    extraction: NonEmptyStr
    sha256_text: Sha256
    #: The version and effective date the publisher states for the document, as stated.
    stated_version: NonEmptyStr | NotApplicable
    stated_effective: IsoDate | NotApplicable
    stated_status: NonEmptyStr | NotApplicable
    #: How this capture relates to what the method's author read (same bytes, same version, a
    #: later version with the clauses unchanged, ...).
    against_method: NonEmptyStr
    clauses: tuple[ClauseCheck, ...] = Field(min_length=1)


class UnconfirmedPoint(ContractModel):
    """A point the method marks [U] or leaves to a source not read, still open after capture."""

    method_section: NonEmptyStr
    point: NonEmptyStr
    why_open: NonEmptyStr
    #: Who can settle it and how. A person's action where it needs one.
    ask: NonEmptyStr


class P376SourceRecord(ContractModel):
    kind: Literal["p376_source_record"]
    version: Literal[1]
    method_id: Literal["import_reduction_baseline_method"]
    method_hash: Sha256
    captured_on: IsoDate
    captured_by: NonEmptyStr
    sources: tuple[SourceCapture, ...] = Field(min_length=1)
    unconfirmed: tuple[UnconfirmedPoint, ...]

    @model_validator(mode="after")
    def _consistent(self) -> P376SourceRecord:
        refs = [s.ref for s in self.sources]
        if len(refs) != len(set(refs)):
            raise ValueError("one capture per source ref")
        for s in self.sources:
            if s.retrieved_at.date() != self.captured_on:
                raise ValueError(f"{s.ref} was not retrieved on the capture date")
            for c in s.clauses:
                if not c.found:
                    raise ValueError(f"{s.ref} {c.clause}: a quote not found is not a check")
        return self

    def clause_ids(self, ref: str) -> set[str]:
        for s in self.sources:
            if s.ref == ref:
                return {c.clause for c in s.clauses}
        raise KeyError(ref)

    def capture(self, ref: str) -> SourceCapture:
        for s in self.sources:
            if s.ref == ref:
                return s
        raise KeyError(ref)


class SourcesTampered(ValueError):
    """The record file's bytes are not the pinned bytes."""


def load_sources(path: Path = SOURCES_PATH, *, pin: str = SOURCES_SHA256) -> P376SourceRecord:
    raw = path.read_bytes()
    got = "sha256:" + hashlib.sha256(raw).hexdigest()
    if got != pin:
        raise SourcesTampered(f"{path.name} is {got}, pinned {pin}")
    return P376SourceRecord.model_validate_json(raw)
