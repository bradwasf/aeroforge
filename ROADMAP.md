# Roadmap

Revised 2026-12-10 per D-009. "Done" means at least **numerically verified** (AGENTS.md vocabulary).

## Milestone M1 — Foundation (in progress)
- Canonical aircraft model + units + JSON Schema; project/revision store; analysis graph engine
- Solver adapter framework; first adapters (AeroSandbox VLM/AeroBuildup, NeuralFoil, python-control)
- Rust core math + atmosphere
- Competitive landscape + capability matrix; reference aircraft data with verified sources

## Milestone M2 — Vertical slice (the priority)
On one publicly documented civilian reference aircraft, end-to-end and reproducible:
1. mission requirements → 2. parametric configuration → 3. geometry + 3-D view →
4. aerodynamics → 5. mass + propulsion → 6. performance (mission, constraints) → 7. stability
(derivatives, trim, modes) → 8. 6-DOF flight simulation → 9. parameter change →
10. automatic incremental recompute → 11. revision comparison → 12. exported report with provenance.
Delivered through Python API, HTTP API, MCP tools and the web IDE.

## Milestone M3 — Breadth and fidelity
- Scope (D-012 amendment): airplanes, civil and military, and quadcopters. Other vehicle types come later.
- Rotor force element (momentum theory + blade-element) and a quadcopter reference vehicle with public measured data; quadcopter analyses (hover, endurance, forward flight, control allocation)
- Military airplane reference (public data, e.g. an F-16 class aero model as in Stevens & Lewis / NASA TP 1538), analysis only (no weapons functionality)
- AVL / XFOIL subprocess adapters (if buildable locally), JSBSim cross-validation of the 6-DOF
- Control design workspace (python-control), state estimation (KF/EKF/UKF, GNSS/INS)
- Monte Carlo and parameter sweeps through the graph; optimisation workspace (SciPy / OpenMDAO)
- Preliminary structures: wing-box beam sizing; OpenAeroStruct evaluation
- Geometry export: STL/OBJ/glTF (native), STEP via CadQuery (optional adapter)
- Geometry import (T24, D-043): parametric OpenVSP / AVL / XFLR5 / CPACS → canonical model; CAD/mesh (STEP, IGES, STL, OBJ, glTF) as reference geometry
- Airfoil file import (T22-06): Selig, Lednicer, XFOIL, MSES (element 1), CSV/TSV, AirfoilDefinition JSON
- AI assistant panel (OpenAI-compatible endpoint, user-configured, off by default)

## Later (extension points only for now)
Multi-element (high-lift) airfoil sections and transonic coupled section solvers; other vehicle types (helicopters, tiltrotors, eVTOL lift+cruise, lighter-than-air), higher-fidelity CFD (SU2/OpenFOAM), FEA (CalculiX), aeroelasticity, thermal, electrical, hydraulics,
landing gear, manufacturing, cost, airworthiness requirements management, collaboration,
distributed execution.
