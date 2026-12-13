"""The bash that runs the repository's shell scripts in tests, on Windows, macOS and Linux.

On Windows the ``bash`` found on ``PATH`` is often ``System32\\bash.exe``, the launcher of the
Windows Subsystem for Linux, which runs nothing without an installed distribution and would not
see Windows paths if it did. The scripts are run there with Git for Windows' bash instead (the
MSYS2 bash every Git for Windows install ships, the GitHub runners' included).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

__all__ = ["BASH", "bash"]


def _windows_bash() -> str | None:  # pragma: no cover - Windows only
    try:
        exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True,
                                   check=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        exec_path = ""
    if exec_path:  # <root>/mingw64/libexec/git-core
        root = Path(exec_path).parents[2]
        for cand in (root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"):
            if cand.is_file():
                return str(cand)
    found = shutil.which("bash")
    windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
    if found and not found.lower().startswith(windir) and "windowsapps" not in found.lower():
        return found
    return None


#: the bash to run scripts with (``None`` on a Windows machine without Git for Windows)
BASH: str | None = _windows_bash() if os.name == "nt" else "bash"


def bash() -> str:
    """:data:`BASH`, or skip the calling test when there is none."""
    if BASH is None:  # pragma: no cover - Windows only
        pytest.skip("needs a POSIX bash; on Windows that is Git for Windows' bash, not found here "
                    "(the bash on PATH is the WSL launcher)")
    return BASH
