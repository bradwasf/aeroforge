"""TEST-ONLY crash-injection harness for ``verify_model_r4_crash.py`` (round-4 re-check).

Finer than the round-3 harness (``_verify_recheck2_crash.py``), which crashed *between* the
store's write primitives. This one re-implements the primitives the store imports
(``append_line``, ``atomic_write``, ``write_once``) step by step, with the same system calls
as ``aeroforge.project.fsutil``, and can stop the "process" inside them:

``atomic_write(path, data)``
    ``before``  nothing written;
    ``tmp``     temporary file written and fsynced, not renamed (crash between ``fsync`` and
                ``os.replace``; also what a power loss leaves when the rename was not yet
                made durable by the directory ``fsync``): a ``.<name>.*.tmp`` file is left;
    ``after``   renamed and the directory fsynced.
``append_line(path, line)``
    ``before`` / ``after`` as above, and the line's first 1 byte (``b1``), a cut inside the
    first multi-byte UTF-8 character (``utf8``, only if the line has one), half of the bytes
    (``half``), or every byte but the newline (``nonl``): a crash after ``os.write`` returned
    a short count, or a power loss before the ``fsync`` (any prefix may survive).

A crash is a :class:`Crash` exception (``BaseException``, so no ``except Exception`` in the
store can swallow it); the wrappers never clean up, so leftovers stay as a dead process
would leave them. ``child_main`` repeats one case with a real ``os._exit``.

The clock is fixed, so an operation's intended log lines are reproducible: running the same
operation without a crash on a copy of the precondition (same project id) gives exactly the
lines the interrupted run was writing.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aeroforge.project.store as store_mod
from aeroforge.project import Project, mint_human_approval_capability
from aeroforge.project.fsutil import fsync_dir
from aeroforge.testing import example_aircraft_dict

PRIMITIVES = ("append_line", "atomic_write", "write_once")
TS = "2026-12-10T00:00:00.000000+00:00"
_REV = "0123456789abcdef"


def clock() -> str:
    return TS


class Crash(BaseException):
    """Stands in for the process dying."""


def named(n: str) -> dict[str, Any]:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def cap() -> Any:
    return mint_human_approval_capability("ana", session="r4-crash")


def proj(root: Path) -> Project:
    return Project(root, clock=clock)


# --- preconditions ----------------------------------------------------------------------
def setup_empty(root: Path) -> dict[str, Any]:
    root.mkdir(parents=True)
    return {}


def setup_clean(root: Path) -> dict[str, Any]:
    p = Project.create(root, "x", clock=clock)
    return {"r0": p.commit(named("a"), author="ana", author_kind="human", message="m").id}


def setup_two(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    ctx["r1"] = proj(root).commit(named("b"), author="ana", author_kind="human", message="m").id
    return ctx


def setup_draft(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    p = proj(root)
    ctx["r"] = p.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    return ctx


def setup_torn(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    with open(root / "log.jsonl", "ab") as f:
        f.write(b'{"event":"revision_cre')
    return ctx


def setup_unterminated(root: Path) -> dict[str, Any]:
    """A crash state made by the store itself: crash at the append of ``log_event``, every
    byte but the newline written (log.head announces the line)."""
    ctx = setup_clean(root)
    inj = Injector(1, "nonl")
    inj.install()
    try:
        proj(root).log_event("service_note")
    except Crash:
        pass
    finally:
        inj.uninstall()
    return ctx


def setup_unrolled(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    inj = Injector(1, "after")  # line appended, log.head not moved
    inj.install()
    try:
        proj(root).log_event("service_note")
    except Crash:
        pass
    finally:
        inj.uninstall()
    return ctx


def setup_edited(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    p = proj(root)
    p.log_event("note_a")
    p.log_event("note_b")
    log = root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[-2] = lines[-2].replace('"note_a"', '"note_x"')
    log.write_text("\n".join(lines) + "\n", newline="")
    return ctx


def setup_rewound(root: Path) -> dict[str, Any]:
    """Two lines beyond log.head, unannounced (log.head rewound by a file edit)."""
    ctx = setup_clean(root)
    tip = (root / "log.head").read_text().split()[0]
    p = proj(root)
    p.log_event("note_a")
    p.log_event("note_b")
    (root / "log.head").write_text(tip + "\n", newline="")
    return ctx


MSG = "Zoë → café"  # multi-byte UTF-8 in the line, so a torn append can split a character

OPS: dict[str, tuple[Callable[[Path], dict[str, Any]], Callable[[Path, dict[str, Any]], Any]]] = {
    "create": (setup_empty, lambda r, c: Project.create(r, "x", clock=clock)),
    "commit": (
        setup_clean,
        lambda r, c: proj(r).commit(named("b"), author="bot", author_kind="ai_agent", message=MSG),
    ),
    "commit_approve": (
        setup_clean,
        lambda r, c: proj(r).commit(
            named("b"), author="ana", author_kind="human", message=MSG, approve=cap()
        ),
    ),
    "approve": (setup_draft, lambda r, c: proj(r).approve(c["r"], cap(), note=MSG)),
    "set_head": (setup_two, lambda r, c: proj(r).set_head(c["r0"])),
    "log_event": (setup_clean, lambda r, c: proj(r).log_event("service_note", text=MSG)),
    "recover_torn": (setup_torn, lambda r, c: proj(r).recover_log()),
    "recover_unterminated": (setup_unterminated, lambda r, c: proj(r).recover_log()),
    "recover_unrolled": (setup_unrolled, lambda r, c: proj(r).recover_log()),
    "reseal_edited": (setup_edited, lambda r, c: proj(r).reseal_log(cap())),
    "reseal_rewound": (setup_rewound, lambda r, c: proj(r).reseal_log(cap())),
}
RESEAL_OPS = ("reseal_edited", "reseal_rewound")


# --- injection ---------------------------------------------------------------------------
def _atomic_write_steps(path: Path, data: bytes, stop: str | None) -> None:
    """``fsutil.atomic_write`` with a stop point (same system calls, no cleanup)."""
    if stop == "before":
        raise Crash
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if stop == "tmp":
        raise Crash
    os.replace(tmp, path)
    fsync_dir(path.parent)
    if stop == "after":
        raise Crash


def _cut(data: bytes, mode: str) -> int | None:
    if mode == "b1":
        return 1
    if mode == "half":
        return max(1, len(data) // 2)
    if mode == "nonl":
        return len(data) - 1
    if mode == "utf8":
        for i, b in enumerate(data):
            if b >= 0xC0:  # lead byte of a multi-byte character: cut after it
                return i + 1
        return None
    return None


def _append_steps(path: Path, line: str, stop: str | None) -> None:
    if stop == "before":
        raise Crash
    data = (line + "\n").encode("utf-8")
    created = not path.exists()
    cut = _cut(data, stop) if stop else None
    # O_BINARY: on Windows a descriptor is text mode by default and os.write turns \n into \r\n
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    try:
        os.write(fd, data if cut is None else data[:cut])
        os.fsync(fd)
    finally:
        os.close(fd)
    if created:
        fsync_dir(path.parent)
    if stop is not None:  # every append mode other than "before" ends in a crash here
        raise Crash


def modes_for(prim: str, line: str | None = None) -> tuple[str, ...]:
    if prim != "append_line":
        return ("before", "tmp", "after")
    out = ["before", "b1", "half", "nonl", "after"]
    if line is not None and any(ord(ch) > 127 for ch in line):
        out.insert(2, "utf8")
    return tuple(out)


class Injector:
    """Replaces the store's write primitives; records calls; crashes at one step."""

    def __init__(self, step: int | None, mode: str | None) -> None:
        self.step, self.mode = step, mode
        self.calls: list[tuple[str, str, str | None]] = []  # (primitive, file, line)
        self._real = {n: getattr(store_mod, n) for n in PRIMITIVES}

    def install(self) -> None:
        store_mod.append_line = self._append  # type: ignore[assignment]
        store_mod.atomic_write = self._atomic  # type: ignore[assignment]
        store_mod.write_once = self._write_once  # type: ignore[assignment]

    def uninstall(self) -> None:
        for n, f in self._real.items():
            setattr(store_mod, n, f)

    def _stop(self, prim: str, path: Path, line: str | None) -> str | None:
        i = len(self.calls)
        self.calls.append((prim, Path(path).name, line))
        return self.mode if i == self.step else None

    def _append(self, path: Path, line: str) -> None:
        _append_steps(Path(path), line, self._stop("append_line", path, line))

    def _atomic(self, path: Path, data: bytes) -> None:
        _atomic_write_steps(Path(path), data, self._stop("atomic_write", path, None))

    def _write_once(self, path: Path, data: bytes) -> bool:
        path = Path(path)
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError(f"content-addressed file {path} exists with different content")
            return False
        _atomic_write_steps(path, data, self._stop("write_once", path, None))
        return True


def trace(op: str, base: Path) -> list[tuple[str, str, str | None]]:
    """Primitive calls of ``op`` run to completion on a fresh precondition."""
    root = Path(tempfile.mkdtemp(prefix=f"trace-{op}-", dir=base)) / "p"
    setup, run = OPS[op]
    ctx = setup(root)
    inj = Injector(None, None)
    inj.install()
    try:
        run(root, ctx)
    finally:
        inj.uninstall()
    return inj.calls


def crash_points(op: str, base: Path) -> list[tuple[int, str]]:
    return [
        (i, m) for i, (prim, _, line) in enumerate(trace(op, base)) for m in modes_for(prim, line)
    ]


# --- log helpers -------------------------------------------------------------------------
def complete_lines(data: bytes) -> list[bytes]:
    return [raw for raw in data.split(b"\n")[:-1] if raw.strip()]


def tail(data: bytes) -> bytes:
    return data[data.rfind(b"\n") + 1 :]


def read_log(root: Path) -> bytes:
    try:
        return (root / "log.jsonl").read_bytes()
    except FileNotFoundError:
        return b""


def entries(data: bytes) -> list[dict[str, Any]]:
    return [json.loads(x) for x in complete_lines(data)]


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, symlinks=True)


def child_main() -> None:  # pragma: no cover - runs in a subprocess
    """``python -c 'import _verify_model_r4_crash as H; H.child_main()' root op step mode``:
    run ``op`` and ``os._exit(0)`` at the crash point (exit 3: never reached)."""
    root, op, step, mode = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4]
    ctx = json.loads((root.parent / "ctx.json").read_text())
    inj = Injector(step, mode)
    inj.install()
    try:
        OPS[op][1](root, ctx)
    except Crash:
        os._exit(0)
    os._exit(3)
