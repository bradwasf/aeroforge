# Cross-validation report — AVL 3.52 ↔ AeroSandbox VLM, XFOIL 6.99 ↔ NeuralFoil 0.3.3 (T13)

Status (revised after independent verification, defect D5 of
validation/reports/avl-xfoil-verification.md):
- **AVL ↔ AeroSandbox: 1 of 26 asserted comparisons fails** the pre-registered rule: tapered
  wing Cl_p (3.4 % vs 3 %), an AeroSandbox discretisation error (§1.2a item 2). CL_δf failed
  (10.3 % vs 10 %) until #62: the cause was this study's AeroSandbox deflection, which rotated
  the camber about a streamwise axis instead of the swept hinge line; with the hinge-axis
  deflection it passes at 1.6 % (§1.2a item 3). §1.2a also analyses wing + tail CL_α, which
  failed (2.6 % vs 2 %) until #20's final adapter was merged. 18 pass with both codes
  converged at the finest lattice, and 7 are **inconclusive**: within tolerance, but at least
  one code is not converged there.
- An earlier version of this report said "all asserted comparisons pass". That relied on an
  allowance (tolerance + both codes' discretisation uncertainty) chosen after a first look at
  the results. The allowance has been removed. The failures are strict xfails in
  tests/test_cross_avl_asb.py, each with its analysis.
- **Regenerated on branch fix/avl-xfoil-accuracy (#62 round 2, 2026-12-12).** Every value and
  verdict is identical to the previous committed results. Only wall times and load averages
  changed. The asb.vlm default is unchanged. The count stays **18 pass, 7 inconclusive, 1 fail of 26**. The one failure,
  tapered Cl_p, has a new isolating experiment (§1.2a item 2). The 17 / 7 / 2 in
  avl-xfoil-verification.md §25 is the earlier state at 1d6e129 (the #34 merge), before #62
  fixed CL_δf (see §26 there).
- **Regenerated on branch fix/asb-hinge-deflection (#81, 2026-12-12).** Only AeroSandbox
  control rows changed; AVL, XFOIL, NeuralFoil and every non-control AeroSandbox value are
  unchanged and every verdict is unchanged. Two harness corrections, in tests/cross_aero.py:
  - The streamwise camber rotation is now the product's `_asb.streamwise_deflection`,
    δ_s = atan2(cos Λ_h sin δ, cos δ). This is the angle of the deflected flap's section, not
    the trailing-edge drop angle atan(cos Λ_h sin δ) that #62 used. The two agree to first
    order; at the harness's ±1° they differ by a factor 1/cos 1° = 1.000152, which moved every
    control derivative by 1.5e-4, also on unswept hinges. cos Λ_h now comes from
    AeroSandbox's twisted hinge points; it differed from AVL's untwisted ones by 1.7e-4 on the
    tapered flap.
  - Defect fixed. From #62, cos Λ_h was evaluated on every subdivided strip. Strips of one
    panel then got deflections differing in the last digits (up to 14 distinct values on the
    fin at L4). `_rebuild` treated each as a change of deflection and inserted interior sliver
    strips, so the deflected lattice differed from the protocol's. One value per original
    panel (as the product's `apply_controls` uses) removes them. Most of the change comes
    from this.
  - Changes at L1 / L2 / L4: tapered CL_δf 1.0982 / 1.2252 / 1.2415 → 1.1084 / 1.2409 / 1.2486
    (|E| 0.0122 → 0.0193, tol 0.123, pass); wing + tail Cn_δr −0.09233 / −0.09627 / −0.09779 →
    −0.09371 / −0.09719 / −0.09836 (pass); wing + tail Cl_δa L4 −0.35442 → −0.35482
    (inconclusive); the other control rows by ≤ 0.03 %.
- **Regenerated on branch fix/aero-geometry (#62, 2026-12-11).** Only control rows and three
  XFOIL sweeps changed: the AeroSandbox control deflection now acts about the hinge axis
  (tests/cross_aero.py `streamwise_deflection_deg`), and XFOIL's second retry recovers three
  points (§2.2). AVL, NeuralFoil and every non-control AeroSandbox value are unchanged.
  Tapered CL_δf: AeroSandbox L1/L2/L4 1.1726 / 1.3127 / 1.3556 → 1.0982 / 1.2252 / 1.2415
  (verdict fail → pass); wing + tail Cn_δr −0.10003 → −0.09779 at L4.
- **Regenerated at 1d6e129 after #20's final adapter merged** (AeroSandbox adapter v4,
  f9d9337). AVL, XFOIL and NeuralFoil values are unchanged; only AeroSandbox VLM values moved.
  Largest changes at L4:
  - wing + tail CL_α: 5.2456 → 5.1897 (−1.1 %); verdict fail → inconclusive (|E| 0.134 →
    0.0786, tol 0.102);
  - wing + tail x_np: 0.8357 → 0.8567 m (+2.5 %);
  - wing + tail Cm_α: −2.3196 → −2.3772 (+2.5 %, not asserted);
  - tapered Cm_α: −0.08078 → −0.07407 (−8.3 %, not asserted).
  Verdicts inconclusive → pass: tapered CL_α, Cm_q and x_np; wing + tail Cm_q. The control
  rows that change by more than 100 % are round-off around zero (|value| < 1e-14).
- **XFOIL ↔ NeuralFoil: all asserted comparisons pass** (tests/test_cross_xfoil_neuralfoil.py).

Every number below was produced by `uv run python validation/scripts/cross_validation_aero.py`
(last run 2026-12-11 on branch fix/aero-geometry, #62) and is stored in
`validation/results/cross-validation-aero.json`. The tables are
that script's output, pasted unedited. Machine: Apple M5 Pro (18 cores), macOS 27.2.1 arm64,
load average about 9.5 from other jobs during the last run (total wall time 37 s). Re-running after the
XFOIL coordinate normalisation (D2) and the AVL changes (D1, D3, RC1) reproduced every AVL,
AeroSandbox, XFOIL and NeuralFoil value of the previous run exactly. None of the comparison
fixtures has a −y single surface, a ventral fin, mirrored rudders, or coordinates that need
normalising.

Neither code was tuned to agree: each runs its documented defaults; only the lattice/panel
density varies. One **adapter bug** was found by this comparison and fixed (AVL COMPONENT
grouping, §1.4) — that changes how the geometry is described to AVL according to AVL's own
documentation, not a parameter of either method.

## 1. AVL vs AeroSandbox vortex-lattice method

### 1.1 Set-up
- Configurations (synthetic fixtures, tests/aero_canonical.py):
  - *rectangular*: AR 10, NACA 0012, outboard aileron (η 0.6–1, 25 % chord), reference point
    x = c/4.
  - *tapered_swept*: span 10 m, λ = 0.5, 25° LE sweep, 4° dihedral, −2° tip washout, NACA 2412,
    inboard flap (η 0.1–0.5, 25 % chord), reference at the MAC quarter chord.
  - *wing_tail*: tapered wing with 3° dihedral and outboard aileron, horizontal tail with
    full-span elevator (40 % chord), fin with full-span rudder (40 % chord); reference
    x = 0.25 m.
- Operating point: V = 30 m/s, α = 2°, β = 0, zero rates; AVL at Mach 0 (AeroSandbox's VLM is
  incompressible).
- Derivatives:
  - AVL's are analytic: its linearised solution sensitivities, mapped by the adapter to α, β
    and body rates p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V. They match central differences of AVL
    itself to 2e-8 (tests/test_solvers_avl.py).
  - AeroSandbox's come from the asb.vlm adapter's central differences: h = 1e-3 rad for
    angles and 1e-3 for the rates.
- Control derivatives in AeroSandbox: its VLM has no deflection model, so the deflection is
  applied as camber rotation aft of the hinge (`Airfoil.add_control_surface`), on
  pre-subdivided strips, with a sliver strip of 10 % width at each control edge. The
  derivative is the central difference over ±1°. Details are in the tests/cross_aero.py
  docstring.
- Lattices, refinement ratio 2:
  - AVL (per surface half, cosine spacing both ways): 4 × 12 (level 1), 8 × 24 (level 2),
    16 × 48 (level 4).
  - AeroSandbox (per cross-section panel, its default cosine spacing): 4 × 4, 8 × 8, 16 × 16.

### 1.2 Comparison rule
- E = ASB − AVL on the finest lattice. A quantity **passes the rule** when |E| ≤ tol. Nothing
  is added to the tolerance.
- Verdict (tests/cross_aero.py `compare`):
  - **fail**: |E| > tol;
  - **pass**: |E| ≤ tol and both codes converged at the finest level;
  - **inconclusive**: |E| ≤ tol, but at least one code is not converged there, so the
    agreement may be coincidental.
- "Converged" is the verifier's pre-registered criterion (E-XV, avl-xfoil-verification.md
  §1.2): the last change is ≤ tol/4, or 0.5 ≤ p ≤ 4 and the Richardson error is ≤ tol/2.
- "E extrapolated" (difference of the Richardson-extrapolated values, shown only when both
  codes have 0.5 ≤ p ≤ 4) is supplementary information. It never changes a verdict.
- The tolerances `tol` were fixed before the first run (tests/cross_aero.py `STAB_TOL`):
  - CL_α 2 %;
  - x_np 2 % c̄ (absolute);
  - Cl_p 3 %;
  - Cm_q 5 %;
  - Cl_β, Cn_β, Cn_r, CY_β 10 %;
  - primary control derivatives 10 %.
- The tolerance rationale (where the two methods differ) is in §1.3.
- **Disclosure:** the first version of this report passed a quantity when
  |E| ≤ tol + u_AVL + u_ASB, where u was each code's discretisation uncertainty. That
  allowance was decided *after* a first look at the level-1 and level-2 results. Under it,
  wing + tail CL_α passed by 3e-4. The verifier rejected it (D5), and it has been removed.
  The tolerance values themselves were never changed.
- Quantities smaller than 1e-3 are not asserted: zero by symmetry, adverse yaw Cn_δa, and
  rudder roll Cl_δr.

### rectangular (c̄ = 1 m; AVL vortices per level [96, 384, 1536])

| quantity | AVL L1 / L2 / L4 | ASB-VLM L1 / L2 / L4 | p AVL / ASB | E = ASB − AVL (L4) | tol | L4 converged AVL / ASB | E extrapolated | asserted | verdict |
|---|---|---|---|---|---|---|---|---|---|
| CL_alpha | 4.8286 / 4.831 / 4.8328 | 4.9851 / 4.9167 / 4.8763 | 0.51 / 0.76 | 0.0436 | 0.0967 | yes / no | -0.0182 | yes | inconclusive |
| Cl_p | -0.57695 / -0.57571 / -0.5749 | -0.61413 / -0.59744 / -0.58678 | 0.6 / 0.65 | -0.0119 | 0.0172 | yes / no | 0.00538 | yes | inconclusive |
| Cm_q | -0.73486 / -0.73518 / -0.73529 | -0.67902 / -0.72492 / -0.73502 | 1.6 / 2.2 | 0.000275 | 0.0368 | yes / yes | -0.00252 | yes | pass |
| x_np_struct | 0.24381 / 0.24379 / 0.24381 | 0.24532 / 0.24448 / 0.24411 | — / 1.1 | 0.000301 | 0.02 | yes / yes | — | yes | pass |
| CL | 0.16868 / 0.16877 / 0.16883 | 0.17415 / 0.17176 / 0.17035 | 0.52 / 0.76 | 0.00152 | — | — | -0.000636 | no | — |
| Cm_alpha | 0.02983 / 0.029949 / 0.029901 | 0.023298 / 0.027085 / 0.028705 | — / 1.2 | -0.0012 | — | — | — | no | — |
| Cl_delta_aileron | -0.28616 / -0.312 / -0.32544 | -0.30135 / -0.32414 / -0.33414 | 0.94 / 1.2 | -0.00869 | 0.0325 | yes / yes | -0.00191 | yes | pass |
| Cn_delta_aileron | -0.0041212 / -0.0044823 / -0.0046533 | -0.0044893 / -0.004726 / -0.0048192 | 1.1 / 1.3 | -0.000166 | 0.000465 | — | -7.26e-05 | no | — |

### tapered_swept (c̄ = 1.244 m; AVL vortices per level [96, 384, 1536])

| quantity | AVL L1 / L2 / L4 | ASB-VLM L1 / L2 / L4 | p AVL / ASB | E = ASB − AVL (L4) | tol | L4 converged AVL / ASB | E extrapolated | asserted | verdict |
|---|---|---|---|---|---|---|---|---|---|
| CL_alpha | 4.51 / 4.5225 / 4.5242 | 4.6385 / 4.5953 / 4.5707 | 2.9 / 0.81 | 0.0464 | 0.0905 | yes / yes | 0.0132 | yes | pass |
| Cl_p | -0.47836 / -0.47807 / -0.47791 | -0.51967 / -0.50314 / -0.49401 | 0.85 / 0.86 | -0.0161 | 0.0143 | yes / no | -0.005 | yes | FAIL |
| Cm_q | -1.8201 / -1.8108 / -1.8152 | -1.8711 / -1.8823 / -1.8731 | — / — | -0.0579 | 0.0908 | yes / yes | — | yes | pass |
| Cl_beta | -0.083191 / -0.083066 / -0.083125 | -0.081929 / -0.083716 / -0.084551 | — / 1.1 | -0.00143 | 0.00831 | yes / yes | — | yes | pass |
| Cn_beta | -0.0041186 / -0.0041064 / -0.0041065 | -0.0039333 / -0.0040252 / -0.0040677 | — / 1.1 | 3.88e-05 | 0.000411 | yes / yes | — | yes | pass |
| CY_beta | -0.016572 / -0.016435 / -0.01635 | -0.016576 / -0.016789 / -0.016876 | 0.7 / 1.3 | -0.000526 | 0.00164 | yes / yes | -0.000723 | yes | pass |
| x_np_struct | 1.3531 / 1.3546 / 1.3553 | 1.3788 / 1.3714 / 1.3675 | 1 / 0.93 | 0.0122 | 0.0249 | yes / yes | 0.00723 | yes | pass |
| CL | 0.26649 / 0.26456 / 0.26488 | 0.22694 / 0.24669 / 0.25611 | — / 1.1 | -0.00877 | — | — | — | no | — |
| Cm_alpha | -0.020792 / -0.026205 / -0.028892 | -0.11723 / -0.088783 / -0.074065 | 1 / 0.95 | -0.0452 | — | — | -0.0267 | no | — |
| CL_delta_flap | 1.0279 / 1.1682 / 1.2294 | 1.1084 / 1.2409 / 1.2486 | 1.2 / 4.1 | 0.0193 | 0.123 | yes / yes | — | yes | pass |
| Cm_delta_flap | -0.08814 / -0.086601 / -0.087459 | -0.052987 / -0.058615 / -0.089665 | — / -2.5 | -0.00221 | 0.00875 | yes / no | — | yes | inconclusive |

### wing_tail (c̄ = 1.323 m; AVL vortices per level [240, 960, 3840])

| quantity | AVL L1 / L2 / L4 | ASB-VLM L1 / L2 / L4 | p AVL / ASB | E = ASB − AVL (L4) | tol | L4 converged AVL / ASB | E extrapolated | asserted | verdict |
|---|---|---|---|---|---|---|---|---|---|
| CL_alpha | 5.0576 / 5.0857 / 5.1111 | 5.324 / 5.237 / 5.1897 | 0.14 / 0.88 | 0.0786 | 0.102 | yes / no | — | yes | inconclusive |
| Cl_p | -0.4932 / -0.49177 / -0.49183 | -0.53831 / -0.51841 / -0.50654 | — / 0.75 | -0.0147 | 0.0148 | yes / no | — | yes | inconclusive |
| Cm_q | -19.258 / -19.364 / -19.461 | -20.802 / -20.249 / -19.92 | 0.13 / 0.75 | -0.459 | 0.973 | yes / yes | — | yes | pass |
| Cl_beta | -0.054947 / -0.054235 / -0.054079 | -0.057947 / -0.055719 / -0.0545 | 2.2 / 0.87 | -0.000421 | 0.00541 | yes / yes | 0.00101 | yes | pass |
| Cn_beta | 0.11953 / 0.11909 / 0.11915 | 0.12671 / 0.12258 / 0.12086 | — / 1.3 | 0.00172 | 0.0119 | yes / yes | — | yes | pass |
| Cn_r | -0.12398 / -0.12424 / -0.12457 | -0.13183 / -0.12792 / -0.12624 | -0.38 / 1.2 | -0.00167 | 0.0125 | yes / yes | — | yes | pass |
| CY_beta | -0.27701 / -0.27602 / -0.27612 | -0.29197 / -0.28301 / -0.27928 | — / 1.3 | -0.00316 | 0.0276 | yes / yes | — | yes | pass |
| x_np_struct | 0.79791 / 0.81781 / 0.83593 | 0.87145 / 0.86103 / 0.85666 | 0.14 / 1.3 | 0.0207 | 0.0265 | no / yes | — | yes | inconclusive |
| CL | 0.33674 / 0.33623 / 0.3382 | 0.31396 / 0.32936 / 0.33666 | — / 1.1 | -0.00153 | — | — | — | no | — |
| Cm_alpha | -2.092 / -2.1803 / -2.2612 | -2.4979 / -2.4161 / -2.3772 | 0.12 / 1.1 | -0.116 | — | — | — | no | — |
| CL_delta_elevator | 0.56722 / 0.60568 / 0.6247 | 0.60708 / 0.63268 / 0.64238 | 1 / 1.4 | 0.0177 | 0.0625 | yes / yes | 0.00498 | yes | pass |
| Cm_delta_elevator | -1.8569 / -1.9798 / -2.0396 | -1.9799 / -2.0645 / -2.0942 | 1 / 1.5 | -0.0546 | 0.204 | yes / yes | -0.0139 | yes | pass |
| Cl_delta_aileron | -0.29266 / -0.32109 / -0.33755 | -0.31982 / -0.34359 / -0.35482 | 0.79 / 1.1 | -0.0173 | 0.0338 | no / yes | -0.00465 | yes | inconclusive |
| Cn_delta_aileron | 0.00060031 / -0.0022073 / -0.0035649 | -0.0060178 / -0.0055426 / -0.0049138 | 1 / -0.4 | -0.00135 | 0.000356 | — | — | no | — |
| Cl_delta_rudder | 0.010553 / 0.011269 / 0.011614 | 0.012134 / 0.012296 / 0.012241 | 1.1 / — | 0.000626 | 0.00116 | — | — | no | — |
| Cn_delta_rudder | -0.085816 / -0.093011 / -0.096071 | -0.093712 / -0.097193 / -0.098358 | 1.2 / 1.6 | -0.00229 | 0.00961 | yes / yes | -0.00061 | yes | pass |

### 1.2a Failures under the pre-registered rule (analysis)
1. **wing_tail CL_α** (history: this failed until #20's final adapter was merged; it is now
   *inconclusive*, |E| = 0.0786 ≤ tol 0.102, AeroSandbox L1/L2/L4 5.324 / 5.237 / 5.190). The
   analysis below is of the earlier run: |E| = 0.134 > tol 0.102 (2.6 % vs 2 %).
   - AVL's level-4 value (5.111) is still drifting with the lattice (p = 0.14) because of its
     inter-component vortex core (§1.3 item 3). Its lattice-independent limit, measured with a
     1e-4 core (`options["vortex_core"] = (0, 1e-4)`, Mach 0), is 5.131 / 5.132 / 5.131 at
     levels 1/2/4.
   - **Corrected (round-2 defect D11).** This report first said "AeroSandbox converges
     (p = 1.9) to 5.239 extrapolated". A finer level refutes that: the round-2 verifier's L8
     gives 5.20474 (avl-xfoil-verification.md §14.2 R2-6, tests/verify_avl_xfoil_r2_crossval.py).
     The increments L2 → L4 → L8 are −0.019 and −0.041, so they grow (observed order −1.1).
     AeroSandbox does **not** converge at the finest level on this cambered configuration,
     and the 5.239 extrapolation is withdrawn.
   - Against the core-free AVL value (5.131), the gap is 2.2 % at L4 and 1.43 % at L8. About
     0.4 percentage points of the original 2.6 % come from AVL's core.
   - **Attribution (verifier R2-6).** The remaining gap is AeroSandbox's unconverged
     discretisation of the cambered wing, not a method difference between the two codes:
     - With the wing changed to NACA 0012 (uncambered), AeroSandbox converges smoothly (p 0.84
       over L1–L8). Its extrapolated limit, 5.13100, is **within 0.13 %** of AVL core-free
       (5.13772); the gap at L8 is +0.55 %.
     - On cambered wings, AeroSandbox's VLM does not converge under chordwise refinement and
       becomes singular at fine lattices (defect D12, feat/adapters-aero domain). On a NACA
       2412 rectangle, CL drifts 0.313 → 0.3437 (n 6 → 24 per direction) and then jumps to
       628.7–8844 at n 26–32. Chordwise 4 → 32 at spanwise 4 moves CL from 0.292 to 0.339,
       against < 1 % uncambered.
     - Ruled out (each moves the gap by < 50 % of it): tail height and wake (tail +3 m: gap
       2.5 %), the fin (no effect), AVL's core (0.4 pp).
   - Consequence: cambered-wing AVL ↔ AeroSandbox verdicts in this report are not evidence
     either way until D12 is resolved. Neither code is compared with experiment.
   - D12 after #20's final adapter (measured 2026-12-11 at the merge): the fine-lattice
     singularity is gone (NACA 2412 rectangle: CL 0.3247 / 0.3276 / 0.3285 at 16 / 26 / 32 per
     direction), and results carry the flag `asb.vlm_camber_discretisation`. Chordwise
     convergence is still first order (CL 0.3008 / 0.3221 / 0.3326 / 0.3378 at 4 / 8 / 16 /
     32 chordwise, spanwise 4; 16 → 32 changes 1.6 %, uncambered 0.00 %), so D12 is only
     partly resolved and its strict xfail stays.
2. **tapered_swept Cl_p**: |E| = 0.0161 > tol 0.0143 (3.4 % vs 3 %). AVL is converged
   (−0.4779). AeroSandbox is still converging from the more-damped side at p = 0.85, and its
   extrapolated value differs from AVL's by 0.0049 (1.0 %). The failure is at the finest
   lattice of the protocol, not evidence of a method difference beyond the tolerance.
   - **Root cause confirmed (#62, `validation/scripts/aero62_clp_l8.py`).** One level finer
     (L8, 32 × 32 per section) AeroSandbox gives −0.49025 (L1/L2/L4/L8 −0.51967 / −0.50314 /
     −0.49401 / −0.49025), |E| 0.0123 ≤ tol 0.0143. Its Richardson limit from L2/L4/L8
     (p 1.28) is −0.4876, 2.0 % from AVL. AVL cannot run L8 (6144 vortices > NVMAX 5000), so
     the protocol stops at L4. The difference is AeroSandbox's discretisation; the strict xfail
     stays (the rule is applied at L4) and a slow test pins the L8 evidence
     (`test_tapered_cl_p_failure_is_aerosandbox_discretisation`).
   - **Which direction (#62 round 2, `validation/scripts/aero62r2_clp_direction.py` →
     `validation/reports/aero62r2-clp-direction.json`; protocol pre-registered in 8bd1ddb §3).**
     The experiment starts from the L4 lattice (16 × 16 per section panel) and refines one
     direction at a time:
     - chordwise only (32, 64): Cl_p moves by 9e-5 in total (−0.49401 → −0.49410);
     - spanwise only (32, 64): −0.49401 → −0.49020 → −0.48907, observed order 1.75; |E| at
       16 × 64 is 0.0112, within the 0.0143 tolerance;
     - (The JSON also records a camber-rule check made with an opt-in option that was removed
       after review, because its camber slope was faulty at fine chordwise resolution. That
       check is not used here.)

     So the failure is AeroSandbox's spanwise discretisation of the swept, tapered wing, not
     its chordwise lattice. AeroSandbox's spanwise-converged
     value (Richardson from 16 / 32 / 64) is −0.4886, 2.2 % from AVL, inside the 3 %
     tolerance.
3. **tapered_swept CL_δf** (resolved by #62): |E| was 0.126 > tol 0.123 (10.3 % vs 10 %).
   Both codes converged at first order (p = 1.2 / 1.7), and the extrapolated values still
   differed by 0.098 (8 %).
   - **Root cause: a convention mismatch in this study's harness, not a method difference.**
     AVL and docs/conventions.md rotate a control about its hinge axis. The AeroSandbox
     emulation rotated the camber line in the streamwise section by δ. About a swept hinge
     with unit vector h, a rotation δ gives the streamwise section a flap angle
     δ_s = atan2(cos Λ_h sin δ, cos δ), cos Λ_h = √(1 − h_x²) for an untwisted surface
     (derivation in docs/conventions.md, "Hinge-axis deflection in streamwise-section
     methods"; #62 used atan(√(1 − h_x²) · sin δ), equal to first order, corrected by #81).
   - Check, with AVL alone (`validation/scripts/aero62_flap_hinge.py`): AVL's CL_δf with
     its hinge vector replaced by the streamwise-perpendicular (0, cos Γ, sin Γ) is 1.0886 /
     1.2372 / 1.3020 at L1/L2/L4. The hinge-line values (1.0279 / 1.1682 / 1.2294) divided by
     these give 0.94421 at every level. √(1 − h_x²) for the flap's hinge line
     (h = [0.3265, 0.9429, 0.0659]) is 0.94519, a 0.1 % match.
   - With the harness converting δ to the streamwise deflection, AeroSandbox L4 is 1.2486
     against AVL 1.2294: |E| 0.0193 (1.6 %), pass. The strict xfail is removed. (#62 reported
     1.2415 and 1.0 %, with the interior-sliver defect fixed in #81; see the status notes.)

### 1.3 Method differences that explain the residual gaps
1. **Camber, incidence and deflection.**
   - AVL lays every lattice out flat along the chord line. Camber (NACA mean-line slope),
     section incidence and control deflection only rotate the panel normals in the
     flow-tangency condition (avl_doc).
   - AeroSandbox meshes the displaced camber surface: twist rotates the section about the LE,
     and camber and the emulated deflection move the panels.
   - The two treatments agree to first order in the angles, but that does not make the
     cambered-wing differences a first-order-equivalent offset (corrected, round-2 defect
     D11). On cambered wings AeroSandbox's displaced camber-surface lattice does not converge
     under refinement (D12; §1.2a item 1), so its cambered-wing CL and CL_α carry an
     unconverged discretisation error of a few percent. With an uncambered wing the two
     codes agree within 0.13 % in the limit (wing_tail CL_α, §1.2a). The tapered wing's CL
     at α = 2° differs by −0.0097 and CL_α by 1.1 %; these numbers include that AeroSandbox
     discretisation error and are not a measure of the method difference.
   - It also contributes to the control-derivative differences (3–10 %): the camber rotation
     of a 12 % thick section about the hinge is not identical to AVL's thin-plate normal
     rotation.
2. **Spanwise lattice.**
   - AVL distributes its spanwise strips over the whole surface (cosine).
   - AeroSandbox subdivides *each* cross-section panel with its own cosine spacing. Sections
     inserted at control boundaries (tapered wing: η = 0.1 and 0.5) therefore produce very
     narrow strips next to wide ones.
   - Its convergence is then irregular: tapered-wing CL_α 4.700 → 4.761 → 4.575, and Cm_α
     changes sign between levels. AeroSandbox's numerical uncertainty is the largest term in
     several allowances (tapered CL_α, x_np, Cm_δf).
   - The rectangular wing, without inserted sections, converges monotonically with observed
     order 0.65–2.2.
3. **Finite vortex cores between components (AVL).**
   - AVL applies a finite-core model (radius 2 × strip width by default, `VRCOREW`) to the
     influence of one component's vortices on another component's control points.
   - On *wing_tail* the wing and tail are separate components. Refining the wing lattice
     shrinks the cores and strengthens the wing downwash felt at the tail.
   - As a result AVL's x_np moves aft by ≈ 0.018 m per level (0.798 → 0.818 → 0.836 m,
     p ≈ 0.14: far from asymptotic). CL_α and Cm_q drift by 0.5 % per level.
   - With a near-zero core (`vortex_core = (0, 1e-4)`), the same three lattices give x_np
     0.8496 / 0.8499 / 0.8499 m, CL_α 5.131 / 5.132 / 5.131 and Cm_q −19.53 / −19.53 /
     −19.53. The drift is therefore the lattice-scaled core regularisation, which vanishes as
     the strips shrink; the loading itself is resolved at level 1. The verifier's spanwise
     refinement (x_np → 0.849 m at 192 wing strips, avl-xfoil-verification.md §4.2) agrees.
   - AeroSandbox has no core between surfaces (core radius 1e-8 m). Its x_np is not
     monotone (0.870 → 0.853 → 0.836 m). The two met at level 4 (E = −0.0002 m) by
     coincidence; the verdict is inconclusive. Against the core-free AVL limit, the
     AeroSandbox level-4 value is 0.014 m (1.1 % c̄) forward, within the 2 % c̄ tolerance, but
     AeroSandbox is not converged.
   - This is documented AVL behaviour (avl_doc COMPONENT: "check the effects of core radius
     on the solution"). AVL's defaults were not changed. The adapter now reports the drift: a
     lattice-refinement study flags x_np, CL_α and Cm_q as unconverged on such
     configurations (docs/modules/avl-xfoil.md), and `options["vortex_core"]` lets the user
     check the sensitivity.
4. **Rate derivatives.**
   - Both codes include the rotational velocity in the flow-tangency condition with trailing
     legs along x.
   - AeroSandbox converges from the "more damped" side (Cl_p −0.614 → −0.587 on the
     rectangular wing). AVL is within 0.4 % of its fine value already at level 1.
5. **Lift-curve slope.** AeroSandbox converges to AVL from above on all three configurations.
   At level 4 the differences are 0.9 % (rectangular), 1.0 % (tapered) and 1.5 % (wing_tail,
   inconclusive since #20's final adapter; it was 2.6 % and a failure before: §1.2a, attributed
   to AeroSandbox's unconverged cambered lattice, D11/D12).

### 1.4 Adapter finding: AVL COMPONENT grouping
- **Before the fix**, the adapter gave every surface its own `COMPONENT`. AVL then applied
  its finite core across the fin–horizontal-tail junction, and the fin's side force was
  lattice-dependent. Tail-only check (fin + htail, scratch run):
  - AVL CY_β = −2.348 / −2.496 / −2.640 at levels 1/2/4, still changing ~6 % per level;
  - AeroSandbox −3.379 / −3.289 / −3.254, converging.
- avl_doc states that the horizontal and vertical surfaces of a tail form one component.
- **After the fix**, the adapter groups surfaces whose root or tip chord lies on another
  surface (`junction_components`). AVL then gives −3.207 / −3.227 / −3.225, mesh-converged
  and within 1 % of AeroSandbox's level-4 value.
- Pinned by `test_avl_tail_component_makes_fin_lift_mesh_converged` and
  `test_tail_surfaces_share_an_avl_component`.
- With the fix, AVL's lateral-directional derivatives of *wing_tail* (CY_β, Cn_β, Cn_r,
  Cn_δr) agree with AeroSandbox to 1–4 %.

### 1.5 Dropped check (reported, not hidden)
- A check that "the change between levels 2 and 4 does not exceed the change between levels 1
  and 2" was written before running. It failed twice:
  - AeroSandbox tapered CL_α, non-monotone (§1.3 item 2);
  - AVL *wing_tail* Cn_r, which changes by 2.6e-4 then 3.4e-4 (0.2–0.3 % of the value).
- The first failure is real behaviour and is reported in §1.3. This report originally
  called the second failure a sign that "the criterion is ill-posed for quantities already
  converged to 0.3 %". The verifier showed that this was wrong (avl-xfoil-verification.md
  §6.2): AVL's Cn_r drifts for the same reason as x_np and CL_α (inter-component core, AVL
  p < 0.5). The check was removed rather than loosened, and nothing replaced it until
  verification; the full level-by-level values are in the tables above.
- Since verification, the convergence question is answered by the verifier's E-XV criterion
  (§1.2), fixed before it was run, and unconverged comparisons are reported as inconclusive.

## 2. XFOIL vs NeuralFoil

### 2.1 Set-up
- Airfoils: NACA 0012, 2412, 4412, 23012. Both codes get the same ordinates, generated by
  XFOIL's `NACA` routine (160 points). This avoids the UIUC-database copy of 23012 that
  `asb.Airfoil("naca23012")` would load; see licenses/data-and-models.md.
- Flow: Re 1e6, 3e6, 6e6; Mach 0; N_crit 9; free transition; α −6° … 20° in 0.5° steps.
- XFOIL: 160-node PPAR paneling. The sweep runs outward from 0° in both directions, with one
  retry pass for failed points. **Unconverged points are NaN** and excluded; they are listed
  in the table.
- NeuralFoil: model `xlarge` (adapter default).
- Metrics (tests/cross_aero.py `polar_metrics`):
  - cl_α and α_L0 from a linear fit over −2° … 4°;
  - cm_c/4 as the mean over the same range;
  - cd at cl = 0.2/0.4/0.6, interpolated on the attached branch;
  - cl_max as the maximum cl. `*` means the maximum is the last converged α, so XFOIL's
    peak was not resolved.
- Tolerances are 3 × NeuralFoil's published test-set MAE vs XFoil (cl 0.013, ln cd 0.024,
  cm 0.002; docs/modules/aero-adapters.md), propagated:
  - α_L0: ±0.356°;
  - cl_α: ±0.745 /rad (2·3·MAE over the 6° fit range);
  - cm_c/4: ±0.006;
  - cd: ±7.5 %.
- cl_max is **not asserted**: no published accuracy at stall, and XFOIL's own cl_max is its
  least reliable output.

| airfoil | Re | cl_α XF / NF [1/rad] | α_L0 XF / NF [°] | cm_c/4 XF / NF | cd@0.2 XF / NF | cd@0.4 XF / NF | cd@0.6 XF / NF | cl_max XF / NF (α°) | XFOIL unconverged α° | all checks |
|---|---|---|---|---|---|---|---|---|---|---|
| 0012 | 1e+06 | 6.124 / 6.157 | 0.00 / 0.02 | 0.0016 / 0.0016 | 0.005749 / 0.005847 | 0.007039 / 0.007071 | 0.008882 / 0.008963 | 1.389 (16) / 1.367 (15) | — | pass |
| 0012 | 3e+06 | 6.366 / 6.331 | 0.00 / 0.02 | 0.0003 / 0.0006 | 0.00531 / 0.005299 | 0.00598 / 0.006102 | 0.00713 / 0.007125 | 1.653 (18.5) / 1.528 (16) | — | pass |
| 0012 | 6e+06 | 6.451 / 6.415 | 0.00 / 0.02 | -0.0001 / 0.0003 | 0.00526 / 0.005291 | 0.005761 / 0.005848 | 0.006479 / 0.006439 | 1.792* (20) / 1.589 (16.5) | — | pass |
| 2412 | 1e+06 | 6.603 / 6.497 | -2.08 / -2.12 | -0.0527 / -0.0525 | 0.005765 / 0.00579 | 0.00559 / 0.005602 | 0.006381 / 0.006421 | 1.531 (16) / 1.490 (15) | 6 | pass |
| 2412 | 3e+06 | 6.325 / 6.302 | -2.18 / -2.20 | -0.0521 / -0.0525 | 0.005538 / 0.005554 | 0.00514 / 0.005166 | 0.005256 / 0.005342 | 1.763 (18.5) / 1.649 (16) | — | pass |
| 2412 | 6e+06 | 6.445 / 6.395 | -2.16 / -2.18 | -0.0530 / -0.0532 | 0.005326 / 0.005354 | 0.005112 / 0.005208 | 0.005365 / 0.005333 | 1.884 (19.5) / 1.715 (16) | — | pass |
| 4412 | 1e+06 | 6.325 / 6.281 | -4.29 / -4.33 | -0.1029 / -0.1030 | 0.007396 / 0.007409 | 0.007056 / 0.007096 | 0.005974 / 0.006014 | 1.627 (15) / 1.594 (14.5) | -1 | pass |
| 4412 | 3e+06 | 6.457 / 6.375 | -4.25 / -4.31 | -0.1045 / -0.1047 | 0.006197 / 0.006257 | 0.006082 / 0.006134 | 0.005945 / 0.005919 | 1.826 (18) / 1.739 (15.5) | 2.5 | pass |
| 4412 | 6e+06 | 6.488 / 6.436 | -4.25 / -4.30 | -0.1053 / -0.1056 | 0.005756 / 0.005786 | 0.005633 / 0.005645 | 0.005568 / 0.005573 | 1.938 (19) / 1.808 (15.5) | — | pass |
| 23012 | 1e+06 | 6.205 / 6.204 | -1.18 / -1.20 | -0.0083 / -0.0086 | 0.006271 / 0.006126 | 0.007275 / 0.007056 | 0.008195 / 0.008078 | 1.575 (16) / 1.523 (15) | 1, 19.5 | pass |
| 23012 | 3e+06 | 6.252 / 6.228 | -1.20 / -1.21 | -0.0098 / -0.0098 | 0.005892 / 0.005719 | 0.005726 / 0.005602 | 0.00618 / 0.006128 | 1.739 (18) / 1.622 (16) | — | pass |
| 23012 | 6e+06 | 6.403 / 6.359 | -1.19 / -1.20 | -0.0107 / -0.0108 | 0.005825 / 0.005847 | 0.005289 / 0.005248 | 0.005497 / 0.00548 | 1.836 (18.5) / 1.676 (16) | — | pass |

### 2.2 Findings
- **All 12 cases pass every asserted check**, with margins much larger than the tolerances:
  - cl_α within 1.6 % (largest: 2412 at 1e6, 6.603 vs 6.497);
  - α_L0 within 0.06°;
  - cm_c/4 within 0.0004;
  - cd within 3.0 % (largest: 23012 at 1e6, cd@0.4).
- **cl_max: NeuralFoil is systematically lower**, by 0.02–0.05 at Re 1e6 and 0.09–0.20 at
  Re 3e6–6e6. It also stalls 0.5–3.5° earlier.
  - This is consistent with NeuralFoil being trained on XFOIL data whose high-α points are
    the least consistent.
  - It is **not** evidence about which is closer to experiment; neither is validated against
    experiment here.
  - Use cl_max from either code with caution.
- XFOIL convergence failures in the attached range occurred at isolated points:
  - 2412 Re 1e6 at 6°; 2412 Re 3e6 at 1°; 4412 Re 1e6 at −1°; 4412 Re 3e6 at 2.5°;
    23012 Re 1e6 at 1°, 2°, 19.5°; 23012 Re 3e6 at −5°.
  - The retry pass, which approaches the point from a converged neighbour in 0.25° steps,
    did not recover them, so they were NaN.
  - **#62 (2026-12-11):** the second, 0.1° retry recovers 2412 Re 3e6 at 1°, 23012 Re 1e6 at
    2° and 23012 Re 3e6 at −5° (table above, regenerated). Every point that converged before
    is unchanged, except the fitted quantities of the sweeps that gained a point (23012 Re 1e6:
    cl_α 6.226 → 6.205, cm 0.0087 → 0.0083 in magnitude; 2412 Re 3e6: cd@0.4 0.005144 →
    0.00514). The remaining failures are typed (`nonconvergence`, `xfoil.not_converged`;
    docs/modules/avl-xfoil.md).
  - With XFOIL's own `NACA` keyword instead of the stored ordinates, the 2412 Re 3e6 sweep
    converges at every point. The stored 160-point ordinates, re-paneled, are slightly less
    smooth.
  - The adapter reports these points as failures, which is the required behaviour.

### 2.3 XFOIL paneling convergence (Re 3e6, α = 4°)
The columns are the PPAR node counts 80/160/320, with the observed order p.

| airfoil | cl (80/160/320) | p | cd (80/160/320) | p | cm (80/160/320) | p |
|---|---|---|---|---|---|---|
| 0012 | 0.4402 / 0.4424 / 0.4426 | 3.5 | 0.00606 / 0.00619 / 0.00623 | 1.7 | 0.0019 / 0.0014 / 0.0013 | 2.3 |
| 2412 | 0.678 / 0.6773 / 0.6768 | 0.49 | 0.00563 / 0.0057 / 0.00573 | 1.2 | -0.0497 / -0.0496 / -0.0495 | 1e-13 |
| 4412 | 0.9286 / 0.9277 / 0.9273 | 1.2 | 0.00549 / 0.00562 / 0.00564 | 2.7 | -0.1052 / -0.105 / -0.1049 | 1 |
| 23012 | 0.5679 / 0.5692 / 0.5696 | 1.7 | 0.00595 / 0.00609 / 0.00613 | 1.8 | -0.0077 / -0.008 / -0.0082 | 0.58 |

- Between 160 and 320 nodes, cl changes by ≤ 0.0005, cd by ≤ 0.7 % and cm by ≤ 0.0002.
  These are well inside 1/3 of the comparison tolerances
  (`test_xfoil_default_paneling_is_converged_for_the_comparison`).
- Several changes are at the polar-file resolution (cl, cm 1e-4; cd 1e-5), so the observed
  orders there are not meaningful. Example: the 2412 cm values differ by one unit in the last
  digit, giving p ≈ 0.
- Richardson error estimates where p is defined:
  - cl: 2e-5 (0012), 3.2e-4 (4412), 1.8e-4 (23012);
  - cd: 1.8e-5 (0012), 2.2e-5 (2412), 3.6e-6 (4412), 1.6e-5 (23012).

## 3. AVL lattice convergence (from §1)
- **Single wings** (rectangular, tapered): AVL is converged to ≤ 0.25 % at level 2 for CL_α,
  x_np, Cl_p and Cm_q. Its observed orders are irregular because the changes are tiny.
- **Control derivatives** converge more slowly, at first order (p ≈ 0.8–1.2):
  - Cl_δa: −0.286 → −0.312 → −0.325;
  - CL_δf: 1.028 → 1.168 → 1.229.
  - The hinge line falls between chordwise vortices. Use ≥ 12 chordwise vortices (the adapter
    default) and check control derivatives at 16 or more when they matter.
- **wing_tail**: see §1.3 item 3 (core-model drift).
- **Adapter default lattice** (12 × 24 cosine):
  - single wings within 0.2 % of level 4;
  - wing_tail, against the lattice-independent (core-free) limit, Mach 0: x_np 0.818 vs
    0.850 m (−0.031 m, −2.4 % c̄), CL_α −0.9 %, Cm_q −0.9 %. The earlier statement ("x_np
    −0.018 m, 1.4 % c̄") was measured against level 4, which is itself not converged.
- The adapter now runs a lattice study with every case and flags unconverged outputs
  (docs/modules/avl-xfoil.md, "Lattice convergence study"). This harness disables it
  (`convergence = False`) because it runs its own three-level study.

## 4. Measured runtimes (T13.5)
- **Builds** (this machine, `make -j8`): AVL 4–6 s, XFOIL 1.4–3 s. Times are wall clock under
  parallel-build load.
- **Benchmarks**: `benchmarks/avl_xfoil.py` measures CPU time and peak RSS per solver process
  via `getrusage(RUSAGE_CHILDREN)` in a fresh helper process, minimum of 3. Results are in
  `benchmarks/results/avl_xfoil-darwin-arm64.json`, measured with load average 14–30, so
  **not for system requirements** (hardware requirements are published only from unloaded benchmark runs).

| AVL vortices N | CPU 1 case [s] | CPU 10 cases [s] | peak RSS [MiB] | output per case [KiB] |
|---|---|---|---|---|
| 96 | 0.007 | 0.026 | 14 | 17 |
| 480 | 0.063 | 0.391 | 47 | 29 |
| 1200 | 0.440 | 2.545 | 149 | 42 |
| 2240 | 2.083 | 9.223 | 395 | 55 |
| 2880 | 3.495 | 15.075 | 604 | 67 |

| XFOIL nodes | CPU 1 point [s] | CPU 11 points [s] | CPU 31 points [s] | peak RSS [MiB] |
|---|---|---|---|---|
| 80 | 0.006 | 0.026 | 0.084 | 5.3 |
| 160 | 0.015 | 0.105 | 0.201 | 6.7 |
| 320 | 0.067 | 0.592 | 1.344 | 9.3 |
| 360 | 0.086 | 0.707 | 1.689 | 10.0 |

- **Cost models** in the adapter manifests (`aeroforge.solvers.aero.avl.COST_MODEL`,
  `xfoil.COST_MODEL`, for pre-run resource `estimate()`):
  - Non-negative least squares on relative error. The fitted terms are:
    - AVL: c₀ + M(aN² + bN³) + K·cN²;
    - XFOIL: c₀ + a·n³ + P(b·n² + c·n³).
  - Max fit error: CPU 22 % (AVL) and 29 % (XFOIL); memory 24 % and 6 %; disk 12 % and 7 %.
  - AVL memory grows ≈ 87 bytes·N² (≈ 2.2 GB at its N = 5000 array limit, extrapolated).
- **Cross-validation timings** (wall, level 4, this run):
  - AVL: 0.9 s (single wings), 8.9 s (wing_tail, N = 3840, with derivatives);
  - AeroSandbox VLM: 0.9–2.9 s;
  - XFOIL: 53-point viscous sweep 0.55 s on average;
  - NeuralFoil: same sweep 1.8 ms.

## 5. Limitations
- Neither comparison validates against experiment; both are code-to-code. NeuralFoil is a
  surrogate *of XFOIL*, so agreement there shows the adapters and harness are consistent, not
  that the physics is right.
- AeroSandbox control derivatives come from a camber emulation written for this study
  (tests/cross_aero.py); its own discretisation choices (10 % sliver, ±1° difference) are part
  of the comparison.
- The AVL–AeroSandbox comparison is at α = 2°, Mach 0 only.
- AVL's Mach dependence is checked only for its sign (tests/test_solvers_avl.py), not against
  another code.
- Windows: the build route (MSYS2/MinGW-w64) and the Windows branch of the subprocess runner
  are written and documented but **not yet exercised on Windows**.
