# Validation report — aerodynamic solver adapters (T05)

Module: `aeroforge.solvers.aero` (docs/modules/aero-adapters.md). Status claimed:
**implemented** (analytic, invariance and cross-method checks pass; independent review pending).

Environment: macOS 27.2.1 arm64, CPython 3.13.7, aerosandbox 4.2.10, neuralfoil 0.3.3.
Measured values are copied from `uv run python validation/scripts/aero_adapters.py` (2026-12-10)
or, where marked "test", from assertions that compare to round-off. Tests:
`tests/test_solvers_{neuralfoil,vlm,asb3d,database,compare,translate}.py` — all pass
(`uv run pytest -q`: 174 passed, 0 skipped, with `--extra aero`).

Tolerances were fixed before the checks were run and are justified in the test source. Two
checks failed on first run and were **not** loosened: both exposed upstream AeroSandbox
behaviour, which is now documented and covered by exact characterisation tests (rows marked ⚠).

## NeuralFoil (2-D)
NeuralFoil is a viscous XFoil surrogate; thin-airfoil theory is only its leading-order
approximation, so those comparisons are consistency bands, not validation.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| NACA 0012 odd/even symmetry (cl, cm odd; cd even), Re 3e6 | exact symmetry | 1e-9 abs | max\|cl(α)+cl(−α)\| = 7.8e-16; \|cl(0)\| = 2.8e-16 |
| NACA 0012 cl_α, Re 6e6, M 0, `xxxlarge` | thin airfoil 2π /rad | ±10 % (O(t/c) thickness + BL) | 1.0296 × 2π |
| NACA 2412 α_L0 | thin airfoil (quadrature) −2.077° | ±25 % | −2.171° (+4.5 %) |
| NACA 2412 cm_c/4 (mean over −4…0°) | thin airfoil −0.0531 | ±25 % | −0.0519 (−2.2 %) |
| cl_α(M 0.3)/cl_α(0) | Prandtl–Glauert 1.0483 | ±5 % (Laitone higher-order term) | 1.0456 (−0.26 %) |
| ⚠ flap 5°, hinge 0.75c: Δcm_c/4 | thin-airfoil flap −0.0567 | characterisation: \|Δcm\| < 10 % of theory | +0.0007 → **flap cm increment not modelled** (AeroSandbox effective-α flap model) |
| Training-domain constant `NF_RE_RANGE` | recomputed from shipped npz: [311.6, 3.034e8] | 2.5 % (2-sig-fig rounding) | [3.1e2, 3.0e8] |
| `analysis_confidence` reported, in [0, 1] | — | — | 0.979–0.981 (NACA 0012, Re 6e6, ±2°) |

## VLM — elliptic wing, AR 8 (planar, straight ¼-chord, NACA 0012 camber = 0)
Mesh refinement doubles spanwise sections (cosine-clustered) and chordwise panels.

| Mesh (sections × chordwise) | Panels | CL_α [/rad] | e = CL²/(πAR·CD) | Wall per solve |
|---|---|---|---|---|
| 8 × 2 | 32 | 4.8769 | 1.0918 | 28 ms (incl. warm-up) |
| 16 × 4 | 128 | 4.8421 | 1.0448 | 5 ms |
| 32 × 8 | 512 | 4.8183 | 1.0228 | 26 ms |
| 64 × 16 | 2048 | 4.8042 | 1.0109 | 306 ms |
| Richardson (last three) | — | **4.7841**, observed order 0.76 | **0.9970**, observed order 0.89 | — |

Observed convergence is monotone and sub-linear (order 0.76–0.89), consistent with the
polygonal elliptic planform and the clipped tip chord (1e-3 c0) dominating the error.

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| Convergence monotone (both CL_α and e), observed order > 0.5 | — | — | yes; 0.76 / 0.89 |
| e (extrapolated) | lifting-line elliptic e = 1 | ±0.01 | 0.9970 |
| e (finest mesh) | 1 | ±0.02 | 1.0109 |
| CL_α (extrapolated) vs Helmbold 4.9058 | approximate formula | ±5 % | −2.5 % |
| CL_α (extrapolated) < lifting line 5.0265 | LL is the AR → ∞ limit | strict | 4.784 < 5.027 (−4.8 %) |
| Lifting-line limit, mesh 32×8: deviation from 2π/(1+2/AR) | decreasing with AR; ≤ 3 % at AR 32 | as stated | AR 4: −10.0 %, 8: −4.1 %, 16: −1.4 %, 32: −0.44 % |
| (same, vs Helmbold) | — | report only | AR 4: −2.9 %, 8: −1.8 %, 16: −0.74 %, 32: −0.26 % |
| CDi ∝ CL² (e at 2° vs 6°, 16×4) | linear theory | 0.5 % | test passes |
| Span loading cl·c vs √(1−η²), \|η\| < 0.9, 32×8, α 4° | elliptic loading | 0.03 of peak | test passes; mirror-symmetric to 1e-9 |

## AeroSandbox 3-D adapters — invariances and signs
Test aircraft: synthetic tapered wing (3° dihedral, NACA 2412), tail, fin (tests/aero_geometry.py).

| Check | Methods | Reference | Tolerance | Result |
|---|---|---|---|---|
| Planar symmetric wing, β = 0: CY = Cl = Cn = 0 | VLM, AB, LL | exact | 1e-10 abs | pass |
| β → −β: lateral flip, longitudinal equal | VLM, LL; AB with `include_wave_drag=False` | exact | 1e-9 | pass |
| ⚠ β → −β, AB default (Mach path on) | AB | exact symmetry expected | characterisation | ΔCL/CL = **6.0e-5** at M 0.118: mirrored sweep bug (see limitations) |
| p, r → −p, −r | VLM, AB (no Mach path) | exact | 1e-9 | pass |
| Reference moved Δx = 0.8 m: Cm, Cn transfer | VLM, LL | M2 = M1 + (r1−r2)×F | 1e-9 rel | pass |
| ⚠ same for AB | AB | rigid transfer fails by the induced-drag moment; corrected formula with −CDi sin α cos β, +CDi sin β | 1e-9 rel | pass (rigid formula off by > 1e-4: induced drag acts at the reference) |
| Geometry + reference translated together, with p, q, r ≠ 0 | VLM, AB | invariance | 1e-9 | pass (rates act about the reference) |
| Neutral point independent of reference (x_cg 0.25 vs 2.0 m) | VLM | exact with CN_α definition | 1e-4 c̄ | 0.8777317 vs 0.8777322 m |
| ⚠ AB NP shift for 1.75 m reference move, α 4° | AB | Δx·∂(CDi sin α)/∂α / CN_α = 14.334 mm | 1e-4 c̄ | 14.334 mm |
| Signs, CG ahead of NP: Cm_α < 0, CL_α > 0, Cn_β > 0, CY_β < 0, Cl_β < 0, Cl_p, Cm_q, Cn_r < 0; CG aft of NP → Cm_α > 0 | VLM, AB | stability theory | sign | pass |
| Fin increases Cn_β | VLM, AB | — | sign | pass |
| Central-difference step: \|D(h) − D(h/2)\| for CL_α, Cm_q | VLM, AB | O(h²) | 1e-3 rel | pass |
| Our CL, Cl, Cm, Cn, CY_wind, CD_wind = AeroSandbox keys (β = 6°) | all | same numbers | 1e-12 | pass; body CY ≠ wind CY |
| Control gains inferred from geometry | — | elevator, aileron +180/π; upward fin rudder −180/π | exact | pass |
| Cm_δe < 0, Cl_δa < 0, Cn_δr < 0, CY_δr > 0 (±5°) | AB, LL; canonical + native | conventions.md | sign | pass |
| VLM with a deflection | VLM | not modelled | must raise | raises `SolverInputError` |
| LiftingLine with rates | LL | rates ignored in circulation solve | must raise / NaN | raises; rate derivatives NaN |

Derivatives of the test aircraft at α = 2°, V = 40 m/s, reference x = 0.25 m (script output):

| | CL_α | Cm_α | CY_β | Cl_β | Cn_β | Cl_p | Cm_q | Cn_r | x_np [m] | Wall (11 solves) |
|---|---|---|---|---|---|---|---|---|---|---|
| VLM | 5.257 | −2.381 | −0.281 | −0.0552 | 0.1218 | −0.513 | −20.10 | −0.127 | 0.850 | 0.47 s |
| AeroBuildup | 5.771 | −3.628 | −0.218 | −0.0696 | 0.0848 | −0.693 | −19.33 | −0.083 | 1.081 | 0.21 s |
| LiftingLine | 5.542 | −2.646 | −0.284 | −0.0703 | 0.1199 | n/a | n/a | n/a | 0.882 | 0.58 s |

AeroBuildup's larger |Cm_α| and aft NP are consistent with its missing wing→tail downwash
(documented); its smaller Cn_β and Cn_r likewise reflect component-isolated modelling. These are
method differences, not verified against an external reference.

## Cross-method comparison (oracle-marked): rectangular wing AR 8, c = 1 m, NACA 0012, V 30 m/s (Re 2.05e6)
| Method | CL_α [/rad] | vs VLM | CL(4°) | CD(4°) | Wall per point |
|---|---|---|---|---|---|
| VLM (8×8 per panel) | 4.638 | — | 0.3232 | 0.00420 (induced only) | 24 ms |
| AeroBuildup | 4.960 | +6.9 % | 0.3457 | 0.01211 | 20 ms |
| LiftingLine | 4.939 | +6.5 % | 0.3399 | 0.01079 | 132 ms |
| Elliptic LL / Helmbold (AR 8) | 5.027 / 4.906 | | | | |

Tolerance (fixed in the test before running): |ΔCL_α| ≤ 12 % between methods (section-slope
differences up to ~±10 % plus lifting-line vs lifting-surface 2–5 %); viscous methods must have
CD > VLM CD. Both pass. This is a consistency check among three models in one package, not
validation against experiment.

## Aero table (aeroforge.aero_table/1)
| Check | Result |
|---|---|
| Structure per docs/contracts/aero-table.md (`validate_aero_table`), JSON round trip, key order | pass |
| Base entry = direct adapter run at the same (α, β, M) | 1e-12 rel, pass |
| δ = 0 increments exactly 0; dCm/dδe, dCl/dδa, dCn/dδr < 0; dCY/dδr > 0 | pass (native and canonical) |
| Base lateral antisymmetry in β (AB default, M ≤ 0.2) | 1e-3 rel bound (documented sideslip defect), pass |
| Damping Cm_q, Cl_p, Cn_r < 0 at all (α, M) | pass |
| Validity clipped to adapter domain and noted; LiftingLine tables without damping + note | pass |
| inputs_hash changes when the model changes | pass |

Build times, 9 α × 5 β × 2 M: VLM (damping, no controls) 8.6 s; AeroBuildup (+3 controls × 3 δ,
damping) 5.8 s; LiftingLine (+controls, no damping) 25.0 s.

## Canonical model translation (phase 2)
| Check | Result |
|---|---|
| Same geometry via canonical model and native AeroSandbox objects (VLM, AB; α 4°, β 3°, p, q, r ≠ 0) | identical to 1e-12 |
| η-range control surfaces: inserted sections at η cuts, LE/chord linear interpolation | 1e-12; surfaces on the right panels, hinge = 1 − chord_fraction |
| Twist sign (LE up adds lift) | pass |
| Reference defaults (main-wing S, b, c̄; MAC ¼-chord moment reference with warning) | exact |
| Named operating conditions: TAS, Mach (round trip 1e-12), ΔISA (lower q), fixed deflections | pass |

## Folded surfaces, near-vertical surfaces and D12 (#46, #62; 2026-12-11)
Details: docs/modules/aero-adapters.md, sections "Folded and near-vertical surfaces" and
"D12 panel-convergence study".

| Check | Result |
|---|---|
| Folded wing (sections y = 0, 4, 2), fold 0.01 c above, before the fix (`aero46_fold_asb.py`) | VLM CL −1.464, CD −0.148; LL CD −0.543; AB CL 0.696; in order 0.406 / 0.423 / 0.429; no fold flag |
| Exact fold, before the fix | `ZeroDivisionError` on all three |
| After: exact fold (N1g cases, both symmetries), every ASB path | `SolverInputError` naming the surface |
| After: fold 1e-12 / 1e-9 c (180° kink to round-off) | `SolverInputError` (was `ZeroDivisionError`) |
| After: fold 0.01 / 0.05 c | rejected; with `allow_uncored_overlap` flagged `asb.folded_surface_unverified` |
| Fold decision equals the AVL translation's (N1g, §22.2 hairpin, C-fold, 0.05 / 0.2 / 0.3 c) | 5 / 5 |
| Offset fins (y₀ 1 c) through 90° dihedral, asb.vlm and AVL | CL(90°) < 1e-9; CY, Cl at 89.9°, 89.99° equal 90° within 2e-3 / 1e-2; CL(89°) on the cos²Γ law within ×2 |
| V at y = 0 near 90°: existing rules | mirrored-pair flags (VLM ≥ 86.2°, LL ≥ 38.6°, AB ≥ 13.8°); AVL lattice study unconverged at 89°; band rejection 89.5–89.99°; in-plane single surface at 90° |
| asb.vlm V convergence, CL change per spanwise doubling at 128 (`aero46_vconv_asb.py`) | 75° +1.05 %, 80° +1.8 %, 85° +3.7 %, 89° −7.8 % (not flagged below 86.2°: reported) |
| D12 chordwise study (`aero62_d12_study.py`), NACA 2412, spanwise 16 | p ≈ 1; Richardson error 3.2 / 1.73 / 0.92 % at 16 / 32 / 64 |
| Default chordwise 64 instead of 10 | ×11 time, ×41 matrix memory (>16.9 GB in an existing study test): not adopted; D12 flag reports the needed refinement |

## Not verified / open
* No comparison with experiment or with an independent code (AVL is not installed; T13).
* Mach > 0.3, post-stall, ground effect, propeller slipstream: outside the verified domain.
* Upstream AeroSandbox behaviours ⚠ above are characterised, not fixed.
