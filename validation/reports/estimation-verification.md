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
R2 and F4/F5 can follow. The default-α decision (§11.4) is the owner's call, separate from the merge.

## 12. Resolution of the re-check findings (coordinator, after §11)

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

Scope: the coordinator's fix commit `b2b8e59` (R1 `as_noise_covariance`, R2 UKF weights, UKF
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
