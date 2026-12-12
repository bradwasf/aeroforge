# Monte Carlo statistics and optimisation workspace: validation results

Cases and tolerances: `validation/reports/mc-optimisation-preregistration.md` (commit 644fc52,
committed before any case was run). Method: `docs/modules/mc-optimisation.md`. The measured
values below come from `validation/scripts/mc_optimisation_cases.py`, which writes
`validation/reports/mc-optimisation-results.json` (SciPy 1.18.1, NumPy 2.5.5, OpenMDAO 3.45.2
from the `oas-oracle` group, macOS arm64, 2026-12-12). The same checks run as tests:
`tests/test_mc_statistics.py`, `tests/test_optimiser_core.py`,
`tests/test_mc_optimisation_service.py` and `tests/test_optimisation_openmdao_oracle.py`
(66 passed, 1 strict xfail).

**Status: implemented.** Every pre-registered case passes except O2 for trust-constr (below).
The implementer ran these checks. "Numerically verified" needs an independent review. The
Sellar agreement with OpenMDAO cross-checks one problem: it does not benchmark-validate the
workspace.

## Deviations from the pre-registration, disclosed

1. **M3 failed on its first run (46 mismatched bounds), and the implementation was changed.**
   When `n` is too small for one of the two ranks, SciPy's `quantile_test` returns the bound
   that exists and NaN for the other. `quantile_interval` returned no interval at all. The
   tolerance (identical floats, SciPy NaN ⇔ `None`) was right, and the implementation was the
   weaker choice: a one-sided interval is still a valid distribution-free interval (the missing
   tail has probability 0 and the coverage is at least the nominal level). `quantile_interval`
   now reports the existing bound and names the unbounded side. After the change, M3 has
   0 mismatches. The tolerance was not changed.
2. **O2 fails for trust-constr**, as stated in the table. It is kept as a strict xfail with the
   reason, never skipped.
3. **O4**: SLSQP at `tol = 1e-12` reports mode 8, "Positive directional derivative for
   linesearch", so the study's status is `not_converged`. The pre-registered checks (optimum,
   multipliers, KKT) do not include the driver's status, and all pass. At SciPy's default tol,
   the same run reports success at the same optimum. This is listed as a limitation.
4. Added after the pre-registration, beyond it: interval outputs carry a `source` citation,
   checked by a test; trust-constr's final barrier parameter is reported in `termination`.
5. **Changed after the independent review (PR #93), with every case re-run:** the KKT check's
   scale is now `max(‖∇F‖∞, |ref|)` (|F| removed: a constant objective offset loosened it);
   a run that reports success after a failed evaluation, or without an optimum, is
   `not_converged` with a `status_reason`; an AI agent may propose only an optimum whose KKT
   check is `satisfied` with no failed evaluation. Re-running
   `validation/scripts/mc_optimisation_cases.py` gives the same verdicts and values for every
   case (the regenerated results differ only in one generated optimisation id).

## Monte Carlo statistics

| id | check | tolerance | measured | result |
|---|---|---|---|---|
| M1 | t interval coverage, 2000 × n = 50, 95 % | [0.93397, 0.96603] | 0.9455 | pass |
| M1b | mean s² vs σ² = 4.25 | \|z\| ≤ 3.29 | 4.23738, z = −0.658 | pass |
| M2 | quantile coverage p = 0.05 (n = 100) | c_exact = 0.98261 ± band [0.97299, 0.99222]; c_exact ≥ 0.95 | 0.9830 | pass |
| M2 | p = 0.5 | c_exact = 0.96480, band [0.95124, 0.97836] | 0.9515 | pass (0.00026 above the lower edge; see note) |
| M2 | p = 0.95 | c_exact = 0.98261, band [0.97299, 0.99222] | 0.9825 | pass |
| M3 | bounds vs SciPy `quantile_test`, 90 (n, p, confidence) cases, 180 bounds | identical floats; NaN ⇔ None | 0 mismatches (46 on the first run; deviation 1) | pass after the fix |
| M4 | NIST §1.3.5.2 example, lower / upper | ≤ 1.1e-6 each | 9.2582413497 (Δ 6.5e-7) / 9.2646786503 (Δ 3.5e-7) | pass |
| M4 | multiplier == `t.ppf(0.975, n−1)`, n ∈ {2, 10, 50, 1000} | exact | exact | pass |
| M5 | LHS replicate t interval coverage, 400 seeds × 10 × 64 | [0.91415, 0.98585] | 0.9500 | pass |
| M5 | scrambled Sobol, same | [0.91415, 0.98585] | 0.9500 | pass |
| M6 | statistics bytes: rerun, rows reversed, 1 vs 4 workers | byte-identical | identical | pass |
| M7 | planform area per case and mean/sd vs closed form | relative ≤ 1e-12 | 0.0 (case max, mean, sd) | pass |
| M7 | 99.9 % i.i.d. t interval contains E[S] = 15.4101785 m² | containment | [15.38003, 15.47566] | pass |
| M7 | LHS 8 × 50 replicate 99.9 % interval contains E[S] | containment | [15.40379, 15.41717] | pass |
| M8 | invalid cases counted, `n_total` all, `conditional_on_success` | exact | as required | pass |

Note on M2 at p = 0.5: the observed coverage 0.9515 is below the exact 0.9648 by 2.9 standard
errors. That is inside the pre-registered 3.29 SE band. The case is deterministic (fixed
seeds), so it was not re-run, and no claim is made beyond "within the band".

Mutation checks (each must make its case fail, and does): normal multiplier 1.95996 in place of
t fails M4 at n = 10 (`test_mutation_normal_multiplier_fails_m4`); lower or upper rank shifted
by one fails M3 (`test_mutation_shifted_rank_fails_m3`); ranks ⌊np⌋ ± 1 fail M3
(`test_mutation_floor_np_ranks_fail_m3`).

## Optimisation

| id | check | tolerance | measured | result |
|---|---|---|---|---|
| O0 | central / one-sided FD, sin(x)eʸ, 5 points | relative ≤ 1e-8 | max 4.9e-11 | pass |
| O0 | forward FD | relative ≤ 1e-6 | max 1.8e-8 | pass |
| O1 | Rosenbrock SLSQP: ‖x − 1‖∞, f, KKT | ≤ 1e-4, ≤ 1e-8, satisfied | 1.46e-6, 5.6e-13, satisfied (relative residual 2.7e-5); 193 evaluations | pass |
| O1 | trust-constr | ≤ 1e-4, ≤ 1e-8, satisfied | 2.4e-7, 1.5e-14, satisfied (2.7e-8); 480 evaluations | pass |
| O1 | differential evolution (seed 0) | ≤ 1e-3, ≤ 1e-6 | 0.0, 0.0; 3765 evaluations | pass |
| O1 | SLSQP through the graph (TEST-ONLY node) | as SLSQP | identical to the direct run | pass |
| O2 | SLSQP: ‖x − x*‖∞, \|λ − 2/3\|, violation | ≤ 1e-6, ≤ 1e-4, ≤ 1e-8 | 8.9e-16, 1.7e-13, 1.8e-15 | pass |
| O2 | COBYLA | ≤ 1e-5, ≤ 1e-3, ≤ 1e-6 | 2.1e-9, 5.2e-9, 4.2e-9 | pass |
| O2 | trust-constr | ≤ 1e-4, ≤ 1e-3, ≤ 1e-6 | 3.3e-5, **no multipliers**, 0.0 | **fail** (strict xfail) |
| O3 | Sellar through the graph vs the analytic KKT point: \|Δf\|, \|Δz₁\|, x and z₂, \|y₁ − 3.16\| | 1e-8, 1e-6, 1e-8, 1e-8 | 1.8e-12, 6.3e-13, 0.0 and 2.6e-13, 2.0e-12 | pass |
| O3 | multipliers ≥ 0, KKT | satisfied | λ(y₁) = 0.98684, bound multipliers 0.0062 and 0.9816; satisfied (5.1e-17); 49 evaluations | pass |
| O3 | vs the OpenMDAO docs' printed optimum: \|Δf\|, \|Δz₁\| | 1e-8, 1e-6 | 9.3e-11, 3.5e-9 | pass |
| O3 | vs OpenMDAO 3.45.2 SLSQP (oracle run): \|Δf\|, ‖Δx‖∞ | 1e-8, 1e-6 | 1.8e-12, 4.0e-13 | pass |
| O4 | Navion: \|Δm\|/m*, \|c_r − 2.4\|, \|W/S − 750\| | 1e-6, 1e-9 m, 1e-6 Pa | 1.4e-14, 0.0, 1.0e-11 Pa | pass |
| O4 | λ relative, μ relative, KKT | 1e-4, 1e-3, satisfied | 3.9e-12, 1.9e-10, satisfied; 25 evaluations | pass (driver status `not_converged`: deviation 3) |
| O5 | stopped at 6 evaluations, then full run: cache hits; optimum vs a fresh project | ≥ 6 cached; bit-identical | as required | pass |
| O6 | head, revisions and approvals unchanged; agent draft by `ai_agent`, head unchanged; agent `override_budget` refused | exact | as required | pass |

O2 trust-constr. SciPy's trust-constr stops on `gtol` with its barrier parameter at 3.2e-5
(also with `barrier_tol = 1e-10`). Its final point is interior: margins 3.5e-5 and 6.5e-5 are
above the KKT check's active tolerance (1e-5 times max(1, |bound|)). So no constraint is
treated as active, no multiplier is estimated, and the check reports `not_satisfied`. The
point itself is within 3.3e-5 of x*. The check works as designed: it reports what the point
is and does not round it to a KKT point. The O1 cases, which have no constraints, pass for
trust-constr.

O4 closed form: m* = 1402.95308673256 kg, λ = 0.0205960453973 (W/N)/Pa, μ = 4.31505488770
(W/N)/m on the root-chord upper bound. SLSQP's own multiplier (`driver_multipliers`) is
0.0205960454, which agrees.

Mutation checks (each makes its case fail, and does): constraint margin sign flipped fails O2
(`test_mutation_flipped_margin_sign_fails_o2`); central difference without ½ fails O0
(`test_mutation_central_difference_without_half_fails_o0`); one-sided stencil pointing out of
the box fails O0 (`test_mutation_one_sided_stencil_pointing_out_fails_o0`).

## Limitations found

* trust-constr gives no multipliers when it stops inside the barrier (O2). Use SLSQP or COBYLA
  when multipliers are needed.
* SLSQP with a very tight `tol` can report mode 8 at an exact optimum (O4). The KKT check,
  not the driver status, is the evidence.
* The coverage cases test normal, lognormal and smooth non-normal outputs at the sizes used.
  They do not bound the t interval's error for small `n` or `R` with heavy-tailed outputs.
