"""Regression tests for fix round 3 of PR #18 (project defects R5-R7 and O2 of the round-3
re-check).

Events and approval records are bound to the project; recovery adopts only lines announced
in ``log.head`` and consistent with the disk, never ``log_resealed`` (R5); reseal completes
after a crash (R6); refusals in ``commit`` are logged (R7); ``log_event`` refuses ``str``
subclasses (O2).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

from aeroforge.model.canonical import canonical_json
from aeroforge.project import (
    ApprovalIntegrityError,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
    mint_human_approval_capability,
)
from aeroforge.testing import example_aircraft_dict


# =========================================================================================
# project store: binding, announced recovery, reseal completion
# =========================================================================================
def named(n: str) -> dict:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def cap():
    return mint_human_approval_capability("ana", session="s")


def _sha(line: str) -> str:
    return hashlib.sha256(line.encode()).hexdigest()


_PREV = re.compile(r'"prev":"[0-9a-f]{64}"')
_PID = re.compile(r'"project":"[0-9a-f]{32}"')


def test_project_id_is_created_and_bound_to_events_and_approvals(tmp_path):
    p = Project.create(tmp_path / "p", "x")
    pid = json.loads((p.root / "project.json").read_text())["id"]
    assert re.fullmatch(r"[0-9a-f]{32}", pid) and p.project_id == pid
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    ap = p.approve(r, cap())
    assert ap.project == pid
    assert all(e["project"] == pid for e in p.events())
    with pytest.raises(ValueError, match="'project'"):
        p.log_event("note", project=pid)
    assert Project.create(tmp_path / "q", "x").project_id != pid


def test_transplant_with_text_edited_project_ids_is_still_refused(tmp_path):
    """The attacker of R5, now also replacing the project id by text editing: the lines are
    not announced in log.head (that needs SHA-256), so they are damage; the approval record
    cannot be re-bound without recomputing its hash either."""
    a = Project.create(tmp_path / "a", "a")
    r = a.commit(named("shared"), author="ana", author_kind="human", message="m").id
    a.approve(r, cap())
    b = Project.create(tmp_path / "b", "b")
    b.commit(named("b0"), author="bot", author_kind="ai_agent", message="m")
    shutil.copy(a.root / "revisions" / f"{r}.json", b.root / "revisions")
    lines = (a.root / "log.jsonl").read_text().splitlines()
    created = next(x for x in lines if '"revision_created"' in x and r in x)
    head = (b.root / "log.head").read_text().split()[0]
    forged = _PID.sub(f'"project":"{b.project_id}"', _PREV.sub(f'"prev":"{head}"', created))
    with open(b.root / "log.jsonl", "a", newline="") as f:
        f.write(forged + "\n")
    q = Project.open(b.root)
    with pytest.raises(LogIntegrityError, match=r"log\.head"):
        q.verify_log()
    with pytest.raises(LogIntegrityError):
        q.commit(named("c"), author="bot", author_kind="ai_agent", message="m")
    # the approval copy alone, project id edited: its hash no longer matches anything
    c = Project.create(tmp_path / "c", "c")
    text = (a.root / "approvals" / f"{r}.json").read_text()
    d = c.commit(named("d"), author="bot", author_kind="ai_agent", message="m").id
    (c.root / "approvals" / f"{d}.json").write_text(
        text.replace(r, d).replace(a.project_id, c.project_id), newline=""
    )
    with pytest.raises(ApprovalIntegrityError):
        c.status(d)


def _announce_and_append(root: Path, obj: dict) -> str:
    """Play the store up to a crash after the append (computes hashes: the store's role)."""
    lines = (root / "log.jsonl").read_text().splitlines()
    tip = _sha(lines[-1])
    line = canonical_json(
        {**obj, "project": json.loads((root / "project.json").read_text())["id"], "prev": tip}
    )
    (root / "log.head").write_text(f"{tip} {_sha(line)}\n", newline="")
    with open(root / "log.jsonl", "a", newline="") as f:
        f.write(line + "\n")
    return line


def test_announced_line_inconsistent_with_the_disk_is_not_adopted(tmp_path):
    p = Project.create(tmp_path / "p", "x")
    r = p.commit(named("a"), author="bot", author_kind="ai_agent", message="m").id
    rec = {
        "project": "f" * 32,  # another project's record
        "revision": r,
        "approved_by": "ana",
        "approver_kind": "human",
        "session": "s",
        "timestamp": "t",
        "note": "",
    }
    from aeroforge.model.canonical import sha256_hex

    _announce_and_append(
        p.root,
        {"ts": "t", "event": "revision_approved", "revision": r, "approval": rec,
         "approval_sha256": sha256_hex(rec)},
    )  # fmt: skip
    with pytest.raises(LogIntegrityError, match="not adopted"):
        Project.open(p.root).verify_log()


def test_announced_consistent_line_is_adopted(tmp_path):
    p = Project.create(tmp_path / "p", "x")
    p.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    line = _announce_and_append(p.root, {"ts": "t", "event": "service_note"})
    q = Project.open(p.root)
    ev = list(q.events())
    assert canonical_json({k: v for k, v in ev[-2].items()}) == line
    assert ev[-1]["event"] == "log_recovered" and ev[-1]["actions"] == ["roll_head_forward"]


def test_log_resealed_is_never_adopted_by_recovery_but_reseal_completes_it(tmp_path, monkeypatch):
    import aeroforge.project.store as store_mod

    p = Project.create(tmp_path / "p", "x")
    p.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    p.log_event("note_a")
    log = p.root / "log.jsonl"
    log.write_text(log.read_text().replace('"note_a"', '"note_x"'), newline="")  # damage
    real = store_mod.atomic_write
    seen = []

    def crash_on_last_head(path, data):
        seen.append(Path(path).name)
        if seen.count("log.head") == 2:  # the final head move of reseal
            raise RuntimeError("crash")
        return real(path, data)

    monkeypatch.setattr(store_mod, "atomic_write", crash_on_last_head)
    with pytest.raises(RuntimeError):
        p.reseal_log(cap(), note="first")
    monkeypatch.undo()
    q = Project.open(p.root)
    with pytest.raises(LogIntegrityError, match="log_resealed"):
        q.verify_log()
    archives = list(p.root.glob("log.jsonl.broken-*"))
    ev = q.reseal_log(cap(), note="retry")
    assert ev["event"] == "log_resealed" and ev["note"] == "first"  # completed, not redone
    assert list(p.root.glob("log.jsonl.broken-*")) == archives
    assert q.verify_log() == ev["kept_events"] + 1


def test_project_without_an_id_fails_closed(tmp_path):
    p = Project.create(tmp_path / "p", "x")
    doc = json.loads((p.root / "project.json").read_text())
    del doc["id"]
    (p.root / "project.json").write_text(json.dumps(doc), newline="")
    q = Project.open(p.root)
    with pytest.raises(LogIntegrityError, match="project id"):
        q.verify_log()


def test_log_event_rejects_str_subclasses_and_reserved_names(tmp_path):
    p = Project.create(tmp_path / "p", "x")

    class S(str):
        pass

    with pytest.raises(TypeError):
        p.log_event(S("note"))
    with pytest.raises(PermissionDeniedError):
        p.log_event("revision_approved")
    p.log_event("note")
    assert list(p.events())[-1]["event"] == "note"


def test_commit_refusals_record_the_reason(tmp_path):
    p = Project.create(tmp_path / "p", "x")
    with pytest.raises(PermissionDeniedError):
        p.commit(named("a"), author="bot", author_kind="ai_agent", message="m", approve=cap())
    e = list(p.events())[-1]
    assert e["event"] == "approval_refused" and e["revision"] is None
    assert "ai_agent" in e["reason"]
