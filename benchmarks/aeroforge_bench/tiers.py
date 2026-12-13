"""Tier emulation in Docker (Linux arm64 under Docker Desktop on the benchmark host).

Each tier runs the harness inside a container limited with ``--cpus`` and ``--memory`` (and
``--memory-swap`` equal to ``--memory`` so exceeding the limit is an OOM kill, not swapping).
The host orchestrator samples the *host's* load average while the container runs, because the
container only sees the Docker VM's load; the result document's ``load`` block is replaced with
the host figures (``source = "host-orchestrator"``) and the VM figures are kept in ``note``.

Limits of this emulation (recorded in every result and in docs/system-requirements.md):
* CPU quota on fast cores is not a slower CPU: a 4-CPU quota on an Apple M-series host is
  faster per core than typical Minimum-tier hardware.
* The Docker VM itself has a fixed memory size; an 8 GB limit is close to the VM total and other
  containers in the VM compete for it.
* Linux arm64 only; says nothing about Linux x86_64 or Windows.

Containers are named ``aeroforge-bench-<tier>-<timestamp>`` and only those are removed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge_bench import LOAD_THRESHOLD_FRACTION
from aeroforge_bench.machine import REPO_ROOT, describe_machine, load_avg
from aeroforge_bench.schema import validate

TIERS: dict[str, dict[str, Any]] = {
    # Minimum hardware tier target: 4 cores, 8 GB.
    "minimum": {"cpus": 4, "memory_gb": 8},
    # Stress tier below Minimum, to locate failure points.
    "stress": {"cpus": 2, "memory_gb": 4},
}
TIER_WORKLOADS = [
    "core",
    "core.thread_scaling",
    "python.import",
    "build.rust_extension",
    "tests.runtime",
]
IMAGE = "aeroforge-bench:local"
RESULTS_DIR = REPO_ROOT / "benchmarks" / "results"
LOG_DIR = RESULTS_DIR / "tier-logs"


def _docker() -> str:
    exe = shutil.which("docker")
    if exe is None:
        raise RuntimeError("docker not found")
    return exe


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    ).stdout.strip()


def build_image() -> None:
    subprocess.run(
        [_docker(), "build", "-f", "benchmarks/docker/Dockerfile", "-t", IMAGE, "."],
        cwd=REPO_ROOT,
        check=True,
    )


def docker_vm_info() -> dict[str, Any]:
    out = subprocess.run(
        [_docker(), "info", "--format", "{{json .}}"], capture_output=True, text=True, check=False
    ).stdout
    try:
        info = json.loads(out)
    except json.JSONDecodeError:
        return {}
    return {
        "server_version": info.get("ServerVersion"),
        "vm_cpus": info.get("NCPU"),
        "vm_memory_bytes": info.get("MemTotal"),
        "vm_kernel": info.get("KernelVersion"),
        "containers_running": info.get("ContainersRunning"),
    }


def patch_host_load(
    doc: dict[str, Any], host_samples: list[list[float]], host: dict[str, Any], vm: dict[str, Any]
) -> dict[str, Any]:
    """Replace the container's (VM) load block with host-side samples; keep VM figures as a note."""
    cores = host["logical_cores"]
    threshold = LOAD_THRESHOLD_FRACTION * cores
    vm_load = doc["load"]
    max1 = max(s[0] for s in host_samples)
    loaded = max1 > threshold
    doc["load"] = {
        "threshold_cores": cores,
        "threshold_1min": threshold,
        "before": host_samples[0],
        "after": host_samples[-1],
        "max_1min_sampled": max1,
        "host_loaded": loaded,
        "source": "host-orchestrator",
        "note": (
            f"container-visible (Docker VM) load before {vm_load['before']} after {vm_load['after']}; "
            f"other containers running in the VM at start: {vm.get('containers_running')} (sampled before this container started)"
        ),
    }
    doc["machine"]["container"]["host"] = {**host, "docker": vm}
    for w in doc["workloads"]:
        w["host_loaded"] = w["host_loaded"] or loaded
    return doc


def run_tier(name: str, workloads: list[str] | None) -> Path | None:
    spec = TIERS[name]
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    cname = f"aeroforge-bench-{name}-{ts.lower()}"
    out_dir = RESULTS_DIR
    before_files = set(out_dir.glob("container-*/*.json"))
    host = describe_machine()
    vm = docker_vm_info()
    mem = f"{spec['memory_gb']}g"
    cmd = [
        _docker(), "run", "--name", cname,
        "--cpus", str(spec["cpus"]), "--memory", mem, "--memory-swap", mem,
        "-e", f"AEROFORGE_BENCH_TIER={name}",
        "-e", f"AEROFORGE_BENCH_HOST_CORES={host['logical_cores']}",
        "-e", f"AEROFORGE_BENCH_GIT_COMMIT={_git('rev-parse', 'HEAD')}",
        "-e", f"AEROFORGE_BENCH_GIT_DIRTY={'1' if _git('status', '--porcelain') else '0'}",
        "-v", f"{out_dir}:/out",
        IMAGE, "run", "-p", "tier", "--label", f"tier-{name}", "--out", "/out",
    ]  # fmt: skip
    for w in workloads or TIER_WORKLOADS:
        cmd += ["-w", w]
    samples: list[list[float]] = [load_avg()]
    stop = threading.Event()

    def sampler() -> None:
        while not stop.wait(15.0):
            samples.append(load_avg())

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / f"{name}-{ts}.log"
    print(f"[tiers] {name}: {' '.join(cmd)}", file=sys.stderr, flush=True)
    try:
        with log.open("w") as fh:
            proc = subprocess.run(
                cmd, stdout=fh, stderr=subprocess.STDOUT, check=False, timeout=4 * 3600
            )
        state = subprocess.run(
            [_docker(), "inspect", "--format", "{{json .State}}", cname],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    finally:
        stop.set()
        th.join()
        samples.append(load_avg())
        subprocess.run([_docker(), "rm", "-f", cname], capture_output=True, check=False)
    with log.open("a") as fh:
        fh.write(f"\n[tiers] exit {proc.returncode}; container state {state.strip()}\n")
        fh.write(f"[tiers] host load samples {samples}\n")
    new = sorted(set(out_dir.glob("container-*/*.json")) - before_files)
    if not new:
        print(
            f"[tiers] {name}: no result written (exit {proc.returncode}); see {log}",
            file=sys.stderr,
        )
        return None
    path = new[-1]
    doc = patch_host_load(json.loads(path.read_text()), samples, host, vm)
    errs = validate(doc)
    if errs:
        raise RuntimeError(f"patched tier result invalid: {errs}")
    path.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"[tiers] {name}: wrote {path} host_loaded={doc['load']['host_loaded']}", file=sys.stderr)
    return path


def run_tiers(
    tiers: list[str] | None, workloads: list[str] | None, skip_build: bool = False
) -> int:
    if not skip_build:
        build_image()
    rc = 0
    for t in tiers or list(TIERS):
        if t not in TIERS:
            raise KeyError(f"unknown tier {t!r}; known: {list(TIERS)}")
        if run_tier(t, workloads) is None:
            rc = 1
        time.sleep(1)
    return rc
