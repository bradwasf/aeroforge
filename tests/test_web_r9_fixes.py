"""Implementer regression tests for web round 9 (``validation/reports/web-verification.md``
§18: RW27-RW36). The verifier's reproducers are in ``tests/verify_web_r8.py``; these pin the
fixes beyond them. In-process only: no server, no network."""

from __future__ import annotations

import errno
import io
import json
import logging
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.project import store
from aeroforge.project.fsutil import LockFileError, ProjectLock, ProjectWriteError
from aeroforge.project.store import LogWriteError, Project, RevisionUnreadableError
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import from_store_error
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import PrintableLogFilter

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX modes, FIFOs and flock")
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮"
TOK = "t" * 43
AUTH = {"Authorization": "Bearer " + TOK}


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


def _client(svc):
    return TestClient(create_app(svc, session=svc.local_session("alice"), token=TOK),
                      base_url="http://127.0.0.1:47610", raise_server_exceptions=False)


def _root(svc) -> Path:
    return svc.projects_dir / "demo"


def _lines(svc) -> int:
    return len((_root(svc) / "log.jsonl").read_bytes().splitlines())


def _snapshot(root: Path) -> dict[str, bytes]:
    """Every file of the project except the lock (bytes by relative path)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            # log.intent (#51): write-ahead bookkeeping, inert unless its line is pending; a
            # write refused before its append may leave its armed intent
            if p.is_file() and p.name not in (".lock", "log.intent")}


def _full(*a, **k):
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _same_but_the_announcement(after: dict[str, bytes], before: dict[str, bytes]) -> None:
    """Main merge (#18 semantics): the write-ahead protocol announces the record in log.head
    before appending it, and an announcement whose line was never appended is left in place
    (withdrawing it is unsafe if the append partly landed; recovery ignores it). So every
    file is byte-identical except log.head, whose first token (the verified tip) is
    unchanged and which carries at most that one extra announced hash."""
    a, b = dict(after), dict(before)
    ha, hb = a.pop("log.head").split(), b.pop("log.head").split()
    assert a == b
    assert len(hb) == 1 and ha[0] == hb[0] and len(ha) <= 2, (ha, hb)


def _code(r) -> str:
    return r.json()["error"]["code"]


# =========================================================================================
# RW32: a change and its event are one step
# =========================================================================================
def _graph(c):
    return c.get("/api/projects/demo/graph", headers=AUTH).json()["definition"]


@pytest.mark.parametrize("write", ["POST revisions", "POST changes", "PUT head", "approve",
                                   "PUT graph"])
def test_rw32_every_write_is_undone_when_its_event_cannot_be_logged(tmp_path, monkeypatch,
                                                                    write):
    svc, _me, first = _svc(tmp_path, second=True)
    c = _client(svc)
    graph = _graph(c)
    graph["base_seed"] = (graph.get("base_seed") or 0) + 1
    root = _root(svc)
    before = _snapshot(root)
    m = example_aircraft_dict()
    m["meta"]["description"] = "w"
    monkeypatch.setattr(store, "append_line", _full)
    r = {
        "POST revisions": lambda: c.post("/api/projects/demo/revisions", headers=AUTH,
                                         json={"model": m, "message": "m"}),
        "POST changes": lambda: c.post("/api/projects/demo/changes", headers=AUTH, json={
            "edits": [{"op": "replace", "path": "/meta/description", "value": "z"}],
            "message": "m"}),
        "PUT head": lambda: c.put("/api/projects/demo/head", headers=AUTH,
                                  json={"revision": first}),
        "approve": lambda: c.post(f"/api/projects/demo/revisions/{first}/approve",
                                  headers=AUTH, json={"note": "n"}),
        "PUT graph": lambda: c.put("/api/projects/demo/graph", headers=AUTH, json=graph),
    }[write]()
    monkeypatch.undo()
    assert r.status_code == 409 and _code(r) == "project_unwritable", r.text[:300]
    assert "nothing was changed" in r.json()["error"]["message"]
    # Main merge (#18 semantics): byte-identical except log.head's write-ahead announcement
    _same_but_the_announcement(_snapshot(root), before)  # no revision/approval/head/graph/line
    assert svc.list_projects()[0]["log_integrity"] == "ok"
    assert Project.open(root).recover_log() == []  # nothing for recovery to adopt


def test_rw32_report_swap_is_undone_when_its_event_cannot_be_logged(tmp_path, monkeypatch):
    svc, me, _first = _svc(tmp_path)
    rep = svc.generate_report("demo", by=me)["id"]
    root = _root(svc)
    old_evidence = (root / "reports" / rep / "evidence.json").read_bytes()
    n = _lines(svc)
    monkeypatch.setattr(store, "append_line", _full)
    with pytest.raises(LogWriteError):
        svc.generate_report("demo", by=me)
    monkeypatch.undo()
    assert (root / "reports" / rep / "evidence.json").read_bytes() == old_evidence
    assert sorted(p.name for p in (root / "reports").iterdir()) == [rep]  # nothing left over
    assert _lines(svc) == n


def test_rw32_a_failed_head_update_cuts_the_appended_record(tmp_path, monkeypatch):
    """The record is appended, then log.head cannot be replaced: the record is cut off, so a
    later recovery cannot advance the head over the event of a change that was undone."""
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    before = _snapshot(root)
    real = store.atomic_write

    def no_head(path, data):
        if Path(path).name == "log.head":
            raise OSError(errno.EDQUOT if hasattr(errno, "EDQUOT") else errno.ENOSPC, "quota")
        return real(path, data)

    monkeypatch.setattr(store, "atomic_write", no_head)
    r = _client(svc).put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    monkeypatch.undo()
    assert r.status_code == 409 and _code(r) == "project_unwritable"
    assert _snapshot(root) == before
    p = Project.open(root)  # recovery finds nothing to advance
    assert p.verify_log() == _lines(svc) and p.head != first


def test_rw32_a_failed_undo_is_reported_and_then_recorded(tmp_path, monkeypatch):
    # Main merge (#18 semantics): there is no undo. The head_moved record is appended before
    # the head move (write-ahead), so when the append fails the move never runs: the error
    # says "nothing was changed", project.json is never written, the head stands, the log
    # stays intact and the next head move logs only its own head_moved (was: the move ran,
    # its undo failed, an unlogged change was reported and recorded by the next event).
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    p = Project.open(root)
    head = p.head
    real = store.atomic_write
    calls = {"pj": 0}

    def flaky(path, data):
        if Path(path).name == "project.json":
            calls["pj"] += 1
            if calls["pj"] == 2:  # the undo
                raise OSError(errno.EIO, "I/O error")
        return real(path, data)

    monkeypatch.setattr(store, "append_line", _full)
    monkeypatch.setattr(store, "atomic_write", flaky)
    with pytest.raises(LogWriteError) as ei:
        p.set_head(first)
    monkeypatch.undo()
    assert str(ei.value).endswith("; nothing was changed") and p.head == head != first
    assert calls["pj"] == 0  # the effect (and so any undo) never ran
    row = svc.list_projects()[0]
    assert row["log_integrity"] == "ok" and row["log_problem"] is None
    before = [json.loads(x)["event"] for x in (root / "log.jsonl").read_text().splitlines()]
    assert _client(svc).put("/api/projects/demo/head", headers=AUTH,
                            json={"revision": first}).status_code == 200
    events = [json.loads(x)["event"] for x in (root / "log.jsonl").read_text().splitlines()]
    assert events == [*before, "head_moved"]
    assert svc.list_projects()[0]["log_integrity"] == "ok"


@posix_only
def test_rw32_an_unreadable_log_head_refuses_before_changing_anything(tmp_path):
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    before = _snapshot(root)
    (root / "log.head").chmod(0)
    try:
        r = _client(svc).put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
        assert r.status_code == 409 and "log.head" in r.json()["error"]["message"]
        # Main merge (#18 semantics): an unreadable log.head is log damage, refused before the
        # write starts, with main's exact message (was: "... nothing was changed")
        assert r.json()["error"]["message"] == (
            "the project cannot be written: its event log failed its integrity check: "
            "log.head is not readable (permission denied)")
    finally:
        (root / "log.head").chmod(0o644)
    assert _snapshot(root) == before


# =========================================================================================
# RW27-RW29: the checked revision reader
# =========================================================================================
def _crafted(root: Path, revision: object, model: object = None) -> str:
    """A file that hashes to its own name but is no revision of ours."""
    doc = {"revision": revision, "model": {} if model is None else model}
    rid = sha256_hex(doc)
    (root / "revisions" / f"{rid}.json").write_bytes(canonical_json(doc).encode())
    return rid


@pytest.mark.parametrize("revision", [{"x": 1}, {"parent": EVIL}, [1, 2]])
def test_rw27_a_crafted_file_with_its_own_hash_is_unreadable_not_a_500(tmp_path, revision):
    svc, _me, first = _svc(tmp_path)
    root = _root(svc)
    rid = _crafted(root, revision)
    c = _client(svc)
    r = c.get(f"/api/projects/demo/revisions/{rid}", headers=AUTH)
    assert r.status_code == 422 and _code(r) == "project_unreadable", r.text[:200]
    assert "\x1b" not in r.text
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": rid})
    assert 400 <= r.status_code < 500
    assert json.loads((root / "project.json").read_text())["head"] == first
    ids = [x["id"] for x in c.get("/api/projects/demo/revisions", headers=AUTH).json()]
    assert ids == [first]  # skipped, the rest listed


def test_rw27_revisions_skips_and_logs_unreadable_files(tmp_path, caplog):
    svc, _me, first = _svc(tmp_path, second=True)
    root = _root(svc)
    (root / "revisions" / f"{first}.json").write_bytes(b"")
    p = Project.open(root)
    with caplog.at_level(logging.WARNING, logger="aeroforge.project"):
        revs = p.revisions()
    assert first not in [r.id for r in revs] and len(revs) == 1
    assert f"revision {first} is empty" in caplog.text
    with pytest.raises(RevisionUnreadableError, match="is empty"):
        p.revision(first)


@pytest.mark.parametrize("how", ["truncated", "not-json", "whitespace", "array"])
def test_rw27_checked_reader_refuses(tmp_path, how):
    svc, _me, first = _svc(tmp_path)
    f = _root(svc) / "revisions" / f"{first}.json"
    f.write_bytes({"truncated": f.read_bytes()[:40], "not-json": b"NaN",
                   "whitespace": b"  \n", "array": b"[]"}[how])
    with pytest.raises(RevisionUnreadableError):
        Project(_root(svc)).revision(first)
    with pytest.raises(Exception) as ei:
        svc.open_project("demo")
    assert type(ei.value).__name__ == "ProjectUnreadableError"
    assert "PUT /api/projects/{project}/head" in ei.value.message  # the repair path


def test_rw27_cli_unreadable_revision_is_one_line(tmp_path, capsys):
    from aeroforge.cli import main

    svc, _me, first = _svc(tmp_path, second=True)
    (_root(svc) / "revisions" / f"{first}.json").write_bytes(b"{")
    assert main(["--home", str(tmp_path / "home"), "diff", "demo", first, first]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "project_unreadable" in err and "Traceback" not in err


# =========================================================================================
# RW31, RW33: typed write failures everywhere
# =========================================================================================
@posix_only
def test_rw31_flock_failure_is_a_lock_file_error_with_its_errno(tmp_path, monkeypatch):
    import fcntl

    from aeroforge.project import fsutil

    class NoLocks:
        LOCK_EX, LOCK_UN = fcntl.LOCK_EX, fcntl.LOCK_UN

        @staticmethod
        def flock(fd, op):
            raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))

    monkeypatch.setattr(fsutil, "fcntl", NoLocks)
    with pytest.raises(LockFileError) as ei:
        with ProjectLock(tmp_path)():
            pass
    assert ei.value.errno == errno.ENOLCK and ei.value.filename == ".lock"


def test_rw31_write_errors_inside_the_lock_are_typed_without_paths(tmp_path):
    lock = ProjectLock(tmp_path)
    with pytest.raises(ProjectWriteError) as ei:
        with lock():
            raise PermissionError(errno.EACCES, "Permission denied",
                                  str(tmp_path / "secret" / "graph.json"))
    assert ei.value.errno == errno.EACCES and ei.value.filename == "graph.json"
    assert str(tmp_path) not in str(ei.value)
    with pytest.raises(FileNotFoundError):  # not a write failure: unchanged
        with lock():
            raise FileNotFoundError(errno.ENOENT, "gone")


def test_rw31_from_store_error_codes():
    assert from_store_error(LockFileError(errno.EISDIR, "dir", ".lock")).code == \
        "project_unwritable"
    assert from_store_error(LogWriteError(errno.ENOSPC, "full")).code == "project_unwritable"
    assert from_store_error(RevisionUnreadableError("revision x is empty")).code == \
        "project_unreadable"
    nf = from_store_error(store.RevisionNotFoundError("\x1b" + "a" * 64))
    assert (nf.code, nf.message) == ("not_found", "revision not found")
    assert from_store_error(OSError(errno.EIO, "io")) is None


def test_rw33_mcp_log_write_failure_is_typed(tmp_path, monkeypatch):
    import anyio
    from mcp import Client

    from aeroforge.mcp.server import build_server
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    svc, _me, _first = _svc(tmp_path)
    gw = AgentGateway(svc, svc.agent("t"), AgentPermissions(tier="execute", run_allowlist=["*"]))
    monkeypatch.setattr(store, "append_line", _full)

    async def main():
        async with Client(build_server(gw)) as c:
            return await c.call_tool("propose_change", {
                "project": "demo", "message": "m",
                "edits": [{"op": "replace", "path": "/meta/description", "value": "x"}]})

    r = anyio.run(main)
    assert r.is_error and json.loads(r.content[0].text)["error"]["code"] == "project_unwritable"


# =========================================================================================
# RW30: the log filter
# =========================================================================================
def _emit(msg, *args) -> tuple[str, str]:
    buf, err = io.StringIO(), io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logging.Formatter("%(message)s"))
    h.addFilter(PrintableLogFilter())
    lg = logging.getLogger(f"test.r9.{id(buf)}")
    lg.handlers, lg.propagate = [h], False
    old, sys.stderr = sys.stderr, err
    try:
        lg.warning(msg, *args)
    finally:
        sys.stderr = old
    return buf.getvalue(), err.getvalue()


class _Raises:
    def __str__(self):
        raise RuntimeError("boom")


def test_rw30_filter_numbers_and_raising_str():
    assert _emit("%.1f %s %d", Decimal("2.5"), True, False) == ("2.5 True 0\n", "")
    out, err = _emit("x %s", _Raises())
    assert out == "x <unprintable _Raises>\n" and err == ""
    out, err = _emit(_Raises())  # a message object whose str() raises
    assert out == "<unprintable _Raises>\n" and err == ""
    out, _ = _emit("%(a)s", {"a": EVIL})
    assert "\x1b" not in out and out.count("\n") == 1


@posix_only
def test_rw31_report_into_a_read_only_reports_dir_is_typed_without_a_path(tmp_path):
    svc, me, _first = _svc(tmp_path)
    reports = _root(svc) / "reports"
    reports.chmod(0o555)
    try:
        with pytest.raises(ProjectWriteError) as ei:
            svc.generate_report("demo", by=me)
    finally:
        reports.chmod(0o755)
    assert ei.value.errno == errno.EACCES and str(tmp_path) not in str(ei.value)
    assert from_store_error(ei.value).code == "project_unwritable"
    assert list(reports.iterdir()) == []
