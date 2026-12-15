"""Fix round 5 (DV-26, DV-28, DV-31, DV-34): the home lock, the reaper and the ready line.

The verifier's reproducers are in ``tests/verify_desktop_r4.py``; these are the implementer's
unit-level tests of the same properties.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from aeroforge.server import cli
from aeroforge.service import home_lock
from aeroforge.service.home_lock import HomeInUseError, HomeLock, HomeLockUnavailable, lock_path

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX locks and the reaper")


def test_a_second_holder_is_refused_and_the_lock_ends_with_its_holder(tmp_path):
    home = tmp_path / "home"
    a = HomeLock.acquire(home)
    with pytest.raises(HomeInUseError):
        HomeLock.acquire(home)
    a.release()
    HomeLock.acquire(home).release()


@posix
def test_dv34_a_deleted_lock_file_never_lets_a_second_holder_in(tmp_path):
    home = tmp_path / "home"
    a = HomeLock.acquire(home)
    try:
        lock_path(home).unlink()
        with pytest.raises(HomeInUseError):
            HomeLock.acquire(home)  # a new lock file, but the home directory stays locked
    finally:
        a.release()


@posix
def test_dv26_a_home_whose_parent_is_not_writable_is_still_locked(tmp_path):
    parent = tmp_path / "ro"
    (parent / "home").mkdir(parents=True)
    parent.chmod(0o555)
    try:
        a = HomeLock.acquire(parent / "home")
        try:
            assert a.problems and "cannot open the lock file" in a.problems[0]
            with pytest.raises(HomeInUseError):
                HomeLock.acquire(parent / "home")
        finally:
            a.release()
    finally:
        parent.chmod(0o755)


@posix
def test_dv26_a_lock_file_that_is_a_symlink_is_never_followed(tmp_path):
    home = tmp_path / "home"
    target = tmp_path / "elsewhere"
    os.symlink(target, lock_path(home))
    a = HomeLock.acquire(home)
    try:
        assert not target.exists()
        assert a.problems
        with pytest.raises(HomeInUseError):
            HomeLock.acquire(home)
    finally:
        a.release()


@pytest.mark.parametrize("err", [errno.ENOTSUP, errno.ENOLCK])
def test_dv26_no_lock_support_is_a_typed_error(tmp_path, monkeypatch, err):
    def unsupported(fd):
        raise OSError(err, os.strerror(err))

    monkeypatch.setattr(home_lock, "_try_lock", unsupported)
    with pytest.raises(HomeLockUnavailable) as e:
        HomeLock.acquire(tmp_path / "home")
    assert e.value.errno == errno.ENOLCK and "does not support locks" in e.value.strerror


def test_dv31_the_ready_line_names_the_process_and_its_token():
    line = cli.ready_line("tok-0123456789")
    m = re.fullmatch(r"aeroforge-server: ready pid=(\d+) token-sha256=([0-9a-f]{16})", line)
    assert m and int(m[1]) == os.getpid()
    assert m[2] == hashlib.sha256(b"tok-0123456789").hexdigest()[:16]
    # the same vector is pinned on the shell side (service.rs
    # `ready_lines_are_parsed_strictly_and_match_the_python_digest`)
    rs = (Path(__file__).parents[1] / "desktop/src-tauri/src/service.rs").read_text()
    assert f'token_digest("tok-0123456789"), "{m[2]}"' in rs


_GIL_HOLDER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.server.parent_watch import start_reaper
    r = start_reaper(float(sys.argv[1]))
    print(r.pid, flush=True)
    if sys.argv[2] == "hold":
        sum(range(10**13))  # one C call that never releases the GIL
    else:
        time.sleep(float(sys.argv[2]))
""")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return bool(st.strip()) and not st.strip().startswith("Z")


def _wait_gone(pid: int, timeout: float) -> float | None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if not _alive(pid):
            return time.monotonic() - t0
        time.sleep(0.05)
    return None


@posix
def test_dv28_the_reaper_ends_a_gil_holding_orphan_within_its_bound(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", _GIL_HOLDER, "1.5", "hold"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        reaper = int(p.stdout.readline())
        time.sleep(0.5)
        assert p.poll() is None and _alive(reaper)
        p.stdin.close()  # the shell is gone
        took = _wait_gone(p.pid, 10)
        assert took is not None and 1.5 <= took + 0.1 < 5, took
        assert p.wait(5) == -9
        assert _wait_gone(reaper, 5) is not None
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


@posix
def test_dv28_the_reaper_ends_with_its_service_and_never_kills_a_healthy_one(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", _GIL_HOLDER, "1.0", "0.5"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    reaper = int(p.stdout.readline())
    assert p.wait(10) == 0  # exits on its own: not killed
    assert _wait_gone(reaper, 5) is not None  # and the reaper ends with it
    p.stdin.close()


@posix
def test_dv28_the_reaper_is_not_a_service_process():
    """The lifecycle stages count service processes by `aeroforge.server.cli` in their
    command line; the reaper's never contains it."""
    from aeroforge.server import parent_watch

    assert "aeroforge.server.cli" not in parent_watch._REAPER
    assert cli.REAPER_BOUND_S == cli.SHUTDOWN_GRACE_S + 1.5


@posix
@pytest.mark.parametrize("prior", ["contended", "replaced"])
def test_directory_error_cannot_bypass_a_contender_or_replaced_file(tmp_path, monkeypatch, prior):
    """A fallback requires an uncontested home and the original locked file."""
    home = tmp_path / "home"
    real = home_lock._try_lock
    attempts = 0

    def delayed_error(fd):
        nonlocal attempts
        attempts += 1
        if attempts == 1:  # lock file
            return real(fd)
        if prior == "contended" and attempts == 2:
            return False
        if prior == "replaced":
            lock_path(home).unlink()
            lock_path(home).touch()
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    with monkeypatch.context() as patch:
        patch.setattr(home_lock, "_try_lock", delayed_error)
        with pytest.raises(OSError) as error:
            HomeLock.acquire(home, wait_s=10, poll_s=0)
        assert error.value.errno == errno.EIO
    # The failed operation also has to release its own file lock.
    HomeLock.acquire(home).release()
