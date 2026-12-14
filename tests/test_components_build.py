"""Build/packaging scripts (scripts/components) and the committed catalogue (design §10, §11).

The catalogue checks run on the committed definitions (packaging/components/*.json) and measured
fragments (packaging/components/built/*.json): the manifests ``make_index.py`` would publish must
parse, match the JSON Schema, carry corresponding source for every GPL binary platform, and
record licence verdicts that the current licences/policy.toml still gives.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
from _build_host import build_host_only

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))

import _common  # noqa: E402
import binscan  # noqa: E402
import build_solver  # noqa: E402
import build_wheelset  # noqa: E402
import licence_recheck  # noqa: E402
import make_index  # noqa: E402
import sign_test  # noqa: E402

from aeroforge.components.model import Manifest, is_copyleft  # noqa: E402
from aeroforge.components.wheels import install_wheelset  # noqa: E402

PACKAGING = ROOT / "packaging" / "components"


# ---------------------------------------------------------------------------------------------
# filter_wheel: excluded data is removed and RECORD stays valid
# ---------------------------------------------------------------------------------------------
def _hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _wheel(d: Path, files: dict[str, bytes]) -> Path:
    name, ver = "demo", "1.0"
    di = f"{name}-{ver}.dist-info"
    files = {**files, f"{di}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\nLicense-Expression: MIT\n".encode(),
             f"{di}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for n, data in files.items():
        w.writerow([n, _hash(data), len(data)])
    w.writerow([f"{di}/RECORD", "", ""])
    p = d / f"{name}-{ver}-py3-none-any.whl"
    with zipfile.ZipFile(p, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
        z.writestr(f"{di}/RECORD", buf.getvalue())
    return p


def test_filter_wheel_removes_paths_and_rewrites_record(tmp_path: Path) -> None:
    src = _wheel(tmp_path, {"demo/__init__.py": b"X = 1\n", "demo/db/a.dat": b"a" * 10,
                            "demo/db/b.dat": b"b" * 20, "demo/keep.csv": b"k\n"})
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    out = out_dir / src.name
    removed = build_wheelset.filter_wheel(src, out, [{"path": "demo/db/", "reason": "unlicensed"}])
    assert sorted(r["path"] for r in removed) == ["demo/db/a.dat", "demo/db/b.dat"]
    assert all(r["reason"] == "unlicensed" and len(r["sha256"]) == 64 for r in removed)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        record = z.read("demo-1.0.dist-info/RECORD").decode()
    assert not any(n.startswith("demo/db/") for n in names)
    assert "demo/db/" not in record and "demo/keep.csv" in record
    # The production installer accepts the filtered wheel (RECORD validation on).
    ws = tmp_path / "ws"
    (ws / "wheels").mkdir(parents=True)
    (ws / "wheels" / out.name).write_bytes(out.read_bytes())
    (ws / "wheelset.json").write_text(json.dumps({"format": "aeroforge.wheelset",
                                                  "python": {"implementation": "cpython", "version": "3.13"},
                                                  "wheels": [{"file": out.name, "name": "demo", "version": "1.0",
                                                              "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                                                              "size": out.stat().st_size}]}))
    install_wheelset(ws, tmp_path / "tree", max_bytes=1 << 20)
    assert (tmp_path / "tree" / "site-packages" / "demo" / "keep.csv").exists()
    assert not (tmp_path / "tree" / "site-packages" / "demo" / "db").exists()


def test_filter_wheel_fails_when_an_excluded_path_is_missing(tmp_path: Path) -> None:
    src = _wheel(tmp_path, {"demo/__init__.py": b""})
    with pytest.raises(SystemExit, match="not found"):
        build_wheelset.filter_wheel(src, tmp_path / "o.whl", [{"path": "demo/renamed_db/", "reason": "x"}])


def test_policy_excludes_match_whole_paths_and_are_summarised_once(tmp_path: Path) -> None:
    """licenses/policy.toml ``bundle_exclude`` entries are applied by the wheel-set build with the
    policy's reason. They match a path or a directory, never a name prefix (unlike definition
    excludes), and each removed file is counted under the first exclude that removed it."""
    src = _wheel(tmp_path, {"demo/__init__.py": b"", "demo/libm.dylib": b"m" * 5, "demo/libm.dylib.txt": b"t",
                            "demo/inc/metis/a.h": b"a", "demo/inc/b.h": b"b"})
    pol = build_wheelset.la.Policy.from_dict({
        "allowed": {"permissive": {"ids": ["MIT"]}}, "override": [{
            "ecosystem": "python", "name": "demo", "versions": ["1.0"], "expression": "MIT",
            "evidence": "test", "bundle_exclude": [
                {"path": "demo/libm.dylib", "reason": "non-free"},
                {"path": "demo/inc/", "reason": "headers"},
                {"path": "demo/inc/metis/", "reason": "metis headers"}]}]}, lock_path=None)
    excl = build_wheelset.policy_excludes(pol, "demo", "1.0")
    assert excl[0]["reason"] == "licenses/policy.toml bundle_exclude: non-free"
    out = tmp_path / "o" / src.name
    out.parent.mkdir()
    removed = build_wheelset.filter_wheel(src, out, excl)
    assert sorted(r["path"] for r in removed) == ["demo/inc/b.h", "demo/inc/metis/a.h", "demo/libm.dylib"]
    with zipfile.ZipFile(out) as z:
        assert "demo/libm.dylib.txt" in z.namelist()
    summary = {r["path"]: r["files"] for r in build_wheelset._removal_summary(removed, excl)}
    assert summary == {"demo/libm.dylib": 1, "demo/inc/": 2, "demo/inc/metis/": 0}


def test_glibc_floor_from_symbol_versions() -> None:
    dump = "0 DF *UND* 0 (GLIBC_2.17) memcpy\n0 DF *UND* 0 (GLIBC_2.38) __isoc23_strtol\n0 (GLIBC_2.34) x\n"
    assert build_solver._glibc_floor(dump) == "2.38"
    assert build_solver._glibc_floor("") == "0"


def test_sign_test_refuses_directories_outside_tools_and_temp(tmp_path: Path) -> None:
    assert sign_test.allowed(tmp_path)
    assert sign_test.allowed(ROOT / ".tools" / "components-build" / "x")
    assert not sign_test.allowed(ROOT / "packaging" / "components")
    with pytest.raises(SystemExit, match="refusing"):
        sign_test.main([str(ROOT / "packaging" / "components")])


def test_sign_test_refuses_the_repos_own_directories_when_the_checkout_is_in_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A fresh clone under the temp directory: everything in it is "under temp", but only its
    # .tools/ may be test-signed.
    clone = tmp_path / "aeroforge"
    monkeypatch.setattr(sign_test, "ROOT", clone)
    assert sign_test.allowed(clone / ".tools" / "components-build" / "x")
    assert not sign_test.allowed(clone / "packaging" / "components")
    assert not sign_test.allowed(clone)
    assert sign_test.allowed(tmp_path / "elsewhere")
    with pytest.raises(SystemExit, match="refusing"):
        sign_test.main([str(clone / "packaging" / "components")])


def test_sign_test_refuses_a_differently_cased_path_to_a_checkout_in_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = tmp_path / "aeroforge"
    (clone / "packaging" / "components").mkdir(parents=True)
    (clone / ".tools").mkdir()
    if not (tmp_path / "AEROFORGE").exists():
        pytest.skip("case-sensitive filesystem: a differently cased path is another directory")
    monkeypatch.setattr(sign_test, "ROOT", clone)
    for spelt in ("AeroForge", "AEROFORGE"):
        assert not sign_test.allowed(tmp_path / spelt / "packaging" / "components")
        assert not sign_test.allowed(tmp_path / spelt)
    assert sign_test.allowed(tmp_path / "AeroForge" / ".tools" / "x")
    assert sign_test.allowed(clone / ".tools" / "x")


# ---------------------------------------------------------------------------------------------
# The committed catalogue
# ---------------------------------------------------------------------------------------------
def _fragments() -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for p in sorted((PACKAGING / "built").glob("*.json")):
        f = json.loads(p.read_text())
        groups.setdefault(f"{f['component']}{'+test' if f.get('test_policy') else ''}", []).append(f)
    return groups


def test_every_definition_has_measured_fragments() -> None:
    defs = {p.stem for p in PACKAGING.glob("*.json")} - {"platform-policy"}  # D5 policy, not a definition
    assert defs == {"xfoil", "avl", "neuralfoil", "aeroforge-benchmarks", "cad"}
    have = {k.split("+")[0] for k in _fragments()}
    assert defs == have


@pytest.mark.parametrize("key", sorted(_fragments()))
def test_catalogue_manifest_is_valid(key: str) -> None:
    frags = _fragments()[key]
    cid = key.split("+")[0]
    m = make_index.manifest(_common.load_definition(cid), frags)
    parsed = Manifest.parse(m)
    jsonschema = pytest.importorskip("jsonschema", reason="dev dependency (uv sync --all-groups)")
    schema = json.loads((ROOT / "schemas" / "component-manifest.schema.json").read_text())
    errors = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(m)]
    assert not errors
    if parsed.kind == "solver-binary" and is_copyleft(parsed.licence["expression"]):
        payload_plats = {a.platform_tag for a in parsed.payloads()}
        toolchain_plats = {a.platform_tag for a in parsed.sources() if a.toolchain}
        assert payload_plats == toolchain_plats, "every GPL binary platform needs its toolchain source"
        assert any(a.platform_tag == "any" and not a.toolchain for a in parsed.sources())
        for f in frags:
            facts = f["provenance"]["facts"]
            assert facts["dynamic_libraries"], "linkage must be recorded"
            assert not any("gfortran" in d or "quadmath" in d for d in facts["dynamic_libraries"])
            assert "GNU release signature good" in facts["gcc_source"]["verification"]


@pytest.mark.parametrize("cid", ["xfoil", "avl", "aeroforge-benchmarks"])
def test_recorded_override_verdicts_still_hold(cid: str) -> None:
    d = _common.load_definition(cid)
    ov = d["licence"]["override"]
    now = _common.override_verdict(ov["ecosystem"], ov["name"], ov["version"])
    for f in _fragments()[cid]:
        assert (f["licence"]["verdict"], f["licence"]["expression"]) == (now["verdict"], now["expression"])
        assert now["verdict"] in ("pass", "accepted")


def test_neuralfoil_strict_verdict_and_data_exclusions() -> None:
    f = _fragments()["neuralfoil"][0]
    assert f["test_policy"] is None
    # Strict semantics (design §7): the component verdict is the worst wheel verdict.
    rank = {"pass": 0, "accepted": 1, "needs-review": 2, "violation": 3}
    worst = max((w["verdict"] for w in f["licence"]["wheels"]), key=rank.__getitem__)
    assert f["licence"]["verdict"] == worst
    # A recorded verdict may be stricter than the current policy (a later acceptance needs a
    # rebuild to take effect, which is safe), never more permissive: a wheel recorded as
    # installable must not be under a needs-review override now.
    policy = _common.la.Policy.load(_common.POLICY)
    for w in f["licence"]["wheels"]:
        o = policy.find_override("python", w["name"], w["version"])
        if w["verdict"] in ("pass", "accepted") and o is not None:
            assert o.status != "needs-review", f"{w['name']} is needs-review now: rebuild the wheel set"
    # UIUC coordinates and the other unlicensed data are removed from the AeroSandbox wheel.
    asb = next(i for i in f["provenance"]["inputs"] if i["file"].startswith("aerosandbox-"))
    assert asb["modified"] and asb["upstream"]["sha256"] != asb["sha256"]
    summary = {r["path"]: r for r in asb["removed"]}
    for ex in _common.load_definition("neuralfoil")["build"]["exclude"]["aerosandbox"]:
        assert summary[ex["path"]]["files"] >= 1, ex["path"]
    assert summary["aerosandbox/geometry/airfoil/airfoil_database/"]["files"] > 2000
    # isa_table.csv (required by `import aerosandbox`) is kept: only the sample values go
    assert summary["aerosandbox/atmosphere/isa_data/isa_sample_values.csv"]["files"] == 1
    test = _fragments().get("neuralfoil+test")
    if test:
        assert "TEST ONLY" in test[0]["test_policy"]
        assert test[0]["artifacts"][0]["name"].endswith("-testpolicy.wheelset.tar")


def test_make_index_skips_blocked_and_test_policy_fragments(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    # Production mode: test-policy fragments are ignored and a blocked set is left out;
    # artifacts are not needed for this because nothing installable references them.
    built = tmp_path / "built"
    built.mkdir()
    test = PACKAGING / "built" / "neuralfoil-macos-aarch64-testpolicy.json"
    (built / test.name).write_bytes(test.read_bytes())
    rc = make_index.main(["--built", str(built), "--out", str(tmp_path / "out"), "--version", "1",
                          "--artifacts", str(tmp_path)])
    assert rc == 0
    assert json.loads((tmp_path / "out" / "index.json").read_text())["components"] == []
    # Since the casadi and matplotlib reviews (#60) no committed wheel set is blocked, so the skip
    # is shown with a fragment recorded as needs-review (its licence re-check stubbed out).
    frag = json.loads((PACKAGING / "built" / "neuralfoil-macos-aarch64.json").read_text())
    frag["licence"]["verdict"] = "needs-review"
    (built / "neuralfoil-macos-aarch64.json").write_text(json.dumps(frag))
    monkeypatch.setattr(make_index.licence_recheck, "fragment_drift", lambda f, **kw: [])
    rc = make_index.main(["--built", str(built), "--out", str(tmp_path / "out2"), "--version", "1",
                          "--artifacts", str(tmp_path)])
    assert rc == 0
    assert json.loads((tmp_path / "out2" / "index.json").read_text())["components"] == []


# ---------------------------------------------------------------------------------------------
# D5 / D8: static-link declaration check, release eligibility, policy file
# ---------------------------------------------------------------------------------------------
_DECLARED = [
    {"name": "plot", "archive": r"libPlt\w*\.a$", "licence": "LGPL-2.1-or-later", "licence_files": ["COPYING.LIB"]},
    {"name": "libgfortran", "flag": "-static-libgfortran", "licence": "GPL-3.0-or-later WITH GCC-exception-3.1",
     "licence_files": ["licences/gcc/COPYING3"]},
]


def test_static_link_check_records_declared_and_refuses_undeclared(tmp_path: Path) -> None:
    src = tmp_path / "src"
    for d in ("src", "plotlib", "eispack"):
        (tmp_path / d).mkdir()
    (tmp_path / "plotlib" / "libPlt_gDP.a").write_bytes(b"!<arch>\n")
    (tmp_path / "eispack" / "libeispack.a").write_bytes(b"!<arch>\n")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{src}\tgfortran -c -O2 a.f\n"
                   f"{src}\tgfortran -print-file-name=libquadmath.a\n"
                   f"{src}\tgfortran -o prog a.o ../plotlib/libPlt_gDP.a -static-libgfortran\n")
    assert build_solver.check_static_links(log, _DECLARED) == {"link_lines": 1, "used": ["libgfortran", "plot"],
                                                               "linker_map_archives": []}
    for extra in ("../eispack/libeispack.a", "-static-libstdc++", "-Wl,-Bstatic", "-static"):
        log.write_text(f"{src}\tgfortran -o prog a.o ../plotlib/libPlt_gDP.a {extra}\n")
        with pytest.raises(SystemExit, match=r"not declared in build\.static_libraries"):
            build_solver.check_static_links(log, _DECLARED)
    log.write_text("gfortran -c a.f\n")
    with pytest.raises(SystemExit, match="no link step"):
        build_solver.check_static_links(log, _DECLARED)
    with pytest.raises(SystemExit, match="ccwrap was bypassed"):
        build_solver.check_static_links(tmp_path / "missing.txt", _DECLARED)


def test_solver_definitions_declare_licence_texts_for_every_static_library() -> None:
    for cid in ("xfoil", "avl"):
        b = json.loads((PACKAGING / f"{cid}.json").read_text())["build"]
        shipped = {"COPYING", "COPYING.LIB", "NOTICE.txt", *b["gcc_licence_texts"]}
        shipped |= set(b["licence_texts"])
        assert binscan.parse_spdx(b["program_licence"]) is not None
        for s in b["static_libraries"]:
            # a compiled-in source stands alone; a runtime flag also names the archives the
            # linker map shows for it (R3-L1)
            assert ("compiled_source" in s) != ("flag" in s or "archive" in s), s
            assert "archive" in s or "compiled_source" in s, s
            assert s["licence"] and s["licence_files"] and set(s["licence_files"]) <= shipped, s
            # the ids it carries for the expression-coverage rule (R3-L2)
            assert binscan.parse_spdx(s.get("spdx", s["licence"])) is not None, s


@build_host_only
def test_ccwrap_logs_whole_lines_and_drops_m64(tmp_path: Path) -> None:
    import os
    import subprocess

    log = tmp_path / "log"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log), "AEROFORGE_DROP_M64": "1"}
    procs = [subprocess.Popen([str(ROOT / "scripts/components/ccwrap"), "/bin/echo", "-m64", "-O2", f"f{i}.f",
                               *"abcdefghijklmnop"], env=env, stdout=subprocess.DEVNULL) for i in range(40)]
    assert all(p.wait() == 0 for p in procs)
    lines = log.read_text().splitlines()
    assert len(lines) == 40 and all(ln.split("\t")[0] == str(Path.cwd().resolve()) for ln in lines)
    # each line: CWD, the call (19 words, -m64 dropped; shell-quoted since issue #54 F2), and the
    # linker map it asked for (a link)
    import linkcheck

    calls = linkcheck.parse_log(log, every_call=True)
    assert len(calls) == 40 and all(len(argv) == 19 and "-m64" not in argv for _, argv, _ in calls)
    assert all(f["quoting"] == "sh" and f["map"].startswith(f"{log}.map.") for _, _, f in calls)


def test_make_index_skips_release_ineligible_fragments(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    built = tmp_path / "built"
    built.mkdir()
    frag = json.loads((PACKAGING / "built" / "xfoil-macos-aarch64.json").read_text())
    frag["provenance"]["facts"]["release_eligible"] = False
    frag["provenance"]["facts"]["policy_problems"] = ["declared macOS floor 26.0 is above the policy maximum 15.0"]
    (built / "xfoil-macos-aarch64.json").write_text(json.dumps(frag))
    rc = make_index.main(["--built", str(built), "--out", str(tmp_path / "out"), "--version", "1",
                          "--artifacts", str(tmp_path)])
    assert rc == 0
    assert json.loads((tmp_path / "out" / "index.json").read_text())["components"] == []
    assert "skip xfoil-macos-aarch64.json: declared macOS floor 26.0" in capsys.readouterr().out


def test_check_release_uses_the_committed_policy_unless_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import check_release

    other = tmp_path / "policy.json"
    other.write_text(json.dumps({"format": "aeroforge-platform-policy/1", "max_floor": {"macos": "99.0"}}))
    assert check_release.main(["--keyset", str(tmp_path / "k.json"), "--platform-policy", str(other),
                               str(tmp_path)]) == 1
    assert "only a --test release" in capsys.readouterr().out


# ---------------------------------------------------------------------------------------------
# Platform minimums: the platform policy equals the highest floor any catalogued build needs
# ---------------------------------------------------------------------------------------------
def _floors_of(frag: dict) -> dict[str, list[str]]:
    """Every floor a build fragment declares or measured, per policy key."""
    out: dict[str, list[str]] = {"macos": [], "glibc": [], "windows": []}
    for a in frag["artifacts"]:
        if a["role"] == "payload" and isinstance(a["platform"], dict):
            out["macos"] += [a["platform"]["macos_min"]] if a["platform"].get("macos_min") else []
            out["glibc"] += [a["platform"]["libc_min"]] if a["platform"].get("libc_min") else []
    facts = frag["provenance"]["facts"]
    out["macos"] += [v for v in (facts.get("macos_min"), facts.get("binary_minos")) if v]
    out["macos"] += list((facts.get("runtime_minos") or {}).values())
    out["glibc"] += [facts["glibc_min"]] if facts.get("glibc_min") else []
    scan = facts.get("relocation_scan") or {}
    for key, fact in (("macos", "measured_macos_min"), ("glibc", "measured_glibc_min"),
                      ("windows", "measured_windows_min")):
        out[key] += [scan[fact]] if scan.get(fact) else []
    return out


def test_policy_equals_the_measured_catalogue_floor() -> None:
    """Fails if a shipped build needs a newer OS than the policy, or the policy asks for more.

    The policy (packaging/components/platform-policy.json) is the single source of truth for the
    supported OS minimums. The desktop app's ``minimumSystemVersion``, ``MIN_MACOS`` and
    Linux baseline must equal it; that side is asserted on feat/desktop when it merges.
    """
    import binscan

    policy = binscan.load_policy(binscan.POLICY_FILE)["max_floor"]
    seen: dict[str, list[tuple[str, str]]] = {"macos": [], "glibc": [], "windows": []}
    for p in sorted((PACKAGING / "built").glob("*.json")):
        for key, vals in _floors_of(json.loads(p.read_text())).items():
            seen[key] += [(v, p.name) for v in vals]
    for key, vals in seen.items():
        over = [(v, n) for v, n in vals if key not in policy or binscan._vkey(v) > binscan._vkey(policy[key])]
        assert not over, f"{key}: builds need more than the policy allows: {over}"
        if key in policy:
            assert vals, f"policy sets a {key} floor but no catalogued build measures one"
            top = max((v for v, _ in vals), key=binscan._vkey)
            assert binscan._vkey(top) == binscan._vkey(policy[key]), \
                f"{key}: policy {policy[key]} is above the highest measured floor {top} (must be equal)"


def test_committed_floor_measurement_agrees_with_the_policy() -> None:
    import binscan

    doc = json.loads((ROOT / "validation" / "reports" / "components-platform-floors.json").read_text())
    policy = binscan.load_policy(binscan.POLICY_FILE)["max_floor"]
    assert {k: v["max"] for k, v in doc["summary"].items()} == policy


# ---------------------------------------------------------------------------------------
# Committed fragments match the sources they were built from (round-4 verification, O1)
# ---------------------------------------------------------------------------------------
# issue #54 F5: fragments also record the artifact writers (publish.py, archive.py)
_FRAGMENT_SOURCES = ("scripts/components/", "packaging/components/", "python/aeroforge/components/")


def _lock_packages() -> dict[str, list[str]]:
    import tomllib

    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return {p["name"]: [p["version"], json.dumps(p)] for p in lock["package"]}


@pytest.mark.parametrize("frag", sorted(p.name for p in (PACKAGING / "built").glob("*.json")))
def test_fragments_match_the_sources_they_record(frag: str) -> None:
    """A fragment records the SHA-256 of every build script and definition it was built with,
    its licence inputs and verdict and, for a wheel set, the uv.lock wheels and runtime versions.
    A source edited after the build (even a comment) makes the payload and source artifacts of
    a rebuild differ from the fragment, so the fragment must be rebuilt (round 4: a comment edit
    to binscan.py after the build went unnoticed)."""
    d = json.loads((PACKAGING / "built" / frag).read_text())
    files = d["provenance"]["recipe"]["files"]
    ours = [f for f in files if f["path"].startswith(_FRAGMENT_SOURCES)]
    assert ours, frag  # every fragment records its build script and definition
    assert any(f["path"].startswith("packaging/components/") for f in ours), frag
    for f in ours:
        assert hashlib.sha256((ROOT / f["path"]).read_bytes()).hexdigest() == f["sha256"], (
            f"{frag}: {f['path']} changed since the build; rebuild the fragment")
    # The policy's SHA-256 is provenance only: a policy edit invalidates the fragment only if the
    # current policy decides its licence differently (verdict, expression or reasons), re-judged
    # from the licence inputs the build recorded (licence_recheck.py).
    assert re.fullmatch(r"[0-9a-f]{64}", d["licence"]["policy_sha256"]), frag
    drift = licence_recheck.fragment_drift(d)
    assert not drift, f"{frag}: " + "\n".join(drift)
    if "inputs" in d["provenance"]:  # wheel set: its wheels and the runtime it targets are locked
        pkgs = _lock_packages()
        for w in d["provenance"]["inputs"]:
            name = w["file"].split("-")[0].lower().replace("_", "-")
            assert name in pkgs and w["upstream"]["sha256"] in pkgs[name][1], (frag, w["file"])
        for name, version in d["requires"]["python"]["runtime_provides"].items():
            assert pkgs[name][0] == version, (frag, name, version)
