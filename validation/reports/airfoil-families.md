# Validation report: airfoil geometry (T22-01 NACA 6/6A, T22-03 families)

Branch `feat/airfoil-families`. Environment: Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1, macOS 27.2.1
arm64. Oracle: naca456 built with GNU Fortran (Homebrew GCC 16.2.0) 16.2.0.

**Sources of the numbers.** Every number below is copied from the output of
`uv run python validation/scripts/airfoil_families_report.py`. That output was run twice and was
identical apart from timing. Pass/fail is decided by the tests named in each section. Their
tolerances were fixed in the test sources before the checks were run, following
`docs/design/airfoil-workspace.md` §7.1. No tolerance was loosened; misses are recorded per §7.1.

Test run: `uv run pytest tests/test_airfoil_naca6.py tests/test_airfoil_naca6_data.py
tests/test_airfoil_families.py tests/test_contract_schemas.py` gives **230 passed**, 0 skipped
(218 before the verification fix round; the 12 added tests are contract mutations, §12). The
live-oracle test ran because the local build was present.

**Overall result.** All tests pass. The generator reproduces the naca456 program to ≤ 1×10⁻⁶ c,
after allowing for naca456's own x-location tolerance (§1). For the 6/6A thickness forms this is a
check of the algorithm and interpolation, not of the ψ/ε data, which were extracted from naca456
(§3, VD-10). The printed NACA tables
are missed at 36 thickness stations (29 R824, 7 R903) and 63 mean-line stations by more than the §7.1 tolerance
(§4). naca456 misses them by the same amounts (§3). These misses are recorded with their values,
not tolerated. They are pinned exactly in `tests/fixtures/airfoil/recorded_exceedances.json`.

## 0. Oracle and reference data

**naca456 (project-local test oracle).** The oracle is the public-domain PDAS naca456 package, built locally by
`scripts/build_naca456.sh` (a test oracle; its `epspsi.f90` is also the source of the 6/6A ψ/ε arrays in `_naca6_data`, so it is not independent of that data, see §3):

* Fresh directory under the git-ignored `.tools/`.
* Zip SHA-256 `327f9dae…62f2c9`, verified before unpacking.
* Only the program built from it is run.

Its outputs are recorded in `tests/fixtures/airfoil/naca456_oracle.json`, together with the
inputs and the zip hash. `test_recorded_oracle_output_is_reproduced_by_local_build`
(`@pytest.mark.oracle`) re-runs the build and compares the outputs to 1×10⁻¹⁰.

**Published tables.** These were transcribed by eye from page images and stored as fixtures with
the printed page, PDF page and PDF SHA-256:

* R824 thickness forms: 10 sections.
* R824 a-series mean lines: a = 0, 0.4, 0.5 and 1.0.
* R903 63A010, 64A010 and 64A210.
* R537 Table I.
* TM X-3069 PHEP63 and PHEP63A.

The PDFs are not committed. Each fixture records a single transcription; independent double
transcription is left to the verifier.

## 1. NACA 6/6A thickness vs naca456: `test_thickness_matches_naca456`, `test_oracle_thickness_summary_is_within_tolerance`

**Reference.** naca456 at identical stations. There are 24 cases: families 63–67 and 63A–65A at
t/c 0.06, 0.12 and 0.21.

The comparison uses the oracle's achieved t/c. naca456 sets t/c through a fitted polynomial scale
factor, so its achieved t/c differs from the request by up to 3.07×10⁻³ relative (64-006).

**Tolerance.** |Δy| ≤ 1×10⁻⁶ c, applied as min over |δ| ≤ 1×10⁻⁶ of |y(x+δ) − y_oracle|. The δ
allowance exists because naca456 locates each station with `SplineZero(…, TOL = 1e-6)` in x
(`nacax.f90`, `Thickness6`), so its ordinate belongs to a point within 1×10⁻⁶ of x. For
0.01 ≤ x ≤ 0.99 the test also applies the tolerance without any allowance.

**Result: pass.** Maximum |Δy| per family, with the station allowance:

| Family | 63 | 64 | 65 | 66 | 67 | 63A | 64A | 65A |
|---|---|---|---|---|---|---|---|---|
| max \|Δy\| (c) | 1.14e-8 | 1.39e-8 | 4.11e-9 | 3.59e-8 | 6.64e-9 | 6.35e-7 | 5.50e-7 | 7.17e-7 |

Without the allowance:

* For 0.01 ≤ x ≤ 0.99, the maximum is 2.15×10⁻⁷ c over all 24 cases (63-012).
* Over the whole chord, the maximum is 3.62×10⁻⁶ c (65A-012) and 3.07×10⁻⁶ c (63-012). Both are
  single stations at the nose, x ≤ 0.0005, where |dy/dx| > 1. There a 1×10⁻⁶ shift in x moves y
  by more than 1×10⁻⁶.

## 2. Cambered 6/6A sections vs naca456: `test_mean_line_matches_naca456`, `test_combined_section_matches_naca456`

**Tolerances.**

* Mean lines (printed at 1×10⁻⁸ per unit c_li from a run at 100× c_li): |Δy_c| ≤ 1×10⁻⁶ c and
  |Δ dy_c/dx| ≤ 1×10⁻⁶.
* Combined coordinates (printed F10.6): ≤ 1×10⁻⁶ + 5×10⁻⁷ (print half-unit) + |dy_t/dx|·1×10⁻⁶
  (station allowance).

**Result: pass.**

| Case | mean line max\|Δy\| | max\|Δslope\| | combined max\|Δx\| | max\|Δy\| |
|---|---|---|---|---|
| 63, a = 0.0, c_li 0.3 | 4.98e-9 | 5.04e-9 | 5.00e-7 | 6.00e-7 |
| 64, a = 1.0, c_li 0.2 | 4.95e-9 | 4.97e-9 | 4.98e-7 | 6.62e-7 |
| 65, a = 0.5, c_li 0.4 | 4.84e-9 | 4.93e-9 | 5.01e-7 | 6.44e-7 |
| 66, a = 0.8, c_li 0.6 | 4.94e-9 | 4.91e-9 | 5.46e-7 | 8.08e-7 |
| 67, a = 0.4, c_li 0.1 | 4.99e-9 | 4.95e-9 | 4.97e-7 | 5.30e-7 |
| 64A, 6M, c_li 0.2 | 4.96e-9 | 4.99e-9 | 5.33e-7 | 1.38e-6 |
| 65A, 6M, c_li 0.5 | 5.00e-9 | 5.17e-9 | 1.36e-6 | 3.39e-6 |
| 63A, 6M, c_li 0.3 | 4.99e-9 | 4.99e-9 | 4.98e-7 | 1.40e-6 |

The 6A combined values above 1.5×10⁻⁶ fall within the slope term of the station allowance near
the nose.

**Definitional difference (asserted, not tolerated).** For 0.86 < x < 0.874411, naca456
`MeanLine6M` already uses the straight line, while the listing rule ([NASA-TMX3284] A3270–A3420)
switches at 0.874411. There is one station in that interval:

* 64A: |Δy_c| = 1.22×10⁻⁴.
* 65A: 3.04×10⁻⁴.
* 63A: 1.83×10⁻⁴.

The test asserts that the oracle there equals its straight line, and that AeroForge equals the
scaled a = 0.8 curve.

## 3. naca456 at the published-table stations: `test_table_deviations_are_shared_by_the_independent_oracle`

AeroForge vs naca456 at the stations of the 12 published thickness tables, at matched t/c:

* Maximum 5.71×10⁻⁹ c (66-010).
* Zero for 7 of the 12 tables.

**Tolerance**: 1×10⁻⁶. **Pass.** The deviations in §4 are therefore shared by a separate
implementation of the same algorithm **using the same data**: the ψ/ε arrays in `_naca6_data` were
extracted from naca456's `epspsi.f90`. This agreement is not independent evidence for the data
(correction from verification VD-10; naca456 shares the ψ/ε data for 6/6A thickness and serves as an independent oracle only for mean lines, 4-digit-modified, 16-series, and reflexed forms). The independent evidence is:

* For the 63 and 63A arrays: the printed PHEP63 and PHEP63A listings in [NASA-TMX3069] (§6).
* For the 64–67 and 64A/65A arrays: the printed [NACA-R824]/[NACA-R903] ordinate tables, with the
  exceedances recorded in §4.
* The verifier's separate conformal-mapping oracle (different interpolation and iteration) agrees
  to ≤ 1.07×10⁻⁶ c on 63-012 and 63-018, built from the printed PHEP63 values, and on 64-010,
  built from the stored arrays (so for 64 it checks the mapping, not the data).

## 4. Published NACA tables: `test_published_table`, `test_recorded_exceedances_cover_exactly_the_checks`

**Tolerances (§7.1).**

* R824 thickness: 5×10⁻⁵ + 5×10⁻⁶ c.
* R903: 3.5×10⁻⁴ c for x < 0.05, and 5.5×10⁻⁵ c elsewhere, including x = 1.
* R824 mean lines: 1×10⁻⁵, one unit of the printed last digit, for y/c and slope.

**How misses are handled.** `test_published_table` requires every station within its tolerance
except the recorded ones. It requires the recorded ones to have exactly the recorded deviation
(±1×10⁻⁷).

| Check | n | max \|Δ\| | at x | stations over tolerance |
|---|---|---|---|---|
| R824 63₃-018 | 26 | 1.54e-4 | 0.025 | 2 (0.0125, 0.025) |
| R824 63₄-021 | 26 | 2.40e-4 | 0.025 | 11 (0.0075–0.025, 0.35–0.70) |
| R824 64-010 | 26 | 3.16e-5 | 0.40 | 0 |
| R824 64₁-012 | 26 | 4.01e-5 | 0.30 | 0 |
| R824 64₂-015 | 26 | 1.18e-4 | 0.40 | 8 (0.1, 0.3–0.7) |
| R824 65-008 | 26 | 9.52e-5 | 0.0125 | 4 (0.005–0.0125, 0.95) |
| R824 65-010 | 26 | 7.49e-5 | 0.0125 | 1 |
| R824 66-010 | 26 | 9.97e-5 | 0.65 | 2 (0.65, 0.70) |
| R824 66₁-012 | 26 | 9.59e-5 | 0.65 | 1 |
| R824 67,1-015 | 26 | 2.17e-5 | 0.005 | 0 |
| R903 63A010 | 26 | 2.10e-4 | 1.0 | 4 (0.05: 6.69e-5, 0.075: 6.19e-5, 0.65: 5.61e-5, 1.0: 2.10e-4) |
| R903 64A010 | 26 | 2.10e-4 | 1.0 | 1 (1.0) |
| R903 64A210 upper / lower | 26 / 26 | 2.10e-4 / 2.10e-4 | 1.0 | 1 / 1 (1.0) |
| R824 a = 0 y / slope | 26 / 25 | 4.84e-6 / 5.44e-6 | 0.65 / 0.0075 | 0 / 0 |
| R824 a = 0.4 y / slope | 26 / 25 | 5.01e-6 / 5.68e-6 | 0.70 / 0.075 | 0 / 0 |
| R824 a = 0.5 y / slope | 26 / 25 | 4.66e-5 / 2.56e-5 | 0.025 / 0.005 | 17 / 13 |
| R824 a = 1.0 y / slope | 26 / 24 | 2.22e-5 / 2.78e-5 | 0.35 / 0.005 | 13 / 20 |

The per-station values are in `recorded_exceedances.json` and in the report script output, §4.

**Analysis.**

1. **Shared by naca456.** naca456 misses the same stations by the same amounts at matched t/c,
   within 5.7×10⁻⁹ c (§3). The deviations therefore follow from the common ψ/ε data and mapping,
   not from this implementation. Because the data are common (§3), this does not show which of
   the data or the printed tables is wrong.
   * [NASA-TM4741] p. 11 limits its "generally within 5×10⁻⁵ chord" statement to about 25
     sections with t/c 0.06–0.15.
   * Seven of the ten R824 tables have misses. The three largest are on the t/c 0.21, 0.18 and
     0.15 sections (63₄-021, 63₃-018, 64₂-015).
   * The other four (65-008, 65-010, 66-010, 66₁-012) are inside TM-4741's range and miss by up
     to 9.97×10⁻⁵ c, about twice the stated accuracy. This is consistent with "generally". It is
     an open question for the verifier whether the published tables were faired by hand there.
2. **R903 at x = 1.0.** R903 prints y = 0.021 % c at the trailing edge, while both programs close
   the mapped contour at y = 0. This is the 6A region aft of 0.95 that TM-4741 calls "not
   useful"; a warning is attached to every 6A section.
3. **Mean-line tables.** The a = 0.5 and a = 1.0 ordinates are printed in steps of 0.005 % c.
   * `test_a1_table_ordinates_are_the_formula_rounded_to_the_printed_step`: the a = 1.0 table
     equals the corrected formula rounded to 0.005 % at **every** station (max difference
     8.9×10⁻¹⁶ %).
   * The a = 0.5 table does not: max difference 0.0050 %, i.e. one step. Its largest miss of
     4.66×10⁻⁵ c at x = 0.025 was re-read on the page image, and the transcription is correct.
   * The a = 0 and a = 0.4 tables (step 0.001 %) pass.
4. **R824 a = 1.0 at x = 0.5** (`test_r824_a1_table_value_at_mid_chord_is_the_rounded_formula`):
   the page image (printed p. 97, PDF p. 101) reads **5.515**. The formula gives 5.51589 %, which
   rounds to 5.515 at the table's 0.005 % step, so the printed value is not an erratum.
   * At x = 0.5 the a = 0 and a = 1 lines are equal: both are ln 2/(4π) = 5.51589 % for c_li = 1.
   * The a = 0 table, printed to 0.001 %, shows 5.516. That is the value the design doc's research
     read quoted.
   * Both printed values are correct roundings of the same number.
5. **LE radii** (mapping vs published, % c) are reported only. The published radii were
   hand-faired ([NASA-TM4741] p. 5):

   | Section | Mapping | Published |
   |---|---|---|
   | 63₃-018 | 1.954 | 2.12 |
   | 63₄-021 | 2.404 | 2.65 |
   | 64-010 | 0.704 | 0.72 |
   | 64₁-012 | 1.009 | 1.04 |
   | 64₂-015 | 1.559 | 1.59 |
   | 65-008 | 0.410 | 0.434 |
   | 65-010 | 0.627 | 0.687 |
   | 66-010 | 0.612 | 0.662 |
   | 66₁-012 | 0.875 | 0.952 |
   | 67,1-015 | 1.573 | 1.523 |
   | 63A010 | 0.728 | 0.742 |
   | 64A010 | 0.740 | 0.687 |

## 5. Errata evidence: `test_erratum_natural_log_in_a_series_mean_line`, `test_erratum_16_series_mean_line`, `test_erratum_reflexed_k2_over_k1_against_r537_table_i`

| Erratum | Corrected form vs table | Printed (misprinted) form vs table |
|---|---|---|
| TM-4741 p. 8: first logarithm printed log₂, a = 0 | ln: max \|Δy\| 4.84e-6 c | log₂: 6.48e-3 c |
| same, a = 0.4 | ln: 5.01e-6 c | log₂: 7.71e-3 c |
| TM-4741 p. 8: a = 1 / 16-series line printed `c_li/(4π)(1−x)² ln(1−x)` | listing form `−c_li/(4π)[(1−x)ln(1−x) + x ln x]`: 2.22e-5 c (the a = 1.0 table's 0.005 % rounding, §4) | 0.0691 c, with negative ordinates down to −0.0146 |

The ln-vs-log₂ comparison uses the R824 a = 0 and a = 0.4 tables. In the misprinted a = 1 form
the ordinates are negative, so the mean line has the wrong sign.

**Reflexed k₂/k₁.** R537 Table I prints the value ×10⁴. Using the printed (p, m), the two forms
give:

| Line | R537 Table I (×10⁴) | R537 p. 522 formula | TM-4741 p. 8 printed form |
|---|---|---|---|
| 221 | 7.64 | 7.6385 | 9.0645 |
| 231 | 67.70 | 67.6741 | 69.8092 |
| 241 | 303.0 | 303.0935 | 290.9183 |
| 251 | 1355 | 1355.4673 | 1100.1742 |

R537 lines 231 and 241 miss half a unit of the printed digit: 0.0259 and 0.0935 vs 0.005 and 0.05.
These are recorded in `R537_RECORDED_EXCEEDANCES`. The test shows that every printed value is
reproduced exactly by an m within the ±5×10⁻⁵ rounding of the printed m, so the misses are due to
the rounding of m in the table. The TM-4741 printed form cannot reproduce any row for any m in
that range. TM-4741's own tabulated k₂/k₁ agree with the R537 formula to their printed digits.

## 6. ψ/ε data lineage: `tests/test_airfoil_naca6_data.py`

* `_naca6_data` vs the TM X-3069 PHEP63 listing: 200 of 201 values are identical. Index 5
  differs: 0.00789 vs 0.00790.
* The printed φ column differs from iπ/200 by at most 5.98×10⁻⁵.
* PHEP63A, I = 1–87: agrees within 2×10⁻⁵.

All tests **pass**.

## 7. 4-digit-modified, 4-digit thickness and reflexed lines

**Defining conditions** (`test_four_modified_defining_conditions`, tolerance 1×10⁻¹²): **pass.**
The checks are y(m) = 0.1, y′(m) = 0, y″ continuous at m, y(1) = 0.002, the TE slope equal to d₁,
LE radius = a₀²/2, and TM-4741's R expression = 1/y″.

**16-series identity** (`test_sixteen_series_is_four_modified_45_plus_a1_line`, 1×10⁻¹²): **pass.**

**Reflexed-line conditions** (`test_reflexed_mean_line_conditions`): **pass.** The checks are:

* y(0) = y(1) = 0 and y′(p) = 0, to 1×10⁻¹².
* y and y′ continuous at m, to 1×10⁻¹⁵.
* y″ = k₁(x−m) and k₂(x−m) on the two parts, by central differences to 1×10⁻⁷ relative.

**naca456 comparison** (tolerance 1×10⁻⁶ c): **pass.**

| Case | oracle a₀ (TM-4741) | oracle d₁ (table) | like-for-like | with TM-4741 a₀/d₁ |
|---|---|---|---|---|
| I = 6, m = 0.4, t = 0.12 | 0.296904 (0.296900) | 0.313433 (0.315) | 5.66e-9 | 8.36e-5 |
| I = 4, m = 0.5, t = 0.12 | 0.197936 (0.197933) | 0.465836 (0.465) | 5.62e-9 | 3.72e-5 |
| I = 3, m = 0.3, t = 0.09 | 0.148452 (0.148450) | 0.235393 (0.234) | 6.29e-9 | 6.50e-5 |
| I = 9, m = 0.4, t = 0.06 | 0.445356 (0.514246) | 0.313433 (0.315) | 5.68e-9 | 1.85e-3 |
| I = 0, m = 0.5, t = 0.10 | 0 (0)¹ | 0.465836 (0.465) | 5.48e-9 | 3.10e-5 |
| I = 6, m = 0.2, t = 0.15 | 0.296904 (0.296900) | 0.199478 (0.200) | 5.42e-9 | 4.64e-5 |
| I = 6, m = 0.6, t = 0.21 | 0.296904 (0.296900) | 0.699826 (0.700) | 6.33e-9 | 2.41e-5 |

* ¹ The recovered a₀ for I = 0 is −1.8×10⁻⁸, rounding noise of the least-squares recovery
  (naca456's a₀ is linear in I). Since the VD-09 positivity check it is snapped to 0 (asserted
  |a₀| < 10⁻⁶), which moved this like-for-like value from 5.86e-9 to 5.48e-9.
* "Like-for-like" uses the oracle's own a₀ and d₁, recovered by least squares from its output
  (`test_four_modified_matches_naca456_with_its_a0_d1`).
* The "with TM-4741" column is recorded, not tolerated
  (`test_naca456_four_modified_definitions_differ_as_recorded`). It shows how naca456's
  definitions differ from TM-4741's: a₀ is linear in I, including I = 9, and d₁ is a polynomial
  fit. AeroForge follows TM-4741.
* 4-digit thickness vs naca456: 4.99×10⁻⁹ (t 0.06), 4.98×10⁻⁹ (0.12), 4.99×10⁻⁹ (0.21).
* Reflexed lines 221, 231, 241, 251 and 331 vs naca456: y ≤ 5.00×10⁻⁹, slope ≤ 5.00×10⁻⁹.

## 8. CST, PARSEC, B-spline

| Check | Tolerance | Result |
|---|---|---|
| CST weights recovered from exact CST data, 9 cases (`test_cst_weights_recovered`) | 1×10⁻¹⁰ (§7.1) | 2.75e-14, **pass** |
| CST basis condition number, n = 4 / 8 / 12 | reported | 20.4 / 300 / 4510 |
| CST fit to analytic 0012-64 thickness, max residual for n = 2/4/6/8/10 | monotone decrease | 1.59e-3 / 5.26e-4 / 2.97e-4 / 1.86e-4 / 1.27e-4, **pass** |
| CST R_LE = S(0)²/2 and TE slope (`test_cst_leading_edge_radius_and_te_slope`) | 1×10⁻⁵ rel / 1×10⁻⁶ | **pass** |
| PARSEC parameter recovery, upper / lower | 1×10⁻¹⁰ | 2.05e-15 / 4.88e-15, **pass** |
| PARSEC coefficient recovery by fit, upper / lower | 1×10⁻¹⁰ | 5.82e-14 / 3.77e-15, **pass** |
| B-spline control-point recovery | 1×10⁻¹⁰ | 5.55e-17, **pass** |
| Bernstein and B-spline partition of unity, local support, class-function limits | 1×10⁻¹² | **pass** |

## 9. Numerical-error records and cost

| Section | thickness_ratio | ordinate | ordinate_data_rounding_bound |
|---|---|---|---|
| 64-010 | 1.78e-13 | 1.32e-7 | 1.19e-6 |
| 63-018 | 1.50e-13 | 3.72e-7 | 3.88e-6 |
| 65-021 | 2.76e-13 | 5.35e-7 | 3.64e-6 |
| 64A010 | 2.02e-14 | 2.17e-7 | 2.09e-6 |
| 66-006 | 1.89e-13 | 9.05e-8 | 1.02e-6 |

The columns are defined in the module doc, `docs/modules/airfoil-geometry.md` §2.5.

* 64-010: k = 0.475177. The iteration took 8 iterations to 1×10⁻¹²; the TM-4741 0.01 % criterion
  is met at iteration 4. x_max = 0.37714.
* Cost: 10.0 ms and 21.5 ms per uncached section in two runs.
* The 6A switch is at x = 0.874411. The ordinate jump there is 5.908×10⁻⁴ for c_li = 1.

## 10. Invariants: `test_symmetric_section_invariants`, `test_camber_combination_invariants`, `test_mean_line_linear_in_design_lift_and_closed`, `test_thickness_scales_monotonically_and_ordinates_are_smooth`, `test_zero_design_lift_is_finite_and_symmetric`

All **pass**, at 1×10⁻¹² unless stated in the test. The checked invariants are:

* Symmetric sections: lower = −upper exactly, zero at the LE and TE, positive between them, and
  maximum thickness equal to the requested t/c.
* Cambered sections: the midpoint of the upper and lower points lies on the mean line, and the
  half-distance between them equals y_t.
* Mean lines: ordinates are linear in c_li and close at both ends. The slope matches central
  differences to 1×10⁻⁸.
* Thickness: ordinates increase strictly with t/c (0.06 to 0.21). Third differences on a
  uniform 401-point grid stay below 1×10⁻⁵, so the ψ/ε interpolation adds no wiggles.
* c_li = 0 gives a finite, symmetric section with no NaN.

## 11. Contracts (T22-02): `tests/test_contract_schemas.py`

47 tests **pass** (35 before the verification fix round; §12 lists the 12 added). They cover:

* Schema validity under JSON Schema 2020-12.
* The valid examples.
* Rejection of each invalid variant.
* JSON round-trips that preserve null for failed points.
* `definition_hash` as the SHA-256 of canonical JSON.

## What a verifier should re-check

* Transcribe the fixture tables a second time from the page images (independent double transcription). The PDF SHA-256 of
  each source is in the fixture and in `SOURCES.md`.
* The R824 a = 1.0 value at x = 0.5 (printed p. 97).
* The a = 0.5 table deviations (§4.3).
* Rebuild naca456 with `scripts/build_naca456.sh` and run `uv run pytest -m oracle`.

## 12. Implementer resolution of verification

The verification report (`validation/reports/airfoil-families-verification.md`, merged at
b95fe2a) found no defect in the geometry, errata choices or oracle agreement. It raised ten input
and limit defects. All ten are resolved. Every strict xfail the verifier wrote now passes, and
only its marker was removed: 4 in `verify_airfoil_families_properties.py` and 10 in
`verify_airfoil_families_contracts.py`, 22 test cases in all with parametrisation. Tolerances
were not changed.

| ID | Severity | Fix | Tests |
|---|---|---|---|
| VD-01 | Major | Cambered 16-series TE: the thickness direction is blended linearly from the mean-line normal to the chord normal over the last L of chord. L is the smallest y_t(1)·1.1^k for which both surfaces' x is strictly increasing (analytic check on a dense grid); L = 1.00–1.95·y_t(1), at most 0.0076 c. TE points (1, ±y_t(1)). This is an AeroForge convention, labelled as such: TM-4741 p. 9 gives no end rule, the TM X-3284 listing (label 330) lays the thickness along the chord, and naca456 lays it perpendicular only at x = 1. Ahead of 1 − L the section is bit-identical to the normal combination. Largest point shift 2.4×10⁻⁴ c (16-212) to 3.3×10⁻³ c (t 0.39, c_li 1.5) — **superseded in round 2 (§13)**: those were values at 1000 and 200 cosine intervals with x = 1 excluded (VD-12), the weight is now C2 (VD-11) and L is bisected. Module doc §3.1, §8.6. | Verifier xfail now passes; `test_A5_1_cambered_sixteen_series_te_measured` records the resolution; fuzz 669 → 2000 ok. Regression `test_airfoil_verification_fixes.py`: 6 t/c × 7 c_li × 6 station counts (20–1000), monotone x, TE position, unchanged midpoint and half-thickness |
| VD-02 | Major | `mean_lines_combined`: the end slopes are the analytic limits of the summed lines, +∞·sign(Σc₀) at x = 0 and −∞·sign(Σc₁) at x = 1, or the finite part when the logarithmic coefficients cancel (relative 1×10⁻¹²). End ordinates are the finite closed form (0). Module doc §2.2. | Verifier xfails pass; naca6 fuzz 1708 → 2000 ok; random 240 → 300 ok. Regression: 7 opposite-sign combinations finite with end |y| ≤ 1×10⁻¹²; same-sign sums bit-identical |
| VD-03 | Major | `require_finite` in every generator and fit entry point, and in explicit station arrays. Schemas: a `$defs/finite` guard applied at each root rejects NaN and ±Infinity tokens (bounds ±1.7976931348623157×10³⁰⁸ plus a `not {minimum 1, maximum 0}` clause that only NaN satisfies). Canonical JSON uses `allow_nan=False`. Contract docs updated. | Verifier xfails pass; schema substitutions accepted 284/342 → 0/342 and 169/177 → 0/177. Regression: 25 non-finite calls raise; 5 new contract mutations; large finite numbers still accepted |
| VD-09 | Major | `four_digit_modified` checks positivity of each polynomial on its own interval from its real roots and raises `ValueError` ("crosses zero", with x_max, d₁, a₀, location and minimum). Positivity, not "no curvature reversal", because a strict curvature rule would reject TM-4741's own tabulated I = 9 forms at m = 0.5 and 0.6. | Verifier xfail passes; the four recorded negative minima now raise; 400 random explicit-d₁ forms either raise or have min ≥ 0. Regression: every tabulated I = 0–9, m = 0.2–0.6 form passes |
| VD-04 | Minor | Reflexed TT must give 0 < t/c < 0.4 (01–39), in code and in the schema pattern. | Verifier xfails pass; 2 contract mutations (23100, 23145) |
| VD-08 | Minor | Schema: `le_index` ∈ [0, 8] ∪ {9}; `x_max` restricted to the d₁ table unless `d1` is given; B-spline `control` needs at least degree + 1 items. `naca4_modified_section` takes keyword `a0` and `d1`. | The verifier's 6 mismatch cases are now schema-invalid and rejected by code (test rewritten to assert agreement, below); 3 contract mutations; regression for `a0`/`d1` |
| VD-05 | Note | Every cambered 6A section carries a warning stating the ordinate step, +5.908×10⁻⁴·c_li (`SIX_A_ORDINATE_STEP`), for its c_li. | Regression: step constant equals the measured jump; warning text |
| VD-06 | Note | `monotonicity_warnings` adds a warning with the largest reversal when a surface's x fails to increase aft of x/c = 0.05. Geometry is unchanged. Standard cambered 6A sections trigger it only at fine spacing (1000 intervals: 3.8×10⁻⁷ to 1.78×10⁻⁶ c overshoot of x = 1); 65A t 0.39 c_li 1.5 at 120 intervals: 1.66×10⁻⁴ c. | The verifier's reflexed extreme test is renamed `..._with_warning`; it and the 65A extreme test assert the warning; regression records the 6A fine-spacing overshoot |
| VD-07 | Doc | The `mean_line_6a_modified` docstring and module doc §2.2 now cite the listing's own latch (`IF6XA`, A3420, and A3170), TM X-3284 printed pp. 20–21. | — |
| VD-10 | Doc | Oracle-independence record amended; §0, §3 and §4.1 of this report and module doc §2.1, §8.2 corrected: naca456 shares the ψ/ε data, so its 6/6A thickness agreement checks algorithm and interpolation only. | — |

**Verifier tests that were changed beyond removing a marker.** In each case the measured values
before the fix are kept in a comment next to the new ones.

* `test_A6_2_schema_valid_params_that_the_code_rejects`: it asserted that schema-valid parameters
  generate. After VD-08 six of the seven inputs are schema-invalid, so it now asserts that the
  schema and the code agree (both accept or both reject); the seventh (VD-02) now generates.
* `test_A6_2_random_schema_valid_params` counts draws the tightened schema rejects as
  `schema_invalid` and asserts the code rejects each of them too. Recorded (seed 20261210, 300
  draws): naca4_modified 162 schema_invalid / 101 ok / 37 value_error (was 162 value_error / 138
  ok); naca5_reflexed 181 schema_invalid / 119 ok (was 300 ok); naca6 300 ok (was 240 / 60
  non-finite); bspline 173 schema_invalid / 127 ok (was 173 value_error / 127 ok). The 37
  value_errors are all explicit-d₁ forms that cross zero (VD-09), which the schema cannot express.
* The VD-09 measured test now expects the error and parses the reported minima (−0.0162,
  −0.0217, −0.0415, −0.0795, as the verifier measured).
* `test_A5_3_extreme_reflexed_sections_are_non_monotone_without_warning` became
  `..._with_warning`; the 65A extreme case also asserts the warning.
* `test_four_modified_matches_naca456_with_its_a0_d1` and the report script snap
  naca456's recovered I = 0 a₀ (−1.8×10⁻⁸, rounding noise) to 0 after asserting |a₀| < 10⁻⁶,
  because the VD-09 check rightly rejects a negative a₀ (§7 table, footnote).

**Test counts after the fix round** (`uv run pytest -q <files>`):

* Implementer suites (`test_airfoil_naca6`, `_naca6_data`, `_families`, `test_contract_schemas`):
  230 passed (was 218).
* Verifier suites (`verify_airfoil_families_{oracle,properties,contracts}`): 216 passed, 0 xfailed
  (was 194 passed, 22 xfailed). The one warning is a SciPy `IntegrationWarning` inside the
  verifier's own quadrature oracle, unchanged.
* `tests/test_airfoil_verification_fixes.py` (new): 93 passed.

**Report numbers.** The report script output was compared before and after the fix round. Only
the I = 0 like-for-like value (5.86e-9 → 5.48e-9, footnote in §7) and the timing changed.

## 13. Implementer resolution of round-2 verification

The round-2 re-check (`validation/reports/airfoil-families-verification.md` Part C, merged at
6ccda97) confirmed VD-01 to VD-10 fixed and raised five Minors, VD-11 to VD-15. All five are
addressed. Five of the six strict xfails now pass, and only their markers were removed. The sixth
(R1.8, TE angle within 10 % of 16-012) still fails and stays a strict xfail with an updated reason:
its target cannot be met by any convention without a rotation-rate term (below). No tolerance was
changed.

### 13.1 VD-11: C2 blend weight, per-section minimal L

*Superseded in part by §14.1 (round 3): the 16-series TE blend now uses option B, L = max(L_min, y_t(1)). The
weight, the derivation of L_min and the corner results below still hold; the L and TE-angle
figures quoted for 16-212 and 16-512 are round-2 values.*

The blend is now `θ = w(s)·arctan(dy_c/dx)` with the quintic smootherstep
`w = 10s³ − 15s⁴ + 6s⁵`, s = (1 − x)/L. Slope and curvature are continuous at x = 1 − L. The C1
smoothstep that the verifier suggested was measured too. It removes the corner but leaves a
curvature jump of about y_t·6|δ|/L² (≈ 550 c⁻¹ on 16-212), so the C2 weight was chosen.

L is the smallest length with dx_surface/dx ≥ 10⁻³ on both surfaces for x ≥ 0.05, by bisection
per section on the analytic derivatives (module doc §3.1). The 10⁻³ margin keeps x strictly
increasing in floating point. Over 96 sections (t/c 0.001–0.3999, 0.01 ≤ |c_li| ≤ 1.5):
* the criterion holds at 60 lengths from L to 0.5 c;
* it fails at L·(1 − 10⁻⁶).

So the bisection returns the minimum.

Before (round 1: linear weight, L the smallest y_t(1)·1.1^k) and after, for t/c = 0.12. The data
are copied from a script that imports the round-1 module from f525fdf next to the current one.
* Corner: one-sided difference of the code's coordinates at x = 1 − L, h = 10⁻⁷ (and 10⁻⁸),
  upper/lower.
* TE angle: last-panel included angle at 20 / 100 / 200 / 1000 cosine intervals (16-012:
  30.91 / 31.17 / 31.18 / 31.18°).
* Displacement: from the exact normal combination, over 1000 cosine intervals plus 20 001 stations
  log-spaced to 1 − x = 10⁻¹⁶.

| | 16-212 before | 16-212 after | 16-512 before | 16-512 after |
|---|---|---|---|---|
| L (c) | 1.2×10⁻³ | 3.100×10⁻⁴ | 1.2×10⁻³ | 7.216×10⁻⁴ |
| corner at 1 − L, h = 10⁻⁷ (deg) | 2.1925 / 1.8348 | < 10⁻⁴ / < 10⁻⁴ | 5.9764 / 3.8443 | 2×10⁻⁴ / 2×10⁻⁴ |
| same, h = 10⁻⁸ (deg) | 2.1925 / 1.8348 | < 10⁻⁴ | 5.9761 / 3.8443 | < 10⁻⁴ |
| TE angle (deg) | 30.87 / 32.74 / 33.32 / 34.85 | 30.87 / 49.80 / 33.72 / 29.89 | 30.63 / 39.54 / 41.97 / 47.20 | 30.63 / 40.70 / 28.24 / 24.43 |
| TE angle vs 16-012 | −0.1 / +5.0 / +6.9 / +11.8 % | −0.1 / +59.8 / +8.2 / −4.1 % | −0.9 / +26.8 / +34.6 / +51.4 % | −0.9 / +30.6 / −9.4 / −21.6 % |
| max displacement, at x = 1 (√2·y_t(1)) | 1.697×10⁻³ | 1.697×10⁻³ | 1.697×10⁻³ | 1.697×10⁻³ |
| sup over x < 1 | 6.275×10⁻⁴ | 6.275×10⁻⁴ | 1.120×10⁻³ | 1.120×10⁻³ |
| max at 1000 cosine intervals, x < 1 | 2.424×10⁻⁴ | 2.429×10⁻⁴ | 5.634×10⁻⁴ | 5.645×10⁻⁴ |

A corner is a jump that does not shrink with h. Round 1's did not (2.1925° at both h); round 2's
residual falls in proportion to h. `test_vd11_no_corner_at_blend_start` checks this on 18
sections.

**TE angle: what can be bounded, and the trade-off.**

1. *The fine-spacing shrinkage belongs to the mean line, not the blend.* The a = 1 line's slope
   diverges at x = 1 (−0.55 averaged over the last panel of 16-512 at 1000 intervals). The panel
   chord therefore shears the thickness wedge. No thickness direction held constant over the
   last panel gives more than 27.435° (−12.0 %) there
   (`test_vd11_te_angle_ceiling_of_any_constant_direction`). The verifier's 10 % target (R1.8)
   is reachable only through the blend's rotation rate, which is what opened round 1's angle to
   +51 %. R1.8 therefore stays a strict xfail.
2. *The coarse-spacing excursion comes from choosing the minimal L.* With L = 3.1×10⁻⁴ c, the last
   panel at 100 intervals (2.5×10⁻⁴ c) spans the whole blend: 16-212 +59.8 %. The orchestrator
   specified the smallest monotone L. The alternative is a floor L ≥ y_t(1). Measured with the
   same C2 weight, it gives 16-212 31.16 / 30.46 / 29.88° (−0.0 / −2.3 / −4.2 %) and 16-512
   31.04 / 27.15 / 24.43° at 100 / 200 / 1000 intervals. The cost is a blend about 4 times longer
   for 16-212. It is a one-line change in `sixteen_te_blend_length` if the owner prefers it.

Bounds at the station counts measured (20, 100, 200 and 1000 cosine intervals), against 16-012: 16-212 −4.1 % to +59.8 %;
16-512 −21.6 % to +30.6 %.

### 13.2 VD-12: displacement figures

The documented figures are now the true maxima. The largest displacement is at x = 1 itself:
√2·y_t(1), 1.70×10⁻³ c at t/c 0.12 and 5.52×10⁻³ c at t/c 0.39. Over x < 1 the supremum is
approached where w → 0, so it does not depend on the weight or on L: 6.28×10⁻⁴ c (16-212),
1.12×10⁻³ c (16-512), 4.86×10⁻³ c (t/c 0.39, c_li 1.5). §12's figures were values at particular
station sets.

`test_vd12_largest_displacement_is_sqrt2_te_half_thickness_at_x1` checks that the maximum is at
x = 1 and equals √2·y_t(1) to 10⁻¹², on 20 sections. Module doc §3.1 and §8 item 6 were
corrected.

### 13.3 VD-13: only `ValueError`

* `require_finite` converts conversion failures (`OverflowError` for int 10⁴⁰⁰, `Decimal('sNaN')`,
  strings, objects) to `ValueError`.
* The three cached functions use `finite_cache`. It checks the arguments and their hashability
  before the `lru_cache` lookup, and keeps `cache_clear` and `__wrapped__`.
* The 4-digit-modified solve converts `ZeroDivisionError` and overflow for x_max near 0 or 1 to
  `ValueError`.
* Integer station counts are limited to [2, 10⁷] (memory guard).
* Family and designation arguments must be strings, and `mean_lines` must be a sequence of pairs.

`test_vd13_invalid_input_raises_value_error_only` covers 21 routes.

### 13.4 VD-14: PARSEC

Bounds are in the schema, as preferred:
* x_crest ∈ [0.05, 0.95]
* z_crest and z_te ∈ [−1, 1]
* le_radius ∈ [0, 0.5]
* slope_te ∈ [−10, 10]
* curvature_crest ∈ [−1000, 1000]

Each bound has its reason in the schema description and module doc §5. Finiteness is derived, not
assumed. Each ordinate is linear in the parameters, so over the box |s| ≤ Σ|g_i|·B_i = 4.25×10⁴ c
(at x_crest = 0.95, 1801 crest positions). At x_crest = 0.01 a unit change of one parameter can
move an ordinate by 4.895×10⁵ c, which is why the crest bound is 0.05. (Round 2 printed 1.2×10⁷ c
here, the value at x_crest ≈ 0.004; corrected in round 3, VD-17, §14.)

The code also raises `ValueError` if coefficients or ordinates overflow. It still accepts
0 < x_crest < 1, so the schema is the stricter side; the contract tests record this.

### 13.5 VD-15: 16-series design lift

The schema bounds `naca16.cl_i` to [−1.5, 1.5]:
* This is the range over which the blend is measured and documented (L ≤ 0.0122 c).
* It contains every designation `naca_modified("16-LTT")` parses (c_li ≤ 0.9).

Both edges were tested:
* at the schema: ±1.5 valid, one ulp beyond invalid;
* in the code: t/c ∈ {10⁻⁶, 0.02, 0.12, 0.4⁻} × c_li = ±1.5, monotone and warning-free at
  20 / 100 / 1000 intervals.

The generator still accepts larger |c_li| while a monotone blend with L ≤ 0.5 exists. The limits
were re-measured with the new blend: 16.1 (t/c 0.39), 52.3 (0.12), 315 (0.02).

### 13.6 Primary-listing check record (64-family ε array)

> *PR #35, round-2 verification.* The 64-family ε array is also checked
> against a primary listing. The verifier transcribed TM X-3069 PHEP64 (PDF p. 43, printed p. 39),
> ε for I = 1–50: 39 entries equal the stored values and 11 differ by one unit of the last
> printed digit. Re-gridding the printed (φ, ε) onto iπ/200 reproduces all 50. The 64 ψ array and
> the 65–67 and 64A/65A arrays remain without a printed check; PHEP65A (PDF p. 48) is available
> for a later transcription.

### 13.7 Verifier tests changed beyond removing a marker

The round-1 values are kept in comments next to each re-pinned value.

**`tests/verify_airfoil_families_r2_te16.py`**
* The helper `_w` (new) re-implements the documented C2 weight.
* `_one_sided_tangents` and `_min_xprime` use `_w` instead of the linear weight.
* `test_R1_7_blend_is_c1_within_one_degree_on_16_212` also checks one-sided differences of the
  code's own coordinates. Without that, a corrected helper alone would make the test pass.
* Re-pinned: `KINK_RECORDED` (now 0), `TE_ANGLE`, `SHIFT_COSINE`, `L_RATIO` (now 0.998–0.999),
  `BELOW_FLOOR` (now 1.0).
* The ladder assertions were removed from `test_R1_5_blend_length_against_infimum`, since L is
  bisected.
* `test_R1_4_documented_displacement_bounds_hold` held the round-1 figures (2.4×10⁻⁴, 3.3×10⁻³),
  which VD-12 says were wrong. It now checks the corrected figures, both the sup over x < 1 and the
  maximum including x = 1, with the same 5 % slack.
* The R1.8 xfail reason was updated to the post-fix measurements.

**`tests/verify_airfoil_families_r2_limits.py`**
* `test_R3_1_signalling_nan_decimal_measured`, `test_R3_2_huge_int_measured` and
  `OVERFLOW_RECORDED` were re-pinned to `ValueError`.

**`tests/verify_airfoil_families_r2_contracts.py`**
* `test_R5_2_schema_valid_naca16_generates` drew (t 0.39, c_li 20), which is now schema-invalid.
  It now asserts schema/code agreement at that point and at both edges of the new bound.
* In the property test, naca16 |c_li| > 1.5 and PARSEC x_crest outside [0.05, 0.95] are allowed
  as "schema stricter than code".
* Re-pinned: naca16 {(T, ok) 1155, (F, ok) 516, (F, value_error) 1329} (was 1671 / 851 / 478);
  PARSEC {(T, ok) 1570, (F, ok) 422, (F, value_error) 1008} (was 1992 / — / 1008); the blend
  lengths at t 0.39 (0.0115 / 0.019 / 0.0912, was 0.0076 / 0.0122 / 0.0511).

**Round-1 files**
* `tests/verify_airfoil_families_contracts.py`: the PARSEC agreement case moved from x_crest
  10⁻³ / 0.999 to the new bounds 0.05 / 0.95. The random test allows PARSEC
  `schema_invalid_code_ok` (43 of 300).
* `tests/verify_airfoil_families_properties.py`: the 16-212 L was re-pinned to 3.100×10⁻⁴ (was
  0.0012).

### 13.8 Test counts after round 2

* Implementer suites (`test_airfoil_naca6`, `_naca6_data`, `_families`, `test_contract_schemas`):
  240 passed (was 230; 10 new schema-edge mutations).
* `tests/test_airfoil_verification_fixes.py`: 168 passed (was 93).
* Round-1 verifier suites: 216 passed.
* Round-2 verifier suites: 122 passed, 1 xfailed (R1.8). Before this round they gave 117 passed,
  6 xfailed.
* The report script output is unchanged apart from timing.

## 14. Implementer resolution of round-3 verification

The round-3 re-check (`validation/reports/airfoil-families-verification.md` Part D, merged at
42eef32) confirmed VD-11, VD-12, VD-14 and VD-15 fixed and VD-13 fixed for its 21 routes. It
raised three Minors, VD-16 to VD-18, and recommended option B for the 16-series TE, which was
adopted (L = max(L_min, y_t(1)), keeping the trailing edge at x = 1; option C is documented as an
alternative). All three defects are fixed. Their 15 strict xfails now pass (VD-16 ×13, VD-17,
VD-18) and their markers were removed; R1.8 stays a strict xfail as a documented limitation
(§14.1). No tolerance was loosened; every re-pinned value is listed in §14.4 with the old value.

### 14.1 VD-18 (option B): L = max(L_min, y_t(1))

`sixteen_te_blend_length(t, c_li)` now returns the smallest length ≥ y_t(1) that meets the
monotonicity criterion: y_t(1) itself when it passes, otherwise the length is doubled from y_t(1)
and bisected exactly as before. The old bisection is kept, unchanged, as
`sixteen_te_min_monotone_length` (L_min). Because every length above L_min also passes (verifier
R11.4: 300 lengths on each of 40 sections), the result equals max(L_min, y_t(1)); the tests check
the equality exactly on 88 sections (t/c 0.001–0.4⁻ × c_li ±0.01…±1.5). The floor binds for
|c_li| up to 0.66 (t/c 0.001), 0.85 (0.02), 0.88 (0.12) and 0.71 (0.39), measured by bisection on
|c_li|; above that L = L_min, bit for bit as in round 2.

Measured at t/c 0.12 (16-012 reference 30.910 / 31.167 / 31.176 / 31.178° at 20 / 100 / 200 /
1000 cosine intervals):

| | 16-212 round 2 | 16-212 round 3 | 16-512 round 2 | 16-512 round 3 |
|---|---|---|---|---|
| L (c) | 3.100×10⁻⁴ (L_min) | 1.2×10⁻³ (y_t(1)) | 7.216×10⁻⁴ (L_min) | 1.2×10⁻³ (y_t(1)) |
| Corner at 1 − L, h = 10⁻⁷ / 10⁻⁸ (°) | < 10⁻⁴ | 5.9×10⁻⁵ / 6.0×10⁻⁶ | 2×10⁻⁴ / < 10⁻⁴ | 1.4×10⁻⁴ / 1.4×10⁻⁵ |
| TE angle at 20 / 100 / 200 / 1000 (°) | 30.866 / 49.804 / 33.719 / 29.889 | 30.866 / 31.162 / 30.455 / 29.880 | 30.634 / 40.697 / 28.240 / 24.431 | 30.634 / 31.038 / 27.150 / 24.427 |
| vs 16-012 | −0.1 / +59.8 / +8.2 / −4.1 % | −0.1 / −0.0 / −2.3 / −4.2 % | −0.9 / +30.6 / −9.4 / −21.6 % | −0.9 / −0.4 / −12.9 / −21.7 % |
| vs 16-012 at the XFOIL counts 60–299 | up to +59.8 % | +4.2 … −2.8 % | up to +30.6 % | +23.6 … −15.6 % |
| Max displacement (√2·y_t(1), x = 1) | 1.697×10⁻³ | 1.697×10⁻³ | 1.697×10⁻³ | 1.697×10⁻³ |
| Max over representable x < 1 | 6.275×10⁻⁴ | 6.275×10⁻⁴ | 1.120×10⁻³ | 1.120×10⁻³ |
| At 1000 cosine intervals, x < 1 | 2.429×10⁻⁴ | 2.429×10⁻⁴ | 5.645×10⁻⁴ | 5.645×10⁻⁴ |

The corner is the largest one-sided tangent difference across x = 1 − L on either surface
(`_corner` in `tests/test_airfoil_verification_fixes.py`); it falls tenfold with h, so it is the
O(h) curvature term, not a corner. The largest L over the schema domain is unchanged at 0.0122 c
(t/c → 0.4, |c_li| = 1.5, where L_min > y_t(1)), and the displacement maxima do not depend on L
(§13.2).

**Known limitation (R1.8 residual).** 16-512 at fine spacing stays outside 10 % of 16-012
(−12.9 % at 200 intervals, −15.6 % at 299, −21.7 % at 1000). No thickness direction held constant
over the last panel exceeds 27.44° (−12 %) there (§13.1), so this is a property of the a = 1 line's
diverging slope, not of the blend length. The verifier's
`test_R1_8_te_angle_within_ten_percent_of_uncambered` remains a strict xfail with this reason.

**Option C (not adopted).** [NACA-TN1546] Table II prints a finite a = 1 end slope (±0.62234·c_li).
Limiting the TE slope to it gave the smallest `PANE` spreads in the verifier's XFOIL study and no
failures, but moves the TE points off x = 1 (16-212: 1 ± 1.48×10⁻⁴). It is documented in module
doc §3.1 as an alternative with a published basis.

### 14.2 VD-16: one shared validation routine

`types.finite_array(name, value)` is now the only numeric check. `require_finite` (arrays),
`require_scalar` (scalars; rejects sequences), `require_int` (counts in [minimum, MAX_COUNT]) and
`finite_cache(maxsize, scalars=...)` (before the `lru_cache` lookup) all call it; `given(...)`
drops optional parameters left at `None`. It rejects `None`, strings (numeric ones included),
bytes, bools, complex values, unconvertible values (`10**400`, `Decimal('sNaN')`, objects, ragged
sequences) and non-finite values, each with a `ValueError` that names the parameter. Every public
generator, mean-line, basis and fit function in `aeroforge.airfoil` now validates through it before
using its inputs (the mean-line helpers used to convert x first). Two further defects of the same
kind were found while writing the tests and fixed: `parsec.basis(x, derivative=10**400)` looped for
ever (now `require_int` caps counts at 10⁴), and an explicit-array station count message did not
name `stations`.

Results: the verifier's matrix (22 routes × 11 values = 242 probes) has 0 leaks (was 65), and its
13 named cases raise `ValueError`. The implementer's own matrix
(`test_vd16_every_invalid_numeric_input_raises_value_error_naming_it`: 56 parameter slots × 15–17
values, 872 cases) also checks that the message names the parameter. Valid
`Decimal`, `Fraction`, NumPy-scalar and 0-d-array inputs give the same sections as floats.

### 14.3 VD-17: PARSEC sensitivity

Module doc §5 and the schema's `x_crest` description now give the measured sensitivity: the
largest |∂s/∂p_i| over x is the z_crest entry, 4.895×10⁵ c per unit at x_crest = 0.01 (round 2
printed 1.2×10⁷ c, the value at x_crest ≈ 0.004). The doc states the derivation (g = basis(x)·M⁻¹)
and a table: 1.239×10⁷ (0.004), 4.895×10⁵ (0.01), 1.481×10³ (0.05), 1.44 (0.3), 1.621×10⁴ (0.95).
`test_vd17_parsec_sensitivity_to_the_crest_position` pins them to 10⁻³ and checks the code's own
`ParsecSurface` difference at 0.01; the verifier's `_unit_sensitivity` gives the same 4.8953×10⁵.

### 14.4 Tests re-pinned or retargeted (old → new, reason)

Tolerances are unchanged unless stated; none was loosened.

**`tests/test_airfoil_verification_fixes.py`**
* `test_vd01_cambered_sixteen_series_monotone_with_te_across_the_chord`: asserted that L is the
  bisected minimum; now asserts L == max(L_min, y_t(1)) exactly, the bisection property on L_min,
  and the criterion at L (stricter).
* `TE_ANGLE_R2` → `TE_ANGLE_R3` (abs 10⁻³): 16-212 at 100 / 200 / 1000 intervals 49.804 / 33.719 /
  29.889 → 31.162 / 30.455 / 29.880°; 16-512 40.697 / 28.240 / 24.431 → 31.038 / 27.150 /
  24.427°. 20 intervals unchanged. Reason: L changed to max(L_min, y_t(1)).

**`tests/verify_airfoil_families_properties.py`**
* `test_A5_1_cambered_sixteen_series_te_measured`: L of 16-212 3.100008×10⁻⁴ (rel 10⁻⁶) →
  y_t(1) = 0.0012 (rel 10⁻¹⁵); L_min still pinned at 3.100008×10⁻⁴ (rel 10⁻⁶).

**`tests/verify_airfoil_families_r2_te16.py`**
* `SHIFT_COSINE` 16-212 at 200 intervals: 1.7552×10⁻⁴ → 1.8590×10⁻⁴ (rel 10⁻⁴); the station at
  1 − x = 6.2×10⁻⁵ now lies deeper in the longer blend. The other three values are unchanged.
* `test_R1_5_blend_length_against_infimum`: now measures `sixteen_te_min_monotone_length` (the
  bisected minimum it was written for); `L_RATIO` unchanged; adds L == max(L_min, y_t(1)).
* `TE_ANGLE` 16-212 / 16-512 rows: as `TE_ANGLE_R3` above (abs 10⁻³).
* `test_R1_8_te_angle_within_ten_percent_of_uncambered`: strict xfail kept; reason updated to the
  round-3 figures.

**`tests/verify_airfoil_families_r3_te16.py`**
* `test_R11_3_…` and `test_R11_4_…`: measure `sixteen_te_min_monotone_length` (same values as
  round 2's `sixteen_te_blend_length`); R11.3 adds L == max(L_min, y_t(1)).
* `test_R11_7_te_angles_reproduced`: the code is now checked against `TE_B` (option B) and option
  A (`TE_A`) is reproduced by the verifier's own implementation at L_min; `TE_B` gains the
  20-interval values 30.87 / 30.63° (equal to `TE_A`: the second-last station lies ahead of both
  blends). Tolerance ±0.01° unchanged.
* `test_VD18_16_212_te_angle_stable_over_xfoil_station_counts`: strict xfail marker removed.
* `test_VD18_floor_option_meets_it_on_16_212`: takes L_min from `sixteen_te_min_monotone_length`.

**`tests/verify_airfoil_families_r3_contracts.py`**
* `test_R13_1_only_value_error_escapes` (13 cases): strict xfail marker removed.
* `LEAK_COUNT`: 65 → 0.
* `test_R14_2_documented_sensitivity_at_x_crest_0_01`: asserted the documented 1.2×10⁷ (strict
  xfail); now asserts the corrected documented 4.895×10⁵ (same rel 0.05) and that the module doc
  and schema state it. Marker removed.

### 14.5 TN 1546 (S-5)

[NACA-TN1546] Table II is added to SOURCES.md as a further printed check of the 16-series. The
verifier's `test_TN1546_*` tests pin the 11 entries that differ from the formulas by more than
half a printed unit as source discrepancies: the 16-009 thickness at 0.6 % and 25 %, the a = 1
ordinate at 0.6 % (printed .295 against .2919) and 8 slopes (0.5–1.3 units of the 5th decimal).
These TN 1546 Table II printed-check findings are recorded alongside the naca456 oracle scope in the PR #35 description.

### 14.6 Test counts after round 3

* Implementer suites (`test_airfoil_naca6`, `_naca6_data`, `_families`, `test_contract_schemas`):
  240 passed.
* `tests/test_airfoil_verification_fixes.py`: 1136 passed (was 168; the VD-16 matrix is 872 cases).
* Round-1 verifier suites: 216 passed.
* Round-2 verifier suites: 122 passed, 1 xfailed (R1.8).
* Round-3 verifier suites: 107 passed (was 92 passed, 15 xfailed).
* The report script output is unchanged apart from timing.

## 15. Implementer resolution of round-4 verification (issues #43, #44)

Round 4 (verify/airfoil-families-r4 f02122a, Part E) left three Minor findings as strict xfails:
VD-19 (13), VD-20 (3) and VD-21 (7). All 23 markers are removed; the tests now pass.

| Finding | Root cause | Fix | Evidence |
|---|---|---|---|
| VD-19 | 12 public helpers and records did not go through `finite_array` | each validates through `finite_array`, `finite_scalar` or `require_int`; domain checks where the formula needs them (`k2_over_k1`: m in (0, 1); `te_blend_weight`: s ≥ 0; `basis`: x ≥ 0) | probe matrix: 300 of 2 124 not ok at 0a201d4 → 0 of 2 140 (137 routes incl. `finite_scalar`) |
| VD-20 CST | `float(math.comb(n, i))` overflows from n = 1030 | log form above n = 1000 with exact `ln K` | exact-rational oracle, n = 1001, 1030, 2500, 10⁴: max relative error 1.5×10⁻¹³, 1.4×10⁻¹³, 1.6×10⁻¹³, 5.7×10⁻¹³ (≤ 0.24 of each entry's bound 4(S+1)ε); Σ B − 1 ≤ 6.3×10⁻¹³ |
| VD-20 PARSEC | `basis(x, 400)` returned ∞ | overflowing/underflowing entries recomputed in log form; a true value beyond the double range raises | exact-rational oracle at x = r², r ∈ {1/2, 3/4, 2, 2⁻²⁰, 7/8}, k ∈ {0 … 10⁴} (13 orders): 36 of 65 cases representable, max relative error 1.1×10⁻¹³; the other 29 raise `ValueError` |
| VD-21 | records kept the raw `Decimal`/`Fraction`; `fit_cst_surface` multiplied the array by the raw `te_offset` | `finite_scalar` returns the float; records store floats | every scalar route (60) × {Decimal, Fraction}: result bit-identical to the float call, stored types included |

Tolerances were derived before the runs (comments in `tests/test_airfoil_families_vd19_vd21.py`):
the log form's relative error is at most 2(S + 1)ε with S = |ln K| + i|ln ψ| + (n−i)|ln(1−ψ)|
(rounded logs, products and sums, and exp turning an absolute argument error into a relative one),
and the tests allow 4(S + 1)ε. The direct Bernstein path (n ≤ 1000) is bounded by
((n−i)/2 + 3.5)ε while both powers are normal doubles, the rounding of 1 − ψ raised to the power
n − i dominating; this is a property of the unchanged code, now stated.

Verifier tests changed beyond removing a marker:

* `verify_airfoil_families_r4_routes.py`: route `finite_scalar.x` added and `finite_scalar` in
  `COVERED["types"]` (a new public function; the coverage test requires it).
* `verify_airfoil_families_r4_contracts.py::test_R4_V2_extended_probe_matrix_measured`: the
  measured defect table is kept as `NOT_OK_AT_0A201D4` / `KINDS_AT_0A201D4`; the test now requires
  137 routes, 2 140 probes and no probe that is not ok.

Design note: `combine_normal` accepts `dyc = ±∞` (the generators pass the a-series mean lines'
vertical tangents; δ = ±π/2 exactly) and rejects NaN. The matrix's `inf_in` probe for `dyc` has
the wrong length and is rejected by the shape check.

Not addressed: N-14 (optional note; on 37 of 90 sections with L = L_min, x′ falls up to 0.15 %
below the verifier's 10⁻³·(1 − 10⁻⁶) rule while staying > 0, so the surfaces remain monotone).

