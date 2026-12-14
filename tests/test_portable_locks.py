"""Portable file locks (issue #25): ``aeroforge.portable.locks`` and its three call sites.

The POSIX branch runs for real. The Windows branch (``msvcrt.locking`` on byte 0) is run
through a POSIX stand-in with the documented ``msvcrt`` semantics (lock ``n`` bytes from the
current offset; ``LK_NBLCK`` fails at once with ``EACCES``; ``LK_LOCK`` gives up with
``EDEADLOCK`` after its retries). On Windows the real branch is tested by
``tests/test_windows_only.py``.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import textwrap
import time

import pytest

from aeroforge.portable import locks

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX stand-in for msvcrt")

HOLDER = textwrap.dedent("""
    import fcntl, os, sys, time
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)
    if sys.argv[2] == "flock":
        fcntl.flock(fd, fcntl.LOCK_EX)
    else:  # what msvcrt.locking does underneath: a byte-range lock on byte 0
        fcntl.lockf(fd, fcntl.LOCK_EX, 1, 0, os.SEEK_SET)
    open(sys.argv[3], "w").close()
    time.sleep(float(sys.argv[4]))
""")


def _hold(path, mode, ready, seconds=30.0):
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(path), mode, str(ready), str(seconds)])
    deadline = time.monotonic() + 30
    while not ready.exists():
        assert time.monotonic() < deadline and p.poll() is None
        time.sleep(0.02)
    return p


class StandInMsvcrt:
    """``msvcrt.locking`` semantics on POSIX (``lockf`` byte ranges, per process)."""

    LK_UNLCK, LK_LOCK, LK_NBLCK = 0, 1, 2

    def __init__(self, lk_lock_tries: int = 3, held_errno: int = errno.EACCES):
        self.calls: list[tuple[int, int, int]] = []
        self.tries, self.held_errno = lk_lock_tries, held_errno

    def locking(self, fd, mode, n):
        import fcntl

        pos = os.lseek(fd, 0, os.SEEK_CUR)
        self.calls.append((mode, pos, n))
        if mode == self.LK_UNLCK:
            fcntl.lockf(fd, fcntl.LOCK_UN, n, pos, os.SEEK_SET)
            return
        for _ in range(self.tries if mode == self.LK_LOCK else 1):
            try:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, n, pos, os.SEEK_SET)
                return
            except OSError:
                if mode == self.LK_LOCK:
                    time.sleep(0.05)
        raise OSError(36 if mode == self.LK_LOCK else self.held_errno, "locked")


@posix_only
def test_default_backend_is_flock_on_posix():
    f, w = locks.backends()
    assert f is not None and w is None and locks.cross_process()


@posix_only
def test_flock_try_lock_sees_another_process_and_release(tmp_path):
    path, ready = tmp_path / "x.lock", tmp_path / "ready"
    holder = _hold(path, "flock", ready, seconds=1.0)
    fd = os.open(path, os.O_RDWR)
    try:
        assert locks.try_lock(fd) is False
        holder.wait(30)
        assert locks.try_lock(fd) is True
        locks.unlock(fd)
    finally:
        os.close(fd)
        holder.kill()


@posix_only
def test_flock_unsupported_is_an_oserror_not_held(tmp_path):
    class NoLocks:
        LOCK_EX, LOCK_NB, LOCK_UN = 2, 4, 8

        @staticmethod
        def flock(fd, op):
            raise OSError(errno.ENOLCK, "no locks")

    fd = os.open(tmp_path / "x", os.O_RDWR | os.O_CREAT)
    try:
        with pytest.raises(OSError) as e:
            locks.try_lock(fd, flock=NoLocks, wlock=None)
        assert e.value.errno == errno.ENOLCK
    finally:
        os.close(fd)


@posix_only
@pytest.mark.parametrize("held_errno", [errno.EACCES, 36])
def test_windows_branch_locks_byte_0_and_reports_held(tmp_path, held_errno):
    path, ready = tmp_path / "x.lock", tmp_path / "ready"
    m = StandInMsvcrt(held_errno=held_errno)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        os.write(fd, b"12345")  # offset now 5: the lock must still go on byte 0
        assert locks.try_lock(fd, flock=None, wlock=m) is True
        assert m.calls[-1] == (m.LK_NBLCK, 0, 1)
        locks.unlock(fd, flock=None, wlock=m)
        assert m.calls[-1] == (m.LK_UNLCK, 0, 1)
        holder = _hold(path, "byte0", ready, seconds=1.5)
        try:
            assert locks.try_lock(fd, flock=None, wlock=m) is False
            # blocking lock: LK_LOCK gives up with EDEADLOCK, lock() keeps waiting
            t0 = time.monotonic()
            locks.lock(fd, flock=None, wlock=m)
            assert time.monotonic() - t0 > 0.3
            assert sum(1 for c in m.calls if c[0] == m.LK_LOCK) >= 2
            assert all(c[1] == 0 for c in m.calls)
            locks.unlock(fd, flock=None, wlock=m)
        finally:
            holder.kill()
            holder.wait()
    finally:
        os.close(fd)


@posix_only
def test_windows_branch_other_errors_propagate(tmp_path):
    class Broken(StandInMsvcrt):
        def locking(self, fd, mode, n):
            raise OSError(errno.EBADF, "bad")

    fd = os.open(tmp_path / "x", os.O_RDWR | os.O_CREAT)
    try:
        with pytest.raises(OSError) as e:
            locks.try_lock(fd, flock=None, wlock=Broken())
        assert e.value.errno == errno.EBADF
        with pytest.raises(OSError):
            locks.lock(fd, flock=None, wlock=Broken())
    finally:
        os.close(fd)


def test_no_backend_is_refused(tmp_path):
    fd = os.open(tmp_path / "x", os.O_RDWR | os.O_CREAT)
    try:
        assert not locks.cross_process(None, None)
        with pytest.raises(RuntimeError):
            locks.try_lock(fd, flock=None, wlock=None)
        with pytest.raises(RuntimeError):
            locks.lock(fd, flock=None, wlock=None)
    finally:
        os.close(fd)


# --- every call site goes through the portable module ------------------------------------
def test_call_sites_use_the_portable_module(tmp_path, monkeypatch):
    from aeroforge.components.store import _FileLock
    from aeroforge.project.fsutil import ProjectLock
    from aeroforge.service.home_lock import HomeLock

    seen: list[str] = []
    real_try, real_lock, real_unlock = locks.try_lock, locks.lock, locks.unlock

    def spy(name, fn):
        def f(*a, **k):
            seen.append(name)
            return fn(*a, **k)
        return f

    monkeypatch.setattr(locks, "try_lock", spy("try_lock", real_try))
    monkeypatch.setattr(locks, "lock", spy("lock", real_lock))
    monkeypatch.setattr(locks, "unlock", spy("unlock", real_unlock))

    with ProjectLock(tmp_path)():
        pass
    assert seen == ["lock", "unlock"]
    seen.clear()
    h = HomeLock.acquire(tmp_path / "home")
    h.release()
    assert seen and set(seen) == {"try_lock"}
    seen.clear()
    with _FileLock(tmp_path / "store.lock", timeout_s=5):
        pass
    assert seen == ["try_lock", "unlock"]


def test_no_direct_flock_or_msvcrt_calls_outside_the_portable_module():
    """Only ``aeroforge.portable`` calls ``flock``/``msvcrt.locking``/``setrlimit``."""
    from pathlib import Path

    import aeroforge

    root = Path(aeroforge.__file__).parent
    offenders = []
    for f in root.rglob("*.py"):
        if "portable" in f.relative_to(root).parts:
            continue
        text = f.read_text(encoding="utf-8")
        for needle in (".flock(", ".locking(", "setrlimit("):
            if needle in text:
                offenders.append((str(f.relative_to(root)), needle))
    assert offenders == []
