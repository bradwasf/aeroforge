"""Child process for ``verify_web_store_merge.py`` (PR #28 store reconciliation).

Usage: ``python tests/_verify_web_store_child.py <json args>``. Modes:

* ``commit``: ``n`` commits (alternating models). The store's file primitives
  (``atomic_write``, ``append_line``, ``write_once`` as the store module calls them) are
  counted; at op number ``kill_at`` the process kills itself with SIGKILL *after* the op
  completes, or, with ``torn`` and an ``append_line`` op, after writing only the first half of
  the line. A real ``kill -9``: no ``finally``, no flush, the flock dies with the process.
* ``reader``: until ``stop`` exists, repeatedly (fresh ``Project`` each time) take the
  lock-free snapshot and the full ``_verified_state`` and append ``L|V <n> <tip>`` lines to
  ``out`` (``L -`` when the lock-free path declined).
* ``interleave``: one lock-free snapshot, but at read number ``at`` of ``_read_log_file``
  (1 = after ``log.jsonl`` was read, 2 = after ``log.head`` was read) a ``commit`` child with
  ``kill_at``/``torn`` runs to completion (or its SIGKILL) first. Prints JSON.
* ``snapshot``: print the lock-free snapshot as JSON.
* ``open_recover``: ``Project.open`` then ``recover_log()``; prints JSON of what it wrote.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import aeroforge.project.store as store_mod
from aeroforge.project import Project
from aeroforge.testing import example_aircraft_dict


def _model(i: int) -> dict:
    d = example_aircraft_dict()
    d["meta"]["name"] = f"m{i}"
    return d


def _kill_self() -> None:
    """A real ``kill -9`` of this process. Windows has no SIGKILL: ``os.kill`` there is
    ``TerminateProcess(handle, 9)``, as abrupt (no ``finally``, no flush), exit status 9."""
    os.kill(os.getpid(), getattr(signal, "SIGKILL", 9))


def _arm(kill_at: int | None, torn: bool) -> None:
    count = [0]

    def wrap(name: str, fn):
        def inner(path, data, *a, **k):
            count[0] += 1
            if kill_at is not None and count[0] == kill_at and torn and name == "append_line":
                raw = (data + "\n").encode("utf-8")
                fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT  # binary: no CRLF on Windows
                             | getattr(os, "O_BINARY", 0), 0o644)
                os.write(fd, raw[: len(raw) // 2])
                os.fsync(fd)
                os.close(fd)
                _kill_self()
            out = fn(path, data, *a, **k)
            if kill_at is not None and count[0] == kill_at:
                _kill_self()
            return out

        return inner

    for name in ("atomic_write", "append_line", "write_once"):
        setattr(store_mod, name, wrap(name, getattr(store_mod, name)))


def _snap(p: Project) -> dict | None:
    st = p._consistent_snapshot()
    if st is None:
        return None
    return {"hashes": st.hashes, "head": st.head, "announced": st.announced}


def main() -> None:
    a = json.loads(sys.argv[1])
    root = Path(a["root"])
    mode = a["mode"]
    if mode == "commit":
        _arm(a.get("kill_at"), bool(a.get("torn")))
        p = Project(root)
        base = a.get("base", 0)
        for i in range(a["n"]):
            p.commit(_model(base + i), author="w", author_kind="human", message=f"c{base + i}")
        return
    if mode == "reader":
        out = open(a["out"], "a", encoding="utf-8")
        stop = Path(a["stop"])
        while not stop.exists():
            p = Project(root)
            s = _snap(p)
            if s is None:
                out.write("L -\n")
            else:
                h = s["hashes"]
                out.write(f"L {len(h)} {h[-1] if h else '-'}\n")
            try:
                st = p._verified_state()
                out.write(f"V {len(st.hashes)} {st.hashes[-1] if st.hashes else '-'}\n")
            except Exception as e:
                out.write(f"E {type(e).__name__}\n")
            out.flush()
        out.close()
        return
    if mode == "interleave":
        orig = store_mod._read_log_file
        calls = [0]

        def patched(path):
            data = orig(path)
            calls[0] += 1
            if calls[0] == a["at"]:
                child = {"mode": "commit", "root": str(root), "n": a.get("n", 1),
                         "kill_at": a.get("kill_at"), "torn": a.get("torn", False),
                         "base": a.get("base", 100)}
                subprocess.run([sys.executable, __file__, json.dumps(child)], check=False)
            return data

        store_mod._read_log_file = patched
        print(json.dumps({"snap": _snap(Project(root))}))
        return
    if mode == "snapshot":
        print(json.dumps({"snap": _snap(Project(root))}))
        return
    if mode == "open_recover":
        p = Project.open(root)
        rec = p.recover_log()
        print(json.dumps({"after_open": rec, "n": p.verify_log()}))
        return
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
