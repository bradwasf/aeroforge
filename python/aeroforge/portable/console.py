"""Whether a standard stream is an interactive terminal, on Windows, macOS and Linux.

``isatty()`` alone is wrong on Windows: it is true for every character device, the ``NUL``
device included (a stream redirected to ``subprocess.DEVNULL`` or ``< NUL``). There only a
console handle counts: one whose console mode can be read.
"""

from __future__ import annotations

import sys
from typing import Any

__all__ = ["is_terminal"]


def is_terminal(stream: Any) -> bool:
    """Whether ``stream`` is an interactive terminal (``None`` and closed streams are not)."""
    try:
        if stream is None or not stream.isatty():
            return False
        return sys.platform != "win32" or _windows_console(stream.fileno())
    except (AttributeError, OSError, ValueError):
        return False


def _windows_console(fd: int) -> bool:  # pragma: no cover - Windows only
    """True if ``fd`` is a console handle: ``GetConsoleMode`` succeeds on it."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetConsoleMode.restype = wintypes.BOOL
    mode = wintypes.DWORD()
    handle = msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined]
    return bool(k32.GetConsoleMode(handle, ctypes.byref(mode)))
