"""TEST-ONLY crash-injection harness for ``verify_recheck2_crash.py`` (re-check round 3).

Kept in an importable module (leading underscore: not collected) so that a spawned child
process can run the same operation with a real ``os._exit`` at a chosen write step.

Every file write the project store performs goes through the primitives that
``aeroforge.project.store`` imports by name: ``append_line``, ``atomic_write`` and
``write_once``. (Round 3 also listed ``truncate_file`` and an unwrapped ``b"\\n"`` write in
``_recover_log``. Fix round 3 replaced both with one atomic rewrite of ``log.jsonl`` through
``atomic_write``, so every write is now injectable; the store no longer imports
``truncate_file``.) The harness wraps those names and, at step *i*, simulates the process
dying:

``before``  nothing of step *i* is written;
``after``   step *i* completed (fsynced), nothing after it;
``torn``    ``append_line`` only: the first half of the line's bytes, no newline;
``nonl``    ``append_line`` only: the whole line except the trailing newline.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aeroforge.project.store as store_mod
from aeroforge.model.canonical import canonical_json
from aeroforge.project import Project, mint_human_approval_capability
from aeroforge.testing import example_aircraft_dict

PRIMITIVES = ("append_line", "atomic_write", "write_once")
ZERO = "0" * 64


class Crash(BaseException):
    """Stands in for the process dying (BaseException: no ``except Exception`` swallows it)."""


def named(n: str) -> dict[str, Any]:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def complete_lines(data: bytes) -> list[str]:
    """Newline-terminated, non-blank lines of a log file."""
    out = []
    for raw in data.split(b"\n")[:-1]:
        if raw.strip():
            out.append(raw.decode("utf-8"))
    return out


def chained_prefix(data: bytes) -> list[str]:
    """The complete lines that chain from the genesis value, up to the first break."""
    prev, out = ZERO, []
    for line in complete_lines(data):
        try:
            ok = json.loads(line).get("prev") == prev
        except ValueError:
            ok = False
        if not ok:
            break
        out.append(line)
        prev = sha(line)
    return out


def _append_chained(
    root: Path, event: str, *, newline: bool = True, move_head: bool = False, announce: bool = True
) -> str:
    """Append a correctly chained line (computed here: the harness plays the store).

    Fix round 3: like the store, the line carries the project id, and ``announce`` first
    names its hash in ``log.head`` (``<tip> <hash>``), which is what the store writes
    before every append; a crash leftover always has that announcement.
    ``announce=False`` produces a state no crash can (used by ``setup_extended``)."""
    log = root / "log.jsonl"
    lines = complete_lines(log.read_bytes())
    tip = sha(lines[-1]) if lines else ZERO
    pid = json.loads((root / "project.json").read_text())["id"]
    line = canonical_json(
        {"ts": "2026-12-10T00:00:00+00:00", "event": event, "project": pid, "prev": tip}
    )
    if announce and not move_head:
        (root / "log.head").write_text(f"{tip} {sha(line)}\n", newline="")
    with open(log, "ab") as f:
        f.write(line.encode() + (b"\n" if newline else b""))
    if move_head:
        (root / "log.head").write_text(sha(line) + "\n", newline="")
    return line


# --- preconditions ---------------------------------------------------------------------
def setup_clean(root: Path) -> dict[str, Any]:
    p = Project.create(root, "x")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    return {"r0": r}


def setup_draft(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    p = Project(root)
    ctx["r"] = p.commit(named("b"), author="bot", author_kind="ai_agent", message="m").id
    return ctx


def setup_torn(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    with open(root / "log.jsonl", "ab") as f:
        f.write(b'{"event":"revision_cre')  # a torn append
    return ctx


def setup_unrolled(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    ctx["pending"] = _append_chained(root, "service_note")  # appended, head not moved
    return ctx


def setup_unterminated(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    ctx["pending"] = _append_chained(root, "service_note", newline=False)
    return ctx


def setup_edited(root: Path) -> dict[str, Any]:
    ctx = setup_clean(root)
    p = Project(root)
    p.log_event("note_a")
    p.log_event("note_b")
    log = root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[-2] = lines[-2].replace('"note_a"', '"note_x"')  # breaks the link to the next line
    log.write_text("\n".join(lines) + "\n", newline="")
    return ctx


def setup_extended(root: Path) -> dict[str, Any]:
    """Two chained lines beyond ``log.head`` (not a crash state: needs a reseal)."""
    ctx = setup_clean(root)
    _append_chained(root, "note_a", announce=False)
    _append_chained(root, "note_b", announce=False)
    return ctx


def _cap():
    return mint_human_approval_capability("ana", session="crash-test")


OPS: dict[
    str, tuple[Callable[[Path], dict[str, Any]], Callable[[Project, dict[str, Any]], Any]]
] = {
    "commit": (
        setup_clean,
        lambda p, c: p.commit(named("b"), author="bot", author_kind="ai_agent", message="m"),
    ),
    "commit_approve": (
        setup_clean,
        lambda p, c: p.commit(
            named("b"), author="ana", author_kind="human", message="m", approve=_cap()
        ),
    ),
    "approve": (setup_draft, lambda p, c: p.approve(c["r"], _cap())),
    "log_event": (setup_clean, lambda p, c: p.log_event("service_note", x=1)),
    "recover_torn": (setup_torn, lambda p, c: p.recover_log()),
    "recover_roll": (setup_unrolled, lambda p, c: p.recover_log()),
    "recover_unterminated": (setup_unterminated, lambda p, c: p.recover_log()),
    "reseal_edited": (setup_edited, lambda p, c: p.reseal_log(_cap())),
    "reseal_extended": (setup_extended, lambda p, c: p.reseal_log(_cap())),
}


# --- injection -------------------------------------------------------------------------
class Injector:
    """Wraps the store's write primitives; records every call; crashes at one step."""

    def __init__(self, step: int | None, mode: str, die: Callable[[], None]) -> None:
        self.step, self.mode, self.die = step, mode, die
        self.calls: list[tuple[str, str]] = []
        self.written_lines: list[str] = []  # lines fully appended (newline included)
        self._real = {n: getattr(store_mod, n) for n in PRIMITIVES}

    def install(self, setattr_: Callable[[Any, str, Any], None]) -> None:
        for n in PRIMITIVES:
            setattr_(store_mod, n, self._wrap(n))

    def _wrap(self, name: str) -> Callable[..., Any]:
        real = self._real[name]

        def wrapped(path: Path, arg: Any) -> Any:
            i = len(self.calls)
            self.calls.append((name, Path(path).name))
            if i == self.step:
                if self.mode == "before":
                    self.die()
                if name == "append_line" and self.mode in ("torn", "nonl"):
                    data = arg.encode("utf-8")
                    part = data[: max(1, len(data) // 2)] if self.mode == "torn" else data
                    with open(path, "ab") as f:
                        f.write(part)
                        f.flush()
                        os.fsync(f.fileno())
                    self.die()
            out = real(path, arg)
            if name == "append_line":
                self.written_lines.append(arg)
            if i == self.step and self.mode == "after":
                self.die()
            return out

        return wrapped


def modes_for(call: str) -> tuple[str, ...]:
    return ("before", "after", "torn", "nonl") if call == "append_line" else ("before", "after")


def child_main() -> None:  # pragma: no cover - runs in a subprocess
    """``python -c 'import _verify_recheck2_crash as H; H.child_main()' root op step mode``.

    Performs ``op`` on the prepared project and dies with ``os._exit(0)`` at the step;
    prints the lines it fully appended (JSON) to stderr right before dying.
    """
    root, op, step, mode = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4]
    ctx = json.loads((root.parent / "ctx.json").read_text())

    def die() -> None:
        sys.stderr.write(json.dumps(inj.written_lines) + "\n")
        sys.stderr.flush()
        os._exit(0)

    inj = Injector(step, mode, die)
    inj.install(setattr)
    OPS[op][1](Project(root), ctx)
    sys.stderr.write(json.dumps(inj.written_lines) + "\n")
    os._exit(3)  # the step was never reached
