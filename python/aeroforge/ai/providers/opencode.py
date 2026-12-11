"""OpenCode (``opencode``) — a private ``opencode serve`` per turn, driven over its HTTP API.

Per turn::

    OPENCODE_SERVER_PASSWORD=<random, in memory only>
    OPENCODE_CONFIG_CONTENT=<JSON below>
    opencode serve --hostname=127.0.0.1 --port=<free port>        # cwd: empty temp folder

    config = {"mcp": {"aeroforge": {"type": "local", "enabled": true,
                                    "command": [<python>, "-m", "aeroforge.mcp.server",
                                                "--bridge", <file>]}},
              "tools": {"*": false, "aeroforge_*": true},
              "permission": {"*": "deny", "aeroforge_*": "allow"},
              "autoupdate": false, "share": "disabled"}

then ``POST /session`` (with deny-all/allow-AeroForge permission rules),
``POST /session/{id}/message`` and, for live text, ``GET /event`` (server-sent events), all
with HTTP basic auth ``opencode:<password>`` and the ``x-opencode-directory`` header. The
server's process tree is killed when the turn ends.

Tool restriction: every built-in tool and every other MCP server's tools are switched off by
the ``tools``/``permission`` wildcards; only ``aeroforge_*`` remains. OpenCode still *starts*
MCP servers from the user's own OpenCode config (their tools are off). OpenCode signs in to
model providers itself (``opencode auth login``); AeroForge cannot tell without reading its
credential store, so sign-in is reported as checked on first use.

Portions derived from T3 Code (https://github.com/pingdotgg/t3code), Copyright (c) 2026 T3
Tools Inc., MIT License. Unofficial; not affiliated with or endorsed by T3 Tools Inc.
Ported from commit 90840d7f: ``packages/provider-opencode/src/server/OpenCodeRuntime.ts``
(serve flags, generated in-memory password, ``OPENCODE_CONFIG_CONTENT``, ready-line parsing,
SIGTERM-then-kill of the server group), ``.../textGeneration.ts`` (session permission rules,
prompt, text extraction, session delete) and ``.../versionProbe.ts``.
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
from aeroforge.ai.providers.base import (
    DetectContext,
    Driver,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    TurnResult,
)

__all__ = ["OpenCodeDriver", "parse_server_url"]

READY = re.compile(r"server listening on\s+(https?://\S+)", re.I)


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


def opencode_config(turn: TurnContext) -> dict[str, Any]:
    return {
        "mcp": {"aeroforge": {"type": "local", "enabled": True,
                              "command": [turn.mcp_command, *turn.mcp_args]}},
        "tools": {"*": False, "aeroforge_*": True},
        "permission": {"*": "deny", "aeroforge_*": "allow"},
        "autoupdate": False,
        "share": "disabled",
    }


class OpenCodeDriver(Driver):
    id = "opencode"
    name = "OpenCode"
    login_command = "opencode auth login"
    tools_restricted = "full"
    restriction_note = ("All built-in tools and other MCP servers' tools switched off by "
                        "OpenCode's tools/permission wildcards; only aeroforge_* remain. "
                        "Servers from your own OpenCode config are still started.")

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
        return st

    # --- HTTP helpers --------------------------------------------------------------------
    def _client(self, base: str, password: str, directory: str) -> Any:
        import httpx

        auth = base64.b64encode(f"opencode:{password}".encode()).decode()
        return httpx.Client(base_url=base, timeout=None, trust_env=False, headers={
            "Authorization": f"Basic {auth}",
            "x-opencode-directory": quote(directory, safe="")})

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        assert status.path
        password = secrets.token_urlsafe(32)
        env = {**turn.env, "OPENCODE_SERVER_PASSWORD": password,
               "OPENCODE_CONFIG_CONTENT": json.dumps(opencode_config(turn))}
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
        if not url:
            proc.kill_tree()
            if proc.killed and turn.cancelled.is_set():
                raise TurnAborted("cancelled", "stopped")
            raise TurnAborted("error", "OpenCode server did not start: "
                              + (proc.stderr_tail.strip()[-500:] or "no ready line"))
        threading.Thread(target=lambda: [None for _ in proc.lines()], daemon=True).start()
        http = self._client(url, password, str(turn.work_dir))
        texts: dict[str, str] = {}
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
                        self._on_event(ev, turn, texts, violation)
            except Exception:  # the stream ends when the server is killed
                return

        threading.Thread(target=events, daemon=True).start()
        try:
            sess = http.post("/session", json={
                "title": "AeroForge assistant",
                "permission": [{"permission": "*", "pattern": "*", "action": "deny"},
                               {"permission": "aeroforge_*", "pattern": "*", "action": "allow"}],
            })
            if sess.status_code >= 400:
                raise TurnAborted("error", f"OpenCode session.create failed ({sess.status_code})")
            sid = sess.json()["id"]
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
                if p.get("type") == "tool" and not str(p.get("tool", "")).startswith("aeroforge_"):
                    raise TurnAborted("protocol", f"OpenCode used tool {p.get('tool')!r}; "
                                      "only AeroForge tools are allowed.")
            text = "".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
            if not texts and text:
                turn.text(text)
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

    def _on_event(self, ev: dict[str, Any], turn: TurnContext, texts: dict[str, str],
                  violation: list[str]) -> None:
        t = ev.get("type")
        props = ev.get("properties") or {}
        if t == "message.part.delta" and props.get("field") == "text":
            pid = str(props.get("partID"))
            texts[pid] = texts.get(pid, "") + str(props.get("delta") or "")
            turn.text(str(props.get("delta") or ""))
        elif t == "message.part.updated":
            part = props.get("part") or {}
            if part.get("type") == "tool":
                tool = str(part.get("tool", ""))
                state = (part.get("state") or {}).get("status")
                if not tool.startswith("aeroforge_"):
                    violation.append(f"OpenCode attempted tool {tool!r}; the turn was stopped "
                                     "(only AeroForge tools are allowed).")
                    turn.kill_all()
                    return
                turn.agent_tool_event(tool, phase=str(state or "update"))
