"""``revenue_tier_classifier`` (WP-UW-05, spec A6-03): every pound tiered by the evidence held.

The classifier answers, for every stream in the catalogue at one site, the best tier the IC-4
evidence the run holds supports, and stamps every figure on the engine result with it
(`gridq.schemas.revenue_tiers`). It reads exactly what the gate reads: the rule table, the basis
(``as_of`` and the admission mode), the evidence objects the site names by content hash, and the
gate's own verdict. It moves no pound and no firmness (D-NEW-UW05-1).

**The policy (versioned and hashed as `TIER_POLICY_HASH`; the rule table hash is inside it).**

1. **Market streams** (a rule-table row with requirements) take the gate verdict:

   - *admitted*, and the row requires a contract with the paying counterparty (purpose
     ``contract``, ``service_agreement`` or ``connection``: the capacity agreement, the DNO
     flexibility contract, the load-service SLA, the connection agreement) and that object is
     among those relied on: **firm/contracted** (D-NEW-UW05-4);
   - *admitted* otherwise (registrations, consents and a route to market, but nothing that
     commits the payer): **evidence-supported**;
   - *conditional* or *unknown*: **conditional**, with one ``missing:`` id per gap the verdict
     names (``contract: dno_flexibility_contract`` becomes
     ``missing:LOCAL_FLEX_PICLO/contract.dno_flexibility_contract``).

   So DNO flexibility is conditional until a VALID, verified ``dno_flexibility_contract`` (and the
   customer's consent) is held: the spec's own words, "tier = conditional until contracted" (§12.1).

2. **Bill-side streams** (rows with no requirements: arbitrage, DUoS, MIC/ASC headroom, bill
   savings) are not gated, so the gate's "not gated" is no evidence at all. Their pounds are
   avoided cost, so they are **evidence-supported** only when the site names both (a) a VALID,
   verified rate for the stream (``counterparty_rate`` from the supplier, or a
   ``regulatory_publication`` such as the DNO's charging statement), linked from
   ``SiteModel.evidence_refs`` or ``TariffStack.evidence``, and (b) a VALID, verified
   ``metered_data_record``: the rate and the consumption it is applied to. Anything less is
   **conditional** with the missing one named (D-NEW-UW05-5). No bill-side pound is
   firm/contracted: a tariff is not a contract to pay the battery.

3. **The figure's firmness caps the tier** (`gridq.schemas.revenue_tiers.assign_tier`): a pound
   held out of the priced floor is conditional whatever the evidence, with
   ``missing:<STREAM>/priced_floor.<firmness>`` (D-NEW-UW05-6). Classification never upgrades.

A synthetic schema-test fixture admitted on a ``synthetic_fixtures_test_only`` basis classifies
like evidence, so the tests can exercise every tier, and every tag it reaches says
"SYNTHETIC FIXTURE EVIDENCE".
"""

from __future__ import annotations

from typing import Any, Final

from gridq.contracts.evidence import (
    EvidenceObject,
    EvidenceStatus,
    EvidenceType,
    StreamScope,
    assess,
    scope_covers,
)
from gridq.provenance.hashing import hash_json
from gridq.schemas import (
    MarketStream,
    OptimisationResult,
    RevenueTier,
    RevenueTierLedger,
    SiteModel,
    StreamTierBasis,
    missing_evidence_id,
)
from gridq.underwriting.basis import BASIS_ID
from gridq.underwriting.gate import UnderwritingGate
from gridq.underwriting.rules import RULE_TABLE_HASH, RULE_TABLE_VERSION, STREAM_RULES, Purpose

__all__ = [
    "BILL_CONSUMPTION_TYPE",
    "BILL_RATE_TYPES",
    "CONTRACT_PURPOSES",
    "TIER_POLICY_HASH",
    "TIER_POLICY_VERSION",
    "classify_revenue",
    "classify_stream",
    "tier_policy_document",
]

#: The classifier release. A change to any rule below is a new version and a new hash.
TIER_POLICY_VERSION: Final = "1.0.0"

#: Requirement purposes that are a contract with the paying counterparty.
CONTRACT_PURPOSES: Final = frozenset(
    {Purpose.CONTRACT, Purpose.SERVICE_AGREEMENT, Purpose.CONNECTION}
)
#: Either evidences the rate a bill-side pound is priced at.
BILL_RATE_TYPES: Final = (EvidenceType.COUNTERPARTY_RATE, EvidenceType.REGULATORY_PUBLICATION)
#: Evidences the consumption the rate is applied to.
BILL_CONSUMPTION_TYPE: Final = EvidenceType.METERED_DATA_RECORD

_RATE_GAP: Final = "tariff_rate: counterparty_rate or regulatory_publication"
_CONSUMPTION_GAP: Final = f"consumption: {BILL_CONSUMPTION_TYPE.value}"


def tier_policy_document() -> dict[str, Any]:
    """The whole policy as plain JSON. Its hash names the policy on every ledger."""
    return {
        "classifier": "revenue_tier_classifier",
        "version": TIER_POLICY_VERSION,
        "basis_id": BASIS_ID,
        "rule_table": {"version": RULE_TABLE_VERSION, "hash": RULE_TABLE_HASH},
        "tiers": ["firm_contracted", "evidence_supported", "conditional"],
        "market_streams": {
            "firm_contracted": "gate admitted, and a required object of purpose "
            + ", ".join(sorted(p.value for p in CONTRACT_PURPOSES))
            + " is relied on",
            "evidence_supported": "gate admitted on no contract-purpose object",
            "conditional": "gate conditional or unknown; one missing id per gap",
        },
        "bill_side_streams": {
            "evidence_supported": {
                "rate": sorted(t.value for t in BILL_RATE_TYPES),
                "consumption": BILL_CONSUMPTION_TYPE.value,
                "rule": "both VALID on as_of and verified, linked from evidence_refs or "
                "tariff_stack.evidence",
            },
            "conditional": "otherwise; one missing id per absent object",
            "firm_contracted": "never",
        },
        "firmness_cap": "a figure outside the priced floor is conditional, "
        "missing:<STREAM>/priced_floor.<firmness>",
        "never_upgrades": True,
    }


#: ``sha256:<hex>`` of `tier_policy_document`.
TIER_POLICY_HASH: Final[str] = hash_json(tier_policy_document())


def _ids(objects: tuple[EvidenceObject, ...]) -> tuple[str, ...]:
    return tuple(sorted({o.content_hash() for o in objects}))


def _synthetic(objects: tuple[EvidenceObject, ...]) -> bool:
    return any(o.record_class == "synthetic_fixture" for o in objects)


def _valid_verified(
    gate: UnderwritingGate,
    objects: tuple[EvidenceObject, ...],
    evidence_type: EvidenceType,
    scope: StreamScope,
) -> tuple[EvidenceObject, ...]:
    """The objects of ``evidence_type`` covering ``scope`` that are VALID and verified, if the
    best of them is (the gate's own test, `UnderwritingGate._requirement`)."""
    as_of = gate.basis.as_of
    check = assess(
        objects,
        evidence_type=evidence_type,
        scope=scope,
        as_of=as_of,
        include_synthetic=gate.basis.admits_synthetic,
    )
    if check.status is not EvidenceStatus.VALID or not check.best_is_verified:
        return ()
    return tuple(
        o
        for o in objects
        if o.evidence_type is evidence_type
        and scope_covers(o.scope, scope)
        and o.status_at(as_of) is EvidenceStatus.VALID
        and o.is_verified
    )


def _bill_side(stream: MarketStream, site: SiteModel, gate: UnderwritingGate) -> StreamTierBasis:
    links = (*(site.evidence_refs or ()), *(site.tariff_stack.evidence or ()))
    objects, _ = gate.resolve_links(links)
    scope = StreamScope(kind="stream", stream=stream.value, site_id=site.site_id)
    rate: tuple[EvidenceObject, ...] = ()
    for t in BILL_RATE_TYPES:
        rate = _valid_verified(gate, objects, t, scope)
        if rate:
            break
    consumption = _valid_verified(gate, objects, BILL_CONSUMPTION_TYPE, scope)
    held = (*rate, *consumption)
    as_of = gate.basis.as_of
    if rate and consumption:
        return StreamTierBasis(
            stream=stream,
            tier=RevenueTier.EVIDENCE_SUPPORTED,
            evidence_ids=_ids(held),
            synthetic_evidence=_synthetic(held),
            reasons=(
                f"{stream.value} is avoided cost: its rate ({rate[0].evidence_type.value}) and "
                f"the metered consumption it is applied to are held, VALID on {as_of} and "
                "verified. No contract commits a payer, so it is not firm/contracted.",
            ),
        )
    missing = []
    reasons = []
    if not rate:
        missing.append(missing_evidence_id(stream, _RATE_GAP))
        reasons.append(
            f"no VALID, verified counterparty_rate or regulatory_publication for {stream.value} "
            f"is named by the site on {as_of}"
        )
    if not consumption:
        missing.append(missing_evidence_id(stream, _CONSUMPTION_GAP))
        reasons.append(
            f"no VALID, verified metered_data_record for {stream.value} is named by the site on "
            f"{as_of}"
        )
    return StreamTierBasis(
        stream=stream,
        tier=RevenueTier.CONDITIONAL,
        evidence_ids=(*_ids(held), *missing),
        synthetic_evidence=_synthetic(held),
        reasons=(
            f"{stream.value} is bill-side and not evidence-gated, which is not evidence: "
            + "; ".join(reasons)
            + ".",
        ),
    )


def classify_stream(
    stream: MarketStream, site: SiteModel, gate: UnderwritingGate
) -> StreamTierBasis:
    """The best tier the evidence supports for ``stream`` at ``site``, on ``gate``'s basis."""
    verdict = gate.verdict(stream, site)
    if verdict.outcome == "not_gated":
        return _bill_side(stream, site, gate)
    if verdict.outcome == "admitted" and verdict.relied_on:
        rule = STREAM_RULES[stream]
        contract_types = {
            r.evidence_type
            for r in rule.requirements
            if r.purpose in CONTRACT_PURPOSES and r.evidence_type is not None
        }
        relied_types = {o.evidence_type for o in verdict.relied_on}
        contracted = bool(contract_types) and contract_types <= relied_types
        tier = RevenueTier.FIRM_CONTRACTED if contracted else RevenueTier.EVIDENCE_SUPPORTED
        why = (
            "an executed "
            + " and ".join(sorted(t.value for t in contract_types))
            + " with the paying counterparty is held, VALID and verified"
            if contracted
            else "its required evidence is held, VALID and verified, but no contract commits "
            "the paying counterparty"
        )
        return StreamTierBasis(
            stream=stream,
            tier=tier,
            evidence_ids=_ids(verdict.relied_on),
            synthetic_evidence=verdict.synthetic,
            reasons=(f"{stream.value} is admitted by underwriting_basis_v1: {why}.",),
        )
    gaps = verdict.missing or ("verdict: not admitted",)
    ids = tuple(dict.fromkeys(missing_evidence_id(stream, g) for g in gaps))
    return StreamTierBasis(
        stream=stream,
        tier=RevenueTier.CONDITIONAL,
        evidence_ids=ids,
        reasons=(
            f"{stream.value} is not admitted by underwriting_basis_v1 ({verdict.outcome}): "
            + ("; ".join(verdict.unlock) or "see the gate findings")
            + ".",
        ),
    )


def classify_revenue(
    result: OptimisationResult, site: SiteModel, gate: UnderwritingGate
) -> RevenueTierLedger:
    """The tier ledger for ``result``: one basis per catalogue stream, one line per figure."""
    return RevenueTierLedger.from_streams(
        [classify_stream(stream, site, gate) for stream in MarketStream],
        result,
        classifier_version=TIER_POLICY_VERSION,
        policy_hash=TIER_POLICY_HASH,
        assessment="evidence_assessed",
        basis_id=BASIS_ID,
        as_of=gate.basis.as_of,
        admits_synthetic=gate.basis.admits_synthetic,
    )
