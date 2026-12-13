# Module: `aeroforge.analyses.multirotor` (quadcopter analyses and reference vehicle)

This module covers the M3 quadcopter scope (active vehicle scope: fixed-wing airplanes and quadcopters). It
provides:
- hover, endurance, forward-flight and control-allocation analyses for multirotors, as plain
  functions and as graph nodes;
- a reference quadcopter built only from public measured data, the Bitcraze **Crazyflie 2.0**;
- a 6-DOF model of that quadcopter on the dynamics core, with the firmware's attitude
  controller.

Validation and status: `validation/reports/multirotor.md`. Every number of the reference vehicle,
with its source, page and table: `python/aeroforge/analyses/multirotor/crazyflie2_source_data.json`
and `SOURCES.md` (section "Multirotor reference quadcopter").

```
analyses/multirotor/
  rotor_map.py        measured static rotor map C_T(Ω), C_P(Ω); propeller↔rotorcraft coefficients; FM
  hover.py            hover from the map + momentum theory
  endurance.py        battery energy model
  forward_flight.py   level-flight trim, Glauert inflow, power, drag model
  allocation.py       effectiveness matrix, mixer, saturation handling, attainable moment set
  crazyflie2.py       reference vehicle: source data, maps, canonical model, node settings
  crazyflie2_source_data.json   every transcribed value with source/page/table and file hashes
  simulation.py       6-DOF model (dynamics core) + firmware PID, hover trim, step responses
analyses/nodes/multirotor.py    graph nodes multirotor.{hover,endurance,forward_flight,allocation}
```

All quantities are SI. Canonical-model positions are in the structural frame (x aft, y right,
z up). Allocation and the 6-DOF use body FRD axes about the CG (docs/conventions.md).

## 1. Audit of the existing rotor element (dynamics core)

`crates/aeroforge-dynamics/src/rotor.rs` (tests: `tests/verify_r3_rotor.rs`) models:
- **Theory:** blade-element plus uniform-inflow momentum theory (BEMT) in hover, axial and
  edgewise flight.
- **Blade:** rectangular, with linear twist, no flapping and a linear lift slope.
- **Inflow:** Johnson's 2004 inflow law (Glauert momentum theory outside the vortex-ring
  region, Johnson's baseline cubic inside it).
- **Coefficients:** rotorcraft convention, `T = C_T ρ A (ΩR)²`, with
  `P = T(V_c + κ v_i) + ρA(ΩR)³ σ c_d0/8` and `Q = P/Ω`.
- **Inputs:** collective pitch and rotor speed. It needs chord, twist, collective, lift-curve
  slope, `c_d0` and `κ`.

It was **not** used for the reference quadcopter:
- The Crazyflie propeller is a tapered, twisted, fixed-pitch propeller (UIUC geometry), and its
  section data are not published.
- Fitting five BEMT parameters to two static curves would be a calibration presented as
  physics.
- The vehicle is controlled through motor commands, not collective pitch.

The 6-DOF instead uses the existing `propulsion_table` element, which carries the measured
installed maps directly (§6). The analyses work on measured maps (§2). No Rust change was
needed.

## 2. Measured static rotor map (`rotor_map.py`)

`StaticRotorMap` holds `C_T(Ω)` and `C_P(Ω)` in the propeller convention, with `n` in rev/s:
- `T = C_T ρ n² D⁴`;
- `P = C_P ρ n³ D⁵`.

The data are tabulated at increasing rpm and interpolated linearly. Outside the measured range
it raises `MapRangeError`; there is no extrapolation. Construction refuses non-monotonic thrust
(`2C_T + nC_T' > 0` checked at the segment ends).

Conversion to rotorcraft coefficients (`T = C_T ρ A (ΩR)²`):
- `C_T,rc = 4C_T/π³`;
- `C_P,rc = 4C_P/π⁴`.

Momentum theory gives:
- the induced velocity `v_h = √(T/(2ρA))`;
- the ideal power `P_ideal = T v_h`;
- the figure of merit `FM = P_ideal/P = √(2/π) C_T^{3/2}/C_P = C_T,rc^{3/2}/(√2 C_P,rc)`.

Both forms are computed and compared (check A1).

Reference-vehicle maps:
- **installed** (on the vehicle): Förster 2015 eqs. 3.3 and 3.4, thrust and ω against motor
  command, sampled every 2000 counts from 2000 to 64000. That is 4415–28551 rpm at the UIUC
  true diameter of 1.85 in, evaluated at ISA sea-level density;
- **isolated propeller**: UIUC Vol. 2, Crazyflie tractor specimens 1 and 2 (static data;
  the blade geometry is specimen 1's only).

## 3. Hover (`hover.py`)

`n` identical rotors share the weight equally: `T_i = m g/n`. The rotor speed comes from the
map (Brent root), the shaft power from `C_P`, and FM as in §2.

Not modelled:
- rotor–rotor interference;
- fuselage download;
- ground effect.

An installed map contains the installation effects that were present when it was measured.

## 4. Endurance (`endurance.py`)

- usable energy `E = Σ E_battery · usable_fraction`;
- electrical power `P_el = P_shaft/η + P_avionics`;
- endurance `t = E/P_el`.

This assumes constant power over the discharge. Voltage sag, capacity-rate effects and
temperature are not modelled.

For the Crazyflie, η and `P_avionics` are derived (`crazyflie2.electrical_derivation`) from:
- the Bitcraze 2015 table's electrical power `V·I`. Its zero-thrust row gives `P_avionics`;
- Förster's shaft power at the same thrust.

As a result `P_el` at hover thrust equals the table's measured value
(validation report, B5 caveat).

## 5. Forward flight (`forward_flight.py`)

The module docstring gives the full derivation.
- **Trim.** Level flight, pitch `θ` and total thrust `T`, against:
  - parasite drag `½ρV² f` (`f` from settings, with a mandatory source);
  - Förster's linear rotor drag `f_a = K Σ|Ω_i| v_b`.
- **Inflow.** Glauert's edgewise momentum relation per rotor,
  `v √(V_t² + (V_n + v)²) = v_h²`, solved by a safeguarded Newton iteration
  ([LEISHMAN2006] ch. 2, [JOHNSON2004] p. 3).
- **Power.** `P_i = T_i(V_n + v) + P_0(1 + μ²)`, with `P_0 = P_static − T_i v_h`. The `2μ²`
  H-force term is carried by the rotor-drag trim, so it is not added twice.

Flags:
- `μ > mu_max` (default 0.1, the static-map limit);
- speeds above the drag identification range (4 m/s for Förster);
- nose-up inflow (`V_n < 0`).

The model has no forward-flight data to compare against (B7). The Crazyflie body drag area is
not published, because Förster removed it before fitting. The reference settings therefore use
`f = 0` and say so, which gives the rotor-drag-only lower bound on power.

## 6. Control allocation (`allocation.py`)

**Effectiveness.** Per unit rotor thrust, the wrench is `[1, −y_i, x_i, s_i c]` (rows T, L, M,
N; body FRD, thrust up):
- `c = dQ/dT` is the slope of the reaction-torque map;
- `s_i = +1` for a rotor spinning counter-clockwise seen from above.

**Mixer.** `t = B⁺d`. For the symmetric X layout this equals the closed form
`t_i = T/4 − sign(y_i)L/(4l) + sign(x_i)M/(4l) + s_i N/(4c)` (check A5).

**Saturation strategies:**
- `clip`;
- `firmware_cap`: the Crazyflie `powerDistributionCap`. It subtracts the top rotor's excess
  from all rotors, which keeps the moments of a balanced layout exactly. AeroForge subtracts in
  thrust units (N). That matches the firmware's force-torque mode, whose motor values are
  proportional to thrust (`f/THRUST_MAX · 65535`); in legacy mode the firmware caps in command
  counts, which are not proportional to thrust (Förster eq. 3.3);
- `yaw_first`: sacrifice yaw first, then roll/pitch. Each step uses the largest feasible
  scale, in closed form.

**Attainable moment set:**
- per-axis limits at fixed thrust, by LP (HiGHS);
- the full set: the convex hull of the box-corner images. It is a zonotope, so its volume is
  checked against `Σ|det|` over column triples;
- the fixed-thrust slice: the hull of the images of the box-edge intersections.

The allocation node takes `c` as the central-difference slope of the rotor map at hover.
`thrust_max` defaults to the map's highest measured point, which is not a rating.

## 7. Reference vehicle: Crazyflie 2.0 (`crazyflie2.py`)

| Item | Value | Source |
|---|---|---|
| mass | 28.0 g | Förster App. A p. 57 |
| inertia (about CG) | eq. 2.18 p. 20, read as the eq. 2.1 tensor: products `∫xy dm` = −(printed entries), checked by re-running App. C.1.4 (`validation/scripts/foerster_inertia_solve.py`). Förster's x is the pitch axis and y the roll axis (Fig. 2.4, p. 8), so `Ixx_CF = I_yy,F` and `Iyy_CF = I_xx,F` | Förster |
| thrust, ω, torque vs command | eqs. 3.3, 3.4, 3.5 | Förster |
| motor lag | H2(z), pole 0.9695404 at 500 Hz ⇒ τ = 64.7 ms | Förster eqs. 3.16–3.17 |
| rotor drag | K = diag(−9.1785, −9.1785, −10.311)·10⁻⁷ kg/rad | Förster eq. 4.8 |
| arm length, motor layout, spin directions | 0.046 m (centre to motor); M1 front-right CCW, M2 rear-right CW, M3 rear-left CCW, M4 front-left CW | firmware platform_defaults_cf2.h, power_distribution_quadrotor.c |
| PID gains, mixer, cap | stock values | firmware |
| battery | 240 mAh × 3.7 V, usable fraction 1.0 (**assumption**) | datasheets |
| propeller geometry | UIUC tractor 1 stations | UIUC Vol. 2 |

**Inertia in AeroForge axes** (×10⁻⁶ kg·m², products `∫xy dm`):

| frame | Ixx | Iyy | Izz | Ixy | Ixz | Iyz |
|---|---|---|---|---|---|---|
| firmware (x fwd, y left, z up) | 16.655602 | 16.571710 | 29.261652 | +0.830806 | −1.800197 | +0.718277 |
| body FRD (dynamics core) | 16.655602 | 16.571710 | 29.261652 | −0.830806 | +1.800197 | +0.718277 |
| structural (x aft, y right, z up) | 16.655602 | 16.571710 | 29.261652 | +0.830806 | +1.800197 | −0.718277 |

- **Assumption:** Förster's +y points forward, so his +x points right
  (`x_CF = y_F`, `y_CF = −x_F`, `z_CF = z_F`). The thesis does not say which end of the roll
  axis is the nose. If +y_F pointed aft, `Ixz` and `Iyz` would change sign; the moments and
  `Ixy` would not.
- **Inconsistency in the source:** App. C.1.7 computes the "xy" mounting-axis distance with the
  direction (−1, 1, 0), while the solve in App. C.1.4 uses (1, 1, 0)/√2. With (−1, 1, 0) the
  sign of `Ixy` flips. AeroForge follows the solve that produced the published matrix.
- The products are 4–11 % of Ixx, so they matter mainly for cross-axis coupling. Compared with
  the earlier reading (products taken as printed, x forward), the primary angular response to a
  unit moment moves by < 0.2 % per axis, while the roll→yaw and yaw→roll couplings change sign
  and roughly double (validation/reports/multirotor.md §1.4).

**Assumptions** (also stated in the canonical model's `meta`):
- rotor hubs lie in the CG plane;
- the usable battery fraction is 1.0;
- the engine `max_power` and `max_rotation_speed` are the highest measured point, not a rating.

`canonical_model()` returns a valid `multirotor` canonical model. `node_settings()` returns the
settings of the four nodes for this vehicle.

## 8. 6-DOF model and controller (`simulation.py`)

**Plant** (`aeroforge.dynamics_model/1`):
- rigid body: Förster mass and inertia;
- one `propulsion_table` element with four engines, one per motor. Each has a thrust axis
  along structural +z and its hub at the motor position;
- control `cmd_mK` = command/65535, with first-order lag τ;
- thrust `f(cmd)` (eq. 3.3) on a 50-count grid, with interpolation error 9.7e-8 of hover
  thrust;
- reaction torque `∓τ(f)` (CCW rotors −);
- power draw `τΩ`.

Not modelled:
- rotor drag;
- rotor gyroscopic moments (rotor inertia is not published);
- ground effect and battery sag;
- sensors, the estimator and filters.

**Controller** (`FirmwarePID`): the firmware's cascaded attitude → rate PID at 500 Hz, with
the stock gains, legacy mixer, int16 output clamp and `[0, 65535]` command cap.
- P acts on the error and D on the measurement; the integral is clamped.
- It is fed the true attitude and rates. Signs follow controller_pid.c (the firmware frame is
  x forward, y left, z up, so the yaw signs flip).
- The nonlinear loop advances the dynamics core one control period per `simulate` call, holding
  the commands (ZOH). The linear loop uses `linearize(include_actuators)` with an exact ZOH.

Functions:
- `hover_trim()`;
- `open_loop_roll_step(Δ)` and `analytic_roll_step_rate(Δ, t)`: the reference for check A7;
- `closed_loop_attitude_step(axis, step)` and `linear_closed_loop_attitude_step(axis, step)`:
  the pair compared in check A8.

## 9. Graph nodes (`analyses/nodes/multirotor.py`)

| type_id | needs | reads | settings (key) |
|---|---|---|---|
| `multirotor.hover` | — | `/mass/max_takeoff_mass`, `/geometry/rotors` | `rotor_map`, `altitude`, `delta_isa` |
| `multirotor.endurance` | `hover` | `/geometry/rotors`, `/propulsion/engines`, `/propulsion/energy` | `avionics_power` (+source), `efficiency` (+source; default: the motors') |
| `multirotor.forward_flight` | — | `/mass/max_takeoff_mass`, `/geometry/rotors` | `rotor_map`, `airspeeds`, `parasite_drag_area` (+source), `rotor_drag`, `mu_max` |
| `multirotor.allocation` | — | `/mass`, `/geometry/rotors` | `rotor_map`, `strategy`, `thrust_min/max`, `torque_per_thrust`, `demands` |

**Rotor map setting.** The measured map is a node setting with a mandatory source, because the
canonical `Rotor` carries geometry, not test data. Its diameter must equal the lift rotors'
diameter to 1e-6.

**Exposure.** The service discovers the nodes automatically, like every other `AnalysisNode` in
`aeroforge.analyses.nodes`. They are therefore available through `list_node_types`,
`add_analysis_node`, `run_analyses` and `get_results`, over HTTP and MCP. No graph template is
registered; see follow-ups.

## 10. Limitations and follow-ups

- **B1 fails** at the two highest table rows. The installed thrust map is up to 21 % below the
  Bitcraze table at high rpm, and UIUC thrust is up to 29 % above it (B2). Thrust limits at high
  command may be underestimated.
- No forward-flight or step-response data exist for validation (B7, B8).
- The body drag area is unknown.
- The 6-DOF omits rotor drag and gyroscopics.
- Measured rotor maps have no field in the canonical schema; they live in node settings.
- The Förster thesis is InC-NC. Only its published numeric identification results are used, as
  cited facts; the project's assessment (2026-12-13, not legal advice) is that these numbers are
  facts and not covered by the non-commercial exclusion (row in `licenses/data-and-models.md`). The UIUC database states no
  licence.
