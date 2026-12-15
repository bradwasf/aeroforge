"""A second executable file that runs the same program, for the executable-identity tests.

Those tests need two files with different contents (so different SHA-256 digests) that start
the same solver and print the same banner. On POSIX that is a ``#!/bin/sh`` wrapper that
``exec``s the real binary. Windows starts no ``#!`` script, so there it is a copy of the
``.exe`` with a few bytes appended after the PE image; the loader maps only the image, so the
copy runs exactly as the original.
"""

from __future__ import annotations

import sys
from pathlib import Path

__all__ = ["same_program"]


def same_program(target: Path | str, bin_dir: Path, name: str, tag: str = "") -> Path:
    """Write a different file in ``bin_dir`` that runs ``target``; return its path.

    ``name`` is the bare program name (``avl``); on Windows the file is ``<name>.exe``.
    ``tag`` goes into the file, so two calls with different tags give different digests.
    """
    target = Path(target)
    if sys.platform == "win32":
        w = bin_dir / f"{name}.exe"
        w.write_bytes(target.read_bytes() + f"\n# same program {tag}\n".encode())
        return w
    w = bin_dir / name
    w.write_text(f'#!/bin/sh\n# build {tag}\nexec "{target}" "$@"\n')
    w.chmod(0o755)
    return w
