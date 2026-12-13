"""Issue #152: a waiter for the home lock waits for a holder that is alive and making progress
(a restore, a migration), not only a fixed 20 s; it gives up when the holder's heartbeat goes
stale, when the holder dies (the OS frees the lock), or at a ceiling.

The intervals are injected small (heartbeat 0.1 s, stale window 0.6-1 s, wait 0.2-0.5 s
standing in for the product's 2 s, 6 s and 20 s) so the tests stay fast; one slow test uses
the product's defaults.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from aeroforge.portable.procs import process_alive, process_start_time
from aeroforge.project import datastore as d
from aeroforge.service import home_lock as hl
from aeroforge.service.home_lock import HomeInUseError, HomeLock, activity_path

#: a datastore CLI with injected intervals: argv = heartbeat, stale window, lock wait,
#: delay per restored file, then the datastore arguments
DATASTORE = """
import sys, time
from aeroforge.project import datastore as d
from aeroforge.service import home_lock as hl
hl.HEARTBEAT_S, hl.HEARTBEAT_STALE_S = float(sys.argv[1]), float(sys.argv[2])
d.HOME_LOCK_WAIT_S = float(sys.argv[3])
delay = float(sys.argv[4])
if delay:
    write = d.atomic_write
    def slow(path, data):
        time.sleep(delay)
        write(path, data)
    d.atomic_write = slow
sys.exit(d.main(sys.argv[5:]))
"""

#: holds the lock and heartbeats "restoring backup: 3 of 10 files" until the trigger file
#: appears; then stops heartbeating but stays alive with the lock (a hung holder)
HOLDER = """
import os, sys, time
from aeroforge.service.home_lock import HomeLock
home, interval, trigger = sys.argv[1], float(sys.argv[2]), sys.argv[3]
lock = HomeLock.acquire(home)
with lock.activity("restore", interval_s=interval) as act:
    act.update("restoring backup", 3, 10)
    print("held", flush=True)
    while not os.path.exists(trigger):
        time.sleep(0.01)
    act._stop.set()
    act._thread.join()
    print("silent", flush=True)
    time.sleep(600)
"""


def _datastore(heartbeat: float, stale: float, wait: float, delay: float, *args: str) -> list[str]:
    return [sys.executable, "-c", DATASTORE, str(heartbeat), str(stale), str(wait), str(delay),
            "--json", *args]


def _home_with_backup(tmp: Path, n: int) -> tuple[Path, Path, str]:
    """A migrated home of ``n`` files whose backup no longer matches it (so a restore rewrites
    every file)."""
    home, backups = tmp / "home", tmp / "backups"
    files = home / "projects" / "p" / "files"
    files.mkdir(parents=True)
    for i in range(n):
        (files / f"f{i:03d}.bin").write_bytes(b"original %d" % i)
    res = d.migrate(home, backups)
    for f in files.iterdir():
        f.write_bytes(b"changed after the backup")
    return home, backups, Path(res["backup"]).name


def _restored(home: Path, n: int) -> bool:
    files = home / "projects" / "p" / "files"
    return all((files / f"f{i:03d}.bin").read_bytes() == b"original %d" % i for i in range(n))


def _wait_for(pred, timeout: float = 30.0) -> None:
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def _holder(home: Path, trigger: Path, interval: float = 0.1) -> subprocess.Popen[str]:
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(home), str(interval), str(trigger)],
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout is not None and p.stdout.readline().strip() == "held"
    return p


def _end(p: subprocess.Popen[str]) -> None:
    if p.poll() is None:
        p.kill()
    p.wait(10)


# ======================================================================================
# a slow restore outlasts the wait: the waiter succeeds after it
# ======================================================================================
def test_a_migrate_waits_past_its_wait_for_a_slow_restore_and_then_succeeds(tmp_path):
    """The restore takes ~3 s (40 files, 0.08 s each), six times the waiter's 0.5 s wait (the
    stand-in for 20 s); the waiter keeps waiting while the restore's heartbeat is fresh, shows
    its progress, and runs once the restore has released the home."""
    n = 40
    home, backups, name = _home_with_backup(tmp_path, n)
    restore = subprocess.Popen(
        _datastore(0.1, 1.0, 0.5, 0.08, "restore", "--home", str(home), "--backups",
                   str(backups), "--backup", name),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        _wait_for(lambda: activity_path(home).exists() or restore.poll() is not None)
        t = time.monotonic()
        r = subprocess.run(_datastore(0.1, 1.0, 0.5, 0.0, "migrate", "--home", str(home),
                                      "--backups", str(backups)),
                           capture_output=True, text=True, timeout=120)
        took = time.monotonic() - t
        restore_rc = restore.wait(30)
        print(f"\n#152 migrate behind a slow restore: exit {r.returncode} after {took:.2f} s "
              f"(wait 0.5 s); restore exit {restore_rc}")
        assert restore_rc == 0, restore.communicate()
        assert r.returncode == 0, r.stdout + r.stderr
        assert took > 1.5, took  # well past its 0.5 s wait
        # the backup is of the unversioned home, so the restored home is migrated again
        assert json.loads(r.stdout.splitlines()[-1])["state"] == "migrated"
        waits = [ln for ln in r.stderr.splitlines() if ln.startswith(d.WAITING_PREFIX)]
        assert any("restoring backup: " in ln and f" of {n} files" in ln for ln in waits), (
            r.stderr)
        assert _restored(home, n)
        assert not activity_path(home).exists()
    finally:
        _end(restore)


@pytest.mark.slow
def test_a_restore_longer_than_the_default_wait_is_waited_for_with_the_defaults(tmp_path):
    """The product's defaults (wait 20 s, heartbeat 2 s, stale 6 s): a restore of ~26 s
    (52 files, 0.5 s each) holds the home past the 20 s that used to end in ``home_in_use``;
    a plain ``migrate`` started right after it waits and succeeds."""
    n = 52
    home, backups, name = _home_with_backup(tmp_path, n)
    restore = subprocess.Popen(
        _datastore(hl.HEARTBEAT_S, hl.HEARTBEAT_STALE_S, d.HOME_LOCK_WAIT_S, 0.5, "restore",
                   "--home", str(home), "--backups", str(backups), "--backup", name),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        _wait_for(lambda: activity_path(home).exists() or restore.poll() is not None)
        t = time.monotonic()
        r = subprocess.run([sys.executable, "-m", "aeroforge.project.datastore", "--json",
                            "migrate", "--home", str(home), "--backups", str(backups)],
                           capture_output=True, text=True, timeout=300)
        took = time.monotonic() - t
        print(f"\n#152 default wait behind a {n * 0.5:.0f} s restore: exit {r.returncode} "
              f"after {took:.2f} s")
        assert restore.wait(60) == 0
        assert r.returncode == 0, r.stdout + r.stderr
        assert took > d.HOME_LOCK_WAIT_S, took
        assert _restored(home, n)
    finally:
        _end(restore)


# ======================================================================================
# a holder that stops heartbeating, dies, or runs too long
# ======================================================================================
def test_a_holder_that_stops_heartbeating_is_given_up_within_the_stale_window(tmp_path):
    """The waiter (wait 0.2 s, stale window 0.6 s) is still waiting 1 s in, while the holder
    heartbeats; once the heartbeat stops (the holder stays alive and keeps the lock), it ends
    with ``home_in_use`` within the stale window, saying what the holder was doing."""
    home, trigger = tmp_path / "home", tmp_path / "stop"
    holder = _holder(home, trigger)
    try:
        w = subprocess.Popen(_datastore(0.1, 0.6, 0.2, 0.0, "migrate", "--home", str(home),
                                        "--backups", str(tmp_path / "b")),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert w.stderr is not None
        t0 = time.monotonic()
        while not w.stderr.readline().startswith(d.WAITING_PREFIX):  # it saw the heartbeat
            assert w.poll() is None and time.monotonic() - t0 < 60, w.communicate()
        time.sleep(1.0)
        assert w.poll() is None, "gave up while the holder still heartbeat"
        trigger.touch()
        assert holder.stdout is not None and holder.stdout.readline().strip() == "silent"
        stopped = time.monotonic()
        out, _ = w.communicate(timeout=60)
        after = time.monotonic() - stopped
        doc = json.loads(out.splitlines()[-1])
        print(f"\n#152 heartbeat stopped: waiter exit {w.returncode} {after:.2f} s later "
              f"(stale window 0.6 s): {doc.get('message')}")
        assert w.returncode == d.EXIT_HOME_IN_USE, out
        assert doc["error"] == "home_in_use"
        assert doc["activity"]["state"] == "stale" and doc["activity"]["kind"] == "restore"
        assert doc["activity"]["pid"] == holder.pid
        assert "restoring backup: 3 of 10 files" in doc["message"]
        assert "stopped reporting progress" in doc["message"]
        assert after <= 0.6 + 1.5, after  # the stale window, plus a poll and process exit
    finally:
        _end(holder)


def test_a_killed_holder_frees_the_home_at_once_and_its_heartbeat_is_dropped(tmp_path):
    """The existing stale-lock behaviour: the OS frees the lock of a killed holder, so the
    waiter takes it at once; the heartbeat file it left behind is removed by the new holder."""
    home = tmp_path / "home"
    holder = _holder(home, tmp_path / "never")
    try:
        assert activity_path(home).exists()
        holder.kill()
        holder.wait(10)
        t = time.monotonic()
        lock = HomeLock.acquire(home, wait_s=5.0, stale_s=0.6, poll_s=0.05)
        took = time.monotonic() - t
        try:
            assert took < 1.0, took
            assert not activity_path(home).exists()
        finally:
            lock.release()
    finally:
        _end(holder)


def test_a_fresh_heartbeat_from_a_dead_process_does_not_extend_the_wait(tmp_path):
    """The holder (this process) reports nothing; a heartbeat file kept fresh but naming a
    process that has exited is ignored: the waiter gets its ``wait_s`` only, and the generic
    message."""
    home = tmp_path / "home"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait(10)
    stop = threading.Event()

    def forge() -> None:
        seq = 0
        while not stop.is_set():
            seq += 1
            activity_path(home).write_text(json.dumps(
                {"format": hl.ACTIVITY_FORMAT, "pid": dead.pid, "started": None,
                 "kind": "restore", "step": "restoring backup", "done": seq, "total": 10 ** 6,
                 "seq": seq}))
            time.sleep(0.05)

    lock = HomeLock.acquire(home)
    forger = threading.Thread(target=forge, daemon=True)
    forger.start()
    try:
        t = time.monotonic()
        with pytest.raises(HomeInUseError, match="stop it first") as e:
            HomeLock.acquire(home, wait_s=0.3, stale_s=5.0, poll_s=0.05)
        took = time.monotonic() - t
        assert 0.3 <= took < 2.0, took
        assert e.value.activity is None
    finally:
        stop.set()
        forger.join()
        lock.release()


def test_a_holder_that_keeps_heartbeating_is_waited_for_up_to_the_ceiling(tmp_path):
    home = tmp_path / "home"
    holder = _holder(home, tmp_path / "never")
    try:
        t = time.monotonic()
        seen: list[dict] = []
        with pytest.raises(HomeInUseError, match="still in use after") as e:
            HomeLock.acquire(home, wait_s=0.2, stale_s=0.6, ceiling_s=1.5, poll_s=0.05,
                             on_activity=seen.append)
        took = time.monotonic() - t
        assert 1.5 <= took < 3.0, took
        assert e.value.activity is not None and e.value.activity["state"] == "running"
        assert "restoring backup: 3 of 10 files" in str(e.value)
        assert seen and seen[-1]["progress"] == "restoring backup: 3 of 10 files"
    finally:
        _end(holder)


def test_no_wait_means_no_wait_even_for_a_heartbeating_holder(tmp_path):
    home = tmp_path / "home"
    holder = _holder(home, tmp_path / "never")
    try:
        t = time.monotonic()
        with pytest.raises(HomeInUseError):
            HomeLock.acquire(home)
        assert time.monotonic() - t < 1.0
    finally:
        _end(holder)


def test_an_activity_reads_as_one_line():
    assert hl.describe({"kind": "restore", "step": "restoring backup", "done": 0,
                        "total": 3}) == "restoring backup: 0 of 3 files"
    assert hl.describe({"kind": "migration"}) == "migrating the data folder"


def test_restore_calls_its_progress_callback(tmp_path):
    n = 5
    home, backups, name = _home_with_backup(tmp_path, n)
    calls: list[tuple[str, int, int]] = []
    d.restore(home, backups / name, progress=lambda *a: calls.append(a))
    assert calls[0] == (d.RESTORING, 0, n)
    assert (d.RESTORING, n - 1, n) in calls
    assert calls[-1] == (d.VERIFYING, n, n)
    assert _restored(home, n)


# ======================================================================================
# portable liveness
# ======================================================================================
def test_process_alive_knows_a_live_a_dead_and_a_reused_pid():
    me = process_start_time()
    assert me is not None
    assert process_alive(os.getpid(), me)
    assert not process_alive(os.getpid(), me - 3600.0)  # same PID, another start: reused
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait(10)
    assert not process_alive(p.pid)
    assert not process_alive(0) and not process_alive(-1)
