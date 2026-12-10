"""Round-2 re-check: licence evidence (D6), line endings (D7) and the Windows notes.

Expectations R2-7 and R2-8 in validation/reports/avl-xfoil-verification.md §14.1, written
before these checks ran. The D6 scan works on the project-local build trees produced by
scripts/build_{avl,xfoil}.sh: the compiled sources are the ones with an object file, plus every
file they INCLUDE (recursively); a file is "headed" if it carries a GNU (Library/Lesser)
General Public License statement (comment line breaks joined).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from aeroforge.solvers import execution

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / ".tools" / "build"
TREES = {"avl": BUILD / "avl" / "AVL3.52rel09032025", "xfoil": BUILD / "xfoil" / "Xfoil"}
LIC = re.compile(r"GNU\s+(Library\s+|Lesser\s+)?General\s+Public\s+License", re.I)


def _text(p: Path) -> str:
    return re.sub(r"\n\s*[Cc*!#/]*\s*", " ", p.read_text(errors="replace"))


def compiled_unheaded(root: Path) -> set[str]:
    srcs: set[Path] = set()
    for o in root.rglob("*.o"):
        hits = [p for ext in (".f", ".f90", ".F", ".c") for p in root.rglob(o.stem + ext)]
        assert hits, o
        srcs.add(sorted(hits, key=lambda p: len(p.parts))[0])
    todo, incs = list(srcs), set()
    while todo:
        s = todo.pop()
        for m in re.finditer(r"(?im)^\s*include\s+['\"]([^'\"]+)['\"]|^#\s*include\s+\"([^\"]+)\"",
                             s.read_text(errors="replace")):
            hits = list(root.rglob((m.group(1) or m.group(2)).split("/")[-1]))
            if hits and hits[0] not in incs:
                incs.add(hits[0])
                todo.append(hits[0])
    return {f.name for f in srcs | incs if not LIC.search(_text(f))}


def _policy_evidence(name: str) -> str:
    txt = (ROOT / "licenses" / "policy.toml").read_text()
    block = txt.split(f'name = "{name}"', 1)[1].split("[[", 1)[0]
    return block.split('evidence = """', 1)[1].split('"""', 1)[0]


@pytest.mark.parametrize("prog", ["avl", "xfoil"])
def test_every_compiled_unheaded_file_is_named_in_the_policy_evidence(prog):
    # R2-7 D6: every compiled source/include without a GPL/LGPL statement is named in the
    # record (the record may name more; those are reported in §14.3, not asserted).
    root = TREES[prog]
    if not any(root.rglob("*.o")):
        pytest.skip(f"no {prog} build tree: run scripts/build_{prog}.sh")
    ev = _policy_evidence(prog)
    missing = sorted(n for n in compiled_unheaded(root) if n not in ev)
    if prog == "xfoil":
        # The XFOIL record covers the bundled plotlib's include files generically ("its include
        # files ... carry no header") instead of by name; accept that wording, but only for
        # include files that live in plotlib/ (§14.3, D6).
        plot_incs = {f.name for f in (root / "plotlib").rglob("*.INC")}
        assert "its include files" in ev
        missing = [n for n in missing if n not in plot_incs]
    if prog == "avl" and missing == ["hpdf-stubs.f"]:
        pytest.xfail("defect D6b (nit): the AVL record omits plotlib/pdf/hpdf-stubs.f, compiled "
                     "(plotlib Makefile.all PDFOBJ) and without a licence header; outcome "
                     "unchanged")
    assert not missing, missing


def test_lapack_routines_identified_and_bsd_cited():
    root = TREES["avl"]
    f = root / "src" / "matrix-lapacksubs.f"
    if not f.is_file():
        pytest.skip("no AVL build tree")
    assert "lapack-release-lapack-3.10" in f.read_text(errors="replace")[:400]
    ev = _policy_evidence("avl")
    assert "BSD" in ev and "netlib.org/lapack/LICENSE.txt" in ev
    assert "LAPACK-LICENSE" in (ROOT / "SOURCES.md").read_text()


# ---------------------------------------------------------------------------------------------
# D7: line endings
# ---------------------------------------------------------------------------------------------
def test_check_attr_pins_scripts_and_patches():
    out = subprocess.run(["git", "check-attr", "eol", "text", "--",
                          "scripts/build_avl.sh", "scripts/build_xfoil.sh",
                          "patches/xfoil/0001-polar-append-backspace-after-eof.patch",
                          "patches/plotlib/Xnull.c"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "scripts/build_avl.sh: eol: lf" in out and "scripts/build_xfoil.sh: eol: lf" in out
    assert "0001-polar-append-backspace-after-eof.patch: text: unset" in out
    assert "patches/plotlib/Xnull.c: text: unset" in out


def test_autocrlf_clone_keeps_lf_scripts_and_byte_exact_patches(tmp_path):
    # R2-7 D7: a clone with core.autocrlf=true (Git for Windows default) has no CR in the
    # build scripts and byte-identical patches.
    if shutil.which("git") is None:
        pytest.skip("git not available")
    dst = tmp_path / "clone"
    subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "-q", "--no-hardlinks",
                    str(ROOT), str(dst)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(dst), "config", "core.autocrlf", "true"], check=True)
    subprocess.run(["git", "-C", str(dst), "rm", "-rq", "--cached", "."], check=True)
    subprocess.run(["git", "-C", str(dst), "reset", "-q", "--hard"], check=True)
    for s in ("scripts/build_avl.sh", "scripts/build_xfoil.sh"):
        assert b"\r" not in (dst / s).read_bytes(), s
    for p in ("patches/xfoil/0001-polar-append-backspace-after-eof.patch",
              "patches/plotlib/Xnull.c"):
        assert (dst / p).read_bytes() == subprocess.run(
            ["git", "show", f"HEAD:{p}"], cwd=ROOT, capture_output=True, check=True).stdout
    # control: an unpinned text file does get CRLF in this clone (the setting is active)
    assert b"\r\n" in (dst / "README.md").read_bytes()


# ---------------------------------------------------------------------------------------------
# R2-8: Windows notes (pure functions, driven with a simulated Windows environment)
# ---------------------------------------------------------------------------------------------
HAS_TASKLIST = hasattr(execution, "_IS_WINDOWS")


class _Out:
    def __init__(self, s):
        self.stdout = s


@pytest.mark.skipif(not HAS_TASKLIST, reason="tasklist RSS watchdog not in this execution.py "
                    "(feat/adapters-aero efe45cf removed it; POSIX-only there)")
@pytest.mark.parametrize("field,expected", [
    ("12,345 K", 12345), ("12.345 K", 12345),
    pytest.param("12 345 K", 12345, marks=pytest.mark.xfail(
        strict=True, raises=AssertionError,
        reason="W1: tasklist memory with a space group separator is not parsed; the RSS "
               "watchdog then returns None and is silently disabled")),
    pytest.param("12 345 K", 12345, marks=pytest.mark.xfail(
        strict=True, raises=AssertionError,
        reason="W1: no-break-space group separator (e.g. fr-FR) not parsed; watchdog "
               "silently disabled")),
])
def test_tasklist_memory_field_parsing(monkeypatch, field, expected):
    monkeypatch.setattr(execution, "_IS_WINDOWS", True)
    monkeypatch.setattr(execution.subprocess, "run",
                        lambda *a, **k: _Out(f'"avl.exe","1234","Console","1","{field}"\r\n'))
    assert execution._rss_bytes(1234) == expected * 1024


@pytest.mark.skipif(not HAS_TASKLIST, reason="PATHEXT lookup not in this execution.py")
@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="W2: find_executable tries the bare name before PATHEXT suffixes, "
                          "so an extensionless 'avl' next to 'avl.exe' wins on Windows")
def test_windows_lookup_prefers_the_exe(monkeypatch, tmp_path):
    for n in ("avl", "avl.exe"):
        (tmp_path / "bin").mkdir(exist_ok=True)
        p = tmp_path / "bin" / n
        p.write_text("x")
        p.chmod(0o755)
    monkeypatch.setattr(execution, "_IS_WINDOWS", True)
    monkeypatch.setattr(execution, "tools_dir", lambda: tmp_path)
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    assert execution.find_executable("avl").name == "avl.exe"


def test_windows_route_assumptions_are_documented():
    # R2-8 (inspection): the scripts state that Windows is not exercised, and the MinGW build
    # uses gfortranDP plotlib configs (config.make.mingwDP exists upstream but is not used).
    for s in ("build_avl.sh", "build_xfoil.sh"):
        t = (ROOT / "scripts" / s).read_text()
        assert "not yet exercised on Windows" in t
        assert "config.make.gfortranDP" in t
    assert os.path.exists(ROOT / ".gitattributes")
