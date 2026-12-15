"""Agent-CLI providers with fake CLIs: detection, probe cache, sign-in, each wire protocol, tool
calls through the real MCP server + bridge + gateway, tiers, limits, cancel/timeout tree kill,
secrets, and the autonomous agent flow (build a plane, run, report, undo).

The fakes (tests/fake_agents/fake_agent.py) speak each CLI's protocol; no real CLI, model or
network is used.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time

import pytest
import service_toy_plugins as TP
from ai_fakes import (
    CLI_NAMES,
    Fakes,
    alive,
    cli_runs,
    consent,
    done,
    errors,
    make_assistant,
    run_chat,
    wait_gone,
)

from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ConflictError
from aeroforge.service.service import model_provenance

PROVIDERS = ["claude", "codex", "opencode", "antigravity"]
EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "77 kg"}]


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = s.local_session("alice")
    for name in ("Demo", "Other"):
        s.create_project(name, model=TP.model_dict(), template="toy-fixed-wing", by=me)
    return s


@pytest.fixture
def fakes(tmp_path):
    return Fakes(tmp_path / "fakes")


def agent(svc, fakes, provider, steps, **script):
    """An assistant whose only CLI is ``provider``'s fake, switched on, running ``steps``."""
    fakes.install(CLI_NAMES[provider])
    fakes.script({"steps": steps, **script})
    a = make_assistant(svc, fakes)
    if provider == "antigravity":  # partial restriction: one-time in-panel consent
        consent(a, provider)
    assert a.status()["provider"] == provider
    return a


# =========================================================================================
# detection
# =========================================================================================
def test_detects_every_fake_cli_with_version_auth_and_defaults(svc, fakes):
    fakes.install("claude", "codex", "opencode", "agy")
    a = make_assistant(svc, fakes)
    st = {p["id"]: p for p in a.refresh()["providers"]}
    assert {k: (v["found"], v["version"]) for k, v in st.items() if v["found"]} == {
        "claude": (True, "2.1.0"), "codex": (True, "0.177.0"), "opencode": (True, "1.0.0"),
        "antigravity": (True, "1.2.3")}
    # Windows spells the suffix as PATHEXT does (claude.EXE); its file names ignore case
    assert os.path.normcase(st["claude"]["path"]) == os.path.normcase(str(fakes.path("claude")))
    assert st["claude"]["auth"] == "signed_in" and st["codex"]["auth"] == "signed_in"
    assert st["opencode"]["auth"] == "unknown" and st["antigravity"]["auth"] == "unknown"
    # fully restricted providers are on and usable (Codex hardened, so full)
    for pid in ("claude", "opencode", "codex"):
        assert st[pid]["enabled"] and st[pid]["usable"] and st[pid]["tools_restricted"] == "full"
        assert not st[pid]["consent_required"]
    assert st["opencode"]["api"] == "1"
    # Antigravity stays partial: listed, but usable only after the one-time consent
    ag = st["antigravity"]
    assert ag["tools_restricted"] == "partial" and ag["consent_required"]
    assert not ag["consented"] and not ag["usable"] and "consent" in ag["message"]
    assert "read and write files" in ag["consent_text"] and "access token" in ag["consent_text"]
    assert st["cursor"]["turns_supported"] is False and st["cursor"]["found"] is False
    assert a.status()["provider"] == "claude" and a.status()["available"]
    # models come from the catalog with efforts
    claude_models = {m["id"] for m in st["claude"]["models"]}
    assert "claude-opus-5-5" in claude_models and st["claude"]["model"] in claude_models


def test_version_probe_is_cached_by_fingerprint(svc, fakes):
    (claude,) = fakes.install("claude")
    a = make_assistant(svc, fakes)
    a.refresh()
    a.refresh()
    a.status()
    assert fakes.probes("claude", "version") == 1
    fakes.change(claude)  # new size/mtime: new fingerprint
    a.refresh()
    assert fakes.probes("claude", "version") == 2


def test_signed_out_shows_login_command_and_auto_pick_moves_on(svc, fakes):
    fakes.install("claude", "opencode")
    fakes.script({"auth": False, "steps": [{"text": "x"}]})
    a = make_assistant(svc, fakes)
    st = a.refresh()
    claude = {p["id"]: p for p in st["providers"]}["claude"]
    assert claude["found"] and claude["auth"] == "signed_out" and not claude["usable"]
    assert claude["login_command"] == "claude auth login"
    assert "claude auth login" in claude["message"]
    assert st["provider"] == "opencode" and st["automatic"]
    # AeroForge never runs a login itself
    assert not [r for r in fakes.log() if "login" in r.get("argv", []) and "status" not in r["argv"]]
    # an explicit pick of the signed-out provider explains, quietly, what to run
    ev = run_chat(a, "hi", provider="claude")
    assert errors(ev)[0]["reason"] == "no_provider" and "claude auth login" in errors(ev)[0]["message"]


def test_choice_persists_and_falls_back_when_unusable(svc, fakes):
    fakes.install("claude", "opencode")
    a = make_assistant(svc, fakes)
    assert a.status()["provider"] == "claude"
    st = a.update_settings({"provider": "opencode", "providers": {
        "opencode": {"model": "anthropic/claude-sonnet-5-5"}}}, by=a.svc.local_session())
    assert st["provider"] == "opencode" and st["chosen"] == "opencode" and not st["automatic"]
    doc = json.loads((svc.home / "config.json").read_text())["assistant"]
    assert doc["provider"] == "opencode"
    assert make_assistant(svc, fakes).status()["provider"] == "opencode"  # persisted
    fakes.path("opencode").unlink()
    st = a.refresh(force=True)
    assert st["provider"] == "claude" and st["chosen"] == "opencode" and st["automatic"]


def test_custom_binary_path_and_rescan_without_restart(svc, fakes, tmp_path):
    a = make_assistant(svc, fakes)
    assert a.status()["available"] is False
    (elsewhere,) = fakes.install("claude", where=tmp_path / "opt" / "bin")
    st = a.update_settings({"providers": {"claude": {"binary_path": str(elsewhere)}}}, by=a.svc.local_session())
    assert st["provider"] == "claude"
    a.update_settings({"providers": {"claude": None}}, by=a.svc.local_session())
    assert a.refresh(force=True)["available"] is False
    fakes.install("opencode")  # installed while AeroForge runs
    assert a.refresh(force=True)["provider"] == "opencode"


def test_detection_never_runs_a_turn_or_starts_mcp(svc, fakes):
    fakes.install("claude", "codex", "opencode", "agy")
    a = make_assistant(svc, fakes)
    a.refresh(force=True)
    argvs = [r["argv"] for r in fakes.log() if "argv" in r]
    allowed = (["--version"], ["auth", "status", "--json"], ["login", "status"],
               ["acp", "--help"], ["exec", "--help"], ["serve", "--help"])
    assert argvs and all(v in allowed for v in argvs), argvs


# =========================================================================================
# turns over each provider's protocol
# =========================================================================================
@pytest.mark.parametrize("provider", PROVIDERS)
def test_turn_streams_text_and_tool_calls_through_the_gateway(svc, fakes, provider, caplog):
    steps = [{"call": "list_projects", "args": {}, "save": "ps"},
             {"call": "get_model", "args": {"project": "demo"}, "save": "m"},
             {"text": "Pilot mass: "},
             {"text_from": "m", "path": ["model", "mass", "items", "pilot", "mass"]}]
    a = agent(svc, fakes, provider, steps)
    with caplog.at_level(logging.DEBUG):
        ev = run_chat(a, "what is the pilot mass?", project="demo")
    end = done(ev)
    assert end["ok"], ev
    assert end["provenance"] == "ai_hypothesis"
    assert ev[0]["type"] == "session" and ev[0]["provider"] == provider
    calls = [e for e in ev if e["type"] == "tool_call"]
    assert [(c["name"], c["ok"]) for c in calls] == [("list_projects", True), ("get_model", True)]
    text = "".join(e["delta"] for e in ev if e["type"] == "text")
    pilot = svc.get_model("demo")["model"]["mass"]["items"]["pilot"]["mass"]
    assert json.dumps(pilot) in text and json.dumps(pilot) in end["text"]
    # the agent ran in an empty temporary folder that is gone, marked as agent context, with
    # AeroForge's own environment variables removed
    probes = (["--version"], ["auth", "status", "--json"], ["login", "status"], ["acp", "--help"],
              ["exec", "--help"], ["serve", "--help"])
    start = next(r for r in fakes.log() if "argv" in r and r["argv"] not in probes
                 and "list" not in r["argv"])
    assert "aeroforge-agent-" in start["cwd"] and not os.path.exists(start["cwd"])
    assert start["agent_context"] == "1" and "AEROFORGE_HOME" not in start["env_keys"]
    # the per-turn bridge token never appears on a command line, in events or in logs
    token = fakes.wait_log("observed_bridge_token")["observed_bridge_token"]
    blob = json.dumps([r.get("argv") for r in fakes.log()]) + json.dumps(ev) + caplog.text
    assert token not in blob
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    # follow-up turns continue the same session (history folded into the prompt)
    ev2 = run_chat(a, "and again?", session_id=ev[0]["session"])
    assert done(ev2)["ok"] and ev2[0]["session"] == ev[0]["session"]


def test_claude_invocation_disables_builtins_and_isolates_mcp(svc, fakes):
    a = agent(svc, fakes, "claude", [{"text": "ok"}])
    run_chat(a)
    argv = next(r["argv"] for r in fakes.log() if "-p" in r.get("argv", []))
    i = argv.index("--tools")
    assert argv[i + 1] == ""
    assert "--strict-mcp-config" in argv and argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert argv[argv.index("--allowedTools") + 1] == "mcp__aeroforge"
    assert json.loads(argv[argv.index("--settings") + 1]) == {"disableAllHooks": True}
    assert "--no-session-persistence" in argv and "--disable-slash-commands" in argv


def test_claude_retries_without_session_persistence_flag(svc, fakes):
    a = agent(svc, fakes, "claude", [{"text": "old"}], old_flags=True)
    ev = run_chat(a)
    assert done(ev)["ok"] and done(ev)["text"] == "old"


def test_codex_launch_is_hardened_and_ignores_user_config(svc, fakes):
    from aeroforge.ai.providers.codex import HARDENING

    a = agent(svc, fakes, "codex", [{"text": "ok"}],
              user_servers=[{"name": "github", "enabled": True}])
    assert done(run_chat(a))["ok"]
    rec = next(r for r in fakes.log() if "config" in r)
    conf = rec["config"]
    for kv in HARDENING:
        k, _, v = kv.partition("=")
        assert conf[k] == v, k
    assert conf["features.shell_tool"] == "false" and conf["web_search"] == '"disabled"'
    turn = next(r["argv"] for r in fakes.log() if r.get("argv", [None])[0] == "exec"
                and "--json" in r["argv"])
    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral",
                 "--skip-git-repo-check"):
        assert flag in turn
    assert turn[turn.index("--sandbox") + 1] == "read-only"
    # the user's config (and so their MCP servers) is never loaded: no `mcp list` either
    assert not [r for r in fakes.log() if "mcp" in (r.get("argv") or [])]


@pytest.mark.parametrize("version,flags,why", [
    ("0.146.9", None, "older than 0.147.0"),
    ("0.177.0", ["--json", "--ephemeral", "--sandbox", "--config", "--skip-git-repo-check"],
     "`--ignore-user-config`, `--ignore-rules`")])
def test_codex_without_every_hardening_flag_is_refused(svc, fakes, version, flags, why):
    fakes.install("codex")
    fakes.script({"steps": [{"text": "x"}], "version": version,
                  **({"codex_help_flags": flags} if flags is not None else {})})
    a = make_assistant(svc, fakes)
    st = next(p for p in a.refresh()["providers"] if p["id"] == "codex")
    assert st["found"] and not st["turns_supported"] and not st["usable"]
    assert why in st["unsupported_reason"], st["unsupported_reason"]
    msg = a.status()["message"]
    assert not a.status()["available"] and msg.startswith("No AI agent is ready. Codex: ")
    assert not [r for r in fakes.log() if "--json" in (r.get("argv") or [])]


def test_opencode_password_only_in_env_and_tools_wildcarded_off(svc, fakes):
    a = agent(svc, fakes, "opencode", [{"text": "ok"}])
    assert done(run_chat(a))["ok"]
    cfg = next(r["config"] for r in fakes.log() if "config" in r)
    assert cfg["tools"] == {"*": False, "aeroforge_*": True}
    assert cfg["permission"] == {"*": "deny", "aeroforge_*": "allow"}
    serve = next(r for r in fakes.log() if r.get("argv", [None])[0] == "serve"
                 and "--help" not in r["argv"])
    assert "OPENCODE_SERVER_PASSWORD" in serve["env_keys"]
    assert not [x for x in serve["argv"] if "password" in x.lower()]


# OpenCode 1.x: the message POST can return before its last text deltas (#260). Three text
# parts around a tool call; the streamed text must equal the message's text, once.
OC_STEPS = [{"call": "get_model", "args": {"project": "demo"}, "save": "m"},
            {"text": "Pilot mass: "},
            {"text_from": "m", "path": ["model", "mass", "items", "pilot", "mass"]},
            {"text": " kg."}]


def _oc_text(svc):
    pilot = svc.get_model("demo")["model"]["mass"]["items"]["pilot"]["mass"]
    return ["Pilot mass: ", json.dumps(pilot), " kg."]


def _deltas(ev):
    return [e["delta"] for e in ev if e["type"] == "text"]


def test_opencode_1x_all_deltas_stream_as_they_arrive(svc, fakes):
    a = agent(svc, fakes, "opencode", OC_STEPS)
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"], ev
    assert _deltas(ev) == _oc_text(svc)  # nothing added after the response
    assert done(ev)["text"] == "".join(_oc_text(svc))


@pytest.mark.parametrize("release", ["never", "on_delete"])
def test_opencode_1x_text_the_response_overtakes_is_streamed_once(svc, fakes, monkeypatch,
                                                                    release):
    """The last two deltas come after the response: never, or only when the session is
    deleted (after the turn stopped reading text). The turn waits ``V1_STREAM_DRAIN_S`` for
    them, then streams the rest of the message's text itself; the late deltas are not sent
    again."""
    from aeroforge.ai.providers import opencode as OC

    monkeypatch.setattr(OC, "V1_STREAM_DRAIN_S", 0.5, raising=False)
    a = agent(svc, fakes, "opencode", OC_STEPS, hold_last=2, release=release)
    ev = run_chat(a, project="demo")
    end = done(ev)
    assert end["ok"], ev
    text = "".join(_oc_text(svc))
    assert "".join(_deltas(ev)) == text and end["text"] == text
    assert _deltas(ev)[0] == "Pilot mass: "
    assert fakes.wait_log("holding")["holding"] == 2
    if release == "on_delete":  # they did reach the stream, and were dropped there
        assert fakes.wait_log("released")["released"] == 2


def test_opencode_1x_late_deltas_inside_the_wait_stream_as_deltas(svc, fakes, monkeypatch):
    """Deltas that arrive within the wait stream as they come, and the turn ends on the idle
    event that follows them."""
    from aeroforge.ai.providers import opencode as OC

    monkeypatch.setattr(OC, "V1_STREAM_DRAIN_S", 30.0, raising=False)
    a = agent(svc, fakes, "opencode", OC_STEPS, hold_last=2, release="after_response",
              release_delay=0.2)
    t0 = time.monotonic()
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"], ev
    assert _deltas(ev) == _oc_text(svc)
    assert time.monotonic() - t0 < 25  # ended by the stream, not by the 30 s bound


def test_opencode_1x_without_deltas_streams_the_response_text(svc, fakes, monkeypatch):
    from aeroforge.ai.providers import opencode as OC

    monkeypatch.setattr(OC, "V1_STREAM_DRAIN_S", 30.0, raising=False)
    a = agent(svc, fakes, "opencode", OC_STEPS, stream_text=False)
    t0 = time.monotonic()
    ev = run_chat(a, project="demo")
    assert done(ev)["ok"], ev
    assert _deltas(ev) == ["".join(_oc_text(svc))]
    assert time.monotonic() - t0 < 25  # the idle event ends the wait


def test_opencode_1x_missing_text_is_the_unstreamed_tail():
    from aeroforge.ai.providers.opencode import _v1_missing

    final = [("a", "Pilot mass: "), ("b", "80.0"), ("c", " kg.")]
    assert _v1_missing(final, {}, []) == "Pilot mass: 80.0 kg."
    assert _v1_missing(final, {"a": "Pilot mass: ", "b": "8"}, ["Pilot mass: ", "8"]) == "0.0 kg."
    full = {"a": "Pilot mass: ", "b": "80.0", "c": " kg."}
    assert _v1_missing(final, full, list(full.values())) == ""
    # a part whose streamed text is not a prefix of its final text gets nothing more
    assert _v1_missing(final, {"a": "Pilot weight"}, ["Pilot weight"]) == "80.0 kg."
    # without part ids: the rest of the joined text, if the stream is a prefix of it
    no_ids = [(None, "Pilot mass: "), (None, "80.0")]
    assert _v1_missing(no_ids, {}, ["Pilot ", "mass: 8"]) == "0.0"
    assert _v1_missing(no_ids, {}, ["Pilot weight"]) == ""


def test_antigravity_offers_no_fs_or_terminal_and_never_grants(svc, fakes):
    a = agent(svc, fakes, "antigravity", [{"call": "list_projects", "args": {}}],
              ask_permission=True)
    assert done(run_chat(a))["ok"]
    caps = next(r["client_capabilities"] for r in fakes.log() if "client_capabilities" in r)
    assert caps == {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
    rec = next(r for r in fakes.log() if "mcp_servers" in r)
    assert [s["name"] for s in rec["mcp_servers"]] == ["aeroforge"]
    # even a request for an AeroForge tool is cancelled (as T3 Code does, never grant)
    perm = next(r["permission"] for r in fakes.log() if "permission" in r)
    assert perm["outcome"] == {"outcome": "cancelled"}
    assert not [r for r in fakes.log() if r.get("tool") == "list_projects"]
    launch = next(r for r in fakes.log() if r.get("argv", [None])[:1] == ["acp"]
                  and "--help" not in r["argv"])
    assert launch["argv"] == ["acp", "--sandbox", "--disable-telemetry"]
    assert os.path.realpath(rec["cwd"]) == os.path.realpath(launch["cwd"])
    assert "aeroforge-agent-" in launch["cwd"] and not os.path.exists(launch["cwd"])


def test_antigravity_signed_out_is_reported_on_first_use(svc, fakes):
    a = agent(svc, fakes, "antigravity", [{"text": "x"}], auth=False)
    ev = run_chat(a)
    assert errors(ev)[0]["reason"] == "auth" and "`agy`" in errors(ev)[0]["message"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_builtin_tool_use_stops_the_turn(svc, fakes, provider):
    a = agent(svc, fakes, provider, [{"foreign": True}])
    t0 = time.monotonic()
    ev = run_chat(a)
    assert errors(ev)[0]["reason"] == "protocol", ev
    assert time.monotonic() - t0 < 25  # stopped, not waited out
    pids = cli_runs(fakes)
    assert wait_gone(pids) == [], "still running after the stopped turn ended"


# =========================================================================================
# tiers, limits, cancel, timeout
# =========================================================================================
@pytest.mark.parametrize("provider", PROVIDERS)
def test_propose_mode_refuses_agent_tools(svc, fakes, provider):
    a = agent(svc, fakes, provider, [
        {"call": "create_project", "args": {"name": "Sneaky", "project_id": "sneaky"}},
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "m"}},
        {"text": "tried"}])
    head = svc.head_of("demo")
    ev = run_chat(a, mode="propose")
    assert done(ev)["ok"]
    refused = [r for r in fakes.log() if "tool" in r]
    assert [(r["tool"], r["ok"], r["result"]["error"]["code"]) for r in refused] == [
        ("create_project", False, "permission_denied"), ("apply_change", False, "permission_denied")]
    assert not svc.project_exists("sneaky") and svc.head_of("demo") == head
    shown = [(e["name"], e["ok"], e["error"]) for e in ev if e["type"] == "tool_call"]
    assert shown == [("create_project", False, "permission_denied"),
                     ("apply_change", False, "permission_denied")]


@pytest.mark.parametrize("provider", ["claude", "antigravity"])
def test_tool_call_limit_stops_the_turn(svc, fakes, provider):
    a = agent(svc, fakes, provider, [{"call": "list_projects", "args": {}}] * 4 + [{"sleep": 30}])
    a.update_settings({"limits": {"max_tool_calls": 2}}, by=a.svc.local_session())
    ev = run_chat(a)
    assert errors(ev)[-1]["reason"] == "limit", ev
    assert next(e for e in ev if e["type"] == "limit")["message"].startswith("tool-call limit")
    assert len([e for e in ev if e["type"] == "tool_call"]) == 2
    s = a.session(ev[0]["session"]).summary()
    assert s["limit_hit"].startswith("tool-call limit")


def test_run_limit_refuses_runs(svc, fakes):
    a = agent(svc, fakes, "claude", [{"call": "run_analyses", "args": {"project": "demo"}},
                                     {"text": "x"}])
    a.update_settings({"limits": {"max_runs": 0}}, by=a.svc.local_session())
    ev = run_chat(a)
    assert errors(ev)[-1]["reason"] == "limit"
    assert svc.list_runs("demo") == []


@pytest.mark.parametrize("provider", PROVIDERS)
def test_cancel_kills_the_whole_process_tree(svc, fakes, provider):
    a = agent(svc, fakes, provider, [{"spawn_sleeper": True}, {"sleep": 120}])
    out: list = []
    t = threading.Thread(target=lambda: out.extend(run_chat(a)))
    t.start()
    sleeper = fakes.wait_log("sleeper")["sleeper"]
    sid = next(s.id for s in a.sessions.all())
    assert alive(sleeper)
    a.cancel(sid)
    t.join(30)
    assert not t.is_alive()
    assert errors(out)[-1]["reason"] == "cancelled"
    # the cancelled tree must not outlive the turn (on Windows the CLI is the launcher's
    # grandchild; #251, #257). wait_gone allows 10 s, so this catches only a process that
    # never dies: that kill_tree has waited for every process before the stream ends is
    # checked, with no allowance, in test_ai_kill_tree.py
    pids = cli_runs(fakes)
    assert wait_gone([sleeper, *pids]) == [], "still running after the cancelled turn ended"


def test_wall_time_limit_times_out_and_kills(svc, fakes):
    # The sleeper is started before the fake connects to the MCP server (issue #255): that
    # start-up imports AeroForge and took 2.1 to 2.9 s of the 4 s limit on loaded Windows
    # runners, so the limit could end the turn before the sleeper existed and nothing in the
    # tree was left to check. Started first, it runs within about 0.7 s of the turn's start.
    a = agent(svc, fakes, "claude", [{"sleep": 120}], before_mcp=[{"spawn_sleeper": True}])
    a.update_settings({"limits": {"max_wall_s": 4}}, by=a.svc.local_session())
    t0 = time.monotonic()
    ev = run_chat(a)
    assert errors(ev)[-1]["reason"] == "timeout" and time.monotonic() - t0 < 30
    sleeper = fakes.wait_log("sleeper", timeout=0)["sleeper"]  # started before the limit
    time.sleep(0.3)
    assert not alive(sleeper)


def test_closing_the_stream_cancels_the_agent(svc, fakes):
    a = agent(svc, fakes, "claude", [{"spawn_sleeper": True}, {"sleep": 120}])
    it = a.chat("hi")
    assert next(it)["type"] == "session"
    sleeper = fakes.wait_log("sleeper")["sleeper"]
    it.close()  # the HTTP client went away
    end = time.monotonic() + 20
    while time.monotonic() < end and alive(sleeper):
        time.sleep(0.1)
    assert not alive(sleeper)


# =========================================================================================
# Autonomous agent tier — build a plane, run, report; labels; undo
# =========================================================================================
def build_plane_steps() -> list[dict]:
    return [
        {"call": "get_model_schema", "args": {}},
        {"call": "list_node_types", "args": {}},
        {"call": "create_project", "args": {"name": "Agent Plane", "project_id": "agentplane",
                                            "model": TP.model_dict(),
                                            "message": "agent: initial aircraft"}},
        {"call": "add_analysis_node", "args": {"project": "agentplane", "name": "planform",
                                               "type": "test.planform",
                                               "settings": {"wing": "main_wing"}}},
        {"call": "add_analysis_node", "args": {"project": "agentplane", "name": "mass",
                                               "type": "test.mass_sum"}},
        {"call": "add_analysis_node", "args": {"project": "agentplane", "name": "loading",
                                               "type": "test.wing_loading"}},
        {"call": "connect_nodes", "args": {"project": "agentplane", "node": "loading",
                                           "role": "planform", "source": "planform"}},
        {"call": "connect_nodes", "args": {"project": "agentplane", "node": "loading",
                                           "role": "mass", "source": "mass"}},
        {"call": "apply_change", "args": {"project": "agentplane", "edits": EDIT,
                                          "message": "agent: pilot 77 kg"}},
        {"call": "run_analyses", "args": {"project": "agentplane", "wait_s": 60}, "save": "run"},
        {"call": "get_results", "args": {"project": "agentplane", "nodes": ["loading"]},
         "save": "res"},
        {"call": "generate_report", "args": {"project": "agentplane"}, "save": "rep"},
        {"text": "Wing loading [kg/m^2] from run: "},
        {"text_from": "res", "path": ["results", 0, "outputs", "wing_loading"]},
    ]


def test_agent_builds_runs_and_reports_a_plane_end_to_end(svc, fakes):
    a = agent(svc, fakes, "claude", build_plane_steps())
    ev = run_chat(a, "make me a small plane and test it")
    end = done(ev)
    assert end["ok"], errors(ev)
    bad = [r for r in fakes.log() if "tool" in r and not r["ok"]]
    assert not bad, bad
    # the project exists, its head is agent_applied, authored by the agent, not approved
    info = svc.open_project("agentplane")
    assert info["head_status"] == "agent_applied"
    revs = svc.list_revisions("agentplane")
    assert len(revs) == 2 and all(r["author_kind"] == "ai_agent" for r in revs)
    assert all(r["status"] == "agent_applied" and r["approval"] is None for r in revs)
    assert model_provenance(svc.get_revision("agentplane")) == "ai_hypothesis"
    # the number in the reply is the run's result, nothing else
    res = svc.get_results("agentplane", nodes=["loading"])["results"][0]
    assert res["state"] == "fresh"
    assert json.dumps(res["outputs"]["wing_loading"]) in end["text"]
    run = next(r for r in fakes.log() if r.get("tool") == "run_analyses")["result"]
    assert run["state"] == "completed" and run["result"]["revision"] == info["head"]
    # live activity: tool calls, revisions, the run (started + finished), project creation
    kinds = {e["type"] for e in ev}
    assert {"tool_call", "revision", "run", "project"} <= kinds
    runs = [e for e in ev if e["type"] == "run" and e["kind"] == "run"]
    assert [r["state"] for r in runs][:1] == ["started"] and runs[-1]["state"] == "completed"
    # the report says which revisions are agent-applied and unreviewed
    rep = next(r for r in fakes.log() if r.get("tool") == "generate_report")["result"]
    md = svc.report_file("agentplane", rep["id"], "report.md")[0].decode()
    assert "Agent-applied, not reviewed by a human" in md and info["head"][:12] in md
    ev_json = json.loads(svc.report_file("agentplane", rep["id"], "evidence.json")[0])
    assert {r["id"] for r in ev_json["agent_applied_unreviewed"]} == {r["id"] for r in revs}
    # a human can still approve, and only then is it human_approved
    me = svc.local_session("alice")
    svc.approve_revision("agentplane", info["head"], by=me)
    assert svc.open_project("agentplane")["head_status"] == "approved"
    assert model_provenance(svc.get_revision("agentplane")) == "human_approved"
    summary = a.session(ev[0]["session"]).summary()
    assert summary["created_projects"] == ["agentplane"] and len(summary["runs"]) >= 1


def test_undo_restores_every_touched_project_in_one_call(svc, fakes):
    me = svc.local_session("alice")
    before = {p: (svc.head_of(p), svc.get_graph_definition(p)["definition"])
              for p in ("demo", "other")}
    nrev = {p: len(svc.list_revisions(p)) for p in ("demo", "other")}
    a = agent(svc, fakes, "claude", [
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "a"}},
        {"call": "apply_change", "args": {"project": "other", "edits": EDIT, "message": "b"}},
        {"call": "remove_analysis_node", "args": {"project": "other", "name": "acc"}},
        {"call": "create_project", "args": {"name": "Scratch", "project_id": "scratch",
                                            "model": TP.model_dict()}},
        {"text": "changed"}])
    ev = run_chat(a)
    assert done(ev)["ok"]
    assert all(svc.head_of(p) != before[p][0] for p in before)
    assert svc.get_graph_definition("other")["definition"] != before["other"][1]
    sid = ev[0]["session"]
    out = a.undo(sid, by=me)
    assert {r["project"] for r in out["restored"]} == {"demo", "other"} and not out["errors"]
    assert out["created"] == ["scratch"]
    for p, (head, graph) in before.items():
        assert svc.head_of(p) == head and svc.get_graph_definition(p)["definition"] == graph
        assert len(svc.list_revisions(p)) == nrev[p] + 1  # history kept
    # the created project is only removed on a separate, confirmed request
    assert svc.project_exists("scratch")
    with pytest.raises(Exception, match="not created by this chat"):
        a.delete_created(sid, ["demo"], by=me)
    a.delete_created(sid, ["scratch"], by=me)
    assert not svc.project_exists("scratch") and any((svc.home / "trash").iterdir())
    # an undone chat does not continue
    with pytest.raises(ConflictError, match="undone"):
        run_chat(a, session_id=sid)


def test_mode_can_switch_per_chat(svc, fakes):
    a = agent(svc, fakes, "claude", [
        {"call": "apply_change", "args": {"project": "demo", "edits": EDIT, "message": "m"}}])
    head = svc.head_of("demo")
    ev = run_chat(a, mode="propose")
    assert svc.head_of("demo") == head
    ev2 = run_chat(a, session_id=ev[0]["session"], mode="agent")
    assert ev2[0]["mode"] == "agent" and svc.head_of("demo") != head


def test_a_reused_pid_is_not_taken_for_a_surviving_cli_run(svc, fakes):
    """#220: Windows reuses PIDs within seconds, so a short probe's PID could belong to another
    test's process when a survivor check looks (seen: a --version probe's PID held by another
    xdist worker's process). Each fake CLI run logs its start time, and a process with that PID
    but another start time is not counted."""
    from aeroforge.portable.procs import process_start_time

    me, started = os.getpid(), process_start_time()
    assert started is not None
    assert alive(me, started) and wait_gone([(me, started)], timeout=0) != []
    assert not alive(me, started - 0.12) and wait_gone([(me, started - 0.12)], timeout=0) == []
    a = agent(svc, fakes, "claude", [{"text": "hi"}])
    assert done(run_chat(a))["ok"]
    runs = cli_runs(fakes)
    assert runs and all(isinstance(s, float) for _, s in runs), runs
