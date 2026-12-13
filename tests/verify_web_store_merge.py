"""Independent verification of PR #28's project-store reconciliation with main (#18).

Focus: web's RW19 lock-free read of a consistent log (``Project._consistent_snapshot``,
``Project._recovery_pending``) on top of main's write-ahead protocol. Every writer and reader
is a fresh process; crashes are real ``SIGKILL``s at each file step of a commit (announce,
append, effect, head move), including a torn append. Report:
``validation/reports/web-store-merge-verification.md``.

A snapshot is *committed* when its last line is at or before the line ``log.head``'s first
token names on disk at that moment (the store moves ``log.head`` to a line only after its
effect is done). *No rollback*: every snapshot a reader returned is a prefix of the log after
the final recovery.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aeroforge.project import LogIntegrityError, Project
from aeroforge.testing import example_aircraft_dict

CHILD = str(Path(__file__).with_name("_verify_web_store_child.py"))
ZERO = "0" * 64
# file ops of one commit on a consistent log: revision_created announce, append, head move;
# revision file; head_moved announce, append, project.json (effect), head move
OPS_PER_COMMIT = 8
APPEND_OPS = (2, 6)
# the exit status of a child that killed itself (_verify_web_store_child._kill_self): -SIGKILL
# on POSIX, 9 on Windows (TerminateProcess with exit code 9)
KILLED = 9 if os.name == "nt" else -9


def child(args: dict, *, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, CHILD, json.dumps(args)], capture_output=True,
                          text=True, timeout=timeout, check=False)


def child_json(args: dict) -> dict:
    r = child(args)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def disk(root: Path) -> tuple[list[str], list[str], bytes]:
    """(hashes of complete log lines, log.head tokens, torn tail) as on disk, read-only."""
    data = (root / "log.jsonl").read_bytes() if (root / "log.jsonl").exists() else b""
    lines = data.split(b"\n")
    torn = lines.pop()
    hashes = [hashlib.sha256(ln).hexdigest() for ln in lines]
    head = (root / "log.head").read_text().split() if (root / "log.head").exists() else []
    return hashes, head, torn


def settled(final: list[str], head: list[str], tail: bytes) -> None:
    """After recovery: no torn tail, log.head on the last line; a further token may only be a
    stale announcement of a line never appended (main #18 ignores it)."""
    assert not tail and head and head[0] == final[-1], (head[:1], final[-1:])
    assert not any(t in final for t in head[1:])


def committed_index(hashes: list[str], head: list[str]) -> int:
    """Number of committed lines: up to and including the one log.head's first token names."""
    if not head or head[0] == ZERO:
        return 0
    return hashes.index(head[0]) + 1


def new_project(tmp_path: Path, commits: int = 1) -> Path:
    p = Project.create(tmp_path / "p", "race")
    for i in range(commits):
        d = example_aircraft_dict()
        d["meta"]["name"] = f"seed{i}"
        p.commit(d, author="ana", author_kind="human", message=f"seed{i}")
    return tmp_path / "p"


def crash_cases() -> list[tuple[int, bool]]:
    cases = [(k, False) for k in range(1, OPS_PER_COMMIT + 1)]
    cases += [(k, True) for k in APPEND_OPS]
    return cases


# --- C1: a writer SIGKILLed at each step; the lock-free view of the crash state ------------
@pytest.mark.parametrize(("kill_at", "torn"), crash_cases())
def test_c1_crash_state_lock_free_read_is_committed_or_declined(tmp_path, kill_at, torn):
    root = new_project(tmp_path)
    r = child({"mode": "commit", "root": str(root), "n": 1, "kill_at": kill_at, "torn": torn})
    assert r.returncode == KILLED, (r.returncode, r.stderr)
    hashes, head, tail = disk(root)
    pending = (len(head) > 1 and head[1] in hashes) or bool(tail)
    snap = child_json({"mode": "snapshot", "root": str(root)})["snap"]
    print("C1", kill_at, torn, "declined" if snap is None else len(snap["hashes"]))
    if snap is not None:
        n = len(snap["hashes"])
        # committed: never past the line log.head's first token names
        assert n <= committed_index(hashes, head), (kill_at, torn, n, head)
        assert snap["hashes"] == hashes[:n]
        assert not tail, "a torn tail must send the read to the locked path"
        assert not pending, "an appended, announced line must send the read to the locked path"
    else:
        assert pending or tail or len(head) > 1, (kill_at, torn, "declined a clean state")
    # E4: open's lock-free look-ahead never skips a needed recovery
    out = child_json({"mode": "open_recover", "root": str(root)})
    assert out["after_open"] == [], out
    final, fhead, ftail = disk(root)
    settled(final, fhead, ftail)
    if snap is not None:  # E3: no rollback
        assert final[: len(snap["hashes"])] == snap["hashes"]


# --- C2: the reader's log.jsonl / log.head / project.json reads straddle a commit -----------
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize(("kill_at", "torn"), [*crash_cases(), (None, False)])
def test_c2_reads_straddling_a_commit_or_crash(tmp_path, at, kill_at, torn):
    root = new_project(tmp_path, commits=2)
    before, _, _ = disk(root)
    snap = child_json({"mode": "interleave", "root": str(root), "at": at,
                       "kill_at": kill_at, "torn": torn})["snap"]
    hashes, head, _ = disk(root)  # state the writer left (crashed or finished)
    print("C2", at, kill_at, torn, "declined" if snap is None else len(snap["hashes"]))
    if snap is not None:
        n = len(snap["hashes"])
        assert snap["hashes"] == hashes[:n]
        assert n <= committed_index(hashes, head)
        # the snapshot was taken from the pre-commit log.jsonl, so it is that state exactly
        assert snap["hashes"] == before, (at, kill_at, torn, n, len(before))
    child_json({"mode": "open_recover", "root": str(root)})
    final, _, _ = disk(root)
    if snap is not None:
        assert final[: len(snap["hashes"])] == snap["hashes"]


# --- C3: live race, writer and 3 readers in separate processes, with and without kill -9 ----
def _race(tmp_path: Path, *, n: int, kill_at: int | None, torn: bool) -> dict:
    root = new_project(tmp_path)
    stop = tmp_path / "stop"
    outs = [tmp_path / f"r{i}.txt" for i in range(3)]
    readers = [subprocess.Popen([sys.executable, CHILD, json.dumps(
        {"mode": "reader", "root": str(root), "out": str(o), "stop": str(stop)})])
        for o in outs]
    try:
        time.sleep(0.5)
        w = child({"mode": "commit", "root": str(root), "n": n, "kill_at": kill_at,
                   "torn": torn}, timeout=600)
        if kill_at is None:
            assert w.returncode == 0, w.stderr
        else:
            assert w.returncode == KILLED, (w.returncode, w.stderr)
        time.sleep(1.0)  # readers keep reading the crash state (and recover it, locked)
    finally:
        stop.touch()
        for r in readers:
            r.wait(timeout=60)
    child_json({"mode": "open_recover", "root": str(root)})
    final, fhead, ftail = disk(root)
    settled(final, fhead, ftail)
    stats = {"L": 0, "L-": 0, "V": 0, "E": []}
    for o in outs:
        seen = 0
        for line in o.read_text().splitlines():
            kind, *rest = line.split()
            if kind == "E":
                stats["E"].append(rest[0])
                continue
            if rest == ["-"]:
                stats["L-"] += 1
                continue
            k, tip = int(rest[0]), rest[1]
            stats[kind] += 1
            # every returned state is a prefix of the final, recovered log (no rollback)
            assert k <= len(final) and (k == 0 or final[k - 1] == tip), (kind, k, tip)
            # per reader, locked or not, never older than a state it already returned
            assert k >= seen, (o.name, kind, k, seen)
            seen = k
    assert stats["E"] == [], stats
    assert stats["L"] > 0, stats  # the lock-free path was actually exercised
    return stats


def test_c3_live_race_no_crash(tmp_path):
    stats = _race(tmp_path, n=60, kill_at=None, torn=False)
    print("C3 stats", stats)


@pytest.mark.parametrize("seed", range(6))
def test_c3_live_race_writer_kill_9(tmp_path, seed):
    rnd = random.Random(seed)
    commits_before = rnd.randrange(10, 30)
    kill_at = commits_before * OPS_PER_COMMIT + rnd.randrange(1, OPS_PER_COMMIT + 1)
    torn = seed % 3 == 0 and (kill_at - commits_before * OPS_PER_COMMIT) in APPEND_OPS
    stats = _race(tmp_path, n=commits_before + 5, kill_at=kill_at, torn=torn)
    print("C3k stats", seed, kill_at, torn, stats)


def test_c3_torn_append_under_live_readers(tmp_path):
    _race(tmp_path, n=25, kill_at=15 * OPS_PER_COMMIT + APPEND_OPS[1], torn=True)


# --- C4: a read during recovery (a recovering process is SIGKILLed at each step) ----------
@pytest.mark.parametrize("rk", range(1, 5))
@pytest.mark.parametrize(("kill_at", "torn"), [(2, True), (6, False), (7, False)])
def test_c4_read_of_an_interrupted_recovery(tmp_path, rk, kill_at, torn):
    root = new_project(tmp_path)
    assert child({"mode": "commit", "root": str(root), "n": 1, "kill_at": kill_at,
                  "torn": torn}).returncode == KILLED
    # the next writer recovers first; kill it at recovery op rk
    r = child({"mode": "commit", "root": str(root), "n": 1, "kill_at": rk, "base": 50})
    assert r.returncode == KILLED, r.stderr
    hashes, head, tail = disk(root)
    snap = child_json({"mode": "snapshot", "root": str(root)})["snap"]
    if snap is not None:
        n = len(snap["hashes"])
        assert not tail and snap["hashes"] == hashes[:n]
        assert n <= committed_index(hashes, head)
    child_json({"mode": "open_recover", "root": str(root)})
    final, _, _ = disk(root)
    if snap is not None:
        assert final[: len(snap["hashes"])] == snap["hashes"]


def test_c5_child_kill_points_match_the_documented_op_order(tmp_path):
    """Sanity check of the harness: OPS_PER_COMMIT file ops make one commit; killing after
    the last leaves a clean, committed state."""
    root = new_project(tmp_path)
    before, _, _ = disk(root)
    r = child({"mode": "commit", "root": str(root), "n": 1, "kill_at": OPS_PER_COMMIT})
    assert r.returncode == KILLED
    hashes, head, tail = disk(root)
    assert len(hashes) == len(before) + 2 and head == [hashes[-1]] and not tail
    r = child({"mode": "commit", "root": str(root), "n": 1, "kill_at": OPS_PER_COMMIT + 1,
               "base": 7})
    assert r.returncode == 0  # no 9th op
    assert os.path.exists(root / "project.json")


# --- C6: spot checks of the behaviours ported onto main's store -------------------------
def _proj(tmp_path: Path) -> Project:
    return Project.open(new_project(tmp_path))


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.is_symlink()}


def test_c6_rw12_nan_line_is_reported_never_fatal(tmp_path):
    from aeroforge.project.store import RECOVERY_HINT
    p = _proj(tmp_path)
    tip = (p.root / "log.head").read_text().split()[0]
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b'{"event":"x","prev":"%s","project":"%s","ts":"t","v":NaN}\n'
                % (tip.encode(), p.project_id.encode()))
    before = _files(p.root)
    q = Project.open(p.root)
    assert q.log_integrity() == f"log.jsonl line 4: not valid JSON. {RECOVERY_HINT}"
    assert _files(p.root) == before


def test_c6_rw14_symlinked_log_never_followed_or_written(tmp_path):
    from aeroforge.project import LogIntegrityError
    p = _proj(tmp_path)
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes((p.root / "log.jsonl").read_bytes())
    (p.root / "log.jsonl").unlink()
    (p.root / "log.jsonl").symlink_to(outside)
    before = outside.read_bytes()
    q = Project.open(p.root)
    assert "not a regular file" in (q.log_integrity() or "")
    with pytest.raises(LogIntegrityError):
        q.log_event("x", actor="a")
    assert outside.read_bytes() == before and (p.root / "log.jsonl").is_symlink()


def test_c6_rw15_no_cross_process_lock_never_repairs_and_refuses_writes(tmp_path):
    root = new_project(tmp_path)
    assert child({"mode": "commit", "root": str(root), "n": 1, "kill_at": 7}).returncode == KILLED
    before = _files(root)
    code = (
        "import sys, aeroforge.project.fsutil as f\n"
        "f.fcntl = None; f.msvcrt = None\n"
        "from aeroforge.project import Project\n"
        "from aeroforge.project.fsutil import ProjectWriteError\n"
        "p = Project.open(sys.argv[1]); print(p.log_integrity())\n"
        "try:\n    p.log_event('x', actor='a'); print('WROTE')\n"
        "except ProjectWriteError as e:\n    print('REFUSED', e.errno)\n")
    r = subprocess.run([sys.executable, "-c", code, str(root)], capture_output=True,
                       text=True, timeout=60, check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[0] == "None" and "REFUSED" in r.stdout, r.stdout
    assert _files(root) == before  # nothing repaired, nothing written


def test_c6_rw26_hand_edited_head_is_never_echoed(tmp_path):
    p = _proj(tmp_path)
    doc = json.loads((p.root / "project.json").read_text())
    doc["head"] = "\x1b[2Jevil-head"
    (p.root / "project.json").write_text(json.dumps(doc))
    msg = Project(p.root).log_integrity() or ""
    assert "evil" not in msg and "\x1b" not in msg and "(not a revision id)" in msg, msg


def test_c6_rw27_rw41_corrupt_or_invalid_revision_never_becomes_head(tmp_path):
    from aeroforge.model.canonical import canonical_json, sha256_hex
    from aeroforge.project import RevisionUnreadableError
    p = _proj(tmp_path)
    head = p.head
    rid = p.head
    path = p.root / "revisions" / f"{rid}.json"
    good = path.read_bytes()
    path.write_bytes(good[:20])  # truncated
    with pytest.raises(RevisionUnreadableError):
        Project(p.root).revision(rid)
    path.write_bytes(good)
    # hashes to its id but holds a model that does not validate (RW41)
    doc = json.loads(good)
    doc["model"] = {"schema_version": doc["model"].get("schema_version"), "bogus": 1}
    bad = sha256_hex(doc)
    (p.root / "revisions" / f"{bad}.json").write_bytes(canonical_json(doc).encode())
    q = Project(p.root)
    with pytest.raises(RevisionUnreadableError):
        q.set_head(bad)
    assert q.head == head


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is POSIX-only: fsutil.fsync_dir does nothing on Windows (no directory handles for fsync; NTFS journals metadata itself)")
def test_c6_rw38_failed_dir_fsync_after_rename_is_not_a_failure(tmp_path, monkeypatch, caplog):
    import aeroforge.project.fsutil as fsutil
    p = _proj(tmp_path)
    real = fsutil.os.open

    def no_dir_open(path, flags, *a):
        if os.path.isdir(path) and flags == os.O_RDONLY:
            raise OSError(24, "Too many open files")
        return real(path, flags, *a)

    monkeypatch.setattr(fsutil.os, "open", no_dir_open)
    d = example_aircraft_dict()
    d["meta"]["name"] = "rw38"
    with caplog.at_level("WARNING", logger="aeroforge.project"):
        rev = p.commit(d, author="ana", author_kind="human", message="rw38")
    monkeypatch.undo()
    assert "not fsynced" in caplog.text
    q = Project.open(p.root)
    assert q.head == rev.id and q.log_integrity() is None and q.recover_log() == []


_ODD = {
    "dup_key": '{"event":"x","event":"y","prev":"%(h)s","project":"%(p)s","ts":"t"}',
    "spaces": '{"event": "x", "prev": "%(h)s", "project": "%(p)s", "ts": "t"}',
    "extra_ws_end": '{"event":"x","prev":"%(h)s","project":"%(p)s","ts":"t"} ',
    "ts_not_str": '{"event":"x","prev":"%(h)s","project":"%(p)s","ts":1}',
    "event_not_str": '{"event":1,"prev":"%(h)s","project":"%(p)s","ts":"t"}',
    "lone_surrogate": '{"event":"\\ud800","prev":"%(h)s","project":"%(p)s","ts":"t"}',
    "nan": '{"event":"x","prev":"%(h)s","project":"%(p)s","ts":"t","v":NaN}',
    "crlf": '{"event":"x","prev":"%(h)s","project":"%(p)s","ts":"t"}\r',
}


@pytest.mark.parametrize("kind", list(_ODD))
def test_c7_announced_non_canonical_line_is_never_adopted(tmp_path, kind):
    """Was an info test (#59 F2): web's RW13 content checks protected the repair of an
    *unannounced* line; under main only announced lines are adopted, and main adopted an
    announced line the store could never have written (7 of these 8 kinds; only NaN was
    refused). A crash cannot produce one; only someone who can write log.head can. Since
    #59 F2 a pending line is adopted only if it is byte-equal to its canonical form, so every
    kind is refused, the files are left untouched and writes fail closed."""
    p = _proj(tmp_path)
    tip = (p.root / "log.head").read_text().split()[0]
    line = _ODD[kind] % {"h": tip, "p": p.project_id}
    raw = line.encode("utf-8", "surrogatepass")
    (p.root / "log.head").write_text(f"{tip} {hashlib.sha256(raw).hexdigest()}\n")
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(raw + b"\n")
    before = ((p.root / "log.jsonl").read_bytes(), (p.root / "log.head").read_bytes())
    q = Project.open(p.root)
    problem = q.log_integrity()
    print("C7", kind, "adopted" if problem is None else f"refused: {problem[:60]}")
    assert problem is not None and ("not adopted" in problem or "not valid JSON" in problem)
    assert ((p.root / "log.jsonl").read_bytes(), (p.root / "log.head").read_bytes()) == before
    with pytest.raises(LogIntegrityError):
        q.log_event("e", actor="alice")
