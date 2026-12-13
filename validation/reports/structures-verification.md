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

(Written after the checks were run.)
