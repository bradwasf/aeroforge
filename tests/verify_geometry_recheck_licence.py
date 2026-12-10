"""Re-check of the licence-tooling changes for the ``cad`` extra (independent verifier).

Expectations (fixed before running; validation/reports/geometry-verification.md §9.1):

* E15: ``accepted-with-conditions`` requires ``bundled``, non-blank ``conditions``,
  ``pinned = true`` and exact versions. Any other installed version of a pinned package is
  an unacknowledged needs-review, so the audit fails, and nothing in the policy can bypass
  the pin.
* E16: a review is evidence about specific files. The pin must not accept a different wheel
  (another platform) of the same version whose bundled libraries were never reviewed.
  The cadquery-ocp 8.0.1.1.0 wheels in uv.lock were listed from their zip central
  directories (HTTP range requests, 2026-12-10):
  - manylinux_2_28_x86_64 bundles libgomp (GCC runtime), libjasper, libfontconfig,
    libuuid, libbz2, FreeImage 3.17.0, LibRaw 0.19 and OpenEXR 2.2 (IlmImf), and no libc++;
  - win_amd64 bundles msvcp140.dll and vcomp140.dll (Microsoft Visual C++ runtime);
  - none of these is in the reviewed macOS arm64 ``bundled`` expression.
* E17: the BSD fingerprint change fixes vtk without losing any other correctly detected
  text.
* E18: LGPL-2.0-or-later is allowed. OCCT-exception-1.0 is an allowed exception that only
  adds permissions. FTL, IJG, libtiff and libpng-2.0 are on the review list.
* E19: the notices show vtk as BSD-3-Clause and carry the conditions note.
"""

from __future__ import annotations

import importlib.metadata as im
from pathlib import Path

import license_audit as la
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def policy() -> la.Policy:
    return la.Policy.load(ROOT / "licenses" / "policy.toml")


_BASE = {
    "ecosystem": "python",
    "name": "Some_Pkg",
    "evidence": "read LICENSE",
    "expression": "Apache-2.0",
}
_COND = {
    **_BASE,
    "versions": ["1.0"],
    "status": la.ACCEPTED_WITH_CONDITIONS,
    "bundled": "MIT AND (LGPL-2.1-only OR CDDL-1.0)",
    "conditions": ["ship notices"],
    "pinned": True,
}


def _policy(policy: la.Policy, *entries: dict) -> la.Policy:
    raw = dict(policy.raw)
    raw["override"] = list(entries)
    return la.Policy.from_dict(raw)


# ------------------------------------------------------------------------------- E15
@pytest.mark.parametrize(
    "change",
    [
        {"bundled": ""},
        {"conditions": []},
        {"pinned": False},
        {"versions": ["*"]},
        {"status": "accepted"},
    ],
    ids=["no-bundled", "no-conditions", "not-pinned", "wildcard", "unknown-status"],
)
def test_e15_loader_rejects_incomplete_conditional_override(policy, change):
    with pytest.raises(ValueError):
        _policy(policy, {**_COND, **change})


def test_e15_other_version_fails_the_audit(policy):
    p = _policy(policy, _COND)
    v = la.judge("python", "some-pkg", "1.0.1", la.Detection("Apache-2.0", "metadata", []), p, True)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged
    report = {
        "packages": [
            {"name": "some-pkg", "status": v.status, "acknowledged": False, "distributed": True}
        ]
    }
    assert la.failures(report, strict=False)


def test_e15_cddl_is_not_elected_and_review_ids_are_accepted_only_inside_the_override(policy):
    v = la.judge(
        "python",
        "some-pkg",
        "1.0",
        la.Detection("Apache-2.0", "metadata", []),
        _policy(policy, _COND),
        True,
    )
    assert v.status == la.ACCEPTED_WITH_CONDITIONS and "CDDL" not in v.elected
    # IJG is on the review list: a package declaring it, without an override, is not accepted
    v2 = la.judge("python", "other", "1.0", la.Detection("IJG", "metadata", []), policy, True)
    assert v2.status == la.NEEDS_REVIEW and not v2.acknowledged


@pytest.mark.xfail(
    strict=True,
    reason="defect RC5 (minor): Policy.from_dict accepts conditions = [''] (or whitespace) for "
    "accepted-with-conditions (scripts/license_audit.py:290 checks only truthiness of the list)",
)
def test_rc5_blank_condition_is_rejected(policy):
    with pytest.raises(ValueError):
        _policy(policy, {**_COND, "conditions": ["  "]})


@pytest.mark.xfail(
    strict=True,
    reason="defect RC5 (minor): a second override for the same package with versions = ['*'] "
    "silently bypasses the pin — find_pinned_elsewhere returns None whenever any override "
    "matches (scripts/license_audit.py:409), so an unreviewed 2.0 passes",
)
def test_rc5_wildcard_override_cannot_bypass_a_pin(policy):
    p = _policy(policy, _COND, {**_BASE, "versions": ["*"]})
    v = la.judge("python", "some-pkg", "2.0", la.Detection("Apache-2.0", "metadata", []), p, True)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged


# ------------------------------------------------------------------------------- E16
@pytest.mark.xfail(
    strict=True,
    reason="defect RC6 (moderate, licence evidence): the cadquery-ocp review is pinned by "
    "VERSION only, but its evidence is the macOS arm64 wheel; the manylinux and win_amd64 "
    "wheels of 8.0.1.1.0 in uv.lock bundle libraries outside the reviewed `bundled` expression "
    "(libgomp, jasper, fontconfig, libuuid, bzip2, FreeImage 3.17.0, LibRaw 0.19; "
    "msvcp140/vcomp140) and the audit accepts them on those platforms (D-018: Windows, macOS, "
    "Linux supported)",
)
def test_rc6_conditional_review_does_not_cover_an_unreviewed_platform_wheel(policy, tmp_path):
    di = tmp_path / "cadquery_ocp-8.0.1.1.0.dist-info"
    di.mkdir()
    (di / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: cadquery-ocp\nVersion: 8.0.1.1.0\nLicense: Apache-2.0\n"
        "Classifier: License :: OSI Approved :: Apache Software License\n"
    )
    (di / "WHEEL").write_text(
        "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp313-cp313-manylinux_2_28_x86_64\n"
    )
    dist = im.PathDistribution(di)
    report = la.audit_environment(policy, ROOT, distributions=[dist])
    pkg = next(p for p in report["packages"] if p["name"] == "cadquery-ocp")
    assert pkg["status"] == la.NEEDS_REVIEW and not pkg["acknowledged"]


# ------------------------------------------------------------------------------- E17
BSD3_C_COMMENT = """/*
 * Copyright (c) 1999 Example University
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * * Redistributions of source code must retain the above copyright notice,
 *   this list of conditions and the following disclaimer.
 * * Redistributions in binary form must reproduce the above copyright
 *   notice, this list of conditions and the following disclaimer in the
 *   documentation and/or other materials provided with the distribution.
 * * Neither the name of the University nor the
 * names of its contributors may be used to endorse or promote products
 * derived from this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.
 */
"""


@pytest.mark.xfail(
    strict=True,
    reason="defect RC7 (nit, regression of the BSD fingerprint fix): a BSD-3-Clause text "
    "wrapped in C comment markers ('promote products * derived') is no longer recognised; "
    "installed instance: numpy 2.5.5 licenses/numpy/ma/LICENSE (BSD-3-Clause → unrecognised). "
    "No audit outcome changes (numpy declares License-Expression)",
)
def test_rc7_bsd3_in_c_comment_still_recognised():
    assert la.fingerprint(BSD3_C_COMMENT) == {"BSD-3-Clause"}


def test_e17_author_variant_third_clause_reads_bsd3():
    # jsonpointer 3.12 licenses/LICENSE.txt clause 3 wording (old fingerprint: BSD-2-Clause)
    text = (
        "Redistribution and use in source and binary forms, with or without modification, are "
        "permitted provided that the following conditions are met: 1. Redistributions of source "
        "code must retain the above copyright notice. 2. Redistributions in binary form must "
        "reproduce the above copyright notice. 3. The name of the author may not be used to "
        "endorse or promote products derived from this software without specific prior written "
        "permission. THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS''."
    )
    assert la.fingerprint(text) == {"BSD-3-Clause"}


# ------------------------------------------------------------------------------- E18/E19
def test_e18_policy_lists(policy):
    raw = policy.raw
    allowed = {
        i for cat in raw["allowed"].values() if isinstance(cat, dict) for i in cat.get("ids", [])
    }
    assert "LGPL-2.0-or-later" in allowed
    assert "OCCT-exception-1.0" in raw["allowed"]["exceptions"]["ids"]
    review = set(raw["review"]["ids"])
    assert {"FTL", "IJG", "libtiff", "libpng-2.0"} <= review
    # a GPL-incompatible option inside the bundles is never what gets elected
    ovs = {o.name: o for o in policy.overrides}
    for name, bad in (("cadquery-ocp", ("FreeImage", "CDDL")), ("vtk", ("GL2PS",))):
        elected = policy.evaluate(la.parse_spdx(ovs[name].bundled)).elected.render()
        assert not any(b in elected for b in bad), (name, elected)


def test_e19_notices_show_vtk_bsd3_and_the_conditions_note():
    text = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    vtk_row = next(line for line in text.splitlines() if line.startswith("| vtk | 9.6.2 |"))
    assert "`BSD-3-Clause`" in vtk_row and "accepted-with-conditions" in vtk_row
    assert "Status `accepted-with-conditions`" in text and "cadquery-ocp 8.0.1.1.0" in text
