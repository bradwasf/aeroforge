"""Shut the server down when the process that started it is gone (desktop shell, D-022).

The desktop shell starts the server as a child process. If the shell is killed (SIGKILL,
a crash, a forced quit), it cannot stop the server, which would keep holding the port and
the token. With ``--exit-with-parent-pipe`` the server watches its parent in two ways:

* **The pipe (primary).** The shell holds the write end of the server's stdin and never
  writes to it. The operating system closes that end when the shell exits for any reason,
  so a read on stdin returns end-of-file: the parent is gone. This works the same on
  macOS, Linux and Windows and has no race with process-ID reuse.
* **The parent watchdog (fallback).** A thread polls the parent: on POSIX, ``os.getppid()``
  changes when the parent dies (the child is re-parented); on Windows, a handle to the
  parent process opened at start-up becomes signalled when it exits (an open handle also
  keeps the process ID from being reused).

Either one calls ``on_gone`` once, with a reason; the server then shuts down gracefully,
including its cleanup of the token, launch-link and origin files.

Opt-in only: without the flag nothing reads stdin, so a server started from a terminal is
unaffected.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable

__all__ = ["PARENT_GONE_GRACE_S", "parent_alive_probe", "stop_server_with_parent", "watch_parent"]

_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0


def parent_alive_probe() -> Callable[[float], bool]:
    """A function ``alive(wait_s)`` that waits up to ``wait_s`` and returns whether the
    parent of this process still exists. Bound to the parent at the time of the call."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = k32.OpenProcess(_SYNCHRONIZE, False, os.getppid())
        if not handle:  # the parent has already exited
            return lambda wait_s: False

        def alive_win(wait_s: float) -> bool:
            return k32.WaitForSingleObject(handle, int(wait_s * 1000)) != _WAIT_OBJECT_0

        return alive_win

    ppid = os.getppid()

    def alive_posix(wait_s: float) -> bool:
        if os.getppid() != ppid:
            return False
        threading.Event().wait(wait_s)
        return os.getppid() == ppid

    return alive_posix


def _read_until_eof(fd: int) -> None:
    while True:
        try:
            if not os.read(fd, 4096):
                return
        except InterruptedError:
            continue
        except OSError:
            return


def watch_parent(on_gone: Callable[[str], None], *, pipe_fd: int | None = 0,
                 poll_s: float = 1.0,
                 probe: Callable[[float], bool] | None = None) -> threading.Event:
    """Start the watcher threads (daemon) and return an event that is set once the parent is
    gone. ``on_gone(reason)`` runs exactly once. ``pipe_fd=None`` disables the pipe (tests)."""
    fired = threading.Event()
    lock = threading.Lock()

    def gone(reason: str) -> None:
        with lock:
            if fired.is_set():
                return
            fired.set()
        on_gone(reason)

    if pipe_fd is not None:
        def pipe() -> None:
            _read_until_eof(pipe_fd)
            gone("the parent's pipe was closed (parent exited)")

        threading.Thread(target=pipe, name="parent-pipe", daemon=True).start()

    alive = probe or parent_alive_probe()

    def watchdog() -> None:
        while not fired.is_set():
            if not alive(poll_s):
                gone("the parent process is gone")
                return

    threading.Thread(target=watchdog, name="parent-watchdog", daemon=True).start()
    return fired


#: After the parent is gone, the longest wait for open connections before the shutdown is
#: forced (the cleanup still runs). The same value as the server's own shutdown bound
#: (``SHUTDOWN_GRACE_S``), and below the desktop shell's ``STOP_GRACE``.
PARENT_GONE_GRACE_S = 10.0


def stop_server_with_parent(server: object, *, grace_s: float = PARENT_GONE_GRACE_S,
                            **watch: object) -> threading.Event:
    """``--exit-with-parent-pipe``: ask the uvicorn ``server`` for a graceful shutdown (the
    same path as SIGTERM, cleanup included) once its parent is gone, forced after
    ``grace_s``. Logs to stderr only: stdout may be a pipe to the dead parent."""

    def gone(reason: str) -> None:
        print(f"aeroforge-server: {reason}; shutting down", file=sys.stderr, flush=True)
        server.should_exit = True  # type: ignore[attr-defined]
        force = threading.Timer(grace_s, setattr, (server, "force_exit", True))
        force.daemon = True
        force.start()

    return watch_parent(gone, **watch)  # type: ignore[arg-type]
