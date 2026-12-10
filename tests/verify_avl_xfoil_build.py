"""Independent verification of the AVL/XFOIL builds, patches and licence records (PR #34).

The downloaded tarballs are untrusted data: they are only hashed and read as text here
(``tarfile`` members, never extracted or executed by these tests). Tests that need the
tarballs skip when ``.tools/dl`` is absent (run scripts/build_avl.sh and build_xfoil.sh).
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".tools"
SCRIPTS = {"avl": ROOT / "scripts/build_avl.sh", "xfoil": ROOT / "scripts/build_xfoil.sh"}
TARBALL = {"avl": TOOLS / "dl/avl/avl3.52.tgz", "xfoil": TOOLS / "dl/xfoil/xfoil6.99.tgz"}
XWIN2 = {"avl": "AVL3.52rel09032025/plotlib/xwin11/Xwin2.c", "xfoil": "Xfoil/plotlib/Xwin2.c"}


def _script_var(name: str, var: str) -> str:
    m = re.search(rf'^{var}="([^"]+)"', SCRIPTS[name].read_text(), re.M)
    assert m, var
    return m.group(1)


@pytest.mark.parametrize("name", ["avl", "xfoil"])
def test_official_https_url_and_hash_checked_before_extraction(name):
    # Official distribution: the author's MIT pages (avl/xfoil homepages); HTTPS only, and the
    # script compares SHA-256 before it runs tar.
    ver = _script_var(name, "VERSION")
    url = _script_var(name, "URL").replace("${VERSION}", ver)
    assert url == f"https://web.mit.edu/drela/Public/web/{name}/{name}{ver}.tgz"
    txt = SCRIPTS[name].read_text()
    assert "--proto '=https'" in txt
    assert txt.index('if [[ "$got" != "$SHA256" ]]') < txt.index("tar -xzf")


@pytest.mark.parametrize("name", ["avl", "xfoil"])
def test_pinned_sha256_matches_downloaded_tarball_and_policy(name):
    sha = _script_var(name, "SHA256")
    pol = tomllib.loads((ROOT / "licenses/policy.toml").read_text())
    ov = next(o for o in pol["override"] if o.get("ecosystem") == "external"
              and o["name"] == name)
    assert sha[:8] in ov["evidence"] and sha[-4:] in ov["evidence"]
    if not TARBALL[name].is_file():
        pytest.skip("tarball not downloaded (run the build script)")
    assert hashlib.sha256(TARBALL[name].read_bytes()).hexdigest() == sha


def test_xfoil_patch_is_one_statement():
    # Minimal: one hunk in src/xpol.f, the only non-comment change is BACKSPACE(LU) before the
    # RETURN at label 90 (verifier: the unpatched gfortran build aborts with "Sequential READ
    # or WRITE not allowed after EOF marker" on the first PACC append; report §2.1).
    p = ROOT / "patches/xfoil/0001-polar-append-backspace-after-eof.patch"
    lines = p.read_text().splitlines()
    assert sum(ln.startswith("@@") for ln in lines) == 1
    assert [ln for ln in lines if ln.startswith("+++")] == ["+++ b/src/xpol.f\t2026-12-10 10:53:45"]
    added = [ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++")]
    removed = [ln[1:] for ln in lines if ln.startswith("-") and not ln.startswith("---")]
    code = [ln for ln in added if ln.strip() and not ln.upper().startswith("C")]
    assert [c.split() for c in code] == [["90", "BACKSPACE(LU)"], ["RETURN"]]
    assert [r.split() for r in removed] == [["90", "RETURN"]]
    assert not list((ROOT / "patches").glob("avl/*.patch"))  # AVL: driver swap only


@pytest.mark.parametrize("name", ["avl", "xfoil"])
def test_headless_driver_defines_exactly_the_x11_entry_points(name):
    # Xnull.c must provide the same 27 Fortran-callable symbols as the Xwin2.c it replaces, and
    # nothing that touches files, processes, the network or the environment.
    x = (ROOT / "patches/plotlib/Xnull.c").read_text()
    assert not re.findall(r"\b(fopen|open|system|popen|exec\w*|fork|socket|getenv)\s*\(", x)
    if not TARBALL[name].is_file():
        pytest.skip("tarball not downloaded")
    with tarfile.open(TARBALL[name]) as tf:
        f = tf.extractfile(XWIN2[name])
        assert f is not None
        orig = f.read().decode("latin-1")

    def syms(t):
        return set(re.findall(r"^\s*#define\s+(\w+)\s+\w+_\s*$", t, re.M))

    def funcs(t):
        return set(re.findall(r"^\s*(?:void|int)\s+(\w+)\s*\(", t, re.M))

    assert syms(x) == syms(orig) and funcs(x) == funcs(orig) and len(funcs(x)) == 27


def _licence_scan(name: str) -> dict[str, list[str]]:
    """Source members carrying a (L)GPL statement, classified by version clause."""
    out: dict[str, list[str]] = {"or_later": [], "only": [], "lgpl": [], "gpl": []}
    with tarfile.open(TARBALL[name]) as tf:
        for m in tf.getmembers():
            if not m.isfile() or not re.search(r"\.(f|f90|c|h|inc|INC)$", m.name):
                continue
            f = tf.extractfile(m)
            if f is None:
                continue
            t = f.read().decode("latin-1")
            if "General Public" not in t:
                continue
            (out["lgpl"] if "Library General Public" in t else out["gpl"]).append(m.name)
            if re.search(r"any\s+later\s+version", t):
                out["or_later"].append(m.name)
            else:
                out["only"].append(m.name)
    return out


@pytest.mark.parametrize("name", ["avl", "xfoil"])
def test_no_gpl2_only_source_in_distribution(name):
    # D-016 (GPL-3.0-or-later project): compatible only with "v2 or later". Every source file
    # in the tarball that carries a GPL/LGPL statement must have the "or later" clause; the
    # program sources are GPL, the plotlib sources LGPL.
    if not TARBALL[name].is_file():
        pytest.skip("tarball not downloaded")
    s = _licence_scan(name)
    assert s["only"] == []
    assert len(s["gpl"]) >= 30 and len(s["lgpl"]) >= 5


def test_policy_records_external_aggregate_and_or_later():
    pol = tomllib.loads((ROOT / "licenses/policy.toml").read_text())
    ext = {o["name"]: o for o in pol["override"] if o.get("ecosystem") == "external"}
    for name in ("avl", "xfoil"):
        o = ext[name]
        assert o["aggregate"] is True
        assert o["expression"] == "GPL-2.0-or-later AND LGPL-2.0-or-later"
    head = (ROOT / "patches/plotlib/Xnull.c").read_text()[:2000]
    assert "GNU Library General Public License" in head and "any later version" in head


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D6 (licence record, minor): AVL's evidence says "
                   "'every src/*.f header' is GPL-2.0-or-later, but 15 AVL and 13 XFOIL Fortran "
                   "sources carry no licence header, and AVL compiles LAPACK 3.10 routines "
                   "(src/matrix-lapacksubs.f, modified-BSD LAPACK licence) that the record "
                   "omits (licenses/policy.toml:321-330)")
def test_policy_evidence_names_lapack_and_unheaded_files():
    pol = tomllib.loads((ROOT / "licenses/policy.toml").read_text())
    ev = next(o for o in pol["override"] if o.get("name") == "avl")["evidence"]
    assert "LAPACK" in ev and "every src/*.f header" not in ev


@pytest.mark.parametrize("name", ["avl", "xfoil"])
def test_binaries_in_tools_and_link_no_x11(name):
    exe = TOOLS / "bin" / name
    if not exe.is_file():
        pytest.skip("binary not built")
    from aeroforge.solvers.execution import find_executable

    assert find_executable(name) == exe.resolve()
    tool = ["otool", "-L"] if sys.platform == "darwin" else ["ldd"]
    if shutil.which(tool[0]) is None:
        pytest.skip(f"{tool[0]} unavailable")
    libs = subprocess.run([*tool, str(exe)], capture_output=True, text=True).stdout
    assert "X11" not in libs and "libX" not in libs


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D7 (Windows route, by inspection): no "
                   ".gitattributes, so Git for Windows' default core.autocrlf=true checks out "
                   "scripts/build_*.sh and patches/xfoil/*.patch with CRLF; MSYS2 bash then "
                   "fails on 'set -euo pipefail\\r' and patch cannot apply to the LF sources")
def test_shell_scripts_and_patches_are_pinned_to_lf():
    ga = ROOT / ".gitattributes"
    txt = ga.read_text() if ga.is_file() else ""
    assert re.search(r"^\*\.sh\s+.*eol=lf", txt, re.M)
    assert re.search(r"^\*\.patch\s+.*(eol=lf|-text|binary)", txt, re.M)
