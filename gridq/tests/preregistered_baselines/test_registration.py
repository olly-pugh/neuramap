"""WP-LEDGER-04 acceptance 1: the baseline methods are registered, in ADR-D10's form, before any
demonstrator data, and the registered cooling hash is the one WP-THERM-04 recorded.

Checked by hash (recompute, stated line, WP-THERM-04's tag), by the pinned registry bytes and
record hashes, by time (the cooling tag through git when it is available; third-party anchors in
test_anchors.py), and by data (the pre-registration verdict on a computation's inputs).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _baseline_support import ROOT

from gridq.contracts.evidence import (
    ALL_SITES,
    EvidenceType,
    SelfIssuedEvidenceRefused,
    SelfIssuerRole,
    StreamScope,
    Unverified,
    resolve_ref,
)
from gridq.contracts.thermal_flex import MeteredBasis
from gridq.preregistered_baselines import __main__ as verifier
from gridq.preregistered_baselines.registration import (
    COOLING_METHOD_HASH,
    COOLING_METHOD_ID,
    COOLING_METHOD_PATH,
    COOLING_METHOD_TAG,
    IMPORT_REDUCTION_METHOD_HASH,
    IMPORT_REDUCTION_METHOD_ID,
    IMPORT_REDUCTION_METHOD_PATH,
    IMPORT_REDUCTION_STREAMS,
    REGISTRY_PATH,
    REGISTRY_SHA256,
    BaselineRegistration,
    NotRegistered,
    RegistryTampered,
    load_registry,
    preregistration_hash,
    preregistration_verdict,
    registration_for,
    resolve_registration,
    stated_hash,
)

#: The hash WP-THERM-04 recorded (its commit ca1644f, changelog and annotated tag, 2026-11-24).
THERM04_RECORDED = "sha256:c164f04ce7c1058f41f205c263c0bef3e34c0108c8dda1a1eb615834b6f4e95a"
#: The v1 records' content hashes. Appending a record leaves these; editing one breaks them.
RECORD_HASHES = {
    COOLING_METHOD_ID: "sha256:ff877c1da23d4a524a62d013a24082114638cc43e346782b7a90577540cab443",
    IMPORT_REDUCTION_METHOD_ID: (
        "sha256:ab803856c87f97de0ed5529e95242198220a7b74a74ee7fa4faf61b26f088868"
    ),
}
BOUND = datetime(2026, 11, 27, tzinfo=UTC)


def _git(*args: str) -> str | None:
    if shutil.which("git") is None:
        return None
    done = subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False, timeout=30
    )
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


# --------------------------------------------------------------------------------------------
# By hash
# --------------------------------------------------------------------------------------------


def test_cooling_method_recomputes_to_the_hash_wp_therm_04_recorded():
    data = (ROOT / COOLING_METHOD_PATH).read_bytes()
    assert preregistration_hash(data) == COOLING_METHOD_HASH == THERM04_RECORDED
    assert stated_hash(data) == THERM04_RECORDED
    assert registration_for(COOLING_METHOD_ID).document_hash == THERM04_RECORDED


def test_cooling_tag_message_states_the_registered_hash():
    message = _git("tag", "-l", "--format=%(contents)", COOLING_METHOD_TAG)
    if message is None:
        pytest.skip("the WP-THERM-04 tag is not in this clone")
    assert THERM04_RECORDED in message
    path_at_tag = _git("show", f"{COOLING_METHOD_TAG}:{COOLING_METHOD_PATH}")
    assert path_at_tag is not None
    assert preregistration_hash((path_at_tag + "\n").encode()) == THERM04_RECORDED


def test_import_reduction_method_recomputes_to_its_registered_hash():
    data = (ROOT / IMPORT_REDUCTION_METHOD_PATH).read_bytes()
    assert preregistration_hash(data) == IMPORT_REDUCTION_METHOD_HASH == stated_hash(data)
    assert registration_for(IMPORT_REDUCTION_METHOD_ID).document_hash == (
        IMPORT_REDUCTION_METHOD_HASH
    )


def test_hash_rule_is_the_grep_v_rule():
    text = b"a\nPre-registration hash: sha256:x\nb\n"
    assert preregistration_hash(text) == "sha256:" + hashlib.sha256(b"a\nb\n").hexdigest()
    with pytest.raises(ValueError, match="exactly one line"):
        stated_hash(b"no hash line\n")


def test_the_verifier_passes_on_this_repository():
    assert verifier.verify(ROOT) == []


# --------------------------------------------------------------------------------------------
# The registry: pinned, append-only, ADR-D10 option b
# --------------------------------------------------------------------------------------------


def test_registry_bytes_match_the_pin():
    raw = REGISTRY_PATH.read_bytes()
    assert "sha256:" + hashlib.sha256(raw).hexdigest() == REGISTRY_SHA256
    assert [r.method_id for r in load_registry().records] == [
        COOLING_METHOD_ID,
        IMPORT_REDUCTION_METHOD_ID,
    ]


def test_an_edited_registry_is_refused(tmp_path):
    raw = REGISTRY_PATH.read_bytes().replace(b"2026-11-26", b"2026-11-25", 1)
    edited = tmp_path / "registry.v1.json"
    edited.write_bytes(raw)
    with pytest.raises(RegistryTampered):
        load_registry(edited)


def test_v1_record_hashes_are_pinned():
    for method_id, expected in RECORD_HASHES.items():
        assert registration_for(method_id).content_hash() == expected


def test_records_are_adr_d10_option_b_one_per_stream_at_all_sites():
    for r in load_registry().records:
        assert r.decision == "ADR-D10 option b"
        assert [o.scope.stream for o in r.evidence] == sorted(IMPORT_REDUCTION_STREAMS)
        for o in r.evidence:
            assert o.evidence_type is EvidenceType.BASELINE_METHOD
            assert o.issuer.role is SelfIssuerRole.NEURA_SELF_ISSUED
            assert isinstance(o.verification, Unverified)
            assert isinstance(o.scope, StreamScope) and o.scope.site_id == ALL_SITES
            assert o.contract_version == "1.2.0" and o.record_class == "registered"


def test_a_record_that_verifies_itself_or_drops_a_field_is_refused():
    r = registration_for(IMPORT_REDUCTION_METHOD_ID)
    data = r.model_dump(mode="json")
    data["evidence"][0]["document_hash"] = COOLING_METHOD_HASH
    with pytest.raises(ValueError, match="document hash"):
        BaselineRegistration.model_validate_json(_json(data))
    data = r.model_dump(mode="json")
    data["evidence"] = list(reversed(data["evidence"]))
    with pytest.raises(ValueError, match="ordered by stream"):
        BaselineRegistration.model_validate_json(_json(data))


def _json(data: object) -> str:
    return json.dumps(data)


def test_consumers_admit_the_record_only_as_a_baseline_method():
    r = registration_for(COOLING_METHOD_ID)
    ref = r.ref("LOCAL_FLEX_PICLO")
    assert resolve_registration(ref, r.evidence).scope.stream == "LOCAL_FLEX_PICLO"
    with pytest.raises(SelfIssuedEvidenceRefused):
        resolve_ref(ref, r.evidence)
    with pytest.raises(NotRegistered):
        r.ref("CAPACITY_MARKET")


def test_an_ic11_metered_basis_cites_the_registration_by_hash():
    ref = registration_for(COOLING_METHOD_ID).ref("DFS")
    basis = MeteredBasis(
        kind="metered",
        meter_evidence=(ref,),
        baseline_method=ref,
        observed_from=datetime(2027, 1, 1, tzinfo=UTC),
        observed_until=datetime(2027, 2, 1, tzinfo=UTC),
        n_events=1,
    )
    assert basis.baseline_method.evidence_hash == ref.evidence_hash


# --------------------------------------------------------------------------------------------
# By time
# --------------------------------------------------------------------------------------------


def test_bound_is_after_the_cooling_tag_and_is_the_stated_bound():
    for r in load_registry().records:
        assert r.registered_no_later_than == BOUND
        assert all(o.issued_on <= BOUND.date() for o in r.evidence)
    tagged = _git(
        "for-each-ref", "--format=%(taggerdate:iso-strict)", f"refs/tags/{COOLING_METHOD_TAG}"
    )
    if tagged is None:
        pytest.skip("the WP-THERM-04 tag is not in this clone")
    assert datetime.fromisoformat(tagged) <= BOUND


# The commit that adds the registry to a clone is not a time anchor: a port or a rebase gives it
# a later date (the fork's port is 2026-11-30, after the bound), and a git date is the author's
# own clock anyway. The bound is checked against third-party anchors in test_anchors.py:
# test_each_registration_bound_is_backed_by_a_third_party_anchor (D-NEW-LEDGER04-13).


# --------------------------------------------------------------------------------------------
# By data: the verdict. The stand-ins below are not records: only the two fields the verdict
# reads, so no live-class record is built anywhere in the tests.
# --------------------------------------------------------------------------------------------


def _stand_in(record_class: str, origin: datetime) -> SimpleNamespace:
    return SimpleNamespace(record_class=record_class, origin=origin)


def test_verdict_on_data_before_after_and_synthetic():
    r = registration_for(IMPORT_REDUCTION_METHOD_ID)
    before = preregistration_verdict(r, [_stand_in("live", BOUND - timedelta(minutes=30))])
    after = preregistration_verdict(r, [_stand_in("live", BOUND), _stand_in("live", BOUND)])
    synthetic = preregistration_verdict(r, [_stand_in("synthetic_fixture", BOUND)])
    assert before.status == "not_preregistered"
    assert after.status == "preregistered"
    assert synthetic.status == "synthetic"
    assert before.registration_hash == r.content_hash() == after.registration_hash
    with pytest.raises(ValueError, match="never both"):
        preregistration_verdict(
            r, [_stand_in("live", BOUND), _stand_in("synthetic_fixture", BOUND)]
        )
