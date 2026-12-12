"""Implementer regression tests for web round 7 (``validation/reports/web-verification.md``
§14.4: RW17-RW21 and M1). The verifier's reproducers are in ``tests/verify_web_r6_*.py``; these
pin the fixes beyond them. In-process only: no server, no network."""

from __future__ import annotations

import io
import json
import logging
import os
import sys

import pytest
from fastapi.testclient import TestClient

from aeroforge.project.fsutil import ProjectLock
from aeroforge.project.store import RECOVERY_HINT
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service import report as report_mod
from aeroforge.service.errors import ProjectUnreadableError
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import PrintableLogFilter

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX symlinks, FIFOs and modes")
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮"


def _svc(tmp_path, name="Demo"):
    svc = AeroForgeService(tmp_path / "home")
    svc.create_project(name, model=example_aircraft_dict(), by=svc.local_session("alice"))
    return svc


# =========================================================================================
# RW17: the project lock never follows or creates through a planted .lock
# =========================================================================================
@posix_only
def test_rw17_lock_refuses_a_symlinked_lock_and_creates_nothing(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    victim = tmp_path / "outside" / "x"
    victim.parent.mkdir()
    (root / ".lock").symlink_to(victim)
    with pytest.raises(OSError), ProjectLock(root)():
        pass
    assert not victim.exists()
    victim.write_text("keep")  # an existing target is not opened or truncated either
    with pytest.raises(OSError), ProjectLock(root)():
        pass
    assert victim.read_text() == "keep"


@posix_only
@pytest.mark.parametrize("kind", ["dir", "fifo"])
def test_rw17_lock_refuses_a_non_regular_lock(tmp_path, kind):
    root = tmp_path / "p"
    root.mkdir()
    (root / ".lock").mkdir() if kind == "dir" else os.mkfifo(root / ".lock")
    with pytest.raises(OSError), ProjectLock(root)():
        pass


def test_rw17_lock_creates_a_regular_lock_file_and_is_reentrant(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    lock = ProjectLock(root)
    with lock(), lock():
        assert (root / ".lock").is_file() and not (root / ".lock").is_symlink()
    with lock():  # reopens the existing file
        pass


@posix_only
def test_rw17_a_write_to_a_project_with_a_planted_lock_fails_without_side_effects(tmp_path):
    svc = _svc(tmp_path)
    root = svc.projects_dir / "demo"
    victim = tmp_path / "victim"
    (root / ".lock").unlink(missing_ok=True)
    (root / ".lock").symlink_to(victim)
    with pytest.raises(OSError):
        svc._open("demo").log_event("x")
    assert not victim.exists()
    [s] = svc.list_projects()
    assert s["log_integrity"] == "ok"  # listing a healthy project needs no lock


# =========================================================================================
# RW18: a non-regular log.head is reported, and the report follows the file back to normal
# =========================================================================================
@posix_only
def test_rw18_head_state_recovers_when_the_head_is_regular_again(tmp_path):
    svc = _svc(tmp_path)
    head = svc.projects_dir / "demo" / "log.head"
    value = head.read_bytes()
    head.unlink()
    head.mkdir()
    [s] = svc.list_projects()
    assert s["log_integrity"] == "broken" and "not a regular file" in s["log_problem"]
    head.rmdir()
    head.write_bytes(value)
    [s] = svc.list_projects()
    assert s["log_integrity"] == "ok", s  # the cached verdict was keyed on the head's state


@posix_only
def test_rw18_head_kinds_get_distinct_stamps(tmp_path):
    svc = _svc(tmp_path)
    head = svc.projects_dir / "demo" / "log.head"
    head.unlink()
    os.mkfifo(head)
    assert svc.list_projects()[0]["log_integrity"] == "broken"
    head.unlink()
    head.symlink_to(tmp_path / "missing")
    assert svc.list_projects()[0]["log_integrity"] == "broken"
    # Main merge (#18 semantics): every log-damage message ends with RECOVERY_HINT.
    assert svc.log_problems() == [("demo", f"log.head is not a regular file. {RECOVERY_HINT}")]


# =========================================================================================
# RW20: one CLI row per record; JSON output unchanged
# =========================================================================================
def _crafted_name(svc, name):
    pj = svc.projects_dir / "demo" / "project.json"
    doc = json.loads(pj.read_text())
    doc["name"] = name
    pj.write_text(json.dumps(doc))


def _cli(monkeypatch, *argv) -> tuple[int, str, str]:
    from aeroforge.cli import main

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_rw20_list_escapes_newlines_and_controls_in_every_field(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    _crafted_name(svc, "a\nb\rc" + EVIL)
    code, out, _ = _cli(monkeypatch, "--home", str(tmp_path / "home"), "list")
    assert code == 0
    assert out.count("\n") == 1 and "a\\x0ab\\x0dc\\x1b]0;owned" in out
    assert "\x1b" not in out and "\x9b" not in out and "‮" not in out


def test_rw20_json_output_keeps_its_layout_and_round_trips(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    _crafted_name(svc, "a\nb" + EVIL)
    code, out, _ = _cli(monkeypatch, "--home", str(tmp_path / "home"), "--json", "list")
    assert code == 0 and out.count("\n") > 5  # indented, multi-line JSON
    [row] = json.loads(out)
    assert row["name"] == "a\nb" + EVIL  # json.dumps escaped it; nothing lost


# =========================================================================================
# RW21: a project that does not load is a typed 422, never a 500; logs are escaped
# =========================================================================================
@pytest.mark.parametrize("change", [
    {"format_version": EVIL}, {"format": "other"}, {"name": None}, {"created": 3},
    {"head": ["x"]}, "list-root", "not-json",
])
def test_rw21_unloadable_project_json_is_a_typed_422(tmp_path, change):
    svc = _svc(tmp_path)
    pj = svc.projects_dir / "demo" / "project.json"
    if change == "list-root":
        pj.write_text("[]")
    elif change == "not-json":
        pj.write_text("{" + EVIL)
    else:
        doc = json.loads(pj.read_text())
        doc.update(change)
        pj.write_text(json.dumps(doc))
    with pytest.raises(ProjectUnreadableError) as ei:
        svc.open_project("demo")
    assert "\x1b" not in ei.value.message and "\x9b" not in ei.value.message
    app = create_app(svc, session=svc.local_session("alice"), token="t" * 43)
    c = TestClient(app, base_url="http://127.0.0.1:47610", raise_server_exceptions=True)
    for path in ("/api/projects/demo", "/api/projects/demo/revisions", "/api/projects/demo/reports"):
        r = c.get(path, headers={"Authorization": "Bearer " + "t" * 43})
        assert r.status_code == 422, (path, r.status_code)
        assert r.json()["error"]["code"] == "project_unreadable"
    [s] = svc.list_projects()
    assert s["id"] == "demo" and s["error"].startswith("ProjectUnreadableError: ")


def test_rw21_log_filter_escapes_messages_arguments_and_tracebacks():
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    h.addFilter(PrintableLogFilter())
    log = logging.getLogger("aeroforge.test.rw21")
    log.addHandler(h)
    log.propagate = False
    try:
        log.error("arg %s; n=%d", "x\ny" + EVIL, 7)
        log.error("map %(a)s", {"a": EVIL})
        try:
            raise ValueError("unsupported project format_version " + EVIL)
        except ValueError:
            log.exception("Exception in ASGI application\n")
    finally:
        log.removeHandler(h)
    text = stream.getvalue()
    assert "\x1b" not in text and "\x07" not in text and "\x9b" not in text
    assert "‮" not in text
    assert "arg x\\x0ay\\x1b]0;owned" in text and "n=7" in text  # one argument, one line
    assert "Traceback (most recent call last):" in text and "\\x1b[2J" in text


def test_rw21_log_filter_keeps_uvicorn_access_argument_types():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:5", "GET", "/api/x\x1b[2J", "1.1", 200), None)
    assert PrintableLogFilter().filter(rec)
    assert rec.args == ("127.0.0.1:5", "GET", "/api/x\\x1b[2J", "1.1", 200)
    assert rec.getMessage() == '127.0.0.1:5 - "GET /api/x\\x1b[2J HTTP/1.1" 200'


def test_rw21_server_installs_the_filter_on_uvicorn_handlers():
    import uvicorn

    from aeroforge.server.cli import _escape_server_logs

    uvicorn.Config(lambda *a: None, log_level="info")  # configures uvicorn's logging
    _escape_server_logs()
    _escape_server_logs()  # idempotent
    for name in ("uvicorn", "uvicorn.access"):
        hs = logging.getLogger(name).handlers
        assert hs and all(sum(isinstance(f, PrintableLogFilter) for f in h.filters) == 1
                          for h in hs)


def test_rw21_records_before_logging_is_configured_or_on_new_handlers_are_escaped(monkeypatch):
    """The live server binds its port before ``uvicorn.Config`` configures logging. A
    ``uvicorn.*`` record logged in between had no handler, reached ``logging.lastResort`` and
    was written raw: a handler-only filter never saw it (the H6 live-test failure). The filter
    is on the loggers too, so that record, and one through a handler created after the
    installation, are escaped. That early call leaves the handlers then on those loggers,
    which are not uvicorn's, alone."""
    import uvicorn

    from aeroforge.server.cli import _escape_server_logs

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        lg = logging.getLogger(name)
        monkeypatch.setattr(lg, "filters", [])
        monkeypatch.setattr(lg, "handlers", [])
        monkeypatch.setattr(lg, "propagate", name != "uvicorn")  # nothing reaches pytest's
    out = io.StringIO()
    raw = logging.StreamHandler(out)  # no filter of its own, like lastResort
    monkeypatch.setattr(logging, "lastResort", raw)
    foreign = logging.NullHandler()  # e.g. pytest's, attached to non-propagating loggers
    logging.getLogger("uvicorn.access").addHandler(foreign)
    _escape_server_logs(handlers=False)  # what main does before it binds the port
    assert not foreign.filters  # not uvicorn's handler: left alone
    logging.getLogger("uvicorn.error").error("early %s", "a\nFORGED" + EVIL)
    uvicorn.Config(lambda *a: None, log_level="info")  # dictConfig: new handlers
    logging.getLogger("uvicorn").handlers = [raw]  # a handler made after installation
    logging.getLogger("uvicorn.access").handlers = [raw]
    logging.getLogger("uvicorn.error").error("late %s", "b\nFORGED" + EVIL)
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET",
                                             "/x" + EVIL, "1.1", 200)
    text = out.getvalue()
    assert text.count("\n") == 3, text  # one line each: no forged line
    assert "early a\\x0aFORGED\\x1b]0;owned\\x07" in text and "late b\\x0aFORGED" in text
    assert "/x\\x1b]0;owned\\x07" in text
    assert not any(ch in text for ch in "\x1b\x07\x9b‮"), text


def test_rw21_child_uvicorn_records_before_config_reaching_last_resort_are_escaped(monkeypatch):
    """Issue #92: a record on a child ``uvicorn.*`` logger that is not in the filtered list
    (here ``uvicorn.protocols.http.h11_impl``) logged before ``uvicorn.Config`` propagates to
    ``uvicorn`` without its logger filters and, with no handler anywhere, reaches
    ``logging.lastResort``. The early call puts a filter there that escapes ``uvicorn`` records
    only: another logger's record reaching ``lastResort`` is left as it was."""
    from aeroforge.server.cli import _escape_server_logs

    names = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi", "uvicorn.protocols",
             "uvicorn.protocols.http", "uvicorn.protocols.http.h11_impl", "r92.other")
    for name in names:
        lg = logging.getLogger(name)
        monkeypatch.setattr(lg, "filters", [])
        monkeypatch.setattr(lg, "handlers", [])
        monkeypatch.setattr(lg, "propagate", name not in ("uvicorn", "r92.other"))  # stop at the top
    out = io.StringIO()
    raw = logging.StreamHandler(out)  # no filter of its own, like lastResort
    raw.setLevel(logging.WARNING)
    monkeypatch.setattr(logging, "lastResort", raw)
    _escape_server_logs(handlers=False)  # what main does before it binds the port
    _escape_server_logs(handlers=False)  # idempotent: one filter on lastResort
    assert len(raw.filters) == 1
    logging.getLogger("uvicorn.protocols.http.h11_impl").warning("child %s", "a\nFORGED" + EVIL)
    logging.getLogger("uvicorn").warning("top " + EVIL)
    logging.getLogger("r92.other").warning("other %s", "kept\x07")
    lines = out.getvalue().splitlines()
    assert lines[0] == "child a\\x0aFORGED\\x1b]0;owned\\x07\\x1b[2J\\x9b31m\\u202e", lines
    assert lines[1].startswith("top \\x1b]0;owned") and "\x1b" not in lines[1]
    assert lines[2] == "other kept\x07"  # not a uvicorn record: unchanged
    assert len(lines) == 3


# =========================================================================================
# RW19: listing re-checks under the lock; a real gap stays reported
# =========================================================================================
def test_rw19_a_report_really_missing_a_file_is_still_incomplete(tmp_path):
    svc = _svc(tmp_path)
    rep = svc.generate_report("demo", by=svc.local_session("alice"))
    (svc.projects_dir / "demo" / "reports" / rep["id"] / "report.md").unlink()
    [row] = svc.list_reports("demo")
    assert row["complete"] is False and row["missing"] == ["report.md"]


def test_rw19_a_report_gone_on_first_look_is_re_read_under_the_lock(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    svc.generate_report("demo", by=svc.local_session("alice"))
    real, calls = report_mod._report_row, []

    def first_gone(d):
        calls.append(d.name)
        return report_mod._GONE if len(calls) == 1 else real(d)

    monkeypatch.setattr(report_mod, "_report_row", first_gone)
    [row] = svc.list_reports("demo")
    assert row["complete"] is True and len(calls) == 2


def test_rw19_a_report_deleted_during_the_listing_is_left_out(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    svc.generate_report("demo", by=svc.local_session("alice"))
    monkeypatch.setattr(report_mod, "_report_row", lambda d: report_mod._GONE)
    assert svc.list_reports("demo") == []
