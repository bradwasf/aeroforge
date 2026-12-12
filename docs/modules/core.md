# `aeroforge-core` — math foundations

Status claimed by the implementer: **implemented** (unit, property and convergence tests pass;
independent review pending). Measured results: [`validation/reports/core.md`](../../validation/reports/core.md).

Conventions (units, frames, quaternion, Euler sequence) are those of
[`docs/conventions.md`](../conventions.md) and are not repeated here. All quantities SI, angles rad.

Source policy: only SciPy `rk.py` and QUADPACK `qk15.f` were consulted for this module
(see `SOURCES.md` [SCIPY-RK], [QUADPACK-QK15]). Classical algorithm references named below
(Brent 1973, Fritsch & Carlson 1980, Dormand & Prince 1980, Shampine 1986) identify the
algorithms but were **not** re-read; every transcribed constant and every derived formula is
verified by an independent test (order conditions, exactness, analytic solutions, round trips).

---

## 1. Rotations (`rotation.rs`)

### 1.1 Elementary rotations
Active (rotate a vector by +a, right-hand rule):
`Rx(a) = [[1,0,0],[0,c,−s],[0,s,c]]`, `Ry(a) = [[c,0,s],[0,1,0],[−s,0,c]]`,
`Rz(a) = [[c,−s,0],[s,c,0],[0,0,1]]`. Passive (frame change, Stevens–Lewis `R1,R2,R3`) are the
transposes: `frame_rot_*(a) = rot_*(a)ᵀ = rot_*(−a)`.

### 1.2 Euler 3-2-1 → quaternion / DCM
`C_nb = Rz(ψ) Ry(θ) Rx(φ)`; multiplied out:

```
C_nb = [ cθcψ   sφsθcψ − cφsψ   cφsθcψ + sφsψ
         cθsψ   sφsθsψ + cφcψ   cφsθsψ − sφcψ
         −sθ    sφcθ            cφcθ          ]
```

The quaternion is `q = q_z(ψ) ⊗ q_y(θ) ⊗ q_x(φ)` with `q_axis(a) = [cos(a/2), sin(a/2)·axis]`.
Expanding the two Hamilton products with half angles (c· = cos(·/2), s· = sin(·/2)):
`q0 = cφcθcψ + sφsθsψ`, `q1 = sφcθcψ − cφsθsψ`, `q2 = cφsθcψ + sφcθsψ`, `q3 = cφcθsψ − sφsθcψ`.
Tests: equality with the matrix product above, with explicit `rot_z·rot_y·rot_x`, and with
nalgebra `UnitQuaternion::from_euler_angles(φ, θ, ψ)` (max |ΔC| = 3.3e-16).

### 1.3 Quaternion → Euler 3-2-1 (gimbal-robust)
Write a = φ/2, b = θ/2, c = ψ/2. From the expansion in §1.2, grouping terms:

```
q0 + q2 = (cos b + sin b) cos(c − a)     q3 − q1 = (cos b + sin b) sin(c − a)
q0 − q2 = (cos b − sin b) cos(c + a)     q3 + q1 = (cos b − sin b) sin(c + a)
```

With θ ∈ [−π/2, π/2], `A = cos b + sin b = √(1 + sin θ) ≥ 0`, `B = cos b − sin b = √(1 − sin θ) ≥ 0`,
so `A = hypot(q0+q2, q3−q1)`, `B = hypot(q0−q2, q3+q1)` and
`θ = 2·atan2(A, B) − π/2`, `ψ − φ = 2·atan2(q3−q1, q0+q2)`, `ψ + φ = 2·atan2(q3+q1, q0−q2)`.
Changing the sign of q shifts both half-sums by π, so ψ and φ change by multiples of 2π and are
wrapped to (−π, π]. No `asin` is used, and the rotation is reproduced to rounding even
arbitrarily close to θ = ±π/2. That holds because an error δ in the ill-determined combination
enters the rotation multiplied by A or B.

**Gimbal lock behaviour.** If `B < 1e-12` (θ → +π/2) only ψ − φ is defined; if `A < 1e-12`
(θ → −π/2) only ψ + φ is defined. The function then returns **φ = 0** and puts the defined
combination into ψ. Dropping the other combination changes q by at most ≈ 2·B, so by ≲ 3e-12 rad.
Measured worst rotation round-trip error near and at lock: 2.0e-13 rad.

### 1.4 Kinematics
`q̇ = ½ q ⊗ [0, ω_b]`. In components: `q̇0 = −½(q1p + q2q + q3r)`, `q̇1 = ½(q0p + q2r − q3q)`,
`q̇2 = ½(q0q + q3p − q1r)`, `q̇3 = ½(q0r + q1q − q2p)` (tested against the Hamilton product).
For constant ω_b the exact solution is `q(t) = q(0) ⊗ exp(ω_b t)`, with
`exp(v) = [cos(|v|/2), v̂ sin(|v|/2)]`. Tests use this as the reference. `normalize_quat` (norm via `hypot`, so large finite inputs are accepted) is the
projection applied after each integrator step.

Euler-angle rates: `φ̇ = p + tanθ (q sφ + r cφ)`, `θ̇ = q cφ − r sφ`, `ψ̇ = (q sφ + r cφ)/cθ`.
They are obtained by inverting `ω_b = [φ̇ − ψ̇ sθ, θ̇ cφ + ψ̇ cθ sφ, −θ̇ sφ + ψ̇ cθ cφ]`, which comes
from summing the three rotation rates expressed in body axes. The function returns `OutOfDomain`
when `|cos θ| < 1e-6`. A test verifies these rates against a central difference of the Euler
angles along the exact attitude trajectory.

## 2. Frames (`frames.rs`)

### 2.1 Geodetic → ECEF (exact)
Meridian ellipse `p²/a² + z²/b² = 1`, `b² = a²(1−e²)`. The point at geodetic latitude φ (the
normal's inclination) is `(N cosφ, N(1−e²) sinφ)` with prime-vertical radius
`N = a/√(1 − e² sin²φ)`. Adding h along the unit normal `(cosφ, sinφ)` and rotating by λ gives
`x = (N+h)cosφ cosλ`, `y = (N+h)cosφ sinλ`, `z = (N(1−e²)+h) sinφ`.
WGS 84 constants: `constants.rs` [NIMA-TR8350.2].

### 2.2 ECEF → geodetic (Newton on the parametric latitude)
Let p = √(x²+y²). Parametrise the foot point as `(a cosβ, b sinβ)`. The outward normal there is
∝ `(b cosβ, a sinβ)`, so `tanφ = (a/b) tanβ`. The offset `(p − a cosβ, z − b sinβ)` must be
parallel to the normal. The 2-D cross product of the two must therefore vanish:

`f(β) = a p sinβ − b z cosβ − (a² − b²) sinβ cosβ = 0`,
`f'(β) = a p cosβ + b z sinβ − (a² − b²) cos 2β`.

Newton starts from `β0 = atan2(a z, b p)`, which is exact for points on the ellipsoid, and stops
when |Δβ| ≤ 1e-15 (at most 10 iterations). Then `φ = atan2(a sinβ, b cosβ)` and
`h = (p − a cosβ) cosφ + (z − b sinβ) sinφ`. This is a self-derived method; it is not Bowring's
or Heikkinen's closed form.

*Validity.* `|r| ≥ 50 km` is required; otherwise the function returns `OutOfDomain`. The
evolute of the meridian ellipse, where the nearest foot point becomes non-unique, lies within
(a²−b²)/b ≈ 42.9 km of the centre.
*Accuracy.* Tested for h ∈ [−100 km, 40 000 km] at all latitudes and longitudes: 5 000
random points plus a 37×12×9 grid. Worst ECEF round-trip error: 1.6e-8 m. Worst height error:
1.5e-8 m.

### 2.3 ECEF ↔ NED
North, east and down unit vectors in ECEF: `N = ∂(up)/∂φ = [−sφcλ, −sφsλ, cφ]`,
`E = [−sλ, cλ, 0]`, `D = −up = [−cφcλ, −cφsλ, −sφ]`. N × E = D, so the frame is right-handed.
`C_ne` has these as rows. Points use `r_ned = C_ne (r_ecef − r_ecef(origin))`; free vectors use
`C_ne` alone. "Down" is the ellipsoid normal (geodetic vertical), not the gravity direction.

### 2.4 Body, stability and wind axes
`C_bw = Ry(−α) Rz(β)` (active). Its first column is `[cαcβ, sβ, sαcβ]`, the relative-wind
direction in body axes. `C_bw` is the transpose of the convention's passive `C_wb = R3(β)R2(−α)`
(checked by test). `C_bs = Ry(−α)`, and `C_bw = C_bs Rz(β)`.
`aero_angles([u,v,w])` returns `V = |v|`, `α = atan2(w,u)` and `β = atan2(v, √(u²+w²))`. The
latter equals asin(v/V) for V > 0 but stays in domain under rounding. The function returns
`OutOfDomain` for V < 1e-6 m/s. V is computed with `hypot` (no overflow for finite components);
if V itself exceeds f64::MAX the result is `OutOfDomain`.

## 3. ODE integration (`integrate.rs`)

The `OdeSystem` trait is the cross-crate contract and is unchanged.

### 3.1 Fixed step
Euler (order 1), Heun / explicit trapezoid (order 2) and classical RK4 (order 4).
`step_fixed` advances in place using a caller-owned `FixedWorkspace` (no allocation).
`integrate_fixed` takes `n = ⌈|T|/h_max⌉` uniform steps of size `T/n` so that it lands exactly
on `t_end`, and calls an observer at t0 and after each step. Backward integration is supported.
More than 2^53 steps (`MAX_FIXED_STEPS`) is rejected with `InvalidInput` before any stepping.

### 3.2 Dormand–Prince 5(4)
The tableau (`DP_C`, `DP_A`, `DP_B`, `DP_E`) is as tabulated in SciPy `rk.py` (RK45)
[SCIPY-RK]; SciPy's `E` has the opposite sign, which does not affect the norm. The original
method is Dormand & Prince (1980), not consulted. **Verification:** a test evaluates all 17
rooted-tree order conditions of order ≤ 5, `Σ bᵢ Φᵢ(t) = 1/γ(t)`. The 5th-order weights satisfy
all of them (max residual 2.2e-16). The embedded weights satisfy all conditions of order ≤ 4
(1.7e-16) and violate order 5 (8.1e-4), as an embedded 4th-order method should. The row sums
equal c, and row 7 equals b (FSAL).

### 3.3 Step control and dense output
* Local extrapolation: the 5th-order solution is propagated. The error is `e = h Σ (bᵢ − b̂ᵢ) kᵢ`,
  measured as `err = √(mean((eᵢ / (atol + rtol·max(|yᵢ|,|y_newᵢ|)))²))`, and a step is accepted
  if `err ≤ 1`.
* PI controller: `h_new = h · clamp(0.9 · err^(−α) · err_old^β, 0.2, 10)` with β = 0.04 and
  α = 0.2 − 0.75β. After a rejection the step may not grow. On a rejected step,
  `h ← h · max(0.2, 0.9·err^(−1/5))`, or `0.2h` if err is not finite. The constants are the
  common defaults (SciPy uses the same 0.9 / 0.2 / 10 bounds); they are heuristics that affect
  efficiency, not the accuracy criterion.
* Initial step, when not given: a two-evaluation heuristic. Take `h0 = 0.01‖y0‖/‖f0‖` in the
  weighted norm (or 1e-6). Estimate the second derivative from one Euler step, then take
  `h = min(100 h0, (0.01/max(‖f0‖, ‖f''‖))^(1/5), h_max)`. It affects efficiency only.
* FSAL: k7 of an accepted step becomes k1 of the next step (buffer swap, no copy).
* Dense output: the quartic continuous extension `y(t0 + θh) = y0 + h Σᵢ kᵢ Σⱼ Pᵢⱼ θ^(j+1)` with
  SciPy's `P` matrix, attributed there to Shampine (1986). **Verification:** for
  θ ∈ {0.1, 0.25, 0.5, 0.77, 1} the weights `bᵢ(θ)` satisfy the 8 continuous order conditions of
  order ≤ 4, `Σ bᵢ(θ) Φᵢ = θ^ρ/γ` (max residual 1.0e-15), and `b(1) = b`. The observed local
  error slope at θ = 0.37 is 4.96, against 5 for a 4th-order interpolant.
* Work vectors are held in the `Dopri5` struct and reused, so the step loop does not allocate.
  An observer receives a `DenseStep` after each accepted step and can stop the run
  (`ControlFlow::Break`), for example on a ground-contact event.
* Errors: `StepSizeUnderflow` (h < max(h_min, 10ε|t|, ε²·(t_end − t0)), or h is NaN),
  `MaxStepsExceeded`, `InvalidInput`. The ε²·span floor (≈ 5e-32 of the span) only matters at
  t = 0, where 10ε|t| = 0: without it a NaN right-hand side shrank h to exactly 0 and retried
  until `max_steps` (defect D5).

**Limitations.** Forward integration only (t_end > t0). There is no stiffness detection; the
method is explicit and inefficient for stiff systems. There is no event root-finding beyond
the observer stop. Near a pole of the solution the controller can accept one step *across* the
pole before it underflows. In the y' = y² test the solver stopped at t = 1.00000018 with the
pole at t = 1, because the error is scaled by the huge |y_new|. Global error is not
controlled directly: in the tests it was ≤ 1.7·tol, against a pre-stated acceptance factor of 10.

## 4. Quadrature (`quadrature.rs`)

### 4.1 Gauss–Legendre
The nodes are the roots of `P_n`. Each `P_n` comes from Bonnet's recurrence,
`(k+1)P_{k+1} = (2k+1)xP_k − kP_{k−1}`, and its derivative from
`P_n' = n(xP_n − P_{n−1})/(x² − 1)`. Newton iteration starts from
`cos(π(i − ¼)/(n + ½))`. The weights are `wᵢ = 2/((1 − xᵢ²) P_n'(xᵢ)²)`. These are standard
results and were not re-derived here; correctness is established by the defining property,
exactness for all monomials of degree ≤ 2n−1 for n = 1…20, and by the closed-form 2- and 3-point
rules. 1 ≤ n ≤ 1000.
*Precision.* `P_n`, `P_{n−1}`, `P_n'`, `1 − x²` and the weight are evaluated in double-double
arithmetic (TwoSum, and TwoProduct via fused multiply-add; ≈ 106-bit significand). The plain
f64 recurrence accumulates rounding ≈ n·ε: the independent verification measured 3.2e-14
relative weight error at n = 500 (defect D7). With double-double the weights agree with a
40-digit reference to within 0.028 of the verification tolerance
`1e-14 + 2e-15·2|x|/(1−x²)` for every n ≤ 1000. The nodes are the nearest double obtained by
f64 Newton steps on the accurate `P_n`. Evaluating the weight at that rounded node would add
the relative error `2|x|δ/(1−x²)` (δ ≤ ½ ulp node rounding), up to 1.65e-11 at n = 1000 next to
±1 (defect D10). The weight is therefore corrected to first order to the exact root:
at a root of `P_n` the Legendre equation gives d ln w/dx = −2x/(1−x²), so
`w(x*) = w(x)·(1 + 2xδ/(1−x²))` with δ = P_n(x)/P_n′(x); the neglected O(δ²) term is ≈ 1e-22.
Weights are then within 2ε relative of the 40-digit reference for every tested n.

### 4.2 Adaptive Gauss–Kronrod 7/15
The constants are copied from QUADPACK `qk15.f` [QUADPACK-QK15] (16 significant digits) and
verified independently: K15 is exact to degree 22 and G7 to degree 13 (worst relative error
6.4e-16), and neither is exact at degree 24. The adaptation is global: the subinterval with the
largest `|K15 − G7|` is bisected until `Σ|K15 − G7| ≤ max(epsabs, epsrel·|I|)`.
**Limitations:** `|K15 − G7|` is a very conservative estimate: it essentially measures the error of the less
accurate G7 rule, while the K15 value is what is returned. There is no ε-algorithm extrapolation, so endpoint
singularities converge slowly (∫x^(−1/2) needed 85 intervals). Infinite intervals are not
supported.

## 5. Roots (`roots.rs`)

* `brent`: Brent's method (bisection + secant + inverse quadratic interpolation), in the classic
  *zeroin* structure. It keeps a sign-changing bracket [b, c] and falls back to bisection when
  interpolation would not halve the bracket fast enough, which guarantees convergence. It stops
  when `|c−b|/2 ≤ tol1 = 2ε|b| + xtol/2`, so `|root − x*| ≤ 4ε|x*| + xtol`. It returns
  `BadBracket` when f has the same sign at both ends and `NoConvergence` after `max_iter`.
* `newton_system`: square systems with a central-difference Jacobian; `newton_system_with_jacobian`
  takes a user Jacobian instead.
  * *Damped Newton:* solve `J δ = −r` by LU, then backtrack (λ halved down to 1e-10) under the
    Armijo condition `‖r(x+λδ)‖₂ ≤ (1 − 1e-4λ)‖r‖₂`. This is valid because the Newton
    direction's directional derivative of ‖r‖₂ is −‖r‖₂.
  * *Levenberg–Marquardt* (selected explicitly, or as the fallback when J is singular or the
    line search fails): solve `(JᵀJ + μ·diag(JᵀJ)) δ = −Jᵀr` by Cholesky, with μ ÷10 on success
    and ×10 on failure (up to 1e16).
  * Converged when `‖r‖₂ ≤ ftol`. The result reports the iteration count, the residual norm and
    the evaluation count. The solver returns `NoConvergence` when no step reduces ‖r‖, i.e. at a
    stationary point of ‖r‖ that is not a root (test: x² + 1 = 0), or when `max_iter` is reached.
  * Limitations: square systems only. Globalisation is local (a line search, or LM), so the
    solver can stop at a local minimum of ‖r‖. There is no bound handling.
* `least_squares` (issue #26; moved from the dynamics trim solver unchanged, bit-identical,
  test `aeroforge-dynamics/tests/core_lsq_port.rs`): Levenberg–Marquardt for `m` residuals in
  `n` unknowns, over- or under-determined. Step `(JᵀJ + μ diag(JᵀJ) + (μ·10⁻¹² + 10⁻³⁰⁰) I) δ =
  −Jᵀr` (Cholesky, central-difference J), accepted only if it lowers ‖r‖₂; μ₀ = 10⁻³, μ ÷3
  (≥ 10⁻¹⁵) on success, ×4 on a rejected trial, at most 30 trials per iteration. Converged when
  `‖r‖₂ ≤ ftol`. A stop before that is never presented as a solution: it is the error
  `LeastSquaresStopped` with the reason (`MaxIterations`, `NoDescent` — no trial lowers ‖r‖, e.g.
  the minimiser of an inconsistent system —, or `NonFiniteStart`), the iteration count, the
  residual norm and the **last iterate**, the best point found (every accepted step lowers
  ‖r‖₂), for callers that explain the failure from the state there (trim reports the flags at
  it). Verification (`aeroforge-core/tests/least_squares_grid_weights.rs`): consistent over- and
  under-determined systems converge; `r = (x − 1, x − 3)` stops with last iterate 2 (the
  analytic minimiser) and residual ≥ √2; Rosenbrock with 2 iterations stops with
  `MaxIterations` and a lower residual than the start; the reported residual equals
  ‖r(last iterate)‖₂ bit for bit.

## 6. Interpolation (`interp.rs`)

### 6.1 `Interp1`
All cubic kinds are stored in Hermite form, as node values `yᵢ` and node slopes `dᵢ`, and are
evaluated with the cubic Hermite basis. The derivative is available through `eval_with_deriv`.
* **Linear.**
* **Natural cubic spline.** The second derivatives `M` solve
  `h_{i−1}M_{i−1} + 2(h_{i−1}+h_i)M_i + h_iM_{i+1} = 6(δ_i − δ_{i−1})` with `M_0 = M_{n−1} = 0`,
  using the Thomas algorithm (the matrix is strictly diagonally dominant, so no pivoting is
  needed). The node slopes follow from differentiating the spline on each interval:
  `d_i = δ_i − h_i(2M_i + M_{i+1})/6`, `d_{n−1} = δ_{n−2} + h_{n−2}(M_{n−2} + 2M_{n−1})/6`.
  Natural end conditions make the error O(h²) near the ends. The interior is O(h⁴): the
  measured slope is 3.99 on exp over [0.25, 0.75].

### 6.2 PCHIP (Fritsch–Carlson)
Initial slopes are the arithmetic mean of the adjacent secants, or 0 when the secants differ in
sign or one is zero; the end slopes are the one-sided secants. Then, on each interval, the slopes
are zeroed if δ_k = 0. Otherwise, with α = d_k/δ_k and β = d_{k+1}/δ_k, both are scaled by
3/√(α²+β²) when α² + β² > 9. The disc α² + β² ≤ 9 lies inside the monotonicity region of the
cubic Hermite interpolant; this is the Fritsch–Carlson (1980) sufficient condition, not
re-read here. Monotonicity is verified by a property test (500 random monotone datasets with
flat segments). The result is C¹, not C².

### 6.3 `GridInterp`
N-D multilinear interpolation (N ≤ 8) on rectilinear axes. Each axis (as for `Interp1`) needs a span
`x_last − x_0` that is finite in f64 (e.g. `[−1e308, 1e308]` is rejected). Each axis needs at least 2 points,
strictly increasing and finite. The values are row-major (C order, last axis fastest), and the
constructor checks their count against the product of the axis lengths. Evaluation is a
per-axis binary search followed by a 2^N corner sum with stack arrays, so it **allocates
nothing**. This holds by construction; no allocator-counting test exists, because the workspace
forbids `unsafe`, which a counting `GlobalAlloc` would require.
With `Linear` extrapolation an infinite query, or a result that overflows, returns `OutOfDomain`
(both `Interp1` and `GridInterp`). Extrapolation is one mode per grid: `Error`, `Clamp` (per-axis clamp) or `Linear`
(multilinear extension of the end cell).
Verification: exact reproduction of an arbitrary trilinear function, inside the grid and under
linear extrapolation, on 2 000 random points of a non-uniform 4×3×5 grid.

**Several arrays on one grid** (issue #26): `RectGrid` holds the axes and the extrapolation mode
only; `RectGrid::locate(q)` (or `GridInterp::weights(q)`) returns the cell location
`GridWeights` (per-axis interval index and local coordinate, and a mask of the coordinates that
were outside their axis), and `GridWeights::apply(values)` / `apply_many(arrays, out)` evaluate
any number of arrays of the grid's size with it, computing each corner weight once.
`GridInterp::eval` itself is `locate` + `apply`, and every array is summed in the same fixed
corner order, so all three are **bit-identical** (test: 400 random grids with N = 1…8, 1–5
arrays, queries on knots, inside and outside, in all three extrapolation modes; > 5 000
comparisons of `f64::to_bits`). The dynamics tables use it (one locate per table, six
coefficient arrays).

### 6.4 Serialisation
Both types serialise only their defining data and re-validate on deserialisation, recomputing
the slopes; invalid files are rejected. A bit-exact `f64` round trip needs a lossless float
format. With serde_json this means the `float_roundtrip` feature: without it, a test value
3.8499999999999996 came back as 3.85. Writers of table files must enable it, or use a binary
format.

## 7. Finite differences (`numdiff.rs`)
Central difference error: `E(h) ≈ h²|f'''|/6 + ε|f|/h`. The first term is the Taylor
remainder; the second is rounding of the two evaluations divided by 2h. E is minimised at
`h* = (3ε|f|/|f'''|)^(1/3)`. With |f| ~ |f'''| ~ the function scale, this suggests
`h = ε^(1/3)·max(|x|,1) ≈ 6.06e-6·max(|x|,1)` and an error of order ε^(2/3) ≈ 4e-11, relative
to the function scale. The `max(|x|,1)` factor keeps `x+h ≠ x` for large |x|. The step is
rounded so that `(x+h) − x` is exact. The Hessian uses second differences with `h = ε^(1/4)·max(|x|,1)`,
for an error of order √ε.
**Limitation:** the relative step assumes that f varies on a scale ∝ max(|x|, 1). A function
with O(1) variation at large |x|, such as sin(x) at x = 1e4, needs a user-chosen step
(`derivative_with_step`).
