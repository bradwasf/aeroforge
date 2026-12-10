# Independent verification: airfoil geometry families and contracts (T22-01/02/03, PR #35)

Verifier branch `verify/airfoil-families`, created from `origin/feat/airfoil-families` at
`e999d09`. The implementation is not changed. New tests are in `tests/verify_airfoil_families_*.py`.
Defects are strict `xfail`s that name the defect ID.

Part A was written and committed **before any check was run**: before any test or script, any
source download, and any comparison. Part B onwards records what was measured. Every number in
Part B is copied from test or script output. None is estimated.

---

## Part A — Expectations and tolerances (pre-registered)

Notation: c is the chord, and ordinates are in chord units. "Code" means the PR #35
implementation (`aeroforge.airfoil`). "Oracle" means the verifier's own implementation in
`tests/verify_airfoil_families_oracle.py`, written from the sources and not from the code. naca456
is **not** used as a reference anywhere in this verification.

### A.1 From-source hand checks (second transcription, D-015)

Sources are downloaded from NTRS into a scratch directory outside the repository. Each PDF's
SHA-256 is compared with the one recorded in the fixtures and SOURCES.md. Pages are rendered to PNG
with pypdfium2 and read by eye. The verifier transcribes each entry from the page image **before**
looking at the fixture value.

| ID | Entry | Expectation | Tolerance |
|---|---|---|---|
| A1.0 | PDF SHA-256 of R824, R903, R537, TM-4741, TM X-3284, TM X-3069 | equal to the hashes in the fixtures and SOURCES.md | exact |
| A1.1 | ≥ 30 printed entries: R824 thickness tables (incl. 65-008 x = 1.25 %, 66-010 x = 65 %, 63₄-021 x = 2.5 %), a = 0.5 and a = 1.0 mean-line tables, R903 64A010 (incl. x = 100 %, TE radius), R537 Table I rows, TM X-3069 PHEP63 sample | the second transcription equals the fixture | exact (printed digits) |
| A1.2 | R824 printed p. 97 (a = 1.0), y at x = 50 % | reads 5.515 | exact |
| A1.3 | the code at each hand-checked station | within the §7.1 tolerance of the printed value, or equal to the pinned deviation | 5.5×10⁻⁵ c (R824 thickness); 1×10⁻⁵ (mean lines); pinned values ±1×10⁻⁷ |
| A1.4 | ≥ 2 pinned exceedances, recomputed by hand from the printed value and the oracle (not the code) | the deviation equals the recorded one | ±2×10⁻⁶ c (the oracle's own interpolation and data-rounding allowance, A3.4) |

### A.2 Errata, re-derived from the mathematics

| ID | Claim | Independent derivation | Pass if |
|---|---|---|---|
| A2.1 | a-series line uses ln, not TM-4741's printed log₂ | Thin-airfoil theory: the loading is ΔC_p = L₀ for x < a and L₀(1−x)/(1−a) aft, with L₀ = 2c_li/(1+a). The slope is dy/dx = −(1/4π)·PV∫₀¹ ΔC_p(ξ)/(x−ξ) dξ + C, the ordinate is integrated with y(0) = y(1) = 0, and the Cauchy principal value is taken by numerical quadrature (no closed form used) | the oracle quadrature equals the code's ln form within 1×10⁻⁸ c_li; the log₂ form misses by ≫ 1×10⁻⁵ |
| A2.2 | a = 1 line is `−c_li/(4π)[(1−x)ln(1−x) + x ln x]` and TM-4741's printed form is wrong | (i) the same quadrature with a uniform load; (ii) the limit a → 1 of the general formula (a = 1 − 10⁻⁶) | (i) within 1×10⁻⁸ c_li; (ii) within 1×10⁻⁵ c_li (O((1−a) ln(1−a))); the printed form fails both |
| A2.3 | reflexed k₂/k₁ = [3(m−p)² − m³]/(1−m)³ (R537) | solve the conditions y(0) = y(1) = 0 and y′(p) = 0 of the R537 cubic pair symbolically | the solution is exactly the R537 expression; the TM-4741 printed expression violates y′(p) = 0 |
| A2.4 | 4-digit-modified follows TM-4741 a₀ and d₁ | read TM-4741 pp. 3–4 and R492 p. 340 for the LE-index meaning (0, 3, 6, 9 = sharp, ¼, normal, 3× normal radius) | I = 9 must give 3× the normal radius; R ∝ a₀² forces a₀ = 0.2969√3 |
| A2.5 | 6A switch at x = 0.874411 (naca456: 0.86) | read the TM X-3284 listing lines A3270–A3420, TM-4741 p. 8 and the R903 text and tables | the code's rule is the listing's rule; a jump in ordinate at the switch is acceptable **only** if the source has it. Expectation, stated before reading: a published mean line is continuous in y, so the 5.9×10⁻⁴ c_li jump is a likely defect unless the listing reproduces it |

### A.3 Independent oracle (`tests/verify_airfoil_families_oracle.py`)

Written from the source equations only.

| ID | Quantity | Oracle method | Tolerance (code vs oracle) | Rationale |
|---|---|---|---|---|
| A3.1 | NACA 4-digit thickness (R460) | polynomial as printed | 1×10⁻¹⁴ c | same closed form; rounding only |
| A3.2 | Reflexed 5-digit mean line, lines 221–251 (R537) | cubic pair with k₂/k₁ derived in A2.3 | 1×10⁻¹³ c (y), 1×10⁻¹² (slope) | closed form |
| A3.3 | a-series mean lines, a ∈ {0, 0.1, 0.3, 0.5, 0.8, 0.9, 1}, and the 6A modified line away from the switch | quadrature of the loading (A2.1); the 6A line from the listing rule as read | 1×10⁻⁸ c_li (y), 1×10⁻⁷ c_li (slope) | quadrature accuracy |
| A3.4 | 6-series thickness (63-012, 63-018, 64-010) by conformal mapping | trigonometric (Fourier) interpolation of ψ, ε, which differs from the code's periodic cubic spline. TM X-3069 PHEP63 values for the 63 family; the stored arrays otherwise. Own thickness-ratio iteration; ordinate by root-finding | 2×10⁻⁶ c for 0.005 ≤ x ≤ 1 | interpolation-method difference ≤ the code's own estimate (≤ 5.4×10⁻⁷ c) plus the data-rounding bound (≤ 3.9×10⁻⁶ c, a worst case) |
| A3.5 | 4-digit-modified constants (R492/TM-4741 conditions) | own linear solve in sympy (exact rational arithmetic) | 1×10⁻¹² | exact conditions |
| A3.6 | normal combination (R824 eqs. 1–4) | own implementation | 1×10⁻¹⁵ c | identical arithmetic |

### A.4 Exceedances (R824 65-008, 65-010, 66-010, 66₁-012)

Two hypotheses:

* **H-fair**: the printed tables were hand-faired or computed less accurately in 1945.
* **H-code**: the code is wrong.

Evidence that would support H-fair:

1. The independent oracle (A3.4, different interpolation) misses the same stations by the same
   amounts, within 2×10⁻⁶ c.
2. The printed column is less smooth than the computed one at the exceedance stations. The test
   is a station-local roughness measure on the printed ordinates (divided differences against a
   smooth local fit), compared with the same measure on the computed ordinates.
3. The deviation pattern is smooth in x, which indicates a systematic method difference, or is
   isolated, which indicates a print or fairing error.

Treatment: pinning is acceptable if the fixture records each deviation with its cause. It must not
silently widen any tolerance. It must also fail if the code moves towards **or** away from the
table, which the implementer's ±1×10⁻⁷ pin does by construction; this is to be confirmed.

### A.5 Properties (`tests/verify_airfoil_families_properties.py`)

| ID | Property | Expectation | Tolerance |
|---|---|---|---|
| A5.1 | TE closure | 6-series: closed (gap 0). 4-digit thickness: open, gap = 2·0.0021·(t/0.2). 4-digit-modified and 16-series: open, gap = 2·0.002·(t/0.2). 6A: R903 prints an open TE (y = 0.021 % at x = 100 %, TE radius 0.023 %), while the code closes it (documented in the module doc §8.1 and pinned) | 1×10⁻¹⁵ c |
| A5.2 | monotone x | symmetric sections: x strictly increasing on each surface. Cambered sections: in Selig order, x has a single minimum (the nose) and is monotone on both sides. The design §2.5 rule is "monotonic beyond the nose region" | strict |
| A5.3 | no self-intersection | segment-intersection test on the closed Selig polygon (TE gap included) over a fuzzed parameter grid within the schema domain, including t/c → 0.39, c_li up to 1.5, a ∈ [0, 1], and every 4-digit-modified I and m | zero crossings, except cases the docs list as invalid |
| A5.4 | symmetry | c_li = 0 and symmetric forms: lower = −upper | exact (0.0) |
| A5.5 | scaling | 4-digit-modified and 4-digit thickness are linear in t; mean lines are linear in c_li | 1×10⁻¹⁵ relative |
| A5.6 | continuity at the 6A switch | see A2.5. The code jumps in y | expected to fail unless the source shows the jump |
| A5.7 | LE radius | 4-digit-modified: a circle fitted to the generated points near the nose gives (a₀t/0.2)²/2. 6-series: the reported mapped radius matches a fit to the generated points | 1 % relative (fit error) |
| A5.8 | degenerate parameters | t = 0, t ≥ 0.4, m (x_max) = 0 or 1, unknown family, a outside [0, 1], le_index in (8, 9), CST with zero weights, PARSEC x_crest 0 or 1, B-spline n ≤ p: each raises `ValueError` or is handled as documented, and never returns NaN or inf silently | behaviour exactly as documented |
| A5.9 | fuzzing | 2 000 random parameter sets per family within the schema domain: either `ValueError`, or a finite section satisfying A5.1–A5.3 | no other exception types |

### A.6 Contracts and schemas (`tests/verify_airfoil_families_contracts.py`)

| ID | Check | Expectation |
|---|---|---|
| A6.1 | schemas valid under Draft 2020-12; `$id` resolves | pass |
| A6.2 | schema ↔ code: each family's `params`, generated at the schema bounds and at random points, is accepted by the generator, or the schema excludes it | expected mismatches, to be measured: `le_index` in (8, 9) and non-integer values; `x_max` outside the d₁ table without `d1`; B-spline `degree ≥ len(control)` |
| A6.3 | round-trip | `json.loads(json.dumps(doc)) == doc`; the canonical hash is invariant under key order and whitespace |
| A6.4 | unknown fields | adding an unknown key to **every** object in both fixtures is rejected |
| A6.5 | non-finite numbers | `NaN` and `Infinity` (which Python's `json` reads and writes by default) must be rejected wherever a number is allowed. Expectation: JSON Schema numeric bounds do not reject NaN, so this is a likely defect |
| A6.6 | units | angles in radians: the polar `alpha` axis and the `te_angle` constraint are documented in rad, and the fixture values are plausible in rad (|α| ≤ π/2) |
| A6.7 | write paths | running the generator modules and the PR's tests leaves `git status --porcelain --ignored` unchanged, apart from caches already ignored. No code path writes outside `.tools/` (build script) or pytest temporary directories |

### A.7 Licence and data hygiene

| ID | Check | Expectation |
|---|---|---|
| A7.1 | history, not just HEAD: `git log --all`-scope blobs added by the PR's commits | no `*.pdf`, `*.zip`, `*.f90`, `*.f`, compiled binaries, `.dat`, or UIUC coordinates |
| A7.2 | the ~88k inserted lines | dominated by `naca456_oracle.json` (program output, not source). Each fixture states source, page, PDF SHA-256 or generating command, and licence basis |
| A7.3 | `_naca6_data.py` (ψ/ε copied via naca456 `epspsi.f90`) | provenance is recorded. Licence basis: the NASA data are US government work, and PDAS states public domain. Check consistency with D-031 ("used only as an independent test oracle") |

### A.8 Docs vs evidence

Every numerical claim in `docs/modules/airfoil-geometry.md` and
`validation/reports/airfoil-families.md` that this verification reproduces is compared with the
measured value. An accuracy claim with no test behind it is flagged.

### A.9 Severity scale (fixed before testing)

* **Critical**: wrong geometry in a documented, in-domain use with no warning; or a licence
  violation.
* **Major**: a wrong or discontinuous result in a documented use with a ≥ 1×10⁻⁴ c effect; a
  contract that accepts invalid data in a way that reaches solvers; or an unsupported accuracy
  claim in the docs.
* **Minor**: a schema/code mismatch that is rejected loudly; a doc inaccuracy with no numerical
  effect; missing provenance detail.
* **Note**: an observation, with no action required.

### A.10 Addendum: checks added after reading the sources, before running anything

The verifier read the sources after Part A was committed (commit `e5fc609`) and found three more
reference values. The checks below were added and committed before any code was run against
them.

| ID | Check | Reference | Tolerance |
|---|---|---|---|
| A10.1 | the 6A "a = 0.8 (modified)" mean line, y_c and dy_c/dx at all 26 stations | [NACA-R903] **Figure 3** (printed p. 8, PDF p. 12), c_li = 1, a primary table of the mean line itself. The PR does not use it; it checks the 64A210 section instead | ½ unit of the printed last digit: 5×10⁻⁶ c (y) and 5×10⁻⁶ (slope), plus 1×10⁻⁸ for quadrature |
| A10.2 | thin-airfoil integrals of the code's mean lines (Glauert, x = ½(1 − cos θ)): c_li = 2∫₀^π y′ cos θ dθ, α_i = (1/π)∫₀^π y′ dθ, c_m,c/4 = (π/4)(A₂ − A₁) | R824 printed α_i and c_m,c/4: a = 0.4 (3.46°, −0.121), a = 0.5 (3.04°, −0.139), a = 1.0 (0°, −0.250); R903 Fig. 3 (6A: α_i = 1.40°, \|c_m\| = 0.219) | c_li = 1 to 1×10⁻⁶ for the a-series and to 2×10⁻³ for 6A (the 0.97948 factor and the straight part); α_i to 0.005° + 1×10⁻⁶; c_m to 0.0005 + 1×10⁻⁶ (½ unit of the printed digit) |
| A10.3 | reflexed lines 221–251: R537 states "m was determined to give C_m,c/4 = 0 and, finally, k₁ was calculated to give C_L,I = 0.3" | R537 p. 522 | c_m,c/4 = 0 within 2×10⁻³, and c_l,i = 0.3 within 1×10⁻³. Both allowances cover the rounding of the printed m (±5×10⁻⁵) and k₁ (4–5 significant digits). Also computed for TM-4741's printed k₂/k₁, which is expected to fail |
| A10.4 | NACA 6A TE: the code's mapped TE vs R903's straight 80–100 % sides | R903 Tables I/III: TE ordinate 0.021 % c, TE radius 0.023 % c | reported only; TM-4741 p. 11 says the computed 6A profile is "not useful past x/c = 0.95" and recommends extrapolating from 0.95 |

TM X-3284 listing lines A3150–A3170 and A3390–A3420 (read on PDF pp. 22–23) **latch** the 6A
straight line through the flag `IF6XA(L)`. Once a station has switched, `TANTH` is set to −5 at
every later station, which keeps the straight line to the TE. Expectation for A2.5: the code's
"to the trailing edge" behaviour reproduces the listing. The ordinate jump also exists in the
listing, which applies the switch at the first discrete station where the slope is ≤ −0.24521.
Whether the jump is acceptable is decided by A10.1 against R903 Figure 3.

---

## Part B — Results

Environment: Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1, jsonschema 4.26.0, macOS 27.2.1 arm64.
Verifier test files: `tests/verify_airfoil_families_oracle.py` (84 passed),
`tests/verify_airfoil_families_properties.py` (64 passed, 9 strict xfail) and
`tests/verify_airfoil_families_contracts.py` (46 passed, 13 strict xfail). Each strict xfail names
its defect ID. When a defect is fixed, its xfail turns into an XPASS failure, and the marker must
then be removed. Every number below comes from these tests or from the scripts quoted with
them. naca456 was **not** rebuilt or run. The verification uses its own oracle instead (Part A
preamble).

### Deviations from the pre-registered plan

* **A2.3 and A3.5 without sympy.** sympy is not installed in the locked environment, and adding
  a dependency was out of scope. Both are solved numerically instead:
  * A2.3: k₂/k₁ from the condition y′(p) = 0, found by `brentq` to `xtol` 1×10⁻¹⁵.
  * A3.5: a 5×5 float solve of the defining conditions.

  The tolerances were not changed: 1×10⁻¹² for both, plus 1×10⁻¹³ for the A3.2 ordinates.
* **A1.4 oracle data.** The oracle uses its own Fourier interpolation and its own iteration, but
  it reads the code's ψ/ε arrays (`_naca6_data`). For the 63 family those arrays are checked
  against the TM X-3069 PHEP63 listing, 25 values transcribed again here. A1.4 therefore rules
  out the code's interpolation and iteration as the cause of the exceedances. It does **not**
  rule out the 1995 ψ/ε data, which no primary listing in this verification covers for the 64–67
  families.
* **Hypotheses that proved false.** These are reported here and were not tuned away:
  1. A2.5 / A5.6: the 6A ordinate step was expected to be a defect. It is in the listing, and the
     published constants force it.
  2. The scaled a = 0.8 curve was expected to cross the straight line below x = 0.85. It never
     crosses it.
  3. TM-4741's printed k₂/k₁ was expected to give |c_m| > 2×10⁻³. That holds only for line 251
     (−0.0067). Lines 221–241 stay within 2×10⁻³.
  4. Extreme camber on thick sections was expected to self-intersect. It does not, in any case
     tried.
  5. A.4 evidence 2 (the printed column is locally rougher than the computed one) was not found.

### B.1 From-source checks (A.1)

| ID | Result | Evidence |
|---|---|---|
| A1.0 | **pass** | All 7 downloaded NTRS PDFs (R824, R903, R537, R492, TM-4741, TM X-3284, TM X-3069) have the SHA-256 recorded in SOURCES.md, and in every fixture that cites them. The PDFs are kept outside the repository and are not committed. |
| A1.1 | **pass** | `tests/fixtures/airfoil/verify_second_transcription.json` holds 486 numbers read again from the page images. This includes 5 R824 thickness tables (63₄-021, 65-008, 65-010, 66-010, 66₁-012), the a = 0.5 and a = 1.0 tables, R903 64A010 with the TE (0.021 %) and the TE radius (0.023 %), R537 Table I and 25 PHEP63 values. Every value that also appears in a PR fixture is identical (`test_A1_4_*`, `test_A1_1_*`). |
| A1.2 | **pass** | R824 printed p. 97 (PDF p. 101), a = 1.0, x = 50 %: reads **5.515**. The formula gives 5.51589 %, which is 5.515 at the table's 0.005 % step. The a = 1.0 table equals the rounded formula at every station (`test_A1_1_*`). |
| A1.3 | **pass** | At every hand-checked station the code is within the §7.1 tolerance or equal to the pinned deviation within ±1×10⁻⁷ (`test_A1_3_*`). |
| A1.4 | **pass** | The oracle reproduces all 19 pinned stations of the 5 re-read tables within 1.1×10⁻⁶ c (tolerance 2×10⁻⁶). See the table in B.4. |

Observation (Note): R824 PDF p. 77 has a third table labelled "NACA 64,2-015" with LE radius
1.65. Its ordinates differ from the p. 79 64₂-015 table that the fixture uses. The verifier
transcribed it (`r824_p77_third_table`) but did not interpret it. It does not affect any test.

### B.2 Errata (A.2)

| ID | Result | Measured |
|---|---|---|
| A2.1 ln vs log₂ | **pass** | The loading quadrature equals the code for a ∈ {0, 0.1, 0.3, 0.5, 0.8, 0.9, 1}: ≤ 8×10⁻¹⁷ in y and ≤ 3.3×10⁻¹⁶ in slope (tolerance 1×10⁻⁸ / 1×10⁻⁷). The printed log₂ form misses by 6.5×10⁻³ to 3.4×10⁻². TM X-3284 listing A3110 uses the natural log. |
| A2.2 a = 1 form | **pass** | Quadrature equals the code. At a = 1 − 10⁻⁶ the general formula differs from the a = 1 form by 4.7×10⁻⁷ (tolerance 1×10⁻⁵). The TM-4741 p. 8 printed form misses by 0.0692 and has a minimum of −0.0146, so its camber has the wrong sign. |
| A2.3 reflexed k₂/k₁ | **pass** | The root of y′(p) = 0 equals R537's [3(m−p)² − m³]/(1−m)³ for all four rows. TM-4741's printed form gives y′(p) ≠ 0 (> 1×10⁻⁴), so its maximum camber is not at p. TM-4741's own *tabulated* k₂/k₁ follows R537. |
| A2.4 TM-4741 a₀, d₁ | **pass** | With I = 9 the radius is 3.000× the I = 6 radius, and with I = 3 it is 0.250× (a₀ = 0.2969·√3 and 0.2969/2). The d₁ table read again (0.200, 0.234, 0.315, 0.465, 0.700) equals the code. |
| A2.5 6A switch | **pass (expectation refuted)** | The code equals the TM X-3284 rule *including* the `IF6XA` latch on 20 001 points. On [0.5, 1) the scaled a = 0.8 curve lies entirely below the line y = 0.24521(1−x), and the two meet only at x = 1. Every switch point inside R903's window (0.85, 0.90] therefore produces a step. The smallest step is at the code's switch, x = 0.874411, where it is −5.908×10⁻⁴ c_li. The step is a consequence of the published constants, not of the code. |

### B.3 Independent oracle (A.3)

| ID | Result | Measured (tolerance) |
|---|---|---|
| A3.1 4-digit thickness | **pass** | ≤ 1×10⁻¹⁴ |
| A3.2 reflexed lines | **pass** | y ≤ 1×10⁻¹³, slope ≤ 1×10⁻¹² |
| A3.3 a-series and 6A line | **pass** | see A2.1. The 6A line equals the listing rule. |
| A3.4 6-series mapping | **pass** | 63-012: 7.0×10⁻⁷; 63-018: 1.07×10⁻⁶; 64-010: 4.7×10⁻⁷ c (2×10⁻⁶). Scale factor for 64-010: k = 0.475177 (code), 0.475179 (oracle). |
| A3.5 4-digit-modified | **pass** | 5×5 solve, 30 cases (m ∈ {0.2, …, 0.6} × I ∈ {0, 3, 4, 6, 8, 9}), ≤ 1×10⁻¹² |
| A3.6 normal combination | **pass** | ≤ 1×10⁻¹⁵ |

### B.4 Exceedances (A.4)

Deviation = value − printed, in chord units. "Recorded" is the PR's pinned |Δ|.

| Section | x | printed % | code − printed | oracle − printed | recorded |
|---|---|---|---|---|---|
| 65-008 | 0.005 | 0.627 | −6.547e-5 | −6.560e-5 | 6.550e-5 |
| 65-008 | 0.0075 | 0.756 | −8.304e-5 | −8.314e-5 | 8.300e-5 |
| 65-008 | 0.0125 | 0.945 | −9.517e-5 | −9.514e-5 | 9.520e-5 |
| 65-008 | 0.95 | 0.252 | −5.688e-5 | −5.689e-5 | 5.690e-5 |
| 65-010 | 0.0125 | 1.169 | −7.490e-5 | −7.486e-5 | 7.490e-5 |
| 66-010 | 0.65 | 4.302 | +9.972e-5 | +9.916e-5 | 9.970e-5 |
| 66-010 | 0.70 | 3.787 | +5.742e-5 | +5.717e-5 | 5.740e-5 |
| 66₁-012 | 0.65 | 5.139 | +9.587e-5 | +9.556e-5 | 9.590e-5 |
| 63₄-021 (11 stations) | 0.0075–0.70 | | −2.402e-4 … +6.23e-5 | within 1.1e-6 of code | equal |

The evidence for each hypothesis:

1. **Independent oracle (supports H-fair, rejects H-code).** The oracle uses a different
   interpolation and a different iteration. It misses the same stations, with the same sign, to
   ≤ 1.1×10⁻⁶ c.
2. **Roughness (not found; inconclusive).** `test_A4_2_*` compares the median residual from a
   local cubic over the interior stations. Printed and computed columns agree within a factor of
   1.5 for all four sections:
   * 65-008: 1.78e-5 printed vs 2.24e-5 computed
   * 65-010: 2.17e-5 vs 2.95e-5
   * 66-010: 5.00e-5 vs 4.17e-5
   * 66₁-012: 3.67e-5 vs 5.08e-5

   On the 5 % mid-chord grid the measure cannot resolve roughness below about 2×10⁻⁵ c.
3. **Pattern (systematic, not isolated).** The deviations are smooth and clustered:
   * 65-008 and 65-010: the printed nose is thicker for x ≤ 0.0125. This matches the published
     LE radii (0.434 and 0.687 % c), which are larger than the mapped ones (0.410 and 0.627); the
     PR report §4.5 and TM-4741 p. 5 state that the published radii were hand-faired.
   * 66-series: the computed section is thicker at x = 0.65–0.70, just aft of the 66-series
     minimum-pressure station.

**Conclusion.** H-code is rejected. The deviations come from the method and the ψ/ε data, not
from the code. H-fair is consistent with the evidence but not proven, because the 64–67 data are
not checked against a primary listing (see Deviations). The pinning is acceptable:
`test_published_table` requires exactly the recorded stations, with |Δ| within ±1×10⁻⁷, so a code
change towards or away from the table fails. It pins |Δ|, not Δ, so a sign flip of exactly the
same size would pass. That is negligible (Note).

### B.5 Properties (A.5)

| ID | Result | Measured |
|---|---|---|
| A5.1 TE closure | **pass**, except VD-01 | 6-series: closed. 4-digit-modified and 16-series: gap 2·0.002·t/0.2 to ≤ 1×10⁻¹⁵. 4-digit: 2·y_t(1). 6A: closed by the mapping, whereas R903 prints 0.021 % (documented, with a warning; A10.4). **Cambered 16-series: the TE points are (1 ± y_t(1), 0)**, e.g. x = 1.0012 and 0.9988 for t = 0.12, so the TE base lies along the chord (VD-01). |
| A5.2 monotone x | **pass** for the 8 standard sections, **fail**: VD-01 (all 1331 cambered 16-series fuzz cases), VD-06 (36 of 2000 reflexed fuzz cases, e.g. 82137; 65A t 0.39, c_li 1.5 overshoots x = 1 by 1.66×10⁻⁴) | |
| A5.3 self-intersection | **pass** | 0 crossings in 10 000 fuzzed sections, in the 6/6A extremes (t 0.39, c_li 1.5, a 0–1) and in VD-01's geometry |
| A5.4 symmetry | **pass** | lower = −upper exactly (0.0) |
| A5.5 scaling | **pass** | linear in t and in c_li to rtol 1×10⁻¹⁴ to 1×10⁻¹⁵ |
| A5.6 6A continuity | **pass by source** | the step is in the listing and is forced by the constants (A2.5). It is not in the section warnings (VD-05, Note). |
| A5.7 LE radius | **pass** | Richardson limit of y²/2x: within 1 % for 4-digit-modified (I 3, 6, 9) and for the mapped 6/6A radius (64-010, 63-018, 65-008, 64A010) |
| A5.8 degenerate inputs | **fail** (VD-02, VD-03, VD-04) | 24 invalid inputs raise `ValueError` as documented. Not rejected: NaN/inf c_li (6/6A: NaN coordinates; 16-series rejects only by accident, when formatting the label), mean lines with opposite-sign c_li (NaN at LE/TE), reflexed TT outside (0, 0.4) |
| A5.9 fuzzing | **fail** (VD-01, VD-02) | Seed 20261210, 2000 sets per family, counts pinned:<br>naca6: 1708 ok / 292 non-finite<br>naca6a: 2000 ok<br>naca16: 669 ok / 1331 non-monotone<br>naca4_modified: 1791 ok / 209 `ValueError`<br>naca5_reflexed: 1964 ok / 36 non-monotone<br>No exception types other than `ValueError`. |

### B.6 Contracts (A.6)

| ID | Result | Measured |
|---|---|---|
| A6.1 | **pass** | 3 schemas valid under Draft 2020-12; `$id`s resolve; the project → definition `$ref` is enforced |
| A6.2 | **fail** (VD-02, VD-04, VD-08, VD-09) | 21 schema-valid boundary points generate finite sections. Mismatches: `le_index` in (8, 9); `x_max` not exactly in {0.2, …, 0.6} without `d1` (e.g. 0.35); B-spline `degree ≥ len(control)`; `naca4_modified_section` cannot take `a0` or `d1`. Random schema-valid draws (300 per family): naca4_modified 162 `ValueError` (149 x_max, 13 le_index), bspline 173 `ValueError`, naca6 60 non-finite (all opposite-sign lines), and the other 5 families 300 ok |
| A6.3 | **pass** | Round-trip is exact. The canonical hash is invariant under key shuffling and four indent styles, changes when any value changes, and differs for all 12 fixture airfoils |
| A6.4 | **pass** | An unknown key is rejected in 75 of 77 project objects and 10 of 11 polar objects. The 3 that accept it are the documented free-form objects `studies.polar1.settings`, `params.normalisation` and the polar `provenance.settings`. Invalid ids are rejected |
| A6.5 | **fail** (VD-03) | The schemas accept NaN or ±Infinity in 284 of 342 numeric substitutions (project) and 169 of 177 (polar). Python's `json` writes and reads NaN by default |
| A6.6 | **pass** | `alpha` is documented in rad, and fixture \|α\| ≤ π/2. The flap delta (0.0873 rad) and `te_angle` (0.1) are plausible in rad. `te_angle` relies on the schema-wide "radians" statement and has no field-level unit (Note) |
| A6.7 | **pass** | No write calls in `python/aeroforge/airfoil`. A subprocess that builds 6, 6A, 4-digit-modified, 16-series and reflexed sections in an empty directory leaves it empty, and `git status` is unchanged. After the full gate, `git status --porcelain` is unchanged (B.9). |

### B.7 Licence and data hygiene (A.7)

| ID | Result | Evidence |
|---|---|---|
| A7.1 | **pass** | The 9 PR commits (`origin/main..origin/feat/airfoil-families`) touch 40 paths. No path has a pdf, zip, f90, f, for, dat, exe, so, dylib, dll, image or archive extension, and no blob is binary (`git diff-tree --numstat`, every commit). `git log --all` has no such path and no UIUC file. Nothing was added and later deleted, because the paths touched equal the 40 files changed. |
| A7.2 | **pass** | 88 866 inserted lines. `naca456_oracle.json` is 78 364 of them (88 %): program output with a `provenance` block (archive URL and SHA-256, build script, compiler, run command), and no Fortran source (0 hits for subroutine, implicit none, program, contains). The six other airfoil fixtures each carry a source key, NTRS id and PDF SHA-256, or `generated_by`. The two TM X-3069 text fixtures carry the same in a header line. |
| A7.3 | **pass (licence), VD-10 (wording)** | `_naca6_data.py` documents that its 201-point ψ/ε arrays were machine-extracted from naca456 `epspsi.f90` (PDAS states public domain; NASA data). The licence is fine. D-031, however, says naca456 is "used only as an independent test oracle", and the PR report §3 calls it "an independent implementation". naca456 is also the carrier of the data the code uses, so the §3 agreement shows a shared algorithm *and* shared data. |

### B.8 Docs vs evidence (A.8)

Reproduced as stated:

* The switch at 0.874411 and the 5.908×10⁻⁴ step.
* The ln and a = 1 errata (the printed-form misses of 6.48×10⁻³ and 0.0691).
* R537 vs TM-4741 k₂/k₁.
* The a = 1.0 table equals the rounded formula, including 5.515.
* The 4-digit-modified conditions.
* All 36 + 63 pinned stations, checked at the 19 stations of the 5 re-read tables.
* 64-010 k = 0.475177.
* PARSEC per-surface only.

No unsupported accuracy claim was found. The naca456 numbers (≤ 7.2×10⁻⁷ thickness,
≤ 5.2×10⁻⁹ mean lines) were not re-run. They rest on the PR's recorded oracle output and on its
`oracle`-marked rebuild test, and the verifier's own oracle agrees with the code to ≤ 1.07×10⁻⁶.

Inaccuracies and omissions:

* VD-07: the `mean_line_6a_modified` docstring.
* VD-10: the D-031 and report §3 wording.
* The module doc §8 does not list VD-01, VD-02 or VD-09.

### B.9 Source observations (not code defects)

| ID | Observation |
|---|---|
| S-1 (A10.1) | Against R903 Fig. 3 (6A mean line, c_li = 1), the code misses the ½-unit tolerance at 5 y and 8 slope stations. Every miss is below 1 unit: max 1.0×10⁻⁵ (y) and 1.25×10⁻⁵ (slope). Cause, tested: Fig. 3 equals round(0.97948 × the *printed* R824 a = 0.8 table) more often than it equals the rounded exact line. It does so at 4 of the 5 y misses and 22 of 23 curved y stations; counts (4, 0, 22, 18, 23) are in `DOUBLE_ROUNDING_COUNTS`. |
| S-2 (A10.2) | The a-series constants pass: a = 0.4 gives 3.4592° and −0.12143; a = 0.5 gives 3.0396° and −0.13889; a = 1 gives 0 and −0.25. The 6A line gives c_l 1.00039, α_i 1.3170° and c_m −0.20811, against R903's printed 1.40° and \|0.219\| (fail). R903's own Fig. 3 slopes integrate to the code's values within 0.002° and 0.001, so the printed constants disagree with the printed table. |
| S-3 (A10.3) | Reflexed lines with R537's printed k₁: c_m,c/4 = −0.00134, +0.00112, +0.00007, +0.00011 for 221, 231, 241, 251 (pass, 2×10⁻³). c_l,i = 0.30499, 0.30189, 0.30058, 0.30143: 3 of 4 miss 0.3 ± 1×10⁻³. Calibration: R537 Table I's simple lines 230/240/250 give 0.3 within 1×10⁻⁴ with the same integrator, but 210 gives 0.30840 and 220 gives 0.30188. So R537's k₁ for forward-camber lines are approximate. The code uses the printed k₁ verbatim, which is correct for reproducing the published geometry. |
| S-4 (A10.4) | 6A TE: the code is closed; R903 is open, 0.021 % c with straight sides from 80 %. This is documented, with a warning that cites TM-4741 p. 11. |

### B.10 Defects

Severities follow A.9 as fixed before testing.

| ID | Severity | Defect | Reproducer (strict xfail) |
|---|---|---|---|
| VD-01 | **Major** | Cambered 16-series: the a = 1 slope is −∞ at x = 1 and the TE is open, so normal combination puts the TE points at (1 ± y_t(1), 0). That is 1.2×10⁻³ c along the chord for t = 0.12, and the lower-surface x reverses, against design §2.5. This affects every cambered 16-series section (1331 of 2000 fuzz cases). There is no warning. The TM X-3284 listing behaves the same way (label 330, Z1 = −1e10), so this is faithful to the source but unusable for panel solvers. | `test_A5_1_A5_2_cambered_sixteen_series_te_is_well_formed` |
| VD-02 | **Major** | `naca6_section` with mean lines of opposite-sign c_li, e.g. [(0.5, 0.4), (1.0, −0.1)], sums +∞ and −∞ end slopes. The result is NaN LE coordinates, and NaN TE coordinates for two a = 1 lines, with only a NumPy RuntimeWarning. The input is schema-valid: 60 of 300 random naca6 documents. The correct limit is ±∞ with the sign of Σ c_li/(a+1). | `test_A5_8_multiple_mean_lines_of_opposite_sign_are_finite`, `test_A6_2_*[naca6…]` |
| VD-03 | **Major** | Non-finite numbers are accepted: the schemas take NaN or ±Infinity (284/342 and 169/177 substitutions), and `naca6_section` and `naca6a_section` take NaN or inf c_li and return NaN/inf coordinates. Every other generator parameter is range-checked. | `test_A6_5_nonfinite_numbers_rejected`, `test_A5_8_non_finite_design_lift_rejected` |
| VD-09 | **Major** | 4-digit-modified with an explicit `d1`, which the schema allows with any x_max in (0, 1), silently returns negative half-thickness. Minimum y_t at t = 0.12, I = 6: −0.0162 at (x_max 0.65, d1 0.2), −0.0217 at (0.7, 0.465), −0.0415 at (0.75, 0.7) and −0.0795 at (0.8, 1.0). | `test_A6_2_four_digit_modified_explicit_d1_never_negative` |
| VD-04 | Minor | Reflexed 5-digit TT is not range-checked by the code or the schema: "92199" generates t/c = 0.99 and "02100" generates t/c = 0, with no error. The geometry is finite. | `test_A5_8_reflexed_thickness_range_checked`, `test_A6_2_reflexed_thickness_outside_family_range_rejected` |
| VD-08 | Minor | The schema does not match the generators, and the code rejects the extra values loudly (`ValueError`). The schema allows `le_index` in (8, 9), `x_max` not in the d₁ table without `d1` (149 of 300 random draws), and B-spline `degree ≥ len(control)` (173 of 300). Also, `a0`/`d1` cannot be passed to `naca4_modified_section`. | `test_A6_2_schema_valid_params_that_the_code_rejects` (6 cases) |
| VD-07 | Minor | The `mean_line_6a_modified` docstring says that a point-by-point application of the listing would return to the curve aft of 0.95, and justifies "to the TE" from TM-4741 and R903. The listing itself latches (`IF6XA`, A3150–A3170), so it also keeps the line to the TE. The behaviour is right; the stated reason is incomplete. | report only |
| VD-10 | Minor | D-031 ("used only as an independent test oracle") and PR report §3 ("independent implementation") overstate independence. The ψ/ε arrays were extracted from naca456 `epspsi.f90`, and only the 63/63A arrays are checked against a primary NASA listing. | report only |
| VD-05 | Note | The 6A step of 5.908×10⁻⁴·c_li is forced by the published constants and is in the listing. It is documented in module doc §8.4, but not in the section's `warnings`. | `test_A2_5_*` (pass) |
| VD-06 | Note | Extreme parameters give non-monotone surfaces with no warning: 36 of 2000 reflexed fuzz cases (e.g. 82137), and 65A t 0.39 c_li 1.5 overshoots x = 1 by 1.66×10⁻⁴. There is no self-intersection. TM-4741 p. 9 acknowledges such profiles, and design §2.5 geometry checks do not exist yet. | `test_A5_3_*` (pass, pinned) |

No Critical defects. No licence violation.

### B.11 Status and merge recommendation

**Status recommendation.**

* **T22-01 (NACA 6/6A): verified, with VD-02, VD-03 and VD-05 open.** The thickness forms, the
  a-series and 6A mean lines, the errata and the switch rule are independently confirmed. The
  pinned table exceedances are confirmed to come from the method and data.
* **T22-03 (families): verified, with VD-01, VD-04, VD-06 and VD-09 open.** The 4-digit-modified,
  reflexed, CST, PARSEC and B-spline generators are confirmed.
* **T22-02 (contracts, drafts): accepted as drafts, with VD-03 and VD-08 assigned to T22-11.**
  The pydantic model must reject non-finite numbers and encode the generator constraints.

**Merge recommendation for #35: merge after fixing VD-01, VD-02, VD-03 and VD-09.** Each fix is
local input validation or limit handling:

* VD-01: handle the infinite TE slope, or warn and restrict.
* VD-02: sum the end-point slope limits by sign.
* VD-03: `math.isfinite` checks in the generators, and `allow_nan=False` / a finite-number rule at
  the contract boundary.
* VD-09: reject or warn when y_t < 0.

The core geometry needs no change. The Minor items can be follow-up issues. When a defect is
fixed, its strict xfail in `tests/verify_airfoil_families_*.py` turns into an XPASS failure, and
the marker must then be removed in the same change. Merging as-is is acceptable only if the owner
accepts the four Majors as known limitations and adds them to module doc §8.

### B.12 Gate

`bash scripts/check.sh` (full) at commit `1c1b541` plus this report: **all checks passed** (exit 0).

* Steps: cargo fmt, clippy, test, uv sync, ruff, pytest, cargo deny, licences, notices and
  pip-audit.
* pytest: 462 passed, 1 skipped, 22 xfailed. The skip is the PR's live naca456 test, skipped
  because the binary is not built; the verifier did not build naca456.
* SciPy emits one `IntegrationWarning` ("roundoff error is detected"). It comes from the Glauert
  integrals of log-singular slopes at `QUAD` `epsabs` 1×10⁻¹⁴. Those integrals are cross-checked
  in two ways:
  * the a-series constants (S-2) agree with R824;
  * the integrator calibration on R537's simple lines 230/240/250 gives 0.3 within 1×10⁻⁴.
* `git status --porcelain` was identical before and after the gate (A6.7).

---

# Round-2 re-check (fix round d565100, 86dd43b, f525fdf against b95fe2a)

Verifier branch `verify/airfoil-families-r2`, created from `origin/feat/airfoil-families` at
`f525fdf`. Scope: the implementer's fixes for VD-01 to VD-10 (report `airfoil-families.md` §12,
module doc §2.1, §3.1 and §8, the D-031 amendment). The implementation is not changed. New tests
are in `tests/verify_airfoil_families_r2_*.py`; defects are strict xfails that name the defect ID.
The severity scale is A.9, unchanged.

Part C.A was written and committed **before** any round-2 check was run: before any test, script,
source download or comparison. Only the diff, the docs and the test sources were read. C.B records
what was measured; every number in it is copied from test or script output.

## C.A Expectations and tolerances (pre-registered)

### C.A.1 VD-01, the 16-series trailing-edge convention

| ID | Check | Expectation (before running) | Pass if |
|---|---|---|---|
| R1.1 | Source claims, read on the page images / source text: TM-4741 p. 9 gives the normal combination and no end rule; the TM X-3284 listing at label 330 sets the a = 1 TE slope to Z1 = −10¹⁰ (thickness along the chord) and evaluates the slope at max(x, 0.005) near the LE; naca456 `MeanLine6` sets the slope to 0 when 1 − x < 10⁻⁷ | all three hold | each claim matches the source text exactly; any mismatch is a doc defect (Minor) |
| R1.2 | Source conventions implemented by the verifier (not the code): (i) TM X-3284, normal combination with slope −10¹⁰·sign at x = 1; (ii) naca456, slope 0 for 1 − x < 10⁻⁷; (iii) the code's blend. For 16-212 and the extremes (t 0.39, c_li ±1.5), at 20–1000 cosine intervals: x-monotonicity beyond x = 0.05, TE points, gap, TE included angle (last panel), largest point shift from the exact normal combination | (i) and (ii) are both non-monotone on the lower surface at standard spacing for c_li > 0, because the exact normal already folds the last panels; (iii) is monotone | recommendation rule, fixed now: a source convention is preferred if it is monotone at 20–1000 intervals for \|c_li\| ≤ 1.5; otherwise the own convention is justified if it is labelled as such, changes nothing ahead of 1 − L, and its shift is ≤ that needed by any monotone alternative the verifier can construct from the sources (e.g. naca456's rule applied over the last panel only) |
| R1.3 | Bit-identity ahead of 1 − L | equal | `array_equal` with `combine_normal`, 200 random (t, c_li, n) and explicit station arrays |
| R1.4 | "Max displacement 2.4×10⁻⁴ c on 16-212" | station-dependent: it can only be a value at some station set. Over x ∈ [1 − L, 1) the sup is about y_t(1)·\|δ(1 − 10⁻¹⁶)\| ≈ 6×10⁻⁴ c; at x = 1 itself the exact normal (slope −∞) gives (1 + y_t, 0) against (1, y_t), a shift of √2·y_t(1) = 1.7×10⁻³ c | the stated value is reproduced at some stated station set; if the doc does not say which, Minor (doc) |
| R1.5 | "L is the minimum value that keeps x monotone" | only the smallest of the ladder y_t(1)·1.1^k. The true infimum L* (bisection, same derivative test, denser grid) lies in [L/1.1, L] when k ≥ 1, and can be below y_t(1) when k = 0 | the doc's wording ("the smallest y_t(1)·1.1^k") is accurate; any stronger wording is Minor (doc) |
| R1.6 | Monotonicity of the code's surfaces, checked by direct x differences on a station set with 10⁵ log-spaced stations down to 1 − x = 10⁻¹⁵ plus 1000 cosine intervals | strictly increasing beyond x = 0.05 | strict, for t ∈ {0.02, 0.12, 0.39}, c_li ∈ {±0.1, ±0.5, ±1.5} |
| R1.7 | Continuity at x = 1 − L | C0 by construction. **Not C1**: w = min(1, (1 − x)/L) has a slope jump −1/L, so the surface tangent turns by roughly \|δ(1 − L)\|·y_t/L at 1 − L (a corner of order 0.1–1° for 16-212) | C0 to 1×10⁻¹⁵ c. The C1 jump is measured (one-sided analytic derivatives); undisclosed in the docs → Minor (doc); a kink ≥ 1° inside \|c_li\| ≤ 1.5 → Minor (geometry) |
| R1.8 | TE closure and angle | TE points (1, ±y_t(1)) to 1×10⁻¹⁵, gap 2y_t(1) vertical, as for the uncambered section; included TE angle of the last panel within 10 % of the uncambered section at the same spacing | as stated; reported |

### C.A.2 VD-02, combined mean-line end limits

Independent reference: the near-end coefficient C of each line follows from the loading (the load
L₀ = 2c_li/(1 + a) at ξ = 0 gives C = L₀/4π; a = 1 also has c_li at ξ = 1). F is the finite part,
obtained as s(x) + C ln x at x = 10⁻³⁰⁰ from the slope formula that round 1 confirmed against the
loading quadrature to 3×10⁻¹⁶ (A2.1), and checked once in 50-digit arithmetic (mpmath, outside the
locked environment).

| ID | Check | Pass if |
|---|---|---|
| R2.1 | end ordinates y(0), y(1) for 30 random combinations (1–4 lines, mixed signs) | \|y\| ≤ 1×10⁻¹⁵·Σ\|c_li\| |
| R2.2 | ΣC ≠ 0: end slope = ±∞ with the sign of ΣC (x = 0) and −sign(ΣC₁) (x = 1) | exact |
| R2.3 | exact cancellation (ΣC = 0 in exact arithmetic, e.g. (0, 1) + (1, −2); (0.5, 0.3) + (0, −0.2); two a = 1 lines ±c) | returned slope = ΣF within 1×10⁻⁹·Σ\|C\| |
| R2.4 | near-cancellation, relative residual r = 10⁻¹⁵, 10⁻¹³, 10⁻¹¹, 10⁻⁹ | mathematically the limit is ±∞ for every r ≠ 0. Expectation: the code returns the finite ΣF for r ≤ 10⁻¹² and ±∞ above. Acceptable (Note) if the returned finite value equals the slope at the smallest positive double (5×10⁻³²⁴) within 1×10⁻⁹·Σ\|C\|, so the end value is consistent with every representable neighbour; otherwise Minor |
| R2.5 | coordinates of `naca6_section` for the R2.3/R2.4 combinations | finite; LE point (0, 0) exactly |

### C.A.3 VD-03, non-finite entry routes

| ID | Route | Expectation |
|---|---|---|
| R3.1 | `np.float64('nan')`, `np.float32('inf')`, `Decimal('NaN')`, `Decimal('Infinity')`, `Decimal('sNaN')`, strings `"nan"`, `"inf"`, `"-Infinity"` at every numeric generator parameter (naca6, naca6a, naca16, 4-digit-modified incl. a0/d1, reflexed via k1, CST, PARSEC, B-spline, stations) | `ValueError` each time |
| R3.2 | finite values whose conversion overflows: Python int 10⁴⁰⁰ | expected `OverflowError` from `np.asarray(…, dtype=float)` in `require_finite`; an exception type other than `ValueError` fails A5.9's rule → Minor |
| R3.3 | finite values that overflow inside the code: c_li 10³⁰⁸ (two summed naca6 lines; naca6a; naca16), CST weights 10³⁰⁸, PARSEC x_crest 5×10⁻³²⁴ / 1 − 2⁻⁵³, z_crest 10³⁰⁸, 4-digit-modified a0 or d1 10³⁰⁰, x_max 10⁻³⁰⁰ with d1 | at least one schema-valid route returns non-finite coordinates silently or raises a non-`ValueError`. Severity fixed now: **Major** if it is reachable with plausible magnitudes (\|c_li\| ≤ 10, \|weights\| ≤ 10, x_crest ∈ [10⁻⁶, 1 − 10⁻⁶], a0, d1 ≤ 10); **Minor** otherwise |
| R3.4 | NaN, +Infinity, −Infinity substituted into every number of both fixtures at every depth, plus a depth-20 nested free-form object and arrays of arrays (`coordinates.data`) | 0 accepted |
| R3.5 | the guard does not reject valid JSON: −0.0, 5×10⁻³²⁴, ±1.7976931348623157×10³⁰⁸, booleans, null, strings, integers up to 2¹⁰²³ | all accepted. Note expected: an integer literal above the largest double (e.g. 10³⁰⁹ digits) is rejected; it has no finite double value, so this is correct |
| R3.6 | `allow_nan=False` on every serialisation path | no production writer of these contracts exists on this branch (to be confirmed by search); the test helper `canonical_hash` refuses NaN |

### C.A.4 VD-09, positivity check

Exact oracle: the code's float coefficients are converted exactly to `fractions.Fraction`, and
Sturm sequences count the real roots in the open interval in exact rational arithmetic.

| ID | Check | Pass if |
|---|---|---|
| R4.1 | the 50 tabulated forms (I = 0–9, m = 0.2–0.6) at t = 0.12 | all accepted (no false reject) |
| R4.2 | 2000 random (m ∈ (0.05, 0.95), d₁ ∈ (0.02, 3), a₀ ∈ [0, 1]) | code decision = Sturm decision, except within the near-double-root band of R4.3 |
| R4.3 | near-double-root cases: for 20 (m, a₀) the d₁* at which min y = 0 tangentially (bisection), perturbed by relative ±10⁻¹⁵ … ±10⁻⁶ | expectation: `np.roots` returns a complex pair for two real roots closer than ~10⁻⁸, which the 10⁻¹² imaginary filter drops, so some false accepts occur. Acceptable (Note) if every false accept has an exact minimum ≥ −1×10⁻¹² (t/c = 0.2 basis); **Major** (VD-09 not fixed) if any accepted form has min y < −1×10⁻¹² |
| R4.4 | the "no curvature reversal" argument | the tabulated I = 9 forms at m = 0.5 and 0.6 have y″ > 0 somewhere in (0, 1) (exact sign test). Also tested: an aft-only rule (y″ ≤ 0 on (m, 1), the part d₁ controls). If the aft-only rule accepts all 50 tabulated forms, it is reported as a source-closer option (Note), not a defect |

### C.A.5 VD-04, VD-08, VD-05, VD-06

| ID | Check | Pass if |
|---|---|---|
| R5.1 | reflexed designations, exhaustive over all 10 000 strings `LP1TT` | schema-valid ⇔ code generates finite geometry, 10 000 / 10 000 |
| R5.2 | property-based, 3000 draws per family, half inside and half outside the round-2 schema domain, plus boundary points (x_max table values ±1 ulp, le_index 8, 8 + 1 ulp, 9 − 1 ulp, 9, degree = len(control) ± 1) | schema-valid ⇒ code ok, except the documented VD-09 crossings and the R3.3 magnitudes. Expected disagreements to measure: naca16 with large \|c_li\| (no blend length below 0.5 → `ValueError`); PARSEC x_crest near 0 or 1. Each other "schema-valid, code rejects" is Minor (VD-08 class); "code ok, schema rejects" is reported (the schema may be stricter) |
| R5.3 | 6A step: own switch point and own a = 0.8 line (round-1 oracle module) | step = +5.908×10⁻⁴·c_li to 5×10⁻⁸; the warning appears for every c_li ≠ 0 with value step·c_li (sign included) and never for c_li = 0 |
| R5.4 | VD-06 warning | present ⇔ the verifier's own `monotone_beyond_nose` fails, over the round-1 fuzz sets |

### C.A.6 Changed verifier tests

| ID | Check | Pass if |
|---|---|---|
| R6.1 | `git diff b95fe2a f525fdf -- tests/`: every removed assertion or tolerance | only xfail markers were removed, and only recorded values that the fixes changed were re-pinned; no tolerance loosened |
| R6.2 | the rewritten mismatch and random-draw tests | not vacuous: each still fails for a schema or code regression. Checked by mutation: relax the schema back to b95fe2a's domains, and remove the code's checks, in a temporary copy; the tests must fail |
| R6.3 | the I = 0 a₀ snap | legitimate if naca456's a₀ is exactly 0 for I = 0 by its source formula, and if the snap cannot hide a disagreement: the comparison with the unsnapped a₀ clamped to the domain (\|a₀\|) still passes the same TOL_ORACLE |

### C.A.7 VD-10, independent ψ/ε data

Expectation: the TM X-3069 / TM X-3284 listings or another NTRS report print ψ/ε for at least one
64- or 65-series form. If one is found, transcribe ≥ 20 (φ, ψ, ε) entries from the page images
(PDF kept outside the repo, SHA-256 recorded, untrusted data) and compare with `_naca6_data`.
Pass if every entry agrees within one unit of the printed last digit. If no printed source is
found, say so; that is not a defect.

### C.A.8 Merge rule (fixed now)

Merge #35 if no Major is open. Minors become follow-up issues. If a Major is open, merge only after
it is fixed or the owner accepts it as a recorded limitation.

## C.B Results

Environment: Python 3.13.18, NumPy 2.5.5, SciPy 1.18.1, jsonschema 4.26.0, macOS arm64. The
worktree `.venv` was built fresh with `uv sync --locked --all-extras --all-groups`; uv picked a
CPython that lives in another worktree's cache (`.worktrees/desktop/desktop/.cache/python/…`).
Verifier test files: `tests/verify_airfoil_families_r2_te16.py` (44 passed, 3 strict xfail),
`…_r2_limits.py` (29 passed, 2 strict xfail) and `…_r2_contracts.py` (44 passed, 1 strict
xfail). Sources were downloaded again from NTRS and PDAS into a scratch directory outside the
repository. The SHA-256 of TM-4741, TM X-3284, TM X-3069 and naca456.zip each equal SOURCES.md.
Nothing downloaded is committed.

### Deviations from the pre-registered plan

* **Verifier bug found and fixed before recording.** The first exact curvature test (R4.4) said no
  tabulated form reverses curvature, which contradicted a dense float evaluation. The cause was
  in the verifier's Sturm helper: a polynomial with a multiple root at an interval endpoint
  (here s²(…) at s = 0) makes every Sturm member vanish there. The helper now divides out the
  gcd (square-free sequence) and has a self-test (`test_R4_oracle_self_check`). The positivity
  polynomials of R4.1–R4.3 never vanish at s = 0 for a₀ > 0. All R4 results below come from the
  corrected helper.
* **R1.5 grid floor.** The pre-registered bisection used a grid down to 1 − x ≈ 10⁻¹⁶, below the
  code's own floor of 10⁻¹³ (its docstring states that floor). On that deeper grid the code's L
  fails the analytic test for some cases, so the infimum was re-measured on the code's floor, and
  the deeper result is reported separately (Note N-2).
* **R5.2 boundary.** x_max one ulp off a table value is rejected by the schema and accepted by
  the code (`round(m, 10)`). This is the permitted direction (the schema is the stricter side).
* **VD-02 references.** The 60-digit finite parts were computed with mpmath via
  `uv run --no-project --with mpmath`, outside the locked environment. The values are pinned in
  `…_r2_limits.py::MP_FINITE`.

### C.B.1 VD-01, the 16-series trailing edge

**R1.1 source claims: all hold.**
* TM-4741 printed p. 9 (PDF p. 12) gives the normal combination and no end rule. It adds that
  such profiles can be "geometrically discontinuous and aerodynamically useless".
* TM X-3284, printed p. 20 (PDF p. 22):
  * A2550 branches to label 330 when |1 − A| < E and |1 − X| < E;
  * label 330 sets `Z1 = -10.**10` and `Z2 = -10.**10` (A3010–A3020);
  * A3130 sets X = 0.005 when X < 0.005 before `TANTH` is computed.
* naca456 `nacax.f90` `MeanLine6` sets `ym = ymp = 0` when `xx < EPS` or `omx < EPS`, with
  EPS = 1E-7.

**R1.2 conventions.** The verifier implemented each rule itself. Monotone beyond x = 0.05, at 20 /
60 / 100 / 200 / 400 / 1000 cosine intervals:

| Section | exact normal | TM X-3284 | naca456 | code (blend) |
|---|---|---|---|---|
| 16-212 | T F F F F F | T F F F F F | T T T F F F | all T |
| t 0.39, c_li 1.5 | T F F F F F | T F F F F F | T F F F F F | all T |

Neither source rule keeps x monotone at ordinary spacing. TM X-3284 lays the TE thickness along
the chord, (1 ± y_t(1), 0). naca456 lays it across the chord, (1, ±y_t(1)), the same TE points as
the code, but leaves the fold at the stations just ahead of x = 1. Under the pre-registered rule
an own convention is therefore justified. It is labelled as AeroForge's own, and it changes
nothing ahead of 1 − L (R1.3).

**Recommendation:** keep the blend, but make it C1 (VD-11). With the smoothstep weight
w = 3s² − 2s³ (s = (1 − x)/L), the same ladder gives monotone surfaces with L = 0.0012 (16-212),
0.0016 (t 0.12, c_li 1.5) and 0.00836 c (t 0.39, c_li 1.5), against 0.0076 c now. The shift at
1000 intervals is the same to 3 digits (2.43×10⁻⁴ c on 16-212), and there is no corner
(`test_R1_2_smoothstep_alternative_…`).

| ID | Result | Measured |
|---|---|---|
| R1.3 bit-identity | **pass** | `array_equal` for 200 random (t, c_li, stations), cosine and explicit |
| R1.4 displacement | **fail: VD-12 (doc)** | 16-212: 2.4245×10⁻⁴ c at 1000 cosine intervals, x = 1 excluded (the implementer's figure). The sup over x < 1 is 6.275×10⁻⁴; at x = 1 it is √2·y_t(1) = 1.697×10⁻³. For t 0.39, c_li 1.5: 3.266×10⁻³ at 200 intervals (the doc's "3.3×10⁻³"), 3.724×10⁻³ at 1000, sup over x < 1 4.864×10⁻³, and 5.515×10⁻³ at x = 1 |
| R1.5 L | **pass (wording accurate)** | L lies on the ladder y_t(1)·1.1^k and is the smallest ladder value passing the code's own test. The true infimum on the same grid: L*/L = 0.226 (c_li 0.1), 0.432 (0.2), 0.856 (0.5), 0.969 (1.5), 0.943 (t 0.39, c_li 1.5). Because the ladder starts at y_t(1), small-c_li blends are up to 4.4 times longer than needed (Note N-6). L ≤ 0.0076 c holds for \|c_li\| ≤ 1.5 only; at t 0.39 it is 0.0122 c for c_li 2 and 0.0511 c for c_li 5 (see VD-15) |
| R1.6 dense monotonicity | **pass with Note N-1** | 1000 cosine intervals plus 10⁵ log-spaced stations down to 1 − x = 10⁻¹⁵: x never decreases, and it strictly increases wherever the station gap is ≥ 10⁻¹². At gaps of 1–2 ulp near x = 1, consecutive upper-surface x are **equal** (x_u′ ≈ 0.5 there, so the step is below half an ulp). Pre-registered as strict, so this is recorded, not waived. It has no practical effect |
| R1.7 continuity | C0 **pass**; C1 **fail: VD-11** | C0 at 1 − L to ≤ 1×10⁻¹⁵. The tangent jumps at 1 − L by 2.192° / 1.835° (16-212 upper / lower), 10.98° / 4.70° (t 0.12, c_li 1.5), 12.86° / 27.73° (t 0.30, c_li −1.5) and 0.41° / 0.33° (t 0.02, c_li 0.2). The analytic one-sided derivatives agree with finite differences of the code's output (h = 10⁻⁷: 2.1925 / 1.8348) |
| R1.8 TE | closure **pass**; angle **fail: VD-11** | TE points (1, ±y_t(1)) to 1×10⁻¹⁵, gap 2y_t(1) vertical. The last-panel included angle at 20 / 100 / 200 / 1000 intervals is 30.91 / 31.17 / 31.18 / 31.18° (16-012), 30.87 / 32.74 / 33.32 / 34.85° (16-212) and 30.63 / 39.54 / 41.97 / 47.20° (16-512). That is +11.8 % (16-212) and +51 % (16-512) at 1000 intervals, against the 10 % expected |

### C.B.2 VD-02, combined mean-line end limits

| ID | Result | Measured |
|---|---|---|
| R2.1 end ordinates | **pass** | max \|y(0)\|, \|y(1)\| = 1.14×10⁻¹⁷·Σ\|c_li\| over 30 random combinations; no NaN slope |
| R2.2 infinite limits | **pass** | the sign matches the loading coefficient at both ends in every case (e.g. (0.5, 0.4) + (1, −0.1): +∞ at both ends) |
| R2.3 exact cancellation | **pass** | the returned finite slope equals the 60-digit F within 1.1×10⁻¹⁶·Σ\|C\|. Examples: (0, 1) + (1, −2) at x = 0 gives −0.07957747154594767; (1, 0.4) + (1, −0.4) gives 0 at both ends |
| R2.4 near-cancellation | **pass (Note N-3)** | (0, 1) + (1, −2(1 + r)). For r ≤ 2×10⁻¹² the code returns the finite part, and the slope at x = 5×10⁻³²⁴ differs from it by ≤ 2.4×10⁻¹⁰ (7.4×10⁻¹⁰ relative). For r ≥ 10⁻¹¹ it returns −∞, which is the mathematical limit. Binary inputs such as (0.5, 0.3) + (0, −0.2) are near-cancelling cases (residual −2.9×10⁻¹⁸) and are treated as cancelled, which matches the user's decimal intent |
| R2.5 sections | **pass**, except the over-strict "LE exactly (0, 0)" | coordinates finite and x_LE = 0 exactly; y_LE = 1.9×10⁻¹⁸ for some a < 1 combinations (pre-existing closed-form rounding; the doc states ~10⁻¹⁷; Note N-4) |

### C.B.3 VD-03, non-finite entry routes

| ID | Result | Measured |
|---|---|---|
| R3.1 | **pass, except Decimal('sNaN')** | `np.float64('nan')`, `np.float32('inf')`, `Decimal('NaN')`, `Decimal('Infinity')`, `"nan"`, `"inf"` and `"-Infinity"` raise `ValueError` at all 17 routes (naca6 t/c_li/a, naca6a, naca16 t/c_li, 4-digit-modified t/I/x_max/a0/d1, reflexed k1, CST weights/te/n1, PARSEC, B-spline). `Decimal('sNaN')` as a0 or d1 raises `TypeError` ("Cannot hash a signaling NaN value"), because `four_digit_modified` is `lru_cache`d and hashes its arguments before `require_finite` (VD-13) |
| R3.2 | **as expected: VD-13** | int 10⁴⁰⁰ raises `OverflowError` at every route |
| R3.3 | **VD-14 (Minor: implausible magnitudes)** | Schema-valid, finite input with inf/NaN coordinates and no error: PARSEC z_crest ≥ 10³⁰⁵, curvature_crest, slope_te or z_te ≥ 10³⁰⁷, le_radius 10³⁰⁸. 4-digit-modified with x_max 10⁻³⁰⁰ and d1 raises `ZeroDivisionError` (VD-13). Finite: naca6 two lines with c_li 10³⁰⁸ (\|y\| 1.5×10³⁰⁷), CST weights 10³⁰⁸, B-spline control 1.7×10³⁰⁸, 4-digit-modified a0/d1 10³⁰⁰. Nothing at plausible magnitudes fails. Note N-9: PARSEC x_crest = 10⁻⁶ gives finite but absurd \|y\| = 3×10¹⁸ (ill-conditioning), with no warning |
| R3.4 | **pass** | 0 of 342 (project) and 0 of 177 (polar) NaN/±Infinity substitutions accepted, at nesting depths up to 7. Also rejected: a depth-20 nested free-form value, a non-finite entry inside `coordinates.data` (arrays of arrays), and the valid RFC 8259 literal `1e400`, which Python reads as inf |
| R3.5 | **pass** | Accepted: −0.0, 5×10⁻³²⁴, ±1.7976931348623157×10³⁰⁸, booleans, null, "NaN" as a string, ±2¹⁰²³, [] and {}. In jsonschema, NaN is rejected only by the `not` clause (the bounds alone accept it), +∞ by `maximum` and −∞ by `minimum`. A validator that rejects NaN on its bounds would reject it there instead, so the guard holds under both comparison semantics. The same guard is on all three roots. Note N-8: an integer literal above the largest double (10³⁰⁹) is rejected; it has no finite double value |
| R3.6 | **pass** | No `json.dump(s)` exists in `python/aeroforge`: the branch has no production writer of these contracts. The implementer's `canonical_hash` test helper uses `allow_nan=False`. The T22-11 writer must do the same (the contract doc says so) |

### C.B.4 VD-09, positivity check (exact Sturm oracle)

| ID | Result | Measured |
|---|---|---|
| R4.1 | **pass** | all 50 tabulated forms (I = 0–9, m = 0.2–0.6) accepted; the exact oracle finds no zero crossing |
| R4.2 | **pass** | 2000 random (m, d₁, a₀): the code's decision equals the exact decision in all 2000 (326 rejected) |
| R4.3 | **pass** | 9 near-double-root boundaries (bisected to 4×10⁻¹⁶ relative), each perturbed by 0 and ±10⁻¹⁵ … ±10⁻⁶: **0 false accepts**. 1 false reject: (m 0.71328, d₁ 0.61725, a₀ 0.56573), exact interior minimum +2.25×10⁻¹⁷ (t/c = 0.2 basis); `np.roots` returns a pair whose \|Im\| ≤ 10⁻¹² and the code counts it as real. Rejecting a form that touches zero to 10⁻¹⁷ is harmless (Note N-5) |
| R4.4 | **the implementer's argument holds** | Only the tabulated I = 9 forms at m = 0.5 and 0.6 reverse curvature, and only on the front part: max y″ = +0.0373 at x = 0.279 and +0.0473 at x = 0.375 (2×10⁶-point grid; sign confirmed exactly). No aft part reverses, so an aft-only "no reversal" rule would accept all 50 tabulated forms. That is a possible extra *warning* for explicit d₁ (Note N-7a), not a defect |

### C.B.5 VD-04, VD-08, VD-05, VD-06

| ID | Result | Measured |
|---|---|---|
| R5.1 reflexed, exhaustive | **pass** | 10 000 / 10 000: schema-valid ⇔ finite geometry; 1560 valid |
| R5.2 property-based | **pass, except VD-15** | Seed 20261213, 3000 draws per family, half inside the schema domain and half far outside it. Every schema-valid rejection is either a documented VD-09 crossing (201 naca4_modified, all "crosses zero" with explicit d1) or naca16 with \|c_li\| > 16 (851, "no monotone TE blend", VD-15). 0 schema-valid draws gave non-finite output or a non-`ValueError` exception. Code-accepts / schema-rejects (allowed; the schema is stricter): 20 naca4_modified (le_index outside the domain with an explicit a0, which the code ignores; or d1 ≤ 0) and 59 B-spline (degree 8–9 > schema maximum 7). Boundary points: le_index 8 ✓, 8⁺ ✗, 9⁻ ✗, 9 ✓; degree = len(control) − 1 ✓, = len ✗; 23101 / 23139 ✓, 23140 ✗ |
| R5.3 6A step | **pass** | From the round-1 loading-quadrature oracle: switch 0.8744109682456314 (code …308) and step +5.908377×10⁻⁴·c_li (code +5.908377×10⁻⁴, difference 10⁻¹⁷). The warning appears for c_li ≠ 0 with value 5.908×10⁻⁴·c_li, sign included, and is absent for c_li = 0 |
| R5.4 VD-06 warning | **pass** | warning ⇔ non-monotone beyond x = 0.05 in all 2029 fuzzed reflexed, 6, 6A and 16-series sections (133 flagged) |

### C.B.6 Changed verifier tests

* **R6.1, pass.** `git diff b95fe2a f525fdf -- tests/` touches 5 files and no fixture. Every
  removed line was either an xfail marker or one of these:
  * the mismatch test's `classify == "ok"`, replaced by a schema-code agreement assertion;
  * the VD-09 measured minima, now parsed from the error and pinned to the same 4 values;
  * `y.min() >= 0`, replaced by `pytest.raises` plus 400 random forms, which is stronger;
  * `validate(...)` in the random test, replaced by `is_valid` plus "schema-invalid ⇒ code
    rejects";
  * the 16-series TE positions, re-pinned to the new geometry, with monotonicity and
    bit-identity added;
  * the reflexed `warnings == ()`, now asserting the warning;
  * re-pinned counts that the fixes changed (fuzz naca6 and naca16, non-finite substitutions).

  Every tolerance (atol, rtol, ≤ bounds) is unchanged.
* **R6.2, pass: not vacuous.** Mutation tests run in-process with monkeypatch and change no
  files. The rewritten tests fail when:
  * the schema is relaxed back to the b95fe2a domains: mismatch rows 0–5 fail, and the random
    test fails for naca4_modified, naca5_reflexed and B-spline;
  * the code accepts le_index in (8, 9);
  * `mean_lines_combined` is reverted to the naive pointwise sum, which fails the naca6 random
    test.
* **R6.3, pass: the snap is legitimate.** naca456's LE radius is `(1.1019/36)(t·I)²`
  (`nacax.f90` `LeadingEdgeRadius4M`), so a₀ = 0 exactly for I = 0. The recovered value lies in
  (−10⁻⁷, 0) and is rejected unsnapped. Snapping to 0 and mirroring to +|a₀| both pass
  TOL_ORACLE = 10⁻⁶ and differ by ≤ 10⁻⁷, so the snap cannot hide a disagreement.

### C.B.7 VD-10, independent ψ/ε data: feasible for the 64 family (ε)

TM X-3069 prints `SUBROUTINE PHEP64(PHI,EPS)` on PDF p. 43 (printed p. 39), with 201 (φ, ε)
pairs; ψ is computed by the program. The verifier transcribed I = 1–50 from the page image
rendered at 4×.

* 39 of 50 ε equal `_naca6_data.EPS_64`. The other 11 (I = 3–10, 13–15) differ by exactly one
  unit of the last printed digit, with the stored value 10⁻⁵ higher in each case. This passes
  C.A.7.
* The printed φ column is up to 1.098×10⁻⁴ below iπ/200 near the LE. Re-gridding the printed
  (φ, ε) onto iπ/200 with a cubic spline and rounding to 5 decimals reproduces **all 50** stored
  values.
* So the 1995 64-family ε array is the 1974 NASA data re-gridded, and this is confirmed against
  a primary listing independent of naca456.
* The comparison discriminates: the 63, 65 and 64A arrays miss the printed 64 values by
  ≥ 1.4×10⁻².
* TM X-3069 also prints PHEP65A (PDF p. 48), which was not transcribed. The D-031 amendment's
  "only the 63 and 63A arrays are checked against a primary listing" can be extended to 64 (ε,
  I = 1–50). The 65 and 65A arrays can be checked the same way.

### C.B.8 Defects (round 2)

Severities follow A.9. Status of the round-1 defects: **VD-01 to VD-10 are fixed.** VD-01 is
fixed by an own convention, which this round finds justified; VD-11 and VD-12 below are
refinements of it.

| ID | Severity | Defect | Reproducer (strict xfail) |
|---|---|---|---|
| VD-11 | Minor | The 16-series TE blend is C0 but not C1. The linear weight's slope jump puts a corner at x = 1 − L: 2.19° on 16-212 and up to 27.7° (t 0.30, c_li −1.5) inside \|c_li\| ≤ 1.5. The same rotation rate opens the last-panel TE angle with camber, by +11.8 % (16-212) and +51 % (16-512) at 1000 intervals. Not disclosed. Fix: a C1 weight (smoothstep keeps monotonicity with L ≤ 0.0084 c) | `test_R1_7_blend_is_c1_within_one_degree_on_16_212`, `test_R1_8_te_angle_within_ten_percent_of_uncambered` |
| VD-12 | Minor (doc) | Module doc §3.1 and §8.6 and report §12 give the blend shift as "at most 2.4×10⁻⁴ c (16-212) to 3.3×10⁻³ c". These are values at particular cosine station sets (1000 and 200 intervals) with x = 1 excluded. The sup over x < 1 is 6.3×10⁻⁴ / 4.9×10⁻³ c, and at x = 1 the shift is √2·y_t(1) = 1.7×10⁻³ / 5.5×10⁻³ c | `test_R1_4_documented_displacement_bounds_hold` |
| VD-13 | Minor | Generator entry points raise exceptions other than `ValueError`: `OverflowError` (int 10⁴⁰⁰, any parameter), `TypeError` (Decimal sNaN as a0/d1, hashed by `lru_cache` before `require_finite`), `ZeroDivisionError` (x_max 10⁻³⁰⁰ with d1). All are loud, and the schema rejects the first two | `test_R3_2_only_value_error_escapes` |
| VD-14 | Minor | Schema-valid finite PARSEC parameters at ≥ 10³⁰⁵ give inf/NaN coordinates silently. This contradicts airfoil-project.md, which says a schema-valid params object generates finite geometry. Magnitudes are implausible (Minor by the pre-registered rule) | `test_R3_3_schema_valid_finite_inputs_never_give_nonfinite_output` |
| VD-15 | Minor | naca16 `cl_i` is unbounded in the schema, but the generator raises "no monotone TE blend" above \|c_li\| ≈ 16 (t 0.39), 52 (t 0.12) and 314 (t 0.02). Above \|c_li\| 1.5 the blend also exceeds the documented 0.0076 c (0.051 c at t 0.39, c_li 5) | `test_R5_2_schema_valid_naca16_generates` |

Notes (no action required):

* N-1: equal x at 1–2 ulp station gaps near the TE (R1.6).
* N-2: below the code's 10⁻¹³ grid floor, the analytic x′ dips to −0.019 within 1 − x < 10⁻¹⁵.
  Not observable in doubles.
* N-3: the near-cancellation threshold (R2.4).
* N-4: y_LE = 1.9×10⁻¹⁸ (R2.5).
* N-5: one harmless false reject at +2.25×10⁻¹⁷ (R4.3).
* N-6: L is up to 4.4 times what monotonicity needs for small c_li.
* N-7a: an aft-only curvature warning is possible for explicit d₁.
* N-8: integers above the largest double are rejected by the guard.
* N-9: PARSEC near x_crest → 0 gives finite but absurd geometry without a warning.
* N-10: the venv's CPython lives in another worktree's uv cache (environment).

### C.B.9 Status and merge recommendation for #35

No Critical or Major defect is open. All four round-1 Majors (VD-01, VD-02, VD-03, VD-09) are
verified fixed:
* VD-01 by an own TE convention, which is justified because neither source rule is monotone;
* VD-02 against 60-digit limits;
* VD-03 at every depth of every contract and every generator route, for every non-finite type;
* VD-09 exactly, by Sturm sequences.

The Minors (VD-04, VD-08) and Notes (VD-05, VD-06) are confirmed, and the rewritten round-1 tests
are shown not to be vacuous.

**Recommendation: merge #35** (independent of the main merge chain). Open VD-11 to VD-15 as
follow-up issues. VD-11 (C1 weight) and VD-12 (displacement wording) are small and could go in
before merge at the implementer's discretion. When one is fixed, its strict xfail turns into an
XPASS failure, and the marker must be removed in the same change. Suggested doc update: extend
the D-031 amendment's list of primary-listing checks with PHEP64 (C.B.7).

---

# Round-3 re-check (fix round 581ac99, 62a486b; main merge 37f6ad0; test scope 6300372)

Verifier branch `verify/airfoil-families-r3`, created from `origin/feat/airfoil-families` at
`6300372`. Scope:
* the implementer's fixes for VD-11 to VD-15 (report `airfoil-families.md` §13, module doc §3.1
  and §5, the PR #35 round-2 description);
* the open decision on the 16-series trailing-edge (TE) treatment (R1.8);
* the integrity of the main merge 37f6ad0 and of the R3_6 retarget in 6300372;
* a regression sweep of every family against the round-1 and round-2 oracles.

The implementation is not changed. New tests are in `tests/verify_airfoil_families_r3_*.py`, and
defects are strict xfails that name the defect ID. The severity scale is A.9, unchanged, and the
merge rule is C.A.8, unchanged.

Part D.A was written and committed **before** any round-3 check was run. Before that commit, only
the diff, the docs, the PR description and the test sources had been read. The environment had
been created (`uv sync --all-extras --all-groups`), and the project-local XFOIL 6.99 binary had
been located: SHA-256 `252d783a…32ae`, the hash recorded in the #34 verification report. It was
copied unchanged into the verifier's scratch directory, and it has not yet been run. D.B records
what was measured.

## D.A Expectations and tolerances (pre-registered)

### D.A.1 VD-11: C2 blend and per-section minimal L

| ID | Check | Expectation | Pass if / severity |
|---|---|---|---|
| R11.1 | C2 weight, own derivation: w = 10s³ − 15s⁴ + 6s⁵ gives w′ = 30s²(1 − s)², w″ = 60s(1 − s)(1 − 2s). Then at s = 1, w = 1 and w′ = w″ = 0, and at s = 0, w = w′ = w″ = 0 | holds | the code's `dw` equals the own w′ to 1×10⁻¹⁵, and a central difference of `dw` at s = 1⁻ tends to 0 linearly in h |
| R11.2 | Smoothness of the code's surfaces at x = 1 − L. One-sided tangent angle differences and one-sided second differences (curvature) of the **code's coordinates**, at h = 10⁻⁵, 10⁻⁶ and 10⁻⁷ (and 10⁻⁴·L where L is small), for 16-212, 16-512, t 0.02/0.39 × c_li ±1.5 | both jumps shrink at least linearly with h (C2). A C1-only join would leave a curvature jump that does not shrink | the tangent jump ratio between consecutive h is ≥ 5 (or the jump is < 10⁻⁶°), and the curvature jump ratio is ≥ 3 (or the jump is < 1×10⁻³ of the local curvature). Fail → Minor (VD-11 not fixed) |
| R11.3 | Minimality of L. The verifier's own criterion: the minimum of x_u′ and x_l′ over x ≥ 0.05 is ≥ 10⁻³, using the verifier's own analytic derivatives (D.A.7). It is evaluated on a **different, denser** grid: 2×10⁵ log-spaced 1 − x from 10⁻¹³ to 0.95, plus 2×10⁴ uniform s per blend. The verifier's own bisection gives L* | the code's L is the smallest passing length | 0.999·L* ≤ L_code ≤ L*·(1 + 10⁻³). If L_code < 0.999·L*, the denser grid finds a dip below the margin at L_code: Note if the minimum is still > 0, **Major** if x′ ≤ 0 (monotonicity lost). If L_code > L*·(1 + 10⁻³), "smallest" is overstated (Minor doc). Run on 40 sections: t ∈ {0.001, 0.02, 0.12, 0.3, 0.3999} × c_li ∈ ±{0.01, 0.2, 0.9, 1.5} |
| R11.4 | Is the passing set an interval [L, 0.5]? | yes | every one of 300 log-spaced lengths in [L, 0.5] passes, for each of the 40 sections. A failing length → Minor (bisection may return an isolated passing point; it also matters for the floor option) |
| R11.5 | Monotonicity of the code's output, by direct x differences: 1000 cosine intervals plus 10⁵ log-spaced stations to 1 − x = 10⁻¹⁵, on the R11.3 grid | x non-decreasing beyond x = 0.05; strictly increasing wherever the station gap is ≥ 10⁻¹² | fail → **Major** (VD-01 regression) |
| R11.6 | Bit-identity ahead of 1 − L | `array_equal` with `combine_normal` | 200 random (t, c_li, n) and explicit station arrays |
| R11.7 | The recorded TE angles: 16-212 at 30.87 / 49.80 / 33.72 / 29.89° and 16-512 at 30.63 / 40.70 / 28.24 / 24.43°, for 20 / 100 / 200 / 1000 intervals. The floor option L ≥ y_t(1) (16-212 at 31.16 / 30.46 / 29.88°) is computed by the verifier's own re-implementation of the blend, not by the code | reproduced | ±0.01° |
| R11.8 | Mutation check of the VD-11 tests. Mutations are applied in-process with monkeypatch: (m1) linear weight; (m2) C1 smoothstep 3s² − 2s³; (m3) L × 2; (m4) L × 0.5; (m5) L fixed at y_t(1)·1.1^k, the round-1 ladder | each mutation fails at least one test in `tests/test_airfoil_verification_fixes.py` or the `verify_*` suites | a surviving mutation → Minor (test gap), recorded with the mutation |

### D.A.2 VD-12: displacement figures

| ID | Check | Expectation | Pass if |
|---|---|---|---|
| R12.1 | Displacement from the exact normal combination (TM X-3284 end rule, slope −∞ at x = 1), own implementation, including x = 1 | the maximum is at x = 1 and equals √2·y_t(1): 1.6971×10⁻³ c at t 0.12 and 5.5154×10⁻³ c at t 0.39 | to 1×10⁻¹² relative; no station x < 1 at or above it |
| R12.2 | The "sup over x < 1" figures: 6.275×10⁻⁴ (16-212), 1.120×10⁻³ (16-512), 4.86×10⁻³ (t 0.39, c_li 1.5). Own derivation: as x → 1, w → 0, so the shift tends to 2·y_t·sin(\|δ\|/2), with δ = arctan(y_c′) → −π/2. The **real** supremum over x < 1 is therefore √2·y_t(1), approached only at 1 − x ≈ exp(−10⁴⁺). The quoted figures can only be the maximum over **representable doubles** x ≤ 1 − 2⁻⁵³ (16-212: 2·0.0012·sin(15.155°) ≈ 6.275×10⁻⁴) | the quoted figures are the double-precision maxima | reproduced to 1 %. If the docs call them a "supremum" without saying "over representable x", that is a Note (wording) |

### D.A.3 VD-13: only `ValueError`

| ID | Check | Expectation |
|---|---|---|
| R13.1 | Every public callable in `aeroforge.airfoil` and its families that takes numbers (the section generators, `naca6`, `naca_modified`, `thickness_form`, `four_digit_modified`, `sixteen_te_blend_length`, `mean_line_a`, `mean_line_6a_modified`, `reflexed_mean_line`, CST, PARSEC and B-spline constructors) is called with each of these values in each numeric slot: `"nan"`, `"0.12"`, `"inf"`, `Decimal('sNaN')`, `10**400`, `None`, `[0.1]`, a 2-D array, `1j`, `object()` and `True` | each raises `ValueError`, or returns finite output. Expected leak: `finite_cache` exempts **strings** from `require_finite`, so a cached public function called directly with a numeric string (e.g. `four_digit_modified("nan", 4, 0.5)`) reaches its body unconverted. Any other exception type is **Minor (VD-13 incomplete)**. A complex value whose imaginary part is silently dropped is a Note |
| R13.2 | The 21 `VD13_INVALID` routes | `ValueError` |
| R13.3 | `MAX_STATIONS` boundaries: 1, 2, 10⁷, 10⁷ + 1, `np.int64`, `True`, `2.0` | 2 and 10⁷ accepted (10⁷ only for one cheap family); the others raise `ValueError` |

### D.A.4 VD-14: PARSEC bounds

| ID | Check | Expectation | Pass if |
|---|---|---|---|
| R14.1 | Re-derive the bound sup over x ∈ [0, 1] and x_crest ∈ [0.05, 0.95] of Σ\|g_i(x; x_crest)\|·B_i, with B = (1, 1, 0, 10, 1000, √(2·0.5) = 1) and g = basis(x)·M⁻¹. The verifier uses its own M assembly, a coarse grid, then a bounded local maximisation in x at each candidate and in x_crest, and an mpmath 40-digit evaluation at the argmax. B is the verifier's own reading of the schema; the row s′(x_crest) = 0 is fixed, so its weight is 0 | 42462.72 c, attained at x_crest = 0.95 | the true sup is ≤ 42462.72·(1 + 10⁻⁶). A larger sup understates the documented bound (Note, because finiteness is unaffected). Attainment elsewhere is reported |
| R14.2 | Reproduce "at x_crest = 0.01 a unit change of one parameter can move an ordinate by 1.2×10⁷ c" and "1.6×10⁴ c at the bounds" | reproduced | within 5 % |
| R14.3 | Schema ⇒ code: 3000 schema-valid draws (uniform in the box, plus all 2⁵ corners × x_crest ∈ {0.05, 0.95} × both surfaces) | finite coordinates, \|s\| ≤ the R14.1 bound, never an exception | fail → Minor |
| R14.4 | Schema edges: each bound accepted, one ulp outside rejected | yes | exact |

### D.A.5 VD-15: naca16 c_li bound

| ID | Check | Pass if |
|---|---|---|
| R15.1 | schema: c_li ±1.5 valid, ±1.5 ± 1 ulp outward invalid | exact |
| R15.2 | code over the schema domain: t ∈ (0, 0.4) (12 values, log and linear, including 1 ulp inside both ends) × c_li ∈ [−1.5, 1.5] (31 values, 0 included) at 20, 100 and 1000 intervals | finite, monotone beyond x = 0.05, no warnings, and L ≤ 0.0122 c (the documented figure). Fail → Minor |
| R15.3 | the documented generator limits: 16.1 (t 0.39), 52.3 (0.12), 315 (0.02) | the code accepts c_li 0.99× these values and rejects 1.01× them |

### D.A.6 The 16-series TE treatment (R1.8): XFOIL evidence

**Treatments** (both generated by the code's own functions, with the blend length replaced in the
verifier's script; the code is not edited):
* (A) the current smallest-monotone-L C2 blend;
* (B) the same blend with L = max(L_min, y_t(1)), the implementer's floor option.

**References:**
* (U) the un-blended analytic geometry: the exact normal combination with the TM X-3284 end rule
  (TE at (1 ± y_t(1), 0)). It folds near the TE at fine spacing, and is run wherever XFOIL accepts
  it.
* (U₀) the uncambered 16-012 at the same stations, as a control for pure discretisation noise.

**Sections:** 16-212 and 16-512.
**Station counts:** 60, 100, 160, 200, 300, 500 and 1000 cosine intervals.

**XFOIL 6.99** (project-local build, SHA-256 above), run from a scratch directory:
* `LOAD` the Selig file, then `PANE` (default 160 nodes, default `PPAR`);
* `OPER`, `VISC 3e6`, `MACH 0`, `ITER 300`;
* α = 0, 2, 4° in sequence, with `PACC` to a polar file.

Each case is also run inviscid (`OPER` without `VISC`). A secondary set skips `PANE` and uses the
input points directly, at 60, 100 and 160 intervals only (XFOIL's node limit).

**Metrics.** For each treatment, section, α and quantity (cl, cm, cd):
1. the spread over the station counts (max − min);
2. the difference from U at the station counts where U converges.

**XFOIL output resolution:** cl and cm to 10⁻⁴, cd to 10⁻⁵. Noise floors, fixed now: 2×10⁻⁴ in cl
and cm, and 2×10⁻⁵ in cd (two printed units). U₀'s own spread is measured and reported as the
discretisation floor.

**Decision rule (fixed now):**
1. If one treatment's worst-case spread (over sections, α and quantity, in units of the noise
   floor) is at least 2× the other's, and above the floor, the smaller-spread treatment is
   recommended.
2. If both spreads are within 2× of each other, or both are below the floor, the treatment with
   the smaller worst-case difference from U is recommended, if that difference exceeds the floor.
3. If both are indistinguishable on both criteria, XFOIL evidence does not discriminate. The
   recommendation then rests on:
   * the raw-panel (no `PANE`) runs, where the last input panel is the solver's panel;
   * the station-count stability of the TE angle, as an input to grid generators
     (Construct2D, D-026), which panel the given points.
   The criteria are applied in that order.

**Expectation, stated before running.** With `PANE`, both treatments agree within the noise floor
in cl and cd, because the blend (≤ 1.2×10⁻³ c) is shorter than the TE panel that `PANE` makes.
With raw panels, treatment A at 100 intervals (TE angle 49.8°) differs from B by more than the
floor in cm or cd. So B is expected to be recommended, through criterion 3 or through the
raw-panel criterion.

**Published data (reported, not used to decide).** Low-speed 16-series section data from a public
NACA/NASA report, cited exactly (report, figure, Re, M, page), compared with XFOIL for A and B.
Expectation: the XFOIL-versus-experiment differences (≥ 10⁻² in cl, ≥ 10⁻³ in cd) are far larger
than the A−B difference, so the experiment cannot discriminate. A sentence saying so is the
expected outcome. Downloaded PDFs are untrusted, kept outside the repo, and their SHA-256 is
recorded.

### D.A.7 Own derivatives used in R11.3

With θ = w(s)·δ, δ = arctan y_c′ and s = (1 − x)/L:
* θ′ = −(w′/L)·δ + w·y_c″/(1 + y_c′²);
* for the a = 1 line, y_c′ = (c_li/4π)·[ln(1 − x) − ln x] and y_c″ = −(c_li/4π)/(x(1 − x));
* x_u = x − y_t sin θ, so x_u′ = 1 − y_t′ sin θ − y_t cos θ·θ′, and x_l′ = 1 + y_t′ sin θ + y_t cos θ·θ′.

y_t and y_t′ come from the verifier's own 4-digit-modified solve (round-1 oracle module), not from
the code.

### D.A.8 Merge integrity (37f6ad0, 6300372)

| ID | Check | Pass if |
|---|---|---|
| M1 | The local-only files (AGENTS, CLAUDE, DECISIONS, PROGRESS, ROADMAP, HANDOFF, ENVIRONMENT, VALIDATION.md) are absent from the 6300372 tree. D-024 to D-031 and both D-031 amendments in the local `DECISIONS.md` equal the text in 62a486b's tracked copy and in the PR description (whitespace aside) | all absent; the text is equal |
| M2 | `pyproject.toml` at 37f6ad0 vs main 93f4696 | the only difference is the `jsonschema>=4.23` dev dependency (plus `uv.lock`'s matching entry); `python_files` appears once |
| M3 | `THIRD_PARTY_NOTICES.md` | regenerating with `scripts/generate_notices.py` reproduces it byte for byte (the gate's notices step); every package in `uv.lock`/`Cargo.lock` is covered |
| M4 | No silent reverts: every path changed in 37f6ad0 equals main's version, the branch's version, or a clean three-way merge (`git merge-tree --write-tree` of the two parents), apart from the listed conflicts | equal |
| M5 | R3_6 retarget. Legitimate iff: (a) the assertion is otherwise unchanged; (b) `aeroforge/dynamics.py`'s `json.dumps` does not serialise an airfoil contract (`aeroforge.airfoil_project/1`, `aeroforge.section_polar/1`, `AirfoilDefinition`); (c) no module outside `aeroforge.airfoil` writes these contracts. A test that pins the contracts' writers by schema id would be stronger; if the narrowed scan would miss a plausible future writer elsewhere (e.g. a service layer), that is a Note with that suggestion | (a)–(c) hold |

### D.A.9 Regression sweep

| ID | Check | Pass if |
|---|---|---|
| G1 | The round-1 and round-2 verifier suites and the implementer's suites at 6300372 | all pass, and the only xfail is R1.8 |
| G2 | `git diff 6ccda97 6300372 -- tests/verify_airfoil_*`: every removed assertion or tolerance | only xfail markers, re-pins of values that the fixes changed (with the old value kept in a comment), and the R3_6 directory. No tolerance is loosened |
| G3 | Per family against the round-1 and round-2 oracles, re-run at the new head: 4-digit thickness, reflexed (R537), a-series and 6A mean lines (loading quadrature), 6-series thickness (Fourier oracle, PHEP63), PHEP64 ε (50 entries), the naca456 fixture (4-digit-modified, 16-series, mean lines; 1×10⁻⁶ c), the R824/R903 tables with their pinned exceedances, CST and B-spline (properties), and PARSEC (recover/fit round-trip) | every tolerance as in A.3, C.A, and the implementer's §7.1. **The 16-series is compared ahead of 1 − L only**, because the blend is AeroForge's own (C.B.1) |
