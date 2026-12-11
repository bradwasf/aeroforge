"""Machine, software and load description recorded with every benchmark run."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

import psutil

from aeroforge_bench import LOAD_THRESHOLD_FRACTION

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run(cmd: list[str], cwd: Path | None = None) -> str | None:
    exe = shutil.which(cmd[0])
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def cpu_model() -> str:
    """Human-readable CPU model, from the OS (never guessed)."""
    system = platform.system()
    if system == "Darwin":
        m = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if m:
            return m
    if system == "Linux":
        try:
            text = Path("/proc/cpuinfo").read_text()
        except OSError:
            text = ""
        for key in ("model name", "Hardware", "Model"):
            m = re.search(rf"^{key}\s*:\s*(.+)$", text, re.MULTILINE)
            if m:
                return m.group(1).strip()
        lscpu = _run(["lscpu"])
        if lscpu:
            m = re.search(r"^Model name:\s*(.+)$", lscpu, re.MULTILINE)
            if m:
                vendor = re.search(r"^Vendor ID:\s*(.+)$", lscpu, re.MULTILINE)
                return f"{vendor.group(1).strip() + ' ' if vendor else ''}{m.group(1).strip()}"
    return platform.processor() or "unknown"


def cgroup_limits() -> dict[str, Any]:
    """cgroup v2 CPU and memory limits (Linux containers); empty values elsewhere."""
    out: dict[str, Any] = {"cpu_limit": None, "memory_limit_bytes": None}
    root = Path("/sys/fs/cgroup")
    try:
        quota, period = (root / "cpu.max").read_text().split()
        if quota != "max":
            out["cpu_limit"] = int(quota) / int(period)
    except (OSError, ValueError):
        pass
    try:
        mem = (root / "memory.max").read_text().strip()
        if mem != "max":
            out["memory_limit_bytes"] = int(mem)
    except (OSError, ValueError):
        pass
    return out


def in_container() -> bool:
    return Path("/.dockerenv").exists() or bool(os.environ.get("AEROFORGE_BENCH_CONTAINER"))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def describe_machine() -> dict[str, Any]:
    """Machine description; ``machine_id`` is a stable, readable slug of the hardware."""
    vm = psutil.virtual_memory()
    logical = os.cpu_count() or 1
    physical = psutil.cpu_count(logical=False) or logical
    model = cpu_model()
    container = None
    if in_container():
        lim = cgroup_limits()
        container = {
            "runtime": os.environ.get("AEROFORGE_BENCH_CONTAINER", "docker"),
            "tier": os.environ.get("AEROFORGE_BENCH_TIER"),
            **lim,
        }
    ram_gb = round(vm.total / 2**30)
    mid = f"{_slug(platform.system())}-{_slug(platform.machine())}-{_slug(model)}-{logical}c-{ram_gb}g"
    if container:
        cpu = container["cpu_limit"]
        mem = container["memory_limit_bytes"]
        mid = (
            f"container-{_slug(platform.machine())}-{container['tier'] or 'untiered'}"
            f"-{cpu if cpu is not None else 'nolimit'}cpu"
            f"-{round(mem / 2**30, 1) if mem else 'nolimit'}g"
        )
    return {
        "machine_id": mid,
        "os": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.mac_ver()[0] or platform.version(),
        "arch": platform.machine(),
        "cpu_model": model,
        "physical_cores": physical,
        "logical_cores": logical,
        "ram_bytes": vm.total,
        "container": container,
    }


def _pkg_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def describe_software() -> dict[str, Any]:
    commit = os.environ.get("AEROFORGE_BENCH_GIT_COMMIT") or _run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT
    )
    status = _run(["git", "status", "--porcelain"], cwd=REPO_ROOT)
    dirty_env = os.environ.get("AEROFORGE_BENCH_GIT_DIRTY")
    if dirty_env is not None:
        dirty: bool | None = dirty_env == "1"
    else:
        dirty = None if status is None else bool(status)
    return {
        "python": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "rustc": _run(["rustc", "--version"]),
        "cargo": _run(["cargo", "--version"]),
        "uv": _run(["uv", "--version"]),
        "numpy": _pkg_version("numpy"),
        "scipy": _pkg_version("scipy"),
        "aeroforge_git_commit": commit,
        "git_dirty": dirty,
    }


def load_avg() -> list[float]:
    """1/5/15-minute load average (psutil emulates it on Windows; first call may be zeros)."""
    return [round(x, 2) for x in psutil.getloadavg()]


def load_cores() -> int:
    """Cores used for the ``host_loaded`` threshold: the host's logical cores.

    Inside a container the orchestrator passes the host's count (``AEROFORGE_BENCH_HOST_CORES``),
    because the container's own load average is the VM's and a CPU quota does not reduce it.
    """
    env = os.environ.get("AEROFORGE_BENCH_HOST_CORES")
    return int(env) if env else (os.cpu_count() or 1)


def is_loaded(load_1min: float, cores: int) -> bool:
    return load_1min > LOAD_THRESHOLD_FRACTION * cores
