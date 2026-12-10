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
