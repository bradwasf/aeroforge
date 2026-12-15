"""Fake agent CLIs for the assistant tests: ``claude``, ``codex``, ``opencode`` and ``agy``.

Each fake speaks its CLI's real wire protocol to AeroForge (stream-json, ``exec --json``
JSONL, the ``serve`` HTTP/SSE API, ACP JSON-RPC) and runs a *script* of steps from the JSON
file named by ``$FAKE_AGENT_SCRIPT``. Tool calls go through the MCP server AeroForge
configured for it (``aeroforge-mcp --bridge FILE``, spoken over stdio here), so the real
bridge, gateway, tiers and session limits are exercised. No network, no real model.

Script::

    {"version": "2.1.0", "auth": true, "user_servers": [], "old_flags": false,
     "steps": [{"call": "create_project", "args": {...}, "save": "p"},
               {"text": "done"}, {"text_from": "r", "path": ["result", "x"]},
               {"sleep": 30}, {"spawn_sleeper": true}, {"foreign": true}, {"exit": 3}],
     "before_mcp": [{"spawn_sleeper": true}]}

``before_mcp`` (``claude`` only): steps without tool calls, run as soon as the turn has read its
prompt, before the fake starts the MCP server. Starting ``aeroforge-mcp`` takes seconds on a
loaded Windows runner (it imports AeroForge), so a test whose time limit must find a
sleeper already running starts it here.

Everything observable is appended to ``$FAKE_AGENT_LOG`` (JSON lines): argv, the names of
environment variables, tool results, child pids, each with its pid and time (``t``,
``time.time()``).
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_STARTED: list[float | None] = []


def _started() -> float | None:
    """This process's start time (psutil's), so a test can tell this process from a later one
    that reuses its PID (Windows reuses PIDs quickly)."""
    if not _STARTED:
        from aeroforge.portable.procs import process_start_time

        _STARTED.append(process_start_time())
    return _STARTED[0]


def log(**rec: Any) -> None:
    path = os.environ.get("FAKE_AGENT_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "started": _started(), "t": time.time(),
                                **rec}, default=str) + "\n")


def script() -> dict[str, Any]:
    path = os.environ.get("FAKE_AGENT_SCRIPT")
    if not path or not os.path.exists(path):
        return {"steps": [{"text": "hello"}]}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# --- a minimal MCP stdio client ------------------------------------------------------------
class Mcp:
    def __init__(self, command: str, args: list[str]) -> None:
        self.p = subprocess.Popen([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL)
        self.n = 0
        bridge = args[args.index("--bridge") + 1] if "--bridge" in args else None
        if bridge:  # the fake peeks (same user) so tests can check the token never leaks
            with open(bridge, encoding="utf-8") as f:
                log(observed_bridge_token=json.load(f)["token"])
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "fake", "version": "0"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools = [t["name"] for t in self.rpc("tools/list", {})["tools"]]

    def _send(self, msg: dict[str, Any]) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write((json.dumps(msg) + "\n").encode())
        self.p.stdin.flush()

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        self.n += 1
        self._send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        assert self.p.stdout is not None
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise SystemExit("mcp server closed")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise SystemExit(f"mcp error {msg['error']}")
                return msg["result"]

    def call(self, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        payload = res.get("structuredContent")
        if payload is None:
            payload = json.loads(res["content"][0]["text"])
        ok = not res.get("isError")
        log(tool=name, ok=ok, result=payload)
        return ok, payload

    def close(self) -> None:
        self.p.kill()


def dig(v: Any, path: list[Any]) -> Any:
    for k in path:
        v = v[k]
    return v


class Runner:
    """Runs script steps, reporting through protocol-specific callbacks."""

    def __init__(self, mcp: Mcp, on_text: Any, on_call: Any, on_foreign: Any) -> None:
        self.mcp, self.on_text, self.on_call, self.on_foreign = mcp, on_text, on_call, on_foreign
        self.vars: dict[str, Any] = {}
        self.text: list[str] = []

    def run(self, steps: list[dict[str, Any]]) -> str:
        for st in steps:
            if "call" in st:
                _ok, res = self.on_call(st["call"], st.get("args") or {})
                if st.get("save"):
                    self.vars[st["save"]] = res
            elif "text" in st:
                self.text.append(st["text"])
                self.on_text(st["text"])
            elif "text_from" in st:
                t = st.get("prefix", "") + json.dumps(dig(self.vars[st["text_from"]], st["path"]))
                self.text.append(t)
                self.on_text(t)
            elif "sleep" in st:
                time.sleep(float(st["sleep"]))
            elif st.get("spawn_sleeper"):
                # a grandchild in a session/process group of its own, as a CLI's helper can be
                c = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(300)"],
                    **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                       else {"start_new_session": True}))
                log(sleeper=c.pid)
            elif st.get("foreign"):
                self.on_foreign()
                time.sleep(30)
            elif "exit" in st:  # the agent dies mid-turn (a provider disconnect)
                log(exiting=st["exit"])
                os._exit(int(st["exit"]))
        return "\n".join(self.text)


# --- claude ----------------------------------------------------------------------------------
def claude(argv: list[str], sc: dict[str, Any]) -> int:
    if argv[:1] == ["--version"]:
        log(probe="version")
        print(f"{sc.get('version', '2.1.0')} (Claude Code)")
        return 0
    if argv[:2] == ["auth", "status"]:
        log(probe="auth")
        print(json.dumps({"loggedIn": bool(sc.get("auth", True)), "email": "never-read"}))
        return 0 if sc.get("auth", True) else 1
    if sc.get("old_flags") and "--no-session-persistence" in argv:
        print("error: unknown option '--no-session-persistence'", file=sys.stderr)
        return 1
    cfg = json.load(open(argv[argv.index("--mcp-config") + 1], encoding="utf-8"))
    srv = cfg["mcpServers"]["aeroforge"]
    line = sys.stdin.readline()
    log(stdin=json.loads(line))
    if sc.get("before_mcp"):
        Runner(None, lambda t: None, None, lambda: None).run(sc["before_mcp"])  # type: ignore[arg-type]
    mcp = Mcp(srv["command"], srv["args"])
    log(mcp_ready=True)
    foreign = any(s.get("foreign") for s in sc["steps"])
    out = sys.stdout

    def emit(ev: dict[str, Any]) -> None:
        out.write(json.dumps(ev) + "\n")
        out.flush()

    tools = [f"mcp__aeroforge__{t}" for t in mcp.tools] + (["Bash"] if foreign else [])
    emit({"type": "system", "subtype": "init", "tools": tools, "model": "fake"})

    def on_call(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        emit({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t", "name": f"mcp__aeroforge__{name}", "input": args}]}})
        return mcp.call(name, args)

    r = Runner(mcp, lambda t: emit({"type": "assistant", "message": {"content": [
        {"type": "text", "text": t}]}}), on_call, lambda: None)
    final = r.run(sc["steps"])
    emit({"type": "result", "subtype": "success", "is_error": False, "result": final})
    mcp.close()
    return 0


# --- codex -----------------------------------------------------------------------------------
def codex(argv: list[str], sc: dict[str, Any]) -> int:
    if argv[:1] == ["--version"]:
        log(probe="version")
        print(f"codex-cli {sc.get('version', '0.177.0')}")
        return 0
    if argv[:2] == ["exec", "--help"]:
        log(probe="exec-help")
        flags = sc.get("codex_help_flags", ["--json", "--ignore-user-config", "--ignore-rules",
                                             "--ephemeral", "--skip-git-repo-check",
                                             "--sandbox", "--config", "--model"])
        print("Run Codex non-interactively\n\nOptions:")
        for f in flags:
            print(f"      {f}")
        return 0
    if argv[:2] == ["login", "status"]:
        log(probe="auth")
        print("Logged in using ChatGPT" if sc.get("auth", True) else "Not logged in")
        return 0 if sc.get("auth", True) else 1
    if "mcp" in argv and "list" in argv:
        print(json.dumps(sc.get("user_servers", [])))
        return 0
    conf: dict[str, str] = {}
    for i, a in enumerate(argv):
        if a == "--config":
            k, _, v = argv[i + 1].partition("=")
            conf[k] = v
    log(config=conf)
    prompt = sys.stdin.read()
    log(stdin=prompt[:200])
    mcp = Mcp(json.loads(conf["mcp_servers.aeroforge.command"]),
              json.loads(conf["mcp_servers.aeroforge.args"]))

    def emit(ev: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(ev) + "\n")
        sys.stdout.flush()

    emit({"type": "thread.started", "thread_id": "th"})
    emit({"type": "turn.started"})

    def on_call(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
        item = {"id": "i", "type": "mcp_tool_call", "server": "aeroforge", "tool": name,
                "arguments": args, "status": "in_progress"}
        emit({"type": "item.started", "item": item})
        ok, res = mcp.call(name, args)
        emit({"type": "item.completed", "item": {**item, "status": "completed"}})
        return ok, res

    r = Runner(mcp, lambda t: emit({"type": "item.completed", "item": {
        "id": "m", "type": "agent_message", "text": t}}), on_call,
        lambda: emit({"type": "item.started", "item": {
            "id": "c", "type": "command_execution", "command": "cat /etc/hosts"}}))
    r.run(sc["steps"])
    emit({"type": "turn.completed", "usage": {}})
    mcp.close()
    return 0


# --- opencode --------------------------------------------------------------------------------
def opencode(argv: list[str], sc: dict[str, Any]) -> int:
    version = sc.get("version", "1.0.0")
    if argv[:1] == ["--version"]:
        log(probe="version")
        print(version if not version.startswith("2") else f"opencode v{version}")
        return 0
    if argv[:2] == ["serve", "--help"]:
        log(probe="serve-help")
        print("USAGE\n  opencode serve [flags]\n\nFLAGS")
        for f in sc.get("serve_help_flags", ["--hostname", "--port", "--cors"]):
            print(f"  {f} string")
        return 0
    assert argv[0] == "serve"
    if version.split(".")[0] == "2":
        return opencode2(argv, sc, version)
    port = int(next(a for a in argv if a.startswith("--port=")).split("=", 1)[1])
    password = os.environ["OPENCODE_SERVER_PASSWORD"]
    config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
    log(config=config)
    cmd = config["mcp"]["aeroforge"]["command"]
    want = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
    subscribers: list[queue.Queue[dict[str, Any] | None]] = []
    state: dict[str, Any] = {}

    def publish(ev: dict[str, Any]) -> None:
        for q in list(subscribers):
            q.put(ev)

    def idle() -> None:  # OpenCode 1.x: after the session's last delta
        publish({"type": "session.status",
                 "properties": {"sessionID": "ses_1", "status": {"type": "idle"}}})
        publish({"type": "session.idle", "properties": {"sessionID": "ses_1"}})

    def release() -> None:
        """Publish the deltas held back by ``hold_last``, then the idle events."""
        held, state["held"] = state.get("held") or [], None
        log(released=len(held))
        for ev in held:
            publish(ev)
        idle()

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a: Any) -> None:
            pass

        def _auth(self) -> bool:
            if self.headers.get("Authorization") != want:
                self.send_response(401)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return False
            return True

        def _json(self, code: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()

        def do_GET(self) -> None:
            if not self._auth():
                return
            if self.path == "/event":
                q: queue.Queue[dict[str, Any] | None] = queue.Queue()
                subscribers.append(q)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"type":"server.connected","properties":{}}\n\n')
                self.wfile.flush()
                state["sse"] = True
                while True:
                    ev = q.get()
                    if ev is None:
                        return
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                    self.wfile.flush()
            self._json(404, {})

        def do_DELETE(self) -> None:
            if not self._auth():
                return
            if state.get("held") is not None and sc.get("release") == "on_delete":
                release()
                time.sleep(0.3)  # the client reads the stream while it waits for this reply
            self._json(200, True)

        def do_POST(self) -> None:
            if not self._auth():
                return
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/session":
                log(session_create=body, directory=self.headers.get("x-opencode-directory"))
                self._json(200, {"id": "ses_1"})
                return
            if self.path.endswith("/message"):
                log(message=body.get("model"))
                for _ in range(50):
                    if state.get("sse"):
                        break
                    time.sleep(0.05)
                mcp = Mcp(cmd[0], cmd[1:])
                parts: list[dict[str, Any]] = []
                # ``hold_last: N`` (#260): the last N text deltas are published only after the
                # message response, as when the response overtakes them on the wire
                # (``release``: "after_response", ``release_delay`` s later; "on_delete", when
                # the session is deleted; "never"). ``stream_text: false``: no deltas at all.
                n_text = sum(1 for st in sc["steps"] if "text" in st or "text_from" in st)
                first_held = n_text - int(sc.get("hold_last", 0))
                held: list[dict[str, Any]] = []
                sent = [0]
                publish({"type": "session.status",
                         "properties": {"sessionID": "ses_1", "status": {"type": "busy"}}})

                def on_text(t: str) -> None:
                    pid = f"p{len(parts)}"
                    ev = {"type": "message.part.delta", "properties": {
                        "sessionID": "ses_1", "messageID": "msg", "partID": pid,
                        "field": "text", "delta": t}}
                    if sc.get("stream_text", True):
                        if sent[0] >= first_held:
                            held.append(ev)
                        else:
                            publish(ev)
                    sent[0] += 1
                    parts.append({"id": pid, "type": "text", "text": t})

                def on_call(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
                    part = {"type": "tool", "tool": f"aeroforge_{name}",
                            "state": {"status": "running"}}
                    publish({"type": "message.part.updated", "properties": {"part": part}})
                    ok, res = mcp.call(name, args)
                    parts.append({**part, "state": {"status": "completed"}})
                    return ok, res

                def on_foreign() -> None:
                    publish({"type": "message.part.updated", "properties": {"part": {
                        "type": "tool", "tool": "bash", "state": {"status": "running"}}}})

                Runner(mcp, on_text, on_call, on_foreign).run(sc["steps"])
                mcp.close()
                if not held:
                    idle()
                    self._json(200, {"info": {"id": "msg"}, "parts": parts})
                    return
                state["held"] = held
                log(holding=len(held))
                self._json(200, {"info": {"id": "msg"}, "parts": parts})
                if sc.get("release") == "after_response":  # not on this connection's thread:
                    # the client's next request may reuse the connection
                    threading.Timer(float(sc.get("release_delay", 0.2)), release).start()
                return
            self._json(404, {})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    print(f"opencode server listening on http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()
    return 0


def opencode2(argv: list[str], sc: dict[str, Any], version: str) -> int:
    """The OpenCode 2.x server API (``@opencode/protocol`` 2.4.5 shapes)."""
    from urllib.parse import parse_qs, urlsplit

    port = int(next(a for a in argv if a.startswith("--port=")).split("=", 1)[1])
    password = os.environ["OPENCODE_PASSWORD"]
    log(v2_env={"has_1x_password": "OPENCODE_SERVER_PASSWORD" in os.environ,
                "config": os.environ.get("OPENCODE_CONFIG_CONTENT")})
    want = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
    subscribers: list[queue.Queue[dict[str, Any] | None]] = []
    state: dict[str, Any] = {"mcp": {}, "replies": {}}
    seq = [0]

    def publish(type_: str, data: dict[str, Any]) -> None:
        seq[0] += 1
        ev = {"id": f"evt_{seq[0]}", "created": time.time(), "type": type_, "data": data}
        for q in list(subscribers):
            q.put(ev)

    def run_session(sid: str) -> None:
        cfg = state["mcp"].get("aeroforge")
        mcp = Mcp(cfg["command"][0], cfg["command"][1:])
        msg = "msg_1"
        texts: list[str] = []
        publish("session.execution.started", {"sessionID": sid})

        def on_text(t: str) -> None:
            ordinal = len(texts)
            publish("session.text.started", {"sessionID": sid, "assistantMessageID": msg,
                                             "ordinal": ordinal})
            publish("session.text.delta", {"sessionID": sid, "assistantMessageID": msg,
                                           "ordinal": ordinal, "delta": t})
            publish("session.text.ended", {"sessionID": sid, "assistantMessageID": msg,
                                           "ordinal": ordinal, "text": t})
            texts.append(t)

        def on_call(name: str, args: dict[str, Any]) -> tuple[bool, Any]:
            tid = f"call_{name}"
            base = {"sessionID": sid, "assistantMessageID": msg, "id": tid}
            publish("session.tool.input.started", {**base, "name": f"aeroforge_{name}"})
            publish("session.tool.called", {**base, "input": args, "executed": True})
            ok, res = mcp.call(name, args)
            publish("session.tool.success", {**base, "content": [{"type": "text", "text": "ok"}],
                                             "executed": True})
            return ok, res

        def on_foreign() -> None:
            if sc.get("foreign_as") == "permission":
                publish("permission.asked", {"id": "per_1", "sessionID": sid, "action": "bash",
                                             "resources": ["cat /etc/hosts"]})
            elif sc.get("foreign_as") == "session_text":  # another session's harmless text
                publish("session.text.delta", {"sessionID": "ses_other",
                                               "assistantMessageID": "m9", "ordinal": 0,
                                               "delta": "hi"})
            elif sc.get("foreign_as") == "session_permission":
                publish("permission.asked", {"id": "per_9", "sessionID": "ses_other",
                                             "action": "bash", "resources": ["id"]})
            else:
                publish("session.tool.input.started", {"sessionID": sid,
                                                       "assistantMessageID": msg,
                                                       "id": "call_bash", "name": "bash"})

        try:
            Runner(mcp, on_text, on_call, on_foreign).run(sc["steps"])
            publish("session.execution.succeeded", {"sessionID": sid})
        finally:
            mcp.close()

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a: Any) -> None:
            pass

        def _auth(self) -> bool:
            if self.headers.get("Authorization") != want:
                self._json(401, {"_tag": "UnauthorizedError"})
                return False
            return True

        def _json(self, code: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> Any:
            n = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self) -> None:
            if not self._auth():
                return
            path = urlsplit(self.path).path
            if path == "/api/info":
                self._json(200, {"version": version, "pid": os.getpid(), "urls": [],
                                 "paths": {"tmp": "/tmp"}})
                return
            if path == "/api/event":
                q: queue.Queue[dict[str, Any] | None] = queue.Queue()
                subscribers.append(q)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                hello = {"id": "evt_0", "type": "server.connected", "data": {"stream": "s"}}
                self.wfile.write(f"data: {json.dumps(hello)}\n\n".encode())
                self.wfile.flush()
                while True:
                    ev = q.get()
                    if ev is None:
                        return
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                    self.wfile.flush()
            self._json(404, {})

        def do_PUT(self) -> None:
            if not self._auth():
                return
            u = urlsplit(self.path)
            if u.path.startswith("/api/experimental/mcp/"):
                name = u.path.rsplit("/", 1)[1]
                body = self._body()
                log(mcp_add={"name": name, "query": parse_qs(u.query), "config": body["config"]})
                state["mcp"][name] = body["config"]
                self._json(200, {"data": {"status": "connected"}})
                return
            self._json(404, {})

        def do_DELETE(self) -> None:
            if not self._auth():
                return
            log(delete=urlsplit(self.path).path)
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            if not self._auth():
                return
            path = urlsplit(self.path).path
            body = self._body()
            if path == "/api/session":
                log(session_create=body)
                if sc.get("early_event"):  # our session's event before the create reply
                    publish("session.updated", {"sessionID": "ses_2x", "title": "t"})
                    time.sleep(0.2)
                self._json(200, {"data": {"id": "ses_2x"}})
                return
            m = re.match(r"^/api/session/([^/]+)/prompt$", path)
            if m:
                log(prompt=body)
                self._json(200, {"data": {"id": "msg_user"}})
                threading.Thread(target=run_session, args=(m.group(1),), daemon=True).start()
                return
            m = re.match(r"^/api/session/([^/]+)/permission/([^/]+)/reply$", path)
            if m:
                log(permission_reply=body)
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.endswith("/interrupt"):
                log(interrupt=path)
                self._json(200, {"interrupted": True})
                return
            self._json(404, {})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.daemon_threads = True
    print(f"opencode server listening on http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()
    return 0


# --- agy (ACP) -------------------------------------------------------------------------------
def agy(argv: list[str], sc: dict[str, Any]) -> int:
    if argv[:1] == ["--version"]:
        log(probe="version")
        print(sc.get("version", "1.2.3"))
        return 0
    if argv[:2] == ["acp", "--help"]:
        log(probe="acp-help")
        print("usage: agy acp [flags]")
        for f in sc.get("acp_help_flags", ["--sandbox", "--disable-telemetry",
                                            "--app-data-dir"]):
            print(f"  {f}")
        return 0
    assert argv[:1] == ["acp"]
    return acp_agent(sc)


def gemini(argv: list[str], sc: dict[str, Any]) -> int:
    if argv[:1] == ["--version"]:
        log(probe="version")
        print(sc.get("version", "0.73.0"))
        return 0
    if argv[:1] == ["--help"]:
        log(probe="help")
        print("Usage: gemini [options]")
        for f in sc.get("gemini_help_flags", [
                "--model", "--acp", "--experimental-acp", "--policy", "--admin-policy",
                "--allowed-mcp-server-names", "--extensions"]):
            print(f"  {f}")
        return 0
    assert "--acp" in argv or "--experimental-acp" in argv
    settings = os.environ.get("GEMINI_CLI_SYSTEM_SETTINGS_PATH")
    policies = [argv[i + 1] for i, a in enumerate(argv) if a in ("--policy", "--admin-policy")]
    log(gemini_settings=json.load(open(settings, encoding="utf-8")) if settings else None,
        gemini_policies=[open(p, encoding="utf-8").read() for p in policies])
    return acp_agent(sc)


def acp_agent(sc: dict[str, Any]) -> int:
    out_lock = threading.Lock()
    pending: dict[int, Any] = {}
    incoming: queue.Queue[dict[str, Any]] = queue.Queue()
    nid = [1000]

    def send(msg: dict[str, Any]) -> None:
        with out_lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
            sys.stdout.flush()

    def reader() -> None:
        for line in sys.stdin:
            msg = json.loads(line)
            if "method" in msg:
                incoming.put(msg)
            else:
                pending[int(msg["id"])] = msg

    def request(method: str, params: dict[str, Any]) -> Any:
        nid[0] += 1
        i = nid[0]
        send({"id": i, "method": method, "params": params})
        while i not in pending:
            time.sleep(0.01)
        return pending.pop(i).get("result")

    threading.Thread(target=reader, daemon=True).start()
    mcp: Mcp | None = None
    sid = "sess-1"
    while True:
        msg = incoming.get()
        m, p, rid = msg["method"], msg.get("params") or {}, msg.get("id")
        if m == "initialize":
            log(client_capabilities=p.get("clientCapabilities"))
            send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {}}})
        elif m == "session/new":
            if not sc.get("auth", True):
                send({"id": rid, "error": {"code": -32000, "message": "Authentication required"}})
                continue
            srv = p["mcpServers"][0]
            log(mcp_servers=p["mcpServers"], cwd=p.get("cwd"))
            mcp = Mcp(srv["command"], srv["args"])
            send({"id": rid, "result": {"sessionId": sid}})
            if sc.get("early_update"):  # as Gemini CLI: commands right after session/new
                send({"method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "available_commands_update", "availableCommands": []}}})
        elif m == "session/set_model":
            send({"id": rid, "result": {}})
        elif m == "session/prompt":
            assert mcp is not None
            client = mcp

            def update(u: dict[str, Any]) -> None:
                send({"method": "session/update", "params": {"sessionId": sid, "update": u}})

            def on_call(name: str, args: dict[str, Any], client: Mcp = client) -> tuple[bool, Any]:
                title = f"{name} (aeroforge MCP server)"
                update({"sessionUpdate": "tool_call", "toolCallId": name, "title": title,
                        "kind": "other", "status": "pending", "rawInput": args})
                if sc.get("ask_permission"):  # the agent's own settings ask before MCP tools
                    perm = request("session/request_permission", {
                        "sessionId": sid, "toolCall": {"toolCallId": name, "title": title,
                                                       "kind": "other", "rawInput": args},
                        "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                                    {"optionId": "no", "name": "Reject", "kind": "reject_once"}]})
                    log(permission=perm)
                    if (perm or {}).get("outcome", {}).get("optionId") != "allow":
                        update({"sessionUpdate": "tool_call_update", "toolCallId": name,
                                "status": "failed"})
                        return False, {"error": "permission refused"}
                ok, res = client.call(name, args)
                update({"sessionUpdate": "tool_call_update", "toolCallId": name, "title": title,
                        "status": "completed"})
                return ok, res

            def on_foreign() -> None:
                how = sc.get("foreign_as")
                if how == "session_text":  # another session's harmless text
                    send({"method": "session/update", "params": {
                        "sessionId": "sess-other", "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "hi"}}}})
                elif how == "session_permission":  # a valid-looking call, another session
                    perm = request("session/request_permission", {
                        "sessionId": "sess-other", "toolCall": {
                            "toolCallId": "f", "title": "list_projects", "kind": "other",
                            "rawInput": {}},
                        "options": [{"optionId": "allow", "name": "Allow",
                                     "kind": "allow_once"}]})
                    log(permission=perm)
                else:
                    update({"sessionUpdate": "tool_call", "toolCallId": "f",
                            "title": "Read /etc/hosts", "kind": "read", "status": "pending"})

            Runner(client, lambda t: update({"sessionUpdate": "agent_message_chunk",
                                          "content": {"type": "text", "text": t}}),
                   on_call, on_foreign).run(sc["steps"])
            send({"id": rid, "result": {"stopReason": "end_turn"}})
        elif rid is not None:
            send({"id": rid, "error": {"code": -32601, "message": "unknown"}})


def main(name: str) -> None:
    sc = script()
    argv = sys.argv[1:]
    log(cli=name, argv=argv, env_keys=sorted(os.environ), cwd=os.getcwd(),
        agent_context=os.environ.get("AEROFORGE_AGENT_CONTEXT"))
    fn = {"claude": claude, "codex": codex, "opencode": opencode, "agy": agy,
          "gemini": gemini}[
        re.sub(r"\.(exe|cmd)$", "", name)]
    sys.exit(fn(argv, sc))
