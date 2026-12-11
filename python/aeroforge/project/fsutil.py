"""Atomic file writes and project locking.

Guarantees and limits
---------------------
* ``atomic_write`` writes to a temporary file in the target directory, fsyncs it and
  ``os.replace``-s it over the target, then fsyncs the directory (best effort). Readers see
  either the old or the new file, never a partial one (POSIX rename semantics; on Windows
  ``os.replace`` is atomic for same-volume files but directory fsync is skipped).
* ``ProjectLock`` serialises writers: a per-path ``threading.RLock`` (threads of one process)
  plus a lock on ``<project>/.lock`` for separate processes on the same host: advisory
  ``fcntl.flock`` on POSIX, ``msvcrt.locking`` (mandatory byte-range lock on byte 0) on
  Windows. Advisory locks do not protect against writers that ignore them, and ``flock`` is
  unreliable on some network filesystems (NFS). The Windows path is not exercised by the
  test suite (no Windows runner).
"""

from __future__ import annotations

import contextlib
import errno
import os
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]


def _lock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
    elif msvcrt is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                return
            except OSError as e:  # LK_LOCK gives up after ~10 s; keep waiting
                if e.errno not in (errno.EDEADLOCK, errno.EACCES):
                    raise


def _unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


__all__ = ["ProjectLock", "append_line", "atomic_write", "fsync_dir", "truncate_file", "write_once"]


def fsync_dir(path: Path) -> None:
    """Persist directory entries (new or renamed files). POSIX only: Windows has no
    directory handles for ``fsync`` and NTFS journals metadata itself."""
    if os.name != "posix":  # pragma: no cover
        return
    fd = os.open(path, os.O_RDONLY)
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
    fsynced too. ``os.fsync`` maps to ``_commit`` on Windows, so this is portable.
    """
    if "\n" in line:
        raise ValueError("log line must not contain a newline")
    data = (line + "\n").encode("utf-8")
    created = not path.exists()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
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
    """Truncate ``path`` to ``size`` bytes and ``fsync`` it."""
    with open(path, "r+b") as f:
        f.truncate(size)
        f.flush()
        os.fsync(f.fileno())


_registry_lock = threading.Lock()
_thread_locks: dict[str, threading.RLock] = {}
_depth = threading.local()  # per thread: {project key: nesting depth}


class ProjectLock:
    """Re-entrant exclusive lock on a project directory (threads + processes)."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._key = str(root.resolve())
        with _registry_lock:
            self._rlock = _thread_locks.setdefault(self._key, threading.RLock())

    @contextlib.contextmanager
    def __call__(self) -> Iterator[None]:
        with self._rlock:
            depths: dict[str, int] = _depth.__dict__.setdefault("d", {})
            depth = depths.get(self._key, 0)
            fd = None
            if depth == 0 and (fcntl is not None or msvcrt is not None):
                fd = os.open(self._root / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    _lock_fd(fd)
                except BaseException:
                    os.close(fd)
                    raise
            depths[self._key] = depth + 1
            try:
                yield
            finally:
                depths[self._key] = depth
                if fd is not None:
                    try:
                        _unlock_fd(fd)
                    finally:
                        os.close(fd)
