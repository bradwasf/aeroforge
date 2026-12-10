# Validation report: `aeroforge.airfoil` — airfoil file import (T22-06)

This is the implementer's report; it has not been independently verified. The design is
`docs/design/airfoil-workspace.md` §2.2, §2.4 and §2.5 (on `feat/airfoil-workspace`), and the
module documentation is `docs/modules/airfoil-import.md`. Tolerances were fixed before each
check was run and are justified in the test docstrings. Where a check or tolerance changed after
a first run, the change is listed under **First-run findings**, with the measured value that
prompted it.

All measured values were copied from runs on 2026-12-10 on macOS arm64, CPython 3.13, NumPy
2.x and SciPy 1.x, using:

- `uv run pytest tests/test_airfoil_import*.py`;
- a measurement script that evaluates the same quantities as the tests and prints them;
- `AEROFORGE_XFOIL=<XFOIL 6.99 binary built by the avl-xfoil tooling>` for the oracle;
- `AEROFORGE_NETWORK_TESTS=1` for the network test.

Sources: [XFOIL-6.99], [XFOIL-6.99-GEOM], [UIUC-COORD-FILES], [NACA-R460], [NACA-R537] and
[NACA-R824] (see `SOURCES.md`). No UIUC coordinate file is committed. All committed coordinates
are synthetic, produced by AeroForge's NACA generators or written by hand in
`tests/airfoil_import_corpus.py`.

## Test summary
| File | Content | Result |
|---|---|---|
| `tests/test_airfoil_import.py` | corpus (49 files), formats, sniffing/override, limits, hash, MSES, CLI, service, contract schema, legacy wrappers | 70 passed |
| `tests/test_airfoil_import_properties.py` | round trip, normalisation invariants, repanel convergence and preserved quantities, edits, constraints | 56 passed |
| `tests/test_airfoil_import_fuzz.py` | random bytes, number-like text, mutated corpus, every truncation, limit-sized inputs | 53 passed |
| `tests/test_airfoil_import_xfoil.py` (`oracle`) | XFOIL 6.99 `NORM` | 5 passed with `AEROFORGE_XFOIL`; skipped without a binary |
| `tests/test_airfoil_import_network.py` (`network`) | 5 UIUC files | 4 passed with `AEROFORGE_NETWORK_TESTS=1`; skipped by default |
| `tests/test_geometry_airfoil.py`, `tests/verify_geometry_airfoil.py` (legacy `parse_dat`/`read_dat`/`normalize_coordinates`) | unchanged tests | pass; 3 xfailed (published-table findings R-1 and R-2, unchanged) |

The full-gate result is under **Gate**.

## Import corpus (`tests/airfoil_import_corpus.py`, `tests/fixtures/airfoil_import/`)
Each case states, before the run, the expected format, the codes that must appear, or the
refusal code, and a reference geometry. The import must equal the normalisation of the
reference within the tolerance.

The default tolerance is 3e-7 c. Text at 8 decimals rounds each value by ε ≤ 5e-9. The spline
LE moves by at most 2ε/(hκ_LE) ≤ 2.5e-7 for this corpus (LE spacing h ≥ 1e-3, LE curvature
κ_LE ≥ 40). Adding the direct rounding 2ε gives 3e-7. JSON and 17-digit files use 1e-12.

The **Codes** column omits the always-present `leading_edge` and `trailing_edge_*`.

| File | Format | Codes | max \|Δ\| vs reference (tolerance) |
|---|---|---|---|
| `selig_naca2412.dat` | selig | chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `xfoil_plain_naca0012.dat` | xfoil_plain | corner_angle | 5.0e-09 (≤ 3e-07) |
| `lednicer_naca2412.dat` | lednicer | chord_scaled, corner_angle, derotated, doubled_le_merged, translated | 1.8e-08 (≤ 3e-07) |
| `lednicer_no_double_le.dat` | lednicer | chord_scaled, corner_angle, derotated, le_not_shared, translated | 1.8e-08 (≤ 3e-07) |
| `selig_clockwise.dat` | selig | chord_scaled, corner_angle, derotated, order_reversed, translated | 1.8e-08 (≤ 3e-07) |
| `ises_naca0012.dat` | ises | corner_angle | 5.0e-09 (≤ 3e-07) |
| `ises_integer_domain.dat` | ises | chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `mses_two_element.dat` | mses | chord_scaled, corner_angle, derotated, mses_elements_ignored, translated | 1.8e-08 (≤ 3e-07) |
| `mses_element2.dat` (`element=2`) | mses | chord_scaled, corner_angle, derotated, mses_elements_ignored, translated | 3.6e-08 (≤ 3e-07) |
| `table_header.csv` | table | chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `table_tab.tsv` | table | corner_angle | 5.0e-09 (≤ 3e-07) |
| `table_x_yu_yl.csv` | table | corner_angle, doubled_le_merged, table_upper_lower_columns | 5.0e-09 (≤ 3e-07) |
| `table_split_surfaces.txt` | table | chord_scaled, corner_angle, derotated, doubled_le_merged, order_split_surfaces, translated | 1.8e-08 (≤ 3e-07) |
| `table_split_lower_first.txt` | xfoil_plain | chord_scaled, corner_angle, derotated, doubled_le_merged, order_split_surfaces, translated | 1.8e-08 (≤ 3e-07) |
| `table_le_start_loop.txt` | xfoil_plain | chord_scaled, corner_angle, derotated, order_le_start_loop, order_reversed, translated | 1.8e-08 (≤ 3e-07) |
| `definition_coordinates.json` | json | chord_scaled, corner_angle, derotated, translated | 0.0e+00 (≤ 1e-12) |
| `definition_naca4.json` | json | chord_scaled, corner_angle, derotated, generated_from_definition, translated | 0.0e+00 (≤ 1e-12) |
| `model_airfoil.json` | json | corner_angle | 0.0e+00 (≤ 1e-12) |
| `bom_utf8.dat` | selig | bom_removed, chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `utf16le_bom.dat` | selig | chord_scaled, corner_angle, derotated, encoding_utf16, translated | 1.8e-08 (≤ 3e-07) |
| `utf16le_no_bom.dat` | selig | chord_scaled, corner_angle, derotated, encoding_utf16, translated | 1.8e-08 (≤ 3e-07) |
| `crlf.dat` | selig | chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `cr_only.dat` | selig | chord_scaled, corner_angle, derotated, translated | 1.8e-08 (≤ 3e-07) |
| `dos_eof.dat` | selig | chord_scaled, corner_angle, derotated, dos_eof, translated | 1.8e-08 (≤ 3e-07) |
| `dos_eof_junk.dat` | selig | chord_scaled, corner_angle, derotated, dos_eof, junk_after_eof, translated | 1.8e-08 (≤ 3e-07) |
| `fortran_d_exponent.dat` | selig | chord_scaled, corner_angle, derotated, translated | 2.3e-09 (≤ 3e-07) |
| `comma_decimal_flag.dat` (`decimal_comma=True`) | table | corner_angle | 5.0e-09 (≤ 3e-07) |
| `trailing_junk.dat` | selig | chord_scaled, corner_angle, derotated, extra_columns_ignored, trailing_lines_ignored, translated | 1.8e-08 (≤ 3e-07) |
| `percent_chord.dat` | selig | corner_angle, derotated, translated, units_percent_suspected | 1.1e-10 (≤ 3e-07) |
| `mm_rotated_offset.dat` | selig | chord_scaled, corner_angle, derotated, translated | 9.8e-11 (≤ 3e-07) |
| `duplicate_points.dat` | selig | chord_scaled, corner_angle, derotated, duplicate_points_removed, translated | 1.8e-08 (≤ 3e-07) |
| `closed_te.dat` | selig | chord_scaled, corner_angle, derotated, translated | 6.0e-09 (≤ 3e-07) |
| `latin1_name.dat` | selig | corner_angle, encoding_fallback | 5.0e-09 (≤ 3e-07) |
| `comments.dat` | selig | corner_angle | 5.0e-09 (≤ 3e-07) |
| `inline_comments.dat` | selig | corner_angle | 5.0e-09 (≤ 3e-07) |
| `diamond_sharp_le.dat` | selig | corner_angle, curvature_wiggles, le_sample, spline_negative_thickness | 0.0e+00 (≤ 1e-12) |
| `comma_decimal.dat` | refused | **comma_decimal_suspected** | — |
| `self_intersection.dat` | refused | **self_intersection** | — |
| `non_monotonic.dat` | refused | **non_monotonic_surface** | — |
| `too_few_points.dat` | refused | **too_few_points** | — |
| `nan.dat` | refused | **non_finite** | — |
| `binary.bin` | refused | **binary_file** | — |
| `empty.dat`, `name_only.dat` | refused | **no_coordinates** | — |
| `ambiguous_order.txt` | refused | **ambiguous_order** | — |
| `lednicer_count_mismatch.dat` | refused | **lednicer_count_mismatch** | — |
| `text_between_data.dat` | refused | **malformed_line** | — |
| `json_nan.json` | refused | **invalid_json** | — |
| `json_unsupported_family.json` | refused | **unsupported_family** | — |

On the NACA files, `corner_angle` warns about the 40-interval nose. XFOIL's `CANG` flags such
panelling the same way; the warning is correct, not a defect.

Further checks in `tests/test_airfoil_import.py`, all passing:

- The corpus files equal the generator output byte for byte.
- `sha256` is that of the raw bytes.
- The MSES element list is reported.
- The TE gap is recorded.
- `format=` overrides sniffing, and a format mismatch is refused.
- `surface_order=` overrides detection.
- Every `ImportLimits` limit refuses with `limit_exceeded`.
- FIFOs and directories are refused (`not_a_file`).
- `raise_on_error=False` returns `ok=False`.
- `xfoil_norm` mode works.
- A 17-digit export round-trips bit for bit.
- `to_definition()` validates against the `airfoil_definition-1` snapshot and against the live
  schema when present.
- Edit dictionaries validate against the contract's edit schema.
- The legacy `parse_dat`/`read_dat` keep their behaviour and errors.
- The CLI works in human and JSON modes, from stdin, and gives the stated exit codes.
- The service use-case works, including path refusal for remote callers.
- Names are sanitised.
- A 30° rotation imports correctly; a 90° rotation is refused.

## Robustness: fuzzing (`tests/test_airfoil_import_fuzz.py`)
**Contract:** each call returns an `ImportResult` or raises `AirfoilImportError`. The error
carries a code and diagnostics ending in an error, and every result serialises. Any other
exception is a crash.

**Deadline:** 5 s per example, fixed before running. It is far above the < 5 ms typical
runtime, so it only trips on a pathological slow path.

**Options:** every example also draws random import options: format, decimal comma, surface
order, element, normalisation mode, repanel size and spacing.

| Strategy | Examples | Result |
|---|---|---|
| random bytes ≤ 4 KiB | 300 | 300 passing, 0 failing |
| number-like text (digits, signs, `eEdD`, delimiters, `#!{}[]":`, NaN letters) ≤ 2 000 chars | 300 | 300 passing, 0 failing |
| corpus files with 1–6 mutations (truncate, byte flip, delete, insert, duplicate line) | 1 500 | 1 500 passing, 0 failing |
| every 1/64 truncation of each of the 49 corpus files | 49 files | pass |
| inputs at and just over the limits: 9 999-point section (4 999 stations per surface), `max_lines + 1` lines, an over-long line, `max_bytes + 1` bytes, 10 000-deep JSON nesting | 6 | each < 5 s; refused or imported |

## Normalisation
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| Spline LE satisfies (r − r_TE)·r' = 0 on NACA 2412 (200 intervals) and differs from the sample (0, 0) | definition (XFOIL `LEFIND`) | 1e-12; 1e-5 < \|LE\| < 5e-3 | pass |
| Invariants on 60 hypothesis examples: random NACA 4-digit sections (n 20–120, open/closed TE) under scale 0.01–1000, rotation ±20°, offset ±1000. TE midpoint ↦ (1, 0), LE ↦ (0, 0), LE residual small, normalising twice is the identity, `invert` restores the raw data | definition | 1e-10 (rounding of the map, ≤ 1e-11 for \|offset\|/scale ≤ 1e5); invert 1e-12·(1 + max\|raw\|) | 60 passing |
| Round trip export → import, formats selig/xfoil_plain/lednicer/table/json, same transforms | exact (17-digit text and JSON round-trip doubles) | raw coordinates bit-identical; normalised ≤ 1e-8 | 60 passing |

## Oracle: XFOIL 6.99 `NORM` (`tests/test_airfoil_import_xfoil.py`)
XFOIL is run as a black box (`NORM`, `LOAD`, `SAVE`) and compared with
`normalise_coordinates(mode="xfoil_norm")`.

**Tolerance: 5e-5 c**, on every ordinate and on the LE implied by XFOIL's output. Budget:
- XFOIL's Newton stop on the LE arc length is DSEPS = 1e-5·perimeter (≈ 2e-5 c);
- `SAVE` writes 7 significant digits;
- the spline end conditions differ.

**Disclosure:** one exploratory NACA 2412 comparison was run while the normaliser was being
developed, before this tolerance and test existed. It measured 2.0e-7.

| Case (NACA, intervals, TE, transform) | max \|Δ\| ordinates | LE difference |
|---|---|---|
| 2412, 40, open, identity | 1.92e-07 | 9.45e-08 c |
| 0012, 60, closed, identity | 4.99e-08 | 1.07e-09 c |
| 4415, 50, open, ×2.5, offset (3, −1) | 6.11e-08 | 3.45e-08 c |
| 23012, 70, open, ×0.3, +4°, offset (−0.2, 0.05) | 2.09e-07 | 1.03e-07 c |
| 6409, 80, closed, ×120, −6°, offset (500, 20) | 4.96e-08 | 1.45e-09 c |

All values are about 2 decades below the tolerance. The residual is consistent with XFOIL's
7-digit output.

AeroForge's default `chord_line` mode differs from XFOIL `NORM` by the rotation. XFOIL does
not rotate; AeroForge puts the TE midpoint on +x. For NACA 2412 that rotation is 0.087°.

## Repaneling (`repanel`)
**Convergence:** maximum normal distance between the repanelled spline and the 200-interval
input spline, for n = 41, 81, 161 and 321 nodes. Pre-registered criteria:
- observed order ≥ 2 at every doubling (any C² cubic interpolant converges at least O(h²));
- error ≤ 1e-6 c at 321 nodes.

| Section | Spacing | Error 41 / 81 / 161 / 321 | Orders | Global error at 321 |
|---|---|---|---|---|
| 0012 | cosine | 9.143e-05 / 8.506e-06 / 3.034e-07 / 2.033e-08 | 3.43 / 4.81 / 3.90 | 2.033e-08 |
| 0012 | curvature | 3.395e-05 / 1.386e-06 / 7.154e-08 / 1.380e-08 | 4.61 / 4.28 / 2.37 | 1.380e-08 |
| 23012 | cosine | 2.165e-04 / 1.877e-05 / 6.670e-07 / 3.199e-08 | 3.53 / 4.81 / 4.38 | 1.354e-07 |
| 23012 | curvature | 4.070e-05 / 1.944e-06 / 1.273e-07 / 1.682e-08 | 4.39 / 3.93 / 2.92 | 6.374e-08 |
| 2412 | cosine | 1.313e-04 / 1.127e-05 / 3.605e-07 / 2.480e-08 | 3.54 / 4.97 / 3.86 | 4.043e-07 |
| 2412 | curvature | 3.541e-05 / 1.893e-06 / 1.536e-07 / 1.973e-08 | 4.23 / 3.62 / 2.96 | 2.642e-07 |

For 2412 and 23012 the order columns exclude ±0.05 c around the definition's singular station:
- NACA 4-digit x = p = 0.4 has a curvature jump;
- the 5-digit simple mean line at x = m = 0.2025 has a third-derivative jump.

The global error column includes those stations.

**Preserved quantities:** sections 0012, 2412, 4415, 23012 and 0006 from 100-interval input,
both spacings, n = 121, 161 and 241 (30 cases). Tolerances are `PRESERVED_TOLERANCES`.

| Quantity | Tolerance | Worst \|Δ\| over the 30 cases |
|---|---|---|
| max thickness | 1e-5 | 3.92e-08 |
| max camber | 1e-5 | 1.23e-06 |
| x of max thickness | 2e-3 | 3.56e-06 |
| x of max camber | 2e-3 | 4.66e-04 |
| area | 1e-5 | 5.56e-08 |
| TE gap | 1e-12 | 0 |
| LE radius (relative, resolved cases) | 2 % | 1.69 % |

All six NACA 0006 cases are outside the LE-radius resolution domain: input h/r = 0.373, and
0.463 for curvature spacing at 121 nodes. They are reported as `resolved: false`, and the test
requires that flag. Their relative changes were +2.87 %, +0.39 %, −0.06 %, −1.94 %, +0.53 % and
+0.27 %. No accuracy is claimed for them.

The resolved worst case of 1.69 % is close to the 2 % tolerance. The reason is that the LE
radius of 100-interval input is itself known only to O((h/r)²/12) ≈ 0.3–1.2 %. Users who need
the LE radius should import finer data.

## Edits and constraints
| Check | Reference | Tolerance | Result |
|---|---|---|---|
| `scale_thickness` 1.25 on NACA 0012 (100 intervals), measured in the edit frame | exact at equal x | ratio rel 1e-6 | ratio − 1.25 = −1.1e-10; camber ≤ 1e-9 |
| `scale_camber` 2 on NACA 2412 | exact at equal x | rel 1e-6 | ratio − 2 = 2.8e-08; thickness rel change −4.1e-09 |
| `set_thickness` 0.15, `set_camber` 0.035 (2412) | target | 1e-9 | errors 2.8e-17, −1.8e-14 |
| `set_te_gap` 0.01 on symmetric 0012 | exact (gap normal to chord) | 1e-14 | 0.0 |
| `set_te_gap` 0.01 on 2412 | second-order tilted-gap error ≈ \|Δgap\|·(½gφ)²/blend ≈ 1e-11 | 1e-10 | 1.41e-11 |
| `set_te_gap` 0 (closing) on 2412 | same | 1e-10 | 2.53e-11 |
| Opening a closed 4415 to 0.005: gap and direction ⟂ TE bisector | XFOIL `TGAP` | 1e-14; cos ≤ 1e-9 | 1.2e-17; cos = 4.0e-11 |
| `set_le_radius` factor 2 (0012, 200 intervals) | LERSCL: r ∝ (thickness scale)² as x → 0 | rel 1 % | ratio 2.0029 |
| LE radius of NACA 0012 | 1.1019 t² ([NACA-R460], geometry report) | rel 1 % | r/t² = 1.0990 |
| NACA 0012 max thickness vs analytic 2·max y_t | [NACA-R460] polynomial | 2e-6 | 3.5e-11 |
| `rotate` (XFOIL clockwise-positive convention), `derotate`, `translate`, `scale`, `normalise` | algebra | 1e-12–1e-15 | pass |
| Refusals: three unimplemented ops, `move_control_point` on coordinates, unknown op, extra field, negative factor, NaN, blend 0 | contract | named code | pass |
| 10 constraint kinds evaluated; a hard constraint broken by an edit is rejected with the edit index and constraint; soft constraints never reject | contract | — | pass |

## Network test: UIUC files (opt-in; `tests/test_airfoil_import_network.py`)
The files were fetched into a pytest temp dir with a 512 KiB size cap and imported with the
default limits. Expectations were stated in the module docstring before running.

| File | Format | Result |
|---|---|---|
| `coord_seligFmt/naca2412.dat` | selig | ok; \|Δt\|, \|Δcamber\| vs generator ≤ 2e-3: t = 0.12000 vs 0.12007, camber 0.01923 vs 0.01906 |
| `coord/n0012.dat` | lednicer | ok; `doubled_le_merged`; t = 0.12003 vs 0.12003 |
| `coord/clarky.dat` vs `coord_seligFmt/clarky.dat` | lednicer / selig | identical normalised coordinates (max \|Δ\| = 0) |
| `coord_seligFmt/e387.dat` | selig | ok; closed TE |

All of these real files raise `corner_angle` warnings for coarse nose panelling: 15.6° to 67.3°
in the downloaded files. That is a correct warning.

## First-run findings (disclosed)
Each item below failed on the first run. For each, the cause is named. A fix in the code is
shown as **code**. A change to a test's expectation or measurement is shown as **test**, with
the derivation that justifies it, so a reviewer can judge whether the change is sound.

1. **code**: the corpus diamond (sharp LE) gave a false `negative_thickness`. The spline
   overshoots at the corners, but the points do not cross. The error is now polygon-based, and a
   spline crossing is the warning `spline_negative_thickness`.
2. **test (fixture)**: the first `non_monotonic.dat` swapped two points and in fact
   self-intersected, so it was refused with `self_intersection`. It was rebuilt as an x-only
   backward step of 0.0012 c.
3. **code**: a JSON string without a newline was taken as a file path. Now a leading `{` or `[`
   means content.
4. **code**: an offset Selig file whose first point is integer-valued, (2, 2), was sniffed as
   Lednicer counts. The counts plausibility check was added (sum or bounding-box rule).
5. **code**: a closed TE whose end points differ by 1 ulp after a large offset was reported as a
   self-intersection. Closure now uses `closed_te_gap` = 1e-6.
6. **test (expectation)**: `set_te_gap` on NACA 2412 was expected to be exact (1e-14) and
   measured 1.4e-11. Closing measured 2.5e-11. The first derivation wrongly assumed x̄ = 1 at
   both TE ends. With the gap tilted by φ ≈ 0.067 from the chord normal, x̄ = 1 ± ½g sin φ; the
   first-order terms cancel and the error is second order, about 1e-11. The tolerance is now
   1e-10 for this case. The symmetric case keeps 1e-14.
7. **test (measurement frame)**: `scale_camber` 2 was first measured after re-normalisation and
   gave a ratio of 2 × 0.99992. Changing the camber moves the spline LE and therefore the chord
   line. TFAC semantics act at equal x in the edit frame, so the ratio is now measured there
   (2 + 2.8e-8).
8. **test (metric and criterion)**: repanel convergence was first measured as the vertical
   distance at equal x. That measure is ill-conditioned at the nose, where dy/dx → ∞. With
   curvature spacing the maxima were at x ≈ 0, with orders 1.50 (23012) and 1.72 (2412) at
   161 → 321. The metric is now the normal (closest-point) distance.
   - With the normal distance, 2412 cosine still gave order 1.36 at x ≈ 0.40 (= p, a curvature
     jump), and 23012 gave 1.91 at x ≈ 0.20 (= m, a third-derivative jump).
   - The order criterion therefore excludes ±0.05 c around those stations; the 1e-6 global bound
     does not.
   - This narrows a pre-registered criterion after the run. The reason is a property of the
     reference definitions, not of the code.
9. **code + documented domain**: the NACA 0006 LE radius changed by 2.9 % at 121 cosine nodes
   (h/r = 0.36), against a 2 % tolerance. The tolerance is unchanged. A resolution domain was
   added (`LE_RESOLUTION`, h/r ≤ 0.2) outside which the result is flagged unresolved and not
   claimed. Its basis is the spline curvature error ≈ (h/r)²/12.
10. **test (generator domain)**: the round-trip property generated NACA m ≥ 7, p = 1, t ≥ 18 %
    sections. Their lower surface curls back past x = 0.05, and the importer correctly refuses
    them under the design's monotonic-x rule. The scan found 31 such designations: 7122–7124,
    8119–8124 and 9118–9124, open and closed TE. The property now requires them to be refused
    with `non_monotonic_surface` in every frame. This limitation is documented.

## Not done (T22-06 scope from design §2)
- Edit ops `deflect_flap`, `move_highpoints` and `smooth` are refused with
  `edit_not_implemented`. They are not stubbed as complete.
- §2.6 properties not implemented:
  - section moments of area;
  - a thickness-at-user-stations table (only the `thickness_at` constraint exists);
  - the resampling-refinement error estimate on each property.
- No blunt-TE topology hint for CFD beyond the `trailing_edge_open` message.
- Verify/avl-xfoil defect D2 (the XFOIL adapter passes un-normalised coordinates) is not fixed
  here. The adapter lives on the solver branches; this branch provides the normaliser they
  should call.
- `aeroforge.geometry.airfoil.normalize_coordinates` still defaults to the sample LE (proposed
  D-044 below).
- HTTP/MCP endpoints are not wired (feat/service #31 is unmerged). There is a use-case function
  and an integration note.

## Proposed decision D-044 (text for `DECISIONS.md`; not edited on this branch)
### D-044 — 2026-12-10 — Airfoil file import: refusal policy, leading edge, normaliser default (T22-06)
* Imported airfoil files are untrusted input:
  - size, line, line-length, point, element, name and JSON-depth limits (`ImportLimits`);
  - regular files only; nothing is executed;
  - every repair is a named diagnostic stored with the result, together with the raw file's
    SHA-256 and the raw-to-normalised affine map.
* Anything ambiguous is refused with a named code rather than guessed:
  - decimal commas without the explicit flag;
  - surface order outside the stated rule;
  - Lednicer counts that do not match;
  - text between data rows.
* The importer's leading edge is the spline point where the tangent is normal to the line from
  the TE midpoint (XFOIL `LEFIND` definition, re-implemented).
* `aeroforge.geometry.airfoil.normalize_coordinates` keeps the farthest-sample LE as its default
  (`le="sample"`), with `le="spline"` available. Reason: the loft, mesh and planform results
  verified on feat/geometry depend on it. Changing the default, and having solvers receive the
  spline-normalised geometry (closing verify/avl-xfoil D2), is a separate change that
  re-verifies those results.
* Repaneling claims preserved thickness, camber and area to 1e-5 c, their x positions to
  2e-3 c, and the TE gap to 1e-12 (for ≥ 121 nodes from smooth data). It claims the LE radius to
  2 % only when the LE spacing satisfies h/r ≤ 0.2 for input and output; otherwise the radius is
  reported unresolved.

## Gate
`bash scripts/check.sh` (full gate) on the tree that was then committed, 2026-12-10: **All checks
passed**. The steps were cargo fmt, clippy (-D warnings), cargo test, `uv sync --locked`, ruff,
pytest, cargo deny, the licence audit, the notices check and pip-audit ("No known
vulnerabilities found"). pytest gave **1168 passed, 9 skipped, 7 xfailed** in 78 s. The 9 skips
are the 5 XFOIL-oracle tests (no binary at the default location) and the 4 opt-in network tests;
both sets were run separately, with results above. The 7 xfails are pre-existing,
reference-finding xfails from other modules.
