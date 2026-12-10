# Roadmap

Priorities follow the project brief. A level is "done" only when its modules reach at least
**numerically verified** (see AGENTS.md vocabulary).

## P1 — validated foundation
- [ ] Core math: rotations, frames, integrators, roots, interpolation, numdiff
- [ ] Atmosphere (US 1976), gravity, wind, turbulence
- [ ] Basic aerodynamics (airfoils, thin airfoil, lifting line, VLM, compressibility, drag)
- [ ] 6-DOF EOM, aircraft config, actuators
- [ ] Trim
- [ ] Python API (bindings)
- [ ] Automated numerical validation in CI

## P2
- [ ] Linearisation, modal analysis, stability workspaces
- [ ] Control library (Python)
- [ ] State estimation (KF/EKF/UKF, GNSS/INS)
- [ ] Monte Carlo / batch infrastructure
- [ ] Web workspace: configuration, 3-D view, playback, telemetry, stability, control

## P3
- [ ] Propulsion: piston/prop, electric, gas-turbine cycle
- [ ] Aircraft design: constraint analysis, mission, sizing, optimisation, UQ
- [ ] 2-D panel method, additional aero
- [ ] Rotating-Earth EOM variant
- [ ] Performance optimisation (profiling-driven)
