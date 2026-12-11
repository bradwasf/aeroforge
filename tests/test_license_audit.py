"""Unit tests for the licence audit engine (scripts/license_audit.py).

These tests exercise SPDX parsing, metadata → SPDX mapping, policy evaluation and the
consistency between licenses/policy.toml and deny.toml. They do not depend on what is
installed in the environment.
"""

from __future__ import annotations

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
    # D-042 amendment, item 2: matplotlib is accepted for pip installation, but its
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
    real = la.Policy.load(la.DEFAULT_POLICY)
    (ov,) = [o for o in real.overrides if o.name == "matplotlib"]
    assert ov.accepted and ov.bundling == "needs-review"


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
        assert o.status in ("resolved", "needs-review"), o.name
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
