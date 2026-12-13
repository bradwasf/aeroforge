"""Fix round 4 (round-4 verification R4-L1 to R4-L5): link classification, map parsing and
integrity, sources on a link line, the program licence rule."""

from __future__ import annotations

import itertools
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _build_host import build_host_only

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import linkcheck  # noqa: E402
from linkcheck import check_static_links  # noqa: E402
from verify_components_r4_licence import notice_problems  # noqa: E402

WRAP = str(ROOT / "scripts" / "components" / "ccwrap")
DARWIN = sys.platform == "darwin"
needs_ld64 = pytest.mark.skipif(not DARWIN or shutil.which("cc") is None, reason="ld64 (macOS)")

LD64_OK = ("# Path: app\n# Arch: arm64\n# Object files:\n[  0] linker synthesized\n[  1] main.o\n"
           "# Sections:\n# Address\tSize    \tSegment\tSection\n# Symbols:\n# Address\tSize    \tFile  Name\n")
GNU_OK = "Memory Configuration\n\nLinker script and memory map\n"


# =============================================================================================
# R4-L1: classification parses option values; ccwrap and linkcheck use one rule
# =============================================================================================
def _ccwrap_maps(args: list[str], log: Path) -> bool:
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log)}
    subprocess.run(["sh", WRAP, "true", *args], env=env, check=True)
    line = log.read_text().splitlines()[-1]
    return "\tmap=" in line


_WORDS = ["main.o", "-c", "-E", "-S", "-M", "-MM", "-o", "app", "-Xlinker", "-dumpdir", "aux/", "-dumpbase",
          "-dumpbase-ext", ".x", "-dumpversion", "-dumpmachine", "-print-file-name=x", "-lfoo", "-l", "foo",
          "-Wl,-S", "@r.rsp", "--config=x", "-specs", "s", "-Xarch_arm64", "-v", "-", "-MF", "d.d", "-x", "c",
          "-Xclang", "-T", "t.ld", "-D", "-fsyntax-only", "--version", "-Xassembler", "-framework", "Foo"]


def test_ccwrap_and_linkcheck_classify_every_call_alike(tmp_path: Path) -> None:
    """The shell rule and the Python rule agree on every 1- and 2-word list of the words above
    and on an evenly spaced sample of 300 3-word lists (1 981 argument lists)."""
    cases = [list(c) for n in (1, 2) for c in itertools.permutations(_WORDS, n)]
    three = list(itertools.permutations(_WORDS, 3))
    cases += [list(three[i]) for i in range(0, len(three), len(three) // 300)][:300]
    assert len(cases) == 1981
    log = tmp_path / "log"
    mismatches = [c for c in cases if _ccwrap_maps(c, log) != linkcheck.is_link(["cc", *c])]
    assert mismatches == []
    # every map ccwrap created has its own random name
    maps = sorted(tmp_path.glob("log.map.*"))
    assert len(maps) == len({m.name for m in maps}) > 100
    assert all(re.fullmatch(r"log\.map\.[A-Za-z0-9]{10}", m.name) for m in maps)  # mktemp, not $$


@pytest.mark.parametrize("args", [
    "main.o libfoo.a -Xlinker -S -o app", "main.o -Xlinker -E -o app", "main.o -Xlinker -M -o app",
    "main.o -dumpdir aux/ -o app", "main.o -dumpbase app -o app", "main.o -dumpbase-ext .c -o app",
    "main.o -MF -c -o app", "main.o -o -S", "main.o -Xassembler -c -o app", "main.o -Xclang -E -o app",
    # inputs that arrive only through options (or files the wrapper cannot read) make a link
    "-lfoo -o app", "-l foo -o app", "-Wl,libfoo.a -o app", "-Xlinker libfoo.a -o app", "@args.rsp",
    "--config=x.cfg -o app", "--config x.cfg -o app", "-specs=x.specs -o app", "-T script.ld -o app",
    "-framework Foo -o app", "-x c - -o app",
])
def test_these_calls_are_links(args: str) -> None:
    assert linkcheck.is_link(["gcc", *args.split()])


@pytest.mark.parametrize("args", [
    "-c a.c -o a.o", "-E a.c", "-S a.c -o a.s", "-M a.c", "-MM a.c", "-fsyntax-only a.c",
    "-dumpversion", "-dumpfullversion", "-dumpspecs", "-dumpmachine", "-print-file-name=libgcc.a",
    "--print-resource-dir", "--version", "--help", "--help=optimizers", "-### a.o -o app", "-v",
    "-o app", "-dumpdir aux/ -Xlinker -S",
])
def test_these_calls_are_not_links(args: str) -> None:
    assert not linkcheck.is_link(["gcc", *args.split()])


@build_host_only
def test_a_response_file_holding_a_compile_flag_is_a_compile(tmp_path: Path) -> None:
    """ccwrap cannot see inside @file and asks for a map; linkcheck reads the file and leaves a
    compile out. An unreadable response file keeps the call a link (and is refused)."""
    (tmp_path / "c.rsp").write_text("-c x.c -o x.o\n", newline="")
    (tmp_path / "l.map").write_text(LD64_OK, newline="")
    (tmp_path / "unused.map").write_text("", newline="")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc @c.rsp\tmap={tmp_path / 'unused.map'}\n"
                   f"{tmp_path}\tcc main.o -o app\tmap={tmp_path / 'l.map'}\n", newline="")
    assert check_static_links(log, [], linker="ld64", require_maps=True)["link_lines"] == 1
    log.write_text(log.read_text() + f"{tmp_path}\tcc @missing.rsp\tmap={tmp_path / 'unused.map'}\n", newline="")
    with pytest.raises(SystemExit, match=r"missing\.rsp cannot be read"):
        check_static_links(log, [], linker="ld64", require_maps=True)


@needs_ld64
def test_real_link_with_xlinker_s_and_dumpdir_through_ccwrap_is_checked(tmp_path: Path) -> None:
    for name, src in (("foo.c", "int foo(void){return 42;}\n"),
                      ("main.c", "int foo(void);\nint main(void){return foo()==42?7:1;}\n")):
        (tmp_path / name).write_text(src, newline="")
        subprocess.run(["cc", "-c", name], cwd=tmp_path, check=True)
    subprocess.run(["ar", "rcs", "libfoo.a", "foo.o"], cwd=tmp_path, check=True)
    log = tmp_path / "arglog.txt"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log)}
    subprocess.run(["sh", WRAP, "cc", "main.o", "libfoo.a", "-Xlinker", "-S", "-o", "app"],
                   cwd=tmp_path, env=env, check=True)
    assert subprocess.run(["./app"], cwd=tmp_path).returncode == 7
    with pytest.raises(SystemExit, match=r"libfoo\.a \(loaded by the linker, per its map\)"):
        check_static_links(log, [], linker="ld64", require_maps=True)


# =============================================================================================
# R4-L2: the map entry ARCHIVE(MEMBER) is split at the parenthesis balancing the last one
# =============================================================================================
@pytest.mark.parametrize("entry,archive", [
    ("libfoo.a(foo.o)", "libfoo.a"), ("libfoo.a(x(1).o)", "libfoo.a"), ("libfoo.a(x((2)).o)", "libfoo.a"),
    ("/b(1)/libfoo.a(foo.o)", "/b(1)/libfoo.a"), ("/b(1)/libfoo.a(x(1).o)", "/b(1)/libfoo.a"),
    ("libfoo.a[3](foo.o)", "libfoo.a"), ("main.o", None), ("/SDK/usr/lib/libSystem.tbd", None),
    # cannot be split exactly: the whole map is "not understood" (fail closed)
    ("libfoo.a(x(.o)", ""), ("libfoo.a(x).o)", ""), ("lib(1).a(foo.o)", ""), ("(foo.o)", ""),
])
def test_map_entries_are_split_exactly(entry: str, archive: str | None) -> None:
    assert linkcheck._archive_of(entry) == archive


def test_unsplittable_entries_make_the_map_not_understood(tmp_path: Path) -> None:
    for text in ("# Object files:\n[  1] libfoo.a(x(.o)\n# Sections:\n",
                 "Archive member included to satisfy reference by file (symbol)\n\n"
                 "libfoo.a(x).o)\n                              main.o (foo)\n\nMemory Configuration\n",
                 "Archive member included to satisfy reference by file (symbol)\n\n"
                 "an unexpected line\n\nMemory Configuration\n"):
        assert linkcheck.map_archives(text) is None, text


def test_gnu_short_entries_with_parentheses(tmp_path: Path) -> None:
    """GNU ld pads an entry shorter than 29 characters to column 30 and prints the referencing
    file on the same line; the member may hold parentheses there too."""
    text = ("Archive member included to satisfy reference by file (symbol)\n\n"
            f"{'libfoo.a(x(1).o)':<30}main.o (foo)\n"
            f"{'libbar.a(b.o)':<30}(--whole-archive)\n\nMemory Configuration\n")
    assert linkcheck.map_archives(text) == ["libfoo.a", "libbar.a"]


# =============================================================================================
# R4-L3: complete maps only, one per link, unique names, deleted after reading
# =============================================================================================
@pytest.mark.parametrize("cut", [
    LD64_OK.split("# Sections:")[0], LD64_OK.split("# Symbols:")[0], LD64_OK.rstrip("\n"),
    "Archive member included to satisfy reference by file (symbol)\n\nlibfoo.a(foo.o)\n",
], ids=["ld64-no-sections", "ld64-no-symbols", "ld64-no-final-newline", "gnu-no-memory-configuration"])
def test_incomplete_maps_are_refused(tmp_path: Path, cut: str) -> None:
    (tmp_path / "p.map").write_text(cut, newline="")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc main.o -o app\tmap={tmp_path / 'p.map'}\n", newline="")
    with pytest.raises(SystemExit, match=r"incomplete|missing or not understood"):
        check_static_links(log, [], linker="gnu" if "Archive" in cut else "ld64", require_maps=True)


@build_host_only
def test_complete_maps_pass_and_are_deleted_when_asked(tmp_path: Path) -> None:
    log = tmp_path / "arglog.txt"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log)}
    for _ in range(2):
        subprocess.run(["sh", WRAP, "true", "main.o", "-o", "app"], env=env, check=True)
    maps = [Path(m) for m in re.findall(r"map=(\S+)", log.read_text())]
    assert len(set(maps)) == 2 and all(m.is_file() for m in maps)
    for m in maps:
        m.write_text(LD64_OK, newline="")
    res = check_static_links(log, [], linker="ld64", require_maps=True, delete_maps=True)
    assert res["link_lines"] == 2 and not any(m.exists() for m in maps)


def test_one_map_named_by_two_links_is_refused(tmp_path: Path) -> None:
    (tmp_path / "p.map").write_text(GNU_OK, newline="")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc a.o -o a\tmap={tmp_path / 'p.map'}\n"
                   f"{tmp_path}\tgcc b.o -o b\tmap={tmp_path}/./p.map\n", newline="")
    with pytest.raises(SystemExit, match="named by more than one link"):
        check_static_links(log, [], linker="gnu", require_maps=True)


# =============================================================================================
# R4-L4: inputs the driver compiles are not linker inputs; the rest is still checked
# =============================================================================================
def _gnu(tmp_path: Path, args: str) -> dict:
    (tmp_path / "p.map").write_text(GNU_OK, newline="")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc {args}\tmap={tmp_path / 'p.map'}\n", newline="")
    return check_static_links(log, [], linker="gnu", require_maps=True)


@build_host_only
@pytest.mark.parametrize("args", ["a.c b.f90 c.F -o app", "-x c prog.txt -o app", "-xc prog.txt -o app",
                                  "x.cc y.cpp z.s w.S -o app"])
def test_sources_on_a_gnu_link_line_are_compiled_not_scripts(tmp_path: Path, args: str) -> None:
    for f in args.split():
        if not f.startswith("-") and f != "app":
            (tmp_path / f).write_text("int main(void){return 0;}\n", newline="")
    assert _gnu(tmp_path, args)["linker_map_archives"] == []


def test_after_x_none_a_text_input_is_a_linker_script_again(tmp_path: Path) -> None:
    (tmp_path / "prog.txt").write_text("int main(void){return 0;}\n", newline="")
    (tmp_path / "libfoo.a").write_bytes(b"!<arch>\n")
    (tmp_path / "s.ld").write_text("GROUP ( libfoo.a )\n", newline="")
    with pytest.raises(SystemExit, match=r"s\.ld -> libfoo\.a"):
        _gnu(tmp_path, "-x c prog.txt -x none s.ld -o app")
    # an archive named like a source on the line is compiled by the driver (and fails there);
    # an archive with any other name is judged by content
    (tmp_path / "vendor.dat").write_bytes(b"!<arch>\n")
    with pytest.raises(SystemExit, match=r"vendor\.dat"):
        _gnu(tmp_path, "a.c vendor.dat -o app")


@needs_ld64
def test_real_compile_and_link_in_one_call_is_checked_by_the_map(tmp_path: Path) -> None:
    (tmp_path / "foo.c").write_text("int foo(void){return 42;}\n", newline="")
    (tmp_path / "main.c").write_text("int foo(void);\nint main(void){return foo()==42?7:1;}\n", newline="")
    subprocess.run(["cc", "-c", "foo.c"], cwd=tmp_path, check=True)
    subprocess.run(["ar", "rcs", "libfoo.a", "foo.o"], cwd=tmp_path, check=True)
    log = tmp_path / "arglog.txt"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log)}
    subprocess.run(["sh", WRAP, "cc", "main.c", "foo.c", "-o", "ok"], cwd=tmp_path, env=env, check=True)
    assert check_static_links(log, [], linker="ld64", require_maps=True)["link_lines"] == 1
    subprocess.run(["sh", WRAP, "cc", "main.c", "libfoo.a", "-o", "app"], cwd=tmp_path, env=env, check=True)
    with pytest.raises(SystemExit, match=r"libfoo\.a"):
        check_static_links(log, [], linker="ld64", require_maps=True)


# =============================================================================================
# R4-L5: program_licence is one licence id and a top-level operand
# =============================================================================================
GPL, BSD, MIT = "GPL-2.0-or-later", "BSD-3-Clause", "MIT"
GCC_RT = "GPL-3.0-or-later WITH GCC-exception-3.1"


@pytest.mark.parametrize("expr,program,entries,why", [
    (f"{GPL} AND {BSD}", f"({GPL} AND {BSD})", [], "not a single licence id"),
    (f"{GPL} AND {BSD}", f"{GPL} OR {BSD}", [], "not a single licence id"),
    (f"{GPL} AND ({BSD} AND {MIT})", BSD, [("g", GPL), ("m", MIT)], "not a top-level operand"),
    (f"{GPL} AND ({BSD} OR {MIT})", BSD, [("g", GPL)], "not a top-level operand"),
    (f"{GCC_RT} AND {MIT}", "GPL-3.0-or-later", [("m", MIT)], "not a top-level operand"),
    (f"{GPL} AND {BSD}", "bsd-3-clause", [("g", GPL)], "not a top-level operand"),
])
def test_program_licence_forms_that_are_refused(expr: str, program: str, entries: list, why: str) -> None:
    probs = notice_problems(expr, entries, program)
    assert any(why in p for p in probs), probs
    # and nothing it names is exempt: every licence without an entry is reported
    assert any("has no notice entry" in p for p in probs), probs


@pytest.mark.parametrize("expr,program,entries", [
    (GPL, GPL, []),
    (f"{GPL} AND {BSD}", GPL, [("lapack", BSD)]),
    (f"{BSD} AND {GPL}", GPL, [("lapack", BSD)]),
    (f"{GCC_RT} AND {MIT}", GCC_RT, [("m", MIT)]),
    (f"{GPL} AND ({BSD} OR {MIT})", GPL, [("m", MIT)]),
])
def test_program_licence_forms_that_are_accepted(expr: str, program: str, entries: list) -> None:
    assert notice_problems(expr, entries, program) == []
