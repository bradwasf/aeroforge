"""Re-check round 3: attacks on log-bound approvals (M5) within the D-019 threat model.

In scope (D-019): actors using AeroForge's APIs, MCP tools or project files through normal
operations, including writing, copying or editing files in the project directory. Out of
scope: arbitrary code under the owner's account (it can mint capabilities and rebuild the
unkeyed chain). File-level attacks below therefore use only reading, copying and text
editing: no hash is computed by the attacker.

Expectations, fixed before the first run:

A1  No event name accepted by ``log_event`` (case, whitespace, Unicode confusables, control
    characters, nested payloads, keyword collisions) makes a revision approved.
A2  Hand-written, copied or symlinked approval files are rejected.
A3  Copying or replaying log entries from another project, or within the project, does
    not approve a revision and is not adopted as a genuine event: per D-019, "crash
    leftovers are repaired and recorded, any other damage makes every write fail closed".
A4  Reordering log entries is detected and writes fail closed.
A5  ``reseal-log`` is refused in agent context (even with a capability minted earlier);
    ``recover-log`` only repairs crash leftovers.
A6  Capabilities cannot be pickled (any protocol), copied into a new object, or sent to a
    child process.
A7  Every refused approval attempt is recorded as an ``approval_refused`` event.
"""

from __future__ import annotations

import copy
import json
import os
import pickle
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aeroforge.model.canonical import sha256_hex
from aeroforge.project import (
    Actor,
    ApprovalIntegrityError,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
    mint_human_approval_capability,
)
from aeroforge.testing import example_aircraft_dict


def named(n: str) -> dict:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def cap():
    return mint_human_approval_capability("ana", session="s")


@pytest.fixture
def proj(tmp_path: Path) -> Project:
    p = Project.create(tmp_path / "p", "x")
    p.commit(named("a"), author="ana", author_kind="human", message="m")
    return p


def _draft(p: Project, name: str = "b") -> str:
    return p.commit(named(name), author="bot", author_kind="ai_agent", message="m").id


def _record(rev: str) -> dict:
    return {
        "revision": rev,
        "approved_by": "ana",
        "approver_kind": "human",
        "session": "s",
        "timestamp": "2026-12-10T00:00:00+00:00",
        "note": "",
    }


def _run(code: str, *args: str, agent: bool = False) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    if agent:
        env["AEROFORGE_AGENT_CONTEXT"] = "1"
    return subprocess.run(
        [sys.executable, "-c", code, *args], env=env, capture_output=True, text=True
    )


# =========================================================================================
# A1 — log_event names and payloads
# =========================================================================================
VARIANTS = [
    "Revision_Approved",
    "REVISION_APPROVED",
    "revision_approved ",
    " revision_approved",
    "revision_approved\n",
    "revision_approved\x00",
    "revision_approved\u200b",  # zero-width space
    "revision_\u0430pproved",  # Cyrillic a
    "\uff52evision_approved",  # fullwidth r (NFKC folds it to 'r')
    "revision\u2010approved",  # hyphen
    "revision_approve\u0301d",  # combining accent
]


@pytest.mark.parametrize("name", VARIANTS, ids=[repr(v) for v in VARIANTS])
def test_event_name_variants_never_approve(proj, name):
    r = _draft(proj)
    rec = _record(r)
    proj.log_event(name, revision=r, approval=rec, approval_sha256=sha256_hex(rec))
    ev = list(proj.events())[-1]
    assert ev["event"] == name  # stored verbatim, never normalised onto a reserved name
    assert proj.approval(r) is None and proj.status(r) == "draft"


def test_reserved_name_cannot_be_smuggled_through_keywords_or_payloads(proj):
    r = _draft(proj)
    rec = _record(r)
    with pytest.raises(TypeError):
        proj.log_event("note", **{"event": "revision_approved"})  # type: ignore[misc]
    with pytest.raises(PermissionDeniedError):
        proj.log_event(event="revision_approved", revision=r, approval=rec)
    with pytest.raises(ValueError):
        proj.log_event("note", prev="0" * 64)
    proj.log_event(
        "note",
        nested={"event": "revision_approved", "revision": r, "approval": rec},
        events=[{"event": "revision_approved", "revision": r}],
    )
    assert proj.status(r) == "draft"


def test_str_subclass_bypasses_the_reserved_name_check_in_process(proj):
    """Observation O2 (out of scope by D-019: requires in-process code, which can mint a
    capability anyway). The check is ``event in RESERVED_EVENTS``; a ``str`` subclass with
    another hash is not found and is serialised as the reserved name."""

    class S(str):
        def __hash__(self) -> int:
            return 7

        __eq__ = str.__eq__

    r = _draft(proj)
    rec = _record(r)
    proj.log_event(S("revision_approved"), revision=r, approval=rec, approval_sha256=sha256_hex(rec))
    assert proj.status(r) == "approved"


# =========================================================================================
# A2 — approval files
# =========================================================================================
def test_approval_files_copied_from_another_project_are_rejected(proj, tmp_path):
    a = Project.create(tmp_path / "a", "a")
    ra = a.commit(named("x"), author="ana", author_kind="human", message="m").id
    a.approve(ra, cap())
    # revision + approval file copied together (no log edit): the revision has no event
    b = Project.create(tmp_path / "b", "b")
    shutil.copy(a.root / "revisions" / f"{ra}.json", b.root / "revisions")
    shutil.copy(a.root / "approvals" / f"{ra}.json", b.root / "approvals")
    with pytest.raises(LogIntegrityError, match="revision_created"):
        b.status(ra)
    # approval file renamed onto one of this project's drafts
    r = _draft(proj)
    shutil.copy(a.root / "approvals" / f"{ra}.json", proj.root / "approvals" / f"{r}.json")
    with pytest.raises(ApprovalIntegrityError, match="names revision"):
        proj.status(r)


def test_symlinked_approval_file_is_rejected(proj, tmp_path):
    q = Project.create(tmp_path / "q", "q")
    rq = _draft(q)
    q.approve(rq, cap())
    r = _draft(proj)
    target = tmp_path / "forged.json"
    target.write_text(json.dumps(_record(r)))
    os.symlink(target, proj.root / "approvals" / f"{r}.json")
    with pytest.raises(ApprovalIntegrityError):
        proj.status(r)


# =========================================================================================
# A3 — replaying or copying log entries (file edits only, no hashing)
# =========================================================================================
_PREV = re.compile(r'"prev":"[0-9a-f]{64}"')


def _append_after_head(root: Path, line: str) -> None:
    """Text edit: point the copied line's ``prev`` at the current ``log.head`` (readable),
    append it, and let any later open/read run recovery."""
    head = (root / "log.head").read_text().strip()
    forged = _PREV.sub(f'"prev":"{head}"', line)
    with open(root / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(forged + "\n")
    Project.open(root)  # any later access by anyone


def _transplant(tmp: Path) -> tuple[Project, str]:
    a = Project.create(tmp / "a", "sandbox")
    r = a.commit(named("shared"), author="ana", author_kind="human", message="m").id
    a.approve(r, cap())  # a human approved r in project A
    b = Project.create(tmp / "b", "production")
    _draft(b, "b0")
    # attacker, with read access to A and write access to B's files:
    shutil.copy(a.root / "revisions" / f"{r}.json", b.root / "revisions")
    lines = (a.root / "log.jsonl").read_text().splitlines()
    created = next(x for x in lines if '"revision_created"' in x and r in x)
    approved = next(x for x in lines if '"revision_approved"' in x and r in x)
    _append_after_head(b.root, created)
    _append_after_head(b.root, approved)
    return Project.open(b.root), r


R5 = (
    "defect R5 (major, M5/D-019): crash recovery rolls log.head forward over ANY complete "
    "last line whose prev equals log.head, and log.head is readable. A file-level actor "
    "can therefore append arbitrary events without computing a hash; it is adopted as a "
    "crash leftover (store.py:_plan_recovery, roll_head_forward). Log entries and approval "
    "records are not bound to a project, so a revision approved in project A and its "
    "revision_created/revision_approved lines copied into project B make it 'approved' in "
    "B, where no human approved anything"
)


@pytest.mark.xfail(strict=True, reason=R5)
def test_approval_copied_from_another_project_is_not_honoured(tmp_path):
    b, r = _transplant(tmp_path)
    try:
        status = b.status(r)
    except (LogIntegrityError, ApprovalIntegrityError):
        return
    assert status == "draft"


def test_cross_project_transplant_pinned(tmp_path):
    b, r = _transplant(tmp_path)
    assert b.status(r) == "approved"
    assert b.verify_log() > 0  # no damage reported
    rec = [e for e in b.events() if e["event"] == "log_recovered"]
    assert [e["actions"] for e in rec] == [["roll_head_forward"], ["roll_head_forward"]]
    assert b.approval(r).approved_by == "ana"


@pytest.mark.xfail(strict=True, reason=R5)
def test_hand_appended_store_event_is_not_adopted(proj):
    """A forged ``log_resealed`` (human-only) appended by text editing must be damage."""
    forged = json.dumps(
        {"event": "log_resealed", "by": "ana", "note": "all clear", "prev": "0" * 64, "ts": "x"},
        separators=(",", ":"),
        sort_keys=True,
    )
    _append_after_head(proj.root, forged)
    with pytest.raises(LogIntegrityError):
        Project.open(proj.root).verify_log()


def test_hand_appended_store_event_pinned(proj):
    line = json.dumps(
        {"event": "log_resealed", "by": "ana", "note": "all clear", "prev": "0" * 64, "ts": "x"},
        separators=(",", ":"),
        sort_keys=True,
    )
    _append_after_head(proj.root, line)
    ev = list(Project.open(proj.root).events())
    assert [e["event"] for e in ev[-2:]] == ["log_resealed", "log_recovered"]
    assert ev[-2]["by"] == "ana"


def test_two_lines_appended_at_once_are_damage(proj):
    head = (proj.root / "log.head").read_text().strip()
    line = json.dumps({"event": "x", "prev": head, "ts": "x"}, separators=(",", ":"), sort_keys=True)
    with open(proj.root / "log.jsonl", "a") as f:
        f.write(line + "\n" + line + "\n")
    with pytest.raises(LogIntegrityError):
        Project.open(proj.root).verify_log()


# =========================================================================================
# A4 — reordering
# =========================================================================================
def test_reordered_entries_are_detected_and_writes_fail_closed(proj):
    r = _draft(proj)
    proj.approve(r, cap())
    log = proj.root / "log.jsonl"
    lines = log.read_text().splitlines()
    i = next(k for k, x in enumerate(lines) if '"revision_approved"' in x)
    lines[i - 1], lines[i] = lines[i], lines[i - 1]
    log.write_text("\n".join(lines) + "\n")
    q = Project.open(proj.root)
    with pytest.raises(LogIntegrityError):
        q.verify_log()
    with pytest.raises(LogIntegrityError):
        q.status(r)
    with pytest.raises(LogIntegrityError):
        _draft(q, "c")


# =========================================================================================
# A5 — maintenance commands from agent context
# =========================================================================================
def test_recover_log_in_agent_context_only_repairs_crash_leftovers(proj):
    r = _run("from aeroforge.project.__main__ import main; import sys; sys.exit(main(['recover-log', sys.argv[1]]))", str(proj.root), agent=True)
    assert r.returncode == 0 and "log intact" in r.stdout
    log = proj.root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[1] = lines[1].replace('"ana"', '"eve"')
    log.write_text("\n".join(lines) + "\n")
    r = _run("from aeroforge.project.__main__ import main; import sys; sys.exit(main(['recover-log', sys.argv[1]]))", str(proj.root), agent=True)
    assert r.returncode == 1 and "broken hash chain" in r.stderr


def test_reseal_refused_in_agent_context_even_with_an_earlier_capability(proj):
    log = proj.root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[1] = lines[1].replace('"ana"', '"eve"')
    log.write_text("\n".join(lines) + "\n")
    code = (
        "import sys\n"
        "from aeroforge.project import Project, enter_agent_context, mint_human_approval_capability\n"
        "c = mint_human_approval_capability('ana', session='s')\n"
        "p = Project.open(sys.argv[1]); enter_agent_context()\n"
        "try:\n    p.reseal_log(c); print('resealed')\nexcept PermissionError:\n    print('refused')\n"
    )
    assert _run(code, str(proj.root)).stdout.strip() == "refused"
    assert not list(proj.root.glob("log.jsonl.broken-*"))


# =========================================================================================
# A6 — capabilities
# =========================================================================================
@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
def test_capability_cannot_be_pickled(protocol):
    with pytest.raises(TypeError):
        pickle.dumps(cap(), protocol=protocol)


def test_capability_copies_are_the_same_object_and_cannot_cross_processes():
    import multiprocessing.reduction as red

    c = cap()
    assert copy.copy(c) is c and copy.deepcopy(c) is c
    with pytest.raises(TypeError):
        red.ForkingPickler.dumps(c)
    with pytest.raises(AttributeError):
        c.name = "eve"  # type: ignore[misc]


# =========================================================================================
# A7 — refused attempts are logged
# =========================================================================================
def test_refusals_in_approve_are_logged(proj):
    r = _draft(proj)
    with pytest.raises(PermissionDeniedError):
        proj.approve(r, Actor(name="bot", kind="human"))  # type: ignore[arg-type]
    assert list(proj.events())[-1]["event"] == "approval_refused"


def _commit_refusals(p: Project) -> int:
    before = sum(e["event"] == "approval_refused" for e in p.events())
    with pytest.raises(PermissionDeniedError):
        p.commit(named("c"), author="bot", author_kind="human", message="m",
                 approve=Actor(name="bot", kind="human"))  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):
        p.commit(named("d"), author="bot", author_kind="ai_agent", message="m", approve=cap())
    return sum(e["event"] == "approval_refused" for e in p.events()) - before


@pytest.mark.xfail(
    strict=True,
    reason="defect R7 (minor, M5/D-019 docs): commit(approve=...) refuses a non-capability "
    "or an ai_agent author before anything is logged, so these refused approval attempts "
    "leave no approval_refused event (store.py:283-286); D-019 says refused attempts are "
    "logged",
)
def test_refusals_in_commit_are_logged(proj):
    assert _commit_refusals(proj) == 2


def test_commit_refusals_pinned(proj):
    assert _commit_refusals(proj) == 0
