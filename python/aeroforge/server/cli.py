"""``aeroforge-server``: serve the API with uvicorn on 127.0.0.1 only.

Start-up order: bind the listening socket (a clean error if another listener holds the
port), mint the per-start API token, write it owner-only to
``<state dir>/server/api-token-<port>``, publish a UI launch URL that carries a single-use,
short-lived launch code (never the token), serve. The token file is removed again at
shutdown. The token itself is never printed or logged.

The launch URL is printed only when stdout is a terminal. Otherwise (a log file, a pipe, a
supervisor) it goes to the owner-only file ``<state dir>/server/launch-url-<port>`` and only
that path is printed, because a log may be readable by other users (RW2).

The web UI: with ``--ui-dir`` the server serves a built UI from its own origin, which then is
the launch origin. Without ``--ui-dir`` and without ``--ui-origin``, a built UI in the source
checkout (``<repo>/web/dist``, see :func:`default_ui_dir`) is served the same way, so the
launch link targets a port this server holds (RW3). ``--ui-origin`` without ``--ui-dir`` (or
``--no-serve-ui``) is the dev mode: the link targets a separate UI server (Vite). A served UI
is checked and pinned (:mod:`aeroforge.server.uitree`, RW8), and without ``--ui-origin`` the
server then accepts only its own origin as a UI origin, not the dev defaults on 47611 (RW7).

Shutdown: uvicorn closes the listener first and then waits for open requests, at most
:data:`SHUTDOWN_GRACE_S` seconds (RW7: an unauthenticated client could otherwise hold the
exit open indefinitely). Analysis, experiment and report jobs are not requests (they run on
the service's job threads and answer 202 at once), so the limit never cuts a job short.
At the end the server removes only the state files it wrote that are still its own, so a
newer server on the same port keeps its files (RW7).

Binding: on POSIX the socket gets ``SO_REUSEADDR`` (as uvicorn's own binding does), so
connections left in TIME_WAIT by a previous server do not block a restart, while a socket
that is really listening still makes ``bind`` fail. ``SO_REUSEPORT`` is never used. On Windows
``SO_REUSEADDR`` would let another process steal the port, so the socket gets
``SO_EXCLUSIVEADDRUSE`` instead; Windows may then refuse a restart until the previous
server's connections have left TIME_WAIT (documented in docs/api.md; not tested on Windows).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import os
import socket
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from aeroforge.server import HOST, PORT
from aeroforge.textsafe import printable

__all__ = ["SHUTDOWN_GRACE_S", "PortInUseError", "bind_listener", "choose_ui_dir",
           "default_ui_dir", "default_ui_problem", "main"]

_ADDR_IN_USE = {errno.EADDRINUSE, 10048}  # 10048 = WSAEADDRINUSE
#: Longest wait for open HTTP requests and WebSockets at shutdown (uvicorn
#: ``timeout_graceful_shutdown``), in seconds. Every API request is short: long work runs as
#: a background job (202), and the event WebSocket is closed by uvicorn at shutdown. A second
#: Ctrl+C still forces an immediate exit.
SHUTDOWN_GRACE_S = 10


class PortInUseError(OSError):
    """Another socket is listening on (or exclusively bound to) the address."""


def bind_listener(port: int, host: str = HOST, backlog: int = 2048) -> socket.socket:
    """Return a listening TCP socket on ``host:port`` (see the module docstring for options).

    Raises :class:`PortInUseError` only when another socket really holds the address.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(backlog)
    except OSError as e:
        sock.close()
        if e.errno in _ADDR_IN_USE or getattr(e, "winerror", None) in _ADDR_IN_USE:
            raise PortInUseError(e.errno, f"{host}:{port} is already in use") from None
        raise
    return sock


def _checkout_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _pin_default(root: Path | None = None) -> tuple[Path | None, Any, str | None]:
    """``(dist, pinned, reason)`` for the checkout's ``web/dist`` (see :func:`default_ui_dir`)."""
    from aeroforge.server.uitree import UnsafeUiDirError, pin_ui_dir

    root = _checkout_root() if root is None else root
    dist = root / "web" / "dist"
    if not (root / "pyproject.toml").is_file() or not (dist / "index.html").is_file():
        return None, None, None
    try:
        return dist, pin_ui_dir(dist, root=root, full_tree=True), None
    except UnsafeUiDirError as e:
        return None, None, str(e)


def default_ui_dir(root: Path | None = None) -> Path | None:
    """The built web UI of a source checkout, ``<repo>/web/dist``, or None.

    ``root`` defaults to the checkout that holds this module (``python/aeroforge/server``);
    an installed wheel has no ``web/dist`` beside it, so it gets None. On POSIX the whole tree
    (every directory and file under ``dist``, no symlinks inside), ``web/`` and the checkout
    root must belong to the user running the server and must not be group- or world-writable,
    and the ancestors above the root must belong to the user or root and not be writable by
    others (unless sticky), so another user can neither plant the UI that receives the launch
    code nor swap it (RW8; :func:`aeroforge.server.uitree.pin_ui_dir`).
    """
    return _pin_default(root)[0]


def default_ui_problem(root: Path | None = None) -> str | None:
    """Why a built ``web/dist`` in the checkout is not served by default, or None."""
    return _pin_default(root)[2]


def choose_ui_dir(ui_dir: Path | None, ui_origins: list[str] | None, *, no_serve_ui: bool,
                  default: Callable[[], Path | None] = default_ui_dir) -> Path | None:
    """The UI directory to serve: ``--ui-dir`` if given; none in dev mode (``--no-serve-ui``,
    or ``--ui-origin`` without ``--ui-dir``); else the checkout's built UI, if any."""
    if ui_dir is not None:
        return ui_dir
    if no_serve_ui or ui_origins is not None:
        return None
    return default()


def _is_terminal(stream: Any) -> bool:
    try:
        return bool(stream is not None and stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _server_class() -> type:
    import uvicorn

    class Server(uvicorn.Server):
        """uvicorn server that runs ``cleanup`` after a graceful shutdown. uvicorn re-raises
        a captured SIGINT/SIGTERM once it has shut down, which would skip a plain ``finally``
        in :func:`main`; the cleanup therefore runs inside the signal-capture context."""

        def __init__(self, config: uvicorn.Config, *, cleanup: Callable[[], None]) -> None:
            super().__init__(config)
            self._cleanup = cleanup

        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            with super().capture_signals():
                try:
                    yield
                finally:
                    self._cleanup()

    return Server


def _Server(config: Any, *, cleanup: Callable[[], None]) -> Any:
    return _server_class()(config, cleanup=cleanup)


def _escape_server_logs() -> None:
    """Escape control characters in everything uvicorn's handlers write, tracebacks of
    unhandled errors included (RW21; ``aeroforge.textsafe.PrintableLogFilter``)."""
    import logging

    from aeroforge.textsafe import PrintableLogFilter

    flt = PrintableLogFilter()
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for h in logging.getLogger(name).handlers:
            if not any(isinstance(f, PrintableLogFilter) for f in h.filters):
                h.addFilter(flt)


def main(argv: list[str] | None = None) -> None:
    from aeroforge.server.security import DEFAULT_MAX_BODY_BYTES

    ap = argparse.ArgumentParser(prog="aeroforge-server", description="Serve the AeroForge API on 127.0.0.1 only.")
    ap.add_argument("--port", type=int, default=PORT, help=f"TCP port on {HOST} (default {PORT})")
    ap.add_argument("--home", help="AeroForge home (default: $AEROFORGE_HOME or <repo>/.aeroforge)")
    ap.add_argument("--workers", type=int, default=None,
                    help="concurrent analysis nodes per run for this process (default: the "
                    "execution settings, see GET/PUT /api/settings)")
    ap.add_argument("--max-body-bytes", type=int, default=DEFAULT_MAX_BODY_BYTES,
                    help=f"largest accepted request body (default {DEFAULT_MAX_BODY_BYTES}, "
                    "10 MiB); larger requests get 413")
    ap.add_argument("--state-dir", type=Path, default=None,
                    help="per-user state directory for the token file (default: "
                    "$AEROFORGE_STATE_DIR or the platform's per-user state directory)")
    ap.add_argument("--ui-origin", action="append", default=None, metavar="ORIGIN",
                    help="exact web UI origin allowed to call the API and open the event "
                    "WebSocket, e.g. http://127.0.0.1:5173 (loopback only, explicit port, no "
                    "wildcards; repeat for several). Replaces the defaults "
                    "http://127.0.0.1:47611 and http://localhost:47611")
    ap.add_argument("--ui-dir", type=Path, default=None,
                    help="serve a built web UI (web/dist) from this server's own origin, "
                    "with a strict Content-Security-Policy header. Default: <repo>/web/dist "
                    "when it is built and no --ui-origin is given")
    ap.add_argument("--no-serve-ui", action="store_true",
                    help="do not serve a built web UI (dev mode: the launch link targets the "
                    "first UI origin, e.g. the Vite dev server)")
    args = ap.parse_args(argv)
    if args.no_serve_ui and args.ui_dir is not None:
        ap.error("--no-serve-ui and --ui-dir exclude each other")
    if not 1 <= args.port <= 65535:
        ap.error("--port must be 1..65535")
    if args.max_body_bytes < 1024:
        ap.error("--max-body-bytes must be at least 1024")
    from aeroforge.server.security import validate_ui_origin

    for origin in args.ui_origin or []:
        try:
            validate_ui_origin(origin)
        except ValueError as e:
            ap.error(f"--ui-origin: {e}")
    if args.ui_dir is not None and not (args.ui_dir / "index.html").is_file():
        ap.error(f"--ui-dir: {args.ui_dir} has no index.html (cd web && npm run build)")
    from aeroforge.server.uitree import UnsafeUiDirError, pin_ui_dir

    ui_dir: Path | None = None
    pinned: Any = None
    refused: str | None = None
    if args.ui_dir is not None:
        try:
            pinned = pin_ui_dir(args.ui_dir)
        except UnsafeUiDirError as e:
            ap.error(f"--ui-dir: {printable(e)}")
        ui_dir = args.ui_dir
    elif not args.no_serve_ui and args.ui_origin is None:  # as choose_ui_dir
        # The check and the pin are one step: the inode served is the one checked (RW8).
        ui_dir, pinned, refused = _pin_default()
    # A served UI and no --ui-origin: accept only this server's own origin. The dev defaults
    # on 47611 would let whoever holds that port redeem a code meant for this server (RW7).
    ui_origins = args.ui_origin if args.ui_origin is not None or pinned is None else []
    from aeroforge.project.authority import in_agent_context

    if in_agent_context():
        sys.exit("aeroforge-server: refusing to start inside an AI-agent process")
    try:
        sock = bind_listener(args.port)
    except PortInUseError:
        sys.exit(f"aeroforge-server: {HOST}:{args.port} is already in use by another listener")
    import uvicorn

    from aeroforge.server.app import create_app
    from aeroforge.server.security import (
        FileStamp,
        LaunchCodes,
        launch_link_file,
        launch_origin_file,
        launch_url,
        new_token,
        remove_token_file,
        token_file,
        write_launch_origin,
        write_token_file,
    )
    from aeroforge.service import AeroForgeService

    token = new_token()
    tfile = token_file(args.port, args.state_dir)
    codes = LaunchCodes(token)
    # What this server wrote (path -> stamp, text): the shutdown cleanup removes a file only
    # while it is still this one, so a newer server on the same port keeps its files (RW7).
    written: dict[Path, tuple[FileStamp, str]] = {}
    try:
        service = AeroForgeService(args.home, max_workers=args.workers)
        # RW10: opening each project repairs a crash between log append and head update; a log
        # that still fails its integrity check is reported here (and in /projects summaries).
        for pid, problem in service.log_problems():  # project text: control chars escaped (O15)
            print(f"WARNING: project '{printable(pid)}': event log integrity check failed: "
                  f"{printable(problem)}", file=sys.stderr, flush=True)
        from aeroforge.ai import Assistant

        app = create_app(
            service,
            assistant=Assistant(service),  # detects installed agent CLIs in the background
            token=token, port=args.port, max_body_bytes=args.max_body_bytes,
            ui_origins=ui_origins, ui_dir=pinned, launch_codes=codes,
        )
        written[tfile] = (write_token_file(tfile, token), token)
        origin = app.state.launch_origin
        written[launch_origin_file(tfile)] = (write_launch_origin(tfile, origin), origin)
        url = launch_url(origin, codes.mint())
        own = origin in (f"http://{HOST}:{args.port}", f"http://localhost:{args.port}")
        lines = [f"AeroForge API on http://{HOST}:{args.port}"]
        if pinned is not None:
            lines.append(f"Serving the built web UI from {ui_dir} on this origin")
        elif refused is not None:
            lines.append(f"Not serving the built web UI: {printable(refused)}. Fix the "
                         "permissions (e.g. chmod go-w) or pass --ui-dir; using dev mode.")
        life = f"single use, valid {codes.ttl_s:.0f} s; it holds a launch code, not the token"
        if _is_terminal(sys.stdout):
            lines += [f"Open the web IDE with this link ({life}):", f"  {url}"]
        else:
            # Never a live code in a log: it may be readable by other users (RW2).
            lfile = launch_link_file(tfile)
            written[lfile] = (write_token_file(lfile, url), url)
            lines += ["Output is not a terminal, so the launch link is not printed. It is in "
                      f"this owner-only file ({life}):", f"  {lfile}"]
        if not own:
            lines.append(f"The link targets a separate UI server ({origin}): start it before "
                         "opening the link (docs/modules/web.md, dev mode).")
        lines += [f"Later or in another tab: run `aeroforge ui --port {args.port}`.",
                  f"Token file for scripts (owner-only): {tfile}"]
        print("\n".join(lines), flush=True)
        config = uvicorn.Config(app, host=HOST, port=args.port, log_level="info",
                                timeout_graceful_shutdown=SHUTDOWN_GRACE_S)
        _escape_server_logs()  # after Config: it (re)configures uvicorn's logging
        _Server(config, cleanup=lambda: remove_token_file(tfile, token, written)) \
            .run(sockets=[sock])
    finally:
        sock.close()
        remove_token_file(tfile, token, written)


if __name__ == "__main__":  # pragma: no cover
    main()
