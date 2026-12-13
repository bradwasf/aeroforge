"""The Python interpreter itself, for tests that start a Python process and then limit, kill or
watch it as a process (Job Objects, parent checks).

On Windows a virtual environment's ``Scripts\\python.exe`` is a launcher: it starts the base
interpreter as a *child* process (``__PYVENV_LAUNCHER__`` tells that child which environment it
runs in) and waits for it. A test that assigns ``Popen([sys.executable, ...])`` to a Job Object,
kills it, or treats it as the parent of what it starts acts on the launcher, not on the
interpreter: the interpreter is a second process, it may start before the assignment, and it
survives a kill of the launcher. ``multiprocessing`` bypasses the launcher the same way
(``multiprocessing.popen_spawn_win32``). Elsewhere :data:`PYTHON` is ``sys.executable`` and
:func:`python_env` returns the environment unchanged.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


#: True where ``sys.executable`` is a Windows venv launcher
VENV_LAUNCHER = (sys.platform == "win32"
                 and not _same(sys.executable, getattr(sys, "_base_executable", sys.executable)))

#: the interpreter to start: the base interpreter behind a Windows venv launcher, else
#: ``sys.executable``
PYTHON: str = sys._base_executable if VENV_LAUNCHER else sys.executable  # type: ignore[attr-defined]


def python_env(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """The environment for a process started with :data:`PYTHON`: ``env`` (default: this
    process's environment) plus ``__PYVENV_LAUNCHER__`` behind a Windows venv launcher, so the
    interpreter uses this virtual environment. ``None`` (inherit) when nothing is to be added
    and ``env`` is ``None``."""
    if not VENV_LAUNCHER:
        return dict(env) if env is not None else None
    out = dict(os.environ if env is None else env)
    out["__PYVENV_LAUNCHER__"] = sys.executable
    return out
