"""File helpers that behave the same on Windows, macOS and Linux.

**Change time.** :func:`change_time_ns` is a file's metadata-change time.

On POSIX ``st_ctime`` is the inode change time, which only the kernel sets: an in-place rewrite
whose mtime is put back still moves it, so the caches and fingerprints keyed on
``(inode, size, mtime, ctime)`` see the change. On Windows ``os.stat`` reports the *creation*
time as ``st_ctime``, which such a rewrite keeps. NTFS keeps a change time (``ChangeTime``)
that ordinary writes and attribute changes move; :func:`change_time_ns` reads it there.
Unlike POSIX ctime it is not set by the kernel alone: a process with ``FILE_WRITE_ATTRIBUTES``
on the file can set it (``SetFileInformationByHandle``), and setting it to -1 stops it moving
for I/O on that handle. So on Windows it catches ordinary rewrites, not a deliberate one.

**Sharing violations.** POSIX lets a process rename, replace or delete a file that another
process has open. Windows does not when the other handle was opened without
``FILE_SHARE_DELETE``, which is how Python's ``open()`` and most programs open files: an
``os.replace`` onto a file that a reader has open fails with ``PermissionError`` (``WinError 5``
or ``32``), and so does opening a file whose replacement or deletion is still pending (the old
file stays "delete pending" until its last handle closes; ``open()`` reports that as
``PermissionError`` with ``errno.EACCES`` and no ``winerror``). Such a conflict lasts as long as the
other process holds the file, usually milliseconds for a reader (or an antivirus scan).
:func:`replace` and :func:`read_bytes` retry exactly these errors, with a short backoff, for at
most ``timeout_s`` seconds, and then raise the last error. Every other error, and every error on
POSIX (where these conflicts do not exist, so there is no ``winerror``), is raised at once, so
POSIX behaviour is unchanged. A missing file is never retried: it is an answer, not a conflict.

A retry only waits for another handle to go away: it never changes what is read or written, so
a caller that verifies what it reads (a signature, a hash) verifies the bytes of the attempt
that succeeded. Two longer-lived cases are left to callers: a directory that holds a file another
process keeps open cannot be moved at all (the component store retries briefly and then reports
the component as in use, :func:`is_sharing_violation`), and a running program's image file can be
moved, with its directory, but not deleted until the program exits.
"""

from __future__ import annotations

import errno
import functools
import os
import sys
import time
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

__all__ = ["DEFAULT_RETRY_S", "SHARING_WINERRORS", "change_time_ns", "is_sharing_violation",
           "read_bytes", "replace"]

_T = TypeVar("_T")

#: Windows error codes that mean "another handle is in the way": ``ERROR_ACCESS_DENIED`` (5;
#: also what opening a delete-pending file reports), ``ERROR_SHARING_VIOLATION`` (32) and
#: ``ERROR_LOCK_VIOLATION`` (33).
SHARING_WINERRORS = frozenset({5, 32, 33})

_WINDOWS = sys.platform == "win32"

#: How long :func:`replace` and :func:`read_bytes` keep retrying a sharing violation by default.
DEFAULT_RETRY_S = 2.0


def is_sharing_violation(e: BaseException) -> bool:
    """True if ``e`` is a Windows error that another process's open handle causes: a Win32
    error in :data:`SHARING_WINERRORS` (``os.replace``, ``os.rename``), or on Windows a
    ``PermissionError`` with ``errno.EACCES`` and no ``winerror``, which is how ``open()``
    reports a sharing violation or a delete-pending file (through the C runtime, which keeps only
    the errno). Such an ``EACCES`` can also be a real access denial: it is then retried until the
    time bound and raised. Always False on POSIX."""
    if not isinstance(e, OSError):
        return False
    winerror = getattr(e, "winerror", None)
    if winerror is not None:
        return winerror in SHARING_WINERRORS
    return _WINDOWS and isinstance(e, PermissionError) and e.errno == errno.EACCES


def _retrying[T](fn: Callable[[], _T], timeout_s: float) -> _T:
    deadline = time.monotonic() + timeout_s
    delay = 0.005
    while True:
        try:
            return fn()
        except OSError as e:
            if not is_sharing_violation(e) or time.monotonic() + delay > deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.1)


def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
            timeout_s: float = DEFAULT_RETRY_S) -> None:
    """``os.replace(src, dst)``, retrying a Windows sharing violation for up to ``timeout_s``
    seconds (a reader that has ``dst`` open, a scan of ``src``). Atomic as ``os.replace`` is: a
    failed attempt changes nothing, so it is safe to repeat."""
    _retrying(lambda: os.replace(src, dst), timeout_s)


def read_bytes(path: str | os.PathLike[str], *, timeout_s: float = DEFAULT_RETRY_S) -> bytes:
    """The bytes of ``path``, retrying a Windows sharing violation for up to ``timeout_s``
    seconds (the file is being replaced or deleted and its old version is still open
    elsewhere). ``FileNotFoundError`` and every other error are raised at once."""
    return _retrying(lambda: Path(path).read_bytes(), timeout_s)


def change_time_ns(target: str | os.PathLike[str] | int, st: os.stat_result, *,
                   follow_symlinks: bool = True) -> int:
    """The metadata-change time of ``target`` (a path, or a descriptor ``st`` came from).

    ``st.st_ctime_ns`` on POSIX. On Windows the file's ``ChangeTime`` in nanoseconds since the
    Unix epoch, or ``st.st_ctime_ns`` when it cannot be read (the value is only ever compared
    with another one taken the same way)."""
    if sys.platform != "win32":
        return st.st_ctime_ns
    try:  # pragma: no cover - Windows only
        got = _windows_change_time(target, follow_symlinks)
    except (OSError, ImportError, AttributeError):  # pragma: no cover - no usable Win32 API
        got = None
    return st.st_ctime_ns if got is None else got  # pragma: no cover - Windows only


_EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns ticks since 1601-01-01


@functools.cache
def _win32() -> Any:  # pragma: no cover - Windows only
    """The Win32 calls :func:`_windows_change_time` makes, set up once per process (the graph
    asks for every file of a node's code on each identity computation)."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FILE_BASIC_INFO(ctypes.Structure):
        _fields_ = [("CreationTime", ctypes.c_int64), ("LastAccessTime", ctypes.c_int64),
                    ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                    ("FileAttributes", wintypes.DWORD)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD]
    k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return types.SimpleNamespace(
        ctypes=ctypes, k32=k32, get_osfhandle=msvcrt.get_osfhandle,  # type: ignore[attr-defined]
        info_type=FILE_BASIC_INFO,
        invalid=wintypes.HANDLE(-1).value)


def _windows_change_time(target: str | os.PathLike[str] | int,
                         follow_symlinks: bool) -> int | None:  # pragma: no cover - Windows only
    w = _win32()
    info = w.info_type()
    if isinstance(target, int):
        handle, close = w.get_osfhandle(target), False
    else:
        file_read_attributes, share_all, open_existing = 0x80, 0x7, 3
        flags = 0x02000000  # FILE_FLAG_BACKUP_SEMANTICS: directories open too
        if not follow_symlinks:
            flags |= 0x00200000  # FILE_FLAG_OPEN_REPARSE_POINT: the link itself
        handle = w.k32.CreateFileW(os.fspath(target), file_read_attributes, share_all, None,
                                   open_existing, flags, None)
        if handle is None or handle == w.invalid:
            return None
        close = True
    try:
        if not w.k32.GetFileInformationByHandleEx(handle, 0, w.ctypes.byref(info),  # FileBasicInfo
                                                  w.ctypes.sizeof(info)):
            return None
    finally:
        if close:
            w.k32.CloseHandle(handle)
    return (info.ChangeTime - _EPOCH_AS_FILETIME) * 100
