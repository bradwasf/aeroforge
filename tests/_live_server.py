"""Start live servers and long-lived helper processes that never outlive this test process.

A live-server test once left an ``aeroforge-server`` running for 13 hours after its checkout
was deleted: the test process died (SIGKILL, a crashed xdist worker, a timeout) before its
``finally`` could stop the server. Every test that starts a server or another long-lived child
as a subprocess goes through this module instead, so the child is tied to this process's life
whatever way it ends. ``tests/test_live_server_hygiene.py`` enforces that.

* **AeroForge servers** (:func:`start_server`, :func:`run_server`) run with the server's own
  supervised mode, ``--exit-with-parent-pipe --parent-pid <this PID>``
  (``aeroforge.server.parent_watch``, the mechanism the desktop shell uses): this process holds
  the write end of the server's stdin and never writes to it. The operating system closes it
  when this process exits for any reason, the server reads end-of-file and shuts down
  gracefully (cleanup included) within ``SHUTDOWN_GRACE_S``; the parent watchdog and, on POSIX,
  the reaper (``REAPER_BOUND_S``) back that up.
* **Other programs** (the Vite dev server, a client blocked on a FIFO, ...) cannot take that
  flag, so :func:`start_tethered` runs them under a small tether process (:data:`_TETHER`,
  POSIX). The tether leads a new process group and session, so the program and everything it
  starts (node, esbuild) share one group that nothing else is in. It watches the same kind of
  pipe and its parent PID, and once this process is gone, or the program ends, it sends SIGTERM
  to the whole group, waits up to :data:`TETHER_GRACE_S` and then sends SIGKILL to what is left.
  :func:`stop_tethered` is the finalizer: it closes the pipe (the same teardown) and kills the
  group if the tether does not finish in time.

Only the pipe and parent-PID checks are used, nothing that matches processes by name, so a
test can never stop a process it did not start.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
from collections.abc import Sequence
from typing import Any

__all__ = ["ENTRY", "TETHER_GRACE_S", "free_port", "run_server", "start_server",
           "start_tethered", "stop_server", "stop_tethered"]

#: The server's entry point, as ``python -c`` code (``aeroforge-server`` = ``aeroforge.server.cli:main``).
ENTRY = "from aeroforge.server.cli import main; main()"

#: How long the tether waits after SIGTERM before it kills the rest of its process group.
TETHER_GRACE_S = 5.0


def free_port() -> int:
    """A loopback port the OS picks (port 0), so concurrent sessions never collide on a
    fixed range. The port is free when returned; the caller binds it a moment later."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _server_argv(args: Sequence[object], code: str) -> list[str]:
    # --parent-pid states this process as the parent: a server whose parent dies before the
    # watch is armed still notices (parent_watch, DV-13). Only valid for a direct child.
    return [sys.executable, "-c", code, *map(str, args),
            "--exit-with-parent-pipe", "--parent-pid", str(os.getpid())]


def _no_stdin(kw: dict[str, Any]) -> None:
    if "stdin" in kw or "input" in kw:
        raise TypeError("the server's stdin is the parent pipe; it cannot be set")


def start_server(*args: object, code: str = ENTRY, **popen: Any) -> subprocess.Popen:
    """``subprocess.Popen`` of ``aeroforge-server *args`` tied to this process.

    ``args`` are the server's own options (``--port``, ``--home``, ...). ``code`` replaces the
    ``python -c`` entry code (a wrapper that patches the server, then calls
    ``aeroforge.server.cli.main``, which must read ``sys.argv``). Every other keyword goes to
    ``Popen``, except ``stdin``: it is a pipe whose write end this process keeps open
    (``proc.stdin``), and closing it is a graceful stop."""
    _no_stdin(popen)
    return subprocess.Popen(_server_argv(args, code), stdin=subprocess.PIPE, **popen)


def stop_server(proc: subprocess.Popen, sig: int = signal.SIGTERM, timeout: float = 20.0) -> None:
    """Stop a server from :func:`start_server` gracefully (it removes its token, launch-link and
    origin files), killing it only if it has not exited within ``timeout``.

    On POSIX the stop is ``sig`` (SIGTERM by default, as a service manager or a terminal sends).
    On Windows no signal is a graceful stop (``send_signal(SIGTERM)`` is ``TerminateProcess``:
    no clean-up runs), so the stop is the one the desktop shell uses there: close the parent
    pipe; the server reads end-of-file and shuts down the same way."""
    if proc.poll() is None:
        if os.name == "nt":
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        else:
            proc.send_signal(sig)
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)


def run_server(*args: object, code: str = ENTRY, timeout: float,
               **run: Any) -> subprocess.CompletedProcess:
    """``subprocess.run`` of ``aeroforge-server *args`` tied to this process, for a server that
    is expected to refuse to start (bad options, a port or home in use, ...). The server's
    stdin is a pipe whose write end this process holds until the run returns, so a server
    that starts after all still ends with this process (and ``timeout`` ends it before)."""
    _no_stdin(run)
    r, w = os.pipe()  # not inheritable (PEP 446): only the server gets the read end
    try:
        return subprocess.run(_server_argv(args, code), stdin=r, timeout=timeout, **run)
    finally:
        os.close(r)
        os.close(w)


#: The tether (POSIX). argv: the PID of the process that must stay alive, then the program.
#: Kept to the standard library and run with ``-I -S``.
_TETHER = r"""
import os, signal, subprocess, sys, threading, time
parent, grace = int(sys.argv[1]), float(sys.argv[2])
child = subprocess.Popen(sys.argv[3:], stdin=subprocess.DEVNULL)
done = threading.Event()
def pipe():
    try:
        while os.read(0, 4096):
            pass
    except OSError:
        pass
    done.set()
def ended():
    child.wait()
    done.set()
threading.Thread(target=pipe, daemon=True).start()
threading.Thread(target=ended, daemon=True).start()
while not done.wait(0.5) and os.getppid() == parent:
    pass
signal.signal(signal.SIGTERM, signal.SIG_IGN)  # only now: the child must not inherit it
try:
    os.killpg(0, signal.SIGTERM)
except OSError:
    pass
try:
    child.wait(grace)
except subprocess.TimeoutExpired:
    pass
time.sleep(0.2)  # grandchildren that handle SIGTERM after the child exited
os.killpg(0, signal.SIGKILL)  # whatever is left in the group, this tether included
"""


def start_tethered(argv: Sequence[object], **popen: Any) -> subprocess.Popen:
    """Run a program that is not an AeroForge server (e.g. Vite) so that it, and every process
    it starts, ends when this process ends or the program ends (see the module docstring).
    The returned ``Popen`` is the tether's (on Windows: the program's own, in a new process
    group, with no tether: stopped only by :func:`stop_tethered`). Stop it with
    :func:`stop_tethered` in a ``finally``. ``popen`` goes to ``Popen``, except ``stdin`` and
    ``start_new_session``."""
    if "stdin" in popen or "start_new_session" in popen:
        raise TypeError("stdin and the session are the tether's")
    if os.name == "nt":
        return subprocess.Popen([str(a) for a in argv], stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **popen)
    return subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", _TETHER, str(os.getpid()), f"{TETHER_GRACE_S:g}",
         *map(str, argv)],
        stdin=subprocess.PIPE, start_new_session=True, **popen)


def stop_tethered(proc: subprocess.Popen, timeout: float = TETHER_GRACE_S + 10) -> None:
    """Finalizer for :func:`start_tethered`: end the program and its process group."""
    if os.name == "nt":
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout)
        return
    if proc.stdin is not None and not proc.stdin.closed:
        proc.stdin.close()  # the tether's teardown: SIGTERM, grace, SIGKILL
    try:
        proc.wait(timeout)  # a tether that ends by itself has already killed its whole group
    except subprocess.TimeoutExpired:
        # still alive and not reaped, so the group (PGID = the tether's PID) is still ours;
        # after a reap that PID could belong to someone else's group
        with contextlib.suppress(ProcessLookupError):  # it ended right at the timeout
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)
