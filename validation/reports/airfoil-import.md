# Validation report: `aeroforge.airfoil` — airfoil file import (T22-06)

This is the implementer's report; it has not been independently verified. The design is
`docs/design/airfoil-workspace.md` §2.2, §2.4, §2.5 and (follow-up) §2.6 (on
`feat/airfoil-workspace`), and the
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

Sources: [XFOIL-6.99], [XFOIL-6.99-GEOM], [UIUC-COORD-FILES], [NACA-R460], [NACA-R537],
[NACA-R824] and (follow-up) [NASA-NPARC-GCI] (see `SOURCES.md`). No UIUC coordinate file is committed. All committed coordinates
are synthetic, produced by AeroForge's NACA generators or written by hand in
`tests/airfoil_import_corpus.py`.

## Test summary
| File | Content | Result |
|---|---|---|
| `tests/test_airfoil_import.py` | corpus (49 files), formats, sniffing/override, limits, hash, MSES, CLI, service, contract schema, legacy wrappers | 70 passed |
| `tests/test_airfoil_import_properties.py` | round trip, normalisation invariants, repanel convergence and preserved quantities, edits, constraints | 56 passed (60 after the follow-up) |
| `tests/test_airfoil_import_fuzz.py` | random bytes, number-like text, mutated corpus, every truncation, limit-sized inputs | 53 passed |
| `tests/test_airfoil_import_xfoil.py` (`oracle`) | XFOIL 6.99 `NORM`; follow-up: GDES `FLAP` and `HIGH` | 5 passed with `AEROFORGE_XFOIL` (13 after the follow-up); skipped without a binary |
| `tests/test_airfoil_shape_edits.py` (follow-up) | `deflect_flap`, `move_highpoints`, `smooth`; TE/LE change diagnostics; definition provenance chain | 25 passed |
| `tests/test_airfoil_section.py` (follow-up) | §2.6 section moments vs exact NACA integrals, thickness table, error estimates, CFD TE hint | 17 passed |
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
| `set_te_gap` 0.01 on 2412 | tilted-gap error ½\|Δg\|·[(1+δ)e^{δk} + (1−δ)e^{−δk} − 2] ≈ ½\|Δg\|δ²k(k+2), δ = ½g·sin φ, k = 1/blend − 1 (corrected in fix round 1, VA-14: the first version stated an estimate scaling as 1/blend, wrong for small blend) ≈ 1e-11 | 1e-10 | 1.41e-11 |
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

## Follow-up: shape edits and §2.6 properties (commits on top of 8e1d24a)
Same conventions as above: tolerances fixed before each first run, and changes after a first run
listed under **Follow-up first-run findings**. NACA sections are AeroForge's generator output,
normalised where the edit is defined in the chord frame.

### `deflect_flap` vs XFOIL 6.99 GDES `FLAP` (`tests/test_airfoil_import_xfoil.py`)
The same normalised section is given to XFOIL (`gdes`, `flap xh yh δ°`, `exec`, `save`) and to
`deflect_flap`. Tolerances: break points 5e-5 c (XFOIL prints them F9.5, after its `SSS`
Newton loop to 1e-5 of the perimeter); output points away from the breaks (> 0.02 c), which are
the same input points rotated, 2e-6 c (XFOIL saves 7 significant digits); every XFOIL output point
on AeroForge's deflected curve 5e-5 c (except the `SCHECK` midpoints; see findings).

| Case (section, intervals, hinge, δ) | Break points max \|Δ\| | Far points max distance (n) | XFOIL points on our curve | `SCHECK` midpoint off-curve |
|---|---|---|---|---|
| 2412, 60, (0.70, 0.015), +5° | 4.46e-6 | 4.98e-8 (117) | 4.92e-6 | 9.6e-6 |
| 2412, 60, (0.70, 0.015), −5° | 4.71e-6 | 3.10e-7 (117) | 4.92e-6 | 1.1e-5 |
| 2412, 60, (0.70, 0.015), +15° | 4.65e-6 | 4.95e-8 (117) | 4.95e-6 | 8.0e-5 |
| 0012, 80, (0.75, 0), +10° | 4.32e-6 | 5.00e-8 (155) | 6.56e-6 | none |
| 4415 closed TE, 80, (0.80, 0.02), −10° | 4.62e-6 | 4.86e-7 (155) | 5.15e-6 | none |

Example: 2412 at 5° about (0.7, 0.015). Both codes give the upper break (0.70464, 0.05070)
and the lower breaks (0.70081, −0.02196) and (0.70403, −0.02175).

### `deflect_flap` exactness (`tests/test_airfoil_shape_edits.py`)
| Check | Tolerance | Result |
|---|---|---|
| Every output point is a fixed input point (bit-identical), a rotated input point (1e-15), on the gap arc (\|q − h\| = ρ, 1e-14) or the closing corner (exact). Cases: 2412 (60) +5° and −12°, 0012 (100) +20°, 4415 closed (80) −10°, 23012 (100) +30° | as stated | pass |
| Gap break: radius ⟂ surface tangent (G¹ arc join), relative 1e-12; overlap: R(P₂) = P₁, 1e-12 | as stated | pass |
| TE gap unchanged; TE midpoint = rotated TE midpoint | 1e-15 | pass |
| Result passes `check_geometry` with no error | — | pass |
| Mirror symmetry: 0012 (100), hinge (0.75, 0): flap(+15°) = mirror of flap(−15°) | 1e-14 | pass |
| δ = 0 returns the input unchanged | exact | pass |
| Point counts (before → after; arc points, trimmed, dropped): 2412 +5°: 121 → 122 (2, 1, 1); 0012 +20°: 201 → 202 (2, 1, 1); 4415 closed −10°: 161 → 163 (2, 0, 1); 23012 +30°: 201 → 202 (3, 1, 2) | reported | — |
| Refusals on 2412: hinge (0.7, 0.3) outside (`flap_hinge_outside`); δ = 1.6 rad > π/2 (`invalid_edit`); hinge (0.05, 0.02) at 1.5 rad (`flap_overlap_unresolved`; the test also accepts `self_intersection`) | named code | pass |

### `move_highpoints` vs XFOIL 6.99 GDES `HIGH`
Same definition (see the module documentation). Differences: XFOIL splines thickness and camber in x,
AeroForge uses the arc-length spline at each point. Tolerances: |Δy| ≤ 5e-4 c for
0.05 ≤ x ≤ 0.95 (the flat-maximum sensitivity of x_old, derivation in the test). XFOIL's moved high
points, measured with AeroForge's definition, within 2e-3 c of the targets. XFOIL keeps x
(≤ 1e-6, 7 digits).

| Case (section, intervals, x_t, x_c) | max \|Δy\| 0.05–0.95 | max \|Δy\| outside (reported) | XFOIL result's high points (AeroForge measure) |
|---|---|---|---|
| 2412, 60, 0.35, 0.50 | 2.39e-6 | 1.08e-4 | 0.3500, 0.5014 |
| 0012, 80, 0.40, — | 1.22e-7 | 4.03e-4 | 0.4000, — |
| 4415, 80, 0.25, 0.30 | 6.71e-6 | 5.18e-4 | 0.2499, 0.2997 |

| Check (`tests/test_airfoil_shape_edits.py`, 100 intervals unless stated) | Tolerance | Result |
|---|---|---|
| Identity map (x_new = x_old) returns the input | 1e-12 | 1.1e-16 |
| New high points at the targets: 2412 (0.35, 0.5), 4415 (0.25, 0.3), 0012 (0.4), 23012 (0.33, 0.2) | 2e-3 | x_t errors ≤ 4.3e-5; x_c errors ≤ 3.3e-4 |
| Max thickness and camber values unchanged | 1e-5 | ≤ 1.3e-7 |
| x of every point and the TE points unchanged | exact | pass |
| LE radius ratio = x_old/x_new (0012, 200 intervals, x_t → 0.4) | rel 2 % | 0.74888 vs 0.74957 (0.09 %) |

### `smooth`
| Check | Tolerance | Result |
|---|---|---|
| 0012 (200 intervals), x ∈ (0.3, 0.4): max \|Δy\| ≤ Hermite bound (L/2)⁶·max\|y⁽⁶⁾\|/6! + 1e-6 | bound 4.29e-8 (+1e-6) | 1.90e-8 |
| same, x ∈ (0.2, 0.6) | bound 1.63e-3 (+1e-6) | 6.28e-5 |
| Points outside the region, the TE gap and the LE unchanged; x of every point unchanged; no `te_gap_changed`/`leading_edge_moved` | exact (x: 1e-15) | pass |
| 2412 with a 5e-4 c sin² bump on 0.35–0.45: smoothing (0.25, 0.55) of bumped and clean sections agree | 1e-5 | 1.24e-7; curvature reversals 0 (clean), 4 (bumped), 0 (smoothed) |
| Refusals: x_from 0.005 (nose), x_to 1.0 (TE), x_from ≥ x_to | named code | pass |

### Every edit: diagnostics, TE gap and LE never silent, provenance
| Check | Result |
|---|---|
| For six edits (flap, highpoints, smooth, set_te_gap, set_le_radius, rotate): `te_gap_changed` is present iff the TE gap changed by > 1e-12, `leading_edge_moved` iff the spline LE moved by > 1e-12, and every edit returns ≥ 1 diagnostic | pass |
| `edit_definition` keeps `generator` and `provenance`, appends `edits`; the document re-evaluates to the same coordinates (1e-12); it validates against the `airfoil_definition-1` snapshot; import → `to_definition` keeps provenance kind and dataset, constraints, and records `source_definition.edits_applied` | pass |
| A hard constraint broken by an appended edit rejects the call (`constraint_violated`), and the input document is unchanged | pass |

### §2.6 section properties vs exact NACA integrals (`tests/test_airfoil_section.py`)
The reference is the Green's-theorem contour integrals of the NACA 4-digit defining equations
([NACA-R460]: thickness form; mean line; thickness laid off normal to the mean line). They are
transcribed in the test independently of `aeroforge.geometry`, parametrised in u = √ξ (smooth),
and integrated with adaptive quadrature split at u = √p. Cross-check: the 0012 area matches the
closed form 10t(2a₀/3 + a₁/2 + a₂/3 + a₃/4 + a₄/5) = 0.08221 to 1e-13. A second cross-check is
∫∫y² dA = ⅔∫y_t³ dx (0012), which agreed exactly in a scratch run. Input: generator points
(they lie on the exact curve).

Relative error (scale: the quantity itself; chord for the centroid; iyy for ixy). Tolerance:
≤ 1e-6 at 200 intervals per surface, with convergence (below).

| Section | Intervals | area | x̄ | ȳ | ixx | iyy | ixy | perimeter |
|---|---|---|---|---|---|---|---|---|
| 0012 | 50 | 7.1e-7 | 2.2e-7 | 2.6e-18 | 1.4e-6 | 1.5e-6 | 8.1e-18 | 1.9e-7 |
| 0012 | 200 | 2.8e-9 | 8.7e-10 | 0 | 5.5e-9 | 5.8e-9 | 1.2e-17 | 6.1e-10 |
| 2412 | 50 | 7.0e-7 | 2.3e-7 | 4.9e-8 | 8.8e-7 | 1.5e-6 | 6.5e-8 | 2.0e-7 |
| 2412 | 200 | 2.7e-9 | 8.8e-10 | 8.9e-10 | 1.5e-8 | 5.9e-9 | 2.1e-10 | 5.1e-10 |
| 4415 | 50 | 4.3e-7 | 1.4e-7 | 9.0e-8 | 1.7e-7 | 9.3e-7 | 9.0e-8 | 1.8e-7 |
| 4415 | 200 | 1.8e-9 | 5.6e-10 | 2.0e-9 | 3.0e-8 | 3.6e-9 | 7.1e-10 | 5.5e-11 |

Exact values (c = 1): 0012 area 0.08221, x̄ 0.4204354701, ixx 6.80960864e-5, iyy
4.538354124e-3, perimeter 2.041791633. 2412 area 0.08228209157, ȳ 0.01558559699, ixx
6.995298465e-5, ixy 7.132637946e-6. 4415 area 0.1031217962, ȳ 0.03131938722, ixx
1.422853628e-4.

Other section checks:
- Symmetric section: ȳ and ixy ≤ 1e-15, principal axes along the coordinate axes.
- Rotating the section by 20° leaves the principal moments unchanged (rel 1e-12) and turns the
  principal axis by 20° (1e-9).
- Thickness table, 0012 (100 intervals) vs 2y_t(x) at the NACA stations: tolerance 1e-5 for
  x ≥ 0.0125, 1e-12 at x = 0. Measured max 3.8e-8 (at x = 0.05), 0 at x = 0, camber ≤ 3e-17.

### Error estimates (`property_estimates`)
Estimator: `error = 3·max(|P(2h, even) − P(h)|, |P(2h, odd) − P(h)|)`, Roache's two-grid GCI
with Fs = 3 and order 1 assumed ([NASA-NPARC-GCI]). Pre-registered test: |P(h) − exact| ≤ error
+ 1e-12 (+ 1e-9 for x of maxima) for every property with an exact reference: section
properties, max thickness/camber and their x, thickness at 0.0125/0.1/0.3/0.6/0.9, and the
0012 LE radius. Sections 0012, 2412 and 4415 at 50, 100 and 200 intervals.

The first estimator failed this test (see findings). The replacement was chosen on principle
(two-grid Fs, the worst order measured, both interleaved subsets). Its coverage was then
measured on the test sections and on held-out sections (0018, 6412, 2424, 4412, 1408, 0010 at
40/64/80/128/160/250/320 intervals), with the same properties and floors:

| Estimator | Cases not covered, test set (138) | Held-out set (644) | Median error/actual (test, held-out) |
|---|---|---|---|
| First version: three-level GCI, Fs = 1.25, observed p ∈ [1, 4], nested subsets | 32 | 125 | 1.4, 1.5 |
| Three-level GCI, Fs = 3, nested | 12 | 45 | 3.3, 3.5 |
| 1.25·\|P(2h) − P(h)\|, nested | 3 | 12 | 18, 19 |
| 3·\|P(2h) − P(h)\|, nested | 2 | 6 | 44, 45 |
| **Adopted:** 3·max over even and odd subsets | **0** | **0** | **51, 52** |

The cases not covered by nested estimators are at the NACA mean line's curvature jump (x = p).
There the x of maximum camber converges at first order and erratically: 2.2e-3 c error at 80
intervals for 4412, 6412 and 1408. A nested half-density subset shares the node nearest the
jump, so P(2h) − P(h) misses that error. The odd subset does not share it.

### CFD trailing-edge hint (`cfd_te_topology`)
| Input (60 intervals) | te | gap | recommended_grid | thin_base |
|---|---|---|---|---|
| 2412 open TE | blunt | 0.00252 | O-grid (alternative: `set_te_gap` 0 → C-grid) | — |
| 2412 closed TE | sharp | 0 | C-grid or O-grid | — |
| 0004 open TE | blunt | 0.00084 | O-grid | true (< 1e-3 c) |

### Follow-up first-run findings (tests or code changed after a first run)
1. **FLAP curve check (`test_deflect_flap_matches_xfoil_flap`), set of points checked.** For 2412 at 15°, one
   XFOIL output point was 8.04e-5 c from our curve (tolerance 5e-5). XFOIL's log names it:
   "SCHECK segment removed at I". `SCHECK` replaces two nodes of a short segment by their
   midpoint, which is off the curve by the segment's sagitta. This is not part of the flap
   definition. The check now excludes the nodes `SCHECK` names (at most 2) and prints their
   distance (8.0e-5, 9.6e-6, 1.1e-5). Tolerance unchanged.
2. **`test_edit_refusals` (properties suite, from 8e1d24a).** Its three `edit_not_implemented`
   cases are replaced by refusal cases of the implemented ops: flap hinge outside, δ = 2 rad,
   highpoints 1.5 and 0.02 (non-monotone map), smooth from 0.005 (nose), smooth to 1.0 (TE),
   smooth from > to.
3. **`move_highpoints` changed x by 1 ulp** (`test_highpoints_reach_targets_and_keep_values`
   requires x unchanged exactly). The code was fixed: points move along the chord normal,
   snapped to +y when the chord is horizontal within 1e-14, and points with Δy = 0 are not
   touched. The test is unchanged.
4. **Flap refusal case (`test_flap_refusals`).** The first "unresolved overlap" case
   (hinge (0.97, 0), 1.2 rad) is a valid geometry and was not refused; the premise was wrong. A grid
   scan of hinges and angles on 2412 found `flap_overlap_unresolved` only for hinges near the
   nose. The case is now (0.05, 0.02), 1.5 rad.
5. **Perimeter reference (`test_section_properties_converge_to_exact_integrals`).** The test's
   reference integrated |dr| with the contour orientation, so the upper surface counted
   negatively (reference ≈ 0). This was a bug in the reference: it now integrates every piece forwards.
   Tolerance unchanged.
6. **Convergence-order check, same test.** Pre-registered: each doubling reduces the error by
   ≥ 4 (order ≥ 2). For the cambered sections, ixx went 1.66e-7 → 1.53e-7 (2412, 50 → 100
   intervals) and 1.96e-8 → 1.49e-8 (100 → 200). The cause is the mean line's curvature jump
   at x = p: the spline's local error there depends on where the jump falls between nodes. The
   ȳ error, which enters ixx = ixx₀ − Aȳ², converges erratically (signs alternate). For cambered
   sections the order-2 claim is now checked over the three doublings together
   (error(200) ≤ error(25)/64). The symmetric section keeps the per-step check, and the 1e-6
   bound is unchanged for all.
7. **Error estimator (`test_error_estimates_bound_the_actual_error`).** The first estimator
   (three-level GCI, Fs = 1.25) underestimated 32 of 138 cases. Example: 0012 thickness at
   0.3, 50 intervals: actual 4.19e-8, estimate 1.72e-8. Two causes were found, and the code was
   changed (the test's criterion and floors are unchanged):
   - (a) max thickness and camber were located by a parabola through dense-grid samples. That
     sampling error is the same at every level (≈ 3e-7 c in x), so Richardson cannot see it.
     They are now located at the zero of the spline derivative (Brent), which also changes
     `GeometryProperties.max_thickness`/`max_camber` and their x by up to that amount;
   - (b) the estimator was replaced (previous subsection).
8. **CFD thin-base case (`test_blunt_te_cfd_hint`).** NACA 0006's open-TE gap is 0.00127 c, not
   < 1e-3 c as assumed (gap = 0.0211·t), so the premise was wrong. The case is now 0004 (0.00084 c).

Not a test change: `SurfaceCurve.s_at_x` now stops its Newton iteration at convergence (steps
≤ 1e-15·length), because every import computes the estimates. Import time for a 200-point file
fell from 0.41 s to 0.21 s.

## Fix round 1: verifier defects VA-1…VA-18 (PR #41)
The independent verification (`validation/reports/airfoil-import-verification.md`,
`origin/verify/airfoil-import` f1a151b, merged as e252c6e) found 18 defects, each pinned by a
strict xfail in `tests/verify_airfoil_import.py`. Every one is fixed below. Its marker is
removed in the fixing commit, so each is now a passing test. The verifier's E-1…E-4 are
unchanged. E-5 is discussed under "Deviations".

| Defect | Fix | Test(s) |
|---|---|---|
| VA-1 (high) extra numeric columns sniffed as ISES | A domain line must be exactly 4 or 5 finite numbers with XINL < XOUT and YBOT < YTOP, followed by a two-number line. An unlabelled row with more than two numbers is refused (`extra_columns`, replacing the `extra_columns_ignored` warning) | `test_va1_…`, `test_v2_no_silent_misread[selig_3_columns]`, `test_extra_columns_refused_never_reinterpreted`, `test_ises_domain_line_needs_its_exact_form`, corpus `extra_columns.dat` |
| VA-2 (high) `x yu x yl` read as 3 columns | Headers map to explicit layouts: `x y`; `x yu yl`/`x yl yu`; `x yu x yl`, `x yl x yu`, `xu yu xl yl`, `xl yl xu yu` (new info `table_upper_lower_xy_columns`). Any other header is refused (`table_header_unknown`). Rows must have exactly the header's column count | `test_va2_…`, `test_four_column_headers_read_each_surface_with_its_x`, `test_unknown_or_ambiguous_header_refused` |
| VA-18 (high) arc-length round-off crash | `LoopSpline` checks that the cumulative arc length is strictly increasing, exactly (`degenerate_spacing`). The importer merges consecutive points closer than 1e-12 × size (`near_duplicate_points_merged`). Coordinates beyond 1e12 are refused (`coordinate_out_of_range`) | `test_va18_…` (3 cases), `test_near_duplicate_points_merged`, `test_loop_spline_refuses_non_increasing_arc_length`, `test_mutated_corpus` (stress below) |
| VA-3 backwards sections | New check `backwards_section` (error): the wedge angle at the TE end exceeds 1.6 × the wedge angle at the far end (`end_wedges`, measurement below). Refused, not corrected: a mirror and a 180° rotation need different corrections | `test_va3_…` (3), `test_backwards_section_refused` (16), `test_end_wedge_ratio_separates_forward_and_backward` (27), `test_backwards_check_can_be_disabled_and_spares_symmetric_shapes` |
| VA-4 two-number first line → spike | New check `te_gap_implausible` (error, gap > 0.25 c, policy; `CheckSettings.max_te_gap`). The message names the numeric-name-line cause | `test_va4_…` (2), `test_two_number_first_line_spike_refused` (3) |
| VA-5 JSON/NACA overflow | JSON floats that overflow → `coordinate_out_of_range`; NACA parameters must be non-bool numbers in range (m ≤ 0.095, p ≤ 0.9, 0 < t ≤ 0.99); `OverflowError` → `invalid_definition` | `test_va5_…` (3), `test_extreme_values_raise_typed_errors` |
| VA-6 `int(inf)` in the Lednicer count test | finiteness checked first | `test_va6_…` (2) |
| VA-7 extreme magnitudes; text before a D-number on a domain line | `coordinate_out_of_range` (> 1e12, `ImportLimits.max_abs_coordinate`); domain values parsed only when all tokens are numbers | `test_va7_…` (3) |
| VA-8 lone surrogate in service text | encoding error → `AirfoilServiceError` (`invalid_request`) | `test_va8_…`, `test_service_lone_surrogate_typed` |
| VA-9 edit/constraint validation | Parameters must be finite non-bool reals with magnitude ≤ 1e6. Coordinates (n, 2) finite, ≥ 5 points, ≤ 1e12. `edits` and `constraints` must be lists; `thickness_at` x must lie in [0, 1]. Arithmetic failure or non-finite output → `edit_failed` | `test_va9_…` (5), `test_edit_and_constraint_validation_typed` (8) |
| VA-10 path errors | NUL in a path → `invalid_source`; open/read `OSError` → `file_unreadable` | `test_va10_…` (2), `test_path_errors_typed` |
| VA-11 LE-radius claim false in its domain | New estimator (degree-6 x(y) through the 7 LE nodes) and a derived domain h/r ≤ 0.2 and h ≤ 0.0338·√(2r). Derivation below | `test_va11_le_radius_domain`, `test_v46_…`, `test_le_radius_kink_error_matches_derivation` (12), `test_le_radius_claim_holds_in_the_derived_domain`, `test_le_resolved_domain_is_both_conditions` |
| VA-12 x of max camber of a symmetric section | Undefined below `CAMBER_RESOLUTION` = 1e-5 c (the stated camber tolerance): reported as 0, flagged `x_max_camber_defined=False`, not compared by repanel (`compared: false`). `camber_max_x` constraints fail; `move_highpoints` refuses a camber move | `test_va12_…`, `test_symmetric_x_max_camber_undefined_and_not_compared` |
| VA-13 decimal-comma code; flag ignored by 3-column tables | Decimal-comma detection tolerates inline comments and more columns; `decimal_comma` applies to every table layout | `test_va13a_…` (2), `test_va13b_…`, `test_decimal_comma_three_column_table` |
| VA-14 wrong TGAP error formula | Corrected in the module doc and in the table above to ½\|Δg\|·[(1+δ)e^{δk} + (1−δ)e^{−δk} − 2], δ = ½g·sin φ, k = 1/blend − 1 (≈ 1/blend²; 4.7e-6 c at blend 0.01 on NACA 9412, as XFOIL) | `test_va14_…` (re-pointed, below), `test_v5_tgap_error_follows_verifier_derivation` |
| VA-15 extreme-section list incomplete above 24 % | Exhaustive scan to t = 30 % (open and closed TE, 60 intervals). Refusals occur only for p = 1, with t ≥ 18 (m = 9), 19 (m = 8; 8119 open TE only), 22 (m = 7), 25 (m = 6) and 30 (m = 5), always `non_monotonic_surface`. Documented | `test_va15_…` (re-pointed), `test_v6_extreme_naca_refusals_match_documented_list` |
| VA-16 legacy `parse_dat` acceptance changed | The pre-T22-06 grammar is restored verbatim. The only change: a non-finite count line (`1e999 1e999`), which crashed with `OverflowError`, is refused as non-finite | `test_va16_…` (7), `test_v6_legacy_parse_dat_never_changes_an_accepted_result` (54), `test_legacy_parse_dat_refusals` (6) |
| VA-17 NUL padding after DOS EOF | The EOF byte is honoured before the NUL test (NULs after it are ignored, as the rest of the tail) | `test_va17_…`, `test_dos_eof_then_nul_padding_is_text` |

### VA-11: derivation of the LE-radius error and the resolution domain
Full text in `docs/modules/airfoil-import.md` ("LE radius: estimator and resolution domain").
In short:

1. **Why the spline was wrong.** A NACA-type nose y = a√x + b·x + … inverts to
   x(y) = y²/a² − (2b/a⁴)|y|³ + …. The |y|³ term makes the third derivative jump at the LE,
   so any smooth interpolant is biased at first order in h, not O((h/r)²) as first assumed.
   The arc-length spline's bias had either sign and reached ~1 % per point set, so the
   change between two point sets reached 2.57 % inside the old domain.
2. **Estimator.** Interpolate x(y) by a degree-6 polynomial through the 7 nodes nearest the
   LE (chord frame) and evaluate R = (1 + x'²)^{3/2}/|x''| at the spline LE. A higher-order
   local fit, as preferred in the brief. Two-sided fits, an |y|³ basis and Richardson
   extrapolation were tried and rejected: unstable on cambered sections, where the kink is not
   at the LEFIND point.
3. **Kink error.** The interpolant of |y|³ on nodes −3…3 is (3/5)y² + (5/12)y⁴ − (1/60)y⁶
   (exact rational solve), so its second derivative at 0 is G = 6/5 per unit spacing. The
   relative radius error is E_k = G·|b/a|·h/a = 0.509·h/√(2r) for b/a = −0.126/0.2969, an
   underestimate there (E_k has the sign of b: an overestimate for b > 0; corrected in fix
   round 3, VC-4). Measured/predicted on NACA 0006–0030 at 100–800 intervals: 0.973–0.999,
   independent of t.
4. **Smooth-nose error.** E_s is the interpolation error with no kink. Its worst case is a
   circle: 1.7e-5 / 2.2e-4 / 1.4e-3 / 6.6e-3 / 2.5e-2 / 0.26 at h/r = 0.10 / 0.15 / 0.20 /
   0.25 / 0.30 / 0.40. It is < 1e-6 for elliptic noses.
5. **Domain.** The kink bias has the same sign in both point sets, so
   |Δr/r| ≤ max(E_k) + E_s,in + E_s,out. Requiring ≤ 2 % gives h/r ≤ 0.2 (E_s ≤ 1.4e-3) and
   0.509·h/√(2r) ≤ 0.0172, i.e. h ≤ 0.0338·√(2r). The claim is made only then.
   Accuracy against the exact radius in the same domain: ≤ 1.86 %.
6. **Measured.** The sweep covered 24 sections (NACA 0004–0030, cambered 4-digit and 5-digit
   up to 9412 and 23021), 10 input resolutions (40–400 intervals), 11 output counts (61–401)
   and both spacings: 5 280 cases, with exact radii from the verifier's independent oracle.
   3 253 are resolved. Their worst change is 1.19 % and their worst error against the exact
   radius is 1.40 %; none exceeds 2 %. Unresolved cases are never `ok` (worst unresolved
   change 26 %, NACA 6409 from 40 intervals).
7. **Domain of validity.** NACA-type noses (|b/a| ≤ 0.4244) and smooth noses. A nose with a
   larger |b/a| has a proportionally larger kink term and is not covered.

Values in this report that the new estimator changes: NACA 0012 (200 intervals) r/t² = 1.0975
(was 1.0990; 1.1019 analytic, 1 % test). `set_le_radius` factor 2 gives ratio 2.0000038 (was
2.0029). The 30-case preservation table above has 24 resolved cases, worst change 0.53 %
(was 1.69 %). The 6 NACA 0006 cases remain unresolved and are flagged.

### VA-3: end-wedge measurement
The wedge at each end is the angle between the two surfaces' secants over arc length L…2L,
with L = 3 % of the half perimeter. At the TE, each surface is measured from its own end point.
At the far end, an adjacent segment across the chord direction (steepness < 0.5 and less than
half of the other side's) is treated as a gap.

The measurement covered 146 sections: NACA 4-digit 0006–0030 and cambered sections up to
9412 and 6424, open and closed TE, at 12, 40 and 120 stations; 5-digit 23012–44012; a diamond;
biconvex 5 % and 10 %; and `set_te_gap` flatbacks at gaps 0.02–0.2 c. Each was put through the
real assembly path.

| Input | TE/far-end wedge ratio |
|---|---|
| forward (as written, or rotated 30°) | ≤ 0.42 (worst 9412 and 6412 at 12 stations) |
| fore-aft symmetric (diamond, biconvex) | 1.0 in every frame: the x rule decides |
| mirrored in x, rotated 165°, 180°, 195° | ≥ 2.43 |

The threshold is 1.6, the geometric mean of 1 and 2.43, rounded down. The first version of the
far-end gap test used XFOIL-like steepness < 0.2. It missed the tilted 0.2 c flatback gap
(steepness 0.22: ratio 0.78, a misread), so the test was made relative before the threshold
was fixed.

### Robustness stress (`test_mutated_corpus` deterministic-green)
The three fuzz strategies of `tests/test_airfoil_import_fuzz.py` (mutated corpus, numeric
text, random bytes) were run outside pytest with 3 000 examples each per seed, no database, and
the same contract (`_check`). With all fixes up to VA-18 in place, seeds 0–11 gave 0 failures in
108 000 examples. On the final code (all fixes, centred normalisation), seeds 100–111 gave 0 failures in another 108 000 examples. The verifier measured 2 of 12 seeds failing
before the fix.

### Found during this round: normalisation conditioning (code fix)
The full suite's Hypothesis run found a pre-existing failure in
`test_normalisation_invariants`: NACA section scaled by 0.0117 and offset 771 (|offset|/scale
= 6.6e4), re-found LE 1.40e-10 c from the origin against the 1e-10 bound. The cause was that
the LE root was solved on a spline evaluated at coordinates near 771. The evaluation round-off
(ε·771) was amplified by the root's sensitivity, which the test's derivation ignored. The
tolerance was not changed. Instead, `normalise_coordinates` now works in a frame centred on the
first point. A floating-point difference is rounded relative to its result, so centring loses
nothing. The map is also applied elementwise (a BLAS matmul rounded two identical closed-TE
points differently, by 4e-19). Over 3 000 random transforms (scale 0.01–1000, offset ≤ 1000)
the worst re-found LE went from 9.9e-11 c to 3.9e-16 c, and re-normalisation moved points by
≤ 1.1e-14 c instead of 9.9e-11 c.

### Deviations from the brief, and tests changed after their first run
1. **E-5 marker removed** (the brief said to leave E-1…E-5 as they are). The centring fix makes
   E-5's assertion hold (re-normalisation moves ≤ 1e-12 c at |offset|/scale = 1e5). A strict
   xfail that passes fails the gate, so the marker was removed and the case now runs as a
   normal test, with a comment in the test file. E-1…E-4 are unchanged.
2. **Verifier tests re-pointed** (their premise changed; assertions in their docstrings):
   - `test_v6_unimplemented_edits_refused`: the three ops were implemented in 753ff98, so it
     now asserts finite coordinates and each op's diagnostic.
   - `test_va14_tgap_stated_estimate`: it asserted the old, wrong formula. It now checks that
     the doc and this report state the corrected formula and that the formula bounds the
     measured miss.
   - `test_va15_extreme_rule_beyond_24`: it asserted that 5130/6125/6130 import, but they are
     correctly refused. It now checks the refusal code and the documented list.
3. **Corpus.** `trailing_junk.dat` carried a `0.000 flag` column (expected
   `extra_columns_ignored`). It is split into a clean trailing-text case and a new refusal
   case `extra_columns.dat`.
4. **`test_repanel_preserves_quantities`.** The "unresolved" branch now uses the derived
   domain (h/r and the kink condition) instead of h/r alone. The tolerance is unchanged.
5. **New tests (`tests/test_airfoil_import_fixround1.py`).** Five test-construction errors
   were corrected after the first run; no tolerance changed:
   - `x z` and `a b` name no y column, so they are titles, not headers; replaced by real
     unsupported layouts;
   - the near-duplicate was inserted before its twin, so the kept point was the shifted one;
   - 1e16 + 1 is not representable, so that segment was really zero (`degenerate_points` was
     correct); the absorbed-segment case now uses a y-step;
   - a mirrored *loop* still has its TE at the ends; the backward case is now cut at the nose,
     as the importer's assembly cuts it;
   - the first line `0.5 1` is already refused by the order rule (`ambiguous_order`).

   Two tolerances were set from same-day exploratory measurements and are disclosed as such:
   kink measured/predicted within 5 % (measured 0.973–0.999), and end-wedge margins forward
   ≤ 0.5 and backward ≥ 2.0 (measured ≤ 0.42 and ≥ 2.43).
6. **Doc correction (follow-up, not a VA).** `move_highpoints` and `smooth` keep the LE
   *sample*, but the spline LE can move through the spline's non-locality (8.5e-8 c and
   7e-10 c measured). The doc said "the LE point is kept exactly"; it now says which point,
   and that the move is reported (`leading_edge_moved`).

Behaviour changes users will see:
- Unlabelled extra columns, unknown table headers, backwards sections and TE gaps over 0.25 c
  are refused.
- The legacy `parse_dat` refuses comments again.
- `le_radius` values change (new estimator, ≤ ~1 % at usual resolutions).
- `x_max_camber` is 0 and flagged for |camber| ≤ 1e-5 c.
- Normalised coordinates of offset or scaled inputs change by ≤ ~1e-10 c (centring).

## Fix round 2: verifier defects VB-1…VB-7 (PR #41)
The round-2 verification (`validation/reports/airfoil-import-verification.md`, "Round 2",
`origin/verify/airfoil-import-r2` a3de64a, merged as 66abfe2) confirmed fix round 1 and found
seven defects, each pinned by a strict xfail in `tests/verify_airfoil_import_r2.py`. Four
markers XPASSed after the fixes and were removed (VB-4a/b/c, VB-5, VB-6, VB-7: 9 tests). The
three LE-radius markers (VB-1, VB-2, VB-3) stay: each test asserts that its case is
*resolved* and then within the bound; with the corrected domain those cases are reported
unresolved, so the first assertion fails and the claim is no longer made there. The
corrected bound is checked by this round's tests instead (below). No verifier test body was
changed.

| Defect | Fix | Test(s) |
|---|---|---|
| VB-6 (high) LE-start loop of a tilted open-TE section gained a fake closed TE | The LE-start split works in the chord frame: far point = farthest from the end-point midpoint; each adjacent segment scored by \|Δ·ĉ\|/\|Δ\|; gap if < 0.5 and < ½ the other, closed TE if both ≥ 0.7, otherwise refused (`ambiguous_order`), never guessed. Rotation, scale and offset invariant | verifier `test_vb6_…` (2, marker removed), `test_vb6_reproducer_and_neighbours` (10), `test_vb6_every_degree_correct_or_refused` (6 sections × 360°, slow), `test_vb6_round_far_end_is_refused_not_split` |
| VB-4 backwards heuristic refused plates and accepted thin KT sections backwards | Two rules plus a warning band (`backwards_verdict`), thresholds set from a prototype measurement, rates measured on 5 121 files with the final code (below). Rule A: loop ends round (local angle ≥ 90°) and far end a wedge (≤ 60°) → refuse. Rule B: end-wedge ratio ≥ 1.6 and not a constant-thickness plate → refuse. Otherwise warn (`backwards_suspected`) when the ratio > 1.1 or the ends are ≥ 15° blunter than the far end, unless the far end is round and the ends a wedge. Called a heuristic in the code, the doc and the import specification below | verifier `test_vb4a/b/c` (5, markers removed), `test_r2_backwards_check_on_other_families`, `test_vb4_*` (7 tests, 77 cases) |
| VB-5 `set_te_gap(0)` crossed the TE | When the TGAP step would carry the end points past each other, it is shortened so they stop the same distance short: the gap reached keeps the size of XFOIL's miss (so the verifier's derivation test still holds to 1e-9) on the open side, and the result re-imports | verifier `test_vb5_…` (2, marker removed), `test_r2_tgap_miss_equals_xfoil_derivation` (unchanged, passes), `test_vb5_close_te_never_crosses_and_reimports` (30), `test_vb5_small_target_below_the_miss`, `test_vb5_tgap_vs_xfoil_open_side` (XFOIL oracle, 3 sections × 6 cases); round-1 oracle `test_v5_tgap_matches_xfoil_gdes[9412]` now a strict xfail (conflict, below) |
| VB-7 undocumented codes | `degenerate_points` and `leading_edge_not_interior` documented with their causes; an AST scan now checks every literal code the package raises against the doc | verifier `test_vb7_…` (marker removed), `test_vb7_every_raised_code_is_documented` |
| VB-1 accuracy bound assumed an LE node | Off-node constant derived exactly: G(σ) rises from 6/5 to 20791/11520 = 1.8048 at σ = ½, and that is the supremum over all 7-node stencils measured by their longest gap. Bound restated with it; domain tightened to h ≤ 0.0211·√(2r) | `test_vb1_kink_constant_exact`, `test_vb1_vb3_claim_on_off_node_family` (slow; the verifier's β = (k + ¼)π/n family), verifier `test_r2_accuracy_claim_…` (passes); verifier `test_vb1_…` stays xfailed (its case is now unresolved); verifier `test_r2_preservation_claim_naca_families` strict xfail (coverage floor, below), replaced by `test_r2_preservation_claim_naca_families_stencil_h` |
| VB-2 h from the two LE panels only | h is the longest of the six panels of the 7-node stencil | `test_vb2_h_is_the_longest_stencil_panel`; verifier `test_vb2_…` stays xfailed (now unresolved) |
| VB-3 any nose reported resolved | `le_kink_ratio` estimates \|b/a\| from the stencil (the \|y\|³ coefficient of a 1, y…y⁵, \|y\|³ fit); resolved needs ≤ 0.45, otherwise `unresolved_reason` says so. The bound is derived for \|b/a\| ≤ 0.45 | `test_vb3_kink_ratio_estimate_and_guard`; verifier `test_vb3_…` stays xfailed (now unresolved, with the reason) |
| N-R2-1 (note) | Doc: the VA-15 list grows with input resolution | doc only |
| N-R2-2 (note) | Brought within the bound by the \|b/a\| guard: 324 NACA 6-series cases (9 sections), 35 resolved, worst 0.46 %; every larger change (up to 24.7 %, including 64-021 and 65-021) reported unresolved. Doc states this sample only | measurement (scratch, below) |

### VB-6: proof of the split
Every rotation 0–359° (scale 2.3, offset (5, −3)) of LE-start rows, compared with the
importer's result for the unrotated Selig file (scratch sweep, then
`test_vb6_every_degree_correct_or_refused`):

| Section (LE-start rows) | Imported, identical to the Selig import (≤ 1e-9) | Refused `ambiguous_order` | Refused `backwards_section` | Misread |
|---|---|---|---|---|
| NACA 0009, 24 stations | 141 | 78 | 141 | 0 |
| NACA 0012, 60 | 124 | 112 | 124 | 0 |
| NACA 0006, 12 | 156 | 48 | 156 | 0 |
| NACA 2412, 100 | 121 | 118 | 121 | 0 |
| NACA 4415, 30 | 118 | 124 | 118 | 0 |
| NACA 9409, 12 | 140 | 80 | 140 | 0 |
| Kármán–Trefftz, closed TE | 115 | 130 | 115 | 0 |
| Kármán–Trefftz, thin (VB-4c) | 126 | 108 | 126 | 0 |
| Plate t = 3 %, 0.1 c bevel | 132 | 96 | 132 | 0 |
| Flatback, gap 0.1 c | 101 | 158 | 101 | 0 |
| Flatback, gap 0.24 c | 100 | 160 | 100 | 0 |
| CST supercritical (verifier) | 133 | 94 | 133 | 0 |
| **Total (4 320 files)** | **1 507** | **1 306** | **1 507** | **0** |

The reproducer (the verifier's tilted open-TE section) and its neighbours are tested at 1e-12
in `test_vb6_reproducer_and_neighbours`. Six of these sections run at every degree in the slow
`test_vb6_every_degree_correct_or_refused`.

The reference is the importer's own Selig-order result, not the verifier's spline-LE
normalisation, because a coarse cambered section (9409 at 12 stations) is normalised at the
LE sample (`le_sample`), which the verifier's own-norm oracle does not do; the first sweep
against that oracle flagged four such rotations, and they agreed with the unrotated import to
4.4e-16.

### VB-4: the heuristic and its measured rates
Full description and the table by family: module doc, "Backwards-section heuristic". It is
measured by `validation/cross_checks/airfoil_backwards_rates.py` on the final code. The 569
sections are each read 3 ways forwards and 6 ways backwards, giving 1 707 forward and 3 414
backward files. The 99 families-code sections came from `feat/airfoil-families`, which is not
on this branch.

| | Forward (1 707) | Backward (3 414) |
|---|---|---|
| Refused by the heuristic (`backwards_section`) | **0** | 1 850 |
| Refused earlier (`ambiguous_order`; VB-6 split) | 1 (diamond LE-start, as before this round) | 1 318 |
| Refused by policy (`te_gap_implausible`, gap 0.35 c) | 3 | 0 |
| Warned (`backwards_suspected`), imported | 63 (3.7 %): 57 sharp-nosed plates, 6 thick bevelled plates | 114 (3.3 %) |
| Accepted silently | 1 640 | 132 (3.9 %): 120 sharp-nosed plates, 8 ellipses, 4 diamond; **0 of the other 3 204** |

Margins, measured on the loop the importer checks:

| Measure | Forward value | Backward value | Rule |
|---|---|---|---|
| End-wedge ratio, non-plate sections not caught by rule A | max 0.887 (Kármán–Trefftz); symmetric shapes 1.0 | min 1.183 (Kármán–Trefftz) | warn > 1.1, refuse ≥ 1.6 |
| Local angle at a wedge TE | max 77.3° (thick bevelled plate; NACA 6A 56°) | — | rule A needs ≥ 90° at the ends and ≤ 60° at the far end |

The verifier's VB-4 cases are covered as follows:
- plates forward: 0 refusals; the R2 plates import clean;
- thin Kármán–Trefftz sections backwards: refused or warned, never silent;
- coarse sections backwards: flagged.

### VB-1…VB-3: corrected derivation and measurement
Full text in the module doc ("LE radius: estimator and resolution domain").
- G(σ) in exact rationals: 6/5 at σ = 0, 1.3646 at 0.2, 1.5228 at 0.3, 20791/11520 = 1.8048
  at ½. An 8-node stencil chosen on the LE's side does not help (also 1.8048 at ½).
- Supremum over non-uniform 7-node stencils (h = longest gap, LE within half a gap of node j):
  1.8048, attained at uniform spacing, σ = ½ (Nelder–Mead, 800 random starts).
- Smooth-nose term on non-uniform stencils: identical maxima to uniform spacing (1.712e-5,
  2.168e-4, 1.422e-3 at h/r = 0.1, 0.15, 0.2).
- Removing the kink in the estimator (an explicit |y|³ basis term) was tried and rejected:
  exact on symmetric NACA noses, but up to 3 % worse on cambered noses (the kink is not at
  the LE there) and 30 % on large-|b/a| noses.
- Re-measured claim: the round-2 sample (`va11r2`, scratch; rerun on the final code) has 4 824 cases:
- the sections: 17 NACA 4/5-digit sections in 4 point kinds (cosine with an LE node, LE a
  quarter-gap off, jitter, uniform arc), plus 6 modified-4-digit noses, 4 ellipses and an
  extra-LE-point set;
- 6 input resolutions (36–300) × 4 output counts (121–401) × 2 spacings.

Of these, 1 775 are resolved, all with poly6 on both sides.

| Family | Cases | Resolved | Worst preservation | Worst accuracy |
|---|---|---|---|---|
| NACA 4/5-digit | 3 264 | 1 486 | 0.77 % | 1.31 % |
| modified 4-digit noses | 864 | 80 (only \|b/a\| ≤ 0.45 noses) | 0.55 % | 0.89 % |
| ellipses | 576 | 173 | 0.84 % | 0.84 % |
| extra LE point | 120 | 36 | 0.28 % | 0.79 % |

Nothing exceeds the claim (2 % preservation, 1.86 % accuracy). The worst cases are:
- preservation: an ellipse b = 0.06, LE a quarter-gap off, 220 → 241 cosine;
- accuracy: NACA 0012, off-node, 100 → 241 curvature.

These numbers hold for this sample only. The unresolved reasons, first failing condition
counted:
- h/r: 2 457;
- the kink condition on h: 171;
- the |b/a| guard: 421.

The guard also flags some symmetric NACA cases (estimate 0.45–0.79 on jittered or coarse
inputs; conservative).

NACA 6-series (N-R2-2, scratch `six_meas`, families-code curves): 9 sections (63-012,
64-212, 65-410, 66-015, 64-021, 65-021, 63-018, 64-006, 65-006) × 6 input resolutions
(40–300) × 3 output counts × 2 spacings, 324 cases. 35 are resolved, worst change 0.46 %.
Every larger change (up to 24.7 %) is reported unresolved: 64-021 and 65-021 by the guard
(estimated |b/a| ≈ 2.1 and 3.1), the cambered 64-212 and 65-410 by estimates of 25–45.

### Deviations from the brief, and tests changed after their first run
- **No verifier test body changed.** Only the 9 XPASSing strict-xfail markers of
  `tests/verify_airfoil_import_r2.py` (VB-4a/b/c, VB-5, VB-6, VB-7) were removed.
- **Heuristic thresholds chosen from the prototype measurement, before the tests:** the plate
  window was first x = 0.25–0.75. That missed sharp plates with a 0.2 c bevel (the bevel
  reaches x = 0.8 − …), so it became 0.35–0.65. The 15° end-angle warning threshold was set
  after the prototype left 8 coarse (12-station) families-code sections backwards and silent
  (end-angle difference 16–25°, ratio 1.03–1.04). Both were fixed before the rate run reported
  below, which uses the final code.
- **Round-1 tests changed after their first run on the round-2 code** (bodies of tests written
  by this branch's implementer, not the verifier's):
  - `test_backwards_section_refused[0006-mirror]` expected `backwards_section` and got
    `ambiguous_order`. The VB-6 split now refuses an LE-start loop whose far end is round
    (it cannot tell the TE), before the checks run. The test now accepts either typed
    refusal; it still fails on any import.
  - `test_le_resolved_domain_is_both_conditions` hard-coded the old kink constant 0.0338; it
    now uses `LE_KINK_RESOLUTION` (0.0211, VB-1) and also checks just outside it.
  - `test_le_radius_kink_error_matches_derivation` (3 of 12 cases failed: measured/predicted
    off by 7.6–25 %). Its h came from `_le_h_over_r`, which since VB-2 returns the longest
    panel of the stencil (the bound's h), not the LE-node spacing of the derivation. The test
    now computes the derivation's h itself, as `_le_h_over_r` did before; the 5 % tolerance is
    unchanged and all 12 cases pass. The sanity assertion I added (LE spacing ≤ longest panel)
    failed on NACA 0030 where the two are equal to round-off; it now allows 1e-12 relative.
  - The slow `test_le_radius_claim_holds_in_the_derived_domain` docstring states the new
    domain; its body and its `n_res ≥ 100` are unchanged.
- **This round's new tests changed after their first run:**
  - two tests read `e.value.message`; the exception keeps it in `e.value.diagnostic.message`;
  - `test_vb4_verdict_rules_and_disable` called `backwards_verdict` on
    `normalise_coordinates` output. That function turns a 180°-rotated loop back to forward on
    its own (the far point is its LE), so the verdict saw a forward plate. The rule-A cases now
    go through `import_airfoil` (the loop the importer assembles and checks) with the same
    assertions. The mirrored NACA 4415 meant for rule B is refused by rule A, so rule B is now
    tested on a mirrored 12-station NACA 0006 (end angle 65°, ratio 2.7).
- **Rate corpus.** The committed script `validation/cross_checks/airfoil_backwards_rates.py`
  fixes a scratch-version bug: a negative bevel (closing to the camber line) compared
  x > 1 − b and never applied, so those plates had no bevel. The published rates are from the
  committed script on the final code.
- **Two verifier tests now conflict with mandated round-2 behaviour.** Each got a strict xfail
  marker naming the reason (the test bodies are unchanged), and a new test keeps what it checked:
  - `tests/verify_airfoil_import.py::test_v5_tgap_matches_xfoil_gdes[9412]` (round 1, opt-in
    XFOIL oracle) requires every point within 1e-6 c of XFOIL TGAP, including gap 0 at blend
    0.01. There XFOIL carries the TE points past each other by its miss (1.594e-6 c on 9412).
    VB-5 requires no crossing, and `test_r2_tgap_miss_equals_xfoil_derivation` requires |gap| =
    the miss. With both, the two end points together move 2 × the miss from XFOIL's, so one
    moves ≥ 1.59e-6 > 1e-6: the three requirements cannot all hold on 9412. Measured: 1.57e-6
    on that case; every non-crossing case on 2412, 4415 and 9412 within 4.9e-7, and every other
    crossing case within 6.4e-7. `2412` stays unmarked and passes.
    `test_vb5_tgap_vs_xfoil_open_side` (new, XFOIL oracle) checks:
    - non-crossing cases within 1e-6 (unchanged tolerance);
    - in crossing cases, |gap| equal to XFOIL's within 2e-7 (four rounded 7-digit
      coordinates), on the open side, with every point within 1e-6 + |gap|.
  - `tests/verify_airfoil_import_r2.py::test_r2_preservation_claim_naca_families` asserts a
    floor of 300 resolved cases out of its 720.
    - Under the VB-2 stencil h, 287 resolve. Of the unresolved cases, 410 fail h/r ≤ 0.2 (input or output), 18
      fail the kink condition, and 5 fail only the |b/a| guard.
    - No resolved case exceeds 2 %.
    - The domain cannot be widened: its error budget is used to 1.998 %.
    - `test_r2_preservation_claim_naca_families_stencil_h` (new, slow) runs the same sample with
      the same claim checks, plus a non-empty `unresolved_reason`. Its floor, 280, was set
      **after** measuring 287.
- **Round-1 coverage floor:** `test_le_radius_claim_holds_in_the_derived_domain` (this
  branch's) resolves 84 of 192 cases under the round-2 domain (100 before); its floor went from
  100 to 80 after that measurement. Its 2 % and 1.86 % tolerances are unchanged and hold.

## Fix round 3: verifier defects VC-1…VC-4 (PR #41)
The round-3 verification (`validation/reports/airfoil-import-verification.md`, "Round 3",
`origin/verify/airfoil-import-r3` 73466c5, merged as 31077f5) found four defects, each pinned
by a strict xfail in `tests/verify_airfoil_import_r3.py`. VC-1, VC-2 (3 tests) and VC-3
XPASSed after the fixes and their markers were removed. VC-4's test asserts the old claim
(the fit never overestimates); the behaviour it pins is real and now documented, so it stays
a strict xfail. One verifier test body was changed (below). The three VB xfails kept by fix
round 2 were deleted (below). New tests: `tests/test_airfoil_import_fixround3.py`
(278 tests).

| Defect | Fix | Test(s) |
|---|---|---|
| VC-1 (high) a TE row listed twice in an LE-start file was taken as the TE gap (fabricated closed TE) | Duplicate rows are removed **before** the surface-order rule. Tolerance (`duplicate_tolerance`): max(½ u, 1e-12 × size, 64 ε × max\|coordinate\|), u = the file's printed precision (largest 10⁻ᵈ grid all values lie on), compared per coordinate; on fixed-decimal data only repeated rows can merge. The LE-start split also refuses (`ambiguous_order`) if a segment at the far point is no longer than the tolerance, so a zero-length segment is never the gap. The blank-line split is located by line number, so it survives the earlier dedupe | verifier `test_vc1_…` (marker removed); `test_vc1_duplicate_rows_import_as_the_section` (252 cases: 3 sections × 7 positions incl. LE, TE in TE-start files, triplicates × LE/TE-start × 3 angles × repr/6-decimal), `…_verifier_reproducer_gap_and_count`, `…_near_exact_duplicate_merged`, `…_near_exact_duplicate_far_from_origin` (2), `…_tolerance_from_printed_precision`, `…_split_never_takes_a_zero_length_segment_as_the_gap`, `…_orientation_area_centred_far_from_origin` (2); sweep below |
| VC-2 (medium) ambiguous backward readings accepted silently | Round 2's warning band replaced. After rules A and B: accept if **clearly forward**, i.e. the heuristic would refuse the opposite reading (rule A mirrored: far end round, loop ends a wedge; rule B mirrored: not a plate and ratio ≤ 1/1.6); accept if **orientation-invariant** (`checks.orientation_invariant`: closed TE ≤ 1e-6 c and the contour equals its mirror image and its 180° rotation within 1e-6 c, exact point-to-polygon distance both ways); otherwise warn `backwards_suspected` | verifier `test_vc2_…` (3, markers removed), `test_r3_vc2_backward_readings_really_differ` (re-pointed, below); `test_vc2_diamond_reads_the_same_either_way_and_is_silent` (4), `…_ambiguous_readings_are_warned_never_silent` (2), `…_clearly_forward_sections_stay_silent`, `…_clearly_forward_by_rule_b` (3), `…_rule_b_boundary_is_the_reciprocal_threshold`, `…_contour_distance_is_exact`, `…_orientation_invariance_test`, `…_verdict_data_and_disable`; rates and sweep below |
| VC-3 (low) the doc-code guard saw only literal raises | AST scan of every module of `aeroforge.airfoil`: first argument of `Diagnostic`, `AirfoilImportError`, `EditRejectedError`, `_err`; every `code=` keyword; `code` parameter defaults; (code, severity) tables. 89 codes, all documented. Round 2's guard now uses the same scan | verifier `test_vc3_…` (marker removed); `test_vc3_every_emitted_code_is_documented`; `test_vc3_mutation_deleting_any_documented_code_turns_the_guard_red` (removes each of the 89 emitted codes from the doc text in turn, every backticked occurrence: the guard then reports exactly that code); `test_vc3_scan_covers_every_code_seen_at_run_time` (corpus fixtures and edits: every code observed is one the scan found) |
| VC-4 (low) "always an underestimate" | Text corrected in the module doc, `checks.le_radius_fit`, `repanel` and the import specification below: the kink error has the sign of b (under for b < 0, NACA-type; over for b > 0, +0.38 % at b/a = +0.4); the bound holds either way (same sign before and after) | `test_vc4_kink_error_sign_follows_b_and_docs_say_so`; verifier `test_vc4_…` stays a strict xfail (the overestimate is real) |
| Kept VB-1/VB-2/VB-3 xfails could never XPASS | Deleted from `verify_airfoil_import_r2.py` (helpers kept). Their cases are asserted fixed, i.e. reported unresolved with the right reason (h/r for VB-1 and VB-2, \|b/a\| for VB-3), by the verifier's `test_r3_kept_vb_xfails_fall_outside_the_domain`, which already covers them, so no duplicate was added | verifier `test_r3_kept_vb_xfails_fall_outside_the_domain` |
| N-R3-4 PR text cited "4 pre-existing E-6" oracle xfails | They are the 4 parametrisations of `verify_geometry_recheck_orientation.py::test_e6_aero_translation_agrees_for_sigma_minus_one` (geometry defect RC1). Corrected in the round-2 gate paragraph and the PR text | text only |

### Found during this round (fixed)
- **Shoelace area far from the origin.** The orientation sum was computed on raw coordinates;
  a 1e-3 chord at x = 1e4 gave exactly 0 (false `zero_area`; 0.2 % off at 1e3), and a wrong
  sign would misorient the loop silently. It is now computed on centred coordinates
  (`test_vc1_orientation_area_centred_far_from_origin`).
- **`checks._contour_distance`** first checked only the two segments at each sample's nearest
  vertex: an upper bound (safe for the invariance claim, which could only fail), but it
  reported 1.3e-3 for identical double-wedge contours. It is now exact: segments at every
  vertex within (bound + half the longest segment) are checked
  (`test_vc2_contour_distance_is_exact`, against brute force).

### VC-1: the verifier's duplicate-row sweep, re-run
The verifier's sections, file kinds, angle stream and transforms (`airfoil_import_r3_study`),
outcomes classified by the verifier's `classify`, plus four extra kinds (scratch
`dupsweep.py`):

| Unambiguous sections (26), 6 240 files each | Correct | Refused | Misread |
|---|---|---|---|
| duplicated TE row (verifier: 376 misread, 365 silent) | 2 355 | 3 885 | **0** |
| duplicated LE row | 2 372 | 3 868 | 0 |
| duplicated interior row | 2 291 | 3 948 | 1 (see below) |
| TE row three times | 2 314 | 3 926 | 0 |
| LE row three times | 2 272 | 3 968 | 0 |
| both TE rows doubled | 2 409 | 3 831 | 0 |
| TE row repeated with a 1e-15 relative change | 2 314 | 3 926 | 0 (1 077 before the round-off floor) |

Rows 1, 2, 4, 5 and 6 were run before the round-off floor and the rule-B change; the floor
only widens near-duplicate merging (exact repeats are merged either way) and VC-2 changes only
warnings. Rows 3 and 7 were re-run with the floor (row 3: identical counts). The final-code
sweep below covers rows 1–3 again.

The one "misread" (naca4415c/55, LE-start CW, 349.928°) is the classifier's bookkeeping, not
the import: its two closed-TE rows differ by 1.8e-12 (one ulp at y ≈ 8 684) and are merged
as intended, so the classifier's exact-coordinate lookup cannot name the kept copy; the
coordinates equal the reference to 1.1e-14 c.

### VC-2: rates re-measured
`validation/cross_checks/airfoil_backwards_rates.py` (now also reports why each silent
forward file is silent and the invariance distance of each silent backward file) on the same
1 707 forward and 3 414 backward files as round 2, final code:

| | Round 2 | First VC-2 code (rule A only) | Final |
|---|---|---|---|
| Forward accepted | 1 640 | 1 440 | 1 575 (1 430 rule A, 135 rule B, 10 invariant) |
| Forward warned | 63 (3.7 %) | 248 (14.5 %) | **113 (6.6 %)**, +50 |
| Forward refused | 4 | 19 | 19 (16 `ambiguous_order`, 3 `te_gap_implausible`) |
| Backward refused | 3 168 | 3 168 | 3 168 (92.8 %) |
| Backward warned | 114 | 242 | 242 (7.1 %) |
| Backward silent | 132 (128 a different airfoil) | 4 | **4** (all the diamond, invariant to ≤ 5.6e-17 c) |

The 15 extra forward refusals are LE-start files of closed-TE sections with a round or cut far
end (ellipses, eggs, round-TE NACA 0012, closed 6A sections, one thick plate). The sample's
LE-start files list the closure row twice. Round 2 accepted them only through the VC-1
mechanism (the repeat taken as a zero-length "gap", right by chance for a closed TE). A
repeat cannot be trusted as a closure marker (that is VC-1 on an open TE), so they are now
judged by geometry and refused with the advice to start the file at the TE. Group table and
margins: module doc, "Backwards-section heuristic".

### Final code: the verifier's rotation sweep, re-run
Scratch `vc2sweep.py`: every R3 section (26 unambiguous, 3 ambiguous) × 5 file kinds × the
verifier's 360 seeded angles (clean) plus every perturbation × 48 angles, the verifier's
transforms; 100 920 files. Unambiguous files are classified by the verifier's `classify`
(order and coordinates); for the ambiguous sections, a file imported without a warning must be
the same airfoil as the forward import (verifier's `polyline_distance` ≤ 1e-6 c + 10 × the
noise σ).

| Unambiguous (26) | Files | Correct | Refused | Misread |
|---|---|---|---|---|
| clean | 46 800 | 17 651 | 29 148 | 1 (bookkeeping, below) |
| rounded to 6 / 5 decimals | 12 480 | 4 638 | 7 842 | 0 |
| duplicated interior / LE / TE row | 18 720 | 7 018 | 11 701 | 1 (bookkeeping, above) |
| noise σ = 1e-6 / 1e-5 c | 12 480 | 3 613 | 8 677 | 190, the verifier's round-3 count (closed TEs at noise level) |

| Ambiguous (verifier's 3) | Refused | Warned | Silent, same airfoil | Silent, different airfoil |
|---|---|---|---|---|
| double-wedge plate | 469 | 978 | 2 033 (worst 8.6e-7 c) | **0** |
| round-ended 3 % arc plate | 2 111 | 1 369 | 0 | **0** |
| sharp nose, upper bevel, flat | 461 | 3 019 | 0 | **0** |

Round 3 found 2 451 silent order misreads on these three sections; now none. The clean
"misread" (naca4415c/55, LE-start, 351.185°) is the same bookkeeping case as the duplicate
sweep's: the closed-TE rows differ by 1.1e-13 (one ulp at 5 081), are merged, and the result
equals the reference to 4.0e-15 c.

### Deviations, and changes after a first run
- **Clearly forward by rule B (code, after measuring).** The first VC-2 code called a reading
  clearly forward only when the opposite reading failed rule A. Measured: 248 forward
  warnings (14.5 %), 135 of them sections whose opposite reading rule B refuses (mostly
  12-station NACA files, whose nose is one polygon vertex of 46–89°). Such a reading is not a
  guess, so the definition was widened to "the heuristic would refuse the opposite reading".
  Backward silent accepts stayed at 4; the margin to the nearest backward ratio is 1.89×.
- **Round-off floor of the duplicate tolerance (code, after the sweep).** The first VC-1 code
  used max(½ u, 1e-12 × size); the extra sweep kind "TE row repeated 1e-15 relative off"
  misread 1 077 of 6 240 files (offsets up to 1e4 × the chord). 64 ε × max|coordinate| added.
- **`orientation_invariant`** first returned after the mirror test only (found by its unit
  test before any sweep); it now always measures both the mirror and the 180° rotation.
- **Tests changed after their first run:**
  - `test_vc3_scan_covers_every_code_seen_at_run_time`: wrong edit API in the first version
    (`EditResult` has no `codes()`; flap angle in radians; smooth range names). The checks
    are unchanged.
  - `test_vc1_near_exact_duplicate_far_from_origin`: read `properties` (first version used a
    non-existent attribute).
  - `test_vc1_orientation_area_centred_far_from_origin`: the first version expected max
    camber 0.02 ± 2e-4; a 40-point NACA 2412 loop gives 0.0191 at the origin too. Now
    compared with the same section imported at the origin, to 1e-6 (tighter).
  - `test_airfoil_import_fixround2.py`: removed the import and assertion of
    `END_ANGLE_WARN_DEG` (the warning band it belonged to was replaced, VC-2);
    `test_vb7_every_raised_code_is_documented` now uses the round-3 scan and its doc regex
    accepts digits (`encoding_utf16` was emitted and documented but not matched).
  - Verifier `test_r3_vc2_backward_readings_really_differ`: its three outcome checks were
    "accepted" (the defect, as evidence); re-pointed to "warned" (the fix). Its distance
    checks are unchanged.
  - Verifier `verify_airfoil_import_r2.py`: `test_vb1_…`, `test_vb2_…`, `test_vb3_…` and their
    markers deleted (above).

## Not done (T22-06 scope from design §2)
- Verify/avl-xfoil defect D2 (the XFOIL adapter passes un-normalised coordinates) is not fixed
  here. The adapter lives on the solver branches; this branch provides the normaliser they
  should call.
- `aeroforge.geometry.airfoil.normalize_coordinates` still defaults to the sample LE (see the
  import specification below).
- HTTP/MCP endpoints are not wired (feat/service #31 is unmerged). There is a use-case function
  and an integration note. The #31 and #35 merge conflicts are not pre-resolved.
- External flap hinges (outside the section) are not supported (refused).
- (Done in the follow-up: `deflect_flap`, `move_highpoints`, `smooth`, section moments of area,
  thickness table, error estimates, CFD TE hint.)

## Proposed airfoil file import specification (fix-round-3 text, 2026-12-10: refusal policy, leading edge, normaliser default)
(Revised in fix round 2: the LE-radius clause, the refusal and heuristic clause, the code list
and the `set_te_gap` clause. Revised in fix round 3: the backwards heuristic (VC-2), the
code-list guard (VC-3) and the sign of the LE kink error (VC-4).)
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
  2e-3 c (x of max camber only where |max camber| > 1e-5 c; below that it is undefined and
  flagged), and the TE gap to 1e-12 (for ≥ 121 nodes from smooth data).
* LE radius (revised in fix rounds 1–3, VA-11, VB-1…VB-3, VC-4): measured by the degree-6
  interpolant of x(y) through the 7 nodes nearest the LE. It is claimed to 2 % (preservation)
  and 1.86 % (accuracy) only where both point sets satisfy h/r ≤ 0.2 and h ≤ 0.0211·√(2r),
  with h the **longest panel of the 7-node stencil**, and only for noses of NACA 4/5-digit
  type, |b/a| ≤ 0.45 in y = a√x + b·x + … (NACA: 0.4244), which the importer estimates from the
  same stencil. The bounds are derived from the |y|³ kink of such noses (error ≤
  1.8048·|b/a|·h/√(2r); 1.8048 = 20791/11520 is the worst node placement, the LE half-way
  between nodes) plus the smooth-nose interpolation error. The kink error has the sign of b:
  an underestimate of the radius for b < 0 (NACA-type noses), an overestimate for b > 0
  (+0.38 % measured at b/a = +0.4, 300 intervals, LE half-way between nodes). For one nose
  the sign is the same before and after repaneling, so the preservation bound holds either
  way. Elsewhere the radius
  is reported `resolved: false` with the reason and not claimed. The |b/a| estimate is reliable
  on symmetric noses; on cambered noses it is a plausibility guard. Measured worst (round-2
  sample of 4 824 cases, 1 775 resolved; these numbers hold for that sample only): 0.84 %
  preservation, 1.31 % accuracy.
* Refusals added in fix rounds 1–3: unlabelled extra columns (`extra_columns`), unknown table
  headers (`table_header_unknown`), TE gaps over 0.25 c (`te_gap_implausible`), coordinates
  beyond 1e12 (`coordinate_out_of_range`), LE-start loops whose trailing edge cannot be told
  apart (`ambiguous_order`; duplicate rows are removed first, so a repeated row is never taken
  for the TE gap), and backwards sections (`backwards_section`). The last is a **heuristic**
  on the two ends of the loop: a round end with a wedge at the far end (rule A), or an
  end-wedge ratio ≥ 1.6 on a section that is not a constant-thickness plate (rule B), is
  refused. A reading is imported without a warning only if the heuristic would refuse the
  opposite reading (clearly forward: by rule A, or by rule B at a ratio ≤ 1/1.6), or if the
  section is the same airfoil either way round (closed TE, and the contour coincides with its
  mirror image and its 180° rotation within 1e-6 c, e.g. a diamond). Every other reading is
  imported as written with the warning `backwards_suspected` (fix round 3, VC-2). Measured
  over 1 707 forward and 3 414 backward files (the sample in the module doc; these rates hold
  for that sample only): no forward file refused by the heuristic; 113 forward files (6.6 %)
  warned (89 sharp-nosed plates, 6 files of one thick plate, 18 Kármán–Trefftz and coarse
  modified-4-digit/16-series files whose ends do not decide); of the backward files 92.8 %
  refused, 7.1 % warned and 4 (0.1 %) accepted silently, all of them a diamond that reads as
  the same airfoil. Fore-aft symmetric shapes and plates whose ends are alike cannot be told
  from their mirror images by geometry. `CheckSettings(max_end_wedge_ratio=None)` turns the
  heuristic off, e.g. for a section whose trailing edge is blunter than its nose.
* Every failure raises a typed error with a named code, and every diagnostic has a named code.
  All codes are listed in `docs/modules/airfoil-import.md` ("Diagnostics": refusal codes,
  check errors and warnings, repairs and observations, edit results). A test scans the
  source of `aeroforge.airfoil` (AST: the first argument of every diagnostic and error
  constructor, every `code=` keyword, `code` parameter defaults and (code, severity) tables)
  and fails if any code it finds is not in that list. It is mutation-checked: deleting any one
  documented code turns it red. A second test checks that every code seen at run time over
  the import corpus and the edits is one the scan found.
* `set_te_gap` follows XFOIL `TGAP`, including its gap miss
  ½|Δg|·[(1+δ)e^{δk} + (1−δ)e^{−δk} − 2] (δ = ½g·sin φ, k = 1/blend − 1; ≈ 1/blend², 4.7e-6 c
  at blend 0.01 on NACA 9412). One deviation: closing to a gap smaller than the miss (e.g. 0 at
  a small blend) would carry the TE points past each other, as XFOIL does, and the result would
  be refused on re-import. AeroForge stops the points the same distance short instead (the TE
  stays open by the miss; on NACA 9412 at blend 0.01 the end points then differ from
  XFOIL's by 1.6e-6 c). A second application shrinks the miss (4.7e-8 c on 9412, measured).

### Proposed addendum: flap deflection (follow-up; not part of the accepted specification)
* `deflect_flap` re-implements XFOIL GDES `FLAP`:
  - break points as in XFOIL `SSS`;
  - an arc fills the opening surface; the overlap on the closing surface is trimmed;
  - nodes near a break are dropped (0.2 × spacing);
  - it does **not** apply XFOIL's `SCHECK` midpoint merge, which moves nodes off the surface;
  - the hinge must be inside the section;
  - the point count changes and is reported.
* `move_highpoints` re-implements XFOIL GDES `HIGH` (the `SPLINA` cubic x-map of thickness and
  camber at equal x; x of every point kept). Near the nose (x < 0.05) it differs from XFOIL by up to 5e-4 c,
  because XFOIL splines thickness in x.
* `smooth` is an AeroForge construction:
  - quintic Hermite (C²) replacement of y(x) between two stations;
  - everything outside is kept exactly;
  - the shape change is bounded by the Hermite remainder;
  - refused ahead of x = 0.01 and up to the TE point, so it never changes the LE or the TE gap.
* Every edit reports `te_gap_changed` / `leading_edge_moved` when it changes them (> 1e-12).
* Property error estimates use Roache's two-grid GCI with Fs = 3, order 1 assumed, over the worse
  of the even and odd half-density subsets. On NACA sections they are conservative (median 51×)
  and covered all 782 measured cases. The three-level Fs = 1.25 form was rejected: it covered
  only 77 % of the test cases.

## Gate
`bash scripts/check.sh` (full gate) on the tree that was then committed, 2026-12-10: **All checks
passed**. The steps were cargo fmt, clippy (-D warnings), cargo test, `uv sync --locked`, ruff,
pytest, cargo deny, the licence audit, the notices check and pip-audit ("No known
vulnerabilities found"). pytest gave **1168 passed, 9 skipped, 7 xfailed** in 78 s. The 9 skips
are the 5 XFOIL-oracle tests (no binary at the default location) and the 4 opt-in network tests;
both sets were run separately, with results above. The 7 xfails are pre-existing,
reference-finding xfails from other modules.

Follow-up gate: `bash scripts/check.sh` (full gate) on the follow-up tree, 2026-12-10: **All checks passed**.
- pytest: **1214 passed, 17 skipped, 7 xfailed** in 292 s.
- The 17 skips are the 13 XFOIL-oracle tests (no binary at the default location) and the 4 opt-in network tests.
- The 13 oracle tests pass with `AEROFORGE_XFOIL` set (run separately; values above).
- pip-audit: "No known vulnerabilities found".
- The only file changed after the gate run is this paragraph.

Fix-round-1 gate: `bash scripts/check.sh` (full gate) on aa739f1, run twice, each from a clean
Hypothesis database (`rm -rf .hypothesis`), 2026-12-10: **All checks passed** both times.
- pytest: run 1 **1602 passed, 20 skipped, 12 xfailed** (260 s); run 2 identical counts (277 s).
- The 12 xfails are the 7 pre-existing ones and the verifier's E-1, E-2, E-3, E-4 (×2).
- The 20 skips are the opt-in XFOIL-oracle and network tests. The oracle tests (verifier's and
  this branch's) pass with `AEROFORGE_XFOIL` set (run separately on the final code).
- pip-audit: "No known vulnerabilities found" (both runs).
- The only file changed after the gate runs is this paragraph.

Fix-round-2 gate: `bash scripts/check.sh` (full gate, under the host's shared CPU-job limit) from a
clean Hypothesis database (`rm -rf .hypothesis`), 2026-12-10: **All checks passed**.
- pytest: **1785 passed, 23 skipped, 16 xfailed** (350 s).
- The 16 xfails:
  - the 7 pre-existing ones;
  - E-1…E-4 (5);
  - VB-1, VB-2, VB-3 (their cases are now unresolved; see "Fix round 2");
  - `test_r2_preservation_claim_naca_families` (coverage floor; see "Fix round 2").
- The 23 skips are the opt-in XFOIL-oracle and network tests.
- With `AEROFORGE_XFOIL` set, the oracle tests on the final tree give 21 passed and 5 xfailed:
  `test_v5_tgap_matches_xfoil_gdes[9412]` (VB-5 conflict, above) and the 4 pre-existing
  xfails of `verify_geometry_recheck_orientation.py::test_e6_aero_translation_agrees_for_sigma_minus_one`
  (geometry defect RC1, not this module). (Corrected in fix round 3, N-R3-4: this line
  said "the 4 pre-existing E-6"; no airfoil-import E-6 test exists.)
- pip-audit: "No known vulnerabilities found".
- The only file changed after the gate run is this paragraph.

Fix-round-3 gate: `bash scripts/check.sh` (full gate, under the host's shared CPU-job limit) from a
clean Hypothesis database (`rm -rf .hypothesis`), 2026-12-10: **All checks passed**.
- pytest: **2136 passed, 24 skipped, 14 xfailed** (384 s).
- The 14 xfails:
  - the 7 pre-existing ones (R-1, R-2 ×2, and the 4 RC1 parametrisations of
    `test_e6_aero_translation_agrees_for_sigma_minus_one`);
  - E-1…E-4 (5);
  - `test_r2_preservation_claim_naca_families` (coverage floor; see "Fix round 2");
  - verifier `test_vc4_kink_error_sign_for_positive_b` (the overestimate for b > 0 is real;
    see "Fix round 3").
- VB-1/2/3 are no longer xfails (deleted; see "Fix round 3").
- The 24 skips are the opt-in XFOIL-oracle and network tests.
- With `AEROFORGE_XFOIL` set, the oracle tests on the final tree give 22 passed and 5 xfailed:
  `test_v5_tgap_matches_xfoil_gdes[9412]` (VB-5 conflict) and the 4 RC1 parametrisations above.
- Slow airfoil tests (`-m slow -k airfoil`, run separately on the final code): 45 passed,
  4 xfailed (E-4 ×2, E-3, the coverage floor).
- pip-audit: "No known vulnerabilities found".
- The only file changed after the gate run is this paragraph.
