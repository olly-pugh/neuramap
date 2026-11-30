"""`stacking_rules_table`: the versioned, sourced revenue-stacking rules (WP-SIZE-03).

What may share an asset with what, and how, for every pair of the GB sales GridQ prices. The table
is a transcription of the Market Facilitator's Flexibility Market Rule **FMR-RSR "Revenue Stacking
Requirements" v3.0** (Elexon, published 12/05/2026, effective 11/06/2026), sections 2.1 and 2.2,
which is the legally binding minimum every System Operator must enable. It covers NESO's markets
and the DSO flexibility products in one place. NESO's DFS Stacking List v.2, the DFS System
Operator's own statement of what it operates, is overlaid on the DFS pairs where it states a cell
the FMR does not match: it loosens DFS x CM (blank in the FMR) and tightens DFS x DSO co-delivery
(Y in the FMR, same direction only in NESO's list) (D-NEW-SIZE03-1, D-NEW-SIZE03-8).

Three ways two sales can share one asset (FMR-RSR section 2.1, quoted in `SOURCES`):

- **jumping**: payments for services in different times;
- **splitting**: payments for using different capacity at the same time;
- **co-delivery**: payments for using the same capacity at the same time in the same direction.

Each cell is one of ``Y`` (stacking shall be enabled), ``Y-SD`` (only in the same direction),
``N`` (not possible), ``N/A`` or blank ("No requirement. Systems Operators may or may not support
stacking at their discretion"). **Silence is not permission** (as D95): a blank cell, ``N`` and
``N/A`` are all read as not permitted, and a blank cell carries a data ask to the System Operator.

Every rule cites its source with URL, version and clause, and every source document's retrieval is
recorded (date, method, SHA-256 of the bytes retrieved) in `RETRIEVALS`. A source that could only
be read behind a login or was refused is not transcribed: the gap is an `UNKNOWN_ASKS` entry.

The whole table is hashed (`STACKING_TABLE_HASH`); `UnderwritingBasis` states the hash, so a changed
rule is a new run identity and never a silent change.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from typing import Any, Final

from gridq.provenance.hashing import hash_json
from gridq.schemas import MarketStream
from gridq.underwriting.sources import SOURCES

__all__ = [
    "DIRECTIONS",
    "OVERLAYS",
    "PRIORITY",
    "RETRIEVALS",
    "STACKING_TABLE_HASH",
    "STACKING_TABLE_VERSION",
    "STREAM_SUB_MARKETS",
    "UNKNOWN_ASKS",
    "Cell",
    "Mode",
    "Overlay",
    "PairRule",
    "Relation",
    "Retrieval",
    "Status",
    "SubMarket",
    "fmr_cell",
    "pair_rule",
    "stacking_table_document",
]

STACKING_TABLE_VERSION: Final = "1.0.0"


class Mode(StrEnum):
    """The three FMR-RSR stacking types (section 2.1)."""

    JUMPING = "jumping"
    SPLITTING = "splitting"
    CO_DELIVERY = "co_delivery"


class Status(StrEnum):
    """An FMR-RSR table cell (section 2.2, Table 2: the key)."""

    Y = "Y"
    Y_SD = "Y-SD"
    N = "N"
    NA = "N/A"
    BLANK = "blank"


class SubMarket(StrEnum):
    """The FMR-RSR sub-markets this table transcribes (the columns GridQ's streams map to)."""

    CM = "CM"
    WM = "WM"
    BM = "BM"
    DC = "DC"
    DM = "DM"
    DR = "DR"
    DFS = "DFS"
    PR = "PR"
    SU = "SU"
    OU = "OU"
    SA_OU_2_15 = "SA-OU (2&15)"
    SA_OU_DA_WA = "SA-OU (DA&WA)"
    VA_OU_2_15 = "VA-OU (2&15)"
    VA_OU_DA_WA = "VA-OU (DA&WA)"


_ORDER: Final = tuple(SubMarket)

_CELL: Final[dict[str, Status]] = {
    "Y": Status.Y,
    "Y-SD": Status.Y_SD,
    "N": Status.N,
    "N/A": Status.NA,
    "_": Status.BLANK,
}

# ---------------------------------------------------------------------- the FMR-RSR transcription
#
# Rows and columns in `_ORDER` (CM WM BM DC DM DR DFS PR SU OU SA-OU2&15 SA-OU-DA&WA VA-OU2&15
# VA-OU-DA&WA), ``_`` a blank cell. Transcribed 2026-11-27 from the HTML tables of FMR-RSR v3.0
# (parsed cell by cell, empty cells and column spans kept, then checked against the header row);
# the other seven FMR sub-markets (BR, QR, SR, STOR, SFFR, MWD, LCM) are not GridQ sales and are
# left out. Table 5's DSO rows are malformed by column spans in the source; each was read from its
# non-blank cells (CM ``Y``, LCM ``N``, DFS ``Y``, itself ``N/A``, every other cell blank), which
# agrees with the CM, DFS and LCM rows read the other way.

_FMR_ROWS: Final[dict[Mode, dict[SubMarket, str]]] = {
    Mode.JUMPING: {  # Table 3: Requirements for Jumping across Sub-Markets
        SubMarket.CM: "N/A N N N N N N N N N N N N N",
        SubMarket.WM: "N N/A Y Y Y Y Y Y Y _ Y Y Y Y",
        SubMarket.BM: "N Y N/A Y Y Y N Y Y _ Y Y Y Y",
        SubMarket.DC: "N Y Y N/A Y Y N Y Y _ Y Y Y Y",
        SubMarket.DM: "N Y Y Y N/A Y N Y Y _ Y Y Y Y",
        SubMarket.DR: "N Y Y Y Y N/A N Y Y _ Y Y Y Y",
        SubMarket.DFS: "N Y N N N N N/A Y Y Y Y Y Y Y",
        SubMarket.PR: "N Y Y Y Y Y Y N/A Y Y Y Y Y Y",
        SubMarket.SU: "N Y Y Y Y Y Y Y N/A Y Y Y Y Y",
        SubMarket.OU: "N _ _ _ _ _ Y Y Y N/A Y Y Y Y",
        SubMarket.SA_OU_2_15: "N Y Y Y Y Y Y Y Y Y N/A Y Y Y",
        SubMarket.SA_OU_DA_WA: "N Y Y Y Y Y Y Y Y Y Y N/A Y Y",
        SubMarket.VA_OU_2_15: "N Y Y Y Y Y Y Y Y Y Y Y N/A Y",
        SubMarket.VA_OU_DA_WA: "N Y Y Y Y Y Y Y Y Y Y Y Y N/A",
    },
    Mode.SPLITTING: {  # Table 4: Requirements for Splitting across Sub-Markets
        SubMarket.CM: "N/A N/A N/A N/A N/A N/A Y N/A N/A N/A N/A N/A N/A N/A",
        SubMarket.WM: "N/A N/A Y Y Y Y _ _ _ _ _ _ _ _",
        SubMarket.BM: "N/A Y N/A Y Y Y N _ _ N N _ N _",
        SubMarket.DC: "N/A Y Y N/A Y Y N _ _ N N _ N _",
        SubMarket.DM: "N/A Y Y Y N/A Y N _ _ N N _ N _",
        SubMarket.DR: "N/A Y Y Y Y N/A N _ _ N N _ N _",
        SubMarket.DFS: "Y _ N N N N N/A Y-SD Y-SD Y-SD Y-SD Y-SD Y-SD Y-SD",
        SubMarket.PR: "N/A _ _ _ _ _ Y-SD N/A _ _ _ _ _ _",
        SubMarket.SU: "N/A _ _ _ _ _ Y-SD _ N/A _ _ _ _ _",
        SubMarket.OU: "N/A _ N N N N Y-SD _ _ N/A _ _ _ _",
        SubMarket.SA_OU_2_15: "N/A _ N N N N Y-SD _ _ _ N/A _ _ _",
        SubMarket.SA_OU_DA_WA: "_ _ _ _ _ _ Y-SD _ _ _ _ N/A _ _",
        SubMarket.VA_OU_2_15: "N/A _ N N N N Y-SD _ _ _ _ _ N/A _",
        SubMarket.VA_OU_DA_WA: "_ _ _ _ _ _ Y-SD _ _ _ _ _ _ N/A",
    },
    Mode.CO_DELIVERY: {  # Table 5: Requirements for Co-delivery across Sub-Markets
        SubMarket.CM: "N/A Y Y Y Y Y _ Y Y Y Y Y Y Y",
        SubMarket.WM: "Y N/A _ _ _ _ _ _ _ _ _ _ _ _",
        SubMarket.BM: "Y _ N/A N N N _ _ _ _ _ _ _ _",
        SubMarket.DC: "Y _ N N/A N N _ _ _ _ _ _ _ _",
        SubMarket.DM: "Y _ N N N/A N _ _ _ _ _ _ _ _",
        SubMarket.DR: "Y _ N N N N/A _ _ _ _ _ _ _ _",
        SubMarket.DFS: "_ _ _ _ _ _ N/A Y Y Y Y Y Y Y",
        SubMarket.PR: "Y _ _ _ _ _ Y N/A _ _ _ _ _ _",
        SubMarket.SU: "Y _ _ _ _ _ Y _ N/A _ _ _ _ _",
        SubMarket.OU: "Y _ _ _ _ _ Y _ _ N/A _ _ _ _",
        SubMarket.SA_OU_2_15: "Y _ _ _ _ _ Y _ _ _ N/A _ _ _",
        SubMarket.SA_OU_DA_WA: "Y _ _ _ _ _ Y _ _ _ _ N/A _ _",
        SubMarket.VA_OU_2_15: "Y _ _ _ _ _ Y _ _ _ _ _ N/A _",
        SubMarket.VA_OU_DA_WA: "Y _ _ _ _ _ Y _ _ _ _ _ _ N/A",
    },
}

#: Cited by every pair: what the three modes mean, what a cell means, and why the table binds.
#: Ofgem's RBS decision supports the Capacity Market co-delivery reading; the ENA agreement shows
#: DNO primacy rules exist by reference only (`UNKNOWN_ASKS`).
_ALWAYS_CITED: Final = (
    "fmr_rsr_v3_definitions",
    "fmr_rsr_v3_key",
    "fmr_rsr_v3_binding",
    "ofgem_rbs_guidelines_2026",
    "ena_flex_sa_v3_primacy",
)

_FMR_TABLE_SOURCE: Final[dict[Mode, str]] = {
    Mode.JUMPING: "fmr_rsr_v3_table_3_jumping",
    Mode.SPLITTING: "fmr_rsr_v3_table_4_splitting",
    Mode.CO_DELIVERY: "fmr_rsr_v3_table_5_co_delivery",
}


def _parse() -> dict[tuple[Mode, SubMarket, SubMarket], Status]:
    out: dict[tuple[Mode, SubMarket, SubMarket], Status] = {}
    for mode, rows in _FMR_ROWS.items():
        if tuple(rows) != _ORDER:
            raise ValueError(f"FMR-RSR {mode.value}: rows out of order")
        for row, text in rows.items():
            cells = text.split()
            if len(cells) != len(_ORDER):
                raise ValueError(f"FMR-RSR {mode.value} row {row.value}: {len(cells)} cells")
            for col, cell in zip(_ORDER, cells, strict=True):
                out[(mode, row, col)] = _CELL[cell]
    return out


_FMR: Final = _parse()


@dataclass(frozen=True)
class Cell:
    """One transcribed FMR-RSR cell: row sub-market, column sub-market, status and its source."""

    mode: Mode
    row: SubMarket
    column: SubMarket
    status: Status
    source_id: str


def fmr_cell(mode: Mode, row: SubMarket, column: SubMarket) -> Cell:
    """The FMR-RSR v3.0 cell for ``row`` (table row) against ``column`` (table column)."""
    return Cell(mode, row, column, _FMR[(mode, row, column)], _FMR_TABLE_SOURCE[mode])


# ---------------------------------------------------------------------- GridQ streams


#: The FMR sub-markets each GridQ sale is (D-NEW-SIZE03-2). A stream mapping to several takes the
#: most restrictive cell. Local flexibility awards are held through fixed contract windows, which
#: is the FMR's Scheduled Availability + Operational Utilisation; the award's own product type is a
#: data ask (`UNKNOWN_ASKS`).
STREAM_SUB_MARKETS: Final[dict[MarketStream, tuple[SubMarket, ...]]] = {
    MarketStream.CAPACITY_MARKET: (SubMarket.CM,),
    MarketStream.WHOLESALE_P415: (SubMarket.WM,),
    MarketStream.BALANCING_MECHANISM: (SubMarket.BM,),
    MarketStream.ANCILLARY_DC_DM_DR: (SubMarket.DC, SubMarket.DM, SubMarket.DR),
    MarketStream.DFS: (SubMarket.DFS,),
    MarketStream.LOCAL_FLEX_PICLO: (SubMarket.SA_OU_2_15, SubMarket.SA_OU_DA_WA),
}

#: The direction(s) each sale delivers in, as GridQ models it (D-NEW-SIZE03-4). ``None`` is unknown:
#: a local-flex award may be turn-up or turn-down, and the award does not say (`UNKNOWN_ASKS`).
DIRECTIONS: Final[dict[MarketStream, frozenset[str] | None]] = {
    MarketStream.CAPACITY_MARKET: frozenset({"up"}),
    MarketStream.WHOLESALE_P415: frozenset({"up"}),
    MarketStream.BALANCING_MECHANISM: frozenset({"up", "down"}),
    MarketStream.ANCILLARY_DC_DM_DR: frozenset({"up", "down"}),
    MarketStream.DFS: frozenset({"up"}),
    MarketStream.LOCAL_FLEX_PICLO: None,
}

#: Who keeps contested MW when a pair may not split (D-NEW-SIZE03-3): the sale whose breach costs
#: most comes first. A Capacity Agreement is a multi-year obligation with penalties; a DNO award is
#: a contracted window; a frequency-response unit is paid for availability with performance
#: deductions; BM offers and bids are voluntary; DFS and wholesale trades are opted into per event
#: or per period. The order is a rule, not a value judgement: it never reads a price.
PRIORITY: Final[tuple[MarketStream, ...]] = (
    MarketStream.CAPACITY_MARKET,
    MarketStream.LOCAL_FLEX_PICLO,
    MarketStream.ANCILLARY_DC_DM_DR,
    MarketStream.BALANCING_MECHANISM,
    MarketStream.DFS,
    MarketStream.WHOLESALE_P415,
)

_RANK: Final[dict[Status, int]] = {
    Status.Y: 3,
    Status.Y_SD: 2,
    Status.BLANK: 1,
    Status.N: 0,
    Status.NA: 0,
}


@dataclass(frozen=True)
class Overlay:
    """A System Operator's own publication for one pair and mode, which replaces the FMR cell.

    The FMR is the minimum every System Operator must enable (section 2.2) and SOs must report
    variations (section 3.2). Where the SO that runs a product publishes its own stacking list, that
    list states what the SO operates, so it governs the cell it states, looser or tighter
    (D-NEW-SIZE03-8). The FMR cell stays on the rule (``PairRule.cells``) beside the overlay.
    """

    a: MarketStream
    b: MarketStream
    mode: Mode
    status: Status
    source_ids: tuple[str, ...]
    statement: str


#: NESO's DFS Stacking List v.2 where it differs from the FMR cell: DFS on a CMU (FMR blank, NESO
#: Y-SD) and DFS with the DSO services (FMR Y, NESO Y-SD). Every other cell NESO's Table 1 states
#: (jumping and splitting with CM and the DSO services, LCM) agrees with the FMR or is not a GridQ
#: sale, so needs no overlay.
OVERLAYS: Final[tuple[Overlay, ...]] = (
    Overlay(
        MarketStream.DFS,
        MarketStream.CAPACITY_MARKET,
        Mode.CO_DELIVERY,
        Status.Y_SD,
        ("neso_dfs_stacking_list_v2", "neso_dfs_rules_cm_permitted"),
        "FMR-RSR Table 5 leaves DFS x CM blank; NESO's DFS Stacking List v.2 enables co-delivery "
        "in the same direction (CM: Co-delivery Y-SD) and DFS rule 4.7.8(a) lets a DFS Unit be a "
        "CMU under a Capacity Agreement.",
    ),
    Overlay(
        MarketStream.DFS,
        MarketStream.LOCAL_FLEX_PICLO,
        Mode.CO_DELIVERY,
        Status.Y_SD,
        ("neso_dfs_stacking_list_v2",),
        "FMR-RSR Table 5 enables DFS x DSO-service co-delivery (Y); NESO's DFS Stacking List v.2, "
        "the DFS System Operator's own list, enables it only in the same direction (DSO services: "
        "Co-delivery Y-SD), as D95's dfs_x_dno_flex rule already reads it. The narrower statement "
        "governs; a local-flex award's direction is unknown, so co-delivery is not held.",
    ),
)


class Relation(StrEnum):
    """What two sales may do on one asset, the most permissive form the table allows."""

    CO_DELIVER = "co_deliver"  # the same MW may serve both
    SPLIT = "split"  # distinct MW at the same time
    JUMP = "jump"  # never in the same period
    EXCLUSIVE = "exclusive"  # never on the same asset


_MODE_RELATION: Final = {
    Mode.CO_DELIVERY: Relation.CO_DELIVER,
    Mode.SPLITTING: Relation.SPLIT,
    Mode.JUMPING: Relation.JUMP,
}
_LOOSENESS: Final = {
    Relation.CO_DELIVER: 3,
    Relation.SPLIT: 2,
    Relation.JUMP: 1,
    Relation.EXCLUSIVE: 0,
}


@dataclass(frozen=True)
class PairRule:
    """The table's answer for one pair of GridQ streams, with every cell it rests on."""

    a: MarketStream
    b: MarketStream
    #: Per mode, the most restrictive status over every sub-market pairing, read both ways.
    status: tuple[tuple[Mode, Status], ...]
    relation: Relation
    cells: tuple[Cell, ...]
    overlays: tuple[Overlay, ...]
    #: Questions only the System Operator can answer (a blank cell that decided the relation).
    data_asks: tuple[str, ...]

    def of(self, mode: Mode) -> Status:
        return dict(self.status)[mode]

    @property
    def source_ids(self) -> tuple[str, ...]:
        ids = {_FMR_TABLE_SOURCE[c.mode] for c in self.cells} | {
            sid for o in self.overlays for sid in o.source_ids
        }
        return tuple(sorted(ids | set(_ALWAYS_CITED)))


def _permits(status: Status, a: MarketStream, b: MarketStream) -> bool:
    if status is Status.Y:
        return True
    if status is Status.Y_SD:
        da, db = DIRECTIONS.get(a), DIRECTIONS.get(b)
        return da is not None and db is not None and da == db
    return False


def pair_rule(a: MarketStream, b: MarketStream) -> PairRule:
    """The stacking rule for streams ``a`` and ``b`` (order-free); ``KeyError`` if unmapped."""
    if a == b:
        raise ValueError("a stream does not stack with itself")
    subs_a, subs_b = STREAM_SUB_MARKETS[a], STREAM_SUB_MARKETS[b]
    cells: list[Cell] = []
    status: dict[Mode, Status] = {}
    for mode in Mode:
        found: list[Cell] = []
        for x in subs_a:
            for y in subs_b:
                found.append(fmr_cell(mode, x, y))
                found.append(fmr_cell(mode, y, x))
        cells.extend(found)
        status[mode] = min((c.status for c in found), key=lambda st: _RANK[st])
    overlays = tuple(o for o in OVERLAYS if {o.a, o.b} == {a, b})
    for o in overlays:
        status[o.mode] = o.status  # the SO's own statement governs (D-NEW-SIZE03-8)
    if _permits(status[Mode.CO_DELIVERY], a, b):
        relation = Relation.CO_DELIVER
    elif _permits(status[Mode.SPLITTING], a, b):
        relation = Relation.SPLIT
    elif _permits(status[Mode.JUMPING], a, b):
        relation = Relation.JUMP
    else:
        relation = Relation.EXCLUSIVE
    # A blank cell decides the pair only where enabling it would have given a looser relation.
    asks = [
        f"DATA ASK (FMR-RSR v3.0 {m.value} cell blank, 'No requirement'): does the System "
        f"Operator of {a.value} / {b.value} support {m.value.replace('_', '-')} for this unit? "
        "Held as not permitted until it says so."
        for m in Mode
        if status[m] is Status.BLANK and _LOOSENESS[_MODE_RELATION[m]] > _LOOSENESS[relation]
    ]
    # A same-direction-only cell that would have loosened the pair, but a direction is unknown.
    for m in Mode:
        if (
            status[m] is Status.Y_SD
            and _LOOSENESS[_MODE_RELATION[m]] > _LOOSENESS[relation]
            and not _permits(Status.Y_SD, a, b)
        ):
            asks.append(
                f"DATA ASK: {a.value} / {b.value} may {m.value.replace('_', '-')} only in the same "
                "direction (Y-SD) and the direction of at least one is not known to GridQ; held as "
                f"not permitting {m.value.replace('_', '-')}."
            )
    return PairRule(
        a=a,
        b=b,
        status=tuple((m, status[m]) for m in Mode),
        relation=relation,
        cells=tuple(cells),
        overlays=overlays,
        data_asks=tuple(asks),
    )


# ---------------------------------------------------------------------- provenance


@dataclass(frozen=True)
class Retrieval:
    """One source document as retrieved: when, how, and the SHA-256 of the bytes."""

    document: str
    url: str
    version: str
    retrieved_on: date
    method: str
    sha256: str


#: Every document the table rests on, as the WP-SIZE-03 session retrieved it on 2026-11-27.
RETRIEVALS: Final[tuple[Retrieval, ...]] = (
    Retrieval(
        "Elexon (Market Facilitator), Flexibility Market Rule FMR-RSR, Revenue Stacking "
        "Requirements",
        "https://bscdocs.elexon.co.uk/flex-market/flexibility-market-rules/"
        "fmr-rsr-revenue-stacking-requirements",
        "v3.0, released 12/05/2026, effective 11/06/2026 (marked 'Current version')",
        date(2026, 11, 27),
        "HTTPS GET of the public page; tables parsed cell by cell from the HTML",
        "sha256:d8fca06fb9c442adbfff1548d1be4b592d05e085cd2e6cc48ce42832f31f81cb",
    ),
    Retrieval(
        "NESO, Demand Flexibility Service (DFS) Stacking List",
        "https://www.neso.energy/document/380211/download",
        "v.2 (April 2026)",
        date(2026, 11, 27),
        "HTTPS GET of the public PDF; text by pdftotext -layout",
        "sha256:d42c084d6e0699c04628a85540126284dc4fd31e9fffe42d0992b31b7faede40",
    ),
    Retrieval(
        "NESO, Demand Flexibility Service Procurement Rules",
        "https://www.neso.energy/document/379391/download",
        "Version 5.0, effective from 18 May 2026",
        date(2026, 11, 27),
        "HTTPS GET of the public PDF; text by pdftotext -layout",
        "sha256:e0acf3e72a98efa36ca71b05a71b6d83a6db14daae7ce441d82bd92231314b4f",
    ),
    Retrieval(
        "National Grid ESO (now NESO), Unlocking Stacking of BOAs with Frequency Response Services",
        "https://www.neso.energy/document/184466/download",
        "undated; PDF created 15 Feb 2022",
        date(2026, 11, 27),
        "HTTPS GET of the public PDF; text by pdftotext -layout",
        "sha256:25884375f8f51274365c6f94a6227366f2af4810774fa7697fc3637cbef2f343",
    ),
    Retrieval(
        "Ofgem, Decision on Relevant Balancing Services Guidelines",
        "https://www.ofgem.gov.uk/sites/default/files/2026-09/"
        "Decision-on-Relevant-Balancing-Services-Guidelines.pdf",
        "September 2026",
        date(2026, 11, 27),
        "HTTPS GET of the public PDF; text by pdftotext -layout",
        "sha256:fdd4cbac40faaae1d1d09ec2224d976fb6f2793f0e0248dcac7607b73ca54a5f",
    ),
    Retrieval(
        "ENA Common Flexibility Service Terms & Conditions, Flexibility Services Standard "
        "Agreement (UK Power Networks' published copy)",
        "https://files.dso.ukpowernetworks.co.uk/app/uploads/2023/12/"
        "Appendix-1-Flexibility-Services-Standard-Agreement-ENA-May-2025.pdf",
        "Version 3.0 (April 2024)",
        date(2026, 11, 27),
        "HTTPS GET of the public PDF; text by pdftotext -layout",
        "sha256:f0c85c4b4f4ca1232ae14963d1463a2eba5adea23ba883cef0d307bcc1d766ab",
    ),
)

#: What the table could not be built from, and who can answer. Never estimated (binding data rule).
UNKNOWN_ASKS: Final[tuple[str, ...]] = (
    "DATA ASK (Piclo): Piclo Flex's own platform terms were not found publicly, so no Piclo "
    "exclusivity clause is transcribed. A DNO award procured through Piclo is held to the FMR-RSR "
    "DSO rows; ask Piclo for the platform terms that bind a flexibility provider.",
    "DATA ASK (ENA): the ENA Primacy Rules that the Flexibility Services Standard Agreement v3.0 "
    "makes binding by reference ('the primacy rules defined by the Energy Networks Association (as "
    "may be updated from time to time)') were not retrieved, and the ENA's own copy of the "
    "agreement refused the request (HTTP 403). Ask the ENA or the contracting DNO for both.",
    "DATA ASK (DNO): the product type of each local-flexibility award (PR, SU, OU, SA-OU or VA-OU, "
    "its timescale, and turn-up or turn-down). Until the award states it, the award is read as "
    "Scheduled Availability + Operational Utilisation in both timescales, most restrictive, with "
    "an unknown direction.",
    "DATA ASK (Elexon): confirm FMR-RSR v3.0 is still the current version on the run date; the "
    "table is pinned to v3.0 as retrieved on 2026-11-27.",
)


def stacking_table_document() -> dict[str, Any]:
    """The whole table as plain JSON: the transcription, overlays, map, order and provenance."""
    used = {*_ALWAYS_CITED, *_FMR_TABLE_SOURCE.values()} | {
        sid for o in OVERLAYS for sid in o.source_ids
    }
    return {
        "table": "stacking_rules_table",
        "version": STACKING_TABLE_VERSION,
        "fmr_rsr_v3": {
            mode.value: {row.value: rows[row] for row in _ORDER} for mode, rows in _FMR_ROWS.items()
        },
        "columns": [c.value for c in _ORDER],
        "overlays": [
            {**asdict(o), "a": o.a.value, "b": o.b.value, "mode": o.mode.value, "status": o.status}
            for o in OVERLAYS
        ],
        "stream_sub_markets": {
            s.value: [m.value for m in subs] for s, subs in STREAM_SUB_MARKETS.items()
        },
        "directions": {s.value: (None if d is None else sorted(d)) for s, d in DIRECTIONS.items()},
        "priority": [s.value for s in PRIORITY],
        "silence_is_not_permission": True,
        "overlays_replace_the_fmr_cell": True,
        "sources": [
            {**asdict(SOURCES[sid]), "retrieved_on": SOURCES[sid].retrieved_on.isoformat()}
            for sid in sorted(used)
        ],
        "retrievals": [
            {**asdict(r), "retrieved_on": r.retrieved_on.isoformat()} for r in RETRIEVALS
        ],
        "unknown_asks": list(UNKNOWN_ASKS),
    }


#: ``sha256:<hex>`` of `stacking_table_document`. The basis states it, so it enters ``input_hash``.
STACKING_TABLE_HASH: Final[str] = hash_json(stacking_table_document())
