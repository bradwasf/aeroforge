"""Independent re-check of RW10 (round 5): the event-log crash repair at 876f21e.

Expectations F4-F7 are in ``validation/reports/web-verification.md`` §12.1, written and
committed before these tests ran. The rule under test (store.py module docstring): the only
automatic repairs are "head exactly one complete canonical record behind -> advance" and "torn
tail while the head matches -> quarantine"; anything else is reported and never altered.
"""

# The forged log lines are JSON (full of braces), so they are built with %-formatting.
# ruff: noqa: UP031

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

import aeroforge.project.store as _store
from aeroforge.model.canonical import canonical_json
from aeroforge.project.store import LogIntegrityError, Project
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX flock, FIFOs and symlinks")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _project(tmp: Path, name: str = "proj", n: int = 2) -> Project:
    p = Project.create(tmp / name, "Demo")
    for i in range(n):
        p.log_event("e", actor="alice", i=i)
    return p


def _state(p: Project) -> tuple[bytes, bytes | None, list[str]]:
    head = p.root / "log.head"
    return ((p.root / "log.jsonl").read_bytes(), head.read_bytes() if head.exists() else None,
            sorted(q.name for q in p.root.glob("log.torn-*")))


def _events(p: Project) -> list[str]:
    return [e["event"] for e in p.events()]


def _next_line(p: Project, event: str = "report_generated", **data) -> bytes:
    """The exact bytes Project._append would write next (one record plus its newline)."""
    rec = {"ts": "2026-12-10T00:00:00+00:00", "event": event, **data, "prev": p._log_head()}
    return (canonical_json(rec) + "\n").encode("utf-8")


# =========================================================================================
# F4: a crash at every byte offset of an append
# =========================================================================================
@pytest.mark.parametrize("big", [False, True], ids=["small", "record>64KiB"])
def test_f4_crash_at_every_byte_offset_of_an_append(tmp_path, big):
    """For every prefix length k of the next record (0..len, head not yet updated): k = 0 is
    consistent, 0 < k < len is a torn tail (quarantined, exact bytes), k = len is a head one
    record behind (advanced). The chain verifies afterwards in every case, and the original
    records are byte-for-byte intact."""
    base = _project(tmp_path, "base")
    data = _next_line(base, blob="z" * (70_000 if big else 10))
    orig_log = _state(base)[0]
    ks = range(len(data) + 1) if not big else sorted(
        {0, 1, 2, len(data) // 2, 65_535, 65_536, 65_537, len(data) - 2, len(data) - 1,
         len(data)})
    for k in ks:
        root = tmp_path / f"k{k}"
        shutil.copytree(base.root, root)
        with open(root / "log.jsonl", "ab") as f:
            f.write(data[:k])
        q = Project.open(root)
        log = (root / "log.jsonl").read_bytes()
        assert log.startswith(orig_log), k
        quarantined = sorted(root.glob("log.torn-*"))
        evs = _events(q)
        if k == 0:
            assert log == orig_log and not quarantined, k
        elif k < len(data):
            assert [x.read_bytes() for x in quarantined] == [data[:k]], k
            assert evs[-1] == "log_tail_quarantined" and log[len(orig_log):].count(b"\n") == 1
        else:
            assert not quarantined and evs[-2:] == ["report_generated", "log_head_recovered"]
        q.verify_log()
        q.log_event("after", actor="alice")
        q.verify_log()


def test_f4_crash_inside_the_repair_itself_is_repaired_on_the_next_open(tmp_path):
    """A stop inside the repair's own event append leaves a torn tail again (head = the
    advanced record): the next open quarantines it; nothing is lost from the original chain."""
    p = _project(tmp_path)
    data = _next_line(p)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(data)
    real = _store.append_line

    def torn(path, line):
        with open(path, "ab") as f:
            f.write((line + "\n").encode()[:17])
        raise KeyboardInterrupt  # the process dies here

    _store.append_line = torn
    try:
        with pytest.raises(KeyboardInterrupt):
            Project.open(p.root)
    finally:
        _store.append_line = real
    q = Project.open(p.root)
    assert _events(q)[-2:] == ["report_generated", "log_tail_quarantined"]
    q.verify_log()


# =========================================================================================
# F4: forged or invalid last records
# =========================================================================================
@pytest.mark.parametrize("line", [
    '{"event":"x","prev":"%s","ts":"t","v":NaN}',
    '{"event":"x","prev":"%s","ts":"t","v":Infinity}',
    '{"event":"x","prev":"%s","ts":"t","v":' + "[" * 100_000 + "]" * 100_000 + "}",
], ids=["NaN", "Infinity", "deeply-nested"])
@pytest.mark.xfail(strict=True, reason="RW12: Project.open now reads the end of log.jsonl; "
                   "_is_record catches only ValueError around json.loads and calls "
                   "canonical_json (allow_nan=False) outside the try, so a last line chained "
                   "onto the head that holds NaN/Infinity, or is nested deeply enough for "
                   "RecursionError, makes Project.open raise: the project cannot be opened at "
                   "all instead of being reported log_integrity=broken")
def test_f4_rw12_a_malformed_last_line_is_reported_not_fatal(tmp_path, line):
    p = _project(tmp_path)
    with open(p.root / "log.jsonl", "a") as f:
        f.write(line % p._log_head() + "\n")
    before = _state(p)
    q = Project.open(p.root)  # RW12: raises ValueError / RecursionError here
    assert _state(q) == before  # not repaired
    assert q.log_integrity() is not None


def test_f4_fact_rw12_the_service_lists_such_a_project_as_an_error(tmp_path):
    """What RW12 does to the service: the project is listed with ``error`` (not with
    log_integrity) and every project endpoint fails, because every route opens the project."""
    from aeroforge.service.errors import NotFoundError  # noqa: F401 - imported for clarity
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    log = svc._open("demo").root / "log.jsonl"
    head = (log.parent / "log.head").read_text().strip()
    with open(log, "a") as f:
        f.write('{"event":"x","prev":"%s","ts":"t","v":NaN}\n' % head)
    (s,) = svc.list_projects()
    assert "error" in s and "NaN" in s["error"], s
    assert "log_integrity" not in s
    with pytest.raises(ValueError):
        svc.open_project("demo")
    assert svc.log_problems() == [("demo", s["error"])]


@pytest.mark.parametrize("kind", ["valid_json_wrong_prev", "dup_key", "spaces", "extra_ws_end",
                                  "ts_not_str", "event_not_str", "array", "lone_surrogate",
                                  "huge_int", "bom", "crlf"])
def test_f4_invalid_last_records_are_never_advanced_over(tmp_path, kind):
    p = _project(tmp_path)
    h = p._log_head()
    line = {
        "valid_json_wrong_prev": '{"event":"x","prev":"%s","ts":"t"}' % ("f" * 64),
        "dup_key": '{"event":"x","event":"y","prev":"%s","ts":"t"}' % h,
        "spaces": '{"event": "x", "prev": "%s", "ts": "t"}' % h,
        "extra_ws_end": '{"event":"x","prev":"%s","ts":"t"} ' % h,
        "ts_not_str": '{"event":"x","prev":"%s","ts":1}' % h,
        "event_not_str": '{"event":1,"prev":"%s","ts":"t"}' % h,
        "array": '["event","x","prev","%s"]' % h,
        "lone_surrogate": '{"event":"\\ud800","prev":"%s","ts":"t"}' % h,
        "huge_int": '{"event":"x","n":%s,"prev":"%s","ts":"t"}' % ("9" * 5000, h),
        "bom": '﻿{"event":"x","prev":"%s","ts":"t"}' % h,
        "crlf": '{"event":"x","prev":"%s","ts":"t"}\r' % h,
    }[kind]
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(line.encode("utf-8") + b"\n")
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before
    with pytest.raises(LogIntegrityError):
        q.verify_log()


def test_f4_fact_a_forged_canonical_record_chained_onto_the_head_is_advanced(tmp_path):
    """By design (Info): anyone who can append to log.jsonl can append a canonical record
    chained onto the head, and the repair advances over it. The chain is an unkeyed SHA-256, so
    the same writer could rewrite the whole chain anyway; the repair is itself recorded."""
    p = _project(tmp_path)
    forged = _next_line(p, "revision_approved", revision="r" * 64, actor="mallory")
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(forged)
    q = Project.open(p.root)
    assert _events(q)[-2:] == ["revision_approved", "log_head_recovered"]
    assert q.log_integrity() is None


@pytest.mark.xfail(strict=True, reason="RW13: _log_tail drops blank lines inside its 64 KiB "
                   "window and then assumes the record before the last one is the start of "
                   "the log (prev = zeros), so with the head missing, a log padded with >= 64 "
                   "KiB of blank lines and a first-record-shaped last line is 'advanced over': "
                   "log.head is written and an event appended, although the state is not "
                   "'head exactly one record behind' (the chain stays broken; it is altered "
                   "rather than only reported)")
def test_f4_rw13_a_padded_log_with_a_missing_head_is_not_altered(tmp_path):
    p = _project(tmp_path)
    zero = "0" * 64
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b"\n" * 70_000)
        f.write((canonical_json({"event": "x", "prev": zero, "ts": "t"}) + "\n").encode())
    (p.root / "log.head").unlink()
    with pytest.raises(LogIntegrityError):
        p.verify_log()
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before  # RW13: log.head written and log_head_recovered appended


def test_f4_fact_rw13_the_padded_log_stays_reported(tmp_path):
    """RW13's consequence is bounded: the repair writes, but verify_log still reports the log
    (the advanced record's prev does not chain onto the real previous record)."""
    p = _project(tmp_path)
    zero = "0" * 64
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b"\n" * 70_000)
        f.write((canonical_json({"event": "x", "prev": zero, "ts": "t"}) + "\n").encode())
    (p.root / "log.head").unlink()
    q = Project.open(p.root)
    assert (p.root / "log.head").exists()  # altered
    assert "broken hash chain" in (q.log_integrity() or "")


def test_f4_fact_a_head_one_behind_after_blank_padding_is_not_repaired(tmp_path):
    """The other side of the window logic: blank lines (which verify_log skips) hide the
    previous record, so a genuine 'one behind' after >= 64 KiB of blank lines is reported
    'broken' and not repaired (availability only; blank lines never occur in a log the store
    wrote)."""
    p = _project(tmp_path)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b"\n" * 70_000)
    p.verify_log()  # blank lines are fine for the full check
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(_next_line(p))
    before = _state(p)
    q = Project.open(p.root)
    assert _state(q) == before
    assert q.log_integrity() is not None


# =========================================================================================
# F6: large logs and quarantine names
# =========================================================================================
def test_f6_torn_tail_over_64_kib(tmp_path):
    p = _project(tmp_path)
    torn = b'{"event":"x","blob":"' + b"y" * 200_000
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    q = Project.open(p.root)
    (qf,) = p.root.glob("log.torn-*")
    assert qf.read_bytes() == torn and qf.name == f"log.torn-{_sha(torn)[:16]}"
    q.verify_log()


def test_f6_a_long_log_with_a_huge_previous_record(tmp_path):
    """The record before the stale one is itself > 64 KiB: the window must grow to see it."""
    p = _project(tmp_path)
    p.log_event("big", actor="alice", blob="q" * 300_000)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(_next_line(p))
    q = Project.open(p.root)
    assert _events(q)[-2:] == ["report_generated", "log_head_recovered"]


def test_f6_same_torn_bytes_twice_reuse_the_name(tmp_path):
    p = _project(tmp_path)
    torn = b'{"event":"x"'
    for _ in range(2):
        with open(p.root / "log.jsonl", "ab") as f:
            f.write(torn)
        Project.open(p.root)
    assert [x.read_bytes() for x in p.root.glob("log.torn-*")] == [torn]
    Project.open(p.root).verify_log()


@posix_only
def test_f6_a_planted_symlink_at_the_quarantine_name_is_replaced_not_followed(tmp_path):
    p = _project(tmp_path)
    torn = b'{"event":"x"'
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"keep me")
    (p.root / f"log.torn-{_sha(torn)[:16]}").symlink_to(victim)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    Project.open(p.root).verify_log()
    assert victim.read_bytes() == b"keep me"
    q = p.root / f"log.torn-{_sha(torn)[:16]}"
    assert not q.is_symlink() and q.read_bytes() == torn


def test_f6_fact_a_directory_at_the_quarantine_name_blocks_writes(tmp_path, caplog):
    """Info: open logs 'recovery skipped' and the log stays reported, but every later event
    append raises, so writes to that project fail until the directory is removed."""
    p = _project(tmp_path)
    torn = b'{"event":"x"'
    (p.root / f"log.torn-{_sha(torn)[:16]}").mkdir()
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    with caplog.at_level("WARNING", logger="aeroforge.project"):
        q = Project.open(p.root)
    assert "log recovery skipped" in caplog.text
    assert q.log_integrity() is not None
    with pytest.raises(OSError):
        q.log_event("later", actor="alice")


# =========================================================================================
# F4 (c, d): what opening a crafted project folder does outside it
# =========================================================================================
@posix_only
@pytest.mark.xfail(strict=True, reason="RW14: the repair follows a symlinked log.jsonl "
                   "(open(..., 'r+b') + truncate, then append_line), so merely opening a "
                   "crafted project folder (e.g. listing projects at server start) truncates "
                   "and appends to a file outside the project. Before 876f21e opening never "
                   "wrote; appends already followed the symlink on explicit writes")
def test_f4_rw14_opening_a_project_never_writes_outside_it(tmp_path):
    from aeroforge.testing import example_aircraft_dict

    home = tmp_path / "home"
    svc = AeroForgeService(home)
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    root = svc._open("demo").root
    victim = tmp_path / "notes.txt"  # a user file the folder's author knows the end of
    content = b"line one\nlast complete line\nunfinished tail"
    victim.write_bytes(content)
    (root / "log.jsonl").unlink()
    (root / "log.jsonl").symlink_to(victim)
    (root / "log.head").write_text(_sha(b"last complete line") + "\n")
    AeroForgeService(home).list_projects()  # what aeroforge-server does at start-up
    assert victim.read_bytes() == content  # RW14: truncated and a JSON event appended


@posix_only
def test_f4_fact_a_fifo_log_blocks_open(tmp_path):
    """Info: a FIFO at log.jsonl now blocks Project.open (and so the service's listing and the
    server's start-up). Planting it needs write access to the project folder."""
    p = _project(tmp_path)
    (p.root / "log.jsonl").unlink()
    os.mkfifo(p.root / "log.jsonl")
    code = "import sys; from aeroforge.project.store import Project; Project.open(sys.argv[1])"
    r = subprocess.Popen([sys.executable, "-c", code, str(p.root)])
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            r.wait(5)
    finally:
        r.kill()
        r.wait(10)


# =========================================================================================
# F5: concurrency
# =========================================================================================
_WRITER = textwrap.dedent(r"""
    import sys
    from aeroforge.project.store import Project
    root, tag, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
    for i in range(n):
        Project.open(root).log_event("w", writer=tag, i=i)
""")

_READER = textwrap.dedent(r"""
    import json, sys, time
    from aeroforge.project.store import Project
    root, seconds = sys.argv[1], float(sys.argv[2])
    end, opens, broken = time.time() + seconds, 0, []
    while time.time() < end:
        p = Project.open(root); opens += 1
        msg = p.log_integrity()
        if msg:
            broken.append(msg)
    print(json.dumps({"opens": opens, "broken": broken[:5], "n_broken": len(broken)}))
""")


@posix_only
@pytest.mark.slow
def test_f5_concurrent_writer_and_reader_processes(tmp_path):
    """4 writer processes x 60 events and 4 reader processes opening the project in a loop:
    no spurious repair, nothing lost, and the final chain verifies. The readers' transient
    'broken' answers (verify_log reads the log, then the head, without the lock) are recorded
    as a fact."""
    p = _project(tmp_path, n=0)
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    readers = [subprocess.Popen([sys.executable, "-c", _READER, str(p.root), "8"],
                                stdout=subprocess.PIPE, text=True, env=env) for _ in range(4)]
    writers = [subprocess.Popen([sys.executable, "-c", _WRITER, str(p.root), f"w{j}", "60"],
                                env=env) for j in range(4)]
    for w in writers:
        assert w.wait(300) == 0
    outs = [json.loads(r.communicate(timeout=300)[0]) for r in readers]
    evs = list(Project.open(p.root).events())
    names = [e["event"] for e in evs]
    assert "log_head_recovered" not in names and "log_tail_quarantined" not in names
    assert sum(1 for e in evs if e["event"] == "w") == 240
    assert not list(p.root.glob("log.torn-*"))
    Project.open(p.root).verify_log()
    print("readers:", outs)  # §12.2 records the transient 'broken' counts


@posix_only
def test_f5_fact_log_integrity_is_transiently_broken_during_an_append(tmp_path, monkeypatch):
    """Info: log_integrity (and so the summaries' log_integrity and the start-up warning) runs
    verify_log without the project lock. While a writer is between its append and its head
    update, a summary says 'broken'; a moment later it says 'ok'."""
    p = _project(tmp_path)
    reached, release = threading.Event(), threading.Event()
    real = _store.append_line

    def slow(path, line):
        real(path, line)
        if '"event":"slow"' in line:
            reached.set()
            release.wait(30)

    monkeypatch.setattr(_store, "append_line", slow)
    t = threading.Thread(target=lambda: p.log_event("slow", actor="alice"))
    t.start()
    try:
        assert reached.wait(30)
        reader = Project(p.root)  # no open-time repair, as the cached service object
        assert "log.head does not match" in (reader.log_integrity() or "")
    finally:
        release.set()
        t.join(30)
    assert Project(p.root).log_integrity() is None


_NOFLOCK_WRITER = textwrap.dedent(r"""
    import sys, time
    import aeroforge.project.fsutil as fsutil
    import aeroforge.project.store as store
    if sys.argv[2] == "noflock":
        fsutil.fcntl = None  # as on Windows: only the in-process lock
    root = sys.argv[1]
    real = store.atomic_write
    def slow(path, data):
        if path.name == "log.head":
            print("APPENDED", flush=True)
            time.sleep(4)   # between append_line and the head update
        return real(path, data)
    store.atomic_write = slow
    store.Project.open(root).log_event("live", actor="writer")
    print("DONE", flush=True)
""")

_NOFLOCK_READER = textwrap.dedent(r"""
    import sys
    import aeroforge.project.fsutil as fsutil
    from aeroforge.project.store import Project
    if sys.argv[2] == "noflock":
        fsutil.fcntl = None
    Project.open(sys.argv[1])
""")


def _live_append_then_open(tmp: Path, mode: str) -> Project:
    """Process A stops between append_line and its head update; process B only opens the
    project meanwhile. ``mode`` "noflock" sets fsutil.fcntl = None in both, as on Windows (and
    like NFS where flock is not honoured)."""
    p = _project(tmp)
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    a = subprocess.Popen([sys.executable, "-c", _NOFLOCK_WRITER, str(p.root), mode],
                         stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert a.stdout.readline().strip() == "APPENDED"
        b = subprocess.run([sys.executable, "-c", _NOFLOCK_READER, str(p.root), mode],
                           env=env, timeout=60, capture_output=True, text=True)
        assert b.returncode == 0, b.stderr[-800:]
        assert a.wait(60) == 0
    finally:
        a.kill()
        a.wait(10)
    return p


@posix_only
def test_f5_with_flock_a_reader_process_waits_for_a_live_append(tmp_path):
    p = _live_append_then_open(tmp_path, "flock")
    q = Project(p.root)
    assert q.log_integrity() is None
    assert _events(q)[-1] == "live" and "log_head_recovered" not in _events(q)


@posix_only
@pytest.mark.xfail(strict=True, reason="RW15 (Windows; NFS): Project.open now writes (repairs). "
                   "Where there is no cross-process lock (fsutil: fcntl is None on Windows), a "
                   "process that only opens or lists a project while another process is between "
                   "its append and its head update 'recovers' the live record: a spurious "
                   "log_head_recovered event, then the writer's own head update lands behind it "
                   "and the log reads broken until the next open repairs it again")
def test_f5_rw15_without_flock_a_reader_process_never_repairs_a_live_append(tmp_path):
    p = _live_append_then_open(tmp_path, "noflock")
    q = Project(p.root)
    assert "log_head_recovered" not in (p.root / "log.jsonl").read_text()
    assert q.log_integrity() is None
