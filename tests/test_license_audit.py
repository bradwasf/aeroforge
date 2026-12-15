"""Unit tests for the licence audit engine (scripts/license_audit.py).

These tests exercise SPDX parsing, metadata → SPDX mapping, policy evaluation and the
consistency between licenses/policy.toml and deny.toml. They do not depend on what is
installed in the environment.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import license_audit as la
import pytest

ROOT = Path(__file__).resolve().parent.parent

MIT_TEXT = """MIT License

Copyright (c) 2024 Example Author

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.
"""

BSD3_TEXT = """Copyright (c) 2024, Example
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice.
2. Redistributions in binary form must reproduce the above copyright notice.
3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.
"""

BSD2_TEXT = """Copyright (c) 2024, Example

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice.
2. Redistributions in binary form must reproduce the above copyright notice.
"""


@pytest.fixture(scope="module")
def policy() -> la.Policy:
    return la.Policy.load(ROOT / "licenses" / "policy.toml")


def info(**kw: object) -> la.DistInfo:
    base: dict[str, object] = {"name": "pkg", "version": "1.0"}
    base.update(kw)
    return la.DistInfo(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "rendered"),
    [
        ("MIT", "MIT"),
        ("MIT OR Apache-2.0", "MIT OR Apache-2.0"),
        ("mit or apache-2.0", "mit OR apache-2.0"),
        ("MIT/Apache-2.0", "MIT OR Apache-2.0"),
        ("(MIT OR Apache-2.0) AND Unicode-3.0", "(MIT OR Apache-2.0) AND Unicode-3.0"),
        ("MIT OR Apache-2.0 AND BSD-3-Clause", "MIT OR (Apache-2.0 AND BSD-3-Clause)"),
        ("Apache-2.0 WITH LLVM-exception OR MIT", "Apache-2.0 WITH LLVM-exception OR MIT"),
        ("LicenseRef-Foo-1", "LicenseRef-Foo-1"),
    ],
)
def test_parse_and_render(text: str, rendered: str) -> None:
    assert la.parse_spdx(text).render() == rendered


@pytest.mark.parametrize(
    "bad", ["", "MIT OR", "(MIT", "MIT)", "AND MIT", "MIT WITH", "MIT License"]
)
def test_parse_rejects_malformed(bad: str) -> None:
    with pytest.raises(la.SpdxParseError):
        la.parse_spdx(bad)


def test_canonicalisation_of_deprecated_and_case_variants(policy: la.Policy) -> None:
    def canon(s: str) -> str:
        return policy.canonicalize(la.parse_spdx(s)).render()

    assert canon("GPL-2.0") == "GPL-2.0-only"
    assert canon("GPL-2.0+") == "GPL-2.0-or-later"
    assert canon("LGPL-3.0+") == "LGPL-3.0-or-later"
    assert canon("mit OR apache-2.0") == "MIT OR Apache-2.0"
    assert canon("apache-2.0 with llvm-exception") == "Apache-2.0 WITH LLVM-exception"


# --------------------------------------------------------------------------- policy


def test_or_elects_by_preference(policy: la.Policy) -> None:
    ev = policy.evaluate(la.parse_spdx("Apache-2.0 OR MIT"))
    assert ev.status == la.ALLOWED
    assert ev.elected.render() == "MIT"


def test_or_prefers_allowed_over_denied(policy: la.Policy) -> None:
    ev = policy.evaluate(la.parse_spdx("GPL-2.0-only OR LGPL-2.1-or-later"))
    assert ev.status == la.ALLOWED
    assert ev.elected.render() == "LGPL-2.1-or-later"


def test_and_requires_all(policy: la.Policy) -> None:
    ev = policy.evaluate(la.parse_spdx("MIT AND GPL-2.0-only"))
    assert ev.status == la.DENIED
    assert ev.linking_only


def test_noncommercial_wildcard_is_absolute_denial(policy: la.Policy) -> None:
    ev = policy.evaluate(la.parse_spdx("MIT AND CC-BY-NC-4.0"))
    assert ev.status == la.DENIED
    assert not ev.linking_only


def test_unknown_and_review_and_exceptions(policy: la.Policy) -> None:
    assert policy.evaluate(la.parse_spdx("LicenseRef-Whatever")).status == la.UNKNOWN
    assert policy.evaluate(la.parse_spdx("AGPL-3.0-only")).status == la.REVIEW
    assert policy.evaluate(la.parse_spdx("Apache-2.0 WITH LLVM-exception")).status == la.ALLOWED
    assert policy.evaluate(la.parse_spdx("MIT WITH Made-Up-exception")).status == la.UNKNOWN


def test_gpl3_family_allowed(policy: la.Policy) -> None:
    for lic in (
        "GPL-3.0-or-later",
        "GPL-3.0-only",
        "GPL-2.0-or-later",
        "LGPL-2.1-or-later",
        "MPL-2.0",
    ):
        assert policy.evaluate(la.parse_spdx(lic)).status == la.ALLOWED, lic


# --------------------------------------------------------------------------- detection


def test_fingerprints() -> None:
    assert la.fingerprint(MIT_TEXT) == {"MIT"}
    assert la.fingerprint(BSD3_TEXT) == {"BSD-3-Clause"}
    assert la.fingerprint(BSD2_TEXT) == {"BSD-2-Clause"}
    # A bundle of several licences is too long to be identified as one licence.
    assert la.fingerprint(BSD3_TEXT + "\n" + MIT_TEXT * 3) == set()


def test_license_expression_is_authoritative(policy: la.Policy) -> None:
    det = la.detect(
        info(
            license_expression="MIT",
            classifiers=["License :: OSI Approved :: Apache Software License"],
        ),
        policy,
    )
    assert det.expression == "MIT"
    assert det.problem is None
    assert any("disagree" in e for e in det.evidence)


def test_classifier_family_narrowed_by_file(policy: la.Policy) -> None:
    det = la.detect(
        info(
            classifiers=["License :: OSI Approved :: BSD License"],
            license_files={"licenses/LICENSE": BSD3_TEXT},
        ),
        policy,
    )
    assert det.expression == "BSD-3-Clause"


def test_classifier_family_without_file_is_ambiguous(policy: la.Policy) -> None:
    det = la.detect(info(classifiers=["License :: OSI Approved :: BSD License"]), policy)
    assert det.expression is None
    assert det.problem and "ambiguous" in det.problem


def test_gplv3_classifier_does_not_guess_only_vs_or_later(policy: la.Policy) -> None:
    det = la.detect(
        info(classifiers=["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"]),
        policy,
    )
    assert det.expression is None


def test_field_and_classifier_agree(policy: la.Policy) -> None:
    det = la.detect(
        info(
            license_field="BSD 3-Clause License",
            classifiers=["License :: OSI Approved :: BSD License"],
        ),
        policy,
    )
    assert det.expression == "BSD-3-Clause"


def test_field_and_classifier_conflict(policy: la.Policy) -> None:
    det = la.detect(
        info(
            license_field="MIT", classifiers=["License :: OSI Approved :: Apache Software License"]
        ),
        policy,
    )
    assert det.expression is None
    assert det.problem and "conflict" in det.problem


def test_licence_file_contradicting_metadata(policy: la.Policy) -> None:
    det = la.detect(info(license_field="MIT", license_files={"LICENSE": BSD3_TEXT}), policy)
    assert det.expression is None
    assert det.problem and "contradict" in det.problem


def test_spdx_in_license_field(policy: la.Policy) -> None:
    det = la.detect(info(license_field="MPL-2.0 AND MIT"), policy)
    assert det.expression == "MPL-2.0 AND MIT"


def test_no_information(policy: la.Policy) -> None:
    det = la.detect(info(license_field="UNKNOWN"), policy)
    assert det.expression is None and det.problem


def test_licence_file_only(policy: la.Policy) -> None:
    det = la.detect(info(license_files={"LICENSE": MIT_TEXT}), policy)
    assert det.expression == "MIT"


# --------------------------------------------------------------------------- verdicts


def _judge(policy: la.Policy, expr: str, distributed: bool, name: str = "pkg") -> la.Verdict:
    det = la.Detection(expr, "test", [])
    return la.judge("python", name, "1.0", det, policy, distributed)


def test_gpl2_only_tooling_passes_but_distributed_fails(policy: la.Policy) -> None:
    assert _judge(policy, "GPL-2.0-only", distributed=False).status == la.PASS
    assert _judge(policy, "GPL-2.0-only", distributed=True).status == la.VIOLATION


def test_proprietary_fails_in_every_scope(policy: la.Policy) -> None:
    det = la.detect(info(classifiers=["License :: Other/Proprietary License"]), policy)
    assert det.expression == "LicenseRef-Proprietary"
    for distributed in (False, True):
        v = la.judge("python", "pkg", "1.0", det, policy, distributed)
        assert v.status == la.VIOLATION


def test_review_list_needs_review_only_when_distributed(policy: la.Policy) -> None:
    assert _judge(policy, "AGPL-3.0-or-later", distributed=False).status == la.PASS
    assert _judge(policy, "AGPL-3.0-or-later", distributed=True).status == la.NEEDS_REVIEW


def test_unknown_detection_needs_review(policy: la.Policy) -> None:
    det = la.Detection(None, "metadata", ["x"], problem="ambiguous")
    v = la.judge("python", "pkg", "1.0", det, policy, distributed=False)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged


def _policy_with(policy: la.Policy, **override: object) -> la.Policy:
    raw = dict(policy.raw)
    entry = {
        "ecosystem": "python",
        "name": "Some_Pkg",
        "versions": ["1.0"],
        "evidence": "read LICENSE in some_pkg-1.0.dist-info",
    }
    entry.update(override)
    raw["override"] = [entry]
    return la.Policy.from_dict(raw)


def test_override_fills_gap_and_name_normalisation(policy: la.Policy) -> None:
    p = _policy_with(policy, expression="BSD-3-Clause")
    det = la.Detection(None, "metadata", [], problem="ambiguous")
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.PASS and v.expression == "BSD-3-Clause"
    # A different version is not covered by the evidence.
    v2 = la.judge("python", "some-pkg", "2.0", det, p, distributed=True)
    assert v2.status == la.NEEDS_REVIEW


def test_override_conflicting_with_metadata_needs_review(policy: la.Policy) -> None:
    p = _policy_with(policy, expression="BSD-3-Clause")
    det = la.Detection("MIT", "License-Expression", [])
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.NEEDS_REVIEW


def test_override_aggregate_for_gpl2_only(policy: la.Policy) -> None:
    p = _policy_with(policy, expression="GPL-2.0-only", aggregate=True)
    det = la.Detection(None, "metadata", [], problem="x")
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.ACCEPTED and v.aggregate


def test_override_acknowledged_needs_review_and_strict(policy: la.Policy) -> None:
    p = _policy_with(policy, expression="MIT", status="needs-review")
    det = la.Detection(None, "metadata", [], problem="x")
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.NEEDS_REVIEW and v.acknowledged
    report = {
        "packages": [
            {"name": "some-pkg", "status": v.status, "acknowledged": True, "distributed": True}
        ]
    }
    assert la.failures(report, strict=False) == []
    assert len(la.failures(report, strict=True)) == 1


def test_bundling_needs_review_blocks_only_strict_release_audits(policy: la.Policy) -> None:
    # Bundling review rule: matplotlib was accepted for pip installation, while its
    # redistribution inside a desktop/installer bundle is needs-review.
    report = {
        "packages": [
            {"name": "some-pkg", "status": la.ACCEPTED, "distributed": True,
             "bundle_review": True},
            {"name": "tool-pkg", "status": la.PASS, "distributed": False,
             "bundle_review": True},
        ]
    }
    assert la.failures(report, strict=False) == []
    assert [p["name"] for p in la.failures(report, strict=True)] == ["some-pkg"]
    # matplotlib's bundling review was resolved on 2026-12-11 (issue #60): its unlicensed AFM
    # metrics are kept out of bundles by `bundle_exclude` instead (tests/test_bundle_exclusions.py)
    real = la.Policy.load(la.DEFAULT_POLICY)
    (ov,) = [o for o in real.overrides if o.name == "matplotlib"]
    assert ov.accepted and ov.bundling == "" and ov.bundle_exclude


def test_override_requires_evidence(policy: la.Policy) -> None:
    with pytest.raises(ValueError, match="evidence"):
        _policy_with(policy, expression="MIT", evidence="  ")


def test_scope_classification() -> None:
    assert la.is_distributed(["runtime"])
    assert la.is_distributed(["extra:server", "group:dev"])
    assert not la.is_distributed(["group:dev", "group:oracle"])


# --------------------------------------------------------------------------- policy files


def test_policy_lists_are_disjoint_and_elections_allowed(policy: la.Policy) -> None:
    allowed = policy.allowed_ids
    assert not allowed & policy.review
    for d in policy.deny:
        assert not any(la.fnmatch.fnmatchcase(a, d["id"]) for a in allowed | policy.review), d
    assert set(policy.preference) <= allowed


def test_policy_overrides_are_valid(policy: la.Policy) -> None:
    for o in policy.overrides:
        assert o.evidence.strip(), o.name
        assert o.versions, o.name
        assert o.status in la.OVERRIDE_STATUSES, o.name
        la.parse_spdx(o.expression)


def test_deny_toml_matches_policy(policy: la.Policy) -> None:
    deny = tomllib.loads((ROOT / "deny.toml").read_text())["licenses"]
    plain = {e for e in deny["allow"] if " WITH " not in e}
    assert plain == policy.allowed_ids
    for entry in deny["allow"]:
        if " WITH " in entry:
            base, exc = entry.split(" WITH ")
            assert base in policy.allowed_ids and exc in policy.exceptions, entry
    assert deny["private"]["ignore"] is True
    rust_overrides = {o.name for o in policy.overrides if o.ecosystem == "rust"}
    assert {e["crate"] for e in deny.get("exceptions", [])} <= rust_overrides


# --------------------------------------------------------------- accepted-with-conditions

VTK_TEXT = """Copyright (c) 1993-2015 Ken Martin, Will Schroeder, Bill Lorensen
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

 * Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

 * Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

 * Neither name of Ken Martin, Will Schroeder, or Bill Lorensen nor the names
   of any contributors may be used to endorse or promote products derived
   from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS ``AS IS''
AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.
"""


def test_bsd3_with_nonstandard_endorsement_wording() -> None:
    # vtk 9.6.2 licenses/LICENSE: three clauses, "Neither name of ..." (was read as BSD-2)
    assert la.fingerprint(VTK_TEXT) == {"BSD-3-Clause"}


_CONDITIONAL = {
    "expression": "Apache-2.0",
    "status": la.ACCEPTED_WITH_CONDITIONS,
    "bundled": "LGPL-2.1-only WITH OCCT-exception-1.0 AND (LGPL-2.1-only OR CDDL-1.0) AND IJG",
    "conditions": ["ship notices", "offer source"],
    "pinned": True,
}


def test_accepted_with_conditions_passes_with_conditions(policy: la.Policy) -> None:
    p = _policy_with(policy, **_CONDITIONAL)
    det = la.Detection("Apache-2.0", "metadata", [])
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.ACCEPTED_WITH_CONDITIONS and v.acknowledged
    assert v.conditions == ["ship notices", "offer source"]
    assert "LGPL-2.1-only" in v.elected and "CDDL" not in v.elected
    report = {"packages": [{"name": "some-pkg", "status": v.status, "acknowledged": True,
                            "distributed": True}]}  # fmt: skip
    assert la.failures(report, strict=False) == la.failures(report, strict=True) == []


def test_pinned_review_flags_version_change(policy: la.Policy) -> None:
    p = _policy_with(policy, **_CONDITIONAL)
    det = la.Detection("Apache-2.0", "metadata", [])
    v = la.judge("python", "some-pkg", "1.1", det, p, distributed=True)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged
    assert any("re-review" in r for r in v.reasons)
    report = {"packages": [{"name": "some-pkg", "status": v.status, "acknowledged": False,
                            "distributed": True}]}  # fmt: skip
    assert len(la.failures(report, strict=False)) == 1


def test_conditional_bundle_with_denied_licence_is_a_violation(policy: la.Policy) -> None:
    p = _policy_with(policy, **{**_CONDITIONAL, "bundled": "CDDL-1.0"})
    det = la.Detection("Apache-2.0", "metadata", [])
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.VIOLATION


def test_conditional_bundle_with_unknown_licence_needs_review(policy: la.Policy) -> None:
    p = _policy_with(policy, **{**_CONDITIONAL, "bundled": "LicenseRef-Unreviewed"})
    det = la.Detection("Apache-2.0", "metadata", [])
    v = la.judge("python", "some-pkg", "1.0", det, p, distributed=True)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged


@pytest.mark.parametrize("drop", ["bundled", "conditions", "pinned"])
def test_conditional_override_requires_bundle_conditions_and_pin(
    policy: la.Policy, drop: str
) -> None:
    entry = {k: v for k, v in _CONDITIONAL.items() if k != drop}
    with pytest.raises(ValueError, match="accepted-with-conditions"):
        _policy_with(policy, **entry)


def test_cad_extra_review_is_pinned_with_conditions(policy: la.Policy) -> None:
    # pinned CAD extras with their licence conditions
    ovs = {o.name: o for o in policy.overrides}
    for name, version in (("cadquery-ocp", "8.0.1.1.0"), ("vtk", "9.6.2")):
        o = ovs[name]
        assert o.status == la.ACCEPTED_WITH_CONDITIONS and o.pinned and o.versions == [version]
        assert o.conditions and "packaging/components/cad/notices/inventory.json" in " ".join(o.evidence.split())
    bundled = " ".join(ovs["cadquery-ocp"].bundled.split())
    for elected_from in ("OCCT-exception-1.0", "FreeImage", "CDDL-1.0", "FTL OR GPL-2.0-or-later"):
        assert elected_from in bundled
    assert "LGPL-2.0-or-later OR GL2PS" in " ".join(ovs["vtk"].bundled.split())
    ev = policy.evaluate(la.parse_spdx(ovs["cadquery-ocp"].bundled))
    assert ev.status in (la.ALLOWED, la.REVIEW)
    elected = ev.elected.render()
    assert "GPL-3.0-or-later" in elected and "FreeImage" not in elected and "CDDL" not in elected
    assert "GL2PS" not in policy.evaluate(la.parse_spdx(ovs["vtk"].bundled)).elected.render()
    # FTL is GPLv3-compatible; the policy must not call it GPL-incompatible
    assert "advertising clause is GPL-incompatible" not in ovs["matplotlib"].notes


# --- platform pin (`wheels`) and policy errors (RC5/RC6) -------------------------------------

_SHA = "0" * 64
_WHEELED = {**_CONDITIONAL, "wheels": [{"tag": "cp313-cp313-macosx_11_0_arm64", "sha256": _SHA}]}


def _uv_lock_wheels() -> dict[tuple[str, str], dict[str, set[str]]]:
    """(package, version) -> {sha256: set of compatibility tags in the wheel file name}."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    out: dict[tuple[str, str], dict[str, set[str]]] = {}
    for pkg in lock.get("package", []):
        for w in pkg.get("wheels", []):
            fname = w["url"].rsplit("/", 1)[-1].removesuffix(".whl")
            py, abi, plats = fname.split("-")[-3:]
            tags = {f"{p}-{a}-{q}" for p in py.split(".") for a in abi.split(".")
                    for q in plats.split(".")}  # fmt: skip
            sha = w["hash"].removeprefix("sha256:")
            out.setdefault((pkg["name"], pkg["version"]), {})[sha] = tags
    return out


def test_conditional_reviews_are_pinned_to_locked_wheels(policy: la.Policy) -> None:
    locked = _uv_lock_wheels()
    conditional = [o for o in policy.overrides if o.status == la.ACCEPTED_WITH_CONDITIONS]
    assert conditional
    for o in conditional:
        assert o.wheels, f"{o.name}: conditional review without a platform pin"
        (version,) = o.versions
        files = locked[(o.name, version)]
        for w in o.wheels:
            assert w["sha256"] in files, f"{o.name}: {w} not in uv.lock"
            assert w["tag"] in files[w["sha256"]], f"{o.name}: tag does not match the wheel"


def test_cad_extra_unreviewed_platforms_are_not_pinned(policy: la.Policy) -> None:
    # Linux/Windows cadquery-ocp and Windows vtk bundle libraries outside the reviewed set
    # (policy evidence, `Platforms`): they must stay needs-review.
    ovs = {o.name: o for o in policy.overrides}
    assert not any("linux" in t or "win" in t for t in ovs["cadquery-ocp"].wheel_tags)
    assert not any("win" in t for t in ovs["vtk"].wheel_tags)
    v = la.judge("python", "cadquery-ocp", "8.0.1.1.0", la.Detection("Apache-2.0", "metadata", []),
                 policy, True, ["cp313-cp313-win_amd64"])  # fmt: skip
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged


@pytest.mark.parametrize(
    ("tags", "accepted"),
    [
        (["cp313-cp313-macosx_11_0_arm64"], True),
        (["cp313-cp313-manylinux_2_17_x86_64", "cp313-cp313-macosx_11_0_arm64"], True),
        (["cp313-cp313-manylinux_2_28_x86_64"], False),
        ([], False),
        (None, False),
    ],
)
def test_wheel_pin(policy: la.Policy, tags: list[str] | None, accepted: bool) -> None:
    p = _policy_with(policy, **_WHEELED)
    v = la.judge("python", "some-pkg", "1.0", la.Detection("Apache-2.0", "metadata", []), p,
                 True, tags)  # fmt: skip
    if accepted:
        assert v.status == la.ACCEPTED_WITH_CONDITIONS and v.acknowledged
    else:
        assert v.status == la.NEEDS_REVIEW and not v.acknowledged
        assert any("wheel" in r for r in v.reasons)


def test_wheel_tags_are_read_from_the_installed_dist(policy: la.Policy, tmp_path: Path) -> None:
    import importlib.metadata as im

    p = _policy_with(policy, **_WHEELED)
    statuses = {}
    for tag in ("cp313-cp313-macosx_11_0_arm64", "cp313-cp313-win_amd64"):
        di = tmp_path / tag / "some_pkg-1.0.dist-info"
        di.mkdir(parents=True)
        (di / "METADATA").write_text("Metadata-Version: 2.1\nName: Some_Pkg\nVersion: 1.0\n"
                                     "License-Expression: Apache-2.0\n")  # fmt: skip
        (di / "WHEEL").write_text(f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}\n")
        report = la.audit_environment(p, ROOT, distributions=[im.PathDistribution(di)])
        (pkg,) = [
            x for x in report["packages"] if x["name"].lower().replace("_", "-") == "some-pkg"
        ]
        assert pkg["wheel_tags"] == [tag]
        statuses[tag] = (pkg["status"], pkg["acknowledged"])
    assert statuses["cp313-cp313-macosx_11_0_arm64"] == (la.ACCEPTED_WITH_CONDITIONS, True)
    assert statuses["cp313-cp313-win_amd64"] == (la.NEEDS_REVIEW, False)


@pytest.mark.parametrize(
    "bad",
    [
        {"conditions": ["ok", " "]},
        {"conditions": [""]},
        {"conditions": "ship notices"},
        {"wheels": [{"tag": "cp313-cp313-win_amd64"}]},
        {"wheels": [{"tag": "cp313-cp313-win_amd64", "sha256": "abc"}]},
        {"wheels": [{"tag": " ", "sha256": _SHA}]},
        {"wheels": [{"tag": "x", "sha256": _SHA, "extra": 1}]},
        {"pinned": False, "status": "resolved"},  # wheels without pin
    ],
)
def test_malformed_conditional_override_rejected(policy: la.Policy, bad: dict) -> None:
    with pytest.raises(ValueError):
        _policy_with(policy, **{**_WHEELED, **bad})


@pytest.mark.parametrize("second", [{"versions": ["*"]}, {"versions": ["1.0"]},
                                    {"versions": ["2.0"], "pinned": False}])  # fmt: skip
def test_second_override_for_pinned_package_is_a_policy_error(
    policy: la.Policy, second: dict
) -> None:
    raw = dict(policy.raw)
    base = {"ecosystem": "python", "name": "Some_Pkg", "versions": ["1.0"],
            "evidence": "read LICENSE in some_pkg-1.0.dist-info", **_CONDITIONAL}  # fmt: skip
    other = {"ecosystem": "python", "name": "some-pkg", "expression": "MIT",
             "evidence": "bypass attempt", **second}  # fmt: skip
    raw["override"] = [base, other]
    p = la.Policy.from_dict(raw)
    assert p.errors and all(o.pinned for o in p.overrides if o.name.lower() == "some_pkg")
    det = la.Detection("MIT", "metadata", [])
    v = la.judge("python", "some-pkg", "2.0", det, p, True)
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged
    report = {"packages": [], "policy_errors": p.errors}
    assert la.failures(report, strict=False)


def test_real_policy_has_no_errors(policy: la.Policy) -> None:
    assert policy.errors == []


# --- R3-L1–L3 regressions ----------------------------------------------------------------------


def _conflict_outcome(policy: la.Policy, entries: list[dict], version: str) -> tuple[str, list]:
    raw = dict(policy.raw)
    raw["override"] = entries
    p = la.Policy.from_dict(raw)
    v = la.judge("python", "some-pkg", version, la.Detection("Apache-2.0", "metadata", []), p,
                 True, ["cp313-cp313-macosx_11_0_arm64"])  # fmt: skip
    report = {"packages": [{"name": "some-pkg", "status": v.status, "acknowledged":
                            v.acknowledged, "distributed": True}], "policy_errors": p.errors}  # fmt: skip
    return v.status, la.failures(report, strict=False)


_PIN = {"ecosystem": "python", "name": "Some_Pkg", "evidence": "read LICENSE", **_WHEELED,
        "versions": ["1.0"]}  # fmt: skip


@pytest.mark.parametrize(
    "versions",
    ["1.0", "1", ["1.0 "], [""], [1.0], [], ["1.0", None]],
    ids=["string", "substring", "space", "empty", "float", "empty-list", "none"],
)
def test_versions_must_be_a_list_of_exact_strings(policy: la.Policy, versions: object) -> None:
    # R3-L3: never a substring test; the package gets no override and is needs-review
    for version in ("1.0", "1"):
        status, fails = _conflict_outcome(policy, [{**_PIN, "versions": versions}], version)
        assert status == la.NEEDS_REVIEW and fails, (versions, version, status)


@pytest.mark.parametrize("second", [
    {"versions": ["2.0"], "pinned": True},  # R3-L2: no wheels, no conditions
    {"versions": ["2.0"], "pinned": True, "status": la.ACCEPTED_WITH_CONDITIONS,
     "bundled": "MIT", "conditions": ["x"]},  # even a complete second review
    {"versions": ["1.0"], "pinned": True},
], ids=["bare", "complete", "same-version"])  # fmt: skip
@pytest.mark.parametrize("first", [True, False], ids=["pin-first", "pin-second"])
def test_any_second_override_of_a_pinned_package_is_rejected(
    policy: la.Policy, second: dict, first: bool
) -> None:
    if "status" in second:
        other = {**_PIN, **second}
    else:  # a bare second pin: no wheels, no bundled, no conditions (status "resolved")
        other = {"ecosystem": "python", "name": "some-pkg", "expression": "Apache-2.0",
                 "evidence": "bypass attempt", **second}  # fmt: skip
    entries = [_PIN, other] if first else [other, _PIN]
    for version in ("1.0", "2.0"):
        status, fails = _conflict_outcome(policy, entries, version)
        assert status == la.NEEDS_REVIEW and fails, (version, status)


def test_wheel_hash_must_be_the_locked_wheel_of_that_tag(policy: la.Policy) -> None:
    # R3-L1: a pinned {tag, sha256} that is not the uv.lock file of that tag is a policy error
    raw = dict(policy.raw)
    raw["override"] = [dict(o) for o in policy.raw["override"]]
    cq = next(o for o in raw["override"] if o["name"] == "cadquery-ocp")
    good = dict(cq["wheels"][0])
    for bad in ({**good, "sha256": "0" * 64},
                {**good, "tag": "cp313-cp313-macosx_11_0_x86_64"}):  # fmt: skip
        cq["wheels"] = [bad]
        p = la.Policy.from_dict(raw)
        assert p.errors and ("python", "cadquery-ocp") in p.conflicted
    cq["wheels"] = [good]
    assert la.Policy.from_dict(raw).errors == []
    # without a lock (or for a version uv.lock does not lock) the hash cannot be checked
    cq["wheels"] = [{**good, "sha256": "0" * 64}]
    assert la.Policy.from_dict(raw, lock_path=None).errors == []


def test_every_real_wheel_pin_carries_a_record_digest(policy: la.Policy) -> None:
    """A wheel pin compares the installed files with the reviewed wheel's RECORD. A package the
    policy requires bundles to modify (`bundle_exclude`) is no exception (issue #94 item 9):
    its digest leaves out the excluded paths, which the bundle removes with their RECORD rows."""
    for o in policy.overrides:
        for w in o.wheels:
            assert "record" in w, (o.name, w["tag"])


def _make_wheel(tmp: Path, files: dict[str, bytes]) -> Path:
    import base64
    import hashlib
    import zipfile

    rows = []
    for name, data in files.items():
        h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append(f"{name},sha256={h},{len(data)}")
    rows.append("some_pkg-1.0.dist-info/RECORD,,")
    whl = tmp / "some_pkg-1.0-cp313-cp313-macosx_11_0_arm64.whl"
    with zipfile.ZipFile(whl, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        zf.writestr("some_pkg-1.0.dist-info/RECORD", "\r\n".join(rows) + "\r\n")
    return whl


def _install(whl: Path, site: Path) -> Path:
    """Unpack like an installer: rewrite RECORD (LF) and add INSTALLER / REQUESTED."""
    import zipfile

    with zipfile.ZipFile(whl) as zf:
        zf.extractall(site)
    di = site / "some_pkg-1.0.dist-info"
    rec = (di / "RECORD").read_text().replace("\r\n", "\n")
    (di / "INSTALLER").write_text("uv\n")
    (di / "REQUESTED").write_text("")
    rec += (
        "some_pkg-1.0.dist-info/INSTALLER,sha256=x,3\nsome_pkg-1.0.dist-info/REQUESTED,sha256=y,0\n"
    )
    (di / "RECORD").write_text(rec)
    return di


def test_installed_files_are_compared_with_the_reviewed_wheel(
    policy: la.Policy, tmp_path: Path
) -> None:
    import importlib.metadata as im
    import shutil

    files = {
        "some_pkg/__init__.py": b"",
        "some_pkg/.dylibs/libfoo.1.dylib": b"\x00native",
        "some_pkg-1.0.dist-info/METADATA": b"Metadata-Version: 2.1\nName: Some_Pkg\n"
        b"Version: 1.0\nLicense-Expression: Apache-2.0\n",
        "some_pkg-1.0.dist-info/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: false\n"
        b"Tag: cp313-cp313-macosx_11_0_arm64\n",
    }
    whl = _make_wheel(tmp_path, files)
    digest = la.wheel_record_digest(whl)
    pin = {**_WHEELED, "wheels": [{**_WHEELED["wheels"][0], "record": digest}]}
    p = _policy_with(policy, **pin)

    def audit(site: Path) -> dict:
        di = site / "some_pkg-1.0.dist-info"
        rep = la.audit_environment(p, ROOT, distributions=[im.PathDistribution(di)])
        return next(x for x in rep["packages"] if x["name"] == "Some_Pkg")

    ok = audit(_install(whl, tmp_path / "ok").parent)
    assert ok["record_digest"] == digest
    assert (ok["status"], ok["acknowledged"]) == (la.ACCEPTED_WITH_CONDITIONS, True)
    # changed native library (same size), an added library, a different build
    for case in ("changed", "extra", "other-build"):
        site = tmp_path / case
        di = _install(whl, site)
        if case == "changed":
            (site / "some_pkg/.dylibs/libfoo.1.dylib").write_bytes(b"\x01native")
        elif case == "extra":
            (site / "some_pkg/.dylibs/libbar.dylib").write_bytes(b"x")
        else:  # same name, version and tag, one file rebuilt
            (tmp_path / "rebuilt").mkdir()
            other = _make_wheel(tmp_path / "rebuilt", {**files, "some_pkg/__init__.py": b"#\n"})
            shutil.rmtree(site)
            di = _install(other, site)
        got = audit(di.parent)
        assert got["status"] == la.NEEDS_REVIEW and not got["acknowledged"], case
    # no RECORD evidence at all (judge called with tags only) is not accepted for a `record` pin
    v = la.judge("python", "some-pkg", "1.0", la.Detection("Apache-2.0", "metadata", []), p, True,
                 ["cp313-cp313-macosx_11_0_arm64"])  # fmt: skip
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged


@pytest.mark.parametrize("path", ["some_pkg/", "some_pkg", "some_pkg.py", "./some_pkg/x",
                                  "some_pkg-1.0.dist-info/RECORD", "some_pkg-1.0.data/scripts/x"])
def test_an_exclusion_of_a_whole_package_is_refused(policy: la.Policy, path: str) -> None:
    """Leaving a whole package (or its dist-info, which holds RECORD) out of the `record` digest
    would make the pin verify nothing of it."""
    for key, entry in (("bundle_exclude", {"path": path, "reason": "test"}),
                       ("platform_bundle_exclude", {"path": path, "reason": "test",
                                                    "wheel_tags": ["cp313-cp313-macosx_11_0_arm64"]})):
        with pytest.raises(ValueError, match="covers a whole package"):
            _policy_with(policy, **_WHEELED, **{key: [entry]})
    _policy_with(policy, **_WHEELED, bundle_exclude=[{"path": "some_pkg/data/", "reason": "test"}])


def test_a_bundle_exclude_package_keeps_its_record_pin_in_the_bundle(
    policy: la.Policy,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    """Issue #94 item 9: the `record` digest of a package with `bundle_exclude` paths is that
    of its RECORD without them, so one pin holds for the reviewed wheel, a pip installation
    (excluded files still present) and the bundle (removed with their RECORD rows by
    build_runtime.strip_policy_exclusions); any other change still fails."""
    import importlib.metadata as im
    import importlib.util

    files = {
        "some_pkg/__init__.py": b"",
        "some_pkg/.dylibs/libfoo.1.dylib": b"\x00native",
        "some_pkg/nonfree/libbar.dylib": b"\x00not redistributable",
        "some_pkg/nonfree/bar.h": b"/* bar */",
        "some_pkg-1.0.dist-info/METADATA": b"Metadata-Version: 2.1\nName: Some_Pkg\n"
        b"Version: 1.0\nLicense-Expression: Apache-2.0\nLicense: a field whose text has a\n"
        b"        Name: line in it\n",
        "some_pkg-1.0.dist-info/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: false\n"
        b"Tag: cp313-cp313-macosx_11_0_arm64\n",
    }
    whl = _make_wheel(tmp_path, files)
    excl = {"bundle_exclude": [{"path": "some_pkg/nonfree/", "reason": "not redistributable"}]}
    p0 = _policy_with(policy, **_WHEELED, **excl)
    assert la.wheel_tags_of(whl) == ("Some_Pkg", "1.0", ["cp313-cp313-macosx_11_0_arm64"])
    digest, left_out = la.policy_wheel_record_digest(whl, p0)
    assert left_out == ["some_pkg/nonfree/"]
    assert digest == la.wheel_record_digest(whl, left_out) != la.wheel_record_digest(whl)
    p = _policy_with(
        policy, **excl, **{**_WHEELED, "wheels": [{**_WHEELED["wheels"][0], "record": digest}]}
    )

    def audit(site: Path) -> dict:
        di = site / "some_pkg-1.0.dist-info"
        rep = la.audit_environment(p, ROOT, distributions=[im.PathDistribution(di)])
        return next(x for x in rep["packages"] if x["name"] == "Some_Pkg")

    spec = importlib.util.spec_from_file_location(
        "build_runtime", ROOT / "desktop/scripts/build_runtime.py"
    )
    br = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(br)

    pip = _install(whl, tmp_path / "pip").parent
    bundle = _install(whl, tmp_path / "bundle").parent
    done = br.strip_policy_exclusions(bundle, p)
    assert [d["removed"] for d in done] == ["some_pkg/nonfree/"]
    assert not (bundle / "some_pkg/nonfree").exists()
    for site in (pip, bundle):
        got = audit(site)
        assert (got["status"], got["acknowledged"]) == (la.ACCEPTED_WITH_CONDITIONS, True), site
        assert any("1 bundle_exclude path(s) of the policy left out" in r for r in got["reasons"])
    # a changed kept file, an added file, or a changed excluded file that is still present
    # (its RECORD row then no longer matches the file) are still caught
    for case in ("changed", "extra", "excluded-changed"):
        site = tmp_path / case
        _install(whl, site)
        if case == "changed":
            (site / "some_pkg/.dylibs/libfoo.1.dylib").write_bytes(b"\x01native")
        elif case == "extra":
            (site / "some_pkg/.dylibs/libbaz.dylib").write_bytes(b"x")
        else:
            (site / "some_pkg/nonfree/libbar.dylib").write_bytes(b"\x01not redistributable")
        got = audit(site)
        assert got["status"] == la.NEEDS_REVIEW and not got["acknowledged"], case
    # the CLI prints the policy digest of the wheel
    monkeypatch.setattr(la.Policy, "load", classmethod(lambda cls, path=None: p0))
    assert la.main(["--wheel-record", str(whl)]) == 0
    out, err = capsys.readouterr()
    assert out.strip() == digest and "1 bundle_exclude path(s)" in err


# ------------------------------------------- installed files: links and bytecode (R4-L1)
_SRC = b"def f(x):\n    return 2 * x\n"


def _site_with_module(tmp: Path) -> Path:
    files = {
        "some_pkg/__init__.py": b"",
        "some_pkg/mod.py": _SRC,
        "some_pkg-1.0.dist-info/METADATA": b"Metadata-Version: 2.1\nName: Some_Pkg\nVersion: 1.0\n",
    }
    (tmp / "w").mkdir(parents=True)
    return _install(_make_wheel(tmp / "w", files), tmp / "site")


def _pyc(src: bytes, name: str = "mod.py", optimize: int = 0) -> bytes:
    import importlib.util
    import marshal

    code = compile(src, name, "exec", dont_inherit=True, optimize=optimize)
    return importlib.util.MAGIC_NUMBER + b"\x00" * 12 + marshal.dumps(code)


def _cache_name(stem: str, opt: str = "") -> str:
    import sys

    return f"{stem}.{sys.implementation.cache_tag}{opt}.pyc"


def test_bytecode_of_a_listed_source_is_accepted(tmp_path: Path) -> None:
    di = _site_with_module(tmp_path)
    cache = di.parent / "some_pkg/__pycache__"
    cache.mkdir()
    (cache / _cache_name("mod")).write_bytes(_pyc(_SRC, "/elsewhere/mod.py"))  # file name differs
    (cache / _cache_name("mod", ".opt-2")).write_bytes(_pyc(_SRC, optimize=2))
    (cache / _cache_name("__init__")).write_bytes(_pyc(b"", "__init__.py"))
    rc = la.check_installed_record(di)
    assert rc is not None and rc.problems == []


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("mod", _pyc(b"def f(x):\n    return 3 * x\n"), "does not match its listed source"),
        ("evil", _pyc(b"import os\n"), "source that RECORD does not list"),
        ("mod", b"\x00\x00\x00\x00" + b"\x00" * 12, "magic number"),
        ("mod", None, "not bytecode of this interpreter"),  # a non-.pyc file
    ],
)
def test_crafted_bytecode_is_reported(tmp_path: Path, name, content, why) -> None:
    di = _site_with_module(tmp_path)
    cache = di.parent / "some_pkg/__pycache__"
    cache.mkdir()
    if content is None:
        (cache / "libevil.dylib").write_bytes(b"\x00native")
    else:
        (cache / _cache_name(name)).write_bytes(content)
    rc = la.check_installed_record(di)
    assert rc is not None and any(why in p for p in rc.problems), rc.problems


def test_bytecode_of_a_modified_source_is_reported(tmp_path: Path) -> None:
    di = _site_with_module(tmp_path)
    changed = b"def f(x):\n    return 4 * x\n"
    (di.parent / "some_pkg/mod.py").write_bytes(changed)
    cache = di.parent / "some_pkg/__pycache__"
    cache.mkdir()
    (cache / _cache_name("mod")).write_bytes(_pyc(changed))
    rc = la.check_installed_record(di)
    assert rc is not None
    assert any("source that differs from RECORD" in p for p in rc.problems), rc.problems


def test_symlinked_directories_are_followed_once_and_reported(tmp_path: Path) -> None:
    import os

    di = _site_with_module(tmp_path)
    pkg = di.parent / "some_pkg"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "libevil.dylib").write_bytes(b"x")
    os.symlink(outside, pkg / "libs")
    os.symlink(pkg, pkg / "loop")  # a cycle back to the package: the walk must end
    rc = la.check_installed_record(di, max_problems=50)
    assert rc is not None
    assert any(p.startswith("some_pkg/libs: symlinked directory") for p in rc.problems)
    assert any(p.startswith("some_pkg/loop: symlinked directory") for p in rc.problems)
    assert any("libs/libevil.dylib: not in RECORD" in p for p in rc.problems), rc.problems


def test_a_second_installed_copy_makes_the_package_need_review(
    policy: la.Policy, tmp_path: Path
) -> None:
    import importlib.metadata as im

    a = _site_with_module(tmp_path / "a")
    b = _site_with_module(tmp_path / "b")
    rep = la.audit_environment(
        policy, ROOT, distributions=[im.PathDistribution(a), im.PathDistribution(b)]
    )
    got = next(x for x in rep["packages"] if x["name"] == "Some_Pkg")
    assert got["status"] == la.NEEDS_REVIEW and not got["acknowledged"]
    assert any("2 installed copies" in r for r in got["reasons"]), got


def test_no_policy_entry_is_left_needs_review(policy: la.Policy) -> None:
    """Issues #86 and #117: the openaerostruct bundling review and the jsbsim data-file review
    are resolved from the upstream files, with the evidence in each entry's notes."""
    assert not policy.errors
    for o in policy.overrides:
        assert o.status != la.NEEDS_REVIEW and o.bundling != la.NEEDS_REVIEW, o.name
    by = {o.name: o for o in policy.overrides if o.ecosystem == "python"}
    assert "Bundling review RESOLVED" in by["openaerostruct"].notes
    assert "Data-file review RESOLVED" in by["jsbsim"].notes


#: Licence wording in jsbsim's files, most specific first: (licence, pattern over the text with
#: whitespace collapsed and ``#`` comment leaders removed).
_JSBSIM_RULES = [
    ("LGPL-2.1-or-later", r"Lesser General Public License.{0,200}version 2\.1 of the License, or "
                          r"\(at your option\) any later version"),
    ("LGPL-2.0-or-later", r"\bLGPL license v2 or later\b"),
    ("GPL-3.0-or-later", r"GNU General Public License.{0,200}either version 3 of the License, or "
                         r"\(at your option\) any later version"),
    ("GPL-2.0-or-later", r"GNU General Public License.{0,200}either version 2 of the License, or "
                         r"\(at your option\) any later version|\bGPL license version 2 or later\b"
                         r"|licenseName\s*(?:=\s*\"|>)\s*GPL v2\+"),
    ("(GPL-1.0-only OR GPL-2.0-or-later)",
     r"licenseName\s*(?:=\s*\"|>)\s*GPL(?: \(General Public License\))?\s*[\"<]"),
]
#: Any licence wording at all: a file that has some must match one of the rules above.
_ANY_LICENCE = re.compile(r"\bL?GPL|General Public Licen[cs]e|Lesser General|GNU Library|"
                          r"licen[cs]ed under|licenseName|Creative Commons|\bMIT\b|"
                          r"\bBSD\b|Apache|Mozilla|public domain", re.IGNORECASE)


def _jsbsim_licence(text: str) -> str | None:
    flat = " ".join(re.sub(r"(?m)^\s*#", " ", text).split())
    return next((lic for lic, rx in _JSBSIM_RULES if re.search(rx, flat, re.I | re.S)), None)


#: the first bytes of a native binary other than PE: ELF, Mach-O (32/64-bit, both byte
#: orders) and a universal (fat) Mach-O
_NATIVE_MAGIC = (b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
                 b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def _is_native(data: bytes) -> bool:
    """A native binary: a PE image (the ``MZ`` DOS header, whose ``e_lfanew`` at 0x3C points
    to the ``PE\\0\\0`` signature; Microsoft PE format, "MS-DOS Stub" and "Signature"), or
    an ELF or Mach-O file. A text file that merely starts with "MZ" is not one."""
    if data.startswith(b"MZ") and len(data) >= 0x40:
        at = int.from_bytes(data[0x3C:0x40], "little")
        if data[at:at + 4] == b"PE\0\0":
            return True
    return data.startswith(_NATIVE_MAGIC)


def _jsbsim_wording(files: list[tuple[str, Path]], skip: set[str]) -> dict[str, str | None]:
    """The licence of each text or data file of ``files`` (``(wheel path, file)``) that has
    licence wording (``None``: wording the review did not classify). Native binaries are
    recognised by their first bytes, not their name, and are not read as text: their
    licences are the bundled libraries' (the evidence). A machine-code byte run can spell
    "GPL" (``msvcp140.dll`` of the win_amd64 wheel does, Windows x64 run 49404091188)."""
    found: dict[str, str | None] = {}
    for rel, path in files:
        if ".dist-info/" in rel or rel.endswith(".pyc") or rel in skip:
            continue
        data = path.read_bytes()
        if _is_native(data):
            continue
        text = data.decode("utf-8", errors="replace")
        if _ANY_LICENCE.search(text):
            found[rel.removeprefix("jsbsim/")] = _jsbsim_licence(text)
    return found


def test_jsbsim_scan_reads_no_native_binary_as_text(tmp_path: Path) -> None:
    """A Windows DLL whose machine code holds the bytes "GPL" (as msvcp140.dll does: ``H\x8bGPL``)
    is not licence wording; a text file with the same name pattern still is."""
    dll = tmp_path / "msvcp140.dll"  # a DOS header pointing at the PE header at 0x40
    dll.write_bytes(b"MZ\x90\x00" + b"\x00" * 56 + (0x40).to_bytes(4, "little")
                    + b"PE\x00\x00" + b"H\x8bGPL\x03\xc6H+" + b"\x00" * 16)
    elf = tmp_path / "libx.so.1"
    elf.write_bytes(b"\x7fELF\x02\x01\x01" + b"GPL" + b"\x00" * 8)
    note = tmp_path / "notes.dll.txt"
    note.write_text("<fileheader><licenseName>GPL (General Public License)</licenseName>",
                    encoding="utf-8")
    # text that starts with "MZ" but has no PE header is still read (its wording, which no
    # rule classifies, is reported as None)
    mz = tmp_path / "MZ-notes.txt"
    mz.write_text("MZ notes " + "x" * 64 + "\nlicensed under the MIT licence", encoding="utf-8")
    found = _jsbsim_wording([("jsbsim/msvcp140.dll", dll), ("jsbsim.libs/libx.so.1", elf),
                             ("jsbsim/notes.dll.txt", note), ("jsbsim/MZ-notes.txt", mz)],
                            set())
    assert found == {"notes.dll.txt": "(GPL-1.0-only OR GPL-2.0-or-later)",
                     "MZ-notes.txt": None}


def test_jsbsim_expression_covers_its_licensed_files() -> None:
    """Every file of the installed jsbsim wheel is read whole (comment headers as well as
    <license> elements): each one with licence wording is classified, its licence is in the
    entry's expression, and the policy notes name it."""
    import importlib.metadata as im

    try:
        dist = im.distribution("jsbsim")
    except im.PackageNotFoundError:
        pytest.skip("jsbsim (oracle dependency group) is not installed")
    assert dist.version == "1.3.3"
    # the package's own licence texts and statements, covered by the evidence
    package_level = {"jsbsim/LICENSE.txt", "jsbsim/__init__.pyi", "jsbsim/GeographicLib-LICENSE.txt",
                     "jsbsim/libexpat-LICENSE.txt"}
    found = _jsbsim_wording([(str(f).replace("\\", "/"), Path(str(dist.locate_file(f))))
                             for f in dist.files or []], package_level)
    unclassified = sorted(k for k, v in found.items() if v is None)
    assert unclassified == [], f"licence wording the review did not classify: {unclassified}"
    by: dict[str, set[str]] = {}
    for rel, lic in found.items():
        by.setdefault(str(lic), set()).add(rel)
    assert {k: len(v) for k, v in by.items()} == {
        "(GPL-1.0-only OR GPL-2.0-or-later)": 12, "GPL-2.0-or-later": 21, "LGPL-2.1-or-later": 6,
        "LGPL-2.0-or-later": 1, "GPL-3.0-or-later": 1}, by
    assert by["GPL-3.0-or-later"] == {"script.py"}
    raw = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    jsb = next(o for o in raw["override"] if o["name"] == "jsbsim")
    terms = jsb["expression"].split(" AND ")
    notes = " ".join(jsb["notes"].split())
    for lic, files in by.items():
        assert lic in terms, lic
        for rel in files:
            if rel.endswith(".xml"):
                assert Path(rel).stem in notes, rel  # every licensed data file is named
    assert "40 of them carry licence" in " ".join(jsb["evidence"].split())
