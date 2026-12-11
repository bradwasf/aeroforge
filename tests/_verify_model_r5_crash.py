"""TEST-ONLY crash injection at the ``os`` level for ``verify_model_r5_store.py``.

The round-4 harness (``_verify_model_r4_crash``) replaced the store's write primitives with
re-implementations. This one leaves ``aeroforge.project.fsutil`` and the store untouched and
interposes on the real system calls they make (``os.replace``, ``os.unlink``, ``os.write`` on
an append descriptor, ``os.open`` creating a file), for paths inside the project only.

Fault points (``(step, mode)``; ``step`` counts the interposed calls of one operation):

``replace``  ``before`` (the rename is not made: the fsynced temporary file is left, which is
             also what a power loss leaves when the rename was not yet made durable) or
             ``after`` (renamed; the directory fsync may or may not have run).
``unlink``   ``before`` / ``after``.
``write``    on a descriptor opened with ``O_APPEND``: ``before``, ``b1`` (first byte),
             ``half``, ``nonl`` (all but the newline), ``after`` (all bytes, not fsynced).
``create``   ``os.open`` with ``O_CREAT`` of a file that did not exist (not a ``.tmp``):
             ``after`` (an empty file is left).

After the first crash the "process" is dead: every later interposed call raises
:class:`Crash` without effect, so ``except BaseException`` clean-up in ``fsutil`` (which a
killed process never runs) cannot remove what the crash left.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import _verify_model_r4_crash as H4

Crash = H4.Crash
WRITE_MODES = ("before", "b1", "half", "nonl", "after")


class OsInjector:
    def __init__(self, root: Path, step: int | None, mode: str | None) -> None:
        self.root = os.path.realpath(root)
        self.step, self.mode = step, mode
        self.calls: list[tuple[str, str]] = []  # (kind, file name)
        self.dead = False
        self._append_fds: dict[int, str] = {}
        self._real = {n: getattr(os, n) for n in ("replace", "unlink", "write", "open")}

    # --- bookkeeping -----------------------------------------------------------------
    def _inside(self, path: Any) -> bool:
        try:
            p = os.path.realpath(os.fspath(path))
        except TypeError:
            return False
        return p == self.root or p.startswith(self.root + os.sep)

    def _point(self, kind: str, path: Any) -> str | None:
        if self.dead:
            raise Crash
        i = len(self.calls)
        self.calls.append((kind, Path(os.fspath(path)).name))
        return self.mode if i == self.step else None

    def _die(self) -> None:
        self.dead = True
        raise Crash

    # --- interposed calls --------------------------------------------------------------
    def _replace(self, src: Any, dst: Any, *a: Any, **k: Any) -> None:
        if not self._inside(dst):
            return self._real["replace"](src, dst, *a, **k)
        m = self._point("replace", dst)
        if m == "before":
            self._die()
        self._real["replace"](src, dst, *a, **k)
        if m == "after":
            self._die()
        return None

    def _unlink(self, path: Any, *a: Any, **k: Any) -> None:
        if not self._inside(path):
            return self._real["unlink"](path, *a, **k)
        name = Path(os.fspath(path)).name
        if name.endswith(".tmp") and self.dead:
            raise Crash  # clean-up a dead process never runs
        if name.endswith(".tmp"):
            return self._real["unlink"](path, *a, **k)
        m = self._point("unlink", path)
        if m == "before":
            self._die()
        self._real["unlink"](path, *a, **k)
        if m == "after":
            self._die()
        return None

    def _open(self, path: Any, flags: int, *a: Any, **k: Any) -> int:
        inside = self._inside(path)
        if inside and self.dead:
            raise Crash
        creating = (
            inside
            and flags & os.O_CREAT
            and not os.path.exists(path)
            and not Path(os.fspath(path)).name.endswith(".tmp")
        )
        m = self._point("create", path) if creating else None
        fd = self._real["open"](path, flags, *a, **k)
        if inside and flags & os.O_APPEND:
            self._append_fds[fd] = Path(os.fspath(path)).name
        if m == "after":
            os.close(fd)
            self._die()
        return fd

    def _write(self, fd: int, data: Any) -> int:
        if fd not in self._append_fds:
            return self._real["write"](fd, data)
        m = self._point("write", self._append_fds[fd])
        b = bytes(data)
        if m is None:
            return self._real["write"](fd, data)
        if m == "before":
            self._die()
        cut = {"b1": 1, "half": max(1, len(b) // 2), "nonl": len(b) - 1, "after": len(b)}[m]
        self._real["write"](fd, b[:cut])
        self._die()
        return 0  # pragma: no cover

    def install(self) -> None:
        os.replace = self._replace  # type: ignore[assignment]
        os.unlink = self._unlink  # type: ignore[assignment]
        os.open = self._open  # type: ignore[assignment]
        os.write = self._write  # type: ignore[assignment]

    def uninstall(self) -> None:
        for n, f in self._real.items():
            setattr(os, n, f)


def modes(kind: str) -> tuple[str, ...]:
    return {
        "replace": ("before", "after"),
        "unlink": ("before", "after"),
        "write": WRITE_MODES,
        "create": ("after",),
    }[kind]


def run_op(op: str, root: Path, ctx: dict[str, Any], step: int | None, mode: str | None) -> list:
    """Run ``H4.OPS[op]`` on ``root`` with a crash at ``(step, mode)`` (None: no crash);
    returns the interposed calls."""
    inj = OsInjector(root, step, mode)
    inj.install()
    try:
        H4.OPS[op][1](root, ctx)
    except Crash:
        pass
    finally:
        inj.uninstall()
    return inj.calls


def run_recovery(root: Path, step: int | None, mode: str | None) -> list:
    inj = OsInjector(root, step, mode)
    inj.install()
    try:
        H4.proj(root).recover_log()
    except Crash:
        pass
    finally:
        inj.uninstall()
    return inj.calls


def points(calls: list[tuple[str, str]]) -> list[tuple[int, str]]:
    return [(i, m) for i, (kind, _) in enumerate(calls) for m in modes(kind)]
