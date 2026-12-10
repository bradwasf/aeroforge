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
| fastapi, uvicorn, pydantic | `server` extra | local API for the web UI |
| pyarrow | `io` extra | Parquet export |
| cadquery-ocp (OCP; bundles OpenCASCADE, pulls vtk) | `cad` extra | optional B-rep loft + STEP export (`aeroforge.geometry.cad`). Wheel metadata: cadquery-ocp Apache-2.0, vtk BSD. The bundled OpenCASCADE and VTK third-party libraries carry no licence files in the wheels → reviewed: accepted with conditions, pinned to these versions and to the reviewed wheels (macOS arm64/x86_64; vtk also Linux cp313). Other wheels (cadquery-ocp Linux/Windows, vtk Windows) are `needs-review`; see docs/licensing-compliance.md §9. ≈ 0.9 GB installed (OCP 237 MB + vtk 591 MB) |
| pytest, hypothesis, ruff, mypy, maturin, pip-audit, httpx | dev | testing, lint, build, audit |
| cyclonedx-bom | dev | CycloneDX SBOM generation (`scripts/generate_sbom.sh`) |
| control (python-control) | oracle | independent cross-check of control results |
| aerosandbox | oracle | independent cross-check of VLM/LLT/atmosphere results |
| jupyterlab, matplotlib, nbconvert | notebooks | executable examples |

## JavaScript (web/)
Recorded when the UI is scaffolded.

## Not used (and why)
- `uom` type-level units: friction with nalgebra/PyO3 (DECISIONS D-004).
- Custom linear algebra / Riccati solvers: mature implementations exist (D-002, D-003).
