"""A file's metadata-change time, on Windows, macOS and Linux.

On POSIX ``st_ctime`` is the inode change time, which only the kernel sets: an in-place rewrite
whose mtime is put back still moves it, so the caches and fingerprints keyed on
``(inode, size, mtime, ctime)`` see the change. On Windows ``os.stat`` reports the *creation*
time as ``st_ctime``, which such a rewrite keeps. NTFS keeps a change time (``ChangeTime``)
that ordinary writes and attribute changes move; :func:`change_time_ns` reads it there.
Unlike POSIX ctime it is not set by the kernel alone: a process with ``FILE_WRITE_ATTRIBUTES``
on the file can set it (``SetFileInformationByHandle``), and setting it to -1 stops it moving
for I/O on that handle. So on Windows it catches ordinary rewrites, not a deliberate one.
"""

from __future__ import annotations

import functools
import os
import sys
import types
from typing import Any

__all__ = ["change_time_ns"]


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
