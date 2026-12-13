"""Worker processes for tests/test_result_store_sharing.py (#163).

Spawned, not forked or threaded, so that each reader and the writer hold their own Windows
file handles and Windows' sharing rules apply between them. Each worker reports through a
queue: ``("ok", ...)`` with its counts, or ``("error", repr)`` for the first exception.
"""

from __future__ import annotations

import hashlib
import random
import time
import traceback
from pathlib import Path
from typing import Any

REF = "stress"


def doc_for(version: int) -> dict[str, Any]:
    """The ref document of ``version``: its body is derived from the version, so a read that
    mixed two versions, or returned part of one, is detected (``check_doc``). About 8 KB, so a
    read is not a single tiny block."""
    digest = hashlib.sha256(str(version).encode()).hexdigest()
    return {"version": version, "body": [digest] * 128, "digest": digest}


def check_doc(doc: Any) -> int:
    """The version of ``doc``, or ``ValueError`` if it is not a complete :func:`doc_for`."""
    if not isinstance(doc, dict) or set(doc) != {"version", "body", "digest"}:
        raise ValueError(f"not a ref document: {str(doc)[:200]}")
    v = doc["version"]
    if not isinstance(v, int) or doc != doc_for(v):
        raise ValueError(f"ref document of version {v!r} is not complete")
    return v


def writer(root: str, ready: Any, start: Any, done: Any, out: Any, seconds: float,
           max_writes: int) -> None:
    """Replace the ref with versions 1, 2, ... until ``seconds`` pass or ``max_writes`` are
    written, then set ``done``."""
    from aeroforge.project import ResultStore

    try:
        store = ResultStore(Path(root))
        ready.release()
        start.wait(60)
        end = time.monotonic() + seconds
        n = 1
        while n < max_writes and time.monotonic() < end:
            n += 1
            store.set_ref(REF, doc_for(n))
        out.put(("ok", "writer", n))
    except BaseException:
        out.put(("error", "writer", traceback.format_exc()))
    finally:
        done.set()


def reader(root: str, ready: Any, start: Any, done: Any, out: Any) -> None:
    """Read the ref until ``done`` is set (and once more after it). Every read must return a
    complete document whose version is never older than the previous read's.

    Reads are spaced by a random pause of up to 2 ms. Back to back, several processes can
    keep the file open without a gap, and on Windows a rename onto an open file cannot happen
    until one comes (the writer then fails after its retry budget, as it should); real
    readers read a ref now and then, not continuously."""
    from aeroforge.project import ResultStore

    try:
        store = ResultStore(Path(root))
        ready.release()
        start.wait(60)
        last, reads, seen = 0, 0, set()
        while True:
            finished = done.is_set()
            v = check_doc(store.get_ref(REF))
            if v < last:
                raise ValueError(f"read version {v} after version {last}: a stale value")
            last = v
            reads += 1
            seen.add(v)
            if finished:
                break
            time.sleep(random.uniform(0.0, 0.002))
        out.put(("ok", "reader", reads, len(seen), last))
    except BaseException:
        out.put(("error", "reader", traceback.format_exc()))
