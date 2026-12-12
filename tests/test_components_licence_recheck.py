"""Fragment licences are re-judged under the current policy, not pinned to its SHA-256.

A policy edit that does not change what the policy decides for a component (another package's
override, a new allowed id, the ``bundling`` field on an unrelated override) leaves every
fragment valid; one that changes a recorded verdict, expression or reasons fails the fragment
gate (``licence_recheck.fragment_drift``), ``make_index.py`` and ``check_release.py`` with
"rebuild the fragment".
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402
import check_release  # noqa: E402
import licence_recheck as lr  # noqa: E402
import make_index  # noqa: E402
from components_helpers import Publisher  # noqa: E402

BUILT = ROOT / "packaging" / "components" / "built"
FRAGMENTS = sorted(p.name for p in BUILT.glob("*.json"))
POLICY_TEXT = _common.POLICY.read_text()

UNRELATED_OVERRIDE = '''
[[override]]
ecosystem = "python"
name = "zz-unrelated-test-package"
versions = ["1.0"]
expression = "MIT"
evidence = "test: an override for a package no component ships"
'''


def _frag(name: str) -> dict:
    return json.loads((BUILT / name).read_text())


def _write(tmp_path: Path, text: str, name: str = "policy.toml") -> Path:
    p = tmp_path / name
    p.write_text(text)
    assert lr.load_policy(p) is not None  # a valid policy
    return p


def _unrelated_edit(text: str) -> str:
    """Edits that decide nothing about any committed component."""
    text = text.replace('[allowed.permissive]\nids = [\n', '[allowed.permissive]\nids = [\n  "Zlib-acknowledgement",\n', 1)
    i = text.index('name = "scipy"\n')
    text = text[:i] + text[i:].replace('expression = ', 'bundling = "needs-review"\nexpression = ', 1)
    return text + UNRELATED_OVERRIDE


def _without_allowed(text: str, spdx: str) -> str:
    """``text`` with ``spdx`` removed from every [allowed.*] list (a verdict-changing edit)."""
    out, table, dropped = [], "", 0
    for line in text.splitlines(keepends=True):
        if re.match(r"^\[", line):
            table = line
        if table.startswith("[allowed.") and re.match(rf'^\s*"{re.escape(spdx)}",', line):
            dropped += 1
            continue
        out.append(line)
    assert dropped, spdx
    return "".join(out)


def _relied_on(frag: dict) -> str:
    """An allowed id the fragment's verdict relies on."""
    allowed = set().union(*lr.load_policy().categories.values())
    return next(t for t in re.findall(r"[A-Za-z0-9.+-]+", frag["licence"]["expression"])
                if t in allowed and t not in ("AND", "OR", "WITH"))


# ---- the fragment gate -----------------------------------------------------------------------
@pytest.mark.parametrize("name", FRAGMENTS)
def test_unrelated_policy_edit_keeps_the_fragment_valid(tmp_path: Path, name: str) -> None:
    pol = _write(tmp_path, _unrelated_edit(POLICY_TEXT))
    assert hashlib.sha256(pol.read_bytes()).hexdigest() != _frag(name)["licence"]["policy_sha256"]
    assert lr.fragment_drift(_frag(name), policy_path=pol) == []


@pytest.mark.parametrize("name", FRAGMENTS)
def test_removing_an_allowed_id_the_fragment_relies_on_fails_it(tmp_path: Path, name: str) -> None:
    frag = _frag(name)
    spdx = _relied_on(frag)
    pol = _write(tmp_path, _without_allowed(POLICY_TEXT, spdx))
    drift = lr.fragment_drift(frag, policy_path=pol)
    assert drift and all(p.endswith("; rebuild the fragment") for p in drift), drift
    assert any(spdx in p for p in drift), drift


def test_fragment_gate_uses_the_shared_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The gate test calls fragment_drift with the committed policy (no other pinning)."""
    import test_components_build as gate

    seen = []
    monkeypatch.setattr(gate.licence_recheck, "fragment_drift", lambda d: seen.append(d["component"]) or ["x; rebuild the fragment"])
    with pytest.raises(AssertionError, match="rebuild the fragment"):
        gate.test_fragments_match_the_sources_they_record("xfoil-macos-aarch64.json")
    assert seen == ["xfoil"]


def test_matplotlib_bundling_review_keeps_the_hosted_wheel_at_needs_review(tmp_path: Path) -> None:
    """AeroForge hosts the wheels of a set, so ``bundling = "needs-review"`` applies. Since the
    bundling review was resolved (#60) the hosted matplotlib is accepted; putting the review back
    changes the recorded verdict, so the fragment must be rebuilt."""
    frag = _frag("neuralfoil-macos-aarch64.json")
    mpl = next(w for w in frag["licence"]["wheels"] if w["name"] == "matplotlib")
    assert mpl["verdict"] == "accepted" and lr.BUNDLING_REASON not in mpl["reasons"]
    text = POLICY_TEXT
    i = text.index('name = "matplotlib"\n')
    text = text[:i] + text[i:].replace("accepted = true\n", 'accepted = true\nbundling = "needs-review"\n', 1)
    drift = lr.fragment_drift(frag, policy_path=_write(tmp_path, text))
    assert any("matplotlib 3.11.2: licence verdict under the current licenses/policy.toml is 'needs-review', "
               "recorded 'accepted'; rebuild the fragment" in p for p in drift), drift
    # the test-policy build accepts matplotlib for installation tests either way
    assert lr.fragment_drift(_frag("neuralfoil-macos-aarch64-testpolicy.json"),
                             policy_path=_write(tmp_path, text, "p2.toml")) == []


def test_bundle_exclude_paths_are_checked_against_each_hosted_wheel(tmp_path: Path) -> None:
    """A wheel set carries casadi and matplotlib only without the policy's ``bundle_exclude``
    paths. The build records which paths it checked; a path added later was not checked, so the
    fragment must be rebuilt. A wheel that still holds an excluded path is needs-review."""
    frag = _frag("neuralfoil-macos-aarch64.json")
    cas = next(w for w in frag["licence"]["wheels"] if w["name"] == "casadi")
    checked = cas["licence_inputs"]["bundle_exclude"]
    assert len(checked["checked"]) > 100 and checked["present"] == []
    assert cas["verdict"] == "pass" or cas["verdict"] == "accepted"
    text = POLICY_TEXT
    i = text.index('name = "casadi"\n')
    j = text.index("bundle_exclude = [\n", i) + len("bundle_exclude = [\n")
    text = text[:j] + '  { path = "casadi/zz_added_later.dylib", reason = "test" },\n' + text[j:]
    drift = lr.fragment_drift(frag, policy_path=_write(tmp_path, text))
    assert any("casadi 3.8.2: licence verdict under the current licenses/policy.toml is 'needs-review'" in p
               for p in drift), drift
    pol = lr.la.Policy.load(_write(tmp_path, text, "p2.toml"))
    info = lr._recorded_info(cas)
    out = lr.wheel_outcome(info, pol)
    assert out["verdict"] == "needs-review"
    assert any("1 path(s) were not checked against this wheel (casadi/zz_added_later.dylib)" in r
               for r in out["reasons"])
    # the same check on a wheel's own member list: an excluded file still inside blocks
    info.members, info.excluded = ["casadi/libcoinmetis.dylib", "casadi/__init__.py"], None
    out = lr.wheel_outcome(info, lr.load_policy())
    assert out["verdict"] == "needs-review"
    assert any("the wheel still contains 1 excluded path(s) (casadi/libcoinmetis.dylib" in r for r in out["reasons"])


def test_conditional_overrides_need_the_definition_to_say_how_they_are_met(tmp_path: Path) -> None:
    """cadquery-ocp and vtk are ``accepted-with-conditions``: their wheels are accepted in the
    ``cad`` set only because cad.json states how the component meets the conditions. Without that
    statement they are needs-review and the recorded fragment no longer matches."""
    frag = _frag("cad-macos-aarch64.json")
    assert frag["licence"]["verdict"] == "accepted"
    pk = tmp_path / "packaging"
    pk.mkdir()
    defn = json.loads((ROOT / "packaging" / "components" / "cad.json").read_text())
    assert set(defn["build"]["licence_conditions_met"]) == {"cadquery-ocp", "vtk"}
    del defn["build"]["licence_conditions_met"]["vtk"]
    (pk / "cad.json").write_text(json.dumps(defn))
    drift = lr.fragment_drift(frag, packaging=pk)
    assert any("vtk 9.6.2: licence verdict under the current licenses/policy.toml is 'needs-review', "
               "recorded 'accepted'" in p for p in drift), drift
    assert not any("cadquery-ocp" in p for p in drift), drift
    vtk = next(w for w in frag["licence"]["wheels"] if w["name"] == "vtk")
    out = lr.wheel_outcome(lr._recorded_info(vtk), lr.load_policy(), {})
    assert out["verdict"] == "needs-review" and lr.CONDITIONS_REASON in out["reasons"]
    # the reviewed wheel is pinned by tag and RECORD digest: another build of it is needs-review
    other = copy.deepcopy(vtk)
    other["licence_inputs"]["record_digest"] = "0" * 64
    out = lr.wheel_outcome(lr._recorded_info(other), lr.load_policy(), lr.conditions_met_of("cad"))
    assert out["verdict"] == "needs-review"
    assert any("matches no reviewed wheel" in r for r in out["reasons"]), out["reasons"]


def test_override_evidence_is_part_of_the_recorded_reasons(tmp_path: Path) -> None:
    """The release shows the override's evidence among the reasons: rewording it needs a rebuild
    of that component only."""
    text = POLICY_TEXT
    i = text.index('[[override]]\necosystem = "component"\nname = "xfoil"\n')
    j = text.index('evidence = """\n', i) + len('evidence = """\n')
    pol = _write(tmp_path, text[:j] + "Reworded. " + text[j:])
    assert any("reasons" in p for p in lr.fragment_drift(_frag("xfoil-macos-aarch64.json"), policy_path=pol))
    assert lr.fragment_drift(_frag("avl-macos-aarch64.json"), policy_path=pol) == []


def test_missing_inputs_and_unknown_test_policies_are_refused() -> None:
    frag = _frag("neuralfoil-macos-aarch64.json")
    old = copy.deepcopy(frag)
    del old["licence"]["wheels"][3]["licence_inputs"]
    assert "no recorded licence inputs" in lr.fragment_drift(old)[0]
    test = _frag("neuralfoil-macos-aarch64-testpolicy.json")
    del test["licence"]["test_accept"]
    assert "without recorded test_accept" in lr.fragment_drift(test)[0]
    other = _frag("xfoil-macos-aarch64.json")
    other["provenance"]["recipe"]["files"] = [f for f in other["provenance"]["recipe"]["files"]
                                              if f["path"] != "packaging/components/xfoil.json"]
    assert any("differs from the one the build recorded" in p for p in lr.fragment_drift(other))


def test_recorded_wheel_inputs_reproduce_the_recorded_verdicts() -> None:
    """Under the policy the build used, the recorded inputs give exactly the recorded licence."""
    base = {"license_expression", "license_field", "classifiers", "license_files"}
    wheel = {"wheel_tags", "record_digest", "record_files", "bundle_exclude"}
    for name in ("neuralfoil-macos-aarch64.json", "neuralfoil-macos-aarch64-testpolicy.json",
                 "cad-macos-aarch64.json"):
        frag = _frag(name)
        assert all(set(w["licence_inputs"]) == base | wheel for w in frag["licence"]["wheels"])
        met = lr.conditions_met_of(frag["component"])
        now = [lr.wheel_outcome(lr._recorded_info(w), lr.policy_for(frag), met) for w in frag["licence"]["wheels"]]
        assert lr.wheelset_outcome(now) == {k: frag["licence"][k] for k in ("verdict", "expression", "reasons")}


def test_override_outcome_matches_the_build_function() -> None:
    pol = lr.load_policy()
    for cid in ("xfoil", "avl", "aeroforge-benchmarks"):
        ov = _common.load_definition(cid)["licence"]["override"]
        assert lr.override_outcome(ov, pol) == _common.override_verdict(ov["ecosystem"], ov["name"], ov["version"])
    missing = {"ecosystem": "component", "name": "no-such", "version": "1"}
    assert lr.override_outcome(missing, pol) == _common.override_verdict("component", "no-such", "1")


def test_test_policy_text_accepts_only_the_named_overrides() -> None:
    import tomllib

    # casadi is resolved on its allowed licence (no review-list licence, no `accepted` flag) since
    # #60: nothing to accept for a test, so naming it is refused like any other such override.
    with pytest.raises(ValueError, match="neither needs-review nor accepted"):
        lr.test_policy_text(POLICY_TEXT, ["casadi"])
    t = lr.test_policy_text(POLICY_TEXT, ["matplotlib"])
    ov = {o["name"]: o for o in tomllib.loads(t)["override"]}
    assert ov["matplotlib"]["accepted"] and "bundling" not in ov["matplotlib"]
    base = {o["name"]: o for o in tomllib.loads(POLICY_TEXT)["override"]}
    assert {k: v for k, v in ov.items() if k != "matplotlib"} == {k: v for k, v in base.items() if k != "matplotlib"}
    with pytest.raises(ValueError, match="no python"):
        lr.test_policy_text(POLICY_TEXT, ["no-such-package"])
    with pytest.raises(ValueError, match="neither needs-review nor accepted"):
        lr.test_policy_text(POLICY_TEXT, ["scipy"])


# ---- make_index ------------------------------------------------------------------------------
def _xfoil_release_inputs(tmp_path: Path) -> tuple[Path, Path]:
    """Committed xfoil fragments with placeholder artifacts (licence untouched)."""
    built, arts = tmp_path / "built", tmp_path / "arts"
    built.mkdir()
    arts.mkdir()
    for p in BUILT.glob("xfoil-*.json"):
        f = json.loads(p.read_text())
        for a in f["artifacts"]:
            data = f"placeholder {a['name']}".encode()
            (arts / a["name"]).write_bytes(data)
            a["sha256"] = hashlib.sha256(data).hexdigest()
        (built / p.name).write_text(json.dumps(f))
    return built, arts


def _make_index(built: Path, arts: Path, out: Path, *extra: str) -> int:
    return make_index.main(["--built", str(built), "--artifacts", str(arts), "--out", str(out),
                            "--version", "1", "--only", "xfoil", *extra])


def test_make_index_rejudges_licences_under_the_current_policy(tmp_path: Path) -> None:
    built, arts = _xfoil_release_inputs(tmp_path)
    assert _make_index(built, arts, tmp_path / "o1") == 0
    unrelated = _write(tmp_path, _unrelated_edit(POLICY_TEXT), "unrelated.toml")
    assert _make_index(built, arts, tmp_path / "o2", "--test", "--licence-policy", str(unrelated)) == 0
    changed = _write(tmp_path, _without_allowed(POLICY_TEXT, "LGPL-2.1-or-later"), "changed.toml")
    with pytest.raises(SystemExit, match=r"(?s)decides differently.*LGPL-2.1-or-later.*rebuild the fragment"):
        _make_index(built, arts, tmp_path / "o3", "--test", "--licence-policy", str(changed))
    with pytest.raises(SystemExit, match="only a --test index"):
        _make_index(built, arts, tmp_path / "o4", "--licence-policy", str(unrelated))


def test_make_index_refuses_a_fragment_the_committed_policy_now_decides_differently(tmp_path: Path) -> None:
    built, arts = _xfoil_release_inputs(tmp_path)
    for p in built.glob("*.json"):
        f = json.loads(p.read_text())
        f["licence"]["reasons"] = f["licence"]["reasons"][1:]  # as if built under another policy
        p.write_text(json.dumps(f))
    with pytest.raises(SystemExit, match="rebuild the fragment"):
        _make_index(built, arts, tmp_path / "out")


# ---- check_release ---------------------------------------------------------------------------
def _release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Publisher:
    """A signed test release: a wheel set (re-judged from its wheels) and an override-licensed
    dataset (re-judged from its definition's [[override]])."""
    pkg = tmp_path / "packaging"
    pkg.mkdir()
    (pkg / "pywheels.json").write_text(json.dumps({"licence": {"evidence": "per-wheel verdicts"}}))
    defn = (ROOT / "packaging" / "components" / "aeroforge-benchmarks.json").read_bytes()
    (pkg / "aeroforge-benchmarks.json").write_bytes(defn)
    monkeypatch.setattr(_common, "PACKAGING", pkg)
    pub = Publisher(tmp_path / "rel")
    pub.add_wheelset("pywheels", licence={"expression": "MIT", "verdict": "pass",
                                          "reasons": ["afdemo 0.1.0: pass (MIT)"]})
    lic = _frag("aeroforge-benchmarks-any.json")["licence"]
    pub.add_dataset("aeroforge-benchmarks", "0.1.0",
                    licence={k: lic[k] for k in ("expression", "verdict", "reasons")},
                    provenance={"recipe": {"files": [{"path": "packaging/components/aeroforge-benchmarks.json",
                                                      "sha256": hashlib.sha256(defn).hexdigest()}]},
                                "builder": {"host": "pytest"}, "built_at": "2026-12-10T00:00:00Z"})
    pub.publish()
    return pub


def _check(pub: Publisher, *extra: str) -> int:
    return check_release.main(["--test", "--keyset", str(pub.trust_file), *extra, str(pub.out)])


def test_check_release_passes_unrelated_policy_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    pub = _release(tmp_path, monkeypatch)
    assert _check(pub) == 0, capsys.readouterr().out
    out = capsys.readouterr().out
    assert out.count("re-judged under the current policy: same") == 2, out
    pol = _write(tmp_path, _unrelated_edit(POLICY_TEXT))
    assert _check(pub, "--licence-policy", str(pol)) == 0, capsys.readouterr().out


@pytest.mark.parametrize(("spdx", "who"), [("MIT", "pywheels"), ("GPL-3.0-or-later", "aeroforge-benchmarks")])
def test_check_release_fails_when_the_policy_changes_a_released_verdict(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], spdx: str, who: str) -> None:
    pub = _release(tmp_path, monkeypatch)
    pol = _write(tmp_path, _without_allowed(POLICY_TEXT, spdx))
    assert _check(pub, "--licence-policy", str(pol)) == 1
    fails = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("FAIL")]
    assert fails and all(who in ln and ln.endswith("; rebuild the fragment") for ln in fails), fails
    assert any("licence verdict under the current licenses/policy.toml" in ln for ln in fails), fails


def test_check_release_licence_policy_needs_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pol = _write(tmp_path, _unrelated_edit(POLICY_TEXT))
    assert check_release.main(["--keyset", str(tmp_path / "k.json"), "--licence-policy", str(pol),
                               str(tmp_path)]) == 1
    assert "FAIL licence policy: only a --test release" in capsys.readouterr().out


def test_check_release_refuses_a_changed_definition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    pub = _release(tmp_path, monkeypatch)
    d = _common.PACKAGING / "aeroforge-benchmarks.json"
    d.write_text(d.read_text().replace('"summary"', '"summary" ', 1) + "\n")
    assert _check(pub) == 1
    assert "differs from the one the release's recipe recorded; rebuild the fragment" in capsys.readouterr().out
