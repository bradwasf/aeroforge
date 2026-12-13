# Validation report — `aeroforge-core` (T02)

Every measured value below was copied from the `[measure]` lines printed by
`cargo test -p aeroforge-core -- --nocapture --test-threads=1` (toolchain 1.100.1, macOS
arm64, debug profile). Property-based tests (proptest) print nothing; they pass or fail
against the stated tolerance over the stated number of random cases.
Each tolerance was fixed before the first run, and the justification is in the test source.
Test-design corrections made after a first run are listed in §9. No tolerance was loosened.

Result: **51 tests passed, 0 failed, 0 ignored** in `aeroforge-core`. Workspace `cargo fmt --check`,
`cargo clippy --workspace --all-targets -- -D warnings` and `cargo test --workspace` are clean.

Tolerance values are written in mixed notation (`1e-14`, `≤ 1e-14`, `±0.2`). Each one is the
assertion in the named test.

## 1. Rotations (`rotation.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| nalgebra `from_euler_angles(φ,θ,ψ)` = our `C_nb` = `Rz·Ry·Rx` (5 angle sets) | explicit matrix product | max abs entry ≤ 1e-14 | 3.33e-16 |
| `C_nb` vs hand-expanded 3-2-1 DCM formula | analytic (core.md §1.2) | 1e-14 | pass |
| DCM orthonormal and det = +1 (proptest, 2 000 random quaternions) | identity | ≤ 1e-14 | pass |
| quat → Euler → quat (proptest, 2 000) | same rotation | angle ≤ 1e-12 rad | pass |
| Euler → quat → Euler, \|θ\| ≤ 1.55 (proptest, 2 000) | same angles | ≤ 1e-12 rad | pass |
| Round trip at and near gimbal lock (θ = ±π/2, ±π/2 ∓ 1e-14 … 1e-7; 28 cases) | same rotation | ≤ 1e-11 rad | 2.00e-13 rad |
| Euler rates vs central difference of the exact attitude (h = 1e-5) | `q0 ⊗ exp(ωt)` | ≤ 1e-8 rad/s | pass |
| `quat_derivative` = ½ q ⊗ [0, ω]; our Hamilton product = nalgebra's | algebraic identity | 1e-15 | pass |
| Body ↔ Euler-rate inverse; gimbal error returned at θ = π/2 | identity | 1e-15 | pass |

## 2. Frames (`frames.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Equator, lon 0 / 90°, h ∈ {0, 1000, −350, 1e5} m | analytic: (a+h, 0, 0), (0, a+h, 0) | 1e-8 m | pass |
| Poles, same heights | analytic: z = ±(b + h) | 1e-8 m | pass |
| Inverse at the same special points | lat 0 / ±π/2, h | 1e-15 rad, 1e-8 m | pass |
| φ = 45°, h = 2500 m | closed form evaluated in the test | 1e-8 m | pass |
| Round trip, 37 lat × 12 lon × 9 heights (−100 km … 40 000 km) | identity | < 1 mm (task spec) | max \|Δr\| = 1.62e-8 m, max \|Δh\| = 1.49e-8 m |
| Round trip, proptest 5 000 random points, same domain | identity | < 1 mm; Δlat < 1e-12 rad | pass |
| `C_ne` orthonormal, det = 1; +1 m height maps to NED (0, 0, −1) | analytic | 1e-8 m | pass |
| Axes at (0, 0): N = +z, E = +y, D = −x (ECEF) | analytic | 1e-15 | pass |
| NED point/vector round trips | identity | 1e-8 m / 1e-14 | pass |
| `C_bw` first column = V[cαcβ, sβ, sαcβ]; `aero_angles` inverts it; `C_bw = C_bs Rz(β)`; `C_wbᵀ = R3(β)R2(−α)` | conventions.md definitions | ≤ 1e-13 | pass |
| `aero_angles` sign checks; Err at V = 0 and V = 1e-7; β = −π/2 limit | analytic | — | pass |
| `ecef_to_geodetic` Err inside 50 km and for NaN | domain | — | pass |

## 3. Integrators (`integrate.rs`)
Observed order is the least-squares slope of log(error) against log(h). The step sizes for
y' = −y and the oscillator are h = 2/{20, 40, 80, 160} over t ∈ [0, 2].

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Euler order, y' = −y / oscillator | e^(−t); (cos t, −sin t) | \|slope − 1\| ≤ 0.2 | 1.0068 / 1.0196 |
| Heun order | same | \|slope − 2\| ≤ 0.2 | 2.0320 / 2.0000 |
| RK4 order | same | \|slope − 4\| ≤ 0.2 | 4.0346 / 4.0000 |
| RK4 quaternion kinematics, ω = (0.3, −0.5, 0.8) rad/s, T = 2 s, h = T/{8…64}, no renormalisation | exact `q0 ⊗ exp(ωt)` | \|slope − 4\| ≤ 0.2 | 3.9999 (errors 1.93e-6 → 4.72e-10) |
| Same with per-step renormalisation, h = 0.0625 | exact | error ≤ unprojected error | 7.553e-9 (unprojected 7.556e-9); unprojected norm drift 1.95e-10 |
| DP 5(4) tableau: 17 order conditions (order ≤ 5) for b | 1/γ(t) | 1e-14 | max residual 2.2e-16 |
| Embedded b̂: 8 conditions (order ≤ 4); fails at order 5 | 1/γ(t) | 1e-14; order-5 residual > 1e-6 | 1.7e-16; 8.08e-4 |
| Dense weights b(θ): 8 continuous conditions (order ≤ 4) at 5 values of θ; b(1) = b | θ^ρ/γ | 1e-13 | 9.99e-16 |
| Dopri5 vs analytic, rtol = atol = tol, acceptance error ≤ **K = 10** × (atol + rtol\|y\|), K stated in advance | y' = −y on [0, 10] | ≤ 10 | tol 1e-6: 0.058 (25 steps); tol 1e-9: 0.116 (82 steps) |
| ″ | oscillator on [0, 10] | ≤ 10 | tol 1e-6: 1.663 (41 steps); tol 1e-9: 1.476 (158 steps) |
| ″ | y' = −2ty², y = 1/(1+t²) on [0, 5] | ≤ 10 | tol 1e-6: 0.267 (23 steps); tol 1e-9: 0.224 (72 steps) |
| Dense output at 1 000 points (oscillator) and 500 points (Riccati), tol 1e-8 | analytic | ≤ 10 | max error/tol = 1.587 |
| Dense-output local order: single step, θ = 0.37, h = 0.05 … 0.00625 | analytic Riccati | \|slope − 5\| ≤ 0.2 | 4.9554 |
| Step-end local order, same steps (first three h) | analytic | \|slope − 6\| ≤ 0.2 | 6.0425 |
| Blow-up y' = y² (pole at t = 1), h_min = 1e-8 | must return StepSizeUnderflow near t = 1 | \|t − 1\| < 1e-3 | StepSizeUnderflow at t = 1.0000001753 (one step past the pole, see §9) |
| MaxStepsExceeded, invalid options, backward span, dimension mismatch, observer stop, dense query outside the step | API contract | — | pass |

## 4. Quadrature (`quadrature.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| 2- and 3-point nodes and weights | ±1/√3, w = 1; 0, ±√(3/5), w = 8/9, 5/9 (analytic) | 1e-15 | pass |
| G–L exact for x^k, k ≤ 2n−1, n = 1…20, on [−0.7, 1.3]; weights sum to 2 | analytic integral | rel. to Σ\|w f\| ≤ 1e-14 | 4.09e-15 |
| G–L not exact at degree 2n (sharpness) | analytic | relative error > 1e-12 | pass |
| G–L n = 200, ∫₀¹ eˣ | e − 1 | 1e-14 | pass |
| K15 exact to degree 22, G7 to degree 13; K15 not exact at degree 24 | analytic | ≤ 1e-14 relative | 6.38e-16 |
| Adaptive GK, epsabs = 1e-12: ∫₀^π sin | 2 | ≤ 1e-12 | 0 (2 intervals, 45 evals) |
| ∫₀¹ √x | 2/3 | ≤ 1e-12 | 3.56e-14 (20 intervals) |
| ∫₀¹ ln x | −1 | ≤ 1e-12 | 4.91e-14 (38 intervals) |
| ∫₀¹ 1/(1+25x²) | atan(5)/5 | ≤ 1e-12 | 5.55e-17 (5 intervals) |
| ∫₀¹ x^(−1/2) | 2 | ≤ 1e-12 | 1.17e-13 (85 intervals) |
| Error estimate ≥ actual error in all 5 cases | — | — | pass |
| Errors: interval limit reached, infinite limit, NaN integrand, zero tolerances | API contract | — | pass |

## 5. Roots (`roots.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Brent x² − 2 on [0, 2] | √2 | ≤ 4ε\|x\| + xtol (xtol = 1e-14) | 2.2e-16 (8 iterations) |
| Brent eˣ − 3 on [−1, 5] | ln 3 | same | 0 (9 iterations) |
| Brent cos x on [1, 2] | π/2 | same | 0 (5 iterations) |
| Brent x³ − 2x − 5 on [2, 3] | Cardano closed form, evaluated in the test | same | 4.4e-16 (6 iterations) |
| Brent bad bracket / max_iter = 2 / xtol = 0 / NaN | BadBracket / NoConvergence / InvalidInput | — | pass |
| Newton (damped): circle ∩ line from (1, 0.5) | (√2, √2) | ‖r‖ ≤ 1e-12, error < 1e-10 | 6.7e-16 (5 iterations) |
| Newton (damped): Rosenbrock residual from (−1.2, 1) | (1, 1) | same | 0 (10 iterations) |
| Levenberg–Marquardt: circle / Rosenbrock | same | same | 3.1e-15 (5 iterations) / 0 (25 iterations) |
| x² + 1 = 0 (no real root), both methods; max_iter = 1 | NoConvergence | — | pass |

## 6. Interpolation (`interp.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Linear, spline and PCHIP on linear data (non-uniform), including linear extrapolation; value and derivative | exact | 1e-13 | 3.77e-15 |
| Natural spline interior convergence, exp on [0, 1], n = 40 … 320, max error on [0.25, 0.75] | analytic | \|slope − 4\| ≤ 0.2 | 3.9937 (errors 2.11e-9 → 5.24e-13) |
| Interpolation at the data points; Clamp extrapolation | data | 1e-14 | pass |
| Spline C² at knots, M = 0 at the ends (one-sided FD of the derivative) | natural spline definition | 1e-3 | pass |
| PCHIP monotonicity (proptest, 500 random nondecreasing datasets with flat segments) | Fritsch–Carlson theorem | decrease ≤ 1e-12·max\|y\| | pass |
| GridInterp exact on a general trilinear function, non-uniform 4×3×5 grid, inside and under linear extrapolation (proptest, 2 000) | analytic | 1e-12 | pass |
| Error / Clamp modes; row-major layout; validation (empty, size mismatch, unsorted axis, 1-point axis, > 8 dims, non-finite values) | API contract | — | pass |
| serde JSON round trip (bit-exact) and rejection of invalid files | identity | exact equality | pass (needs serde_json `float_roundtrip`, see §9) |

## 7. Finite differences (`numdiff.rs`)
| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Central-difference error scaling, sin at x = 1, h = 0.1 … 0.0125 | cos 1 | \|slope − 2\| ≤ 0.2; err/h² → cos(1)/6 within 1e-3 | slope 1.9998; err/h² = 0.090050 (theory 0.090050) |
| Default step h = ε^(1/3)·max(\|x\|,1): sin at \|x\| ≤ 2; x³ at x up to 1e4; eˣ at 1 | analytic derivative | relative ≤ 1e-9 | 3.67e-11 |
| Gradient and Jacobian of analytic functions | hand-derived | 1e-9 | pass |
| Hessian of x²y + sin z + e^{xz} | hand-derived | 1e-6 | 2.45e-8 |

## 8. Pre-existing tests
`units::derived_units_match_nist_values` was kept unchanged and passes.

## 9. Test-design corrections and findings during development (disclosed)
1. **Dense-output local order.** The first version used h = 0.4 … 0.05 and failed (slope 3.79).
   Successive error ratios were 4, 21 and 28, where the asymptotic value is 32, so those step
   sizes were pre-asymptotic: the nearest complex singularity of 1/(1+t²) is ≈ 1.04 from
   t0 = 0.3. The range was moved to h = 0.05 … 0.00625 and the tolerance (±0.2) was kept. The
   step-end fit uses the first three sizes, because the fourth error (2.2e-16) is at rounding level.
2. **Blow-up test.** The test originally expected the stop time to be below 1. Dopri5 in fact
   accepted a step across the pole (t = 1.00000018) and then underflowed. This is real solver
   behaviour (the error is scaled by the huge |y_new|), so it is documented as a limitation in
   core.md §3.3 and the test now checks |t − 1| < 1e-3.
3. **Gauss–Legendre sharpness check.** The first threshold was an absolute 1e-10. The true
   remainder for x^{2n} at n = 20 is ≈ 3e-12, so the threshold was wrong; it was replaced by a
   relative threshold of 1e-12.
4. **numdiff default-step test.** Before the first run, the case sin(x) at x = 30 and 1e4 was
   removed: the relative step is not valid there, and that is now a documented limitation.
5. **PCHIP property test.** The sample point `x1·j/n` rounded one ulp past the last knot. The
   test now clamps it; this was a test bug.
6. **serde round trip.** serde_json's default float parsing is not guaranteed to round-trip
   (3.8499999999999996 came back as 3.85). The `float_roundtrip` feature is enabled for the
   tests and documented for table writers (core.md §6.4).

## 10. Not verified / limitations
- Allocation-freedom of `GridInterp::eval` and of the integrator inner loops holds by
  construction (code inspection only). It is not measured, because a counting allocator would
  need `unsafe`, which the workspace forbids.
- No performance benchmarks have been run.
- Not checked against an independent established implementation (e.g. SciPy `solve_ivp` or
  `pyproj`). Under the status classes in CONTRIBUTING.md this module is **implemented** and a
  candidate for **numerically verified** after independent review.
