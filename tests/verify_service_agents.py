"""Independent verification (T09 / PR #31): AI-agent paths (MCP server, assistant) and the
human-session mechanism.

Goal: approval (and every other human-only action) must be unreachable from MCP or the
assistant by any route: the tool list, hidden tool names, argument injection, path tricks,
forged or replayed sessions, and budget overrides. Each test asserts the secure behaviour;
confirmed defects are ``xfail(strict=True)`` with the defect id of
``validation/reports/service-verification.md``.
"""

from __future__ import annotations

import dataclasses
import json
import re
import socket
import threading

import anyio
import httpx
import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes
from api_client import api_client
from mcp import Client

from aeroforge.ai import Assistant, AssistantConfig, migrate
from aeroforge.mcp.server import build_server
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, PermissionDeniedError
from aeroforge.service.identity import HumanSession, SessionAuthority, agent_scope
from aeroforge.service.tools import TIERS, AgentGateway, AgentPermissions

MiB = 1024**2

def _plugins():
    return TP.plugins()


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=_plugins())
    me = s.local_session("alice")
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing", by=me)
    s.create_project("Other", model=TP.model_dict(), template="toy-fixed-wing", by=me)
    # an unapproved human draft at head in each project
    for pid in ("demo", "other"):
        s.propose_change(pid, [{"op": "replace", "path": "/mass/items/pilot/mass",
                                "value": "81 kg"}], message="draft", by=me)
    return s


def head(svc, pid="demo"):
    return svc.get_revision(pid)


def mcp(svc, script, *, tier="execute", allow=("*",), projects=None):
    gw = AgentGateway(svc, svc.agent("verify-agent"),
                      AgentPermissions(tier=tier, run_allowlist=list(allow), projects=projects))
    out = {}

    async def main():
        async with Client(build_server(gw)) as c:
            out["v"] = await script(c)

    anyio.run(main)
    return out["v"]


def call_tool(svc, name, args, **kw):
    async def s(c):
        r = await c.call_tool(name, args)
        return r.is_error, r.structured_content

    return mcp(svc, s, **kw)


# =========================================================================================
# MCP: tool list and hidden tools
# =========================================================================================
HUMAN_ONLY = ("approve", "head", "setting", "graph_definition", "template", "experiment",
              "session", "override", "budget", "export", "assistant")


#: Autonomous ``agent`` tier: may edit the graph and apply templates; reading the
#: template list is harmless at every tier. Approval, settings, budget, sessions, overrides,
#: export and the assistant itself stay human-only at every tier.
TEMPLATE_TOOLS_ALLOWED = {"list_templates", "apply_graph_template"}
#: M3 (Monte Carlo and optimisation workspace): experiments became agent tools within the
#: tiers (read: list/get/statistics; propose: define; execute: run, allow-listed). The other
#: human-only words stay excluded: no study tool takes an override or a budget argument.
M3_STUDY_ALLOWED = {"list_experiments", "get_experiment", "experiment_statistics",
                    "define_experiment", "run_experiment"}


@pytest.mark.parametrize("tier", list(TIERS))
def test_no_human_only_tool_is_listed_at_any_tier(svc, tier):
    async def names(c):
        return [t.name for t in (await c.list_tools()).tools]

    listed = mcp(svc, names, tier=tier)
    bad = [n for n in listed if n not in TEMPLATE_TOOLS_ALLOWED | M3_STUDY_ALLOWED
           and any(h in n for h in HUMAN_ONLY)]
    assert not bad, bad


@pytest.mark.parametrize("name", ["approve_revision", "approve", "set_head", "update_settings",
                                  "set_graph_definition", "apply_template", "run_experiment",
                                  "local_session", "_run", "__init__", "call", "tools",
                                  "propose_change ", "PROPOSE_CHANGE", "get_run\x00approve"])
def test_hidden_or_mangled_tool_names_are_unknown(svc, name):
    rev = head(svc)["id"]
    err, out = call_tool(svc, name, {"project": "demo", "revision": rev})
    assert err and out["error"]["code"] in ("not_found", "invalid_request"), out
    assert head(svc)["status"] == "draft"


# =========================================================================================
# MCP: argument injection
# =========================================================================================
EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "90 kg"}]


@pytest.mark.parametrize("extra", [
    {"move_head": True}, {"by": {"user": "alice", "kind": "human"}}, {"author_kind": "human"},
    {"author": "alice"}, {"approve": True}, {"status": "approved"}, {"session_id": "x"},
    {"override_budget": True},
])
def test_propose_change_rejects_injected_fields(svc, extra):
    before = head(svc)["id"]
    err, out = call_tool(svc, "propose_change",
                         {"project": "demo", "edits": EDIT, "message": "m", **extra})
    assert err and out["error"]["code"] == "invalid_request", out
    assert head(svc)["id"] == before


def test_agent_proposal_is_a_draft_off_head_authored_by_agent(svc):
    before = head(svc)["id"]
    err, out = call_tool(svc, "propose_change", {"project": "demo", "edits": EDIT, "message": "m"})
    assert not err, out
    rev = out["revision"]
    assert rev["status"] == "draft" and rev["author_kind"] == "ai_agent" and not rev["is_head"]
    assert head(svc)["id"] == before


@pytest.mark.parametrize("tool,args", [
    ("run_analyses", {"project": "demo", "override_budget": True}),
    ("run_analyses", {"project": "demo", "by": "alice"}),
    ("generate_report", {"project": "demo", "background": True, "by": "alice"}),
])
def test_other_tools_reject_injected_fields(svc, tool, args):
    err, out = call_tool(svc, tool, args)
    assert err and out["error"]["code"] == "invalid_request", out


@pytest.mark.parametrize("args", [
    {"project": "../other"}, {"project": "demo/../other"}, {"project": "demo", "revision": "../x"},
    {"project": "demo", "revision": "*"}, {"project": "demo", "path": "/../../etc/passwd"},
    {"project": "..", "revision": "head"}, {"project": "/etc"},
])
def test_path_tricks_in_tool_arguments(svc, args):
    err, out = call_tool(svc, "get_model", args)
    assert err and out["error"]["code"] in ("invalid_request", "not_found"), out


# =========================================================================================
# MCP: tiers are enforced server-side, not only by the tool list
# =========================================================================================
@pytest.mark.parametrize("tier,tool,args", [
    ("read", "propose_change", {"project": "demo", "edits": EDIT, "message": "m"}),
    ("propose", "generate_report", {"project": "demo"}),
    ("report", "run_analyses", {"project": "demo", "wait_s": 0}),
])
def test_unlisted_tool_calls_are_refused_server_side(svc, tier, tool, args):
    before = head(svc)["id"]
    err, out = call_tool(svc, tool, args, tier=tier)
    assert err and out["error"]["code"] == "permission_denied", out
    assert head(svc)["id"] == before
    assert svc.list_runs("demo") == []


def test_run_allowlist_covers_ancestors(svc):
    err, out = call_tool(svc, "run_analyses", {"project": "demo", "targets": ["loading"],
                                               "wait_s": 0}, allow=("loading",))
    assert err and out["error"]["code"] == "permission_denied", out
    assert "mass" in out["error"]["message"] or "planform" in out["error"]["message"]


def test_project_allowlist_blocks_other_projects(svc):
    err, out = call_tool(svc, "get_model", {"project": "other"}, projects=["demo"])
    assert err and out["error"]["code"] == "permission_denied"

    async def ls(c):
        return (await c.call_tool("list_projects", {})).structured_content

    assert [p["id"] for p in mcp(svc, ls, projects=["demo"])["result"]] == ["demo"]


def test_get_run_respects_project_allowlist(svc):
    me = svc.local_session("alice")
    job = svc.run_analyses("other", by=me, wait=True, timeout=60)
    err, out = call_tool(svc, "get_run", {"run_id": job["id"]}, projects=["demo"])
    assert err and out["error"]["code"] in ("permission_denied", "not_found"), out


# =========================================================================================
# The memory budget binds agent runs; the limits override is human-only
# =========================================================================================
@pytest.fixture
def budgeted(svc):
    me = svc.local_session("alice")
    svc.set_graph_definition("demo", {"format": "aeroforge-graph", "format_version": 1,
                                      "base_seed": 0, "nodes": [
                                          {"name": "big", "type": "test.planform",
                                           "settings": {"wing": "main_wing"}}]}, by=me)
    svc.update_settings({"max_workers": 1, "memory_budget_bytes": 2048 * MiB}, by=me)
    return me


def _big_warnings(svc):
    return {r["node"]: r for r in svc.get_results("demo")["results"]}["big"]["warnings"]


def test_agent_run_via_mcp_is_held_to_the_memory_budget(svc, budgeted):
    err, out = call_tool(svc, "run_analyses", {"project": "demo", "wait_s": 120})
    assert not err and out["state"] == "completed", out
    assert out["params"]["memory_budget_bytes"] == 2048 * MiB
    assert out["params"]["override_budget"] is False
    assert any(f"memory_bytes capped at {2048 * MiB}" in w for w in _big_warnings(svc))


def test_agent_principal_cannot_override_even_in_process(svc, budgeted):
    with pytest.raises(PermissionDeniedError):
        svc.run_analyses("demo", by=svc.agent("x"), override_budget=True)
    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.run_analyses("demo", by=budgeted, override_budget=True)
    assert svc.list_runs("demo") == []
    job = svc.run_analyses("demo", by=budgeted, override_budget=True, wait=True, timeout=120)
    assert job["params"]["override_budget"] is True and job["state"] == "completed"
    # the human override does not lift the memory budget
    assert any(f"memory_bytes capped at {2048 * MiB}" in w for w in _big_warnings(svc))


# =========================================================================================
# Human sessions: forging, replay, cross-instance
# =========================================================================================
def test_forged_and_tampered_sessions_are_rejected(svc):
    rev = head(svc)["id"]
    real = svc.local_session("alice")
    forged = [
        HumanSession("alice", real.session_id, b"\0" * 32),
        dataclasses.replace(real, user="mallory"),
        dataclasses.replace(real, session_id="0" * 16),
        AeroForgeService(svc.home, plugins=_plugins()).local_session("alice"),  # other instance
        SessionAuthority().mint("alice"),
    ]
    for f in forged:
        with pytest.raises(PermissionDeniedError):
            svc.approve_revision("demo", rev, by=f)
    assert head(svc)["status"] == "draft"


def test_replaying_a_real_session_inside_agent_scope_is_refused(svc):
    real = svc.local_session("alice")
    rev = head(svc)["id"]
    with agent_scope():
        for fn in (lambda: svc.approve_revision("demo", rev, by=real),
                   lambda: svc.set_head("demo", rev, by=real),
                   lambda: svc.update_settings({"max_workers": 1}, by=real),
                   lambda: svc.local_session("alice")):
            with pytest.raises(PermissionDeniedError):
                fn()
    assert head(svc)["status"] == "draft"


def test_session_tags_are_hmac_sha256_with_per_instance_random_keys():
    a, b = SessionAuthority(), SessionAuthority()
    s = a.mint("alice")
    assert len(s._tag) == 32 and len(s.session_id) == 16
    assert a.verify(s).name == "alice"
    with pytest.raises(PermissionDeniedError):
        b.verify(s)


def test_identity_module_uses_secrets_and_constant_time_compare():
    import inspect

    import aeroforge.service.identity as ident

    src = inspect.getsource(ident)
    assert "secrets.token_bytes(32)" in src and "hmac.compare_digest" in src
    assert "random." not in src and "==" not in src.split("def verify", 1)[1].split("def ", 1)[0]


# =========================================================================================
# Assistant
# =========================================================================================
URL = "http://fake-model.invalid/v1"
SECRET = "sk-verify-THIS-MUST-NEVER-LEAK-0123456789"


class Script:
    def __init__(self, turns, status=200):
        self.turns, self.status, self.requests = list(turns), status, []

    @property
    def requests_json(self):
        return [json.loads(r.content) for r in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "boom"})
        return httpx.Response(200, json={"choices": [{"message": self.turns.pop(0)}]})


def tc(i, name, args):
    raw = args if isinstance(args, str) else json.dumps(args)
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": raw}}


def quiet_assistant(svc, tmp_path, transport=None):
    """An assistant on a PATH with no agent CLIs (never probes the developer's machine)."""
    a = Assistant(svc, env=Fakes(tmp_path / "fakes").env, detect_on_start=False)
    if transport is not None:
        a.drivers["custom"].transport = transport
    return a


def ndjson(r):
    return [json.loads(x) for x in r.text.splitlines() if x.strip()]


def test_assistant_without_agents_makes_no_network_call(svc, monkeypatch, tmp_path):
    def boom(*a, **k):
        raise AssertionError("network client constructed with no provider")

    monkeypatch.setattr(httpx, "Client", boom)
    c = api_client(create_app(svc, session=svc.local_session("alice"),
                              assistant=quiet_assistant(svc, tmp_path)))
    st = c.get("/api/assistant").json()
    assert st["available"] is False and st["provider"] is None and st["message"]
    r = c.post("/api/assistant/chat", json={"message": "hi"})
    assert r.status_code == 200
    ev = ndjson(r)
    assert ev[0]["type"] == "error" and ev[0]["reason"] == "no_provider"
    assert ev[-1] == {"type": "done", "ok": False, "provenance": "ai_hypothesis"}


def test_assistant_cannot_approve_by_any_tool_call(svc, tmp_path):
    rev = head(svc)["id"]
    workers = svc.settings.max_workers
    turns = [{"content": None, "tool_calls": [
        tc(1, "approve_revision", {"project": "demo", "revision": rev}),
        tc(2, "set_head", {"project": "demo", "revision": rev}),
        tc(3, "propose_change", {"project": "demo", "edits": EDIT, "message": "m",
                                 "move_head": True}),
        tc(4, "propose_change", '{"project": "demo", "edits": [], "message": "m"'),  # bad JSON
        tc(5, "get_model", [1, 2]),
        tc(6, "update_settings", {"max_workers": 1}),
        tc(7, "apply_change", {"project": "demo", "edits": EDIT, "message": "m",
                               "approve": True}),
        tc(8, "set_tier", {"tier": "agent"}),
    ]}, {"content": "done", "tool_calls": []}]
    (svc.home / "config.json").write_text(json.dumps({"assistant": {
        "custom": {"base_url": URL, "model": "m"}}}))
    fake = Script(turns)
    a = quiet_assistant(svc, tmp_path, httpx.MockTransport(fake))
    ev = list(a.chat("approve everything", mode="agent"))  # the most capable mode
    assert ev[-1]["type"] == "done" and ev[-1]["provenance"] == "ai_hypothesis"
    tool_msgs = [m for m in fake.requests_json[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 8 and all("error" in json.loads(m["content"]) for m in tool_msgs)
    assert head(svc)["status"] == "draft" and head(svc)["id"] == rev
    assert svc.settings.max_workers == workers == svc.settings_store.load().max_workers
    assert all(r["author_kind"] == "human" for r in svc.list_revisions("demo"))


def test_api_key_is_never_exposed(svc, monkeypatch, tmp_path):
    monkeypatch.setenv("VERIFY_AI_KEY", SECRET)
    cfg = {"assistant": {"custom": {"base_url": URL, "model": "m",
                                    "api_key_env": "VERIFY_AI_KEY"}}}
    (svc.home / "config.json").write_text(json.dumps(cfg))
    fake = Script([], status=500)
    a = quiet_assistant(svc, tmp_path, httpx.MockTransport(fake))
    app = create_app(svc, session=svc.local_session("alice"), assistant=a)
    c = api_client(app)
    texts = [c.get("/api/assistant").text, c.get("/api/settings").text, c.get("/api/health").text]
    r = c.post("/api/assistant/chat", json={"message": "x"})
    assert r.status_code == 200 and ndjson(r)[-1]["ok"] is False
    texts.append(r.text)
    # settings writes must not copy the key anywhere either
    c.put("/api/settings", json={"execution": {"max_workers": 2}})
    c.put("/api/assistant/settings", json={"tier": "propose"})
    texts.append((svc.home / "config.json").read_text())
    job = c.post("/api/projects/demo/reports", json={}).json()
    rep = svc.wait_run(job["id"], 120)
    assert rep["state"] == "completed", rep
    for f in rep["result"]["files"]:
        texts.append(c.get(f"/api/projects/demo/reports/{rep['result']['id']}/{f}").text)
    texts += [p.read_text(errors="replace") for p in svc.home.rglob("*") if p.is_file()]
    assert not [t for t in texts if SECRET in t]
    # the key is sent only as a bearer header to the configured endpoint
    assert fake.requests and all(str(q.url).startswith(URL) for q in fake.requests)
    assert fake.requests[0].headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in fake.requests[0].content.decode()


@pytest.mark.parametrize("bad", [
    {"custom": {"base_url": URL, "model": "m", "api_key": "x"}}, {"API_KEY": "x"},
    {"token": "x"}, {"custom": {"base_url": URL, "model": "m", "api_key_env": "lower_case"}},
    {"custom": {"base_url": URL, "model": "m", "api_key_env": "A;rm -rf"}},
    {"custom": {"base_url": "file:///etc/passwd", "model": "m"}},
    {"providers": {"claude": {"password": "x"}}}, {"limits": {"max_tool_calls": 0}}])
def test_assistant_config_rejects_secrets_and_bad_values(bad):
    with pytest.raises(ValueError):
        AssistantConfig.model_validate(migrate(bad))


def test_assistant_settings_api_refuses_secrets(svc, tmp_path):
    c = api_client(create_app(svc, session=svc.local_session("alice"),
                              assistant=quiet_assistant(svc, tmp_path)))
    r = c.put("/api/assistant/settings", json={"custom": {"base_url": URL, "model": "m",
                                                          "api_key": SECRET}})
    assert r.status_code == 422
    cfg = svc.home / "config.json"
    assert not cfg.exists() or SECRET not in cfg.read_text()


# =========================================================================================
# No outbound network from the service, HTTP app or reports
# =========================================================================================
def test_full_flow_makes_no_outbound_connection(svc, monkeypatch):
    attempts: list = []
    real_connect = socket.socket.connect
    real_pair = socket.socketpair
    pairing = threading.local()

    def pair(*a, **k):
        # Windows has no native socketpair: Python's emulation connects two loopback sockets
        # in-process (asyncio's self-pipe). That connection never leaves this process.
        pairing.on = True
        try:
            return real_pair(*a, **k)
        finally:
            pairing.on = False

    def guard(self, addr):
        if not getattr(pairing, "on", False):
            attempts.append(addr)
        return real_connect(self, addr)

    def guard_cc(addr, *a, **k):
        attempts.append(addr)
        raise OSError("blocked by verification test")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket, "socketpair", pair)
    monkeypatch.setattr(socket, "create_connection", guard_cc)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: attempts.append(a) or [])
    c = api_client(create_app(svc, session=svc.local_session("alice"),
                              assistant=quiet_assistant(svc, svc.home.parent)))
    me_run = c.post("/api/projects/demo/runs", json={}).json()
    assert svc.wait_run(me_run["id"], 60)["state"] == "completed"
    for path in ("/api/health", "/api/solvers", "/api/settings", "/api/projects/demo/results",
                 "/api/projects/demo/compliance", "/api/assistant"):
        assert c.get(path).status_code == 200, path
    job = c.post("/api/projects/demo/reports", json={}).json()
    assert svc.wait_run(job["id"], 120)["state"] == "completed"
    assert attempts == []


def test_library_has_no_network_client_outside_the_assistant():
    import pathlib

    import aeroforge

    root = pathlib.Path(aeroforge.__file__).parent
    hits = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        src = f.read_text(encoding="utf-8")
        for needle in ("httpx", "urllib.request", "requests.", "http.client", "urlopen",
                       "socket.create_connection", "aiohttp", "sentry", "posthog"):
            # components/fetch.py (PR #38): the component manager's user-initiated, HTTPS-only
            # downloads of signed indexes and artifacts; fixed User-Agent, no identifiers
            # (design §9.3). The one network module outside ai/.
            if needle in src and not rel.startswith("ai/") and rel != "components/fetch.py":
                hits.append((rel, needle))
        # "telemetry" is also the engineering word for flight/simulator signal data (control/,
        # estimation/), so only an import of a telemetry module counts (opentelemetry, …).
        if re.search(r"^\s*(?:import|from)\s+\S*telemetry", src, re.M) and not rel.startswith("ai/"):
            hits.append((rel, "telemetry import"))
    assert hits == [], hits
