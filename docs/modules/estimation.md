# Module: `aeroforge.estimation`

State estimation for civilian aircraft: linear/extended/unscented Kalman filters, seeded sensor
models, a loosely-coupled GNSS/INS error-state EKF, and filter-consistency tools.
Pure NumPy/SciPy (no other runtime dependency). Frames, units and the quaternion convention
follow [`docs/conventions.md`](../conventions.md): NED, body FRD, Hamilton scalar-first
quaternion body → NED, SI units, explicit seeds.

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
failure the filter state is unchanged.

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
and reject the other. The caller declares the error instead:
`as_noise_covariance(M, n, name, atol=e)` (`e` a scalar or an `(n, n)` array in M's units)
asserts that some symmetric PSD `P` has `|M − P| ≤ e` entrywise.

*Verdict.* `M` is rejected **only on an exact certificate** that the
assertion is false:
* **asymmetry:** `|Mᵢⱼ − Mⱼᵢ| > eᵢⱼ + eⱼᵢ`;
* **2×2:** a principal 2×2 submatrix that is not within `e` of any PSD 2×2 matrix.
  This is decided exactly: with `Uᵢ = Mᵢᵢ + eᵢᵢ` and `δ` the distance from 0 to the admissible
  symmetric covariances, the pair is feasible iff `Uᵢ, Uⱼ ≥ 0` and `δ² ≤ UᵢUⱼ`; or
* **quadratic form:** a vector `v` with `vᵀMv + |v|ᵀ e |v| < 0`. For PSD `P`,
  `vᵀMv = vᵀPv + vᵀ(M − P)v ≥ −|v|ᵀ e |v|`; or
* **spectral**: `S + r·I` not PSD, decided exactly (fraction-free Bareiss
  elimination on integers), where `S = sym(M)` and `r` is the largest row sum of
  `(e + eᵀ)/2` (`r = n·a` for scalar `e = a`). For PSD `P` within `e`,
  `|S − P| ≤ (e + eᵀ)/2` entrywise, so `‖S − P‖₂ ≤ r` and `λ_min(S) ≥ −r`.
  * *Gate.* The exact test runs only when the computed `λ_min(S) + r` is at most
    `W = 64·n·u·‖S‖_F`. The gate quantity depends on `M` and grows with `e`, so the gate only
    closes as `e` grows, and the verdict stays monotone. `r̂` is formed from the exactly
    rescaled `e`, so it is accurate in the subnormal and near-overflow range
    too.
  * *Zero rows*. Rows of `S` that are exactly zero are decoupled in
    `S + r·I` (pivot `r ≥ 0`). They are removed before the exact test, and the gate is checked
    again on the reduced matrix. Otherwise the ESKF's first-order `Q_d`, which has exactly
    zero position rows, would open the gate on every step.
  * *Exact-work budget*. The cost of the exact test is bounded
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
* the eigenvectors with negative eigenvalues of `S`;
* those of the correlation form over all components (`D = diag(√|Sᵢᵢ|)`; it is unit-invariant
  and sees negative variances) and over the positive-variance components;
* restricted supports: the min-eigenvectors of that correlation form restricted to the `k`
  largest components of each of those vectors, for every `k = 2 … n−1`. For `n > 8` they are
  built only from the most negative vector, which bounds the cost.

Before deciding, `M` and `e` are rescaled by an exact power of two `2ᵏ`.
`k` is chosen so that nothing overflows and no bit is lost. Feasibility, the certificate signs
and the vectors are unchanged by an exact power-of-two scaling, so the verdict does not depend
on `k` (proof in `_declared_decide`). A candidate that cannot be formed is skipped, never
turned into a rejection. The rule runs under `np.errstate(all="ignore")`, since every overflow in
it is handled explicitly, so it emits no RuntimeWarning even with `e` near the largest double.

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
      assumed, not proven;
    - the test is within the exact-work budget and `r` was not rounded. This always holds
      for `n ≤ 20`; otherwise a skipped or rounded test is flagged in `spectral_test`.
  * Every slip (certified infeasible, but accepted) is flagged `decision = "not_excluded"`, so
    `not_excluded` covers both feasible-but-unproven and infeasible-but-uncertified matrices.

*Returned matrix.* The candidates are, in order: `S` itself, then the eigenvalue-clip
projections `fl(G Gᵀ)` of `S′ = S + θ·diag(e)` in the scalings `(θ, A) = (0, I)`,
`(0, diag(√eᵢᵢ))`, `(¼, diag(√|S′ᵢᵢ|))` and `(0, diag(√(|Sᵢᵢ| + eᵢᵢ)))`, and finally the diagonal clip
`diag(max(Mᵢᵢ, 0))`, which always exists.
They are formed on the rescaled copy and scaled back exactly. At subnormal scale, the scaled-back
Gram candidates are often rounded out of PSD, so most such matrices are returned as
`not_excluded`.
* The first candidate that passes the strict rule and satisfies `fl(|candidate − M|) ≤ e` is
  returned, with `decision = "within_atol"`.
* If none qualifies but no certificate exists, the strict-passing candidate with the smallest
  worst ratio to `e` is returned, with `decision = "not_excluded"` and a `max_change_ratio`
  above 1: `M` is not proven to be within `e`, only not proven to be outside it.

`check_noise_covariance` returns the matrix together with a `NoiseCovarianceInfo`: whether it
was projected, the tested λ_min, `change = returned − M`, its maximum, its maximum ratio to
`atol`, and the `decision`.

*No slack factor.* Because the rule is complete, `e` should be the actual error bound, not an
inflated one.
A caller who inflates `e` by k accepts matrices up to k·`e` from PSD.

*Error bounds for computed matrices.* `congruence(A, B)` returns `sym(fl(fl(A B) Aᵀ))` and
`congruence_bound(A, B, b_atol=None)` a rigorous entrywise bound
`2γ_{2k+1}·fl(|A||B||A|ᵀ) + (1 + 2γ_{4k+2})·fl(|A| b_atol |A|ᵀ) + 2η(k(1 + ‖A‖_∞) + 1)` (k the
inner dimension, η = 2⁻¹⁰⁷⁴). It is valid for the raw product and its symmetrisation, relative
to `A B* Aᵀ` with `|B − B*| ≤ b_atol`. It follows from [HIGHAMMARY2019] eq. (3.5) and Lemma 2.2
(an inner product of length k has relative factors `1 + ψᵢ`, `|ψᵢ| ≤ γ_k`, in any summation
order) applied twice, with `(1 + γ_j)(1 + γ_k) ≤ 1 + γ_{j+k}`. The factor 2 and `γ_{4k+2}` cover
the rounding of the bound itself, and η covers gradual underflow. Typical use:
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
accessible to us, so the identity is derived here):
let `M = [[−F, W], [0, Fᵀ]]`. Then `e^{Mt} = [[e^{−Ft}, X(t)], [0, e^{Fᵀt}]]` with
`Ẋ = −F X + W e^{Fᵀt}`, `X(0) = 0`, whose solution is
`X(t) = ∫₀^t e^{−F(t−s)} W e^{Fᵀs} ds = e^{−Ft} ∫₀^t e^{Fs} W e^{Fᵀs} ds`. Hence
`Φ = (e^{MΔt})₂₂ᵀ` and `Q_d = Φ (e^{MΔt})₁₂`.

`van_loan_bounded` and `first_order_bounded` return a `BoundedDiscretization`: the same `(Φ, Q_d)`
plus an entrywise error declaration `atol = atol_rigorous + atol_estimated`, labelled in the
result metadata (`estimate` says what is estimated and how, `is_rigorous` is false whenever
there is an estimated part, `excludes` names error sources not covered at all). The bounds are
proven for finite `Δt > 0` only, so every public discretisation (`van_loan`, `first_order` and
both bounded forms) raises `ValueError` for any other `Δt`. A Python `int` beyond the float
range (`10**400`), `bool` and `str`/`bytes` raise the same `ValueError`. A finite `Δt` so large that `Φ`, `Q_d` or the bound overflows raises
`ValueError` ("the result overflows") instead of returning inf/NaN, so no "rigorous" result
carries an infinite `atol`. In addition:
* **Real numbers only**. `Δt` must be a real number: Python or NumPy integers
  and floats, `Fraction`, `Decimal`, or a 0-d array of one. Complex numbers (NumPy's
  included), strings, bytes-like objects and booleans are refused by type.
* **`expm` range guard**. `van_loan` and `van_loan_bounded` refuse
  `‖F·Δt‖₁ > 2⁴³ ≈ 8.8e12` before calling `scipy.linalg.expm`.
  - The relative condition number of the matrix exponential at `A` is at least `‖A‖₂` (Van
    Loan 1977; Higham, *Functions of Matrices*, 2008, §10.2). The rounding of `F·Δt` alone
    can therefore change `Φ` by `u·‖F·Δt‖`, about 0.1 % at the limit.
  - Far beyond the limit, SciPy's `expm` can run for minutes or return a finite, **wrong**
    `Φ` (e.g. `−I`).
  - The guard is normwise, so it also refuses some steps whose result is finite and was
    computed correctly before: a nilpotent `F` such as `[[0, 1e50], [0, 0]]` with `Δt = 1`
    has the exact `Φ = I + F·Δt`, and a strictly triangular `F` keeps its zero pattern under
    the rounding of `F·Δt`, so the normwise condition bound overstates its sensitivity. This
    costs completeness, not soundness: such a step raises `ValueError` instead of returning
    a result.
  - `W·Δt` is not limited: it enters `exp(M)` linearly, and for `F = 0` the result
    `[[I, WΔt], [0, I]]` is exact.
  - `van_loan_bounded` also runs its cheap-estimate range check (`‖FΔt‖ ≤ 700`) before
    `expm`. With `expm_conditioning="exact"` an overflowing exponential is refused before
    `expm_cond` runs, and SciPy's own overflow errors become the documented `ValueError`.
* **Saturated `atol`**. If the two finite parts of `van_loan_bounded`'s `atol` sum
  past the largest double, `atol` is the largest double.
  - The rigorous part is still covered, since `e_round` is at most the largest double.
  - Only the non-rigorous estimate is truncated, and `estimate` says so; the function still
    returns, with finite parts.

For `first_order_bounded` (`Q_d = G Qc Gᵀ Δt`) the error is `(1 + 4γ₃)Δt·e_W + 2u|Q_d| + 4η`:
the rigorous congruence bound `e_W`, scaled and widened for the product with Δt, plus an
underflow term (η = 2⁻¹⁰⁷⁴). The O(Δt²) truncation error is not included.

For `van_loan_bounded`, the rigorous part bounds the symmetrised product
`Q̂_d = fl(½ fl(Ĉ + Ĉᵀ))`, `Ĉ = fl(Φ̂Ê₁₂)`, against `sym(Φ̂Ê₁₂)`:
`2(γ_n·max(B, Bᵀ) + u|Q_d|) + 2(n + 2)η`, `B = |Φ̂||Ê₁₂|`.
* The entry (i, j) of the symmetrised product inherits ½γ_n(Bᵢⱼ + Bⱼᵢ), hence `max(B, Bᵀ)`.
* The η term covers gradual underflow. The model is
  `fl(x op y) = (x op y)(1 + δ) + ε`, |ε| ≤ η/2, and exact sums in the subnormal range.
* The proof is in the docstring.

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
failed delayed-measurement replay leaves it as it was, like the state, P and the history.
This matters in practice: with zero bias-noise densities, the bias block of the exact Q_d
is exactly zero, but `van_loan` leaves round-off of order 1e-36 there, which the strict rule
would reject (a tiny negative variance, a correlation above 1, or a negative eigenvalue of the
correlation form). A Q_d outside its declared error raises
`CovarianceError` and leaves the filter unchanged. The other internally formed covariances are
exact by construction and stay on the strict rule. `Qc = diag(σ²)` in `error_dynamics` and
`R = diag(σ²)` in `gnss_ins` are diagonal with non-negative entries, so they are PSD whatever
the rounding of σ².
* A negative σ in `GnssModel`, `altitude_events` or `heading_events` raises `ValueError`
  instead of being squared silently.
* `InsNoise` rejects a density whose square overflows. The UKF's predicted covariances are
  state covariances, not noise inputs; they are checked by Cholesky at the next draw.

### 1.3 EKF
Jacobians are user-supplied or computed by central differences with step
`δⱼ = ε^{1/3} max(1, |xⱼ|)` (balances O(δ²) truncation and O(ε/δ) round-off). The
measurement update is the Joseph-form linear update about `x⁻`, with an optional residual
function for angles.

### 1.4 UKF (scaled unscented transform)
Following Wan & van der Merwe (2000), eq. 15 and the surrounding text:
`λ = α²(n+κ) − n`, sigma points `χ₀ = x̄`, `χᵢ = x̄ ± (√((n+λ)P))ᵢ`,
`W₀^(m) = λ/(n+λ)`, `W₀^(c) = λ/(n+λ) + (1 − α² + β)`, `Wᵢ = 1/(2(n+λ))`.
The paper's prose (see SOURCES) states α "is usually set to a small positive value
(e.g., 1e-3)", κ "is usually set to 0", and β incorporates prior knowledge of the distribution
with a specific value optimal for Gaussians. The equation itself is an image in the copy we
read; the weight formulas satisfy Σ W^(m) = 1, the points reproduce the prior mean and covariance, and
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
`log₁₀(1/α²)` digits; that cancellation is gone.

What remains is inherent in the points. Sigma points `α√(n+κ)σ` from a mean of size `‖x‖`
are stored with `u‖x‖` absolute error, a relative `u‖x‖/(ασ)`, which grows as α or σ shrinks.
The stable form does not change it, and no rearrangement of the sum can.

*α has no default.* `MerweScaledSigmaPoints(n, alpha, beta=2, kappa=0)` and
`UnscentedKalmanFilter(x0, p0, points)` / `UnscentedKalmanFilter(x0, p0, alpha=…)` require α;
omitting it raises `TypeError` pointing here. No single α is right for every problem, and the
trade-offs are large, so no value is safe to apply silently.

*Selection guidance.*
* **Small α (≤ 1e-2)** puts the sigma points very close to the mean, so the UT degenerates to a
  second-order Taylor expansion there. On strongly nonlinear models this can give large errors
  and overconfident covariances (for example on the univariate nonstationary growth model of
  [ARULAMPALAM2002] §VI).
* **Strong nonlinearity, larger dimension:** a large α (0.5–1) spreads the points over the prior
  and tends to give more consistent covariances, at some cost in accuracy at the first update.
* **Mild and linear models:** α hardly matters.
* **What to do:** choose α from the kind of problem (how nonlinear the models are over the
  prior spread, and the dimension). Then confirm it with a Monte-Carlo NEES/NIS check on your
  own model (`consistency.py`), as for any UKF. The internal tests pass α explicitly; the values
  they use are not recommendations.

The update is `P⁺ = P⁻ − K S Kᵀ` (no `H` → no Joseph form), followed by symmetrisation; loss of
definiteness is reported at the next sigma-point draw.

**Method limitation: the UKF is not consistent under strong nonlinearity.** The scaled UT gets
the mean and covariance of a nonlinear map right only to second order; for a general quadratic in
n > 1 dimensions it misses the off-diagonal Hessian contributions to the variance. With small α
the sigma points sit close to the mean (±α√n·σ), so the UT degenerates to a second-order Taylor
expansion there. Under strong nonlinearity (for example range–bearing tracking with a prior
spread that is large relative to the range) both the EKF and the UKF can be strongly
overconfident at the first updates; they approach consistency once the posterior is small
relative to the nonlinearity. Always check NEES by Monte Carlo for the application; neither the
EKF nor the UKF is a substitute for a particle or iterated filter in this regime.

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
Each line is second order, so the global error is O(Δt²).
For constant body rate the attitude update is exact (round-off only).

**Gauss–Markov biases.** The bias estimate follows the noise-free model `ḃ = −b/τ` with its
exact transition `e^{−Δt/τ}`, and it enters the trapezoid at **both** ends of the step, as
`Φ = exp(FΔt)` decays `δb` continuously. Holding the start-of-step bias over the whole step
would leave a per-step mismatch `½Δt²/τ·b` and make the scheme first order in Δt when τ < ∞.
The neglected terms are O(Δt³) per step in the nominal state, i.e. second order globally. For
τ = ∞ the biases are constant. `strapdown_step(..., gyro_bias_tau, accel_bias_tau)` exposes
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

For real data these terms must be added (or absorbed: the GNSS-aided filter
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
the bias model unstable). `InsNoise.from_sensor_params` builds it from the
sensor-model parameters (scale factors have no state). It rejects a sensor whose bias has a
Gauss–Markov part together with either a random-walk part or a constant turn-on bias: the GM
state decays every bias estimate to zero, so the constant/RW part would need a second,
non-decaying state per axis. Constant + random walk remains allowed (the RW state
carries `b₀` through `P₀`).
Per IMU step, `F` is evaluated at the interval midpoint (mid-step attitude, mid-step GM bias
estimates `b e^{−Δt/2τ}`, averaged IMU) and discretised with Van Loan (default, exact for the
piecewise-constant F) or first order (`I + FΔt`, which is only first order globally).

### 3.3 Measurement update, injection and reset
Joseph-form update on the error state, then injection `p += δp, v += δv,
q ← q ⊗ Exp(δθ), b += δb` (Solà eq. 283) and covariance reset `P ← G P Gᵀ`,
`G = blockdiag(I₆, I − [½δθ]×, I₆)` (Solà eqs. 286–288). Aiding models (`linearize` returns
`(y, H, R)`): NED position, NED velocity, altitude (`H = −e_D`), heading
(`∂ψ/∂δθ` derived from `C_true ≈ C(I + [δθ]×)`, see `heading_jacobian`), airspeed
(`H_v = (v − w)ᵀ/|v − w|`, known wind).

**Input validation.** Each measurement checks its inputs when constructed and keeps its
own float64 copies: values must be finite (a NaN raises `ValueError: … non-finite …`) and `R` must pass `as_noise_covariance`
(scalar variances must be ≥ 0), else `CovarianceError`.

**Innovation gate.** Before an update the filter computes the NIS `yᵀS⁻¹y` against the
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
for `X ~ χ²(m)`). A gross outlier is never applied: without the gate, a large position outlier
with position–attitude correlation can inject a huge attitude correction and inflate `P_θθ`.
`gate_probability=None` disables the gate; there is then no protection against outliers and no
small-angle check on the injected `δθ̂`. A gate cannot tell a gross outlier from a filter that has
become overconfident (e.g. after an unmodelled manoeuvre); a run of consecutive rejections in
`rejections` is the signal to re-initialise.

### 3.4 Delayed measurements
The filter keeps `history` seconds of epochs (prior state, prior covariance, accepted
measurements, IMU pair). A measurement valid at an earlier epoch is gated against the prior at
that epoch, inserted there, and the filter replays all later IMU steps and accepted measurements;
the result equals processing at the time of validity to round-off. Gate decisions are
final: a measurement accepted earlier is re-applied on replay without re-gating, and a rejected
one is never stored. The update is **transactional**: the measurement is stored and the
replayed priors are committed only after the whole replay succeeded, so a measurement that raises
(invalid, degenerate geometry, non-PD `S`) leaves state and history untouched.
`t_valid` must be finite and lie on an IMU epoch (relative tolerance 1e-9): a `t_valid` later than
the filter time, or inside the history window but between IMU epochs, raises `ValueError`.
Measurements older than the history are still dropped, counted in `dropped_measurements` and recorded in `rejections` with `reason="outside_history"`.

### 3.5 Truth trajectories
`AnalyticTrajectory` takes closed-form `p, v, a` and 3-2-1 Euler angles with their rates; body
rates follow `p = φ̇ − ψ̇ sinθ`, `q = θ̇ cosφ + ψ̇ sinφ cosθ`, `r = −θ̇ sinφ + ψ̇ cosφ cosθ`
(equivalently `2 Im(q*⊗q̇)`), specific force `f_b = C_bn(a − g_n)`.
`coordinated_turn` (constant ω_b and f_b, closed form) and `manoeuvring_turn` (oscillating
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
  nonlinear problems — check NEES for each application. Under strong nonlinearity the UKF can be
  strongly overconfident (§1.4).
* The UKF has no default α: no single value suits every problem (§1.4). The caller must choose α
  and check NEES.
* Noise covariances formed by arithmetic with cancellation are rejected unless their round-off
  is declared with `atol` (§1).
  * With `atol`, the verdict is complete and monotone over the whole double range: a
    rejection is an exact proof.
  * It is not exact: an infeasible matrix that no certificate excludes is accepted, flagged
    `decision = "not_excluded"`.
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
  linearisation range.
* Pure-Python implementation: fine for studies, not a real-time implementation.

## References
See SOURCES.md: [SOLA2017], [WOODMAN2007], [WAN2000], [HIGHAMMARY2019], [ARULAMPALAM2002],
[RILEY2008], [NIMA-TR8350.2], [NIST-SP811].
Van Loan (1978) is cited for attribution only (not consulted; identity derived above).
