"""Atomic file writes and project locking.

Guarantees and limits
---------------------
* ``atomic_write`` writes to a temporary file in the target directory, fsyncs it and
  ``os.replace``-s it over the target, then fsyncs the directory (best effort). Readers see
  either the old or the new file, never a partial one (POSIX rename semantics; on Windows
  ``os.replace`` is atomic for same-volume files but directory fsync is skipped). Once the
  rename has happened ``atomic_write`` never raises: a directory that cannot be opened for its
  fsync (no read permission, ``EMFILE``) is logged as a warning, because raising would report
  a write that happened as failed (RW38).
* ``ProjectLock`` serialises writers: a per-path ``threading.RLock`` (threads of one process)
  plus a lock on ``<project>/.lock`` for separate processes on the same host: advisory
  ``fcntl.flock`` on POSIX, ``msvcrt.locking`` (mandatory byte-range lock on byte 0) on
  Windows. Advisory locks do not protect against writers that ignore them, and ``flock`` is
  unreliable on some network filesystems (NFS). Where neither exists,
  :attr:`ProjectLock.cross_process` is False and only the in-process lock applies; the store
  then never repairs its log (RW15). The Windows path is not exercised by the test suite (no
  Windows runner).
* ``open_regular`` opens a file without following a symlink (``O_NOFOLLOW``), without blocking
  on a FIFO (``O_NONBLOCK``) and in binary mode, and refuses anything but a regular file
  (``fstat`` after the open), so a planted symlink, directory or FIFO is reported rather than
  followed or waited on (RW14). ``append_line``, ``truncate_file``, the store's log and
  revision reads and ``ProjectLock`` (for ``.lock``, RW17) use it.
* Failures are typed: a ``.lock`` that cannot be opened or locked is :class:`LockFileError`,
  and an ``OSError`` whose errno means "this project cannot be written here" (no permission,
  read-only, full, no locks) raised inside the project lock becomes
  :class:`ProjectWriteError` (RW22, RW31). Both are ``OSError`` subclasses with the original
  ``errno`` and the base name only, and the API answers them 409 ``project_unwritable``.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import stat
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

from aeroforge.textsafe import printable

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

__all__ = [
    "WRITE_ERRNOS",
    "LockFileError",
    "ProjectLock",
    "ProjectWriteError",
    "append_line",
    "as_write_error",
    "atomic_write",
    "fsync_dir",
    "open_regular",
    "read_regular",
    "truncate_file",
    "write_once",
]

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


def read_regular(path: Path) -> bytes:
    """The bytes of ``path`` read through :func:`open_regular` (``FileNotFoundError`` if it
    does not exist, another ``OSError`` if it is a symlink, FIFO, directory or unreadable)."""
    fd = open_regular(path, os.O_RDONLY)
    with os.fdopen(fd, "rb") as f:
        return f.read()


def fsync_dir(path: Path) -> None:
    """Persist directory entries (new or renamed files), best effort: called after a rename,
    when the new file is already in place, so it never raises (RW38). POSIX only: Windows has
    no directory handles for ``fsync`` and NTFS journals metadata itself."""
    if os.name != "posix":  # pragma: no cover
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as e:
        _logger.warning("directory %s not fsynced after a rename: %s", printable(path.name),
                        printable(e.strerror or str(e)))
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
    fsync_dir(path.parent)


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
    """Append one line (``\\n`` added) on an O_APPEND descriptor and ``fsync`` it.

    Callers must hold the project lock; with it, lines are never interleaved. A crash can
    leave a *torn* (partial, unterminated) last line; readers of hash-chained logs detect and
    repair that (see ``Project.recover_log``). A newly created file's directory entry is
    fsynced too. ``os.fsync`` maps to ``_commit`` on Windows, so this is portable. The file is
    opened with :func:`open_regular`: a planted symlink or FIFO is never followed (RW14).
    """
    if "\n" in line:
        raise ValueError("log line must not contain a newline")
    data = (line + "\n").encode("utf-8")
    created = not os.path.lexists(path)
    fd = open_regular(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        view = memoryview(data)
        while view:  # os.write may write fewer bytes than asked
            view = view[os.write(fd, view) :]
        os.fsync(fd)
    finally:
        os.close(fd)
    if created:
        fsync_dir(path.parent)


def truncate_file(path: Path, size: int) -> None:
    """Truncate ``path`` to ``size`` bytes and ``fsync`` it (a regular file only)."""
    fd = open_regular(path, os.O_RDWR)
    try:
        os.ftruncate(fd, size)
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


def _lock_fd(fd: int, flock: object, wlock: object) -> None:
    if flock is not None:
        flock.flock(fd, flock.LOCK_EX)  # type: ignore[attr-defined]
    elif wlock is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                wlock.locking(fd, wlock.LK_LOCK, 1)  # type: ignore[attr-defined]
                return
            except OSError as e:  # LK_LOCK gives up after ~10 s; keep waiting
                if e.errno not in (errno.EDEADLK, errno.EACCES):  # EDEADLK == EDEADLOCK on Windows
                    raise


def _unlock_fd(fd: int, flock: object, wlock: object) -> None:
    if flock is not None:
        flock.flock(fd, flock.LOCK_UN)  # type: ignore[attr-defined]
    elif wlock is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        wlock.locking(fd, wlock.LK_UNLCK, 1)  # type: ignore[attr-defined]


_registry_lock = threading.Lock()
_thread_locks: dict[str, threading.RLock] = {}
_depth = threading.local()  # per thread: {project key: nesting depth}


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
                # lock cannot create a file outside the project (RW17); LockFileError if
                # .lock is not a regular file (callers then report only, never repair).
                try:
                    fd = open_regular(self._root / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
                except OSError as e:
                    raise LockFileError(e.errno, e.strerror or str(e), ".lock") from None
                try:
                    _lock_fd(fd, flock, wlock)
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
                        _unlock_fd(fd, flock, wlock)
                    finally:
                        os.close(fd)
