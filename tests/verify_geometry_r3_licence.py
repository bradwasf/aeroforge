"""Round-3 re-check of the licence tooling after 3ea0146 (third independent verifier).

Expectations: validation/reports/geometry-verification.md §11.1, rows L1-L4 (written before any
check was run). Offline and fast: no downloads; the wheel contents (L2) were examined outside
the test suite and are reported in the results, not here.

Defects found are strict xfails named R3-L<n>.
"""

from __future__ import annotations

import importlib.metadata as im
import re
import tomllib
from pathlib import Path

import license_audit as la
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def policy() -> la.Policy:
    return la.Policy.load(ROOT / "licenses" / "policy.toml")


def _policy(policy: la.Policy, *entries: dict) -> la.Policy:
    raw = dict(policy.raw)
    raw["override"] = list(entries)
    return la.Policy.from_dict(raw)


# ===================================================================================== L1
def _expand_tags(filename: str) -> set[str]:
    """All compatibility tags of a wheel file name (PEP 425 compressed tag sets expanded)."""
    stem = filename.removesuffix(".whl")
    py, abi, plat = stem.split("-")[-3:]
    return {f"{p}-{a}-{q}" for p in py.split(".") for a in abi.split(".") for q in plat.split(".")}


def _locked(name: str, version: str) -> dict[str, tuple[str, set[str]]]:
    """sha256 -> (file name, tags) for every wheel of exactly ``name`` ``version`` in uv.lock."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    out: dict[str, tuple[str, set[str]]] = {}
    for pkg in lock["package"]:
        if pkg["name"] == name and pkg["version"] == version:
            for w in pkg.get("wheels", []):
                fn = w["url"].rsplit("/", 1)[-1]
                out[w["hash"].removeprefix("sha256:")] = (fn, _expand_tags(fn))
    return out


def _wheel_entries() -> list[tuple[str, str, str, str]]:
    raw = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    return [
        (o["name"], v, w["tag"], w["sha256"])
        for o in raw["override"]
        for v in o["versions"]
        for w in o.get("wheels", [])
    ]


def test_l1_expand_tags_handles_compressed_tag_sets():
    # Tolerance: exact. The vtk manylinux file name carries two platform tags.
    fn = "vtk-9.6.2-cp313-cp313-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
    assert _expand_tags(fn) == {
        "cp313-cp313-manylinux2014_x86_64",
        "cp313-cp313-manylinux_2_17_x86_64",
    }


# Expectation (L1): there are exactly 14 `wheels` entries (6 cadquery-ocp, 8 vtk), and each one's
# sha256 is a uv.lock wheel of exactly the pinned version whose file name carries the tag.
# Tolerance: exact string equality.
@pytest.mark.xfail(strict=True, reason="premise superseded: issue #60 pins the reviewed wheel of "
                   "matplotlib and casadi too (two more `wheels` entries); the cadquery-ocp/vtk "
                   "counts are unchanged; replaced by tests/test_bundle_exclusions.py::"
                   "test_e5_policy_wheel_pins_are_exactly_the_reviewed_wheels")
def test_l1_policy_has_the_expected_number_of_wheel_entries():
    entries = _wheel_entries()
    assert len(entries) == 14
    assert sum(e[0] == "cadquery-ocp" for e in entries) == 6
    assert sum(e[0] == "vtk" for e in entries) == 8


@pytest.mark.parametrize(
    ("name", "version", "tag", "sha"), _wheel_entries(), ids=lambda x: str(x)[:32]
)
def test_l1_wheel_entry_is_a_locked_wheel_of_the_pinned_version(name, version, tag, sha):
    locked = _locked(name, version)
    assert locked, f"{name} {version} not in uv.lock"
    assert sha in locked, f"{name}: sha256 {sha} is not a uv.lock wheel of {version}"
    fn, tags = locked[sha]
    assert tag in tags, f"{name}: tag {tag} not encoded in {fn}"


# Expectation (L1): the wheels NOT pinned are exactly the ones the evidence says were not
# reviewed: cadquery-ocp every manylinux and win_amd64 wheel (9); vtk every win_amd64 wheel and
# every Linux wheel other than cp313 (3 + 6 = 9). Tolerance: exact set equality on file names.
def test_l1_unpinned_locked_wheels_are_exactly_the_unreviewed_platforms():
    pinned = {(e[0], e[3]) for e in _wheel_entries()}
    unpinned = {
        name: sorted(fn for sha, (fn, _) in _locked(name, v).items() if (name, sha) not in pinned)
        for name, v in (("cadquery-ocp", "8.0.1.1.0"), ("vtk", "9.6.2"))
    }
    cq = unpinned["cadquery-ocp"]
    assert len(cq) == 9
    assert all(("manylinux" in fn or "win_amd64" in fn) for fn in cq)
    vt = unpinned["vtk"]
    assert len(vt) == 9
    assert all(("win_amd64" in fn) or ("manylinux" in fn and "-cp313-" not in fn) for fn in vt)


# Expectation (L1): the audit should not accept a review whose recorded wheel hash does not match
# the locked wheel for the installed tag (the policy states the review covers the wheel *file*).
# Measured (code reading, license_audit.py:1038-1049, judge): only tags are matched
# (`tags & ov.wheel_tags`); `sha256` is validated only as 64 hex digits at load
# (license_audit.py:351-360) and compared with uv.lock only in tests/test_license_audit.py.
# Demonstration: replace the reviewed cadquery-ocp wheel's sha256 by a hash that is in no lock
# file; the installed reviewed tag is still accepted with conditions and nothing fails.
# R3-L1 fixed (implementer, §12): `wheels` hashes are checked against uv.lock at load, and
# the installed files against the `record` digest of the reviewed wheel.
def test_l1_audit_enforces_the_recorded_wheel_sha256(policy):
    raw = dict(policy.raw)
    raw["override"] = [dict(o) for o in policy.raw["override"]]
    cq = next(o for o in raw["override"] if o["name"] == "cadquery-ocp")
    cq["wheels"] = [{"tag": "cp313-cp313-macosx_11_0_arm64", "sha256": "0" * 64}]
    p = la.Policy.from_dict(raw)
    v = la.judge(
        "python",
        "cadquery-ocp",
        "8.0.1.1.0",
        la.Detection("Apache-2.0", "metadata", []),
        p,
        True,
        ["cp313-cp313-macosx_11_0_arm64"],
    )
    report = {
        "policy_errors": p.errors,
        "packages": [
            {
                "name": "cadquery-ocp",
                "status": v.status,
                "acknowledged": v.acknowledged,
                "distributed": True,
            }
        ],
    }
    assert la.failures(report, strict=False), (v.status, p.errors)


# ===================================================================================== L3
_SHA = "a" * 64
_TAG = "cp313-cp313-macosx_11_0_arm64"
_LINUX = ["cp313-cp313-manylinux_2_28_x86_64"]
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
    "wheels": [{"tag": _TAG, "sha256": _SHA}],
}
_OK = {la.PASS, la.ACCEPTED, la.ACCEPTED_WITH_CONDITIONS}


def _outcome(policy: la.Policy, entries: list[dict], version: str, tags: list[str] | None):
    """(status, failures) for package some-pkg ``version`` with WHEEL ``tags``."""
    p = _policy(policy, *entries)
    v = la.judge(
        "python", "some-pkg", version, la.Detection("Apache-2.0", "metadata", []), p, True, tags
    )
    report = {
        "policy_errors": p.errors,
        "packages": [
            {
                "name": "some-pkg",
                "status": v.status,
                "acknowledged": v.acknowledged,
                "distributed": True,
            }
        ],
    }
    return v.status, la.failures(report, strict=False)


def test_l3_control_reviewed_wheel_is_accepted(policy):
    # Tolerance: exact. Sanity check of the helper: the reviewed version and tag are accepted.
    status, fails = _outcome(policy, [_COND], "1.0", [_TAG])
    assert status == la.ACCEPTED_WITH_CONDITIONS and not fails


# Expectation (L3): none of these makes an unreviewed version (2.0) or wheel (Linux tag) end in
# pass/accepted with `failures()` empty; each is a policy-error or a needs-review.
_NO_BYPASS = {
    "unreviewed-version": ([_COND], "2.0", [_TAG]),
    "unreviewed-tag": ([_COND], "1.0", _LINUX),
    "second-unpinned-wildcard": ([_COND, {**_BASE, "versions": ["*"]}], "2.0", [_TAG]),
    "second-unpinned-exact": ([_COND, {**_BASE, "versions": ["2.0"]}], "2.0", [_TAG]),
    "second-unpinned-exact-first": ([{**_BASE, "versions": ["2.0"]}, _COND], "2.0", [_TAG]),
    "second-pinned-wildcard": (
        [_COND, {**_BASE, "versions": ["*"], "pinned": True}],
        "2.0",
        [_TAG],
    ),
    # Override.matches is plain equality (or the literal "*"), not fnmatch or a specifier:
    "glob-2.*": ([_COND, {**_BASE, "versions": ["2.*"], "pinned": True}], "2.0", [_TAG]),
    "glob-1.*": ([_COND, {**_BASE, "versions": ["1.*"], "pinned": True}], "2.0", [_TAG]),
    "specifier->=1": ([_COND, {**_BASE, "versions": [">=1"], "pinned": True}], "2.0", [_TAG]),
    "empty-version": ([_COND, {**_BASE, "versions": [""], "pinned": True}], "2.0", [_TAG]),
    "unpinned-glob": ([_COND, {**_BASE, "versions": ["2.*"]}], "2.0", [_TAG]),
    "pinned-duplicate-after": (
        [_COND, {**_BASE, "versions": ["1.0"], "pinned": True}],
        "1.0",
        _LINUX,
    ),
    # duplicate placed first: the later (reviewed) entry is the one dropped and the package
    # itself reads "pass", but the policy error still fails the gate
    "pinned-duplicate-first": (
        [{**_BASE, "versions": ["1.0"], "pinned": True}, _COND],
        "1.0",
        _LINUX,
    ),
    "name-case": ([_COND, {**_BASE, "name": "SOME_PKG", "versions": ["*"]}], "2.0", [_TAG]),
    "name-dot": ([_COND, {**_BASE, "name": "some.pkg", "versions": ["*"]}], "2.0", [_TAG]),
    "name-dashes": ([_COND, {**_BASE, "name": "some--pkg", "versions": ["*"]}], "2.0", [_TAG]),
    "name-dot-duplicate-first": (
        [{**_BASE, "name": "some.pkg", "versions": ["1.0"], "pinned": True}, _COND],
        "1.0",
        _LINUX,
    ),
    # a different ecosystem spelling never matches the "python" lookup, so the pin applies
    "ecosystem-Python": (
        [_COND, {**_BASE, "ecosystem": "Python", "versions": ["*"]}],
        "2.0",
        [_TAG],
    ),
    "ecosystem-pypi": ([_COND, {**_BASE, "ecosystem": "pypi", "versions": ["*"]}], "2.0", [_TAG]),
    "no-WHEEL-file": ([_COND], "1.0", []),
    "tags-unknown": ([_COND], "1.0", None),
    "version-with-space": (
        [{**_BASE, "versions": ["1.0 "], "pinned": True}, _COND],
        "1.0",
        _LINUX,
    ),
    "duplicate-with-other-wheel": (
        [_COND, {**_COND, "wheels": [{"tag": _LINUX[0], "sha256": _SHA}]}],
        "1.0",
        _LINUX,
    ),
}


@pytest.mark.parametrize("case", sorted(_NO_BYPASS))
def test_l3_no_bypass(policy, case):
    entries, version, tags = _NO_BYPASS[case]
    status, fails = _outcome(policy, entries, version, tags)
    assert status not in _OK or fails, (case, status)


@pytest.mark.parametrize(
    "entries",
    [
        [{**_COND, "pinned": False, "status": "resolved"}],
        [_COND, {**_BASE, "versions": ["2.0"], "wheels": _COND["wheels"]}],
    ],
    ids=["wheels-on-unpinned", "wheels-on-unpinned-second"],
)
def test_l3_wheels_on_a_non_pinned_entry_is_rejected(policy, entries):
    # Expectation: a load-time ValueError (exact).
    with pytest.raises(ValueError, match="requires `pinned = true`"):
        _policy(policy, *entries)


# Expectation (L3): a dist whose WHEEL lists several tags is accepted only if a listed tag is
# among them. Measured: acceptance is by intersection. That is right for one wheel file with a
# compressed tag set (vtk manylinux2014 + manylinux_2_17 is one file); whether the file is the
# reviewed one is not checked at all (R3-L1), so no separate defect is raised here.
def test_l3_several_tags_accepted_by_intersection(policy):
    status, fails = _outcome(policy, [_COND], "1.0", [_TAG, _LINUX[0]])
    assert status == la.ACCEPTED_WITH_CONDITIONS and not fails
    status, fails = _outcome(policy, [_COND], "1.0", [_LINUX[0], "cp313-cp313-win_amd64"])
    assert status == la.NEEDS_REVIEW and fails


# Expectation (L3): a second override for a pinned, platform-pinned, conditionally accepted
# package must not let a wheel pass that no review covers. Measured: a second `pinned = true`
# entry for another exact version, without `wheels`, `bundled` or `conditions` (status
# "resolved" by default), is kept by _check_pins (license_audit.py:268-296) and makes that
# version pass on every platform (here a Linux wheel), with no policy error. The policy.toml
# header (licenses/policy.toml:245-246) says "other overrides for the package are policy errors".
# R3-L2 fixed (implementer, §12): a pinned package has exactly one override; any second
# override is a policy error and the package is needs-review.
@pytest.mark.parametrize(
    "extra", [{}, {"status": "resolved"}, {"accepted": True}], ids=["default", "resolved", "acc"]
)
def test_l3_second_pinned_version_without_wheels_does_not_pass(policy, extra):
    second = {**_BASE, "versions": ["2.0"], "pinned": True, **extra}
    status, fails = _outcome(policy, [_COND, second], "2.0", _LINUX)
    assert status not in _OK or fails, status


# Expectation (L3): `versions` is a list of exact versions. Measured: the loader never checks its
# type. A TOML string (`versions = "1.0"`) is accepted; Override.matches then does a substring
# test (`version in "1.0"`), and _check_pins' duplicate check compares sets of characters
# (license_audit.py:264, 283, 290-294). On the real policy, a second pinned entry
# `versions = "8.0.1.1.0"` placed before the reviewed one makes the unreviewed manylinux wheel
# pass, with `failures()` empty.
# R3-L3 fixed (implementer, §12): `versions` must be a list of exact strings (policy error
# otherwise; no substring matching).
@pytest.mark.parametrize("case", ["synthetic-substring", "synthetic-first", "real-cadquery-ocp"])
def test_l3_versions_as_string_cannot_bypass_the_pin(policy, case):
    if case == "real-cadquery-ocp":
        raw = dict(policy.raw)
        bypass = {
            "ecosystem": "python",
            "name": "cadquery-ocp",
            "versions": "8.0.1.1.0",
            "pinned": True,
            "expression": "Apache-2.0",
            "evidence": "bypass attempt",
        }
        raw["override"] = [bypass, *policy.raw["override"]]
        p = la.Policy.from_dict(raw)
        v = la.judge(
            "python",
            "cadquery-ocp",
            "8.0.1.1.0",
            la.Detection("Apache-2.0", "metadata", []),
            p,
            True,
            ["cp313-cp313-manylinux_2_28_x86_64"],
        )
        report = {
            "policy_errors": p.errors,
            "packages": [
                {
                    "name": "cadquery-ocp",
                    "status": v.status,
                    "acknowledged": v.acknowledged,
                    "distributed": True,
                }
            ],
        }
        status, fails = v.status, la.failures(report, strict=False)
    elif case == "synthetic-substring":
        # the reviewed entry itself, versions as a string: "1" is a substring of "1.0"
        status, fails = _outcome(policy, [{**_COND, "versions": "1.0"}], "1", [_TAG])
    else:
        status, fails = _outcome(
            policy, [{**_BASE, "versions": "1.0", "pinned": True}, _COND], "1.0", _LINUX
        )
    assert status not in _OK or fails, status


# ===================================================================================== L4
def _old_normalize_text(text: str) -> str:
    """normalize_text as of 464d9c9 (scripts/license_audit.py), copied verbatim."""
    text = text.translate(la._QUOTES)
    return re.sub(r"\s+", " ", text).strip().lower()


def _old_fingerprint(text: str) -> set[str]:
    norm = _old_normalize_text(text)
    return {
        spdx
        for spdx, required, forbidden, max_len in la.FINGERPRINTS
        if len(norm) <= max_len
        and all(p in norm for p in required)
        and not any(p in norm for p in forbidden)
    }


MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files, to deal in the Software.
The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software."""

BSD2 = """Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
1. Redistributions of source code must retain the above copyright notice.
2. Redistributions in binary form must reproduce the above copyright notice."""

BSD3_NEITHER = (
    BSD2
    + """
3. Neither the
name of the copyright holder may be used to endorse or promote
products derived from this software without specific prior written permission."""
)

BSD4 = (
    BSD2
    + """
3. All advertising
materials mentioning features or use of this software must display an acknowledgement.
4. Neither the name of the University may be used to endorse or promote
products derived from this software without specific prior written permission."""
)


def _prefix(text: str, marker: str) -> str:
    return "\n".join(marker + line for line in text.splitlines())


# Expectation (L4): content lines that merely start with #, ;, --, *, // gain no fingerprint.
# Tolerance: exact, fingerprint == set() for both the old and the new normaliser.
_NON_LICENCE = {
    "markdown-list": "# Notes\n* this software is provided as is\n* use it freely\n## End",
    "sql": "-- this software is provided as is\nSELECT 1;\n-- redistribution and use\n",
    "sql-separators": "--- \n-- this software is provided as is\n---\n--\n",
    "ini": "; Redistribution and use\n[section]\n; in source and binary forms\nkey=1",
    "shell": "#!/bin/sh\n# Permission is hereby granted\necho hi\n# free of charge",
    "cpp": "// to endorse or promote\nint x;\n// products derived from this software\n",
    "c-star": "/*\n * Redistribution and use\n */\nint y; /* in source */\n",
}


@pytest.mark.parametrize("name", sorted(_NON_LICENCE))
def test_l4_comment_like_content_gains_no_match(name):
    text = _NON_LICENCE[name]
    assert la.fingerprint(text) == set() == _old_fingerprint(text)


# Expectation (L4): a licence wrapped in any comment style keeps its own identity (and only it):
# MIT -> MIT, BSD-2 -> BSD-2-Clause, BSD-3 (with "neither the" / "name" split across a marker)
# -> BSD-3-Clause, BSD-4 -> BSD-4-Clause (the advertising forbidden phrase still wins over
# BSD-3 when split across a marker). Tolerance: exact sets.
@pytest.mark.parametrize("marker", ["# ", "#", "; ", "-- ", " * ", "// ", "///", ";;; "])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (MIT, {"MIT"}),
        (BSD2, {"BSD-2-Clause"}),
        (BSD3_NEITHER, {"BSD-3-Clause"}),
        (BSD4, {"BSD-4-Clause"}),
    ],
    ids=["MIT", "BSD2", "BSD3", "BSD4"],
)
def test_l4_wrapped_licence_keeps_its_identity(text, expected, marker):
    assert la.fingerprint(text) == expected
    assert la.fingerprint(_prefix(text, marker)) == expected


# Expectation (L4): stripping never joins words (the line break stays), and a "--- " separator
# or a "**bold**" line start does not glue text together. Tolerance: exact strings.
def test_l4_stripping_does_not_join_words():
    assert la.normalize_text("foo\n#bar") == "foo bar"
    assert la.normalize_text("foo\n--bar") == "foo bar"
    assert la.normalize_text("foo\n--- \nbar") == "foo - bar"
    assert la.normalize_text("end */next") == "end next"
    assert la.normalize_text("foo\n**bold** text") == "foo bold** text"


# Expectation (L4): normalize_text feeds only fingerprint(); notice generation keys texts by
# its own whitespace normalisation (generate_notices.text_key), so stripping cannot change the
# notices. Tolerance: exact (source inspection).
def test_l4_normalize_text_is_used_only_by_fingerprint():
    audit = (ROOT / "scripts" / "license_audit.py").read_text(encoding="utf-8")
    notices = (ROOT / "scripts" / "generate_notices.py").read_text(encoding="utf-8")
    assert audit.count("normalize_text(") == 2  # the definition and the call in fingerprint()
    assert "normalize_text" not in notices and "fingerprint" not in notices


# Expectation (L4): over every licence text installed in this environment (license_audit's own
# discovery: read_dist_info over importlib.metadata distributions; every license_files entry
# and every free-text License field that fingerprint() is applied to), old and new fingerprints
# differ only where the old one missed the text's own licence. Measured on 2026-12-10
# (--all-extras --all-groups): 266 texts, 2 changes, both from no match to the correct id.
_KNOWN_FIXES = {
    ("numpy", "licenses/numpy/ma/LICENSE"): {"BSD-3-Clause"},
    ("pyzmq", "licenses/licenses/LICENSE.libsodium.txt"): {"ISC"},
}


def test_l4_installed_texts_change_only_where_old_detection_missed():
    seen: dict[str, object] = {}
    for d in im.distributions():
        seen.setdefault(la.normalize_name(d.metadata["Name"]), d)
    changed = {}
    n = 0
    for d in seen.values():
        info = la.read_dist_info(d)
        texts = dict(info.license_files)
        lf = (info.license_field or "").strip()
        if "\n" in lf or len(lf) > 120:
            texts["<License field>"] = lf
        for path, text in texts.items():
            n += 1
            old, new = _old_fingerprint(text), la.fingerprint(text)
            if old != new:
                changed[(la.normalize_name(info.name), path)] = (old, new)
    assert n > 100, n
    for key, (old, new) in changed.items():
        assert old == set(), (key, old, new)  # never a change from one match to another
        assert _KNOWN_FIXES.get(key) == new, (key, new)
