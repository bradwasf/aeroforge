# Open aerospace software landscape

Status: research worker, data observed **2026-12-10**. Scope: civil and military airframes, gliders,
rotorcraft, multirotor/eVTOL, tiltrotor, UAV, lighter-than-air. Weapon guidance, targeting and
engagement tools are excluded.

## How the data were obtained

| Field | Method |
|---|---|
| Licence | GitHub `license` API plus a read of the LICENSE file or source headers where GitHub reported `NOASSERTION`. SPDX ids. "-or-later" only where headers say so. |
| Activity | GitHub API: last commit on the default branch, latest release. For non-GitHub tools, the project site (see "Sources" column / [landscape-sources](#sources-for-non-github-tools-and-validation)). |
| Apple Silicon | PyPI wheel tags (`macosx_*_arm64` / `universal2`), plus `uv pip compile --python-platform aarch64-apple-darwin --python-version 3.13 --only-binary :all:`, which resolved every Python package marked ✅. Nothing was installed. |
| Validation evidence | Only sources actually opened; see the validation table below. |
| Not verified | Marked *unverified*. Star counts are not used as quality evidence. |

Legend for integration: **L** low (pip, in-process), **M** medium (subprocess + file translation,
or a large dependency tree), **H** high (build from source, HPC, meshing pipeline).

## Fixed-wing conceptual / preliminary design and aerodynamics

| Tool | Capability | Method / fidelity | Licence (SPDX) | Last release · last commit | API | Arm64 | Integration · compute |
|---|---|---|---|---|---|---|---|
| **AeroSandbox** | Geometry, aero, stability derivatives, propulsion and structures helpers, optimisation | VLM, nonlinear LL, AeroBuildup (semi-empirical), CasADi autodiff; low–mid fidelity | MIT | 4.2.10 (PyPI 2026-07-05) · 2026-10-07 | Python | ✅ pure Python (+ CasADi arm64 wheel) | L · laptop, ms–s |
| **NeuralFoil** | 2-D airfoil polars incl. transition | Physics-informed NN surrogate trained on XFOIL output | MIT (weights `.npz` in repo, same licence) | 0.3.3 (2026-07-11) · 2026-10-07 | Python | ✅ pure | L · ms |
| **AVL** | 3-D aero, stability derivatives, trim, eigenmodes | Extended VLM + slender body; inviscid, quasi-steady | GPL-2.0-or-later | 3.52 (tarball dir dated 2025; 3.40b arm64 binary) · n/a (no VCS) | CLI (stdin scripts), Fortran | ⚠️ build from source (see solver-selection) | M · s |
| **XFOIL** | 2-D viscous airfoil analysis and inverse design | Panel + integral boundary layer, eⁿ transition | GPL-2.0-or-later | 6.99 (Jun 2013) | CLI, Fortran | ⚠️ build from source | M · s |
| **OpenVSP / VSPAERO** | Parametric geometry, CompGeom, wave drag, VLM/panel, rotor actuator disk | Geometry kernel; VLM / panel | NASA-1.3 | 3.57.1 (tag 2026-11-24; no GitHub Releases) · 2026-11-24 | GUI, C++ API; Python API bundled in the distribution (not on PyPI; tied to the build's Python 3.11/3.13) | ✅ official `macos-15-ARM64` builds | M · GPL-incompatible licence |
| **OpenMDAO** | MDO framework, analytic derivatives | Framework | Apache-2.0 | 3.45.2 (2026-10-27) · 2026-12-08 | Python | ✅ pure | L |
| **NASA Aviary** | Aircraft sizing and mission analysis (GASP/FLOPS heritage) on OpenMDAO + dymos | Empirical + trajectory optimisation | Apache-2.0 (LICENSE; GitHub shows NOASSERTION) | v1.0.2 (2026-08-11; PyPI `aviary` 1.0.1) · 2026-12-09 | Python | ✅ pure | M · large dependency tree (panel, bokeh, …) |
| **RCAIDE** (UIUC LEADS fork of org repo `RCAIDE/RCAIDE`: AGPL-3.0, last commit 2024-08-01) | Multidisciplinary conceptual design incl. electric/hybrid networks, rotors, noise | Low–mid fidelity build-ups, VLM, BEMT | AGPL-3.0 | PyPI `rcaide-leads` 1.5.0 (2026-07-25) · 2026-07-25 | Python | ✅ pure | M · AGPL network clause |
| **SUAVE** | Predecessor of RCAIDE | as RCAIDE | LGPL-2.1 (GitHub) | 2.5.2 (2022-03-17) · 2022-12-23 | Python | pure Python, unmaintained. RCAIDE-LEADS (PyPI) calls itself "the successor to … SUAVE" | — (stale) |
| **FAST-OAD** (ONERA/ISAE) | Sizing of transport aircraft on OpenMDAO | Semi-empirical | GPL-3.0-only (PyPI) | 1.11.0 (2026-10-29) · 2026-11-12 | Python | ✅ pure | M |
| **OpenConcept** (MDO Lab) | Conceptual design incl. electric propulsion and thermal, on OpenMDAO | Low fidelity, analytic derivatives | MIT | 1.3.0 (2026-10-27) | Python | ✅ pure | L |
| **OpenAeroStruct** | Aero-structural optimisation | VLM + 6-DOF spar FEM | Apache-2.0 (GitHub; PyPI metadata says "BSD-3": discrepancy) | 2.12.2 (2026-12-02) | Python | ✅ pure | L |
| **MachUpX** (USU AeroLab) | Lifting-line aero for multiple lifting surfaces | Nonlinear numerical LL | MIT | no release · 2024-05-23 | Python | not on PyPI | L · low activity |
| **OptVL** | AVL fork with Python API and derivatives | VLM | GPL-3.0 (README) | 2.6.0 (2026-12-03) | Python (f2py) | ✅ arm64 wheels cp39–cp314 | L · GPL in-process |
| **AVLWrapper** | Python wrapper around the AVL binary | — | GPL-3.0-only | 0.6.0 (PyPI 2026-10-09) · 2023-06-08 | Python | pure (needs AVL binary) | L |
| **xfoil-python** (DARcorporation) | Python-compiled XFOIL | as XFOIL | GPL-3.0 | 1.1.1 (PyPI 2019) · 2021-06-16 | Python | ❌ sdist only | stale |
| **VortexLattice.jl / FLOWUnsteady** (BYU) | VLM / rVPM unsteady (rotors, eVTOL) | VLM / vortex-particle | MIT | 1.0.3 (2026-10-23) / 3.4.0 (2025-08-25) | Julia | Julia arm64 | M · Julia runtime |
| **TASOPT.jl** (MIT LAE) | Tube-and-wing transport optimisation | Physics-based conceptual | MIT | 3.0.0 (2025-08-25) · 2026-11-10 | Julia | Julia arm64 | M |
| **CEASIOMpy** | Conceptual design workflows (CPACS) | mixed | **Proprietary** (2026 `license.md`: evaluation and academic use only) | v2.0.0 (2026-02-24) | Python | — | **excluded** |
| **pyDatcom** | Python wrapper for USAF Digital DATCOM | Semi-empirical handbook | GPL-3.0 (PyPI) | 0.2.5 (2013) | Python | sdist only | stale |
| **python-datcom** (danielenriquez59) | Python translation of Digital DATCOM | Semi-empirical handbook | **none declared** | created 2025-10-14 · 2026-10-01 | Python | — | excluded until a licence is declared |
| **OpenDatcom** | Java GUI for DATCOM | — | LGPL-2.0 (SourceForge) | SVN 2009-11-11 | Java | — | stale |
| **Digital DATCOM** (USAF) | Stability and control handbook methods | Semi-empirical | public-domain status **unverified** | — | Fortran | — | — |
| **XFLR5** | XFOIL-based airfoil analysis, LLT/VLM/panel, stability modes; GUI | low–mid | GPL-3.0 (SourceForge category; the page says "GNU GPL") | 6.62 (2026-03-24). **Project closed 2026-06-30**, replaced by flow5 v7 (open source since 2026-01-01; licence not checked) | GUI only | .dmg (arm64 unverified) | not integrable (no API) |
| **Tornado** | VLM with stability derivatives | VLM | GPL-2.0-or-later (also sold under a commercial licence) | 136.007 (zip 2022-11-17) | MATLAB (proprietary runtime) | n/a | excluded (needs MATLAB) |
| **pyNA** (MIT LAE, not NASA) | Aircraft noise / trajectory | empirical noise models | MIT | main 2023-02-23; `v2` branch 2025-05-12 | Python | — | M |

## Flight dynamics, control, optimisation and numerics

| Tool | Capability | Licence | Last release · commit | API | Arm64 | Integration |
|---|---|---|---|---|---|---|
| **JSBSim** | 6-DOF FDM; XML aircraft; piston/turbine engines, propellers; autopilot; scripting | LGPL-2.1-or-later (headers) | v1.3.3 (2026-10-16) · 2026-12-09 | C++, Python, CLI | ✅ `universal2` wheels cp310–cp314 | L |
| **python-control** | LTI analysis, modes, LQR, frequency response | BSD-3-Clause | 0.10.2 (2025-07-05) · 2026-10-28 | Python | ✅ pure | L |
| **SciPy** | ODE, optimisation, linear algebra, ARE | BSD-3-Clause | 1.18.1 (2026-08-21) | Python | ✅ arm64 | L |
| **CasADi** | Algorithmic differentiation, NLP (IPOPT), optimal control | LGPL-3.0 | 3.8.2 (2026-10-27) | Python, C++ | ✅ arm64 | L |
| **dymos** | Trajectory optimisation on OpenMDAO | Apache-2.0 | 1.16.0 (2026-10-30) | Python | ✅ pure | L |
| **FlightGear** | Flight simulator / visualisation (uses JSBSim) | GPL-2.0-or-later (SPDX headers) | 2024.1.7 stable (files 2026-08-14); GitHub mirror stale (2025-02-27) | C++ | `macos-universal.dmg` (arm64 likely, not confirmed) | M · separate program |

## Propulsion

| Tool | Capability | Licence | Last release · commit | API | Arm64 |
|---|---|---|---|---|---|
| **pyCycle** | Thermodynamic gas-turbine cycle analysis on OpenMDAO (NPSS-like) | Apache-2.0 (LICENSE.txt) | 4.4.0 (2025-10-15) · 2026-05-20 | Python | ✅ pure |
| Propeller/rotor BEMT | see the rotorcraft table | | | | |

## High-fidelity CFD / FEA / geometry / meshing

| Tool | Capability | Licence | Last release · commit | API | Arm64 | Compute |
|---|---|---|---|---|---|---|
| **SU2** | Compressible/incompressible RANS, Euler, adjoint; sub- to hypersonic | LGPL-2.1-or-later (headers) | v8.6.0 (2026-10-30) · 2026-12-09 | CLI, Python wrapper | build from source (release asset `macos64`: architecture unverified) | H · multi-core, mesh-dependent (not measured) |
| **OpenFOAM** (Foundation; ESI fork v2606 of 2026-06-26) | Finite-volume CFD toolbox | GPL-3.0-or-later (COPYING) | OpenFOAM 14 (2026-07-14) · dev 2026-12-10 | CLI, C++ | ❌ native. Linux ARM64 packs via Multipass (Foundation) or Docker (ESI) | H |
| **CalculiX** | Structural FEA (Abaqus-like input) | GPL-2.0-or-later (calculix.de) | 2.24 (tarball 2026-11-22) | CLI | ❌ official binaries are Linux only, so build from source | M–H |
| **Code_Aster** | Structural / thermo-mechanical FEA | GPL-3.0 (LICENSE; "or later" not checked) | 17.5.14 stable / 18.1.18 dev (2026-12-04) | CLI, Python | ❌ official (Linux containers) | H |
| **Gmsh** | 1-D/2-D/3-D meshing, CAD kernel (OCCT) | `GPL-2.0-or-later WITH Gmsh-exception` (SPDX) | 4.15.2 (PyPI 2026-03-24) | Python, C++, CLI | ✅ `macosx_12_0_arm64` | L |
| **CadQuery** | Parametric B-rep CAD, STEP/STL export | Apache-2.0 | v2.8.0 (2026-06-20) · 2026-12-08 | Python | ✅ (via OCP arm64 wheels) | L |
| **OCP** | Python bindings to OpenCascade | Apache-2.0 (bindings) | 8.0.1.1 (2026-09-24). Note: cadquery 2.8 resolves OCP 7.9.3.1.1. | Python | ✅ arm64 wheels cp311–cp313 | L |
| **OpenCascade (OCCT)** | Geometry kernel | LGPL-2.1 + Open CASCADE exception 1.0 | V8_0_2 (2026-11-22) | C++ | via OCP | — |

## Rotorcraft, eVTOL, multirotor and propellers

| Tool | Method / fidelity | Licence (SPDX) | Last release · commit | API | Arm64 | Validation evidence |
|---|---|---|---|---|---|---|
| **DUST** (PoliMi) | Panels, lifting lines, VLM and nonlinear VLM with a vortex-particle wake (FMM); MBDyn coupling via preCICE | MIT | 0.8.2-b (2026-05-19) · `develop` 2026-11-23 | Fortran CLI | build from source (install guide has an Apple Silicon section) | XV-15 vs experiment and URANS (Zanotti et al., *Appl. Sci.* 2021) |
| **FLOWUnsteady** (BYU) | rVPM, actuator line/surface; aeroacoustics | MIT | 3.4.0 (2025-08-25) · 2026-09-22 | Julia | Julia ("MacOS"; M-series not stated) | DJI 9443 hover, Beaver propeller, blown wing vs experiment (validation page) |
| **OpenVSP/VSPAERO** rotors | VLM with actuator disk or unsteady rotating blades | NASA-1.3 | 3.57.1 (2026-11-24) | GUI/C++/Python | ✅ | vs OVERFLOW (NTRS 20210017397) |
| **RCAIDE-LEADS** rotors | Actuator disc, BEMT + Helmholtz wake, DFDC interface, momentum theory; Hanson/BPM noise; tiltrotor and stopped-rotor examples | AGPL-3.0 | 1.5.0 (2026-07-25) | Python | ✅ pure | APC 11x4 vs APC data (repo VnV test only) |
| **JSBSim** FGRotor/FGPropeller | Helicopter rotor FDM model (flapping, inflow lag, ground effect); tabulated propeller | LGPL-2.1 COPYING; headers say "or any later" | 1.3.3 | C++/Python | ✅ | no dedicated validation page found |
| **CCBlade** (WISDEM) | BEM (guaranteed convergence) | Apache-2.0 | standalone 1.3 (2022) · 2025-08-07; bundled in WISDEM 4.3.0 (2026-11-28) | Python (Fortran core) | ✅ via WISDEM arm64 wheels | not checked |
| **CCBlade.jl**, **DuctAPE.jl** (BYU) | BEM; ducted-rotor panel + BEM | MIT | 1.0.0 (2025-06-19); 0.8.3 (2025-12-09) | Julia | Julia | not checked |
| **OpenFAST AeroDyn** | BEM/DBEMT, OLAF free-vortex wake, unsteady aero; wind-turbine oriented (1–3 blades) | Apache-2.0 | 5.0.0 (2026-03-12) | Fortran, C bindings | ✅ conda-forge osx-arm64 | not checked |
| **XROTOR / QPROP / DFDC** (Drela) | Propeller lifting line/BEM; prop–motor; ducted fan | GPL-2.0-or-later | 7.55 (2011) / 1.22 (2007) / 0.70 (2005) | Fortran CLI | build from source | not checked |
| pyBEMT | BEMT | MIT | 2022-10-24 (stale) | Python | source | — |
| **PX4 SITL (gz)** | Reference multirotor/VTOL dynamics; motor-model plugin; airframe parameters in SDF | BSD-3-Clause | v1.18.0 (2026-11-24) | C++, MAVLink, ROS 2 | ✅ (docs: Apple Silicon) | parameters only |
| **ArduPilot SITL** | Built-in vehicle physics; frame parameters in `SIM_Frame.cpp`; JSBSim/JSON back-ends | GPL-3.0-or-later | Plane-4.7.3 (2026-11-19) | C++, MAVLink | ✅ (build guide is written for Apple Silicon) | — |
| RotCFD | Rotorcraft CFD | **Proprietary** | 0.9.15 | GUI | x86_64 only | excluded |
| Dymore, HeliX | Comprehensive / FDM | **unverified** (no official page found) | — | — | — | — |

No maintained open comprehensive rotorcraft code equivalent to CAMRAD/NDARC was found. DUST
(+MBDyn), FLOWUnsteady and OpenFAST are the closest open references.

## Lighter-than-air

| Tool | Scope | Licence | Activity | Note |
|---|---|---|---|---|
| **JSBSim** FGBuoyantForces/FGGasCell | 6-DOF with gas cells and ballonets | LGPL | maintained | Only maintained, credible LTA flight-dynamics option found |
| ADaPT (Concordia) | Airship conceptual design on OpenMDAO | MIT (LICENSE; GitHub shows NOASSERTION) | 77 commits, 2026-10-06 to 2026-10-29 (new) | Promising but immature; no validation found |
| airship_simulation (MPI) | ROS/Gazebo deformable blimp | GPL-3.0-or-later | 2021 (stale) | — |
| ASTRA, Tawhiri, Balloon Learning Env. | Balloon trajectory | BSD-3-Clause / GPL-3.0 / Apache-2.0 | 2021–2023 (stale or archived) | — |

## High-speed (generic, civilian/academic)

| Tool | Method | Licence | Activity | Arm64 | Validation |
|---|---|---|---|---|---|
| **SU2** (incl. NEMO) | Euler/RANS, thermochemical non-equilibrium | LGPL-2.1-or-later | 8.6.0 (2026-10-30) | build from source | M=2 wedge vs oblique-shock theory (tutorial) |
| **PANAIR A502** (PDAS) | Higher-order panel method, sub- and supersonic | public domain per PDAS (no licence file) | PDAS page 2022-05-23 | build from source (Fortran 90) | sample cases with reference outputs |
| **MachLine** (USU) | Unstructured sub- and supersonic linear panel method | MIT | 2024-10-02 | build from source | references not opened |
| OpenVSP Wave Drag | Eminton–Lord linear theory | NASA-1.3 | 3.57.1 | ✅ | Sears–Haack vs analytic and Cart3D, ~1 count (Aerospace 2024) |
| pyPanair / panairwrapper | PANAIR wrappers | MIT / none | 2017 / 2022 (stale) | — | — |
| Cart3D, CBAERO (NASA) | Cartesian Euler / aerothermo | **Not open source** (US Government release / US-only) | — | — | excluded |

## Validation evidence table
Sources were opened on 2026-12-10 by the research worker or its sub-survey. "Code-to-code" means
comparison with another program, not with measurements.

| Tool | Evidence (what was compared) | Source | Type | Strength |
|---|---|---|---|---|
| AeroSandbox | VLM/LL/AeroBuildup polars vs NACA RM-A50K27 tunnel data; Firefly UAV flight data | Sharpe, MIT PhD thesis 2024 (repo `tutorial/` PDF) | experiment | medium |
| NeuralFoil | vs XFOIL on a held-out test set; NACA 0012 post-stall vs NACA TN 3361 | arXiv 2503.16323 (2025); Sharpe thesis | code-to-code + experiment | medium |
| AVL | Box-wing Oswald factor vs Hoerner/Prandtl/tunnel; F3J sailplane phugoid and Dutch-roll frequencies vs flight | Budziak, HAW Hamburg 2015; Deperrois 2011 (flow5.tech) | experiment | low–medium (student/hobby reports) |
| XFOIL | XFOIL/OVERFLOW tables vs legacy tables and tunnel data | NTRS 20220000003 (2022) | experiment | medium |
| OpenVSP/VSPAERO | VLM vs OVERFLOW RANS, propeller-blown wings | NTRS 20210017397 (2021) | code-to-code | medium |
| JSBSim | NASA/NESC 6-DOF check-cases vs independent simulations | NASA/TM-2015-218675 Vol. I | code-to-code | high (for EOM) |
| SU2 | NASA TMR flat plate SA/SST vs FUN3D and CFL3D; M=2 wedge vs theory | su2code.github.io V&V and tutorials | code + analytic | high |
| OpenFOAM | HiLiftPW-3 (HL-CRM, JSM) vs STAR-CCM+ (CL, CD within 3 %) and JSM experiment | Ashton & Skaperdas, J. Aircraft 2019 | experiment | high |
| RCAIDE | NASA CRM (NTF) R² 0.96 lift / 0.94 drag (README); AST 2026 paper (full text not opened) | RCAIDE_LEADS README; doi 10.1016/j.ast.2026.112328 | experiment | medium (partial) |
| SUAVE | CRM, X-57, PROWIM, ONERA M6 aero V&V | Botero et al., AIAA 2022-1929 | experiment + code | medium |
| Aviary | vs FLOPS/GASP outputs | README; "Comparison to FLOPS" docs | code-to-code | low–medium |
| OpenMDAO | `check_partials` FD/CS derivative verification | openmdao.org docs; Gray et al., SMO 2019 | verification only | n/a |
| OpenAeroStruct | uCRM-9 wingbox optimisation vs RANS+FEM | Chauhan & Martins, EngOpt 2018 | code-to-code | medium |
| pyCycle | N+3 geared turbofan vs NPSS, within 0.03 % | Hendricks & Gray, Aerospace 2019 | code-to-code | high |
| OpenConcept | TBM 850 / King Air C90GT vs published data (balanced field length close; fuel burn ~25 % low) | Brelje & Martins, AIAA 2018-4979 | published performance | medium |
| FAST-OAD | Only "validated on the specifications of an Airbus A320" (no numbers) | David et al., IOP 2021 | — | weak |
| MachUpX | Goates & Hunsaker, J. Aircraft (paper not opened) | USU dataset page | experiment (claimed) | partial |
| Digital DATCOM, XFLR5 | Kahu UAV in the full-scale LaRC 12-ft tunnel vs DATCOM, XFLR5, panel and CFD | Shafer et al., NTRS 20140006172 (2014) | experiment | medium |
| Tornado | C/Python port vs Matlab original | ICAS 2018-0846 | code-to-code | weak |
| CalculiX, Code_Aster | NAFEMS LE10 vs reference; Code_Aster SSLV111 vs analytic | FeenoX LE10 report 2021 (third party); Code_Aster V3.04.111 (mirror) | benchmark/analytic | medium |
| DUST | XV-15 hover/conversion/cruise vs experiment and URANS | Zanotti et al., Appl. Sci. 11:3385 (2021) | experiment | medium–high |
| FLOWUnsteady | DJI 9443, TUD F29, Beaver propeller and blown wing | flow.byu.edu validation page | experiment | medium–high |
| OpenVSP wave drag | Sears–Haack vs analytic and Cart3D | Abraham et al., Aerospace 11:359 (2024) | analytic + code | medium |

### Activity and evidence notes
- Licences checked from LICENSE files or headers: RCAIDE AGPL-3.0; CEASIOMpy proprietary (2026);
  OptVL GPL-3.0; Aviary, OpenMDAO, pyCycle Apache-2.0 (GitHub shows NOASSERTION); SU2 and JSBSim
  "or any later". Discrepancy: OpenAeroStruct is Apache-2.0 on GitHub but its PyPI metadata says
  "BSD-3".
- Unreachable from this environment: gmsh.info, code-aster.org, DTIC, NGA. Mirrors, SPDX or GitLab
  were used instead, as noted per row.
