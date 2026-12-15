"""Agent CLI processes with bounded stderr and whole-tree cancellation.

On POSIX each agent owns a new session. On Windows each agent starts suspended
and joins its own kill-on-close Job Object before executing any launcher code.
The job retains descendants after intermediate launchers exit. Cancellation
uses the job and the original process handle, never a process-table snapshot.
"""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Iterator, Mapping
from typing import IO, Any

from aeroforge.ai.probe import launch_argv
from aeroforge.portable.limits import WinJob, end_job

log = logging.getLogger("aeroforge.ai")  # its filter makes the text printable

__all__ = ["AgentProcess", "descendants"]


def descendants(pid: int) -> list[int]:
    """PIDs descended from ``pid`` (POSIX ``ps``; empty if unavailable)."""
    if os.name == "nt":
        return []
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True,
                             timeout=5, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    children: dict[int, list[int]] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            children.setdefault(int(parts[1]), []).append(int(parts[0]))
    found: list[int] = []
    stack = [pid]
    while stack:
        for c in children.get(stack.pop(), []):
            if c not in found:
                found.append(c)
                stack.append(c)
    return found


# WinBase.h CREATE_SUSPENDED. Popen closes the primary thread handle, so
# resume through psutil while Popen retains the original process handle.
_CREATE_SUSPENDED = 0x00000004


def _start_windows_agent(argv: list[str], **kw: Any) -> tuple[subprocess.Popen, WinJob]:
    import psutil

    job = WinJob()
    try:
        proc = subprocess.Popen(argv, creationflags=(
            _CREATE_SUSPENDED | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)), **kw)
        try:
            job.assign(proc)
            psutil.Process(proc.pid).resume()
        except BaseException:
            # Assignment or resume failed. Do not leave a suspended launcher.
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=2.0)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            raise
    except BaseException:
        job.close()
        raise
    # Also cover short-lived callers that wait for a clean exit without kill_tree.
    weakref.finalize(proc, job.close)
    return proc, job


class AgentProcess:
    """A started agent CLI. ``stdout`` is read by the driver; stderr is kept (last 16 KiB)
    for error messages only and never logged.

    Both pipes are read by threads, so nothing here ever blocks on EOF: a background process
    the agent left behind (a daemon holding stdout/stderr open) cannot keep a turn alive after
    the agent exited or was killed, and stderr is fully read before it is used to
    decide anything.
    """

    #: After the agent was killed / exited on its own, how long :meth:`lines` waits for more
    #: output before it stops (a descendant may hold stdout open forever). The exit grace is
    #: longer so a busy machine still delivers the agent's last lines.
    KILLED_GRACE_S = 0.5
    EXIT_GRACE_S = 2.0
    #: How long the stderr text waits for its reader once the agent has exited.
    STDERR_SETTLE_S = 5.0

    def __init__(self, argv: list[str], *, env: Mapping[str, str], cwd: str,
                 stdin: bool = True) -> None:
        self.argv = list(argv)
        argv = launch_argv(self.argv, env, sys.platform)
        kw: dict[str, Any] = dict(env=dict(env), cwd=cwd,
                                  stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._stderr = bytearray()
        self._killed = False
        self._lock = threading.Lock()
        self._kill_lock = threading.Lock()
        self._stderr_settled = False
        self._out: queue.Queue[bytes | None] = queue.Queue()
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._job: WinJob | None = None
        if os.name == "nt":
            self.proc, self._job = _start_windows_agent(argv, **kw)
        else:
            self.proc = subprocess.Popen(argv, start_new_session=True, **kw)
        self.pid = self.proc.pid
        try:
            self._stderr_thread.start()
            stdout_thread.start()
        except BaseException:
            # The caller cannot register a half-constructed agent for cleanup.
            # A running reader also keeps self alive, so finalization is too late.
            self.kill_tree()
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            raise

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        try:
            for line in iter(self.proc.stdout.readline, b""):
                self._out.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._out.put(None)

    def _drain_stderr(self) -> None:
        assert self.proc.stderr is not None
        for chunk in iter(lambda: self.proc.stderr.read(4096), b""):  # type: ignore[union-attr]
            with self._lock:
                self._stderr += chunk
                del self._stderr[:-16384]

    def _settle_stderr(self) -> None:
        """Once the agent has exited, wait (bounded) until its stderr has been read."""
        if self._stderr_settled or self.proc.poll() is None:
            return
        if self._stderr_thread.ident is not None:
            self._stderr_thread.join(self.STDERR_SETTLE_S)
        self._stderr_settled = True

    @property
    def stderr_tail(self) -> str:
        self._settle_stderr()
        with self._lock:
            return self._stderr.decode("utf-8", "replace")

    @property
    def stdin(self) -> IO[bytes]:
        assert self.proc.stdin is not None
        return self.proc.stdin

    def write_stdin(self, data: bytes, *, close: bool = False) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.stdin.write(data)
            self.stdin.flush()
            if close:
                self.stdin.close()

    def lines(self) -> Iterator[bytes]:
        """stdout lines until EOF, or until the agent has exited / been killed and no more
        output arrived for a short grace period (whichever comes first)."""
        quiet_since: float | None = None
        while True:
            try:
                item = self._out.get(timeout=0.05)
            except queue.Empty:
                if self._killed or self.proc.poll() is not None:
                    now = time.monotonic()
                    if quiet_since is None:
                        quiet_since = now
                    elif now - quiet_since >= (self.KILLED_GRACE_S if self._killed
                                               else self.EXIT_GRACE_S):
                        return
                continue
            if item is None:
                self._out.put(None)  # later readers end too
                return
            quiet_since = None
            yield item

    def wait(self, timeout: float | None = None) -> int | None:
        try:
            code = self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None
        self._settle_stderr()
        return code

    @property
    def killed(self) -> bool:
        return self._killed

    def kill_tree(self, grace: float = 2.0) -> None:
        """Stop the agent and all of its descendants (idempotent). Returns once they have
        exited, or after the grace periods. Concurrent calls (the turn's watchdog and its
        cleanup) run one after the other, so none returns while another is still waiting
        for the tree it saw."""
        with self._kill_lock:
            self._kill_tree(grace)

    def _kill_tree(self, grace: float) -> None:
        self._killed = True
        if os.name == "nt":
            self._kill_tree_windows(grace)
        if self.proc.stdin is not None:  # close() still closes when the final flush fails
            with contextlib.suppress(OSError, ValueError):
                self.proc.stdin.close()
        if os.name == "nt":
            return
        if self.proc.poll() is not None and not descendants(self.pid):
            # the leader is gone; members of its group may survive
            with contextlib.suppress(OSError):
                os.killpg(self.pid, signal.SIGKILL)
            return
        tree = descendants(self.pid)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in [*tree, self.pid]:
                with contextlib.suppress(OSError):
                    os.kill(pid, sig)
            with contextlib.suppress(OSError):
                os.killpg(self.pid, sig)
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                if self.proc.poll() is not None and not any(_alive(p) for p in tree):
                    return
                time.sleep(0.05)
        self.wait(1.0)

    def _kill_tree_windows(self, grace: float) -> None:
        deadline = time.monotonic() + grace
        job, self._job = self._job, None
        if job is not None:
            try:
                if not end_job(job, grace):
                    log.warning("agent job %s did not confirm exit within %.1f s", self.pid, grace)
            finally:
                job.close()  # KILL_ON_JOB_CLOSE also covers failed termination
        if self.proc.poll() is None:
            with contextlib.suppress(OSError):
                self.proc.kill()  # Popen uses its original Windows handle
        if self.wait(max(0.0, deadline - time.monotonic())) is None:
            log.warning("agent process %s still running after cancellation", self.pid)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    # a zombie child of another process still "exists"; treat as gone if ps cannot see it
    return True
