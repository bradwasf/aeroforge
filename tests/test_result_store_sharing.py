"""#163: result-store refs read while another process replaces them.

On Windows a read that meets a concurrent ``os.replace`` of the same ref, or a replace that
meets a reader, fails with a sharing violation for as long as the other side's open lasts
(:mod:`aeroforge.project.fsutil` explains why). The result store now waits those conflicts
out on every read, replace and delete.

* The stress tests spawn one writer replacing a ref in a loop and several readers reading it,
  as separate processes so Windows' sharing rules apply between their handles. No reader may
  raise, every read must be a complete old or new document (never part of one, never a mix),
  and no read may be older than the previous one in the same reader. They run on every OS;
  the Windows runs are the ones that exercise the conflict (windows-tests.yml).
* The unit tests simulate the Windows errors (``PermissionError`` with ``winerror``) with the
  module flag ``aeroforge.project.fsutil._WINDOWS`` set, so they run on any OS: each result
  store path retries the conflict, and a conflict that outlasts the budget raises
  ``SharingTimeoutError``, never returns ``None``. The home lock's activity file
  (``<home>.lock.activity``: the holder's heartbeat replaces it while waiters read it) gets
  the same checks.
"""

from __future__ import annotations

import errno
import json
import multiprocessing
import os
import queue
import time
from pathlib import Path

import _shared_file_stress as S
import pytest

import aeroforge.project.fsutil as fsutil
from aeroforge.project import ResultStore
from aeroforge.project.fsutil import SharingTimeoutError


def _stress(root: Path, readers: int, seconds: float, max_writes: int) -> None:
    store = ResultStore(root)
    store.set_ref(S.REF, S.doc_for(1))
    ctx = multiprocessing.get_context("spawn")
    ready, start, done, out = ctx.Semaphore(0), ctx.Event(), ctx.Event(), ctx.Queue()
    procs = [ctx.Process(target=S.reader, args=(str(root), ready, start, done, out))
             for _ in range(readers)]
    procs.append(ctx.Process(target=S.writer, args=(str(root), ready, start, done, out,
                                                    seconds, max_writes)))
    for p in procs:
        p.start()
    results = []
    try:
        for _ in procs:  # every worker has imported the store before the clock starts
            assert ready.acquire(timeout=120), "a worker did not start"
        start.set()
        deadline = time.monotonic() + seconds + 120
        while len(results) < len(procs):
            try:
                results.append(out.get(timeout=max(0.1, deadline - time.monotonic())))
            except queue.Empty:
                break
    finally:
        start.set()
        done.set()
        for p in procs:
            p.join(30)
            if p.is_alive():
                p.kill()
                p.join(10)
    errors = [r[2] for r in results if r[0] == "error"]
    assert errors == [], "\n".join(errors)
    assert len(results) == len(procs), f"only {len(results)} of {len(procs)} workers reported"
    assert [p.exitcode for p in procs] == [0] * len(procs)
    (written,) = [r[2] for r in results if r[1] == "writer"]
    for _, _, reads, distinct, last in (r for r in results if r[1] == "reader"):
        assert reads > 0
        assert last == written  # the read after the writer finished sees its last version
        assert distinct >= 2  # it read while the writer was replacing the ref
    assert S.check_doc(store.get_ref(S.REF)) == written


def test_readers_never_fail_while_another_process_replaces_the_ref(tmp_path):
    _stress(tmp_path / "results", readers=3, seconds=1.5, max_writes=1_000_000)


@pytest.mark.slow
def test_readers_never_fail_while_another_process_replaces_the_ref_long(tmp_path):
    _stress(tmp_path / "results", readers=6, seconds=20.0, max_writes=1_000_000)


# --- simulated Windows conflicts --------------------------------------------------------------
def _winerr(code: int | None, name: str = "x.json") -> PermissionError:
    """The error Windows raises: with ``winerror`` from a Win32 call, or (``code`` None) a
    bare ``EACCES`` from the C runtime's ``open``, as the hosted runners showed (#163)."""
    e = PermissionError(errno.EACCES, "Access is denied", name)
    if code is not None:
        e.winerror = code  # type: ignore[attr-defined]  # what Windows sets on OSError
    return e


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fsutil, "_WINDOWS", True)


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Retries without real sleeping; a clock that advances by each requested sleep."""
    t = {"now": 0.0}
    sleeps: list[float] = []

    def sleep(d: float) -> None:
        sleeps.append(d)
        t["now"] += d

    monkeypatch.setattr(fsutil.time, "sleep", sleep)
    monkeypatch.setattr(fsutil.time, "monotonic", lambda: t["now"])
    return sleeps


def _fail_reads(monkeypatch, name: str, codes: list[int]) -> dict[str, int]:  # type: ignore[no-untyped-def]
    """``Path.read_bytes`` of a file called ``name`` raises the Windows errors ``codes`` first
    (a sharing conflict with a concurrent replace), then reads the file."""
    real, calls = Path.read_bytes, {"n": 0}

    def rb(self: Path) -> bytes:
        if self.name == name and codes:
            calls["n"] += 1
            raise _winerr(codes.pop(0), name)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", rb)
    return calls


@pytest.mark.parametrize("code", [5, 32, 33, None])
def test_get_ref_waits_out_a_sharing_conflict(tmp_path, monkeypatch, windows, no_sleep, code):
    store = ResultStore(tmp_path)
    store.set_ref("r", {"v": 1})
    calls = _fail_reads(monkeypatch, "r.json", [code] * 3)
    assert store.get_ref("r") == {"v": 1}
    assert calls["n"] == 3 and no_sleep == [0.001, 0.002, 0.004]


def test_get_ref_raises_when_the_conflict_outlasts_the_budget(tmp_path, monkeypatch, windows,
                                                               no_sleep):
    store = ResultStore(tmp_path)
    store.set_ref("r", {"v": 1})
    _fail_reads(monkeypatch, "r.json", [32] * 100_000)
    with pytest.raises(SharingTimeoutError) as ei:
        store.get_ref("r")  # never None: a ref that cannot be read is not a missing ref
    e = ei.value
    assert isinstance(e, PermissionError) and e.errno == errno.EACCES
    assert e.winerror == 32 and e.filename == "r.json"  # type: ignore[attr-defined]
    assert isinstance(e.__cause__, PermissionError)
    assert "still in use by another process after 2 s" in str(e)
    assert fsutil.SHARING_RETRY_S <= sum(no_sleep) <= fsutil.SHARING_RETRY_S + 0.05


def test_get_and_get_failure_wait_out_a_sharing_conflict(tmp_path, monkeypatch, windows,
                                                          no_sleep):
    store = ResultStore(tmp_path)
    key = "ab" * 32
    store.put(key, {"key": key, "x": 1.0})
    store.put_failure(key, {"key": key, "error": "boom"})
    calls = _fail_reads(monkeypatch, f"{key}.json", [5, None, 5, 32])
    assert store.get(key) == {"key": key, "x": 1.0}
    assert store.get_failure(key) == {"key": key, "error": "boom"}
    assert calls["n"] == 4


def test_a_missing_ref_is_none_and_not_retried(tmp_path, windows, no_sleep):
    assert ResultStore(tmp_path).get_ref("absent") is None
    assert no_sleep == []


def test_set_ref_waits_out_a_reader_holding_the_ref(tmp_path, monkeypatch, windows, no_sleep):
    store = ResultStore(tmp_path)
    store.set_ref("r", {"v": 1})
    real, calls = os.replace, {"n": 0}

    def rp(src, dst, *a, **k):  # type: ignore[no-untyped-def]
        if Path(dst).name == "r.json" and calls["n"] < 3:
            calls["n"] += 1
            raise _winerr(32, "r.json")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(fsutil.os, "replace", rp)
    store.set_ref("r", {"v": 2})
    monkeypatch.undo()
    assert calls["n"] == 3 and store.get_ref("r") == {"v": 2}
    assert [p.name for p in (tmp_path / "refs").iterdir()] == ["r.json"]  # no temporary left


def test_delete_ref_waits_out_a_reader_holding_the_ref(tmp_path, monkeypatch, windows, no_sleep):
    store = ResultStore(tmp_path)
    store.set_ref("r", {"v": 1})
    real, calls = Path.unlink, {"n": 0}

    def ul(self: Path, missing_ok: bool = False) -> None:
        if self.name == "r.json" and calls["n"] < 2:
            calls["n"] += 1
            raise _winerr(32, "r.json")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", ul)
    store.delete_ref("r")
    store.delete_ref("r")  # already gone: no error
    assert calls["n"] == 2 and store.get_ref("r") is None


def test_nothing_is_retried_on_posix(tmp_path, monkeypatch, no_sleep):
    monkeypatch.setattr(fsutil, "_WINDOWS", False)
    store = ResultStore(tmp_path)
    store.set_ref("r", {"v": 1})
    _fail_reads(monkeypatch, "r.json", [32])
    with pytest.raises(PermissionError) as ei:
        store.get_ref("r")
    assert not isinstance(ei.value, SharingTimeoutError) and no_sleep == []


# --- the home lock's activity file: the same pattern ------------------------------------------
def test_a_waiter_reads_an_activity_file_being_replaced(tmp_path, monkeypatch, windows,
                                                        no_sleep):
    """The waiter's ``os.open`` of ``<home>.lock.activity`` meets the holder's rename: the
    C runtime reports ``[Errno 13]`` without ``winerror``; the read is retried and returns the
    whole report, not "no report"."""
    from aeroforge.service import home_lock as hl

    act = tmp_path / "home.lock.activity"
    a = hl.Activity(act, "restore", 60.0)
    a.beat()  # no progress yet: nothing written
    a.update("restoring backup", 1, 2)
    a.beat()
    real, calls = os.open, {"n": 0}

    def op(path, flags, *args):  # type: ignore[no-untyped-def]
        if Path(path).name == act.name and calls["n"] < 3:
            calls["n"] += 1
            raise _winerr(None, act.name)
        return real(path, flags, *args)

    monkeypatch.setattr(hl.os, "open", op)
    got = hl._read_activity(act)
    monkeypatch.undo()
    assert calls["n"] == 3 and got is not None
    assert json.loads(got[0])["done"] == 1


def test_the_heartbeat_and_cleanup_wait_out_a_waiter_holding_the_file(tmp_path, monkeypatch,
                                                                      windows, no_sleep):
    from aeroforge.service import home_lock as hl

    act = tmp_path / "home.lock.activity"
    a = hl.Activity(act, "restore", 60.0)
    a.update("restoring backup", 1, 2)
    real_rp, real_ul, n = os.replace, Path.unlink, {"replace": 0, "unlink": 0}

    def rp(src, dst, *args, **kw):  # type: ignore[no-untyped-def]
        if Path(dst).name == act.name and n["replace"] < 3:
            n["replace"] += 1
            raise _winerr(5, act.name)
        return real_rp(src, dst, *args, **kw)

    def ul(self: Path, missing_ok: bool = False) -> None:
        if self.name == act.name and n["unlink"] < 3:
            n["unlink"] += 1
            raise _winerr(32, act.name)
        real_ul(self, missing_ok=missing_ok)

    monkeypatch.setattr(fsutil.os, "replace", rp)
    monkeypatch.setattr(Path, "unlink", ul)
    a.beat()
    assert json.loads(act.read_bytes())["done"] == 1  # written despite three conflicts
    a.stop()
    assert not act.exists()
    act.write_text("{}")  # a killed holder's leftover
    n["unlink"] = 0
    hl._remove_leftovers(act)
    assert not act.exists() and n == {"replace": 3, "unlink": 3}
