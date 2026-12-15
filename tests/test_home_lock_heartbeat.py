"""Issue #152: a waiter for the home lock waits for a holder that is alive and making progress
(a restore, a migration), not only a fixed 20 s; it gives up when the holder's work makes no
progress for the stale window, when the holder dies (the OS frees the lock), or at a ceiling.

The intervals are injected small (report interval 0.1 s, no-progress window 0.6-1 s, wait
0.2-0.5 s, standing in for the product's 2 s, 120 s and 20 s) so the tests stay fast; one
slow test uses the product's defaults.
"""

from __future__ import annotations

import itertools
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from _real_python import PYTHON, python_env

from aeroforge.portable.procs import process_alive, process_start_time
from aeroforge.project import datastore as d
from aeroforge.project.fsutil import read_shared
from aeroforge.service import home_lock as hl
from aeroforge.service.home_lock import HomeInUseError, HomeLock, activity_path

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX FIFOs")

#: a datastore CLI with injected intervals: argv = report interval, no-progress window, lock
#: wait, delay per restored file, then the datastore arguments
DATASTORE = """
import sys, time
from aeroforge.project import datastore as d
from aeroforge.project.fsutil import read_shared
from aeroforge.service import home_lock as hl
hl.HEARTBEAT_S, hl.PROGRESS_STALE_S = float(sys.argv[1]), float(sys.argv[2])
d.HOME_LOCK_WAIT_S = float(sys.argv[3])
delay = float(sys.argv[4])
if delay:
    copy = d._atomic_copy
    def slow(*a, **k):
        time.sleep(delay)
        copy(*a, **k)
    d._atomic_copy = slow
sys.exit(d.main(sys.argv[5:]))
"""

#: holds the lock and reports progress ("restoring backup: 3 of 10 files") every 20 ms until
#: the trigger file appears; then, with "release", ends (the lock goes with it), and with
#: "stall", stays alive with the lock and its report thread running but makes no progress
#: (work stuck in I/O)
HOLDER = """
import os, sys, time
from aeroforge.service.home_lock import HomeLock
home, interval, trigger, then = sys.argv[1], float(sys.argv[2]), sys.argv[3], sys.argv[4]
lock = HomeLock.acquire(home)
with lock.activity("restore", interval_s=interval) as act:
    act.update("restoring backup", 3, 10)
    print("held", flush=True)
    while not os.path.exists(trigger):
        act.update("restoring backup", 3, 10)
        time.sleep(0.02)
    if then == "release":
        print("released", flush=True)
        sys.exit(0)
    print("stalled", flush=True)
    time.sleep(600)
"""

#: HOLDER, with every heartbeat of its report thread logged (one JSON line per beat to the
#: file named by AF_TEST_BEAT_LOG): when it ran, whether there was progress to publish, and
#: whether the file was written. A probe thread logs a tick every interval as well: it shows
#: whether the holder's process was running at all. A waiter's "no progress" verdict can then
#: be checked against what the holder really published, and why (#254).
TRACED_HOLDER = """
import json, os, sys, threading, time
from aeroforge.service import home_lock as hl
_log = open(os.environ["AF_TEST_BEAT_LOG"], "a", encoding="utf-8", buffering=1)
_beat = hl.Activity.beat
def beat(self):
    t, before = time.time(), self._written
    moved = self._progress != before
    _beat(self)
    _log.write(json.dumps({"t": t, "end": time.time(), "moved": moved,
                           "wrote": self._written != before}) + "\\n")
hl.Activity.beat = beat
def probe(interval=float(sys.argv[2])):
    while True:
        _log.write(json.dumps({"probe": time.time()}) + "\\n")
        time.sleep(interval)
threading.Thread(target=probe, daemon=True).start()
""" + HOLDER

#: holds the lock and reports nothing (a running service)
PLAIN = """
import sys, time
from aeroforge.service.home_lock import HomeLock
lock = HomeLock.acquire(sys.argv[1])
print("held", flush=True)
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


# The holders are started with the interpreter itself (tests/_real_python.py): behind a Windows
# venv launcher, Popen.pid would be the launcher's, not the pid of the process that takes the
# lock and writes it into its activity report, and killing it would leave the holder running.
def _holder(home: Path, trigger: Path, then: str = "stall",
            interval: float = 0.1, beat_log: Path | None = None) -> subprocess.Popen[str]:
    script, env = HOLDER, None
    if beat_log is not None:
        script, env = TRACED_HOLDER, {**os.environ, "AF_TEST_BEAT_LOG": str(beat_log)}
    p = subprocess.Popen([PYTHON, "-c", script, str(home), str(interval), str(trigger),
                          then], stdout=subprocess.PIPE, text=True, env=python_env(env))
    assert p.stdout is not None and p.stdout.readline().strip() == "held"
    return p


def _plain(home: Path) -> subprocess.Popen[str]:
    p = subprocess.Popen([PYTHON, "-c", PLAIN, str(home)], stdout=subprocess.PIPE,
                         text=True, env=python_env())
    assert p.stdout is not None and p.stdout.readline().strip() == "held"
    return p


def _end(p: subprocess.Popen[str]) -> None:
    if p.poll() is None:
        p.kill()
    p.wait(10)


def _acquire_bounded(home: Path, timeout: float = 20.0, **kw) -> tuple[BaseException | None, float]:
    """``HomeLock.acquire(home, **kw)`` in a thread, so a waiter that would hang fails the test
    instead of hanging it; returns (the exception raised or None, seconds taken)."""
    out: dict[str, object] = {}

    def run() -> None:
        t = time.monotonic()
        try:
            HomeLock.acquire(home, **kw).release()
        except BaseException as e:  # handed to the test
            out["e"] = e
        out["took"] = time.monotonic() - t

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout)
    assert not th.is_alive(), f"the waiter still waits after {timeout} s"
    return out.get("e"), out["took"]  # type: ignore[return-value]


# ======================================================================================
# a slow restore outlasts the wait: the waiter succeeds after it
# ======================================================================================
def test_a_migrate_waits_past_its_wait_for_a_slow_restore_and_then_succeeds(tmp_path):
    """The restore takes ~3 s (40 files, 0.08 s each), six times the waiter's 0.5 s wait (the
    stand-in for 20 s); the waiter keeps waiting while the restore makes progress, shows its
    progress, and runs once the restore has released the home."""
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
    """The product's defaults (wait 20 s, report every 2 s, stale after 120 s without
    progress): a restore of ~26 s (52 files, 0.5 s each) holds the home past the 20 s that used
    to end in ``home_in_use``; a plain ``migrate`` started right after it waits and succeeds."""
    n = 52
    home, backups, name = _home_with_backup(tmp_path, n)
    restore = subprocess.Popen(
        _datastore(hl.HEARTBEAT_S, hl.PROGRESS_STALE_S, d.HOME_LOCK_WAIT_S, 0.5, "restore",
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


def test_a_waiter_whose_stderr_is_closed_still_ends_with_its_result(tmp_path):
    """The reader of the waiter's stderr goes away mid-wait (the desktop's reader stopped):
    the waiter's next progress lines hit a closed pipe, and it still waits, runs and prints
    its result instead of dying (exit 120, ``failed``)."""
    home, trigger = tmp_path / "home", tmp_path / "go"
    holder = _holder(home, trigger, "release")
    try:
        w = subprocess.Popen(_datastore(0.1, 1.0, 0.2, 0.0, "migrate", "--home", str(home),
                                        "--backups", str(tmp_path / "b")),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert w.stderr is not None and w.stdout is not None
        t0 = time.monotonic()
        while not w.stderr.readline().startswith(d.WAITING_PREFIX):
            assert w.poll() is None and time.monotonic() - t0 < 60, w.communicate()
        w.stderr.close()  # no one reads stderr any more
        time.sleep(1.0)  # ~10 more progress lines go to the closed pipe
        assert w.poll() is None, "the waiter died when its stderr closed"
        trigger.touch()
        out = w.stdout.read()
        rc = w.wait(60)
        print(f"\n#152 stderr closed mid-wait: exit {rc}: {out.strip()[-200:]}")
        assert rc == 0, out
        assert json.loads(out.splitlines()[-1])["ok"] is True
    finally:
        _end(holder)


# ======================================================================================
# a holder whose work stalls, a holder that dies, a holder that runs too long
# ======================================================================================
def test_a_holder_whose_work_makes_no_progress_is_given_up_after_the_window(tmp_path):
    """The waiter (wait 0.2 s, no-progress window 0.6 s) is still waiting 1 s in, while the
    holder makes progress. Then the holder's work stalls: its process and its report thread
    stay alive with the lock, but no progress is reported. The waiter ends with
    ``home_in_use`` within the window, saying what the holder was doing."""
    home, trigger = tmp_path / "home", tmp_path / "stall"
    holder = _holder(home, trigger, "stall")
    try:
        w = subprocess.Popen(_datastore(0.1, 0.6, 0.2, 0.0, "migrate", "--home", str(home),
                                        "--backups", str(tmp_path / "b")),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert w.stderr is not None
        t0 = time.monotonic()
        while not w.stderr.readline().startswith(d.WAITING_PREFIX):  # it saw the progress
            assert w.poll() is None and time.monotonic() - t0 < 60, w.communicate()
        time.sleep(1.0)
        assert w.poll() is None, "gave up while the holder still made progress"
        trigger.touch()
        assert holder.stdout is not None and holder.stdout.readline().strip() == "stalled"
        stalled = time.monotonic()
        out, _ = w.communicate(timeout=60)
        after = time.monotonic() - stalled
        doc = json.loads(out.splitlines()[-1])
        print(f"\n#152 work stalled: waiter exit {w.returncode} {after:.2f} s later "
              f"(window 0.6 s): {doc.get('message')}")
        assert holder.poll() is None  # alive all along
        assert w.returncode == d.EXIT_HOME_IN_USE, out
        assert doc["error"] == "home_in_use"
        assert doc["activity"]["state"] == "stale" and doc["activity"]["kind"] == "restore"
        assert doc["activity"]["pid"] == holder.pid
        assert "restoring backup: 3 of 10 files" in doc["message"]
        assert "made no progress" in doc["message"]
        assert after <= 0.6 + 1.5, after  # the window, plus a report interval, a poll, the exit
    finally:
        _end(holder)


def test_a_killed_holder_frees_the_home_at_once_and_its_report_is_dropped(tmp_path):
    """The existing stale-lock behaviour: the OS frees the lock of a killed holder, so the
    waiter takes it at once; the activity file it left behind is removed by the new holder."""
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


def test_the_next_holder_removes_leftover_temporary_files_but_never_follows_a_link(tmp_path):
    home = tmp_path / "home"
    act = activity_path(home)
    act.parent.mkdir(parents=True, exist_ok=True)
    left = act.with_name(f".{act.name}.abc123.tmp")
    left.write_text("{}")
    target = tmp_path / "target"
    target.write_text("keep")
    link = act.with_name(f".{act.name}.link.tmp")
    link.symlink_to(target)
    HomeLock.acquire(home).release()
    assert not left.exists()
    assert link.is_symlink() and target.read_text() == "keep"


def _forge(path: Path, pid: int, stop: threading.Event, pad: int = 0) -> None:
    """Keep ``path`` a fresh-looking report of ``pid`` (the counter moves every 50 ms)."""
    seq = 0
    while not stop.is_set():
        seq += 1
        doc = json.dumps({"format": hl.ACTIVITY_FORMAT, "pid": pid, "started": None,
                          "kind": "restore", "step": "restoring backup", "done": seq,
                          "total": 10 ** 6, "seq": seq})
        tmp = path.with_name(path.name + ".forge")
        tmp.write_text(doc + " " * pad)
        os.replace(tmp, path)
        time.sleep(0.05)


def test_a_fresh_report_from_a_dead_process_does_not_extend_the_wait(tmp_path):
    """The holder (this process) reports nothing; a report kept fresh but naming a process
    that has exited is ignored: the waiter gets its ``wait_s`` only, and the generic message."""
    home = tmp_path / "home"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait(10)
    stop = threading.Event()
    lock = HomeLock.acquire(home)
    forger = threading.Thread(target=_forge, args=(activity_path(home), dead.pid, stop),
                              daemon=True)
    forger.start()
    try:
        e, took = _acquire_bounded(home, wait_s=0.3, stale_s=5.0, poll_s=0.05)
        assert isinstance(e, HomeInUseError) and "stop it first" in str(e), e
        assert 0.3 <= took < 2.0, took
        assert e.activity is None
    finally:
        stop.set()
        forger.join()
        lock.release()


@pytest.mark.parametrize("planted", [
    "regular",  # the control: a small regular file is a report, and extends the wait
    "symlink",
    "large",
    pytest.param("fifo", marks=posix),
])
def test_only_a_small_regular_file_is_read_as_a_report(tmp_path, planted):
    """A report naming the live holder, kept fresh, extends the wait only as a small regular
    file. Planted as a symlink to such a file, as a 1 MB file, or as a FIFO (which a plain read
    would block on forever) it is no report: the waiter gets its default wait, then
    ``home_in_use``."""
    home = tmp_path / "home"
    holder = _plain(home)
    act = activity_path(home)
    stop = threading.Event()
    forger = None
    try:
        if planted == "fifo":
            os.mkfifo(act)
        else:
            target = act if planted in ("regular", "large") else tmp_path / "elsewhere"
            if planted == "symlink":
                act.symlink_to(target)
            forger = threading.Thread(
                target=_forge, args=(target, holder.pid, stop),
                kwargs={"pad": 1 << 20 if planted == "large" else 0}, daemon=True)
            forger.start()
            _wait_for(target.exists)
        e, took = _acquire_bounded(home, wait_s=0.3, stale_s=5.0, ceiling_s=1.5, poll_s=0.05)
        assert isinstance(e, HomeInUseError), e
        print(f"\n#152 report planted as {planted}: refused after {took:.2f} s: {e}")
        if planted == "regular":
            assert e.activity is not None and "still in use after" in str(e)
            assert 1.5 <= took < 3.5, took
        else:
            assert e.activity is None and "stop it first" in str(e)
            assert 0.3 <= took < 1.4, took
    finally:
        stop.set()
        if forger is not None:
            forger.join()
        _end(holder)


def _stale_verdict_problem(beat_log: Path, verdict: float, stale: float,
                           interval: float) -> tuple[float, str | None]:
    """Check a waiter's "no progress" verdict against the holder's trace. ``verdict`` is the
    wall time of the waiter's last read of the report, the read that found no new progress
    for ``stale``. Returns the gap that ended at the verdict (from the holder's last
    published report before it) and, if the product is at fault, why:

    * a beat in the gap had progress to publish but could not write the report;
    * the gap is no longer than ``stale`` (the waiter was wrong);
    * the report thread does not beat on its cadence: the median time between its beats,
      outside the gap, is more than twice ``interval``;
    * the holder's process ran through the gap (its probe thread's longest pause is less
      than half the gap), yet no report was published.

    ``None`` means the runner stopped the holder's process for longer than the window."""
    rows = [json.loads(x) for x in beat_log.read_text(encoding="utf-8").splitlines() if x]
    beats = [r for r in rows if "probe" not in r]
    probes = sorted(r["probe"] for r in rows if "probe" in r)
    since = max((b["end"] for b in beats if b["wrote"] and b["end"] <= verdict), default=None)
    if since is None:
        return 0.0, "the waiter judged the holder before reading any report it published"
    gap = verdict - since
    failed = [b for b in beats if since < b["t"] < verdict and b["moved"] and not b["wrote"]]
    if failed:
        return gap, f"the holder's report could not be written ({len(failed)} beats in the gap)"
    if gap <= stale:
        return gap, f"the holder published progress {gap:.2f} s before the verdict (window {stale} s)"
    spacing = [b - a for a, b in itertools.pairwise(sorted(x["t"] for x in beats))
               if b <= since or a >= verdict]
    if len(spacing) >= 2 and statistics.median(spacing) > 2 * interval:
        return gap, (f"the report thread beats every {statistics.median(spacing):.2f} s "
                     f"(median), not every {interval} s")
    marks = [since, *(t for t in probes if since < t < verdict), verdict]
    pause = max(b - a for a, b in itertools.pairwise(marks))
    if pause < gap / 2:
        return gap, (f"the holder's process ran through the {gap:.2f} s gap (its probe paused "
                     f"{pause:.2f} s at most), yet published no report")
    return gap, None


def test_a_holder_that_keeps_making_progress_is_waited_for_up_to_the_ceiling(tmp_path,
                                                                             monkeypatch):
    """The waiter keeps waiting for a holder whose reports keep showing progress, past
    ``wait_s``, until the ceiling.

    The holder reports every 0.1 s, but a loaded runner can stop the holder's process for
    longer than the 0.6 s stale window. The waiter is then right to call it stale, because
    no progress was published (#254, Windows arm64 run 49399301818: "no progress for 1 s").
    The holder logs every heartbeat and runs a probe thread, so a stale verdict is checked
    against what it published and whether its process was running
    (:func:`_stale_verdict_problem`):
    * the runner stopped the holder's process through the gap that ended at the verdict, and
      the report thread beats on its cadence otherwise: the verdict was right. The case is
      run again with a window of twice the gap seen (the latency this runner shows), at most
      three times;
    * anything else (a failed write, no such gap, a slow report thread, a process that ran
      but did not report) is a product bug: the test fails and says which.
    """
    reads: list[float] = []
    read = hl._read_activity

    def traced_read(path):
        reads.append(time.time())
        return read(path)

    monkeypatch.setattr(hl, "_read_activity", traced_read)
    stale, interval, gaps = 0.6, 0.1, []
    for attempt in range(3):
        home, beats = tmp_path / f"home{attempt}", tmp_path / f"beats{attempt}.jsonl"
        ceiling = max(1.5, 2.5 * stale)
        holder = _holder(home, tmp_path / "never", interval=interval, beat_log=beats)
        try:
            t = time.monotonic()
            reads.clear()
            seen: list[dict] = []
            with pytest.raises(HomeInUseError) as e:
                HomeLock.acquire(home, wait_s=0.2, stale_s=stale, ceiling_s=ceiling,
                                 poll_s=0.05, on_activity=seen.append)
            took, verdict = time.monotonic() - t, reads[-1]
            if e.value.activity is not None and e.value.activity["state"] == "stale":
                time.sleep(1.0)  # the report thread's cadence after the gap
        finally:
            _end(holder)
        assert e.value.activity is not None, str(e.value)
        if "still in use after" in str(e.value):
            assert ceiling <= took < ceiling + 1.5, (took, ceiling)
            assert "restoring backup: 3 of 10 files" in str(e.value)
            assert e.value.activity["state"] == "running"
            assert seen and seen[-1]["progress"] == "restoring backup: 3 of 10 files"
            return
        assert e.value.activity["state"] == "stale", str(e.value)
        gap, problem = _stale_verdict_problem(beats, verdict, stale, interval)
        assert problem is None, (f"the waiter called the holder stale after {took:.2f} s: "
                                 f"{problem}: {e.value}")
        gaps.append(round(gap, 2))
        stale = 2 * gap
    pytest.fail(f"the runner stopped the holder for longer than the stale window in all "
                f"three attempts (gaps {gaps} s), so the ceiling was never reached")


def test_no_wait_means_no_wait_even_for_a_reporting_holder(tmp_path):
    home = tmp_path / "home"
    holder = _holder(home, tmp_path / "never")
    try:
        t = time.monotonic()
        with pytest.raises(HomeInUseError):
            HomeLock.acquire(home)
        assert time.monotonic() - t < 1.0
    finally:
        _end(holder)


# ======================================================================================
# the report itself
# ======================================================================================
@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_the_report_never_writes_through_a_planted_link(tmp_path):
    """The temporary file is made with ``mkstemp`` (random name, ``O_EXCL``), so a symlink
    planted at the name the first version used (``.<name>.<pid>.tmp``) is never written
    through."""
    home = tmp_path / "home"
    act = activity_path(home)
    act.parent.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "victim"
    target.write_text("keep")
    (act.with_name(f".{act.name}.{os.getpid()}.tmp")).symlink_to(target)
    a = hl.Activity(act, "restore", 0.05)
    a.start()
    try:
        for i in range(5):
            a.update("restoring backup", i, 5)
            time.sleep(0.07)
        assert json.loads(act.read_text())["kind"] == "restore"
    finally:
        a.stop()
    assert target.read_text() == "keep"


def test_the_counter_moves_only_with_progress(tmp_path):
    act = activity_path(tmp_path / "home")
    act.parent.mkdir(parents=True, exist_ok=True)
    a = hl.Activity(act, "restore", 0.05)

    def seq() -> int:  # read_shared: on Windows the heartbeat may be replacing it (#163)
        return json.loads(read_shared(act))["seq"]

    a.start()
    try:
        seq0 = seq()
        time.sleep(0.3)  # beats without progress: nothing new
        assert seq() == seq0
        a.update("restoring backup", 1, 2)
        _wait_for(lambda: seq() > seq0, 5)
    finally:
        a.stop()


def test_an_activity_reads_as_one_line_with_control_characters_escaped():
    assert hl.describe({"kind": "restore", "step": "restoring backup", "done": 0,
                        "total": 3}) == "restoring backup: 0 of 3 files"
    assert hl.describe({"kind": "migration"}) == "migrating the data folder"
    line = hl.describe({"kind": "restore", "step": "x\nfake: line\x1b[2J", "done": True,
                        "total": 3})
    assert "\n" not in line and "\x1b" not in line and "of 3" not in line, line


def test_a_bool_pid_is_never_a_holder(tmp_path):
    home = tmp_path / "home"
    act = activity_path(home)
    act.parent.mkdir(parents=True, exist_ok=True)
    act.write_text(json.dumps({"format": hl.ACTIVITY_FORMAT, "pid": True, "seq": 1}))
    w = hl._Watch(act, 5.0)
    w.poll(time.monotonic())
    assert w.doc is None and not w.holder_alive()
    assert not process_alive(True)  # type: ignore[arg-type]


def test_restore_reports_each_file_done_and_each_chunk(tmp_path, monkeypatch):
    n = 5
    home, backups, name = _home_with_backup(tmp_path, n)
    big = home / "projects" / "p" / "files" / "f000.bin"
    calls: list[tuple] = []
    d.restore(home, backups / name, progress=lambda *a: calls.append(a))
    restoring = [c for c in calls if c[0] == d.RESTORING]
    assert restoring[0] == (d.RESTORING, 0, n) and restoring[-1] == (d.RESTORING, n, n)
    assert (d.RESTORING, 1, n) in restoring
    assert calls[-1] == (d.VERIFYING, n, n)
    assert any(c[0] == d.CHECKING_BACKUP for c in calls)
    assert _restored(home, n)
    # a large file is reported per chunk while it is copied
    monkeypatch.setattr(d, "COPY_CHUNK", 1024)
    blob = os.urandom(10 * 1024)
    big.write_bytes(blob)
    calls.clear()
    d._atomic_copy(big, tmp_path / "copy.bin", lambda: calls.append(("chunk",)))
    assert len(calls) >= 10 and (tmp_path / "copy.bin").read_bytes() == blob


def test_migrate_reports_its_progress(tmp_path):
    home = tmp_path / "home"
    (home / "projects" / "p").mkdir(parents=True)
    (home / "projects" / "p" / "project.json").write_text("{}")
    steps: set[str] = set()
    d.migrate(home, tmp_path / "b", progress=lambda step, done, total: steps.add(step))
    assert {d.BACKING_UP, d.MIGRATING, d.CHECKING_HOME} <= steps, steps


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
