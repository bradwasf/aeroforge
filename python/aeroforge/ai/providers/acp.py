"""Agent Client Protocol (ACP) agents: Antigravity (``agy acp``) and Gemini CLI.

ACP is JSON-RPC 2.0 over the agent's stdin/stdout (newline-delimited). Per turn AeroForge:

1. starts the agent in an empty temporary folder (Antigravity: ``agy acp``; Gemini CLI:
   ``gemini --experimental-acp``), with the user's own profile and login;
2. ``initialize`` with **no** client file-system or terminal capability;
3. ``session/new`` with exactly one MCP server, AeroForge's (stdio, bridge mode);
4. optionally ``session/set_model``; then ``session/prompt``;
5. answers agent requests: ``session/request_permission`` is allowed only for a tool call
   naming an AeroForge tool (otherwise cancelled); ``fs/*`` and ``terminal/*`` are refused;
6. streams ``agent_message_chunk`` text; any ``tool_call`` that is not an AeroForge tool stops
   the turn and kills the agent's process tree.

**Tool restriction is partial.** ACP agents run their own built-in tools (file reads, search,
shell) inside the agent; the protocol cannot switch them off. Denying permissions and stopping
on a foreign tool call limits them, but a read-only built-in may already have run when it is
reported. Both providers therefore start disabled; the user can switch them on in the panel.
Sign-in is not probed (an ACP probe would create agent sessions); it is reported on first use.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/provider/AntigravityInstallation.ts`` (agy
candidate search per PATH entry, name check, version parsing, ``acp --help`` support probe),
``apps/server/src/provider/antigravityAuthSupport.ts`` (``agy acp`` launch),
``apps/server/src/textGeneration/AntigravityTextGeneration.ts`` (deny tool/permission/fs/
terminal requests, stop on tool work, output cap) and ``packages/shared/src/editor.ts``
(Antigravity.app is a separate application, not the CLI).
"""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any

from aeroforge.ai.probe import resolve_command_all, run_capture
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

__all__ = ["AcpClient", "AntigravityDriver", "GeminiDriver", "parse_antigravity_version"]

MAX_OUTPUT_CHARS = 128_000
_AGY_NAME = re.compile(r"^(?:agy|antigravity)(?:\.(?:exe|cmd|bat))?$", re.I)


def parse_antigravity_version(output: str) -> str | None:
    m = re.match(r"^(?:v|agy_acp_server_)?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$", output.strip())
    return m.group(1) if m else None


class AcpClient:
    """Minimal JSON-RPC peer over an :class:`~aeroforge.ai.procs.AgentProcess`."""

    def __init__(self, proc: Any, on_notify: Any, on_request: Any) -> None:
        self.proc = proc
        self._next = 0
        self._pending: dict[int, dict[str, Any]] = {}
        self._cond = threading.Condition()
        self._closed = False
        self.on_notify = on_notify
        self.on_request = on_request
        threading.Thread(target=self._read, daemon=True).start()

    def _send(self, msg: dict[str, Any]) -> None:
        self.proc.write_stdin((json.dumps({"jsonrpc": "2.0", **msg}) + "\n").encode())

    def _read(self) -> None:
        for raw in self.proc.lines():
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if "method" in msg and "id" in msg:
                try:
                    result = self.on_request(msg["method"], msg.get("params") or {})
                    self._send({"id": msg["id"], "result": result})
                except _RpcError as e:
                    self._send({"id": msg["id"], "error": {"code": e.code, "message": e.msg}})
            elif "method" in msg:
                self.on_notify(msg["method"], msg.get("params") or {})
            elif "id" in msg:
                with self._cond:
                    self._pending[int(msg["id"])] = msg
                    self._cond.notify_all()
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        with self._cond:
            self._next += 1
            rid = self._next
        self._send({"id": rid, "method": method, "params": params})
        with self._cond:
            ok = self._cond.wait_for(lambda: rid in self._pending or self._closed, timeout)
            msg = self._pending.pop(rid, None)
        if msg is None:
            raise TurnAborted("error" if ok else "timeout",
                              f"agent did not answer {method}" if ok else f"{method} timed out")
        if "error" in msg:
            err = msg["error"] or {}
            raise _RpcError(int(err.get("code", -1)), str(err.get("message", "error")))
        return msg.get("result")

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"method": method, "params": params})


class _RpcError(Exception):
    def __init__(self, code: int, msg: str) -> None:
        super().__init__(msg)
        self.code = code
        self.msg = msg


AUTH_HINT = re.compile(r"auth|sign[- ]?in|login|credential", re.I)


class AcpDriver(Driver):
    """Shared ACP turn logic; subclasses set binaries, args and detection."""

    acp_args: tuple[str, ...] = ()
    tools_restricted = "partial"

    def launch_argv(self, status: ProviderStatus) -> list[str]:
        assert status.path
        return [status.path, *self.acp_args]

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        proc = turn.spawn(self.launch_argv(status))
        out: list[str] = []
        session: dict[str, Any] = {}
        violation: list[str] = []

        from aeroforge.service.tools import tool_catalog

        known = {t.name for t in tool_catalog()}  # every tier: the gateway enforces the tier

        def tool_ok(title: str) -> bool:
            low = title.lower().strip()
            return low in known or ("aeroforge" in low and any(n in low for n in known))

        def on_notify(method: str, params: dict[str, Any]) -> None:
            if method != "session/update" or params.get("sessionId") != session.get("id"):
                return
            up = params.get("update") or {}
            kind = up.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = up.get("content") or {}
                if content.get("type") == "text":
                    text = str(content.get("text") or "")
                    if sum(map(len, out)) + len(text) > MAX_OUTPUT_CHARS:
                        violation.append("the agent exceeded the output limit")
                        proc.kill_tree()
                        return
                    out.append(text)
                    turn.text(text)
            elif kind in ("tool_call", "tool_call_update"):
                title = str(up.get("title") or "")
                if kind == "tool_call" and not tool_ok(title):
                    violation.append(f"the agent started a built-in tool ({title or up.get('kind')})")
                    proc.kill_tree()
                    return
                if title:
                    turn.agent_tool_event(title, phase=str(up.get("status") or kind),
                                          detail=up.get("rawInput"))

        def on_request(method: str, params: dict[str, Any]) -> Any:
            if method == "session/request_permission":
                call = params.get("toolCall") or {}
                if tool_ok(str(call.get("title") or "")):
                    opts = params.get("options") or []
                    allow = next((o for o in opts if o.get("kind") == "allow_once"), None)
                    if allow:
                        return {"outcome": {"outcome": "selected", "optionId": allow["optionId"]}}
                return {"outcome": {"outcome": "cancelled"}}
            raise _RpcError(-32601, "AeroForge offers no file-system or terminal access")

        rpc = AcpClient(proc, on_notify, on_request)
        try:
            rpc.request("initialize", {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                       "terminal": False},
                "clientInfo": {"name": "aeroforge", "title": "AeroForge", "version": "1"},
            }, timeout=min(60.0, turn.remaining()))
            try:
                res = rpc.request("session/new", {
                    "cwd": str(turn.work_dir),
                    "mcpServers": [{"name": "aeroforge", "command": turn.mcp_command,
                                    "args": turn.mcp_args, "env": []}],
                }, timeout=min(120.0, turn.remaining()))
            except _RpcError as e:
                if AUTH_HINT.search(e.msg) or e.code == -32000:
                    raise TurnAborted("auth", f"{self.name} is not signed in. Run "
                                      f"`{self.login_command}` in a terminal.") from None
                raise
            session["id"] = (res or {}).get("sessionId")
            if turn.model:
                try:
                    rpc.request("session/set_model", {"sessionId": session["id"],
                                                      "modelId": turn.model}, timeout=30)
                except _RpcError:
                    turn.emit({"type": "status", "message":
                               f"{self.name} kept its default model ({turn.model} refused)."})
            result = rpc.request("session/prompt", {
                "sessionId": session["id"],
                "prompt": [{"type": "text", "text": f"{turn.system}\n\n{turn.prompt}"}],
            }, timeout=max(1.0, turn.remaining()))
        except _RpcError as e:
            if violation:
                raise TurnAborted("protocol", violation[0] + "; the turn was stopped.") from None
            raise TurnAborted("error", f"{self.name}: {e.msg}") from None
        except TurnAborted:
            if violation:
                raise TurnAborted("protocol", violation[0] + "; the turn was stopped.") from None
            if proc.killed and turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped") from None
            raise
        finally:
            proc.kill_tree()
        if violation:
            raise TurnAborted("protocol", violation[0] + "; the turn was stopped.")
        if (result or {}).get("stopReason") == "cancelled":
            raise TurnAborted("cancelled", "stopped")
        return TurnResult(text="".join(out).strip(), model=turn.model)


class AntigravityDriver(AcpDriver):
    id = "antigravity"
    name = "Antigravity"
    login_command = "agy"
    acp_args = ("acp",)
    restriction_note = ("ACP agents run their own built-in tools; AeroForge offers no file or "
                        "terminal access, denies their permission requests and stops the turn "
                        "on any non-AeroForge tool call, but a read-only built-in may already "
                        "have run. Off until you switch it on.")

    def models(self) -> list[ModelInfo]:
        return catalog_models("antigravity")

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        if ctx.platform == "darwin" and os.path.isdir("/Applications/Antigravity.app"):
            st.notes.append("The Antigravity app is installed; it is a separate application. "
                            "The assistant uses the Antigravity CLI (`agy`).")
        if ctx.binary_path:
            cands = [ctx.binary_path] if os.access(ctx.binary_path, os.X_OK) else []
        else:
            cands = resolve_command_all("agy", ctx.env, ctx.platform)
            if ctx.platform == "win32":
                local = ctx.env.get("LOCALAPPDATA") or ""
                known = os.path.join(local, "agy", "bin", "agy.exe")
                if local and os.path.isfile(known) and known not in cands:
                    cands.append(known)
        for c in cands:
            real = os.path.realpath(c)
            if not (_AGY_NAME.match(os.path.basename(c)) or _AGY_NAME.match(os.path.basename(real))):
                continue
            st.found, st.path = True, c
            st.version = ctx.version_of("agy", c, parse=parse_antigravity_version, timeout=5)

            def acp_help(c: str = c) -> str:
                code, _ = run_capture([c, "acp", "--help"], env=ctx.env, timeout=5)
                return "yes" if code == 0 else "no"

            if ctx.cached("agy-acp", c, 3600.0, acp_help) != "yes":
                st.turns_supported = False
                st.unsupported_reason = "This agy version has no `acp` command; run `agy update`."
            break
        if not st.found:
            st.message = "The Antigravity CLI (`agy`) was not found."
        st.auth = "unknown"
        return st


class GeminiDriver(AcpDriver):
    id = "gemini"
    name = "Gemini CLI"
    login_command = "gemini"
    acp_args = ("--experimental-acp",)
    restriction_note = AntigravityDriver.restriction_note

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        from aeroforge.ai.probe import resolve_command

        st = self.base_status()
        path = ctx.binary_path or resolve_command("gemini", ctx.env, ctx.platform)
        if not path:
            st.message = "Gemini CLI (`gemini`) was not found."
            return st
        st.found, st.path = True, path
        st.version = ctx.version_of("gemini", path, timeout=20)
        st.auth = "unknown"
        return st
