"""Portable exclusive inter-process file locks (issue #25).

One implementation for every lock AeroForge takes on a file (project ``.lock``, the service
home lock, the component store lock):

* **POSIX**: ``fcntl.flock(fd, LOCK_EX[|LOCK_NB])``: an advisory lock on the open file
  description, released when the last descriptor referring to it is closed (also on
  ``SIGKILL``). Unreliable on some network file systems (NFS); the error is passed on.
* **Windows**: ``msvcrt.locking`` on **byte 0** (the descriptor is moved to offset 0
  first): a mandatory byte-range lock, ``LockFile``/``UnlockFile`` underneath, released by
  the OS when the handle is closed or the process ends. ``LK_NBLCK`` fails at once with
  ``EACCES`` (or ``EDEADLOCK``, errno 36 on Windows) when another handle holds the byte;
  ``LK_LOCK`` retries 10 times about once a second and then raises ``EDEADLOCK``: the
  blocking :func:`lock` keeps retrying, so it waits like ``flock`` does.

The backends are passed in as module objects (``fcntl``, ``msvcrt``, or stand-ins with the
same attributes) so callers that let tests replace them keep doing so, and so the Windows
dispatch is unit-tested on POSIX with a stand-in (``tests/test_portable_locks.py``).
The Windows branch is written to the documented ``msvcrt.locking`` semantics and is tested on
Windows x64 and arm64 (run https://github.com/bradwasf/aeroforge/actions/runs/49197995476:
exclusion between processes, a blocking :func:`lock` waiting past ``LK_LOCK``'s give-up, release
by a killed holder; ``tests/test_windows_only.py``).
"""

from __future__ import annotations

import errno
import os
import sys
from types import ModuleType
from typing import Any

__all__ = ["HELD_ERRNOS", "backends", "cross_process", "lock", "try_lock", "unlock"]

try:  # POSIX
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows
    _fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None  # type: ignore[assignment]

#: ``msvcrt.locking`` errno values meaning "another handle holds the byte": ``EACCES`` (13,
#: locking violation) and Windows ``EDEADLOCK`` (36; ``errno.EDEADLK`` on Windows). Only
#: consulted on the msvcrt branch, so the POSIX meaning of 36 does not matter.
HELD_ERRNOS = frozenset({errno.EACCES, 36, errno.EDEADLK})

_UNSET: Any = object()


def backends() -> tuple[ModuleType | None, ModuleType | None]:
    """``(fcntl, msvcrt)`` of this platform; each ``None`` where it does not exist."""
    return _fcntl, _msvcrt


def _pick(flock: Any, wlock: Any) -> tuple[Any, Any]:
    if flock is _UNSET and wlock is _UNSET:
        return _fcntl, _msvcrt
    return (None if flock is _UNSET else flock), (None if wlock is _UNSET else wlock)


def cross_process(flock: Any = _UNSET, wlock: Any = _UNSET) -> bool:
    """True if a backend exists, so the lock also excludes other processes."""
    f, w = _pick(flock, wlock)
    return f is not None or w is not None


def try_lock(fd: int, *, flock: Any = _UNSET, wlock: Any = _UNSET) -> bool:
    """Take the lock without waiting.

    Returns True if it is now held, False if another process holds it. Raises ``OSError``
    for any other failure (no lock support: ``ENOLCK``, ``ENOTSUP``, …) and
    ``RuntimeError`` if neither backend exists.
    """
    f, w = _pick(flock, wlock)
    if f is not None:
        try:
            f.flock(fd, f.LOCK_EX | f.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    if w is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            w.locking(fd, w.LK_NBLCK, 1)
        except OSError as e:
            if isinstance(e, PermissionError) or e.errno in HELD_ERRNOS:
                return False
            raise
        return True
    raise RuntimeError(f"no file-lock backend on {sys.platform}")


def lock(fd: int, *, flock: Any = _UNSET, wlock: Any = _UNSET) -> None:
    """Take the lock, waiting as long as another process holds it."""
    f, w = _pick(flock, wlock)
    if f is not None:
        f.flock(fd, f.LOCK_EX)
        return
    if w is not None:
        while True:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                w.locking(fd, w.LK_LOCK, 1)
                return
            except OSError as e:  # LK_LOCK gives up after ~10 s: keep waiting
                if not (isinstance(e, PermissionError) or e.errno in HELD_ERRNOS):
                    raise
    raise RuntimeError(f"no file-lock backend on {sys.platform}")


def unlock(fd: int, *, flock: Any = _UNSET, wlock: Any = _UNSET) -> None:
    """Release a lock taken by :func:`lock` or :func:`try_lock` on ``fd``."""
    f, w = _pick(flock, wlock)
    if f is not None:
        f.flock(fd, f.LOCK_UN)
    elif w is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        w.locking(fd, w.LK_UNLCK, 1)
