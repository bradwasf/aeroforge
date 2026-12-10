# Module: `aeroforge.estimation`

State estimation for civilian aircraft: linear/extended/unscented Kalman filters, seeded sensor
models, a loosely-coupled GNSS/INS error-state EKF, and filter-consistency tools.
Pure NumPy/SciPy (no other runtime dependency). Frames, units and the quaternion convention
follow [`docs/conventions.md`](../conventions.md): NED, body FRD, Hamilton scalar-first
quaternion body → NED, SI units, explicit seeds.

Status: **implemented** (all checks in [`validation/reports/estimation.md`](../../validation/reports/estimation.md)
pass). The independent review ([`validation/reports/estimation-verification.md`](../../validation/reports/estimation-verification.md))
found defects D1–D9; all nine are fixed on `feat/estimation` (§10 of that report lists each fix and
its tests). A re-check by the verifier is pending before the module can be called *numerically
verified*.

| File | Contents |
|---|---|
| `_linalg.py` | symmetrisation, `checked_cholesky` (raises `CovarianceError` with smallest eigenvalue / asymmetry), SPD solves |
| `quaternion.py` | Hamilton product, DCM, 3-2-1 Euler, `Exp`/`Log` of rotation vectors |
| `discretize.py` | `van_loan` (exact Φ, Q_d), `first_order` |
| `kf.py`, `ekf.py`, `ukf.py` | `KalmanFilter`, `ExtendedKalmanFilter`, `UnscentedKalmanFilter` + `MerweScaledSigmaPoints` |
| `sensors.py` | `ImuModel`, `GnssModel`, `BarometricAltimeter`, `MagneticHeading`, `PitotAirspeed`, illustrative presets |
| `trajectory.py` | `AnalyticTrajectory`, `coordinated_turn`, `manoeuvring_turn`, `TruthSamples.from_arrays` |
| `ins.py` | `strapdown_step`, `InsNoise`, `GnssInsEskf`, aiding measurement models |
| `gnss_ins.py` | `run_gnss_ins` driver (delivers delayed measurements, records NEES/NIS) |
| `consistency.py` | NEES/NIS, χ² intervals, Bonferroni multi-epoch check, seeded Monte Carlo, Allan deviation, tuning helpers |

## 1. Common filter API

All three filters hold `x` (state) and `P` (covariance) and return an `UpdateResult`
(`innovation`, `s` = innovation covariance, `gain`, `nis`) from `update`.

```python
kf.predict(F, Q, B=None, u=None);            kf.update(z, H, R)
ekf.predict(f, Q, jac=None, u=None);         ekf.update(z, h, R, jac=None, residual=None)
ukf.predict(f, Q, u=None, mean_fn=None, residual=None)
ukf.update(z, h, R, residual=None, z_mean_fn=None, x_residual=None)
```

Noise is additive Gaussian in all three. Covariance numerics: `P` is symmetrised after every
predict/update; the gain is formed from a Cholesky solve of `S` (never `S⁻¹`); every
factorisation goes through `checked_cholesky`, which reports the matrix name, the smallest
eigenvalue and the relative asymmetry when it fails.

**Noise-covariance validation** (decision D-035). Every `Q` passed to `predict` and every `R`
passed to `update` (KF, EKF, UKF, and every GNSS/INS aiding measurement) goes through
`as_noise_covariance`, which raises `CovarianceError` unless the matrix is a covariance:
finite, square, symmetric positive **semi**-definite (a zero or singular `Q`/`R` is legal). On
failure the filter state is unchanged. Before this check an indefinite `Q` or `R` silently
produced a negative-definite `P` (verification defect D2).

*Default (strict) rule.* The matrix is taken as exact up to a few ulps in its own units. With
`S = (M + Mᵀ)/2`, `dᵢ = √Mᵢᵢ`, the correlation form `Cᵢⱼ = Sᵢⱼ/(dᵢdⱼ)` and
`τ(n) = noise_cov_rtol(n) = 2n(n+2)·u` (u = 2⁻⁵³; 1.8e-15 at n = 2, 3.7e-13 at n = 40):
(1) no negative variance (no tolerance); (2) a zero-variance component has an exactly zero row
**and** column; (3) on the other components `|Mᵢⱼ − Mⱼᵢ|/(dᵢdⱼ) ≤ τ`, `|Cᵢⱼ| ≤ 1 + τ`,
`λ_min(C) ≥ −τ`; (4) every scaled intermediate is finite (an overflow is rejected, never
evaluated). Every quantity is invariant under a change of units `M → D M D`. τ(n) covers a matrix
formed without cancellation: a Gram product `fl(G Gᵀ)` (G of size n × k) differs from the PSD
`G Gᵀ` by ≤ `γ_k|G||G|ᵀ` [HIGHAMMARY2019], and `(|G||G|ᵀ)ᵢⱼ ≤ dᵢdⱼ` (Cauchy–Schwarz), so in
correlation form by ≤ γ_k per entry and n·γ_k in the spectrum. Forming C (≤ 4u per entry) and
the eigensolver (backward error p(n)·u·‖C‖₂, ‖C‖₂ ≤ n, *assuming* p(n) ≤ n) add the rest, so
for k ≤ n the total is ≤ 2n(n+2)u. If the computed λ_min(C) is below the eigensolver
resolution −n·u·‖C‖₂, the matrix is replaced by `fl(G Gᵀ)`, `G = D V₊ Λ₊^½`, the eigenvalue
clip of C: it is PSD up to the rounding of that one product and passes the rule again. The
clip is the Frobenius-nearest PSD matrix to a symmetric `A = V Λ Vᵀ`: for PSD `X`,
`‖A − X‖_F = ‖Λ − Y‖_F` with `Y = VᵀXV ⪰ 0`, whose diagonal is ≥ 0, so
`‖Λ − Y‖_F² ≥ Σ_{λᵢ<0} λᵢ²`, which is attained by `Y = Λ₊`.

*Declared round-off.* A product with cancellation (`Φ P Φᵀ` where some component's variance is
much smaller than the terms that form it) carries round-off relative to the terms, not to the
result. The same matrix can be an invalid input, so no rule that sees only `M` can accept one
and reject the other (verification §13.2, T2 vs T3). The caller declares the error instead:
`as_noise_covariance(M, n, name, atol=e)` (`e` a scalar or an `(n, n)` array in M's units) accepts
`M` if one of these candidates passes the strict rule and satisfies `fl(|candidate − M|) ≤ e`
entrywise: `S` itself, then the eigenvalue-clip projections `fl(G Gᵀ)` of
`S′ = S + θ·diag(e)` in the scalings `(θ, A) = (0, I)`, `(0, diag(√eᵢᵢ))`,
`(¼, diag(√|S′ᵢᵢ|))` and `(0, diag(√(|Sᵢᵢ| + eᵢᵢ)))`, in this order (§14.1 of the report shows
why). This is sufficient, not necessary. `check_noise_covariance` returns the same matrix
together with a `NoiseCovarianceInfo` (projected or not, the tested λ_min, `change = returned −
M`, its maximum and its maximum ratio to `atol`).

*Error bounds for computed matrices.* `congruence(A, B)` returns `sym(fl(fl(A B) Aᵀ))` and
`congruence_bound(A, B, b_atol=None)` a rigorous entrywise bound
`2γ_{2k+1}·fl(|A||B||A|ᵀ) + (1 + 2γ_{4k+2})·fl(|A| b_atol |A|ᵀ) + 2η(k(1 + ‖A‖_∞) + 1)` (k the
inner dimension, η = 2⁻¹⁰⁷⁴). It is valid for the raw product and its symmetrisation, relative
to `A B* Aᵀ` with `|B − B*| ≤ b_atol`. It follows from [HIGHAMMARY2019] eq. (3.5) and Lemma 2.2
(an inner product of length k has relative factors `1 + ψᵢ`, `|ψᵢ| ≤ γ_k`, in any summation
order) applied twice, with `(1 + γ_j)(1 + γ_k) ≤ 1 + γ_{j+k}`. The factor 2 and `γ_{4k+2}` cover
the rounding of the bound itself, and η covers gradual underflow. It is checked against exact
rational arithmetic in `tests/test_estimation_noise_cov_declared.py`. Typical use:
`P, e = congruence(Φ, P0); as_noise_covariance(P, n, "P", atol=e)`.

### 1.1 Linear KF
Predict `x⁻ = F x + B u`, `P⁻ = F P Fᵀ + Q`. Update `y = z − H x⁻`, `S = H P⁻ Hᵀ + R`,
`K = P⁻ Hᵀ S⁻¹`, `x⁺ = x⁻ + K y`, and the **Joseph form**
`P⁺ = (I − KH) P⁻ (I − KH)ᵀ + K R Kᵀ`. Expanding the Joseph form and substituting
`K S = P⁻Hᵀ` shows it equals `(I − KH)P⁻` for the optimal gain; as a sum of two PSD terms it
stays PSD under round-off and is valid for any gain.

### 1.2 Discretisation (Van Loan)
For `ẋ = F x + G w`, `E[w(t)w(s)ᵀ] = Qc δ(t−s)`, constant over Δt:
`Φ = e^{FΔt}`, `Q_d = ∫₀^Δt e^{Fs} W e^{Fᵀs} ds`, `W = G Qc Gᵀ`.
Construction (attributed to C. F. Van Loan, IEEE TAC 23(3), 1978 — the paper itself was not
accessible to us, so the identity is derived here and verified numerically):
let `M = [[−F, W], [0, Fᵀ]]`. Then `e^{Mt} = [[e^{−Ft}, X(t)], [0, e^{Fᵀt}]]` with
`Ẋ = −F X + W e^{Fᵀt}`, `X(0) = 0`, whose solution is
`X(t) = ∫₀^t e^{−F(t−s)} W e^{Fᵀs} ds = e^{−Ft} ∫₀^t e^{Fs} W e^{Fᵀs} ds`. Hence
`Φ = (e^{MΔt})₂₂ᵀ` and `Q_d = Φ (e^{MΔt})₁₂`. Verified against the double-integrator closed
form and adaptive quadrature (`scipy.integrate.quad_vec`).

`van_loan_bounded` and `first_order_bounded` return the same `(Φ, Q_d)` plus an entrywise
error `e` for `atol`. For `first_order_bounded` (`Q_d = G Qc Gᵀ Δt`) it is the rigorous
congruence bound, scaled and widened for the product with Δt; the O(Δt²) truncation error is
not included. For `van_loan_bounded` it is rigorous for the final product `sym(Φ·E₁₂)`
(`2(γ_n|Φ||E₁₂| + u|Q_d|)`), plus a **first-order estimate, not a bound**, of the error
inherited from `scipy.linalg.expm`. No a-priori rounding bound is available for that
scaling-and-squaring algorithm (Al-Mohy & Higham 2009, as cited by SciPy; not consulted).
The estimate is `‖ΔE‖_F ≈ κ·δ·‖E‖_F`, with κ the Frobenius relative condition number
(`scipy.linalg.expm_cond`) and δ = u + Δt‖e_W‖_F/‖MΔt‖_F. It enters as
`‖ΔE‖_F(Σₗ|E₁₂|ₗⱼ + Σₗ|Φ|ᵢₗ)`. `expm_cond` costs O((2n)⁵), so use the bounded variant for
set-up and validation, not inside a per-step loop of a large model.

### 1.3 EKF
Jacobians are user-supplied or computed by central differences with step
`δⱼ = ε^{1/3} max(1, |xⱼ|)` (balances O(δ²) truncation and O(ε/δ) round-off). The
measurement update is the Joseph-form linear update about `x⁻`, with an optional residual
function for angles.

### 1.4 UKF (scaled unscented transform)
Following Wan & van der Merwe (2000), eq. 15 and the surrounding text:
`λ = α²(n+κ) − n`, sigma points `χ₀ = x̄`, `χᵢ = x̄ ± (√((n+λ)P))ᵢ`,
`W₀^(m) = λ/(n+λ)`, `W₀^(c) = λ/(n+λ) + (1 − α² + β)`, `Wᵢ = 1/(2(n+λ))`.
The paper's prose (verified, see SOURCES) states α "is usually set to a small positive value
(e.g., 1e-3)", κ "is usually set to 0", and β incorporates prior knowledge of the distribution
with a specific value optimal for Gaussians. The equation itself is an image in the copy we
read, so the weight formulas were **not** machine-verified against it; instead they are checked
analytically in the tests: Σ W^(m) = 1, the points reproduce the prior mean and covariance, and
for `y = x²`, `x ~ N(μ, σ²)`, `n = 1`, `κ = 0` the UT gives (using `n+λ = α²`, points
`μ ± ασ`):

* mean `W₀μ² + (1/(2α²))·2(μ² + α²σ²) = μ² + σ²` (exact), and
* variance `W₀^(c)σ⁴ + (1/(2α²))·[8μ²α²σ² + 2σ⁴(1−α²)²] = 4μ²σ² + βσ⁴`,

whereas the true variance is `4μ²σ² + 2σ⁴`; so β = 2 is exact for every α. The square root
is the lower Cholesky factor (columns).

*Stable evaluation.* With `Aᵢ = 𝒴ᵢ − 𝒴₀` and `m = ȳ − 𝒴₀ = Σ_{i≥1} Wᵢ Aᵢ`, the UT moments are
evaluated as `ȳ = 𝒴₀ + m` and
`P = Σ_{i≥1} Wᵢ AᵢAᵢᵀ − s mᵀ − m sᵀ + (Σ W^(c)) m mᵀ`, with `s = Σ_{i≥1} Wᵢ Aᵢ` and
`Σ W^(c) = 2 − α² + β` in closed form. Cross-covariances are evaluated the same way. Derivation:
write each deviation as `aᵢ = Aᵢ − m_a` with `A₀ = 0`, expand `Σᵢ W^(c)ᵢ aᵢbᵢᵀ` and use
`W^(c)ᵢ = Wᵢ` for i ≥ 1. The identity holds for any weights, so it is exactly the textbook form
in exact arithmetic. Only the positive outer weights `1/(2(n+λ))` appear. The central weight
`W₀ ≈ −1/α²` cancels against `Σ_{i≥1} Wᵢ ≈ 1/α²` in the textbook form, which costs
`log₁₀(1/α²)` digits; that cancellation is gone. Measured against exact rational arithmetic on
the same float points (`validation/scripts/ukf_ut_roundoff.py`, report §14.3):

| case (n = 4) | α = 1e-3 before → after | α = 1 before → after |
|---|---|---|
| `y = x²`, mean 0, P = I | 1.1e-11 → 2.2e-16 | 0 → 0 |
| range–bearing, σ = 10 m | 2.4e-14 → 2.3e-15 | 4.7e-21 → 1.4e-16 |
| range–bearing, σ = 1e-6 m | 3.1e-21 → 0 | 2.0e-16 → 2.0e-16 |

What remains is inherent in the points. Sigma points `α√(n+κ)σ` from a mean of size `‖x‖`
are stored with `u‖x‖` absolute error, a relative `u‖x‖/(ασ)`. Against `J P Jᵀ` this is the
floor of 7.3e-6 at α = 1e-3 and σ = 1e-6 m (r = 200 m), and 5.0e-9 at α = 1. The stable form
does not change it, and no rearrangement of the sum can.

*The α default* (decision process: report §14.4, pre-registered before the run; results §14.5).
The default is **α = 1e-3, β = 2, κ = 0**, the literature value: Wan & van der Merwe (2000, §3)
say α "is usually set to a small positive value (e.g., 1e-3)". It is the protocol's *fallback*,
not a measured optimum. The study used the Bayesian design and α ∈ {1e-3, 1e-2, 0.1, 0.5, 1}
on eight benchmarks: range–bearing strong/mild/linear at n = 4, strong/mild at n = 12 and
n = 40 (stacked independent targets), and the univariate nonstationary growth model (UNGM) of
[ARULAMPALAM2002] §VI with a prior of our choice, N(0, 10). It found no α whose time-averaged
consistency is within its bootstrap CI of the best on every benchmark, so the pre-registered
rule fell back to the literature default. The measured trade-off is large, so **set α for the
problem and check NEES by Monte Carlo**:

| benchmark | best RMSE (time-avg / first update) | consistency (time-avg ANEES/n) |
|---|---|---|
| UNGM, n = 1 | α = 1: 7.8 / 9.1. α = 1e-3 **diverges** (1.1e6); 1e-2: 1.4e4; 0.1: 99; 0.5: 10.5 | α = 0.1: 1.03; α = 1: 1.19; 1e-3: 0.019 |
| strong range–bearing, n = 40 | α = 0.1: 2.94 m / α ≤ 0.1: 12.3 m. α = 1: 6.43 / 32.4 m (2.6×) | α = 1: 0.95 (only consistent one); 1e-3: 6.9 |
| strong range–bearing, n = 12 | α = 0.1: 2.72 m / α ≤ 0.1: 11.9 m. α = 1: 3.34 / 15.9 m | α = 0.5: 2.8 (best, still overconfident); 1e-3: 4.5 |
| strong range–bearing, n = 4 | α ≤ 0.1: 2.65 / 11.5 m. α = 1: 2.80 / 12.6 m | all ≈ 2.76; α = 1: 2.85 (significantly worse) |
| mild range–bearing, linear | all α within 1–2 % (α = 1: up to 11 % at n = 40, first update) | all within a few % of 1 |

This replaces the earlier α = 1 default (b2b8e59), which rested on the §11.4 replica-design
study. Under the Bayesian design that advantage did not survive (§13.4, T5). The §11.4
mild-case figure "4.06 [3.92, 4.20]" is the 95 % CI of the α = 1 value; the Bonferroni band of
that study is [3.850, 4.153] (T6).

The update is `P⁺ = P⁻ − K S Kᵀ` (no `H` → no Joseph form), followed by symmetrisation; loss of
definiteness is reported at the next sigma-point draw.

**Method limitation: the UKF is not consistent under strong nonlinearity.** The scaled UT gets
the mean and covariance of a nonlinear map right only to second order; for a general quadratic in
n > 1 dimensions it misses the off-diagonal Hessian contributions to the variance (derived in the
verification report §1). With α = 1e-3 (the default) the sigma points sit at
±α√n·σ ≈ ±2e-3σ, so the UT degenerates to a second-order Taylor expansion at the mean. The independent verification
(§4 of `estimation-verification.md`, `tests/verify_estimation_nonlinear.py`) measured this on a
2-D range–bearing tracking benchmark (target at 200 m, σ_pos,prior = 50 m, R = diag(1 m²,
(0.01 rad)²), N = 200 runs, ANEES with 4 dof; Bonferroni bounds [3.537, 4.495]):

| Filter | ANEES k = 1 | k = 5 | k = 30 | time-mean |
|---|---|---|---|---|
| EKF (analytic Jacobian) | 208.8 | 58.2 | 3.783 | 29.7 |
| UKF α = 1e-3 (default), β = 2, κ = 0 | 104.2 | 32.2 | 3.783 | 16.8 |
| UKF α = 1, β = 2, κ = 0 | 5.807 | 4.476 | 3.779 | 4.25 |
| Oracle: LMMSE update with exact moments, k = 1 | 4.088 | — | — | — |

Both UKFs are overconfident at the first updates (the two `test_ukf_is_consistent_on_range_bearing_benchmark`
cases are kept as strict xfails documenting this). The exact-moment oracle is consistent and the
UKF reproduces the derived UT moments to round-off, so this is the method's moment error, not an
implementation error. All three filters converge to consistency once the posterior is small
relative to the range (k = 30). Even α = 1 is outside the band at the first update,
so the guidance stands: always check NEES by Monte Carlo for the application; neither the EKF nor the UKF is a substitute for a
particle or iterated filter in this regime.

## 2. Sensor models (`sensors.py`)

All models are seeded (`int` seed or `numpy.random.Generator`) and deterministic for a seed.
**No default or preset describes a real product**; `ILLUSTRATIVE_GYRO`, `ILLUSTRATIVE_ACCEL`,
`ILLUSTRATIVE_GNSS` are round numbers chosen to exercise the code and are labelled so.

### 2.1 IMU (per axis, sample period Δt)
```
y_k = (1 + s) x_k + b_k + n_k,       n_k ~ N(0, N²/Δt)
b_k = b₀ + r_k + g_k
r_{k+1} = r_k + K √Δt w_k                                 (bias random walk)
g_{k+1} = e^{−Δt/τ} g_k + σ_gm √(1 − e^{−2Δt/τ}) w'_k     (1st-order Gauss–Markov, stationary start)
```
| Parameter | Gyro unit | Accelerometer unit |
|---|---|---|
| `white_noise_density` N | rad/√s (ARW) | m/s/√s (VRW) |
| `bias_initial_sigma` (b₀ std) | rad/s | m/s² |
| `bias_random_walk` K | rad/s/√s | m/s²/√s |
| `gm_sigma` σ_gm, `gm_tau` τ | rad/s, s | m/s², s |
| `scale_factor_sigma` (s std) | – | – |

Relation to datasheet units: Woodman (2007, eqs. 2–6) shows that integrating a white sequence
of per-sample std σ over t gives an angle error of std `σ√(Δt·t)`, and defines
`ARW = σ_θ(1)`; hence `N = σ√Δt` and per-sample std `N/√Δt`. `1 °/√h = (π/180)/60 rad/√s`.
The GM discretisation is the exact solution of `ġ = −g/τ + w`, `E[ww] = (2σ²/τ)δ`.
Not modelled: flicker ("bias instability") noise, axis misalignment, g-sensitivity,
temperature effects, quantisation, IMU lever arm.

### 2.2 Aiding sensors
* **GNSS** (`GnssModel`): position/velocity = truth + white Gaussian noise (per-axis σ in NED),
  rate `rate_hz`, constant `latency` (`t_available = t_valid + latency`), closed outage windows.
  Real receiver errors are time-correlated; white errors are the assumption under which the
  loosely-coupled filter here is consistent. Antenna co-located with the IMU (no lever arm).
* **Barometric altitude**: `h_ref − p_D + bias + noise`; constant and/or GM bias. Static-port
  error and pressure → altitude conversion not modelled.
* **Magnetic heading**: output of a calibrated, tilt-compensated heading referenced to true
  north, `ψ + bias + noise`, wrapped to [−π, π). Iron distortion/declination not modelled.
* **Pitot airspeed**: `(1 + s)|v − w| + noise`; probe assumed aligned with the relative wind
  (no α/β installation error, no compressibility).

Aiding epochs must lie on the IMU grid (`1/(rate·Δt)` integer), which keeps the simulation
free of interpolation error.

## 3. Strapdown mechanisation and GNSS/INS ESKF (`ins.py`)

### 3.1 Flat-Earth mechanisation
NED is treated as inertial with constant gravity `g_n = [0, 0, g]`, `g = 9.80665 m/s²`
(standard gravity), exactly as the AeroForge flat-Earth 6-DOF. IMU samples at both ends of each
interval are used:
```
b_{k+1} = e^{−Δt/τ} b_k                       (each bias; τ = ∞ → constant)
ω̄ = ½[(ω_k − b_{g,k}) + (ω_{k+1} − b_{g,k+1})],     q_{k+1} = q_k ⊗ Exp(ω̄ Δt)
a_j = C(q_j)(f_j − b_{a,j}) + g_n,  v_{k+1} = v_k + ½(a_k + a_{k+1})Δt,  p_{k+1} = p_k + ½(v_k + v_{k+1})Δt
```
Each line is second order, so the global error is O(Δt²) (verified: observed order 2.000).
For constant body rate the attitude update is exact (round-off only).

**Gauss–Markov biases (fix of verification defect D1).** The bias estimate follows the
noise-free model `ḃ = −b/τ` with its exact transition `e^{−Δt/τ}`, and it enters the trapezoid
at **both** ends of the step. The earlier code held the start-of-step bias over the whole step
and decayed it afterwards, while `Φ = exp(FΔt)` decays `δb` continuously; the per-step mismatch
`½Δt²/τ·b` made both the nominal state and the linearisation first order in Δt when τ < ∞
(observed order 1.00). With the endpoint biases the scheme is second order again (the
verification tests `test_nominal_mechanisation_second_order_with_gauss_markov_bias` and
`test_linearised_error_propagation_matches_nonlinear_difference[20.0]` now pass; observed
orders in `validation/reports/estimation-verification.md` §10 and §11). The neglected terms are
O(Δt³) per step in the nominal state (local order 3.00 measured), i.e. second order globally. For τ = ∞ the arithmetic is
bit-for-bit the original scheme. `strapdown_step(..., gyro_bias_tau, accel_bias_tau)` exposes
the same scheme; its default τ = ∞ keeps the biases constant.

**Omitted Earth-model terms and their size.** Relative to a rotating ellipsoidal Earth the
mechanisation omits (numbers from WGS 84 Ω_E = 7.292115×10⁻⁵ rad/s and a = 6 378 137 m,
NIMA TR8350.2):

| Term | Magnitude | Effect if uncompensated |
|---|---|---|
| Earth rate sensed by gyros | Ω_E ≤ 7.29×10⁻⁵ rad/s (15.04 °/h) | appears as a heading-dependent gyro bias; attitude drift ≤ 0.13° in 30 s open loop |
| Coriolis `2Ω_E × v` | ≤ 2Ω_E V = 7.3×10⁻³ m/s² at V = 50 m/s | position error ≤ ½·7.3×10⁻³·T² = 3.3 m after 30 s free inertial |
| Transport rate `ρ = V/(a + h)` | 7.8×10⁻⁶ rad/s at 50 m/s | local-level frame tilt ρT; horizontal gravity leak g·ρ·T = 2.3×10⁻³ m/s² after 30 s |
| Gravity vs altitude (≈ −2g/a per m) | 3.1×10⁻⁶ s⁻² | vertical-channel instability ignored (consistent with the 6-DOF's constant g) |

Because truth (analytic or the AeroForge 6-DOF) uses the same flat-Earth model, these terms do
not affect the verification. For real data they must be added (or absorbed: the GNSS-aided filter
partially absorbs them into the bias estimates), and the filter's validity domain is short
(≲ minutes free-inertial), low-speed, local (≲ tens of km) flight. Solà (2017, footnote 23) notes
the same neglect of Earth rate as common practice for non-navigation-grade IMUs.

### 3.2 Error state and dynamics
`δx = [δp, δv, δθ, δb_g, δb_a]` (15), local attitude error `q_true = q ⊗ Exp(δθ)`
(Solà 2017, Table 3). Continuous dynamics (Solà 2017, eq. 238 without the gravity state; GM
bias terms added, `τ = ∞` → random walk):
```
δṗ = δv
δv̇ = −C[f_m − b_a]× δθ − C δb_a − C n_a
δθ̇ = −[ω_m − b_g]× δθ − δb_g − n_g
δḃ_g = −δb_g/τ_g + w_g,     δḃ_a = −δb_a/τ_a + w_a
```
`Qc = diag(VRW² I, ARW² I, K_g² I, K_a² I)`; a GM bias of steady std σ has `K = σ√(2/τ)`, and the
nominal GM bias decays as `b ← b e^{−Δt/τ}` so that `δb` obeys the model above.
`InsNoise` validates its parameters (densities finite and ≥ 0, τ > 0 or `inf`; τ ≤ 0 would make
the bias model unstable — defect D7). `InsNoise.from_sensor_params` builds it from the
sensor-model parameters (scale factors have no state). It rejects a sensor whose bias has a
Gauss–Markov part together with either a random-walk part or a constant turn-on bias: the GM
state decays every bias estimate to zero, so the constant/RW part would need a second,
non-decaying state per axis (defect D6). Constant + random walk remains allowed (the RW state
carries `b₀` through `P₀`).
Per IMU step, `F` is evaluated at the interval midpoint (mid-step attitude, mid-step GM bias
estimates `b e^{−Δt/2τ}`, averaged IMU) and discretised with Van Loan (default, exact for the
piecewise-constant F) or first order (`I + FΔt`, which is only first order globally). The Jacobian is verified against the
nonlinear kinematics by finite differences, and the covariance propagation against a direct
`solve_ivp` integration of the Lyapunov ODE (relative error 6.8×10⁻⁷, order 2.000).

### 3.3 Measurement update, injection and reset
Joseph-form update on the error state, then injection `p += δp, v += δv,
q ← q ⊗ Exp(δθ), b += δb` (Solà eq. 283) and covariance reset `P ← G P Gᵀ`,
`G = blockdiag(I₆, I − [½δθ]×, I₆)` (Solà eqs. 286–288). Aiding models (`linearize` returns
`(y, H, R)`): NED position, NED velocity, altitude (`H = −e_D`), heading
(`∂ψ/∂δθ` derived from `C_true ≈ C(I + [δθ]×)`, see `heading_jacobian`), airspeed
(`H_v = (v − w)ᵀ/|v − w|`, known wind).

**Input validation (D3, D9).** Each measurement checks its inputs when constructed and keeps its
own float64 copies: values must be finite (a NaN raises `ValueError: … non-finite …` instead of
the former misleading quaternion-normalisation error) and `R` must pass `as_noise_covariance`
(scalar variances must be ≥ 0), else `CovarianceError`.

**Innovation gate (D5).** Before an update the filter computes the NIS `yᵀS⁻¹y` against the
prior and rejects the measurement if `NIS > χ²_p(m)` (`scipy.stats.chi2.ppf(p, m)`), with
`p = gate_probability`, default **0.9999** (`DEFAULT_GATE_PROBABILITY`). A rejected measurement is
not applied and not stored; `update` returns an `UpdateResult` with `accepted=False`, the NIS,
the `threshold` and a zero gain (the correction actually applied), and a `MeasurementRejection`
(`t_valid`, `t_filter`, `kind`, `reason="innovation_gate"`, `nis`, `dof`, `threshold`) is appended
to `GnssInsEskf.rejections`; `run_gnss_ins` copies a run's rejections into `InsRun.rejections` and
logs only applied updates' NIS. Choice of 99.99 %: thresholds 15.14 / 18.42 / 21.11 for m = 1 / 2 / 3;
a consistent measurement is rejected with probability 1e-4 (about once per 17 min of 5 Hz position
+ velocity GNSS), and the truncation lowers the expected NIS of applied updates by only
`1 − F_{m+2}(χ²_p(m))/p` = 0.16 % / 0.092 % / 0.067 % (exact, from `E[X·1(X ≤ q)] = m F_{m+2}(q)`
for `X ~ χ²(m)`), far below the resolution of the Monte Carlo NIS/NEES tests, which still pass. A
gross outlier is never applied: before the gate a 1e5 m position outlier with position–attitude
correlation injected an 891 rad attitude correction and inflated `P_θθ` from 1e-2 to 1.97e3 rad².
`gate_probability=None` disables the gate; there is then no protection against outliers and no
small-angle check on the injected `δθ̂`. A gate cannot tell a gross outlier from a filter that has
become overconfident (e.g. after an unmodelled manoeuvre); a run of consecutive rejections in
`rejections` is the signal to re-initialise.

### 3.4 Delayed measurements
The filter keeps `history` seconds of epochs (prior state, prior covariance, accepted
measurements, IMU pair). A measurement valid at an earlier epoch is gated against the prior at
that epoch, inserted there, and the filter replays all later IMU steps and accepted measurements;
the result equals processing at the time of validity to round-off (tested). Gate decisions are
final: a measurement accepted earlier is re-applied on replay without re-gating, and a rejected
one is never stored. The update is **transactional** (D4): the measurement is stored and the
replayed priors are committed only after the whole replay succeeded, so a measurement that raises
(invalid, degenerate geometry, non-PD `S`) leaves state and history untouched; previously it
stayed in the history and broke every later delayed update in the window.
`t_valid` must be finite and lie on an IMU epoch (relative tolerance 1e-9): a `t_valid` later than
the filter time, or inside the history window but between IMU epochs, raises `ValueError` (D8;
previously both were silently dropped). Measurements older than the history are still dropped,
counted in `dropped_measurements` and recorded in `rejections` with `reason="outside_history"`.

### 3.5 Truth trajectories
`AnalyticTrajectory` takes closed-form `p, v, a` and 3-2-1 Euler angles with their rates; body
rates follow `p = φ̇ − ψ̇ sinθ`, `q = θ̇ cosφ + ψ̇ sinφ cosθ`, `r = −θ̇ sinφ + ψ̇ cosφ cosθ`
(verified against `2 Im(q*⊗q̇)`), specific force `f_b = C_bn(a − g_n)`.
`coordinated_turn` (constant ω_b and f_b, closed form checked) and `manoeuvring_turn` (oscillating
roll/pitch and altitude, non-commuting rotations) are provided.

**6-DOF telemetry adapter:** `feat/dynamics` had not landed on `main` when this module was
written, so no adapter to its telemetry channels exists yet. `TruthSamples.from_arrays(t, p, v,
q, omega_b, f_b)` is the seam: a 6-DOF run supplies NED position, NED velocity
(`C_nb·[u, v, w]`), the quaternion, body rates `[p, q, r]`, and specific force
`(F_aero + F_thrust)/m` in body axes; mapping its channel names is the follow-up.

## 4. Consistency and tuning (`consistency.py`)

* `nees(e, P)`, `nis(y, S)` via Cholesky solves.
* `chi2_interval(dof, N, conf)`: for the run-average ε̄ with `N ε̄ ~ χ²(N·dof)`.
* `bonferroni_check(samples, dof, epochs, family_confidence)`: per-epoch level
  `(1 − conf)/K` keeps the family-wise false-alarm ≤ 1 − conf regardless of correlation between
  epochs (Bonferroni inequality). Used for all Monte Carlo acceptance rules.
* `average_consistency`: run-average per epoch and fraction inside the plain interval (reported).
* `run_rng(seed, j)` / `monte_carlo(run, N, seed)`: run `j` uses
  `PCG64(SeedSequence(seed, spawn_key=(j,)))`, independent of execution order.
* `allan_deviation` (non-overlapping, Woodman 2007 eq. 19), `avar_white_relative_std(M)`:
  for white noise the `M` cluster means are i.i.d. (variance σ²); the `M − 1` differences have
  variance 2σ² and lag-1 covariance −σ²; with `Cov(a², b²) = 2Cov(a, b)²` for zero-mean
  Gaussians, `Var(Σd²) = 8(M−1)σ⁴ + 4(M−2)σ⁴`, so
  `Var(AVAR̂)/AVAR² = (2(M−1) + (M−2))/(M−1)² ≈ 3/M`.
* Tuning helpers: `white_noise_density_from_allan` (fit of the −½ slope, value at τ = 1 s gives
  ARW/VRW, Woodman §5.1), `covariance_scale_from_nis` (mean NIS/m as a diagnostic),
  `sample_variance_bounds`.

## 5. Validity domain and limitations
* Additive Gaussian noise only (no augmented-state UKF); EKF/UKF accuracy is limited to mildly
  nonlinear problems — check NEES for each application. The UKF is measurably overconfident on a
  strongly nonlinear range–bearing benchmark (§1.4: ANEES 104 at α = 1e-3, 5.8 at α = 1, vs ≤ 4.50).
* The UKF default α = 1e-3 is the literature value, not a measured optimum. It diverges on the
  UNGM benchmark, where α = 1 is best, and α = 1 costs 2.6× first-update RMSE on strong
  range–bearing at n = 40 (§1.4). Set α for the problem.
* Noise covariances formed by arithmetic with cancellation are rejected unless their round-off
  is declared with `atol` (§1, D-035). `van_loan_bounded`'s expm term is an estimate, not a bound.
* GNSS/INS innovation gate at 99.99 % by default (§3.3): ≈ 1e-4 false rejections per update;
  disabled with `gate_probability=None`.
* GNSS/INS: flat Earth, constant gravity, short horizons (§3.1); loosely coupled (no
  pseudoranges); white GNSS errors; no lever arms; no scale-factor or misalignment states;
  aiding epochs on the IMU grid; |pitch| < 90° for the heading measurement.
* Initial alignment is not provided — the filter needs an initial attitude within its
  linearisation range (the tests use 1°/1°/3° 1σ).
* Performance: ~0.14 ms per IMU step (Van Loan with a 30×30 `expm`) in CPython — fine for
  studies, not a real-time implementation.

## References
See SOURCES.md: [SOLA2017], [WOODMAN2007], [WAN2000], [HIGHAMMARY2019], [ARULAMPALAM2002],
[RILEY2008], [NIMA-TR8350.2], [NIST-SP811].
Van Loan (1978) is cited for attribution only (not consulted; identity derived above).
