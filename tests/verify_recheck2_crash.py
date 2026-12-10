"""Re-check round 3: crash consistency of the project store (log, revisions, approvals,
recovery and reseal), attacked by crashing at every write step.

Expectations, fixed before the first run (from DECISIONS D-019 and
``docs/modules/graph.md``, "Tamper-evident, crash-consistent log"):

E1  After a crash at any write step of commit, commit+approve, approve, log_event,
    recover_log and reseal_log, ``Project.open`` succeeds.
E2  A crash never produces damage that needs a human: ``verify_log()`` passes after
    reopening (for reseal: a second reseal by the human succeeds, then it passes).
E3  No effect without its event: every revision file has a ``revision_created`` event;
    ``project.json``'s head is named by a ``head_moved`` event; every approval file is
    confirmed by its ``revision_approved`` entry.
E4  No event lost: every line ``append_line`` fully wrote is still in the log.
E5  Recovery never truncates valid data: every chained line present before the operation
    is still in the log (recover, commit, approve, log_event); for reseal, the lines the
    documented rule keeps from the damaged log are still in the log, and any line that is
    gone is accounted for by a ``log_resealed`` event whose archive holds it.
E6  Repairs are recorded: torn bytes removed from the log are named (sha256) by a
    ``log_recovered`` event.
E7  The store is writable again (a commit succeeds and the log verifies).

Tolerance: none, every check is exact. Each case is run twice: in-process, with the
primitive raising (``Crash``), and in a spawned interpreter that calls ``os._exit(0)`` at the
step (marked ``slow``).
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_recheck2_crash as H
import pytest

from aeroforge.project import ApprovalIntegrityError, LogIntegrityError, Project

HERE = Path(__file__).parent


def _steps(op: str, tmp: Path) -> list[str]:
    """Dry run: the sequence of primitive calls ``op`` makes."""
    root = tmp / "dry" / "p"
    setup, run = H.OPS[op]
    ctx = setup(root)
    inj = H.Injector(None, "before", lambda: None)
    mp = pytest.MonkeyPatch()
    try:
        inj.install(mp.setattr)
        run(Project(root), ctx)
    finally:
        mp.undo()
    return [c for c, _ in inj.calls]


def _documented_reseal_keep(data: bytes) -> list[str]:
    """Kept prefix by the rule in ``Project.reseal_log``'s docstring, from the damaged log."""
    prefix = H.chained_prefix(data)
    broken = len(prefix) < len(H.complete_lines(data))
    return prefix[:-1] if broken else prefix  # only used for setups where head names no line


def check(root: Path, op: str, pre: bytes, pre_head: str, written: list[str]) -> list[str]:
    """Reopen after a crash and return the violated expectations (E1–E7)."""
    v: list[str] = []
    try:
        q = Project.open(root)
    except Exception as e:
        return [f"E1 open: {type(e).__name__}: {e}"]
    try:
        q.verify_log()
    except LogIntegrityError as e:
        if not op.startswith("reseal"):
            v.append(f"E2 damage after crash: {str(e)[:80]}")
        try:
            q.reseal_log(H._cap(), note="retry after crash")
            q.verify_log()
        except Exception as e2:
            return [*v, f"E2 reseal retry failed: {type(e2).__name__}: {e2}"]
    final = (root / "log.jsonl").read_bytes()
    lines = H.complete_lines(final)
    events = [json.loads(x) for x in lines]
    # E3
    logged = {e.get("revision") for e in events if e["event"] == "revision_created"}
    for e in events:
        if e["event"] == "log_resealed":
            logged |= set(e.get("adopted_revisions", []))
    for f in (root / "revisions").glob("*.json"):
        if len(f.stem) == 64 and f.stem not in logged:
            v.append(f"E3 revision file {f.stem[:8]} without revision_created")
    head = json.loads((root / "project.json").read_text())["head"]
    moved = {e.get("revision") for e in events if e["event"] == "head_moved"}
    if head is not None and head not in moved:
        v.append("E3 project.json head without head_moved")
    for f in (root / "approvals").glob("*.json"):
        try:
            q.approval(f.stem)
        except ApprovalIntegrityError:
            v.append(f"E3 approval file {f.stem[:8]} without a matching log entry")
    # E4
    for w in written:
        if w not in lines:
            v.append(f"E4 fully written event lost: {json.loads(w)['event']}")
    # E5
    if op.startswith("reseal"):
        if op == "reseal_edited":
            must_keep = _documented_reseal_keep(pre)
        else:  # reseal_extended: log.head names a line; the rule keeps up to it
            prefix = H.chained_prefix(pre)
            must_keep = prefix[: [H.sha(x) for x in prefix].index(pre_head) + 1]
        for x in must_keep:
            if x not in lines:
                v.append(f"E5 reseal dropped a line the rule keeps: {json.loads(x)['event']}")
        archived: set[str] = set()
        for e in events:
            if e["event"] == "log_resealed":
                a = root / e["archived_log"]
                if a.exists():
                    archived |= set(H.complete_lines(a.read_bytes()))
        for x in H.complete_lines(pre):
            if x not in lines and x not in archived:
                v.append(
                    f"E5 line dropped without a log_resealed record: {json.loads(x)['event']}"
                )
    else:
        for x in H.chained_prefix(pre):
            if x not in lines:
                v.append(f"E5 valid line truncated: {json.loads(x)['event']}")
    # E6
    torn = pre[pre.rfind(b"\n") + 1 :]
    if torn and not H.chained_prefix(torn + b"\n") and torn not in final:
        digest = hashlib.sha256(torn).hexdigest()
        if not any(e.get("torn_sha256") == digest for e in events if e["event"] == "log_recovered"):
            v.append("E6 torn bytes removed without a log_recovered record")
    # E7
    try:
        q.commit(H.named("after-crash"), author="bot", author_kind="ai_agent", message="m")
        q.verify_log()
    except Exception as e:
        v.append(f"E7 not writable: {type(e).__name__}: {e}")
    return v


def _cases(op: str, tmp: Path) -> list[tuple[int, str, str]]:
    return [(i, c, m) for i, c in enumerate(_steps(op, tmp)) for m in H.modes_for(c)]


def run_in_process(op: str, tmp: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for n, (i, call, mode) in enumerate(_cases(op, tmp)):
        root = tmp / f"c{n}" / "p"
        setup, run = H.OPS[op]
        ctx = setup(root)
        pre = (root / "log.jsonl").read_bytes()
        pre_head = (root / "log.head").read_text().strip()

        def die() -> None:
            raise H.Crash

        inj = H.Injector(i, mode, die)
        mp = pytest.MonkeyPatch()
        try:
            inj.install(mp.setattr)
            try:
                run(Project(root), ctx)
                out[f"{i}:{call}:{mode}"] = ["step not reached"]
                continue
            except H.Crash:
                pass
        finally:
            mp.undo()
        bad = check(root, op, pre, pre_head, inj.written_lines)
        if bad:
            out[f"{i}:{call}:{mode}"] = bad
    return out


def run_in_subprocess(op: str, tmp: Path) -> dict[str, list[str]]:
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    env["PYTHONPATH"] = os.pathsep.join([str(HERE), env.get("PYTHONPATH", "")])
    out: dict[str, list[str]] = {}
    for n, (i, call, mode) in enumerate(_cases(op, tmp)):
        root = tmp / f"s{n}" / "p"
        ctx = H.OPS[op][0](root)
        (root.parent / "ctx.json").write_text(json.dumps(ctx))
        pre = (root / "log.jsonl").read_bytes()
        pre_head = (root / "log.head").read_text().strip()
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                "import _verify_recheck2_crash as H; H.child_main()",
                str(root),
                op,
                str(i),
                mode,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode != 0:
            out[f"{i}:{call}:{mode}"] = [f"child exit {r.returncode}: {r.stderr[-300:]}"]
            continue
        written = json.loads(r.stderr.strip().splitlines()[-1])
        bad = check(root, op, pre, pre_head, written)
        if bad:
            out[f"{i}:{call}:{mode}"] = bad
    return out


SOUND_OPS = ["commit", "commit_approve", "approve", "log_event", "recover_roll", "recover_unterminated"]


def test_write_sequences_are_what_the_docs_describe(tmp_path):
    """Write-ahead order (expected from the docs): each event is appended before log.head
    moves and before the effect it describes."""
    assert _steps("commit", tmp_path / "a") == [
        "append_line", "atomic_write", "write_once", "append_line", "atomic_write", "atomic_write",
    ]  # fmt: skip
    assert _steps("approve", tmp_path / "b") == ["append_line", "atomic_write", "atomic_write"]
    assert _steps("reseal_extended", tmp_path / "c") == [
        "atomic_write", "atomic_write", "atomic_write", "append_line", "atomic_write",
    ]  # fmt: skip


@pytest.mark.parametrize("op", SOUND_OPS)
def test_crash_at_every_step_in_process(op, tmp_path):
    assert run_in_process(op, tmp_path) == {}


@pytest.mark.slow
@pytest.mark.parametrize("op", SOUND_OPS)
def test_crash_at_every_step_with_os_exit(op, tmp_path):
    assert run_in_subprocess(op, tmp_path) == {}


# --- defects --------------------------------------------------------------------------------
R6 = (
    "defect R6 (minor): repairs are not write-ahead. recover_log truncates a torn tail and "
    "reseal_log rewrites log.jsonl/log.head *before* appending the log_recovered / "
    "log_resealed event that records it (store.py:_recover_log, reseal_log). A crash in "
    "between leaves the repair unrecorded; for reseal the dropped events vanish from the "
    "chain (archive file unreferenced) and a retry can drop a further, valid line"
)


@pytest.mark.xfail(strict=True, reason=R6)
@pytest.mark.parametrize("op", ["recover_torn", "reseal_edited", "reseal_extended"])
def test_repairs_survive_a_crash_at_every_step(op, tmp_path):
    assert run_in_process(op, tmp_path) == {}


def test_repair_crash_windows_pinned(tmp_path):
    """Characterisation of R6: exactly which crash points lose the record (so that a fix,
    or any new window, shows up). Everything else about recovery and reseal holds."""
    got = {op: run_in_process(op, tmp_path / op) for op in ["recover_torn", "reseal_edited", "reseal_extended"]}
    assert got["recover_torn"] == {
        "0:truncate_file:after": ["E6 torn bytes removed without a log_recovered record"],
        "1:append_line:before": ["E6 torn bytes removed without a log_recovered record"],
        "1:append_line:torn": ["E6 torn bytes removed without a log_recovered record"],
    }
    # "2:atomic_write:before" is the same on-disk state as "1:atomic_write:after"
    windows = {
        "1:atomic_write:after",
        "2:atomic_write:before",
        "2:atomic_write:after",
        "3:append_line:before",
        "3:append_line:torn",
    }
    assert set(got["reseal_edited"]) == set(got["reseal_extended"]) == windows
    for op in ("reseal_edited", "reseal_extended"):
        for k in windows:  # the originally dropped events are referenced by no log_resealed
            assert any("without a log_resealed record" in m for m in got[op][k]), (op, k)
    # log rewritten but log.head not yet: the human's retry drops one more, valid line
    # (head_moved), after which project.json names a head no event moved to
    retry = got["reseal_edited"]["1:atomic_write:after"]
    assert "E5 reseal dropped a line the rule keeps: head_moved" in retry
    assert "E3 project.json head without head_moved" in retry


@pytest.mark.slow
def test_repair_crash_windows_with_os_exit_match_in_process(tmp_path):
    for op in ["recover_torn", "reseal_edited", "reseal_extended"]:
        assert set(run_in_subprocess(op, tmp_path / f"s-{op}")) == set(
            run_in_process(op, tmp_path / f"p-{op}")
        )


# --- concurrency during recovery -----------------------------------------------------------
def _open_and_commit(root: str, n: int, barrier: Any, q: Any) -> None:
    try:
        barrier.wait(30)
        p = Project.open(root)
        p.commit(H.named(f"w{n}"), author="bot", author_kind="ai_agent", message=str(n))
        q.put(("ok", n))
    except BaseException as e:
        q.put(("err", f"{type(e).__name__}: {e}"))


@pytest.mark.parametrize("setup", ["setup_unrolled", "setup_torn", "setup_unterminated"])
def test_concurrent_processes_recover_once_and_lose_nothing(setup, tmp_path):
    """Expected: 6 processes that open a crashed project at the same moment and each commit
    → exactly one log_recovered event, every pre-crash line and all 6 commits present, the
    log verifies."""
    root = tmp_path / "p"
    getattr(H, setup)(root)
    pre_lines = H.chained_prefix((root / "log.jsonl").read_bytes())
    ctx = multiprocessing.get_context("spawn")
    barrier, q = ctx.Barrier(6), ctx.Queue()
    procs = [ctx.Process(target=_open_and_commit, args=(str(root), n, barrier, q)) for n in range(6)]
    for p in procs:
        p.start()
    results = [q.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(60)
    assert sorted(results) == [("ok", n) for n in range(6)]
    p = Project.open(root)
    ev = list(p.events())
    assert sum(e["event"] == "log_recovered" for e in ev) == 1
    assert sum(e["event"] == "revision_created" for e in ev) == 7
    lines = H.complete_lines((root / "log.jsonl").read_bytes())
    assert all(x in lines for x in pre_lines)
    assert p.verify_log() == len(ev)


def test_durability_calls(tmp_path, monkeypatch):
    """Expected: every primitive the log path uses fsyncs the file, and a create/rename
    also fsyncs the directory (POSIX)."""
    import aeroforge.project.fsutil as fs

    synced: list[int] = []
    real_fsync = os.fsync

    def spy(fd: int) -> None:
        synced.append(fd)
        real_fsync(fd)

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(fs, "fsync_dir", lambda p: calls.append(("dir", Path(p).name)))
    monkeypatch.setattr(os, "fsync", spy)
    log = tmp_path / "log.jsonl"
    fs.append_line(log, "a")  # creates the file
    assert ("dir", tmp_path.name) in calls and len(synced) == 1
    fs.append_line(log, "b")
    assert len(synced) == 2  # existing file: data fsync, no directory fsync needed
    fs.atomic_write(tmp_path / "log.head", b"x")
    assert len(synced) == 3 and calls.count(("dir", tmp_path.name)) == 2
    fs.truncate_file(log, 2)
    assert len(synced) == 4 and log.read_bytes() == b"a\n"
