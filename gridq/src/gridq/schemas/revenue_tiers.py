"""Three-tier revenue classification (WP-UW-05, spec A6-03): the tier ledger a record carries.

Every pound of revenue a record states is tagged with one of three tiers and with the evidence id
it rests on:

- **firm/contracted**: an executed contract with the paying counterparty is held, VALID on the
  basis date and verified (a capacity agreement, a DNO flexibility contract, a service level
  agreement, a connection agreement), and the stream is in the priced floor;
- **evidence-supported**: IC-4 evidence admits the stream (registrations, consents, a published or
  counterparty rate with metered consumption behind it), but no contract commits the payer;
- **conditional**: anything else. A conditional pound always names what is missing, as a
  ``missing:<STREAM>/<gap>`` id, and is never upgraded by the label.

**The tier is a label, never a number (D-NEW-UW05-1).** Classification moves no pound and no
firmness: the priced floor, the cashflows and every identity hash are exactly what they were.
That keeps the D57 academic basis intact ("conditional is a label on an enabled stream") and
means a tier can never be the reason a figure changed.

**Where it is decided.** The tier of a stream at a site is an evidence question, and the evidence
objects are in hand only in the ``underwriting_basis_v1`` plug-in (`gridq.underwriting.tiers`,
release ``revenue_tier_classifier``). CORE never assesses evidence, so a record priced on any other
basis carries a ``not_assessed`` ledger in which every stream is conditional with the id
``missing:<STREAM>/evidence_not_assessed``. That is not a downgrade, it is what the record knows.

**Two levels.** `StreamTierBasis` is the best tier the evidence supports for one stream at the
site, for every stream in the catalogue, independent of any pound figure. `RevenueTierLine` is a
pound figure on the record's `OptimisationResult` with its tier, derived from the stream's basis
and the figure's firmness by `assign_tier`: a figure held out of the priced floor is capped at
conditional (``missing:<STREAM>/priced_floor.<firmness>``), whatever the evidence says, because the
evidence cannot make a held-out pound part of what the case counts. The renderers use the same
function for figures that are not result lines (the sizing grid's best candidate), so one rule
tags every pound.

**Evidence ids.** A held id is the IC-4 content hash, ``sha256:<64 hex>``, the same string
`EvidenceLink.evidence.evidence_hash` carries. Inline tags shorten it to 12 hex digits; the
ledger section of each artefact prints it in full.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Literal

from pydantic import Field, model_validator

from gridq.schemas.enums import Firmness, MarketStream
from gridq.schemas.market import PRICED_FLOOR_FIRMNESS
from gridq.schemas.provenance import GridQModel

if TYPE_CHECKING:
    from gridq.schemas.optimisation import OptimisationResult

__all__ = [
    "CLASSIFIER_ID",
    "HELD_EVIDENCE_ID",
    "MISSING_EVIDENCE_ID",
    "NOT_ASSESSED_GAP",
    "TIER_LABELS",
    "TIER_ORDER",
    "Placement",
    "RevenueTier",
    "RevenueTierLedger",
    "RevenueTierLine",
    "StreamTierBasis",
    "TierAssignment",
    "assign_tier",
    "composition_tag",
    "missing_evidence_id",
    "short_evidence_id",
]

#: The release this ledger is the output of (roadmap WP-UW-05).
CLASSIFIER_ID: Final = "revenue_tier_classifier"

#: An evidence object held and relied on: its IC-4 content hash, in full.
HELD_EVIDENCE_ID: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
#: An evidence object NOT held: what would be needed, for which stream.
MISSING_EVIDENCE_ID: Final = re.compile(r"^missing:(?P<stream>[A-Z][A-Z0-9_]*)/[a-z0-9_.]+$")

#: The gap a ``not_assessed`` ledger names for every stream.
NOT_ASSESSED_GAP: Final = "evidence_not_assessed"


_STREAM_VALUES: Final = frozenset(m.value for m in MarketStream)


class RevenueTier(StrEnum):
    """How well one pound of revenue is evidenced (spec A6-03). Strongest first."""

    FIRM_CONTRACTED = "firm_contracted"
    EVIDENCE_SUPPORTED = "evidence_supported"
    CONDITIONAL = "conditional"


#: Strongest first. Composition tags list tiers in this order.
TIER_ORDER: Final = (
    RevenueTier.FIRM_CONTRACTED,
    RevenueTier.EVIDENCE_SUPPORTED,
    RevenueTier.CONDITIONAL,
)
#: The words every artefact prints for a tier.
TIER_LABELS: Final[dict[RevenueTier, str]] = {
    RevenueTier.FIRM_CONTRACTED: "firm/contracted",
    RevenueTier.EVIDENCE_SUPPORTED: "evidence-supported",
    RevenueTier.CONDITIONAL: "conditional",
}

Placement = Literal["value_streams", "gated_upside"]


def missing_evidence_id(stream: MarketStream, gap: str) -> str:
    """``missing:<STREAM>/<gap slug>``. ``gap`` may be prose; it is slugged deterministically.

    ``"contract: dno_flexibility_contract"`` becomes ``contract.dno_flexibility_contract``: the
    text before the first colon is the kind of gap, the rest what is missing.
    """
    head, sep, tail = gap.partition(":")
    parts = [head, tail] if sep else [head]
    slug = ".".join(
        p for p in (re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") for s in parts) if p
    )
    if not slug:
        raise ValueError(f"an empty gap cannot name missing evidence for {stream.value}")
    return f"missing:{stream.value}/{slug}"


def short_evidence_id(evidence_id: str) -> str:
    """The inline form: a held hash shortened to 12 hex digits; a missing id unchanged."""
    if HELD_EVIDENCE_ID.match(evidence_id):
        return evidence_id[: len("sha256:") + 12]
    return evidence_id


def _check_ids(stream: MarketStream, tier: RevenueTier, ids: Sequence[str]) -> None:
    if not ids:
        raise ValueError(f"{stream.value}: a tier needs at least one evidence id")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{stream.value}: an evidence id is repeated")
    held = [i for i in ids if HELD_EVIDENCE_ID.match(i)]
    missing = []
    for i in ids:
        m = MISSING_EVIDENCE_ID.match(i)
        if m is None:
            if not HELD_EVIDENCE_ID.match(i):
                raise ValueError(f"{stream.value}: {i!r} is not an evidence id")
            continue
        if m.group("stream") != stream.value:
            raise ValueError(f"{stream.value}: {i!r} names another stream's missing evidence")
        missing.append(i)
    if tier is RevenueTier.CONDITIONAL:
        if not missing:
            raise ValueError(
                f"{stream.value}: a conditional pound must name what is missing (a 'missing:' id)"
            )
    elif missing or not held:
        raise ValueError(
            f"{stream.value}: a {TIER_LABELS[tier]} pound rests only on held evidence "
            "(sha256 ids) and names no missing evidence"
        )


@dataclass(frozen=True)
class TierAssignment:
    """The tier one pound figure carries, with the ids it rests on."""

    tier: RevenueTier
    evidence_ids: tuple[str, ...]
    synthetic_evidence: bool = False

    def tag(self) -> str:
        """``[tier: <label>; evidence: <ids>]``: what every artefact prints after the figure."""
        ids = ", ".join(short_evidence_id(i) for i in self.evidence_ids)
        synthetic = "; SYNTHETIC FIXTURE EVIDENCE" if self.synthetic_evidence else ""
        return f"[tier: {TIER_LABELS[self.tier]}; evidence: {ids}{synthetic}]"


def _gbp(value: float) -> str:
    return f"-£{-value:,.2f}" if value < 0 else f"£{value:,.2f}"


def composition_tag(parts: Iterable[tuple[TierAssignment, float]]) -> str:
    """The tag for a TOTAL: which tiers its pounds are in, how many, and on which ids.

    One tier gives the plain ``[tier: ...]`` tag. Mixed tiers give
    ``[tiers: firm/contracted £a (ids); conditional £b (ids)]``, strongest first. A total with no
    stream in it holds no pound to tag and says so.
    """
    groups: dict[RevenueTier, tuple[float, list[str], bool]] = {}
    for assignment, amount in parts:
        total, ids, synthetic = groups.get(assignment.tier, (0.0, [], False))
        for i in assignment.evidence_ids:
            if i not in ids:
                ids.append(i)
        groups[assignment.tier] = (
            total + amount,
            ids,
            synthetic or assignment.synthetic_evidence,
        )
    if not groups:
        return "[tier: none; evidence: none, the total holds no stream]"
    if len(groups) == 1:
        ((tier, (_, ids, synthetic)),) = groups.items()
        return TierAssignment(tier, tuple(ids), synthetic).tag()
    chunks = []
    for tier in TIER_ORDER:
        if tier not in groups:
            continue
        total, ids, synthetic = groups[tier]
        shown = ", ".join(short_evidence_id(i) for i in ids)
        mark = ", SYNTHETIC FIXTURE EVIDENCE" if synthetic else ""
        chunks.append(f"{TIER_LABELS[tier]} {_gbp(round(total, 2))} ({shown}{mark})")
    return f"[tiers: {'; '.join(chunks)}]"


class StreamTierBasis(GridQModel):
    """The best tier the evidence supports for one stream at the site, before any figure."""

    stream: MarketStream
    tier: RevenueTier
    #: Held ids (``sha256:``) the tier rests on and, for a conditional basis, the ``missing:`` ids
    #: that would lift it. Held ids may sit beside missing ones on a conditional basis: evidence
    #: held but not enough.
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    #: Whether any held id is a synthetic schema-test fixture (never evidence; D89).
    synthetic_evidence: bool = False
    #: One sentence per rule that set the tier.
    reasons: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_fit_the_tier(self) -> StreamTierBasis:
        _check_ids(self.stream, self.tier, self.evidence_ids)
        return self


def assign_tier(basis: StreamTierBasis, firmness: Firmness | str) -> TierAssignment:
    """The tier of one pound figure: the stream's basis, capped at conditional out of the floor.

    The cap only lowers. A figure whose firmness is outside the priced floor keeps every id the
    basis named and adds ``missing:<STREAM>/priced_floor.<firmness>``: the evidence may be held,
    but the pound is not one the case counts.
    """
    f = Firmness(firmness)
    if f in PRICED_FLOOR_FIRMNESS:
        return TierAssignment(basis.tier, basis.evidence_ids, basis.synthetic_evidence)
    held_out = missing_evidence_id(basis.stream, f"priced_floor:{f.value}")
    ids = basis.evidence_ids if held_out in basis.evidence_ids else (*basis.evidence_ids, held_out)
    return TierAssignment(RevenueTier.CONDITIONAL, ids, basis.synthetic_evidence)


class RevenueTierLine(GridQModel):
    """One pound figure on the record's `OptimisationResult`, with its tier and evidence ids."""

    stream: MarketStream
    placement: Placement
    annual_revenue_gbp: float = Field(ge=0)
    firmness: Firmness
    tier: RevenueTier
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    synthetic_evidence: bool = False

    @model_validator(mode="after")
    def _ids_fit_the_tier(self) -> RevenueTierLine:
        _check_ids(self.stream, self.tier, self.evidence_ids)
        if self.firmness not in PRICED_FLOOR_FIRMNESS and self.tier is not RevenueTier.CONDITIONAL:
            raise ValueError(
                f"{self.stream.value}: a pound held out of the priced floor "
                f"({self.firmness.value}) is conditional, whatever the evidence"
            )
        return self

    @property
    def assignment(self) -> TierAssignment:
        return TierAssignment(self.tier, self.evidence_ids, self.synthetic_evidence)

    def tag(self) -> str:
        return self.assignment.tag()


class RevenueTierLedger(GridQModel):
    """Every pound on a record's result, tiered, and the per-stream basis the tiers came from.

    ``lines`` is derived, not authored: it must equal `derive_lines` over ``streams`` and the
    record's result, which `QuoteRecord` checks. A ledger cannot therefore state a tier its own
    stream bases do not support, nor tag a figure the record does not hold.
    """

    classifier: Literal["revenue_tier_classifier"] = CLASSIFIER_ID
    #: The plug-in release that classified (``gridq.underwriting.tiers.TIER_POLICY_VERSION``), or
    #: ``"core-not-assessed"`` for the CORE fallback.
    classifier_version: str = Field(min_length=1)
    #: ``sha256:`` of the tier policy document (the rule table hash is inside it).
    policy_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    assessment: Literal["evidence_assessed", "not_assessed"]
    #: The basis whose evidence was assessed (``underwriting_basis_v1``); ``None`` if not assessed.
    basis_id: str | None = None
    #: The date validity was assessed on; ``None`` when not assessed.
    as_of: date | None = None
    #: Whether the basis admitted synthetic schema-test fixtures (labelled; never evidence).
    admits_synthetic: bool = False
    #: Why the evidence was not assessed (``not_assessed`` only).
    not_assessed_reason: str | None = None
    #: One basis per stream in the catalogue, in `MarketStream` order.
    streams: tuple[StreamTierBasis, ...]
    #: One line per `value_streams` entry, then one per `gated_upside` entry, in record order.
    lines: tuple[RevenueTierLine, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> RevenueTierLedger:
        if [b.stream for b in self.streams] != list(MarketStream):
            raise ValueError("streams must hold one basis per MarketStream, in catalogue order")
        if self.assessment == "evidence_assessed":
            if self.basis_id is None or self.as_of is None:
                raise ValueError("an evidence-assessed ledger names its basis and as_of date")
            if self.not_assessed_reason is not None:
                raise ValueError("an evidence-assessed ledger has no not-assessed reason")
        else:
            if self.as_of is not None or self.admits_synthetic or self.basis_id is not None:
                raise ValueError("a not-assessed ledger assessed nothing, on no basis or date")
            if not self.not_assessed_reason:
                raise ValueError("a not-assessed ledger states why")
            for b in self.streams:
                if b.tier is not RevenueTier.CONDITIONAL or b.evidence_ids != (
                    missing_evidence_id(b.stream, NOT_ASSESSED_GAP),
                ):
                    raise ValueError(
                        f"{b.stream.value}: on a not-assessed ledger every stream is conditional "
                        f"on '{NOT_ASSESSED_GAP}' alone"
                    )
        for line in self.lines:
            expected = assign_tier(self.basis_for(line.stream), line.firmness)
            if line.assignment != expected:
                raise ValueError(
                    f"{line.stream.value}: the line's tier is not the one its stream basis and "
                    "firmness assign"
                )
        return self

    # ------------------------------------------------------------------ reading

    def basis_for(self, stream: MarketStream | str) -> StreamTierBasis:
        target = MarketStream(stream)
        for b in self.streams:
            if b.stream is target:
                return b
        raise KeyError(target.value)  # unreachable: the validator holds one per stream

    def assign(self, stream: MarketStream | str, firmness: Firmness | str) -> TierAssignment:
        """The tier of any pound figure of ``stream`` at ``firmness`` on this record.

        A stream this build's catalogue does not name (a persisted grid read by an older build)
        has no basis, so its pounds are conditional on ``stream_not_in_catalogue``.
        """
        if str(stream) not in _STREAM_VALUES:
            slug = re.sub(r"[^A-Z0-9_]+", "_", str(stream).upper()).strip("_") or "UNKNOWN"
            return TierAssignment(
                RevenueTier.CONDITIONAL, (f"missing:{slug}/stream_not_in_catalogue",)
            )
        return assign_tier(self.basis_for(stream), firmness)

    def tag(self, stream: MarketStream | str, firmness: Firmness | str) -> str:
        return self.assign(stream, firmness).tag()

    def coverage_problems(self, result: OptimisationResult | None) -> list[str]:
        """What stops ``lines`` from being exactly ``result``'s figures. Empty when they are."""
        expected = derive_lines(self.streams, result)
        if self.lines == expected:
            return []
        have = [(ln.stream.value, ln.placement, ln.annual_revenue_gbp) for ln in self.lines]
        want = [(ln.stream.value, ln.placement, ln.annual_revenue_gbp) for ln in expected]
        return [f"the ledger tags {have} but the result holds {want}"]

    # ------------------------------------------------------------------ building

    @classmethod
    def from_streams(
        cls,
        streams: Sequence[StreamTierBasis],
        result: OptimisationResult | None,
        **header: object,
    ) -> RevenueTierLedger:
        """The ledger for ``result``: ``streams`` plus the lines they derive."""
        return cls.model_validate(
            {**header, "streams": tuple(streams), "lines": derive_lines(streams, result)}
        )

    @classmethod
    def not_assessed(cls, result: OptimisationResult | None, reason: str) -> RevenueTierLedger:
        """CORE's ledger: no evidence was assessed, so every pound is conditional."""
        bases = tuple(
            StreamTierBasis(
                stream=s,
                tier=RevenueTier.CONDITIONAL,
                evidence_ids=(missing_evidence_id(s, NOT_ASSESSED_GAP),),
                reasons=(reason,),
            )
            for s in MarketStream
        )
        return cls.from_streams(
            bases,
            result,
            classifier_version="core-not-assessed",
            policy_hash=NOT_ASSESSED_POLICY_HASH,
            assessment="not_assessed",
            not_assessed_reason=reason,
        )


def derive_lines(
    streams: Sequence[StreamTierBasis], result: OptimisationResult | None
) -> tuple[RevenueTierLine, ...]:
    """One line per figure on ``result``, tiered by `assign_tier`. Moves no figure."""
    if result is None:
        return ()
    by_stream = {b.stream: b for b in streams}
    lines: list[RevenueTierLine] = []
    placed: tuple[tuple[Placement, Sequence[object]], ...] = (
        ("value_streams", result.value_streams),
        ("gated_upside", result.gated_upside),
    )
    for placement, rows in placed:
        for v in rows:
            stream = v.stream  # type: ignore[attr-defined]
            firmness = v.firmness  # type: ignore[attr-defined]
            a = assign_tier(by_stream[stream], firmness)
            lines.append(
                RevenueTierLine(
                    stream=stream,
                    placement=placement,
                    annual_revenue_gbp=v.annual_revenue_gbp,  # type: ignore[attr-defined]
                    firmness=firmness,
                    tier=a.tier,
                    evidence_ids=a.evidence_ids,
                    synthetic_evidence=a.synthetic_evidence,
                )
            )
    return tuple(lines)


def _not_assessed_policy_hash() -> str:
    import hashlib
    import json

    document = {
        "classifier": CLASSIFIER_ID,
        "policy": "core-not-assessed",
        "rule": "no evidence object is assessed outside the underwriting plug-in, so every "
        f"stream is conditional on missing:<STREAM>/{NOT_ASSESSED_GAP}",
    }
    body = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(body).hexdigest()


#: The policy hash of the CORE fallback, so a ``not_assessed`` ledger names a policy as well.
NOT_ASSESSED_POLICY_HASH: Final = _not_assessed_policy_hash()
