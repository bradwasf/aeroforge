"""Atomic file writes and project locking.

Guarantees and limits
---------------------
* ``atomic_write`` writes to a temporary file in the target directory, fsyncs it and
  ``os.replace``-s it over the target, then fsyncs the directory (best effort). Readers see
  either the old or the new file, never a partial one (POSIX rename semantics; on Windows
  ``os.replace`` is atomic for same-volume files but directory fsync is skipped). Once the
  rename has happened ``atomic_write`` never raises: a directory that cannot be opened for its
  fsync (no read permission, ``EMFILE``) is logged as a warning, because raising would report
  a write that happened as failed.
* ``ProjectLock`` serialises writers: a per-path ``threading.RLock`` (threads of one process)
  plus a lock on ``<project>/.lock`` for separate processes on the same host: advisory
  ``fcntl.flock`` on POSIX, ``msvcrt.locking`` (mandatory byte-range lock on byte 0) on
  Windows. Advisory locks do not protect against writers that ignore them, and ``flock`` is
  unreliable on some network filesystems (NFS). Where neither exists,
  :attr:`ProjectLock.cross_process` is False and only the in-process lock applies; the store
  then never repairs its log. The Windows path is not exercised by the test suite (no
  Windows runner).
* ``open_regular`` opens a file without following a symlink (``O_NOFOLLOW``), without blocking
  on a FIFO (``O_NONBLOCK``) and in binary mode, and refuses anything but a regular file
  (``fstat`` after the open), so a planted symlink, directory or FIFO is reported rather than
  followed or waited on. ``append_line``, ``truncate_file``, the store's log and
  revision reads and ``ProjectLock`` (for ``.lock``) use it.
* Windows sharing (#59 F1, #163). Readers do not take the project lock, and Python
  opens files without ``FILE_SHARE_DELETE`` while ``os.replace`` is
  ``MoveFileExW(MOVEFILE_REPLACE_EXISTING)`` (no POSIX rename semantics). So on Windows a
  reader holding ``log.head``, ``log.jsonl`` or a result-store ref makes a writer's
  ``os.replace`` fail with a sharing violation, and a reader opening a file that a replace
  has just put in the delete-pending state gets ``ERROR_ACCESS_DENIED``. Both last only as
  long as the other side's single open, so :func:`retry_sharing` retries exactly those errors
  on Windows only: a ``PermissionError`` with ``winerror`` 5, 32 or 33 (Win32 calls such as
  ``os.replace``), or with ``errno`` ``EACCES`` and no ``winerror`` (``open`` and ``os.open``
  go through the C runtime, which keeps only the errno), with a short exponential back-off for at most :data:`SHARING_RETRY_S` seconds, then raises
  :class:`SharingTimeoutError`. ``atomic_write`` (its rename), :func:`replace`,
  ``open_regular``, :func:`read_shared`, :func:`unlink_shared` and ``write_once`` use it.
  Every attempt starts again from the open, and NTFS replaces a name atomically, so a reader
  gets the complete old or the complete new file, never a torn, mixed or missing one; a retry
  is the documented protocol for this sharing conflict, not a cover for a race. On POSIX
  nothing is retried. (Opening readers with ``FILE_SHARE_DELETE`` and renaming with
  ``FILE_RENAME_FLAG_POSIX_SEMANTICS`` would remove the writer's conflict only on file
  systems that support it and only against openers that share delete; an antivirus scanner
  or indexer that does not still blocks the rename, so the retry would be needed anyway.)
* ``sweep_stale`` removes matching entries unmodified for a given time below a root, walking
  directories through descriptors with ``O_NOFOLLOW`` (``Project.sweep_staging``, #206).
* Failures are typed: a ``.lock`` that cannot be opened or locked is :class:`LockFileError`,
  and an ``OSError`` whose errno means "this project cannot be written here" (no permission,
  read-only, full, no locks) raised inside the project lock becomes
  :class:`ProjectWriteError`. Both are ``OSError`` subclasses with the original
  ``errno`` and the base name only, and the API answers them 409 ``project_unwritable``.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import math
import os
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from aeroforge.portable import locks as _locks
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
    "SHARING_RETRY_S",
    "WRITE_ERRNOS",
    "LockFileError",
    "ProjectBusyError",
    "ProjectLock",
    "ProjectWriteError",
    "SharingTimeoutError",
    "append_line",
    "as_write_error",
    "atomic_write",
    "fsync_dir",
    "open_regular",
    "read_regular",
    "read_shared",
    "replace",
    "retry_sharing",
    "sweep_stale",
    "truncate_file",
    "unlink_shared",
    "write_once",
]

_logger = logging.getLogger("aeroforge.project")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


_WINDOWS = os.name == "nt"  # a module flag, so the retry logic is unit-tested on any OS
#: Windows errors a concurrent open or replace of the same file causes, for as long as the
#: other side holds it: ERROR_ACCESS_DENIED (5: a delete-pending file, or a rename onto an open
#: file), ERROR_SHARING_VIOLATION (32) and ERROR_LOCK_VIOLATION (33).
_SHARING_WINERRORS = frozenset({5, 32, 33})
#: Longest a sharing conflict is retried. A reader holds a file for one read (well under a
#: millisecond for log.head or a ref; a few ms for a large log.jsonl), so 2 s is generous; a
#: file that is really inaccessible fails after it.
SHARING_RETRY_S = 2.0


class SharingTimeoutError(PermissionError):
    """A Windows sharing conflict outlasted :data:`SHARING_RETRY_S` (:func:`retry_sharing`).

    A ``PermissionError`` with the last attempt's ``errno``, ``filename`` and ``winerror``,
    raised from that error, so callers that handle a refused access keep doing so; never a
    default value in place of the file."""


def _sharing_conflict(e: OSError) -> bool:
    """True for a Windows sharing conflict. A Win32 call (``os.replace``, ``os.unlink``) sets
    ``winerror``; ``open`` and ``os.open`` go through the C runtime, which maps all three
    codes to ``EACCES`` and keeps no ``winerror``, so there an ``EACCES`` without one counts
    too (it cannot be told apart from a refused ACL, which then fails after the budget)."""
    if not (_WINDOWS and isinstance(e, PermissionError)):
        return False
    code = getattr(e, "winerror", None)
    if code is None:
        return e.errno == errno.EACCES
    return code in _SHARING_WINERRORS


def retry_sharing[T](fn: Callable[[], T], *, timeout_s: float | None = None,
                     sleep: Callable[[float], object] | None = None,
                     clock: Callable[[], float] | None = None) -> T:
    """``fn()``, retried while it fails with a Windows sharing conflict (see the module
    notes), with a back-off of 1 ms doubling to 50 ms, for at most ``timeout_s`` (default
    :data:`SHARING_RETRY_S`) seconds; then :class:`SharingTimeoutError` is raised from the
    last error. Any other error, and every error on POSIX, is raised at once. ``fn`` must be
    safe to run again from the start (open, act, close). ``sleep`` and ``clock`` default to
    ``time.sleep`` and ``time.monotonic``."""
    sleep = time.sleep if sleep is None else sleep
    clock = time.monotonic if clock is None else clock
    budget = SHARING_RETRY_S if timeout_s is None else timeout_s
    end = clock() + budget
    delay = 0.001
    while True:
        try:
            return fn()
        except OSError as e:
            if not _sharing_conflict(e):
                raise
            if clock() >= end:
                err = SharingTimeoutError(
                    e.errno, f"{e.strerror or e}; the file was still in use by another "
                    f"process after {budget:g} s of retries", e.filename)
                if getattr(e, "winerror", None) is not None:
                    err.winerror = e.winerror  # type: ignore[attr-defined]
                raise err from e
        sleep(delay)
        delay = min(delay * 2, 0.05)


def replace(src: Path | str, dst: Path | str) -> None:
    """``os.replace`` that waits out a Windows sharing conflict (:func:`retry_sharing`)."""
    retry_sharing(lambda: os.replace(src, dst))


def read_shared(path: Path) -> bytes:
    """``path.read_bytes()`` that waits out a Windows sharing conflict (for files read
    without the lock that a writer replaces, such as ``project.json`` and result-store refs).
    Each attempt opens the file again and reads it to the end, so the bytes are those of one
    complete version. ``FileNotFoundError`` (not retried) if it does not exist."""
    return retry_sharing(path.read_bytes)


def unlink_shared(path: Path, *, missing_ok: bool = False) -> None:
    """``path.unlink(missing_ok=...)`` that waits out a Windows sharing conflict with a
    reader of ``path`` (:func:`retry_sharing`)."""
    retry_sharing(lambda: path.unlink(missing_ok=missing_ok))


def open_regular(path: Path, flags: int, mode: int = 0o644) -> int:
    """``os.open`` that never follows a symlink, never blocks on a FIFO, and returns a
    descriptor only for a regular file (``OSError`` otherwise). A Windows sharing conflict
    is waited out (:func:`retry_sharing`)."""
    if not _O_NOFOLLOW and os.path.islink(path):  # pragma: no cover - Windows
        raise OSError(errno.ELOOP, "is a symlink", str(path))
    fd = retry_sharing(lambda: os.open(path, flags | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY, mode))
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


_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_DIR_FD = os.open in os.supports_dir_fd and bool(_O_NOFOLLOW and _O_DIRECTORY)


def open_regular_under(root: Path, *parts: str) -> int:
    """A read-only descriptor of the regular file ``root/parts[0]/…/parts[-1]``, reached
    without following a symlink at any component below ``root``. Each directory is opened
    relative to the descriptor of the one before it (``O_DIRECTORY | O_NOFOLLOW``) and the
    file relative to the last one, so the checks are the opens: a component swapped for a
    symlink meanwhile is refused, never followed. ``FileNotFoundError`` if a component is
    missing; another ``OSError`` if one is a symlink or not a directory, or the file is not
    regular. Hard links are not detected (a hard link is the file itself)."""
    if not parts or any(not p or p in (".", "..") or "/" in p or os.sep in p for p in parts):
        raise ValueError("path components must be plain names")
    if not _DIR_FD:  # pragma: no cover - Windows: no openat; refuse symlinked components
        cur = root
        for part in parts[:-1]:
            cur = cur / part
            if not stat.S_ISDIR(os.lstat(cur).st_mode):
                raise OSError(errno.ENOTDIR, "not a directory", part)
        return open_regular(cur / parts[-1], os.O_RDONLY)
    dirs: list[int] = []
    try:
        dirs.append(os.open(root, os.O_RDONLY | _O_DIRECTORY))
        for part in parts[:-1]:
            dirs.append(os.open(part, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dirs[-1]))
        fd = os.open(parts[-1], os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK, dir_fd=dirs[-1])
    finally:
        for d in dirs:
            os.close(d)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", parts[-1])
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_regular_under(root: Path, *parts: str) -> bytes:
    """The bytes of the file :func:`open_regular_under` opens."""
    with os.fdopen(open_regular_under(root, *parts), "rb") as f:
        return f.read()


#: Deepest directory level :func:`sweep_stale` walks below its root (a project is shallow).
SWEEP_MAX_DEPTH = 32


#: Directories :func:`sweep_stale` never walks into, whatever ``descend`` says.
SWEEP_NEVER_WALK = frozenset({".git", ".venv", "node_modules"})


def sweep_stale(root: Path, matches: Callable[[tuple[str, ...], bool], bool],
                min_age_s: float, *, descend: Callable[[tuple[str, ...]], bool],
                now: float | None = None) -> list[str]:
    """Remove the entries below ``root`` that ``matches(parts, is_dir)`` (``parts``: the path
    below ``root`` as names) once nothing in them has been modified for ``min_age_s`` seconds
    (a file's ``st_mtime``; a directory's newest ``st_mtime`` of itself and everything in
    it). Returns the removed paths relative to ``root``, POSIX-style. Best effort: an entry
    that cannot be read or removed is skipped.

    Only the directories that ``descend(parts)`` accepts are walked into (``root`` always),
    never one named in :data:`SWEEP_NEVER_WALK`, and never deeper than
    :data:`SWEEP_MAX_DEPTH`.

    Only a regular file or a real directory matches; a symlink is never followed, never
    removed and never walked through. Directories are walked through descriptors, each
    opened relative to its parent with ``O_DIRECTORY | O_NOFOLLOW`` (as
    :func:`open_regular_under`), and a matching one is removed with
    ``shutil.rmtree(dir_fd=...)``, which removes the links inside it, not their targets, and
    refuses a symlink put in its place. So nothing outside ``root`` is touched. A matching
    directory is not walked into. Where there is no ``openat`` (Windows), the walk uses paths
    and ``lstat`` instead, and ``shutil.rmtree`` does not follow symlinks or junctions."""
    t = time.time() if now is None else now
    removed: list[str] = []
    if _DIR_FD and os.scandir in os.supports_fd and shutil.rmtree.avoids_symlink_attacks:
        fd = os.open(root, os.O_RDONLY | _O_DIRECTORY)
        try:
            _sweep_fd(fd, (), matches, descend, min_age_s, t, removed)
        finally:
            os.close(fd)
    else:  # pragma: no cover - Windows
        _sweep_path(Path(root), (), matches, descend, min_age_s, t, removed)
    return removed


def _walks_into(descend: Callable[[tuple[str, ...]], bool], sub: tuple[str, ...]) -> bool:
    return sub[-1] not in SWEEP_NEVER_WALK and len(sub) <= SWEEP_MAX_DEPTH and descend(sub)


def _sweep_fd(dfd: int, parts: tuple[str, ...], matches: Callable[[tuple[str, ...], bool], bool],
              descend: Callable[[tuple[str, ...]], bool], min_age_s: float, now: float,
              removed: list[str]) -> None:
    if len(parts) > SWEEP_MAX_DEPTH:
        return
    try:
        with os.scandir(dfd) as it:
            entries = list(it)
    except OSError:
        return
    for e in entries:
        sub = (*parts, e.name)
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            if matches(sub, False) and now - st.st_mtime >= min_age_s:
                with contextlib.suppress(OSError):
                    os.unlink(e.name, dir_fd=dfd)
                    removed.append("/".join(sub))
            continue
        if not stat.S_ISDIR(st.st_mode):
            continue
        is_staging = matches(sub, True)
        if not is_staging and not _walks_into(descend, sub):
            continue
        try:
            cfd = os.open(e.name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dfd)
        except OSError:
            continue
        try:
            here = os.fstat(cfd)
            if (here.st_dev, here.st_ino) != (st.st_dev, st.st_ino):
                continue  # replaced since the scan
            if not is_staging:
                _sweep_fd(cfd, sub, matches, descend, min_age_s, now, removed)
                continue
            if now - _newest_mtime_fd(cfd, here.st_mtime, 0) >= min_age_s:
                with contextlib.suppress(OSError):
                    shutil.rmtree(e.name, dir_fd=dfd)
                    removed.append("/".join(sub))
        finally:
            os.close(cfd)


def _newest_mtime_fd(dfd: int, newest: float, depth: int) -> float:
    """The newest ``st_mtime`` in the directory ``dfd`` and below it (symlinks not followed;
    anything unreadable counts as modified now, so it is kept)."""
    if depth > SWEEP_MAX_DEPTH:
        return math.inf
    try:
        with os.scandir(dfd) as it:
            entries = list(it)
    except OSError:
        return math.inf
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            return math.inf
        newest = max(newest, st.st_mtime)
        if stat.S_ISDIR(st.st_mode):
            try:
                cfd = os.open(e.name, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dfd)
            except OSError:
                return math.inf
            try:
                newest = _newest_mtime_fd(cfd, newest, depth + 1)
            finally:
                os.close(cfd)
    return newest


def _sweep_path(d: Path, parts: tuple[str, ...],
                matches: Callable[[tuple[str, ...], bool], bool],
                descend: Callable[[tuple[str, ...]], bool], min_age_s: float, now: float,
                removed: list[str]) -> None:  # pragma: no cover - Windows (no openat)
    if len(parts) > SWEEP_MAX_DEPTH:
        return
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return
    for name in names:
        sub, path = (*parts, name), d / name
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if _is_link_or_junction(path, st):
            continue
        if stat.S_ISREG(st.st_mode):
            if matches(sub, False) and now - st.st_mtime >= min_age_s:
                with contextlib.suppress(OSError):
                    os.unlink(path)
                    removed.append("/".join(sub))
        elif stat.S_ISDIR(st.st_mode):
            if not matches(sub, True):
                if _walks_into(descend, sub):
                    _sweep_path(path, sub, matches, descend, min_age_s, now, removed)
            elif now - _newest_mtime_path(path, st.st_mtime, 0) >= min_age_s:
                with contextlib.suppress(OSError):
                    shutil.rmtree(path)
                    removed.append("/".join(sub))


def _is_link_or_junction(path: Path, st: os.stat_result) -> bool:  # pragma: no cover
    return stat.S_ISLNK(st.st_mode) or bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _newest_mtime_path(d: Path, newest: float, depth: int) -> float:  # pragma: no cover
    if depth > SWEEP_MAX_DEPTH:
        return math.inf
    try:
        for name in os.listdir(d):
            path = d / name
            st = os.lstat(path)
            newest = max(newest, st.st_mtime)
            if stat.S_ISDIR(st.st_mode) and not _is_link_or_junction(path, st):
                newest = _newest_mtime_path(path, newest, depth + 1)
    except OSError:
        return math.inf
    return newest


def fsync_dir(path: Path) -> None:
    """Persist directory entries (new or renamed files), best effort: called after a rename,
    when the new file is already in place, so it never raises. POSIX only: Windows has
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
        replace(tmp, path)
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
        if read_shared(path) != data:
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
    opened with :func:`open_regular`: a planted symlink or FIFO is never followed.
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
    no locks (``ENOLCK``), an unusable lock file, or an event log that cannot be appended to.
    The API answers 409 ``project_unwritable``. An ``OSError`` (with the
    original ``errno``), so callers that treat a failed write as "report only" keep doing so;
    ``filename`` is the base name only, never a path under the user's home."""


# errno values that mean "this project cannot be written here", not a bug: inside the project
# lock they become ProjectWriteError.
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


class ProjectBusyError(RuntimeError):
    """Another thread or process holds the project lock and the caller chose not to wait
    (``ProjectLock()(wait=False)``)."""


class LockFileError(ProjectWriteError):
    """``<project>/.lock`` cannot be opened as a regular file (a planted symlink, a FIFO or a
    directory, or no permission), or cannot be locked (``ENOLCK`` on some network file
    systems): the project can be read but not written."""


def _lock_fd(fd: int, flock: object, wlock: object) -> None:
    """Blocking exclusive lock through :mod:`aeroforge.portable.locks` (``flock`` on POSIX,
    ``msvcrt.locking`` on byte 0 on Windows); the backends are this module's ``fcntl`` and
    ``msvcrt`` globals, read by the caller, so tests can replace them."""
    _locks.lock(fd, flock=flock, wlock=wlock)


def _unlock_fd(fd: int, flock: object, wlock: object) -> None:
    _locks.unlock(fd, flock=flock, wlock=wlock)


_registry_lock = threading.Lock()
_thread_locks: dict[str, threading.RLock] = {}
_depth = threading.local()  # per thread: {project key: nesting depth}


class ProjectLock:
    """Re-entrant exclusive lock on a project directory (threads + processes)."""

    @property
    def cross_process(self) -> bool:
        """True if the lock also excludes other processes (``flock`` or ``msvcrt.locking``)."""
        return _locks.cross_process(fcntl, msvcrt)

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
    def __call__(self, *, wait: bool = True) -> Iterator[None]:
        """Hold the lock. ``wait=False``: :class:`ProjectBusyError` at once if another thread
        or process holds it (a holder that is stopped or stuck never blocks the caller)."""
        if not self._rlock.acquire(blocking=wait):
            raise ProjectBusyError("another writer holds the project lock")
        try:
            with self._held(wait):
                yield
        finally:
            self._rlock.release()

    @contextlib.contextmanager
    def _held(self, wait: bool) -> Iterator[None]:
        depths: dict[str, int] = _depth.__dict__.setdefault("d", {})
        depth = depths.get(self._key, 0)
        fd = None
        flock, wlock = fcntl, msvcrt  # read once: tests may clear them
        if depth == 0 and (flock is not None or wlock is not None):
            # open_regular: a planted .lock symlink is never followed, so taking the
            # lock cannot create a file outside the project; LockFileError if
            # .lock is not a regular file (callers then report only, never repair).
            try:
                fd = open_regular(self._root / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
            except OSError as e:
                raise LockFileError(e.errno, e.strerror or str(e), ".lock") from None
            try:
                if wait:
                    _lock_fd(fd, flock, wlock)
                elif not _locks.try_lock(fd, flock=flock, wlock=wlock):
                    raise ProjectBusyError("another process holds the project lock")
            except OSError as e:  # e.g. ENOLCK: typed, never a 500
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
            # exists, a full disk) is a typed ProjectWriteError, never a 500.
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
