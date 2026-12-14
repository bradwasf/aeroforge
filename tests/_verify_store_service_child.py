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


if __name__ == "__main__":
    if sys.argv[1] == "crash_writer":
        crash_writer(sys.argv[2], int(sys.argv[3]))
