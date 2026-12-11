"""One AeroForge service per home (DV-20): an exclusive lock taken at start-up and held until
the process exits.

Two OS locks (``flock`` on POSIX, ``msvcrt.locking`` on Windows), always taken in this order:

1. ``<home>.lock``, a file next to the home directory, never inside it (a file inside would make
   an empty home look like data version 0 to the datastore). It exists before the home does and
   carries the holder's PID for messages.
2. POSIX: the home directory itself (``flock`` on a read-only descriptor of the directory). A
   deleted or replaced ``<home>.lock`` cannot undo it, so a second service never runs beside a
   first whose lock file was removed (DV-34). On Windows an open lock file cannot be deleted
   while it is held, which gives the same guarantee.

The operating system releases both when the process ends for any reason, SIGKILL and crashes
included, so a stale lock file never blocks anything.

``aeroforge-server`` takes them before it binds its port; ``python -m aeroforge.project.datastore
migrate`` and ``restore`` take them too, so a migration never runs under a live service. A second
service on the same home waits up to ``wait_s`` (an orphaned service still shutting down is
allowed to finish, D-022) and then refuses to start (:class:`HomeInUseError`).

Where a lock cannot be taken at all (DV-26): ``<home>.lock`` cannot be created (a home at a
volume root, whose parent is not writable; a read-only volume; a planted symlink, which is never
followed), or the filesystem has no working ``flock`` (some network filesystems: ``ENOTSUP``,
``ENOLCK``). The other lock then still excludes a second service, and :attr:`HomeLock.problems`
says what was skipped. If neither can be taken, :class:`HomeLockUnavailable` is raised; the
server then serves without the guarantee, as it did before the lock existed (round 3), after a
one-line warning (project writes on such a filesystem still go through the project lock).
"""

from __future__ import annotations

import contextlib
import errno
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

__all__ = ["HomeInUseError", "HomeLock", "HomeLockUnavailable", "lock_path"]

#: ``flock`` errors that mean "this filesystem does not lock", not "someone holds it"
_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.EINVAL, errno.ENOSYS}


class HomeInUseError(RuntimeError):
    """Another process holds the home's lock."""


class HomeLockUnavailable(OSError):
    """Neither lock can be taken on this home (DV-26); ``strerror`` is a one-line reason.
    Nothing is held."""


def lock_path(home: Path) -> Path:
    """``<home>.lock`` beside the home directory (symlinks resolved, so every spelling of one
    home shares one lock)."""
    h = Path(home).expanduser().resolve()
    return h.with_name(h.name + ".lock")


def _try_lock(fd: int) -> bool:
    """True if locked, False if another process holds it; OSError if locks are unsupported."""
    if sys.platform == "win32":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            if isinstance(e, PermissionError) or e.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _reason(e: OSError) -> str:
    name = errno.errorcode.get(e.errno or 0, "")
    return f"{e.strerror or e}" + (f" ({name})" if name else "")


class HomeLock:
    """An acquired home lock; :meth:`release` (or process exit) gives it up."""

    def __init__(self, path: Path, fds: list[int], problems: list[str]) -> None:
        self.path = path
        self._fds = fds
        #: what could not be locked, one line each (empty normally)
        self.problems = problems

    @classmethod
    def acquire(cls, home: Path, *, wait_s: float = 0.0, poll_s: float = 0.2,
                on_wait: Callable[[str], None] | None = None,
                give_up: Callable[[], bool] | None = None) -> HomeLock:
        """Take the locks of ``home``, waiting up to ``wait_s`` seconds; ``on_wait(holder)`` is
        called once if it has to wait, and the wait ends early when ``give_up()`` is true.
        Raises :class:`HomeInUseError` if a lock stays taken and :class:`HomeLockUnavailable`
        if neither can be taken at all."""
        home = Path(home).expanduser().resolve()
        path = lock_path(home)
        problems: list[str] = []
        opened: list[tuple[str, int]] = []
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            flags = (os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0))
            opened.append(("file", os.open(path, flags, 0o600)))
        except OSError as e:
            problems.append(f"cannot open the lock file {path}: {_reason(e)}")
        if os.name != "nt":
            try:
                home.mkdir(parents=True, exist_ok=True)
                opened.append(("dir", os.open(home, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))))
            except OSError as e:
                problems.append(f"cannot open the home directory {home}: {_reason(e)}")
        held: list[tuple[str, int]] = []
        try:
            deadline = time.monotonic() + wait_s
            told = False
            for kind, fd in list(opened):  # file first, then directory: never a deadlock
                if os.name != "nt":
                    os.set_inheritable(fd, False)
                while True:
                    try:
                        ok = _try_lock(fd)
                    except OSError as e:
                        if e.errno not in _UNSUPPORTED:
                            raise
                        problems.append(f"the filesystem of {path if kind == 'file' else home} "
                                        f"does not support locks: {_reason(e)}")
                        break
                    if ok:
                        held.append((kind, fd))
                        break
                    if time.monotonic() >= deadline or (give_up is not None and give_up()):
                        raise HomeInUseError(
                            f"the AeroForge home {home} is in use by another AeroForge service "
                            f"({_holder(path)}); stop it first")
                    if not told and on_wait is not None:
                        on_wait(_holder(path))
                        told = True
                    time.sleep(poll_s)
            if not held:
                raise HomeLockUnavailable(
                    errno.ENOLCK, "; ".join(problems) or f"no lock can be taken on {home}")
            for kind, fd in held:
                if kind == "file":
                    os.ftruncate(fd, 0)
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except BaseException:
            for _kind, fd in opened:
                with contextlib.suppress(OSError):
                    os.close(fd)
            raise
        for _kind, fd in opened:  # an unsupported one is useless: close it
            if (_kind, fd) not in held:
                with contextlib.suppress(OSError):
                    os.close(fd)
        return cls(path, [fd for _kind, fd in held], problems)

    def release(self) -> None:
        for fd in self._fds:
            with contextlib.suppress(OSError):
                os.close(fd)  # closing the descriptor releases the lock
        self._fds = []


def _holder(path: Path) -> str:
    try:
        pid = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        pid = ""
    return f"PID {pid}" if pid.isdigit() else "unknown process"
