"""#58: crash recovery racing the end of a live scratch transaction (design §5.3, VC-12).

A scratch transaction (``Store.scratch``) is created under the store lock, but its owner
tears it down *without* the store lock, after releasing ``txn/<id>/.live``. Recovery in
another process (which runs under the store lock on every mutation) probes ``.live`` to tell
a live transaction from an abandoned one. Before the fix two interleavings went wrong:

* the owner removed the whole transaction between recovery's ``exists()`` check and its
  probe, whose ``open(…, "a+b")`` then raised a raw ``FileNotFoundError`` (``ENOENT``; seen
  twice in gates under load, #58);
* the owner had released ``.live`` but not yet removed the directory: recovery took the free
  lock for a dead owner and wrote a "rolled back scratch txn" record for a transaction that
  had finished normally (about 100 spurious records per 5 s of an 8-process stress run).

Both interleavings are reproduced deterministically here by running the owner's exit at the
exact point, in one thread; the stress test then runs real processes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

import aeroforge.components.store as store_mod
from aeroforge.components.errors import ComponentError
from aeroforge.components.store import Store


def _log(st: Store) -> list[dict]:
    p = st.p("log.jsonl")
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _recovery_records(st: Store) -> list[str]:
    return [e["detail"] for e in _log(st) if e.get("action") == "recovery"]


@pytest.fixture
def hooks(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict]:
    """Patch ``store._FileLock`` so a test can run code at a ``.live`` probe or release."""
    h: dict = {"probe": None, "released": None}
    real = store_mod._FileLock

    class Hooked(real):  # type: ignore[misc, valid-type]
        def __enter__(self):  # type: ignore[no-untyped-def]
            if self.path.name == ".live" and h["probe"] is not None:
                fn, h["probe"] = h["probe"], None
                fn()
            return super().__enter__()

        def __exit__(self, *exc: object) -> None:
            super().__exit__(*exc)
            if self.path.name == ".live" and h["released"] is not None:
                fn, h["released"] = h["released"], None
                fn()

    monkeypatch.setattr(store_mod, "_FileLock", Hooked)
    yield h


def test_owner_removing_its_txn_between_check_and_probe_is_not_an_error(
    tmp_path: Path, hooks: dict
) -> None:
    """Interleaving 1 (the ENOENT of #58): recovery saw ``.live``; the owner then finished
    and removed the transaction; recovery's probe must skip it, not raise or recreate it."""
    owner, other = Store(tmp_path / "s"), Store(tmp_path / "s")
    cm = owner.scratch("detect")
    work = cm.__enter__()
    txn = work.parent
    (work / "probe").write_text("x")
    # the owner's whole exit runs just before the other process probes .live
    hooks["probe"] = lambda: cm.__exit__(None, None, None)
    with other.locked():  # before the fix: FileNotFoundError ... txn/<id>/.live
        pass
    assert hooks["probe"] is None, "the probe point was not reached"
    assert not txn.exists()
    assert not list(other.p("txn").iterdir())
    assert _recovery_records(other) == []


def test_recovery_after_the_owner_released_live_writes_no_rollback_record(
    tmp_path: Path, hooks: dict
) -> None:
    """Interleaving 2: the owner released ``.live`` and has not removed the directory yet when
    recovery runs. The transaction finished normally: recovery removes what is left without
    recording a rollback, and the owner's own cleanup does not fail."""
    owner, other = Store(tmp_path / "s"), Store(tmp_path / "s")
    seen: list[list[str]] = []

    def recover_now() -> None:
        with other.locked():
            seen.append(_recovery_records(other))

    with owner.scratch("detect") as work:
        txn = work.parent
        hooks["released"] = recover_now
    assert seen == [[]], f"spurious recovery records: {seen}"
    assert not txn.exists()
    assert _recovery_records(other) == []


def test_abandoned_scratch_txn_is_still_rolled_back_and_recorded(tmp_path: Path) -> None:
    """The fix must not hide a real crash: a scratch transaction whose owner died while it
    was live (journal present, ``.live`` free) is deleted and the rollback recorded."""
    st = Store(tmp_path / "s")
    st.ensure()
    txn = st.begin({"op": "scratch", "kind": "detect", "pid": 1})
    (txn / ".live").touch()
    (txn / "work").mkdir()
    with st.locked():
        pass
    assert not txn.exists()
    assert _recovery_records(st) == [f"rolled back scratch txn {txn.name}"]


def test_live_scratch_txn_is_skipped_by_recovery(tmp_path: Path) -> None:
    owner, other = Store(tmp_path / "s"), Store(tmp_path / "s")
    with owner.scratch("detect") as work:
        (work / "f").write_text("x")
        with other.locked():
            pass
        assert (work / "f").read_text() == "x"
    assert not work.parent.exists() and _recovery_records(other) == []


def test_a_probe_that_fails_for_another_reason_is_a_component_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``.live`` that exists but cannot be opened is reported as a typed error, never a
    raw ``OSError`` and never treated as an abandoned transaction."""
    owner, other = Store(tmp_path / "s"), Store(tmp_path / "s")
    with owner.scratch("detect") as work:
        real_open = store_mod.os.open

        def eacces(path, flags, *a):  # type: ignore[no-untyped-def]
            if str(path).endswith(".live"):
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(path, flags, *a)

        monkeypatch.setattr(store_mod.os, "open", eacces)
        with pytest.raises(ComponentError, match="cannot probe"), other.locked():
            pass
        monkeypatch.undo()
        assert (work.parent / "journal.json").exists()


_WORKER = textwrap.dedent(r"""
    import json, sys, time
    from aeroforge.components.store import Store
    from aeroforge.components.errors import ComponentError
    root, seed, startup_s = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
    st = Store(root)
    time.sleep(startup_s)  # a stand-in for a slow start (tests only)
    from pathlib import Path
    Path(sys.argv[4]).touch()
    until = float(sys.stdin.readline())  # the common window, set once every worker is ready
    out = {"ok": 0, "other": []}
    i = seed
    while time.time() < until:
        i += 1
        try:
            if i % 2:
                with st.scratch("detect") as w:
                    (w / "f").write_text("x")
            else:
                with st.locked():
                    pass
            out["ok"] += 1
        except ComponentError:
            pass
        except Exception as e:
            out["other"].append(f"{type(e).__name__}: {e}")
    print(json.dumps(out))
""")


def _run_workers(root: Path, startup_s: float = 0.0, n: int = 8, window_s: float = 3.0) -> list[dict]:
    """Start ``n`` workers, wait until each has imported the store and opened it, then give all
    of them the same ``window_s`` window. The window starts after start-up (#236): started
    before it, 8 interpreters starting at once on a loaded Windows runner used up most of the
    3 s, and the operation count measured start-up speed instead of the store."""
    ready = [root.parent / f"ready-{i}" for i in range(n)]
    procs = []
    deadline = time.monotonic() + 120
    try:
        for i, marker in enumerate(ready):
            procs.append(subprocess.Popen(
                [sys.executable, "-c", _WORKER, str(root), str(i), str(startup_s), str(marker)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        while not all(marker.exists() for marker in ready):
            assert time.monotonic() < deadline, "store workers did not start in time"
            assert all(p.poll() is None for p in procs), "a store worker exited before readiness"
            time.sleep(0.01)
        until = time.time() + window_s
        for p in procs:
            assert p.stdin is not None
            p.stdin.write(f"{until!r}\n")
            p.stdin.flush()
        results = []
        for p in procs:
            out, err = p.communicate(timeout=max(0, deadline - time.monotonic()))
            assert p.returncode == 0, err[-800:]
            results.append(json.loads(out.strip().splitlines()[-1]))
        return results
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=10)
        for marker in ready:
            marker.unlink(missing_ok=True)


def test_concurrent_scratch_and_recovery_processes(tmp_path: Path) -> None:
    """8 processes alternate a scratch transaction and a locked recovery for 3 s. Before the
    fix: about 100 spurious rollback records per 5 s and, rarely, a raw ENOENT (#58)."""
    root = tmp_path / "s"
    Store(root).ensure()
    results = _run_workers(root)
    st = Store(root)
    assert sum(r["ok"] for r in results) > 50, results
    assert [o for r in results for o in r["other"]] == []
    assert _recovery_records(st) == []
    assert not list(st.p("txn").iterdir())


def test_the_operation_window_starts_after_a_slow_start(tmp_path: Path) -> None:
    """#236: each worker takes 3 s to start, as long as the whole window. Every worker still
    gets the full 3 s of operations, so the count measures the store, not start-up."""
    root = tmp_path / "s"
    Store(root).ensure()
    results = _run_workers(root, startup_s=3.0)
    assert all(r["ok"] > 0 for r in results), results
    assert sum(r["ok"] for r in results) > 50, results
    assert [o for r in results for o in r["other"]] == []
