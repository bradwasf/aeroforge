"""Request guard and API token for the local HTTP API (DNS rebinding, CSRF, other local users).

The API listens on loopback only, but loopback is reachable by every local process of every
OS user and, through the user's browser, by any web page. This module closes those paths:

* **Host allow-list** (DNS rebinding): a rebound page's requests carry its own host name, so
  only ``127.0.0.1:<port>``, ``localhost:<port>`` and ``[::1]:<port>`` for the configured
  port are served, plus the hosts of the configured UI origins (the web IDE's dev server
  proxies ``/api`` with the browser's ``Host``). Anything else gets **421**, a missing or
  repeated ``Host`` **400**. Applies to HTTP and the WebSocket.
* **Origin allow-list** (CSRF, cross-site WebSocket): a request carrying an ``Origin`` that is
  not one of the configured UI origins (including ``null``) gets **403**. Browsers always
  send ``Origin`` on cross-origin requests and on WebSocket handshakes. A request without
  ``Origin`` (CLI, scripts) is accepted only together with a valid token, which every
  non-public endpoint requires anyway.
* **Per-start token** (other local users and processes): ``secrets.token_urlsafe(32)``,
  required as ``Authorization: Bearer <token>`` on every endpoint except the public ones
  (:data:`PUBLIC_PATHS`), compared with :func:`hmac.compare_digest`. The WebSocket takes it in
  the ``Sec-WebSocket-Protocol`` offer (``aeroforge.v1, aeroforge.token.<token>``), because
  browsers cannot set headers on a WebSocket, and never in the URL (URLs end up in logs and
  history). Missing or wrong → **401**.
* **JSON only**: a request body must be ``application/json`` (**415** otherwise), whatever
  the FastAPI version does with untyped bodies.
* **Body size**: ``Content-Length`` or the streamed body above ``max_body_bytes`` → **413**.

The token is written to ``<state dir>/server/api-token-<port>`` with mode 0600 at creation
(``os.open`` with ``O_CREAT | O_EXCL | O_NOFOLLOW``), so it is never readable by other users,
not even briefly. The state directory is per user and separate from the project home, so no
agent tool (which only sees project data) returns its path. On Windows the mode bits are not
enforced; the file relies on the per-user profile ACL of ``%LOCALAPPDATA%``.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_MAX_BODY_BYTES",
    "PUBLIC_PATHS",
    "TOKEN_SUBPROTOCOL_PREFIX",
    "WS_SUBPROTOCOL",
    "LocalApiGuard",
    "allowed_hosts",
    "launch_url",
    "new_token",
    "read_token",
    "remove_token_file",
    "state_dir",
    "token_file",
    "write_token_file",
]

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

#: Default request-body limit (10 MiB). Model documents are far smaller (kilobytes).
DEFAULT_MAX_BODY_BYTES = 10 * 1024 * 1024
#: Paths served without a token (still Host-checked). No project data.
PUBLIC_PATHS = frozenset({"/api/health", "/openapi.json", "/docs", "/docs/oauth2-redirect",
                          "/redoc"})
#: WebSocket subprotocol the server selects; the token rides in a second offered entry.
WS_SUBPROTOCOL = "aeroforge.v1"
TOKEN_SUBPROTOCOL_PREFIX = "aeroforge.token."
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


# =========================================================================================
# token and its file
# =========================================================================================
def new_token() -> str:
    """A fresh API token (256 bits from :mod:`secrets`, URL-safe base64)."""
    return secrets.token_urlsafe(32)


def state_dir() -> Path:
    """Per-user AeroForge state directory (not the project home).

    ``$AEROFORGE_STATE_DIR`` if set; else ``%LOCALAPPDATA%\\AeroForge`` on Windows,
    ``~/Library/Application Support/AeroForge`` on macOS, ``$XDG_STATE_HOME/aeroforge`` or
    ``~/.local/state/aeroforge`` elsewhere.
    """
    env = os.environ.get("AEROFORGE_STATE_DIR")
    if env:
        return Path(env).expanduser()
    home = Path.home()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "AeroForge"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "AeroForge"
    xdg = os.environ.get("XDG_STATE_HOME")
    return (Path(xdg) if xdg else home / ".local" / "state") / "aeroforge"


def token_file(port: int, base: Path | None = None) -> Path:
    """``<state dir>/server/api-token-<port>``."""
    return (base if base is not None else state_dir()) / "server" / f"api-token-{int(port)}"


def write_token_file(path: Path, token: str) -> None:
    """Create ``path`` holding ``token``, owner-only (0600) from the moment it exists.

    Any previous file is removed first; the new one is created with ``O_EXCL`` (and
    ``O_NOFOLLOW`` where available), so a planted file or symlink is never written through.
    The parent directory is created owner-only (0700) on POSIX.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(path.parent, 0o700)  # mkdir's mode is masked by umask; we own this dir
    path.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if os.name != "nt" and os.fstat(fd).st_mode & 0o077:
            raise PermissionError(f"{path} was created group/world-accessible")
        os.write(fd, (token + "\n").encode("ascii"))
    finally:
        os.close(fd)


def remove_token_file(path: Path, token: str) -> None:
    """Delete ``path`` if it still holds ``token`` (best effort, at shutdown), and the
    ``aeroforge ui`` redirect page for the same port if it carries that token."""
    try:
        if path.read_text(encoding="ascii").strip() == token:
            path.unlink()
    except OSError:
        pass
    page = path.with_name(path.name.replace("api-token-", "open-ui-") + ".html")
    try:
        if token in page.read_text(encoding="utf-8"):
            page.unlink()
    except OSError:
        pass


def read_token(port: int, base: Path | None = None) -> str:
    """Read the running server's token (for human-facing clients such as ``aeroforge ui``).

    Refuses inside an AI-agent process (MCP server, anything started with
    ``AEROFORGE_AGENT_CONTEXT=1``) and, on POSIX, refuses a file that other users could read
    or that belongs to another user.
    """
    from aeroforge.project.authority import in_agent_context

    if in_agent_context():
        raise PermissionError("the API token is not available to AI-agent processes")
    path = token_file(port, base)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        if os.name != "nt":
            st = os.fstat(fd)
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise PermissionError(f"{path} must be owned by you with mode 0600")
        with os.fdopen(fd, "r", encoding="ascii") as fh:
            fd = -1
            return fh.read().strip()
    finally:
        if fd >= 0:
            os.close(fd)


def launch_url(ui_origin: str, token: str) -> str:
    """One-time UI launch URL: the token travels in the fragment, which browsers never send
    to a server; the UI moves it to sessionStorage and strips it (see docs/api.md)."""
    return f"{ui_origin.rstrip('/')}/#token={token}"


# =========================================================================================
# guard middleware
# =========================================================================================
def allowed_hosts(port: int, origins: Iterable[str]) -> frozenset[str]:
    """Exact ``Host`` header values served: loopback names on ``port`` plus UI origin hosts."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    for o in origins:
        netloc = urlsplit(o).netloc.lower()
        if netloc:
            hosts.add(netloc)
    return frozenset(hosts)


def _header(scope: Scope, name: bytes) -> list[str]:
    return [v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == name]


def _error_body(code: str, message: str) -> bytes:
    return json.dumps({"error": {"code": code, "message": message, "details": None}}).encode()


class LocalApiGuard:
    """Pure ASGI middleware enforcing the checks in the module docstring (in this order:
    Host, declared body size, Origin, token, streamed body size, content type)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        token: str,
        hosts: Iterable[str],
        origins: Iterable[str],
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        public_paths: Iterable[str] = PUBLIC_PATHS,
    ) -> None:
        if not token:
            raise ValueError("an API token is required")
        self.app = app
        self._token = token.encode("ascii")
        self.hosts = frozenset(h.lower() for h in hosts)
        self.origins = frozenset(origins)
        self.max_body_bytes = int(max_body_bytes)
        self.public = frozenset(public_paths)

    # --- checks --------------------------------------------------------------------------
    def _host_error(self, scope: Scope) -> tuple[int, str, str] | None:
        host = _header(scope, b"host")
        if len(host) != 1:
            return 400, "bad_host", "exactly one Host header is required"
        if host[0].strip().lower() not in self.hosts:
            return 421, "bad_host", "this server answers only for its loopback address"
        return None

    def _origin_error(self, scope: Scope) -> tuple[int, str, str] | None:
        origin = _header(scope, b"origin")
        if len(origin) > 1 or (origin and origin[0] not in self.origins):
            return 403, "forbidden_origin", "requests from this origin are not allowed"
        return None

    def _token_ok(self, presented: str | None) -> bool:
        if not presented:
            return False
        try:
            raw = presented.encode("ascii")
        except UnicodeEncodeError:
            return False
        return hmac.compare_digest(raw, self._token)

    def _bearer(self, scope: Scope) -> str | None:
        auth = _header(scope, b"authorization")
        if len(auth) != 1:
            return None
        scheme, _, value = auth[0].partition(" ")
        return value.strip() if scheme.lower() == "bearer" else None

    def _ws_token(self, scope: Scope) -> str | None:
        for proto in scope.get("subprotocols") or []:
            if proto.startswith(TOKEN_SUBPROTOCOL_PREFIX):
                return proto[len(TOKEN_SUBPROTOCOL_PREFIX):]
        return self._bearer(scope)

    # --- ASGI ----------------------------------------------------------------------------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            await self._http(scope, receive, send)
        elif scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        err = self._host_error(scope)
        if err:
            return await self._reject(send, *err)
        method = scope["method"].upper()
        if method in _BODY_METHODS:
            length = _header(scope, b"content-length")
            if length:
                try:
                    declared = int(length[0])
                except ValueError:
                    return await self._reject(send, 400, "bad_request", "invalid Content-Length")
                if declared > self.max_body_bytes:
                    return await self._reject(send, *self._too_large())
        # Origin and token before reading any body: an unauthenticated client never makes the
        # server buffer its upload.
        public = scope["path"] in self.public and method in ("GET", "HEAD")
        if not public and method != "OPTIONS":
            err = self._origin_error(scope)
            if err:
                return await self._reject(send, *err)
            if not self._token_ok(self._bearer(scope)):
                return await self._reject(
                    send, 401, "unauthorized",
                    "missing or invalid API token (Authorization: Bearer <token>)",
                    {"www-authenticate": 'Bearer realm="aeroforge"'},
                )
        body = b""
        if method in _BODY_METHODS:
            chunks: list[bytes] = []
            size = 0
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                size += len(chunk)
                if size > self.max_body_bytes:
                    return await self._reject(send, *self._too_large())
                chunks.append(chunk)
                if not msg.get("more_body", False):
                    break
            body = b"".join(chunks)
        if body:
            ctype = _header(scope, b"content-type")
            media = ctype[0].split(";", 1)[0].strip().lower() if len(ctype) == 1 else ""
            if media != "application/json":
                return await self._reject(
                    send, 415, "unsupported_media_type", "request bodies must be application/json"
                )
        if method not in _BODY_METHODS:
            return await self.app(scope, receive, send)

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _too_large(self) -> tuple[int, str, str]:
        return 413, "payload_too_large", f"request body exceeds {self.max_body_bytes} bytes"

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        err = self._host_error(scope) or self._origin_error(scope)
        if err is None and not self._token_ok(self._ws_token(scope)):
            err = (401, "unauthorized", "missing or invalid API token")
        if err is None:
            return await self.app(scope, receive, send)
        # Refuse the handshake. Use an HTTP denial response if the server supports it
        # (ASGI "websocket.http.response"); otherwise close (the client sees HTTP 403).
        await receive()  # websocket.connect
        if err[0] != 403 and "websocket.http.response" in (scope.get("extensions") or {}):
            body = _error_body(err[1], err[2])
            await send({"type": "websocket.http.response.start", "status": err[0],
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "websocket.http.response.body", "body": body})
            return
        await send({"type": "websocket.close", "code": 1008})

    @staticmethod
    async def _reject(
        send: Send, status: int, code: str, message: str, extra: dict[str, str] | None = None
    ) -> None:
        body = _error_body(code, message)
        headers = [(b"content-type", b"application/json"),
                   (b"content-length", str(len(body)).encode())]
        headers += [(k.encode(), v.encode()) for k, v in (extra or {}).items()]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
