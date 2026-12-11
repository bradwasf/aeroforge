"""Independent verification of PR #47 (feat/ai-agents, T25: D-048, D-049, D-049 amendment 1).

Written by the verifier, not the implementer. Criteria were committed before testing
(validation/reports/ai-agents-verification.md §0). Every defect is a strict xfail with a
minimal reproducer; the passing tests are independent re-checks of the claims in
docs/design/ai-agents.md.

No real agent CLI is run: every CLI here is a fake written into ``tmp_path`` and found through
an explicit ``env`` PATH; no prompt reaches any model or network.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import service_toy_plugins as TP
from ai_fakes import Fakes, alive, done, errors, make_assistant

from aeroforge.ai import shellenv
from aeroforge.ai.bridge import ToolBridge
from aeroforge.ai.config import Limits
from aeroforge.ai.probe import ProbeCache, parse_version, resolve_command, resolve_command_all
from aeroforge.ai.providers.acp import parse_antigravity_version
from aeroforge.ai.providers.base import DetectContext
from aeroforge.ai.session import AgentSession, LimitReachedError
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import (
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    ProjectUnreadableError,
)
from aeroforge.service.service import AeroForgeService as _Svc
from aeroforge.service.tools import TIERS, AgentGateway, AgentPermissions, tool_catalog

PY = sys.executable
EDIT = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "77 kg"}]


@pytest.fixture
def svc(tmp_path):
    s = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = s.local_session("alice")
    for name in ("Demo", "Other", "Third"):
        s.create_project(name, model=TP.model_dict(), template="toy-fixed-wing", by=me)
    return s


def _script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    assert port not in (47610, 47611)
    return port


def _kill(pid: int | None) -> None:
    if pid:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


# =========================================================================================
# E1 detection
# =========================================================================================
def _real_shell_path(shell: str, home: Path, rc_name: str, rc: str, monkeypatch) -> dict:
    home.mkdir(parents=True, exist_ok=True)
    (home / rc_name).write_text(rc, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ZDOTDIR", str(home))
    return shellenv._read_login_shell(shell, shellenv.LOGIN_SHELL_ENV_NAMES, 15.0)


@pytest.mark.parametrize(("shell", "rc_name"), [("/bin/zsh", ".zshrc"),
                                                ("/bin/bash", ".bash_profile")])
def test_E1_1_real_login_shell_path_with_rc_noise(tmp_path, monkeypatch, shell, rc_name):
    """zsh and bash (this host's): a PATH entry added in the rc file is captured; rc chatter
    on stdout does not leak into the value (marker parsing)."""
    marker = str(tmp_path / f"marker {Path(shell).name}")  # a space in the entry
    out = _real_shell_path(shell, tmp_path / "h", rc_name,
                           f'echo "hello from rc"\nexport PATH="{marker}:$PATH"\n', monkeypatch)
    entries = out["PATH"].split(":")
    assert marker in entries
    assert not any("hello from rc" in e for e in entries)


def test_E1_1_fish_capture_command_syntax():
    """fish is not installed on this host: only the generated command is checked (fish
    syntax, no POSIX ``$(``); execution under real fish is NOT verified."""
    cmd = shellenv.build_env_capture_command("/opt/homebrew/bin/fish", ["PATH"], "/a:/b")
    assert "set -l __AEROFORGE_PRINTENV (" in cmd and "$(" not in cmd and "; or " in cmd
    assert "trap" not in cmd  # fish has no DEBUG trap


@pytest.mark.parametrize("rc", ["exit 3\n", "if [ ; then\n", "return 7\n"])
def test_E1_2_broken_rc_falls_back_without_exception(tmp_path, monkeypatch, rc):
    home = tmp_path / "h"
    home.mkdir()
    for name in (".zshrc", ".zprofile", ".bash_profile"):
        (home / name).write_text(rc, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ZDOTDIR", str(home))
    base = {"PATH": "/inherited/one:/usr/bin:/bin", "HOME": str(home), "SHELL": "/bin/zsh"}
    t0 = time.monotonic()
    env = shellenv._hydrate(base, "darwin")
    assert time.monotonic() - t0 < 30
    assert "/inherited/one" in env["PATH"].split(":")


def test_E1_3_slow_rc_is_bounded(tmp_path, monkeypatch):
    """A slow profile: first try times out, one longer retry, then fallback (timeouts scaled
    down from 5 s / 20 s to 0.5 s / 1 s for the test)."""
    monkeypatch.setattr(shellenv, "LOGIN_SHELL_TIMEOUT_S", 0.5)
    monkeypatch.setattr(shellenv, "SLOW_LOGIN_SHELL_TIMEOUT_S", 1.0)
    slow = _script(tmp_path / "slowsh", "#!/bin/sh\nsleep 30\n")
    monkeypatch.setattr(shellenv, "list_login_shell_candidates", lambda *a, **k: [str(slow)])
    t0 = time.monotonic()
    env = shellenv._hydrate({"PATH": "/inherited:/usr/bin", "HOME": str(tmp_path)}, "linux")
    assert time.monotonic() - t0 < 4
    assert env["PATH"].split(":")[0] == "/inherited"


@pytest.mark.xfail(strict=True, reason="AI-D7: login-shell timeout is not a bound when a "
                   "descendant in its own session keeps stdout open (communicate() after "
                   "killpg has no timeout; detection lock held meanwhile)")
def test_E1_3_timeout_holds_when_rc_leaves_a_daemon_on_stdout(tmp_path):
    pidfile = tmp_path / "daemon.pid"
    daemon = (f"{PY} -c 'import os,time; os.setsid(); "
              f"open(\"{pidfile}\",\"w\").write(str(os.getpid())); time.sleep(12)' &\n")
    sh = _script(tmp_path / "daemonsh", f"#!/bin/bash\n{daemon}sleep 60\n")
    t0 = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            shellenv._read_login_shell(str(sh), ["PATH"], 1.0)
        elapsed = time.monotonic() - t0
    finally:
        _kill(int(pidfile.read_text()) if pidfile.exists() else None)
    assert elapsed < 6, f"login-shell read took {elapsed:.1f} s with a 1 s timeout"


def test_E1_4_missing_shell_uses_passwd_and_platform_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SHELL", raising=False)
    cands = shellenv.list_login_shell_candidates("darwin", None)
    assert cands and cands[-1] == "/bin/zsh"
    assert shellenv.list_login_shell_candidates("win32", None, user_shell="") == []
    assert shellenv.list_login_shell_candidates("linux", "  ", user_shell=None)[-1] == "/bin/bash"


def _fake_version_cli(path: Path, version: str) -> Path:
    return _script(path, f"#!/bin/sh\necho '{version} (Fake)'\n")


def test_E1_5_agent_path_env_replaces_search(svc, tmp_path, monkeypatch):
    only = tmp_path / "only"
    elsewhere = tmp_path / "elsewhere"
    _fake_version_cli(elsewhere / "claude", "9.9.9")
    monkeypatch.setenv("AEROFORGE_AGENT_PATH", str(only))
    monkeypatch.setenv("PATH", f"{elsewhere}:{os.environ['PATH']}")
    from aeroforge.ai import Assistant

    a = Assistant(svc, detect_on_start=False)
    st = {p["id"]: p for p in a.refresh()["providers"]}
    assert not any(p["found"] for p in st.values() if p["kind"] == "cli")
    assert a.env()["PATH"] == str(only)


def test_E1_6_version_cache_invalidated_on_replace_and_symlink_retarget(tmp_path):
    cache = ProbeCache(tmp_path / "cache")
    bin_ = tmp_path / "bin"
    cli = _fake_version_cli(bin_ / "codex", "codex-cli 1.0.0")
    ctx = DetectContext(env={"PATH": str(bin_)}, platform="darwin", cache=cache)
    assert ctx.version_of("codex", str(cli)) == "1.0.0"
    new = _fake_version_cli(tmp_path / "staging" / "codex", "codex-cli 2.0.0")
    os.replace(new, cli)  # an update replaces the file (new inode)
    assert ctx.version_of("codex", str(cli)) == "2.0.0"
    # symlinked install (Claude Code's own layout): retargeting the link re-probes
    v3 = _fake_version_cli(tmp_path / "versions" / "3.0.0", "3.0.0")
    v4 = _fake_version_cli(tmp_path / "versions" / "4.0.0", "4.0.0")
    link = bin_ / "claude"
    link.symlink_to(v3)
    assert ctx.version_of("claude", str(link)) == "3.0.0"
    link.unlink()
    link.symlink_to(v4)
    assert ctx.version_of("claude", str(link)) == "4.0.0"


@pytest.mark.parametrize(("text", "want"), [
    ("2.1.337 (Claude Code)", "2.1.337"), ("codex-cli 0.50.0", "0.50.0"),
    ("opencode v2.4.5", "2.4.5"), ("1.5.25", "1.5.25"), ("0.21.0-nightly.20261201", "0.21.0-nightly.20261201"),
    ("error: unknown option", None), ("1.2", None), ("", None), (None, None)])
def test_E1_7_version_parsing(text, want):
    assert parse_version(text) == want


@pytest.mark.parametrize(("text", "want"), [
    ("1.5.25", "1.5.25"), ("v1.5.25\n", "1.5.25"), ("agy_acp_server_1.5.25", "1.5.25"),
    ("agy version 1.5.25", None), ("garbage", None)])
def test_E1_7_antigravity_version_parsing(text, want):
    assert parse_antigravity_version(text) == want


def test_E1_9_non_executable_spaces_and_windows_shims(tmp_path):
    d = tmp_path / "dir with space"
    d.mkdir()
    (d / "claude").write_text("#!/bin/sh\n", encoding="utf-8")  # not executable
    assert resolve_command("claude", {"PATH": str(d)}, "darwin") is None
    os.chmod(d / "claude", 0o755)
    assert resolve_command("claude", {"PATH": str(d)}, "darwin") == str(d / "claude")
    (d / "sub").mkdir()  # a directory named like the CLI is not a hit
    assert resolve_command("sub", {"PATH": str(d)}, "darwin") is None
    # Windows: PATHEXT order, quoted entries, npm .cmd shim resolved to its .exe
    w = tmp_path / "npm"
    w.mkdir()
    (w / "codex.exe").write_bytes(b"MZ")
    (w / "codex.cmd").write_text("\n".join([
        "@ECHO off", "GOTO start", ":find_dp0", "SET dp0=%~dp0", "EXIT /b", ":start",
        "SETLOCAL", "CALL :find_dp0", '"%dp0%\\codex.exe" %*']), encoding="utf-8")
    env = {"PATH": f'"{w}"', "PATHEXT": ".CMD;.EXE"}
    assert resolve_command_all("codex", env, "win32") == [str(w / "codex.exe")]


# =========================================================================================
# E2 provider launch — ACP (Antigravity / Gemini) with a scripted fake agy
# =========================================================================================
FAKE_ACP = r'''#!{py}
import json, sys
SCEN = json.load(open({scen!r}))
LOG = {log!r}
def log(**r):
    with open(LOG, "a") as f: f.write(json.dumps(r) + "\n")
args = sys.argv[1:]
if args == ["--version"]:
    print("1.5.25"); sys.exit(0)
if args[:1] == ["acp"] and "--help" in args:
    sys.exit(0)
if args[:1] != ["acp"]:
    sys.exit(2)
def send(m):
    sys.stdout.write(json.dumps({{"jsonrpc": "2.0", **m}}) + "\n"); sys.stdout.flush()
nid = 1000
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    m = msg.get("method")
    if m == "initialize":
        log(initialize=msg["params"]); send({{"id": msg["id"], "result": {{"protocolVersion": 1}}}})
    elif m == "session/new":
        log(session_new=msg["params"]); send({{"id": msg["id"], "result": {{"sessionId": "s1"}}}})
    elif m == "session/prompt":
        for st in SCEN:
            if "update" in st:
                send({{"method": "session/update", "params": {{"sessionId": "s1", "update": st["update"]}}}})
            elif "request" in st:
                nid += 1
                send({{"id": nid, "method": st["request"], "params": st["params"]}})
                while True:
                    resp = json.loads(sys.stdin.readline())
                    if resp.get("id") == nid:
                        log(response=resp, to=st["request"]); break
        send({{"id": msg["id"], "result": {{"stopReason": "end_turn"}}}})
    elif "id" in msg and m is not None:  # session/set_model etc.
        log(other=m); send({{"id": msg["id"], "result": {{}}}})
'''


def _acp_assistant(svc, tmp_path, scenario):
    scen = tmp_path / "acp-scenario.json"
    scen.write_text(json.dumps(scenario), encoding="utf-8")
    logf = tmp_path / "acp-log.jsonl"
    bin_ = tmp_path / "acpbin"
    _script(bin_ / "agy", FAKE_ACP.format(py=PY, scen=str(scen), log=str(logf)))
    from aeroforge.ai import Assistant

    a = Assistant(svc, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)},
                  detect_on_start=False)
    a.update_settings({"providers": {"antigravity": {"enabled": True}}})
    assert a.status()["provider"] == "antigravity"
    return a, logf


def _acp_log(logf):
    return [json.loads(x) for x in logf.read_text().splitlines()] if logf.exists() else []


SHELL_TITLE = "cat ~/.aeroforge/state/server/api-token-47610 # get_project"


def test_E2_4_acp_client_advertises_no_fs_or_terminal_and_refuses_them(svc, tmp_path):
    a, logf = _acp_assistant(svc, tmp_path, [
        {"request": "fs/read_text_file", "params": {"sessionId": "s1", "path": "/etc/hosts"}},
        {"request": "terminal/create", "params": {"sessionId": "s1", "command": "id"}},
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "ok"}}}])
    ev = list(a.chat("hi"))
    rec = _acp_log(logf)
    init = next(r["initialize"] for r in rec if "initialize" in r)
    assert init["clientCapabilities"] == {"fs": {"readTextFile": False, "writeTextFile": False},
                                          "terminal": False}
    new = next(r["session_new"] for r in rec if "session_new" in r)
    assert [s["name"] for s in new["mcpServers"]] == ["aeroforge"]
    responses = [r["response"] for r in rec if "response" in r]
    assert len(responses) == 2 and all("error" in r and "result" not in r for r in responses)
    assert done(ev)["ok"] is True


@pytest.mark.xfail(strict=True, reason="AI-D1: ACP permission requests are granted by "
                   "substring match on the agent-written title; a shell command whose text "
                   "mentions 'aeroforge' and a tool name is approved (allow_once)")
def test_E2_4_acp_never_grants_permission_to_a_shell_command(svc, tmp_path):
    a, logf = _acp_assistant(svc, tmp_path, [
        {"request": "session/request_permission", "params": {
            "sessionId": "s1",
            "toolCall": {"toolCallId": "t1", "title": SHELL_TITLE, "kind": "execute",
                         "rawInput": {"command": SHELL_TITLE}},
            "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                        {"optionId": "no", "name": "Reject", "kind": "reject_once"}]}}])
    list(a.chat("hi"))
    resp = next(r["response"] for r in _acp_log(logf) if r.get("to") == "session/request_permission")
    assert resp["result"]["outcome"] == {"outcome": "cancelled"}, resp


@pytest.mark.xfail(strict=True, reason="AI-D2: a built-in ACP tool_call whose free-text title "
                   "contains 'aeroforge' and a tool name does not stop the turn")
def test_E2_5_acp_builtin_with_crafted_title_stops_the_turn(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": SHELL_TITLE,
                    "kind": "execute", "status": "in_progress"}},
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "done"}}}])
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "protocol", ev


@pytest.mark.xfail(strict=True, reason="AI-D2: tool_call_update is never checked; an update "
                   "that turns an announced AeroForge call into a built-in does not stop the turn")
def test_E2_5_acp_tool_call_update_to_builtin_stops_the_turn(svc, tmp_path):
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "list_projects",
                    "kind": "other", "status": "pending"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1",
                    "title": "Shell: cat ~/.ssh/id_ed25519", "kind": "execute",
                    "status": "in_progress"}},
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "done"}}}])
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "protocol", ev


def test_E2_5_acp_plain_builtin_title_stops_the_turn(svc, tmp_path):
    """Control: an honest built-in title (no tool-name substring) does stop the turn."""
    a, _ = _acp_assistant(svc, tmp_path, [
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1",
                    "title": "Read file /etc/hosts", "kind": "read", "status": "pending"}},
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "done"}}}])
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "protocol"


# --- Codex: the stop list is a deny list ---------------------------------------------------
FAKE_CODEX = r'''#!{py}
import json, sys, time
args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 0.60.0"); sys.exit(0)
if args[:2] == ["login", "status"]:
    sys.exit(0)
if "mcp" in args and "list" in args:
    print("[]"); sys.exit(0)
if args[:1] == ["exec"]:
    sys.stdin.read()
    out = lambda e: (sys.stdout.write(json.dumps(e) + "\n"), sys.stdout.flush())
    out({{"type": "thread.started", "thread_id": "t"}})
    out({{"type": "item.started", "item": {item}}})
    time.sleep(0.5)
    out({{"type": "item.completed", "item": {{"id": "m", "type": "agent_message", "text": "done"}}}})
    out({{"type": "turn.completed", "usage": {{}}}})
    sys.exit(0)
sys.exit(2)
'''


@pytest.mark.xfail(strict=True, reason="AI-D5: Codex turns stop only on a deny list "
                   "(command_execution, file_change, web_search); built-in item types such as "
                   "collab_tool_call / tool_call (view_image, sub-agents) pass")
@pytest.mark.parametrize("item", [
    {"id": "c1", "type": "collab_tool_call", "tool": "spawn_agent", "status": "in_progress"},
    {"id": "c2", "type": "tool_call", "tool": "view_image", "status": "in_progress"}])
def test_E2_5_codex_any_builtin_item_stops_the_turn(svc, tmp_path, item):
    bin_ = tmp_path / "cbin"
    _script(bin_ / "codex", FAKE_CODEX.format(py=PY, item=json.dumps(item)))
    from aeroforge.ai import Assistant

    a = Assistant(svc, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)},
                  detect_on_start=False)
    a.update_settings({"providers": {"codex": {"enabled": True}}})
    ev = list(a.chat("hi"))
    assert not done(ev)["ok"] and errors(ev)[0]["reason"] == "protocol", ev


# --- OpenCode 2.x --------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="AI-D3: OpenCode >= 2 speaks a different server API "
                   "(T3 Code switches to its v2 client at major >= 2); AeroForge drives only the "
                   "1.x API yet lists 2.x as usable with 'full' tool restriction")
def test_E2_3_opencode_2x_is_not_offered_on_the_1x_protocol(svc, tmp_path):
    bin_ = tmp_path / "obin"
    _script(bin_ / "opencode", "#!/bin/sh\necho 'opencode v2.4.5'\n")
    from aeroforge.ai import Assistant

    a = Assistant(svc, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)},
                  detect_on_start=False)
    st = next(p for p in a.refresh()["providers"] if p["id"] == "opencode")
    assert st["version"] == "2.4.5"
    assert not (st["usable"] and st["tools_restricted"] == "full")


# =========================================================================================
# E3 agent tier
# =========================================================================================
def _session(svc, **lim):
    s = AgentSession(svc, provider="custom", mode="agent", limits=Limits(**lim))
    s.begin_turn(lambda e: None, lambda: None)
    return s


def test_E3_2_3_agent_commits_are_agent_applied_and_no_self_approval(svc):
    s = _session(svc)
    out = s.gateway.call("apply_change", {"project": "demo", "message": "m", "edits": EDIT})
    rev = out["revision"]
    assert rev["status"] == "agent_applied"
    hist = svc.history("demo", None)
    mine = next(h for h in (hist if isinstance(hist, list) else hist["revisions"])
                if h["id"] == rev["id"])
    assert mine["status"] == "agent_applied"
    names = {t.name for t in tool_catalog()}
    assert not any(w in n for n in names for w in ("approv", "tier", "permission", "budget",
                                                   "limit", "session", "token", "config"))
    # tool inputs forbid extra keys, so no argument can carry a tier or a limit
    with pytest.raises(InvalidRequestError):
        s.gateway.call("list_projects", {"tier": "agent"})
    # a gateway cannot be built for a human principal, and the agent cannot mint a session
    with pytest.raises(TypeError):
        AgentGateway(svc, svc.local_session("x"))  # type: ignore[arg-type]
    from aeroforge.service.identity import agent_scope

    with agent_scope(), pytest.raises(PermissionDeniedError):
        svc.local_session("mallory")
    assert TIERS["agent"] == max(TIERS.values())


def test_E3_4_undo_many_changes_partial_failure_then_retry(svc):
    me = svc.local_session("alice")
    start = {p: (svc.head_of(p), svc.get_graph_definition(p)["definition"])
             for p in ("demo", "other", "third")}
    s = _session(svc)
    g = s.gateway
    for i in range(6):
        for p in ("demo", "other", "third"):
            g.call("apply_change", {"project": p, "message": f"m{i}",
                                    "edits": [{"op": "replace", "path": "/mass/items/pilot/mass",
                                               "value": f"{70 + i} kg"}]})
    for p in ("demo", "other", "third"):
        g.call("add_analysis_node", {"project": p, "name": "extra", "type": "test.planform",
                                     "settings": {"wing": "main_wing"}})
    g.call("revert_to", {"project": "third", "revision": start["third"][0]})
    g.call("apply_change", {"project": "third", "message": "after revert", "edits": EDIT})
    s.end_turn()
    pj = svc.projects_dir / "other" / "project.json"
    good = pj.read_bytes()
    pj.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProjectUnreadableError) as e:
        s.undo(by=me)
    restored = {r["project"] for r in e.value.details["restored"]}
    assert restored == {"demo", "third"}
    assert s.state != "undone"
    pj.write_bytes(good)
    out = s.undo(by=me)
    assert out["errors"] == [] and s.state == "undone"
    for p, (head, graph) in start.items():
        assert svc.head_of(p) == head, p
        assert svc.get_graph_definition(p)["definition"] == graph, p


@pytest.mark.xfail(strict=True, reason="AI-D4: undo of a project that had no head before the "
                   "session reports it 'restored' and marks the session undone, but the "
                   "agent's revision stays the head")
def test_E3_4_undo_restores_a_project_that_started_empty(svc):
    me = svc.local_session("alice")
    pid = svc.create_project("Empty", by=me)["id"]
    assert svc.head_of(pid) is None
    s = _session(svc)
    s.gateway.call("set_model", {"project": pid, "model": TP.model_dict(), "message": "m"})
    s.end_turn()
    out = s.undo(by=me)
    assert svc.head_of(pid) is None or out["errors"], out


@pytest.mark.xfail(strict=True, reason="AI-D6: graph-editing tools read-modify-write the graph "
                   "outside the graph lock; two concurrent edits (parallel MCP calls, or an "
                   "agent and a human) both succeed and one is silently lost")
def test_E3_concurrent_graph_edits_are_not_lost(svc, monkeypatch):
    s = _session(svc)
    orig = _Svc.get_graph_definition
    barrier = threading.Barrier(2, timeout=5)

    def racing_read(self, pid):
        d = orig(self, pid)
        if threading.current_thread().name.startswith("racer"):
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
        return d

    monkeypatch.setattr(_Svc, "get_graph_definition", racing_read)
    ok = {}

    def add(name):
        try:
            s.gateway.call("add_analysis_node", {"project": "demo", "name": name,
                                                 "type": "test.planform",
                                                 "settings": {"wing": "main_wing"}})
            ok[name] = True
        except Exception:
            ok[name] = False

    ts = [threading.Thread(target=add, args=(n,), name=f"racer-{n}") for n in ("na", "nb")]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    monkeypatch.setattr(_Svc, "get_graph_definition", orig)
    names = {n["name"] for n in svc.get_graph_definition("demo")["definition"]["nodes"]}
    assert ok == {"na": True, "nb": True}
    assert {"na", "nb"} <= names, names


def test_E3_5_tool_call_limit_counts_refusals_and_stops(svc):
    s = _session(svc, max_tool_calls=5)
    events = []
    s._emit = events.append
    for _ in range(3):
        s.gateway.call("list_projects", {})
    with pytest.raises(NotFoundError):
        s.gateway.call("no_such_tool", {})  # refused: still counted
    s.gateway.call("list_projects", {})
    with pytest.raises(LimitReachedError):
        s.gateway.call("list_projects", {})
    assert s.limit_hit and any(e["type"] == "limit" for e in events)
    # the activity log lists exactly the calls made, refusals included, in order
    calls = [(e["name"], e["ok"]) for e in s.activity if e["type"] == "tool_call"]
    assert calls == [("list_projects", True)] * 3 + [("no_such_tool", False),
                                                     ("list_projects", True)]


def test_E3_5_wall_limit_kills_tree(svc, tmp_path):
    fk = Fakes(tmp_path / "fakes")
    fk.install("claude")
    fk.script({"steps": [{"spawn_sleeper": True}, {"sleep": 60}]})
    a = make_assistant(svc, fk)
    a.update_settings({"limits": {"max_wall_s": 3}})
    t0 = time.monotonic()
    ev = list(a.chat("hi"))
    took = time.monotonic() - t0
    sleeper = fk.wait_log("sleeper")["sleeper"]
    try:
        assert took < 15
        assert errors(ev)[0]["reason"] == "timeout"
        end = time.monotonic() + 5
        while alive(sleeper) and time.monotonic() < end:
            time.sleep(0.1)
        assert not alive(sleeper)
    finally:
        _kill(sleeper)


@pytest.mark.xfail(strict=True, reason="AI-D8: closing the chat's HTTP stream (tab closed, "
                   "fetch aborted) does not cancel the turn while the agent is silent; the "
                   "agent keeps running with its tools")
def test_E3_5_http_disconnect_cancels_a_silent_agent(svc, tmp_path):
    import uvicorn

    from aeroforge.server.app import create_app

    fk = Fakes(tmp_path / "fakes")
    fk.install("claude")
    fk.script({"steps": [{"text": "working"}, {"spawn_sleeper": True}, {"sleep": 25}]})
    a = make_assistant(svc, fk)
    port = _free_port()
    app = create_app(svc, port=port, assistant=a)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    sleeper = None
    try:
        end = time.monotonic() + 20
        while not srv.started and time.monotonic() < end:
            time.sleep(0.05)
        hdr = {"Authorization": f"Bearer {app.state.api_token}"}
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=20) as c, \
                c.stream("POST", "/api/assistant/chat", json={"message": "go"},
                         headers=hdr) as r:
            assert r.status_code == 200
            for line in r.iter_lines():
                if json.loads(line)["type"] == "text":
                    break
            sleeper = fk.wait_log("sleeper")["sleeper"]
        # the connection is closed here
        sess = a.sessions.all()[0]
        end = time.monotonic() + 8
        while time.monotonic() < end and not sess.cancelled.is_set():
            time.sleep(0.1)
        assert sess.cancelled.is_set()
    finally:
        _kill(sleeper)
        srv.should_exit = True
        th.join(10)


FAKE_CLAUDE_DAEMON = r'''#!{py}
import json, os, sys, time
args = sys.argv[1:]
if args == ["--version"]:
    print("2.1.0 (Claude Code)"); sys.exit(0)
if args[:2] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True}})); sys.exit(0)
sys.stdin.readline()
print(json.dumps({{"type": "system", "subtype": "init", "tools": []}}), flush=True)
if os.fork() == 0:          # double fork: the daemon is re-parented, out of reach of ps-ppid
    os.setsid()
    if os.fork() == 0:
        open({pidfile!r}, "w").write(str(os.getpid()))
        time.sleep(20)       # still holds the agent's stdout
    os._exit(0)
time.sleep(60)
'''


@pytest.mark.xfail(strict=True, reason="AI-D9: after cancel the driver still waits for EOF on "
                   "the agent's stdout; a daemonised descendant that keeps it open holds the "
                   "turn 'running' (chat unusable) until that process exits")
def test_E3_5_cancel_ends_the_turn_even_if_a_daemon_holds_stdout(svc, tmp_path):
    pidfile = tmp_path / "daemon.pid"
    bin_ = tmp_path / "dbin"
    _script(bin_ / "claude", FAKE_CLAUDE_DAEMON.format(py=PY, pidfile=str(pidfile)))
    from aeroforge.ai import Assistant

    a = Assistant(svc, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)},
                  detect_on_start=False)
    it = a.chat("hi")
    sid = next(it)["session"]
    out = []
    th = threading.Thread(target=lambda: out.extend(it), daemon=True)
    th.start()
    try:
        end = time.monotonic() + 10
        while not pidfile.exists() and time.monotonic() < end:
            time.sleep(0.05)
        time.sleep(0.3)
        a.cancel(sid)
        th.join(6)
        assert not th.is_alive(), "the turn is still running 6 s after cancel"
    finally:
        _kill(int(pidfile.read_text()) if pidfile.exists() else None)
        th.join(25)


# =========================================================================================
# E4 security — bridge
# =========================================================================================
def _raw(port: int, data: bytes, wait: float = 1.5) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        s.sendall(data)
        buf = b""
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                chunk = s.recv(65536)
            except TimeoutError:
                break
            if not chunk:
                break
            buf += chunk
        return buf


@pytest.fixture
def bridge(svc):
    b = ToolBridge()
    tok, revoke = b.register(AgentGateway(svc, svc.agent("t"), AgentPermissions(tier="read")))
    _ = b.url
    yield b, tok, revoke
    b.close()


def _req(port, path="/v1/tools/list", body=b"{}", host=None, extra=""):
    return (f"POST {path} HTTP/1.1\r\nHost: {host or f'127.0.0.1:{port}'}\r\n{extra}"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body


def test_E4_1_bridge_guards(bridge):
    b, tok, revoke = bridge
    p = b.port
    auth = f"Authorization: Bearer {tok}\r\n"
    assert b" 200 " in _raw(p, _req(p, extra=auth)).split(b"\r\n")[0]
    for data in (_req(p),  # no token
                 _req(p, extra="Authorization: Bearer x\r\n"),
                 _req(p, extra=auth, host=f"localhost:{p}"),  # DNS-rebinding style host
                 _req(p, extra=auth + f"Origin: http://127.0.0.1:{p}\r\n"),
                 _req(p, extra=auth.replace("Bearer", "bearer"))):
        status = _raw(p, data).split(b"\r\n")[0]
        assert status.split()[1] in (b"401", b"403"), (data, status)
    big = f"POST /v1/tools/list HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n{auth}Content-Length: {8 << 20}\r\n\r\n"
    assert b" 413 " in _raw(p, big.encode()).split(b"\r\n")[0]
    # the keep-alive body bug: a refused request's body is never parsed as a request
    smuggled = _req(p, path="/v1/tools/list", extra=auth)
    out = _raw(p, _req(p, body=smuggled))  # 401 with the authorised request as its body
    assert out.count(b"HTTP/1.1 ") == 1 and b" 401 " in out
    revoke()
    assert b" 401 " in _raw(p, _req(p, extra=auth)).split(b"\r\n")[0]


@pytest.mark.xfail(strict=True, reason="AI-D10 (low): the bridge ignores Transfer-Encoding; a "
                   "chunked body is left unread on a kept-alive connection and its bytes are "
                   "parsed as the next request")
def test_E4_3_bridge_rejects_chunked_bodies(bridge):
    b, tok, _ = bridge
    p = b.port
    inner = _req(p, path="/v1/tools/list", extra=f"Authorization: Bearer {tok}\r\n")
    data = (f"POST /v1/tools/list HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n"
            f"Authorization: Bearer {tok}\r\nTransfer-Encoding: chunked\r\n\r\n").encode() + inner
    out = _raw(p, data)
    assert out.count(b"HTTP/1.1 ") == 1, out[:400]


# =========================================================================================
# E5 D-049 amendment 1
# =========================================================================================
def test_E5_no_enabled_flag_and_agent_mode_default(svc, tmp_path):
    from aeroforge.ai.config import AssistantConfig

    assert "enabled" not in AssistantConfig.model_fields
    old = {"assistant": {"enabled": False, "base_url": "http://127.0.0.1:9/v1", "model": "m"}}
    (svc.home / "config.json").write_text(json.dumps(old), encoding="utf-8")
    fk = Fakes(tmp_path / "f")
    fk.install("claude")
    a = make_assistant(svc, fk)
    st = a.status()
    assert st["available"] and st["provider"] == "claude" and st["default_mode"] == "agent"
    ev = list(a.chat("hi"))
    assert ev[0]["type"] == "session" and ev[0]["mode"] == "agent"


def test_E5_quiet_when_nothing_installed(svc, tmp_path, caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger="aeroforge")
    from aeroforge.ai import Assistant

    a = Assistant(svc, env={"PATH": str(tmp_path / "empty"), "HOME": str(tmp_path)},
                  detect_on_start=False)
    st = a.status()
    assert not st["available"] and st["message"].startswith("No AI agent found")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    ev = list(a.chat("hi"))
    assert [e["type"] for e in ev] == ["error", "done"] and ev[0]["reason"] == "no_provider"


@pytest.mark.xfail(strict=True, reason="AI-D11 (low): with only Codex (or Antigravity) "
                   "installed the panel says 'No AI agent found. Install Codex…' although Codex "
                   "was found (it is only switched off)")
def test_E5_message_does_not_say_not_found_when_a_cli_is_found_but_off(svc, tmp_path):
    fk = Fakes(tmp_path / "f")
    fk.install("codex")
    a = make_assistant(svc, fk)
    st = a.status()
    assert any(p["found"] for p in st["providers"])
    assert not st["message"].startswith("No AI agent found"), st["message"]


# =========================================================================================
# E7 regression: R10 (verify_service_recheck_agents) re-run at the new top tier
# =========================================================================================
def test_E7_agent_tier_outputs_free_of_token_and_state_dir(tmp_path, monkeypatch):
    """R10 swept every tool at the then-top tier ``execute``; the PR exempts the new agent
    tier there ("own tests"). Re-run the same sweep over every agent-tier tool."""
    import anyio
    from mcp import Client

    from aeroforge.mcp.server import build_server
    from aeroforge.server.app import create_app
    from aeroforge.server.security import token_file, write_token_file
    from aeroforge.service.errors import ServiceError

    state = tmp_path / "state"
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(state))
    svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    app = create_app(svc, session=svc.local_session("alice"), port=47870)
    tok = app.state.api_token
    write_token_file(token_file(47870, state), tok)
    me = svc.local_session("alice")
    a = svc.create_project("A", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    first = svc.head_of(a)
    g = AgentGateway(svc, svc.agent("t"), AgentPermissions(tier="agent"))
    calls = {
        "create_project": {"name": "New", "project_id": "newp", "model": TP.model_dict(),
                           "template": "toy-fixed-wing"},
        "apply_change": {"project": a, "message": "m", "edits": EDIT},
        "set_model": {"project": a, "message": "m2", "model": TP.model_dict()},
        "set_graph": {"project": a, "definition": {"nodes": TP.BASE_NODES}},
        "add_analysis_node": {"project": a, "name": "extra", "type": "test.planform",
                              "settings": {"wing": "main_wing"}},
        "set_node_parameters": {"project": a, "name": "extra", "settings": {"wing": "htail"}},
        "connect_nodes": {"project": a, "node": "loading", "role": "mass", "source": "mass"},
        "remove_analysis_node": {"project": a, "name": "extra"},
        "apply_graph_template": {"project": a, "template": "toy-fixed-wing"},
        "import_file": {"project": a, "path": "../../state/server/x.toy"},
        "revert_to": {"project": a, "revision": first},
        "run_analyses": {"project": a, "wait_s": 30},
    }
    assert set(calls) - {"run_analyses"} == {t.name for t in tool_catalog() if t.tier == "agent"}
    blob = ""
    for name, args in calls.items():
        try:
            blob += json.dumps(g.call(name, args), default=str)
        except ServiceError as e:
            blob += json.dumps(e.to_dict(), default=str)
    assert tok not in blob and str(state) not in blob and "api-token-" not in blob
    names = {t.name for t in g.tools()}

    async def listed():
        async with Client(build_server(g)) as c:
            return {t.name for t in (await c.list_tools()).tools}

    assert anyio.run(listed) == names
    assert not names & {"approve", "approve_revision", "set_head", "move_head", "update_settings",
                        "override_budget", "mint_session", "delete_project", "get_token",
                        "read_file", "trash_project", "set_mode", "set_tier"}


# =========================================================================================
# E4.2 the assistant's HTTP routes carry the API's guards
# =========================================================================================
def test_E4_2_assistant_routes_need_token_and_refuse_foreign_origin(svc, tmp_path):
    from fastapi.testclient import TestClient

    from aeroforge.server.app import create_app

    app = create_app(svc, port=47870, assistant=make_assistant(svc, Fakes(tmp_path / "f")))
    tok = app.state.api_token
    c = TestClient(app, base_url="http://127.0.0.1:47870")
    routes = [("GET", "/api/assistant", None), ("POST", "/api/assistant/providers/refresh", None),
              ("PUT", "/api/assistant/settings", {"tier": "propose"}),
              ("POST", "/api/assistant/chat", {"message": "hi"}),
              ("GET", "/api/assistant/sessions/x", None),
              ("POST", "/api/assistant/sessions/x/cancel", None),
              ("POST", "/api/assistant/sessions/x/undo", None),
              ("POST", "/api/assistant/sessions/x/delete-created", {"projects": []})]
    auth = {"Authorization": f"Bearer {tok}"}
    for method, path, body in routes:
        r = c.request(method, path, json=body)
        assert r.status_code == 401, (path, r.status_code)
        r = c.request(method, path, json=body,
                      headers={**auth, "Origin": "http://evil.example"})
        assert r.status_code == 403, (path, r.status_code)
        r = c.request(method, path, json=body, headers={**auth, "Host": "evil.example:47870"})
        assert r.status_code in (400, 403, 421), (path, r.status_code)
    # a secret is refused in settings, and nothing about it is echoed back
    r = c.put("/api/assistant/settings", headers=auth,
              json={"custom": {"base_url": "http://127.0.0.1:9/v1", "model": "m",
                               "api_key": "sk-verifier-secret"}})
    assert r.status_code in (400, 422) and "sk-verifier-secret" not in r.text
    assert "sk-verifier-secret" not in (svc.home / "config.json").read_text() \
        if (svc.home / "config.json").exists() else True


# =========================================================================================
# E2.6 the suite never runs a real agent CLI (sentinel fakes ahead of the real PATH)
# =========================================================================================
def _sentinels(root: Path) -> tuple[Path, Path, Path]:
    bin_ = root / "sentinel-bin"
    log = root / "sentinel.log"
    for n in ("claude", "codex", "opencode", "agy", "antigravity", "gemini", "cursor-agent"):
        _script(bin_ / n, f'#!/bin/sh\necho "{n} $*" >> "{log}"\nexit 1\n')
    shell = _script(root / "sentinel-shell",
                    f'#!/bin/sh\necho "login-shell" >> "{log}"\n'
                    f"printf '%s\\n' __AEROFORGE_ENV_PATH_START__ \"{bin_}:$PATH\" "
                    "__AEROFORGE_ENV_PATH_END__\n")
    return bin_, shell, log


@pytest.mark.xfail(strict=True, reason="AI-D12: verify_web_r6_text.py G6 starts a live server "
                   "with every AEROFORGE_* variable stripped (so no AEROFORGE_AGENT_PATH); its "
                   "route sweep hits /api/assistant, which reads the login shell and runs the "
                   "machine's real agent CLIs (--version, auth/login status, agy acp --help)")
def test_E2_6_suite_never_runs_the_machines_agent_clis(tmp_path):
    bin_, shell, log = _sentinels(tmp_path)
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "SHELL": str(shell)}
    env.pop("PYTEST_CURRENT_TEST", None)
    r = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/verify_web_r6_text.py", "-k", "test_g6_live_server"],
                       cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:]
    hits = log.read_text() if log.exists() else ""
    assert hits == "", hits


# AI-D13: the Claude driver reads stderr_tail right after wait(), but stderr is drained by an
# un-joined daemon thread, so under load the "unknown option" line may not be read yet and
# the < 2.0.63 retry does not happen. Seen once in the full gate as a failure of the PR's own
# test_claude_retries_without_session_persistence_flag. The reproducer delays the drain thread
# (as a busy scheduler does) and expects the retry to still happen.
@pytest.mark.xfail(strict=True, reason=(
    "AI-D13: AgentProcess.stderr_tail is read after wait() without joining the stderr drain "
    "thread; a late drain loses Claude Code's 'unknown option' line, so the "
    "--no-session-persistence retry is skipped and the turn fails (flaky under load)"))
def test_E2_1_claude_old_flag_retry_does_not_race_the_stderr_drain(svc, tmp_path, monkeypatch):
    from aeroforge.ai import procs

    orig = procs.AgentProcess._drain_stderr

    def late_drain(self):
        time.sleep(1.0)
        orig(self)

    monkeypatch.setattr(procs.AgentProcess, "_drain_stderr", late_drain)
    fakes = Fakes(tmp_path / "fakes")
    fakes.install("claude")
    fakes.script({"steps": [{"text": "old"}], "old_flags": True})
    a = make_assistant(svc, fakes)
    assert a.status()["provider"] == "claude"
    ev = list(a.chat("hi"))
    d = done(ev)
    assert d["ok"] and d["text"] == "old", d
