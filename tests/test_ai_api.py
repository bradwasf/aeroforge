"""HTTP API of the assistant: status, re-scan, settings, NDJSON chat, sessions, cancel, undo."""

from __future__ import annotations

import json
import threading
import time

import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes, make_assistant
from api_client import api_client

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService

EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "79 kg"}]


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


@pytest.fixture
def client(svc, fakes):
    a = make_assistant(svc, fakes)
    app = create_app(svc, session=svc.local_session("alice"), assistant=a)
    c = api_client(app)
    c.assistant = a  # type: ignore[attr-defined]
    return c


def ndjson(text: str) -> list[dict]:
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def test_status_refresh_and_settings(client, fakes, svc):
    st = client.get("/api/assistant").json()
    assert st["available"] is False and st["message"].startswith("No AI agent found")
    fakes.install("claude", "codex")
    st = client.post("/api/assistant/providers/refresh").json()
    assert st["provider"] == "claude" and st["default_mode"] == "agent"
    codex = {p["id"]: p for p in st["providers"]}["codex"]
    assert codex["found"] and codex["enabled"] and codex["tools_restricted"] == "full"
    r = client.put("/api/assistant/settings", json={"provider": "codex", "tier": "propose"})
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "codex" and r.json()["default_mode"] == "propose"
    r = client.put("/api/assistant/settings", json={"providers": {"codex": {"enabled": False}}})
    st = r.json()
    assert st["provider"] == "claude" and st["chosen"] == "codex" and st["automatic"]
    codex = {p["id"]: p for p in st["providers"]}["codex"]
    assert codex["message"] == "Found, but switched off in the assistant panel."
    doc = json.loads((svc.home / "config.json").read_text())["assistant"]
    assert doc == {"provider": "codex", "tier": "propose",
                   "providers": {"codex": {"enabled": False}}}
    bad = client.put("/api/assistant/settings", json={"providers": {"claude": {"token": "x"}}})
    assert bad.status_code == 422
    assert client.put("/api/assistant/settings", json={"enabled": True}).status_code == 422


def test_antigravity_consent_route(client, fakes, svc):
    (agy,) = fakes.install("agy")
    st = client.post("/api/assistant/providers/refresh").json()
    ag = {p["id"]: p for p in st["providers"]}["antigravity"]
    assert ag["found"] and ag["consent_required"] and not ag["consented"] and not ag["usable"]
    assert not st["available"] and st["message"].startswith("No AI agent is ready.")
    assert "consent" in st["message"] and "can run commands" in ag["consent_text"]
    install = ag["install_id"]
    # consent is never written through the settings route
    r = client.put("/api/assistant/settings",
                   json={"providers": {"antigravity": {"consent": install}}})
    assert r.status_code == 422 and "consent" in r.text
    # it must name the binary the panel showed
    r = client.post("/api/assistant/providers/antigravity/consent", json={"install_id": "0" * 16})
    assert r.status_code == 422 and r.json()["error"]["details"]["install_id"] == install
    assert client.post("/api/assistant/providers/claude/consent",
                       json={"install_id": install}).status_code == 422
    r = client.post("/api/assistant/providers/antigravity/consent", json={"install_id": install})
    assert r.status_code == 200, r.text
    ag = {p["id"]: p for p in r.json()["providers"]}["antigravity"]
    assert ag["consented"] and ag["usable"] and r.json()["provider"] == "antigravity"
    doc = json.loads((svc.home / "config.json").read_text())["assistant"]
    assert doc["providers"]["antigravity"] == {"consent": install}
    # resetting the provider's preferences keeps the consent
    client.put("/api/assistant/settings", json={"providers": {"antigravity": None}})
    doc = json.loads((svc.home / "config.json").read_text())["assistant"]
    assert doc["providers"]["antigravity"] == {"consent": install}
    # a changed binary asks again
    agy.write_text(agy.read_text() + "\n# updated\n", encoding="utf-8")
    st = client.post("/api/assistant/providers/refresh").json()
    ag = {p["id"]: p for p in st["providers"]}["antigravity"]
    assert ag["install_id"] != install and not ag["consented"] and not ag["usable"]
    assert "asked again" in ag["message"]
    r = client.post("/api/assistant/providers/antigravity/consent",
                    json={"install_id": ag["install_id"]})
    assert {p["id"]: p for p in r.json()["providers"]}["antigravity"]["usable"]
    r = client.delete("/api/assistant/providers/antigravity/consent")
    assert not {p["id"]: p for p in r.json()["providers"]}["antigravity"]["consented"]


def test_chat_streams_ndjson_and_session_undo(client, fakes, svc):
    fakes.install("claude")
    fakes.script({"steps": [
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "x"}},
        {"text": "applied"}]})
    head = svc.head_of("demo")
    r = client.post("/api/assistant/chat", json={"message": "lighter pilot", "project": "demo"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    ev = ndjson(r.text)
    assert ev[0]["type"] == "session" and ev[0]["mode"] == "agent"
    assert ev[-1]["type"] == "done" and ev[-1]["ok"] and ev[-1]["provenance"] == "ai_hypothesis"
    sid = ev[0]["session"]
    assert svc.head_of("demo") != head
    rev = client.get(f"/api/projects/demo/revisions/{svc.head_of('demo')}")
    if rev.status_code == 200:
        assert rev.json()["status"] == "agent_applied"
    assert client.get("/api/projects/demo").json()["head_status"] == "agent_applied"
    s = client.get(f"/api/assistant/sessions/{sid}").json()
    assert s["touched_projects"] == ["demo"] and s["tool_calls"] == 1
    assert [a["type"] for a in s["activity"]].count("revision") == 1
    u = client.post(f"/api/assistant/sessions/{sid}/undo").json()
    assert u["restored"] == [{"project": "demo", "head": head}]
    assert svc.head_of("demo") == head
    assert client.get("/api/assistant/sessions/nope").status_code == 404


def test_chat_validation_and_no_provider(client):
    assert client.post("/api/assistant/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/assistant/chat", json={"message": "x", "mode": "god"}).status_code == 422
    assert client.post("/api/assistant/chat", json={"message": "x", "session": "nope"}).status_code == 404
    ev = ndjson(client.post("/api/assistant/chat", json={"message": "x"}).text)
    assert ev[0]["reason"] == "no_provider"


def test_cancel_endpoint_stops_the_agent(client, fakes):
    fakes.install("claude")
    fakes.script({"steps": [{"spawn_sleeper": True}, {"sleep": 120}]})
    out = {}
    t = threading.Thread(target=lambda: out.update(
        r=client.post("/api/assistant/chat", json={"message": "work"})))
    t.start()
    fakes.wait_log("sleeper")
    sid = next(s.id for s in client.assistant.sessions.all())
    t0 = time.monotonic()
    assert client.post(f"/api/assistant/sessions/{sid}/cancel").status_code == 200
    t.join(30)
    assert time.monotonic() - t0 < 30
    ev = ndjson(out["r"].text)
    assert [e for e in ev if e["type"] == "error"][-1]["reason"] == "cancelled"


def test_delete_created_needs_the_session_and_trashes(client, fakes, svc):
    fakes.install("claude")
    fakes.script({"steps": [{"call": "create_project", "args": {
        "name": "New", "project_id": "newplane", "model": TP.model_dict()}}]})
    ev = ndjson(client.post("/api/assistant/chat", json={"message": "new plane"}).text)
    sid = ev[0]["session"]
    assert svc.project_exists("newplane")
    r = client.post(f"/api/assistant/sessions/{sid}/delete-created", json={"projects": ["demo"]})
    assert r.status_code == 409 and svc.project_exists("demo")
    r = client.post(f"/api/assistant/sessions/{sid}/delete-created", json={"projects": ["newplane"]})
    assert r.status_code == 200 and not svc.project_exists("newplane")


def test_unreadable_project_is_a_typed_422_on_assistant_routes(client, fakes, svc):
    """Like every project route (RW21): a project whose project.json does not load is
    ``422 project_unreadable`` with the problem escaped, never a 500; undo restores what it
    can, stays retryable and works once the project is repaired."""
    fakes.install("claude")
    fakes.script({"steps": [
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "x"}},
        {"call": "create_project", "args": {
            "name": "New", "project_id": "newplane", "model": TP.model_dict()}}]})
    head = svc.head_of("demo")
    ev = ndjson(client.post("/api/assistant/chat", json={"message": "go", "project": "demo"}).text)
    assert ev[-1]["ok"], ev
    sid = ev[0]["session"]
    pj = svc.projects_dir / "demo" / "project.json"
    good = pj.read_text()
    pj.write_text("{\x1b[2J\x9b31m")

    r = client.post("/api/assistant/chat", json={"message": "x", "project": "demo"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "project_unreadable"
    assert "\x1b" not in r.text and "\x9b" not in r.text

    r = client.post(f"/api/assistant/sessions/{sid}/undo")
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "project_unreadable" and "\x1b" not in r.text
    assert err["details"]["restored"] == []
    assert [e["project"] for e in err["details"]["errors"]] == ["demo"]

    npj = svc.projects_dir / "newplane" / "project.json"
    ngood = npj.read_text()
    npj.write_text("[]")
    r = client.post(f"/api/assistant/sessions/{sid}/delete-created",
                    json={"projects": ["newplane"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "project_unreadable"
    assert svc.project_exists("newplane")

    pj.write_text(good)
    npj.write_text(ngood)
    u = client.post(f"/api/assistant/sessions/{sid}/undo")
    assert u.status_code == 200, u.text
    assert u.json()["restored"] == [{"project": "demo", "head": head}]
    assert u.json()["created"] == ["newplane"] and svc.head_of("demo") == head
