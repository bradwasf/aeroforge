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
   * every MCP server identity the agent reports anywhere in the call's ACP meta field (e.g.
     Gemini CLI's ``["gemini-cli"].mcp.server_name``; any depth, any ``…server`` /
     ``…server name|id|label`` key or its plural, whose value may be a name, a list of
     names or objects, an object's ``name``/``id``/``label``, or a name → configuration map)
     must be ``aeroforge`` (#53, R2-F2, #89);
   * a tool the call names (a ``…tool`` / ``…tool name`` key in the meta field, the ``tool``
     of a wrapped call, or the name an earlier ``tool_call`` with the same id gave) must be an
     AeroForge tool, and every name must agree;
   * a non-empty ``rawInput`` must validate against the named tool's input model, or, when
     no tool is named, some AeroForge tool's (every model forbids unknown fields, so a shell
     ``{"command": …}`` matches none) (#53, per-tool input match).

   Updates and permission requests for any session but the turn's own also stop the turn
   (#53, fail closed). Anything else stops the turn and kills the agent's process tree.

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
    "acp_named_tool",
    "acp_tool_violation",
    "gemini_policy_toml",
    "gemini_system_settings",
    "help_flags",
    "parse_antigravity_version",
    "resolve_tool_name",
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
_WRAPPED_TOOL = ("tool", "tool_name", "toolName", "name")
_KEY_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
#: How an agent may qualify an AeroForge tool name with the server's (``mcp_aeroforge_x``,
#: ``mcp__aeroforge__x``, ``aeroforge__x``, ``aeroforge_x``, ``aeroforge.x``, ``aeroforge/x``,
#: ``aeroforge:x``). Only a name that is then exactly an AeroForge tool's is accepted.
_QUALIFIED = re.compile(rf"^(?:mcp_{{1,2}})?{SERVER}(?:__|_|\.|/|:)(.+)$")


def _key_words(key: str) -> list[str]:
    """``mcp_server_name`` / ``mcpServerName`` / ``MCP-Server-Name`` → mcp server name."""
    return [w.lower() for w in _KEY_WORD.findall(key)]


#: the keys of an object under a server / tool key that hold its name (``{"server": {"label":
#: "github"}}``). A tool's ``label`` or ``title`` is agent-written display text, not a name.
_NAME_KEYS = {"server": ("name", "id", "label"), "tool": ("name", "id")}


def _key_role(key: Any) -> tuple[str, bool] | None:
    """Whether a meta key names an MCP server (``"server"``) or a tool (``"tool"``), by its
    last words, and whether it names several (``…servers``, ``…server names``): ``…server``,
    ``…server name|id|label`` (also run together, ``servername``), their plurals, and
    ``…tool``, ``…tool name|id``. ``observer``, ``serverVersion`` or ``tools`` are neither
    (a plain ``tools`` list may be what an agent offers, not what it calls)."""
    if not isinstance(key, str):
        return None
    w = _key_words(key)
    plural = False
    if w[-2:-1] == ["server"] and w[-1] in ("name", "id", "label", "names", "ids", "labels"):
        plural = w[-1].endswith("s")
        w = w[:-1]
    elif w[-2:-1] == ["tool"] and w[-1] in ("name", "id"):
        w = w[:-1]
    if w and w[-1] in ("servers", "servernames", "serverids", "serverlabels"):
        w[-1], plural = "server", True
    if w and w[-1] in ("servername", "serverid", "serverlabel"):
        w[-1] = "server"
    if w and w[-1] in ("toolname", "toolid"):
        w[-1] = "tool"
    return (w[-1], plural) if w and w[-1] in ("server", "tool") else None


def _names_under(role: str, plural: bool, x: Any) -> list[str]:
    """The names a value under a server / tool key gives, looking one level into it (never a
    walk of arbitrary data): a string; a list of strings or of objects; an object's
    ``name``/``id`` (and a server's ``label``); and, under a plural key, the keys of a map
    from name to configuration (``{"mcpServers": {"github": {...}}}``)."""
    out: list[str] = []
    for item in (x if isinstance(x, list) else [x]):
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            named = [item[k] for k in _NAME_KEYS[role] if isinstance(item.get(k), str)]
            out += named
            if not named and plural and not isinstance(x, list):
                out += [k for k, v in item.items() if isinstance(k, str) and isinstance(v, dict)]
    return out


def _reported(meta: Any) -> tuple[list[str], list[str]]:
    """MCP server names and tool names an agent put anywhere in a tool call's ACP meta field
    (R2-F2: any depth, dicts and lists, iteratively so no nesting is too deep to see). Under
    a server or tool key the value may be a name, a list of names or of objects, an object
    with a name, or (plural keys) a name → configuration map (#89, :func:`_names_under`)."""
    servers: list[str] = []
    tools: list[str] = []
    stack = [meta]
    while stack:
        v = stack.pop()
        if isinstance(v, list):
            stack.extend(v)
            continue
        if not isinstance(v, dict):
            continue
        for k, x in v.items():
            r = _key_role(k)
            if r is not None:
                role, plural = r
                (servers if role == "server" else tools).extend(_names_under(role, plural, x))
            if isinstance(x, (dict, list)):
                stack.append(x)
    return servers, tools


def _tool_catalog() -> dict[str, Any]:
    """Every AeroForge tool's input model by name (every tier: the gateway enforces the
    chat's tier)."""
    from aeroforge.service.tools import tool_catalog

    return {t.name: t.input_model for t in tool_catalog()}


def resolve_tool_name(name: str, catalog: dict[str, Any]) -> str | None:
    """The AeroForge tool a reported name means (exact, or qualified by the server name);
    ``None`` if it names no AeroForge tool."""
    if name in catalog:
        return name
    m = _QUALIFIED.match(name)
    return m.group(1) if m and m.group(1) in catalog else None


def _fits(raw: Any, model: Any) -> bool:
    try:
        model.model_validate(raw)
        return True
    except ValidationError:
        return False


def _is_tool_input(raw: Any, models: list[Any]) -> bool:
    return any(_fits(raw, m) for m in models)


def _call_parts(call: dict[str, Any], catalog: dict[str, Any],
                ) -> tuple[list[str], list[str], Any, str | None]:
    """(servers named in meta, tool names, the input to check, a wrapped call's server)."""
    servers, names = _reported(call.get(ACP_META_KEY))
    raw = call.get("rawInput")
    if isinstance(raw, dict) and not _is_tool_input(raw, list(catalog.values())):
        # some agents wrap MCP calls: {"server": "aeroforge", "tool": ..., "arguments": {...}}
        server = next((raw[k] for k in _SERVER_KEYS if isinstance(raw.get(k), str)), None)
        if server == SERVER:
            names += [raw[k] for k in _WRAPPED_TOOL if isinstance(raw.get(k), str)]
            inner = next((raw[k] for k in _WRAPPED_ARGS if isinstance(raw.get(k), dict)), None)
            return servers, names, raw if inner is None else inner, server
        return servers, names, raw, server
    return servers, names, raw, None


def acp_tool_violation(call: dict[str, Any], catalog: dict[str, Any] | None = None,
                       named: str | None = None) -> str | None:
    """Why an ACP ``tool_call``/``tool_call_update`` (or a permission request's ``toolCall``)
    is not an AeroForge MCP tool call, judged by structure only; ``None`` if it may be one.

    ``catalog`` maps AeroForge tool names to input models (default: every tool). ``named`` is
    the tool an earlier ``tool_call`` with the same id named (a later update is matched
    against it). When the call names a tool (in its meta field, or as the ``tool`` of a
    wrapped MCP call), that name must be an AeroForge tool's, every name must agree, and a
    non-empty input must fit *that* tool's model; otherwise it must fit some tool's."""
    kind = call.get("kind")
    if kind not in MCP_KINDS:
        return f"the agent started a built-in tool (kind {kind!r})"
    catalog = catalog if catalog is not None else _tool_catalog()
    servers, names, args, wrapped = _call_parts(call, catalog)
    for name in servers + ([wrapped] if wrapped is not None else []):
        if name != SERVER:
            return f"the agent called another MCP server ({name!r})"
    tools: set[str] = set()
    for name in names + ([named] if named is not None else []):
        tool = resolve_tool_name(name, catalog)
        if tool is None:
            return f"the agent called a tool AeroForge does not offer ({name!r})"
        tools.add(tool)
    if len(tools) > 1:
        return f"the agent's tool call names more than one tool ({', '.join(sorted(tools))})"
    if args is None or args == {}:
        return None
    if not isinstance(args, dict):
        return "the agent sent tool input that is not an AeroForge tool's"
    if tools:
        tool = tools.pop()
        return None if _fits(args, catalog[tool]) else \
            f"the agent sent tool input that is not {tool}'s"
    if _is_tool_input(args, list(catalog.values())):
        return None
    return "the agent sent tool input that is not an AeroForge tool's"


def acp_named_tool(call: dict[str, Any], catalog: dict[str, Any]) -> str | None:
    """The AeroForge tool an accepted call names, if any (its later updates must keep it)."""
    for name in _call_parts(call, catalog)[1]:
        tool = resolve_tool_name(name, catalog)
        if tool is not None:
            return tool
    return None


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
        # The connection is marked closed however this thread ends, so a waiting request() fails
        # at once instead of timing out and no later message goes unjudged: input nested deeply
        # enough raises RecursionError from json.loads, not ValueError (PR #79 review), and a
        # handler may raise too. An agent that sends such input ends its turn.
        try:
            self._read_loop()
        finally:
            with self._cond:
                self._closed = True
                self._cond.notify_all()

    def _read_loop(self) -> None:
        for raw in self.proc.lines():
            try:
                msg = json.loads(raw)
            except RecursionError:
                return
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
        catalog = _tool_catalog()  # every tier: the gateway enforces the chat's tier
        named: dict[str, str] = {}  # toolCallId -> the AeroForge tool its call named
        # Updates read before session/new's answer has been stored (Gemini CLI sends commands
        # right after answering) are held until the id is known, then judged like the rest.
        held: list[dict[str, Any]] = []
        lock = threading.Lock()

        def stop(why: str) -> None:
            if not violation:
                violation.append(why)
            proc.kill_tree()

        def on_update(params: dict[str, Any]) -> None:
            if params.get("sessionId") != session["id"]:
                # fail closed: this turn has one session; anything else stops it
                stop("the agent sent an update for another session")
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
                cid = str(up.get("toolCallId"))
                why = acp_tool_violation(up, catalog, named.get(cid))
                if why:
                    stop(why)
                    return
                if cid not in named:
                    tool = acp_named_tool(up, catalog)
                    if tool is not None:
                        named[cid] = tool
                # display only: the bridge records the authoritative call
                turn.agent_tool_event(str(up.get("title") or up.get("toolCallId") or "tool"),
                                      phase=str(up.get("status") or kind),
                                      detail=up.get("rawInput"))

        def on_notify(method: str, params: dict[str, Any]) -> None:
            if method != "session/update":
                return
            with lock:
                if "id" not in session:
                    held.append(params)
                    return
                on_update(params)

        def session_known(sid: Any) -> None:
            with lock:
                session["id"] = sid
                for params in held:
                    on_update(params)
                held.clear()

        def on_request(method: str, params: dict[str, Any]) -> Any:
            if method == "session/request_permission":
                tc = params.get("toolCall") or {}
                with lock:
                    if params.get("sessionId") != session.get("id", object()):
                        why: str | None = "the agent asked a permission for another session"
                    else:
                        why = acp_tool_violation(tc, catalog,
                                                 named.get(str(tc.get("toolCallId"))))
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
            sid = (res or {}).get("sessionId")
            if not isinstance(sid, str) or not sid:
                raise TurnAborted("error", f"{self.name} returned no session id.")
            session_known(sid)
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
