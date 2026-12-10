# Airfoil geometry (`aeroforge.airfoil`)

Status: **implemented** (claimed by the implementer of T22-01 and T22-03; the module status is set
by the orchestrator in `VALIDATION.md` after independent verification). Checks and measured
results: `validation/reports/airfoil-families.md`. Design: `docs/design/airfoil-workspace.md`
§2.1–2.3, §7.1. Data contracts (T22-02): `docs/contracts/airfoil-project.md`,
`docs/contracts/section-polar.md`.

Coordinates are in **chord units** (x/c, y/c). The leading edge is at (0, 0) and the trailing-edge
station is at x/c = 1. The upper surface has y > 0. Angles are in radians unless a name says
otherwise. Source keys in square brackets are entries in `SOURCES.md`.

| Module | Contents | Primary sources |
|---|---|---|
| `airfoil.types` | `SectionCoordinates`, `NumericalError` (D-015), `cosine_stations`, `combine_normal` | [NACA-R824] eqs. 1–4 |
| `airfoil.naca6` | NACA 6- and 6A-series thickness forms by conformal mapping, a-series and 6A mean lines, sections, designations | [NACA-R411], [NACA-R452], [NACA-R824], [NASA-TMX3069], [NASA-TMX3284], [NASA-TM4741] |
| `airfoil._naca6_data` | ψ(φ), ε(φ) at 201 points for 63–67, 63A–65A | [NASA-TMX3069] (PHEP arrays), carried by [PDAS-NACA456] `epspsi.f90` |
| `airfoil.families.naca_modified` | 4-digit-modified, 16-series, reflexed 5-digit, 4-digit thickness | [NACA-R492], [NACA-R537], [NACA-R460], [NASA-TM4741] |
| `airfoil.families.cst` | Kulfan CST surfaces and least-squares fit | [KULFAN-2008] |
| `airfoil.families.parsec` | PARSEC surfaces (per-surface constraint form only) | [GREY-CONSTANTINE-2017] (secondary) |
| `airfoil.families.bspline` | clamped B-spline surfaces in u = √x and least-squares fit | [SAMAREH-1999] |

No runtime dependency was added. NumPy and SciPy were already dependencies. `jsonschema` is a dev
dependency, used only by the contract tests.

---

## 1. Shared types

`SectionCoordinates(name, stations, upper, lower, numerical_error, sources, warnings)`:

* `upper[i]` and `lower[i]` belong to the generating station `stations[i]`. A cambered NACA
  section lays the thickness off normal to the mean line, so `upper[i, 0] ≠ stations[i]` in
  general.
* `selig()` returns the TE-upper → LE → TE-lower order.
* `te_gap` is the distance between the trailing-edge points.

The field layout mirrors `aeroforge.geometry.airfoil.AirfoilSection` on feat/geometry, so the two
can be merged when that branch lands.

`combine_normal(x, y_t, y_c, dy_c/dx)` implements [NACA-R824] eqs. 1–4 (also [NASA-TMX3069] p. 5
and [NASA-TM4741] p. 9):

`x_u = x − y_t sin δ`, `y_u = y_c + y_t cos δ`, `x_l = x + y_t sin δ`, `y_l = y_c − y_t cos δ`,
with `tan δ = dy_c/dx`.

`cosine_stations(n)` returns `n + 1` points `½(1 − cos(πi/n))`. All generators accept either an
integer number of cosine intervals or an explicit ascending station array from 0 to 1.

`NumericalError(quantity, value, unit, method)` is the D-015 item 3a numerical-error record.

## 2. NACA 6 and 6A series (`naca6`)

API:

* `thickness_form(family, t)` returns a `ThicknessForm`, which provides `half_thickness(x)`,
  `upper_curve`, `scale_factor`, `iterations`, `x_max_thickness`, `leading_edge_radius` and
  `numerical_error`.
* `mean_line_a(x, a, c_li)`.
* `mean_line_6a_modified(x, c_li)`.
* `naca6_section(family, t, [(a, c_li), …])`, `naca6a_section(family, t, c_li)` and
  `naca6(designation)`.

### 2.1 Thickness forms

The conformal-mapping definition comes from [NACA-R411], [NACA-R452] eqs. 13–14 and [NACA-R824]
eqs. 7–13 (printed pp. 8–9). Write `z′ = a exp(ψ + iθ)` with `θ = φ − ε(φ)`, and apply the
Joukowski transformation `ζ = z′ + a²/z′`. Then:

    x = 2a cosh ψ cos θ,   y = 2a sinh ψ sin θ.

The chord runs from the φ = 0 point (LE) to the φ = π point. a = 1 cancels in x/c and y/c.

**Data.** ψ and ε are stored at 201 points, φ_i = iπ/200, for each family. They are the 1995 NASA
arrays carried in `epspsi.f90` of [PDAS-NACA456], cross-checked against the [NASA-TMX3069] PHEP63
listing:

* 200 of 201 points are identical. Index 5 differs by 1×10⁻⁵ (0.00789 vs 0.00790).
* The printed φ column matches iπ/200 within 5.98×10⁻⁵.

The PHEP63A listing (I = 1–87) agrees within 2×10⁻⁵ (`tests/test_airfoil_naca6_data.py`).

**Thickness iteration.** [NASA-TM4741] p. 5: one set of ψ and ε per family "can be multiplied by a
constant factor" k. Map, measure t/c, set `k ← k·t_desired/t_mapped` and repeat. "Any residual
difference … is eliminated by linearly scaling the y ordinate."

* AeroForge iterates to a relative residual of 1×10⁻¹² instead of TM-4741's 0.01 %.
* Both iteration counts are reported. For 64-010: k = 0.475177, 8 iterations; the TM-4741
  criterion is met at iteration 4.

**Interpolation.** This is an AeroForge choice:

* ψ and ε are interpolated with periodic cubic splines over the full circle. ψ is extended evenly
  and ε oddly about φ = 0 and π.
* The mapping is evaluated exactly.
* An ordinate at a requested x is found by solving x(φ) = x by bisection on the monotone branch.

[NASA-TM4741]'s tilted-ellipse LE fairing (p. 5) is **not** applied. It was a remedy for
point-wise interpolation of mapped coordinates near the nose, which this formulation does not
use. naca456 does not apply it either.

**LE radius** is `R = y′(0)²/x″(0)` at φ = 0, from the spline derivatives. It is reported only.
The published radii were hand-faired ([NASA-TM4741] p. 5) and are not a check; for example,
64-010 gives 0.704 % c against the published 0.72 % c.

**Trailing edge.**

* The 6-series forms close at x = 1 with zero thickness (`dy/dx → 0` there in the mapped form).
* The 6A data have ψ(π) ≈ 0.0224. The mapped contour ends in a small rounded end whose tangent is
  vertical at φ = π, and y(1) = 0.

### 2.2 Mean lines

**a-series** ([NACA-R824] p. 6 loading definition; equation from [NASA-TM4741] p. 8 with the
erratum corrected):

    y/c = c_li/[2π(a+1)] · { 1/(1−a)[½(a−x)² ln|a−x| − ½(1−x)² ln(1−x) + ¼(1−x)² − ¼(a−x)²]
                             − x ln x + g − h x }
    g = −1/(1−a)·[a²(½ ln a − ¼) + ¼],   h = 1/(1−a)·[½(1−a)² ln(1−a) − ¼(1−a)²] + g

The limits are a = 0 (g = −¼, h = −½) and a = 1:

    y/c = −c_li/(4π)[(1−x) ln(1−x) + x ln x]

This comes from the [NASA-TMX3284] listing label 320, lines A2910–A2970. The slope is the analytic
derivative. It is +∞ at x = 0, and −∞ at x = 1 for a = 1. A zero design lift gives a zero slope
everywhere, with 0·∞ taken as 0.

**Several lines.** Ordinates and slopes of several `(a, c_li)` lines are summed
([NASA-TMX3069] p. 6).

**6A "a = 0.8 (modified)"** follows the [NASA-TMX3284] listing lines A3270–A3420:

1. Take the a = 0.8 line multiplied by 0.97948.
2. From `SIX_A_SWITCH_X = 0.874411`, the first x where that slope reaches −0.24521 c_li, to the
   trailing edge, use the straight line `y = 0.24521 c_li (1 − x)`.

"To the trailing edge" follows [NASA-TM4741] p. 8 ("from about the 85-percent-chord station to the
trailing edge") and the [NACA-R903] 64A210 ordinates at x = 0.90 and 0.95. The ordinate jumps by
5.908×10⁻⁴·c_li at the switch, as in the listing; no blending is specified.

### 2.3 Designations

* `naca6("64-212")`, `"64_1-212"`, `"64,1-212"` and `"64₁-212"`: the low-drag subscript is
  ignored for geometry.
* `"65-415 a=0.5"`: the mean line is a = 1.0 when a is not stated ([NACA-R824] p. 5).
* `"64A010"`: the 6A modified line.

### 2.4 Validity domain and warnings

* Families: 63–67 and 63A–65A. t/c must be in (0, 0.4); anything else raises.
* t/c outside 0.06–0.21 (the [NACA-R824] table range) adds a warning.
* Every 6A section carries a warning that cites [NASA-TM4741] p. 11. It reports differences up to
  9×10⁻⁵ c from the published ordinates near the LE ([NASA-TMX3069]: 3.5×10⁻⁴ c), and states that
  the computed profiles are "not useful" aft of x/c = 0.95.

### 2.5 Numerical-error records (D-015)

Each thickness form, and every section built on it, carries three records:

* `thickness_ratio`: the relative residual of the iteration before the final y-scaling. It is
  ≤ 3×10⁻¹³ in the report cases.
* `ordinate`: the spline-interpolation error, estimated as |y(201 points) − y(101 points)|/15
  (cubic, h⁴). It is 9×10⁻⁸ to 5.4×10⁻⁷ c in the report cases.
* `ordinate_data_rounding_bound`: a linearised worst case if every stored ψ and ε were off by its
  half printed unit, 5×10⁻⁶. It is 1.0×10⁻⁶ to 3.9×10⁻⁶ c in the report cases. This is a bound,
  not an estimate.

Cost: 10–22 ms per section of a new thickness, uncached, on an arm64 Mac over two runs of the
report script. Thickness forms are cached.

## 3. NACA 4-digit-modified, 16-series and reflexed 5-digit (`families.naca_modified`)

### 3.1 4-digit-modified thickness

Sources are [NACA-R492] printed pp. 340–342 and [NASA-TM4741] pp. 3–4. For t/c = 0.20, scaled
linearly with t/c:

    y = a₀√x + a₁x + a₂x² + a₃x³            (0 ≤ x < m)
    y = d₀ + d₁(1−x) + d₂(1−x)² + d₃(1−x)³    (m ≤ x ≤ 1)

The conditions:

* y(m) = 0.10 and y′(m) = 0 on both parts.
* d₀ = 0.002.
* The radius of curvature is equal at m. TM-4741 writes it as `R = (1−m)²/[2d₁(1−m) − 0.588]`,
  which is 1/y″ with y″ < 0. The test checks that equality to 1×10⁻¹².
* d₁(m) is taken from the TM-4741 table: 0.200, 0.234, 0.315, 0.465 and 0.700 for m = 0.2 to 0.6.
  Any other m raises unless d₁ is passed explicitly. The TM X-3284 program also takes D1 as an
  input. No interpolation rule is published, so none is invented.
* a₀ comes from the LE index I: `a₀ = 0.2969·I/6` for 0 ≤ I ≤ 8, and `a₀ = 0.2969√3` for I = 9.
  TM-4741: "I = 9 cannot be used in this equation". LE radius = (a₀·(t/c)/0.2)²/2.

a₁–a₃, d₂ and d₃ are obtained by solving these linear conditions. They are not transcribed from
the [NASA-TMX3284] listing.

API: `four_digit_modified(t, le_index, x_max, a0=None, d1=None)`, `naca4_modified_section` and
`naca_modified("0012-64")`.

**16-series** ([NASA-TM4741] p. 4) is the 4-digit-modified form with I = 4 and m = 0.5 (16-012 ≡
0012-45), plus the a = 1.0 mean line (§2.2). API: `naca16_section(t, c_li)` and
`naca_modified("16-212")`.

**Reflexed 5-digit** ([NACA-R537] printed p. 522, Table I), in R537 notation (p = position of
maximum camber, m = junction):

    nose (x < m): y = k₁/6 [(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]
    tail:         y = k₁/6 [(k₂/k₁)(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]
    k₂/k₁ = [3(m−p)² − m³]/(1−m)³

* p, m and k₁ (for c_l,i = 0.3) come from Table I for lines 221–251.
* k₁ scales with c_l,i = 0.15·L.
* The thickness is the 4-digit form, `y = (t/0.2)(0.2969√x − 0.1260x − 0.3516x² + 0.2843x³ −
  0.1015x⁴)` ([NACA-R460], as printed in [NASA-TM4741] p. 3).

API: `reflexed_mean_line`, `naca5_reflexed_section("23112")`.

**Notation warning.** [NASA-TM4741] calls these m and r, and [NACA-R460] uses m for the camber.
The module uses R537's names throughout.

### 3.2 Definitional differences with naca456

naca456 does not use TM-4741's a₀ and d₁ for the 4-digit-modified form:

* Its a₀ is 0.296904 for I = 6. It is linear in I, so I = 9 gives 0.445356, not 0.2969√3 =
  0.514246.
* Its d₁ is a polynomial fit; for example 0.313433 at m = 0.4 against the table's 0.315.

Both values were recovered from its output by least squares. With them the forms agree to
≤ 6.3×10⁻⁹ c. With TM-4741's values the difference is 2.4×10⁻⁵ to 8.4×10⁻⁵ c, and 1.85×10⁻³ c at
I = 9. AeroForge follows TM-4741.

## 4. CST (`families.cst`)

[KULFAN-2008] eqs. 1 and 4–9 (ψ = x/c, ζ = z/c):

* `ζ(ψ) = C(ψ)S(ψ) + ψ Δζ_TE`
* `C(ψ) = ψ^N1 (1−ψ)^N2`, with N1 = 0.5 and N2 = 1 by default
* `S(ψ) = Σᵢ Aᵢ K_{i,n} ψⁱ(1−ψ)^{n−i}`

For N1 = 0.5 and N2 = 1, `S(0) = √(2R_LE)` and `S(1) = tan β + Δζ_TE`. The surfaces have
independent weights.

`fit_cst_surface` and `fit_cst` solve the linear least-squares problem with `numpy.linalg.lstsq`.
They report the maximum residual, rank and condition number:

* Condition number: 20.4 for n = 4, 300 for n = 8, 4510 for n = 12.
* Exact CST data are recovered to 2.75×10⁻¹⁴.

## 5. PARSEC (`families.parsec`), secondary source only

The original (Sobieczky 1999) is paywalled and was not read. The module follows
[GREY-CONSTANTINE-2017] eq. 8 and Appendix A:

* Each surface is `s(x) = Σ_{j=1}^{6} a_j x^{j−½}`.
* The six coefficients solve `M a = p` from: the crest ordinate, zero crest slope, crest
  curvature, TE ordinate, TE slope, and `a₁ = ±√(2 R_LE)`.

`recover_parameters` inverts the map. `fit_parsec_surface` fits the coefficients by least squares.

**Limitation.** The source's eleven-parameter airfoil form (TE offset, TE thickness, wedge angle
and direction) does not state how those quantities enter each surface's s(1) and s′(1), nor the
angle units. AeroForge therefore takes the TE ordinate and slope **per surface** and does not
provide the eleven-parameter mapping. It will be added when the primary source is read.

## 6. B-spline (`families.bspline`)

[SAMAREH-1999] eqs. 5–6: `R(u) = Σ P_i N_{i,p}(u)` on a clamped (open-uniform) knot vector.

* Each surface is the graph z(x) of a B-spline in u = √x. This choice is AeroForge's: it makes a
  round nose representable, since z ∝ u near the LE.
* The basis comes from `scipy.interpolate.BSpline.design_matrix`.
* `fit_bspline_surface` is linear least squares over all control ordinates; no point is pinned.
  The clamped knots make z(0) equal the first control ordinate. The test data use P₀ = 0, and the
  fit recovers it.

## 7. Least-squares fitting: data policy

Fits are tested only against analytic shapes: NACA equations, CST, PARSEC and B-spline exact
data. No measured or UIUC coordinates are bundled or used (D-025).

The CST fit to the analytic 0012-64 thickness decreases monotonically with order. The fit uses
200 cosine intervals and takes Δζ_TE from the ordinate at x = 1. Maximum residual by order:
1.59×10⁻³ (n = 2), 5.26×10⁻⁴ (4), 2.97×10⁻⁴ (6), 1.86×10⁻⁴ (8), 1.27×10⁻⁴ (10). The test asserts
only the monotone decrease; no convergence rate is claimed. The 4-digit-modified form is piecewise
(two polynomials joined at m with continuous y, y′ and y″), so a single Bernstein series is not
expected to represent it exactly.

## 8. Known limitations and recorded deviations

1. **Published tables.** The mapping, like naca456 at matched t/c, misses several printed
   [NACA-R824]/[NACA-R903] ordinates by more than the §7.1 tolerance (5.5×10⁻⁵ c). The largest
   are:
   * 63₄-021: 2.40×10⁻⁴ c at x = 0.025.
   * 64A010, 63A010 and 64A210: 2.10×10⁻⁴ c at x = 1.0, where R903 prints a nonzero ordinate.

   Thickness ratios above 0.15 are outside the 0.06–0.15 range of the TM-4741 p. 11 accuracy
   statement. The deviations are recorded station by station in
   `tests/fixtures/airfoil/recorded_exceedances.json` and pinned exactly by the tests. Tolerances
   were not loosened. See the report §4.
2. **Mean-line tables.**
   * The a = 0.5 and a = 1.0 tables are printed in steps of 0.005 % c, so they miss the 1×10⁻⁵
     tolerance at 17 and 13 stations.
   * The a = 1.0 table equals the formula rounded to 0.005 % at every station. In particular,
     x = 0.5 prints 5.515 against the formula's 5.51589 %.
   * The a = 0.5 table does not equal the rounded formula: max 4.66×10⁻⁵ c, re-read from the page
     image. These deviations are recorded too.
3. **6A aft of x/c = 0.95** is computed but is "not useful" per [NASA-TM4741]; a warning is
   attached.
4. **6A modified mean line** has a 5.9×10⁻⁴·c_li ordinate step at x = 0.874411 (listing
   behaviour).
5. **No 4-digit or 5-digit standard mean lines here.** They live on feat/geometry
   (`aeroforge.geometry.airfoil`). 4-digit-modified sections are therefore symmetric unless
   combined by the caller.
6. **PARSEC** is per-surface only (§5).
7. **LE radius** of 6/6A forms is the mapped value, not the hand-faired published one.
