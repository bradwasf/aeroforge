"""Independent verification: revision store integrity, CAS head updates (multi-process),
atomic writes, path traversal, the approval permission boundary, and log integrity."""

from __future__ import annotations

import json
import multiprocessing
import os
import shutil
from pathlib import Path

import _verify_graph_nodes as V
import pytest

from aeroforge.model.canonical import sha256_hex
from aeroforge.project import (
    Actor,
    HeadConflictError,
    LogIntegrityError,
    PermissionDeniedError,
    Project,
    ResultStore,
    RevisionNotFoundError,
    fsutil,
    mint_human_approval_capability,
)
from aeroforge.testing import example_aircraft_dict


def named(name: str) -> dict:
    d = example_aircraft_dict()
    d["meta"]["name"] = name
    return d


@pytest.fixture
def proj(tmp_path: Path) -> Project:
    return Project.create(tmp_path / "p", "verify")


# --- content addressing and tamper detection -------------------------------------------
def test_revision_id_is_hash_of_stored_document(proj: Project):
    r = proj.commit(named("a"), author="h", author_kind="human", message="m")
    raw = (proj.root / "revisions" / f"{r.id}.json").read_bytes()
    assert sha256_hex(json.loads(raw)) == r.id
    doc = json.loads(raw)
    assert doc["revision"]["model_hash"] == sha256_hex(doc["model"])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["model"]["meta"].__setitem__("name", "evil"),
        lambda d: d["revision"].__setitem__("author_kind", "human"),
        lambda d: d["revision"].__setitem__("parent", None),
        lambda d: d["model"]["mass"]["items"]["pilot"].__setitem__("mass", 80.00000000000001),
    ],
)
def test_any_content_tampering_detected(proj: Project, mutate):
    proj.commit(named("base"), author="h", author_kind="human", message="m")
    r = proj.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    f = proj.root / "revisions" / f"{r.id}.json"
    d = json.loads(f.read_bytes())
    mutate(d)
    f.write_text(json.dumps(d))
    for call in (proj.revision, proj.model, proj.model_dict):
        with pytest.raises(RuntimeError, match="integrity"):
            call(r.id)


def test_renamed_revision_file_detected(proj: Project):
    a = proj.commit(named("a"), author="h", author_kind="human", message="m")
    fake = "0" * 64
    shutil.copy(proj.root / "revisions" / f"{a.id}.json", proj.root / "revisions" / f"{fake}.json")
    with pytest.raises(RuntimeError, match="integrity"):
        proj.revision(fake)


# --- path traversal --------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad", ["../project", "../../etc/passwd", "/abs", "A" * 64, "0" * 63, "0" * 64 + "/..", ""]
)
def test_revision_ids_cannot_escape(proj: Project, bad):
    for call in (proj.revision, proj.model, proj.status, proj.approval):
        with pytest.raises(RevisionNotFoundError):
            call(bad)
    with pytest.raises(RevisionNotFoundError):
        proj.approve(bad, Actor(name="h", kind="human"))
    with pytest.raises(RevisionNotFoundError):
        proj.commit(named("x"), author="h", author_kind="human", message="m", parent=bad)


@pytest.mark.parametrize("bad", ["../x", "..", "a/b", "/x", "", ".hidden", "a\\b", "a\x00"])
def test_result_store_keys_and_refs_cannot_escape(tmp_path: Path, bad):
    rs = ResultStore(tmp_path / "results")
    with pytest.raises(ValueError):
        rs.get(bad)
    with pytest.raises(ValueError):
        rs.put_failure(bad, {})
    with pytest.raises(ValueError):
        rs.set_ref(bad, {})
    assert not any(p for p in tmp_path.rglob("*") if p.is_file())


# --- approval permission boundary ------------------------------------------------------
def test_ai_agent_cannot_approve_through_api(proj: Project):
    r = proj.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    with pytest.raises(PermissionDeniedError):
        proj.approve(r.id, Actor(name="bot", kind="ai_agent"))
    with pytest.raises(PermissionDeniedError):
        proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m", approve=True)
    with pytest.raises(ValueError):
        Actor(name="bot", kind="admin")  # type: ignore[arg-type]
    assert proj.status(r.id) == "draft"
    assert not any((proj.root / "approvals").iterdir())


def test_actor_kind_is_self_asserted_trust_boundary(proj: Project):
    """Finding M5 (fixed): a self-asserted Actor(kind='human') no longer approves. Approval
    needs a HumanApprovalCapability that cannot be constructed, pickled or minted in agent
    context; the record stores the approver's identity, kind and session."""
    r = proj.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    with pytest.raises(PermissionDeniedError):
        proj.approve(r.id, Actor(name="bot", kind="human"))  # type: ignore[arg-type]
    from aeroforge.project import HumanApprovalCapability

    with pytest.raises(TypeError):
        HumanApprovalCapability(name="bot", session="s")
    assert proj.status(r.id) == "draft"
    cap = mint_human_approval_capability("ana", session="local-ui-1")
    ap = proj.approve(r.id, cap)
    assert (ap.approved_by, ap.approver_kind, ap.session) == ("ana", "human", "local-ui-1")
    assert proj.status(r.id) == "approved"
    # an agent-hosting process cannot mint (checked in a fresh interpreter)
    import subprocess
    import sys

    code = (
        "from aeroforge.project import enter_agent_context, mint_human_approval_capability\n"
        "enter_agent_context()\n"
        "try:\n    mint_human_approval_capability('x', session='y')\n"
        "except PermissionError:\n    print('refused')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "refused"


def test_approval_record_bound_to_its_revision(proj: Project):
    """Regression (fixed in this branch, store.py ``approval``): an approval file copied
    onto another revision's name used to make that revision 'approved'."""
    a = proj.commit(
        named("a"),
        author="h",
        author_kind="human",
        message="m",
        approve=mint_human_approval_capability("h", session="s"),
    )
    b = proj.commit(named("b"), author="bot", author_kind="ai_agent", message="m")
    shutil.copy(proj.root / "approvals" / f"{a.id}.json", proj.root / "approvals" / f"{b.id}.json")
    with pytest.raises(RuntimeError, match="integrity"):
        proj.status(b.id)


# --- compare-and-swap head updates -----------------------------------------------------
def test_stale_parent_conflicts_in_process(proj: Project):
    base = proj.commit(named("base"), author="h", author_kind="human", message="m")
    proj.commit(named("x"), author="h", author_kind="human", message="m", parent=base.id)
    with pytest.raises(HeadConflictError):
        proj.commit(named("y"), author="h", author_kind="human", message="m", parent=base.id)
    with pytest.raises(HeadConflictError):
        proj.set_head(base.id, expected=base.id)


def _spawn(target, args_list):
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    barrier = ctx.Barrier(len(args_list))
    procs = [ctx.Process(target=target, args=(*a, barrier, q)) for a in args_list]
    for p in procs:
        p.start()
    out = [q.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(30)
    return out


def test_cas_race_across_processes(proj: Project):
    """8 processes commit concurrently with the same explicit parent: exactly one wins."""
    base = proj.commit(named("base"), author="h", author_kind="human", message="m")
    res = _spawn(V.cas_commit_worker, [(str(proj.root), base.id, i) for i in range(8)])
    errors = [r for r in res if r[0] == "error"]
    assert not errors, errors
    wins = [r for r in res if r[0] == "ok"]
    assert len(wins) == 1, res
    assert proj.head == wins[0][2]
    assert proj.revision(proj.head).parent == base.id


def test_concurrent_head_commits_form_a_linear_chain(proj: Project):
    """4 processes × 5 commits with parent='head': no lost update, a single linear history
    containing all 20 revisions, and a well-formed log."""
    proj.commit(named("root"), author="h", author_kind="human", message="m")
    res = _spawn(V.chain_commit_worker, [(str(proj.root), i, 5) for i in range(4)])
    created = {rid for ids in res for rid in ids}
    assert len(created) == 20
    hist = proj.history()
    assert len(hist) == 21 and created <= {r.id for r in hist}
    events = list(proj.events())  # every line must parse (no interleaving)
    assert sum(e["event"] == "revision_created" for e in events) == 21
    assert sum(e["event"] == "head_moved" for e in events) == 21


# --- atomic writes ---------------------------------------------------------------------
def test_atomic_write_failure_leaves_old_file_and_no_temp(tmp_path: Path, monkeypatch):
    f = tmp_path / "project.json"
    fsutil.atomic_write(f, b"old")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(fsutil.os, "replace", boom)
    with pytest.raises(OSError):
        fsutil.atomic_write(f, b"new")
    assert f.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["project.json"]


def test_failed_head_cas_writes_no_head_change(proj: Project):
    a = proj.commit(named("a"), author="h", author_kind="human", message="m")
    before = (proj.root / "project.json").read_bytes()
    with pytest.raises(HeadConflictError):
        proj.commit(named("b"), author="h", author_kind="human", message="m", parent=None)
    assert (proj.root / "project.json").read_bytes() == before
    assert proj.head == a.id


def test_log_is_not_tamper_evident_documented(proj: Project):
    """Finding m3 (fixed): log.jsonl is hash-chained; an edited past line is detected."""
    proj.commit(named("a"), author="bot", author_kind="ai_agent", message="m")
    assert proj.verify_log() >= 2
    f = proj.root / "log.jsonl"
    f.write_text(f.read_text().replace('"ai_agent"', '"human"'))
    with pytest.raises(LogIntegrityError):
        list(proj.events())


def test_stray_file_in_revisions_breaks_listing_documented(proj: Project):
    """Finding m4 (fixed): non-hash files in revisions/ are skipped and reported."""
    r = proj.commit(named("a"), author="h", author_kind="human", message="m")
    (proj.root / "revisions" / "notes.json").write_text("{}")
    assert [x.id for x in proj.revisions()] == [r.id]
    assert [p.name for p in proj.stray_revision_files()] == ["notes.json"]


def test_lock_file_mode_and_project_permissions(proj: Project):
    proj.commit(named("a"), author="h", author_kind="human", message="m")
    assert (proj.root / ".lock").exists()
    if os.name != "nt":  # POSIX permission bits (Windows has none: os.stat reports 0o666)
        assert os.stat(proj.root / "log.jsonl").st_mode & 0o002 == 0  # not world-writable
