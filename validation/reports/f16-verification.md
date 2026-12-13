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
