# ruff: noqa: E501 - data rows: hashes and locators are not split
"""Write ``anchors.v1.json`` from the anchor models (WP-LEDGER-04).

    PYTHONPATH=src python scripts/ledger04_write_anchors.py

Every value below was read from its authority on 2026-11-30: git (tags and commits, in the clone or
NeuraEnergy/uk), the GitHub events API (event ids, times, heads) and the FreeTSA tokens in
``src/gridq/preregistered_baselines/anchors/`` (``openssl ts -reply -text``). The file is validated by
`AnchorRecord` before it is written; the tests check every anchor that can be checked offline. A new
anchor is appended here and the file rewritten, never edited by hand.
"""

import json

from gridq.preregistered_baselines.anchors import ANCHORS_PATH, AnchorRecord


def NA(r):  # noqa: N802 - reads as the contract's NotApplicable
    return {"kind": "not_applicable", "reason": r}


def sub(what, path, sha, held="bytes"):
    return {"what": what, "path": path, "sha256": sha, "held_as": held}


COOL = (
    "method_document",
    "docs/methods/cooling_flex_baseline_method_v1.md",
    "sha256:c164f04ce7c1058f41f205c263c0bef3e34c0108c8dda1a1eb615834b6f4e95a",
)
IMP = (
    "method_document",
    "docs/methods/import_reduction_baseline_method_v1.md",
    "sha256:b16346c9f47aa5c795915f994a199c11e3911937dd293fe3b7e5c5f279f0e9a2",
)
REG = (
    "registry_file",
    "src/gridq/preregistered_baselines/registry.v1.json",
    "sha256:9285810cdda249de026f8a034a04fe8e02dea7413196ca8f306cc569feec0b48",
)
SRC = (
    "sources_record",
    "src/gridq/preregistered_baselines/p376_sources.v1.json",
    "sha256:aa6e444b407f94a9ad161d91bc8af577a731167879bb5df77e71c1bf967d3be8",
)
DOC = (
    "git show <commit>:<prefix><path> | grep -v '^Pre-registration hash:' | shasum -a 256 "
    "for a method document; git show <commit>:<prefix><path> | shasum -a 256 for a file"
)
TSA_NA = dict(token=NA("not an RFC 3161 anchor"), token_sha256=NA("not an RFC 3161 anchor"))
anchors = [
    dict(
        anchor_id="uk-tag-cooling-flex-baseline-v1",
        method="git_tag",
        covers=[sub(*COOL)],
        at="2026-11-24T15:28:32Z",
        authority="git tagger date (Neura's own clock)",
        third_party=False,
        visibility="private",
        locator="NeuraEnergy/uk refs/tags/methods/cooling-flex-baseline-v1, annotated tag object "
        "f68a11afc7af344b10816c96de015bf1059ba3cb (WP-THERM-04)",
        git_commit="ca1644fe4c189705ef564c0fdfaceb69372b8755",
        tree_prefix="",
        **TSA_NA,
        check="git for-each-ref --format='%(taggerdate:iso-strict)' refs/tags/methods/cooling-flex-baseline-v1; "
        + DOC,
    ),
    dict(
        anchor_id="uk-tag-import-reduction-baseline-v1",
        method="git_tag",
        covers=[sub(*COOL), sub(*IMP), sub(*REG)],
        at="2026-11-26T23:06:49Z",
        authority="git tagger date (Neura's own clock)",
        third_party=False,
        visibility="private",
        locator="NeuraEnergy/uk refs/tags/methods/import-reduction-baseline-v1, annotated tag object "
        "391470c06910b9e47ba059f66b66961db5f98181 (WP-LEDGER-04)",
        git_commit="4db907699b494880b397b780ee200df04da9957e",
        tree_prefix="",
        **TSA_NA,
        check="git for-each-ref --format='%(taggerdate:iso-strict)' refs/tags/methods/import-reduction-baseline-v1; "
        + DOC,
    ),
    dict(
        anchor_id="github-uk-branch-roadmap-wp-ledger04-baselines",
        method="github_event",
        covers=[sub(*COOL), sub(*IMP), sub(*REG)],
        at="2026-11-26T23:07:29Z",
        authority="GitHub (event created_at)",
        third_party=True,
        visibility="private",
        locator="GitHub event 28412519680: CreateEvent, branch roadmap/wp-ledger04-baselines, "
        "repository NeuraEnergy/uk (GET /repos/NeuraEnergy/uk/events). The branch head is "
        "4db907699b494880b397b780ee200df04da9957e and the events feed showed no later push "
        "to that branch when checked on 2026-11-30, so the branch was created at that commit",
        git_commit="4db907699b494880b397b780ee200df04da9957e",
        tree_prefix="",
        **TSA_NA,
        check="gh api repos/NeuraEnergy/uk/events (GitHub keeps events for 90 days; read with "
        "access to the private repository); then " + DOC,
    ),
    dict(
        anchor_id="github-neuramap-push-neura-gridq-c2e289f",
        method="github_event",
        covers=[sub(*COOL)],
        at="2026-11-26T22:16:04Z",
        authority="GitHub (event created_at)",
        third_party=True,
        visibility="public",
        locator="GitHub event 28602835363: PushEvent to refs/heads/neura/gridq, repository "
        "olly-pugh/neuramap (public), before 111f8a3c10eb3d9ecb077e4e68225192f723d6a7, "
        "head c2e289f1a7c799dbdef1996c5ad6d88ec43e6081",
        git_commit="c2e289f1a7c799dbdef1996c5ad6d88ec43e6081",
        tree_prefix="gridq/",
        **TSA_NA,
        check="gh api repos/olly-pugh/neuramap/events (GitHub keeps events for 90 days); then "
        + DOC,
    ),
    dict(
        anchor_id="freetsa-registry-v1",
        method="rfc3161",
        covers=[
            sub(*REG),
            sub(*COOL, held="stated_in_registry"),
            sub(*IMP, held="stated_in_registry"),
        ],
        at="2026-11-30T11:12:38Z",
        authority="FreeTSA (freetsa.org), RFC 3161 time-stamping authority",
        third_party=True,
        visibility="public",
        locator="FreeTSA token serial 0x0ADE2151, policy tsa_policy1, SHA-256 imprint of "
        "registry.v1.json; certificates anchors/freetsa_cacert.pem (CA, SHA-256 "
        "2151b61137ffa86bf664691ba67e7da0b19f98c758e3d228d5d8ebf27e044438) and "
        "anchors/freetsa_tsa.crt (SHA-256 8bfb0305bb64e2571ca507552ef3245cb1c2fee8728e0ff8689225081ea13467), "
        "as served by https://freetsa.org/files/ on 2026-11-30",
        git_commit=NA("the token signs the file's bytes, wherever they sit"),
        tree_prefix=NA("the token signs the file's bytes, wherever they sit"),
        token="registry.v1.tsr",
        token_sha256="sha256:e2a5f39c0c5eed367b9592d8f7f6011fa3f7b5d429a294bc17803be6416b92b5",
        check="openssl ts -verify -data registry.v1.json -in anchors/registry.v1.tsr -CAfile "
        "anchors/freetsa_cacert.pem -untrusted anchors/freetsa_tsa.crt; openssl ts -reply "
        "-in anchors/registry.v1.tsr -text shows the time",
    ),
    dict(
        anchor_id="freetsa-p376-sources-v1",
        method="rfc3161",
        covers=[sub(*SRC)],
        at="2026-11-30T11:23:44Z",
        authority="FreeTSA (freetsa.org), RFC 3161 time-stamping authority",
        third_party=True,
        visibility="public",
        locator="FreeTSA token serial 0x0ADE4317, policy tsa_policy1, SHA-256 imprint of "
        "p376_sources.v1.json; certificates as for freetsa-registry-v1",
        git_commit=NA("the token signs the file's bytes, wherever they sit"),
        tree_prefix=NA("the token signs the file's bytes, wherever they sit"),
        token="p376_sources.v1.tsr",
        token_sha256="sha256:600748f70fc7706311a48dd94bd1247ee6c33a3d0ca4beead81b4a96ca2478be",
        check="openssl ts -verify -data p376_sources.v1.json -in anchors/p376_sources.v1.tsr "
        "-CAfile anchors/freetsa_cacert.pem -untrusted anchors/freetsa_tsa.crt",
    ),
]
# Appended after the port landed (D-NEW-LEDGER04-8, -9): the public fork's record of the branch.
anchors.append(
    dict(
        anchor_id="github-neuramap-branch-neura-wp-ledger04-8540b27",
        method="github_event",
        covers=[sub(*COOL), sub(*IMP), sub(*REG), sub(*SRC)],
        at="2026-11-30T11:38:03Z",
        authority="GitHub (repository activity timestamp)",
        third_party=True,
        visibility="public",
        locator="GitHub repository activity 52472457524: branch_creation of "
        "refs/heads/neura/wp-ledger04, repository olly-pugh/neuramap (public), before "
        "0000000000000000000000000000000000000000, after "
        "8540b27cba092364429c7e9d9babcb8dfb98ec0d, actor olly-pugh",
        git_commit="8540b27cba092364429c7e9d9babcb8dfb98ec0d",
        tree_prefix="gridq/",
        **TSA_NA,
        check="gh api 'repos/olly-pugh/neuramap/activity?ref=refs/heads/neura/wp-ledger04'; "
        "then " + DOC,
    )
)
rec = {"kind": "preregistration_anchors", "version": 1, "anchors": anchors}
AnchorRecord.model_validate_json(json.dumps(rec))
ANCHORS_PATH.write_text(json.dumps(rec, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
print("ok")
