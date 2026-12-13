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
| cadquery-ocp (OCP; bundles OpenCASCADE, pulls vtk) | `cad` extra | optional B-rep loft + STEP export (`aeroforge.geometry.cad`). Wheel metadata: cadquery-ocp Apache-2.0, vtk BSD. The bundled OpenCASCADE and VTK third-party libraries carry no licence files in the wheels → reviewed: accepted with conditions, pinned to these versions and to the reviewed wheels (macOS arm64/x86_64; vtk also Linux cp313). Other wheels (cadquery-ocp Linux/Windows, vtk Windows) are `needs-review`; see docs/licensing-compliance.md §9. ≈ 0.9 GB installed (OCP 237 MB + vtk 591 MB) |
| pytest, hypothesis, ruff, mypy, maturin, pip-audit, httpx | dev | testing, lint, build, audit |
| control (python-control) | `control` extra | LTI tooling (margins, LQR, discretisation, interconnection) for aeroforge.control |
| psutil (BSD-3-Clause) | runtime | portable process limits (`aeroforge.portable.limits`, issue #25): process-tree resident-set / CPU-time sampling and tree kill on Windows, macOS and Linux; also the benchmark harness (`benchmarks/`) |
| cyclonedx-bom | dev | CycloneDX SBOM generation (`scripts/generate_sbom.sh`) |
| jsonschema (MIT) | dev | validates the draft contract schemas in `docs/contracts/schemas/`, the component-manager schemas and the benchmark case files against `validation/benchmarks/schema/` (tests only) |
| aerosandbox | oracle | independent cross-check of VLM/LLT/atmosphere results |
| aerosandbox 4.2.10, neuralfoil 0.3.3 | `aero` extra | solver adapters (`aeroforge.solvers.aero`) |
| jupyterlab, matplotlib, nbconvert | notebooks | executable examples |

### `aero` extra — licences and installed size (verified 2026-12-10)
Licences read from each installed package's `METADATA` (`License`/`License-Expression`, or the
trove classifier where the field is free text). Sizes are `du -sk` of the installed package
directories in `.venv` (macOS arm64, CPython 3.13).

| Package (version) | Pulled in by | Licence (from metadata) | Installed size |
|---|---|---|---|
| aerosandbox 4.2.10 | aero | MIT | 19.6 MiB |
| neuralfoil 0.3.3 | aero, aerosandbox | MIT | 7.3 MiB |
| casadi 3.8.2 | aerosandbox | **LGPL-3.0-or-later** | 171.7 MiB |
| pandas 3.1.2 | aerosandbox | BSD-3-Clause | 52.9 MiB |
| matplotlib 3.11.2 | aerosandbox | PSF-style matplotlib licence | 27.7 MiB |
| fonttools 4.69.1, pillow 13.0.0, contourpy 1.4.0, kiwisolver 1.5.1, cycler 0.12.1, pyparsing 3.3.3 | matplotlib | MIT, MIT-CMU, BSD-3-Clause, BSD, BSD, MIT | 31.2 MiB together |
| seaborn 0.13.2 | aerosandbox | BSD | 1.1 MiB |
| dill 0.4.1, sortedcontainers 2.4.0, tqdm 4.70.1 | aerosandbox | BSD-3-Clause, Apache-2.0, MPL-2.0 AND MIT | 1.2 MiB together |
| python-dateutil 4.0.0, tzdata 2026.6 | pandas | BSD-3-Clause, Apache-2.0 | 3.2 MiB together |

Total for the extra's closure beyond numpy/scipy: ≈ 314 MiB (casadi alone 172 MiB); the whole
dev `.venv` with `--extra aero --group oracle` is 564 MiB. casadi is LGPL-3.0+: AeroForge only
imports it (unmodified, dynamically loaded through AeroSandbox), which GPL-3.0-or-later permits: only casadi's own LGPL-3.0-or-later libraries load, and AeroForge never calls casadi `nlpsol`/`Opti`, so its EPL plugins never load (see `docs/licensing-compliance.md`).

## External solver executables (optional; built locally, separate programs)
| Program | Built by | Licence (source headers) | Toolchain | Size |
|---|---|---|---|---|
| AVL 3.52 | `scripts/build_avl.sh` → `.tools/bin/avl` | GPL-2.0-or-later (+ plotlib LGPL-2.0-or-later) | gfortran + C compiler, make; Windows: MSYS2/MinGW-w64 (documented, untested) | binary 0.74 MiB (macOS arm64); tarballs 6 MiB + build trees 20 MiB in `.tools/` for both |
| XFOIL 6.99 | `scripts/build_xfoil.sh` → `.tools/bin/xfoil` | GPL-2.0-or-later (+ plotlib LGPL-2.0-or-later) | as AVL | binary 0.70 MiB (macOS arm64) |

Both are optional: adapters report them unavailable and their tests skip with the build
command as the reason. Tarballs are downloaded over HTTPS and verified by SHA-256 before
building; see `licenses/policy.toml` (`ecosystem = "external"`) and docs/modules/avl-xfoil.md.

## Desktop app (desktop/; its own Cargo workspace and lock)
| Component | Purpose | Licence |
|---|---|---|
| tauri =2.13.0, tauri-build =2.8.0 | native shell (system webview: WKWebView, WebView2, WebKitGTK) | Apache-2.0 OR MIT |
| tauri-plugin-updater =2.14.1 | signed updates (minisign), install | Apache-2.0 OR MIT |
| reqwest 0.13 (rustls, platform verifier), hyper 1 / hyper-util / http-body-util | update transport policy; local service calls | MIT / Apache-2.0 |
| tokio, serde/serde_json, semver, sha2, base64, url, thiserror, log, bytes | runtime, data, versions, hashing | MIT / Apache-2.0 |
| tempfile | tests | MIT / Apache-2.0 |
| @tauri-apps/cli 2.13.0 (npm, project-local) | build, bundling, `tauri signer` | Apache-2.0 OR MIT |
| python-build-standalone CPython 3.13 (via `uv python install`, checksum-verified) | the bundled Python runtime (without Tcl/Tk, IDLE, its test suite, pip, `ensurepip` and the unused shared `libpython`: `docs/release/sizes.md`) | PSF-2.0 (+ bundled libraries' licences); project MPL-2.0 |
| XFOIL 6.99, AVL 3.52 (built from the official tarballs, when feat/avl-xfoil is merged) | bundled essential solvers | GPL-2.0-or-later (source shipped in the installer) |

Per-installer inventories and the bundling gate: `desktop/scripts/installer_notices.py`
(`docs/release/third-party.md`). Runtime size per package: `desktop/scripts/runtime_sizes.py`
(`docs/release/sizes.md`).
The Python `cryptography` package (already in the lock) is used by the release verifier
(`desktop/scripts/verify_release.py`).

## JavaScript (web/)
Recorded when the UI is scaffolded.

## Not used (and why)
- `uom` type-level units: poor interoperability with nalgebra and PyO3; AeroForge uses SI-only `f64` internals with exact conversions at I/O boundaries and `_deg` suffixes on degree fields.
- Custom linear algebra / Riccati solvers: mature implementations exist (nalgebra for Rust linear algebra; SciPy and python-control for Python control design and estimation).

## Project-local CFD programs (optional; built from source, separate programs; T22-05)
| Program | Built by | Licence | Toolchain |
|---|---|---|---|
| SU2 8.6.0 (serial, OpenMP, MPI) | `scripts/build_su2.sh [--variant omp\|mpi]` → `.tools/opt/su2-8.6.0-<variant>/` | LGPL-2.1-or-later (+ compiled-in Eigen MPL-2.0, MEL LGPL-3.0-or-later, CLI11 BSD-3-Clause, CGNS Zlib, HDF5 BSD-style); METIS/ParMETIS and TecIO excluded | C/C++17 compiler (OpenMP-capable GCC for `omp`), zlib; Meson 1.9.1 + Ninja 1.13.0 in an isolated hash-pinned venv |
| Open MPI 5.0.11 (MPI variant only) | built by `scripts/build_su2.sh --variant mpi` → `.tools/opt/openmpi-5.0.11/` | BSD-3-Clause-Open-MPI (+ bundled BSD components) | C compiler, make |
| Construct2D 2.1.4 | `scripts/build_construct2d.sh` → `.tools/opt/construct2d-2.1.4/` | GPL-3.0-or-later | gfortran |

Sizes, build times and the Windows route: docs/modules/airfoil-cfd-builds.md and
validation/reports/airfoil-cfd-builds.md. Evidence: `licenses/policy.toml` (`ecosystem = "external"`).
