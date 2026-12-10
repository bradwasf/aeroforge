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
| T03 | Rust atmosphere/env | worker | T01 | PR #19: fixes done (Dryden discretisation rewritten, domain checks; main merged at 228b5a7); re-check running incl. sourced ISA+ΔT temperature bounds | feat/atmos | US1976 tables; Dryden variance/PSD tests |
| T04 | Canonical model, revision store, analysis graph | worker | T01 | PR #18: round-3 re-check found R1 (class-level objects in key), R2 (notebook/exec globals), R5 (recovery adopts copied/forged lines) major + R3/R4/R6/R7; fix round 3 running | feat/model-graph | ARCHITECTURE §1–3; invalidation tests |
| T05 | Solver adapters wave 1 (AeroSandbox, NeuralFoil) | worker | T01 | PR #20: re-check passed D1 (all tail layouts) + D2/D3/D7/D8; found R1 medium (centre-line fin doubled) + R2–R6 minor; fix round running; merges after #18 (carries its commits) | feat/adapters-aero | analytic + oracle checks |
| T06 | Landscape research, capability matrix, reference aircraft data, licensing | worker | — | merged (#16), data independently re-transcribed | feat/research | verified citations only |
| T07 | Rust 6-DOF dynamics, trim, linearisation, bindings | worker | T02,T03 | PR #30: fixes done (ce9ded2: windmill-brake + Johnson 2004 VRS, exact actuator lags, rate clamp, trim seeds); re-check running (blade-stall flag and 0.5 rate-clamp default under review); core gaps → #26 | feat/dynamics | invariants; trim residual; linear≈nonlinear |
| T08 | Discipline analyses: sizing, mass, propulsion, performance, stability | worker | T04,T05,T06 | PR #29: fixes done (b034153; Navion x_np 42.8/42.3 vs Teper 44.9 %MAC reported honestly); re-check running | feat/analyses | vertical-slice steps 1–7 |
| T09 | Service layer, HTTP API, MCP server, report export | worker | T04 | PR #31: verified — D2 CRITICAL DNS rebinding→approve, D1 no Origin/CSRF, D3 no credential, D6 non-bound uncertainty verdicts; fix round running (Host allow-list, Origin check, per-start token, interval arithmetic) | feat/service | every tool backed by real computation |
| T10 | Web IDE | worker | T09 | PR #28: fixes done (9f14a94; D1–D12, D14–D16; feat/service merged; 202 report jobs + 409 over_budget UI); next: token bootstrap after service fix, then one combined re-check. Service follow-ups: configurable WS origin allow-list for alternate UI ports, report CSP header | feat/web | e2e test against live API |
| T11 | Independent verification of each module | verifiers | each | todo | verify/* | review report + added tests |
| T12 | Control on python-control, PID, sysid, controller contract | worker | — | PR #22: fixes done (certified margins/H∞, Riccati refinement, contract resolved); python-control → optional extra (D-021); re-check running | feat/control | ARE/margin cross-checks |
| T15 | Estimation: KF/EKF/UKF, sensors, GNSS/INS | worker | — | PR #21: fixes done (D1–D9); re-check running incl. evidence-based UKF α default | feat/estimation | NEES/NIS consistency |
| T13 | AVL/XFOIL project-local builds, adapters, cross-validation | worker | T05 | PR #34: AVL/XFOIL builds + adapters done; independent verification running (incl. XFOIL vs Ladson experiment) | feat/avl-xfoil | D-015 cross-validation report |
| T17 | Experimental benchmark database + solver scoring | worker | — | PR #32: verified (209/209 third read, hashes/licences ok); D1 wing Re 0.37–0.55× test, D2–D4 uncertainty semantics + Report 586 usage; fix round running | feat/benchmarks | double transcription; per-solver error stats |
| T18 | JSBSim cross-validation of 6-DOF | — | T07 | todo | feat/jsbsim | trajectory agreement report |
| T19 | Execution layer: resource estimation, budgets, portable limits, checkpointing, remote worker | — | T04,T05 | todo (after #18,#20) | feat/execution | D-018 rules; tests on 3 OS where possible |
| T20 | Benchmark harness + measured system requirements (incl. Docker tier emulation) | worker | — | PR #33: harness + cost models done; all numbers host_loaded (load 10–32 from parallel agents) — quiet-host re-run pending before any requirement is published; workloads for unmerged modules stubbed | feat/benchmarks-perf | measured CPU/RAM/disk per workload; requirements doc generated from data |
| T16 | Geometry: airfoils, lofting, mesh properties, STL/OBJ/glTF/STEP | worker | T04 | PR #27: fixes done (3f2fc49: −y orientation, Richardson errors, cad extra accepted-with-conditions); re-check running incl. licence-policy merge analysis vs #22 | feat/geometry | analytic volume/area convergence; export round-trip |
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
