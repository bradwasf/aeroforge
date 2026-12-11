# Dependencies

All versions are pinned by lockfiles (`Cargo.lock`, `uv.lock`, `web/package-lock.json`).
Licences are checked automatically against `licenses/policy.toml`; see
`docs/licensing-compliance.md` and the generated `THIRD_PARTY_NOTICES.md`.

## Rust (runtime)
| Crate | Purpose | Licence |
|---|---|---|
| nalgebra 0.33 | vectors, matrices, quaternions, decompositions, eigenvalues | Apache-2.0 |
| serde / serde_json / toml | config and data I/O | MIT/Apache-2.0 |
| thiserror 2 | error types | MIT/Apache-2.0 |
| rand 0.10 / rand_chacha / rand_distr | seeded reproducible randomness | MIT/Apache-2.0 |
| rayon 1.12 | data-parallel batch / Monte Carlo | MIT/Apache-2.0 |
| pyo3 0.30 / numpy 0.30 | Python bindings | MIT/Apache-2.0 / BSD-2 |

## Rust (dev)
approx 0.5 (matches nalgebra's), proptest 1.11.

## Python
| Package | Group | Purpose |
|---|---|---|
| numpy, scipy | runtime | arrays; ARE solvers, signal processing, optimisation, statistics |
| fastapi (≥ 0.166, the tested floor), uvicorn, websockets, pydantic | `server` extra | local API for the web UI |
| matplotlib | `report` extra | report plots (SVG); licence accepted with evidence, `licenses/policy.toml` |
| httpx | `ai` extra | optional assistant endpoint client |
| mcp | `mcp` extra | MCP server for AI agents |
| pyarrow | `io` extra | Parquet export |
| pytest, hypothesis, ruff, mypy, maturin, pip-audit, httpx | dev | testing, lint, build, audit |
| control (python-control) | `control` extra | LTI tooling (margins, LQR, discretisation, interconnection) for aeroforge.control (D-009) |
| cyclonedx-bom | dev | CycloneDX SBOM generation (`scripts/generate_sbom.sh`) |
| jsonschema (MIT) | dev | validates the draft contract schemas in `docs/contracts/schemas/` (tests only) |
| aerosandbox | oracle | independent cross-check of VLM/LLT/atmosphere results |
| jupyterlab, matplotlib, nbconvert | notebooks | executable examples |

## JavaScript (web/)
Recorded when the UI is scaffolded.

## Not used (and why)
- `uom` type-level units: friction with nalgebra/PyO3 (DECISIONS D-004).
- Custom linear algebra / Riccati solvers: mature implementations exist (D-002, D-003).

## Project-local CFD programs (optional; built from source, separate programs; T22-05)
| Program | Built by | Licence | Toolchain |
|---|---|---|---|
| SU2 8.6.0 (serial, OpenMP, MPI) | `scripts/build_su2.sh [--variant omp\|mpi]` → `.tools/opt/su2-8.6.0-<variant>/` | LGPL-2.1-or-later (+ compiled-in Eigen MPL-2.0, MEL LGPL-3.0-or-later, CLI11 BSD-3-Clause, CGNS Zlib, HDF5 BSD-style); METIS/ParMETIS and TecIO excluded | C/C++17 compiler (OpenMP-capable GCC for `omp`), zlib; Meson 1.9.1 + Ninja 1.13.0 in an isolated hash-pinned venv |
| Open MPI 5.0.11 (MPI variant only) | built by `scripts/build_su2.sh --variant mpi` → `.tools/opt/openmpi-5.0.11/` | BSD-3-Clause-Open-MPI (+ bundled BSD components) | C compiler, make |
| Construct2D 2.1.4 | `scripts/build_construct2d.sh` → `.tools/opt/construct2d-2.1.4/` | GPL-3.0-or-later | gfortran |

Sizes, build times and the Windows route: docs/modules/airfoil-cfd-builds.md and
validation/reports/airfoil-cfd-builds.md. Evidence: `licenses/policy.toml` (`ecosystem = "external"`).
