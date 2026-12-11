"""Agent CLI processes: own process group, whole-tree kill, bounded stderr.

Every agent process the assistant starts runs in a new session/process group (POSIX) or a new
process group (Windows). :meth:`AgentProcess.kill_tree` stops the agent *and everything it
started* — the MCP server, tool subprocesses — by PID: first the descendants found in the
process table, then the group, SIGTERM followed by SIGKILL after a grace period. Only
processes descended from one we started are ever signalled.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping
from typing import IO, Any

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


class AgentProcess:
    """A started agent CLI. ``stdout`` is read by the driver; stderr is kept (last 16 KiB)
    for error messages only and never logged."""

    def __init__(self, argv: list[str], *, env: Mapping[str, str], cwd: str,
                 stdin: bool = True) -> None:
        kw: dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            kw["start_new_session"] = True
        self.argv = list(argv)
        self.proc = subprocess.Popen(
            argv, env=dict(env), cwd=cwd,
            stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
        self.pid = self.proc.pid
        self._stderr = bytearray()
        self._killed = False
        self._lock = threading.Lock()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _drain_stderr(self) -> None:
        assert self.proc.stderr is not None
        for chunk in iter(lambda: self.proc.stderr.read(4096), b""):  # type: ignore[union-attr]
            with self._lock:
                self._stderr += chunk
                del self._stderr[:-16384]

    @property
    def stderr_tail(self) -> str:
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
        """stdout lines until EOF (a killed process ends the iteration)."""
        assert self.proc.stdout is not None
        yield from iter(self.proc.stdout.readline, b"")

    def wait(self, timeout: float | None = None) -> int | None:
        try:
            return self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    @property
    def killed(self) -> bool:
        return self._killed

    def kill_tree(self, grace: float = 2.0) -> None:
        """Stop the agent and all of its descendants (idempotent)."""
        self._killed = True
        if self.proc.stdin is not None:  # close() still closes when the final flush fails
            with contextlib.suppress(OSError, ValueError):
                self.proc.stdin.close()
        if os.name == "nt":
            with contextlib.suppress(OSError):
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.pid)],
                               capture_output=True, check=False, timeout=10)
            self.wait(grace)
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


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    # a zombie child of another process still "exists"; treat as gone if ps cannot see it
    return True
