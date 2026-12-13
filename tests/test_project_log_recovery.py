"""Crash consistency of the hash-chained project log, log-bound approvals and the
log maintenance commands.

Crashes are simulated by making one step of a write sequence raise (monkeypatching the
file primitives the store calls) and then re-opening the project as a new process would.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import aeroforge.project.store as store_mod
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.project import (
    ApprovalIntegrityError,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
    mint_human_approval_capability,
)
from aeroforge.project.__main__ import main as cli
from aeroforge.testing import example_aircraft_dict


class Crash(Exception):
    """Stands in for the process dying at this point."""


def named(n: str) -> dict:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


@pytest.fixture
def proj(tmp_path: Path) -> Project:
    p = Project.create(tmp_path / "p", "x")
    p.commit(named("a"), author="ana", author_kind="human", message="m")
    return p


def _reopen(p: Project) -> Project:
    return Project.open(p.root)


def _log_bytes(p: Project) -> bytes:
    return (p.root / "log.jsonl").read_bytes()


def _events(p: Project) -> list[str]:
    return [e["event"] for e in p.events()]


def _commit_after(p: Project, name: str = "after") -> None:
    p.commit(named(name), author="bot", author_kind="ai_agent", message="m")


# --- crash at each step of one log write ------------------------------------------------
def test_crash_before_append_changes_nothing(proj, monkeypatch):
    before = _log_bytes(proj)

    def die(path, line):
        raise Crash

    monkeypatch.setattr(store_mod, "append_line", die)
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.undo()
    assert _log_bytes(proj) == before
    q = _reopen(proj)
    _commit_after(q)
    assert q.verify_log() == 5


@pytest.mark.parametrize("fraction", [0.0, 0.3, 0.9])
def test_torn_append_is_truncated_and_recorded(proj, monkeypatch, fraction):
    real = store_mod.append_line

    def torn(path, line):
        data = line.encode()[: max(1, int(len(line) * fraction))]
        with open(path, "ab") as f:
            f.write(data)
        raise Crash

    monkeypatch.setattr(store_mod, "append_line", torn)
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.setattr(store_mod, "append_line", real)
    assert not _log_bytes(proj).endswith(b"\n")
    q = _reopen(proj)  # open runs recovery
    ev = list(q.events())
    assert ev[-1]["event"] == "log_recovered"
    assert ev[-1]["actions"] == ["truncate_torn_tail"]
    assert ev[-1]["torn_bytes"] >= 1
    _commit_after(q)
    assert q.verify_log() == len(ev) + 2


def test_unterminated_but_complete_line_is_completed_not_dropped(proj, monkeypatch):
    def no_newline(path, line):
        with open(path, "ab") as f:
            f.write(line.encode())
        raise Crash

    monkeypatch.setattr(store_mod, "append_line", no_newline)
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.undo()
    q = _reopen(proj)
    names = _events(q)
    # the revision_created event was complete: it is kept, head rolled forward
    assert names[-2:] == ["revision_created", "log_recovered"]
    assert list(q.events())[-1]["actions"] == ["complete_unterminated_line", "roll_head_forward"]


def _crash_on_head_write(monkeypatch):
    """Crash at the ``log.head`` update that follows an append (the store first announces
    the line in ``log.head``, then appends it, then moves ``log.head`` to it)."""
    real_write, real_append = store_mod.atomic_write, store_mod.append_line
    appended = []

    def append(path, line):
        real_append(path, line)
        appended.append(line)

    def guarded(path, data):
        if Path(path).name == "log.head" and appended:
            raise Crash
        return real_write(path, data)

    monkeypatch.setattr(store_mod, "append_line", append)
    monkeypatch.setattr(store_mod, "atomic_write", guarded)


def test_crash_between_append_and_head_rolls_head_forward(proj, monkeypatch):
    """The reported defect: the chain used to fork here and stay broken forever."""
    _crash_on_head_write(monkeypatch)
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.undo()
    q = _reopen(proj)
    ev = list(q.events())
    assert [e["event"] for e in ev[-2:]] == ["revision_created", "log_recovered"]
    assert ev[-1]["actions"] == ["roll_head_forward"]
    _commit_after(q, "again")
    assert q.verify_log() == len(ev) + 2


def test_crash_between_append_and_head_is_recovered_by_the_next_writer(proj, monkeypatch):
    """No explicit open: the next write itself recovers before appending."""
    _crash_on_head_write(monkeypatch)
    with pytest.raises(Crash):
        proj.log_event("service_note")
    monkeypatch.undo()
    _commit_after(proj)
    assert _events(proj)[-4:] == ["service_note", "log_recovered", "revision_created", "head_moved"]


def test_crash_after_event_before_revision_file(proj, monkeypatch):
    """Write-ahead: an event may describe an effect a crash prevented, never the reverse."""
    real = store_mod.write_once

    def die(path, data):
        raise Crash

    monkeypatch.setattr(store_mod, "write_once", die)
    head = proj.head
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.setattr(store_mod, "write_once", real)
    q = _reopen(proj)
    assert q.verify_log() == 4 and q.head == head and len(q.revisions()) == 1
    _commit_after(q, "again")
    assert len(q.revisions()) == 2


def test_crash_after_head_event_before_project_json(proj, monkeypatch):
    real = store_mod.atomic_write
    head = proj.head

    def guarded(path, data):
        if Path(path).name == "project.json":
            raise Crash
        return real(path, data)

    monkeypatch.setattr(store_mod, "atomic_write", guarded)
    with pytest.raises(Crash):
        _commit_after(proj)
    monkeypatch.undo()
    q = _reopen(proj)
    # write-ahead, effect inside the announcement window (fix round 4, R4-5): the event is
    # logged, log.head still announces it, so recovery adopts it and completes the head move,
    # recording that in a log_recovered event
    moved = [e for e in q.events() if e["event"] == "head_moved"][-1]
    assert moved["previous"] == head and q.head == moved["revision"] != head
    rec = list(q.events())[-1]
    assert rec["event"] == "log_recovered" and "complete_head_move" in rec["actions"]
    assert (rec["head"], rec["previous"]) == (moved["revision"], head)
    _commit_after(q, "again")
    assert q.verify_log() == 8


def test_crash_after_approval_event_before_record_file(proj, monkeypatch):
    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    real = store_mod.atomic_write

    def guarded(path, data):
        if Path(path).parent.name == "approvals":
            raise Crash
        return real(path, data)

    monkeypatch.setattr(store_mod, "atomic_write", guarded)
    cap = mint_human_approval_capability("ana", session="s")
    with pytest.raises(Crash):
        proj.approve(r, cap)
    monkeypatch.undo()
    q = _reopen(proj)
    assert not (q.root / "approvals" / f"{r}.json").exists()
    assert q.status(r) == "approved"  # the log entry is authoritative
    ap = q.approve(r, cap)  # idempotent; restores the readable copy
    assert ap.approved_by == "ana"
    assert (q.root / "approvals" / f"{r}.json").exists()
    assert _events(q).count("revision_approved") == 1


# --- fail closed ---------------------------------------------------------------------------
def _tamper_middle(p: Project) -> None:
    f = p.root / "log.jsonl"
    f.write_text(f.read_text().replace('"author":"ana"', '"author":"eve"', 1), newline="")


def test_writes_fail_closed_on_a_damaged_log(proj):
    _tamper_middle(proj)
    before = {q.name for q in (proj.root / "revisions").iterdir()}
    log_before, pj_before = _log_bytes(proj), (proj.root / "project.json").read_bytes()
    with pytest.raises(LogIntegrityError, match="reseal-log"):
        _commit_after(proj)
    with pytest.raises(LogIntegrityError):
        proj.log_event("x")
    assert {q.name for q in (proj.root / "revisions").iterdir()} == before
    assert _log_bytes(proj) == log_before
    assert (proj.root / "project.json").read_bytes() == pj_before
    with pytest.raises(LogIntegrityError):
        list(proj.events())


def test_unterminated_line_that_does_not_chain_is_not_truncated(proj):
    f = proj.root / "log.jsonl"
    bogus = canonical_json({"event": "x", "prev": "1" * 64})
    with open(f, "ab") as fh:
        fh.write(bogus.encode())
    before = f.read_bytes()
    with pytest.raises(LogIntegrityError, match="does not chain"):
        proj.verify_log()
    assert f.read_bytes() == before


def test_head_ahead_of_log_is_damage_not_a_crash(proj):
    lines = _log_bytes(proj).decode().splitlines()
    (proj.root / "log.jsonl").write_text("\n".join(lines[:-1]) + "\n", newline="")
    with pytest.raises(LogIntegrityError, match=r"log\.head"):
        _reopen(proj).verify_log()


def test_reserved_events_cannot_be_forged_through_log_event(proj):
    for name in ("revision_approved", "revision_created", "log_recovered", "log_resealed"):
        with pytest.raises(PermissionDeniedError):
            proj.log_event(name, revision="0" * 64)
    with pytest.raises(ValueError):
        proj.log_event("note", prev="0" * 64)


# --- reseal --------------------------------------------------------------------------------
def test_reseal_keeps_verified_prefix_and_reenables_writes(proj):
    cap = mint_human_approval_capability("ana", session="s")
    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    proj.approve(r, cap)
    f = proj.root / "log.jsonl"
    f.write_text(f.read_text().replace('"event":"revision_approved"', '"event":"approval_x"'), newline="")
    with pytest.raises(LogIntegrityError):
        proj.status(r)
    with pytest.raises(PermissionDeniedError):
        proj.reseal_log(object())  # type: ignore[arg-type]
    ev = proj.reseal_log(cap, note="test")
    # the edited line was the last one: nothing vouches for it, so it is dropped
    assert (ev["first_bad_line"], ev["kept_events"], ev["dropped_lines"]) == (None, 5, 1)
    assert (proj.root / ev["archived_log"]).exists()
    assert proj.verify_log() == 6
    # the approval was after the break: its file is now unconfirmed, so rejected
    with pytest.raises(ApprovalIntegrityError):
        proj.status(r)
    proj.approve(r, cap)  # a human re-approves; the unverified copy is replaced
    assert proj.status(r) == "approved"
    assert list(proj.events())[-1]["replaced_unverified_record"] is True
    _commit_after(proj)


def test_reseal_adopts_revisions_of_a_truncated_log(proj):
    _commit_after(proj)
    (proj.root / "log.jsonl").unlink()
    (proj.root / "log.head").unlink()
    with pytest.raises(LogIntegrityError, match="revision_created"):
        proj.verify_log()
    ev = proj.reseal_log(mint_human_approval_capability("ana", session="s"))
    assert len(ev["adopted_revisions"]) == 2 and ev["kept_events"] == 0
    assert proj.verify_log() == 1
    _commit_after(proj, "again")


def test_cli_verify_recover_and_reseal(proj, capsys):
    assert cli(["verify-log", str(proj.root)]) == 0
    assert "log intact: 3 events" in capsys.readouterr().out
    _tamper_middle(proj)
    assert cli(["verify-log", str(proj.root)]) == 1
    assert "reseal-log" in capsys.readouterr().err
    assert cli(["reseal-log", str(proj.root)]) == 2  # needs --yes
    assert cli(["reseal-log", str(proj.root), "--yes", "--note", "inspected"]) == 0
    ev = json.loads(capsys.readouterr().out)
    # line 2 was edited, so line 3's link breaks: lines 2 and 3 are dropped, 1 is kept
    assert (ev["first_bad_line"], ev["kept_events"], ev["dropped_lines"]) == (3, 1, 2)
    assert ev["adopted_revisions"] == [proj.head]
    with pytest.raises(ValueError, match="intact"):
        proj.reseal_log(mint_human_approval_capability("ana", session="s"))
    assert cli(["recover-log", str(proj.root)]) == 0
    assert cli(["verify-log", str(proj.root)]) == 0


def test_cli_reseal_is_refused_in_agent_context(proj):
    _tamper_middle(proj)
    env = {**os.environ, "AEROFORGE_AGENT_CONTEXT": "1"}
    r = subprocess.run(
        [sys.executable, "-m", "aeroforge.project", "reseal-log", str(proj.root), "--yes"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1 and "agent context" in r.stderr


@pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs POSIX permissions, non-root"
)
def test_read_only_access_verifies_without_repairing(proj, monkeypatch):
    _crash_on_head_write(monkeypatch)
    with pytest.raises(Crash):
        proj.log_event("pending")
    monkeypatch.undo()
    before = _log_bytes(proj), (proj.root / "log.head").read_bytes()
    lock = proj.root / ".lock"
    os.chmod(lock, 0o444)
    try:
        assert proj.verify_log() == 4  # the pending (complete) entry is valid
        assert (_log_bytes(proj), (proj.root / "log.head").read_bytes()) == before
    finally:
        os.chmod(lock, 0o644)


# --- approvals bound to the log (M5) ------------------------------------------------------
def _approval_doc(rev: str, **kw) -> dict:
    return {
        "revision": rev,
        "approved_by": "eve",
        "approver_kind": "human",
        "session": "s",
        "timestamp": "2026-12-10T00:00:00+00:00",
        "note": "",
        **kw,
    }


def test_hand_written_approval_is_rejected_with_a_clear_error(proj):
    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    (proj.root / "approvals" / f"{r}.json").write_text(canonical_json(_approval_doc(r)), newline="")
    with pytest.raises(ApprovalIntegrityError, match=r"not written by Project\.approve"):
        proj.status(r)
    assert isinstance(ApprovalIntegrityError("x"), RuntimeError)


def test_edited_approval_record_is_rejected(proj):
    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    proj.approve(r, mint_human_approval_capability("ana", session="s"))
    f = proj.root / "approvals" / f"{r}.json"
    f.write_text(f.read_text().replace('"ana"', '"eve"'), newline="")
    with pytest.raises(ApprovalIntegrityError, match="does not match"):
        proj.status(r)


def test_legacy_approval_entries_still_verify(proj):
    """Old projects logged only ``approval_sha256``; the record file must match it."""
    r = proj.commit(named("b"), author="h", author_kind="human", message="m").id
    doc = _approval_doc(r, project=proj.project_id)
    with proj._lock():
        proj._log("revision_approved", revision=r, approval_sha256=sha256_hex(doc))
    f = proj.root / "approvals" / f"{r}.json"
    f.write_text(canonical_json(doc), newline="")
    assert proj.status(r) == "approved"
    f.write_text(canonical_json({**doc, "note": "edited"}), newline="")
    with pytest.raises(ApprovalIntegrityError):
        proj.status(r)
    f.unlink()
    with pytest.raises(ApprovalIntegrityError, match="missing"):
        proj.status(r)


def test_refused_approvals_are_recorded(proj):
    from aeroforge.project import Actor

    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    with pytest.raises(PermissionDeniedError):
        proj.approve(r, Actor(name="bot", kind="human"))  # type: ignore[arg-type]
    e = list(proj.events())[-1]
    assert (e["event"], e["revision"], e["reason"]) == (
        "approval_refused",
        r,
        "no HumanApprovalCapability",
    )
    code = (
        "import sys\n"
        "from aeroforge.project import Project, enter_agent_context\n"
        "from aeroforge.project.authority import HumanApprovalCapability as H\n"
        "p = Project.open(sys.argv[1]); enter_agent_context()\n"
        "c = object.__new__(H)\n"
        "try:\n    p.approve(sys.argv[2], c)\nexcept PermissionError:\n    print('refused')\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    out = subprocess.run(
        [sys.executable, "-c", code, str(proj.root), r],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "refused"
    e = list(proj.events())[-1]
    assert (e["event"], e["reason"]) == ("approval_refused", "agent context")
    assert proj.status(r) == "draft"


def test_approval_event_carries_the_full_record(proj):
    r = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    ap = proj.approve(r, mint_human_approval_capability("ana", session="s"), note="ok")
    e = [x for x in proj.events() if x["event"] == "revision_approved"][-1]
    assert e["approval"] == ap.model_dump()
    assert e["approval_sha256"] == sha256_hex(ap.model_dump())
    on_disk = json.loads((proj.root / "approvals" / f"{r}.json").read_text())
    assert on_disk == ap.model_dump()


def test_verified_state_cross_checks_revisions_under_the_lock(proj, monkeypatch):
    """The m3 cross-check (every revision file has its revision_created event) compares the
    log entries with a listing of revisions/, so both must come from one instant: a writer
    that commits right after the reader releases the project lock must not make a healthy
    project read as truncated. Found by the parallel gate (verify_web_store_merge.py's live
    races): the check ran after the lock was released."""
    import contextlib

    reader = _reopen(proj)
    real_lock = reader._lock
    committed = []

    class LockThenWriter:
        cross_process = real_lock.cross_process

        @contextlib.contextmanager
        def __call__(self):
            with real_lock():
                yield
            if not committed:  # the lock is free: another writer commits now
                committed.append(_reopen(proj).commit(named("b"), author="bo",
                                                      author_kind="human", message="m"))

    monkeypatch.setattr(reader, "_lock", LockThenWriter())
    monkeypatch.setattr(reader, "_consistent_snapshot", lambda: None)  # take the locked path
    st = reader._verified_state()
    assert committed, "the writer ran after the lock was released"
    assert len(st.entries) < len(_reopen(proj)._verified_state().entries)  # it read before it
