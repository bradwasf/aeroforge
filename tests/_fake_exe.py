"""Fake programs for tests: an executable that runs a piece of Python, on every platform.

Tests stand in for agent CLIs, solvers and helper tools with small fake programs. A shell
script cannot be one on Windows, and neither can a Python file with a ``#!`` line: Windows runs
neither, and a product that looks a tool up the way Windows does (``PATHEXT``) never even finds
a file without an extension. :func:`write_fake` writes a fake that the product finds and starts
exactly as it would find and start the real tool:

* POSIX: ``path`` itself, a ``#!`` script for this interpreter, made executable.
* Windows: ``path`` + ``.exe``, a real console program. It is the launcher that the ``installer``
  package (a dependency of the component manager) puts in front of every console script a wheel
  installs, followed by ``#!"<this interpreter>"`` and a zip holding the fake's source as
  ``__main__.py``. The launcher runs the interpreter on its own file with the rest of its command
  line passed on unchanged and returns its exit status; no ``cmd.exe`` is involved, so the
  product's arguments reach the fake exactly as they would reach a native ``.exe``.

The fake's source runs as ``__main__`` with ``sys.argv[1:]`` the arguments it was given. On
Windows ``__file__`` is inside the ``.exe``; a fake that needs files gets absolute paths in its
source.
"""

from __future__ import annotations

import io
import os
import platform
import stat
import sys
import zipfile
from pathlib import Path

__all__ = ["EXE", "change_fake", "exe_name", "fake_path", "fake_source", "write_fake"]

#: the suffix of a program file on this platform
EXE = ".exe" if os.name == "nt" else ""


def exe_name(name: str) -> str:
    """``name`` as the file name of a program on this platform (``claude`` -> ``claude.exe``
    on Windows)."""
    return name + EXE if EXE and not name.lower().endswith(EXE) else name


def fake_path(path: Path | str) -> Path:
    """The file :func:`write_fake` writes for ``path``."""
    p = Path(path)
    return p.with_name(exe_name(p.name))


def _launcher() -> bytes:  # pragma: no cover - Windows only
    from importlib.resources import files

    from installer import _scripts

    arm = platform.machine().lower() in ("arm64", "aarch64")
    return (files(_scripts) / ("t64-arm.exe" if arm else "t64.exe")).read_bytes()


def fake_bytes(source: str, *, python: str | None = None) -> bytes:
    """The bytes of the fake program :func:`write_fake` writes."""
    python = python or sys.executable
    if os.name != "nt":
        return f"#!{python}\n{source}".encode()
    zipped = io.BytesIO()  # pragma: no cover - Windows only
    with zipfile.ZipFile(zipped, "w") as zf:
        zf.writestr("__main__.py", source)
    return _launcher() + f'#!"{python}"\r\n'.encode() + zipped.getvalue()


def write_fake(path: Path | str, source: str, *, python: str | None = None) -> Path:
    """Write the fake program for ``path`` that runs the Python ``source``; return its file
    (``path`` on POSIX, ``path.exe`` on Windows). Rewriting an existing fake replaces it in
    place (same file, new size)."""
    out = fake_path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(fake_bytes(source, python=python))
    out.chmod(out.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return out


def fake_source(fake: Path | str) -> str:
    """The Python source of the fake program file ``fake`` (as written by
    :func:`write_fake`)."""
    fake = Path(fake)
    if os.name != "nt":
        return fake.read_text(encoding="utf-8").split("\n", 1)[1]
    with zipfile.ZipFile(fake) as zf:  # pragma: no cover - Windows only
        return zf.read("__main__.py").decode("utf-8")


def change_fake(fake: Path | str, text: str) -> Path:
    """Rewrite the fake program file ``fake`` in place with ``text`` appended to its source
    (an update of the tool where it is installed: same file, new size and mtime)."""
    fake = Path(fake)
    stem = fake.name[: len(fake.name) - len(EXE)] if EXE and fake.name.endswith(EXE) else fake.name
    return write_fake(fake.with_name(stem), fake_source(fake) + text)
