# Progress and task ledger

Owned by the orchestrator. Last updated: 2026-12-10.

## State
- Skeleton, conventions, revised architecture (D-009). Hosted CI removed (D-017); local gate `scripts/check.sh`.
- Rust workspace: core, atmos, dynamics, sim, py (stubs). Python ext builds; 1 smoke test.

## Ledger
| ID | Task | Owner | Deps | Status | Branch | Acceptance |
|---|---|---|---|---|---|---|
| T01 | Skeleton, conventions, contracts, CI | orchestrator | — | done | main | builds; docs present |
| T02 | Rust core math | worker | T01 | merged (#15); defect fixes merged (#24, incl. D10 weight correction); verified | feat/core-math | ARCHITECTURE §5; analytic + convergence tests |
| T03 | Rust atmosphere/env | worker | T01 | PR #19: verified (physics correct; D1 Dryden round-off high, D2/D4/D5 low); fix round running | feat/atmos | US1976 tables; Dryden variance/PSD tests |
| T04 | Canonical model, revision store, analysis graph | worker | T01 | PR #18: fix round 2 done (eee930b: key/3, crash-consistent log, D-019 approvals); round-3 adversarial re-check running | feat/model-graph | ARCHITECTURE §1–3; invalidation tests |
| T05 | Solver adapters wave 1 (AeroSandbox, NeuralFoil) | worker | T01 | PR #20: verified (D1 major twin-fin rudder, D2–D8); fix round running | feat/adapters-aero | analytic + oracle checks |
| T06 | Landscape research, capability matrix, reference aircraft data, licensing | worker | — | merged (#16), data independently re-transcribed | feat/research | verified citations only |
| T07 | Rust 6-DOF dynamics, trim, linearisation, bindings | worker | T02,T03 | PR #30; in verification (verify/dynamics); needs #19 first; core gaps → #26 | feat/dynamics | invariants; trim residual; linear≈nonlinear |
| T08 | Discipline analyses: sizing, mass, propulsion, performance, stability | worker | T04,T05,T06 | PR #29: verified (equations ok; D2/D3/D5 major: mission error estimate, domain flags, Navion x_np reference CG); fix round running | feat/analyses | vertical-slice steps 1–7 |
| T09 | Service layer, HTTP API, MCP server, report export | worker | T04 | PR #31; in verification (verify/service, security focus); lands after #18; mesh route after #27 | feat/service | every tool backed by real computation |
| T10 | Web IDE | worker | T09 | PR #28; in verification (verify/web); e2e graph steps blocked until an analyses plugin merges; mesh route pending in T09 | feat/web | e2e test against live API |
| T11 | Independent verification of each module | verifiers | each | todo | verify/* | review report + added tests |
| T12 | Control on python-control, PID, sysid, controller contract | worker | — | PR #22: verified (LQR/PID/sysid/signs ok; margins D1/D2 high, D3–D10); fix round running; python-control 0.10.2 margin bug documented, not relied on | feat/control | ARE/margin cross-checks |
| T15 | Estimation: KF/EKF/UKF, sensors, GNSS/INS | worker | — | PR #21: verified (equations correct; D1–D9 robustness); fix round running | feat/estimation | NEES/NIS consistency |
| T13 | AVL/XFOIL project-local builds, adapters, cross-validation | worker | T05 | in progress | feat/avl-xfoil | D-015 cross-validation report |
| T17 | Experimental benchmark database + solver scoring | worker | — | PR #32 (14 cases, 1038 values, 313/313 blind second read); in verification (verify/benchmarks) | feat/benchmarks | double transcription; per-solver error stats |
| T18 | JSBSim cross-validation of 6-DOF | — | T07 | todo | feat/jsbsim | trajectory agreement report |
| T19 | Execution layer: resource estimation, budgets, portable limits, checkpointing, remote worker | — | T04,T05 | todo (after #18,#20) | feat/execution | D-018 rules; tests on 3 OS where possible |
| T20 | Benchmark harness + measured system requirements (incl. Docker tier emulation) | worker | — | PR #33: harness + cost models done; all numbers host_loaded (load 10–32 from parallel agents) — quiet-host re-run pending before any requirement is published; workloads for unmerged modules stubbed | feat/benchmarks-perf | measured CPU/RAM/disk per workload; requirements doc generated from data |
| T16 | Geometry: airfoils, lofting, mesh properties, STL/OBJ/glTF/STEP | worker | T04 | PR #27; in verification (verify/geometry, incl. `cad` extra licence review) | feat/geometry | analytic volume/area convergence; export round-trip |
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
