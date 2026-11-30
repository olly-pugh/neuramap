"""WP-LEDGER-04 acceptance 1, by time: who other than Neura can date the registration.

Every anchor is checked offline where it can be: a git anchor against the bytes at its commit when
the commit is in this clone or a NeuraEnergy/uk clone beside it (that repository is private, so
elsewhere those anchors skip), an RFC 3161
token with ``openssl ts -verify`` when openssl is installed. GitHub events cannot be checked
offline; their commit's bytes can.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from _baseline_support import ROOT

from gridq.preregistered_baselines.anchors import (
    ANCHORS_DIR,
    AnchorRecord,
    NotPreregistered,
    TimeAnchor,
    Unanchored,
    load_anchors,
    public_bound,
    require_preregistered,
)
from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    HASH_LINE_PREFIX,
    IMPORT_REDUCTION_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_ID,
    REGISTRY_SHA256,
    load_registry,
    preregistration_hash,
    preregistration_verdict,
    registration_for,
)
from gridq.preregistered_baselines.sources import SOURCES_SHA256

ANCHORS = load_anchors()
#: The registry's earliest public third-party anchor: FreeTSA's token, serial 0x0ADE2151.
PUBLIC_BOUND = datetime(2026, 11, 30, 11, 12, 38, tzinfo=UTC)
#: The stated bound of the v1 records, backed by GitHub's event on the private repository.
STATED_BOUND = datetime(2026, 11, 27, tzinfo=UTC)


#: Where a private anchor's commit may be found on a Neura machine: a NeuraEnergy/uk clone beside
#: this repository's clone. Elsewhere the private anchors skip, with the reason.
CLONES = (ROOT, ROOT.parent.parent / "uk")


def _git(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[bytes] | None:
    if shutil.which("git") is None or not cwd.is_dir():
        return None
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False, timeout=30)


def _clone_with(commit: str) -> Path | None:
    for clone in CLONES:
        got = _git("cat-file", "-e", f"{commit}^{{commit}}", cwd=clone)
        if got is not None and got.returncode == 0:
            return clone
    return None


def _openssl() -> str:
    exe = shutil.which("openssl")
    if exe is None:
        pytest.skip("openssl is not installed: the token cannot be verified here")
    return exe


def _subject_file(path: str) -> bytes:
    return (ROOT / path).read_bytes()


def _verify(exe: str, data: bytes, token: str, work: Path) -> subprocess.CompletedProcess[str]:
    """``openssl ts -verify`` in a scratch folder: openssl reads a certificate path with a space
    in it as two paths, and this repository's path may have one."""
    (work / "data").write_bytes(data)
    for name in (token, "freetsa_cacert.pem", "freetsa_tsa.crt"):
        shutil.copyfile(ANCHORS_DIR / name, work / name)
    return subprocess.run(
        [exe, "ts", "-verify", "-data", "data", "-in", token, "-CAfile", "freetsa_cacert.pem"]
        + ["-untrusted", "freetsa_tsa.crt"],
        cwd=work,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


# --------------------------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------------------------


def test_every_anchor_says_whose_clock_and_who_can_check_it():
    kinds = {(a.method, a.third_party, a.visibility) for a in ANCHORS.anchors}
    assert ("git_tag", False, "private") in kinds
    assert ("github_event", True, "private") in kinds
    assert ("github_event", True, "public") in kinds
    assert ("rfc3161", True, "public") in kinds


def test_a_git_date_is_never_third_party():
    git = next(a for a in ANCHORS.anchors if a.method == "git_tag")
    with pytest.raises(ValueError, match="own clock"):
        TimeAnchor.model_validate_json(
            json.dumps({**git.model_dump(mode="json"), "third_party": True})
        )


def test_every_subject_names_a_file_whose_current_bytes_it_hashes():
    for a in ANCHORS.anchors:
        for s in a.covers:
            raw = _subject_file(s.path)
            got = (
                preregistration_hash(raw)
                if s.what == "method_document"
                else "sha256:" + hashlib.sha256(raw).hexdigest()
            )
            assert got == s.sha256, (a.anchor_id, s.path)


def test_hashes_held_through_the_registry_are_the_ones_it_registers():
    registered = {r.document_hash for r in load_registry().records}
    for a in ANCHORS.anchors:
        held = [s for s in a.covers if s.held_as == "stated_in_registry"]
        if held:
            assert any(s.sha256 == REGISTRY_SHA256 and s.held_as == "bytes" for s in a.covers)
            assert {s.sha256 for s in held} <= registered


# --------------------------------------------------------------------------------------------
# Each anchor, checked where it can be
# --------------------------------------------------------------------------------------------

TOKENS = [a for a in ANCHORS.anchors if a.method == "rfc3161"]
COMMITS = [a for a in ANCHORS.anchors if isinstance(a.git_commit, str)]


@pytest.mark.parametrize("anchor", TOKENS, ids=lambda a: a.anchor_id)
def test_rfc3161_token_verifies_over_the_file_and_states_the_anchor_time(anchor, tmp_path):
    exe = _openssl()
    assert isinstance(anchor.token, str)
    token = ANCHORS_DIR / anchor.token
    assert "sha256:" + hashlib.sha256(token.read_bytes()).hexdigest() == anchor.token_sha256
    (signed,) = [s for s in anchor.covers if s.held_as == "bytes"]
    done = _verify(exe, _subject_file(signed.path), anchor.token, tmp_path)
    assert "Verification: OK" in done.stdout, done.stderr
    text = subprocess.run(
        [exe, "ts", "-reply", "-in", anchor.token, "-text"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout
    stamp = re.search(r"Time stamp: (.+ GMT)", text)
    assert stamp is not None
    at = datetime.strptime(stamp.group(1), "%b %d %H:%M:%S %Y GMT").replace(tzinfo=UTC)
    assert at == anchor.at
    imprint = "".join(re.findall(r"- ((?:[0-9a-f]{2}[ -]){15}[0-9a-f]{2})", text)).replace(" ", "")
    assert "sha256:" + imprint.replace("-", "") == signed.sha256


def test_an_edited_file_fails_its_token(tmp_path):
    exe = _openssl()
    (anchor,) = [a for a in TOKENS if a.covers_hash(REGISTRY_SHA256)]
    assert isinstance(anchor.token, str)
    done = _verify(exe, _subject_file(anchor.covers[0].path) + b" ", anchor.token, tmp_path)
    assert "Verification: OK" not in done.stdout


@pytest.mark.parametrize("anchor", COMMITS, ids=lambda a: a.anchor_id)
def test_git_and_github_anchors_hold_the_subjects_at_their_commit(anchor):
    assert isinstance(anchor.git_commit, str) and isinstance(anchor.tree_prefix, str)
    clone = _clone_with(anchor.git_commit)
    if clone is None:
        pytest.skip(f"{anchor.git_commit[:7]} is in no clone here ({anchor.visibility} repo)")
    for s in anchor.covers:
        shown = _git("show", f"{anchor.git_commit}:{anchor.tree_prefix}{s.path}", cwd=clone)
        assert shown is not None and shown.returncode == 0, s.path
        got = (
            preregistration_hash(shown.stdout)
            if s.what == "method_document"
            else "sha256:" + hashlib.sha256(shown.stdout).hexdigest()
        )
        assert got == s.sha256, (anchor.anchor_id, s.path)
    committed = _git("log", "-1", "--format=%cI", anchor.git_commit, cwd=clone)
    assert committed is not None
    assert datetime.fromisoformat(committed.stdout.decode().strip()) <= anchor.at


@pytest.mark.parametrize(
    "anchor", [a for a in ANCHORS.anchors if a.method == "git_tag"], ids=lambda a: a.anchor_id
)
def test_git_tag_anchor_is_the_tagger_date(anchor):
    found = re.search(r"refs/tags/[^,\s]+", anchor.locator)
    assert found is not None
    tag = found.group(0)
    assert isinstance(anchor.git_commit, str)
    clone = _clone_with(anchor.git_commit)
    got = (
        _git("for-each-ref", "--format=%(taggerdate:iso-strict) %(*objectname)", tag, cwd=clone)
        if clone is not None
        else None
    )
    if got is None or not got.stdout.strip():
        pytest.skip(f"{tag} is in no clone here ({anchor.visibility} repo)")
    when, commit = got.stdout.decode().split()
    assert datetime.fromisoformat(when) == anchor.at
    assert commit == anchor.git_commit


# --------------------------------------------------------------------------------------------
# The bounds
# --------------------------------------------------------------------------------------------


def test_each_registration_bound_is_backed_by_a_third_party_anchor():
    """Replaces the git commit date: the stated bound must be no earlier than some third-party
    anchor holding both the document and the registry."""
    for r in load_registry().records:
        assert r.registered_no_later_than == STATED_BOUND
        bound = public_bound(ANCHORS, r.document_hash, public=False)
        assert bound <= r.registered_no_later_than, r.method_id


def test_the_public_bound_is_the_registry_token():
    for h in (COOLING_METHOD_HASH, IMPORT_REDUCTION_METHOD_HASH):
        assert public_bound(ANCHORS, h) == PUBLIC_BOUND
    cooling_doc = ANCHORS.earliest(COOLING_METHOD_HASH, public=True)
    assert cooling_doc is not None
    assert cooling_doc.at < STATED_BOUND  # the cooling text itself went public on 2026-11-26


def test_the_sources_record_is_anchored():
    a = ANCHORS.earliest(SOURCES_SHA256, public=True)
    assert a is not None and a.method == "rfc3161"


def test_an_unanchored_subject_has_no_bound():
    with pytest.raises(Unanchored):
        public_bound(ANCHORS, "sha256:" + "0" * 64)
    only_git = AnchorRecord(
        kind="preregistration_anchors",
        version=1,
        anchors=tuple(a for a in ANCHORS.anchors if not a.third_party),
    )
    with pytest.raises(Unanchored, match="third-party"):
        public_bound(only_git, COOLING_METHOD_HASH, public=False)


def test_the_hash_line_is_outside_every_anchored_document_hash():
    for a in ANCHORS.anchors:
        for s in a.covers:
            if s.what == "method_document":
                assert HASH_LINE_PREFIX.encode() in _subject_file(s.path)


# --------------------------------------------------------------------------------------------
# The gate (ADR-D10: a consumer that needs pre-registration refuses what lacks it)
# --------------------------------------------------------------------------------------------


def _verdict(record_class: str, origin: datetime):
    r = registration_for(IMPORT_REDUCTION_METHOD_ID)
    return preregistration_verdict(r, [SimpleNamespace(record_class=record_class, origin=origin)])


def test_gate_refuses_synthetic_and_not_preregistered():
    with pytest.raises(NotPreregistered, match="synthetic"):
        require_preregistered(_verdict("synthetic_fixture", PUBLIC_BOUND), ANCHORS)
    with pytest.raises(NotPreregistered, match="not_preregistered"):
        require_preregistered(_verdict("live", STATED_BOUND - timedelta(hours=1)), ANCHORS)


def test_gate_holds_live_data_to_the_public_bound_by_default():
    between = _verdict("live", STATED_BOUND + timedelta(days=1))
    assert between.status == "preregistered"
    with pytest.raises(NotPreregistered, match="stranger"):
        require_preregistered(between, ANCHORS)
    assert require_preregistered(between, ANCHORS, public=False) is between
    after = _verdict("live", PUBLIC_BOUND)
    assert require_preregistered(after, ANCHORS) is after
    assert require_preregistered(after) is after  # the shipped anchors by default
