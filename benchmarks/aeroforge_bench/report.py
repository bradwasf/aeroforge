"""Generate ``docs/system-requirements.md`` from ``benchmarks/results/summary.json``.

Everything in the generated page comes from the summary; nothing is typed in by hand except the
preliminary hardware tier *targets* (quoted as targets) and the list of platforms that exist. A platform or
tier without measurements is reported as untested, never as supported.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aeroforge.resources.costmodels import POOR_FIT_R2
from aeroforge_bench.analysis import SUMMARY_PATH
from aeroforge_bench.machine import REPO_ROOT
from aeroforge_bench.tiers import TIERS
from aeroforge_bench.workloads import STUBS

DOC_PATH = REPO_ROOT / "docs" / "system-requirements.md"

D018_TIERS = [
    ("Minimum", "4 cores, 8 GB RAM, integrated graphics, 10 GB disk"),
    ("Recommended", "8-12 cores, 32 GB RAM, 100 GB disk"),
    ("Professional", "16-32 cores, 64-128 GB RAM, optional GPU, 1 TB disk"),
    ("HPC", "distributed CPU/GPU"),
]


def fmt_bytes(b: float | None) -> str:
    if b is None:
        return "-"
    for unit, div in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
        if abs(b) >= div:
            return f"{b / div:.3g} {unit}"
    return f"{b:.0f} B"


def fmt_s(s: float | None) -> str:
    if s is None:
        return "-"
    if s >= 120:
        return f"{s / 60:.3g} min"
    if s >= 1:
        return f"{s:.3g} s"
    return f"{s * 1e3:.3g} ms"


def _stat(d: dict[str, Any] | None, f: Any) -> str:
    if not d:
        return "-"
    return f"{f(d['median'])} (IQR {f(d['iqr'])}, n={d['n']})"


def _rate(case: dict[str, Any]) -> str:
    m = case["metrics"]
    if "rate_per_s" in m:
        return f"{m['rate_per_s']['median']:.4g}/s"
    if "import_s" in m:
        return f"import {fmt_s(m['import_s']['median'])}"
    if "extension_bytes" in m:
        return f"ext {fmt_bytes(m['extension_bytes']['median'])}"
    return ""


def _case_table(cases: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| case | size | status | wall time median (IQR, n) | peak RSS median (IQR, n) | disk | rate / metric | host_loaded |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        size = "-" if c["size"] is None else f"{c['size']:g}"
        disk = fmt_bytes(c["disk_bytes"]["median"]) if c["disk_bytes"] else "-"
        lines.append(
            f"| `{c['case']}` | {size} | {c['status']} | {_stat(c['wall_s'], fmt_s)} | "
            f"{_stat(c['peak_rss_bytes'], fmt_bytes)} | {disk} | {_rate(c)} | {c['host_loaded']} |"
        )
    return lines


def _machine_heading(mid: str, m: dict[str, Any]) -> list[str]:
    r = m["runs"][-1]
    cont = r["container"]
    host_line = (
        f"container on {cont['host']['cpu_model'] if cont.get('host') else '?'} "
        f"(limit {cont['cpu_limit']} CPUs, {fmt_bytes(cont['memory_limit_bytes'])}; tier `{cont['tier']}`)"
        if cont
        else "bare host"
    )
    loaded = all(run["load"]["host_loaded"] for run in m["runs"])
    sw = r["software"]
    return [
        f"### `{mid}`",
        "",
        f"- {r['os']} {r['arch']}, {r['cpu_model']}, {r['logical_cores']} logical cores, "
        f"{fmt_bytes(r['ram_bytes'])} RAM visible; {host_line}",
        f"- Python {sw['python']}, {sw.get('rustc') or 'rustc ?'}; commit `{(sw['aeroforge_git_commit'] or '?')[:12]}`"
        f"{' (dirty tree)' if sw.get('git_dirty') else ''}",
        f"- Runs: {len(m['runs'])}; load (1-min) before/after last run: {r['load']['before'][0]} / "
        f"{r['load']['after'][0]}, max sampled {r['load']['max_1min_sampled']} vs threshold "
        f"{r['load']['threshold_1min']} -> **host_loaded = {str(r['load']['host_loaded']).lower()}**"
        + (" (all runs loaded: indicative only, not usable for requirements)" if loaded else ""),
        "",
    ]


def _tier_section(name: str, target: str, machines: dict[str, Any]) -> list[str]:
    key = {"Minimum": "minimum"}.get(name)
    lines = [f"### {name} — target: {target}", ""]
    tm = [
        (mid, m)
        for mid, m in machines.items()
        if m["runs"][-1]["container"] and m["runs"][-1]["container"]["tier"] == key
    ]
    if key and tm:
        for mid, m in tm:
            lines += _tier_outcome(mid, m)
    elif name == "Recommended":
        lines.append(
            "Not emulated. The benchmark host exceeds this tier in cores and RAM, so host results "
            "say nothing about whether this tier is sufficient. **Untested.**"
        )
    elif name == "Professional":
        lines.append("No machine in this range has been measured. **Untested.**")
    elif name == "HPC":
        lines.append(
            "No distributed execution exists yet (remote workers are planned). **Untested.**"
        )
    else:
        lines.append("No tier-emulation result yet. **Untested.**")
    lines.append("")
    return lines


def _tier_outcome(mid: str, m: dict[str, Any]) -> list[str]:
    run = m["runs"][-1]
    lines = [
        f"Emulated on Linux {run['arch']} in Docker (`{mid}`), host_loaded = "
        f"{str(run['load']['host_loaded']).lower()}. CPU quota on fast host cores is not equivalent "
        "to slower real hardware; this bounds memory behaviour better than speed.",
        "",
    ]
    cont = run["container"] or {}
    vm = (cont.get("host") or {}).get("docker") or {}
    limit, vm_mem = cont.get("memory_limit_bytes"), vm.get("vm_memory_bytes")
    if limit and vm_mem:
        others = vm.get("containers_running") or 0  # sampled before the tier container started
        lines += [
            f"Docker VM: {vm.get('vm_cpus')} CPUs, {fmt_bytes(vm_mem)} RAM, {others} other "
            "container(s) running at start."
            + (
                f" **The {fmt_bytes(limit)} container limit is not below the VM's RAM, so memory "
                "failure points in this tier reflect the VM (minus other containers), not the "
                "tier limit; the tier's memory ceiling is not faithfully emulated.**"
                if limit >= 0.95 * vm_mem
                else ""
            ),
            "",
        ]
    statuses = []
    for name, w in sorted(m["workloads"].items()):
        bad = [c for c in w["cases"] if c["status"] != "ok"]
        statuses.append(
            f"- `{name}`: {len(w['cases']) - len(bad)}/{len(w['cases'])} cases ok"
            + (
                "; failures: "
                + ", ".join(f"`{c['case']}` size {c['size']} -> {c['status']}" for c in bad)
                if bad
                else ""
            )
        )
        fp = w.get("failure_point")
        if fp:
            statuses.append(
                f"  - failure point: largest ok size {fp['largest_ok_size']} "
                f"(peak RSS {fmt_bytes(fp['largest_ok_peak_rss_bytes'])}); first failure "
                f"{fp['first_failure_size']} ({fp['first_failure_status']})"
            )
    return lines + statuses + [""]


def render(summary: dict[str, Any]) -> str:
    machines: dict[str, Any] = summary["machines"]
    host_machines = {k: v for k, v in machines.items() if not v["runs"][-1]["container"]}
    any_quiet = any(not v["only_loaded_runs"] for v in host_machines.values())
    cm = summary.get("costmodels")
    out = [
        "# System requirements (preliminary, generated)",
        "",
        "<!-- Generated by `PYTHONPATH=benchmarks uv run python -m aeroforge_bench report` from "
        "benchmarks/results/summary.json. Do not edit by hand. -->",
        "",
        f"Generated from benchmark results summarised at {summary['generated_utc']}.",
        "",
        "**Status: PRELIMINARY — not official requirements.** The hardware tiers below are aspirational "
        "targets, not requirements; official requirements are published only from measured benchmarks on each supported "
        "platform, taken on a quiet host. Nothing here claims that an untested platform works.",
        "",
    ]
    if not any_quiet:
        out += [
            "> **All host measurements so far were taken while the benchmark host was loaded by "
            "parallel build/agent jobs (`host_loaded = true`: 1-min load average above 0.5 x cores). "
            "They show that workloads run and roughly how they scale, but their times are "
            "pessimistic and noisy and they are NOT used as requirements. A quiet-host run is pending.**",
            "",
        ]
    out += [
        "## Platform coverage",
        "",
        "| Platform | Status |",
        "|---|---|",
    ]
    hosts = (
        ", ".join(
            f"{v['runs'][-1]['cpu_model']} ({v['runs'][-1]['os']})" for v in host_machines.values()
        )
        or "none"
    )
    out += [
        f"| macOS arm64 (Apple Silicon) | measured on: {hosts} |",
        "| Linux arm64 | emulated only (Docker Desktop VM on the macOS host, tier containers); no native Linux arm64 machine measured |",
        "| Linux x86_64 | **untested** |",
        "| Windows (x86_64 / arm64) | **untested** for benchmarks — the harness uses portable psutil sampling and Job Objects but has not been run on Windows; the test gates run on Windows x64 (`docs/platforms.md`, issue #25) |",
        "| macOS x86_64 | **untested** |",
        "| GPU acceleration | **untested** — no GPU code exists; a GPU is never required |",
        "",
        "## Tiers (target tiers vs. evidence)",
        "",
    ]
    for name, target in D018_TIERS:
        out += _tier_section(name, target, machines)
    stress = [
        (mid, m)
        for mid, m in machines.items()
        if m["runs"][-1]["container"] and m["runs"][-1]["container"]["tier"] == "stress"
    ]
    spec = TIERS["stress"]
    out += [
        f"### Stress (below Minimum) — {spec['cpus']} CPUs, {spec['memory_gb']} GB, to locate failure points",
        "",
    ]
    if stress:
        for mid, m in stress:
            out += _tier_outcome(mid, m)
    else:
        out += ["No result yet.", ""]

    out += ["## Disk", ""]
    disk_lines = []
    for mid, m in host_machines.items():
        fp = m["workloads"].get("install.footprint")
        if fp:
            for c in fp["cases"]:
                if c["disk_bytes"]:
                    disk_lines.append(
                        f"- `{c['case']}` on `{mid}`: {fmt_bytes(c['disk_bytes']['median'])} (venv, non-editable)"
                    )
        b = m["workloads"].get("build.rust_extension")
        if b:
            for c in b["cases"]:
                if c["disk_bytes"]:
                    disk_lines.append(
                        f"- clean release build target dir on `{mid}`: {fmt_bytes(c['disk_bytes']['median'])} (developer builds only)"
                    )
    out += (disk_lines or ["No disk measurements yet."]) + [
        "",
        "These are install sizes only; project data, result stores and solver binaries add to them.",
        "",
        "## Measured workloads by machine",
        "",
    ]
    for mid, m in machines.items():
        out += _machine_heading(mid, m)
        for name, w in sorted(m["workloads"].items()):
            out += [f"#### `{name}`", "", *_case_table(w["cases"]), ""]
            if w.get("scaling"):
                out += [
                    "Thread scaling (independent RK4 instances; efficiency E = R(T) / (T R(1)) from medians):",
                    "",
                    "| threads | aggregate rate | speedup | efficiency |",
                    "|---|---|---|---|",
                ]
                out += [
                    f"| {r['threads']:g} | {r['rate_median']:.4g}/s | {r['speedup']:.2f} | {r['efficiency']:.2f} |"
                    for r in w["scaling"]
                ]
                out.append("")
            mm = w.get("memory_model")
            if mm:
                f = mm["fit"]
                out += [
                    f"Memory model: {mm['model']}. Fitted c1 = {f['coef'][1]:.3f} B/value "
                    f"(expected {mm['expected_c1_bytes_per_value']} B/value: {mm['expected_basis']}), "
                    f"c0 = {fmt_bytes(f['coef'][0])}, R^2 = {f['r2']:.5f}, n = {f['n']}, "
                    f"max |relative residual| = {f['residuals']['max_abs_rel']:.3g}.",
                    "",
                ]
    out += ["## Cost models (for the pre-run estimator, ARCHITECTURE §8)", ""]
    if cm:
        cal = cm["calibration"]
        out += [
            f"Calibrated on `{cal['machine_id']}` ({cal['cpu_model']}, {cal['os']}); "
            f"host_loaded = **{str(cal['host_loaded']).lower()}**"
            + (
                " — estimates are indicative only and carry a warning."
                if cal["host_loaded"]
                else "."
            ),
            "Coefficients: `python/aeroforge/resources/costmodels.json`; code: `aeroforge.resources.costmodels`.",
            "",
            "| model key | target | form | coefficients | R^2 | n | max abs rel. residual | size range |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for key, targets in sorted(cm["models"].items()):
            for t, f in sorted(targets.items()):
                r2 = "-" if f["r2"] is None else f"{f['r2']:.4f}"
                if f["r2"] is not None and f["r2"] < POOR_FIT_R2:
                    r2 += " **poor fit**"
                mar = f["residuals"].get("max_abs_rel")
                out.append(
                    f"| `{key}` | {t} [{f['y_unit']}] | {f['model']} | "
                    + ", ".join(f"{c:.4g}" for c in f["coef"])
                    + f" | {r2} | {f['n']} | {'-' if mar is None else f'{mar:.3g}'} | {f['x_range'][0]:g}-{f['x_range'][1]:g} |"
                )
        out.append("")
    else:
        out += [
            "No calibration yet (requires a quiet-host run, or `summarize --allow-loaded`, which is labelled).",
            "",
        ]
    out += [
        "## Not yet measurable",
        "",
        "These workloads are designed but their code is not on main; they produce no numbers until wired:",
        "",
    ]
    out += [f"- `{w.name}` — {w.description} (blocked on {w.blocked_on})" for w in STUBS]
    out += [
        "",
        "## Reproduce",
        "",
        "```",
        "PYTHONPATH=benchmarks uv run python -m aeroforge_bench quiet      # is the host quiet?",
        "PYTHONPATH=benchmarks uv run python -m aeroforge_bench run         # host pass",
        "PYTHONPATH=benchmarks uv run python -m aeroforge_bench tiers       # Docker tier emulation",
        "PYTHONPATH=benchmarks uv run python -m aeroforge_bench summarize [--allow-loaded]",
        "PYTHONPATH=benchmarks uv run python -m aeroforge_bench report",
        "```",
        "",
    ]
    return "\n".join(out)


def write_report(summary_path: Path = SUMMARY_PATH, dest: Path = DOC_PATH) -> Path:
    summary = json.loads(summary_path.read_text())
    dest.write_text(render(summary))
    return dest
