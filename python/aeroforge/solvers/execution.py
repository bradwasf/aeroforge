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
  :attr:`SubprocessResult.limit_notes` and, if ``max_rss_bytes`` is given, falls back to a
  **poll-based RSS watchdog** (``ps -o rss=`` every ``poll_interval_s``) that kills the
  process group when the child's resident set exceeds the limit. The watchdog samples only
  the direct child and can overshoot between samples.
* Wall-clock ``timeout_s`` and cooperative cancellation are enforced by the parent, which
  kills the whole process group (``start_new_session=True`` → ``os.killpg``) with ``SIGTERM``
  and, after ``kill_grace_s``, ``SIGKILL``.

In-process adapters cannot be pre-empted safely; they must call
:meth:`CancelToken.raise_if_cancelled` between solver invocations (e.g. between sweep points)
and check :meth:`ExecutionContext.check_deadline`.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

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


def find_executable(name: str, *, extra_dirs: Sequence[Path] = ()) -> Path | None:
    """Find an external solver executable.

    Search order: ``extra_dirs``; ``<tools>/bin``; ``<tools>/<name>/bin``; ``<tools>/<name>``;
    then ``PATH``. Only regular executable files are returned.
    """
    candidates: list[Path] = list(extra_dirs)
    td = tools_dir()
    if td is not None:
        candidates += [td / "bin", td / name / "bin", td / name]
    for d in candidates:
        p = d / name
        if p.is_file() and os.access(p, os.X_OK):
            return p.resolve()
    found = shutil.which(name)
    return Path(found).resolve() if found else None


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

    @property
    def killed_by_signal(self) -> int | None:
        rc = self.returncode
        return -rc if rc is not None and rc < 0 else None


def _make_preexec(cpu_seconds: int | None, address_space_bytes: int | None, notes_w: int):
    """Build a ``preexec_fn`` applying rlimits in the child; failures are written to fd ``notes_w``.

    ``preexec_fn`` runs between fork and exec and must avoid locks; it only calls
    ``resource.setrlimit`` and ``os.write``. ``notes_w`` is close-on-exec (``os.pipe`` default),
    and CPython closes inherited fds only after ``preexec_fn`` runs, so the write succeeds and
    the descriptor does not leak into the solver.
    """
    import resource

    def preexec() -> None:
        for kind, label, val in (
            (resource.RLIMIT_CPU, "RLIMIT_CPU", cpu_seconds),
            (resource.RLIMIT_AS, "RLIMIT_AS", address_space_bytes),
        ):
            if val is None:
                continue
            try:
                resource.setrlimit(kind, (int(val), int(val)))
            except (ValueError, OSError) as e:
                os.write(notes_w, f"{label} not applied: {e}\n".encode())

    return preexec


def _rss_bytes(pid: int) -> int | None:
    try:
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=2
        ).stdout.strip()
        return int(out) * 1024 if out else None  # ps reports KiB on macOS and Linux
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _kill_group(proc: subprocess.Popen[str], grace_s: float) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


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
) -> SubprocessResult:
    """Run an external solver in ``cwd`` with timeout, cancellation and resource limits.

    The child is started in a new session so the whole process group can be killed. stdout and
    stderr are captured to files inside ``cwd`` (``stdout.txt``/``stderr.txt``) to avoid pipe
    dead-locks for chatty solvers, then read back.

    Returns a :class:`SubprocessResult`; it does not raise on non-zero exit, timeout or cancel —
    the adapter decides how to map those (typically to :class:`SolverTimeoutError` /
    :class:`SolverCancelledError`).
    """
    if sys.platform == "win32":  # pragma: no cover - project targets macOS/Linux
        raise NotImplementedError("run_subprocess supports POSIX only")
    limits = limits or RunLimits()
    cancel = cancel or CancelToken()
    cwd = Path(cwd)
    argv = [os.fspath(a) for a in args]
    notes_r, notes_w = os.pipe()
    out_path, err_path = cwd / "stdout.txt", cwd / "stderr.txt"
    t0 = time.monotonic()
    timed_out = cancelled = rss_exceeded = False
    with open(out_path, "w") as fo, open(err_path, "w") as fe:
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
        os.close(notes_w)
        if stdin_text is not None:
            assert proc.stdin is not None
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except BrokenPipeError:
                pass
        next_rss_check = t0
        while True:
            try:
                proc.wait(timeout=poll_interval_s)
                break
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            if cancel.cancelled:
                cancelled = True
                _kill_group(proc, kill_grace_s)
                break
            if limits.timeout_s is not None and now - t0 > limits.timeout_s:
                timed_out = True
                _kill_group(proc, kill_grace_s)
                break
            if limits.max_rss_bytes is not None and now >= next_rss_check:
                next_rss_check = now + max(poll_interval_s, 0.1)
                rss = _rss_bytes(proc.pid)
                if rss is not None and rss > limits.max_rss_bytes:
                    rss_exceeded = True
                    _kill_group(proc, kill_grace_s)
                    break
    wall = time.monotonic() - t0
    with os.fdopen(notes_r) as fn:
        notes = [line.strip() for line in fn.read().splitlines() if line.strip()]
    return SubprocessResult(
        args=argv,
        returncode=proc.returncode,
        stdout=out_path.read_text(errors="replace"),
        stderr=err_path.read_text(errors="replace"),
        wall_time_s=wall,
        timed_out=timed_out,
        cancelled=cancelled,
        rss_exceeded=rss_exceeded,
        limit_notes=notes,
    )
