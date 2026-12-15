"""Issues #54 (O2, O5) and #89 (component builds): follow-ups of the PR #79 review.

* **Nested response files** (#89): ``ccwrap`` copies every response file named inside a
  response file when the call runs, as it already did for the top-level ones; a build's check
  (``require_rsp_copies``) reads every response file from its call-time copy and refuses one
  without a copy.
* **O6** (#89): ``ccwrap`` runs the tool as a child, then logs its exit status and the SHA-256 of
  the link's output (``out_sha256=``); the shipped binary is tied to that hash, so a binary
  overwritten after its checked link is refused.
* **Pinned recipe commits** (#89): the definitions name the commits their fragments record
  (AVL e649fd1, XFOIL fd7c630 from revision 2, benchmarks 9732251), and a builder refuses a
  definition whose ref is not a full commit id.
* **O5** (#54): a ``$ORIGIN/…`` audit module that names a bundled file passes (real ld.so expands
  ``$ORIGIN`` in audit lists, round-4 verification A4.2); an all-empty list loads nothing.
* **O2** (#54): a conflict after part of a multi-component update says what was already updated.

Throwaway keys only (the ``components_helpers`` publisher, in the pytest temporary directory).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _build_host import build_host_only

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "scripts" / "components"
sys.path.insert(0, str(SC))
import binscan  # noqa: E402
import build_dataset  # noqa: E402
import build_solver  # noqa: E402
import linkcheck  # noqa: E402
from linkcheck import check_static_links  # noqa: E402

WRAP = str(SC / "ccwrap")
AVL_XFOIL_COMMIT = "e649fd1d9a608d879274c9e4d69fbdd44fd49c02"  # AVL; XFOIL revision 1
#: XFOIL from revision 2 (#246): the recipe with patch 0002 and the build record
XFOIL_COMMIT = "fd7c630bc5385be7a1570e69336ce7b32216877e"
BENCHMARKS_COMMIT = "973225167b1d45da21efa911be285ea7820a3df0"
needs_ld64 = pytest.mark.skipif(sys.platform != "darwin" or shutil.which("cc") is None,
                                reason="real ld64 links need macOS with cc")
DECL = [{"name": "decl", "archive": r"(^|/)libdecl\.a$"}]

# A stand-in linker: writes FAKE_CONTENT to its -o file (a.out without one) and a non-empty map
# to the path ccwrap asks for, then exits with FAKE_STATUS.
FAKE_LD = r"""#!/bin/sh
out=a.out; take=0
for a do
  if [ "$take" = 1 ]; then out=$a; take=0; continue; fi
  case $a in
    -o) take=1 ;;
    -Wl,-map,*) printf '# Path: x\n' > "${a#-Wl,-map,}" ;;
    -Wl,-Map=*) printf 'Archive member included\n' > "${a#-Wl,-Map=}" ;;
  esac
done
printf '%s' "${FAKE_CONTENT:-linked}" > "$out"
read -r line && printf 'stdin:%s\n' "$line"
exit "${FAKE_STATUS:-0}"
"""


def _wrap(args: list[str], log: Path, cwd: Path, tool: str = "true", stdin: str = "",
          **env: str) -> subprocess.CompletedProcess[str]:
    e = {"PATH": "/usr/bin:/bin", "AEROFORGE_ARGLOG": str(log), **env}
    return subprocess.run(["sh", WRAP, tool, *args], cwd=cwd, env=e, capture_output=True,
                          text=True, input=stdin)


def _fake_ld(d: Path) -> str:
    p = d / "fake-ld"
    p.write_text(FAKE_LD, newline="")
    p.chmod(0o755)
    return str(p)


def _fields(log: Path) -> list[dict[str, str]]:
    return [f for _, _, f in linkcheck.parse_log(log, every_call=True)]


def _ar(path: Path) -> Path:
    """A file that is an ``ar`` archive by content (the check judges content, not names)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"!<arch>\n")
    return path


# =============================================================================================
# #89: response files named inside response files are copied when the call runs
# =============================================================================================
@build_host_only
def test_a_nested_response_file_is_judged_from_its_call_time_copy(tmp_path: Path) -> None:
    """Argument check only (no map): the nested file named an undeclared archive when the call
    ran and was rewritten afterwards. Before #89 the rewritten file was read and passed."""
    _ar(tmp_path / "lib" / "libundecl.a")
    (tmp_path / "link.rsp").write_text("-o p m.o @libs.rsp\n", newline="")
    (tmp_path / "libs.rsp").write_text("lib/libundecl.a\n", newline="")
    log = tmp_path / "log"
    assert _wrap(["@link.rsp"], log, tmp_path).returncode == 0
    (tmp_path / "libs.rsp").write_text("\n", newline="")
    (tmp_path / "link.rsp").unlink()
    with pytest.raises(SystemExit, match="libundecl"):
        check_static_links(log, [], linker="ld64")


@build_host_only
def test_every_nested_form_is_copied_and_a_cycle_ends(tmp_path: Path) -> None:
    (tmp_path / "a.rsp").write_text("-o p m.o @b.rsp '-Wl,-x,@c.rsp' @a.rsp\n", newline="")
    (tmp_path / "b.rsp").write_text("-Xlinker @d.rsp @a.rsp\n", newline="")
    (tmp_path / "c.rsp").write_text("x\n", newline="")
    (tmp_path / "d.rsp").write_text("y\n", newline="")
    (tmp_path / "with space.rsp").write_text("z\n", newline="")
    (tmp_path / "e.rsp").write_text('"@with space.rsp"\n', newline="")
    log = tmp_path / "log"
    assert _wrap(["@a.rsp", "@e.rsp"], log, tmp_path).returncode == 0
    copies = linkcheck.response_copies(_fields(log)[0])
    assert sorted(copies) == ["a.rsp", "b.rsp", "c.rsp", "d.rsp", "e.rsp", "with space.rsp"]
    for name, copy in copies.items():
        assert Path(copy).read_text() == (tmp_path / name).read_text()


@build_host_only
def test_build_mode_refuses_a_response_file_without_a_call_time_copy(tmp_path: Path) -> None:
    (tmp_path / "x.rsp").write_text("-o p m.o @y.rsp\n", newline="")
    (tmp_path / "y.rsp").write_text("m2.o\n", newline="")
    log = tmp_path / "log"
    copy = tmp_path / "log.rsp.AAAAAAAAAA"
    copy.write_text("-o p m.o @y.rsp\n", newline="")
    # the top-level file has a copy, the nested one (as an older ccwrap wrote it) has none
    log.write_text(f"{tmp_path}\t'cc' '@x.rsp'\tquoting=sh\trsp='x.rsp' '{copy}'\n", newline="")
    assert check_static_links(log, [], linker="ld64")["link_lines"] == 1  # the old reading
    with pytest.raises(SystemExit, match=r"y\.rsp has no call-time copy"):
        check_static_links(log, [], linker="ld64", require_rsp_copies=True)
    log.write_text(f"{tmp_path}\t'cc' '@x.rsp'\tquoting=sh\n", newline="")
    with pytest.raises(SystemExit, match=r"x\.rsp has no call-time copy"):
        check_static_links(log, [], linker="ld64", require_rsp_copies=True)


@needs_ld64
def test_a_real_link_through_deleted_nested_response_files_is_checked(tmp_path: Path) -> None:
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n", newline="")
    (tmp_path / "und.c").write_text("int und(void){return 1;}\n", newline="")
    subprocess.run(["cc", "-c", "m.c", "und.c"], cwd=tmp_path, check=True)
    (tmp_path / "lib").mkdir()
    subprocess.run(["ar", "rcs", "lib/libdecl.a", "und.o"], cwd=tmp_path, check=True)
    (tmp_path / "link.rsp").write_text("-o p m.o @libs.rsp\n", newline="")
    (tmp_path / "libs.rsp").write_text("lib/libdecl.a\n", newline="")
    log = tmp_path / "log"
    p = _wrap(["@link.rsp"], log, tmp_path, tool="cc")
    assert p.returncode == 0, p.stderr
    for f in ("link.rsp", "libs.rsp"):  # as Ninja does after a successful command
        (tmp_path / f).unlink()
    res = check_static_links(log, DECL, linker="ld64", require_maps=True, delete_maps=True,
                             require_quoting=True, require_rsp_copies=True)
    assert res["used"] == ["decl"]
    assert not list(tmp_path.glob("log.rsp.*")) and not list(tmp_path.glob("log.map.*"))


# =============================================================================================
# #89 O6: the link's output is hashed when the tool exits; an overwrite later is not tied
# =============================================================================================
@build_host_only
def test_ccwrap_logs_the_status_and_the_hash_of_what_the_link_wrote(tmp_path: Path) -> None:
    log = tmp_path / "log"
    p = _wrap(["-o", "bin-app", "m.o"], log, tmp_path, tool=_fake_ld(tmp_path), stdin="hi\n",
              FAKE_CONTENT="the linked program")
    assert p.returncode == 0, p.stderr
    assert p.stdout == "stdin:hi\n"  # the tool still gets ccwrap's stdin and stdout
    (f,) = _fields(log)
    assert f["status"] == "0"
    assert f["out_sha256"] == hashlib.sha256(b"the linked program").hexdigest()
    assert linkcheck.linked_outputs(log, linker="ld64") == {
        str(tmp_path / "bin-app"): f["out_sha256"]}


def test_a_binary_overwritten_after_its_checked_link_is_not_tied(tmp_path: Path) -> None:
    log = tmp_path / "log"
    assert _wrap(["-o", "avl", "m.o"], log, tmp_path, tool=_fake_ld(tmp_path)).returncode == 0
    (tmp_path / "avl").write_bytes(b"swapped in after the link")
    with pytest.raises(SystemExit, match="no checked link"):
        build_solver._tie_binary(tmp_path / "avl", log, linker="ld64", path_map=None)


def test_a_failed_link_is_logged_with_its_status_and_ties_nothing(tmp_path: Path) -> None:
    log = tmp_path / "log"
    p = _wrap(["-o", "app", "m.o"], log, tmp_path, tool=_fake_ld(tmp_path), FAKE_STATUS="3")
    assert p.returncode == 3
    (f,) = _fields(log)
    assert f["status"] == "3" and "out_sha256" not in f
    assert linkcheck.linked_outputs(log, linker="ld64") == {}


def test_a_compile_is_logged_without_an_output_hash(tmp_path: Path) -> None:
    log = tmp_path / "log"
    assert _wrap(["-c", "-o", "m.o", "m.c"], log, tmp_path, tool=_fake_ld(tmp_path)).returncode == 0
    (f,) = _fields(log)
    assert f["status"] == "0" and "out_sha256" not in f and "map" not in f


def test_a_mapped_line_without_a_logged_hash_ties_nothing(tmp_path: Path) -> None:
    """An older ccwrap line (no out_sha256): the file's content now is not evidence."""
    (tmp_path / "app").write_bytes(b"binary")
    (tmp_path / "app.map").write_text("# Path: app\n", newline="")
    log = tmp_path / "log"
    log.write_text(f"{tmp_path}\t'cc' '-o' 'app' 'm.o'\tquoting=sh\tmap={tmp_path / 'app.map'}\n", newline="")
    assert linkcheck.linked_outputs(log, linker="ld64") == {}


@needs_ld64
def test_a_real_link_logs_the_hash_of_its_binary(tmp_path: Path) -> None:
    (tmp_path / "m.c").write_text("int main(void){return 0;}\n", newline="")
    log = tmp_path / "log"
    assert _wrap(["-o", "app", "m.c"], log, tmp_path, tool="cc").returncode == 0
    sha = hashlib.sha256((tmp_path / "app").read_bytes()).hexdigest()
    assert build_solver._tie_binary(tmp_path / "app", log, linker="ld64", path_map=None) == sha


# =============================================================================================
# #89: the definitions pin the recipe and dataset commits the fragments record
# =============================================================================================
def _defn(cid: str) -> dict:
    return json.loads((ROOT / "packaging/components" / f"{cid}.json").read_text())


def _frag_commit(name: str) -> str:
    d = json.loads((ROOT / "packaging/components/built" / name).read_text())
    return d["provenance"]["recipe"]["git_commit"]


def test_definitions_pin_the_commits_their_fragments_record() -> None:
    for cid, commit in (("avl", AVL_XFOIL_COMMIT), ("xfoil", XFOIL_COMMIT)):
        assert _defn(cid)["build"]["recipe_ref"] == commit
        for plat in ("macos-aarch64", "linux-aarch64"):
            assert _frag_commit(f"{cid}-{plat}.json") == commit
    assert _defn("aeroforge-benchmarks")["build"]["source_ref"] == BENCHMARKS_COMMIT
    assert _frag_commit("aeroforge-benchmarks-any.json") == BENCHMARKS_COMMIT


def test_benchmarks_dataset_0_2_0_ships_the_tp1538_case() -> None:
    """Issue #95: the dataset revision built at BENCHMARKS_COMMIT ships the NASA TP 1538 Table III
    case (reference-only aircraft data) with its transcription records, and the component's
    licence evidence names TP 1538 for that version."""
    d = _defn("aeroforge-benchmarks")
    assert (d["version"], d["revision"]) == ("0.2.0", 1)
    assert d["licence"]["override"]["version"] == "0.2.0"
    frag = json.loads((ROOT / "packaging/components/built/aeroforge-benchmarks-any.json").read_text())
    assert (frag["version"], frag["revision"]) == ("0.2.0", 1)
    assert frag["provenance"]["facts"]["cases"] == 15
    paths = {f["path"] for f in frag["provenance"]["recipe"]["files"]}
    for rel in ("cases/nguyen1979.f16.tp1538-table3.json", "transcription/tp1538-table3.first-read.txt",
                "transcription/tp1538-table3.second-read.json"):
        assert f"validation/benchmarks/{rel}" in paths, rel
    assert "NASA TP 1538" in frag["licence"]["reasons"][0]
    assert "licence candidate" not in frag["licence"]["reasons"][0]
    case = subprocess.run(["git", "show", f"{BENCHMARKS_COMMIT}:validation/benchmarks/cases/"
                           "nguyen1979.f16.tp1538-table3.json"], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout  # fmt: skip
    lic = json.loads(case)["source"]["licence"]
    assert d["build"]["required_licence_marker"] in lic["evidence"]


@pytest.mark.parametrize("commit", [AVL_XFOIL_COMMIT, XFOIL_COMMIT, BENCHMARKS_COMMIT])
def test_pinned_commits_are_on_this_branchs_history(commit: str) -> None:
    """Reachable from HEAD (main's history), so no branch move or gc can lose them."""
    assert subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=ROOT,
                          check=False).returncode == 0


def test_a_solver_build_without_options_uses_the_pinned_commit(monkeypatch) -> None:
    monkeypatch.setattr(build_solver, "git_commit",
                        lambda ref: pytest.fail(f"no ref may be resolved ({ref})"))
    got: list[tuple[str, str]] = []
    monkeypatch.setattr(build_solver, "build",
                        lambda defn, args, commit: got.append((args.source_ref, commit)))
    assert build_solver.main(["--solver", "avl", "--release", "--docker", "gcc:14"]) == 0
    assert got == [(AVL_XFOIL_COMMIT, AVL_XFOIL_COMMIT)] * 2


@pytest.mark.parametrize("ref", ["origin/feat/avl-xfoil", "HEAD", "e649fd1"])
def test_a_definition_naming_a_branch_is_refused(monkeypatch, ref: str) -> None:
    real = build_solver.load_definition

    def load(cid: str) -> dict:
        d = real(cid)
        d["build"]["recipe_ref"] = ref
        return d

    monkeypatch.setattr(build_solver, "load_definition", load)
    monkeypatch.setattr(build_solver, "build", lambda *a: pytest.fail("must not build"))
    with pytest.raises(SystemExit, match=r"xfoil.json build.recipe_ref takes a full commit id"):
        build_solver.main(["--solver", "xfoil"])


def test_an_explicit_recipe_ref_is_still_resolved_once(monkeypatch) -> None:
    monkeypatch.setattr(build_solver, "git_commit", lambda ref: "f" * 40)
    monkeypatch.setattr(build_solver, "_check_commit", lambda c, what="": c)
    got: list[tuple[str, str]] = []
    monkeypatch.setattr(build_solver, "build",
                        lambda defn, args, commit: got.append((args.source_ref, commit)))
    assert build_solver.main(["--solver", "avl", "--recipe-ref", "origin/x"]) == 0
    assert got == [("origin/x", "f" * 40)]


def test_the_dataset_build_uses_the_pinned_commit_and_refuses_a_branch() -> None:
    d = _defn("aeroforge-benchmarks")
    assert build_dataset.pinned_ref(d) == BENCHMARKS_COMMIT
    d["build"]["source_ref"] = "origin/feat/benchmarks"
    with pytest.raises(SystemExit, match="must be a full commit id"):
        build_dataset.pinned_ref(d)


# =============================================================================================
# #54 O5: $ORIGIN audit modules resolve inside the payload; an empty list loads nothing
# =============================================================================================
from verify_components_r2_binscan import LINUX, _problems, elf  # noqa: E402

LD = "/lib/ld-linux-aarch64.so.1"


@pytest.mark.parametrize("tag", [binscan.DT_AUDIT, binscan.DT_DEPAUDIT])
@pytest.mark.parametrize("module", ["$ORIGIN/../lib/libaud.so", "${ORIGIN}/../lib/libaud.so",
                                    "::$ORIGIN/../lib/libaud.so:"])
def test_a_bundled_origin_audit_module_passes(tmp_path: Path, tag: int, module: str) -> None:
    assert _problems(tmp_path, {"bin/app": elf(extra=((tag, module),), interp=LD),
                                "lib/libaud.so": elf(soname="libaud.so")}, LINUX) == []


@pytest.mark.parametrize(("module", "needle"), [
    ("$ORIGIN/../../outside/libaud.so", "escapes the payload"),
    ("$ORIGIN/../lib/missing.so", "does not resolve inside the payload"),
    ("$ORIGINX/libaud.so", "by path"),
    ("bin/libaud.so", "by path"),  # relative: ld.so loads it from the working directory
    ("/opt/evil/libaud.so", "by path"),
])
def test_other_audit_paths_are_still_refused(tmp_path: Path, module: str, needle: str) -> None:
    probs = _problems(tmp_path, {"bin/app": elf(extra=((binscan.DT_AUDIT, module),), interp=LD),
                                 "lib/libaud.so": elf(soname="libaud.so")}, LINUX)
    assert any(needle in p and module in p for p in probs), probs


def test_an_empty_audit_list_loads_nothing(tmp_path: Path) -> None:
    for i, value in enumerate([":", "::", ""]):
        assert _problems(tmp_path / str(i), {
            "bin/app": elf(extra=((binscan.DT_AUDIT, value),), interp=LD)}, LINUX) == [], value


def test_origin_in_a_needed_entry_is_still_refused(tmp_path: Path) -> None:
    """Only audit lists were measured with real ld.so; DT_NEEDED keeps the strict rule."""
    probs = _problems(tmp_path, {"bin/app": elf(needed=("libc.so.6", "$ORIGIN/../lib/libaud.so"),
                                                interp=LD),
                                 "lib/libaud.so": elf(soname="libaud.so")}, LINUX)
    assert any("by path" in p for p in probs), probs


# =============================================================================================
# #54 O2: a conflict after part of an update says what was already updated
# =============================================================================================
@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory):
    from components_helpers import ThrowawayCA

    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def test_a_conflict_after_a_partial_update_names_what_was_updated(tmp_path: Path, ca,
                                                                  monkeypatch) -> None:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components.errors import ConflictError
    from aeroforge.components.manager import plan_digest

    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.add_solver("othersolver", "1.0.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        m.install("othersolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.add_solver("othersolver", "1.1.0")
        pub.publish(2)
        m.refresh()
        digest = plan_digest(s for _, st in m.plan_update() for s in st)
        orig, seen = m.install, []

        def change_second(cid, *a, **k):
            seen.append(cid)
            if len(seen) == 2:  # the second component's plan changes after the first installed
                pub.manifests[:] = [x for x in pub.manifests
                                    if not (x["id"] == cid and x["version"] != "1.0.0")]
                pub.add_solver(cid, "1.1.0", banner="FAKESOLVER Version 1.1.0 rebuilt")
                pub.publish(3)
                m.refresh()
            return orig(cid, *a, **k)

        monkeypatch.setattr(m, "install", change_second)
        with pytest.raises(ConflictError) as ei:
            m.update(expect_plan=digest)
    first = seen[0]
    new = "1.3.0+1" if first == "fakesolver" else "1.1.0+1"
    old = "1.2.0+1" if first == "fakesolver" else "1.0.0+1"
    assert f"already updated by this call: {first} {old} -> {new}" in str(ei.value)
    assert ei.value.completed == [{"id": first, "installed": old, "available": new}]
    assert sorted(r["version"] for r in m.installed(first)) == sorted([old[:-2], new[:-2]])


def test_a_conflict_before_any_update_is_unchanged(tmp_path: Path, ca) -> None:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components.errors import ConflictError

    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.publish(2)
        m.refresh()
        with pytest.raises(ConflictError) as ei:
            m.update(expect_plan="0" * 64)
    assert "already updated" not in str(ei.value)
    assert not hasattr(ei.value, "completed")
