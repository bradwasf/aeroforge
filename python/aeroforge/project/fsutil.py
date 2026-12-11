"""Atomic file writes and project locking.

Guarantees and limits
---------------------
* ``atomic_write`` writes to a temporary file in the target directory, fsyncs it and
  ``os.replace``-s it over the target, then fsyncs the directory (best effort). Readers see
  either the old or the new file, never a partial one (POSIX rename semantics; on Windows
  ``os.replace`` is atomic for same-volume files but directory fsync is skipped).
* ``ProjectLock`` serialises writers: a per-path ``threading.RLock`` (threads of one process)
  plus a cross-process lock on ``<project>/.lock``: ``fcntl.flock`` on POSIX, and on Windows
  ``msvcrt.locking`` on the file's first byte (a byte-range lock the OS releases when the
  process dies, so no stale lock survives a crash). Both are advisory towards writers that do
  not use ``ProjectLock``, and ``flock`` is unreliable on some network filesystems (NFS). Where
  neither exists, :attr:`ProjectLock.cross_process` is False and only the in-process lock
  applies; the store then never repairs its log (``store.py``, RW15).
* ``open_regular`` opens a file without following a symlink (``O_NOFOLLOW``), without blocking
  on a FIFO (``O_NONBLOCK``) and in binary mode, and refuses anything but a regular file
  (``fstat`` after the open), so a planted symlink, directory or FIFO is reported rather than
  followed or waited on (RW14). ``append_line`` and ``ProjectLock`` (for ``.lock``, RW17) use
  it.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import stat
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None  # type: ignore[assignment]

__all__ = ["WRITE_ERRNOS", "LockFileError", "ProjectLock", "ProjectWriteError", "append_line",
           "as_write_error", "atomic_write", "open_regular", "write_once"]

_logger = logging.getLogger("aeroforge.project")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def open_regular(path: Path, flags: int, mode: int = 0o644) -> int:
    """``os.open`` that never follows a symlink, never blocks on a FIFO, and returns a
    descriptor only for a regular file (``OSError`` otherwise)."""
    if not _O_NOFOLLOW and os.path.islink(path):  # pragma: no cover - Windows
        raise OSError(errno.ELOOP, "is a symlink", str(path))
    fd = os.open(path, flags | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY, mode)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
    except BaseException:
        os.close(fd)
        raise
    return fd


def _fsync_dir(path: Path) -> None:
    """Best effort: called after a rename, when the new file is already in place, so it never
    raises. A directory that cannot be opened (no read permission, ``EMFILE``) or fsynced is
    logged as a warning; raising here would report a write that happened as failed (RW38)."""
    if os.name != "posix":  # pragma: no cover
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as e:
        _logger.warning("directory %s not fsynced after a rename: %s", path.name,
                        e.strerror or e)
        return
    try:
        os.fsync(fd)
    except OSError:  # pragma: no cover - some filesystems refuse directory fsync
        pass
    finally:
        os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    """Atomically replace ``path`` with ``data``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise
    _fsync_dir(path.parent)


def write_once(path: Path, data: bytes) -> bool:
    """Write a content-addressed file if absent. Returns True if written.

    If the file exists its bytes must equal ``data`` (otherwise the store is corrupt or the
    address is not content-derived) and ``ValueError`` is raised.
    """
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"content-addressed file {path} exists with different content")
        return False
    atomic_write(path, data)
    return True


def append_line(path: Path, line: str) -> None:
    """Append one line (``\\n`` added) with a single ``write`` on an O_APPEND descriptor.

    Callers must hold the project lock; with it, lines are never interleaved.
    """
    if "\n" in line:
        raise ValueError("log line must not contain a newline")
    data = (line + "\n").encode("utf-8")
    fd = open_regular(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


class ProjectWriteError(OSError):
    """A project could not be written: no permission, a read-only file system, a full disk,
    no locks (``ENOLCK``), an unusable lock file, or an event log that cannot be appended to
    (RW22, RW31, RW32). The API answers 409 ``project_unwritable``. An ``OSError`` (with the
    original ``errno``), so callers that treat a failed write as "report only" keep doing so;
    ``filename`` is the base name only, never a path under the user's home."""


# errno values that mean "this project cannot be written here", not a bug: inside the project
# lock they become ProjectWriteError (RW31).
WRITE_ERRNOS = frozenset(
    e for e in (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOSPC, errno.ENOLCK,
                errno.EFBIG, getattr(errno, "EDQUOT", None))
    if e is not None
)


def as_write_error(e: OSError) -> ProjectWriteError:
    """``e`` as a :class:`ProjectWriteError` (same errno, base name only)."""
    if isinstance(e, ProjectWriteError):
        return e
    name = os.path.basename(os.fsdecode(e.filename)) if e.filename else None
    return ProjectWriteError(e.errno, e.strerror or str(e), name)


class LockFileError(ProjectWriteError):
    """``<project>/.lock`` cannot be opened as a regular file (a planted symlink, a FIFO or a
    directory, or no permission), or cannot be locked (``ENOLCK`` on some network file
    systems): the project can be read but not written (RW17, RW22, RW31)."""


_registry_lock = threading.Lock()
_thread_locks: dict[str, threading.RLock] = {}
_depth = threading.local()  # per thread: {project key: nesting depth}


def _win_lock(fd: int) -> None:  # pragma: no cover - Windows
    delay = 0.005
    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


def _win_unlock(fd: int) -> None:  # pragma: no cover - Windows
    os.lseek(fd, 0, os.SEEK_SET)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


class ProjectLock:
    """Re-entrant exclusive lock on a project directory (threads + processes)."""

    @property
    def cross_process(self) -> bool:
        """True if the lock also excludes other processes (``flock`` or ``msvcrt.locking``)."""
        return fcntl is not None or msvcrt is not None

    def __init__(self, root: Path) -> None:
        self._root = root
        self._key = str(root.resolve())
        with _registry_lock:
            self._rlock = _thread_locks.setdefault(self._key, threading.RLock())

    @property
    def key(self) -> str:
        """The resolved project directory: one lock (and one registry entry) per project."""
        return self._key

    @contextlib.contextmanager
    def __call__(self) -> Iterator[None]:
        with self._rlock:
            depths: dict[str, int] = _depth.__dict__.setdefault("d", {})
            depth = depths.get(self._key, 0)
            fd = None
            flock, wlock = fcntl, msvcrt  # read once: tests may clear them
            if depth == 0 and (flock is not None or wlock is not None):
                # open_regular: a planted .lock symlink is never followed, so taking the
                # lock cannot create a file outside the project (RW17); OSError if .lock
                # is not a regular file (callers then report only, never repair).
                try:
                    fd = open_regular(self._root / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
                except OSError as e:
                    raise LockFileError(e.errno, e.strerror or str(e), ".lock") from None
                try:
                    if flock is not None:
                        flock.flock(fd, flock.LOCK_EX)
                    else:  # pragma: no cover - Windows
                        _win_lock(fd)
                except OSError as e:  # e.g. ENOLCK: typed, never a 500 (RW31)
                    os.close(fd)
                    raise LockFileError(e.errno, e.strerror or str(e), ".lock") from None
                except BaseException:
                    os.close(fd)
                    raise
            depths[self._key] = depth + 1
            try:
                yield
            except OSError as e:
                # A write refused by the file system (a read-only project whose .lock already
                # exists, a full disk) is a typed ProjectWriteError, never a 500 (RW31).
                if isinstance(e, ProjectWriteError) or e.errno not in WRITE_ERRNOS:
                    raise
                raise as_write_error(e) from e
            finally:
                depths[self._key] = depth
                if fd is not None:
                    try:
                        if flock is not None:
                            flock.flock(fd, flock.LOCK_UN)
                        else:  # pragma: no cover - Windows
                            _win_unlock(fd)
                    finally:
                        os.close(fd)
