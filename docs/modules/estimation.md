# Module: `aeroforge.estimation`

State estimation for civilian aircraft: linear/extended/unscented Kalman filters, seeded sensor
models, a loosely-coupled GNSS/INS error-state EKF, and filter-consistency tools.
Pure NumPy/SciPy (no other runtime dependency). Frames, units and the quaternion convention
follow [`docs/conventions.md`](../conventions.md): NED, body FRD, Hamilton scalar-first
quaternion body → NED, SI units, explicit seeds.

Status: **numerically verified**, per the independent verification
([`validation/reports/estimation-verification.md`](../../validation/reports/estimation-verification.md)):
the filters, sensors and GNSS/INS filter in §11.6 and §21.7, and the declared-error check in the §23
re-check. Not benchmark validated: no comparison with published data. The implementer's own checks
are in [`validation/reports/estimation.md`](../../validation/reports/estimation.md).

| File | Contents |
|---|---|
| `_linalg.py` | symmetrisation, `checked_cholesky` (raises `CovarianceError` with smallest eigenvalue / asymmetry), SPD solves |
| `quaternion.py` | Hamilton product, DCM, 3-2-1 Euler, `Exp`/`Log` of rotation vectors |
| `discretize.py` | `van_loan` (exact Φ, Q_d), `first_order`, and their `_bounded` variants (`BoundedDiscretization`: Q_d with a labelled error declaration) |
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
predict/update (without overflow: entries above DBL_MAX/2 are halved before the sum, so a finite
`P` stays finite; the ESKF raises `CovarianceError` and commits nothing if `Φ P Φᵀ + Q_d` overflows); the gain is formed from a Cholesky solve of `S` (never `S⁻¹`); every
factorisation goes through `checked_cholesky`, which reports the matrix name, the smallest
eigenvalue and the relative asymmetry when it fails.

**Noise-covariance validation.** Every `Q` passed to `predict` and every `R`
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
`as_noise_covariance(M, n, name, atol=e)` (`e` a scalar or an `(n, n)` array in M's units)
asserts that some symmetric PSD `P` has `|M − P| ≤ e` entrywise.

*Verdict (rounds 3–5).* `M` is rejected **only on an exact certificate** that the
assertion is false:
* **asymmetry:** `|Mᵢⱼ − Mⱼᵢ| > eᵢⱼ + eⱼᵢ`;
* **2×2:** a principal 2×2 submatrix that is not within `e` of any PSD 2×2 matrix (round 4).
  This is decided exactly: with `Uᵢ = Mᵢᵢ + eᵢᵢ` and `δ` the distance from 0 to the admissible
  symmetric covariances, the pair is feasible iff `Uᵢ, Uⱼ ≥ 0` and `δ² ≤ UᵢUⱼ`; or
* **quadratic form:** a vector `v` with `vᵀMv + |v|ᵀ e |v| < 0`. For PSD `P`,
  `vᵀMv = vᵀPv + vᵀ(M − P)v ≥ −|v|ᵀ e |v|`; or
* **spectral** (round 5, R5-D1): `S + r·I` not PSD, decided exactly (fraction-free Bareiss
  elimination on integers, round 6), where `S = sym(M)` and `r` is the largest row sum of
  `(e + eᵀ)/2` (`r = n·a` for scalar `e = a`). For PSD `P` within `e`,
  `|S − P| ≤ (e + eᵀ)/2` entrywise, so `‖S − P‖₂ ≤ r` and `λ_min(S) ≥ −r`.
  * *Gate.* The exact test runs only when the computed `λ_min(S) + r` is at most
    `W = 64·n·u·‖S‖_F`. The gate quantity depends on `M` and grows with `e`, so the gate only
    closes as `e` grows, and the verdict stays monotone. `r̂` is formed from the exactly
    rescaled `e` (round 6, R6-N2), so it is accurate in the subnormal and near-overflow range
    too.
  * *Zero rows* (round 6, R6-D4). Rows of `S` that are exactly zero are decoupled in
    `S + r·I` (pivot `r ≥ 0`). They are removed before the exact test, and the gate is checked
    again on the reduced matrix. Without this, the ESKF's first-order `Q_d`, which has exactly
    zero position rows, opened the gate on every step.
  * *Exact-work budget* (round 6, R6-D5). The cost of the exact test is bounded
    in advance from `n` and the bit spread of `S`'s entries (Hadamard's bound on the
    elimination's minors). The budget is 1e10 units, about 0.7 s on the reference host. It
    covers every `n ≤ 20` input, whatever its exponent spread, and `n = 30` at a 2^±500
    spread.
    - Above the budget, the exact test is skipped and the acceptance is flagged
      `NoiseCovarianceInfo.spectral_test = "over_budget"`.
    - When `r` alone has bits below the budget's grid, it is rounded **up**, which gives a
      stronger certificate, and the acceptance is flagged `"rounded"`.
    - The decision uses `M` only, so it cannot break monotonicity.
    - `spectral_test` is otherwise `"closed"` (no exact work was needed) or `"exact"`.

All are evaluated in floating point with a rigorous error margin, and in exact rational
arithmetic when the margin cannot decide. A rejection is therefore a proof, and its message
states the certificate. The vectors are chosen from `M` alone, never from `e`:
* `eᵢ` for each negative diagonal entry;
* the eigenvectors with negative eigenvalues of `S` (always since round 4, R4-D4);
* those of the correlation form over all components (`D = diag(√|Sᵢᵢ|)`; it is unit-invariant
  and sees negative variances) and over the positive-variance components;
* restricted supports: the min-eigenvectors of that correlation form restricted to the `k`
  largest components of each of those vectors, for every `k = 2 … n−1`. For `n > 8` they are
  built only from the most negative vector, which bounds the cost. Round 5 used only
  `k ∈ {2, 4, 8, n−1}` for `n > 8`; every `k` is used since round 6 (maintainer's decision,
  report §21.4).

Before deciding, `M` and `e` are rescaled by an exact power of two `2ᵏ` (round 4, R4-D1/D2).
`k` is chosen so that nothing overflows and no bit is lost. Feasibility, the certificate signs
and the vectors are unchanged by an exact power-of-two scaling, so the verdict does not depend
on `k` (proof in `_declared_decide`). A candidate that cannot be formed is skipped, never
turned into a rejection. The rule runs under `np.errstate(all="ignore")`, since every overflow in
it is handled explicitly, so it emits no RuntimeWarning even with `e` near the largest double
(round 5, R5-N1).

Hence, over the whole binary64 range, from subnormal to near-overflow entries:
* **complete:** every `M` within `e` of a PSD matrix is accepted. With a scalar `e`, this
  includes every `M` whose Frobenius or spectral distance to the PSD cone is ≤ `e`.
* **monotone:** acceptance at `e` implies acceptance at every `e′ ≥ e`, since every condition
  weakens as `e` grows. The 2×2 condition is the exact feasibility of a sub-problem, itself
  monotone.
* **not exact:** an infeasible `M` is rejected only if a certificate exists. Exact entrywise
  feasibility is a semidefinite programme.
  * Every `M` with `λ_min(S) < −r` (`−n·a` for scalar `e = a`) is rejected by the spectral
    certificate, **provided** that:
    - the computed `λ_min` exceeds the exact one by less than the gate width
      `64·n·u·‖S‖_F`. A backward-stable eigensolver errs by `O(n·u·‖S‖₂)`; that constant is
      assumed, not proven. The round-6 verifier measured the error below `W/16` on 408
      adversarial matrices up to n = 30;
    - the test is within the exact-work budget and `r` was not rounded. This always holds
      for `n ≤ 20`; otherwise a skipped or rounded test is flagged in `spectral_test`.

    Before round 5 this claim rested on the computed min-eigenvector of `S`, and it failed up
    to 2,004 ulps inside the threshold (R5-D1, report §19).
  * The measured slip rate (certified infeasible, but accepted) is in the table below.
  * Every slip is flagged `decision = "not_excluded"`, so `not_excluded` covers both
    feasible-but-unproven and infeasible-but-uncertified matrices.

Slip rate, from `validation/scripts/r4_fix_slip_rate.py` (report §18). Each matrix was classified
exactly, independently of the library.

| family | round 3 | round 4 |
|---|---|---|
| round-4 verifier's family (93 % with a negative variance) | 59/587 (10.1 %) | 4/587 (0.7 %) |
| same construction, every `Mᵢᵢ > eᵢᵢ` | 39/217 (18.0 %) | 6/217 (2.8 %) |
| spectral gray zone `−n·a ≤ λ_min(S) < −a` (scalar `a`) | 30/139 (21.6 %) | 5/139 (3.6 %) |

No certified-feasible matrix was rejected (378 in these families).

Round 5 re-measured with the round-5 verifier's harness and its own exact classifier
(`validation/scripts/r5_fix_measure.py`, report §20.3; 400 matrices per family,
`λ_min = −c·mean(e)`, `c ~ U(0.8, 1.5n)`, "gray" = `c ≤ n`):

| family | round 4 (report §19.4) | round 5 | gray-zone slips, round 5 |
|---|---|---|---|
| F1 off-diagonal-dominated, n = 3–12 | 1/158 (0.6 %) | 1/158 (0.6 %) | 1/27 |
| **F2, n = 9–15** | 30/276 (10.9 %) | **17/276 (6.2 %)** | **17/122 (13.9 %)** (was 24.6 %) |
| F3 clustered negative eigenvalues, n = 3–12 | 16/337 (4.7 %) | 14/337 (4.2 %) | 14/202 (6.9 %) |
| the three round-4 families above, classified completely by the verifier | 6/622, 6/219, 5/139 | unchanged | — |

Round 6 uses every support size `k = 2 … n−1` for `n > 8` (maintainer's decision) and
re-measured the same harness plus the round-6 verifier's families G1–G4
(`validation/scripts/r6_fix_measure.py slip`, report §22.5):

| family | round 5 | **round 6** | gray-zone slips, round 6 |
|---|---|---|---|
| F1, n = 3–12 | 1/158 (0.6 %) | **1/158 (0.6 %)** | 1/27 |
| F2, n = 9–15 | 17/276 (6.2 %) | **11/276 (4.0 %)** | 11/122 (9.0 %) |
| F3, n = 3–12 | 14/337 (4.2 %) | **13/337 (3.9 %)** | 13/202 (6.4 %) |
| the three round-4 families (n ≤ 8) | 6/622, 6/219, 5/139 | unchanged | — |
| G1 hidden block, n = 9–20 | 7/259 (2.7 %) | **6/259 (2.3 %)** | 6/100 |
| G2 banded Toeplitz, n = 9–20 | 13/279 (4.7 %) | **7/279 (2.5 %)** | 7/143 (4.9 %) |
| G3 mixed variances 1e±6, n = 9–20 | 6/239 (2.5 %) | **6/239 (2.5 %)** | 4/77 |
| G4 F2-like, n = 16–30 | 22/269 (8.2 %) | **9/269 (3.3 %)** | 9/121 (7.4 %) |

So the slip rate is 0.6–4.0 % on all ten families (2.3–4.0 % for `n > 8`, up to 9 % in the
spectral gray zone). No certified-feasible matrix was rejected (1,690), no slip is labelled
`within_atol`, and there were 0 monotonicity violations in 4,800 checks. The ESKF's 15-state
`Q_d` is in the `n > 8` regime, but every ESKF decision measured so far is `within_atol`.

*Returned matrix.* The candidates are, in order: `S` itself, then the eigenvalue-clip
projections `fl(G Gᵀ)` of `S′ = S + θ·diag(e)` in the scalings `(θ, A) = (0, I)`,
`(0, diag(√eᵢᵢ))`, `(¼, diag(√|S′ᵢᵢ|))` and `(0, diag(√(|Sᵢᵢ| + eᵢᵢ)))` (§14.1 of the report
shows why), and finally the diagonal clip `diag(max(Mᵢᵢ, 0))`, which always exists (round 4).
They are formed on the rescaled copy and scaled back exactly. At subnormal scale, the scaled-back
Gram candidates are often rounded out of PSD, so most such matrices are returned as
`not_excluded` (report §18).
* The first candidate that passes the strict rule and satisfies `fl(|candidate − M|) ≤ e` is
  returned, with `decision = "within_atol"`.
* If none qualifies but no certificate exists, the strict-passing candidate with the smallest
  worst ratio to `e` is returned, with `decision = "not_excluded"` and a `max_change_ratio`
  above 1: `M` is not proven to be within `e`, only not proven to be outside it.

`check_noise_covariance` returns the matrix together with a `NoiseCovarianceInfo`: whether it
was projected, the tested λ_min, `change = returned − M`, its maximum, its maximum ratio to
`atol`, and the `decision`.

*No slack factor.* The round-2 rule accepted only when a candidate was within `e`. It was
sufficient but not necessary, and not monotone in `e` (R3-D4, report §15), so it came with a
recommendation to declare 2 × `e`. That recommendation is **withdrawn**.
* Measured with the round-3 rule (`validation/scripts/noise_cov_candidates.py`, report §16),
  every matrix of the families constructed within `e` is accepted at 1×: 11,500 matrices.
  That includes the verifier's 10,000-matrix family, where the round-2 rule rejected 930.
* The round-4 verifier found 0 false rejections in a further 21,500 exactly feasible matrices
  in the normal range (report §17).
* Round 4 adds the edges of the range: subnormal, near-overflow and wide-dynamic-range families
  (`tests/test_estimation_noise_cov_declared.py`).

A caller who inflates `e` by k accepts matrices up to k·`e` from PSD.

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

`van_loan_bounded` and `first_order_bounded` return a `BoundedDiscretization`: the same `(Φ, Q_d)`
plus an entrywise error declaration `atol = atol_rigorous + atol_estimated`, labelled in the
result metadata (`estimate` says what is estimated and how, `is_rigorous` is false whenever
there is an estimated part, `excludes` names error sources not covered at all). The bounds are
proven for finite `Δt > 0` only, so every public discretisation (`van_loan`, `first_order` and
both bounded forms) raises `ValueError` for any other `Δt` (round 4, R4-D3). Before round 4,
`first_order_bounded` returned a negative or NaN "rigorous" `atol` for `Δt < 0` or NaN. Since
round 5, a Python `int` beyond the float range (`10**400`), `bool` and `str`/`bytes` raise the
same `ValueError` (R5-D2). A finite `Δt` so large that `Φ`, `Q_d` or the bound overflows raises
`ValueError` ("the result overflows") instead of returning inf/NaN, so no "rigorous" result
carries an infinite `atol` (R5-D3).

Round 6 tightened this:
* **Real numbers only** (R6-D3, R6-N1). `Δt` must be a real number: Python or NumPy integers
  and floats, `Fraction`, `Decimal`, or a 0-d array of one. Complex numbers (NumPy's
  included), strings, bytes-like objects and booleans are refused by type.
* **`expm` range guard** (R6-D6). `van_loan` and `van_loan_bounded` refuse
  `‖F·Δt‖₁ > 2⁴³ ≈ 8.8e12` before calling `scipy.linalg.expm`.
  - The relative condition number of the matrix exponential at `A` is at least `‖A‖₂` (Van
    Loan 1977; Higham, *Functions of Matrices*, 2008, §10.2). The rounding of `F·Δt` alone
    can therefore change `Φ` by `u·‖F·Δt‖`, about 0.1 % at the limit.
  - Far beyond the limit, SciPy's `expm` ran for 101 s (`‖F·Δt‖ ≈ 1e57`), or returned a
    finite, **wrong** `Φ = −I` (`‖F·Δt‖ ≈ 1e100`; report §21).
  - `W·Δt` is not limited: it enters `exp(M)` linearly, and for `F = 0` the result
    `[[I, WΔt], [0, I]]` is exact.
  - `van_loan_bounded` now also runs its cheap-estimate range check (`‖FΔt‖ ≤ 700`) before
    `expm`. With `expm_conditioning="exact"` an overflowing exponential is refused before
    `expm_cond` runs, and SciPy's own overflow errors become the documented `ValueError`
    (R6-D2).
* **Saturated `atol`** (R6-D1). If the two finite parts of `van_loan_bounded`'s `atol` sum
  past the largest double, `atol` is the largest double.
  - The rigorous part is still covered, since `e_round` is at most the largest double.
  - Only the non-rigorous estimate is truncated, and `estimate` says so.
  - The function still returns here, because the round-6 verifier's tests require a return
    with finite parts in this case (report §22).

For `first_order_bounded` (`Q_d = G Qc Gᵀ Δt`) the error is `(1 + 4γ₃)Δt·e_W + 2u|Q_d| + 4η`:
the rigorous congruence bound `e_W`, scaled and widened for the product with Δt, plus an
underflow term (η = 2⁻¹⁰⁷⁴). The O(Δt²) truncation error is not included.

For `van_loan_bounded`, the rigorous part bounds the symmetrised product
`Q̂_d = fl(½ fl(Ĉ + Ĉᵀ))`, `Ĉ = fl(Φ̂Ê₁₂)`, against `sym(Φ̂Ê₁₂)`:
`2(γ_n·max(B, Bᵀ) + u|Q_d|) + 2(n + 2)η`, `B = |Φ̂||Ê₁₂|`.
* The entry (i, j) of the symmetrised product inherits ½γ_n(Bᵢⱼ + Bⱼᵢ), hence `max(B, Bᵀ)`
  (R3-D1).
* The η term covers gradual underflow (R3-D2). The model is
  `fl(x op y) = (x op y)(1 + δ) + ε`, |ε| ≤ η/2, and exact sums in the subnormal range.
* The proof is in the docstring; it is checked against exact rationals, including subnormal
  inputs.

To this rigorous part `van_loan_bounded` adds a **first-order estimate, not a bound**, of the error
inherited from `scipy.linalg.expm`. No a-priori rounding bound is available for that
scaling-and-squaring algorithm (Al-Mohy & Higham 2009, as cited by SciPy; not consulted).
The estimate assumes a relative backward perturbation δ = u + Δt‖e_W‖_F/‖MΔt‖_F of `MΔt` and
propagates it through the Fréchet derivative `L` of the exponential:
`‖ΔE‖_F ≈ ‖L‖·δ·‖MΔt‖_F`, entering as `‖ΔE‖_F(Σₗ|E₁₂|ₗⱼ + Σₗ|Φ|ᵢₗ)`. `‖L‖` is taken either
from `scipy.linalg.expm_cond` (`expm_conditioning="exact"`, `‖L‖ = κ‖E‖_F/‖MΔt‖_F`, cost
O((2n)⁵): set-up and validation only) or, by default, from an upper bound derived here
(`expm_conditioning="bound"`, a few norms). From `L(A, E) = ∫₀¹ e^{A(1−s)} E e^{As} ds`
(differentiate `Ẋ = (A + εE)X` in ε), `‖L‖ ≤ ∫₀¹ ‖e^{A(1−s)}‖₂‖e^{As}‖₂ ds`. For the
block-triangular `A = MΔt`, `e^{As} = [[e^{−FΔt s}, X(s)], [0, e^{FᵀΔt s}]]` with
`‖X(s)‖₂ ≤ s ω e^{φ s}` (φ ≥ ‖FΔt‖₂, ω ≥ ‖WΔt‖₂), so `‖e^{As}‖₂ ≤ e^{φ s}(1 + sω)` and
`‖L‖ ≤ e^{φ}(1 + ω + ω²/6)`. It is tight for `‖MΔt‖ ≪ 1` (the ESKF regime) and pessimistic
otherwise; it raises for φ > 700 rather than overflow.

**Internal computed covariances.** The ESKF's discretised process noise is computed, so it goes
through the declared path: each step calls `van_loan_bounded` (or `first_order_bounded`) and
`check_noise_covariance(Q_d, 15, …, atol=result.atol)`, and keeps both in
`GnssInsEskf.last_process_noise`. That record changes only when a step is committed, so a
failed delayed-measurement replay leaves it as it was, like the state, P and the history
(R3-D3). This matters in practice. With zero bias-noise densities, the bias block of the exact
Q_d is exactly zero, but `van_loan` leaves round-off of order 1e-36 there. The strict rule
rejected 60 of 300 random states, all at Δt = 1 s, for three reasons (N3):
* 29 for a negative variance, down to −9.2e-37;
* 29 for a correlation above 1;
* 2 for a negative eigenvalue of the correlation form.

The declared path accepts all 300,
changing entries by at most 1.4e-11·`atol` (`validation/scripts/eskf_qd_declared.py`; nine
other configuration/discretisation pairs: no rejection either way). A Q_d outside its declared error raises
`CovarianceError` and leaves the filter unchanged. The other internally formed covariances are
exact by construction and stay on the strict rule. `Qc = diag(σ²)` in `error_dynamics` and
`R = diag(σ²)` in `gnss_ins` are diagonal with non-negative entries, so they are PSD whatever
the rounding of σ².
* A negative σ in `GnssModel`, `altitude_events` or `heading_events` raises `ValueError`
  instead of being squared silently (N1).
* `InsNoise` rejects a density whose square overflows (N2). The UKF's predicted covariances are state covariances, not noise inputs;
they are checked by Cholesky at the next draw.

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

*α has no default* (evidence: report §14.4, pre-registered before the
run, results §14.5 and §14.8). `MerweScaledSigmaPoints(n, alpha, beta=2, kappa=0)` and
`UnscentedKalmanFilter(x0, p0, points)` / `UnscentedKalmanFilter(x0, p0, alpha=…)` require α;
omitting it raises `TypeError` pointing here. The reason is the evidence below. The study
compared α ∈ {1e-3, 1e-2, 0.1, 0.5, 1} (β = 2, κ = 0, Bayesian design: x̂₀ fixed, truth
x₀ ~ N(x̂₀, P₀), common random numbers across α) on eight benchmarks:
* range–bearing strong (RB-S), mild (RB-M) and linear (LIN) at n = 4;
* strong and mild at n = 12 and n = 40 (stacked independent targets);
* the univariate nonstationary growth model (UNGM) of [ARULAMPALAM2002] §VI, with a prior of our
  choice, N(0, 10).

No α was consistent within its bootstrap CI of the best on every benchmark, and the
trade-offs are large, so no value is safe to apply silently.

RMSE relative to the best α on that benchmark: time-averaged (top line) and first update
(bottom line), each with the 95 % paired-bootstrap percentile CI (2000 resamples). The best α
of a metric has ratio exactly 1.

| benchmark (runs) | α = 1e-3 | α = 1e-2 | α = 0.1 | α = 0.5 | α = 1 |
|---|---|---|---|---|---|
| RB-S4 (2000) | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.001]<br>1.001 [1.000, 1.001] | 1.010 [1.006, 1.014]<br>1.018 [1.014, 1.022] | 1.055 [1.041, 1.067]<br>1.091 [1.077, 1.103] |
| RB-M4 (2000) | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.001 [1.000, 1.001] | 1.000 [1.000, 1.001]<br>1.004 [1.002, 1.006] |
| LIN4 (2000) | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] |
| RB-S12 (500) | 1.022 [1.016, 1.029]<br>1.000 [1.000, 1.000] | 1.022 [1.016, 1.028]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.002 [1.001, 1.002] | 1.024 [1.011, 1.037]<br>1.058 [1.044, 1.072] | 1.228 [1.190, 1.264]<br>1.341 [1.301, 1.380] |
| RB-M12 (500) | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.002 [1.000, 1.004] | 1.002 [1.001, 1.003]<br>1.016 [1.008, 1.023] |
| RB-S40 (500) | 1.044 [1.034, 1.054]<br>1.000 [1.000, 1.000] | 1.040 [1.030, 1.049]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.006 [1.005, 1.007] | 1.176 [1.158, 1.195]<br>1.274 [1.255, 1.292] | 2.186 [1.991, 2.368]<br>2.647 [2.541, 2.759] |
| RB-M40 (500) | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] | 1.001 [1.000, 1.001]<br>1.010 [1.006, 1.013] | 1.011 [1.009, 1.012]<br>1.109 [1.096, 1.122] |
| UNGM (2000) | 1.44e5 [1.43e5, 1.45e5]<br>1.176 [1.148, 1.204] | 1835 [1827, 1844]<br>1.176 [1.148, 1.204] | 12.7 [12.6, 12.7]<br>1.175 [1.148, 1.203] | 1.346 [1.341, 1.351]<br>1.137 [1.114, 1.160] | 1.000 [1.000, 1.000]<br>1.000 [1.000, 1.000] |

Time-averaged ANEES/n (top line) and ANEES/n at the first update (bottom line), mean with a
95 % normal CI (1 is consistent). ✗ marks an α that is not consistency-admissible on that
benchmark: its time-averaged |ln(ANEES/n)| exceeds the best α's by more than the paired
bootstrap allows (§14.4 rule).

| benchmark | α = 1e-3 | α = 1e-2 | α = 0.1 | α = 0.5 | α = 1 |
|---|---|---|---|---|---|
| RB-S4 | 2.759 [2.256, 3.263]<br>12.1 [10.1, 14.1] | 2.759 [2.256, 3.263]<br>12.1 [10.1, 14.1] | 2.759 [2.255, 3.263]<br>12.1 [10.1, 14.1] | 2.759 [2.232, 3.286]<br>12.0 [9.998, 14.1] | 2.853 [2.275, 3.431] ✗<br>12.6 [10.4, 14.8] |
| RB-M4 | 1.003 [0.992, 1.015]<br>1.046 [1.011, 1.082] | 1.003 [0.992, 1.015]<br>1.046 [1.011, 1.082] | 1.003 [0.992, 1.014]<br>1.045 [1.009, 1.080] | 1.001 [0.989, 1.012]<br>1.016 [0.982, 1.050] | 0.996 [0.985, 1.007]<br>0.960 [0.928, 0.992] |
| LIN4 | 0.988 [0.978, 0.997]<br>0.990 [0.959, 1.022] | 0.988 [0.978, 0.997]<br>0.990 [0.959, 1.022] | 0.988 [0.978, 0.997]<br>0.990 [0.959, 1.022] | 0.988 [0.978, 0.997]<br>0.990 [0.959, 1.022] | 0.988 [0.978, 0.997]<br>0.990 [0.959, 1.022] |
| RB-S12 | 4.517 [4.031, 5.003] ✗<br>26.6 [23.2, 29.9] | 4.441 [3.965, 4.917] ✗<br>26.0 [22.7, 29.2] | 3.036 [2.706, 3.367] ✗<br>15.0 [13.2, 16.9] | 2.809 [2.471, 3.148]<br>13.0 [11.1, 14.8] | 3.344 [2.971, 3.716] ✗<br>16.8 [14.4, 19.2] |
| RB-M12 | 1.013 [0.999, 1.027]<br>1.113 [1.065, 1.161] | 1.013 [0.999, 1.027]<br>1.113 [1.064, 1.161] | 1.012 [0.998, 1.026]<br>1.102 [1.055, 1.150] | 0.999 [0.985, 1.012]<br>0.970 [0.931, 1.009] | 0.993 [0.979, 1.006]<br>0.876 [0.841, 0.910] |
| RB-S40 | 6.888 [4.532, 9.244] ✗<br>32.0 [29.1, 35.0] | 6.559 [4.234, 8.884] ✗<br>29.5 [26.8, 32.2] | 4.136 [2.501, 5.772] ✗<br>14.1 [12.6, 15.7] | 4.107 [2.833, 5.382] ✗<br>16.7 [14.9, 18.6] | 0.945 [0.939, 0.952]<br>0.951 [0.927, 0.974] |
| RB-M40 | 1.020 [1.013, 1.028] ✗<br>1.231 [1.200, 1.261] | 1.020 [1.013, 1.028] ✗<br>1.230 [1.199, 1.261] | 1.016 [1.008, 1.023]<br>1.188 [1.159, 1.217] | 0.993 [0.986, 1.000]<br>0.941 [0.919, 0.963] | 0.994 [0.988, 1.001]<br>0.910 [0.888, 0.933] |
| UNGM | 0.019 [0.019, 0.019] ✗<br>0.017 [0.017, 0.018] | 0.021 [0.021, 0.021] ✗<br>0.018 [0.017, 0.018] | 1.029 [0.821, 1.236]<br>0.021 [0.020, 0.022] | 0.098 [0.077, 0.119] ✗<br>0.184 [0.177, 0.190] | 1.185 [1.001, 1.369]<br>1.123 [1.072, 1.174] |

*Selection guidance (evidence for these eight benchmarks, not a default).*
* **Small α (≤ 1e-2) failed on UNGM.** The time-averaged RMSE is 1,835× to 1.4·10⁵× the best,
  and ANEES/n is 0.02. On the strong cases at n = 12 and 40 it is also the most overconfident
  choice (ANEES/n 4.4–6.9).
* **Strong nonlinearity in larger dimension: α = 1.** On strong range–bearing at n = 40, α = 1
  was the only consistent choice (ANEES/n 0.945 [0.939, 0.952]; every other α is 4.1–6.9). Its
  price is accuracy at the first update: RMSE 2.65× [2.54, 2.76] the best, and 2.19× time-averaged.
* **Strong nonlinearity at n = 12: α = 0.5** was the only admissible value (ANEES/n 2.81, still
  overconfident), with RMSE within 1.06× of the best.
* **Strong nonlinearity at n = 4:** every α is overconfident (time-averaged ANEES/n ≈ 2.76,
  first update ≈ 12). α = 1 is slightly but significantly worse (2.85; RMSE 1.06×/1.09×).
* **Mild and linear cases:** α hardly matters. Every α is within 1–2 % of the best in
  time-averaged RMSE. The largest first-update gap is α = 1 at n = 40 (1.11×), and every α is
  close to consistent (ANEES/n 0.99–1.02 time-averaged).
* **What to do:** choose α from the kind of problem (how nonlinear the models are over the
  prior spread, and the dimension). Then confirm it with a Monte-Carlo NEES/NIS check on your
  own model (`consistency.py`), as for any UKF. If you cannot run that check, these benchmarks
  favour a large α (0.5–1) for strongly nonlinear models and are indifferent for mild ones.
  The internal tests pass α explicitly, mostly the value 1e-3 they ran with before; that
  records history and is not a recommendation.

Earlier states: α = 1e-3 was the implicit default until b2b8e59. α = 1 was the default from
b2b8e59 to 4ec988e, based on the §11.4 replica-design study, whose advantage did not survive the
Bayesian design (§13.4, T5). α = 1e-3 was the protocol's fallback from 4ec988e to 57c18e6. The
§11.4 mild-case figure "4.06 [3.92, 4.20]" is the 95 % CI of the α = 1 value; the Bonferroni
band of that study is [3.850, 4.153] (T6).

The update is `P⁺ = P⁻ − K S Kᵀ` (no `H` → no Joseph form), followed by symmetrisation; loss of
definiteness is reported at the next sigma-point draw.

**Method limitation: the UKF is not consistent under strong nonlinearity.** The scaled UT gets
the mean and covariance of a nonlinear map right only to second order; for a general quadratic in
n > 1 dimensions it misses the off-diagonal Hessian contributions to the variance (derived in the
verification report §1). With α = 1e-3 the sigma points sit at
±α√n·σ ≈ ±2e-3σ, so the UT degenerates to a second-order Taylor expansion at the mean. The independent verification
(§4 of `estimation-verification.md`, `tests/verify_estimation_nonlinear.py`) measured this on a
2-D range–bearing tracking benchmark (target at 200 m, σ_pos,prior = 50 m, R = diag(1 m²,
(0.01 rad)²), N = 200 runs, ANEES with 4 dof; Bonferroni bounds [3.537, 4.495]):

| Filter | ANEES k = 1 | k = 5 | k = 30 | time-mean |
|---|---|---|---|---|
| EKF (analytic Jacobian) | 208.8 | 58.2 | 3.783 | 29.7 |
| UKF α = 1e-3, β = 2, κ = 0 | 104.2 | 32.2 | 3.783 | 16.8 |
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
* The UKF has no default α: no value was consistent on all eight benchmarks. α ≤ 1e-2
  diverges on UNGM, and α = 1, the only consistent choice on strong range–bearing at n = 40,
  costs 2.6× first-update RMSE there (§1.4). The caller must choose α and check NEES.
* Noise covariances formed by arithmetic with cancellation are rejected unless their round-off
  is declared with `atol` (§1).
  * With `atol`, the verdict is complete and monotone over the whole double range: a
    rejection is an exact proof.
  * It is not exact: an infeasible matrix that no certificate excludes is accepted, flagged
    `decision = "not_excluded"`. The measured slip rate is 0.6–4.0 % of certified-infeasible
    matrices on ten families with n = 3–30 (up to 9 % in the spectral gray zone) (reports
    §18, §20, §22).
  * The exact spectral test has a work budget of about 0.7 s per call. Above it (only for
    n > 20 with widely spread entries) the test is skipped and the acceptance is flagged
    `spectral_test = "over_budget"`.
  * `van_loan_bounded`'s expm term is an estimate, not a bound, and is labelled so in its
    result. The ESKF's Q_d therefore rests partly on that estimate.
* GNSS/INS innovation gate at 99.99 % by default (§3.3): ≈ 1e-4 false rejections per update;
  disabled with `gate_probability=None`.
* GNSS/INS: flat Earth, constant gravity, short horizons (§3.1); loosely coupled (no
  pseudoranges); white GNSS errors; no lever arms; no scale-factor or misalignment states;
  aiding epochs on the IMU grid; |pitch| < 90° for the heading measurement.
* Initial alignment is not provided — the filter needs an initial attitude within its
  linearisation range (the tests use 1°/1°/3° 1σ).
* Performance: about 0.24 ms per IMU step in CPython (Van Loan with a 30×30 `expm`), measured
  in round 2 and by the round-3 verifier. Of this, about 0.14 ms is the declared-error
  validation of Q_d.
  * The round-3 certificate stage made the decision rule about 1.7× as costly as round 2. The
    round-4 verifier measured 1.66×, +0.05 ms per step (`validation/scripts/r4_cost.py`).
  * Round 4 (2×2 test, more vectors, rescaling) makes the decision 1.47× as costly as round 3
    on tactical Q_d (+0.07 ms), and a full ESKF step 1.20× (+0.07 ms median)
    (`validation/scripts/r4_fix_cost.py`).
  * Round 5 (spectral certificate, n > 8 restricted supports, overflow checks) makes the
    decision 1.07× round 4 on tactical Q_d and 1.12× on VRW-only Q_d, and a full ESKF step
    1.04× (`validation/scripts/r5_fix_measure.py`, report §20.3).
  * Round 6 (every-`k` supports, zero-row removal, budget, Δt and expm guards) against round 4:
    decision 1.10× on Van Loan tactical Q_d, 1.26× on Van Loan VRW-only Q_d, 1.17× and 1.13×
    on first-order Q_d; a full ESKF step 1.06× with Van Loan and 1.10× with first order
    (round 5 was 6.0× there because the spectral gate opened on every first-order step)
    (`validation/scripts/r6_fix_measure.py cost`, report §22.6).
  * All were measured interleaved (min of 9) on a shared host, so absolute times are inflated.
  * Fine for studies, not a real-time implementation.

## References
See SOURCES.md: [SOLA2017], [WOODMAN2007], [WAN2000], [HIGHAMMARY2019], [ARULAMPALAM2002],
[RILEY2008], [NIMA-TR8350.2], [NIST-SP811].
Van Loan (1978) is cited for attribution only (not consulted; identity derived above).
