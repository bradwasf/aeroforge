# Validation report: F-16-class reference airplane (NASA TP 1538)

Module: docs/modules/f16-reference.md, `aeroforge.reference.f16_tp1538`, and the dynamics element
`aero_buildup` (docs/contracts/aero-buildup.md).

*Note 2026-12-12: the independent verification is now recorded in
`validation/reports/f16-verification.md`; its status recommendations supersede the candidate
classes below. The paragraph that follows is kept as written.*

Status claimed: **implemented**. No independent verification report exists for this module, so
no class above implemented is claimed. The candidate classes below are what the checks would
support once an independent verification is recorded in the repository.
- Aero build-up: candidate **numerically verified** (§2). The independent review of PR #87 is
  recorded only as a summary in issue #95, outside the repository: it hand-checked 1,284 Table III
  cells and found 0 errors (95 % upper error bound about 0.23 %, 0.43 % on the 2-D cells alone),
  re-derived the equations, and found 12 random off-grid points agreeing to 3e-14. That supports
  the candidate class but is not a verification record in the repository.
- Lateral modes: 20 of 24 pre-registered comparisons pass (candidate **benchmark validated** for
  those 20). The other 4 fail (§4.2). The count is unchanged by the 2026-12-12 correction of the
  Fig. 15 digitisation (fix note below). This is a code-to-code comparison: Fig. 15 is NASA's own
  linear analysis of the same data, not flight data. An independent verification of the TP 1538
  benchmark case is still open (issue #95); PR #115 added only the generic verifier checks on the
  case (source hash, NTRS id and rights, page count, a spot check of PDF pp. 51, 74 and 97).
- Static margin: fails (§4.3).
- Deep-stall trims: pass.

**Fix note, 2026-12-12: Fig. 15 digitisation corrected for the page tilt (finding FV-3 of the
independent verification, validation/reports/f16-verification.md).**
- The scanned pages of Fig. 15 are slightly rotated and sheared. In the raw 300-dpi render the
  x axes rise 5.2, 6.8, 11.6 and 7.9 px per 1000 px (Dutch-roll 1/t½, period, roll, spiral).
  The first digitisation calibrated y at the y axis and read the symbols' raw rows, up to about
  1000 px to the right of it, so values read high. The error grew with α, up to 0.072 1/s for
  the roll mode at α = 30°.
- `fig15_digitise.py` now fits a straight line to each axis, resamples each panel into the
  axes' affine frame and then reads it with the same, unchanged procedure (ticks, calibration,
  hollow-square search). The superseded reading is kept in the data file as
  `value_uncorrected` and reproduces the first version's values exactly. The pre-registered
  tolerances (rel, floor) and the definition of the reading uncertainty are unchanged; the
  recomputed uncertainties differ by at most 0.0008 in the period panel.
- Re-run of the plan (`run_validation.py`): **still 20 of 24 pass**, the same 20. The Dutch-roll
  1/t½ pass at α = 30° had a margin of 0.0004 1/s (0.1474 against 0.1721 ± 0.0250); it is now
  0.0074 (0.1474 against 0.1653 ± 0.0253).
- §4.2's diagnosis changes. The earlier statement was that the product of the roll and spiral
  roots agrees and the sum is 17–22 % short. That held only for the tilted reading. With the
  corrected reading the model's sum is 7–12 % smaller in magnitude and its product 16–25 %
  larger, and each difference alone would make the pair complex. The cause is still not
  determined. FV-2 (the four failing roll/spiral comparisons) is unaffected.
- Cross-check with the verifier's own deskewed reading (`value_local_axis` in
  `tests/data/verify_f16/fig_digitisation.json`): the differences no longer grow with distance
  from the y axis. Fitted slope against the tilt-predicted slope: −0.08, +0.03 and −0.02 for
  Dutch-roll 1/t½, roll and spiral, against 0.93, 0.99 and 1.03 before. A constant offset per
  panel remains: +0.009 to +0.013 (Dutch-roll 1/t½), −0.027 to −0.005 s (period), −0.002 to
  +0.010 (roll), +0.0015 to +0.0020 (spiral). It comes from the zero: the verifier takes the
  drawn x axis as exactly 0, while this digitisation calibrates from the printed ticks only,
  which put the axis line at +0.012, −0.038 s, +0.005 and +0.001. On a common zero every point
  agrees within the two readings' combined uncertainty (post hoc; a common zero cannot see the
  tick-fit intercept). Sources: the differences are printed by
  `tests/data/verify_f16/report_numbers.py` (FV-3 section), the slope ratios by
  `test_v8_repository_fig15_offsets_follow_the_scan_rotation`, and the axis-line values are
  `calibration.x_axis_line_value` in the data file. The same-zero comparison is
  `test_v8_post_hoc_repository_fig15_agrees_with_verifier_on_a_common_zero`.
- **FV-3 status: tilt part fixed; zero-offset residual left for verifier review.** On the
  published values, without the common zero, the Dutch-roll 1/t½ panel still differs from the
  verifier's local-axis reading by more than the combined uncertainty at α = 5° (+0.0112
  against 0.0110) and α = 20° (+0.0125). That is the constant offset of about +0.012 from the
  ticks-only calibration, present at α = 5° before and after the deskew. It changes no verdict
  (20 of 24 with either reading). `test_v8_repository_fig15_digitisation_agrees_with_verifier`
  records it as a strict xfail.
- Earlier text that the correction changes is kept below, marked *superseded 2026-12-12*.

Analysis only: flight dynamics and handling. No weapons, targeting, guidance, interception or
engagement functionality.

Every number in §3–§5 is output of `uv run python data/reference/f16-tp1538/run_validation.py`
(macOS arm64, CPython 3.13). The tests read the same tolerances from the pre-registered plan.

## 1. Pre-registration
`data/reference/f16-tp1538/validation-plan.json` was committed in 3ee219d. The author states it
was written before any compared quantity was computed from the model; git shows only that its
commit precedes the results (the commits were made seconds apart, before the PR was opened), so
the order of writing cannot be shown from git alone. It fixes:
- the conditions;
- the definitions: modes from the lateral 4×4 block of the wind-axis linearisation;
  1/t½ = −Re λ / ln 2; P = 2π/|Im λ|; the static-margin secant; the deep-stall zero;
- the tolerances.

Nothing was tuned after the results were seen. The failures are reported with their root causes
and kept as strict `xfail` tests.

| Comparison | Reference | Tolerance |
|---|---|---|
| Dutch-roll period | Fig. 15 (digitised) | 5 % + reading uncertainty (±0.039 s; ±0.038 s before the 2026-12-12 fix) |
| Dutch-roll 1/t½ | Fig. 15 | max(10 %, 0.02 1/s) + reading uncertainty (±0.005) |
| Roll 1/t½ | Fig. 15 | max(10 %, 0.05 1/s) + reading uncertainty (±0.020) |
| Spiral 1/t½ | Fig. 15 | max(20 %, 0.02 1/s) + reading uncertainty (±0.002) |
| All SAS-off lateral roots stable, α 5°–30° | TP 1538 text, PDF p.19 | qualitative |
| Static margin ≈ −4 % | TP 1538 text, PDF p.17 | ±1.5 percentage points |
| Deep-stall trim 66° (δh −25°), 60° (δh +25°) | TP 1538 text, PDF p.17, Fig. 10 | ±2° |
| Open-loop stabilator doublet | — | none (demonstration) |

The plan states the rationale for each tolerance.

**Secondary comparison (Stevens & Lewis):** not performed. The book was not available to this
work; no comparison is claimed and none of its code or tables was used.

## 2. Transcription and model checks (candidate: numerically verified)
**Table III transcription.** 14 782 numbers, recorded in the benchmark case
`nguyen1979.f16.tp1538-table3` with a first-read record and a seeded blind second read.
- `validation/benchmarks/validate.py` checks the case.
- Every first-read/second-read disagreement was resolved against the page images. Two
  adjudications between a damaged 3 and a 9 were re-checked and corrected.
- The final values are in the case file and the transcription records.

**Build-up vs Appendix B.** `crates/aeroforge-dynamics/tests/f16_tp1538.rs` evaluates
`AircraftDynamicsModel::evaluate` at constant atmosphere. It covers every Table III grid point:
20 α × 7 β, each with 7 combinations of controls, flap, speed brake and rates.
- The result is compared with the Appendix B sums computed directly from the case JSON.
- Result: `checked 4410 coefficient values; worst |diff| 3.55e-15`.

**Independent Python evaluator.** `tests/test_f16_tp1538.py` checks the Python evaluator against
the Rust trims:
- `evaluate_buildup` is exact on a bilinear toy document.
- The Rust trims balance to 1e-6 under the Python evaluator, at level flight and in steady turns
  at 35° and −50° of bank (h = 3000 m).
- Issue #95: the Rust element against the Python evaluator at 16 random points off every grid
  (seed 951538; α −18°…88°, β ±28°, all five surfaces, nondimensional rates ±0.4, read from
  the first telemetry sample of a one-step run with zero thrust). Pre-registered tolerance
  1e-12 in every coefficient; measured worst 1.78e-15
  (`test_rust_element_matches_python_evaluator_at_random_off_grid_points`).

## 3. Trims used by the Fig. 15 comparison
1g, wings level, h = 9144 m, flap on its schedule, speed brake 0.

| α (°) | V (m/s) | Mach | δlef (°) | δh (°) | flags |
|---|---|---|---|---|---|
| 5 | 185.81 | 0.613 | 5.971 | −0.264 | 4 (`MACH_CLAMPED`, above the declared 0.6 bound; no value changes, since there is no Mach axis) |
| 10 | 136.32 | 0.450 | 13.970 | −0.518 | 0 |
| 15 | 110.77 | 0.365 | 21.305 | 0.966 | 0 |
| 20 | 97.14 | 0.320 | 25.000 | 0.629 | 0 |
| 25 | 88.29 | 0.291 | 25.000 | −0.070 | 0 |
| 30 | 78.20 | 0.258 | 25.000 | 1.437 | 0 |

## 4. Results
### 4.1 Fig. 15 lateral modes without the SAS: 20 of 24 pass
Model / digitised Fig. 15 (tolerance), tilt-corrected reading (2026-12-12):

| α (°) | DR period (s) | DR 1/t½ (1/s) | Roll 1/t½ (1/s) | Spiral 1/t½ (1/s) |
|---|---|---|---|---|
| 5 | 2.692 / 2.744 (0.176) ✓ | 0.347 / 0.356 (0.041) ✓ | 2.129 / 2.152 (0.235) ✓ | 0.0211 / 0.0166 (0.022) ✓ |
| 10 | 3.087 / 3.122 (0.195) ✓ | 0.352 / 0.376 (0.043) ✓ | 1.211 / 1.163 (0.137) ✓ | 0.0082 / 0.0251 (0.022) ✓ |
| 15 | 3.182 / 3.151 (0.196) ✓ | 0.342 / 0.359 (0.041) ✓ | 0.850 / 0.818 (0.102) ✓ | 0.0374 / 0.0539 (0.022) ✓ |
| 20 | 3.493 / 3.509 (0.214) ✓ | 0.326 / 0.334 (0.039) ✓ | 0.489 / 0.487 (0.070) ✓ | 0.124 / 0.142 (0.030) ✓ |
| 25 | 3.502 / 3.494 (0.213) ✓ | 0.310 / 0.317 (0.037) ✓ | — / 0.253 ✗ | — / 0.232 ✗ |
| 30 | 4.155 / 3.960 (0.237) ✓ | 0.147 / 0.165 (0.025) ✓ | — / 0.304 ✗ | — / 0.253 ✗ |

The smallest margins are spiral α = 10° (0.0047), spiral α = 15° (0.0051) and Dutch-roll 1/t½
α = 30° (0.0074).

> *Superseded 2026-12-12* (reading not corrected for the page tilt; same model values):
>
> Model / digitised Fig. 15 (tolerance):
>
> | α (°) | DR period (s) | DR 1/t½ (1/s) | Roll 1/t½ (1/s) | Spiral 1/t½ (1/s) |
> |---|---|---|---|---|
> | 5 | 2.692 / 2.750 (0.175) ✓ | 0.347 / 0.357 (0.041) ✓ | 2.129 / 2.165 (0.237) ✓ | 0.0211 / 0.0171 (0.022) ✓ |
> | 10 | 3.087 / 3.136 (0.195) ✓ | 0.352 / 0.379 (0.043) ✓ | 1.211 / 1.189 (0.139) ✓ | 0.0082 / 0.0269 (0.022) ✓ |
> | 15 | 3.182 / 3.173 (0.197) ✓ | 0.342 / 0.361 (0.041) ✓ | 0.850 / 0.851 (0.105) ✓ | 0.0374 / 0.0564 (0.022) ✓ |
> | 20 | 3.493 / 3.537 (0.215) ✓ | 0.326 / 0.338 (0.039) ✓ | 0.489 / 0.532 (0.074) ✓ | 0.124 / 0.145 (0.031) ✓ |
> | 25 | 3.502 / 3.529 (0.214) ✓ | 0.310 / 0.323 (0.037) ✓ | — / 0.311 ✗ | — / 0.236 ✗ |
> | 30 | 4.155 / 4.002 (0.238) ✓ | 0.147 / 0.172 (0.025) ✓ | — / 0.376 ✗ | — / 0.258 ✗ |

The text claim that all three SAS-off modes are stable up to α = 30° passes: every model root
has Re λ < 0.

### 4.2 Roll and spiral at α = 25° and 30°: failure and root cause
At α = 25° and 30° the model has no separate roll and spiral roots. They have coalesced into a
lightly damped complex pair:
- α = 25°: λ = −0.1565 ± 0.1032j;
- α = 30°: λ = −0.1707 ± 0.1174j.

Fig. 15 shows two real roots at both angles. There is nothing to compare 1/t½ against, so the
four comparisons fail, as their plan rule requires.

**Diagnosis (post hoc, not part of the plan).** Write the two roots as the factor
`λ² − sλ + p`, with sum `s` and product `p`. The normalised discriminant is `(s² − 4p)/s²`.

Tilt-corrected reading (2026-12-12):

| α (°) | s model / Fig. 15 | p model / Fig. 15 | (s² − 4p)/s² model / Fig. 15 |
|---|---|---|---|
| 5 | −1.490 / −1.503 | 0.0216 / 0.0172 | +0.961 / +0.970 |
| 10 | −0.845 / −0.824 | 0.0048 / 0.0140 | +0.973 / +0.917 |
| 15 | −0.615 / −0.605 | 0.0153 / 0.0212 | +0.838 / +0.768 |
| 20 | −0.425 / −0.436 | 0.0291 / 0.0331 | +0.354 / +0.301 |
| 25 | −0.313 / −0.336 | 0.03515 / 0.02816 | −0.435 / +0.002 |
| 30 | −0.341 / −0.386 | 0.04294 / 0.03694 | −0.473 / +0.009 |

- **TP 1538's own pair sits on the edge of coalescence**: normalised discriminant +0.002 and
  +0.009, so its two real roots have nearly merged.
- The model's **sum (trace) is 6.8 % (α = 25°) and 11.6 % (α = 30°) smaller in magnitude**,
  and its **product is 25 % (α = 25°) and 16 % (α = 30°) larger**. Against the reading
  uncertainty of each (4.5 % and 3.9 % for the sum, 8.7 % and 7.3 % for the product, from the
  roll and spiral panels' reading uncertainties), these are 1.5–2.9 times larger.
- Both differences push the discriminant negative, and either alone is enough. The model's sum
  with Fig. 15's product gives −0.150 (α = 25°) and −0.267 (α = 30°); Fig. 15's sum with the
  model's product gives −0.246 and −0.152.
- The verifier's independent reading gives the same picture: sum 5 % and 10 % smaller, product
  29 % and 20 % larger (validation/reports/f16-verification.md, V8).

So the failure is a moderate difference in both the sum and the product of the pair, amplified
by a near-degenerate root pair. It does not single out one of them. It is not an error in the
transcribed data or in the build-up, which §2 verifies exactly.

> *Superseded 2026-12-12* (this diagnosis held only for the reading that was not corrected for
> the page tilt):
>
> | α (°) | s model / Fig. 15 | p model / Fig. 15 | (s² − 4p)/s² model / Fig. 15 |
> |---|---|---|---|
> | 5 | −1.490 / −1.512 | 0.0216 / 0.0178 | +0.961 / +0.969 |
> | 10 | −0.845 / −0.843 | 0.0048 / 0.0154 | +0.973 / +0.913 |
> | 15 | −0.615 / −0.629 | 0.0153 / 0.0231 | +0.838 / +0.767 |
> | 20 | −0.425 / −0.469 | 0.0291 / 0.0371 | +0.354 / +0.327 |
> | 25 | −0.313 / −0.379 | 0.03515 / 0.03528 | −0.435 / +0.019 |
> | 30 | −0.342 / −0.439 | 0.0429 / 0.0466 | −0.473 / +0.035 |
>
> - The **product** agrees to 0.4 % at α = 25° and 8 % at α = 30°.
> - **TP 1538's own pair sits on the edge of coalescence**: normalised discriminant +0.019 and
>   +0.035, so its two real roots are close to merging.
> - The model's **sum (trace) is 17 % (α = 25°) and 22 % (α = 30°) smaller in magnitude**. With
>   the product nearly equal, that small trace deficit is enough to turn the discriminant
>   negative.
>
> So the failure is a modest trace difference amplified by a near-degenerate root pair. It is not
> an error in the transcribed data or in the build-up, which §2 verifies exactly.

**Cause of the difference: not determined.** (Before 2026-12-12: "Cause of the trace
difference".) The candidates are details TP 1538 does not give:
- the axes and assumptions of its 3-DOF lateral equations (it states only that they were used);
- whether its flap was held or scheduled during the perturbation;
- the trim speed and thrust line;
- engine angular momentum (He = 216.9 kg·m²/s, not modelled).

Nothing was changed to remove the failure. The four comparisons are strict xfails in
`tests/test_f16_tp1538.py`. Follow-up: obtain the equation details (for example from the other
Langley F-16 reports that use these data) and re-run.

**Follow-up (issue #95; post hoc, no verdict changed).** What TP 1538 itself says, read in the
NTRS PDF (sha256 aae0ece6…feb3, the case file's):
- Fig. 15 "calculated on the basis of three degree-of-freedom linearized lateral-directional
  equations and the aerodynamic data of appendix B", "for 1g trim conditions" (PDF p. 19,
  printed p. 13); the caption adds h = 9144 m, velocity for 1g, level flight (PDF p. 114). The
  report gives no axes, no derivative method for Fig. 15 and no trim speeds.
- For Fig. 12, "Cnβ and Clβ were computed by sloping Cn and Cl between β = ±4°" (PDF p. 18,
  printed p. 12). This is the report's only stated linearisation convention.
- Appendix B (PDF p. 42) gives the 6-DOF equations: the engine angular momentum He enters only
  as −He·r in the pitch equation and +He·q in the yaw equation (PDF p. 46: He = 216.9 kg·m²/s).

Candidates ruled out:
- **Engine angular momentum.** In a 3-DOF lateral set the pitch rate is not a degree of
  freedom (q ≡ 0), so He·q is zero and He cannot change TP 1538's lateral roots.
- **Flap held or scheduled.** At α = 20°–30° the schedule saturates at 25° (model trims:
  δlef = 25.0° at α 25° and 30°), and a constant-α lateral perturbation does not move it, so
  held and scheduled give the same flap.

Re-run with the open details (`run_validation.py`, `roll_spiral_sensitivity`; test
`test_roll_spiral_coalescence_survives_the_open_3dof_details`). Roll/spiral pair, re ± im (1/s):

| α | pre-registered (β slope = ±2° secant at the breakpoint) | β slopes over ±4° (Fig. 12 convention) | ±5° | Ixz dropped |
|---|---|---|---|---|
| 25° (V 88.29 m/s) | −0.1565 ± 0.1032j | −0.1534 ± 0.0830j | −0.1520 ± 0.0719j | −0.1505 ± 0.1062j |
| 30° (V 78.20 m/s) | −0.1707 ± 0.1174j | −0.1438 ± 0.0765j | −0.1356 ± 0.0557j | −0.1652 ± 0.1209j |

- The ±2° secant reproduces the pre-registered linearisation exactly (β = 0 is a table
  breakpoint and the central-difference step is tiny).
- The ±4° convention moves the pair towards the real axis, but the roots stay complex, and the
  trace moves further from Fig. 15's (−0.307 and −0.288 against −0.336 and −0.386; −0.379 and
  −0.439 with the reading superseded on 2026-12-12).
- Dropping Ixz changes little.

So neither stated nor commonly simplified 3-DOF details explain the coalescence. The cause
remains **not determined**, and the four comparisons stay strict xfails. What is left is what
the report does not give: the axes and any further simplifications of its 3-DOF equations, and
its trim speeds and weight at each α.

### 4.3 Static margin: failure and root cause
The model gives −0.36 %, against TP 1538's "approximately −4 percent" ± 1.5 points: **FAIL**.

The plan's definition puts the flap on the low-speed schedule, `δlef = 1.38α + 1.45`, so the
flap moves from 1.45° to 15.25° between α = 0° and 10°.
- The flap increments `ΔC,lef` are large. Moving the flap across the secant adds a strongly
  stabilising pitch slope.
- Post hoc, holding the flap fixed over the same secant gives −3.93 % at 0°, which is inside the
  tolerance. At 25° it gives −2.37 %, just outside.

The flap treatment in the pre-registered definition is the cause. TP 1538 does not say whether
its "approximately −4 percent" is with the flap fixed or scheduled. The flap-fixed value at 0°
agrees with it. The plan is not changed after the fact. The
test is a strict xfail with this explanation. Follow-up: register a flap-fixed definition in a
new plan revision if the maintainer agrees.

### 4.4 Deep-stall trims: pass
`Cm,t(α) = 0` for α ∈ [40°, 90°], with flap 25°, β = 0 and no rates:

| δh | Model zeros (stability) | Stable trim | TP 1538 | Verdict |
|---|---|---|---|---|
| −25° | 65.79° (stable) | 65.79° | 66° ± 2° | PASS |
| +25° | 45.84° (unstable), 58.57° (stable) | 58.57° | 60° ± 2° | PASS |

TP 1538 describes the δh = +25° trim as "weak but stable", consistent with the nearby unstable
zero.

### 4.5 Open-loop stabilator doublet (demonstration)
Conditions: 1g trim at α = 10°, h = 9144 m. The doublet is +1° for 1 s and then −1° for 1 s,
starting at t = 1 s, integrated with RK4 at dt = 5 ms. Longitudinal roots at the trim:

| Mode | λ (1/s) | |
|---|---|---|
| short period, real | −1.5895 | t½ 0.436 s |
| short period, real | **+0.7874** | **time to double 0.880 s** |
| phugoid | −0.0140 ± 0.1072j | t½ 49.6 s |

α(t) in degrees:

| t (s) | 0 | 1 | 2 | 3 | 4 | 6 | 8 | 10 |
|---|---|---|---|---|---|---|---|---|
| α (°) | 10.0 | 10.0 | 8.81 | 8.02 | 8.07 | 6.39 | 2.00 | −11.76 |

The bare airframe is statically unstable. The doublet triggers a divergence that keeps growing
after the input ends. This is the expected behaviour without TP 1538's stability augmentation.
No control law is part of this work. `tests/test_f16_tp1538.py` asserts the positive real root
and the divergence.

## 5. Summary of disagreements

| Item | Result | Root cause | Status |
|---|---|---|---|
| Roll 1/t½, α 25°, 30° | no real root | roll and spiral coalesce; model trace 7–12 % smaller and product 16–25 % larger (tilt-corrected reading; superseded 2026-12-12: "model trace 17–22 % smaller"); TP 1538 itself is close to coalescence (§4.2) | strict xfail; cause open |
| Spiral 1/t½, α 25°, 30° | no real root | same | strict xfail |
| Static margin | −0.36 % vs −4 % | plan definition moves the flap with α; flap fixed at 0° gives −3.9 % (25°: −2.4 %) (§4.3) | strict xfail |
| α = 5° trim Mach 0.613 | flag 4 | above the declared 0.6 bound; no value changes | reported |

## 6. Tests
- `cargo test -p aeroforge-dynamics`:
  - `aero_buildup` unit tests (7);
  - `tests/f16_tp1538.rs::model_matches_appendix_b_at_table_iii_grid_points`.
- `uv run pytest tests/test_f16_tp1538.py`: `32 passed, 5 xfailed`. The 5 xfails are strict and
  cover §4.2 (×4) and §4.3.
- The benchmark validator and scorer include the new case. It is `reference_only`, so the scorer
  skips it.
