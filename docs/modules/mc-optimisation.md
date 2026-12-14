# Monte Carlo statistics and the optimisation workspace

Code: `python/aeroforge/service/mc_stats.py` (statistics), `experiments.py` (sampling schemes),
`optimiser.py` (drivers, finite differences, KKT check), `optimisations.py` (the workspace:
definitions, graph evaluation, drafts).

## 1. Monte Carlo statistics (random-mode experiments)

Every random-mode experiment result carries `statistics.outputs[<node.output>]`, also
available (at another confidence level or other quantiles) from
`GET …/experiments/{e}/statistics`, the service method `experiment_statistics` and the MCP
tool of the same name.

### Sampling

* `scheme: "iid"` (default): case `i` draws from `numpy.random.default_rng([seed, i])`, so the
  cases are independent and each is reproducible on its own (unchanged from before).
* `scheme: "lhs" | "sobol"` with `replicates: R`: `R` independently randomised designs of
  `m = samples / R` points each. Replicate `r` uses `default_rng([seed, r, tag])` (tag 1 for
  LHS, 2 for Sobol) to build `scipy.stats.qmc.LatinHypercube(d)` or
  `scipy.stats.qmc.Sobol(d, scramble=True, bits=52)` (LMS + digital shift). Its uniforms map to
  each distribution by the inverse CDF: normal `μ + σ Φ⁻¹(u)` (`scipy.special.ndtri`), uniform
  `a + u(b − a)`, triangular `scipy.stats.triang.ppf`. For Sobol, `m` must be a power of 2
  (SciPy's documentation: the nets lose their balance otherwise).

### Estimators and intervals

Notation: the `n` successful values `x₁…xₙ` of one output, in case order.

| quantity | formula | assumption |
|---|---|---|
| mean | `x̄ = (1/n) Σ xᵢ` | — |
| standard deviation | `s = sqrt(Σ(xᵢ − x̄)²/(n − 1))` | — |
| quantile `p` | Hyndman & Fan (1996) definition 7 (`numpy.quantile(..., method="linear")`) | — |
| mean interval (iid) | `x̄ ± t(1 − α/2, n − 1)·s/√n` | i.i.d.; exact for a normal output, CLT otherwise |
| quantile interval (iid) | `[x₍ₗ₎, x₍ᵤ₎]`, coverage `P(l ≤ B ≤ u − 1)`, `B ~ Binomial(n, p)` | i.i.d.; exact for a continuous output, at least that otherwise |
| mean (lhs/sobol) | `m̄ = (1/R) Σ m_r`, `m_r` = mean of replicate `r` | — |
| mean interval (lhs/sobol) | `m̄ ± t(1 − α/2, R − 1)·s_R/√R`, `s_R` = s.d. of the `m_r` | independent replicates; exact for normal `m_r`, CLT otherwise |
| quantile interval (lhs/sobol) | **none** | points within a replicate are not independent |

**Derivation of the t interval.** For i.i.d. normal `xᵢ`, `(x̄ − μ)/(s/√n)` has Student's t
distribution with `n − 1` degrees of freedom, so `P(|x̄ − μ| ≤ t(1 − α/2, n − 1)·s/√n) = 1 − α`.
The formula is the one in NIST/SEMATECH e-Handbook §1.3.5.2 (SOURCES.md [NIST-EHB-1352]).

**Derivation of the order-statistic interval.** For i.i.d. samples of a continuous output, each
sample falls below the population quantile `ξ_p` with probability `p`, independently, so the
count `B` below `ξ_p` is Binomial(n, p). `x₍ₗ₎ ≤ ξ_p` exactly when `B ≥ l`, and `ξ_p < x₍ᵤ₎`
exactly when `B ≤ u − 1`, so `P(x₍ₗ₎ ≤ ξ_p ≤ x₍ᵤ₎) = P(l ≤ B ≤ u − 1)`. For a discrete output the
event `x₍ₗ₎ ≤ ξ_p ≤ x₍ᵤ₎` contains that one, so the coverage is at least the binomial sum. The ranks are the
narrowest equal-tailed choice: `l` is the largest rank with `P(B ≤ l − 1) ≤ α/2`, and `u` the
smallest with `P(B ≥ u) ≤ α/2`. The reported `coverage` is `1 − P(B ≤ l − 1) − P(B ≥ u)`
(≥ 1 − α). When `n` is too small for one rank, that side is unbounded (`unbounded: "lower"` or
`"upper"`, its tail term 0). With neither rank, there is no interval. The ranks are those of
SciPy's `quantile_test(...).confidence_interval()`. SciPy's
docstring cites W. J. Conover, *Practical Nonparametric Statistics* (3rd ed., Wiley, 1999) and
H. A. David & H. N. Nagaraja, "Order Statistics in Nonparametric Inference", *Order Statistics*
(Wiley, 2005), ch. 7 (SOURCES.md [SCIPY-QUANTILE-TEST]); the derivation above is
self-contained. Each interval in the output carries this citation in its `source` field.

**Exact ties in the rank selection.** The ranks are chosen by comparing binomial tail
probabilities with `α/2` with no tolerance. When a tail equals `α/2` exactly in real
arithmetic (for example `n = 2`, `p = 0.5`, confidence 0.5: both tails are 0.25 = `α/2`),
floating-point rounding decides whether that rank qualifies. Either way the tie tail is
`≤ α/2` in exact arithmetic, so the coverage stays at least nominal, and the reported
`coverage` is that of the ranks actually chosen.

**Replicated randomised designs.** Each LHS point and each scrambled Sobol point is marginally
uniform on the unit cube (the LHS construction places each point uniformly in its cell, with
cells permuted at random; LMS + digital-shift scrambling makes each point uniform up to the
2⁻⁵² grid). So each replicate mean `m_r` is an unbiased estimate of the mean output. The `R`
replicates are randomised independently, so the `m_r` are i.i.d., and the t interval above
applies to them. With `R = 1` no interval is reported. The quantile point estimates use the
pooled points.

**Failures.** A case without a value is counted by reason: `invalid` (model validation),
the node's outcome (`failed`, `blocked`, `cancelled`), `no_scalar_output`, or `non_finite`. It is
never dropped silently. The statistics are over the successful cases. When any case
failed they are flagged `conditional_on_success`, with a warning that they may be biased if
failures depend on the inputs. With `lhs`/`sobol` there are two more effects, and the warning
names both. A replicate with failed points has its mean taken over its successful
points only, which breaks the design's stratification (LHS: one point per stratum of every
input) or balance (Sobol). The replicate means are still weighted equally (`1/R` each),
whatever the number of points behind them. `replicates_with_failures` lists those replicates
(`replicates_without_value` those with no successful point, which are left out).

**Cancelled runs.** Cases run in index order. When a run is cancelled, the case in flight
(if its analyses were cut short) is recorded with status `cancelled` and listed in
`statistics.cancelled_cases`. It is not a sample and not a failure, so the statistics
use the finished prefix, and the run is `complete: false`. Cases that never started are not
in the table.

**Convergence history.** The running mean and the interval half-width at up to 40 sample
counts (or replicate counts), geometrically spaced, plus the last. Each entry is recomputed
from the prefix, not from running sums.

**Reproducibility.** The statistics are a pure function of the stored per-case values in case
order. The rows are sorted by case index before use. The same seed therefore gives
byte-identical statistics, whatever the worker count or execution order.

## 2. Optimisation workspace

A study (`POST …/optimisations`, `define_optimisation`) names:

* **design variables** (`design_variables`): numeric model fields (JSON pointers) with `lower`, `upper` and
  optionally `initial`. The default is the base model's value, which must lie within the bounds. Units are
  checked against the field's dimension and converted to SI;
* an **objective**: a scalar output `node.output` of a runnable graph node, `minimize` or
  `maximize`, with an optional positive `ref` scale;
* **constraints**: `{output, comparator: "<=" | ">=", bound, ref?}`, with the bound's dimension
  checked against the output's unit;
* a **driver**: `SLSQP`, `trust-constr`, `COBYLA` or `differential_evolution` (SciPy), with
  `maxiter`, `tol`, and for DE `popsize`, `seed`; `max_evaluations` (≤ 10 000). `maxiter`
  and `max_evaluations` default by method when the definition is stored: 100 and 1000, and
  1000 and 10 000 for trust-constr (see **trust-constr termination**). For COBYLA, SciPy's
  `maxiter` counts function evaluations.

**Evaluation.** Each point applies the design variables to an in-memory copy of the frozen base
revision, validates it, and runs the graph for the objective and constraint nodes. Results are
therefore cached in the project's result store by input hash and carry their provenance: every
history entry lists the result keys and provenance classes. A point that fails (invalid model,
failed node) stops a gradient driver (`stopped: evaluation_failed`). For COBYLA and DE it is
`+inf` objective and infeasible.

**Scaling.** Drivers see `z = (x − lower)/(upper − lower) ∈ [0, 1]`, the objective
`sense·f/ref` and the margins `g/ref`. For `≤`, `g = bound − value`; for `≥`,
`g = value − bound`. `g ≥ 0` is feasible.

**Finite differences.** The step `h` is a fraction of each variable's bound range: by default
`ε^{1/3} ≈ 6.06e-6` for central differences and `ε^{1/2} ≈ 1.49e-8` for forward differences.
At a bound the central formula is replaced by the second-order one-sided formula
`(∓3F(z) ± 4F(z ± h) ∓ F(z ± 2h))/(2h)`, pointing into the box. Error of the derivative (Taylor
expansion; `ε_F` is the absolute error of one evaluation of `F`):

| formula | truncation | rounding |
|---|---|---|
| forward | `(h/2)·|F''|` | `≤ 2ε_F/h` |
| central | `(h²/6)·|F'''|` | `≤ ε_F/h` |
| one-sided second order | `(h²/3)·|F'''|` | `≤ 4ε_F/h` |

The defaults balance the two terms for `ε_F ≈ ε·|F|`, which suits closed-form nodes in double
precision. Iterative or noisy analyses have a larger `ε_F` and need a larger `relative_step`.
The result reports `steps_si` and the rounding bound `ε·max|F|/h`, which is a lower bound for
such analyses. Because the step is relative to the bound range, very wide bounds give coarse
gradients: `sin(x)` on `[−5e3, 5e3]` gets the step `H = 6.06e-2` in `x`, and the central
difference `cos(x)·sin(H)/H` is off by `1 − sin(H)/H ≈ H²/6 ≈ 6.1e-4` at every `x` (2.4e-11
on `[−1, 1]`).

**Result.** `optimum` (variables with `at_bound`, objective, constraint values, margins and
`satisfied`), `best_feasible`, `termination` (driver status and message, iterations; SLSQP's own
multipliers; trust-constr's final barrier parameter), `kkt`, `evaluations` (by purpose: driver,
gradient, KKT; failures), `finite_difference`, `iterations` and the full `history`.

**KKT check.** After the driver stops, the first-order conditions are checked at its final
point. The check uses FD gradients, and treats as active the constraints with
`|g| ≤ 1e-5·max(1, |bound|)` and the variables within `1e-5` of a bound (normalised). The
multipliers come from non-negative least squares on `∇F = Σ λⱼ∇gⱼ` (bounds as `±eᵢ`). The check
reports the stationarity residual, its relative value `‖r‖∞/max(‖∇F‖∞, |ref|)`, and a verdict
against `kkt_tolerance` (default 1e-4). Multipliers are in SI: objective unit per constraint
unit; bound multipliers in objective unit per variable unit. A maximised objective is checked
in minimisation form (negated). The scale leaves out |F|, so a constant offset in the
objective cannot loosen the check. The check confirms a first-order KKT point only to FD accuracy.
It proves no global optimum.

**Status.** `converged` only when the driver reported success, no evaluation failed and the KKT
check of the final point is `satisfied`. A driver's success says only that its own stop test
held, which can happen away from a KKT point (COBYLA on Hock–Schittkowski 76 can stop at its
final trust-region radius 3.1e-4 from x*). So a success whose KKT check is `not_satisfied` is
`solver_stopped_kkt_not_satisfied`, and one whose check did not run (`kkt_check` off, or the
budget ran out during the check) is `solver_stopped_kkt_not_checked`; `status_reason` gives
the residual or the reason. The other values are `not_converged` (the driver stopped without
success, or reported success after a failed evaluation or without an optimum, which
`status_reason` then says; read `termination.message` together with `kkt`), `stopped`
(`max_evaluations` reached, or an evaluation failed under a gradient driver) and `cancelled`
(also when the cancel arrives during the KKT check). Every status but `converged` has a
`status_reason`; a run ended by `maxiter` (`termination.maxiter_reached`) or by
`max_evaluations` names that limit and its value.
A derivative-free driver treats a failed evaluation as +inf and can report success at the edge
of the region it could evaluate, so its flag is not trusted then. The field is `status` in
`results.json` and in the optimisation list (`GET …/optimisations`, `list_optimisations`).
Results written before this rule keep the status they were written with. The list shows a
stored value that is none of these as `unknown`, with the value in `stored_status`.

**trust-constr termination.** SciPy's trust-constr uses its interior-point method here (the
variable bounds are inequalities). Its `gtol` stop tests the Lagrangian gradient and the
constraint violation but not the barrier parameter μ, so it can end at a point interior by
about μ: on HS65 with `tol = 1e-10` it stopped at μ = 6.4e-6 with |f − f*| = 6.4e-6. Only its
`xtol` stop also needs μ below `barrier_tol` (SciPy 1.18,
`_trustregion_constr/minimize_trustregion_constr.py`; `barrier_tol` is documented as "the
algorithm will terminate only when the barrier parameter is less than barrier_tol"). The
driver therefore passes `gtol = 0`, which no run can meet, and `xtol = barrier_tol = tol`
(1e-8 when `tol` is unset, SciPy's defaults): the run ends with μ < `tol` and a trust radius
below `tol`, or at `maxiter`. SciPy also fails a run whose constraint violation exceeds
`gtol` (status 4); with `gtol = 0` that test is applied with `tol` instead, as SciPy applies
it with `gtol = tol`. `termination.barrier_parameter` and `termination.barrier_tol` report
μ and the tolerance. To first order each active inequality keeps a slack μ/λ, so the scaled
objective is above its optimum by about μ per active inequality.

This stop takes more iterations, so trust-constr's defaults are `maxiter` 1000 and
`max_evaluations` 10 000, ten times the other drivers'. Measured at `tol` unset (central
differences): Hock–Schittkowski 21, 35, 65, 76 and 100 took 59–105 iterations and 145–945
evaluations (HS100 up to 1290 with one-ulp perturbations of f and c); a 10-variable
Rosenbrock 267 iterations and 6531 evaluations; a 12-variable quadratic with one linear
constraint 49 and 900. A gradient costs 2n evaluations with central differences, so
problems with many variables reach the evaluation budget before `maxiter`; the status is
then `stopped` and `status_reason` names `max_evaluations`. The default agent quota allows
1000 evaluations per run, so an agent sets `max_evaluations` for a trust-constr study.

**Safety.** A run never writes a revision or moves the head. `propose_optimum`
(`POST …/optimisations/{o}/draft`) offers a feasible optimum of a finished run as a **draft** on
the study's base revision, also for humans (`move_head = False`). An AI agent may propose only an
optimum whose KKT check is `satisfied` with no failed evaluation (the check, not the driver's
flag, is the evidence); a human may propose any finished feasible optimum.
AI-authored drafts are
`ai_agent` and only a human approves. Runs follow AeroForge's execution-limit rules: the memory budget and the node limits
are enforced while every evaluation runs, and node limits are the human default (graph limits only tighten them) unless a human session
passes `override_budget`. Agents cannot: the tools take no such argument and the service
refuses an agent principal.

**Resuming.** SciPy's drivers do not expose their state, so runs are not checkpointed with
`aeroforge.checkpoint/2`. Every driver here is deterministic: DE uses a seeded generator, one
worker and immediate updating. Every evaluation is cached by the graph. So re-running an
interrupted optimisation retraces the same points, takes the evaluated ones from the result
store and continues. The result is bit-identical to an uninterrupted run, provided the
analyses are deterministic.

## 3. Known limitations

* The web IDE's Studies panel (workspace tab) defines studies as JSON definitions (the service
  validates them), runs and cancels them, follows their progress, shows the statistics and the
  optimum with every KKT field as returned, and proposes an optimum as a draft. It has no
  structured form for definitions yet.
* There is no OpenMDAO driver: it would need OpenMDAO as a library dependency, and its SciPy
  driver duplicates the drivers here.
* Objectives and constraints are single top-level scalar outputs. Nested outputs and model
  constraint expressions (`constraints` section) cannot be used yet.
* trust-constr does not stop on `gtol` (see **trust-constr termination**): it needs the trust
  radius below `xtol` as well, which takes more iterations than SciPy's default stop (HS35:
  107 instead of 65) and ends at `maxiter` (`not_converged`, with the limit in
  `status_reason`) if the radius never gets there.
* SLSQP with a `tol` below what round-off allows can return mode 8 ("Positive directional
  derivative for linesearch") at an optimum that is already exact. The status is then
  `not_converged`, and the KKT check is the evidence.
* The t intervals are exact only for normal outputs (or normal replicate means). Otherwise
  they rely on the central limit theorem, with no bound on the error for small `n` or `R`.
* Failed cases make the statistics conditional on success. No correction is attempted.
* Evaluations run one after another (each graph run may use parallel nodes). There is no
  parallel population evaluation for DE.
