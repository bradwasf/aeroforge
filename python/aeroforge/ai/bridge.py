"""Loopback tool bridge between an agent's MCP server and the running AeroForge service.

An agent CLI gets exactly one MCP server: AeroForge's own stdio entry point,
``aeroforge-mcp --bridge <file>`` (:mod:`aeroforge.mcp.server`). In bridge mode that process
holds no service of its own: it forwards ``tools/list`` and ``tools/call`` to this bridge,
which dispatches them to the chat's :class:`~aeroforge.service.tools.AgentGateway` *inside the
service process*. So every agent action goes through the same gateway, tier checks, run queue,
memory budget, event bus and session accounting as the rest of AeroForge.

Security:

* binds ``127.0.0.1`` on an ephemeral port;
* every request carries ``Authorization: Bearer <per-chat token>`` (32 random bytes, compared
  in constant time); a token maps to exactly one gateway and is revoked when the turn ends;
* the ``Host`` header must be ``127.0.0.1:<port>`` and requests with an ``Origin`` header are
  refused (no browser can drive it), bodies are capped at 4 MiB;
* bodies are read by ``Content-Length`` only (at most ``MAX_BODY``); any ``Transfer-Encoding``
  is refused with 400 and the connection closed;
* the token reaches the MCP server through a 0600 file in a private temporary folder whose
  *path* is the only thing on any command line.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import socket
import stat
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from aeroforge.service.errors import ServiceError
from aeroforge.service.tools import AgentGateway

__all__ = ["BridgeGateway", "RemoteServiceError", "ToolBridge", "read_bridge_file"]

log = logging.getLogger("aeroforge.ai")
MAX_BODY = 4 * 1024 * 1024
#: How long, and for how many bytes, a refused request's unread rest is drained after its answer
#: (:meth:`_Handler._linger_close`): a client sends its body at loopback speed, so a few seconds
#: cover any body up to twice ``MAX_BODY``; past either bound the socket is closed as it is.
LINGER_S = 2.0
LINGER_BYTES = 2 * MAX_BODY


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    bridge: ToolBridge


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        pass  # requests may carry tool arguments; nothing is logged

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if status >= 400:
            # A rejected request's body may be unread; reusing the
            # connection would parse it as the next request line.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)
        if status >= 400:
            self._linger_close()

    def _linger_close(self) -> None:
        """Half-close after a refusal and drain what the client still sends, until it closes
        or :data:`LINGER_S` / :data:`LINGER_BYTES` run out. Closing a socket with unread data
        resets the connection, and the reset can overtake the answer: the client then gets
        a connection error (WinError 10053 on Windows, even for a 2-byte body) instead of its
        401/403/413. After ``shutdown(SHUT_WR)`` the client reads the answer and the end of
        the stream, and closes."""
        sock = self.connection
        try:
            sock.shutdown(socket.SHUT_WR)
            end = time.monotonic() + LINGER_S
            left = LINGER_BYTES
            while left > 0:
                wait = end - time.monotonic()
                if wait <= 0:
                    break
                sock.settimeout(wait)
                chunk = sock.recv(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass  # the client is gone or slow: close as before

    def do_GET(self) -> None:
        self._send(405, {"error": {"code": "method_not_allowed", "message": "POST only"}})

    def do_POST(self) -> None:
        bridge = self.server.bridge
        host = self.headers.get("Host", "")
        if host != f"127.0.0.1:{bridge.port}" or self.headers.get("Origin") is not None:
            self._send(403, {"error": {"code": "forbidden", "message": "bad host or origin"}})
            return
        if self.headers.get("Transfer-Encoding") is not None:
            # Only Content-Length bodies are read; a chunked body would be left on the
            # connection. The 400 closes it.
            self._send(400, {"error": {"code": "unsupported_transfer_encoding",
                                       "message": "Transfer-Encoding is not accepted; send "
                                       "Content-Length"}})
            return
        auth = self.headers.get("Authorization", "")
        gateway = bridge._lookup(auth.removeprefix("Bearer ") if auth.startswith("Bearer ")
                                 else "")
        if gateway is None:
            self._send(401, {"error": {"code": "unauthorized", "message": "bad token"}})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self._send(413, {"error": {"code": "too_large", "message": "body too large"}})
            return
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            self._send(400, {"error": {"code": "invalid_json", "message": "invalid JSON"}})
            return
        if self.path == "/v1/tools/list":
            self._send(200, {"tools": [
                {"name": t.name, "description": t.full_description(),
                 "input_schema": t.input_schema(), "read_only": t.read_only}
                for t in gateway.tools()]})
        elif self.path == "/v1/tools/call":
            name = body.get("name")
            args = body.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(args, dict):
                self._send(400, {"error": {"code": "invalid_request",
                                           "message": "name and arguments required"}})
                return
            try:
                result = gateway.call(name, args)
            except ServiceError as e:
                self._send(200, {"ok": False, "error": e.to_dict()})
                return
            except Exception as e:  # a tool bug must not end the agent's session
                log.debug("bridge tool %s failed", name, exc_info=True)
                self._send(200, {"ok": False, "error": {
                    "code": "internal", "message": f"{type(e).__name__}: {e}", "details": None}})
                return
            self._send(200, {"ok": True, "result": result})
        else:
            self._send(404, {"error": {"code": "not_found", "message": "unknown path"}})


class ToolBridge:
    """Process-wide bridge; started on first use, one token per agent turn."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, AgentGateway] = {}
        self._server: _Server | None = None
        self.port = 0

    def _ensure(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            srv = _Server(("127.0.0.1", 0), _Handler)
            srv.bridge = self
            self.port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, name="aeroforge-tool-bridge",
                             daemon=True).start()
            self._server = srv

    @property
    def url(self) -> str:
        self._ensure()
        return f"http://127.0.0.1:{self.port}"

    def register(self, gateway: AgentGateway) -> tuple[str, Callable[[], None]]:
        """A fresh token for ``gateway`` and a function revoking it."""
        self._ensure()
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[token] = gateway

        def revoke() -> None:
            with self._lock:
                self._tokens.pop(token, None)

        return token, revoke

    def _lookup(self, token: str) -> AgentGateway | None:
        if not token:
            return None
        with self._lock:
            for t, g in self._tokens.items():
                if hmac.compare_digest(t.encode(), token.encode()):
                    return g
        return None

    def close(self) -> None:
        with self._lock:
            srv, self._server = self._server, None
            self._tokens.clear()
        if srv is not None:
            srv.shutdown()
            srv.server_close()


# --- the MCP server's side (``aeroforge-mcp --bridge FILE``) -------------------------------
class _RemoteTool:
    def __init__(self, d: dict[str, Any]) -> None:
        self.name = str(d["name"])
        self._description = str(d.get("description", ""))
        self._schema = dict(d.get("input_schema") or {"type": "object"})
        self.read_only = bool(d.get("read_only", False))

    def full_description(self) -> str:
        return self._description

    def input_schema(self) -> dict[str, Any]:
        return self._schema


class RemoteServiceError(ServiceError):
    """An error returned by the bridge (code/message/details as the service sent them)."""

    def __init__(self, err: dict[str, Any]) -> None:
        super().__init__(str(err.get("message", "error")), details=err.get("details"))
        self.code = str(err.get("code", "error"))


class BridgeGateway:
    """Duck-typed :class:`AgentGateway` that forwards to the service's tool bridge."""

    def __init__(self, url: str, token: str, timeout: float = 3700.0) -> None:
        import httpx

        self._http = httpx.Client(base_url=url, timeout=timeout, trust_env=False,
                                  headers={"Authorization": f"Bearer {token}"})

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self._http.post(path, json=body)
        doc = r.json()
        if r.status_code != 200:
            raise RemoteServiceError(doc.get("error") or {"code": "bridge", "message": r.text})
        return doc

    def tools(self) -> list[_RemoteTool]:
        return [_RemoteTool(t) for t in self._post("/v1/tools/list", {})["tools"]]

    def call(self, name: str, arguments: dict[str, Any] | None) -> Any:
        doc = self._post("/v1/tools/call", {"name": name, "arguments": arguments or {}})
        if not doc.get("ok"):
            raise RemoteServiceError(doc.get("error") or {})
        return doc.get("result")


def read_bridge_file(path: str) -> tuple[str, str]:
    """The bridge's URL and token from the bridge file, which must be private to the user:
    no group or other mode bits on POSIX; on Windows a DACL that lets no account but the
    user, the file's owner, SYSTEM and Administrators access it (#215)."""
    if os.name == "nt":
        from aeroforge.portable.winacl import check_private_fd

        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        try:
            check_private_fd(fd, "the bridge file")
        except PermissionError:
            os.close(fd)
            raise SystemExit("aeroforge-mcp: bridge file must not be readable by others") from None
        with os.fdopen(fd, encoding="utf-8") as f:
            doc = json.load(f)
    else:
        st = os.stat(path)
        if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SystemExit("aeroforge-mcp: bridge file must not be readable by others")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    url, token = doc.get("url"), doc.get("token")
    if not (isinstance(url, str) and url.startswith("http://127.0.0.1:") and isinstance(token, str)):
        raise SystemExit("aeroforge-mcp: invalid bridge file")
    return url, token
