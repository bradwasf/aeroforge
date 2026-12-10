# Progress and task ledger

Last updated: 2026-12-10 (orchestrator). The orchestrator owns this file.

## Current state
- Repository skeleton, Cargo workspace (7 crates), maturin build, conventions and contracts done.
- Python extension builds and imports (`uv sync && uv run pytest`: 1 smoke test passes).

## Task ledger
| ID | Task | Owner | Depends on | Status | Branch | Acceptance criteria |
|---|---|---|---|---|---|---|
| T01 | Skeleton, conventions, contracts, CI | orchestrator | — | in progress | main | workspace builds, docs present, CI green |
| T02 | Core math (aeroforge-core) | worker:core | T01 | todo | feat/core-math | contract in ARCHITECTURE.md; analytic/convergence tests |
| T03 | Atmosphere/env (aeroforge-atmos) | worker:atmos | T01 | todo | feat/atmos | US1976 table agreement; Dryden PSD/variance tests |
| T04 | Aerodynamics (aeroforge-aero) | worker:aero | T01 | todo | feat/aero | thin-airfoil analytic, elliptic LLT/VLM limits, convergence |
| T05 | Control library (Python) | worker:control | T01 | todo | feat/control | cross-check vs python-control oracle |
| T06 | Research survey + sources + public aircraft data | worker:research | — | todo | feat/research | verified citations only |
| T07 | 6-DOF dynamics, trim, linearisation | worker:dynamics | T02,T03 | todo | feat/dynamics | invariants, trim residual, linear≈nonlinear |
| T08 | Propulsion | worker:propulsion | T02,T03 | todo | feat/propulsion | analytic cycle checks |
| T09 | Python bindings + sim/MC infra | worker:bindings | T07 | todo | feat/bindings | reproducible MC, parity tests |
| T10 | Estimation (Python) | worker:estimation | T05 | todo | feat/estimation | NEES/NIS consistency |
| T11 | Web workspace + API server | worker:frontend | T09 | todo | feat/web | every view backed by API; e2e test |
| T12 | Independent verification passes | verifier(s) | each module | todo | verify/* | review report + added tests |
| T13 | Design/optimisation | worker:design | T07,T08 | todo | feat/design | — |

## Blockers
None.
