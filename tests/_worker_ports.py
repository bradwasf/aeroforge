"""Port ranges for the live-server tests that no other pytest process on the host shares.

A live test picks a port from its file's fixed range by checking that it is free, then starts
a server that binds it a moment later. Several files share ranges (e.g. 47880-47899), and many
pytest processes may run on one host at once: the workers of ``pytest -n N`` (pytest-xdist) and
the gates of other checkouts. Two of them could both see the same port as free and race for it;
one server then fails with "already in use" (seen: two checkouts' gates both took 47662).

So every pytest process claims a *port block* for its lifetime: an exclusive ``flock`` on
``<temp dir>/aeroforge-test-port-blocks/<k>.lock`` for the first free ``k`` in 1..``BLOCKS``.
The OS releases the lock when the process ends, however it ends, so no stale claim survives.
Block ``k`` shifts every fixed range down by ``k * STRIDE``. Every fixed range lies inside
``[LOW, HIGH)`` (400 ports), so the blocks of different processes never overlap, and none of
them overlaps the fixed ranges themselves (block 0), which older checkouts still use as they
are. Within a process, files and tests run one at a time, as before.

Platforms without ``fcntl`` (Windows) fall back to the xdist worker index (``gwK`` -> block
``K + 1``), which separates this run's workers but not concurrent runs.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

LOW, HIGH = 47600, 48000
STRIDE = HIGH - LOW
#: block ``BLOCKS`` reaches down to 47600 - 60 * 400 = 23600
BLOCKS = 60
#: resolved once, at import (collection), so a test that monkeypatches TMPDIR changes nothing
BLOCK_DIR = Path(tempfile.gettempdir()) / "aeroforge-test-port-blocks"

_block: int | None = None
_lock_fd: int | None = None  # kept open: closing it would release the claim


def _worker_index() -> int:
    w = os.environ.get("PYTEST_XDIST_WORKER", "")
    return int(w[2:]) if w.startswith("gw") and w[2:].isdigit() else 0


def port_block() -> int:
    """This process's block (1..BLOCKS), claimed on first use and held until the process ends."""
    global _block, _lock_fd
    if _block is not None:
        return _block
    try:
        import fcntl
    except ImportError:  # Windows
        _block = _worker_index() + 1
        return _block
    BLOCK_DIR.mkdir(mode=0o700, exist_ok=True)
    for k in range(1, BLOCKS + 1):
        fd = os.open(BLOCK_DIR / f"{k}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            continue
        _block, _lock_fd = k, fd
        return k
    raise RuntimeError(f"all {BLOCKS} live-test port blocks in {BLOCK_DIR} are held by other "
                       "pytest processes")


def worker_ports(start: int, stop: int) -> range:
    """This process's copy of the fixed port range ``range(start, stop)``."""
    if not LOW <= start < stop <= HIGH:
        raise ValueError(f"port range {start}-{stop} is outside {LOW}-{HIGH}")
    off = STRIDE * port_block()
    return range(start - off, stop - off)


def describe(r: range) -> str:
    """``"47640-47659"`` for ``range(47640, 47660)`` (inclusive, for messages)."""
    return f"{r.start}-{r.stop - 1}"
