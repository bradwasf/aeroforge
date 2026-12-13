# Independent verification report: `aeroforge.analyses.structures`

Verifier: an independent test agent that did not write the code under test.
Scope: `python/aeroforge/analyses/structures/` (`section.py`, `beam.py`, `wingbox.py`) and the
`structures.wing_box` graph node (`python/aeroforge/analyses/nodes/structures.py`), against the
design document `docs/modules/structures.md` and the implementer's report
`validation/reports/structures.md`. Base commit: `origin/main` at e8310730.

Recorded status before this report: every part **implemented**. The implementer proposes
**numerically verified** for section and beam.

Status classes: experimental / implemented / numerically verified / benchmark validated.

---

## Part 1: pre-registered expectations (written and committed before any check was run)

Nothing in this part may be loosened after results are seen. Every check below is a test in
`tests/verify_structures*.py` unless marked *script*. A check that fails because of a defect
in the product becomes a strict xfail test (`SV-n`); a check that fails because the oracle or
test is wrong is corrected and the correction is recorded in Part 2.

### 1.1 Independence of the oracles

No oracle calls or copies a module code path. The oracles are:

- **O-closed:** closed forms written out in the test docstrings (rectangular box, regular
  N-gon tube, booms-only box with unequal webs, cantilever beam cases).
- **O-green:** an exact rational (`fractions.Fraction`) Green's-theorem integrator for
  polygons. A thin wall is a polygon ribbon (rectangle of width `t` centred on the midline);
  the section is the sum of its ribbons. Thin-wall theory drops each ribbon's own
  `L t³/12` term across the wall, so the exact identity
  `I_thin = Σ I_green(ribbon) − Σ (L t³/12) n n` (n the wall normal) must hold. Wall
  directions are Pythagorean (3-4-5, 5-12-13, 8-15-17, 7-24-25 and axis-aligned), so lengths
  and normals are rational and the identity is exact in rational arithmetic.
- **O-flow:** an exact rational shear-flow solver written from the equilibrium statements
  (`dq/ds = −t ∂σ/∂y`, boom jump `−B ∂σ/∂y`, `∮ q/t ds = 0` for the shear centre, torque
  equivalence for an arbitrary shear position and torque) [LAGACE-U15 pp. 14–23]. Flows are
  exact polynomials in `s` on each wall.
- **O-warp:** a second, separately derived shear-centre oracle: the centre of twist of the
  closed cell from the Bredt-corrected warping function `ω(s) = ∫ (r_n − ψ/t) ds`,
  `ψ = 2A/∮ds/t`, as the pole at which `∫ ω x̃ dA = ∫ ω z̃ dA = 0`. By Maxwell's reciprocal
  theorem the centre of twist equals the shear centre (the no-twist definition of
  [LAGACE-U15 pp. 18–22]). O-warp and O-flow must agree exactly with each other on every
  rational test section. If they do not, the oracles are wrong and are fixed before any
  comparison with the module is used.
- **O-poly:** exact rational polynomial integration of cantilever loads (shear, moment,
  slope, deflection, shear deflection, twist), piecewise per element, for Euler–Bernoulli and
  for the additive shear (Timoshenko) deflection `w_s' = S f_s/G` [LAGACE-U14 pp. 25–26].
- **O-load:** an independent reconstruction of the wing-box loads: exact two-point
  basic/additional fit, piecewise-linear lift extended as documented (constant inboard of the
  first strip, linear to zero at the tip), relief from the reported mass per span, and exact
  rational integration for root shear, root moment, tip deflection and tip twist.
- **NASA example:** [ASM-B8.3] Example Problem 1. If the primary source (NTRS PDF of NASA
  TM X-73306) can be read, its printed inputs and results are re-derived and compared to
  half a unit in the last printed digit. If it cannot be read, the report says so and uses no
  number from it.

### 1.2 Tolerances and why

- **1e-12 relative** where the module claims closed-form exactness for the idealised
  geometry and the oracle is exact (rational): a few dozen floating-point operations give a
  round-off of order 1e-15, so 1e-12 leaves a 1000× margin but catches any formula error.
  "Relative" means relative to the largest magnitude of that quantity in the check (for
  `Ixz`, relative to `max(Izz, Ixx)`; for a shear-centre position, relative to the section
  width).
- **1e-11 relative** for shear flows and loads integrated over many elements (more
  operations).
- **1e-10 relative** for wing-box quantities recomputed from the module's reported
  per-element data (sums over up to a few hundred elements).
- **1e-9 relative** for translation-invariance checks at offsets up to 1000 section widths
  (cancellation costs `ε × offset/width ≈ 2e-13`; 1e-9 is the engineering tolerance) and for
  conditioning-amplified adversarial geometry (aspect ratio 1e3, `t/L = 1e-8`).
- **Sizing tolerances (1e-9)** follow the module's own inertia-relief tolerance of 1e-10.

### 1.3 Section checks (`CellSection`)

| ID | Check | Oracle | Tolerance |
|---|---|---|---|
| S1 | Thin rectangular box (walls carry stress; unequal cover/web thickness; with and without booms): material area, centroid, `Izz`, `Ixx`, `Ixz = 0`, enclosed area, `J = 4A²/∮ds/t` | O-closed | 1e-12 |
| S2 | 40 random rational polygons (3–9 walls, convex and non-convex simple, both orientations, random thickness and booms): centroid, `Izz`, `Ixx`, `Ixz`, enclosed area, material area | O-green identity | 1e-12 |
| S3 | Thin versus thick wall (validity statement): rectangle `b × h`, equal `t`, no booms; the exact hollow rectangle by O-green minus `Izz(thin)` must equal `t³(b + 3h)/6` exactly (derived: expand `[(b+t)(h+t)³ − (b−t)(h−t)³]/12`) | O-green, O-closed | 1e-12 of `Izz` |
| S4 | Regular N-gon tube (N = 3, 4, 7, 64, 1024), circumradius R, apothem `a`, side `s`: `Izz = Ixx = N t (a² s + s³/12)/2`, `Ixz = 0`, `A = N a s/2`, `J = N a² s t`. Also reported (not pass/fail): the deviation from the thin circular tube `π R³ t`, `2π R³ t` and from the exact thick tube `J = 2πR³t + πRt³/2` | O-closed | 1e-12 |
| S5 | Booms only (`walls_carry_direct_stress=False`), arbitrary boom positions: centroid and second moments `Σ B d²` (parallel-axis theorem) | O-closed | 1e-12 |
| S6 | Unsymmetric bending: node stresses `σ = a x̃ + b z̃` with `a Ixz + b Izz = −M`, `a Ixx + b Ixz = 0`; `effective_izz = (Izz Ixx − Ixz²)/Ixx`; vertical curvature `M/(E I_eff)` | exact 2×2 solve on O-green moments | 1e-12 |
| S7 | Shear centre `x_sc`: (a) random rational polygons; (b) symmetric box (at mid-width); (c) section symmetric about a vertical line (isosceles trapezoid, at the axis); (d) booms-only box with unequal webs, closed form `x_sc = b/2 + b h (1/t₁ − 1/t₂)/(2b/t_c + h/t₁ + h/t₂)` from the front web (derived in the test docstring from joint equilibrium and `∮q/t ds = 0`) | O-flow and O-warp (must agree with each other exactly), O-closed | 1e-12 of width |
| S8 | Torsion: pure-torque flow `q = T/(2A)` on every wall; twist rate `T/(GJ)`; twist sign the same for both node orientations | O-closed | 1e-12 |
| S9 | Shear flow for a shear at an arbitrary `x_S` plus a torque: wall-end flows and coefficients, `max_abs` per wall (including interior extrema of the quadratic), resultants `(0, S, −x_S S + T)` | O-flow | 1e-11 of max\|q\| |
| S10 | Shear flexibility `f_s = ∮ q₁²/t ds` (unit shear through the shear centre) on random polygons and on the booms-only unequal-web box | O-flow, O-closed | 1e-11 |
| S11 | Invariance: translation by 1e2 and 1e3 section widths (A, I, J, `f_s` unchanged; `x_sc` shifts by the offset); uniform scaling by 1e-3 and 1e3 (`A ∝ k²`, `I, J ∝ k⁴`, `x_sc ∝ k`, `f_s ∝ k⁻²` when `t` also scales); rotation (`Izz + Ixx`, `Izz Ixx − Ixz²`, `J`, `A` invariant); reversed node order and cyclic relabelling (identical properties, same twist for the same torque) | O-closed | translation 1e-9, others 1e-12 |
| S12 | Adversarial geometry against the exact oracles: `t/L = 1e-8`; aspect ratio `b/h = 1e3` and `1e-3`; sliver triangle (height/length 1e-6); 4096-wall polygon | O-closed, O-green, O-flow | 1e-9 |
| S13 | Input validation: NaN or inf in nodes, thickness or booms; zero or negative thickness; negative boom; fewer than 3 nodes; zero-length wall (repeated node); collinear nodes (zero area); self-intersecting midline with non-zero signed area (bow-tie, pentagram); mismatched array lengths. Expected: `ValueError` at construction. Booms-only with all booms zero: `ValueError` on first use | — | — |

**Not applicable.** The module models closed single-cell thin-walled sections only. Solid
rectangles and circles, open I-sections, open-section shear centres and solid-section (St
Venant) torsion constants are outside its scope, so they are not tested. This is recorded,
not counted as a defect.

### 1.4 Beam checks (`solve_cantilever`)

| ID | Check | Oracle | Tolerance |
|---|---|---|---|
| B1 | Euler–Bernoulli cantilever, closed forms [ASM-B4 Table B4.1.1-2]: uniform load (`wL⁴/8EI`, `wL³/6EI`), tip load (`PL³/3EI`, `PL²/2EI`), intermediate point load `Pa²(3L − a)/6EI`, triangular load (`w₀L⁴/30EI`), on 1, 3 and 17 (non-uniform) elements; node S, M, slope and deflection | O-closed, O-poly | 1e-12 |
| B2 | Polynomial loads of degree 3 and 8 (the documented maximum) on non-uniform meshes, every node value | O-poly | 1e-12 |
| B3 | Timoshenko (additive shear) deflection: tip load `P L f_s/G`, uniform load `w L² f_s/(2G)`; total tip deflection `PL³/3EI + P L f_s/G` | O-closed | 1e-12 |
| B4 | Twist: tip torque `TL/GJ`; linear distributed torque; tip load with a shear-centre offset `(T − (x_ref − x_sc)P) L/GJ` | O-closed, O-poly | 1e-12 |
| B5 | Element-wise random `EI`, `GJ`, `f_s/G`, `x_sc`; cubic load plus point loads and point torques at nodes | O-poly | 1e-12 |
| B6 | Smooth non-polynomial load `p = cos(πy/2L)` at n = 4, 16 (6-point Gauss on an analytic integrand) | closed form | 1e-12 |
| B7 | Load balance `total_load = ∫p dy + ΣF` | O-poly | 1e-12 |
| B8 | Input validation: non-increasing nodes; NaN node; point load off a node; point load with NaN position; non-finite point force; zero, negative or NaN `EI`/`GJ`; stiffness arrays of the wrong length. Expected: `ValueError` | — | — |

### 1.5 Wing-box sizing checks (`size_wing_box`, node `structures.wing_box`)

Cases: (A) the implementer's synthetic tapered box (half span 5 m, chord 2 → 1 m, 12 %
symmetric box at 15–60 % chord, 2024-T3, 1000 kg, q = 2500 Pa, cases +3.8/−1.52 limit and
+5.7 ultimate), rebuilt in the test file; (B) the same box with 31 strip stations off the
uniform meshes, `y = 0.25 + 5(k + 0.37)/31` (the issue #86 case), through the node;
(C) the same as (A) with a box root cut by `root_y` inboard of which strips lie.

| ID | Check | Oracle | Tolerance |
|---|---|---|---|
| W1 | Root shear = ∫L' over the box span − n g (box mass + carried masses), per case; reported `lift_half` = ∫L' over the box span, including case (C) | O-load | 1e-11 |
| W2 | Root bending moment = ∫ (y − y₀) (L' − n g m') dy, per case | O-load | 1e-11 |
| W3 | Basic/additional fit on two conditions equals the exact two-point solve | exact | 1e-12 |
| W4 | Sized sections re-checked with O-green/O-flow at loads from O-load (element ends, 6 Gauss points and 11 uniform points per element): direct utilisation ≤ 1 + 1e-9 everywhere; equal to 1 within 1e-9 on the governing element when caps exceed `cap_area_min`; each cover/web group at minimum gauge or at `τ = τ_allow` within 1e-9; `EI = E I_eff`, `GJ = G J` and `x_sc` per element | O-green, O-flow, O-load | 1e-9 (stress), 1e-12 (EI, GJ, x_sc) |
| W5 | Tip deflection and tip twist per case by exact integration of O-load with the module's per-element `EI`, `GJ`, `x_sc` (themselves checked in W4) | O-poly | 1e-10 |
| W6 | Box half mass = Σ ρ A_material h over elements, A_material from O-green | O-green | 1e-12 |
| W7 | Discretisation error estimate. Truth = first-order Richardson value `2v(fine) − v(coarse)` of the node's nested pair at `n_elements = N_T` (N_T ≥ 640, chosen for run time; the truth is accepted only if the truths at N_T and N_T/2 differ by < 10 % of the estimate under test). At the default `n_elements = 40`, for the box mass and each case's tip deflection and tip twist, on cases (A) and (B): (i) documented claim reproduced, true ÷ estimate in [0.94, 1.07] for mass and limit-positive deflection (documented 0.967–1.042); (ii) **bound**: true ÷ estimate ≤ 1 for every reported `numerical_error`; (iii) observed order ≥ 0.8 for mass and deflection on n = 10, 20, 40, 80 | Richardson | as stated |
| W8 | Issue #86 reproduction: the pre-fix scheme (uniform n against n/2, strip nodes in both meshes, no bisection) on case (B) at n = 40 gives true ÷ estimate ≥ 1.5 for mass or deflection (documented 2.01/2.31), and the current node does not | Richardson | as stated |
| W9 | Symmetric box: each sized element's `x_sc` at the box mid-width | O-closed | 1e-12 of chord |
| W10 | Input validation: load case with q ≤ 0 or NaN, NaN load factor; NaN `cm_ac`; NaN `lift_chord_fraction`; NaN point-mass `x`; `n_elements ≤ 0`; a point mass within 1e-9 of the span from a mesh node (must be accepted and carried exactly: ΔS₀ = −n g m within 1e-10); node setting `cm_ac = NaN`. Expected: `ValueError` (or node status not `ok`), never a finite "sized" result | — | — |

**Error-estimate rule.** The repository's estimate contract
(`aeroforge/analyses/accuracy.py`) defines `numerical_error` as an *estimated* absolute
error, and the module documents it as "indicative, not a bound". The verification brief asks
whether every returned estimate bounds the true error, so W7(ii) is checked as stated. A
ratio above 1 is recorded as a finding: severity **low** if ≤ 1.1 and already documented as
not a bound, **medium** if > 1.1 or undocumented for that quantity.

### 1.6 Severity scale

- **High:** wrong or unconservative result in documented, supported use (e.g. a stress above
  the allowable by more than 1e-6, or an error estimate low by more than 1.5×).
- **Medium:** silently wrong or misleading output for plausible input (a non-finite input
  that yields finite results, an inconsistent reported quantity), or an unbounded estimate
  > 1.1× low.
- **Low:** validation gaps on internal APIs whose result is visibly broken, rare edge cases,
  documentation mismatches.

### 1.7 Status rules

- **Numerically verified** for a capability needs every pre-registered check of that
  capability to pass, except low-severity findings that do not affect results in the
  supported domain.
- **Benchmark validated** needs published experimental or reference data for a structure
  reproduced within pre-registered bounds. A printed worked example of a closed-form formula
  (such as [ASM-B8.3] Example Problem 1) checks the arithmetic of that formula; it is
  counted under numerical verification, not as a benchmark.

### 1.8 Sources

Only the public sources already listed in `SOURCES.md` are used: [ASM-B4] NASA TM X-73305
§B4, [ASM-B8.3] NASA TM X-73306 §B8.3.0, [LAGACE-U14] and [LAGACE-U15] (MIT OCW 16.20, Fall
2002). Every closed form not taken from these is derived in the test docstring.

---

## Part 2: results

Part 1 was committed (b446c889) before any check ran. Part 2 was written afterwards. Run on
2026-12-12 with Python 3.13.18, numpy 2.5.5 and scipy 1.18.1.

### 2.1 Commands

```
uv sync --locked --all-extras --all-groups
uv run pytest -p no:randomly -n 4 -rxX tests/verify_structures_section.py \
    tests/verify_structures_beam.py tests/verify_structures_wingbox.py \
    tests/verify_structures_wingbox_convergence.py           # 259 passed, 26 xfailed
uv run pytest -p no:randomly -q -s <same files> | grep '\[measure\]'   # the measured values below
uv run pytest -q -n 4 tests/test_structures_*.py            # 87 passed (implementer's tests)
uv run ruff check tests                                     # all checks passed
uv run pytest -q -n 4 -m "not slow"                         # fast suite, see 2.7
```

`tests/verify_structures_wingbox_convergence.py` is marked `slow` (about 60 s), so the fast
suite skips it. The exact-arithmetic oracles live in `tests/_verify_structures_oracles.py`.

**Primary source.** [ASM-B8.3] was read in the NTRS PDF of NASA TM X-73306
(https://ntrs.nasa.gov/api/citations/19760071126/downloads/19760071126.pdf, SHA-256
9177eb940f6c351f8025280d267f1ab09f2bf647005409ccc7258c34a3a7857d, the hash recorded in
`SOURCES.md`). Example Problem 1 is on Section B8.3.0 pp. 20–21 (31 December 1967), PDF pages
368–369, with Figure B8.3.4-1.

### 2.2 Oracle self-checks

| Check | Result |
|---|---|
| O-flow and O-warp shear centres agree exactly (rational equality) on all 40 random sections | pass |
| O-green on a rectangle equals the textbook thin-wall sums exactly | pass |

### 2.3 Results: section (`CellSection`)

| ID | Measured | Tolerance | Result |
|---|---|---|---|
| NASA | A = 16.240000 in² (printed 16.24); C = 17.200000 in (17.2); K = 12.266865 in⁴ (12.27); τ = 15394.0887 psi (15,394); φ = 0.122281 rad (0.122) | ½ unit of the last printed digit | pass |
| S1 | box with and without booms: every quantity within 1e-12 | 1e-12 | pass |
| S2 | 40 random rational polygons: centroid, Izz, Ixx, Ixz, areas within 1e-12 | 1e-12 | pass (40/40) |
| S3 | the exact thick-minus-thin Izz difference equals t³(b + 3h)/6; the thin-wall Izz is 5.26e-4 below the thick-wall value at t/h = 1/32 | 1e-12 | pass |
| S4 | N = 3, 4, 7, 64, 1024 match the N-gon closed forms. Deviation from the circular tube: N = 64, I −2.0e-3 and J −2.8e-3; N = 1024, I −7.8e-6 and J −1.1e-5 (J against the exact thick tube −1.3e-5) | 1e-12 | pass |
| S5 | booms only, parallel-axis sums | 1e-12 | pass |
| S6 | node stresses, `effective_izz`, curvature (14 polygons) | 1e-12 | pass |
| S7a | shear centre on random polygons: 39 of 40 pass. **Cell 36 fails at 2.35e-10 of the width**: a near-flat triangle about 10 widths from the origin (SV-2) | 1e-12 | 39 pass, 1 xfail |
| S7b–d | symmetric box at mid-width; trapezoid at its axis; booms-only box with unequal webs equals the closed form (3 thickness pairs) | 1e-12 | pass |
| S8 | pure torsion q = −T/(2A_s), twist rate T/(GJ), positive for both orientations | 1e-12 | pass |
| S9 | wall-end flows, `max_abs`, resultants: 39 of 40 pass; cell 36 fails (SV-2) | 1e-11 | 39 pass, 1 xfail |
| S10 | shear flexibility (20 polygons; unequal-web closed form in S7d) | 1e-11 | pass |
| S11 | translation 1e2 and 1e3 widths: A, I, J, f_s pass. Shear centre: passes at 1e2 and **fails at 1e3 (5.8e-9 of the width)** (SV-2). Scaling 1e-3 and 1e3, rotation invariants, reversed and cyclically relabelled nodes all pass | 1e-9 / 1e-12 | pass except the 1e3 shear centre (xfail) |
| S12 | t/L ≈ 7e-9; b/h = 1024 and 1/1024; sliver triangle with height/half-base ≈ 1e-6; 4096-wall polygon | 1e-9 | pass |
| S13 | NaN and inf nodes, NaN t or boom, zero or negative t, negative boom, 2 nodes, repeated node, collinear nodes, mismatched lengths: all `ValueError`; booms-only with no booms: `ValueError` on use. **Self-intersecting midlines (bow-tie, pentagram) are accepted** (SV-1) | — | 13 pass, 2 xfail |

**SV-2 investigation (script, repeated in Part 2 only).** The S11 sections were translated in
floats, so their input was rounded. The same rounding perturbation applied to the untranslated
section moves the shear centre by at most 8e-14 of the width, against 5.8e-9 when translated:
the loss is in the module's arithmetic. On integer-coordinate polygons, whose translated float
input is exact, the shear-centre error grows quadratically with the offset:
- about 1e-12 of the width at 100 widths;
- 8e-11 to 3e-10 at 1000 widths;
- 1e-7 to 4e-6 at 1e5 widths.

Second moments, J and A stay at 1e-16. f_s reaches 4e-11 at 1e5 widths. Moving cell 36 so that
its first node is at the origin brings its error from 2.35e-10 to 1.9e-13. The cause is
`shear_flow` and `shear_centre_x` taking moments about the global origin
(`_moment_arms`, `_sum_c_l`), so the result is a small difference of large terms.

### 2.4 Results: beam (`solve_cantilever`)

| ID | Measured | Tolerance | Result |
|---|---|---|---|
| B1 | uniform, tip, intermediate (a = L/4) and triangular loads on 1, 3 and 17 elements: every node S, M, slope, deflection, shear deflection, twist and the closed-form tip values | 1e-12 | pass (11 tests) |
| B2 | degree 3 and degree 8 random polynomial loads, 3 and 17 elements | 1e-12 | pass |
| B3 | shear deflection P L f_s/G and w L² f_s/(2G); total PL³/3EI + P L f_s/G | 1e-12 | pass |
| B4 | tip torque, tip load with shear-centre offset, linear distributed torque τ₀L²/(6GJ) | 1e-12 | pass after the test correction (2.6) |
| B5 | element-wise random EI, GJ, f_s, x_sc with a cubic load, point forces and point torques | 1e-12 | pass |
| B6 | cos load at n = 4 and 16: S₀, M₀, θ(L), w(L) | 1e-12 | pass |
| B7 | load balance including a root point load | 1e-12 | pass |
| B8 | repeated, decreasing and off-node inputs are rejected. **Not rejected:** a point load at y = NaN, applied silently at the root (SV-3); a NaN node; an infinite force; zero, negative or NaN EI or GJ; short stiffness arrays, which raise `IndexError` (SV-4) | — | 3 pass, 7 xfail |

### 2.5 Results: wing-box sizing

Case (B) for W7 and W8 is the issue #86 configuration exactly as the implementer's regression
test builds it. It goes through the node, with the example aircraft's main wing and the stub
loading at 31 strip stations `y = 0.25 + 5(k + 0.37)/31`. Part 1's phrase "the same box"
meant that configuration. W4 also ran on the synthetic box with 31 off-grid strips; this is
an extra run, not a pre-registered one.

| ID | Measured | Tolerance | Result |
|---|---|---|---|
| W1 (A) | root shear limit+ 17219.251282 N, limit− −6873.700513 N, ult+ 25823.876924 N; module minus O-load ≤ 2.1e-16. lift_half, relief_half and C_L agree | 1e-11 (C_L 1e-14) | pass |
| W1 (C) | root cut at 1.2 m, strips at 0.5 and 1.0 m inboard. Beam root shear, root moment and tip deflection agree. **The reported `lift_half` is wrong:** limit+ 15611.9 N against the 12412.0 N on the box span (+26 %), so lift − relief = 15119.1 N against the root shear 11919.2 N. Through the node (`root_y = 1.0`), lift_half_wing − relief_half_wing = 20099.3 N against root_shear 16280.2 N (SV-5) | 1e-11 | beam pass; reported lift xfail (3 + 1 tests) |
| W2 | root moment limit+ 35846.1150 N m (rel. 1.4e-16), limit− −14546.1127, ult+ 53843.3391 | 1e-11 | pass |
| W3 | basic/additional fit against the exact two-point solve | 1e-12 | pass |
| W4 | EI, GJ, x_sc and mass per span against O-green/O-warp (20 elements). Worst direct utilisation over 19 samples per element at O-load loads: 1.000000000000 (≤ 1 + 1e-9, = 1 on the governing element). Every cover and web group at minimum gauge or at τ_allow within 1e-9. Same on the off-grid variant | 1e-12 / 1e-9 | pass |
| W5 | tip deflection limit+ 0.172344 m, limit− −0.070718, ult+ 0.259151 (module minus O-poly ≤ 4.0e-16); tip twist 7.481102e-3, −3.047295e-3, 1.124124e-2 rad (≤ 1.6e-16) | 1e-10 | pass |
| W6 | box half mass = Σ ρ A h | 1e-12 | pass |
| W7 truth | truth at N_T = 1280 against N_T/2 = 640: difference ≤ 0.002 of the estimate (A) and < 0.0005 (B) | < 0.1 | pass |
| W7(i) (B) | mass 0.9702, limit+ deflection 1.0136 (documented 0.969, 1.013) | [0.94, 1.07] | pass |
| W7(i) (A) | mass **0.7728**, deflection 0.9636. Case (A) is not one of the documented cases; its mass estimate is larger than the true error (conservative) | [0.94, 1.07] | **fail as pre-registered; not a product defect** (2.6) |
| W7(ii) (A) | true ÷ estimate: mass 0.773, deflections 0.964, twists 0.334 | ≤ 1 | pass |
| W7(ii) (B) | mass 0.970, twists 0.955, **deflections 1.0135–1.0136** in all four cases (SV-8) | ≤ 1 | xfail |
| W7(iii) (A) | successive differences decrease: mass orders 1.18 and 1.28, deflection 0.93 and 1.17 (sequence corrected, 2.6) | ≥ 0.8 | pass |
| W7(iii) (B) | exact-halving pair against the truth: mass 1.022 (n = 40), 1.008 (n = 80); deflection 0.990, 0.981 (corrected, 2.6) | ≥ 0.8 | pass |
| W8 | pre-fix scheme (n = 40 against 20, strips in both, no bisection) on (B): true ÷ estimate mass 2.015, deflection 2.307, twist 1.456. The documented pre-fix ratios of 2.01 and 2.31 are reproduced, and the current node gives W7 (B) | ≥ 1.5 | pass |
| W9 | each sized element's shear centre at the box mid-width | 1e-12 | pass |
| W10 | rejected: NaN or out-of-span point-mass y, NaN design mass, NaN density. The node with `cm_ac = NaN` refuses the graph ("canonical JSON cannot contain NaN or infinity"). **Not rejected by `size_wing_box`:** q = 0 (raises `ZeroDivisionError`), q < 0, q = NaN, load factor NaN, `cm_ac` NaN, `lift_chord_fraction` NaN, point-mass x NaN, `n_elements = 0` (SV-6). A point mass 1.5e-9 m from a mesh node is refused with "not on a beam node" (SV-7) | — | 2 pass, 9 xfail |

**Issue #86.** The underestimate is reproduced in W8 with the pre-fix scheme: true ÷ estimate
2.015 for the mass and 2.307 for the deflection, matching the documented 2.01 and 2.31. In
the current node (W7 B) the ratios are 0.970 for the mass, 1.0136 for the deflection and 0.955
for the twist. The twist ratio was not measured before. The fix (exact halving by bisection) works. The
deflection estimate is still 1.4 % low, because the deflection's observed order is 0.98–0.99,
slightly below the order 1 the estimate assumes. `docs/modules/structures.md` §5 and the
implementer's report already say the estimate is "indicative, not a bound". The issue itself
is still open on GitHub for its planned-scope items.

### 2.6 Corrections and deviations after the first run

1. **B4 (test error).** The docstring gave θ(L) = τ₀L²/(3GJ) for a linear distributed
   torque. The correct value is τ₀L²/(6GJ), since T(y) = τ₀(L − y)²/(2L). Fixed in the test;
   the tolerance is unchanged.
2. **S2 generator (test error).** Some random booms-only cells had all booms zero, which made
   the oracle divide by zero. The generator now always gives booms-only cells non-zero booms.
3. **S11 split.** The translation test now has two parts: properties, which pass, and the
   shear centre, which is a strict xfail at 1e3 widths. The tolerances are unchanged.
4. **W7(i), case (A).** The check failed as pre-registered: mass ratio 0.773, outside
   [0.94, 1.07]. The documented range was measured on the node's three cases, not on case (A),
   and a ratio below 1 is an over-estimate, which is conservative. So the expectation was
   applied outside its scope, and this is not a product defect. The test now covers case (B)
   only, the failure on (A) is reported here, and W7(ii)(A) still checks that every case-(A)
   estimate bounds its error.
5. **W7(iii) refinement sequence (test-design error).** The pre-registered sequence n = 10,
   20, 40, 80 is not a sequence of halvings when strip breakpoints are mesh nodes:
   - in case (A), n = 10 and n = 20 give the same fine mesh, so a difference is 0 and the
     order is undefined;
   - in case (B), the differences grew (0.021, 0.039, 0.097) and gave negative orders.

   The corrected tests use true halvings: n = 20, 40, 80, 160 in case (A), and in case (B) the
   node's own coarse/fine pair against the N_T truth. The threshold of 0.8 is unchanged.
6. **W10 node test.** The engine raises `ValueError` before the node runs, so the test
   accepts an exception or a non-`ok` status, as Part 1 allowed.

No tolerance was changed.

### 2.7 Fast suite

`uv run pytest -q -n 4 -m "not slow"` on this branch: 14644 passed, 544 skipped, 89 xfailed and
2 errors in 1020 s. Both errors are setup errors in `tests/verify_web_recheck_live.py` (C18):
"web/node_modules missing: run `npm ci` in web/". The fresh worktree has no web dependencies
installed, so they are unrelated to this change. No test failed.

## Findings

| ID | Severity | Capability | Finding | Test |
|---|---|---|---|---|
| SV-1 | low | section | `CellSection` accepts a self-intersecting midline polygon (bow-tie, pentagram). The docstring requires a simple polygon but nothing checks it; the Bredt–Batho results are then meaningless. Wing-box sections are always simple quadrilaterals | `verify_structures_section.py::test_S13_self_intersecting_rejected` |
| SV-2 | low | section | The shear centre and the closing shear flow lose precision quadratically with the section's distance from the coordinate origin, because moments are taken about the global origin. The error is 5.8e-9 of the width at 1000 widths, 2.4e-10 on a near-flat triangle 10 widths out, and up to about 1e-12 at 100 widths. Wing boxes in aircraft coordinates sit at tens of widths at most | `test_S7a…[36]`, `test_S9…[36]`, `test_S11_translation_shear_centre[1000.0]` |
| SV-3 | medium | beam | `solve_cantilever` applies a point load whose position is NaN at the root node, without error, giving a finite, plausible result: `argmin` of the NaN distances is 0, and the off-node check compares against NaN. The wing-box node cannot reach it, because point-mass y is validated | `verify_structures_beam.py::test_B8_nan_point_load_position_rejected` |
| SV-4 | low | beam | `solve_cantilever` does not reject a NaN node, an infinite force, zero, negative or NaN EI or GJ, or stiffness arrays of the wrong length (which raise `IndexError`). Most of these give visibly non-finite results | `test_B8_nonfinite_and_nonphysical_rejected` (6) |
| SV-5 | medium | wing box | When `root_y` cuts the box inboard of span-load strips, `lift_half` (`lift_half_wing` in the node) integrates L' from the first strip, not from the box root, so lift − relief ≠ root shear. Through the node, lift − relief exceeds the root shear by 23 %; in case (C), `lift_half` exceeds the lift on the box span by 26 %. The cause is `_trap_exact(yy, ll)` in `size_wing_box`, where `yy` is not clipped to the box root. Beam loads, sizing, deflection and twist are correct | `verify_structures_wingbox.py::test_W1_case_C_root_cut_reported_lift` (3), `test_W1_node_root_y_lift_balance` |
| SV-6 | medium | wing box | `size_wing_box`, a public Python API, does not validate its load inputs:<br>• q = 0 raises `ZeroDivisionError`.<br>• q < 0 gives a finite sized box.<br>• A NaN q or load factor gives NaN loads with infinite margins.<br>• A NaN `cm_ac`, `lift_chord_fraction` or point-mass x gives a NaN twist, while covers and webs are sized ignoring torque, because `max()` drops the NaN shear demands, and the shear margin is infinite.<br>• `n_elements = 0` silently drops a load breakpoint.<br>None of this is reachable through the node, whose settings are validated and whose canonical JSON rejects NaN | `test_W10_invalid_inputs_rejected` (8) |
| SV-7 | low | wing box | A point mass within 1e-9 of the span from a mesh node is merged away by `_mesh`. `solve_cantilever` then rejects it with `ValueError` ("not on a beam node"), although the input is valid | `test_W10_point_mass_near_node_carried` |
| SV-8 | low | wing box | The tip-deflection `numerical_error` does not bound the true discretisation error on the issue #86 off-grid case: true ÷ estimate is 1.0136 in all four load cases at the default n = 40. This is already documented as "indicative, not a bound". The mass and twist estimates do bound their errors | `verify_structures_wingbox_convergence.py::test_W7ii_estimate_bounds_true_error[B]` |

## Status recommendations

| Capability | Recorded | Recommended | Evidence |
|---|---|---|---|
| Section properties (`CellSection`) | implemented | **numerically verified** | All S1–S12 closed-form, Green's-theorem, shear-flow and two independent shear-centre oracles pass at 1e-12 (flows 1e-11, adversarial 1e-9). [ASM-B8.3] Example Problem 1 is reproduced to the printed digits from the primary source. The only findings are SV-1 and SV-2, both low and neither affecting results in the supported domain (simple wing-box quadrilaterals within tens of widths of the origin), as §1.7 allows |
| Beam (`solve_cantilever`) | implemented | **implemented**; numerically verified once SV-3 is fixed | B1–B7 pass at 1e-12 against exact rational solutions: Euler–Bernoulli, additive Timoshenko shear deflection, twist, stepped stiffness, degree-8 loads and smooth loads. SV-3 is medium, so §1.7 blocks the class until the NaN-position check exists and its xfail test passes |
| Wing-box sizing (`size_wing_box`, `structures.wing_box`) | implemented | **implemented** | The loads, sizing optimality, stiffness, mass, deflection and twist are re-derived to round-off (W1–W6, W9). The #86 fix is confirmed and the spanwise order is about 1. Two medium findings (SV-5, SV-6) and the failed W7(i) case-(A) expectation leave the pre-registered set incomplete. Once SV-5 and SV-6 are fixed, the remaining evidence would support numerically verified, with the error estimate documented as indicative (SV-8) |

**Benchmark validated: not recommended for any capability.** No published experimental or
measured structural data were reproduced. [ASM-B8.3] Example Problem 1 is a printed worked
example of the Bredt–Batho formulas, counted under numerical verification (§1.7). A
benchmark needs measured deflections, strains or a measured wing-box mass with a stated load
case and geometry.

**Not applicable.** Solid sections, open I-sections, open-section shear centres and St Venant
solid-section torsion are outside the module's scope (§1.3) and were not tested.
