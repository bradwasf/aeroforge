"""One AeroForge service per home (DV-20): an exclusive lock taken at start-up and held until
the process exits.

Two OS locks (``flock`` on POSIX, ``msvcrt.locking`` on Windows), always taken in this order:

1. ``<home>.lock``, a file next to the home directory, never inside it (a file inside would make
   an empty home look like data version 0 to the datastore). It exists before the home does and
   carries the holder's PID for messages.
2. POSIX: the home directory itself (``flock`` on a read-only descriptor of the directory). A
   deleted or replaced ``<home>.lock`` cannot undo it, so a second service never runs beside a
   first whose lock file was removed (DV-34). On Windows an open lock file cannot be deleted
   while it is held, which gives the same guarantee.

The operating system releases both when the process ends for any reason, SIGKILL and crashes
included, so a stale lock file never blocks anything.

``aeroforge-server`` takes them before it binds its port; ``python -m aeroforge.project.datastore
migrate`` and ``restore`` take them too, so a migration never runs under a live service. A second
service on the same home waits up to ``wait_s`` (an orphaned service still shutting down is
allowed to finish) and then refuses to start (:class:`HomeInUseError`).

A holder that does long work under the lock (``datastore restore`` and ``migrate``) reports
it (issue #152): :meth:`HomeLock.activity` keeps ``<home>.lock.activity``, beside the lock
file, rewritten every :data:`HEARTBEAT_S` with what it does and how far it got ("restoring
backup: 1200 of 20000 files"). A waiter then keeps waiting past ``wait_s`` while that holder
is alive (:func:`aeroforge.portable.procs.process_alive`) and its heartbeat is fresh (one seen
within :data:`HEARTBEAT_STALE_S`), up to :data:`BUSY_WAIT_CEILING_S` in all; it gives up when
the heartbeat goes stale or its writer is gone, and its :class:`HomeInUseError` then says
what the holder was doing. A holder that reports nothing (a running service) still gets
``wait_s`` only. The activity file is a hint, never a lock: whoever takes the lock deletes a
leftover one (of a holder that was killed), and a waiter judges freshness by its own clock
(a change of the file's sequence number), so a clock or an mtime resolution never matters.

Where a lock cannot be taken at all (DV-26): ``<home>.lock`` cannot be created (a home at a
volume root, whose parent is not writable; a read-only volume; a planted symlink, which is never
followed), or the filesystem has no working ``flock`` (some network filesystems: ``ENOTSUP``,
``ENOLCK``). The other lock then still excludes a second service, and :attr:`HomeLock.problems`
says what was skipped. If neither can be taken, :class:`HomeLockUnavailable` is raised; the
server then serves without the guarantee, as it did before the lock existed (round 3), after a
one-line warning (project writes on such a filesystem still go through the project lock).
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from aeroforge.portable import locks as _locks
from aeroforge.portable.procs import process_alive, process_start_time

__all__ = ["BUSY_WAIT_CEILING_S", "HEARTBEAT_S", "HEARTBEAT_STALE_S", "Activity",
           "HomeInUseError", "HomeLock", "HomeLockUnavailable", "activity_path", "describe",
           "lock_path"]

#: How often a holder that reports its work rewrites ``<home>.lock.activity`` [s]
HEARTBEAT_S = 2.0
#: A heartbeat not renewed for this long is stale: its holder is stuck (or stopped) [s]
HEARTBEAT_STALE_S = 3 * HEARTBEAT_S
#: The longest a waiter waits for a holder whose heartbeat stays fresh, in all [s]
BUSY_WAIT_CEILING_S = 3600.0
ACTIVITY_FORMAT = "aeroforge.home-activity"
#: what each kind of work is called in messages
_KINDS = {"restore": "restoring backup", "migration": "migrating the data folder"}

#: ``flock`` errors that mean "this filesystem does not lock", not "someone holds it"
_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.EINVAL, errno.ENOSYS}


class HomeInUseError(RuntimeError):
    """Another process holds the home's lock. ``activity`` is what that holder last reported
    doing (:meth:`HomeLock.activity`; ``None`` if it reported nothing), with ``"state"``
    ``"running"`` (it was still making progress when the wait ended at its ceiling) or
    ``"stale"`` (its heartbeat stopped)."""

    def __init__(self, message: str, activity: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.activity = activity


class HomeLockUnavailable(OSError):
    """Neither lock can be taken on this home (DV-26); ``strerror`` is a one-line reason.
    Nothing is held."""


def lock_path(home: Path) -> Path:
    """``<home>.lock`` beside the home directory (symlinks resolved, so every spelling of one
    home shares one lock)."""
    h = Path(home).expanduser().resolve()
    return h.with_name(h.name + ".lock")


def activity_path(home: Path) -> Path:
    """``<home>.lock.activity``: what the lock's holder is doing (:meth:`HomeLock.activity`)."""
    return _activity_file(lock_path(home))


def describe(activity: dict[str, Any]) -> str:
    """One line for an activity record: ``restoring backup: 1200 of 20000 files``."""
    step = str(activity.get("step") or _KINDS.get(str(activity.get("kind")), "working"))
    done, total = activity.get("done"), activity.get("total")
    if isinstance(done, int) and isinstance(total, int) and total > 0:
        return f"{step}: {done} of {total} files"
    return step


class Activity:
    """The heartbeat of a holder's long work (:meth:`HomeLock.activity`): a daemon thread
    rewrites the activity file every ``interval_s`` with the latest :meth:`update`."""

    def __init__(self, path: Path, kind: str, interval_s: float) -> None:
        self.path = path
        self.kind = kind
        self.step: str | None = None
        self.done: int | None = None
        self.total: int | None = None
        self._interval = interval_s
        self._seq = 0
        self._stop = threading.Event()
        self._pid = os.getpid()
        self._started = process_start_time()
        self._thread = threading.Thread(target=self._run, name="aeroforge-home-heartbeat",
                                        daemon=True)

    def update(self, step: str | None = None, done: int | None = None,
               total: int | None = None) -> None:
        """Record progress; the next heartbeat carries it."""
        if step is not None:
            self.step = step
        if done is not None:
            self.done = done
        if total is not None:
            self.total = total

    def beat(self) -> None:
        """Write the activity file now (atomically: a temporary file, then a rename). A failure
        is ignored: the heartbeat is a hint, and the next one tries again."""
        self._seq += 1
        doc = {"format": ACTIVITY_FORMAT, "pid": self._pid, "started": self._started,
               "kind": self.kind, "step": self.step, "done": self.done, "total": self.total,
               "seq": self._seq}
        tmp = self.path.with_name(f".{self.path.name}.{self._pid}.tmp")
        try:
            tmp.write_text(json.dumps(doc), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self.beat()

    def start(self) -> None:
        self.beat()
        self._thread.start()

    def stop(self) -> None:
        """End the heartbeat and remove the file (before the lock is released: a waiter keeps
        its last view of the heartbeat for :data:`HEARTBEAT_STALE_S`, so it does not give up in
        the moment between the two)."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()
        with contextlib.suppress(OSError):
            self.path.unlink()


class _Watch:
    """A waiter's view of the holder's heartbeat: the last record read and when (on the
    waiter's monotonic clock) its sequence number last changed."""

    def __init__(self, path: Path, stale_s: float) -> None:
        self.path = path
        self.stale_s = stale_s
        self.doc: dict[str, Any] | None = None
        self.changed = 0.0  # monotonic time of the last change seen
        self.seen_change = False  # a new heartbeat since the last poll

    def poll(self, now: float) -> None:
        try:
            st = self.path.stat()
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # gone or being replaced: keep the last view (see Activity.stop)
        if not isinstance(doc, dict) or doc.get("format") != ACTIVITY_FORMAT:
            return
        key = (doc.get("pid"), doc.get("seq"))
        if self.doc is not None and key == (self.doc.get("pid"), self.doc.get("seq")):
            return
        if self.doc is None:  # first sight: as old as the file
            self.changed = now - max(0.0, time.time() - st.st_mtime)
        else:
            self.changed = now
        self.doc = doc
        self.seen_change = True

    def holder_alive(self) -> bool:
        if self.doc is None:
            return False
        pid, started = self.doc.get("pid"), self.doc.get("started")
        return (isinstance(pid, int) and pid != os.getpid()
                and process_alive(pid, started if isinstance(started, float) else None))

    def fresh(self, now: float) -> bool:
        """The holder reports progress: a heartbeat within ``stale_s`` from a live process."""
        return self.doc is not None and now - self.changed <= self.stale_s and self.holder_alive()

    def record(self, state: str) -> dict[str, Any] | None:
        if self.doc is None:
            return None
        d = self.doc
        return {"kind": d.get("kind"), "pid": d.get("pid"), "step": d.get("step"),
                "done": d.get("done"), "total": d.get("total"), "progress": describe(d),
                "state": state}


def _try_lock(fd: int) -> bool:
    """True if locked, False if another process holds it; OSError if locks are unsupported
    (:func:`aeroforge.portable.locks.try_lock`: ``flock`` on POSIX, ``msvcrt.locking`` on
    byte 0 on Windows)."""
    return _locks.try_lock(fd)


def _reason(e: OSError) -> str:
    name = errno.errorcode.get(e.errno or 0, "")
    return f"{e.strerror or e}" + (f" ({name})" if name else "")


class HomeLock:
    """An acquired home lock; :meth:`release` (or process exit) gives it up."""

    def __init__(self, path: Path, fds: list[int], problems: list[str]) -> None:
        self.path = path
        self._fds = fds
        #: what could not be locked, one line each (empty normally)
        self.problems = problems

    @classmethod
    def acquire(cls, home: Path, *, wait_s: float = 0.0, poll_s: float = 0.2,
                on_wait: Callable[[str], None] | None = None,
                give_up: Callable[[], bool] | None = None,
                on_activity: Callable[[dict[str, Any]], None] | None = None,
                stale_s: float | None = None,
                ceiling_s: float | None = None) -> HomeLock:
        """Take the locks of ``home``, waiting up to ``wait_s`` seconds; ``on_wait(holder)`` is
        called once if it has to wait, and the wait ends early when ``give_up()`` is true.

        With ``wait_s > 0``, a holder that reports its work (:meth:`activity`) is waited for
        past ``wait_s`` while it is alive and its heartbeat is fresh (renewed within
        ``stale_s``, default :data:`HEARTBEAT_STALE_S`), up to ``ceiling_s`` in all (default
        :data:`BUSY_WAIT_CEILING_S`); ``on_activity(record)`` is called for each new
        heartbeat seen (``record`` as :attr:`HomeInUseError.activity`).

        Raises :class:`HomeInUseError` if a lock stays taken and :class:`HomeLockUnavailable`
        if neither can be taken at all."""
        home = Path(home).expanduser().resolve()
        path = lock_path(home)
        watch = _Watch(activity_path(home), HEARTBEAT_STALE_S if stale_s is None else stale_s)
        ceiling = max(wait_s, BUSY_WAIT_CEILING_S if ceiling_s is None else ceiling_s)
        problems: list[str] = []
        opened: list[tuple[str, int]] = []
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            flags = (os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0))
            opened.append(("file", os.open(path, flags, 0o600)))
        except OSError as e:
            problems.append(f"cannot open the lock file {path}: {_reason(e)}")
        if os.name != "nt":
            try:
                home.mkdir(parents=True, exist_ok=True)
                opened.append(("dir", os.open(home, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))))
            except OSError as e:
                problems.append(f"cannot open the home directory {home}: {_reason(e)}")
        held: list[tuple[str, int]] = []
        try:
            t0 = time.monotonic()
            deadline, last = t0 + wait_s, t0 + (ceiling if wait_s > 0 else 0.0)
            told = False
            for kind, fd in list(opened):  # file first, then directory: never a deadlock
                if os.name != "nt":
                    os.set_inheritable(fd, False)
                while True:
                    try:
                        ok = _try_lock(fd)
                    except OSError as e:
                        if e.errno not in _UNSUPPORTED:
                            raise
                        problems.append(f"the filesystem of {path if kind == 'file' else home} "
                                        f"does not support locks: {_reason(e)}")
                        break
                    if ok:
                        held.append((kind, fd))
                        break
                    now = time.monotonic()
                    if wait_s > 0:
                        watch.poll(now)
                    busy = watch.fresh(now)
                    if (give_up is not None and give_up()) or now >= last or (
                            now >= deadline and not busy):
                        raise _in_use(home, path, watch, now, waited=now - t0,
                                      gave_up=give_up is not None and give_up())
                    if not told and on_wait is not None:
                        on_wait(_holder(path))
                        told = True
                    if watch.seen_change:
                        watch.seen_change = False
                        rec = watch.record("running")
                        if on_activity is not None and rec is not None and busy:
                            on_activity(rec)
                    time.sleep(poll_s)
            if not held:
                raise HomeLockUnavailable(
                    errno.ENOLCK, "; ".join(problems) or f"no lock can be taken on {home}")
            for kind, fd in held:
                if kind == "file":
                    os.ftruncate(fd, 0)
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            with contextlib.suppress(OSError):  # a killed holder's heartbeat: not ours
                watch.path.unlink()
        except BaseException:
            for _kind, fd in opened:
                with contextlib.suppress(OSError):
                    os.close(fd)
            raise
        for _kind, fd in opened:  # an unsupported one is useless: close it
            if (_kind, fd) not in held:
                with contextlib.suppress(OSError):
                    os.close(fd)
        return cls(path, [fd for _kind, fd in held], problems)

    @contextlib.contextmanager
    def activity(self, kind: str, *, interval_s: float | None = None) -> Iterator[Activity]:
        """Report long work done under this lock (``kind``: ``"restore"``, ``"migration"``)
        while the block runs: a heartbeat every ``interval_s`` (default :data:`HEARTBEAT_S`)
        that lets waiters wait for it (:meth:`acquire`); call :meth:`Activity.update` with the
        progress. The heartbeat file is removed when the block ends."""
        act = Activity(_activity_file(self.path), kind,
                       HEARTBEAT_S if interval_s is None else interval_s)
        act.start()
        try:
            yield act
        finally:
            act.stop()

    def release(self) -> None:
        for fd in self._fds:
            with contextlib.suppress(OSError):
                os.close(fd)  # closing the descriptor releases the lock
        self._fds = []


def _activity_file(lock: Path) -> Path:
    return lock.with_name(lock.name + ".activity")


def _in_use(home: Path, path: Path, watch: _Watch, now: float, *, waited: float,
            gave_up: bool) -> HomeInUseError:
    """The refusal, saying what the holder was doing when it reported its work."""
    generic = (f"the AeroForge home {home} is in use by another AeroForge service "
               f"({_holder(path)}); stop it first")
    if gave_up or watch.doc is None or not watch.holder_alive():
        return HomeInUseError(generic)
    what = describe(watch.doc)
    pid = watch.doc.get("pid")
    if watch.fresh(now):
        return HomeInUseError(
            f"the AeroForge home {home} is still in use after {waited:.0f} s: another AeroForge "
            f"process (PID {pid}) is {what}; try again when it has finished",
            watch.record("running"))
    return HomeInUseError(
        f"the AeroForge home {home} is in use: another AeroForge process (PID {pid}) was "
        f"{what} and stopped reporting progress {now - watch.changed:.0f} s ago; if it does "
        "not finish, end it, then try again", watch.record("stale"))


def _holder(path: Path) -> str:
    try:
        pid = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        pid = ""
    return f"PID {pid}" if pid.isdigit() else "unknown process"
