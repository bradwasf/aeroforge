"""Round-4 verification of R3-L1 (linker maps): `linkcheck.py` and `ccwrap`.

Real links run on the host (ld64 through Apple clang and Homebrew GCC). The same attacks were run
with GNU ld 2.44 in `gcc:14` (`--network none`) by `validation/scripts/verify_components_r4_gnu_links.py`;
the GNU map excerpts below are copied from those runs. Each defect is a strict xfail whose
reason names it; the attacks the fix withstands are ordinary tests.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import linkcheck  # noqa: E402
from linkcheck import check_static_links  # noqa: E402

CCWRAP = str(ROOT / "scripts" / "components" / "ccwrap")
DARWIN = sys.platform == "darwin"
needs_ld64 = pytest.mark.skipif(
    not DARWIN or shutil.which("cc") is None, reason="ld64 (macOS) case"
)
GCC = next((g for g in ("gcc-16", "gcc-15", "gcc-14") if shutil.which(g)), None)
needs_gcc_ld64 = pytest.mark.skipif(
    not DARWIN or GCC is None, reason="Homebrew GCC driver on macOS"
)

R4_L1 = (
    "R4-L1: link detection in ccwrap and linkcheck.is_link looks for -c/-E/-S/-M/-MM/-dump* "
    "anywhere in the argument list without parsing option values, so a real link carrying "
    "'-Xlinker -S' (strip debug info; ld64 and GNU ld), '-Xlinker -E' (GNU --export-dynamic) or "
    "'-dumpdir DIR' (GCC) is treated as a compile: no map is requested and the argument layer "
    "skips it. With any other link in the build, an undeclared archive passes"
)
R4_L2 = (
    "R4-L2: the map parsers require the archive member name (ld64 and GNU) and the GNU archive "
    "path to contain no parenthesis, so an archive whose member is named 'x(1).o' disappears from "
    "the parsed map; brought in by a route the argument layer cannot see (clang --config, GCC "
    "-specs=), undeclared code links while both layers pass"
)
R4_L3 = (
    "R4-L3: an ld64 map is accepted without checking that it is complete (the '# Object files:' "
    "header comes first, so a cut inside the list hides every archive after it), and two link "
    "records may name the same map file (ccwrap names it by PID, which the OS reuses), so one "
    "link's map stands in for another's"
)


def sh(cmd: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, shell=True, capture_output=True, text=True)


def _prep(d: Path, cc: str = "cc", member: str = "foo.o", lto: bool = False) -> None:
    """An undeclared archive libfoo.a whose foo() main needs (main exits 7 when it is linked)."""
    fl = "-flto" if lto else ""
    (d / "foo.c").write_text("int foo(void){return 42;}\n")
    (d / "main.c").write_text("int foo(void);\nint main(void){return foo()==42?7:1;}\n")
    (d / "other.c").write_text("int main(void){return 0;}\n")
    for cmd in (
        f"{cc} {fl} -c foo.c -o '{member}'",
        f"{cc} {fl} -c main.c -o main.o",
        f"{cc} -c other.c -o other.o",
        f"ar rcs libfoo.a '{member}'",
    ):
        r = sh(cmd, d)
        assert r.returncode == 0, (cmd, r.stderr)


def _wrapped_link(d: Path, cc: str, args: str, *, clean_link_first: bool = True) -> Path:
    """Link through ccwrap as a build does; return the argument log. A clean link of the same
    build is recorded first (every real recipe has more than one link or the final one)."""
    log = d / "arglog.txt"
    env = dict(os.environ, AEROFORGE_ARGLOG=str(log))
    if clean_link_first:
        assert sh(f"{CCWRAP} {cc} other.o -o other", d, env).returncode == 0
    r = sh(f"{CCWRAP} {cc} {args}", d, env)
    assert r.returncode == 0, r.stderr
    # the undeclared archive really is in the program: main returns 7 only if foo() is linked
    assert sh("./app", d).returncode == 7
    return log


def _refused(log: Path) -> str:
    with pytest.raises(SystemExit) as e:
        check_static_links(log, [], linker="ld64" if DARWIN else "gnu", require_maps=True)
    return str(e.value)


# =============================================================================================
# Attacks the round-3 fix withstands (real ld64 links)
# =============================================================================================
@needs_ld64
@pytest.mark.parametrize(
    "variant,args",
    [
        ("force_load", "main.o -Wl,-force_load,libfoo.a -o app"),
        ("all_load", "main.o -Wl,-all_load libfoo.a -o app"),
        ("nested_response_files", "@outer.rsp -o app"),
        ("map_option_before_ccwraps", "main.o libfoo.a -Wl,-map,/dev/null -o app"),
        ("archive_named_dot_o", "main.o vendor.o -o app"),
    ],
)
def test_ld64_variants_are_refused_through_the_map(tmp_path: Path, variant: str, args: str) -> None:
    _prep(tmp_path)
    (tmp_path / "inner.rsp").write_text("libfoo.a\n")
    (tmp_path / "outer.rsp").write_text("main.o @inner.rsp\n")
    shutil.copy(tmp_path / "libfoo.a", tmp_path / "vendor.o")
    msg = _refused(_wrapped_link(tmp_path, "cc", args))
    assert "(loaded by the linker, per its map)" in msg, msg


@needs_ld64
def test_ld64_lto_bitcode_archive_is_refused_through_the_map(tmp_path: Path) -> None:
    _prep(tmp_path, lto=True)
    msg = _refused(_wrapped_link(tmp_path, "cc", "-flto main.o libfoo.a -o app"))
    assert "libfoo.a (loaded by the linker, per its map)" in msg, msg


@needs_ld64
def test_archive_only_a_config_file_names_is_refused_by_the_map(tmp_path: Path) -> None:
    """clang --config: the argument layer cannot see the archive; the map layer does."""
    _prep(tmp_path)
    (tmp_path / "x.cfg").write_text(f"{tmp_path}/libfoo.a\n")
    msg = _refused(_wrapped_link(tmp_path, "cc", "--config=./x.cfg main.o -o app"))
    assert "libfoo.a (loaded by the linker, per its map)" in msg, msg


# lld 22.1.8 (ziglang 0.17.1 wheel, run in gcc:14 by gcc -fuse-ld=lld through ccwrap): the
# map's first lines, verbatim. Neither ld64's nor GNU ld's markers appear.
LLD_MAP = """             VMA              LMA     Size Align Out     In      Symbol
          2002a8           2002a8       1b     1 .interp
          2002a8           2002a8       1b     1         <internal>:(.interp)
          200370           200370       14     4         /tmp/w/libfoo.a(foo.o):(.text)
"""


@pytest.mark.parametrize("text", [LLD_MAP, "", "\x00\xff garbage"], ids=["lld", "empty", "binary"])
def test_maps_in_other_formats_are_refused(tmp_path: Path, text: str) -> None:
    (tmp_path / "p.map").write_text(text)
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc -fuse-ld=lld main.o -o app\tmap={tmp_path / 'p.map'}\n")
    with pytest.raises(SystemExit, match="missing or not understood"):
        check_static_links(log, [], linker="gnu", require_maps=True)


def test_unreadable_map_is_refused(tmp_path: Path) -> None:
    (tmp_path / "p.map").mkdir()  # a directory where the map should be
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc main.o -o app\tmap={tmp_path / 'p.map'}\n")
    with pytest.raises(SystemExit, match="missing or not understood"):
        check_static_links(log, [], linker="ld64", require_maps=True)


# =============================================================================================
# R4-L1: links classified as compiles
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=R4_L1)
@pytest.mark.parametrize(
    "args",
    [
        "main.o libfoo.a -Xlinker -S -o app",
        "main.o libfoo.a -Xlinker -E -o app",
        "main.o libfoo.a -Xlinker -M -o app",
        "main.o libfoo.a -dumpdir aux/ -o app",
        "main.o libfoo.a -dumpbase app -o app",
    ],
    ids=["Xlinker-S", "Xlinker-E", "Xlinker-M", "dumpdir", "dumpbase"],
)
def test_a_link_with_these_options_is_still_a_link(args: str) -> None:
    assert linkcheck.is_link(["gcc", *args.split()])


def test_compiles_and_queries_are_still_not_links() -> None:  # control for R4-L1's fix
    for args in (
        "-c a.c -o a.o",
        "-E a.c",
        "-S a.c",
        "-M a.c",
        "-print-file-name=libgcc.a",
        "-dumpversion",
        "-dumpmachine",
        "--version",
    ):
        assert not linkcheck.is_link(["gcc", *args.split()]), args


@needs_ld64
@pytest.mark.xfail(strict=True, reason=R4_L1)
def test_ld64_link_with_xlinker_s_is_checked(tmp_path: Path) -> None:
    _prep(tmp_path)
    log = _wrapped_link(tmp_path, "cc", "main.o libfoo.a -Xlinker -S -o app")
    _refused(log)  # today: accepted, {'link_lines': 1, ...}: the second link is not a "link"


@needs_gcc_ld64
@pytest.mark.xfail(strict=True, reason=R4_L1)
def test_ld64_link_with_dumpdir_is_checked(tmp_path: Path) -> None:
    _prep(tmp_path, cc=GCC)  # type: ignore[arg-type]
    (tmp_path / "aux").mkdir()
    log = _wrapped_link(tmp_path, GCC, "main.o libfoo.a -dumpdir aux/ -o app")  # type: ignore[arg-type]
    _refused(log)


# =============================================================================================
# R4-L2: parentheses in archive member names (and GNU archive paths)
# =============================================================================================
# Verbatim from a gcc:14 GNU ld 2.44 map (validation/scripts/verify_components_r4_gnu_links.py,
# case paren_member_specs; temporary directory shortened to /tmp/w).
GNU_PAREN_MAP = """Archive member included to satisfy reference by file (symbol)

/tmp/w/libfoo.a(x(1).o)
                              main.o (foo)

Merging program properties

Discarded input sections

Memory Configuration
"""
# Verbatim from a real ld64 map on this host (`cc main.o libfoo.a -Wl,-map,app.map`, Xcode SDK path
# shortened).
LD64_PAREN_MAP = """# Path: app
# Arch: arm64
# Object files:
[  0] linker synthesized
[  1] main.o
[  2] libfoo.a(x(1).o)
[  3] /SDK/usr/lib/libSystem.tbd
# Sections:
"""


@pytest.mark.xfail(strict=True, reason=R4_L2)
@pytest.mark.parametrize("text", [GNU_PAREN_MAP, LD64_PAREN_MAP], ids=["gnu", "ld64"])
def test_member_names_with_parentheses_keep_their_archive(text: str) -> None:
    assert [Path(a).name for a in linkcheck.map_archives(text)] == ["libfoo.a"]


@pytest.mark.xfail(strict=True, reason=R4_L2)
def test_gnu_archive_path_with_a_parenthesis_is_kept() -> None:
    text = GNU_PAREN_MAP.replace("/tmp/w/libfoo.a(x(1).o)", "/tmp/build(1)/libfoo.a(foo.o)")
    assert [Path(a).name for a in linkcheck.map_archives(text)] == ["libfoo.a"]


@needs_ld64
@pytest.mark.xfail(strict=True, reason=R4_L2)
def test_ld64_real_link_member_with_parentheses_through_a_config_file(tmp_path: Path) -> None:
    _prep(tmp_path, member="x(1).o")
    (tmp_path / "x.cfg").write_text(f"{tmp_path}/libfoo.a\n")
    log = _wrapped_link(tmp_path, "cc", "--config=./x.cfg main.o -o app")
    mp = re.findall(r"map=(\S+)", log.read_text())[-1]
    assert (
        "libfoo.a[" in Path(mp).read_text() or "libfoo.a(" in Path(mp).read_text()
    )  # ld64 lists it
    _refused(log)  # today: accepted with foo() from the undeclared archive in the program


# =============================================================================================
# R4-L3: map completeness and identity
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=R4_L3)
def test_truncated_ld64_map_is_refused(tmp_path: Path) -> None:
    """The real ld64 map of `cc main.o libbar.a libfoo.a`, cut after `main.o` (as a crash or a
    concurrent overwrite would leave it); the arguments name no archive (as with --config)."""
    cut = "# Path: app\n# Arch: arm64\n# Object files:\n[  0] linker synthesized\n[  1] main.o\n"
    (tmp_path / "p.map").write_text(cut)
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc main.o -o app\tmap={tmp_path / 'p.map'}\n")
    with pytest.raises(SystemExit):
        check_static_links(log, [], linker="ld64", require_maps=True)


@pytest.mark.xfail(strict=True, reason=R4_L3)
def test_two_links_cannot_share_one_map(tmp_path: Path) -> None:
    (tmp_path / "p.map").write_text(
        "# Object files:\n[  0] linker synthesized\n[  1] b.o\n# Sections:\n"
    )
    log = tmp_path / "arglog.txt"
    log.write_text(
        f"{tmp_path}\tcc a.o -o a\tmap={tmp_path / 'p.map'}\n"
        f"{tmp_path}\tcc b.o -o b\tmap={tmp_path / 'p.map'}\n"
    )
    with pytest.raises(SystemExit):
        check_static_links(log, [], linker="ld64", require_maps=True)


# =============================================================================================
# R4-L4: a source file on a GNU link line is read as a linker script (false refusal)
# =============================================================================================
R4_L4 = (
    "R4-L4: on GNU ld the argument layer judges every non-option argument by content and reads "
    "any text file as an implicit linker script, so a C or Fortran source file on a link line "
    "(compile and link in one call, 'gcc other.c -o app') is refused as \"linker script text "
    "'int' outside INPUT/GROUP\" although no archive is involved (measured in gcc:14 with a real "
    "link and map: verify_components_r4_gnu_links.py source_on_link_line)"
)


@pytest.mark.xfail(strict=True, reason=R4_L4)
@pytest.mark.parametrize(
    "src,text",
    [("other.c", "int main(void){return 0;}\n"), ("prog.f90", "program p\nend program p\n")],
    ids=["c", "fortran"],
)
def test_gnu_link_line_with_a_source_file_is_accepted(tmp_path: Path, src: str, text: str) -> None:
    (tmp_path / src).write_text(text)
    (tmp_path / "p.map").write_text("Memory Configuration\n\nLinker script and memory map\n")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc {src} -o app\tmap={tmp_path / 'p.map'}\n")
    assert check_static_links(log, [], linker="gnu", require_maps=True)["linker_map_archives"] == []
