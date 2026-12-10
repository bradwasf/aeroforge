# Module: `aeroforge.solvers` — solver adapter framework

Status: **implemented** (unit tests pass; not yet independently verified).

## Purpose
ARCHITECTURE.md §4. Every established solver AeroForge integrates is wrapped by one adapter
object with a uniform protocol, a static manifest and typed, unit-annotated results carrying
the provenance class `solver_output`. In-process libraries (AeroSandbox, NeuralFoil) and
external executables (AVL, XFOIL, JSBSim — later tasks) share the protocol.

## Files
| File | Content |
|---|---|
| `base.py` | `SolverAdapter` protocol, `Manifest`, `Quantity`, `DomainBound`, `Availability`, `RawOutput`, `AnalysisOutput`, `check_domain`, error classes |
| `execution.py` | `ExecutionContext`, `RunLimits`, `CancelToken`, `make_run_dir`, `find_executable`, `repo_root`/`tools_dir`, `run_subprocess` |
| `registry.py` | `Registry`, `default_registry()`, `execute()` |
| `aero/` | AeroSandbox and NeuralFoil adapters, canonical-model translation, aero-table builder — see [aero-adapters.md](aero-adapters.md) |

## Protocol
```python
class SolverAdapter(Protocol):
    manifest: Manifest
    def detect(self) -> Availability                    # never raises
    def translate(self, model_view, settings) -> Any    # SolverInputError if not expressible
    def run(self, solver_input, ctx: ExecutionContext) -> RawOutput
    def normalize(self, raw: RawOutput, solver_input) -> AnalysisOutput
```
`execute(adapter, model_view, settings, project_dir=…, limits=…, cancel=…, inputs_hash=…)`
performs detect → translate → run → normalize, checks the deadline/cancel flag between steps,
creates the per-run work directory and stamps `inputs_hash` and `total_wall_time_s` on the
result. `AnalysisOutput.wall_time_s` is the adapter's own solver time.

### Manifest fields (all static data; listing never imports the solver)
`id`, `name`, `licence`, `analysis_types`, `inputs` / `outputs` (`Quantity(name, unit,
description)` — SI units, `"1"` = dimensionless), `conventions`, `valid_domain`
(`DomainBound(variable, lo, hi, unit, note)`), `fidelity` (empirical / surrogate /
potential_flow / potential_flow_viscous / cfd), `cost_class` (trivial < 10 ms, seconds,
minutes, hours), `validation_status` (AGENTS.md vocabulary), `known_limitations`, `homepage`,
`version_source`, `cost_model`. Version detection is in `detect()` (`importlib.metadata` for
packages; for executables, by running the binary and parsing its banner — AVL, XFOIL).

### Resource estimates (D-018, ARCHITECTURE §8)
`cost_model: CostModel | None` is data: named size variables plus non-negative
`CostTerm(coefficient, ((var, power), …))` sums for CPU seconds, peak memory and disk, the
benchmark it was fitted to and the machine (and host load) it was measured on.
`CostModel.estimate(**size) → ResourceEstimate(cpu_seconds, peak_memory_bytes, disk_bytes,
parallel_efficiency, cores, basis)`; adapters expose `estimate(case)` that computes the size
variables from a translated case. Fitted so far: AVL and XFOIL
(benchmarks/avl_xfoil.py → benchmarks/results/avl_xfoil-darwin-arm64.json; measured on a
loaded host, labelled as such, not for system requirements).

### Results and domain warnings
`AnalysisOutput(values, units, provenance="solver_output", warnings, domain_warnings,
settings, inputs_hash, solver_version, wall_time_s)`. `check_domain(bounds, conditions)` reports
the most extreme out-of-range value per variable once (`"mach=0.62 1 outside adapter domain
[0, 0.3] 1 (…)"`). Domain violations are warnings attached to the result, never silent clamps
and never errors. `to_json_dict()` gives a serialisable record for the result store.

### Errors
`SolverUnavailableError` (detect failed), `SolverInputError` (also a `ValueError`),
`SolverTimeoutError`, `SolverCancelledError`, all subclasses of `SolverError`; the graph maps
them to structured failure records (`blocked` downstream).

## Execution
* **Work directory**: `make_run_dir(project_dir, adapter_id)` →
  `<project>/runs/<adapter_id>/<UTC timestamp>-<8 hex>`; refuses to reuse a directory. Without a
  project a temporary directory is used and removed.
* **Binary discovery**: `find_executable(name)` searches `<repo>/.tools/bin`,
  `<repo>/.tools/<name>/bin`, `<repo>/.tools/<name>`, then `PATH`; on Windows each `PATHEXT`
  suffix is tried too (`avl.exe`). `AEROFORGE_TOOLS_DIR` and `AEROFORGE_REPO_ROOT` override the
  locations. Nothing is installed globally.
* **Cancellation**: `CancelToken` (thread-safe). In-process adapters call
  `ctx.check_deadline()` between solver invocations (the AeroSandbox adapters do so before
  every solve, including each finite-difference perturbation); a single in-process solve
  cannot be pre-empted.
* **Subprocess runner** `run_subprocess(args, cwd, limits, cancel, stdin_text, env)`:
  writes `stdin_text` to `stdin.txt` and connects it as the child's standard input, captures
  stdout/stderr to `stdout.txt`/`stderr.txt` in the work dir (no pipe can dead-lock), polls every
  50 ms, and on timeout/cancel/RSS excess kills the whole process tree. POSIX: new session,
  `SIGTERM` to the **process group**, then `SIGKILL` after `kill_grace_s`. Windows (D-018,
  issue #25; written but **not yet exercised on Windows**): `CREATE_NEW_PROCESS_GROUP`,
  `taskkill /F /T /PID`, RSS from `tasklist`; `cpu_seconds`/`address_space_bytes` are not
  applied (Job Objects not implemented) and that is recorded in `limit_notes`. It returns a
  `SubprocessResult` (return code, outputs, wall time, `timed_out`, `cancelled`,
  `rss_exceeded`, `limit_notes`); mapping to exceptions is the adapter's choice.

### Resource limits — what actually works
Measured on macOS 27.2 (arm64), Python 3.13; Linux behaviour per POSIX `setrlimit`.

| Limit | Mechanism | macOS | Linux |
|---|---|---|---|
| `cpu_seconds` | `RLIMIT_CPU` in `preexec_fn` | **enforced** (`SIGXCPU`, test: busy loop with 1 s limit killed, exit −24) | enforced |
| `address_space_bytes` | `RLIMIT_AS` in `preexec_fn` | **not available**: `setrlimit` raises `ValueError('current limit exceeds maximum limit')` for `RLIMIT_AS`, `RLIMIT_DATA` and `RLIMIT_RSS` (observed); the runner records `"RLIMIT_AS not applied: …"` in `limit_notes` | enforced (`MemoryError` in the child; asserted only on Linux in CI) |
| `max_rss_bytes` | poll `ps -o rss=` (Windows: `tasklist`) of the child every ≥ 0.1 s, kill group when exceeded | works (test: 400 MiB touch killed with 100 MiB limit) | works |
| `timeout_s` | parent wall clock, process-group kill | works (grandchild verified dead) | works |

Caveats: the RSS watchdog samples only the direct child and can overshoot between samples;
`preexec_fn` is not safe with threads that hold locks in the parent at fork time (CPython
documents this); it only calls `setrlimit` and `os.write`.

## Tests
`tests/test_solvers_framework.py` (18 tests): manifest completeness, registry laziness
(fresh interpreter: `aerosandbox` not imported by listing), domain checks, `execute` with a
subprocess adapter (work dir under the project, provenance, JSON round trip, unavailable /
timeout / cancel mapping), process-group kill incl. grandchild and SIGKILL escalation, CPU
limit, the platform-specific RLIMIT_AS behaviour, the RSS watchdog, tools-dir discovery.

## Limitations
* No process pool yet: the graph engine (T04) decides parallelism; adapters are re-entrant
  (no global state besides the lazily-built default registry).
* Real subprocess adapters: AVL and XFOIL ([avl-xfoil.md](avl-xfoil.md)).
* Windows branch of `run_subprocess` untested on Windows; no Job-Object CPU/memory limits.
