"""Implementer regression tests for web round 10 (``validation/reports/web-verification.md``
§20: RW38-RW45). The verifier's reproducers are in ``tests/verify_web_r9.py``; these pin the
fixes beyond them. In-process only: no server, no network."""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path

import pytest

from aeroforge.project import store
from aeroforge.project.fsutil import ProjectWriteError, atomic_write
from aeroforge.project.store import Project, RevisionUnreadableError
from aeroforge.service import AeroForgeService
from aeroforge.service.report import list_reports
from aeroforge.service.runs import _job_error
from aeroforge.testing import example_aircraft_dict

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX modes")


def _svc(tmp_path, *, second: bool = False):
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    first = svc.list_projects()[0]["head"]
    if second:
        m = example_aircraft_dict()
        m["meta"]["description"] = "second"
        svc.create_revision("demo", m, message="2", by=me)
    return svc, me, first


def _root(svc) -> Path:
    return svc.projects_dir / "demo"


def _events(root: Path) -> list[str]:
    return [json.loads(x)["event"] for x in (root / "log.jsonl").read_text().splitlines()]


def _raise_after(target: str):
    """``atomic_write`` that puts the file in place, then raises (what a failed directory
    fsync did before RW38's fix, or any error after the rename)."""
    def w(path, data):
        atomic_write(path, data)
        if Path(path).name == target:
            raise OSError(errno.EMFILE, "Too many open files")
    return w


# =========================================================================================
# RW38: an error after the rename
# =========================================================================================
@posix_only
def test_rw38_commit_into_a_write_only_revisions_dir_is_refused_before_any_write(tmp_path):
    """The replacement for the kept marker of test_f1_rw38_a_commit_…

    Main merge (#18 semantics): main's m3 cross-check lists revisions/ before every append
    (every revision file needs its revision_created event), so with revisions/ write-only
    the commit is refused typed before anything is written: no revision file, no event, the
    log still verifies (was: the commit succeeded with a best-effort directory fsync). The
    verifier's original test (verify_web_r9 test_f1_rw38_a_commit_…) now passes unmarked."""
    svc, me, _first = _svc(tmp_path)
    root = _root(svc)
    m = example_aircraft_dict()
    m["meta"]["description"] = "rw38"
    files0 = sorted(p.name for p in (root / "revisions").iterdir())
    n = len(_events(root))
    os.chmod(root / "revisions", 0o300)
    try:
        with pytest.raises(ProjectWriteError) as ei:
            svc.create_revision("demo", m, message="m", by=me)
    finally:
        os.chmod(root / "revisions", 0o755)
    assert (ei.value.errno, ei.value.filename) == (errno.EACCES, "revisions")
    assert sorted(p.name for p in (root / "revisions").iterdir()) == files0
    assert len(_events(root)) == n
    assert AeroForgeService(tmp_path / "home").list_projects()[0]["log_integrity"] == "ok"


@pytest.mark.parametrize("target", ["project.json", "log.head"])
def test_rw38_an_error_after_the_rename_is_decided_on_disk(tmp_path, monkeypatch, target):
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    monkeypatch.setattr(store, "atomic_write", _raise_after(target))
    Project.open(root).set_head(first)  # no error: the head moved and its event is kept
    monkeypatch.undo()
    assert Project.open(root).head == first
    assert _events(root)[-1] == "head_moved"
    assert AeroForgeService(tmp_path / "home").list_projects()[0]["log_integrity"] == "ok"


@pytest.mark.parametrize("target", ["approvals", "revisions"])
def test_rw38_approve_and_commit_landed_writes_are_logged(tmp_path, monkeypatch, target):
    svc, me, first = _svc(tmp_path)
    root = _root(svc)
    real = atomic_write

    def w(path, data):
        real(path, data)
        if Path(path).parent.name == target:
            raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(store, "atomic_write", w)
    if target == "approvals":
        svc.approve_revision("demo", first, by=me)
        want = "revision_approved"
    else:
        m = example_aircraft_dict()
        m["meta"]["description"] = "landed"
        monkeypatch.setattr("aeroforge.project.fsutil.atomic_write", w)
        svc.create_revision("demo", m, message="m", by=me)
        want = "revision_created"
    monkeypatch.undo()
    assert want in _events(root)
    assert AeroForgeService(tmp_path / "home").list_projects()[0]["log_integrity"] == "ok"


def test_rw38_a_head_update_that_never_landed_is_still_cut(tmp_path, monkeypatch):
    """The RW32 cut-back still applies when log.head was not replaced."""
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    log = (root / "log.jsonl").read_bytes()
    real = atomic_write

    def w(path, data):
        if Path(path).name == "log.head":
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, data)

    monkeypatch.setattr(store, "atomic_write", w)
    with pytest.raises(ProjectWriteError):
        Project.open(root).set_head(first)
    monkeypatch.undo()
    assert (root / "log.jsonl").read_bytes() == log and Project.open(root).head != first


# =========================================================================================
# RW41: the model is validated once per revision id
# =========================================================================================
def test_rw41_check_revision_validates_a_model_once(tmp_path, monkeypatch):
    svc, _me, first = _svc(tmp_path)
    p = Project.open(_root(svc))
    store._VALID_MODELS.discard(first)
    calls = []
    real = store.load_aircraft
    monkeypatch.setattr(store, "load_aircraft", lambda d: calls.append(1) or real(d))
    p.check_revision(first)
    p.check_revision(first)
    assert len(calls) == 1


def test_rw41_an_invalid_model_is_unreadable_on_explicit_reads(tmp_path):
    from aeroforge.model.canonical import canonical_json, sha256_hex

    svc, _me, first = _svc(tmp_path)
    root = _root(svc)
    doc = json.loads((root / "revisions" / f"{first}.json").read_bytes())
    doc["model"] = {"meta": {"name": "x"}, "bogus": 1}
    rid = sha256_hex(doc)
    (root / "revisions" / f"{rid}.json").write_bytes(canonical_json(doc).encode())
    with pytest.raises(RevisionUnreadableError, match="does not validate"):
        Project.open(root).model(rid)


# =========================================================================================
# RW43, RW44
# =========================================================================================
def test_rw43_a_directory_without_evidence_is_rechecked_and_still_not_listed(tmp_path):
    svc, me, _first = _svc(tmp_path)
    rep = svc.generate_report("demo", by=me)["id"]
    (_root(svc) / "reports" / "stray").mkdir()
    assert [r["id"] for r in list_reports(svc, "demo")] == [rep]


def test_rw44_job_errors_name_no_path():
    e = PermissionError(errno.EACCES, "Permission denied", "/secret/home/projects/demo/x")
    msg = _job_error(e)
    assert msg == "ProjectWriteError: the project cannot be written: Permission denied"
    assert _job_error(ValueError("plain")) == "ValueError: plain"


@posix_only
def test_rw38_a_no_op_head_move_in_a_read_only_project_is_never_an_unlogged_change(tmp_path):
    """Found by the round-10 gate: moving the head to itself rewrote identical bytes; in a
    read-only project the failed write looked landed, the undo then failed, and an unlogged
    change was reported that never happened. An unchanged file is now neither written nor
    undone."""
    svc, _me, first = _svc(tmp_path)
    root = _root(svc)
    (root / ".lock").touch()
    before = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    os.chmod(root, 0o555)
    try:
        with pytest.raises(ProjectWriteError):
            Project(root).set_head(first)
    finally:
        os.chmod(root, 0o755)
    # Main merge (#18 semantics): there is no unlogged-change registry (store._UNLOGGED); the
    # claim that no change happened is that every project file is byte-identical
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == before
    assert AeroForgeService(tmp_path / "home").list_projects()[0]["log_integrity"] == "ok"
