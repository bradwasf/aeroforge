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
| pytest, hypothesis, ruff, mypy, maturin, pip-audit, httpx | dev | testing, lint, build, audit |
| cyclonedx-bom | dev | CycloneDX SBOM generation (`scripts/generate_sbom.sh`) |
| control (python-control) | oracle | independent cross-check of control results |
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
imports it (unmodified, dynamically loaded through AeroSandbox), which needs to be considered in
the licensing decision (D-008/D-011).

## External solver executables (optional; built locally, separate programs)
| Program | Built by | Licence (source headers) | Toolchain | Size |
|---|---|---|---|---|
| AVL 3.52 | `scripts/build_avl.sh` → `.tools/bin/avl` | GPL-2.0-or-later (+ plotlib LGPL-2.0-or-later) | gfortran + C compiler, make; Windows: MSYS2/MinGW-w64 (documented, untested) | binary 0.74 MiB (macOS arm64); tarballs 6 MiB + build trees 20 MiB in `.tools/` for both |
| XFOIL 6.99 | `scripts/build_xfoil.sh` → `.tools/bin/xfoil` | GPL-2.0-or-later (+ plotlib LGPL-2.0-or-later) | as AVL | binary 0.70 MiB (macOS arm64) |

Both are optional: adapters report them unavailable and their tests skip with the build
command as the reason. Tarballs are downloaded over HTTPS and verified by SHA-256 before
building; see `licenses/policy.toml` (`ecosystem = "external"`) and docs/modules/avl-xfoil.md.

## JavaScript (web/)
Recorded when the UI is scaffolded.

## Not used (and why)
- `uom` type-level units: friction with nalgebra/PyO3 (DECISIONS D-004).
- Custom linear algebra / Riccati solvers: mature implementations exist (D-002, D-003).
