# Progress and task ledger

Owned by the orchestrator. Last updated: 2026-12-10 (late).

## State
- Skeleton, conventions, revised architecture (D-009). Hosted CI removed (D-017); local gate `scripts/check.sh`.
- Rust workspace: core, atmos, dynamics, sim, py (stubs). Python ext builds; 1 smoke test.

## Ledger
| ID | Task | Owner | Deps | Status | Branch | Acceptance |
|---|---|---|---|---|---|---|
| T01 | Skeleton, conventions, contracts, CI | orchestrator | — | done | main | builds; docs present |
| T02 | Rust core math | worker | T01 | merged (#15); defect fixes merged (#24, incl. D10 weight correction); verified | feat/core-math | ARCHITECTURE §5; analytic + convergence tests |
| T03 | Rust atmosphere/env | worker | T01 | merged (#19, 129e109): Dryden rewrite, domain checks, ISA+ΔT 100–500 K (re-check R1, sourced); re-check verified | feat/atmos | US1976 tables; Dryden variance/PSD tests |
| T04 | Canonical model, revision store, analysis graph | worker | T01 | PR #18: round-4 re-check (993f52e): R1–R7 fixed; new R4-1/R4-2 major (cache keys miss cross-module class edits, Enum/pydantic validators → stale results), R4-3–R4-7 minor; fix round 4 running (+ symmetric centre-line wing warning, D-012 schema-only classes doc) | feat/model-graph | ARCHITECTURE §1–3; invalidation tests |
| T05 | Solver adapters wave 1 (AeroSandbox, NeuralFoil) | worker | T01 | PR #20: R1–R6 fixed (efe45cf) + geometry RC1 fixed (ee98a56: σ=−1 sections flipped about chord, twist negated; −y wing = +y mirror to 1e-13; ventral fin CY sign corrected; TRANSLATION_VERSION 2); round-3 re-check running incl. whether ASB-unrepresentable residuals (kink normal stretch, y=0 dihedral root twist) need D-015 flags; merges after #18 | feat/adapters-aero | analytic + oracle checks |
| T06 | Landscape research, capability matrix, reference aircraft data, licensing | worker | — | merged (#16), data independently re-transcribed | feat/research | verified citations only |
| T07 | Rust 6-DOF dynamics, trim, linearisation, bindings | worker | T02,T03 | PR #30: re-check confirmed D1–D4; found R1 blade stall unflagged, R2 edgewise inflow ignored μ<0.1, R4 stability checked only at t=0 (medium), R3/R5/R6 low; R7 pytest skipped verify_*.py (fixed, also on main b9c6c67); fix round running (rate-clamp flag 0.25, sourced) | feat/dynamics | invariants; trim residual; linear≈nonlinear |
| T08 | Discipline analyses: sizing, mass, propulsion, performance, stability | worker | T04,T05,T06 | PR #29: re-check R1–R6 fixed (782e0a3: envelope checks every speed/ceiling vs polar fit range; root-solve term in mission error bounds; rounding floor; domain propagation; nodes v4; σ(x_np) FTC II 0.35 %MAC); round-3 re-check running | feat/analyses | vertical-slice steps 1–7 |
| T09 | Service layer, HTTP API, MCP server, report export | worker | T04 | PR #31: re-check passed (0732735: all original findings fixed under variant attacks; D6 interval soundness 0 violations in 21,872 samples) → numerically verified; new low RS1 (CDN Swagger), RS2 (token printed, not one-time), RS3 (report rounds intervals inward), nits RS4/RS5 — being fixed on feat/web with the token bootstrap; merge #18 → #31 → #28 back-to-back (web needs the bootstrap) | feat/service | every tool backed by real computation |
| T10 | Web IDE | worker | T09 | PR #28: token bootstrap done (7dedf16: single-use 300 s HMAC launch code → same-origin exchange → sessionStorage; --ui-origin loopback allow-list feeding Host/Origin/CORS/WS; --ui-dir same-origin UI; strict CSP; Swagger pages off; RS1–RS3, RS5 fixed; Vite dev CORS hole found and closed); e2e 21 pass in dev + served modes (workflow.spec needs analyses plugin); combined web+service re-check running | feat/web | e2e test against live API |
| T11 | Independent verification of each module | verifiers | each | todo | verify/* | review report + added tests |
| T12 | Control on python-control, PID, sysid, controller contract | worker | — | PR #22: re-check found R1 high (phase crossover dropped at Im L = 0), R2–R7, R8 medium (engage ignores A3), nits; fix round running | feat/control | ARE/margin cross-checks |
| T15 | Estimation: KF/EKF/UKF, sensors, GNSS/INS | worker | — | PR #21: re-check of orchestrator fix b2b8e59 found T1 high regression (zero-variance column unchecked → indefinite R accepted), T2/T3 (unit-invariance vs round-off conflict: unresolvable from M alone), T4 overflow, T5 α=1 evidence design-dependent; fix round running: strict unit-invariant default + caller-declared round-off (Higham γ_k bound) + stable UT form + pre-registered α study | feat/estimation | NEES/NIS consistency |
| T13 | AVL/XFOIL project-local builds, adapters, cross-validation | worker | T05 | PR #34: verified — D1 high (twin-fin rudder parity vs D-020), D2–D8 (XFOIL normalisation, AVL lattice convergence, Ladson model-form uncertainty, overstated cross-validation, licence evidence); fix round running incl. AVL check of geometry RC1 | feat/avl-xfoil | D-015 cross-validation report |
| T17 | Experimental benchmark database + solver scoring | worker | — | PR #32: re-check (29666cb): D1, D5–D8 fixed, results reproduce bit-identically; R-D1 medium (Report 586 α_L0/c_m,ac scored with unsourced estimates; NACA R-460 pp.45–46 limits verified by orchestrator → ±0.20°/±0.004 stated), R-D2–R-D5 small; fix running, then merge | feat/benchmarks | double transcription; per-solver error stats |
| T18 | JSBSim cross-validation of 6-DOF | — | T07 | todo | feat/jsbsim | trajectory agreement report |
| T19 | Execution layer: resource estimation, budgets, portable limits, checkpointing, remote worker | — | T04,T05 | todo (after #18,#20) | feat/execution | D-018 rules; tests on 3 OS where possible |
| T20 | Benchmark harness + measured system requirements (incl. Docker tier emulation) | worker | — | PR #33: harness + cost models done; all numbers host_loaded (load 10–32 from parallel agents) — quiet-host re-run pending before any requirement is published; workloads for unmerged modules stubbed | feat/benchmarks-perf | measured CPU/RAM/disk per workload; requirements doc generated from data |
| T16 | Geometry: airfoils, lofting, mesh properties, STL/OBJ/glTF/STEP | worker | T04 | PR #27: re-check confirmed D1/D2/D4; found RC1 (aero translation −y twist; → #20), RC2 major (error estimate 5.4× low on kinks), RC3–RC8 incl. RC4 regression, RC6 per-platform cad licence pin; fix round running | feat/geometry | analytic volume/area convergence; export round-trip |
| T21 | Desktop app (Tauri), secure updater, release pipeline (owner request 2026-12-10) | worker | T09,T10 | design + implementation running; Actions runs and any publishing need owner authorisation; signing keys never handled by agents | feat/desktop | lifecycle tests (update, tamper, rollback, deferral); no telemetry |
| T22 | Standalone 2D airfoil workspace (owner request 2026-12-10) | worker | T13,T16,T05,T32,T09,T10 | research + design running (databases licence check, solver ladder incl. CFD, optimisation, validation plan) | feat/airfoil-workspace | design doc with sources; then implementation waves |
| T14 | Licence compliance: policy, audits, SBOM, notices, CI | worker | T01 | done (#17) | feat/compliance | CI fails on disallowed licence; SBOMs + notices generated |

## Blockers / notes
- GitHub secret scanning is unavailable for this private repository on the current plan (API 422);
  mitigation: no secrets used anywhere.
- Integration rule since #17: any PR that changes dependencies must regenerate THIRD_PARTY_NOTICES.md
  (`uv run python scripts/generate_notices.py`) and pass `scripts/license_audit.py`; the orchestrator
  does this when merging branches that predate #17. npm licence checks are still to be added (with web/).
- Licence: GPL-3.0-or-later adopted (D-016), evidence-based; LICENSE/NOTICE on main.
- Open defect tests marked ignore/xfail: core D1,D3,D5–D9 → issue #23 (fix in progress, fix/core-edge-cases).
- 2026-12-10 17:10 UTC onward: GitHub returns HTTP 500 on every pull-request create in this repo (CLI and REST, any branch, minimal body); pushes, compare, issues work; githubstatus shows no incident. Resolved ~17:25 UTC (PRs #27–#30 created). If it persists when a branch has passed verification and the local gate, merge locally with `--no-ff`; the merge commit cites the verification report, which stands as the independent review record.
