"""Implementer regression tests for web round 8 (``validation/reports/web-verification.md``
§16.3: RW22-RW26). The verifier's reproducers are in ``tests/verify_web_r7.py``; these pin the
fixes beyond them. In-process only: no server, no network."""

from __future__ import annotations

import io
import json
import logging
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.project.authority import mint_human_approval_capability
from aeroforge.project.fsutil import LockFileError, ProjectLock
from aeroforge.project.store import Project, RevisionNotFoundError
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ProjectUnreadableError
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import PrintableLogFilter

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX symlinks and modes")
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮"
TOK = "t" * 43
AUTH = {"Authorization": "Bearer " + TOK}


def _svc(tmp_path):
    svc = AeroForgeService(tmp_path / "home")
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    return svc


def _client(svc):
    return TestClient(create_app(svc, session=svc.local_session("alice"), token=TOK),
                      base_url="http://127.0.0.1:47610")


def _set_head(svc, head):
    pj = svc.projects_dir / "demo" / "project.json"
    doc = json.loads(pj.read_text())
    doc["head"] = head
    pj.write_text(json.dumps(doc))


def _no_raw(text: str) -> bool:
    return not any(ch in text for ch in ("\x1b", "\x07", "\x9b", "‮"))


# =========================================================================================
# RW26: a head that names no revision
# =========================================================================================
@pytest.mark.parametrize("head", ["0" * 64, "zz", "../../x", "", "a\nb" + EVIL])
def test_rw26_dangling_head_is_422_and_the_head_can_be_repaired(tmp_path, head):
    svc = _svc(tmp_path)
    good = svc.list_projects()[0]["head"]
    _set_head(svc, head)
    with pytest.raises(ProjectUnreadableError) as ei:
        svc.open_project("demo")
    assert "names no revision" in ei.value.message and _no_raw(ei.value.message)
    assert "../../x" not in ei.value.message  # the head's own text is not echoed
    c = _client(svc)
    r = c.get("/api/projects/demo", headers=AUTH)
    assert r.status_code == 422 and r.json()["error"]["code"] == "project_unreadable"
    assert c.get("/api/projects/demo/revisions", headers=AUTH).status_code == 200
    assert c.get("/api/projects/demo/reports", headers=AUTH).status_code == 200
    [row] = svc.list_projects()
    assert row["error"].startswith("ProjectUnreadableError: ")
    # the repair: a human moves the head to an existing revision. Main merge (#18
    # semantics): the head was edited without a head_moved event, which is log damage, so
    # the move is refused (typed, the head not echoed) until a human reseals the log.
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": good})
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_unwritable"
    assert _no_raw(r.text) and "../../x" not in r.text
    Project.open(svc.projects_dir / "demo").reseal_log(
        mint_human_approval_capability("alice", session="test"))
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": good})
    assert r.status_code == 200, r.text
    assert c.get("/api/projects/demo", headers=AUTH).json()["head"] == good


def test_rw26_revision_not_found_is_a_typed_404_with_escaped_text(tmp_path, monkeypatch):
    svc = _svc(tmp_path)

    def boom(*a, **k):
        raise RevisionNotFoundError("x\n" + EVIL)

    monkeypatch.setattr(svc, "list_revisions", boom)
    r = _client(svc).get("/api/projects/demo/revisions", headers=AUTH)
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    # round 9 (RW34): the reference is no longer echoed, escaped or not
    assert r.json()["error"]["message"] == "revision not found"


# =========================================================================================
# RW22: a write through a planted .lock is a typed 409, in the API and the CLI
# =========================================================================================
def _plant_lock(svc, tmp_path) -> Path:
    root = svc.projects_dir / "demo"
    (root / ".lock").unlink(missing_ok=True)
    (root / ".lock").symlink_to(tmp_path / "victim")
    return tmp_path / "victim"


@posix_only
def test_rw22_lock_error_is_typed_and_still_an_oserror(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / ".lock").symlink_to(tmp_path / "victim")
    with pytest.raises(LockFileError) as ei, ProjectLock(root)():
        pass
    assert isinstance(ei.value, OSError) and ei.value.filename == ".lock"
    assert not (tmp_path / "victim").exists()


@posix_only
def test_rw22_api_write_is_409_project_unwritable_and_reads_work(tmp_path):
    svc = _svc(tmp_path)
    rid = svc.list_projects()[0]["head"]
    victim = _plant_lock(svc, tmp_path)
    c = _client(svc)
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": rid})
    assert r.status_code == 409 and r.json()["error"]["code"] == "project_unwritable"
    assert str(tmp_path) not in r.json()["error"]["message"]  # no absolute path in the answer
    assert c.get("/api/projects/demo", headers=AUTH).status_code == 200
    assert not victim.exists()


@posix_only
def test_rw22_cli_write_is_one_typed_line(tmp_path, monkeypatch):
    from aeroforge.cli import main

    svc = _svc(tmp_path)
    rid = svc.list_projects()[0]["head"]
    _plant_lock(svc, tmp_path)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    code = main(["--home", str(tmp_path / "home"), "approve", "demo", rid])
    assert code == 2
    assert err.getvalue().startswith("aeroforge: project_unwritable: ")
    assert err.getvalue().count("\n") == 1 and "Traceback" not in err.getvalue()


# =========================================================================================
# RW23: an unreadable log file is reported as unreadable
# =========================================================================================
@posix_only
@pytest.mark.skipif(POSIX and os.geteuid() == 0, reason="root reads mode-000 files")
@pytest.mark.parametrize("name", ["log.jsonl", "log.head"])
def test_rw23_unreadable_log_files_say_so(tmp_path, name):
    svc = _svc(tmp_path)
    f = svc.projects_dir / "demo" / name
    os.chmod(f, 0)
    try:
        [s] = svc.list_projects()
    finally:
        os.chmod(f, 0o644)
    assert s["log_integrity"] == "broken"
    assert s["log_problem"] == f"{name} is not readable (permission denied)"
    [s] = AeroForgeService(tmp_path / "home").list_projects()
    assert s["log_integrity"] == "ok"


# =========================================================================================
# RW24: every non-number argument and a non-str message are escaped
# =========================================================================================
def _fmt(msg, args):
    rec = logging.LogRecord("uvicorn.error", logging.WARNING, __file__, 1, msg, args, None)
    assert PrintableLogFilter().filter(rec)
    return logging.Formatter("%(message)s").format(rec)


def test_rw24_objects_paths_and_exceptions_are_escaped():
    class Obj:
        def __str__(self):
            return "obj" + EVIL

    s = _fmt("%s | %s | %s | %r", (ValueError("e\n" + EVIL), Path("/p" + EVIL), Obj(), b"\x1b"))
    assert _no_raw(s) and "\n" not in s
    # str(Path("/p")) is "\\p" on Windows: the path is rendered with the platform's separator
    assert s.startswith("e\\x0a\\x1b]0;owned") and str(Path("/p")) + "\\x1b" in s and "obj\\x1b" in s


def test_rw24_numbers_keep_their_format_and_a_non_str_message_is_escaped():
    assert _fmt("n=%d f=%.2f b=%s none=%s", (3, 2.5, True, None)) == "n=3 f=2.50 b=True none=None"
    assert _fmt(ValueError("m" + EVIL), None) == "m\\x1b]0;owned\\x07\\x1b[2J\\x9b31m\\u202e"
    assert _fmt("%(a)s %(b)d", ({"a": Path("x" + EVIL), "b": 7},)) == "x\\x1b]0;owned\\x07" \
        "\\x1b[2J\\x9b31m\\u202e 7"


# =========================================================================================
# RW25: a swap's .old-* name makes the listing wait for the lock
# =========================================================================================
def test_rw25_a_crash_left_old_dir_does_not_hide_or_break_the_listing(tmp_path):
    svc = _svc(tmp_path)
    rid = svc.generate_report("demo", by=svc.local_session("alice"))["id"]
    reports = svc.projects_dir / "demo" / "reports"
    (reports / f".old-{rid}-0123456789abcdef").mkdir()  # left by a crash mid-swap
    assert [r["id"] for r in svc.list_reports("demo")] == [rid]


@posix_only
def test_rw25_without_the_lock_the_lock_free_listing_stands(tmp_path):
    svc = _svc(tmp_path)
    rid = svc.generate_report("demo", by=svc.local_session("alice"))["id"]
    reports = svc.projects_dir / "demo" / "reports"
    (reports / f".old-{rid}-0123456789abcdef").mkdir()
    _plant_lock(svc, tmp_path)
    assert [r["id"] for r in svc.list_reports("demo")] == [rid]
    assert not (tmp_path / "victim").exists()
