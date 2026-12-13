# Independent verification — `aeroforge-core` (PR #15)

Verifier: independent review sub-agent (not the implementer). Branch `verify/core`, based on the
PR head `13f296d`. Binding references: the project's internal contributor instructions (not in the repository), `docs/conventions.md`.

**Method.** I did not rely on the implementer's docs, comments or `validation/reports/core.md`.
Every reference value comes from one of these:
(a) an independent oracle executed in the test, such as bisection, a dense LU spline, nested
lerps, or the textbook/Stevens DCM forms;
(b) 40-digit mpmath computations in `validation/cross_checks/core_cross_check.py`, which writes
`crates/aeroforge-core/tests/data/core_reference.json`;
(c) exact rational / integer arithmetic;
(d) analytic identities derived in the test source.
Tolerances were fixed in the test source before the first run, and each one is justified in a
comment there.

**Reproduce**
```
cargo test -p aeroforge-core -- --include-ignored --nocapture --test-threads=1   # all measurements
uv run --no-project --with mpmath==1.3.0 python validation/cross_checks/core_cross_check.py
```
The measured values below were copied from the `[verify]` lines of that run (rustc 1.100.1,
macOS arm64, debug profile).

**Result.** 48 verification tests in `crates/aeroforge-core/tests/verify_*.rs`:
- **41 pass.**
- **7 are `#[ignore = "defect Dn …"]`.** Each one fails and demonstrates an open defect.
  *Update (fix round, branch `fix/core-edge-cases`, issue #23):* all 7 were fixed by the implementer, the `#[ignore]` attributes removed and the tests pass unchanged. Independently re-checked: see "Re-check of #24" at the end of this report (all 7 confirmed fixed; new D10 open, D11 fixed).
- **2 further defects (D2, D4) were fixed** in commit `1961b75`, and their tests now pass.

The implementer's 51 unit tests still pass. `cargo fmt --check` and
`cargo clippy -p aeroforge-core --all-targets -D warnings` are clean.
Per the project's internal rule, every ignored test needs an entry in the maintainers' internal progress log (not in the repository) and an issue reference. The
maintainer owns those.

---

## 1. Defects

| ID | Severity | Location | Defect | Test | Status |
|---|---|---|---|---|---|
| D2 | **major** | `src/integrate.rs:671` | `dopri5_at_times` accepted a NaN in `t_eval`: `w[1] <= w[0]` is false for NaN, so the check passed. The row for that time and every later row came back as **zeros** inside `Ok`. Measured on `[0.5, NaN, 2.0]`: `Ok([[1.615…], [0.0], [0.0]])`. | `v_int_dopri5_at_times_rejects_nan_times` | **fixed** (`1961b75`): non-finite times now return `InvalidInput`. |
| D4 | **major** (breaks the no-panic rule) | `src/roots.rs:272`, `:295` | `newton_system_with_jacobian` **panics** (`nalgebra lu.rs:246 "LU solve matrix dimension mismatch"`) when the user Jacobian is not n×n. | `v_roots_user_jacobian_wrong_shape_is_an_error_not_a_panic` | **fixed** (`1961b75`): the shape is checked and reported as `InvalidInput`. |
| D5 | minor | `src/integrate.rs:566`, `:651` | `t0 = 0` and `h_min = 0` (the defaults) give an effective `h_min = 10ε·|t| = 0`. With a NaN right-hand side, rejected steps shrink to exactly `h = 0` and never underflow. Measured: `Err(MaxStepsExceeded)` after **600 002** RHS evaluations. The same case with `t0 = 1` fails cleanly with `StepSizeUnderflow` after 128. | `v_int_nan_rhs_at_t0_zero_fails_fast` | fixed (fix/core-edge-cases): effective h_min floor ε²·(t_end − t0); measured `StepSizeUnderflow` after 272 RHS evaluations |
| D6 | minor | `src/integrate.rs:189` | `integrate_fixed` with `span/h_max` larger than `usize::MAX` (e.g. `h_max = 1e-300`) saturates the `as usize` cast. The call starts about 1.8e19 steps, so it effectively never returns, and the documented "steps ≤ h_max" no longer holds. | `v_int_integrate_fixed_absurd_step_count_errors` | fixed (fix/core-edge-cases): step counts > 2^53 return `InvalidInput` before stepping |
| D1 | minor | `src/rotation.rs:160` | `normalize_quat` / `quat_from_array` square the components without scaling, so a finite `[1e200, 0, 0, 0]` overflows to `n = inf` and is rejected. The docs say only non-finite input or norm < 1e-12 is rejected. | `v_rot_quat_from_array_large_but_finite_input` | fixed (fix/core-edge-cases): norm computed with `hypot` |
| D3 | minor | `src/frames.rs:170` | `aero_angles` uses an unscaled `norm()`. For `[1e200, 1e200, 0]` it returns `Ok(V = inf)`, which is a silently wrong airspeed. | `v_frames_aero_angles_extreme_magnitudes` | fixed (fix/core-edge-cases): `hypot` magnitude; `OutOfDomain` only if V > f64::MAX |
| D8 | minor | `src/interp.rs:273`, `:445` | Linear extrapolation with a ±inf query returns `Ok(NaN)` through `inf·0`. `Interp1` does this when the end slope is 0, and `GridInterp` always does. NaN queries are rejected, but infinite ones are not. | `v_interp_linear_extrapolation_infinite_query` | fixed (fix/core-edge-cases): infinite query or non-finite result with Linear extrapolation → `OutOfDomain` |
| D9 | minor | `src/interp.rs:32` (`validate_axis`) | Axes whose spacing overflows, e.g. `[-1e308, 1e308]`, are accepted. `x₁ − x₀ = inf` makes `t = 0` for every interior query, so the midpoint returns `y₀` instead of the mean. | `v_interp_axis_spacing_overflow` | fixed (fix/core-edge-cases): axes whose span overflows are rejected (`InvalidInput`) |
| D7 | minor (accuracy note) | `src/quadrature.rs:72` | Gauss–Legendre weights for n ≥ 500 exceed my a-priori bound (`1e-14 + δx·2|x|/(1−x²)`) by 3.5 %. The maximum interior relative error is 3.2e-14 at n = 500, from rounding in the 500-step Bonnet recurrence for P_{n−1}. Integrals are unaffected: ∫eˣ relative error ≤ 3.8e-16 for every n. | `v_quad_gauss_legendre_vs_40_digit_reference` | fixed (fix/core-edge-cases): `P_n`, `P_{n−1}` and the weight formula evaluated in double-double arithmetic; tolerance unchanged, measured ratio to tol ≤ 0.028 for all n (n = 1000: 0.028), node error 0 |

No critical defect was found. No defect was found in the core mathematics: equations,
coefficients, conventions or sign rules.

### Doubts and observations (no failing test)
1. **WGS 84 constant values are not verified against the primary source.** NIMA TR8350.2 could
   not be retrieved: the NGA host timed out and DTIC returned 403. Only internal consistency is
   checked. `b = a(1−f)` and `e² = (a²−b²)/a²` are exact. The Somigliana `k` recomputed from
   `a, b, γe, γp` differs from the stored `k` by **6.0e-12**, consistent with the 11-digit γ values.
   The values of a, 1/f, GM, ω, γe, γp and k still need checking against TR8350.2 Tables 3.1 and 3.4.
2. **`numdiff` docs overstate accuracy.** They claim an error of "order ε^(2/3) relative to the
   function's scale". The relative step `h = ε^(1/3)·max(|x|,1)` assumes f varies on the length
   scale |x|. For sin at x = 1e6, `h = 6.06` and the measured error is **0.97**. The docs should
   state this assumption.
3. **`Interp1Kind::Pchip` is not SciPy/MATLAB `pchip`.** It is Fritsch–Carlson with an
   arithmetic-mean initial slope, one-sided end slopes and the α²+β² ≤ 9 limiter. It is monotone
   and C¹ as documented. SciPy uses the Fritsch–Butland harmonic mean with three-point ends, so
   values differ, and users porting tables should be told.
4. **`integrate_adaptive` reports the wrong cause for an overflowing interval.** On
   `[−1e308, 1e308]` it returns `InvalidInput("integrand returned a non-finite value")`, but the
   integrand returned 0; the real cause is the half-width overflowing to inf. The error is
   correct; the message is misleading.
5. **`geodetic_to_ecef` does not validate its input.** It accepts |lat| > π/2 and non-finite input
   and returns no `Result`. Conventions ask for `Result` at domain boundaries. Similarly,
   `euler321_rates` returns `Ok(NaN)` for NaN φ.
6. **Levenberg–Marquardt can need more than the default `max_iter = 100`.** Powell's badly scaled
   problem took 139 iterations, so it would fail with the default.
7. **Dopri5 can leave a short final step.** When `h_max` binds, it can leave a final step of
   ≤ 1 % of `h_max` (`integrate.rs:569`). This is harmless.
8. **The rejected-step factor deviates slightly from Hairer's DOPRI5.** It uses `err^(−1/5)`
   where Hairer uses `err^(−α)`. Both are standard, and the behaviour measured in §3 is sound.

---

## 2. Rotation and frames (`verify_rotation_frames.rs`)

| Check | Independent reference | Tolerance (a priori) | Measured | Verdict |
|---|---|---|---|---|
| `dcm_nb(q)` = textbook Hamilton quaternion→DCM (active, `v′ = q v q*`); 9 attitudes incl. ±(π/2 − 1e-3), ±π | formula in test | 4e-15 | 0 | pass |
| `dcm_bn` = Stevens passive `R1(φ)R2(θ)R3(ψ)` multiplied out by hand | formula in test | 4e-15 | 3.3e-16 | pass |
| Physical meaning: nose = `[cθcψ, cθsψ, −sθ]` in NED, +roll puts the right wing down, C_bn·C_nb = I | geometry | 3.6e-15 / 4e-15 / 1e-14 | pass | pass |
| Quaternion kinematics `q̇ = ½q⊗[0,ω]` satisfies Poisson `Ċ_nb = C_nb[ω×]` (27 cases) | exact central difference of the quadratic DCM map | 2e-12 | 1.47e-13 | pass |
| Body rates from Euler rates vs `unskew(Cᵀ Ċ)` with Ċ by central difference (h = 1e-5); inverse `euler321_rates` (×cosθ) | Stevens DCM | 1e-9 rad/s | 3.27e-11; 2.49e-11 | pass |
| `wrap_pi` range (−π, π] and congruence mod 2π (13 values incl. ±1e-300, 1e15) | arithmetic | 4ε\|a\| + 8ε·2π | pass | pass |
| quat → Euler → quat near gimbal lock, θ = ±(π/2 − δ), δ ∈ [1e-16, 0.1] log-uniform (proptest 3 000) | rotation angle and textbook DCM | 1e-11 rad; 2e-11 | pass | pass |
| ECEF → geodetic vs 40-digit bisection from the exact f64 ECEF input; 1 020 points: lat −90…90° (incl. 1e-9° from the equator, 1e-7° from the poles), 5 longitudes, h from −6 200 km to 1e8 m | mpmath | lat 4e-15 rad; lon 2επ; h 8ε·max(\|r\|, a) | lat **4.4e-16** rad; lon 1.1e-16; h **1.49e-8 m** (0.198 of tol) | pass |
| Geodetic → ECEF vs 40-digit evaluation of the closed form (same 1 020 inputs) | mpmath | 8ε(N + \|h\|) | 1.67e-8 m (0.123 of tol) | pass |
| NED rows vs construction from the ellipsoid normal (`∇(x²/a²+y²/a²+z²/b²)`); also checks that geodetic lat is the normal angle; 45 points incl. 1e-6 rad from the pole | geometry | 1e-14 | 2.4e-16 | pass |
| ECEF → geodetic adversarial (r just above or below 50 km, 1e15, 1e300, f64::MAX, inf, NaN, polar axis) | no panic; Ok ⇒ finite and reproduces the point to 1e-12 rel | — | Ok cases reproduce the point; f64::MAX → `NoConvergence`; inf/NaN → `InvalidInput`; < 50 km → `OutOfDomain` | pass |
| Wind/stability DCMs vs Stevens `C_wb = [[cαcβ, sβ, sαcβ], [−cαsβ, cβ, −sαsβ], [−sα, 0, cα]]` | hand expansion | 4e-15 | 0 | pass |
| Aero-angle signs through the attitude chain: nose 5° up in level flight → α = +5°; nose 4° left of velocity → β = +4°; wind from the east on a north-flying aircraft → β = atan2(10, 50) > 0 | geometry and conventions | 1e-15 | pass | pass |
| `quat_from_array([1e200,0,0,0])`; `aero_angles([1e200,1e200,0])` | finite input | must be Ok and finite | Err; Ok(inf) | **D1, D3** |

**Conventions verified.**
- Hamilton product, scalar-first, and q represents body→NED (`C_nb`).
- 3-2-1 sequence: `C_nb = Rz(ψ)Ry(θ)Rx(φ)`.
- Quaternion kinematics sign and ordering: `q̇ = ½ q⊗ω_b`, body rates post-multiplied.
- Euler-rate kinematics.
- `C_ne` rows N/E/D. D is the inward ellipsoid normal.
- `C_wb = R3(β)R2(−α)`.
- α > 0 with the relative wind from below; β > 0 with the wind from the right.

## 3. Integration (`verify_integrate.rs`)

| Check | Independent reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| DP 5(4) Butcher order conditions, **exact rationals** parsed from `integrate.rs`: all 17 trees ≤ order 5 for b; order 4 for b̂; b̂ fails order 5; b fails order 6; row sums = c; FSAL row 7 = b | rooted-tree generator (Python `Fraction`) | exact (0) | all residuals 0; flags true | pass |
| Dense output: continuous order-4 conditions `Σ b_i(θ)Φ_i(t) = θ^ρ/γ(t)` identically in θ (8 trees), and b(1) = b | same, exact | exact | 0 | pass |
| DP5 run as a fixed-step method (all steps accepted), y′ = y cos t and y′ = −2ty², h = 0.2 … 0.025: observed order at step ends | exact solutions | finest pair ∈ [4.6, 5.4] | 5.097 / 5.273 | pass |
| Same, dense output at mid-steps | exact solutions | ≥ 4.5 (order-3 interpolant → ≈ 4) | 5.046 / 4.960 | pass |
| Dense output at θ = 0 and θ = 1 returns y_old / y_new | identity | 8ε·e | 1.78e-15 | pass |
| PI controller on exp(sin t), t ∈ [0, 20], rtol 1e-4 … 1e-10: steps ≤ h_max, step ratio ≤ 10.1, ends exactly at t_end, n_rhs = 2 + 6·attempts, error ≤ 100·rtol | exact solution | as listed | max err 1.27e-4, 4.78e-6, 3.76e-8, 4.13e-10; max ratio 5.08; rejected 3/14/16/19 | pass |
| `dopri5_at_times` (50 times, rtol = atol = 1e-10) | exact solution | 100·1e-10·e | 1.17e-9 | pass |
| Finite-time blow-up y′ = y² to t = 2 | must be Err near t = 1 | window (0.9, 1 + 1e-3]* | `StepSizeUnderflow { t: 1.0000002384 }`, y still positive (≈ 7e13), so it did not step across the pole | pass |
| NaN RHS, t0 = 1 | Err within 5 000 evaluations | — | `StepSizeUnderflow` after 128 | pass |
| NaN RHS, t0 = 0 | Err within 5 000 evaluations | — | 600 002 evaluations | **D5** |
| NaN in `t_eval` | `InvalidInput` | — | was Ok with zero rows | **D2, fixed** |
| `integrate_fixed` with 1e300 requested steps | `InvalidInput` | — | starts stepping | **D6** |
| RK4 / Heun / Euler observed order on y′ = y cos t (h = 0.01 → 0.005) | exact solution | [3.8, 4.2] / [1.9, 2.1] / [0.9, 1.1] | 4.028 / 2.014 / 1.002 | pass |

\* **Spec correction.** The first version required t ≤ 1.0. That ignored that the *numerical*
solution's blow-up time is shifted by the O(rtol) global error. The measured shift is 2.4e-7 at
rtol 1e-6, the state stayed positive, and there was no step across the singularity, so the
original bound was wrong, not the integrator.

## 4. Quadrature (`verify_quadrature.rs`)

| Check | Independent reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| GL nodes, n ∈ {1,2,3,4,5,7,8,10,16,20,33,64,100,128,257,500,1000} | mpmath 40-digit Newton | \|Δx\| ≤ 2e-15 | ≤ **1.1e-16** for every n | pass |
| GL weights, same n | mpmath | rel ≤ 1e-14 + 2e-15·2\|x\|/(1−x²) | ratio to tol ≤ 0.34 for n ≤ 257; **1.034** (n = 500), **1.035** (n = 1000); max rel near ±1: 8.2e-12 at n = 1000, within the conditioning term | **D7** (ignored) |
| Σw = 2 | exact | n·4ε | ≤ 3.6e-15 | pass |
| GL ∫₋₁¹ eˣ, n = 8 … 1000 | e − 1/e | n·ε relative | ≤ 3.8e-16 | pass |
| K15 abscissae and weights, extracted from public `gk15` by indicator probing | 40-digit solution of the 12 symmetric moment equations (degree ≤ 22); residual 1e-41 | rel 7e-16 (16-digit QUADPACK literals) | **2.2e-16** | pass |
| G7 weights at XGK[1,3,5,7]; zero G7 weight on Kronrod-only nodes | mpmath GL-7 | rel 7e-16 | 2.0e-16 | pass |
| Degree of exactness: K15 exact for x^k, k ≤ 22, not 24; G7 exact for k ≤ 13, not 14 | analytic | 1e-15 | errors on x^24 = 5.7e-9; on x^14 = −1.85e-4 | pass |
| Adaptive GK reliability (√x, ln x, 1/√x, peak 1/(x²+1e-4), cos 100x, step at 1/3, \|x−0.3\|, reversed limits): actual error ≤ estimate, and estimate ≤ requested tolerance | analytic integrals | as stated | e.g. 1/√x: err 1.20e-10 ≤ est 1.94e-10; step: 1.13e-11 ≤ 4.67e-11; peak: 5.7e-14 ≤ 1.3e-8 | pass |
| Adversarial: ∫1/x on [0,1] → Err (NoConvergence, 500 intervals); NaN integrand; a = b without evaluation; NaN/negative/zero tolerances; infinite or NaN limits; n = 0 and n > 1000 | contract | — | all as specified (see doubt 4 for the message) | pass |

## 5. Roots (`verify_roots_numdiff.rs`)

| Check | Independent reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| Brent vs bisection oracle for 9 functions × xtol {1e-6, 1e-12, 1e-300}: cos x − x, Wallis cubic, triple root, x^(1/9), step discontinuity, root 1e-300, reversed bracket, tanh³ flat-steep, 1e8 scale | bisection to an exhausted bracket | 4ε\|root\| + xtol + ε\|x*\| | e.g. triple root 4.3e-14 (123 iterations); step 3.0e-13 (40); 1e8 scale 2.98e-8 = 1 ulp | pass |
| Brent edge cases: root at an endpoint (incl. −0.0), both endpoints roots, a = b, xtol ≤ 0 / NaN, infinite endpoint, NaN inside the bracket → `InvalidInput`, max_iter 0 | contract | — | as specified | pass |
| Damped Newton and LM on Rosenbrock, Powell badly scaled, Powell singular (J singular at the root), helical valley, a rank-deficient consistent system, and √x with a NaN region | recomputed ‖r(x)‖ | ≤ 1e-10 | all converge; worst 7.85e-11 (Powell badly scaled, Newton, 53 iterations; LM 139 iterations) | pass |
| No real root (x² + 1) and an inconsistent singular system → `NoConvergence`; bad x0 / options → `InvalidInput` | contract | — | as specified | pass |
| Wrong-shape user Jacobian | `InvalidInput`, no panic | — | panicked | **D4, fixed** |

The helical-valley residual originally used `atan2/(2π)`, whose branch cut passes through the
start point. That was a test bug. It was replaced by the Moré–Garbow–Hillstrom definition before
the results were recorded.

**LM damping logic.** It uses Marquardt scaling `μ·max(diag(JᵀJ), 1e-12·max diag)`, μ×10 on
failure and ÷10 on success, and accepts a step only on a strict decrease. It handled the singular
and rank-deficient cases, the no-root stationary point and the NaN region without failure.

## 6. Numerical differentiation (`verify_roots_numdiff.rs`)

| Check | Reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| Step rule: h > 0, `(x+h)−x == h` exactly, and h / (ε^(1/3)·max(\|x\|,1)) ∈ [0.5, 2] for x ∈ {0, −0, 1e-300, …, ±1e300} | definition | exact | pass | pass |
| Central derivative of exp(x/50), x ∈ [−20, 1e3] | a-priori bound h²\|f‴\|/6 + ε\|f\|/h + \|f′\|ε\|x\|/h | 2 × bound | worst error/bound = 0.982 | pass |
| Gradient, Hessian, Jacobian (3×3 and non-square 3×2) vs analytic | analytic | 1e-9 / 2e-7 / 1e-9 | 1.96e-11 / 7.75e-9 / 3.21e-11 | pass |
| sin at x = 1e6 | — | (probe only) | error 0.97 with h = 6.06 | doubt 2 |

## 7. Interpolation (`verify_interp.rs`)

| Check | Independent reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| Natural cubic spline vs dense-LU M-form spline; 5 random non-uniform data sets, 20 knots, spacing ratio ≈ 50 | oracle in test | 1e-12·max\|y\| (= 5e-12) | ≤ 2.1e-14 | pass |
| Natural end conditions S″ = 0 and C² continuity, from the node slopes (Hermite algebra) | analytic | 1.2e-7 (scaled by 1/min h²) | 1.5e-13 | pass |
| PCHIP on adversarial data (slopes 1e-10 … 1e10): monotone (1e5 samples), exactly flat on a flat segment, zero slope at an extremum, C¹ at knots | properties | decrease ≤ 2e-6; exact; exact; jump ≤ probe allowance† | 4.4e-16; exact; exact; ratio 1.000 | pass |
| GridInterp 1–4-D, non-uniform, interior and Linear-extrapolated points vs nested-lerp oracle; Clamp = evaluation at the clamped point; every knot (incl. last) bit-exact | oracle in test | 1e-13 relative | 5.9e-16; bit-exact | pass |
| NaN queries (any coordinate), wrong arity, ±inf with Clamp, construction validation (empty, 1 point, repeated or decreasing, NaN/inf, length mismatch, 9 axes), exact ends with `Error` mode | contract | — | as specified | pass |
| ±inf query with Linear extrapolation | Err or non-NaN | — | Ok(NaN) | **D8** |
| Axis [−1e308, 1e308] | Err or correct value | — | returns y₀ | **D9** |

† **Test correction.** The first C¹ check ignored how far the probe point itself moves the
derivative (|S″|·δh on a 1e10-slope cell) and the rounding of the probe abscissa. Both were test
bugs. The corrected allowance is `6δ(|Δ| + max|d|)`, derived from the Hermite S″ bound, using the
δ actually realised in f64. The bound is attained exactly where d = 0, which gives the ratio 1.000.

## 8. Constants and units (`verify_constants_units.rs`)

| Check | Reference | Tolerance | Measured | Verdict |
|---|---|---|---|---|
| FT, INCH, NMI, MILE, KNOT, FPM, LBM, LBF, SLUG, PSI, PSF, HP, US_GALLON, RANKINE, FT2, SLUG_FT2, G0, DEG, HOUR | exact definitions (0.3048 m, 0.45359237 kg, 9.80665 m/s², 550 ft·lbf/s, 231 in³), evaluated in u128 integer arithmetic | 2 ulp relative | max 1.48e-16 | pass |
| WGS 84 internal consistency: b, e², Somigliana k vs a, b, γe, γp | algebra | k: 1.1e-10 | Δk = 6.0e-12 | pass |
| WGS 84 values vs TR8350.2 | primary source | — | **not verified** (source unavailable) | doubt 1 |

---

## 9. Recommended status per module

| Module | Recommendation | Reason |
|---|---|---|
| `rotation` | **numerically verified** | Conventions, kinematics and the gimbal-lock behaviour are verified independently. D1 (extreme magnitude) is minor and open. |
| `frames` | **numerically verified** (geodetic/NED/wind/aero angles) | WGS 84 inverse agrees with 40-digit reference to 4.4e-16 rad and 1.5e-8 m over −6 200 km … 1e8 m. D3 minor open. The constant values remain only *implemented* until checked against TR8350.2. |
| `integrate` | **numerically verified** for the DP5 / RK formulas; overall **implemented** until D5 and D6 are fixed | Tableau and dense output are verified exactly; observed orders are 5.0–5.3 and 4.96–5.05. D2 is fixed. D5 and D6 are input-robustness gaps. |
| `quadrature` | **numerically verified** | GL nodes are within 1.1e-16 of the 40-digit reference, and the Kronrod constants within 2.2e-16. D7 is an accuracy note with no effect on integrals. |
| `roots` | **numerically verified** (with `1961b75`) | Brent meets its stated bound on pathological cases. Newton/LM solve the standard set. D4 is fixed. |
| `interp` | **numerically verified** for in-range evaluation; overall **implemented** until D8 and D9 are fixed | Spline and multilinear match independent oracles to 1e-14 or better. Edge-case input handling has two minor gaps. |
| `numdiff` | **numerically verified** | Error stays within the a-priori bound. The docs should state the length-scale assumption (doubt 2). |
| `units` | **numerically verified** | Exact definitions are reproduced to ≤ 1.5e-16. |
| `constants` | **implemented** | Internally consistent; the primary-source check is outstanding. |

No module qualifies as *benchmark validated*. That status needs comparison with published data
or an established implementation, and this review did not do that.

---

## Re-check of #24 (independent reviewer, 2026-12-10)

Scope: PR #24 (`fix/core-edge-cases`, head `9643c42`) after merging `origin/main`. main's
`aeroforge-core` tree equals the PR base, so the merge took the PR side for the core code.
Platform: rustc 1.100.1, macOS arm64. Oracle: mpmath 50–60 digits
(`uv run --with mpmath python`). The scratch harness linked the PR crate and the `origin/main`
crate into identical release binaries and compared their outputs.

### Tests unchanged
`git diff origin/main -- crates/aeroforge-core/tests` shows only the removal of the 7
`#[ignore = "defect …"]` lines. No assertion, input or tolerance changed. All 7 tests pass.
`scripts/check.sh --fast` passes: fmt, clippy, cargo test, ruff and pytest (51 passed).

### Per defect
| ID | Verdict | Evidence |
|---|---|---|
| D1 | fixed | `[1e200,0,0,0]` → `Ok(1e200)`, normalised to `[1,0,0,0]`. `[MAX,MAX,0,0]` → `InvalidInput("… norm = inf")`. For ordinary magnitudes, see D11. |
| D3 | fixed | `[1e200,1e200,0]` → `V = 1.414213562373095e200`. `[MAX,MAX,0]` → `OutOfDomain("airspeed magnitude … exceeds f64::MAX")`. |
| D5 | fixed, no accuracy change | NaN RHS at t0 = 0 → `StepSizeUnderflow{t:0}` after 272 RHS evaluations (was 600 002). Dopri5 ran 25 times on the main and PR builds: harmonic oscillator on [0,20] and on [−3,7]; Van der Pol with μ = 10 and μ = 100 (stiff-ish); Prothero–Robinson with λ = 1e3. Each problem ran at rtol 1e-4…1e-12. Final states and accepted/rejected/RHS counts are **bit-identical** to main. Example errors: oscillator 7.4e-13 and Prothero–Robinson 1.6e-13 at rtol 1e-12. The convergence tests are unchanged: DP5 orders 5.10–5.80 (end) and 4.89–5.10 (dense); RK4 4.03. The ε²·span floor only acts below 5e-32·span. |
| D6 | fixed | `h_max = 1e-300` → `InvalidInput("integrate_fixed would need 9.99e299 steps (> 2^53); increase h_max")`. On main the same call never returns. |
| D7 | fixed as specified | See the table below. Nodes are correctly rounded, and the arithmetic of every weight is within ½ ulp. The residual node-conditioning error near ±1 is D10. |
| D8 | fixed | `Interp1` (Linear, NaturalCubic, Pchip) with Linear extrapolation: ±inf query → `OutOfDomain`. Overflowing finite extrapolation → `OutOfDomain`. Clamp with an inf query → `Ok(end value)`. `GridInterp`: inf coordinate → `OutOfDomain`; overflowing result → `OutOfDomain`. |
| D9 | fixed | `[-1e308, 1e308]` → `InvalidInput("… axis span inf overflows f64")` for both `Interp1` and `GridInterp`. `[-8e307, 8e307]` is still accepted: midpoint 0.5 (exact), and Linear extrapolation to f64::MAX gives 1.62356 (exact 1 + (MAX − 8e307)/1.6e308). |

### D7: double-double Gauss–Legendre
Error-free transformations, reviewed line by line:
- `two_sum` is Knuth's 6-flop TwoSum.
- `quick` is Dekker's FastTwoSum and needs |a| ≥ |b|. That precondition holds at every call site, because it is applied to (sum, error) pairs.
- `two_prod` is `p = a·b`, `e = fma(a, b, −p)`, which is exact barring over/underflow. Arguments are bounded by |x| ≤ 1 and k ≤ 1000.
- `add` is the accurate (IEEE-style) double-double sum. `mul`, `mul_f` and `div` (three-quotient) are the standard QD-library forms.

All of these are correct.

Comparison with an independent 50-digit mpmath computation (Newton on Bonnet's recurrence to
1e-45; n = 5 also checked against the closed form). ulp = ulp of the exact value. Relative
weight error is max |w − w*|/w*.

| n | node err PR / main (ulp) | weight err PR / main (ulp) | PR weight vs formula at its own f64 node (ulp) | max rel weight err PR / main | \|Σw − 2\| PR |
|---|---|---|---|---|---|
| 2 | 0.30 / 0.30 | 0 / 1 | 0.26 | 3e-51 / 2.2e-16 | 0 |
| 5 | 0.26 / 0.26 | 2.91 / 3.09 | 0.39 | 3.4e-16 / 3.6e-16 | 0 |
| 20 | 0.37 / 0.64 | 29.9 / 41.9 | 0.49 | 5.9e-15 / 8.3e-15 | 0 |
| 100 | 0.47 / 0.59 | 1.1e3 / 791 | 0.50 | 1.6e-13 / 1.2e-13 | 2.2e-16 |
| 500 | 0.50 / 1.50 | 2.1e4 / 4.0e4 | 0.50 | 2.4e-12 / 4.5e-12 | 0 |
| 1000 | 0.50 / 3.95 | 1.45e5 / 7.2e4 | 0.50 | 1.65e-11 / 8.2e-12 | 2.2e-16 |

The double-double arithmetic does what it claims: nodes are correctly rounded (≤ 0.50 ulp, max
|Δx| 5.5e-17), and each weight is within 0.50 ulp of the exact formula evaluated at the
returned node. The interior error that D7 reported is gone.

### New defects
| ID | Severity | Location | Defect | Test | Status |
|---|---|---|---|---|---|
| D10 | minor (accuracy) | `src/quadrature.rs` (weight after Newton) | Weights are evaluated at the **rounded** f64 node. At a root, d ln w/dx = −2x/(1−x²), so the ½-ulp node rounding is amplified next to ±1. The result is up to **1.65e-11 relative (1.45e5 ulp) at n = 1000**, twice main's 8.2e-12, because main's node errors partly cancelled. The rustdoc claim "correctly rounded to within a few ulp" was false. It is now corrected in rustdoc and core.md. No effect on integrals (∫eˣ ≤ 7.6e-16), and the existing conditioning-aware test passes (ratio 0.028). | `v_quad_gauss_legendre_weights_correctly_rounded` (ignored, rel ≤ 2ε vs 40-digit ref; measured 1.65e-11) | **fixed** (coordinator commit on `fix/core-edge-cases`, verifier's prototype applied verbatim; D10 test un-ignored, max relative weight error vs 40-digit reference = 0 for every reference n). Original suggestion: `δ = (p/dp).hi`, then `w = w0·(1 + 2xδ/(1−x²))`, where w0 is the double-double weight. Second-order term ≈ 1e-22. With it, weights are ≤ 0.50 ulp vs mpmath for n ∈ {2,5,20,100,500,1000}, every reference weight in tests/data is reproduced exactly (rel err 0), all 7 quadrature tests pass, and the D10 test passes. |
| D11 | minor (regression) | `src/rotation.rs` `normalize_quat`, `src/frames.rs` `aero_angles` | The D1/D3 fixes used chained `hypot` for **all** inputs. Over 20 000 ordinary-magnitude samples (components 1e-3…1e6) against a 60-digit oracle: \|q\| differs from main by up to 2 ulp (5 202 samples differ) and normalised components by up to 3 ulp (18 536 differ); V by up to 2 ulp (4 463 differ). Accuracy is also worse: max 1.77 vs 1.29 ulp for \|q\|, 2.61 vs 2.04 for q̂, and 2.0 vs 1.32 for V. Angles α and β are unchanged. This fails the "≤ 1 ulp change for ordinary magnitudes" criterion. | `v_norms_ordinary_magnitudes_use_plain_euclidean_norm` (bit-identical to √Σx²; fails at `9643c42`) | **fixed** (`98114d0`): the plain √(Σx²) is used when Σx² is a finite normal number, and `hypot` only on overflow/underflow. The harness output for these 20 000 samples and all 25 ODE runs is now bit-identical to main. D1/D3 tests still pass. |

### Error paths and panics
Every new error is a typed `CoreError` whose message names the offending value. No panic is
reachable through the changed code. `validate_axis` indexes `x[len−1]` only after the
`len ≥ 2` check. Infinite and NaN steps are handled by `h.is_nan() || h < h_min`.

Observations (no test, not blocking):
1. A Dopri5 span that overflows (e.g. `[-1e308, 1e308]`) makes the ε²·span floor infinite, so the call returns `StepSizeUnderflow{t:t0}` immediately. An `InvalidInput("span overflows")` would be clearer.
2. A NaN right-hand side is still reported as `StepSizeUnderflow` rather than as a non-finite derivative. This behaviour predates the PR.
3. `MAX_FIXED_STEPS` = 2^53 still admits ~1e15-step calls. That is a usability limit, not a correctness issue.

### Recommendation
Merge-ready after D11's fix (`98114d0`, included in this branch). D10 has since been fixed with the first-order root correction; `quadrature` weights are correctly rounded for every tested n.
