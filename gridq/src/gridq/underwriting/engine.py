"""`UnderwritingEngine`: an optimisation engine priced on `underwriting_basis_v1`.

It builds the evidence-gated registry, hands it to the inner engine (a plain `MilpEngine` by
default, so every sizing candidate and the final valuation read the gated streams), and reports the
basis through ``last_study_basis()`` so `gridq.quotes.pipeline.generate_quote` caps the band, leads
the record with the basis note and puts the basis in ``input_hash``. The basis is deliberately
**not** passed to `MilpEngine` as ``study_basis=``: that argument selects the export-in-floor study
solver (D46), which this basis does not use (D90).

After the inner solve, a post-pass:

1. **guards the floor**: a stream the evidence does not admit is held out of the priced floor even
   when the inner engine did not read the gated registry;
2. **prices what the dispatch held** (WP-SIZE-03, D227, replacing D100's whole-stream
   demotion): every evidence-gated stream's constraints carry the stacking allocation
   (`gridq.underwriting.stacking`), so each candidate's dispatch holds each held sale's MW only
   where the stacking rules allow it. Each priced Balancing Mechanism or frequency-response stream
   is then scaled to the calendar-weighted share of its claim the dispatch held at the selected
   power, with the arithmetic on the stream; nothing held is GBP 0, and a result whose dispatch
   was not built with the allocation, or whose holds the compiler had to cut, fails closed to
   conditional;
3. **records the evidence**: `OptimisationResult.evidence_refs` names, per floor stream, the
   objects its admission rests on, so the result's hash moves when the evidence does;
4. **labels** the result with the basis note and holds it not bankable;
5. **tiers every pound** (WP-UW-05, ``revenue_tier_classifier``): the ledger of
   `gridq.underwriting.tiers.classify_revenue` over the final result, read by the pipeline through
   ``last_revenue_tiers()`` and persisted on `QuoteRecord.revenue_tiers`. A label: it moves
   nothing above.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Final

from gridq.assumptions import AssumptionLibrary
from gridq.constraint_library.commitments import HOLD_CUT_PREFIX
from gridq.contracts.evidence import EvidenceObject, evidence_ref
from gridq.engine.interface import OptimisationEngine
from gridq.extensions import load_plugin
from gridq.schemas import (
    GATED_UPSIDE_STREAMS,
    BankableStatus,
    EvidenceLink,
    Firmness,
    OptimisationRequest,
    OptimisationResult,
    RevenueTierLedger,
    SiteModel,
    ValueStreamResult,
    is_priced_floor,
)
from gridq.underwriting.basis import UnderwritingBasis
from gridq.underwriting.gate import (
    DEFAULT_NOTES_DELIMITER,
    UnderwritingGate,
    demote_result,
    underwriting_registry,
)
from gridq.underwriting.stacking import HELD_STREAMS, StackingEnforcer
from gridq.underwriting.tiers import classify_revenue
from gridq.value_stack.registry import StreamRegistry

__all__ = ["D57_BUDGET_NOTE_PREFIX", "STACKING_NOTE_PREFIX", "UnderwritingEngine"]

#: The opening of the note `optimisation.valuation._apply_capacity_budget` attaches to a stream
#: the shared power budget would have cut but D57 paid in full. On this basis that note is
#: superseded by the stacking allocation and kept below `DEFAULT_NOTES_DELIMITER` (WP-SIZE-03).
D57_BUDGET_NOTE_PREFIX: Final = (
    "D57 ASSUMED APPROVED - STACKING EXCLUSIVITY AND THE SHARED POWER/ENERGY BUDGET"
)

#: Opens the note on every stream the stacking post-pass priced; also its idempotence marker.
STACKING_NOTE_PREFIX: Final = "UNDERWRITING BASIS (underwriting_basis_v1): STACKING ENFORCED"

_PLUGIN: Final = "gridq.underwriting"

EngineFactory = Callable[[StreamRegistry], OptimisationEngine]


def _milp_factory(seed: int) -> EngineFactory:
    def build(registry: StreamRegistry) -> OptimisationEngine:
        from gridq.optimisation.engine import MilpEngine  # heavy: imported only when built

        return MilpEngine(registry=registry, seed=seed)

    return build


class UnderwritingEngine:
    """An `OptimisationEngine` that prices on `underwriting_basis_v1`."""

    def __init__(
        self,
        basis: UnderwritingBasis,
        evidence: Iterable[EvidenceObject] = (),
        *,
        engine_factory: EngineFactory | None = None,
        base_registry: StreamRegistry | None = None,
        seed: int = 0,
    ) -> None:
        if not isinstance(basis, UnderwritingBasis):
            raise TypeError("UnderwritingEngine prices only on an UnderwritingBasis")
        # D102: any process that can produce an underwriting record has the basis
        # registered, so `quotes.assembly` can identify it and every renderer can label it.
        # Idempotent: `load_plugin` returns the first registration on a second call.
        load_plugin(_PLUGIN)
        self._basis = basis
        self._gate = UnderwritingGate(basis, evidence)
        self._stacking = StackingEnforcer(self._gate)
        self._registry = underwriting_registry(self._gate, base_registry, stacking=self._stacking)
        factory = engine_factory if engine_factory is not None else _milp_factory(seed)
        self._inner = factory(self._registry)
        self._last_tiers: RevenueTierLedger | None = None

    # ------------------------------------------------------------------ the engine protocol

    def build_optimisation_request(
        self,
        site_model: SiteModel,
        assumptions: AssumptionLibrary,
        scenario_set: str | None = None,
    ) -> OptimisationRequest:
        return self._inner.build_optimisation_request(site_model, assumptions, scenario_set)

    def solve(self, request: OptimisationRequest) -> OptimisationResult:
        return self.apply(self._inner.solve(request), request.site_model)

    # ------------------------------------------------------------------ hooks the pipeline reads

    def last_study_basis(self) -> UnderwritingBasis:
        return self._basis

    def last_revenue_tiers(self) -> RevenueTierLedger | None:
        """The tier ledger of the last result `apply` produced (WP-UW-05), or ``None``."""
        return self._last_tiers

    @property
    def registry(self) -> StreamRegistry:
        return self._registry

    @property
    def gate(self) -> UnderwritingGate:
        return self._gate

    @property
    def stacking(self) -> StackingEnforcer:
        return self._stacking

    def __getattr__(self, name: str) -> Any:
        # The pipeline's other duck-typed hooks (`last_sizing_run`, `last_customer_bill`, ...) are
        # the inner engine's: it solved the run. A hook the inner engine lacks stays absent.
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    # ------------------------------------------------------------------ the post-pass

    def apply(self, result: OptimisationResult, site: SiteModel) -> OptimisationResult:
        """Gate, stacking-price, evidence-stamp and label one inner result. Idempotent."""
        floor: list[ValueStreamResult] = []
        upside: list[ValueStreamResult] = list(result.gated_upside)
        for v in result.value_streams:
            held = demote_result(v, self._gate.verdict(v.stream, site))
            if held.stream in GATED_UPSIDE_STREAMS and not is_priced_floor(held):
                upside.append(held)
            else:
                floor.append(held)
        upside = [demote_result(v, self._gate.verdict(v.stream, site)) for v in upside]

        floor, upside, stacking_notes = self._price_stacking(floor, upside, result, site)

        links: dict[tuple[str, str], EvidenceLink] = {
            (link.supports, link.evidence.evidence_hash): link
            for link in result.evidence_refs or ()
        }
        for v in floor:
            if not is_priced_floor(v):
                continue
            for obj in self._gate.verdict(v.stream, site).relied_on:
                ref = evidence_ref(obj)
                links.setdefault(
                    (v.stream.value, ref.evidence_hash),
                    EvidenceLink(supports=v.stream.value, evidence=ref),
                )

        note = self._basis.note()
        warnings = list(result.warnings)
        if note not in warnings:
            warnings.insert(0, note)
        warnings.extend(w for w in stacking_notes if w not in warnings)
        bankable = result.bankable_status
        if bankable is not BankableStatus.NOT_BANKABLE:
            warnings.append(
                f"underwriting_basis_v1 holds this result NOT BANKABLE (the inner engine reported "
                f"{bankable.value}): the basis is not yet a lender-ready output (D98)."
            )
            bankable = BankableStatus.NOT_BANKABLE
        final = OptimisationResult.model_validate(
            {
                **dict(result),
                "value_streams": floor,
                "gated_upside": upside,
                "evidence_refs": tuple(links.values()) or None,
                "warnings": warnings,
                "bankable_status": bankable,
            }
        )
        self._last_tiers = classify_revenue(final, site, self._gate)
        return final

    def _price_stacking(
        self,
        floor: list[ValueStreamResult],
        upside: list[ValueStreamResult],
        result: OptimisationResult,
        site: SiteModel,
    ) -> tuple[list[ValueStreamResult], list[ValueStreamResult], list[str]]:
        """WP-SIZE-03: each held sale in the floor earns only on the MW the dispatch held for it."""
        targets = {
            v.stream
            for v in floor
            if v.stream in HELD_STREAMS
            and is_priced_floor(v)
            and not any(w.startswith(STACKING_NOTE_PREFIX) for w in v.warnings)
        }
        if not targets:
            return floor, upside, []
        alloc = self._stacking.handed_out(site.site_id, result.selected_power_kw)
        cut = [w for w in result.warnings if w.startswith(HOLD_CUT_PREFIX)]
        fail: str | None = None
        if alloc is None:
            fail = (
                "the dispatch at the selected power was not built with this basis's stacking "
                "allocation (the inner engine never resolved the evidence-gated constraints at "
                f"{result.selected_power_kw} kW), so what it held cannot be shown"
            )
        elif cut:
            fail = (
                "the constraint compiler had to cut a stacking hold to fit a contracted "
                "reservation or the site's own obligation, so the held MW is below the allocation "
                f"({cut[0]})"
            )
        result_notes: list[str] = []
        new_floor: list[ValueStreamResult] = []
        for v in floor:
            if v.stream not in targets:
                new_floor.append(v)
                continue
            share = None if alloc is None else alloc.streams.get(v.stream)
            why = fail
            if why is None and (share is None or share.claim_kw <= 0):
                why = (
                    f"the valuation priced {v.stream.value} but the stacking allocation claims no "
                    "MW for it, so the two disagree about the volume"
                )
            if why is not None:
                held = ValueStreamResult.model_validate(
                    {
                        **dict(v),
                        "firmness": Firmness.CONDITIONAL,
                        "gate_status": "conditional",
                        "unlock_condition": "; ".join(
                            u
                            for u in (
                                "underwriting_basis_v1: a dispatch built with the stacking "
                                "allocation (WP-SIZE-03)",
                                v.unlock_condition,
                            )
                            if u
                        ),
                        "warnings": [
                            f"{STACKING_NOTE_PREFIX}: HELD OUT OF THE PRICED FLOOR AS CONDITIONAL "
                            f"UPSIDE because {why}. The check fails closed.",
                            DEFAULT_NOTES_DELIMITER,
                            *v.warnings,
                        ],
                    }
                )
                (upside if held.stream in GATED_UPSIDE_STREAMS else new_floor).append(held)
                continue
            assert alloc is not None and share is not None
            f = share.fraction
            statement = alloc.statement(v.stream)
            if f <= 0:
                new_floor.append(
                    ValueStreamResult.model_validate(
                        {
                            **dict(v),
                            "firmness": Firmness.EXCLUDED,
                            "gate_status": "closed",
                            "annual_revenue_gbp": 0.0,
                            "annual_cost_gbp": 0.0,
                            "warnings": [
                                f"{STACKING_NOTE_PREFIX}: EXCLUDED AT GBP 0 because the dispatch "
                                f"held no MW for this sale once the stacking rules were applied. "
                                f"{statement}",
                                DEFAULT_NOTES_DELIMITER,
                                *v.warnings,
                            ],
                        }
                    )
                )
                continue
            revenue = round(v.annual_revenue_gbp * f, 2)
            cost = round(v.annual_cost_gbp * f, 2)
            new_floor.append(
                ValueStreamResult.model_validate(
                    {
                        **dict(v),
                        "annual_revenue_gbp": revenue,
                        "annual_cost_gbp": cost,
                        "warnings": [
                            f"{STACKING_NOTE_PREFIX}: priced on the MW the dispatch held for it. "
                            f"GBP {v.annual_revenue_gbp:,.2f} x {f:.6f} = GBP {revenue:,.2f} "
                            f"revenue (cost GBP {v.annual_cost_gbp:,.2f} x {f:.6f} = GBP "
                            f"{cost:,.2f}). {statement}",
                            DEFAULT_NOTES_DELIMITER,
                            *v.warnings,
                        ],
                    }
                )
            )
        if alloc is not None:
            result_notes.append(
                f"{STACKING_NOTE_PREFIX} at {alloc.power_kw:,.3f} kW: "
                + " ".join(alloc.statement(s) for s in sorted(alloc.streams, key=str))
                + " "
                + " ".join(alloc.notes)
            )
        return new_floor, upside, result_notes
