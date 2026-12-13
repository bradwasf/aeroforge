# Airfoil geometry (`aeroforge.airfoil`)

Status: **implemented** (claimed by the implementer of T22-01 and T22-03; the module status is
recorded in README.md "Module status" after independent verification). Checks and measured
results: `validation/reports/airfoil-families.md`. Design: `docs/design/airfoil-workspace.md`
§2.1–2.3, §7.1. Data contracts (T22-02): `docs/contracts/airfoil-project.md`,
`docs/contracts/section-polar.md`.

Coordinates are in **chord units** (x/c, y/c). The leading edge is at (0, 0) and the trailing-edge
station is at x/c = 1. The upper surface has y > 0. Angles are in radians unless a name says
otherwise. Source keys in square brackets are entries in `SOURCES.md`.

| Module | Contents | Primary sources |
|---|---|---|
| `airfoil.types` | `SectionCoordinates`, `NumericalError`, `cosine_stations`, `combine_normal` | [NACA-R824] eqs. 1–4 |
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
integer number of cosine intervals or an explicit station array (`resolve_stations`): it must be
finite, strictly ascending, start at 0, end at 1 and hold at least 3 values, or it raises.

**Input checks (VD-03, VD-13, VD-16).** One routine, `types.finite_array(name, value)`, validates
every numeric input and raises `ValueError` naming the parameter. It rejects `None`, strings and
bytes (numeric strings such as `"0.12"` included), bools, complex numbers, values that cannot be
converted to a double (an integer beyond the double range such as `10**400`, `Decimal('sNaN')`, an
arbitrary object, a ragged sequence), and NaN or ±∞ anywhere. Real numbers of any type (`int`,
`float`, `Decimal`, `Fraction`, NumPy scalars, 0-d arrays) are accepted. Three thin wrappers use
it:

* `require_finite(**values)` for array-valued inputs (stations, ordinates, weights);
* `require_scalar(**values)` for scalar slots, which also rejects a list, tuple or array, even of
  one element, instead of broadcasting it;
* `require_int(minimum, maximum, **values)` for counts, orders, degrees and iteration caps
  (integers only, at most `MAX_COUNT` = 10⁴ by default, so `parsec.basis(x, 10**400)` raises
  instead of looping).

Optional parameters whose default is `None` (`a0`, `d1`, `te_offset`) are passed through
`given(...)`, which drops them when omitted. Every public generator, mean-line, basis and fit
function validates its numeric inputs this way before any other use of them, so no non-finite
number reaches a section and every invalid input raises `ValueError`, never `OverflowError`,
`TypeError`, a NumPy casting error or `ZeroDivisionError`. The cached functions (`thickness_form`,
`four_digit_modified`, `sixteen_te_blend_length`, `sixteen_te_min_monotone_length`) use
`finite_cache(maxsize, scalars=(...))`, an `lru_cache` that runs `require_scalar` on the named
parameters (and a hashability check on the rest) before the cache lookup; `lru_cache` alone hashes
the arguments first, so `Decimal('sNaN')` raised `TypeError` there in round 1, and in round 2 a
numeric string still reached the function body (VD-16: 65 of the verifier's 242 probes leaked a
non-`ValueError`; none does now). Integer station counts are limited to [2, 10⁷] (`MAX_STATIONS`,
a memory guard), and family and designation arguments must be strings.

**Helpers and records (VD-19, issue #43).** The remaining public helpers validate the same way:
`a0_from_le_index`, `k2_over_k1` (p in [0, 1], m in (0, 1): the expression has a pole at m = 1),
`te_blend_weight` (s ≥ 0), `FourDigitModified.half_thickness`, `ThicknessForm.half_thickness` and
`.upper_curve` (n in [1, `MAX_STATIONS`]), `cosine_stations` (n in [2, `MAX_STATIONS`]),
`combine_normal`, `monotonicity_warnings`, `parsec.recover_parameters` (six coefficients, and a
named `ValueError` when s′ has no interior crest), and the records `NumericalError` (a finite
value ≥ 0) and `SectionCoordinates` (finite `stations` (n,), `upper` and `lower` (n, 2)). One
non-finite value is accepted on purpose: `combine_normal`'s `dyc` may be ±∞, because the a-series
mean lines return the vertical tangent there (x = 0, and x = 1 for a = 1) and δ = arctan(±∞) = ±π/2
is exact; NaN is rejected. All 2 140 probes of the verifier's round-4 matrix (137 routes) now raise
`ValueError` naming the parameter.

**Decimal and Fraction (VD-21, issue #44).** They are accepted, as documented above, and mean
exactly their nearest double: `finite_scalar(name, value)` returns `float(value)` (correctly
rounded for both types), and the records (`ParsecSurface`, `CSTAirfoil`, `BSplineSurface`,
`NumericalError`, `SectionCoordinates`) store that float, never the raw value. A call with
`Decimal(repr(v))` or `Fraction(v)` therefore gives a result bit-identical to the call with `v`
(tested for every scalar slot). No computation is done in extended precision.

**Counts inside the cap (VD-20, issue #44).** `require_int` admits orders and derivative orders up
to `MAX_COUNT` = 10⁴, and the arithmetic now supports the whole range:

* `cst.bernstein(ψ, n)` is evaluated directly, `K_{i,n} ψ^i (1−ψ)^(n−i)`, for n ≤ 1000
  (`BERNSTEIN_DIRECT_MAX_ORDER`; results unchanged), and above that as
  `exp(ln K_{i,n} + i ln ψ + (n−i) ln(1−ψ))`, with `ln K` from the exact integer `K_{i,n}` and
  `log1p` for ln(1−ψ); exact 1 and 0 at ψ = 0 and 1. The relative error is about
  (|ln K| + i|ln ψ| + (n−i)|ln(1−ψ)|)·ε: measured against exact rationals at most 5.7×10⁻¹³ on the test sample (full rows up to 1.34×10⁻¹², still inside the bound) at
  n = 10⁴ (0.10 of the stated bound), and Σ_i B_i differs from 1 by at most 6.3×10⁻¹³.
  Before, `float(math.comb(n, i))` overflowed from n = 1030.
* `parsec.basis(x, k)` evaluates `c_j x^(j−1/2−k)`, `c_j = Π_{m<k}(j − 1/2 − m)`, directly and
  recomputes any entry whose direct value overflows or underflows (c_j beyond the double range from
  k ≈ 170, or the power outside the normal range) as `±exp(ln|c_j| + (j−1/2−k) ln x)`, `ln|c_j|`
  from exact integers. If the true value at x > 0 exceeds the double range it raises `ValueError`
  instead of returning ∞ (`basis(x, 400)` is about 10¹³⁸⁴ at x = 0.05). At x = 0 the derivatives
  with j − 1/2 < k are ±∞ by definition, as before. x < 0 raises (x^(j−1/2) is not real there).

**Surface warning (VD-06).** `monotonicity_warnings(stations, upper, lower)` adds a section warning
when the x of either surface fails to increase strictly at stations aft of `NOSE_REGION` (x/c =
0.05). The warning states the largest decrease and where it occurs. Inside the nose region a
cambered section's upper surface legitimately turns back (the LE lies at x < 0), so no check is
made there.

`NumericalError(quantity, value, unit, method)` records the per-result numerical error estimate.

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

The 64–67 and 64A/65A arrays were extracted from naca456, so for those families the naca456
comparison checks the algorithm and interpolation, **not** the data (because the stored arrays
share `naca456`'s `epspsi.f90` table; verification VD-10). The
round-2 verifier found and transcribed the TM X-3069 PHEP64 listing (ε only, I = 1–50) and
confirmed the stored 64 ε array against it (§8 item 2); the 64 ψ and the other arrays have no
printed check. The independent evidence for them is the printed
[NACA-R824]/[NACA-R903] ordinate tables, with the exceedances recorded in §8. The verifier's own
conformal-mapping oracle (separate code; ≤ 1.07×10⁻⁶ c) used the printed PHEP63 values for 63-012
and 63-018 but the stored arrays for 64-010, so for the 64 family it checks the mapping only.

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
([NASA-TMX3069] p. 6) by `mean_lines_combined(x, [(a, c_li), …])`. Summing slopes pointwise would
give +∞ + (−∞) = NaN at an end where lines of opposite sign diverge (VD-02), so the end slopes are
taken as analytic limits:

* Near x = 0 every line's slope is `−C ln x + F + o(1)`, with `C = c_li/[2π(a+1)]` (a < 1) or
  `c_li/(4π)` (a = 1). The combined slope at x = 0 is +∞·sign(ΣC), or the finite ΣF when ΣC
  cancels.
* Near x = 1 only a = 1 lines diverge, as `+c_li/(4π)·ln(1−x)`. The combined slope at x = 1 is
  −∞·sign(ΣC₁), or the finite sum of the end slopes when ΣC₁ cancels.
* "Cancels" means |ΣC| ≤ 1×10⁻¹²·Σ|C|; this only absorbs floating-point rounding of exactly
  balancing inputs.

The end **ordinates** are finite closed-form values (0 at both ends for every a-series line), so
they need no special treatment. A single line, or lines of one sign, give the same result as
before, bit for bit.

**6A "a = 0.8 (modified)"** follows the [NASA-TMX3284] listing lines A3270–A3420:

1. Take the a = 0.8 line multiplied by 0.97948.
2. From `SIX_A_SWITCH_X = 0.874411`, the first x where that slope reaches −0.24521 c_li, to the
   trailing edge, use the straight line `y = 0.24521 c_li (1 − x)`.

"To the trailing edge" is what the listing itself does: once the slope test switches to the line,
`IF6XA(L)=1` (A3420) latches it for every later station, and A3170 then sets the slope to −0.24521
for the rest of the chord ([NASA-TMX3284] printed pp. 20–21) (VD-07). [NASA-TM4741] p. 8 ("from
about the 85-percent-chord station to the trailing edge") and the [NACA-R903] 64A210 ordinates at
x = 0.90 and 0.95 agree.

The ordinate jumps up by `SIX_A_ORDINATE_STEP` = +5.908×10⁻⁴·c_li at the switch (line minus
curve), as in the listing; no blending is specified. Every cambered 6A section carries a warning
stating the step's size for its c_li (VD-05).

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
* Cambered 6A sections add the ordinate-step warning (§2.2).
* Any section whose surface x stops increasing aft of x/c = 0.05 adds the monotonicity warning
  (§1). For standard 6A sections this happens only at very fine spacing: at 1000 cosine intervals
  the upper surface of 64A410, 65A410 and 64A610 overshoots x = 1 by 3.8×10⁻⁷ to 1.78×10⁻⁶ c and
  comes back, because the mean-line slope −0.24521 c_li is applied right up to the TE (listing
  behaviour). At 400 intervals or fewer they are monotone. At extreme parameters the overshoot is
  larger: 65A with t/c 0.39 and c_li 1.5 overshoots x = 1 by 1.66×10⁻⁴ c on the upper surface at
  120 intervals.

### 2.5 Numerical-error records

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
the [NASA-TMX3284] listing. The two systems are solved exactly, in rational arithmetic on the
binary64 inputs (m, a₀, d₁, d₀ = 0.002, 0.1), and each constant is rounded once to the nearest
double. The front right-hand side has terms in √m, so a₁–a₃ are `P + Q√m` with rational P, Q,
rounded by bracketing √m until the bracket rounds to one double. The constants are therefore
correctly rounded and the same on every platform (a floating-point solve gave LAPACK-dependent
last bits, up to about 3.5e-13 relative).

**Domain (VD-09).** TM-4741 p. 4 says the tabulated d₁ values "were chosen … to avoid reversals of
curvature". With an explicit d₁ (or a₀) the solved polynomials can cross zero: for example
m = 0.65 with d₁ = 0.2 gives min y/c = −0.0162 at t/c = 0.12. `four_digit_modified` therefore
checks that neither polynomial has a root on its own interval, so that the half-thickness is
positive on 0 < x ≤ 1. The roots are counted exactly, by Sturm's theorem in rational arithmetic
on the stored constants, a tangential (double) zero included. With the correctly rounded
constants, a form within rounding of tangency is decided by the polynomial it evaluates and the
same way on every platform (before, `np.roots` with a tolerance on the imaginary parts, and
constants from a floating-point solve, decided such forms by rounding, differently with each
LAPACK build). If it is not positive, it raises `ValueError` naming x_max, d₁, a₀, where the
form crosses zero and its minimum.

*Evaluation.* For an accepted form the exact polynomial is positive on 0 < x ≤ 1. The
floating-point ordinate is not clamped; it can be off by a bounded round-off and so be 0 or
slightly negative at a near-tangent minimum (e.g. −1.4e-17 for m = 0.8065262513909601,
a₀ = 0.17723054053071993, d₁ = 1.362903097516028, t/c = 0.2 at x = 0.183950202468). Counting
the roundings of `half_thickness` (√x, then Horner in x, at most 7 roundings per term with the
final scaling; aft, Horner in u = fl(1 − x) with u's own rounding, at most 10) gives
|ŷ − y| ≤ γ₁₀·s·Σᵢ|cᵢ|·|bᵢ(x)| (s = (t/c)/0.2; bᵢ = √x, x, x², x³ front, 1, u, u², u³ aft;
γₖ = ku/(1 − ku)), so ŷ ≥ −γ₁₀·s·Σᵢ|cᵢ||bᵢ(x)|, about 2.8e-16 in that example.

The check is positivity, not "no curvature reversal": a strict curvature rule would reject the
tabulated I = 9 forms at m = 0.5 and 0.6, which TM-4741 itself lists. Every tabulated
combination (I = 0–9, m = 0.2–0.6) passes. With x_max so close to 0 or 1 that a constant is
beyond the double range (e.g. x_max = 10⁻³⁰⁰ with d₁), it raises `ValueError` (round 1 raised
`ZeroDivisionError`, VD-13).

API: `four_digit_modified(t, le_index, x_max, a0=None, d1=None)`,
`naca4_modified_section(t, le_index=6, x_max=0.3, *, a0=None, d1=None, stations=100)` (VD-08;
an explicit a₀ or d₁ is appended to the section name) and `naca_modified("0012-64")`.

**16-series** ([NASA-TM4741] p. 4) is the 4-digit-modified form with I = 4 and m = 0.5 (16-012 ≡
0012-45), plus the a = 1.0 mean line (§2.2). API: `naca16_section(t, c_li)` and
`naca_modified("16-212")`.

**16-series trailing edge (VD-01).** The a = 1.0 slope is −∞ at x = 1, so the exact normal
combination lays the TE half-thickness y_t(1) = 0.002·t/0.2 *along* the chord. For c_li > 0 the
TE points land at (1 + y_t(1), 0) (upper) and (1 − y_t(1), 0) (lower), and over the last few
stations the lower-surface x runs backwards (16-212: 1.0012 and 0.9988). The
three references treat the end differently:

* [NASA-TM4741] p. 9 states the normal combination and no end rule.
* The [NASA-TMX3284] listing (label 330) does lay the a = 1 TE thickness along the chord (Z1 =
  −10¹⁰), and evaluates the slope at max(x, 0.005) near the LE.
* [PDAS-NACA456] (`MeanLine6`) sets the slope to 0 when 1 − x < 10⁻⁷, which lays it perpendicular
  to the chord only at x = 1 and leaves the reversal at the stations just ahead of it.

None of them keeps x monotone, so AeroForge adopts its own convention and labels it as such. Over
the last L of chord the thickness direction angle is blended from the mean-line normal to the
chord normal (round 2, VD-11; blend length `max(L_min, y_t(1))`, round 3):

    θ(x) = w(s)·arctan(dy_c/dx),   s = (1 − x)/L,   w(s) = 10s³ − 15s⁴ + 6s⁵ (s < 1), 1 (s ≥ 1)

`te_blend_weight` is the quintic "smootherstep": w and its first two derivatives are continuous at
s = 1 and s = 0, so the surfaces have continuous slope **and** curvature at x = 1 − L. Round 1
used w = s, which left a corner there (2.19°/1.83° upper/lower on 16-212, up to 27.7° at
t/c 0.30, c_li −1.5). The C1 smoothstep 3s² − 2s³ was also measured and rejected: it removes the
corner but leaves a curvature jump of about y_t·6|δ|/L² at 1 − L (≈ 550 c⁻¹ on 16-212).

* The TE points are (1, y_c(1) ± y_t(1)) = (1, ±y_t(1)), as for an uncambered section.
* **L** (`sixteen_te_blend_length`) is **max(L_min, y_t(1))** (chosen to keep the TE at x = 1
  while cutting XFOIL panel-sensitivity spread by 2.5–7.3× vs `L_min` alone with raw panels (1.7× with `PANE`); verification
  VD-18): the smallest monotone length, but not shorter than the TE half-thickness. It is
  computed directly as the smallest passing length ≥ y_t(1): y_t(1) itself if it passes, otherwise
  doubled from y_t(1) and bisected exactly as for L_min. Both definitions agree because every
  length above L_min also passes (below). Reason: with L_min alone the last panel spans the whole
  blend at ordinary spacing (16-212: L_min = 3.1×10⁻⁴ c, TE angle +59.8 % against 16-012 at 100
  intervals), so a solver that panels the given points sees a station-count-dependent TE. In the
  verifier's XFOIL 6.99 study (Re 3×10⁶, 60–299 cosine intervals, report Part D.B.2) the raw-panel
  (no `PANE`) cl/cm/cd spreads over station counts were 2.5–7.3 times larger with L_min than with
  the floor, with `PANE` 1.7 times, and L_min had 4 non-converged points against none. The floor
  binds for |c_li| up to about 0.66–0.90 (0.88 at t/c 0.12, 0.71 at 0.39, 0.66 at 0.001;
  `test_vd18_where_the_floor_binds`); above that L = L_min.
* **L_min** (`sixteen_te_min_monotone_length`) is the smallest length for which both surfaces satisfy
  dx_surface/dx ≥ 10⁻³ (`TE_BLEND_MARGIN`) for every x ≥ 0.05. It is computed per section, from the
  analytic derivatives x_u′ = 1 − y_t′ sin θ − y_t cos θ θ′ and x_l′ = 1 + y_t′ sin θ + y_t cos θ θ′,
  on 3600 points inside the blend (s log-spaced from 10⁻¹² plus uniform) and 3000 log-spaced points
  ahead of it. Start at y_t(1); double or halve until the criterion changes; then bisect on log L
  to a relative width of 10⁻⁹ and return the passing end. The margin keeps the computed x strictly
  increasing in floating point: a station gap of 10⁻¹² c moves x by at least 10⁻¹⁵ c, several
  units in the last place at x ≈ 1. Over t/c 0.001–0.3999 and 0.01 ≤ |c_li| ≤ 1.5 the criterion
  was checked to hold at every length from L_min to 0.5 c (60 lengths per section; the verifier
  checked 300 per section on 40 sections, R11.4) and to fail at L_min·(1 − 10⁻⁶), so the
  bisection returns the minimum. L_min is symmetric in the sign of c_li and shrinks with it:
  0.13·y_t(1) at |c_li| = 0.1, 0.26·y_t(1) for 16-212 (3.10×10⁻⁴ c), 0.60·y_t(1) for 16-512
  (7.22×10⁻⁴ c), and at most 3.04·y_t(1) = 0.0122 c (t/c → 0.4, |c_li| = 1.5). With the floor,
  16-212 and 16-512 both use L = y_t(1) = 1.2×10⁻³ c; the largest L is still 0.0122 c. Round 1 took
  the smallest of y_t(1)·1.1^k, up to 4.4 times longer than needed; round 2 used L_min alone.
* Ahead of x = 1 − L the section equals the exact normal combination bit for bit (w = 1 exactly).
* **Displacement from the exact normal combination (VD-12).** The largest is at x = 1 itself,
  where the exact normal (slope −∞) gives (1 ± y_t(1), 0) and the blend (1, ±y_t(1)): √2·y_t(1),
  i.e. 1.70×10⁻³ c for t/c 0.12 and 5.52×10⁻³ c for t/c 0.39. Over x < 1 the supremum is
  approached as x → 1, where w → 0, so it does not depend on the weight or on L (these are maxima
  over representable doubles x ≤ 1 − 2⁻⁵³; the mathematical supremum over x < 1 is √2·y_t(1),
  approached only where 1 − x is far below 2⁻⁵³, verification N-12): 6.28×10⁻⁴ c for
  16-212, 1.12×10⁻³ c for 16-512 and 4.86×10⁻³ c for t/c 0.39, c_li 1.5 (measured on 1000 cosine
  intervals plus 20 000 stations log-spaced down to 1 − x = 10⁻¹⁶). Round 1 documented 2.4×10⁻⁴
  and 3.3×10⁻³ c, which were values at particular cosine station sets with x = 1 excluded.
* **TE angle.** The last-panel included angle depends on the station count, because the a = 1
  mean line's own slope diverges at x = 1. For 16-212 / 16-512 at 20, 100, 200 and 1000 cosine
  intervals it is 30.87 / 31.16 / 30.46 / 29.88° and 30.63 / 31.04 / 27.15 / 24.43°, against
  30.91 / 31.17 / 31.18 / 31.18° for 16-012. Over the 60–299 intervals XFOIL can load, 16-212
  stays within +4.2 / −2.8 % of 16-012 (`test_vd18_16_212_te_angle_stable_over_xfoil_station_counts`).
  Earlier rounds: round 2 (L = L_min) 30.87 / 49.80 / 33.72 / 29.89° and 30.63 / 40.70 / 28.24 /
  24.43° (+60 % on 16-212 at 100 intervals, where the last panel, 2.5×10⁻⁴ c, spanned the whole
  blend); round 1 30.87 / 32.74 / 33.32 / 34.85° and 30.63 / 39.54 / 41.97 / 47.20°.
* **Known limitation (R1.8 residual).** At fine spacing the angle of a strongly cambered section
  shrinks with the mean-line slope: 16-512 is −12.9 % at 200 intervals, −15.6 % at 299 and −21.7 %
  at 1000. No thickness direction held constant over the last panel gives more than 27.44° (−12 %)
  for 16-512 at 1000 intervals, so no convention without a rotation-rate term stays within 10 % of
  16-012 there (`test_vd11_te_angle_ceiling_of_any_constant_direction`); the verifier's R1.8 test
  remains a strict xfail for this reason.
* **Alternative with a published basis (not adopted).** [NACA-TN1546] Table II (PDF p. 18, printed
  p. 16) prints a *finite* a = 1 end slope, ±0.62234·c_li at x = 0 and 100 %, which is the formula's
  slope at x₀ = 4.0124×10⁻⁴. Limiting the TE slope to that value (the verifier's "treatment C")
  gave the smallest `PANE` spreads in the XFOIL study and no convergence failures, but it moves the
  TE points off x = 1 (16-212: x = 1 ± 1.48×10⁻⁴), which would change the documented TE contract
  (points at (1, y_c(1) ± y_t(1))). AeroForge therefore keeps the `max(L_min, y_t(1))` blend;
  treatment C is documented as an alternative.

Uncambered 16-series sections are unaffected.

**Reflexed 5-digit** ([NACA-R537] printed p. 522, Table I), in R537 notation (p = position of
maximum camber, m = junction):

    nose (x < m): y = k₁/6 [(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]
    tail:         y = k₁/6 [(k₂/k₁)(x−m)³ − (k₂/k₁)(1−m)³x − m³x + m³]
    k₂/k₁ = [3(m−p)² − m³]/(1−m)³

* p, m and k₁ (for c_l,i = 0.3) come from Table I for lines 221–251.
* k₁ scales with c_l,i = 0.15·L.
* The thickness is the 4-digit form, `y = (t/0.2)(0.2969√x − 0.1260x − 0.3516x² + 0.2843x³ −
  0.1015x⁴)` ([NACA-R460], as printed in [NASA-TM4741] p. 3).

API: `reflexed_mean_line`, `naca5_reflexed_section("23112")`. The thickness digits must give
0 < t/c < 0.4 (01–39), or the call raises (VD-04). Extreme combinations of high design lift and
high thickness (for example 82137: c_l,i = 1.2, t/c = 0.37) give a surface whose x reverses aft
of the nose; the section is returned as defined, with the monotonicity warning (§1, VD-06).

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

**Parameter domain (VD-14).** The code accepts any finite parameters with 0 < x_crest < 1 and
le_radius ≥ 0, and raises `ValueError` if the coefficients or the ordinates overflow (round 1
returned inf/NaN coordinates silently for z_crest ≥ 10³⁰⁵ and similar). Whether they overflow is
decided by their values, not by LAPACK's intermediates: a right-hand side with an entry beyond
2⁵¹² is divided by a power of two before the solve and the ordinates are evaluated at that
scale (exact, so nothing changes below 2⁵¹²). At x_crest = 0.3, z_crest = 10³⁰⁵ therefore gives
finite ordinates on every platform (coefficients up to 0.24·DBL_MAX), and z_crest = 10³⁰⁷
(coefficients up to 24·DBL_MAX) raises. The project schema states
tighter, physically motivated bounds (chord units), so that every schema-valid PARSEC definition
generates finite coordinates:

| Parameter | Bound | Reason |
|---|---|---|
| x_crest | [0.05, 0.95] | outside the design §2.5 nose region and the last 5 % of chord; `M` is ill-conditioned near 0 and 1 (below) |
| z_crest, z_te | [−1, 1] | an ordinate beyond one chord is not an airfoil |
| le_radius | [0, 0.5] | a circle tangent at the LE (centre (r, 0)) reaches x = 2r, so r ≤ 0.5 keeps it within the chord |
| slope_te | [−10, 10] | a surface angle within 84.3° of the chord |
| curvature_crest | [−1000, 1000] | crest radius of curvature ≥ 0.001 c, about three orders beyond airfoil-like values (NACA 0012 ≈ 0.8) |

Finiteness follows from linearity: each ordinate is `s(x) = g(x; x_crest)·p`, so over the box
|s| ≤ Σ|g_i|·B_i. With the bounds above this is at most 4.25×10⁴ c (at x_crest = 0.95), finite
but absurd (`test_vd14_parsec_schema_box_gives_bounded_coordinates`).

*Sensitivity to the crest position (VD-17).* The change of an ordinate per unit change of
parameter p_i is `∂s/∂p_i = g_i(x; x_crest)`, the i-th entry of `basis(x)·M⁻¹`. Its largest
value over x ∈ [0, 1] and over the parameters is the z_crest entry, attained near x ≈ 0.64 for
small x_crest. Evaluated with the code's own `basis` (20 001 uniform plus 5000 log-spaced x, then
a bounded 1-D refinement):

| x_crest | 0.004 | 0.01 | 0.05 | 0.3 | 0.95 |
|---|---|---|---|---|---|
| max_x \|∂s/∂z_crest\| (c per unit) | 1.239×10⁷ | **4.895×10⁵** | 1.481×10³ | 1.44 | 1.621×10⁴ |

It grows about as x_crest^−3.5 towards the leading edge (measured: ×25.3 from 0.01 to 0.004, ×331
from 0.05 to 0.01). At the schema's crest bounds it is 1.5×10³ c (0.05) and 1.6×10⁴ c (0.95),
and at x_crest = 0.01 it is already 4.895×10⁵ c, which is why the crest bound is 0.05. Tests:
`test_vd17_parsec_sensitivity_to_the_crest_position` (implementer) and the verifier's
`_unit_sensitivity` in `tests/verify_airfoil_families_r3_contracts.py` (independent assembly of
M; both give 4.8953×10⁵ c at 0.01).
The bounds are generous outer limits; they do not make every schema-valid PARSEC shape an
airfoil.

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
data. No measured or UIUC coordinates are bundled or used (third-party airfoil databases are never bundled).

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
2. **Data independence (VD-10).** The ψ/ε arrays for 64–67 and 64A/65A come from naca456, so
   agreement with naca456 on those thickness forms is not independent evidence for the data. The
   63 and 63A arrays are checked against printed listings (PHEP63, PHEP63A). For the 64 family
   the round-2 verifier transcribed ε for I = 1–50 from the TM X-3069 PHEP64 listing (PDF p. 43):
   39 entries equal the stored values, 11 differ by one unit of the last digit, and re-gridding the
   printed (φ, ε) onto iπ/200 reproduces all 50 (verification report C.B.7). The 64 ψ array and
   the 65–67 and 64A/65A arrays have no printed check; the printed R824/R903 tables, with the
   exceedances of item 1, are their only independent check. naca456 is still an independent implementation for the mean lines, 4-digit-modified,
   16-series and reflexed forms.
3. **Mean-line tables.**
   * The a = 0.5 and a = 1.0 tables are printed in steps of 0.005 % c, so they miss the 1×10⁻⁵
     tolerance at 17 and 13 stations.
   * The a = 1.0 table equals the formula rounded to 0.005 % at every station. In particular,
     x = 0.5 prints 5.515 against the formula's 5.51589 %.
   * The a = 0.5 table does not equal the rounded formula: max 4.66×10⁻⁵ c, re-read from the page
     image. These deviations are recorded too.
4. **6A aft of x/c = 0.95** is computed but is "not useful" per [NASA-TM4741]; a warning is
   attached. At ≥ 1000 cosine intervals, standard cambered 6A sections overshoot x = 1 by up to
   1.78×10⁻⁶ c there (64A610); extreme ones by more (1.66×10⁻⁴ c for 65A, t/c 0.39, c_li 1.5).
   The monotonicity warning reports it; the geometry is not altered (§2.4).
5. **6A modified mean line** has a +5.908×10⁻⁴·c_li ordinate step at x = 0.874411 (listing
   behaviour). It is not blended; a warning states its size (§2.2).
6. **16-series cambered TE is an AeroForge convention (VD-01, VD-11, VD-18).** None of
   TM-4741, TM X-3284 or naca456 gives an end rule that keeps x monotone, so the last
   L = max(L_min, y_t(1)) ≤ 0.0122 c is blended to the chord normal with a C2 weight (§3.1). The
   largest displacement from the exact normal combination is √2·y_t(1) at x = 1 (1.70×10⁻³ c at
   t/c 0.12, 5.52×10⁻³ c at 0.39); over representable x < 1 it is at most 6.28×10⁻⁴ c for 16-212
   and 4.86×10⁻³ c for t/c 0.39, c_li 1.5 (VD-12). The last-panel TE angle of 16-212 stays within
   +4.2 / −2.8 % of 16-012 at 60–299 intervals; that of 16-512 falls to −21.7 % at 1000 intervals
   (R1.8 residual, a property of the a = 1 line). [NACA-TN1546] Table II offers a finite end slope
   as a published alternative that moves the TE off x = 1 (§3.1). Ahead of the blend the 16-009
   thickness and the a = 1 line agree with TN 1546 Table II within half a printed unit except at
   11 recorded entries (source discrepancies, verification S-5).
7. **16-series design lift (VD-15).** The schema bounds |c_li| ≤ 1.5, the measured and documented
   range (L ≤ 0.0122 c). The generator accepts larger values while a monotone blend with L ≤ 0.5
   exists (up to |c_li| ≈ 16 at t/c 0.39, 52 at 0.12, 315 at 0.02), but the blend then covers more
   of the chord (0.091 c at t/c 0.39, c_li 5).
8. **4-digit-modified with explicit d₁ or a₀.** Only positivity of the half-thickness is checked
   (§3.1). The JSON schema cannot express that check, so a schema-valid project can still be
   rejected by the generator (37 of the 138 schema-valid random draws in the contract tests). The
   schema does restrict x_max to the table values when d₁ is absent.
9. **Extreme reflexed and 6A sections** can have non-monotone surfaces aft of the nose (TM-4741
   p. 9: such profiles are "geometrically discontinuous and aerodynamically useless"). They are
   returned as defined, with the monotonicity warning. No self-intersection was found in the
   verifier's extreme cases.
10. **No 4-digit or 5-digit standard mean lines here.** They live on feat/geometry
   (`aeroforge.geometry.airfoil`). 4-digit-modified sections are therefore symmetric unless
   combined by the caller.
11. **PARSEC** is per-surface only, and its schema bounds (§5) are generous outer limits: a
    schema-valid PARSEC definition generates finite coordinates, not necessarily an airfoil.
12. **LE radius** of 6/6A forms is the mapped value, not the hand-faired published one.
