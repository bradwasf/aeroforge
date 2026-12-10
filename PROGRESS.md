# Progress and task ledger

Owned by the orchestrator. Last updated: 2026-12-10.

## State
- Skeleton, conventions, revised architecture (D-009), CI/security workflows on `main`.
- Rust workspace: core, atmos, dynamics, sim, py (stubs). Python ext builds; 1 smoke test.

## Ledger
| ID | Task | Owner | Deps | Status | Branch | Acceptance |
|---|---|---|---|---|---|---|
| T01 | Skeleton, conventions, contracts, CI | orchestrator | — | done | main | builds; docs present |
| T02 | Rust core math | worker | T01 | PR #15, in verification | feat/core-math | ARCHITECTURE §5; analytic + convergence tests |
| T03 | Rust atmosphere/env | worker | T01 | in progress | feat/atmos | US1976 tables; Dryden variance/PSD tests |
| T04 | Canonical model, revision store, analysis graph | worker | T01 | PR #18, in verification | feat/model-graph | ARCHITECTURE §1–3; invalidation tests |
| T05 | Solver adapters wave 1 (AeroSandbox, NeuralFoil) | worker | T01 | in progress | feat/adapters-aero | analytic + oracle checks |
| T06 | Landscape research, capability matrix, reference aircraft data, licensing | worker | — | in progress | feat/research | verified citations only |
| T07 | Rust 6-DOF dynamics, trim, linearisation, bindings | worker | T02,T03 | in progress | feat/dynamics | invariants; trim residual; linear≈nonlinear |
| T08 | Discipline analyses: sizing, mass, propulsion, performance, stability | worker | T04,T05,T06 | in progress | feat/analyses | vertical-slice steps 1–7 |
| T09 | Service layer, HTTP API, MCP server, report export | worker | T04 | in progress | feat/service | every tool backed by real computation |
| T10 | Web IDE | worker | T09 | in progress | feat/web | e2e test against live API |
| T11 | Independent verification of each module | verifiers | each | todo | verify/* | review report + added tests |
| T12 | Control on python-control, PID, sysid, controller contract | worker | — | in progress | feat/control | ARE/margin cross-checks |
| T15 | Estimation: KF/EKF/UKF, sensors, GNSS/INS | worker | — | in progress | feat/estimation | NEES/NIS consistency |
| T13 | JSBSim cross-check, AVL/XFOIL adapters | — | T07,T05 | todo | feat/adapters-2 | — |
| T16 | Geometry: airfoils, lofting, mesh properties, STL/OBJ/glTF/STEP | worker | T04 | in progress | feat/geometry | analytic volume/area convergence; export round-trip |
| T14 | Licence compliance: policy, audits, SBOM, notices, CI | worker | T01 | done (#17) | feat/compliance | CI fails on disallowed licence; SBOMs + notices generated |

## Blockers / notes
- GitHub secret scanning is unavailable for this private repository on the current plan (API 422);
  mitigation: no secrets used anywhere; CI needs none.
- Integration rule since #17: any PR that changes dependencies must regenerate THIRD_PARTY_NOTICES.md
  (`uv run python scripts/generate_notices.py`) and pass `scripts/license_audit.py`; the orchestrator
  does this when merging branches that predate #17. npm licence checks are still to be added (with web/).
