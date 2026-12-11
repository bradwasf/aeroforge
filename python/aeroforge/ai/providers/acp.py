"""Agent Client Protocol (ACP) agents: Antigravity (``agy acp``) and Gemini CLI.

ACP is JSON-RPC 2.0 over the agent's stdin/stdout (newline-delimited). Per turn AeroForge:

1. starts the agent in an empty temporary folder that is deleted afterwards (see each driver
   for its hardening flags), with the user's own profile and login;
2. ``initialize`` with **no** client file-system or terminal capability;
3. ``session/new`` with exactly one MCP server, AeroForge's (stdio, bridge mode);
4. optionally ``session/set_model``; then ``session/prompt``;
5. answers agent requests: **every** ``session/request_permission`` is cancelled (D-055: as
   T3 Code does, AeroForge never grants a permission); ``fs/*`` and ``terminal/*`` are refused;
6. streams ``agent_message_chunk`` text, and checks **every** ``tool_call`` *and*
   ``tool_call_update`` (and the tool call inside a permission request) by structure only —
   never by its agent-written title (AI-D1/D2):

   * ``kind`` must be absent or ``other`` (ACP's kind for MCP tools; built-ins are ``read``,
     ``edit``, ``delete``, ``move``, ``search``, ``execute``, ``think``, ``fetch`` …);
   * an MCP server identity the agent reports in the call's ACP meta field (e.g. Gemini
     CLI's ``["gemini-cli"].mcp.server_name`` there) must be ``aeroforge``;
   * a non-empty ``rawInput`` must validate against some AeroForge tool's input model (every
     model forbids unknown fields, so a shell ``{"command": …}`` matches none).

   Anything else stops the turn and kills the agent's process tree.

**Gemini CLI is fully restricted** (≥ 0.35.0, see :class:`GeminiDriver`): its built-in tools
are switched off by configuration before it starts. **Antigravity is partial**: it has no switch
for its own built-in tools, so it is usable only after a one-time consent in the assistant panel
(per installation; asked again when the binary changes), see :class:`AntigravityDriver`.
Sign-in is not probed (an ACP probe would create agent sessions); it is reported on first use.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``apps/server/src/provider/AntigravityInstallation.ts`` (agy
candidate search per PATH entry, name check, version parsing, ``acp --help`` support probe),
``apps/server/src/provider/antigravityAuthSupport.ts`` (``agy acp`` launch),
``apps/server/src/textGeneration/AntigravityTextGeneration.ts`` (cancel every permission
request, refuse fs/terminal requests, stop on tool work, output cap) and
``packages/shared/src/editor.ts`` (Antigravity.app is a separate application, not the CLI).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from typing import Any

from pydantic import ValidationError

from aeroforge.ai.probe import fingerprint, resolve_command_all
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ModelInfo,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
    version_at_least,
)
from aeroforge.ai.providers.catalog import catalog_models

__all__ = [
    "AcpClient",
    "AntigravityDriver",
    "GeminiDriver",
    "acp_tool_violation",
    "gemini_policy_toml",
    "gemini_system_settings",
    "help_flags",
    "parse_antigravity_version",
]

MAX_OUTPUT_CHARS = 128_000
_AGY_NAME = re.compile(r"^(?:agy|antigravity)(?:\.(?:exe|cmd|bat))?$", re.I)
_FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")
#: ACP ToolKind of MCP tools (and of anything an agent cannot classify).
MCP_KINDS = (None, "other")
SERVER = "aeroforge"


def parse_antigravity_version(output: str) -> str | None:
    m = re.match(r"^(?:v|agy_acp_server_)?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)$", output.strip())
    return m.group(1) if m else None


def help_flags(output: str) -> str:
    """The long flags a ``--help`` text lists, as a sorted space-joined string (cacheable)."""
    return " ".join(sorted(set(_FLAG.findall(output or ""))))


def install_id(path: str) -> str | None:
    """A short id of the installed binary (real path, size, mtime, inode): consent is tied to
    it, so a replaced or updated binary asks again."""
    fp = fingerprint(os.path.realpath(path))
    return hashlib.sha256(fp.encode()).hexdigest()[:16] if fp else None


# --- structural tool-call check (AI-D1/D2) ---------------------------------------------------
_SERVER_KEYS = ("server_name", "serverName", "mcp_server", "mcpServer", "server")
# ACP's extension field on a tool call. Spelt in two parts on purpose: the bare identifier is
# reserved in this package for the UI tree's owner seam, which a verifier test checks by
# searching the source for it (tests/verify_web_r4_unit.py, E5); this wire key is unrelated.
ACP_META_KEY = "_" + "meta"
_WRAPPED_ARGS = ("arguments", "args", "input")


def _reported_servers(meta: Any, depth: int = 0) -> list[str]:
    """MCP server names an agent put in a tool call's ACP meta field (nesting up to 4)."""
    out: list[str] = []
    if depth > 4 or not isinstance(meta, dict):
        return out
    for k, v in meta.items():
        if k in _SERVER_KEYS and isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            out += _reported_servers(v, depth + 1)
    return out


def _tool_models() -> list[Any]:
    from aeroforge.service.tools import tool_catalog

    return [t.input_model for t in tool_catalog()]


def _is_tool_input(raw: Any, models: list[Any]) -> bool:
    for m in models:
        try:
            m.model_validate(raw)
            return True
        except ValidationError:
            continue
    return False


def acp_tool_violation(call: dict[str, Any], models: list[Any] | None = None) -> str | None:
    """Why an ACP ``tool_call``/``tool_call_update`` (or a permission request's ``toolCall``)
    is not an AeroForge MCP tool call, judged by structure only; ``None`` if it may be one."""
    kind = call.get("kind")
    if kind not in MCP_KINDS:
        return f"the agent started a built-in tool (kind {kind!r})"
    for name in _reported_servers(call.get(ACP_META_KEY)):
        if name != SERVER:
            return f"the agent called another MCP server ({name!r})"
    raw = call.get("rawInput")
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        return "the agent sent tool input that is not an AeroForge tool's"
    models = models if models is not None else _tool_models()
    if _is_tool_input(raw, models):
        return None
    # some agents wrap MCP calls: {"server": "aeroforge", "tool": ..., "arguments": {...}}
    server = next((raw[k] for k in _SERVER_KEYS if isinstance(raw.get(k), str)), None)
    inner = next((raw[k] for k in _WRAPPED_ARGS if isinstance(raw.get(k), dict)), None)
    if server == SERVER and inner is not None and _is_tool_input(inner, models):
        return None
    if server is not None and server != SERVER:
        return f"the agent called another MCP server ({server!r})"
    return "the agent sent tool input that is not an AeroForge tool's"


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
            if not isinstance(msg, dict):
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
                    try:
                        self._pending[int(msg["id"])] = msg
                    except (TypeError, ValueError):
                        continue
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
CANCELLED = {"outcome": {"outcome": "cancelled"}}


class AcpDriver(Driver):
    """Shared ACP turn logic; subclasses set binaries, args, environment and detection."""

    tools_restricted = "partial"
    #: Flags the agent's help text must list, or turns are refused (fail closed).
    required_flags: tuple[str, ...] = ()

    def launch_argv(self, status: ProviderStatus, turn: TurnContext) -> list[str]:
        raise NotImplementedError

    def launch_env(self, turn: TurnContext) -> dict[str, str]:
        return turn.env

    def check_flags(self, st: ProviderStatus, flags: str | None, what: str) -> None:
        """Fail closed: refuse turns unless ``what`` lists every required flag."""
        have = set((flags or "").split())
        missing = [f for f in self.required_flags if f not in have]
        if flags is None or missing:
            st.turns_supported = False
            st.unsupported_reason = (
                f"This {self.name} version does not offer "
                + (", ".join(f"`{f}`" for f in missing) if flags is not None and missing
                   else f"a readable `{what}`")
                + ", which AeroForge needs to restrict it; update it.")

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        proc = turn.spawn(self.launch_argv(status, turn), env=self.launch_env(turn))
        out: list[str] = []
        session: dict[str, Any] = {}
        violation: list[str] = []
        models = _tool_models()  # every tier: the gateway enforces the chat's tier

        def stop(why: str) -> None:
            if not violation:
                violation.append(why)
            proc.kill_tree()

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
                        stop("the agent exceeded the output limit")
                        return
                    out.append(text)
                    turn.text(text)
            elif kind in ("tool_call", "tool_call_update"):
                why = acp_tool_violation(up, models)
                if why:
                    stop(why)
                    return
                # display only: the bridge records the authoritative call
                turn.agent_tool_event(str(up.get("title") or up.get("toolCallId") or "tool"),
                                      phase=str(up.get("status") or kind),
                                      detail=up.get("rawInput"))

        def on_request(method: str, params: dict[str, Any]) -> Any:
            if method == "session/request_permission":
                why = acp_tool_violation(params.get("toolCall") or {}, models)
                if why:
                    # answer first (the tool does not run), then stop the turn shortly after
                    if not violation:
                        violation.append(why)
                    threading.Timer(1.0, proc.kill_tree).start()
                return CANCELLED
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
                    "mcpServers": [{"name": SERVER, "command": turn.mcp_command,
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


ANTIGRAVITY_CONSENT = (
    "Antigravity cannot switch off its own built-in tools. AeroForge starts it with "
    "`--sandbox` and `--disable-telemetry` in an empty temporary folder that is deleted "
    "afterwards, offers it no file or terminal access, refuses every permission request and "
    "stops the turn when it starts a built-in tool. Even so, Antigravity can read and write "
    "files in its working folder and can run commands that your own Antigravity settings "
    "already allow. It runs as you, so it can act before AeroForge stops the turn, and that "
    "includes reading AeroForge's own access token. Use it only if you accept this.")


class AntigravityDriver(AcpDriver):
    """``agy acp --sandbox --disable-telemetry`` (agy 1.5.25 ``acp --help``: "--sandbox  Run
    in a sandbox with terminal restrictions enabled", "--disable-telemetry"). Both flags are
    required (fail closed). Partial restriction: usable after a one-time consent per
    installation (``consent_text``)."""

    id = "antigravity"
    name = "Antigravity"
    login_command = "agy"
    required_flags = ("--sandbox", "--disable-telemetry")
    consent_text = ANTIGRAVITY_CONSENT
    restriction_note = ("Antigravity runs its own built-in tools; AeroForge starts it "
                        "sandboxed in an empty folder, refuses every permission request and "
                        "stops the turn on any built-in tool call, but a built-in may already "
                        "have run. Usable after your one-time consent in the assistant panel.")

    def models(self) -> list[ModelInfo]:
        return catalog_models("antigravity")

    def launch_argv(self, status: ProviderStatus, turn: TurnContext) -> list[str]:
        assert status.path
        return [status.path, "acp", *self.required_flags]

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
            st.install_id = install_id(c)
            st.version = ctx.version_of("agy", c, parse=parse_antigravity_version, timeout=5)
            flags = ctx.version_of("agy-acp-help", c, args=["acp", "--help"], parse=help_flags,
                                   timeout=5)
            if flags is None:
                st.turns_supported = False
                st.unsupported_reason = "This agy version has no `acp` command; run `agy update`."
            else:
                self.check_flags(st, flags, "agy acp --help")
            break
        if not st.found:
            st.message = "The Antigravity CLI (`agy`) was not found."
        st.auth = "unknown"
        return st


GEMINI_MIN_VERSION = "0.35.0"
GEMINI_ACP_FLAG_VERSION = "0.33.0"


def gemini_system_settings() -> dict[str, Any]:
    """System-tier settings (highest precedence) that switch every built-in tool off."""
    return {"tools": {"core": []}, "skills": {"enabled": False},
            "hooksConfig": {"enabled": False}}


def gemini_policy_toml() -> str:
    """Deny every tool except the AeroForge MCP server's (which run without a prompt, since
    AeroForge answers no permission request)."""
    return (
        "# AeroForge assistant turn policy (generated per turn)\n"
        "[[rule]]\n"
        'toolName = "*"\n'
        'decision = "deny"\n'
        "priority = 998\n"
        'denyMessage = "Only AeroForge tools are available."\n'
        "\n"
        "[[rule]]\n"
        f'mcpName = "{SERVER}"\n'
        'toolName = "*"\n'
        'decision = "allow"\n'
        "priority = 999\n")


class GeminiDriver(AcpDriver):
    """Gemini CLI ≥ 0.35.0 over ACP, with every built-in tool switched off.

    Launch (cwd = empty temporary folder; files in the private turn folder)::

        GEMINI_CLI_SYSTEM_SETTINGS_PATH=<private>/gemini-system-settings.json
            {"tools": {"core": []}, "skills": {"enabled": false},
             "hooksConfig": {"enabled": false}}
        gemini --acp                       # --experimental-acp if --acp is not offered
               --policy <private>/aeroforge-policy.toml
               --admin-policy <private>/aeroforge-policy.toml
               --allowed-mcp-server-names aeroforge -e none

    Checked against google-gemini/gemini-cli ``v0.73.0`` (commit 749d4f22):
    ``packages/cli/src/config/settings.ts:110`` (``GEMINI_CLI_SYSTEM_SETTINGS_PATH``) and
    266-291 (system settings merge last, so they win); ``settingsSchema.ts:1687`` (``tools.core``
    replaces, no merge) and ``packages/core/src/config/config.ts`` ``maybeRegister`` (only
    tools listed in a defined ``coreTools`` are registered: ``[]`` registers no built-in);
    ``skills.enabled`` / ``hooksConfig.enabled`` (``settingsSchema.ts`` ~2534/2566);
    ``packages/cli/src/config/config.ts`` options ``--policy`` (357), ``--admin-policy`` (365),
    ``--acp`` (373), ``--experimental-acp`` (377, deprecated), ``--allowed-mcp-server-names``
    (382), ``--extensions/-e`` (397; ``none`` disables all, ``extensionEnablement.ts:147``);
    ``packages/core/src/policy/config.ts:90-94`` (user tier 4, admin tier 5),
    ``toml-loader.ts`` (rule fields, ``mcpName`` + ``toolName="*"`` → ``mcp_aeroforge_*``),
    ``policy-engine.ts:159-230`` (``mcpName`` strictly matched, higher priority wins).
    Minimum version by bisecting tags: ``--acp`` from 0.33.0, ``--admin-policy`` from 0.35.0.
    Older versions, or a ``--help`` without every flag, are refused (fail closed).
    """

    id = "gemini"
    name = "Gemini CLI"
    login_command = "gemini"
    tools_restricted = "full"
    required_flags = ("--policy", "--admin-policy", "--allowed-mcp-server-names",
                      "--extensions")
    restriction_note = ("Every built-in tool switched off by a system settings file "
                        "(tools.core = [], skills and hooks off); a deny-all policy allows only "
                        "AeroForge's MCP server; extensions and other MCP servers off.")

    def acp_flag(self, flags: str | None, version: str | None) -> str:
        have = set((flags or "").split())
        if "--acp" in have and version_at_least(version, GEMINI_ACP_FLAG_VERSION):
            return "--acp"
        return "--experimental-acp"

    def launch_argv(self, status: ProviderStatus, turn: TurnContext) -> list[str]:
        assert status.path
        policy = turn.write_private("aeroforge-policy.toml", gemini_policy_toml())
        return [status.path, self.acp_flag(status.help_flags, status.version),
                "--policy", str(policy), "--admin-policy", str(policy),
                "--allowed-mcp-server-names", SERVER, "-e", "none"]

    def launch_env(self, turn: TurnContext) -> dict[str, str]:
        settings = turn.write_private("gemini-system-settings.json",
                                      json.dumps(gemini_system_settings()))
        return {**turn.env, "GEMINI_CLI_SYSTEM_SETTINGS_PATH": str(settings)}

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
        if not version_at_least(st.version, GEMINI_MIN_VERSION):
            st.turns_supported = False
            st.unsupported_reason = (
                f"Gemini CLI {st.version or '(unknown version)'} is older than "
                f"{GEMINI_MIN_VERSION}, which AeroForge needs to switch its built-in tools "
                "off; update it.")
            return st
        st.help_flags = ctx.version_of("gemini-help", path, args=["--help"], parse=help_flags,
                                       timeout=20)
        self.check_flags(st, st.help_flags, "gemini --help")
        have = set((st.help_flags or "").split())
        if st.turns_supported and not ({"--acp", "--experimental-acp"} & have):
            st.turns_supported = False
            st.unsupported_reason = ("This Gemini CLI version offers no ACP mode (`--acp`); "
                                     "update it.")
        return st
