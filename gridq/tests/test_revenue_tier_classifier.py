"""``revenue_tier_classifier`` (WP-UW-05, spec A6-03): every pound tiered, with its evidence id.

The two acceptance criteria and the rules behind them:

1. **No revenue figure in any artefact lacks a tier and evidence id.** The record half is pinned
   here: every figure on a record's result has exactly one ledger line, with a tier and at least
   one id, on every basis (the evidence-assessed plug-in and the CORE ``not_assessed`` fallback),
   and a ledger that does not cover its result is refused or set aside, never half-applied. The
   artefact half (every renderer, enumerated from the code) is
   ``tests/test_revenue_tiers_every_renderer.py``.
2. **DNO flexibility is conditional until a contract evidence object exists.** Pinned on the
   classifier, on the underwriting engine and on ``generate_quote``: without a VALID, verified
   ``dno_flexibility_contract`` the LOCAL_FLEX_PICLO pound is conditional and names
   ``missing:LOCAL_FLEX_PICLO/contract.dno_flexibility_contract``; with one (and the consent the
   row also requires) it is firm/contracted on the two content hashes.

And the rules: the tier is a label (no pound, firmness or identity moves); classification never
upgrades (a pound out of the priced floor is conditional whatever the evidence); a bill-side pound
is evidence-supported only on a rate and the metered consumption it is applied to.

**Every evidence object in this file is a SYNTHETIC SCHEMA-TEST FIXTURE** (``record_class
"synthetic_fixture"``, built by `tests.test_underwriting_basis_v1.fx`). None is evidence; the
basis admits them only in its ``synthetic_fixtures_test_only`` mode, and every tag they reach says
"SYNTHETIC FIXTURE EVIDENCE".
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date

import pytest
from pydantic import ValidationError
from tests.test_underwriting_basis_v1 import (  # noqa: F401  (the autouse registry fixture)
    ARB,
    BM,
    CM,
    FLEX,
    _engine,
    _registries_as_core_ships_them,
    _site_mw,
    basis,
    bm_evidence,
    fx,
    with_refs,
)

from gridq.assumptions import AssumptionLibrary, load_assumptions
from gridq.contracts.evidence import EvidenceObject, EvidenceType
from gridq.engine.baseline import BaselineEngine
from gridq.provenance.hashing import hash_json
from gridq.quotes.assembly import assemble_quote_record
from gridq.quotes.pipeline import generate_quote
from gridq.schemas import (
    TIER_ORDER,
    Firmness,
    MarketStream,
    OptimisationResult,
    QuoteRecord,
    RevenueTier,
    RevenueTierLedger,
    SiteModel,
    StreamTierBasis,
    TierAssignment,
    ValueStreamResult,
    assign_tier,
    composition_tag,
    missing_evidence_id,
    short_evidence_id,
)
from gridq.schemas.market import PRICED_FLOOR_FIRMNESS
from gridq.schemas.revenue_tiers import NOT_ASSESSED_POLICY_HASH, derive_lines
from gridq.underwriting.gate import UnderwritingGate
from gridq.underwriting.rules import RULE_TABLE_HASH, STREAM_RULES
from gridq.underwriting.tiers import (
    CONTRACT_PURPOSES,
    TIER_POLICY_HASH,
    classify_revenue,
    classify_stream,
    tier_policy_document,
)

FLEX_CONTRACT_MISSING = "missing:LOCAL_FLEX_PICLO/contract.dno_flexibility_contract"
FLEX_CONSENT_MISSING = "missing:LOCAL_FLEX_PICLO/customer_consent.customer_consent"
H1 = "sha256:" + "a" * 64
H2 = "sha256:" + "b" * 64


@pytest.fixture(scope="module")
def lib() -> AssumptionLibrary:
    return load_assumptions("gb_v0_1")


def _rank(tier: RevenueTier) -> int:
    return TIER_ORDER.index(tier)


def _flex_evidence(**kw: object) -> list[EvidenceObject]:
    return [
        fx(EvidenceType.DNO_FLEXIBILITY_CONTRACT, FLEX, **kw),  # type: ignore[arg-type]
        fx(EvidenceType.CUSTOMER_CONSENT, FLEX),
    ]


def _classify(
    site: SiteModel, objs: list[EvidenceObject], stream: MarketStream, **gate_kw: object
) -> StreamTierBasis:
    gate = UnderwritingGate(basis(**gate_kw), evidence=objs)  # type: ignore[arg-type]
    return classify_stream(stream, with_refs(site, objs), gate)


def _baseline_result(site: SiteModel, lib: AssumptionLibrary) -> OptimisationResult:
    eng = BaselineEngine()
    return eng.solve(eng.build_optimisation_request(site, lib))


def _with_floor_figure(result: OptimisationResult) -> OptimisationResult:
    """``result`` with one FIRM arbitrage figure in the floor (the baseline prices none)."""
    firm = ValueStreamResult(
        stream=ARB, annual_revenue_gbp=1_000.0, firmness=Firmness.FIRM, gate_status="open"
    )
    rest = [v for v in result.value_streams if v.stream is not ARB]
    return result.model_copy(update={"value_streams": [firm, *rest]})


# ====================================================================== the schema


def test_a_missing_id_names_the_stream_and_a_deterministic_slug() -> None:
    assert missing_evidence_id(FLEX, "contract: dno_flexibility_contract") == FLEX_CONTRACT_MISSING
    assert missing_evidence_id(ARB, "priced_floor:conditional") == (
        "missing:TARIFF_ARBITRAGE/priced_floor.conditional"
    )
    assert missing_evidence_id(BM, "Size: below the market minimum!") == (
        "missing:BALANCING_MECHANISM/size.below_the_market_minimum"
    )
    with pytest.raises(ValueError, match="empty gap"):
        missing_evidence_id(BM, " : ")


@pytest.mark.parametrize(
    ("tier", "ids", "match"),
    [
        (RevenueTier.CONDITIONAL, (H1,), "must name what is missing"),
        (RevenueTier.FIRM_CONTRACTED, (H1, FLEX_CONTRACT_MISSING), "rests only on held evidence"),
        (RevenueTier.EVIDENCE_SUPPORTED, (FLEX_CONTRACT_MISSING,), "rests only on held evidence"),
        (RevenueTier.CONDITIONAL, ("missing:BALANCING_MECHANISM/x",), "another stream"),
        (RevenueTier.FIRM_CONTRACTED, (H1, H1), "repeated"),
        (RevenueTier.FIRM_CONTRACTED, ("contract.pdf",), "not an evidence id"),
        (RevenueTier.FIRM_CONTRACTED, ("sha256:abc",), "not an evidence id"),
        (RevenueTier.FIRM_CONTRACTED, (), "at least"),
    ],
    ids=[
        "conditional_without_missing",
        "firm_naming_a_gap",
        "supported_on_nothing_held",
        "other_streams_gap",
        "repeated",
        "free_text",
        "short_hash",
        "empty",
    ],
)
def test_a_stream_basis_refuses_ids_that_do_not_fit_its_tier(
    tier: RevenueTier, ids: tuple[str, ...], match: str
) -> None:
    with pytest.raises(ValidationError, match=match):
        StreamTierBasis(stream=FLEX, tier=tier, evidence_ids=ids, reasons=("test",))


def test_a_conditional_basis_may_hold_evidence_beside_what_is_missing() -> None:
    b = StreamTierBasis(
        stream=FLEX,
        tier=RevenueTier.CONDITIONAL,
        evidence_ids=(H1, FLEX_CONTRACT_MISSING),
        reasons=("consent held, contract missing",),
    )
    assert b.evidence_ids == (H1, FLEX_CONTRACT_MISSING)


@pytest.mark.parametrize("basis_tier", list(RevenueTier))
@pytest.mark.parametrize("firmness", list(Firmness))
def test_classification_never_upgrades_and_caps_out_of_floor_pounds(
    basis_tier: RevenueTier, firmness: Firmness
) -> None:
    """A figure's tier is never stronger than its stream's basis; out of the floor it is conditional
    and keeps every id the basis named, plus the held-out gap."""
    ids = (H1,) if basis_tier is not RevenueTier.CONDITIONAL else (H1, FLEX_CONTRACT_MISSING)
    b = StreamTierBasis(stream=FLEX, tier=basis_tier, evidence_ids=ids, reasons=("test",))
    a = assign_tier(b, firmness)
    assert _rank(a.tier) >= _rank(basis_tier)
    if firmness in PRICED_FLOOR_FIRMNESS:
        assert a == TierAssignment(basis_tier, ids)
    else:
        assert a.tier is RevenueTier.CONDITIONAL
        assert a.evidence_ids == (*ids, f"missing:LOCAL_FLEX_PICLO/priced_floor.{firmness.value}")


def test_tags_print_the_label_and_short_ids_and_say_synthetic() -> None:
    a = TierAssignment(RevenueTier.FIRM_CONTRACTED, (H1, H2), synthetic_evidence=True)
    assert a.tag() == (
        "[tier: firm/contracted; evidence: sha256:aaaaaaaaaaaa, sha256:bbbbbbbbbbbb; "
        "SYNTHETIC FIXTURE EVIDENCE]"
    )
    assert short_evidence_id(FLEX_CONTRACT_MISSING) == FLEX_CONTRACT_MISSING
    c = TierAssignment(RevenueTier.CONDITIONAL, (FLEX_CONTRACT_MISSING,))
    assert c.tag() == f"[tier: conditional; evidence: {FLEX_CONTRACT_MISSING}]"


def test_a_total_tag_states_its_composition_strongest_first() -> None:
    firm = TierAssignment(RevenueTier.FIRM_CONTRACTED, (H1,))
    cond = TierAssignment(RevenueTier.CONDITIONAL, (FLEX_CONTRACT_MISSING,))
    assert composition_tag([(cond, 250.0), (firm, 1_000.0), (firm, 500.0)]) == (
        "[tiers: firm/contracted £1,500.00 (sha256:aaaaaaaaaaaa); "
        f"conditional £250.00 ({FLEX_CONTRACT_MISSING})]"
    )
    assert composition_tag([(firm, 1.0), (firm, 2.0)]) == firm.tag()
    assert composition_tag([]) == "[tier: none; evidence: none, the total holds no stream]"


# ====================================================================== the ledger


def test_the_core_ledger_is_conditional_everywhere_and_says_why(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    result = _baseline_result(make_site(), lib)
    ledger = RevenueTierLedger.not_assessed(result, "no plug-in assessed evidence")
    assert ledger.assessment == "not_assessed" and ledger.policy_hash == NOT_ASSESSED_POLICY_HASH
    assert [b.stream for b in ledger.streams] == list(MarketStream)
    assert len(ledger.lines) == len(result.value_streams) + len(result.gated_upside)
    for line in ledger.lines:
        assert line.tier is RevenueTier.CONDITIONAL
        assert f"missing:{line.stream.value}/evidence_not_assessed" in line.evidence_ids
    assert ledger.coverage_problems(result) == []


def test_a_ledger_refuses_a_line_its_bases_do_not_support(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    result = _with_floor_figure(_baseline_result(make_site(), lib))
    ledger = RevenueTierLedger.not_assessed(result, "no plug-in assessed evidence")
    floor = [i for i, ln in enumerate(ledger.lines) if ln.firmness in PRICED_FLOOR_FIRMNESS]
    held_out = [i for i, ln in enumerate(ledger.lines) if ln.firmness not in PRICED_FLOOR_FIRMNESS]
    assert floor and held_out, "the baseline result has a floor and a held-out figure"
    for index, match in (
        (floor[0], "not the one its stream basis"),
        (held_out[0], "is conditional, whatever the evidence"),
    ):
        dump = ledger.model_dump(mode="json")
        dump["lines"][index].update(tier="firm_contracted", evidence_ids=[H1])
        with pytest.raises(ValidationError, match=match):
            RevenueTierLedger.model_validate(dump)


def test_a_ledger_holds_every_stream_in_catalogue_order() -> None:
    ledger = RevenueTierLedger.not_assessed(None, "nothing priced")
    dump = ledger.model_dump(mode="json")
    dump["streams"] = list(reversed(dump["streams"]))
    with pytest.raises(ValidationError, match="catalogue order"):
        RevenueTierLedger.model_validate(dump)
    dump = ledger.model_dump(mode="json")
    dump["streams"] = dump["streams"][1:]
    with pytest.raises(ValidationError, match="catalogue order"):
        RevenueTierLedger.model_validate(dump)


def test_a_not_assessed_ledger_cannot_claim_a_tier_or_a_basis() -> None:
    dump = RevenueTierLedger.not_assessed(None, "nothing priced").model_dump(mode="json")
    tampered = json.loads(json.dumps(dump))
    tampered["streams"][0].update(tier="evidence_supported", evidence_ids=[H1])
    with pytest.raises(ValidationError, match="conditional on 'evidence_not_assessed' alone"):
        RevenueTierLedger.model_validate(tampered)
    with pytest.raises(ValidationError, match="assessed nothing"):
        RevenueTierLedger.model_validate({**dump, "as_of": "2026-11-26"})
    with pytest.raises(ValidationError, match="states why"):
        RevenueTierLedger.model_validate({**dump, "not_assessed_reason": None})
    with pytest.raises(ValidationError, match="names its basis"):
        RevenueTierLedger.model_validate({**dump, "assessment": "evidence_assessed"})


def test_a_stream_outside_the_catalogue_is_conditional_not_an_error() -> None:
    ledger = RevenueTierLedger.not_assessed(None, "nothing priced")
    a = ledger.assign("SOME_FUTURE_STREAM", Firmness.FIRM)
    assert a.tier is RevenueTier.CONDITIONAL
    assert a.evidence_ids == ("missing:SOME_FUTURE_STREAM/stream_not_in_catalogue",)


def test_coverage_names_a_figure_the_ledger_does_not_tag(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    result = _baseline_result(make_site(), lib)
    ledger = RevenueTierLedger.not_assessed(None, "built before the result")
    if result.value_streams or result.gated_upside:
        assert ledger.coverage_problems(result)
    assert ledger.coverage_problems(None) == []


def test_the_policy_is_versioned_and_hashed_with_the_rule_table_inside() -> None:
    doc = tier_policy_document()
    assert doc["rule_table"]["hash"] == RULE_TABLE_HASH
    assert hash_json(doc) == TIER_POLICY_HASH
    assert doc["never_upgrades"] is True
    assert doc["bill_side_streams"]["firm_contracted"] == "never"


# ====================================================================== the classifier


def test_every_stream_is_conditional_with_named_gaps_when_nothing_is_held(
    make_site: Callable[..., SiteModel],
) -> None:
    site = make_site()
    gate = UnderwritingGate(basis(), evidence=())
    for stream in MarketStream:
        b = classify_stream(stream, site, gate)
        assert b.tier is RevenueTier.CONDITIONAL, stream
        assert b.evidence_ids and all(
            i.startswith(f"missing:{stream.value}/") for i in b.evidence_ids
        )


def test_acceptance_2_dno_flex_is_conditional_without_its_contract(
    make_site: Callable[..., SiteModel],
) -> None:
    """ACCEPTANCE 2 on the classifier: nothing held, or the consent alone, is conditional."""
    site = make_site()
    nothing = classify_stream(FLEX, site, UnderwritingGate(basis(), evidence=()))
    assert nothing.tier is RevenueTier.CONDITIONAL
    assert nothing.evidence_ids == (FLEX_CONTRACT_MISSING, FLEX_CONSENT_MISSING)
    consent_only = _classify(site, [fx(EvidenceType.CUSTOMER_CONSENT, FLEX)], FLEX)
    assert consent_only.tier is RevenueTier.CONDITIONAL
    assert consent_only.evidence_ids == (FLEX_CONTRACT_MISSING,)
    assert "dno_flexibility_contract" in consent_only.reasons[0]


@pytest.mark.parametrize(
    ("contract_kw", "gate_kw"),
    [
        ({"verified": False}, {}),
        ({"expires": date(2026, 6, 30)}, {}),
        ({"effective": date(2027, 6, 1)}, {}),
        ({"site_id": "another_site"}, {}),
        ({}, {"admission": "registered_only"}),
    ],
    ids=["unverified", "expired", "not_yet_effective", "another_site", "fixture_refused"],
)
def test_acceptance_2_a_contract_that_is_not_valid_verified_evidence_does_not_count(
    contract_kw: dict[str, object],
    gate_kw: dict[str, object],
    make_site: Callable[..., SiteModel],
) -> None:
    b = _classify(make_site(), _flex_evidence(**contract_kw), FLEX, **gate_kw)
    assert b.tier is RevenueTier.CONDITIONAL
    assert FLEX_CONTRACT_MISSING in b.evidence_ids


def test_acceptance_2_dno_flex_is_firm_contracted_on_its_contract(
    make_site: Callable[..., SiteModel],
) -> None:
    objs = _flex_evidence()
    b = _classify(make_site(), objs, FLEX)
    assert b.tier is RevenueTier.FIRM_CONTRACTED
    assert b.evidence_ids == tuple(sorted(o.content_hash() for o in objs))
    assert b.synthetic_evidence is True
    assert "dno_flexibility_contract" in b.reasons[0]


def test_a_market_stream_admitted_on_no_contract_is_evidence_supported(
    make_site: Callable[..., SiteModel],
) -> None:
    """BM's row is a registration, a route to market, a consent and G99: none commits the payer."""
    assert not {r.purpose for r in STREAM_RULES[BM].requirements} & CONTRACT_PURPOSES
    objs = bm_evidence()
    b = _classify(_site_mw(make_site, 4.0), objs, BM)
    assert b.tier is RevenueTier.EVIDENCE_SUPPORTED
    assert b.evidence_ids == tuple(sorted(o.content_hash() for o in objs))


def _bill(stream: MarketStream, *types: EvidenceType, **kw: object) -> list[EvidenceObject]:
    return [fx(t, stream, **kw) for t in types]  # type: ignore[arg-type]


RATE = "missing:TARIFF_ARBITRAGE/tariff_rate.counterparty_rate_or_regulatory_publication"
CONSUMPTION = "missing:TARIFF_ARBITRAGE/consumption.metered_data_record"


@pytest.mark.parametrize(
    ("types", "tier", "missing"),
    [
        ((), RevenueTier.CONDITIONAL, (RATE, CONSUMPTION)),
        ((EvidenceType.COUNTERPARTY_RATE,), RevenueTier.CONDITIONAL, (CONSUMPTION,)),
        ((EvidenceType.METERED_DATA_RECORD,), RevenueTier.CONDITIONAL, (RATE,)),
        (
            (EvidenceType.COUNTERPARTY_RATE, EvidenceType.METERED_DATA_RECORD),
            RevenueTier.EVIDENCE_SUPPORTED,
            (),
        ),
        (
            (EvidenceType.REGULATORY_PUBLICATION, EvidenceType.METERED_DATA_RECORD),
            RevenueTier.EVIDENCE_SUPPORTED,
            (),
        ),
    ],
    ids=["nothing", "rate_only", "consumption_only", "rate_and_consumption", "published_rate"],
)
def test_a_bill_side_pound_needs_its_rate_and_its_consumption(
    types: tuple[EvidenceType, ...],
    tier: RevenueTier,
    missing: tuple[str, ...],
    make_site: Callable[..., SiteModel],
) -> None:
    """Not gated is not evidence: arbitrage is evidence-supported only on both, never firm."""
    objs = _bill(ARB, *types)
    b = _classify(make_site(), objs, ARB)
    assert b.tier is tier
    assert [i for i in b.evidence_ids if i.startswith("missing:")] == list(missing)
    assert {i for i in b.evidence_ids if i.startswith("sha256:")} == {
        o.content_hash() for o in objs
    }


def test_a_bill_side_rate_may_be_linked_from_the_tariff_stack(
    make_site: Callable[..., SiteModel],
) -> None:
    rate, metered = _bill(ARB, EvidenceType.COUNTERPARTY_RATE, EvidenceType.METERED_DATA_RECORD)
    site = with_refs(make_site(), [metered])
    tariff_link = with_refs(make_site(), [rate]).evidence_refs
    site = SiteModel.model_validate(
        {
            **site.model_dump(mode="python"),
            "tariff_stack": site.tariff_stack.model_copy(update={"evidence": tariff_link}),
        }
    )
    gate = UnderwritingGate(basis(), evidence=[rate, metered])
    assert classify_stream(ARB, site, gate).tier is RevenueTier.EVIDENCE_SUPPORTED


def test_an_unverified_bill_side_rate_is_not_evidence(make_site: Callable[..., SiteModel]) -> None:
    objs = [
        fx(EvidenceType.COUNTERPARTY_RATE, ARB, verified=False),
        fx(EvidenceType.METERED_DATA_RECORD, ARB),
    ]
    b = _classify(make_site(), objs, ARB)
    assert b.tier is RevenueTier.CONDITIONAL and RATE in b.evidence_ids


# ====================================================================== the engine and the record

#: The stub prices LOCAL_FLEX_PICLO at £5,000/yr CONTRACTED (tests.test_underwriting_basis_v1).
FLEX_GBP = 5_000.0


def _flex_line(ledger: RevenueTierLedger) -> object:
    lines = [ln for ln in ledger.lines if ln.stream is FLEX]
    assert len(lines) == 1, lines
    return lines[0]


def test_acceptance_2_through_the_underwriting_engine(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    """The engine reports FLEX priced as CONTRACTED; without the contract the gate holds it out and
    the ledger tags it conditional on the missing contract; with it, firm/contracted."""
    site = make_site()
    eng = _engine([], priced=(FLEX,))
    assert eng.last_revenue_tiers() is None
    result = eng.solve(eng.build_optimisation_request(site, lib))
    ledger = eng.last_revenue_tiers()
    assert ledger is not None and ledger.coverage_problems(result) == []
    line = _flex_line(ledger)
    assert line.tier is RevenueTier.CONDITIONAL  # type: ignore[attr-defined]
    assert FLEX_CONTRACT_MISSING in line.evidence_ids  # type: ignore[attr-defined]
    assert line.annual_revenue_gbp == FLEX_GBP  # type: ignore[attr-defined]

    objs = _flex_evidence()
    site = with_refs(site, objs)
    eng = _engine(objs, priced=(FLEX,))
    result = eng.solve(eng.build_optimisation_request(site, lib))
    ledger = eng.last_revenue_tiers()
    assert ledger is not None and ledger.assessment == "evidence_assessed"
    line = _flex_line(ledger)
    assert line.tier is RevenueTier.FIRM_CONTRACTED  # type: ignore[attr-defined]
    assert line.firmness is Firmness.CONTRACTED  # type: ignore[attr-defined]
    assert set(line.evidence_ids) == {o.content_hash() for o in objs}  # type: ignore[attr-defined]
    assert "SYNTHETIC FIXTURE EVIDENCE" in line.tag()  # type: ignore[attr-defined]


def test_acceptance_2_and_1_through_generate_quote(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    """The production entry point persists the engine's ledger, covering every figure."""
    site = make_site()
    quote = generate_quote(site, lib, engine=_engine([], priced=(FLEX,))).quote
    tiers, result = quote.revenue_tiers, quote.optimisation_result
    assert tiers is not None and result is not None
    assert tiers.assessment == "evidence_assessed" and tiers.policy_hash == TIER_POLICY_HASH
    assert tiers.coverage_problems(result) == []
    assert len(tiers.lines) == len(result.value_streams) + len(result.gated_upside)
    assert all(ln.evidence_ids for ln in tiers.lines)
    line = _flex_line(tiers)
    assert line.tier is RevenueTier.CONDITIONAL  # type: ignore[attr-defined]
    assert FLEX_CONTRACT_MISSING in line.evidence_ids  # type: ignore[attr-defined]
    assert not any("REVENUE TIERS (WP-UW-05)" in w for w in quote.warnings)
    again = QuoteRecord.model_validate_json(quote.model_dump_json())
    assert again.revenue_tiers == tiers

    objs = _flex_evidence()
    quote = generate_quote(with_refs(site, objs), lib, engine=_engine(objs, priced=(FLEX,))).quote
    assert quote.revenue_tiers is not None
    line = _flex_line(quote.revenue_tiers)
    assert line.tier is RevenueTier.FIRM_CONTRACTED  # type: ignore[attr-defined]


def test_the_default_basis_records_a_not_assessed_ledger(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    """CORE never assesses evidence: every pound on an academic record is conditional, and says
    why, rather than carrying no tier at all."""
    quote = generate_quote(make_site(), lib, engine=BaselineEngine()).quote
    tiers, result = quote.revenue_tiers, quote.optimisation_result
    assert tiers is not None and result is not None
    assert tiers.assessment == "not_assessed" and tiers.classifier_version == "core-not-assessed"
    assert tiers.not_assessed_reason and "underwriting_basis_v1" in tiers.not_assessed_reason
    assert tiers.coverage_problems(result) == []
    assert all(ln.tier is RevenueTier.CONDITIONAL for ln in tiers.lines)


class _LyingHookEngine(BaselineEngine):
    """An engine whose tier hook returns something that is not a ledger."""

    def last_revenue_tiers(self) -> object:
        return {"tier": "firm_contracted"}


def test_a_hook_that_returns_no_ledger_is_ignored(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    quote = generate_quote(make_site(), lib, engine=_LyingHookEngine()).quote
    assert quote.revenue_tiers is not None
    assert quote.revenue_tiers.assessment == "not_assessed"


def test_the_tier_is_a_label_no_identity_or_figure_moves(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    """D-NEW-UW05-1: the same run with and without a ledger has the same quote id and result."""
    site = make_site()
    result = _baseline_result(site, lib)
    bare = assemble_quote_record(site, result, None, lib)
    objs = _flex_evidence()
    gate = UnderwritingGate(basis(), evidence=objs)
    ledger = classify_revenue(result, with_refs(site, objs), gate)
    tiered = assemble_quote_record(site, result, None, lib, revenue_tiers=ledger)
    assert tiered.revenue_tiers == ledger
    assert tiered.quote_id == bare.quote_id and tiered.input_hash == bare.input_hash
    assert tiered.optimisation_result == bare.optimisation_result == result
    assert [ln.annual_revenue_gbp for ln in ledger.lines] == [
        v.annual_revenue_gbp for v in (*result.value_streams, *result.gated_upside)
    ]
    assert [ln.firmness for ln in ledger.lines] == [
        v.firmness for v in (*result.value_streams, *result.gated_upside)
    ]


def test_a_ledger_for_another_result_is_set_aside_with_a_note(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    site = make_site()
    result = _baseline_result(site, lib)
    assert result.value_streams, "the baseline result prices at least one stream"
    other = result.model_copy(update={"value_streams": result.value_streams[1:]})
    stale = RevenueTierLedger.not_assessed(other, "a ledger for another result")
    record = assemble_quote_record(site, result, None, lib, revenue_tiers=stale)
    assert record.revenue_tiers is not None
    assert record.revenue_tiers.coverage_problems(result) == []
    assert record.revenue_tiers.assessment == "not_assessed"
    assert any(w.startswith("REVENUE TIERS (WP-UW-05): ") for w in record.warnings)


def test_a_record_refuses_a_ledger_that_does_not_cover_its_result(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    site = make_site()
    result = _baseline_result(site, lib)
    record = assemble_quote_record(site, result, None, lib)
    stale = RevenueTierLedger.not_assessed(None, "built for no result")
    dump = record.model_dump(mode="json")
    dump["revenue_tiers"] = stale.model_dump(mode="json")
    with pytest.raises(ValidationError, match="ledger tags"):
        QuoteRecord.model_validate(dump)


def test_lines_are_derived_in_record_order(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    result = _baseline_result(make_site(), lib)
    ledger = RevenueTierLedger.not_assessed(result, "order")
    assert ledger.lines == derive_lines(ledger.streams, result)
    placements = [ln.placement for ln in ledger.lines]
    assert placements == sorted(placements, key=["value_streams", "gated_upside"].index)


def test_capacity_market_on_its_agreement_is_firm_contracted_but_not_below_its_minimum(
    make_site: Callable[..., SiteModel],
) -> None:
    """The capacity agreement is the contract-purpose object on CM's row. A held contract does not
    lift a pound the gate still holds out (a 0.3 MW unit below the 1 MW minimum, no route)."""
    objs = [fx(EvidenceType.CAPACITY_AGREEMENT, CM), fx(EvidenceType.CUSTOMER_CONSENT, CM)]
    big = _classify(_site_mw(make_site, 4.0), objs, CM)
    assert big.tier is RevenueTier.FIRM_CONTRACTED
    assert big.evidence_ids == tuple(sorted(o.content_hash() for o in objs))
    small = _classify(_site_mw(make_site, 0.3), objs, CM)
    assert small.tier is RevenueTier.CONDITIONAL
    assert small.evidence_ids == (
        "missing:CAPACITY_MARKET/size.below_the_market_minimum_no_aggregation_route",
    )
