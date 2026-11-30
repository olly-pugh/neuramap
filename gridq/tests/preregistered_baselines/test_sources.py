"""WP-LEDGER-04, P376: the BL01 replica's sources, fetched, hashed and checked clause by clause.

The record was captured from Elexon's and the Government's public pages by
``scripts/ledger04_capture_sources.py`` (network). These tests read it offline: the pin, the
agreement with what the frozen method document says it read, a clause check behind every [S1]
citation, and every [U] point either settled by a quoted clause or still listed as open.
"""

from __future__ import annotations

import json
import re

import pytest
from _baseline_support import ROOT

from gridq.preregistered_baselines.registration import (
    IMPORT_REDUCTION_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_PATH,
)
from gridq.preregistered_baselines.sources import (
    SOURCES_PATH,
    P376SourceRecord,
    SourcesTampered,
    load_sources,
)

RECORD = load_sources()
METHOD = (ROOT / IMPORT_REDUCTION_METHOD_PATH).read_text(encoding="utf-8")


def _clause_for(section: str) -> bool:
    ids = RECORD.clause_ids("S1")
    return any(
        i == section or i.startswith(f"{section} ") or i.startswith(f"{section}(") for i in ids
    )


def test_the_record_matches_its_pin_and_an_edit_is_refused(tmp_path):
    assert RECORD.method_hash == IMPORT_REDUCTION_METHOD_HASH
    edited = tmp_path / SOURCES_PATH.name
    edited.write_bytes(SOURCES_PATH.read_bytes().replace(b'"found": true', b'"found": false', 1))
    with pytest.raises(SourcesTampered):
        load_sources(edited)


def test_a_quote_not_found_is_not_a_check():
    data = json.loads(SOURCES_PATH.read_bytes())
    data["sources"][0]["clauses"][0]["found"] = False
    with pytest.raises(ValueError, match="not a check"):
        P376SourceRecord.model_validate_json(json.dumps(data))


def test_every_source_was_fetched_on_the_capture_day_and_hashed():
    for s in RECORD.sources:
        assert s.retrieved_at.date() == RECORD.captured_on
        assert s.url_requested.startswith("https://")
        assert s.sha256_bytes != s.sha256_text


def test_bmd_is_the_version_the_method_read():
    bmd = RECORD.capture("S1")
    assert (bmd.stated_version, str(bmd.stated_effective), bmd.stated_status) == (
        "3.0",
        "2024-11-07",
        "LIVE",
    )
    assert "Version 3.0, effective 7 November 2024, status LIVE" in METHOD
    title = next(c for c in bmd.clauses if c.clause == "title")
    assert "Version 3.0" in title.quote


def test_annex_x1_copy_is_byte_identical_to_the_one_the_method_hashed():
    stated = re.search(r"PDF SHA-256 `([0-9a-f]{64})`", METHOD)
    assert stated is not None
    x1 = RECORD.capture("S2")
    assert x1.sha256_bytes == "sha256:" + stated.group(1)
    assert x1.against_method.startswith("byte-identical")


def test_every_s1_section_the_method_cites_has_a_quoted_clause():
    cited = set(re.findall(r"\[S1\] section (\d+(?:\.\d+)*)", METHOD.replace("\n", " ")))
    assert cited >= {"3.4.1", "3.4.2", "3.4.3", "3.4.4"}
    missing = sorted(s for s in cited if not _clause_for(s))
    assert not missing


def test_every_s1_row_of_the_parameter_register_has_a_quoted_clause():
    register = METHOD.split("## 12. Parameter register", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in register.splitlines() if "[S1]" in line]
    assert len(rows) == 4
    for row in rows:
        basis = row.rstrip(" |").rsplit("|", 1)[1]
        refs = re.findall(r"Table \d|\d+(?:\.\d+)+", basis.split("[S2]")[0])
        assert refs, row
        for ref in refs:
            if ref.startswith("Table"):
                assert any(ref in i for i in RECORD.clause_ids("S1")), row
            else:
                assert _clause_for(ref), row


def test_every_unconfirmed_point_is_settled_by_a_quote_or_still_open():
    """The method's [U] lines: section 3 (S2, a later Annex X-1), section 8.6 (Replacement
    Reserve), section 11.4 (BSCP602). The method is frozen, so its [U] markers stay; this record
    says which of them a later reading settled."""
    u_lines = [line for line in METHOD.splitlines() if "[U]" in line and "Unconfirmed:" not in line]
    assert len(u_lines) == 3
    settled = {
        s
        for src in RECORD.sources
        for c in src.clauses
        if c.reading == "resolves_unconfirmed"
        for s in c.supports
    }
    still_open = {u.method_section for u in RECORD.unconfirmed}
    for section in ("section 3 (S2) [U]", "section 11.4 [U]"):
        assert f"import_reduction_baseline_method_v1 {section}" in settled
    assert "import_reduction_baseline_method_v1 section 8.6" in still_open
    assert not any("8.6" in s for s in settled)  # nothing claims to settle it


def test_the_live_glossary_says_what_the_read_copy_said():
    read = {c.clause: c.quote for c in RECORD.capture("S2").clauses}
    live = {c.clause: c.quote for c in RECORD.capture("S2-live").clauses}
    for term in ('"Settlement Day"', '"Business Day"', '"Working Day"'):
        assert read[term] == live[term]
    # Gate Closure differs only in the ": (i)" list marker the older text carried.
    assert read['"Gate Closure"'].replace(": (i)", "") == live['"Gate Closure"']


def test_the_table_2_discrepancy_is_recorded_not_resolved():
    (c,) = [c for c in RECORD.capture("S1").clauses if c.reading == "discrepancy_recorded"]
    assert "six to 10" in c.quote
    assert "five to nine" in METHOD.replace("\n", " ")


def test_p376_is_the_implemented_modification():
    quotes = " ".join(c.quote for c in RECORD.capture("P376").clauses)
    assert "Implementation Date of 23 February 2023" in quotes
