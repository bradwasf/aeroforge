"""Child-process entry points for ``verify_store_service_store.py`` (spawned, so they must be
importable by module name). Not a test module."""

from __future__ import annotations

import sys
import time
from typing import Any


def _model(tag: str) -> dict[str, Any]:
    from aeroforge.testing import example_aircraft_dict

    d = example_aircraft_dict()
    d["meta"]["name"] = tag
    return d


def concurrent_committer(root: str, worker: int, n: int, barrier: Any, out: Any) -> None:
    """S2: ``n`` commits with ``parent="head"``, retrying on a lost compare-and-swap."""
    from aeroforge.project import HeadConflictError, Project

    p = Project.open(root)
    barrier.wait()
    made, conflicts = 0, 0
    while made < n:
        try:
            p.commit(_model(f"w{worker}-{made}"), author=f"w{worker}", author_kind="human",
                     message=f"w{worker} c{made}", parent="head")
            made += 1
        except HeadConflictError:
            conflicts += 1
    out.put((worker, made, conflicts))


def exclusive_creator(root: str, worker: int, barrier: Any, out: Any) -> None:
    """S4: race ``Project.create(exclusive=True)`` on one directory."""
    from aeroforge.project import Project, ProjectExistsError

    barrier.wait()
    try:
        Project.create(root, f"creator-{worker}", exclusive=True)
        out.put((worker, "created"))
    except ProjectExistsError:
        out.put((worker, "exists"))
    except BaseException as e:  # anything else is a finding
        out.put((worker, f"error {type(e).__name__}: {e}"))


def crash_writer(root: str, start: int) -> None:
    """S3: write forever (commit, approve every 2nd, move the head back every 5th) until
    the parent sends SIGKILL. Prints ``ready`` once the project is open."""
    from aeroforge.project import Project, mint_human_approval_capability

    p = Project.open(root)
    cap = mint_human_approval_capability("crash-human", session="crash-session")
    print("ready", flush=True)
    i = start
    deadline = time.monotonic() + 60.0  # never outlive a parent that failed to kill us
    while time.monotonic() < deadline:
        r = p.commit(_model(f"crash-{i}"), author="crash-human", author_kind="human",
                     message=f"c{i}", parent="head")
        if i % 2 == 0:
            p.approve(r.id, cap)
        if i % 5 == 0:
            hist = p.history()
            if len(hist) > 2:
                p.set_head(hist[2].id)
        i += 1


# --- S3b: steered crash injection -------------------------------------------------------------
INJECT_OPS = ("write", "fsync", "replace", "rename", "unlink", "mkdir", "rmdir", "ftruncate")
NEW_NOTES = {"a.txt": b"note a: new\n", "b.txt": b"note b: new\n"}
NEW_REPORT = {"report.md": b"# new\n", "evidence.json": b"{\"v\": 2}\n"}


def _operation(p: Any, op: str) -> Any:
    """The one store operation of an S3b case, ready to run (set-up done beforehand)."""
    from pathlib import Path

    from aeroforge.project import mint_human_approval_capability

    root = Path(p.root)
    hist = p.history()  # newest first: [r2, r1]
    if op == "commit":
        model = _model("inject-new")
        return lambda: p.commit(model, author="h", author_kind="human", message="new",
                                parent="head")
    if op == "approve":
        cap = mint_human_approval_capability("inject-human", session="inject-session")
        return lambda: p.approve(hist[0].id, cap)
    if op == "set_head":
        return lambda: p.set_head(hist[1].id)
    if op == "write_logged":
        files = {root / "notes" / n: b for n, b in NEW_NOTES.items()}
        return lambda: p.write_logged(files, "notes_written")
    if op == "swap_logged":
        staged = root / "reports" / ".build-new"
        (staged / "plots").mkdir(parents=True)
        for n, b in NEW_REPORT.items():
            (staged / n).write_bytes(b)
        return lambda: p.swap_logged(staged, root / "reports" / "r1", "report_swapped")
    raise ValueError(op)


def crash_inject(root: str, op: str, mode: str, n: int) -> None:
    """S3b: run ``op`` once on the project at ``root`` and die with ``os._exit(9)``:
    ``mode == "op"``: just before the ``n``-th call (1-based) of one of :data:`INJECT_OPS`;
    ``mode in ("half", "nonl")``: at the ``n``-th log-line append, after writing half the
    line or the whole line without its newline. Prints ``done <count>`` (and exits 0) if
    the operation finished first, ``<count>`` being the calls (or appends) it made."""
    import os

    import aeroforge.project.store as store
    from aeroforge.project import Project

    p = Project.open(root)
    run = _operation(p, op)
    calls = 0
    if mode == "op":
        for name in INJECT_OPS:
            real = getattr(os, name)

            def wrapped(*a: Any, _real: Any = real, **k: Any) -> Any:
                nonlocal calls
                calls += 1
                if calls == n:
                    os._exit(9)
                return _real(*a, **k)

            setattr(os, name, wrapped)
    else:
        real_append = store.append_line

        def torn(path: Any, line: str) -> None:
            nonlocal calls
            calls += 1
            if calls == n:
                data = line.encode("utf-8")
                data = data[: len(data) // 2] if mode == "half" else data
                fd = os.open(path, os.O_WRONLY | os.O_APPEND)
                os.write(fd, data)
                os._exit(9)
            real_append(path, line)

        store.append_line = torn
    run()
    print(f"done {calls}", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "crash_writer":
        crash_writer(sys.argv[2], int(sys.argv[3]))
    elif sys.argv[1] == "crash_inject":
        crash_inject(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]))
