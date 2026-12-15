"""Platform logic of desktop/scripts/build_solvers.py (issue #80).

The release solver build links the GCC runtime statically. ``-static-libquadmath`` may only be
passed where the toolchain has libquadmath (Ubuntu 22.04's aarch64 GCC has none and rejects the
flag), and the GPL/LGPL/GCC Runtime Library Exception texts must come from the toolchain used:
Homebrew's ``COPYING*`` next to the compiler, or Debian/Ubuntu's ``common-licenses`` plus the
exception section of the GCC package's ``copyright`` file. These tests use fake compilers and
fake directory layouts, so they need neither Docker nor a Fortran compiler.

The opt-in test at the end (``AEROFORGE_VERIFY_DOCKER=1``, marked slow) runs the real strict
build in one ``--rm`` container of the existing local image ``aeroforge-desktop-linux-test:22.04``
(never pulled, no network).
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DESKTOP = REPO / "desktop"
sys.path.insert(0, str(DESKTOP / "scripts"))
import build_solvers as bs  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake compilers are POSIX shell scripts")

# A Debian-style copyright file: other sections around an unindented exception section whose
# closing sentence is wrapped across two lines (as in gcc-11-base's).
EXCEPTION = (
    "GCC RUNTIME LIBRARY EXCEPTION\n\nVersion 3.1, 31 March 2009\n\n"
    "Copyright (C) 2009 Free Software Foundation, Inc. <http://fsf.org/>\n\n"
    "0. Definitions.\n\n1. Grant of Additional Permission.\n\n2. No Weakening of GCC Copyleft.\n\n"
    "The availability of this Exception does not imply any general\n"
    "presumption that third-party software is unaffected by the copyleft\n"
    "requirements of the license of GCC.\n"
)
COPYRIGHT = (
    "This is the Debian GNU/Linux prepackaged version of the GNU compiler collection.\n\n"
    "The following runtime libraries are licensed under the terms of the\n"
    "GNU General Public License (v3 or later) with version 3.1 of the GCC\n"
    "Runtime Library Exception (included in this file):\n\n"
    "The documentation is licensed under the GNU Free Documentation License (v1.2).\n\n\n"
    + EXCEPTION
    + "\n\nlibquadmath/*.[hc]:\n\n   Copyright (C) 2010 Free Software Foundation, Inc.\n"
)
GPL2 = "\t\t    GNU GENERAL PUBLIC LICENSE\n\t\t       Version 2, June 1991\n\n...\n\n END OF TERMS AND CONDITIONS\n"
LGPL21 = ("\n\t\t  GNU LESSER GENERAL PUBLIC LICENSE\n\t\t       Version 2.1, February 1999\n\n"
          "...\n\n\t\t     END OF TERMS AND CONDITIONS\n")


def fake_fc(bindir: Path, files: dict[str, Path], version: str = "11") -> str:
    """A compiler driver that answers -print-file-name like GCC: the path if it has the file,
    the bare name otherwise; and -dumpversion."""
    bindir.mkdir(parents=True, exist_ok=True)
    cases = "".join(f'  -print-file-name={n}) echo "{p}" ;;\n' for n, p in files.items())
    fc = bindir / "gfortran"
    fc.write_text("#!/bin/sh\ncase \"$1\" in\n" + cases
                  + '  -print-file-name=*) echo "${1#-print-file-name=}" ;;\n'
                  + f"  -dumpversion) echo {version} ;;\nesac\n")
    fc.chmod(fc.stat().st_mode | stat.S_IXUSR)
    return str(fc)


def touch(p: Path, text: str = "") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


# ---------------------------------------------------------------------------------------------
# libquadmath: the flag only where the toolchain has the library
# ---------------------------------------------------------------------------------------------
def test_static_flags_add_quadmath_only_when_available():
    assert bs.static_flags(True) == "-static-libgfortran -static-libgcc -static-libquadmath"
    assert bs.static_flags(False) == "-static-libgfortran -static-libgcc"
    # the macOS release flags are exactly what they were before #80 (byte-identical binaries)
    assert bs.static_flags(True) == f"{bs.STATIC_ALWAYS} {bs.STATIC_QUADMATH}"


def test_has_libquadmath_follows_the_compiler(tmp_path):
    lib = touch(tmp_path / "gcc" / "lib" / "libquadmath.a")
    with_it = fake_fc(tmp_path / "a", {"libquadmath.a": lib})
    without = fake_fc(tmp_path / "b", {})  # echoes "libquadmath.a" back, as aarch64 Linux GCC does
    named_but_missing = fake_fc(tmp_path / "c", {"libquadmath.a": tmp_path / "nowhere" / "libquadmath.a"})
    assert bs.has_libquadmath(with_it) is True
    assert bs.has_libquadmath(without) is False
    assert bs.has_libquadmath(named_but_missing) is False
    assert bs.print_file(without, "libquadmath.a") is None
    assert bs.runtime_archives(without) == []
    assert bs.runtime_archives(with_it) == [lib.resolve()]


def test_static_runtime_reports_what_the_binary_does():
    linked = bs.static_flags(True)
    assert bs.static_runtime(linked, ["/usr/lib/libSystem.B.dylib"], True) == {
        "libgfortran": "static", "libgcc": "static", "libquadmath": "static"}
    r = bs.static_runtime(bs.static_flags(False), ["libm.so.6", "libc.so.6", "ld-linux-aarch64.so.1"], False)
    assert r["libgfortran"] == r["libgcc"] == "static"
    assert r["libquadmath"].startswith("not linked: this toolchain has no libquadmath")
    # a dynamic dependency wins over any flag: the record is never faked
    r = bs.static_runtime(linked, ["libquadmath.so.0", "libgcc_s.so.1", "libc.so.6"], True)
    assert r["libquadmath"] == "dynamic (libquadmath.so.0)" and r["libgcc"] == "dynamic (libgcc_s.so.1)"
    r = bs.static_runtime(linked, ["/opt/homebrew/opt/gcc/lib/gcc/current/libgfortran.5.dylib"], True)
    assert r["libgfortran"].startswith("dynamic (")
    # libquadmath available but not passed (LDFLAGS_EXTRA override): neither static nor "absent"
    assert "override" in bs.static_runtime("-static-libgfortran", [], True)["libquadmath"]


def test_desktop_avl_notice_matches_the_pinned_component_licence():
    component = json.loads((REPO / "packaging/components/avl.json").read_text())
    notice = component["build"]["licence_texts"]["licences/lapack/LICENSE"]
    assert bs.sha256(bs.LAPACK_NOTICE) == bs.LAPACK_SHA256 == notice["sha256"]


def test_desktop_avl_linkage_and_openmp_floor(tmp_path):
    assert bs.avl_backend("darwin") == "accelerate"
    assert bs.avl_backend("linux") == "batched"
    assert bs.avl_backend("win32") == "reference"
    omp = touch(tmp_path / "gcc" / "lib" / "libgomp.a")
    fc = fake_fc(tmp_path / "bin", {"libgomp.a": omp})
    assert bs.runtime_archives(fc) == []
    assert bs.runtime_archives(fc, openmp=True) == [omp.resolve()]
    assert bs.GCC_RUNTIME_DYLIB.search("/opt/homebrew/lib/libgomp.1.dylib")


def test_gcc_runtime_dylib_pattern():
    hits = ["libgfortran.so.5", "/usr/lib/x86_64-linux-gnu/libquadmath.so.0", "libgcc_s.so.1",
            "/opt/homebrew/lib/gcc/current/libgfortran.5.dylib", "@rpath/libgcc_s.1.1.dylib"]
    misses = ["libc.so.6", "libm.so.6", "/usr/lib/libSystem.B.dylib", "ld-linux-aarch64.so.1"]
    assert all(bs.GCC_RUNTIME_DYLIB.search(h) for h in hits)
    assert not any(bs.GCC_RUNTIME_DYLIB.search(m) for m in misses)


# ---------------------------------------------------------------------------------------------
# Linux dependency listing (readelf -d, ldd)
# ---------------------------------------------------------------------------------------------
READELF = """
Dynamic section at offset 0x1fdb8 contains 27 entries:
  Tag        Type                         Name/Value
 0x0000000000000001 (NEEDED)             Shared library: [libm.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [ld-linux-aarch64.so.1]
 0x000000000000000c (INIT)               0x2a28
"""
LDD = """\tlinux-vdso.so.1 (0x0000ffffb08f9000)
\tlibgfortran.so.5 => /lib/aarch64-linux-gnu/libgfortran.so.5 (0x0000ffffa4000000)
\tlibm.so.6 => /lib/aarch64-linux-gnu/libm.so.6 (0x0000ffffa45f0000)
\tlibc.so.6 => /lib/aarch64-linux-gnu/libc.so.6 (0x0000ffffa4440000)
\t/lib/ld-linux-aarch64.so.1 (0x0000ffffb08b0000)
"""


def test_readelf_needed_and_the_glibc_allowlist():
    needed = bs.readelf_needed(READELF)
    assert needed == ["libm.so.6", "libc.so.6", "ld-linux-aarch64.so.1"]
    assert bs.linux_foreign(needed) == []
    assert bs.linux_foreign(bs.ldd_names(LDD)) == ["libgfortran.so.5"]
    assert bs.linux_foreign(["libquadmath.so.0", "libgcc_s.so.1"]) == ["libquadmath.so.0", "libgcc_s.so.1"]


# ---------------------------------------------------------------------------------------------
# Licence texts
# ---------------------------------------------------------------------------------------------
def test_extract_runtime_exception_takes_exactly_the_section():
    got = bs.extract_runtime_exception(COPYRIGHT)
    assert got == EXCEPTION
    assert bs.licence_problem("GCC-exception-3.1.txt", got.encode()) is None
    assert bs.extract_runtime_exception("no exception here\n") is None
    # an indented mention (e.g. a file header quoting the name) is not the section
    assert bs.extract_runtime_exception("   GCC RUNTIME LIBRARY EXCEPTION\n" + "x\n") is None
    # the start without the closing sentence: nothing, rather than a truncated text
    assert bs.extract_runtime_exception(EXCEPTION.split("2. No")[0]) is None


def test_licence_problem_accepts_the_real_texts_and_refuses_others():
    assert bs.licence_problem("GPL-3.0.txt", (REPO / "LICENSE").read_bytes()) is None
    assert bs.licence_problem("GPL-2.0.txt", GPL2.encode()) is None
    assert bs.licence_problem("LGPL-2.1.txt", LGPL21.encode()) is None
    # the whole Debian copyright file under the exception's name (the pre-#80 fallback)
    assert "does not start with" in bs.licence_problem("GCC-exception-3.1.txt", COPYRIGHT.encode())
    assert "after the exception" in bs.licence_problem("GCC-exception-3.1.txt", (EXCEPTION + "\nmore\n").encode())
    # the right family, the wrong version
    assert "Version 3, 29 June 2007" in bs.licence_problem("GPL-3.0.txt", GPL2.encode())
    assert "lacks" in bs.licence_problem("GPL-2.0.txt", GPL2.split("END")[0].encode())


def test_compiler_licences_homebrew_layout(tmp_path):
    cellar = tmp_path / "Cellar" / "gcc" / "16.2.0"
    libgf = touch(cellar / "lib" / "gcc" / "current" / "libgfortran.a")
    for n, t in (("COPYING", GPL2), ("COPYING.LIB", LGPL21), ("COPYING.RUNTIME", EXCEPTION + "\n")):
        touch(cellar / n, t)
    fc = fake_fc(tmp_path / "bin", {"libgfortran.a": libgf}, "16")
    found = bs.compiler_licences(fc, common=tmp_path / "none", doc=tmp_path / "none")
    assert {k: v[0] for k, v in found.items()} == {
        "GPL-2.0.txt": str((cellar / "COPYING").resolve()),
        "LGPL-2.1.txt": str((cellar / "COPYING.LIB").resolve()),
        "GCC-exception-3.1.txt": str((cellar / "COPYING.RUNTIME").resolve())}
    assert found["GCC-exception-3.1.txt"][1] == (EXCEPTION + "\n").encode()  # copied as is
    assert all(bs.licence_problem(k, v[1]) is None for k, v in found.items())


def _debian_tree(tmp_path: Path) -> tuple[Path, Path, Path]:
    libgf = touch(tmp_path / "usr/lib/gcc/aarch64-linux-gnu/11/libgfortran.a")
    common = tmp_path / "usr/share/common-licenses"
    touch(common / "GPL-2", GPL2)
    touch(common / "LGPL-2.1", LGPL21)
    doc = tmp_path / "usr/share/doc"
    touch(doc / "gcc-11-base" / "copyright", COPYRIGHT)
    # Ubuntu: libgfortran-11-dev's doc directory is a symlink to gcc-11-base
    (doc / "libgfortran-11-dev").symlink_to("gcc-11-base")
    # a copyright file of a DIFFERENT GCC (gcc-12's libgcc-s1, the pre-#80 fallback) is not used
    touch(doc / "libgcc-s1" / "copyright", "unrelated\n")
    return libgf, common, doc


def test_compiler_licences_debian_layout_asks_dpkg(tmp_path, monkeypatch):
    libgf, common, doc = _debian_tree(tmp_path)
    bindir = tmp_path / "bin"
    fc = fake_fc(bindir, {"libgfortran.a": libgf})
    dq = bindir / "dpkg-query"
    dq.write_text(f'#!/bin/sh\n[ "$2" = "{libgf.resolve()}" ] && echo "libgfortran-11-dev:arm64: $2" && exit 0\nexit 1\n')
    dq.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    found = bs.compiler_licences(fc, common=common, doc=doc)
    assert found["GPL-2.0.txt"] == (str(common / "GPL-2"), GPL2.encode())
    assert found["LGPL-2.1.txt"] == (str(common / "LGPL-2.1"), LGPL21.encode())
    src, data = found["GCC-exception-3.1.txt"]
    assert src == f"{doc / 'libgfortran-11-dev' / 'copyright'} (section 'GCC RUNTIME LIBRARY EXCEPTION')"
    assert data == EXCEPTION.encode()


def test_compiler_licences_debian_layout_without_dpkg(tmp_path, monkeypatch):
    libgf, common, doc = _debian_tree(tmp_path)
    bindir = tmp_path / "bin"
    fc = fake_fc(bindir, {"libgfortran.a": libgf}, "11")
    monkeypatch.setenv("PATH", str(bindir))  # no dpkg-query: falls back to gcc-<major>-base
    found = bs.compiler_licences(fc, common=common, doc=doc)
    assert found["GCC-exception-3.1.txt"][0].startswith(str(doc / "gcc-11-base" / "copyright"))
    assert found["GCC-exception-3.1.txt"][1] == EXCEPTION.encode()
    # another GCC major: its base package is not there, and nothing else is guessed
    fc12 = fake_fc(tmp_path / "bin12", {"libgfortran.a": libgf}, "12")
    assert "GCC-exception-3.1.txt" not in bs.compiler_licences(fc12, common=common, doc=doc)


def test_compiler_licences_without_libgfortran_finds_nothing(tmp_path):
    assert bs.compiler_licences(fake_fc(tmp_path / "bin", {}), common=tmp_path, doc=tmp_path) == {}


# ---------------------------------------------------------------------------------------------
# Opt-in: the real strict build in the existing Linux image (one --rm container, offline)
# ---------------------------------------------------------------------------------------------
IMAGE = "aeroforge-desktop-linux-test:22.04"
INNER = r"""
set -euo pipefail
mkdir -p ~/src && cd ~/src && tar -x
mkdir -p desktop/.cache/solver-tools && cp -R /in/dl desktop/.cache/solver-tools/
JOBS=4 python3 desktop/scripts/build_solvers.py --runtime /tmp/rt --strict --require
for b in /tmp/rt/tools/bin/*; do echo "NEEDED $(basename "$b") $(readelf -d "$b" | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' | tr '\n' ' ')"; done
awk '/^GCC RUNTIME LIBRARY EXCEPTION$/{p=1} p{print} p&&/requirements of the license of GCC\.$/{exit}' \
  /usr/share/doc/gcc-11-base/copyright | cmp - /tmp/rt/tools/licenses/GCC-exception-3.1.txt
echo "SOLVERS $(python3 -c 'import json; print(json.dumps(json.load(open("/tmp/rt/tools/SOLVERS.json"))))')"
"""


def _dl_cache() -> Path | None:
    for d in (DESKTOP / ".cache" / "solver-tools" / "dl", REPO / ".tools" / "dl"):
        if (d / "avl").is_dir() and (d / "xfoil").is_dir():
            return d
    return None


@pytest.mark.slow
@pytest.mark.skipif(os.environ.get("AEROFORGE_VERIFY_DOCKER") != "1",
                    reason=f"opt-in: builds XFOIL/AVL in one --rm container of the local image {IMAGE} "
                    "(AEROFORGE_VERIFY_DOCKER=1); never pulls")
def test_strict_build_in_the_linux_image(tmp_path):
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "image", "inspect", IMAGE], capture_output=True).returncode:
        pytest.skip(f"docker or the local image {IMAGE} is not available")
    dl = _dl_cache()
    if dl is None:
        pytest.skip("no solver tarball cache (.tools/dl or desktop/.cache/solver-tools/dl); the run is offline")
    (tmp_path / "inner.sh").write_text(INNER)
    files = ["desktop/scripts", "desktop/platform-minimums.json", "scripts/build_avl.sh",
             "scripts/build_xfoil.sh", "patches", "LICENSE"]
    src = subprocess.run(["tar", "-c", *files], cwd=REPO, capture_output=True, check=True,
                         env={**os.environ, "COPYFILE_DISABLE": "1"}).stdout
    r = subprocess.run([docker, "run", "--rm", "-i", "--pull", "never", "--network", "none", "--cpus", "4",
                        "-v", f"{dl}:/in/dl:ro", "-v", f"{tmp_path}:/in/t:ro", IMAGE, "bash", "/in/t/inner.sh"],
                       input=src, capture_output=True, timeout=1800)
    out = r.stdout.decode(errors="replace")
    assert r.returncode == 0, out[-3000:] + r.stderr.decode(errors="replace")[-3000:]
    needed = {ln.split()[1]: set(ln.split()[2:]) for ln in out.splitlines() if ln.startswith("NEEDED ")}
    assert set(needed) == {"avl", "xfoil"}
    for libs in needed.values():
        assert libs <= {"libm.so.6", "libc.so.6", "ld-linux-aarch64.so.1", "ld-linux-x86-64.so.2"}, libs
    m = json.loads(next(ln for ln in out.splitlines() if ln.startswith("SOLVERS "))[len("SOLVERS "):])
    assert m["problems"] == []
    assert m["build"]["avl_backend"] == "batched"
    assert "LAPACK-3.10.txt" in m["build"]["licence_sources"]
    for b in m["bundled"]:
        assert b["gcc_runtime"]["libgfortran"] == b["gcc_runtime"]["libgcc"] == "static"
        q = b["gcc_runtime"]["libquadmath"]
        if m["build"]["libquadmath_available"]:  # e.g. an amd64 image
            assert q == "static"
        else:  # the arm64 image's GCC 11 has none: recorded as absent, not claimed static
            assert q.startswith("not linked: this toolchain has no libquadmath"), q
    assert m["build"]["licence_sources"]["GCC-exception-3.1.txt"].endswith(
        "copyright (section 'GCC RUNTIME LIBRARY EXCEPTION')")


def test_licence_sources_never_record_the_home_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(bs.Path, "home", staticmethod(lambda: tmp_path))
    assert bs._public_path(f"{tmp_path}/brew/gcc/COPYING.RUNTIME") == "~/brew/gcc/COPYING.RUNTIME"
    assert bs._public_path("/usr/share/common-licenses/GPL-2") == "/usr/share/common-licenses/GPL-2"
    assert bs._public_path(f"{tmp_path}x/other") == f"{tmp_path}x/other"
