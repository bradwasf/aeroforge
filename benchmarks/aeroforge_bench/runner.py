"""Run workloads and write a validated result document."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge_bench import LOAD_THRESHOLD_FRACTION, SCHEMA_VERSION
from aeroforge_bench.machine import (
    REPO_ROOT,
    describe_machine,
    describe_software,
    is_loaded,
    load_avg,
    load_cores,
)
from aeroforge_bench.measure import dir_size_bytes, run_measured
from aeroforge_bench.schema import validate
from aeroforge_bench.stats import describe
from aeroforge_bench.workloads import Case, Workload, bench_binary

RESULTS_DIR = REPO_ROOT / "benchmarks" / "results"
_STAT_KEYS = ("wall_s", "cpu_s", "peak_rss_bytes", "disk_bytes")


def ensure_bench_binary() -> None:
    """Build the kernel probe binary (untimed) unless it already exists."""
    if bench_binary().exists():
        return
    cargo = os.environ.get("CARGO", "cargo")
    subprocess.run(
        [cargo, "build", "--release", "--locked", "-p", "aeroforge-bench", "-j", "4"],
        cwd=REPO_ROOT,
        check=True,
    )


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _summary(samples: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [s for s in samples if s["status"] == "ok"]
    out: dict[str, Any] = {}
    for k in _STAT_KEYS:
        vals = [s[k] for s in ok if s.get(k) is not None]
        if vals:
            out[k] = describe(vals)
    metric_keys = {
        k
        for s in ok
        for k, v in s["metrics"].items()
        if isinstance(v, int | float) and not isinstance(v, bool)
    }
    for k in sorted(metric_keys):
        vals = [s["metrics"][k] for s in ok if isinstance(s["metrics"].get(k), int | float)]
        out[f"metrics.{k}"] = describe(vals)
    return out


def run_case(w: Workload, case: Case, threshold: float, cores: int) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    for rep in range(case.repetitions):
        if case.setup:
            case.setup()
        m = run_measured(case.cmd, cwd=REPO_ROOT, env=case.env, timeout_s=case.timeout_s)
        metrics: dict[str, Any] = {}
        error = None
        if m.status == "ok" and case.parse:
            try:
                metrics = case.parse(m)
            except (ValueError, KeyError, IndexError) as e:
                error = f"could not parse output: {e}"
        if m.status != "ok":
            error = m.stderr_tail[-500:] or f"exit code {m.exit_code}"
        disk = (
            dir_size_bytes(case.disk_path) if case.disk_path and case.disk_path.exists() else None
        )
        samples.append(
            {
                "wall_s": m.wall_s,
                "cpu_s": m.cpu_s,
                "cpu_time_method": m.cpu_time_method,
                "peak_rss_bytes": m.peak_rss_bytes,
                "peak_rss_sampled_bytes": m.peak_rss_sampled_bytes,
                "disk_bytes": disk,
                "exit_code": m.exit_code,
                "status": m.status if error is None or m.status != "ok" else "failed",
                "metrics": metrics,
                "load_1min_max": max(m.load_samples),
                "error": error,
            }
        )
        _log(
            f"  {w.name} size={case.size} rep {rep + 1}/{case.repetitions}: {samples[-1]['status']} "
            f"wall={m.wall_s:.3f}s rss={m.peak_rss_bytes / 2**20:.1f}MiB load1={max(m.load_samples):.1f}"
        )
        if samples[-1]["status"] != "ok" and w.stop_after_failure:
            break
    statuses = {s["status"] for s in samples}
    if statuses == {"ok"}:
        status = "ok"
    elif "ok" in statuses:
        status = "partial"
    else:
        status = next(s["status"] for s in samples if s["status"] != "ok")
    loaded = any(is_loaded(s["load_1min_max"], cores) for s in samples)
    return {
        "name": w.name,
        "category": w.category,
        "description": w.description,
        "params": case.params,
        "size_param": w.size_param,
        "size": case.size,
        "size_unit": w.size_unit,
        "repetitions": len(samples),
        "status": status,
        "samples": samples,
        "summary": _summary(samples),
        "host_loaded": loaded,
        "notes": None,
    }


def run(
    workloads: list[Workload],
    profile: str,
    out_dir: Path = RESULTS_DIR,
    label: str | None = None,
) -> Path:
    """Run ``workloads`` under ``profile``; write and return the result path."""
    stubs = [w.name for w in workloads if not w.runnable]
    if stubs:
        raise ValueError(f"not-yet-runnable workloads cannot be run: {stubs}")
    if any(w.category in ("rust-core", "scaling") for w in workloads):
        ensure_bench_binary()
    cores = load_cores()
    threshold = LOAD_THRESHOLD_FRACTION * cores
    before = load_avg()
    started = datetime.now(UTC)
    machine = describe_machine()
    software = describe_software()
    _log(f"machine {machine['machine_id']}; load before {before}; threshold {threshold}")
    entries: list[dict[str, Any]] = []
    for w in workloads:
        assert w.cases is not None
        for case in w.cases(profile):
            entry = run_case(w, case, threshold, cores)
            entries.append(entry)
            if entry["status"] != "ok" and w.stop_after_failure:
                _log(f"  {w.name}: stopping size sweep after {entry['status']} at size {case.size}")
                break
    after = load_avg()
    sampled = max(
        [before[0], after[0], *(s["load_1min_max"] for e in entries for s in e["samples"])]
    )
    host_loaded = is_loaded(sampled, cores)
    for e in entries:
        e["host_loaded"] = e["host_loaded"] or host_loaded
    doc = {
        "schema_version": SCHEMA_VERSION,
        "run_id": uuid.uuid4().hex,
        "timestamp_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "label": label or profile,
        "machine": machine,
        "software": software,
        "load": {
            "threshold_cores": cores,
            "threshold_1min": threshold,
            "before": before,
            "after": after,
            "max_1min_sampled": sampled,
            "host_loaded": host_loaded,
            "source": "local",
            "note": None,
        },
        "workloads": entries,
    }
    errs = validate(doc)
    if errs:
        raise RuntimeError("result document failed validation:\n" + "\n".join(errs))
    dest = out_dir / machine["machine_id"] / f"{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(doc, indent=1) + "\n")
    _log(f"wrote {dest} (host_loaded={host_loaded}, max 1-min load {sampled})")
    return dest
