"""Released library versions and the source hash each one had (append only; see `identity`).

Excluded from the library hash, because it records the hash.
"""

from __future__ import annotations

from typing import Final

RELEASES: Final[dict[str, str]] = {
    "1.0.0": "sha256:f23bbb03234adfb702efbf8190ca0878e9cfbdc59879bda07a53da718dec02a3",
    # 1.0.1, a patch (integration of WP-SIZE-02 into roadmap/p1-foundations): the branch's
    # decision placeholders in the package docstrings became D176 to D179, and the version
    # constant moved. No row, bound or default changed. 1.0.0 is the branch release, unedited.
    "1.0.1": "sha256:97d71c579cbb1f62697219ee7112935c76e77444374f911b80b375e59d6e3f75",
    # 1.1.0, a minor (WP-SIZE-11): the conditional_resource family (`compute`), four added
    # constraints compiled only on a conditional overlay solve handed a declared IC-9 envelope.
    # No existing row, bound or default changed.
    "1.1.0": "sha256:3325d58ca590c0825dff26bbda4fc6ce0e47eeefd5123947d9eae65a3bfae055",
    # 1.2.0, a minor (WP-SIZE-03, D-NEW-SIZE03-5): two constraints added, commitment_stacking_hold
    # (the stacking_hold_up / stacking_hold_down kinds, subordinate to contracts, and the new
    # availability_reserve_aggregate_down row) and commitment_sale_bar (`sale_bar_mask`, read by
    # the solver's DFS price and export bound). No existing row, bound or default changed: with no
    # such descriptor on the seam every model is byte-identical to 1.1.0. Built on 1.1.0
    # (WP-SIZE-11), whose release is unedited; the branch's own pre-merge "1.1.0" was never merged
    # and is retired.
    "1.2.0": "sha256:74c5e347acc8bbfa860caa66a424b8ea443bc13db3960dff70d76096ad3308a7",
}
