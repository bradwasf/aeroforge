"""Round-4 re-check: the announced-hash recovery design against D-019's in-scope actor.

The owner accepted the design (``log.head`` announces each line's hash before the append;
recovery adopts only announced, chained, same-project lines consistent with the disk). D-019
is the contract. The actor edits, copies, renames and symlinks files and copies lines from
other projects, but never computes a hash. Every hash used below is *read* from a file
(``prev`` fields, ``log.head``), never computed by the attack.

Expectations, fixed in writing before the first run (also in the report, "Round-4 re-check"):

A   Every attack either makes reads raise (``LogIntegrityError``/``ApprovalIntegrityError``)
    and writes fail closed, and never reports an approval no human gave in *this* project, or
    it is one of the cases in D-019 "Known limits (m3)". Anything else is a defect.
L   The "Known limits (m3)" list is complete (every undetected attack is on it) and honest
    (every listed limit is really undetected, and the documented detections really happen).

A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report); each has a
passing ``…_pinned`` test asserting the current behaviour exactly.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from aeroforge.project import Project, mint_human_approval_capability
from aeroforge.project.store import ApprovalIntegrityError, LogIntegrityError
from aeroforge.testing import example_aircraft_dict


def named(n: str) -> dict[str, Any]:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def cap() -> Any:
    return mint_human_approval_capability("ana", session="r4-attack")


def outcome(root: Path, rev: str) -> str:
    """``detected`` if reads raise or a write fails closed; else the revision's status."""
    p = Project.open(root)
    try:
        p.verify_log()
        status = p.status(rev)
        p.log_event("probe_write")
    except (LogIntegrityError, ApprovalIntegrityError):
        return "detected"
    return status


def lines(root: Path) -> list[bytes]:
    return (root / "log.jsonl").read_bytes().splitlines(keepends=True)


def head(root: Path) -> str:
    return (root / "log.head").read_text()


def human_approved(root: Path, name: str = "r") -> str:
    p = Project.open(root)
    r = p.commit(named(name), author="bot", author_kind="ai_agent", message="m").id
    p.approve(r, cap())
    return r


# =========================================================================================
# R4-4: projects that share an id (a copied directory, or an edited id) accept each other's
# log lines and approvals
# =========================================================================================
def _duplicate_transplant(tmp_path: Path) -> tuple[str, str]:
    """Project B is a copy of A (``cp -r``, e.g. to try a variant). Later a human approves
    revision r in A. The actor appends A's new lines to B's log and copies A's ``log.head``
    and the revision file into B: copies only."""
    a, b = tmp_path / "A", tmp_path / "B"
    Project.create(a, "a").commit(named("a0"), author="ana", author_kind="human", message="m")
    shutil.copytree(a, b)
    n = len(lines(b))
    r = human_approved(a)
    with open(b / "log.jsonl", "ab") as f:
        f.writelines(lines(a)[n:])
    shutil.copy(a / "log.head", b / "log.head")
    shutil.copy(a / "revisions" / f"{r}.json", b / "revisions" / f"{r}.json")
    return outcome(b, r), Project(b).name


def _empty_project_id_edit(tmp_path: Path) -> tuple[str, str]:
    """Project B is a new, empty project. The actor text-edits B's ``project.json`` ``id``
    to A's (readable), and copies A's ``log.jsonl``, ``log.head`` and the revision file. B
    keeps its own name, creation time and head."""
    a, b = tmp_path / "A", tmp_path / "B"
    Project.create(a, "a")
    r = human_approved(a)
    Project.create(b, "b")
    doc = json.loads((b / "project.json").read_text())
    doc["id"] = json.loads((a / "project.json").read_text())["id"]
    (b / "project.json").write_text(json.dumps(doc, indent=2))
    for f in ("log.jsonl", "log.head"):
        shutil.copy(a / f, b / f)
    shutil.copy(a / "revisions" / f"{r}.json", b / "revisions" / f"{r}.json")
    return outcome(b, r), Project(b).name


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-4: a copied project shares "
    "its id; lines copied from the original verify and transplant its approvals",
)
def test_lines_copied_from_a_duplicated_project_are_not_adopted(tmp_path):
    assert _duplicate_transplant(tmp_path)[0] == "detected"


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-4: editing an empty project's "
    "id lets it carry another project's log and approvals under its own name",
)
def test_empty_project_cannot_take_another_projects_log_by_an_id_edit(tmp_path):
    assert _empty_project_id_edit(tmp_path)[0] == "detected"


def test_shared_id_transplants_pinned(tmp_path):
    assert _duplicate_transplant(tmp_path / "dup") == ("approved", "a")
    assert _empty_project_id_edit(tmp_path / "edit") == ("approved", "b")


# =========================================================================================
# R4-5: project.json head is never checked against the log
# =========================================================================================
def _head_edit(tmp_path: Path) -> tuple[str, bool, bool]:
    p = Project.create(tmp_path / "p", "p")
    r0 = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    p.commit(named("b"), author="ana", author_kind="human", message="m")
    pj = tmp_path / "p" / "project.json"
    doc = json.loads(pj.read_text())
    doc["head"] = r0  # a text edit: no head_moved event
    pj.write_text(json.dumps(doc, indent=2))
    p = Project.open(tmp_path / "p")
    try:
        p.verify_log()
        p.log_event("probe_write")
    except LogIntegrityError:
        return "detected", p.head == r0, False
    moved = [e for e in p.events() if e["event"] == "head_moved"]
    return "undetected", p.head == r0, moved[-1]["revision"] == r0


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-5: an edited project.json head "
    "moves the project head with no head_moved event and verify_log() passes",
)
def test_head_edited_in_project_json_is_detected(tmp_path):
    assert _head_edit(tmp_path)[0] == "detected"


def test_head_edit_pinned(tmp_path):
    # undetected and writable; the head is now r0; the last head_moved names the other one
    assert _head_edit(tmp_path) == ("undetected", True, False)


# =========================================================================================
# R4-7: a case-variant revision file name escapes the m3 cross-check on case-insensitive
# file systems (macOS default, Windows)
# =========================================================================================
def _case_insensitive(d: Path) -> bool:
    probe = d / "CaseProbe"
    probe.write_text("x")
    try:
        return (d / "caseprobe").exists()
    finally:
        probe.unlink()


def _case_variant(tmp_path: Path) -> tuple[str, str, bool]:
    p = Project.create(tmp_path / "p", "p")
    p.commit(named("a"), author="ana", author_kind="human", message="m")
    q = Project.create(tmp_path / "q", "q")
    rq = q.commit(named("foreign"), author="ana", author_kind="human", message="m").id
    shutil.copy(
        tmp_path / "q" / "revisions" / f"{rq}.json",
        tmp_path / "p" / "revisions" / f"{rq.upper()}.json",
    )
    p = Project.open(tmp_path / "p")
    try:
        p.verify_log()
        readable = p.model(rq).meta.name
        p.set_head(rq)  # through the API: logs head_moved, but no revision_created exists
        p.verify_log()
    except (LogIntegrityError, KeyError, RuntimeError):
        return "detected", "", False
    created = {e.get("revision") for e in p.events() if e["event"] == "revision_created"}
    return "undetected", readable, rq in created


CASE_INSENSITIVE = _case_insensitive(Path(__file__).parent)


@pytest.mark.xfail(
    CASE_INSENSITIVE,
    strict=True,
    raises=AssertionError,
    reason="R4-7: on a case-insensitive file system a revision file named in "
    "upper case is readable and can become the head, but the m3 check ignores it",
)
def test_revision_file_without_its_event_is_never_usable(tmp_path):
    assert _case_variant(tmp_path)[0] == "detected"


def test_case_variant_pinned(tmp_path):
    if CASE_INSENSITIVE:
        assert _case_variant(tmp_path) == ("undetected", "foreign", False)
    else:  # case-sensitive: the upper-case file is not found under the revision's id
        assert _case_variant(tmp_path)[0] == "detected"


# =========================================================================================
# Attacks that are detected or harmless (pass)
# =========================================================================================
def test_symlinked_log_of_another_project_is_detected(tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    Project.create(a, "a")
    r = human_approved(a)
    Project.create(b, "b")
    for f in ("log.jsonl", "log.head"):
        (b / f).unlink()
        os.symlink(a / f, b / f)
    os.symlink(a / "revisions" / f"{r}.json", b / "revisions" / f"{r}.json")
    assert outcome(b, r) == "detected"


def test_rewound_head_re_announcing_existing_lines_is_recorded_and_changes_nothing(tmp_path):
    """Hashes of existing lines are readable (``prev``), so the actor can rewind log.head and
    re-announce the last lines. Recovery re-adopts the same lines and records a
    ``log_recovered``; no line changes and no approval appears."""
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(named("a"), author="bot", author_kind="ai_agent", message="m").id
    p.log_event("x")
    p.log_event("y")
    before = lines(root)
    hs = [json.loads(x)["prev"] for x in before[1:]] + [head(root).split()[0]]
    (root / "log.head").write_text(" ".join(hs[-3:]) + "\n")
    p = Project.open(root)
    after = lines(root)
    assert after[: len(before)] == before
    assert [json.loads(x)["event"] for x in after[len(before) :]] == ["log_recovered"]
    assert outcome(root, r) == "draft"


def test_lines_from_a_reseal_archive_cannot_be_spliced_back(tmp_path):
    """After a reseal, the archive holds dropped lines of this project. Appending them after
    the log_resealed event, with log.head copied from the pre-reseal state, is damage."""
    root = tmp_path / "p"
    p = Project.create(root, "p")
    p.commit(named("a"), author="ana", author_kind="human", message="m")
    tip = head(root)
    p.log_event("note_a")
    r = human_approved(root)
    old_head = head(root)
    dropped = lines(root)[-4:]  # note_a, revision_created, head_moved, revision_approved
    (root / "log.head").write_text(tip)  # rewind: everything after tip is unannounced
    with pytest.raises(LogIntegrityError):
        Project.open(root).verify_log()
    ev = Project(root).reseal_log(cap())
    assert ev["dropped_lines"] == 4 and outcome(root, r) == "detected"  # approval file orphaned
    (root / "approvals" / f"{r}.json").unlink()
    assert outcome(root, r) == "draft"
    with open(root / "log.jsonl", "ab") as f:
        f.writelines(dropped)
    (root / "log.head").write_text(old_head)
    assert outcome(root, r) == "detected"


def test_blank_lines_are_ignored_without_changing_any_event(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    events = list(p.events())
    (root / "log.jsonl").write_bytes(
        (root / "log.jsonl").read_bytes().replace(b"\n", b"\n \t\n", 1)
    )
    assert list(Project.open(root).events()) == events
    assert outcome(root, r) == "draft"


def test_truncation_disguised_as_a_torn_tail_is_recorded(tmp_path):
    """Cutting the last line (an approval) to a fragment and rewinding log.head to its
    ``prev``: recovery removes the fragment as a torn append, but records its digest, and
    the approval is no longer reported (the safe direction)."""
    root = tmp_path / "p"
    Project.create(root, "p")
    r = human_approved(root)
    ls = lines(root)
    (root / "log.jsonl").write_bytes(b"".join(ls[:-1]) + ls[-1][:20])
    (root / "log.head").write_text(json.loads(ls[-1])["prev"] + "\n")
    p = Project.open(root)
    rec = [e for e in p.events() if e["event"] == "log_recovered"]
    assert rec and rec[-1]["actions"] == ["truncate_torn_tail"] and rec[-1]["torn_bytes"] == 20
    with pytest.raises(ApprovalIntegrityError):
        p.status(r)


def test_missing_log_head_is_damage(tmp_path):
    root = tmp_path / "p"
    Project.create(root, "p").log_event("x")
    (root / "log.head").unlink()
    with pytest.raises(LogIntegrityError):
        Project.open(root).verify_log()


# =========================================================================================
# L: the "Known limits (m3)" list is honest (each limit is real, each detection happens)
# =========================================================================================
def test_known_limit_dropping_trailing_events_with_a_head_rewrite(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    p.log_event("service_note")
    ls = lines(root)
    (root / "log.jsonl").write_bytes(b"".join(ls[:-1]))
    (root / "log.head").write_text(json.loads(ls[-1])["prev"] + "\n")
    assert outcome(root, r) == "draft"  # undetected, as listed
    # dropping a trailing revision_approved only invalidates the approval (safe direction)
    p.approve(r, cap())
    ls = lines(root)
    (root / "log.jsonl").write_bytes(b"".join(ls[:-1]))
    (root / "log.head").write_text(json.loads(ls[-1])["prev"] + "\n")
    assert outcome(root, r) == "detected"  # the approval file now has no entry
    (root / "approvals" / f"{r}.json").unlink()
    assert outcome(root, r) == "draft"


def test_documented_detection_truncation_that_removes_a_revision_event(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m", update_head=False).id
    ls = lines(root)
    assert json.loads(ls[-1])["event"] == "revision_created"
    (root / "log.jsonl").write_bytes(b"".join(ls[:-1]))
    (root / "log.head").write_text(json.loads(ls[-1])["prev"] + "\n")
    assert outcome(root, r) == "detected"


def test_known_limit_deleting_the_log_of_a_project_without_revisions(tmp_path):
    root = tmp_path / "p"
    Project.create(root, "p").log_event("x")
    (root / "log.jsonl").unlink()
    (root / "log.head").unlink()
    assert Project.open(root).verify_log() == 0  # undetected, as listed


def test_known_limit_rollback_to_an_older_copy(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(named("a"), author="bot", author_kind="ai_agent", message="m").id
    old = {f: (root / f).read_bytes() for f in ("log.jsonl", "log.head")}
    p.log_event("later")
    for f, b in old.items():
        (root / f).write_bytes(b)
    assert outcome(root, r) == "draft"  # undetected, as listed


def test_known_limit_deleted_files(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "p")
    r = p.commit(
        named("a"), author="bot", author_kind="ai_agent", message="m", update_head=False
    ).id
    p.approve(r, cap())
    (root / "approvals" / f"{r}.json").unlink()
    assert Project.open(root).status(r) == "approved"  # the log is authoritative
    Project.open(root).approve(r, cap())
    assert (root / "approvals" / f"{r}.json").exists()  # approve() restores the copy
    (root / "revisions" / f"{r}.json").unlink()
    assert Project.open(root).verify_log() > 0  # not reported by verify_log()
    with pytest.raises(KeyError):
        Project.open(root).model(r)  # reading it fails


def test_reseal_retry_after_a_crash_records_a_different_old_head(tmp_path, monkeypatch):
    """Docs check (graph.md/D-019: the announcement "keeps the old first token"): reseal
    announces with the *kept prefix's* tip as first token. When the chain is broken the two
    differ, so a reseal retried after a crash at that step records ``old_head`` = the kept
    tip, not the ``log.head`` value the human's first attempt saw. The kept prefix is the
    same (that is what the crash suite checks)."""
    import aeroforge.project.store as store_mod

    root = tmp_path / "p"
    p = Project.create(root, "p")
    p.commit(named("a"), author="ana", author_kind="human", message="m")
    p.log_event("note_a")
    p.log_event("note_b")
    ls = (root / "log.jsonl").read_text().splitlines()
    ls[-2] = ls[-2].replace('"note_a"', '"note_x"')
    (root / "log.jsonl").write_text("\n".join(ls) + "\n")
    original = head(root).split()[0]
    real = store_mod.atomic_write
    calls: list[str] = []

    class Crash(BaseException):
        pass

    def crash_after_announce(path, data):
        real(path, data)
        calls.append(Path(path).name)
        if len(calls) == 2:  # archive, then the announcement in log.head
            assert calls == [calls[0], "log.head"] and calls[0].startswith("log.jsonl.broken-")
            raise Crash

    monkeypatch.setattr(store_mod, "atomic_write", crash_after_announce)
    with pytest.raises(Crash):
        Project(root).reseal_log(cap())
    monkeypatch.setattr(store_mod, "atomic_write", real)
    ev = Project(root).reseal_log(cap())
    assert ev["old_head"] != original
    assert ev["old_head"] == json.loads(ls[-2])["prev"]  # the kept prefix's tip
