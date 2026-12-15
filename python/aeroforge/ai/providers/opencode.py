"""OpenCode (``opencode``) — a private ``opencode serve`` per turn, driven over its HTTP API.

OpenCode 1.x and 2.x speak different server APIs. The driver reads ``opencode --version`` and
speaks the matching one (T3 Code's ``versionProbe.ts`` makes the same split at major 2); any
other major version is shown as unsupported until a matching driver exists. Both start::

    opencode serve --hostname=127.0.0.1 --port=<free port>        # cwd: empty temp folder

(both flags must be listed by ``opencode serve --help``, or turns are refused), with a random
password held in memory only, and kill the server's process tree when the turn ends.

**1.x** (``OPENCODE_SERVER_PASSWORD``)::

    OPENCODE_CONFIG_CONTENT = {"mcp": {"aeroforge": {"type": "local", "enabled": true,
                                       "command": [<python>, "-m", "aeroforge.mcp.server",
                                                   "--bridge", <file>]}},
                               "tools": {"*": false, "aeroforge_*": true},
                               "permission": {"*": "deny", "aeroforge_*": "allow"},
                               "autoupdate": false, "share": "disabled"}

then ``POST /session`` (deny-all/allow-AeroForge permission rules), ``POST
/session/{id}/message`` and ``GET /event`` (server-sent events), with HTTP basic auth
``opencode:<password>`` and the ``x-opencode-directory`` header. Text is streamed from
``message.part.delta`` events; the message POST can return before the last of them arrive
(#260). After it returns, the stream is read on until its text covers the message's text
parts, the session reports idle (``session.status`` idle or ``session.idle``, which follow
the session's deltas on the stream), or ``V1_STREAM_DRAIN_S`` passes. Then streaming stops
and the part of the final text not yet streamed is sent, so the streamed text equals the
message's text and none is sent twice.

**2.x** (``OPENCODE_PASSWORD``; the inherited 1.x ``OPENCODE_SERVER_PASSWORD`` is dropped;
``OPENCODE_CONFIG_CONTENT={}``) — ``GET /api/info`` proves readiness (JSON with ``version``),
``GET /api/event`` (SSE) is subscribed first, then::

    PUT  /api/experimental/mcp/aeroforge?location[directory]=<dir>
         {"config": {"type": "local", "command": [...], "codemode": false}}
    POST /api/session {"title", "location": {"directory"}, "model"?,
                       "permissions": [deny every tool, allow each aeroforge_<tool>]}
    POST /api/session/{id}/prompt {"text"}             # returns once queued
    ... session.text.* / session.tool.* / permission.asked / session.execution.* events
    DELETE /api/session/{id}; DELETE /api/experimental/mcp/aeroforge

Every ``permission.asked`` is answered ``reject``. Protocol facts are from the published
``@opencode/protocol`` and ``@opencode/schema`` 2.4.5 packages (``groups/session.js``
``session.create``/``session.prompt``/``session.interrupt``/``session.remove``,
``groups/permission.js`` ``session.permission.reply``, ``groups/event.js`` ``/api/event``
``StreamSse``, ``groups/server.js`` ``/api/info``, ``schema/mcp.js`` ``LocalConfig``,
``schema/permission.js`` ``Rule``/``Reply``, ``schema/session-event.js``).

Tool restriction (both): permission rules deny every built-in tool and every other MCP server's
tools; only ``aeroforge_<tool>`` for AeroForge's own tool names is allowed. The turn is stopped
as soon as OpenCode reports any other tool. On 2.x an event for any session but the turn's
own, or a permission request naming none, also stops it (#53, fail closed); the turn's own
session events read before its id is known are held, then judged. OpenCode still *starts* MCP servers from the user's
own OpenCode config (their tools are denied). OpenCode signs in to model providers itself
(``opencode auth login``); AeroForge cannot tell without reading its credential store, so
sign-in is reported on first use.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``packages/provider-opencode/src/server/OpenCodeRuntime.ts``
(serve flags, generated in-memory password, ``OPENCODE_CONFIG_CONTENT``, ready-line parsing,
SIGTERM-then-kill of the server group), ``.../textGeneration.ts`` (1.x session permission
rules, prompt, text extraction, session delete), ``.../versionProbe.ts`` (major-2 split,
``/api/info`` JSON check), ``.../v2/OpenCode2Server.ts`` (``OPENCODE_PASSWORD``, dropping
``OPENCODE_SERVER_PASSWORD``, info-based readiness), ``.../v2/OpenCode2Client.ts`` (basic-auth
user ``opencode``, execution-end events), ``.../v2/textGeneration.ts`` (subscribe first, reject
every permission request, text from ``session.text.ended``, execution events, interrupt and
session removal) and ``.../v2/adapter.ts`` (``mcp.add`` with a local config, last-match-wins
permission rules, the 100 ms tool-load wait before 2.2.6).
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import socket
import threading
import time
from typing import Any
from urllib.parse import quote

from aeroforge.ai.probe import resolve_command
from aeroforge.ai.providers.acp import help_flags
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
    version_at_least,
)

__all__ = ["OpenCodeDriver", "allowed_tools", "parse_server_url", "v2_permissions"]

READY = re.compile(r"server listening on\s+(https?://\S+)", re.I)
SERVER = "aeroforge"
SERVE_FLAGS = ("--hostname", "--port")
SUPPORTED_MAJORS = ("1", "2")
#: Before 2.2.6 a newly added MCP server's tools load 100 ms after it connects (T3 adapter).
MCP_SETTLE_BEFORE = "2.2.6"
USERNAME = "opencode"
#: 1.x: after the message POST returns, how long to keep reading the event stream for text
#: deltas still in flight before the rest of the final text is sent from the response (#260).
V1_STREAM_DRAIN_S = 2.0


def parse_server_url(output: str) -> str | None:
    for line in output.split("\n")[:-1]:  # the last element may be an unfinished line
        m = READY.search(line)
        if m:
            return m.group(1)
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def allowed_tools() -> set[str]:
    """``aeroforge_<tool>`` for every AeroForge tool (OpenCode names MCP tools
    ``<server>_<tool>``); the gateway enforces the chat's tier on top."""
    from aeroforge.service.tools import tool_catalog

    return {f"{SERVER}_{t.name}" for t in tool_catalog()}


def opencode_config(turn: TurnContext) -> dict[str, Any]:
    """1.x configuration (``OPENCODE_CONFIG_CONTENT``)."""
    return {
        "mcp": {SERVER: {"type": "local", "enabled": True,
                         "command": [turn.mcp_command, *turn.mcp_args]}},
        "tools": {"*": False, f"{SERVER}_*": True},
        "permission": {"*": "deny", f"{SERVER}_*": "allow"},
        "autoupdate": False,
        "share": "disabled",
    }


def v2_permissions() -> list[dict[str, str]]:
    """2.x session rules: last match wins, so deny everything, then allow each AeroForge tool
    by its exact name (a user server called ``aeroforge_x`` gets no wildcard match)."""
    return [{"action": "*", "resource": "*", "effect": "deny"},
            *({"action": n, "resource": "*", "effect": "allow"} for n in sorted(allowed_tools()))]


class _V1Stream:
    """The 1.x turn's streamed text, shared by the event thread and the turn thread.

    Deltas are recorded per part and sent on as they arrive until :meth:`finish` closes the
    stream; after that none is sent, so the text it sends to finish the message is never
    doubled."""

    def __init__(self, turn: TurnContext) -> None:
        self.turn = turn
        self.cond = threading.Condition()
        self.parts: dict[str, str] = {}  # part id -> text streamed for it
        self.sent: list[str] = []  # every delta sent, in order
        self.session: str | None = None
        self.prompted = False
        self.idle = False
        self.ended = False  # the event stream is gone: nothing more can arrive
        self.closed = False

    def delta(self, part_id: str, text: str) -> None:
        with self.cond:
            if self.closed or not text:
                return
            self.parts[part_id] = self.parts.get(part_id, "") + text
            self.sent.append(text)
            self.turn.text(text)
            self.cond.notify_all()

    def status(self, session_id: Any, idle: bool) -> None:
        with self.cond:
            if idle and self.prompted and session_id == self.session:
                self.idle = True
                self.cond.notify_all()

    def end(self) -> None:
        with self.cond:
            self.ended = True
            self.cond.notify_all()

    def finish(self, final: list[tuple[str | None, str]], text: str, timeout: float) -> None:
        """Wait (at most ``timeout`` s) for the stream to deliver the text parts ``final`` of
        the returned message, then stop streaming and send what it did not deliver."""
        deadline = time.monotonic() + timeout
        with self.cond:
            while (not self.idle and not self.ended
                   and _v1_missing(final, self.parts, self.sent) != ""):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
            self.closed = True
            rest = text if not self.sent else _v1_missing(final, self.parts, self.sent)
        if rest:
            self.turn.text(rest)


def _v1_missing(final: list[tuple[str | None, str]], parts: dict[str, str],
                sent: list[str]) -> str:
    """The text of the message's text parts ``final`` (``(part id, text)``, in order) that the
    stream has not delivered. The stream is ordered, so what is missing is a tail: the rest of
    each part, by part id; without ids, the rest of the joined text. A part whose streamed
    text is not a prefix of its final text gets nothing more (it cannot be unsent)."""
    if final and all(pid for pid, _ in final):
        out = []
        for pid, t in final:
            got = parts.get(str(pid), "")
            if t.startswith(got):
                out.append(t[len(got):])
        return "".join(out)
    full, got = "".join(t for _, t in final), "".join(sent)
    return full[len(got):] if full.startswith(got) else ""


def _basic(password: str) -> str:
    return "Basic " + base64.b64encode(f"{USERNAME}:{password}".encode()).decode()


class OpenCodeDriver(Driver):
    id = "opencode"
    name = "OpenCode"
    login_command = "opencode auth login"
    tools_restricted = "full"
    restriction_note = ("Every built-in tool and every other MCP server's tools denied by "
                        "OpenCode's permission rules; only AeroForge's tools are allowed and any "
                        "other tool stops the turn. Servers from your own OpenCode config are "
                        "still started.")

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        path = ctx.binary_path or resolve_command("opencode", ctx.env, ctx.platform)
        if not path:
            st.message = "OpenCode (`opencode`) was not found."
            return st
        st.found, st.path = True, path
        st.version = ctx.version_of("opencode", path, timeout=10)
        st.auth = "unknown"
        st.notes.append("OpenCode signs in to model providers itself (`opencode auth login`); "
                        "the model is OpenCode's default unless you enter provider/model.")
        major = (st.version or "").split(".")[0]
        if major not in SUPPORTED_MAJORS:
            st.turns_supported = False
            st.tools_restricted = "none"
            st.restriction_note = "Not restricted: AeroForge has no driver for this version."
            st.unsupported_reason = (
                f"OpenCode {st.version or '(unknown version)'} is not supported: AeroForge "
                "speaks the OpenCode 1.x and 2.x server APIs only.")
            return st
        st.api = major
        st.help_flags = ctx.version_of("opencode-serve-help", path, args=["serve", "--help"],
                                       parse=help_flags, timeout=10)
        have = set((st.help_flags or "").split())
        missing = [f for f in SERVE_FLAGS if f not in have]
        if st.help_flags is None or missing:
            st.turns_supported = False
            st.unsupported_reason = (
                f"This OpenCode ({st.version}) does not list "
                + (", ".join(f"`{f}`" for f in missing) if st.help_flags is not None and missing
                   else "readable `opencode serve --help` output")
                + ", which AeroForge needs to start its private server; update it.")
        return st

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        assert status.path
        if status.api == "2":
            return self._run_v2(turn, status)
        if status.api == "1":
            return self._run_v1(turn, status)
        raise TurnAborted("error", f"OpenCode {status.version} is not supported.")

    # --- shared ------------------------------------------------------------------------------
    def _start(self, turn: TurnContext, status: ProviderStatus, env: dict[str, str],
               ready: Any) -> tuple[Any, str]:
        """Start ``opencode serve``; ``ready(url)`` proves the server answers. Returns
        ``(process, base url)``."""
        assert status.path
        port = _free_port()
        proc = turn.spawn([status.path, "serve", "--hostname=127.0.0.1", f"--port={port}"],
                          env=env, stdin=False)
        buf = ""
        url: str | None = None
        start = time.monotonic()
        for raw in proc.lines():
            buf = (buf + raw.decode("utf-8", "replace"))[-65536:]
            url = parse_server_url(buf)
            if url or time.monotonic() - start > 30:
                break
        if url and not ready(url):
            url = None
        if not url:
            proc.kill_tree()
            if proc.killed and turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped")
            raise TurnAborted("error", "OpenCode server did not start: "
                              + (proc.stderr_tail.strip()[-500:] or "no ready line"))
        threading.Thread(target=lambda: [None for _ in proc.lines()], daemon=True).start()
        return proc, url

    def _http(self, base: str, password: str, headers: dict[str, str] | None = None) -> Any:
        import httpx

        return httpx.Client(base_url=base, timeout=None, trust_env=False,
                            headers={"Authorization": _basic(password), **(headers or {})})

    # --- 1.x ---------------------------------------------------------------------------------
    def _run_v1(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        password = secrets.token_urlsafe(32)
        env = {**turn.env, "OPENCODE_SERVER_PASSWORD": password,
               "OPENCODE_CONFIG_CONTENT": json.dumps(opencode_config(turn))}
        proc, url = self._start(turn, status, env, ready=lambda _u: True)
        http = self._http(url, password,
                          {"x-opencode-directory": quote(str(turn.work_dir), safe="")})
        allowed = allowed_tools()
        stream = _V1Stream(turn)
        violation: list[str] = []
        stop = threading.Event()

        def events() -> None:
            try:
                with http.stream("GET", "/event") as r:
                    for line in r.iter_lines():
                        if stop.is_set():
                            return
                        if not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if isinstance(ev, dict):
                            self._on_event_v1(ev, turn, stream, violation, allowed)
            except Exception:  # the stream ends when the server is killed
                return
            finally:
                stream.end()

        threading.Thread(target=events, daemon=True).start()
        try:
            sess = http.post("/session", json={
                "title": "AeroForge assistant",
                "permission": [{"permission": "*", "pattern": "*", "action": "deny"},
                               {"permission": f"{SERVER}_*", "pattern": "*", "action": "allow"}],
            })
            if sess.status_code >= 400:
                raise TurnAborted("error", f"OpenCode session.create failed ({sess.status_code})")
            sid = sess.json()["id"]
            with stream.cond:
                stream.session, stream.prompted = sid, True
            body: dict[str, Any] = {"parts": [{"type": "text",
                                               "text": f"{turn.system}\n\n{turn.prompt}"}]}
            if turn.model and "/" in turn.model:
                prov, model = turn.model.split("/", 1)
                body["model"] = {"providerID": prov, "modelID": model}
            res = http.post(f"/session/{sid}/message", json=body)
            if violation:
                raise TurnAborted("protocol", violation[0])
            if proc.killed:
                raise TurnAborted("cancelled", "stopped")
            if res.status_code >= 400:
                raise TurnAborted("error", f"OpenCode prompt failed ({res.status_code})")
            data = res.json() or {}
            err = (data.get("info") or {}).get("error")
            if err:
                name = err.get("name") if isinstance(err, dict) else None
                msg = ((err.get("data") or {}).get("message") if isinstance(err, dict) else None)
                raise TurnAborted("error", f"OpenCode: {msg or name or 'prompt failed'}")
            parts = data.get("parts") or []
            for p in parts:
                if p.get("type") == "tool" and str(p.get("tool", "")) not in allowed:
                    raise TurnAborted("protocol", f"OpenCode used tool {p.get('tool')!r}; "
                                      "only AeroForge tools are allowed.")
            final = [(str(p["id"]) if p.get("id") else None, str(p.get("text", "")))
                     for p in parts if p.get("type") == "text"]
            text = "".join(t for _, t in final).strip()
            stream.finish(final, text, V1_STREAM_DRAIN_S)
            if violation:
                raise TurnAborted("protocol", violation[0])
            if proc.killed or turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped")
            try:
                http.delete(f"/session/{sid}", timeout=5)
            except Exception:
                pass
            return TurnResult(text=text, model=turn.model)
        except TurnAborted:
            if violation:
                raise TurnAborted("protocol", violation[0]) from None
            raise
        except Exception as e:
            if violation:
                raise TurnAborted("protocol", violation[0]) from None
            if proc.killed or turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped") from None
            raise TurnAborted("error", f"OpenCode request failed: {type(e).__name__}") from None
        finally:
            stop.set()
            http.close()
            proc.kill_tree()

    def _on_event_v1(self, ev: dict[str, Any], turn: TurnContext, stream: _V1Stream,
                     violation: list[str], allowed: set[str]) -> None:
        t = ev.get("type")
        props = ev.get("properties") or {}
        if t == "message.part.delta" and props.get("field") == "text":
            stream.delta(str(props.get("partID")), str(props.get("delta") or ""))
        elif t == "session.idle":
            stream.status(props.get("sessionID"), True)
        elif t == "session.status":
            stream.status(props.get("sessionID"),
                          (props.get("status") or {}).get("type") == "idle")
        elif t == "message.part.updated":
            part = props.get("part") or {}
            if part.get("type") == "tool":
                tool = str(part.get("tool", ""))
                state = (part.get("state") or {}).get("status")
                if tool not in allowed:
                    violation.append(f"OpenCode attempted tool {tool!r}; the turn was stopped "
                                     "(only AeroForge tools are allowed).")
                    turn.kill_all()
                    return
                turn.agent_tool_event(tool, phase=str(state or "update"))
        elif t == "permission.updated" or t == "permission.asked":
            violation.append("OpenCode asked for a permission; the turn was stopped (only "
                             "AeroForge tools are allowed).")
            turn.kill_all()

    # --- 2.x ---------------------------------------------------------------------------------
    def _run_v2(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        import httpx

        password = secrets.token_urlsafe(32)
        env = {k: v for k, v in turn.env.items() if k != "OPENCODE_SERVER_PASSWORD"}
        env.update({"OPENCODE_PASSWORD": password, "OPENCODE_CONFIG_CONTENT": "{}"})
        info: dict[str, Any] = {}

        def ready(url: str) -> bool:
            """Only server info proves readiness (T3 ``verifyServer``)."""
            deadline = time.monotonic() + 10
            with self._http(url, password) as c:
                while time.monotonic() < deadline and not turn.cancelled.is_set():
                    try:
                        r = c.get("/api/info", headers={"Accept": "application/json"},
                                  timeout=5)
                        if r.status_code == 401:
                            return False
                        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                            body = r.json()
                            if isinstance(body, dict) and isinstance(body.get("version"), str):
                                info.update(body)
                                return True
                    except (httpx.HTTPError, ValueError):
                        pass
                    time.sleep(0.1)
            return False

        proc, url = self._start(turn, status, env, ready)
        http = self._http(url, password)
        directory = str(turn.work_dir)
        allowed = allowed_tools()
        sid: dict[str, str] = {}
        tool_names: dict[str, str] = {}
        texts: dict[str, str] = {}
        violation: list[str] = []
        outcome: dict[str, Any] = {}
        ended = threading.Event()
        subscribed = threading.Event()
        stop = threading.Event()

        def reject(ev_data: dict[str, Any]) -> None:
            try:
                http.post(f"/api/session/{ev_data.get('sessionID')}/permission/"
                          f"{ev_data.get('id')}/reply",
                          json={"decision": "reject",
                                "message": "Only AeroForge tools are available."}, timeout=5)
            except httpx.HTTPError:
                pass

        def violate(why: str) -> None:
            if not violation:
                violation.append(why)
            ended.set()
            turn.kill_all()

        held: list[dict[str, Any]] = []  # session events read before our id was known
        lock = threading.Lock()

        def on_event(ev: dict[str, Any]) -> None:
            t = str(ev.get("type") or "")
            data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
            if t == "server.connected":
                subscribed.set()
                return
            if "sessionID" not in data:
                if t.startswith("permission."):  # a permission must name our session
                    violate("OpenCode asked for a permission outside the turn's session; "
                            "the turn was stopped.")
                elif t.startswith("session.tool."):
                    # a tool event must name our session too, or its tool is never checked
                    # against the allowed ones: fail closed, as ACP does
                    violate("OpenCode reported a tool outside the turn's session; the turn "
                            "was stopped.")
                return  # other server-wide events (no session) carry nothing to judge
            with lock:
                if not sid:
                    held.append(ev)
                    return
                on_session_event(t, data)

        def session_known(new_id: str) -> None:
            with lock:
                sid["id"] = new_id
                for ev in held:
                    on_session_event(str(ev.get("type") or ""), ev["data"])
                held.clear()

        def on_session_event(t: str, data: dict[str, Any]) -> None:
            if data.get("sessionID") != sid["id"]:
                # fail closed (#53): this turn has exactly one session
                if t == "permission.asked":
                    reject(data)
                violate("OpenCode sent an event for another session; the turn was stopped.")
                return
            if t == "session.text.delta":
                turn.text(str(data.get("delta") or ""))
            elif t == "session.text.ended":
                texts[f"{data.get('assistantMessageID')}:{data.get('ordinal')}"] = \
                    str(data.get("text") or "")
            elif t == "session.tool.input.started":
                name = str(data.get("name") or "")
                if name not in allowed:
                    violate(f"OpenCode attempted tool {name!r}; the turn was stopped (only "
                            "AeroForge tools are allowed).")
                    return
                tool_names[str(data.get("id"))] = name
                turn.agent_tool_event(name, phase="requested")
            elif t.startswith("session.tool."):
                name = tool_names.get(str(data.get("id")))
                if name is None:  # a tool whose start we did not see: fail closed
                    violate("OpenCode reported a tool AeroForge did not see start; the turn "
                            "was stopped.")
                    return
                turn.agent_tool_event(name, phase=t.rsplit(".", 1)[-1])
            elif t == "permission.asked":
                reject(data)
                violate("OpenCode asked for a permission; it was rejected and the turn was "
                        "stopped (only AeroForge tools are allowed).")
            elif t in ("session.execution.succeeded", "session.execution.failed",
                       "session.execution.interrupted"):
                outcome["type"] = t
                outcome["data"] = data
                ended.set()

        def events() -> None:
            try:
                with http.stream("GET", "/api/event",
                                 headers={"Accept": "text/event-stream"}) as r:
                    for line in r.iter_lines():
                        if stop.is_set():
                            return
                        if not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        if isinstance(ev, dict):
                            on_event(ev)
            except Exception:
                pass
            finally:
                # the reply only arrives on this stream, so a lost stream ends the wait
                outcome.setdefault("type", "lost")
                ended.set()

        threading.Thread(target=events, daemon=True).start()
        try:
            if not subscribed.wait(min(10.0, turn.remaining())):
                raise TurnAborted("error", "OpenCode's event stream did not start.")
            r = http.put(f"/api/experimental/mcp/{SERVER}",
                         params={"location[directory]": directory},
                         json={"config": {"type": "local",
                                          "command": [turn.mcp_command, *turn.mcp_args],
                                          "codemode": False}})
            if r.status_code >= 400:
                raise TurnAborted("error", f"OpenCode could not add AeroForge's MCP server "
                                  f"({r.status_code}).")
            if not version_at_least(str(info.get("version") or status.version),
                                    MCP_SETTLE_BEFORE):
                time.sleep(0.1)
            body: dict[str, Any] = {"title": "AeroForge assistant",
                                    "location": {"directory": directory},
                                    "permissions": v2_permissions()}
            if turn.model and "/" in turn.model:
                prov, model = turn.model.split("/", 1)
                body["model"] = {"providerID": prov, "id": model}
            r = http.post("/api/session", json=body)
            if r.status_code >= 400:
                raise TurnAborted("error", f"OpenCode session.create failed ({r.status_code})")
            new_id = ((r.json() or {}).get("data") or {}).get("id")
            if not isinstance(new_id, str) or not new_id:
                raise TurnAborted("error", "OpenCode returned no session id.")
            session_known(new_id)
            r = http.post(f"/api/session/{sid['id']}/prompt",
                          json={"text": f"{turn.system}\n\n{turn.prompt}"})
            if r.status_code >= 400:
                raise TurnAborted("error", f"OpenCode prompt failed ({r.status_code})")
            while not ended.wait(0.1):
                if turn.cancelled.is_set() or turn.remaining() <= 0:
                    try:
                        http.post(f"/api/session/{sid['id']}/interrupt", timeout=5)
                    except httpx.HTTPError:
                        pass
                    raise TurnAborted("cancelled", "stopped")
            if violation:
                raise TurnAborted("protocol", violation[0])
            kind = outcome.get("type")
            if kind == "session.execution.succeeded":
                text = "\n".join(texts.values()).strip()
                return TurnResult(text=text, model=turn.model)
            if kind == "session.execution.interrupted" or turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped")
            if kind == "session.execution.failed":
                err = (outcome.get("data") or {}).get("error")
                msg = err.get("message") if isinstance(err, dict) else None
                raise TurnAborted("error", f"OpenCode: {msg or 'the turn failed'}")
            raise TurnAborted("error", "The OpenCode event stream was lost.")
        except TurnAborted:
            if violation:
                raise TurnAborted("protocol", violation[0]) from None
            raise
        except Exception as e:
            if violation:
                raise TurnAborted("protocol", violation[0]) from None
            if proc.killed or turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped") from None
            raise TurnAborted("error", f"OpenCode request failed: {type(e).__name__}") from None
        finally:
            stop.set()
            if not proc.killed:
                cleanup: list[tuple[str, dict[str, Any]]] = []
                if sid.get("id"):
                    cleanup.append((f"/api/session/{sid['id']}", {}))
                cleanup.append((f"/api/experimental/mcp/{SERVER}",
                                {"params": {"location[directory]": directory}}))
                for path, kw in cleanup:
                    try:
                        http.request("DELETE", path, timeout=5, **kw)
                    except httpx.HTTPError:
                        pass
            http.close()
            proc.kill_tree()
