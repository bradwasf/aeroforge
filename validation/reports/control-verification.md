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

