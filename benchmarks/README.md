# benchmarks/

Measured performance and resource use for AeroForge (see `ARCHITECTURE.md` §8 and `docs/system-requirements.md`).
Official system requirements (`docs/system-requirements.md`) are generated **only** from these
results.

| Path | What |
|---|---|
| `aeroforge_bench/` | Python harness (cross-platform; psutil): workloads, measurement, schema validator, aggregation, cost-model fitting, report, Docker tier emulation |
| `rust/` | `aeroforge-bench` kernel probe binary (RK4, Dopri5, quaternion kinematics, GridInterp eval/memory; `--threads` for scaling) |
| `schema/result.schema.json` | Result-document schema |
| `results/<machine-id>/<timestamp>.json` | One document per run (machine, OS, Python/Rust versions, git commit, load before/during/after, `host_loaded`, per-repetition samples, median/IQR) |
| `results/summary.json` | Aggregate of all results (generated) |
| `results/tier-logs/` | Container logs of tier-emulation runs |
| `docker/` | Tier-emulation image (python:3.13-slim + rustup minimal) |

## Rules

* Each workload repetition is a separate subprocess; wall time, CPU time (`wait4` rusage on
  POSIX, psutil elsewhere), peak RSS of the process tree (psutil sampling at 20 ms, plus the kernel
  `ru_maxrss` on POSIX) and output disk usage are recorded.
* A run is `host_loaded = true` if any 1-min load-average sample (before, every 5 s during, after)
  exceeds 0.5 x logical cores. Loaded results are kept, labelled, and never used for requirements
  or for cost-model calibration (unless `summarize --allow-loaded`, which the output records).
* Workloads whose code is not on main are stubs (`python -m aeroforge_bench list`): they record a
  design and the branch they wait for, and produce no numbers.
* Cargo builds started by the harness use `-j 4`.

## Use

```
export PYTHONPATH=benchmarks
uv run python -m aeroforge_bench list
uv run python -m aeroforge_bench quiet                 # exit 0 if host is quiet
uv run python -m aeroforge_bench run [-w core] [-p standard]
uv run python -m aeroforge_bench tiers [--tier minimum]  # Docker: 4 CPU/8 GB and 2 CPU/4 GB
uv run python -m aeroforge_bench validate benchmarks/results/*/*.json
uv run python -m aeroforge_bench summarize [--allow-loaded]
uv run python -m aeroforge_bench report                # -> docs/system-requirements.md
```

## Wiring a stub when its branch lands

Replace the stub in `aeroforge_bench/workloads.py` with a runnable `Workload` (a `cases(profile)`
function returning commands, plus `FitSpec`s for the cost models). Rust kernels go in
`rust/src/main.rs`; Python workloads run as `sys.executable -c ...` subprocesses that print one
JSON line of metrics.
