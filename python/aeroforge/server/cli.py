"""``aeroforge-server``: serve the API with uvicorn on 127.0.0.1 only.

Start-up order: bind the listening socket (a clean error if another listener holds the
port), mint the per-start API token, write it owner-only to
``<state dir>/server/api-token-<port>``, publish a UI launch URL that carries a single-use,
short-lived launch code (never the token), serve. The token file is removed again at
shutdown. The token itself is never printed or logged.

The launch URL is printed only when stdout is a terminal. Otherwise (a log file, a pipe, a
supervisor) it goes to the owner-only file ``<state dir>/server/launch-url-<port>`` and only
that path is printed, because a log may be readable by other users.

The web UI: with ``--ui-dir`` the server serves a built UI from its own origin, which then is
the launch origin. Without ``--ui-dir`` and without ``--ui-origin``, a built UI in the source
checkout (``<repo>/web/dist``, see :func:`default_ui_dir`) is served the same way, so the
launch link targets a port this server holds. ``--ui-origin`` without ``--ui-dir`` (or
``--no-serve-ui``) is the dev mode: the link targets a separate UI server (Vite). A served UI
is checked and pinned (:mod:`aeroforge.server.uitree`), and without ``--ui-origin`` the
server then accepts only its own origin as a UI origin, not the dev defaults on 47611.

Shutdown: uvicorn closes the listener first and then waits for open requests, at most
:data:`SHUTDOWN_GRACE_S` seconds (an unauthenticated client could otherwise hold the
exit open indefinitely). Analysis, experiment and report jobs are not requests (they run on
the service's job threads and answer 202 at once); the shutdown cancels them first and waits
for them within the same limit, and a node that ignores cancellation does not keep the
process alive. Cancelling a job kills the process trees of its process nodes and
solver subprocesses; in supervised mode the reaper kills any still running if this process is
killed instead (#120, :func:`aeroforge.server.parent_watch.start_reaper`). One service per
home: the server holds ``<home>.lock`` until it exits. At the end the server removes only the
state files it wrote that are still its own, so a newer server on the same port keeps its
files.

Binding: on POSIX the socket gets ``SO_REUSEADDR`` (as uvicorn's own binding does), so
connections left in TIME_WAIT by a previous server do not block a restart, while a socket
that is really listening still makes ``bind`` fail. ``SO_REUSEPORT`` is never used. On Windows
``SO_REUSEADDR`` would let another process steal the port, so the socket gets
``SO_EXCLUSIVEADDRUSE`` instead. On Windows x64 and arm64 a listener bound again while the
previous one's side of a connection was in TIME_WAIT, an immediate server restart on the same
port succeeded, and a real listener was still refused
(``test_bind_listener_survives_time_wait_and_refuses_a_real_listener``,
``test_live_server_attacks_and_restart``; docs/api.md).

Shutdown is bounded: uvicorn waits at most :data:`SHUTDOWN_GRACE_S` seconds for open
connections and tasks (``timeout_graceful_shutdown``), then cancels them; the cleanup of the
token, launch-link and launch-origin files runs either way, and removes only the files this
server wrote (a newer server may already have replaced them).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import math
import os
import socket
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from aeroforge.portable.console import is_terminal
from aeroforge.server import HOST, PORT
from aeroforge.textsafe import printable

__all__ = ["SHUTDOWN_GRACE_S", "PortInUseError", "bind_listener", "choose_ui_dir",
           "default_ui_dir", "default_ui_problem", "main"]

#: Longest wait for open HTTP requests and WebSockets at shutdown (uvicorn
#: ``timeout_graceful_shutdown``), in seconds. Every API request is short: long work runs as
#: a background job (202), and the event WebSocket is closed by uvicorn at shutdown. A second
#: Ctrl+C still forces an immediate exit. Also the bound for the cancelled jobs and
#: after the parent is gone (``--exit-with-parent-pipe``). The desktop shell's ``STOP_GRACE``
#: is this + 5 s.
SHUTDOWN_GRACE_S = 10

#: How long a server waits for the lock of its home (one service per home) before it
#: refuses to start: an orphaned service that is still shutting down gets its whole bound
#: (``SHUTDOWN_GRACE_S`` after the parent watchdog's poll) to finish. A holder that reports
#: progress (a ``datastore restore`` or ``migrate``) is waited for as long as it makes progress
#: (issue #152, :meth:`aeroforge.service.home_lock.HomeLock.acquire`).
HOME_LOCK_WAIT_S = SHUTDOWN_GRACE_S + 10
#: At most one "still waiting" progress line per this many seconds [s]
HOME_LOCK_PROGRESS_EVERY_S = 10.0

#: Exit status when the home is in use by another service.
EXIT_HOME_IN_USE = 4
#: Exit code when the port is held by another listener (the desktop shell then starts the
#: service again on another free loopback port).
EXIT_PORT_IN_USE = 5

#: Supervised mode (POSIX): when the parent is gone and the service still runs this long after
#: it, the reaper process kills it (a node holding the GIL). Just above the service's own
#: bound, so it acts only when the service cannot run at all.
#: Whenever the service is gone (killed by the reaper or otherwise), the reaper kills the node
#: processes and solver subprocesses it reported running at once (#120).
REAPER_BOUND_S = SHUTDOWN_GRACE_S + 1.5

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
    code nor swap it (:func:`aeroforge.server.uitree.pin_ui_dir`).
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
    """Whether ``stream`` is an interactive terminal (the launch link is printed only there);
    a ``NUL`` device on Windows is not (:func:`aeroforge.portable.console.is_terminal`)."""
    return is_terminal(stream)


def _server_class() -> type:
    import uvicorn

    class Server(uvicorn.Server):
        """uvicorn server that runs ``cleanup`` after a graceful shutdown. uvicorn re-raises
        a captured SIGINT/SIGTERM once it has shut down, which would skip a plain ``finally``
        in :func:`main`; the cleanup therefore runs inside the signal-capture context."""

        def __init__(self, config: uvicorn.Config, *, cleanup: Callable[[], None],
                     on_shutdown: Callable[[], None] | None = None) -> None:
            super().__init__(config)
            self._cleanup = cleanup
            self._on_shutdown = on_shutdown

        async def shutdown(self, sockets: Any = None) -> None:
            # first thing, while uvicorn waits for connections: cancel the running jobs, so
            # they wind down within the same bound
            if self._on_shutdown is not None:
                self._on_shutdown()
            await super().shutdown(sockets=sockets)

        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            with super().capture_signals():
                try:
                    yield
                finally:
                    self._cleanup()

    return Server


def _Server(config: Any, *, cleanup: Callable[[], None],
            on_shutdown: Callable[[], None] | None = None) -> Any:
    return _server_class()(config, cleanup=cleanup, on_shutdown=on_shutdown)


def ready_line(token: str) -> str:
    """``aeroforge-server: ready pid=<pid> token-sha256=<first 16 hex digits>``: printed on
    stdout in supervised mode once the token file is written."""
    import hashlib

    digest = hashlib.sha256(token.encode("ascii")).hexdigest()[:16]
    return f"aeroforge-server: ready pid={os.getpid()} token-sha256={digest}"


def _lingering_node_threads(deadline: float) -> list[str]:
    """Wait (until ``deadline``) for the graph engine's node threads (``ThreadPoolExecutor``
    workers): ``concurrent.futures`` joins every worker at interpreter exit, daemon or not,
    however long its node runs. Returns those still alive."""
    import threading
    import time

    left = []
    for t in threading.enumerate():
        if t.name.startswith("aeroforge-node"):
            t.join(max(0.0, deadline - time.monotonic()))
            if t.is_alive():
                left.append(t.name)
    return left


def _escape_server_logs(*, handlers: bool = True) -> None:
    """Escape control characters in everything uvicorn logs, tracebacks of unhandled errors
    included (``aeroforge.textsafe.PrintableLogFilter``).

    The filter goes on uvicorn's loggers themselves and, with ``handlers``, on their
    handlers. A logger's filters see every record logged on it whatever handles it:
    uvicorn's handlers, handlers a later ``dictConfig`` puts in their place (it replaces
    handlers, never a logger's filters), or ``logging.lastResort`` when no handler exists
    yet. ``main`` calls this with ``handlers=False`` before it binds the port, so a record
    logged while the service starts, before ``uvicorn.Config`` configures logging, is
    escaped too; a handler on these loggers then is not uvicorn's (in-process, e.g. a host's
    or pytest's, shared with other loggers) and is left alone. It calls it again after
    Config for uvicorn's handlers, which also catch records propagated from other
    ``uvicorn.*`` loggers. Idempotent; the filter itself is idempotent too, so a record
    filtered twice is unchanged.

    A record on any other ``uvicorn.*`` logger (``uvicorn.protocols.http.h11_impl``, ...) logged
    before Config propagates to ``uvicorn`` without passing its logger filters (Python applies a
    logger's filters only to records logged on that logger) and, with no handler anywhere,
    reaches ``logging.lastResort`` (issue #92). Each call therefore also puts
    :class:`_UvicornRecordsOnly` on ``lastResort``: it escapes the records of ``uvicorn`` and its
    children and leaves every other logger's records as they are.
    """
    import logging

    from aeroforge.textsafe import PrintableLogFilter

    flt = PrintableLogFilter()
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"):
        lg = logging.getLogger(name)
        for x in (lg, *(lg.handlers if handlers else ())):
            if not any(isinstance(f, PrintableLogFilter) for f in x.filters):
                x.addFilter(flt)
    last = logging.lastResort
    if last is not None and not any(isinstance(f, _UvicornRecordsOnly) for f in last.filters):
        last.addFilter(_UvicornRecordsOnly())


class _UvicornRecordsOnly:
    """A filter for ``logging.lastResort``, which every logger without a handler shares: it
    escapes the records of ``uvicorn`` and its child loggers (``PrintableLogFilter``) and
    passes every other record unchanged (issue #92)."""

    def __init__(self) -> None:
        from aeroforge.textsafe import PrintableLogFilter

        self._escape = PrintableLogFilter()

    def filter(self, record: Any) -> bool:
        if record.name == "uvicorn" or record.name.startswith("uvicorn."):
            return self._escape.filter(record)
        return True


def _workers(text: str) -> int:
    """``--workers``: the same bounds as the setting (1 to ``MAX_WORKERS_LIMIT``)."""
    from aeroforge.service.settings import MAX_WORKERS_LIMIT

    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if not 1 <= n <= MAX_WORKERS_LIMIT:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_WORKERS_LIMIT}, not {n}")
    return n


def main(argv: list[str] | None = None) -> None:
    from aeroforge.server.security import DEFAULT_MAX_BODY_BYTES
    from aeroforge.service.settings import MAX_WORKERS_LIMIT

    ap = argparse.ArgumentParser(prog="aeroforge-server", description="Serve the AeroForge API on 127.0.0.1 only.")
    ap.add_argument("--port", type=int, default=PORT, help=f"TCP port on {HOST} (default {PORT})")
    ap.add_argument("--home", help="AeroForge home (default: $AEROFORGE_HOME or <repo>/.aeroforge)")
    ap.add_argument("--workers", type=_workers, default=None,
                    help="concurrent analysis nodes per run for this process only, 1 to "
                    f"{MAX_WORKERS_LIMIT} (never saved; Settings shows it as an override; "
                    "default: the setting)")
    ap.add_argument("--max-body-bytes", type=int, default=DEFAULT_MAX_BODY_BYTES,
                    help=f"largest accepted request body (default {DEFAULT_MAX_BODY_BYTES}, "
                    "10 MiB); larger requests get 413")
    ap.add_argument("--state-dir", type=Path, default=None,
                    help="per-user state directory for the token file and the saved API key "
                    "(default: $AEROFORGE_STATE_DIR or the platform's per-user state "
                    "directory)")
    ap.add_argument("--host-app", choices=["desktop"], default=None,
                    help="the app that started this server (packaging: the desktop app "
                    "passes 'desktop'; Settings then points to its own window for updates)")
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
    ap.add_argument("--exit-with-parent-pipe", action="store_true",
                    help="shut down gracefully when stdin reaches end-of-file or the parent "
                    "process exits (for a supervising parent such as the desktop app, which "
                    "holds stdin open; aeroforge.server.parent_watch)")
    ap.add_argument("--home-lock-wait", type=float, default=HOME_LOCK_WAIT_S, metavar="SECONDS",
                    help="how long to wait for another AeroForge service on the same home to "
                    "stop before refusing to start (one service per home; default "
                    f"{HOME_LOCK_WAIT_S} s)")
    ap.add_argument("--parent-pid", type=int, default=None, metavar="PID",
                    help="with --exit-with-parent-pipe: the supervising parent's process ID, as "
                    "the parent states it, so a parent that dies while this server is still "
                    "starting is noticed (default: the parent seen at start-up)")
    args = ap.parse_args(argv)
    if args.parent_pid is not None and not args.exit_with_parent_pipe:
        ap.error("--parent-pid needs --exit-with-parent-pipe")
    _escape_server_logs(handlers=False)  # on the loggers, before anything logs
    parent_watch = None
    if args.exit_with_parent_pipe:  # armed before anything slow
        from aeroforge.server.parent_watch import ParentWatch, start_reaper

        parent_watch = ParentWatch(grace_s=SHUTDOWN_GRACE_S, parent_pid=args.parent_pid)
        # a watcher outside this interpreter's lock: the bound holds even while a node blocks
        # every Python thread in a C call (POSIX)
        start_reaper(REAPER_BOUND_S)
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
        # The check and the pin are one step: the inode served is the one checked.
        ui_dir, pinned, refused = _pin_default()
    # A served UI and no --ui-origin: accept only this server's own origin. The dev defaults
    # on 47611 would let whoever holds that port redeem a code meant for this server.
    ui_origins = args.ui_origin if args.ui_origin is not None or pinned is None else []
    from aeroforge.project.authority import in_agent_context

    if in_agent_context():
        sys.exit("aeroforge-server: refusing to start inside an AI-agent process")
    if args.state_dir is not None:
        # one state directory for the whole process: the token files, the secret store and
        # the import guard (which refuses every file in it) must agree on it
        os.environ["AEROFORGE_STATE_DIR"] = str(Path(args.state_dir).expanduser().absolute())
    from aeroforge.project.datastore import DowngradeError, guard
    from aeroforge.service.home_lock import HomeInUseError, HomeLock, HomeLockUnavailable
    from aeroforge.service.paths import default_home

    home = Path(args.home).expanduser() if args.home else default_home()
    told_at = [-math.inf]

    def on_activity(rec: dict[str, Any]) -> None:  # the holder reports progress (#152)
        now = time.monotonic()
        if now - told_at[0] >= HOME_LOCK_PROGRESS_EVERY_S:
            told_at[0] = now
            print(f"aeroforge-server: still waiting: another AeroForge process (PID "
                  f"{rec['pid']}) is {rec['progress']}", file=sys.stderr, flush=True)

    try:  # one service per home, held until this process exits
        home_lock = HomeLock.acquire(
            home, wait_s=max(0.0, args.home_lock_wait),
            on_wait=lambda holder: print(f"aeroforge-server: waiting up to {args.home_lock_wait:g} s "
                                         f"for the service using {home} ({holder}) to stop "
                                         "(longer while it reports progress)",
                                         file=sys.stderr, flush=True),
            on_activity=on_activity,
            give_up=(parent_watch.fired.is_set if parent_watch is not None else None))
    except HomeInUseError as e:
        print(f"aeroforge-server: {e}", file=sys.stderr, flush=True)
        sys.exit(EXIT_HOME_IN_USE)
    except HomeLockUnavailable as e:  # serve as before the lock existed, and say so
        home_lock = None
        print(f"aeroforge-server: warning: no lock can be taken on the AeroForge home "
              f"({e.strerror}); serving without the one-service-per-home check",
              file=sys.stderr, flush=True)
    except OSError as e:
        print(f"aeroforge-server: cannot lock the AeroForge home {home}: {e}",
              file=sys.stderr, flush=True)
        sys.exit(1)
    for problem in home_lock.problems if home_lock is not None else ():
        print(f"aeroforge-server: note: {problem}; the other home lock is held",
              file=sys.stderr, flush=True)
    _ = home_lock  # held (by its open descriptors) until the process exits
    try:  # downgrade guard: never serve (and so never write) a home from a newer AeroForge
        guard(home)
    except DowngradeError as e:
        print(f"aeroforge-server: {e}", file=sys.stderr)
        sys.exit(3)
    except ValueError as e:
        sys.exit(f"aeroforge-server: {e}")
    try:
        sock = bind_listener(args.port)
    except PortInUseError:
        print(f"aeroforge-server: {HOST}:{args.port} is already in use by another listener",
              file=sys.stderr, flush=True)
        sys.exit(EXIT_PORT_IN_USE)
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
    # while it is still this one, so a newer server on the same port keeps its files.
    written: dict[Path, tuple[FileStamp, str]] = {}
    service: AeroForgeService | None = None
    shutdown_started: list[float] = []

    def begin_shutdown() -> None:
        if not shutdown_started:
            shutdown_started.append(time.monotonic())
        if service is not None:
            n = service.begin_shutdown()
            if n:
                print(f"aeroforge-server: cancelling {n} running job(s)", file=sys.stderr,
                      flush=True)

    def cleanup() -> None:
        """Remove this server's files, then let the cancelled jobs end, within
        ``SHUTDOWN_GRACE_S`` of the start of the shutdown; a job or node that does not stop
        by then does not keep the process alive."""
        remove_token_file(tfile, token, written)
        begin_shutdown()
        if service is None:
            return
        deadline = shutdown_started[0] + SHUTDOWN_GRACE_S
        stuck = service.finish_shutdown(deadline) + _lingering_node_threads(deadline)
        if stuck:
            print(f"aeroforge-server: {len(stuck)} job(s) or node(s) did not stop within "
                  f"{SHUTDOWN_GRACE_S} s; exiting without them", file=sys.stderr, flush=True)
            with contextlib.suppress(Exception):
                sys.stdout.flush()
            os._exit(1)

    try:
        service = AeroForgeService(home, max_workers=args.workers, host_app=args.host_app)
        # opening each project repairs a crash between log append and head update; a log
        # that still fails its integrity check is reported here (and in /projects summaries).
        for pid, problem in service.log_problems():  # project text: control chars escaped
            print(f"WARNING: project '{printable(pid)}': event log integrity check failed: "
                  f"{printable(problem)}", file=sys.stderr, flush=True)
        # staging files of writes a crash cut short, unmodified for an hour (#206)
        for pid, removed in service.sweep_staging().items():
            if removed is None:  # skipped, never waited for
                print(f"project '{printable(pid)}': another process holds the project lock; "
                      "staging leftovers not swept (python -m aeroforge.project "
                      "sweep-staging sweeps them later)", file=sys.stderr, flush=True)
                continue
            print(f"project '{printable(pid)}': removed {len(removed)} staging leftover(s) "
                  "of interrupted writes", file=sys.stderr, flush=True)
        # Installing, updating or removing components over the API needs a confirmation
        # typed on this server's terminal; a server without one (the desktop app's) refuses.
        confirmations = None
        if _is_terminal(sys.stdin) and _is_terminal(sys.stderr):
            from aeroforge.components.service_api import ConfirmationBroker, tty_prompt

            confirmations = ConfirmationBroker(tty_prompt)
        # The built-in assistant detects agent CLIs when its panel first asks, locally.
        app = create_app(
            service,
            token=token, port=args.port, max_body_bytes=args.max_body_bytes,
            ui_origins=ui_origins, ui_dir=pinned, launch_codes=codes,
            component_confirmations=confirmations,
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
            # Never a live code in a log: it may be readable by other users.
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
        if args.exit_with_parent_pipe:
            # The supervising parent's handshake: this line reaches only the parent,
            # through this process's own stdout pipe, so a token file another server wrote
            # can never be taken for this server's. It names the token by a digest only.
            print(ready_line(token), flush=True)
        config = uvicorn.Config(app, host=HOST, port=args.port, log_level="info",
                                timeout_graceful_shutdown=SHUTDOWN_GRACE_S)
        _escape_server_logs()  # again after Config, which created uvicorn's handlers
        server = _Server(config, cleanup=cleanup, on_shutdown=begin_shutdown)
        if parent_watch is not None:
            parent_watch.attach(server)  # stops it at once if the parent is already gone
        server.run(sockets=[sock])
    finally:
        sock.close()
        cleanup()


if __name__ == "__main__":  # pragma: no cover
    main()
