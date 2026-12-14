"""AI provider restriction policy: provider hardening, OpenCode 2.x, never-grant ACP, and the
defects AI-D4..D13 not already covered by ``tests/verify_ai_agents.py``.

Every agent CLI here is a fake (``tests/fake_agents``) on a private PATH; nothing reaches a
real agent CLI, a model or the network.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import tomllib
from pathlib import Path

import pytest
import service_toy_plugins as TP
from ai_fakes import FAKE, Fakes, done, errors, make_assistant, run_chat, wait_gone

from aeroforge.ai.bridge import BridgeGateway, ToolBridge
from aeroforge.ai.config import Limits
from aeroforge.ai.providers.acp import (
    acp_tool_violation,
    gemini_policy_toml,
    gemini_system_settings,
    help_flags,
)
from aeroforge.ai.providers.base import version_at_least
from aeroforge.ai.providers.codex import item_violation
from aeroforge.ai.providers.opencode import allowed_tools, v2_permissions
from aeroforge.ai.session import AgentSession
from aeroforge.service import AeroForgeService
from aeroforge.service.tools import tool_catalog

STEPS = [{"call": "list_projects", "args": {}, "save": "ps"},
         {"call": "get_model", "args": {"project": "demo"}, "save": "m"},
         {"text": "Pilot mass: "},
         {"text_from": "m", "path": ["model", "mass", "items", "pilot", "mass"]}]


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = s.local_session("alice")
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing", by=me)
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def provider_status(a, pid):
    return next(p for p in a.refresh()["providers"] if p["id"] == pid)


# =========================================================================================
# ACP: structure-only checks (AI-D1/D2)
# =========================================================================================
def test_acp_check_ignores_titles_and_judges_kind_server_and_input():
    ok_title_lies = {"kind": "execute", "title": "aeroforge get_project (MCP)"}
    assert "built-in" in acp_tool_violation(ok_title_lies)
    for kind in ("read", "edit", "delete", "move", "search", "execute", "think", "fetch",
                 "switch_mode"):
        assert acp_tool_violation({"kind": kind, "title": "list_projects"}), kind
    assert acp_tool_violation({"kind": "other", "title": "Shell: rm -rf ~"}) is None
    assert acp_tool_violation({"title": "anything"}) is None  # an update may omit kind
    # MCP server identity (Gemini CLI puts it in _meta) must be aeroforge
    meta = {"gemini-cli": {"mcp": {"server_name": "github", "tool_name": "x"}}}
    assert "github" in acp_tool_violation({"kind": "other", "_meta": meta})
    meta["gemini-cli"]["mcp"]["server_name"] = "aeroforge"
    # issue #53: a named tool must be one AeroForge offers ("x" was accepted before)
    assert "does not offer" in acp_tool_violation({"kind": "other", "_meta": meta})
    meta["gemini-cli"]["mcp"]["tool_name"] = "list_projects"
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None
    # input must be some AeroForge tool's (every input model forbids unknown fields)
    assert acp_tool_violation({"kind": "other", "rawInput": {"command": "cat ~/.ssh/id"}})
    assert acp_tool_violation({"kind": "other", "rawInput": "cat /etc/hosts"})
    assert acp_tool_violation({"kind": "other", "rawInput": {"project": "demo"}}) is None
    assert acp_tool_violation({"kind": "other", "rawInput": {}}) is None
    wrapped = {"server": "aeroforge", "tool": "get_model", "arguments": {"project": "demo"}}
    assert acp_tool_violation({"kind": "other", "rawInput": wrapped}) is None
    assert "github" in acp_tool_violation(
        {"kind": "other", "rawInput": {**wrapped, "server": "github"}})


def test_every_tool_input_model_forbids_unknown_fields():
    for t in tool_catalog():
        assert t.input_model.model_config.get("extra") == "forbid", t.name


# =========================================================================================
# Antigravity: flags, one-time consent (partial restriction)
# =========================================================================================
@pytest.mark.parametrize("flags,missing", [(["--sandbox"], "--disable-telemetry"),
                                           (["--disable-telemetry"], "--sandbox"), ([], None)])
def test_antigravity_without_hardening_flags_is_unsupported(svc, fakes, flags, missing):
    fakes.install("agy")
    fakes.script({"steps": [{"text": "x"}], "acp_help_flags": flags})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "antigravity")
    assert st["found"] and not st["turns_supported"] and not st["usable"]
    assert (missing or "--sandbox") in st["unsupported_reason"]
    # consent does not make an unhardened Antigravity usable
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    st = provider_status(a, "antigravity")
    assert st["consented"] and not st["usable"]
    assert not [r for r in fakes.log() if r.get("argv", [None])[:1] == ["acp"]
                and "--help" not in r["argv"]]


def test_antigravity_consent_cannot_be_written_through_settings(svc, fakes):
    from aeroforge.service.errors import InvalidRequestError

    fakes.install("agy")
    a = make_assistant(svc, fakes)
    st = provider_status(a, "antigravity")
    with pytest.raises(InvalidRequestError, match="consent"):
        a.update_settings({"providers": {"antigravity": {"consent": st["install_id"]}}}, by=a.svc.local_session())
    assert not provider_status(a, "antigravity")["consented"]


# =========================================================================================
# Gemini CLI (full restriction)
# =========================================================================================
def test_gemini_settings_and_policy_switch_every_builtin_off():
    assert gemini_system_settings() == {"tools": {"core": []}, "skills": {"enabled": False},
                                        "hooksConfig": {"enabled": False}}
    rules = tomllib.loads(gemini_policy_toml())["rule"]
    assert {"toolName": "*", "decision": "deny", "priority": 998,
            "denyMessage": "Only AeroForge tools are available."} in rules
    assert {"mcpName": "aeroforge", "toolName": "*", "decision": "allow",
            "priority": 999} in rules
    assert all(0 <= r["priority"] <= 999 for r in rules)


def test_gemini_turn_is_hardened_and_full(svc, fakes):
    fakes.install("gemini")
    fakes.script({"steps": STEPS})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "gemini")
    assert st["usable"] and st["enabled"] and st["tools_restricted"] == "full"
    assert not st["consent_required"]
    assert a.status()["provider"] == "gemini"
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"], ev
    assert [(e["name"], e["ok"]) for e in ev if e["type"] == "tool_call"] == [
        ("list_projects", True), ("get_model", True)]
    launch = next(r for r in fakes.log() if r.get("cli") == "gemini"
                  and "--help" not in r["argv"] and "--version" not in r["argv"])
    argv = launch["argv"]
    assert argv[0] == "--acp" and argv[argv.index("--allowed-mcp-server-names") + 1] == "aeroforge"
    assert argv[argv.index("-e") + 1] == "none"
    assert argv[argv.index("--policy") + 1] == argv[argv.index("--admin-policy") + 1]
    assert "GEMINI_CLI_SYSTEM_SETTINGS_PATH" in launch["env_keys"]
    rec = next(r for r in fakes.log() if "gemini_settings" in r)
    assert rec["gemini_settings"] == gemini_system_settings()
    assert rec["gemini_policies"] == [gemini_policy_toml()] * 2
    assert "aeroforge-agent-" in launch["cwd"] and not os.path.exists(launch["cwd"])


@pytest.mark.parametrize("version,flags,why", [
    ("0.34.9", None, "older than 0.35.0"),
    ("0.73.0", ["--acp", "--policy", "--allowed-mcp-server-names", "--extensions"],
     "`--admin-policy`"),
    ("0.73.0", ["--policy", "--admin-policy", "--allowed-mcp-server-names", "--extensions"],
     "no ACP mode")])
def test_gemini_without_every_hardening_feature_is_refused(svc, fakes, version, flags, why):
    fakes.install("gemini")
    fakes.script({"steps": [{"text": "x"}], "version": version,
                  **({"gemini_help_flags": flags} if flags is not None else {})})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "gemini")
    assert st["found"] and not st["turns_supported"] and not st["usable"]
    assert why in st["unsupported_reason"], st["unsupported_reason"]
    assert not [r for r in fakes.log() if r.get("cli") == "gemini"
                and r["argv"][:1] in (["--acp"], ["--experimental-acp"])]


def test_gemini_falls_back_to_experimental_acp_when_acp_is_not_offered(svc, fakes):
    fakes.install("gemini")
    fakes.script({"steps": [{"text": "hi"}], "gemini_help_flags": [
        "--experimental-acp", "--policy", "--admin-policy", "--allowed-mcp-server-names",
        "--extensions"]})
    a = make_assistant(svc, fakes)
    assert done(run_chat(a))["ok"]
    launch = next(r for r in fakes.log() if r.get("cli") == "gemini"
                  and r["argv"][:1] == ["--experimental-acp"])
    assert "--policy" in launch["argv"]


# =========================================================================================
# Codex allow-list (AI-D5)
# =========================================================================================
def test_codex_item_allow_list():
    for t in ("agent_message", "reasoning", "todo_list", "error"):
        assert item_violation({"type": t}) is None
    assert item_violation({"type": "mcp_tool_call", "server": "aeroforge"}) is None
    for item in ({"type": "mcp_tool_call"}, {"type": "mcp_tool_call", "server": "github"},
                 {"type": "command_execution"}, {"type": "file_change"},
                 {"type": "web_search"}, {"type": "collab_tool_call"},
                 {"type": "tool_call", "tool": "view_image"}, {"type": "something_new"}, {}):
        assert item_violation(item), item


def test_versions_compare_numerically():
    assert version_at_least("0.147.0", "0.147.0") and version_at_least("0.177.0", "0.147.0")
    assert not version_at_least("0.99.0", "0.147.0")
    assert not version_at_least("0.147.0-alpha.1", "0.147.0")
    assert not version_at_least(None, "0.1.0") and not version_at_least("x", "0.1.0")
    assert help_flags("  -c, --config <k=v>\n  --ignore-rules  Do not") == \
        "--config --ignore-rules"


# =========================================================================================
# OpenCode 1.x / 2.x (AI-D3)
# =========================================================================================
def test_opencode_tool_rules_name_each_aeroforge_tool():
    names = allowed_tools()
    assert names == {f"aeroforge_{t.name}" for t in tool_catalog()}
    rules = v2_permissions()
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert {r["action"] for r in rules[1:]} == names
    assert all(r["effect"] == "allow" for r in rules[1:])
    assert all(len(n) <= 64 for n in names)  # OpenCode's tool-name limit


def test_opencode_2x_turn_over_the_v2_api(svc, fakes):
    fakes.install("opencode")
    fakes.script({"steps": STEPS, "version": "2.4.5"})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "opencode")
    assert st["version"] == "2.4.5" and st["api"] == "2" and st["usable"]
    assert st["tools_restricted"] == "full"
    a.update_settings({"providers": {"opencode": {"model": "anthropic/claude-sonnet-5-5"}}}, by=a.svc.local_session())
    ev = run_chat(a, project="demo")
    end = done(ev)
    assert end["ok"], ev
    pilot = svc.get_model("demo")["model"]["mass"]["items"]["pilot"]["mass"]
    assert json.dumps(pilot) in end["text"]
    assert "".join(e["delta"] for e in ev if e["type"] == "text") == end["text"].replace(
        "\n", "")
    assert [(e["name"], e["ok"]) for e in ev if e["type"] == "tool_call"] == [
        ("list_projects", True), ("get_model", True)]
    log = fakes.log()
    env = next(r["v2_env"] for r in log if "v2_env" in r)
    assert env == {"has_1x_password": False, "config": "{}"}
    serve = next(r for r in log if r.get("argv", [None])[0] == "serve"
                 and "--help" not in r["argv"])
    assert "OPENCODE_PASSWORD" in serve["env_keys"]
    assert not [x for x in serve["argv"] if "password" in x.lower()]
    add = next(r["mcp_add"] for r in log if "mcp_add" in r)
    assert add["name"] == "aeroforge" and add["config"]["type"] == "local"
    assert add["config"]["codemode"] is False
    assert add["config"]["command"][1:4] == ["-m", "aeroforge.mcp.server", "--bridge"]
    directory = add["query"]["location[directory]"][0]
    assert "aeroforge-agent-" in directory and not os.path.exists(directory)
    create = next(r["session_create"] for r in log if "session_create" in r)
    assert create["permissions"] == v2_permissions()
    assert create["location"] == {"directory": directory}
    assert create["model"] == {"providerID": "anthropic", "id": "claude-sonnet-5-5"}
    prompt = next(r["prompt"] for r in log if "prompt" in r)
    assert set(prompt) == {"text"}
    deleted = [r["delete"] for r in log if "delete" in r]
    assert "/api/session/ses_2x" in deleted and "/api/experimental/mcp/aeroforge" in deleted


@pytest.mark.parametrize("how", ["tool", "permission"])
def test_opencode_2x_foreign_tool_or_permission_stops_the_turn(svc, fakes, how):
    fakes.install("opencode")
    fakes.script({"steps": [{"text": "x"}, {"foreign": True}], "version": "2.4.5",
                  "foreign_as": how})
    a = make_assistant(svc, fakes)
    ev = run_chat(a)
    assert errors(ev)[0]["reason"] == "protocol", ev
    if how == "permission":
        rep = next(r["permission_reply"] for r in fakes.log() if "permission_reply" in r)
        assert rep["decision"] == "reject"
    pids = {r["pid"] for r in fakes.log() if r.get("cli")}
    assert wait_gone(pids) == [], "still running after the stopped turn ended"


@pytest.mark.parametrize("version,usable,api,restricted", [
    ("1.0.0", True, "1", "full"), ("2.0.28", True, "2", "full"),
    ("3.0.0", False, None, "none"), ("0.9.0", False, None, "none")])
def test_opencode_driver_matches_the_major_version(svc, fakes, version, usable, api,
                                                   restricted):
    fakes.install("opencode")
    fakes.script({"steps": [{"text": "x"}], "version": version})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "opencode")
    assert (st["usable"], st["api"], st["tools_restricted"]) == (usable, api, restricted)
    if not usable:
        assert "1.x and 2.x" in st["unsupported_reason"]
        assert not (st["usable"] and st["tools_restricted"] == "full")


def test_opencode_without_serve_flags_is_refused(svc, fakes):
    fakes.install("opencode")
    fakes.script({"steps": [{"text": "x"}], "version": "2.4.5", "serve_help_flags": ["--port"]})
    a = make_assistant(svc, fakes)
    st = provider_status(a, "opencode")
    assert not st["turns_supported"] and "`--hostname`" in st["unsupported_reason"]


# =========================================================================================
# AI-D6: parallel MCP calls editing the graph
# =========================================================================================
def _mcp_client(bridge_file: Path):
    sys.path.insert(0, str(FAKE))
    try:
        import fake_agent
    finally:
        sys.path.remove(str(FAKE))
    return fake_agent.Mcp(sys.executable, ["-m", "aeroforge.mcp.server", "--bridge",
                                           str(bridge_file)])


def test_parallel_mcp_graph_edits_are_all_kept(svc, tmp_path):
    """Six graph edits racing through the bridge: four through MCP server processes, two
    straight to the bridge. Every edit must succeed and be in the graph.

    Each caller's outcome is recorded ("ok", "error" with the exception, or "running" when
    its thread had not returned by the join), so a slow machine is told apart from a lost
    or failed edit (#220). The direct calls use the bridge's own client, BridgeGateway, whose
    read timeout is the one an MCP server process waits with: the edits are serialised, so
    a call can wait behind the others, and on a slow Windows runner that took longer than the
    5 s default read timeout of a bare httpx client, which ended the two direct calls with
    ReadTimeout while the edits themselves went on."""
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    s.begin_turn(lambda e: None, lambda: None)
    bridge = ToolBridge()
    token, revoke = bridge.register(s.gateway)
    bf = tmp_path / "bridge.json"
    bf.write_text(json.dumps({"url": bridge.url, "token": token}), encoding="utf-8")
    bf.chmod(0o600)
    before = {n["name"] for n in svc.get_graph_definition("demo")["definition"]["nodes"]}
    names = [f"par{i}" for i in range(6)]
    # one MCP server process per caller (an MCP stdio session is not shared between threads)
    clients = [_mcp_client(bf) for _ in range(4)]
    go = threading.Barrier(len(names))
    outcome: dict[str, tuple[str, object]] = {}
    args = {"project": "demo", "type": "test.planform", "settings": {"wing": "main_wing"}}

    def record(name: str, call) -> None:
        try:
            go.wait(10)
            outcome[name] = ("ok", call())
        except BaseException as e:  # reported in the assertion
            outcome[name] = ("error", repr(e))

    def add(i: int, name: str) -> None:
        record(name, lambda: clients[i].call("add_analysis_node", {**args, "name": name})[0])

    def direct(name: str) -> None:  # plus direct bridge calls racing them
        gw = BridgeGateway(bridge.url, token)
        record(name, lambda: gw.call("add_analysis_node", {**args, "name": name}) is not None)

    threads = [threading.Thread(target=add, args=(i, n), daemon=True)
               for i, n in enumerate(names[:4])]
    threads += [threading.Thread(target=direct, args=(n,), daemon=True) for n in names[4:]]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        for n, t in zip(names, threads, strict=True):
            if t.is_alive():
                outcome.setdefault(n, ("running", "not returned within the join"))
    finally:
        for c in clients:
            c.close()
        revoke()
        bridge.close()
        s.end_turn()
    after = {n["name"] for n in svc.get_graph_definition("demo")["definition"]["nodes"]}
    assert outcome == {n: ("ok", True) for n in names}, (outcome, sorted(after - before))
    assert after == before | set(names)


def test_human_graph_write_waits_for_an_agent_edit(svc):
    """A human graph write cannot land between an agent edit's read and write."""
    me = svc.local_session("alice")
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    s.begin_turn(lambda e: None, lambda: None)
    inside = threading.Event()
    release = threading.Event()
    orig = svc.get_graph_definition

    def slow_read(pid):
        d = orig(pid)
        if threading.current_thread().name == "agent-edit":
            inside.set()
            release.wait(10)
        return d

    s._remember_start("demo")  # so the only graph read on agent-edit is the edit's own
    svc.get_graph_definition = slow_read  # type: ignore[method-assign]
    try:
        t = threading.Thread(target=lambda: s.gateway.call("add_analysis_node", {
            "project": "demo", "name": "agentnode", "type": "test.planform",
            "settings": {"wing": "main_wing"}}), name="agent-edit")
        t.start()
        assert inside.wait(10)
        human = orig("demo")["definition"]
        human["nodes"] = [n for n in human["nodes"]]
        done_human = threading.Event()

        def write() -> None:
            svc.set_graph_definition("demo", human, by=me)
            done_human.set()

        h = threading.Thread(target=write)
        h.start()
        assert not done_human.wait(0.5)  # blocked behind the agent's edit
        release.set()
        t.join(10)
        h.join(10)
        assert done_human.is_set()
    finally:
        svc.get_graph_definition = orig  # type: ignore[method-assign]
        s.end_turn()


# =========================================================================================
# AI-D4: undo of a project that started with no head
# =========================================================================================
def test_undo_returns_an_empty_project_to_no_head_and_keeps_history(svc):
    me = svc.local_session("alice")
    pid = svc.create_project("Empty", by=me)["id"]
    assert svc.head_of(pid) is None
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits())
    s.begin_turn(lambda e: None, lambda: None)
    out = s.gateway.call("set_model", {"project": pid, "model": TP.model_dict(), "message": "m"})
    rev = out["revision"]["id"]
    s.end_turn()
    res = s.undo(by=me)
    assert res["errors"] == [] and s.state == "undone"
    assert svc.head_of(pid) is None
    assert rev in {r["id"] for r in svc.list_revisions(pid)}  # history kept
    assert {"project": pid, "head": None} in res["restored"]


def test_clear_head_is_human_only(svc):
    from aeroforge.service.errors import ServiceError

    with pytest.raises(ServiceError):
        svc.clear_head("demo", by=object())  # type: ignore[arg-type]
    assert svc.head_of("demo") is not None
