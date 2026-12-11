"""Per-worker TCP port ranges for the live-server tests (``pytest -n N``, pytest-xdist).

A live test picks a port from its file's fixed range by checking that it is free, then starts
a server that binds it a moment later. Several files share ranges (e.g. 47880-47899). Serially
that is safe: one file runs at a time. With pytest-xdist, two workers could both see the same
port as free and race for it, and one server would fail to bind ("already in use"). So each
worker gets its own copy of every range, shifted *down* by ``STRIDE`` per worker index:

* serial run (no ``PYTEST_XDIST_WORKER``) and worker ``gw0``: the ranges are unchanged;
* ``gwK``: ``range(start - K * STRIDE, stop - K * STRIDE)``.

Every fixed range lies inside ``[LOW, HIGH)`` (400 ports), so the copies of different workers
never overlap. Shifting down keeps them below the OS ephemeral range (49152+ on macOS) and away
from the reserved API/UI ports 47610/47611, which the tests never bind. Within a worker,
files still run one at a time, exactly as in a serial run.
"""

from __future__ import annotations

import os

LOW, HIGH = 47600, 48000
STRIDE = HIGH - LOW


def worker_index() -> int:
    """0 for a serial run, ``K`` for xdist worker ``gwK``."""
    w = os.environ.get("PYTEST_XDIST_WORKER", "")
    return int(w[2:]) if w.startswith("gw") and w[2:].isdigit() else 0


def worker_ports(start: int, stop: int) -> range:
    """This worker's copy of the fixed port range ``range(start, stop)``."""
    if not LOW <= start < stop <= HIGH:
        raise ValueError(f"port range {start}-{stop} is outside {LOW}-{HIGH}")
    off = STRIDE * worker_index()
    if start - off < 1024:
        raise ValueError(f"too many xdist workers for the live-test port ranges ({worker_index()})")
    return range(start - off, stop - off)


def describe(r: range) -> str:
    """``"47640-47659"`` for ``range(47640, 47660)`` (inclusive, for messages)."""
    return f"{r.start}-{r.stop - 1}"
