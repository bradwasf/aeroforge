# AeroForge architecture

Conventions (units, frames, signs, state vector) are binding and live in
[`docs/conventions.md`](docs/conventions.md).

## Layering

```
              web/ (React + TS + three.js, Vite)      port 47611 (dev)  ──HTTP/JSON──┐
                                                                                     │
  python/aeroforge/server   FastAPI, 127.0.0.1:47610  ◄─────────────────────────────┘
  python/aeroforge/{control, estimation, design, sim, io}   pure Python (NumPy/SciPy)
  python/aeroforge/{atmosphere, aero, dynamics, propulsion}  thin wrappers over _core
  ───────────────────────── PyO3 / maturin: aeroforge._core ─────────────────────────
  crates/aeroforge-py         bindings only (no numerics)
  crates/aeroforge-sim        scenarios, batch + Monte Carlo (Rayon), telemetry, checkpoint
  crates/aeroforge-dynamics   aircraft model, 6-DOF EOM, actuators, trim, linearisation
  crates/aeroforge-propulsion propeller, piston, electric, turbojet/turbofan cycle
  crates/aeroforge-aero       airfoils, thin-airfoil, lifting-line, VLM, compressibility, drag
  crates/aeroforge-atmos      US Std Atmosphere 1976, gravity, wind, turbulence
  crates/aeroforge-core       constants, units, rotations, frames, ODE integrators,
                              root finding, interpolation, numerical differentiation
```

Dependency graph (acyclic): `core ← atmos ← propulsion`, `core ← aero`,
`{core, atmos, aero, propulsion} ← dynamics ← sim ← py`.

**Why this split** (see DECISIONS.md): the hot paths (6-DOF integration, Monte Carlo, VLM
assembly, turbulence generation) are in Rust; design-time algorithms where mature, verified
implementations already exist (Riccati equations, pole placement, optimisation, statistics) are in
Python on top of SciPy rather than re-implemented.

## Crate contracts

### aeroforge-core
- `constants`, `units` — see source; exact definitions with citations.
- `rotation` — `quat_from_euler321(phi, theta, psi) -> Quat`, `euler321_from_quat(&Quat) -> (phi, theta, psi)`,
  `dcm_nb(&Quat) -> Mat3`, `quat_derivative(q: [f64;4], omega_b: Vec3) -> [f64;4]`,
  elementary rotations `rot_x/rot_y/rot_z` (passive/active stated in docs).
- `frames` — WGS 84 `geodetic_to_ecef(lat, lon, h)`, `ecef_to_geodetic(&Vec3)` (closed-form or
  iterative, accuracy stated), `dcm_ned_from_ecef(lat, lon)`, `ecef_to_ned`, `ned_to_ecef`,
  `dcm_body_from_wind(alpha, beta)`, `dcm_body_from_stability(alpha)`, `aero_angles(v_rel_b) -> (V, α, β)`.
- `integrate` — `trait OdeSystem { fn dim(&self)->usize; fn rhs(&self, t, x:&[f64], dxdt:&mut [f64]); }`;
  `enum FixedMethod { Euler, Heun, Rk4 }`, `fn step_fixed(...)`, `fn integrate_fixed(...)`;
  `Dopri5` adaptive (rtol, atol, h_min, h_max, max_steps) with dense output.
- `roots` — `brent(f, a, b, xtol, max_iter)`, `newton_system(f, x0, opts)` (damped Newton /
  Levenberg–Marquardt with finite-difference Jacobian), all returning `Result`.
- `interp` — `Interp1` (linear, natural cubic spline, PCHIP), `GridInterp` N-D multilinear on
  rectilinear grids, explicit `Extrapolation { Error, Clamp, Linear }`.
- `numdiff` — central-difference derivative, gradient, Jacobian with step-size rule
  `h = ε^(1/3)·max(|x|, 1)` (documented).

### aeroforge-atmos
- `isa::us1976(h_geometric) -> Result<AtmosphereState>` valid −5 km … 86 km geometric;
  `AtmosphereState { h_geometric, h_geopotential, temperature, pressure, density,
  speed_of_sound, dynamic_viscosity, kinematic_viscosity }`; `with_offset(delta_t)` for ISA+ΔT.
- `gravity` — constant, inverse-square, WGS 84 normal gravity (Somigliana + height correction).
- `wind` — constant, power-law, logarithmic boundary-layer profiles: `trait WindField { fn wind_ned(&self, t, pos_ned) -> Vec3 }`.
- `turbulence` — Dryden (MIL-F-8785C / MIL-HDBK-1797 forms), seeded, discretised exactly
  (zero-order-hold) for a given dt and airspeed.

### aeroforge-aero
- `airfoil` — NACA 4-digit and 5-digit (non-reflexed), cosine spacing, Selig/Lednicer `.dat` import.
- `thin_airfoil` — `α_L0`, `cm_c/4`, `cl(α)` from camber line via Glauert integrals.
- `panel2d` — linear-strength vortex panel method (inviscid), validated vs Kármán–Trefftz.
- `lifting_line` — Glauert/Fourier monoplane solution for straight tapered/twisted wings.
- `vlm` — horseshoe-vortex lattice for multiple planar lifting surfaces: CL, CDi (Trefftz), Cm,
  spanwise loading, derivatives (CLα, Cmα, CLq, Cmq, Clp, Cnr …) by finite rotation/perturbation.
- `compressibility` — Prandtl–Glauert, Kármán–Tsien, Laitone; DATCOM/Helmbold lift-curve slope.
- `drag` — skin-friction (laminar/turbulent/transitional), form factors, component buildup,
  Oswald-efficiency estimates, parabolic polar.

### aeroforge-propulsion
- `propeller` — actuator-disk momentum theory; tabulated `CT(J)`, `CP(J)` maps.
- `piston` — Gagg–Ferrar altitude power lapse, BSFC fuel flow.
- `electric` — DC motor (Kv, R, I0) + battery (open-circuit voltage, internal resistance).
- `gas_turbine` — Mattingly ideal and non-ideal on-design cycle analysis (turbojet, separate-flow
  turbofan): specific thrust, TSFC, efficiencies; simple installed thrust lapse.
- `trait Propulsor { fn evaluate(&self, atmos, airspeed, throttle) -> PropulsionOutput { thrust, torque, fuel_flow, power } }`.

### aeroforge-dynamics
- `MassProperties { mass, cg_b, inertia_b (3×3, about CG, body axes) }`.
- `AircraftConfig` (serde; JSON/TOML files in `aircraft/`): reference geometry (S, b, c̄,
  aero reference point), mass properties, aero model, engines (position, thrust axis, propulsor),
  actuators (first-order lag, rate and position limits), and a `source` provenance block.
- `trait AeroModel { fn coefficients(&self, input: &AeroInput) -> AeroCoefficients }`
  implementations: `DerivativeModel` (linear stability-derivative buildup) and `TableModel`
  (N-D gridded data via `core::interp::GridInterp`).
- `SixDof` implements `OdeSystem` for the 13-state rigid-body model plus appended states.
- `trim(aircraft, TrimSpec) -> Result<TrimResult>` for straight/level, climb, coordinated turn.
- `linearize(aircraft, trim) -> LinearModel { a, b, c, d, state_names, input_names }` (central
  differences) and `modes(..)` returning eigenvalues, ωn, ζ, time constants and mode labels.

### aeroforge-sim
- `Scenario` (serde): aircraft, initial condition / trim spec, duration, dt, integrator,
  environment (wind, turbulence seed), input schedule (step/doublet/3-2-1-1/ramp/table),
  dispersions for Monte Carlo.
- `run(&Scenario) -> Telemetry` (columnar `Vec<f64>` per channel with names and units).
- `monte_carlo(&Scenario, n_runs, seed) -> Vec<Telemetry | Summary>` on Rayon; results are
  bit-identical regardless of thread count.
- `Checkpoint` serialise/resume; resumed runs reproduce uninterrupted runs bit-for-bit.

## Python API (`aeroforge`)
- Mirrors the Rust modules with NumPy arrays in and out; vectorised where it matters
  (e.g. `atmosphere.isa(h_array)`).
- `aeroforge.control` — `StateSpace`, `TransferFunction`, discretisation, time responses,
  Bode/Nyquist/root-locus data, margins, ctrb/obsv, pole placement, LQR/LQI, PID with
  anti-windup, ARX system identification, sensitivity-based robustness metrics.
- `aeroforge.estimation` — KF, EKF, UKF, sensor models, GNSS/INS loosely-coupled EKF,
  NEES/NIS consistency tests.
- `aeroforge.design` — planform, mass estimation, constraint analysis, mission/Breguet,
  sweeps, sensitivity, multi-objective search, UQ.
- `aeroforge.sim` — scenario runner, experiment store, CSV/JSON/Parquet export, run comparison.
- `aeroforge.server` — FastAPI app; every endpoint calls real computation.

## Data and storage
- Aircraft definitions: `aircraft/*.toml` with provenance.
- Experiment store: `<project>/.aeroforge/runs/<run-id>/` (manifest.json + telemetry.parquet),
  overridable by `AEROFORGE_HOME`. Never outside the project unless configured.

## Ports
- API: `127.0.0.1:47610`. UI dev server: `127.0.0.1:47611`. Both localhost-only.
