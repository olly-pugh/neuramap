"""WP-UW-05 acceptance 1: no revenue figure in any artefact lacks a tier and evidence id.

Two halves, so neither a new renderer nor a new figure can slip through:

1. **Every place the code formats a revenue pound is enumerated from the source** (an AST walk of
   every module under ``src/gridq`` and a scan of every app template), not hand-picked. Each site
   is one of three things, and the test fails on any site that is none of them, and on any listed
   site that no longer exists:

   - a **renderer site** (`RENDERER_MODULES`, the templates): the figure is followed at once by its
     tier tag (the next interpolation after the figure is a tier expression);
   - an **engine prose site** (`PROSE_SITES`): a warning or note string the engine writes onto the
     record. The record's text is never edited; the view model follows every note that restates a
     record figure with that figure's tier (`viewmodel.with_figure_tiers`, D-NEW-UW05-8), which
     part 2 proves on prose that restates every figure;
   - an **exempt site** (`EXEMPT_SITES`), each with the reason it is not a revenue pound.

2. **Every artefact is rendered** (the memo, the customer proposal, the HTML report and the
   consulting report through `generate_artifacts`, and the four app run screens through the app)
   for three synthetic records: an underwritten run whose streams reach all three tiers, the same
   run with no evidence (DNO flex conditional), and a run that selected no system but holds a best
   candidate on its sizing grid. Every occurrence of every revenue figure on the record, in every
   spelling the renderers use, must be followed by a tier tag naming an evidence id, or be restated
   in a note that is followed by its tier.

**Synthetic only.** The evidence objects are `tests.test_underwriting_basis_v1.fx` schema-test
fixtures; the sites are `tests/conftest.py`'s synthetic site; no customer record is read.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from html import unescape
from pathlib import Path

import pytest
from tests.test_best_candidate_reaches_the_pack import (
    _ARB as NO_SPEC_ARB,
)
from tests.test_best_candidate_reaches_the_pack import (
    _BEST_FLOOR as NO_SPEC_FLOOR,
)
from tests.test_best_candidate_reaches_the_pack import (
    _DUOS as NO_SPEC_DUOS,
)
from tests.test_best_candidate_reaches_the_pack import (
    _HELD_OUT_CM as NO_SPEC_CM,
)
from tests.test_best_candidate_reaches_the_pack import _no_spec_quote
from tests.test_underwriting_basis_v1 import (  # noqa: F401  (the autouse registry fixture)
    ARB,
    BM,
    CM,
    FLEX,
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
from gridq.outputs import build_view_model, generate_artifacts
from gridq.outputs import formatting as fmt
from gridq.quotes.pipeline import generate_quote
from gridq.schemas import (
    Firmness,
    MarketStream,
    OptimisationRequest,
    OptimisationResult,
    QuoteRecord,
    RevenueTier,
    SiteModel,
    ValueStreamResult,
)
from gridq.underwriting.engine import D57_BUDGET_NOTE_PREFIX, UnderwritingEngine

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "gridq"
TEMPLATES = SRC / "app" / "templates"

# ====================================================================== 1. the source, enumerated

#: Modules that turn a record into an artefact. Their revenue pounds are tagged where they print.
RENDERER_MODULES = (
    *sorted(p.relative_to(SRC).as_posix() for p in (SRC / "outputs").glob("*.py")),
    *sorted(p.relative_to(SRC).as_posix() for p in (SRC / "app").glob("*.py")),
    "quotes/disclosures.py",
    "portfolio_requirements/site_report.py",
    "portfolio_requirements/generate.py",
    "portfolio_requirements/report.py",
)

#: Formatters that print pounds (the shared ones and the app's template globals).
FORMATTERS = frozenset({"gbp", "gbp_compact", "fmt_gbp", "fmt_gbp_compact", "_k"})

#: An argument that is a revenue figure, by the names the code gives revenue.
REVENUE_ARG = re.compile(
    r"revenue|floor_total|upside_total|per_site_total|portfolio_gated|portfolio_total|"
    r"gated_site|\bill\b|best_floor|floor_gbp|floor_value|floor_terms|\brevenues?\b|"
    r"\bval\b|\bv\b(?!\w)|\brev\b|\brev_|\bupside\.",
    re.IGNORECASE,
)
#: What a tier reference looks like in source.
TIER_REF = re.compile(r"tier|\.tag\(|floor_tag|upside_tags", re.IGNORECASE)

#: Engine prose: a warning or note string written onto the record, restating a figure the engine
#: computed. Tagged at render by `viewmodel.with_figure_tiers` (part 2 proves the mechanism).
#: Keyed by (module, the formatted expression).
PROSE_SITES: dict[tuple[str, str], str] = {
    ("finance/pricing.py", "other_annual_revenue_gbp"): "price-to-target netting warning",
    ("finance/cashflows.py", "cm_revenue"): "CM penalty cap warning",
    ("finance/cashflows.py", "contracted_revenue_loss_raw"): "CM penalty bound warning",
    ("finance/cashflows.py", "rev_contracted"): "CM penalty bound warning",
    ("optimisation/engine.py", "study_schedule.priced_floor_terms_gbp"): "MD-F-05(b) check note",
    ("optimisation/engine.py", "upside.cannibalised_floor_gbp"): "export overlay note",
    ("optimisation/engine.py", "round(revenue - cost, 2)"): "dispatch rebase note (net figures)",
    ("optimisation/valuation.py", "avail_revenue"): "aggregator cut note",
    ("optimisation/engine.py", "plain_schedule.priced_floor_terms_gbp"): "MD-F-05(b) check note",
    ("optimisation/engine.py", "self._floor_value(best)"): "dispatch disclosure header",
    ("optimisation/engine.py", "upside.delta_gbp"): "export overlay note",
    ("optimisation/engine.py", "best_floor_gbp"): "best-floor verdict notes",
    ("optimisation/engine.py", "contracted.annual_revenue_gbp"): "MD-F-05(b) gross export note",
    ("optimisation/valuation.py", "revenue"): "stream valuation notes",
    ("optimisation/valuation.py", "overlay_floor_terms_gbp"): "study-basis export check note",
    ("sizing/sizer.py", "max(revenues)"): "no-selection cause note",
    ("value_stack/gb_streams.py", "revenue"): "stream valuation notes",
}

#: Formatted pounds that are not a revenue figure, each with the reason.
EXEMPT_SITES: dict[tuple[str, str], str] = {
    ("quotes/disclosures.py", "floor_revenue - total"): (
        "a margin (the floor less its recorded cost), not revenue; the floor in the subtraction "
        "is tagged"
    ),
    ("portfolio_requirements/site_report.py", "v / 1000"): (
        "the body of the study's `_k` formatter; each call of it is checked"
    ),
    ("optimisation/tariff_calendar.py", "v"): "tariff RATES (GBP/kWh) quoted in a tariff note",
    ("optimisation/valuation.py", "v"): "a sourced PRICE range quoted in a valuation note",
    ("portfolio_requirements/report.py", "v"): (
        "the requirements study's required net revenue per MW: a hurdle the stack must clear, "
        "not a pound any site earns"
    ),
}


@dataclass(frozen=True)
class Site:
    module: str
    line: int
    expression: str
    tagged: bool


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _followed_by_tier(
    src: str, joined: ast.JoinedStr, index: int, parents: dict[ast.AST, ast.AST]
) -> bool:
    """Whether the interpolation at ``index`` is followed at once by a tier expression.

    Literal text between the two may only be whitespace, markdown emphasis or table pipes, or
    closing HTML tags; anything else (``/yr``, words) means the tag is not next to the figure.
    """
    for part in joined.values[index + 1 :]:
        if isinstance(part, ast.Constant):
            if re.fullmatch(r"(?:\s|\*|\||</[a-z0-9]+>)*", str(part.value)):
                continue
            return False
        if isinstance(part, ast.FormattedValue):
            return bool(TIER_REF.search(ast.get_source_segment(src, part.value) or ""))
    # The figure ends the f-string: an implicitly concatenated next piece may carry the tag.
    return _statement_tags_after(src, joined, parents)


def _statement_tags_after(src: str, node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """A figure not inside an f-string (a list cell, a concatenation): its tag is the next thing
    the statement builds, on the same or the next source line."""
    lines = src.splitlines()
    end = getattr(node, "end_lineno", node.lineno)  # type: ignore[attr-defined]
    tail = lines[end - 1][getattr(node, "end_col_offset", 0) :]
    following = tail + (lines[end] if end < len(lines) else "")
    return bool(TIER_REF.search(following))


def _sites_in(module: str) -> Iterator[Site]:
    src = (SRC / module).read_text(encoding="utf-8")
    tree = ast.parse(src)
    parents = _parents(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) in FORMATTERS and node.args:
            expression = ast.get_source_segment(src, node.args[0]) or ""
            holder = parents.get(node)
            if isinstance(holder, ast.FormattedValue) and isinstance(
                parents.get(holder), ast.JoinedStr
            ):
                joined = parents[holder]
                assert isinstance(joined, ast.JoinedStr)
                tagged = _followed_by_tier(src, joined, joined.values.index(holder), parents)
            else:
                tagged = _statement_tags_after(src, node, parents)
            yield Site(module, node.lineno, expression, tagged)
        elif isinstance(node, ast.JoinedStr):
            for i, part in enumerate(node.values):
                if not isinstance(part, ast.FormattedValue) or i == 0:
                    continue
                before = node.values[i - 1]
                if not (isinstance(before, ast.Constant) and str(before.value).endswith("£")):
                    continue
                expression = ast.get_source_segment(src, part.value) or ""
                if part.format_spec is None and not expression:
                    continue
                yield Site(
                    module, node.lineno, expression, _followed_by_tier(src, node, i, parents)
                )


def _all_python_sites() -> list[Site]:
    modules = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py"))
    return [
        site
        for module in modules
        for site in _sites_in(module)
        if REVENUE_ARG.search(site.expression)
    ]


#: A template's pound: the app's ``fmt_gbp``/``fmt_gbp_compact`` globals.
_TEMPLATE_FIGURE = re.compile(r"\{\{\s*(fmt_gbp(?:_compact)?)\(([^}]*?)\)\s*\}\}")
_TEMPLATE_TAG = re.compile(r'(?:\s|</[a-z]+>)*<span class="tier-tag">\{\{[^}]+\}\}</span>')


def _template_sites() -> list[Site]:
    sites = []
    for path in sorted(TEMPLATES.glob("*.html")):
        text = path.read_text(encoding="utf-8")
        for m in _TEMPLATE_FIGURE.finditer(text):
            expression = m.group(2)
            if not REVENUE_ARG.search(expression) and expression.strip() != "0":
                continue
            line = text.count("\n", 0, m.start()) + 1
            tagged = bool(_TEMPLATE_TAG.match(text, m.end()))
            sites.append(Site(f"app/templates/{path.name}", line, expression, tagged))
    return sites


def test_the_scan_finds_the_renderers_it_must() -> None:
    """The enumeration is not vacuous: it reaches every renderer family and the templates."""
    found = {s.module for s in (*_all_python_sites(), *_template_sites())}
    for module in (
        "outputs/underwriting.py",
        "outputs/html_report.py",
        "outputs/consulting_report.py",
        "outputs/proposal.py",
        "outputs/formatting.py",
        "outputs/report_charts.py",
        "outputs/viewmodel.py",
        "quotes/disclosures.py",
        "app/view.py",
        "app/templates/_value_streams.html",
        "app/templates/_statusbar.html",
        "portfolio_requirements/site_report.py",
    ):
        assert module in found, module


def test_every_renderer_site_prints_its_tier_next_to_the_figure() -> None:
    untagged = [
        f"{s.module}:{s.line}: {s.expression}"
        for s in (*_all_python_sites(), *_template_sites())
        if (s.module in RENDERER_MODULES or s.module.startswith("app/templates/"))
        and not s.tagged
        and (s.module, s.expression) not in EXEMPT_SITES
    ]
    assert not untagged, "revenue pounds printed with no tier tag:\n" + "\n".join(untagged)


def test_every_other_revenue_pound_is_known_prose_or_exempt() -> None:
    """A new engine warning that restates a revenue pound must be listed, so its render path is
    known to pass through `with_figure_tiers`; a listed site that has gone must be removed."""
    outside = [s for s in _all_python_sites() if s.module not in RENDERER_MODULES and not s.tagged]
    unknown = [
        f"{s.module}:{s.line}: {s.expression}"
        for s in outside
        if (s.module, s.expression) not in PROSE_SITES
        and (s.module, s.expression) not in EXEMPT_SITES
    ]
    assert not unknown, "revenue pounds in engine text, not listed:\n" + "\n".join(unknown)
    every = {(s.module, s.expression) for s in _all_python_sites()}
    stale = sorted(k for k in (*PROSE_SITES, *EXEMPT_SITES) if k not in every)
    assert not stale, f"listed sites no longer in the source: {stale}"


# ====================================================================== 2. every artefact, rendered

#: Sentinel figures: no other number in a pack can collide with them.
BM_GBP = 41_234.57
FLEX_GBP = 5_432.19
CM_GBP = 6_789.13
ARB_GBP = 10_987.65
SENTINELS: dict[MarketStream, tuple[float, Firmness]] = {
    BM: (BM_GBP, Firmness.CONTRACTED),
    FLEX: (FLEX_GBP, Firmness.CONTRACTED),
    CM: (CM_GBP, Firmness.CONTRACTED),
    ARB: (ARB_GBP, Firmness.FIRM),
}


class _SentinelStub(BaselineEngine):
    """Prices the sentinel streams in the floor, each with a note restating its own figure (as the
    engine's valuation notes do), so the prose path is exercised on every figure.

    With every object held: LOCAL_FLEX_PICLO is firm/contracted (its DNO contract), arbitrage is
    evidence-supported (rate and metered consumption), the Capacity Market is conditional (no
    capacity agreement) and BM is conditional by the firmness cap (held out on the D57 budget).
    """

    def __init__(self, registry: object) -> None:
        self.registry_seen = registry

    def solve(self, request: OptimisationRequest) -> OptimisationResult:
        base = super().solve(request)
        floor = [
            ValueStreamResult(
                stream=sid,
                annual_revenue_gbp=gbp,
                firmness=firmness,
                gate_status="open",
                warnings=[
                    f"synthetic stub: {sid.value} priced at £{gbp:,.2f}/yr "
                    f"(£{gbp:,.0f} in whole pounds) at £0.1234/kWh",
                    # BM carries the D57 shared-budget note, so the post-pass holds BM (alone) out
                    # of the floor: a held-out pound on held evidence, the firmness cap's case.
                    *([f"{D57_BUDGET_NOTE_PREFIX}: synthetic stub note"] if sid is BM else []),
                ],
            )
            for sid, (gbp, firmness) in SENTINELS.items()
        ]
        keep = [v for v in base.value_streams if v.stream not in SENTINELS]
        upside = [v for v in base.gated_upside if v.stream not in SENTINELS]
        return base.model_copy(update={"value_streams": [*floor, *keep], "gated_upside": upside})


def _evidence() -> list[EvidenceObject]:
    return [
        *bm_evidence(),
        fx(EvidenceType.DNO_FLEXIBILITY_CONTRACT, FLEX),
        fx(EvidenceType.CUSTOMER_CONSENT, FLEX),
        fx(EvidenceType.COUNTERPARTY_RATE, ARB),
        fx(EvidenceType.METERED_DATA_RECORD, ARB),
    ]


@pytest.fixture(scope="module")
def lib() -> AssumptionLibrary:
    return load_assumptions("gb_v0_1")


def _underwritten(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary, *, evidenced: bool
) -> tuple[QuoteRecord, SiteModel]:
    objs = _evidence() if evidenced else []
    site = with_refs(_site_mw(make_site, 4.0), objs)
    engine = UnderwritingEngine(basis(), objs, engine_factory=_SentinelStub)
    run = generate_quote(
        site,
        lib,
        engine=engine,
        extra_warnings=[
            f"SYNTHETIC RUN NOTE: the balancing mechanism figure is £{BM_GBP:,.2f}/yr and the "
            f"DNO flexibility figure £{FLEX_GBP:,.0f}/yr."
        ],
    )
    return run.quote, site


#: A whole token: not the prefix of a longer number.
_END = r"(?![0-9]|[.,][0-9])"


def _spellings(gbp: float) -> tuple[str, ...]:
    """Every way a renderer or the engine spells ``gbp``."""
    forms = {fmt.gbp(gbp), f"£{gbp:,.0f}", fmt.gbp_compact(gbp)}
    return tuple(sorted(f for f in forms if len(f) >= 5))


def _as_text(document: str) -> str:
    """Rendered markup as text, one block per line, entities decoded."""
    blocks = re.sub(
        r"<(?:/?(?:p|li|tr|div|h[1-6]|ul|ol|table|section|br|dt|dd|figcaption|caption|header|"
        r"footer|article|aside|details|summary|blockquote))\b[^>]*>",
        "\n",
        document,
        flags=re.IGNORECASE,
    )
    no_style = re.sub(r"<(style|script)\b.*?</\1>", "\n", blocks, flags=re.DOTALL | re.IGNORECASE)
    return unescape(re.sub(r"<[^>]+>", " ", no_style))


def _inside_a_tag(text: str, at: int) -> bool:
    """Whether ``at`` falls inside a ``[tier ...]`` or ``[tiers ...]`` tag (a total's parts)."""
    opened = max(text.rfind("[tier:", 0, at), text.rfind("[tiers:", 0, at))
    return opened != -1 and text.find("]", opened) > at


_TAG = re.compile(r"\[tiers?: [^\]]*(?:sha256:[0-9a-f]{12}|missing:[A-Z][A-Z0-9_]*/[a-z0-9_.]+)")


def untagged_figures(document: str, figures: dict[str, float]) -> list[str]:
    """Every occurrence of a figure not followed by a tier tag naming an evidence id."""
    text = _as_text(document)
    problems = []
    for label, gbp in figures.items():
        for spelling in _spellings(gbp):
            for m in re.finditer(re.escape(spelling) + _END, text):
                if _inside_a_tag(text, m.start()):
                    continue
                rest = re.sub(r"^[\s*|]+", "", text[m.end() : m.end() + 400])
                if rest.startswith(("[tier:", "[tiers:")) and _TAG.match(rest):
                    continue
                line_end = text.find("\n", m.end())
                block = text[m.end() : line_end if line_end != -1 else len(text)]
                # Engine prose: the note is followed by the tier of each figure it restates.
                restated = re.search(re.escape(spelling) + _END + r" (?=\[tiers?: )", block)
                if restated and _TAG.match(block, restated.end()):
                    continue
                context = text[max(0, m.start() - 80) : m.end() + 80].replace("\n", " / ")
                problems.append(f"{label} {spelling}: ...{context}...")
    return problems


def _record_figures(quote: QuoteRecord) -> dict[str, float]:
    tiers = quote.revenue_tiers
    assert tiers is not None
    figures = {f"{ln.placement}:{ln.stream.value}": ln.annual_revenue_gbp for ln in tiers.lines}
    vm = build_view_model(quote)
    figures["floor total"] = vm.split.floor_total_gbp
    figures["upside total"] = vm.split.upside_total_gbp
    for total in vm.revenue_tiers.totals:
        figures[f"tier total {total.tier_label}"] = total.annual_revenue_gbp
    return {k: v for k, v in figures.items() if abs(v) >= 0.5}


def _artefacts(quote: QuoteRecord, site: SiteModel | None) -> dict[str, str]:
    arts = generate_artifacts(quote, site)
    return {
        "memo.md": arts.memo_markdown,
        "proposal.md": arts.proposal_markdown,
        "report.html": arts.report_html,
        "consulting_report.html": arts.consulting_report_html,
    }


def _app_screens(
    quote: QuoteRecord, site: SiteModel | None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, str]:
    monkeypatch.setenv("GRIDQ_RUN_STORE", str(tmp_path / "runs"))
    from fastapi.testclient import TestClient

    from gridq.app import auth, create_app, ephemeral

    owner = "anon:wp-uw05-tiers"
    monkeypatch.setattr(auth, "current_user", lambda request: {"id": owner, "name": owner})
    ephemeral.hold(quote, site, None, owner_id=owner)
    try:
        client = TestClient(create_app())
        screens = {}
        for suffix in ("", "/spec", "/artifacts", "/telemetry"):
            response = client.get(f"/run/{quote.quote_id}{suffix}")
            assert response.status_code == 200, (suffix, response.status_code)
            screens[f"app /run{suffix or '/'}"] = response.text
        return screens
    finally:
        ephemeral.clear()


def _assert_every_figure_tagged(documents: dict[str, str], figures: dict[str, float]) -> None:
    assert figures, "the fixture states revenue figures"
    problems = {name: untagged_figures(doc, figures) for name, doc in documents.items()}
    problems = {k: v for k, v in problems.items() if v}
    assert not problems, "\n\n".join(
        f"{name}:\n  " + "\n  ".join(found[:12]) for name, found in problems.items()
    )


def test_the_checker_fails_an_untagged_figure() -> None:
    """The check is not vacuous: an untagged figure is caught, a tagged one passes."""
    figures = {"x": 12_345.67}
    assert untagged_figures("<p>Revenue £12,345.67/yr</p>", figures)
    assert not untagged_figures(
        "<p>Revenue £12,345.67 <span>[tier: conditional; evidence: missing:DFS/x]</span>/yr</p>",
        figures,
    )
    assert not untagged_figures(
        "<p>£12,345.67 [tier: firm/contracted; evidence: sha256:0123456789ab]</p>", figures
    )
    assert untagged_figures("<p>£12,345.67 [tier: firm/contracted; evidence: none]</p>", figures)
    restated = (
        "<li>the stub priced £12,345.67/yr (revenue tiers of the figures restated in this note: "
        "£12,345.67 [tier: conditional; evidence: missing:DFS/evidence_not_assessed])</li>"
    )
    assert not untagged_figures(restated, figures)


@pytest.mark.parametrize("evidenced", [True, False], ids=["evidenced", "no_evidence"])
def test_acceptance_1_every_artefact_tags_every_figure(
    evidenced: bool,
    make_site: Callable[..., SiteModel],
    lib: AssumptionLibrary,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    quote, site = _underwritten(make_site, lib, evidenced=evidenced)
    tiers = quote.revenue_tiers
    assert tiers is not None and tiers.assessment == "evidence_assessed"
    reached = {ln.tier for ln in tiers.lines}
    if evidenced:
        # The fixture reaches every tier, so every tag shape is rendered.
        assert reached == set(RevenueTier), reached
    flex = next(ln for ln in tiers.lines if ln.stream is FLEX)
    expected = RevenueTier.FIRM_CONTRACTED if evidenced else RevenueTier.CONDITIONAL
    assert flex.tier is expected
    documents = {
        **_artefacts(quote, site),
        **_app_screens(quote, site, monkeypatch, tmp_path),
    }
    figures = _record_figures(quote)
    _assert_every_figure_tagged(documents, figures)
    for name, doc in documents.items():
        if name.startswith(("memo", "report", "consulting")):
            assert "[tier: " in _as_text(doc), name


def test_acceptance_1_the_best_candidate_of_a_run_with_no_system_is_tagged(
    make_site: Callable[..., SiteModel],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A run that selected nothing reports its best candidate's figures from the sizing grid; they
    are tagged with the record's ledger like any other pound (here CORE's: conditional)."""
    site = make_site(with_max_import=True)
    quote = _no_spec_quote(site)
    assert quote.revenue_tiers is not None
    assert quote.revenue_tiers.assessment == "not_assessed"
    documents = {
        **_artefacts(quote, site),
        **_app_screens(quote, site, monkeypatch, tmp_path),
    }
    figures = {
        "best candidate floor": NO_SPEC_FLOOR,
        "candidate TARIFF_ARBITRAGE": NO_SPEC_ARB,
        "candidate DUOS_RED_BAND_AVOIDANCE": NO_SPEC_DUOS,
        "candidate CAPACITY_MARKET (held out)": NO_SPEC_CM,
    }
    _assert_every_figure_tagged(documents, figures)
    assert any("evidence_not_assessed" in d for d in documents.values())


def test_a_record_from_before_the_ledger_renders_conditional_not_untagged(
    make_site: Callable[..., SiteModel], lib: AssumptionLibrary
) -> None:
    """A record persisted before IC-12 3.3.0 has no ledger; the renderers tag its pounds
    conditional on ``evidence_not_assessed`` rather than printing them bare."""
    quote, site = _underwritten(make_site, lib, evidenced=True)
    legacy = quote.model_copy(update={"revenue_tiers": None})
    documents = _artefacts(legacy, site)
    figures = {k: v for k, v in _record_figures(quote).items() if not k.startswith("tier total")}
    _assert_every_figure_tagged(documents, figures)
    assert "missing:BALANCING_MECHANISM/evidence_not_assessed" in documents["memo.md"]


def test_acceptance_1_the_illustrative_upside_screen_tags_its_ballparks(
    make_site: Callable[..., SiteModel],
    lib: AssumptionLibrary,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The demo's illustrative route-to-market ballparks (``app/upside.py``) are not on the record
    and rest on no evidence: every one, and every total that includes one, is conditional and
    names the illustrative gap."""
    from gridq.app import upside

    quote, site = _underwritten(make_site, lib, evidenced=True)
    quote = quote.model_copy(update={"warnings": [*quote.warnings, upside.UPSIDE_LABEL]})
    vm = build_view_model(quote, site)
    power_kw = vm.spec.selected_power_kw
    view = upside.portfolio_view(power_kw, vm.split.floor_total_gbp, vm.split.upside_total_gbp)
    assert view["available"], "the fixture selects a system, so the upside view renders"
    shown = {row.stream for row in (*vm.split.floor, *vm.split.upside) if row.annual_revenue_gbp}
    figures = {
        f"illustrative {sid}": gbp
        for sid, gbp in upside.illustrative_stream_gbp(power_kw).items()
        if sid not in shown
    }
    for key in ("gated_site", "per_site_total", "portfolio_gated", "portfolio_total"):
        figures[key] = view[key]
    figures.update(_record_figures(quote))
    screens = _app_screens(quote, site, monkeypatch, tmp_path)
    assert "illustrative_rate.a_ballpark_not_sourced_and_not_evidenced" in screens["app /run/"]
    _assert_every_figure_tagged(screens, figures)
