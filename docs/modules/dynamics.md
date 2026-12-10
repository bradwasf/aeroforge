# Module: `aeroforge-dynamics` — general rigid-body 6-DOF, trim, linearisation, simulation

Crate: `crates/aeroforge-dynamics`. Python: `aeroforge.dynamics` (bindings in
`crates/aeroforge-py/src/dynamics.rs`). Validation: `validation/reports/dynamics.md`.

Conventions are those of `docs/conventions.md` (binding): SI units with angles in radians; NED
inertial frame (flat Earth, origin at mean sea level); body FRD axes; structural frame x aft,
y right, z up for all geometry; Hamilton scalar-first body→NED quaternion; and the 13-state
rigid-body vector with actuator states appended.

## 1. Architecture (D-012)
The vehicle is a single rigid body. Its external force and moment are the **sum over a list of
force elements**. Each element implements the trait

```rust
trait ForceElement: Send + Sync + Debug {
    fn name(&self) -> &str;
    fn evaluate(&self, ctx: &EvalContext, out: &mut ElementOutput); // adds F_b, M_b about CG
}
```

`EvalContext` holds the air data (airspeed, α, β, Mach, q̄, atmosphere), the body rates, gravity in
body axes, and the effective control positions. The elements implemented so far are listed below.
To add new physics (ground contact, blade-element rotors with flapping, slung loads), implement
the trait and register it with `AircraftDynamicsModel::push_element`.

| JSON `type` | Element | Physics |
|---|---|---|
| `aero_table` | `AeroTableElement` | contract `aeroforge.aero_table/1` (docs/contracts/aero-table.md) |
| `derivatives` | `DerivativeElement` | classical linear stability derivatives |
| `propulsion_table` | `PropulsionElement` | contract `aeroforge.propulsion_table/1` |
| `rotor` | `RotorElement` | blade element + uniform-inflow momentum theory, hover/axial flight (§6) |
| `buoyancy` | `BuoyancyElement` | Archimedes buoyancy (§7) |

**Controls are generic and named.** A model declares a list of controls, for example
`elevator`, `throttle`, `omega_1` or `collective`. Each control has optional position limits, an
optional rate limit, a first-order lag τ, a default value and a trim role (`free` or `fixed`).
Elements refer to controls by name. Each control with τ > 0 adds one state after index 12, in
control order. A control with τ = 0 is ideal: its position is the saturated command and it adds
no state. A rate limit requires τ > 0.

## 2. States, frames, outputs
`x = [pN, pE, pD, u, v, w, q0, q1, q2, q3, p, q, r, act_…]`:

- `pN, pE, pD`: NED position (m). Altitude is h = −pD (geometric, above MSL).
- `u, v, w`: inertial velocity in body axes (m/s).
- `q0 … q3`: body→NED quaternion.
- `p, q, r`: body rates relative to NED (rad/s).

The air-relative velocity is `v_r = v_b − C_bn·w_ned`, with `V = |v_r|`, `α = atan2(w_r, u_r)`
and `β = atan2(v_r, √(u_r² + w_r²))`. Below `V_MIN_AERO = 1e-3 m/s`, α and β are set to 0, the
aero elements contribute nothing, and the sample is flagged `low_airspeed`. Rotors and buoyancy
remain active at zero airspeed (hover).

**The cutoff is a bounded discontinuity, kept deliberately (D3).** Every aero force and moment is
`q̄S × coefficient`, and every coefficient is bounded: α, β and Mach are clamped to the validity
box, and the nondimensional rates (including `α̇̂`) are clamped to `validity.nondim_rate_max`
(§4). The force just above the cutoff is therefore at most `½ρV_MIN²·S·max|C|`, i.e.
≤ 6.2e-7 Pa × S × max|C| at sea level (≈ 5.6e-6 N measured for the 16.2 m² academic GA model),
and it tends to 0 like V² as V decreases towards the cutoff. Below the cutoff the sample is
flagged `low_airspeed`.

The geometry transform is `r_body = D·(r_struct − r_cg)` with `D = diag(−1, 1, −1)`.

**Load factors** are `n = [f_x, f_y, −f_z]/g0`, where `f = F/m` is the specific force (the
non-gravitational force per unit mass) and g0 = 9.80665 m/s². In unaccelerated flight `n_z = cos θ`
and `n_x = sin θ`.

## 3. Equations of motion
Flat-Earth body-axis form, from Stevens, Lewis & Johnson (2016), ch. 1–2 [SLJ2016]:

```
ṗ_ned = C_nb v_b
v̇_b   = F_b/m + C_bn g_ned − ω_b × v_b
q̇     = ½ q ⊗ [0, ω_b]                       (aeroforge_core::rotation::quat_derivative)
ω̇_b   = J⁻¹ (M_b − ω_b × J ω_b)
δ̇_i   = clamp( (clamp(δ_cmd,i, min_i, max_i) − δ_i)/τ_i , ±rate_i )
```

- `C_nb` is computed from the normalised quaternion. The kinematics use the raw quaternion
  (linear in q).
- The simulator projects the quaternion back to unit norm after every step (`q ← q/|q|`). This
  is a projection onto the constraint manifold. The size of each projection is recorded in
  `Telemetry::max_quat_norm_error`.
- Mass and inertia are constant. Fuel flow is reported but not depleted.

**Implicit α̇ term.** The aero elements may depend linearly on α̇ (through `CL_α̇` and `Cm_α̇`).
Each element reports `∂F/∂α̇` and `∂M/∂α̇` separately. Assume the wind is constant along the path.
Then `v̇_r = v̇_b + ω × (C_bn w_ned)` and `α̇ = (u_r ẇ_r − w_r u̇_r)/(u_r² + w_r²)`. Because
`F = F₀ + F_α̇·α̇`, this is the scalar equation `α̇ = α̇₀ + k α̇`, with
`k = (u_r F_α̇,z − w_r F_α̇,x)/(m(u_r² + w_r²))`. It is solved exactly as `α̇ = α̇₀/(1 − k)`.
`k = −ρSc̄ CL_α̇/(4m cos β)` is independent of V (an apparent-mass ratio; verification report §2.2).

*Rate bound (D3).* The α̇ terms are linear only for `|α̇̂| ≤ nondim_rate_max` (§4), i.e.
`|α̇| ≤ L = nondim_rate_max·2V/c̄` (the smallest L over the elements with α̇ terms, which is
conservative when several elements have them). Beyond L the terms are evaluated at ±L, so the
equation is `α̇ = α̇₀ + k·clamp(α̇, −L, L)`. For `1 − k > 0` the map `α̇ − k·clamp(α̇, −L, L)` is
strictly increasing (slope 1 − k inside, 1 outside), so the root is unique:

- `α̇ = α̇₀/(1 − k)` if `|α̇₀/(1 − k)| ≤ L`;
- otherwise `α̇ = α̇₀ + k·s·L`, `s = sign(α̇₀/(1 − k))`, flagged `nondim_rate_clamped`.

*Why the limit matters.* As V → 0 gravity turns the air-velocity vector, so α̇ ≈ g/V. The
unclamped α̇ force `¼ρVSc̄·CL_α̇·α̇` then tends to the V-independent `ρSc̄·CL_α̇·g/4` (73 N, 0.7 %
of weight, for the GA model) and dropped to 0 at the cutoff (defect D3). With the bound it is at
most `q̄S·|CL_α̇|·nondim_rate_max`, which vanishes like V². That is the right limit for this
term: `CL_α̇` is a quasi-steady derivative (mostly the lag of the wing downwash at the tail),
valid for small `α̇̂`; it is not a model of the genuine added-mass force of a body accelerating
in still air, which this crate does not model.

If `|1 − k| < 1e-6`, or `k > 1` with the bound active (no unique root), the α̇ terms are dropped
and the sample is flagged `alpha_dot_singular`. The same flag marks near-pure sideslip
(`u_r² + w_r² ≤ V_MIN_AERO²` with `V ≥ V_MIN_AERO`), where α and α̇ are undefined (O7). The
`alpha_dot` channel always reports the kinematic α̇.

**Inertia** ([SLJ2016] ch. 1). Products of inertia use the positive convention
`Ixz = ∫xz dm`, so `J = [[Ixx, −Ixy, −Ixz], [−Ixy, Iyy, −Iyz], [−Ixz, −Iyz, Izz]]`, taken about
the CG in body axes. Validation requires a positive-definite J whose principal moments satisfy
the triangle inequality. Helpers:

- parallel axis: `J_p = J_cg + m(|d|²I − d dᵀ)`;
- `MassProperties::combine` for building a body from mass items.

## 4. Aerodynamic elements
**Coefficient build-up** (aero-table contract):
`C = C_base(α, β, M) + Σ ΔC_δ(α, M, δ) + Σ C_rate(α, M)·(p̂, q̂, r̂, α̇̂)`, with
`p̂ = pb/2V`, `q̂ = qc̄/2V`, `r̂ = rb/2V` and `α̇̂ = α̇c̄/2V`. Axis orders are those of the contract's
function signatures: base (α, β, M), controls (α, M, δ), damping (α, M). Storage is row-major
with the last axis fastest.

**Interpolation** (`interp.rs`) is multilinear on rectilinear grids. The weights are computed
once per grid and shared by all six coefficient arrays, and the evaluation does no allocation.
It is exact for functions that are affine in each coordinate. Points outside an axis are clamped
to the end value and flagged; nothing is extrapolated. An axis of length 1 means "constant along
that axis".

`aeroforge_core::interp::GridInterp` exists, but it interpolates one array per call and returns a
`Result`. The local version shares the weights across arrays, which matters in the hot loop.

**Validity.** α, β and Mach are clamped to the element's `validity` box for coefficient lookup,
and the sample is flagged. The force transform always uses the true α.

The nondimensional rates `p̂, q̂, r̂, α̇̂` are clamped the same way to `±validity.nondim_rate_max`
(optional field, default 0.5) for the rate terms, flagged `nondim_rate_clamped` (D3). The
default is an engineering choice, not a sourced value: `p̂` is the tangent of the wing-tip helix
angle, i.e. the rate-induced incidence change at the tip, and `q̂`, `α̇̂` scale the incidence
change at the tail (by `2l_t/c̄`). At 0.5 the tip incidence change is 27°, beyond the linear-lift
range any linear rate derivative assumes. Set it from the data source when the rate range of the
data is known (e.g. a forced-oscillation test). A very large value reproduces the unclamped
linear model.

**Forces.** CL and CD are in stability axes and CY is along body y. Stability → body
(`C_bs = R_y(−α)`, [SLJ2016] ch. 2):
`X = q̄S(−CD cos α + CL sin α)`, `Y = q̄S CY`, `Z = q̄S(−CD sin α − CL cos α)`.

Drag is taken along the stability x axis, not the wind x axis. At non-zero β this differs from a
wind-axis drag by O(β) cross-coupling. The contract defines CL and CD as stability/wind-frame
quantities without distinguishing the two, so this choice is documented here.

**Moments.** `L = q̄Sb Cl`, `M = q̄Sc̄ Cm`, `N = q̄Sb Cn` about the moment reference point (MRP).
They are transferred to the CG with `M_cg = M_mrp + r_mrp × F`, where `r_mrp` is the body-axis
vector from the CG to the MRP.

**Derivative model** (for textbook and reference aircraft):

```
CL_s = CL0 + CL_α α + Σ CL_δ δ
CL   = CL_s + CL_q q̂ + CL_α̇ α̇̂
CD   = CD0 + CD_α α + k CL_s² + Σ CD_δ δ
CY   = CY_β β + CY_p p̂ + CY_r r̂ + Σ CY_δ δ
Cl   = Cl_β β + Cl_p p̂ + Cl_r r̂ + Σ Cl_δ δ
Cm   = Cm0 + Cm_α α + Cm_q q̂ + Cm_α̇ α̇̂ + Σ Cm_δ δ
Cn   = Cn_β β + Cn_p p̂ + Cn_r r̂ + Σ Cn_δ δ
```

There is no Mach dependence; Mach outside the validity box is flagged. The control derivatives
are keyed by model control name.

## 5. Propulsion table
For each engine: `T(δt, V, h)` along the unit `thrust_axis_struct` (converted to body axes by D),
applied at `position_struct`. The resulting moment is `r × F + Q·u_b`. The torque Q is the
reaction about the thrust axis; positive means a moment on the airframe along +axis. Fuel flow
and power draw are reported. Queries are clamped and flagged `propulsion_clamped`. Throttle
mapping: `throttle_controls` maps engine id → control name (default `throttle`).

## 6. Rotor element (BEMT, hover and axial flight)
**Geometry and parameters.** Hub position; unit thrust axis `u`; rotation sense s = ±1
(right-handed spin vector +Ω·u); R, number of blades N, chord c; solidity σ = Nc/(πR); lift
slope a; linear twist θ_tw; profile drag cd0; induced-power factor κ. Collective θ0 and rotor
speed Ω are each a fixed value or a named control (for example rpm control for multirotors,
collective for helicopters).

**Derivation**, following the classical hover/axial combined blade-element momentum theory
[LEISHMAN2006] (ch. 2–3; not opened, every relation re-derived here):

- Blade element, uniform inflow, rectangular blade with θ(r) = θ0 + r θ_tw:
  `C_T = (σa/2)(θe − λ/2)`, `θe = θ0/3 + θ_tw/4`, with `λ = λ_c + λ_i`, `λ_c = V_c/ΩR`,
  `λ_i = v_i/ΩR`.
- `T = C_T ρA(ΩR)²`, `v_i = λ_iΩR`, `P = T(V_c + κ v_i) + ρA(ΩR)³σ cd0/8`, `Q = P/Ω`.
- The airframe receives force `T u_b` at the hub, the reaction torque `−s Q u_b`, and the
  gyroscopic moment `−ω_b × (I_p Ω s u_b)` (rotor speed treated as quasi-constant).
- `V_c` is the axial component of the hub's air-relative velocity `v_r + ω × r_hub`. The edgewise
  component gives μ.

**Axial inflow law (D1).** Write `v_h = √(T/(2ρA))` for the **same** thrust (`λ_h = √(C_T/2)`),
`x = V_c/v_h`, and `G(x) = (V_c + v_i)/v_h`, the total flow through the disk. Axial momentum
theory [JOHNSON2004] distinguishes the flow states by the signs of `V_c`,
`V_c + v_i` (disk) and `V_c + 2v_i` (far wake): normal working (`V_c > 0`), vortex ring
(`V_c < 0`, `V_c + v_i > 0`), turbulent wake (`V_c + v_i < 0 < V_c + 2v_i`) and windmill brake
(`V_c + 2v_i < 0`). Momentum theory is valid only in the normal-working and windmill-brake states.
The element uses:

| x = V_c/v_h | G(x) | Source | Flag |
|---|---|---|---|
| x ≥ 0 | `x/2 + √(x²/4 + 1)` | momentum, `T = 2ρA v_i(V_c + v_i)` | — |
| −1 ≤ x < 0 | same root | momentum root kept as the small-descent estimate; Johnson (2004) notes that for small descent rates it still gives a reasonable power estimate, and that test data support momentum theory down to about x = −1.5 | `rotor_validity` |
| −2 < x < −1 | `x(a x² − b)`, `a = √5/6 ≈ 0.373`, `b = (4√5 − 3)/6 ≈ 0.991` | Johnson (2004) p. 14, "simpler baseline model" for the vortex-ring and turbulent-wake states, axial case `V_x = 0` | `rotor_validity` |
| x ≤ −2 | `x/2 − √(x²/4 − 1)` | windmill-brake momentum, `T = −2ρA v_i(V_c + v_i)` with `V_c + v_i < 0` | — |

*The coefficients a and b* are the unique cubic of the form `x(a x² − b)` that matches momentum
theory at both ends: at x = −2 the windmill-brake root gives G = −1, so `−2(4a − b) = −1`; at x = −1
the normal-working root gives `G = (√5 − 1)/2`, so `b − a = (√5 − 1)/2`. Solving gives the values
above, which reproduce Johnson's printed 0.373 and 0.991 (test
`d1_baseline_curve_coefficients_and_continuity`). Johnson's full model also has a forward-speed
term `c V_x²` and a separate, more complex VRS model fitted to flight-test boundaries; neither is
implemented (this element is axial-only). **Leishman's empirical induced-velocity polynomial
(ch. 2) is not used**: its coefficients could not be checked against a source that was actually
read, so Johnson's baseline curve, whose coefficients follow from momentum theory, is used
instead.

*Existence and uniqueness.* With `λ = λ_h G(λ_c/λ_h)` the BET gives the scalar equation
`R(λ_h) = 2λ_h² − (σa/2)(θe − λ_h G(λ_c/λ_h)/2) = 0`. On every branch
`d/dλ_h[λ_h G(λ_c/λ_h)] = G(x) − xG'(x) > 0`: it equals `1/√(x²/4 + 1)` (normal working),
`−2ax³ > 0` for x < 0 (cubic), and `1/√(x²/4 − 1)` (windmill brake). G is continuous (the branch
values agree at x = −1 and x = −2), so R is continuous and strictly increasing in λ_h, with
`R(0+) = −(σa/2)(θe − λ_c/2) < 0` in descent and `R → +∞`. There is exactly one solution.

*Solution.* Each branch has a closed form:

- normal working (x ≥ −1): `λ² + (σa/8 − λ_c)λ − (σa/4)θe = 0`, positive root (evaluated as
  `2c/(b + √(b² + 4c))` when `b = σa/8 − λ_c > 0`);
- cubic (−2 < x < −1): with `x² = 2λ_c²/C_T`, `λ = λ_c(a x² − b)` and the BET give
  `C_T² − (σa/2)(θe + bλ_c/2) C_T + (σa/2) a λ_c³ = 0`, whose single positive root (λ_c³ < 0) is
  taken;
- windmill brake (x ≤ −2): `λ² − (λ_c + σa/8)λ + (σa/4)θe = 0`, root with `λ ≤ λ_c/2` (i.e.
  `V_c + 2v_i ≤ 0`).

The branch whose solution has its x in its own range is accepted (tolerance 1e-9 on x). A
bisection on λ_h of R is the fallback for rounding at a boundary; a unit test checks that it
agrees with the closed forms over a sweep covering all descent branches.

*Monotone thrust.* G is strictly increasing in x on every branch (`G' > 0`), so at fixed λ_h a
faster descent lowers λ and R; the root λ_h, and hence the thrust, rises monotonically with
descent rate at fixed collective and rotor speed (checked in a test).

*Which v_h.* The inflow curves are functions of `V_c/v_h` with `v_h` of the actual thrust; that
is how momentum theory and Johnson's model normalise, and using any other v_h would make the
momentum relation `T = ±2ρA v_i(V_c + v_i)` false. The element therefore solves with `v_h` of
the self-consistent thrust. The old defect was that this v_h came from the thrust of the wrong
(normal-working) root, which is inflated in fast descent. For the low-confidence flag the
element also tests `V_c/v_h,hover`, with `v_h,hover` the hover induced velocity at the same ρ, Ω
and collective (reported as `RotorState::v_hover`). Because thrust rises with descent rate,
`|V_c/v_h(T)| ≤ |V_c/v_h,hover|`, so the hover-based test never flags more than the thrust-based
one; it is kept as an explicit guard.

**Outputs.** `RotorState` reports `regime` (`NormalWorking`, `VortexRingMomentum`,
`TurbulentWakeEmpirical`, `WindmillBrake`, `NoThrust`), `descent_ratio` x, `v_hover`, and
`alpha_75 = θ0 + 0.75θ_tw − λ/0.75`, the small-angle blade-section angle of attack at 0.75 R.

**Verification:**

- With κ = 1 and cd0 = 0 in hover, `P = T v_i = T^{3/2}/√(2ρA)` must hold.
- In climb, `v_i = −V_c/2 + √(V_c²/4 + v_h²)` must hold.
- In descent, each sample satisfies the BET, the inflow law `λ = λ_h G(x)`, and in the
  momentum branches the momentum relation, to 1e-12; the thrust is continuous across x = −1 and
  x = −2 (analytic boundary points); the windmill-brake flow is upward at the disk and in the
  far wake.

All are tested (`tests/rotor.rs`, `tests/verification_fixes.rs`, `verify_elements.rs`).

**Validity** (flag `rotor_validity`; the element is still evaluated):

- descent with `−2 ≤ V_c/v_h < 0` (vortex-ring and turbulent-wake states), tested with v_h of
  the solved thrust and with v_h,hover. The model there is an empirical or extrapolated
  estimate: low confidence, D-015 model-form uncertainty not quantified. Real rotors in this
  range also show unsteady thrust and power fluctuations, which a mean-inflow model cannot
  represent;
- edgewise advance ratio μ > `mu_max` (default 0.1). Forward-flight inflow, H-force, flapping
  and inflow skew are **not** modelled;
- non-positive effective pitch, in which case thrust is set to 0.

**Not flagged, documented:** the blade-element theory is linear and small-angle (no stall,
|λ| ≪ 1). In fast windmill-brake descent at positive collective the inflow angle and the blade
angle of attack become large (`alpha_75` reports it), and real blades stall; the computed thrust
then keeps rising with descent rate. The rotor spec carries no stall data, so this is reported
rather than flagged.

Rotor speed dynamics (motor/engine) are not modelled beyond the control's first-order lag.

## 7. Buoyancy element
`F_ned = −ρ(h)·Vol·g_ned`, applied at the centre of buoyancy, so `M = r_cb × F`. Added (apparent)
mass and hull aerodynamics are **not** modelled. Both are significant for airships, so this
element is a first step for lighter-than-air vehicles.

## 8. Trim and linearisation
### 8.1 Trim (`trim.rs`)
**Specification.** Airspeed V ≥ 0, altitude, air-relative flight-path angle γ, air track χ, and a
turn condition: none, bank φ, or rate ψ̇.

**Unknowns.**

- free controls: by default those with `trim = free`, unless the spec fixes them;
- θ and φ;
- ψ_rel = ψ − χ, if V > 0;
- ψ̇, for a bank-specified turn.

**Residuals.**

- `[u̇, v̇, ẇ]/g0` and `[ṗ, q̇, ṙ]`;
- for V > 0 in straight flight: φ (wings level) or β (zero sideslip);
- for V > 0 in a turn: the coordination residual `f_y/g0`, plus `φ − φ_spec` when the bank is
  specified.

**State construction.**

- `v_ned = V[cosγ cosχ, cosγ sinχ, −sinγ] + wind`;
- `q = q(φ, θ, χ + ψ_rel)`;
- `ω = ψ̇[−sinθ, sinφ cosθ, cosφ cosθ]`;
- actuator states equal the trimmed controls.

**Coordination.** Coordination is defined as zero body lateral specific force ("ball centred").
In a steady level turn the specific force is perpendicular to v. With `f_y = 0` it then lies
along −z_wind, so `n = 1/cos μ` and `ψ̇ = g tan μ/V` hold exactly for the velocity-axis bank μ.
For the Euler roll angle φ the same relations hold only approximately, with a deviation of
O(α²/2 + |αβ|).

**Solver.**

- Square systems use `aeroforge_core::roots::newton_system`, a damped Newton method with an LM
  fallback.
- Non-square systems use a local Levenberg–Marquardt least-squares solver; the core solver is
  square-only. This case arises, for example, with more rotor speeds than equations; the result
  is then flagged `underdetermined`.
- The local LM is also the fallback when the core solver fails, because it returns its last
  iterate. The flags at that iterate explain infeasible conditions, such as `propulsion_clamped`.

**Seeds (O3).** The solvers are local. If the solve fails from the requested α seed
(`initial_alpha`, default 0.05 rad), it is repeated from the fallback seeds
`[0.05, 0, 0.1, −0.05, 0.2]` rad (duplicates skipped). The result reports `initial_alpha_used`,
`seed_attempts` and a warning. A fallback seed may converge to a different equilibrium than the
requested seed would have; the warning says to check it. If every seed fails, the error lists the
seeds and the flags at the first attempt's last iterate, and states that both infeasibility
(clamped tables, validity limits) and poor initial control guesses can cause the failure.

**Spec handling (D4).** Fixed values always win. A control listed in `free_controls` and also
fixed in `fixed_controls` is an error. An `initial_controls` guess for a control that is not
free is ignored and reported in `TrimResult::warnings`; it never changes the value at which the
control is held. (Ignoring rather than rejecting keeps a spec valid when a control is switched
between free and fixed without editing its guess.)

**Saturation.** Controls are not clamped during the solve. A free control outside its position
limits is listed in `saturated`, and the trim returns an error unless `allow_saturation` is set.

**Error estimate (D-015).** The trim also reports `unknown_error_estimate = |J⁺ r|`,
`unknown_tolerance_sensitivity = tol·‖row_i(J⁺)‖`, and `cond(J)`, computed from the SVD of the
central-difference Jacobian at the solution.

**Presets.** `straight_level`, `climb`, `turn_bank`, `turn_rate`, `hover`.

### 8.2 Linearisation (`linear.rs`)
**Quaternion → Euler reduction.** The 13-state quaternion model carries a redundant attitude
coordinate because of the unit-norm constraint. Linearising it directly would give a
non-minimal realisation with a spurious eigenvalue. We therefore linearise the 12-state
representation `[pN, pE, pD, (u,v,w)|(V,α,β), φ, θ, ψ, p, q, r]`, optionally followed by the
lagged actuator states:

1. Map a perturbed x_e to the full state with `q = q(φ, θ, ψ)`, which is exactly unit.
2. Evaluate the full nonlinear right-hand side.
3. Map the result back with the 3-2-1 kinematics
   `φ̇ = p + tanθ(q sinφ + r cosφ)`, `θ̇ = q cosφ − r sinφ`, `ψ̇ = (q sinφ + r cosφ)/cosθ`.

This is singular at θ = ±90°, where an error is returned.

**Wind-axis form.** Uses `V̇ = v_r·v̇_r/V`, `α̇` as in §3, and `β̇ = (V v̇_r,y − v_r,y V̇)/(V² cos β)`.

**Jacobians.** Central differences with step `h_j = ε_rel·max(|x_j|, 1)`. The default
ε_rel = ε^{1/3} follows the core numdiff rationale (docs/modules/core.md §7). Inputs are control
positions (actuators bypassed), or commands when `include_actuators` is set.

**Outputs.** `[V, α, β, φ, θ, ψ, p, q, r, h, γ, nx, ny, nz]`.

**Step study (D-015, on by default).** A and B are recomputed with steps ×10 and ÷10. The
maximum absolute and relative deviation of A and B, and of the eigenvalues, is reported as
`step_study`.

**Decoupled models.**

- Longitudinal `[u, w, q, θ]`, or `[V, α, q, θ]` in wind form.
- Lateral-directional `[v, p, r, φ]`, or `[β, p, r, φ]`.

Both are sub-matrices of the 12-state A, so the coupling terms are dropped.

**Mode characteristics.** For λ = σ ± jω: `ωn = |λ|`, `ζ = −σ/ωn`, `τ = −1/σ`, period `2π/ω`, and
`t½ = ln2/(−σ)` (or the time to double when σ > 0).

**Labelling heuristics** (documented; they apply to conventional fixed-wing aircraft):

- *Longitudinal 4×4.*
  - Two oscillatory pairs: the higher-ωn pair is the short period, the lower the phugoid.
  - One pair plus two real roots: the pair is the phugoid if its ωn is below the smaller real
    |λ| (short period split into two real roots); otherwise it is the short period.
  - Four real roots: the two largest |λ| are the short period, the two smallest the phugoid.
- *Lateral 4×4.*
  - Oscillatory pair: Dutch roll.
  - Largest real |λ|: roll subsidence. Smallest real |λ|: spiral.
  - A second pair is labelled `roll_spiral_coupled`.
- *Full 12×12.* Each eigenvalue is matched to the nearest decoupled eigenvalue (relative
  distance ≤ 5%). If |λ| < 1e-7 it is `neutral`; otherwise it is `unlabelled`.

### 8.3 Reduced-order phugoid used in validation
Start from the linear longitudinal equations (Mu = 0, Zq and Zẇ neglected):

```
u̇ = Xu u + Xw w − gθ
ẇ = Zu u + Zw w + u0 q
q̇ = Mw w + Mq q (+ Mẇ ẇ)
θ̇ = q
```

Assume the short period is quasi-steady (`ẇ = q̇ = 0`, with `q = θ̇` kept):

- `q̇ = 0` gives `w = −Mq q/Mw`.
- `ẇ = 0` gives `q = θ̇ = −Zu Mw u/(u0 Mw − Zw Mq)`.
- Differentiating the u̇ equation (`ü = Xu u̇ + Xw ẇ − g θ̇`, with `ẇ = 0`) then gives
  `ü − Xu u̇ − g Zu Mw/(u0 Mw − Zw Mq)·u = 0`. (An earlier version printed `+` here; the final
  formula below was already correct — verification report O6.)

Hence `ωn² = (−g Zu/u0)·Mα/(Mα − Zα Mq/u0)`, with `Mw = Mα/u0` and `Zw = Zα/u0`. This is
Lanchester's `2g²/u0²` (for `Zu = −2g/u0`) multiplied by a pitch-stiffness factor.

### 8.4 Textbook short-period and Lanchester phugoid formulas
These are as given in [NELSON1998] ch. 4 and are used for the approximation check only:

- `ωn,sp² = ZαMq/u0 − Mα` and `2ζωn,sp = −(Mq + Mα̇ + Zα/u0)`;
- `ωn,ph = √2 g/u0` and `ζph = CD/(√2 CL)`.

## 9. Simulation (`sim.rs`)
**Scenario** (`aeroforge.dynamics_scenario/1`):

- `initial`: one of `trim` (a TrimSpec), `state` (full vector plus base commands) or `euler`
  (position, body velocity, Euler angles, rates, base commands);
- `inputs`: lists of signals per control name, added to the base commands;
- `dt`, `duration`, `integrator`, `environment`, `output_every`, `renormalize_quaternion`,
  `stop_below_altitude`, `error_estimate`.

**Signals:** `constant`, `step`, `pulse`, `doublet` (+A for w, −A for w), `multistep3211`
(+A 3Δ, −A 2Δ, +A Δ, −A Δ), and `table` (piecewise linear, held at the ends).

**Zero-order hold.** Commands are sampled at each step start and held over the step, like a
digital flight-control computer running at rate 1/dt. The right-hand side is therefore smooth
within every step, and RK4 keeps its order through input switches. Switching times that are not
multiples of dt are quantised to the step grid.

**Integrators** come from `aeroforge-core`: Euler, Heun and RK4 (fixed step dt), and
Dormand–Prince 5(4). Dormand–Prince is restarted on every output interval, and the quaternion is
renormalised at interval ends.

**Actuators are integrated exactly (D2).** A lagged actuator obeys
`δ̇ = sat_R((u − δ)/τ)` with `u = sat(δ_cmd)` held over the step. It depends only on its own state
and the held command, so its exact solution over the step is known:

- if `|δ0 − u| ≤ Rτ`: `δ(s) = u + (δ0 − u)e^{−s/τ}`;
- otherwise it slews at `R` until `|δ − u| = Rτ` at `s_sw = (|δ0 − u| − Rτ)/R`, then
  `δ(s) = u + sign(δ0 − u)·Rτ·e^{−(s − s_sw)/τ}`.

The simulator advances the actuator states with this solution and the chosen integrator advances
the 13 rigid-body states; every integrator stage evaluates the rigid body with the exact actuator
position at the stage time. This is consistent with the zero-order hold (the input is exactly
known over the step) and leaves the rigid-body order unchanged. It removes the step-size limit of
the lag: with RK4 a lag with `dt > 2.785τ` (the real-axis stability bound of RK4) gave a spurious
limit cycle bounded by the rate limit, or divergence without one. Euler and Heun (bound 2) had
the same problem; Dopri5 stayed stable only by shrinking its step to the lag time scale. The
public `VehicleOde` (full state vector, for custom integration) still integrates the lags with
the generic method; `crate::model::actuator_exact` is available to its users.

**Fixed-step stability check.** Before a fixed-step run, the rigid-body equations are linearised
at the initial state (central differences, with the actuators on their exact solution) and the
run is refused (`InvalidInput`) if a decaying eigenvalue λ (Re λ < 0) satisfies
`|R(dt·λ)|^n > 2`, where `R` is the method's stability polynomial (`1 + z`, `1 + z + z²/2`,
`Σ_{k≤4} z^k/k!`, equal to one step of the core method on `ẏ = λy`, checked in a test) and n the
number of steps: a mode that physically decays would grow by more than a factor of 2. The
message gives the largest stable dt along that eigenvalue's ray and suggests Dopri5. The growth
threshold avoids refusing runs where FD noise puts a neutral oscillatory mode slightly into the
left half-plane. This is checked at the initial state only; stiffness that develops later in the
run is not detected (the Richardson error estimate would expose it). Dopri5 is not checked: its
step-size control keeps it stable.

**Telemetry at input switches (O4).** The sample at `t_k` reports `x(t_k)` with the commands
sampled at `t_k` — the value held over the next step — and the effective controls, forces,
moments and flags evaluated with them. At an input switch the sample therefore shows the
post-switch command and the forces it produces; the state is continuous. The first sample
follows the same rule. (Before the fix the first sample used `commands(0)` but later samples
used the command of the step just finished.)

**Telemetry** is columnar. Each channel has a name and a unit:

- `t`;
- the 13 states and `act_*`;
- `altitude, airspeed, alpha, beta, alpha_dot, mach, qbar, phi, theta, psi, gamma, ground_speed`;
- `nx, ny, nz` (g);
- `Fx, Fy, Fz` (N, total non-gravitational, body axes) and `L, M, N` (N·m, about the CG);
- `thrust, fuel_flow, power, density, quat_norm` (the norm before projection);
- `cmd_<control>` and `<control>` (effective position).

Each sample also carries flags (bits listed in `flags::ALL`).

**Error estimate (D-015).** With `error_estimate: true` the run is repeated:

- fixed-step methods: with dt/2, and the Richardson estimate `|x_dt − x_dt/2|·2^p/(2^p − 1)` is
  reported;
- Dopri5: with rtol/100 and atol/100, and the difference is reported.

In both cases the result is the maximum over output times, per state and key channel, in
`Telemetry::error_estimate`.

## 10. Environment
`StandardEnvironment` (JSON):

- `atmosphere`: `us1976` with `delta_t`, via `aeroforge_atmos::us1976_delta_t` (geometric −5 … 86 km;
  outside that range the altitude is clamped and the sample flagged), or `constant`;
- `gravity`: `constant` (g, default g0) or `inverse_square` (`aeroforge_atmos::gravity`);
- `wind`: `constant`.

Turbulence (Dryden in `aeroforge-atmos`) is a discrete-time stochastic process that needs dt and
V. It is not part of the ODE right-hand side yet, and is planned via the `Environment` trait or
the sim crate.

## 11. JSON model (`aeroforge.dynamics_model/1`)
```jsonc
{ "schema": "aeroforge.dynamics_model/1", "name": "...", "vehicle_class": "fixed_wing",
  "description": "...", "reference": {"S":…, "b":…, "cbar":…, "moment_ref_struct":[…]},
  "mass": {"mass":…, "cg_struct":[…], "inertia":{"ixx":…,"iyy":…,"izz":…,"ixz":…}},
  "controls": [{"name":"elevator","unit":"rad","min":…,"max":…,"tau":0.05,"rate_max":1.0,
                "default":0.0,"trim":"free"}, …],
  "elements": [{"type":"aero_table","table":{…contract…},"control_map":{}},
               {"type":"derivatives","derivatives":{…}},
               {"type":"propulsion_table","table":{…contract…},"throttle_controls":{}},
               {"type":"rotor", …}, {"type":"buoyancy","volume":…,"center_struct":[…]}] }
```

JSON floats round-trip exactly, because `serde_json` is built with `float_roundtrip`.

Test vehicles are in `crates/aeroforge-dynamics/tests/data/`. **Both are fictional academic
vehicles; they are labelled as such and have no source.**

- `academic_ga.json`: a light-aircraft-like derivative model with 4 lagged actuators (17 states).
- `academic_quad.json`: a plus-configuration quadrotor.

## 12. Python API (`aeroforge.dynamics`)
- `load_model` and `validate_model`;
- `trim(model, spec, environment) → TrimResult` (including `warnings`, `seed_attempts` and
  `initial_alpha_used`);
- `linearize(model, spec, options, environment, long_inputs, lat_inputs) → Linearization`, with
  `full`, `longitudinal` and `lateral` `LinearModel` (NumPy A, B, C, D, names, labelled modes,
  step study);
- `modes(A, kind)`;
- `simulate(model, scenario) → Telemetry` (a dict of NumPy channels, plus units, flags and meta);
- `flag_bits()`.

Inputs can be JSON strings, paths or dicts. Errors raise `ValueError`. The GIL is released during
trim, linearise and simulate.

## 13. Validity domain and limitations
- Flat, non-rotating Earth. No Coriolis or transport-rate terms, so the model is not suitable for
  long-range navigation or high speed. Gravity is directed along NED down.
- Rigid body with constant mass, CG and inertia. No fuel burn, no flexible modes, no slosh.
- Aero validity is whatever the table or derivative set declares. Outside it, values are clamped
  and flagged, never extrapolated.
- The derivative model has no Mach dependence and is linear in α and β. The polar and rate terms
  are as written in §4.
- Drag is along the stability x axis rather than the wind axis (O(β) difference at sideslip).
- α̇ assumes a wind that is constant along the path.
- Turning trims are steady only in still air. Climbs are exactly steady only in a uniform
  atmosphere, because density varies with altitude.
- Rotor element: hover and axial flight only (μ ≤ 0.1 flagged); no flapping, H-force, inflow skew
  or ground effect. Descent through −2 ≤ V_c/v_h < 0 uses an extrapolated momentum root or
  Johnson's empirical baseline curve and is flagged as low confidence; no stall (see §6).
- Rate derivatives are clamped at `nondim_rate_max` (default 0.5, an engineering choice).
- Fixed-step runs are refused when a decaying mode of the initial-state linearisation is outside
  the method's stability region; later stiffness is not detected.
- Buoyancy has no added mass.
- No ground contact or landing gear yet.
- Euler-based linearisation is singular at θ = ±90°.
- Mode labels are heuristics for conventional fixed-wing aircraft.
- The commanded inputs use a zero-order hold, so switching times are quantised to dt.

## 14. Performance
`cargo bench -p aeroforge-dynamics --bench sim_throughput` runs a 17-state model with RK4 at
dt = 0.01 s. The measured numbers are in `validation/reports/dynamics.md` §9.
