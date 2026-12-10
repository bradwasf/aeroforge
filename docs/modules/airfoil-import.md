# Module: `aeroforge.airfoil` — airfoil file import, normalisation, repaneling, edits

Status: **implemented** (task T22-06 and its follow-up, design `docs/design/airfoil-workspace.md`
§2.2, §2.4, §2.5, §2.6 on `feat/airfoil-workspace`); unit, corpus, property, fuzz and
XFOIL-oracle tests pass. The follow-up (flap, high-point and smoothing edits; section
properties and error estimates) is not yet independently reviewed. Validation: `validation/reports/airfoil-import.md`.

Provenance of imported geometry: `imported` (a user file) or `database` (with a `dataset`
record), as the `airfoil_definition-1` contract requires.

## Public API
| Entry point | Purpose |
|---|---|
| `import_airfoil(path_or_text, format=None, *, decimal_comma, surface_order, element, normalise, normalise_mode, repanel_points, spacing, raise_on_error, limits, checks, name)` | parse → assemble → repair → check → normalise (→ repanel); returns `ImportResult` or raises `AirfoilImportError` |
| `ImportResult` | `name`, `format`, `coordinates` (normalised, Selig order), `raw_coordinates`, `source_lines`, `normalisation` (`NormalisationRecord`), `diagnostics`, `sha256` and `n_bytes` of the raw file, `properties` (`GeometryProperties`), `section` (`SectionProperties`), `estimates` (`{name: PropertyEstimate}`), `elements` (MSES), `repanel`; `ok`, `errors`, `warnings`, `codes()`, `to_definition(provenance_kind=, dataset=, notes=)`, `to_dict()` |
| `sniff_format(text)`, `parse_text(...)`, `FORMATS` | format detection and the raw parser |
| `export_text(coords, name, fmt, precision=17)` | write `selig`, `xfoil_plain`, `lednicer` or `table` text (17 digits round-trip doubles exactly) |
| `normalise_coordinates(pts, mode="chord_line"\|"xfoil_norm")`, `find_leading_edge`, `LoopSpline`, `NormalisationRecord` | spline leading edge and the recorded affine map |
| `repanel(coords, n_points=161, spacing="cosine"\|"curvature", ...)` → `RepanelResult` | resampling with the preserved-quantity report |
| `check_geometry(coords, CheckSettings())`, `geometry_properties(coords)` | design §2.5 checks and §2.6 properties |
| `apply_edit`, `apply_edits(coords, edits, constraints)`, `evaluate_constraints`, `EDIT_OPS`, `CONSTRAINT_KINDS` | typed edits and constraints of the contract (§2.4) |
| `edit_coordinates(coords, edit)` → `EditResult(coordinates, edit, diagnostics)` | one edit with its diagnostics (`apply_edit` returns only the coordinates; `apply_edits` logs the diagnostics per edit) |
| `edit_definition(definition, edits, constraints=())` → `DefinitionEdit`, `evaluate_definition(definition)` | append edits to an `airfoil_definition-1` document (provenance chain, below) |
| `section_properties(coords)` → `SectionProperties`, `thickness_table(coords, stations=NACA_STATIONS)`, `property_estimates(coords, normalise=True)` → `{name: PropertyEstimate}` | design §2.6 section moments of area, thickness at stations, discretisation-error estimates |
| `aeroforge.airfoil.service.import_airfoil_use_case(request, allow_paths=False)` | JSON in/out use-case for HTTP/MCP (see Integration) |
| CLI `aeroforge airfoil import FILE\|-` and `aeroforge airfoil formats` | also `python -m aeroforge.airfoil` |
| `aeroforge.geometry.airfoil.parse_dat`, `read_dat` | unchanged signatures; now thin wrappers over `parse_text` |

`ImportLimits` (defaults): 2 MB, 100 000 lines, 4 096 characters per line, 10 000 points,
64 MSES elements, 200-character name, JSON depth 32. Only regular files are opened (no FIFOs,
devices or directories). A `str` argument is file content if it contains a line break or starts
with `{`/`[`, otherwise a path; `bytes` are always content.

## Format matrix
| Format id (aliases) | Layout | Sniffed by | Read | Write | Notes |
|---|---|---|---|---|---|
| `selig` (`labelled`, `xfoil`, `xfoil_labelled`) | name line; x y from TE along the upper surface to the LE and back along the lower surface | first non-comment line is not two numbers | yes | yes | = XFOIL labelled file; UIUC "Selig format" |
| `xfoil_plain` (`plain`, `xfoil`) | Selig order without a name line | first line is two numbers that are not plausible Lednicer counts | yes | yes | |
| `lednicer` | name; `N_upper N_lower` (reals, e.g. `61. 61.`); upper block LE → TE; lower block LE → TE | the count line is two integer-valued numbers ≥ 2 that sum to the data rows or lie outside the data's bounding box enlarged by 50 % (so an offset Selig point such as (2, 2) is not misread) | yes | yes | doubled LE point merged (`doubled_le_merged`); a missing shared LE is reported (`le_not_shared`); count/block mismatch refused |
| `ises` | name; a line of 4–5 grid-domain numbers; one element | second line has ≥ 4 numbers | yes | no | XFOIL ISES file |
| `mses` | as `ises`, elements separated by `999.0 999.0` | separator rows | element 1 (or `element=`) | no | read-only; other elements listed in `ImportResult.elements` and `mses_elements_ignored` |
| `table` (`csv`, `tsv`, `whitespace`) | optional header (`x,y` or `x,yu,yl`), `#` comments, comma/semicolon/tab/space delimiters | header or delimiters | yes | yes | surface order by the rule below; 3-column tables are upper/lower at shared x |
| `json` | `AirfoilDefinition` (family `coordinates`, `naca4`, `naca5`) or canonical-model `{"coordinates": [...]}` | leading `{` | yes | via `to_definition()` | NaN/Infinity refused; NACA families generated by `aeroforge.geometry` (`generated_from_definition`) |

`format=` overrides sniffing; a file that does not match the stated format is refused
(`format_mismatch`) rather than reinterpreted.

**Text robustness:** UTF-8 BOM (`bom_removed`); UTF-16 with or without BOM (`encoding_utf16`);
NUL bytes → `binary_file`; undecodable UTF-8 falls back to Latin-1 (`encoding_fallback`);
CRLF and CR line ends; DOS EOF byte (`dos_eof`, anything after it `junk_after_eof`); Fortran
`D` exponents (`1.0D-3`); `#`/`!` comment lines and inline `#` comments; extra numeric columns
ignored (`extra_columns_ignored`); non-numeric lines after the data ignored
(`trailing_lines_ignored`), between data rows refused (`malformed_line`); NaN/inf refused
(`non_finite`). Decimal commas (`0,5`) are refused (`comma_decimal_suspected`) unless
`decimal_comma=True`.

**Surface-order rule** (point lists from every format except `lednicer` and 3-column tables;
full statement in the `importer` module docstring). The chord must lie roughly along +x.

1. TE → LE → TE loop (Selig/XFOIL), either direction;
2. LE → TE → LE loop, re-ordered to start at the TE (`order_le_start_loop`);
3. two monotonic runs (Lednicer order without counts), split at the single blank line or at the
   largest backward jump in x; the upper surface is the one with the larger integrated y
   (`order_split_surfaces`, `surfaces_swapped`); refused if the integral is ≤ 1e-9·E²;
4. otherwise refused with `ambiguous_order`. `surface_order="loop"` or `"split"` states the order.

Finally the loop is made counter-clockwise (TE → upper → LE → lower → TE); a clockwise loop is
reversed (`order_reversed`). Duplicate consecutive points are removed
(`duplicate_points_removed`). An open TE is kept as data; the gap is recorded.

## Normalisation
The leading edge is the point of the cubic arc-length spline where the tangent is normal to the
line from the TE midpoint, `(r(s) − r_TE)·r'(s) = 0` (XFOIL `LEFIND` definition, read as a
specification, re-implemented). The root is bracketed around the farthest sample and solved with
Brent's method. If the boundary turns by more than 90° at the farthest sample, that sample is a
sharp corner and is the LE (`le_sample`).

`mode="chord_line"` (default, AeroForge convention §2.1): translate the LE to (0, 0), rotate the
TE midpoint onto +x, scale it to (1, 0). The map `p_norm = M p_raw + b` is in
`NormalisationRecord` (`apply`, `invert`, `to_dict`). Diagnostics: `translated`, `derotated`,
`chord_scaled`, `units_percent_suspected` (chord ≈ 100), `far_from_origin`.

`mode="xfoil_norm"` reproduces XFOIL `NORM`: translate the LE to the origin and scale by
`1/(x_TE − x_LE)`, without rotation. It agrees with XFOIL 6.99 to ≤ 2.1e-7 c on five sections,
including scaled, offset and rotated inputs (validation report).

`aeroforge.geometry.airfoil.normalize_coordinates` keeps its farthest-sample LE by default
(`le="sample"`) so existing lofts and their verified results do not change; `le="spline"` uses
this module. The importer always uses the spline LE.

## Repaneling
`repanel(coords, n, spacing)` resamples the arc-length spline. The TE end points are kept
exactly and one node is placed at the spline LE.

- `cosine`: half-cosine in arc length on each surface (clustered at LE and TE).
- `curvature`: node density ∝ √(κ̃ + κ_floor), with κ̃ the smoothed curvature. This
  equidistributes the chord–arc deviation h²κ/8. `te_ratio` and `te_decay` add TE refinement.
  This re-implements the *described* behaviour of XFOIL `PANE` (§2.2), not its code.

`RepanelResult.preserved` compares each quantity before and after, with these tolerances
(`PRESERVED_TOLERANCES`, chord units):

| Quantity | Tolerance | Domain |
|---|---|---|
| max thickness, max camber, area | 1e-5 | ≥ 121 nodes from smooth data |
| x of max thickness, x of max camber | 2e-3 | same (flat maxima) |
| TE gap | 1e-12 | end points kept exactly |
| LE radius | 2 % relative | only when the LE spacing satisfies h/r ≤ 0.2 for input and output (`LE_RESOLUTION`); otherwise reported as `resolved: false` and not claimed |

## Checks (design §2.5)
| Code | Severity | Rule |
|---|---|---|
| `self_intersection` | error | segment intersections, x-sorted sweep; a closed TE within 1e-6 is one joint |
| `negative_thickness` | error | upper below lower at equal x on the point polygons |
| `non_monotonic_surface` | error | x not monotonic on a surface beyond the nose region (x > 0.05) |
| `too_few_points` | error | < 5 points per surface |
| `spline_negative_thickness` | warning | the spline (not the points) crosses; coarse or cornered data |
| `corner_angle` | warning | adjacent panels turn by > 10° (XFOIL `CANG`/`CADD` default) |
| `curvature_wiggles` | warning | > 2 curvature sign changes on a surface |
| `tiny_panel`, `very_thin` | warning | panel < 1e-6 c; max t/c < 1 % |
| `trailing_edge_closed` / `trailing_edge_open`, `leading_edge` | info | TE gap, TE angle, LE radius and method |

Errors refuse the import (`AirfoilImportError`, all diagnostics attached) unless
`raise_on_error=False` (CLI `--allow-invalid`), which returns an `ImportResult` with `ok=False`.

## Diagnostics
Each `Diagnostic` has `code`, `severity` (`error`/`warning`/`info`), `message`, the source
`line` where known, and `data`.

- **Refusal codes:** `ambiguous_order`, `binary_file`, `comma_decimal_suspected`,
  `element_out_of_range`, `encoding_error`, `file_not_found`, `format_mismatch`,
  `invalid_definition`, `invalid_json`, `invalid_option`, `invalid_repanel`, `invalid_source`,
  `lednicer_count_mismatch`, `lednicer_counts`, `limit_exceeded`, `malformed_line`,
  `no_coordinates`, `non_finite`, `not_a_file`, `surface_order_conflict`, `table_columns`,
  `too_few_points`, `unknown_format`, `unsupported_family`, `zero_area`, `zero_chord`, plus the
  check errors above.
- **Repairs and observations:** `bom_removed`, `encoding_utf16`, `encoding_fallback`,
  `dos_eof`, `junk_after_eof`, `no_name_line`, `extra_columns_ignored`,
  `trailing_lines_ignored`, `lednicer_block_mismatch`, `le_not_shared`, `doubled_le_merged`,
  `duplicate_points_removed`, `order_reversed`, `order_le_start_loop`, `order_split_surfaces`,
  `surfaces_swapped`, `table_upper_lower_columns`, `mses_elements_ignored`,
  `generated_from_definition`, `translated`, `derotated`, `chord_scaled`,
  `units_percent_suspected`, `far_from_origin`, `le_sample`, `repaneled`,
  `definition_edits_applied` (a JSON definition's `edits` were applied on import),
  `estimates_unavailable` (warning: the error estimates could not be computed),
  `cfd_te_topology` (info, below).
- **Edit refusals** (`EditRejectedError`): `invalid_edit`, `invalid_constraint`,
  `edit_not_applicable`, `constraint_violated`, `flap_hinge_outside`, `flap_overlap_unresolved`,
  `self_intersection`.
- **Edit results** (info unless stated): `flap_deflected`, `highpoints_moved`, `smoothed`,
  `smooth_no_points` (warning: no point inside the region), `te_gap_changed` and
  `leading_edge_moved` (added by `edit_coordinates` to *every* edit that changes the TE gap or
  the spline LE by more than 1e-12·max(1, max|p|), so neither changes silently).

## Edits and constraints (design §2.4)
| Op | Status | Definition |
|---|---|---|
| `translate`, `scale`, `rotate`, `derotate`, `normalise` | implemented | XFOIL `TRAN`, `SCAL`, `ROTATE` (clockwise positive), `DERO`; AeroForge normalisation |
| `scale_thickness`, `scale_camber` | implemented | at equal chord-line x (XFOIL `TFAC`) |
| `set_thickness`, `set_camber` | implemented | factor iterated to 1e-12 (XFOIL `TSET`) |
| `set_te_gap(gap, blend)` | implemented | XFOIL `TGAP` blending (`xgdes.f`, re-derived) |
| `set_le_radius(factor, blend)` | implemented | XFOIL `LERSCL` (`xgeom.f`, re-derived) |
| `deflect_flap(x_hinge, y_hinge, delta)` | implemented | XFOIL `FLAP` (`xgdes.f`, `xgeom.f SSS`, re-derived; below) |
| `move_highpoints(x_thickness, x_camber)` | implemented | XFOIL `HIGH` (`xtcam.f HIPNT`, re-derived; below) |
| `smooth(x_from, x_to, surface)` | implemented | AeroForge quintic Hermite construction (below) |
| `move_control_point` | not applicable to coordinates | `edit_not_applicable`; for parametric families (T22-02) |

Every edit returns diagnostics (`edit_coordinates`). The full definitions are in the
`aeroforge.airfoil.shape_edits` module docstring; in short:

- **`deflect_flap`.** Rigid rotation of the flap part about the hinge by `delta` (rad; trailing
  edge down positive, i.e. clockwise, as XFOIL). The hinge must be inside the section
  (`flap_hinge_outside` otherwise; an external hinge is not supported). The surface on the
  outside of the bend (upper for δ > 0) *opens*: it breaks at the foot of the perpendicular
  from the hinge, and the gap is filled by the circular arc about the hinge through that point
  (tangent to the surface at both ends). The surface on the inside *closes*: the two points at
  equal distance ρ from the hinge whose radii include the angle |δ| are the break points (the
  flap-side one rotates exactly onto the fixed-side one, which becomes a corner), and the
  surface between them, which would otherwise overlap the fixed part, is **trimmed**. This is
  XFOIL `SSS`'s definition of the break points. Samples closer than 0.2 × the local spacing
  to a break are dropped (XFOIL `SCHECK`'s 0.2). `flap_deflected` reports the hinge, δ, both
  break points (and spline parameters), the arc radius and point count, the trimmed points and
  arc length, and the point counts before/after. **The point count changes** (arc points
  added, trimmed points removed). The TE gap is unchanged (rigid rotation); the TE moves.
  Refused for |δ| > π/2, for a closing break that would pass the LE or TE
  (`flap_overlap_unresolved`), and for any self-intersecting result.
  *Difference from XFOIL:* XFOIL then runs `SCHECK`, which replaces the two nodes of a segment
  shorter than its threshold by their midpoint (off the curve by the segment's sagitta, up to
  8e-5 c for 2412 at 15°); AeroForge keeps every remaining node on the curve.
- **`move_highpoints`.** Thickness and camber at equal chord-line x are each slid along x by a
  monotone cubic map through (0, 0), (x_old, x_new), (x_end, x_end) with XFOIL `SPLINA`'s
  three-point slopes; every point keeps its x and gets a new y. `x_old` is AeroForge's measured
  maximum (the same definition as XFOIL `GETMAX` on its own split). The LE radius scales by
  x_old/x_new (reported as `le_radius_factor_expected`); TE points and the LE point are kept
  exactly. Refused: target outside (0, x_end), a non-monotone map, or a camber move on an
  uncambered section. *Difference from XFOIL:* XFOIL splines thickness and camber in x (∝ √x
  at the nose), AeroForge evaluates the arc-length spline at each point; results agree to
  ≤ 6.7e-6 c for 0.05 ≤ x ≤ 0.95 and differ by up to 5.2e-4 c ahead of x = 0.05.
- **`smooth`.** On each selected surface, y(x) in the chord frame for x_from < x < x_to is
  replaced by the quintic Hermite interpolant of y, y′, y″ at the two ends. **Preserved
  exactly:** every point outside the region (hence the TE gap and the LE), the x of every
  point, and C² continuity at both ends. **Bound:** |Δy| ≤ (L/2)⁶·max|y⁽⁶⁾|/6! for a smooth
  surface (L = x_to − x_from); the actual max |Δy| is reported in `smoothed`. Refused for
  x_from < 0.01 (the nose) and x_to at or beyond the surface's TE x (would move the TE point).

All ten contract constraint kinds are evaluated on the normalised geometry: `thickness_max`,
`thickness_max_x`, `thickness_at`, `camber_max`, `camber_max_x`, `te_gap`, `te_angle`
(radians), `le_radius`, `area`, `closure`. Equality uses a tolerance of 1e-6. `apply_edits`
rejects an edit (`constraint_violated`, naming the edit index and the constraint) when a hard
constraint that held before the edit fails after it.

**Provenance chain.** `edit_definition(definition, edits, constraints)` returns a new
`airfoil_definition-1` document with the edits appended to its `edits` list (and the
constraints to `constraints`), `generator` and `provenance` copied unchanged, together with
the evaluated coordinates, the diagnostics and the per-edit log. Before returning, it evaluates
the new document from scratch (`evaluate_definition`) and checks that the result matches the
incremental one within 1e-12, so the document alone reproduces the geometry. A broken hard
constraint rejects the whole call, and nothing changes. On import, a JSON definition's `edits` are
applied with its constraints (`definition_edits_applied`). `ImportResult.to_definition()`
keeps the source definition's provenance (kind, dataset, parents), carries its constraints and
records `normalisation.source_definition = {generator_family, edits_applied}`.

## Section properties and error estimates (design §2.6)
- **Section moments of area** (`section_properties`, also `ImportResult.section`): area,
  centroid, second moments about the centroid in the coordinate axes (`ixx` = ∫∫(y − ȳ)² dA,
  bending about the chord-parallel axis), `iyy`, `ixy`, principal values `i1 ≥ i2` and the angle
  of the first principal axis; thin-wall skin values per unit thickness (`perimeter`,
  `skin_centroid_*`, `skin_ixx/iyy/ixy`). Green's theorem on the arc-length spline plus the
  straight TE base, Gauss–Legendre exact for the spline: the only error is the spline's
  interpolation of the data.
- **Thickness table** (`thickness_table`): y upper, y lower, thickness and camber at equal x at
  the NACA report stations (0, 0.0125, …, 1.0) or at user stations; stations past the shorter
  surface's TE x are clipped and `x_used` says so.
- **Error estimates** (`property_estimates`, also `ImportResult.estimates`): every reported
  property (geometry properties, section properties, `thickness_at_*`, `camber_at_*`) carries
  `error`. It is Roache's two-grid grid-convergence index, with Fs = 3 and order 1 assumed, over the
  full point set and the worse of its two interleaved half-density subsets (even- and
  odd-indexed points; TE and LE samples always kept): `error = 3·max|P(2h) − P(h)|`. `order`
  (observed, from h/2h/4h) is reported for information. It is an estimate of the
  discretisation error for exact data; rounding in the file is not included. `te_gap` has
  error 0. On NACA sections it bounded the actual error in all 782 measured cases and was a
  median 51× larger than it (validation report). Fewer than 8 points per surface at the
  4h level → `error = None`.
- **CFD trailing-edge hint** (`cfd_te_topology`, info, every import): `te` = `sharp` or `blunt`,
  `gap`, `gap_over_max_thickness`, `te_angle_deg`, `recommended_grid` (`O-grid` for a blunt TE:
  design §2.5, "Construct2D recommends an O-grid for a blunt TE", probe A.4; `C-grid or
  O-grid` for a sharp one),
  `alternative` (close the gap with `set_te_gap` to use a C-grid), and `thin_base` when the gap
  is below 1e-3 c (the base then needs very small cells).

## Integration
- **Service:** `import_airfoil_use_case` returns `{"schema": "aeroforge.airfoil_import/1",
  "definition", "result"}`. feat/service (#31) is not merged here. When it is, register the
  use-case as `AeroForgeService.import_airfoil`, expose `POST /api/airfoils/import` and the MCP
  tool `airfoil_import`, and keep `allow_paths=False` for every remote caller (content only).
- **CLI:** `pyproject.toml` declares `aeroforge = "aeroforge.airfoil.cli:main"`. feat/service
  defines the top-level `aeroforge` CLI, so when both merge, call `aeroforge.airfoil.cli.register`
  from that CLI's sub-parser and remove this entry.
- **`aeroforge/airfoil/__init__.py`:** feat/airfoil-families creates the same package. Expect
  an add/add conflict; resolve it by concatenating the re-exports.
- **Contract:** `to_definition()` output validates against the `airfoil_definition-1` schema.
  `tests/fixtures/contracts/` holds a snapshot of it from feat/airfoil-families 86dd43b. The
  tests also validate against the live `schemas/` file when it exists.

## Validity and limitations
- The chord must lie roughly along +x (LE at smaller x). Rotations up to ±20° are covered by the
  property tests and 30° by a unit test; a 90° rotation is refused (not misread). Larger
  rotations are not auto-detected.
- Monotonic-x rule beyond the nose: some valid but extreme sections are refused with
  `non_monotonic_surface`. Examples are NACA 4-digit codes with m ≥ 7, p = 1, t ≥ 18 %
  (7122–7124, 8119–8124, 9118–9124): their lower surface curls back past x = 0.05.
- Repanel convergence is second order or better on smooth data. At a definition's singular
  station it is lower: NACA 4-digit x = p has a curvature jump, and the 5-digit simple mean line
  at x = m has a third-derivative jump. Measured deviations stay ≤ 4.1e-7 c at 321 nodes.
- The LE radius of a very sharp nose (e.g. NACA 0006, r ≈ 0.004 c) is not resolved by
  100-interval input (h/r ≈ 0.37). It is reported as unresolved and its preservation is not
  claimed.
- MSES/ISES are read-only; one element is imported.
- `deflect_flap`: the hinge must be inside the section; flaps whose closing break reaches the
  LE or TE are refused (`flap_overlap_unresolved`, e.g. a hinge near the nose at large δ).
- `move_highpoints`: the map must be monotone (targets close to 0 or x_end are refused); near
  the nose (x < 0.05) the result differs from XFOIL `HIGH` by up to 5.2e-4 c (definition
  difference above).
- `smooth` cannot be applied ahead of x = 0.01 or up to the TE point; use `set_le_radius` and
  `set_te_gap` there.
- Error estimates assume the data are exact samples of a smooth curve. On a NACA 4-digit mean
  line's curvature jump (x = p) convergence is erratic and first order for the x of maximum
  camber; the estimate covers it, at the cost of being conservative elsewhere.
- Every import computes the estimates (four property evaluations; ≈ 0.2 s for 200 points).
- Wiring the normalised geometry into the XFOIL adapter (verify/avl-xfoil defect D2) belongs on
  the solver branch. Nothing here changes the adapter.
