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

Windows (DECISIONS D-018, issue #25; **not yet exercised on a Windows machine**): the child is
started with ``CREATE_NEW_PROCESS_GROUP`` and killed with ``taskkill /F /T`` (whole process
tree); ``timeout_s``, cancellation and the RSS watchdog (``tasklist``) work the same way;
``cpu_seconds`` and ``address_space_bytes`` are not applied (Job Objects not implemented) and
this is recorded in :attr:`SubprocessResult.limit_notes`. Executables are found with their
``PATHEXT`` suffix (``avl.exe``).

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


_IS_WINDOWS = sys.platform == "win32"


def _exe_names(name: str) -> list[str]:
    """``name`` plus, on Windows, ``name`` with each ``PATHEXT`` suffix (``avl.exe``).

    On Windows the suffixed names come first and the bare name last (round-2 note W2): an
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

    Cached per process by ``(path, st_ino, st_dev, st_size, st_mtime_ns, st_ctime_ns)``; the
    file is hashed once per distinct key (AVL 3.52, 0.76 MB: 0.5 ms; a cache hit: 7 µs).
    """
    p = str(path)
    st = os.stat(p)
    key = (p, st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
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
    """Programs a wrapper *script* at ``path`` runs, with their SHA-256 (round-4 nit K1-n).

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
        if _IS_WINDOWS:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            # "avl.exe","1234","Console","1","12,345 K". The group separator is the locale's:
            # ",", ".", a space, a no-break space (U+00A0, e.g. fr-FR) or a narrow no-break
            # space (U+202F) (round-2 note W1); keep the ASCII digits only.
            field_ = out.splitlines()[0].rsplit('","', 1)[-1]
            digits = re.sub(r"[^0-9]", "", field_)
            return int(digits) * 1024 if digits else None
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=2
        ).stdout.strip()
        return int(out) * 1024 if out else None  # ps reports KiB on macOS and Linux
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def _kill_group(proc: subprocess.Popen[str], grace_s: float) -> None:
    if _IS_WINDOWS:  # pragma: no cover - exercised only on Windows
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                       timeout=30)
        try:
            proc.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return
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

    The child is started in a new session (POSIX) or process group (Windows) so the whole
    process tree can be killed. ``stdin_text`` is written to ``cwd/stdin.txt`` and connected as
    the child's standard input, and stdout/stderr are captured to ``stdout.txt``/``stderr.txt``
    in ``cwd``, so no pipe can dead-lock and the timeout always applies.

    Returns a :class:`SubprocessResult`; it does not raise on non-zero exit, timeout or cancel —
    the adapter decides how to map those (typically to :class:`SolverTimeoutError` /
    :class:`SolverCancelledError`).
    """
    limits = limits or RunLimits()
    cancel = cancel or CancelToken()
    cwd = Path(cwd)
    argv = [os.fspath(a) for a in args]
    out_path, err_path = cwd / "stdout.txt", cwd / "stderr.txt"
    in_path = cwd / "stdin.txt"
    if stdin_text is not None:
        # newline="" keeps "\n" line ends on every platform (the solvers read LF fine).
        with open(in_path, "w", newline="") as fi:
            fi.write(stdin_text)
    t0 = time.monotonic()
    timed_out = cancelled = rss_exceeded = False
    win_notes: list[str] = []
    notes_r = notes_w = -1
    if _IS_WINDOWS:  # pragma: no cover - exercised only on Windows
        popen_kw: dict = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        for label, val in (("RLIMIT_CPU", limits.cpu_seconds),
                           ("RLIMIT_AS", limits.address_space_bytes)):
            if val is not None:
                win_notes.append(f"{label} not applied: not available on Windows "
                                 "(Job Objects not implemented, issue #25)")
    else:
        notes_r, notes_w = os.pipe()
        popen_kw = {"start_new_session": True,
                    "preexec_fn": _make_preexec(limits.cpu_seconds, limits.address_space_bytes,
                                                notes_w)}
    stdin_f = open(in_path) if stdin_text is not None else None
    try:
        with open(out_path, "w") as fo, open(err_path, "w") as fe:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=stdin_f if stdin_f is not None else subprocess.DEVNULL,
                stdout=fo,
                stderr=fe,
                text=True,
                env=dict(env) if env is not None else None,
                **popen_kw,
            )
            if notes_w >= 0:
                os.close(notes_w)
            timed_out, cancelled, rss_exceeded = _supervise(
                proc, t0, limits, cancel, poll_interval_s, kill_grace_s)
    finally:
        if stdin_f is not None:
            stdin_f.close()
    wall = time.monotonic() - t0
    notes = list(win_notes)
    if notes_r >= 0:
        with os.fdopen(notes_r) as fn:
            notes += [line.strip() for line in fn.read().splitlines() if line.strip()]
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


def _supervise(proc: subprocess.Popen[str], t0: float, limits: RunLimits, cancel: CancelToken,
               poll_interval_s: float, kill_grace_s: float) -> tuple[bool, bool, bool]:
    """Poll the child; kill its process tree on cancel, timeout or RSS excess."""
    timed_out = cancelled = rss_exceeded = False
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
    return timed_out, cancelled, rss_exceeded
