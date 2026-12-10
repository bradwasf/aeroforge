"""Workload registry.

A :class:`Workload` expands, for a given *profile*, into :class:`Case` objects — one per
problem size — each run ``repetitions`` times as a measured subprocess. Workloads whose code
is not on main yet are registered as stubs (``runnable=False``) with the branch they wait for
and the measurement design; they are listed by ``python -m aeroforge_bench list`` and in
``docs/system-requirements.md`` but never produce numbers.

Profiles
--------
``quick``     tiny sizes, 1 repetition — smoke test of the harness itself (not for data).
``standard``  host measurement pass.
``tier``      tier emulation inside a constrained container: standard sizes plus
              failure-point probes (sizes chosen to exceed the tier's memory).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeroforge_bench.machine import REPO_ROOT
from aeroforge_bench.measure import Measurement

TOOLS = REPO_ROOT / ".tools"
BENCH_VENVS = TOOLS / "bench-venvs"
BENCH_TARGET = TOOLS / "bench-target"
PROFILES = ("quick", "standard", "tier")


def bench_binary() -> Path:
    env = os.environ.get("AEROFORGE_BENCH_BIN")
    if env:
        return Path(env)
    exe = "aeroforge-bench.exe" if sys.platform == "win32" else "aeroforge-bench"
    target = Path(os.environ.get("CARGO_TARGET_DIR", REPO_ROOT / "target"))
    return target / "release" / exe


@dataclass
class FitSpec:
    """Cost-model target fitted from this workload's samples (see aeroforge.resources)."""

    target: str  # metric name, or wall_s / cpu_s / peak_rss_bytes / disk_bytes
    model: str  # constant | linear | loglinear | power
    unit: str
    x_metric: str | None = None  # per-sample metric to use as x instead of the case size


@dataclass
class Case:
    params: dict[str, Any]
    size: float | None
    cmd: list[str]
    repetitions: int
    timeout_s: float = 1800.0
    env: dict[str, str] = field(default_factory=dict)
    disk_path: Path | None = None
    setup: Callable[[], None] | None = None
    parse: Callable[[Measurement], dict[str, Any]] | None = None


@dataclass
class Workload:
    name: str
    category: str
    description: str
    size_param: str | None = None
    size_unit: str | None = None
    runnable: bool = True
    blocked_on: str | None = None
    design: str | None = None  # stub: what will be measured and how
    planned_sizes: list[Any] = field(default_factory=list)
    fits: list[FitSpec] = field(default_factory=list)
    stop_after_failure: bool = False  # sizes ascend; stop at the first failure (failure probes)
    cases: Callable[[str], list[Case]] | None = None


def _json_stdout(m: Measurement) -> dict[str, Any]:
    line = m.stdout.strip().splitlines()[-1]
    return json.loads(line)


# --------------------------------------------------------------------------------------------
# Rust core kernels (aeroforge-bench binary)
# --------------------------------------------------------------------------------------------


def _kernel_parse(per: str) -> Callable[[Measurement], dict[str, Any]]:
    def parse(m: Measurement) -> dict[str, Any]:
        d = _json_stdout(m)
        d[per] = 1e9 / d["rate_per_s"]  # ns per work unit
        return d

    return parse


def _reps(profile: str, standard: int) -> int:
    return 1 if profile == "quick" else standard


def _rk4_cases(profile: str) -> list[Case]:
    dims = [2, 12] if profile == "quick" else [2, 12, 64, 256, 1024]
    work = 2e6 if profile == "quick" else 1.2e8  # state-component steps per run
    return [
        Case(
            params={"kernel": "rk4", "state_dim": d, "steps": int(work / d), "h_s": 1e-3},
            size=d,
            cmd=[str(bench_binary()), "rk4", "--size", str(d), "--iters", str(int(work / d))],
            repetitions=_reps(profile, 5),
            parse=_kernel_parse("ns_per_step"),
        )
        for d in dims
    ]


def _dopri5_cases(profile: str) -> list[Case]:
    dims = [2, 12] if profile == "quick" else [2, 12, 64, 256, 1024]
    budget = 1e4 if profile == "quick" else 6e5  # simulated seconds x state dimension
    out = []
    for d in dims:
        t_end = max(10, int(budget / d))
        out.append(
            Case(
                params={
                    "kernel": "dopri5",
                    "state_dim": d,
                    "t_end_s": t_end,
                    "rtol": 1e-8,
                    "atol": 1e-10,
                },
                size=d,
                cmd=[str(bench_binary()), "dopri5", "--size", str(d), "--iters", str(t_end)],
                repetitions=_reps(profile, 5),
                parse=_kernel_parse("ns_per_rhs"),
            )
        )
    return out


def _quat_cases(profile: str) -> list[Case]:
    steps = [10_000, 100_000] if profile == "quick" else [100_000, 1_000_000, 10_000_000]
    return [
        Case(
            params={"kernel": "quat", "steps": n, "h_s": 1e-3},
            size=n,
            cmd=[str(bench_binary()), "quat", "--iters", str(n)],
            repetitions=_reps(profile, 5),
            parse=_kernel_parse("ns_per_step"),
        )
        for n in steps
    ]


def _grid_cases(profile: str) -> list[Case]:
    per_axis = [5, 10] if profile == "quick" else [5, 10, 20, 40, 60]
    evals = 100_000 if profile == "quick" else 3_000_000
    return [
        Case(
            params={
                "kernel": "grid",
                "ndim": 4,
                "points_per_axis": n,
                "table_values": n**4,
                "evals": evals,
            },
            size=n,
            cmd=[str(bench_binary()), "grid", "--size", str(n), "--iters", str(evals)],
            repetitions=_reps(profile, 5),
            parse=_kernel_parse("ns_per_eval"),
        )
        for n in per_axis
    ]


def _gridmem_cases(profile: str) -> list[Case]:
    if profile == "quick":
        sizes = [100_000, 1_000_000]
    elif profile == "standard":
        sizes = [100_000, 1_000_000, 10_000_000, 50_000_000, 100_000_000, 200_000_000]
    else:  # tier: continue past the expected memory limit to find the failure point
        sizes = [
            1_000_000, 10_000_000, 100_000_000, 200_000_000, 300_000_000, 400_000_000,
            500_000_000, 700_000_000, 900_000_000, 1_100_000_000,
        ]  # fmt: skip
    return [
        Case(
            params={"kernel": "gridmem", "ndim": 3, "target_values": n, "evals": 1000},
            size=n,
            cmd=[str(bench_binary()), "gridmem", "--size", str(n), "--iters", "1000"],
            repetitions=_reps(profile, 3),
            timeout_s=900.0,
            parse=_kernel_parse("ns_per_eval"),
        )
        for n in sizes
    ]


def _threads_cases(profile: str) -> list[Case]:
    threads = [1, 2] if profile == "quick" else [1, 2, 4, 8, 16]
    steps = 200_000 if profile == "quick" else 10_000_000
    return [
        Case(
            params={"kernel": "rk4", "state_dim": 12, "steps_per_thread": steps, "threads": t},
            size=t,
            cmd=[
                str(bench_binary()),
                "rk4",
                "--size",
                "12",
                "--iters",
                str(steps),
                "--threads",
                str(t),
            ],
            repetitions=_reps(profile, 5),
            parse=_kernel_parse("ns_per_step"),
        )
        for t in threads
    ]


# --------------------------------------------------------------------------------------------
# Python side
# --------------------------------------------------------------------------------------------

_IMPORT_SNIPPET = (
    "import json, time, importlib, sys\n"
    "t0 = time.perf_counter()\n"
    "importlib.import_module(sys.argv[1])\n"
    "print(json.dumps({'import_s': time.perf_counter() - t0, 'modules_loaded': len(sys.modules)}))\n"
)


def _importable(mod: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def _import_cases(profile: str) -> list[Case]:
    # Base install (numpy, scipy, the Rust core) and the optional extras present in this env.
    mods = [
        "aeroforge",
        "aeroforge._core",
        "numpy",
        "scipy",
        "scipy.integrate",
        "scipy.interpolate",
    ]
    mods += [m for m in ("pydantic", "fastapi", "pyarrow") if _importable(m)]
    if profile == "quick":
        mods = ["aeroforge", "numpy"]
    return [
        Case(
            params={"module": m, "interpreter": "fresh process, warm OS file cache"},
            size=None,
            cmd=[sys.executable, "-c", _IMPORT_SNIPPET, m],
            repetitions=_reps(profile, 10),
            timeout_s=300.0,
            parse=_json_stdout,
        )
        for m in mods
    ]


def _rmtree(p: Path) -> Callable[[], None]:
    def f() -> None:
        shutil.rmtree(p, ignore_errors=True)

    return f


# (label, uv sync arguments). Extras are user-facing install options; dependency groups are
# developer/validation environments, measured for completeness.
FOOTPRINTS: list[tuple[str, list[str]]] = [
    ("base", []),
    ("extra-server", ["--extra", "server"]),
    ("extra-io", ["--extra", "io"]),
    ("all-extras", ["--all-extras"]),
    ("group-dev", ["--no-default-groups", "--group", "dev"]),
    ("group-oracle", ["--no-default-groups", "--group", "oracle"]),
    ("group-notebooks", ["--no-default-groups", "--group", "notebooks"]),
]


def _footprint_cases(profile: str) -> list[Case]:
    uv = shutil.which("uv") or "uv"
    chosen = FOOTPRINTS[:1] if profile == "quick" else FOOTPRINTS
    out = []
    for label, args in chosen:
        venv = BENCH_VENVS / label
        out.append(
            Case(
                params={"install": label, "uv_args": args, "mode": "non-editable, warm uv cache"},
                size=None,
                # Extras: --no-dev (user install). Groups: --no-default-groups --group X
                # (--no-dev would silently drop an explicitly requested dev group).
                cmd=[
                    uv,
                    "sync",
                    "--locked",
                    "--no-editable",
                    "--quiet",
                    *(args if "--group" in args else ["--no-dev", *args]),
                ],
                repetitions=1,
                timeout_s=3600.0,
                env={"UV_PROJECT_ENVIRONMENT": str(venv), "CARGO_BUILD_JOBS": "4"},
                disk_path=venv,
                setup=_rmtree(venv),
            )
        )
    return out


def _so_size(target: Path) -> dict[str, Any]:
    rel = target / "release"
    for name in ("lib_core.dylib", "lib_core.so", "_core.dll"):
        if (rel / name).exists():
            return {"extension_bytes": (rel / name).stat().st_size, "extension_file": name}
    return {"extension_bytes": None}


def _build_cases(profile: str) -> list[Case]:
    target = BENCH_TARGET / "release-extension"
    cargo = shutil.which("cargo") or "cargo"
    return [
        Case(
            params={
                "crate": "aeroforge-py",
                "profile": "release",
                "jobs": 4,
                "state": "clean target dir, sources fetched",
            },
            size=None,
            cmd=[cargo, "build", "--release", "--locked", "-p", "aeroforge-py", "-j", "4"],
            repetitions=_reps(profile, 2),
            timeout_s=3600.0,
            env={"CARGO_TARGET_DIR": str(target), "PYO3_PYTHON": sys.executable},
            disk_path=target,
            setup=_rmtree(target),
            parse=lambda m: _so_size(target),
        )
    ]


def _test_cases(profile: str) -> list[Case]:
    cargo = shutil.which("cargo") or "cargo"
    target = Path(os.environ.get("CARGO_TARGET_DIR", REPO_ROOT / "target"))

    def precompile() -> None:
        import subprocess

        subprocess.run(
            [cargo, "test", "--workspace", "--locked", "--no-run", "-j", "4", "--quiet"],
            cwd=REPO_ROOT,
            env={**os.environ, "CARGO_TARGET_DIR": str(target)},
            check=False,
            capture_output=True,
        )

    return [
        Case(
            params={"suite": "cargo test --workspace", "state": "tests precompiled (untimed)"},
            size=None,
            cmd=[cargo, "test", "--workspace", "--locked", "-j", "4", "--quiet"],
            repetitions=_reps(profile, 3),
            timeout_s=3600.0,
            env={"CARGO_TARGET_DIR": str(target)},
            setup=precompile,
        ),
        Case(
            params={"suite": "pytest -m 'not slow'"},
            size=None,
            cmd=[
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-m",
                "not slow",
                "-p",
                "no:cacheprovider",
                "tests",
            ],
            repetitions=_reps(profile, 3),
            timeout_s=3600.0,
        ),
    ]


# --------------------------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------------------------

RUNNABLE: list[Workload] = [
    Workload(
        "core.rk4",
        "rust-core",
        "Classical RK4 step throughput on decoupled oscillators vs state dimension",
        size_param="state_dim",
        size_unit="states",
        fits=[
            FitSpec("ns_per_step", "linear", "ns"),
            FitSpec("peak_rss_bytes", "constant", "bytes"),
        ],
        cases=_rk4_cases,
    ),
    Workload(
        "core.dopri5",
        "rust-core",
        "Adaptive Dormand-Prince 5(4) RHS-evaluation throughput vs state dimension",
        size_param="state_dim",
        size_unit="states",
        fits=[FitSpec("ns_per_rhs", "linear", "ns")],
        cases=_dopri5_cases,
    ),
    Workload(
        "core.quat",
        "rust-core",
        "Quaternion kinematics (RK4 + renormalisation) vs number of steps",
        size_param="steps",
        size_unit="steps",
        fits=[FitSpec("elapsed_s", "linear", "s")],
        cases=_quat_cases,
    ),
    Workload(
        "core.grid_eval",
        "rust-core",
        "4-D multilinear GridInterp evaluation rate vs points per axis (aero-table shape)",
        size_param="points_per_axis",
        size_unit="points/axis",
        fits=[FitSpec("ns_per_eval", "loglinear", "ns")],
        cases=_grid_cases,
    ),
    Workload(
        "core.grid_memory",
        "rust-core",
        "Peak RSS vs table size for a 3-D GridInterp (memory model; failure-point probe in tiers)",
        size_param="target_values",
        size_unit="values",
        fits=[
            FitSpec("peak_rss_bytes", "linear", "bytes", x_metric="values_held"),
            FitSpec("setup_s", "linear", "s", x_metric="values_held"),
        ],
        stop_after_failure=True,
        cases=_gridmem_cases,
    ),
    Workload(
        "core.thread_scaling",
        "scaling",
        "Independent RK4 integrations (12 states) on T std::threads: aggregate throughput vs T "
        "(Monte Carlo pattern; no Rayon/parallel product code on main yet)",
        size_param="threads",
        size_unit="threads",
        cases=_threads_cases,
    ),
    Workload(
        "python.import",
        "python",
        "Fresh-interpreter import time per module (warm OS file cache; a true cold-cache "
        "measurement needs privileges to drop caches and is not taken)",
        fits=[FitSpec("import_s", "constant", "s")],
        cases=_import_cases,
    ),
    Workload(
        "install.footprint",
        "install",
        "Virtual-environment size and install time per extra/group (uv sync --no-editable, warm uv cache)",
        fits=[FitSpec("disk_bytes", "constant", "bytes")],
        cases=_footprint_cases,
    ),
    Workload(
        "build.rust_extension",
        "build",
        "Clean release build of the PyO3 extension (aeroforge-py, -j 4): time, peak RSS, target-dir size",
        fits=[FitSpec("wall_s", "constant", "s"), FitSpec("peak_rss_bytes", "constant", "bytes")],
        cases=_build_cases,
    ),
    Workload(
        "tests.runtime",
        "tests",
        "Test-suite runtime: cargo test (precompiled) and pytest -m 'not slow'",
        cases=_test_cases,
    ),
]

STUBS: list[Workload] = [
    Workload(
        "atmos.us1976_eval",
        "atmosphere",
        "US Standard Atmosphere 1976 evaluation rate vs altitude-batch size",
        size_param="batch",
        size_unit="altitudes",
        runnable=False,
        blocked_on="feat/atmos (not merged)",
        design="Add an `atmos` kernel to aeroforge-bench calling the merged US1976 API over a uniform "
        "0-86 km batch; metric ns/eval; fit loglinear/linear; plus Python-binding batch throughput.",
        planned_sizes=[1_000, 100_000, 10_000_000],
    ),
    Workload(
        "atmos.dryden_generation",
        "atmosphere",
        "Dryden turbulence sample generation rate vs sequence length",
        size_param="samples",
        size_unit="samples",
        runnable=False,
        blocked_on="feat/atmos (not merged)",
        design="Seeded ChaCha8 Dryden filter: samples/s and memory vs length; fixed seed for repeatability.",
        planned_sizes=[10_000, 1_000_000, 100_000_000],
    ),
    Workload(
        "aero.vlm_panels",
        "aero-adapter",
        "Vortex-lattice solve time and memory vs panel count",
        size_param="panels",
        size_unit="panels",
        runnable=False,
        blocked_on="feat/adapters-aero",
        design="Dense AIC assembly is O(N^2) memory and LU O(N^3) time; fit power model to wall_s and "
        "peak_rss_bytes; probe failure point under tier limits.",
        planned_sizes=[100, 400, 1_600, 6_400],
    ),
    Workload(
        "aero.aerobuildup",
        "aero-adapter",
        "AeroBuildup evaluation time vs number of operating points",
        size_param="operating_points",
        size_unit="points",
        runnable=False,
        blocked_on="feat/adapters-aero",
        planned_sizes=[10, 100, 1_000, 10_000],
    ),
    Workload(
        "aero.neuralfoil_polar",
        "aero-adapter",
        "NeuralFoil polar time vs polar size (alpha x Re points)",
        size_param="polar_points",
        size_unit="points",
        runnable=False,
        blocked_on="feat/adapters-aero",
        planned_sizes=[50, 500, 5_000],
    ),
    Workload(
        "aero.table_generation",
        "analysis",
        "Aero-table generation time/memory/disk vs grid size",
        size_param="grid_points",
        size_unit="points",
        runnable=False,
        blocked_on="feat/analyses",
        planned_sizes=[1_000, 10_000, 100_000],
    ),
    Workload(
        "sim.sixdof_realtime",
        "simulation",
        "6-DOF simulation speed (sim-seconds per wall-second)",
        size_param="sim_seconds",
        size_unit="s",
        runnable=False,
        blocked_on="feat/dynamics",
        planned_sizes=[60, 600, 3_600],
    ),
    Workload(
        "sim.monte_carlo_workers",
        "scaling",
        "Monte Carlo runs/s vs worker count (process pool)",
        size_param="workers",
        size_unit="workers",
        runnable=False,
        blocked_on="feat/dynamics + scheduler",
        design="Workers 1,2,4,8,16; report parallel efficiency and peak memory per worker.",
        planned_sizes=[1, 2, 4, 8, 16],
    ),
    Workload(
        "graph.node_overhead",
        "graph",
        "Graph-engine scheduling overhead per node (no-op nodes)",
        size_param="nodes",
        size_unit="nodes",
        runnable=False,
        blocked_on="feat/model-graph",
        planned_sizes=[10, 100, 1_000, 10_000],
    ),
    Workload(
        "web.build",
        "web",
        "Web IDE production build time and output size",
        runnable=False,
        blocked_on="web/ (not on main)",
    ),
]

ALL: dict[str, Workload] = {w.name: w for w in [*RUNNABLE, *STUBS]}


def select(names: list[str] | None) -> list[Workload]:
    """Workloads by name or category prefix (``core`` → all ``core.*``); default all runnable."""
    if not names:
        return list(RUNNABLE)
    out: list[Workload] = []
    for n in names:
        hits = [
            w for w in ALL.values() if w.name == n or w.name.startswith(n + ".") or w.category == n
        ]
        if not hits:
            raise KeyError(f"unknown workload {n!r}")
        out.extend(h for h in hits if h not in out)
    return out
