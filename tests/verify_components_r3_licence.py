"""Round-3 independent verification (T23, PR #38 at 0a0f8eb): the R2-L1/R2-L2 fixes, the
wheel-set binscan exceptions and XFOIL/AVL published-licence notices as applied.

Strict xfails name the round-3 defect IDs (R3-…) of
``validation/reports/components-verification.md``. Real links run through ``ccwrap`` with the
host compiler (ld64 on macOS); the GNU ld counterparts were linked for real in ``gcc:14``
(``validation/scripts/verify_components_r3_link_variants.sh``) and are checked here through the
same argument logs and files.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import _build_host as build_host
import pytest
from _build_host import build_host_only

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402
from build_solver import check_static_links  # noqa: E402

WRAP = str(ROOT / "scripts" / "components" / "ccwrap")
DARWIN = sys.platform == "darwin"
needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler")
needs_ld64 = pytest.mark.skipif(not DARWIN or shutil.which("cc") is None, reason="ld64 (macOS) case")


# =============================================================================================
# R2-L2 variants: static archives that reach the link without "-lfoo" / "*.a" on the log line
# =============================================================================================
def _prep(d: Path) -> None:
    (d / "foo.c").write_text("int aeroforge_r3_probe(void){return 42;}\n", newline="")
    (d / "main.c").write_text(
        "int aeroforge_r3_probe(void);\nint main(void){return aeroforge_r3_probe()==42?0:1;}\n", newline="")
    for src, obj in (("foo.c", "foo.o"), ("main.c", "main.o")):
        subprocess.run(["cc", "-c", src, "-o", obj], cwd=d, check=True)
    subprocess.run(["ar", "rcs", "libfoo.a", "foo.o"], cwd=d, check=True)


def _link(d: Path, args: list[str], env: dict[str, str] | None = None) -> Path:
    """Link main through ccwrap; assert the archive's code really is in the binary."""
    log = d / "arglog.txt"
    subprocess.run(["sh", WRAP, "cc", "-o", "main", "main.o", *args], cwd=d, check=True,
                   env={**os.environ, **(env or {}), "AEROFORGE_ARGLOG": str(log)})
    nm = subprocess.run(["nm", str(d / "main")], capture_output=True, text=True, check=True).stdout
    assert re.search(r" T _?aeroforge_r3_probe$", nm, re.M), "archive code not linked"
    assert subprocess.run([str(d / "main")]).returncode == 0
    return log


@build_host_only
@needs_cc
def test_control_dash_l_archive_is_refused(tmp_path: Path) -> None:
    """The verifier's round-2 case still holds (control for the variants below)."""
    _prep(tmp_path)
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(_link(tmp_path, ["-L.", "-lfoo"]), [])


@build_host_only
@needs_cc
def test_force_load_and_xlinker_dash_l_are_refused(tmp_path: Path) -> None:
    _prep(tmp_path)
    args = ["-Wl,-force_load,libfoo.a"] if DARWIN else ["-Wl,--whole-archive,libfoo.a,--no-whole-archive"]
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(_link(tmp_path, args), [])
    d2 = tmp_path / "x"
    d2.mkdir()
    _prep(d2)
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(_link(d2, ["-L.", "-Xlinker", "-lfoo"]), [])


_R3_L1 = ("R3-L1: check_static_links reads the ccwrap argument log literally and decides "
          "'archive' by the .a suffix and the -L directories seen so far; response files, "
          "-filelist, archives with another suffix, -L after -l (OS-named archive) and "
          "LIBRARY_PATH link an undeclared static archive that the check does not see")


def _rsp(d: Path, text: str) -> list[str]:
    (d / "args.rsp").write_text(text, newline="")
    return ["@args.rsp"]


@build_host_only
@needs_cc
@pytest.mark.parametrize("variant", ["rsp_dash_l", "rsp_archive", "wl_rsp", "archive_named_dot_o",
                                     "os_named_archive_after_L"])
def test_static_archive_variants_are_refused_unless_declared(tmp_path: Path, variant: str) -> None:
    _prep(tmp_path)
    if variant == "rsp_dash_l":        # driver-expanded response file
        args = _rsp(tmp_path, "-L.\n-lfoo\n")
    elif variant == "rsp_archive":
        args = _rsp(tmp_path, "libfoo.a\n")
    elif variant == "wl_rsp":          # linker-expanded response file
        (tmp_path / "ld.rsp").write_text("-L.\n-lfoo\n", newline="")
        args = ["-Wl,@ld.rsp"]
    elif variant == "archive_named_dot_o":   # both linkers choose by content, not by suffix
        shutil.copy(tmp_path / "libfoo.a", tmp_path / "vendor.o")
        args = ["vendor.o"]
    else:                              # every -L applies to every -l (GNU ld and ld64)
        shutil.copy(tmp_path / "libfoo.a", tmp_path / "libm.a")
        args = ["-lm", "-L."]
    log = _link(tmp_path, args)
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [])


@needs_ld64
@pytest.mark.parametrize("variant", ["filelist", "dylib_that_is_an_archive", "library_path"])
def test_ld64_static_archive_variants_are_refused_unless_declared(tmp_path: Path, variant: str) -> None:
    _prep(tmp_path)
    env = None
    if variant == "filelist":
        (tmp_path / "list.txt").write_text(f"{tmp_path}/libfoo.a\n", newline="")
        args = ["-Wl,-filelist,list.txt"]
    elif variant == "dylib_that_is_an_archive":
        shutil.copy(tmp_path / "libfoo.a", tmp_path / "libfoo.dylib")
        args = ["-L.", "-lfoo"]
    else:                              # the driver adds LIBRARY_PATH directories invisibly
        (tmp_path / "d").mkdir()
        shutil.copy(tmp_path / "libfoo.a", tmp_path / "d" / "libm.a")
        env, args = {"LIBRARY_PATH": str(tmp_path / "d")}, ["-lm"]
    log = _link(tmp_path, args, env)
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [])


@pytest.mark.parametrize("variant", ["so_that_is_an_archive", "wl_library_separate", "xlinker_library",
                                     "linker_script_group"])
def test_gnu_static_archive_variants_are_refused_unless_declared(tmp_path: Path, variant: str) -> None:
    """GNU ld forms, each linked for real in gcc:14 (verify_components_r3_link_variants.sh:
    link exit 0 and the archive's symbol defined); here the same log lines and files."""
    if os.name == "nt" and variant == "linker_script_group":
        pytest.skip(build_host.REASON)  # the linker script names an absolute host path
    (tmp_path / "libfoo.a").write_bytes(b"!<arch>\n")
    if variant == "so_that_is_an_archive":
        (tmp_path / "libfoo.so").write_bytes(b"!<arch>\n")
        args = "-L. -lfoo"
    elif variant == "wl_library_separate":
        args = "-L. -Wl,--library,foo"
    elif variant == "xlinker_library":
        args = "-L. -Xlinker --library -Xlinker foo"
    else:
        (tmp_path / "sub").mkdir()
        (tmp_path / "sub" / "libbar_impl.a").write_bytes(b"!<arch>\n")
        (tmp_path / "libbar.so").write_text(f"GROUP ( {tmp_path}/sub/libbar_impl.a )\n", newline="")
        args = "-L. -lbar"
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc -c main.c -o main.o\n{tmp_path}\tgcc -o main main.o {args}\n", newline="")
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [], linker="gnu")


# =============================================================================================
# R2-L1: the expression-coverage rule of binscan.check_notices
# =============================================================================================
REASON_R3_L2 = (
    "R3-L2: the coverage rule matches licence ids by substring and skips the expression's first "
    "term by position: 'BSD-3-Clause' is 'covered' by an entry whose text merely contains it, "
    "'GPL-3.0-or-later' by an LGPL-3.0-or-later entry, and 'BSD-3-Clause AND GPL-2.0-or-later' "
    "never checks BSD-3-Clause")


def _notice_problems(expr: str, entries: list[tuple[str, str]],
                     program: str | None = "GPL-2.0-or-later") -> list[str]:
    """Coverage problems, and any program_licence refusal (fix round 4: kept visible). The
    program's licence is named, as every build writes it (round 3); None leaves it out."""
    d = Path(tempfile.mkdtemp())
    try:
        (d / "COPYING").write_text("x", newline="")
        (d / "L").write_text("x", newline="")
        doc = {
            "format": "aeroforge-notices/1", "licence": expr, "licence_files": ["COPYING"],
            "static_libraries": [{"name": n, "licence": lic, "licence_files": ["L"]} for n, lic in entries],
            "bundled_libraries": []}
        if program is not None:
            doc["program_licence"] = program
        (d / "NOTICES.json").write_text(json.dumps(doc), newline="")
        return [p for p in binscan.check_notices(d, {"COPYING", "L", "NOTICES.json"}, [])
                if "has no notice entry" in p or "program_licence" in p]
    finally:
        shutil.rmtree(d)


def test_coverage_rule_requires_an_entry_for_a_third_party_licence() -> None:
    assert _notice_problems("GPL-2.0-or-later AND BSD-3-Clause", []) != []
    assert _notice_problems("GPL-2.0-or-later AND BSD-3-Clause", [("lapack", "BSD-3-Clause")]) == []


@pytest.mark.parametrize("expr,entries,uncovered", [
    ("GPL-2.0-or-later AND BSD-3-Clause", [("x", "not BSD-3-Clause; vendor terms")], "BSD-3-Clause"),
    ("GPL-2.0-or-later AND GPL-3.0-or-later", [("y", "LGPL-3.0-or-later")], "GPL-3.0-or-later"),
    # fix round 4: rewritten to the program_licence rule (the round-3 strict xfail is gone; with
    # only an expression and entries this case and the mirror image above cannot both hold,
    # round-4 report B4.4). With the program's licence named, BSD is reported ...
    ("BSD-3-Clause AND GPL-2.0-or-later", [("prog", "GPL-2.0-or-later")], "BSD-3-Clause"),
], ids=["text-contains-id", "lgpl-covers-gpl", "order"])
def test_coverage_rule_matches_licence_ids_exactly(expr: str, entries: list, uncovered: str) -> None:
    assert any(f"licence {uncovered} " in p for p in _notice_problems(expr, entries))


def test_order_case_without_program_licence_is_refused() -> None:
    """... and without it the manifest is refused, whichever term comes first (REASON_R3_L2:
    no term is skipped by position any more)."""
    for expr in ("BSD-3-Clause AND GPL-2.0-or-later", "GPL-2.0-or-later AND BSD-3-Clause"):
        probs = _notice_problems(expr, [("prog", "GPL-2.0-or-later")], program=None)
        assert any("program_licence (the program's own licence) is not named" in p for p in probs), probs
    probs = _notice_problems("BSD-3-Clause AND GPL-2.0-or-later", [("prog", "GPL-2.0-or-later")], program=None)
    assert any("licence BSD-3-Clause " in p for p in probs), probs


# =============================================================================================
# check_release on wheel sets: platform problems always fail; reviewed exceptions narrowly scoped
# =============================================================================================
def _exceptions() -> list[dict[str, str]]:
    return json.loads((ROOT / "packaging/components/neuralfoil.json").read_text())["build"]["binscan_exceptions"]


@pytest.mark.parametrize("prob", [
    "site-packages/casadi/libcasadi.3.7.dylib: built for x86_64, the payload is for aarch64",
    "Mach-O file in a linux payload",
    "declared macos_min 11.0 is below the measured 12.0",
    "declared glibc floor 2.17 is below the measured 2.28",
    "measured macOS floor 27.0 is above the policy maximum 26.0 (stated platform minimum)",
    "measured Windows floor 10.0 (PE subsystem version) is above the policy maximum 6.1 (stated platform minimum)",
    "native files in a platform-independent payload",
])
def test_platform_problems_are_never_excepted(prob: str) -> None:
    everything = [{"pattern": ".*", "reason": "catch-all"}]
    assert binscan.apply_exceptions([prob], everything)[0] == [prob]


def test_reviewed_exceptions_cover_their_stated_cases() -> None:
    probs = [
        "site-packages/PIL/.dylibs/libtiff.6.dylib: absolute install name /DLC/PIL/.dylibs/libtiff.6.dylib",
        "site-packages/PIL/.dylibs/libjpeg.62.4.0.dylib: absolute LC_RPATH "
        "/Users/runner/work/Pillow/Pillow/build/deps/darwin/lib",
        "site-packages/casadi/libcasadi_nlpsol_knitro.3.7.dylib: @rpath/libknitro.dylib does not resolve "
        "inside the payload",
    ]
    assert binscan.apply_exceptions(probs, _exceptions())[0] == []
    # a load (not an install name) of /DLC/... is not covered
    load = "site-packages/casadi/libcasadi.3.7.dylib: references /DLC/casadi/libz.dylib outside the payload and the OS"
    assert binscan.apply_exceptions([load], _exceptions())[0] == [load]


@pytest.mark.parametrize("prob", [
    "site-packages/casadi/libcasadi_nlpsol_ipopt.dylib: @rpath/libipopt.3.dylib does not resolve inside the payload",
    "site-packages/casadi/libcasadi_conic_osqp.dylib: @rpath/libosqp.dylib does not resolve inside the payload",
], ids=["ipopt", "osqp"])
def test_casadi_plugin_exception_does_not_cover_bundled_solvers(prob: str) -> None:
    assert binscan.apply_exceptions([prob], _exceptions())[0] == [prob]


def test_exceptions_need_pattern_and_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import _common
    import check_release

    (tmp_path / "x.json").write_text(json.dumps({"build": {"binscan_exceptions": [{"pattern": "a"}]}}), newline="")
    monkeypatch.setattr(_common, "PACKAGING", tmp_path)
    from aeroforge.components.errors import ComponentError
    with pytest.raises(ComponentError, match="pattern and a reason"):
        check_release._exceptions("x")


# =============================================================================================
# XFOIL/AVL published-licence policy as applied: definitions, policy and design agree
# =============================================================================================
def _defn(cid: str) -> dict:
    return json.loads((ROOT / "packaging" / "components" / f"{cid}.json").read_text())


def test_published_licence_eispack_lapack_and_toolchain_notices() -> None:
    avl = {s["name"].split(" ")[0]: s for s in _defn("avl")["build"]["static_libraries"]}
    assert avl["EISPACK"]["licence"].startswith("GPL-2.0-or-later") and avl["EISPACK"]["licence_files"] == ["COPYING"]
    lap = avl["LAPACK"]
    assert lap["licence"] == "BSD-3-Clause" and lap["licence_files"] == ["licences/lapack/LICENSE"]
    assert "University of Tennessee" in lap["copyright"]
    for d in (_defn("avl"), _defn("xfoil")):
        names = {s["name"] for s in d["build"]["static_libraries"]}
        assert {"libgfortran", "libgcc"} <= names
    pol = (ROOT / "licenses" / "policy.toml").read_text()
    assert "published-licence rule" in pol and "EISPACK without a licence statement" not in pol
    built = json.loads((ROOT / "packaging/components/built/avl-macos-aarch64.json").read_text())
    assert built["licence"]["expression"].endswith("BSD-3-Clause AND GPL-3.0-or-later WITH GCC-exception-3.1")


def test_published_licence_numerical_recipes_claim_matches_the_build() -> None:
    """Report §10.1 says AVL's matrix.f (LUDCMP/BAKSUB, NR-cited) is not compiled. The recorded
    AVL link logs show matrix-lapackdp.o (whose LUDCMP/BAKSUB wrap DGETRF/DGETRS) instead."""
    log = ROOT / ".tools/components-build/avl/macos-aarch64/arglog.txt"
    if not log.is_file():
        pytest.skip("no local AVL build (scripts/components/build_solver.py --solver avl)")
    # the logged arguments (shell-quoted since issue #54 F2; parse_log reads either form)
    import linkcheck

    words = [w for _, argv, _ in linkcheck.parse_log(log, every_call=True) for w in argv]
    assert words
    assert any(w.endswith("matrix-lapackdp.f") for w in words)
    assert not any(re.search(r"(^|/)matrix\.(f|o)$", w) for w in words)
