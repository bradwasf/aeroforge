# Navion and Neely comparisons with experimental AVL corrections

This report records the earlier `--lattice-only` configuration. The
[later hybrid](navion-lateral.md) also includes wing-body interference
and an empirical fin response. The [current example](yaw-transfer.md) adds
two experimental yaw methods. See the [seven-wing refinement](neely-refinement.md)
for the subsequent slope convergence checks.

Local runs on 2026-12-14 used the reference build of AVL 3.52 on AeroForge 9ae2b3b0.
A later [accelerated build comparison](avl-speed.md) checks numerical agreement. See the
[method, sources and applicability](../../docs/modules/avl-corrections.md).
Neither Teper derivatives nor Neely lift measurements enter the prediction.
The original bands were retained. Model choices were investigated with the discrepancies
already known. The results on these cases are exploratory.

## Navion

The unmodified template matched 16 of 26. The corrected example matched **22 of 26**.
All prior agreements were retained. The denominator comprises 17 derivatives, eight
mode quantities and one trim angle. Cm_α̇ remains outside the quasi-steady model.
The weight identity is a separate arithmetic check.

The reference is Teper CR-96008 Section X, using the original sign and frame conversions
in [the slice](../../examples/navion_slice.py). For derivatives require the same sign and
absolute error ≤ max(25% of |Teper|, |Suit − Teper| where available). Suit TN D-6643
used a different flight condition. The modes use ±25% on frequency and roll inverse time,
±0.10 on damping (±0.05 phugoid) and same sign within a factor of three on spiral inverse
time. Trim tolerance is ±1°. The table shows absolute bands in the quantity's units.
Frequencies are rad/s, inverse times s⁻¹ and trim is radians.

| Quantity | Baseline | Corrected | Teper | Band | Corrected result |
|---|---:|---:|---:|---:|---|
| CL_α | 4.9191 | 4.8331 | 4.44 | 1.11 | agree |
| Cm_α | -0.98701 | -0.60469 | -0.683 | 0.17075 | new agreement |
| Cm_q | -12.877 | -12.805 | -9.96 | 8.14 | agree (Suit allowance) |
| CL_δe | 0.63222 | 0.48004 | 0.355 | 0.156 | new agreement (Suit allowance) |
| Cm_δe | -1.6425 | -1.2527 | -0.86972 | 0.55028 | new agreement (Suit allowance) |
| CY_β | -0.18604 | -0.22132 | -0.564 | 0.141 | disagree |
| Cl_β | -0.087201 | -0.087741 | -0.074 | 0.0185 | agree |
| Cn_β | 0.066367 | 0.084267 | 0.0701 | 0.017525 | agree |
| Cl_p | -0.42606 | -0.42144 | -0.41 | 0.1025 | agree |
| Cn_p | -0.024744 | -0.027337 | -0.0575 | 0.0175 | disagree |
| Cl_r | 0.12276 | 0.12463 | 0.107 | 0.02675 | agree |
| Cn_r | -0.087964 | -0.10724 | -0.125 | 0.035 | new agreement |
| Cl_δa | -0.18694 | -0.13446 | -0.1342 | 0.03355 | new agreement |
| Cn_δa | 0.012331 | 0.0084967 | 0.00346 | 0.000865 | disagree |
| CY_δr | 0.12545 | 0.11807 | 0.157 | 0.173 | agree |
| Cl_δr | 0.011662 | 0.010088 | 0.0118 | 0.0142 | agree |
| Cn_δr | -0.065599 | -0.061609 | -0.0717 | 0.017925 | agree |
| short-period ωn | 4.2226 | 3.6238 | 3.6083 | 0.90207 | agree |
| short-period ζ | 0.58256 | 0.67141 | 0.6957 | 0.1 | new agreement |
| phugoid ωn | 0.21973 | 0.20037 | 0.2137 | 0.053425 | agree |
| phugoid ζ | 0.045641 | 0.04988 | 0.0801 | 0.05 | agree |
| Dutch-roll ωn | 2.2249 | 2.4785 | 2.385 | 0.59625 | agree |
| Dutch-roll ζ | 0.12628 | 0.14185 | 0.204 | 0.1 | agree |
| roll 1/T | 8.7836 | 8.6891 | 8.435 | 2.1088 | agree |
| spiral 1/T (−root) | -0.0026285 | -0.0049138 | 0.00876 | same sign, ×3 | disagree |
| α_trim (rad) | -0.0022876 | 0.0019552 | 0.010472 | 0.017453 | agree |

With a uniform ±25% derivative band and unchanged mode and trim criteria, the
baseline scores **15/26** and the corrected run **19/26**. Three corrected
derivatives rely on the extra allowance from Suit. Their magnitudes exceed
Teper's by 28.56% for Cm_q, 35.22% for CL_δe and 44.03% for Cm_δe.
Teper's Cm_δe is derived
from the dimensional M_δe in Table X-D. The two aileron derivatives reverse
Teper's sign and assume per-side deflection. The trim angle assumes a common datum.
Neither the deflection scale nor the reference line is unambiguous in Teper.

### Which changes matter

With only the section factors, flap effectiveness ratios and isolated fuselage
pitch, 20/26 agreed. The body contribution at zero incidence was +0.422907/rad.
The fin root extends aft of the horizontal tail. Grouping the shared part of their
chords into one AVL component brought Cn_r into band, from −0.087342 to −0.1072.
Using the measured R721 normal-force response on **all** controls brought CL_δe
from 0.54068 to 0.48004. The initial and refined solutions each scored 22/26.
This response transfers NACA 0009 data to other airfoils. No empirical Navion
control slope was used. The standard fixed-wing template remains unchanged.

The model underpredicts the magnitudes of side force in sideslip by 60.76%
and yaw from roll rate by 52.46%. It overpredicts yaw from aileron by 145.57%
and reverses the sign of spiral stability. Scaling aileron travel alone cannot resolve both control
derivatives. For a positive gain g the allowed interval is
[(|reference| − band)/|prediction|, (|reference| + band)/|prediction|]. With
the values above the roll and yaw intervals are disjoint.

### Spiral and pitch damping

The default corrected spiral root predicts divergence where Teper predicts decay.
Enabling AVL 3.52's optional on-surface trailing-leg forces changes the result.

| Setting | Cl_β per radian | Spiral 1/T in s⁻¹ | In band |
|---|---:|---:|---:|
| Standard, forces off | −0.087741 | −0.004914 | 22/26 |
| Sensitivity, forces on | −0.112508 | +0.006919 | 22/26 |
| Teper | −0.074 | +0.00876 | — |

The alternative gains spiral agreement and loses Cl_β. The adapter keeps AVL's
default. The command test checks one T toggle per mesh only for the opt-in.
The project-local AVL binary confirmed that the forces were included.

An [independent eigenvalue calculation](../../tests/test_navion_teper_modes.py)
uses the dimensional derivatives from X-D and X-E and the equations in Appendix C.
The roots reproduce the printed factors within first-order print rounding
(half the last digit of the reference plus absolute propagated input half-digits).
The characteristic constant is +0.420224. With the stable roll root and complex
Dutch-roll pair this implies a stable spiral root, calculated as −0.008758343 s⁻¹.
The separate X-G yaw-rate numerator verifies the factor convention on both signs.

| Quantity | Reconstructed | Printed | Absolute tolerance |
|---|---:|---:|---:|
| Short-period ζ | 0.695740 | 0.6957 | 4.079e−4 |
| Short-period ωn | 3.608379 | 3.6083 | 3.649e−3 |
| Phugoid ζ | 0.080131 | 0.0801 | 4.035e−4 |
| Phugoid ωn | 0.213749 | 0.2137 | 3.363e−4 |
| Spiral 1/T | 0.008758 | 0.00876 | 5.190e−5 |
| Roll 1/T | 8.434550 | 8.435 | 1.161e−3 |
| Dutch-roll ζ | 0.204082 | 0.204 | 5.936e−4 |
| Dutch-roll ωn | 2.385055 | 2.385 | 8.796e−4 |
| Yaw numerator A_r | −0.221800 | −0.2218 | 1.000e−4 |
| 1/T_r1 | −1.252872 | −1.253 | 3.035e−3 |
| 1/T_r2 | 1.543092 | 1.543 | 3.171e−3 |
| 1/T_r3 | 54.076644 | 54.071 | 1.877e−2 |

Removing M_ẇ from Teper's own equations reduces short-period ζ to 0.570069.
The damping ratio changes by a factor of 0.819371 versus 0.818560 from the
two-state approximation (2% limit). The frequency ratio is 0.999861 versus 1
(1% limit). The slice omits this term. Its stronger pitch-rate damping can
compensate for the omission, so the ζ agreement does not validate Cm_q.

### Navion mesh sensitivity

The saved 16 × 32 trim replay matched all 17 derivatives, CL and Cm exactly
(tolerance 5.684e−12 × max(1, |reference|) for numerical replay). Refining
each direction by 50% separately retained the same 14 of 17 agreements.
Doubling either count needs 5120 vortices, above AVL 3.52's 5000 limit.
The table holds the baseline corrected incidence and elevator fixed.

| Grid | CY_β | Cn_p | Cn_δa | Derivatives with a flagged input |
|---|---:|---:|---:|---:|
| 16 × 32 | −0.2213214 | −0.0273372 | +0.0084967 | 12 |
| 24 × 32 | −0.2216170 | −0.0273493 | +0.0085511 | 12 |
| 16 × 48 | −0.2212852 | −0.0274267 | +0.0084792 | 10 |

No mesh passed the full lattice check. CY_β missed its band even though its
input passed the refinement check on all three grids. The fuselage pitch term
supplies no side force, yaw moment or fin interference. The solver retains
its original convergence warnings.

### Pipeline checks

| Check | Criterion | Measured |
|---|---|---|
| Iterated aerodynamic trim | absolute ΔCL and Cm ≤ 1e−8 | −7.618e−11, +5.531e−10, down from +4.699e−6 and +1.461e−4 before iteration |
| N1 independent NumPy complex-step linearization | maximum relative eigenvalue difference ≤ 1e−4 | 2.353e−11 longitudinal, 2.188e−11 lateral |
| N2 20 s from trim with no input | altitude drift ≤ 0.05 m, speed drift ≤ 0.001 m/s | 8.892e−13 m, 0.000e+00 m/s |
| N3 edit horizontal tail root chord to 4.3 ft | exact output equality with an empty project cache | 10 recomputed, mass and propulsion reused, all 12 matched |
| N4 repeatability | exact summary and regenerated report hash equality | both passed |
| Neutral point, A3 and A3-S | within 0.02 MAC of Suit 0.428 or Teper 0.449, in the wing's geometric MAC frame | 0.421100 at trim, 0.417092 from the sweep, both within Suit's band |

Mass is a single fixed item including inertia. The propulsion table uses engine and propeller
data. Neither depends on the edited chord. The graph has a separate AVL sweep for static
stability. The existing direct-AVL campaign still uses the original template because its
oracle runs an unmodified deck and separately investigates missing physics.

## Neely, NACA TN 1270

Table II smooth wings, original test Reynolds numbers, nominal Mach 0.15 (test Mach unknown),
12 × 24 per half and the existing linear fit. The criterion is ±10% per wing, with reduced
mean absolute relative error and magnitude of signed mean relative error across the seven.
Slopes are per degree. The isolated estimate inherits AVL's zero crossing and moment relation.
Only the CLAF column represents a second lattice solution.

| Wing | Measured | AVL | CLAF | Isolated estimate | AVL error | Isolated error |
|---|---:|---:|---:|---:|---:|---:|
| 2.5-10-44.20 | 0.086000 | 0.087872 | 0.084741 | 0.084693 | +2.176% | -1.519% |
| 2.5-12-44.24 | 0.087000 | 0.091142 | 0.086152 | 0.086673 | +4.760% | -0.376% |
| 2.5-8-44.16 | 0.082000 | 0.083284 | 0.081154 | 0.081093 | +1.566% | -1.106% |
| 2.5-8-44.24 | 0.079500 | 0.083219 | 0.079096 | 0.079477 | +4.678% | -0.028% |
| 3.5-10-44.18.4 | 0.085200 | 0.087935 | 0.085101 | 0.085007 | +3.210% | -0.227% |
| 3.5-12-44.22.1 | 0.087000 | 0.091274 | 0.087166 | 0.087309 | +4.913% | +0.355% |
| 3.5-8-44.14.7 | 0.081200 | 0.083275 | 0.081361 | 0.081285 | +2.555% | +0.104% |

    baseline: bias=+3.408% MAE=3.408% RMS=3.639% max=4.913%
    claf: bias=-0.529% MAE=0.641% RMS=0.802% max=1.463%
    isolated: bias=-0.400% MAE=0.531% RMS=0.743% max=1.519%

All three slope series passed 7/7. Direct CLAF also moved four zero-lift angles
outside ±0.5° and two moment slopes outside ±0.03. Its seven zero-lift moments stayed
within ±0.025. The unmodified deck passed all four criteria on all seven wings.
Consequently the isolated slope estimate is reported separately, and the default
solver and its published uncertainty ranges are unchanged. Neither lattice series
passed the full convergence check on any wing. Agreement with the tunnel does not
establish a numerical error bound.

### Sensitivity to panel count

Double the chordwise and spanwise counts separately, keeping the same test conditions,
fit and acceptance criteria. Each cell gives signed mean error / mean absolute error
relative to the tunnel measurements. The isolated estimate uses the baseline solution
on the same grid.

| Panels per half-wing | AVL | CLAF | Isolated estimate |
|---|---:|---:|---:|
| 12 × 24 | +3.408% / 3.408% | −0.529% / 0.641% | −0.400% / 0.531% |
| 24 × 24 | +3.413% / 3.413% | −0.528% / 0.641% | −0.396% / 0.529% |
| 12 × 48 | +3.396% / 3.396% | −0.540% / 0.644% | −0.411% / 0.534% |

Both refinements retained 7/7 slope agreements in every series. On each finer mesh
the isolated estimate stayed within all four bands on all wings. Direct CLAF still
missed four zero-lift angles and two moment slopes. Every wing on every mesh had
at least one flagged lift quantity (CL or CL_α) in both lattice solutions across
the angle sweep. The fitted slopes showed little sensitivity to these refinements,
but the isolated estimate inherits the raw solution's numerical uncertainty.

### Refining the fitted slope independently

[The directional study](../scripts/neely_refinement.py) fits lift over the
registered −4° to +6° window at Mach 0.15. At 24 × 48 it applies the existing
AVL indicator to 6, 12 and 24 chordwise panels at fixed span resolution, then
to 12, 24 and 48 spanwise strips at fixed chord resolution. Sum the indicators
so opposite signs cannot cancel. Separately, sum the absolute changes to two
finer grids held out of that estimate. Each sum must meet the adapter's
max(1% of the fitted slope, 1e−4 rad⁻¹) threshold.

The [follow-up study](neely-refinement.md) resolves both directional failures.
All seven fitted slopes pass for both methods using a common 20 × 120 grid,
nested uniform chord panels and additional independent refinements.

On the original grid (`--grid original`), **5 of 7** wings passed both checks.
All seven met the finer-grid change criterion. The table gives the isolated
estimate and signed changes relative to its 24 × 48 value.

| Wing | Slope, rad⁻¹ | Summed indicator | Change to 48 × 48 | Change to 24 × 96 |
|---|---:|---:|---:|---:|
| 2.5-10-44.20 | 4.85224639 | 0.02598% | +0.00165% | −0.00511% |
| 2.5-12-44.24 | 4.96570275 | unresolved | +0.00122% | −0.00444% |
| 2.5-8-44.16 | 4.64595079 | 0.02414% | +0.00234% | −0.00575% |
| 2.5-8-44.24 | 4.55337616 | 0.02169% | +0.00226% | −0.00563% |
| 3.5-10-44.18.4 | 4.87002003 | 0.02702% | +0.00228% | −0.00754% |
| 3.5-12-44.22.1 | 5.00195180 | 0.02766% | +0.00170% | −0.00665% |
| 3.5-8-44.14.7 | 4.65671603 | unresolved | +0.00317% | −0.00840% |

The observed spanwise order for 2.5-12-44.24 was 0.08904 and the chordwise
order for 3.5-8-44.14.7 was 0.29197. Both fall below the existing minimum
of 0.5 for monotone sequences. The original-grid replay therefore exits with status 1.
The full-sweep warnings stand. The individual refinements use 4608 vortices
each. A combined 48 × 96 grid would exceed the 5000-vortex limit.

### Unknown tunnel Mach

The same comparisons at both database Mach bounds hold Reynolds number fixed.
These three samples measure sensitivity. They do not bound all possible test errors.

| Mach | AVL mean absolute error | Isolated mean absolute error | Isolated bias | Isolated maximum absolute error |
|---|---:|---:|---:|---:|
| 0.06 | 2.648% | 1.140% | −1.140% | 2.262% |
| 0.15 | 3.408% | 0.531% | −0.400% | 1.519% |
| 0.25 | 5.080% | 1.228% | +1.228% | 2.089% |

All three slope methods stayed inside ±10% on every sampled case. Direct CLAF
still missed the same four zero-lift angles and two moment slopes at both bounds.
Its shift of the collocation points changes camber sampling and aerodynamic center.
Those effects also limit interpretation of the corrected Navion.

### Section interpolation

The synthetic untwisted, uncambered wing in
[`test_tapered_slope_interpolation_without_twist_or_camber`](../../tests/test_avl_corrections.py)
has c = f = 1 − 3t/4. With a single strip, the exact maximum relative
departure from linear f is 9/16. The adapter must reproduce it within
1e−12 relative and warn above 1%. At 32 uniform strips the analytic
upper bound is 4(3/128)². The observed maxima were 0.5625 with a warning
and 0.00200893 with 31 inserted sections and no warning. All seven
Navion deck hashes checked before and after this change matched exactly
(16 × 32, 4 × 8, 8 × 16, 16 × 16, 8 × 32, 24 × 32 and 16 × 48).
This tests the translation independently of AVL.

## Independent section check

Ladson, NASA TM-4074 Table I, smooth NACA 0012 at Mach 0.15. Include all
free-transition blocks at Re 3–9 million. Require lower absolute relative error
than 2π/β separately in each block. Fit a line with a free intercept at |α| ≤ 6°.
The reference slopes are per radian. Predictions are 6.355087 for 2π/β and
6.200804 for R824 with the same compressibility correction.

| Re, millions | Samples | Measured | Thin error | R824 error |
|---|---:|---:|---:|---:|
| 3.94 | 4 | 5.922080 | +7.312% | +4.707% |
| 5.97 | 5 | 6.120107 | +3.839% | +1.319% |
| 8.86 | 5 | 6.201201 | +2.482% | −0.006% |

All three improved. Mean absolute relative error fell from 4.544% to 2.010%.
The ±4° sensitivity fit (2, 3, 4 samples) gave 3.929% and 1.406% respectively.
This checks a single section thickness independently of the 1945 chart and the
Neely tests. It cannot establish finite-wing or aircraft accuracy.

## Reproduce

With the aero extra and the project-local AVL and XFOIL builds installed, use fresh
output directories. The example replaces its own project home in each directory.

```sh
uv run --no-sync python examples/navion_slice.py --baseline --out runs/navion-base
uv run --no-sync python examples/navion_slice.py --lattice-only --out runs/navion-corrected
uv run --no-sync python examples/navion_slice.py --trailing-leg-forces --out runs/navion-legs
uv run --no-sync python validation/scripts/navion_comparison.py runs/navion-base/summary.json runs/navion-corrected/summary.json runs/navion-legs/summary.json --out runs/navion.html
uv run --no-sync python validation/scripts/navion_refinement.py runs/navion-corrected/summary.json
uv run --no-sync python validation/scripts/avl_section_study.py --refine --mach-bounds
uv run --no-sync python validation/scripts/neely_refinement.py
uv run --no-sync python validation/scripts/section_holdout.py
uv run --no-sync pytest -s tests/test_avl_corrections.py tests/test_m2_navion_slice.py tests/test_navion_invalidation.py tests/test_navion_teper_modes.py
```
