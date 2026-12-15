"""FastAPI application: REST under ``/api`` and the ``/api/events`` WebSocket.

The server is a local, single-user process bound to 127.0.0.1. Every authenticated request
acts as the verified human session minted at start-up for the OS user running the server
(identity is never taken from request bodies). Requests must present the per-start API token
and pass the Host/Origin/content-type checks of :mod:`aeroforge.server.security`. AI agents do
not use this API's human endpoints and never receive the token: the built-in assistant
(``/api/assistant/chat``) goes through the agent tool gateway, exactly like the MCP server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from aeroforge.project.fsutil import ProjectWriteError
from aeroforge.project.store import (
    ApprovalIntegrityError,
    LogIntegrityError,
    RevisionNotFoundError,
    RevisionUnreadableError,
)
from aeroforge.server import PORT
from aeroforge.server import schemas as S
from aeroforge.server.security import (
    DEFAULT_MAX_BODY_BYTES,
    EXCHANGE_PATH,
    PUBLIC_PATHS,
    WS_SUBPROTOCOL,
    LaunchCodes,
    LocalApiGuard,
    allowed_hosts,
    launch_url,
    new_token,
    validate_ui_origin,
)
from aeroforge.server.uitree import PinnedUiDir, UiDirReplacedError, UnsafeUiDirError, pin_ui_dir
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ServiceError, from_store_error
from aeroforge.service.identity import HumanSession
from aeroforge.service.importing import GeometryImportOptions

__all__ = ["ALLOWED_ORIGINS", "REPORT_HEADERS", "create_app", "ui_csp"]

#: Default UI origins (the web IDE's dev/preview server). ``create_app(ui_origins=…)`` and
#: ``aeroforge-server --ui-origin`` replace them with other exact loopback origins.
ALLOWED_ORIGINS = ["http://127.0.0.1:47611", "http://localhost:47611"]
ERR = {
    s: {"model": S.ErrorResponse}
    for s in (401, 403, 404, 409, 413, 415, 422, 503)
}
#: Served with report files (HTML/SVG/Markdown/JSON): an opaque-origin sandbox with no
#: script, network or form capability, so a report can never act with API access.
REPORT_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; "
    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}
SECURITY_SCHEME = "apiToken"
#: The geometry-import route; its body limit follows ``AeroForgeService.max_upload_bytes``.
IMPORT_ROUTE = r"/api/projects/[^/]+/imports"


def import_body_limit(max_upload_bytes: int, files: int = 1) -> int:
    """Request-body limit of the import route: the base64 size of ``max_upload_bytes``
    (4 characters per 3 bytes, padded per file) plus 1 MiB for names, options and JSON."""
    return 4 * (-(-max_upload_bytes // 3) + files) + 1024 * 1024
#: Never cache responses that carry a launch code or the token.
NO_STORE = {"Cache-Control": "no-store"}


#: Media types of the UI's own files, fixed instead of guessed: :mod:`mimetypes` takes them from
#: the host's configuration (on Windows the registry, where ``.js`` is often ``text/plain`` or
#: ``application/x-javascript``), and with ``nosniff`` a browser refuses a script or style sheet
#: served with a wrong type. The values are what :mod:`mimetypes` itself defaults to (``.map``,
#: which it does not know, as JSON).
UI_MEDIA_TYPES = {".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
                  ".css": "text/css", ".json": "application/json", ".wasm": "application/wasm",
                  ".map": "application/json", ".md": "text/markdown",
                  ".svg": "image/svg+xml", ".ico": "image/x-icon", ".woff2": "font/woff2"}


def ui_csp(host: str) -> str:
    """``Content-Security-Policy`` header for the built web UI served by this app.

    The build policy of ``web/csp.ts`` (no inline script or style, no eval, no external
    origins) plus ``frame-ancestors 'none'``, which only a header can set. ``connect-src``
    allows the page's own origin over http ('self') and its WebSocket origin (``host`` is the
    request's ``Host``, already checked against the allow-list).
    """
    return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            f"font-src 'self'; connect-src 'self' ws://{host}; manifest-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class _UiFiles:
    """The built web UI (``web/dist``) as static files, with security headers.

    Serves the pinned, resolved directory, and checks every file before serving it
    (:meth:`~aeroforge.server.uitree.PinnedUiDir.check`): a replaced directory gets 503,
    a file or directory another user could write gets 403, and a request path that passes
    through a symlink inside the tree gets 404."""

    def __init__(self, pinned: PinnedUiDir) -> None:
        from starlette.exceptions import HTTPException
        from starlette.responses import FileResponse
        from starlette.staticfiles import StaticFiles

        class _PinnedFiles(StaticFiles):
            def file_response(self, full_path: Any, stat_result: Any, scope: Any,
                              status_code: int = 200) -> Any:
                response = super().file_response(full_path, stat_result, scope, status_code)
                media = UI_MEDIA_TYPES.get(Path(full_path).suffix.lower())
                if media is not None and isinstance(response, FileResponse):
                    response.media_type = media
                    response.headers["content-type"] = (
                        f"{media}; charset={response.charset}" if media.startswith("text/")
                        else media)
                return response

            def lookup_path(self, path: str) -> tuple[str, Any]:
                if pinned.passes_symlink(path):
                    return "", None  # no symlinks inside the served tree: 404
                try:
                    full, st = super().lookup_path(path)
                except PermissionError:  # e.g. an ACL denying readsecurity: not 401
                    raise HTTPException(503, "the web UI directory cannot be checked") \
                        from None
                if st is not None:
                    try:
                        pinned.check(full)
                    except UiDirReplacedError:
                        raise HTTPException(503, "the web UI directory was replaced; restart "
                                            "aeroforge-server") from None
                    except UnsafeUiDirError:
                        raise HTTPException(403, "not served: this file or a directory "
                                            "above it could be written by other users") \
                            from None
                    except OSError:
                        raise HTTPException(503, "the web UI directory cannot be checked") \
                            from None
                return full, st

        self.pinned = pinned
        self.files = _PinnedFiles(directory=pinned.path, html=True)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":  # only /api/events is a WebSocket: refuse the rest
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return
        path = scope.get("path", "")
        if _is_api_path(path):
            # an API path or method no route serves reached the UI mount at "/": the API's
            # own 405 or 404, answered with the error envelope (issue #182), never a UI page
            from starlette.exceptions import HTTPException

            app = scope.get("app")
            raise HTTPException(405 if app is not None and _allowed_methods(app, scope)
                                else 404)
        host = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"host"), "")

        async def send_with_headers(msg: Any) -> None:
            if msg["type"] == "http.response.start":
                hdrs = [(k, v) for k, v in msg.get("headers", [])
                        if k.lower() not in (b"content-security-policy", b"cache-control")]
                ctype = next((v for k, v in hdrs if k.lower() == b"content-type"), b"")
                cacheable = msg["status"] < 400 and not ctype.startswith(b"text/html")
                hdrs += [
                    (b"content-security-policy", ui_csp(host.lower()).encode("latin-1")),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                    (b"cache-control", b"public, max-age=3600" if cacheable else b"no-cache"),
                ]
                msg = {**msg, "headers": hdrs}
            await send(msg)

        from starlette.exceptions import HTTPException
        from starlette.responses import PlainTextResponse

        try:
            await self.files(scope, receive, send_with_headers)
        except HTTPException as e:
            # StaticFiles raises for a missing file, a refused path (traversal, symlink out)
            # and a wrong method. Answer here, through the same header wrapper, so an error
            # page carries the UI's CSP, nosniff, Referrer-Policy and COOP like every other
            # static response. StaticFiles raises before it starts a response.
            await PlainTextResponse(str(e.detail), status_code=e.status_code,
                                    headers=e.headers)(scope, receive, send_with_headers)

Rev = Annotated[str | None, Query(description="Revision id or unique prefix (default: head)")]



_END = object()
#: While the agent is silent, a heartbeat line every this many seconds.
CHAT_HEARTBEAT_S = 1.0


async def _chat_lines(assistant: Any, first: dict[str, Any],
                      events: Iterator[dict[str, Any]]) -> AsyncIterator[bytes]:
    """Stream a chat turn's events. The sync event iterator is pumped by a thread, so this
    never blocks the event loop and notices a closed connection while the agent is silent
    (Starlette cancels it on disconnect, and a heartbeat write fails on a dead socket); the
    turn is then cancelled."""
    from aeroforge.ai.assistant import PROVENANCE

    loop = asyncio.get_running_loop()
    q: asyncio.Queue[Any] = asyncio.Queue()
    finished = False

    def pump() -> None:
        # The stream ends with exactly one ``done``, its last event (issue #192): if the events
        # end without one (an exception, or an iterator that just stops), an error and the
        # done are added here; anything after a done (a late event, an exception) is dropped.
        seen_done = first.get("type") == "done"
        try:
            for ev in events:
                if seen_done:
                    continue
                seen_done = isinstance(ev, dict) and ev.get("type") == "done"
                loop.call_soon_threadsafe(q.put_nowait, ev)
        except Exception as e:  # never leave the stream hanging
            if not seen_done:  # after its done the turn is over: nothing more is sent
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(q.put_nowait, {
                        "type": "error", "reason": "internal", "message": type(e).__name__})
        finally:
            with contextlib.suppress(RuntimeError):  # loop closed: nobody is listening
                if not seen_done:
                    loop.call_soon_threadsafe(q.put_nowait, {
                        "type": "done", "ok": False, "provenance": PROVENANCE})
                loop.call_soon_threadsafe(q.put_nowait, _END)

    yield (json.dumps(first, default=str) + "\n").encode()
    threading.Thread(target=pump, name="aeroforge-chat-stream", daemon=True).start()
    try:
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=CHAT_HEARTBEAT_S)
            except TimeoutError:
                yield b'{"type":"heartbeat"}\n'
                continue
            if ev is _END:
                finished = True
                return
            yield (json.dumps(ev, default=str) + "\n").encode()
    finally:
        sid = first.get("session") if isinstance(first, dict) else None
        if not finished and sid:
            with contextlib.suppress(Exception):
                assistant.cancel(sid)


#: Error codes of the HTTPExceptions answered under /api (the router's and the component
#: routes'), see docs/api.md "Conventions".
_HTTP_ERROR_CODES = {400: "invalid_request", 403: "permission_denied", 404: "not_found",
                     405: "method_not_allowed", 409: "conflict", 503: "unavailable"}


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


class _HeadAsGet:
    """HEAD on every GET route under ``/api`` (RFC 9110 9.1: a server that serves GET on a
    resource also serves HEAD on it). The request is served as GET and the response keeps
    its status and header fields but drops its content (RFC 9110 9.3.2). The request's own
    scope is not changed, so the ASGI server still knows it answers a HEAD."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (scope["type"] != "http" or scope.get("method") != "HEAD"
                or not _is_api_path(scope.get("path", ""))):
            await self.app(scope, receive, send)
            return

        async def send_no_content(msg: Any) -> None:
            if msg["type"] == "http.response.body":
                msg = {**msg, "body": b""}
            elif msg["type"] == "http.response.pathsend":  # a file response's zero-copy send
                msg = {"type": "http.response.body", "body": b"", "more_body": False}
            await send(msg)

        await self.app({**scope, "method": "GET"}, receive, send_no_content)


def _allowed_methods(app: Any, scope: Mapping[str, Any]) -> list[str]:
    """Every method some route of ``app`` serves at the request's path (sorted), HEAD
    included wherever GET is served (:class:`_HeadAsGet`)."""
    from starlette.routing import Match, Route

    # a fresh scope: a mount the request went through (the UI at "/") changed root_path
    probe = {"type": "http", "path": scope.get("path", ""), "method": "",
             "root_path": scope.get("app_root_path", "")}
    methods: set[str] = set()
    for route in app.router.routes:
        if isinstance(route, Route) and route.methods:
            match, _ = route.matches(probe)
            if match is not Match.NONE:
                methods |= route.methods
    if "GET" in methods:
        methods.add("HEAD")
    return sorted(methods)

def create_app(
    service: AeroForgeService | None = None,
    *,
    session: HumanSession | None = None,
    assistant: Any = None,
    token: str | None = None,
    port: int = PORT,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ui_origins: Iterable[str] | None = None,
    ui_dir: Path | str | PinnedUiDir | None = None,
    launch_codes: LaunchCodes | None = None,
    component_confirmations: Any = None,
) -> FastAPI:
    """Build the app. ``session`` defaults to the OS user of this process;
    ``assistant`` defaults to an :class:`~aeroforge.ai.Assistant` that detects agent CLIs on
    first use (the server CLI passes one that detects at start-up). ``token`` is the API token every non-public request must present
    (default: a fresh random one, kept in ``app.state.api_token`` for in-process callers);
    ``port`` fixes the accepted ``Host`` headers; ``max_body_bytes`` caps request bodies.

    ``ui_origins`` replaces :data:`ALLOWED_ORIGINS` (exact loopback origins only, see
    :func:`~aeroforge.server.security.validate_ui_origin`); it applies to CORS, the Origin
    check of HTTP requests and of the WebSocket, and the ``Host`` allow-list. ``ui_dir``
    serves a built web UI (``web/dist``) from this app's own origin
    (``http://127.0.0.1:<port>``, ``http://localhost:<port>``), which then joins the UI
    origins and becomes the launch origin. A path is checked and pinned with
    :func:`~aeroforge.server.uitree.pin_ui_dir` (``ValueError`` if another user could write it
    or an ancestor); a :class:`~aeroforge.server.uitree.PinnedUiDir` is used as pinned (the
    server CLI pins the checkout's default ``web/dist`` with the stricter checkout rules). Pass
    ``ui_origins=[]`` with ``ui_dir`` to accept only the app's own origin, as the server CLI
    does when no ``--ui-origin`` is given. ``launch_codes`` issues the one-time codes that
    the UI exchanges for the token (``POST /api/auth/exchange``).

    ``component_confirmations`` is the
    :class:`~aeroforge.components.service_api.ConfirmationBroker` of the component routes
    (``/api/components``): every request that installs, updates or removes software needs a
    one-time confirmation that only its prompt issues (the server CLI passes one that asks on
    its terminal). Without one, those requests are refused; listing, inspecting and verifying
    still work."""
    import aeroforge

    origins = [validate_ui_origin(o) for o in (ALLOWED_ORIGINS if ui_origins is None
                                               else list(ui_origins))]
    if not origins and ui_dir is None:
        raise ValueError("at least one UI origin is required")
    ui_path: Path | None = None
    pinned: PinnedUiDir | None = None
    if ui_dir is not None:
        pinned = ui_dir if isinstance(ui_dir, PinnedUiDir) else pin_ui_dir(ui_dir)
        ui_path = pinned.path
        if not (ui_path / "index.html").is_file():
            raise ValueError(f"{ui_path} has no index.html (build the UI: cd web && npm run build)")
        own = [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
        origins = own + [o for o in origins if o not in own]

    svc = service or AeroForgeService()
    me = session or svc.local_session()
    if assistant is None:
        from aeroforge.ai import Assistant

        assistant = Assistant(svc, detect_on_start=False)

    app = FastAPI(
        # No Swagger UI / ReDoc pages: FastAPI's defaults pull unpinned JavaScript from a CDN
        # (no SRI) onto the API origin, where a user would paste the token (RS1). The
        # machine-readable contract stays at /openapi.json and schemas/openapi.json.
        docs_url=None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        title="AeroForge API",
        version=getattr(aeroforge, "__version__", "0"),
        description="Local engineering API for the AeroForge IDE. Numbers carry SI units, "
        "a provenance class, error bars (null = unquantified) and a validity flag.",
    )
    app.state.service = svc
    app.state.assistant = assistant
    if hasattr(assistant, "close"):  # cancel running agent turns, stop the tool bridge
        app.router.on_shutdown.append(assistant.close)
    app.state.api_token = token = token or new_token()
    codes = launch_codes or LaunchCodes(token)
    app.state.ui_origins = list(origins)
    app.state.launch_origin = origins[0]
    app.state.launch_codes = codes
    # Starlette: the last middleware added is the outermost. CORS wraps the guard so that the
    # UI can read the guard's 401/403/413/415 bodies. HEAD under /api is served as GET inside
    # the guard, which checks a HEAD as it checks a GET.
    app.add_middleware(_HeadAsGet)
    app.add_middleware(
        LocalApiGuard,
        token=token,
        hosts=allowed_hosts(port, origins),
        origins=origins,
        max_body_bytes=max_body_bytes,
        serve_ui=ui_path is not None,
        body_limits=[(IMPORT_ROUTE, lambda: max(max_body_bytes,
                                                import_body_limit(svc.max_upload_bytes)))],
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    _add_security_scheme(app)

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": exc.to_dict()})

    # Typed answers for the project-store errors that project data can trigger, so none is a
    # 500 with a traceback: a write the project refuses (a planted or unusable .lock, a
    # read-only or full file system, an event log that cannot be written),
    # an unreadable revision file, and a revision id that names no revision, as
    # defence in depth behind _open's head check, answered without echoing it;
    # and a damaged or unreadable event log, on which the store fails closed (#18).
    @app.exception_handler(ProjectWriteError)
    @app.exception_handler(RevisionUnreadableError)
    @app.exception_handler(RevisionNotFoundError)
    @app.exception_handler(LogIntegrityError)
    @app.exception_handler(ApprovalIntegrityError)
    async def _store_error(request: Request, exc: Exception) -> JSONResponse:
        e = from_store_error(exc)
        assert e is not None
        return JSONResponse(status_code=e.status, content={"error": e.to_dict()})

    # Every HTTPException under /api answers with the documented {"error": {code, message,
    # details}} body (issue #182): the component routes' own, and the router's 404 (no such
    # route) and 405 (method not routed). Other paths (the served web UI) keep FastAPI's.
    from fastapi.exception_handlers import http_exception_handler
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
        path = request.url.path
        if not _is_api_path(path):
            return await http_exception_handler(request, exc)
        headers = dict(exc.headers or {})  # e.g. WWW-Authenticate
        if exc.status_code == 405:
            # RFC 9110 15.5.6: Allow lists the target resource's supported methods. Starlette
            # lists those of the first route whose path matches; one URL can be served by
            # several routes (GET and PUT /api/settings), so collect them all
            headers = {k: v for k, v in headers.items() if k.lower() != "allow"}
            headers["Allow"] = ", ".join(_allowed_methods(app, request.scope))
        return JSONResponse(status_code=exc.status_code, content={"error": {
            "code": _HTTP_ERROR_CODES.get(exc.status_code, "error"),
            "message": str(exc.detail), "details": None}}, headers=headers)

    from fastapi.exception_handlers import request_validation_exception_handler

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
        if not request.url.path.startswith("/api/components"):
            return await request_validation_exception_handler(request, exc)
        problems = [{"field": ".".join(str(p) for p in e.get("loc", ())),
                     "message": str(e.get("msg", "invalid"))} for e in exc.errors()]
        message = "invalid request: " + "; ".join(
            f"{p['field']}: {p['message']}" for p in problems[:5])
        return JSONResponse(status_code=422, content={"error": {
            "code": "invalid_request", "message": message,
            "details": {"fields": problems}}})

    def run(fn: Any, *a: Any, **kw: Any) -> Any:
        return fn(*a, **kw)

    # --- meta ---------------------------------------------------------------------------
    @app.get("/api/health", response_model=S.Health, tags=["meta"])
    def health() -> Any:
        return svc.health()

    @app.get("/api/solvers", response_model=list[S.SolverOut], tags=["meta"])
    def solvers() -> Any:
        return svc.list_solvers()

    @app.get("/api/node-types", response_model=list[S.NodeTypeInfo], tags=["meta"])
    def node_types() -> Any:
        return svc.list_node_types()

    @app.get("/api/graph-templates", response_model=list[S.TemplateInfo], tags=["meta"])
    def templates() -> Any:
        return svc.list_templates()

    def _with_port(doc: dict[str, Any]) -> dict[str, Any]:
        # the port this server answers on (the desktop app may have fallen back to a free
        # one), shown read-only in Settings → About
        ctx = doc.get("context")
        if isinstance(ctx, dict):
            ctx["api_port"] = port
        return doc

    @app.get("/api/settings", response_model=S.SettingsResponse, tags=["meta"])
    def settings(response: Response) -> Any:
        """Every setting: its description (label, help, unit, bounds, basic/advanced
        placement), its value, overrides and problems; plus the execution settings in force
        and this machine's resources. A saved API key appears only as ``{set, origin}``."""
        response.headers.update(NO_STORE)
        return _with_port(svc.get_settings())

    @app.put("/api/settings", response_model=S.SettingsResponse, responses=ERR, tags=["meta"])
    def update_settings(body: S.SettingsUpdate, response: Response) -> Any:
        """Change settings: ``changes`` by key (with ``expected``, ``reset``, ``repair``,
        ``confirm_loosen``, ``dry_run``), or the legacy ``execution`` block. Human session
        only; errors name each key (422 ``unknown_setting`` / ``invalid_settings``, 409
        ``settings_conflict`` / ``confirmation_required``); nothing is saved unless every
        change is valid."""
        response.headers.update(NO_STORE)
        changes = dict(body.changes or {})
        if body.execution is not None:
            for k, v in body.execution.model_dump(exclude_unset=True).items():
                changes.setdefault(f"execution.{k}", v)
        return _with_port(svc.apply_settings(changes, by=me, expected=body.expected,
                                             confirm_loosen=bool(body.confirm_loosen),
                                             dry_run=bool(body.dry_run),
                                             reset=body.reset or (), repair=body.repair or ()))

    # --- components (solvers and data installed by the component manager) -----------------
    # Behind the same guard as every route (token, Host, Origin, content type). Reading is
    # open to the session; everything that changes installed software is human-only (refused
    # in an AI-agent process) and needs a one-time confirmation from the broker's prompt, bound
    # to the exact request; a licence is accepted only for the terms that prompt showed.
    _components_router(svc, me, component_confirmations, into=app.router)

    @app.get("/api/session", tags=["meta"])
    def whoami() -> dict[str, str]:
        return {"user": me.user, "kind": "human"}

    # --- web UI sign-in (launch codes) ----------------------------------------------------
    @app.post("/api/auth/launch-code", response_model=S.LaunchCode, responses=ERR,
              tags=["auth"])
    def new_launch_code() -> Any:
        """Mint a one-time launch code and its UI URL (``aeroforge ui`` uses this). Needs
        the token. The code, not the token, is what travels in the URL fragment."""
        code = codes.mint()
        return JSONResponse(
            {"code": code, "url": launch_url(app.state.launch_origin, code),
             "expires_in_s": codes.ttl_s},
            headers=NO_STORE,
        )

    @app.post(EXCHANGE_PATH, response_model=S.TokenGrant, responses=ERR, tags=["auth"])
    def exchange_launch_code(body: S.LaunchExchange) -> Any:
        """Swap a launch code for the API token. No token needed; the guard requires an
        ``Origin`` that is one of the UI origins. Each code works once, within its lifetime."""
        if not codes.redeem(body.code):
            return JSONResponse(
                status_code=401, headers={**NO_STORE, "WWW-Authenticate": 'Bearer realm="aeroforge"'},
                content={"error": {"code": "invalid_launch_code",
                                   "message": "launch code unknown, already used or expired; "
                                   "run `aeroforge ui` for a new one", "details": None}},
            )
        return JSONResponse({"token": token}, headers=NO_STORE)

    # --- projects -------------------------------------------------------------------------
    @app.get("/api/projects", response_model=list[S.ProjectSummary], tags=["projects"])
    def projects() -> Any:
        return svc.list_projects()

    @app.post("/api/projects", response_model=S.ProjectSummary, status_code=201,
              responses=ERR, tags=["projects"])
    def create_project(body: S.CreateProject) -> Any:
        return svc.create_project(
            body.name, project_id=body.id, model=body.model, template=body.template,
            by=me, message=body.message, example=body.example,
        )

    @app.get("/api/projects/{project}", response_model=S.ProjectDetail, responses=ERR,
             tags=["projects"])
    def project(project: str) -> Any:
        return svc.open_project(project)

    # --- model and revisions ----------------------------------------------------------------
    @app.get("/api/projects/{project}/model", response_model=S.ModelResponse, responses=ERR,
             tags=["model"])
    def model(project: str, revision: Rev = None, path: str | None = None) -> Any:
        return svc.get_model(project, revision, path=path)

    @app.get("/api/projects/{project}/mesh", responses=ERR, tags=["model"])
    def mesh(project: str, revision: Rev = None) -> dict[str, Any]:
        """Viewport mesh of the revision's geometry (``aeroforge.mesh-payload/1``: structural
        frame, metres; per component base64 little-endian float32 positions and uint32
        indices)."""
        return svc.get_mesh(project, revision)

    @app.get("/api/projects/{project}/requirements", response_model=S.RequirementsResponse,
             responses=ERR, tags=["model"])
    def requirements(project: str, revision: Rev = None) -> Any:
        return svc.get_requirements(project, revision)

    @app.get("/api/projects/{project}/revisions", response_model=list[S.RevisionInfo],
             responses=ERR, tags=["revisions"])
    def revisions(project: str) -> Any:
        return svc.list_revisions(project)

    @app.get("/api/projects/{project}/history", response_model=list[S.RevisionInfo],
             responses=ERR, tags=["revisions"])
    def history(project: str, revision: Rev = None) -> Any:
        return svc.history(project, revision)

    @app.get("/api/projects/{project}/revisions/{revision}", response_model=S.RevisionInfo,
             responses=ERR, tags=["revisions"])
    def revision(project: str, revision: str) -> Any:
        return svc.get_revision(project, revision)

    @app.post("/api/projects/{project}/changes", response_model=S.ChangeResult, status_code=201,
              responses=ERR, tags=["revisions"])
    def propose(project: str, body: S.ProposeChange) -> Any:
        """Apply unit-aware edits to a base revision and store a draft revision."""
        return svc.propose_change(
            project, body.edits, message=body.message, by=me, base=body.base,
            move_head=body.move_head,
        )

    @app.post("/api/projects/{project}/revisions", response_model=S.ChangeResult,
              status_code=201, responses=ERR, tags=["revisions"])
    def import_model(project: str, body: S.ImportModel) -> Any:
        """Store a complete model document as a new draft revision."""
        return svc.create_revision(
            project, body.model, message=body.message, by=me, base=body.base,
            move_head=body.move_head,
        )

    # --- imports (#56, #57): content only, never a server-side path --------------------------
    @app.post("/api/projects/{project}/imports", response_model=S.GeometryImportResult,
              status_code=201, responses=ERR, tags=["import"],
              openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
                  "schema": {"$ref": "#/components/schemas/GeometryImportRequest"}}}}})
    async def import_geometry(project: str, request: Request) -> Any:
        """Import uploaded geometry (OpenVSP, AVL, XFLR5, CPACS; STEP, IGES, STL, OBJ, glTF as
        reference geometry) as a new **draft** revision. The content is staged in a private
        temporary directory that is deleted afterwards; the source files and the import report
        are kept in the project store (``imports/<sha256>/``). ``path`` is refused (403
        ``path_not_allowed``). Limits: ``AeroForgeService.max_upload_bytes`` decoded bytes in
        all (413 ``limit_exceeded``) and the importers' size and count limits; one large
        upload at a time (503 ``unavailable`` with ``Retry-After`` when another one holds the
        slot for longer than the wait)."""
        body = await _import_request(request)
        opts = GeometryImportOptions.model_validate(body.model_dump(
            include=set(GeometryImportOptions.model_fields), exclude_unset=True))
        return await run_in_threadpool(
            svc.import_geometry, project, by=me, files=body.files, path=body.path,
            message=body.message, options=opts)

    @app.post("/api/airfoils/import", response_model=S.AirfoilImportResult, responses=ERR,
              tags=["import"])
    def import_airfoil(body: Annotated[dict[str, Any], Body()]) -> Any:
        """Import an airfoil file sent as ``text`` or ``content_base64`` and return its
        airfoil definition, diagnostics and properties. Stores nothing. ``path`` is refused
        (403 ``path_not_allowed``). The body is an ``ImportAirfoilRequest``, validated by the
        service (422 ``invalid_request``); the airfoil package is imported on first use, not
        at server start, so the server's start-up stays as fast as before (#56)."""
        return svc.import_airfoil(body, by=me)

    @app.post("/api/projects/{project}/revisions/{revision}/approve",
              response_model=S.RevisionInfo, responses=ERR, tags=["revisions"])
    def approve(project: str, revision: str, body: S.ApproveRequest) -> Any:
        """Approve a revision as the local human user (never available to AI agents)."""
        return svc.approve_revision(
            project, revision, by=me, note=body.note, set_head=body.set_head, force=body.force
        )

    @app.put("/api/projects/{project}/head", response_model=S.RevisionInfo, responses=ERR,
             tags=["revisions"])
    def set_head(project: str, body: S.SetHead) -> Any:
        return svc.set_head(project, body.revision, by=me)

    @app.get("/api/projects/{project}/compare", response_model=S.CompareResponse,
             responses=ERR, tags=["revisions"])
    def compare(project: str, a: str, b: str) -> Any:
        return svc.compare_revisions(project, a, b)

    @app.post("/api/projects/{project}/impact", response_model=S.ImpactResponse,
              responses=ERR, tags=["graph"])
    def impact(project: str, body: S.ImpactRequest) -> Any:
        return svc.impact_preview(project, body.edits, base=body.base)

    # --- graph ------------------------------------------------------------------------------
    @app.get("/api/projects/{project}/graph", response_model=S.GraphDefinitionResponse,
             responses=ERR, tags=["graph"])
    def graph(project: str) -> Any:
        return svc.get_graph_definition(project)

    @app.put("/api/projects/{project}/graph", response_model=S.GraphDefinitionResponse,
             responses=ERR, tags=["graph"])
    def set_graph(project: str, definition: Annotated[dict[str, Any], Body()]) -> Any:
        return svc.set_graph_definition(project, definition, by=me)

    @app.post("/api/projects/{project}/graph/template", response_model=S.GraphDefinitionResponse,
              responses=ERR, tags=["graph"])
    def apply_template(project: str, body: S.ApplyTemplate) -> Any:
        return svc.apply_template(project, body.template, revision=body.revision, by=me)

    @app.get("/api/projects/{project}/graph/status", response_model=S.GraphStatus,
             responses=ERR, tags=["graph"])
    def graph_status(project: str, revision: Rev = None) -> Any:
        return svc.graph_status(project, revision)

    # --- runs and results -----------------------------------------------------------------------
    @app.post("/api/projects/{project}/runs", response_model=S.RunInfo, status_code=202,
              responses=ERR, tags=["runs"])
    def start_run(project: str, body: S.RunRequest) -> Any:
        """Start bringing analyses up to date; progress streams on ``/api/events``.
        The execution settings' limits are enforced while it runs; ``override_budget``
        (human sessions only) keeps graph limits above the defaults."""
        return svc.run_analyses(
            project, body.revision, targets=body.targets, by=me,
            override_budget=body.override_budget,
        )

    @app.get("/api/projects/{project}/runs", response_model=list[S.RunInfo], responses=ERR,
             tags=["runs"])
    def project_runs(project: str) -> Any:
        svc.open_project(project)
        return svc.list_runs(project)

    @app.get("/api/runs/{run_id}", response_model=S.RunInfo, responses=ERR, tags=["runs"])
    def get_run(run_id: str) -> Any:
        return svc.get_run(run_id)

    @app.post("/api/runs/{run_id}/cancel", response_model=S.RunInfo, responses=ERR,
              tags=["runs"])
    def cancel_run(run_id: str) -> Any:
        return svc.cancel_run(run_id)

    # --- activity (desktop update deferral while jobs or drafts are active) ------------------
    @app.get("/api/activity", response_model=S.ActivityOut, tags=["runs"])
    def activity() -> Any:
        """Running jobs of every kind and UI clients with unsaved work. The desktop app
        defers installing an update while ``busy`` is true."""
        return svc.activity()

    @app.post("/api/activity/drain", response_model=S.ActivityOut, responses=ERR, tags=["runs"])
    def drain(body: S.DrainIn) -> Any:
        """Refuse new runs while the desktop app installs an update (``draining: true``,
        expires after 60 s) or accept them again; answers the activity after the change."""
        return svc.set_draining(body.draining, by=me)

    @app.put("/api/activity/clients/{client_id}", response_model=S.ClientStateOut,
             responses=ERR, tags=["runs"])
    def client_state(client_id: str, body: S.ClientStateIn) -> Any:
        """A UI client reports whether it has unsaved work (expires after ``ttl_s`` unless
        refreshed; ``dirty: false`` clears it)."""
        return svc.report_client_state(client_id, body.dirty, body.detail, by=me)

    @app.get("/api/projects/{project}/results", response_model=S.ResultsResponse,
             responses=ERR, tags=["results"])
    def results(
        project: str,
        revision: Rev = None,
        nodes: Annotated[list[str] | None, Query()] = None,
    ) -> Any:
        return svc.get_results(project, revision, nodes=nodes)

    @app.get("/api/projects/{project}/compliance", response_model=S.ComplianceResponse,
             responses=ERR, tags=["results"])
    def compliance(project: str, revision: Rev = None) -> Any:
        return svc.check_constraints(project, revision)

    # --- experiments --------------------------------------------------------------------------
    @app.get("/api/projects/{project}/experiments", response_model=list[S.ExperimentSummary],
             responses=ERR, tags=["experiments"])
    def experiments(project: str) -> Any:
        return svc.list_experiments(project)

    @app.post("/api/projects/{project}/experiments", response_model=S.ExperimentOut,
              status_code=201, responses=ERR, tags=["experiments"])
    def define_experiment(project: str, definition: Annotated[dict[str, Any], Body()]) -> Any:
        return svc.define_experiment(project, definition, by=me)

    @app.get("/api/projects/{project}/experiments/{experiment}", response_model=S.ExperimentOut,
             responses=ERR, tags=["experiments"])
    def experiment(project: str, experiment: str) -> Any:
        return svc.get_experiment(project, experiment)

    @app.post("/api/projects/{project}/experiments/{experiment}/runs", response_model=S.RunInfo,
              status_code=202, responses=ERR, tags=["experiments"])
    def run_experiment(
        project: str,
        experiment: str,
        override_budget: Annotated[
            bool, Query(description="Keep graph limits above the execution defaults (human "
                                "sessions only); limits stay enforced")
        ] = False,
    ) -> Any:
        """Run every case in the background (cancel via ``/api/runs/{id}/cancel``)."""
        return svc.run_experiment(project, experiment, by=me, override_budget=override_budget)

    @app.get("/api/projects/{project}/experiments/{experiment}/statistics",
             response_model=S.ExperimentStatistics, responses=ERR, tags=["experiments"])
    def experiment_statistics(
        project: str,
        experiment: str,
        confidence: Annotated[float | None, Query(gt=0, lt=1, description=(
            "Confidence level of the intervals (default: the definition's, else 0.95)"))] = None,
        quantiles: Annotated[list[float] | None, Query(description=(
            "Quantile levels in (0, 1); repeat the parameter for several"))] = None,
    ) -> Any:
        """Monte Carlo statistics of a finished random-mode experiment: mean (Student t
        interval), sample standard deviation, quantiles (distribution-free order-statistic
        intervals for i.i.d. sampling), min/max, failure counts and convergence history."""
        return svc.experiment_statistics(project, experiment, confidence=confidence,
                                         quantiles=quantiles)

    # --- optimisation workspace ---------------------------------------------------------------
    @app.get("/api/projects/{project}/optimisations",
             response_model=list[S.OptimisationSummary], responses=ERR, tags=["optimisations"])
    def optimisations(project: str) -> Any:
        return svc.list_optimisations(project)

    @app.post("/api/projects/{project}/optimisations", response_model=S.OptimisationOut,
              status_code=201, responses=ERR, tags=["optimisations"])
    def define_optimisation(project: str, definition: Annotated[dict[str, Any], Body()]) -> Any:
        """Store an optimisation study: design variables (model pointers with bounds and
        units), objective and constraints (graph outputs, unit-checked), driver."""
        return svc.define_optimisation(project, definition, by=me)

    @app.get("/api/projects/{project}/optimisations/{optimisation}",
             response_model=S.OptimisationOut, responses=ERR, tags=["optimisations"])
    def optimisation(project: str, optimisation: str) -> Any:
        return svc.get_optimisation(project, optimisation)

    @app.post("/api/projects/{project}/optimisations/{optimisation}/runs",
              response_model=S.RunInfo, status_code=202, responses=ERR, tags=["optimisations"])
    def run_optimisation(
        project: str,
        optimisation: str,
        override_budget: Annotated[
            bool, Query(description="Keep graph limits above the execution defaults (human "
                                "sessions only); limits stay enforced")
        ] = False,
    ) -> Any:
        """Run the optimisation in the background (cancel via ``/api/runs/{id}/cancel``).
        No revision is created or changed."""
        return svc.run_optimisation(project, optimisation, by=me, override_budget=override_budget)

    @app.post("/api/projects/{project}/optimisations/{optimisation}/draft",
              response_model=S.ProposeOptimumOut, status_code=201, responses=ERR,
              tags=["optimisations"])
    def propose_optimum(project: str, optimisation: str, body: S.ProposeOptimumRequest) -> Any:
        """Offer the feasible optimum as a draft revision on the study's base revision (the
        head does not move)."""
        return svc.propose_optimum(project, optimisation, by=me, message=body.message)

    # --- export -------------------------------------------------------------------------------
    def _file(data: tuple[bytes, str, str]) -> Response:
        body, media, name = data
        return Response(
            body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'}
        )

    @app.get("/api/projects/{project}/export/model", responses=ERR, tags=["export"],
             response_class=Response)
    def export_model(project: str, revision: Rev = None) -> Response:
        return _file(svc.export_model(project, revision))

    @app.get("/api/projects/{project}/export/results", responses=ERR, tags=["export"],
             response_class=Response)
    def export_results(
        project: str, revision: Rev = None, format: Literal["json", "csv", "parquet"] = "json"
    ) -> Response:
        return _file(svc.export_results(project, revision, format))

    @app.get("/api/projects/{project}/experiments/{experiment}/export", responses=ERR,
             tags=["export"], response_class=Response)
    def export_experiment(
        project: str, experiment: str, format: Literal["json", "csv", "parquet"] = "csv"
    ) -> Response:
        return _file(svc.export_experiment(project, experiment, format))

    # --- reports ------------------------------------------------------------------------------
    @app.post("/api/projects/{project}/reports", response_model=S.RunInfo, status_code=202,
              responses=ERR, tags=["reports"])
    def make_report(project: str, body: S.ReportRequest) -> Any:
        """Start generating a report in the background (job kind ``report``, events
        ``report.*``, cancel via ``/api/runs/{id}/cancel``); the job's ``result`` is the
        report summary (id, files, content hash)."""
        return svc.generate_report(
            project, body.revision, compare_to=body.compare_to, by=me, background=True
        )

    @app.get("/api/projects/{project}/reports", response_model=list[S.ReportSummary],
             responses=ERR, tags=["reports"])
    def reports(project: str) -> Any:
        return svc.list_reports(project)

    @app.get("/api/projects/{project}/reports/{report}/{name:path}", responses=ERR,
             tags=["reports"], response_class=Response)
    def report_file(project: str, report: str, name: str) -> Response:
        """Report file, served sandboxed (CSP ``sandbox``, ``nosniff``): fetch it with the
        token and show it in a sandboxed frame (see docs/api.md)."""
        body, media = svc.report_file(project, report, name)
        return Response(body, media_type=media, headers=REPORT_HEADERS)

    # --- assistant -----------------------------------------------------------------------------
    @app.get("/api/assistant", response_model=S.AssistantStatus, tags=["assistant"])
    def assistant_status() -> Any:
        """Agent providers found on this machine and the one new chats use. Re-probes when the
        last scan is older than a few seconds (cached ``--version``; local only)."""
        return assistant.status()

    @app.post("/api/assistant/providers/refresh", response_model=S.AssistantStatus,
              tags=["assistant"])
    def assistant_refresh() -> Any:
        """Re-scan: re-read the login-shell PATH and re-run each CLI's sign-in check."""
        return assistant.refresh(force=True)

    @app.put("/api/assistant/settings", response_model=S.AssistantStatus, responses=ERR,
             tags=["assistant"])
    def assistant_settings(body: S.AssistantSettings) -> Any:
        """Save panel preferences (provider, default mode, model/effort, enable, binary path,
        custom endpoint, limits): the same rules as ``PUT /api/settings``. Secrets are
        refused (the endpoint's key is the setting ``assistant.custom.api_key``)."""
        return assistant.update_settings(body.model_dump(exclude_unset=True), by=me)

    @app.post("/api/assistant/providers/{provider}/consent", response_model=S.AssistantStatus,
              responses=ERR, tags=["assistant"])
    def assistant_consent(provider: str, body: S.ProviderConsent) -> Any:
        """One-time consent to a partially restricted provider (Antigravity), for the
        installed binary the panel showed (``install_id``); a changed binary asks again."""
        return assistant.grant_consent(provider, body.install_id, by=me)

    @app.delete("/api/assistant/providers/{provider}/consent", response_model=S.AssistantStatus,
                responses=ERR, tags=["assistant"])
    def assistant_consent_withdraw(provider: str) -> Any:
        """Withdraw a provider consent."""
        return assistant.withdraw_consent(provider, by=me)

    @app.post("/api/assistant/chat", responses={**ERR, 200: {
        "content": {"application/x-ndjson": {}},
        "description": "One JSON event per line: session, text, agent_tool, tool_call, "
        "revision, project, head, run, limit, status, error, done; heartbeat (ignore) every "
        "second while the agent is silent"}}, tags=["assistant"],
        response_class=StreamingResponse)
    def assistant_chat(body: S.AssistantChat) -> StreamingResponse:
        """Run one agent turn and stream its events (NDJSON). The agent acts only through
        AeroForge's tools at the chat's mode (agent: autonomous, revisions labelled
        ``agent_applied``; propose: drafts only); its text is labelled ``ai_hypothesis``.
        Closing the stream (tab closed, fetch aborted) cancels the turn, even while the agent
        is silent: a ``heartbeat`` line is sent every second so a closed connection is seen."""
        events = assistant.chat(body.message, session_id=body.session, project=body.project,
                                mode=body.mode, provider=body.provider, model=body.model,
                                effort=body.effort)
        first = next(events)  # validation errors surface as normal HTTP errors
        return StreamingResponse(_chat_lines(assistant, first, events),
                                 media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store",
                                          "X-Content-Type-Options": "nosniff"})

    @app.get("/api/assistant/sessions/{session}", response_model=S.SessionSummary,
             responses=ERR, tags=["assistant"])
    def assistant_session(session: str) -> Any:
        """A chat's activity, revisions, runs and limits (in memory until restart)."""
        return assistant.session(session).summary()

    @app.post("/api/assistant/sessions/{session}/cancel", responses=ERR, tags=["assistant"])
    def assistant_cancel(session: str) -> Any:
        """Stop the agent (its process tree is killed) and the chat's running jobs."""
        return assistant.cancel(session)

    @app.post("/api/assistant/sessions/{session}/undo", response_model=S.UndoResult,
              responses=ERR, tags=["assistant"])
    def assistant_undo(session: str) -> Any:
        """Undo this agent session: every project it changed gets its head and analysis graph
        from before the chat back (a human head move; history is kept). Projects it created
        are listed in ``created`` for a separate, confirmed deletion."""
        return assistant.undo(session, by=me)

    @app.post("/api/assistant/sessions/{session}/delete-created", responses=ERR,
              tags=["assistant"])
    def assistant_delete_created(session: str, body: S.DeleteCreated) -> Any:
        """Move projects this chat created to the trash folder (confirmed by the UI)."""
        return assistant.delete_created(session, body.projects, by=me)

    # --- events -------------------------------------------------------------------------------
    @app.websocket("/api/events")
    async def events(ws: WebSocket, project: str | None = None, since: int = 0) -> None:
        """Stream service events as JSON (graph progress, revisions, runs, reports).
        ``since`` replays buffered events with a larger ``seq``. Host, Origin and token were
        checked by the guard; the token is offered as subprotocol
        ``aeroforge.token.<token>`` next to ``aeroforge.v1``, which the server selects."""
        origin = ws.headers.get("origin")
        if origin is not None and origin not in origins:  # defence in depth
            await ws.close(code=1008)
            return
        offered = ws.scope.get("subprotocols") or []
        await ws.accept(subprotocol=WS_SUBPROTOCOL if WS_SUBPROTOCOL in offered else None)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=10_000)

        def push(ev: dict[str, Any]) -> None:
            if project is None or ev["project"] == project:
                loop.call_soon_threadsafe(_put, ev)

        def _put(ev: dict[str, Any]) -> None:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(ev)

        async def until_disconnect() -> None:
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass  # client messages are ignored

        unsubscribe = svc.bus.subscribe(push)
        closed = asyncio.create_task(until_disconnect())
        try:
            for ev in svc.bus.since(since, project):
                await ws.send_json(ev)
            await ws.send_json({"type": "subscribed", "project": project, "seq": None})
            while True:
                nxt = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({nxt, closed}, return_when=asyncio.FIRST_COMPLETED)
                if closed in done:
                    nxt.cancel()
                    break
                await ws.send_json(nxt.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            unsubscribe()
            closed.cancel()

    if pinned is not None:
        # Last, so every API route (and /openapi.json, /docs) matches first.
        app.mount("/", _UiFiles(pinned), name="ui")

    del run
    return app


async def _import_request(request: Request) -> S.GeometryImportRequest:
    """Parse ``POST …/imports``'s body with pydantic straight from the received bytes: no
    cached copy on the request, no intermediate ``str`` of the whole document (as
    ``json.loads`` makes) and no second copy of the base64 text; the bytes are released as
    soon as the model is built. Errors are FastAPI's request-validation errors (422)."""
    chunks = [c async for c in request.stream() if c]
    data = chunks[0] if len(chunks) == 1 else b"".join(chunks)  # the guard sends one chunk
    del chunks
    if not data:
        raise RequestValidationError([{"type": "missing", "loc": ("body",),
                                       "msg": "Field required", "input": None}])
    try:
        return S.GeometryImportRequest.model_validate_json(data)
    except ValidationError as e:
        errors = e.errors(include_url=False)
        for err in errors:
            if err.get("type") == "json_invalid":
                err["input"] = {}
            err["loc"] = ("body", *err.get("loc", ()))
    finally:
        del data
    raise RequestValidationError(errors)


def _geometry_import_schema(doc: dict[str, Any]) -> None:
    """Document ``POST …/imports``'s body as ``GeometryImportRequest`` (the route parses its
    body itself, :func:`_import_request`). The schemas come from FastAPI's own generator, on a
    throw-away app with one route taking the model, so they read as FastAPI would write them."""
    probe = FastAPI()

    @probe.post("/probe")
    def _probe(body: S.GeometryImportRequest) -> None:  # pragma: no cover - never called
        return None

    got = probe.openapi().get("components", {}).get("schemas", {})
    schemas = doc.setdefault("components", {}).setdefault("schemas", {})
    for name in ("GeometryImportRequest", "UploadedFile"):
        schemas[name] = got[name]


def _airfoil_import_schema(doc: dict[str, Any]) -> None:
    """Document ``POST /api/airfoils/import``'s body as ``ImportAirfoilRequest``. The route
    takes a plain JSON object so that the airfoil package is not imported at server start
    (it is imported here, when the OpenAPI document is first generated)."""
    from aeroforge.airfoil.service import ImportAirfoilRequest

    op = doc.get("paths", {}).get("/api/airfoils/import", {}).get("post")
    if op is None:
        return
    schemas = doc.setdefault("components", {}).setdefault("schemas", {})
    schemas["ImportAirfoilRequest"] = ImportAirfoilRequest.model_json_schema(
        ref_template="#/components/schemas/{model}")
    op["requestBody"] = {"required": True, "content": {"application/json": {
        "schema": {"$ref": "#/components/schemas/ImportAirfoilRequest"}}}}


def _components_router(svc: AeroForgeService, me: HumanSession, confirmations: Any, *,
                       into: Any) -> Any:
    from fastapi import HTTPException

    from aeroforge.components.manager import ComponentManager
    from aeroforge.components.service_api import build_router

    def get_manager() -> ComponentManager:
        root = svc.settings_manager.components_dir()
        if root is None:
            raise HTTPException(503, "the component store cannot be located on this computer")
        return ComponentManager(root)

    def require_human() -> None:
        svc.require_human(me, "change installed components")

    def require_session() -> HumanSession:
        return me

    return build_router(get_manager, require_human, require_session,
                        confirmations=confirmations, into=into, prefix="/api/components")


def _add_security_scheme(app: FastAPI) -> None:
    """Declare the bearer token in the OpenAPI document (enforced by the guard)."""
    base = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        doc = base()
        doc.setdefault("components", {}).setdefault("securitySchemes", {})[SECURITY_SCHEME] = {
            "type": "http",
            "scheme": "bearer",
            "description": "Per-start API token (docs/api.md, 'Authentication'). Browsers get "
            "it by exchanging the one-time launch code from the launch URL fragment at "
            "POST /api/auth/exchange; scripts read <state dir>/server/api-token-<port>. "
            "The WebSocket takes it as subprotocol 'aeroforge.token.<token>'.",
        }
        doc["security"] = [{SECURITY_SCHEME: []}]
        _airfoil_import_schema(doc)
        _geometry_import_schema(doc)
        for path, ops in doc.get("paths", {}).items():
            if path in PUBLIC_PATHS or path == EXCHANGE_PATH:
                for op in ops.values():
                    op["security"] = []
        app.openapi_schema = doc
        return doc

    app.openapi = openapi  # type: ignore[method-assign]
