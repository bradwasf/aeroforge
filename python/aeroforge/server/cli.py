"""``aeroforge-server``: serve the API with uvicorn on 127.0.0.1 only.

Start-up order: bind the listening socket (a clean error if another listener holds the
port), mint the per-start API token, write it owner-only to
``<state dir>/server/api-token-<port>``, print a UI launch URL that carries a single-use,
short-lived launch code (never the token), serve. The token file is removed again at
shutdown. The token itself is never printed or logged.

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

__all__ = ["PortInUseError", "bind_listener", "main"]

_ADDR_IN_USE = {errno.EADDRINUSE, 10048}  # 10048 = WSAEADDRINUSE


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
                    "with a strict Content-Security-Policy header")
    args = ap.parse_args(argv)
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
    from aeroforge.project.authority import in_agent_context

    if in_agent_context():
        sys.exit("aeroforge-server: refusing to start inside an AI-agent process")
    from aeroforge.project.datastore import DowngradeError, guard
    from aeroforge.service.paths import default_home

    try:  # downgrade guard: never serve (and so never write) a home from a newer AeroForge
        guard(Path(args.home).expanduser() if args.home else default_home())
    except DowngradeError as e:
        print(f"aeroforge-server: {e}", file=sys.stderr)
        sys.exit(3)
    except ValueError as e:
        sys.exit(f"aeroforge-server: {e}")
    try:
        sock = bind_listener(args.port)
    except PortInUseError:
        sys.exit(f"aeroforge-server: {HOST}:{args.port} is already in use by another listener")
    import uvicorn

    from aeroforge.server.app import create_app
    from aeroforge.server.security import (
        LaunchCodes,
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
    try:
        app = create_app(
            AeroForgeService(args.home, max_workers=args.workers),
            token=token, port=args.port, max_body_bytes=args.max_body_bytes,
            ui_origins=args.ui_origin, ui_dir=args.ui_dir, launch_codes=codes,
        )
        write_token_file(tfile, token)
        write_launch_origin(tfile, app.state.launch_origin)
        print(
            f"AeroForge API on http://{HOST}:{args.port}\n"
            f"Open the web IDE with this link (single use, valid {codes.ttl_s:.0f} s; it "
            f"holds a launch code, not the token):\n"
            f"  {launch_url(app.state.launch_origin, codes.mint())}\n"
            f"Later or in another tab: run `aeroforge ui --port {args.port}`.\n"
            f"Token file for scripts (owner-only): {tfile}",
            flush=True,
        )
        config = uvicorn.Config(app, host=HOST, port=args.port, log_level="info")
        _Server(config, cleanup=lambda: remove_token_file(tfile, token)).run(sockets=[sock])
    finally:
        sock.close()
        remove_token_file(tfile, token)


if __name__ == "__main__":  # pragma: no cover
    main()
