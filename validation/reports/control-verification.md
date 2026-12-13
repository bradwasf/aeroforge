# Independent verification report: `aeroforge.control` (PR #22, branch `feat/control`)

Reviewer: independent verification agent (not the implementer). Branch `verify/control`, based
on PR head `e17e7eb`. Environment: python-control 0.10.2, NumPy 2.5.5, SciPy 1.18.1, CPython 3.13
(uv.lock). I did not rely on the PR's docs, tests or validation report. Every reference value
below comes from an analytic derivation written in the test, or from an oracle I wrote that
shares no code with the implementation (`tests/control_verify_oracle.py`, the contract executor
in `tests/verify_control_contract.py`). I fixed the tolerances before running and justified them
in each test module. All numbers below were copied from actual runs.

Run: `uv run pytest tests/verify_control_*.py` (commit `e440643` adds `verify_*.py` to
`python_files`, so a plain `uv run pytest` now collects these suites too).
Result on this branch: **all pass, 10 strict xfails = open defects**. Three further defects were
trivial, and I fixed them in separate commits (see §8). Full suite: 133 passed, 13 xfailed before
those fixes.

## Decisions this report relies on

- **Accuracy policy:** Results outside a verified regime or computed without rigorous bounds must be flagged (`unverified` / `unvalidated`); bounds are called "proven" only where exact arithmetic proves them (never "certified").
- **Optional `control` extra and `matplotlib` acceptance:** `python-control` (which requires `matplotlib`) is an optional `aeroforge[control]` extra so `import aeroforge` stays lean and loads neither package. `matplotlib` 3.11.2 and its closure are accepted for pip installation under GPL-3.0-or-later (FreeType elected GPL-2.0-or-later; Qhull not loaded on the control path; fonts as separate data files; component licence IDs on the per-package review list). Bundling/redistribution of `matplotlib` remains `needs-review` pending DejaVu and Adobe AFM licence texts.
- **Exact margins for loops of order ≤ 20 (stdlib integer arithmetic):** Loops with ≤ 20 states (or transfer-function degree ≤ 20) are analysed in `aeroforge.control.exact` using Python stdlib `int`/`Fraction`/`math` (Berkowitz/determinant-lemma rational TF, Descartes/VCA real-root isolation, exact Routh stability, exact level-set peak bounds with `value ≤ peak ≤ upper`); loops above order 20 use the floating-point path flagged `unverified`. *Round-6 budget amendment (§19.4):* one shared 20 s wall-time budget per public call, a 60 000-bit polynomial-coefficient guard, and Mahler root-separation bisection caps; exhausting any guard falls back to the first-order floating-point path flagged `unverified` (`reason = "exact_budget"`).

## 1. The python-control `stability_margins` claim (reproduced, genuine)
The loop is the pitch-attitude-hold loop broken at the elevator. It is built from the PR's
synthetic longitudinal model at ts = 0.02 s and is 5th order, with poles at |z| = 1, 0.9781 (×2)
and 0.99973 (×2).

| Quantity | python-control `stability_margins(L, returnall=True)` | Grid-free oracle (and PR locator) |
|---|---|---|
| gain crossovers (rad/s) | 0.8208, 1.8690, 1.8783, 4.6059 | 4.602106606 (only one) |
| \|L\| at those (NumPy resolvent) | 2.205, 1.782, 1.785, 0.9984 | 1 |
| PM (deg) | −171.16, 130.81, 164.15, 71.89 | 71.907342 |
| phase crossovers | 0.2631 rad/s (arg L = −77.2°, not on the real axis), GM 1.143 | π/dt = 157.08 rad/s, GM 38.012 (31.60 dB) |

With `returnall=False` (default) python-control returns PM 71.888° at 4.6059 rad/s, which is
near the true value. It also returns **GM 1.143 at 0.263 rad/s**, which is spurious. The PR's
headline "PM −171°" is the first entry of the `returnall` list. The default call's real failure
is the gain margin.

**Cause (python-control 0.10.2 `control/margins.py`, verified by reading the source).**
`method='best'` uses the `poly` path unless the `_likely_numerical_inaccuracy` heuristic fires,
and here it does not. The `poly` path forms `num(z)num(1/z) − den(z)den(1/z)` (and the analogous
real-axis polynomial) from transfer-function coefficients and finds the roots with `np.roots`.
`_z_filter` then keeps every root with `||z| − 1| < eps^(1/len(p2))` (≈ 0.038 for degree 10). It
**never re-evaluates L** at the accepted roots. With five poles within 0.022 of z = 1, the
coefficient polynomials are so ill-conditioned that the perturbed roots pass this filter. Also,
`zarg < π` excludes z = −1, so a phase crossover at the Nyquist frequency is never reported;
`method='frd'` also reported no GM for this loop.

**Verdict:** this is a genuine numerical-robustness defect in python-control 0.10.2, not a
misuse. The input is a valid, proper, discrete-time SISO state-space loop. The PR's decision to
replace `stability_margins` is justified. Pinned by
`verify_control_margins.py::test_python_control_stability_margins_reports_spurious_crossovers`.

## 2. Margin algorithm (`lti.crossovers`, `loop_margins`, `disk_margin`)
**Oracle (independent, grid-free).**
- Gain crossings are the imaginary-axis zeros of `1 − L(−s)L(s)`, computed as eigenvalues of a
  Hamiltonian-type matrix (Boyd–Balakrishnan–Kabamba construction, written out for SISO).
- Real-axis crossings are the invariant zeros of `L(s) − L(−s)`, computed with a Rosenbrock
  pencil.
- Discrete loops are mapped exactly by the Cayley transform `z = (1+s)/(1−s)`. I checked this
  identity numerically to 1e-12 rather than assuming it.
- Every candidate is confirmed by a sign change in a tiny bracket and refined with Brent's method.

Tolerances: crossing count exact; frequency 1e-9 relative.

| Check | Result |
|---|---|
| All 7 autopilot workflows, every actuator loop (30 crossings) | count identical, max relative frequency difference **1.8e-12** |
| 3 gain crossovers around a ζ = 0.01 resonance; ζ = 1e-3 resonance (1 %-wide \|L\|>1 band); conditionally stable loop (2 phase crossovers); open-loop unstable `2/(s−1)` (crossover at ω = 0); non-minimal realisation | all identical to the oracle |
| `2/(s−1)`: PM = 60°, ωgc = √3, GM = 1/2 at ω = 0 (analytic) | pass, 1e-9 rel |
| Discrete `Kh/(z−1)`, Kh = 1.99, crossover 3 % below Nyquist (analytic PM = 90° − ωh/2) | pass |
| Lightly damped (r = 0.995) pole pair at 0.97π plus integrator | identical to oracle |
| Hidden unstable mode (non-minimal) → reported internally unstable (DM 0, Ms inf) | pass |
| Nyquist winding count Z = P − N_ccw vs the module's stability verdict (7 loops, stable and unstable, 1–2 RHP open-loop poles) | all agree |

**Defects found:** D1–D3, D8 and D9 in §7.

## 3. LQR / LQI (`lti.lqr`, `lti.lqi`)
I derived the reference relations in the test module docstring.

| Check | Tolerance | Measured |
|---|---|---|
| CARE normwise backward error (long. 4-state / lat. 4-state, SISO) | ≤ 1e-11 | 4.5e-15 / 8.6e-16 |
| DARE backward error (ZOH, h = 0.02) | ≤ 1e-11 | 1.4e-16 / 4.6e-16 |
| K = R⁻¹BᵀP, K = (R+BᵀPB)⁻¹BᵀPA | 1e-10 / 1e-9 rel | pass |
| Kalman identity \|1+L\|²R = R + ‖Q^½ΦB‖² on 2000 frequencies | 1e-9 rel | pass; min \|1+L\| = 1.00034 / 1.00038 |
| Discrete identity (1+L)\*(R+BᵀPB)(1+L) = R + (ΦB)\*Q(ΦB) on 1500 points of the unit circle | 1e-9 rel | pass |
| Every gain crossover has \|PM\| ≥ 60° (oracle crossings) | — | 85.98° / 100.54° |
| LQI augmentation equals the documented `[[A,0],[−Ct,0]]` / `[[A,0],[−h Ct, I]]` | bitwise | pass |
| LQI steady state: Ct x = r under random constant state disturbances (continuous and discrete, 2 tracked outputs) | 1e-10 abs | pass |
| Bad Q size, D ≠ 0, unknown tracked name → ValueError | — | pass |

My first draft normalised the Riccati residual by ‖Q‖ alone and assumed cond(P) < 1e4. That
assumption is false for the 5-state model that includes altitude (cond P = 9.5e7). I corrected the
normalisation to the standard normwise backward error; I did not change the tolerance. Measured
on that 5-state model, the backward error is 1.7e-7 (D10).

## 4. PID and controller contract
- **Derivative discretisation (my derivation).** Backward Euler `s → (z−1)/(hz)` applied to
  `kd s/(tf s+1)` gives `kd(z−1)/((tf+h)z − tf)`, i.e. `ad = tf/(tf+h)` and `bd = kd/(tf+h)`. The
  implementation matches the impulse response for tf ∈ {0, 0.03, 0.5} to 1e-12 rel.
- **Anti-windup.** For constant error under saturation, back-calculation converges to the analytic
  fixed point `v − u_max = ki e / kt` (1e-9 rel). Conditional integration freezes within one
  increment above the limit and resumes when `ki e` changes sign. The `di > 0` test in code is
  equivalent to the contract's `ki e > 0` because h > 0.
- **Executor parity.** I wrote `RefExecutor` from docs/contracts/controller.md only and compared
  it with `ControllerExecutor` at a tolerance of 1e-12·max(1,|signal|) per sample, fixed in
  advance. Max |difference|:
  - altitude hold with autothrottle, 3 PID blocks, saturating, engaged: **2.2e-16** over 2500
    steps;
  - heading hold (wrap, state-space yaw damper): **2.1e-15**;
  - multi-rate, linear/hold schedules, all three anti-windup modes, measurement/error filtered
    derivative, state-space block with offsets and x0: **1.8e-15**.

  The two executors agree to round-off but **not bit-for-bit**, because the contract does not fix
  the summation order (A5).
- **Bumpless transfer.** After `engage`, the first step reproduces the start values (1e-15).
  Cascade engagement through `sig_*` works.

## 5. Sign conventions (autopilot workflows)
I built my own physically signed model (`verify_control_signs.py`). Its magnitudes are synthetic
and deliberately differ from the PR's model. Every derivative sign is argued from first principles
in the module docstring together with docs/conventions.md (positive deflection → negative moment).
No textbook numbers are used; I did not re-read SLJ2016 for this. The model has a divergent
spiral, as many real aircraft do.

| Workflow | First action | Closed loop (reviewer's executor on SciPy-expm ZOH plant) |
|---|---|---|
| pitch damper | q > 0 → elevator > 0 (TE down, nose down) ✓ | q transient decays ✓ |
| pitch hold | +θ cmd → elevator < 0 ✓ | tracks within 2 % ✓ |
| altitude hold | +h cmd → sig_theta_cmd > 0, elevator < 0 ✓ | tracks within 2 % ✓ (with throttle trim 0.5; see D6) |
| airspeed (throttle) | +V cmd → throttle above trim ✓ | tracks within 2 % ✓ |
| yaw damper | r > 0 → rudder > 0 (TE left, nose left) ✓ | Dutch roll ζ ≥ 0.4; only the slow real spiral pole remains unstable, and it is flagged by a warning (a washed-out yaw damper need not stabilise the spiral) |
| roll hold | +φ cmd → aileron < 0 ✓ | tracks within 2 % ✓ |
| heading hold | +ψ cmd → sig_phi_cmd > 0, aileron < 0 ✓ | tracks within 2 % ✓ |

The sign guards (`_check_sign`) reject a model with a flipped actuator column (3 cases).

## 6. System identification and robustness
All bands were fixed in advance: binomial 99.9 % central intervals for counts, and ±3.5 standard
errors for means.

| Check | Band | Measured |
|---|---|---|
| ARX MSE ratio N = 1000 vs 16000 (50 seeds; theory 16) | [9, 24] | 15.17 |
| ARX 95 % CI coverage, 400 trials, 4 parameters | [364, 393] | 383, 383, 382, 384 |
| ARX standardised errors: mean / variance | \|mean\| < 0.175, \|var−1\| < 0.25 | ≤ 0.031 / 0.948–1.045 |
| OE coverage, 200 trials | [179, 198] | 187, 193, 193, 191 |
| OE bias (mean − truth)/se | < 3.5 | 0.08, 0.48, 1.28, −1.17 |
| ARX on OE data is biased (max \|bias\|/se) | > 10 | 143 |
| OE no overfit: training σ̂²/σ² and fresh-data validation MSE/σ² (40 trials) | 1 ± 0.025 | 1.011 / 1.008 |
| FRF, periodic multisine, boxcar: H1 exact; coherence 1 | 1e-9 | 6.8e-15; 6.7e-16 |
| FRF noise variance vs `P s²/(n_seg\|U_k\|²)` (2520 bins) | 1 ± 0.07 | 0.958; normalised mean error 0.0073 (bound 0.069) |
| Whiteness / independence test size at α = 0.05 (400 trials, coloured input) | [7, 36] | 26 / 19 |
| Both tests reject an under-modelled ARX(1,1) | — | pass |
| Monte Carlo: deterministic per seed; stable flag and spectral radius vs the reviewer's own closed loop (60 samples, both outcomes) | 1e-12 | pass |

## 7. Open defects (strict xfails, `@pytest.mark.xfail(strict=True)`)

> **Status update:** all ten were fixed on `feat/control` by the implementer, and their xfail
> markers were removed. See §11. This table is kept as the reviewer wrote it.

| # | Severity | Location | Defect | Test |
|---|---|---|---|---|
| D1 | **high** | lti.py:288-297 (`_default_omega`), used by lti.py:419 | The search range comes only from pole and zero magnitudes (`[min/100, max·100]`), not from the loop gain. A continuous loop whose crossover is outside that range is missed silently. Example: `2e4/(s(s+1))` has true PM 0.405° at 141.4 rad/s; the module reports **PM = inf, DM = inf**. Discrete loops in `analyse` are capped at π/dt, so they are affected only below the lower bound. | `test_high_gain_crossover_outside_default_range` |
| D2 | **high** | lti.py:360 | `disk_margin` uses the same range. For the D1 loop it reports α = 0.667 at the range end (100 rad/s), while Ms = 141.4 implies α ≤ 0.0071. | `test_disk_margin_consistent_with_ms_for_high_gain_loop` |
| D3 | medium | lti.py:296-297 | A loop with no non-zero poles or zeros (`k/s`) gets the fixed range [1e-3, 1e3]. `1e-4/s` gives PM inf instead of 90°. | `test_low_gain_integrator_crossover` |
| D4 | medium | analysis.py:75, 166 | `analyse` treats a controller input that the plant does not output (a typo, or e.g. `nz` absent) as an external input. The loop is silently left open and no error is raised. | `test_analyse_rejects_unknown_measured_channel` |
| D5 | medium | lti.py:69 → analysis.py summary, robustness.py:122 | A pole at z = 0 (e.g. the PID x_prev state when tf = 0) maps to s = −inf, so ζ = NaN. `summary()['min_damping']` and Monte Carlo `min_damping` become NaN. | `test_deadbeat_pole_has_finite_damping` |
| D6 | medium | autopilot.py:41, 196 | With the default trim (0), the throttle block's bias equals its `DEFAULT_LIMITS` lower bound, so the speed loop can only add thrust. The linear analysis ignores limits and reports a stable design with no warning, while the contract executor diverges on a +5 m altitude step. | `test_default_trim_on_throttle_limit_is_flagged` |
| D7 | medium | pid.py:144 (contract silent) | One NaN telemetry sample is accepted and leaves the integrator NaN permanently. | `test_executor_rejects_nan_telemetry` |
| D8 | low | lti.py:419 (documented limitation) | An \|L\|>1 band narrower than the grid spacing is missed with no warning. In the ζ = 1e-5 test the hidden crossover has **PM 11.5°** (the module reports inf). | `test_resonance_narrower_than_grid` |
| D9 | low | lti.py:449 | An imaginary-axis pole of L makes Im L change sign through infinity. Brent converges onto the pole and reports a phase crossover with GM 2.0e-12. | `test_imaginary_axis_pole_not_a_phase_crossover` |
| D10 | low | lti.py:586, 638 | For the ill-conditioned CARE (altitude weighted, cond P = 9.5e7), the SciPy Schur solution has backward error 1.7e-7 and relative error about 1e-7; one Newton–Kleinman step reduces it to about 1e-10. `are_residual` normalises by ‖Q‖, so it would report about 4e-4 for this correct-to-1e-7 P. No accuracy diagnostic is provided. | `test_ill_conditioned_care_backward_error` |

Nits (no test):
- `retune` resets the integrator from `last_v`, which drops the one integral increment `ki h e`
  applied after `last_v` (pid.py:181).
- A NaN transfer function raises `LinAlgError` from python-control rather than `ValueError`.
- `delay_margin` of a discrete loop is a continuous-time delay; only whole-sample delays exist in
  the executor.

Recommended fix for D1–D3, D8 and D9: use the oracle's Hamiltonian/pencil approach (with the
Cayley map for discrete loops) to locate crossings exactly, or at least to *count* them and
cross-check the grid result. Also derive the frequency range from the gain (for example, include
|L| asymptotes) and from closed-loop poles.

## 8. Defects fixed by the reviewer (separate commits; tests turned into regular tests)
- `f69fe1b` PIDGains accepted `tf = NaN` and NaN limits (`tf < 0` and `u_min > u_max` are both
  False for NaN; a NaN limit silently became "no limit"). It also accepted `ts = inf`.
- `81d72af` `contract._ratio`: `ts = inf` raised `OverflowError` instead of `ValueError`.
- `4ad40ad` `engage` read the measured and reference channels before checking whether the start
  source was present, contrary to the contract text, and a missing channel raised `KeyError`
  rather than `ValueError`.

## 9. Contract ambiguities (docs/contracts/controller.md) for a Rust implementation

> **Status update:** A1–A11 are resolved in the contract text (§11).
- **A1** Initial state is not stated: integrator `I` and `D_prev` at construction (the Python
  code uses 0); `x_prev` is covered.
- **A2** Defaults for omitted fields are not stated: `derivative.source` / `tf`,
  `anti_windup.method` (the executor uses `"none"`; the `PIDGains` class default is
  `back_calculation` with kt = 0, which behaves the same), `kt`, `output_bias`, missing `gains`
  keys, `wrap_error`, `interpolation` (`linear`), and per-field `null` limits.
- **A3** Reading an actuator channel written by a *later* block: the Python executor returns the
  controller's previous-step command, not the simulator-supplied "current command". The two
  readings differ, for example under a simulator rate limit (`test_actuator_read_semantics_...`).
  The contract must say which.
- **A4** Timing: telemetry is sampled at the start of the step and the command is held over
  `[k h, (k+1) h)`, which means zero computational delay. The contract does not say how this
  relates to the simulator integration step, actuator dynamics or rate limits, or whether
  `engage` may be called at k > 0 (including the multi-rate phase for blocks with
  `k mod n ≠ 0`).
- **A5** "Bit-for-bit up to round-off" is unattainable as written. The contract gives no
  evaluation order (`I + ki h e + kt h (u − v)` left-to-right vs `I + (ki h e + kt h (u − v))`;
  `(ki h) e` vs `ki (h e)`). Measured difference: ≤ 2.1e-15. Either specify the order or state a
  tolerance.
- **A6** `wrap_error`: the remainder definition is not given (Python uses IEEE `remainder`, which
  Rust std lacks), only the half-open interval. With `derivative.source = "error"` and wrapping,
  the wrapped error jumps by 2π and produces a derivative kick of `2π kd/(tf+h)`. The contract
  should forbid that combination or specify the behaviour.
- **A7** `hold` schedule at exactly a breakpoint (Python takes the new segment's value) and
  behaviour before t0 (clamped to the first value) should be explicit.
- **A8** Engagement with `u0` outside `[min, max]`: the integrator is set beyond the limit and the
  output clips, so engagement is not bumpless. State-space blocks have no engagement (`x0` only).
- **A9** NaN/inf telemetry handling is unspecified (see D7).
- **A10** `derivative.source = "rate"` ignores `tf` (implied, not stated). Telemetry `nz` and
  `gamma` have no sign or units definition in docs/conventions.md.
- **A11** Conditional integration uses a strict `v > max`. The case `v == max` integrates; this
  should be stated.

## 10. Recommended status
- `pid`, `contract` (executor/validation), LQR/LQI, `sysid`, `robustness`: **numerically
  verified**, at the scope above.
- `lti` margins (`crossovers`, `loop_margins`, `disk_margin`) and therefore `analysis` /
  `autopilot` margin outputs: **implemented**. Fix D1–D3 (high/medium: silently infinite margins)
  before promotion. D4–D7 should be fixed or documented, and contract ambiguities A1–A6 resolved,
  before the Rust parity work starts.
- Module-level: keep **implemented** until D1–D7 are closed. The python-control finding is
  confirmed, and the replacement locator is correct on every in-range loop tested (30 autopilot
  crossings to 1.8e-12).

## 11. Resolution status (implementer, 2026-12-10, branch `feat/control`)
Added by the implementer after the review; awaiting re-verification. The reviewer's tests are
unchanged except that each fixed defect's `xfail(strict=True)` marker was replaced by a comment
naming the defect. No test or tolerance was weakened. Full suite: **253 passed, 0 xfailed**
(`uv run pytest -q`); `scripts/check.sh` passes.

| # | Status | Fix | Regression tests (besides the reviewer's) |
|---|---|---|---|
| D1 | fixed | `aeroforge.control.frequency`: the log grid's upper end is at least the gain-crossover bound `‖A‖ + ‖B‖‖C‖/\|1 − \|D\|\|`. Pencil seeds (BBK Hamiltonian test) add local points. Every crossing is a verified sign change polished by Brent's method on re-evaluated L. PM of `2e4/(s(s+1))` = 0.40514065415863° (err 2.8e-14°) | `test_control_margins_robust.py`: 13 adversarial and 120 random loops vs the oracle; gain-bound property |
| D2 | fixed | Disk margin, Ms and Mt are H∞ norms by the Bruinsma–Steinbuch level-set iteration (no range or grid). α = 0.0070710 at 141.42 rad/s (was 0.667) | H∞ peaks certified by the oracle plus a pole-centred dense scan (6 adversarial loops, 60 random systems) |
| D3 | fixed | Same as D1; pencil seeds find `1e-4/s` | `k/s` for k = 1e-6…1e6 |
| D4 | fixed | `analysis.check_channels`: unknown measured channel, undriven actuator or bad step pair → `ValueError` | `test_control_fixes.py` |
| D5 | fixed | z = 0 ↦ s = −∞, ωn = ∞, ζ = 1, τ = 0 (the limit from any direction), documented in `modes_from_poles` and the module doc | `test_deadbeat_pole_definition` |
| D6 | fixed (flag) | `analysis.trim_flags`: structured `trim_at_limit` (error) / `trim_near_limit` (warning) flags, `status = "unvalidated"`, warning text; `trim_policy="raise"` refuses. Trim defaults stay 0 (perturbation variables). AeroForge does not invent a throttle trim, so the default throttle design is flagged | `test_default_trim_design_is_unvalidated_and_can_be_refused` |
| D7 | fixed | Non-finite read channel → `ValueError` before any block runs; executor state including k unchanged (a missing channel found mid-step restores a snapshot). `DiscretePID.update` rejects NaN too. Contract §"Faults" | bit-identical continuation after the fault; unread NaN ignored |
| D8 | fixed | Resonance refinement at `\|Im λ\| ± \|Re λ\| u`, u ∈ {0} ∪ [1e-2, 1e4], for every pole/zero with ζ < 0.5, plus pencil seeds. ζ = 1e-5: PM 11.537531975982° (oracle identical) | ζ = 1e-7 resonance, notch + peak |
| D9 | fixed | Boundary poles (PBH-confirmed) are excluded from brackets and endpoints (contour indentation); `Crossovers.axis_poles` reports them; phase roots need `\|Im L\| ≤ 1e-6 \|L\|` | `K/(z+1)`, `K/(z²−1)` analytic; two axis-pole loops vs the oracle |
| D10 | fixed | `lqr` applies Newton refinement in defect-correction form (Kleinman / Hewer) while the backward error falls. `are_residual` is now the normwise backward error. CARE 1.69e-7 → 9.1e-13 (correction 1.05e-7 relative); DARE 8.4e-12 → 6.3e-17 | CARE, DARE, cross term N, LQI, exact scale invariance |

Nits:
- `retune` integral increment: **open** (unchanged).
- NaN transfer function → `LinAlgError` from python-control: **partly addressed**. `frequency.realisation` raises `ValueError`
  for non-finite matrices; a NaN transfer function can still fail inside python-control's `ss()`
  first.
- Discrete delay margin: **documented** (docs/modules/control.md: it is a continuous-time delay).

Further defect found while fixing: `"limits": null` (documented as "unbounded") raised
`AttributeError` in the executor. It is fixed: `null` objects now mean their defaults.

Contract ambiguities, resolved in docs/contracts/controller.md:

| # | Resolution (contract section) |
|---|---|
| A1 | "Initial state": I = 0, D_prev = 0, x_prev unset; state-space x = x0 or zeros |
| A2 | "Defaults" table; `null` ≡ absent; the JSON defaults are normative (executor `anti_windup` default `none`) |
| A3 | "Reading a channel": the value written earlier in this step, then the controller's own last value, then the simulator's value. The Python behaviour is kept (pinned by the reviewer's test) |
| A4 | "Timing": sample at t_k, zero-order hold, zero computational delay; actuator dynamics and rate limits belong to the simulator. `engage` is allowed at any k and does not change k or the multi-rate phase |
| A5 | "Arithmetic": binary64, no FMA, the order and association written out. The Python executor now uses explicit left-to-right sums for state-space blocks and an explicit schedule formula. Bit-for-bit is required; the fallback acceptance is 1e-12·max(1,\|v\|) |
| A6 | `wrap_error` with derivative on error and kd ≠ 0 is rejected by `validate`. Wrap is IEEE `remainder(e, 2π)` with an exact −π mapped to +π |
| A7 | "Schedules": clamped outside [t0, tN]; `hold` takes the new segment's value at a breakpoint; the `linear` formula is written out |
| A8 | Engagement clamps the start value to [min, max]; state-space blocks have no engagement |
| A9 | "Faults" (D7) |
| A10 | `rate` ignores `tf`; `gamma` and `nz` are defined in the contract |
| A11 | Conditional integration uses strict comparisons (v == max integrates) |


## 12. Re-check of fixes (independent re-verification, 2026-12-10)
Reviewer: independent re-check agent. I am neither the implementer nor the first verifier. Branch
`verify/control-fixes`, created from `feat/control` at `90c89d0` (PR #22). Environment: as in the
header, plus python-control 0.10.2 installed through the new `control` extra. I did not rely on §11,
on the implementer's tests, or on the first verifier's oracle. The implementer's frequency module
adopted that oracle's method (BBK pencils plus the Cayley map), so it is no longer independent. Every
number below comes from a run of the tests listed. I did **not** change the implementation.

New tests (collected by `uv run pytest`):
- `tests/control_recheck_oracle.py`: an exact-arithmetic oracle; a helper, not collected.
- `tests/verify_control_recheck_margins.py`
- `tests/verify_control_recheck_riccati.py`
- `tests/verify_control_recheck_contract.py`
- `tests/verify_control_recheck_fixes.py`

Result: **65 passed, 13 strict xfails** (defects R1–R8). I ran every xfail with `--runxfail` and
confirmed that it fails for the stated reason.

### 12.1 Oracle (shares no method with the implementation)
The oracle works on the exact binary64 realisation `(A, B, C, D)` handed to the implementation.
Every binary64 value is a rational, so it computes in **exact rational arithmetic** (`fractions`):
- The transfer function by Faddeev–LeVerrier, with hidden modes removed by an exact gcd.
- Boundary parametrisation: `s = jt`, or the rational substitution `z = (1+jt)/(1−jt)` for discrete
  loops, with `z = −1` evaluated exactly.
- Crossings and the H∞ critical points are real roots of exact polynomials. They are isolated by
  Sturm sequences on square-free integer polynomials and refined by exact bisection to 2⁻¹⁰⁰ relative.
  A root counts as a crossing only if the original polynomial changes sign (tangencies are excluded).
- Ms, Mt and |S − ½| are maxima over the exact critical points of `U/V`, plus `t = 0` and `t = ∞`.
- Stability verdict: a Nyquist count `Z = P + N_cw` from the exact real-axis crossings. It agreed with
  `eig(A − BC/(1+D))` in every case.
- Riccati: Newton steps solved exactly (Lyapunov/Stein by exact elimination, iterates rounded to
  240 bits). Final exact residual: about 1e-65.

I validated the oracle on analytic loops: `2e4/(s(s+1))` (PM 0.405140654°), `2/(s−1)` (PM 60°,
GM ½), `5(s²+4)/(s+1)³` (GM 1.6 exactly) and `k(s+2)/(s+1)` (closed-form crossover).

### 12.2 Expectations (written before each check; tolerances in each test module's docstring)
| # | Expectation | Outcome |
|---|---|---|
| E1 | Crossing counts exact; frequencies 1e-9 rel; PM 1e-6°; GM 1e-9 rel | met on 23 adversarial loops and 239/240 random modal loops; **not met**: R1, R2, R3, R4 |
| E2 | Stability verdict (`isfinite(ms)`) = Nyquist count | met: 240 random loops plus the adversarial unstable, NMP, conditionally stable and near-boundary ones |
| E3 | Bound valid; at `|D| → 1` one crossover (ill-conditioned) or a flag | bound valid (derived and checked); **R3**: clusters of spurious crossovers |
| E4 | Ms, Mt, α within the claimed 2e-10, with `value ≤ true ≤ upper` | values met (worst 3.8e-13 over 240 random peaks); certificate **not met** near the boundary (R5) |
| E5 | Riccati refined forward error ≤ 1e-9; docs table reproduced; correction ≈ Schur forward error (10 %) | met |
| E6 | A spec-only executor matches the reference bit for bit; faults raise, roll back and continue bit-identically | met for steps and input faults; **not met** for engagement reads (R8) and internal non-finite values (R6, R7) |
| E7 | D4, D5, D6, D9 behave as claimed | met (D9 apart from N5) |
| E8 | Optional `control` extra: lean import, clear error, licence evidence consistent | met; nit N6 |

### 12.3 Pass/fail table
| Area | Check | Result | Measured | Test |
|---|---|---|---|---|
| Margins | high gain `2e4/(s(s+1))`, `1e8/((s+1)(s+2)(s+3))` (D1) | PASS | PM 0.4051406541586° (oracle identical to 1e-12) | `test_adversarial_loop_matches_exact_oracle` |
| Margins | low gain `1e-9/(s(s+1))`, `1e-6/s`, discrete `1e-11/(z−1)` (D3) | PASS | ω_gc 1e-9; PM 90° | same |
| Margins | NMP (1 and 2 RHP zeros); Padé 3, 8 and 12 (with integrator) | PASS | up to 6 phase crossings, all matched | same |
| Margins | unstable open loop (1 and 2 RHP poles); conditionally stable and unstable | PASS | Z from the Nyquist count = verdict | same |
| Margins | ζ = 1e-8 resonance band, notch+peak, discrete r = 1−1e-9 (D8) | PASS | band 9.9999850003–10.0000149997 | same; `test_discrete_zeta_1e8_resonance_crossings` |
| Margins | jω-axis poles: 1/s², s²+4, (s²+4)², z = −1, z = ±1 (D9) | PASS (crossings); N5 (reporting) | no spurious phase crossover | same; `test_axis_poles_reported` |
| Margins | jω-axis **zeros** `5(s²+4)/(s+1)³` | **FAIL (R1)** | GM reported inf; true 1.6 | `test_r1_…[axis_zero]` |
| Margins | exact time delay | n/a | no API (python-control LTI has no delay); Padé only | — |
| Margins | improper L | PASS | `ValueError` "non-proper" | `test_improper_loop_is_rejected_clearly` |
| Margins | biproper, \|D\| = 1 ± 1e-9, 1 ± 1e-13, = 1 | **FAIL (R3)** | 13 / 29 / 10 crossovers reported; true 1 | `test_r3_…` |
| Margins | discrete, pole 1e-6 from z = −1 | **FAIL (R2)** | GM inf; true 2e-6 at Nyquist | `test_r2_…` |
| Margins | 120 random modal loops (60 continuous / 60 discrete, 1–8 states, 15 % unstable modes) | PASS except 1 (R1) | 119/120 identical; seed 8: 120/120 | `test_120_random_loops_match_exact_oracle` |
| Margins | 120 random **companion-form** discrete TFs (slow poles at ts = 0.01–0.1 s) | **FAIL (R4)** | 22/120 differ; at every disputed point the module's own float L has rel. error 1e-5…3 (eigenvector cond 1e10–1e13); no warning | `test_r4_…` |
| Bound | derivation (above); oracle crossings ≤ bound on 40 random loops | PASS | — | `test_gain_crossover_bound_holds_on_random_loops` |
| H∞ | Ms, Mt, α on 80 + 30 random stable loops vs exact peak | PASS | worst 3.8e-13 rel; 35/240 certificates used the 1e-8…1e-4 fallback | `test_random_stable_peaks_match_exact_oracle` |
| H∞ | certificate `value ≤ true ≤ upper`, closed-loop poles 1e-9 from the unit circle | **FAIL (R5)** | value 1042.9138393578 > true 1042.9138188498 (+2.0e-8) | `test_r5_…` |
| Riccati | altitude-weighted CARE vs exact Newton | PASS | BE 1.69e-7 → 9.07e-13 (1 step); forward error 1.051e-7 → **5.5e-15**; correction 1.051e-7 = Schur forward error | `test_altitude_weighted_are_against_exact_newton` |
| Riccati | same DARE (ZOH 0.02 s) | PASS | BE 8.36e-12 → 6.25e-17 (3 steps); forward error 3.566e-7 → **1.3e-11** | same |
| Riccati | LQI lateral (continuous/discrete), Q = 1e-8 I with R = 1e4, cross term N | PASS | forward error ≤ 1e-9 | `test_further_cases_…`, `test_cross_term_…` |
| Contract | spec-only executor, 10⁴-step run, bitwise | PASS | 0 differing bits | `test_long_run_bitwise_parity_10k_steps` |
| Contract | 300 random specs × 120 steps (multi-rate, schedules, all anti-windups, wrap, SS, read-back, nulls), engagement at k = 0 / k > 0 (235 specs) | PASS | 0 differing bits | `test_random_specs_bitwise_parity_with_engagement` |
| Contract | wrap −π → π, `v == max` integrates, hold at breakpoint | PASS | — | `test_wrap_and_strict_conditional_and_schedule_edges` |
| Faults | NaN / ±inf in a read channel: raise, k unchanged, bit-identical continuation (40 specs × 3) | PASS | — | `test_fault_raises_rolls_back_…` |
| Faults | internal `sig_*` overflow mid-step | **FAIL (R6, R7)** | integrator 0.01 → 10.01 kept after raise; `rudder = nan` written | `test_r6_…`, `test_r7_…` |
| Contract | engagement reads (A3) | **FAIL (R8)** | "missing channel sig_theta_cmd"; read-back uses the simulator's value | `test_r8_…` |
| D4 | unknown measured channel, missing actuator, bad step input/output; no false positive on 7 workflows | PASS | — | `test_d4_…` |
| D5 | z = 0 → ζ = 1, ωn = ∞, τ = 0; limit along 4 rays matches `|ln r|/√(ln²r+φ²)` to 1e-12; summary and Monte Carlo finite | PASS | — | `test_d5_…` |
| D6 | default altitude hold: `trim_at_limit` (error) on throttle, status `unvalidated`, `raise` policy refuses; trim 0.5 clears it | PASS | — | `test_d6_…` |
| `control` extra | `import aeroforge` (+ `_core`) loads no `control` / `matplotlib` | PASS | `[]` | `test_control_extra_base_import_is_lean` |
| `control` extra | blocked python-control → ImportError naming `aeroforge[control]` and the optional-extra rationale, chained cause | PASS | — | `test_control_extra_missing_extra_message` |
| `control` extra | pyproject; notices scope `extra:control` for the closure, none `runtime` | PASS | — | `test_control_extra_pyproject_extra`, `test_control_extra_notices_scope_matches_closure` |
| `control` extra | control path does not load `matplotlib._qhull` (an acceptance premise) | PASS | native libs measured with `lsof`: `_c_internal_utils`, `_image`, `_path`, `ft2font`, `_backend_agg`, `_macosx`, PIL `_imaging` + 7 permissive dylibs, kiwisolver; no Qhull | `test_control_extra_control_path_does_not_load_qhull` |
| `control` extra | review-list IDs = non-allowed IDs of matplotlib's declared expression | PASS (principled) | — | `test_control_extra_review_ids_…` |
| Regression | first verifier's tests unchanged except removed xfail markers (`git diff df09a0b..90c89d0 -- tests/verify_control_*.py`) | PASS | 204 control tests pass | — |
| Gate | `scripts/check.sh` (full) | see §12.7 | | |

### 12.4 Defects (strict xfails)
| ID | Severity | Location | Defect | Test |
|---|---|---|---|---|
| R1 | **high** | `python/aeroforge/control/frequency.py:440` (cf. 437) | A phase crossing is bracketed only by a strict sign change of Im L. A grid point where Im L evaluates to **exactly 0.0** drops the crossing. This happens when a pencil seed lands exactly on the root, or on underflow. Gain crossings handle `g == 0` (line 437); phase crossings do not. Effect: GM is reported as ∞ instead of 1.6 for `5(s²+4)/(s+1)³`, and one of 120 random modal loops (GM 38) is affected. | `verify_control_recheck_margins.py::test_r1_phase_crossover_on_exact_zero` |
| R2 | medium | `frequency.py:104`, `:455` | "Exact Nyquist handling" evaluates `exp(1j·π) = −1 + 1.2e-16j`, not `z = −1`. Near a pole at `−1 + δ`, Im L/\|L\| ≈ 1.2e-16/δ, so for δ ≲ 1e-4 the 1e-12 realness test rejects the endpoint. `0.5/(z + 0.999999)`: GM ∞ instead of 2e-6. | `test_r2_nyquist_crossover_near_minus_one` |
| R3 | low | `frequency.py:431-437`, `:333` | As \|D\| → 1 the crossover moves to ω ∝ (1−\|D\|)^(−½), where \|L\|−1 has slope O(ω⁻³). Float noise then creates many sign changes; each is Brent-polished and reported as a separate crossover (13, 29, 10). There is no clustering and no conditioning flag. PM is unaffected (≤ 2e-6°). The delay margin moves by up to 1e-4 relative. | `test_r3_biproper_near_unit_feedthrough_single_crossover` |
| R4 | medium | `frequency.py:142-164`; `lti.py:447` | No evaluation-error or conditioning check. A transfer-function input is realised in companion form by `ct.ss`. With poles clustered near z = 1 (the module's normal use case: slow aircraft modes at 0.01–0.02 s), L is evaluated with relative error up to ~1. The result is 202 spurious crossovers and missed phase crossings, with no warning. The accuracy policy requires a flag. The crossing claim ("every crossing a verified sign change") is only as good as the evaluation. | `test_r4_ill_conditioned_realisation_is_flagged` |
| R5 | low | `frequency.py:522-530`; docs/modules/control.md (Margins) | `hinf_norm.value` is documented as a value of \|G\| "never larger than the true norm", certified by `upper`. With closed-loop poles 1e-9 from the unit circle, the polish maximises noisy evaluations and exceeds the exact peak by 2.0e-8, so `[value, upper]` excludes the true Ms. `Margins` does not expose `upper`, and 35/240 random peaks were certified only by the 1e-8…1e-4 fallback (the values were still accurate to 3.8e-13). | `test_r5_peak_certificate_contains_true_value` |
| R6 | low | `contract.py:366` (restores only on `KeyError`); `pid.py:146` | A non-finite **internal** `sig_*` (overflow) makes `DiscretePID.update` raise mid-step. The snapshot is not restored, so earlier blocks keep their updated state (integrator 0.01 → 10.01), while the message says "state unchanged". This contradicts contract "Faults". | `verify_control_recheck_contract.py::test_r6_…` |
| R7 | low | `contract.py:246-252` | A state-space block passes a non-finite internal input. Python's `min(max(nan, lo), hi)` returns NaN, so the actuator is commanded `nan` and the state stays ∞. No error is raised. | `test_r7_…` |
| R8 | medium | `contract.py:340-348` | `engage` reads only its argument plus outputs engaged earlier in the call. Contract A3 says every read uses: written this call/step, then the controller's own last value, then the simulator. Engaging an inner loop at k > 0 while its outer loop is not engaged raises "missing channel"; an actuator read-back uses the simulator's value. A Rust port written to the text will differ from the reference. | `test_r8_engagement_follows_read_rule` |

R6 and R7 need an overflow (\|value\| > 1.8e308) to trigger, which is why they are rated low.

### 12.5 Nits (no xfail)
- **N1** Contract defaults: there is no row for `anti_windup.method` or `derivative.source` when the
  object is given without them. Python uses `none` / `error`.
- **N2** "Each PID block whose start source is present in `signals`": Python also counts outputs
  engaged earlier in the same call (`engage_from: "sig_…"`). The text should say which.
- **N3** The clamp `min(max(v, min), max)` leaves signed zero and NaN semantics unspecified.
  - Python returns the first argument on ties (`max(-0.0, 0.0) = -0.0`).
  - IEEE 754-2019 `maximum` and Rust `f64::max` differ on ±0 and NaN.
  - Bitwise parity therefore needs this pinned. It is only reachable with explicit `-0.0` offsets or
    limits, or with R6/R7.
- **N4** PM selection has no tie-break. For `0.3/(z²−1)` the PMs are ±81.373° and the module reports
  −81.373°.
- **N5** `axis_poles` misses repeated jω-axis poles: for `(s²+4)²` the eigenvalues are 2.9e-8 off the
  axis, above the 1e-10 tolerance. Crossings stay correct because of the 1e-6 realness filter, and
  `peak_gain` returns ∞.
- **N6** matplotlib acceptance:
  - The wheel ships `mpl-data/fonts/ttf/LICENSE_DEJAVU` (Bitstream Vera + Arev; DejaVu changes PD),
    which is neither in the declared expression nor in the override's evidence.
  - The policy note refers to a `report` extra that is not on this branch.
  - It cites `validation/reports/service-verification.md` and `geometry-verification.md`, which exist
    only on `feat/service` / `verify/service` and `feat/geometry` / `verify/geometry`, not on this
    branch or `main`.
  - Otherwise the evidence agrees with that report: FreeType elected GPL-2.0-or-later, Qhull not loaded
    (re-measured for the control path), fonts are data. The `control`-extra acceptance on `main` records the acceptance that
    the service report had deferred.
- **N7** `are_residual` is a scaled residual (‖ΣTᵢ‖/Σ‖Tᵢ‖), not a rigorous structured backward
  error. Forward error ≈ condition × this number: the DARE Schur solution has 8.4e-12 against a
  forward error of 3.6e-7. The docs table states the forward errors correctly, but "normwise
  backward error" overstates.
- **N8** Citations. SOURCES says "paper not re-read" for BBK1989, BRUINSMA-STEINBUCH1990, KLEINMAN1968
  and HEWER1971, so **no citation is presented as read**. Two attributions go beyond what those
  papers are cited for, and the implementer could not have checked them:
  - BBK1989 is credited for the phase-crossing pencil `L(s) − L(−s)`. BBK is a singular-value
    (|G| = γ) Hamiltonian test; the real-axis pencil is not from it.
  - `frequency.py` calls the level-set iteration "quadratically convergent". That is a property of
    the paper's method, and this variant differs (midpoints including [0, ν₁], the ν's themselves,
    Cayley-mapped discrete case).

  I did not re-read these papers either; these points rest on the papers' titles and scope as cited.
- **N9** The implementer's "120 random loops vs the oracle" (`test_control_margins_robust.py`) uses
  the first verifier's pencil oracle. That oracle uses the same method as the new implementation, so
  it is not independent evidence.
- The `retune` nit (§7) is unchanged.

### 12.6 Speed-up
No 10× claim appears on the branch, in its commit messages or in PR #22. I measured instead: the
old `lti.py` (from `df09a0b`, loaded from a scratch copy) against the new one, on the same 10 loops
(8 autopilot actuator loops plus 2 analytic ones), same process, median of 5. `loop_margins`:
2.737 s → 0.220 s (**12.4×**). `crossovers`: 1.298 s → 0.138 s (**9.4×**). A "≈10×" statement
would be honest for this set. Rate of the exact oracle on the same work: 120 random loops in
2.1 s against 2.9 s for the module.

### 12.7 Gate
`scripts/check.sh` (full, with these tests) **passed**:
- cargo fmt, clippy and test: OK.
- ruff: clean.
- pytest: **320 passed, 13 xfailed**.
- cargo deny: advisories, bans, licences and sources OK.
- Python licence audit: 153 packages, status `{accepted: 1 (matplotlib), needs-review: 1, not-installed: 2, pass: 149}`. The one needs-review is casadi, which is in the oracle group only and not distributed.
- Notices: up to date (69 crates, 28 Python packages).
- pip-audit: no known vulnerabilities.

### 12.8 Recommended status
- **Crossovers / classical margins** (`frequency.crossings`, `loop_margins` GM/PM/delay):
  **implemented**. D1, D2, D3, D8 and D9 are fixed and verified exactly. R1 (high) is a silent
  wrong GM and must be fixed before promotion. R2 and R4 should be fixed or flagged.
- **Ms, Mt, disk margin** (`hinf_norm`): **numerically verified** for values (3.8e-13 against the
  exact peak). Reword or expose the certificate (R5).
- **LQR/LQI with refinement** (D10): **numerically verified** (forward error 5.5e-15 / 1.3e-11
  against an exact reference).
- **PID / contract executor**: **numerically verified** for steps and input faults (bitwise parity
  with a spec-only executor). Fix R8 (contract/reference mismatch) before the Rust parity work.
  R6, R7 and N1–N3 are low.
- **analysis** (D4, D6), **modes** (D5): verified.
- **Optional `control` extra / licence**: pass, with nit N6.

**Merge recommendation:** do not merge PR #22 with the claim "D1–D10 fixed, numerically
verified". R1 is a one-site fix with a regression test already in place. It is acceptable to merge
after R1 and R8 are fixed (or with margins at **implemented** and R1–R8 tracked as open xfails).

## 13. Implementer resolution of the re-check (2026-12-10, branch `feat/control`)
Author: the implementer, so this is **not** independent evidence. Every number below comes from
a run on this branch. Base: `90c89d0`, then merged `verify/control-fixes` (`03b4b0f`, merge
`32df3b3`) and `origin/main` (merge `3d72fc5`, which brings the optional `control` extra and matplotlib acceptance). Fix commits:

| Commit | Content |
|---|---|
| `bb4956a` | N6: matplotlib licence evidence (DejaVu fonts, evidence file citable on this branch) |
| `c965490` | R1–R5, N4, N5, N7, N9: error-aware crossover search, H∞ certificate |
| `294d36e` | R6–R8, N1–N3: contract faults on internal overflow, engagement reads, clamp |
| `1022098` | R4 follow-up: phase crossings whose side of the real axis cannot be verified are flagged |
| docs commit containing this section | N8 (SOURCES), docs/modules/control.md, this report |

**Verifier tests.** All 13 strict xfails of §12.4 were removed, because each test now passes
unchanged (`tests/verify_control_recheck_margins.py`: R1 ×2, R2, R3 ×4, R4, R5;
`tests/verify_control_recheck_contract.py`: R6, R7, R8 ×2). The only other edit to a verifier
file sets `KNOWN_R1 = set()` in `verify_control_recheck_margins.py`: the reviewer's own
exception list for R1 is now empty, so nothing is excused. No verifier assertion or tolerance
was changed, and no verifier test is left xfailed.

**New implementer tests**: `tests/test_control_recheck_margins_resolution.py` and
`tests/test_control_recheck_contract_resolution.py`. Each states its tolerances in the
module docstring, fixed before the runs. References are the reviewer's exact rational oracle
(`tests/control_recheck_oracle.py`), the reviewer's spec-only executor and analytic values.

### 13.1 Common basis for R1–R5: an evaluation-error model
The re-check showed that the module had no idea how accurate its own `L` was (R4). Every
evaluation now returns `G = C(pI − A)⁻¹B` together with a first-order rounding-error bound:
`err = γ(|y|ᵀ(|A| + |p|I)|x| + |y|ᵀ|B| + |C||x|) + 2u|G|`, `γ = 4(3n + 4)u`. Here `x` is the
LU solve and `yᵀ = C(pI − A)⁻¹` the adjoint solve. The bound follows from LU backward
stability (Higham 2002, Thm 9.4) and componentwise perturbation theory (Higham ch. 7);
[HIGHAM2002] was added to SOURCES.md. It is a model, not interval arithmetic, so it is checked
against the exact oracle at 25 points per loop:
- 60 random modal loops: bound held at > 1000 points;
- 40 random companion-form loops (the R4 regime, relative error up to O(1)): bound held at
  > 800 points;
- worst actual/estimate ratio measured during development: 0.23 (modal), 0.028 (companion).

(`test_evaluation_error_bound_holds_on_modal_loops`, `…_on_companion_loops`.) A sign is used only
if it is **verified** (`|value| > err`). Brackets run between verified points, so unverified points
(exact zeros, noise) can neither split nor drop a crossing.

### 13.2 Findings
| ID | Status | What changed | Evidence (measured) |
|---|---|---|---|
| R1 | **fixed** | Phase crossings are bracketed between *verified* signs of Im L. An exact `0.0` is an unverified point inside a bracket, not a gap. | `5(s²+4)/(s+1)³`: GM **1.6** at ω = √3 (exact 8/k for k = 2, 5, 7 to 1e-12). Verifier `test_r1_…` ×2 pass; `KNOWN_R1` is empty and the 120 random modal loops all match. |
| R2 | **fixed** | `Realisation.points` maps ω = π/dt to exactly `−1 + 0j`. The Nyquist endpoint is checked with the error bound. | `0.5/(z + 0.999999)`: GM 2.0000000000575e-6 at 314.159…; for δ = 1e-3 … 1e-10 GM equals the exact `1/|L(−1)|` to 1e-12 (`test_nyquist_crossover_next_to_minus_one_pole`). Verifier `test_r2_…` passes. |
| R3 | **fixed** | Gain function `f = (D−1)(D+1) + 2D Re G + |G|²`, which keeps `G` when `|D| ≈ 1`. Verified bracketing gives one crossing per verified sign change. For `|D| = 1` exactly, a second-order bound (Markov parameters `h₁, h₂`) gives the sign of `f` beyond a computed `w`. A crossing whose bracket is wider than 1e-6 relative, or whose PM varies by more than 1e-4° across it, is flagged `crossing_ill_conditioned` (warning). | `−(1−1e-9)(s+2)/(s+1)`: one crossover at 38729.83396779 (exact 38729.83396779411), bracket width 6e-10 relative, no flag. `(1+1e-13)(s+1)/(s+2)`: 3874532.06954077 (exact …0695407726). `D = 1` exactly: one crossover at 100000.185 (exact 100000.105), bracket [45243.8, ∞), flagged warning, PM spread 2.2e-4°. 1 ± 10⁻ᵏ for k = 3 … 14, both signs: one crossover, bracket contains the exact root (`test_near_unit_feedthrough_single_bracketed_crossover`). Verifier `test_r3_…` ×4 pass. |
| R4 | **fixed (flagged, not resolved)** | Error model (13.1); `crossing_unresolved` flag (severity error) on intervals where the sign cannot be verified; `Crossovers`/`Margins` carry `flags` and `eval_error`; `Margins.status`; `NumericalConditioningWarning`; flags propagate to `analyse` (`flags`, `warnings`, `summary()['margins'][…]['status']`). Follow-up `1022098` (below). | Reviewer's loop 17: no gain crossover (correct); the Nyquist phase crossover is reported, and the two missed ones (0.0571, 0.3675 rad/s) lie inside flagged intervals [0, 1.19] (gain) and [0, 1.53] (phase); `eval_error` 1.04e5; status `unvalidated`. Property "every reported crossing brackets an exact one; every exact one is reported or lies in a flagged interval": **1200/1200** companion-form loops (10 seeds × 120, 374 flagged), 360/360 modal loops (0 flagged). The test runs seeds 31, 20261210 and 7 (360 loops) plus 60 modal loops. Verifier `test_r4_…` passes. |
| R5 | **fixed** | `hinf_norm` returns `value ≤ sup ≤ upper`. `value` is `|G| − err`; when `err > 1e-12 |G|` and n ≤ 20, it is instead the exact rational `|G|` at an exactly representable boundary point, rounded down. `upper` is the accepted level plus `err`, and the level-set candidates near the peak are checked with the error bound or exactly. Exposed as `Margins.ms_upper`, `mt_upper`, `DiskMargin.alpha_bounds`, `PeakGain.eval_error`, `.exact`. | R5 loop: value 1042.913818849674 (exact) ≤ true 1042.9138188497639 ≤ upper 1042.9416 (`err` 0.028 dominates the gap). Discrete δ = 1e-3 … 1e-10 and continuous ζ = 1e-3 … 1e-9: Ms, Mt and α contain the exact values (`test_peak_certificate_*`). Verifier `test_r5_…` passes. |
| R6 | **fixed** | Non-finite internal values (outputs or state) after a block's update are faults (`_check_internal`). `step` and `engage` restore **every** block's snapshot on `KeyError` or `ValueError` and re-raise with "rejected, controller state unchanged". | Integrator overflow mid-step: state bitwise equal to before; next valid step bitwise equal to a controller that never saw the faulty step (`test_overflow_mid_step_rolls_back_every_block_and_continues_bitwise`); same for an overflowing integrator under a saturated output. Verifier `test_r6_…` passes. |
| R7 | **fixed** | After every block update, NaN or ∞ in a state-space block's state or (clamped) output is a fault, with full rollback as in R6 (`_check_internal`; a NaN passes the clamp unchanged, so it is caught there). | `rudder = nan` no longer reaches the output; `ValueError` with rollback (`test_state_space_overflow_is_a_fault`, `test_engagement_overflow_is_a_fault`). Verifier `test_r7_…` passes. |
| R8 | **fixed** | `engage(signals, read, t)`: every read follows A3 (set earlier in this call, then the controller's own held value, then the argument). The bumpless **start value** comes only from the argument (contract text, N2). | 200 random specs engaged at k = 1 … 39 match the reviewer's spec-only executor bitwise for 80 steps, ≥ 150 engagements (`test_random_specs_engagement_at_any_step_matches_spec_executor`). Verifier `test_r8_…` passes. |
| N1 | **fixed** | Contract defaults table: `derivative.source = error`, `anti_windup.method = none`. | docs/contracts/controller.md |
| N2 | **fixed** | Contract and code: the start source counts only if present in the `engage()` argument; a value set by a block engaged earlier in the same call does not. | `test_engage_from_value_engaged_in_same_call_does_not_count` |
| N3 | **fixed** | Clamp pinned: `a = lo if lo > v else v; hi if hi < a else a` (first argument on ties, so signed zero is preserved; a NaN passes unchanged and is then rejected as a fault, R6/R7). Used in PID update, engage, `__init__` and state-space outputs; stated in the contract. | `test_clamp_signed_zero_semantics` (bit patterns) |
| N4 | **fixed** | `loop_margins`: PM ties within `PM_TIE_DEG = 1e-9` go to the lowest frequency; GM exact ties too. | `0.3/(z² − 1)`: PM 81.373° at the lower crossover 1.5057 rad/s (`test_pm_tie_resolves_to_lowest_frequency`) |
| N5 | **fixed** | Boundary poles are tested for each eigenvalue *and* for the mean of each eigenvalue cluster (multiplicity ≤ 4, radius `10 u^(1/m) max(‖A‖, |λ|)`), reported once at the mean. | `(s²+4)²`, `(s²+4)²(s+1)`, `(s²+9)³`, `(s²+4)²(s²+9)`: `axis_poles` = [2], [2], [3], [2, 3] to 1e-12. A double pole 1e-6 off the axis is not reported. `peak_gain` now raises its documented `ValueError` (pole on the boundary) where it used to return a large finite value. |
| N6 | **fixed** | `licenses/policy.toml`: the matplotlib expression adds `Bitstream-Vera AND LicenseRef-Arev-Fonts AND LicenseRef-Public-Domain` (from `mpl-data/fonts/ttf/LICENSE_DEJAVU`; Arev is not on the SPDX list, so it is a LicenseRef). The review list is extended; the `report`-extra remark is removed. The service/geometry evidence is copied verbatim, with source commits `c1f3154` and `b65a270`, into `licenses/evidence/matplotlib-3.11.2.md`, which is what the policy now cites. Notices regenerated. | `test_matplotlib_override_covers_dejavu_and_cites_files_on_this_branch`; licence audit and notices check in the gate |
| N7 | **fixed** | `are_residual`, `LQRResult` and `lqr` docstrings and docs/modules/control.md say "scaled residual, not a rigorous structured backward error". Field names are unchanged for compatibility. | docs |
| N8 | **fixed** | SOURCES.md: BBK1989 is credited only for the singular-value/Hamiltonian level test, and the real-axis pencil `L(s) − L(−s)` is described as a direct construction. BRUINSMA-STEINBUCH1990: "level-set iteration in the style of", with no convergence-rate claim; the "quadratically convergent" wording is removed from code and docs. Bibliographic data for BBK, Bruinsma–Steinbuch, Kleinman (now with 13(1), 114–115, doi 10.1109/TAC.1968.1098829), Hewer and Higham was checked against Crossref records; the papers were not re-read, and SOURCES says so. | SOURCES.md |
| N9 | **fixed** | `test_control_margins_robust.py` labels the pencil oracle a consistency check only, and every one of its random-loop comparisons is now also made against the reviewer's exact oracle (`_same_as_exact_oracle`). | that file |
| §7 `retune` nit | not changed | Outside this re-check's list of findings. | — |

### 13.3 R4 follow-up found while writing this section
Running the R4 property test on the reviewer's own seed (20261210) instead of my seed 31 found two
loops (42 and 87) where a verified Im L bracket was dropped silently. The fixed realness test
`|Im L| ≤ 1e-6 |L|` at the Brent root ignored the evaluation error: `|Im L|/|L|` was 4.8e-6
and 2.0e-6, while L was known only to 4 % and 14 %. It is now `max(1e-6 |L|, err)`. A wider sweep
(10 seeds) found a third case (seed 7, loop 83): `Re L` = −1.15e12 with `err` 2.5e12 at the root,
which was dropped. A crossing whose side of the real axis cannot be verified is now flagged
`crossing_unresolved`, unless the root lies on an invariant zero of `L` on the boundary (`L`
passes through the origin there: `boundary_zero_frequencies`; the R1 loop is checked to stay
unflagged). After `1022098`: 1200/1200 companion loops and 360/360 modal loops satisfy the
property.

A second difference in that sweep was not a module defect: for 2 loops the module reports a
phase crossover at ω = 0 with L(0) ≈ −1.7e12 (exact L(0) is real negative), which the oracle's
`classical()` omits by its `|L(0)| < 1e12` cut-off. My test helper applies the definition
(finite real negative L(0) is a phase crossover); the reviewer's tests are untouched.

### 13.4 Remaining limitations (not hidden)
- R4 is **detected, not resolved**. In a flagged interval, crossings may be missing, and the
  result is `unvalidated`. Resolving them would need a better-conditioned realisation (for
  example modal form) or exact or interval evaluation of the crossing search; neither is
  implemented. Exact rational evaluation is used only for single boundary points of systems
  with at most 20 states (about 55 ms at n = 16, 1 s at n = 32).
- `|D| = 1` with `c₂ = h₁² − 2D h₂ = 0` (for example an all-pass) has no tail bound. The tail is
  flagged `crossing_unresolved`.
- The error bound is first order with a safety factor of 4, checked empirically, not proven.
  `upper` relies on a floating-point pencil test; `value` is the rigorous side.
- Cost: `loop_margins` on 12 benchmark loops takes 0.55 s against 0.28 s at `90c89d0`, and
  `crossovers` 0.48 s against 0.19 s (median of 5, host load 9–11). The adjoint solve dominates.

### 13.5 Gate
`bash scripts/check.sh` (full) on the tree of this commit **passed** (exit 0):
- cargo fmt, clippy and test: OK (185 passed, 0 failed, 2 ignored: the `print_error_table`
  diagnostic in `aeroforge-atmos` and an `ignore` doc block in `aeroforge-core`, both from
  `main`; no crate is touched by these fixes).
- ruff: clean.
- pytest: **385 passed, 0 xfailed, 0 skipped**. One warning: the expected
  `NumericalConditioningWarning` for the `D = 1 exactly` loop (R3).
- cargo deny: advisories, bans, licences and sources OK.
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1 (casadi, oracle group only),
  not-installed: 2, pass: 149}`.
- Notices: up to date (69 crates, 28 Python packages).
- pip-audit: no known vulnerabilities.

**Recommended next step:** an independent re-verification of R1–R8. In particular, R4 is
detected rather than resolved, and the error model of 13.1 is an empirically checked
first-order model.

## 14. Round-3 re-check (independent, 2026-12-10)
Reviewer: independent round-3 re-check agent. I am not the implementer and neither of the two
earlier verifiers. Branch `verify/control-r3`, created from `origin/feat/control` at `4541217`.
Scope: fix commits `c965490`, `294d36e`, `1022098`, `bb4956a` and `4541217`. I did not change the
implementation. My oracles share no code with the module or with the earlier verifiers' oracles
(`tests/control_verify_oracle.py`, `tests/control_recheck_oracle.py`).

### 14.1 Expectations and tolerances (written before any check was run)
| # | Expectation | Tolerance / pass rule |
|---|---|---|
| X1 | R1–R3: on my adversarial loops, every exact crossing (odd-multiplicity root) is reported, or it lies inside a flagged interval. Every reported crossing's verified bracket contains an exact crossing of the same kind, and no crossing is reported twice. Loop families: exact zeros of Im L, Nyquist plot exactly through −1, \|D\| → 1, repeated, clustered and near-cancelling crossings, high-order and lightly damped loops, discrete loops. | Frequency 1e-9 relative for unflagged crossings. PM 1e-6°. GM 1e-9 relative. |
| X2 | R4: there are no **silent** misses, i.e. an exact crossing that is neither reported nor inside a flagged interval of its kind. This must hold for my own seeds and realisations: balanced, companion, modal, dense similarity with cond 1e±k, diagonal scaling 1e±k, near pole-zero cancellation, near-tangent bands, and discrete loops with poles at both z = ±1. | Any silent miss that changes the reported GM or PM is a defect. |
| X3 | The evaluation-error model (`evaluate_with_error`) bounds the actual error \|G_float − G_exact\| at every probed point. | actual/estimate ≤ 1. |
| X4 | R5: `value ≤ true sup ≤ upper` for Ms, Mt and the disk α on adversarial loops near the stability boundary: discrete and continuous, stiff and lightly damped, non-exact (> 20 states) and exact paths. | Any violation is a defect. |
| X5 | Accuracy wording: no doc, docstring, API name or report calls something "certified" or "rigorous" unless it is proven. Proven means exact arithmetic, or a bound derived without a first-order truncation. | Each overstatement is a finding. |
| X6 | R6–R8: my reference executor, written from docs/contracts/controller.md only, matches `ControllerExecutor` bit for bit on fuzzed specs and signals. This covers overflow, NaN/inf, missing channels, engagement at any k and multi-rate blocks. On a fault, both raise, and the state after the fault is unchanged (continuation bitwise). | 0 differing bits; identical raise/no-raise. |
| X7 | N1–N9 are resolved as §13 states. For N8, SOURCES.md says that the papers were not re-read, the bibliographic data matches Crossref, and no attribution goes beyond what is cited. | Each item pass/fail. |
| X8 | Performance. `loop_margins` cost on a 12-loop set (8 autopilot actuator loops plus 4 analytic) is measured against `90c89d0` in separate processes, median of 5. | Acceptable if per-loop median ≤ 0.1 s and the ratio to `90c89d0` ≤ 3×. |
| X9 | Between `03b4b0f` and `4541217`, the only changes to `tests/verify_control_*.py` are removed `xfail` decorators and `KNOWN_R1` emptied. | `git diff` shows nothing else. |

### 14.2 Method and new files
- `tests/control_r3_oracle.py`: the exact oracle (helper; not collected). It computes
  `L = D + (χ_{A−BC} − χ_A)/χ_A`, with characteristic polynomials from an exact Hessenberg
  reduction (determinant lemma), and cancels hidden modes with an exact gcd. Boundary
  polynomials use `s = jω`, or `z = (1 + jt)/(1 − jt)`. Crossings are odd-multiplicity
  positive roots of `|N|² − |Dn|²` and of `Im(N·conj Dn)` (with `Re < 0`; a common root with
  `Re` means `L = 0` or a pole). Roots are isolated by Descartes/VCA bisection and refined
  exactly. Exact peaks of |S|, |T| and |S − ½| come from the roots of `U′V − UV′`.
- Oracle validation: the analytic loops listed in the test docstring; **0 disagreements**
  with the round-2 oracle on 150 random loops (crossings, 1e-12); 0 disagreements on peaks
  (9 stable loops); the R5 loop's exact Ms 1042.9138188497639 reproduced.
- `tests/verify_control_r3_margins.py`: 25 tests pass and 10 strict xfails (R3-D1 … R3-D7).
- `tests/verify_control_r3_contract.py`: a spec-only executor written from
  docs/contracts/controller.md, plus a fault/engagement fuzz. 3 tests pass.
- Large campaigns ran as scratch scripts with the same oracle, and their numbers are quoted
  below. The tests pin deterministic reproducers and smaller seeded subsets. mpmath 1.3.0 was
  used only for the R4 cost study (`uv run --no-project --with mpmath==1.3.0`).

Every xfail was run with `--runxfail` and fails for the reason it states.

### 14.3 Results (pass/fail against §14.1)
| # | Check | Result | Measured |
|---|---|---|---|
| X1 | R1 exact zeros of Im L: `3(s²+4)/(s+1)³`, two axis zeros, discrete zeros at z = −1 and ±j | **PASS** | GM 8/3, 0.0245223534, 1.25, 1.2142857143 equal exact |
| X1 | R2 Nyquist exactly through −1: `6/(s(s+1)(s+2))` at √2; `1.5/(z−0.5)` at z = −1 | **PASS** | PM 0, GM 1 (exact) |
| X1 | R3 \|D\| → 1: `D = 1 − 1e-15`, `1 + 2⁻⁵²`, `−(1 − 2⁻⁵³)`; 150 random `±(1 ± 10⁻ᵏ)`, k = 3…15.9 | **PASS** | one crossover each, within its bracket (1e-9) |
| X1 | tangency `2s/(s+1)²`, first-order all-pass, phase crossing 1e-7 from an axis zero | **PASS** (flagged) | `crossing_unresolved`, status `unvalidated` |
| X1 | near-triple root (irrational coefficients), ζ = 1e-9 band, discrete r = 1 − 1e-12, order 20 with ζ = 1e-6 (12 gain crossovers) | **PASS** | all crossings within 1e-9 or inside a flagged bracket |
| X1 | second-order all-pass `−(s−2)(s−3)/((s+2)(s+3))`, \|L\| ≡ 1 | **FAIL (R3-D4)** | 338 gain crossovers, status `ok` |
| X2 | 1580 fuzz loops across 10 families (own seeds 9 000 000+) | see below | |
| X2 | modal 300, continuous companion 100, diag-scaled 1e±6 100, near pole-zero dipoles 150, near-tangent bands (η 1e-3…1e-15) 200, order 14–24 with ζ ≥ 1e-9 60, \|D\| → 1 150 | **PASS** | 0 silent misses, 0 spurious, 0 inaccurate |
| X2 | discrete companion (ts 0.005–0.05) 200 | **PASS** for crossings; 3 endpoint drops (R3-D2) | 78 `unvalidated`, 99 crossings covered only by flags |
| X2 | dense similarity, cond 1e2–1e10, 200 | **FAIL (R3-D2, R3-D6)** | 12 loops with silent misses. 2 have status `ok` and a GM wrong by 7× / 1300×. The other 10 are `unvalidated`, but the missed crossing (mostly a ω = 0 endpoint) is covered by no flag of its kind |
| X2 | discrete loops with poles at both z = 1 and z ≈ −1 ("grid only"), 120 | **FAIL (R3-D1)** | 27 loops silently miss a low-frequency crossover, all with status `ok`; \|PM\| wrong by ≈ 90° in 4, PM ∞ instead of 90° in 1 |
| X3 | error model on modal (1040 points) / similarity (1040) / continuous companion (1040) | **PASS** | worst actual/estimate 0.030 / 0.012 / 0.67 |
| X3 | discrete companion (1039) / all-pass realisations (1040) | **FAIL (R3-D4)** | worst ratio **26.7** / **1.1e14**; 5 / 54 points above 1 |
| X4 | `value ≤ true sup`: Ms and Mt on 259 adversarial loops (near-boundary discrete and continuous, stiff, n = 22–26) | **PASS** | 0 violations |
| X4 | `true ≤ upper` | **FAIL (R3-D3)** | 9 / 259 loops; 5 gross (> 1e-6 relative) (Ms = 1.0, `ms_upper` 1.0000000002 vs exact **6962.9955**; `ms_upper` 1118 vs 1473) |
| X4 | disk `alpha_bounds` | **FAIL (R3-D3, R3-D7)** | `alpha_lo` above the true α in 8 loops; `alpha_hi` 1 ulp low in 4 |
| X4 | `loop_margins` on near-boundary stable loops | **FAIL (R3-D5)** | 33 / 400 raise `ValueError` |
| X5 | "certified" / "rigorous" wording | **FAIL (R3-D8)** | see the defects table |
| X6 | spec-only executor vs `ControllerExecutor`, 3 seeds × 150 specs × 60 operations | **PASS** | 27 000 operations, 7 856 faults (NaN/inf/missing/overflow), 1 201 engagements at random k: **0 differing bits**, identical raise/no-raise, state bitwise unchanged after every fault |
| X6 | R6 overflow mid-step in a second block: every block restored, continuation bitwise | **PASS** | — |
| X6 | literal reading of "engage_from channels" (explicit only) | ambiguity (nit) | 80 / 150 specs differ: the module also rejects NaN in a block's own output (its default engage source) at every `step` |
| X7 | N1 defaults rows; N2 start source; N3 clamp (−0.0 kept, NaN passes to the fault check); N4 `0.3/(z²−1)` → PM 81.373° at 1.5057 rad/s; N5 `(s²+4)²` → [2], `(s²+9)³` → [3]; N6 policy expression, evidence file on branch; N9 robust test now also uses the exact oracle | **PASS** | — |
| X7 | N7 wording | **partial** | docs/modules/control.md and the docstrings are fixed; validation/reports/control.md lines 34 and 76 still call `are_residual` a "normwise backward error" |
| X7 | N8: BBK1989, Bruinsma–Steinbuch, Kleinman (13(1) 114–115), Hewer (16(4) 382–384), Higham 2002 checked against Crossref by me (title, authors, journal, volume, issue, pages, year, DOI); Boyd's page abstract states the singular-value ↔ Hamiltonian-eigenvalue link credited to BBK | **PASS** | All match. SOURCES says honestly that the papers were not re-read. Remaining overstatement: Bruinsma–Steinbuch entry ("values are certified lower bounds"; R3-D8). The Higham theorem number (9.4) is not verifiable without the book; SOURCES says so. |
| X8 | `loop_margins`, 12 loops (10 autopilot actuator loops + `2e4/(s(s+1))` + ζ = 1e-3 resonance), separate processes, median of 5, two runs each, host load 19–22 on 18 cores | **PASS** | `4541217` 0.523 / 0.558 s vs `90c89d0` 0.252 / 0.254 s (**2.1–2.2×**); slowest loop median 0.066 s; `crossovers` 0.40–0.42 s vs 0.17 s |
| X9 | `git diff 03b4b0f..4541217 -- tests/verify_control_*.py` and the two earlier oracles | **PASS** | only the 8 `xfail` decorators (13 test instances) removed and `KNOWN_R1` emptied; no body, assertion or tolerance changed |

Performance verdict: acceptable. The doubling comes from the adjoint solve; 66 ms per loop is
small next to the rest of an `analyse` call.

### 14.4 Defects (round 3)
| ID | Severity | Location | Defect | New or pre-existing | Test |
|---|---|---|---|---|---|
| R3-D1 | **high** | `frequency.py:489` (no Cayley centre), `:691` (grid lower end) | A discrete loop with poles within 1e-8 of **both** z = 1 and z = −1 gets no pencil seeds, and its grid starts at `min|p|/100` with no gain-based lower bound (the D3 fix relied on seeds). A low-frequency gain crossover is missed with **no flag and status `ok`**. `g(z−b)/((z−1)²(z+1))`: true PM 0.566° (K = 1e-4) / 0.057° (K = 1e-6), reported −90.0°. Fuzz: 27 / 120 loops. A Tustin-discretised PID without derivative filter has exactly these poles. | pre-existing (same at `90c89d0`) | `test_r3_d1_…` |
| R3-D2 | **high** | `frequency.py:971-978` | Endpoint phase crossings (ω = 0, Nyquist) are kept only if `Re L < −err` is verified. Otherwise they are **dropped without a flag**, unlike interior brackets (R4 follow-up). Example: `L(−1)` = −407.59 exactly, computed −411.87 ± 22612. GM 3.38e-4 is reported instead of 2.4534e-3, status `ok`, no flags. | **regression of `c965490`** (`90c89d0` reported 2.428e-3) | `test_r3_d2_…` |
| R3-D3 | **high** | `frequency.py:1096-1101`, `:1122-1130`; `Margins.ms_upper/mt_upper`, `DiskMargin.alpha_bounds` | `upper` is accepted when the floating-point pencil shows no imaginary-axis eigenvalue. In stiff, dense realisations the pencil and the pole-based initial grid both miss a sharp resonance. Example: Ms = 1.0, `ms_upper` = 1.0000000002, **exact Ms 6962.9955** (disk α 5.13 reported vs true 1.4e-4). 9 / 259 loops violate `true ≤ upper` (5 by more than 1e-6 relative). `value` stays a valid lower bound in all 259, but can be useless (1.0 vs 6963). | the wrong peak is pre-existing (`90c89d0` gave Ms 1.0); the false "certified" upper is new | `test_r3_d3_…` |
| R3-D4 | medium | `frequency.py:274-326` | The first-order error model is not a bound. Componentwise LU growth `\|L̂\|\|Û\|` ≫ `\|pI − A\|` (a small pivot-row entry, e.g. companion form at low frequency) is not covered by the factor 4. Worst actual/estimate ratios: 26.7 (discrete companion) and 1.1e14 (all-pass at p = 0: bound 1e-30, actual 1.1e-16). Consequence: wrong "verified" signs, e.g. 338 spurious crossovers with status `ok` on an all-pass. The fuzz found no spurious crossing on non-degenerate loops. | new (the model is new) | `test_r3_d4_…` |
| R3-D5 | medium | `lti.py:576-579`, `frequency.py:1068-1072`, `:469`, `:480-481` | `loop_margins` raises on valid, closed-loop-stable inputs: (a) closed-loop damping below the 1e-10 boundary tolerance raises `ValueError` "pole on the stability boundary" (33/400 near-boundary loops); (b) closed-loop poles near both z = ±1 raise `ValueError`; (c) the TF realisation of `(z−1)²(z+1)` raises numpy `LinAlgError` in `cayley`, because the z = 1 test uses raw eigenvalues 1.7e-8 away instead of the N5 cluster mean. | pre-existing (same at `90c89d0`) | `test_r3_d5_…` ×3 |
| R3-D6 | low | `lti.py:568-574` | GM and PM are float `\|L\|` and `arg L` at the crossing, with no per-margin error bar or flag. `eval_error` is only a loop-wide number. On a 2-state ill-conditioned loop GM is off by 5.7e-5 relative (eval_error 0.52) with status `ok`. Fuzz: 16 further unflagged GM mismatches above 1e-9 (besides the R3-D2 case), up to 5.7e-5. | pre-existing | `test_r3_d6_…` |
| R3-D7 | nit | `lti.py:426` | `alpha = 1/value` is rounded to nearest, so the upper end of `alpha_bounds` can be 1 ulp below the true α (4 loops). Round up instead. | new | `test_r3_d7_…` |
| R3-D8 | medium (accuracy wording) | lti.py:312, 451, 456, 550; frequency.py:117, 1000, 1004; docs/modules/control.md:150; SOURCES.md:124; validation/reports/control.md:65 | Text calls things "certified" or "rigorous" that are not proven. (a) `ms_upper` / `mt_upper` are documented as "**certified** upper bounds", but they come from a floating-point pencil test and are wrong in R3-D3. (b) `value` is called "the rigorous side" or "certified lower bound", but unless `exact=True` it rests on the first-order model, which R3-D4 shows is not a bound. (c) `PeakGain` "certified `value <= sup <= upper`". docs/modules/control.md describes `upper` honestly as "a computed bound"; the API docstrings do not. | new | — (docs) |

Nits (no xfail):
- **R3-N1** Contract "Faults" lists "engage_from channels". The Python executor also checks each
  block's **default** engage source (its own output channel) at every `step`, so a NaN
  actuator report fails a step that never reads it. The contract should say which.
- **R3-N2** N7 is incomplete in validation/reports/control.md (lines 34, 76).
- **R3-N3** The round-2 R4 test (`test_r4_ill_conditioned_realisation_is_flagged`) passes if
  any warning text contains "condition". That is weak but unchanged, as required.

### 14.5 R4: resolve instead of flag (study and recommendation)
Data: the first 60 `unvalidated` loops of the fuzz (discrete companion, similarity, tangent;
n ≤ 8), 77 exact crossings inside their `crossing_unresolved` intervals.

| Approach | Cost (measured) | Crossings recovered | Rigorous |
|---|---|---|---|
| Current: flag | 0.043 s per loop (module) | 0 / 77 (flagged, status `unvalidated`) | — |
| Exact rational re-evaluation of the module's own grid points in the flagged intervals (`frequency.exact_evaluate`), then bracketing | 13.6 s per loop on average (813.7 s for 60; 561 817 points; extrapolated from 20 timed points per loop) | **49 / 77**: the grid does not bracket every pair | signs yes, completeness no |
| mpmath LU at 30 / 60 digits on the same points | 0.67 / 0.60 ms per point, ≈ 5 s per loop (12 loops: 59.4 / 53.2 s) | as above | no (fixed precision, no bound) |
| **Exact transfer function + exact real-root isolation** (this oracle's method) | **median 0.016 s, max 0.037 s per loop** (n ≤ 8); companion n = 10 / 12 / 16 / 20 / 24: 0.07 / 0.14 / 0.32 / 0.49 / 1.40 s | **77 / 77** (complete by construction) | yes, for the given binary64 realisation |

**Recommendation: resolve, do not merely flag, for n ≤ 20.** When `crossings` raises any
`crossing_unresolved` flag (or `eval_error` exceeds about 1e-8), and the loop has at most 20
states, recompute the crossings with exact polynomial arithmetic:
- form the exact transfer function of the binary64 realisation;
- isolate the real roots of the gain and phase boundary polynomials (Sturm or Descartes);
- evaluate GM and PM at exactly refined points.

For n ≤ 8 this is cheaper than the float search itself, and it is complete and rigorous. It
would also close R3-D1 (no grid), R3-D2 (exact endpoints) and R3-D4 (no error model needed) on
that path. Above 20 states, keep the flag. Re-evaluating the existing grid in exact or
extended precision is **not** recommended: it costs 300× and still misses 28/77 crossings.
Caveat: "exact" refers to the binary64 matrices handed in. If those already carry rounding
from an upstream TF→SS conversion, that is a modelling error, outside this computation.

### 14.6 Recommended status
| Component | Status | Reason |
|---|---|---|
| Crossovers, GM/PM/delay margin (`frequency.crossings`, `loop_margins`) | **implemented** | R1, R2 and R3 are fixed on well-conditioned loops (0 silent misses in 1060 loops from 7 families). R3-D1 and R3-D2 are silent wrong margins with status `ok`. |
| R4 conditioning flags | implemented | They work for interior brackets but not for endpoints (R3-D2), and the error model is not a bound (R3-D4). |
| Ms, Mt, disk margin (`hinf_norm`) | **implemented** | The lower bound held in 259/259 loops, but the "certified" upper fails (R3-D3) and near-boundary loops crash (R3-D5). |
| LQR/LQI with refinement | numerically verified (unchanged) | Only docstrings changed; the round-2 exact-Newton tests still pass. |
| PID / contract executor (R6–R8, N1–N3) | **numerically verified** | Bitwise parity with a spec-only executor over 27 000 fuzzed operations, including 7 856 faults and 1 201 engagements. |
| Optional `control` extra / licence (N6) | pass | — |
| System identification | numerically verified (unchanged) | Untouched by these commits. |

### 14.7 Merge recommendation for PR #22
**Do not merge in the current state.** The executor work (R6–R8) is done and verified. The
margin layer, however, now *labels* results more confidently than before ("certified",
`status: ok`) while still returning silently wrong margins (R3-D1, R3-D2, R3-D3). R3-D2 is a
regression introduced by this fix round. Minimum before merge:
1. Fix R3-D2: an unverified endpoint must produce `crossing_unresolved`. This is a few lines.
2. Fix R3-D8: stop calling `upper` "certified", and qualify "rigorous" for `value` unless
   `exact`.
3. Either fix R3-D1 (a gain-based lower grid bound for the no-Cayley-centre case, or the exact
   path of §14.5) or flag that case as `unvalidated`.

After that, merging with margins at **implemented** and R3-D3 … R3-D7 tracked as strict xfails
is acceptable. The licence-policy overlap with #27 is left to the maintainer, as briefed.

### 14.8 Gate
`bash scripts/check.sh` (full) on this branch **passed** (exit 0):
- cargo fmt, clippy and test: OK.
- ruff: clean.
- pytest: **410 passed, 10 xfailed** (the round-3 strict xfails R3-D1 … R3-D7), 1 warning.
- cargo deny: advisories, bans, licences and sources OK.
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`.
- Notices: up to date (69 crates, 28 Python packages).
- pip-audit: no known vulnerabilities.

This section changes only report text after that run.

## 15. Implementer resolution of round 3 (2026-12-10, branch `feat/control`)
Implementer: fix agent for round 4. Base: `origin/verify/control-r3` (`0b6e200`) merged into
`feat/control`. The project decision for this round was: for loops of order ≤ 20, find the
crossings exactly, with an exact rational L and rigorous real-root isolation; above order 20, keep
the binary64 path and flag every result `unverified`.

### 15.1 Tool choice (stdlib integer arithmetic)
- `uv.lock` contains no exact-arithmetic package: no sympy, no python-flint, no mpmath.
- The integer and rational kernels needed are small: Berkowitz characteristic polynomial,
  primitive-PRS gcd, Yun square-free decomposition, Descartes/VCA isolation, and Routh/Schur
  tests. So `python/aeroforge/control/exact.py` implements them with the standard library
  (`int`, `fractions.Fraction`).
- This avoids adding a dependency, and with it any licence-record or pinning change.
- Cost is measured in §15.4. python-flint (MIT; it bundles FLINT, LGPL-3.0-or-later; both GPL-compatible) is noted as
  a later option if order > 20 ever has to be exact.

Method (docs/modules/control.md "Margins"):
- **Exact data.** Every binary64 entry is a dyadic rational. `L = D + (χ_{A−BC} − χ_A)/χ_A` is
  formed exactly. A transfer-function input uses its own coefficients, not a realisation. Common
  factors are cancelled with an exact gcd and kept as `hidden` for the internal-stability test.
- **Boundary.** s = jv, or the bilinear map z = (1+w)/(1−w), w = jt, for discrete loops. With
  x = v², this gives the integer polynomials `F` (|L|² − 1), `H` (Im L) and `R` (Re L).
- **Roots and margins.** Square-free parts of F and H are isolated on (0, B) by Descartes
  bisection. GM is `|L|` from the exact interval enclosure of `R` and `|L|²`. PM is `atan2` over
  the exact box, with corners in binary64, widened by 1e-12°.
- **Degenerate cases are flagged, not resolved:** tangency (even multiplicity), `F ≡ 0`
  (all-pass) and `H ≡ 0`.
- **Peaks.** Ms, Mt and |S − ½|: an exact Bruinsma–Steinbuch level-set iteration on `|N|² − g|D|²`.
  `value` is attained at an exact frequency. `upper` is a level proven to have no crossing, with
  the iteration stopped at `upper ≤ value·(1 + 2·rtol)`.
- **Modular gcd test.** It only skips exact gcds when a prime proves coprimality. Its proof is in
  the `exact.py` docstring: reduction modulo a prime that does not divide the leading
  coefficients can only raise the gcd degree.

### 15.2 Defects
| Defect | Fix | Test status |
|---|---|---|
| R3-D1 (high) missed low-frequency crossover, poles at z = ±1 | Order ≤ 20: no grid; exact isolation on the whole boundary, poles at z = ±1 handled by the bilinear map with common degree. Order > 20: unchanged grid, flagged `unverified`. | strict xfail removed; **passes** |
| R3-D2 (high) endpoint crossing dropped | Exact path: `Re L` at ω = 0 / Nyquist is evaluated exactly. Float path: an endpoint not proven negative or positive is reported as `crossing_unresolved` over [ω, ω]. | strict xfail removed; **passes**; new `test_float_path_flags_unresolved_endpoint` |
| R3-D3 (high) `upper` below the true peak | Order ≤ 20: exact level-set peak, so `upper` is proven. Order > 20: `upper` is documented as a float-pencil estimate, and the result carries `unverified`. `alpha_bounds` = (1/upper rounded down, 1/value rounded up). | strict xfails removed; **pass**; ζ = 1e-7 Mt within 1.3e-15 of the closed form |
| R3-D4 (medium) error model not a bound | Order ≤ 20: `evaluate_with_error` returns a proven bound, computed from the exact TF at the binary64 point (`sqrt_up(|d|²) + 2u|g|`). Order > 20: documented as a first-order estimate, "not a bound", and no longer called verified. | strict xfail removed; **passes** |
| R3-D5 (medium) `loop_margins` raises on stable inputs | Exact Routh/Schur stability; peaks on the exact path need no Cayley centre; `cayley` `LinAlgError` returns None. Any remaining `ValueError`/`LinAlgError` in a peak becomes the flag `peak_failed`. 1 + D = 0 gives `closed_loop_ill_posed`. | strict xfail removed; **passes** (all 3 sub-cases) |
| R3-D6 (low) no per-margin error bar | `Margins.gain_margin_bounds`, `phase_margin_bounds` (exact enclosures on the exact path; float-path bounds from the error estimate, with `unverified`) and `method`. | strict xfail removed; **passes** |
| R3-D7 (nit) `alpha` rounding | `recip_down` / `recip_up` (directed rounding). | strict xfail removed; **passes** |
| R3-D8 (medium) "certified"/"rigorous" | Removed or qualified in lti.py, frequency.py, docs/modules/control.md, SOURCES.md (BRUINSMA-STEINBUCH, HIGHAM) and validation/reports/control.md (lines 34, 65 and 76). "Proven" is used only for exact-arithmetic results. | grep for `certif`/`rigorous` finds only negations ("not a rigorous …", "not certified tuning", "not a certification criterion") |
| R3-N1 | docs/contracts/controller.md "Faults": start sources (`engage_from`, else the block's own output) are checked at every step. | doc only |
| R3-N2 (= N7) | validation/reports/control.md lines 34 and 76: "scaled residual … not a structured backward error". | doc only |
| R3-N3 | Not changed. The weak test is a verifier test and may not be edited. The stronger check is the implementer test `test_reviewer_r4_loop_is_resolved_exactly`: method `exact`, eval_error 0, status ok, no silent error. | — |

Implementer tests changed, with the justification in the test docstring:
`tests/test_control_recheck_margins_resolution.py`. Its error-model check now compares against the
exact value at the binary64 point, which is what the bound refers to, and not against the ideal
unit-circle point. The R4 loop and the companion loops are now expected to be resolved exactly
(no flags) rather than flagged. New: `tests/test_control_exact_margins.py` (18 tests).

### 15.3 Verifier tests I believe are wrong (left unmodified)
1. **`verify_control_r3_margins.py::test_unresolvable_cases_are_flagged_not_hidden[phase_crossing_next_to_axis_zero]`**
   - Loop: `5(s² + 3.0000001)/(s+1)³`. The test requires a `crossing_unresolved` flag, because
     on the float path |Re L| is below the evaluation-error bound.
   - On the exact path the crossing is resolved without ambiguity: GM = 16000000.040396117, with
     a proven enclosure [16000000.040396117, 16000000.040396119] (2 ulp), and PM 16.320489945542°
     ± 1e-12°.
   - The test's own first two assertions (no silent miss, no spurious crossing against the
     round-3 exact oracle) pass. Only the expectation of a flag fails, and that expectation is
     specific to the float path. Flagging a crossing that is proven would be a false
     "unresolved".
   - Suggested change for the verifier: require a flag *or* `method == "exact"` with the
     crossing inside its enclosure.
2. **`verify_control_margins.py::test_autopilot_loop_crossovers_match_oracle[heading_hold-lateral]`**
   (round 1)
   - On the rudder loop (order 7, ts 0.02 s) the module reports 4 phase crossings: 0,
     **1.9033947863235308e-08**, 0.5562270235710955 and 157.07963267948966 rad/s.
   - The round-1 float pencil oracle reports 3; it misses the one at 1.9e-8 rad/s.
   - The round-3 exact oracle (`tests/control_r3_oracle.py`, `ExactLoop.crossings()`) reports
     the same 4 frequencies as the module, so the crossing is real. It is a phase crossover with
     |L| ≈ 3e-17 (GM ≈ 3.08e16), so it does not change the reported margins: GM 11.57, PM −38.47°,
     status ok, method exact.
   - The test compares crossing counts against an oracle that is not exact at that frequency.
     Suggested change: use the round-3 exact oracle there.

### 15.4 Cost of `loop_margins`
Separate processes, median of 5, each measured twice (run 1 / run 2). The host was shared (load
9–31 on 18 cores), so absolute numbers vary by about 15 %.

| Case | this branch (exact) | `4541217` (round 3) | `90c89d0` (round 2) |
|---|---|---|---|
| 12-loop verifier set, total | 0.131 / 0.152 s | 0.486 / 0.537 s | 0.234 / 0.269 s |
| slowest of the 12 (altitude_hold:elevator) | 28 / 31 ms | 59–68 ms | 27–31 ms |
| order 20, cascade of resonances (ζ = 2e-3) | 0.053 / 0.061 s | 0.176 / 0.182 s | 0.088 / 0.090 s |
| order 20, dense similarity cond 1e4, gain 1e-4 (closed-loop stable, Ms 1.16895) | 0.242 / 0.240 s | 1.881 / 1.891 s | 0.248 / 0.206 s |
| order 20, discrete companion (closed-loop unstable, so no peaks) | 16 ms | 198 ms | 3.37 s |

Against X8 (per-loop median ≤ 0.1 s, ratio to `90c89d0` ≤ 3×): pass. The worst ratio is 1.17×
(order-20 dense, run 2). The order-20 cases are over 0.1 s per loop only for the dense
realisation, at 0.24 s; that case is outside the 12-loop set.

### 15.5 Status
- Margins (crossovers, GM, PM, delay margin) and Ms/Mt/disk margin: **implemented**. All round-3
  strict xfails now pass, but two verifier oracle tests fail (§15.3), so "numerically verified"
  is not claimed.
- LQR/LQI, system identification and the executor: **numerically verified** (unchanged by this
  round, apart from the R3-N1 contract wording).

### 15.6 Gate
`bash scripts/check.sh` (full) on this branch **exited 1**, at the pytest step:
- cargo fmt, clippy and test: OK.
- uv sync: OK.
- ruff: clean.
- pytest: **436 passed, 2 failed**. The two failures are the verifier tests in §15.3. No xfails
  remain.

Because `set -e` stopped the script at pytest, I ran the remaining steps by hand with the same
commands:
- cargo deny: advisories, bans, licences and sources OK.
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`
  (unchanged; no new dependency).
- Notices: up to date (69 crates, 28 Python packages).
- pip-audit: no known vulnerabilities.
- No `web/` package-lock, so that step does not apply.

This section changes only report text after that run.

## 16. Round-4 re-check of the exact margin path (independent, 2026-12-10)
Reviewer: independent round-4 verifier. I am not the implementer, and I did not write the
earlier rounds' tests. Branch `verify/control-r4`, created from `origin/feat/control` at
`0966ee5`: the fix round `33bdead` plus a merge of main. I did not change the implementation.
My oracle `tests/control_r4_oracle.py` shares no method with `exact.py` or with the round-3
oracle:
- it forms the transfer function by exact determinants at n + 1 integer points, followed by
  interpolation (not Berkowitz, and not Hessenberg);
- it counts roots with Sturm sequences (not Descartes);
- it tests stability with Hurwitz minors and Schur–Cohn (not a Routh array or the bilinear
  map);
- it confirms disputed crossings by exact resolvent solves at rational boundary points.

### 16.1 Expectations and tolerances (written and committed before any check was run)
| # | Expectation | Pass rule |
|---|---|---|
| E1 | Disputed test 1 (`phase_crossing_next_to_axis_zero`, the binary64 realisation of `5(s²+3.0000001)/(s+1)³` from `ct.ss`). Analytically, `L(j√3) = −5(a−3)/8 ≈ −6.25e-8`, with `Im L ∝ (a−ω²)(ω²−3)`. That is a transversal phase crossing at ω ≈ √3, distinct from the axis zero at √a, so it is not degenerate. I expect my oracle to find exactly one positive phase crossing there, with GM ≈ 1.6e7. | Implementer right if: one crossing in the module's bracket; my exact GM inside the module's enclosure; and two rational points on either side, evaluated exactly from the matrices, show a sign change of Im L with Re L < 0, plus a Sturm proof that Re L has no root between them. Otherwise the test stands. |
| E2 | Disputed test 2 (`heading_hold-lateral`, rudder loop, order 7, ts 0.02). I expect a phase crossing at ≈ 1.9034e-8 rad/s, caused by a zero or pole of the exact transfer function of the binary64 data that lies very close to z = 1, so that it is real in the data, and the round-1 float oracle misses it. | Implementer right if my oracle's phase-crossing set equals the module's four (count exact, ω within 1e-9 relative) and the 1.9e-8 crossing has the same two-point and Sturm proof as E1. Otherwise the test stands. |
| E3a | `RationalLoop.from_ss` / `charpoly` (Berkowitz, determinant lemma) are equal as rational functions to my interpolated transfer function. Tested on ≥ 300 realisations with n = 1…20, including exponent spreads up to 2^±300, subnormal entries and D ≠ 0. | 0 mismatches (exact equality `N₁D₂ = N₂D₁`). |
| E3b | `_sqf` (Yun) and `_gcd` / `_coprime` are correct: the factors multiply back to f (up to a constant), each factor is square-free, and the factors are pairwise coprime. `isolate_positive` returns exactly the Sturm count of positive roots, one per interval. Tested on random, clustered (Mignotte-type) and multiple-root polynomials. | 0 failures. |
| E3c | `_hurwitz` and `_schur` agree with Hurwitz minors and Schur–Cohn on random polynomials and on singular cases: zero first-column entries, zero rows (roots symmetric about the origin, imaginary-axis roots), and roots at z = ±1 and on the unit circle. A zero row must give "not strictly stable", never "stable". | 0 disagreements. |
| E3d | Crossings: on ≥ 1000 loops in my own families (seeds 4 000 000+), n ≤ 20, continuous and discrete, the module's crossing set equals my oracle's odd-multiplicity set. The families include poles and zeros at z = ±1, |D| → 1, near-cancellation, clustered roots, dense similarity with cond 1e±8, and large exponent spreads. Every bracket contains the oracle's root. Every GM enclosure contains the exact GM. Every PM enclosure contains the PM computed from my exact L at the oracle's root refined to 2^-90 (with 1e-12° slack for libm). | 0 missed crossings (the completeness criterion), 0 spurious, 0 enclosure violations. |
| E3e | Peaks: `value ≤ sup ≤ upper` for Ms, Mt and \|S − ½\| on ≥ 200 closed-loop-stable loops, proven by Sturm counts on `upper²V − U` and `value²V − U`. | 0 violations. |
| E4 | Every "proven" in code, docs and report is either exact arithmetic or names its assumption (libm `atan2`/`atan` for the PM interval and the discrete ω brackets). grep for `certif`, `rigorous`, `proven`, `guarantee`. | Each unqualified overstatement is a finding. |
| E5 | Degenerate sets are flagged `crossing_unresolved` with `reason`, status `unvalidated`: gain tangency, phase tangency, \|L\| ≡ 1 (continuous and discrete all-pass), and L real on the whole boundary (`k/s²`, `(s²+1)/(s²+4)`, discrete `(z²+1)/z`). | Each case flagged, with the right reason. |
| E6 | Above order 20 (n = 21…24 state space; transfer function of degree 21), every result carries `unverified`. This covers `loop_margins` and `crossovers`, and every public path that returns margins or peaks: `disk_margin`, `analysis.analyse`, `robustness.monte_carlo`. | Any user-facing result for n > 20 without the flag is a defect. |
| E7 | R3-D5: no raise on valid closed-loop-stable inputs: 400 near-boundary loops with n ≤ 20 (continuous and discrete), plus 100 loops with n > 20. `closed_loop_ill_posed` appears iff 1 + D = 0; `peak_failed` appears only on the float path. | 0 raises. |
| E8 | Performance: §15.4's timings reproduce within 2× (interleaved, min of N, separate processes). I expect that a worst case at n = 20 exists (wide exponent spread, clustered roots) taking > 60 s or > 1 GB, because I see no time or bit-length guard in `exact.py`. | Timing reproduces within 2×. A case > 60 s or > 1 GB with no guard and no fallback is a defect. |
| E9 | `git diff 4541217 33bdead -- tests/`: only xfail markers are removed from `verify_control_*`; the implementer-test changes are justified in their docstrings. | Anything else is a finding. |
| E10 | The merge `0966ee5` kept both the exact-margins and component-redistribution records. The licence-policy union with #27 is compatible with #27's "exactly one override per pinned package" rule. | Both sections present; a combined policy text is given. |

### 16.2 Adjudication of the two failing verifier tests
**1. `verify_control_r3_margins::test_unresolvable_cases_are_flagged_not_hidden[phase_crossing_next_to_axis_zero]`: the implementer is right, and the test is retargeted (not deleted).**

The binary64 data from `ct.ss` has `C = [5, 0, 15.000000499999999]`. From it, my oracle finds:
- exactly one positive phase crossing at ω ≈ √3, with exact GM 16000000.040396117;
- the module returns `method = "exact"`, no flags, and the GM enclosure [16000000.040396117, 16000000.040396119], which contains the exact GM;
- PM 16.320489945541997°, equal to the module's.

The proof (`test_e1_…`) uses two rational points, ω₁ = 1.7320508070 and ω₂ = 1.7320508080.
- Exact resolvent solves of the matrices give `L(jω₁) = −6.37e-8 − 2.72e-17 j` and `L(jω₂) = −6.16e-8 + 1.99e-17 j`.
- Im L changes sign while Re L < 0.
- Sturm counts on the boundary polynomials give exactly one root of Q and no root of R in (ω₁², ω₂²].

The crossing is transversal and distinct from the axis zero at √a, so it is not degenerate. "Unresolvable" was true only of the old float path, which was the target of round 3. The retargeted test, in `RESOLVED_ON_EXACT_PATH`, requires all of the following:
- the exact path, with no flags;
- one crossing whose bracket contains the oracle's ω;
- the oracle's exact GM inside `gm_bounds`;
- the float path (`frequency._float_crossings`) still flagging `crossing_unresolved`.

The other cases keep the flag assertion.

**2. `verify_control_margins::test_autopilot_loop_crossovers_match_oracle[heading_hold-lateral]`: the implementer is right, and the test is retargeted.**

The rudder loop (order 7, ts 0.02) has exact rational data. It has two real zeros at z = 1.0001077 and z = 0.9998857: the analytic double zero at z = 1, split by binary64 rounding. That split creates a genuine phase crossing at ω = 1.9033947863235308e-08 rad/s.

My oracle's phase-crossing set {0, 1.9033947863235308e-08, 0.5562270235710955, 157.0796…} equals the module's four crossings. The round-1 float oracle (a log grid starting far above 1e-8) misses the crossing at 1.9e-8.

The proof (`test_e2_…`): at two rational unit-circle points around the crossing, exact resolvent solves give Re L ≈ −3.24e-17 < 0, while Im L goes from +7.15e-27 to −7.17e-27. Sturm counts give Q one root and R none between the points.

The module reports GM 11.5739, PM −38.4748° and status ok, and the aileron loop also matches. The retargeted `_assert_same_crossings` now compares against the exact r4 oracle:
- the counts must be equal;
- the frequencies must agree within 1e-9 relative;
- every crossing the round-1 float oracle finds must be among the module's.

The justification is in its docstring.

### 16.3 Method and files
- `tests/control_r4_oracle.py`: an independent exact oracle (§16 header), validated before use:
  - analytic loops;
  - the transfer function equal to exact resolvent solves at 180 points;
  - 3000 stability polynomials checked against Hurwitz minors and Schur–Cohn;
  - 400 multiplicity cases.

  None of these showed a disagreement.
- `tests/verify_control_r4_margins.py`: 28 tests pass, and 8 are strict xfails naming R4-D1…D5. Each xfail was run with `--runxfail` and fails for its stated reason.
- Retargeted: `tests/verify_control_r3_margins.py` and `tests/verify_control_margins.py` (§16.2).
- Fuzz: 11 families, 1010 loops, seeds 4000201–4000212, n ≤ 20, continuous and discrete, plus the 220-loop modal_lowgain family (§16.5).

  The families:

  | Family | Loops | Closed-loop stable |
  |---|---|---|
  | modal | 100 | 8 |
  | companion_tf | 120 | 6 |
  | companion_ss | 100 | 3 |
  | D_to_1 | 100 | 23 |
  | near_cancel | 100 | 15 |
  | similarity | 100 | 12 |
  | exponent_spread (2^±300) | 100 | 6 |
  | clustered | 100 | 65 |
  | high_order (n 16–20) | 60 | 0 |
  | tustin_pid | 120 | 53 |
  | autopilot | 10 | 10 |

  Each loop is compared on:
  - exact transfer-function equality;
  - the crossing sets (odd multiplicity);
  - bracket containment;
  - the GM and PM enclosures;
  - flags;
  - closed-loop stability;
  - for stable loops, Sturm proofs of `value ≤ sup ≤ upper` for Ms, Mt and |S − ½|.

  The fuzz drivers are scratch scripts. The parts that matter are in `test_e3d` and `test_e3e` (6 families × 8 loops), which run in the gate.

### 16.4 Results against the expectations
| # | Result | Evidence |
|---|---|---|
| E1 | **Pass.** Implementer right. | §16.2; `test_e1_…` |
| E2 | **Pass.** Implementer right. | §16.2; `test_e2_…` |
| E3a | **Pass.** 0 mismatches. | 1010 fuzz loops (incl. 2^±300 spreads, D ≠ 0, n ≤ 20) + `test_e3a` (40 realisations incl. subnormal entries). |
| E3b | **Pass.** 0 failures. | `test_e3b`. One harness error of mine (a closed interval with an exact root at its endpoint) was fixed by counting the open interval; it was not a module error. |
| E3c | **Pass.** 0 disagreements. | 1500 random polynomials + the singular cases; `test_e3c`. |
| E3d | **Pass.** 0 missed and 0 spurious crossings, 0 bracket or enclosure violations, 0 flag or stability mismatches. | 1010 loops; `test_e3d`. Completeness criterion met where the module returns a result; on extreme inputs it raises instead (R4-D3/D4). |
| E3e | **Fail.** 11 violations (`upper = 0 < sup`). | R4-D1 |
| E4 | **Pass on wording.** "certified" and "rigorous" occur only negated. "Proven" refers to exact arithmetic, and the libm `atan2`/`atan` assumption is stated (exact.py:66–68, docs/modules/control.md:70–72). | The "proven" peak bound is false in practice (R4-D1), and so are the exact results under R4-D4/D5. |
| E5 | **Pass.** All 7 degenerate cases are flagged with the right `reason` (tangency, identically_one, identically_real), in both TF and SS form. | The second-order all-pass with D = −1 also carries `closed_loop_ill_posed`. |
| E6 | **Fail.** | `loop_margins` and `crossovers` with n = 21/22/24 and a degree-21 TF carry `unverified`, and `analysis.analyse` propagates it. But `lti.disk_margin` returns a `DiskMargin` with no flag, and `robustness.monte_carlo` drops all flags: R4-D2. |
| E7 | **Pass on the stated sample.** 900 calls (800 near-boundary with n ≤ 20, 100 with n > 20): 0 raises. `peak_failed` appears 2× (float path only). `closed_loop_ill_posed` appears exactly when 1 + D = 0. | Outside the sample, valid loops raise: R4-D3 and R4-D4. |
| E8 | **Timing reproduces within 2×** (§16.6). My expectation of a > 60 s or > 1 GB case at n = 20 was **wrong**: the worst I could construct was 23.6 s and 428 MB. | There is no guard, but the fixed iteration caps bound the runtime. They raise instead of falling back to the flagged float path: R4-D3. |
| E9 | **Pass.** | §16.7 |
| E10 | **Pass.** | §16.8 |

### 16.5 Defects
| ID | Severity | Location | Defect | Reproducer (strict xfail) |
|---|---|---|---|---|
| R4-D1 | **high** (new in 33bdead) | exact.py:1088–1114 (`exact_peak`) | The level-set search starts from `best = U(0)/V(0)` (or the Nyquist end), lifted only by float closed-loop-pole hints. In discrete time a real closed-loop pole gives no hint, because angle 0 makes t = 0 and angle π is excluded. Two cases make that start 0: an open-loop pole at s = 0 or z = 1 (any integrator) makes S(0) = 0, and a pole at z = −1 gives end = 0. If no hint lifts `best`, the first level is `0·grow = 0`, and `_var(V·0 − U)` returns `value = upper = 0` as a "proven" bound. Result: Ms = ms_upper = 0.0 with status ok and no flag. | `0.2/(z²−1)` (dt 0.1): the module returns Ms = ms_upper = 0.0, true Ms = 1/0.9 = 1.111. Fuzz: 10/53 stable Tustin-PID loops and 1 companion_ss. |
| R4-D2 | medium (pre-existing structure; robustness.py unchanged since ed7c496) | `lti.disk_margin`, `robustness.monte_carlo` | Above 20 states, `disk_margin` returns an unflagged float result. `monte_carlo` drops every flag from its per-sample results. | n = 21 loop |
| R4-D3 | medium | exact.py:905–917 (`_gm_enclosure`, 400 cap); 507–514 (`_sign_near`, 4000 cap) | When a fixed cap is hit, the code raises instead of falling back to the flagged float path. `UnboundLocalError: 'glo'` occurs if `Vl > 0 and Rh < 0` never held; `ArithmeticError("sign not resolved")` is marked `pragma: no cover` on the false premise that `p(r) ≠ 0` guarantees an exit within 4000 bisections. | Two parametrized reproducers: 6 modes with ζ = 2^-40 clustered within 2^-40 (n = 12); a phase crossing within 2^-600 of an axis pole. Sweep: dense n = 20 with spread e = 120 after 23.6 s; light modal clusters at e = 40/200/500. |
| R4-D4 | medium | exact.py:520–569 (`f_down`, `f_up`, `sqrt_down`, `sqrt_up`) | Conversion of rationals above DBL_MAX raises `OverflowError`, which escapes `loop_margins`. A crossover or peak above ~1.34e154 rad/s, or a magnitude above that, is affected. Returning `inf` from `*_down` would instead be a false lower bound. | `1e155/(s+1)`; a peak of 1e156; `sqrt_down(10**320)`, `f_down(10**400)`. Also hit by 2^±250 spread loops. |
| R4-D5 | low | `frequency.realisation` → `RationalLoop.from_ss` | The exact transfer function is formed from the matrices *after* `matrix_balance`. When balancing underflows B/s, the data changes silently, and the "exact" result is exact for a different loop: 2 spurious gain crossings, PM 180, status ok, no flag. | balancing-underflow loop in `test_r4_d5_…` |

modal_lowgain (220 loops, seed 4000211): see §16.10. 0 issues.

### 16.6 Performance (re-measured)
Method: min of 7, three separate processes, interleaved, load ≈ 15.

| Case | §15 claim | Measured |
|---|---|---|
| 12-loop autopilot set | 0.131–0.152 s | 0.139–0.147 s |
| order-20 cascade (ζ = 2e-3) | 53–61 ms | 60.5–65.9 ms |
| dense order-20 (my own construction, cond 1e4) | 0.24 s | 106–109 ms |
| discrete companion n = 20 | 16 ms | 28–31 ms |

Worst cases I constructed at n ≤ 20 (single runs, `/usr/bin/time -l` max RSS):
- dense with entry spread 2^±100: 19–20 s, ≈ 131 MB.
- dense closed-loop-stable, spread e = 120: 23.6 s, then `ArithmeticError` (R4-D3).
- TF, coefficient spread 2^±1000: 3.3–5 s, 408–428 MB.
- subnormal dense: 4.4 s.
- a near-tangency separated by 2^-999: 0.01 s, and correct.

No case reached minutes or 1 GB. `exact.py` has no time or bit-length guard. Its runtime is bounded only by the iteration caps (4000 / 400 / 256 / `max_iter` 200), and hitting a cap raises (R4-D3) instead of degrading to the flagged float path. Recommendation: catch cap exhaustion and fall back with `crossing_unresolved` / `peak_failed`. A bit-length budget would also be cheap insurance.

### 16.7 Test history (E9) and R3-N3
`git diff 4541217 33bdead -- tests/` spans two commits. One is the round-3 verifier's own `0b6e200`, which adds `control_r3_oracle.py` and the `verify_control_r3_*` files. The other is the implementer's `33bdead`. The implementer's own changes (`git diff 0b6e200 33bdead -- tests/`) are:
- `verify_control_r3_margins.py`: only the 7 strict-xfail decorators R3-D1…D7 removed (38 lines, all decorator and reason text). The test bodies are unchanged, and the oracle and earlier verify files are unchanged.
- `test_control_recheck_margins_resolution.py` (an implementer test):
  - the error model is evaluated at the binary64 point, a documented narrowing of the claim;
  - the round-2 R4 loop is expected exact/ok;
  - the companion loops expect 0 flags;
  - one peak test is updated.

  Each change is justified in its docstring. Narrowing is legitimate here because the exact path replaces the float bound for n ≤ 20.
- `test_control_exact_margins.py`: new.

R3-N3 is resolved. On the exact path the round-2 R4 loop's crossing counts agree with the oracle without the "or a warning was raised" disjunct, and `test_r3_n3_…` pins this.

### 16.8 Merge state (E10) and the licence-policy union with #27
At `0966ee5`, the merge of main touched only local-only project state files; both the exact-margins and component-redistribution records were preserved.

`git merge-tree 0966ee5 origin/feat/geometry` (#27, 666356c) conflicts in:

| File | Conflicting hunks |
|---|---|
| SOURCES.md | 1 |
| THIRD_PARTY_NOTICES.md | 2 |
| licenses/policy.toml | 2 |
| pyproject.toml | 2 |
| uv.lock | 3 |

The policy resolution:

1. **Review-list hunk.** Take the union. Keep control's eight component ids, then geometry's two:
   ```toml
     # Component licences bundled in matplotlib; each needs a per-package acceptance.
     "LicenseRef-Matplotlib",   # PSF-style matplotlib licence (no SPDX id)
     "LicenseRef-BaKoMa-Fonts", # Computer Modern Type 1 fonts; permits redistribution/embedding
     "LicenseRef-Gist-Yorick",  # LLNL BSD-style notice on gist/yorick colormaps
     "Bitstream-Charter",       # test font, permissive
     "MIT-Modern-Variant",      # HarfBuzz
     "Qhull",                   # notice-only conditions
     "Bitstream-Vera",          # DejaVu fonts (Bitstream Vera Font License); data files
     "LicenseRef-Arev-Fonts",   # Arev glyphs in DejaVu (Tavmjong Bah, Vera-style); data files
     "libpng-2.0",           # permissive (notice); GPL-compatible
     "libtiff",              # HPND-style permissive notice; GPL-compatible (FSF: HPND)
   ```
   FTL and IJG merged automatically.
2. **matplotlib override hunk.** Keep exactly **one** `[[override]]` for matplotlib, control's, with `accepted = true`, control's extended `expression` and its evidence. Geometry's "needs-review (acknowledged)" notes are obsolete, because control accepts the identifiers they wait for. Append one paragraph to control's `notes`:
   ```
   Also reachable through the optional `cad` extra (cadquery-ocp -> vtk -> matplotlib, vtk
   `Requires-Dist: matplotlib>=2.0.0`); the geometry verification
   (validation/reports/geometry-verification.md §4) reached the same findings independently
   and measured that the STEP export path does not load matplotlib (_dyld_get_image_name).
   ```
   #27's `cadquery-ocp` and `vtk` overrides follow unchanged.

I checked the combined file against #27's rule (R3-L2): I loaded it with #27's own `Policy.from_dict` and checked it against #27's `uv.lock`. Result:
- 0 errors and 0 conflicted packages;
- exactly one override per package (matplotlib unpinned; cadquery-ocp and vtk pinned per wheel);
- all 12 review ids present.

The union is compatible with R3-L2. SOURCES, NOTICES, pyproject and uv.lock need ordinary unions. Regenerate uv.lock with `uv lock` after taking both extras; do not hand-merge it.

### 16.9 Status and merge recommendation
- **Crossovers, GM, PM (`loop_margins` / `crossovers`, exact path, n ≤ 20): numerically verified.**
  - 0 missed crossings in 1230 independent loops, across all families (§16.10).
  - Both adjudications confirm the exact path against an independent exact oracle.
  - Every enclosure contains the exact value.

  Conditions: R4-D3 and R4-D4 (raises, never silently wrong) and R4-D5 (silent, but only with balancing underflow) stay tracked as strict xfails. The domain limits (finite results below ~1.3e154; no underflow in balancing) go into docs/modules/control.md.
- **Ms, Mt, disk margin (`ms`, `ms_upper`, `mt`, `disk_margin`): NOT numerically verified.** R4-D1 returns a false "proven" upper bound of 0 with status ok on ordinary loops with an integrator. R4-D2 leaves unflagged results above order 20. These stay `unvalidated`.
- **Merge recommendation: do not merge #22 until R4-D1 is fixed and re-verified.** The fix is small:
  - seed `best` from the exact value at a strictly positive point, or from max(U/V) on a coarse exact grid;
  - never accept `best = 0` as an upper bound.

  R4-D2…D5 may merge as tracked strict xfails, with the design rationale recorded. Resolve the #27 conflict with the policy union in §16.8.

Gate (`bash scripts/check.sh`, run on the test tree of this commit; this section is docs only): **exit 0**. Every stage passed: cargo fmt, clippy and test; uv sync; ruff; pytest; cargo deny; python licences; notices; pip-audit. pytest: 468 passed, 8 xfailed (R4-D1…D5), and 1 warning (scipy `matrix_balance` cast inside the R4-D5 reproducer, part of that defect). The two previously failing verifier tests now pass, retargeted per §16.2.

### 16.10 Last fuzz family (modal_lowgain)
`modal_lowgain` uses 220 modal loops, n = 1…20, continuous and discrete, seed 4000211. The gain is scaled so that |L| peaks between 10^-0.5 and 10^0.7, which makes both crossings and closed-loop stability likely. Results:
- 0 issues: 0 transfer-function, crossing, bracket, enclosure, flag or stability mismatches;
- 56 loops closed-loop stable, with all peak proofs holding;
- worst module time 0.32 s, worst oracle time 13.6 s, wall time 31 min.

Fuzz totals: 1230 loops, 257 of them closed-loop stable.
- 0 missed or spurious crossings;
- 0 enclosure violations;
- 11 peak violations, all R4-D1 (`upper = 0`).

## 17. Implementer resolution of round 4 (2026-12-10, branch `feat/control`)
Implementer: fix agent for round 5. Base: `origin/verify/control-r4` (`5583c1c`), fast-forwarded
into `feat/control`. The exact-path budget amendment below is recorded in this report and in the
PR description.

### 17.1 Defects
| Defect | Fix | Test status |
|---|---|---|
| R4-D1 (high) `upper = 0` "proven" | `exact_peak` seeds the search with exact samples at `x = 4^k`, `k = −12…12`, as well as `x = 0`, `x → ∞` and the pole hints. If every sample is 0, it tries one of any `deg U + 1` positive integers. The level-set proof is accepted only from `g > best > 0`, and `upper ≥ value > 0` is checked. The midpoint between level crossings is now refined to 1/64 of the hump width (`_between`), which keeps the iteration fast on resonances narrower than the bracket. | strict xfail removed, **passes**. New: `test_proven_peak_upper_bounds_dominate_exact_samples` (3 families × 12 stable loops; exact `\|S\|`, `\|T\|`, `\|S − ½\|` at ≈ 100 rational boundary points each, evaluated without `exact.py`), the analytic `0.2/(z²−1)` test, and an `exact_peak` unit test |
| R4-D2 (medium) unflagged results | `DiskMargin` gains `flags`, `method` and `status`. `disk_margin` and `loop_margins` flag `unverified` (`reason = order_above_20` or `exact_budget`) and `closed_loop_ill_posed`. `UncertaintyResult` keeps every sample's flags (with `sample`), plus `sample_status`, `status` and `flag_counts()`. | strict xfail removed, **passes**; new `test_disk_margin_flags`, `test_monte_carlo_keeps_every_sample_flag` |
| R4-D3 (medium) caps raise | (a) GM and PM are enclosed by the Taylor form at the bracket's end (`_ienc`). The monomial-basis enclosure needed hundreds of extra bisections on clustered loops, which caused the `glo` `UnboundLocalError`. (b) Every cap is adaptive: Mahler's root-separation bound of the product of the polynomials involved, plus the bracket's size. (c) Guards: `EXACT_TIME_BUDGET` = 20 s per exact computation and `EXACT_MAX_BITS` = 60 000 bits. (d) A guard or cap raises `ExactBudgetExceeded`, which `frequency.crossings` / `hinf_norm` catch, falling back to the float path with `unverified`/`exact_budget`. If the float path fails as well, the result is `crossing_unresolved`/`float_failed`, with no raise. (e) `isolate_positive` now splits geometrically at powers of two before VCA bisection. | both parametrized xfails removed, **pass** (method `exact`). New: size-guard, time-budget, float-failure and "budget does not change results" tests |
| R4-D4 (medium) overflow | `f_down`/`f_up`/`sqrt_down`/`sqrt_up` work on the rational directly, with integer `isqrt` and no intermediate float. Above `DBL_MAX` they return `DBL_MAX` (down) and `inf` (up). `to_float` never raises. `to_w`, `_pm_enclosure` and the endpoints use the rational bounds. | 3 parametrized xfails removed, **pass**. New: directed-rounding property test on 9 extreme rationals; `1e155/(s+1)` and the Ms ≈ 5e156 loop |
| R4-D5 (low) balancing underflow | `frequency._balance_exact` applies the power-of-two similarity only if every scaled entry stays finite and normal (zeros stay zero) and every scale is a power of two; otherwise the data are kept as handed in. A power-of-two product is exact under exactly these conditions, so the exact transfer function and the float evaluation are always those of the input. | strict xfail removed, **passes**; new tests for the underflow case (data kept, transfer function equal) and the exact-balancing case (transfer function equal) |

Verifier tests: only the 5 strict-xfail decorators (8 parametrized cases) were removed from
`tests/verify_control_r4_margins.py`; `git diff` shows 28 deleted lines, all decorator text.

### 17.2 R4-D1 before and after
`0.2/(z² − 1)`, dt 0.1: before (`5583c1c`) Ms = ms_upper = **0.0**, status ok. After: Ms =
1.111111111111111, ms_upper = 1.1111111113333334. The analytic value is 1/0.9 =
1.1111111111111112, so value ≤ 1/0.9 ≤ upper. Mt: 1 ≤ mt_upper.

The verifier's 10 Tustin-PID fuzz loops are not in the repository (§16.3: the fuzz drivers were
scratch scripts). I built my own Tustin-PID family: ZOH plants of order 1–3, a Tustin integrator
(pole at z = 1), and a Tustin derivative either unfiltered (pole at z = −1) or filtered. I
checked each stable loop's Ms and Mt bounds with the round-4 verifier's Sturm oracle
(`O.attained`, `O.bound_holds`):

| Family (seed) | Stable loops | Violations before (`5583c1c`) | Violations after |
|---|---|---|---|
| gains 10^[−1, 0.7] (7) | 60 | 1 (`upper = 0`) | 0 |
| gains 10^[−2.5, −0.5] (11) | 120 | 13 (all `upper = 0`) | 0 |

The verifier's own fuzz families in `verify_control_r4_margins._FAMILIES`, at 150 loops each
(900 loops, seeds 5000000+) instead of the gate's 8, gave 0 crossing, enclosure, flag or
stability mismatches. All 1053 peak bounds held under the oracle's Sturm proofs. Wall time: 20 s.

### 17.3 Guard: measured worst cases
`/usr/bin/time -l`, one process per loop, n = 20, host load 40–54 on 18 cores (the constructions
are in docs/modules/control.md "Budgets"):
- dense, entry exponents ±100: 0.59 s, 138 MB, exact.
- dense, exponents ±120 and closed-loop stable: 0.76 s, 145 MB, exact.
- dense, exponents ±300: 3.1 s, 142 MB, exact.
- dense, exponents ±600: 8.0 s, 147 MB, exact.
- dense, exponents ±1000: 2.8 s, 144 MB. The size guard trips; the float path then overflows,
  and the result is `crossing_unresolved`/`unverified`.
- transfer function with coefficients `2^±1000`: 0.75 s, 140 MB.
- subnormal entries: 3.3 s, 146 MB.
- light clusters (ζ = 2^−40, within 2^−40, 10 modes): 0.24 s.
- phase crossing within 2^−600 of an axis pole: 0.07 s.

The worst measured case is now **8.0 s and 147 MB, exact**. For comparison, the verifier
measured 23.6 s followed by a raise, and up to 428 MB. On my ±100 construction, before
geometric splitting, crossing isolation alone took 11 s and 1.7 GB. With the guards the runtime
of one exact computation is bounded by 20 s plus the float fallback. The time budget depends on
the host load; the size guard and the caps do not.

> **Correction (round 6, §19).** Two statements above were wrong, as the round-5 verifier showed
> (R5-D5, §18.4). (1) The times are CPU-bound process times measured at load 40–54; at higher
> load the same ±600 loop reaches the 20 s wall budget (§18.5). (2) "Bounded by 20 s plus the
> float fallback" did not hold: the fallback evaluated the error of every grid point exactly,
> with no budget (366–442 s), and each crossing set and each peak had its own 20 s, so one
> `loop_margins` call could use 4 × 20 s before that. Since round 6 one call has one budget
> for all its exact work and the fallback does no exact arithmetic; the measured bound is in
> §19.3.

### 17.4 Cost of `loop_margins` (re-measured)
Interleaved per the timing-under-load method: min of 7 per process, 3 rounds alternating
versions, exact-TF caches cleared before every call, host load 17–33.

| Case | this branch | `5583c1c` |
|---|---|---|
| 12-loop verifier set, total | 0.083–0.088 s | 0.128–0.133 s |
| slowest of the 12 | 11.4–13.4 ms (heading_hold:rudder; altitude_hold:elevator 11.7–12.3) | 27.8–28.7 ms (altitude_hold:elevator) |
| largest per-loop ratio | 1.3× (ζ = 1e-3 resonance, 3.0 vs 2.3 ms) | — |
| order-20 cascade (ζ = 2e-3) | 11.8–13.1 ms | 52.2–54.8 ms |
| order-20 dense, cond 1e4 | 151–171 ms | 202–212 ms |

### 17.5 Exact-path budget amendment (round 5, superseded by §19.4)
Superseded by the revised text in §19.4: the "20 s per exact computation" below allowed several
budgets per call and an unbounded fallback (R5-D5).

> Exact-margins budget amendment (round 5). The exact path has three guards: a wall-time budget of 20 s per
> exact computation, a size guard of 60 000 bits on the boundary-polynomial coefficients, and
> bisection caps from Mahler's root-separation bound. Exhausting any of them falls back to the
> floating-point path, flagged `unverified` with `reason = "exact_budget"`. A failing fallback is
> flagged `crossing_unresolved` with `reason = "float_failed"`. A valid loop never raises. The
> exact transfer function is always formed from the data as handed in, and balancing is applied
> only when it is exact. Peaks start from exact positive samples, and an upper bound is accepted
> only above a positive attained sample.

### 17.6 Licence (matplotlib)
The `licenses/policy.toml` override stays `accepted = true`, for installation as a pip
dependency only. Its notes, and a scope paragraph added to
`licenses/evidence/matplotlib-3.11.2.md`, now say that redistribution in a desktop or installer
bundle is **needs-review** (per the component-catalogue matplotlib review of 2026-12-10): the DejaVu
fonts are not covered by the wheel's LICENSE, and 41 Adobe AFM files are marked "All Rights
Reserved". They also say what would resolve it. The §16.8 policy union is the target for the #27
merge and is not applied on this branch, which does not need it.

### 17.7 Status
- Crossovers, GM and PM for n ≤ 20: numerically verified (§16.9). This round changes their
  internals (enclosures, isolation, balancing, overflow), so I ask for re-verification of these
  changes.
- Ms, Mt and the disk margin: **implemented**. All R4 xfails now pass, but they have not been
  re-verified independently.
- LQR/LQI, system identification and the executor: numerically verified (unchanged).

### 17.8 Gate
`bash scripts/check.sh` (full) **passed** (exit 0). Every stage passed: cargo fmt, clippy and
test; uv sync; ruff; pytest; cargo deny; Python licences; notices; pip-audit.
- pytest: **500 passed**, 0 xfailed, 0 failed.
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`
  (unchanged).
- Notices: up to date (69 crates, 28 Python packages).
- pip-audit: no known vulnerabilities.

This section changes only report text after that run.

## 18. Round-5 re-check of the exact margin path (independent, 2026-12-10)
Reviewer: independent round-5 verifier. I am not the implementer, and I did not write the
earlier rounds' tests or oracles. Branch `verify/control-r5`, created from `feat/control` at
`159ee4c` (the fix round `0d762a8` plus a merge of main). I do not change the implementation.
My oracle (`tests/control_r5_oracle.py`) does not use `aeroforge.control.exact` and shares no
method with it (see §18.2).

### 18.1 Expectations and pass rules (written and committed before any check was run)
| # | Expectation | Pass rule |
|---|---|---|
| F1 | **R4-D1.** On my own Tustin-PID family (≥ 300 discrete loops: ZOH plants of order 1–3, some with an integrator; Tustin integrator at z = 1; unfiltered derivative at z = −1 or a filtered one; gains 10^[−3, −1] and 10^[0, 1.5]) and a continuous PID family with integrators (s = 0, double integrators), every closed-loop-stable loop has proven bounds with `value ≤ sup ≤ upper` for Ms, Mt and \|S − ½\| (the latter through `disk.alpha_bounds`). The supremum is enclosed by my oracle: critical points (roots of `U′V − UV′`, discrete in `c = cos θ` via Chebyshev series, not the bilinear map) isolated by Sturm sequences and evaluated with `mpmath.iv` at ≥ 300 bits, plus the end points. | 0 violations (`upper < sup_lo` or `value > sup_hi`). Tightness: `(upper − sup)/sup ≤ 3e-10` and `(sup − value)/sup ≤ 3e-10` (rtol = 1e-10 ⇒ `upper/value ≤ (1 + 2·10⁻¹⁰)` plus a few ulps). Every `upper > 0`. |
| F2 | **R4-D2.** Above order 20 (n = 21…24 state space, degree-21 TF), `disk_margin`, `loop_margins(...).disk`, `analyse` and `monte_carlo` carry `unverified` (`reason = order_above_20`), `method = "float"`, `status = "unvalidated"`; `monte_carlo.flags` has every flag of every sample (count equal to the sum of the per-sample `analyse` flags). I also look for any other public function returning a margin or peak without a flag or marker. | 0 unflagged user-facing results. A public path that returns an unproven value with no flag or marker is a finding. |
| F3 | **R4-D3.** (a) With the time budget or size guard forced (monkeypatched to 0 s / a few bits) on ≥ 100 loops, nothing raises and each result is flagged `unverified`/`exact_budget` (or `crossing_unresolved`/`float_failed`). (b) I try ≥ 8 adversarial constructions at n ≤ 20 aimed at code outside the budget (exact TF formation, gcd of hidden modes, Routh stability, float fallbacks with near-boundary closed-loop poles, `D → −1`). (c) The Mahler (1964) statement is read in the paper, and the constants in `_sep_bits` are checked against it. | (a), (b): 0 raises; no call above 60 s or 1 GB. (c): the code's cap is ≥ the bound for the square-free part of the product, and the cited statement matches the paper. Any raise or unbounded case is a defect. |
| F4 | **R4-D4.** `f_down`, `f_up`, `sqrt_down`, `sqrt_up`, `recip_*` against my own exact directed rounding on ≥ 2000 rationals spanning 2^±1100, plus DBL_MAX ± ½ ulp, subnormals, 0 and negatives. Loops with crossovers, margins or peaks above DBL_MAX return brackets that contain the true value, without raising, and the reported value matches the documented convention. | 0 rounding violations (exact rational comparisons). Above DBL_MAX: lower bound DBL_MAX and upper bound inf. A reported value that contradicts docs/modules/control.md is a nit. |
| F5 | **R4-D5.** ≥ 100 loops whose balancing would underflow or overflow (entries near 2^±1022, subnormal entries), and ≥ 100 where it is exact. The oracle uses the data as handed in. | Exact TF equal to the oracle's (`N₁D₂ = N₂D₁`); 0 spurious and 0 missed crossings. |
| F6 | **Crossovers, GM, PM.** Fuzz ≥ 1000 loops (≥ 400 continuous, ≥ 400 discrete), n ≤ 20, seeds 6 000 000+. Families: modal, companion TF, poles/zeros at s = 0 and z = ±1, D ≠ 0 including \|D\| → 1, near-cancellation, clustered roots, similarity-transformed dense, exponent spread up to 2^±60, the Tustin-PID loops of F1. The oracle forms the TF by integer Faddeev–LeVerrier (not Berkowitz), finds crossings by Sturm sequences (continuous in x = ω², discrete in c = cos θ), refines roots to 2^-200, and encloses GM and PM with `mpmath.iv`. | Exact TF equality; 0 missed and 0 spurious crossings; every frequency bracket contains the oracle root; every GM and PM enclosure contains the oracle value (no slack beyond the module's own 1e-12°); degenerate sets flagged; closed-loop stability equal (oracle: `mpmath.polyroots` at ≥ 200 digits with its error estimate; undecided cases reported). |
| F7 | **Cost.** 12-loop set, this branch vs `5583c1c`, interleaved, min of 9 per process, ≥ 3 rounds. Worst case: dense n = 20, `k ∈ [−600, 600]` (§17.3: 8.0 s, 147 MB), with `/usr/bin/time -l`. | 12-loop total within 2× of 0.083–0.088 s, and the ratio to `5583c1c` ≤ 1. Worst case ≤ 16 s and ≤ 300 MB. None of my constructions > 60 s or > 1 GB. |
| F8 | **Test integrity.** Between `5583c1c` and `159ee4c`, `tests/verify_control_r4_margins.py` differs only in xfail decorators (AST comparison of every test with decorators removed), and no other `verify_control_*` or oracle file changes. Mutation check: ≥ 5 mutants of the round-5 fixes (seeding, directed rounding, balancing guard, DiskMargin flags, monte_carlo flags, budget fallback). | AST-identical bodies. Every mutant is killed by at least one new test; a surviving mutant is a test-gap finding. |
| F9 | **Licence.** The matplotlib override in `licenses/policy.toml` stays `accepted = true` for pip installation, and its notes and evidence say redistribution is needs-review (DejaVu and Adobe AFM gaps). | No contradictory statement in policy, evidence, notices or docs. |
| F10 | **Gate.** `bash scripts/check.sh` on this branch. | Exit 0. |

LQR/LQI and system identification: I expect no change since round 4 (`git diff 5583c1c 159ee4c`
on their code), so their status carries over; any change is re-checked.

### 18.2 Method and files
- `tests/control_r5_oracle.py` (standard library only; `aeroforge.control.exact` is not
  imported). Transfer function by integer Faddeev–LeVerrier on the binary64 entries as handed
  in (no balancing), reduced by its own polynomial gcd for crossings, unreduced for closed-loop
  stability. Crossings: continuous in `x = ω²`, discrete in `c = cos θ` via Chebyshev series of
  the numerator and denominator autocorrelations (no bilinear map). Real roots isolated by Sturm
  sequences, end-point roots divided out, and refined to a relative width 2^−200 (geometric
  bisection while the bracket spans more than a binade). GM, PM and peaks are enclosed by exact
  rational interval Horner evaluation with certified rational bounds of `sqrt` (integer square
  root), `atan` (series with an explicit remainder and Machin's π), `acos`. Peaks: critical
  points of `|N|²/|D|²` (roots of `U′V − UV′`) plus the end points. Stability: Hurwitz by the
  Cauchy index (continuous) and integer Schur–Cohn (discrete), exact, no undecided cases.
- **Deviation from §18.1.** §18.1 named `mpmath.iv` (≥ 300 bits) for the enclosures and
  `mpmath.polyroots` for stability. `mpmath` is not in `uv.lock` and I installed nothing, so
  the oracle uses exact rational intervals and exact stability tests instead. Both are at least
  as strong (no rounding at all; stability is decided in every case). The pass rules are
  unchanged.
- Oracle validation: analytic cases in `test_oracle_*` (`2/(s+1)`: PM 120°; `4/(s+1)³`: GM 2;
  a Nyquist end-point crossing with GM 3; the all-pass and `1/s²` degeneracies; Ms of
  `0.2/(z²−1)` = 10/9; the resonance peak `1/(2ζ√(1−ζ²))`; π and atan(1)); Schur–Cohn against
  `numpy.roots` on 600 random polynomials (600/600); peak values against dense grids where the
  oracle and the module disagreed.
- Oracle errors I found and fixed (none was a module error): a hidden z = ±1 cancellation
  (fixed by reducing the TF); Schur–Cohn with Fractions grew exponentially (integer `prim`
  normalisation); an end-point root of the critical-point polynomial displaced an interior root
  in isolation (7 Tustin-PID "Ms above sup" cases; the module's 1.17244793452 was confirmed by a
  grid); a refinement tolerance relative to the upper end of a multi-binade bracket (6
  balance_uf "bracket" cases). The main fuzz was rerun after the first fix; after the last one
  the margin and peak verdicts were unaffected (they were already tight), and a 220-loop spot
  rerun with the final oracle (seeds 6 300 000+) found 0 issues.
- `tests/control_r5_families.py`: 12 loop families (below), `compare` (TF equality, counts,
  brackets, enclosures, degeneracy flags, stability, peaks and tightness).
- `tests/verify_control_r5_margins.py` (gate): oracle self-checks, a 33-loop gate subset of
  the fuzz, R4-D2/D3/D4 property tests, and the six strict xfails R5-D1…D6.
- Scratch drivers (not committed): the parallel fuzz, the adversarial constructions, the
  timing script, the mutation script.

### 18.3 Results against the expectations
| # | Result | Evidence |
|---|---|---|
| F1 | **Pass.** 0 violations, 0 loose bounds. | 320 Tustin-PID loops (181 closed-loop stable) and 120 continuous PID loops (79 stable) inside the 1340-loop fuzz; every stable loop × (Ms, Mt, disk α): `value ≤ sup ≤ upper`, both gaps ≤ 3e-10 relative, every `upper > 0`. The R4-D1 reproducer `0.2/(z²−1)` gives Ms = 10/9 enclosed. R4-D1 is fixed. |
| F2 | **Pass, with one finding.** | `loop_margins`, `.disk`, `disk_margin` (n = 21, 22, 24), `analyse` and `monte_carlo` (18-lag altitude-hold plant, n = 23) carry `order_above_20`; `monte_carlo.flags` has every sample's flags (count = the per-sample sum). The one public path left without a marker is `lti.peak_gain`: R5-D2. |
| F3 | **Fail (R5-D1, R5-D4, R5-D5, R5-D6).** | (a) 120 loops (all 12 families, seeds 6 400 000+) × 2 guards (time budget 0 s; size guard 8 bits). `loop_margins` and `crossovers`: 119/120 flagged `unverified`/`exact_budget` (or `float_failed`) under each guard. **1 loop raises `RuntimeError` under both guards: R5-D6.** `disk_margin`: the 57 closed-loop-stable loops are flagged, and the 63 unstable loops return α = 0, `exact`, unflagged. That is correct: my oracle confirms all 63 unstable, and instability is decided by the exact stability test, which needs no peak search. The slowest forced fallback took 113 s (`crossovers`, balance_uf 6400035, load ≈ 70): R5-D5. (b) 11 constructions, below. (c) Pass: Mahler (1964), Theorem 2, read in the paper: Δ(f) > √3·m^−(m+2)/2·\|D\|^½·M(f)^−(m−1) (m ≥ 2). For a square-free integer f, \|D\| ≥ 1 and M(f) ≤ ‖f‖₂ ≤ ∏‖pᵢ‖₁, so −log₂ sep < (m+2)/2·log₂ m + (m−1)·log₂ ∏‖pᵢ‖₁. `_sep_bits` uses (d+1)·Σ bitlen‖pᵢ‖₁ + (d+2)·bitlen(d) + 256 ≥ that, and the square-free part has degree ≤ d and Mahler measure ≤ M(f): the cap is conservative. The docstring's statement matches the paper. |
| F4 | **Pass.** 0 rounding violations. | 3018 rationals (2^±1100, DBL_MAX ± ½ ulp, subnormals, 0, negatives): `f_down/f_up/sqrt_down/sqrt_up` exact. GM 8e310 → `[DBL_MAX, inf]`; Ms ≈ 1e320 → value DBL_MAX, upper inf; a gain crossover near 1e600 rad/s → bracket `[DBL_MAX, inf]`. Nits N2, N3. |
| F5 | **Pass.** | 130 loops whose balancing is inexact (`balance_uf`, own check) and 200 `balance_edge` loops (entries near 2^±1022, subnormals): exact TF equal to the oracle's in every case; 0 spurious, 0 missed crossings. Exact balancing was applied in 544 state-space loops of the main fuzz, with 0 TF mismatches. |
| F6 | **Pass.** | 1340 loops (569 continuous, 771 discrete, n ≤ 20, seeds 6 000 000+), 3732 crossings (1473 gain, 2259 phase): 0 TF mismatches, 0 missed or spurious crossings, 0 brackets without the oracle root, 0 GM/PM enclosures without the oracle value, 0 degeneracy-flag or stability mismatches. 3 loops (balance_edge) fell back on a peak, flagged: R5-D3. Spot rerun: 220 loops, 0 issues. |
| F7 | **Pass on the 12-loop set; fail on "none of my constructions > 60 s" (R5-D5).** | 12-loop total 0.095–0.115 s against 0.143–0.197 s for `5583c1c` (ratio of minima 0.66), at host load 62–78. The dense ±600 case uses 8.1 s CPU and 130 MB (§17.3: 8.0 s, 147 MB). At this load the wall-time budget trips first (57 s wall, flagged fallback). Two constructions run for > 400 s: R5-D5. |
| F8 | **Pass, with a test-gap nit.** | AST identical apart from the five removed xfail decorators. 11 mutants: 9 killed, 1 equivalent (M4), 1 (M7) survives the implementer's tests and is killed by mine (§18.6, N5, N6). |
| F9 | **Pass on substance; 3 low-severity wording nits (N4).** | `licenses/policy.toml` keeps `accepted = true` for pip installation and states redistribution is needs-review; the evidence file agrees. |
| F10 | **Pass.** | `bash scripts/check.sh` exit 0 on `2b4149e` (§18.8). |

Families (F6): tustin_pid 320, cont_pid 120, modal 120, companion_tf 100, boundary_poles 100
(s = 0, z = ±1), d_near_one 80 (\|D\| → 1), near_cancel 80, clustered 80, spread 80 (2^±60),
high_order 60 (n = 15–20), balance_edge 200.

F3(b), adversarial constructions at n ≤ 20 (`/usr/bin/time -l`, host load 70–110 on 18 cores):

| Construction | Result | Wall / CPU / RSS |
|---|---|---|
| n = 6, entries 2.6e188 and 7.5e-189 (balance_uf 6400119), forced budget | exact path instant without forcing; after the fallback **`crossovers`/`loop_margins` raise `RuntimeError`** (scipy brentq) | R5-D6 |
| dense, entries 2^±600 / ±700 / ±740 | budget → flagged float (`exact_budget`, `float_failed`); no raise | 57–59 s / 7.8–8.1 s / 130–139 MB |
| dense + hidden uncontrollable block, 2^±700 | as above | 51 s / 11 s / 137 MB |
| dense + hidden block, 2^±300 | **killed at 400 s**; forced budget: `crossovers` 442 s + `loop_margins` 366 s, flagged; total 811 s wall, 421 s CPU, 144 MB | R5-D5 |
| subnormal-to-2^1000 entries | **killed at 400 s** (158 s CPU) | R5-D5 |
| huge-coefficient stable closed loop (Routh) | flagged float | 43 s / 37 s / 144 MB |
| closed-loop poles within 1e-10 of z = ±1, forced fallback | `loop_margins` flags `peak_failed`; **`disk_margin` raises** | R5-D4 |
| `D = −1` closed loop | `closed_loop_ill_posed`, no raise | 5 s / 0.7 s |
| `1e300/(1e-300 s + 1)` | **raises** `ValueError` | R5-D1 |
| forced time budget / size guard | flagged | (a) |

The wall-time budget makes the results depend on the host load (documented in §17.3): at load
≈ 70–110 the dense ±600 case falls back after 20 s wall, with 8 s CPU. The 8.0 s / 147 MB of
§17.3 is reproduced in CPU time and memory, not in wall time.

### 18.4 Defects
| ID | Severity | New or pre-existing | Location | Defect | Reproducer (strict xfail) |
|---|---|---|---|---|---|
| R5-D5 | **medium** | new in `0d762a8` | `frequency._float_crossings` → `evaluate_with_error` → `_exact_errors` | The fallback after an exhausted budget evaluates the error of every grid point (> 20 000) *exactly*, with no budget. The "cheap flagged float path" then runs for minutes: 442 s for `crossovers` and 366 s for `loop_margins` on one n = 20 loop (421 s CPU in total). So the runtime is not bounded by the 20 s budget plus a float path, as §17.3 and the round-5 budget amendment state. | `test_r5_d5_fallback_after_budget_is_bounded` (`_dense_spread(300)`, forced budget, 30 s alarm) |
| R5-D6 | **medium** | the catch list is new in `0d762a8`; the brentq cap is pre-existing | `frequency._brent` (`brentq(maxiter=200)`), `frequency.crossings` | The fallback catches `ValueError`, `LinAlgError`, `OverflowError` and `FloatingPointError`, but not scipy's `RuntimeError('Failed to converge after 200 iterations')`. A valid n = 6 loop that the exact path handles instantly raises out of `crossovers` and `loop_margins` once the budget trips. Under load that happens to any loop whose exact computation exceeds 20 s wall, and the float path is the default above 20 states. | `test_r5_d6_float_fallback_root_finder_failure_is_flagged` |
| R5-D4 | **medium** | pre-existing guard gap, reachable through the new fallback | `lti.disk_margin` | No guard around the float peak search: with the exact path fallen back (budget) and closed-loop poles within 1e-8 of z = 1 and z = −1, `ValueError('no Cayley centre')` escapes, while `loop_margins` flags the same loop `peak_failed`. | `test_r5_d4_disk_margin_never_raises_after_fallback` |
| R5-D2 | low | the fallback part is new | `lti.peak_gain` | Returns a bare `(value, omega)`. After a budget fallback, or above 20 states, the value is an unproven float, with no flag or warning, and the docstring says "for at most 20 states a proven lower bound". | `test_r5_d2_peak_gain_fallback_is_signalled` |
| R5-D3 | low | new (in the round-5 peak search) | `exact.exact_peak` / `_between` | On a level set spanning many binades (x ∈ [10^−0.3, 10^606], `balance_edge` entries 1.15e307 and 8.9e-308) arithmetic midpoints halve only the upper end; the 200-iteration cap is hit, and the flagged float fallback reports Mt = 1.4e-140 against the true 0.00358. Flagged, so not silent, but the value is useless. 3 of 1340 fuzz loops. | `test_r5_d3_exact_peak_converges_on_wide_level_sets` |
| R5-D1 | low | pre-existing | `frequency.realisation` | A TF with finite coefficients whose float realisation overflows (`ct.ss` makes the denominator monic: `1e300/(1e-300 s + 1)`) raises `ValueError('system matrices must be finite')`, although the exact path needs only the coefficients. | `test_r5_d1_tf_with_overflowing_realisation_does_not_raise` |

Nits (no test):
- N1. SOURCES.md, [MAHLER1964]: "paper not re-read". I have now read Theorem 2 in the paper (§18.3 F3c); the statement in `_sep_bits` matches.
- N2. Above DBL_MAX, `omega_gc` is reported as DBL_MAX (bracket `[DBL_MAX, inf]`), while docs/modules/control.md says such values are reported as `inf`.
- N3. A GM above DBL_MAX is reported as `inf`, the same value as "no phase crossing"; only `gain_margin_bounds` tells them apart.
- N4. Licence wording: THIRD_PARTY_NOTICES.md:581 says matplotlib is "accepted" without the pip-only scope; `license_audit.py --strict` does not block a bundled matplotlib; licenses/data-and-models.md:39 still describes the pre-amendment state.
- N5. The implementer's own new tests (`test_control_exact_r4.py`) do not kill the directed-rounding mutants M2 and M3. The un-xfailed round-4 verifier tests do (§18.6).
- N6. `test_monte_carlo_keeps_every_sample_flag` does not detect `monte_carlo` dropping `unverified` flags (mutant M7). My R4-D2 test does.

### 18.5 Performance
Interleaved per the timing-under-load method. Each process takes the min of 9 per loop,
with `_SS_CACHE`/`_TF_CACHE` cleared before every call. 4 rounds alternate the order of the
versions. The trees are copies of `159ee4c` and `5583c1c` (`cmp` against `git show`), loaded by
`PYTHONPATH`, and the loaded module path is checked in the output. Host load was 62–78 on 18
cores (other users' work), against 17–33 in §17.4.

| Case | this branch (`159ee4c`) | `5583c1c` |
|---|---|---|
| 12-loop set, total (4 rounds) | 0.115, 0.102, 0.104, 0.095 s | 0.178, 0.197, 0.149, 0.143 s |
| ratio of the minima | **0.66** | — |
| slowest of the 12 | 13.2–16.0 ms (heading_hold, altitude_hold:elevator) | 30.1–55.4 ms (altitude_hold:elevator) |
| largest per-loop ratio | 1.35× (`2e4/(s(s+1))`); then 1.19× (pitch_damper, ζ = 1e-3 resonance) | — |

The set is the 10 actuator loops of the 7 autopilot workflows, plus `2e4/(s(s+1))` and the
ζ = 1e-3 resonance (docs/modules/control.md, Cost). The totals are 1.1–1.3× the implementer's
0.083–0.088 s, consistent with roughly twice the host load. The ratio of 0.66 agrees with §17.4
(0.083/0.13 ≈ 0.65).

Worst cases (`/usr/bin/time -l`; table in §18.3, F3(b)):
- dense n = 20, ±600: 8.1 s CPU, 130 MB. That reproduces §17.3 (8.0 s, 147 MB) in CPU time
  and memory. At load 70–110 the wall clock reaches the 20 s budget first: the result is the
  flagged float fallback, after 57 s wall in total. The exact-or-fallback outcome therefore
  depends on the host load, as §17.3 states.
- The forced fallback on the hidden-block ±300 loop took 811 s wall, 421 s CPU and 144 MB for
  `crossovers` plus `loop_margins` (R5-D5). Memory stayed ≤ 148 MB in every construction.

### 18.6 Test integrity
- **AST.** Between `5583c1c` and `159ee4c`, the only changed verifier file is
  `tests/verify_control_r4_margins.py`. Its module AST with all decorators stripped is
  identical; the diff removes exactly the five strict-xfail decorators of R4-D1…D5 (28 lines).
  `control_verify_oracle.py` and every other `verify_control_*` file are unchanged. The 80 tests
  of `test_control_exact_r4.py`, `verify_control_r4_margins.py` and
  `test_control_exact_margins.py` pass unmutated.
- **Mutation check** (11 mutants of the round-5 fixes; each run against those three files, then
  the source was restored and `git status` checked clean):

| Mutant | Result | Killed by |
|---|---|---|
| M1 peak seeds removed (R4-D1) | killed | `test_proven_peak_upper_bounds_dominate_exact_samples[tustin_pid-7]` |
| M2 `f_down` not directed | killed | `verify_control_r4_margins::test_e2_…` (not by `test_control_exact_r4.py`); also my `test_module_matches_oracle` |
| M3 `f_down` returns inf above DBL_MAX | killed | `verify_control_r4_margins::test_r4_d4_overflow_in_directed_rounding` (not by `test_control_exact_r4.py`); also my `test_r4_d4_directed_rounding_property` |
| M4 `sqrt_down` first correction loop removed | survived: **equivalent** | `x = f_down(lo)` with `lo ≤ √q` already gives `x² ≤ q`, so the loop never runs (pre-existing defensive code) |
| M5 balancing always applied (R4-D5) | killed | `test_balancing_is_skipped_when_it_would_underflow` |
| M6 `DiskMargin` flags dropped (R4-D2) | killed | `test_disk_margin_flags` |
| M7 `monte_carlo` drops `unverified` flags (R4-D2) | **survived** the implementer's tests | killed only by my `test_r4_d2_order_above_20_flags_reach_analyse_and_monte_carlo`. `test_monte_carlo_keeps_every_sample_flag` checks a trim-limit flag only (N6) |
| M8 crossings budget re-raised (R4-D3) | killed | `test_size_guard_falls_back_to_flagged_float_path` |
| M9 peak fallback reason dropped | killed | `test_size_guard_falls_back_to_flagged_float_path` |
| M10 upper bound taken from `best`, not the level | killed | `test_proven_peak_upper_bounds_dominate_exact_samples[tustin_pid-7]` |
| M11 failed float fallback raises | killed | `test_failed_float_fallback_is_flagged_not_raised` |

  Every non-equivalent mutant is killed by the suite as it will be merged (with this branch's
  tests). The implementer's own file alone misses M2, M3 and M7 (N5, N6).
- **My strict xfails** fail for their stated reasons under `--runxfail` (R5-D1: `ValueError
  system matrices must be finite`; R5-D2: no warning or flag; R5-D3: the peak fallback flag is
  present; R5-D4: `ValueError … no Cayley centre`; R5-D5: still running after 30 s; R5-D6:
  `RuntimeError` from brentq, pinned with `raises=RuntimeError`).

### 18.7 Status and merge recommendation
Round-4 defects:

| ID | Verdict |
|---|---|
| R4-D1 | **fixed**: 0 violations, 0 loose bounds, on 674 stable loops × 3 peaks, including 181 Tustin-PID and 79 continuous PID loops |
| R4-D2 | **fixed** for `disk_margin`, `loop_margins`, `analyse` and `monte_carlo`. `peak_gain` is still unmarked (R5-D2) |
| R4-D3 | **partly fixed**. The caps no longer raise, and forced budgets are flagged in 119/120 loops. But the fallback is unbounded (R5-D5), it can raise (R5-D6: `crossovers`/`loop_margins`; R5-D4: `disk_margin`), and a TF can raise before the exact path is entered (R5-D1) |
| R4-D4 | **fixed**: 0 rounding violations; values above DBL_MAX are bracketed `[DBL_MAX, inf]` |
| R4-D5 | **fixed**: balancing is applied only when exact; the TF equals the oracle's in every fuzz loop (544 state-space loops balanced exactly, 330 with inexact or edge balancing) |

Per component:
- **Crossovers, GM, PM** (`crossovers`, `loop_margins`, n ≤ 20): **numerically verified**. 0 errors on 1340 + 220
  independent loops (3732 crossings). Results above DBL_MAX are bracketed. Open: R5-D6 (medium; a raise after a fallback), R5-D5
  (medium; an unbounded fallback), R5-D1 (low).
- **Ms, Mt** (`ms`, `ms_upper`, `mt`, `mt_upper`): **numerically verified on the exact path** (R4-D1
  fixed; tight to 3e-10). Conditions: R5-D3 (a flagged but useless fallback value on 3/1340
  extreme-scaling loops) and R5-D2 (`peak_gain` unmarked) are tracked.
- **Disk margin** (`disk_margin`, `loop_margins(...).disk`): **numerically verified on the exact path**
  (α bounds enclosed and tight on every stable loop), with flags above order 20. Open: R5-D4
  (medium; raises after a fallback with closed-loop poles near z = ±1).
- **LQR/LQI, system identification**: unchanged since round 4 (`git diff 5583c1c 159ee4c`
  touches only `exact.py`, `frequency.py`, `lti.py` margins and peaks, and `robustness.py`).
  Status carries over: numerically verified.

**Merge recommendation: one short fix round before merge.**
- R5-D5 (medium, introduced by `0d762a8`) breaks the bound that the round-5 budget amendment states
  ("bounded by 20 s plus the float fallback"). The fix: give `_exact_errors` the same budget,
  or fall back to the float error estimate when the exact path has already run out.
- R5-D6 (medium) needs `RuntimeError` in the fallback's catch list (or a `brentq` wrapper that
  returns the bracket when it does not converge).
- R5-D4 (medium) needs the same `try/except` in `disk_margin` that `loop_margins` already has.
- R5-D1…D3 (low) may merge as tracked strict xfails.
- If the maintainer accepts R5-D4/D5/D6 as tracked strict xfails instead, #22 can merge now: no result
  is silently wrong. Every wrong or unproven value found is flagged, raises, or (R5-D2) comes
  from a function whose result is not part of `Margins`.

### 18.8 Gate
`bash scripts/check.sh` (full) on `2b4149e` (the test tree of this branch; this section changes
only report text): **exit 0**, 7 min 20 s. Every stage passed: cargo fmt, clippy and test; uv sync;
ruff; pytest; cargo deny; Python licences; notices; pip-audit.
- pytest: **584 passed, 6 xfailed** (R5-D1…D6, all strict), 0 failed.
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`.
- Notices: up to date (60 crates, 28 Python packages). pip-audit: no known vulnerabilities.

An earlier full run on `678bc61` (before R5-D6 was added) also exited 0: 584 passed, 5 xfailed.
The forced-budget sweep, the 12-loop timing and the mutation runs ran on the same host
concurrently with other users' work (load 60–110). No source file was left modified: `git
status` was clean after each mutation run.

## 19. Implementer resolution of round 5 (2026-12-10, branch `feat/control`)

`origin/verify/control-r5` (`90908db`) was merged first (fast-forward). The verifier's test
bodies are unchanged; the six strict-xfail decorators of R5-D1…D6 were removed because each
test now passes (an XPASS each, checked with `--runxfail` before removal). My own tests are in
`tests/test_control_exact_r5.py` (13 tests; implementer tests, not independent evidence).

### 19.1 Defects

| ID | Fix | Proof |
|---|---|---|
| R5-D5 (medium) | **One budget per public call**: `loop_margins`, `crossovers`, `disk_margin`, `peak_gain` and `frequency.crossings` / `hinf_norm` / `closed_loop_stability` enter `exact.budget()`; nested calls share the outer deadline. Budget checks were added to Berkowitz (`charpoly`), the gcd (`_gcd`, `_prem`) and Yun (`_sqf`), so forming the exact transfer function counts too; `realisation()` and the feedback transfer functions of `lti` record a budget stop instead of raising. **The fallback does no exact arithmetic**: the floating-point paths run inside `frequency.estimates_only()`, where `evaluate_with_error` returns the first-order estimate for every `n`. Closed-loop stability falls back to floating-point eigenvalues with the flag `unverified` (`kind = "stability"`). The float crossover search polishes at most `2n + 8` brackets per kind (a loop of order `n` has at most `n` crossings of each kind); the rest are flagged `crossing_unresolved`. | `test_r5_d5_fallback_after_budget_is_bounded` (0.15 s, was > 400 s); `test_one_shared_deadline_for_every_exact_step_of_a_call`, `test_budget_fallback_never_evaluates_exact_errors`, `test_stability_fallback_is_flagged`, `test_forced_fallback_on_a_hard_n20_loop_is_fast`; timing in §19.3 |
| R5-D6 (medium) | `frequency._brent` catches `RuntimeError`/`ValueError` from `brentq` and finishes with `_bisect_bits`: bisection between the bit patterns of the bracket ends (ordered like the values for non-negative floats), so at most 64 halvings, never a raise. The fallback's catch list is now `FLOAT_FAILURES = (ValueError, LinAlgError, ArithmeticError, RuntimeError)`, used by `crossings`, `loop_margins` and `disk_margin`. | `test_r5_d6_float_fallback_root_finder_failure_is_flagged`; `test_brent_falls_back_to_bit_bisection` (√2 to adjacent floats in ≤ 65 evaluations; 0…DBL_MAX; no sign change; NaN) |
| R5-D4 (medium) | `disk_margin` guards the peak search like `loop_margins`: a float failure gives `alpha = 0`, method `float` and the flag `peak_failed`. | `test_r5_d4_disk_margin_never_raises_after_fallback`; `test_disk_margin_peak_failure_is_a_flag` |
| R5-D2 (low) | `peak_gain` keeps its `(value, omega)` return (public API) and emits a `NumericalConditioningWarning` carrying the `unverified` message whenever the peak is not exact (budget fallback or more than 20 states). The docstring now says when the value is proven and points to `frequency.hinf_norm` for the bounds. | `test_r5_d2_peak_gain_fallback_is_signalled`; `test_peak_gain_warns_only_when_not_exact` (no warning on the exact path) |
| R5-D3 (low) | `exact._between` returns the geometric mean of the gap ends (`sqrt_bounds(a b)` lower bound, strictly inside the gap) while the gap spans more than a binade, else the arithmetic midpoint as before. Any interior point is a valid sample (`lev V − U < 0` there). | `test_r5_d3_exact_peak_converges_on_wide_level_sets` (exact, Mt enclosed, 0.75 s); `test_between_uses_geometric_midpoint_across_binades` |
| R5-D1 (low) | `realisation()` keeps a transfer function's exact `tf` when python-control's realisation is not finite; the floating-point realisation is then marked unusable (`Realisation.finite`), and only the floating-point path needs it: it raises `ValueError` internally, which becomes `crossing_unresolved` / `peak_failed` / `stability_unresolved` with `reason = "float_failed"`. `ct.ss`'s overflow `RuntimeWarning` is suppressed (the result is checked). | `test_r5_d1_tf_with_overflowing_realisation_does_not_raise`; `test_overflowing_realisation_keeps_exact_path_and_flags_fallback` |

### 19.2 Nits

| ID | Resolution |
|---|---|
| N1 | SOURCES.md [MAHLER1964]: states that Theorem 2 was read in the paper (round-5 verifier, §18.3 F3c), quotes it and how `_sep_bits` follows from it. |
| N2/N3 | Convention: a value above `DBL_MAX` is **reported as `DBL_MAX`** with bounds `(DBL_MAX, inf)`; `inf` is reserved for "does not exist". The exact GM enclosure and `loop_margins` clip a GM above `DBL_MAX` to `DBL_MAX` (`1e-310/(s+1)³`: `gain_margin = DBL_MAX`, 6165.5 dB, bounds `(DBL_MAX, inf)`); no phase crossing still gives `inf`. Docs (Range, Limitations) and the `Margins` docstring updated. Test: `test_gain_margin_above_dbl_max_is_dbl_max_not_inf`. |
| N4 | `Override.bundling` in `scripts/license_audit.py`; the matplotlib override has `bundling = "needs-review"` (component-catalogue review). It is accepted for pip installation, and `--strict` (release/bundle audits) fails on it; the reason line says so. THIRD_PARTY_NOTICES.md marks matplotlib as accepted for pip install only with bundling needs-review. licenses/data-and-models.md:39 now describes the finding (DejaVu not covered by the wheel's LICENSE; 41 AFM files "All Rights Reserved"). Test: `test_bundling_needs_review_blocks_only_strict_release_audits`. `license_audit.py --strict` now exits 1 with matplotlib listed; the gate's non-strict audit passes. |
| N5/N6 | `test_control_exact_r5.py` alone kills M2 (f_down round-to-nearest), M3 (f_down = inf above DBL_MAX) and M7 (monte_carlo drops `unverified`), plus reverts of the D3, D5 and D6 fixes: 6 / 6 killed (each mutant applied to the source, the file run, the source restored; `git status` checked). |

### 19.3 Measured bound on the total time (R5-D5)

Script: `validation/scripts/control_fallback_timing.py`, run under the host's shared CPU-job limit,
host load 13–16 on 18 cores, wall time with CPU time alongside (they agree within 1 %), caches
cleared before every call.

| Run | Cases | Largest `loop_margins` | Largest `disk_margin` |
|---|---|---|---|
| Fallback alone (`EXACT_TIME_BUDGET = 0`) | 197: round-5 families × 15 seeds, dense n = 20 with `2^±60…2^±300`, the R5-D3/D6 reproducers | **0.250 s** (high_order) | 0.024 s |
| Budget that expires mid-computation (`EXACT_TIME_BUDGET = 1` s) | 7 dense n = 20 (`2^±200…2^±1000`, with/without hidden block; exactly they need 1.3–14 s) | **1.172 s** | 1.051 s |
| Real 20 s budget | the same 7 | 14.05 s (exact, `2^±500`) | 2.35 s |
| Real 20 s budget, cases that really exhaust it (search over dense n = 20, `2^±600…2^±700`, seeds 1–3) | 6 run; 3 exhaust the budget | **20.199 s** (`2^±700` seed 3: fallback completed, flagged `exact_budget`); 20.011 s twice (`2^±600`/`2^±700` seed 1: fallback flagged `float_failed`) | — |

So a call whose exact work really runs out of its 20 s budget returned after at most 20.2 s
wall: overshoot + fallback ≤ 0.2 s. (`2^±600` seed 3 finished exactly in 19.2 s; seeds 2 in
4.5 and 6.1 s.) These four cases are now in the script's `--real` list.

The documented bound for loops of at most 20 states is **`EXACT_TIME_BUDGET` + 1 s per public
call** (docs/modules/control.md, "Budgets"): five times the largest overshoot + fallback
measured under load. The fallback's own cost does not depend on the exact data (a grid of
about `n_grid` points, at most `2n + 8` Brent polishings per crossing kind, at most 60 pencil
iterations per peak), and the overshoot is the time from the deadline to the next budget
check, which sits in every bisection, root-isolation, gcd, Routh and Berkowitz loop. It is a
measured bound, not a proven one: a single non-checking step (one exact polynomial evaluation
at a huge rational) could in principle exceed it; none did in these runs.

### 19.4 Exact-path budget amendment (round 6; replaces §17.5)
> Exact-margins budget amendment (round 6). The exact path has three guards: **one** wall-time budget of 20 s
> per public call, shared by all of its exact work (exact transfer function, crossings,
> closed-loop stability, peaks), a size guard of 60 000 bits on the boundary-polynomial
> coefficients, and bisection caps from Mahler's root-separation bound. Exhausting any of
> them falls back to the floating-point path, which uses the first-order error estimate only
> (no exact arithmetic) and is flagged `unverified` with `reason = "exact_budget"`. A call
> therefore takes at most the budget plus a measured 1 s for loops of at most 20 states. A
> failing fallback is flagged (`crossing_unresolved` / `peak_failed` / `stability_unresolved`
> with `reason = "float_failed"`); `loop_margins`, `crossovers` and `disk_margin` never raise
> on a valid loop, and `peak_gain` warns when its value is not proven. Values above `DBL_MAX`
> are reported as `DBL_MAX` with bounds `(DBL_MAX, inf)`. The exact transfer function is
> always formed from the data as handed in (from the coefficients for a transfer function,
> even when its float realisation overflows), and balancing is applied only when it is exact.
> Peaks start from exact positive samples, an upper bound is accepted only above a positive
> attained sample, and level sets that span many binades are split geometrically.

### 19.5 Status
- Crossovers, GM and PM for n ≤ 20; Ms, Mt and the disk margin: **implemented**; R5-D1…D6
  and N1–N6 fixed; round-6 verification requested.
- LQR/LQI, system identification and the executor: unchanged, numerically verified.

### 19.6 Gate
`bash scripts/check.sh` (full, under the host's shared CPU-job limit) on `bf7a8ad` (the code and test tree
of this round; the next commit adds only this section): **exit 0**. Every stage passed:
cargo fmt, clippy and test; uv sync; ruff; pytest; cargo deny; Python licences; notices;
pip-audit.
- pytest: **604 passed, 0 xfailed**, 0 failed (round 5: 584 passed + 6 strict xfails; this
  round adds 13 tests in `test_control_exact_r5.py` and 1 licence test).
- Python licence audit: 153 packages `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`;
  matplotlib carries the bundling reason line. Notices up to date (60 crates, 28 Python
  packages). pip-audit: no known vulnerabilities.

## 20. Round-6 re-check of the exact margin path (independent, 2026-12-10)
Reviewer: independent round-6 verifier. I am not the implementer. Branch `verify/control-r6`,
created from `feat/control` at `81f9ac4` (fix round 6: code `bf7a8ad`). I do not change the
implementation. The reference is the round-5 oracle `tests/control_r5_oracle.py` (standard
library only, does not import `aeroforge.control.exact`), which I extend where needed.

### 20.1 Expectations and pass rules (written and committed before any check was run)
| # | Expectation | Pass rule |
|---|---|---|
| G1 | **R5-D5, shared budget.** For loops of at most 20 states, every public call (`loop_margins`, `crossovers`, `disk_margin`, `peak_gain`, `frequency.crossings`, `hinf_norm`, `closed_loop_stability`/`closed_loop_stable`) returns within `EXACT_TIME_BUDGET + 1 s` wall time. Constructions: round 5's (dense hidden block `2^±300`; subnormal-to-`2^1000`; dense `±600`/`±700`/`±740`; huge-coefficient stable closed loop for Routh) and new ones aimed at single steps without a budget check: (a) the gcd of a transfer function given as coefficients with a large hidden common factor (`from_tf` → `_gcd`/`_prim`); (b) Berkowitz on extreme entries; (c) one Routh row with very large entries (row arithmetic and its content gcd); (d) Sturm/root isolation and refinement on clustered or nearly multiple roots; (e) root polishes (up to `2n + 8` per crossing kind) on loops with many noisy float brackets; (f) the level-set polynomial of `exact_peak`, which has no size guard. Measured with the real 20 s budget and with forced budgets (1, 2, 5 s), wall and CPU time, `/usr/bin/time -l` for memory. | 0 calls with `wall > budget + 1 s` that reproduce at host load < 20 (CPU time after the deadline > 1 s is decisive; pure load effects are reported, not counted). RSS ≤ 1 GB. Every call that falls back carries `unverified`/`exact_budget` (or a `float_failed` flag). Any reproducible overshoot > 1 s is a defect with a strict-xfail reproducer. |
| G2 | **R5-D6, `_bisect_bits`.** For `0 ≤ a < b < inf` (including 0, subnormals, `DBL_MAX`, brackets spanning many binades) and `f` with one sign change at a known float `r`, the result `x` is in `[a, b]`, `f(x)` has the sign of `f(a)` and the next float above `x` has the other sign (adjacent floats), with ≤ 65 evaluations. Inputs outside the documented domain (negative `a`, `-0.0`, `a > b`, `b = inf`, NaN ends, `f` returning NaN, no sign change) never raise and never return a value outside `[min(a, b), max(a, b)]` or a NaN. `_brent` never raises for any of them. | 0 violations on ≥ 5000 random brackets plus the listed edge cases. A NaN or out-of-bracket result for an input the callers can produce is a defect; for an input they cannot produce, a nit. |
| G3 | **R5-D4, D2, D3, D1.** (a) `disk_margin` never raises on ≥ 120 loops (all 12 round-5 families) under forced budgets, nor on round 5's near-`z = ±1` closed-loop poles; a failed float peak search gives `peak_failed`. (b) `peak_gain` warns if and only if its value is not exact (`hinf_norm(...).exact` false): no warning on ≥ 100 exact loops, a warning on every forced fallback and above 20 states; on the exact path its value is a proven lower bound of the oracle's supremum. (c) Round 5's wide level sets (`balance_edge` loops whose peaks fell back) and new ones (2-state loops with entries up to `2^±1000`) converge exactly, with Ms/Mt enclosed by the oracle at 3e-10. (d) Overflowing realisations (`1e300/(1e-300 s + 1)` and continuous/discrete variants up to order 4) keep the exact path and match the oracle; under a forced budget they return `float_failed` flags without raising. | 0 raises; warning iff not exact; 0 enclosure violations; exact path kept on every overflowing realisation. |
| G4 | **N1–N6.** (a) The `DBL_MAX` convention: `inf` only for "does not exist"; a value above `DBL_MAX` is reported as `DBL_MAX` with bounds `(DBL_MAX, inf)` for GM, `omega_gc`/`omega_pc`, Ms/Mt. Docs, docstrings and the report agree. (b) `bundling = "needs-review"`: `license_audit.py --strict` fails on matplotlib, the non-strict audit (pip installation) passes. (c) Mutants M2, M3 and M7 (as described in §18.6) are killed by `tests/test_control_exact_r5.py` alone. | Every case follows the convention; no contradictory doc statement (a contradiction is a nit); strict exit ≠ 0 with matplotlib named, non-strict exit 0; 3/3 mutants killed. |
| G5 | **Exception leaks under forced stops.** On ≥ 120 loops (10 from each of the 12 round-5 families, seeds 7 100 000+) every public function of G1 plus `frequency.realisation`, run (i) with the budget forced to 0 s, (ii) with the size guard at 8 bits, and (iii) with a stop injected at the k-th budget check (and every later one, as a real deadline does) for k sampled over the whole range of checks of that call. | 0 exceptions other than the documented ones (`ValueError` from `peak_gain`/`hinf_norm` for a pole on the boundary); every result that is not exact is flagged; every result still marked exact is identical to the unforced result. |
| G6 | **Regression.** (a) ≥ 400 loops of the round-5 fuzz (`compare`), seeds 7 000 000+: 0 mismatches against the oracle. (b) 12-loop cost set, interleaved, min of 9 per process, ≥ 4 rounds: this branch against `159ee4c` (round-5 code) and `5583c1c`. (c) All earlier verifier suites (`verify_control_*`, the oracle self-tests) pass unchanged: since `90908db`, `tests/verify_control_r5_margins.py` differs only in the six removed xfail decorators (AST of every test body identical), and no other verifier or oracle file changed. | (a) 0 issues apart from flagged fallbacks, which are counted. (b) Ratio of minima this branch / `159ee4c` ≤ 1.05 (noise allowance fixed now), hence at or below round 5's 0.66 against `5583c1c`. (c) All pass; AST-identical bodies. |
| G7 | **Gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit). | Exit 0. |

Not in scope: LQR/LQI, system identification and the executor (`git diff 90908db bf7a8ad`
touches only `exact.py`, `frequency.py` and `lti.py` margins, peaks and budgets); their status
carries over unless the diff shows otherwise.

### 20.2 Method and files
- `tests/verify_control_r6_margins.py` (gate, 33 tests plus 3 strict xfails). It covers:
  - `_bisect_bits` properties: 2000 brackets, plus the out-of-domain inputs;
  - forced stops on all 12 families: budget 0 s, size guard 8 bits, and a stop injected at the
    k-th budget check, for k ∈ {0, 1, T/3, 2T/3, T−1}, where T is the number of checks of the
    unforced call;
  - a deadline in the middle of the exact work;
  - the near-boundary disk margin, overflowing realisations, wide level sets, the `DBL_MAX`
    convention, and a 24-loop subset of the fuzz.

  It reuses `tests/control_r5_oracle.py` and `tests/control_r5_families.py` unchanged.
- **Tick injection.** A stop at the k-th call of `_tick()` and at every later one, as a real
  deadline does. This exercises every budget check on the path, not only the first. T is up to
  1773 checks per call.
- **Tick-gap timing.** The CPU time between consecutive budget checks bounds the overshoot past
  a deadline. I recorded it for every construction, with the budget set to 1e9 s so that no check
  stops the work.
- **New construction `true_hidden(seed, k)`.**
  - Setup: n = 20, entries N(0,1)·2^U[−1074, 1023], with `A[n−k:, :n−k] = 0` and `B[n−k:] = 0`.
    The last k states are then truly uncontrollable, so N and D share a degree-k factor that
    `_gcd` must find.
  - Correction to round 5: the round-5 "hidden block" (`A[:10, 10:] = 0`, `B[10:] = 0`) is not
    uncontrollable, because A21 ≠ 0. It never exercised a non-trivial gcd.
- Scratch drivers (not committed): the 455-loop fuzz, the leak sweep, the `_bisect_bits` sweep,
  the G3 drivers, the tick-gap and real-budget timing, the mutant script and the interleaved
  benchmark. They are in the session scratchpad.
- **Resources.** Every CPU-heavy job ran under the host's shared CPU-job limit, with at most 6 at
  once. Host load was 6.5–13 during the timing runs, against 60–110 in round 5. Wall time ≈ CPU
  time in every timing below.

### 20.3 Results against the expectations
| # | Result | Evidence |
|---|---|---|
| G1 | **Fail (R6-D3).** R5-D5 is fixed for every round-5 construction; the overshoot rule fails on a new construction. | **Real 20 s budget and forced 1/2/5 s budgets, 91 runs** on the round-5 constructions, `routh_big`/`routh_mid` and `hidden500`. The worst overshoot is 0.19 s, every fallback is flagged, and RSS ≤ 160 MB. The round-5 R5-D5 reproducer (hidden block ±300) is now exact in 3.8 s, against 811 s in round 5. `subnormal1000` falls back through the size guard in 2.7 s, against being killed at 400 s. **Tick gaps are ≤ 0.52 s everywhere except the gcd:** charpoly ≤ 0.39 s, a Routh row ≤ 0.15 s, `_pm_enclosure` 0.46 s. On `true_hidden` (k = 1–7) a single `_gcd` → `_prim` step runs 1.6–2.7 s CPU with no check: `_prim` takes 2.1 s on coefficients of 1.16 M bits. **The real 20 s budget on `th:1023:−1074:{1…6}:{1,2,3}` (18 runs, load 7.5–12.6):** 9 runs end above 21 s, the worst at 22.66 s wall and 22.61 s CPU (seed 5, k = 1). All 18 are flagged `exact_budget`. |
| G2 | **Pass.** | 5997 random brackets (0, subnormals, `DBL_MAX`, many binades): 0 violations, adjacent floats every time, ≤ 64 evaluations. Out of domain: `a > b`, `b = inf` and negative `a` stay in the bracket and never raise. Two nits (N8), unreachable from the callers because grid points are finite and > 0: `a = −0.0` makes it evaluate `f` at negative or NaN points, though the result is right, and `a = NaN` returns NaN. An exception raised by `f` itself propagates, and the callers catch it. |
| G3 | **Pass on (a)–(c); (d) fails on two findings (R6-D1, R6-D2).** | **(a)** 30 near-boundary `disk_margin` runs: z = ±1, \|z\| = 1, s = 0 / ±j, δ from 1e-6 to 1e-14, budget 20 s and 0 s. 0 raises; `peak_failed` in 6 of the 15 forced runs, exactly those where the float search fails; every exact α is enclosed by the oracle. Under forced stops (G5) it never raises either. **(b)** 147 `peak_gain` loops (12 families × 12 seeds 7 200 000+, plus n = 21/22/24). Unforced: 119 exact with no warning; 3 warned and not exact (n > 20); 25 raise the documented boundary-pole `ValueError`. Forced: 111 warned, 36 `ValueError`. Warning ⇔ not exact in every case; exact values are lower bounds enclosed by the oracle. **(c)** 300 wide-level-set loops (`balance_edge` 6 110 000–6 110 199, plus 100 two-state loops with entries up to 2^±1000), 72 closed-loop stable: all exact, enclosed by the oracle at 3e-10. **(d)** 10 overflowing realisations (continuous and discrete, orders 1–4): exact, matching the oracle. Under a forced budget `loop_margins`/`crossovers`/`disk_margin` do not raise and carry `float_failed` flags. **But:** the subnormal-leading variants `1e300/(5e-324 s² + 1e300 s + 1)` (and its s³ form) stay on the exact path and report a wrong ω_gc, unflagged: **R6-D1**. A forced `peak_gain` on `2/(1e-300 s + 1)` raises `ZeroDivisionError`: **R6-D2**. |
| G4 | **Pass, with nits N7 and N11.** | (a) GM 8e310 → `DBL_MAX`, bounds `(DBL_MAX, inf)`. ω_gc ~1e600 and ω_pc ~4.5e311 → `DBL_MAX`, `(DBL_MAX, inf)`. Ms = Mt = `DBL_MAX` with upper `inf`. `peak_gain` of 2^1060 → `DBL_MAX`. Nit N7: docs/modules/control.md:136 and §19.2 give `gain_margin_db` = 6165.5; the value is 20·log10(`DBL_MAX`) = 6165.09. Nit N11: Ms = `inf` for an unstable closed loop, while the convention text reserves `inf` for "does not exist". (b) `license_audit.py --strict` exits 1 naming matplotlib ("bundling = needs-review"); the non-strict audit exits 0. THIRD_PARTY_NOTICES.md and licenses/data-and-models.md:39 agree. (c) M2, M3 and M7 are each killed by `tests/test_control_exact_r5.py` alone: M2 by 2 tests, M3 by 3, M7 by 1. They ran in isolated `git archive` copies; the unmutated base passed (13 tests). |
| G5 | **Pass.** | 120 loops (10 per family, seeds 7 100 000 + 1000·f + k) × 8 functions: **9683 forced calls** (960 at budget 0, 960 at size guard 8 bits, 7763 tick-injected). `loop_margins`, `crossovers`, `disk_margin`, `crossings`, `closed_loop_stability` and `realisation` raised 0 exceptions. 0 unflagged fallbacks. 0 results marked exact that differ from the unforced result. `peak_gain` and `hinf_norm` raised in 283 forced calls each, all `ValueError`/`LinAlgError`, the documented types. 91 of those carry the misleading message "pole on the stability boundary" (N9). |
| G6 | **Pass.** | (a) 455 loops (209 continuous, 246 discrete, seeds 7 000 000 + 10 000·f + k): **0 issues**. 513 gain and 765 phase crossings; 227 stable loops with peaks checked; the slowest loop took 1.51 s. (b) Ratio of the minima `bf7a8ad`/`159ee4c` = **1.016** (rule ≤ 1.05); `bf7a8ad`/`5583c1c` = **0.639** (round 5: 0.66). (c) `verify_control_r5_margins.py` is AST-identical apart from the 6 removed decorators; no other verifier or oracle file changed; every earlier suite passes in the gate. |
| G7 | **Pass.** | `check.sh` exit 0 (§20.8). |

### 20.4 Defects
| ID | Severity | New or pre-existing | Location | Defect | Reproducer (strict xfail) |
|---|---|---|---|---|---|
| R6-D1 | **medium** | pre-existing since `33bdead` (round 4) | `exact.Root.refine` | Refinement stops silently after 4000 bisections. A root bracket from the Cauchy bound can span ~4140 binades when the coefficient spread reaches ~1e1200 in \|L\|², so the cap leaves the bracket loose. Example: `L = 1e300/(5e-324 s² + 1e300 s + 1)` reports ω_gc = 2.36e21 with bracket [0.5, 3.34e21] and delay margin 6.65e-22 s. The oracle gives ω_gc = 1 and delay margin π/2. The result is `method = "exact"`, unflagged, `status = ok`. The 1e-310 variant gives 1.34e8. Earlier rounds checked that the bracket contains the root, not its width. Only extreme coefficient spreads are affected; 0 of 455 + 1340 fuzz loops. | `test_r6_d1_exact_crossing_bracket_is_refined_or_flagged` |
| R6-D2 | low | reachable through the budget fallback | `frequency._float_hinf_norm` (through `lti.peak_gain`, `hinf_norm`) | `peak_gain(2/(1e-300 s + 1))` raises `ZeroDivisionError` after a budget fallback: it divides by √lev with lev = 0. The exact peak is 2. That exception type is undocumented and is not in `FLOAT_FAILURES`. | `test_r6_d2_peak_gain_fallback_raises_only_documented_errors` (`raises=ZeroDivisionError`) |
| R6-D3 | low | the gap predates round 6; the documented bound is new | `exact._gcd` → `_prim` (and `_prem`) | No budget check inside one pseudo-remainder or content step. With a truly hidden degree-k factor and entries 2^−1074…2^1023, one step runs up to 2.7 s CPU. Overshoot under the real 20 s budget: up to 2.66 s (22.66 s wall, 22.61 s CPU, load 7.5), against the "budget + 1 s for n ≤ 20" bound of §19.3 and §19.4. The results stay correct and flagged. | `test_r6_d3_no_single_exact_step_exceeds_one_second` (CPU between two checks ≤ 1 s while `from_ss` forms the TF of `true_hidden(2, 4)`; it stops at the first gap above 1 s, 1.04 s here) |

Nits (no test):
- N7. docs/modules/control.md:136 and §19.2 give `gain_margin_db` = 6165.5 dB for a GM at `DBL_MAX`; it is 6165.09.
- N8. `_bisect_bits(−0.0, b)` evaluates `f` at negative or NaN points, and `_bisect_bits(NaN, b)` returns NaN. Neither input can reach it from the callers.
- N9. In 91 forced calls, `peak_gain`/`hinf_norm` raise `ValueError("pole on the stability boundary: peak gain is infinite")` for loops whose exact peak is finite. Example: tustin_pid 7 100 006, a pole 2.9e-8 from the boundary, exact peak 1.57e18. The docstring says the threshold is 1e-10. The exception type is documented; the message is wrong.
- N10. `analyse` and `monte_carlo` give every `loop_margins` call its own budget, so their bound is (number of calls) × (20 s + δ). §19.3 says "per public call". That is accurate but easily misread for these two.
- N11. Ms = `inf` for an unstable closed loop, while the convention text reserves `inf` for "does not exist". This is defensible (the peak is unbounded), but it should be stated.

### 20.5 Performance and worst-case timings
12-loop cost set, interleaved. Each process takes the min of 9 per loop, caches are cleared
before every call, 4 rounds alternate the order, and the trees are verified `git archive`
copies. Host load was 8.8–11.4.

| Version | Totals (4 rounds) | Ratio of minima |
|---|---|---|
| `bf7a8ad` (this round) | 0.0835, 0.0792, 0.0830, 0.0798 s | — |
| `159ee4c` (round 5) | 0.0819, 0.0779, 0.0834, 0.0842 s | `bf7a8ad`/`159ee4c` = 1.016 |
| `5583c1c` | 0.1258, 0.1269, 0.1249, 0.1239 s | `bf7a8ad`/`5583c1c` = **0.639** |

The largest per-loop ratio against `159ee4c` is 1.14 (yaw_damper). The slowest loop took 12.3 ms.

Worst cases (real 20 s budget unless stated; wall ≈ CPU):

| Construction | Result | Wall / CPU / RSS |
|---|---|---|
| dense ±600 / ±700 / ±740 (round 5) | exact | 8.7 / 12.3 / 13.3 s; ≤ 158 MB |
| hidden block ±300 (round-5 R5-D5 reproducer) | exact | 3.8 s (round 5: 811 s) |
| hidden block ±700 | flagged fallback | 20.03 s |
| subnormal-to-2^1000 | size guard → flagged fallback | 2.7 s (round 5: killed at 400 s) |
| Routh, big entries (seed 2) | flagged fallback | 20.19 s |
| forced budgets 1/2/5 s (7 constructions, 21 runs) | flagged fallback | overshoot ≤ 0.19 s |
| `true_hidden` 2^1023…2^−1074, k = 1–3, seeds 1–6 (18 runs) | flagged fallback | **9/18 > 21 s; worst 22.66 / 22.61 s**, 160 MB |
| forced fallback alone (33 constructions, 66 runs) | flagged | ≤ 0.33 s |
| forced fallback alone (G5, 120 loops) | flagged | `loop_margins` ≤ 0.21 s, `crossovers` ≤ 0.18 s, `disk_margin`/`peak_gain` ≤ 0.03 s |

### 20.6 Test integrity
- **AST.** Between `90908db` and `bf7a8ad`, `tests/verify_control_r5_margins.py` differs only by
  the six removed strict-xfail decorators: the module AST with decorators stripped is
  identical. No other `verify_control_*`, oracle or families file changed.
- **Mutants M2, M3, M7** (§18.6): each is killed by `tests/test_control_exact_r5.py` alone (N5
  and N6 resolved).
- **My strict xfails** fail for their stated reasons under `--runxfail`:
  - R6-D1: ω_gc = 2.36e21, not 1;
  - R6-D2: `ZeroDivisionError`;
  - R6-D3: 1.04 s of CPU between two budget checks.

### 20.7 Status and merge recommendation
Round-5 defects and nits:

| ID | Verdict |
|---|---|
| R5-D5 | **fixed for every round-5 construction**: one shared budget, overshoot ≤ 0.19 s, the round-5 reproducer is exact in 3.8 s. A residual overshoot of up to 2.66 s remains on a new construction (R6-D3, low) |
| R5-D6 | **fixed**: `_bisect_bits` gives adjacent floats on 5997 brackets; 0 raises from `crossovers`/`loop_margins` in 9683 forced calls |
| R5-D4 | **fixed**: `disk_margin` never raises (30 near-boundary runs plus G5); `peak_failed` when the search fails |
| R5-D2 | **fixed**: `peak_gain` warns if and only if the value is not exact (147 loops, 0 mismatches) |
| R5-D3 | **fixed**: 300 wide-level-set loops converge exactly (geometric midpoint) |
| R5-D1 | **fixed**: 10 overflowing realisations keep the exact path. Adjacent finding: R6-D1, on the subnormal-leading variant |
| N1–N6 | **resolved**. N2/N3 by the `DBL_MAX` convention (new nits N7, N11), N4 by the licence wording and `--strict`, N5/N6 by the new tests |

Per component:
- **Crossovers, GM, PM** (`crossovers`, `loop_margins`, n ≤ 20): **numerically verified** on
  455 + 24 new independent loops (1278 crossings), 0 errors.
  - Open: R6-D1 (medium). A silently wrong ω_gc and delay margin, but only when the coefficient
    spread exceeds about 1e600. No realistic loop and no fuzz loop reached it.
- **Ms, Mt, disk margin**: **numerically verified**, tight to 3e-10 and enclosed on every
  stable loop. No open defect.
- **`peak_gain` / `hinf_norm`**: **numerically verified on the exact path**; the warning
  contract holds. Open: R6-D2 (low; an undocumented exception after a fallback) and N9.
- **Budget (§19.4 amendment)**: the shared per-call budget works; every fallback is flagged
  and fast (≤ 0.33 s). The stated "budget + 1 s" bound is exceeded by up to 1.66 s on
  truly hidden factors with extreme entries (R6-D3).
- **LQR/LQI, system identification**: not touched by `90908db..bf7a8ad`; they remain numerically verified.

**Merge recommendation: #22 can merge now, with R6-D1, R6-D2 and R6-D3 tracked as strict xfails.**
- No defect gives a silently wrong value on realistic data.
- R6-D1 is silent, but needs a coefficient spread beyond any physical loop.
- R6-D2 raises; it does not mislead.
- R6-D3 costs at most 2.7 s more than documented, and the result stays correct and flagged.

If the maintainer prefers zero known silent errors before merge, one short fix round is enough:
- R6-D1: refine geometrically while the bracket spans more than a binade, or set a flag when
  the 4000-step cap is hit;
- R6-D2: add `ZeroDivisionError` to the guarded path, or guard lev = 0;
- R6-D3: add a `_tick()` inside `_prem`/`_prim`, or a size guard on the gcd, or amend the
  documented bound to "budget + 3 s".

### 20.8 Gate
`bash scripts/check.sh` (under the host's shared CPU-job limit) on `f7ff218` (the test tree of this
branch; the commit that adds §20.2–§20.8 changes only report text): **exit 0**. Every stage
passed: cargo fmt, clippy and test; uv sync; ruff; pytest; cargo deny; Python licences;
notices; pip-audit.
- pytest: **637 passed, 3 xfailed** (R6-D1…D3, all strict), 0 failed, 138 s.
- Python licence audit: `{accepted: 1, needs-review: 1, not-installed: 2, pass: 149}`.
- Notices are up to date (60 crates, 28 Python packages). The regenerated licence JSON has no diff.
- pip-audit: no known vulnerabilities.

## 21. Implementer resolution of round 6 (issue #48, branch `fix/numerics`; added by the implementer, not by a verifier)

The three strict xfails of §20 now pass unchanged (only their `xfail` markers were removed).
New tests: `tests/test_control_r6_followups.py` (24 tests; all but one fail on `4c52b6f`, the
exception being a gcd identity that both versions satisfy).

| ID | Status | Resolution | Evidence |
|---|---|---|---|
| R6-D1 | **fixed** | `isolate_positive` keeps splitting at powers of two down to single octaves also where only one root remains, so every isolating interval lies in some `[2^e, 2^(e+1)]`. `Root.refine` has a proven cap, `⌈log2(w/(rel·a))⌉ + 1` bisections (width `w`, left end `a > 0`; at most 66 for `rel = 2^-64` on an octave), and raises `ExactBudgetExceeded` if the bracket is still too wide there, instead of stopping silently after 4000. `_between` (level-set midpoints) had the same silent 4000-step cap; it now uses the root-separation count `2(width bits + _sep_bits + 8)` and raises at it. The callers turn the exception into the `unverified` / `exact_budget` flag like every other guard. | `test_r6_d1_…` passes (ω_gc = 1, delay margin π/2, exact). Forced caps of 0 bisections: `loop_margins` returns `status = unvalidated`, `method = float`, flag `unverified`/`exact_budget`. A root of `x − 3` isolated by hand on `(2^-5000, 2^5000)` refines to `2^-64` (needs ≈ 5064 bisections, beyond the old cap). |
| R6-D2 | **fixed** | Root cause: the float evaluation `C (jωI − A)^-1 B` used `np.linalg.solve`; the platform LAPACK's complex division forms `|z|²`, which overflows for `|z| > 2^511.5`, so for `A = −1e300` the solution was exactly 0 and `|G|` was 0 at every grid point. The level-set start `best` was then 0 and `D / lev` divided by 0. `frequency._csolve` now scales rows and columns by powers of two when a matrix has an entry with binary exponent beyond ±480 (bit-identical to `np.linalg.solve` otherwise), and `_float_hinf_norm` refuses `best = 0` explicitly: exact 0 when `G ≡ 0` (`D = 0` and `B = 0` or `C = 0`), else a documented `ValueError`. Docstrings of `hinf_norm` / `peak_gain` list every exception (only `ValueError`, `LinAlgError` ⊂ `ValueError`). | `test_r6_d2_…` passes; after a fallback `peak_gain(2/(1e-300 s + 1))` = 1.99999999999998 (unproven estimate, `NumericalConditioningWarning`). `_csolve`: bit equality with `np.linalg.solve` on 160 random in-range systems; relative error ≤ 1e-12 against the exact quotient for pencils at `2^±160 … 2^±1000`. |
| R6-D3 | **fixed** | `_gcd` uses a modular algorithm (`_modular_gcd`): gcd modulo primes below `2^62` (Miller–Rabin with the 12 prime bases up to 37, deterministic below 3.18e23), Chinese remaindering of the primes of minimal degree, and acceptance only if the primitive candidate has that degree and divides both inputs exactly, which proves it is the gcd (proof in the docstring; the coefficient bound only decides when to try). No integer is larger than the inputs or the scaled gcd, and every prime is followed by a budget check. | `test_r6_d3_…` passes. Forming the exact TF of four `_true_hidden` n = 20 loops (seeds 2, 3, 5, 7; hidden degree 2–6): 2.6–3.0 s CPU in total, worst gap between budget checks 0.29–0.34 s (host load 37–49), against 18.5 s in total and 2.0 s in one unchecked `math.gcd` for seed 2 with the primitive PRS on `4c52b6f` (§20 measured 2.1–2.7 s per step). Results unchanged (num 30 330 bits, den 28 790, hidden factor 3 839). The gcd equals the oracle's (`control_r4_oracle.pgcd`) on 60 random products with known common factors. |
| N7 | **fixed** | docs/modules/control.md: 20·log10(`DBL_MAX`) = 6165.09 dB. | `test_n7_…` |
| N8 | **fixed** | `_bisect_bits` treats `−0.0` as `+0.0` (its sign bit broke the ordering of bit patterns) and returns the other end when one end is NaN. | `test_n8_…`: no evaluation at a negative or NaN point. |
| N9 | **fixed** | The float path's boundary-pole refusal now says what it is: a floating-point tolerance test (relative 1e-10, cluster means), "the peak gain may be infinite, or finite but too large … to bound". | `test_n9_…` (tustin_pid 7 100 006). |
| N10 | **fixed** | `analysis.analyse` computes all of its channels' margins under one exact budget. `robustness.monte_carlo` keeps one budget per sample (documented, with the bound `n × (budget + 1 s)`), because a shared budget would make which samples are exact depend on earlier samples and the host load. | `test_n10_…`: one outermost budget for a two-channel `analyse`. |
| N11 | **documented** | `Margins.ms`/`mt` docstring and docs: `inf` for an unstable closed loop means "unbounded" (the H∞ norm of an unstable system), the one exception to "`inf` = does not exist". | `test_n11_…` |

## Issue #85 follow-ups (F1, F2; implementer, not a verifier)

| Item | Change | Test and measured result |
|---|---|---|
| F1: `_csolve` multiplied the right-hand side by the row scales (up to 2^1020), so a large `B` overflowed | On the scaled path, a right-hand-side column whose scaled entries `Dr R` are all normal and within `2^±480` is solved with the old formula, bit for bit. Any other column is formed in exponent arithmetic and solved in passes: each pass shifts by the least `2^-k` that brings the largest remaining entry within `2^±480` (`k = kmax ∓ 480`), solves for the entries that stay normal after the shift, and undoes the shift together with `Dc` (exact `ldexp`); the passes are summed (linearity). Fix round (review B1): the first version shifted the largest entry into [1/2, 1) whenever `Dr R` left `2^±480`, which flushed every entry more than about `2^1074` below it to 0, and assembled the result as `x + 1j·y`, which changed signed zeros; both are gone. | `tests/test_control_issue85_followups.py`: `M = [[t, t], [0, 1]]`, `t = 0.75·2^-599`, solution `(X, X)` with `X = 1.5·2^1023`, so `R_0·2^599` overflows. Before: NaN. After: exact to ≤ 4 ulp (pre-registered), single, batched and through `evaluate` (`G(0) = X/2`); on an in-range right-hand side the scaled path is bit-identical to the old formula. Fix round: `M = diag(1, 2^-600)`, `R = (2^1000, 2^-1074)` gives the exact `(2^1000, 2^-474)` (first version: second entry 0); `A = diag(-1, -2^600)`, `B = (2^1000, 2^-100)`, `C = (0, 1)`, `G = 2^-100/(jw + 2^600)` ≈ 1.90e-211 at `w = 0, 1, 1e3`, through `realisation` and `evaluate_with_error` (proven and `estimates_only`): within 4 ulp and inside the error bound (first version: `G = 0` with an estimate of 8.4e-226); 3000 seeded random scaled 4 × 4 systems with in-range right-hand sides (1794 on the scaled path, many signed zeros): bit-identical to the pre-F1 formula (first version: 2 of the 3000 differed; with row scales up to `2^±800` about 850 of 3000 did). Implementer cross-check, not in the suite: 277 random 3 × 3 systems with right-hand-side exponents spread over about ±1000 against an exact rational solve: componentwise ≤ 5.2e-16 (triangular), normwise ≤ 1.2e-14 (general), no false zeros. One triangular draw, whose solution in the scaled coordinates `Dc^-1 x` overflows, gives NaN, as on main and in the first version (a limit of fixed row and column scaling, not changed here). |
| F2: `_float_hinf_norm` raised `ValueError` for a `G` identically zero only through uncontrollable or unobservable modes | New `_identically_zero(r)`: `G ≡ 0` iff `D = 0` and every Markov parameter `C A^k B = 0`, `k < n` (Cayley–Hamilton). States off every path of `A`'s sparsity graph from `B` to `C` cannot contribute, so a decoupled realisation is proven zero without arithmetic; otherwise the Markov parameters of the remaining states are formed exactly in integers (binary64 values are dyadic) under the exact budget. Proven zero → peak 0; proven nonzero or undecided → the documented `ValueError`, whose message now says which. | n = 24 (float path): block-decoupled system (`B` drives block 1, `C` reads block 2) and a structurally connected exact cancellation (`y = x1 − x2`, identical drives): before `ValueError`, after `value = upper = 0` (exact, no tolerance). Nonzero Markov parameter at `k = 0` and `k = 1`, and `D ≠ 0`: `False`. |

## Issue #121: `_csolve` on extreme-range systems (implementer; criteria pre-registered)

Criteria committed before the fix was written or measured. The full statement is in the module docstring of `tests/test_frequency_extreme_range.py`.

| Item | Criterion (fixed in advance) |
|---|---|
| 1, accuracy (C1) | Against exact rational solves of 2400 seeded systems (`n` = 2–4, real and complex; matrix exponents in `[−1000, 1000]` or `[−480, 480]`, right-hand-side exponents in `[−1000, 1000]`). The error is measured in the units of the power-of-two equilibration `M2 = Dr M Dc` (row maxima, then column maxima in `[1/2, 1)`): `max_i max(0, |x̂_i − x_i|_box − 4·2^−1074)·2^ec_i / max_i |x_i|_box·2^ec_i ≤ 128·n·u·κ∞(M2)`, with `x̂` finite, for every system with `128·n·u·κ ≤ 1/4`; at least 1200 such systems. Why: a normwise bound with `κ(M)` cannot see the defect (on `bad_12_558`, `κ(M)` ≈ 2^514, so a returned 0 satisfies it; `κ(M2)` ≈ 4). The constant 128 covers a result accepted from the unscaled LU through a row-scaled residual test with threshold `η ≤ 32·n·u` (forward error ≤ about 110·n·u·κ). |
| 1, regression (C2) | `bad_12_558`: entry exponents `[[57, −343], [−60, −457]]`, `R = (1.03e−296, 0)`. C1 holds; `x_2` nonzero with relative error ≤ 2^−40, also through `evaluate`. |
| 3, NaN (C3) | `_csolve(diag(1, 2^−600), (2^1000, NaN))` has a NaN in `x_2` (main: `(2^1000, 0)`). |
| 4, wasted solves (C4) | A batch with two-pass, one-pass and in-range right-hand sides on `diag(2^600, 1)` factors 4 matrices (main: 7). Each result is bit-identical to the same system solved alone and to main. |
| bits (C5) | Bits equal to main (752b1ca) on (a) ordinary systems (Gaussian matrices with rows and columns scaled by up to 2^±2, `n` = 1–30, and pencils `jωI − A`) and (b) main's scaled path with out-of-range right-hand sides, without NaN. The existing PR #115 test `test_csolve_in_range_systems_bit_identical_to_pre_f1` includes unscaled-path pencils with row scales up to 2^±480. Main's bits are kept there exactly where main's result passes the residual test. If any of its draws fail that test, the test is restricted to the draws that pass, the number left out is recorded here, and C1 is asserted on those draws instead. |
| 2, `estimates_only` coverage | Measured after the fix, not asserted in advance. Two corpora of 2300 realisations each: `n` ∈ {2, 3}; entries of `A`, `B`, `C` with exponents in `[−400, 400]` and 20% zeros; points `jω` with `ω` ∈ {0, 1, 2^k}, `k` uniform in `[−400, 400]`. The design corpus uses seeds 121 700+ and the holdout 121 800+; the holdout is run once, at the end. A miss is `|G − G_exact| > err` under `estimates_only()`, decided in exact rational arithmetic (`exact_evaluate`). If the estimate is widened or flagged, the holdout must show ≤ 0.1% misses (≤ 2 of 2300) and no miss by more than a factor of 10. Otherwise the misses are documented precisely, and the estimate is still not called a bound. |

### Results (measured after the fix)

| Item | Result |
|---|---|
| Root cause (item 1) | Main's unscaled path (every matrix entry within 2^±480) ran a plain LU. In `bad_12_558` the forward substitution forms `−l21·y1` ≈ 2^−1100, which is 0 in binary64, and it is the only source of `x_2`. Every component of the computed `x` rests on intermediates that underflowed. Two related defects: the LU could lose a pivot to underflow and raise `LinAlgError` for a nonsingular matrix (33 corpus systems; main's `evaluate` then reports a pole), and partial pivoting on badly scaled rows is unstable in equilibrated units. The scaled path had one more: `(M Dr) Dc` let a column of `M Dr` underflow to 0 and raised `LinAlgError`. |
| Fix (item 1) | Each unscaled solution column is kept only if its backward error in equilibrated units is ≤ 32·n·u (`_unscaled_accepted`), evaluated after an exact common shift. Otherwise it is recomputed on the scaled path, and an unscaled LU that raises goes there too. The scaled path forms `M2` by one exact `ldexp` per entry when `(M Dr) Dc` would lose an entry or need a column exponent beyond 1020. Threshold choice (a design parameter, measured before the criterion was asserted): on about 148 000 ordinary systems (complex Gaussian with 20% zeros, rows and columns scaled by 2^±2, `n` = 1–60) no main result exceeded it. Main's worst was 2.8·n·u unscaled. With row and column scales of 2^±3, 18 of 60 000 small systems exceed it. |
| C1 | 2400 systems, 1920 asserted (`128·n·u·κ ≤ 1/4`): **0 failures**, worst err/τ = **0.13**. Main: 190 failures (167 on its unscaled path), 37 false-zero components, 33 `LinAlgError` on nonsingular matrices. Not asserted: 480 systems, of which 23 give a non-finite result and 1 a `LinAlgError` (solutions beyond the range of the scaled coordinates). |
| C1 limit (descriptive, not a criterion) | The criterion is normwise in equilibrated units, not componentwise. Among the 2352 corpus systems that are well conditioned componentwise (Skeel `cond(M, x)·u ≤ 1e−3`), the plain normwise error exceeds 10^12·n·u·cond in 40 (main 122), and 23 give a non-finite result (main 145). Example `chunk 4 #242`: `cond(M, x)` = 6, `x̂_1` = 3.4e306 against `x_1` ≈ 2.5e10, inside C1 because column 1 has weight 2^−856. Fixing this needs componentwise refinement in exponent arithmetic: a follow-up, not done here. |
| C2 | Pass: `x_2` relative error ≤ 2^−40 (direct and through `evaluate`). Main: `x_2 = 0`. |
| C3 | Pass: NaN in `x_2` (real or imaginary NaN). Main: `(2^1000, 0)`. |
| C4 | Pass: 4 factorisations (main 7). Each result is bit-identical to its single solve and to main. |
| C5 / bits | Pass. (a) 10 sizes × 2 × (4000 or 400) ordinary systems with 1–3 right-hand sides, plus 2001-point pencils: every bit equal to main. (b) 3000 scaled-path systems × 2 out-of-range columns: every bit equal to main. **Set on which bits are unchanged:** main's scaled path for every right-hand side without a NaN entry, unless `(M Dr) Dc` would lose an entry that matters or need a column exponent beyond 1020. Main's unscaled path wherever main's column passes the residual test (`η ≤ 32·n·u`, computed), or the right-hand-side column or the matrix is not finite. The PR #115 test: 125 columns of 58 of its 3000 draws fail the residual test, all on the unscaled path, with row-scale spreads of 130–809 binary orders. They are left out of its bit comparison as pre-registered, and C1 holds on the 95 with `τ ≤ 1/4` (worst err/τ 0.0016; main on them: worst ∞). |
| Item 2 (first version, superseded by the fix round below) | Design corpus (2300): main **133** misses (worst actual/estimate 2.3e14); with the solver fix alone 59; with the first residual term `4·|y|ᵀ|B − M x|` + `2^−1074`, 0. Holdout (2300, run once): main 123, then 0 of 2188 evaluated points (62 poles; 50 flagged `inf`, main 72); the registered acceptance (≤ 2 misses, none over 10×) was met. The review of PR #123 then found 8 misses in about 7100 fresh points: an adjoint component below the binary64 range hid a large residual (B1). The R3-D4 all-pass case went from 1.1e14 to 0.25. The overhead figures first given here (≤ 1.9%, about 1.25×) were wrong; the fix round below re-measures them. |
| Cost (`_csolve`) | Re-measured in the fix round below (interleaved, min of 9). |
| Item 5 | docs/modules/structures.md: only an item at exactly `y = 0` is halved; an item at `y = 1e−12` is carried whole and mirrored (the node tests `y_it == 0.0`). |

### PR #123 fix round (review B1): criteria pre-registered

These were committed before the change, in `tests/test_frequency_estimate_coverage.py`.

| Item | Criterion |
|---|---|
| E1, fresh corpus | 2400 seeded realisations (seeds 123 000+), 3 points each: `0`, `j·2^k` with `k` ∈ [−300, 300], and `e^{jθ}`; `n` = 2–5; entry exponents in ±1000 or ±700; 20% zeros. There must be no `estimates_only` miss at a point where `128·n·u·max(κ(M2), κ(M2ᵀ)) ≤ 1/4`, i.e. where both solves are well conditioned in equilibrated units. At least 6000 of the 7200 points must be evaluated. **Amendment, committed before the fix:** on 1e8c8ab only 4930 points were evaluated; 2140 were flagged `inf`, mostly because `|G|` overflows. The corpus is extended to 3600 realisations (12 chunks; the first 8 unchanged). The absolute requirement of 6000 evaluated points and the miss criterion are unchanged. |
| E2 | The reviewer's `n = 21` repro on the public path (`realisation(...).with_error(0)`): the estimate covers the error, or the value is flagged. |
| E3 | The reviewer's 3-state block under `estimates_only` at `p` = 0, j, 1000j: same criterion. |

### PR #123 fix round (review B1): results

| Item | Result |
|---|---|
| Cause of B1 | The first residual term used the computed adjoint. In the review's repro (`n = 21`, public path) `y*_2` ≈ 1e−456 came back 0 and hid `r_2` ≈ 2.6e252: `G = −1.40e−203` against an exact 3.6e−292, with estimate 4.2e−217. In the E1 corpus two more mechanisms appeared. (a) An adjoint wrong componentwise (`ŷ_2` = 2.4e84 against 1.6e104) on a system with `κ(M2)` = 3.5e6. (b) An exact solution component of about 5e−448 that rounds to 0 while `C_1` ≈ 2^463 amplifies it; its trace in the computed residual is lost to cancellation. |
| Change | The solve-error term is now `4·[max((|ŷ| + 2^−1074)ᵀ|r|, |C||d|) + 2^−1074·‖C‖₁]`, with `r = B − M x̂` formed by the exact row shifts and `d = M⁻¹r` from one more `_csolve` (used only for the estimate; `G` unchanged). Derivation: `C x̂ − C x* = −y*ᵀr = −C(M⁻¹r)` exactly. The first form covers adjoint errors up to `3|ŷ_i| + 4·2^−1074`, which includes the reviewer's term `2^−1074·Σ|r_i|`. The second is a refinement step whose error is second order in the solver's equilibrated accuracy. `2^−1074·‖C‖₁` covers solution components below the binary64 range. The correction's right-hand side is shifted only when it leaves `[2^−1000, 2^1000]`: a first version shifted it towards 1, which overflowed `d` and flagged one accurate value. Full derivation and limits: `frequency._solve_error`. |
| E1 (pre-registered) | 3600 realisations × 3 points: 7420 evaluated, 3190 flagged `inf`, 190 poles. **0 misses** (on 1e8c8ab: 8, of which 5 well conditioned). Power ≥ 6000: met. |
| E2, E3 | Pass: covered (on 1e8c8ab: miss by about 3e13). |
| Re-measured corpora | Design 2300: 0 misses (2175 evaluated). Holdout 2300: 0 (2188). The review's generator (seeds 31–34, 10 000 points, 7098 evaluated): **0** (1e8c8ab: 8). Flagged counts are unchanged from 1e8c8ab in every corpus. |
| Remaining limit | The adjoint and the correction are accurate in equilibrated units, not componentwise. A point where both are wrong componentwise (for example, `M` ill conditioned in those units) can still be missed, and `G` itself can be wrong there. Follow-up: componentwise refinement of `x` (and of `y`) in exponent arithmetic. |
| Estimate growth on ordinary loops | 20 random stable loops × 200 points each, new over main: n = 6, median 1.021, max 1.119; n = 24, median 1.008, max 1.064; n = 40, median 1.006, max 1.054. |
| Cost (interleaved, min of 9, machine under load) | `_csolve` on `jωI − A` batches (50 000, 50 000, 10 000, 2000 and 500 points), main → now: n = 2: 9.9 → 18.8 ms (1.89×); n = 4: 19.5 → 33.4 (1.71×); n = 8: 9.2 → 15.0 (1.64×); n = 20: 7.5 → 10.7 (1.44×); n = 40: 7.6 → 9.9 (1.30×). `evaluate_with_error` under `estimates_only`: n = 6, 20 000 points: 28.3 → 79.5 ms (2.81×); n = 24, 2000 points: 23.6 → 59.0 (2.50×); n = 40, 1000 points: 35.6 → 83.8 (2.36×). `crossings` at n = 24 (min of 5): 0.251 → 0.632 s (2.51×). Script: random stable loops, `ω` log-spaced over `[1e−3, 1e3]`. |
| Tests | `tests/test_frequency_estimate_coverage.py`: 14 tests (E1 as 12 parametrised chunks of one corpus, E2, E3). With 1e8c8ab's `frequency.py`: E2 and E3 fail, and the E1 corpus fails in chunks 1 and 7, which hold its well-conditioned misses; the other 10 E1 chunks pass there, because a chunk can only fail where the corpus has a miss. Targeted run over the 33 test files that import `aeroforge.control`: 625 passed. |
| Singular after redo | When the scaled path finds a matrix exactly singular after its unscaled column failed the residual test, `_csolve` now raises `LinAlgError` (callers report a pole) instead of silently keeping the rejected column. |

## 22. Re-check of the §21 fix round on main (independent verifier, 2026-12-12)

Verifier, not the implementer. Branch `verify/recheck-graph-control-estimation` from main
`d7ba84a`, which includes the §21 round (`8da15ae`, issue #48 / PR #70) and the later
`frequency.py` changes of PRs #115 (#85 F1/F2) and #123 (#121). Product code unchanged.
New tests: `tests/verify_control_recheck_r6_fixes.py` (63 tests; 3 marked `slow`).
References: analytic values, the oracles `control_r5_oracle` / `control_r4_oracle`
(`control_r5_families.compare`), and a plain Euclidean gcd over `Fraction` written in the test.
Tolerances are stated in the test's docstring and were fixed before the first run.

**Verifier tests:** the three §20 reproducers in `tests/verify_control_r6_margins.py` lost
only their `xfail` markers. I diffed them against the verifier's `f7ff218`: the bodies are
unchanged. They pass on main. The implementer's `tests/test_control_r6_followups.py`,
`test_control_issue85_followups.py`, `test_frequency_extreme_range.py` and
`test_frequency_estimate_coverage.py` also pass: 113 passed, together with
`verify_control_r6_margins.py`.

**Fail-before:** I overlaid `exact.py`, `frequency.py` and `lti.py` from `4c52b6f`
(main before §21) on a scratch copy of the package. On it, 12 of my 63 tests fail:
- the R6-D1 reproducer;
- 5 R6-D2 fallback cases, with `ZeroDivisionError`;
- the 3 R6-D3 CPU-gap seeds;
- N8;
- 2 gcd tests, which fail only because `_gcd_prime` does not exist there. They do not
  discriminate.

The 39 extreme-spread loops pass on both trees, so they show no regression but do not
discriminate (see R6-D1 below).

| ID | Item in §21 | My check on main | Verdict |
|---|---|---|---|
| R6-D1 | `isolate_positive` splits to octaves; `Root.refine` has a proven cap and raises at it; `_between` capped by root separation | **Proof read.** `refine_cap = bits(num) − bits(den) + 2 ≥ log₂(w/(rel·a)) + 1` for `r = w/(rel·a)`. After `cap` bisections the width is `≤ rel·a ≤ rel·lo`, because `lo ≥ a > 0` and `a` changes only when the root is found exactly. The loop checks after 0…cap bisections and then raises, so it never returns a loose bracket. `_between_cap`: with both brackets `≤ sep/256`, `64(w₀+w₁) ≤ g` holds, since `g ≥ sep − w₀ − w₁`. Sound when `f` is given (square-free), and a stopping rule otherwise, as its docstring says. **Tests.** (a) The §20 reproducer `1e300/(5e-324 s² + 1e300 s + 1)` is now **exact**: `status = ok`, `method = exact`, no flag, `ω_gc = 0.9999999999999999`, `DM = 1.5707963267948968`. The verifier's test also accepts `unvalidated`; mine requires exact. (b) 39 loops with coefficient spreads 1e400–1e624, including third order and subnormal leading coefficients: all 39 are `ok/exact`, and `compare` against the oracle gives no issue (brackets, PM/GM enclosures, stability, peaks). (c) 12 polynomials, each with 6 rational roots spread over `2^±3000` and a 3-root cluster `2^-200` apart: every root is isolated, refined to `rel = 2^-64`, and contains the known rational root | **fixed** |
| R6-D2 | `_csolve` scaling (|z| > 2^511.5); `_float_hinf_norm` refuses `best = 0`; only `ValueError` documented | Seven systems with an analytic H∞ peak: `2/(εs+1)` for ε = 1e-300, 5e-324, and `3/(1e-200 s + 1)`; diagonal SS with poles `1e300…1.5e308` and positive residues, peak `Σrᵢ/pᵢ` at ω = 0 (derived in the test). Each is run with the default budget and with budget 0. Default: all **exact**, `value ≤ peak ≤ upper` by exact rational comparison. Budget 0: 6 return an estimate within 2.7e-14 relative of the peak (registered: 1e-9), flagged `time budget of 0 s exceeded`. One (`5e-324` leading) raises the documented `ValueError` ("the floating-point realisation … overflows"). No other exception. On `4c52b6f` the fallback raised `ZeroDivisionError` in 5 of the 7 cases. Re-checked after #115/#123: the scaled `_csolve` path still evaluates the R6-D2 loop correctly (implementer test `test_float_evaluation_of_the_r6_d2_loop_is_not_zero` passes) | **fixed** |
| R6-D3 | Modular gcd (`_modular_gcd`); budget check per prime | **Proof read.** (i) For a prime not dividing both leading coefficients, `deg gcd_p ≥ deg h`. (ii) A candidate is accepted only with degree `dmin`, dividing both inputs exactly; it then divides `h` and has degree ≥ `deg h`, so it is `±h`. (iii) `bound_bits = bits(γ) + k + bits(‖·‖₂+1) + 1` gives `M > 2·max|Hⱼ|` by Landau–Mignotte, so the loop terminates. `_coprime` only needs `p` not to divide one of the leading coefficients: `lc h` divides both, and a primitive input is nonzero mod p. Sound. **Tests** against an independent Euclidean gcd over `Fraction`: 20 pairs whose leading coefficients are divisible by the first 3 modular primes, so those primes must be skipped. 20 pairs `h(x−r₁)`, `h(x−r₂)` with `r₂ = r₁ ± p₀p₁`: unlucky modulo the first two primes, where I checked the degree is `deg h + 1`. Coprime pairs `x−1`, `x−1−q` for each `q` in `_PRIMES` and `p₀`. 80 products with 2^60/2^200-bit coefficients, contents and negative signs. All equal. **Budget gaps:** CPU time between consecutive `_tick()` calls while the exact TF of `_true_hidden` (seeds 2, 3, 5, 7; hidden degree 3–6) forms: worst **0.234–0.248 s** (registered ≤ 1 s), 2.1–2.3 s CPU in total, 581–587 checks. Wall time of `loop_margins`, `peak_gain` and `disk_margin` on the same loops with forced budgets of 1 s and 2 s: **≤ budget + 0.08 s** in all 24 calls (load 6–8). All fall back with a flag, or with the documented `ValueError` (`peak_gain`) | **fixed** |
| N7 | 20·log10(`DBL_MAX`) = 6165.09 dB | Computed: `6165.09` (2 d.p.); docs/modules/control.md line 136 says 6165.09 | **fixed** |
| N8 | `_bisect_bits` with −0.0 and NaN | `f > 0` above 0.25 on `[−0.0, 1]`: returns 0.25, and no evaluation is negative or NaN. `(−0.0, 0.0)` returns +0.0; `(NaN, NaN)` returns NaN. Read: `(+0.0, −0.0)` has a negative `ib`, so it returns `a` (correct, a one-point bracket) | **fixed** |
| N9 | Float-path refusal message | Implementer test `test_n9_…` passes; message read in `frequency.py` | **fixed** (no independent check beyond reading) |
| N10 | `analyse` shares one budget | Implementer test `test_n10_…` passes (one outermost `budget` entry for a two-channel `analyse`). `robustness.monte_carlo` keeps one budget per sample, documented | **fixed** (implementer's test; read) |
| N11 | `Ms`/`Mt` = inf for an unstable closed loop documented | `loop_margins(-2/(s+1)).ms == inf`; docstring carries N11 | **fixed** |

### 22.1 Status recommendation

- **Crossovers, GM, PM; Ms, Mt, disk margin; `peak_gain`/`hinf_norm` (exact path):** stay
  **numerically verified**. R6-D1, R6-D2 and R6-D3 are now verifier-checked, so the
  internal module-status notes' remark "fixed in §21 without a verifier round" can be dropped. Evidence:
  - this section's 63 tests;
  - the §20 reproducers passing unchanged;
  - fail-before on `4c52b6f`;
  - the two proof reviews;
  - the budget overshoot ≤ 0.08 s.
- **Numerics fix batch #70, control part:** from **implemented (fixes)** to **numerically
  verified**.
- Not **benchmark validated**: the references are the project's independent oracles and
  analytic cases, not published data. python-control is used only as a model container.
- No blocking defect. Open items carried forward, not in §21: the #121 C1 limit (normwise,
  not componentwise, in equilibrated units) and the componentwise-refinement follow-up
  recorded under "Issue #121".

*Test lines* (this worktree, uv CPython 3.13.18; one combined run over the three
re-checks): `526 passed, 1 xfailed`. The control share is 176 passed:
- `verify_control_recheck_r6_fixes.py`: 63, including the 3 slow tests;
- `verify_control_r6_margins.py`, `test_control_r6_followups.py`,
  `test_control_issue85_followups.py`, `test_frequency_extreme_range.py` and
  `test_frequency_estimate_coverage.py`: 113 together.
