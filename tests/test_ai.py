"""AI assistant against an in-process fake OpenAI-compatible endpoint (no real model)."""

from __future__ import annotations

import json

import httpx
import pytest
import service_toy_plugins as TP
from pydantic import ValidationError

from aeroforge.ai import AIConfig, Assistant, load_ai_config
from aeroforge.service import AeroForgeService, UnavailableError

URL = "http://fake-model.invalid/v1"


class FakeModel:
    """Scripted chat-completions server: replays ``turns`` (tool calls, then text)."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url == f"{URL}/chat/completions"
        body = json.loads(request.content)
        self.requests.append({"headers": dict(request.headers), "body": body})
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


def assistant(svc, fake, **cfg):
    config = AIConfig(enabled=True, base_url=URL, model="fake-1", **cfg)
    return Assistant(svc, config, transport=httpx.MockTransport(fake))


def test_tool_loop_and_labelling(svc):
    fake = FakeModel([
        {"role": "assistant", "content": None,
         "tool_calls": [tool_call(1, "get_results", {"project": "demo", "nodes": ["acc"]})]},
        {"role": "assistant", "content": "The area result is in the tool output."},
    ])
    reply = assistant(svc, fake).chat([{"role": "user", "content": "wing area?"}], project="demo")
    assert reply["provenance"] == "ai_hypothesis" and reply["model"] == "fake-1"
    (tc,) = reply["tool_calls"]
    assert tc["ok"] and tc["name"] == "get_results"
    q = tc["result"]["results"][0]["quantities"][0]
    assert q["unit"] == "m^2" and q["provenance"] == "analytical"
    first, second = fake.requests
    names = {t["function"]["name"] for t in first["body"]["tools"]}
    assert "propose_change" in names and "run_analyses" not in names and not any("approve" in n for n in names)
    assert "Never present your own estimates" in first["body"]["messages"][0]["content"]
    tool_msg = second["body"]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_1"
    assert "authorization" not in first["headers"]


def test_assistant_proposals_are_drafts_and_approval_is_impossible(svc):
    head = svc.open_project("demo")["head"]
    fake = FakeModel([
        {"role": "assistant", "content": None, "tool_calls": [
            tool_call(1, "propose_change", {"project": "demo", "message": "try", "edits": [
                {"op": "replace", "path": "/mass/items/pilot/mass", "value": "75 kg"}]}),
            tool_call(2, "approve_revision", {"project": "demo", "revision": head}),
            tool_call(3, "run_analyses", {"project": "demo"}),
        ]},
        {"role": "assistant", "content": "done"},
    ])
    reply = assistant(svc, fake).chat([{"role": "user", "content": "change it"}])
    ok, approve, run = reply["tool_calls"]
    assert ok["ok"] and ok["result"]["revision"]["author_kind"] == "ai_agent"
    assert ok["result"]["revision"]["status"] == "draft"
    assert not approve["ok"] and approve["result"]["error"]["code"] == "not_found"
    assert not run["ok"] and run["result"]["error"]["code"] == "permission_denied"
    assert svc.open_project("demo")["head"] == head


def test_api_key_comes_from_named_env_var(svc, monkeypatch):
    fake = FakeModel([{"role": "assistant", "content": "hi"}])
    a = assistant(svc, fake, api_key_env="AEROFORGE_TEST_KEY")
    with pytest.raises(UnavailableError):
        a.chat([{"role": "user", "content": "x"}])
    monkeypatch.setenv("AEROFORGE_TEST_KEY", "sk-test-not-a-real-key")
    a.chat([{"role": "user", "content": "x"}])
    assert fake.requests[0]["headers"]["authorization"] == "Bearer sk-test-not-a-real-key"
    assert a.status()["api_key_present"] is True


def test_config_rules(tmp_path):
    assert AIConfig().enabled is False and AIConfig().base_url is None
    with pytest.raises(ValidationError):
        AIConfig(enabled=True)  # no endpoint
    with pytest.raises(ValidationError, match="secrets must not be stored"):
        AIConfig.model_validate({"api_key": "sk-x"})
    with pytest.raises(ValidationError):
        AIConfig(api_key_env="not a var")
    with pytest.raises(ValidationError):
        AIConfig(enabled=True, base_url="file:///etc/passwd", model="m")
    (tmp_path / "config.json").write_text(json.dumps({"assistant": {
        "enabled": True, "base_url": URL, "model": "m", "permissions": {"tier": "read"}}}))
    c = load_ai_config(tmp_path)
    assert c.enabled and c.permissions.tier == "read"


def test_endpoint_errors_are_unavailable(svc):
    def broken(request):
        return httpx.Response(500, json={"error": "boom"})

    a = Assistant(svc, AIConfig(enabled=True, base_url=URL, model="m"),
                  transport=httpx.MockTransport(broken))
    with pytest.raises(UnavailableError, match="model endpoint error"):
        a.chat([{"role": "user", "content": "x"}])


def test_tool_round_limit(svc):
    loop = {"role": "assistant", "content": None,
            "tool_calls": [tool_call(1, "list_projects", {})]}
    fake = FakeModel([loop] * 5)
    with pytest.raises(UnavailableError, match="tool rounds"):
        assistant(svc, fake, max_tool_rounds=2).chat([{"role": "user", "content": "x"}])
