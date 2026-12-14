"""Implementer regression tests for the round-4 re-check's RW9-RW11 and O4-O7
(``validation/reports/web-verification.md`` §10 and §11).

The verifier's tests for these items are in ``tests/verify_web_r4_*.py``. The tests here pin the
fixes beyond them:

* RW9: ACL write grants (macOS extended ACLs through the libc API; Linux POSIX access ACLs)
  make an entry unsafe exactly like mode bits, on the tree and on ancestors, at start-up and
  per request; an ACL that cannot be read fails closed;
* O5-O7: ``dry_run_ui_dir`` resolves ``code_dir`` and the existing prefix, and walks an
  existing tree reporting every problem;
* RW10: a stale ``log.head`` after a crash between the append and the head update is
  recovered on open; a torn trailing record is quarantined; anything else stays an integrity
  failure that the service reports;
* RW11: SECURITY.md says that in-flight jobs die with the process;
* O4: a report killed mid-write is listed as incomplete.

No test binds a port. No test prints a token.
"""

from __future__ import annotations

import errno
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from _live_server import start_server
from _worker_ports import worker_ports
from fastapi.testclient import TestClient

from aeroforge.server import uitree
from aeroforge.server.app import create_app
from aeroforge.server.uitree import (
    EVERYONE,
    UnsafeUiDirError,
    code_writers,
    dry_run_ui_dir,
    linux_acl_writers,
    pin_ui_dir,
)
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
MACOS = sys.platform == "darwin"
posix_only = pytest.mark.skipif(not POSIX, reason=(
    "POSIX-only: permission bits, owners and symlinks (the UI-directory checks run on POSIX "
    "only) or SIGTERM"))
macos_only = pytest.mark.skipif(not MACOS, reason="macOS extended ACLs (chmod +a)")
PORT = 47742  # names nothing; no test binds it


def _tree(base: Path, name: str = "web") -> Path:
    d = base / name
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<p>UI</p>")
    (d / "assets" / "app.js").write_text("/* ui */")
    for p, m in ((d, 0o755), (d / "assets", 0o755), (d / "index.html", 0o644),
                 (d / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return d


def _code(base: Path) -> Path:
    c = base / "runtime" / "aeroforge"
    c.mkdir(parents=True)
    (c / "__init__.py").write_text("")
    os.chmod(c, 0o755)
    os.chmod(c.parent, 0o755)
    return c


def _client(tmp: Path, pinned) -> TestClient:
    app = create_app(AeroForgeService(tmp / "home"), token="c" * 43, port=PORT, ui_dir=pinned,
                     ui_origins=[])
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


def _acl(path: Path, ace: str) -> None:
    r = subprocess.run(["chmod", "+a", ace, str(path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.fixture(autouse=True)
def _strip_acls(tmp_path):
    """ACLs (a deny-delete entry in particular) would keep pytest from removing tmp_path."""
    yield
    if MACOS:
        subprocess.run(["chmod", "-R", "-N", str(tmp_path)], capture_output=True)


def _me_name() -> str:
    import pwd

    return pwd.getpwuid(os.getuid()).pw_name


# =========================================================================================
# RW9 — macOS extended ACLs
# =========================================================================================
DARWIN_WRITE_RIGHTS = ["write", "append", "delete", "add_file", "add_subdirectory",
                       "delete_child", "writeattr", "writeextattr", "writesecurity", "chown"]


@macos_only
@pytest.mark.parametrize("right", DARWIN_WRITE_RIGHTS)
def test_rw9_every_modifying_right_for_everyone_is_refused(tmp_path, right):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    _acl(ui, f"everyone allow {right}")
    with pytest.raises(UnsafeUiDirError, match=r"access control list.*everyone"):
        pin_ui_dir(ui, code_dir=code)


@macos_only
@pytest.mark.parametrize("right", ["read", "readattr", "readextattr", "readsecurity",
                                   "list", "search", "execute"])
def test_rw9_read_only_rights_are_accepted(tmp_path, right):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    _acl(ui, f"everyone allow {right}")
    pin_ui_dir(ui, code_dir=code, full_tree=True)


@macos_only
def test_rw9_deny_entries_are_ignored(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    _acl(ui / "index.html", "everyone deny write,append,delete")
    pin_ui_dir(ui, code_dir=code, full_tree=True)


@macos_only
def test_rw9_a_named_user_or_group_is_judged_by_identity(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    js = ui / "assets" / "app.js"
    _acl(js, f"user:{_me_name()} allow write")  # me: allowed
    pin_ui_dir(ui, code_dir=code, full_tree=True)
    _acl(js, "user:nobody allow write")
    with pytest.raises(UnsafeUiDirError, match=r"app\.js has an access control list"):
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    subprocess.run(["chmod", "-N", str(js)], check=True)
    _acl(js, "group:staff allow append")  # a group that is not a code writer here
    with pytest.raises(UnsafeUiDirError, match=r"access control list that lets gid \d+ write"):
        pin_ui_dir(ui, code_dir=code, full_tree=True)


@macos_only
def test_rw9_an_ancestor_acl_is_refused_without_the_sticky_exemption(tmp_path):
    code = _code(tmp_path / "code")
    anc = tmp_path / "anc"
    anc.mkdir()
    ui = _tree(anc)
    os.chmod(anc, 0o1755)  # sticky: exempts mode-bit writers only
    _acl(anc, "everyone allow add_subdirectory,delete_child")
    with pytest.raises(UnsafeUiDirError, match=rf"{anc.name} has an access control list"):
        pin_ui_dir(ui, code_dir=code)


@macos_only
def test_rw9_an_ancestor_acl_added_after_start_up_gets_403_then_recovers(tmp_path):
    code = _code(tmp_path / "code")
    anc = tmp_path / "anc"
    anc.mkdir()
    ui = _tree(anc)
    c = _client(tmp_path, pin_ui_dir(ui, code_dir=code))
    assert c.get("/assets/app.js").status_code == 200
    _acl(anc, "everyone allow add_file")
    assert c.get("/assets/app.js").status_code == 403
    subprocess.run(["chmod", "-N", str(anc)], check=True)
    assert c.get("/assets/app.js").status_code == 200


@macos_only
def test_rw9_the_real_acl_api_sees_the_entry(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    assert uitree._acl_writers(f) == frozenset()
    _acl(f, "everyone allow writeattr")
    assert uitree._acl_writers(f) == {EVERYONE}
    _acl(f, f"user:{_me_name()} allow write")
    assert uitree._acl_writers(f) == {EVERYONE, ("uid", os.getuid())}


@posix_only
def test_rw9_an_acl_that_cannot_be_read_fails_closed(tmp_path, monkeypatch):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    pinned = pin_ui_dir(ui, code_dir=code)
    c = _client(tmp_path, pinned)
    assert c.get("/").status_code == 200

    def broken(path, *, follow=False):
        raise OSError(errno.EIO, "cannot read the ACL", str(path))

    monkeypatch.setattr(uitree, "_acl_writers", broken)
    with pytest.raises(UnsafeUiDirError, match="cannot be checked"):
        pin_ui_dir(ui, code_dir=code)
    assert c.get("/").status_code == 503  # not served


# =========================================================================================
# RW9 — Linux POSIX access ACLs (system.posix_acl_access)
# =========================================================================================
def _posix_acl(*entries: tuple[int, int, int]) -> bytes:
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


USER_OBJ, USER, GROUP_OBJ, GROUP, MASK, OTHER = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
UNDEF = 0xFFFFFFFF


def test_rw9_linux_parser_named_entries_after_the_mask():
    base = [(USER_OBJ, 0o6, UNDEF), (GROUP_OBJ, 0o4, UNDEF), (OTHER, 0o4, UNDEF)]
    rwx = (MASK, 0o7, UNDEF)
    assert linux_acl_writers(_posix_acl(*base)) == frozenset()
    assert linux_acl_writers(_posix_acl(*base, (USER, 0o6, 1234), rwx)) == {("uid", 1234)}
    assert linux_acl_writers(_posix_acl(*base, (GROUP, 0o2, 77), rwx)) == {("gid", 77)}
    assert linux_acl_writers(_posix_acl(*base, (USER, 0o4, 1234), rwx)) == frozenset()
    # the mask bounds named entries: r-- hides the write
    assert linux_acl_writers(_posix_acl(*base, (USER, 0o6, 1234), (MASK, 0o4, UNDEF))) == \
        frozenset()
    # owner/owning group/other are in the mode bits and are not reported here
    assert linux_acl_writers(_posix_acl((USER_OBJ, 0o7, UNDEF), (OTHER, 0o7, UNDEF))) == \
        frozenset()


@pytest.mark.parametrize("blob", [b"", b"\x02\x00\x00", struct.pack("<I", 1),
                                  _posix_acl((USER, 0o6, 1))[:-1]])
def test_rw9_linux_parser_refuses_malformed_blobs(blob):
    with pytest.raises(ValueError):
        linux_acl_writers(blob)


@posix_only
def test_rw9_linux_path_reads_the_xattr_and_fails_closed(tmp_path, monkeypatch):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    target = ui / "assets" / "app.js"
    state = {"blob": None}

    def getxattr(path, name, *, follow_symlinks=True):
        assert name in ("system.posix_acl_access", "system.posix_acl_default")
        if name == "system.posix_acl_access" and Path(path) == target \
                and state["blob"] is not None:
            return state["blob"]
        raise OSError(61, "No data available", str(path))  # ENODATA: no ACL

    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", getxattr, raising=False)
    pin_ui_dir(ui, code_dir=code, full_tree=True)
    state["blob"] = _posix_acl((USER_OBJ, 0o6, UNDEF), (USER, 0o6, 4242), (GROUP_OBJ, 0o4, UNDEF),
                               (MASK, 0o6, UNDEF), (OTHER, 0o4, UNDEF))
    with pytest.raises(UnsafeUiDirError, match=r"app\.js has an access control list.*4242"):
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    state["blob"] = b"garbage!"
    with pytest.raises(UnsafeUiDirError, match=r"app\.js cannot be checked"):
        pin_ui_dir(ui, code_dir=code, full_tree=True)


# =========================================================================================
# O5-O7 — dry_run_ui_dir
# =========================================================================================
@posix_only
def test_o5_code_writers_resolve_a_symlinked_code_dir(tmp_path):
    real = _code(tmp_path / "real")
    link = tmp_path / "codelink"
    link.symlink_to(real)
    assert code_writers(link) == code_writers(real)


@posix_only
def test_o6_a_missing_path_is_judged_by_the_resolved_target(tmp_path):
    code = _code(tmp_path / "code")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    assert dry_run_ui_dir(link / "not-yet" / "web", code_dir=code) == []
    os.chmod(real, 0o777)  # the target is world-writable (and not sticky): reported by name
    probs = dry_run_ui_dir(link / "not-yet" / "web", code_dir=code)
    assert len(probs) == 1 and str(real.resolve()) in probs[0], probs
    os.chmod(real, 0o755)


@posix_only
def test_o7_every_problem_in_an_existing_tree_is_reported(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    os.chmod(ui / "index.html", 0o666)
    os.chmod(ui / "assets", 0o777)
    (ui / "assets" / "link.js").symlink_to(ui / "index.html")
    probs = dry_run_ui_dir(ui, code_dir=code)
    assert len(probs) == 3, probs
    assert any("index.html" in p and "writable" in p for p in probs)
    assert any(p.startswith(str((ui / "assets").resolve())) and "writable" in p for p in probs)
    assert any("link.js is a symlink" in p for p in probs)
    os.chmod(ui / "assets", 0o755)


@posix_only
def test_o7_dry_run_agrees_with_a_full_tree_pin(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    assert dry_run_ui_dir(ui, code_dir=code) == []
    pin_ui_dir(ui, code_dir=code, full_tree=True)
    os.chmod(ui / "assets" / "app.js", 0o664)
    probs = dry_run_ui_dir(ui, code_dir=code)
    with pytest.raises(UnsafeUiDirError) as e:
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    assert probs == [str(e.value)]


@posix_only
def test_o7_a_file_path_is_not_a_directory(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    assert dry_run_ui_dir(f, code_dir=_code(tmp_path / "code")) == [f"{f} is not a directory"]


# =========================================================================================
# RW10 — the event log survives a stop between append and head update
# =========================================================================================
import json as _json  # noqa: E402
import threading  # noqa: E402

from aeroforge.model.canonical import canonical_json  # noqa: E402
from aeroforge.project import Project  # noqa: E402
from aeroforge.project import store as _store  # noqa: E402
from aeroforge.project.store import RECOVERY_HINT, LogIntegrityError, _sha  # noqa: E402


def _project(tmp: Path) -> Project:
    p = Project.create(tmp / "proj", "Demo")
    p.log_event("first", actor="alice")
    p.log_event("second", actor="alice")
    return p


def _events(p: Project) -> list[str]:
    return [e["event"] for e in p.events()]


def _tip(p: Project) -> str:
    # Main merge (#18 semantics): web's Project._log_head() is gone; the tip is the first
    # token of log.head.
    return (p.root / "log.head").read_text().split()[0]


def _append_without_head(p: Project, event: str = "report_generated") -> str:
    """What a process that stopped between append_line and the head update leaves."""
    # Main merge (#18 semantics): the store announces a line in log.head ("<tip> <sha>")
    # before appending it, and every line carries the project id; a stop between the append
    # and the head move leaves exactly this (was: an unannounced line without "project").
    tip = _tip(p)
    line = p._event_line(event, {}, prev=tip, pid=p.project_id)
    _store.atomic_write(p.root / "log.head", f"{tip} {_sha(line)}\n".encode())
    _store.append_line(p.root / "log.jsonl", line)
    return line


def test_rw10_a_head_one_record_behind_is_advanced_on_open(tmp_path, caplog):
    p = _project(tmp_path)
    line = _append_without_head(p)
    # Main merge (#18 semantics): verify_log() itself recovers first (it no longer raises
    # "log.head does not match" here), and the repair is recorded in the log as a
    # log_recovered event (no "advanced log.head" warning, no "record" field): the head is
    # still the announcement before open, the rolled-forward line is the one before the record.
    assert (p.root / "log.head").read_text().split()[1:] == [_sha(line)]
    with caplog.at_level("WARNING", logger="aeroforge.project"):
        q = Project.open(p.root)
    assert _events(q)[-2:] == ["report_generated", "log_recovered"]
    rec = next(e for e in q.events() if e["event"] == "log_recovered")
    assert rec["actions"] == ["roll_head_forward"]
    assert (p.root / "log.jsonl").read_text().splitlines()[-2] == line
    q.log_event("after", actor="alice")
    assert q.verify_log() == 6


def test_rw10_a_missing_head_after_the_first_record_is_recovered(tmp_path):
    p = Project.create(tmp_path / "proj", "Demo")
    (p.root / "log.head").unlink()
    # Main merge (#18 semantics): the store never leaves a log without log.head (a creation
    # interrupted early is staged in log.creating), so a missing log.head is damage, reported
    # and never repaired (main's verify_model_r4_recovery::test_missing_log_head_is_damage).
    before = (p.root / "log.jsonl").read_bytes()
    q = Project.open(p.root)
    assert q.log_integrity() == (
        "log.head does not match the log (the log was truncated, extended or replaced). "
        f"{RECOVERY_HINT}")
    assert (p.root / "log.jsonl").read_bytes() == before
    assert not (p.root / "log.head").exists()


def test_rw10_the_next_append_also_recovers(tmp_path):
    p = _project(tmp_path)
    _append_without_head(p)
    p.log_event("later", actor="alice")  # same Project object: no open in between
    # Main merge (#18 semantics): the recovery event is log_recovered
    assert _events(p)[-3:] == ["report_generated", "log_recovered", "later"]


@pytest.mark.parametrize("damage", ["two_behind", "wrong_prev", "not_canonical", "not_json",
                                    "edited_middle", "head_garbage", "fork"])
def test_rw10_anything_else_is_reported_never_repaired(tmp_path, damage):
    p = _project(tmp_path)
    log = p.root / "log.jsonl"
    if damage == "two_behind":
        _append_without_head(p, "a")
        # Main merge (#18 semantics): records carry the project id; "b" is not announced
        line = canonical_json({"ts": "t", "event": "b", "project": p.project_id,
                               "prev": _sha(log.read_text().splitlines()[-1])})
        _store.append_line(log, line)
    elif damage == "wrong_prev":
        _store.append_line(log, canonical_json({"ts": "t", "event": "x", "prev": "f" * 64}))
    elif damage == "not_canonical":
        # Main merge (#18 semantics): _tip() for _log_head(); records carry the project id
        rec = {"ts": "t", "event": "x", "project": p.project_id, "prev": _tip(p)}
        _store.append_line(log, _json.dumps(rec))  # spaces: not what _append writes
    elif damage == "not_json":
        _store.append_line(log, "{not json")
    elif damage == "fork":  # a record chained onto the head, after another record
        head = _tip(p)  # Main merge (#18 semantics): _tip() for _log_head(); + project id
        _store.append_line(log, canonical_json({"ts": "t", "event": "x",
                                                "project": p.project_id, "prev": "e" * 64}))
        _store.append_line(log, canonical_json({"ts": "t", "event": "y",
                                                "project": p.project_id, "prev": head}))
    elif damage == "edited_middle":
        lines = log.read_text().splitlines()
        lines[1] = lines[1].replace("first", "FIRST")
        log.write_text("\n".join(lines) + "\n")
    else:
        (p.root / "log.head").write_text("0" * 63 + "1\n")
    before = (log.read_bytes(), (p.root / "log.head").read_bytes())
    q = Project.open(p.root)
    assert (log.read_bytes(), (p.root / "log.head").read_bytes()) == before  # untouched
    with pytest.raises(LogIntegrityError):
        q.verify_log()
    assert q.log_integrity() is not None
    assert not list(p.root.glob("log.torn-*"))


def test_rw10_a_torn_last_line_is_quarantined(tmp_path, caplog):
    p = _project(tmp_path)
    log = p.root / "log.jsonl"
    good = log.read_bytes()
    torn = b'{"event":"report_generated","prev":"ab'
    with open(log, "ab") as f:
        f.write(torn)  # a write cut short (power loss): no newline
    # Main merge (#18 semantics): no log.torn-* quarantine file and no warning. Recovery
    # (run by open, and by verify_log() itself, so it no longer raises "incomplete record")
    # cuts the torn tail and records its exact size and SHA-256 in a log_recovered event.
    with caplog.at_level("WARNING", logger="aeroforge.project"):
        q = Project.open(p.root)
    assert not list(p.root.glob("log.torn-*"))
    assert log.read_bytes().startswith(good) and torn not in log.read_bytes()
    rec = list(q.events())[-1]
    assert rec["event"] == "log_recovered" and rec["actions"] == ["truncate_torn_tail"]
    assert (rec["torn_bytes"], rec["torn_sha256"]) == (len(torn), _store.hashlib.sha256(
        torn).hexdigest())
    assert q.verify_log() == 4


def test_rw10_a_torn_line_after_a_stale_head_is_left_alone(tmp_path):
    p = _project(tmp_path)
    _append_without_head(p)
    log = p.root / "log.jsonl"
    with open(log, "ab") as f:
        f.write(b'{"torn')
    before = log.read_bytes()
    q = Project.open(p.root)
    # Main merge (#18 semantics): the stale record is announced in log.head, so recovery
    # adopts it and cuts the torn bytes after it, recording both (was: left alone, reported)
    assert not list(p.root.glob("log.torn-*"))
    assert log.read_bytes().startswith(before[:-len(b'{"torn')])
    rec = list(q.events())[-1]
    assert rec["event"] == "log_recovered"
    assert rec["actions"] == ["truncate_torn_tail", "roll_head_forward"]
    assert rec["torn_bytes"] == len(b'{"torn')
    assert q.log_integrity() is None


def test_rw10_a_live_writer_mid_append_is_not_recovered_by_a_reader(tmp_path, monkeypatch):
    """Project.open sees the head one behind while another thread is between its append and
    its head update; it waits for the project lock and re-checks instead of advancing."""
    p = _project(tmp_path)
    reached, release = threading.Event(), threading.Event()
    real = _store.append_line

    def slow_append(path, line):
        real(path, line)
        if '"event":"slow"' in line:
            reached.set()
            release.wait(30)

    monkeypatch.setattr(_store, "append_line", slow_append)
    t = threading.Thread(target=lambda: p.log_event("slow", actor="alice"))
    t.start()
    assert reached.wait(30)
    opened: list[Project] = []
    o = threading.Thread(target=lambda: opened.append(Project.open(p.root)))
    o.start()
    o.join(0.5)
    assert o.is_alive()  # waiting for the lock, not repairing
    release.set()
    t.join(30)
    o.join(30)
    assert _events(opened[0])[-1] == "slow"  # no log_head_recovered event


def test_rw10_long_logs_are_checked_from_the_end(tmp_path):
    p = _project(tmp_path)
    for i in range(300):
        p.log_event("bulk", actor="alice", blob="x" * 400, i=i)  # > 64 KiB of log
    _append_without_head(p)
    q = Project.open(p.root)
    assert _events(q)[-1] == "log_recovered"  # Main merge (#18 semantics): event name


def test_rw10_the_service_reports_log_integrity(tmp_path, monkeypatch):
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    (s,) = svc.list_projects()
    assert s["log_integrity"] == "ok" and s["log_problem"] is None
    assert svc.log_problems() == []
    calls = []
    real = Project.log_integrity
    monkeypatch.setattr(Project, "log_integrity", lambda self: calls.append(1) or real(self))
    svc.list_projects()
    svc.open_project("demo")
    assert calls == []  # cached until the log changes
    log = svc._open("demo").root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[0] = lines[0].replace("Demo", "Evil")
    log.write_text("\n".join(lines) + "\n")
    (s,) = svc.list_projects()
    assert calls == [1]
    assert s["log_integrity"] == "broken" and "line 2: broken hash chain" in s["log_problem"]
    assert svc.open_project("demo")["log_integrity"] == "broken"
    assert svc.log_problems() == [("demo", s["log_problem"])]
    app = create_app(svc, token="c" * 43, port=PORT)
    c = TestClient(app, base_url=f"http://127.0.0.1:{PORT}")
    body = c.get("/api/projects", headers={"Authorization": "Bearer " + "c" * 43}).json()
    assert body[0]["log_integrity"] == "broken"


@posix_only
def test_rw10_the_server_warns_at_start_up(tmp_path):
    import signal
    import socket

    from aeroforge.testing import example_aircraft_dict

    home = tmp_path / "home"
    svc = AeroForgeService(home)
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    (svc._open("demo").root / "log.head").write_text("1" * 64 + "\n")
    port = None
    for cand in worker_ports(47743, 47760):  # this file's slice of the 47740-47759 range
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                port = cand
                break
            except OSError:
                continue
    assert port is not None
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    proc = start_server("--port", port, "--home", home, "--no-serve-ui", env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stderr.readline()
        while line and "WARNING" not in line and "Uvicorn running" not in line:
            line = proc.stderr.readline()
        assert "project 'demo': event log integrity check failed" in line, line
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(30)


# =========================================================================================
# O4 — a report cut short is listed as incomplete
# =========================================================================================
def _svc_with_report(tmp: Path):
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    r = svc.generate_report("demo", by=me)
    return svc, me, r


def test_o4_a_complete_report_is_listed_complete(tmp_path):
    svc, _me, r = _svc_with_report(tmp_path)
    (s,) = svc.list_reports("demo")
    assert s["id"] == r["id"] and s["complete"] is True and s["missing"] == []


def test_o4_a_missing_file_is_listed_and_explained(tmp_path):
    from aeroforge.service.errors import NotFoundError

    svc, _me, r = _svc_with_report(tmp_path)
    d = Path(r["path"])
    (d / "report.html").unlink()
    plots = sorted((d / "plots").glob("*.svg"))
    if plots:
        plots[0].unlink()
    (s,) = svc.list_reports("demo")
    assert s["complete"] is False
    assert s["missing"] == ["report.html", *([f"plots/{plots[0].name}"] if plots else [])]
    with pytest.raises(NotFoundError, match="incomplete"):
        svc.report_file("demo", r["id"], "report.html")
    assert svc.report_file("demo", r["id"], "report.md")[0]


def test_o4_a_regeneration_cut_short_keeps_the_previous_report(tmp_path, monkeypatch):
    """Since round 6 (O13) a report is built aside and swapped in whole: a regeneration
    stopped part-way leaves the previous complete report, and no hidden build directory."""
    from aeroforge.service import report as report_mod

    svc, me, r = _svc_with_report(tmp_path)
    d = Path(r["path"])
    before = {f.name: f.read_bytes() for f in d.iterdir() if f.is_file()}
    real = report_mod.atomic_write

    def fail_at_md(path, data):
        if path.name == "report.md":
            raise KeyboardInterrupt  # stands in for the process stopping here
        return real(path, data)

    monkeypatch.setattr(report_mod, "atomic_write", fail_at_md)
    with pytest.raises(KeyboardInterrupt):
        svc.generate_report("demo", by=me)
    (s,) = svc.list_reports("demo")
    assert s["complete"] is True and s["missing"] == []
    assert {f.name: f.read_bytes() for f in d.iterdir() if f.is_file()} == before
    assert not [x for x in d.parent.iterdir() if x.name.startswith(".")]
