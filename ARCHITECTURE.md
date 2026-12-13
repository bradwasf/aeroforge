# AeroForge architecture

AeroForge is an integrated, AI-native, multidisciplinary air-vehicle engineering environment
(fixed-wing, rotorcraft, multirotor/eVTOL, UAV, glider, lighter-than-air; weapon guidance/targeting
excluded). Its value is **cohesion**, not new solvers. It provides:

- one canonical aircraft model
- adapters to established solvers
- a dependency-aware analysis graph with incremental recomputation
- reproducible, provenance-tracked results
- an engineering-IDE user interface
- typed tool interfaces for AI agents (MCP)

Original numerical code is written only where it is justified, for example by measured
Monte Carlo throughput.

Binding conventions (units, frames, signs, state vector): [`docs/conventions.md`](docs/conventions.md).

## Layers

```
 web/  Engineering IDE (React + TS + three.js)  ──HTTP/WS──►  python/aeroforge/server (FastAPI, 127.0.0.1:47610)
 AI agents  ──MCP (stdio)──►  python/aeroforge/mcp   (same service layer as the HTTP API)
                                      │
 python/aeroforge/service      use-cases: open project, edit model, run analyses, compare, report
 python/aeroforge/graph        analysis DAG: invalidation, scheduling, cache, cancellation
 python/aeroforge/analyses     discipline analyses (sizing, geometry, aero, mass, propulsion,
                               performance, stability, simulation) — each a graph node type
 python/aeroforge/solvers      adapter framework + adapters (AeroSandbox, NeuralFoil, AVL, XFOIL,
                               JSBSim, python-control, native Rust core, …)
 python/aeroforge/project      revision store (content-addressed), history, provenance, diff
 python/aeroforge/model        canonical aircraft model (pydantic v2), units, JSON Schema
 ─────────────────── PyO3 / maturin: aeroforge._core ───────────────────
 crates/aeroforge-sim       scenarios, batch + Monte Carlo (Rayon), telemetry, checkpoint
 crates/aeroforge-dynamics  table-driven 6-DOF EOM, actuators, trim, linearisation
 crates/aeroforge-atmos     US Std Atmosphere 1976, gravity, wind, Dryden turbulence
 crates/aeroforge-core      constants, units, rotations, frames, integrators, roots, interp, quadrature
```

Python never re-implements what an adapter provides. The Rust core is a **solver** like any other:
the `native` adapter exposes it to the graph.

## 1. Canonical aircraft model (`aeroforge.model`)
Single source of truth, serialised as JSON (`aircraft.json`), validated by pydantic v2, with an
exported JSON Schema (`schemas/aircraft.schema.json`) and `schema_version` + migrations.

- **Units**: stored in SI. Every numeric field declares its unit in schema metadata
  (`json_schema_extra={"unit": "m"}`). Inputs may be given as `{"value": 36, "unit": "ft"}` or
  `"36 ft"` and are converted exactly at validation time. Unknown or dimensionally wrong units
  are rejected.
- **Geometry convention**: aircraft body axes per conventions.md, origin at the nose (or a
  declared datum). Lifting surfaces are defined by ordered cross-sections. Each cross-section
  has a leading-edge point, chord, twist and airfoil reference. Fuselages are defined by stations
  with cross-section dimensions. This maps directly to AVL, OpenVSP and AeroSandbox.
- **Vehicle-agnostic**: `meta.vehicle_class` (fixed_wing | rotorcraft | multirotor | lift_cruise_evtol |
  tiltrotor | glider | lighter_than_air | other). Components are optional and composable: lifting
  surfaces, fuselages/bodies, **rotors/propellers** (first-class: hub position, spin axis, rotation sense,
  radius, blade count, chord/twist distribution or solidity, airfoil), envelopes/hulls for LTA, landing
  gear. The 6-DOF sums forces/moments from force elements (aero table, rotors/props, buoyancy,
  gear), so a new vehicle class adds elements, not a new simulator.
- **Top-level sections**:
  - `meta`: name, description, `source`/provenance
  - `requirements`: mission, payload, range, cruise speed and altitude, takeoff and landing
    field lengths, climb, certification basis; each requirement has an id for traceability
  - `geometry`: wings, tails, fuselages, control surfaces, nacelles
  - `airfoils`: library entries, either NACA designations or coordinates
  - `propulsion`: engines and propellers or motors, and the energy system (fuel and battery)
  - `mass`: an empty-weight breakdown, either estimated or given, plus payload and fuel items
    with CG positions and inertias
  - `structures`: materials and wing-box parameters (optional)
  - `operating_conditions`: named flight conditions
  - `control`: control-surface mapping, actuator limits and autopilot configurations
  - `constraints`: inequality constraints on analysis outputs, with ids
  - `uncertainty`: distributions on model parameters
- **Analysis results are not stored in the model**. They live in the result store, keyed by input
  hashes (§3).

## 2. Project and revision store (`aeroforge.project`)
A project is a directory: `project.json`, `revisions/` (content-addressed model snapshots,
sha256 of canonical JSON), `results/` (content-addressed analysis results), `log.jsonl`
(append-only events), `reports/`.

- **Revisions** record parent, timestamp, author, author kind (`human` | `ai_agent`), message,
  and status (`draft` | `approved`).
- AI-proposed changes are always created as `draft`. Only a human action approves them.
- A structural JSON diff between revisions reports changes by model path.

## 3. Analysis graph (`aeroforge.graph`)
Each analysis node type declares:
- `reads`: JSON-pointer patterns into the model (e.g. `/geometry/wings/*/sections`)
- `needs`: names of upstream analyses
- `produces`: a typed output schema with units
- the `solver` capability it requires, and its fidelity
- `version`

Cache key = sha256(`node type`, `version`, `solver id+version`, `settings`, canonical JSON of the
model slices matched by `reads`, keys of `needs`). Changing a parameter therefore invalidates
exactly the nodes whose read-slices changed, plus their descendants. Everything else is reused.

The engine provides:
- topological scheduling and parallel execution of independent nodes (process pool for
  external solvers)
- per-node timeout, cancellation, and resource limits for subprocess solvers
- deterministic seeds
- persistent results
- structured failure records; failures propagate as `blocked` downstream, never as stale values

Each result record holds: outputs, units, a provenance class, solver identity and version,
inputs hash, wall time, warnings, and validity-domain checks (e.g. "Mach 0.62 exceeds adapter
domain 0.5").

**Provenance classes** (shown everywhere results appear): `ai_hypothesis`, `analytical`,
`solver_output`, `experimental_data`, `validated`, `human_approved`.

## 4. Solver adapters (`aeroforge.solvers`)
`SolverAdapter` protocol. The manifest declares: id, name, version detection, licence,
analysis types, required inputs, outputs with units, coordinate conventions, valid domain,
fidelity, computational cost class, validation status, and known limitations.

Methods: `detect() -> Availability`, `translate(model_view, settings) -> SolverInput`,
`run(input, workdir, limits, cancel) -> RawOutput`, `normalize(raw) -> AnalysisOutput`.

- In-process adapters (pure-Python libraries) and subprocess adapters (AVL, XFOIL, JSBSim CLI)
  share the protocol.
- Subprocess adapters run inside a per-run temp directory under the project and are killable.
- Selected solver set: see `docs/research/capability-matrix.md` and `docs/research/solver-selection.md`.

## 5. Native Rust core
- `aeroforge-core`: rotations (Hamilton, scalar-first, body→NED), WGS 84 frames, ODE integrators
  (Euler/Heun/RK4, Dormand–Prince 5(4) with dense output), Brent / damped Newton–LM, 1-D and N-D
  interpolation, Gauss–Legendre / Gauss–Kronrod quadrature, finite differences.
- `aeroforge-atmos`: US 1976 (−5 km to 86 km), ISA+ΔT, gravity models, wind profiles, Dryden turbulence.
- `aeroforge-dynamics`: rigid-body 6-DOF (13 states + appended), aerodynamic **tables**
  (coefficients vs α, β, Mach and controls, plus rate derivatives) produced by the aero analyses,
  propulsion tables (thrust and fuel flow vs throttle, airspeed and altitude) produced by the
  propulsion analyses, actuators, trim, linearisation, and modes.
- `aeroforge-sim`: scenarios, input schedules, Monte Carlo (Rayon, bit-reproducible),
  telemetry, checkpoints.

Rust exists for the simulation hot loop and Monte Carlo throughput. Aerodynamic and
propulsion physics come from adapters.

## 6. Service, HTTP API, MCP
- `aeroforge.service` holds every use-case. Both FastAPI (`/api/...` + WebSocket event stream)
  and the MCP server call it, so the UI and AI agents have identical capabilities and checks.
- MCP tools:
  - read-only: `list_projects`, `get_model`, `get_requirements`, `list_solvers`, `get_results`,
    `compare_revisions`, `check_constraints`
  - write, with a permission tier: `propose_change` (creates a draft revision), `run_analyses`
    (needs a configured allow-list), `generate_report`
  - not available to AI agents: approving revisions
- AI assistant: model-agnostic client for any OpenAI-compatible endpoint (local or cloud),
  configured by the user, disabled by default. It never produces numbers that are presented as
  results — numbers come only from tool calls, labelled by provenance class.

## 7. Web IDE (`web/`)
Project explorer, requirements, 3-D viewport (mesh from geometry analysis), parameter editor,
analysis graph view with staleness, plots, results inspector with provenance, revision compare,
experiment/optimisation workspaces, console, assistant panel. Every panel is backed by the API.

## 8. Execution, resources and scaling
- **Resource estimation**: each adapter manifest provides `estimate(problem) -> {cpu_seconds, peak_memory,
  disk, parallel_efficiency}`. These are fitted from `benchmarks/` measurements over problem size
  (panels, grid points, time steps, Monte Carlo runs) and stored with the benchmark machine
  description. The graph engine shows the estimate before running. It refuses to start a job that
  exceeds the configured budget unless the user overrides; it never downgrades the job.
- **Scheduler budgets**: `max_workers`, `memory_budget`, per-node CPU/memory limits. Limits are
  enforced portably: psutil monitoring, plus OS mechanisms where available (setrlimit on POSIX, Job
  Objects on Windows).
- **Execution backends**:
  - in-process thread
  - local process pool
  - subprocess solver
  - remote worker: an `aeroforge-worker` agent that accepts content-addressed job specs and returns
    content-addressed results with provenance, over an authenticated localhost/SSH-tunnelled channel.
    It never listens publicly by default.
- **Checkpointing**: long analyses (simulation, Monte Carlo, optimisation, sweeps) checkpoint to the
  result store and resume deterministically.
- **On-demand loading**: solver adapters import their third-party packages lazily. Optional extras
  are per solver family (`aero`, `cad`, `jsbsim`, …). The base install is NumPy, SciPy, pydantic and the
  Rust core.
- **UI responsiveness**: all computation runs off the request thread (worker pool / processes). The UI
  receives progress over WebSocket.
- **Acceleration**: Rayon for CPU data parallelism. GPU paths are optional and must match the CPU
  reference within stated tolerances.

## Ports and storage
API `127.0.0.1:47610`; UI dev `127.0.0.1:47611`. Projects default to `<repo>/.aeroforge/projects`
(override `AEROFORGE_HOME`). The API's per-start token file lives in the per-user state directory
(`AEROFORGE_STATE_DIR`, default per platform; docs/api.md "Authentication"), never in the project home. External solver binaries are built or installed into `<repo>/.tools/`
(git-ignored), never globally.
