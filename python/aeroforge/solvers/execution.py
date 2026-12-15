"""Execution context, cancellation, per-run work directories and the subprocess runner.

Resource limits — what actually works (measured on macOS 27.2 / arm64, Python 3.13, and
by POSIX semantics on Linux):

* ``cpu_seconds`` → ``RLIMIT_CPU`` set in the child before ``exec``. Enforced on macOS and
  Linux: the kernel sends ``SIGXCPU`` when the soft limit is reached (observed exit status
  ``-24`` after 1.0 s CPU for a busy loop with a 1 s limit).
* ``address_space_bytes`` → ``RLIMIT_AS``. Enforced on Linux. **On macOS ``setrlimit``
  rejects** ``RLIMIT_AS``, ``RLIMIT_DATA`` and ``RLIMIT_RSS`` with
  ``ValueError('current limit exceeds maximum limit')`` (observed); the child therefore
  cannot be memory-capped by rlimit. The runner reports this in
  :attr:`SubprocessResult.limit_notes`; use ``max_rss_bytes`` there.
* ``max_rss_bytes`` → a **poll-based resident-set watchdog** (every ``max(poll_interval_s,
  0.1)`` s) that kills the run when the summed resident set of the child **and its
  descendants** exceeds the limit (psutil, :class:`aeroforge.portable.limits.TreeMonitor`;
  without psutil the direct child only, via ``ps -o rss=`` or ``tasklist``). It can
  overshoot between samples; :attr:`SubprocessResult.peak_rss_bytes` is the largest sample.
* Wall-clock ``timeout_s`` and cooperative cancellation are enforced by the parent, which
  kills the whole process group (``start_new_session=True`` → ``os.killpg``) with ``SIGTERM``
  and, after ``kill_grace_s``, ``SIGKILL``. Input given as ``stdin_text`` is written from a
  background thread, so these limits also apply while a child is not reading its stdin.
* Processes left in the group when the leader exits **normally** are killed too (``SIGKILL``)
  before the call returns; the leader is reaped only afterwards, so the group ID cannot have
  been recycled (see "Process-tree control" below).
* Each child is reported to :func:`aeroforge.portable.limits.process_started` (and
  ``process_ended``): in the supervised server the reaper kills its tree if the server itself
  is killed while it runs (issue #120).
* Windows: the child joins a Job Object
  (:class:`aeroforge.portable.limits.WinJob`) with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``;
  ``cpu_seconds`` becomes the job's ``PerProcessUserTimeLimit`` (user-mode time only, unlike
  ``RLIMIT_CPU``'s user + system) and ``address_space_bytes`` its ``ProcessMemoryLimit``
  (committed private memory, not address space: allocations beyond it fail inside the
  solver). ``max_rss_bytes`` uses the same psutil watchdog as POSIX (working sets). The job is
  terminated on every exit path, after a ``CTRL_BREAK_EVENT`` grace period on timeout or
  cancellation.
* Executables are found with their ``PATHEXT`` suffix first on Windows (``avl.exe``), see
  :func:`find_executable`.

In-process adapters cannot be pre-empted safely; they must call
:meth:`CancelToken.raise_if_cancelled` between solver invocations (e.g. between sweep points)
and check :meth:`ExecutionContext.check_deadline`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeroforge.portable.files import change_time_ns
from aeroforge.portable.limits import (
    TreeMonitor,
    WinJob,
    apply_rlimits,
    kill_tree,
    plan_limits,
    process_ended,
    process_started,
)
from aeroforge.solvers.base import SolverCancelledError, SolverTimeoutError


class CancelToken:
    """Thread-safe cooperative cancellation flag."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise SolverCancelledError("run cancelled")


@dataclass(frozen=True)
class RunLimits:
    """Per-run limits. ``None`` disables a limit.

    Parameters
    ----------
    timeout_s : float | None
        Wall-clock limit [s].
    cpu_seconds : int | None
        CPU-time limit for subprocesses [s] (``RLIMIT_CPU``).
    address_space_bytes : int | None
        Virtual-memory limit for subprocesses [bytes] (``RLIMIT_AS``; Linux only, see module doc).
    max_rss_bytes : int | None
        Poll-based resident-set watchdog for subprocesses [bytes] (works on macOS and Linux).
    """

    timeout_s: float | None = 600.0
    cpu_seconds: int | None = None
    address_space_bytes: int | None = None
    max_rss_bytes: int | None = None


@dataclass
class ExecutionContext:
    """Everything an adapter's ``run`` may use: a private work directory, limits and a cancel flag."""

    workdir: Path
    limits: RunLimits = field(default_factory=RunLimits)
    cancel: CancelToken = field(default_factory=CancelToken)
    started_at: float = field(default_factory=time.monotonic)

    def elapsed_s(self) -> float:
        return time.monotonic() - self.started_at

    def check_deadline(self) -> None:
        """Raise if cancelled or if the wall-clock budget is exhausted (in-process adapters)."""
        self.cancel.raise_if_cancelled()
        t = self.limits.timeout_s
        if t is not None and self.elapsed_s() > t:
            raise SolverTimeoutError(f"wall-clock limit {t} s exceeded ({self.elapsed_s():.2f} s)")


def repo_root() -> Path | None:
    """Locate the repository root (directory holding ``pyproject.toml`` and ``Cargo.toml``).

    ``AEROFORGE_REPO_ROOT`` overrides discovery. Returns ``None`` for an installed (non-source)
    package.
    """
    env = os.environ.get("AEROFORGE_REPO_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "Cargo.toml").is_file():
            return parent
    return None


def tools_dir() -> Path | None:
    """Project-local directory for external solver binaries (``<repo>/.tools``; ARCHITECTURE).

    ``AEROFORGE_TOOLS_DIR`` overrides it.
    """
    env = os.environ.get("AEROFORGE_TOOLS_DIR")
    if env:
        return Path(env).resolve()
    root = repo_root()
    return root / ".tools" if root is not None else None


_IS_WINDOWS = sys.platform == "win32"


def _exe_names(name: str) -> list[str]:
    """``name`` plus, on Windows, ``name`` with each ``PATHEXT`` suffix (``avl.exe``).

    On Windows the suffixed names come first and the bare name last: an
    extensionless file next to ``avl.exe`` (e.g. a POSIX build or a shell wrapper copied into
    ``.tools/bin``) cannot be started by ``CreateProcess``. ``PATHEXT`` is ``;``-separated on
    Windows whatever ``os.pathsep`` is in the calling process.
    """
    if not _IS_WINDOWS or Path(name).suffix:
        return [name]
    exts = os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(";")
    return [name + e.strip().lower() for e in exts if e.strip()] + [name]


def find_executable(name: str, *, extra_dirs: Sequence[Path] = ()) -> Path | None:
    """Find an external solver executable.

    Search order: ``extra_dirs``; ``<tools>/bin``; ``<tools>/<name>/bin``; ``<tools>/<name>``;
    then ``PATH``. Only regular executable files are returned. On Windows the ``PATHEXT``
    suffixes (``avl.exe``) are tried before the bare name in each directory.
    """
    candidates: list[Path] = list(extra_dirs)
    td = tools_dir()
    if td is not None:
        candidates += [td / "bin", td / name / "bin", td / name]
    for d in candidates:
        for nm in _exe_names(name):
            p = d / nm
            if p.is_file() and os.access(p, os.X_OK):
                return p.resolve()
    found = shutil.which(name)
    return Path(found).resolve() if found else None


#: Per-process cache of executable digests, keyed by everything ``stat`` says about the file
#: (path, inode, device, size, mtime_ns, ctime_ns): replacing, rebuilding or touching the
#: binary changes the key, so a stale digest is never returned (same rule as the model-graph
#: solver identity).
_SHA_CACHE: dict[tuple[str, int, int, int, int, int], str] = {}
_SHA_LOCK = threading.Lock()


def executable_sha256(path: Path | str) -> str:
    """SHA-256 (hex) of the file that would be executed at ``path`` (symlinks followed).

    Cached per process by ``(path, st_ino, st_dev, st_size, st_mtime_ns, change time)`` (the
    change time is ``st_ctime_ns``, NTFS ``ChangeTime`` on Windows: :mod:`aeroforge.portable.files`); the
    file is hashed once per distinct key (AVL 3.52, 0.76 MB: 0.5 ms; a cache hit: 7 µs).
    """
    p = str(path)
    st = os.stat(p)
    key = (p, st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, change_time_ns(p, st))
    with _SHA_LOCK:
        hit = _SHA_CACHE.get(key)
    if hit is not None:
        return hit
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _SHA_LOCK:
        _SHA_CACHE[key] = digest
    return digest


#: Absolute paths named in a script (quoted or not), for :func:`script_targets`.
_ABS_PATH = re.compile(r"""(?<![\w$.~-])(/[^\s"'`;|&<>()$]+)""")


def script_targets(path: Path | str, limit: int = 16) -> list[tuple[str, str]]:
    """Programs a wrapper *script* at ``path`` runs, with their SHA-256.

    A file starting with ``#!`` is read (first 64 KiB); every absolute path in it that names an
    existing executable regular file, other than the ``#!`` interpreter, is returned as
    (path, :func:`executable_sha256`), in order of appearance, at most ``limit``. A binary
    returns ``[]``. This is a textual heuristic: a script that builds its target's path at run
    time is identified by its own digest only (which still changes when the script does).
    """
    p = Path(path)
    try:
        with open(p, "rb") as f:
            head = f.read(65536)
    except OSError:
        return []
    if not head.startswith(b"#!"):
        return []
    text = head.decode("utf-8", errors="replace")
    first, _, rest = text.partition("\n")
    interp = first[2:].strip().split()[0] if first[2:].strip() else ""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in _ABS_PATH.finditer(rest):
        cand = m.group(1)
        if cand in seen or cand == interp:
            continue
        seen.add(cand)
        q = Path(cand)
        if q.is_file() and os.access(q, os.X_OK):
            out.append((cand, executable_sha256(q)))
            if len(out) >= limit:
                break
    return out


def make_run_dir(project_dir: Path | str, adapter_id: str, run_id: str | None = None) -> Path:
    """Create a fresh per-run work directory ``<project>/runs/<adapter_id>/<run_id>``.

    ``run_id`` defaults to ``<UTC timestamp>-<8 hex>``. Raises ``FileExistsError`` if it exists,
    so two runs never share a directory.
    """
    if run_id is None:
        run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8]
    safe = adapter_id.replace("/", "_").replace("..", "_")
    d = Path(project_dir) / "runs" / safe / run_id
    d.mkdir(parents=True, exist_ok=False)
    return d


@dataclass(frozen=True)
class OutputLimit:
    """Bounded capture of a child's standard output (issue #235).

    With an ``OutputLimit``, :func:`run_subprocess` reads stdout from a pipe as it is written
    instead of capturing it to ``stdout.txt``: it keeps the first ``head_bytes`` and the last
    ``tail_bytes`` (the rest is counted and discarded, so memory and disk stay bounded
    whatever the child writes), stops the process once it has written more than
    ``max_bytes`` (the byte budget), and passes each complete line to ``stop_on``, which stops
    the process by returning True (for example when a solver reports a diverged state).
    Reading ends at a stop: the child, which is then terminated, blocks on the full pipe or
    gets ``EPIPE``/``SIGPIPE``, so what it writes after the stop is neither read nor counted.
    A stop is reported in :attr:`SubprocessResult.output_stop` and is not an error of the
    runner. stderr is still captured to ``stderr.txt``."""

    max_bytes: int
    head_bytes: int = 1 << 20
    tail_bytes: int = 1 << 20
    stop_on: Callable[[str], bool] | None = None

    def __post_init__(self) -> None:
        if self.max_bytes <= 0 or self.head_bytes < 0 or self.tail_bytes < 0:
            raise ValueError("OutputLimit: max_bytes must be > 0 and head/tail sizes >= 0")


#: Longest line passed to :attr:`OutputLimit.stop_on`; a longer one is passed in pieces.
_MAX_WATCH_LINE = 1 << 16


class BoundedText:
    """The first ``head`` and the last ``tail`` bytes of a stream appended in pieces, with the
    total count; :meth:`text` marks the omitted middle."""

    def __init__(self, head: int, tail: int) -> None:
        self.head_max, self.tail_max = head, tail
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def append(self, data: bytes) -> None:
        self.total += len(data)
        room = self.head_max - len(self.head)
        if room > 0:
            self.head += data[:room]
            data = data[room:]
        if data and self.tail_max:
            self.tail += data
            if len(self.tail) > 2 * self.tail_max:  # amortised trim
                del self.tail[:len(self.tail) - self.tail_max]

    @property
    def omitted(self) -> int:
        return self.total - len(self.head) - min(len(self.tail), self.tail_max)

    def text(self) -> str:
        tail = bytes(self.tail[-self.tail_max:]) if self.tail_max else b""
        mid = (f"\n[... {self.omitted} bytes of output not kept ...]\n".encode()
               if self.omitted else b"")
        return (bytes(self.head) + mid + tail).decode(errors="replace")


class _OutputReader:
    """Drains a child's stdout pipe on a daemon thread under an :class:`OutputLimit`."""

    def __init__(self, fd: int, limit: OutputLimit) -> None:
        self.fd, self.limit = fd, limit
        self.buf = BoundedText(limit.head_bytes, limit.tail_bytes)
        self.stop_reason: str | None = None
        self.stop_event = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, name="stdout-reader", daemon=True)
        self.thread.start()

    def _stop(self, why: str) -> None:
        if self.stop_reason is None:
            self.stop_reason = why
            self.stop_event.set()

    def _run(self) -> None:
        pend = b""
        watch = self.limit.stop_on
        try:
            while True:
                chunk = os.read(self.fd, 1 << 16)
                if not chunk:
                    break
                self.buf.append(chunk)
                if self.buf.total > self.limit.max_bytes:
                    self._stop("max_bytes")
                    break
                if watch is None:
                    continue
                pend += chunk
                lines = pend.split(b"\n")
                pend = lines.pop()
                if len(pend) > _MAX_WATCH_LINE:
                    lines.append(pend)
                    pend = b""
                if any(watch(ln.decode(errors="replace")) for ln in lines):
                    self._stop("stop_on")
                    break
            if pend and watch is not None and self.stop_reason is None \
                    and watch(pend.decode(errors="replace")):
                self._stop("stop_on")
        except BaseException as e:  # reported by join(); the child is stopped meanwhile
            self.error = e
            self._stop("reader_error")
        finally:
            os.close(self.fd)

    def join(self, timeout_s: float) -> None:
        self.thread.join(timeout_s)
        if self.error is not None:
            raise self.error


@dataclass
class SubprocessResult:
    """Outcome of :func:`run_subprocess`."""

    args: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    wall_time_s: float
    timed_out: bool = False
    cancelled: bool = False
    rss_exceeded: bool = False
    limit_notes: list[str] = field(default_factory=list)
    cpu_limit_hit: bool = False
    """Windows: the Job Object's per-process user-time limit explains the abnormal end
    (POSIX reports ``SIGXCPU`` instead, see :attr:`cpu_exceeded`)."""
    peak_rss_bytes: int | None = None
    """Largest sampled resident set of the process tree [bytes]; ``None`` if not sampled."""
    stdout_bytes: int | None = None
    """With an :class:`OutputLimit`: bytes the child wrote to stdout (``stdout`` keeps at most
    the head and tail); ``None`` without one."""
    output_stop: str | None = None
    """With an :class:`OutputLimit`: why the runner stopped the child for its output
    (``"max_bytes"``: the byte budget; ``"stop_on"``: the line watch), else ``None``."""

    @property
    def killed_by_signal(self) -> int | None:
        rc = self.returncode
        return -rc if rc is not None and rc < 0 else None

    @property
    def cpu_exceeded(self) -> bool:
        """True if the CPU-time limit ended the run (``SIGXCPU`` from ``RLIMIT_CPU`` on
        POSIX; the Job Object time limit on Windows)."""
        sigxcpu = getattr(signal, "SIGXCPU", None)
        return self.cpu_limit_hit or (sigxcpu is not None and self.killed_by_signal == sigxcpu)


def _make_preexec(cpu_seconds: int | None, address_space_bytes: int | None, notes_w: int):
    """Build a ``preexec_fn`` applying rlimits in the child; failures are written to fd ``notes_w``.

    ``preexec_fn`` runs between fork and exec and must avoid locks; it only calls
    ``resource.setrlimit`` (:func:`aeroforge.portable.limits.apply_rlimits`) and ``os.write``.
    ``notes_w`` is close-on-exec (``os.pipe`` default), and CPython closes inherited fds only
    after ``preexec_fn`` runs, so the write succeeds and the descriptor does not leak into the
    solver.
    """
    import resource  # noqa: F401 - imported here, before fork, not in the child

    def preexec() -> None:
        for note in apply_rlimits(cpu_seconds, address_space_bytes):
            os.write(notes_w, f"{note}\n".encode())

    return preexec


def _rss_bytes(pid: int) -> int | None:
    try:
        if _IS_WINDOWS:
            # Fallback of the Windows RSS watchdog when psutil is missing (#34).
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            # "avl.exe","1234","Console","1","12,345 K". The group separator is the locale's:
            # ",", ".", a space, a no-break space (U+00A0, e.g. fr-FR) or a narrow no-break
            # space (U+202F); keep the ASCII digits only.
            field_ = out.splitlines()[0].rsplit('","', 1)[-1]
            digits = re.sub(r"[^0-9]", "", field_)
            return int(digits) * 1024 if digits else None
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=2
        ).stdout.strip()
        return int(out) * 1024 if out else None  # ps reports KiB on macOS and Linux
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


# --------------------------------------------------------------------------------------------
# Process-tree control
# --------------------------------------------------------------------------------------------
# POSIX: the child is a session/process-group leader (``start_new_session=True``), so every
# process it forks stays in group ``pgid == child pid`` unless it deliberately calls
# ``setsid``/``setpgid`` (documented limitation: such a process escapes). The leader is **not
# reaped** until the whole group has been killed: a zombie keeps its PID, and POSIX forbids
# reusing a PID while it is still a process-group ID, so ``killpg`` can never hit an unrelated
# group created later with a recycled ID. Leader exit is therefore detected with
# ``waitid(WEXITED | WNOHANG | WNOWAIT)``, which does not reap. This assumes nothing else in
# the host process reaps our child: if SIGCHLD is set to SIG_IGN or SA_NOCLDWAIT, or another
# thread calls ``os.wait()``, the leader can be reaped early (``_leader_exited`` then sees
# ``ChildProcessError``) and a later ``killpg`` could reach a recycled group ID.
#
# Windows: the child is created with ``CREATE_NEW_PROCESS_GROUP`` and assigned to
# a Job Object with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``; ``TerminateJobObject`` kills every
# process in the job (children inherit job membership). Only processes started by this runner
# are in that job.


def _leader_exited(pid: int) -> bool:
    """True once ``pid`` (our child) has exited; the zombie is left in place (not reaped)."""
    try:
        r = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:  # already reaped
        return True
    return r is not None


def _wait_leader(pid: int, timeout_s: float, poll_s: float = 0.01) -> bool:
    end = time.monotonic() + timeout_s
    while True:
        if _leader_exited(pid):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(poll_s)


def _killpg(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        # ESRCH: group empty. EPERM: on macOS killpg on a group whose only member is a zombie
        # leader can report EPERM; nothing of ours is left to signal in either case.
        pass


def _terminate_group(proc: subprocess.Popen[str], grace_s: float) -> None:
    """SIGTERM the group, wait ``grace_s`` for the leader, then SIGKILL whatever remains."""
    _killpg(proc.pid, signal.SIGTERM)
    _wait_leader(proc.pid, grace_s)
    _killpg(proc.pid, signal.SIGKILL)


_WinJob = WinJob  # former name (tests and older adapters)


def _feed_stdin(proc: subprocess.Popen[str], text: str) -> threading.Thread:
    """Write ``text`` to the child's stdin from a daemon thread, then close it.

    The parent's poll loop therefore keeps enforcing timeout / cancel / RSS limits even when the
    child does not read its input and the pipe buffer is full. When the child is killed the
    write fails with ``BrokenPipeError``/``OSError`` and the thread ends.
    """
    stream = proc.stdin
    assert stream is not None

    def go() -> None:
        try:
            stream.write(text)
            stream.close()
        except (BrokenPipeError, OSError, ValueError):
            pass

    th = threading.Thread(target=go, name=f"stdin-{proc.pid}", daemon=True)
    th.start()
    return th


class _NoSink:
    """``stdout=subprocess.PIPE`` in place of an open file (bounded capture)."""

    def __enter__(self) -> int:
        return subprocess.PIPE

    def __exit__(self, *exc: object) -> None:
        return None


def _stdout_sink(path: Path, limit: OutputLimit | None) -> Any:
    return open(path, "w") if limit is None else _NoSink()


def _start_reader(proc: subprocess.Popen[str], limit: OutputLimit) -> _OutputReader:
    stream = proc.stdout
    assert stream is not None
    fd = os.dup(stream.fileno())  # read raw bytes; the text wrapper is closed unused
    stream.close()
    return _OutputReader(fd, limit)


def _stdout_text(path: Path, reader: _OutputReader | None) -> str:
    return path.read_text(errors="replace") if reader is None else reader.buf.text()


def _stdout_facts(reader: _OutputReader | None) -> dict[str, Any]:
    if reader is None:
        return {}
    return {"stdout_bytes": reader.buf.total,
            "output_stop": reader.stop_reason if reader.stop_reason != "reader_error" else None}


def run_subprocess(
    args: Sequence[str | os.PathLike[str]],
    *,
    cwd: Path | str,
    limits: RunLimits | None = None,
    cancel: CancelToken | None = None,
    stdin_text: str | None = None,
    env: Mapping[str, str] | None = None,
    poll_interval_s: float = 0.05,
    kill_grace_s: float = 2.0,
    output_limit: OutputLimit | None = None,
) -> SubprocessResult:
    """Run an external solver in ``cwd`` with timeout, cancellation and resource limits.

    The child is started in a new process group (POSIX session; Windows Job Object) so the whole
    tree it spawns can be killed. stdout and stderr are captured to files inside ``cwd``
    (``stdout.txt``/``stderr.txt``) to avoid pipe dead-locks for chatty solvers, then read back.
    ``stdin_text`` is fed from a background thread, so timeout and cancellation are enforced
    even while the child is not reading. With ``output_limit`` stdout is read from a pipe
    instead, bounded and watched (:class:`OutputLimit`), and ``stdout.txt`` is not written.

    On every exit path — normal exit, timeout, cancellation, RSS limit — processes the child left
    behind in its group (POSIX) or job (Windows) are killed before the call returns. With
    ``max_rss_bytes`` set (psutil watchdog), descendants that left the group themselves
    (``setsid``) and were seen by a sample are killed too; otherwise they are not tracked.

    Returns a :class:`SubprocessResult`; it does not raise on non-zero exit, timeout or cancel —
    the adapter decides how to map those (typically to :class:`SolverTimeoutError` /
    :class:`SolverCancelledError`).
    """
    limits = limits or RunLimits()
    cancel = cancel or CancelToken()
    cwd = Path(cwd)
    argv = [os.fspath(a) for a in args]
    if sys.platform == "win32":  # pragma: no cover - coverage is measured on POSIX only
        return _run_subprocess_windows(argv, cwd, limits, cancel, stdin_text, env,
                                       poll_interval_s, kill_grace_s, output_limit)
    plan = plan_limits(sys.platform, cpu_seconds=limits.cpu_seconds,
                       address_space_bytes=limits.address_space_bytes,
                       max_rss_bytes=limits.max_rss_bytes)
    notes_r, notes_w = os.pipe()
    out_path, err_path = cwd / "stdout.txt", cwd / "stderr.txt"
    t0 = time.monotonic()
    timed_out = cancelled = rss_exceeded = False
    feeder: threading.Thread | None = None
    monitor: TreeMonitor | None = None
    reader: _OutputReader | None = None
    with _stdout_sink(out_path, output_limit) as fo, open(err_path, "w") as fe:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=fo,
            stderr=fe,
            text=True,
            env=dict(env) if env is not None else None,
            start_new_session=True,
            preexec_fn=_make_preexec(limits.cpu_seconds, limits.address_space_bytes, notes_w),
        )
        # the supervised server's reaper kills this tree if the server itself is killed (#120)
        process_started(proc.pid)
        os.close(notes_w)
        try:
            if output_limit is not None:
                reader = _start_reader(proc, output_limit)
            if plan.rss is not None:
                monitor = TreeMonitor(proc.pid, fallback_rss=_rss_bytes)
            if stdin_text is not None:
                feeder = _feed_stdin(proc, stdin_text)
            next_rss_check = t0
            while not _leader_exited(proc.pid):
                now = time.monotonic()
                if cancel.cancelled:
                    cancelled = True
                    _terminate_group(proc, kill_grace_s)
                    break
                if limits.timeout_s is not None and now - t0 > limits.timeout_s:
                    timed_out = True
                    _terminate_group(proc, kill_grace_s)
                    break
                if monitor is not None and limits.max_rss_bytes is not None \
                        and now >= next_rss_check:
                    next_rss_check = now + max(poll_interval_s, 0.1)
                    if monitor.sample().rss_bytes > limits.max_rss_bytes:
                        rss_exceeded = True
                        _terminate_group(proc, kill_grace_s)
                        break
                if reader is not None:
                    if reader.stop_reason is not None:
                        _terminate_group(proc, kill_grace_s)
                        break
                    reader.stop_event.wait(poll_interval_s)  # wakes at once on a stop
                else:
                    time.sleep(poll_interval_s)
        finally:
            # Leader has exited (or was just killed) but is still an unreaped zombie, so its
            # group ID cannot have been recycled: kill any stragglers, then reap.
            if not _leader_exited(proc.pid):  # exception path: make sure it goes down
                _terminate_group(proc, kill_grace_s)
            _killpg(proc.pid, signal.SIGKILL)
            if monitor is not None:  # descendants that left the group (setsid), if seen
                kill_tree(proc.pid, known=monitor.descendants(), include_root=False)
            process_ended(proc.pid)
            proc.wait()
            if feeder is not None:
                feeder.join(timeout=1.0)
            if reader is not None:  # the group is dead: the pipe reaches EOF
                reader.join(timeout_s=max(kill_grace_s, 1.0))
    wall = time.monotonic() - t0
    with os.fdopen(notes_r) as fn:
        notes = [line.strip() for line in fn.read().splitlines() if line.strip()]
    return SubprocessResult(
        args=argv,
        returncode=proc.returncode,
        stdout=_stdout_text(out_path, reader),
        stderr=err_path.read_text(errors="replace"),
        wall_time_s=wall,
        timed_out=timed_out,
        cancelled=cancelled,
        rss_exceeded=rss_exceeded,
        limit_notes=[*plan.notes, *notes],
        peak_rss_bytes=monitor.peak_rss if monitor is not None else None,
        **_stdout_facts(reader),
    )


def _run_subprocess_windows(  # pragma: no cover - exercised only on Windows
    argv: list[str],
    cwd: Path,
    limits: RunLimits,
    cancel: CancelToken,
    stdin_text: str | None,
    env: Mapping[str, str] | None,
    poll_interval_s: float,
    kill_grace_s: float,
    output_limit: OutputLimit | None = None,
) -> SubprocessResult:
    """Windows variant: a Job Object
    kills the tree and carries the CPU-time and committed-memory limits; the resident-set
    watchdog is the psutil process-tree sampler (``tasklist`` for the direct child without
    psutil).

    On timeout or cancellation the child's process group first gets ``CTRL_BREAK_EVENT`` and
    ``kill_grace_s`` to exit (console processes only), then the job is terminated; a child that
    survives ``TerminateJobObject`` + ``TerminateProcess`` for the grace period is reported in
    ``limit_notes`` with ``returncode=None`` instead of raising ``TimeoutExpired``.

    Known gap: a process the child creates in the instant between
    ``CreateProcess`` and ``AssignProcessToJobObject`` would not be in the job. Closing it
    needs the child created suspended and resumed after assignment; ``Popen`` closes the
    primary-thread handle, so resuming would need a Toolhelp32 thread walk (or the
    undocumented ``NtResumeProcess``), and ``PROC_THREAD_ATTRIBUTE_JOB_LIST`` is not exposed by
    ``subprocess``. Resume code risks leaving a child suspended until the timeout, so
    the race is documented instead; solvers do not spawn children that early in practice.
    """
    plan = plan_limits("win32", cpu_seconds=limits.cpu_seconds,
                       address_space_bytes=limits.address_space_bytes,
                       max_rss_bytes=limits.max_rss_bytes)
    notes: list[str] = list(plan.notes)
    if limits.address_space_bytes is not None:
        notes.append("address_space_bytes applied as the Job Object ProcessMemoryLimit "
                     "(committed private memory; allocations beyond it fail in the solver)")
    out_path, err_path = cwd / "stdout.txt", cwd / "stderr.txt"
    t0 = time.monotonic()
    timed_out = cancelled = rss_exceeded = cpu_hit = False
    job = WinJob(limits.cpu_seconds, limits.address_space_bytes)
    feeder: threading.Thread | None = None
    monitor: TreeMonitor | None = None
    reader: _OutputReader | None = None
    next_rss_check = t0
    try:
        with _stdout_sink(out_path, output_limit) as fo, open(err_path, "w") as fe:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=fo,
                stderr=fe,
                text=True,
                env=dict(env) if env is not None else None,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,  # type: ignore[attr-defined]
            )
            try:
                job.assign(proc)
            except OSError as e:
                notes.append(f"job object not applied ({e}); only the direct child is killed "
                             "and the CPU-time and memory limits are not enforced")
            if output_limit is not None:
                reader = _start_reader(proc, output_limit)
            if plan.rss is not None:
                monitor = TreeMonitor(proc.pid, fallback_rss=_rss_bytes)
            if stdin_text is not None:
                feeder = _feed_stdin(proc, stdin_text)
            while True:
                try:
                    proc.wait(timeout=poll_interval_s)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if reader is not None and reader.stop_reason is not None:
                    break  # the job is terminated below
                if cancel.cancelled:
                    cancelled = True
                    break
                now = time.monotonic()
                if limits.timeout_s is not None and now - t0 > limits.timeout_s:
                    timed_out = True
                    break
                if monitor is not None and limits.max_rss_bytes is not None \
                        and now >= next_rss_check:
                    next_rss_check = now + max(poll_interval_s, 0.1)
                    if monitor.sample().rss_bytes > limits.max_rss_bytes:
                        rss_exceeded = True  # no graceful phase, as on POSIX after SIGTERM
                        break
            if (timed_out or cancelled) and proc.poll() is None:
                # Graceful phase, as SIGTERM → grace → SIGKILL on POSIX: CTRL_BREAK_EVENT goes
                # to the child's process group (CREATE_NEW_PROCESS_GROUP above). Windows
                # delivers it only to console processes sharing this process's console, so a
                # failure to send is recorded and the job is terminated at once.
                try:
                    proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT"))  # noqa: B009 - Windows-only name
                except (OSError, ValueError) as e:
                    notes.append(f"graceful stop (CTRL_BREAK_EVENT) not delivered: {e}")
                else:
                    try:
                        proc.wait(timeout=kill_grace_s)
                    except subprocess.TimeoutExpired:
                        pass
            job.terminate()  # every exit path: kill remaining job members
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=max(kill_grace_s, 1.0))
            except subprocess.TimeoutExpired:
                # TerminateJobObject/TerminateProcess are asynchronous; a process blocked in
                # the kernel can outlive the wait. Report it instead of raising.
                notes.append(f"child pid {proc.pid} still running {max(kill_grace_s, 1.0)} s "
                             "after TerminateJobObject + TerminateProcess; exit status unknown")
            if feeder is not None:
                feeder.join(timeout=1.0)
            if reader is not None:
                reader.join(timeout_s=max(kill_grace_s, 1.0))
            if not (timed_out or cancelled or rss_exceeded) and proc.returncode not in (0, None) \
                    and (reader is None or reader.stop_reason is None):
                cpu_hit = job.cpu_limit_hit()
    finally:
        job.close()
    return SubprocessResult(
        args=argv,
        returncode=proc.returncode,
        stdout=_stdout_text(out_path, reader),
        stderr=err_path.read_text(errors="replace"),
        wall_time_s=time.monotonic() - t0,
        timed_out=timed_out,
        cancelled=cancelled,
        rss_exceeded=rss_exceeded,
        limit_notes=notes,
        cpu_limit_hit=cpu_hit,
        peak_rss_bytes=monitor.peak_rss if monitor is not None else None,
        **_stdout_facts(reader),
    )
