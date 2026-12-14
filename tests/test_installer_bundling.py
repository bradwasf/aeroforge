"""Installer bundling policy and runtime size reductions (issue #60).

Expectations, fixed before running:

B1 ``license_audit.bundle_blockers`` blocks every package an installer may not carry and names
   it: ``violation``, ``needs-review`` (acknowledged or new), ``accepted-with-conditions``,
   ``bundling = "needs-review"``, and a package that belongs only to an excluded extra.
   ``pass``/``accepted`` packages and packages not installed pass.
B2 With the committed licenses/policy.toml, an installed matplotlib 3.11.2 that still holds
   its unlicensed AFM metrics (``bundle_exclude``; the 2026-12-11 review replaced ``bundling =
   "needs-review"``) blocks the bundle in both tools that build installers:
   ``build_runtime.check_bundle`` and ``installer_notices.python_problems``; the copy stripped by
   ``strip_policy_exclusions`` passes both. Before #60, ``installer_notices`` let it through.
B3 A misspelt ``bundling`` value is a policy load error (fail closed), not a silent clearance.
S1 ``build_runtime.strip_dev_files`` removes upstream test suites, type stubs and the C sources of
   compiled modules with their RECORD lines; it keeps licence files, C sources without a compiled
   sibling, everything a project extension module compiles against (headers, Cython ``.pxd``/
   ``.pxi``/``.pyx``, static libraries, CMake/pkg-config files; docs/modules/graph.md), AeroForge
   and the skipped (RECORD-pinned) packages, and reports one modification per package and rule.
S2 ``build_runtime.needed_libraries`` reads Mach-O load commands and ELF ``DT_NEEDED`` entries,
   and ``strip_interpreter`` removes pip and an unreferenced ``libpython`` but keeps the headers
   and a ``libpython`` that a native file loads.

#66 review follow-ups (expectations fixed before running; each names the mutation it kills):
F1 ``bundle_blockers`` blocks a package with no runtime/extra scope (dependency group only, or
   not in uv.lock), whatever its verdict; the excluded-extras rule compares only runtime/extra
   scopes, so an excluded-extra package that is also in a group still blocks.
F2 (M5, M9) ``build_runtime.main`` stops with SystemExit on a licence blocker and writes no
   RUNTIME.json; the gate receives ``EXCLUDED_EXTRAS`` (which now holds ``cad``) and the
   requirements export never names an excluded extra. pip is removed before the gate and the
   size step: it is neither audited nor listed among ``package_modifications``, and is in
   ``interpreter_removals``, as is ``ensurepip`` (PSF-2.0 §3 summary of changes).
F3 (M7) ``installer_notices.main`` exits 1 and names the package when ``python_problems`` finds
   a blocker; its notices carry the PSF §3 summary with every interpreter removal.
F4 (M8) ``strip_dev_files`` keeps the library modules ``numpy.testing``, ``pandas._testing`` and
   ``matplotlib.testing``.
F5 ``_elf_needed`` reads ``PT_DYNAMIC`` from the program headers: section headers stripped still
   gives the ``DT_NEEDED`` names; no ``PT_DYNAMIC`` is a static file (needs nothing); a dynamic
   section whose string table cannot be located raises, and ``strip_interpreter`` then keeps
   ``libpython`` (fail closed).
"""

from __future__ import annotations

import importlib.metadata as im
import importlib.util
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "desktop" / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(name: str, status: str, scopes: list[str] | None = None, **kw) -> dict:
    return {"name": name, "version": "1.0", "status": status,
            "scopes": scopes if scopes is not None else ["extra:x"], **kw}


# ---------------------------------------------------------------------------------------------
# B1
# ---------------------------------------------------------------------------------------------
def test_b1_every_blocking_rule_names_the_package():
    report = {
        "policy_errors": [],
        "packages": [
            _row("ok-pass", la.PASS),
            _row("ok-accepted", la.ACCEPTED),
            _row("absent", "not-installed", version=None),
            _row("bad-violation", la.VIOLATION),
            _row("bad-review-ack", la.NEEDS_REVIEW, acknowledged=True),
            _row("bad-review-new", la.NEEDS_REVIEW, acknowledged=False),
            _row("bad-conditions", la.ACCEPTED_WITH_CONDITIONS, conditions=["ship notices"]),
            _row("bad-bundling", la.ACCEPTED, bundle_review=True),
            _row("bad-excluded", la.PASS, ["extra:cad"]),
            _row("ok-shared", la.PASS, ["extra:cad", "runtime"]),
        ],
    }
    blockers = la.bundle_blockers(report, excluded_extras=["cad"])
    assert [b["name"] for b in blockers] == [
        "bad-violation", "bad-review-ack", "bad-review-new", "bad-conditions", "bad-bundling",
        "bad-excluded"]
    assert [b["name"] for b in la.bundle_blockers(report, excluded_extras=())] == [
        "bad-violation", "bad-review-ack", "bad-review-new", "bad-conditions", "bad-bundling"]
    by = {b["name"]: b["problem"] for b in blockers}
    for name, problem in by.items():
        assert problem.startswith(f"{name} 1.0 "), problem
    assert "violation" in by["bad-violation"]
    assert "needs-review (acknowledged)" in by["bad-review-ack"]
    assert "needs-review (new)" in by["bad-review-new"]
    assert "ship notices" in by["bad-conditions"]
    assert 'bundling = "needs-review"' in by["bad-bundling"]
    assert "excludes" in by["bad-excluded"]
    # without the exclusion the package is fine
    assert "bad-excluded" not in {b["name"] for b in la.bundle_blockers(report)}


def test_f1_packages_without_a_runtime_or_extra_scope_block():
    report = {"policy_errors": [], "packages": [
        _row("group-only", la.PASS, ["group:dev"]),          # judged distributed = False
        _row("env-only", la.PASS, ["environment-only"]),     # not in uv.lock at all
        _row("no-scope", la.PASS, []),
        _row("excluded-and-group", la.PASS, ["extra:cad", "group:dev"]),
        _row("excluded-and-kept", la.PASS, ["extra:cad", "extra:report", "group:dev"]),
        _row("runtime-and-group", la.PASS, ["group:dev", "runtime"]),
    ]}
    by = {b["name"]: b["problem"] for b in la.bundle_blockers(report, excluded_extras=["cad"])}
    assert set(by) == {"group-only", "env-only", "no-scope", "excluded-and-group"}
    for name in ("group-only", "env-only", "no-scope"):
        assert "not a runtime or extra dependency" in by[name], by[name]
    assert "group:dev" in by["group-only"] and "environment-only" in by["env-only"]
    assert "excludes" in by["excluded-and-group"]
    # with no exclusion, only the unscoped packages block
    assert {b["name"] for b in la.bundle_blockers(report)} == {"group-only", "env-only", "no-scope"}


def test_b1_policy_errors_block_the_bundle():
    blockers = la.bundle_blockers({"policy_errors": ["override 'x': rejected"], "packages": []})
    assert len(blockers) == 1 and "policy error" in blockers[0]["problem"]


# ---------------------------------------------------------------------------------------------
# B2
# ---------------------------------------------------------------------------------------------
def _fake_site(tmp_path: Path, name: str, version: str, metadata_extra: str = "") -> Path:
    site = tmp_path / "lib" / "python3.13" / "site-packages"
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{metadata_extra}")
    (info / "RECORD").write_text(f"{name}-{version}.dist-info/METADATA,,\n")
    return site


def test_b2_real_policy_matplotlib_blocks_both_installer_tools(tmp_path, monkeypatch):
    """matplotlib 3.11.2 with its unlicensed AFM metrics (fonts/afm, `bundle_exclude` since the
    2026-12-11 review that replaced `bundling = "needs-review"`) blocks both tools; the copy
    stripped as the runtime build strips it passes.

    The real policy pins matplotlib's RECORD (without its `bundle_exclude` paths, issue #94
    item 9), and the fake files below are not the real wheel: the pin is re-made for them as a
    reviewer would make it, everything else of the real policy is kept."""
    import tomllib

    site = _fake_site(tmp_path, "matplotlib", "3.11.2")
    info = site / "matplotlib-3.11.2.dist-info"
    (info / "WHEEL").write_text("Wheel-Version: 1.0\nTag: cp313-cp313-macosx_11_0_arm64\n")
    afm = site / "matplotlib" / "mpl-data" / "fonts" / "afm" / "pagd8a.afm"
    afm.parent.mkdir(parents=True)
    afm.write_text("StartFontMetrics 2.0\nComment Copyright Adobe. All Rights Reserved.\n")
    (info / "RECORD").write_text("matplotlib/mpl-data/fonts/afm/pagd8a.afm,,\n"
                                 "matplotlib-3.11.2.dist-info/METADATA,,\n"
                                 "matplotlib-3.11.2.dist-info/WHEEL,,\n")
    tag = "cp313-cp313-macosx_11_0_arm64"
    ov = la.Policy.load().find_override("python", "matplotlib", "3.11.2")
    assert ov is not None and ov.bundle_exclude, "premise: fonts/afm is excluded from bundles"
    digest = la.check_installed_record(info).digest_without(
        [e["path"] for e in ov.exclusions([tag])])
    raw = tomllib.loads((REPO / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    o = next(o for o in raw["override"] if o["name"] == "matplotlib")
    pinned = [w for w in o["wheels"] if w["tag"] == tag]
    assert len(pinned) == 1 and "record" in pinned[0], "the real policy pins matplotlib's RECORD"
    pinned[0]["record"] = digest
    real = la.Policy.from_dict(raw, lock_path=REPO / "uv.lock")
    monkeypatch.setattr(la.Policy, "load", classmethod(lambda cls, *a, **k: real))

    def audit():
        return la.audit_environment(real, REPO, distributions=[im.PathDistribution(info)])

    (row,) = [p for p in audit()["packages"] if p["name"] == "matplotlib"]
    assert row["status"] == la.ACCEPTED and row["bundle_exclude_present"]

    br = _load("build_runtime")
    blockers, licences = br.check_bundle(site, {})
    mpl = [b for b in blockers if b.startswith("matplotlib 3.11.2")]
    assert len(mpl) == 1 and "bundle_exclude" in mpl[0], blockers
    assert licences["matplotlib"]

    notices = _load("installer_notices")
    problems = notices.python_problems(audit(), {"excluded_extras": {}}, [])
    assert [p for p in problems if p.startswith("python:matplotlib@3.11.2: ")], problems
    # the lifecycle test's own plugin may be exempted, matplotlib may not
    assert notices.python_problems(audit(), {}, ["some-test-plugin"]) == problems

    assert br.strip_policy_exclusions(site, real)
    assert not afm.exists()
    assert not [b for b in br.check_bundle(site, {})[0] if b.startswith("matplotlib")]
    assert not [p for p in notices.python_problems(audit(), {}, []) if "matplotlib" in p]


def test_f3_installer_notices_main_fails_on_a_python_blocker(tmp_path, monkeypatch, capsys):
    """M7: ``main`` must exit 1 and name the package when ``python_problems`` finds a blocker
    (behaviour, not a grep of the source), and print the PSF §3 summary of changes."""
    notices = _load("installer_notices")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    removals = [{"removed": "lib/python3.13/ensurepip", "files": 3, "bytes": 30,
                 "reason": "installs pip"},
                {"removed": "pip (site-packages/pip, its dist-info and launchers)", "files": 9,
                 "bytes": 90, "reason": "the app installs nothing with pip"}]
    (runtime / "RUNTIME.json").write_text(json.dumps({
        "python": "3.13.18", "source": "test", "excluded_extras": {"cad": "component"},
        "package_modifications": [], "interpreter_removals": removals}))
    report = {"policy_errors": [], "packages": [
        _row("ok-pkg", la.PASS, ["runtime"]),
        _row("blocked-pkg", la.VIOLATION, ["runtime"]),
        _row("cad-only", la.PASS, ["extra:cad"]),
    ]}
    monkeypatch.setattr(notices, "rust_components", lambda policy, target: [])
    monkeypatch.setattr(notices.gn, "npm_components", lambda policy: [])
    monkeypatch.setattr(notices, "desktop_proc_macros", lambda target: set())
    monkeypatch.setattr(notices, "audit_runtime", lambda policy, rt: (report, []))
    monkeypatch.setattr(notices, "python_components", lambda policy, rt, audited=None: ([], []))
    out = tmp_path / "out"
    argv = ["installer_notices.py", "--runtime", str(runtime), "--target", "aarch64-apple-darwin",
            "--out", str(out)]
    monkeypatch.setattr(sys, "argv", argv)
    assert notices.main() == 1
    printed = capsys.readouterr().out
    assert "problem: python:blocked-pkg@1.0: blocked-pkg 1.0" in printed
    assert "problem: python:cad-only@1.0:" in printed and "excludes" in printed
    assert "ok-pkg" not in printed
    text = (out / "THIRD_PARTY_NOTICES.md").read_text()
    assert "## Changes made to the Python distribution" in text and "(§3)" in text
    assert "`lib/python3.13/ensurepip` (3 files, 30 bytes)" in text
    # without the blockers the same runtime passes
    report["packages"] = [_row("ok-pkg", la.PASS, ["runtime"])]
    assert notices.main() == 0


def test_b2_installer_notices_main_uses_the_bundle_rule():
    """``main`` collects Python problems through ``python_problems`` (no private status list)."""
    src = (REPO / "desktop" / "scripts" / "installer_notices.py").read_text()
    main = src[src.index("def main()"):]
    assert "python_problems(" in main
    assert "for c in [*rust, *npm]" in main  # Python packages are judged by bundle_blockers only


def test_b2_test_builds_must_opt_in_to_unbundleable_runtimes():
    lifecycle = (REPO / "desktop" / "scripts" / "lifecycle_test.py").read_text()
    docker = (REPO / "desktop" / "docker" / "run-tests.sh").read_text()
    assert "--allow-licence-blockers" in lifecycle and "--allow-licence-blockers" in docker
    # the release path (scripts/release.sh and the build steps it runs) never passes it
    for rel in ("scripts/release.sh", "scripts/release/build_target.sh", "scripts/release/linux_docker.sh"):
        assert "--allow-licence-blockers" not in (REPO / rel).read_text(), rel


# ---------------------------------------------------------------------------------------------
# B3
# ---------------------------------------------------------------------------------------------
def test_b3_misspelt_bundling_value_is_a_load_error():
    real = la.Policy.load()
    raw = dict(real.raw)
    raw["override"] = [{"ecosystem": "python", "name": "x", "versions": ["1"], "expression": "MIT",
                        "evidence": "read it", "bundling": "needs_review"}]
    with pytest.raises(ValueError, match="bundling"):
        la.Policy.from_dict(raw)
    raw["override"][0]["bundling"] = "needs-review"
    assert la.Policy.from_dict(raw).overrides[0].bundling == "needs-review"


# ---------------------------------------------------------------------------------------------
# S1
# ---------------------------------------------------------------------------------------------
def _dist(site: Path, name: str, files: dict[str, str]) -> Path:
    info = site / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n\nbody\n")
    rows = []
    for rel, text in files.items():
        p = site / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        rows.append(f"{rel},sha256=x,{len(text)}")
    rows += [f"{info.name}/METADATA,,", f"{info.name}/RECORD,,"]
    (info / "RECORD").write_text("\n".join(rows) + "\n")
    return info


def test_s1_strip_dev_files(tmp_path):
    br = _load("build_runtime")
    site = tmp_path / "site-packages"
    removed = {
        "pkg/tests/test_a.py": "t", "pkg/sub/tests/data/x.csv": "1,2",
        "pkg/test/test_b.py": "t", "pkg/_core.pyi": "s", "pkg/_fast.c": "c",
    }
    kept = {
        "pkg/__init__.py": "x", "pkg/testing.py": "x", "pkg/_fast.cpython-313-darwin.so": "so",
        "pkg/src/helper.c": "no compiled sibling", "pkg/tests/LICENSE": "licence",
        "pkg/licenses/tests/NOTICE.txt": "n",
        # compiled against by project extension modules
        "pkg/include/pkg.h": "h", "pkg/_fast.pyx": "c", "pkg/_fast.pxd": "c",
        "pkg/lib/libpkg.a": "a", "pkg/cmake/PkgConfig.cmake": "c", "pkg/lib/pkgconfig/pkg.pc": "p",
    }
    info = _dist(site, "Pkg", {**removed, **kept})
    _dist(site, "numpy", {"numpy/_core/include/numpy/ndarraytypes.h": "h",
                          "numpy/tests/test_x.py": "t", "numpy/__init__.py": "x"})
    _dist(site, "aeroforge", {"aeroforge/tests/test_x.py": "t", "aeroforge/_core.pyi": "s"})
    _dist(site, "vtk", {"vtkmodules/test/x.py": "t", "vtkmodules/x.pyi": "s"})

    done = br.strip_dev_files(site, {"pkg": "MIT"}, skip={"vtk"})

    for rel in removed:
        assert not (site / rel).exists(), rel
    for rel in kept:
        assert (site / rel).exists(), rel
    record = (info / "RECORD").read_text()
    assert all(f"{rel}," not in record for rel in removed)
    assert all(f"{rel}," in record for rel in kept)
    assert not (site / "pkg" / "sub").exists(), "directories left empty are pruned"
    # headers are kept (project extension modules compile against them), test suites are not
    assert (site / "numpy/_core/include/numpy/ndarraytypes.h").exists()
    assert not (site / "numpy/tests/test_x.py").exists()
    # never modified: AeroForge; skipped: RECORD-pinned packages
    assert (site / "aeroforge/tests/test_x.py").exists() and (site / "aeroforge/_core.pyi").exists()
    assert (site / "vtkmodules/test/x.py").exists() and (site / "vtkmodules/x.pyi").exists()

    by = {(d["package"], d["reason"] == br.REASON_TESTS): d for d in done}
    assert set(by) == {("Pkg", True), ("Pkg", False), ("numpy", True)}
    assert by[("Pkg", True)]["files"] == 3 and by[("Pkg", True)]["licence"] == "MIT"
    assert by[("Pkg", True)]["removed"] == "pkg/sub/tests, pkg/test, pkg/tests"
    assert by[("Pkg", False)]["files"] == len(removed) - 3
    assert by[("Pkg", False)]["bytes"] == sum(len(v) for k, v in removed.items()
                                              if "/test" not in k)
    assert br.strip_dev_files(site, skip={"vtk"}) == []  # idempotent


def test_f4_library_testing_modules_survive(tmp_path):
    """M8: ``testing``/``_testing`` are library modules (``numpy.testing`` is imported by
    SciPy and pandas at run time), unlike upstream ``tests`` suites."""
    br = _load("build_runtime")
    site = tmp_path / "site-packages"
    keep = {"numpy/testing/__init__.py": "x", "numpy/testing/_private/utils.py": "x",
            "pandas/_testing/__init__.py": "x", "pandas/_testing/asserters.py": "x",
            "matplotlib/testing/__init__.py": "x", "matplotlib/testing/decorators.py": "x"}
    gone = {"numpy/testing/tests/test_utils.py": "t", "pandas/tests/test_x.py": "t"}
    _dist(site, "numpy", {k: v for k, v in {**keep, **gone}.items() if k.startswith("numpy")})
    _dist(site, "pandas", {k: v for k, v in {**keep, **gone}.items() if k.startswith("pandas")})
    _dist(site, "matplotlib", {k: v for k, v in keep.items() if k.startswith("matplotlib")})
    br.strip_dev_files(site)
    for rel in keep:
        assert (site / rel).is_file(), rel
    for rel in gone:
        assert not (site / rel).exists(), rel
    assert br.dev_file_rule("numpy/testing/__init__.py", "numpy", set()) is None
    assert br.dev_file_rule("pandas/_testing/__init__.py", "pandas", set()) is None


def test_s1_real_policy_pins_are_skipped():
    br = _load("build_runtime")
    assert {"vtk", "cadquery-ocp"} <= br.pinned_record_packages()


# ---------------------------------------------------------------------------------------------
# S2
# ---------------------------------------------------------------------------------------------
def _macho(needed: list[str]) -> bytes:
    cmds = b""
    for name in needed:
        raw = name.encode() + b"\0"
        raw += b"\0" * (-(24 + len(raw)) % 8)
        cmds += struct.pack("<IIIIII", 0xC, 24 + len(raw), 24, 0, 0, 0) + raw
    header = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 6, len(needed), len(cmds), 0, 0)
    return header + cmds


def _elf64(needed: list[str]) -> bytes:
    dynstr = b"\0" + b"".join(n.encode() + b"\0" for n in needed)
    offs, at = [], 1
    for n in needed:
        offs.append(at)
        at += len(n) + 1
    dynamic = b"".join(struct.pack("<qQ", 1, o) for o in offs) + struct.pack("<qQ", 0, 0)
    str_off = 64
    dyn_off = str_off + len(dynstr) + (-len(dynstr) % 8)
    sh_off = dyn_off + len(dynamic)
    ident = b"\x7fELF" + bytes([2, 1, 1]) + b"\0" * 9
    header = ident + struct.pack("<HHIQQQIHHHHHH", 3, 0xB7, 1, 0, 0, sh_off, 0, 64, 0, 0, 64, 3, 0)
    body = dynstr + b"\0" * (dyn_off - str_off - len(dynstr)) + dynamic
    shdrs = (b"\0" * 64
             + struct.pack("<IIQQQQIIQQ", 0, 3, 0, 0, str_off, len(dynstr), 0, 0, 1, 0)
             + struct.pack("<IIQQQQIIQQ", 0, 6, 0, 0, dyn_off, len(dynamic), 1, 0, 8, 16))
    return header + body + shdrs


def test_s2_needed_libraries(tmp_path):
    br = _load("build_runtime")
    m = tmp_path / "m.so"
    m.write_bytes(_macho(["@rpath/libpython3.13.dylib", "/usr/lib/libSystem.B.dylib"]))
    assert br.needed_libraries(m) == {"@rpath/libpython3.13.dylib", "/usr/lib/libSystem.B.dylib"}
    e = tmp_path / "e.so"
    e.write_bytes(_elf64_ph(["libpython3.13.so.1.0", "libc.so.6"]))
    assert br.needed_libraries(e) == {"libpython3.13.so.1.0", "libc.so.6"}
    # section headers only, no program headers: no loader could load it; fail closed (F5)
    e.write_bytes(_elf64(["libpython3.13.so.1.0", "libc.so.6"]))
    with pytest.raises(br.UnreadableBinaryError):
        br.needed_libraries(e)
    t = tmp_path / "t.py"
    t.write_text("print()")
    assert br.needed_libraries(t) is None
    if sys.platform == "darwin":  # a real Mach-O: this interpreter needs libSystem
        assert any("libSystem" in n for n in br.needed_libraries(Path(sys.executable).resolve()))


@pytest.mark.skipif(sys.platform == "win32", reason="interpreter files are kept on Windows")
@pytest.mark.parametrize("loaded", [False, True])
def test_s2_strip_interpreter(tmp_path, loaded):
    br = _load("build_runtime")
    root = tmp_path / "runtime"
    site = root / "lib" / "python3.13" / "site-packages"
    (site / "pip").mkdir(parents=True)
    (site / "pip" / "__init__.py").write_text("x")
    (site / "pip-26.0.dist-info").mkdir()
    (root / "bin").mkdir()
    for f in ("pip", "pip3", "pip3.13", "python3.13-config"):
        (root / "bin" / f).write_text("#!")
    (root / "bin" / "python3.13").write_bytes(_macho(["/usr/lib/libSystem.B.dylib"]))
    (root / "include" / "python3.13").mkdir(parents=True)
    (root / "include" / "python3.13" / "Python.h").write_text("h")
    (root / "lib" / "pkgconfig").mkdir()
    (root / "lib" / "pkgconfig" / "python3.pc").write_text("p")
    lib = root / "lib" / "libpython3.13.dylib"
    lib.write_bytes(_macho(["/usr/lib/libSystem.B.dylib"]))
    if loaded:
        (site / "embed.so").write_bytes(_macho(["@rpath/libpython3.13.dylib"]))
    removed = br.strip_interpreter(root, site)
    assert not (site / "pip").exists() and not (site / "pip-26.0.dist-info").exists()
    assert not any((root / "bin" / f).exists() for f in ("pip", "pip3", "pip3.13"))
    assert (root / "bin" / "python3.13").exists()
    assert (root / "include" / "python3.13" / "Python.h").exists()  # project extensions
    assert (root / "lib" / "pkgconfig" / "python3.pc").exists()
    assert (root / "bin" / "python3.13-config").exists()
    assert lib.exists() is loaded
    assert any(r["removed"].startswith("pip") for r in removed)
    assert any("libpython" in r["removed"] for r in removed) is not loaded


# ---------------------------------------------------------------------------------------------
# F2: build_runtime.main, driven with the external tools replaced (no download, no build)
# ---------------------------------------------------------------------------------------------
#: the standard library folder of a python-build-standalone tree, relative to its root
_LIB = ("Lib",) if os.name == "nt" else ("lib", "python3.13")


def _fake_build(tmp_path: Path, monkeypatch, br, blockers: list[str], allow: bool):
    """Run ``br.main`` against a fake python-build-standalone tree (the layout of this
    platform's: ``python.exe``, ``Lib`` and ``Scripts`` on Windows); return (out, calls, gate)."""
    src = tmp_path / "pbs" / "python"
    lib = src.joinpath(*_LIB)
    site = lib / "site-packages"
    for rel, text in {"ensurepip/__init__.py": "x", "ensurepip/_bundled/pip.whl": "w",
                      "json/__init__.py": "x"}.items():
        (lib / rel).parent.mkdir(parents=True, exist_ok=True)
        (lib / rel).write_text(text)
    # pip as python-build-standalone ships it, with files the size step would otherwise touch
    _dist(site, "pip", {"pip/__init__.py": "x", "pip/_vendor/rich/tests/test_x.py": "t",
                        "pip/_vendor/typing_extensions.pyi": "s"})
    _dist(site, "Pkg", {"pkg/__init__.py": "x", "pkg/tests/test_a.py": "t"})
    if os.name == "nt":
        (src / "Scripts").mkdir(parents=True)
        (src / "python.exe").write_text("MZ")
        for f in ("pip.exe", "pip3.exe", "pip3.13.exe"):
            (src / "Scripts" / f).write_text("MZ")
        python = src / "python.exe"
    else:
        (src / "bin").mkdir(parents=True)
        for f in ("python3", "pip3", "pip3.13"):
            (src / "bin" / f).write_text("#!")
        python = src / "bin" / "python3"
    calls: list[list[str]] = []
    gate: list[dict] = []

    def fake_run(cmd, **kw):
        cmd = [str(c) for c in cmd]
        calls.append(cmd)
        if cmd[:2] == ["uv", "export"]:
            Path(cmd[cmd.index("-o") + 1]).write_text("")
        elif cmd[:2] == ["uv", "build"]:
            d = Path(cmd[cmd.index("--out-dir") + 1])
            d.mkdir(parents=True, exist_ok=True)
            (d / "aeroforge-0.1.0-cp313-abi3-macosx_11_0_arm64.whl").write_bytes(b"wheel")
        stdout = "[]" if kw.get("capture_output") else None
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout)

    def fake_gate(site_dir, excluded):
        gate.append({"excluded": excluded,
                     "pip": any(Path(site_dir).glob("pip*")),
                     "pkg_tests": (Path(site_dir) / "pkg" / "tests" / "test_a.py").exists()})
        return list(blockers), {"pkg": "MIT"}

    (tmp_path / "desktop").mkdir()
    monkeypatch.setattr(br, "DESKTOP", tmp_path / "desktop")
    monkeypatch.setattr(br, "run", fake_run)
    monkeypatch.setattr(br, "find_python", lambda d: python)
    monkeypatch.setattr(br, "check_bundle", fake_gate)
    monkeypatch.setattr(br, "pinned_record_packages", lambda: set())
    out = tmp_path / "runtime"
    monkeypatch.setattr(sys, "argv", ["build_runtime.py", "--out", str(out),
                                      *(["--allow-licence-blockers"] if allow else [])])
    return out, calls, gate


def test_f2_main_stops_on_licence_blockers(tmp_path, monkeypatch):
    """M5: a blocker stops the release build before anything is precompiled or recorded."""
    br = _load("build_runtime")
    out, calls, gate = _fake_build(tmp_path, monkeypatch, br, ["vtk 9.6.2 (reached through: cad): x"],
                                   allow=False)
    with pytest.raises(SystemExit, match="1 package\\(s\\) may not be bundled"):
        br.main()
    assert len(gate) == 1
    assert not (out / "RUNTIME.json").exists()
    assert not any("compileall" in c for cmd in calls for c in cmd)


def test_f2_main_strips_policy_exclusions_before_the_gate(tmp_path, monkeypatch):
    """N2: ``main`` removes what licenses/policy.toml ``bundle_exclude`` keeps out of a bundle
    before the licence gate audits the site, and records it in ``package_modifications``.
    (The real gate would refuse the runtime; the stubbed gate here records what it saw.)"""
    br = _load("build_runtime")
    out, _calls, gate = _fake_build(tmp_path, monkeypatch, br, [], allow=False)
    site = tmp_path.joinpath("pbs", "python", *_LIB, "site-packages")
    casadi = br.la.Policy.load().find_override("python", "casadi", "3.8.2")
    assert casadi is not None and casadi.bundle_exclude, "casadi 3.8.2 bundle_exclude entries"
    info = _dist(site, "casadi", {"casadi/__init__.py": "x", "casadi/libcoinmetis.2.dylib": "metis"})
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: casadi\nVersion: 3.8.2\n\nbody\n")
    info.rename(site / "casadi-3.8.2.dist-info")
    seen = []
    gate_fn = br.check_bundle
    monkeypatch.setattr(br, "check_bundle", lambda s, ex: (
        seen.append((Path(s) / "casadi" / "libcoinmetis.2.dylib").exists()) or gate_fn(s, ex)))
    assert br.main() == 0
    assert seen == [False] and len(gate) == 1, "the METIS library must be gone before the licence gate runs"
    assert not out.joinpath(*_LIB, "site-packages", "casadi", "libcoinmetis.2.dylib").exists()
    assert out.joinpath(*_LIB, "site-packages", "casadi", "__init__.py").exists()
    manifest = json.loads((out / "RUNTIME.json").read_text())
    mods = [m for m in manifest["package_modifications"] if m["package"] == "casadi"]
    assert [m["removed"] for m in mods] == ["casadi/libcoinmetis.2.dylib"], mods
    assert mods[0]["reason"].startswith("licenses/policy.toml bundle_exclude: ")


def test_f2_main_gate_gets_excluded_extras_and_pip_goes_first(tmp_path, monkeypatch):
    """M9 and the pip ordering: the gate is called with EXCLUDED_EXTRAS (``cad``), the
    requirements export leaves the excluded extra out, and pip is gone before the gate and
    before the size step, so it is recorded only as an interpreter removal."""
    br = _load("build_runtime")
    assert "cad" in br.EXCLUDED_EXTRAS and "component" in br.EXCLUDED_EXTRAS["cad"]
    out, calls, gate = _fake_build(tmp_path, monkeypatch, br, [], allow=False)
    assert br.main() == 0
    (g,) = gate
    assert g["excluded"] == br.EXCLUDED_EXTRAS and g["excluded"]
    assert g["pip"] is False, "pip must be removed before the licence gate audits the site"
    assert g["pkg_tests"] is True, "the gate runs before the size step"
    (export,) = [c for c in calls if c[:2] == ["uv", "export"]]
    extras = [export[i + 1] for i, c in enumerate(export) if c == "--extra"]
    assert extras and "cad" not in extras and set(extras) == set(br.runtime_extras())
    manifest = json.loads((out / "RUNTIME.json").read_text())
    assert manifest["excluded_extras"] == br.EXCLUDED_EXTRAS
    assert manifest["bundle_blockers"] == []
    assert [m["package"] for m in manifest["package_modifications"]] == ["Pkg"]
    what = [r["removed"] for r in manifest["interpreter_removals"]]
    assert any(w.startswith("pip ") for w in what), what
    assert any(w.endswith("ensurepip") for w in what), what
    ens = next(r for r in manifest["interpreter_removals"] if r["removed"].endswith("ensurepip"))
    assert ens["files"] == 2 and "pip" in ens["reason"]
    assert not out.joinpath(*_LIB, "ensurepip").exists()
    assert out.joinpath(*_LIB, "json", "__init__.py").exists()


def test_f2_test_builds_record_their_blockers(tmp_path, monkeypatch):
    br = _load("build_runtime")
    out, _calls, _gate = _fake_build(tmp_path, monkeypatch, br, ["x 1.0: blocked"], allow=True)
    assert br.main() == 0
    assert json.loads((out / "RUNTIME.json").read_text())["bundle_blockers"] == ["x 1.0: blocked"]


# ---------------------------------------------------------------------------------------------
# F5: ELF dependencies from the program headers
# ---------------------------------------------------------------------------------------------
def _elf64_ph(needed: list[str], *, with_dynamic: bool = True, map_strtab: bool = True) -> bytes:
    """A 64-bit little-endian ELF with program headers (PT_LOAD covering the file at vaddr
    0x400000, PT_DYNAMIC) and NO section headers (e_shoff = e_shnum = 0), as after ``strip``
    of the section table."""
    base = 0x400000
    ph_off, ph_n = 64, 2 if with_dynamic else 1
    str_off = ph_off + 56 * ph_n
    dynstr = b"\0" + b"".join(n.encode() + b"\0" for n in needed)
    dyn_off = str_off + len(dynstr) + (-len(dynstr) % 8)
    offs, at = [], 1
    for n in needed:
        offs.append(at)
        at += len(n) + 1
    strtab_vaddr = base + str_off if map_strtab else 0x7FFF0000
    dynamic = (b"".join(struct.pack("<qQ", 1, o) for o in offs)
               + struct.pack("<qQ", 5, strtab_vaddr) + struct.pack("<qQ", 0, 0))
    total = dyn_off + len(dynamic)
    ident = b"\x7fELF" + bytes([2, 1, 1]) + b"\0" * 9
    header = ident + struct.pack("<HHIQQQIHHHHHH", 3, 0xB7, 1, 0, ph_off, 0, 0, 64, 56, ph_n, 64, 0, 0)
    phs = struct.pack("<IIQQQQQQ", 1, 5, 0, base, base, total, total, 0x1000)
    if with_dynamic:
        phs += struct.pack("<IIQQQQQQ", 2, 6, dyn_off, base + dyn_off, base + dyn_off,
                           len(dynamic), len(dynamic), 8)
    body = dynstr + b"\0" * (dyn_off - str_off - len(dynstr)) + dynamic
    return header + phs + body


def test_f5_elf_needed_reads_program_headers(tmp_path):
    br = _load("build_runtime")
    data = _elf64_ph(["libpython3.13.so.1.0", "libc.so.6"])
    assert struct.unpack_from("<QH", data, 0x28)[0] == 0, "premise: no section headers"
    assert br._elf_needed(data) == {"libpython3.13.so.1.0", "libc.so.6"}
    assert br._elf_needed(_elf64_ph([], with_dynamic=False)) == set()  # static
    with pytest.raises(br.UnreadableBinaryError):
        br._elf_needed(_elf64_ph(["libc.so.6"], map_strtab=False))
    with pytest.raises(br.UnreadableBinaryError):
        br._elf_needed(data[:70])  # truncated inside the program headers


@pytest.mark.skipif(sys.platform == "win32", reason="interpreter files are kept on Windows")
@pytest.mark.parametrize("case", ["stripped-loads", "unreadable"])
def test_f5_libpython_kept_when_a_stripped_or_unreadable_elf_may_load_it(tmp_path, case):
    br = _load("build_runtime")
    root = tmp_path / "runtime"
    site = root / "lib" / "python3.13" / "site-packages"
    site.mkdir(parents=True)
    lib = root / "lib" / "libpython3.13.so.1.0"
    lib.write_bytes(_elf64_ph(["libc.so.6"]))
    ext = site / "embed.so"
    ext.write_bytes(_elf64_ph(["libpython3.13.so.1.0"]) if case == "stripped-loads"
                    else _elf64_ph(["libpython3.13.so.1.0"], map_strtab=False))
    removed = br.strip_interpreter(root, site)
    assert lib.exists(), removed
    assert not any("libpython" in r["removed"] for r in removed)
