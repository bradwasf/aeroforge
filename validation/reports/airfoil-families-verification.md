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
