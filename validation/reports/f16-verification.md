# F-16-class reference airplane (NASA TP 1538): independent verification

Verifier: independent verification agent (AI), 2026-12-12, branch `verify/f16-reference` from
`origin/main` at `e8310730`. The verifier did not write the code, data or report under test.
**This report needs human review.**

Under test:
- `validation/reports/f16-reference.md` (the implementer report) and `docs/modules/f16-reference.md`;
- `python/aeroforge/reference/f16_tp1538.py`, `crates/aeroforge-dynamics/src/aero_buildup.rs`;
- `validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json` (Table III transcription),
  `data/reference/f16-tp1538/*` (Table I, Appendix A, Fig. 15 digitisation, plan);
- `tests/test_f16_tp1538.py`, `crates/aeroforge-dynamics/tests/f16_tp1538.rs`.

Analysis only: aerodynamics and flight dynamics of the bare airframe. Nothing here concerns
weapons, targeting, guidance or engagement.

## Part 1. Pre-registration

Written and committed before any check below was run. Nothing in this part is changed after
the results are seen; anything added later is marked *post hoc* in Part 2.

**What the verifier had already seen.** The implementer report, the plan
(`validation-plan.json`) and issue #95 were read before this part was written. They contain the
implementer's measured values (Fig. 15 modes, static margin, deep-stall trims). This cannot be
undone. To avoid choosing tolerances to fit those values, the benchmark tolerances below are the
implementer's own pre-registered tolerances, adopted unchanged; only the reading uncertainty is
replaced by the verifier's own (from its own digitisation). The verifier has **not** looked at any
Table III value in the repository before the blind sample below is read.

### Primary source
L. T. Nguyen, M. E. Ogburn, W. P. Gilbert, K. S. Kibler, P. W. Brown, P. L. Deal, *Simulator
Study of Stall/Post-Stall Characteristics of a Fighter Airplane With Relaxed Longitudinal Static
Stability*, NASA TP 1538 (L-12854), December 1979. NTRS 19800005879,
`https://ntrs.nasa.gov/api/citations/19800005879/downloads/19800005879.pdf`, downloaded fresh on
2026-12-12 into an empty directory outside the repository and treated as untrusted data. 233 pages;
the printed page number is the PDF page minus 6. The sha256 is recorded in Part 2. Pages are read
from renders made with pypdfium2 (300 dpi for tables; Table III pages are printed upside down and
are rotated 180°).

No other source (in particular no Stevens & Lewis material and no third-party F-16 code) is used.

### Status classes and decision rules
Classes: experimental < implemented < numerically verified < benchmark validated.
- **Numerically verified** (a capability): the code reproduces its stated equations and data, as
  shown by an independent re-implementation and an independent re-transcription, within the
  tolerances below, with no confirmed defect of severity medium or higher.
- **Benchmark validated** (a capability): in addition, every pre-registered comparison of that
  capability with TP 1538's published values passes. A capability whose comparisons pass only in
  part is not benchmark validated; the passing subset is reported, but the scope is not narrowed
  after the results.
- NASA's Fig. 15 values come from NASA's own *linear* analysis of the same Appendix B data
  ("three degree-of-freedom linearized lateral-directional equations", PDF p.19). A pass there is
  agreement with a published computation, not with flight or wind-tunnel measurement, and is
  reported as such.

Severities: **high** (wrong numbers a user would rely on, inside the declared validity box);
**medium** (a claim in the docs or report that the evidence does not support, or a wrong number
outside the main use); **low** (documentation or traceability gap); **nit**.

### V1. Re-transcription of Table III (sample) and Table I (complete)
- **Sample.** `random.Random(20261212)`, drawn over the table *structure* only (dataset id, row,
  column; no values printed): 4 cells from each of the 37 α×β tables and from `dCm.ds` (α×δh),
  3 cells from each of the 25 one-dimensional α tables, 2 of the 5 `eta.dh` cells. Total 229 cells,
  covering all 64 datasets (PDF pp.51–97). The sampling script and the drawn list are committed.
- **Reading.** Each sampled cell is read by the verifier from a crop of the 300-dpi render of the
  fresh download and typed into `tests/data/verify_f16/table3_sample.json` before any repository
  value is opened. Cells that cannot be read are recorded as unreadable, not guessed.
- **Comparison.** Exact numeric equality with the case file's `rows` value. A mismatch is
  re-read from a 6× crop; if the page clearly shows the verifier's value, it is a confirmed
  transcription error.
- **Pass:** 0 confirmed errors. With 0 errors in n cells the one-sided 95 % upper bound on the
  per-cell error rate is reported (exact binomial, 1 − 0.05^(1/n)).
- **Table I** (PDF p.49): every printed value (weight, Ix, Iy, Iz, Ixz, span, area, c̄, CG
  reference, the six deflection limits, SI and US pairs) re-read and compared exactly with
  `data/reference/f16-tp1538/source-data.json`. **Appendix A** (PDF pp.40–41): flap schedule
  coefficients, limits, lags and rate limits compared exactly. Pass: 0 confirmed errors.

### V2. Independent build-up
- Written by the verifier from the Appendix B equations as printed (PDF pp.43–46) in
  `tests/_verify_f16_buildup.py`, without reading the repository's build-up code. Table values
  come from the case file (V1 checks those separately).
- **Interpolation.** TP 1538 does not state its table interpolation. The verifier uses
  multilinear interpolation in (α, β, δh) and linear interpolation in α (and δh for ΔCm,ds),
  holding the end value outside a table's range. This is an assumption, stated as such.
- **Grid.** (a) Every Table III α×β grid point (20 × 19) at δh ∈ {−25, −10, 0, 10, 25}°, each
  with two settings of the other inputs: all zero except δlef = 25°; and δlef = 10°, δa = 20°,
  δr = 30°, δsb = 60°, p̂ = q̂ = r̂ = 0.1; (b) 3000 random points, `numpy.random.default_rng
  (20261212)`, α ∈ [−20°, 90°], β ∈ [−30°, 30°], δh ∈ [−25°, 25°], δa ∈ [−21.5°, 21.5°],
  δr ∈ [−30°, 30°], δlef ∈ [0°, 25°], δsb ∈ [0°, 60°], p̂, q̂, r̂ ∈ [−0.4, 0.4], all off grid;
  (c) 32 of the random points also through the Rust element (dynamics core, first telemetry
  sample of a one-step run at zero thrust, as the existing issue #95 test does).
- **Quantity.** The six total coefficients CX,t … Cn,t about 0.35c̄ (xcg = xcg,ref, so the CG
  transfer terms vanish). The CG transfer is checked separately: a model built with xcg = 0.30c̄
  against `CZ,t(xref − xcg)` for Cm and `−CY,t(xref − xcg)c̄/b` for Cn (Appendix B), 8 random points.
- **Tolerance:** 1e-12 absolute in every coefficient (both sides sum ~46 binary64 terms of O(1)).
  Points with α > 45° and δlef < 25° use the flap tables beyond their last row (α = 45°), where
  TP 1538 gives nothing; a disagreement confined to that region is reported as an extrapolation
  difference (low), not a build-up defect.
- **Also re-run:** `cargo test -p aeroforge-dynamics --test f16_tp1538` (claimed: 4410 values,
  worst 3.55e-15).

### V3. Independent trims
- Verifier's own 6-DOF body-axis equations (Appendix B, PDF p.42), own US 1976 atmosphere
  (troposphere/tropopause formulas, g0 = 9.80665), mass and inertia from the US printed Table I
  values with exact factors (lbf 4.4482216152605 N, slug·ft² 1.3558179483314 kg·m², ft 0.3048 m).
  Idealised thrust along body x through the CG, as the repository's model; TP 1538 gives no
  thrust line for Fig. 15.
- 1g wings-level trims at h = 9144 m, α = 5, 10, 15, 20, 25, 30°; unknowns V, δh, T; flap on the
  Appendix A steady-state schedule `1.38α − 9.05 q̄/ps + 1.45`, limited to [0, 25]°, iterated to a
  fixed point; δsb = 0; xcg = 0.35c̄.
- **Compared with the repository's trims** (`trim_1g_at_alpha`): V within 1e-6 relative, δh and
  δlef within 1e-5°. Pass: all six.

### V4. Independent linearisation and lateral eigenvalues
- Central differences of the verifier's nonlinear equations at each V3 trim, state
  [u, v, w, p, q, r, φ, θ], flap, surfaces and thrust held. Lateral block [v, p, r, φ]
  (exactly decoupled at a symmetric trim). Step-size study: steps 1e-2, 1e-3, 1e-4, 1e-5 (m/s and
  rad/s; rad for φ). The eigenvalues must agree across the steps to 1e-6 1/s; the 1e-4 step is the
  reported one.
- **Compared with the repository's** `lateral_modes` eigenvalues: |Δλ| ≤ 1e-5 + 1e-4·|λ| for
  every root. Pass: all six α.
- **Mode quantities:** 1/t½ = −Re λ/ln 2, P = 2π/|Im λ| (TP 1538's convention, positive = damped).

### V5. Benchmark: Fig. 15 SAS-off lateral modes
- **Reference.** The verifier's own digitisation of the SAS-off squares of Fig. 15 (PDF
  pp.114–115) by pixel measurement on 300-dpi renders: axis calibration from the tick marks,
  symbol centre from the square's bounding box. Script and output are committed. Reading
  uncertainty per panel = 4 px at 300 dpi converted to the panel's units (symbol-centre error
  plus calibration), computed by the script.
- **Model.** V4's eigenvalues (the independent computation). The repository's values are
  compared too, for the record.
- **Rule** (implementer's plan, adopted unchanged): pass if |model − ref| ≤ max(rel·|ref|, floor) +
  u_read, with Dutch-roll period rel 0.05/floor 0; Dutch-roll 1/t½ 0.10/0.02; roll 1/t½
  0.10/0.05; spiral 1/t½ 0.20/0.02 (1/s). If the model has no real roll and spiral roots, those
  comparisons fail.
- 24 comparisons (4 quantities × 6 α). Text check: every SAS-off root stable for α 5–30° (PDF
  p.19).

### V6. Deep-stall trims
- Zeros of the verifier's Cm,t(α), α ∈ [40°, 90°], β = 0, no rates, δsb = 0, δlef = 25°,
  xcg = 0.35c̄, δh = −25° and +25°, located on a 0.01° grid and refined by bisection; stability from
  the sign of dCm,t/dα.
- **Benchmark:** stable zero within ±2° of 66° (δh = −25°) and 60° (δh = +25°) (text PDF p.17,
  Fig. 10), the implementer's tolerance adopted unchanged.
- **Code-to-code:** repository `pitch_trim_alphas` within 1e-6°.

### V7. Static margin
- What TP 1538 says is quoted exactly from PDF p.17 (and any other place the static margin or the
  flap state of Figs. 9 and 10 is mentioned).
- Computed with the verifier's build-up: SM = −ΔCm,t/ΔCL (secant, α 0–10°, δh = 0, β = 0,
  xcg = 0.35c̄, CL = CX sin α − CZ cos α) for (D1) flap on the low-speed schedule
  clamp(1.38α + 1.45, 0, 25) (the plan's definition), (D2) flap fixed at 0°, (D3) flap fixed at 25°.
- **Benchmark:** D1 against −4 % ± 1.5 points (the plan, unchanged). D2 and D3 are reported, not
  used for the verdict.
- **Which flap state does TP 1538's Fig. 10 show?** Fig. 10 is the figure the −4 % sentence cites.
  The verifier digitises Fig. 10's δh = 0° circles at α = 0–45° (5° steps) and Fig. 9's CL circles
  at α = 0–40°, and computes the RMS difference from D1, D2 and D3. Rule: a flap state is
  *identified* if its RMS is within the digitisation uncertainty (computed by the script) and every
  other state's RMS is at least twice as large; otherwise *undetermined*. The static margin implied
  by the digitised figures themselves, −(Cm(10°) − Cm(0°))/(CL(10°) − CL(0°)) from Figs. 10 and 9,
  is reported with its uncertainty.
- Verdict on the open question in #95 follows the rule: the −4 % is "flap fixed" only if the text
  says so or Fig. 10 identifies the fixed flap.

### V8. Roll/spiral at α 25° and 30° (diagnostic, no verdict change)
- From the V4 lateral matrices: the roll/spiral pair, its trace s, product p and (s² − 4p)/s²,
  against the same quantities from the digitised Fig. 15 roots.
- Sensitivities run once each: (a) trim speed from L = W (no thrust contribution to lift);
  (b) β derivatives by the ±4° secant (TP 1538's Fig. 12 convention); (c) Ixz = 0; (d) lateral
  equations in stability axes with the stability-axis inertias (a pure change of axes; must leave
  the roots unchanged to 1e-9, a check of the verifier's equations, not of TP 1538);
  (e) flap held at 0° and 25°.
- TP 1538's text on the 3-DOF equations is quoted exactly.

### V9. Existing checks re-run
`uv run pytest tests/test_f16_tp1538.py -v`, `cargo test -p aeroforge-dynamics`,
`uv run python data/reference/f16-tp1538/run_validation.py`, `uv run ruff check tests`, and the fast
suite `uv run pytest -q -n 4 -m "not slow"`. Counts reported exactly.

### Recording
Confirmed defects become strict xfail tests (`@pytest.mark.xfail(strict=True, reason="FV-n
(<severity>): ...")`) in `tests/verify_f16*.py`; every other check is a passing test. No product
code is changed.

## Part 2. Results

Written after the checks. Part 1 is unchanged. Items marked *post hoc* were not pre-registered.

### Source and commands
- TP 1538 PDF from NTRS 19800005879, sha256
  `aae0ece64474291368c0b4c816d3ab327c6100329e6eb030c2f4545d0913feb3` (`shasum -a 256`), the
  same file as the repository's case. 233 pages.
- Verifier's tests: `uv run pytest tests/verify_f16_reference.py -v -s` (prints every
  `[measure]` line quoted below).
- Report tables (V3–V8): `uv run python tests/data/verify_f16/report_numbers.py`.
- Digitisation (needs the PDF, outside the repository):
  `uv run --no-project --with pypdfium2 --with pillow --with numpy python -I
  tests/data/verify_f16/digitise_figs.py <tp1538.pdf> tests/data/verify_f16/fig_digitisation.json`.
- Table III sample: `tests/data/verify_f16/sample_table3.py` (cell draw), readings in
  `table3_sample.json` (committed before the comparison), re-read record in
  `table3_adjudication.json`; Table I and Appendix A reads in `table1_appendix_a.json`.
- Existing checks: `uv run pytest tests/test_f16_tp1538.py`, `cargo test -p aeroforge-dynamics`
  (and `--test f16_tp1538 -- --nocapture`), `uv run python data/reference/f16-tp1538/run_validation.py`,
  `uv run ruff check tests`, `uv run pytest -q -n 4 -m "not slow"`.

### Deviations from Part 1 (all made before the affected comparison was computed)
1. **Fig. 15 symbol centre.** Part 1 says "from the square's bounding box". Pairing horizontal
   edges failed where a SAS-on circle overlaps a square (spiral α 5° and 10°, roll α 30°: seen on
   the annotated renders, before any comparison). The script instead takes the best match of a
   square-outline template within ±14 px of the tick. That is still the centre of the square's
   outline. The four Fig. 15 panels and the digitisation were committed (275cdce8) before V5 was
   run.
2. **Fig. 9 at α = 0.** That circle is drawn on the axis intersection, where the ring template
   locks onto the axes. It was read from the ring's outer extents instead (`circle_on_axes`,
   centre (785.5, 2238.5) px, against (785.5, ≈2241) px by eye: within the 4-px reading
   uncertainty). It is used only for the figure-implied static margin, and was committed
   (fd87f5d0) before that number was computed. The flap-state RMS uses α = 5–40°.
3. *Post hoc* (ef756027 and later): each digitised value is also measured from the fitted
   axis line at the symbol's own x (`value_local_axis`), and the tilt of the raw, not-deskewed
   render is recorded. The primary values are unchanged. Every verdict uses the primary values.
   The local-axis values give the same 20 Fig. 15 passes (test
   `test_v5_post_hoc_local_axis_values_change_no_verdict`).

### Results

| Check | Result | Verdict |
|---|---|---|
| V1 Table III, 229 random cells | 1 first-pass mismatch (Cl,δa=20,lef α −20° β +25°: read `.00520`, repository −0.0052). Six re-reads at 300/600 dpi show a faint minus crossed by the dotted leader: a verifier misread. 0 errors in 229; 95 % upper bound on the cell error rate 1.30 % | PASS |
| V1 Table I (15 values), Appendix A (11 items), He | 27 of 27 identical to `source-data.json` as printed; SI values in the model are the exact conversions of the U.S. figures (rel 1e-12) | PASS |
| V2(a) grid, 22 800 values | 19 380 values in the tables' range: worst 1.78e-15. 3 420 values at α > 45° with δlef < 25°: up to 0.379 (O-1) | PASS |
| V2(b) 3 000 random points | 1 750 points in range: worst 7.11e-15. All 1 250 points at α > 45°, δlef < 25° differ (worst 0.538, O-1); no difference above 1e-12 anywhere else | PASS |
| V2(c) Rust element, 32 points | 17 in range vs the verifier's build-up: worst 3.55e-15; the other 15 vs the repository's Python evaluator: worst 3.55e-15 | PASS |
| V2 CG transfer, xcg 0.30c̄, 8 points | forces unchanged; Cm and Cn transfer terms as Appendix B: worst 1.11e-16 | PASS |
| V2 `cargo test --test f16_tp1538` | "checked 4410 coefficient values; worst \|diff\| 3.55e-15" (claim reproduced) | PASS |
| V3 trims, α 5–30° | V within 7.5e-8 relative, δh and δlef within 1e-5°, trim residuals ≤ 5.3e-15 | PASS (6/6) |
| V4 lateral eigenvalues | max \|Δλ\| vs repository 1.3e-7 (α 5°) … 1.6e-8 (α 30°); lateral rows independent of longitudinal states (< 1e-9) | PASS (6/6) |
| V4 step study | h = 1e-3, 1e-5 agree with 1e-4 to 3.6e-8 and 3.6e-10; h = 1e-2 differs by 3.6e-6, above the verifier's own 1e-6 criterion (O-2) | criterion missed at 1e-2 only |
| V5 Fig. 15, 24 comparisons | 20 pass; roll and spiral at α 25° and 30° fail (no real roots) | FAIL (FV-2) |
| V5 text "all three modes are stable … up to 30°" | every root Re λ < 0 (verifier and repository) | PASS |
| V6 deep stall δh −25° | stable zero 65.79° vs 66 ± 2°; repository identical (≤ 1e-6°) | PASS |
| V6 deep stall δh +25° | zeros 45.84° (unstable), 58.57° (stable) vs 60 ± 2°; repository identical | PASS |
| V7 SM, scheduled flap (D1) | −0.36 % vs −4 ± 1.5 %; equals the repository's `static_margin` (1e-12) | FAIL (FV-1) |
| V7 SM, flap 0° (D2) / 25° (D3) | −3.93 % / −2.37 % (reported, not a verdict) | — |
| V7 flap state of Fig. 9 | RMS: δlef 25° 0.0036, schedule 0.0138, 0° 0.1125; u_read 0.0052 | **identified: δlef = 25°** |
| V7 flap state of Fig. 10 (δh = 0) | RMS: δlef 25° 0.0038, schedule 0.0158, 0° 0.0405; u_read 0.0026 | **undetermined** by the rule (best 25°, but 1.45 × u_read) |
| V7 SM implied by Figs. 9 and 10 | Cm(0) −0.0452, Cm(10) −0.0244, CL(0) −0.0164, CL(10) 0.7501: **−2.72 % ± 0.48** | model at δlef 25° (−2.37 %) agrees; schedule and 0° do not |
| V8 diagnostics | see below | diagnostic |
| V9 existing checks | see "Existing checks" | all pass |

**V3/V4 detail** (verifier; the repository agrees as above). 1g trims at 9144 m:

| α (°) | V (m/s) | δh (°) | δlef (°) | Mach | T/W | lateral roots (1/s) |
|---|---|---|---|---|---|---|
| 5 | 185.8093 | −0.2640 | 5.9713 | 0.613 | 0.0977 | −1.47550; −0.24080 ± 2.33384j; −0.01463 |
| 10 | 136.3225 | −0.5177 | 13.9696 | 0.450 | 0.1329 | −0.83931; −0.24391 ± 2.03516j; −0.00571 |
| 15 | 110.7663 | +0.9656 | 21.3047 | 0.365 | 0.1794 | −0.58910; −0.23727 ± 1.97452j; −0.02595 |
| 20 | 97.1422 | +0.6291 | 25.0000 | 0.320 | 0.2584 | −0.33882; −0.22566 ± 1.79884j; −0.08599 |
| 25 | 88.2853 | −0.0701 | 25.0000 | 0.291 | 0.3515 | −0.21505 ± 1.79398j; −0.15650 ± 0.10325j |
| 30 | 78.2024 | +1.4373 | 25.0000 | 0.258 | 0.4368 | −0.10219 ± 1.51236j; −0.17074 ± 0.11744j |

**V5 detail** (verifier's reading of Fig. 15 / tolerance / model):

| α | DR period (s) | DR 1/t½ | roll 1/t½ | spiral 1/t½ |
|---|---|---|---|---|
| 5 | 2.750 / 0.167 / 2.692 ✓ | 0.350 / 0.041 / 0.347 ✓ | 2.152 / 0.241 / 2.129 ✓ | 0.0161 / 0.0226 / 0.0211 ✓ |
| 10 | 3.134 / 0.186 / 3.087 ✓ | 0.372 / 0.043 / 0.352 ✓ | 1.170 / 0.143 / 1.211 ✓ | 0.0246 / 0.0226 / 0.0082 ✓ |
| 15 | 3.155 / 0.187 / 3.182 ✓ | 0.353 / 0.041 / 0.342 ✓ | 0.812 / 0.107 / 0.850 ✓ | 0.0527 / 0.0226 / 0.0374 ✓ |
| 20 | 3.503 / 0.204 / 3.493 ✓ | 0.326 / 0.038 / 0.326 ✓ | 0.481 / 0.076 / 0.489 ✓ | 0.1402 / 0.0307 / 0.1241 ✓ |
| 25 | 3.496 / 0.204 / 3.502 ✓ | 0.310 / 0.037 / 0.310 ✓ | 0.247 / 0.076 / — ✗ | 0.2296 / 0.0485 / — ✗ |
| 30 | 3.944 / 0.226 / 4.155 ✓ | 0.159 / 0.026 / 0.147 ✓ | 0.299 / 0.076 / — ✗ | 0.2499 / 0.0526 / — ✗ |

Reading uncertainty (4 px): DR period 0.029 s, DR 1/t½ 0.0058, roll 0.026, spiral 0.0026 1/s.
NASA's Fig. 15 is NASA's own linear analysis of the same Appendix B data. These passes are
agreement with a published computation, not with flight or wind-tunnel measurement.

**V8 detail.** Roll/spiral pair, sum s and product p (1/s, 1/s²), normalised discriminant
(s² − 4p)/s²:

| α | model s / p / disc | Fig. 15, verifier's reading | Fig. 15, repository's reading |
|---|---|---|---|
| 20 | −0.4248 / 0.02914 / +0.354 | −0.4304 / 0.03238 / +0.301 | −0.4693 / 0.03705 / +0.327 |
| 25 | −0.3130 / 0.03515 / −0.435 | −0.3302 / 0.02722 / +0.001 | −0.3792 / 0.03528 / +0.019 |
| 30 | −0.3415 / 0.04294 / −0.473 | −0.3803 / 0.03586 / +0.008 | −0.4393 / 0.04657 / +0.035 |

- TP 1538's own pair is at the edge of coalescence by either reading.
- With the verifier's reading, the model's sum is 5 % (α 25°) and 10 % (α 30°) smaller in
  magnitude and its product 29 % and 20 % larger.
- With the repository's reading it is the reverse: the sum is 17 % and 22 % smaller and the
  product agrees to 0.4 % and 8 %.
- So which of s or p "explains" the coalescence depends on the reading (FV-3). Both readings
  agree that the model's pair is complex and NASA's is just real.

Sensitivities (verifier's code; pair re ± im, 1/s). None makes the pair real:

| α | base | (a) L = W trim | (b) β ±4° secant | (c) Ixz = 0 | (e) δlef 0° | (e) δlef 25° |
|---|---|---|---|---|---|---|
| 25 | −0.15650 ± 0.10325j | −0.15045 ± 0.11136j | −0.15338 ± 0.08299j | −0.15055 ± 0.10617j | −0.18061 ± 0.16738j | = base |
| 30 | −0.17074 ± 0.11744j | −0.16326 ± 0.12726j | −0.14379 ± 0.07647j | −0.16517 ± 0.12093j | −0.19993 ± 0.16848j | = base |

- (d) The stability-axis 3-DOF equations reproduce the body-axis roots to 2.0e-10. This checks
  the verifier's equations.
- (b) and (c) reproduce the repository's own sensitivity numbers (report §4.2) to the printed
  digits: an independent cross-check.
- At α 25–30° the schedule saturates at 25°, so (e) δlef 25° equals the base case.

**What TP 1538 says** (read on the page renders):
- PDF p.17: "A notable characteristic of the configuration is that it exhibits a modest level
  of static pitch instability at the nominal center-of-gravity position (0.35c̄) at low speeds,
  as shown in figure 10. Static margin at low angles of attack is approximately -4 percent."
- PDF p.17: "It is important to note that figure 10 also indicates that the airplane will trim
  at α = 66° with full nose-up stabilator deflection (δh = -25°)." … "Note that even with the
  stabilators deflected for full nose-down control, the airplane exhibits a weak but stable trim
  point at α = 60°."
- Fig. 9 caption (PDF p.108): "Untrimmed lift characteristics of simulated configuration.
  β = 0°."
- Fig. 10 caption (PDF p.109): "Variation of pitching moment with α for various stabilator
  deflections. Center of gravity at 0.35c̄."
- Neither caption, nor the sentence that cites Fig. 10, states the flap position. By contrast
  the Fig. 12 caption (PDF p.111) does: "… with angle of attack for scheduled leading-edge flap
  deflections. δh = 0°."
- PDF p.19: "The classical dynamic lateral-directional stability characteristics of the
  airplane were calculated on the basis of three degree-of-freedom linearized
  lateral-directional equations and the aerodynamic data of appendix B." … "for 1g trim
  conditions. The data for the airplane without SAS show that all three modes are stable for
  values of α up to 30°."
- The only linearisation convention stated (PDF p.18, for Fig. 12): Cnβ and Clβ "were computed
  by sloping Cn and Cl between β = ±4°."

### Findings

**FV-1 (medium). Static margin fails its benchmark, and the plan's flap state is not the one
of the figure it cites.**
- With the plan's definition (flap on the low-speed schedule) the model gives −0.36 %, against
  "approximately -4 percent" ± 1.5 points.
- TP 1538 does not state the flap state for the −4 % or for Fig. 10.
- The figures themselves point to δlef = 25°, the flap position of the base tables:
  - Fig. 9 identifies δlef = 25° by the pre-registered rule.
  - For Fig. 10, δlef = 25° fits best (RMS 0.0038). The schedule (0.0158) and 0° (0.0405) are 4×
    and 11× worse. But 0.0038 is 1.45 × the reading uncertainty, so by the rule Fig. 10 is
    *undetermined*.
- The figures imply SM = −2.72 % ± 0.48. The model at δlef = 25° gives −2.37 %, consistent with
  the figures and 0.13 point outside −4 ± 1.5.
- **The open question in #95:** the evidence does *not* support reading the −4 % as "flap fixed
  at 0°". The 0° value (−3.93 %) matches the number, but Fig. 10's δh = 0 data are not at 0°
  (RMS 11× the best). Under the Part 1 rule, "flap fixed" is not established: the text does not
  say so, and Fig. 10 is undetermined.
- Any new static-margin definition is the maintainers' decision and must be registered before it is
  run.
- Test: `test_v7_static_margin_benchmark` (strict xfail). Supporting passing tests:
  `test_v7_flap_state_of_figs_9_and_10`, `test_v7_figure_implied_static_margin`.

**FV-2 (medium). Roll and spiral at α 25° and 30° fail the Fig. 15 benchmark (4
comparisons).**
- The model's two roots form a complex pair; Fig. 15 shows two real roots.
- The data (V1), build-up (V2), trims (V3) and linearisation (V4) are verified independently,
  so this is not a transcription or coding error.
- TP 1538's own pair is at the edge of coalescence (discriminant +0.001 and +0.008 by the
  verifier's reading). No sensitivity tried in V8 makes the model's pair real.
- The cause is not determined. The model could be right and NASA's 3-DOF set different in ways
  the report does not state.
- Tests: `test_v5_fig15_sas_off[roll/spiral-25/30]` (4 strict xfails);
  `test_v8_roll_spiral_discriminant`, `test_v8_coalescence_survives_sensitivities` pass.

**FV-3 (medium). The repository's Fig. 15 digitisation does not correct for the scan's
rotation, and the report's §4.2 diagnosis rests on it.**
- In the raw render the x-axis lines tilt −5.2, −6.8, −11.3 and −7.9 px per 1000 px (Dutch-roll
  1/t½, period, roll, spiral). The repository's script calibrates y at the y axis only and
  reads symbols up to ~1000 px to the right.
- Against the verifier's local-axis values, its values are high by 0.012–0.017 (Dutch-roll
  1/t½), 0.020–0.076 (roll) and 0.0025–0.0068 (spiral). The difference grows with the distance
  from the y axis at 0.93, 0.99 and 1.03 × the rate the tilt predicts
  (`test_v8_repository_fig15_offsets_follow_the_scan_rotation`).
- Its `reading_uncertainty` (1 px plus the calibration residual) does not cover this.
- Consequences:
  - The V5 count is unchanged (20 of 24 with either reading).
  - The repository's Dutch-roll 1/t½ pass at α 30° has a 0.0003 margin (0.1474 against
    0.1721 ± 0.0250); with the verifier's reading it is 0.1586 ± 0.0258.
  - The report's §4.2 statements "The product agrees to 0.4 % at α = 25° and 8 % at α = 30°"
    and "The model's sum (trace) is 17 % … and 22 % … smaller" hold only for the tilted reading.
    With the verifier's reading the sum agrees within 5–10 % and the product is 20–29 % larger.
- Tests: `test_v8_repository_fig15_digitisation_agrees_with_verifier`,
  `test_v8_report_product_claim_with_verifier_reading` (strict xfails).

**Observations (not defects).**
- **O-1 (low, documented choice).** Beyond α = 45° with δlef < 25°, the repository holds the
  whole flap increment ΔC,lef at its α = 45° value. The verifier held only the `.lef` table.
  TP 1538 gives no flap data there. The module page states the choice ("the flap terms are
  clamped at 45° unless their factor is zero"). Differences reach 0.54 in a coefficient there
  and nowhere else. The Rust element and the Python evaluator agree there to 3.55e-15.
- **O-2.** The verifier's own step-size criterion (1e-6 across steps 1e-2 … 1e-5) is missed at
  h = 1e-2 (3.6e-6, O(h²) truncation). Steps 1e-3 … 1e-5 agree to 3.6e-8. This does not affect
  any comparison: the 1e-4 step is used, and the repository agrees to ≤ 1.3e-7.
- **O-3.** The docs label the lateral modes "candidate benchmark validated for those 20". Under
  Part 1's rule a capability whose comparisons pass only in part is not benchmark validated.
  The scope is not narrowed after the results.

### Existing checks (V9)
- `uv run pytest tests/test_f16_tp1538.py`: 34 passed, 5 xfailed (the 4 roll/spiral comparisons
  and the static margin).
- `cargo test -p aeroforge-dynamics`: 186 passed, 0 failed, in 34 test binaries.
  `--test f16_tp1538`: "checked 4410 coefficient values; worst |diff| 3.55e-15".
- `uv run python data/reference/f16-tp1538/run_validation.py`: Fig. 15 pass 20 of 24; text
  stability PASS; static margin −0.36 % FAIL; deep stall 65.79° and 58.57° PASS.
- `uv run ruff check tests`: all checks passed.
- Verifier's tests `tests/verify_f16_reference.py`: 51 passed, 7 xfailed (strict: FV-1 × 1,
  FV-2 × 4, FV-3 × 2).
- Fast suite `uv run pytest -q -n 4 -m "not slow"`: 14444 passed, 544 skipped, 71 xfailed,
  2 errors (exit code 1) in 1036 s.
  - The 2 errors are setup errors in `tests/verify_web_recheck_live.py`
    (`test_c18_vite_blocks_rebinding_and_grants_no_cors`, `test_c18_vite_fs_outside_root_is_denied`):
    "web/node_modules missing: run `npm ci` in web/ (C18 needs Vite)".
  - The new worktree has no web dependencies installed. The errors are unrelated to this
    branch, which changes no web or product code.

### Status recommendation
Part 1's rule: numerically verified requires "no confirmed defect of severity medium or higher".
It is applied as written, to every finding of the capability.

| Capability | Recommendation | Evidence |
|---|---|---|
| Table III transcription and Appendix B build-up (Python evaluator and Rust `aero_buildup` element) | **numerically verified** | V1: 229 of 229 cells, Table I and Appendix A 27 of 27. V2: 22 800 grid values, 3 000 random points, 32 Rust points and the CG transfer, all ≤ 7.1e-15 inside the tables' range; cargo 4410 values 3.55e-15. No medium finding. Scope: TP 1538 does not state its interpolation; both codes assume multilinear. Beyond α = 45° with the flap below 25°, the documented extrapolation (O-1) is a modelling choice, not verified against any source. |
| 1g trims and lateral modes | **implemented** (stays). Not benchmark validated. | The numerical evidence is complete and passes: V3 6 of 6 trims, V4 6 of 6 eigenvalue sets, both code-to-code to ≤ 1.3e-7. The benchmark passes 20 of 24 (V5, FV-2). FV-2 and FV-3 are medium findings of this capability, so under the Part 1 rule it does not reach numerically verified until they are resolved or the maintainers reclassify them. |
| Deep-stall trims (zeros of Cm,t at full stabilator) | **benchmark validated** | V6: 65.79° vs 66 ± 2° and 58.57° vs 60 ± 2°, stable. Verifier and repository identical (≤ 1e-6°). Built on the numerically verified build-up. This is agreement with TP 1538's reading of its own Fig. 10, i.e. of the same wind-tunnel tables, not an independent measurement. |
| Static margin | **implemented** (stays) | FV-1: −0.36 % vs −4 ± 1.5 %. The function reproduces its definition exactly (1e-12). The definition's flap state is not the one of the cited figure. |

**This report needs human review**, in particular FV-1 (which flap state to register) and FV-3
(which Fig. 15 reading the repository should keep).
