# T19 audit: execution layer (scalability rules and ARCHITECTURE §8)

Audit of `main` at 22d087d (2026-12-11), before any T19 change. Each cross-platform scalability
rule and each item of ARCHITECTURE.md §8 is mapped to **done**, **partial** or **missing**,
with the code and tests that show it. "Done" means the code exists and a test exercises it;
it is not a validation claim.

**Later change.** The pre-run resource estimator and the performance benchmark harness were
removed after this audit: AeroForge publishes no performance figures, and it makes no pre-run
estimate of time, memory or disk. The rows below that cited them (R1, R5, C3 and the first two
§8 items) are marked; the memory budget and the per-node limits are now enforced only while a
run executes ([execution.md](../modules/execution.md#run-memory-budget)).

## Hardware scalability and cross-platform rules

| # | Rule | Status | Evidence |
|---|------|--------|----------|
| R1 | One edition; nothing gated by tier; fidelity never silently reduced | done | No tier switch anywhere in `python/aeroforge`. At audit time a pre-run budget check refused a run without changing node settings, solver or fidelity. *Since removed:* the limits are enforced while the run executes, still without any downgrade. |
| R2 | Windows, macOS and Linux supported | partial | Locks: `project/fsutil.py`, `service/home_lock.py` and `components/store.py` each carry their own `fcntl.flock`/`msvcrt.locking` branch (three copies, Windows branch never run). Subprocess limits: `solvers/execution.py` applies `RLIMIT_CPU`/`RLIMIT_AS` by `setrlimit` (POSIX only) and reports them as "not applied" on Windows; the RSS watchdog shells out to `ps` (POSIX) and the Windows runner does not poll memory at all (it has only a `tasklist` parser, `_rss_bytes`). No Windows test run (no VM run yet). Issue #25 open. |
| R3 | Nothing mandatory beyond CPU, local disk, free software | done | Base install = numpy, scipy, pydantic, cryptography, installer + Rust core (`pyproject.toml`). Test: `tests/test_execution.py::test_server_core_works_without_optional_extras`. |
| R4 | Heavy solvers optional, modules load on demand | done | Extras per family (`aero`, `cad`, `control`, …); lazy imports. Same test as R3. |
| R5 | Pre-run estimate (time, memory, disk) from benchmark-calibrated cost models | removed | At audit time: partial (fitted cost models, adapter and node-type estimates; most nodes reported no estimate). *Since removed*, with the benchmark harness they were fitted from. |
| R6 | Worker counts and memory/CPU budgets configurable | partial | `ExecutionSettings.max_workers`, `memory_budget_bytes` persisted per home, human-only (`service/settings.py`; `test_settings_defaults_persist_and_hardware`, `test_agents_cannot_change_settings`). No per-node CPU or memory limit exists, and the engine applies none: `estimate.py` says "no OS-level memory limit is applied to in-process nodes yet". `RunLimits` exists only for subprocess solvers called by adapters. |
| R7 | Cancellation | done | `JobManager.cancel/cancel_all/wait` (`service/runs.py`, #36); engine cancel event (cooperative for thread nodes, kill for process nodes, `graph/engine.py:_schedule`, `_run_in_process`); subprocess tree kill (`solvers/execution.py`). Tests: `test_report_job_and_cancellation`, graph cancellation tests in `tests/test_graph.py`. |
| R8 | Checkpointing | missing | No checkpoint code in `python/` or `crates/` (`grep -ri checkpoint` finds nothing). `crates/aeroforge-sim/src/lib.rs` is a one-line placeholder ("implementation pending"). Experiments (`service/experiments.py`) re-use completed cases through the content-addressed result cache, so an interrupted sweep re-runs only unfinished cases; a single long node restarts from zero. |
| R9 | Remote compute workers (CFD, FEA, optimisation) | missing | No `aeroforge-worker` entry point or module. |
| R10 | UI never blocks on computation | done | Runs, experiments and reports are jobs on their own threads (`service/runs.py`); progress over the event bus/WebSocket. |
| R11 | Acceleration only with CPU fallback, agreement within tolerances | n/a | No GPU path exists. Rayon Monte Carlo (`aeroforge-sim`) not implemented. |
| C1 | Consequence: portable `flock`/`setrlimit` | partial | See R2. |
| C2 | Consequence: Windows equivalents of user-run shell scripts | missing | `scripts/*.sh` only. Out of T19's scope (issue #25 item 3); listed as a follow-up. |
| C3 | Consequence: benchmarks record machine, OS, load, concurrency | removed | At audit time: done (a performance benchmark harness). *Since removed:* no performance benchmarks are published. |

## ARCHITECTURE §8 items

| Item | Status | Evidence / gap |
|------|--------|----------------|
| Resource estimation (per adapter, shown before running) | removed | As R5; the estimate endpoint is gone. |
| Refuse jobs over budget unless overridden; never downgrade | replaced | At audit time: a pre-run memory-budget refusal with a human-only override. *Now:* the memory budget is a per-node cap and the per-node limits are enforced while the run executes; nothing is downgraded. |
| Scheduler budgets: `max_workers`, `memory_budget` | done | As R6. |
| Per-node CPU/memory limits | missing | Graph nodes have `timeout_s` only (`NodeSpec.timeout_s`). |
| Portable enforcement: psutil monitoring + setrlimit (POSIX) + Job Objects (Windows) | partial | `setrlimit` in the subprocess runner; Job Object used only for tree kill (`KILL_ON_JOB_CLOSE`), not for CPU/memory limits; no psutil use in the package (psutil was then a dev dependency only). The RSS watchdog samples only the direct child. |
| Execution backends: in-process thread, local process pool, subprocess solver | done | `executor = "thread" \| "process"` (`graph/node.py:AnalysisNode.executor`), `run_subprocess`. |
| Execution backend: remote worker (`aeroforge-worker`, content-addressed specs/results, authenticated loopback/SSH, never public by default) | missing | As R9. |
| Checkpointing to the result store with deterministic resume | missing | As R8. |
| On-demand loading | done | As R4. |
| UI responsiveness | done | As R10. |
| Acceleration (Rayon; GPU optional) | missing (Rayon MC) / n/a (GPU) | `aeroforge-sim` placeholder. Not T19. |

## What T19 implements (priority order of the brief)

1. Portable limits (issue #25 items 1–2): one lock module for the three call sites;
   portable process limits (setrlimit on POSIX, Job Object CPU/memory limits on Windows,
   psutil process-tree monitoring everywhere). Windows paths were dispatch-tested on macOS
   when T19 was written; they have since passed on Windows x64 and arm64
   (run [49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476);
   docs/platforms.md, "Windows test status").
2. Budget enforcement: per-node CPU-time and memory limits enforced at run time (typed
   `ResourceLimitExceeded` failure records); nothing is downgraded. (A pre-run refusal
   from estimates was also added, and later removed with the estimator.)
3. Checkpointing: engine-managed checkpoints in the result store, keyed by the node's cache
   key, with deterministic resume; bit-identity tested, including after `kill -9`.
4. Remote worker: see `docs/execution/worker.md` for its status.
