"""Portable process liveness (issue #152): is a process, named by its PID, still running?

Used where one AeroForge process waits for another one it did not start (the home lock's
holder, :mod:`aeroforge.service.home_lock`), so no handle or ``waitpid`` is available.

* With psutil (a dependency, present in every install): ``psutil.Process(pid)``, a zombie
  counted as gone. When the caller also knows the process's start time
  (:func:`process_start_time`, recorded by the process itself), a different start time means
  the PID was reused by another process, which also counts as gone.
* Without psutil: POSIX ``kill(pid, 0)`` (``EPERM`` means it exists; a zombie, which
  ``kill`` still finds, counts as alive here); Windows ``OpenProcess`` +
  ``GetExitCodeProcess`` (``STILL_ACTIVE``), with the creation time from
  ``GetProcessTimes`` compared to ``started`` so a reused PID counts as gone.
  ``GetExitCodeProcess`` reports ``STILL_ACTIVE`` (259) both for a running process and for
  one that exited with code 259, so such an exited process counts as alive (the caller's
  other bounds still apply). ``os.kill(pid, 0)`` is never used on Windows, where it would
  terminate the process.

**The Windows fallback has not been run on Windows**; it is written to the documented Win32
calls and is reached only when psutil cannot be imported. The Windows test runs install psutil,
so they exercise only the psutil path (``docs/platforms.md``, "Windows test status").
"""

from __future__ import annotations

import os
import sys

__all__ = ["process_alive", "process_start_time"]

#: start times closer than this are the same process [s] (psutil rounds on some platforms)
_SAME_START_S = 1.0
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_start_time(pid: int | None = None) -> float | None:
    """The start time of ``pid`` (default: this process) as psutil reports it (seconds since
    the epoch), or ``None`` when it cannot be read."""
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a dependency
        return None
    try:
        return float(psutil.Process(os.getpid() if pid is None else pid).create_time())
    except (psutil.Error, OSError, ValueError):
        return None


def process_alive(pid: int, started: float | None = None) -> bool:
    """True while the process ``pid`` exists and is not a zombie. With ``started`` (its
    :func:`process_start_time`), a process with another start time is a reused PID: False."""
    if type(pid) is not int or pid <= 0:  # never a bool
        return False
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil is a dependency
        return _alive_without_psutil(pid, started)
    try:
        p = psutil.Process(pid)
        if started is not None and abs(p.create_time() - started) > _SAME_START_S:
            return False
        return p.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):  # AccessDenied and the like: it exists
        return True


#: 100-ns intervals from 1601-01-01 (FILETIME) to 1970-01-01
_FILETIME_EPOCH = 116444736000000000


def _alive_without_psutil(pid: int, started: float | None) -> bool:  # pragma: no cover
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        ft = ctypes.POINTER(wintypes.FILETIME)
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE, ft, ft, ft, ft]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: it exists
        try:
            code = wintypes.DWORD()
            if k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != _STILL_ACTIVE:
                return False
            if started is not None:
                created, ex, kt, ut = (wintypes.FILETIME() for _ in range(4))
                if k32.GetProcessTimes(h, ctypes.byref(created), ctypes.byref(ex),
                                       ctypes.byref(kt), ctypes.byref(ut)):
                    t = ((created.dwHighDateTime << 32) | created.dwLowDateTime)
                    if abs((t - _FILETIME_EPOCH) / 1e7 - started) > _SAME_START_S:
                        return False  # another process now has this PID
            return True
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)  # a zombie still answers: counted as alive here
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
