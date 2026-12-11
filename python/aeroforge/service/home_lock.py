"""One AeroForge service per home (DV-20): an exclusive lock taken at start-up and held until
the process exits.

The lock is an OS file lock (``flock`` on POSIX, ``msvcrt.locking`` on Windows) on
``<home>.lock``, a file next to the home directory, never inside it (a file inside would make an
empty home look like data version 0 to the datastore). The operating system releases the lock
when the process ends for any reason, SIGKILL and crashes included, so a stale lock file never
blocks anything; its content (the holder's PID) is only for messages.

``aeroforge-server`` takes it before it binds its port; ``python -m aeroforge.project.datastore
migrate`` takes it too, so a migration never runs under a live service. A second service on the
same home waits up to ``wait_s`` (an orphaned service still shutting down is allowed to finish,
D-022) and then refuses to start.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

__all__ = ["HomeInUseError", "HomeLock", "lock_path"]


class HomeInUseError(RuntimeError):
    """Another process holds the home's lock."""


def lock_path(home: Path) -> Path:
    """``<home>.lock`` beside the home directory (symlinks resolved, so every spelling of one
    home shares one lock)."""
    h = Path(home).expanduser().resolve()
    return h.with_name(h.name + ".lock")


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


class HomeLock:
    """An acquired home lock; :meth:`release` (or process exit) gives it up."""

    def __init__(self, path: Path, fd: int) -> None:
        self.path = path
        self._fd: int | None = fd

    @classmethod
    def acquire(cls, home: Path, *, wait_s: float = 0.0, poll_s: float = 0.2,
                on_wait: Callable[[str], None] | None = None,
                give_up: Callable[[], bool] | None = None) -> HomeLock:
        """Take the lock of ``home``, waiting up to ``wait_s`` seconds; ``on_wait(holder)`` is
        called once if it has to wait, and the wait ends early (:class:`HomeInUseError`) when
        ``give_up()`` is true. Raises :class:`HomeInUseError` if it stays taken."""
        path = lock_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o600)
        try:
            if os.name != "nt":
                os.set_inheritable(fd, False)
            deadline = time.monotonic() + wait_s
            told = False
            while not _try_lock(fd):
                if time.monotonic() >= deadline or (give_up is not None and give_up()):
                    raise HomeInUseError(
                        f"the AeroForge home {Path(home)} is in use by another AeroForge service "
                        f"({_holder(path)}); stop it first")
                if not told and on_wait is not None:
                    on_wait(_holder(path))
                    told = True
                time.sleep(poll_s)
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except BaseException:
            os.close(fd)
            raise
        return cls(path, fd)

    def release(self) -> None:
        if self._fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._fd)  # closing the descriptor releases the lock
            self._fd = None


def _holder(path: Path) -> str:
    try:
        pid = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        pid = ""
    return f"PID {pid}" if pid.isdigit() else "unknown process"
