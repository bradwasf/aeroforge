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
| `aero_buildup` | `AeroBuildupElement` | contract `aeroforge.aero_buildup/1` (docs/contracts/aero-buildup.md): body-axis Σ table × factors (§4) |
| `derivatives` | `DerivativeElement` | classical linear stability derivatives |
| `propulsion_table` | `PropulsionElement` | contract `aeroforge.propulsion_table/1` |
| `rotor` | `RotorElement` | blade element + uniform-inflow momentum theory (Glauert/Johnson inflow), hover, axial and edgewise flight (§6) |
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

**Interpolation** (`interp.rs`) is multilinear on rectilinear grids: an adapter over
`aeroforge_core::interp::RectGrid` with `Clamp` extrapolation (issue #26). The cell weights are
computed once per grid and shared by all six coefficient arrays (`GridWeights::apply_many`), and
the evaluation does no allocation. It is exact for functions that are affine in each coordinate.
Points outside an axis are clamped to the end value and flagged; nothing is extrapolated. An axis
of length 1 means "constant along that axis" (it is dropped before the core grid is built, which
leaves the row-major offsets unchanged); a NaN coordinate is flagged and gives NaN. The results
are bit-identical to the former local implementation (test `tests/core_grid_port.rs`, 60 000
queries including length-1 axes, knots, out-of-range, infinite and NaN coordinates).

**Validity.** α, β and Mach are clamped to the element's `validity` box for coefficient lookup,
and the sample is flagged. The force transform always uses the true α.

**Rate terms: validated range and numerical clamp.** Two optional fields bound the
nondimensional rates `p̂, q̂, r̂, α̇̂`.

`validity.nondim_rate_validated` (default 0.25, sourced) marks the end of validated data.
Beyond it the sample is flagged `nondim_rate_unvalidated`, i.e. D-015 `unvalidated`, and the
value is used unchanged.
- Linear damping derivatives come from forced-oscillation tests. Those are run at
  `|p̂| ≤ 0.113` (transport model) and `≤ 0.238` (fighter model) [BRANDON2004, Table 2], and at
  `|p̂| ≤ 0.098`, `|r̂| ≤ 0.133` [HOE-FASER-FO].
- Brandon et al. note "large variation in the linear damping derivatives with oscillation
  amplitude and frequency, especially near stall".
- Rotary-balance data become nonlinear at higher rates at high α [DENHAM-FASER-RB].
- 0.25 lies just above the largest of these ranges. Normal manoeuvres stay below it: a
  full-aileron roll of the test aircraft reaches `|p̂| = 0.119` (re-check RC-C1), and the
  classical roll requirement is `pb/2V ≥ 0.07` [NACA-R755].
- `q̂` and `α̇̂` share the bound, because pitch forced-oscillation tests measure the q and α̇
  terms together. That is a reasoned extension, not a separately sourced value.

`validity.nondim_rate_max` (default 0.5) is the **numerical clamp**. Beyond it the rate terms
are evaluated at the bound and flagged `nondim_rate_clamped` (D3). It is an unsourced numerical
safeguard, and it is needed: without it the α̇ force tends to a V-independent value as V → 0
(D3). With it every aero force is q̄S × a bounded coefficient. 0.5 leaves the linear model
unchanged throughout the validated range. A very large value reproduces the unclamped model.

Producers should set both fields from the rate range of their own data.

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

**Tabulated build-up** (`aero_buildup.rs`, contract `aeroforge.aero_buildup/1`,
docs/contracts/aero-buildup.md). For published simulation models that cannot be written as
"base + independent increments", each body-axis coefficient is a sum of terms:
`C = Σ_k T_k(v…)·Π_j f_kj(v)`.
- Each `T_k` is a multilinear table with 1 to 3 axes.
- Each factor is affine (`offset + slope·v`) or a 1-D table.
- The variables are α, β, Mach, `p̂, q̂, r̂` and `control:<name>`.

Behaviour:
- Clamping, flags, the rate bounds and the low-airspeed cut-off are those of the aero table.
- A term whose factor product is exactly zero is skipped, so it cannot raise a clamp flag.
- Forces are `q̄S·[CX, CY, CZ]` along body axes. Moments transfer to the CG as above.
- Evaluation does no allocation.

The first user is the NASA TP 1538 F-16-class model (docs/modules/f16-reference.md). Its
Appendix B build-up has `(1 − δlef/25°)` and `δa/20°` factors and the `η(δh)` multiplier on `Cm`.
`tests/f16_tp1538.rs` reproduces the Appendix B sums at all Table III grid points: 4410 values,
worst |diff| 3.55e-15.

## 5. Propulsion table
For each engine: `T(δt, V, h)` along the unit `thrust_axis_struct` (converted to body axes by D),
applied at `position_struct`. The resulting moment is `r × F + Q·u_b`. The torque Q is the
reaction about the thrust axis; positive means a moment on the airframe along +axis. Fuel flow
and power draw are reported. Queries are clamped and flagged `propulsion_clamped`. Throttle
mapping: `throttle_controls` maps engine id → control name (default `throttle`).

## 6. Rotor element (BEMT: hover, axial and edgewise flight)
**Geometry and parameters.** Hub position; unit thrust axis `u`; rotation sense s = ±1
(right-handed spin vector +Ω·u); R, number of blades N, chord c; solidity σ = Nc/(πR); lift
slope a (symmetric section, `c_l = aα`); linear twist θ_tw; profile drag cd0; induced-power
factor κ; optional `cl_max` (stall flag, default 1.7) and `mu_max` (default 0.1). Collective θ0
and rotor speed Ω are each a fixed value or a named control (for example rpm control for
multirotors, collective for helicopters).

**Blade element** (uniform inflow, rectangular blade with θ(r) = θ0 + r θ_tw, no flapping,
no reverse-flow correction; derived here — [LEISHMAN2006] and Johnson's *Helicopter Theory* were
not opened). The section at radius r (fraction of R) and azimuth ψ sees the tangential velocity
`ΩR(r + μ sin ψ)` and the normal velocity `λΩR`. Its lift per unit span is
`½ρc a ΩR²[θ(r)(r + μ sin ψ)² − λ(r + μ sin ψ)]` (small angles). Averaging over ψ
(`⟨(r + μ sin ψ)²⟩ = r² + μ²/2`, `⟨r + μ sin ψ⟩ = r`) and integrating over r ∈ [0, 1]:

`C_T = (σa/2)(θe − λ/2)`, `θe = θ0/3·(1 + 3μ²/2) + θ_tw/4·(1 + μ²)`,

with `λ = λ_c + λ_i`, `λ_c = V_c/ΩR`, `λ_i = v_i/ΩR` and `μ = V_x/ΩR`. `V_c` is the component
of the hub's air-relative velocity `v_r + ω × r_hub` along `u`, and `V_x` its in-plane
magnitude. At μ = 0 this is the hover/axial result `θe = θ0/3 + θ_tw/4`. The verifier's test
`rc_r9` and the implementer's reference (`verify_ref::bet_ff_quadrature`, which evaluates the
same double integral by Gauss–Legendre and rectangle-rule quadrature) check the closed form.

- `T = C_T ρA(ΩR)²`, `v_i = λ_iΩR`, `P = T(V_c + κ v_i) + ρA(ΩR)³σ cd0/8`, `Q = P/Ω`.
- The airframe receives force `T u_b` at the hub, the reaction torque `−s Q u_b`, and the
  gyroscopic moment `−ω_b × (I_p Ω s u_b)` (rotor speed treated as quasi-constant).

**Inflow law ([JOHNSON2004]).** Scale the velocities by `v_h = √(T/(2ρA))` of the **same**
thrust (`λ_h = √(C_T/2)`): `x = V_c/v_h`, `y = V_x/v_h`, and `G(x, y) = (V_c + v_i)/v_h`, the
total flow through the disk. In axial flow the flow states are defined by the signs of `V_c`,
`V_c + v_i` (disk) and `V_c + 2v_i` (far wake): normal working (`V_c > 0`), vortex ring
(`V_c < 0`, `V_c + v_i > 0`), turbulent wake (`V_c + v_i < 0 < V_c + 2v_i`) and windmill brake
(`V_c + 2v_i < 0`). Momentum theory is valid only in the normal-working and windmill-brake
states (Johnson p. 3). The element uses:

| Region | G(x, y) | Source | Regime label |
|---|---|---|---|
| x ≥ 0 | momentum root, branch from x → +∞ | Glauert's forward-flight momentum theory, `v = v_h²/√(V_x² + (V_c + v)²)` (Johnson p. 3); at y = 0 `x/2 + √(x²/4 + 1)` | `NormalWorking` |
| x < 0, outside the ellipse, x > −1.5 | same branch | Johnson notes that for small descent rates the momentum solution "still gives a reasonable estimate of the power" | `VortexRingMomentum` |
| `1.5y² + (2x + 3)² < 1` | `x(a x² − b + c y²)`, `a = √5/6 ≈ 0.373`, `b = (4√5 − 3)/6 ≈ 0.991`, `c = 0.598` | Johnson p. 14, "simpler baseline model" for the vortex-ring and turbulent-wake states | `TurbulentWakeEmpirical` |
| outside the ellipse, x ≤ −1.5 | momentum root, branch from x → −∞; at y = 0 `x/2 − √(x²/4 − 1)` | windmill-brake momentum theory | `WindmillBrake` |

In axial flow (y = 0) the ellipse is `−2 < x < −1`, and the table reduces to the axial law of the
D1 fix: momentum for x ≥ −1, Johnson's cubic for −2 < x < −1 and windmill brake for x ≤ −2.

*The coefficients.* `a` and `b` are the unique cubic of the form `x(a x² − b)` that matches
axial momentum theory at both ends. At x = −2 the windmill-brake root gives G = −1, so
`−2(4a − b) = −1`. At x = −1 the normal-working root gives `G = (√5 − 1)/2`, so
`b − a = (√5 − 1)/2`. Solving gives the values above, which reproduce Johnson's printed 0.373 and
0.991 (tests `d1_baseline_curve_coefficients_and_continuity`, `rc_r1`). Johnson obtains `c` by
"matching to the forward-flight momentum theory result at V_x = 1, V_z = −1.5". Solving the
momentum equation there (one root, since y = 1 > y*) gives G = −0.66875 and c = 0.598020, which
rounds to the printed 0.598 (test `rotor_edgewise::e1`). The printed value is used.

*The momentum equation in forward flight.* With `u = G`, momentum theory reads
`x = u − 1/√(y² + u²)`. `dx/du = 1 + u/(y² + u²)^{3/2}` is positive for u ≥ 0. For u < 0 it
vanishes where `s^{2/3} − s² = y²` (`s = −u`). The left side has the maximum `2/(3√3)` at
`s = 3^{−3/4}`, so for `y ≥ y* = √(2/(3√3)) = 0.6204` x(u) is monotone and every x has one root.
For `y < y*` there are two turning points `u_lo < u_up < 0`; x(u) increases on `(−∞, u_lo]`
(windmill-brake branch) and on `[u_up, ∞)` (normal-working branch), and between them three roots
exist. The element computes the turning points by Newton's method on the concave
`g(s) = s^{2/3} − s² − y²` (monotone convergence from `s = y³/2` and from `s = 1`, where g ≤ 0),
brackets the root on the required branch, and solves it by a safeguarded Newton iteration. Both
branches exist where they are used. A scan of y ∈ (0, 0.8165) (test `e9`) shows that the right
edge of the ellipse lies at least 0.58 to the right of the upper turning point. The left edge
lies at or to the left of the lower turning point, with a margin that tends to 0 as y → 0: at
y = 0 the left edge x = −2 is the turning point itself. The implementer's reference instead finds all roots of the quartic
`v²(y² + (x + v)²) = 1` between its closed-form critical points
`v = (−3x ± √(x² − 8y²))/4` and takes the largest (right of the ellipse) or smallest (left);
the two agree to 4.3e-15 on 271 201 grid points (`rotor_edgewise::e2`).

*Continuity.* At y = 0 the law is continuous (the branch values agree at x = −1 and x = −2). For
y > 0 the baseline curve does not meet momentum theory on the ellipse; Johnson states "there are
small jumps at the transitions from this curve to momentum theory for V_x > 0". The largest jump
is |ΔG| = 0.0625, at (x, y) = (−1.94, 0.40) (test `e3`). His more complex model (Table 3: a
cubic matched to momentum theory in v and dv/dV_z at a point A and in v at a point B, with A and
B moving with V_x up to V_xC = 0.75) avoids these jumps for V_x < V_xC. It is **not**
implemented: it changes the axial law that two independent verifications checked (momentum down
to x = −1.5 instead of −1), and it would itself jump at V_x = V_xC. All jumps lie inside the
flagged vortex-ring range (−2 ≤ x < 0, y < 0.95).

*Existence and uniqueness.* With `λ = λ_h G(λ_c/λ_h, μ/λ_h)`, the BET gives the scalar equation
`R(λ_h) = 2λ_h² − (σa/2)(θe − λ/2) = 0`. On every piece `λ` is strictly increasing in `λ_h`:
- momentum (both branches): `λ − λ_c = C_T/(2√(μ² + λ²))` gives
  `dλ/dC_T = [2√(μ² + λ²)]^{−1} / (1 + C_T λ/(2(μ² + λ²)^{3/2}))`. The denominator is
  `dx/du > 0` on the branch used;
- cubic: `λ = aλ_c³/λ_h² − bλ_c + cλ_cμ²/λ_h²`, so `dλ/dλ_h = −2λ_c(aλ_c² + cμ²)/λ_h³ > 0` for
  λ_c < 0.

R is therefore strictly increasing between the jumps of the law. `R(0+) = −(σa/2)(θe − λ_c/2)`
(as λ_h → 0, y → ∞ and λ → λ_c), and R > 0 for `λ_h ≥ √((σa/4)(θe − λ_c/2))` because λ > λ_c.
In axial flow G is continuous, so the solution is unique when `θe − λ_c/2 > 0`. In axial
descent, `d/dλ_h[λ_h G] = G − xG'` equals `1/√(x²/4 + 1)`, `−2ax³ > 0` and `1/√(x²/4 − 1)` on
the three branches (re-check RC-R5: one sign change in 300 random cases). In edgewise flow a
downward jump of G can create up to three roots, or none (the bracket then closes on the jump).
The element returns the root its safeguarded regula falsi finds. When the bracket closes on a
jump, `RotorState::root_on_law_jump` is set and the sample is flagged. This happened in 26 of
7085 samples of the `e4` sweep, all inside the flagged range.

*Solution.* Axial flow (μ = 0): the closed form of each branch as before (normal working:
`λ² + (σa/8 − λ_c)λ − (σa/4)θe = 0`; cubic: `C_T² − (σa/2)(θe + bλ_c/2)C_T + (σa/2)aλ_c³ = 0`;
windmill brake: `λ² − (λ_c + σa/8)λ + (σa/4)θe = 0`, root with λ ≤ λ_c/2), with a bisection on
λ_h as the fallback, and also for θe ≤ 0. Edgewise flow (μ > 0): regula falsi (Illinois) on λ_h
in the bracket above, safeguarded by bisection, to 4ε relative width. The implementer's
reference (`verify_ref::bemt_ff`: BET by quadrature, quartic roots, bisection on C_T) agrees to
4.5e-14 in thrust over 7085 samples covering all four regimes, μ = 1e-7 … 0.4 and
λ_c = −0.5 … 0.1 (`e4`). The verifier reference RHS now calls it for edgewise hub flow, and T-RHS
and RC-E1 pass at their unchanged 1e-10 tolerance.

*Translational lift.* At fixed collective the thrust rises with edgewise speed, as the induced
inflow falls. For the 4-blade test rotor it rises from 6107 N in hover to 9983 N at μ = 0.1
(`e6`). The old axial-only model gave 21.7 % too little thrust at μ = 0.05 (finding R2).

*Monotone thrust in descent.* In axial flow G is strictly increasing in x on every branch, so
the thrust rises monotonically with descent rate at fixed collective (tested; RC-R7).

*Which v_h.* The inflow curves are functions of `V/v_h` with v_h of the actual thrust, as in
momentum theory and Johnson's model. For the low-confidence flag the element also tests against
`v_h,hover`, the hover induced velocity at the same ρ, Ω and collective (`RotorState::v_hover`).

**Thrust at θe ≤ 0 (R3).** The positive-thrust solution exists if and only if
`θe − λ_c/2 > 0`: R(0+) < 0 needs only this, not θe > 0. In descent a blade with θe ≤ 0 still
produces positive thrust, and the element returns it, so the thrust is continuous in collective
across θe = 0 (RC-R10: 2125.0 N at θe = +1e-6 and 2124.8 N at −1e-6, matching the verifier's own
solution). Where `θe − λ_c/2 ≤ 0`, the BET gives no positive thrust even without induced flow.
The thrust is then set to zero and the sample flagged. This is continuous because C_T → 0 at the
boundary. The negative-thrust state (reversed flow through the disk) is not modelled.

**Outputs.** `RotorState` reports `regime`, `descent_ratio` x, `edgewise_ratio` y, `v_hover`,
`alpha_75 = θ0 + 0.75θ_tw − λ/0.75` (the small-angle section angle of attack at 0.75 R),
`cl_mean = 6C_T/(σ(1 + 3μ²/2))`, `stall` and `root_on_law_jump`.

**Validity** (flag `rotor_validity`, i.e. D-015 `unvalidated`; the element is still evaluated):

- *Vortex-ring range:* descent with `−2 ≤ V_c/v_h < 0` at edgewise speed `V_x < 0.95 v_h`,
  tested with v_h of the solved thrust and with v_h,hover. The edgewise limit 0.95 is Johnson's
  `V_xM` (Table 4), the forward speed at which his VRS stability boundary closes; that boundary
  was built from helicopter and tiltrotor flight tests (his Fig. 2). Above it momentum theory is
  used unflagged. Inside the range the model is an empirical or extrapolated mean-inflow
  estimate. It is low confidence, and its D-015 model-form uncertainty is not quantified. It
  reproduces neither the thrust fluctuations nor the VRS instability itself: Johnson notes that
  "with the baseline model, the helicopter is stable in vortex ring state".
  - The flag is deliberately conservative (O-R3-2): it is set for descent with
    −2 ≤ x < 0 at the hub (from x = 0⁻, tested with v_h of the solved thrust and with the
    hover v_h) inside that edgewise limit, not only inside an empirical VRS boundary. A
    windmill descent with x < −2 at both scalings is not flagged by this rule (the stall rule
    usually fires there). It
    therefore also fires on the local descent at a rotor hub caused by body rates, e.g. in a
    quad rate doublet at zero climb rate (verifier R3-M1). It means "inflow from the
    descent-branch model, low confidence", not "the rotor is in vortex-ring state". No
    narrower threshold (such as Johnson's Table 4 boundary parameters V_zD = −0.2 or
    V_zN = −0.45) is applied, because that boundary was built from helicopter and tiltrotor
    flight tests and its applicability to small multirotors has not been checked here; the
    model inside −1 < x < 0 is also momentum theory, whose wake assumption fails in descent.
    Users who need the narrower distinction can read `descent_ratio` and `edgewise_ratio`.
- *Blade stall (R1):* the mean lift coefficient `c̄_l = 6C_T/(σ(1 + 3μ²/2))` or the 0.75 R
  section value `a|α_75|` above `cl_max`.
  - `c̄_l` is the uniform section c_l that gives the thrust: with `c_l` constant,
    `C_T = (σc_l/2)∫⟨(r + μ sin ψ)²⟩dr = (σc_l/6)(1 + 3μ²/2)`. In hover it is the classical
    `6C_T/σ`.
  - The default `cl_max` = 1.7 is the highest NACA 0012 C_l,max in [MCCROSKEY1987] Fig. 13
    (Re = 2·10⁵ … 2·10⁷, M < 0.25; read from the figure by the re-check verifier and by the
    implementer). It flags only loadings that no conventional section reaches. Real sections at
    rotor tip Mach numbers stall earlier, so producers should supply their own value.
  - **Low Reynolds number (O-R3-1, R4-4).** The default is a high-Re value. The implementer
    digitised Fig. 13 from a 300 dpi render of the scan (axes calibrated on the printed ticks).
    Upper / lower bounding curve: ≈ 1.0 / 0.87 at Re = 2·10⁵, ≈ 1.28 / 1.16 at 10⁶,
    1.49 / 1.35 at 2·10⁶, 1.55 / 1.41 at 2.5·10⁶, 1.63 / 1.50 at 4·10⁶, 1.66 / 1.53 at 5·10⁶,
    1.71 / 1.58 at 10⁷ (the values at and below 10⁶ are partly hidden by data symbols and are
    read to ±0.03). The flag threshold `rotor::CL_MAX_DEFAULT_MIN_RE` = **2.5·10⁶** is the Re at
    which 1.7 comes within a stated tolerance of **10 %** of the upper curve
    (1.7/1.10 = 1.545). Below it the default exceeds every curve value by more than 10 %
    (14–26 % at 2·10⁶, 33–47 % at 10⁶, 70–95 % at 2·10⁵). Small rotors run far below it (the
    academic quad: Re_75 ≈ 7.4·10⁴ in hover). `cl_max` is a per-rotor field;
    a rotor that leaves it out and runs at `Re_75 = ρ(0.75ΩR)c/μ(T) < 2.5·10⁶` (Sutherland μ,
    rotation speed only) is flagged `rotor_cl_max_default_low_re` on every such sample (a
    separate bit, not part of `rotor_validity`). What stays unflagged: between 2.5·10⁶ and
    ≈ 8·10⁶ the default still exceeds the upper curve by up to 10 % and the lower curve by up
    to ≈ 20 % (1.7/1.41 at 2.5·10⁶), so near that end the stall flag fires up to ≈ 10–20 %
    late in blade loading. The default itself is unchanged, so existing files and the
    verified 1.7 boundary keep their meaning.
  - Sourced low-Re value: `rotor::LOW_RE_CL_MAX_NACA0009` = 0.84, the measured C_l,max of the
    NACA 0009 (thin symmetric section, clean, turbulence < 0.1 %) at Re = 79 900 (0.838 rising,
    0.841 falling α; 0.852, 0.837, 0.836 at Re = 40 600, 60 900, 100 700) [SELIG1995]; data
    produced under the UIUC Low-Speed Airfoil Tests program. Its lift
    slope near zero lift (≈ 5.6–5.8 /rad, fitted by the implementer) matches the academic
    quad's 5.7. With `cl_max` = 0.84 the academic quad's stall flag switches at θ0 = 14.71°
    (test `round3_resolution::l_c`), just above its 14.3° hover collective (a·α_75 = 0.81).
    **This 0.39° margin is an artefact of the fictional quad, not a property of real
    multirotors** (verifier O-R4-1): its blades are untwisted (`twist` = 0), so under the
    model's own uniform inflow the outer ≈ 21 % of the blade is above c_l = 0.84 in hover
    (verifier R4-Q3) while the flag only sees c̄_l and the 0.75 R section; and 0.84 is the
    value of a *symmetric* section assumed for a blade whose section is unspecified (a
    cambered section with the same lift slope reaches ≈ 1.0–1.25). Real propellers are
    strongly twisted and cambered. Because the rotor is fixed-pitch in hover, α_75 does not
    depend on Ω or mass: every hover of this quad sits at a·α_75 = 0.81. The quad file is
    fictional and its geometry is left unchanged; do not quote it as "0.4° below stall".
    Thin cambered sections reach ≈ 1.0–1.25 at the same Re (SD7003, E387, same source), so
    0.84 is conservative for an unknown section; set the real section's value when known.
  - The test file `tests/data/academic_quad.json` keeps no `cl_max`: verifier tests use it as
    the "old file without the field" case. Its runs therefore carry the new flag.
  - The windmill-brake state itself is **not** flagged: Johnson p. 3 states momentum theory is
    valid there, and RC-R8b shows it can be entered with attached flow (c̄_l = 0.53).
  - Example: at V_c = −6 v_h,hover the test rotor gives 49.8 kN with c̄_l = 1.81 and is now
    flagged (RC-R8). That thrust is linear-lift extrapolation; real blades stall.
- *Edgewise flight:* μ > `mu_max` (default 0.1). The inflow and the μ² thrust terms are
  modelled. Not modelled: blade flapping (for an articulated or teetering rotor, the tilt of the
  tip-path plane changes the inflow relative to the disk and tilts the thrust), H-force,
  non-uniform (skewed) inflow, rolling and pitching hub moments, and reverse flow. The default
  0.1 is an engineering limit, not a sourced value. A rigid propeller has no flapping hinge.
- *No positive-thrust solution* (`θe − λ_c/2 ≤ 0`; thrust 0).
- *A root on a jump of the law* (`root_on_law_jump`).

**Not flagged, documented:** the blade-element theory is small-angle (|λ| ≪ 1). Very fast
descent or climb at low rotor speed violates that. Power and torque use `P = T(V_c + κv_i) + P_0`
with the hover profile power. The μ² terms of the profile power and of the induced torque, and
the H-force contribution, are not included; they are flagged above mu_max.

**Verification:**

- Hover and climb: the closed-form momentum relations hold to 1e-12 (`tests/rotor.rs`).
- Axial descent: the BET, the inflow law, the momentum relations of the momentum branches and
  continuity at x = −1 and −2 hold (`verification_fixes.rs`, `verify_elements.rs`).
- The re-check verifier's own descent solver agrees to 5e-14 (`verify_recheck_rotor.rs`).
- Edgewise flight: the implementer's independent-algorithm reference agrees to 4.5e-14, the
  forward-flight momentum identity `C_T = 2λ_i√(μ² + λ²)` holds to 1e-12 on the momentum
  branches, and the edgewise flag, stall flag and collective continuity are tested
  (`rotor_edgewise.rs`).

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
- Non-square systems use the Levenberg–Marquardt least-squares solver
  `aeroforge_core::roots::least_squares` (issue #26; formerly a local copy here, moved unchanged:
  bit-identical, test `tests/core_lsq_port.rs`). This case arises, for example, with more rotor
  speeds than equations; the result is then flagged `underdetermined`.
- It is also the fallback when the square solver fails, because a failure is a typed error that
  carries its last iterate (never reported as converged). The flags at that iterate explain
  infeasible conditions, such as `propulsion_clamped`.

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
at the initial state (forward differences, with the actuators on their exact solution) and the
run is refused (`InvalidInput`) if a decaying eigenvalue λ (Re λ < 0) satisfies
`|R(dt·λ)|^n > 2`, where `R` is the method's stability polynomial (`1 + z`, `1 + z + z²/2`,
`Σ_{k≤4} z^k/k!`, equal to one step of the core method on `ẏ = λy`, checked in a test) and n the
number of steps: a mode that physically decays would grow by more than a factor of 2. The
message gives the largest stable dt along that eigenvalue's ray and suggests Dopri5. The growth
threshold avoids refusing runs where FD noise puts a neutral oscillatory mode slightly into the
left half-plane. Dopri5 is not checked: its step-size control keeps it stable.

**Along the trajectory (R4, R3-1).** The same check runs during a fixed-step run, because the
eigenvalues change with the state. For example, roll subsidence scales with ρV and grows as
speed builds up in a dive, or when a gust raises the airspeed. Before each step the monitor
samples the quantities its Jacobian depends on and compares them with those of its last
linearisation (R4-1, R4-2, R4-3). Their relative change `r` is the sum of
- air-relative body velocity and rates, `(|Δv_r| + ℓ|Δω|) / max(|v_r|, 1 m/s)`, with
  `v_r = v_b − C_bn·w(t, p)` (airspeed, α, β, wind and gusts) and `ℓ = √(3 I_max/m)` (the
  half-length of a uniform rod with the vehicle's largest radius of gyration);
- density and speed of sound, `|Δρ|/ρ` and `|Δa|/a` (from the environment's atmosphere, so a
  custom atmosphere counts; a is the Mach axis of aero tables);
- gravity in body axes, `|Δg_b|/|g_b|` with `g_b = C_bn·g(p)` (attitude, ≈ 2.9° of pitch or
  bank per 0.05, and the magnitude if the environment's gravity varies; heading enters only
  through the wind, which is in `v_r`);
- altitude, `|Δh| / h_s`, with `h_s` the smallest altitude-breakpoint spacing of the
  propulsion tables (10 km without them, so that the 5 % cap is 500 m, over which the
  density near sea level changes by ≈ 5 %);
- the spatial wind gradient, `‖Δ(∂w/∂p)‖_F / |λ|` (forward differences of the wind field,
  1 m; it enters the Jacobian directly, so it is compared with the eigenvalue it could move);
- the largest effective-control change, `|Δu| / min(range, max(|u|, range/10))` (rotor speed
  relative to its value, a surface near neutral relative to a tenth of its travel).

The monitor re-linearises **at once, at that step's state** (there is no minimum gap, R4-2),
when `r` exceeds the change its last linearisation allows, and in any case every 64 steps.
The allowance is margin-scaled (R4-1): for each decaying mode `z = dt·λ`, under a radial
change of λ (aerodynamic eigenvalues scale roughly with airspeed, density and rotor speed),
- a mode inside the stability region allows a third of its radial distance to the boundary,
  `(s* − 1)/3` with `|R(s*·z)| = 1`;
- an amplified mode allows `ln|R| / (3·|S|)` with the radial sensitivity
  `S = d ln|R(s z)|/ds = Re(z R'(z)/R(z))`, so the true growth stays within a third of the
  held growth (first order);
- and at most 5 %. Far inside the region (e.g. the GA at dt = 0.01 s, dt·λ ≈ −0.1) the cap
  applies; near the boundary the allowance shrinks (dt·λ = −2.76 for RK4: 0.3 %).
- **Floor (R5-1, issue #40).** Both rules give 0 at `|R| = 1`, so a run at the exact boundary
  dt re-linearised on 302 of 347 steps (verifier test `r5_t1`, cost ×8–9). The allowance is
  therefore at least `η/|S|`, with `η = ln 2 / (6N)` for a run of `N` steps: a change within it
  moves `ln|R|` by at most `η` per step (first order), so the floor adds at most
  `N·η = ln 2/6` to the accumulated growth over the whole run, whatever its length. The margin
  rule bounds the per-step error by a third of the *held* growth `H` (`|T − H| ≤ H/3`, so
  `H ∈ [3T/4, 3T/2]` for the true `T`), so the accumulated exposure `X = Σ max(H, 0)` lies in
  `[3E/4 − ln 2/6, 3E/2 + ln 2/6]` for a true growth `E = Σ max(T, 0)`; since the run is
  refused at `X > ln 2`, it is not refused before `E = (5/9) ln 2 ≈ 0.385 > ln √2` and is
  refused by `E = (14/9) ln 2 ≈ 1.078 < ln 4`, inside the per-step oracle's acceptance band
  (`ln √2`, `ln 4`). (Corrected for issue #85 F3: the earlier text took the error as a third of
  the true growth and stated `(5/8) ln 2` and `(7/4) ln 2`; full derivation in the doc comment
  of `MONITOR_ABS_GROWTH` in `sim.rs`.) The comparison `r > allowed`
  is unchanged (no hysteresis), so the decision is a deterministic function of the trajectory
  and `N`. Measured (deterministic count, unit test
  `sim::monitor_tests::r5_1_no_thrashing_at_the_boundary_dt`): the trimmed stiff-roll run at the
  boundary dt now re-linearises 6 times in 347 steps, as at 0.999 × that dt (302 before). Long
  runs at the exact boundary re-linearise more often, since `η` shrinks as `1/N`. The evaluation of this
  rule against the verifier's per-step growth oracle (approach (a)), of an immediate
  re-linearisation only when the predicted |R| exceeds 1 (approach (b), which cannot see the
  4.5 % sub-threshold step of R4-M2), and of both together is in the verification report §15.

(Round 2 watched the inertial speed and the altitude only: a 12 m/s headwind step near the end
of a run returned `Ok` with p wrong by up to 1.68 rad/s, verifier test `r3_m3`. Round 3 used
fixed 5 % thresholds and an 8-step minimum gap: a sub-threshold change near the boundary, or a
gust inside the gap, went uncounted, verifier tests `r4_m2`–`r4_m4`.)

It holds `ln|R(dt·λ)|` of the worst decaying mode constant between linearisations and
accumulates it over the steps; contraction is not credited. Once the accumulated growth of a
physically decaying mode exceeds a factor 2, the run fails with `DynamicsError::Simulation`.
The message gives the time, the mode, |R| per step and the largest stable dt **for that mode
at that linearisation**. This is the initial-state criterion applied piecewise along the run.

The suggested dt is local (O-R3-3): it is exact for the reported mode at the reported state
only. On an accelerating trajectory the mode keeps moving (a re-run of the RC-A4 dive at
0.999× the hint is refused again 0.37 s later), and another decaying mode that is nearly as
amplified can need a slightly smaller step (the verifier found ≈ 0.1 %). No safety factor is
applied, because any fixed factor is either too small for a fast-changing trajectory or
needlessly costly for a steady one; the message says so and recommends Dopri5 when the
flight condition keeps changing.

**What can still go uncounted.** The monitor checks the per-step contract at its
linearisations, not at every step, and holds `ln|R|` in between. Growth is missed or
under-counted when
- a mode moves **non-radially** (e.g. a complex mode whose damping changes at fixed frequency)
  further than the radial allowance assumes; the factor 3 covers moderate deviations only;
- an eigenvalue moves **faster than the summed relative change** `r` of the watched quantities
  (the rule assumes `|Δλ|/|λ| ≲ r`, true for eigenvalues ∝ V, ρV, √ρ·V or Ω, but not near a
  table breakpoint or a flag/clamp switch where a derivative jumps);
- for **Euler and Heun**, a mode moves **sideways** (its angle changes at fixed |λ|): it can
  leave the stability region with no radial change, and the one-third rule gives no protection
  against that; only the 64-step re-check does (round-5 verifier, verification report §16);
- the Jacobian depends on something **not watched**: other time-varying environment
  parameters, custom force elements with their own time or state dependence, or position
  dependence other than wind, gravity and atmosphere. The **spatial gradients** of gravity,
  density and speed of sound are not watched either (they enter the Jacobian's position
  columns; this matters only for custom, e.g. layered, environments). These are caught only by
  the 64-step re-check; growth before it is not counted, and a run that ends before it is
  accepted;
- a disturbance is **shorter than one step** (the monitor samples at step starts).

The contract itself is linear: it bounds the numerical amplification of decaying modes, not
the integration error. **Gusty or accelerating runs** (gusts, dives, large manoeuvres) should
therefore be run with `error_estimate: true` (step-halving Richardson estimate) or with Dopri5,
whose error control covers all of the above.

Cost: one 13-column forward-difference Jacobian (14 right-hand-side evaluations) and a 13 × 13
eigenvalue problem per linearisation, plus four wind, one atmosphere and one gravity evaluation
per step for the trigger. Forward differences replace central ones (26 evaluations, round 3):
the eigenvalue error against central differences is ≤ 2.3·10⁻⁶ relative (|λ| > 10⁻³ s⁻¹) and
≤ 2.5·10⁻⁹ in |R(dt·λ)| on the GA trim, the stiff-roll dive and the quad hover, far below the
margins the rule resolves. Measured run time against the same code with the monitor disabled
(interleaved minimum-of-9 timings, host load ≈ 15, verification report §15): ×1.13–1.40 on a
trimmed 60 s GA run, ×1.36–1.54 on a GA manoeuvre, ×1.71–2.24 on a 10 s gust run, ×0.93–1.24
on a quad hover and ×1.36–1.44 with quad doublets; the stiff-roll dive near the stability
boundary (re-linearised almost every step by design) costs ×5.0–5.6 (round-5 verifier, report
§16.5, measured before the R5-1 floor; this section previously said ×3.7–4.6). Short runs
also pay the fixed cost of the initial linearisation. The eigenvalues use a bounded
Schur iteration (`Schur::try_new`, 100·13 sweeps).
nalgebra's unbounded `complex_eigenvalues` did not converge on a torque-free Jacobian met during
the rigid-body tests; if the bounded iteration fails, no check is made at that point.

Example (re-check RC-A4): a stiff-roll GA dives with RK4 at dt = 0.025 s, which is accepted at
t = 0 (dt·λ = −2.5). The run is refused at t = 3.525 s (airspeed 58.8 m/s, λ = −114.1 s⁻¹,
|R| = 1.105 per step), where the verifier's per-step oracle has accumulated a growth of
e^0.73 ≈ 2.1 (round 3: refused at 3.700 s at e^1.64; round 2: 3.925 s). Before the monitor it returned `Ok`
with p wrong by up to 4.5 rad/s. A run ending at 2.700 s is accepted and agrees with Dopri5 to
3.6e-4 rad/s (test `rates_and_stability_monitor::f5`).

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
               {"type":"aero_buildup","name":"aero","table":{…aero_buildup/1…},"control_map":{}},
               {"type":"derivatives","derivatives":{…}},
               {"type":"propulsion_table","table":{…contract…},"throttle_controls":{}},
               {"type":"rotor", …, "mu_max":0.1, "cl_max":1.7},
               {"type":"buoyancy","volume":…,"center_struct":[…]}] }
```

Optional fields added without a schema change (older files load unchanged, with the defaults):
rotor `cl_max` (default 1.7, §6) and aero `validity.nondim_rate_validated` (default 0.25, §4).
Outputs for unchanged inputs did change; that is tracked by `PHYSICS_REVISION` (§12), not by
the input schema id.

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
- `flag_bits()`;
- `PHYSICS_REVISION`, the core's physics/numerics revision (`aeroforge_dynamics::PHYSICS_REVISION`,
  currently 2). It is bumped whenever an unchanged model and input give different outputs, and
  belongs in cache keys of derived results.

Inputs can be JSON strings, paths or dicts. Errors raise `ValueError`. The GIL is released during
trim, linearise and simulate.

## 13. Validity domain and limitations
- Flat, non-rotating Earth. No Coriolis or transport-rate terms, so the model is not suitable for
  long-range navigation or high speed. Gravity is directed along NED down.
  Measured against JSBSim's rotating WGS-84 Earth (T18, case c3): a 10 s, 490 m fall at 45° N
  lands 0.17 m east (Coriolis) and 0.16 m higher than AeroForge predicts (weaker effective gravity); see §15.
- Rigid body with constant mass, CG and inertia. No fuel burn, no flexible modes, no slosh.
- Aero validity is whatever the table or derivative set declares. Outside it, values are clamped
  and flagged, never extrapolated.
- The derivative model has no Mach dependence and is linear in α and β. The polar and rate terms
  are as written in §4.
- Drag is along the stability x axis rather than the wind axis (O(β) difference at sideslip).
- α̇ assumes a wind that is constant along the path.
- Turning trims are steady only in still air. Climbs are exactly steady only in a uniform
  atmosphere, because density varies with altitude.
- Rotor element: uniform-inflow BEMT with Glauert/Johnson inflow in hover, axial and edgewise
  flight.
  - Not modelled: flapping, H-force, inflow skew, hub moments, reverse flow and ground effect.
    μ > `mu_max` (default 0.1) is flagged.
  - Descent through −2 ≤ V_c/v_h < 0 at V_x < 0.95 v_h uses a momentum root or Johnson's
    empirical baseline curve, and is flagged as low confidence. That curve jumps at its edge for
    V_x > 0 (as printed by Johnson).
  - Linear lift with no stall. Blade loadings above `cl_max` (default 1.7, a high-Reynolds
    value) are flagged. A rotor without `cl_max` that runs below a section Reynolds number of
    2.5·10⁶ is flagged `rotor_cl_max_default_low_re` (§6). There is no negative-thrust state.
  - See §6.
- Rate derivatives: rates above `nondim_rate_validated` (default 0.25, sourced) are flagged
  `nondim_rate_unvalidated`. They are clamped at `nondim_rate_max` (default 0.5, an unsourced
  numerical safeguard).
- Fixed-step runs are refused when a decaying mode of the linearisation at the initial state,
  or at the monitor's re-linearisation points along the run, is outside the method's stability
  region with an accumulated growth above a factor 2 (§9). The eigenvalues are held constant
  between re-linearisations, which happen at once when the watched quantities change by more
  than a margin-scaled allowance (≤ 5 %, smaller near the stability boundary), and every 64
  steps. Still uncounted (§9): non-radial eigenvalue motion beyond the allowance, eigenvalues
  that move faster than the watched quantities (table breakpoints, switches), Jacobian inputs
  that are not watched (custom elements, other time-varying environment parameters; caught
  only by the 64-step check, so a run ending before it is accepted), and disturbances shorter
  than one step. Use `error_estimate: true` or Dopri5 for gusty or accelerating runs. The
  suggested dt is local to the reported mode and state.
- Buoyancy has no added mass.
- No ground contact or landing gear yet.
- Euler-based linearisation is singular at θ = ±90°.
- Mode labels are heuristics for conventional fixed-wing aircraft.
- The commanded inputs use a zero-order hold, so switching times are quantised to dt.

## 14. Performance
`cargo bench -p aeroforge-dynamics --bench sim_throughput` runs a 17-state model with RK4 at
dt = 0.01 s. The same bench times one rotor operating point in axial and in edgewise flight
(`rotor_operating_point_axial`, `rotor_operating_point_edgewise`). Edgewise flight needs the
edgewise inflow solve of §6. The measured numbers are in `validation/reports/dynamics.md` §9.

## 15. Cross-validation against JSBSim (T18)
`validation/reports/jsbsim-crossval.md` compares AeroForge trajectories with JSBSim 1.3.3
(`validation/scripts/jsbsim_crossval.py`; tests `tests/verify_jsbsim_crossval.py`, which skip
with a named reason when the `oracle` dependency group is not installed). The cases, metrics and
tolerances were pre-registered before any run. Tolerances come from each tool's measured
Richardson error, plus the measured residual of JSBSim's flat-matched planet (R = 10¹⁰ m, no
rotation).

- **Agreement (pass):** constant body force (a1); constant moment on a principal axis of a
  non-diagonal tensor (a2: products-of-inertia sign mapping confirmed); inverse-square gravity on
  a non-rotating sphere (c1); flat-planet ballistics (c2); a trimmed GA aircraft with identical
  derivative aero, elevator step (d1). JSBSim's accelerations at AeroForge's trim agree to
  4.4e-15 (SI).
- **Inconclusive under the pre-registered caps:** torque-free intermediate-axis spin (b: attitude,
  rates, invariants and flip times agree; position tolerance exceeds the cap because of the test
  planet's gravity gradient) and aileron doublet (d3a: JSBSim's own order-2 error at input kinks
  pushes the rate tolerance 9 % over the cap). Post-hoc supplements removing those causes pass.
- **Explained disagreements:** JSBSim's native DRAG/SIDE/LIFT are wind axes; AeroForge's drag is
  along the stability x axis (§4). At |β| = 0.033 that is a 32 N force difference and 0.096 m in
  10 s (d3b). Aero data from wind-axis sources must be converted before import. The flat-Earth
  limitation (§13) is quantified by case c3.
- JSBSim needs explicit integrator settings to be a useful oracle: its defaults (Euler for
  rotational rate and attitude) are first order (0.055 rad attitude error in 30 s of case b).
- No defect was found in the AeroForge dynamics core, and none was changed.
