"""Implementer regression tests for the round-5 re-check's RW12-RW16 and the §12.4 observations
(``validation/reports/web-verification.md`` §12 and §13).

The verifier's tests are in ``tests/verify_web_r5_*.py``. The tests here pin the fixes beyond
them: the event-log repair's input handling (RW12, RW13), files it may touch (RW14), the
cross-process lock it needs (RW15), escaped project text (O15), whole-report swaps (O13), Linux
default ACLs (O9) and ``getxattr`` errors (O18).

Live servers bind a free port in 47760-47779 (checked by binding first; no other suite uses that
range) and are stopped in a ``finally``. No test prints a token.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from _live_server import start_server
from _worker_ports import describe, worker_ports

import aeroforge.project.fsutil as fsutil
import aeroforge.project.store as store
from aeroforge.project.fsutil import ProjectWriteError
from aeroforge.project.store import RECOVERY_HINT, LogIntegrityError, Project, _sha
from aeroforge.server import uitree
from aeroforge.server.uitree import UnsafeUiDirError, linux_default_acl_writers
from aeroforge.service import AeroForgeService
from aeroforge.textsafe import printable

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX symlinks, FIFOs and flock")
ZERO = "0" * 64


def _project(tmp: Path, n: int = 2) -> Project:
    p = Project.create(tmp / "proj", "Demo")
    for i in range(n):
        p.log_event("e", actor="alice", i=i)
    return p


def _state(p: Project) -> tuple[bytes, bytes | None, list[str]]:
    head = p.root / "log.head"
    return ((p.root / "log.jsonl").read_bytes(),
            head.read_bytes() if head.exists() and not head.is_symlink() else None,
            sorted(q.name for q in p.root.glob("log.torn-*")))


def _tip(p: Project) -> str:
    # Main merge (#18 semantics): web's Project._log_head() is gone; the tip is the first
    # token of log.head.
    return (p.root / "log.head").read_text().split()[0]


def _stale(p: Project, event: str = "report_generated", *, announce: bool = True) -> None:
    """Append the next record without updating the head (a stop between the two)."""
    # Main merge (#18 semantics): the store announces the line in log.head before appending
    # it and every line carries the project id, so a stop between the append and the head
    # move leaves an announced line (was: an unannounced line without "project").
    tip = _tip(p)
    line = p._event_line(event, {}, prev=tip, pid=p.project_id)
    if announce:
        store.atomic_write(p.root / "log.head", f"{tip} {_sha(line)}\n".encode())
    store.append_line(p.root / "log.jsonl", line)


def _events(p: Project) -> list[str]:
    return [e["event"] for e in p.events()]


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}


# =========================================================================================
# RW12 — a last line that is not a record never makes open fail
# =========================================================================================
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "[" * 50_000 + "]" * 50_000,
                                   "1e400", '"\\ud800"'])
def test_rw12_odd_values_in_a_chained_last_line_are_reported(tmp_path, value):
    p = _project(tmp_path)
    # Main merge (#18 semantics): _tip() for _log_head(); the record carries the project id
    line = '{"event":"x","prev":"%s","project":"%s","ts":"t","v":%s}' % (  # noqa: UP031
        _tip(p), p.project_id, value)
    with open(p.root / "log.jsonl", "a") as f:
        f.write(line + "\n")
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before
    assert q.log_integrity() is not None


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_rw12_verify_log_rejects_non_json_constants_anywhere(tmp_path, value):
    p = _project(tmp_path)
    log = p.root / "log.jsonl"
    lines = log.read_bytes().split(b"\n")
    lines[1] = lines[1][:-1] + b',"v":' + value.encode() + b"}"
    log.write_bytes(b"\n".join(lines))
    # Main merge (#18 semantics): main's wording ("not valid JSON") plus RECOVERY_HINT
    with pytest.raises(LogIntegrityError,
                       match=re.escape(f"line 2: not valid JSON. {RECOVERY_HINT}")):
        p.verify_log()


def test_rw12_the_service_reports_it_and_keeps_serving(tmp_path):
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    log = svc._open("demo").root / "log.jsonl"
    with open(log, "a") as f:
        f.write('{"event":"x","prev":"%s","ts":"t","v":%s}\n'  # noqa: UP031
                % ((log.parent / "log.head").read_text().strip(), "[" * 100_000 + "]" * 100_000))
    (s,) = svc.list_projects()
    assert s["log_integrity"] == "broken" and "error" not in s
    assert svc.open_project("demo")["log_integrity"] == "broken"
    assert svc.list_reports("demo") == []


# =========================================================================================
# RW13 — repair only when provably exactly one record behind
# =========================================================================================
def test_rw13_a_blank_line_before_the_stale_record_blocks_the_repair(tmp_path):
    p = _project(tmp_path)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b"\n")
    # Main merge (#18 semantics): only the announcement in log.head proves a record is the
    # store's crash leftover (blank lines are skipped, not evidence). An unannounced record
    # after the blank line is never repaired; an announced one is rolled forward.
    _stale(p, announce=False)
    before = _state(p)
    assert _state(Project.open(p.root)) == before
    q = _project(tmp_path / "announced")
    with open(q.root / "log.jsonl", "ab") as f:
        f.write(b"\n")
    _stale(q)
    assert _events(Project.open(q.root))[-1] == "log_recovered"


def test_rw13_a_missing_head_needs_a_single_line_log(tmp_path):
    p = Project.create(tmp_path / "proj", "Demo")
    (p.root / "log.head").unlink()
    with open(p.root / "log.jsonl", "rb+") as f:  # a blank line before the only record
        data = f.read()
        f.seek(0)
        f.write(b"\n" + data)
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before and q.log_integrity() is not None


def test_rw13_a_trailing_blank_line_is_not_a_record(tmp_path):
    p = _project(tmp_path)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b"\n")
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b'{"torn')
    before = _state(p)
    # Main merge (#18 semantics): an unparsable unterminated tail is a torn append wherever
    # it starts; recovery cuts it (the blank line stays) and records its size and SHA-256
    q = Project.open(p.root)
    assert (p.root / "log.jsonl").read_bytes().startswith(before[0][:-len(b'{"torn')] + b"{")
    rec = list(q.events())[-1]
    assert rec["event"] == "log_recovered" and rec["actions"] == ["truncate_torn_tail"]
    assert (rec["torn_bytes"], rec["torn_sha256"]) == (6, store.hashlib.sha256(
        b'{"torn').hexdigest())
    assert q.log_integrity() is None


def test_rw13_the_genuine_states_are_still_repaired(tmp_path):
    p = _project(tmp_path)
    _stale(p)
    # Main merge (#18 semantics): the recovery event is log_recovered; a missing log.head is
    # not a state the store leaves (an interrupted creation is staged in log.creating), so
    # it is damage, reported and never repaired (main's test_missing_log_head_is_damage)
    assert _events(Project.open(p.root))[-1] == "log_recovered"
    q = Project.create(tmp_path / "one", "Demo")
    (q.root / "log.head").unlink()
    before = _state(q)
    assert Project.open(q.root).log_integrity() == (
        "log.head does not match the log (the log was truncated, extended or replaced). "
        f"{RECOVERY_HINT}")
    assert _state(q) == before


# =========================================================================================
# RW14 — never follow a symlink or wait on a FIFO; regular files only
# =========================================================================================
@posix_only
@pytest.mark.parametrize("kind", ["file", "directory", "dangling"])
def test_rw14_a_symlinked_log_is_reported_and_never_followed(tmp_path, kind):
    p = _project(tmp_path)
    log = p.root / "log.jsonl"
    content = log.read_bytes()
    target = tmp_path / "outside"
    if kind == "file":
        target.write_bytes(content + b"partial")  # what a repair would want to cut
        before = target.read_bytes()
    elif kind == "directory":
        target.mkdir()
        (target / "keep").write_text("x")
    log.unlink()
    log.symlink_to(target)
    q = Project.open(p.root)
    # Main merge (#18 semantics): the message ends with RECOVERY_HINT; a write on a damaged
    # log raises LogIntegrityError (main's type, not an OSError)
    assert q.log_integrity() == f"log.jsonl is not a regular file. {RECOVERY_HINT}"
    with pytest.raises(LogIntegrityError):
        q.log_event("later", actor="alice")
    with pytest.raises(LogIntegrityError):
        list(q.events())
    if kind == "file":
        assert target.read_bytes() == before
    elif kind == "directory":
        assert [x.name for x in target.iterdir()] == ["keep"]
    else:
        assert not target.exists()
    assert log.is_symlink()


@posix_only
def test_rw14_a_symlinked_head_is_reported_and_never_read(tmp_path):
    p = _project(tmp_path)
    outside = tmp_path / "head"
    outside.write_text(_tip(p) + "\n")  # Main merge: _tip() for _log_head()
    (p.root / "log.head").unlink()
    (p.root / "log.head").symlink_to(outside)
    q = Project.open(p.root)
    # Main merge (#18 semantics): the message ends with RECOVERY_HINT; web's _log_repair() is
    # gone, main's recovery (recover_log) refuses it with the same message
    msg = f"log.head is not a regular file. {RECOVERY_HINT}"
    assert q.log_integrity() == msg
    with pytest.raises(LogIntegrityError, match=re.escape(msg)):
        q.recover_log()


@posix_only
@pytest.mark.parametrize("which", ["log.jsonl", "log.head"])
def test_rw14_a_fifo_is_reported_not_waited_on(tmp_path, which):
    p = _project(tmp_path)
    (p.root / which).unlink()
    os.mkfifo(p.root / which)
    code = ("import sys; from aeroforge.project.store import Project; "
            "print(Project.open(sys.argv[1]).log_integrity())")
    r = subprocess.run([sys.executable, "-c", code, str(p.root)], capture_output=True,
                       text=True, timeout=60, env=_env())
    assert r.returncode == 0, r.stderr[-800:]
    assert f"{which} is not a regular file" in r.stdout


@posix_only
def test_rw14_append_line_refuses_a_symlink(tmp_path):
    target = tmp_path / "t"
    target.write_text("")
    (tmp_path / "l").symlink_to(target)
    with pytest.raises(OSError):
        fsutil.append_line(tmp_path / "l", "x")
    assert target.read_text() == ""


# =========================================================================================
# RW15 — no repair without a cross-process lock
# =========================================================================================
def test_rw15_without_a_cross_process_lock_open_and_append_never_repair(tmp_path, monkeypatch):
    p = _project(tmp_path)
    _stale(p)
    monkeypatch.setattr(fsutil, "fcntl", None)
    monkeypatch.setattr(fsutil, "msvcrt", None)
    assert not p._lock.cross_process
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before  # open wrote nothing
    # Main merge (#18 semantics): without the lock the read-only check tolerates a pending
    # crash leftover (its complete lines are valid), so the log is not reported broken and
    # the check writes nothing; a write cannot chain after the leftover without repairing
    # it, so it is refused, typed, and writes nothing. Once the cross-process lock is
    # available, the leftover is rolled forward (main recovers announced lines).
    assert q.log_integrity() is None and _state(q) == before
    with pytest.raises(ProjectWriteError):
        q.log_event("later", actor="alice")  # an append does not repair either
    assert _state(q) == before
    assert b"log_recovered" not in (p.root / "log.jsonl").read_bytes()
    monkeypatch.undo()
    r = Project.open(p.root)
    assert r.log_integrity() is None and _events(r)[-1] == "log_recovered"


_FAKE_MSVCRT = textwrap.dedent(r"""
    # A stand-in for Windows' msvcrt.locking, built on POSIX lockf, so the Windows branch of
    # ProjectLock can run here: LK_NBLCK fails at once if another process holds the byte.
    # Main merge (#18 semantics): main locks with LK_LOCK, which (like Windows) retries for a
    # while and then fails with EDEADLK; ProjectLock keeps retrying it.
    import errno, fcntl, os, sys, time, types
    m = types.ModuleType("msvcrt")
    m.LK_LOCK, m.LK_NBLCK, m.LK_UNLCK, m.calls = 1, 2, 0, []
    def locking(fd, mode, n):
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0, "locks the first byte"
        m.calls.append(mode)
        if mode == m.LK_LOCK:
            for _ in range(10):
                try:
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, n, 0, os.SEEK_SET)
                    return
                except BlockingIOError:
                    time.sleep(0.05)
            raise OSError(errno.EDEADLK, "Resource deadlock avoided")
        elif mode == m.LK_NBLCK:
            try:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, n, 0, os.SEEK_SET)
            except BlockingIOError:
                raise OSError(36, "Resource deadlock avoided")
        else:
            fcntl.lockf(fd, fcntl.LOCK_UN, n, 0, os.SEEK_SET)
    m.locking = locking
    import aeroforge.project.fsutil as fsutil
    fsutil.fcntl, fsutil.msvcrt = None, m
""")


@posix_only
def test_rw15_the_windows_lock_branch_excludes_another_process(tmp_path):
    p = _project(tmp_path)
    holder = textwrap.dedent(r"""
        import sys, time
        exec(open(sys.argv[2]).read())
        from aeroforge.project.store import Project
        with Project(sys.argv[1])._lock():
            print("HELD", flush=True)
            time.sleep(2)
        print("RELEASED", m.calls, flush=True)
    """)
    fake = tmp_path / "fake_msvcrt.py"
    fake.write_text(_FAKE_MSVCRT)
    waiter = textwrap.dedent(r"""
        import sys, time
        exec(open(sys.argv[2]).read())
        from aeroforge.project.store import Project
        p = Project(sys.argv[1])
        assert p._lock.cross_process
        t = time.monotonic()
        with p._lock():
            print("WAITED", round(time.monotonic() - t, 2), flush=True)
    """)
    h = subprocess.Popen([sys.executable, "-c", holder, str(p.root), str(fake)],
                         stdout=subprocess.PIPE, text=True, env=_env())
    try:
        assert h.stdout.readline().strip() == "HELD"
        w = subprocess.run([sys.executable, "-c", waiter, str(p.root), str(fake)],
                           capture_output=True, text=True, timeout=60, env=_env())
        assert w.returncode == 0, w.stderr[-800:]
        assert float(w.stdout.split()[1]) >= 1.0  # it waited for the holder
        assert h.wait(30) == 0
        assert "RELEASED [1, 0]" in h.stdout.read()  # Main merge: LK_LOCK then LK_UNLCK
    finally:
        h.kill()
        h.wait(10)


@posix_only
def test_rw15_with_the_windows_lock_branch_open_still_repairs(tmp_path):
    p = _project(tmp_path)
    _stale(p)
    fake = tmp_path / "fake_msvcrt.py"
    fake.write_text(_FAKE_MSVCRT)
    code = ("import sys; exec(open(sys.argv[2]).read()); "
            "from aeroforge.project.store import Project; "
            "q = Project.open(sys.argv[1]); print(q.log_integrity())")
    r = subprocess.run([sys.executable, "-c", code, str(p.root), str(fake)],
                       capture_output=True, text=True, timeout=60, env=_env())
    assert r.returncode == 0 and r.stdout.strip() == "None", (r.stdout, r.stderr[-800:])
    assert _events(Project(p.root))[-1] == "log_recovered"  # Main merge: event name


# =========================================================================================
# O10, O12 — integrity under the lock; quarantine names
# =========================================================================================
def test_o12_planted_directories_at_the_quarantine_names_are_skipped(tmp_path):
    p = _project(tmp_path)
    torn = b'{"event":"x"'
    base = f"log.torn-{store.hashlib.sha256(torn).hexdigest()[:16]}"
    (p.root / base).mkdir()
    (p.root / f"{base}-1").mkdir()
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    q = Project.open(p.root)
    # Main merge (#18 semantics): main writes no quarantine file (the planted directories
    # are never used or touched); the torn bytes are cut and recorded by size and SHA-256
    assert not (p.root / f"{base}-2").exists()
    assert [x.name for x in sorted(p.root.glob("log.torn-*"))] == [base, f"{base}-1"]
    assert [list((p.root / n).iterdir()) for n in (base, f"{base}-1")] == [[], []]
    rec = list(q.events())[-1]
    assert rec["actions"] == ["truncate_torn_tail"]
    assert (rec["torn_bytes"], rec["torn_sha256"]) == (len(torn), store.hashlib.sha256(
        torn).hexdigest())
    assert q.log_integrity() is None


def test_o10_a_real_break_is_still_reported_after_the_locked_recheck(tmp_path):
    p = _project(tmp_path)
    (p.root / "log.head").write_text("1" * 64 + "\n")
    assert Project(p.root).log_integrity() == (  # Main merge (#18 semantics): main's message
        "log.head does not match the log (the log was truncated, extended or replaced). "
        f"{RECOVERY_HINT}")


# =========================================================================================
# O13 — reports are swapped in whole
# =========================================================================================
def _svc_with_report(tmp: Path):
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    return svc, me, svc.generate_report("demo", by=me)


def test_o13_a_stop_between_the_two_renames_restores_the_previous_report(tmp_path,
                                                                          monkeypatch):
    """Round 10 (RW40) changed this contract: a stop between the two renames used to hide the
    report (kept aside as .old-*) until regenerated; now the previous report is put back."""
    from aeroforge.service import report as report_mod

    svc, me, r = _svc_with_report(tmp_path)
    reports = Path(r["path"]).parent
    real = os.replace
    calls = {"n": 0}

    def replace(a, b):
        calls["n"] += 1
        if Path(a).name.startswith(".build-"):
            raise KeyboardInterrupt  # stop after the old report was moved aside
        return real(a, b)

    monkeypatch.setattr(report_mod.os, "replace", replace)
    with pytest.raises(KeyboardInterrupt):
        svc.generate_report("demo", by=me)
    monkeypatch.undo()
    (prev,) = svc.list_reports("demo")  # never a partial or mixed report: the previous one
    assert prev["complete"] is True and prev["id"] == r["id"]
    assert [x.name for x in reports.iterdir()] == [r["id"]]  # no .old-* or .build-* left
    svc.generate_report("demo", by=me)
    (s,) = svc.list_reports("demo")
    assert s["complete"] is True
    assert [x.name for x in reports.iterdir()] == [r["id"]]  # the leftover is cleared


def test_o13_hidden_directories_are_never_listed_or_served(tmp_path):
    from aeroforge.service.errors import InvalidRequestError, NotFoundError

    svc, _me, r = _svc_with_report(tmp_path)
    hidden = Path(r["path"]).parent / f".build-{r['id']}-0000"
    shutil.copytree(r["path"], hidden)
    assert [s["id"] for s in svc.list_reports("demo")] == [r["id"]]
    with pytest.raises((InvalidRequestError, NotFoundError)):
        svc.report_file("demo", hidden.name, "report.md")


# =========================================================================================
# O15 — project text reaches terminals and logs escaped
# =========================================================================================
def test_o15_printable_escapes_controls_and_bidi():
    s = "a\x1b]0;pwn\x07b\x1b[2Jc\x9bd‮e\tf\ng\x7f"
    assert printable(s) == "a\\x1b]0;pwn\\x07b\\x1b[2Jc\\x9bd\\u202ee\tf\\x0ag\\x7f"
    assert printable(s, newlines=True).count("\n") == 1
    assert printable("Ünïcödé ✈") == "Ünïcödé ✈"


def test_o15_the_cli_escapes_project_names(tmp_path, capsys):
    from aeroforge.cli import main
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp_path / "home")
    svc.create_project("Evil\x1b]0;pwn\x07\x1b[2J", project_id="evil",
                       model=example_aircraft_dict(), by=svc.local_session("alice"))
    main(["--home", str(tmp_path / "home"), "list"])
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out
    assert "Evil\\x1b]0;pwn\\x07\\x1b[2J" in out


@pytest.mark.skipif(os.name == "nt", reason="POSIX-only file name: a directory name holding control "
                    "characters (ESC) cannot exist on Windows, which forbids characters 1-31")
def test_o15_store_warnings_are_escaped(tmp_path, caplog):
    root = tmp_path / "proj\x1b[2J"
    p = Project.create(root, "Demo")
    p.log_event("e", actor="alice")
    # Main merge (#18 semantics): main's recovery records its repair in the log and logs no
    # warning; the store warning on this path is the RW38 one (the final log.head move
    # failed after the event was appended), which names the project directory.
    real = store.atomic_write

    def no_head_move(path, data):
        if Path(path).name == "log.head" and b" " not in data.strip():
            raise OSError(errno.EIO, "I/O error")
        return real(path, data)

    with caplog.at_level("WARNING", logger="aeroforge.project"):
        store.atomic_write = no_head_move
        try:
            p.log_event("e2", actor="alice")
        finally:
            store.atomic_write = real
    assert "log.head not moved" in caplog.text
    assert "\x1b" not in caplog.text and "proj\\x1b[2J" in caplog.text
    assert _events(Project.open(root))[-1] == "log_recovered"


def _free_port() -> int:
    for cand in worker_ports(47760, 47780):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    raise AssertionError(f"no free port in {describe(worker_ports(47760, 47780))}")


@posix_only
def test_o15_the_server_start_up_warning_is_escaped(tmp_path):
    from aeroforge.testing import example_aircraft_dict

    home = tmp_path / "home"
    svc = AeroForgeService(home)
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    pj = svc._open("demo").root / "project.json"
    doc = json.loads(pj.read_text())
    doc["format_version"] = "\x1b]0;pwn\x07\x1b[2J"
    pj.write_text(json.dumps(doc))
    port = _free_port()
    env = _env()
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    proc = start_server("--port", port, "--home", home, "--no-serve-ui", env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stderr.readline()
        while line and "WARNING" not in line and "Uvicorn running" not in line:
            line = proc.stderr.readline()
        assert "project 'demo'" in line and "unsupported project format_version" in line, line
        assert "\x1b" not in line and "\x07" not in line and "\\x1b]0;pwn\\x07" in line
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(30)


# =========================================================================================
# O9, O18 — Linux default ACLs and getxattr errors (synthetic xattrs; real kernel ACLs were
# checked in a python:3.13-slim container, §13.4)
# =========================================================================================
USER_OBJ, USER, GROUP_OBJ, GROUP, MASK, OTHER = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
U = 0xFFFFFFFF


def _blob(*entries: tuple[int, int, int]) -> bytes:
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


def test_o9_default_acl_writers():
    base = [(USER_OBJ, 7, U), (GROUP_OBJ, 5, U), (OTHER, 5, U)]
    assert linux_default_acl_writers(_blob(*base), new_gid=20) == frozenset()
    assert linux_default_acl_writers(_blob(*base[:2], (OTHER, 7, U)), new_gid=20) == \
        {uitree.EVERYONE}
    assert linux_default_acl_writers(_blob(base[0], (GROUP_OBJ, 7, U), base[2]),
                                     new_gid=20) == {("gid", 20)}
    # with a mask, the group class is the mask: w in the mask makes new files group-writable
    assert linux_default_acl_writers(_blob(*base, (USER, 5, 9), (MASK, 7, U)), new_gid=20) == \
        {("gid", 20)}
    assert linux_default_acl_writers(_blob(*base, (USER, 7, 9), (MASK, 7, U)), new_gid=20) == \
        {("gid", 20), ("uid", 9)}
    assert linux_default_acl_writers(_blob(*base, (USER, 7, 9), (MASK, 5, U)), new_gid=20) == \
        frozenset()


@posix_only
def test_o9_a_tree_directory_with_a_default_acl_is_refused_and_ancestors_are_not_judged(
        tmp_path, monkeypatch):
    code = tmp_path / "code" / "aeroforge"
    code.mkdir(parents=True)
    anc = tmp_path / "anc"
    ui = anc / "web"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("x")
    for d in (tmp_path / "code", code, anc, ui, ui / "assets"):
        os.chmod(d, 0o755)
    bad = _blob((USER_OBJ, 7, U), (GROUP_OBJ, 5, U), (OTHER, 7, U))
    where: dict[str, bytes] = {}

    def getxattr(path, name, *, follow_symlinks=True):
        if name == "system.posix_acl_default" and str(path) in where:
            return where[str(path)]
        raise OSError(61, "No data available", str(path))

    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", getxattr, raising=False)
    where[str(anc.resolve())] = bad  # an ancestor: new entries there are not served
    uitree.pin_ui_dir(ui, code_dir=code, full_tree=True)
    where[str((ui / "assets").resolve())] = bad
    with pytest.raises(UnsafeUiDirError, match=r"assets has a default access control list that "
                       r"would let everyone write"):
        uitree.pin_ui_dir(ui, code_dir=code, full_tree=True)
    assert any("default access control list" in p
               for p in uitree.dry_run_ui_dir(ui, code_dir=code))
    pinned = uitree.pin_ui_dir(ui, code_dir=code)  # not full tree: per request instead
    with pytest.raises(UnsafeUiDirError):
        pinned.check(ui.resolve() / "assets" / "app.js")


@posix_only
def test_o9_setgid_directories_give_new_files_their_group(tmp_path, monkeypatch):
    d = tmp_path / "d"
    d.mkdir()
    os.chmod(d, 0o2755)
    blob = _blob((USER_OBJ, 7, U), (GROUP_OBJ, 7, U), (OTHER, 5, U))
    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", lambda *a, **k: blob, raising=False)
    st = os.lstat(d)
    assert uitree._default_acl_writers(d, st) == {("gid", st.st_gid)}


@posix_only
@pytest.mark.parametrize("err", [errno.EINVAL, errno.EIO, errno.EACCES])
def test_o18_getxattr_errors_other_than_no_data_fail_closed(tmp_path, monkeypatch, err):
    d = tmp_path / "d"
    d.mkdir()
    os.chmod(d, 0o755)

    def getxattr(path, name, *, follow_symlinks=True):
        raise OSError(err, os.strerror(err), str(path))

    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", getxattr, raising=False)
    with pytest.raises(OSError):
        uitree._acl_writers(d)
    with pytest.raises(UnsafeUiDirError, match="cannot be checked"):
        uitree.pin_ui_dir(d, code_dir=d)


@posix_only
@pytest.mark.parametrize("err", [61, 95])
def test_o18_no_data_and_unsupported_mean_no_acl(tmp_path, monkeypatch, err):
    def getxattr(path, name, *, follow_symlinks=True):
        raise OSError(err, "x", str(path))

    monkeypatch.setattr(uitree.sys, "platform", "linux")
    monkeypatch.setattr(uitree.os, "getxattr", getxattr, raising=False)
    assert uitree._acl_writers(tmp_path) == frozenset()


def test_rw15_cross_process_reflects_the_platform(monkeypatch):
    lock = fsutil.ProjectLock(Path("."))
    assert lock.cross_process == (fsutil.fcntl is not None or fsutil.msvcrt is not None)
    monkeypatch.setattr(fsutil, "fcntl", None)
    monkeypatch.setattr(fsutil, "msvcrt", None)
    assert not lock.cross_process
