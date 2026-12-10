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
| cyclonedx-bom | dev | CycloneDX SBOM generation (`scripts/generate_sbom.sh`) |
| control (python-control) | oracle | independent cross-check of control results |
| aerosandbox | oracle | independent cross-check of VLM/LLT/atmosphere results |
| jupyterlab, matplotlib, nbconvert | notebooks | executable examples |

## Desktop app (desktop/; its own Cargo workspace and lock, D-022)
| Component | Purpose | Licence |
|---|---|---|
| tauri =2.13.0, tauri-build =2.8.0 | native shell (system webview: WKWebView, WebView2, WebKitGTK) | Apache-2.0 OR MIT |
| tauri-plugin-updater =2.14.1 | signed updates (minisign), install | Apache-2.0 OR MIT |
| reqwest 0.13 (rustls, platform verifier), hyper 1 / hyper-util / http-body-util | update transport policy; local service calls | MIT / Apache-2.0 |
| tokio, serde/serde_json, semver, sha2, base64, url, thiserror, log, bytes | runtime, data, versions, hashing | MIT / Apache-2.0 |
| tempfile | tests | MIT / Apache-2.0 |
| @tauri-apps/cli 2.13.0 (npm, project-local) | build, bundling, `tauri signer` | Apache-2.0 OR MIT |
| python-build-standalone CPython 3.13 (via `uv python install`, checksum-verified) | the bundled Python runtime | PSF-2.0 (+ bundled libraries' licences); project MPL-2.0 |
| XFOIL 6.99, AVL 3.52 (built from the official tarballs, when feat/avl-xfoil is merged) | bundled essential solvers | GPL-2.0-or-later (source shipped in the installer) |

Per-installer inventories: `desktop/scripts/installer_notices.py` (`docs/release/third-party.md`).
The Python `cryptography` package (already in the lock) is used by the release verifier
(`desktop/scripts/verify_release.py`).

## JavaScript (web/)
Recorded when the UI is scaffolded.

## Not used (and why)
- `uom` type-level units: friction with nalgebra/PyO3 (DECISIONS D-004).
- Custom linear algebra / Riccati solvers: mature implementations exist (D-002, D-003).
