# Validation report: `aeroforge.estimation`

Run: `uv run pytest -q -s -rA` on branch `feat/estimation`, 2026-12-10, macOS (arm64), Python
3.13.7, NumPy 2.5.5, SciPy 1.18.1. Result: **47 passed** in 106 s (all estimation tests, including
the `slow` Monte Carlo tests, plus the existing smoke test). `uv run ruff check python tests`:
clean. Numbers below are copied from the test output; where a test prints nothing, the entry
states the assertion and its tolerance and that it passed.

Status claim: **implemented**. Independent review:
[`estimation-verification.md`](estimation-verification.md); its defects D1–D9 are fixed (see §10
there). **Re-run after the fixes** (2026-12-10, same machine): `uv run pytest -q -rA -s
tests/verify_estimation_*.py tests/test_estimation_*.py` (slow included) → **157 passed, 2
xfailed** in 298 s (the 2 xfails are the refuted UKF hypothesis H2, a documented method
limitation). The innovation gate added for D5 changed the GNSS/INS Monte Carlo numbers below
slightly; they are updated from that run, with the pre-fix values in parentheses. All other
numbers in this report were reproduced unchanged.

All tolerances were fixed in the test source before the run; none was changed after a failure.
Two test-design errors were found and corrected during development (not tolerance changes):
the delayed-measurement test initially compared against GNSS fixes that the delayed filter could
not yet have received at the end of the run, and the outage test initially used an ad-hoc bound,
replaced by the derived Minkowski bound below.

Sensor values in all tests are illustrative (`ILLUSTRATIVE_*` presets or round test numbers);
none describes a real product.

## 1. Filters and discretisation (`tests/test_estimation_filters.py`)

| Check | Reference | Tolerance (justification) | Result |
|---|---|---|---|
| Quaternion ↔ DCM ↔ 3-2-1 Euler, 4 attitudes | `Rz Ry Rx` explicit; oracle `scipy.spatial.transform.Rotation('ZYX')` | 1e-14 abs (ulps of O(1)) | pass |
| Hamilton product composes DCMs; Exp/Log round trip; small-angle branch continuity | `C(qa⊗qb)=C(qa)C(qb)`; oracle `Rotation.from_rotvec` | 1e-14 / 1e-12 / 1e-15 | pass |
| Van Loan, double integrator | closed form `q[[Δ³/3, Δ²/2],[Δ²/2, Δ]]` (derived) | 1e-13 rel | pass |
| Van Loan, random 4-state F, G (oracle) | `expm`; `scipy.integrate.quad_vec` of the Q_d integral (epsrel 1e-13) | 1e-10 rel | pass |
| First-order discretisation convergence | Van Loan | observed order ∈ [1.8, 2.2] | pass |
| KF steady state = DARE | `scipy.linalg.solve_discrete_are(Fᵀ, Hᵀ, Q, R)` | 1e-10 rel (contraction ⇒ round-off × 1/(1−ρ)) | pass |
| Joseph form = `(I−KH)P` at optimal gain | algebraic identity | 1e-13 abs | pass |
| Non-PD / NaN covariances raise `CovarianceError` with eigenvalue message | — | exact | pass |
| KF covariance vs Monte Carlo (400 runs, 3 states) | ANEES ~ χ²(3N)/N | Bonferroni, 2 epochs, family-wise 1 % | pass |
| UKF ≡ KF on linear-Gaussian system, α = 1e-3 and α = 1 | exactness of the UT for linear maps | `20·100·ε/α²` rel (round-off ∝ 1/α²) | pass |
| EKF ≡ KF, analytic Jacobians / central differences | identical arithmetic / exact FD of a linear map | 1e-13 / 1e-8 rel | pass |
| UKF ≡ EKF with a known input | as above | 1e-12 | pass |
| Sigma points reproduce prior mean/cov (3 α, κ settings) | moment matching | `100·ε/α²` | pass |
| β = 2 exact for `y = x²`, x Gaussian (α = 1e-2, 0.5, 1) | analytic: UT variance `4μ²σ² + βσ⁴` vs true `4μ²σ² + 2σ⁴` | `100·ε/α²` rel | pass |

## 2. Nonlinear benchmark (`tests/test_estimation_nonlinear.py`, `slow`)

Damped pendulum, RK4 transition (Δt = 0.05 s), `z = L sin θ`, N = 100 seeded runs × 100 steps.
Acceptance: run-averaged NEES (2 dof) and NIS (1 dof) at k ∈ {20, 40, 60, 80, 100} inside the
two-sided χ² interval at per-epoch confidence 99 % (Bonferroni ⇒ family-wise false-alarm ≤ 5 %
per statistic).

| Filter | ANEES at the 5 epochs | bounds | ANIS at the 5 epochs | bounds | epochs in 95 % NEES band | time-mean ANEES |
|---|---|---|---|---|---|---|
| EKF | 1.966 2.272 1.749 1.933 2.352 | [1.522, 2.553] | 0.933 0.880 0.954 0.852 0.909 | [0.673, 1.402] | 0.931 | 1.883 |
| UKF | 1.966 2.273 1.750 1.935 2.353 | [1.522, 2.553] | 0.933 0.880 0.955 0.852 0.909 | [0.673, 1.402] | 0.931 | 1.884 |

Both pass. Observation: EKF and UKF agree to ~1e-3 here, i.e. this benchmark is only mildly
nonlinear; it validates consistency of both implementations but does not discriminate between them.

## 3. Sensor models (`tests/test_estimation_sensors.py`)

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Same seed ⇒ identical output; different seed differs | — | bitwise | pass |
| `y = (1+s)x + b₀` with noise off | model definition | 1e-15 | pass |
| White-noise ADEV, N = 1e-3 rad/√s, Δt = 0.01 s, 2·10⁶ samples, τ = 0.1/1/10 s | `N/√τ` (derived; Woodman 2007 §5.1) | 5 × ½·√((2(M−1)+(M−2))/(M−1)²) per τ = 0.0097 / 0.0306 / 0.0968 | measured ADEV/expected − 1 = −0.00050 / −0.00208 / +0.01223: pass |
| ADEV slope τ = 0.1 → 10 s | −½ | ±0.0242 (worst-case log error of the per-point bounds) | **−0.4973**: pass |
| ARW recovered by `white_noise_density_from_allan` | N | largest per-point bound | pass |
| Bias random walk: Var r(T) = K²T (3000 axis-runs) | derived | χ² 99.9 % interval on s²/σ² | pass |
| Gauss–Markov: stationary variance σ² at both ends; corr(lag τ) = e⁻¹ (3000 axis-runs) | exact GM discretisation | χ² 99.9 %; Fisher-z 4σ | pass |
| GNSS: latency, outage removal (239 of 301 fixes kept), per-axis position/velocity noise variance, stream independent of outages | model definition | exact; χ² 99.9 % | pass |
| Baro / heading / pitot (with wind) noise variance; baro mean; heading wrap range | model definition | χ² 99.9 %; 4σ/√n | pass |

## 4. Trajectories, strapdown, GNSS/INS (`tests/test_estimation_ins.py`)

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Coordinated turn: ω_b = [0, Ω sinφ, Ω cosφ], f_b = [0, 0, −g/cosφ], radius V/Ω | analytic (derived in `trajectory.py`) | 1e-15 / 1e-13 | pass |
| Euler-rate → body-rate formula | `2 Im(q*⊗q̇)`, central differences h = 1e-5 s | 1e-8 | pass |
| Strapdown, perfect sensors, manoeuvring turn, 30 s: max errors at Δt = 0.02/0.01/0.005 s | analytic truth | observed order ∈ [1.8, 2.2] | position 1.47e-3 / 3.68e-4 / 9.21e-5 m; velocity 1.02e-4 / 2.55e-5 / 6.38e-6 m/s; attitude 3.15e-6 / 7.87e-7 / 1.97e-7 rad; orders 2.0000 (all six): pass |
| Strapdown, constant-rate turn, 60 s | exact attitude update for constant ω | attitude error < 1e-11 rad; position order ∈ [1.8, 2.2] | pass |
| Error-state F vs nonlinear kinematics | FD Jacobian of exact flows (h = ε = 1e-3) | 1e-4 abs | pass |
| Heading and airspeed measurement Jacobians | central differences | 1e-8 | pass |
| Covariance propagation (no aiding, 20 s) vs Lyapunov ODE (oracle `solve_ivp` DOP853, rtol 1e-11) | oracle | ≤ 1e-3 rel at Δt = 0.01 and order ∈ [1.8, 2.2] | max rel diag(P) error 2.735e-6 (Δt 0.02), **6.838e-7** (Δt 0.01), order 2.000: pass |
| Delayed GNSS (0.3 s latency) via rewind/replay = processing at time of validity | second filter without latency | 1e-9 m, 1e-12 (q, P) | pass; stale fix dropped and counted |
| Outage (30 s, single run): σ_p non-decreasing; below Minkowski bound; recovery | derived bound (test docstring) | bound; 1.2 × pre-outage at t = 90 s | √tr P_pp: 0.422 m at 39.9 s → 3.610 m at 70.2 s, bound 31.781 m: pass |
| Gauss–Markov nominal-bias decay | `b e^{−Δt/τ}` | 1e-14 rel | pass |

### GNSS/INS Monte Carlo (`slow`)
N = 50 seeded runs, 120 s at 100 Hz, manoeuvring turn, GNSS 5 Hz with 0.1 s latency and an
outage 40–70 s, illustrative IMU. Acceptance: ANEES (15 dof) at t ∈ {20, 55, 70, 75, 120} s
inside χ² bounds with Bonferroni per-epoch confidence 1 − 0.04/5 (family-wise ≤ 4 %); ΣNIS over
all runs and measurements inside the two-sided 99 % χ²(Σm) interval (1 %). Total ≤ 5 %.

| Quantity | Measured | Bounds | Result |
|---|---|---|---|
| ANEES at 20/55/70/75/120 s | 14.70, 13.35, 14.02, 14.17, 14.08 (pre-fix 14.70, 13.35, 14.02, 14.16, 14.06) | [13.03, 17.13] | pass |
| ΣNIS / dof (applied updates) | 134 412.3 / 134 691 (mean NIS/dof 0.9979) (pre-fix 134 477.6 / 134 700, 0.9983) | [133 357.8, 136 031.7] | pass |
| Innovation-gate rejections (p = 0.9999) | 3 of 44 900 measurements, 9 dof (expected 4.49) | ≤ 12 (Binomial 99.9 % quantile) | pass |
| Fraction of all epochs with ANEES in the plain 95 % band [13.52, 16.56] (informational) | 0.9051 | — | — |
| Time-mean ANEES (informational) | 14.294 (pre-fix 14.295; expected 15) | — | — |
| Mean RSS position σ at 39.8 / 55 / 70 / 90 s | 0.424 / 1.278 / 3.57 / 0.441 m | — | — |

Observation (corrected after independent review, finding F1): the time-mean ANEES of 14.3 and
band fraction 0.905 were first read here as mild conservatism and attributed to the trapezoidal
averaging of white noise. Both readings were wrong. With N = 1000 runs the time-mean ANEES is
15.025 ± 0.115 (run-level SE), and every window and 3-state block is nominal. The 50-run value is
1.6 SE low, which is an ordinary draw. The band fraction treats strongly correlated epochs as
independent. The trapezoid effect is ≲ 1e-4 in ANEES (`estimation-verification.md` §3).
Report time-averaged ANEES with its run-level SE.

## 5. Not verified / open items
* No comparison against published benchmark data or an independent GNSS/INS implementation
  (would be needed for *benchmark validated*).
* 6-DOF telemetry adapter not written (`feat/dynamics` not merged at the time of writing).
* Wan & van der Merwe eq. 15 not machine-readable in the copy consulted (weights verified
  analytically instead); Van Loan (1978) not consulted (identity derived and checked by quadrature).
