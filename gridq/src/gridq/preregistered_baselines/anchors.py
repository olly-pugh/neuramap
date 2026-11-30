"""Time anchors: who, other than Neura, can say when the registration existed (WP-LEDGER-04).

A registration is self-issued (ADR-D10 option b), so its own ``registered_no_later_than`` is
Neura's word. An anchor is a record, made by someone, that a given SHA-256 existed by a given time:
a git tag or commit (Neura's own clock), a GitHub event (GitHub's clock, on a push that carried
the bytes) or an RFC 3161 time-stamp token (a time-stamping authority's signature over the hash).
``anchors.v1.json`` lists them, with what each covers, whether it is third-party, whether a stranger
can see it, where to find it and how to check it. The tests check every anchor they can offline:
git anchors against the commit's bytes when the commit is in the clone, RFC 3161 tokens with
``openssl ts -verify``.

Two bounds follow, and they differ on purpose:

- **The stated bound** (``registered_no_later_than``) must be backed by at least one third-party
  anchor at or before it, of any visibility. For the v1 records that is GitHub's event on the
  private NeuraEnergy/uk repository.
- **The public bound** is the earliest time a stranger can check: the latest, over the method
  document and the registry, of each one's earliest third-party public anchor. Before it, only
  Neura and people with access to Neura's private repository can check the registration.

`require_preregistered` is ADR-D10's refusal at the use boundary: a consumer that needs a
pre-registered baseline (an IC-11 verification surface, a ledger record, a demonstrator report)
calls it and gets the verdict back, or `NotPreregistered`. By default it holds the first live
sample to the public bound, so "pre-registered" can be checked by someone outside Neura.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, model_validator

from gridq.contracts._base import ContractModel, NonEmptyStr, NotApplicable, Sha256, UtcInstant
from gridq.preregistered_baselines.registration import REGISTRY_SHA256, Preregistration

__all__ = [
    "ANCHORS_DIR",
    "ANCHORS_PATH",
    "AnchorRecord",
    "AnchoredSubject",
    "NotPreregistered",
    "TimeAnchor",
    "Unanchored",
    "load_anchors",
    "public_bound",
    "require_preregistered",
]

ANCHORS_PATH: Final = Path(__file__).with_name("anchors.v1.json")
#: RFC 3161 tokens and the authority's certificates, named by `TimeAnchor.token`.
ANCHORS_DIR: Final = Path(__file__).with_name("anchors")


class AnchoredSubject(ContractModel):
    """One thing an anchor proves existed: a method document (by its pre-registration hash, the
    section 20.1 rule) or a file (by the SHA-256 of its bytes)."""

    what: Literal["method_document", "registry_file", "sources_record"]
    #: Path relative to the GridQ project root (``gridq/`` in the fork, the root in NeuraEnergy/uk).
    path: NonEmptyStr
    sha256: Sha256
    #: How the anchor holds this subject: ``bytes`` (it holds or signs the file itself) or
    #: ``stated_in_registry`` (it signs the registry, which states this document's hash: a
    #: hash can only be stated once its preimage exists).
    held_as: Literal["bytes", "stated_in_registry"]


class TimeAnchor(ContractModel):
    anchor_id: NonEmptyStr
    method: Literal["git_tag", "git_commit", "github_event", "rfc3161"]
    covers: tuple[AnchoredSubject, ...] = Field(min_length=1)
    at: UtcInstant
    #: Whose clock the time is.
    authority: NonEmptyStr
    #: False for git: a tag or commit date is the author's own clock, settable at will.
    third_party: bool
    #: ``public`` when anyone can check the anchor; ``private`` when it needs access to a
    #: private repository.
    visibility: Literal["public", "private"]
    locator: NonEmptyStr
    #: The commit holding the subjects (git anchors; a GitHub push or branch event's head).
    git_commit: NonEmptyStr | NotApplicable
    #: Where the subjects sit inside that commit's tree (``gridq/`` in the fork, empty in uk).
    tree_prefix: str | NotApplicable
    #: The RFC 3161 token file in `ANCHORS_DIR`, and the SHA-256 of its bytes.
    token: NonEmptyStr | NotApplicable
    token_sha256: Sha256 | NotApplicable
    check: NonEmptyStr

    @model_validator(mode="after")
    def _consistent(self) -> TimeAnchor:
        git = self.method in ("git_tag", "git_commit")
        if git and self.third_party:
            raise ValueError("a git date is the author's own clock, never third-party")
        if not git and not self.third_party:
            raise ValueError("a GitHub event or an RFC 3161 token is third-party")
        tsa = self.method == "rfc3161"
        if tsa != isinstance(self.token, str) or tsa != isinstance(self.token_sha256, str):
            raise ValueError("an RFC 3161 anchor names its token and the token's hash; no other")
        if tsa and self.visibility != "public":
            raise ValueError("a token committed beside the registry is public")
        if tsa and sum(s.held_as == "bytes" for s in self.covers) != 1:
            raise ValueError("a token signs exactly one file's bytes")
        if not tsa and isinstance(self.git_commit, NotApplicable):
            raise ValueError("a git or GitHub anchor names the commit that holds the subjects")
        if isinstance(self.git_commit, str) != isinstance(self.tree_prefix, str):
            raise ValueError("a commit comes with the prefix its subjects sit under")
        return self

    def covers_hash(self, sha256: str) -> bool:
        return any(s.sha256 == sha256 for s in self.covers)


class AnchorRecord(ContractModel):
    kind: Literal["preregistration_anchors"]
    version: Literal[1]
    anchors: tuple[TimeAnchor, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> AnchorRecord:
        ids = [a.anchor_id for a in self.anchors]
        if len(ids) != len(set(ids)):
            raise ValueError("one anchor per id")
        return self

    def earliest(
        self, sha256: str, *, third_party: bool = True, public: bool = False
    ) -> TimeAnchor | None:
        """The earliest anchor covering ``sha256``; third-party only by default, public only
        when asked."""
        found = [
            a
            for a in self.anchors
            if a.covers_hash(sha256)
            and (a.third_party or not third_party)
            and (a.visibility == "public" or not public)
        ]
        return min(found, key=lambda a: a.at) if found else None


class Unanchored(LookupError):
    """No third-party anchor of the kind asked for covers the subject."""


class NotPreregistered(ValueError):
    """A result whose baseline cannot be shown to have been registered before its data."""


def load_anchors(path: Path = ANCHORS_PATH) -> AnchorRecord:
    return AnchorRecord.model_validate_json(path.read_bytes())


def public_bound(
    anchors: AnchorRecord,
    document_hash: str,
    registry_sha256: str = REGISTRY_SHA256,
    *,
    public: bool = True,
) -> datetime:
    """The earliest time a third party (a stranger, when ``public``) can check that both the
    method document and the registry holding its registration existed. Raises `Unanchored`."""
    times = []
    for subject in (document_hash, registry_sha256):
        a = anchors.earliest(subject, public=public)
        if a is None:
            kind = "public third-party" if public else "third-party"
            raise Unanchored(f"no {kind} anchor covers {subject}")
        times.append(a.at)
    return max(times)


def require_preregistered(
    verdict: Preregistration,
    anchors: AnchorRecord | None = None,
    *,
    registry_sha256: str = REGISTRY_SHA256,
    public: bool = True,
) -> Preregistration:
    """The verdict, if a consumer may present the result as pre-registered; else
    `NotPreregistered`. ADR-D10: a consumer that needs the property refuses what lacks it.

    Refused: a synthetic verdict (never evidence), a not-pre-registered verdict, and a verdict
    whose first live sample predates the anchored bound (public by default: see the module
    docstring). The result itself is not refused anywhere else: it stays labelled
    "not pre-registered" (D-NEW-LEDGER04-7); only this use of it is.
    """
    if verdict.status != "preregistered":
        raise NotPreregistered(f"{verdict.method_id}: status {verdict.status}")
    first = verdict.first_live_sample
    if not isinstance(first, datetime):  # pragma: no cover - the verdict validator forbids it
        raise NotPreregistered(f"{verdict.method_id}: no live sample")
    bound = public_bound(
        anchors if anchors is not None else load_anchors(),
        verdict.document_hash,
        registry_sha256,
        public=public,
    )
    if first < bound:
        who = "a stranger" if public else "a third party"
        raise NotPreregistered(
            f"{verdict.method_id}: first live sample {first.isoformat()} predates "
            f"{bound.isoformat()}, the earliest time {who} can check the registration"
        )
    return verdict
