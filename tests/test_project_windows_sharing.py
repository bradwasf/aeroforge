"""#59 F1: Windows sharing conflicts between lock-free readers and ``os.replace``.

These are unit tests of the retry logic: the module flag ``fsutil._WINDOWS`` is set and the
Windows errors are simulated (``PermissionError`` with the ``winerror`` attribute Windows sets),
so they run on any OS. That real Windows raises these codes and the retry waits them out is
shown on Windows by ``test_replace_waits_for_a_reader_to_close_the_file``
(``tests/test_windows_only.py``) and ``tests/test_result_store_sharing.py``, in the gates of
``scripts/windows/run_tests.ps1``.

The conflict (reasoned in validation/reports/web-store-merge-verification.md F1): readers hold
``log.head``/``log.jsonl``/``project.json`` open without ``FILE_SHARE_DELETE`` (Python's
default), so a writer's ``os.replace`` of that file fails with ERROR_SHARING_VIOLATION (32) or
ERROR_ACCESS_DENIED (5) for as long as the read lasts; a reader opening a file a replace has
just made delete-pending gets ERROR_ACCESS_DENIED. Both sides now retry those errors for a
bounded time; NTFS replaces names atomically, so a reader never sees a torn or missing file.
"""

from __future__ import annotations

import errno
import os
import threading
from pathlib import Path

import pytest

import aeroforge.project.fsutil as fsutil
from aeroforge.project import Project


def _winerr(code: int) -> PermissionError:
    e = PermissionError(errno.EACCES, "Access is denied")
    e.winerror = code  # type: ignore[attr-defined]  # what Windows sets on OSError
    return e


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, d: float) -> None:
        self.sleeps.append(d)
        self.t += d


def _flaky(errors: list[BaseException], result: object = "ok"):  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    def fn() -> object:
        calls["n"] += 1
        if errors:
            raise errors.pop(0)
        return result

    return fn, calls


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fsutil, "_WINDOWS", True)


@pytest.mark.parametrize("code", [5, 32, 33])
def test_a_sharing_conflict_is_retried_until_it_clears(windows, code):
    fn, calls = _flaky([_winerr(code)] * 3)
    clk = _Clock()
    assert fsutil.retry_sharing(fn, sleep=clk.sleep, clock=clk) == "ok"
    assert calls["n"] == 4
    assert clk.sleeps == [0.001, 0.002, 0.004]  # exponential back-off from 1 ms


def test_the_back_off_is_capped_and_the_retry_bounded(windows):
    fn, _calls = _flaky([_winerr(32)] * 10_000)
    clk = _Clock()
    with pytest.raises(fsutil.SharingTimeoutError) as ei:
        fsutil.retry_sharing(fn, sleep=clk.sleep, clock=clk)
    assert isinstance(ei.value, PermissionError)  # still handled as a refused access
    assert ei.value.winerror == 32  # type: ignore[attr-defined]  # the last error's code
    assert ei.value.__cause__.winerror == 32  # type: ignore[union-attr]
    assert max(clk.sleeps) == 0.05
    # gave up at the deadline: total sleep within one back-off step of SHARING_RETRY_S
    assert fsutil.SHARING_RETRY_S <= sum(clk.sleeps) <= fsutil.SHARING_RETRY_S + 0.05


@pytest.mark.parametrize("err", [
    PermissionError(errno.EPERM, "not permitted"),  # not EACCES, no winerror
    FileNotFoundError(errno.ENOENT, "missing"),
    OSError(errno.ENOSPC, "full"),
])
def test_other_errors_are_raised_at_once(windows, err):
    fn, calls = _flaky([err])
    clk = _Clock()
    with pytest.raises(type(err)):
        fsutil.retry_sharing(fn, sleep=clk.sleep, clock=clk)
    assert calls["n"] == 1 and clk.sleeps == []


def test_an_eacces_from_the_c_runtime_open_is_a_sharing_conflict(windows):
    """``open``/``os.open`` on Windows report a sharing violation or a delete-pending file as
    ``[Errno 13]`` with no ``winerror`` (the C runtime keeps only the errno; seen on the hosted
    runners, #163), so that form is retried too."""
    fn, calls = _flaky([PermissionError(errno.EACCES, "Permission denied")] * 2)
    clk = _Clock()
    assert fsutil.retry_sharing(fn, sleep=clk.sleep, clock=clk) == "ok"
    assert calls["n"] == 3


def test_a_winerror_that_is_not_a_sharing_conflict_is_raised_at_once(windows):
    fn, calls = _flaky([_winerr(2)])  # ERROR_FILE_NOT_FOUND
    with pytest.raises(PermissionError):
        fsutil.retry_sharing(fn, sleep=lambda d: None)
    assert calls["n"] == 1


def test_nothing_is_retried_on_posix(monkeypatch):
    monkeypatch.setattr(fsutil, "_WINDOWS", False)
    fn, calls = _flaky([_winerr(32)])
    with pytest.raises(PermissionError):
        fsutil.retry_sharing(fn, sleep=lambda d: None)
    assert calls["n"] == 1


def _replace_conflicts(monkeypatch, n: int, name: str):  # type: ignore[no-untyped-def]
    """os.replace onto ``name`` fails ``n`` times as Windows does while a reader holds it."""
    real, calls = os.replace, {"n": 0}

    def rp(src, dst, *a, **k):  # type: ignore[no-untyped-def]
        if Path(dst).name == name and calls["n"] < n:
            calls["n"] += 1
            raise _winerr(32)
        return real(src, dst, *a, **k)

    monkeypatch.setattr(fsutil.os, "replace", rp)
    return calls


@pytest.mark.parametrize("name", ["log.head", "project.json", "graph.json"])
def test_a_write_succeeds_while_a_reader_briefly_holds_its_file(tmp_path, monkeypatch, windows,
                                                                 name):
    """F1's failure: before the fix the first conflict on log.head refused the write (409,
    nothing changed) and one on project.json left a head move for recovery. Now the replace
    waits the conflict out and the write completes normally."""
    p = Project.create(tmp_path / "p", "W")
    p.write_logged({p.root / "graph.json": b"{}"}, "graph_changed")
    calls = _replace_conflicts(monkeypatch, 3, name)
    from aeroforge.testing import example_aircraft_dict
    if name == "graph.json":
        p.write_logged({p.root / "graph.json": b'{"v":2}'}, "graph_changed")
    else:
        p.commit(example_aircraft_dict(), author="a", author_kind="human", message="m")
    monkeypatch.undo()
    assert calls["n"] == 3
    q = Project.open(p.root)
    assert q.log_integrity() is None and q.recover_log() == []
    if name == "graph.json":
        assert (p.root / "graph.json").read_bytes() == b'{"v":2}'
    else:
        assert q.head is not None


def test_a_reader_opening_a_delete_pending_file_retries(tmp_path, monkeypatch, windows):
    """The reader's side: opening log.head (via open_regular) or project.json (read_shared)
    while a replace makes the old file delete-pending gives ERROR_ACCESS_DENIED; the read is
    retried and returns a whole file, never an error or a partial read."""
    p = Project.create(tmp_path / "p", "W")
    p.log_event("e", actor="a")
    real_open, opened = os.open, {"n": 0}

    def op(path, flags, *a):  # type: ignore[no-untyped-def]
        if Path(path).name == "log.head" and opened["n"] < 2:
            opened["n"] += 1
            raise _winerr(5)
        return real_open(path, flags, *a)

    monkeypatch.setattr(fsutil.os, "open", op)
    real_rb, reads = Path.read_bytes, {"n": 0}

    def rb(self):  # type: ignore[no-untyped-def]
        if self.name == "project.json" and reads["n"] < 2:
            reads["n"] += 1
            raise _winerr(5)
        return real_rb(self)

    monkeypatch.setattr(Path, "read_bytes", rb)
    q = Project(p.root)
    assert q.log_integrity() is None and q.name == "W"
    assert opened["n"] == 2 and reads["n"] == 2


def test_concurrent_lock_free_readers_and_writers_on_posix(tmp_path):
    """The lock-free read path under real concurrency (POSIX semantics; the Windows variant is
    for the VM run): readers verifying the log while a writer rewrites graph.json and log.head
    never see an error or a non-intact log."""
    p = Project.create(tmp_path / "p", "W")
    stop, errors = threading.Event(), []

    def read() -> None:
        q = Project(p.root)
        while not stop.is_set():
            try:
                if q.log_integrity() is not None:
                    errors.append("not intact")
            except Exception as e:
                errors.append(repr(e))

    readers = [threading.Thread(target=read) for _ in range(3)]
    for t in readers:
        t.start()
    try:
        for i in range(150):
            p.write_logged({p.root / "graph.json": f'{{"i":{i}}}'.encode()}, "graph_changed")
    finally:
        stop.set()
        for t in readers:
            t.join()
    assert errors == []

