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

:func:`hard_kill` ends a process the way ``kill -9`` does, on every platform.
"""

from __future__ import annotations

import os
import signal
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


#: what a process started with :data:`PYTHON` must pass to the Python processes *it* starts with
#: :data:`PYTHON`: the interpreter removes ``__PYVENV_LAUNCHER__`` from its own environment at
#: start-up, so a grandchild would not find this virtual environment. Empty elsewhere.
LAUNCHER_ENV: dict[str, str] = {"__PYVENV_LAUNCHER__": sys.executable} if VENV_LAUNCHER else {}


def python_env(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """The environment for a process started with :data:`PYTHON`: ``env`` (default: this
    process's environment) plus ``__PYVENV_LAUNCHER__`` behind a Windows venv launcher, so the
    interpreter uses this virtual environment. ``None`` (inherit) when nothing is to be added
    and ``env`` is ``None``."""
    if not VENV_LAUNCHER:
        return dict(env) if env is not None else None
    return {**(os.environ if env is None else env), **LAUNCHER_ENV}


#: the return code of a process ended by :func:`hard_kill` (as ``Popen.returncode`` reports it)
HARD_KILL_RETURNCODE: int = signal.SIGTERM if os.name == "nt" else -signal.SIGKILL


def hard_kill(pid: int) -> None:
    """End process ``pid`` at once: no signal handler, ``finally`` block, ``atexit`` hook or
    buffer flush runs in it. POSIX: ``SIGKILL``. Windows: ``TerminateProcess`` (what
    ``os.kill`` does for any signal but the two console events, with the signal number as the
    exit code, so the return code tells this kill from a normal exit). Start the process with
    :data:`PYTHON`: behind a venv launcher, ``pid`` must be the interpreter's."""
    os.kill(pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
