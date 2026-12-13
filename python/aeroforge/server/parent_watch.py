"""Shut the server down when the process that started it is gone (desktop shell, D-022).

The desktop shell starts the server as a child process. If the shell is killed (SIGKILL,
a crash, a forced quit), it cannot stop the server, which would keep holding the port and
the token. With ``--exit-with-parent-pipe`` the server watches its parent in two ways:

* **The pipe (primary).** The shell holds the write end of the server's stdin and never
  writes to it. The operating system closes that end when the shell exits for any reason,
  so a read on stdin returns end-of-file: the parent is gone. This works the same on
  macOS, Linux and Windows and has no race with process-ID reuse. On Windows the pipe is
  polled (``PeekNamedPipe``) instead of read: a blocked read on it makes other threads hang
  (:func:`_win_pipe_until_eof`).
* **The parent watchdog (fallback).** A thread polls the parent: on POSIX, ``os.getppid()``
  changes when the parent dies (the child is re-parented); on Windows, a handle to the
  parent process opened at start-up becomes signalled when it exits (an open handle also
  keeps the process ID from being reused).

The watch is armed first thing in ``main()`` (:class:`ParentWatch`), before the slow imports
and before any file is written, and the server is attached once it exists (DV-13). The parent
may already be gone by then: the spawner passes its own PID (``--parent-pid``, the desktop
shell does) and a different ``getppid()`` means gone; without it, a parent PID of 1 (re-parented
to launchd/init) at arming means gone. A parent that died before the server exists stops the
server as soon as it is attached, with the same cleanup.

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

__all__ = ["PARENT_GONE_GRACE_S", "ParentWatch", "parent_alive_probe", "start_reaper",
           "stop_server_with_parent", "watch_parent"]

_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0
_WAIT_FAILED = 0xFFFFFFFF


def parent_alive_probe(parent_pid: int | None = None) -> Callable[[float], bool]:
    """A function ``alive(wait_s)`` that waits up to ``wait_s`` and returns whether the
    parent of this process still exists.

    ``parent_pid`` is the parent's PID as the parent itself stated it (``--parent-pid``);
    without it, the parent at the time of the call. On POSIX the parent is gone when
    ``getppid()`` differs from it; without ``parent_pid``, a ``getppid()`` of 1 at the call
    means the parent had already died (the process was re-parented to launchd/init)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = k32.OpenProcess(_SYNCHRONIZE, False, parent_pid or os.getppid())
        if not handle:  # the parent has already exited
            return lambda wait_s: False

        def alive_win(wait_s: float) -> bool:
            r = k32.WaitForSingleObject(handle, int(wait_s * 1000))
            if r == _WAIT_FAILED:  # never with a valid handle; wait anyway rather than spin
                threading.Event().wait(wait_s)
                return True
            return r != _WAIT_OBJECT_0

        return alive_win

    ppid = parent_pid if parent_pid is not None else os.getppid()
    if parent_pid is None and ppid == 1:
        return lambda wait_s: False

    def alive_posix(wait_s: float) -> bool:
        if os.getppid() != ppid:
            return False
        threading.Event().wait(wait_s)
        return os.getppid() == ppid

    return alive_posix


#: How often the Windows pipe watch looks at the pipe [s] (:func:`_win_pipe_until_eof`)
_PIPE_POLL_S = 0.1
_FILE_TYPE_PIPE = 3


def _win_pipe_until_eof(fd: int, poll_s: float = _PIPE_POLL_S) -> bool:
    """Windows: return once every write end of the pipe ``fd`` is closed, without ever leaving
    a read pending; False at once if ``fd`` is not a pipe.

    A synchronous ``ReadFile`` that waits on an anonymous pipe holds the file object's lock,
    and every other call on that file object waits behind it, among them ``GetFileType``, which
    the C runtime of a DLL calls on the standard handles while the DLL loads. With a read
    blocked on stdin, the service hung in ``import numpy`` (found on Windows Server 2025 by
    ``tests/test_parent_watch.py``). ``PeekNamedPipe`` returns at once: it fails
    (``ERROR_BROKEN_PIPE``) once the parent's end is closed, and data the parent wrote is read
    only when it is already there, so the read never waits."""
    import ctypes
    import msvcrt
    import time
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileType.argtypes = [wintypes.HANDLE]
    k32.GetFileType.restype = wintypes.DWORD
    k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                  wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD]
    k32.PeekNamedPipe.restype = wintypes.BOOL
    try:
        handle = msvcrt.get_osfhandle(fd)
    except OSError:  # no handle: as a failed read on POSIX, the parent counts as gone
        return True
    if k32.GetFileType(handle) != _FILE_TYPE_PIPE:
        return False
    avail = wintypes.DWORD()
    while True:
        if not k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
            return True  # ERROR_BROKEN_PIPE: the parent's end is closed
        if avail.value:
            try:
                if not os.read(fd, min(avail.value, 4096)):
                    return True
            except OSError:
                return True
        else:
            time.sleep(poll_s)


def _read_until_eof(fd: int) -> None:
    if sys.platform == "win32" and _win_pipe_until_eof(fd):  # pragma: no cover - Windows
        return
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
#: (``aeroforge.server.cli.SHUTDOWN_GRACE_S``, uvicorn's ``timeout_graceful_shutdown``), and
#: below the desktop shell's ``STOP_GRACE``.
PARENT_GONE_GRACE_S = 10.0


class ParentWatch:
    """``--exit-with-parent-pipe``: watch the parent from start-up on (DV-13) and, once the
    parent is gone, ask the attached uvicorn server for a graceful shutdown (the same path as
    SIGTERM, cleanup included), forced after ``grace_s``. If the parent is gone before a
    server is attached, the server is stopped as soon as it is attached. Logs to stderr only:
    stdout may be a pipe to the dead parent."""

    def __init__(self, *, grace_s: float = PARENT_GONE_GRACE_S, parent_pid: int | None = None,
                 pipe_fd: int | None = 0, poll_s: float = 1.0,
                 probe: Callable[[float], bool] | None = None) -> None:
        self._grace_s = grace_s
        self._lock = threading.Lock()
        self._server: object | None = None
        self._stopped = False
        self.reason: str | None = None
        self.fired = watch_parent(self._gone, pipe_fd=pipe_fd, poll_s=poll_s,
                                  probe=probe or parent_alive_probe(parent_pid))

    def _gone(self, reason: str) -> None:
        print(f"aeroforge-server: {reason}; shutting down", file=sys.stderr, flush=True)
        with self._lock:
            self.reason = reason
        self._stop()

    def attach(self, server: object) -> threading.Event:
        """Stop ``server`` when the parent is gone (now, if it already is)."""
        with self._lock:
            self._server = server
        self._stop()
        return self.fired

    def _stop(self) -> None:
        with self._lock:
            server = self._server
            if server is None or self.reason is None or self._stopped:
                return
            self._stopped = True
        server.should_exit = True  # type: ignore[attr-defined]
        force = threading.Timer(self._grace_s, setattr, (server, "force_exit", True))
        force.daemon = True
        force.start()


#: The reaper (DV-28): a separate, minimal Python process with its own interpreter lock. It reads
#: the same stdin pipe as the server (end-of-file: the parent is gone) and its own stdin, a pipe
#: whose write end only the server holds (end-of-file: the server is gone, so it exits). Once
#: the parent is gone it gives the server ``bound`` seconds and then kills it, if the server is
#: still its parent. Kept free of imports beyond the standard library, and of this package's
#: module names (process listings match the server by them).
_REAPER = r"""
import os, signal, sys, threading, time
server, bound, parent_fd = int(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
gone = threading.Event()
def until_eof(fd, then):
    try:
        while os.read(fd, 4096):
            pass
    except OSError:
        pass
    then()
threading.Thread(target=until_eof, args=(0, lambda: os._exit(0)), daemon=True).start()
threading.Thread(target=until_eof, args=(parent_fd, gone.set), daemon=True).start()
gone.wait()
time.sleep(bound)
if os.getppid() == server:
    sys.stderr.write(f"aeroforge reaper: the service (PID {server}) is still running {bound:g} s "
                     "after its parent ended (a node holding the interpreter lock?); killing it\n")
    sys.stderr.flush()
    os.kill(server, signal.SIGKILL)
"""


def start_reaper(bound_s: float, *, pipe_fd: int = 0) -> object | None:
    """POSIX: start the reaper (:data:`_REAPER`, DV-28) for this process and return its
    ``Popen``; None on Windows, where the bound holds only for nodes that release the GIL.

    The server's own watch (:class:`ParentWatch`) runs on Python threads: a node stuck in a C
    call that holds the GIL would keep them, and so the whole orphaned service, from running
    until the call returns. The reaper does not share that lock. It ends the service only when
    the parent is gone and the service is still alive ``bound_s`` later, which a service that
    can run never is: its own shutdown ends within ``SHUTDOWN_GRACE_S``."""
    if os.name == "nt":
        return None
    import subprocess

    parent = os.dup(pipe_fd)  # inheritable only through pass_fds
    r, w = os.pipe()  # the reaper's stdin; this process holds the write end until it exits
    try:
        return subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", _REAPER, str(os.getpid()), f"{bound_s:g}",
             str(parent)],
            stdin=r, stdout=subprocess.DEVNULL, pass_fds=(parent,), close_fds=True)
    finally:
        os.close(r)
        os.close(parent)
        os.set_inheritable(w, False)
        _REAPER_PIPES.append(w)  # never closed: closing it would end the reaper


_REAPER_PIPES: list[int] = []


def stop_server_with_parent(server: object, *, grace_s: float = PARENT_GONE_GRACE_S,
                            **watch: object) -> threading.Event:
    """Watch the parent from now on and stop ``server`` once it is gone (a
    :class:`ParentWatch` attached at once). ``aeroforge-server`` arms its watch earlier."""
    return ParentWatch(grace_s=grace_s, **watch).attach(server)  # type: ignore[arg-type]
