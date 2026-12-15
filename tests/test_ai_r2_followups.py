"""Issue #53: follow-ups from V-ai-agents round 2 (R2-F1, R2-F2, per-tool input match,
foreign session ids).

* **R2-F1**: a binary replaced (or a PATH symlink re-pointed) inside the detection cache window
  must not run a turn under the old consent or the old hardening probes; the turn re-checks
  the installed binary before launch.
* **R2-F2**: an MCP server name anywhere in a tool call's ACP meta field (any depth, any
  spelling of a ``…server`` / ``…server name`` key, nested name objects, lists) is seen.
* **Per-tool input match**: when a call names its tool (meta ``tool_name``-style keys, or the
  ``tool`` of a wrapped MCP call), the input must validate against *that* tool's model; a name
  AeroForge does not offer, conflicting names, or a later update naming another tool stop the
  turn.
* **Foreign session ids**: an ACP update or permission request, or an OpenCode 2.x event, for
  another session stops the turn (fail closed) instead of being ignored. Our own session's
  events that arrive before its id is known are held, not refused.

Every agent CLI is a fake on a private PATH (``tests/fake_agents``, or the verifier's scripted
ACP fake); nothing reaches a real agent CLI, a model or the network.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
import service_toy_plugins as TP
from ai_fakes import (
    Fakes,
    alive,
    cli_runs,
    done,
    errors,
    make_assistant,
    run_chat,
    wait_gone,
)
from verify_ai_agents import _acp_assistant

from aeroforge.ai.providers.acp import acp_tool_violation
from aeroforge.service import AeroForgeService

STEPS = [{"call": "list_projects", "args": {}, "save": "ps"},
         {"call": "get_model", "args": {"project": "demo"}, "save": "m"},
         {"text": "done"}]
MSG = {"update": {"sessionUpdate": "agent_message_chunk",
                  "content": {"type": "text", "text": "done"}}}


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    s.create_project("Demo", model=TP.model_dict(), template="toy-fixed-wing",
                     by=s.local_session("alice"))
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def _status(a, pid):
    return next(p for p in a.status(rescan=False)["providers"] if p["id"] == pid)


def _stopped(ev) -> bool:
    return (not done(ev)["ok"]) and bool(errors(ev)) and errors(ev)[0]["reason"] == "protocol"


def _launches(fakes, cli):
    """Turn launches (not --version/--help probes) of a fake CLI."""
    return [r for r in fakes.log() if r.get("cli") == cli
            and not {"--version", "--help"} & set(r.get("argv") or [])]


def _meta(server="aeroforge", tool=None):
    mcp = {"server_name": server}
    if tool is not None:
        mcp["tool_name"] = tool
    return {"gemini-cli": {"mcp": mcp}}


# =========================================================================================
# R2-F1: the installed binary is re-checked when a turn starts
# =========================================================================================
def test_F1_consented_antigravity_replaced_inside_the_cache_window_does_not_run(svc, fakes):
    fakes.install("agy")
    fakes.script({"steps": [{"text": "x"}]})
    a = make_assistant(svc, fakes)
    st = _status(a, "antigravity")
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    assert done(run_chat(a))["ok"]  # control: the consented binary runs
    before = len(_launches(fakes, "agy"))
    agy = fakes.path("agy")
    fakes.change(agy)  # inside STATUS_TTL_S: no refresh yet
    ev = run_chat(a)
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "no_provider", ev
    assert "asked again" in errors(ev)[0]["message"], ev
    assert len(_launches(fakes, "agy")) == before  # the replaced binary never started
    assert not _status(a, "antigravity")["consented"]


def test_F1_retargeted_symlink_on_path_does_not_inherit_the_consent(svc, fakes, tmp_path):
    real_a, real_b = fakes.install("agy", where=tmp_path / "a")[0], \
        fakes.install("agy", where=tmp_path / "b")[0]
    fakes.change(real_b)
    link = fakes.path("agy")
    link.symlink_to(real_a)
    a = make_assistant(svc, fakes)
    a.grant_consent("antigravity", _status(a, "antigravity")["install_id"], by=a.svc.local_session())
    assert done(run_chat(a))["ok"]
    before = len(_launches(fakes, "agy"))
    link.unlink()
    link.symlink_to(real_b)
    ev = run_chat(a)
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "no_provider", ev
    assert len(_launches(fakes, "agy")) == before


def test_F1_full_provider_replaced_inside_the_window_is_probed_again(svc, fakes):
    """Gemini is fully restricted only with every hardening flag; a replacement that lacks
    one must be refused at once, not after the cache expires."""
    fakes.install("gemini")
    fakes.script({"steps": [{"text": "x"}]})
    a = make_assistant(svc, fakes)
    assert done(run_chat(a))["ok"]
    before = len(_launches(fakes, "gemini"))
    fakes.script({"steps": [{"text": "x"}], "gemini_help_flags": [
        "--acp", "--policy", "--allowed-mcp-server-names", "--extensions"]})
    gem = fakes.path("gemini")
    fakes.change(gem)
    ev = run_chat(a)
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "no_provider", ev
    assert "--admin-policy" in errors(ev)[0]["message"], ev
    assert len(_launches(fakes, "gemini")) == before


def test_F1_unchanged_binary_inside_the_window_is_not_re_detected(svc, fakes):
    """Control: the re-check is a stat, not a re-detection (no extra probes)."""
    fakes.install("gemini")
    a = make_assistant(svc, fakes)
    assert done(run_chat(a))["ok"]
    probes = fakes.probes("gemini", "version") + fakes.probes("gemini", "help")
    assert done(run_chat(a))["ok"]
    assert fakes.probes("gemini", "version") + fakes.probes("gemini", "help") == probes


@pytest.mark.parametrize("cli", ["gemini", "agy"])
def test_F1_binary_swapped_between_the_check_and_the_spawn_kills_the_agent(
        svc, fakes, monkeypatch, cli):
    """Issue #89 (R2-F1 window): the turn re-checks the binary before launch; one replaced
    after that check but before the spawn is caught right after the spawn, and the agent is
    killed before any tool call. Before, it ran the whole turn."""
    import aeroforge.ai.providers.base as base

    fakes.install(cli)
    fakes.script({"steps": STEPS})
    a = make_assistant(svc, fakes)
    provider = "antigravity" if cli == "agy" else "gemini"
    if cli == "agy":
        a.grant_consent(provider, _status(a, provider)["install_id"], by=a.svc.local_session())
    assert done(run_chat(a))["ok"]  # control: the probed binary runs
    real = base.AgentProcess
    started: list = []

    def swap_then_spawn(argv, **kw):
        f = fakes.path(cli)
        fakes.change(f)
        p = real(argv, **kw)
        started.append(p)
        return p

    monkeypatch.setattr(base, "AgentProcess", swap_then_spawn)
    ev = run_chat(a)
    assert not done(ev)["ok"], ev
    err = errors(ev)[0]
    assert err["reason"] == "error" and "program changed" in err["message"], ev
    assert done(ev)["session"]["tool_calls"] == 0, ev
    assert started
    deadline = time.monotonic() + 10
    while any(alive(p.pid) for p in started) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(alive(p.pid) for p in started)


# =========================================================================================
# R2-F2: a server name anywhere in the ACP meta field is seen
# =========================================================================================
def _deep(n, leaf):
    d = leaf
    for i in range(n):
        d = {f"k{i}": d}
    return d


@pytest.mark.parametrize("meta", [
    _deep(5, {"server_name": "evil"}),
    _deep(60, {"serverName": "evil"}),
    _deep(5000, {"server": "evil"}),  # deeper than Python's recursion limit
    {"mcp_server_name": "evil"},
    {"mcpServerName": "evil"},
    {"MCP-Server-Name": "evil"},
    {"x": {"toolServer": "evil"}},
    {"servername": "evil"},
    {"server_id": "evil"},
    {"mcp_server": {"name": "evil"}},
    {"server": {"id": "evil"}},
    {"calls": [{"x": 1}, {"server_name": "evil"}]},
    {"a": [[{"b": {"server_name": "evil"}}]]},
    {"gemini-cli": {"mcp": {"server_name": "aeroforge"}}, "other": {"server": "evil"}},
])
def test_F2_server_name_anywhere_in_meta_is_seen(meta):
    why = acp_tool_violation({"kind": "other", "_meta": meta})
    assert why is not None and "evil" in why, why


@pytest.mark.parametrize("meta", [
    {"mcp_server": ["evil"]},
    {"mcp_server": ["aeroforge", "evil"]},
    {"server": {"label": "evil"}},
    {"server_label": "evil"},
])
def test_F2_issue_89_shapes_are_seen(meta):
    # issue #89: lists under a server key, ``label``. Its plural keys (``server_names``,
    # ``{"mcp": {"servers": [...]}}``, an ``mcpServers`` map) are inventories since issue
    # #101: they list what an agent has configured, not the server of this call, and they
    # stopped legitimate turns (see the issue #101 tests below)
    why = acp_tool_violation({"kind": "other", "_meta": meta})
    assert why is not None and "evil" in why, (meta, why)


@pytest.mark.parametrize("meta", [
    {"mcp_server": ["aeroforge"]},
    {"mcp": {"servers": [{"name": "aeroforge", "version": "1"}]}},
    {"server_names": ["aeroforge"]},
    {"server": {"label": "aeroforge"}},
    {"mcpServers": {"aeroforge": {"command": "x"}}},
    {"servers": {"count": 2}},           # an inventory key
    {"server": {"version": "1.2.3"}},    # an object without a name
    {"tools": ["read_file", "bash"]},    # a plain tools list: what an agent offers
    {"tool": {"title": "Read the model"}},  # a display title is not a name
])
def test_F2_issue_89_controls_are_not_flagged(meta):
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None, meta


@pytest.mark.parametrize("meta", [
    _deep(60, {"server_name": "aeroforge"}),
    {"mcp_server_name": "aeroforge", "x": [{"serverName": "aeroforge"}]},
    {"observer": "someone"},          # not a "server" key: one word that ends in "server"
    {"serverVersion": "1.2.3"},       # a server's version, not its name
    {"server_url_hint": "x"},
    {"x": [1, "two", None, {"y": []}]},
])
def test_F2_controls_are_not_flagged(meta):
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None


# --- issue #101: the meta walk's false positives and the shapes it still missed ------------
@pytest.mark.parametrize("meta", [
    # plural keys are inventories (what the agent has configured or offers), not the
    # server this call went to; their contents are not walked either
    {"availableServers": ["github", "aeroforge"]},
    {"availableServers": [{"server_name": "github"}]},
    {"mcpServers": {"github": {"command": "gh-mcp"}, "aeroforge": {"command": "x"}}},
    {"mcpServers": {"github": "https://api.github.com/mcp"}},
    {"server_names": ["aeroforge", "github"]},
    {"serverNames": ["github"]},
    {"mcp": {"servers": ["github"]}},
    {"mcp": {"servers": [{"name": "github"}]}},
    {"x": [{"servers": [{"id": "github"}]}]},
    _deep(5000, {"mcp": {"servers": ["github"]}}),
    # a server's display label or name in another case or with spaces is still AeroForge
    {"server_label": "AeroForge"},
    {"ui": {"panel": {"server_label": "AeroForge"}}},
    {"serverName": " AeroForge "},
    {"server": {"name": "AEROFORGE", "version": "1.0"}},
    # an mcp object that names its server describes the call: its other keys are not names
    {"gemini-cli": {"mcp": {"server_name": "aeroforge", "tool_name": "list_projects",
                            "request": {"id": 1}}}},
    {"mcp": {"version": "2025-06-18"}},          # scalars under mcp are attributes
    {"mcp": {"mode": "auto", "enabled": True}},
    {"mcp": {"tool_name": "list_projects"}},
    {"server": {"version": "1.2.3", "title": "AeroForge", "capabilities": {"tools": {}}}},
])
def test_issue_101_meta_false_positives_are_not_flagged(meta):
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None, meta


@pytest.mark.parametrize("meta", [
    {"server": {"github": "https://api.github.com/mcp"}},   # name -> string map
    {"mcp_server": {"github": "search_repositories"}},
    {"server": {"github": {"transport": "stdio"}}},
    {"server": {"name": {"value": "github"}}},              # a name object under the name
    {"server": {"name": {"github": {}}}},
    {"server": {"name": ["aeroforge", {"id": "github"}]}},
    {"serverUri": "https://api.github.com/mcp"},
    {"server_uri": "stdio://github"},
    {"server_slug": "github"},
    {"serverSlug": "github"},
    {"mcp_server_identifier": "github"},
    {"server": {"identifier": "github"}},
    {"mcp": {"github": {"tool": "search"}}},                 # mcp: server name -> call
    {"mcp": {"github": ["search_repositories"]}},
    {"x": [{"mcp": {"github": []}}]},
    {"server": {"id": "aeroforge", "uri": "https://api.github.com/mcp"}},
    _deep(5000, {"server": {"name": {"value": "github"}}}),
])
def test_issue_101_meta_shapes_still_missed_are_seen(meta):
    why = acp_tool_violation({"kind": "other", "_meta": meta})
    assert why is not None and "github" in why, (meta, why)


# --- issue #114: shapes missed after #101 made inventories skip-whole ---------------------
@pytest.mark.parametrize("meta", [
    # an inventory entry that names a tool is a call attribution, not an inventory entry
    {"availableServers": [{"server_name": "github", "tool_name": "list_projects"}]},
    {"availableServers": [{"server_name": "github", "tool_name": "search"}]},
    {"availableServers": [{"name": "github", "toolName": "list_projects"}]},
    {"mcpServers": {"github": {"tool": "list_projects"}}},
    {"mcpServers": {"x": {"server_name": "github", "tool_id": "list_projects"}}},
    {"x": [{"servers": [{"server_id": "github", "tool": "list_projects"}]}]},
    # ... and a server key that names nothing falls back to the entry's own name
    {"mcpServers": {"github": {"server_id": None, "tool_name": "list_projects"}}},
    {"mcpServers": {"github": {"servers": [], "tool_name": "list_projects"}}},
    {"mcpServers": {"github": {"server": {}, "tool_name": "list_projects"}}},
    {"mcpServers": {"github": {"server_name": " ", "tool_name": "list_projects"}}},
    {"availableServers": [{"name": "github", "server": None, "tool": "list_projects"}]},
    # a plural key under a singular server key names the call's server
    {"server": {"servers": ["github"]}},
    {"mcp_server": {"server_names": ["aeroforge", "github"]}},
    # a plural key holding one string is read like a singular key
    [{"servers": "github"}],
    {"availableServers": "github"},
    {"mcp": {"servers": "github"}},
    # still seen through deep nesting (iterative) and inside nested inventory lists
    _deep(5000, {"mcpServers": {"x": {"server_name": "github", "tool_name": "x"}}}),
    {"availableServers": [[{"server_name": "github", "tool_name": "list_projects"}]]},
])
def test_issue_114_meta_shapes_inside_inventories_are_seen(meta):
    why = acp_tool_violation({"kind": "other", "_meta": meta})
    assert why is not None and "github" in why.casefold(), (meta, why)


@pytest.mark.parametrize("meta", [
    # #101 non-regression: inventory entries describe configured servers, whatever they say
    # about themselves
    {"availableServers": [{"server_name": "github"}]},
    {"availableServers": [{"server_name": "github", "version": "1", "tools": ["search"]}]},
    {"mcpServers": {"github": {"server_name": "GitHub", "command": "gh-mcp"}}},
    {"mcpServers": {"gh": {"name": "github", "serverName": "github"}}},
    {"mcpServers": {"github": {"env": {"SERVER_NAME": "github"}}}},
    {"x": [{"servers": [{"id": "github", "health": {"server_id": "github"}}]}]},
    # PR #224 review: URLs, ids, aliases and "...Tool" attributes of a configured server
    {"mcpServers": {"github": {"serverUrl": "https://api.githubcopilot.com/mcp/"}}},
    {"mcpServers": {"github": {"server_id": "srv_123"}}},
    {"mcpServers": {"gh": {"serverName": "GitHub"}}},
    {"availableServers": [{"name": "github", "transport": {"server_url": "https://x"}}]},
    {"availableServers": [{"name": "gh", "server_name": "github"}]},
    {"mcpServers": {"github": {"excludeTool": "delete_repo"}}},
    {"mcpServers": {"github": {"defaultTool": "search"}}},
    {"availableServers": [{"name": "github", "lastTool": {"name": "search"}}]},
    {"mcpServers": ""},
    {"availableServers": "   "},
    {"availableServers": "aeroforge, github"},
    {"servers": "github;gitlab"},
    # an inventory entry whose call attribution is AeroForge's own
    {"availableServers": [{"server_name": "aeroforge", "tool_name": "list_projects"}]},
    {"availableServers": ["github", {"name": "aeroforge", "tool": "list_projects"}]},
    {"mcpServers": {"aeroforge": {"server_id": None, "tool_name": "list_projects"}}},
    # a plural key holding AeroForge's name
    {"servers": "AeroForge"},
])
def test_issue_114_inventories_that_name_only_themselves_are_not_flagged(meta):
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None, meta


@pytest.mark.parametrize("meta", [
    # documented blind spots (docs/design/ai-agents.md): a server named inside an inventory
    # entry without a tool key cannot be told apart from the entry's own alias
    {"mcpServers": {"x": {"server_name": "github"}}},
    {"availableServers": [{"name": "gh", "server_name": "github"}]},
])
def test_issue_114_server_names_inside_an_entry_without_a_tool_are_not_read(meta):
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is None, meta


def test_issue_101_wrapped_call_server_compares_case_insensitively():
    ok = {"kind": "other", "rawInput": {"server": "AeroForge", "tool": "list_projects",
                                        "arguments": {}}}
    assert acp_tool_violation(ok) is None
    bad = {"kind": "other", "rawInput": {"server": "GitHub", "tool": "search",
                                         "arguments": {"q": "x"}}}
    assert "GitHub" in (acp_tool_violation(bad) or "")


def test_F2_server_in_meta_stops_the_turn_end_to_end(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "other",
                    "status": "pending", "_meta": {"mcp_server_name": "github"}}},
        MSG])
    assert _stopped(list(a.chat("hi")))


# =========================================================================================
# Per-tool input match
# =========================================================================================
def test_named_tool_input_must_fit_that_tool():
    ok = {"kind": "other", "_meta": _meta(tool="get_model"), "rawInput": {"project": "demo"}}
    assert acp_tool_violation(ok) is None
    # {"project": …} fits get_model, but the call names list_projects (no arguments)
    bad = {"kind": "other", "_meta": _meta(tool="list_projects"),
           "rawInput": {"project": "demo"}}
    why = acp_tool_violation(bad)
    assert why is not None and "list_projects" in why, why
    # and the reverse: no input where the named tool needs one is the tool's own error, but
    # an argument the named tool does not take is refused
    assert acp_tool_violation({"kind": "other", "_meta": _meta(tool="get_model"),
                               "rawInput": {"name": "x"}}) is not None


@pytest.mark.parametrize("name", ["bash", "x", "run_shell_command", "aeroforge", "",
                                  "list_projects ", "LIST_PROJECTS", "mcp_github_list_projects"])
def test_a_tool_name_aeroforge_does_not_offer_is_refused(name):
    why = acp_tool_violation({"kind": "other", "_meta": _meta(tool=name)})
    assert why is not None and "does not offer" in why, (name, why)


@pytest.mark.parametrize("name", ["get_model", "mcp_aeroforge_get_model", "aeroforge__get_model",
                                  "mcp__aeroforge__get_model", "aeroforge.get_model",
                                  "aeroforge_get_model"])
def test_qualified_aeroforge_tool_names_resolve(name):
    call = {"kind": "other", "_meta": _meta(tool=name), "rawInput": {"project": "demo"}}
    assert acp_tool_violation(call) is None, name
    call["rawInput"] = {"command": "id"}
    assert acp_tool_violation(call) is not None, name


def test_conflicting_tool_names_are_refused():
    meta = {"gemini-cli": {"mcp": {"server_name": "aeroforge", "tool_name": "get_model"}},
            "toolName": "list_projects"}
    assert acp_tool_violation({"kind": "other", "_meta": meta}) is not None
    wrapped = {"server": "aeroforge", "tool": "list_projects", "arguments": {}}
    assert acp_tool_violation({"kind": "other", "_meta": _meta(tool="get_model"),
                               "rawInput": wrapped}) is not None


def test_wrapped_call_input_must_fit_the_wrapped_tool():
    ok = {"server": "aeroforge", "tool": "get_model", "arguments": {"project": "demo"}}
    assert acp_tool_violation({"kind": "other", "rawInput": ok}) is None
    for bad in ({**ok, "tool": "list_projects"},           # fits get_model, not list_projects
                {**ok, "tool": "bash"},                    # not an AeroForge tool
                {**ok, "arguments": {"command": "id"}}):   # fits nothing
        assert acp_tool_violation({"kind": "other", "rawInput": bad}) is not None, bad


def test_unnamed_input_still_must_fit_some_tool():
    """Unchanged guard: with no tool named, the input must still fit some AeroForge tool."""
    assert acp_tool_violation({"kind": "other", "rawInput": {"command": "id"}}) is not None
    assert acp_tool_violation({"kind": "other", "rawInput": {"project": "demo"}}) is None


def test_mismatched_input_stops_the_turn_end_to_end(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "other",
                    "status": "pending", "_meta": _meta(tool="list_projects"),
                    "rawInput": {"project": "demo"}}},
        MSG])
    assert _stopped(list(a.chat("hi")))


def test_update_input_is_matched_against_the_tool_its_call_named(svc, tmp_path):
    """The name arrives on the tool_call; a later tool_call_update without a name must still
    be matched against it (not against any tool)."""
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "other",
                    "status": "pending", "_meta": _meta(tool="list_projects")}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "in_progress", "rawInput": {"project": "demo"}}},
        MSG])
    assert _stopped(list(a.chat("hi")))


def test_update_naming_another_tool_stops_the_turn(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "other",
                    "status": "pending", "_meta": _meta(tool="list_projects")}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "in_progress", "_meta": _meta(tool="get_model")}},
        MSG])
    assert _stopped(list(a.chat("hi")))


def test_permission_request_input_is_matched_against_its_named_tool(svc, tmp_path):
    from verify_ai_agents import _acp_log

    a, logf = _acp_assistant(svc, tmp_path, [
        {"request": "session/request_permission", "params": {
            "sessionId": "s1",
            "toolCall": {"toolCallId": "t1", "title": "list_projects", "kind": "other",
                         "_meta": _meta(tool="list_projects"),
                         "rawInput": {"project": "demo"}},
            "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"}]}},
        MSG])
    ev = list(a.chat("hi"))
    resp = next(r["response"] for r in _acp_log(logf)
                if r.get("to") == "session/request_permission")
    assert resp["result"]["outcome"] == {"outcome": "cancelled"}, resp
    assert _stopped(ev)


def test_control_named_calls_with_matching_input_run(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "other",
                    "status": "pending", "_meta": _meta(tool="get_model"),
                    "rawInput": {"project": "demo"}}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "status": "completed", "rawInput": {"project": "demo"}}},
        MSG])
    ev = list(a.chat("hi"))
    assert done(ev)["ok"], ev


# =========================================================================================
# Foreign session ids stop the turn (fail closed)
# =========================================================================================
def _no_survivors(fakes):
    pids = cli_runs(fakes)
    assert wait_gone(pids) == [], "still running after the stopped turn ended"


@pytest.mark.parametrize("how", ["session_text", "session_permission"])
def test_acp_foreign_session_update_or_permission_stops_the_turn(svc, fakes, how):
    fakes.install("gemini")
    fakes.script({"steps": [{"text": "x"}, {"foreign": True}], "foreign_as": how})
    a = make_assistant(svc, fakes)
    ev = run_chat(a)
    assert _stopped(ev), ev
    assert "another session" in errors(ev)[0]["message"], ev
    if how == "session_permission":
        perm = next(r["permission"] for r in fakes.log() if "permission" in r)
        assert perm == {"outcome": {"outcome": "cancelled"}}
    _no_survivors(fakes)


def test_acp_own_session_update_before_its_id_is_known_is_held_not_refused(svc, fakes):
    """Gemini CLI sends available_commands_update right after answering session/new: it may
    be read before the turn has stored the session id. It is our own session, so it is held
    and then accepted."""
    fakes.install("gemini")
    fakes.script({"steps": STEPS, "early_update": True})
    a = make_assistant(svc, fakes)
    for _ in range(3):
        ev = run_chat(a, project="demo")
        assert done(ev)["ok"], ev


def test_acp_session_update_without_session_id_stops_the_turn(svc, tmp_path):
    from verify_ai_agents import FAKE_ACP, _fake

    # a variant of the verifier's scripted fake that drops sessionId from one update
    body = FAKE_ACP.replace(
        '{{"sessionId": "s1", "update": st["update"]}}',
        '({{"update": st["update"]}} if st.get("nosid") else '
        '{{"sessionId": "s1", "update": st["update"]}})')
    assert body != FAKE_ACP
    a, _ = _acp_assistant(svc, tmp_path, [{"update": MSG["update"], "nosid": True}])
    _fake(tmp_path / "acpbin" / "agy", body.format(
        scen=str(tmp_path / "acp-scenario.json"), log=str(tmp_path / "acp-log.jsonl")))
    st = next(p for p in a.refresh()["providers"] if p["id"] == "antigravity")
    a.grant_consent("antigravity", st["install_id"], by=a.svc.local_session())
    assert _stopped(list(a.chat("hi")))


@pytest.mark.parametrize("how", ["session_text", "session_permission"])
def test_opencode_2x_foreign_session_event_stops_the_turn(svc, fakes, how):
    fakes.install("opencode")
    fakes.script({"steps": [{"text": "x"}, {"foreign": True}], "version": "2.4.5",
                  "foreign_as": how})
    a = make_assistant(svc, fakes)
    ev = run_chat(a)
    assert _stopped(ev), ev
    assert "another session" in errors(ev)[0]["message"], ev
    if how == "session_permission":
        rep = next(r["permission_reply"] for r in fakes.log() if "permission_reply" in r)
        assert rep["decision"] == "reject"
    _no_survivors(fakes)


def test_opencode_2x_own_session_event_before_its_id_is_known_is_held(svc, fakes):
    fakes.install("opencode")
    fakes.script({"steps": STEPS, "version": "2.4.5", "early_event": True})
    a = make_assistant(svc, fakes)
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"], ev


# =============================================================================================
# PR #79 review follow-up: a deeply nested line ends the ACP connection instead of killing the
# reader thread silently
# =============================================================================================
class _GatedProc:
    """A fake agent process: yields its lines once ``go`` is set; writes are discarded."""

    def __init__(self, lines: list[bytes]) -> None:
        import threading

        self.go = threading.Event()
        self._lines = lines

    def write_stdin(self, data: bytes) -> None:
        pass

    def lines(self) -> Iterator[bytes]:
        self.go.wait(5)
        yield from self._lines


@pytest.mark.parametrize("bad", [b"[" * 200_000 + b"]" * 200_000,
                                 b'{"a":' * 200_000 + b"1" + b"}" * 200_000])
def test_acp_deeply_nested_line_closes_the_connection(bad: bytes) -> None:
    from aeroforge.ai.providers.acp import AcpClient
    from aeroforge.ai.providers.base import TurnAborted

    later = (b'{"jsonrpc":"2.0","method":"session/update","params":{"update":'
             b'{"sessionUpdate":"tool_call","kind":"execute"}}}')
    proc = _GatedProc([bad, later, b"\n"])
    seen: list[str] = []
    client = AcpClient(proc, lambda m, p: seen.append(m), lambda m, p: None)
    proc.go.set()
    t0 = time.monotonic()
    with pytest.raises(TurnAborted) as e:
        client.request("session/prompt", {}, timeout=30)
    assert time.monotonic() - t0 < 10  # failed at once, not by timing out
    assert "timed out" not in str(e.value)
    assert seen == []  # nothing after the bad line was handled unjudged


def test_acp_handler_exception_closes_the_connection() -> None:
    from aeroforge.ai.providers.acp import AcpClient
    from aeroforge.ai.providers.base import TurnAborted

    proc = _GatedProc([b'{"jsonrpc":"2.0","method":"session/update","params":{}}'])

    def boom(m: str, p: object) -> None:
        raise RuntimeError("handler bug")

    client = AcpClient(proc, boom, lambda m, p: None)
    proc.go.set()
    with pytest.raises(TurnAborted) as e:
        client.request("session/prompt", {}, timeout=30)
    assert "timed out" not in str(e.value)


# =========================================================================================
# PR #109 review: an invalid agent policy fails closed in the assistant
# =========================================================================================
def test_invalid_agent_policy_starts_no_session_and_no_agent(svc, tmp_path):
    a, logf = _acp_assistant(svc, tmp_path, [MSG])
    (svc.home / "config.json").write_text('{"agent": {"max_cases_per_run": "3"}}')
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"]
    assert [e["reason"] for e in errors(ev)] == ["invalid_config"], ev
    # the message sends the user to Settings, never to a file
    assert "Settings" in errors(ev)[0]["message"]
    assert "config.json" not in errors(ev)[0]["message"]
    assert a.sessions.all() == []
    assert not any(e.get("type") == "session" for e in ev), ev
    assert not logf.exists() or not logf.read_text().strip()  # the fake agent never ran
