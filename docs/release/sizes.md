# Installer and update sizes (measured)

Project constraints (T23, binding): **never sacrifice engineering functionality or solver fidelity
to reduce installer size**, and require no AI, telemetry, accounts or subscriptions. A heavy
optional component may move to the T23 component manager (on-demand, user-initiated, SHA-pinned)
only if the base product still works fully for its core workflows without it, and only with a
functional-impact analysis. Sizes are measured, never budgeted against functionality.

## 1. Python runtime after the merge wave (issue #60)

Measured on macOS 27.2 arm64, all three built by `desktop/scripts/build_runtime.py`:

- **before** (2026-12-11): main `22d087d`, every `pyproject.toml` extra (`ai`, `aero`, `cad`,
  `control`, `io`, `mcp`, `report`, `server`);
- **after #66** (2026-12-11): branch `fix/installer-bundling`, every extra, built with the test-only
  `--allow-licence-blockers` because the build stopped on the four blockers that §3 lists;
- **release** (2026-12-12): branch `fix/release-blockers`, the **release build with no allow flag**
  (zero blockers). The `cad` extra is excluded and installed on demand as the component `cad`
  (§4). casadi and matplotlib ship without the files that `licenses/policy.toml` keeps out of any
  bundle (§2).

Measured with
`desktop/scripts/runtime_sizes.py RUNTIME --json OUT`: every regular file counted once, symlinks
skipped, each file attributed to the distribution whose `RECORD` lists it (a compiled `.pyc` to
its source's distribution). Bytes are file sizes; MiB = 2^20 bytes.

| Part | Before (bytes) | After #66 (bytes) | Release (bytes) |
|---|---:|---:|---:|
| site-packages | 1,528,924,338 | 1,406,991,083 | 504,757,709 |
| standard library (`lib/python3.13`) | 23,098,369 | 21,127,839 | 21,126,923 |
| `bin/` (the statically linked `python3.13` and launchers) | 17,696,107 | 17,695,411 | 17,695,827 |
| `lib/libpython3.13.dylib` | 17,661,424 | 0 | 0 |
| `include/`, `lib/pkgconfig/` (kept) | 1,831,129 | 1,831,129 | 1,831,129 |
| `share/`, `BUILD`, `RUNTIME.json` | 38,667 | 53,170 | 103,487 |
| **Runtime total** | **1,589,250,034 (1,515.6 MiB)** | **1,447,698,632 (1,380.6 MiB)** | **545,515,075 (520.2 MiB)** |

Release against after #66: −902,183,557 bytes (−860.4 MiB, −62.3 %). Of that:
- 813.5 MiB is the `cad` extra, which is now a component;
- 48.2 MiB is casadi's non-free METIS and the solvers that depend on it (§2);
- 0.7 MiB is matplotlib's AFM metrics without a licence text.

Against that, main added 1.9 MiB between the two measurements: psutil (0.8 MiB, a runtime
dependency since the portable process limits of issue #25) and 1.1 MiB of new `aeroforge` code.

Against before, the release runtime is 65.7 % smaller. The release runtime has 59 packages
(`RUNTIME.json`; measured on the merge of main at 2026-12-12).

The 2026-12-10 runtime (before the `aero`, `cad` and `control` extras were merged) was 478,680
KiB on disk (§5). The growth is almost entirely the packages only the `cad` extra brings (vtk,
cadquery-ocp and its proxy: 813.5 MiB after) and those only the `aero` extra brings (CasADi,
pandas, NeuralFoil, AeroSandbox, seaborn, dill, tqdm, …: 217.7 MiB after).

### 1.1 Largest packages, and why each is there

"Extra" is the lock scope (`uv export` of `uv.lock`); "required by" is the `Requires-Dist` of the
installed distributions; the last column counts the files under `python/aeroforge/` that import
the package's top-level modules (`grep -E '^\s*(import|from) <module>'`), with examples.

| Package | Before MiB | After #66 MiB | Release MiB | Extra | Required by | AeroForge files importing it | Features that need it |
|---|---:|---:|---:|---|---|---|---|
| vtk | 590.4 | 590.4 | 0 (component `cad`) | cad | cadquery-ocp | 0 | the OCP extension module links VTK: STEP export, STEP/IGES import |
| cadquery-ocp | 223.0 | 223.0 | 0 (component `cad`) | cad | — | 2: `geometry/cad.py`, `io/_cad_worker.py` | B-rep lofting and STEP export (`geometry.cad.write_step`, geometry node); STEP/IGES reference-geometry import (`io/reference.read_cad`) |
| casadi | 166.9 | 166.7 | 118.5 | aero | aerosandbox | 0 | AeroSandbox's numerics backend (`aerosandbox.numpy`); every AeroSandbox adapter |
| pyarrow | 128.0 | 122.1 | 122.1 | io | — | 1: `service/export.py` | Parquet export of results and experiments (CSV export needs nothing extra) |
| scipy | 92.4 | 63.5 | 63.5 | runtime | aeroforge, aerosandbox, control | 25 (e.g. `airfoil/checks.py`, `airfoil/families/parsec.py`) | core: airfoil geometry, solvers, control, estimation |
| pandas | 73.1 | 35.8 | 35.8 | aero | aerosandbox, seaborn | 0 | imported by AeroSandbox |
| matplotlib | 32.6 | 26.6 | 25.9 | report, control, aero, cad | aerosandbox, control, seaborn, vtk | 1: `service/report.py` | report plots; python-control imports `matplotlib.pyplot` on import, so all of `aeroforge.control` |
| numpy | 31.1 | 15.6 | 15.6 | runtime | (nearly everything) | 74 | core |
| fonttools | 21.5 | 13.8 | 13.8 | via matplotlib | matplotlib | 0 | matplotlib text/fonts |
| pillow | 12.8 | 12.8 | 12.8 | via matplotlib | matplotlib | 0 | matplotlib image output |
| cryptography | 11.3 | 11.2 | 11.2 | runtime | aeroforge | 1: `components/signing.py` | component manager signatures (Ed25519) |
| pip | 11.2 | 0 | 0 | (interpreter) | — | 0 | nothing (removed, §2) |
| aeroforge | 10.0 | 10.0 | 11.2 | — | — | — | the product |
| neuralfoil | 7.3 | 7.3 | 7.3 | aero | aerosandbox | 0 (used through AeroSandbox) | NeuralFoil 2-D polars (`solvers/aero/neuralfoil.py`) |
| control | 5.0 | 2.5 | 2.5 | control | — | 8 (`control/*.py`) | control design and analysis |
| pydantic-core, pydantic | 8.6 | 8.6 | 8.6 | runtime | pydantic, fastapi, mcp | 28 | data models, API schemas |
| aerosandbox | 4.7 | 4.6 | 4.6 | aero | neuralfoil | 4: `solvers/aero/_asb.py`, `asb3d.py`, `neuralfoil.py`, `translate.py` | VLM, AeroBuildup, LiftingLine adapters; aero database through them |
| mcp | 2.4 | 2.4 | 2.4 | mcp | — | 1: `mcp/server.py` | MCP server |
| seaborn | 2.1 | 2.1 | 2.1 | aero | aerosandbox | 0 | imported by AeroSandbox |
| websockets | 1.6 | 1.6 | 1.6 | server | — | 0 (uvicorn's WebSocket protocol) | the `/api/events` WebSocket |
| fastapi | 1.6 | 1.6 | 1.6 | server | — | 2: `server/app.py`, `components/service_api.py` | the local service |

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
| pip (site-packages, dist-info, launchers) | 517 | 11.2 MiB | the app never runs pip: the runtime is built by uv and components install wheels with `installer` (`docs/design/component-manager.md` §5); RUNTIME.json now lists packages with `importlib.metadata` |
| `ensurepip` (standard library) | 4 | 1.9 MiB | only installs pip (recorded in `interpreter_removals` and in the notices' "Changes made to the Python distribution", PSF-2.0 §3) |
| casadi: METIS 4.0.3 (`libcoinmetis`, its headers) and what needs it or is EPL-incompatible: MUMPS, Ipopt, the COIN-OR libraries (Cbc, Clp, Cgl, Osi, CoinUtils), Bonmin, fatrop, Uno, SLEQP, the GCC runtimes they bring, their casadi plugins, and the two blockSQP plugins (no licence text) | 314 | 48.2 MiB | **licence, not size**: METIS 4.0.3 says "may not be sold or redistributed without prior approval" (non-free), so it may not ship. 107 `bundle_exclude` entries in `licenses/policy.toml`, with the evidence. AeroForge calls no casadi NLP/QP solver plugin: `tests/test_bundle_exclusions.py` E3 runs the AeroSandbox VLM, AeroBuildup, LiftingLine and NeuralFoil paths on a stripped copy, and checks that no excluded library is loaded. Lost: `aerosandbox.Opti().solve()` in a user script reports "Plugin 'ipopt' is not found" (follow-up: an optimisation component with a redistributable Ipopt build) |
| matplotlib: `mpl-data/fonts/afm/` (41 Adobe and 5 AMS AFM metric files, "All Rights Reserved" with no permission text in the wheel or the sdist) | 47 | 0.7 MiB | **licence**: no text grants redistribution. They are used only by the PostScript backend with `ps.useafm = True` (default False). AeroForge renders SVG only. E3 builds the font cache, renders a report-style SVG with mathtext and imports python-control on a stripped copy |

Kept on purpose, although the app itself compiles nothing: everything a **project extension
module** (a project's own cffi or Cython module, supported by the graph engine,
`docs/modules/graph.md`) may be compiled against: the interpreter's `include/`, `python3-config`
and pkg-config files, and the packages' headers, Cython `.pxd`/`.pxi`/`.pyx`, static libraries and
CMake files. A first version of this branch removed them; the comparison below caught it (184
tests that build such modules against the runtime failed) and they were restored, which costs
7,408,732 bytes (7.1 MiB) against that first version (1,440,289,900 bytes, measured the same way).

Never modified: AeroForge itself, licence and notice files (any `LICENSE*`, `COPYING*`, `NOTICE*`
file or `licenses/` directory), and the packages whose licence review is pinned to the reviewed
wheel's `RECORD` (cadquery-ocp and vtk, which the component `cad` ships unmodified), because the
audit requires their installed files to match. casadi and matplotlib are pinned to their reviewed
wheels' `RECORD` too, with the rows of the policy's own `bundle_exclude` paths left out (issue
#94), so they are not modified beyond those exclusions either. Since then the bundle keeps
matplotlib's test suite (2,257,957 bytes of sources, plus their bytecode) and the type stubs of
matplotlib (392,123 bytes) and casadi (2 files, 0.2 MiB), about 2.7 MiB of files that the
measurements above count as removed (measured in the locked wheels' installed files with
`dev_file_rule`; the runtime was not rebuilt to re-measure).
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

`build_runtime.py` and `installer_notices.py` apply one rule, `license_audit.bundle_blockers`. A
release runtime may not contain a package that:
- has the verdict `violation`, `needs-review` or `accepted-with-conditions`;
- is marked `bundling = "needs-review"`;
- still holds a path that `licenses/policy.toml` `bundle_exclude` keeps out of any bundle;
- has no runtime or extra scope in `uv.lock`;
- belongs only to an excluded extra.

**Release build, 2026-12-12: zero blockers.** `build_runtime.py` with no allow flag exits 0
(520.2 MiB, 59 packages), and `installer_notices.py --runtime ... --target aarch64-apple-darwin`
exits 0 on it. The notices cover 295 crates, 58 Python packages and 7 npm packages.

The four blockers of #66 were cleared like this:

| Package | Blocker in #66 | Resolution |
|---|---|---|
| matplotlib 3.11.2 | `bundling = "needs-review"`: font and AFM licence texts | Every file of the wheel was inventoried. The TrueType fonts' texts are in the wheel (LICENSE_DEJAVU, LICENSE_STIX, dist-info LICENSE), and the notices quote them. The core-14 AFM permission is `pdfcorefonts/readme.txt` (`package_notices`). `fonts/afm/` has no licence text and is excluded (§2). `bundling` was removed and the review pinned to the reviewed wheel. |
| casadi 3.8.2 | `needs-review` (EPL/LGPL/GPL combination) | Every native file and every bundled licence text was reviewed. METIS 4.0.3 is non-free, so it and everything that needs it or is EPL-incompatible are excluded (§2). What remains is LGPL-3.0-or-later and permissive code, and is `resolved`. The libc++ and Eigen MPL-2.0 texts ship as `notices`. |
| cadquery-ocp 8.0.1.1.0 | `accepted-with-conditions` | Not in the base installer. It is the on-demand component `cad` (§4), whose payload carries the notices and whose release carries the source. |
| vtk 9.6.2 | `accepted-with-conditions` | As for cadquery-ocp. |

`EXCLUDED_EXTRAS` in `build_runtime.py` holds `cad`, with the project decision of 2026-12-11 as
its reason. Nothing else is excluded.

## 4. The `cad` extra is an on-demand component (project decision 2026-12-11)

T23 rule: "Never sacrifice engineering functionality or solver fidelity to reduce installer
size". **STEP export and STEP/IGES import are still available, one consented download away.**

- **Base installer.** It no longer carries cadquery-ocp, its proxy or vtk, which saves 813.5 MiB
  of runtime. Every other workflow runs without them, offline. `tests/test_cad_component_absent.py`
  C1 runs the core workflows' own test files with OCP, vtk and cadquery_ocp unimportable, an empty
  component store and every non-loopback connection refused:
  - airfoils, geometry and mesh export (STL/OBJ/GLB), and STL/glTF import;
  - the graph's geometry nodes;
  - the AeroSandbox, NeuralFoil and built-in VLM adapters, and aero databases;
  - AVL and XFOIL;
  - dynamics, control and estimation;
  - projects, the service and reports.

  Only the CAD tests skip.
- **Without the component.** STEP export raises `CadUnavailableError` and STEP/IGES import raises
  `CadImportUnavailableError`. Both are typed `ComponentRequiredError`s, never silent. The message
  names the feature, the component and its measured size, says that nothing is downloaded unless
  the user asks, and gives the command (`aeroforge components install cad`; in a checkout,
  `uv sync --extra cad`). `offer()` returns the same as data, with
  `requires_user_action: true`, for a UI. `aeroforge import part.step` exits 3 and prints the
  offer. Nothing downloads on its own: C2 checks that the store stays empty.
- **The component** (`packaging/components/cad.json`). It is a wheel set of the three unmodified
  upstream wheels, resolved against the installer runtime. It is installed only by
  `aeroforge components install cad`, from the signed index, and every artifact is verified
  against its SHA-256 and signature before use. It is activated in process, and the STEP/IGES
  worker subprocess receives its site directory.

  Measured on macOS arm64:
  - payload: 171,304,960 bytes (wheel set);
  - installed: 852,826,986 bytes (813.3 MiB, 1,165 files);
  - source artifact: 113,133,584 bytes.

  The payload carries `NOTICES/` (packaging/components/cad/notices):
  - every bundled library's licence and notice texts, mapped file by file for all 449 native
    files;
  - the Open CASCADE exception notice;
  - the FreeType credit;
  - the patent notices;
  - the licence elections.

  The release publishes the corresponding source next to the payload (the `role: source`
  artifact):
  - OCCT and the CadQuery build scripts;
  - FreeImage, LibRaw and FreeType with their conda-forge recipes and patches;
  - VTK, for gl2ps, vtkfreetype and the MPL-2.0 Eigen headers.

  `check_release.py` passes on the built artifacts (signature, binscan with 2 declared exceptions,
  licence re-judged the same). C6 installs the real component through the client from a
  test-signed index and exports STEP with it, with the development venv's OCP hidden and the
  network refused.
- Developers can still use the `cad` extra (`uv sync --extra cad`). `aero` stays bundled.

Other options, not implemented. Savings are the bytes, after §2, of the packages that only that
extra brings.

| Option | Saving (macOS arm64) | Functional impact | Notes |
|---|---:|---|---|
| `aero` (AeroSandbox, NeuralFoil, CasADi, pandas, seaborn, …) as a component | about 170 MiB after the casadi exclusions | the AeroSandbox VLM/AeroBuildup/LiftingLine and NeuralFoil adapters, and aero databases built with them, would need the component; AVL and XFOIL (bundled solvers) and the Rust core keep working | project decision: `aero` stays bundled |
| `io` (pyarrow) as a component | 122.1 MiB | Parquet export would need the component; CSV export is unaffected | Apache-2.0, no licence blocker |
| matplotlib (report, control) as a component | 57.8 MiB with its own dependencies (fonttools, Pillow, contourpy, …) | **not acceptable**: python-control imports `matplotlib.pyplot` on import, so control design and analysis (a core workflow) would stop working | |
| Linux: strip symbols from third-party ELF files | measured in the `manylinux` x86_64 cp313 wheels (uv.lock hashes, read as zip): `.debug_*` 16.3 MiB (fonttools 13.0, Pillow 3.3); `.symtab`+`.strtab` 244.6 MiB, of which vtk 171.2 (RECORD-pinned, now in the component), pyarrow 33.1, casadi 26.7, scipy 7.6, cryptography 2.8 | none expected (Debian convention: `strip --strip-unneeded` on shared libraries) | not done: it rewrites auditwheel/patchelf-repaired binaries (a known corruption hazard) and was not verified on a Linux runtime here. macOS binaries carry no DWARF (`otool -l`: no `__DWARF` segment), and modifying a signed Mach-O invalidates its signature |
| pyarrow's byte-identical versioned duplicates (`libarrow_python*.2600.1.0.dylib`, `.2600.dylib`, `.dylib`) as symlinks | 4.2 MiB | none | not done: wheels cannot hold symlinks, Windows has none, and the Tauri bundler's handling of symlinks in resources is unverified |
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

Not re-measured in #60: the `.dmg`, the update archive and the installed `.app` with the current
extras. Issue #60 reports 1.65 GB installed and a 407 MB update archive, with `cad` bundled. The
runtime (§1) is where the size is: 520.2 MiB in the release build, against 1,380.6 MiB in #66.
