# Module: `aeroforge.analyses` — sizing, mass, propulsion, performance, static stability

Conceptual-design analyses organised by vehicle class (`meta.vehicle_class`: active scope is
fixed-wing airplanes and quadcopters; see `docs/modules/model.md`). Each family exists as
plain functions plus a node wrapper for `aeroforge.graph`. Every output
also carries numerical and model-form accuracy metadata.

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
  multirotor/         quadcopter hover/endurance/forward flight/allocation, Crazyflie 2.0 reference,
                      6-DOF model (docs/modules/multirotor.md)
  nodes/              graph node types (NODE_TYPES)
```

All quantities are SI. Positions use the structural frame (x aft, y right, z up;
docs/conventions.md). The analyses never read or write the aileron sign, so the Navion
source's opposite aileron convention does not enter here.

## Accuracy metadata

`accuracy.estimate(unit, value, …)` returns an `Estimate_<unit>` pydantic model. Every numeric
field declares its unit, so the graph's unit check covers it.

| field | meaning |
|---|---|
| `value` | SI value |
| `numerical_error`, `numerical_error_method` | estimated absolute numerical error and how it was obtained. Methods used: a three-level tolerance study (mission), a perturbation study (sizing design point), root-finder and minimiser bracket bounds, regression standard error by the delta method, and floating-point rounding bounds (mass, CG, inertia). `None` when the error cannot be computed, or when the value is not a converged quantity (V_max at the search bound). |
| `model_uncertainty`, `model_uncertainty_basis` | relative 1σ model-form uncertainty, filled **only** when a source or benchmark statistic states one. None exists yet, so every output has `None` and a basis starting "unquantified". Where a single published comparison exists, the basis names it (the inertia basis does); one aircraft is not a scatter statistic, so no 1σ is derived from it. |
| `validity` | `unvalidated` is the default. `outside_domain` means the engine's domain checks or the method's own checks fired. `validated` is not yet produced by any output. |
| `mc_mean`, `mc_std`, `mc_samples` | seeded Monte Carlo propagation of the model's `uncertainty` section. Only `mass.buildup` does this, because it is cheap; the other nodes would need a full re-solve per sample. |

`sample_uncertain` draws normal, uniform and triangular distributions using the canonical
model's distribution kinds. It works on copies of the read slices, so the inputs are never
mutated.

### Validity-domain checks
Nodes raise graph validity flags (`ctx.flag_domain`) for every out-of-domain input they can
detect, and those flags set `validity = outside_domain` on the estimates they concern. For the
envelope, mission, polar and sizing nodes that is every estimate of the node; the mass and
stability nodes mark per loading case, as stated in the table:

| node | checks |
|---|---|
| `performance.drag_polar` | relative RMS fit residual ≤ `max_relative_rms` (default 2 %); stated Mach / Reynolds ranges must contain the sweep's own condition (warning) |
| `performance.envelope` | at every reported speed of every row (V_min, V_max, V_y, V_x, V_min-power, V_max-L/D) and at V_y of each ceiling altitude: C_L inside the polar fit range [fit min, fit max], C_L ≤ C_Lmax, Mach and Re inside the polar's stated ranges; at V_stall, which does not use the polar, Mach and Re only. Each row lists its affected quantities in `outside_domain` (V_y also covers the maximum rate of climb, V_x the maximum climb gradient), and `ceilings_outside_domain` lists the affected ceilings. `T_avail/D ≤ 1` at `v_upper` (otherwise V_max is the search bound, a lower bound). The upstream polar's status (below) |
| `performance.mission` | at both ends of every air segment of the flown mission and of each payload–range corner: C_L inside the polar fit range, C_L ≤ C_Lmax, Mach and Re inside the polar's stated ranges; the takeoff ground-roll C_L inside the fit range. The upstream polar's status (below) |
| `sizing.constraints` | design point on the edge of the W/S search grid with the required loading still falling towards it (the optimum lies outside the searched range) |
| `stability.static` | linear-fit residual ≤ `max_linear_residual` (default 0.01): neutral point and every static margin. A sweep from a solver that analyses each lifting surface in isolation (`asb.aerobuildup`) on a model with a horizontal tail, V-tail or canard (flag `wing_tail_downwash`; no dε/dα, so the neutral point lies aft, issue #174): neutral point and every static margin. A sweep from a solver that models lifting surfaces only (`avl`, `asb.vlm`) on a model with bodies: flag `bodies_not_modelled` and a warning (a fuselage's C_m,α is usually destabilising, so the neutral point tends to lie aft; not quantified, so the estimates keep their validity). The sweep's own solver warnings (`solver_warnings`, e.g. an unconverged lattice) are repeated as warnings. An upstream mass case that is `outside_domain` (flag `upstream:mass/<case>`): that case's static margin |
| `mass.buildup` | case mass ≤ MTOM: that case's mass, CG and inertia estimates (other cases are unaffected) |
| `propulsion.table` | none beyond the atmosphere's altitude domain, which raises an error |

**Envelope: flagged, not constrained.** V_y, V_x, V_min-power, V_max-L/D and the
ceilings are optima over `[V_stall, v_upper]` with the polar as fitted. When an optimum falls
at a C_L beyond the fit range (typically V_x, V_min-power and V_min when C_Lmax exceeds the
fit maximum), the node still reports the unconstrained optimum of the extrapolated polar and
flags it. It does not substitute a constrained optimum on the fit range, because that value
would look in-domain but would not be the aircraft's V_x. To remove the flags, fit the polar
over a C_L range that covers C_Lmax.

**Upstream propagation.** A node that consumes another node's output inherits
its status. If any estimate in the input is `outside_domain`, the consumer raises the flag
`upstream:<input>`, and its estimates computed from that input become `outside_domain`.
`nodes._common.inherit_upstream_validity` implements this for the `polar` input of the
envelope and mission nodes. The stability node does the same per mass case. The graph engine
itself does not propagate validity.

All checks use `nodes._common.flag_range`, which ignores excursions within `DOMAIN_RTOL = 16ε`
(≈ 3.6e-15) of a bound. A value derived from the bound by a short chain of floating-point
operations, such as C_L at V_stall computed from C_Lmax (about a dozen rounded operations,
with the square of a rounded square root doubling the error, ≈ 8ε), would otherwise exceed it
by rounding alone. The flag records the unslackened bound.

**Mach and Reynolds number.** The `aero_sweep` contract has optional `mach` and `reynolds`
(based on `mac`) fields. The polar node's `mach_range` and `reynolds_range` settings state the
polar's validity domain. These are the user's or the upstream solver's statement; no default
range is invented. When a range is not stated, the consuming nodes warn that it was not
checked. Reynolds numbers use Sutherland's law `μ = βT^{3/2}/(T + S)` with β = 1.458e-6
kg/(m·s·K^½) and S = 110.4 K (`_atmosphere.dynamic_viscosity`). The constants are taken from
AeroSandbox 4.2.10.

## Methods and derivations

### Atmosphere (stand-in)
The stand-in uses the US Standard Atmosphere 1976 layers from 0 to 32 km geopotential:
- gradient and isothermal hydrostatic layers;
- geometric altitude converted with r0 = 6 356 766 m.

For off-standard days, pressure follows the standard profile, the temperature is offset by
ΔISA, and density comes from the ideal-gas law. The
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
- axial climb: `v_i/v_h = −V_c/2v_h + √((V_c/2v_h)² + 1)`, shaft power
  `P = T(V_c + v_i) + T v_h (1/FM − 1)`. FM is defined in hover only, so `P_0 = T v_h(1/FM − 1)`
  is the hover profile and non-ideal power. Following Leishman, *Principles of Helicopter
  Aerodynamics*, ch. 2–3, it is held constant in climb. The function docstring gives the
  derivation; the book was not re-read for it. Descent is rejected because of the vortex-ring state.
- edgewise flight, Glauert: `v_i = v_h²/√(V² + v_i²)`, so `v_i² = (−V² + √(V⁴ + 4v_h⁴))/2`.
  This gives **induced power only**: profile and parasite power need blade and body data that
  momentum theory does not supply.
- multirotor hover power and endurance, `t = E_usable/P_batt`.

### Piston engine
The power lapse is Gagg–Ferrar, `P = P_SL (σ − 0.117)/0.883`, clamped at zero. It is transcribed
from SUAVE (LGPL-2.1) and RCAIDE (AGPL-3.0), both of which cite Gudmundsson (2014) eq. 7-16. The
book itself was not read, so the correlation's data range is not known. It applies to
normally aspirated engines at full throttle.

Fuel flow is `ṁ = BSFC·P`. A constant BSFC is an **assumption**: it ignores mixture and
part-power effects.

**Turbofan and turboprop lapse are not shipped** because no suitable source was available.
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
variance via the delta method. If the relative RMS residual exceeds `max_relative_rms`
(default 2 %), the data are not parabolic, for example from separation or drag rise. That
raises a domain flag and marks C_D0 and K `outside_domain`. The fit is valid only inside the
fitted C_L range, and inside the Mach and Reynolds ranges when the settings state them;
downstream nodes check both.

### Optimal lift coefficients (symmetric polar)
These follow from setting derivatives to zero:

| condition | C_L* | equivalently |
|---|---|---|
| maximum L/D: minimise `C_D/C_L` | `C_L* = √(C_D0/K)` | induced drag = C_D0 |
| minimum power required: minimise `C_D/C_L^{3/2}` | `C_L* = √(3C_D0/K)` | `K C_L² = 3 C_D0` |
| jet range at constant altitude: maximise `√C_L/C_D` | `C_L* = √(C_D0/(3K))` | `C_D0 = 3 K C_L²` |

**Note:** the relation `C_D0 = 3 K C_L²` belongs to the jet constant-altitude range optimum. The
power minimum is at `K C_L² = 3 C_D0`.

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

The design point is the minimum of the upper envelope of required loading on the W/S grid,
refined by SciPy's bounded Brent minimiser between the neighbouring grid points. If the stall
or landing W/S cap binds first, the design point is at the cap. `feasibility_report` gives the
margin of each requirement id at the chosen point.

Numerical error of the design point (`ConstraintResult.design_point_kind`):
- W/S from the minimiser: SciPy stops when the minimum is bracketed within
  `2(√ε|W/S| + xatol/3)` (`_minimize_scalar_bounded`), about 3e-8 relative.
- W/S at a grid point: exact.
- W/S at a cap: 8ε for the closed-form stall cap; the landing cap is a Brent root on V_S with
  xtol 1e-12 m/s.
- Loading: a perturbation study. The envelope is re-evaluated at `W/S ± δ(W/S)`, and the
  largest change is taken (second order at a smooth minimum, |slope|·δ at a kink or cap). Each
  curve's own evaluation error, `CURVE_EVAL_RTOL = 2e-12` relative (takeoff Brent xtol 1e-12 on
  ln loading, quad epsrel 1e-12), is added.

If the design point lies on the edge of the W/S grid and the envelope still falls towards that
edge, the true optimum lies outside the searched range. The node raises a domain flag; widen
`wing_loading_min`/`max`.

### Point performance, envelope, glide
Steady level flight solves `T_avail(V,h) = D(V,h)` with Brent root-finding. The envelope returns,
per altitude:
- V_stall, V_min, V_max;
- V_y and the maximum rate of climb (maximum of `(T−D)V/W`);
- V_x and the maximum climb gradient;
- V_min-power and V_max-L/D.

V_max is the Brent root of `T_avail − D` above V_y (xtol 1e-10 m/s). If thrust still exceeds
drag at `v_upper`, no root exists inside the search range. The search is not extended, because
`v_upper` is the input domain limit (V_NE, aero-data Mach). V_max is then reported as
`v_upper` with `v_max_is_lower_bound = true`, a domain flag `T_avail/D ≤ 1`, `numerical_error =
None` and a method saying it is a lower bound, not a root.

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

`solve_cruise_distance` finds the cruise length that uses the available fuel by Brent's method
with root tolerance `xtol` (default 1 m); every evaluation integrates at the given `rtol`.
`payload_range` returns corner points A, B, C and D (MTOM, fuel capacity, ferry).

**Mission numerical error: a three-level tolerance study.** The node flies the mission at
(rtol, xtol) = (1e-8, 1 m), (1e-10, 1e-2 m) and (1e-12, 1e-4 m). It reports the middle level and
returns all three as `tolerance_study`. For each of range, fuel, time and energy the error is

`|x_mid − x_fine| + 2·|∂x/∂R_cruise|·(xtol_fine + 4ε R_cruise) + 64ε·max|x|`

The terms are:
- **Root term** (`max_range` only). SciPy's `brentq` stops when the bracket is
  narrower than `xtol + rtol·|R|`, with its default rtol = 4ε. Its root therefore lies within
  that distance of a sign change of the surplus function. Every study level can carry the same
  root error, which `|x_mid − x_fine|` cannot see, so it is bounded separately. `∂x/∂R_cruise` is a one-sided difference of the
  fine-level mission over `h = min(R, max(1e-3 R, 1 m))`. The factor 2 is a margin on that
  slope: its truncation error is of the order of the fuel burnt over h relative to the mass,
  below 1e-3. For range the slope is 1, so the term is 2·(1e-4 m + 4ε R). In `fixed` mode
  there is no root, and the term is 0.
- **Rounding floor.** Differences between study levels at the 1e-15 relative level
  are rounding. The floor is 64ε|x|. The
  convergence check requires `|x_mid − x_fine| ≤ max(|x_coarse − x_mid|, floor)`. If that
  fails, the node warns and reports the larger difference. The floor is also added to the
  error, so the error can never read 0.0.

The estimate is loose, because Brent's root usually lands much closer than xtol.

### Field lengths
The ground roll integrates `m dV/dt = T(V) − D − μ(W − L)` with `quad`: `s = ∫V/a dV` and
`t = ∫1/a dV`. Constant thrust has the closed form `s = ln(A/(A − BV²))/(2B)`.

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
- **One known deviation from AeroSandbox:** the vertical-tail area exponent is `S_vt^0.873`
  (Raymer eq. 15.48), not AeroSandbox's 0.876. The value 0.873 is printed in the CODE Lab
  *Aircraft Design* "Weights" page, which attributes its tail weights to Raymer eqs.
  15.47–15.48 and was read 2026-12-10, and in a CEST-2018 paper. The difference is −0.85 % at
  17 ft².
- No scatter is stated in the source used, so these weights are "unquantified" estimates.
- Their validity domain is conventional metal GA aircraft.

`estimate_inertia_radii_of_gyration` gives `Ixx = m(R̄x b/2)²`, `Iyy = m(R̄y L/2)²` and
`Izz = m(R̄z (b+L)/4)²`. The class constants come from JSBSim aeromatic++ (LGPL-2.1-or-later;
the code comment says "Roskam's formulae"). The original Roskam tables were not read. Aeromatic
applies the estimate to the *empty* aircraft. The published comparison it is quoted with is
exported as `RADII_OF_GYRATION_EVIDENCE` and quoted in the mass node's inertia basis.

`mass.buildup` reports all six inertia components per case as Estimates:
- the numerical error is a first-order rounding bound of the parallel-axis sum;
- Monte Carlo spread comes from the uncertainty section;
- the basis states that items without their own inertia are point masses, which makes the
  totals low by Σ I_own;
- item inertias are used as given, and the basis quotes the radius-of-gyration evidence above
  for items whose inertia comes from that method.

### Static stability
`fit_longitudinal_slopes` fits `C_L(α)` and `C_m(α)` lines to the linear part of an α-sweep
about the sweep's moment reference x_ref, with standard errors. Then:
- neutral point `x_np = x_ref − (C_mα/C_Lα) c̄`, with standard error from the delta method;
- static margin `(x_np − x_cg)/c̄`;
- `cg_envelope_check` scores each mass case against forward and aft limits and a minimum static
  margin.

The moment transfer is linear: it neglects drag and vertical offsets, and this is stated in the
output basis. If the sweep's linear-fit residual exceeds `max_linear_residual` (default 0.01),
the node raises a domain flag and the result is `outside_domain`.

Per-case static margins are Estimates. The numerical error is
`hypot(σ_x_np, δx_cg)/c̄`, where σ_x_np is the neutral point's regression standard error and
δx_cg the mass node's CG rounding bound. The model-form basis and validity match the neutral
point. The CG Monte Carlo spread, when sampled, is quoted in the notes as σ(SM).

## Graph nodes (`aeroforge.analyses.nodes.NODE_TYPES`)

| type_id | v | reads | needs | produces |
|---|---|---|---|---|
| `mass.buildup` | 5 | /mass, /propulsion/energy, /uncertainty | — | per-case mass, CG, inertia (Estimates, MC) |
| `propulsion.table` | 1 | /propulsion/engines, /geometry/rotors, /propulsion/energy | — | propulsion table (contract format) |
| `performance.drag_polar` | 3 | — | `aero_sweep` | C_D0, K, C_L,minD with standard errors |
| `sizing.constraints` | 3 | /requirements, /mass/max_takeoff_mass, reference geometry, engines, rotors | — | constraint curves, design point, feasibility per requirement id |
| `performance.envelope` | 4 | MTOM, reference geometry, propulsion | `polar` | per-altitude speeds, ceilings, glide |
| `performance.mission` | 4 | MTOM, /requirements, reference geometry, propulsion | `polar` | segment results, range/endurance, payload–range, requirement checks |
| `stability.static` | 7 | /geometry/wings/*, /geometry/bodies/*, /geometry/reference | `aero_sweep`, `mass` | neutral point, static margin per case, CG envelope |
| `aero.sweep` | 7 | /meta, /geometry/reference, /geometry/wings/*, /geometry/bodies/*, /airfoils/*, /operating_conditions/{condition} | — | α-sweep in the `aero_sweep` contract, from the resolved `aero_coefficients` adapter (AeroBuildup for the template's `aero`, AVL for its `aero_lattice`); `options` passed through to the adapter (AVL lattice); the adapter's warnings and flags in `solver_warnings` |
| `aero.span_load` | 4 | /meta, /geometry/reference, /geometry/wings, /geometry/bodies, /airfoils | — | positive-y strip locations and sectional lift coefficient × chord for one wing, aircraft CL and dynamic pressure at each α (`asb.vlm`) |
| `aero.derivatives` | 7 | as `aero.sweep` | `mass` | trim (α, δe) for L = W and Cm = 0 about the case CG, then body-axis stability and control derivatives at the trim from the resolved `aero_derivatives` adapter (AVL in the template), with `lattice_converged` from the adapter's discretisation study; numerical error left unquantified, because AVL's per-quantity values are indicators, not bounds (R3-3) |
| `stability.dynamic` | 2 | /geometry/wings/*/control_surfaces/* | `derivatives`, `polar`, `propulsion`, `mass` | 6-DOF trim, linearisation and modes through `aeroforge.dynamics` (Rust core) |
| `simulation.six_dof` | 1 | as `stability.dynamic` | as `stability.dynamic` | RK4 time history from the trim with one doublet input, and summaries |

**`aero_sweep` contract.** The input is an α-sweep with `alpha`, `CL`, `CD`, `Cm`,
`moment_ref_x`, `reference_area` and `mac`. `aero.sweep` produces it from the solver adapters
(`aeroforge.solvers`). The unit tests of the downstream nodes still use the **test-only**
analytic stub (`tests/analyses_stub_aero.py`), so they run without a solver.

The optional `body_cm_alpha` records the zero-incidence pitch slope contribution in rad⁻¹
when the [experimental AVL fuselage correction](avl-corrections.md) is enabled.
`stability.static` then identifies it in the uncertainty basis.

**Solver nodes (M2).** Both nodes use the selected adapter. The derivatives node
also supports an experimental [lateral buildup](navion-lateral.md).

- They build a reduced model view: reference, wings, bodies without engines, airfoils, and the
  operating condition.
- They call `aeroforge.solvers.registry.execute` with the node's deadline and cancellation.
- They forward the adapter's warnings and flags, and its domain warnings as domain flags.
- `refine_trim` on the derivative node optionally iterates the adapter Jacobian
  to satisfy both equilibrium equations to 1e−8 on the final mesh. See the
  [trim algorithm](avl-corrections.md#trim-and-reporting). It requires elevator derivatives.
- `lateral_buildup` defaults to false and requires AVL with trailing-leg forces.
  It recomputes the lattice without the fin at the same trim and replaces the
  stability-axis sideslip and yaw-rate columns. Both studies contribute to the
  convergence flag. The solver description identifies the combined result.
- Each generated template owns its editable lists, options and input bindings.
  Editing a graph cannot mutate another template through shared configuration.

`stability.dynamic` and `simulation.six_dof` contain no flight mechanics. They assemble the
`aeroforge.dynamics` derivative model:
- **Derivatives.** From `aero.derivatives`. The drag comes from the polar, mapped exactly into
  CD0, CD_α and CD_δ about the derivatives' CL₀, CL_α and CL_δ.
- **Propulsion.** The thrust table from `propulsion.table`.
- **Mass.** The mass case, CG and inertia from `mass.buildup`. The node refuses a mass case
  whose CG differs from the one the derivatives were computed about.
- **Controls.** Limits are the intersection of the deflection limits of each role's surfaces.

The α̇ derivatives are set to 0 with a warning: the lattice is quasi-steady.

**`fixed_wing` graph template.** `aeroforge.analyses.nodes.register` registers the node types,
the geometry nodes and this template, which `template="auto"` selects for
`meta.vehicle_class = fixed_wing`. Its node list, inclusion rules and fixed choices are in the
docstring of `aeroforge/analyses/nodes/templates.py`. The fixed choices include:
- C_Lmax = 1.4, an unsourced planning assumption;
- the AVL lattice;
- for a model with a horizontal tail, V-tail or canard, the static stability from an AVL α
  sweep (`aero_lattice`), which models the wing's downwash at the tail, instead of the
  AeroBuildup sweep (issue #174). Navion neutral point in the model's MAC frame: 57.4 % from
  AeroBuildup, 49.0 % from the AVL sweep, against 42.8–44.9 % published; the lattice has no
  fuselage (flag `bodies_not_modelled`), a likely contributor to the remaining gap. Without AVL
  that static stability is blocked, as the derivatives are. A tailless model keeps the
  AeroBuildup sweep and needs no AVL;
- the envelope speed bound;
- the 30 min reserve, per 14 CFR 91.151(a)(1).

**Propulsion modelling in nodes.** Nodes model propulsion only when every powered propeller is
identical and piston or electric. They report the assumptions they use, as warnings:
- `k_loss`;
- BSFC;
- C_Lmax, when it comes from settings.

**Node behaviour:**
- Nodes never mutate the values they read or receive.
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
- **Propulsion.** No turbofan or turboprop lapse (no suitable source). Piston BSFC is constant.
  `k_loss` and FM are assumptions or user inputs.
- **Accuracy metadata.** Model-form uncertainty is "unquantified" everywhere, because no source
  read states the scatter of Raymer, the radii-of-gyration method or Gagg–Ferrar. Monte Carlo propagation is done only in the mass node.
- **Domain checks.** Mach and Reynolds number are checked only against ranges the polar's
  settings state. C_L along climb and descent segments is checked at the segment ends only.
- **Dynamics.** `stability.dynamic` uses quasi-steady derivatives: Cm_α̇ = CL_α̇ = 0. It
  needs I_xy = I_yz = 0. AVL does not model bodies, so a fuselage's contribution to Cm_α, CY_β
  and the yaw derivatives is missing from the derivatives.
- **Navion.** The reference data has no engine power curve, propeller map, drag polar or
  performance data. The tail arm and fuselage geometry are scaled from Teper's Fig. X-1. The
  M2 slice model (`data/reference/navion/`, `docs/slice/navion-model.md`) labels every
  scaled or assumed input (A1–A15).
- **Atmosphere.** The 0–32 km stand-in is pending the `aeroforge-atmos` Python bindings.
