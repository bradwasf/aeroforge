"""Aggregate result documents, fit cost models, compute scaling efficiencies.

Outputs
-------
``benchmarks/results/summary.json``
    Every run (machine, load flag, commit), per-case medians/IQR, scaling tables, memory-model
    fits with residuals, tier-emulation outcomes and failure points.
``python/aeroforge/resources/costmodels.json``
    Fitted coefficients for :mod:`aeroforge.resources.costmodels`, with the calibration
    machine. Calibration uses only runs with ``host_loaded = false`` on a non-container host;
    if none exist and ``allow_loaded`` is set, loaded runs are used and the file says so
    (``calibration.host_loaded = true``) — estimates then carry a warning.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge.resources.costmodels import CostModels, Fit, fit

from aeroforge_bench.machine import REPO_ROOT
from aeroforge_bench.schema import validate
from aeroforge_bench.workloads import ALL, FitSpec

RESULTS_DIR = REPO_ROOT / "benchmarks" / "results"
SUMMARY_PATH = RESULTS_DIR / "summary.json"
COSTMODELS_PATH = REPO_ROOT / "python" / "aeroforge" / "resources" / "costmodels.json"
_CASE_KEYS = ("module", "install", "suite", "crate")


def case_key(entry: dict[str, Any]) -> str:
    """Distinguishes size-less cases of one workload (module, install option, test suite)."""
    p = entry["params"]
    for k in _CASE_KEYS:
        if k in p:
            return f"{entry['name']}[{p[k]}]"
    return entry["name"]


def load_results(results_dir: Path = RESULTS_DIR) -> list[tuple[Path, dict[str, Any]]]:
    out = []
    for f in sorted(results_dir.glob("*/*.json")):
        doc = json.loads(f.read_text())
        errs = validate(doc)
        if errs:
            raise ValueError(f"{f} is invalid: {errs[:3]}")
        out.append((f, doc))
    return out


def _value(sample: dict[str, Any], key: str) -> float | None:
    v = sample.get(key)
    if v is None:
        v = sample.get("metrics", {}).get(key)
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def fit_target(entries: list[dict[str, Any]], spec: FitSpec) -> Fit | None:
    """Fit one target over all ok samples of ``entries`` (repetitions as observations)."""
    xs: list[float] = []
    ys: list[float] = []
    for e in entries:
        for s in e["samples"]:
            if s["status"] != "ok":
                continue
            y = _value(s, spec.target)
            x = _value(s, spec.x_metric) if spec.x_metric else e["size"]
            if spec.model == "constant":
                x = 1.0 if x is None else x
            if x is None or y is None:
                continue
            xs.append(float(x))
            ys.append(y)
    try:
        return fit(
            spec.model,
            xs,
            ys,
            x_name=spec.x_metric or (entries[0]["size_param"] or "none"),
            y_name=spec.target,
            y_unit=spec.unit,
        )
    except ValueError:
        return None


def _calibration_docs(
    docs: list[tuple[Path, dict[str, Any]]], allow_loaded: bool
) -> tuple[list[tuple[Path, dict[str, Any]]], bool]:
    host = [(p, d) for p, d in docs if d["machine"]["container"] is None]
    quiet = [(p, d) for p, d in host if not d["load"]["host_loaded"]]
    if quiet:
        chosen, loaded = quiet, False
    elif allow_loaded and host:
        chosen, loaded = host, True
    else:
        return [], True
    # one machine: the one with the most runs
    counts: dict[str, int] = defaultdict(int)
    for _, d in chosen:
        counts[d["machine"]["machine_id"]] += 1
    mid = max(counts, key=lambda k: counts[k])
    return [(p, d) for p, d in chosen if d["machine"]["machine_id"] == mid], loaded


def _latest_per_case(
    docs: list[tuple[Path, dict[str, Any]]],
) -> dict[tuple[str, Any], dict[str, Any]]:
    """Latest entry for each (case key, size) across ``docs`` (docs are in timestamp order)."""
    out: dict[tuple[str, Any], dict[str, Any]] = {}
    for _, d in docs:
        for e in d["workloads"]:
            out[(case_key(e), e["size"])] = e
    return out


def scaling_table(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parallel efficiency ``E(T) = R(T) / (T · R(1))`` from median aggregate rates."""
    rates = {
        e["size"]: e["summary"]["metrics.rate_per_s"]["median"]
        for e in entries
        if "metrics.rate_per_s" in e["summary"]
    }
    if 1 not in rates:
        return []
    r1 = rates[1]
    return [
        {"threads": t, "rate_median": r, "speedup": r / r1, "efficiency": r / (t * r1)}
        for t, r in sorted(rates.items())
    ]


def _case_rows(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for e in entries:
        sm = e["summary"]
        rows.append(
            {
                "case": case_key(e),
                "size": e["size"],
                "status": e["status"],
                "reps": e["repetitions"],
                "host_loaded": e["host_loaded"],
                "wall_s": sm.get("wall_s"),
                "peak_rss_bytes": sm.get("peak_rss_bytes"),
                "disk_bytes": sm.get("disk_bytes"),
                "metrics": {
                    k.removeprefix("metrics."): v for k, v in sm.items() if k.startswith("metrics.")
                },
                "errors": sorted({s["error"][:200] for s in e["samples"] if s.get("error")}),
            }
        )
    return rows


def failure_point(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Largest size that succeeded and first size that did not (ascending size sweep)."""
    sized = sorted((e for e in entries if e["size"] is not None), key=lambda e: e["size"])
    if not sized:
        return None
    ok = [e for e in sized if e["status"] == "ok"]
    bad = [e for e in sized if e["status"] != "ok"]
    return {
        "largest_ok_size": ok[-1]["size"] if ok else None,
        "largest_ok_peak_rss_bytes": ok[-1]["summary"].get("peak_rss_bytes", {}).get("median")
        if ok
        else None,
        "first_failure_size": bad[0]["size"] if bad else None,
        "first_failure_status": bad[0]["status"] if bad else None,
    }


def _run_info(p: Path, d: dict[str, Any]) -> dict[str, Any]:
    m = d["machine"]
    return {
        "file": str(p.relative_to(REPO_ROOT)) if p.is_relative_to(REPO_ROOT) else str(p),
        "timestamp_utc": d["timestamp_utc"],
        "label": d.get("label"),
        "machine_id": m["machine_id"],
        "os": f"{m['os']} {m.get('os_version') or m['os_release']}",
        "arch": m["arch"],
        "cpu_model": m["cpu_model"],
        "logical_cores": m["logical_cores"],
        "ram_bytes": m["ram_bytes"],
        "container": m["container"],
        "software": d["software"],
        "load": d["load"],
        "workloads": sorted({e["name"] for e in d["workloads"]}),
    }


def build_summary(
    docs: list[tuple[Path, dict[str, Any]]], allow_loaded: bool = False
) -> tuple[dict[str, Any], CostModels | None]:
    by_machine: dict[str, list[tuple[Path, dict[str, Any]]]] = defaultdict(list)
    for p, d in docs:
        by_machine[d["machine"]["machine_id"]].append((p, d))
    machines: dict[str, Any] = {}
    for mid, mdocs in by_machine.items():
        mdocs.sort(key=lambda pd: pd[1]["timestamp_utc"])
        # Quiet runs take precedence over loaded runs for the per-case tables.
        quiet = [pd for pd in mdocs if not pd[1]["load"]["host_loaded"]]
        use = quiet or mdocs
        latest = _latest_per_case(use)
        by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for (_, _size), e in sorted(latest.items(), key=lambda kv: (kv[0][0], kv[0][1] or 0)):
            by_name[e["name"]].append(e)
        wl: dict[str, Any] = {}
        for name, entries in by_name.items():
            info: dict[str, Any] = {
                "host_loaded": any(e["host_loaded"] for e in entries),
                "cases": _case_rows(entries),
            }
            w = ALL.get(name)
            if name == "core.thread_scaling":
                info["scaling"] = scaling_table(entries)
            if w and w.stop_after_failure:
                info["failure_point"] = failure_point(entries)
            if name == "core.grid_memory":
                f = fit_target(
                    entries, FitSpec("peak_rss_bytes", "linear", "bytes", x_metric="values_held")
                )
                if f:
                    info["memory_model"] = {
                        "model": "peak_rss_bytes = c0 + c1 * values_held (OLS over all repetitions)",
                        "expected_c1_bytes_per_value": 8.0,
                        "expected_basis": "f64 storage of GridInterp values (8 bytes/value); axes and "
                        "process baseline go into c0",
                        "fit": f.to_dict(),
                    }
            wl[name] = info
        machines[mid] = {
            "runs": [_run_info(p, d) for p, d in mdocs],
            "only_loaded_runs": not quiet,
            "workloads": wl,
        }

    cal_docs, cal_loaded = _calibration_docs(docs, allow_loaded)
    cm: CostModels | None = None
    if cal_docs:
        latest = _latest_per_case(sorted(cal_docs, key=lambda pd: pd[1]["timestamp_utc"]))
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for (key, _size), e in latest.items():
            groups[key].append(e)
        models: dict[str, dict[str, Fit]] = {}
        for key, entries in sorted(groups.items()):
            w = ALL.get(entries[0]["name"])
            if not w:
                continue
            fits = {s.target: f for s in w.fits if (f := fit_target(entries, s)) is not None}
            if fits:
                models[key] = fits
        m0 = cal_docs[-1][1]["machine"]
        cm = CostModels(
            calibration={
                "machine_id": m0["machine_id"],
                "cpu_model": m0["cpu_model"],
                "os": f"{m0['os']} {m0.get('os_version') or m0['os_release']}",
                "arch": m0["arch"],
                "logical_cores": m0["logical_cores"],
                "ram_bytes": m0["ram_bytes"],
                "host_loaded": cal_loaded,
                "git_commits": sorted(
                    {d["software"]["aeroforge_git_commit"] or "?" for _, d in cal_docs}
                ),
            },
            models=models,
            source={
                "results": [
                    str(p.relative_to(REPO_ROOT))
                    for p, _ in cal_docs
                    if p.is_relative_to(REPO_ROOT)
                ]
            },
        )
    summary = {
        "schema_version": 1,
        "generated_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "machines": machines,
        "costmodels": None if cm is None else cm.to_dict(),
    }
    return summary, cm


def summarize(results_dir: Path = RESULTS_DIR, allow_loaded: bool = False) -> dict[str, Any]:
    docs = load_results(results_dir)
    summary, cm = build_summary(docs, allow_loaded)
    (results_dir / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    if cm is not None:
        cm.save(COSTMODELS_PATH)
    return summary
