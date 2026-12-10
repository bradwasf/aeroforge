# Capability matrix

Status: research worker, 2026-12-10. Read with [landscape.md](landscape.md) (licences, activity,
evidence). Cell legend:

- ✅ **adequately solved by open tools.** AeroForge only adapts the tool.
- 🟡 **partly solved.** The tools exist, but integration, validation or usability is the gap, and
  this is where AeroForge adds value.
- ❌ **no credible open tool found.**

**Bold** = selected or recommended (solver-selection.md). *Italic* = optional or later.

## 1. Discipline × fidelity (fixed-wing)

| Discipline | Low (handbook, empirical, surrogate) | Mid (potential flow, BEM, lumped) | High (RANS, FEM, 6-DOF with tables) | Status · AeroForge value |
|---|---|---|---|---|
| Geometry / CAD | **AeroSandbox** geometry | *OpenVSP* (NASA-1.3, external only) | *CadQuery/OCP*, *Gmsh* | 🟡 No open tool maps one canonical model to AVL, ASB, VSP, STEP and meshes. **Core AeroForge value.** |
| Airfoil aero | **NeuralFoil** | **XFOIL** (M3) | *SU2* 2-D RANS | ✅ |
| Wing / aircraft aero | **AeroSandbox AeroBuildup** | **AeroSandbox VLM**, **AVL** (M3), MachUpX, OptVL, VortexLattice.jl | *SU2*, *OpenFOAM* | ✅ solvers exist; 🟡 cross-solver comparison with provenance is missing |
| Stability derivatives | AeroBuildup | **AVL**, **ASB VLM** (α, β, p, q, r) | SU2 (forced motion / adjoint: unverified) | 🟡 Validation against flight data (Navion) is rarely packaged. **AeroForge value.** |
| Mass and inertia | AeroSandbox / RCAIDE weight build-ups | — | CAD mass properties | 🟡 |
| Propulsion: piston/propeller | ASB `propulsion_propeller`, JSBSim engine models | BEMT (see rotorcraft) | — | 🟡 Public engine-deck data are scarce |
| Propulsion: gas turbine | — | **pyCycle** | — | ✅ (on OpenMDAO) |
| Performance and mission | AeroSandbox, RCAIDE, Aviary, FAST-OAD, OpenConcept | dymos trajectory optimisation | — | ✅ many tools; 🟡 each owns its own aircraft model (the integration gap) |
| Flight dynamics: linear | **python-control** | AVL eigenmodes | — | ✅ |
| Flight dynamics: 6-DOF nonlinear | — | **AeroForge Rust core**, **JSBSim** (M3) | — | ✅ JSBSim; AeroForge adds Monte Carlo throughput and the graph link |
| Control and estimation | python-control, SciPy | CasADi / dymos optimal control | — | ✅ |
| Structures | ASB `mass_structural` | OpenAeroStruct (beam) | *CalculiX*, *Code_Aster* | 🟡 Preliminary wing-box sizing is not integrated with aero loads |
| Aeroelasticity | — | OpenAeroStruct (static) | — | ❓ Dynamic aeroelasticity (flutter) tools were **not surveyed** (time box) |
| Noise | RCAIDE aeroacoustics | — | — | 🟡 |
| MDO / optimisation | SciPy | **OpenMDAO**, dymos, CasADi | — | ✅ |
| Provenance, revision diff, incremental recompute, AI-agent (MCP) access | — | — | — | ❌ None of the surveyed tools provides these across solvers. **AeroForge core product.** |

## 2. Vehicle class × capability (open tools only; proprietary and noncommercial excluded)

| Vehicle class | Aero (low → mid → high) | Propulsor / rotor | Flight dynamics & sim | Sizing / mission | Status · AeroForge value |
|---|---|---|---|---|---|
| Fixed-wing GA / transport (civil or military airframe) | ASB, NeuralFoil → AVL, XFOIL, VLM.jl → SU2, OpenFOAM | ASB propeller, JSBSim, pyCycle | **Rust core**, JSBSim, python-control | ASB, Aviary, RCAIDE, FAST-OAD, OpenConcept | ✅ tools; 🟡 integration, provenance, flight-data validation (**slice**) |
| Glider / sailplane | as fixed-wing (XFOIL/NeuralFoil at low Re) | — | JSBSim, Rust core | ASB | ✅ |
| Supersonic / high-speed | OpenVSP wave drag (NASA-1.3), PANAIR, MachLine → SU2 (Euler/RANS, NEMO) | pyCycle | JSBSim (tables) | Aviary (subsonic focus) | 🟡 Linear methods exist but are stale or GPL-incompatible; open conceptual supersonic tool chains are thin |
| Helicopter | DUST, FLOWUnsteady → OpenFOAM/SU2 | BEMT (CCBlade, RCAIDE), XROTOR | JSBSim FGRotor | RCAIDE | 🟡 **No open CAMRAD/NDARC-class comprehensive code** (❌ for rotor aeroelastic trim). Major gap. |
| Multirotor UAV | BEMT (CCBlade, RCAIDE), VSPAERO actuator disk | CCBlade, QPROP, RCAIDE | **PX4 SITL** (BSD-3), ArduPilot SITL (GPL-3.0+), Rust core | RCAIDE, ASB | 🟡 Good parts; no shared vehicle model linking design to SITL parameters. **AeroForge value** (reference: NASA GAMMA). |
| eVTOL / tiltrotor / lift+cruise | RCAIDE, DUST, FLOWUnsteady, VSPAERO | RCAIDE networks, DuctAPE.jl, DFDC | JSBSim (partial), PX4 VTOL | RCAIDE (AGPL), OpenConcept | 🟡 Transition aero and interactional effects need mid/high fidelity (DUST, FLOWUnsteady); integration gap |
| UAV (fixed-wing) | as fixed-wing | QPROP, ASB | PX4/ArduPilot SITL, JSBSim | ASB | ✅ tools; 🟡 integration |
| Lighter-than-air | (no maintained aero tool found) | — | **JSBSim** gas cells/ballonets | ADaPT (2 months old) | ❌ / 🟡 Thin ecosystem; extension point only |

## 3. Where AeroForge adds the most value (ranked)
1. **One canonical model to many solvers**, with provenance and incremental recompute (no open tool
   does this across AVL, AeroSandbox, JSBSim, SU2, PX4 …).
2. **Validation packaging**: public reference data (the Navion flight-extracted derivatives, the
   GAMMA SysID) checked into tests with stated tolerances. Most tools cite only code-to-code
   evidence (landscape.md validation table).
3. **Rotorcraft/eVTOL integration** of BEMT, VPM (DUST/FLOWUnsteady) and SITL. The open
   comprehensive-analysis gap is real, but filling it is a research effort, not an adapter.
4. **Licence-aware orchestration**: subprocess isolation for GPL-incompatible or GPLv2-only tools;
   the manifest records the licence (licensing.md).
