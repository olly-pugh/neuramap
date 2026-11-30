"""Capture the P376 sources of the BL01 replica: fetch, hash, extract, check each clause quoted.

    PYTHONPATH=src python scripts/ledger04_capture_sources.py OUT.json

Fetches each source once (network), records the bytes' SHA-256, extracts text by the rule named
on the capture, and checks every quote below against that text with whitespace ignored. A
quote not found aborts the capture: nothing is written. The output validates as
`gridq.preregistered_baselines.sources.P376SourceRecord`. Fetched bytes are parsed, never
executed. ``pdftotext`` (poppler) is needed for the Annex X-1 PDF.

The quotes and readings are written here by hand, from a reading of each source; the script only
proves that each quote is in the document as served on the day it ran.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gridq.preregistered_baselines.registration import IMPORT_REDUCTION_METHOD_HASH
from gridq.preregistered_baselines.sources import P376SourceRecord

UA = "gridq-ledger04-source-check (WP-LEDGER-04 pre-registered baselines)"
INLINE = r"</?(u|b|i|em|strong|span|a|sub|sup|br)\b[^>]*>"
NA = {"kind": "not_applicable", "reason": "the publisher states none on this page"}

BMD = "https://bscdocs.elexon.co.uk/category-3-documents/baselining-methodology-document"
P376 = "https://www.elexon.co.uk/mod-proposal/p376/"
X1_GOV = (
    "https://assets.publishing.service.gov.uk/media/65afb532bc0de3000d187343/"
    "Appendix_4_-_Legal_Text_for_Elexon_Ownership_Change_-_Section_X-1_of_the_BSC.pdf"
)
X1_LIVE = "https://bscdocs.elexon.co.uk/bsc/bsc-section-x-1-general-glossary"
BSCP602 = "https://bscdocs.elexon.co.uk/bsc-procedures/bscp602-sva-metering-system-balancing-services-register"
#: The Annex X-1 copy the method's author read on 2026-11-26 (method section 3, S2).
X1_GOV_READ = "e72a7a5c60619b46011de93469170e08674a040c15314808750a97d0489b1d00"

M = "import_reduction_baseline_method_v1"


def _c(
    clause: str, quote: str, supports: list[str], reading: str = "confirmed", note: str = ""
) -> dict[str, Any]:
    return {
        "clause": clause,
        "quote": quote,
        "supports": supports,
        "reading": reading,
        "note": note
        if note
        else {"kind": "not_applicable", "reason": "the quote says what the method takes"},
    }


SPECS: list[dict[str, Any]] = [
    {
        "ref": "S1",
        "title": "Baselining Methodology Document (BSC Category 3 document)",
        "publisher": "Elexon (BSC Panel)",
        "url": BMD,
        "kind": "bscdocs",
        "against": (
            "same version the method's author read on 2026-11-26 (3.0, effective 2024-11-07, "
            "LIVE): every clause the method takes from it is quoted below"
        ),
        "clauses": [
            _c(
                "title",
                "This is the Baselining Methodology Document Version 3.0 relating to Baselining "
                "Methodologies for Settlement",
                [f"{M} section 3 (S1)"],
            ),
            _c(
                "1 Introduction",
                "This requirement arose from implementation of BSC Modification Proposal P376",
                [f"{M} header (Replicates)"],
            ),
            _c(
                "3.1 inputs (MSID Pair)",
                "calculated by SVAA from Metered data provided by Half Hourly Data Aggregators "
                "(HHDAs)",
                [f"{M} section 11.1"],
            ),
            _c(
                "3.1 inputs (AMSID Pair)",
                "calculated by SVAA from Metered data provided by Half Hourly Data Collectors "
                "(HHDCs)",
                [f"{M} section 4", f"{M} section 11.1"],
            ),
            _c(
                "3.3 Table 1",
                "BL01 60 days Is a like day (e.g. Working/Non-Working) Up to 10 days for Working "
                "Days, 4 days for Non-Working Days Straight average over available data Straight "
                "average of middle 2 days",
                [f"{M} sections 6 and 7", f"{M} section 12 (history window, selection)"],
            ),
            _c(
                "3.4.1 window",
                "in the sixty-day window from day D–60 to day D–1",
                [f"{M} section 6.1", f"{M} section 12 (history window)"],
            ),
            _c(
                "3.4.1 clock change",
                "Are not ‘clock change’ days (i.e. the calendar days at the start and end of "
                "British Summer Time",
                [f"{M} section 6.2"],
            ),
            _c(
                "3.4.1 event days",
                "Have not been notified to SVAA by the Lead Party as being an Event Day",
                [f"{M} section 6.2"],
            ),
            _c(
                "3.4.1 settlement run",
                "SVAA will default to a previous Settlement Run for the same Settlement Day, if "
                "data is not available for the current Settlement Run",
                [f"{M} section 11.2"],
            ),
            _c(
                "3.4.1 Table 2 (Working Day)",
                "Working Day Ten or more Eligible Days Ten most recent Eligible Days Working Day "
                "Five to Nine Eligible Days All Eligible Days Working Day Less than five Eligible "
                "Days Baseline Values default to out-turn Metered data",
                [f"{M} section 6.4", f"{M} section 12 (Working Day selection)"],
            ),
            _c(
                "3.4.1 Table 2 (Non-Working Day)",
                "Non-Working Day Four or more Eligible Days Four most recent Eligible Days "
                "Non-Working Day Less than four Eligible Days Baseline Values will default to "
                "out-turn Metered data",
                [f"{M} section 6.4", f"{M} section 12 (Non-Working Day selection)"],
            ),
            _c(
                "3.4.2(b) Working Day",
                "For a Working Day, all of the six to 10 Eligible Days identified in step 1 will "
                "be used",
                [f"{M} section 3 (two notes on S1)", f"{M} section 6.4"],
                "discrepancy_recorded",
                "Table 2 admits five to nine; 3.4.2(b) says six to 10. The method takes Table 2 "
                "[M], which 3.4.1 points to. Still so on the page as served on the capture date.",
            ),
            _c(
                "3.4.2(b) Non-Working Day",
                "The two selected will be the middle two of the four (ranking them in order of "
                "the total Baselined Entity Metered Volume , summed over the Settlement Day )",
                [f"{M} section 7.2"],
            ),
            _c(
                "3.4.2(a) net import",
                "These Baselined Entity Metered Volume s represents the net Import for the "
                "Baselined Entity (with negative values representing net Export )",
                [f"{M} section 2 (Baselined Entity Metered Volume)", f"{M} section 4.3"],
            ),
            _c(
                "3.4.2(c) mean",
                "calculate the Unadjusted Baseline Value as the arithmetic mean of the Baselined "
                "Entity Metered Volume in the corresponding Settlement Period",
                [f"{M} section 7.1"],
            ),
            _c(
                "3.4.2 long day",
                "Settlement Periods 3-4 on Settlement Day D also correspond to Settlement Periods "
                "1-2 on the historical Settlement Day ; and Settlement Periods 5-50 on Settlement "
                "Day D correspond to Settlement Periods 3-48",
                [f"{M} section 7.3"],
            ),
            _c(
                "3.4.2 short day",
                "Settlement Periods 3-46 on Settlement Day D correspond to Settlement Periods "
                "5-48 on the historical Settlement Day",
                [f"{M} section 7.3"],
            ),
            _c(
                "3.4.3 formula",
                "In Day Adjustment = ∑ j (Baselined Entity Metered Volume – Unadjusted Baseline "
                "Value) / 6",
                [f"{M} section 8.1"],
            ),
            _c(
                "3.4.3 window",
                "The In Day Reference Window is defined as the three hour period ending at Gate "
                "Closure for the first Settlement Period in Settlement Day D for which the BM "
                "Unit containing the MSID Pair received an Acceptance",
                [f"{M} section 8.1", f"{M} section 12 (In Day Reference Window)"],
            ),
            _c(
                "3.4.3 unavailable",
                "are not available, SVAA shall set the In Day Adjustment to zero",
                [f"{M} section 8.2"],
            ),
            _c(
                "3.4.3 later dispatch",
                "the same In Day Adjustment will also be applied to the profile shape for any "
                "subsequent dispatches",
                [f"{M} section 8.3"],
            ),
            _c(
                "3.4.3.1 wholesale",
                "If the BM Unit had a Wholesale Market Activity Notification, no adjustment will "
                "be made i.e. the In Day Adjustment will be zero",
                [f"{M} section 8.4"],
            ),
            _c(
                "3.4.3.1 assurance",
                "SVAA will calculate a separate In Day Adjustment for each Settlement Period of "
                "the Settlement Day . For the purposes of this calculation, the In Day Reference "
                "Window for each Settlement Period is defined as the period of three hours ending "
                "at Gate Closure for that Settlement Period",
                [f"{M} section 8.5"],
            ),
            _c(
                "3.4.3.1 not settled",
                "if the BM Unit containing the MSID Pair , and/or AMSID Pair received no "
                "Acceptance s in the Settlement Day , the In Day Adjustment used in Settlement "
                "will be zero",
                [f"{M} section 8.5"],
            ),
            _c(
                "3.4.4 sum",
                "Baseline Value = Unadjusted Baseline Value + In Day Adjustment",
                [f"{M} section 9.1"],
            ),
            _c(
                "3.4.4 import",
                "Baseline Value = Max (Baseline Value, 0)",
                [f"{M} section 9.3"],
                note="The method read this formula in the page's markup on 2026-11-26; on the "
                "capture date it is in the page's embedded document text.",
            ),
            _c(
                "3.4.4 export",
                "Baseline Value = – Min (Baseline Value, 0)",
                [f"{M} section 9.3"],
            ),
            _c(
                "3.4 insufficient",
                "If insufficient days are available, the Baseline Value will default to the "
                "Metered data for the same Settlement Period",
                [f"{M} section 9.2"],
            ),
            _c(
                "1.1 Replacement Reserve",
                "in response to Bid Offer Acceptance s or Replacement Reserve Instructions",
                [f"{M} section 8.6"],
                note="Section 1 names Replacement Reserve Instructions; section 3.4.3 speaks "
                "only of Acceptances. Still open: see unconfirmed.",
            ),
            _c(
                "4 change",
                "Identification of specific generation or demand side response technologies "
                "that are not accurately baselined by the existing approved Baselining "
                "Methodology",
                ["cooling_flex_baseline_method_v1 section 15 (why the form cannot match)"],
            ),
            _c(
                "Appendix A",
                "Delivery of a Balancing Service; Virtual Trading, A Site outage; Equipment "
                "failure; and/or Site Disconnection.",
                [f"{M} section 2 (Event Day)", f"{M} section 5"],
            ),
        ],
    },
    {
        "ref": "P376",
        "title": "P376 'Utilising a Baselining Methodology to set Physical Notifications'",
        "publisher": "Elexon (BSC modification page)",
        "url": P376,
        "kind": "html",
        "against": (
            "not cited by the method's sources; captured as the modification BL01 implements"
        ),
        "clauses": [
            _c(
                "formal title",
                "Formal title: Utilising a Baselining Methodology to set Physical Notifications "
                "for Settlement of Applicable Balancing Services",
                [f"{M} header (Replicates)", "spec B6-04 (P376-compatible)"],
            ),
            _c(
                "summary",
                "P376 proposes to allow the Virtual Lead Party of the Secondary BM Unit, or "
                "Supplier for an Additional BM Unit, to use a baselining methodology to determine "
                "the expected energy flows for an MSID Pair",
                [f"{M} section 1"],
            ),
            _c(
                "implementation",
                "Ofgem has approved P376 with an Implementation Date of 23 February 2023",
                ["spec B6-04 (P376-compatible)"],
            ),
        ],
    },
    {
        "ref": "S2",
        "title": "BSC Section X Annex X-1 General Glossary v115.0, government-published copy",
        "publisher": "UK Government (DESNZ consultation, Appendix 4)",
        "url": X1_GOV,
        "kind": "pdf",
        "against": "",  # filled from the bytes' hash
        # Read from the PDF itself, which has no publisher metadata: the summary page's top row.
        "stated": {
            "stated_version": "115.0 (summary page, P395 row; the running header of this "
            "consultation copy reads 'Version 114.1')",
            "stated_effective": "2023-11-02",
            "stated_status": {
                "kind": "not_applicable",
                "reason": "a government-published copy of the legal text; it states no status",
            },
        },
        "clauses": [
            _c(
                "summary page",
                "P395 06/10/2022 02/11/23 115.0",
                [f"{M} section 3 (S2: version 115.0)"],
            ),
            _c(
                '"Gate Closure"',
                '"Gate Closure": means: (i) in relation to a Settlement Period, the spot time one '
                "hour before the spot time at the start of that Settlement Period",
                [f"{M} section 2 (Gate Closure)", f"{M} section 8.1"],
            ),
            _c(
                '"Settlement Day"',
                '"Settlement Day": means the period from 00:00 hours to 24:00 hours on each day',
                [f"{M} section 2 (Settlement Day)"],
            ),
            _c(
                '"Business Day"',
                '"Business Day": means a day (other than a Saturday or a Sunday) on which banks '
                "are open in London for general interbank business in Sterling",
                [f"{M} section 2 (Working Day)", f"{M} section 5 (calendar)"],
            ),
            _c(
                '"Working Day"',
                '"Working Day": shall have the same meaning as Business Day',
                [f"{M} section 2 (Working Day)"],
            ),
        ],
    },
    {
        "ref": "S2-live",
        "title": "BSC Section X-1: General Glossary (live)",
        "publisher": "Elexon (bscdocs)",
        "url": X1_LIVE,
        "kind": "bscdocs",
        "against": (
            "a later version than the v115.0 the method read; the method marked this [U] "
            "('a later version may exist'). The four definitions it uses are quoted below from "
            "the live version and say the same"
        ),
        "clauses": [
            _c(
                '"Gate Closure"',
                '"Gate Closure": means in relation to a Settlement Period, the spot time one hour '
                "before the spot time at the start of that Settlement Period",
                [f"{M} section 3 (S2) [U]", f"{M} section 2 (Gate Closure)"],
                "resolves_unconfirmed",
            ),
            _c(
                '"Settlement Day"',
                '"Settlement Day": means the period from 00:00 hours to 24:00 hours on each day',
                [f"{M} section 3 (S2) [U]"],
                "resolves_unconfirmed",
            ),
            _c(
                '"Business Day"',
                '"Business Day": means a day (other than a Saturday or a Sunday) on which banks '
                "are open in London for general interbank business in Sterling",
                [f"{M} section 3 (S2) [U]"],
                "resolves_unconfirmed",
            ),
            _c(
                '"Working Day"',
                '"Working Day": shall have the same meaning as Business Day',
                [f"{M} section 3 (S2) [U]"],
                "resolves_unconfirmed",
            ),
        ],
    },
    {
        "ref": "BSCP602",
        "title": "BSCP602: SVA Metering System & Asset Metering System Register",
        "publisher": "Elexon (bscdocs)",
        "url": BSCP602,
        "kind": "bscdocs",
        "against": (
            "named but not read by the method (section 11.4 [U]); read on the capture date for "
            "the Event Day process only"
        ),
        "clauses": [
            _c(
                "1.1.5 Event Days",
                "This will be known as an Event Day and will be removed from the Baselining "
                "Methodology calculation (section 2.14)",
                [f"{M} section 6.2"],
            ),
            _c(
                "2.14 whole day",
                "As providing a Balancing Service can affect the site outside of the Settlement "
                "Period providing the Balancing Service the whole day is discounted from the "
                "calculation of the baseline",
                [f"{M} section 6.2"],
            ),
            _c(
                "2.14.1 timing",
                "Event Days can be submitted before the event and submissions can be updated "
                "subsequently if required (up until 30 calendar days after the event)",
                [f"{M} section 11.4 [U]"],
                "resolves_unconfirmed",
                "SVAA accepts an Event Day notification, or a change to one, up to 30 calendar "
                "days after the event, so SVAA's figure can move after a replica result is "
                "computed. Section 11 already treats that as a variance; no rule changes.",
            ),
        ],
    },
]


def fetch(url: str) -> tuple[bytes, str, int, str, datetime]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as resp:  # noqa: S310 (fixed https URLs)
        body = resp.read()
        at = datetime.now(UTC).replace(microsecond=0)
        return body, resp.geturl(), resp.status, resp.headers.get("Content-Type", ""), at


def collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def squeeze(s: str) -> str:
    """The text with all whitespace removed: the form a quote is matched in.

    The bscdocs markup splits words at glossary links ("Meter ed", "A MSID") and spaces
    punctuation ("Volume ,"), so a quote is matched with whitespace ignored, never paraphrased.
    """
    return re.sub(r"\s+", "", s)


def bscdocs_text(raw: bytes) -> tuple[str, dict[str, Any]]:
    page = raw.decode("utf-8")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if m is None:
        raise SystemExit("no embedded document in the bscdocs page")
    props = json.loads(m.group(1))["props"]["pageProps"]
    parts = []
    for b in props.get("blocks", []):
        s = b if isinstance(b, str) else json.dumps(b)
        s = re.sub(INLINE, "", s, flags=re.I)
        s = re.sub(r"<[^>]+>", " ", s)
        parts.append(collapse(html.unescape(s)))
    return "\n".join(parts) + "\n", props.get("documentVersion") or {}


def html_text(raw: bytes) -> str:
    page = raw.decode("utf-8")
    page = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    page = re.sub(r"<[^>]+>", " ", page)
    return collapse(html.unescape(page)) + "\n"


def pdf_text(raw: bytes) -> str:
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "doc.pdf"
        src.write_bytes(raw)
        out = subprocess.run(
            ["pdftotext", "-layout", str(src), "-"], capture_output=True, check=True, timeout=120
        ).stdout.decode("utf-8")
    return collapse(out) + "\n"


EXTRACTION = {
    "bscdocs": (
        "the page's embedded document (__NEXT_DATA__ props.pageProps.blocks): inline tags "
        "(u, b, i, em, strong, span, a, sub, sup, br) removed, other tags replaced by a space, "
        "HTML entities decoded, whitespace collapsed; one line per block"
    ),
    "html": (
        "script and style elements removed, every tag replaced by a space, HTML entities "
        "decoded, whitespace collapsed"
    ),
    "pdf": "pdftotext -layout (poppler), whitespace collapsed",
}


def capture(spec: dict[str, Any]) -> dict[str, Any]:
    raw, served, status, ctype, at = fetch(spec["url"])
    meta: dict[str, Any] = {}
    if spec["kind"] == "bscdocs":
        text, meta = bscdocs_text(raw)
    elif spec["kind"] == "html":
        text = html_text(raw)
    else:
        text = pdf_text(raw)
    flat = squeeze(text)
    clauses = []
    for c in spec["clauses"]:
        found = squeeze(c["quote"]) in flat
        if not found:
            raise SystemExit(f"{spec['ref']} {c['clause']}: quote not found; nothing written")
        clauses.append({**c, "found": True})
    sha_bytes = hashlib.sha256(raw).hexdigest()
    against = spec["against"]
    if spec["ref"] == "S2":
        same = sha_bytes == X1_GOV_READ
        against = (
            "byte-identical to the copy the method's author read on 2026-11-26 "
            f"(SHA-256 {X1_GOV_READ}, method section 3)"
            if same
            else f"NOT the bytes the method's author read (they hashed {X1_GOV_READ})"
        )
    eff = meta.get("effectiveDate")
    stated = {
        "stated_version": meta.get("name") or NA,
        "stated_effective": eff[:10] if eff else NA,
        "stated_status": meta.get("statusToShow") or NA,
        **spec.get("stated", {}),
    }
    return {
        "ref": spec["ref"],
        "title": spec["title"],
        "publisher": spec["publisher"],
        "url_requested": spec["url"],
        "url_served": served,
        "retrieved_at": at.isoformat().replace("+00:00", "Z"),
        "http_status": status,
        "content_type": ctype,
        "sha256_bytes": "sha256:" + sha_bytes,
        "extraction": EXTRACTION[spec["kind"]],
        "sha256_text": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
        **stated,
        "against_method": against,
        "clauses": clauses,
    }


UNCONFIRMED = [
    {
        "method_section": f"{M} section 8.6",
        "point": "Whether a Replacement Reserve Instruction counts as an Acceptance for the BL01 "
        "In Day Adjustment",
        "why_open": "BMD 3.0 section 1 names Replacement Reserve Instructions beside Bid Offer "
        "Acceptances; section 3.4.3 speaks only of Acceptances; BSC Annex S-2 was not read",
        "ask": "A person asks the BSC Service Desk (BMD 3.0 section 1.1: 'any queries on the "
        "Baselining Methodologies ... should be directed to the BSC Service Desk'), or reads "
        "Annex S-2 paragraph 7.3. Until then the dispatch declaration decides, as the method says",
    },
    {
        "method_section": f"{M} section 3 (S1 download link)",
        "point": "The BMD page serves its PDF as Baselining_Methodology_Document_v3.1.pdf "
        "while the "
        "page states version 3.0",
        "why_open": "The PDF was not read; the method reads the on-page text of 3.0",
        "ask": "A person asks Elexon whether a v3.1 exists in draft or the file name is a slip. "
        "A v3.1 that changes BL01 is followed by method v2 (method section 14.4)",
    },
    {
        "method_section": f"{M} section 4 (Asset Differencing)",
        "point": "BSC Annex S-2 paragraphs 7.1.1C and 7.3 (Net Differencing Volume, the Baselined "
        "Entity types) and BSCP503/BSCP603 (HHDA and HHDC data)",
        "why_open": "Named but not read; the replica does not replicate Asset Differencing "
        "(v1) and "
        "reads IC-14 telemetry instead of HHDA/HHDC volumes",
        "ask": "Read before a v2 adds Asset Differencing or reconciles against SVAA's volumes",
    },
]


def main(out: Path) -> int:
    record = {
        "kind": "p376_source_record",
        "version": 1,
        "method_id": "import_reduction_baseline_method",
        "method_hash": IMPORT_REDUCTION_METHOD_HASH,
        "captured_on": datetime.now(UTC).date().isoformat(),
        "captured_by": "Olly (Fable 5.2 under the owner's delegation, WP-LEDGER-04)",
        "sources": [capture(s) for s in SPECS],
        "unconfirmed": UNCONFIRMED,
    }
    P376SourceRecord.model_validate_json(json.dumps(record))
    out.write_text(json.dumps(record, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"wrote {out}: sha256:{hashlib.sha256(out.read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
