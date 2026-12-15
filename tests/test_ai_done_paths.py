"""Every way an assistant turn ends emits exactly one ``done`` event, labelled
``ai_hypothesis``, as the last event of the stream (issue #192).

Paths: setup failures before the driver runs (temp directory, chmod, bridge), the driver's
errors (``ServiceError``, any other exception, a ``BaseException``), stops (a refused tool,
cancellation, the wall-time limit, the agent process dying), an invalid agent policy, a
failing cleanup step, a turn thread that cannot start, and the HTTP stream's pump. Drivers
are stubs or the fake CLIs of tests/fake_agents; no real agent CLI runs.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from typing import Any

import httpx
import pytest
import service_toy_plugins as TP
from ai_fakes import CLI_NAMES, Fakes, consent, errors, make_assistant
from api_client import api_client

from aeroforge.ai import assistant as assistant_mod
from aeroforge.ai.providers.base import TurnAborted
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ConflictError

URL = "http://fake-model.invalid/v1"
PROVENANCE = "ai_hypothesis"


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def _endpoint(svc, fakes):
    """An assistant on the custom (OpenAI-compatible) endpoint, whose ``run_turn`` the test
    replaces; it never reaches a network (the transport refuses every request)."""
    (svc.home / "config.json").write_text(json.dumps({"assistant": {
        "custom": {"base_url": URL, "model": "fake-1"}}}))
    a = make_assistant(svc, fakes)
    a.drivers["custom"].transport = httpx.MockTransport(
        lambda r: httpx.Response(500, json={"error": "no network in this test"}))
    assert a.status()["provider"] == "custom"
    return a


def _run(a, timeout: float = 60.0, **kw: Any) -> list[dict[str, Any]]:
    """The turn's events, read on a thread so a hanging stream fails instead of blocking."""
    out: list[dict[str, Any]] = []
    t = threading.Thread(target=lambda: out.extend(a.chat("hi", **kw)), daemon=True)
    t.start()
    t.join(timeout)
    assert not t.is_alive(), f"the stream did not end: {out}"
    return out


def _one_done(ev: list[dict[str, Any]]) -> dict[str, Any]:
    dones = [e for e in ev if e["type"] == "done"]
    assert len(dones) == 1, ev
    assert ev[-1] is dones[0], ev
    assert dones[0]["provenance"] == PROVENANCE and dones[0]["ok"] is False, dones[0]
    return dones[0]


def _idle(a) -> None:
    """The turn is over: no session is left ``running`` (a new turn could start)."""
    end = time.monotonic() + 10
    while time.monotonic() < end and any(s.state == "running" for s in a.sessions.all()):
        time.sleep(0.05)
    assert [s.state for s in a.sessions.all() if s.state == "running"] == []


# --- setup before the driver runs ---------------------------------------------------------
def test_temp_directory_failure_still_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    real = tempfile.mkdtemp

    def mkdtemp(*args: Any, **kw: Any) -> str:
        if str(kw.get("prefix", "")).startswith("aeroforge-agent"):
            raise OSError(28, "No space left on device")
        return real(*args, **kw)

    monkeypatch.setattr(assistant_mod.tempfile, "mkdtemp", mkdtemp)
    ev = _run(a)
    _one_done(ev)
    assert errors(ev)[-1]["reason"] == "internal" and "No space" in errors(ev)[-1]["message"]
    _idle(a)


def test_private_directory_failure_removes_the_first_one(svc, fakes, monkeypatch, tmp_path):
    a = _endpoint(svc, fakes)
    real = tempfile.mkdtemp
    made: list[str] = []

    def mkdtemp(*args: Any, **kw: Any) -> str:
        if str(kw.get("prefix", "")).startswith("aeroforge-agent-private"):
            raise OSError(28, "No space left on device")
        d = real(*args, **kw)
        made.append(d)
        return d

    monkeypatch.setattr(assistant_mod.tempfile, "mkdtemp", mkdtemp)
    _one_done(_run(a))
    assert made and not any(os.path.exists(d) for d in made)
    _idle(a)


def test_chmod_failure_still_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    real = os.chmod

    def chmod(path: Any, *args: Any, **kw: Any) -> None:
        if "aeroforge-agent-private" in str(path):
            raise PermissionError(1, "Operation not permitted")
        real(path, *args, **kw)

    monkeypatch.setattr(assistant_mod.os, "chmod", chmod)
    ev = _run(a)
    _one_done(ev)
    assert errors(ev)[-1]["reason"] == "internal"
    _idle(a)


def test_bridge_register_failure_still_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)

    def register(gateway: Any) -> Any:
        raise RuntimeError("the bridge is closed")

    monkeypatch.setattr(a.bridge, "register", register)
    ev = _run(a)
    _one_done(ev)
    assert "the bridge is closed" in errors(ev)[-1]["message"]
    _idle(a)


def test_a_turn_thread_that_cannot_start_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    real_start = threading.Thread.start

    def start(self: threading.Thread) -> None:
        if self.name.startswith("aeroforge-agent-"):
            raise RuntimeError("can't start new thread")
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    ev = _run(a)
    _one_done(ev)
    assert "can't start new thread" in errors(ev)[-1]["message"]
    _idle(a)


# --- the driver's errors ------------------------------------------------------------------
def _driver_raises(a, monkeypatch, exc: BaseException) -> None:
    def run_turn(turn: Any, st: Any) -> Any:
        raise exc

    monkeypatch.setattr(a.drivers["custom"], "run_turn", run_turn)


def test_service_error_from_the_driver_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, ConflictError("the project changed"))
    ev = _run(a)
    _one_done(ev)
    assert [e["reason"] for e in errors(ev)] == ["conflict"], ev
    _idle(a)


def test_unexpected_exception_from_the_driver_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, KeyError("boom"))
    ev = _run(a)
    _one_done(ev)
    assert [e["reason"] for e in errors(ev)] == ["internal"], ev
    _idle(a)


class _Fatal(BaseException):
    """Not an Exception: escapes ``except Exception`` (like SystemExit)."""


def test_base_exception_from_the_driver_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    escaped: list[Any] = []  # the BaseException ends the worker thread after its cleanup
    monkeypatch.setattr(threading, "excepthook", lambda args: escaped.append(args.exc_type))
    _driver_raises(a, monkeypatch, _Fatal("bye"))
    ev = _run(a)
    _one_done(ev)
    assert errors(ev)[-1]["reason"] == "internal"
    _idle(a)
    for t in threading.enumerate():
        if t.name.startswith("aeroforge-agent-"):
            t.join(10)
    assert escaped == [_Fatal]


class _BrokenServiceError(ConflictError):
    """A ServiceError whose code cannot be read: its ``except ServiceError`` handler raises."""

    @property  # type: ignore[override]
    def code(self) -> str:
        raise RuntimeError("code unavailable")


def test_a_raising_service_error_handler_still_ends_with_one_done(svc, fakes, monkeypatch):
    # on main the handler's exception escaped the worker: no done, no end marker
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, _BrokenServiceError("x"))
    ev = _run(a)
    _one_done(ev)
    assert errors(ev)[-1]["reason"] == "internal"
    _idle(a)


def test_an_error_handler_that_raises_still_ends_with_one_done(svc, fakes, monkeypatch):
    # the stopped-turn path reads the session summary; if that raises, one done is sent.
    # (This one also passed before #192: the generic handler caught it. The ServiceError
    # handler above is the discriminating case.)
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, TurnAborted("protocol", "refused"))
    sess_cls = type(a.sessions)

    real_add = sess_cls.add

    def add(self: Any, s: Any) -> Any:
        def broken() -> Any:
            raise RuntimeError("summary failed")
        s.summary_light = broken
        return real_add(self, s)

    monkeypatch.setattr(sess_cls, "add", add)
    ev = _run(a)
    _one_done(ev)
    _idle(a)


def test_failing_cleanup_still_ends_with_done_and_frees_the_session(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, TurnAborted("error", "endpoint error"))
    real = a.bridge.register

    def register(gateway: Any) -> Any:
        token, _revoke = real(gateway)

        def revoke() -> None:
            _revoke()
            raise RuntimeError("revoke failed")

        return token, revoke

    monkeypatch.setattr(a.bridge, "register", register)
    _one_done(_run(a))
    _idle(a)  # sess.end_turn ran after the failing step


def test_an_event_after_done_is_dropped(svc, fakes, monkeypatch):
    # a late driver/agent event (here: one emitted during the cleanup, after done) never
    # follows the done in the stream
    a = _endpoint(svc, fakes)
    seen: dict[str, Any] = {}

    def run_turn(turn: Any, st: Any) -> Any:
        seen["turn"] = turn
        raise TurnAborted("error", "endpoint error")

    monkeypatch.setattr(a.drivers["custom"], "run_turn", run_turn)
    real = a.bridge.register

    def register(gateway: Any) -> Any:
        token, revoke = real(gateway)

        def late_revoke() -> None:
            seen["turn"].emit({"type": "text", "text": "late"})
            seen["turn"].emit({"type": "done", "ok": True, "provenance": PROVENANCE})
            revoke()

        return token, late_revoke

    monkeypatch.setattr(a.bridge, "register", register)
    ev = _run(a)
    _one_done(ev)
    assert not any(e.get("text") == "late" for e in ev), ev
    _idle(a)


# --- stops: refused tool, cancel, timeout, the agent dying --------------------------------
def test_a_refused_tool_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, TurnAborted("protocol", "the agent called bash"))
    ev = _run(a)
    d = _one_done(ev)
    assert [e["reason"] for e in errors(ev)] == ["protocol"] and "session" in d
    _idle(a)


def _driver_waits(a, monkeypatch) -> threading.Event:
    started = threading.Event()

    def run_turn(turn: Any, st: Any) -> Any:
        started.set()
        while not turn.cancelled.wait(0.05):
            pass
        raise TurnAborted("cancelled", "stopped")

    monkeypatch.setattr(a.drivers["custom"], "run_turn", run_turn)
    return started


def test_cancellation_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    started = _driver_waits(a, monkeypatch)
    out: list[dict[str, Any]] = []
    t = threading.Thread(target=lambda: out.extend(a.chat("hi")), daemon=True)
    t.start()
    assert started.wait(30)
    a.cancel(a.sessions.all()[0].id)
    t.join(30)
    assert not t.is_alive()
    _one_done(out)
    assert errors(out)[-1]["reason"] == "cancelled"
    _idle(a)


def test_wall_time_limit_ends_with_done(svc, fakes, monkeypatch):
    a = _endpoint(svc, fakes)
    a.update_settings({"limits": {"max_wall_s": 1}}, by=a.svc.local_session())
    _driver_waits(a, monkeypatch)
    ev = _run(a)
    _one_done(ev)
    assert errors(ev)[-1]["reason"] == "timeout"
    _idle(a)


@pytest.mark.parametrize("provider", ["claude", "codex", "antigravity"])
def test_the_agent_process_dying_mid_turn_ends_with_done(svc, fakes, provider):
    # a provider disconnect: the fake CLI exits abruptly during its turn
    fakes.install(CLI_NAMES[provider])
    fakes.script({"steps": [{"text": "working"}, {"exit": 3}]})
    a = make_assistant(svc, fakes)
    if provider == "antigravity":
        consent(a, provider)
    assert a.status()["provider"] == provider
    ev = _run(a)
    _one_done(ev)
    assert errors(ev), ev
    _idle(a)


def test_invalid_agent_policy_ends_with_one_labelled_done(svc, fakes):
    a = _endpoint(svc, fakes)
    doc = json.loads((svc.home / "config.json").read_text())
    (svc.home / "config.json").write_text(json.dumps({**doc,
                                                      "agent": {"max_cases_per_run": "3"}}))
    ev = _run(a)
    _one_done(ev)
    assert [e["reason"] for e in errors(ev)] == ["invalid_config"]


# --- the HTTP stream ----------------------------------------------------------------------
def _ndjson(text: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in text.splitlines() if x.strip()]


class _Scripted:
    """A stand-in assistant whose ``chat`` yields ``events`` and then raises ``exc``."""

    def __init__(self, events: list[dict[str, Any]], exc: BaseException | None) -> None:
        self.events, self.exc = events, exc
        self.cancelled: list[str] = []

    def chat(self, *args: Any, **kw: Any) -> Any:
        yield from self.events
        if self.exc is not None:
            raise self.exc

    def cancel(self, sid: str) -> dict[str, Any]:
        self.cancelled.append(sid)
        return {}

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(name)


SESSION = {"type": "session", "session": "s1"}


DONE = {"type": "done", "ok": True, "provenance": PROVENANCE}


@pytest.mark.parametrize("events,exc,want_error", [
    ([SESSION, {"type": "text", "text": "x"}], RuntimeError("pump broke"), True),
    ([SESSION], None, False),                       # an iterator that just stops
    ([SESSION, DONE], None, False),
    # after the done nothing more is sent: no late event, no error, no second done
    ([SESSION, DONE], RuntimeError("after done"), False),
    ([SESSION, DONE, {"type": "text", "text": "late"}, DONE], None, False),
])
def test_the_chat_stream_ends_with_exactly_one_done(svc, events, exc, want_error):
    fake = _Scripted(events, exc)
    app = create_app(svc, session=svc.local_session("alice"), assistant=fake)
    r = api_client(app).post("/api/assistant/chat", json={"message": "hi"})
    assert r.status_code == 200
    ev = [e for e in _ndjson(r.text) if e["type"] != "heartbeat"]
    dones = [e for e in ev if e["type"] == "done"]
    assert len(dones) == 1 and dones[0]["provenance"] == PROVENANCE, ev
    assert ev[-1] == dones[0], ev  # done is the last event
    assert any(e["type"] == "error" for e in ev) == want_error, ev
    if DONE not in events:
        assert ev[-1]["ok"] is False, ev


def test_turn_waits_for_both_directories_to_be_released(svc, fakes, monkeypatch):
    from aeroforge.project import fsutil

    a = _endpoint(svc, fakes)
    _driver_raises(a, monkeypatch, TurnAborted("error", "endpoint error"))
    remove = assistant_mod.shutil.rmtree
    attempts = {}

    def busy_once(path, *args, **kwargs):
        if os.path.basename(path).startswith("aeroforge-agent-"):
            attempts[path] = attempts.get(path, 0) + 1
            if attempts[path] == 1:
                error = PermissionError(13, "still in use")
                error.winerror = 32
                raise error
        return remove(path, *args, **kwargs)

    monkeypatch.setattr(fsutil, "_WINDOWS", True)
    monkeypatch.setattr(assistant_mod.shutil, "rmtree", busy_once)
    _one_done(_run(a))
    _idle(a)
    assert len(attempts) == 2
    assert all(n >= 2 and not os.path.exists(p) for p, n in attempts.items())
