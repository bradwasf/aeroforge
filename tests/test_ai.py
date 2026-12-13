"""Assistant settings, migration, provider choice and the custom (OpenAI-compatible) endpoint.

The custom endpoint runs against an in-process fake ``/chat/completions`` server (no real
model); agent-CLI providers are covered by test_ai_agents.py with fake CLIs.
"""

from __future__ import annotations

import json
import logging

import httpx
import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes, done, errors, make_assistant, run_chat

from aeroforge.ai import NOT_CONNECTED, AssistantConfig, load_config, migrate, save_config
from aeroforge.ai.providers import PREFERENCE_ORDER
from aeroforge.service import AeroForgeService

URL = "http://fake-model.invalid/v1"


class FakeModel:
    """Scripted chat-completions server: replays ``turns`` (tool calls, then text)."""

    def __init__(self, turns, status=200):
        self.turns = list(turns)
        self.status = status
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{URL}/chat/completions"
        body = json.loads(request.content)
        self.requests.append({"headers": dict(request.headers), "body": body})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "boom"})
        msg = self.turns.pop(0)
        return httpx.Response(200, json={"choices": [{"index": 0, "message": msg}]})


def tool_call(i, name, args):
    return {"id": f"call_{i}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = s.local_session("alice")
    s.create_project("Demo", model=TP.model_dict(), template="auto", by=me)
    s.run_analyses("demo", by=me, wait=True, timeout=60)
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def custom_assistant(svc, fakes, fake, **custom):
    (svc.home / "config.json").write_text(json.dumps({"assistant": {
        "custom": {"base_url": URL, "model": "fake-1", **custom}}}))
    a = make_assistant(svc, fakes)
    a.drivers["custom"].transport = httpx.MockTransport(fake)
    return a


# --- settings and migration ---------------------------------------------------------------
def test_defaults_need_no_configuration(tmp_path):
    c = load_config(tmp_path)
    assert c.provider is None and c.tier == "agent" and c.custom is None
    assert c.limits.max_tool_calls == 200 and c.limits.max_wall_s == 3600
    assert "enabled" not in AssistantConfig.model_fields


@pytest.mark.parametrize("old,expect", [
    ({"enabled": True, "base_url": URL, "model": "m", "api_key_env": "K", "timeout_s": 30,
      "max_tool_rounds": 4, "temperature": 0.2, "permissions": {"tier": "execute"}},
     {"provider": "custom", "tier": "propose",
      "custom": {"base_url": URL, "model": "m", "api_key_env": "K", "timeout_s": 30,
                 "temperature": 0.2}}),
    ({"enabled": False, "base_url": URL, "model": "m"},
     {"custom": {"base_url": URL, "model": "m"}}),
    ({"enabled": False}, {}),
    ({"enabled": True}, {}),  # used to be refused (no endpoint): now simply dropped
    ({"permissions": {"tier": "agent"}}, {"tier": "agent"}),
])
def test_migration_of_old_single_endpoint_config(tmp_path, old, expect):
    assert migrate(old) == expect
    (tmp_path / "config.json").write_text(json.dumps({"assistant": old, "agent": {"tier": "read"}}))
    c = load_config(tmp_path)  # never fails on the old shape
    assert c.provider == expect.get("provider")
    save_config(tmp_path, c)
    doc = json.loads((tmp_path / "config.json").read_text())
    assert doc["agent"] == {"tier": "read"}  # other sections kept
    assert "enabled" not in doc["assistant"] and "base_url" not in doc["assistant"]
    assert load_config(tmp_path) == c


@pytest.mark.parametrize("bad", [
    {"custom": {"base_url": URL, "model": "m", "api_key": "sk-x"}},
    {"providers": {"claude": {"token": "x"}}},
    {"API_KEY": "x"},
    {"custom": {"base_url": URL, "model": "m", "api_key_env": "lower case"}},
    {"custom": {"base_url": "file:///etc/passwd", "model": "m"}},
    {"providers": {"claude": {"binary_path": "relative/claude"}}},
    {"providers": {"nope": {}}},
    {"provider": "nope"},
    {"tier": "execute"},
])
def test_settings_refuse_secrets_and_bad_values(bad):
    with pytest.raises(ValueError):
        AssistantConfig.model_validate(migrate(bad))


def test_broken_settings_do_not_break_the_app(svc, fakes, caplog):
    (svc.home / "config.json").write_text(json.dumps({"assistant": {"providers": {"x": 1}}}))
    with caplog.at_level(logging.DEBUG, logger="aeroforge"):
        a = make_assistant(svc, fakes)
        st = a.status()
    assert st["settings_error"] and st["available"] is False
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# --- quiet when nothing is installed ---------------------------------------------------------
def test_no_agent_installed_is_quiet(svc, fakes, caplog):
    with caplog.at_level(logging.DEBUG):
        a = make_assistant(svc, fakes)
        st = a.status()
        ev = run_chat(a, "hello")
    assert st["available"] is False and st["provider"] is None
    assert st["message"] == NOT_CONNECTED
    assert {p["id"] for p in st["providers"]} == {
        "claude", "codex", "opencode", "antigravity", "gemini", "cursor", "custom"}
    assert not any(p["found"] for p in st["providers"])
    assert errors(ev)[0]["reason"] == "no_provider" and errors(ev)[0]["message"] == NOT_CONNECTED
    assert done(ev)["ok"] is False
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert st["preference_order"] == list(PREFERENCE_ORDER)


# --- custom endpoint ------------------------------------------------------------------------
def test_custom_endpoint_tool_loop_and_labelling(svc, fakes):
    fake = FakeModel([
        {"role": "assistant", "content": None,
         "tool_calls": [tool_call(1, "get_results", {"project": "demo", "nodes": ["acc"]})]},
        {"role": "assistant", "content": "The area result is in the tool output."},
    ])
    a = custom_assistant(svc, fakes, fake)
    assert a.status()["provider"] == "custom"  # the only usable provider
    ev = run_chat(a, "wing area?", project="demo", mode="propose")
    end = done(ev)
    assert end["ok"] and end["provenance"] == "ai_hypothesis" and end["model"] == "fake-1"
    (tc,) = [e for e in ev if e["type"] == "tool_call"]
    assert tc["ok"] and tc["name"] == "get_results"
    first, second = fake.requests
    names = {t["function"]["name"] for t in first["body"]["tools"]}
    assert "propose_change" in names and "run_analyses" not in names
    assert "create_project" not in names and not any("approve" in n for n in names)
    sys_msg = first["body"]["messages"][0]["content"]
    assert "Never present your own estimates" in sys_msg and "Propose-only" in sys_msg
    tool_msg = second["body"]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_1"
    assert json.loads(tool_msg["content"])["results"][0]["quantities"][0]["unit"] == "m^2"
    assert "authorization" not in first["headers"]


def test_custom_endpoint_agent_mode_is_default_and_bounded(svc, fakes):
    head = svc.open_project("demo")["head"]
    fake = FakeModel([
        {"role": "assistant", "content": None, "tool_calls": [
            tool_call(1, "apply_change", {"project": "demo", "message": "lighter pilot",
                                          "edits": [{"op": "replace",
                                                     "path": "/mass/items/pilot/mass",
                                                     "value": "75 kg"}]}),
            tool_call(2, "approve_revision", {"project": "demo", "revision": head}),
        ]},
        {"role": "assistant", "content": "done"},
    ])
    a = custom_assistant(svc, fakes, fake)
    ev = run_chat(a, "make the pilot lighter")
    names = {t["function"]["name"] for t in fake.requests[0]["body"]["tools"]}
    assert {"create_project", "apply_change", "run_analyses"} <= names
    assert not any("approve" in n for n in names)
    calls = [e for e in ev if e["type"] == "tool_call"]
    # approve_revision is not a tool at all: refused, and the refusal is visible
    assert [(c["name"], c["ok"], c["error"]) for c in calls] == [
        ("apply_change", True, None), ("approve_revision", False, "not_found")]
    rev = next(e for e in ev if e["type"] == "revision")
    assert rev["status"] == "agent_applied"
    info = svc.open_project("demo")
    assert info["head"] != head and info["head_status"] == "agent_applied"


def test_custom_endpoint_api_key_from_named_env_var(svc, fakes, monkeypatch):
    fake = FakeModel([{"role": "assistant", "content": "hi"}])
    a = custom_assistant(svc, fakes, fake, api_key_env="AEROFORGE_TEST_KEY")
    monkeypatch.delenv("AEROFORGE_TEST_KEY", raising=False)
    st = {p["id"]: p for p in a.refresh()["providers"]}["custom"]
    assert st["auth"] == "signed_out" and not st["usable"]
    monkeypatch.setenv("AEROFORGE_TEST_KEY", "sk-test-not-a-real-key")
    a.refresh()
    ev = run_chat(a, "x")
    assert done(ev)["ok"]
    assert fake.requests[0]["headers"]["authorization"] == "Bearer sk-test-not-a-real-key"
    assert "sk-test" not in json.dumps(a.status())


def test_custom_endpoint_errors_and_limits(svc, fakes):
    a = custom_assistant(svc, fakes, FakeModel([], status=500))
    ev = run_chat(a, "x")
    assert errors(ev)[0]["reason"] == "error" and "endpoint error" in errors(ev)[0]["message"]
    loop = {"role": "assistant", "content": None,
            "tool_calls": [tool_call(1, "list_projects", {})]}
    a = custom_assistant(svc, fakes, FakeModel([loop] * 5))
    a.update_settings({"limits": {"max_tool_calls": 2}}, by=a.svc.local_session())
    ev = run_chat(a, "x")
    assert errors(ev)[-1]["reason"] == "limit"
    assert [e for e in ev if e["type"] == "limit"]
    assert len([e for e in ev if e["type"] == "tool_call"]) == 2
