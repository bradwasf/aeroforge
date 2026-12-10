"""Subprocess measurement: wall time, CPU time, peak RSS of the process tree, load samples.

Peak RSS is the maximum over samples of the *sum* of RSS of the root process and all its live
descendants (psutil, period ``sample_s``). Short-lived spikes between samples can be missed, so
on POSIX the child is reaped with ``wait4`` and its kernel ``ru_maxrss`` (largest single process
among it and its waited-for descendants) is also taken; the reported ``peak_rss_bytes`` is the
larger of the two (``peak_rss_sampled_bytes`` keeps the tree sum). CPU time is the exact
``wait4`` rusage (child + waited-for descendants) on POSIX; elsewhere it is the last psutil
reading of each process (``cpu_time_method`` says which).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from aeroforge_bench.machine import load_avg

try:  # POSIX only
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]


@dataclass
class Measurement:
    """Outcome of one measured subprocess."""

    wall_s: float
    cpu_s: float | None
    cpu_time_method: str
    peak_rss_bytes: int
    peak_rss_sampled_bytes: int
    exit_code: int | None
    status: str  # ok | failed | timeout | oom
    stdout: str
    stderr_tail: str
    load_samples: list[float] = field(default_factory=list)


def _maxrss_bytes(ru_maxrss: int) -> int:
    # Linux reports KiB, macOS bytes.
    return ru_maxrss if sys.platform == "darwin" else ru_maxrss * 1024


def _tree(proc: psutil.Process) -> list[psutil.Process]:
    try:
        return [proc, *proc.children(recursive=True)]
    except psutil.Error:
        return [proc]


def _wait(proc: subprocess.Popen[str], timeout_s: float) -> tuple[bool, Any]:
    """Wait for ``proc``; return (timed_out, rusage-or-None). POSIX uses ``wait4`` so the
    child's own rusage (CPU time, ``ru_maxrss`` of it and its waited-for descendants) is exact."""
    deadline = time.perf_counter() + timeout_s
    if resource is None or not hasattr(os, "wait4"):  # pragma: no cover - Windows
        try:
            proc.wait(timeout=timeout_s)
            return False, None
        except subprocess.TimeoutExpired:
            return True, None
    delay = 0.0005
    while True:
        pid, status, ru = os.wait4(proc.pid, os.WNOHANG)
        if pid == proc.pid:
            proc.returncode = os.waitstatus_to_exitcode(status)
            return False, ru
        if time.perf_counter() > deadline:
            return True, None
        time.sleep(delay)
        delay = min(delay * 2, 0.01)


def run_measured(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout_s: float = 3600.0,
    sample_s: float = 0.02,
    load_sample_s: float = 5.0,
) -> Measurement:
    """Run ``cmd`` and measure it. Never raises on non-zero exit; reports it in ``status``."""
    full_env = {**os.environ, **(env or {})}
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=full_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    ps = psutil.Process(proc.pid)
    peak = 0
    cpu_seen: dict[int, float] = {}
    loads: list[float] = [load_avg()[0]]
    stop = threading.Event()
    streams: dict[str, str] = {}

    def reader(name: str, f: Any) -> None:
        streams[name] = f.read()

    def sampler() -> None:
        nonlocal peak
        last_load = time.perf_counter()
        while not stop.is_set():
            total = 0
            for p in _tree(ps):
                try:
                    with p.oneshot():
                        total += p.memory_info().rss
                        ct = p.cpu_times()
                        cpu_seen[p.pid] = ct.user + ct.system
                except psutil.Error:
                    continue
            peak = max(peak, total)
            now = time.perf_counter()
            if now - last_load >= load_sample_s:
                loads.append(load_avg()[0])
                last_load = now
            stop.wait(sample_s)

    threads = [
        threading.Thread(target=reader, args=("out", proc.stdout), daemon=True),
        threading.Thread(target=reader, args=("err", proc.stderr), daemon=True),
        threading.Thread(target=sampler, daemon=True),
    ]
    for th in threads:
        th.start()
    timed_out, ru = _wait(proc, timeout_s)
    status = "ok"
    if timed_out:
        for p in reversed(_tree(ps)):
            try:
                p.kill()
            except psutil.Error:
                pass
        _, ru = _wait(proc, 60.0)
        status = "timeout"
    wall = time.perf_counter() - t0
    stop.set()
    for th in threads:
        th.join(timeout=10)
    loads.append(load_avg()[0])
    out, err = streams.get("out", ""), streams.get("err", "")
    code = proc.returncode
    if status == "ok" and code != 0:
        # SIGKILL (-9 / 137) without a timeout is how the kernel OOM killer (and a container
        # memory limit) terminates a process; the other markers are allocation-failure messages.
        oom = code in (-9, 137) or any(
            s in err for s in ("MemoryError", "memory allocation", "Cannot allocate memory")
        )
        status = "oom" if oom else "failed"
    sampled_peak = peak
    if ru is not None:
        cpu: float | None = ru.ru_utime + ru.ru_stime
        method = "wait4_rusage"
        peak = max(peak, _maxrss_bytes(ru.ru_maxrss))
    else:  # pragma: no cover - Windows
        cpu = sum(cpu_seen.values()) if cpu_seen else None
        method = "psutil_last_sample"
    return Measurement(
        wall_s=wall,
        cpu_s=cpu,
        cpu_time_method=method,
        peak_rss_bytes=peak,
        peak_rss_sampled_bytes=sampled_peak,
        exit_code=code,
        status=status,
        stdout=out,
        stderr_tail=err[-2000:],
        load_samples=loads,
    )


def dir_size_bytes(path: Path) -> int:
    """Apparent size of all regular files under ``path`` (symlinks not followed)."""
    total = 0
    if path.is_file():
        return path.stat().st_size
    for root, _dirs, files in os.walk(path):
        for f in files:
            fp = Path(root, f)
            try:
                if not fp.is_symlink():
                    total += fp.stat().st_size
            except OSError:
                continue
    return total
