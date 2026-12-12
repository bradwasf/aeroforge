# Monte Carlo statistics and optimisation workspace: pre-registered cases and tolerances

Written 2026-12-12 on `feat/mc-optimisation`, after the implementation commit 3441535 and
**before** any validation case below was run. This file is committed on its own; the tests
that run the cases come in a later commit, and their tolerances must equal the ones here.
Results go to `validation/reports/mc-optimisation.md`.

**Disclosure of exploratory runs made before this file.** During development I ran:
Rosenbrock (start (−1.2, 1), the bounds of O1) with SLSQP, trust-constr, COBYLA and
differential evolution; min x² + y² subject to x + y ≥ 1 with SLSQP, trust-constr and COBYLA
(x → (0.5, 0.5), λ → 1); one 501-sample summary of normal draws (sanity print); and one
evaluation of the `sizing.constraints` node on the modified Navion of O4 at its base values
(wing loading 709.48 Pa, power loading 17.37 W/N), to check that the node runs. Observed:
SLSQP and trust-constr reached Rosenbrock's optimum within 1.5e-6; COBYLA did not
(maxiter exhausted at ‖x − x*‖ ≈ 0.09). For that reason COBYLA is **not** a Rosenbrock case
here. No other case below has been run.

Band convention. For a coverage count over `R` independent replicates with nominal
probability `c`, the acceptance band is `c ± 3.29·sqrt(c(1−c)/R)` (two-sided 99.9 % normal
approximation to the binomial). With fixed seeds every case is deterministic, so a case that
fails is reported as failed. It is not re-run with another seed.

## Monte Carlo statistics

| id | case | check | tolerance |
|---|---|---|---|
| M1 | t interval coverage. `Y = 3 + 2 X₁ − X₂`, `X₁ ~ N(0, 1)`, `X₂ ~ N(1, 0.5²)`, so `Y ~ N(2, 4.25)` exactly. R = 2000 replicates of n = 50 i.i.d. samples (`default_rng([seed, i])` draws through `experiments.cases`), 95 % | fraction of intervals containing μ = 2 | in 0.95 ± 3.29·sqrt(0.95·0.05/2000) = [0.93397, 0.96603] |
| M1b | same replicates | mean of s² over replicates vs σ² = 4.25 (s² unbiased) | within 3.29 standard errors, SE = σ²·sqrt(2/(n−1))/sqrt(R) |
| M2 | order-statistic quantile interval coverage. Lognormal output `Y = exp(0.3 + 0.5 Z)`, R = 2000 replicates of n = 100, p ∈ {0.05, 0.5, 0.95}, 95 %, true quantile `exp(0.3 + 0.5 Φ⁻¹(p))` | fraction containing the true quantile | in `c_exact ± 3.29·sqrt(c_exact(1−c_exact)/R)`, where `c_exact` is the interval's reported exact coverage (continuous output), and `c_exact ≥ 0.95` |
| M3 | oracle. `quantile_interval` vs SciPy `quantile_test(...).confidence_interval()` (two-sided; Conover 1999, cited in SciPy's docstring), n ∈ {5, 6, 10, 37, 100, 1000}, p ∈ {0.05, 0.1, 0.5, 0.9, 0.95}, confidence ∈ {0.9, 0.95, 0.99}, uniform samples | bounds | identical floats; SciPy NaN ⇔ our `None` |
| M4 | t multiplier: NIST/SEMATECH e-Handbook §1.3.5.2 worked example: N = 195, Ȳ = 9.261460, s = 0.022789, printed interval (9.258242, 9.264679) | both bounds from `t_interval` on the summary values | ≤ 1.1e-6 each. Derivation: the printed inputs are rounded to 6 decimals (±5e-7 on Ȳ; ±5e-7 on s gives ±5e-7·t/√N = ±7.1e-8 on the half-width), and the printed bounds too (±5e-7). The sum is 1.07e-6. Also `multiplier == scipy.stats.t.ppf(0.975, n−1)` exactly for n ∈ {2, 10, 50, 1000} |
| M5 | RQMC replicate interval coverage. `Y = exp(0.5 Z₁) + Z₂`, `Z ~ N(0, I)`, E[Y] = exp(0.125). Schemes `lhs` and `sobol`, 10 replicates × 64 points, 400 independent outer seeds, 95 % | fraction of replicate t intervals containing E[Y] | in 0.95 ± 3.29·sqrt(0.95·0.05/400) = [0.91415, 0.98585] (the t interval on 10 replicate means is approximate: it is exact only for normal replicate means) |
| M6 | reproducibility | statistics JSON of the same seed, (a) run twice, (b) from rows given in reverse order, (c) with `max_workers` 1 and 4 | byte-identical |
| M7 | end to end through the graph: fixture main wing, root chord `c_r ~ N(1.6 m, (0.05 m)²)`, tip 1.2 m, `planform.area` = `2·Δs·(c_r + c_t)/2` with Δs the y–z panel length, so E[S] = Δs(1.6 + 1.2), sd = Δs·0.05. n = 400 i.i.d. | (a) each case's area vs the closed form at its sampled chord; (b) reported mean and sd vs the same closed form on the sampled chords; (c) the reported 99.9 % t interval contains E[S]; (d) LHS 8 × 50: the replicate 99.9 % interval contains E[S] | (a) and (b) relative 1e-12; (c), (d) containment (each fails with probability 0.1 % under the model) |
| M8 | failure accounting | an experiment whose cases include invalid models | `n_failed` equals the number of invalid cases, `n_total` counts every case, `conditional_on_success` true |

Mutation checks (tests that must fail on a wrong implementation): (i) replacing the t
multiplier by the normal quantile 1.95996 must make M4 fail at n = 10 (2.262 vs 1.960);
(ii) shifting the lower or upper order-statistic rank by one must make M3 fail; (iii) a
quantile interval that uses ranks `⌊np⌋ ± 1` must fail M3.

## Optimisation

Default finite differences: central, step ε^{1/3} of each bound range.

| id | case | check | tolerance |
|---|---|---|---|
| O0 | finite-difference gradient of `F(x, y) = sin(x)·exp(y)` on [0, 2]², interior point (0.7, 1.3) and points on each bound | central (and one-sided second order at a bound) vs analytic gradient; forward vs analytic | relative error ‖g_fd − g‖∞/‖g‖∞: central and one-sided ≤ 1e-8; forward ≤ 1e-6. Theory (span 2, |F⁽ᵏ⁾| ≤ e² ≈ 7.4): central truncation h²/6·|F'''|·span³ and rounding ε·|F|/h are both about 1e-10 relative; forward truncation h/2·|F''|·span² and rounding 2ε·|F|/h are about 4e-8 and 2e-8 relative |
| O1 | Rosenbrock `100(x₂ − x₁²)² + (1 − x₁)²`, x₁ ∈ [−2, 2], x₂ ∈ [−1, 3], start (−1.2, 1); SLSQP tol 1e-12, trust-constr tol 1e-12, differential evolution (seed 0, tol 1e-10, maxiter 300) | ‖x − (1, 1)‖∞; f; KKT check | SLSQP and trust-constr: ≤ 1e-4, f ≤ 1e-8, KKT `satisfied`. DE: ≤ 1e-3, f ≤ 1e-6. Also SLSQP through the graph (TEST-ONLY node reading two model coordinates), the same tolerance |
| O2 | min `(x₁ − 2)² + (x₂ − 1)²` s.t. `x₂ − x₁² ≥ 0`, `x₁ + x₂ ≤ 2`, x ∈ [−3, 3]², start (0, 0.5). Convex, so the KKT point is the global minimum: x* = (1, 1), λ₁ = λ₂ = 2/3, f* = 1 (derivation in the test) | x, NNLS multipliers, max violation | SLSQP (tol 1e-12): ‖x − x*‖∞ ≤ 1e-6, |λ − 2/3| ≤ 1e-4, violation ≤ 1e-8. trust-constr (tol 1e-10): ≤ 1e-4, ≤ 1e-3, ≤ 1e-6. COBYLA (tol 1e-10, maxiter 2000): ≤ 1e-5, ≤ 1e-3, ≤ 1e-6 |
| O3 | Sellar as stated in the OpenMDAO docs ("Optimizing the Sellar Problem"): min x² + z₂ + y₁ + e^{−y₂} s.t. 3.16 − y₁ ≤ 0, y₂ − 24 ≤ 0, x ∈ [0, 10], z₁, z₂ ∈ [0, 10], start x = 1, z = (5, 2); disciplines y₁ = z₁² + z₂ + x − 0.2y₂, y₂ = √y₁ + z₁ + z₂ (solved in closed form in a TEST-ONLY graph node). SLSQP tol 1e-10 through the graph | vs the analytic KKT point (x = z₂ = 0 on their bounds, y₁ = 3.16 active ⇒ z₁* = 0.1 + sqrt(3.17 + 0.2·√3.16), f* = 3.16 + exp(−(√3.16 + z₁*))) and vs the OpenMDAO docs' printed optimum (z₁ = 1.97763888, x and z₂ ≈ 1e-14, f = 3.1833939517319023) | |f − f*| ≤ 1e-8; |z₁ − z₁*| ≤ 1e-6; x, z₂ ≤ 1e-8; |y₁ − 3.16| ≤ 1e-8; multipliers ≥ 0 and KKT `satisfied`; |f − 3.1833939517319023| ≤ 1e-8; |z₁ − 1.97763888| ≤ 1e-6 (8 printed digits). Oracle (OpenMDAO 3.45.2 from the `oas-oracle` group, its ScipyOptimizeDriver SLSQP on the same problem): |Δf| ≤ 1e-8, ‖Δx‖∞ ≤ 1e-6 |
| O4 | aircraft model: the Navion (`data/reference/navion`) with `geometry.reference` removed (so S is the main-wing planform area) and a TEST-ONLY stall requirement (it feeds no output used); node `sizing.constraints`. Variables: MTOM m ∈ [1000, 1600] kg, root chord c_r ∈ [1.8, 2.4] m. Minimise `aircraft_power_loading` = P/(m g₀) s.t. `aircraft_wing_loading` = m g₀/S(c_r) ≤ 750 Pa. SLSQP | vs the closed form: power loading falls with m, the constraint limits m, and S grows with c_r ⇒ c_r* = 2.4 m (upper bound), m* = 750·S(2.4)/g₀; λ = P·S/(m*² g₀²) [(W/N)/Pa]; bound multiplier μ = λ·m* g₀·Δs/S² [(W/N)/m], with S(c_r) = 2Δs(c_r + c_t)/2 from the section coordinates | |m − m*|/m* ≤ 1e-6; |c_r − 2.4| ≤ 1e-9 m; |wing loading − 750| ≤ 1e-6 Pa; λ relative ≤ 1e-4; μ relative ≤ 1e-3; KKT `satisfied` |
| O5 | resume by replay: O4 with max_evaluations = 6 (stops), then the full O4 definition in the same project; and the full definition in a fresh project | the second run takes ≥ 6 graph results from the cache; its optimum vs the fresh project's | exact (bit-identical optimum, objective and evaluation count) |
| O6 | safety | after O4: head, revision count and approvals unchanged; `propose_optimum` (agent) makes a draft authored by `ai_agent` with the optimum values, head unchanged; an agent passing `override_budget` is refused | exact |

Mutation checks: (i) flipping the constraint margin sign makes O2 fail; (ii) a central
difference without the 1/2 factor makes O0 fail; (iii) swapping the one-sided stencil's
direction at a bound makes O0 fail.

Status claims after the run: Monte Carlo statistics and the optimisation workspace at most
**implemented** (the cases above are analytic and oracle checks by the implementer; the
"numerically verified" class needs a reviewer other than the implementer). Sellar agreement
with OpenMDAO is a cross-check of one problem, not benchmark validation of the workspace.
