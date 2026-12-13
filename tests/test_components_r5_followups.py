"""Issue #54: follow-ups from V-components round 5 (R5-L1/F2, F1, F3, F4, F5).

* **F2 / R5-L1**: ``ccwrap`` logs each call's arguments shell-quoted (``quoting=sh``), so
  ``linkcheck`` reads back exactly the argument list the compiler got; an argument, working
  directory or ``LIBRARY_PATH`` holding a tab or newline (which no log line can carry) stops
  the build. Every call whose linker map was written is checked, whatever the re-read
  arguments look like.
* **F3**: ``ccwrap`` copies each response file (``@file``, ``-Wl,@file``, ``-Xlinker @file``)
  when the call runs, because Ninja deletes it afterwards; ``linkcheck`` reads the call-time
  copy. Without a copy a missing response file is still refused (fail closed).
* **F4**: every declared ``archive`` pattern is anchored to a path component.
* **F5**: every fragment records the tar writer (``publish.py``), ``archive.py`` and
  ``platform-policy.json`` (the fragment gate then notices an edit to any of them).
* **F1**: a release build resolves ``--recipe-ref`` once and builds every platform at that one
  commit; ``--recipe-commit`` takes only a full commit id.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _build_host import build_host_only

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "scripts" / "components"
sys.path.insert(0, str(SC))
import build_solver  # noqa: E402
import linkcheck  # noqa: E402
from _common import load_definition  # noqa: E402
from linkcheck import check_static_links  # noqa: E402

WRAP = str(SC / "ccwrap")
needs_ld64 = pytest.mark.skipif(sys.platform != "darwin" or shutil.which("cc") is None,
                                reason="real ld64 links need macOS with cc")
DECL = [{"name": "decl", "archive": r"(^|/)libdecl\.a$"}]


def _wrap(args: list[str], log: Path, cwd: Path, tool: str = "true", **env: str,
          ) -> subprocess.CompletedProcess[str]:
    e = {"PATH": "/usr/bin:/bin", "AEROFORGE_ARGLOG": str(log), **env}
    return subprocess.run(["sh", WRAP, tool, *args], cwd=cwd, env=e, capture_output=True,
                          text=True)


def _archive(d: Path, name: str) -> Path:
    """A real ``ar`` archive (judged by content) named ``name`` in ``d``."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "und.c").write_text("int und(void){return 1;}\n", newline="")
    subprocess.run(["cc", "-c", "-o", str(d / "und.o"), str(d / "und.c")], check=True)
    subprocess.run(["ar", "rcs", str(d / name), str(d / "und.o")], check=True)
    return d / name


# =============================================================================================
# F2: unambiguous argument log
# =============================================================================================
ODD = ["", " ", "a b", "'", "it's", '"', "\\", "\\'", "$HOME", "`id`", "$(id)", "*", "?", "[a]",
       "~", "#x", "a;b", "a|b", "a&b", "-DUSAGE=\"try --help for usage\"", "-L dir with space",
       "--", "-c d", "é", "\x01", "x=y", "'''", "a''b"]


@build_host_only
def test_ccwrap_logs_every_argument_exactly(tmp_path: Path) -> None:
    log = tmp_path / "log"
    for i, a in enumerate(ODD):
        args = ["-o", "p", f"m{i}.o", a, "-lfoo"]
        assert _wrap(args, log, tmp_path).returncode == 0, a
    calls = linkcheck.parse_log(log, every_call=True)
    assert [argv for _, argv, _ in calls] == [["true", "-o", "p", f"m{i}.o", a, "-lfoo"]
                                            for i, a in enumerate(ODD)]
    assert all(f.get("quoting") == "sh" for _, _, f in calls)
    assert all(cwd == str(tmp_path.resolve()) for cwd, _, _ in calls)


def test_quoted_stop_word_does_not_hide_a_link(tmp_path: Path) -> None:
    """The R5-L1 words inside one quoted argument: still one argument, still a link."""
    log = tmp_path / "log"
    for w in ("-c", "-E", "-S", "-M", "--help", "--version", "-print-file-name=x"):
        assert _wrap([f'-DX="a {w} b"', "-o", "p", "m.o"], log, tmp_path).returncode == 0
    calls = linkcheck.parse_log(log)
    assert len(calls) == 7 and all("map" in f for _, _, f in calls)


@build_host_only
@pytest.mark.parametrize("bad", ["a\tb", "a\nb", "\t", "\n", "x\n"])
def test_an_argument_with_a_tab_or_newline_stops_the_call(tmp_path: Path, bad: str) -> None:
    log = tmp_path / "log"
    marker = tmp_path / "ran"
    p = _wrap(["-c", f"touch {marker}", bad], log, tmp_path, tool="sh")
    assert p.returncode != 0 and "tab or newline" in p.stderr, p
    assert not marker.exists()  # the tool never ran
    assert not log.exists() or log.read_text() == ""


@build_host_only
@pytest.mark.parametrize("name", ["dir\twith tab", "dir\nwith newline", "ends with newline\n"])
def test_a_working_directory_with_a_tab_or_newline_stops_the_call(tmp_path: Path, name: str,
                                                                    ) -> None:
    d = tmp_path / name
    d.mkdir()
    p = _wrap(["-o", "p", "m.o"], tmp_path / "log", d)
    assert p.returncode != 0 and "tab or newline" in p.stderr, p


def test_library_path_or_log_path_with_a_newline_stops_the_call(tmp_path: Path) -> None:
    p = _wrap(["-o", "p", "m.o"], tmp_path / "log", tmp_path, LIBRARY_PATH="/a\n/b")
    assert p.returncode != 0 and "tab or newline" in p.stderr, p
    p = _wrap(["-o", "p", "m.o"], tmp_path / "lo\tg", tmp_path)
    assert p.returncode != 0 and "tab or newline" in p.stderr, p


@build_host_only
def test_without_a_log_ccwrap_only_runs_the_tool(tmp_path: Path) -> None:
    """Control: the tab/newline refusal is about the log; with no log ccwrap is transparent."""
    p = subprocess.run(["sh", WRAP, "printf", "%s|", "a\tb", "c\nd"], capture_output=True,
                       text=True, env={"PATH": "/usr/bin:/bin"})
    assert p.returncode == 0 and p.stdout == "a\tb|c\nd|"


def test_a_tampered_quoted_line_is_refused(tmp_path: Path) -> None:
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\t'cc' '-o' 'p\tquoting=sh\n", newline="")  # unbalanced quote
    with pytest.raises(SystemExit, match="cannot be read"):
        linkcheck.parse_log(log)


def test_legacy_space_joined_lines_still_parse(tmp_path: Path) -> None:
    """Hand-written logs in the old format (tests, older tools) keep their meaning."""
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc -o p m.o -lfoo\tmap=/x\n", newline="")
    assert linkcheck.parse_log(log) == [(str(tmp_path), ["cc", "-o", "p", "m.o", "-lfoo"],
                                         {"map": "/x"})]


@needs_ld64
def test_mapped_link_is_checked_even_if_its_logged_line_reads_as_a_compile(tmp_path: Path,
                                                                           ) -> None:
    """Part 1 of the R5-L1 fix, independent of the log format: a call whose linker map exists
    is checked, here with a legacy line re-split on spaces into a "compile"."""
    _archive(tmp_path, "libundecl.a")
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n", newline="")
    mp = tmp_path / "p.map"
    subprocess.run(["cc", "-o", "p", "m.c", "libundecl.a", f"-Wl,-map,{mp}"], cwd=tmp_path,
                   check=True)
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc -o h ok.o\tmap={tmp_path / 'h.map'}\n"
                   f"{tmp_path}\tcc -DUSAGE=\"try --help for usage\" -o p m.c libundecl.a"
                   f"\tmap={mp}\n", newline="")
    assert not linkcheck.is_link(["cc", "-DUSAGE=\"try", "--help", "for", "usage\""])
    (tmp_path / "h.map").write_text(
        "# Path: h\n# Arch: arm64\n# Object files:\n[  0] linker synthesized\n[  1] ok.o\n"
        "# Sections:\n# Address\tSize    \tSegment\tSection\n# Symbols:\n# Address\tSize\n", newline="")
    with pytest.raises(SystemExit, match="libundecl"):
        check_static_links(log, [], linker="ld64", require_maps=True)


@build_host_only
def test_unwritten_map_of_a_compile_through_a_response_file_is_not_required(tmp_path: Path,
                                                                            ) -> None:
    """Control: ccwrap asks for a map for ``cc @c.rsp`` (it cannot see inside); the file holds
    ``-c``, no map is written, and the call is no link (unchanged since round 4)."""
    (tmp_path / "c.rsp").write_text("-c main.c\n", newline="")
    ld = ("# Path: p\n# Arch: arm64\n# Object files:\n[  0] linker synthesized\n[  1] main.o\n"
          "# Sections:\n# Address\tSize\n# Symbols:\n# Address\tSize\n")
    (tmp_path / "p.map").write_text(ld, newline="")
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc @c.rsp\tmap={tmp_path / 'never-written.map'}\n"
                   f"{tmp_path}\tcc -o p main.o\tmap={tmp_path / 'p.map'}\n", newline="")
    assert check_static_links(log, [], linker="ld64", require_maps=True)["link_lines"] == 1


@needs_ld64
@pytest.mark.parametrize("d", ["build (1)", "sp ace", "deep/dir (copy)/lib"])
def test_L_directory_with_spaces_is_judged_not_refused(tmp_path: Path, d: str) -> None:
    """Round 5 B5.2 refused these fail closed (the log split the -L value); now the declared
    archive is accepted and an undeclared one refused, through ccwrap and real ld64."""
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n", newline="")
    for name, ok in (("libdecl.a", True), ("libundecl.a", False)):
        case = tmp_path / name
        _archive(case / d, name)
        log = case / "log"
        lib = name[3:-2]
        p = _wrap(["-O2", "-o", "p", str(tmp_path / "m.c"), f"-L{d}", f"-l{lib}"], log, case,
                  tool="cc")
        assert p.returncode == 0, p.stderr
        if ok:
            assert check_static_links(log, DECL, linker="ld64", require_maps=True,
                                      delete_maps=True)["link_lines"] == 1
        else:
            with pytest.raises(SystemExit, match="libundecl"):
                check_static_links(log, DECL, linker="ld64", require_maps=True,
                                   delete_maps=True)


# =============================================================================================
# F3: response files deleted after the call (Ninja)
# =============================================================================================
@needs_ld64
@pytest.mark.parametrize("form", ["driver", "wl", "xlinker"])
def test_link_through_a_deleted_response_file_is_checked_from_its_copy(tmp_path: Path,
                                                                       form: str) -> None:
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n", newline="")
    subprocess.run(["cc", "-c", "m.c"], cwd=tmp_path, check=True)
    _archive(tmp_path / "lib", "libdecl.a")
    if form == "driver":
        (tmp_path / "link.rsp").write_text("-o p m.o lib/libdecl.a\n", newline="")
        args = ["@link.rsp"]
    else:
        (tmp_path / "link.rsp").write_text("lib/libdecl.a\n", newline="")
        args = ["-o", "p", "m.o", *(["-Wl,@link.rsp"] if form == "wl"
                                    else ["-Xlinker", "@link.rsp"])]
    log = tmp_path / "log"
    p = _wrap(args, log, tmp_path, tool="cc")
    assert p.returncode == 0, p.stderr
    (tmp_path / "link.rsp").unlink()  # as Ninja does after a successful command
    copies = list(tmp_path.glob("log.rsp.*"))
    assert len(copies) == 1
    res = check_static_links(log, DECL, linker="ld64", require_maps=True, delete_maps=True)
    assert res["used"] == ["decl"]
    assert not list(tmp_path.glob("log.rsp.*")) and not list(tmp_path.glob("log.map.*"))


@build_host_only
def test_the_call_time_copy_is_judged_not_a_rewritten_file(tmp_path: Path) -> None:
    """Without a map (argument check only), the archive the response file named when the
    call ran is found although the file was rewritten afterwards."""
    if shutil.which("cc") is None:
        pytest.skip("needs cc and ar")
    _archive(tmp_path / "lib", "libundecl.a")
    (tmp_path / "link.rsp").write_text("-o p m.o lib/libundecl.a\n", newline="")
    log = tmp_path / "log"
    assert _wrap(["@link.rsp"], log, tmp_path).returncode == 0
    (tmp_path / "link.rsp").write_text("-o p m.o\n", newline="")
    with pytest.raises(SystemExit, match="libundecl"):
        check_static_links(log, [], linker="ld64")


def test_a_missing_response_file_without_a_copy_is_still_refused(tmp_path: Path) -> None:
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc @gone.rsp\n", newline="")
    with pytest.raises(SystemExit, match="cannot be read"):
        check_static_links(log, [], linker="ld64")
    # and a recorded copy that is gone is refused too
    log.write_text(f"{tmp_path}\t'cc' '@gone.rsp'\tquoting=sh\trsp='gone.rsp' "
                   f"'{tmp_path}/log.rsp.AAAAAAAAAA'\n", newline="")
    with pytest.raises(SystemExit, match="cannot be read"):
        check_static_links(log, [], linker="ld64")


def test_a_relative_copy_path_is_not_followed(tmp_path: Path) -> None:
    """ccwrap writes absolute copy paths; a relative one in the log is refused."""
    (tmp_path / "x.rsp").write_text("-o p m.o\n", newline="")
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\t'cc' '@gone.rsp'\tquoting=sh\trsp='gone.rsp' 'x.rsp'\n", newline="")
    with pytest.raises(SystemExit, match="cannot be read"):
        check_static_links(log, [], linker="ld64")


# =============================================================================================
# F4: anchored archive patterns
# =============================================================================================
@pytest.mark.parametrize("cid", ["avl", "xfoil"])
def test_archive_patterns_are_anchored_to_a_path_component(cid: str) -> None:
    pats = [s["archive"] for s in load_definition(cid)["build"]["static_libraries"]
            if "archive" in s]
    assert pats
    for p in pats:
        assert p.startswith("(^|/)") and p.endswith("$"), p
    for good, bad in (("/x/libPltDP.a", "/x/foolibPltz.a"), ("/x/libeispack.a",
                                                            "/x/foolibeispack.a"),
                      ("libPlt.a", "xlibPlt.a"), ("/w/b/libgfortran.a", "/w/b/mylibgfortran.a")):
        hit = [p for p in pats if re.search(p, good)]
        if cid == "xfoil" and "eispack" in good:
            continue
        assert hit, (cid, good)
        assert not [p for p in pats if re.search(p, bad)], (cid, bad)


# =============================================================================================
# F5: fragments record the artifact writers and the platform policy
# =============================================================================================
F5_FILES = ("python/aeroforge/components/publish.py", "python/aeroforge/components/archive.py",
            "packaging/components/platform-policy.json")


@pytest.mark.parametrize("frag", sorted(p.name for p in (ROOT / "packaging/components/built")
                                        .glob("*.json")))
def test_every_fragment_records_the_writers_and_the_platform_policy(frag: str) -> None:
    d = json.loads((ROOT / "packaging/components/built" / frag).read_text())
    rec = {f["path"]: f["sha256"] for f in d["provenance"]["recipe"]["files"]}
    for p in F5_FILES:
        assert p in rec, (frag, p)
        assert rec[p] == hashlib.sha256((ROOT / p).read_bytes()).hexdigest(), (frag, p)


def test_builders_record_the_same_inputs() -> None:
    import _common

    assert tuple(_common.ARTIFACT_INPUTS) == F5_FILES


# =============================================================================================
# F1: one recipe commit per release
# =============================================================================================
def test_release_build_resolves_the_ref_once(monkeypatch, tmp_path: Path) -> None:
    """The ref moves between the platform builds (another session fetched): both builds
    still get the commit resolved once at the start."""
    commits = iter(["a" * 40, "b" * 40, "c" * 40])
    resolved: list[str] = []

    def git_commit(ref: str) -> str:
        resolved.append(ref)
        return next(commits)

    built: list[tuple[str | None, str]] = []
    monkeypatch.setattr(build_solver, "git_commit", git_commit)
    monkeypatch.setattr(build_solver, "build",
                        lambda defn, args, commit: built.append((args.docker, commit)))
    monkeypatch.setattr(build_solver, "_check_commit", lambda c: c)
    # an explicit ref: the definition itself pins a commit since issue #89
    assert build_solver.main(["--solver", "avl", "--release", "--docker", "gcc:14",
                              "--recipe-ref", "origin/feat/avl-xfoil"]) == 0
    assert resolved == ["origin/feat/avl-xfoil"]
    assert built == [(None, "a" * 40), ("gcc:14", "a" * 40)]


@pytest.mark.parametrize("bad", ["origin/feat/avl-xfoil", "HEAD", "e649fd1", "E" * 40,
                                 "e649fd1d9a608d879274c9e4d69fbdd44fd49c0", "-x" + "0" * 38])
def test_recipe_commit_takes_only_a_full_commit_id(bad: str) -> None:
    with pytest.raises(SystemExit, match="full commit id"):
        build_solver._check_commit(bad)


def test_recipe_commit_must_name_a_commit_object() -> None:
    blob = subprocess.run(["git", "rev-parse", "HEAD:pyproject.toml"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()
    with pytest.raises(SystemExit, match="not a commit"):
        build_solver._check_commit(blob)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()
    assert build_solver._check_commit(head) == head


def test_recipe_ref_and_recipe_commit_are_exclusive() -> None:
    with pytest.raises(SystemExit):
        build_solver.main(["--solver", "avl", "--recipe-ref", "x", "--recipe-commit", "0" * 40])


def test_release_needs_the_linux_image() -> None:
    with pytest.raises(SystemExit, match="--docker"):
        build_solver.main(["--solver", "avl", "--release"])


def test_a_single_platform_build_with_recipe_commit_does_not_resolve_a_ref(monkeypatch) -> None:
    monkeypatch.setattr(build_solver, "git_commit",
                        lambda ref: pytest.fail("the ref must not be resolved"))
    got: list[str] = []
    monkeypatch.setattr(build_solver, "build", lambda defn, args, commit: got.append(commit))
    monkeypatch.setattr(build_solver, "_check_commit", lambda c: c)
    assert build_solver.main(["--solver", "xfoil", "--recipe-commit", "d" * 40]) == 0
    assert got == ["d" * 40]


@build_host_only
def test_compiled_source_check_reads_the_quoted_log(tmp_path: Path) -> None:
    """check_compiled_sources finds a compiled file in a quoted log line (its argument list,
    not the raw text: a quoted name ends in a quote)."""
    log = tmp_path / "log"
    assert _wrap(["-c", "src/matrix-lapacksubs.f", "-o", "x.o"], log, tmp_path).returncode == 0
    assert "matrix-lapacksubs.f" in build_solver._compiled_basenames(log)
    log.write_text(f"{tmp_path}\t'gfortran' '-c' 'a b/eispack.f'\tquoting=sh\n", newline="")
    assert "eispack.f" in build_solver._compiled_basenames(log)
    assert "b/eispack.f'" not in build_solver._compiled_basenames(log)
    assert os.path.basename("a b/eispack.f") == "eispack.f"


# =============================================================================================
# O6 (carried from round 4): the shipped binary is the output of a checked, mapped link
# =============================================================================================
@needs_ld64
def test_binary_is_tied_to_a_mapped_link(tmp_path: Path) -> None:
    (tmp_path / "m.c").write_text("int main(void){return 0;}\n", newline="")
    (tmp_path / "bin").mkdir()
    log = tmp_path / "log"
    assert _wrap(["-o", "bin/app", "m.c"], log, tmp_path, tool="cc").returncode == 0
    app = tmp_path / "bin" / "app"
    sha = hashlib.sha256(app.read_bytes()).hexdigest()
    assert linkcheck.linked_outputs(log, linker="ld64") == {str(app): sha}
    # a binary no recorded link produced (built outside ccwrap, or swapped in) is not tied
    subprocess.run(["cc", "-O1", "-o", str(tmp_path / "other"), "m.c"], cwd=tmp_path, check=True)
    other = hashlib.sha256((tmp_path / "other").read_bytes()).hexdigest()
    assert other not in linkcheck.linked_outputs(log, linker="ld64").values()


def test_an_unmapped_or_unwritten_link_ties_nothing(tmp_path: Path) -> None:
    (tmp_path / "app").write_bytes(b"\xcf\xfa\xed\xfe binary")
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc -o app m.o\n"  # no map: not a checked link
                   f"{tmp_path}\tcc -o app m.o\tmap={tmp_path / 'empty.map'}\n", newline="")
    (tmp_path / "empty.map").write_text("", newline="")  # mktemp's file, never written by a linker
    assert linkcheck.linked_outputs(log, linker="ld64") == {}


def test_build_refuses_a_binary_no_mapped_link_produced(tmp_path: Path) -> None:
    exe = tmp_path / "avl"
    exe.write_bytes(b"swapped")
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\tcc -o avl m.o\n", newline="")
    with pytest.raises(SystemExit, match="no checked link"):
        build_solver._tie_binary(exe, log, linker="ld64", path_map=None)


# =============================================================================================
# PR #79 review B1: the log is split on newlines only; no map goes unaccounted
# =============================================================================================
LINE_BREAKS = ["a\rb", "\r", "x\r", "a\x0bb", "a\x0cb", "a\x1cb", "a\x1db", "a\x1eb",
               "a\u0085b", "a b", "a b"]


@build_host_only
def test_ccwrap_log_reads_back_exactly_with_other_line_breaks(tmp_path: Path) -> None:
    """``ccwrap`` refuses only tab and newline; every other character ``str.splitlines`` breaks
    at must read back inside its argument, with the line's fields (``map=``) intact."""
    log = tmp_path / "log"
    for i, a in enumerate(LINE_BREAKS):
        assert _wrap(["-o", "p", f"m{i}.o", a, "-lfoo"], log, tmp_path).returncode == 0, a
    calls = linkcheck.parse_log(log, every_call=True)
    assert [argv for _, argv, _ in calls] == [["true", "-o", "p", f"m{i}.o", a, "-lfoo"]
                                            for i, a in enumerate(LINE_BREAKS)]
    assert all("map" in f and f.get("quoting") == "sh" for _, _, f in calls)


@build_host_only
def test_a_carriage_return_in_a_response_file_name_keeps_the_map_field(tmp_path: Path) -> None:
    log = tmp_path / "log"
    (tmp_path / "rsp\r").write_text("", newline="")
    assert _wrap(["-o", "p", "m.o", "@rsp\r"], log, tmp_path).returncode == 0
    [(_, argv, fields)] = linkcheck.parse_log(log, every_call=True)
    assert argv[-1] == "@rsp\r" and "map" in fields
    assert list(linkcheck.response_copies(fields) or {}) == ["rsp\r"]


@needs_ld64
def test_carriage_return_cannot_hide_a_partial_links_map(tmp_path: Path) -> None:
    """The reviewer's reproduction with real ld64: a partial link pulls in an undeclared
    archive and names a response file ending in ``\\r``; the final link only names the object.
    Before the fix the ``\\r`` cut ``map=`` off the partial link's line and the build passed."""
    _archive(tmp_path, "libundecl.a")
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n", newline="")
    subprocess.run(["cc", "-c", "-o", "m.o", "m.c"], cwd=tmp_path, check=True)
    (tmp_path / "rsp\r").write_text("", newline="")
    log = tmp_path / "arglog.txt"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    p = _wrap(["-r", "-o", "big.o", "m.o", "-Wl,-force_load,libundecl.a", "-DQ= -c ", "@rsp\r"],
              log, tmp_path, tool="cc", **env)
    assert p.returncode == 0, p.stderr
    p = _wrap(["-o", "prog", "big.o"], log, tmp_path, tool="cc", **env)
    assert p.returncode == 0, p.stderr
    with pytest.raises(SystemExit, match="libundecl"):
        check_static_links(log, [], linker="ld64", require_maps=True, require_quoting=True)


_LD64_MAP = ("# Path: p\n# Arch: arm64\n# Object files:\n[  0] linker synthesized\n[  1] m.o\n"
             "# Sections:\n# Address\tSize\n# Symbols:\n# Address\tSize\n")


def _one_link_log(tmp_path: Path) -> Path:
    log = tmp_path / "arglog.txt"
    mp = tmp_path / "arglog.txt.map.AAAAAAAAAA"
    mp.write_text(_LD64_MAP, newline="")
    log.write_text(f"{tmp_path}\t'cc' '-o' 'p' 'm.o'\tquoting=sh\tmap={mp}\n", newline="")
    return log


@build_host_only
def test_a_written_map_no_log_line_claims_is_refused(tmp_path: Path) -> None:
    """Belt and braces: whatever happened to a log line, a non-empty ``ccwrap`` map on disk
    that no checked link names is a link that was never checked."""
    log = _one_link_log(tmp_path)
    assert check_static_links(log, [], linker="ld64", require_maps=True)["link_lines"] == 1
    (tmp_path / "arglog.txt.map.BBBBBBBBBB").write_text(_LD64_MAP, newline="")
    with pytest.raises(SystemExit, match="named by no checked link"):
        check_static_links(log, [], linker="ld64", require_maps=True)
    # without require_maps (reports on old logs) nothing on disk is consulted
    assert check_static_links(log, [], linker="ld64")["link_lines"] == 1


@build_host_only
def test_an_empty_unclaimed_map_is_accepted_and_deleted(tmp_path: Path) -> None:
    """Control: ``mktemp`` creates a map for every call that may link; one never written
    (a compile through a response file) is not a link, and a build deletes it."""
    log = _one_link_log(tmp_path)
    empty = tmp_path / "arglog.txt.map.CCCCCCCCCC"
    empty.write_text("", newline="")
    assert check_static_links(log, [], linker="ld64", require_maps=True,
                              delete_maps=True)["link_lines"] == 1
    assert not empty.exists() and not (tmp_path / "arglog.txt.map.AAAAAAAAAA").exists()


def test_build_mode_refuses_a_line_ccwrap_did_not_write(tmp_path: Path) -> None:
    log = _one_link_log(tmp_path)
    with log.open("a") as fh:
        fh.write(f"{tmp_path}\tcc -o q m.o\n")
    with pytest.raises(SystemExit, match="not written by ccwrap"):
        check_static_links(log, [], linker="ld64", require_maps=True, require_quoting=True)
    with pytest.raises(SystemExit, match="not written by ccwrap"):
        linkcheck.parse_log(log, require_quoting=True)
