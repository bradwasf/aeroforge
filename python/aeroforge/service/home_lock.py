"""One AeroForge service per home: an exclusive lock taken at start-up and held until
the process exits.

Two OS locks (``flock`` on POSIX, ``msvcrt.locking`` on Windows), always taken in this order:

1. ``<home>.lock``, a file next to the home directory, never inside it (a file inside would make
   an empty home look like data version 0 to the datastore). It exists before the home does and
   carries the holder's PID for messages.
2. POSIX: the home directory itself (``flock`` on a read-only descriptor of the directory). A
   deleted or replaced ``<home>.lock`` cannot undo it, so a second service never runs beside a
   first whose lock file was removed. On Windows an open lock file cannot be deleted
   while it is held, which gives the same guarantee.

The operating system releases both when the process ends for any reason, SIGKILL and crashes
included, so a stale lock file never blocks anything.

``aeroforge-server`` takes them before it binds its port; ``python -m aeroforge.project.datastore
migrate`` and ``restore`` take them too, so a migration never runs under a live service. A second
service on the same home waits up to ``wait_s`` (an orphaned service still shutting down is
allowed to finish) and then refuses to start (:class:`HomeInUseError`).

A holder that does long work under the lock (``datastore restore`` and ``migrate``) reports
it (issue #152): :meth:`HomeLock.activity` keeps ``<home>.lock.activity``, beside the lock
file, with what it does and how far it got ("restoring backup: 1200 of 20000 files") and a
progress counter that advances only when the work reports progress (:meth:`Activity.update`:
each file, and each few MiB of a large file). The file is rewritten at most every
:data:`HEARTBEAT_S`, and only after progress. A waiter keeps waiting past ``wait_s`` while that
holder is alive (:func:`aeroforge.portable.procs.process_alive`) and its work is making
progress, up to :data:`BUSY_WAIT_CEILING_S` in all. **Stale** means no progress for
:data:`PROGRESS_STALE_S` (120 s): a holder whose work is stuck (a dead network share, a hung
disk) is given up on then, even though its process is alive. The waiter also gives up when the
holder is gone, and its :class:`HomeInUseError` then says what the holder was doing. A holder
that reports nothing (a running service) still gets ``wait_s`` only.

The activity file is a hint, never a lock: only the OS lock grants access. Whoever takes the
lock deletes a leftover one (and leftover temporary files) of a holder that was killed. A
waiter judges progress by its own clock (a change of the counter), so a clock or an mtime
resolution never matters, and it reads the file defensively: anything but a small regular
file (a FIFO, a symlink, a device, a reparse point, more than :data:`ACTIVITY_MAX_BYTES`) is
treated as no report.

Where a lock cannot be taken at all: ``<home>.lock`` cannot be created (a home at a
volume root, whose parent is not writable; a read-only volume; a planted symlink, which is never
followed), or the filesystem has no working ``flock`` (some network filesystems: ``ENOTSUP``,
``ENOLCK``). The other lock then still excludes a second service, and :attr:`HomeLock.problems`
says what was skipped. If neither can be taken, :class:`HomeLockUnavailable` is raised; the
server then serves without the guarantee, as it did before the lock existed, after a
one-line warning (project writes on such a filesystem still go through the project lock).
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from aeroforge.portable import locks as _locks
from aeroforge.portable.procs import process_alive, process_start_time
from aeroforge.project.fsutil import replace, retry_sharing, unlink_shared
from aeroforge.textsafe import printable

__all__ = ["ACTIVITY_MAX_BYTES", "BUSY_WAIT_CEILING_S", "HEARTBEAT_S", "PROGRESS_STALE_S",
           "Activity", "HomeInUseError", "HomeLock", "HomeLockUnavailable", "activity_path",
           "describe", "lock_path"]

#: How often, at most, a holder that reports its work rewrites ``<home>.lock.activity``
#: (only after its work reported progress) [s]
HEARTBEAT_S = 2.0
#: Stale: the holder's work reported no progress for this long (its process may be alive but
#: stuck, e.g. in I/O on a dead network share); a waiter then gives up [s]
PROGRESS_STALE_S = 120.0
#: The longest a waiter waits for a holder whose work keeps making progress, in all [s]
BUSY_WAIT_CEILING_S = 3600.0
#: An activity file larger than this is not one (a planted file): treated as no report
ACTIVITY_MAX_BYTES = 4096
ACTIVITY_FORMAT = "aeroforge.home-activity"
#: what each kind of work is called in messages
_KINDS = {"restore": "restoring backup", "migration": "migrating the data folder"}

#: ``flock`` errors that mean "this filesystem does not lock", not "someone holds it"
_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOLCK, errno.EINVAL, errno.ENOSYS}


class HomeInUseError(RuntimeError):
    """Another process holds the home's lock. ``activity`` is what that holder last reported
    doing (:meth:`HomeLock.activity`; ``None`` if it reported nothing), with ``"state"``
    ``"running"`` (it was still making progress when the wait ended at its ceiling) or
    ``"stale"`` (its work made no progress for :data:`PROGRESS_STALE_S`)."""

    def __init__(self, message: str, activity: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.activity = activity


class HomeLockUnavailable(OSError):
    """Neither lock can be taken on this home; ``strerror`` is a one-line reason.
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
    """One line for an activity record: ``restoring backup: 1200 of 20000 files`` (control
    characters escaped: the record is read from a file anyone could have written)."""
    step = printable(activity.get("step") or _KINDS.get(str(activity.get("kind")), "working"))
    done, total = activity.get("done"), activity.get("total")
    if (type(done) is int and type(total) is int and total > 0):
        return f"{step}: {done} of {total} files"
    return step


def _is_pid(v: object) -> bool:
    return type(v) is int and v > 0  # never a bool


class Activity:
    """The progress report of a holder's long work (:meth:`HomeLock.activity`). Each
    :meth:`update` is progress and advances the counter; a daemon thread writes the file when
    the counter has moved, at most every ``interval_s``."""

    def __init__(self, path: Path, kind: str, interval_s: float) -> None:
        self.path = path
        self.kind = kind
        self.step: str | None = None
        self.done: int | None = None
        self.total: int | None = None
        self._interval = interval_s
        self._progress = 0  # advanced by update() only
        self._written = -1  # the counter in the file
        self._stop = threading.Event()
        self._pid = os.getpid()
        self._started = process_start_time()
        self._thread = threading.Thread(target=self._run, name="aeroforge-home-heartbeat",
                                        daemon=True)

    def update(self, step: str | None = None, done: int | None = None,
               total: int | None = None) -> None:
        """Report progress (a file done, a chunk copied) and what the work is at now
        (``done``/``total`` files, ``None`` where the step has no count); the next write
        carries it. Every call is progress."""
        self.step, self.done, self.total = step, done, total
        self._progress += 1

    def beat(self) -> None:
        """Write the activity file now if the counter moved since the last write: a new
        temporary file (``mkstemp``: a random name, ``O_EXCL``, never through a symlink), then
        a rename that waits out a Windows sharing conflict with a waiter reading the file
        (:func:`aeroforge.project.fsutil.replace`, #163). A failure is ignored: the file is a
        hint, and the next beat tries again."""
        progress = self._progress
        if progress == self._written:
            return
        doc = {"format": ACTIVITY_FORMAT, "pid": self._pid, "started": self._started,
               "kind": self.kind, "step": self.step, "done": self.done, "total": self.total,
               "seq": progress}
        try:
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=_tmp_prefix(self.path),
                                       suffix=".tmp")
        except OSError:
            return
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(json.dumps(doc).encode("utf-8"))
            replace(tmp, self.path)
            self._written = progress
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(tmp)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self.beat()

    def start(self) -> None:
        self._progress += 1  # starting is progress: the first write
        self.beat()
        self._thread.start()

    def stop(self) -> None:
        """End the reports and remove the file (before the lock is released: a waiter keeps
        its last view for :data:`PROGRESS_STALE_S`, so it does not give up in the moment
        between the two)."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()
        with contextlib.suppress(OSError):
            unlink_shared(self.path)  # a waiter may be reading it (Windows, #163)


def _tmp_prefix(path: Path) -> str:
    return f".{path.name}."


def _read_activity(path: Path) -> tuple[bytes, float] | None:
    """The bytes and mtime of the activity file if it is a small regular file; ``None`` for
    anything else (missing, a symlink, a FIFO or device, a Windows reparse point, larger than
    :data:`ACTIVITY_MAX_BYTES`). Never blocks (``O_NONBLOCK``) and never follows a link
    (``lstat`` first, then ``O_NOFOLLOW`` where it exists, then ``fstat`` of what was opened).
    On Windows an open that meets the holder's rename of the file is retried
    (:func:`aeroforge.project.fsutil.retry_sharing`, #163), so a report being replaced is read
    whole rather than missed; one that stays in the way is ``None`` (the waiter keeps its last
    view)."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        return None  # 0x400: FILE_ATTRIBUTE_REPARSE_POINT (Windows)
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
             | getattr(os, "O_BINARY", 0))
    try:
        fd = retry_sharing(lambda: os.open(path, flags))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > ACTIVITY_MAX_BYTES:
            return None
        data = os.read(fd, ACTIVITY_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return (None if len(data) > ACTIVITY_MAX_BYTES else (data, st.st_mtime))


def _remove_leftovers(activity: Path) -> None:
    """After taking the lock: remove a killed holder's activity file and its temporary files
    (regular files only, owned by this user on POSIX; a link is never followed)."""
    with contextlib.suppress(OSError):  # whatever it is: unlink never follows a link
        unlink_shared(activity, missing_ok=True)  # a waiter may be reading it (#163)
    prefix = _tmp_prefix(activity)
    try:
        names = [n for n in os.listdir(activity.parent)
                 if n.startswith(prefix) and n.endswith(".tmp")]
    except OSError:
        return
    uid = os.getuid() if hasattr(os, "getuid") else None
    for n in names:
        q = activity.parent / n
        try:
            st = os.lstat(q)
            if stat.S_ISREG(st.st_mode) and (uid is None or st.st_uid == uid):
                unlink_shared(q)
        except OSError:
            pass


class _Watch:
    """A waiter's view of the holder's reports: the last record read and when (on the
    waiter's monotonic clock) its progress counter last changed."""

    def __init__(self, path: Path, stale_s: float) -> None:
        self.path = path
        self.stale_s = stale_s
        self.doc: dict[str, Any] | None = None
        self.changed = 0.0  # monotonic time of the last progress seen
        self.seen_change = False  # new progress since the last poll

    def poll(self, now: float) -> None:
        got = _read_activity(self.path)
        if got is None:
            return  # gone, being replaced or not a report: keep the last view
        try:
            doc = json.loads(got[0].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(doc, dict) or doc.get("format") != ACTIVITY_FORMAT \
                or not _is_pid(doc.get("pid")):
            return
        key = (doc.get("pid"), doc.get("seq"))
        if self.doc is not None and key == (self.doc.get("pid"), self.doc.get("seq")):
            return
        if self.doc is None:  # first sight: as old as the file (written after progress)
            self.changed = now - max(0.0, time.time() - got[1])
        else:
            self.changed = now
        self.doc = doc
        self.seen_change = True

    def holder_alive(self) -> bool:
        if self.doc is None:
            return False
        pid, started = self.doc.get("pid"), self.doc.get("started")
        return (_is_pid(pid) and pid != os.getpid()
                and process_alive(pid, started if type(started) is float else None))

    def fresh(self, now: float) -> bool:
        """The holder's work is making progress: progress within ``stale_s``, from a live
        process."""
        return self.doc is not None and now - self.changed <= self.stale_s and self.holder_alive()

    def record(self, state: str) -> dict[str, Any] | None:
        if self.doc is None:
            return None
        d = self.doc
        step = d.get("step")
        return {"kind": printable(d.get("kind")), "pid": d.get("pid"),
                "step": printable(step) if step is not None else None,
                "done": d.get("done") if type(d.get("done")) is int else None,
                "total": d.get("total") if type(d.get("total")) is int else None,
                "progress": describe(d), "state": state}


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
        past ``wait_s`` while it is alive and its work makes progress (progress within
        ``stale_s``, default :data:`PROGRESS_STALE_S`), up to ``ceiling_s`` in all (default
        :data:`BUSY_WAIT_CEILING_S`); ``on_activity(record)`` is called for each new
        report of progress seen (``record`` as :attr:`HomeInUseError.activity`).

        Raises :class:`HomeInUseError` if a lock stays taken and :class:`HomeLockUnavailable`
        if neither can be taken at all."""
        home = Path(home).expanduser().resolve()
        path = lock_path(home)
        watch = _Watch(activity_path(home), PROGRESS_STALE_S if stale_s is None else stale_s)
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
                contended = False
                while True:
                    try:
                        ok = _try_lock(fd)
                    except OSError as e:
                        # Some filesystems reject flock on read-only directory
                        # descriptors. Never mistake contention for lack of
                        # support or let an I/O error authorize an unlocked home.
                        if (kind == "dir" and not contended and e.errno in (errno.EBADF, errno.EIO)
                                and held and held[0][0] == "file"
                                and os.path.samestat(os.fstat(held[0][1]), path.lstat())):
                            problems.append(f"cannot lock the home directory {home}: {_reason(e)}")
                            break
                        if e.errno not in _UNSUPPORTED:
                            raise
                        problems.append(f"the filesystem of {path if kind == 'file' else home} "
                                        f"does not support locks: {_reason(e)}")
                        break
                    if ok:
                        held.append((kind, fd))
                        break
                    contended = True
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
            _remove_leftovers(watch.path)  # a killed holder's report: not ours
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
        while the block runs, so waiters wait for it while it makes progress (:meth:`acquire`):
        call :meth:`Activity.update` for each bit of progress; the file is written after
        progress, at most every ``interval_s`` (default :data:`HEARTBEAT_S`), and removed when
        the block ends."""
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
        f"{what} and has made no progress for {now - watch.changed:.0f} s; if it does "
        "not finish, end it, then try again", watch.record("stale"))


def _holder(path: Path) -> str:
    try:
        pid = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        pid = ""
    return f"PID {pid}" if pid.isdigit() else "unknown process"
