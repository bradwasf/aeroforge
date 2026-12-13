"""Independent re-check of the components fix rounds §17 (issue #54) and §18 (issues #54, #89).

Verifier tests, written by the round-7 verifier (validation/reports/components.md §19). Each test
encodes one adversarial check of a claim in §17/§18 or of the security core (signatures, hashes,
archive extraction). A confirmed defect is a strict xfail naming its ID (C-R7-n).

Throwaway keys only (the ``components_helpers`` publisher, in the pytest temporary directory).
Nothing here starts a process that outlives its test; the HTTPS test server binds 127.0.0.1 on
an ephemeral port.
"""

from __future__ import annotations

import errno
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "scripts" / "components"
sys.path.insert(0, str(SC))
import binscan  # noqa: E402
import linkcheck  # noqa: E402
from linkcheck import check_static_links  # noqa: E402
from verify_components_r2_binscan import LINUX, _problems, elf  # noqa: E402

WRAP = str(SC / "ccwrap")
LD = "/lib/ld-linux-aarch64.so.1"
DECL = [{"name": "decl", "archive": r"(^|/)libdecl\.a$"}]


def _wrap(
    args: list[str], log: Path, cwd: Path, tool: str = "true"
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin", "AEROFORGE_ARGLOG": str(log)}
    return subprocess.run(
        ["sh", WRAP, tool, *args], cwd=cwd, env=env, capture_output=True, text=True, input=""
    )


# =============================================================================================
# §17 R5-L1/F2: the quoted log reads back exactly; only tab and newline are refused
# =============================================================================================
@pytest.mark.parametrize(
    "odd",
    [
        "a\rb",
        "a\x0bb",
        "a\x0cb",
        "a\u2028b",
        "a\x85b",
        "it's",
        "x y",
        "$HOME",
        "`id`",
        "\\n",
        '"q"',
        "-Wl,a b,c",
    ],
)
def test_r7_odd_arguments_read_back_exactly(tmp_path: Path, odd: str) -> None:
    log = tmp_path / "args.log"
    r = _wrap(["-c", odd, "x.c"], log, tmp_path)
    assert r.returncode == 0, r.stderr
    [(cwd, argv, fields)] = linkcheck.parse_log(log, every_call=True, require_quoting=True)
    assert argv == ["true", "-c", odd, "x.c"]
    assert fields["quoting"] == "sh" and fields["status"] == "0"
    assert Path(cwd).resolve() == tmp_path.resolve()


@pytest.mark.parametrize("bad", ["a\tb", "a\nb"])
def test_r7_tab_or_newline_stops_the_call_before_the_tool_runs(tmp_path: Path, bad: str) -> None:
    log, marker = tmp_path / "args.log", tmp_path / "ran"
    r = _wrap([str(marker), bad], log, tmp_path, tool="touch")
    assert r.returncode == 2 and "tab or newline" in r.stderr
    assert not marker.exists() and not log.exists()


def test_r7_log_path_with_space_and_quote_round_trips_its_copies(tmp_path: Path) -> None:
    d = tmp_path / "it's a dir"
    d.mkdir()
    log = d / "args.log"
    (tmp_path / "f.rsp").write_text("-c x.c\n")
    r = _wrap(["@f.rsp"], log, tmp_path)
    assert r.returncode == 0, r.stderr
    [(_, _, fields)] = linkcheck.parse_log(log, every_call=True, require_quoting=True)
    copies = linkcheck.response_copies(fields)
    assert copies is not None and set(copies) == {"f.rsp"}
    assert Path(copies["f.rsp"]).read_text() == "-c x.c\n"
    assert Path(copies["f.rsp"]).parent == d


# =============================================================================================
# §18 #89 nested response files: names the copy cannot record are refused in build mode
# =============================================================================================
def _check_build(log: Path) -> None:
    check_static_links(log, DECL, linker="ld64", require_quoting=True, require_rsp_copies=True)


def test_r7_nested_name_with_a_newline_has_no_copy_and_is_refused(tmp_path: Path) -> None:
    (tmp_path / "top.rsp").write_text("'@in\nner.rsp'\n")
    (tmp_path / "in\nner.rsp").write_text(str(tmp_path / "libundecl.a") + "\n")
    log = tmp_path / "args.log"
    assert _wrap(["@top.rsp", "-o", "app"], log, tmp_path).returncode == 0
    with pytest.raises(SystemExit, match="has no call-time copy"):
        _check_build(log)


def test_r7_unparsable_nested_file_is_refused(tmp_path: Path) -> None:
    (tmp_path / "top.rsp").write_text("@inner.rsp\n")
    (tmp_path / "inner.rsp").write_text("'unterminated\n")
    log = tmp_path / "args.log"
    assert _wrap(["@top.rsp", "-o", "app"], log, tmp_path).returncode == 0
    with pytest.raises(SystemExit, match=r"cannot be parsed|cannot be read|no call-time copy"):
        _check_build(log)


@pytest.mark.skipif(sys.platform != "darwin" or shutil.which("cc") is None, reason="needs macOS cc")
def test_r7_driver_resolves_a_nested_response_file_against_the_working_directory(
    tmp_path: Path,
) -> None:
    """ccwrap copies a nested ``@name`` relative to the call's directory. That is right only if
    the driver resolves it there too, not against the including file's directory (measured)."""
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "top.rsp").write_text("@sub.rsp\n")
    (tmp_path / "dir" / "sub.rsp").write_text("-DFROMDIR\n")
    (tmp_path / "sub.rsp").write_text("-DFROMCWD\n")
    (tmp_path / "x.c").write_text("int x;\n")
    out = subprocess.run(
        ["cc", "-E", "-dM", "@dir/top.rsp", "x.c"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "FROMCWD" in out and "FROMDIR" not in out
    log = tmp_path / "args.log"
    assert _wrap(["-E", "-dM", "@dir/top.rsp", "x.c"], log, tmp_path, tool="cc").returncode == 0
    [(_, _, fields)] = linkcheck.parse_log(log, every_call=True)
    copies = linkcheck.response_copies(fields)
    assert copies is not None and Path(copies["sub.rsp"]).read_text() == "-DFROMCWD\n"


# =============================================================================================
# §18 #89 O6: the tie uses the hash logged at link time, never the file now
# =============================================================================================
def test_r7_forged_hash_without_a_written_map_ties_nothing(tmp_path: Path) -> None:
    exe = tmp_path / "app"
    exe.write_bytes(b"unchecked")
    import hashlib

    sha = hashlib.sha256(b"unchecked").hexdigest()
    log = tmp_path / "args.log"
    empty_map = tmp_path / "args.log.map.X"
    empty_map.write_bytes(b"")
    log.write_text(
        f"{tmp_path}\t'cc' 'x.o' '-o' 'app'\tquoting=sh\tmap={empty_map}\tstatus=0\t"
        f"out_sha256={sha}\n"
    )
    assert linkcheck.linked_outputs(log, linker="ld64") == {}


# =============================================================================================
# §18 #54 O5: $ORIGIN audit modules
# =============================================================================================
def _audit(
    tmp: Path,
    module: str,
    files: dict[str, bytes] | None = None,
    needed: tuple[str, ...] = ("libc.so.6",),
) -> list[str]:
    tree = {
        "bin/app": elf(needed=needed, extra=((binscan.DT_AUDIT, module),), interp=LD),
        "lib/libaud.so": elf(soname="libaud.so"),
    }
    tree.update(files or {})
    return _problems(tmp, tree, LINUX)


@pytest.mark.parametrize(
    ("module", "needle"),
    [
        ("$ORIGIN/../../x/libaud.so", "escapes the payload"),
        ("$ORIGIN/a/../../../lib/libaud.so", "escapes the payload"),
        ("$ORIGIN//lib/libaud.so", "escapes the payload"),
        ("${ORIGIN}/../../libaud.so", "escapes the payload"),
        ("$ORIGIN/$LIB/libaud.so", "does not resolve"),
        ("$ORIGIN/../lib/missing.so:$ORIGIN/../lib/libaud.so", "does not resolve"),
        ("$ORIGIN/../lib/libaud.so:/opt/evil.so", "by path"),
        ("$PLATFORM/libaud.so", "by path"),
        ("$LIB/libaud.so", "by path"),
        ("${ORIGIN/../lib/libaud.so", "by path"),
        ("$ORIGIN", "neither glibc nor bundled"),
        ("$ORIGIN/.", "does not resolve"),
    ],
)
def test_r7_origin_audit_lists_that_leave_or_miss_the_payload_are_refused(
    tmp_path: Path, module: str, needle: str
) -> None:
    probs = _audit(tmp_path, module)
    assert any(needle in p for p in probs), probs


@pytest.mark.parametrize(
    "module",
    [
        "$ORIGIN/../lib/libaud.so",
        "${ORIGIN}/../lib/libaud.so",
        "$ORIGIN/../lib/./libaud.so",
        ":$ORIGIN/../lib/libaud.so::",
    ],
)
def test_r7_bundled_origin_audit_lists_pass(tmp_path: Path, module: str) -> None:
    assert _audit(tmp_path, module) == []


def test_r7_a_symlink_inside_the_payload_cannot_be_shipped(tmp_path: Path) -> None:
    """binscan judges ``$ORIGIN`` lexically and counts symlinks as present, so an in-payload
    symlink to a file outside would pass binscan; the artifact writer refuses any symlink."""
    from aeroforge.components.errors import UnsafeArchiveError
    from aeroforge.components.publish import make_tar_xz

    tree = tmp_path / "t"
    (tree / "bin").mkdir(parents=True)
    (tree / "bin" / "app").write_bytes(
        elf(extra=((binscan.DT_AUDIT, "$ORIGIN/../lib/libaud.so"),), interp=LD)
    )
    (tree / "lib").mkdir()
    (tree / "lib" / "libaud.so").symlink_to("/usr/lib/libSystem.B.dylib")
    assert binscan.scan(tree, LINUX).problems == []  # lexical: the symlink counts as present
    with pytest.raises(UnsafeArchiveError, match="symlink"):
        make_tar_xz(tree, tmp_path / "out.tar.xz")


def test_r7_a_needed_entry_equal_to_an_audit_module_is_judged_as_one(tmp_path: Path) -> None:
    """Info, not a hole: the DT_NEEDED copy of an audit string is judged by the audit rule (it
    stays inside the payload). glibc expands $ORIGIN in DT_NEEDED too."""
    probs = _audit(
        tmp_path, "$ORIGIN/../lib/libaud.so", needed=("libc.so.6", "$ORIGIN/../lib/libaud.so")
    )
    assert probs == []


# =============================================================================================
# §18 #54 O2: what was already updated, when an update stops part-way
# =============================================================================================
@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory):
    from components_helpers import ThrowawayCA

    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _two_updates(tmp_path: Path, ca, monkeypatch, exc: BaseException) -> tuple[BaseException, str]:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components import manager as mgr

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
        real, calls = mgr.extract_tar, []

        def extract(*a, **k):  # the second update's payload hits a full disk
            calls.append(1)
            if len(calls) == 2:
                raise exc
            return real(*a, **k)

        monkeypatch.setattr(mgr, "extract_tar", extract)
        with pytest.raises(type(exc)) as ei:
            m.update(refresh=False)
        first = next(r["id"] for r in m.installed() if r["version"] in ("1.3.0", "1.1.0"))
    return ei.value, first


def test_r7_o2_a_typed_error_after_a_partial_update_names_what_was_updated(
    tmp_path: Path, ca, monkeypatch
) -> None:
    from aeroforge.components.errors import UnsafeArchiveError

    e, first = _two_updates(tmp_path, ca, monkeypatch, UnsafeArchiveError("bad member"))
    assert f"already updated by this call: {first}" in str(e)
    assert [x["id"] for x in e.completed] == [first]  # type: ignore[attr-defined]


@pytest.mark.xfail(
    strict=True,
    reason="C-R7-1: O2's 'already updated by this call' note and "
    "`completed` are added only to ComponentError; an OSError such as ENOSPC while "
    "the second component is extracted propagates without them (and the service "
    "answers 500, not 409)",
)
def test_r7_o2_a_full_disk_after_a_partial_update_names_what_was_updated(
    tmp_path: Path, ca, monkeypatch
) -> None:
    e, first = _two_updates(
        tmp_path, ca, monkeypatch, OSError(errno.ENOSPC, "No space left on device")
    )
    assert f"already updated by this call: {first}" in str(e)
    assert [x["id"] for x in e.completed] == [first]  # type: ignore[attr-defined]


# =============================================================================================
# Security core on main: signatures, hashes, threshold, archive extraction, verify
# =============================================================================================
def test_r7_tampered_artifact_is_refused_even_if_re_signed(tmp_path: Path, ca) -> None:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components.errors import VerificationError
    from aeroforge.components.publish import sign_detached

    pub = Publisher(tmp_path)
    m0 = pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    art = pub.out / m0["artifacts"][0]["name"]
    data = bytearray(art.read_bytes())
    data[len(data) // 2] ^= 0x01
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        art.write_bytes(bytes(data))  # signature now invalid
        with pytest.raises(VerificationError):
            m.install("fakesolver")
        assert m.installed() == []
        # re-signed by the release key: the signature verifies, the signed index hash does not
        Path(f"{art}.minisig").write_bytes(sign_detached(bytes(data), pub.signing_keys))
        with pytest.raises(VerificationError):
            m.install("fakesolver")
        assert m.installed() == []
        assert not any((tmp_path / "s").glob("objects/*/*")), "no object left behind"


def test_r7_tampered_index_is_refused_and_the_stored_one_kept(tmp_path: Path, ca) -> None:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components.errors import SignatureError

    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        before = [(mf.id, str(mf.version)) for _, mf in m.available()]
        idx = pub.out / "index.json"
        idx.write_bytes(idx.read_bytes().replace(b"1.2.0", b"1.2.1", 1))
        with pytest.raises(SignatureError):
            m.refresh()
        assert [(mf.id, str(mf.version)) for _, mf in m.available()] == before


def test_r7_threshold_two_with_one_signature_is_refused(tmp_path: Path, ca) -> None:
    from components_helpers import HttpsServer, Publisher

    from aeroforge.components.errors import SignatureError

    pub = Publisher(tmp_path, n_keys=2, threshold=2)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1, keys=pub.keys[:1])
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(SignatureError):
            m.refresh()
        # the same key twice is still one signer
        pub.publish(1, keys=[pub.keys[0], pub.keys[0]])
        with pytest.raises(SignatureError):
            m.refresh()
        pub.publish(1, keys=pub.keys)  # control
        m.refresh()


def _tar(path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]) -> Path:
    with tarfile.open(path, "w") as tf:
        for ti, data in members:
            tf.addfile(ti, io.BytesIO(data) if data is not None else None)
    return path


def _reg(name: str, data: bytes = b"x") -> tuple[tarfile.TarInfo, bytes]:
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    return ti, data


def _link(name: str, target: str, kind: bytes) -> tuple[tarfile.TarInfo, None]:
    ti = tarfile.TarInfo(name)
    ti.type, ti.linkname = kind, target
    return ti, None


@pytest.mark.parametrize(
    "members",
    [
        [_reg("../escape")],
        [_reg("a/../../escape")],
        [_reg("/abs/escape")],
        [_reg("C:/escape")],
        [_reg("a\\..\\escape")],
        [_link("lnk", "/etc", tarfile.SYMTYPE), _reg("lnk/passwd")],
        [_link("lnk", "../..", tarfile.SYMTYPE)],
        [_reg("ok"), _link("hard", "../../escape", tarfile.LNKTYPE)],
        [_reg("ok"), _link("hard", "ok", tarfile.LNKTYPE)],
        [_reg("Bin/x"), _reg("bin/x")],
        [_reg("x"), _reg("x/y")],
    ],
    ids=[
        "dotdot",
        "inner-dotdot",
        "absolute",
        "drive",
        "backslash",
        "symlink-then-file",
        "symlink-up",
        "hardlink-out",
        "hardlink-in",
        "case-collision",
        "below-a-file",
    ],
)
def test_r7_unsafe_tar_members_are_refused(tmp_path: Path, members) -> None:
    from aeroforge.components.archive import extract_tar
    from aeroforge.components.errors import UnsafeArchiveError

    arc = _tar(tmp_path / "a.tar", members)
    dest = tmp_path / "work" / "dest"
    dest.mkdir(parents=True)
    with pytest.raises(UnsafeArchiveError):
        extract_tar(arc, dest, max_bytes=1 << 20)
    assert not (tmp_path / "work" / "escape").exists() and not (tmp_path / "escape").exists()
    assert not any(p.is_symlink() for p in dest.rglob("*"))


def test_r7_verify_reports_a_modified_and_a_missing_installed_file(tmp_path: Path, ca) -> None:
    from components_helpers import HttpsServer, Publisher

    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        assert [r.status for r in m.verify(smoke=False)] == ["ok"]
        rec = m.installed("fakesolver")[0]
        tree = m.store.object_dir(rec["object"].split("/")[-1])
        lic = next(tree.rglob("LICENSE"))
        lic.chmod(0o644)
        lic.write_text("MIT test licencf\n")  # same size, one byte changed
        assert [r.status for r in m.verify(smoke=False)] == ["modified"]
        lic.unlink()
        assert [r.status for r in m.verify(smoke=False)] in (["modified"], ["missing"])


# =============================================================================================
# §17 F4 / §18 #89: declared patterns are anchored; the definitions pin full commits
# =============================================================================================
def test_r7_every_declared_archive_pattern_is_anchored_and_definitions_pin_commits() -> None:
    for p in sorted((ROOT / "packaging" / "components").glob("*.json")):
        d = json.loads(p.read_text())
        b = d.get("build") or {}
        for s in b.get("static_libraries", []):
            if "archive" in s:
                assert s["archive"].startswith("(^|/)"), (p.name, s["archive"])
        for key in ("recipe_ref", "source_ref"):
            if key in b:
                assert re.fullmatch(r"[0-9a-f]{40}", b[key]), (p.name, key, b[key])
                assert (
                    subprocess.run(
                        ["git", "-C", str(ROOT), "merge-base", "--is-ancestor", b[key], "HEAD"],
                        check=False,
                    ).returncode
                    == 0
                ), (p.name, b[key])
