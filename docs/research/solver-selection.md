# Solver selection

Status: recommendation, 2026-12-10. Aim: the **smallest** set of reliable, complementary solvers.
Licences and evidence: [landscape.md](landscape.md), [capability-matrix.md](capability-matrix.md),
[licensing.md](licensing.md). Owner directive: copyleft is acceptable, so solvers are ranked on
engineering merit and integration cost.

## (a) Vertical slice now (Navion; all in-process, pip-installable, arm64 wheels or pure Python)

| Need (ROADMAP M2 step) | Solver | Licence | Route | Why this one |
|---|---|---|---|---|
| 3. Geometry → mesh for viewer; 4. aero (CL, CD, Cm, **all α, β, p, q, r derivatives**) | **AeroSandbox 4.2.10** (`AeroBuildup`, `VortexLatticeMethod`) | MIT | in-process adapter (T05) | One library covers lifting surfaces and fuselage buildup. `run_with_stability_derivatives(alpha, beta, p, q, r)` exists in both `aero_buildup.py` and `vortex_lattice_method.py` (source checked). Pure Python; already an oracle dependency. |
| 4. Section polars (Cl, Cd, Cm vs α, Re) | **NeuralFoil 0.3.3** | MIT (weights included) | in-process (already a dependency of AeroSandbox) | XFOIL-trained surrogate; no binary needed |
| 6. Trim, performance, optimisation | **SciPy** | BSD-3-Clause | in-process | Already a runtime dependency |
| 7. Linear modes, transfer functions | **python-control 0.10.2** | BSD-3-Clause | in-process | Optional `control` extra; AeroForge builds aircraft control workflows on it rather than re-implementing LTI tooling |
| 8. 6-DOF simulation, linearisation, Monte Carlo | **AeroForge native Rust core** | (AeroForge) | PyO3 | Rust core via PyO3 for simulation and Monte Carlo throughput (to be confirmed by benchmark); consumes the aero tables produced above |
| 5. Mass and propulsion | **Analytical models in AeroForge** (component build-up; propeller efficiency and power-lapse model), provenance class `analytical` | — | native | No public propeller or engine performance data for the Navion was verified (reference-aircraft.md gaps). Labelled, not hidden. |

The slice therefore adds **no new solver dependency** beyond what T05 already plans (AeroSandbox and
NeuralFoil) plus python-control.

## (b) Next phase (M3), in priority order

| # | Solver | Licence | Route | Justification | Licence risk |
|---|---|---|---|---|---|
| 1 | **AVL 3.52** | GPL-2.0-or-later | subprocess, built into `.tools/avl/` | De-facto conceptual-design VLM with stability-axis derivatives, trim and eigenmodes. Independent cross-check of AeroSandbox VLM derivatives and of the python-control mode pipeline. AeroSandbox ships an AVL subprocess wrapper (`aero_3D/avl.py`) that turns graphics off with `plop`/`g`, a usable pattern. | Low (or-later; separate process) |
| 2 | **XFOIL 6.99** | GPL-2.0-or-later | subprocess, `.tools/xfoil/` | Reference viscous–inviscid airfoil code; NeuralFoil was trained on its output, so it is the natural truth source for NeuralFoil domain checks | Low |
| 3 | **JSBSim 1.3.3** | LGPL-2.1-or-later | in-process Python wheel (cp310–cp314 `universal2`) | Independent 6-DOF for cross-validating the Rust core. Has piston engine, propeller and rotor models (rotor: see capability-matrix). | Low |
| 4 | **OpenMDAO 3.45 + dymos 1.16** | Apache-2.0 | in-process | Optimisation and trajectory workspace with analytic derivatives. Aviary (Apache-2.0) builds on it if mission sizing is wanted later. | None |
| 5 | **CCBlade** (BEM; via WISDEM 4.3.0 arm64 wheels or vendored), with **PX4 SITL** x500/GAMMA-like parameters as the reference dynamics | Apache-2.0 / BSD-3-Clause | in-process / separate program | Needed for the multirotor/eVTOL class (GAMMA reference). Permissive and maintained. RCAIDE rotor methods (AGPL) are the richer alternative. DUST/FLOWUnsteady come later for interactional aero. | None |
| 6 | **Gmsh 4.15 + CadQuery 2.8 / OCP** | GPL-2.0-or-later / Apache-2.0 (+ OCCT LGPL-2.1 with exception) | in-process | STEP export and meshing, the prerequisites for any CFD/FEA | Low (OCCT notice required) |

**Later** (extension points only): SU2 8.6 (LGPL-2.1-or-later, RANS/Euler incl. supersonic),
CalculiX (FEA), OpenAeroStruct 2.12 (Apache-2.0, VLM + beam aerostructures), OpenFOAM.

## Explicitly NOT integrating yet

| Tool | Reason |
|---|---|
| OpenVSP / VSPAERO | NASA-1.3 is GPL-incompatible (FSF). The useful parts (VLM, geometry) are covered by AeroSandbox and AVL. Allow later only as an optional, user-installed external program (licensing.md). |
| RCAIDE | AGPL-3.0; large scope that overlaps AeroForge's own model, graph and mission layer. Reconsider for eVTOL/hybrid-electric networks. Last commit on the default branch was 2026-07-25. |
| SUAVE | Last commit 2022-12-23; superseded in practice by RCAIDE (declared successor: see landscape.md) |
| OptVL | GPL-3.0 modified AVL with arm64 wheels. **Fallback** if the upstream AVL build fails. Upstream AVL is preferred as the reference because OptVL is a fork. |
| xfoil-python (DARcorporation) | Last commit 2021-06-16; PyPI sdist only (2019); no arm64 wheel |
| OpenFOAM, Code_Aster, SU2, CalculiX | Meshing pipeline + build-from-source + HPC-oriented runtimes (sizes and times not measured here); no slice requirement for CFD/FEA |
| FAST-OAD | GPL-3.0-only; its sizing/mission scope overlaps AeroForge; transport-aircraft focus |
| CEASIOMpy | Licence changed to proprietary/evaluation-only (license.md, 2026) |
| FlightGear | Visualisation only; optional external program later (GPL-2.0-or-later, separate process) |
| pyCycle | Turbine-engine cycle analysis; the slice aircraft is piston-propeller |

## AVL and XFOIL on macOS arm64 with the installed gfortran (investigated, not built)

The sources were downloaded on 2026-12-10 to a scratch directory and inspected. Nothing was built
or installed.

| | AVL 3.52 | XFOIL 6.99 |
|---|---|---|
| Source | `https://web.mit.edu/drela/Public/web/avl/avl3.52.tgz` (1,769,840 B, sha256 `0b588ecea9222f5b625d0af0c87ae31daf3cdba1532cf0bbb36f93d6e854849b`). Directory `AVL3.52rel09032025`, so a 2025 release date is inferred from the name. | `https://web.mit.edu/drela/Public/web/xfoil/xfoil6.99.tgz` (sha256 `5c0250643f52ce0e75d7338ae2504ce7907f2d49a30f921826717b8ac12ebe40`). `version_notes.txt` gives "XFOIL 6.99 (Jun '13)". |
| Licence | GPL-2.0-or-later headers in 38 of the 60 files in `src/`; the web page says GPL; plotlib LGPL-2.0-or-later | GPL-2.0-or-later headers; plotlib LGPL |
| Build sequence | `plotlib` (Xplot11 → `libPlt_gDP.a`), then `eispack` (`Makefile.gfortran`), then `bin/Makefile.gfortranDP` | `orrs` (Orr–Sommerfeld DB), then `plotlib` (`config.make.gfortranDP`), then `bin/Makefile_gfortran` |
| gfortran flags | Makefile already has `-fallow-argument-mismatch` (needed for gfortran ≥ 10) and `-fdefault-real-8` | `-m64 -O2 -fdefault-real-8`. **Checked:** gfortran 16.2 on arm64 accepts `-m64 -fdefault-real-8 -fallow-argument-mismatch` (one-line test compile). Expect to add `-fallow-argument-mismatch` (unverified until built). |
| Linear algebra | Bundled `matrix-lapacksubs.f` + EISPACK; no external BLAS needed | Self-contained |
| X11 | Plotlib always compiles `xwin11/Xwin2.c` and links `-lX11`. No upstream no-X option was found. | Same (`Xwin.c`, `-lX11`) |
| Headless route (recommended) | Replace `Xwin2.c` with a project-local **null driver**: the ~25 `gwx*_` entry points are defined at `Xwin2.c` lines 87–112 (`gwxopen_`, `gwxwinopen_`, `gwxclear_`, `gwxline_`, `gwxflush_`, …). Implement them as no-ops (~100 lines of C). Run with `plop`, `g` to disable graphics. | Same null-driver approach for `Xwin.c`. Either patch the hard-coded `osmap.dat` path in `src/osmap.f` (orrs README) or link `frplot0.o` (the Makefile alternative without the OS database). |
| Alternative | Link the existing libX11 (found at `/opt/homebrew/lib` and `/opt/X11/lib` on this machine), but that is a host dependency and less reproducible | Same |
| PDF plot backend | Optional libharu (`-lhpdf`); stubs exist (`plotlib/pdf/hpdf-stubs.f`); not needed | n/a |
| Official arm64 binary | AVL 3.40b `DARWINM1` binary (requires XQuartz); not 3.52 | Only an "independent 3rd-party build" linked for Mac |
| Verdict | **Feasible project-locally** with gfortran 16 + clang and a null X driver. Residual risk: legacy Fortran warnings or errors under gfortran 16 (not yet compiled). | **Feasible** with the same approach plus the osmap path fix. Same residual risk. |

Licence obligations for these builds (patch notice, source alongside binaries): see licensing.md.
