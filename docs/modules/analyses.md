# Module: `aeroforge.analyses` — sizing, mass, propulsion, performance, static stability

Conceptual-design analyses organised by vehicle class (DECISIONS D-012). Each family exists as
plain functions, verified in isolation, plus a node wrapper for `aeroforge.graph`. Every output
also carries accuracy metadata (D-015).

```
analyses/
  _atmosphere.py      US 1976 stand-in, 0–32 km (to be replaced by aeroforge-atmos bindings)
  accuracy.py         Estimate models (value / numerical_error / model_uncertainty / validity / MC)
  mass_properties.py  exact mass/CG/inertia buildup; radius-of-gyration inertia estimate
  propulsion/         actuator disk, C_T/C_P(J) maps, Gagg–Ferrar piston lapse, electric chain,
                      propulsion models, propulsion-table export (docs/contracts/aero-table.md)
  fixed_wing/         polar fit, constraint analysis, point/envelope performance, mission,
                      field lengths, Raymer GA component weights, static stability
  rotorcraft/         momentum theory: hover, axial climb, edgewise induced power, multirotor endurance
  nodes/              graph node types (NODE_TYPES)
```

All quantities are SI. Positions use the structural frame (x aft, y right, z up;
docs/conventions.md). The analyses never read or write the aileron sign, so the Navion
source's opposite aileron convention does not enter here.

## Accuracy metadata (D-015)

`accuracy.estimate(unit, value, …)` returns an `Estimate_<unit>` pydantic model. Every numeric
field declares its unit, so the graph's unit check covers it.

| field | meaning |
|---|---|
| `value` | SI value |
| `numerical_error`, `numerical_error_method` | estimated absolute numerical error and how it was obtained. Methods used: re-running at a tighter ODE tolerance, root-finder `xtol`, regression standard error by the delta method, and a floating-point summation bound. `None` when the error cannot be computed. |
| `model_uncertainty`, `model_uncertainty_basis` | relative 1σ model-form uncertainty, filled **only** when a source states one. No source used here states one, so every output currently has `None` / "unquantified …". |
| `validity` | `unvalidated` is the default: no benchmark has scored these methods yet. `outside_domain` means the engine's domain checks or the method's own checks fired. `validated` is not yet produced by any output. |
| `mc_mean`, `mc_std`, `mc_samples` | seeded Monte Carlo propagation of the model's `uncertainty` section. Only `mass.buildup` does this, because it is cheap; the other nodes would need a full re-solve per sample. |

`sample_uncertain` draws normal, uniform and triangular distributions using the canonical
model's distribution kinds. It works on copies of the read slices, so the inputs are never
mutated.

## Methods and derivations

### Atmosphere (stand-in)
The stand-in uses the US Standard Atmosphere 1976 layers from 0 to 32 km geopotential:
- gradient and isothermal hydrostatic layers;
- geometric altitude converted with r0 = 6 356 766 m.

For off-standard days, pressure follows the standard profile, the temperature is offset by
ΔISA, and density comes from the ideal-gas law. Pressure, temperature and density are checked
against AeroSandbox `Atmosphere(method="isa")` to a relative tolerance of 1e-10. The
`aeroforge-atmos` crate (T03) is the intended backend; swapping it in is a one-file change.

### Propellers and rotors: momentum theory
For a uniformly loaded actuator disk, mass, momentum and energy conservation give:
- thrust `T = 2ρA(V+v_i)v_i`;
- induced velocity `v_i = (−V + √(V² + 2T/ρA))/2`;
- ideal power `P_i = T(V+v_i)`;
- ideal efficiency `η_i = TV/P_i = 2/(1+√(1+T/(qA)))`.

Two limits follow:
- `η_i → 1` as T/(qA) → 0;
- `P_i = T^{3/2}/√(2ρA)` at V = 0.

Real losses are modelled by one factor `η = k_loss·η_i`. This is the same structure as
AeroSandbox `propeller_shaft_power_from_thrust`. The node default `k_loss = 0.8` is
AeroSandbox's default and is an **assumption**; nodes warn when it is used. Thrust for a given
power is found by Brent root-finding on `P·k_loss = P_i(T)`.

Tabulated maps use the standard definitions:
- `J = V/(nD)`, `T = C_T ρ n² D⁴`, `P = C_P ρ n³ D⁵`, `η = J C_T/C_P`;
- out-of-range J raises an error; there is no extrapolation.

Rotorcraft (`rotorcraft/momentum.py`) applies the same theory:
- hover: `v_h = √(T/2ρA)`, `P = T v_h / FM`. FM is a user input; no default is shipped.
- axial climb: `v_i/v_h = −V_c/2v_h + √((V_c/2v_h)² + 1)`. Descent is rejected because of the
  vortex-ring state.
- edgewise flight, Glauert: `v_i = v_h²/√(V² + v_i²)`, so `v_i² = (−V² + √(V⁴ + 4v_h⁴))/2`.
  This gives **induced power only**: profile and parasite power need blade and body data that
  momentum theory does not supply.
- multirotor hover power and endurance, `t = E_usable/P_batt`.

### Piston engine
The power lapse is Gagg–Ferrar, `P = P_SL (σ − 0.117)/0.883`, clamped at zero. It is transcribed
from SUAVE (LGPL-2.1) and RCAIDE (AGPL-3.0), both of which cite Gudmundsson (2014) eq. 7-16. The
book itself was not read, so the correlation's data range is unverified. It applies to
normally aspirated engines at full throttle.

Fuel flow is `ṁ = BSFC·P`. A constant BSFC is an **assumption**: it ignores mixture and
part-power effects.

**Turbofan and turboprop lapse are not shipped** because no verified source was available.
`SimpleJet` accepts only a lapse function that the user supplies.

### Electric chain
- Battery draw: `P_batt = P_shaft/(η_motor η_controller)`.
- Endurance at constant draw: `E_usable/P_batt`.
- Range: Hepperle's battery-electric range, `R = E* η_total (L/D)(m_b/m)/g` (M. Hepperle,
  STO-MP-AVT-209 paper 9, eq. 8, p. 9-14; read from the paper). It is valid for constant mass and
  constant L/D.

Voltage sag, Peukert, temperature and ageing effects are not modelled.

### Propulsion table export
`propulsion.table` writes `aeroforge.propulsion_table/1` exactly as docs/contracts/aero-table.md
specifies:
- axes are throttle × airspeed × altitude;
- arrays are flattened row-major;
- per engine: thrust, fuel flow or power draw, shaft power, torque, position, and thrust axis in
  the structural frame.

`validate_propulsion_table` checks the axes key set, the array lengths and that values are
finite.

### Drag polar
Fit: `C_D = C_D0 + K (C_L − C_L,minD)²`. It is a linear least-squares fit in (1, C_L, C_L²), or
in (1, C_L²) when `symmetric`. Standard errors of the coefficients come from the residual
variance via the delta method. If the relative RMS residual exceeds 2 %, a warning says the
data are not parabolic, for example from separation or drag rise. The fit is used only inside
the fitted C_L range.

### Optimal lift coefficients (symmetric polar)
These follow from setting derivatives to zero:

| condition | C_L* | equivalently |
|---|---|---|
| maximum L/D: minimise `C_D/C_L` | `C_L* = √(C_D0/K)` | induced drag = C_D0 |
| minimum power required: minimise `C_D/C_L^{3/2}` | `C_L* = √(3C_D0/K)` | `K C_L² = 3 C_D0` |
| jet range at constant altitude: maximise `√C_L/C_D` | `C_L* = √(C_D0/(3K))` | `C_D0 = 3 K C_L²` |

**Note:** the task statement put the power minimum at "C_D0 = 3 K C_L²". That relation belongs
to the jet constant-altitude range optimum. The power minimum is at `K C_L² = 3 C_D0`, which is
what is implemented and tested.

### Constraint analysis (master equation)
From the point-mass equation along the flight path, `T − D = W (sin γ + (1/g) dV/dt)`:
- define specific excess power `P_s = V_v + (V/g) dV/dt`;
- write the condition's weight as β W_TO and its thrust as α T_SL;
- then `C_L = n β (W/S)/q` and

```
T_SL/W_TO = (β/α) [ q C_D(C_L) / (β W/S) + P_s/V ]
P_SL/W_TO = (V/η_p) · T_SL/W_TO        (propeller, constant η_p; P lapse α)
```

The constraints derived from this:

| constraint | how it is formed |
|---|---|
| stall | `W/S ≤ ½ρV_S²C_Lmax/β` |
| climb gradient G = sin γ | `n = cos γ`, `P_s/V = G` |
| climb rate | `P_s = V_v`, at the given airspeed or the best-rate speed on [V_S, 5V_S] |
| sustained turn | n given, `P_s = 0` |
| cruise | throttle fraction given |
| service ceiling | V_v = 100 ft/min |
| takeoff | inverts the ground-roll or total-distance model below for the required T/W (or P/W) at each W/S. Brent root-finding on log T/W. |
| landing | caps W/S |

The design point is the minimum of the upper envelope of required loading, refined with Brent
root-finding. If the stall or landing W/S cap binds first, the design point is at the cap.
`feasibility_report` gives the margin of each requirement id at the chosen point.

### Point performance, envelope, glide
Steady level flight solves `T_avail(V,h) = D(V,h)` with Brent root-finding. The envelope returns,
per altitude:
- V_stall, V_min, V_max;
- V_y and the maximum rate of climb (maximum of `(T−D)V/W`);
- V_x and the maximum climb gradient;
- V_min-power and V_max-L/D.

The ceilings are absolute (`RC_max = 0`) and service (`RC_max = 0.508 m/s`), found by Brent
root-finding with xtol 0.1 m and a 20 km search limit. Glide results are the best glide ratio
`(L/D)max` and the minimum sink rate `V C_D/C_L` at `C_L = √(3C_D0/K)`.

### Range and endurance (Breguet) and missions
Closed forms are derived by integrating `dW/dt = −ṁ g` with the stated assumption held constant. BSFC is in kg/J and TSFC in kg/(N·s), so `g·BSFC` and `g·TSFC` are weight-based; W = m g:

| case | formula | held constant |
|---|---|---|
| propeller range | `R = (η_p/(g·BSFC)) (L/D) ln(m0/m1)` | C_L |
| jet range, cruise-climb | `R = (V/(g·TSFC)) (L/D) ln(m0/m1)` | — |
| jet range at constant altitude | `R = (2/(g·TSFC)) √(2/(ρS)) (√C_L/C_D)(√W0 − √W1)` (`jet_range_constant_altitude_cl`) | C_L |
| propeller endurance | `E = (η_p/(g·BSFC)) (C_L^{3/2}/C_D) √(2ρS) (W1^{−1/2} − W0^{−1/2})` | C_L |
| jet endurance | `E = (1/(g·TSFC))(L/D) ln(m0/m1)` | — |
| electric | Hepperle (above) | — |

`fly_mission` does not use the closed forms. It integrates each segment numerically with
DOP853 at rtol 1e-10 (adjustable):
- segment types: takeoff roll, climb, cruise (constant speed or constant C_L), loiter,
  descent, landing;
- outputs per segment: fuel or energy, time and distance;
- reserve segments are excluded from range.

`solve_cruise_distance` finds the cruise length that uses the available fuel (Brent, xtol 1 m).
`payload_range` returns corner points A, B, C and D (MTOM, fuel capacity, ferry). The node's
range `numerical_error` is `|R(rtol) − R(rtol/100)| + xtol`.

### Field lengths
The ground roll integrates `m dV/dt = T(V) − D − μ(W − L)` with `quad`: `s = ∫V/a dV` and
`t = ∫1/a dV`. Constant thrust has the closed form `s = ln(A/(A − BV²))/(2B)`, which is used as
the oracle.

Airborne segments and the braked landing roll use Torenbeek's simplified relations as
implemented in AeroSandbox 4.2.10 `field_length_analysis_torenbeek`. They were transcribed from
AeroSandbox; Torenbeek (1976) was not read.

The defaults are AeroSandbox's:
- obstacle 35 ft;
- V_obs = 1.3 V_S;
- approach 1.3 V_S;
- touchdown 1.2 V_S;
- braking 0.37 g;
- 4.5 s inertia time;
- 3° approach angle.

These defaults are engineering assumptions, **not** FAR/CS-23 field lengths: those use a 50 ft
obstacle and their own procedures, and no regulatory factors are applied.

### Mass
`mass_properties.combine` is the exact rigid-body buildup:
- `m = Σm_i`, `r_cg = Σm_i r_i/m`;
- `I = Σ[I_i + m_i(|d|²𝟙 − d dᵀ)]` about the CG, using the parallel-axis theorem;
- products of inertia are positive integrals, as in `aeroforge.model.InertiaTensor`;
- tensor off-diagonals are `−I_xy`.

`fixed_wing/mass_ga.py` contains the Raymer GA statistical component weights (*Aircraft Design*,
5th ed., §15.3.3). They were transcribed from AeroSandbox 4.2.10
`raymer_general_aviation_weights.py` (MIT). The book was not read.
- Each function is checked against the AeroSandbox function as an oracle.
- AeroSandbox defines the slug as 14.59390 kg, which makes its psf and psi about 2e-7 low. The
  test feeds AeroSandbox the same dynamic pressure, so the residual is round-off only.
- No scatter is stated in the source used, so these weights are "unquantified" estimates.
- Their validity domain is conventional metal GA aircraft.

`estimate_inertia_radii_of_gyration` gives `Ixx = m(R̄x b/2)²`, `Iyy = m(R̄y L/2)²` and
`Izz = m(R̄z (b+L)/4)²`. The class constants come from JSBSim aeromatic++ (LGPL-2.1-or-later;
the code comment says "Roskam's formulae"). The original Roskam tables were not read. Aeromatic
applies the estimate to the *empty* aircraft; see the Navion comparison in the validation report.

### Static stability
`fit_longitudinal_slopes` fits `C_L(α)` and `C_m(α)` lines to the linear part of an α-sweep
about the sweep's moment reference x_ref, with standard errors. Then:
- neutral point `x_np = x_ref − (C_mα/C_Lα) c̄`, with standard error from the delta method;
- static margin `(x_np − x_cg)/c̄`;
- `cg_envelope_check` scores each mass case against forward and aft limits and a minimum static
  margin.

The moment transfer is linear: it neglects drag and vertical offsets, and this is stated in the
output basis. If the sweep's linear-fit residual exceeds 0.01, the result is flagged
`outside_domain`.

## Graph nodes (`aeroforge.analyses.nodes.NODE_TYPES`)

| type_id | v | reads | needs | produces |
|---|---|---|---|---|
| `mass.buildup` | 2 | /mass, /propulsion/energy, /uncertainty | — | per-case mass, CG, inertia (Estimates, MC) |
| `propulsion.table` | 1 | /propulsion/engines, /geometry/rotors, /propulsion/energy | — | propulsion table (contract format) |
| `performance.drag_polar` | 2 | — | `aero_sweep` | C_D0, K, C_L,minD with standard errors |
| `sizing.constraints` | 2 | /requirements, /mass/max_takeoff_mass, reference geometry, engines, rotors | — | constraint curves, design point, feasibility per requirement id |
| `performance.envelope` | 2 | MTOM, reference geometry, propulsion | `polar` | per-altitude speeds, ceilings, glide |
| `performance.mission` | 2 | MTOM, /requirements, reference geometry, propulsion | `polar` | segment results, range/endurance, payload–range, requirement checks |
| `stability.static` | 2 | /geometry/wings/*, /geometry/reference | `aero_sweep`, `mass` | neutral point, static margin per case, CG envelope |

**`aero_sweep` contract.** The input is an α-sweep with `alpha`, `CL`, `CD`, `Cm`,
`moment_ref_x`, `reference_area` and `mac`. No graph node that wraps the aero adapters
(`aeroforge.solvers`) exists yet, so the tests use a **test-only** analytic stub
(`tests/analyses_stub_aero.py`). Bridging the graph to the solver adapters is integration work
for the graph and adapters owners.

**Propulsion modelling in nodes.** Nodes model propulsion only when every powered propeller is
identical and piston or electric. They report the assumptions they use, as warnings:
- `k_loss`;
- BSFC;
- C_Lmax, when it comes from settings.

**Node behaviour:**
- Nodes never mutate the values they read or receive (tested).
- Nodes that use random sampling declare `uses_seed`, so results are reproducible for a given
  engine seed.
- Validity flags from the engine's domain checks set `validity = outside_domain`.
- **Versioning.** The graph cache key holds `(type_id, version)` and the node class's source hash.
  Helper code outside the class is not hashed. Any change to a node's behaviour, including in the
  shared helpers it calls (`nodes/_common.py`, `accuracy.py`, method modules), must bump that
  node's `version`.

## Limitations and known gaps
- **Rotorcraft.** No blade-element momentum (BEMT) analysis: Leishman was not available to read
  in this task. Forward-flight power is induced-only. There are no rotor graph nodes yet.
- **Propulsion.** No turbofan or turboprop lapse (no verified source). Piston BSFC is constant.
  `k_loss` and FM are assumptions or user inputs.
- **Accuracy metadata.** Model-form uncertainty is "unquantified" everywhere, because no source
  read states the scatter of Raymer, the radii-of-gyration method or Gagg–Ferrar. Monte Carlo
  propagation is done only in the mass node.
- **Dynamics.** No dynamic-stability node: feat/dynamics has not landed on main.
- **Navion.** The reference data has no engine power curve, propeller map, drag polar or
  performance data, and no tail arm or fuselage geometry from which to derive aerodynamics. As a
  result, only the inertia estimate and the neutral point (from published derivatives) are
  compared; see validation/reports/analyses.md. Any Navion example that needs those inputs must
  use clearly labelled assumptions.
- **Atmosphere.** The 0–32 km stand-in is pending the `aeroforge-atmos` Python bindings.
