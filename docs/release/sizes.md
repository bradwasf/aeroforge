# Installer and update sizes (measured)

Owner constraints (T23, binding): **never sacrifice engineering functionality or solver fidelity to
reduce installer size**, and require no AI, telemetry, accounts or subscriptions. A heavy optional
component may move to the T23 component manager (on-demand, user-initiated, SHA-pinned) only if
the base product still works fully for its core workflows without it, and only with a
functional-impact analysis. Sizes are measured, never budgeted against functionality.

## 1. Python runtime after the merge wave (issue #60)

Measured 2026-12-11 on macOS 27.2 arm64. Both runtimes were built by
`desktop/scripts/build_runtime.py` with every `pyproject.toml` extra (`ai`, `aero`, `cad`,
`control`, `io`, `mcp`, `report`, `server`): **before** from main `22d087d`, **after** from
branch `fix/installer-bundling` (built with the test-only `--allow-licence-blockers`, because the
release build now stops on the licence blockers of §3). Measured with
`desktop/scripts/runtime_sizes.py RUNTIME --json OUT`: every regular file counted once, symlinks
skipped, each file attributed to the distribution whose `RECORD` lists it (a compiled `.pyc` to
its source's distribution). Bytes are file sizes; MiB = 2^20 bytes.

| Part | Before (bytes) | After (bytes) | Change |
|---|---:|---:|---:|
| site-packages | 1,528,924,338 | 1,406,991,083 | −121,933,255 |
| standard library (`lib/python3.13`) | 23,098,369 | 21,127,839 | −1,970,530 |
| `bin/` (the statically linked `python3.13` and launchers) | 17,696,107 | 17,695,411 | −696 |
| `lib/libpython3.13.dylib` | 17,661,424 | 0 | −17,661,424 |
| `include/`, `lib/pkgconfig/` (kept) | 1,831,129 | 1,831,129 | 0 |
| `share/`, `BUILD`, `RUNTIME.json` | 38,667 | 53,170 | +14,503 |
| **Runtime total** | **1,589,250,034 (1,515.6 MiB)** | **1,447,698,632 (1,380.6 MiB)** | **−141,551,402 (−135.0 MiB, −8.9 %)** |

The 2026-12-10 runtime (before the `aero`, `cad` and `control` extras were merged) was 478,680
KiB on disk (§5). The growth is almost entirely the packages only the `cad` extra brings (vtk,
cadquery-ocp and its proxy: 813.5 MiB after) and those only the `aero` extra brings (CasADi,
pandas, NeuralFoil, AeroSandbox, seaborn, dill, tqdm, …: 217.7 MiB after).

### 1.1 Largest packages, and why each is there

"Extra" is the lock scope (`uv export` of `uv.lock`); "required by" is the `Requires-Dist` of the
installed distributions; the last column counts the files under `python/aeroforge/` that import
the package's top-level modules (`grep -E '^\s*(import|from) <module>'`), with examples.

| Package | Before MiB | After MiB | Extra | Required by | AeroForge files importing it | Features that need it |
|---|---:|---:|---|---|---|---|
| vtk | 590.4 | 590.4 | cad | cadquery-ocp | 0 | the OCP extension module links VTK: STEP export, STEP/IGES import |
| cadquery-ocp | 223.0 | 223.0 | cad | — | 2: `geometry/cad.py`, `io/_cad_worker.py` | B-rep lofting and STEP export (`geometry.cad.write_step`, geometry node); STEP/IGES reference-geometry import (`io/reference.read_cad`) |
| casadi | 166.9 | 166.7 | aero | aerosandbox | 0 | AeroSandbox's numerics backend (`aerosandbox.numpy`); every AeroSandbox adapter |
| pyarrow | 128.0 | 122.1 | io | — | 1: `service/export.py` | Parquet export of results and experiments (CSV export needs nothing extra) |
| scipy | 92.4 | 63.5 | runtime | aeroforge, aerosandbox, control | 25 (e.g. `airfoil/checks.py`, `airfoil/families/parsec.py`) | core: airfoil geometry, solvers, control, estimation |
| pandas | 73.1 | 35.8 | aero | aerosandbox, seaborn | 0 | imported by AeroSandbox |
| matplotlib | 32.6 | 26.6 | report, control, aero, cad | aerosandbox, control, seaborn, vtk | 1: `service/report.py` | report plots; python-control imports `matplotlib.pyplot` on import, so all of `aeroforge.control` |
| numpy | 31.1 | 15.6 | runtime | (nearly everything) | 74 | core |
| fonttools | 21.5 | 13.8 | via matplotlib | matplotlib | 0 | matplotlib text/fonts |
| pillow | 12.8 | 12.8 | via matplotlib | matplotlib | 0 | matplotlib image output |
| cryptography | 11.3 | 11.2 | runtime | aeroforge | 1: `components/signing.py` | component manager signatures (Ed25519) |
| pip | 11.2 | 0 | (interpreter) | — | 0 | nothing (removed, §2) |
| aeroforge | 10.0 | 10.0 | — | — | — | the product |
| neuralfoil | 7.3 | 7.3 | aero | aerosandbox | 0 (used through AeroSandbox) | NeuralFoil 2-D polars (`solvers/aero/neuralfoil.py`) |
| control | 5.0 | 2.5 | control | — | 8 (`control/*.py`) | control design and analysis |
| pydantic-core, pydantic | 8.6 | 8.6 | runtime | pydantic, fastapi, mcp | 28 | data models, API schemas |
| aerosandbox | 4.7 | 4.6 | aero | neuralfoil | 4: `solvers/aero/_asb.py`, `asb3d.py`, `neuralfoil.py`, `translate.py` | VLM, AeroBuildup, LiftingLine adapters; aero database through them |
| mcp | 2.4 | 2.4 | mcp | — | 1: `mcp/server.py` | MCP server |
| seaborn | 2.1 | 2.1 | aero | aerosandbox | 0 | imported by AeroSandbox |
| websockets | 1.6 | 1.6 | server | — | 0 (uvicorn's WebSocket protocol) | the `/api/events` WebSocket |
| fastapi | 1.6 | 1.6 | server | — | 2: `server/app.py`, `components/service_api.py` | the local service |

No declared dependency is dead: every direct dependency in `pyproject.toml` is imported by
`python/aeroforge` (numpy 74 files, scipy 25, pydantic 28, cryptography 1, installer 1, fastapi 2,
uvicorn 1, httpx 3, mcp 1, matplotlib 1, pyarrow 1, OCP 2, aerosandbox 4, control 8), except
`websockets` and `neuralfoil`, which are used through uvicorn and AeroSandbox respectively.
Transitive dependencies are the upstream packages' own requirements and are not ours to drop.

## 2. Reductions made (no functional change)

`build_runtime.py` removes, after installing and before compiling bytecode (bytes from
`RUNTIME.json` `package_modifications` / `interpreter_removals` and §1):

| Removed | Files | Saving | Why it is safe |
|---|---:|---:|---|
| upstream test suites (`tests`/`test` directories in third-party packages: scipy 16.3 MiB of sources, pandas 14.6, numpy 6.6, pyarrow 2.5, matplotlib 2.2, control 1.0, …) | 2,633 | 95.0 MiB with the bytecode they no longer get | run only by pytest; no library module imports them (`grep` of every non-test module of the runtime: the only importers are `jsonschema/benchmarks` and `scipy/special/_precompute`, development scripts) |
| shared `lib/libpython3.13.dylib` | 1 | 16.8 MiB | python-build-standalone's `python3.13` is statically linked; no native file of the runtime names it in a load command (checked at build time from Mach-O load commands / ELF `DT_NEEDED`; the build keeps it otherwise); the shell runs `bin/python3`, it does not embed Python. Windows keeps `python313.dll` |
| C sources of a package's own compiled modules (fontTools 7.6 MiB: `cu2qu.c` beside `cu2qu.*.so`, …) and `.pyi` type stubs (NumPy 1.3, matplotlib 0.4, …) | 375 | 9.9 MiB | nothing compiles against a module's own implementation source, and stubs are read only by type checkers |
| pip (site-packages, dist-info, launchers) | 517 | 11.2 MiB | the app never runs pip: the runtime is built by uv and components install wheels with `installer` (D-037); RUNTIME.json now lists packages with `importlib.metadata` |
| `ensurepip` (standard library) | — | 1.9 MiB | only installs pip |

Kept on purpose, although the app itself compiles nothing: everything a **project extension
module** (a project's own cffi or Cython module, supported by the graph engine,
`docs/modules/graph.md`) may be compiled against: the interpreter's `include/`, `python3-config`
and pkg-config files, and the packages' headers, Cython `.pxd`/`.pxi`/`.pyx`, static libraries and
CMake files. A first version of this branch removed them; the comparison below caught it (184
tests that build such modules against the runtime failed) and they were restored, which costs
7,408,732 bytes (7.1 MiB) against that first version (1,440,289,900 bytes, measured the same way).

Never modified: AeroForge itself, licence and notice files (any `LICENSE*`, `COPYING*`, `NOTICE*`
file or `licenses/` directory), and the packages whose licence review is pinned to the reviewed
wheel's `RECORD` (cadquery-ocp, vtk), because the audit requires their installed files to match.
Every removal from a third-party package is listed in `RUNTIME.json`, in the installer's
`THIRD_PARTY_NOTICES.md` ("Modifications of third-party packages", "Files left out of the Python
distribution") and in the SBOM (`pedigree`).

Evidence of no functional change (2026-12-11): the repository's whole test suite was run with the
reduced runtime's interpreter (a `--system-site-packages` venv over the runtime that adds only the
development tools, so every library is imported from the runtime); every test file with a
non-passing test was then run with the baseline runtime the same way, and the outcomes compared
test by test (PR description: counts). Failures common to both are environmental (no `.tools`
solvers in that checkout, a runtime is not an editable install). `tests/test_installer_bundling.py`
pins the rules (S1, S2).

## 3. Licence gate: what a release build does now

`build_runtime.py` and `installer_notices.py` apply one rule (`license_audit.bundle_blockers`): a
release runtime may not contain a package whose verdict is `violation`, `needs-review` or
`accepted-with-conditions`, a package marked `bundling = "needs-review"`, or a package of an
excluded extra. With every extra bundled, the release build stops on four packages:

| Package | Extra | Rule | What clears it |
|---|---|---|---|
| matplotlib 3.11.2 | report, control (and via aero, cad) | `bundling = "needs-review"` (D-042 amendment): the DejaVu fonts and 41 Adobe AFM files lack licence texts in the wheel | locate and ship the font/AFM licence texts, or strip those files with evidence that the code paths do not use them |
| casadi 3.8.2 | aero | `needs-review`: EPL-1.0/EPL-2.0 solver libraries in the same process as GPL-3.0-or-later code | licence review (Secondary License designation of the EPL-2.0 parts; EPL-1.0 METIS) |
| cadquery-ocp 8.0.1.1.0 | cad | `accepted-with-conditions` | ship notices for the 78 bundled libraries, the GPL/LGPL source or offer, the OCCT notice; review the Linux/Windows wheels |
| vtk 9.6.2 | cad | `accepted-with-conditions` | ship notices for the ~35 bundled libraries, gl2ps/FreeType source or offer; review the Windows wheel |

Before #60 `installer_notices.py` passed matplotlib (its verdict is `accepted` for pip
installation). Nothing is excluded silently: `EXCLUDED_EXTRAS` in `build_runtime.py` stays empty
until the owner decides (§4).

## 4. Larger reductions: options, not implemented

Savings are the after-§2 bytes of the packages that only that extra brings (lock scopes). Each changes what the installed app can do out of the box, so each needs an owner decision.

| Option | Saving (macOS arm64) | Functional impact | Notes |
|---|---:|---|---|
| `cad` (cadquery-ocp + vtk) as an on-demand T23 component | 813.5 MiB (vtk 590.4, OCP 223.0, its proxy) | STEP export (`geometry.cad`), the geometry node's STEP output and STEP/IGES reference import need the component; every other workflow (airfoils, aero, dynamics, control, reports, mesh export STL/OBJ/GLB) is unaffected (only 2 files import OCP, both behind `cad_available()` with a typed error) | also removes 2 of the 4 licence blockers from the base installer; the component itself still needs the conditions met (it redistributes the wheels) |
| `aero` (AeroSandbox, NeuralFoil, CasADi, pandas, seaborn, …) as a component | 217.7 MiB | AeroSandbox VLM/AeroBuildup/LiftingLine and NeuralFoil adapters, and aero databases built with them, need the component; AVL and XFOIL (bundled solvers) and the Rust core keep working | CasADi's review is needed either way; component-manager.md already defines a `neuralfoil` wheel-set component |
| `io` (pyarrow) as a component | 122.1 MiB | Parquet export needs the component; CSV export unaffected | Apache-2.0, no licence blocker |
| matplotlib (report, control) as a component | 57.8 MiB with its own dependencies (fonttools, Pillow, contourpy, …) | **not acceptable**: python-control imports `matplotlib.pyplot` on import, so control design/analysis (a core workflow) would stop working | resolve the licence review instead |
| Linux: strip symbols from third-party ELF files | measured in the `manylinux` x86_64 cp313 wheels (uv.lock hashes, read as zip): `.debug_*` 16.3 MiB (fonttools 13.0, Pillow 3.3); `.symtab`+`.strtab` 244.6 MiB, of which vtk 171.2 (RECORD-pinned, cannot be modified), pyarrow 33.1, casadi 26.7, scipy 7.6, cryptography 2.8 | none expected (Debian convention: `strip --strip-unneeded` on shared libraries) | not done: rewrites auditwheel/patchelf-repaired binaries (a known corruption hazard) and was not verified on a Linux runtime here; macOS binaries carry no DWARF (`otool -l`: no `__DWARF` segment) and modifying a signed Mach-O invalidates its signature |
| pyarrow's versioned duplicates (`libarrow_python*.2600.1.0.dylib`, `.2600.dylib`, `.dylib`, byte-identical) as symlinks | 4.2 MiB | none | not done: wheels cannot hold symlinks, Windows has none, and the Tauri bundler's symlink handling in resources is unverified |
| zstd-compressed update artifacts | — | none | needs updater support |

## 5. Installer and update sizes, 2026-12-10 (before the merge wave)

Measured 2026-12-10 on macOS 27.2 arm64 with the release bundle configuration
(`tauri.bundle.conf.json`: runtime, IDE, notices), app version 0.1.0, built with a THROWAWAY
updater key (deleted afterwards). Branch feat/desktop at the time: every `pyproject.toml` extra of
that branch (`ai`, `io`, `mcp`, `report`, `server`), and XFOIL/AVL built with the feat/avl-xfoil
scripts. Bytes from `stat`; MiB = 2^20 bytes.

| Artifact | Bytes | MiB |
|---|---:|---:|
| `AeroForge_0.1.0_aarch64.dmg` (installer, download) | 174,166,335 | 166.1 |
| `AeroForge_0.1.0_aarch64.app.tar.gz` (update artifact, download) | 173,184,540 | 165.2 |
| `AeroForge.app` installed (sum of file sizes) | 523,035,961 | 498.8 |

Inside the app (disk usage, KiB = 1024 bytes):

| Part | KiB | Notes |
|---|---:|---|
| Python runtime total | 478,680 | CPython 3.13.18 (python-build-standalone), AeroForge and 48 third-party packages, precompiled `.pyc` |
| — site-packages | 408,264 | largest: pyarrow 132,712 (`io` extra), scipy 99,836, numpy 34,760, matplotlib 33,296 (`report`), fontTools 23,424, Pillow 13,412, pip 13,324, cryptography 11,936 |
| — XFOIL + AVL (`runtime/tools`) | 8,472 | binaries about 1.1 MB each; the rest is their complete source and licence texts |
| web IDE (`web/dist`) | 5,584 | |
| shell executable | 14,205 | `aeroforge-desktop`, release profile |

Also measured then: Linux arm64 (Docker, Ubuntu 22.04, without solvers): `.deb` 232,979,082 bytes,
AppImage 268,757,512 bytes, runtime 632,364 KiB on disk (manylinux wheels carry their own shared
libraries). The Windows offline installer embeds the WebView2 offline installer, about 127 MB more
than the normal installer (Tauri documentation; not measured here). The lifecycle test builds
measured 165,695,486 bytes for the update artifact and 513,152,673 bytes installed.

Not re-measured in #60: the `.dmg`, update archive and installed `.app` with the current extras
(issue #60 reports 1.65 GB installed and a 407 MB update archive); a release build cannot be made
until §3 is resolved, and the runtime (§1) is where the size is.
