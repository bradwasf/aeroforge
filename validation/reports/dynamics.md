# Validation report — `aeroforge-dynamics` (T07)

## Summary

**Where the numbers come from.** Every measured value below was copied from the lines printed
by `cargo test -p aeroforge-dynamics -- --nocapture --test-threads=1`, run with toolchain 1.100.1
on macOS arm64 in the debug profile, and from the `pytest` run.

**How the tolerances were set.** Each tolerance was fixed before its check was first run, and
its justification is in the test source. Section 10 lists the four places where a first run
failed, what was investigated, and what changed. No tolerance was loosened.

**Test counts** (after the fixes of the independent verification, §11).
- Rust: 80 tests pass in `aeroforge-dynamics`, 0 fail, 0 are ignored.
  - 9 unit tests;
  - implementer's integration tests: elements 7, linear 6, navion 1, rigid_body 3, rotor 6,
    sim_api 5, trim 8, verification_fixes 14 (regressions for §11);
  - verifier's integration tests: verify_elements 7, verify_eom 3, verify_integration 6,
    verify_trim 5 (the four defect tests that were ignored now run and pass).
- Python: 27 tests pass (`tests/test_dynamics.py` 8, the verifier's
  `tests/verify_dynamics_navion.py` 4 and `tests/verify_dynamics_bindings.py` 15).

**What the checks show.** The table below says what each kind of check demonstrates. Only the
Navion comparison involves published data, and those are published *model* results, not flight
data.

| Type of check | What it establishes |
|---|---|
| Analytic | The implementation reproduces an exact closed-form result or invariant. |
| Numerical | Convergence order, step-size insensitivity, or agreement between two of our own integrators. |
| Approximation | Agreement with textbook approximate formulas, within the error those approximations are known to carry. |
| Comparison with published model results | Agreement with modes that a NASA report computed from the same derivatives. |

**Module status claimed:** *implemented*, with analytic and numerical verification, as written
by the implementer. The independent review that *numerically verified* requires is recorded in
`validation/reports/dynamics-verification.md` (five rounds; its status table, §7 onwards, gives
the per-element classes: numerically verified for the rigid-body scope, implemented for the
rotor BEMT until D1 is fixed).

**Cross-validation against JSBSim 1.3.3 (T18):** see `validation/reports/jsbsim-crossval.md`.
Six primary checks pass, two are inconclusive under their pre-registered caps (causes identified),
none fails; one predicted disagreement (wind vs stability axes) and the flat-Earth model-form
error are quantified there.

## 1. Rigid body (`tests/rigid_body.rs`)

The body has inertia Ixx, Iyy, Izz = 2, 3, 4 kg·m² and products Ixy = 0.1, Ixz = 0.3, Iyz = −0.05.
The initial rate is ω0 = (0.8, −0.5, 0.6) rad/s. The run lasts 10 s with RK4.

**Torque-free invariants.**

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Rotational kinetic energy, max relative error, dt = 0.01 s | analytic: conserved | ≤ 1e-6 | 1.091e-12 |
| Inertial angular momentum C_nb·J·ω, max relative error, dt = 0.01 s | analytic: conserved | ≤ 1e-6 | 4.351e-11 |

**Observed convergence order.** The final-state error is measured against a dt/32 reference.

| dt (s) | Final-state error |
|---|---|
| 0.02 | 7.379e-10 |
| 0.01 | 4.610e-11 |
| 0.005 | 2.877e-12 |

- Expected order: 4 (RK4).
- Acceptance band: [3.5, 4.5].
- Measured orders: **4.001** and **4.002**.

**Quaternion norm** (60 s run, dt = 0.01 s).

| Check | Tolerance | Measured |
|---|---|---|
| Stored ‖q‖ with projection after every step | \|‖q‖−1\| ≤ 1e-15 | 2.220e-16 |
| Size of each per-step projection | ≤ 1e-12 | 1.288e-14 |
| Drift with no projection | ≤ 6e-9 | 2.619e-12 |

**Ballistic motion** (vacuum, constant g0, over 10 s). The reference is p0 + v0·t + ½g t².

| Case | Tolerance | Measured max position error |
|---|---|---|
| Non-rotating (RK4 integrates the quadratic exactly; only rounding remains) | ≤ 1e-8 m | 5.479e-12 m |
| Tumbling, ω = (0.3, −0.2, 0.5) rad/s | ≤ 1e-5 m | 1.009e-8 m |

## 2. Elements, frames and signs (`tests/elements.rs`)

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| +δe gives q̇ decrease; +δa gives ṗ decrease; +δr gives ṙ decrease and v̇ increase; throttle gives u̇ increase; +α gives q̇ decrease | conventions.md | sign | pass |
| Gravity: ẇ = g at level attitude; u̇ = −g sin θ | analytic | 1e-12 | pass |
| Contract table sampled from linear derivatives vs the derivative element, at a general state with β, p, q, r ≠ 0 | multilinear interpolation is exact for affine data | ≤ 1e-10 relative | force 1.65e-16, moment 4.27e-16 |
| MRP 0.2 m aft of the CG with constant CL: M_cg = (0, −0.2 L, 0) | analytic r × F | 1e-9 relative | pass |
| Implicitly solved α̇ vs dα/dt along ẋ (central difference, h = 1e-6 s) | consistency | ≤ 1e-7 rad/s | 0.073486439178 vs 0.073486439170 |
| Clamp and flag when α > validity; altitude above 86 km is flagged; V = 0 flagged with no NaN | contract | flags | pass |
| Headwind of 10 m/s at 50 m/s ground speed gives V = 60 m/s | analytic | 1e-12 | pass |
| JSON validation errors; exact f64 round trip of the model spec | — | equality | pass |

Unit tests also pass:
- `interp`: exact on multilinear functions (≤ 1e-13), clamp/flag behaviour, grid validation;
- `mass`: parallel axis, combining items, products of inertia, validation;
- `environment`: delegates to `aeroforge_atmos`; clamp and flag; inverse-square gravity.

## 3. Trim (`tests/trim.rs`)

All trims use the academic GA model at 50 m/s and 1000 m in US 1976, unless stated otherwise.
The trim tolerance is a scaled residual 2-norm ≤ 1e-10.

**Straight and level flight.**
- Solution: α = 0.049712 rad, δe = −0.003704 rad, δt = 0.383329.
- Convergence: residual 1.182e-15 after 2 iterations.

| Check | Tolerance | Measured |
|---|---|---|
| Body-axis load factors (n_x, n_z) = (sin θ, cos θ) in unaccelerated flight (analytic) | 1e-9 | pass |
| β, δa ≈ 0 (symmetric aircraft) | — | pass |
| Drift over a 60 s RK4 run (dt = 0.01 s, 17 states) | V 1e-6 m/s; α, θ, φ 1e-7 rad; h 1e-4 m | 0, 0, 0, 0, 0 |

Why the drift bound holds: the trim residual acts as a constant forcing, and all modes are
stable.

**Climb and descent**, in a uniform atmosphere so that the climb is an exact steady state.

| γ (rad) | Δh over 60 s | Analytic V sin γ · 60 | Tolerance | Not asserted: same trim in US 1976 |
|---|---|---|---|---|
| 0.06 | 179.892019438 m | 179.892019438 m | ≤ 1e-4 m | 178.509519 m |
| −0.05 | −149.937507812 m | −149.937507812 m | ≤ 1e-4 m | −147.643118 m |

In US 1976 the density changes along the climb, so the trim is not a steady state; that column
is printed for information only.

**Coordinated turns.** μ is the bank angle of the wind axes about the velocity vector.

| Turn | φ (rad) | μ (rad) | n | 1/cos μ | 1/cos φ | ψ̇ (rad/s) | g tan μ/V | g tan φ/V |
|---|---|---|---|---|---|---|---|---|
| Bank 30° | 0.523599 | 0.522720 | 1.154115625 | 1.154115625 | 1.154700538 | 0.113007824 | 0.113007824 | 0.113237440 |
| Rate 0.1 rad/s | 0.472251 | 0.471503 | 1.122477300 | 1.122477300 | 1.122905918 | 0.100000000 | 0.100000000 | 0.100184940 |

- Exact relations in μ: tolerance 1e-8 relative; **pass**.
- Same relations with the Euler angle φ: tolerance 1% relative (the deviation is
  O(α²/2 + |αβ|)); measured deviation 0.04%–0.20%.
- Drift over a 60 s run in the turn: V 0; α ≤ 1.4e-17 rad; β ≤ 2.2e-16 rad; φ ≤ 4.7e-15 rad.
  Tolerance 1e-6 / 1e-7.

**Generic-control trims and failure handling.**
- Zero-sideslip option: β ≤ 1e-10; pass.
- Quadrotor hover (6 equations, 6 unknowns):
  - all four ω = 598.103763990936 rad/s;
  - residual 2.510e-11;
  - total thrust equals the weight within 1e-9 relative; φ = θ = 0.
- Hexacopter (8 unknowns, 6 equations, local LM):
  - residual 3.150e-13 after 9 iterations;
  - total thrust equals the weight within 1e-8 relative.
- Saturation (throttle limit 0.3, but 0.383 needed):
  - returns an error with reason "throttle = 0.38332901429633814 outside [0, 0.3]";
  - with `allow_saturation` set, `saturated = ["throttle"]`.
- Infeasible climb (γ = 0.3 needs more thrust than the table maximum): returns an error with
  reason "… flags at last iterate: [propulsion_clamped] …".
- Hover with the fixed-wing model: returns an error. A negative airspeed spec is rejected.

**Error estimates** (numerical error reporting), for a 0.5 rad bank turn.
- cond(J) = 2.079e2.
- |J⁺ r| ranges from 1e-33 to 1.6e-16.
- The tolerance sensitivity ranges from 1.40e-11 (elevator) to 4.32e-10 (throttle).
- The estimate never exceeds the sensitivity, as Cauchy–Schwarz requires; pass.

## 4. Linearisation and modes (`tests/linear.rs`)

All linear models below are taken about the level trim of §3.

**Step-size insensitivity of A.** Deviation relative to max|A| = 50.0:

| Step comparison | Tolerance | Measured |
|---|---|---|
| 1e-4 vs 6.06e-6 | ≤ 1e-6 | 1.66e-9 |
| 1e-6 vs 6.06e-6 | ≤ 1e-6 | 4.38e-11 |

The built-in finite-difference step study reports: A relative 6.06e-10, B relative 1.71e-11, eigenvalue
deviation 3.80e-10 1/s. Tolerances: < 1e-6, < 1e-6 and < 1e-5.

**Linear vs nonlinear response.** A 12-state initial perturbation of size ε is applied:
Δv = Δw = 50ε, Δp = ε, Δq = 0.5ε. Both models run for 10 s with RK4 at dt = 0.01 s. The error is
the maximum absolute difference over all states and times.

| ε | Max error | Relative error |
|---|---|---|
| 0.02 | 1.370e-1 | 1.37e-2 |
| 0.01 | 3.420e-2 | 6.83e-3 |
| 0.005 | 8.544e-3 | 3.41e-3 |

- The error should scale as ε². Halving ε should divide it by 4, within a band of [3.6, 4.4].
- Measured ratios: **4.005** and **4.003**.

**Body-axis vs wind-axis forms.** Every non-neutral eigenvalue of the (u, v, w) form is found in
the (V, α, β) form within 1e-6·|λ|; pass.

**Mode labels.**
- Decoupled models: `short_period`, `phugoid`, `dutch_roll`, `roll_subsidence` and `spiral` are
  all found.
- Full 12×12 model: all five are labelled by matching, plus 4 neutral roots (|λ| < 1e-7).

**Actuator states.** With actuators included, A(act_elevator, act_elevator) = −20 and B = 20,
which is −1/τ and 1/τ for τ = 0.05 s; tolerance 1e-6; pass.

**Approximation check against textbook formulas** (this is not a benchmark). The decoupled
4-state eigenvalues are compared with [NELSON1998] ch. 4 formulas evaluated with the same
derivatives.

| Mode | Model | Approximation | Difference | Tolerance |
|---|---|---|---|---|
| Short period ωn | 4.7847 rad/s | 4.8491 | −1.3% | 5% |
| Short period ζ | 0.7095 | 0.7066 | +0.4% | 10% |
| Phugoid ωn: Lanchester √2·g/u0 | 0.2364 | 0.2774 | −14.8% | reported only (see §10) |
| Phugoid ωn: reduced order (§8.3 of module doc) | 0.2364 | 0.2350 | +0.60% | 5%, **informative only** (see §10 item 3) |
| Phugoid ζ: Lanchester CD/(√2 CL) | 0.0607 | 0.0629 | −3.5% | 50% |

Lateral modes of the academic aircraft:
- Dutch roll: ωn = 2.6227 rad/s, ζ = 0.2152.
- Roll subsidence: τ = 0.104 s.
- Spiral: stable, τ = 239 s.

## 5. Navion: comparison with published mode values (`tests/navion.rs`)

**Model and data.** The nonlinear model was built from Teper's estimated nondimensional
derivatives [TEPER-CR96008], read at runtime from `data/reference/navion/source-data.json`, which
the research worker transcribed and verified. The model was trimmed at 176 ft/s at sea level
(ρ from Teper), linearised, and decoupled. The modes are compared with Teper's published mode
characteristics.

**Modelling choices** (listed in the test header):
- S = 184 ft². Teper's dimensional derivatives are consistent only with 184 ft²; for example,
  Xu = −2 CD q̄S/(mU) = −0.0451 1/s.
- The aileron sign is flipped to the AeroForge convention.
- The body x axis is aligned with Teper's reference stability axis.
- Missing CL_q, CY_p and CY_r are set to zero.
- Thrust is constant with speed.
- Cm_δe is taken from M_δe. It affects only the trim.

**Results.** Trim: α = −0.00108 rad from the reference stability axis, CL = 0.4055, residual
1.01e-16.

| Quantity | Model | Teper | Difference | Tolerance |
|---|---|---|---|---|
| Short period ωn (rad/s) | 3.60821 | 3.60830 | −0.00% | 3% |
| Short period ζ | 0.69575 | 0.69570 | +0.01% | 3% |
| Phugoid ωn (rad/s) | 0.21249 | 0.21370 | −0.56% | 3% |
| Phugoid ζ | 0.07984 | 0.08010 | −0.32% | 10% |
| Dutch roll ωn (rad/s) | 2.38459 | 2.38500 | −0.02% | 3% |
| Dutch roll ζ | 0.20366 | 0.20400 | −0.17% | 5% |
| Roll 1/T (1/s) | 8.43690 | 8.43500 | +0.02% | 3% |
| Spiral 1/T (1/s) | 0.00894 | 0.00876 | +2.03% | 15% |

**Where the tolerances come from:**
- the derivatives are printed to 3 significant digits;
- CL_trim differs by 1.2% between W/(q̄S) and the printed CL = 0.41;
- damping ratios are differences of terms, so they are more sensitive;
- the spiral root is a near-cancellation of Clβ·Cnr − Cnβ·Clr, which makes it sensitive to
  small changes in the lateral matrix.

**Why the spiral (+2.0 %) and phugoid (−0.56 %) differ from Teper** (corrected after the
independent verification, observation O1; the numbers in this paragraph are the verifier's,
from `validation/reports/dynamics-verification.md` §3 #28–#31 and §5 O1, not re-measured here).
An earlier version of this report attributed the spiral difference to sensitivity to the printed
rounding of the derivatives. That was wrong: rounding changes the spiral by only −0.02 %. The
cause is an inconsistency in the source data:

- Teper's dimensional derivatives use the printed CL = 0.41, but the weight requires
  CL = W/(q̄S) = 0.4055 at Teper's q̄. The trim therefore settles at α = −1.08e-3 rad from
  Teper's reference stability axis.
- That 0.06° tilt of the body axis adds two kinematic terms to the body-axis lateral matrix:
  `v̇ += w0·p` (A[v,p] = −0.058) and `φ̇ += tanθ0·r` (A[φ,r] = −1.08e-3). Zeroing exactly
  those two terms gives a spiral root of 0.008758, −0.02 % from Teper.
- The phugoid has the same cause: Zu depends on CL. With CL = 0.4055 the verifier's own NumPy
  model of Teper's derivatives also gives −0.57 % in ωn and +0.63 % in ζ.
- With CL0 = W/(q̄S) (trim α = 0) the pipeline matches the verifier's NumPy model of Teper's
  derivatives to 1e-11.

These are properties of the source data, not of the implementation.

**What this does and does not show.** Teper's modes were computed by the source from the same
derivatives. This therefore checks our nonlinear → trim → linearise → modes pipeline against an
independent linear analysis. It is **not** a comparison with flight data. Suit's flight-test
derivative set is a different configuration (2948 lb, CG at 25% MAC) and is not used here.

## 6. Rotor and buoyancy (`tests/rotor.rs`)

**Ideal hover power.** With κ = 1 and cd0 = 0, the element's power should equal the
momentum-theory value P = T^1.5/√(2ρA) to rounding (tolerance 1e-12 relative).

| Ω (rad/s) | T (N) | P (W) | Momentum theory (W) |
|---|---|---|---|
| 300 | 0.934148 | 2.711966 | 2.711966 |
| 600 | 3.736592 | 21.695730 | 21.695730 |
| 900 | 8.407332 | 73.223089 | 73.223089 |

**Climb**, at Vc = 0, 2 and 5 m/s, each within 1e-12 relative; pass:
- the BEMT solution satisfies the blade-element C_T, evaluated independently in the test;
- it satisfies the momentum v_i = −Vc/2 + √(Vc²/4 + v_h²);
- it satisfies P = T(Vc + v_i).

Thrust decreases with climb speed, as expected.

**Validity flags.** Vortex-ring descent, μ = 0.2 and Ω = 0 behave as specified; pass. Since the
re-check resolution (verification report §11), μ = 0.2 is still flagged (above `mu_max` = 0.1),
but its thrust now includes the edgewise inflow.

**Edgewise flight and blade stall (`tests/rotor_edgewise.rs`, re-check findings R1–R3).**
Tolerances were set before the run. Two test expectations were corrected after the first run;
the corrections are documented in the test header.

| Test | Check | Result | Tolerance |
|---|---|---|---|
| E1 | Johnson's c re-derived from the match at V_x = 1, V_z = −1.5 | 0.598020 (printed 0.598) | 5e-4 |
| E2 | crate inflow G(x, y) vs the reference roots (`verify_ref::johnson_g_ff`), 271 201 points | max 4.87e-15 | 1e-12 |
| E3 | jump of G at the edge of Johnson's ellipse (inherent in his model) | max 0.0625 at (−1.94, 0.40) | ≤ 0.07 |
| E4 | operating point vs the reference BET-quadrature + Glauert/Johnson solver (`verify_ref::bemt_ff`), 7085 samples; regimes [normal, VRS-momentum, turbulent wake, windmill] = [778, 921, 702, 4658] | max rel ΔT 2.03e-13; momentum residual 4.84e-13; 26 roots on a law jump, all flagged | 1e-9 / 1e-10 |
| E5 | continuity in μ at μ → 0 | 2.88e-15 | 1e-12 |
| E6 | edgewise vortex-ring flag (V_x < 0.95 v_h) | 1823 unflagged / 637 flagged, as specified | exact |
| E6 | translational lift, same collective | 6106.6 N at hover → 9982.6 N at μ = 0.1 | sign |
| E7 | stall flag 6C_T/σ or a·α_75 > cl_max | at cl_max 1.7: 242 attached / 58 flagged; at 1.2: 191 / 109; serde field and rejection of cl_max ≤ 0 | exact |
| E8 | thrust continuous in collective across θe = 0 in descent (R3) | relative jumps ≤ 4e-4 over a 1e-6 step | 1e-3 |
| E9 | positive-thrust root exists iff θe − λ_c/2 > 0 | right margin 0.5798; left margin → 0 | sign |

The verifier's RC-R8, RC-R9 and RC-R10 now pass. RC-R2/R3 compares against the verifier's
reference, which the implementer extended to forward flight. That extension needs re-checking
(verification report §11).

**Moment signs and quadrotor balance.**
- Reaction torque: a right-handed rotor with its thrust axis up gives +N, and the value equals
  P/Ω to 1e-12.
- Left-handed rotor: −N.
- Gyroscopic moment −ω × h = (0, 0.6, 0) N·m (analytic, tolerance 1e-9); pass.
- Quadrotor: yaw torques cancel (\|M\| < 1e-12); differential speed produces the expected yaw
  and pitch signs.

**Buoyancy.**
- Neutral buoyancy: ẇ = 0 within 1e-12·g.
- Centre of buoyancy 2 m above the CG at θ = 0.2 rad: M = −m g d sin θ within 1e-9 relative.

## 7. Simulation API (`tests/sim_api.rs`)

| Check | Tolerance | Measured |
|---|---|---|
| Signal shapes: doublet, 3-2-1-1, table, step | exact | pass |
| Trimmed doublet from JSON: 1001 samples; channel set and units; nose-down q after +δe; actuator lag visible | — | pass |
| RK4 (dt = 0.01 s) vs Dopri5 (rtol 1e-10, atol 1e-12), rudder pulse, 5 s | ≤ 1e-6 | max difference 8.044e-8 (7.003e-8 before the exact actuator integration of §11 D2) |
| Rate limit (1 rad/s) flagged; per-step change ≤ 0.01 rad | ≤ 0.01 + 1e-12 | pass |
| Invalid scenarios rejected: unknown control, dt = 0, duration not a multiple of dt | — | pass |

**Integrator error estimate.** Step doubling is used, so the Richardson factor is
16/15. Each estimate is compared with the true error against a dt/32 run. The acceptance band
for true/estimate is [0.5, 2].

| Channel | Estimate | True | Ratio |
|---|---|---|---|
| w | 3.154e-6 | 3.148e-6 | 0.998 |
| q | 1.077e-7 | 1.075e-7 | 0.998 |
| p | 3.393e-7 | 3.361e-7 | 0.990 |
| θ | 5.576e-8 | 5.570e-8 | 0.999 |
| α | 6.297e-8 | 6.287e-8 | 0.998 |
| altitude | 3.656e-7 | 3.657e-7 | 1.000 |

The ratio is between 0.990 and 1.000 for all 20 channels. These values were measured after the
D2 fix (§11), and re-measured on the R1–R6 resolution branch (dynamics-verification.md §11)
with identical results to the printed digits.

**Effect of the D2 change on the errors (corrected, finding R5).** An earlier version of this
paragraph claimed that the errors became "2–60× smaller". That is false for altitude. The
lagged actuators are now advanced exactly instead of by RK4. This removes their integration
error from the rigid-body response for w, q, p, θ and α, but the altitude error **grew**.
Per state, from the first version of this table (db38a29) to the current one:

| Channel | Estimate before → after | True error before → after | before/after (true) |
|---|---|---|---|
| w | 1.593e-5 → 3.154e-6 | 1.577e-5 → 3.148e-6 | 5.0 |
| q | 6.633e-6 → 1.077e-7 | 6.566e-6 → 1.075e-7 | 61 |
| p | 6.691e-6 → 3.393e-7 | 6.620e-6 → 3.361e-7 | 19.7 |
| θ | 3.398e-7 → 5.576e-8 | 3.364e-7 → 5.570e-8 | 6.0 |
| α | 3.186e-7 → 6.297e-8 | 3.154e-7 → 6.287e-8 | 5.0 |
| altitude | 1.576e-7 → 3.656e-7 | 1.555e-7 → 3.657e-7 | **0.43** (2.4× larger) |

The re-check verifier's own comparison at dt = 1/64 s (old scheme reproduced by an independent
full-state RK4; `verify_recheck_eom.rs::rc_e2`, re-run on this branch) gives old/new = 4.80 (w),
58.2 (q), 19.8 (p), 5.73 (θ), 4.81 (α) and **0.39** (altitude). Why the altitude error grew
was not investigated. In both versions the error estimate tracks the true altitude error
(true/estimate 0.987 before, 1.000 after).

## 8. Python (`tests/test_dynamics.py`, `uv run pytest`)

All 8 tests pass:
- model validation and summary;
- level trim, rate-turn trim and the infeasible-climb error;
- linearisation:
  - labelled modes;
  - NumPy `eigvals` of the returned longitudinal A agrees with the Rust short-period
    eigenvalue within 1e-9·ωn, using an independent LAPACK path;
  - step study present;
- trimmed doublet simulation:
  - NumPy channels, units and uint32 flags;
  - error-estimate metadata present;
  - unit quaternion within 1e-15;
- ballistic analytic solution within 1e-8 m;
- quadrotor hover: equal speeds, and thrust equals the weight within 1e-8;
- flag bits;
- JSON round trip.

## 9. Performance (`cargo bench -p aeroforge-dynamics --bench sim_throughput`)

**Machine conditions.**
- Apple M5 Pro, 18 cores, 48 GiB, macOS.
- The host was shared with other worker builds and tests (load average 3.5–4.3 at measurement
  time).
- Single-threaded, release profile with thin LTO.
- Median of 5 runs, each simulating 600 s.

**Setup.** The model is AF-ACADEMIC-GA1 with 17 states (13 rigid-body plus 4 lagged actuators),
integrated with RK4 at dt = 0.01 s. The run starts from trim, with an elevator doublet and an
aileron 3-2-1-1 input.

First measurement (before the fixes of §11; load average 3.5–4.3):

| Case | Wall time (median) | Simulated s per wall s | µs per step |
|---|---|---|---|
| Derivative aero, telemetry recorded every step | 0.0444 s | **13 503** | 0.741 |
| Derivative aero, no telemetry | 0.0245 s | **24 489** | 0.408 |
| Aero table 30×11×3 plus 3 control tables plus damping, telemetry every step | 0.0960 s | **6 251** | 1.600 |
| Aero table, no telemetry | 0.0665 s | **9 027** | 1.108 |

Re-measured after the fixes of §11 (exact actuator solution: one `exp` per lagged actuator per
integrator stage; rate clamps). **The host was much more heavily loaded** (load average 15–20
before and after the run, while a debug test build was also running), so the two tables are not
a like-for-like comparison and the slowdown cannot be attributed to the code change alone:

| Case | Wall time (median) | Simulated s per wall s | µs per step |
|---|---|---|---|
| Derivative aero, telemetry recorded every step | 0.0594 s | **10 093** | 0.991 |
| Derivative aero, no telemetry | 0.0358 s | **16 783** | 0.596 |
| Aero table 30×11×3 plus 3 control tables plus damping, telemetry every step | 0.1218 s | **4 925** | 2.031 |
| Aero table, no telemetry | 0.0827 s | **7 254** | 1.378 |

Re-measured after the re-check resolution (verification report §11). Load average 4.6–9.2,
falling during the run. This is fixed-step RK4, so it includes the along-trajectory stability
monitor (one 13-column Jacobian every 8–64 steps) and the rate-validity flag. Their costs were
not measured separately: with different host loads, the difference from the table above cannot
be attributed to them.

| Case | Wall time (median) | Simulated s per wall s | µs per step |
|---|---|---|---|
| Derivative aero, telemetry recorded every step | 0.0632 s | **9 499** | 1.053 |
| Derivative aero, no telemetry | 0.0435 s | **13 782** | 0.726 |
| Aero table 30×11×3 plus 3 control tables plus damping, telemetry every step | 0.1239 s | **4 842** | 2.065 |
| Aero table, no telemetry | 0.0922 s | **6 510** | 1.536 |

Rotor operating point (same run, 200 000 calls over V_c from −30 to +10 m/s, median of 5):
- axial flight, closed forms: 0.011 µs per call;
- edgewise flight at V_x = 10 m/s, iterative inflow solve: 0.321 µs per call.

## 10. Corrections after a first run

1. **Level-flight load factor.** The test first expected n_z = 1. In unaccelerated flight the
   *body-axis* load factor is n_z = cos θ; |n| = 1 is what holds. The test expectation was
   wrong. It now checks (n_x, n_z) = (sin θ, cos θ), with the same 1e-9 tolerance.
2. **Climb altitude reference.** The first version compared Δh over 60 s in US 1976 with
   V sin γ·T, using a 1% bound that had no derivation. That comparison failed for descent
   (1.5%), because density changes along the path. The asserted check now uses a uniform
   atmosphere, where the steady climb is exact. The tolerance is 1e-4 m, from the same
   derivation as the level case. The US 1976 result is printed but not asserted.
3. **Lanchester phugoid frequency.**
   - The first run asserted ωn within 10% of √2 g/u0. It failed at −14.8%.
   - Investigation: the deviation is the pitch-stiffness factor Mα/(Mα − Zα Mq/u0) of the
     reduced-order phugoid, which predicts −15.3% from the derivatives alone (module doc §8.3).
     The difference is a property of the approximation, not a model defect.
   - Change: the Lanchester ωn is now reported only. The derived reduced-order formula is
     asserted within 5%.
   - **That 5% tolerance was chosen after the Lanchester failure was observed.** The check is
     therefore **informative only** and carries no verification weight (verification report O2):
     it compares an approximation, and the linearisation itself is verified independently to
     1e-9 against the verifier's own Jacobian. The intermediate equation of module doc §8.3 had
     a sign typo (O6), now corrected; the final formula used here was correct.
4. **Navion spiral root.**
   - The first run placed body x at the printed α0 = 0.6° from Teper's stability axis and used
     the stability-axis derivatives as body-axis derivatives. The spiral root then differed by
     −17.6%, against a 15% tolerance. All other modes were within 1.9%.
   - Investigation: the 0.6° rotation changes Cl_r and Cn_p by 3–5%, and the spiral root is a
     near-cancellation. The axis choice was a modelling error.
   - Fix: align body x with the stability axis. The tolerances are unchanged; the spiral now
     agrees within +2.0%.
5. **RK4 vs Dopri5.**
   - The first run differed by 2.8e-3, because an input switch fell inside integrator steps
     (O(dt) error).
   - Fix: commands are now held over each step (zero-order hold, module doc §9). The tolerance
     (1e-6) is unchanged; the measured difference is 7.0e-8.

## 11. Fixes after the independent verification

The independent verifier (`validation/reports/dynamics-verification.md`) found defects D1–D5
and observations O1–O7. D5 was fixed by the verifier. The others were fixed as follows; every
measured value is copied from `cargo test -p aeroforge-dynamics -- --nocapture --test-threads=1`
(debug profile, macOS arm64, toolchain 1.100.1). Tolerances are in the test headers
(`tests/verification_fixes.rs`) and were set before the first run. Two of my own test
expectations were wrong on the first run and were corrected, not loosened (listed at the end).

### D1 — rotor in fast axial descent (`src/rotor.rs`; module doc §6)
- Implemented the windmill-brake branch of momentum theory (`V_c/v_h ≤ −2`) and, for
  `−2 < V_c/v_h < −1`, Johnson's (2004) empirical baseline curve `(V_c + v_i)/v_h = x(a x² − b)`,
  `a = √5/6`, `b = (4√5 − 3)/6` [JOHNSON2004]. Leishman's polynomial fit was **not** implemented:
  its coefficients could not be checked against a text actually read. For `−1 ≤ x < 0` the
  momentum normal-working root is kept. `−2 ≤ x < 0` is flagged `rotor_validity` (low
  confidence). v_h is that of the self-consistent thrust (the definition the inflow curves use);
  the flag is also tested with v_h,hover at the same ρ, Ω and collective.
- The BET + inflow system has a unique solution (monotonicity proof in the module doc).
- Results:

| Check | Tolerance | Measured |
|---|---|---|
| Verifier T-ROT-WB (`verify_rotor_windmill_brake_descent_flagged_or_consistent`, was ignored) | flagged or `V_c + v_i ≤ 0` | pass. −2.5, −3, −4 v_h,hover: flagged (x(T) in the turbulent-wake range); −6 v_h,hover: windmill brake, unflagged, `V_c + v_i = −22.06 m/s`, T = 49 841 N |
| a, b vs Johnson's printed 0.373, 0.991 | half a unit of the 3rd decimal | a = 0.372678, b = 0.990712 |
| G(x) continuous at x = −1, −2 (cubic vs momentum) and strictly increasing on [−8, 3] | 1e-15; derived increment bound | pass |
| Sweep V_c = −0.04k·v_h,hover, k = 1…200: BET, inflow law, momentum relation of each momentum branch, windmill-brake flow upward at disk and far wake, flag = (−2 ≤ x < 0), thrust non-decreasing with descent rate, `x(T) ≥ V_c/v_h,hover` | 1e-12 | pass: 29 VRS-momentum, 93 turbulent-wake empirical, 78 windmill-brake samples (78 unflagged) |
| Thrust across the analytic boundaries (V_c ± 1e-7 relative) | ≤ 1e-5 relative | x = −1 (V_c = −6.651 m/s): 3.27e-8; x = −2 (V_c = −27.682 m/s): 3.49e-7 |
| Closed forms vs bisection fallback, 400 descent values covering all three branches (unit test) | 1e-12 | pass |

- **Change to a verifier file (disclosed).** The verifier's independent reference RHS
  (`tests/verify_ref/mod.rs`, function `bemt`) reproduced the old normal-working root in every
  descent state, so T-RHS (`verify_rhs_matches_independent_reference_at_random_states`) failed
  after the fix at case 29 (scaled error 2.4e-4) — the reference encoded defect D1. I extended
  `bemt` for `x < −1` only: it keeps the verifier's bisection for `x ≥ −1`, and otherwise solves
  the BET with the new inflow law by its own bisection on λ_h, with a and b obtained by solving
  the two matching conditions numerically (not copied from the crate). The T-RHS cases, states and
  tolerance (1e-10) are unchanged, and it passes. This part of the reference is **not**
  independent of the implementer; the new branches are verified separately by the closed-form
  identities above. In the 400 random cases the extension was exercised in 65 reference-RHS
  evaluations (64 turbulent-wake, 1 windmill-brake).
- Not modelled (documented, not flagged): blade stall. Thrust keeps rising with descent rate in
  the windmill-brake state at fixed positive collective; `RotorState::alpha_75` reports the 0.75 R
  section angle of attack.

### D2 — stiff actuator lag (`src/sim.rs`, `src/model.rs`; module doc §9)
- The lagged actuators are now advanced with their exact held-command solution (including the
  rate-limited slew phase); the integrator advances the 13 rigid-body states, and each stage sees
  the exact actuator position. This is consistent with the zero-order hold already used for the
  commands, so the exact discretisation was chosen over refusing the step.
- New fixed-step stability check at the initial state: a decaying mode λ of the rigid-body
  linearisation with `|R(dt·λ)|^n > 2` is refused with a message giving the largest stable dt.

| Check | Tolerance | Measured |
|---|---|---|
| Verifier T-ACT-STIFF (τ = 2 ms, dt = 10 ms, RK4, rate limit 1 rad/s; was ignored) | within 1e-6 of the command after 1 s | 0.000e0 |
| Verifier T-ACT-LAG (τ = 0.1 s, dt = 1 ms) | 1e-9 | 1.388e-16 (was 3.09e-12 with RK4) |
| Stiff lag without rate limit (τ = 2 ms, dt = 10 ms) vs analytic, Euler / Heun / RK4 / Dopri5 | 1e-12 × 0.05 rad | 6.94e-18 for all four (Dopri5: 173 steps) |
| Exact solution vs closed forms; its time derivative equals the actuator RHS | 1e-15; 1e-6 (FD) | pass |
| Stability polynomial = one core step on ẏ = λy (Euler, Heun, RK4; 3 λ each) | 1e-12 | pass; RK4 real-axis bound 2.785293563 |
| GA with 10× Cl_p (roll root −96.7 1/s): RK4 dt = 0.05 s refused, 0.02 s accepted; Euler 0.025 s refused, 0.02 s accepted; Dopri5 0.05 s accepted | — | pass; message: "Use dt ≤ 2.8795e-2 s or the adaptive Dopri5 integrator" (2.785/96.7 = 0.0288) |

### D3 — aero forces as V → 0 (`src/aero.rs`, `src/model.rs`, `src/element.rs`; module doc §2–§4)
- New optional `validity.nondim_rate_max` (default 0.5, an engineering choice explained in the
  module doc §4): `p̂, q̂, r̂, α̇̂` are clamped to it for the rate terms and the sample is flagged
  `nondim_rate_clamped`. The implicit α̇ equation is solved exactly with the clamp (unique root
  for 1 − k > 0). The V_MIN_AERO cutoff remains, justified by the bound
  `½ρV_MIN²·S·max|C|` and flagged `low_airspeed`.

| Check | Tolerance | Measured |
|---|---|---|
| Verifier "aero force vanishes as V → 0" (was ignored) | \|F\| ≤ B(1.001e-3) = 1.6e-2 N; jump across V_MIN ≤ B | \|F\| = 5.563e-6 N at V = 1.001e-3 (was 72.9 N); 0 below |
| GA \|F\| ≤ q̄S·4.85 (bound derived from the data and clamps) at V = 20 … 1.001e-3 m/s | bound | \|F\|/(q̄S) between 0.565 and 1.90 (bound 4.85); e.g. 6121 N at 20 m/s, 74.9 N at 2 m/s, 2.221e-5 N at 2e-3 m/s; `nondim_rate_clamped` set for V ≤ 2 m/s |
| Clamped α̇ fixed point at V = 2 m/s (α̇̂ = 1.087): reported α̇ = kinematic α̇ of the resulting acceleration; α̇ force = q̄S·CL_α̇·0.5 | 1e-12 | α̇ = 2.897682 rad/s both; pass |
| Verifier T-RHS at 400 random states (rates up to p̂ ≈ 0.41) | 1e-10 | pass (the clamp does not engage in normal flight) |

### D4 — trim spec handling (`src/trim.rs`; module doc §8.1)
- Fixed values always win: an `initial_controls` guess for a non-free control is **ignored with a
  warning** (`TrimResult::warnings`), and a control both listed free and fixed is an error.

| Check | Measured |
|---|---|
| Verifier test (fixed dummy 1.0, guess 2.0; was ignored) | held at 1.0 |
| Fixed throttle 0.3833 with guess 0.95 | held at 0.38332901429633814; warning "initial guess 0.95 for 'throttle' ignored: the control is not free (held at 0.38332901429633814)" |
| Free and fixed throttle | `InvalidInput` |

### Observations
- **O1** (spiral/phugoid explanation): corrected in §5.
- **O2** (5 % reduced-order phugoid tolerance): labelled informative in §4 and §10.
- **O3** (trim robustness): fallback α seeds `[0.05, 0, 0.1, −0.05, 0.2]` with honest reporting
  (`seed_attempts`, `initial_alpha_used`, warning). GA bank 0.5 from the seed 0.25 rad, which
  failed before, now converges on the second attempt to the same trim as the default seed
  (α and throttle within 1e-8). An infeasible trim reports all five seeds and that both
  infeasibility and poor initial guesses can cause the failure.
- **O4** (telemetry at switches): each sample at t_k now uses the commands sampled at t_k
  (post-switch), for every sample including t = 0. Test: at a 0.5 s elevator step the sample
  shows the new command, the new effective position, and the pitching moment re-evaluated with
  it to 1e-9.
- **O5** (`full_modes` "height" label): removed from the doc; no such label is assigned.
- **O6** (§8.3 sign typo): corrected.
- **O7** (α̇ dropped in near-pure sideslip): now flagged `alpha_dot_singular`; test passes.

### Corrections to my own test expectations on the first run
1. `d1_baseline_curve_coefficients_and_continuity` first bounded every 1e-3 step of G by 2e-3.
   The windmill-brake branch has an infinite slope at x = −2 (square-root branch point), so that
   bound was wrong (measured step 2.0e-3 at x = −2.12). It now uses a derived bound (Lipschitz
   constant of the cubic, and `|√A − √B| ≤ √|A − B|` for the momentum branches). Continuity at
   the boundaries is checked exactly (1e-15) and by the analytic-boundary thrust test.
2. `d2_fixed_step_refused_for_stiff_rigid_body_mode` expected Euler at dt = 0.02 s to be
   refused, from an estimated roll root of −106 1/s. The measured root is −96.7 1/s, for which
   Euler at 0.02 s is stable (|1 + dt·λ| = 0.93). The test now checks Euler at 0.02 s accepted
   and at 0.025 s (|1 + dt·λ| = 1.42) refused.
