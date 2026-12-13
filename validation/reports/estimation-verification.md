# Independent verification: `aeroforge.estimation` (PR #21)

Verifier: independent review agent (did not write the module). Branch `verify/estimation`, based on
the PR head `3eaa41c`. Date 2026-12-10, macOS arm64, Python/NumPy/SciPy from `uv.lock`.
The PR's own tests, docs and validation report were **not** used as evidence; every check below
is a new test in `tests/verify_estimation_*.py` (collected via `python_files`, added to
`pyproject.toml` as on `verify/model`) or the script `validation/scripts/estimation_conservatism.py`.

Run: `uv run pytest -q -rA tests/verify_estimation_*.py` → **56 passed, 14 xfailed**
(`slow` included; 12 strict xfails document defects D1–D9 of §7, 2 are the refuted UKF
hypothesis H2 of §4, one per α). The PR's own suite still passes unchanged (§8). Numbers below are copied
from test output.

Rules followed: tolerances, Monte Carlo sizes and false-alarm rates were written in the test
before the first run; none was changed after a failure. Two of *my own* test-design errors were
fixed during development (not tolerance changes): a zsh word-splitting error in the MC launcher,
and the LMMSE oracle initially mixed the analytic `P₀` with sample cross-moments (non-PSD
posterior); it now uses one consistent sample.

References: all reference values are the verifier's own derivations (written out in the test
docstrings) or independent numerical oracles (SciPy `expm`, `solve_ivp` DOP853, Monte-Carlo
exact moments, exact discrete-time quadratic forms). No literature value is used, and no new
entry is added to `SOURCES.md`. I did not re-read Solà (2017) or Wan & van der Merwe (2000);
the conventions they are cited for were re-derived instead.

## Decisions this report relies on

- **Accuracy policy:** Claims labelled "rigorous" or "pre-registered" must be backed by proof or git-history evidence; unsupported claims are defects.
- **Noise-covariance acceptance and UKF α policy (`docs/modules/estimation.md` §1, §5):**
  - *Strict by default, unit-invariant:* `as_noise_covariance(M, n, name)` rejects negative variances, requires zero-variance rows/columns to be identically zero, enforces asymmetry / `|corr| - 1` / `-λ_min(corr) ≤ τ(n) = 2n(n+2)·u`, rejects overflowing scaled intermediates, and projects numerically indefinite accepted matrices to Gram form. Undeclared round-off on cancellation-dominated products is rejected by design.
  - *Declared round-off (`atol`):* `as_noise_covariance(..., atol=...)` / `check_noise_covariance` accepts computed matrices using rigorous/labelled bounds (`congruence_bound`, `first_order_bounded`, `van_loan_bounded` with separated `atol_rigorous`/`atol_estimated`). Redesigned across rounds 3–6 (§16, §18.5, §22.7) to reject only on an exact certificate of infeasibility (asymmetric pair, exact-rational test vectors from `M` alone, exact 2×2 submatrix check, and fraction-free Bareiss integer spectral certificate on `sym(M) + r·I` with zero rows removed first, power-of-two rescaling across the full binary64 range, and a per-call cost budget of ~0.7 s covering every `n ≤ 20`).
  - *No default UKF α:* `MerweScaledSigmaPoints` and `UnscentedKalmanFilter` require `alpha` explicitly (omitting it raises `TypeError` pointing to `docs/modules/estimation.md` §1.4), because the pre-registered 8-benchmark study found no single α consistency-admissible everywhere.
  - *Internal computed covariances:* every ESKF step validates its discretised `Q_d` via the declared path.
- **Bounded exact-arithmetic budget principle:** Consistent with AeroForge's exact control-margin path (exact rational work bounded per call and covering every `n ≤ 20` input), exact arithmetic in the covariance spectral certificate carries a stated per-call cost budget and falls back cleanly with an explicit flag (`spectral_test = "over_budget"`) above it.

## 1. Generic filter equations (`verify_estimation_equations.py`)

| Check | Independent reference | Tolerance (why) | Result |
|---|---|---|---|
| Joseph form, **sub-optimal** random gains, n,m ∈ {(1,1),(4,2),(6,3),(9,9)} | `Cov(e⁺) = A·blkdiag(P,R)·Aᵀ`, `A = [I−KH, −K]` | 1e-12 rel (few O(1) products) | pass |
| KF optimal update | information form `(P⁻¹+HᵀR⁻¹H)⁻¹`, `K = P⁺HᵀR⁻¹`, NIS = yᵀS⁻¹y | 1e-10 rel (cond ≤ 1e2) | pass |
| KF predict | `F x + B u`, `F P Fᵀ + Q` | 1e-13 | pass |
| Van Loan Φ, Q_d: random 6-state + G, defective Jordan block, the 15-state INS F | Φ: `scipy.linalg.expm`; Q_d: Lyapunov ODE `Q̇ = FQ+QFᵀ+W`, DOP853 rtol 1e-12 (fine numerical integration) | Φ 1e-12 rel; Q_d 1e-8 rel; symmetric, PSD | pass |
| Van Loan scalar OU | `Q_d = (qτ/2)(1−e^{−2Δt/τ})` (derived) | 1e-12 rel | pass |
| `first_order` | must be O(Δt²) from Van Loan | local order ∈ [1.9, 2.1] | pass |
| UT, affine maps, 4 (α,β,κ) sets | exact mean `Aμ+b`, cov `APAᵀ`; sigma points reproduce (μ, P) | `1e3·ε/α²` | pass |
| UT, quadratic maps `xᵀAx + cᵀx`, n = 1 and 4 | exact Gaussian moments; and the verifier-derived UT result: mean exact, cross-cov exact, `Var_UT = gᵀg + s²ΣD_ii² + (β−α²)(ΣD_ii)²` (exact iff n = 1 and α²κ+β = 2) | `1e4·ε/α²` | pass (all four sets match the derived UT formula to round-off; exact in 1-D for β = 2, κ = 0) |
| Scaled-UT weights | `λ = α²(n+κ)−n`, `W₀ᵐ = λ/(n+λ)`, `W₀ᶜ = W₀ᵐ + 1−α²+β`, `Wᵢ = 1/(2(n+λ))` | 1e-14 | pass |
| EKF Jacobian convention | `J[i,j] = ∂fᵢ/∂xⱼ`; predict linearises at x̂_{k\|k}, update at x̂_{k\|k−1}; hand-computed EKF step (analytic and FD Jacobians) | 1e-12 (analytic) / 1e-8 (FD) | pass |
| UKF ≡ KF on linear-Gaussian, 50 steps, α = 1e-3 | exactness of UT for affine maps | 1e-7 (≈ ε/α² per step) | pass |

Note: the derived n-D UT variance shows the scaled UT *cannot* reproduce the exact variance of a
general quadratic in n > 1 (off-diagonal `D` terms are missed); this is a property of the
method, not a code defect, and it matters in §4.

## 2. GNSS/INS error-state model (`verify_estimation_ins.py`)

Verifier derivation (module docstring of the test file): local/right attitude error
`q_t = q ⊗ Exp(δθ)`, IMU `ω_m = ω + b_g + n_g`, `f_m = f + b_a + n_a`, `δb = b_t − b̂`.

| Check | Reference | Tolerance | Result |
|---|---|---|---|
| F, G, Qc of `error_dynamics` | own derivation: `δv̇ = −C[f̂]×δθ − Cδb_a − Cn_a`, `δθ̇ = −[ω̂]×δθ − δb_g − n_g`, `δḃ = −δb/τ + w` | 1e-15 | pass (identical) |
| `inject`/`error_to` inverse; perturbation is right/local (`C_t = C·Exp`) and not left | direct DCM products | 1e-14; left differs by > 1e-3 | pass |
| Reset Jacobian `I − ½[δθ̂]×` | FD of the exact reset map `Log(Exp(δθ̂)*⊗Exp(δθ))` | ≤ \|δθ̂\|² (BCH 3rd order); `I + ½[·]×` rejected | pass — reset sign/convention consistent with the local error |
| Reset applied in `_correct` | `G·P_Joseph·Gᵀ` assembled by hand, \|δθ̂\| > 1e-2 | 1e-10 rel | pass |
| Gravity sign / specific-force frame | at rest any attitude `f_b = −C_nbᵀ[0,0,g]` ⇒ v ≡ 0; free fall `v_D = g t`; nose-east body-x thrust ⇒ +East | 1e-12 / 1e-14 | pass |
| Quaternion update order `q ⊗ Exp(ω̄Δt)` | `q̇ = ½ q⊗[0,ω]` by DOP853 (rtol 1e-12), time-varying ω | order ∈ [1.8, 2.2]; left product ≫ error | pass |
| **Linearised vs nonlinear propagation** (2 s, manoeuvring turn, ε·δx on all 15 states) | odd part `(D(ε)−D(−ε))/2` vs `εΦδx` (Φ = filter's own product of step matrices, captured); even part must scale ε² | lin. rel ≤ 2e-3 at Δt = 0.01 and order ∈ [1.6, 2.4]; even ratio 4 ± 10 % | **RW biases: pass** — rel. mismatch 2.22e-6 / 5.65e-7 (Δt 0.02/0.01), order 1.97; even ratio 4.000; residual at ε = 1 is the even (second-order) part. **GM biases (τ = 20 s): fails order** — 1.94e-4 / 9.67e-5, order 1.00 → defect D1 |
| Nominal mechanisation with GM bias | truth with decaying bias `b₀e^{−t/τ}` | order ∈ [1.8, 2.2] | **fails**: position error 1.29e-2 / 6.48e-3 / 3.24e-3 m (Δt 0.02/0.01/0.005), order 1.00 (same harness with τ = ∞: 6.0e-4 / 1.5e-4 / 3.8e-5 m, order 2.00) → D1 |
| Position/velocity/altitude H | exact `h(x̂⊕δx) − h(x̂) = Hδx` | 1e-12 | pass (altitude sign `∂z/∂p_D = −1` correct) |

## 3. The reported "mild conservatism" (time-mean ANEES 14.3, 90.5 % in band)

Method: `validation/scripts/estimation_conservatism.py` reproduces the PR scenario exactly (with the
PR's seed it returns the PR's numbers: time-mean ANEES **14.295**, band fraction **0.9051**,
ΣNIS/dof 0.998). It records per run the 15-state NEES and the marginal 3-state block NEES
(χ²(3) each if consistent). Sampling error is computed from **independent runs only**: each run's
time-average is one i.i.d. sample, SE = std/√N — this needs no model of the strong correlation
of NEES between epochs of one run, which the PR's "fraction of epochs in band" ignores.

| Variant (truth only; filter unchanged) | N | time-mean ANEES ± SE | pre-outage / outage / post | block NEES p, v, θ, b_g, b_a (each ± ≈0.03–0.07) | ΣNIS/dof |
|---|---|---|---|---|---|
| baseline, PR seed 20261210 | 50 | 14.295 ± 0.437 (z = −1.6) | 14.54 / 13.71 / 14.37 | 2.98, 3.05, 2.65, 2.84, 2.48 (± 0.12–0.23) | 0.998 |
| baseline, seed 7 | 1000 | **15.025 ± 0.115** (z = +0.2) | 14.96 / 15.06 / 15.05 | 2.976, 2.967, 3.017, 3.080, 2.941 | 1.000 |
| no_white: truth ARW = VRW = 0 | 1000 | 12.310 ± 0.106 | 13.81 / 11.72 / 11.34 | 2.947, 2.790, 2.888, 2.938, 2.871 | 0.999 |
| no_bias_rw: truth bias random walk = 0 | 500 | 13.851 ± 0.149 | 14.68 / 13.91 / 13.09 | 2.924, 2.876, 2.936, 2.837, 2.868 | 0.999 |
| small_init: initial θ, bias σ ÷ 10 in truth draw **and** P₀ | 500 | 14.817 ± 0.162 (z = −1.1) | 14.86 / 15.05 / 14.63 | 2.972, 2.993, 2.983, 2.965, 2.939 | 0.999 |

(Raw JSON: `validation/scripts/estimation_conservatism_results.jsonl`. The two sensitivity rows
deliberately mismatch truth and filter; they show that the ANEES responds strongly to the noise
the filter models, i.e. the test can detect a real mismatch of this kind.)

Findings, with evidence:

1. **Not a defect — sample size.** With 1000 runs the time-mean ANEES is 15.025 ± 0.115, every
   window (aided, outage, recovery) and every 3-state block is at its nominal value within ≈1 SE,
   and 100 % of epochs fall inside the (narrower) N = 1000 95 % band. The PR's 14.295 is 1.6
   run-level SE below 15 — an unremarkable draw. The "90.5 % of epochs in band" statistic has no
   0.95 expectation-with-small-variance interpretation when epochs are correlated over tens of
   seconds (bias and heading errors), so it should not be read as evidence of conservatism.
2. **The PR's trapezoid explanation is wrong in magnitude.** Averaging consecutive white samples
   only removes the last half-sample of white-noise variance at an epoch, ½N²Δt per axis (gyro:
   ½·(2.9e-5 rad/√s)²·0.01 s ≈ 4e-12 rad², against P_θθ ≈ 1e-6 rad²), and keeps all
   low-frequency power, so its expected effect on ANEES is ≲ 1e-4. Empirically, the 1000-run
   baseline limits the net effect of *all* causes to |ΔANEES| < 0.35 (3 SE). For scale,
   removing *all* truth white noise lowers the ANEES by 2.72 (`no_white`) — a mismatch of that
   kind is easily visible, and none is present in the baseline.
3. Other candidate causes are excluded by direct checks: Q discretisation (Van Loan exact vs ODE,
   §1; PR covariance-vs-Lyapunov check), reset Jacobian (present and correct, §2), initial
   covariance (`small_init`: 14.82 ± 0.16, consistent), linearisation (§2 perturbation test, second-order residual 4e-3
   at large perturbations).

No fix is required; the investigation script and a slow test
(`test_gnss_ins_time_average_nees_with_run_level_standard_error`: PR seed, N = 50, accept
\|mean − 15\| ≤ 4.5 SE → 14.295 ± 0.437, z = −1.61: pass, 203 s) are added. Recommendation: report
time-averaged ANEES with run-level SE (or use N ≥ 500) in the PR's validation report and drop
the trapezoid attribution.

## 4. Strongly nonlinear benchmark: range–bearing tracking (`verify_estimation_nonlinear.py`)

Scenario fixed before running (justified analytically in the test docstring): 2-D NCV target at
200 m, sensor at the origin, `R = diag(1 m², (0.01 rad)²)`, prior σ_pos = 50 m. Second-order
Taylor terms are ≈ 6× the noise for both range (`σ⊥²/2r = 6.25 m`) and bearing
(`σ_rσ⊥/r² = 0.0625 rad`). N = 200 seeded runs; ANEES (4 dof) at k ∈ {1, 5, 30}, two-sided,
per-epoch confidence 1 − 0.05/3 (family-wise false alarm ≤ 5 %): bounds [3.537, 4.495].
Hypotheses stated in advance: H1 EKF fails at k = 1; H2 the UKF (α = 1e-3 and α = 1) passes.

| Filter | ANEES k = 1 | k = 5 | k = 30 | time-mean |
|---|---|---|---|---|
| EKF (analytic Jacobian) | 208.8 | 58.2 | 3.783 | 29.7 |
| UKF α = 1e-3 (default), β = 2, κ = 0 | 104.2 | 32.2 | 3.783 | 16.8 |
| UKF α = 1, β = 2, κ = 0 | 5.807 | 4.476 | 3.779 | 4.25 |
| Oracle: LMMSE update with exact moments (M = 20 000 samples/run), k = 1 | **4.088** | — | — | — |

* H1 confirmed. **H2 refuted** for both α (kept as a strict xfail, *not* a code defect).
* The exact-moment LMMSE oracle is consistent (E[NEES] = n holds exactly for it), and the UKF
  code reproduces the derived UT moments to round-off (§1), so the UKF's overconfidence is the
  scaled UT's moment error, not an implementation error. With the default α = 1e-3 the UT
  degenerates to a second-order Taylor expansion at the mean (points at ±2e-3σ), which here is
  only 2× better than the EKF; α = 1 is ≈ 20× better.
* Ranking (UKF α=1 < UKF α=1e-3 < EKF at k = 1) and convergence of all three at k = 30 are
  asserted and pass.
* Recommendation (F3): document that α = 1e-3 makes the UKF a local second-order filter, and
  consider α ≈ 1 (or β/κ choices per problem) as the default for problems with large prior
  uncertainty; the PR's pendulum benchmark could not show this (EKF ≡ UKF to 1e-3 there).

## 5. Sensor models (`verify_estimation_sensors.py`)

AVAR references derived in the module docstring; an *exact* discrete-time AVAR (quadratic form in
the driving noise) is the oracle; MC rule: R = 100 series × 3 axes, |mean − exact| ≤ 4.5 SE.

| Check | Result |
|---|---|
| Bias random walk K = 2e-4, τ = 1…256 s: AVAR vs exact discrete | est/exact − 1 ∈ [−0.0066, +0.0028], \|z\| ≤ 0.53: pass. exact/continuous (`K²τ/3`) − 1 = 5e-3 at τ = 1 s → 8e-8 at 256 s (≤ 1.5Δt/τ) |
| RW ADEV slope | **+0.4990 ± 0.0104** (exact discrete 0.4996; continuous +½): pass |
| Gauss–Markov σ = 1e-3, T = 2 s: AVAR vs exact discrete, τ = 0.2…32 s | \|z\| ≤ 1.12: pass; exact/continuous − 1 ≤ 3.4e-2 (τ = 0.2 s) within the 2(Δt/T + Δt/τ) bound |
| GM plateau | analytic `AVAR = (σ²T²/τ²)(2a−3+4e^{−a}−e^{−2a})` peaks at τ*/T = **1.893**, ADEV*/σ = **0.6174**; MC at τ = 3.8 s: **0.6161**: pass |
| ARW / VRW units: Var ∫n dt = N²T, 600 integrals, χ² 99.99 % | gyro 1.0053, accel 0.9700 (band [0.791, 1.240]): pass |
| 0.1 °/√h and 10 °/h conversions of the illustrative gyro | exact: pass |
| GM driving density σ√(2/T) ⇒ stationary var σ² | pass |
| GNSS latency (`t_available = t_valid + L`), closed outage intervals incl. degenerate [a, a] | pass |
| Two delayed fixes arriving in reverse order of validity ≡ processing at t_valid | 1e-9 m / 1e-12: pass |
| Determinism: IMU/GNSS bitwise by seed; MC run j independent of N and execution order; full ESKF run bitwise reproducible | pass |

## 6. Adversarial inputs (`verify_estimation_adversarial.py`)

Handled correctly (regression tests): non-PD / NaN P₀ (KF, EKF, UKF) → `CovarianceError` with
eigenvalue; NaN measurement in KF/EKF/UKF rejected with state untouched; dt ∈ {0, <0, NaN, ∞} raises
in `van_loan` and `GnssInsEskf.propagate`; UKF non-PD posterior caught at next sigma draw; NEES of
indefinite P raises; a 1e12 innovation in the linear KF leaves P exact and NIS = y²/S. Defects in §7.

## 7. Defects and findings

Severity: **high** = can silently produce wrong estimates/covariances in normal use;
**medium** = silent corruption on invalid or abnormal input; **low** = accuracy/semantics issue
with small effect or misleading diagnostics.

| ID | Severity | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|
| D1 | low | `python/aeroforge/estimation/ins.py:406-412` | With Gauss–Markov biases the nominal mechanisation uses the start-of-step bias over the whole step and decays it afterwards, while Φ = exp(FΔt) decays it continuously: the nominal state and the linearisation become **first order** in Δt (6.5 mm after 10 s at Δt = 0.01 with a 0.3 m/s² bias, vs 0.15 mm for random-walk biases), contradicting the documented O(Δt²) scheme. Fix: use the step-averaged bias `b̂·(τ/Δt)(1−e^{−Δt/τ})` (or `b̂e^{−Δt/2τ}`) in `strapdown_step` and in the F evaluation. | `verify_estimation_ins.py::test_linearised_error_propagation_matches_nonlinear_difference[20.0]`, `::test_nominal_mechanisation_second_order_with_gauss_markov_bias` |
| D2 | medium | `kf.py:111,116,123`; `ekf.py:102,108,124` | KF/EKF accept indefinite Q and R (only shape/finiteness checked); e.g. `R = −0.5I` with `P = I` silently gives `P = −I`. (UKF detects it at the next sigma draw.) | `verify_estimation_adversarial.py::test_kf_rejects_indefinite_noise_covariances[Q,R]` |
| D3 | medium | `ins.py:419-424` | `GnssInsEskf` does not validate a measurement's R: indefinite R ⇒ negative-definite P silently. | `::test_eskf_rejects_indefinite_measurement_covariance` |
| D4 | medium | `ins.py:477` | A delayed measurement is appended to the epoch history *before* it is processed; if it is rejected (e.g. NaN) it stays, and every later delayed update whose replay crosses that epoch raises, for the whole history window. | `::test_rejected_delayed_measurement_does_not_poison_history` |
| D5 | medium | `ins.py:416-428` (no gate) | No innovation gating and no small-angle validity check: a 1e5 m GNSS outlier with position–attitude correlation injects an 891 rad attitude correction and the reset Jacobian inflates P_θθ from 1e-2 to 1.97e3 rad², silently. NIS is returned but the driver (`gnss_ins.py:117-124`) never uses it. | `::test_eskf_does_not_silently_apply_gross_outlier` |
| D6 | low | `ins.py:162-169` | `InsNoise.from_sensor_params` accepts a constant turn-on bias together with a Gauss–Markov bias; the GM state decays any constant bias to zero ⇒ inconsistent filter, silently. | `verify_estimation_sensors.py::test_ins_noise_rejects_constant_plus_gauss_markov_bias` |
| D7 | low | `ins.py:136-159` | `InsNoise` has no validation: negative τ (unstable bias model), negative densities accepted. | `::test_ins_noise_validates_parameters` |
| D8 | low | `ins.py:467-474` | `t_valid` in the future or between IMU epochs is silently dropped and counted in `dropped_measurements` like a stale fix; should raise. | `::test_eskf_rejects_future_or_off_grid_time_of_validity[5.0, 0.105]` |
| D9 | low | `ins.py:225-236, 416-425` | NaN aiding measurement is not rejected on input; it fails later with the misleading "cannot normalise quaternion". | `::test_eskf_nan_measurement_rejected_with_informative_error` |
| F1 | finding | `validation/reports/estimation.md` §4 | "Mild conservatism" is a 50-run sampling artefact; trapezoid attribution is wrong in magnitude (§3). | — (`…run_level_standard_error` passes) |
| F2 | finding | `ukf.py:64` | Default α = 1e-3 makes the UKF a local second-order filter; inconsistent on the §4 benchmark (H2 refuted). Not a code defect. | `verify_estimation_nonlinear.py::test_ukf_is_consistent_on_range_bearing_benchmark[*]` |
| F3 | finding | `ins.py:178-182` | Scale-factor errors are silently ignored by `from_sensor_params` (documented in the docstring); a run with `scale_factor_sigma > 0` will be overconfident. | — |

No fixes were committed: none of D1–D9 is a one-line, obviously-correct change (each alters filter
numerics or the API's error behaviour and should be made and re-validated by the implementer).
Only `pyproject.toml` `python_files` was changed so the verification tests are collected.
*(Implementer's note: D1–D9 have since been fixed on `feat/estimation`; see §10.)*

## 8. Regression of the PR's own tests

`uv run pytest -q tests/test_estimation_*.py tests/test_smoke.py` (slow included) on this branch: **47 passed** in 161 s — the PR's suite is unaffected by the verification branch (no library code was changed).

## 9. Recommended status

*(Written by the verifier before the fixes; see §10 for what changed.)*

**implemented** → may become **numerically verified** for the generic KF/EKF/UKF, Van Loan
discretisation, sensor models and the RW-bias GNSS/INS filter once D2–D5 are fixed (they are
robustness defects; the equations themselves were verified correct). The Gauss–Markov bias
path should stay **implemented** until D1 is fixed and the τ-finite perturbation test passes.
The PR report's conservatism paragraph should be corrected (F1). Not **benchmark validated**:
no published data or independent GNSS/INS implementation was compared.

## 10. Fixes on `feat/estimation` (implementer) and open items

Added after the verification by the implementation agent. Not independently re-checked yet. The
strict-xfail markers of D1–D9 were removed; no verifier test was otherwise edited (assertions,
tolerances and Monte Carlo sizes unchanged). Re-run, 2026-12-10, same machine:
`uv run pytest -q -rA -s tests/verify_estimation_*.py tests/test_estimation_*.py` (slow
included) → **157 passed, 2 xfailed** in 298 s. Of these, the `verify_estimation_*` files give
**68 passed, 2 xfailed** (before: 56 passed, 14 xfailed). The 2 remaining xfails are H2 (F2).
The PR's own tests give 46 passed, and the new regression file `tests/test_estimation_robustness.py`
gives 43 passed. The full gate `scripts/check.sh` exits 0: cargo fmt, clippy and test, ruff, pytest
**208 passed, 2 xfailed** in 313 s (whole repository), cargo deny, licence audit, notices and
pip-audit. `origin/main` was merged into the branch first to obtain the gate.

| ID | Fix | Evidence (measured) |
|---|---|---|
| D1 | `strapdown_step` evaluates the bias at **both** ends of the step: `b_{k+1} = e^{−Δt/τ} b_k`, which is the exact noise-free GM transition, applied in the trapezoid for ω and f. `F` is evaluated with the mid-step bias `b e^{−Δt/2τ}`. Φ, Q_d still come from Van Loan. For τ = ∞ the arithmetic is bit-for-bit unchanged (regression test). | τ = 20 s linear-part mismatch **2.241e-6 / 5.717e-7** (Δt 0.02/0.01), order **1.97**, even ratio 4.000 (before: 1.94e-4 / 9.67e-5, order 1.00). The τ = ∞ results are unchanged: 2.216e-6 / 5.652e-7. GM nominal position error **6.007e-4 / 1.502e-4 / 3.754e-5 m**, orders **2.000 / 2.000**; attitude orders 2.000 (before: order 1.00). Both D1 tests pass. |
| D2 | New `as_noise_covariance` (`_linalg.py`) validates every Q and R in KF, EKF and UKF: finite, symmetric, PSD, relative tolerance `NOISE_COV_RTOL = 1e-9` of max\|entry\| (justified in the module doc). It raises `CovarianceError` and leaves the state unchanged. | `test_kf_rejects_indefinite_noise_covariances[Q,R]` pass. Regression tests check the tolerance edges at 0.1× / 10×. |
| D3 | Each aiding measurement validates and copies its inputs in `__post_init__`; R goes through `as_noise_covariance`, and scalar variances must be ≥ 0. | `test_eskf_rejects_indefinite_measurement_covariance` passes. |
| D4 | The delayed update is transactional. The new measurement is gated and applied against the prior at `t_valid`; the replay runs into scratch lists. The measurement is stored and the priors are committed only after success. Rejected measurements are never stored. | `test_rejected_delayed_measurement_does_not_poison_history` passes. Regression tests cover a failure before the replay and a failure *during* the replay (from a stored measurement): state and history are bit-identical. |
| D5 | χ² innovation gate `scipy.stats.chi2.ppf(p, m)`, default **p = 0.9999** (`gate_probability`; `None` disables it). A rejected measurement returns `UpdateResult(accepted=False, gain=0, nis, threshold)` and appends a `MeasurementRejection` to `GnssInsEskf.rejections`. `run_gnss_ins` copies these into `InsRun.rejections`, and its NIS log holds applied updates only. | `test_eskf_does_not_silently_apply_gross_outlier` passes. PR Monte Carlo: **3 of 44 900** measurements gated (expected 4.49, test limit 12 = Binomial 99.9 %). ANEES at the 5 epochs 14.70, 13.35, 14.02, 14.17, 14.08, inside [13.03, 17.13]. ΣNIS 134 412.3 / 134 691 dof, inside [133 357.8, 136 031.7]. §3 run-level test: **14.294 ± 0.438**, z = −1.61 (before: 14.295 ± 0.437). The truncation bias of the applied-NIS mean is 0.16 / 0.092 / 0.067 % for m = 1/2/3 (exact). |
| D6 | `InsNoise.from_sensor_params` rejects GM + constant turn-on bias. GM + RW was already rejected; constant + RW stays allowed. | `test_ins_noise_rejects_constant_plus_gauss_markov_bias` passes. |
| D7 | `InsNoise.__post_init__`: densities must be finite and ≥ 0; τ must be > 0 (or `inf`); NaN is rejected. | `test_ins_noise_validates_parameters` passes. Seven regression cases. |
| D8 | A future `t_valid`, an off-grid `t_valid` inside the window, or a non-finite `t_valid` raises `ValueError` with the state untouched. A stale `t_valid` is still dropped and counted, and is now also recorded (`reason="outside_history"`). | `test_eskf_rejects_future_or_off_grid_time_of_validity[5.0, 0.105]` pass. |
| D9 | Non-finite measurement values raise `ValueError: <Class>.<field> contains non-finite values` at construction. | `test_eskf_nan_measurement_rejected_with_informative_error` passes. |

Open items after the fixes:

* **F2 / H2 (open, method limitation, not a defect):** the UKF is overconfident on the
  range–bearing benchmark at k = 1. ANEES: EKF 208.8, UKF α = 1e-3 104.2, UKF α = 1 5.807, against
  bounds [3.537, 4.495]; the exact-moment oracle gives 4.088. Both
  `test_ukf_is_consistent_on_range_bearing_benchmark` cases stay strict xfails, unchanged. The
  numbers and the guidance on α are now in `docs/modules/estimation.md` §1.4 and §5. The default
  α = 1e-3 is kept: changing it would change every UKF result and is a separate decision.
* **F1 (addressed in docs):** `validation/reports/estimation.md` now gives the run-level ANEES
  analysis instead of the "mild conservatism / trapezoid" explanation.
* **F3 (open):** scale-factor errors are still not states. `from_sensor_params` still ignores
  `scale_factor_sigma` (as documented), so a run with scale-factor errors will be overconfident.
* **Gate limitations (documented, by design):** a 99.99 % gate falsely rejects ≈ 1e-4 of
  consistent measurements. It cannot tell a gross outlier from a filter that has become
  overconfident. With `gate_probability=None` there is no outlier protection and no small-angle
  check on the injected δθ̂.
* **Re-check pending:** these fixes need the independent re-check before any status upgrade.

## 11. Re-check of fixes (independent re-check)

Re-checker: a second independent review agent (wrote neither the module nor the fixes). Branch
`verify/estimation-fixes`, created from `feat/estimation` at `e86180d` (PR #21). Date 2026-12-10, macOS
arm64, environment from `uv.lock`. The implementer's §10, its regression tests
(`tests/test_estimation_robustness.py`) and its numbers were **not** used as evidence: every check
below is a new test in `tests/verify_estimation_recheck_*.py` (collected via the existing
`python_files = ["test_*.py", "verify_*.py"]`), or one of the scripts
`validation/scripts/ukf_alpha_study.py` and `validation/scripts/estimation_recheck_d1_bitwise.py`.
Expectations and tolerances were written in the test or script docstrings before the first run of
each check. Numbers are copied from the test output.

Run: `uv run pytest -q -rA -s tests/verify_estimation_*.py tests/test_estimation_*.py` (slow
tests included) → **231 passed, 7 xfailed** in 408 s. The new `verify_estimation_recheck_*` files give **74 passed, 5 xfailed**: 4 for R1 and 1 for R2. The original verifier and PR files give 157 passed and 2 xfailed (H2), as in §10. The PR's Monte Carlo reproduces §10 exactly: 3 of 44 900 gated, ΣNIS 134 412.3.
The original verifier files are unchanged on this branch, and the fix commits changed them only by deleting the D1–D9
strict-xfail markers (`git diff 5c9d3b5..e86180d -- tests/verify_estimation_*`: 48 lines deleted,
1 changed, namely the `parametrize` line that held the D1 xfail; no assertion, tolerance or
sample size changed). The full gate `scripts/check.sh` exits 0: cargo fmt, clippy and test, `uv sync`, ruff, pytest **282 passed, 7 xfailed** in 403 s, cargo deny, licence audit, notices and pip-audit.

Changes to my own tests during development (test-design errors, not tolerance changes):
(1) the D4/D8 fixtures first built *delayed* measurements from the current position instead of
the position at `t_valid`, so the gate correctly rejected them (12 m innovation); they now use the
stored epoch's prior. (2) `ruff` style fixes. One pre-registered expectation failed and was kept
as it was. It is documented as defect R2 below.

### 11.1 Pass/fail against the claims

| Claim | Check (test) | Expectation fixed in advance | Result |
|---|---|---|---|
| D1 second order, nominal | `recheck_ins::test_gm_mechanisation_global_order_against_ode_oracle[fixed]`. The oracle is DOP853 (rtol 1e-12) of the continuous kinematics with a decaying GM bias on gyro and accel (τ = 4 s / 3 s). The oracle moves < 1e-3 × the smallest error when its tolerance is changed 100×. | order ∈ [1.8, 2.2] | **pass**: position error 9.60e-3 / 2.40e-3 / 6.00e-4 m (Δt 0.04/0.02/0.01), order 2.0000 / 2.0000; attitude order 2.0000 / 2.0000 |
| harness control | same harness, with the pre-fix scheme (held bias, decayed after the step) | order ∈ [0.8, 1.2] | **pass** (the harness discriminates): position 8.25e-2 / 4.03e-2 / 1.99e-2 m, order 1.03 / 1.02; attitude 1.12 / 1.06 |
| D1 error model ≡ mechanisation | `::test_filter_transition_matches_jacobian_of_discrete_mechanisation`. The filter's own Φ (captured) is compared with the central-difference Jacobian of `strapdown_step` w.r.t. the error state. | local order of max\|Φ − J\| ∈ [2.6, 3.4] | **pass**: τ = 1 s 1.43e-4 / 1.80e-5 / 2.26e-6, order 2.99 / 2.99 (max in the bias columns); τ = ∞ order 3.01 / 3.00 |
| control | `::test_prefix_scheme_control_shows_second_order_local_mismatch` (pre-fix F and mechanisation) | order ∈ [1.6, 2.4] | **pass**: 7.89e-4 / 1.99e-4 / 4.98e-5, order 1.99 / 2.00 |
| D1 τ = ∞ bit-for-bit | `::test_random_walk_bias_path_is_bit_identical_to_prefix_formulas`: 500 random `strapdown_step` calls and 200 filter propagations against the 5c9d3b5 arithmetic copied into the test; plus `estimation_recheck_d1_bitwise.py` against the **complete** pre-fix module, with position updates and delayed updates | `array_equal` | **pass**: bit-identical (max \|Δp\| = 0, \|ΔP\| = 0); τ = 30 s differs (2.7e-5 m), as it should |
| D2/D3 accepts singular / round-off PSD | `recheck_noise_cov`: rank-1 `aaᵀ` rescaled by diag(1e-6, 1, 1e6) and others; INS `G Qc Gᵀ` (rank 12); λ_min = −1e-13 λ_max; diag(1e6, 1e-12) | accepted | **pass** |
| D2/D3 rejects meaningfully indefinite | λ_min = −1e-6 λ_max; diag(1, −1e-4) | rejected | **pass** |
| D2/D3 unit invariance | diag(1e6, −1e-4) (the matrix above, first component in mm); `[[1e6, 1], [1, 1e-12]]` (correlation 1000) | rejected | **fail → R1** (accepted; KF then gives P₂₂ = −1.0e-4, ESKF gives P_DD = −1.01e-4 m², silently) |
| D2/D3 state untouched on rejection | KF/EKF/UKF predict(Q) and update(R); ESKF with a failing `PositionMeasurement` | bit-identical | **pass** |
| D4 transactional | `recheck_ins::test_delayed_update_is_transactional_under_failure_at_every_step`: an exception is injected, in turn, at each of the **104** elementary calls of a delayed update (`kalman_gain`, `joseph_update`, `strapdown_step`, discretisation) that re-applies 2 measurements at the target epoch, gates the new one, and replays 40 IMU steps and 9 later stored measurements | state, P, t, every epoch (t, prior, P prior, IMU, measurements), rejection log, drop counter bit-identical; a clean retry equals the undisturbed result | **pass** (all 104) |
| D5 gate per type | gross outliers for position, velocity, altitude, heading and airspeed; independent NIS `yᵀ(HPHᵀ+R)⁻¹y` | rejected; threshold = χ²₀.₉₉₉₉(m), m = 3, 3, 1, 1, 1; NIS to 1e-9; state bit-identical; record has the right dof, kind and reason | **pass** |
| D5 delayed outlier | outlier with t_valid 0.3 s in the past | rejected, history bit-identical | **pass** |
| D5 heading wrap | ψ̂ = π − 0.005, z = −π + 0.005 | innovation 0.01 rad, accepted | **pass** |
| D5 truncation numbers | quadrature of `x f_m(x)` on [0, q] | doc value ± half a unit of its last digit | **pass**: 0.1604 %, 0.09211 %, 0.06731 % (doc 0.16 / 0.092 / 0.067 %); `1 − F_{m+2}(q)/p` agrees to 1e-8 |
| D5 false-rejection rate | `recheck_gate_mc` (slow): PR scenario, new seed 777, N = 50, 44 900 measurements; tail counts at a = 1e-2, 1e-3, 1e-4; two-sided Binomial at 1 − 0.01/3 each | all inside; gate count = a = 1e-4 count | **pass**: 434 (exp. 449, [388, 512]), 37 (44.9, [27, 66]), 2 (4.49, [0, 12]); gated = 2 |
| D6/D7 | NaN, ±inf and negative densities; τ ∈ {0, −1, NaN, −inf}; GM + constant rejected for either sensor; constant + RW and GM-only accepted; boundary values (0 densities, τ = inf, τ = 1e-6) accepted | as stated | **pass** |
| D8 | t_valid ∈ {NaN, ±inf, future by 1e-6, two off-grid values} | ValueError, state bit-identical; t + 1e-12 → "now" path; t_valid = oldest epoch → replay; older → `None`, dropped + 1, `outside_history` record | **pass** |
| D9 | 12 malformed constructions (non-finite z/r/h_ref/wind, wrong sizes, asymmetric R, negative or infinite variance) | raise on construction | **pass**; inputs are copied; r = 0 accepted (S = P_DD > 0) |
| non-finite IMU / dt | `propagate` with NaN/inf sample or dt | ValueError, state bit-identical | **pass** |
| changed PR test | see §11.3 | late check reachable | **pass** |
| UKF weights | `recheck_ukf_alpha::test_central_weight_algebra`: W₀ᵐ = 1 − 1/α² to 1e-12 | as stated | α ≥ 1e-2 **pass**; α = 1e-3 **fail → R2** (2.9e-11) |
| UKF α, E1/E2 on fresh draws | `::test_ukf_alpha_preregistered_expectations_on_fresh_draws` (slow; N = 400, seed 2718) | E1: linear case, all α agree with the KF to ≤ 1e-6 and ANEES inside the band; E2: strong-case first-update ANEES decreases with α | **pass** |

### 11.2 D5: the gate statistics, in detail

* **Threshold and dof.** `chi2.ppf(0.9999, m)`, with m = the innovation size: 15.137 (m = 1), 21.108
  (m = 3). This is correct for every measurement type, and the record's `dof = size(z)` matches it. The PR's Monte Carlo
  only exercises m = 3 (all 44 900 measurements are 3-D position or velocity), so the m = 1 path is checked
  deterministically only.
* **False-rejection rate.** The PR run (seed 20261210) gave 3 of 44 900 rejections: rate 6.7e-5, Clopper–Pearson 95 %
  [1.4e-5, 1.95e-4], P(X ≤ 3 | 1e-4) = 0.34. This re-check (seed 777) gave 2 of 44 900: [5.4e-6, 1.6e-4],
  P(X ≤ 2) = 0.18. Pooled: 5 of 89 800, rate 5.6e-5, CI [1.8e-5, 1.3e-4], P(X ≤ 5 | 1e-4) = 0.12. This
  is consistent with 1e-4. The 1 % and 0.1 % tails have more power, and both are at their nominal values
  (0.967 % with CI [0.88, 1.06] %; 0.082 % with CI [0.058, 0.114] %). So the χ²(3) tail that the gate
  cuts is correctly calibrated.
* **Truncation claim.** The claim that the expected NIS of applied updates is lowered by 0.16 / 0.092 / 0.067 % is
  correct (§11.1). Its effect on the PR's ΣNIS check is −0.067 % × 134 691 ≈ −91 against a 99 %
  half-width of ≈ 1 340, so it is negligible there.
* **The PR's "≤ 12" test bound** is `binom.ppf(0.999, n, 1e-4)`, computed from n at run time, not a
  tuned constant. Its derivation is principled. I cannot confirm from git that it was fixed before
  the first run, because the fix is a single commit. It is **one-sided and weak**: it passes with
  probability 1.000 if the gate never rejects, 0.88 at twice the nominal rate, and 0.41 at three times
  that rate (Binomial(44 900, ·)). It does not test the m = 1 thresholds (finding F4). The tail
  test above is the stronger check.
* The PR's NEES/NIS suite was re-run unchanged (slow tests included) and passes (§11.4).

### 11.3 The changed PR test

Before the fix, `test_non_positive_definite_covariance_is_reported` sent `R = [[−2]]` and expected
the late "innovation covariance" error (S = 1 − 2 < 0). With D2, `R` is rejected on input, so the old
expectation could no longer be met. The change is valid, because the defect fix moved the error
earlier, and the test now asserts the new, earlier message. The late check is still covered: the
test adds `H = 0, R = 0` (a valid PSD R, singular S), and `recheck_noise_cov::test_late_innovation_covariance_check_reachable_with_valid_r`
checks it for the KF and EKF with the state bit-identical.

### 11.4 UKF α: evidence and recommendation (finding F2, follow-up)

`validation/scripts/ukf_alpha_study.py`. The expectations E1–E4 and the decision rule were written
in its docstring before the first run. N = 2000 runs, seed 31415, common random numbers across
configurations. Raw output is in `ukf_alpha_study_results.json`, and the exact-moment oracle is in
`ukf_alpha_study_oracle.json`. The values are ANEES (4 dof) as mean [95 % CI]. The Bonferroni band
for N = 2000 is [3.850, 4.153]. RMSE is the position RMSE in m. β = 2.

**Strong** (range–bearing; prior σ_pos = 50 m at 200 m; the verifier's §4 case):

| config | ANEES k = 1 | k = 5 | k = 30 | time-mean | RMSE k = 1 / 5 / 30 |
|---|---|---|---|---|---|
| EKF | 240 [182, 299] | 75.6 [57.5, 93.8] | 4.02 | 35.0 [27.1, 42.9] | 17.42 / 4.21 / 2.01 |
| α = 1e-3, κ = 0 (default) | 101 [61, 142] | 36.6 [25.0, 48.2] | 4.02 | 17.2 [11.9, 22.5] | 16.12 / 3.05 / 2.01 |
| α = 1e-2, κ = 0 | 84.3 [56.8, 111.8] | 34.3 | 4.02 | 15.4 | 16.12 / 3.03 / 2.01 |
| α = 0.1, κ = 0 | 26.4 [24.3, 28.4] | 12.8 | 4.02 | 7.17 [6.68, 7.65] | 16.15 / 2.48 / 2.01 |
| α = 0.5, κ = 0 | 8.63 [8.14, 9.13] | 5.94 | 4.02 | 4.68 [4.54, 4.83] | 16.99 / 1.96 / 2.01 |
| **α = 1, κ = 0** | **5.90 [5.61, 6.19]** | **5.01 [4.64, 5.38]** | 4.02 | **4.31 [4.23, 4.40]** | 19.72 / **1.92** / 2.01 |
| α = 1, κ = 3 − n = −1 | 6.38 [6.06, 6.71] | 5.34 | 4.02 | 4.42 | 18.85 / 1.92 / 2.01 |
| (κ = −1 at α ≤ 0.5: within 10 % of κ = 0, slightly worse) | | | | | |
| exact-moment LMMSE oracle, k = 1 | 3.97 [3.74, 4.20] | — | — | — | 17.73 |

**Mild** (prior σ_pos = 15 m; second-order range term 0.56 σ_r):

| config | ANEES k = 1 | time-mean | RMSE k = 1 |
|---|---|---|---|
| EKF | 5.36 [5.14, 5.59] | 4.13 | 2.671 |
| α = 1e-3 … 0.1, κ = 0 (all three alike) | 4.44 [4.28, 4.60] | 4.04 | 2.618 |
| α = 0.5, κ = 0 | 4.31 [4.16, 4.46] | 4.03 | 2.622 |
| **α = 1, κ = 0** | **4.06 [3.92, 4.20]** (inside the band) | **4.005** | 2.634 |
| α = 1, κ = −1 | 4.152 [4.01, 4.30] (at the band edge, 4.153) | 4.01 | 2.629 |
| exact-moment oracle, k = 1 | 4.09 [3.95, 4.23] | — | 2.619 |

**Linear** (position measurement): every (α, κ) equals the KF. The maximum relative deviation is
x 1.0e-8 and P 4.6e-11, at α = 1e-3, κ = −1, and it falls to 5e-13 / 3e-14 at α = 1. The ANEES is
4.13 / 4.01 / 4.08 at k = 1 / 5 / 30, inside the band, and identical across configurations.

Expectations: E1 met; E2 met (101 > 84 > 26 > 8.6 > 5.9); E3 met (mild-case spread 4.06–4.44
against 5.9–101 in the strong case); E4 met (κ = −1 has W₀ᵐ = −1/3 at α = 1 and is never better than κ = 0).
No configuration had a numerical failure (0 `CovarianceError` in 66 000 filter runs).

**Numerics of small α.** With κ = 0, W₀ᵐ = 1 − 1/α², which is −999 999 at α = 1e-3, −9 999 at 1e-2,
−99 at 0.1, −3 at 0.5 and 0 at α = 1. W₀ᶜ adds 3 − α². κ = 3 − n makes W₀ᵐ negative even at α = 1.
The implementation accumulates means relative to the central point, so the mean does not
cancel catastrophically. The covariance still carries the ~1/α² amplification: as the prior shrinks
(σ = 10 m → 1e-6 m at r = 200 m), the UT covariance must approach `J P Jᵀ`. The relative
deviation reaches a round-off floor of **7.3e-6 at α = 1e-3** against 1.2e-8 at α = 1 (σ = 1e-6 m;
the floor begins at σ ≈ 1e-2 m for α = 1e-3 and at σ ≈ 1e-3 m for α = 1). The linear benchmark shows
the same ε/α² growth (1e-8 against 5e-13). The weights themselves are formed with avoidable
cancellation (R2). None of this matters at the uncertainties above, but it is a pure cost of a
small α with no accuracy benefit in these benchmarks.

**What the sources say.**
* Wan & van der Merwe (2000), §3 around eq. (15) (I re-read the text; the PDF's equations are images): α
  "determines the spread of the sigma points around x̄ and is usually set to a small positive
  value (e.g., 1e-3)", κ "is a secondary scaling parameter which is usually set to 0", and β
  incorporates prior knowledge of the distribution ("for Gaussian distributions, β = 2 is optimal").
  The same paragraph states that the UT approximations "are accurate to the third order for
  Gaussian inputs for all nonlinearities". The paper motivates 1e-3 only as a usual choice. It presents no
  consistency evidence for it, and it does not say that small α is better for the NEES.
* Julier (2002), "The scaled unscented transformation", ACC, pp. 4555–4559: **I could not obtain
  the full text.** The copy hosted at UNC returned 403/404. I read only the abstract, on a third-party page. The abstract
  says that the sigma points "can be scaled by an arbitrary constant". It says the method guarantees
  second-order accuracy of the mean and covariance ("the same performance as a second order truncated
  filter"). It also says the method is illustrated on a polar-to-Cartesian conversion with large angular uncertainty. I cite it for nothing beyond that. In particular, I make no claim about its
  recommended α or its treatment of non-PSD covariances.
* The paper's "third order" claim is a statement about Taylor terms. It does not contradict the
  measured inconsistency: in the strong case the neglected terms are not small (§4). The module doc's
  wording "gets the mean and covariance … right only to second order" should be aligned with
  this (finding F5).

**Applying the pre-registered decision rule.** (i) No configuration failed numerically. (ii) The
smallest worst-case |ANEES(k=1)/4 − 1| over strong and mild is **α = 1, κ = 0** (0.47; next best α = 1,
κ = −1 at 0.60, then α = 0.5 at 1.16; the default 1e-3 is 24.3). (iii) No configuration can satisfy
the RMSE criterion as written. In the strong case α = 1 has the largest first-update RMSE (19.7 m;
paired ΔMSE against α = 1e-3 is +129 m² [112, 146]), but the smallest at k = 5 (1.92 m against
3.05 m for α = 1e-3, +59 %). Every other configuration is significantly worse at k = 5 (all paired CIs exclude 0). The
oracle LMMSE (17.7 m) lies between them. At k = 30 all are equal (2.013 m). In the mild case α = 1 is
0.6 % worse at k = 1 (2.634 against 2.618 m) and equal from k = 5 on. So the rule's third criterion is
undecidable as written, and I report the trade-off instead of resolving it after the fact.

**Recommendation (not implemented): change the default to α = 1, β = 2, κ = 0** (λ = 0, W₀ᵐ = 0,
all mean weights ≥ 0, points at ±√n σ). The reasons:
1. It is the most consistent configuration on both nonlinear benchmarks. In the mild case it is centred in the band,
   while every α ≤ 0.5 is above it. At the first strong update its ANEES is 5.9, against 101 for the default,
   and its time-mean ANEES is 4.31, against 17.2.
2. It is indistinguishable from the default on the linear benchmark.
3. It removes the 1/α² round-off amplification and the negative central weight.
4. Its first-update RMSE penalty in the strong case is compensated within 5 steps, where it has the lowest
   error.

Caveats: the evidence is for n = 4. For large n the points at ±√n σ sample far from the mean,
and α = 1 should be re-checked on a higher-dimensional benchmark before relying on it there. κ = 3 − n is
not recommended, because it has a negative W₀ᵐ and was never better here. The H2 xfails stay: even α = 1
is outside the band at k = 1 in the strong case (5.90 > 4.15).

### 11.5 Defects and findings of the re-check

| ID | Severity | Location | Defect | Test (strict xfail) |
|---|---|---|---|---|
| R1 | medium | `python/aeroforge/estimation/_linalg.py:89-101` (`as_noise_covariance`) | The PSD and symmetry tolerance is relative to the largest entry, so it is **not invariant to a change of units**. `diag(1, −1e-4)` is rejected, but the same covariance with the first component in mm, `diag(1e6, −1e-4)` (threshold −1e-3), and a "covariance" with correlation coefficient 1000 are accepted. The KF then returns P₂₂ = −1.0e-4, and the ESKF (via `PositionMeasurement`) returns P_DD = −1.01e-4 m², which persists after propagation. This is the D2/D3 failure mode. It is still reachable whenever a negative eigenvalue is smaller than 1e-9 × the largest entry, however large it is relative to its own component's variance, which needs components whose variances differ by ≳ 1e9. Suggested fix: test the Jacobi-scaled matrix `D^{-1/2} M D^{-1/2}` (D = diag(M)) against −rtol, reject negative diagonal entries outright, require zero rows and columns where the diagonal is zero, and measure asymmetry against `√(M_ii M_jj)`. This is not a one-line change, so I did not fix it. | `verify_estimation_recheck_noise_cov.py::test_unit_rescaled_indefinite_covariance_is_rejected[neg-var-mm, corr-1000]`, `::test_kf_does_not_silently_produce_negative_variance_from_rescaled_indefinite_r`, `::test_eskf_measurement_rejects_rescaled_indefinite_r` |
| R2 | nit | `python/aeroforge/estimation/ukf.py:89, 98` | n + λ is formed as `(α²(n+κ) − n) + n`, which loses log₁₀(1/α²) digits. At α = 1e-3 it is 4.000000000115e-6 instead of 4e-6 (2.9e-11 relative), and ΣW − 1 = 4.4e-11. The effect is harmless (these are the self-consistent weights of a marginally different α). Fix: `c = α²(n+κ)`. | `verify_estimation_recheck_ukf_alpha.py::test_central_weight_algebra[0.001]` |
| F4 | finding (test) | `tests/test_estimation_ins.py:394` | The gate test is one-sided: it passes if the gate never rejects, and 41 % of the time at three times the nominal rate. The Monte Carlo has no m = 1 measurements. | — (covered by `recheck_gate_mc`) |
| F5 | finding (docs) | `docs/modules/estimation.md` §1.4, §3 | The text "right only to second order" should say which terms are missed (the fourth-order-in-σ Hessian terms of the covariance for n > 1), because the cited paper claims third-order accuracy for Gaussian inputs. The D1 paragraph points to "§7" for the observed orders, but they are in §10. | — |

D1, D4, D5, D6, D7, D8 and D9 are confirmed fixed with no defect found. D2/D3 are fixed for
matrices of uniform scale; R1 remains.

### 11.6 Recommended status

| Component | Status |
|---|---|
| KF, EKF, Van Loan / first-order discretisation, sensor models, consistency tools | **numerically verified**, conditional on R1 for R/Q with widely disparate component scales; document R1 until it is fixed |
| UKF | **numerically verified** as an implementation of the scaled UT (it matches the derived UT moments and the KF on linear problems). The method limitation F2 stays documented, and the α default should be revisited (§11.4) |
| GNSS/INS ESKF, random-walk biases | **numerically verified** (D1 bit-identical, D4/D5/D8/D9 verified) |
| GNSS/INS ESKF, Gauss–Markov biases | **numerically verified** (second order confirmed; Φ consistent with the mechanisation to local order 3) |
| innovation gate | **numerically verified** for m = 3 by Monte Carlo and for m = 1 deterministically |
| anything | not **benchmark validated** (no published data or independent GNSS/INS implementation) |

**Merge recommendation:** merge PR #21 once R1 is either fixed (preferred; then turn its strict
xfails into passing tests) or explicitly accepted and documented as a known limitation of
`as_noise_covariance`. Neither R1 nor anything else found here affects the results of the PR's own benchmarks.
R2 and F4/F5 can follow. The default-α decision (§11.4) is the maintainer's call, separate from the merge.

## 12. Resolution of the re-check findings (maintainer, after §11)

- **R1 fixed.** `as_noise_covariance` now checks scale-free quantities: a negative diagonal
  entry is rejected unless it is within `rtol` of its own row's largest entry; symmetry and the
  smallest eigenvalue are tested on the correlation form `Cᵢⱼ = Mᵢⱼ/(dᵢdⱼ)`; a zero-variance
  component must have zero covariances (up to `rtol·max|M|`). The four R1 strict xfails in
  `tests/verify_estimation_recheck_noise_cov.py` were removed unchanged and pass; the PR's own
  `test_as_noise_covariance_tolerance_edges` encoded the old largest-entry tolerance and was
  rewritten for the scale-free rule, now including a unit-invariance check on every case.
- **R2 fixed.** `n + λ` is formed as `α²(n + κ)` in `weights()` and `sigma_points()`. The R2 xfail
  was removed. The original verifier test `test_ukf_weights_closed_form` computed its reference
  with the same cancellation; its reference now uses `α²(n + κ)` too (formulas unchanged).
- **UKF default α = 1** (was 1e-3), adopted from the §11 α study (n = 4; re-check for large n).
  Evidence and the first-update RMS trade-off are recorded in `ukf.py` and
  `docs/modules/estimation.md`. The two range–bearing strict xfails remain: α = 1 is still
  outside the band at the first update.
- **F5 fixed** (section reference and the "second order" wording). **F4 open**: the INS Monte
  Carlo false-rejection bound has no lower limit and no 1-D measurements.

## 13. Re-check of b2b8e59 (independent re-check 2)

Scope: the maintainer's fix commit `b2b8e59` (R1 `as_noise_covariance`, R2 UKF weights, UKF
default α = 1, edited tests, module doc). Worktree from `origin/feat/estimation` at `b2b8e59`;
fresh `.venv`. The implementation was not changed. Tests: `tests/verify_estimation_recheck2_*.py`;
study script: `validation/scripts/ukf_alpha_study2.py`.

### 13.1 Expectations and tolerances (written and committed before any check was run)

Oracle for "is PSD": **exact rational arithmetic** (`fractions.Fraction`; every float is an exact
rational). A symmetric matrix is PSD iff *all* principal minors are ≥ 0 (not only the leading ones), and
these are evaluated exactly. A scale-free tolerance `t` is tested exactly as "`S + t·diag(S)` is PSD",
which by congruence with `D = diag(√Sᵢᵢ)` equals `λ_min(C) ≥ −t` for the correlation form. mpmath is not
in the locked environment, and an exact oracle is stronger than a high-precision one.

**A. `as_noise_covariance` (R1 fix).** Notation: `S = (M + Mᵀ)/2`, `C` its correlation form, `D`
positive diagonal (a change of units).
* **A1 invariance.** Random 2…6-dimensional matrices: full-rank PSD, exactly rank-deficient `B Bᵀ`,
  and indefinite ones with `λ_min(C) ≤ −1e-6`. With `D` drawn log-uniform in [1e-30, 1e30],
  independently for each component (mixed scales in one matrix), the verdict for `D M D` must equal the verdict for `M`.
  Tolerance: **0 mismatches**. All products stay within [1e-60, 1e62]·|M|, so float64 cannot over- or underflow.
* **A2 indefinite rejected at every scale.** Every matrix whose exact oracle says that
  `S + 1e-6·diag(S)` is not PSD is rejected at every `D`, including D in {1e-30, 1e30}. **0 false acceptances.**
* **A3 near-singular PSD accepted.** Correlation spectra down to `λ_min = 1e-12`, and exactly
  rank-deficient float products `B Bᵀ` (k < n), are accepted at every `D`. Justification: the round-off of `B Bᵀ` in
  correlation form is ≤ k·ε ≈ 1e-15, ≪ 1e-9. **0 false rejections.**
* **A4 special entries.** Any NaN, +inf or −inf, at any position → `CovarianceError`. The zero matrix is accepted. Subnormal
  but PSD diagonals (`diag(5e-324, 1)`, `diag(1e-310, 1e300)`) are accepted. Extreme but **indefinite**
  matrices (for example `[[1e300, 1e300], [1e300, 5e-324]]`, correlation ≈ 4e161) are **rejected**. Every
  accepted output is finite, symmetric, and is accepted again when passed back in (idempotence).
* **A5 cannot be fooled.** (a) Being PSD in correlation form and being PSD as a covariance coincide when all `dᵢ > 0`
  (Sylvester's law of inertia), so no counterexample is expected there. Every accepted matrix must satisfy the exact
  post-condition below. (b) A zero-variance component whose row is zero but whose **column** is not
  (an asymmetric input) must be rejected: the docstring and the module doc say "a zero-variance
  component must have zero covariances", and the symmetrised output must be PSD. (c) A zero-variance row
  with an O(1) correlation is rejected. Exact post-condition for every accepted `M`: the returned `S` is
  symmetric; `S + 1e-8·diag(S)` restricted to the positive-variance components is PSD (the oracle allows
  10× rtol for eigvalsh's ≈ nε error); and on every zero-variance component, `|Sᵢⱼ| ≤ 1e-9·max|M|`.
* **A6 the accepted tolerance band is harmless.** Any `R` accepted by `as_noise_covariance` and used in
  `KalmanFilter.update` with `P = I`, `H = I` must not yield a posterior with a negative variance
  (`P⁺ᵢᵢ ≥ 0`) or with `λ_min(P⁺) < −1e-9·max|P⁺|`. This is the D2/D3/R1 failure mode.
* **A7 legitimate round-off is accepted.** `Q_d` from `van_loan` for models with undriven states
  (double integrator driven on velocity only; a 3-state chain driven on one state), and `Φ P Φᵀ` with
  singular `P` (including a "difference" component whose exact variance is 0), at 10 scales each, are accepted.
  Expected: **0 false rejections**. Steps 2 and 4 of the new rule are not scale-free and could reject
  sign noise of an exactly-zero variance, so this is probed in particular.

**B. UKF weights and sigma points (R2 fix).**
* **B1 closed form.** For n ∈ {1, 2, 4, 12, 40}, α ∈ {1e-4, 1e-3, 0.1, 0.5, 1}, κ ∈ {0, 3 − n, 1}
  (n + κ > 0), β ∈ {0, 2}, the weights are compared with exact rational values computed from the same float inputs.
  Tolerance: `Wᵢ` (i ≥ 1) relative ≤ 4ε; `W₀ᵐ` and `W₀ᶜ` absolute ≤ 4ε·(1 + |W₀|). `|ΣWᵐ − 1|` ≤
  (2n + 2)·ε·(1 + |W₀ᵐ|). A floating-point sum cannot do better than this.
* **B2 reconstruction.** Random x̄ and P (n ∈ {1, 3, 4, 12, 40}; cond(P) up to 1e6), and every (α, κ)
  above. The sample mean of the points relative to χ₀ must equal x̄ to `≤ 50·n·ε·‖x̄‖ + 50·n·ε·σ_max`. The
  weighted covariance must equal P to `‖P̂ − P‖_max/‖P‖_max ≤ 50·n·ε·(1 + ‖x̄‖/(α√(n+κ)·σ_min))`.
  Here x̄ ≠ 0 costs ε‖x̄‖ per point, relative to a spread α√(n+κ)σ. Under an affine map `y = A x + b`, the
  UT mean and covariance must equal `A x̄ + b` and `A P Aᵀ` within the same bounds, scaled by ‖A‖.
* **B3 odd moments.** The weighted third central moment tensor of the points must be 0. It is exactly 0 for
  x̄ = 0, because the points are ±L columns. For x̄ ≠ 0 it must be `≤ 50·n·ε·(‖x̄‖+σ)·σ²` per entry.
  Fourth moment along an axis: `Σ W (χ − x̄)ᵢ⁴ = α²(n+κ)·σᵢ⁴` (relative ≤ 1e-12), so that `κ = 3 − n` at α = 1
  matches the Gaussian kurtosis 3σ⁴. This confirms that the weights and the points use the same `n + λ`.

**C. The α = 1 default.** The study script is my own and imports nothing from
`ukf_alpha_study.py`. It has its own truth and measurement generation, its own RNG streams
(`np.random.default_rng([seed, run, stream])`, seed 4242), and its own NEES, computed by `numpy.linalg.solve`. It also
implements its own textbook UKF (plain NumPy, written from Wan & van der Merwe eq. 15) to cross-check
the package. The scenario parameters are taken from the documented spec (§4 / §11.4): NCV, Δt = 1 s,
q = 0.05 m²/s³, 30 epochs, first update at the initial time, R = diag(1 m², (0.01 rad)²), target at
(200, 0) m moving at (0, 10) m/s; strong σ_pos/σ_vel = 50/5, mild 15/1.5, linear position measurement R = I.
There are two designs. The **replica** design has a fixed truth and x̂₀ ~ N(truth, P₀), as in §11.4. The **Bayesian** design has a fixed x̂₀ and
truth ~ N(x̂₀, P₀), under which E[NEES] = n is a theorem for an exact Bayesian or LMMSE estimator. Configurations:
α ∈ {1e-3, 1} (κ = 0, β = 2). N = 2000 runs for n = 4.
The large-n probe follows the caveat "re-check for large n". K independent targets, each with its own sensor,
are stacked into one UKF with n = 4K, for K ∈ {1, 3, 10} (n = 4, 12, 40) and N = 500. Each target's
measurement depends on its own 4 states only, so this changes only the effective spread of its points,
to ±√n σ (equivalent to κ_eff = n − 4). The reported figure is the normalised ANEES/n (target 1).
Criteria (fixed now):
* **C1 implementation cross-check.** Package UKF vs my UKF, α = 1, every run and epoch of the replica
  strong case: relative deviation ≤ 1e-8 in x (per component, against |x| + 1) and in P (against max|P|).
* **C2 reproduction.** My replica-design values for α = 1e-3 and α = 1 (strong k = 1, strong
  time-mean, mild k = 1) agree with §11.4 within the combined 95 % CI:
  `|mine − theirs| ≤ 1.96·√(SE_mine² + SE_theirs²)`, where SE_theirs = (CI half-width)/1.96.
* **C3 support for the default** (n = 4, both designs). (a) Strong: α = 1 has a lower first-update and
  time-mean ANEES than α = 1e-3, and the paired 95 % CI of the difference excludes 0. (b) Mild: |ANEES(k=1)/4 − 1| at α = 1 is
  ≤ that at α = 1e-3, or the two are within their paired CI. (c) Linear: both equal the KF to ≤ 1e-6
  relative. (d) No `CovarianceError` at α = 1.
* **C4 large n.** At n = 12 and 40 (strong and mild): α = 1 is not significantly worse than
  α = 1e-3 in first-update and time-mean ANEES/n, judged by the paired 95 % CI, and it has no numerical failures.
* **Verdict rule.** "Supported" if C3 and C4 pass. "Supported for small n only (doc caveat must be
  strengthened)" if C3 passes and C4 fails. "Not supported" if C3(a) or C3(b) fails. RMSE (k = 1, 5, 30,
  paired) is reported, not judged; §11.4 already showed that the RMSE criterion is undecidable.

**D. Edited tests** are judged by reading them. A test is weakened if a case that the old test rejected can now pass
without the new semantics justifying it, or if a tolerance was loosened. **E. Module doc** statements
about R1, R2 and the α default are compared with the code and with measured values.

### 13.2 Results A: `as_noise_covariance` (`tests/verify_estimation_recheck2_noise_cov.py`)

| Item | Expectation (§13.1) | Measured | Result |
|---|---|---|---|
| A1/A2 all matrices | 0 verdict mismatches, 0 false acceptances under D ∈ [1e-30, 1e30] | 300 matrices × 6 random D: **29 mismatches, all of them false acceptances of indefinite matrices**. All 29 have a negative diagonal entry whose component was scaled ≥ 1e9 below another (for example diag(D M D) = (−1.29e-25, 1.31e3)) | **FAIL → T2** |
| A1/A2 positive diagonal | as above | every matrix with all Mᵢᵢ > 0 gives the same verdict at all D (> 1000 scaled cases, including uniform 1e-30 and 1e30) | pass |
| A3 near-singular PSD | 0 false rejections | spectra down to 1e-12 (100 × 5 D), exactly rank-deficient `B Bᵀ`, 300 full-rank Φ P Φᵀ with components 1e-15…1e15: 0 rejections | pass |
| A4 NaN/±inf | rejected | rejected at every position (12 cases) | pass |
| A4 zero, subnormal | accepted, finite, idempotent | zero, diag(5e-324, 1), diag(1e-310, 1e300), and the rank-1 1e-320 matrix: accepted, finite, idempotent | pass |
| A4 overflow | indefinite `[[1e300, 1e300], [1e300, 5e-324]]` rejected | **accepted** (C₀₁ overflows to inf, eigvalsh gives NaN, and `NaN < x` is False); `np.full((2,2), 1.7e308)` is **accepted and returned as all-inf** | **FAIL → T4** |
| A5a post-condition | every accepted matrix is PSD to 1e-8 (exact oracle) on its positive-variance components | holds for all ≥ 150 accepted matrices of the family, with and without a zeroed component | pass |
| A5b column-only | `[[1, 5], [0, 0]]` rejected | **accepted**, returned `[[1, 2.5], [2.5, 0]]` (λ_min = −2.05). The KF with P₀ = 10·I then returns P₂₂ = **−0.602** with no error. The old rule rejected the input. Its transpose (row form) is rejected | **FAIL → T1** |
| A5c super-unit correlation | ρ ∈ {1+1e-6, 1.5, 1e3, 1e12} rejected at D up to 1e±30 | rejected | pass |
| A6 tolerance band harmless | accepted R ⇒ no negative posterior variance | `R = [[1e12, 1e3], [1e3, 0]]` (det < 0, exact) is accepted and the KF gives P₂₂ = **−1.0e-6**. `[[1e12, 1e3], [1e3, −1e-7]]` gives P₂₂ = −1.1e-6. Both are rejected after rescaling component 2 by 1e7 | **FAIL → T2** |
| A7 van_loan with undriven states | 0 false rejections | 110 cases (11 scales × 5 Δt × 2 models): 0 rejections | pass |
| A7 cancelling products | 0 false rejections | Φ P Φᵀ with rank-1 P and a component of exact variance 0: **812/1000 rejected** ("not symmetric", or "negative variance" from round-off). With exact variance ~δ² of the others: δ = 1e-12: 989, 1e-10: 955, 1e-8: 929, 1e-6: **519/1000** rejected. The pre-b2b8e59 rule rejected 0/1000 in every case | **FAIL → T3** |

Why: the new rule assumes that every entry is accurate relative to its *own* scale (dᵢdⱼ). In a product with
cancellation, the errors are relative to the factors' scale. The correlation form of a component whose variance
is ~0 is then dominated by round-off, which here exceeds 1e-9. The docstring's rationale ("products
perturb by kε relative … 1e-9 leaves ≥ 3 orders of margin") holds only without cancellation. T2 and
T3 pull in opposite directions. A rule that tolerates round-off relative to `max|M|` reintroduces R1
(T2), and one that is strictly scale-free rejects valid cancelling products (T3). Each tolerance can
be satisfied only for a stated class of inputs. My suggestion is to choose explicitly and document the class:
(a) keep the scale-free correlation test, reject negative or zero variances that have non-zero covariances
in their row **or column** (fixes T1 and T2), and document T3 as a known limitation that fails loudly (the caller
symmetrises or cleans a cancelling product); or (b) accept an optional caller-supplied absolute tolerance. T1 is
independent of this choice and is a two-line fix: check `a[:, idx]` as well as `a[idx, :]`.

### 13.3 Results B: UKF weights and sigma points (`tests/verify_estimation_recheck2_ukf.py`)

| Item | Expectation | Measured | Result |
|---|---|---|---|
| B1 weights vs exact rationals | Wᵢ rel ≤ 4ε; W₀ abs ≤ 4ε(1+\|W₀\|); \|ΣW−1\| ≤ (2n+2)ε(1+\|W₀\|) | all 120 (n, α, β, κ) combinations within the bounds (n up to 40, α down to 1e-4) | pass |
| B2 covariance of the points | `≤ 50nε(1 + ‖x̄‖/(α√(n+κ)σ_min))` | 150/150 cases within the bound | pass |
| B2 mean of the points; affine maps | `50nε(‖x̄‖+σ)` (x̄); `‖A‖·that + 4ε\|b\|` (A x̄ + b); covariance "same bound × ‖A‖" | **pre-registered bounds failed** in 6 (x̄ mean), 40 (A x̄ + b mean) and 11 (A P Aᵀ) of 150 cases, all at α ≤ 1e-3 or with \|b\| ≫ spread | expectation mis-specified (see below), **not a defect** |
| B3 third moment, x̄ = 0 | exactly 0 | χᵢ = −χᵢ₊ₙ bit-exactly, equal weights; the exact rational third moment is 0 for n ∈ {1, 2, 4}, α ∈ {1e-3, 0.5, 1} | pass |
| B3 third moment, x̄ ≠ 0 | ≤ 50nε(‖x̄‖+σ)σ² | within the bound for all 9 cases | pass |
| B3 fourth moment | Σ W (χ−x̄)ⱼ⁴ = α²(n+κ)σⱼ⁴ rel ≤ 1e-12; = 3σ⁴ for κ = 3−n, α = 1 | holds (16 cases) | pass |

The B2 mean bounds omitted a term that the module doc already states: "residual round-off is O(ε‖x‖/α²)"
(docs/modules/estimation.md §1.4). Each 𝒴ᵢ − 𝒴₀ carries ε·max|𝒴|, weighted by 1/(2(n+λ)), and the 2n terms of
size σ/(2√(n+λ)) are summed with nε error. Measured: max |error| / (nε(max|𝒴|/(n+λ) + σ/√(n+λ))) = **0.28**
(x̄) and **1.15** (A x̄ + b) over all 150 cases. For A P Aᵀ, the offset b plays the role of x̄: the worst case was 2.0e-12
against the pre-registered 8.5e-14 at n = 1, α = 1e-4, κ = 2. The test now asserts those terms with
constant 10 (mean) and with \|𝒴\| in place of ‖x̄‖ (covariance), **set after the run** and labelled in the test.
The covariance bounds of B2 for the points themselves were met unchanged. Conclusion: R2 is fixed. The weights equal
the exact rational values to ≤ 4ε, and the points and weights use the same n + λ (B3 fourth moment).

### 13.4 Results C: the α = 1 default (`validation/scripts/ukf_alpha_study2.py`, `tests/verify_estimation_recheck2_ukf_alpha.py`)

Raw output: `validation/scripts/ukf_alpha_study2_results.json` (seed 4242). Values are the **normalised** ANEES
(ANEES/n, target 1), mean [95 % CI]. Multiply by 4 to compare with §11.4. "paired" is α = 1 minus α = 1e-3 on common draws.

**C1 cross-check.** Package UKF vs my textbook UKF, replica strong case, all 2000 runs × 30 epochs: max relative
deviation 2.75e-13 (x) and 1.50e-13 (P), against ≤ 1e-8. **pass.**

**C2 reproduction of §11.4** (replica design, N = 2000, ×4):

| quantity | mine | §11.4 | \|diff\| | limit 1.96√(SE²+SE²) | result |
|---|---|---|---|---|---|
| strong α=1e-3 k=1 | 81.5 [49.1, 113.9] | 101 [61, 142] | 19.5 | 51.9 | pass |
| strong α=1 k=1 | 5.73 [5.43, 6.03] | 5.90 [5.61, 6.19] | 0.17 | 0.42 | pass |
| strong α=1e-3 time-mean | 14.55 [10.33, 18.77] | 17.2 [11.9, 22.5] | 2.65 | 6.77 | pass |
| strong α=1 time-mean | 4.32 [4.20, 4.44] | 4.31 [4.23, 4.40] | 0.01 | 0.15 | pass |
| mild α=1e-3 k=1 | 4.25 [4.10, 4.39] | 4.44 [4.28, 4.60] | 0.19 | 0.22 | pass |
| mild α=1 k=1 | 3.90 [3.76, 4.03] | 4.06 [3.92, 4.20] | 0.16 | 0.19 | pass |

**n = 4, both designs** (N = 2000; normalised):

| case / design | α = 1e-3 k=1 | α = 1 k=1 | paired k=1 | paired time-mean | RMSE k=1 (1e-3 / 1) m | paired ΔMSE k=5 m² |
|---|---|---|---|---|---|---|
| strong / replica | 20.38 [12.28, 28.48] | 1.433 [1.358, 1.507] | −18.95 [−27.04, −10.85] | −2.56 [−3.59, −1.53] | 15.30 / 18.60 | −4.68 [−5.58, −3.78] |
| strong / **Bayesian** | 10.99 [9.23, 12.74] | 11.36 [9.45, 13.28] | **+0.375 [0.018, 0.731]** | +0.048 [−0.030, 0.126] | 15.41 / 16.75 | +0.07 [−0.43, 0.57] |
| mild / replica | 1.061 [1.025, 1.098] | 0.974 [0.941, 1.007] | −0.087 [−0.094, −0.081] | −0.008 | 2.56 / 2.58 | +0.005 |
| mild / Bayesian | 1.066 [1.030, 1.102] | 0.980 [0.947, 1.013] | −0.086 [−0.092, −0.080] | −0.008 | 2.58 / 2.58 | +0.004 |
| linear / both | 0.999 | 0.999 | 0.000 | 0.000 | 1.40 / 1.40 | 0 |

Linear: max deviation from my KF is 6.5e-9 / 5.2e-10 (x / P, α = 1e-3) and 4.9e-13 / 3.9e-13 (α = 1), against ≤ 1e-6. No
`CovarianceError` in any run of any configuration.

**Added after the first run** (harness validation and robustness; not pre-registered):
* Exact-moment LMMSE oracle, k = 1 (N = 2000): strong replica 0.949 [0.899, 1.000], strong Bayesian 0.939
  [0.885, 0.993], mild 0.979 / 0.986. NEES is heavy-tailed, so the normal-approximation CI under-covers at N = 2000.
  With the Bayesian design's deterministic LMMSE gain and 2e5 fresh draws, the mean is **1.0003 ± 0.0087** (max NEES 396).
  This confirms the harness. In the Bayesian design, E[NEES] = n is exact for the LMMSE, because its error covariance is P_LMMSE.
* Strong case re-run with N = 20 000. Replica: α = 1e-3 25.05 [21.42, 28.68], α = 1 1.433 [1.410, 1.455],
  paired −23.6 [−27.2, −20.0]. **Bayesian: α = 1e-3 12.63 [11.89, 13.36], α = 1 13.26 [12.46, 14.06], paired
  +0.631 [0.506, 0.756] at k = 1 and +0.120 [0.078, 0.161] for the time-mean.** RMSE k = 1: 16.47 vs 18.01 m.
* Deterministic-gain check (Bayesian design: K and P of the first update do not depend on z; 2e5 draws; independent of the
  study harness): strong 13.51 ± 0.30 (α = 1e-3) vs 14.18 ± 0.32 (α = 1). Position error SD per axis is
  (9.2, 14.3) m and (9.6, 15.9) m, while the filters claim (8.8, 2.0) m and (12.8, 2.2) m: both
  are overconfident across range by ~7×. Mild: 1.083 vs 0.990.

So the §11.4 headline (first-update ANEES 5.90 vs 101) is reproduced, but **it depends on the design**. With a fixed truth
and a random prior mean, α = 1 is ~17× more consistent. With a fixed prior mean and the truth drawn from the prior, the
two are indistinguishable at N = 2000 and α = 1 is ~5 % *less* consistent at N = 20 000. The oracle is ≈ 1 in both
designs, so neither design is invalid for the oracle. The UKF's relative performance, however, is not a robust property. On the mild
case, α = 1 is better in both designs (≈ 0.98 vs 1.06).

**Large n** (Bayesian design, N = 500, K stacked targets; normalised):

| n | case | α = 1e-3 k=1 | α = 1 k=1 | paired k=1 | time-mean (1e-3 / 1) | RMSE k=1 (1e-3 / 1) m | RMSE k=5 m |
|---|---|---|---|---|---|---|---|
| 12 | strong | 24.89 [21.81, 27.98] | 16.66 [14.35, 18.98] | −8.23 [−10.06, −6.40] | 4.14 / 3.26 | 15.70 / **22.08** | 3.19 / 3.36 |
| 12 | mild | 1.136 | 0.911 [0.873, 0.948] | −0.225 | 1.021 / 1.001 | 2.56 / 2.61 | 1.69 / 1.71 |
| 40 | strong | 30.97 [28.27, 33.68] | 0.952 [0.927, 0.977] | −30.0 [−32.7, −27.3] | 5.41 / 0.945 | 16.05 / **44.61** | 3.48 / 2.14 |
| 40 | mild | 1.208 | 0.905 [0.884, 0.927] | −0.303 | 1.022 / 0.998 | 2.57 / **2.90** | 1.77 / 1.79 |

At large n, α = 1 is more consistent in ANEES, but its sigma points sit at ±√n σ (316 m at n = 40, past the sensor 200 m away). Its first-update RMSE is
then 2.8× worse (44.6 vs 16.1 m, paired ΔMSE +1732 m² [1546, 1919]), and it is under-confident (0.79 at k = 5). A circular bearing mean
changes nothing material (0.929 vs 0.952). No numerical failures.

**Criteria.** C1 pass; C2 pass (6/6); C3(a) **fails in the Bayesian design** (passes in replica); C3(b) pass
(both designs); C3(c) pass; C3(d) pass; C4 pass (ANEES at n = 12 and 40, no failures; the RMSE cost is reported above, as pre-registered "reported,
not judged"). **Verdict by the pre-registered rule: "not supported".** The documented evidence for α = 1 (strong-case
consistency) does not survive a change of Monte Carlo design. What does hold: α = 1 is better on the mild case in both designs,
identical on the linear case, has no negative weight and a lower round-off floor, and has a better ANEES at large n (at a large
first-update RMSE cost). Neither α makes the strong case consistent. Whether to keep α = 1 on those grounds is the maintainer's
call. The rationale in `ukf.py` and in the module doc must be corrected either way (T5).

### 13.5 Results D: tests edited by b2b8e59

| Test | Change | Judgement |
|---|---|---|
| `test_estimation_robustness.py::test_as_noise_covariance_tolerance_edges` | Asymmetry edge now relative to dᵢdⱼ; PSD edge via correlation 1 ± k·rtol; every case repeated in 3 unit systems; a pure negative variance flips from "accepted at 0.1× tol" to "rejected" | **Not weakened.** It encodes the scale-free semantics correctly, the tolerances are unchanged (0.1×/10× rtol), and the invariance loop is a strengthening. The accept→reject flip is justified: a negative variance with no other entry has no scale-free tolerance. **Gap:** it exercises no zero-variance component with off-diagonal entries, no negative diagonal inside its row tolerance, and no column-only entries. Those are exactly where T1 and T2 live. The unit systems span only 1e-6…1e6 |
| `verify_estimation_equations.py::test_ukf_weights_closed_form` | reference `n+λ` formed as `a·a·(n+k)` | **Correct, and necessary.** The old reference differs from the corrected code by 8.3e-12 relative at α = 1e-3 (> its 1e-14 tolerance); the reference was the inexact one. The tolerance is unchanged. The reference now repeats the code's own operation order, so it is a weak oracle, but B1 confirms the same weights against exact rationals to ≤ 4ε |
| `verify_estimation_recheck_noise_cov.py` (3 R1 xfails) | only the `xfail` decorators were removed | **Correct:** the bodies are unchanged and pass. They cover the specific R1 matrices. The R1 failure class persists through another path (T2, new tests). The `R1` reason constant is now unused (nit) |
| `verify_estimation_recheck_ukf_alpha.py` (R2 xfail) | `1e-3` param no longer xfail | **Correct:** body and tolerances unchanged; passes. The `R2` constant is now unused (nit) |

### 13.6 Results E: `docs/modules/estimation.md` and module docstrings vs code

* Noise-covariance paragraph: rule (1) matches the code. "(3) a zero-variance component must have zero covariances"
  is **not what the code does**: only the row is checked (T1). "the checks are scale-free" and the `NOISE_COV_RTOL`
  comment "acceptance does not depend on the units" are **false** for zero and negative variances (T2). The round-off
  rationale ("kε relative … three orders of margin") does not hold for cancelling products (T3).
* α default paragraph and the `ukf.py` docstring: the numbers match §11.4 (5.90 vs 101, 4.06 vs 4.44, 19.7 vs 16.1 m,
  600× = 7.3e-6 / 1.2e-8, W₀ = −999 999 → 0), but they are presented as evidence of consistency that holds only in one
  Monte Carlo design (T5). The `ukf.py` docstring calls "[3.92, 4.20]" the band: it is the 95 % CI of the α = 1 value,
  and the band is [3.850, 4.153] (T6). "Re-check for large n": done here (§13.4). The first-update RMSE cost at n = 40 is
  2.8× and should be documented.
* "Residual round-off is O(ε‖x‖/α²)": consistent with B2 (measured constant ≤ 1.15).
* Equations (λ, χ, W) match the code and the exact-rational check.

### 13.7 Defects of this re-check

| ID | Severity | Location | Defect | Test |
|---|---|---|---|---|
| T1 | **high** (regression of b2b8e59) | `python/aeroforge/estimation/_linalg.py:91-102` | A zero-variance component's covariances are checked in its row only; the asymmetry check covers only the positive-variance block. `[[1, 5], [0, 0]]` is accepted and returned as `[[1, 2.5], [2.5, 0]]` (λ_min = −2.05). The KF (P₀ = 10·I) silently returns P₂₂ = −0.602. The previous rule rejected the input | `verify_estimation_recheck2_noise_cov.py::test_a5b_zero_variance_column_only_covariance_rejected[2x2,3x3]`, `::test_a5b_kf_never_receives_an_indefinite_r_from_an_asymmetric_input` |
| T2 | medium (residual R1) | `_linalg.py:82-102` (steps 2 and 4) | The negative-variance tolerance (relative to its own row) and the zero-variance tolerance (`rtol·max\|M\|`) are not scale-free. 29/1800 random scaled indefinite matrices are accepted; `[[1e12, 1e3], [1e3, 0]]` is accepted, and the KF returns P₂₂ = −1.0e-6 | `::test_a1_a2_verdict_invariant_under_mixed_diagonal_scaling_1e30`, `::test_a6_accepted_r_never_gives_negative_posterior_variance[zero-var,neg-var]` |
| T3 | medium (regression of b2b8e59) | `_linalg.py:41-47, 103-120` | False rejection of legitimate round-off. Φ P Φᵀ with a cancelling component is rejected in 52–99 % of cases (δ = 1e-6…0), against 0 % for the previous rule | `::test_a7_cancelling_product_with_small_variance_component_accepted[0.0,1e-06]` |
| T4 | low | `_linalg.py:110-120` | No overflow guard. An indefinite matrix whose correlation overflows is accepted (NaN eigenvalue), and \|entries\| ≳ 9e307 yield an accepted all-inf result | `::test_a4_overflowing_correlation_indefinite_rejected`, `::test_a4_huge_valid_matrix_returns_finite_or_is_rejected` |
| T5 | medium (evidence/docs) | `ukf.py:22-31`, `docs/modules/estimation.md` §1.4 | The α = 1 rationale (strong-case ANEES 5.90 vs 101) depends on the design. In the Bayesian design, α = 1 is less consistent (+0.631 [0.506, 0.756], N = 20 000) | `verify_estimation_recheck2_ukf_alpha.py::test_t5_alpha_one_more_consistent_on_strong_case_in_bayesian_design` |
| T6 | nit (docs) | `ukf.py:27` | "(band [3.92, 4.20])" is the CI of the α = 1 value; the band is [3.850, 4.153] | — |
| F6 | finding (test gap) | `tests/test_estimation_robustness.py:82` | The rewritten edge test does not cover zero-variance off-diagonals, column entries or in-row negative variances | — (covered by the T1/T2 tests) |

R2 is confirmed fixed (B1–B3). R1's specific cases are fixed, but the defect class remains through T2.

### 13.8 Recommended status

| Component | Status |
|---|---|
| `as_noise_covariance` (input validation used by KF/EKF/UKF/ESKF) | **implemented**, down from numerically verified: T1 is a regression that lets an O(1)-indefinite R/Q through |
| UKF weights, sigma points, UT | **numerically verified** (B1–B3 against exact rationals; C1 matches an independent UKF to 3e-13) |
| UKF default α = 1 | the implementation is correct. The **evidence does not support** the documented consistency rationale (T5) |
| KF, EKF, ESKF, discretisation, sensors, consistency tools | unchanged from §11.6 (**numerically verified**), conditional on T1/T2 for inputs with zero-variance components |
| anything | not **benchmark validated** |

### 13.9 Merge recommendation for PR #21

**Do not merge as is.** T1 must be fixed first: it is a regression introduced by b2b8e59, it makes the noise check
accept an indefinite matrix with λ_min = −2, and the fix is local (also check `a[:, idx]`, or test the asymmetry of the
full matrix scaled by `max(dᵢdⱼ, rtol·max|M|)`). Its strict xfails then turn into passing tests. T2 and T3 should be
resolved by an explicit, documented choice of tolerance class (§13.2), or accepted as documented limitations with
their xfails kept. T5 needs the α rationale in `ukf.py` and the module doc corrected; keeping α = 1 on the grounds that do hold is the maintainer's
call. T4, T6 and F6 can follow the merge.

**Gate** (`bash scripts/check.sh`, full, on this branch): all checks passed; pytest **639 passed, 13 xfailed**
(baseline at b2b8e59: 287 passed, 2 xfailed). The 11 new strict xfails are T1 (3), T2 (3), T3 (2), T4 (2) and T5 (1).

## 14. Implementer resolution of §13

Scope: the adopted decisions on T1–T6 and F6 (noise-covariance acceptance strict by default with
round-off declared via `atol`; stable UT form; UKF α chosen on data). Sub-sections 14.1–14.3 and 14.5–14.7
are filled in after the work; **14.4 (the α protocol) was written and committed before the α
study was first run**.

### 14.0 Summary

| Item | Resolution | Evidence | Test status |
|---|---|---|---|
| T1 (high) | Zero-variance components need an exactly zero row **and** column. `[[1, 5], [0, 0]]` is rejected | `verify_estimation_recheck2_noise_cov.py::test_a5b_*` (3) pass; `test_estimation_robustness.py::test_zero_variance_component_needs_exactly_zero_row_and_column` (6) | T1 strict xfails removed (they pass) |
| T2 (medium) | Strict rule, unit-invariant: negative variances rejected outright; asymmetry, \|C\| − 1 and −λ_min(C) ≤ τ(n) = 2n(n+2)u on the correlation form | A1/A2: 0 verdict mismatches, 0 false acceptances over 300 matrices × 6 random D ∈ [1e-30, 1e30]; A6 matrices rejected in every unit system | T2 strict xfails removed (they pass); `test_a6_same_matrices_rejected_in_other_units` first assertion inverted (it encoded the defect) |
| T3 (medium) | Noise-covariance rule: undeclared round-off on a cancelling product is rejected by design; declared round-off (`atol`) accepted; rigorous `congruence_bound` | §14.1–14.2; T3 matrices: strict rule rejects 200/200 (δ = 0) and 200/200 (δ = 1e-6), declared path accepts 200/200 each | T3 strict xfails kept (by design: round-off must be declared via `atol`); companion `test_estimation_noise_cov_declared.py::test_t3_cancelling_products_accepted_with_declared_atol` |
| T4 (low) | Overflow guard: every scaled intermediate must be finite; symmetrisation cannot overflow | `test_a4_overflowing_correlation_indefinite_rejected`, `test_a4_huge_valid_matrix_returns_finite_or_is_rejected` pass | T4 strict xfails removed |
| T5 (medium) | Stable UT form implemented and measured (§14.3); α chosen by the pre-registered protocol (§14.4–14.5): no admissible α, so **α = 1e-3** (literature fallback). The α = 1 rationale is removed from `ukf.py` and the docs | §14.3, §14.5 | T5 strict xfail kept (the α = 1 claim is false, and is no longer made) |
| T6 (nit) | "[3.92, 4.20]" is now described as the 95 % CI of the α = 1 value; the band is [3.850, 4.153] | `docs/modules/estimation.md` §1.4; `ukf.py` docstring rewritten | — |
| F6 | Edge tests cover zero-variance rows, columns and both; tiny (1e-300) covariances; in-row negative variances; units up to 1e±30; the declared path | `test_estimation_robustness.py` (4 new or rewritten tests) | pass |
| earlier test | `verify_estimation_recheck_noise_cov.py::test_round_off_negative_eigenvalue_is_accepted` (λ_min = −1e-13 assumed to be round-off) contradicts the strict rule's few-ulp tolerance | companion `test_round_off_eigenvalue_accepted_when_declared` | made strict xfail (by design: undeclared round-off rejected) |

### 14.1 Noise covariance: the strict rule (T1, T2, T4, F6)

`python/aeroforge/estimation/_linalg.py`: `as_noise_covariance` and `check_noise_covariance`.
The rule is in the docstring and in `docs/modules/estimation.md` §1, with the derivation of
τ(n). Measured:

* **A1/A2** (`test_a1_a2_verdict_invariant_under_mixed_diagonal_scaling_1e30`, unchanged body):
  0 mismatches and 0 false acceptances. Before the fix there were 29 mismatches.
* **A3** (near-singular spectra down to 1e-12, rank-deficient `B Bᵀ`, 300 mixed-scale full-rank
  `Φ P Φᵀ`): 0 rejections with the few-ulp tolerance.
* **A4**: NaN/inf rejected. Subnormal and zero matrices are accepted, finite and idempotent.
  `[[1e300, 1e300], [1e300, 5e-324]]` is rejected (overflowing correlation). `full(2, 1.7e308)`
  is accepted and returned finite: symmetrisation halves first when `M + Mᵀ` would overflow.
* **A5a** post-condition and **A5c** (super-unit correlations at every scale): pass.
* **A6**: `[[1e12, 1e3], [1e3, 0]]` and `[[1e12, 1e3], [1e3, −1e-7]]` are rejected in every unit
  system, so the KF never sees them.
* **No indefinite output.** If the computed λ_min(C) is below the eigensolver resolution
  −n·u·‖C‖₂, the returned matrix is the Gram projection `fl(G Gᵀ)`. It is PSD up to the rounding
  of that product, and the rule accepts it again. Fuzz test
  (`test_accepted_matrices_are_psd_and_harmless_in_the_kf`): 600 random matrices (PSD, slightly
  and strongly indefinite, zero rows, D up to 1e±6, half with a declared atol). 327 were
  accepted, 110 of them projected. Every accepted one is symmetric, has a non-negative diagonal
  and λ_min(C) ≥ −τ(n), and the KF posterior has no negative variance.
* **What the strict rule now rejects that b2b8e59 accepted:** anything indefinite by more than
  τ(n) in correlation form, including undeclared round-off of cancelling products (T3, by
  design) and the earlier verifier's −1e-13 eigenvalue. The full gate (§14.7) shows no other
  test, example or internal path depends on the old 1e-9 tolerance.

### 14.2 Declared round-off and error bounds (T3)

* `congruence_bound(A, B, b_atol)` bounds `fl(fl(A B) Aᵀ)` and its symmetrisation:
  `2γ_{2k+1}|A||B||A|ᵀ + (1 + 2γ_{4k+2})|A| b_atol |A|ᵀ + 2η(k(1 + ‖A‖_∞) + 1)`. The source is
  [HIGHAMMARY2019] eq. (3.5) and Lemma 2.2, which I read; the derivation is in the docstring.
  `test_congruence_bound_holds_against_exact_rationals` compares 400 random cases (mixed
  magnitudes, half with forced cancellation) with the exact rational `A B Aᵀ` (`Fraction`). The
  bound holds in every entry, for both the raw and the symmetrised product.
  `test_congruence_bound_input_error_term` checks the `b_atol` term the same way.
* `first_order_bounded`: rigorous for the rounding, checked against exact rationals (50 cases).
  `van_loan_bounded`: rigorous for the final product, **estimated** (first order, via
  `scipy.linalg.expm_cond`) for the exponential. It covers the double-integrator closed form at
  q ∈ {1e-8, 1, 1e8}, Δt ∈ {1e-4 … 10}, and its `atol` is accepted. It is not claimed as a bound.
* **The declared check.** The first plain eigenvalue clip in correlation scaling
  (`|Sᵢᵢ| + atolᵢᵢ`) failed on the T3 family: its change to the large, well-determined components
  exceeded their tight `atol` by up to 3e5×. It spreads the negative eigenvalue of the
  error-dominated component across all entries. I therefore measured four PSD candidates on
  six families (`validation/scripts/noise_cov_candidates.py`, raw output
  `noise_cov_candidates_results.json`). Counts are the candidate alone being within `atol`;
  the full rule tries them in order:

  | family (cases) | strict rejects | declared accepts | plain | white | corr θ=¼ | mixed |
  |---|---|---|---|---|---|---|
  | T3, δ = 0 (200) | 200 | 200 | 191 | 200 | 197 | 154 |
  | T3, δ = 1e-6 (200) | 200 | 200 | 172 | 200 | 199 | 96 |
  | T3, δ = 1e-3 (200) | 194 | 200 | 169 | 200 | 200 | 106 |
  | general Φ P Φᵀ with cancellation (300) | 1 | 300 | 97 | 284 | 285 | 292 |
  | user scalar atol 1e-6 (200) | 200 | 200 | 200 | 200 | 200 | 195 |
  | V diag(1, 0.3, −1e-13) Vᵀ, exact error declared (100) | 100 | **88** | 88 | 0 | 0 | 0 |

  The last family declares an `atol` with no slack: it is exactly the true deviation plus the
  product's rounding. The reconstruction's own rounding then exceeds it in 12/100 cases. This
  is the "sufficient, not necessary" limit of the candidate rule; a caller should not declare an
  error bound with zero margin. The order (plain, white, corr ¼, mixed) is fixed in
  `_DECLARED_CANDIDATES`. It was chosen after these measurements and is not tuned per test.
* **Where it is used.** No internal path currently passes a computed matrix to
  `as_noise_covariance`. The filters validate caller-supplied `Q`/`R`, and the ESKF's own `Q_d`
  (`van_loan`/`first_order` from validated scalar densities) is not re-validated. The policy makes
  the declared path mandatory for any future internal caller.

### 14.3 Stable UT form and its round-off (T5, first part)

`ukf.py`: `ȳ = 𝒴₀ + m` and `P = Σ_{i≥1} Wᵢ AᵢAᵢᵀ − s mᵀ − m sᵀ + (2 − α² + β) m mᵀ`
(`Aᵢ = 𝒴ᵢ − 𝒴₀`, `m = ȳ − 𝒴₀`, `s = Σ_{i≥1} Wᵢ Aᵢ`; cross-covariance alike). This equals the
textbook form in exact arithmetic for any weights; the derivation is in the docs §1.4. The mean
was already in the stable form. Measurement (`validation/scripts/ukf_ut_roundoff.py`): relative
error of the UT covariance against the exact rational UT of the same float points.
`*_before.json` is the pre-change code; the script asserted that its legacy copy was
bit-identical to the package then. `ukf_ut_roundoff_results.json` is after.

| case (n = 4) | α = 1e-3 before | after | α = 1 before | after |
|---|---|---|---|---|
| range–bearing σ = 10 m | 2.4e-14 | 2.3e-15 | 4.7e-21 | 1.4e-16 |
| range–bearing σ = 1e-2 m | 4.1e-21 | 1.4e-16 | 7.6e-24 | 6.3e-25 |
| range–bearing σ = 1e-6 m | 3.1e-21 | 0 | 2.0e-16 | 2.0e-16 |
| `y = x²`, mean 0 | **1.1e-11** | **2.2e-16** | 0 | 0 |
| `y = x²`, mean 1e3 | 1.2e-16 | 1.2e-16 | 0 | 0 |
| linear + offset 1e6 | 0 | 0 | 0 | 0 |

At α = 1e-3 the cancellation cost up to five digits (`x²` case) and now costs none. Two parts
were needed: removing the large central weight from the sum, and passing `Σ W^(c) = 2 − α² + β`
in closed form (`MerweScaledSigmaPoints.wc_sum`). The float `W₀^(c) ≈ −1e6` alone is accurate
only to 1.2e-10 absolute. With the array sum, the `x²` error was still 3.8e-12. The
"before → after" rise from ~1e-21 to ~1e-16 in some rows is rounding at the level of u, not a
loss. The **§11.4 floor against J P Jᵀ is unchanged**: 7.27e-6 at α = 1e-3 and 5.05e-9 at
α = 1, σ = 1e-6 m. It comes from the sigma points themselves (spacing ασ√n around ‖x‖ = 200 m),
not from the weighted sum, and no rearrangement removes it. Filter-level equivalence:
UNGM run 0 with the textbook form and with the stable form agrees to ≤ 1.3e-4 relative in the
squared error (the α = 1e-3 run is chaotic), and an independent plain-NumPy scalar UKF
reproduces the UNGM RMSEs of §14.5 (1.18e6, 93.7 and 8.05 at α = 1e-3, 0.1 and 1).

### 14.4 Pre-registered protocol for the UKF α default (written before any run)

Script: `validation/scripts/ukf_alpha_study3.py` (new; own truth and measurement generation,
own RNG streams `np.random.default_rng([2027, benchmark, run, stream])`; the package UKF with
the stable UT form of §14.3). Raw output: `validation/scripts/ukf_alpha_study3_results.json`.

**Design.** Bayesian only: x̂₀ fixed, truth x₀ ~ N(x̂₀, P₀), process and measurement noise drawn
from the model (under this design E[NEES] = n is exact for the exact posterior mean, §13.4).
Common random numbers: every α sees the same truth and measurements in a given run.

**Candidates.** α ∈ {1e-3, 1e-2, 0.1, 0.5, 1}, β = 2, κ = 0 (κ = 3 − n is out of scope).

**Benchmarks** (all additive Gaussian noise):

| id | problem | n | runs N | epochs |
|---|---|---|---|---|
| RB-S4 | range–bearing, strong (σ_pos/σ_vel = 50/5) — §11.4 / §13.1 spec: NCV, Δt = 1 s, q = 0.05 m²/s³, R = diag(1 m², (0.01 rad)²), x̂₀ = (200, 0, 0, 10), first update at t₀ | 4 | 2000 | 30 |
| RB-M4 | range–bearing, mild (15/1.5) | 4 | 2000 | 30 |
| LIN4 | same NCV, linear position measurement, R = I | 4 | 2000 | 30 |
| RB-S12, RB-M12 | K = 3 independent targets stacked into one filter (verifier's §13.4 large-n construction) | 12 | 500 | 30 |
| RB-S40, RB-M40 | K = 10 stacked targets | 40 | 500 | 30 |
| UNGM | univariate nonstationary growth model, Arulampalam et al. (2002) §VI eqs. (79)–(83): x_k = x_{k−1}/2 + 25x_{k−1}/(1 + x²_{k−1}) + 8cos(1.2k) + v_{k−1}, z_k = x_k²/20 + n_k, Q = 10, R = 1, k = 1…100. **Prior not given in that paper; my choice:** x̂₀ = 0, P₀ = 10 | 1 | 2000 | 100 |

**Metrics** (per benchmark and α). Position error for range–bearing (both coordinates, averaged
over targets), the state for UNGM and LIN4 position.
* RMSE at the first update, RMSE₁ = √(mean over runs of ‖e₁‖²/d) (d = number of error
  coordinates), and the time-averaged RMSE_T = √(mean over runs and epochs of ‖e_k‖²/d).
* ANEES/n, time-averaged: mean over runs and epochs of NEES_k/n; its 95 % CI from the per-run
  time means (normal approximation across N independent runs). ANEES/n at k = 1 is reported,
  not judged.
* Uncertainty of every comparison: paired bootstrap over runs (B = 2000 resamples, same run
  indices for all α within a benchmark, independent across benchmarks; seed 2027).

**Decision rule.**
1. *Numerical failure:* an α with any `CovarianceError` on any benchmark is inadmissible.
2. *Consistency admissibility:* with L_b(α) = |ln(ANEES_b(α)/n)| (time-averaged), and α*_b the
   α with the smallest L_b, α is admissible on b iff the paired-bootstrap 95 % CI of
   L_b(α) − L_b(α*_b) contains a value ≤ 0 ("no worse than the best by more than its CI").
   α is admissible iff admissible on all eight benchmarks.
3. *Accuracy score:* S(α) = max over the 16 pairs (b, r), r ∈ {RMSE₁, RMSE_T}, of
   RMSE_{b,r}(α) / min_{α′} RMSE_{b,r}(α′) (worst-case ratio to the per-problem best; all five
   candidates enter the minimum).
4. Among admissible α, the one with the smallest S is **clearly better** iff there is no other
   admissible α, or the paired-bootstrap 95 % CI of S(second)/S(best) lies entirely above 1.
   It then becomes the default.
5. Otherwise (no admissible α, or no clear winner): the default is the literature value
   α = 1e-3 of Wan & van der Merwe (2000, §3: "usually set to a small positive value (e.g.,
   1e-3)"; [WAN2000] in `SOURCES.md`, read), and the documentation states the measured trade-off.

Nothing in this protocol is changed after the first run; any additional analysis is labelled
"added after the run".

### 14.5 Results of the pre-registered α protocol

Run once, as registered: `uv run python validation/scripts/ukf_alpha_study3.py 10`, 67 s
wall-clock on 10 workers. Raw output: `validation/scripts/ukf_alpha_study3_results.json`.
No `CovarianceError` occurred in any run of any benchmark or α. Values below are copied from
that file. "L − L* CI low" is the 2.5 % bootstrap quantile of L_b(α) − L_b(α*_b), where
L = |ln(ANEES/n)|; α is admissible on b iff it is ≤ 0.

| benchmark | α | RMSE₁ (ratio) | RMSE_T (ratio) | ANEES/n time-avg [95 % CI] | ANEES/n k = 1 | L − L* CI low | admissible |
|---|---|---|---|---|---|---|---|
| RB-S4 | 0.001 | 11.51 (1.000) | 2.652 (1) | 2.759 [2.256, 3.263] | 12.08 | -0.0003 | yes |
|  | 0.01 | 11.51 (1.000) | 2.652 (1) | 2.759 [2.256, 3.263] | 12.08 | -0.0003 | yes |
|  | 0.1 | 11.52 (1.001) | 2.653 (1) | 2.759 [2.255, 3.263] | 12.07 | +0.0000 | yes |
|  | 0.5 | 11.72 (1.018) | 2.679 (1.01) | 2.759 [2.232, 3.286] | 12.04 | -0.0103 | yes |
|  | 1 | 12.55 (1.091) | 2.798 (1.055) | 2.853 [2.275, 3.431] | 12.61 | +0.0036 | **no** |
| RB-M4 | 0.001 | 1.783 (1.000) | 1.238 (1) | 1.003 [0.9922, 1.015] | 1.046 | -0.0030 | yes |
|  | 0.01 | 1.783 (1.000) | 1.238 (1) | 1.003 [0.9922, 1.015] | 1.046 | -0.0030 | yes |
|  | 0.1 | 1.783 (1.000) | 1.238 (1) | 1.003 [0.9921, 1.014] | 1.045 | -0.0029 | yes |
|  | 0.5 | 1.784 (1.001) | 1.238 (1) | 1.001 [0.9894, 1.012] | 1.016 | +0.0000 | yes |
|  | 1 | 1.789 (1.004) | 1.239 (1) | 0.9958 [0.9847, 1.007] | 0.9599 | -0.0052 | yes |
| LIN4 | 0.001 | 0.9948 (1.000) | 0.7335 (1) | 0.9875 [0.9777, 0.9973] | 0.9905 | +0.0000 | yes |
|  | 0.01 | 0.9948 (1.000) | 0.7335 (1) | 0.9875 [0.9777, 0.9973] | 0.9905 | -0.0000 | yes |
|  | 0.1 | 0.9948 (1.000) | 0.7335 (1) | 0.9875 [0.9777, 0.9973] | 0.9905 | -0.0000 | yes |
|  | 0.5 | 0.9948 (1.000) | 0.7335 (1) | 0.9875 [0.9777, 0.9973] | 0.9905 | -0.0000 | yes |
|  | 1 | 0.9948 (1.000) | 0.7335 (1) | 0.9875 [0.9777, 0.9973] | 0.9905 | -0.0000 | yes |
| RB-S12 | 0.001 | 11.85 (1.000) | 2.782 (1.022) | 4.517 [4.031, 5.003] | 26.59 | +0.3903 | **no** |
|  | 0.01 | 11.85 (1.000) | 2.78 (1.022) | 4.441 [3.965, 4.917] | 25.97 | +0.3753 | **no** |
|  | 0.1 | 11.87 (1.002) | 2.721 (1) | 3.036 [2.706, 3.367] | 15.04 | +0.0445 | **no** |
|  | 0.5 | 12.55 (1.058) | 2.787 (1.024) | 2.809 [2.471, 3.148] | 12.98 | +0.0000 | yes |
|  | 1 | 15.89 (1.341) | 3.341 (1.228) | 3.344 [2.971, 3.716] | 16.84 | +0.1313 | **no** |
| RB-M12 | 0.001 | 1.799 (1.000) | 1.248 (1) | 1.013 [0.9992, 1.027] | 1.113 | -0.0130 | yes |
|  | 0.01 | 1.799 (1.000) | 1.248 (1) | 1.013 [0.9992, 1.027] | 1.113 | -0.0130 | yes |
|  | 0.1 | 1.8 (1.000) | 1.248 (1) | 1.012 [0.9981, 1.026] | 1.102 | -0.0127 | yes |
|  | 0.5 | 1.803 (1.002) | 1.248 (1) | 0.9988 [0.9854, 1.012] | 0.9698 | +0.0000 | yes |
|  | 1 | 1.828 (1.016) | 1.25 (1.002) | 0.9926 [0.9795, 1.006] | 0.8755 | -0.0071 | yes |
| RB-S40 | 0.001 | 12.25 (1.000) | 3.072 (1.044) | 6.888 [4.532, 9.244] | 32.02 | +1.5537 | **no** |
|  | 0.01 | 12.25 (1.000) | 3.06 (1.04) | 6.559 [4.234, 8.884] | 29.47 | +1.4935 | **no** |
|  | 0.1 | 12.32 (1.006) | 2.943 (1) | 4.136 [2.501, 5.772] | 14.15 | +0.9923 | **no** |
|  | 0.5 | 15.6 (1.274) | 3.463 (1.176) | 4.107 [2.833, 5.382] | 16.74 | +1.0989 | **no** |
|  | 1 | 32.42 (2.647) | 6.434 (2.186) | 0.9453 [0.9389, 0.9517] | 0.9506 | +0.0000 | yes |
| RB-M40 | 0.001 | 1.87 (1.000) | 1.245 (1) | 1.02 [1.013, 1.028] | 1.231 | +0.0003 | **no** |
|  | 0.01 | 1.87 (1.000) | 1.245 (1) | 1.02 [1.013, 1.028] | 1.23 | +0.0003 | **no** |
|  | 0.1 | 1.871 (1.000) | 1.245 (1) | 1.016 [1.008, 1.023] | 1.188 | -0.0042 | yes |
|  | 0.5 | 1.889 (1.010) | 1.246 (1.001) | 0.993 [0.9861, 1] | 0.9408 | -0.0010 | yes |
|  | 1 | 2.075 (1.109) | 1.258 (1.011) | 0.9945 [0.9875, 1.001] | 0.9104 | +0.0000 | yes |
| UNGM | 0.001 | 10.66 (1.176) | 1.12e+06 (1.44e+05) | 0.01901 [0.01899, 0.01903] | 0.01749 | +3.7261 | **no** |
|  | 0.01 | 10.66 (1.176) | 1.429e+04 (1835) | 0.02074 [0.02073, 0.02076] | 0.01752 | +3.6389 | **no** |
|  | 0.1 | 10.65 (1.175) | 98.82 (12.69) | 1.029 [0.8214, 1.236] | 0.02105 | +0.0000 | yes |
|  | 0.5 | 10.3 (1.137) | 10.48 (1.346) | 0.09804 [0.0766, 0.1195] | 0.1836 | +1.9647 | **no** |
|  | 1 | 9.06 (1.000) | 7.787 (1) | 1.185 [1.001, 1.369] | 1.123 | -0.1140 | yes |

Decision rule, step by step:

| α | 0.001 | 0.01 | 0.1 | 0.5 | 1 |
|---|---|---|---|---|---|
| S(α) worst-case RMSE ratio | 1.44e+05 | 1835 | 12.69 | 1.346 | 2.647 |
| admissible on all 8 | no | no | no | no | no |
| inadmissible on | RB-S12, RB-S40, RB-M40, UNGM | RB-S12, RB-S40, RB-M40, UNGM | RB-S12, RB-S40 | RB-S40, UNGM | RB-S4, RB-S12 |

1. No numerical failures.
2. **No α is admissible on all eight benchmarks.** Small α (≤ 1e-2) is significantly less
   consistent at n = 12 and n = 40 (strong) and on UNGM. α = 0.1 fails at n = 12 and 40
   (strong). α = 0.5 fails at n = 40 (strong) and on UNGM. α = 1 is significantly less
   consistent than the best on strong range–bearing at n = 4 (time-avg ANEES/n 2.85 vs 2.76;
   L − L* CI low +0.0036) and n = 12.
3. Worst-case RMSE ratio S(α): 1.44e5 (1e-3, the UNGM divergence), 1835 (1e-2), 12.7 (0.1),
   **1.35 (0.5)**, 2.65 (1, the first update at n = 40).
4. There is no admissible α, so step 4 does not apply.
5. **Outcome: default α = 1e-3**, the literature fallback (Wan & van der Merwe 2000, §3).

**What the data say** (reported, not part of the rule):
* **UNGM** (n = 1): α = 1e-3 and 1e-2 **diverge**: time-averaged RMSE 1.12e6 and 1.43e4, with
  ANEES/n ≈ 0.02 (vastly under-confident). α = 0.1 reaches 98.8 and α = 0.5 reaches 10.5.
  α = 1 is best at 7.79 (ANEES/n 1.19). The independent scalar UKF of §14.3 gives the same
  numbers, so this is the method at small α: the UT degenerates to a second-order Taylor
  extrapolation of 25x/(1 + x²) with a large prior variance. It is not an implementation fault.
* **Strong range–bearing, n = 40**: α = 1 is the only consistent choice (ANEES/n 0.945 against
  6.9 at 1e-3), but its first-update RMSE is 2.6× the best (32.4 m against 12.3 m) and its
  time-averaged RMSE 2.2× (6.43 m against 2.94 m at α = 0.1). This confirms §13.4's large-n
  cost.
* **Strong range–bearing, n = 4 and 12**: every α is overconfident (time-avg ANEES/n ≥ 2.8,
  first update ≥ 12). α = 1 is slightly but significantly worse than α ≤ 0.5 at n = 4,
  confirming §13.4's T5 finding, and clearly worse at n = 12 (RMSE₁ 1.34×).
* **Mild and linear**: all α agree within 1–2 % in RMSE (11 % at the first update for α = 1 at
  n = 40), and every ANEES/n is within a few % of 1.
* No α is good everywhere. The minimax-RMSE α = 0.5 is inadmissible by consistency on UNGM
  (ANEES/n 0.098) and at n = 40. α = 1e-3 is a poor default for UNGM-like problems with
  strong curvature and a broad prior. Whether to require α explicitly instead of defaulting is
  for the maintainer to decide (§14.7). I have not done that, because the protocol fixed the
  fallback before the run.

### 14.6 Documentation changes

* `docs/modules/estimation.md` §1: rewritten noise-covariance paragraph (strict rule and τ(n)
  derivation, Gram projection and the Frobenius-nearest-PSD derivation, declared path and its
  candidate list, `congruence_bound` with source), §1.2 bounded discretisations, §1.4 stable
  UT form with the before/after table, the α decision with the measured trade-off, and the T6
  correction. §5 gains limitations for α and for declared round-off. The references list
  [HIGHAMMARY2019] and [ARULAMPALAM2002].
* `ukf.py` module docstring: the α = 1 rationale and the "[3.92, 4.20] band" text are removed.
  It now has the stable form, the measured round-off, the α = 1e-3 default as the protocol's
  fallback, and the trade-off. `_linalg.py` and `discretize.py` docstrings state exactly what is
  checked and what is a bound or an estimate.
* `SOURCES.md`: [HIGHAMMARY2019] (read: eq. 1.1, model 1.2, Lemma 2.2, eq. 3.5, the remark after
  Theorem 3.4) and [ARULAMPALAM2002] (read: §VI eqs. 79–83 from the page image; the prior is not
  stated). Higham 2002, Al-Mohy & Higham 2009 and the UNGM's earlier sources are cited as
  attributions only and are marked as not consulted.

### 14.7 Gate, status and open points

**Gate** (`bash scripts/check.sh`, full, at `4ec988e`): all checks passed. pytest: **664 passed,
6 xfailed**. Re-check 2 had 639 passed and 13 xfailed. The six remaining strict xfails are:
T3 ×2 (by design, undeclared round-off), the earlier −1e-13 round-off test (by design), T5 (the α = 1
claim, which is false and no longer made), and H2 ×2 (UKF inconsistency on strong
range–bearing, a method limitation). The final commit adds only this section and a comment
correction, and the gate was re-run on it before the push.

| Component | Recommended status |
|---|---|
| `as_noise_covariance` (strict rule), `congruence_bound`, `first_order_bounded` | **implemented**, with exact-arithmetic tests. Needs an independent re-check before it is called **numerically verified** |
| declared-error check | **implemented**. It is sufficient, not necessary; it fails on 12/100 matrices whose `atol` has no slack (§14.2) |
| `van_loan_bounded` | **implemented**. Its expm term is an estimate, not a bound |
| UKF (stable UT form) | as §13.8, plus the before/after round-off of §14.3. The default α = 1e-3 is the literature fallback, not a measured optimum (§14.5) |

**Open, for the maintainer:**
1. The pre-registered fallback gives α = 1e-3, which diverges on UNGM. Requiring α explicitly
   (no default) is the alternative the maintainer allowed. I did not adopt it, because the
   protocol fixed the fallback before the run.
2. The ESKF does not re-validate its internally computed `Q_d`. Doing so through the declared
   path would cost an `expm_cond` per step if `van_loan_bounded` were used, so the cheaper
   rigorous part alone would need its own decision.

### 14.8 Round 2: α without a default, declared Q_d in the ESKF, the slack factor

The maintainer decided the two open points of §14.7 and asked for a third item. All
measurements in this section were added after the §14.5 run. None of them changes a §14.5 number
or the §14.4 rule.

**1. α has no default (round-2 addendum).**
- `MerweScaledSigmaPoints(n, alpha, …)` and `UnscentedKalmanFilter(x0, p0, points)` require α.
  The filter also accepts the shorthand `alpha=`; passing both `points` and `alpha` is a
  `ValueError`.
- Omitting α raises `TypeError`. The message says that α is required and points to
  `docs/modules/estimation.md` §1.4.
- Tested in `test_ukf_alpha_has_no_default`.
- Internal callers that relied on the default now pass α explicitly, with the value they ran with
  at the last gated state, 57c18e6 (α = 1e-3):
  - `verify_estimation_equations.py` (UKF ≡ KF);
  - `verify_estimation_adversarial.py` (NaN measurement; the `ctor`-parametrised test);
  - `test_estimation_filters.py` (NaN P₀);
  - `test_estimation_nonlinear.py` (two tests);
  - the `ctor`-parametrised tests in `test_estimation_robustness.py` and
    `verify_estimation_recheck_noise_cov.py`, through a local `_ukf` helper.
- No tolerance changed. Every other caller already passed α.
- §1.4 of the module doc now publishes the full 8 × 5 evidence table. It gives RMSE ratios
  (time-averaged and first update) with 95 % paired-bootstrap percentile CIs, and ANEES/n
  (time-averaged and first update) with 95 % CIs. Selection guidance follows, explicitly not a
  default.
- The RMSE-ratio CIs were not stored by the §14.5 run. `ukf_alpha_study3.py` now also reports
  them (`rmse_*_ratio_ci`). They are taken from the same bootstrap replicates as the decision,
  with no new random draws.
- The re-run reproduced every earlier field of `ukf_alpha_study3_results.json` exactly (checked
  by comparing the JSON field by field), so §14.5 stands unchanged.

**2. Internal computed covariances through the declared path.**
- `van_loan_bounded` / `first_order_bounded` now return a `BoundedDiscretization` with these
  fields:
  - `phi`, `qd`;
  - `atol = atol_rigorous + atol_estimated`;
  - `method`;
  - `estimate`, a label, empty if nothing is estimated;
  - `excludes`, the error sources not covered;
  - the property `is_rigorous`.
- For Van Loan, the expm term is labelled "first-order estimate (…), not a bound".
- `first_order_bounded` is rigorous for rounding. Its `excludes` names the O(Δt²) truncation.
- `GnssInsEskf._propagate` validates every step's `Q_d` with
  `check_noise_covariance(Q_d, 15, "ESKF discretised process noise Q_d", atol=…)`. It uses the
  returned matrix and stores `(BoundedDiscretization, NoiseCovarianceInfo)` in
  `last_process_noise`.
- `propagate` now commits nothing (state, P, IMU history) if that check raises.
- The private hook `GnssInsEskf._disc` now returns the `BoundedDiscretization`. Two verifier
  tests patch it to capture the Φ the filter uses: `verify_estimation_ins.py` and
  `verify_estimation_recheck_ins.py`. They were adapted to read `.phi`. They capture the same
  matrix, and no assertion or tolerance changed.
- Cost: the §14.7 open point was the `expm_cond` cost per step. `van_loan_bounded` now takes
  `expm_conditioning="bound"` by default, which replaces κ by an upper bound on the Fréchet
  derivative norm, `‖L‖ ≤ e^{φ}(1 + ω + ω²/6)`. Here φ ≥ ‖FΔt‖₂ and ω ≥ ‖WΔt‖₂ (derivation in
  module doc §1.2).
- `"exact"` keeps `expm_cond`. The double-integrator coverage test runs with both. A first
  version used `e^{‖MΔt‖₂}`, which overflowed for `q = 1e8, Δt = 10`. The test caught that, and
  the block-triangular bound replaced it.
- The check of each candidate is now lazy: it stops at the first acceptable one. The result is
  identical, because the same candidate is returned. The change is cheaper when `M` itself
  passes.

Measured with `validation/scripts/eskf_qd_declared.py` (300 random nominal states per row,
Δt ∈ {0.0025, 0.01, 0.1, 1} s):

| configuration | discretisation | strict rejects | declared rejects | max change / atol |
|---|---|---|---|---|
| VRW + ARW only (bias densities 0) | Van Loan | **60** (all at Δt = 1 s) | 0 | 1.4e-11 |
| VRW + ARW only | first order | 0 | 0 | 0 |
| random-walk, Gauss–Markov, tactical, all-zero noise | both | 0 | 0 | 0 |

- The 60 strict rejections are real spurious rejections that the ESKF would have hit had it
  validated `Q_d` strictly. The exact `Q_d` has zero bias rows, and `van_loan` returns
  variances ≈ −1.4e-38 there.
- Cost, measured interleaved with the bare discretisation:

  | discretisation | bare | `*_bounded` + check | added per IMU step |
  |---|---|---|---|
  | Van Loan | 0.024 ms | 0.168 ms | 0.145 ms |
  | first order | 0.007 ms | 0.114 ms | 0.106 ms |

  An ESKF step now takes 0.24 ms (Van Loan).
- New tests:
  - `test_eskf_van_loan_qd_round_off_is_declared_not_rejected` (300 states; requires ≥ 30
    strict rejections so that the case is exercised; 60 measured);
  - `test_eskf_validates_its_qd_and_labels_the_estimate` (both discretisations; ≥ 20 of 40
    steps repaired within `atol`; 37 measured);
  - `test_eskf_rejects_qd_outside_its_declared_error_without_state_change`.
- Other internal covariances: `Qc = diag(σ²)` (`error_dynamics`) and the GNSS
  `R = diag(σ²)` are diagonal and non-negative, so they are exactly PSD and stay on the strict
  rule. UKF covariances are state covariances, Cholesky-checked at the next draw.

**3. Sufficiency limitation and slack factor.** `noise_cov_candidates.py` now reports two more
things per family:
- the *required slack* of each case: the smallest `max |cand − M|/atol` over the
  strict-accepted candidates, with `M` itself counting 0;
- the declared rule's acceptances at `k·atol`, k ∈ {1, 1.25, 1.5, 2, 4}.

It also adds an `eskf-qd` family. The rule was fixed before running: *recommend the smallest
power of two ≥ the largest required slack of any case*. All round-1 fields of the JSON were
reproduced exactly.

> **Correction (round 3, R3-D5; see §16.2).** "Fixed before running" is not supported by the
> history. The rule was written into the script before its first run in that session, but it
> was committed only together with its results, in `ba3866f`. Nothing in git shows the order.
> The recommendation itself was withdrawn in round 3 (§16).

| family | cases | largest required slack | rejected at k = 1 | at 1.25 | at 2 |
|---|---|---|---|---|---|
| t3-0 / t3-1e-6 / t3-1e-3 | 200 each | 0.52 / 0.46 / 0.58 | 0 | 0 | 0 |
| general | 300 | 0.25 | 0 | 0 | 0 |
| user | 200 | 0.072 | 0 | 0 | 0 |
| eig-1e-13 (exact, zero-slack atol) | 100 | **1.053** | **12** | 0 | 0 |
| eskf-qd | 300 | 5.0e-12 | 0 | 0 | 0 |

- The recommended slack is **2 × a tight, margin-free `atol`**.
- The library's own bounds (`congruence_bound`, `*_bounded`) need none: their rounding terms
  already carry a factor ≥ 2, and they had 0 rejections in 1,200 matrices.
- Both points are documented in the docstrings of `check_noise_covariance` and
  `as_noise_covariance`, and in module doc §1 and §5.

**Status update to §14.7.** The UKF row now reads: *α required (no default); evidence and
guidance in doc §1.4*. `van_loan_bounded`: *implemented; the expm term is an estimate, labelled
as such in its result*. ESKF `Q_d`: *validated each step through the declared path*. The two
§14.7 open points are closed by these decisions.

**Gate** (`bash scripts/check.sh`, full, on the round-2 tree): all checks passed. pytest:
**669 passed, 6 xfailed**, up from 664 with 5 new tests. The six strict xfails are the same as in
§14.7. After the gate, only this paragraph was added.

## 15. Round-3 re-check (independent re-check 3 of `ba3866f`)

Scope: the commit after `57c18e6`, `ba3866f` (α required, the ESKF's `Q_d` through the declared
path, `BoundedDiscretization`, the cheap Fréchet bound, the slack factor, the changed verifier
tests). Worktree `.worktrees/recheck-est3`, branch `verify/estimation-r3`, from
`origin/feat/estimation` at `ba3866f`. Fresh `.venv` built in this worktree (`uv sync --locked
--all-extras --all-groups`). The implementation is not changed. New tests:
`tests/verify_estimation_r3_*.py`. Defects get strict xfails that name the defect ID (`R3-Dk`).

### 15.1 Expectations and tolerances (written and committed before any check was run)

Before writing this, I only **read** code, docs and git history; nothing was executed. Two
facts were seen while reading and are recorded here as observations, not results:
(i) `git log -S"smallest power of two" --all` shows the slack rule first appearing in
`ba3866f`, the same commit as its results; (ii) `van_loan_bounded`'s `atol_rigorous` has no
underflow term (unlike `congruence_bound`), and it is not symmetrised although `Q_d` is.

**1. α required.**
* 1a *No silent default.* `MerweScaledSigmaPoints(n)`, `MerweScaledSigmaPoints(n, None)`,
  `UnscentedKalmanFilter(x0, P0)`, `(x0, P0, None)`, `(x0, P0, alpha=None)` all raise `TypeError`
  citing §1.4. `dataclasses.replace`, `copy.copy`, `copy.deepcopy` and a pickle round trip keep the
  caller's α (no path re-creates the object with a default). A grep of the branch for a
  service, MCP or CLI surface that builds a UKF finds none (expected: none exists on this branch).
  Every validation script passes α. Pass: 0 silent defaults.
* 1b *Tables.* Every number in the two §1.4 tables (8 × 5, RMSE ratios with CIs; ANEES/n with CIs;
  ✗ marks) equals `ukf_alpha_study3_results.json` at the printed precision. Pass: 0 mismatches.
* 1c *CI method.* ANEES/n CIs must be computed across the N independent runs (per-run time means),
  not across correlated epochs; RMSE-ratio CIs must resample runs (paired, same indices for all α).
  Expected from reading `decide`/`_ci`/`_ratio_ci`: correct on both counts.
* 1d *Independent reproduction.* My own UKF (textbook scaled UT written from the doc §1.4 formulas,
  not the package), my own truth/measurement generator and seeds (`[3_2026, benchmark, run,
  stream]`), the same benchmark specs (§14.4). Rows: **RB-S40** (500 runs) and **UNGM** (2000 runs),
  all five α, plus RB-S4 if time allows. Tolerance per metric (RMSE₁, RMSE_T, ANEES/n time-avg,
  ANEES/n first): `z = |mine − published| / √(se_mine² + se_pub²) ≤ 3`, where se_pub is the
  published 95 % half-width / 1.96 (ANEES) or, where only point values are published (RMSE),
  se_pub := se_mine (same N and design). Exception, fixed now: UNGM time-averaged RMSE for
  α ≤ 1e-2 is a divergence with heavy tails; there I require the same order of magnitude (ratio of
  mine to published in [0.5, 2]) and a ratio to the best α > 100. The qualitative conclusions must
  hold: on RB-S40 only α = 1 has ANEES/n within [0.9, 1.1] and its RMSE₁ ratio is > 2; on UNGM
  α ≤ 1e-2 diverge.
* 1e *"No new random draws, reproduced exactly".* (i) `_ratio_ci` consumes no RNG and runs after
  every `rng.integers` call of its benchmark, so the bootstrap stream is unchanged; (ii) every field
  of `ukf_alpha_study3_results.json` present at `57c18e6` is bit-identical at `ba3866f`; (iii) my own
  re-run of the script at `ba3866f` reproduces the committed JSON exactly. Pass: 0 differing fields.
  If (iii) differs only in the last bits (threading/BLAS), I report "reproduced to ≤ 1e-12 relative",
  not "exactly".

**2. ESKF `Q_d` declared path.**
* 2a *Proven vs estimated.* Every term in `atol_rigorous` must be a proven bound relative to the
  stated exact quantity; every first-order quantity must sit in `atol_estimated` and be labelled.
  Oracle: exact rational arithmetic (`fractions.Fraction`) of `sym(Φ̂·Ê₁₂)` from the computed
  float blocks (Van Loan) and of `Ŵ·Δt` (first order). Expected: (i) with subnormal products the
  Van Loan and first-order `atol_rigorous` **can be violated** (no η term), e.g.
  `first_order_bounded([[0]], [[3η]], 0.5)`; (ii) the Van Loan rounding term bounds the
  *unsymmetrised* product; for `sym` the error at (i, j) is ≤ ½γ_n(Bᵢⱼ + Bⱼᵢ), B = |Φ||E₁₂|, which
  the doubled `γ_n Bᵢⱼ` covers only if Bⱼᵢ ≤ 3Bᵢⱼ — I expect to find reachable inputs with
  Bⱼᵢ > 3Bᵢⱼ (a proof gap) but no measured violation on normal-range inputs. A measured violation
  of `atol_rigorous`, or a reachable input outside its proof, is a defect (no unsupported
  "rigorous" claims). The labels (`estimate`, `is_rigorous`, `excludes`) must agree with the
  module doc, the policy specification, and the report.
* 2b *Fréchet bound* `‖L‖ ≤ e^φ(1 + ω + ω²/6)`, φ = `_norm2_upper(FΔt)` ≥ ‖FΔt‖₂,
  ω = `_norm2_upper(WΔt)` ≥ ‖WΔt‖₂, ‖L‖ the operator norm of `E ↦ L(A, E)` induced by the
  Frobenius norm (the norm in which `expm_cond`'s κ is defined: ‖L‖ = κ‖e^A‖_F/‖A‖_F). I derive
  it independently in §15.2. Expected: the bound is **correct**. Numerical test: ‖L‖ computed
  exactly as the 2-norm of the 4n² × 4n² Kronecker matrix of L (columns from
  `scipy.linalg.expm_frechet` on the basis), cross-checked with `expm_cond`; families: random
  Gaussian F at ‖FΔt‖ ∈ [1e-3, 30], nilpotent Jordan blocks with superdiagonal up to 1e3,
  highly non-normal triangular F, F = cI (where the bound is attained), skew-symmetric F,
  W from 0 to ω = 1e3, and ESKF Jacobians. Pass: `bound ≥ ‖L‖·(1 − 1e-10)` in every case; a
  counterexample is a defect.
* 2c *Failure changes nothing.* With `_disc` patched to return a `Q_d` indefinite beyond its
  `atol`: `propagate` raises `CovarianceError`; `state`, `P`, `t`, the epoch history (length, every
  prior, covariance, IMU record and measurement list) and `last_process_noise` are bit-identical.
  Same for a failure inside a delayed-measurement replay (`update` with a past `t_valid`).
  Prediction: everything is unchanged **except** `last_process_noise`, which the replay's earlier
  successful `_propagate` calls overwrite before a later step fails — if so, a low-severity defect
  (the docstring promises the replay is transactional). A natural failure (InsNoise density
  1e160, so σ² = inf) must also surface as an exception with no state change.
* 2d *60/300.* Re-implemented loop (my code, the script's state generator semantics): with the
  script's seed (1) I expect exactly 60 strict rejections, all at Δt = 1 s, 0 declared rejections,
  max change/atol = 1.428e-11 (relative 1e-6). With my own seed (2026_3, 300 states) I expect
  strict rejections only at Δt = 1 s, 0 declared rejections, max change/atol ≤ 1e-9, and the
  most negative variance of a rejected `Q_d` of order −1e-38.
* 2e *Cost.* My own interleaved timing (min of 7 repetitions, 200 tactical-grade states, Δt =
  0.01 s): published added cost 0.145 ms per step, ESKF step 0.24 ms. Pass: within ±50 % (shared
  machine). I also time the VRW-only Δt = 1 s states, where projections run, and report it.

**3. Slack factor.**
* 3a *History.* Pre-registration of the slack rule is verifiable only if a commit before the
  results contains the rule. Observation (i) above says it is not; if confirmed, the claim "the
  rule was fixed before the measurement" is unsupported by evidence (accuracy-policy finding), unlike §14.4,
  which was committed separately in `36a5169`.
* 3b *Is 2× enough for its own family?* The eig-1e-13 family re-run with 10,000 matrices (my seed).
  Expected: maximum required slack < 2 (the excess is reconstruction rounding). If any case needs
  > 2, the recommendation does not cover the family that motivated it (defect).
* 3c *Wrongful acceptance.* Construct matrices whose negative eigenvalue is real beyond the
  declared error, certified exactly: a rational vector v with `vᵀSv + |v|ᵀ·atol·|v| < 0` (then no
  PSD X with |S − X| ≤ atol exists). Expected: 2·atol **accepts** such matrices (by construction a
  slack of k accepts up to k·atol from PSD). This is the documented price of slack (module doc §1,
  `check_noise_covariance` docstring), so it is a finding, not a defect, unless a document claims
  2× is safe against real indefiniteness. I also expect to construct a family needing slack > 2
  (the test is only sufficient), again a finding.

**4. Changed verifier tests.**
* 4a The diff of `tests/` between `57c18e6` and `ba3866f` changes no assertion and no tolerance
  (read; confirmed by a mechanical scan of the diff for changed `assert`, `tol`, `rtol`, `atol`,
  `approx`, `allclose` lines).
* 4b The Φ captured by `verify_estimation_ins.py::_phi_and_nonlinear` and
  `verify_estimation_recheck_ins.py::_phi_and_fd_jacobian` is **bit-identical** between the
  `57c18e6` tree (old tests, old package) and `ba3866f`. Pass: `np.array_equal` on every captured
  matrix.
* 4c *Lazy candidates.* `_declared` at `57c18e6` vs `ba3866f` on ≥ 2,000 matrices (PSD, slightly
  and strongly indefinite, zero rows, ties where `M` and the projections coincide, scalar and array
  `atol`, `atol = 0`, rejections). Pass: identical returned matrix (bitwise), flags, `min_eig`, and
  identical exception type and message on rejection. Ties cannot matter (first in order wins, not
  the smallest change); the only conceivable difference is an exception raised by a later
  candidate that the old eager code evaluated.

**5. Diagonal `Qc`/`R`.** `InsNoise` rejects NaN and negative densities, so `Qc = diag(σ²)` is
non-negative; an overflowing σ² = inf must surface as an exception. `GnssModel` does not validate σ:
NaN σ must be rejected by the strict rule in `PositionMeasurement` (`CovarianceError` at
`gnss_events`); a negative σ yields σ² > 0 and is accepted silently (PSD holds; the sign is
irrelevant to a Gaussian model, but it is inconsistent with `InsNoise`: nit). Same for
`altitude_events`/`heading_events`. Pass: every constructed `Qc`/`R` passes the strict rule
unchanged (no projection) or is rejected with an exception; none is indefinite.

**6. The six xfails.** The strict xfails collected at `57c18e6` and at `ba3866f` are the same six
node IDs (T3 ×2, the −1e-13 round-off test, T5, H2 ×2), and each still fails with its stated
cause (the assertion or exception it was written for). Pass: same set, same causes.

**Gate.** `bash scripts/check.sh` (full) passes; pytest = 669 + my new passing tests, 6 + my new
strict xfails.

### 15.2 Derivation of the cheap Fréchet bound (independent)

Definitions, as in `discretize._frechet_norm_bound`: `F̃ = FΔt`, `W̃ = WΔt`,
`A = MΔt = [[−F̃, W̃], [0, F̃ᵀ]]`; φ = `_norm2_upper(F̃)` = min(‖F̃‖_F, √(‖F̃‖₁‖F̃‖_∞)) and
ω = `_norm2_upper(W̃)`. Both are upper bounds on the spectral norms (‖X‖₂ ≤ ‖X‖_F and
‖X‖₂² ≤ ‖X‖₁‖X‖_∞). The norm of `L` is the operator norm induced by the Frobenius norm,
‖L‖ = sup_E ‖L(A, E)‖_F/‖E‖_F. This is the norm in which `expm_cond` defines κ, so
‖L‖ = κ‖e^A‖_F/‖A‖_F.

1. `L(A, E) = ∫₀¹ e^{A(1−s)} E e^{As} ds`. For `X_ε(t) = e^{(A+εE)t}`,
   `Ẋ_ε = (A + εE)X_ε`. Differentiating in ε at 0 gives `Ẏ = AY + E e^{At}`, `Y(0) = 0`, so
   `Y(1) = ∫₀¹ e^{A(1−s)} E e^{As} ds`.
2. `‖PEQ‖_F ≤ ‖P‖₂‖E‖_F‖Q‖₂`, hence `‖L‖ ≤ ∫₀¹ ‖e^{A(1−s)}‖₂ ‖e^{As}‖₂ ds`.
3. `e^{As} = [[e^{−F̃s}, X(s)], [0, e^{F̃ᵀs}]]`, where `X(s) = ∫₀ˢ e^{−F̃(s−r)} W̃ e^{F̃ᵀr} dr`
   (solve `Ẋ = −F̃X + W̃e^{F̃ᵀs}`, `X(0) = 0`).
   - `‖e^{±F̃s}‖₂ ≤ e^{‖F̃‖₂ s} ≤ e^{φs}`.
   - `‖X(s)‖₂ ≤ ∫₀ˢ e^{φ(s−r)} ω e^{φr} dr = sωe^{φs}`.
   - For a block upper-triangular matrix, `‖[[P, R], [0, Q]]‖₂ ≤ ‖diag(P, Q)‖₂ + ‖R‖₂ = max(‖P‖₂, ‖Q‖₂) + ‖R‖₂`.
   - Hence `‖e^{As}‖₂ ≤ e^{φs}(1 + sω)`.
4. `∫₀¹ e^{φ(1−s)}(1 + (1−s)ω) e^{φs}(1 + sω) ds = e^φ ∫₀¹ (1 + ω + ω²s(1−s)) ds = e^φ(1 + ω + ω²/6)`.

**The bound is correct.** It is attained for `F = cI`, `W = 0`: then `A = diag(−cI, cI)` and the
divided difference at the pair (c, c) is e^c.

### 15.3 Results

Fresh `.venv` (CPython 3.13.18, `uv sync --locked --all-extras --all-groups`). The machine was
shared with other workers (load average 10–25 on 18 cores). New tests:
`tests/verify_estimation_r3_{alpha,eskf,discretize,noise_cov}.py`. New scripts:
`validation/scripts/r3_alpha_reproduction.py` (+ `_results.json`, `_study_seeds.json`) and
`validation/scripts/r3_eskf_qd_timing.py` (+ `_results.json`).

| # | Check (pre-registered in §15.1) | Result | Verdict |
|---|---|---|---|
| 1a | No silent α default | Seven constructor paths without α raise `TypeError` naming the required-α policy and §1.4. `replace`, `copy`, `deepcopy` and pickle keep the caller's α, and `replace(alpha=None)` raises. An AST scan of 56 call sites in `python/`, `tests/`, `validation/`, `scripts/` and `data/` found none relying on a default (the only omissions are the two tests of the error). There is no service, MCP or CLI package on this branch: `aeroforge.estimation` is the only subpackage | **pass** |
| 1b | §1.4 tables = raw JSON | 520 numbers and ✗ marks checked at printed precision: 0 mismatches | **pass** |
| 1c | CI method | ANEES/n: normal CI over the N per-run time means (independent runs, not epochs). RMSE ratio: paired percentile bootstrap over runs (same indices for all α) | **pass** |
| 1d | Independent reproduction (own UKF, own seeds) | UNGM: all 20 comparisons within z ≤ 1.8; the divergent RMSE_T at α ≤ 1e-2 has ratio mine/published 1.000, best-ratio 1.44e5 and 1838. RB-S40: 16 of 20 within z ≤ 3. **The pre-registered criterion failed for RMSE_T at α ≤ 0.5** (z = 3.06–3.54; mine is 8 % lower). Diagnostic (added after the run): my filter on the study's own random streams reproduces those four values to ≤ 1.2e-6 relative. The published sample's standard error is 0.145–0.168, against my 0.046–0.061 (a heavier tail). With both sample SEs, z = 1.45–1.53, so the gap is Monte-Carlo sampling. Qualitative conclusions reproduced: on RB-S40 only α = 1 has ANEES/n in [0.9, 1.1] (mine 0.951; the others 2.80–5.24), its RMSE₁ ratio is 2.72; UNGM α ≤ 1e-2 diverge | **pass with a documented miss** (O1) |
| 1e | "No new random draws, reproduced exactly" | `_ratio_ci` uses no RNG and runs after the benchmark's only `rng.integers`. All 595 fields present at `57c18e6` are bit-identical at `ba3866f`. My re-run of `ukf_alpha_study3.py` at `ba3866f` (8 workers, 129 s) is **byte-identical** to the committed JSON | **pass** |
| 2a | Proven vs estimated `atol` | The labels are consistent (`estimate` / `is_rigorous` / `excludes`, docs, policy). But `van_loan_bounded`'s `atol_rigorous` is **violated** against exact rationals in 7 entries of 5 of 300 normal-range cases (seed 7; up to 77×). In a separate 3,000-case sample, `(|Φ||E₁₂|)ⱼᵢ/(|Φ||E₁₂|)ᵢⱼ` reaches 1.6e24: **R3-D1**. There is no underflow term in either bounded function, and `first_order_bounded([[0]], [[3η]], 0.5)` returns 2η against an exact 1.5η with `atol = 0` while `is_rigorous=True`: **R3-D2**. The total `atol` (with the estimate) covers every R3-D1 entry: error/total atol ≤ 7.2e-18 | **fail** (R3-D1, R3-D2) |
| 2b | Cheap Fréchet bound | Derived independently (§15.2): **correct**, in the Frobenius-induced operator norm. 131 cases against the exact Kronecker 2-norm, cross-checked with `expm_cond` (agreement 1e-6): random, nilpotent (superdiagonal up to 300), non-normal triangular, skew, ω up to 1e3, F = ±cI. Plus ESKF 30 × 30 at Δt = 0.01 and 1 s. Minimum bound/‖L‖ = 1 − 6.7e-15, at F = cI where the bound is attained exactly. φ > 700 raises (nilpotent superdiagonal 1e3). No counterexample | **pass** |
| 2c | Failure changes nothing | `propagate` with a poisoned `Q_d`: `CovarianceError` naming Q_d; state, P, t, history, rejections and `last_process_noise` unchanged. Delayed-measurement replay failing at its second step: state, P, t and the whole history unchanged, **but `last_process_noise` is overwritten** by a step of the aborted replay: **R3-D3**. A density of 1e160 raises with no state change: `CovarianceError` for a NumPy float, a bare `OverflowError` from `float**2` in `error_dynamics` for a Python float (pre-existing, N2) | **fail** (R3-D3, low) |
| 2d | 60/300 | Script's seed (1), my loop: exactly 60 strict rejections, all at Δt = 1 s, 0 declared rejections, max change/atol 1.4280e-11. Own seed (2026_3): 61, all at Δt = 1 s, 0 declared rejections, max 7.7e-12. My "order −1e-38" expectation was **not met**: the most negative variance is −9.2e-37 (seed 1) and −1.6e-36 (own seed). Only 29 of the 60 rejections are negative variances; 29 are correlations > 1 and 2 are negative correlation eigenvalues, all inside the bias block that is exactly zero in exact arithmetic. The docs' "variances ≈ −1.4e-38" is incomplete (N3) | **pass** (claim reproduced; N3) |
| 2e | Cost | Interleaved, min of 7, 200 tactical states at Δt = 0.01 s: bare Van Loan 0.026 ms, bounded + check 0.146 ms, **added 0.120 ms** (claimed 0.145); ESKF step **0.236 ms** (claimed 0.24). First order: added 0.104 ms, step 0.157 ms. Projection path (VRW-only, Δt = 1 s): added 0.200 ms | **pass** |
| 3a | Slack rule committed before its results? | `git log -S"smallest power of two" --all` and `-S required_slack_max` both first hit `ba3866f`. The rule and the results arrived in one commit, so the pre-registration claim is not evidenced: **R3-D5** | **fail** (R3-D5, low) |
| 3b | Is 2× enough for its own family? | The eig-1e-13 family, 10,000 matrices (seed 2026_33): 930 rejected at 1×, 9 at 1.25×, **1 at 2×** (required slack 4.38). That case is accepted at 1.5× but rejected at 2× and 4×. **The declared verdict is not monotone in atol**: `[[1, 1], [1, 1 − 1e-6]]` with `atol = [[1e-20]·, …, 1e-6]` is exactly within atol of the PSD `[[1, 1], [1, 1]]`, yet it is accepted at 1.25× and 4× and rejected at 1×, 1.5×, 2×, 10× and 1000×. The candidates depend on atol, so a "required slack" measured with candidates built from 1·atol does not imply acceptance at 2·atol: **R3-D4** | **fail** (R3-D4) |
| 3c | Wrongful acceptance | eig family with λ₃ ∈ {−1.2, −1.6, −1.9}e-13 and the atol of −1e-13: 600/600 certified exactly (vᵀMv + \|v\|ᵀatol\|v\| < 0) to be farther than atol from every PSD matrix. Rejected at 1×, **accepted at 2×** (600/600). This is the documented price of slack (module doc §1: "a slack of k accepts matrices up to k·atol from PSD") | finding F1 (documented) |
| 4a | Test diff | Only `.phi` capture, explicit `alpha=1e-3`, docstring words and the new tests. No assertion or tolerance changed | **pass** |
| 4b | Captured Φ | `_phi_and_nonlinear` (τ ∈ {1, 100, ∞}, Δt ∈ {0.02, 0.01}, ε ∈ {±0.01, ±0.5, ±1}) and `_phi_and_fd_jacobian` (Δt ∈ {0.04, 0.02, 0.01}): 90 arrays, old tests + old package vs new, **all bit-identical** | **pass** |
| 4c | Lazy candidates | Vendored 57c18e6 loop vs current on 2,400 matrices (1,743 accepted, 657 rejected) (PSD, indefinite, exact ties, zero rows, unit changes, atol scalar/array/0, asymmetric): identical matrix (bitwise), flags, min_eig, and identical exception and message on every rejection. Ties cannot matter (first in order wins) | **pass** |
| 5 | Diagonal Qc / R | `Qc` is exactly diagonal with entries ≥ 0 and passes the strict rule unchanged for normal, underflowing (σ = 1e-300) and large finite inputs. `InsNoise` rejects NaN, negative and inf. GNSS `R`: NaN σ and σ² = inf are rejected by the strict rule at `gnss_events`. A negative σ is squared and accepted silently (also `altitude_events`/`heading_events`): PSD holds, but it is inconsistent with `InsNoise` (N1) | **pass** (N1, N2) |
| 6 | The six xfails | The same six node IDs at `57c18e6` (613 passed, 6 xfailed in the estimation selection) and `ba3866f` (617 passed, 6 xfailed). The H2 reason lost the word "default", nothing else. With `--runxfail` each fails for its stated cause: H2 ANEES at k = 1 is 104.2 (α = 1e-3) and 5.81 (α = 1) against [3.537, 4.495]; T3 ×2: 200/200 strict rejections; −1e-13 test: strict `CovarianceError` (λ_min(C) = −2.3e-13); T5: paired-difference upper CI +0.696 ≥ 0 | **pass** |

**Observations** (not defects).
- **O1.** The 1d miss above: my pre-registered SE assumption (se_pub := se_mine) was wrong for a heavy-tailed metric.
- **O2.** On the study's streams my filter matches α ≤ 0.5 to ≤ 1.2e-6, but α = 1 only to 0.3–0.5 %, even at the first update.
  - Cause: the study passes no `z_mean_fn`, so the package averages raw bearings. At α = 1, n = 40 the sigma points lie ±6.3σ ≈ ±316 m around a target at 200 m, so some pass behind the sensor and their bearings straddle ±π.
  - My filter averages wrapped offsets from the central point.
  - The §1.4 conclusions are unchanged. Bearing measurements with wide spreads should pass a circular `z_mean_fn`.
- **O3.** The UNGM divergence at α ≤ 1e-2 is essentially data-independent: the same RMSE_T (1.12e6, 1.43e4) with different seeds.

### 15.4 Defects and nits of this re-check

| ID | Severity | Defect | Evidence | Suggested fix |
|---|---|---|---|---|
| R3-D1 | medium (unsupported "rigorous" claim; no effect on acceptance measured) | `van_loan_bounded.atol_rigorous` bounds the unsymmetrised `fl(Φ·E₁₂)`, but `Q_d = sym(·)`: the (i, j) error includes ½γ_n(\|Φ\|\|E₁₂\|)ⱼᵢ | `verify_estimation_r3_discretize.py::test_van_loan_atol_rigorous_bounds_the_symmetrised_qd` (strict xfail): 7 entries in 5 of 300 normal-range cases, up to 77× | Use `max(B, Bᵀ)` (B = \|Φ\|\|E₁₂\|) in `e_round`, as is already done for the estimate |
| R3-D2 | low | No underflow term in `first_order_bounded` (labelled rigorous) or in `van_loan_bounded.atol_rigorous` | `test_rigorous_terms_cover_gradual_underflow` (strict xfail): `first_order_bounded([[0]], [[3η]], 0.5)` gives 2η vs exact 1.5η with atol 0 | Add the η terms of `congruence_bound` (or state "excludes: gradual underflow") |
| R3-D3 | low | A failed delayed-measurement replay overwrites `last_process_noise` (contradicts "if anything raises … left exactly as they were") | `verify_estimation_r3_eskf.py::test_failed_replay_leaves_last_process_noise_unchanged` (strict xfail) | Set it only when a step is committed, or restore it in `update` on failure |
| R3-D4 | medium (basis of a published recommendation; failure mode is a spurious rejection, never a false acceptance) | The declared verdict is not monotone in atol, and 2× does not cover its own family (1/10,000 rejected at 2× and 4×, accepted at 1.5×). The "required slack" metric uses candidates built from 1·atol, which does not imply acceptance at k·atol | `verify_estimation_r3_noise_cov.py::test_recommended_two_times_slack_covers_its_own_family`, `::test_declared_verdict_is_monotone_in_atol` (strict xfails) | Either make acceptance monotone (for example, also try the candidates built from the unscaled atol when a slack is declared, or test candidates built at atol against k·atol), or document the non-monotonicity and replace the recommendation with a measured acceptance rate at 2× on ≥ 10⁴ cases |
| R3-D5 | low (evidence claim) | "The rule was fixed before the measurement" (round-2 addendum, doc §1, report §14.8, script docstring) is not evidenced: the rule and the results are in the same commit `ba3866f` | `::test_slack_rule_was_committed_before_its_results` (strict xfail) | Reword to "stated with the results in ba3866f", or pre-register in a separate commit before any re-measurement |
| N1 | nit | `GnssModel`, `altitude_events` and `heading_events` silently square a negative σ | `test_gnss_r_is_psd_or_rejected`, `test_scalar_aiding_variances_from_sigma` | Validate σ ≥ 0 as `InsNoise` does |
| N2 | nit, pre-existing | `InsNoise` accepts a finite Python-float density whose square overflows; `error_dynamics` then raises a bare `OverflowError` | `test_natural_qd_overflow_surfaces_without_state_change` | Reject σ with σ² = inf in `InsNoise.__post_init__` |
| N3 | nit | "van_loan returns variances like −1.4e-38" explains only 29 of the 60 rejections. The extreme is −9.2e-37; 29 are correlations > 1 and 2 are negative correlation eigenvalues in the zero bias block | §15.3 2d | Describe it as round-off in the exactly-zero bias block |

### 15.5 Recommended status

| Component | Recommended status |
|---|---|
| UKF: α required, no default | **numerically verified** for this property: no silent default on any path. The §1.4 evidence tables are transcribed exactly, two rows were reproduced independently, and the re-run is byte-identical |
| `_frechet_norm_bound` | **numerically verified**: correct by an independent derivation, no counterexample in 131 adversarial cases |
| `van_loan_bounded` | **implemented**. Its `atol_rigorous` is not rigorous until R3-D1 (and R3-D2) are fixed; the estimate is correctly labelled |
| `first_order_bounded` | **implemented**: rigorous for normal-range rounding, not under gradual underflow (R3-D2) |
| ESKF `Q_d` declared path | **implemented**. The 60/300 claim is reproduced; a failed check leaves state, P and history unchanged (R3-D3 is a diagnostic attribute only); the cost is confirmed |
| declared-error check and slack recommendation | **implemented**: sufficient, not necessary, and **not monotone in atol** (R3-D4). The 2× recommendation is not a guarantee |
| changed verifier tests, lazy candidate loop | verified unchanged in effect (bit-identical Φ; identical results on 2,400 matrices) |

### 15.6 Merge recommendation for PR #21

PR #21 is independent of the merge chain. **Merge after small fixes**, without re-running the α
study:
- **R3-D1:** symmetrise the rounding bound (one line).
- **R3-D4:** either fix the monotonicity, or correct the policy text, the module doc and the docstrings so
  that they no longer present 2× as sufficient by construction.
- **R3-D5:** reword the pre-registration claim.

R3-D2 and R3-D3 can be fixed in the same pass, or recorded as known limitations.

None of the defects causes a false acceptance of an indefinite `Q_d`/`R` or a wrong filter
output in any measured case. Two pre-registered expectations missed (1d sampling, 2d magnitude);
both are explained above and neither is a defect.

**Gate** (`bash scripts/check.sh`, full, on this tree before commit): all checks passed. pytest:
**837 passed, 12 xfailed**, which is 669 + 168 new passing tests, and 6 + 6 new strict xfails
(R3-D1, R3-D2, R3-D3, R3-D4 ×2, R3-D5). After the gate, only this paragraph was added.

## 16. Implementer resolution of §15 (round 3)

The verifier's branch `verify/estimation-r3` (`6dcf2d4`) was merged unchanged into
`feat/estimation`. It brought the tests `tests/verify_estimation_r3_*.py` and §15. Each strict
xfail that a fix makes pass lost only its marker. Four verifier tests asserted the old
behaviour; they were adapted as described in §16.3.

### 16.1 Defect → fix → test

| ID | Fix | Test(s) (all pass unless stated) |
|---|---|---|
| R3-D1 | `van_loan_bounded`'s rigorous term now bounds the symmetrised `Q̂_d`: `e_round = 2(γ_n·max(B, Bᵀ) + u\|Q̂_d\|) + 2(n+2)η`, `B = fl(\|Φ̂\|\|Ê₁₂\|)`. The proof is in the docstring | `verify_estimation_r3_discretize.py::test_van_loan_atol_rigorous_bounds_the_symmetrised_qd` (xfail removed); `test_estimation_noise_cov_declared.py::test_van_loan_atol_rigorous_covers_the_symmetrised_qd_on_the_verifiers_cases` (same seed and 300 cases, in exact rationals; asserts that ≥ 5 cases exercise the lopsided `B`) |
| R3-D2 | An underflow term in both rigorous bounds, with `η = 2⁻¹⁰⁷⁴` (`UNDERFLOW_UNIT`, exported). Model: `fl(x op y) = (x op y)(1+δ) + ε`, `\|ε\| ≤ η/2`, and subnormal sums exact. `first_order_bounded`: `(1 + 4γ₃)Δt·e_W + 2u\|Q_d\| + 4η`. `_noise_input` adds `2η` for a non-symmetric `Qc` | `verify_estimation_r3_discretize.py::test_rigorous_terms_cover_gradual_underflow` (xfail removed; covers `first_order_bounded([[0]], [[3η]], 0.5)`); `test_estimation_noise_cov_declared.py::test_rigorous_bounds_hold_with_gradual_underflow` (subnormal fuzz in exact rationals, > 100 subnormal cases) |
| R3-D3 | The ESKF step is split into a pure `_step` returning `(state, P, record)`. `propagate` and the delayed-measurement replay commit `last_process_noise` only together with state, P and history, so a failed replay leaves all four unchanged | `verify_estimation_r3_eskf.py::test_failed_replay_leaves_last_process_noise_unchanged` (xfail removed) |
| R3-D4 | The declared verdict was redesigned (§16.2): rejection only on an exact certificate of infeasibility, with test vectors from `M` alone. It is complete and monotone in `atol`. Candidates only choose the returned matrix (`decision` = `within_atol` or `not_excluded`). The slack recommendation is withdrawn | `verify_estimation_r3_noise_cov.py::test_recommended_two_times_slack_covers_its_own_family`, `::test_declared_verdict_is_monotone_in_atol` (xfails removed); `test_estimation_noise_cov_declared.py::test_declared_verdict_is_complete_and_monotone`, `::test_not_excluded_acceptance_is_flagged` |
| R3-D5 | The claim is corrected in the round-3 addendum, the module doc, §14.8 (inline note) and the script docstring. They now state what happened (§16.2) | `verify_estimation_r3_noise_cov.py::test_slack_rule_was_committed_before_its_results` **stays a strict xfail**: it tests git history, which a fix cannot change |
| N1 | `GnssModel`, `altitude_events` and `heading_events` raise `ValueError` for a negative σ | `verify_estimation_r3_noise_cov.py::test_gnss_r_is_psd_or_rejected`, `::test_scalar_aiding_variances_from_sigma` (adapted, §16.3) |
| N2 | `InsNoise` raises `ValueError` when a density's square overflows (Python float or NumPy scalar) | `verify_estimation_r3_eskf.py::test_natural_qd_overflow_surfaces_without_state_change` (adapted, §16.3) |
| N3 | The explanation now covers all 60 rejections: round-off in the exactly-zero bias block. The breakdown is 29 negative variances (down to −9.2e-37), 29 correlations > 1 and 2 negative correlation eigenvalues. `eskf_qd_declared.py` now reports this breakdown | `validation/scripts/eskf_qd_declared_results.json` (`strict_rejected_by_cause`) |

### 16.2 The redesigned declared verdict (R3-D4) and the R3-D5 correction

**Assertion.** `atol = e` asserts that some symmetric PSD `P` has `|M − P| ≤ e` entrywise.

**Certificates.** `M` is rejected iff one of these certificates proves the assertion false:
* *Asymmetry:* `|Mᵢⱼ − Mⱼᵢ| > eᵢⱼ + eⱼᵢ`. `P` is symmetric, so the pair cannot be met.
* *Quadratic form:* a vector `v` with `vᵀMv + |v|ᵀe|v| < 0`. For PSD `P`,
  `vᵀMv = vᵀPv + vᵀ(M − P)v ≥ −|v|ᵀe|v|`.

**Evaluation.** Both certificates are screened in floating point.
* The asymmetry screen uses `(1 ± 2u)` margins.
* The quadratic screen uses a margin of `2(γ_{2n+1}(t + r) + (n² + 2n)η)`.
* A case that the screen cannot decide is evaluated exactly in `fractions.Fraction`.

A rejection is therefore a proof. Its message names the certificate.

**Test vectors.** The vectors depend on `M` only:
* `eᵢ` for each negative diagonal entry;
* the eigenvectors with negative eigenvalues of the correlation form, mapped back by `D⁻¹`;
* those of `S` itself, when a component with `Sᵢᵢ ≤ 0` has a non-zero row.

**Properties.**
* **Monotone.** The certificate conditions weaken as `e` grows. So acceptance at `e` implies
  acceptance at every `e′ ≥ e`.
* **Complete.** A certificate is a proof of infeasibility. So every `M` within `e` of PSD is
  accepted. This includes, for a scalar `e`, every `M` at Frobenius or spectral distance ≤ `e`
  from the cone, since each entry of the difference is then ≤ `e`.
* **Not exact.** An infeasible `M` that no test vector certifies is accepted, flagged
  `decision = "not_excluded"`. Exact entrywise feasibility is a semidefinite programme.

**Returned matrix.** The returned matrix is the first candidate within `e`
(`decision = "within_atol"`). If no candidate is within `e`, it is the strict-passing candidate
with the smallest ratio (`decision = "not_excluded"`, `max_change_ratio > 1`).

The old rule is kept as `_linalg._declared` only so that the verifier's lazy-loop comparison
still runs.

**Measurements** (`validation/scripts/noise_cov_candidates.py`, regenerated JSON).

| family | cases | round-2 rule accepts | round-3 at 1×: within / not_excluded / rejected | monotone over 1–4× |
|---|---|---|---|---|
| t3-0, t3-1e-6, t3-1e-3 | 200 each | 200 each | 200 / 0 / 0 each | yes |
| general | 300 | 300 | 300 / 0 / 0 | yes |
| user | 200 | 200 | 200 / 0 / 0 | yes |
| eskf-qd | 300 | 300 | 300 / 0 / 0 | yes |
| eig-1e-13 | 100 | 88 | 88 / 12 / 0 | yes |
| eig-1e-13-10k (new; the verifier's 10⁴ family) | 10,000 | 9,070 | 9,070 / 930 / 0 | yes |

Every one of the 11,500 matrices constructed within `atol` is accepted at 1×.

The new `eig-beyond` families (λ = −1.2, −1.6 and −1.9e-13, outside an `atol` sized for
−1e-13) are certified infeasible in 600/600 cases, independently, by the script's exact check.
* The verdict rejects all 600 at 1×.
* At 2×, it rejects none of them. This is correct: a 2× declaration covers them.

**Slack.** The slack recommendation is not needed and is withdrawn. A caller who inflates `atol`
by k accepts matrices up to k·`atol` from PSD.

**Cost.** `eskf_qd_declared.py` now times the round-2 and round-3 rules interleaved, as the min
of 9 repetitions.
* The host load average was about 68 during the run, so the absolute times are inflated. The
  ratio is the meaningful figure.
* The round-3 rule costs **1.80×** the round-2 rule on Van Loan `Q_d` (0.082 → 0.147 ms under
  load) and 1.85× on first-order `Q_d`.
* That is roughly +0.06 ms per ESKF step under that load.
* Acceptance is unchanged: 60/300 strict rejections, 0 declared rejections, and a largest
  change/atol of 1.43e-11.

**R3-D5, what actually happened.** The selection rule ("smallest power of two ≥ the largest
required slack") was written into `noise_cov_candidates.py` before the script was first run in
the round-2 session. But it was committed together with its results, in `ba3866f`, so git does
not show the order and the claim of pre-registration is unsupported. The wording is corrected
everywhere it appeared. Since the recommendation is withdrawn, no result depends on that rule.

### 16.3 Verifier tests adapted (assertions of the old behaviour)

Each change is documented in the test's docstring.

* `verify_estimation_r3_discretize.py::test_van_loan_total_atol_still_covers_those_cases`
  asserted that the R3-D1 defect was still exercised. Now that the defect is fixed, it asserts
  that no violation remains (`viol == []`).
* `verify_estimation_r3_eskf.py::test_natural_qd_overflow_surfaces_without_state_change` (N2)
  expected `error_dynamics` to raise. It now expects `InsNoise(…)` to raise `ValueError`
  ("overflows when squared"), for both a Python float and `np.float64`. A `replace` on
  `filter.noise` must also leave the state unchanged.
* `verify_estimation_r3_noise_cov.py::test_gnss_r_is_psd_or_rejected` and
  `::test_scalar_aiding_variances_from_sigma` (N1) asserted silent squaring of a negative σ.
  They now expect `ValueError` ("must be >= 0").

No tolerance was changed.

**Non-vacuity guess that missed.** In `test_declared_verdict_is_complete_and_monotone`, I wrote
`within_atol > 1000` (of 1,500 exactly feasible integer matrices) before running it. The
measured split was 654 within_atol and 846 not_excluded. The threshold was changed to require
both counts > 300, and the miss is recorded in a test comment. The test's actual property
(none rejected) did not change.

### 16.4 Status after round 3

| Component | Status claimed |
|---|---|
| UKF: α required, no default | **numerically verified** (§15.5, unchanged) |
| `_frechet_norm_bound` | **numerically verified** (§15.5, unchanged) |
| `van_loan_bounded` | **implemented**. Its `atol_rigorous` is now rigorous for the symmetrised product, including gradual underflow; this is checked in exact rationals on the verifier's cases. The expm term remains an estimate, labelled so. Awaiting independent re-check |
| `first_order_bounded` | **implemented**: rigorous including gradual underflow (O(Δt²) truncation excluded). Awaiting independent re-check |
| ESKF `Q_d` declared path | **implemented**. A failed check or replay leaves state, P, history and `last_process_noise` unchanged |
| declared-error check | **implemented**: complete and monotone in `atol`, rejections exact; not exact (an uncertified infeasible `M` is accepted, flagged `not_excluded`). No slack recommendation. Awaiting independent re-check |
| changed verifier tests, lazy candidate loop | adapted as in §16.3; `_declared` kept unchanged for the comparison |

Nothing is claimed above "implemented" until an independent re-check.

The R3-D5 strict xfail remains by design. So do the earlier by-design strict xfails: T3 ×2, the
−1e-13 test, T5, and H2 ×2.

**Gate** (`bash scripts/check.sh`, full, on this tree before commit): all checks passed. pytest:
**846 passed, 7 xfailed**.
* 846 = 837 + 5 former strict xfails now passing (R3-D1, R3-D2, R3-D3, R3-D4 ×2) + 4 new tests.
* 7 = the 6 by-design strict xfails + R3-D5.

After the gate, only this paragraph was added.

## 17. Round-4 re-check (independent re-check 4 of `4087c60`)

Scope: the round-3 fixes in `4087c60` (R3-D1 … R3-D5, N1 … N3, the redesigned declared verdict,
the four adapted verifier tests). Worktree `.worktrees/recheck-est4`, branch
`verify/estimation-r4`, from `feat/estimation` at `4087c60`. Fresh `.venv` built in this worktree
(`uv sync --all-extras --all-groups`). The implementation is not changed. New tests:
`tests/verify_estimation_r4_*.py`. Every defect gets a strict xfail naming its ID (`R4-Dk`).

### 17.1 Expectations and tolerances (written and committed before any check was run)

Before writing this I only **read** code, docs, the PR description and git history; nothing was
executed. Oracles: exact rationals (`fractions.Fraction`) of the computed floating-point blocks
for every "rigorous" claim, and `mpmath` (≥ 50 digits) where an exact value of a transcendental
quantity (expm, eigenvalues) is needed.

**1. R3-D1, `van_loan_bounded.atol_rigorous` bounds `|Q̂_d − sym(Φ̂Ê₁₂)|`.**
* 1a *Proof, line by line.* Expected: correct in the stated model (every scalar operation of the
  BLAS product, including an FMA, correctly rounded; any summation order). The budget is
  `γ_n max(B*, B*ᵀ) + u|Q̂|(1 + 2u) + (0.51n + 1)η` against the returned
  `2(γ_n max(B, Bᵀ) + u|Q̂|) + 2(n + 2)η`, with the computed `B` and the rounding of evaluating
  `e_round` itself. I expect no gap.
* 1b *Adversarial fuzz against exact rationals.* Families: ill-conditioned `Φ` (`F` with
  eigenvalues spread over 10⁶), stiff (`‖FΔt‖` up to ≈ 600), near-singular / nilpotent `F`,
  lopsided `B` (`Bⱼᵢ/Bᵢⱼ` up to 10²⁰), huge dynamic range (diagonal similarity `D F D⁻¹` and `G`
  rows scaled by 2^±400), subnormal and near-underflow `W`, `n` from 1 to 15, with and without
  `G`, symmetric and asymmetric `Qc`. Pass: **0** entries with
  `|Q̂_d − sym(Φ̂Ê₁₂)| > atol_rigorous` (exact) in ≥ 3,000 cases. A single violation is a defect.
* 1c *Total atol vs a high-precision reference (observation, not a pass criterion).* `mpmath`
  `expm` at 60 digits of `MΔt` (from the exact float inputs) gives the true `Q_d`; I report how
  often `|Q̂_d − Q_d| > atol` (the expm part is a labelled estimate, so a miss is a finding about
  the estimate, not a defect). Expected: 0 misses on normal-range, moderately conditioned cases.

**2. R3-D2, underflow terms.**
* 2a *Model.* `fl(x op y) = (x op y)(1 + δ) + ε`, `|δ| ≤ u`, `|ε| ≤ η/2`, `δ·ε = 0`; a sum or
  difference with a subnormal exact value is exact. I derive it from round-to-nearest on the
  binary64 grid (spacing `η` below `2⁻¹⁰²²`). Expected: correct.
* 2b *Is the η budget enough in every operation sequence that runs?* First order without `G`:
  `sym(Qc)` (sum + halving, only if asymmetric), `W·Δt`, then the bound's own operations.
  First order with `G`: `congruence` (its own η term) then the same. Van Loan: `n` products per
  entry of `Ĉ`, sum, halving. Expected: `4η` and `2(n + 2)η` are sufficient; fuzz with subnormal
  and boundary (≈ 2⁻¹⁰²²) `Qc`, `Δt` ∈ {1/3, 0.3, 0.01, 2⁻ᵏ, 3, 1e5}, asymmetric `Qc`, with `G`:
  **0** exact violations.
* 2c *Prediction (defect if confirmed).* `first_order_bounded` (and `first_order`) do not
  validate `Δt`: with `Δt < 0` the returned "rigorous" `atol` is negative, with `Δt = NaN` it
  is NaN, and no error is raised (`van_loan_bounded` validates `Δt`). The ESKF never reaches
  this (`propagate` validates `Δt`), so low severity.

**3. R3-D3, transactional steps.** Failures injected (monkeypatch, raising on the k-th call) at
every stage: `error_dynamics`, the discretisation, `check_noise_covariance`, `strapdown_step`,
the Joseph update / Kalman gain of the new measurement, the re-application of measurements
already stored at the replay epoch, the re-application of later measurements, and the replay
`_step` at every position `k = 1 … K`. Paths: `propagate`, `update` now, `update` delayed.
Snapshot: `state` (all arrays), `P`, `t`, every epoch (`t`, prior, `p_prior`, IMU record,
measurement list), `rejections`, `dropped_measurements`, `last_process_noise` (identity).
Pass: **0** differences in every case, the injected exception propagates unchanged.

**4. R3-D4, the declared verdict.**
* 4a *Soundness (no false rejection, ever).* Exactly feasible families, where `P` is exactly
  PSD (integer or dyadic Gram matrices) and `|M − P| ≤ atol` exactly:
  (i) random; (ii) **boundary-tight and adversarial to the test vectors:** `P` singular with a
  rational null vector `z` and `M = P − atol ∘ sign(z zᵀ)`, so that
  `zᵀMz + |z|ᵀatol|z| = 0` exactly and the computed eigenvector of `M` is a near-certificate
  (this forces the exact `Fraction` path); (iii) huge dynamic range (`D P D`, `D` up to 2^±300);
  (iv) subnormal scale; (v) near-overflow scale. Pass in normal range (i)–(iii): **0** false
  rejections in ≥ 20,000 matrices, and the exact path is exercised (counted by instrumenting).
  **Predicted defects** (edge of range): an uncertified `CovarianceError` raised before the
  certificate stage (overflow of `Dₐ⁻¹ S Dₐ⁻¹` in `_candidate_search`, e.g.
  `M = [[1e-200, 1e200], [1e200, 1e-200]]`, `atol` off-diagonal `1e200`, which is exactly within
  atol of `diag(1e-200)`), and the "no PSD candidate could be formed" rejection for a subnormal
  feasible matrix whose Gram candidates all fail the strict rule (e.g. `[[4η, 4η], [4η, 3η]]`,
  `atol = η`). Either contradicts "rejected only with an exact certificate" / "complete".
* 4b *Monotone.* Random and adversarial matrices, atol scaled by k ∈ {0.5, 1, 1.01, 1.5, 2, 4,
  10, 1e3} and by random entrywise increases. Pass: **0** accepted→rejected transitions in normal
  range. **Predicted defect:** non-monotone at the overflow edge (`|Sᵢᵢ| + atolᵢᵢ` overflows only
  for the larger atol, e.g. `M = diag(1e308, 1)` accepted at `atol = 1`, rejected at
  `atol = 1.7e308`).
* 4c *Slip-through.* Exactly infeasible matrices, each certified by my own independent check
  (a rational `v` or a rational PSD `Z` found by optimisation, verified exactly:
  `⟨M, Z⟩ + ⟨atol, |Z|⟩ < 0`). Families with a scalar and an entrywise atol, distance just
  above atol (1.01–1.5×), and far (> n×). Measure the fraction accepted as `not_excluded`.
  Expected: 0 % far outside (provable: for `|λ_min| > n·a` the min-eigenvector certifies) and a
  substantial fraction (> 10 %) just outside; every slip is flagged `not_excluded` with
  `max_change_ratio > 1` (pass: 0 slips labelled `within_atol`). Documentation must say that
  `not_excluded` covers both feasible-but-unproven and infeasible-but-uncertified matrices.
* 4d *Nearest-PSD comparison.* `λ_min(sym M)` at 60 digits (`mpmath.eigsy`). For scalar atol
  `a`: spectral distance `≤ a` ⇒ must be accepted (completeness check, 0 failures); `|λ_min| > n·a`
  ⇒ must be rejected (0 failures).
* 4e *`within_atol` exactness (observation).* The label is decided in floating point
  (`fl|cand − M| ≤ atol`), and the candidate is PSD only up to one product's rounding. I count,
  in exact arithmetic, how often a `within_atol` candidate is not exactly PSD or not exactly
  within atol. Expected: occasionally (documented as "PSD up to rounding"), never by more than
  a few ulps.
* 4f *Cheap exact decision for small n?* My prior judgement, to be tested: exact LDLᵀ / Sturm on
  the clipped matrix decides whether *that* matrix is PSD and within atol (a one-sided proof of
  feasibility), but not infeasibility, because the Frobenius-nearest PSD matrix need not lie in
  the entrywise box when another PSD matrix does (an SDP). I will count exactly-feasible matrices
  whose clipped matrix is outside atol, and time an exact `Fraction` LDLᵀ at n = 15.

**5. R3-D5 disposition (decided now).** Retarget. A strict xfail exists to flip when its defect
is fixed; this one tests git history and can never flip, so it would report an open defect in
every future gate although the defect (an unsupported claim) was fixed by correcting the
wording. I replace it by two passing tests: (a) the historical fact the correction relies on
(the rule and its results first appear in the same commit `ba3866f`) and (b) every tracked text
that mentions the slack rule's provenance either does not claim pre-registration or carries the
correction. Expected: (b) passes, with the round-2 addendum in the then-tracked decision log keeping
its original sentence followed by the round-3 correction (acceptable for an append-only log).

**6. N1–N3 and the four adapted tests.**
* N1: negative σ raises `ValueError` for GNSS position and velocity, altitude and heading; NaN
  still raises; `−0.0` is accepted with variance 0. I also grep for other σ-squaring sites.
* N2: `InsNoise` rejects exactly the densities with `σ² = inf` (boundary at `√max`, Python and
  NumPy floats); a finite but huge `Qc` with a long `Δt` still raises at `propagate` with no state
  change.
* N3: the JSON's `strict_rejected_by_cause` sums to 60 (29/29/2) and my own loop reproduces it.
* Adapted tests: no tolerance weakened; each change follows the fix. Expected observation: the
  N2 adaptation removed the only check that `propagate` surfaces an overflowing `Qc` without a
  state change (covered again by my test above).
* Mutation check (mutants applied in a scratch copy, never committed): (a) `B` instead of
  `max(B, Bᵀ)`; (b) no η term in `van_loan_bounded`; (c) no `4η` in `first_order_bounded`;
  (d) `last_process_noise` set inside the replay loop; (e) N1 check removed; (f) N2 check
  removed; (g) exact certificate `≤ 0` instead of `< 0`; (h) screen without the exact fallback
  (reject when `f < 0`). Pass: every mutant killed by the round-3 tests or mine. Predicted:
  (b) and (g) survive the implementer's tests and are killed by mine.

**7. Cost.** Interleaved A/B, min of 9 repetitions per round, 4+ rounds, ratios only (host
loaded): round-3 decision (`_declared_decide`) vs round-2 (`_declared`) on ESKF `Q_d`, and a
full ESKF step with each rule. Expected: decision ratio 1.5–2.5× (claimed 1.80×), added
0.03–0.15 ms per step (claimed ≈ 0.06 ms).

**Gate.** `bash scripts/check.sh` (full) passes; pytest = 846 + my new passing tests;
xfails = 6 by-design + my new strict xfails (R3-D5's xfail is retargeted, item 5).

### 17.2 Proof review (items 1a, 2a)

**`van_loan_bounded`, `e_round` (R3-D1).** Each step of the docstring proof checks out.
* *Model.* Round to nearest on the binary64 grid; below 2⁻¹⁰²² the grid spacing is η = 2⁻¹⁰⁷⁴.
  A result in the normal range therefore has relative error ≤ u, and a subnormal result has
  absolute error ≤ η/2. A sum or difference of two floats is a multiple of η, so a subnormal
  exact sum is representable and exact. An FMA rounds once, with the same two cases. This is
  the stated model (`δ·ε = 0`); it is derived here from the grid alone, with no textbook.
* *(1) Inner product of length n, any order, with or without FMA.* The k-th product (or FMA)
  adds `ε_k` (|ε_k| ≤ η/2). The later relative roundings multiply it by at most `(1 + u)ⁿ ≤ 1 + γ_n`.
  So the absolute part is ≤ `n(1 + γ_n)η/2 ≤ 0.51nη`, and the relative part is the usual
  `γ_n Σ|xₖyₖ|`. Correct.
* *(2) Symmetrisation.* `Q̂ = fl(0.5·fl(Ĉᵢⱼ + Ĉⱼᵢ))`.
  - The sum carries one relative rounding (exact if subnormal). The halving is exact unless its
    result is subnormal (then ≤ η/2).
  - So `|Q̂ − (Ĉᵢⱼ + Ĉⱼᵢ)/2| ≤ u(|Q̂| + η/2)(1 + 2u) + η/2`.
  - Averaging the two inner-product bounds gives `½γ_n(B*ᵢⱼ + B*ⱼᵢ) + 0.51nη ≤ γ_n max(B*, B*ᵀ)ᵢⱼ + 0.51nη`.
  - The total is within the stated `(0.51n + 1)η`. Correct. The transposed term is the reason
    for `max(B, Bᵀ)`.
* *(3) Evaluating the bound.* `B = fl(|Φ̂||Ê₁₂|)` has non-negative terms, so
  `B* ≤ (B + 0.51nη)/(1 − γ_n)`.
  - In the normal range, each of the ≤ 5 operations of `e_round` loses at most a factor
    `(1 − u)`. A scaling by u is exact unless it underflows, and then loses ≤ η/2. Correct
    rounding of a positive normal sum gives `fl(x) ≥ x(1 − u)`.
  - The factor 2 on the relative terms therefore covers `(1 + 2γ_n)` and `(1 + 2u)`.
    `2(n + 2)η − 2·η/2 ≥ (0.51n + 1)η + 0.51nγ_nη` covers the absolute terms.
  - The docstring's "absorption" argument is not needed: `fl(d + K) ≥ (d + K)(1 − u)` already
    covers it. It is harmless.
* *Scope.* Overflow is not covered. An overflowing product gives a non-finite `Q̂_d`, which
  `check_noise_covariance` rejects. The bound is relative to the computed blocks `Φ̂`, `Ê₁₂`,
  as stated.
* **Verdict: correct.** `2(n + 2)η` is sufficient for the operations that actually run.

**`first_order_bounded` (R3-D2).** `Q̂ = fl(Ŵ Δt)` gives
`|Q̂ − W*Δt| ≤ Δt·e_W + u(|Q̂| + η/2)(1 + 2u) + η/2`.
* The returned `((1 + 4γ₃)Δt)e_W + 2u|Q̂| + 4η` is evaluated left to right in 5 operations.
  It loses at most `(1 − u)⁴` relatively and `3·η/2` absolutely, so it dominates the bound with
  ≥ 2.5η to spare.
* `e_W = 0` for an exactly symmetric `Qc` is right: `½(a + a) = a` exactly, including for
  subnormals, because `2a` is a multiple of 2η. For an asymmetric `Qc`, `2(u|W| + η)` covers
  one rounded sum and one halving. With `G`, `congruence_bound` was verified in earlier rounds.
* **Verdict: correct for finite `Δt > 0`.** `4η` is sufficient. `Δt` itself is not validated
  (R4-D3).

### 17.3 Results

* Environment: fresh `.venv` (`uv sync --all-extras --all-groups`; NumPy linked to Apple
  Accelerate). Host load average 27–122 during the run.
* New tests: `tests/verify_estimation_r4_{discretize,eskf,noise_cov}.py`.
* New scripts (JSON results committed next to them):
  - `validation/scripts/r4_declared_verdict.py`;
  - `r4_vanloan_total_mp.py`, run with an ephemeral `uv run --with mpmath`; mpmath is not a
    project dependency;
  - `r4_cost.py`.
* Oracles: exact integer arithmetic (every float is an integer multiple of η), exact rational
  LDLᵀ, and 60-digit `mpmath.expm`.

| # | Check (pre-registered in §17.1) | Result | Verdict |
|---|---|---|---|
| 1a | `e_round` proof, line by line | Correct (§17.2) | **pass** |
| 1b | `atol_rigorous` vs exact `sym(Φ̂Ê₁₂)`, adversarial families | **0 violations** in 1,323 cases (seed 2026_4; 2,629 of 3,000 in a longer run). Families: ill-conditioned, stiff, nilpotent, lopsided, entries spanning 2^±800, `G` rows 2^±300, subnormal / near-underflow / asymmetric `Qc`, n = 1…15. 546 cases have `Bⱼᵢ > 3Bᵢⱼ`; 258 have a subnormal `Q̂_d` entry. Also 0 in 60 ESKF 15-state Jacobians (Δt up to 1 s, zero and non-zero bias densities). Skipped: 177 cases where `van_loan_bounded` itself refuses (`‖FΔt‖ > 700` or the estimate overflows). Harness corrections after the first run: the dynamic-range family first scaled a full `F` and overflowed `expm` (160 s for one case); the ill-conditioned family now caps `‖FΔt‖_F ≤ 500` | **pass** |
| 1c | Total `atol` vs 60-digit `mpmath` truth (observation) | 150 cases (random and ESKF): `|Q̂_d − Q_d| ≤ atol` in **150/150**, max error/atol = 0.40. `atol_rigorous` alone is exceeded in 36/150. That is expected: the expm error is only in the labelled estimate | observation |
| 2a | Underflow model | Derived from the binary64 grid (§17.2): correct | **pass** |
| 2b | 4η and 2(n+2)η enough | First order: 0 exact violations over 7 values of Δt (1/3, 0.3, 0.01, 2⁻⁷, 3, 1e5, 0.5) × 120 cases. Cases cover subnormal, 2⁻¹⁰²⁰-scale, asymmetric-by-one-ulp and tiny `Qc`, with and without `G`. Also the round-3 example and sums landing on 2⁻¹⁰²². Van Loan: see 1b (258 subnormal cases) | **pass** |
| 2c | `Δt` validation (predicted defect) | `first_order_bounded` accepts Δt < 0, NaN and inf. With an asymmetric `Qc` or a `G`, Δt = −1 returns a **negative** "rigorous" `atol` (e.g. −9.5e-16). Δt = NaN returns NaN. `is_rigorous` is True in both cases. With a symmetric `Qc` and no `G`, the `atol` stays positive (my prediction was too broad there). The ESKF is not affected: `propagate` validates Δt | **fail** (R4-D3, low, pre-existing since `455d797`) |
| 3 | Transactional steps | 146 injected failures over 56 (path, stage, discretisation) combinations, every k-th call. Stages: `error_dynamics`, `_disc`, `check_noise_covariance`, `strapdown_step`, `kalman_gain`, `joseph_update`, `linearize` of stored and new measurements. Paths: `propagate`, update now, delayed update at epochs 1 and 2 (5 replay steps, 4 stored measurements re-applied). **0 differences** in state, P, t, all epochs (prior, P, IMU, measurement ids), rejections, dropped count or `last_process_noise` (identity). The injected exception propagates every time. Positive control: a successful replay does replace `last_process_noise`. (Harness arithmetic: 5 replay steps, not 6.) Mutant (d), which sets it inside the loop, is killed | **pass** |
| 4a | Soundness: no false rejection | Normal range: **0 of 20,000** exactly feasible matrices rejected (random and boundary-tight, n ≤ 7, scalings up to 2^±300). The null-vector family puts `zᵀMz + |z|ᵀatol|z| = 0` exactly and sent 1,721 matrices to the exact `Fraction` path. The vector `z` itself is never a certificate (200/200). **Edges (predicted):** (a) `[[1e-200, 1e200], [1e200, 1e-200]]` with off-diagonal `atol` 1e200 is exactly within atol of `diag(1e-200)`. It is rejected by `_candidate_search` before any certificate, with the message "not positive semi-definite: a scaled entry … overflows". (b) The same integer families scaled into the subnormal range: **257 of 1,500** are rejected by the uncertified path "no PSD candidate could be formed (overflow)". Nothing overflows there: the Gram candidates underflow. No certificate ever fired on a feasible matrix (1,500/1,500). My specific subnormal example `[[4η,4η],[4η,3η]]` was in fact accepted | **pass** in normal range; **fail** at the edges (R4-D1) |
| 4b | Monotone | 600 indefinite matrices (30 % asymmetric) × 8 scalar factors, plus 6 random entrywise increases each: **0** accepted→rejected transitions; 404 matrices change verdict. **Edge (predicted):** `diag(1e308, 1)` is accepted at `atol = 1` and rejected at `atol = 1.7e308` ("|variance| + atol overflows"). That is non-monotone, and it rejects a PSD matrix without a certificate | **pass** in normal range; **fail** at the edge (R4-D2) |
| 4c | Slip-through | 800 matrices (n = 2–5, scalar and entrywise `atol`, λ_min = −c·mean(atol) with c ∈ [0.8, 1.5n], variances scaled 2^±6). Each was classified exactly by my own certificates: a Gram `GGᵀ` within atol, or `Z = VVᵀ` with `⟨M,Z⟩ + ⟨atol,|Z|⟩ < 0`. **Certified feasible: 98, of which 0 were rejected** (86 within_atol, 12 not_excluded). **Certified infeasible: 587, of which 528 were rejected and 59 (10.1 %) slipped through as `not_excluded`** (scalar 24/274, entrywise 35/313; up to c = 5.7). All 59 slips are labelled `not_excluded` with ratio > 1; none was labelled `within_atol`. Undecided by my searches: 115. The 22 of those that the library rejects are infeasible by the library's own valid certificate. In the exact spectral test (4d), the slip includes 8 matrices **more than n·atol** from PSD (R4-D4) | **pass** (flagged); R4-D4 |
| 4d | Exact nearest-PSD thresholds (scalar atol, exact LDLᵀ of `S + aI`, `S + naI`) | Spectral distance ≤ a: all accepted (pass). λ_min(S) < −n·a: **8 of 392 accepted** as not_excluded, up to −9.2a at n = 5. The min-eigenvector of S certifies each of them exactly, because `vᵀMv + a‖v‖₁² ≤ (λ_min + na)‖v‖² < 0`. But `_test_vectors` adds S's own eigenvectors only when a zero-variance component is coupled. Among the 59 gray-zone slips of 4c, S's min-eigenvector catches only 1 | **fail** of the pre-registered "0 far slips" (R4-D4) |
| 4e | `within_atol` in exact arithmetic (observation) | 127 `within_atol` results: **0** outside atol exactly. **79** are not exactly PSD, because the Gram product's rounding leaves a tiny negative eigenvalue. The docs disclose this ("PSD up to the rounding of one product") | observation |
| 4f | Cheap exact decision for small n? | **No, not by clipping.** For 49 of the 98 certified-feasible matrices, the Frobenius-nearest PSD matrix (eigenvalue clip) is **outside** atol: entrywise feasibility is an SDP. An exact rational LDLᵀ at n = 15 costs 4–12 ms. That makes it a cheap *one-sided* proof (it could upgrade `within_atol` to "proven" by checking the returned matrix). It is not a decision. An exact decision needs primal (Gram) and dual (`Z = VVᵀ`) certificates found by optimisation and verified exactly, as in `r4_declared_verdict.py`, and that still left 115/800 undecided near the boundary | finding |
| 5 | R3-D5 disposition | **Retargeted** (decided in §17.1 before any run). `verify_estimation_r3_noise_cov.py::test_slack_rule_was_committed_before_its_results` keeps its node ID. It now asserts the fact that the corrected wording states: the rule and its results first appear in the same commit, `ba3866f`, so neither is a strict ancestor of the other. It passes. `verify_estimation_r4_noise_cov.py::test_r3_d5_no_tracked_text_claims_preregistration_uncorrected` passes. The only tracked texts with the phrase were the then-tracked decision log (the round-2 sentence, followed in the same file by the round-3 correction) and this report | **pass** |
| 6 | N1 | Negative σ (including −1e-300) raises `ValueError` for GNSS position, GNSS velocity, altitude and heading. `−0.0` is accepted with variance 0. A grep finds no other σ-squaring site in `aeroforge.estimation` | **pass** |
| 6 | N2 | The boundary is exactly `√max = 1.3407807929942596e154` (accepted). The next double is rejected, for both Python and NumPy floats. Densities at the boundary with Δt ∈ {0.01, 10}, Van Loan and first order: `propagate` either raises with no state change or commits only finite values (4/4) | **pass** |
| 6 | N3 | JSON: 60 = 29 + 29 + 2 (+0 other, +0 zero-variance), all at Δt = 1 s | **pass** |
| 6 | Four adapted tests | No tolerance was changed. R3-D1 `…total_atol_still_covers…` now asserts `viol == []`. It is a duplicate of the de-xfailed test; the dropped `ratio < 1e-12` was vacuous once there are no violations. N1 ×2: correct. N2: correct, but it dropped the only check that `propagate` surfaces an overflowing `Qc` without a state change. The 4 cases above restore that check | **pass** |
| 6 | Mutation check | (a) `B` instead of `max(B, Bᵀ)`, (b) no η in Van Loan, (c) no 4η in first order, (d) `last_process_noise` set in the replay loop, (e) no N1 check, (f) no N2 check: each is killed by the round-3 tests **and** by mine. (g) exact certificate `≤ 0` and (h) no exact fallback (reject when `f < 0`): **both survive** the implementer's tests and are killed only by mine (the boundary-tight family). Predicted: (b) and (g) survive; (b) was in fact killed | **pass** (gap in the implementer's tests closed) |
| 7 | Cost | Interleaved, min of 9, 6 rounds, load 116–122. Round-3 decision vs round-2 on tactical `Q_d` (Δt = 0.01): **1.66×** median (1.27–1.72), **+0.048 ms** median. VRW-only at Δt = 1 s: 1.64× (1.50–2.35), +0.051 ms. Full ESKF step: **1.20×** median (0.84–1.31), **+0.053 ms** median. Claimed: 1.80×, ≈ +0.06 ms | **pass** |

**Observations.**
* Of 20,000 exactly feasible matrices, 76 % are accepted as `not_excluded`, not
  `within_atol`.
  - So `not_excluded` mostly means "feasible but unproven", and in the gray zone sometimes
    "infeasible but uncertified" (4c).
  - The returned matrix then differs from `M` by more than `atol`.
  - The ESKF records `decision` in `last_process_noise` but does not report it. On ESKF `Q_d`,
    all 300 decisions in the implementer's measurement are `within_atol`.
* Pre-registered expectations that missed:
  - 2c: the negative `atol` needs an asymmetric `Qc` or a `G`.
  - 4a: the specific subnormal example was accepted.
  - 4c/4d: "0 far slips" (R4-D4).
  - Mutant (b) was killed.
  - The non-vacuity guess for the exact path was count/4; measured 656 of 4,000, so the
    threshold is count/10 and the miss is recorded in the test.
  - The ESKF replay count was 5, not 6.
* Seeds: the first run of the soundness test seeded with `hash()` of a string, which Python
  salts per process. All runs now use `zlib.crc32`. The 0-rejection result held in both runs.

### 17.4 Defects of this re-check

| ID | Severity | Defect | Reproducer (strict xfail) | New / pre-existing | Suggested fix |
|---|---|---|---|---|---|
| R4-D1 | low (extreme scaling only; contradicts the documented claim "rejected only on an exact certificate" / "complete") | Uncertified rejections at the edges of the range. (a) `_candidate_search` computes `Dₐ⁻¹SDₐ⁻¹` before the certificate stage and raises on overflow. (b) When every Gram candidate underflows, `_declared_decide` rejects with "no PSD candidate could be formed (overflow)" | `verify_estimation_r4_noise_cov.py::test_overflowing_scaled_form_is_not_rejected_without_certificate` (`[[1e-200,1e200],[1e200,1e-200]]`, `atol` off-diagonal 1e200); `::test_subnormal_scale_feasible_matrices` (257/1,500) | new (the round-3 claim) | Rescale `M` and `atol` by an exact power of two into mid-range before deciding, and scale the result back. Where no candidate can be formed and no certificate exists, accept as `not_excluded` (or return the rescaled projection). Or scope the claim to "entries and products in the normal range" in the policy text, the docstring and the module doc |
| R4-D2 | low | Non-monotone in `atol` at the overflow edge: `|Sᵢᵢ| + atolᵢᵢ` overflows only for the larger `atol`, so a PSD matrix accepted at `atol = 1` is rejected at `atol = 1.7e308` | `::test_monotone_at_overflow_edge` | new (the round-3 claim) | Same rescaling as R4-D1, or clamp `atol` at a finite cap that keeps the scaled forms finite (this changes no verdict) |
| R4-D3 | low | `first_order_bounded` (and `first_order`) accept Δt < 0, NaN and inf. The "rigorous" `atol` can be negative or NaN while `is_rigorous` is True | `verify_estimation_r4_discretize.py::test_first_order_bounded_rejects_invalid_dt` | pre-existing (since `455d797`) | Validate `dt > 0` and finite, as `van_loan` does |
| R4-D4 | low–medium (documented incompleteness, but cheap to narrow) | `_test_vectors` omits S's own eigenvectors unless a zero-variance component is coupled. Matrices more than n·atol from PSD (exactly decided) are accepted as `not_excluded`: 8 of 392 | `::test_spectral_distance_beyond_n_atol_is_rejected` (diagnosis: `::test_r4_d4_the_s_eigenvector_certifies_every_slip`) | new (round-3 design) | Always add S's eigenvectors with negative eigenvalues. They depend on `M` only, so the verdict stays monotone. They catch the far cases, but only 1 of the 59 gray-zone slips. Document the measured gray-zone slip rate (≈ 10 % of certified-infeasible in §17.3, 4c) next to "not exact" |

### 17.5 Recommended status

| Component | Recommended status |
|---|---|
| `van_loan_bounded` | **numerically verified**. The rigorous part is proven (§17.2), with 0 exact violations over 1,383 adversarial and ESKF cases in the gate test (2,629 in a longer run). The estimate is labelled, and the total covers a 60-digit reference in 150/150 cases |
| `first_order_bounded` | **numerically verified for finite Δt > 0**. R4-D3 (input validation) should be fixed before the label applies to the public function |
| ESKF transactional steps (R3-D3) | **numerically verified**: 146 injections, 0 differences |
| declared-error check (R3-D4) | **implemented**. It is sound: every rejection is a proof, with 0 false certificates in 21,500 feasible matrices, and the exact path is mutation-tested. It is complete and monotone in the normal range. It fails both claims at the edges of the range (R4-D1, R4-D2), and the gray-zone slip rate is about 10 %, flagged (R4-D4). It becomes **numerically verified** once R4-D1/R4-D2 are fixed, or once the claims are scoped to the normal range |
| N1, N2, N3 | verified |
| UKF α (no default), `_frechet_norm_bound` | unchanged: **numerically verified** (§15.5) |

### 17.6 Merge recommendation for PR #21

**Merge after small fixes**, which need no new study:
- R4-D1/R4-D2: either rescale by powers of two (a few lines), or scope the
  "complete / monotone / no false rejection" wording to the normal range in the policy text, the
  `check_noise_covariance` docstring and module doc §1;
- R4-D3: validate Δt (one line).

R4-D4 is recommended (add S's eigenvectors and document the measured slip rate), not
blocking: the behaviour is flagged `not_excluded` and documented as "not exact".

None of the defects produces a false certificate, a `within_atol` label on an infeasible
matrix, a wrong rigorous bound for valid inputs, or a state change after a failed step.

**Gate** (`bash scripts/check.sh`, full, on `fb9f17b`): all checks passed (cargo fmt, clippy,
test, ruff, pytest, cargo deny, licences, notices, pip-audit).
- pytest: **935 passed, 11 xfailed** (2,698 s at load ≈ 110).
- 935 = 846 + 1 (R3-D5 retargeted, now passing) + 88 new passing tests.
- 11 = the 6 by-design strict xfails + 5 new strict xfails: R4-D1 ×2, R4-D2, R4-D3, R4-D4.
- After the gate, only this paragraph was added.

## 18. Implementer resolution of §17 (round 4)

The verifier's branch `verify/estimation-r4` (`336c6a6`) was merged unchanged into
`feat/estimation` as a fast-forward. It brought §17, `tests/verify_estimation_r4_*.py` (5 strict
xfails) and `validation/scripts/r4_*.py`.

* Each strict xfail that a fix makes pass lost only its marker.
* One diagnosis test needed adapting (§18.3).
* The round-4 noise-covariance policy addendum is recorded in §18.5.

### 18.1 Defect → fix → test

| ID | Fix | Test(s) (all pass) |
|---|---|---|
| R4-D1 | `M` and `atol` are rescaled by an exact power of two before deciding (`_pow2_exponent`; proof in §18.2). Every non-certificate failure path is removed: a candidate that cannot be formed is skipped, and the diagonal clip `diag(max(Mᵢᵢ, 0))` always exists. "no PSD candidate could be formed" and the pre-certificate overflow rejection in `_candidate_search` no longer occur. `NoiseCovarianceInfo.min_eig` is NaN when its scaled form overflows | `verify_estimation_r4_noise_cov.py::test_overflowing_scaled_form_is_not_rejected_without_certificate` and `::test_subnormal_scale_feasible_matrices` (xfails removed: `[[1e-200, 1e200], [1e200, 1e-200]]` → `within_atol`; subnormal family 0/1,500 rejected, was 257); `test_estimation_noise_cov_declared.py::test_feasible_matrices_accepted_across_the_double_range`, `::test_pow2_exponent_is_exact_and_in_range`, `::test_verdict_is_invariant_under_exact_power_of_two_scaling` |
| R4-D2 | Same rescaling, and nothing in the verdict can overflow into a rejection | `::test_monotone_at_overflow_edge` (xfail removed: `diag(1e308, 1)` is `within_atol` at `atol` = 1, 1e300, 1.7e308 and the largest double) |
| R4-D3 | `_check_dt`: `van_loan`, `first_order`, `van_loan_bounded` and `first_order_bounded` raise `ValueError` unless `Δt` is a finite number > 0 | `verify_estimation_r4_discretize.py::test_first_order_bounded_rejects_invalid_dt` (xfail removed); `test_estimation_noise_cov_declared.py::test_every_discretisation_rejects_invalid_dt` (4 functions × 7 values, including −0.0, ±inf and a string) |
| R4-D4 | Certificates (§18.3): the eigenvectors of `S` with negative eigenvalues are always used. New: the correlation form over **all** components (`D = diag(√\|Sᵢᵢ\|)`), restricted-support vectors for n ≤ 8, and an **exact 2×2 test** (a necessary condition of feasibility, decided exactly). The measured residual slip rate is documented | `::test_spectral_distance_beyond_n_atol_is_rejected` (xfail removed: 0 far slips, was 8/392); `::test_r4_d4_the_s_eigenvector_certifies_every_slip` (adapted, §18.3); `test_estimation_noise_cov_declared.py::test_pair_certificate_matches_exact_2x2_decision` (4,000 integer cases at three scales, including boundary-tight pairs, against brute force in rationals) |
| N2 coverage | The propagate-side check that the round-3 adaptation dropped is restored in my own tests, with each path's outcome asserted exactly | `test_estimation_robustness.py::test_huge_finite_densities_fail_cleanly_at_propagate` (√max densities: Van Loan at Δt = 0.01 raises `ValueError`, Δt = 10 raises `CovarianceError`; first order at Δt = 10 raises `CovarianceError`, all with nothing changed; first order at Δt = 0.01 commits finite, validated values) |

### 18.2 Exact rescaling (R4-D1, R4-D2)

**Exponent.** `_pow2_exponent(M, atol)` returns `k = 0` when the largest `|entry|` lies in
`[2⁻²⁵⁶, 2²⁵⁶)`, so normal-range results are bit-identical to round 3. Otherwise it returns the
even `k = max(k_t, k_lo)`, where:
* `k_t` brings the largest entry into `[¼, 1)`;
* `k_lo = −1074 − q_min`, rounded up to even, and `q_min` is the smallest exponent of a lowest
  set bit over the non-zero entries.

**Exactness.** Every non-zero binary64 is `x = m·2^q` with `m` odd and `q ≥ −1074`. So `2ᵏx` is
representable iff `q + k ≥ −1074` and `|2ᵏx| < 2¹⁰²⁴`.
* The first condition holds by `k ≥ k_lo`.
* The second holds because `k ≤ 0` shrinks `|x|`, and `k > 0` occurs only as `k = k_t`, which
  leaves every entry below 1.
* `np.ldexp` is exact whenever the result is representable. So the scaled arrays are exact, and
  scaling back by `2⁻ᵏ` recovers `M` and `atol` bit for bit.

**The verdict does not depend on `k`.**
* Feasibility is invariant under `P ↦ 2ᵏP`.
* The asymmetry gap, the 2×2 condition and every slack `vᵀMv + |v|ᵀatol|v|` scale by `2ᵏ > 0`
  (or by `2²ᵏ` for the 2×2 products), so their signs are unchanged.
* The test vectors are computed from the unscaled `M`, after an `M`-only normalisation.
* Every sign is decided exactly.

So the boolean is a function of `(M, atol)`. Monotonicity and completeness therefore hold over
the whole range, and `k`, which depends on `atol`, cannot break them.

**Tests.**
* `test_verdict_is_invariant_under_exact_power_of_two_scaling`: 400 near-boundary matrices × 7
  exact scalings from 2⁻¹⁰⁶⁰ to 2¹⁰⁰⁰, with identical verdicts.
* `test_feasible_matrices_accepted_across_the_double_range`: more than 300 cases in each of
  three families (subnormal, near-overflow, and `D M D` with `D` up to 2^±500), with no
  rejection.

**Effect.** The verdict is the same with and without rescaling, as proven. Measured with
`_pow2_exponent` forced to 0 for the comparison (a scratch measurement):
* On 1,500 matrices of the verifier's subnormal construction (seed 405, scales
  2⁻¹⁰⁷⁴…2⁻¹⁰³⁵), rescaling cuts the exact rational evaluations of quadratic forms from 543 to
  170. The decisions are identical: 248 `within_atol` and 1,252 `not_excluded` either way.
* At near-overflow scale (2¹⁰⁰⁰…2¹⁰⁰⁷), the evaluations go from 188 to 170.
* On the verifier's own subnormal family (seed 404), 252 are returned as `within_atol` and
  1,248 as `not_excluded`; without rescaling, 248 and 1,252.
* At subnormal scale, the scaled-back Gram candidates are often rounded out of PSD, so most of
  these exactly feasible matrices are labelled `not_excluded`. The returned matrix cannot be
  more exact than M's units allow. This is documented in the docstring and the module doc.

### 18.3 Certificates (R4-D4) and the slip rate

**Vectors.** These are functions of `M` only, computed on `fl(2ʲM)` with `2ʲ·max|M| ∈ [½, 1)`:
1. `eᵢ` for every `Mᵢᵢ < 0`;
2. the eigenvectors of `S` with negative eigenvalues (always; R4-D4);
3. the same for the correlation form over all components, `D = diag(√|Sᵢᵢ|)` (with 1 where
   `Sᵢᵢ = 0`), mapped back by `D⁻¹`. This form is unit-invariant: under `M → DMD` and
   `atol → D·atol·D` the vectors map to `D⁻¹v`. Round 3 used the positive-variance components
   only, so a negative variance was invisible to it;
4. round 3's positive-variance correlation form;
5. for `n ≤ 8`, restricted-support vectors: the min-eigenvectors of principal submatrices of
   form 3 on the k largest components of each vector of 3. The cap is a cost limit; on the
   15-state ESKF it would mean up to 13 eigen-decompositions per negative eigenvector.

**Exact 2×2 test** (`_pair_certificate`). Let `Uᵢ = Mᵢᵢ + atolᵢᵢ`, let `I` be the
intersection of the two admissible intervals of the symmetric covariance, and `δ = dist(0, I)`.
* The submatrix is within `atol` of a PSD 2×2 matrix iff `Uᵢ, Uⱼ ≥ 0`, `I ≠ ∅` and
  `δ² ≤ UᵢUⱼ` (largest variances, smallest `|covariance|`).
* A failure is a proof, because principal submatrices of a PSD matrix are PSD.
* It is the exact feasibility of a sub-problem, so it is monotone in `atol` although the
  2-sparse vector it implies depends on `atol`.
* The screen skips a pair only when it is certainly feasible, rejects only when certainly
  infeasible, and evaluates every other pair in exact rationals. Signs of `fl(x ± y)` are exact;
  a `4u` margin applies when the products lie in `[2⁻¹⁰⁰⁰, 2¹⁰⁰⁰]`.
* In my first draft of the screen, I treated an underflowed `fl(UᵢUⱼ) = 0` as an exact zero and
  took the emptiness of `I` from a rounded comparison. Both were fixed before any measurement.

**Slip rate.** `validation/scripts/r4_fix_slip_rate.py` classifies every matrix exactly and
independently of the library, using the verifier's searches. It runs the round-3 library (its
`_linalg.py` loaded from git at `4087c60`) and the working tree on the same matrices.

| family | certified infeasible | slips, round 3 | slips, round 4 | certified feasible rejected (both rounds) |
|---|---|---|---|---|
| the verifier's §17.3 (4c) family, same seed and draws (563/587 have a negative variance) | 587 | 59 (10.1 %) | **4 (0.7 %)** | 0 / 98 |
| same construction, only `Mᵢᵢ > atolᵢᵢ` for all `i` (no single-variance certificate possible) | 217 | 39 (18.0 %) | **6 (2.8 %)** | 0 / 141 |
| the verifier's spectral family (4d), gray zone `−n·a ≤ λ_min(S) < −a` | 139 | 30 (21.6 %) | **5 (3.6 %)** | 0 / 139 |

* Every slip is labelled `not_excluded` with ratio > 1; none is labelled `within_atol`.
* By set, on the verifier's family (scratch measurement before item 5 existed, exact slack of
  each vector):
  - Round-3 vectors plus `S`'s eigenvectors: 58.
  - Adding the all-component correlation form: 29.
  - Adding 2-sparse correlation vectors: 12.
  - Exact 2×2 test instead of those 2-sparse vectors: 4.
* Truncated eigenvectors and restricted supports caught none of the 4 remaining verifier
  slips. Restricted supports caught 1 of 7 positive-diagonal and 3 of 8 gray-zone slips, so
  they were adopted for `n ≤ 8`.

**Not adopted.** Vectors that depend on `atol` were not adopted: the eigenvectors of
`sym(M) ± diag(atol)`, and the dual of an alternating projection between the PSD cone and the
`atol` box.
* A certificate found at `atol′ > atol` is also a certificate at `atol`, but only if it is
  tested there. With `atol`-dependent vectors it might not be, so the verdict could be rejected
  at `atol′` and accepted at `atol`.
* Monotonicity would then no longer follow from the construction. Accuracy of the claim was put
  first.

**Adapted tests.**
* `verify_estimation_r4_noise_cov.py::test_r4_d4_the_s_eigenvector_certifies_every_slip`
  asserted `slips >= 1` as a diagnosis of the defect. With the fix there are no slips, so it now
  asserts the `S` certificate on every far matrix, with `n_far ≥ 100` and `slips == 0`
  (documented in its docstring).
* My own round-3 test `test_not_excluded_acceptance_is_flagged` rested on a false premise.
  - It used `M = [[1, 1], [1, 1 − 1e-6]]`, `atol₂₂ = 1e-6`, and claimed that `M` is exactly
    within `atol` of `[[1, 1], [1, 1]]`.
  - In binary64, `|fl(1 − 1e-6) − 1|` exceeds `fl(1e-6)` by 2.9e-17, so it is not; the exact
    2×2 test now proves it infeasible.
  - The test now uses dyadic values (`2⁻²⁰`), for which the premise holds exactly, and asserts
    the proof on the old example.
  - The verifier's `test_declared_verdict_is_monotone_in_atol` uses the same matrix at ≥ 1.25×,
    where it is feasible; it passes unchanged.

### 18.4 Cost

`validation/scripts/r4_fix_cost.py` compares the round-3 `_declared_decide` (loaded from git)
with round 4, interleaved, min of 9, over 6 rounds, at load 31–34. Both accept every `Q_d`.

| case | round 3 (ms, min) | round 4 (ms, min) | ratio (median, range) | added (ms, median) |
|---|---|---|---|---|
| decision, tactical `Q_d`, Δt = 0.01 | 0.139 | 0.201 | 1.47 (1.31–1.50) | +0.066 |
| decision, VRW-only `Q_d`, Δt = 1 | 0.129 | 0.210 | 1.63 (1.48–1.68) | +0.095 |
| full ESKF step (tactical, Δt = 0.01) | 0.365 | 0.423 | 1.20 (1.09–1.32) | +0.073 |

The added work per 15-state `Q_d`:
* two 15 × 15 eigen-decompositions (`S` and the all-component correlation form), about 40 µs
  under load;
* the vectorised 2×2 screen, about 33 µs.

The round-3 cost claim (1.80×) was measured by the verifier as 1.66×, +0.05 ms. The module doc
now quotes the verifier's figure.

### 18.5 Noise-covariance policy addendum, round 4

> **Addendum (2026-12-10, round 4; resolving report §17).**
> - **Whole double range (R4-D1, R4-D2).**
>   - The declared rule rescales `M` and `atol` by an exact power of two `2ᵏ` before deciding.
>   - `k` is chosen so that no bit is lost and nothing overflows (`_pow2_exponent`; proof in
>     the docstring and report §18.2).
>   - Feasibility, the certificate signs and the `M`-only test vectors are unchanged by such a
>     scaling, so the verdict does not depend on `k`.
>   - Every non-certificate rejection path is removed: unformable candidates are skipped, and
>     the diagonal clip always exists.
>   - "Complete" and "monotone in `atol`" now hold from subnormal to near-overflow entries.
> - **More certificates (R4-D4).**
>   - The eigenvectors of `sym(M)` are always used, as is the correlation form over all
>     components (`√|Sᵢᵢ|`; unit-invariant, sees negative variances).
>   - For `n ≤ 8`, restricted-support vectors are added.
>   - An exact 2×2 test is added: a principal 2×2 submatrix not within `atol` of any PSD 2×2
>     matrix, decided exactly. It is monotone because it decides a sub-problem exactly.
>   - Vectors that depend on `atol` are not used, because they would break monotonicity.
>   - Measured residual slip rate (certified-infeasible matrices accepted as `not_excluded`):
>     4/587 (0.7 %) on the round-4 verifier's family (round 3: 10.1 %), 6/217 (2.8 %) with
>     every `Mᵢᵢ > atolᵢᵢ` (18.0 %), and 5/139 (3.6 %) in the spectral gray zone (21.6 %).
>   - No certified-feasible matrix was rejected.
>   - With scalar `atol = a`, every `M` with `λ_min(S) < −n·a` is rejected.
> - **Δt validation (R4-D3).** Every public discretisation raises `ValueError` unless `Δt` is
>   finite and > 0.
> - **Cost.** Round 4 makes the decision 1.47× as costly as round 3 on ESKF `Q_d` (+0.07 ms) and
>   a full ESKF step 1.20× (+0.07 ms). Measured interleaved, min of 9, on a loaded host.

### 18.6 Status after round 4

| Component | Status claimed |
|---|---|
| `van_loan_bounded`, ESKF transactional steps, N1–N3, UKF α, `_frechet_norm_bound` | **numerically verified** (§17.5, unchanged) |
| `first_order_bounded` | **implemented**, with `Δt` validated (R4-D3). §17.5 recommends **numerically verified** once that fix applies; awaiting the re-check |
| declared-error check | **implemented**. It is complete and monotone over the whole binary64 range (proof, §18.2), rejections are exact proofs, and the measured slip rate is 0.7–3.6 %. §17.5 recommends **numerically verified** once R4-D1/R4-D2 are fixed; awaiting the re-check |

Nothing is claimed above "implemented" until an independent re-check.

**Gate** (`bash scripts/check.sh`, full, on this tree before commit): all checks passed. pytest:
**976 passed, 6 xfailed** (1,516 s).
* 976 = the verifier's 935 + 5 former strict xfails now passing (R4-D1 ×2, R4-D2, R4-D3, R4-D4)
  + 36 new tests.
* The 6 xfails are the by-design strict xfails.

After the gate, only this paragraph was added.

## 19. Round-5 re-check (independent re-check 5 of `00c3f86`)

Scope: the round-4 fixes in `00c3f86` (R4-D1 … R4-D4, the restored N2 test, the adapted verifier
test, the corrected round-3 test value, the cost claims). Worktree `.worktrees/recheck-est5`,
branch `verify/estimation-r5`, from `feat/estimation` at `00c3f86`. Fresh `.venv` built in this
worktree (`uv sync --all-extras --all-groups`). The implementation is not changed. New tests:
`tests/verify_estimation_r5_*.py`; scripts `validation/scripts/r5_*.py`. Every defect gets a
strict xfail naming its ID (`R5-Dk`).

### 19.1 Expectations and pass/fail criteria (written and committed before any check was run)

Before writing this I only **read** the code (`_linalg.py`, `discretize.py`, `ins.py`), the diffs
of `00c3f86`, §17–§18 and the scripts; nothing was executed. Oracles: exact rationals
(`fractions.Fraction`, and integers in units of η = 2⁻¹⁰⁷⁴) for every decision; exact rational
LDLᵀ for PSD tests; `uv run --with mpmath` only for observation scripts.

**1. R4-D1/D2, power-of-two rescaling.**
* 1a *Proof.* I re-derive §18.2. Expected: correct. `2ᵏx = m·2^{q+k}` is representable iff
  `q + k ≥ −1074` and `|2ᵏx| < 2¹⁰²⁴`; `k ≥ k_lo` gives the first, and `k > 0 ⇒ k = k_t ⇒
  2ᵏx_max < 1` gives the second. The verdict is `asym ∨ pair ∨ ∃v ∈ V(M): slack(v) < 0`, each
  term exact and homogeneous in `2ᵏ`, with `V(M)` computed from the unscaled `M`. So it is
  independent of `k`, provided every float screen (asymmetry, pair, quadratic) is sound in
  sign. I will re-check the new pair-screen margins (`2u`, `4u`) by hand. My worry: products
  `lhs·(1 + 4u)` and `rhs·(1 − 4u)` are rounded too. Expected: sound, with O(u²) to spare.
* 1b *Attacks on `_pow2_exponent`* (property test, ≥ 20,000 arrays). Entries drawn with random
  exponents over the full range, mixing subnormals (down to η) and near-overflow values (up to
  the largest double) in one matrix; `atol` at η, at the largest double, all zero; zeros,
  `−0.0`. Pass: `k` is even; `ldexp(·, k)` is exact (checked against `Fraction·2ᵏ`) and finite;
  `k = 0` iff the largest entry is in `[2⁻²⁵⁶, 2²⁵⁶)`; `np.log2` of the lowest set bit is exact
  for all 53 powers. NaN/±inf in `M` raise `CovarianceError`, and in `atol` they raise
  `ValueError`. A matrix with `−0.0` entries gets the verdict of the same matrix with `+0.0`.
  Expected: all pass.
* 1c *Completeness, 0 false rejections.* I use my own exactly feasible families (`P` an integer
  Gram matrix, `M` = `P` plus perturbations bounded by `atol`, all checked exactly). They are:
  (i) mixed range in one matrix: `D P D` with `D` spanning 2⁻⁵³⁰ … 2⁺⁵⁰⁰, so entries run from
  subnormal to ≈ 2¹⁰⁰⁰ and `k` is pinned by `k_lo`; (ii) boundary-tight, `atol = |M − P|`
  exactly with singular `P`; (iii) `atol` at the largest double (`P = 0` is feasible);
  (iv) off-diagonal-dominated `P`; (v) `n` = 9–15. Pass: **0** rejections in ≥ 10,000.
* 1d *Monotone over the whole range.* For each `M`, I sweep `atol = t·A` over a geometric grid
  of `t` from η-scale to the largest double, crossing the window edges `2^±256` where `k` jumps,
  plus random entrywise increases. Pass: **0** accepted→rejected transitions.
* 1e *Prediction (finding, not a verdict defect).* Some float operations run outside
  `np.errstate`: `x / d_all` in `_test_vectors`, `d·(1 + 2u)` in `_certificate`, and
  `s + θ·diag(atol)` in `_declared_candidate`. When `k` is pinned to 0, a matrix with both
  subnormal and near-overflow entries emits `RuntimeWarning`s. Under
  `np.errstate(all="raise")` it raises `FloatingPointError` instead of a verdict. I will
  measure this; it is a defect only if it also happens with NumPy's default error state.

**2. R4-D4, the new certificates.**
* 2a *Chosen from `M` alone.* By reading: `_test_vectors` takes only `M`, and the pair test is an
  exact sub-problem decision. By test: random entrywise `atol` increases (1d) never flip a
  rejection to an acceptance in the wrong direction.
* 2b *Exact 2×2 test vs my own exact decision.* My oracle: the pair is feasible iff `Uᵢ, Uⱼ ≥ 0`
  and the two sign-quadrant quadratic forms are copositive. That is, `(Mᵢⱼ + aᵢⱼ) < 0` implies
  `(Mᵢⱼ + aᵢⱼ)² ≤ UᵢUⱼ`, `(Mᵢⱼ − aᵢⱼ) > 0` implies `(Mᵢⱼ − aᵢⱼ)² ≤ UᵢUⱼ`, and `I ≠ ∅` in the
  asymmetric case. I derived this from the rank-one dual, not from the docstring's `δ`. Families:
  ulp-tight `δ² ≈ UᵢUⱼ` (within ±8 ulps) with full 53-bit mantissas, rounding in `Uᵢ`, at
  scales 2⁻¹⁰⁷⁴ … 2¹⁰²³, including across the `[2⁻¹⁰⁰⁰, 2¹⁰⁰⁰]` screen edges; asymmetric;
  `−0.0`; `atol = 0`. Pass: **0** disagreements in ≥ 20,000 pairs. For `n = 2` the whole
  library verdict must equal my oracle (the pair test is then exact feasibility).
* 2c *Slip rates.* I reproduce 4/587, 6/217 and 5/139 by re-running `r4_fix_slip_rate.py`. I
  also classify the same matrices with **my own** classifier: Dykstra between the PSD cone and
  the symmetric box, then a primal Gram witness or the separating `Z = (k* − b*)₊`, both checked
  exactly. Expected: the same slips ±2 per family (the classifiers differ near the boundary).
  New families (observation, rates reported):
  - F1 off-diagonal-dominated: every 2×2 pair feasible but the matrix infeasible, e.g. unit
    variances with correlations ≈ −1/(n − 1);
  - F2 `n` = 9–15, where the restricted-support vectors are absent;
  - F3 clustered negative eigenvalues (2–4 equal or within 1e-12), where computed eigenvectors
    are arbitrary within the eigenspace.
  Predicted: slip rates above theirs, 5–40 %, highest on F1.
* 2d *"λ_min(S) < −n·a ⇒ rejected".* Prediction: **false in a thin band** next to the
  threshold. The test vector is a *computed* eigenvector. Its Rayleigh quotient on the exact `S`
  exceeds `λ_min` by `O(u‖S‖)²/gap`, and the claim needs `‖v‖₁² = n‖v‖²` (a flat vector) to be
  tight. Family: `n` = 3–8, flat min-eigenvector (Hadamard / ±1 patterns), `‖S‖/a` from 10⁴ to
  10¹², `a` set by exact bisection over the binary64 grid to the largest double with
  `S + n·a·I` not PSD (exact LDLᵀ). Pass criterion as documented: **0** acceptances with
  `λ_min(S) < −n·a` exactly. If any are found, that is a defect against the documented claim
  (low severity: a scoping fix).
* 2e *0 false rejections* on every certified-feasible matrix in 2c and in my families. Pass: 0.

**3. R4-D3, Δt validation** on `van_loan`, `first_order`, `van_loan_bounded` and
`first_order_bounded`. NaN, ±inf, 0, −0.0 and negatives (including −η) must raise `ValueError`,
for Python and NumPy scalars. The subnormal Δt = η must be accepted, with a finite result, and
the `first_order_bounded` rigorous bound must hold exactly. Huge Δt (1e300, the largest double)
must give either a finite valid result or `ValueError`/`CovarianceError`, never a non-finite
`Q_d`/`atol`. **Predicted defect:** a Python `int` too large for a float (`10**400`) raises
`OverflowError` from `float()`, not the documented `ValueError` (`_check_dt` catches only
`TypeError`/`ValueError`). Observations: `True` and the string `"0.01"` are accepted as Δt.

**4. The adapted test** `test_r4_d4_the_s_eigenvector_certifies_every_slip`. Expected: justified.
It strengthens the assertion (the certificate on *every* far matrix, plus `n_far ≥ 100`,
`slips == 0`). No tolerance changed. It now overlaps `test_spectral_distance_beyond_n_atol_is_rejected`.

**5. Round-3 test value.** I compute `U₂ = Fraction(fl(1 − 1e-6)) + Fraction(fl(1e-6))` exactly.
Expected `1 − U₂ ≈ 2.9e-17 > 0`, so `[[1, 1], [1, 1 − 1e-6]]` with `atol₂₂ = 1e-6` (others
1e-20) is exactly infeasible (needs `U₁U₂ ≥ δ²` with `U₁ = 1 + 1e-20`, `δ = 1 − 1e-20`).

**6. N2.** `test_huge_finite_densities_fail_cleanly_at_propagate` passes. Mutants applied in a
scratch copy (never committed): (a) `check_noise_covariance` on `Q_d` skipped in `_step`; (b) the
`InsNoise` √max check removed. Expected: (a) killed by the restored test; (b) killed by the
round-3/4 `InsNoise` tests.

**7. Cost.** My own harness: interleaved A/B, min of 9 per variant per round, ≥ 6 rounds, ratios
only. Round 3 is `_linalg.py` from `4087c60`. Expected within the measured spread of the claims:
decision on tactical `Q_d` 1.3–1.7× (claimed 1.47×), VRW-only 1.4–1.9× (1.63×), ESKF step
1.05–1.35× (1.20×), +0.03–0.12 ms.

**8. Status.** `first_order_bounded` → **numerically verified** if 3 passes (an `OverflowError`
on an absurd input is a nit, not a blocker). The declared-error check → **numerically verified**
if 1a–1d, 2a, 2b, 2e pass. A thin-band failure of 2d is a documentation defect that does not
block it, provided the claim is scoped.

**9. Regression / gate.** `bash scripts/check.sh` (full) passes. pytest = 976 + my new passing
tests; xfails = 6 by-design + my new strict xfails. No existing test or tolerance is modified.

### 19.2 Proof review (items 1a, 2a, 2b screen)

**Rescaling (§18.2).** Each step checks out.
* `_pow2_exponent`. Every non-zero binary64 is `m·2^q` with `m` odd and `q ≥ −1074`; `frexp`
  gives a 53-bit integer mantissa, `m & −m` its lowest set bit, and `log2` of a power of two
  ≤ 2⁵² is exact (tested for all 53). So `q_min` is exact. `k ≥ k_lo` gives `q + k ≥ −1074`
  for every entry of `M` **and** `atol`. A positive `k` occurs only as `k_t`, which leaves
  every entry below 1. A non-positive `k` only shrinks. Hence `ldexp` is exact, and the
  scaling back is too.
* *Verdict independent of `k`.* The verdict is
  `asym(M, A) ∨ pair(M, A) ∨ ∃v ∈ V(M): vᵀMv + |v|ᵀA|v| < 0`.
  - The asymmetry gap and the slack are homogeneous of degree 1 in `2ᵏ`; the 2×2 condition
    `δ² ≤ UᵢUⱼ` is homogeneous of degree 2.
  - `V(M)` is computed from the unscaled `M` (`_declared_decide` passes `_test_vectors(a)`).
  - Each sign is decided exactly, so the boolean is a function of `(M, atol)`.
  - Every other path (candidates, `min_eig`) only chooses the returned matrix. A candidate
    that cannot be formed is skipped; the diagonal clip always gives a finite change and
    passes the strict rule. No `raise` remains on a non-certificate path (only the
    `pragma: no cover` assertion, which I could not reach).
  - **Verdict: correct.** One remark: when `k_lo` pins `k` (subnormal and near-overflow
    entries in one matrix), nothing is rescaled into mid-range. Overflow in the screens then
    only sends cases to the exact path, and RuntimeWarnings can appear (R5-N1). The claim
    "nothing overflows" in the §18.2 header is true only for the target case, but the
    verdict does not depend on it.
* *Pair screen margins.* `lhs = fl(fl(δ)²)` and `rhs = fl(UᵢUⱼ)` each carry ≤ 3 relative
  roundings (`x ≤ fl(x)(1 + u)`). In the normal range, `fl(lhs·(1 + 4u)) ≥ lhs(1 + 3u)` and
  `fl(rhs·(1 − 4u)) ≤ rhs(1 − 3u)`, because `4u·x` is 2–4 ulps of `x` and is rounded by at
  most ½ ulp. That gives `lhs_true ≤ A(1 + 3u² + …) < B(1 + 3u² − …) ≤ rhs_true` (the rhs
  factor is the larger by `16u³`). Sound, with O(u²) to spare. My worry in §19.1 is resolved.
  The sign screens (`fl(x ± y)` zero or of the right sign, subnormal sums exact) are correct.
  `udz` with `δ > 0` is exact.

### 19.3 Results

Environment: fresh `.venv` (`uv sync --all-extras --all-groups`), host load 8–30. New tests:
`tests/verify_estimation_r5_{noise_cov,discretize}.py`. Scripts (JSON next to them):
`validation/scripts/r5_exact.py` (my oracles and classifier), `r5_slip_rates.py`, `r5_cost.py`.

| # | Check (pre-registered in §19.1) | Result | Verdict |
|---|---|---|---|
| 1a | Rescaling proof, verdict independent of `k` | Correct (§19.2) | **pass** |
| 1b | `_pow2_exponent` attacks | 20,000 arrays mixing subnormals, near-overflow values, η, the largest double, `±0.0` and the `2^±256` edges, in `M` and in `atol`. In every array, `k` is even and equals my re-derivation from exact 2-adic valuations; every `2ᵏx` is exact (`Fraction`) and finite; `2ᵏx_max ∈ [¼, 1)` whenever `k = k_t ≠ 0`; `k = 0` in the window. `log2` is exact for all 53 powers. NaN/±inf: `CovarianceError` in `M`, `ValueError` in `atol` (9/9); negative `atol` incl. −η: `ValueError`. `−0.0` vs `+0.0`: same verdict and decision in 600/600. The *returned matrix* differed in 2 of 600 (both `not_excluded`; eigenvectors of ±0 entries differ). Observation only: nothing claims bit-identical output | **pass** |
| 1c | Completeness, exactly feasible families | **0 of 10,000 rejected**: mixed range `D` = 2⁻⁵³⁰ … 2⁵⁰⁰ (4,000; > ¼ with `k` pinned by `k_lo`), moderate (3,000), off-diagonal-dominated with every 2×2 minor of `M` negative (2,000), n = 9–15 (1,000). Half use a singular `P` with the perturbation boundary-tight against its null vector. Every case was asserted feasible in rationals. No RuntimeWarning in these families. `atol` = largest double (`P = 0` feasible): **0 of 1,200 rejected** | **pass** |
| 1d | Monotone over the whole range | 160 full sweeps `atol = 2ᵗA` from all-underflowed to the largest double, with points at every `2^±256` window crossing (5,000+ calls, ≥ 100 matrices switch from rejected to accepted), plus 400 random entrywise increases, normal and mixed range: **0 accepted→rejected transitions** | **pass** |
| 1e | RuntimeWarnings / error state (prediction) | Default NumPy state: verdict always returned. With `atol` near the largest double, 87 of 1,200 calls emit RuntimeWarning (lines 213, 259, 267, 567–568, 735). Under `-W error::RuntimeWarning` they raise instead of returning a verdict. Under `np.errstate(all="raise")`, mixed-range inputs raise `FloatingPointError` (underflow in `ldexp`). Not a verdict defect (pre-registered criterion): nit **R5-N1** | nit |
| 2a | Vectors from `M` alone | By reading: `_test_vectors(a)` has no `atol` argument; the pair test is an exact sub-problem decision. By test: 1d | **pass** |
| 2b | Exact 2×2 test vs my oracle (rank-one-dual derivation) | 20,000 ulp-tight pairs (δ² within ±8 ulps of `UᵢUⱼ`, full mantissas, rounding in `Uᵢ`, `Uᵢ = 0`, asymmetric, `−0.0`, scales from subnormal to near overflow, across the 2^±1000 screen edges): **0 disagreements**. Of the full `n = 2` verdicts against my exact feasibility, 0 of 4,000 disagree. Embedded in n = 3–6 matrices: 0 of 3,000 | **pass** |
| 2c | Slip rates | Implementer's script re-run: **4/587, 6/217, 5/139 reproduced exactly**. My classifier (Dykstra/AP with exact witnesses) decides **all** of those matrices (theirs left 115 + 242 + 23 undecided). Where both decide, they agree in every case. With complete classification: 6/622 (0.96 %), 6/219 (2.7 %), 5/139 (3.6 %); the 2 extra slips in the first family were undecided by their searches. New families: see §19.4 | measured |
| 2d | "λ_min(S) < −n·a ⇒ rejected" | **Broken** (as predicted). Family: 4×4 Hadamard construction (flat min-eigenvector, other eigenvalues 10⁴–10¹²), `a` = the largest double with `S + n·a·I` not PSD (exact bisection). **29 of 400 accepted** at that `a`, and slips persist up to **2,004 ulps** below it (relative depth 4.5e-13 at `‖S‖₂/a ≈ 1.6e12`). With random-`Q` / flat-vector families in n = 3–8, failures occur at the last double only: 61, 10 and 29 of 400 in three probes. Cause: the certificate is a *computed* eigenvector. Near the threshold, its slack is positive although the exact one is negative (60-digit mpmath eigenvectors certify where the library's do not). With a margin, `λ_min(S) + n·a ≤ −2n·u·‖S‖_F`, every case is rejected | **fail** (R5-D1, low) |
| 2e | 0 false rejections | 0 among 1,144 certified-feasible matrices in 2c (all families); 0 of 11,200 in 1c | **pass** |
| 3 | Δt validation | NaN (Python, NumPy), ±inf, 0, −0.0, `False`, negatives incl. −η and −max, `"x"`, `None`, `1j`, lists and sized arrays: `ValueError` for all four functions, with and without `G` (80 cases). Subnormal Δt (η, 2η, 2⁻¹⁰⁶⁰, 2⁻¹⁰²²) accepted with finite output, and the `first_order_bounded` bound holds exactly in rationals (18 cases). **Defects:** `10**400` raises `OverflowError` (R5-D2). For a finite but huge Δt, `van_loan` (≥ 1e200), `first_order` and `first_order_bounded` (Δt = largest double) return non-finite Φ / Q_d / atol with no error; `first_order_bounded` then reports `is_rigorous = True` with `atol = inf` (R5-D3). `van_loan_bounded` raises `ValueError`. The ESKF is not affected: up to the largest Δt, `propagate` commits finite values or raises with nothing changed (10/10). Observations: `True` and the string `"0.01"` are accepted as Δt | **pass** for R4-D3's scope; R5-D2, R5-D3 (low) |
| 4 | Adapted test `test_r4_d4_the_s_eigenvector_certifies_every_slip` | Justified. It now asserts S's eigenvector certificate on every far matrix (stronger), `n_far ≥ 100` and `slips == 0`. No tolerance changed. It now duplicates `test_spectral_distance_beyond_n_atol_is_rejected` in its `slips == 0` part. Its family (`_spectral_cases`) is not near the threshold, so R5-D1 does not touch it | **pass** |
| 5 | Round-3 value | `1 − (fl(1 − 1e-6) + fl(1e-6)) = 135795/2⁷² = 2.8756e-17` exactly, and `δ² − U₁U₂ = 2.8726e-17 > 0`: infeasible. The implementer is right, and both my oracle and the library reject | **pass** |
| 6 | N2 restored test | Passes. Mutants (in place, reverted with `git checkout`, never committed): M1 (`t` advanced before `_step`), killed by it (3/4 cases). M4 (discretisation errors swallowed), killed by it (1/4). M2 (`InsNoise` square check removed) survives it but is killed by the round-4 N2 tests (5 failures). M3 (`Q_d` zeroed before validation) survives it: the success path asserts only finiteness and the decision. It is killed by other ESKF tests (3 failures) | **pass** |
| 7 | Cost | My harness: random order per round, min of 9, 8 rounds, load 8–30. Decision on tactical `Q_d`: **1.38×** (1.34–1.49), +0.036 ms. VRW-only: **1.55×** (1.49–1.67), +0.051 ms. Full ESKF step: **1.19×** (1.12–1.21), +0.043 ms. Claimed: 1.47×, 1.63×, 1.20× (+0.07 ms). Each is inside the expected range, at or slightly below the claim | **pass** |

**Pre-registered expectations that missed.**
* 1e: the RuntimeWarnings appear mainly with `atol` near the largest double. Mixed-range
  matrices alone emitted none.
* 2c: F1 (off-diagonal-dominated) has the *lowest* slip rate, not the highest. The
  correlation-form vectors catch the uniform-correlation pattern.
* 2d: the band is not "one ulp"; it reaches 2,004 ulps on ill-conditioned flat cases. I had
  added a test asserting rejection one ulp inside; it failed on 6 of 80. I replaced it with
  the margin test, and the change is recorded here.
* The classifier needed two harness corrections before any result was used:
  - an early return skipped the dual check when the alternating projections converged;
  - the search was then rescaled per component (powers of two), because a global scale
    left boxes of very different widths unsolved.

### 19.4 Slip rates on the new families (`r5_slip_rates.py`, 400 matrices each)

`λ_min = −c·mean(atol)`, `c ~ U(0.8, 1.5n)`; "gray" means `c ≤ n`.

| family | certified infeasible | slips | rate | gray-zone slips | certified feasible (rejected) | undecided |
|---|---|---|---|---|---|---|
| F1 off-diagonal-dominated, n = 3–12 | 158 | 1 | 0.6 % | 1/27 | 241 (0) | 1 |
| F2 n = 9–15 (no restricted supports) | 276 | **30** | **10.9 %** | **30/122 (24.6 %)** | 123 (0) | 1 |
| F3 clustered negative eigenvalues, n = 3–12 | 337 | 16 | 4.7 % | 16/202 (7.9 %) | 59 (0) | 4 |

* No slip is labelled `within_atol`, and no certified-feasible matrix is rejected.
* The documented rates (0.7–3.6 %) hold on the implementer's families. For n > 8 the
  gray-zone rate is about 25 %.
* The ESKF's 15-state `Q_d` is in the n > 8 regime. On ESKF inputs every decision measured so
  far is `within_atol`, so this has no effect there.
* The module doc should state that the measured rates are for n ≤ 8, and quote F2.

### 19.5 Defects of this re-check

| ID | Severity | Defect | Reproducer (strict xfail) | New / pre-existing | Suggested fix |
|---|---|---|---|---|---|
| R5-D1 | low (documentation; the verdict stays sound) | The claim "with scalar `atol = a`, every `M` with `λ_min(S) < −n·a` is rejected" (docstring, module doc, round-4 addendum §18.5) is false close to the threshold. The certificate is a computed eigenvector: 29/400 slips at the last double, up to 2,004 ulps (4.5e-13 relative) below it | `verify_estimation_r5_noise_cov.py::test_every_matrix_beyond_n_atol_is_rejected_at_the_threshold` | new (round-4 claim) | Scope the claim: "every `M` with `λ_min(S) < −n·a − 2n·u·‖S‖_F` (measured; an exact statement needs the exact eigenvector)". The margin is what `test_beyond_n_atol_rejected_with_a_rounding_margin` checks |
| R5-D2 | low | `_check_dt` catches only `TypeError`/`ValueError`; `float(10**400)` raises `OverflowError`, not the documented `ValueError` (all four discretisations) | `verify_estimation_r5_discretize.py::test_huge_python_int_dt_raises_value_error` (×4) | new (round-4 code) | Add `OverflowError` to the caught exceptions |
| R5-D3 | low | For a finite Δt > 0 large enough to overflow, `van_loan`, `first_order` and `first_order_bounded` return non-finite Φ / Q_d / atol without an error. `first_order_bounded` has `is_rigorous = True` and `atol = inf`; `van_loan_bounded` raises `ValueError`. The ESKF is not affected | `::test_huge_finite_dt_never_returns_non_finite_output` (×3) | pre-existing | Raise `ValueError` (or `CovarianceError`) when Φ, Q_d or atol is not finite, as `van_loan_bounded` does |
| R5-N1 | nit | RuntimeWarnings from float operations outside `np.errstate` in the declared rule when `atol` is near the largest double. Under `-W error::RuntimeWarning` the call raises instead of returning a verdict | `::test_declared_verdict_emits_no_runtime_warning_at_extreme_atol` | new (round-4 paths) | Wrap the body of `_declared_decide` in `np.errstate(all="ignore")` (every overflow there is already handled) |

### 19.6 Recommended status

| Component | Recommended status |
|---|---|
| declared-error check | **numerically verified**. The rescaling proof is correct. The 2×2 screen margins are sound. There are 0 false rejections in 12,344 exactly feasible matrices, including mixed subnormal / near-overflow matrices and `atol` = the largest double, and 0 monotonicity violations over full-range sweeps. The 2×2 test agrees with an independent exact decision in 27,000 ulp-tight comparisons. The slip rates reproduce. R5-D1 is a wording fix that does not touch soundness, completeness or monotonicity. Fix the wording in the round-4 addendum, and add the n > 8 slip rate |
| `first_order_bounded` | **numerically verified for finite Δt > 0 whose results do not overflow**. The bound holds exactly at subnormal Δt and on the round-4 families; Δt validation is correct for every invalid value except a huge `int` (R5-D2). R5-D3 (non-finite output at absurd Δt) should be fixed, or the label scoped to "results that do not overflow" |
| `van_loan_bounded`, ESKF transactional steps, N1–N3, UKF α, `_frechet_norm_bound` | unchanged: **numerically verified** |

### 19.7 Merge recommendation for PR #21

**Merge after small fixes** (each a few lines, none blocking on soundness):
- R5-D1: scope the λ_min claim in the docstring, the module doc and the §18.5 addendum
  before it is ported;
- R5-D2: catch `OverflowError` in `_check_dt`;
- R5-D3: reject non-finite outputs in the three discretisations;
- R5-N1 (optional): `np.errstate` around the declared rule.

None of the findings produces a false certificate, a `within_atol` label on an infeasible
matrix, a rejection of a feasible matrix, a non-monotone verdict, or a non-finite ESKF state.

**Gate** (`bash scripts/check.sh`, full, on `5227a1e`): all checks passed (cargo fmt, clippy,
test, ruff, pytest, cargo deny, licences, notices, pip-audit).
- pytest: **1,123 passed, 15 xfailed** (941 s).
- 1,123 = 976 (round 4) + 147 new passing tests.
- 15 = the 6 by-design strict xfails + 9 new strict xfails: R5-D1, R5-D2 ×4, R5-D3 ×3 and
  R5-N1.
- No existing test or tolerance was modified.
- After the gate, only §19.2–§19.7 (report text) and this paragraph were added.

## 20. Implementer resolution of §19 (round 5)

The verifier's branch `verify/estimation-r5` (`0216757`) was merged unchanged into
`feat/estimation` as a fast-forward. It brought §19, `tests/verify_estimation_r5_*.py` (9 strict
xfails) and `validation/scripts/r5_*.py`.

* Each strict xfail that a fix makes pass lost only its marker; no test body was changed.
* The round-5 noise-covariance policy addendum (round 4 corrected, plus round 5) is recorded in §20.4.

### 20.1 Defect → fix → test

| ID | Fix | Test(s) (all pass) |
|---|---|---|
| R5-D1 | The claim is now backed by its own certificate instead of the computed min-eigenvector. New **spectral certificate** (`_spectral_certificate`): `S + r·I` not PSD, decided by an exact rational `LDLᵀ` (`_exact_psd`), with `r` the largest row sum of `(atol + atolᵀ)/2` (`n·a` for scalar `a`). Proof and gate in §20.2. The claim is restated as conditional on the eigensolver's accuracy (docstrings, module doc, §20.4) | `verify_estimation_r5_noise_cov.py::test_every_matrix_beyond_n_atol_is_rejected_at_the_threshold` (xfail removed: every matrix of its 80-draw flat-eigenvector family is rejected at the last double `a` with `λ_min(S) < −n·a`); `test_estimation_noise_cov_declared.py::test_spectral_certificate_is_sound_complete_near_threshold_and_monotone` (300 matrices with `λ_min ≈ −r(1 + δ)`, `\|δ\|` down to 1e-12: the certificate fires **iff** `sym(M) + rI` is not PSD by exact principal minors, and keeps firing for every smaller `atol`); `::test_spectral_certificate_never_rejects_a_feasible_matrix` |
| R5-D2 | `_check_dt` also catches `OverflowError` (`float(10**400)`), and rejects `bool`, `np.bool_`, `str` and `bytes` before conversion (the verifier's observation that `True` and `"0.01"` were accepted) | `verify_estimation_r5_discretize.py::test_huge_python_int_dt_raises_value_error` (×4, xfail removed); `test_estimation_noise_cov_declared.py::test_every_discretisation_rejects_bool_str_and_overflowing_dt` (4 functions × 6 values) |
| R5-D3 | `_finite_or_raise`: all four discretisations raise `ValueError` ("the result overflows at dt = …") when `F·Δt` (Van Loan), `Φ`, `Q_d` or the bound is not finite. The arithmetic runs under `np.errstate(over="ignore", invalid="ignore")`, so no warning precedes the error. `first_order_bounded` can therefore never return `is_rigorous = True` with an infinite `atol` | `::test_huge_finite_dt_never_returns_non_finite_output` (×3, xfail removed); `::test_every_discretisation_is_finite_or_refuses_a_huge_step` (4 functions × Δt ∈ {1e3, 1e30, 1e300, 1.5e308} × 2 scales, under `np.errstate(all="raise")`: finite output or the documented `ValueError`); `::test_overflow_is_refused_for_every_discretisation_at_the_float_limit` (each function, including `van_loan_bounded(expm_conditioning="exact")`, does reach the overflow error) |
| R5-N1 | `check_noise_covariance` runs the declared rule, and its change/ratio arithmetic, under `np.errstate(all="ignore")`; every overflow there is already handled by a finiteness check | `::test_declared_verdict_emits_no_runtime_warning_at_extreme_atol` (xfail removed). `test_estimation_noise_cov_declared.py` and the verifier's `r4_discretize`, `r5_discretize` and `r5_noise_cov` files also pass under `-W error::RuntimeWarning` (275 tests) |
| n > 8 slips | Restricted-support vectors for `n > 8`: from the most negative eigenvector of the all-component correlation form only, `k ∈ {2, 4, 8, n−1}` (§20.3) | `::test_restricted_support_vectors_for_large_n`; F2 re-measured with the verifier's own harness (§20.3) |

Found while fixing (not in §19): with `F·Δt` overflowing, `van_loan` and
`van_loan_bounded(expm_conditioning="exact")` raised SciPy's "array must not contain infs or
NaNs" instead of the documented error; both now raise the overflow `ValueError` (covered by the
last two tests of R5-D3).

### 20.2 The spectral certificate (R5-D1)

*Soundness.* Let `P` be symmetric PSD with `|M − P| ≤ atol`, `S = sym(M)`, `E = S − P`. Then
`|Eᵢⱼ| ≤ (|Mᵢⱼ − Pᵢⱼ| + |Mⱼᵢ − Pⱼᵢ|)/2 ≤ Âᵢⱼ` with `Â = (atol + atolᵀ)/2`, so
`‖E‖₂ = max_{‖x‖=1} |xᵀEx| ≤ max_{‖x‖=1} |x|ᵀÂ|x| = ‖Â‖₂ ≤ ‖Â‖_∞ = r` (`Â` symmetric and
non-negative). By Weyl, `λ_min(S) ≥ λ_min(P) − ‖E‖₂ ≥ −r`, i.e. `S + rI` is PSD. So "`S + rI`
not PSD" proves that no such `P` exists. `S + rI` is formed exactly in rationals (every double
is a rational; `r` is summed exactly) and decided by `LDLᵀ` without pivoting: a negative pivot,
or a zero pivot with a non-zero remaining row (a negative 2×2 principal minor), proves
indefiniteness; otherwise `L D Lᵀ` with `D ≥ 0` is the matrix.

*Gate.* The rational factorisation is `O(n³)` big-rational work, so it runs only when
`λ̂ + r̂ ≤ 64·n·u·‖Ŝ‖_F`, where `λ̂` and `‖Ŝ‖_F` come from `fl(2ʲS)` (`j` from `max|M|` only;
`λ̂` is the smallest eigenvalue already computed for the test vectors) and `r̂ = fl(2ʲr)`.

* *Monotone.* `λ̂` and `‖Ŝ‖_F` depend on `M` only, and `r̂` is non-decreasing in `atol`
  (rounded sums of non-negative terms are monotone). The exact condition also weakens as `r`
  grows. So a larger `atol` can only switch the certificate off, never on.
* *Complete for the claim, conditionally.* If `λ_min(S) < −r` exactly, the gate opens whenever
  `λ̂ − λ_min(S) < 64·n·u·‖S‖_F` (up to the rounding of `r̂`, `‖Ŝ‖_F` and the sum, all
  relatively `O(n·u)`), and the exact test then rejects. A backward-stable symmetric
  eigensolver gives `|λ̂ − λ| = O(n·u·‖S‖₂)`; the constant of LAPACK's `syevd` is not proven
  here, so the claim is stated as conditional. The verifier's margin test
  (`λ_min + n·a ≤ −2n·u·‖S‖_F`) is well inside the gate.
* *Cost.* On the ESKF's `Q_d` the gate never opened: over 200 tactical and 200 VRW-only `Q_d`
  the computed `λ̂ + r̂` was at least 1.1e5 (tactical) and 9e5 (VRW-only) gate widths above 0.
  The added cost is one Frobenius norm and one row sum per call (§20.3).

### 20.3 n > 8 slips and cost

**Options measured** (F2 = the verifier's `f2_large_n`, seed `crc32("F2_large_n")`, 400
matrices: 276 certified infeasible, 122 of them in the gray zone; slips by the verifier's own
classifier; cost = decision time relative to the round-5 code without any n > 8 vectors,
interleaved, min of 9, 100 `Q_d` each):

| n > 8 restricted vectors | F2 slips | gray-zone slips | tactical `Q_d` | VRW-only `Q_d` |
|---|---|---|---|---|
| none | 30/276 (10.9 %) | 30/122 (24.6 %) | 1 | 1 |
| every negative vector, every `k` | 11/276 (4.0 %) | 11/122 (9.0 %) | 1.10 | 1.33 |
| most negative vector, every `k` | 11/276 (4.0 %) | 11/122 (9.0 %) | 1.10 | 1.20 |
| most negative vector, `k ∈ {2,3,4,6,8,11,n−1}` | 14/276 (5.1 %) | 14/122 (11.5 %) | 1.07 | 1.18 |
| **most negative vector, `k ∈ {2,4,8,n−1}` (adopted)** | 17/276 (6.2 %) | 17/122 (13.9 %) | 1.09 | 1.10 |

These option figures come from a scratch harness (not committed) that called the verifier's
generator and the library with each variant patched in. The adopted variant was then
re-measured with the committed script below, which gives the same F2 count.

The tactical `Q_d` has no negative eigenvalue in its correlation form, so no vector is built
there and its column is noise. The adopted variant is the one that stays within about 1.1× of
round 4 on the VRW-only `Q_d` (below); "every `k`" removes 6 more slips at 1.2×.

The vectors come from `M` alone, so the verdict stays monotone; each certificate is still
decided exactly, so soundness is unchanged; the verdict on feasible matrices cannot change
(no certificate exists for them).

**Final code, the verifier's harness** (`validation/scripts/r5_fix_measure.py slip`, which
calls `r5_slip_rates.py`'s own generators, classifier and tally;
`r5_fix_slip_results.json`):

| family (classified by the verifier's `r5_exact`) | round 4 (§19) | round 5 | gray-zone slips, round 4 → 5 | certified feasible (rejected) |
|---|---|---|---|---|
| F1 off-diagonal-dominated, n = 3–12 | 1/158 (0.6 %) | 1/158 (0.6 %) | 1/27 → 1/27 | 241 (0) |
| **F2 n = 9–15** | **30/276 (10.9 %)** | **17/276 (6.2 %)** | **30/122 (24.6 %) → 17/122 (13.9 %)** | 123 (0) |
| F3 clustered negative eigenvalues, n = 3–12 | 16/337 (4.7 %) | 14/337 (4.2 %) | 16/202 → 14/202 (6.9 %) | 59 (0) |
| round-4 verifier's family (implementer's script) | 6/622 (0.96 %) | 6/622 (0.96 %) | — | 178 (0) |
| every `Mᵢᵢ > atolᵢᵢ` | 6/219 (2.7 %) | 6/219 (2.7 %) | — | 381 (0) |
| spectral gray zone | 5/139 (3.6 %) | 5/139 (3.6 %) | — | 162 (0) |

* No slip is labelled `within_atol`, and no certified-feasible matrix is rejected (1,144).
  Undecided by the classifier: 1, 1, 4, 0, 0, 0 (unchanged).
* F3 went from 16 to 14 slips (13 with every `k` for n > 8). I did not separate how much of
  that is the spectral certificate and how much the n > 8 vectors.
* With the implementer's own classifier the last three families give 4/587, 6/217, 5/139,
  unchanged from round 4.
* The n ≤ 8 families are unchanged except F3, so the n ≤ 8 rates of §18.3/§19.4 stand. For
  n > 8 the documented rate is now F2's 6.2 % (13.9 % in the gray zone).

**Cost against round 4** (`r5_fix_measure.py cost`: round 4 loaded from `00c3f86`, the
verifier's `r4_cost.qd_cases`, random order per round, min of 9, 8 rounds, load 9.4–10.0;
`r5_fix_cost_results.json`). Both versions give the same decision on every `Q_d`.

| case | round 4 (ms, min) | round 5 (ms, min) | ratio (median, range) |
|---|---|---|---|
| decision, tactical `Q_d`, Δt = 0.01 | 0.140 | 0.152 | 1.07 (1.03–1.10) |
| decision, VRW-only `Q_d`, Δt = 1 | 0.156 | 0.173 | 1.12 (1.08–1.16) |
| full ESKF step (tactical, Δt = 0.01) | 0.296 | 0.308 | 1.04 (1.02–1.08) |

* The tactical overhead (+7 %) is the spectral gate (one norm and one row sum; its eigenvalue
  is reused from the test vectors) plus the error-state contexts. The first version computed
  its own `eigvalsh` and cost 1.16× on tactical `Q_d`; reusing the eigenvalue removed that.
* VRW-only `Q_d` has negative correlation-form eigenvalues, so it also pays the four
  restricted-support decompositions: 1.12×. With every `k` it was 1.21× (same harness, load
  13.8–14.6), which is why the smaller `k` set was adopted.

### 20.4 Noise-covariance policy addendum (round 5, superseded by §22.7)

This replaces §18.5's last "More certificates" bullet ("With scalar `atol = a`, every `M` with
`λ_min(S) < −n·a` is rejected"), which was false near the threshold (R5-D1), and adds round 5.

> **Addendum (2026-12-10, round 4; resolving report §17).**
> *(as in §18.5, except that the bullet "With scalar `atol = a`, every `M` with
> `λ_min(S) < −n·a` is rejected." is deleted; see the round-5 addendum.)*
>
> **Addendum (2026-12-10, round 5; resolving report §19).**
> - **Spectral certificate (R5-D1).**
>   - The round-4 claim "with scalar `atol = a`, every `M` with `λ_min(S) < −n·a` is rejected"
>     was false near the threshold: its certificate was a computed eigenvector (29/400 slips at
>     the last double, up to 2,004 ulps inside).
>   - New certificate: `sym(M) + r·I` not PSD, decided by an exact rational `LDLᵀ`, with `r`
>     the largest row sum of `(atol + atolᵀ)/2` (`n·a` for scalar `a`). For PSD `P` within
>     `atol`, `‖sym(M) − P‖₂ ≤ r`, so this proves infeasibility.
>   - It runs only when the computed `λ_min(sym M) + r ≤ 64·n·u·‖S‖_F`. The gate depends on
>     `M` and grows with `atol`, so the verdict stays monotone.
>   - Claim: every `M` with `λ_min(S) < −r` is rejected, **provided** the computed `λ_min`
>     exceeds the exact one by less than the gate width. That eigensolver accuracy is assumed,
>     not proven.
>   - On the ESKF's `Q_d` the gate never opened (≥ 1.1e5 gate widths of margin).
> - **n > 8 restricted supports.** For `n > 8`, restricted-support vectors from the most
>   negative correlation-form eigenvector, `k ∈ {2, 4, 8, n−1}`. Measured slip rates with the
>   verifier's harness: 17/276 (6.2 %) on the verifier's F2 family (n = 9–15; was 30/276, 10.9 %), 17/122 (13.9 %) in its gray zone (was 24.6 %). The n ≤ 8 rates are unchanged (0.6–4.2 % on the verifier's F1/F3, 0.96–3.6 % on the implementer's families). Every slip is `not_excluded`; no feasible matrix is rejected.
> - **Δt (R5-D2, R5-D3).** `_check_dt` turns `OverflowError` into the documented `ValueError`
>   and rejects `bool`, `str` and `bytes`. Every discretisation raises `ValueError` when `Φ`,
>   `Q_d` or the bound overflows, so no result is inf/NaN and no "rigorous" `atol` is infinite.
> - **Warnings (R5-N1).** The declared rule runs under `np.errstate(all="ignore")`; every
>   overflow there is handled explicitly.
> - **Cost.** Round 5 makes the decision 1.07× round 4 on tactical `Q_d` and 1.12× on VRW-only `Q_d`; a full ESKF step is 1.04×. Measured interleaved, min of 9, on a loaded host.

### 20.5 Status after round 5

| Component | Status claimed |
|---|---|
| `van_loan_bounded`, ESKF transactional steps, N1–N3, UKF α, `_frechet_norm_bound` | **numerically verified** (§19.6, unchanged) |
| `first_order_bounded` | **implemented**, with R5-D2/R5-D3 fixed. §19.6 recommends **numerically verified** after these fixes; awaiting the maintainer's acceptance |
| declared-error check | **implemented**, with R5-D1 fixed (spectral certificate, conditional claim) and the n > 8 rate documented. §19.6 recommends **numerically verified** after these fixes; awaiting the maintainer's acceptance |

Nothing is claimed above "implemented" until the maintainer accepts the re-check's
recommendation.

**Gate** (`bash scripts/check.sh`, full, under the host's shared CPU-job limit, on this tree before commit): all
checks passed (cargo fmt, clippy, test, ruff, pytest, cargo deny, licences, notices,
pip-audit). pytest: **1,192 passed, 6 xfailed** (1,087 s).
* 1,192 = the verifier's 1,123 + 9 former strict xfails now passing (R5-D1, R5-D2 ×4, R5-D3 ×3,
  R5-N1) + 60 new tests.
* The 6 xfails are the by-design strict xfails.

After the gate, only this paragraph was added.

## 21. Round-6 re-check (independent re-check 6 of `253ea5a`)

Scope: the round-5 fixes in `253ea5a`. These are R5-D1 (the spectral certificate), R5-D2
(`_check_dt`), R5-D3 (overflow refusal), R5-N1 (error state), the n > 8 restricted-support
vectors, the round-5 addendum text of §20.4, and the cost claims. Worktree `.worktrees/recheck-est6`,
branch `verify/estimation-r6`, from `feat/estimation` at `253ea5a`. Fresh `.venv` built in this
worktree (`uv sync --all-extras --all-groups`). The implementation is not changed. New tests:
`tests/verify_estimation_r6_*.py`; scripts `validation/scripts/r6_*.py`. Every defect gets a
strict xfail naming its ID (`R6-Dk`).

### 21.1 Expectations and pass/fail criteria (written and committed before any check was run)

Before writing this I only **read** the diff of `253ea5a`, §19–§20, `r5_fix_measure.py`, the
module doc, and the noise-covariance and bounded-exact-arithmetic policies. Nothing was executed. Oracles:
* exact rationals for every decision;
* my own PSD oracle: fraction-free Bareiss elimination on integers (every double is an integer
  multiple of η = 2⁻¹⁰⁷⁴) with symmetric pivoting on the largest remaining diagonal. This is a
  different algorithm from the library's unpivoted rational `LDLᵀ`. I cross-check it against
  all principal minors for n ≤ 5;
* the round-5 verifier's classifier (`r5_exact.classify`) for slip rates. It is not the
  implementer's code.

**1. R5-D1, `_spectral_certificate`.**
* 1a *Proof review.* Soundness: `‖sym(M) − P‖₂ ≤ ‖Â‖₂ ≤ ‖Â‖_∞ = r` for symmetric `P` with
  `|M − P| ≤ atol`, then Weyl. Expected: correct. `_exact_psd`: a zero pivot with a non-zero
  remaining row proves indefiniteness, and the Schur complement stays symmetric. Expected:
  correct. *Monotone:* `λ̂` and `‖Ŝ‖_F` come from `M`; `r̂` is a rounded sum of non-negative
  terms, so it is monotone in `atol`. Expected: correct.
* 1b *Soundness, 0 false rejections.* Exactly feasible families built so that the gate opens:
  `P` an integer Gram matrix of rank < n, `M = P + E` with `|E| ≤ atol` exactly, asymmetric
  `M`, and non-scalar, asymmetric `atol`. Also `M` = singular PSD with `atol = 0`; n = 3–30;
  normal and mixed-exponent ranges. Pass: **0** rejections in ≥ 5,000.
* 1c *Exact decision near the threshold.* Matrices with `λ_min(S) = −r(1 + δ)`,
  `|δ|` ∈ [1e-15, 1e-3] on both sides, and `a` on the last double of the threshold (exact
  bisection). Scalar and matrix `atol`, n = 3–30. Pass, for `_spectral_certificate` called
  with the gate open: fires **iff** my oracle says `S + rI` is not PSD (0 disagreements). For
  the public verdict: every case with `λ_min(S) < −r` exactly is rejected (0 slips).
* 1d *The gating assumption.* `err = λ̂ − λ_min(S)` measured exactly: `λ_min` is bracketed by
  bisection on the shift with my exact oracle, to a relative width of 2⁻⁸⁰. Reported in units
  of the gate width `64·n·u·‖Ŝ‖_F`. Adversarial families, n = 3–30:
  - clustered eigenvalues (2–10 equal or within 1e-14), including a cluster at `λ_min`;
  - graded, badly scaled `D C D` with `D` spanning 1e±150, and huge condition numbers;
  - `S` formed from a highly non-normal `M`, `M = S + K` with a large skew part;
  - `S` with entries of mixed sign spanning 2⁻⁵⁰⁰ … 2⁵⁰⁰ relative to `max|S|`;
  - nearly rank-one `S` (`S = μvvᵀ + small`).
  Prediction: `max err` ≤ 0.05 gate widths (LAPACK's backward error is of order `u‖S‖₂`, and
  the gate is 64·n·`‖S‖_F`), so **0** slips are caused by eigensolver error.
  *Predicted proof gap (§20.2 says "up to the rounding of `r̂` … all relatively `O(n·u)`").*
  - `r̂` is formed in M's **unscaled** units as `0.5·atol + 0.5·atolᵀ`. For subnormal `atol`,
    each half rounds with an **absolute** error of up to η/2. A tie such as `0.5·3η` rounds
    to even, i.e. up to 2η, so `r̂` can exceed `2ʲr` by a large relative amount. Once
    multiplied by `2ʲ`, that can be wider than the gate when `M` itself is tiny
    (`‖S‖_F ≲ 2⁻¹⁰²⁷`).
  - In the other direction, the row sum overflows to `inf` when `r > 2¹⁰²⁴`. This can happen
    with `λ_min(S) < −r`, since `‖S‖₂` can reach `n·max|M|`.
  - Expected: both close the gate while `S + rI` is exactly not PSD and `λ̂` is accurate
    (direct reproducer on `_spectral_certificate`).
  - Expected: no **public** slip, because there the min-eigenvector certificate has a wide
    margin. A gate-level failure with no public slip is a **nit** (a wrong proof step). It is a
    defect only if I can construct a public slip.
* 1e *Monotone in M's `atol` (matrix, non-scalar, asymmetric).* For each threshold case: random
  entrywise increases of `atol` (≥ 2,000), plus scalings `t·atol` across the threshold.
  Pass: **0** accepted→rejected transitions.
* 1f *Cost and worst case.* Two predictions.
  - The gate also opens on **feasible** inputs: any exactly singular or nearly singular PSD
    `M` with `atol` below `64u‖S‖_F/n` per row (`atol = 0` included) has `λ̂ ≈ 0 ≤` gate width.
    So the exact `LDLᵀ` runs on ordinary rank-deficient covariances, for example the
    piecewise-white-noise `Q = σ²ggᵀ`.
  - Nothing bounds `n` or the time (no cap, no budget, unlike exact control margins' order ≤ 20). Fraction
    sizes grow with the exponent spread.
  I time `_spectral_certificate` and the public call for n = 15, 30, 60 and 100, normal range
  and with mixed exponents (`D P D`, `D` from 2⁻⁵⁰⁰ to 2⁵⁰⁰). Predicted:
  - n = 30, normal range: 0.05–1 s;
  - n = 30, mixed exponents: 1–60 s;
  - n = 100: tens of seconds or more.
  *Pass/fail:* a defect (against the principle that exact arithmetic has a stated per-call bound) if
  either holds:
  - the exact path has no `n` cap or budget **and** one public call at n ≤ 30 takes > 1 s;
  - growth makes n = 100 take > 10 s.
  Separately I check the claim that the gate never opened on the ESKF's `Q_d`, including a
  configuration with zero bias-noise densities and the `first_order` discretisation.

**2. R5-D2, `_check_dt`.** Expected `ValueError` for:
- huge `int` (`10**400`, `-10**400`, `2**1024`);
- `True`/`False`, `np.True_`;
- `str`, `np.str_`, `bytes`, `np.bytes_`;
- NaN and ±inf (Python and NumPy, including `np.float32`);
- `0.0`, `-0.0`, and negatives;
- `Fraction(10**400)`; `Decimal("NaN")`, `Decimal("sNaN")`, `Decimal("Infinity")` and
  `Decimal("1e400")`.

Expected to be accepted: `np.float16`/`float32`/`float64`/`longdouble` and `np.int8`…`uint64`
when > 0, `Fraction(1, 100)` and `Decimal("0.01")`.

Predicted gaps, since only `str`, `bytes`, `bool` and `np.bool_` are refused by type:
- `bytearray(b"0.01")` and `memoryview(b"0.01")` are accepted, because `float()` parses them;
- a 0-d `np.array(True)` and `np.array("0.01")` are accepted;
- a size-1 array `np.array([0.01])`: NumPy 2.5 makes `float()` of it either an error or a
  `DeprecationWarning`. Under `-W error` the warning would escape as an exception other than
  `ValueError`.

Each accepted non-number is an **observation/nit** (the docstring says "strings and booleans
are refused"). Any exception other than `ValueError` is a **defect**.

**3. R5-D3, overflow refusal in all four discretisations.** A sweep of `Δt` from 1 to the
largest double, plus bisection to the largest `Δt` that still returns, for random `F`, `G`,
`Qc`. Covers `expm_conditioning` "bound" and "exact", with and without `G`. Pass: every call
either returns finite `Φ`, `Q_d`, `atol`, `atol_rigorous` and `atol_estimated`, or raises
`ValueError`. Never `is_rigorous=True` with a non-finite `atol`, and never a SciPy message or
another exception type.
* **Predicted defect.** `van_loan_bounded` checks `e_round` and `e_est` for finiteness, then
  returns `atol = e_round + e_est` **after** the check. When `e_est` is within `e_round` of the
  largest double, the sum is `inf`. I search for this at the boundary `Δt` with `‖E₁₂‖`
  chosen so that `e_round` exceeds half an ulp of the largest double.
* I also check `expm_conditioning="exact"` at the boundary: `expm_cond` runs before the
  finiteness check of `Φ`, so a SciPy `ValueError`, its message, or NaN may leak.
* Under `-W error`, no SciPy `LinAlgWarning` and no RuntimeWarning may escape.

**4. R5-N1.** Every estimation test (the module's own and all `verify_estimation_*`) runs with
`-W error`, and the declared rule runs under `np.errstate(all="raise")` on the round-5
extreme-`atol` and mixed-range inputs. Expected: pass, apart from what item 2 predicts.

**5. n > 8 restricted supports.**
* My own generators (400 matrices each, seed `crc32` of the name, classified by
  `r5_exact.classify`):
  - G1, a hidden small infeasible block: an infeasible principal block of size 3, 5, 6 or 7,
    embedded in a feasible n = 9–20 matrix. The sizes are deliberately not in {2, 4, 8, n−1};
  - G2, Toeplitz/banded `S` with a slightly negative spectrum, n = 9–20;
  - G3, mixed variances: a correlation pattern infeasible on 3–5 coordinates, with variances
    spread over 1e±6, n = 9–20;
  - G4, F2-like but n = 16–30.
  Predicted slip rates of 5–40 %, highest on G1 with block sizes 5–7. Pass: 0 certified-feasible
  matrices rejected, no slip labelled `within_atol`, and 0 monotonicity violations
  (entrywise `atol` increases on every slip and on every rejected case).
* F2: I re-run `r5_fix_measure.py slip`. Expected: 17/276 (6.2 %) and 17/122 exactly.
* The "every k" alternative: patched in a scratch module (not committed). I measure its slip
  rate on G1–G4 and its cost on the VRW-only `Q_d` with my harness. Expected: F2 11/276; on
  my data 30–60 % fewer slips than the adopted set; cost 1.1–1.3× the adopted set on VRW-only.

**6. Noise-covariance policy addendum (§20.4).** Each claim is checked against my measurements. Predicted
inaccuracies:
- "The n ≤ 8 rates are unchanged (0.6–4.2 % on the verifier's F1/F3 …)". F1 and F3 span
  n = 3–12, not n ≤ 8, and F3 changed (16 → 14), so the wording is not accurate;
- "every M with `λ_min(S) < −r` is rejected, provided …" may need the item-1d proof gap;
- "no result is inf/NaN" may be false if the predicted `van_loan_bounded` sum overflow is real.

I also check that the false round-4 bullet is gone from the code, the module doc and §20.4, and
whether it had yet been withdrawn from the earlier round-4 record.

**7. Cost.** My harness compares round 4 (`_linalg.py` at `00c3f86`) with round 5
(`253ea5a`): interleaved, random order per round, min of 9, ≥ 8 rounds, ratios only.
Expected ranges: tactical `Q_d` decision 1.00–1.15× (claimed 1.07×), VRW-only 1.05–1.20×
(1.12×), ESKF step 1.00–1.10× (1.04×).

**8. Regression and gate.** `bash scripts/check.sh` (full) must pass. pytest must report
1,192 plus my new passing tests, and xfails must be the 6 by-design plus my new strict xfails.
No existing test or tolerance may be modified. The R5 verifier's strict xfails, now passing,
are checked to have lost only their markers.

**9. Status rule.** Declared-error check → **numerically verified** if 1b, 1c, 1e and the
public part of 1d pass, and 1f stays within budget. Otherwise it remains **numerically
verified** for soundness, completeness and monotonicity, with the cost defect to fix.
`first_order_bounded` → **numerically verified** if 2 and 3 pass for it.
`van_loan_bounded` stays **numerically verified**, unless 3 finds a non-finite `atol`; then it
gets a scoping fix.

### 21.2 Proof review (item 1a)

* **Soundness of the spectral certificate.** Correct.
  - For symmetric `P` with `|M − P| ≤ atol`, `E = sym(M) − P` has
    `|Eᵢⱼ| ≤ (atolᵢⱼ + atolⱼᵢ)/2 = Âᵢⱼ`.
  - So `‖E‖₂ = max |xᵀEx| ≤ max |x|ᵀÂ|x| = ‖Â‖₂ ≤ ‖Â‖_∞ = r` (`Â` is symmetric and
    non-negative), and Weyl gives `λ_min(sym M) ≥ −r`.
  - `sym(M) + rI` is formed exactly in rationals.
* **`_exact_psd`.** Correct.
  - A negative pivot proves indefiniteness.
  - A zero pivot with a non-zero entry `m[k][j]` gives the negative 2×2 minor
    `0·m[j][j] − m[k][j]²`.
  - The Schur update `m[i][j] −= (m[i][k]/p)·m[k][j]` keeps the trailing block symmetric.
  - Cross-checked against principal minors and against my pivoted Bareiss on 3,500 matrices
    (test `test_my_oracle_and_the_library_agree_with_principal_minors`).
* **Monotone.**
  - `λ̂` and `‖Ŝ‖_F` depend on `M` only.
  - `r̂ = ldexp(max rowsum(fl(0.5·atol) + fl(0.5·atolᵀ)), j)` is a composition of
    monotone roundings of non-negative terms, so it is non-decreasing in every entry of `atol`.
  - The exact condition weakens as `r` grows.
  - **Correct.**
* **The completeness argument of §20.2 has one wrong step (nit R6-N2).** It says "up to the
  rounding of `r̂` … all relatively `O(n·u)`". That holds only in the normal range, because `r̂`
  is formed from the **unscaled** `atol` before `ldexp(·, j)`.
  - *Subnormal `atol`:* `fl(0.5·3η) = 2η` (a tie, rounded to even), so `atol = 3η` gives
    `r̂ = 16η` against the exact `r = 12η`. That is a 33 % relative error, about 10⁶ gate
    widths when `M` is itself tiny.
  - *Near overflow:* the row sum overflows to `inf` when `r > 2¹⁰²⁴`. Yet `λ_min(S) < −r` is
    still possible, since `‖S‖₂ ≤ n·max|M|`.
  - Reproducers: `S = H diag(−3.5, 1000.5, 2000.5, 3000.5) H·η` with `atol = 3η`
    (`λ_min = −14η < −12η`); and `M = −1.5e308·J₄` with `atol = 1e308`. In both,
    `_spectral_certificate` returns None, although `S + rI` is exactly not PSD and `λ̂` is
    exact.
  - **Both are still rejected by the public verdict**, through the min-eigenvector certificate.
    Outside its thin threshold band, that certificate is robust: `|v|ᵀÂ|v| ≤ r‖v‖²`.
  - I did not construct a public slip, so this is a wording/proof nit.
  - Fix: form `r̂` from `ldexp(atol, j)` (exact scaling, then the sums), or state the
    normal-range restriction.

### 21.3 Results

Environment: fresh `.venv` (`uv sync --all-extras --all-groups`); host load 8–10 during the
timings. Every CPU-heavy run was made under the host's shared CPU-job limit. New tests:
`tests/verify_estimation_r6_{noise_cov,discretize}.py` (155 passed, 36 strict xfails). Scripts
(JSON next to them) are in `validation/scripts/`:
- `r6_exact.py` (oracle);
- `r6_gate_error.py`, `r6_eskf_gate.py`, `r6_slip.py`, `r6_cost.py`, `r6_everyk_cost.py`;
- `r6_r5_fix_slip_rerun_results.json` (the implementer's `r5_fix_measure.py slip`, re-run).

| # | Check (pre-registered in §21.1) | Result | Verdict |
|---|---|---|---|
| 1a | Proof review | Sound and monotone (§21.2). The completeness argument's "relatively `O(n·u)`" rounding of `r̂` fails outside the normal range | **pass**; nit R6-N2 |
| 1b | Soundness, gate open on feasible inputs | **0 of 5,000** exactly feasible matrices rejected. The families are integer Gram `P` of rank < n, `M = P + E` with asymmetric `E` and asymmetric matrix `atol` (or `atol = 0`), n = 3–12, normal range and `D P D` with `D` from 2⁻²⁰⁰ to 2²⁰⁰. The gate opened in ≥ 1,500 of each half (asserted). Each witness was checked exactly. Plus 0 rejections among the 546 certified-feasible matrices of item 5 | **pass** |
| 1c | Exact decision near the threshold | `λ_min ≈ −r(1 + δ)`, `δ = ±1e-15 … ±1e-3`, scalar and asymmetric matrix `atol`, n = 3–30, asymmetric `M`. Where the gate was open, `_spectral_certificate` fired **iff** my oracle says `S + rI` is not PSD: **0 disagreements**. **0 public slips** with `λ_min(S) < −r` exactly | **pass** |
| 1d | Gating assumption | `r6_gate_error.py`: 408 adversarial matrices, n = 3–30: clustered (2–10 equal, ±1e-14), graded 1e±150, non-normal `M` (skew part 1e8·‖S‖), mixed-sign exponents 2^±500, near rank-one, Hadamard-flat. The upward error `λ̂ − λ_min`, bracketed exactly, is **below W/16 for every matrix** (largest bin 2⁻⁸·W, in the wide-exponent and flat families) and **0 reach W**. At the exact last-double threshold (166 cases, n ≤ 12): **0 not rejected**. Note: the graded family gave only 2 threshold cases (the bisection bracket rarely applied there). The non-normal attack is moot: `fl(Mᵢⱼ + Mⱼᵢ)` is exact by Sterbenz when the skew part dominates. The stated assumption is honest, and in practice it has a margin of ≥ 16×. The rounding of `r̂` is a separate gap (R6-N2) | **pass** (public); nit R6-N2 |
| 1e | Monotone in asymmetric matrix `atol` | 2,400 entrywise increases and 80 geometric sweeps `t·atol`, t = 0.1–10, across the threshold: **0 accepted→rejected**. Plus 4,800 random checks in item 5: 0 | **pass** |
| 1f | Cost and worst case | **Fail (R6-D5)**. The gate also opens on feasible, near-singular inputs, and nothing bounds `n` or the time. Public `check_noise_covariance`, one call: dense `M` with full mantissas and exponents over 2^±500, shifted to `λ_min ≈ 0`, `atol = 0`, feasible (`within_atol`) takes **4.6–5.1 s at n = 30** and **34.8 s at n = 45** (≈ n⁵), almost all of it in `_exact_psd`. Milder inputs: rank-deficient Gram matrices with wide exponents take 0.53 s (n = 30); congruence-scaled `D P D` takes 0.024 s (n = 30) and 1.45 s (n = 100). **Also (R6-D4):** with the ESKF's `discretization="first_order"`, the gate opens on **every** step (200/200 for tactical and VRW-only, margin 0.031 W; `Q_d` has exactly zero position rows). See item 7 for the cost | **fail** (R6-D4, R6-D5) |
| 2 | `_check_dt` | `ValueError` (default filter and `-W error`) for all 30 values × 4 functions: `10**400`, `-10**400`, `2**1024`, `True`, `False`, `np.True_`, `str`, `np.str_`, `bytes`, `np.bytes_`, NaN/±inf (Python, `np.float32`), `0.0`, `-0.0`, `np.float64(-0.0)`, negatives, `Fraction(10**400)`, `Decimal` NaN/sNaN/Infinity/1e400, `1j`, `None`, lists and `timedelta64`. Accepted, as predicted: `np.float16`/`32`/`64`/`longdouble`, `np.int8`, `np.uint64`, `Fraction(1, 100)`, `Decimal("0.01")`, `10**300`. **Defect R6-D3:** a NumPy complex `Δt` (`np.complex128(0.01 + 0.5j)`) is **accepted**: `float()` discards the imaginary part with a `ComplexWarning`, and under `-W error` that warning escapes instead of `ValueError`. **Nit R6-N1:** `bytearray(b"0.01")`, `memoryview(b"0.01")`, a 0-d `np.array(True)` and `np.array("0.01")` are accepted (only `str`, `bytes`, `bool` and `np.bool_` are refused by type) | **pass** for R5-D2; R6-D3, R6-N1 |
| 3 | Overflow refusal, all four | `first_order`, `first_order_bounded`: finite or `ValueError` everywhere, up to the largest double. The Van Loan pair has three findings. **R6-D1:** `van_loan_bounded([[1]], [[3.0454157328279324e-14]], 370.129543405548)` returns **`atol = inf`**. `e_est` is the largest double and `e_round = 2.1e292`; both parts pass the finiteness check, and `atol = e_round + e_est` is summed after it (with a RuntimeWarning). `is_rigorous` is False, so no "rigorous" `atol` is infinite. **R6-D2:** `expm_conditioning="exact"` with `FΔt` finite but `expm` overflowing leaks SciPy's `"array must not contain infs or NaNs"` (from `expm_cond`, which runs before the check) at Δt = 1e100 … 1e307. At Δt = 1.7e308 it raises **`OverflowError`** from `expm_frechet`. §20.1 says this path now raises the overflow error; that holds only when `FΔt` itself is infinite. **R6-D6 (pre-existing, exposed by the "finite or refuse" contract):** `scipy.linalg.expm` far outside its range is unreliable. `van_loan(0.001·I₂, I₂, 1e60)` runs **101 s** before refusing, and `van_loan_bounded` calls `expm` before its `‖FΔt‖ > 700` check, so it runs as long. `van_loan([[0.5, 1], [−1, 0.5]], I, 1e100)` returns a **finite, wrong** `Φ = −I`, `Q_d = 0` with no warning, though the true `Φ` overflows. The `rng(1)` 3×3 case gives `Q_d` with eigenvalue −8.3e-13. The ESKF uses `van_loan_bounded`, which refuses the garbage case after the slow `expm`. Within `‖MΔt‖ ≲ 1e8` (25 random models per function, bisection to the boundary, `-W error`) every Van Loan return is finite and correct in kind | **fail** (R6-D1, R6-D2, R6-D6; low) |
| 4 | R5-N1, warnings as errors | `pytest -W error -m "not slow"` on every estimation test file (the module's and all `verify_estimation_*`, without r6): **1,132 passed, 4 xfailed** (by design). My r6 files run under `warnings.simplefilter("error")` where relevant. The declared rule raised nothing under `-W error`. Apart from items 2 and 3 (`ComplexWarning`, and the R6-D1 RuntimeWarning in `van_loan_bounded`), no warning escapes | **pass** |
| 5 | n > 8 restricted supports | My generators, 400 each, classified by `r5_exact`; see §21.4. **0** certified-feasible rejected (546), **0** slips labelled `within_atol`, **0** monotonicity violations (4,800 checks). F2 re-run with the implementer's script: **17/276, 17/122** exactly, and every family identical to `r5_fix_slip_results.json` | **pass**; rates in §21.4 |
| 6 | Policy addendum §20.4 | See §21.5 | partly inaccurate |
| 7 | Cost | My harness, 10 rounds, load 8.0–8.5. Decision on tactical `Q_d`: **1.08×** (1.05–1.20), +0.011 ms. VRW-only: **1.12×** (1.08–1.22), +0.017 ms. ESKF step, Van Loan: **1.05×** (1.03–1.09), +0.013 ms. All three claims (1.07×, 1.12×, 1.04×) reproduce. **Not in §20:** with `discretization="first_order"` the decision costs **10.2×** (9.7–10.4) and a full ESKF step **6.0×** (5.9–6.2), **+1.13 ms per step** (R6-D4) | **pass** for the claims; R6-D4 |
| 8 | Regression | The R5 verifier's 9 former strict xfails lost only their markers; `verify_estimation_r5_noise_cov.py` also changed its `ruff: noqa` header (RUF001 dropped, lint only). No other test body or tolerance changed. Gate: §21.8 | **pass** |

**Pre-registered expectations that missed, and harness corrections.**
* 1d: the subnormal/overflow gate gap exists as predicted. The public verdict is unaffected in
  every case I built.
* 1f: congruence-scaled matrices (`D P D`) are cheap, because the exponent spread factors out
  of the elimination. The blowup needs entrywise-independent exponents. The worst case was
  5 s at n = 30, inside my predicted 1–60 s.
* 3: not predicted. These are the SciPy `expm` failure modes (R6-D6) and the non-monotone
  refusal in `Δt`: `van_loan` refuses at 1e60 but returns at 1e80–1e100 (the garbage case).
* Harness corrections, made before any result was used:
  - (a) In 1b, `fl(P + E)` could round outside `atol`, so the witness failed my exact check.
    I now widen `atol` to the exact `|M − P|`, rounded up.
  - (b) In 1e, the entrywise jitter of `atol` moved the threshold crossing out of the planned
    `t ∈ [0.9, 1.1]` window (2 flips), so I widened it to a geometric 0.1–10.
  - (c) The first item-3 sweep was killed by my 900 s timeout: it was stuck in SciPy's `expm`
    (R6-D6). For the Van Loan pair the sweep now keeps `‖MΔt‖ ≲ 1e8`, and R6-D6 has its own
    reproducers (run in a subprocess with a 20 s timeout).
  - (d) An all-zero random draw has no eigenvalue to gate on; it is skipped in the gate count
    only.
  - (e) 1b now has 2,500 cases per half, to meet the pre-registered ≥ 5,000.
  - Two probe scripts had harness bugs before use: int64 overflow in a bisection midpoint, and
    a float Gram matrix that was not exactly PSD (my `atol = 0` probe correctly rejected it).
    Both were fixed before any number was recorded.

### 21.4 n > 8 slip rates on new generators (`r6_slip.py`, 400 matrices each)

"Gray" means `c ≤` the support size of the infeasibility (`b`, `n` or `k`).

| family | certified infeasible | slips, adopted `k ∈ {2,4,8,n−1}` | gray-zone slips | slips, every `k` | certified feasible (rejected) | undecided |
|---|---|---|---|---|---|---|
| G1 hidden block `b ∈ {3,5,6,7}`, n = 9–20 | 259 | 7 (2.7 %) | 7/100 | 6 (2.3 %) | 140 (0) | 1 |
| G2 banded Toeplitz, n = 9–20 | 279 | 13 (4.7 %) | 13/143 (9.1 %) | 7 (2.5 %) | 118 (0) | 3 |
| G3 mixed variances 1e±6, n = 9–20 | 239 | 6 (2.5 %) | 4/77 | 6 (2.5 %) | 159 (0) | 2 |
| **G4 F2-like, n = 16–30** | 269 | **22 (8.2 %)** | **22/121 (18.2 %)** | **9 (3.3 %)** | 129 (0) | 2 |
| total | 1,046 | 48 (4.6 %) | | 28 (2.7 %) | 546 (0) | 8 |

* The 6.2 % F2 figure reproduces exactly. On my data the adopted set gives 2.5–4.7 % for
  n ≤ 20, but **8.2 % for n = 16–30**. The fixed set `{2, 4, 8, n−1}` leaves the gap
  9 … n−2, which grows with `n`. The documented "about 6 % overall and 14 % in the gray zone"
  for n > 8 is therefore n-dependent; it rests only on n = 9–15.
* G1 (hidden blocks of sizes outside the set) is *not* the worst. The S eigenvector, nearly
  supported on the block, already pays only a block-sized `|v|ᵀatol|v|`.
* **"Every k"** removes 42 % of my slips (48 → 28) and 59 % on G4. Its cost against the
  adopted set (`r6_everyk_cost.py`, 8 rounds, load 9.3) is **1.10×** (1.01–1.13) on VRW-only
  `Q_d` and 1.00× on tactical, about +0.02 ms per VRW-only decision. That is consistent with
  the implementer's 1.21× of round 4 (1.12 × 1.10 = 1.23).
* Recommendation (not blocking): use every `k`, or a geometric `k` set that grows with `n`.
  Otherwise document the rate as n-dependent (8 % at n = 16–30).

### 21.5 Noise-covariance policy addendum (§20.4): verdict on the text

| Claim in §20.4 | Measured | Accurate? |
|---|---|---|
| The round-4 claim was false near the threshold (29/400 at the last double, up to 2,004 ulps) | as in §19 | yes |
| New certificate `sym(M) + rI` not PSD, exact `LDLᵀ`, `r` = largest row sum of `(atol + atolᵀ)/2`; `‖sym(M) − P‖₂ ≤ r` proves infeasibility | proof checked (§21.2); 0 false rejections in 5,000 + 546 | yes |
| "It runs only when the computed `λ_min + r ≤ 64·n·u·‖S‖_F` … the verdict stays monotone" | monotone in 7,200 checks | yes. Wording: the *gate quantity* grows with `atol`, so the gate closes; "the gate grows with `atol`" reads backwards |
| "Every `M` with `λ_min(S) < −r` is rejected, **provided** the computed `λ_min` exceeds the exact one by less than the gate width; assumed, not proven" | 0 public slips; the measured eigensolver error is < W/16 | yes for the verdict. The mechanism also needs `r̂` to round relatively; outside the normal range it does not (R6-N2) |
| "On the ESKF's `Q_d` the gate never opened (≥ 1.1e5 gate widths)" | Van Loan: 1.14e5 and 9.2e5, reproduced. **`discretization="first_order"`: opens on 100 % of steps** | **no**. It must be scoped to Van Loan, and R6-D4 fixed or documented |
| n > 8: 17/276 (6.2 %), 17/122 (13.9 %) | reproduced exactly | yes, for n = 9–15. 8.2 % at n = 16–30 (§21.4) |
| "The n ≤ 8 rates are unchanged (0.6–4.2 % on the verifier's F1/F3 …)" | F1 and F3 span **n = 3–12**, not n ≤ 8, and F3 changed (16 → 14 slips) | **no**. Say "on F1/F3 (n = 3–12) 0.6 % and 4.2 % (F3 was 4.7 %)" |
| "Every slip is `not_excluded`; no feasible matrix is rejected" | 0 / 0 on all of mine | yes |
| Δt: `_check_dt` turns `OverflowError` into `ValueError` and rejects `bool`, `str`, `bytes` | yes | yes. But NumPy complex scalars are accepted (R6-D3), and bytes-like / 0-d arrays too (R6-N1) |
| "Every discretisation raises `ValueError` when `Φ`, `Q_d` or the bound overflows, so no result is inf/NaN and no 'rigorous' `atol` is infinite" | `van_loan_bounded` can return `atol = inf` (R6-D1); `expm_conditioning="exact"` leaks SciPy's message and `OverflowError` (R6-D2); `van_loan` can return finite garbage (R6-D6) | **no** for "no result is inf/NaN"; yes for "no rigorous `atol` is infinite" |
| Warnings: declared rule under `np.errstate(all="ignore")` | `-W error`: 1,132 passed | yes |
| Cost 1.07× / 1.12× / 1.04× | 1.08× / 1.12× / 1.05× | yes for Van Loan. Missing: **first_order ESKF 6.0× per step** (R6-D4) |

**False round-4 bullet.** It is gone from the code (`check_noise_covariance` and
`_test_vectors` docstrings) and from `docs/modules/estimation.md`. §20.4 correctly instructs
deleting it. It **still stood in the earlier round-4 record** (the
bullet "With scalar `atol = a`, every `M` with `λ_min(S) < −n·a` is rejected."). The
maintainer must delete it when porting §20.4; I did not edit the file.

**Verdict on the text:** not ready to port as written. Four corrections are needed:
- scope the ESKF gate sentence to Van Loan;
- fix the "n ≤ 8" label;
- replace "no result is inf/NaN" with what holds after R6-D1/D2/D6 are fixed;
- add the first-order cost.

The R6-N2 caveat is optional.

### 21.6 Defects of this re-check

| ID | Severity | Defect | Reproducer (strict xfail) | New / pre-existing | Suggested fix |
|---|---|---|---|---|---|
| R6-D4 | **medium** (cost; supported configuration) | With `GnssInsEskf(..., discretization="first_order")` the spectral gate opens on every IMU step. `Q_d` has exactly zero position rows, so `λ̂ ≈ 0`, and the `atol` of `first_order_bounded` is tight. Each step runs a 15×15 rational `LDLᵀ`: the decision is 10.2× and the step **6.0× round 4 (+1.13 ms)**. §20 measured Van Loan only | `verify_estimation_r6_noise_cov.py::test_spectral_gate_stays_closed_on_first_order_eskf_steps` | new (round 5) | Either (a) add a cheap rigorous floating-point PSD screen of `S + rI` (a Cholesky with a proven backward-error margin, e.g. Rump's `isspd`) and reach the rational `LDLᵀ` only when the screen fails; or (b) remove the rows and columns that are exactly zero in `sym(M)`, which are exactly decoupled in `S + rI` with pivot `r ≥ 0`, before computing the gate and the exact test. Measured for (b): on the reduced first-order `Q_d` the gate margin is ≥ 9.75e4 W (tactical) and ≥ 1.35e11 W (VRW-only), 50 states each, so the gate stays closed |
| R6-D5 | low–medium (cost; bounded-exact principle) | The exact path has no `n` cap and no budget. A feasible, near-singular `M` with entrywise-independent exponents (2^±500) takes **5 s at n = 30** and **35 s at n = 45** in one public call | `::test_one_declared_check_at_n30_takes_under_a_second` | new (round 5) | Cap the exact spectral test (e.g. n ≤ 20, as in exact control margins), or give it a bit-size budget. Above the cap, fall back to "no spectral certificate" (sound: fewer rejections), and document it |
| R6-D1 | low | `van_loan_bounded` returns `atol = e_round + e_est = inf`. The finiteness check covers the parts, not the sum, and a RuntimeWarning is emitted | `verify_estimation_r6_discretize.py::test_van_loan_bounded_atol_is_finite_at_its_overflow_boundary` | new (round-5 check placement) | Form `atol` inside the `errstate` block and include it in `_finite_or_raise` |
| R6-D2 | low | `van_loan_bounded(expm_conditioning="exact")`: `expm_cond(md)` runs before the finiteness check of `Φ`. With `FΔt` finite but `expm` overflowing, SciPy's `"array must not contain infs or NaNs"` leaks (1e100 … 1e307), and at 1.7e308 an `OverflowError` | `::test_exact_conditioning_reports_the_overflow_error_not_scipys` (×3), `::test_exact_conditioning_never_raises_overflow_error` | new (round-5 claim) / pre-existing behaviour | Check `Φ`, `E₁₂` finite before `expm_cond`; catch `OverflowError` around it |
| R6-D3 | low | A NumPy complex `Δt` is accepted (imaginary part discarded, `ComplexWarning`). Under `-W error` the warning escapes instead of `ValueError` | `::test_numpy_complex_dt_raises_value_error` (×8) | new (round-5 type check) | Refuse `complex`/`np.complexfloating` by type, or require `numbers.Real` and exclude `bool` |
| R6-D6 | low (absurd `Δt`; pre-existing) | `scipy.linalg.expm` far outside its range is called unguarded. `van_loan(0.001·I₂, I₂, 1e60)` takes 101 s, and `van_loan_bounded` is just as slow because its `‖FΔt‖ > 700` check comes after `expm`. `van_loan([[0.5, 1], [−1, 0.5]], I, 1e100)` returns a finite, wrong `Φ = −I`, `Q_d = 0`. The "finite or `ValueError`" contract holds literally, but finite does not mean correct | `::test_huge_dt_is_refused_quickly` (×2), `::test_van_loan_refuses_a_growing_model_at_huge_dt` | pre-existing; exposed by R5-D3's contract | Refuse before `expm` when `‖MΔt‖₁` makes the scaling exponent unreasonable (e.g. `> 2⁶⁰`), and move `_frechet_norm_bound`'s range check before `expm` |
| R6-N1 | nit | `bytearray`, `memoryview`, 0-d `np.array(True)` and `np.array("0.01")` pass `_check_dt` | `::test_bytes_like_and_0d_bool_or_str_dt_are_refused` (×16) | new | Same fix as R6-D3 (`numbers.Real` check on `np.asarray(dt).item()` with `ndim == 0`) |
| R6-N2 | nit (proof step; no verdict effect found) | `r̂` is formed from the unscaled `atol`. Subnormal ties round up (`0.5·3η → 2η`), and the row sum overflows past 2¹⁰²⁴, so the gate can stay closed though `S + rI` is exactly not PSD and `λ̂` is exact. The public verdict still rejects (min-eigenvector certificate) | `verify_estimation_r6_noise_cov.py::test_spectral_certificate_fires_when_lambda_hat_is_exact` (×2) | new | `r̂ = max rowsum(sym(ldexp(atol, j)))` (exact scaling first), or scope the sentence to the normal range |

Observation (not a defect): for a **stable** `F`, `van_loan` refuses a `Δt` whose true `Φ`
and `Q_d` are finite (e.g. `F = −1`, `Δt = 1e100`). The Van Loan block `e^{−FΔt}`
overflows, and the message says "the result overflows". A refusal is acceptable; the
message could say "the Van Loan method overflows".

### 21.7 Recommended status

| Component | Recommended status |
|---|---|
| declared-error check (`check_noise_covariance` with `atol`) | **numerically verified for soundness, completeness and monotonicity**. There are 0 false rejections in 5,546 exactly feasible or certified-feasible matrices, 0 monotonicity violations in 7,200 checks, and 0 disagreements of the spectral certificate with an independent exact oracle. The eigensolver assumption holds with a ≥ 16× margin on 408 adversarial matrices up to n = 30. Before it is labelled without qualification, **fix R6-D4** (first-order ESKF cost) **and R6-D5** (unbounded exact work). These are cost defects, not correctness defects |
| `first_order_bounded` | **numerically verified**. `Δt` validation is complete for real inputs; the overflow refusal is complete (finite or `ValueError`, up to the largest double, `is_rigorous` never with a non-finite `atol`). R6-D3 and R6-N1 are input-type gaps shared by all four functions |
| `van_loan_bounded` | stays **numerically verified** for `‖MΔt‖ ≲ 1e8` (every realistic step). Fix R6-D1, R6-D2 and R6-D6 (all at absurd `Δt`), or scope the "finite or refuse" claim to that range |
| ESKF transactional steps, N1–N3, UKF α, `_frechet_norm_bound` | unchanged: **numerically verified** |

### 21.8 Merge recommendation for PR #21

**Merge after small fixes.** None of the findings is a false certificate, a rejection of a
feasible matrix, a `within_atol` label on an infeasible matrix, or a non-monotone verdict.

Required before merge:
- **R6-D4**, a 6× per-step cost on the first-order ESKF. A rigorous float PSD screen before
  the rational `LDLᵀ` (or exact handling of zero rows) should restore ≈ 1.0×;
- **R6-D5**, an `n` cap or budget on the exact spectral test (bounded exact-arithmetic principle);
- the **§20.4 text corrections** of §21.5, plus withdrawing the false round-4 bullet.

Small, can go with them: R6-D1 (move the sum into the check), R6-D2, R6-D3, R6-D6 (guard
`expm`'s range), R6-N1, R6-N2. Optional: every `k` for n > 8 (§21.4).

**Gate** (`bash scripts/check.sh`, full, under the host's shared CPU-job limit, on `141b4ac`): all checks passed
(cargo fmt, clippy, test, ruff, pytest, cargo deny, licences, notices, pip-audit).
- pytest: **1,347 passed, 42 xfailed** (1,044 s).
- 1,347 = 1,192 (round 5) + 155 new passing tests.
- 42 = the 6 by-design strict xfails + 36 new strict xfails:
  - R6-D1;
  - R6-D2 ×4;
  - R6-D3 ×8;
  - R6-D4;
  - R6-D5;
  - R6-D6 ×3;
  - R6-N1 ×16;
  - R6-N2 ×2.
- No existing test or tolerance was modified.
- After the gate, only report text (§21.2–§21.8) and `validation/scripts/r6_everyk_cost.py`
  with its JSON were added. That script is not collected by pytest, and it is ruff-clean.


## 22. Implementer resolution of §21 (round 6)

The verifier's branch `verify/estimation-r6` (`33eebe8`) was merged unchanged into
`feat/estimation` as a fast-forward. It brought §21, `tests/verify_estimation_r6_*.py`
(36 strict xfails) and `validation/scripts/r6_*.py`.

* Each strict xfail that a fix makes pass lost only its marker. No verifier test body or
  tolerance was changed.
* The corrected rounds 5–6 noise-covariance policy addendum is in §22.7 (replacing §20.4; the
  false round-4 bullet is withdrawn).
* Measurements: `validation/scripts/r6_fix_measure.py` (modes `gate`, `slip`, `cost`,
  `budget`, `calib`; JSON next to it).

### 22.1 Defect → fix → test

| ID | Fix | Test(s) (all pass) |
|---|---|---|
| R6-D4 | Rows of `sym(M)` that are exactly zero (`Mᵢⱼ = −Mⱼᵢ` for all `j`) are removed before the exact test. They are decoupled in `S + rI`, with pivot `r ≥ 0`, so PSD-ness is unchanged. The gate is checked on `S` (its `λ̂` is reused, at no cost) and, only if that opens, again on the reduced matrix; both must open (§22.3) | `verify_estimation_r6_noise_cov.py::test_spectral_gate_stays_closed_on_first_order_eskf_steps` (xfail removed); `test_estimation_noise_cov_declared.py::test_zero_rows_are_removed_exactly_from_the_spectral_test` (200 embeddings with zero and skew rows: fires iff `S + rI` is exactly not PSD by principal minors) |
| R6-D5 | (a) `_exact_psd` is now fraction-free Bareiss elimination on integers (one common denominator, then exact integer divisions; same decisions). It is about 7× faster on the verifier's n = 30 case: 0.70 s instead of 4.6–5.1 s (§21). (b) A per-call **exact-work budget** (`_EXACT_BUDGET` = 1e10 units, about 0.7 s), decided before any exact work from `M` alone (§22.2). Above it the test is skipped and the acceptance is flagged `NoiseCovarianceInfo.spectral_test = "over_budget"`. A rounded `r` is flagged `"rounded"`. Every n ≤ 20 input is always within budget | `::test_one_declared_check_at_n30_takes_under_a_second` (xfail removed: the exact path runs once, 0.70 s); `test_exact_psd_matches_principal_minors_on_general_rationals` (1,500 rational matrices with non-dyadic denominators); `::test_bits_allowed_covers_every_input_up_to_n20`; `::test_over_budget_is_skipped_quickly_and_flagged`; `::test_rounded_r_is_sound_flagged_and_monotone`; `::test_strict_rule_reports_no_spectral_test` |
| R6-N2 | `r̂` is the largest row sum of `fl(½·2ʲatol) + fl(½·2ʲatolᵀ)`, formed from the exactly scaled `2ʲatol` | `::test_spectral_certificate_fires_when_lambda_hat_is_exact` (×2, xfail removed); `test_spectral_gate_uses_the_scaled_atol` |
| R6-D1 | `atol = e_round + e_est` is formed inside the `errstate` block. If it rounds past the largest double while both parts are finite, it is **saturated** at the largest double, and `estimate` says so (§22.4) | `verify_estimation_r6_discretize.py::test_van_loan_bounded_atol_is_finite_at_its_overflow_boundary` (xfail removed); the verifier's companion `::test_van_loan_bounded_r6_d1_case_parts_are_as_described` still passes; `test_saturated_atol_is_labelled` (under `warnings` as errors) |
| R6-D2 | `van_loan_bounded(expm_conditioning="exact")` checks `Φ` and `E₁₂` before `expm_cond`. SciPy's `OverflowError`/`ValueError` from `expm_cond` become the documented overflow `ValueError`. The range guard below also refuses Δt ≥ 1e100 for this model before `expm` | `::test_exact_conditioning_reports_the_overflow_error_not_scipys` (×3) and `::test_exact_conditioning_never_raises_overflow_error` (xfails removed) |
| R6-D3, R6-N1 | `_check_dt` accepts only real numbers: `numbers.Real` (Python/NumPy ints and floats, `Fraction`) or `Decimal`, but not `bool`/`np.bool_`. A 0-d array counts as its element. Complex (NumPy's included), strings, bytes-like and boolean values are refused by type | `::test_numpy_complex_dt_raises_value_error` (×8) and `::test_bytes_like_and_0d_bool_or_str_dt_are_refused` (×16) (xfails removed); the verifier's 30 refused and 9 accepted values still pass; `test_real_dt_types_are_accepted` (4 functions × 4 types) |
| R6-D6 | `van_loan` and `van_loan_bounded` refuse `‖F·Δt‖₁ > 2⁴³` **before** `expm` (§22.4). `van_loan_bounded` also runs its `‖FΔt‖ ≤ 700` cheap-estimate check before `expm` | `::test_huge_dt_is_refused_quickly` (×2) and `::test_van_loan_refuses_a_growing_model_at_huge_dt` (xfails removed: `Φ = −I` is no longer returned); `test_expm_range_guard` (×2: refused in < 1 s above, returns below; `F = 0` with `WΔt = 1e200` exact) |
| n > 8 | Restricted supports for every `k = 2 … n−1` (maintainer's decision), still only from the most negative correlation-form eigenvector | `test_restricted_support_vectors_for_large_n` (updated to the every-`k` design: nested, distinct supports in `2 … n−1`); slip rates in §22.5 |

Found while fixing (not in §21): with the R6-N2 overflow case, the certificate's message called
`float(r)` on `r = 4e308`, which raised `OverflowError`. The message now formats such an `r` as
a power of two. This path was unreachable in round 5, because `r̂` overflowed and closed the
gate.

### 22.2 The exact-work budget (R6-D5)

*Algorithm.* `S + rI` (or a reduced copy) is rational with power-of-two denominators. It is
multiplied by the common denominator and divided by the common gcd, which is a positive scalar
congruence. It is then eliminated by Bareiss' fraction-free scheme without pivoting:
`zᵢⱼ ← (p·zᵢⱼ − zᵢₖ·zₖⱼ)/p_prev`, where every division is exact because each entry is a minor.
- The pivots are the leading principal minors, so `Dₖ = pₖ/p_prev` has the sign of `pₖ`.
- A negative pivot proves indefiniteness.
- A zero pivot with a non-zero row proves it too (a negative 2×2 minor).
- A zero pivot with a zero row is a decoupled zero row of the Schur complement. It is dropped,
  and the elimination continues with the same `p_prev`. The remaining entries are minors that
  do not involve it, so the divisions stay exact.

*Cost bound.* By Hadamard's bound the step-`k` entries have at most about
`(k+1)(B + log₂n)` bits, where `B` is the integers' bit spread. A `b`-bit product costs about
`b^1.585`. So `_bareiss_work(n, B) = Σₖ (n−k)(n−k+1)/2 · (k(B + log₂n))^1.585`. Measured
(`calib`, dense dominant-diagonal integer matrices, run to the end):

| n | B | time (s) | units | s per unit |
|---|---|---|---|---|
| 10 | 2,150 | 0.014 | 2.13e+08 | 6.48e-11 |
| 20 | 2,150 | 0.320 | 4.65e+09 | 6.89e-11 |
| 25 | 1,500 | 0.497 | 7.17e+09 | 6.93e-11 |
| 30 | 1,055 | 0.678 | 9.36e+09 | 7.24e-11 |
| 40 | 500 | 0.776 | 1.07e+10 | 7.28e-11 |
| 45 | 1,055 | 4.241 | 5.88e+10 | 7.22e-11 |
| 60 | 200 | 1.172 | 1.62e+10 | 7.25e-11 |
| 100 | 60 | 1.834 | 2.79e+10 | 6.57e-11 |

*Budget.* `_EXACT_BUDGET = 1e10` units, about 0.7 s. `_bits_allowed(n)` is the largest `B`
within it:
- 8,191 for n = 10;
- 3,488 for n = 20 (a binary64 matrix spans at most about 2,110 bits, so every n ≤ 20 input
  is exact, consistent with the exact control-margin limit of 20);
- 1,100 for n = 30;
- 480 for n = 40;
- 146 for n = 60;
- 59 for n = 80.

*Decision from `M` alone (monotonicity).* When the gate is open:
- the spread of `S` is measured from its lowest set bit to `2n·max|Sᵢⱼ|`, an upper bound of
  `max(|Sᵢⱼ|, r)` whenever the gate is open (then `r ≲ ‖S‖₂ ≤ n·max|Sᵢⱼ|`);
- if that spread exceeds `_bits_allowed(n)`, the test is skipped (`"over_budget"`);
- otherwise `r` is rounded **up** to the grid `2^g` that the budget allows (`g` from `M`).
  `S + r′I` not PSD with `r′ ≥ r` is a stronger, valid certificate. If rounding changed `r`,
  the status is `"rounded"`; it covers `λ_min(S) < −r′`, with `r′ − r < 2^g ≈ 2^−B·max|S|`.

Each of the three conditions (gate open, within budget, `S + r′I` not PSD) only weakens as
`atol` grows, since `r′` is non-decreasing in `r`. So the verdict stays monotone. The
fallback only removes rejections, so it stays sound.

*Is the budget shared?* It is the per-call budget of the only super-quadratic exact step. The
other exact steps are each `O(n²)` rational operations on bounded numbers: the asymmetry
fallbacks, the exact 2×2 decisions, and the exact quadratic slack of a test vector whose
float margin cannot decide. They are not counted. Measured worst cases are in the table below.

*Worst case against the budget* (`budget`: one public `check_noise_covariance` call on the
verifier's worst kind of input, at the largest exponent spread the budget allows for each `n`;
draws until 3 are accepted; the time is the maximum over **all** draws, accepted or rejected):

| n | bits allowed | spread used | max time per call | outcomes |
|---|---|---|---|---|
| 10 | 8,191 | 2^±1000 (binary64 limit) | 0.014 s | 3 exact, 10 rejected |
| 20 | 3,488 | 2^±1000 | 0.30 s | 3 exact, 6 rejected |
| 30 | 1,100 | 2^±513 | 0.72 s | 3 exact, 6 rejected |
| 40 | 480 | 2^±202 | 0.67 s | 3 exact, 2 rejected |
| 60 | 146 | 2^±35 | 0.49 s | 3 exact, 1 rejected |
| 80 | 59 | none | 0.06 s | 3 `over_budget`, 5 rejected |
| verifier's n = 30, 2^±500 | | | **0.70 s** (was 4.6–5.1 s) | exact |
| verifier's n = 45, 2^±500 | | | **0.12 s** (was 34.8 s) | `over_budget` |

No call within budget exceeded 0.73 s.

### 22.3 The ESKF's `Q_d` (R6-D4)

`gate` mode: the round-6 verifier's inputs (`r6_eskf_gate.cases`, 200 random states each). The
margin is `(λ̂ + r̂)/W`; the gate opens iff it is ≤ 1 on `S` and on the reduced matrix.

| case | zero rows removed | min margin | gate opened | exact `LDLᵀ` runs | `spectral_test` | decision |
|---|---|---|---|---|---|---|
| tactical, Van Loan, Δt = 0.01 | 0 | 1.14e5 | 0/200 | 0 | closed ×200 | `within_atol` ×200 |
| VRW-only, Van Loan, Δt = 1 | 4–6 | 6.0e8 | 0/200 | 0 | closed ×200 | `within_atol` ×200 |
| tactical, first order, Δt = 0.01 | 3 | 7.8e4 | 0/200 | 0 | closed ×200 | `within_atol` ×200 |
| VRW-only, first order, Δt = 1 | 9 | 5.4e10 | 0/200 | 0 | closed ×200 | `within_atol` ×200 |
| VRW-only, first order, Δt = 0.01 | 9 | 5.4e10 | 0/200 | 0 | closed ×200 | `within_atol` ×200 |

Before round 6 the first-order gate opened on 200/200 at margin 0.031 (§21.3, item 1f).

### 22.4 Discretisation at absurd Δt (R6-D1, R6-D2, R6-D6)

*Range guard (R6-D6).* The relative condition number of the matrix exponential at `A` is at
least `‖A‖₂` (Van Loan 1977; Higham, *Functions of Matrices*, 2008, §10.2). The input
`fl(FΔt)` carries a relative rounding `u` per entry, so its rounding alone can change `Φ` by
about `u·‖FΔt‖` relative. At `‖FΔt‖₁ = 2⁴³ ≈ 8.8e12` that is `2⁻¹⁰ ≈ 0.1 %`. Above that,
`van_loan` and `van_loan_bounded` refuse with `ValueError` ("the result overflows or loses all
accuracy …") **before** calling `expm`.
- The verifier's reproducers are far beyond the limit: `‖FΔt‖ ≈ 1e57` (101 s) and `≈ 1e100`
  (`Φ = −I`).
- Its sweep (`‖MΔt‖ ≲ 1e8`, every return correct) is far inside.
- Only `F` is limited: `W·Δt` enters `exp(M)` linearly, and for `F = 0`,
  `exp(M) = [[I, WΔt], [0, I]]` is exact for any finite `WΔt` (tested at `WΔt = 1e200`).

*R6-D1 (judgement call).* The verifier's suggested fix, "include the sum in
`_finite_or_raise`", would make `van_loan_bounded` raise for the reproducer. That contradicts
its own passing companion test `test_van_loan_bounded_r6_d1_case_parts_are_as_described`,
which requires the call to return with `atol_estimated` equal to the largest double. The
exact sum exceeds the largest double, so the only behaviour that satisfies both tests is to
saturate `atol` at the largest double.
- This keeps the rigorous part whole: `e_round ≤` the largest double, tested.
- It truncates only the non-rigorous estimate, by under `2.1e292`, about `1.2e-16` relative.
- `estimate` gains "; atol saturated at the largest double (estimate truncated)".
- `is_rigorous` is False there, as before.

If the maintainer prefers a refusal, that companion test must change; I did not change it.

*R6-D2.* `Φ` and `E₁₂` are checked before `expm_cond`, and its `OverflowError`/`ValueError`
are mapped to the overflow `ValueError`. With the range guard, the verifier's 1e100–1.7e308
cases are refused before `expm`.

### 22.5 Slip rates with every `k` (n > 8)

`slip` mode: the round-5 verifier's harness (F1–F3, 400 matrices each, and the implementer's
three round-4 families, classified by `r5_exact`) and the round-6 verifier's G1–G4
(`r6_slip.py` generators, classifier and monotonicity checks, 400 each). Run on this tree.

| family | n | round 5 (§20.3, §21.4) | **round 6 (every `k`)** | gray-zone slips, round 6 | certified feasible (rejected) |
|---|---|---|---|---|---|
| F1 off-diagonal-dominated | 3–12 | 1/158 (0.6 %) | **1/158 (0.6 %)** | 1/27 | 241 (0) |
| F2 | 9–15 | 17/276 (6.2 %) | **11/276 (4.0 %)** | 11/122 (9.0 %) | 123 (0) |
| F3 clustered negative eigenvalues | 3–12 | 14/337 (4.2 %) | **13/337 (3.9 %)** | 13/202 (6.4 %) | 59 (0) |
| round-4 verifier's family | 3–8 | 6/622 (0.96 %) | 6/622 (0.96 %) | — | 178 (0) |
| every `Mᵢᵢ > atolᵢᵢ` | 3–8 | 6/219 (2.7 %) | 6/219 (2.7 %) | — | 381 (0) |
| spectral gray zone | 3–8 | 5/139 (3.6 %) | 5/139 (3.6 %) | — | 162 (0) |
| G1 hidden block | 9–20 | 7/259 (2.7 %) | **6/259 (2.3 %)** | 6/100 | 140 (0) |
| G2 banded Toeplitz | 9–20 | 13/279 (4.7 %) | **7/279 (2.5 %)** | 7/143 (4.9 %) | 118 (0) |
| G3 mixed variances 1e±6 | 9–20 | 6/239 (2.5 %) | **6/239 (2.5 %)** | 4/77 | 159 (0) |
| G4 F2-like | 16–30 | 22/269 (8.2 %) | **9/269 (3.3 %)** | 9/121 (7.4 %) | 129 (0) |

* G1–G4 total: 48 → **28 of 1,046 (2.7 %)**. That is exactly the verifier's every-`k`
  prediction per family (§21.4: 6, 7, 6, 9).
* No certified-feasible matrix was rejected (1,690), no slip is labelled `within_atol`, and
  there were 0 monotonicity violations in 4,800 checks (G1–G4).
* The n ≤ 8 families are unchanged. With the implementer's own classifier they give 4/587,
  6/217 and 5/139, as in rounds 4 and 5.
* Undecided by the classifier: 1, 1, 4, 0, 0, 0, 1, 3, 2, 2.
* Over all ten families the slip rate is 0.6–4.0 %. For n > 8 it is 2.3–4.0 % (6.4–9.0 % in
  the gray zone where it is reported).

### 22.6 Cost

`cost` mode: rounds 4 (`00c3f86`) and 5 (`253ea5a`) loaded from git, against this tree; 100
`Q_d` per set (`r6_eskf_gate.cases`); random order per round, min of 9, 8 rounds, load
8.9–10.6. Every variant gives the same decision on every input.

| case | round 4 (ms, min) | round 5 | round 6 | round 6 / round 4 (median, range) | round 6 / round 5 |
|---|---|---|---|---|---|
| decision, Van Loan `Q_d`, tactical, Δt = 0.01 | 0.137 | 0.150 | 0.151 | **1.10×** (1.08–1.14) | 1.01× (0.99–1.05) |
| decision, Van Loan `Q_d`, VRW-only, Δt = 1 | 0.153 | 0.171 | 0.192 | **1.26×** (1.20–1.28) | 1.08× (0.94–1.15) |
| decision, first-order `Q_d`, tactical, Δt = 0.01 | 0.135 | 1.335 | 0.154 | **1.17×** (1.00–1.43) | 0.12× (0.11–0.15) |
| decision, first-order `Q_d`, VRW-only, Δt = 1 | 0.132 | 1.308 | 0.150 | **1.13×** (1.05–1.16) | 0.12× (0.11–0.12) |
| ESKF step, Van Loan (tactical, Δt = 0.01) | 0.293 | 0.308 | 0.312 | **1.06×** (1.03–1.36) | 1.00× (0.99–1.20) |
| ESKF step, first order (tactical, Δt = 0.01) | 0.241 | 1.458 | 0.266 | **1.10×** (1.09–1.12) | 0.18× (0.17–0.22) |

* The first-order ESKF step is back to **1.10×** round 4. It was 6.0× in round 5, a 5.5×
  saving per step (1.46 → 0.27 ms).
* Van Loan is unchanged from round 5 within noise (1.00–1.01×), except VRW-only `Q_d`
  (1.08× round 5). That is the every-`k` vectors; the verifier measured 1.10×.

### 22.7 Noise-covariance policy addendum, rounds 5–6 (replaces §20.4)

> **Addendum (2026-12-10, rounds 5–6; resolving report §§19 and 21).**
> - **Spectral certificate (R5-D1, R6-D4, R6-D5, R6-N2).**
>   - The round-4 claim "with scalar `atol = a`, every `M` with `λ_min(S) < −n·a` is rejected"
>     was false near the threshold: its certificate was a computed eigenvector (29/400 slips at
>     the last double, up to 2,004 ulps inside). It is withdrawn.
>   - New certificate: `sym(M) + r·I` not PSD, decided exactly, with `r` the largest row sum
>     of `(atol + atolᵀ)/2` (`n·a` for scalar `a`). For PSD `P` within `atol`,
>     `‖sym(M) − P‖₂ ≤ r`, so this proves infeasibility. The exact test is fraction-free
>     Bareiss elimination on integers (round 6; about 7× faster than the round-5 rational `LDLᵀ`).
>   - It runs only when the computed `λ_min(sym M) + r̂ ≤ 64·n·u·‖S‖_F`. `r̂` is formed from
>     the exactly rescaled `atol`. The gate quantity depends on `M` and grows with `atol`, so
>     the gate only closes as `atol` grows and the verdict stays monotone.
>   - Rows of `sym(M)` that are exactly zero are removed first. They are decoupled in
>     `S + rI`, so the decision is unchanged.
>   - Exact work is bounded per call (same principle as exact control margins). The cost bound is decided from `M`
>     alone, with a budget of about 0.7 s that covers every `n ≤ 20` input.
>     - Above the budget the test is skipped, and the acceptance is flagged
>       `NoiseCovarianceInfo.spectral_test = "over_budget"`.
>     - If `r` must be rounded up to fit, the flag is `"rounded"`.
>     - Within budget, the worst measured call is 0.73 s. The round-6 verifier's n = 45 case
>       takes 0.12 s (was 35 s).
>   - Claim: every `M` with `λ_min(S) < −r` is rejected, **provided** the computed `λ_min`
>     exceeds the exact one by less than the gate width, and the test is within budget and not
>     rounded (always for `n ≤ 20`). The eigensolver accuracy is assumed, not proven; the
>     round-6 verifier measured its error below `W/16` on 408 adversarial matrices.
>   - On the ESKF's `Q_d` the gate never opened, for **Van Loan and for first order**: 1,000
>     inputs, at least 7.8e4 gate widths of margin. Before the zero-row removal it opened on
>     every first-order step.
> - **Restricted supports for n > 8.** Every `k = 2 … n−1`, from the most negative
>   correlation-form eigenvector (maintainer's decision, round 6).
> - **Measured slip rates** (certified infeasible but accepted; every slip is `not_excluded`;
>   no certified-feasible matrix rejected, 1,690):
>   - on the round-5 verifier's F1 and F3 (**n = 3–12**): 0.6 % and 3.9 % (F3 was 4.7 % in
>     round 4 and 4.2 % in round 5);
>   - on F2 (n = 9–15): 4.0 % (9.0 % in the gray zone);
>   - on the round-6 verifier's G1–G4 (n = 9–30): 2.3–3.3 %, 28 of 1,046;
>   - on the implementer's three round-4 families (n ≤ 8): 0.96–3.6 %.
> - **Δt (R5-D2, R5-D3, R6-D1, R6-D2, R6-D3, R6-D6, R6-N1).**
>   - `Δt` must be a finite, positive real number: Python or NumPy ints and floats, `Fraction`,
>     `Decimal`, or a 0-d array of one. Complex, string, bytes-like and boolean values raise
>     `ValueError`, as does `OverflowError` from a huge int.
>   - Every discretisation raises `ValueError` when `F·Δt`, `Φ`, `Q_d` or the bound overflows.
>   - `van_loan` and `van_loan_bounded` refuse `‖F·Δt‖₁ > 2⁴³` before `scipy.linalg.expm`.
>     The relative condition number of `exp` is at least `‖FΔt‖`, so beyond that the rounding
>     of `F·Δt` alone moves `Φ` by about 0.1 %. Far beyond it, `expm` ran for minutes or
>     returned a finite wrong `Φ`.
>   - So every **returned** `Φ`, `Q_d` and `atol` is finite. One exception is flagged: if the
>     two finite parts of `van_loan_bounded`'s `atol` sum past the largest double, `atol` is
>     saturated there, and `estimate` says so. The rigorous part is still covered.
>   - No "rigorous" `atol` is infinite.
> - **Warnings (R5-N1).** The declared rule runs under `np.errstate(all="ignore")`; every
>   overflow there is handled explicitly.
> - **Cost against round 4** (interleaved, min of 9, loaded host):
>   - decision 1.10× on Van Loan tactical `Q_d` and 1.26× on Van Loan VRW-only `Q_d` (the
>     every-`k` vectors);
>   - decision 1.17× and 1.13× on first-order `Q_d`;
>   - a full ESKF step 1.06× with Van Loan and **1.10× with first order** (round 5: 6.0×).

### 22.8 Status after round 6

| Component | Status claimed |
|---|---|
| declared-error check | **implemented**, with R6-D4 and R6-D5 fixed. §21.7 recommends **numerically verified** (soundness, completeness, monotonicity) once these cost defects are fixed; awaiting the maintainer's acceptance |
| `first_order_bounded` | §21.7: **numerically verified**; R6-D3/R6-N1 (input types) fixed |
| `van_loan_bounded` | **numerically verified** (§21.7), with R6-D1, R6-D2 and R6-D6 fixed: a returned result is finite, and `expm` is not called beyond `‖FΔt‖₁ = 2⁴³` |
| ESKF transactional steps, N1–N3, UKF α, `_frechet_norm_bound` | unchanged: **numerically verified** |

*Gate.* `scripts/check.sh` (under the host's shared CPU-job limit) on this tree, exit 0:
- Rust: build, tests, clippy and fmt pass.
- ruff: all checks pass.
- pytest: **1,409 passed, 6 xfailed** in 1,119 s. The 6 xfails are the long-standing ones:
  H2 ×2, undeclared-round-off by design ×3 and T5. All 36 round-6 xfails now pass without their markers.
- cargo deny, the Python licence audit, the notices check and pip-audit: all pass.

## 23. Re-check of the §22 fix round on main (independent verifier, 2026-12-12)

Verifier, not the implementer. Branch `verify/recheck-graph-control-estimation` from main
`d7ba84a`. The §22 round is `88ee44b`; no later commit touches `python/aeroforge/estimation/`.
Product code unchanged. New tests: `tests/verify_estimation_recheck_r6_fixes.py` (13 tests;
1 marked `slow`). The PSD reference is an independent exact test written in the test file:
symmetric elimination over `Fraction` on the largest remaining diagonal pivot, a different
algorithm from the module's pivot-free Bareiss. Tolerances are in the test docstring and
were fixed before the first run.

**Verifier tests:** the 36 round-6 strict xfails in `tests/verify_estimation_r6_noise_cov.py`
and `tests/verify_estimation_r6_discretize.py` lost only their markers. I diffed both files
against the verifier's `33eebe8`: besides the markers, only a `# ruff: noqa` header line
changed. They pass on main, together with `tests/test_estimation_noise_cov_declared.py`:
**325 passed**.

**Fail-before:** on `253ea5a` (`_linalg.py` and `discretize.py` overlaid on a scratch copy of
the package), 4 of my tests fail:
- the spectral-status test;
- the n = 20 budget test, because `spectral_test` does not exist there;
- 2 `van_loan` refusals: §21's `Φ = −I` case returned, and so did a nilpotent case, see below.

The `1e60` case was not run on the old tree (101 s, §21). The Bareiss-vs-oracle test passes on
both trees, as it should: the claim is "same decisions, faster".

| ID | Item in §22 | My check on main | Verdict |
|---|---|---|---|
| R6-D5 (a) | `_exact_psd` is now fraction-free Bareiss with zero-pivot dropping | **Proof read.** Without pivoting, the Bareiss entries are `p_k·S⁽ᵏ⁾ᵢⱼ` (`S⁽ᵏ⁾` the Schur complement, `p_k > 0` the last pivot, since zero pivots are dropped and negative ones return). So the sign of each pivot is the sign of `S⁽ᵏ⁾_tt`. A zero pivot with a zero row is a zero row/column of the Schur complement. Removing that index gives the Schur complement of the matrix without it, and the leading block, hence the divisor `prev`, is unchanged, so the next divisions stay exact. A zero pivot with a non-zero row means a negative 2×2 minor. The common-denominator/gcd scaling is a positive congruence. Correct. **Test:** 1,500 matrices, n = 1–8: integer Gram matrices of rank 0…n, ±1 diagonal nudges, interleaved zero rows, a zero diagonal with a non-zero off-diagonal entry, and non-dyadic rational congruences `D A D`. 1,092 PSD and 408 not. **0 disagreements** with the oracle | **fixed** |
| R6-D4 | Exactly zero rows of `sym(M)` removed before the exact test; gate checked on `S` and on the reduced matrix | **Read.** `fl(Mᵢⱼ + Mⱼᵢ) = 0` iff `Mᵢⱼ = −Mⱼᵢ` (IEEE addition is exact at zero). `r` is still the row-sum bound of the full `atol`, so `S_red + rI` not PSD implies `S + rI` not PSD. If `λ_min(S) < 0`, then `λ_min(S) = λ_min(S_red)`. **Test:** 400 matrices, n = 2–12, scales `2^±900`, shifted across the PSD boundary, 283 with zero rows carrying skew entries, 66 with subnormal `atol` (R6-N2 territory). Statuses: 274 `closed`, 126 `exact`, never `over_budget`/`rounded` (n ≤ 20). The certificate fired on **126**, and the oracle finds `S + rI` not PSD on exactly those 126 (agreement both ways). All 64 cases with `λ̂_min(S) + r < −1e-8‖S‖_F` were certified. 300 exactly feasible matrices (witness `P` with zero rows, `|M − P| ≤ atol` checked exactly), n = 3–15: none rejected. ESKF gate: re-running `r6_fix_measure.py gate` on main reproduces the §22.3 table exactly: margins ≥ 7.8e4, gate opened 0/1,000, `within_atol` ×1,000 | **fixed** |
| R6-D5 (b) | Per-call exact-work budget (`_EXACT_BUDGET`, `_bits_allowed`), `over_budget` / `rounded` flags | **Read.** `grid = hi_bound − allowed ≤ low`, so the rounded `r′ = ⌈r/2^g⌉·2^g ≥ r` stays within the allowed spread. It is a valid stronger certificate and non-decreasing in `r`, so the verdict stays monotone. Hadamard's bound makes `_bareiss_work` an upper bound on entry sizes; only the `b^1.585` cost factor is empirical. **Measured (load 7–16):** n = 20, 2^±1000, 12 draws: 6 exact at **0.31–0.36 s**, the rest rejected cheaply, worst 0.36 s (registered ≤ 2.0 s). n = 30, 2^±500: exact at 0.74 s. n = 40, 2^±200: 3 exact at 0.73–0.78 s. n = 45, 2^±500: 4/4 `over_budget` in 0.012–0.014 s | **fixed** (the claim "worst 0.73 s within budget" is exceeded by ≤ 0.05 s here, on a loaded host; it is a timing statement, not a proof) |
| R6-N2 | `r̂` from the exactly scaled `atol` | Included in the 400-matrix spectral test (66 subnormal-`atol` cases; no disagreement with the oracle). The verifier's `test_spectral_certificate_fires_when_lambda_hat_is_exact` (×2) passes unchanged | **fixed** |
| R6-D1 | `atol` saturated at the largest double, labelled | The verifier's test passes unchanged, and so does its companion `…_parts_are_as_described`. No independent case added | **fixed** (verifier's tests) |
| R6-D2 | `expm_cond` only after the `Φ`/`E₁₂` finiteness check | The verifier's tests (×4) pass unchanged. With the range guard, the 1e100–1.7e308 cases are now refused before `expm` | **fixed** |
| R6-D3 / R6-N1 | `_check_dt` accepts only real numbers | Beyond the verifier's 24 + 39 values, I ran 19 more inputs through all four functions under `warnings` as errors: `Decimal` NaN, sNaN, Infinity, `-0`, `1e-400` (positive, but 0.0 as a float); `Fraction(1, 10**400)`; `Fraction(10**400)`; `10**400`; a `longdouble` that underflows; `np.float64('nan')`; a complex 0-d array; object 0-d arrays holding a float or a complex; `timedelta64`; a 1-d `[0.01]`; `-0.0`. Each is refused with `ValueError`, or accepted when it is a positive finite real (`float16`, `uint8`, `5e-324`, object-dtype float). No other exception and no warning | **fixed** |
| R6-D6 | Refuse `‖F·Δt‖₁ > 2⁴³` before `expm` | `van_loan` and `van_loan_bounded` refuse §21's `Φ = −I` case (1e100), §21's 101 s case (1e60), `F = −1` at `2⁴³·(1 + 1e-7)`, and `F·Δt` overflowing to inf. Each refusal is a `ValueError` in < 1 s | **fixed** |
| n > 8 | Restricted supports for every `k` | Re-ran `r6_fix_measure.py slip` on main (scratch copy of the scripts). F1–F3 are **identical** to §22.5: 1/158, 11/276, 13/337. G1–G4: 6/259, 7/279, 6/239, 9/269 = **28/1,046**, 0 certified-feasible rejected, **0/4,800** monotonicity violations, identical to §22.5. The implementer-families part loads rounds 3–5 with `git show`, which failed from the scratch directory; it was not re-run. This is a reproduction with the implementer's harness, not an independent estimate | **reproduced** |

### 23.1 Observations (non-blocking)

* **The R6-D6 guard is conservative for non-normal `F`.** `F = [[0, 1e50], [0, 0]]`,
  `Δt = 1`: the exact result is finite (`Φ = I + F`, `Q_d` computed correctly by
  `253ea5a`), but main refuses it, because `‖FΔt‖₁ = 1e50 > 2⁴³`. The rationale in the
  docstring (`κ_exp ≥ ‖A‖`) also holds here. The rounding of `fl(FΔt)` moves `Φ₁₂` by
  `u·1e50` absolutely, which is a 1-ulp relative change. So the refusal costs completeness,
  not soundness. Worth one sentence in the docs: "refuses some steps whose result is finite".
* `first_order_bounded(F = −1, Δt ≈ 8.8e12)` returns `Φ = 1 + FΔt ≈ −8.8e12` with a small
  "rigorous" `atol`. That is as documented: the bound covers rounding only, and `excludes`
  names the O(Δt²) truncation. Callers must not read `is_rigorous` as accuracy of `Φ`.

* **The verifier's wall-clock test is close to its limit.**
  `verify_estimation_r6_noise_cov.py::test_one_declared_check_at_n30_takes_under_a_second`
  failed once, at **1.01 s** against its 1.0 s limit. That was in the full `not slow` run
  (4 workers, host load 17–20 on 16 cores). Run alone at the same load it passed 3 of 3
  times. The exact path takes 0.70–0.74 s, so the limit leaves about 30 % headroom, and a
  loaded host uses it up. This is not a product defect: no product code changed, and the
  cost is as measured above. The test may flake in a gate run on a busy machine.

### 23.2 Status recommendation

- **Declared-error check (`check_noise_covariance` with `atol`):** **numerically verified**
  (soundness, completeness under the stated eigensolver assumption, monotonicity). §21.7
  made this conditional on fixing R6-D4 and R6-D5. Both are fixed and verifier-checked here:
  - an exact PSD decision equal to an independent oracle on 1,500 + 400 matrices;
  - no rejection of 300 exactly feasible matrices with zero/skew rows;
  - the ESKF gate never opens on 1,000 `Q_d`;
  - the per-call cost measured within about 0.8 s, and `over_budget` flagged.

  The row "Estimation: declared-error check — I, R6-D4/D5 fixes not re-verified" in the internal
  module-status notes can move to **NV**.
- **`first_order_bounded`, `van_loan_bounded`:** **numerically verified**. R6-D1, R6-D2,
  R6-D3, R6-N1 and R6-D6 are fixed. `van_loan_bounded` may now claim "finite or `ValueError`"
  without the `‖MΔt‖ ≲ 1e8` scope, because the guard refuses before `expm`.
- **Numerics fix batch #70, estimation part:** from **implemented (fixes)** to **numerically
  verified**.
- Not **benchmark validated**: there is no comparison with published data.
- No blocking defect.

*Test lines* (this worktree, uv CPython 3.13.18; one combined run over the three
re-checks):
`uv run pytest -q -n 4 <12 files>` (4 pytest workers, 4 slots of the host's shared CPU-job limit)
→ `526 passed, 1 xfailed`. The estimation share is 338 passed:
- `verify_estimation_recheck_r6_fixes.py`: 13;
- `verify_estimation_r6_noise_cov.py`, `verify_estimation_r6_discretize.py` and
  `test_estimation_noise_cov_declared.py`: 325 together.
