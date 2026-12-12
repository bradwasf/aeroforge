"""Installer bundling policy and runtime size reductions (issue #60).

Expectations, fixed before running:

B1 ``license_audit.bundle_blockers`` blocks every package an installer may not carry and names
   it: ``violation``, ``needs-review`` (acknowledged or new), ``accepted-with-conditions``,
   ``bundling = "needs-review"``, and a package that belongs only to an excluded extra.
   ``pass``/``accepted`` packages and packages not installed pass.
B2 With the committed licenses/policy.toml, an installed matplotlib 3.11.2 (``bundling =
   "needs-review"``, D-042 amendment) blocks the bundle in both tools that build installers:
   ``build_runtime.check_bundle`` and ``installer_notices.python_problems``; the message names
   matplotlib and the bundling rule. Before #60, ``installer_notices`` let it through.
B3 A misspelt ``bundling`` value is a policy load error (fail closed), not a silent clearance.
S1 ``build_runtime.strip_dev_files`` removes upstream test suites, type stubs and the C sources of
   compiled modules with their RECORD lines; it keeps licence files, C sources without a compiled
   sibling, everything a project extension module compiles against (headers, Cython ``.pxd``/
   ``.pxi``/``.pyx``, static libraries, CMake/pkg-config files; docs/modules/graph.md), AeroForge
   and the skipped (RECORD-pinned) packages, and reports one modification per package and rule.
S2 ``build_runtime.needed_libraries`` reads Mach-O load commands and ELF ``DT_NEEDED`` entries,
   and ``strip_interpreter`` removes pip and an unreferenced ``libpython`` but keeps the headers
   and a ``libpython`` that a native file loads.
"""

from __future__ import annotations

import importlib.metadata as im
import importlib.util
import struct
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


def test_b2_real_policy_matplotlib_blocks_both_installer_tools(tmp_path):
    real = la.Policy.load()
    ov = real.find_override("python", "matplotlib", "3.11.2")
    assert ov is not None and ov.bundling == la.NEEDS_REVIEW, "premise: D-042 amendment"
    site = _fake_site(tmp_path, "matplotlib", "3.11.2")
    report = la.audit_environment(real, REPO, distributions=[im.PathDistribution(
        site / "matplotlib-3.11.2.dist-info")])
    (row,) = [p for p in report["packages"] if p["name"] == "matplotlib"]
    # accepted for pip installation, which is exactly what used to slip through the notices
    assert row["status"] == la.ACCEPTED and row["bundle_review"]

    br = _load("build_runtime")
    blockers, licences = br.check_bundle(site, {})
    mpl = [b for b in blockers if b.startswith("matplotlib 3.11.2")]
    assert len(mpl) == 1 and 'bundling = "needs-review"' in mpl[0], blockers
    assert licences["matplotlib"]

    notices = _load("installer_notices")
    problems = notices.python_problems(report, {"excluded_extras": {}}, [])
    assert [p for p in problems if p.startswith("python:matplotlib@3.11.2: ")], problems
    assert any('bundling = "needs-review"' in p for p in problems)
    # the lifecycle test's own plugin may be exempted, matplotlib may not
    assert notices.python_problems(report, {}, ["some-test-plugin"]) == problems


def test_b2_installer_notices_main_uses_the_bundle_rule():
    """``main`` collects Python problems through ``python_problems`` (no private status list)."""
    src = (REPO / "desktop" / "scripts" / "installer_notices.py").read_text()
    main = src[src.index("def main()"):]
    assert "python_problems(" in main
    assert "for c in [*rust, *npm]" in main  # Python packages are judged by bundle_blockers only


def test_b2_test_builds_must_opt_in_to_unbundleable_runtimes():
    lifecycle = (REPO / "desktop" / "scripts" / "lifecycle_test.py").read_text()
    docker = (REPO / "desktop" / "docker" / "run-tests.sh").read_text()
    release = (REPO / ".github" / "workflows" / "release.yml").read_text()
    assert "--allow-licence-blockers" in lifecycle and "--allow-licence-blockers" in docker
    assert "--allow-licence-blockers" not in release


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
    e.write_bytes(_elf64(["libpython3.13.so.1.0", "libc.so.6"]))
    assert br.needed_libraries(e) == {"libpython3.13.so.1.0", "libc.so.6"}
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
