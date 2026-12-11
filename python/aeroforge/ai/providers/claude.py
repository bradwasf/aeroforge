"""Claude Code (``claude``) — headless ``claude -p`` with stream-json and AeroForge's MCP only.

Invocation (one process per turn, cwd = an empty temporary folder)::

    claude -p --input-format stream-json --output-format stream-json --verbose
           --model <model> [--effort <effort>]
           --settings '{"disableAllHooks": true}'
           --tools ""                              # every built-in tool off
           --mcp-config <private>/mcp.json --strict-mcp-config   # only AeroForge's server
           --allowedTools mcp__aeroforge           # allow its tools in dontAsk mode
           --permission-mode dontAsk               # anything else is refused, never asked
           --disable-slash-commands --no-session-persistence
           --append-system-prompt <AeroForge instructions>

The user message goes to stdin as one stream-json line. As a second guard, the ``init`` event
lists the tools Claude actually loaded; if any is not ``mcp__aeroforge__*`` the turn is
killed. Sign-in status comes from ``claude auth status --json`` (only ``loggedIn`` is read;
the rest of its output is discarded unseen).

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/textGeneration/ClaudeTextGeneration.ts``
(flags, ``--no-session-persistence`` retry for Claude Code < 2.0.63, error extraction),
``apps/server/src/provider/Drivers/ClaudeHome.ts`` (managed-mcp.json check, host-session
variables removed from the child environment) and ``apps/server/src/provider/ClaudeAuth.ts``
(``auth status --json``).
"""

from __future__ import annotations

import json
import os
from typing import Any

from aeroforge.ai.probe import resolve_command, run_capture
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
)
from aeroforge.ai.providers.catalog import catalog_models

__all__ = ["ClaudeDriver"]

NO_SESSION_PERSISTENCE = "--no-session-persistence"
NO_SESSION_PERSISTENCE_REJECTED = f"error: unknown option '{NO_SESSION_PERSISTENCE}'"
#: A Claude Code session that launched AeroForge exports these; a child claude spawned with
#: them would act as part of that session.
HOST_SESSION_VARIABLES = (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_HOST_SESSION_ID",
    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_DESKTOP_APP_VERSION",
    "CLAUDE_EFFORT", "CLAUDE_PID", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_ENTRYPOINT",
)


def managed_mcp_config_path(platform: str) -> str:
    if platform == "darwin":
        return "/Library/Application Support/ClaudeCode/managed-mcp.json"
    if platform == "win32":
        return "C:\\Program Files\\ClaudeCode\\managed-mcp.json"
    return "/etc/claude-code/managed-mcp.json"


def claude_env(env: dict[str, str]) -> dict[str, str]:
    out = {k: v for k, v in env.items() if k not in HOST_SESSION_VARIABLES}
    out.pop("ELECTRON_RUN_AS_NODE", None)
    return out


def _error_result(stdout_line: str) -> str | None:
    try:
        doc = json.loads(stdout_line)
    except ValueError:
        return None
    msgs = doc if isinstance(doc, list) else [doc]
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("is_error") is True:
            text = m.get("result") or "\n".join(
                e for e in m.get("errors") or [] if not str(e).startswith("[ede_diagnostic]"))
            if str(text).strip():
                return str(text).strip()
    return None


class ClaudeDriver(Driver):
    id = "claude"
    name = "Claude Code"
    login_command = "claude auth login"
    tools_restricted = "full"
    restriction_note = ("Built-in tools off (--tools \"\"), only AeroForge's MCP server "
                        "(--strict-mcp-config), other calls refused (--permission-mode "
                        "dontAsk), hooks off; the loaded tool list is checked at start.")

    def models(self) -> list[ModelInfo]:
        return catalog_models("claude")

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        path = ctx.binary_path or resolve_command("claude", ctx.env, ctx.platform)
        if not path:
            st.message = "Claude Code (`claude`) was not found."
            return st
        st.found, st.path = True, path
        env = claude_env(dict(ctx.env))
        st.version = ctx.version_of("claude", path)
        if st.version is None:
            st.message = "Claude Code is installed but did not report a version."

        def auth() -> str:
            code, out = run_capture([path, "auth", "status", "--json"], env=env, timeout=30)
            if code is None:
                return "unknown"
            try:
                logged = bool(json.loads(out).get("loggedIn"))
            except (ValueError, AttributeError):
                return "unknown"
            return "signed_in" if code == 0 and logged else "signed_out"

        st.auth = ctx.cached("claude-auth", path, 60.0, auth)  # type: ignore[assignment]
        if st.auth == "signed_out":
            st.message = "Claude Code is not signed in. Run `claude auth login` in a terminal."
        return st

    def argv(self, path: str, turn: TurnContext, mcp_config: str, platform: str,
             no_session_persistence: bool = True) -> list[str]:
        strict = not os.path.exists(managed_mcp_config_path(platform))
        return [
            path, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose",
            *(["--model", turn.model] if turn.model else []),
            *(["--effort", turn.effort] if turn.effort else []),
            "--settings", json.dumps({"disableAllHooks": True}),
            "--tools", "",
            "--mcp-config", mcp_config,
            # managed-mcp.json already isolates servers and makes Claude reject this flag
            *(["--strict-mcp-config"] if strict else []),
            "--allowedTools", "mcp__aeroforge",
            "--permission-mode", "dontAsk",
            "--disable-slash-commands",
            *([NO_SESSION_PERSISTENCE] if no_session_persistence else []),
            "--append-system-prompt", turn.system,
        ]

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        import sys

        assert status.path
        mcp = turn.write_private("claude-mcp.json", json.dumps({"mcpServers": {"aeroforge": {
            "type": "stdio", "command": turn.mcp_command, "args": turn.mcp_args, "env": {}}}}))
        env = claude_env(turn.env)
        result = self._attempt(turn, status, str(mcp), env, sys.platform, True)
        if result is None:  # Claude Code < 2.0.63 rejects --no-session-persistence
            result = self._attempt(turn, status, str(mcp), env, sys.platform, False)
            if result is None:
                raise TurnAborted("error", "Claude Code rejected its command line.")
        return result

    def _attempt(self, turn: TurnContext, status: ProviderStatus, mcp: str,
                 env: dict[str, str], platform: str, nsp: bool) -> TurnResult | None:
        assert status.path
        proc = turn.spawn(self.argv(status.path, turn, mcp, platform, nsp), env=env)
        msg = {"type": "user", "message": {"role": "user", "content": [
            {"type": "text", "text": turn.prompt}]}}
        proc.write_stdin((json.dumps(msg) + "\n").encode(), close=True)
        final: str | None = None
        texts: list[str] = []
        last_line = ""
        error: str | None = None
        for raw in proc.lines():
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            last_line = line
            try:
                ev: dict[str, Any] = json.loads(line)
            except ValueError:
                continue
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                tools = [str(x) for x in ev.get("tools") or []]
                foreign = [x for x in tools if not x.startswith("mcp__aeroforge__")]
                if foreign:
                    proc.kill_tree()
                    raise TurnAborted(
                        "protocol", "Claude Code loaded tools other than AeroForge's "
                        f"({', '.join(foreign[:8])}); the turn was stopped.")
            elif t == "assistant":
                for block in (ev.get("message") or {}).get("content") or []:
                    if block.get("type") == "text":
                        texts.append(block.get("text") or "")
                        turn.text(block.get("text") or "")
                    elif block.get("type") == "tool_use":
                        turn.agent_tool_event(str(block.get("name")), phase="requested",
                                              detail=block.get("input"))
            elif t == "result":
                if ev.get("is_error"):
                    error = _error_result(line) or f"Claude Code reported {ev.get('subtype')}"
                else:
                    final = ev.get("result") if isinstance(ev.get("result"), str) else None
        code = proc.wait(5)
        if proc.killed:
            raise TurnAborted("cancelled", "stopped")
        if code not in (0, None) and NO_SESSION_PERSISTENCE_REJECTED in proc.stderr_tail and nsp:
            return None
        if error or code not in (0, None):
            detail = error or _error_result(last_line) or proc.stderr_tail.strip()[-500:]
            raise TurnAborted("error", f"Claude Code failed: {detail or f'exit code {code}'}")
        return TurnResult(text=final if final is not None else "".join(texts), model=turn.model)
