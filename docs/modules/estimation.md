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

**Noise-covariance validation.** Every `Q` passed to `predict` and every `R` passed to `update`
(KF, EKF, UKF, and every GNSS/INS aiding measurement) goes through `as_noise_covariance`, which
raises `CovarianceError` unless the matrix is finite, square, symmetric and positive
**semi**-definite (a zero or singular `Q`/`R` is legal). Being a covariance does not depend on
units (`M` is PSD iff `D M D` is, for positive diagonal `D`), so the checks are scale-free, with
`NOISE_COV_RTOL = 1e-9`: (1) each variance `Mᵢᵢ ≥ −1e-9·max_j|Mᵢⱼ|`; (2) with `dᵢ = √Mᵢᵢ`,
symmetry `|Mᵢⱼ − Mⱼᵢ| ≤ 1e-9·dᵢdⱼ` and `λ_min(C) ≥ −1e-9·max|C|` for the correlation matrix
`Cᵢⱼ = Mᵢⱼ/(dᵢdⱼ)` over components with `dᵢ > 0`; (3) a zero-variance component must have zero
covariances (up to `1e-9·max|M|`, since it has no scale of its own). An earlier version measured
everything relative to the largest entry, which accepted `diag(1e6, −1e-4)` (the rejected
`diag(1, −1e-4)` in other units; re-check defect R1). Rationale: forming a covariance from products (`G Qc Gᵀ`,
`Φ P Φᵀ`, a matrix exponential) perturbs it by a few `kε ≈ 1e-14…1e-12` relative, so 1e-9
leaves three orders of margin for round-off, while a modelling error (sign, typo) is O(1)
relative. Before this check an indefinite `Q` or `R` silently produced a negative-definite `P`
in the KF/EKF (verification defect D2). On failure the filter state is unchanged.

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

whereas the true variance is `4μ²σ² + 2σ⁴`; so β = 2 is exact for every α. Defaults:
`α = 1, β = 2, κ = 0`. α = 1 replaced the often-quoted 1e-3 after the independent α study
(verification report §11, `validation/scripts/ukf_alpha_study.py`, 2000 runs per setting, n = 4):
first-update ANEES 5.90 vs 101 on the strong range–bearing case, 4.06 vs 4.44 on a mildly
nonlinear case, identical on a linear case, and a 600× lower covariance round-off floor
(W₀ = 0 instead of −999 999). Trade-off: the first-update RMS error of the strong case is larger
(19.7 m vs 16.1 m), smaller from step 5 on. Re-check for large n. The square root is the lower Cholesky factor (columns).
Weighted means are accumulated relative to the central point (`ȳ = 𝒴₀ + Σ Wᵢ(𝒴ᵢ − 𝒴₀)`) to
avoid cancelling `|W₀| ≈ 1/α²`. The update is `P⁺ = P⁻ − K S Kᵀ` (no `H` → no Joseph form),
followed by symmetrisation; loss of definiteness is reported at the next sigma-point draw.
Residual round-off is O(ε‖x‖/α²), inherent to points spaced α√n·σ from the mean.

**Method limitation: the UKF is not consistent under strong nonlinearity.** The scaled UT gets
the mean and covariance of a nonlinear map right only to second order; for a general quadratic in
n > 1 dimensions it misses the off-diagonal Hessian contributions to the variance (derived in the
verification report §1). With α = 1e-3 (the previous default) the sigma points sit at
±α√n·σ ≈ ±2e-3σ, so the UT degenerates to a second-order Taylor expansion at the mean. The independent verification
(§4 of `estimation-verification.md`, `tests/verify_estimation_nonlinear.py`) measured this on a
2-D range–bearing tracking benchmark (target at 200 m, σ_pos,prior = 50 m, R = diag(1 m²,
(0.01 rad)²), N = 200 runs, ANEES with 4 dof; Bonferroni bounds [3.537, 4.495]):

| Filter | ANEES k = 1 | k = 5 | k = 30 | time-mean |
|---|---|---|---|---|
| EKF (analytic Jacobian) | 208.8 | 58.2 | 3.783 | 29.7 |
| UKF α = 1e-3 (previous default), β = 2, κ = 0 | 104.2 | 32.2 | 3.783 | 16.8 |
| UKF α = 1 (default), β = 2, κ = 0 | 5.807 | 4.476 | 3.779 | 4.25 |
| Oracle: LMMSE update with exact moments, k = 1 | 4.088 | — | — | — |

Both UKFs are overconfident at the first updates (the two `test_ukf_is_consistent_on_range_bearing_benchmark`
cases are kept as strict xfails documenting this). The exact-moment oracle is consistent and the
UKF reproduces the derived UT moments to round-off, so this is the method's moment error, not an
implementation error. All three filters converge to consistency once the posterior is small
relative to the range (k = 30). Even the α = 1 default is outside the band at the first update,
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
See SOURCES.md: [SOLA2017], [WOODMAN2007], [WAN2000], [RILEY2008], [NIMA-TR8350.2], [NIST-SP811].
Van Loan (1978) is cited for attribution only (not consulted; identity derived above).
