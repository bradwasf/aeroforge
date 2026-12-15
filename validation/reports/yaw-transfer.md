# Navion yaw at the Teper condition

At 176 ft/s and sea level the revised example meets **25 of 26** original
bands without Shivers control data. The measured transfer brings aileron
yaw inside its band by only **0.0000272 per radian**. Both independent
readings pass, but the chart uncertainty crosses the boundary. This is
a data-assisted comparison at a single condition, with methods selected
after the misses were known.

| Run | Original rules | Teper-only sensitivity | Cn_p | Cn_δa /rad |
|---|---:|---:|---:|---:|
| Template, `--baseline` | 16/26 | 15/26 | −0.024744 | +0.012331 |
| Earlier hybrid, `--previous` | 24/26 | 21/26 | −0.026940 | +0.008503 |
| Revised lattice and wing roll response, `--unassisted` | 25/26 | 22/26 | −0.043179 | +0.008948 |
| Same with Shivers transfer | 26/26 | 23/26 | −0.043179 | +0.004298 |

All four runs used the same public model, local AVL 3.52 and original
[comparison rules](avl-corrections.md) on 2026-12-15. Neither the Teper
nor Suit targets enter the prediction. The denominator includes 17
derivatives, eight mode quantities and one trim angle. The trim force
identity is a separate check. The model omits Cm_α̇, which matters for
[short-period damping](navion-lateral.md). In both revised runs Cm_q,
CL_δe and Cm_δe pass only with the original allowance for disagreement
between Suit and Teper. At a different speed and loading Suit reports
a stronger elevator response. The comparisons do not identify which
source applies to a particular aircraft.

## Roll rate

The measured quantity for comparison is the stability-axis derivative
per unit pb/(2V). The reference is Teper −0.0575, with the original band
±0.0175 and a ±0.014375 Teper-only diagnostic. [The isolated-wing
model](roll-yaw.md) uses AVL lift and the ideal induced-polar limit of
Digital DATCOM. It retains AVL's tail and interaction increment at the
actual trim. Full standalone DATCOM with its own wing lift and drag
polar gives a different result, about −0.0191 at the previous incidence.
This approximation is conditional on the wing polar. The much closer
agreement with DATCOM supplied with AVL's actual wing polar, including
its non-unit suction factor, is documented in the component report.
The previous mesh with the substitution misses the stricter band by
0.000084. The new mesh clears that boundary by only 0.000054.

## Aileron control

See the [reference transformation](../../docs/modules/yaw-transfer.md)
and [digitization](../../data/reference/navion/shivers-aileron.json).
We used the solid, zero-flap curves in NASA TN D-5857 Fig. 26 and
matched loading using Fig. 12(a). The isolated wing CL of 0.45083024
corresponds to 0.46084869 on 180 ft² and an interpolated chart angle
of 2.78896°. The angle is a load index only. The axis transformation uses
the actual model trim angle, 0.128°. With the 1 ft vertical offset in
Fig. 2 and the common thrust-line assumption, Cn_δa is +0.00429785/rad.
Assuming equal reference heights instead gave +0.00426029/rad.

| Sensitivity at the same trim | Cn_δa /rad |
|---|---:|
| Original acceptance interval | +0.002595 to +0.004325 |
| Primary reading | +0.00429785 |
| Independent 300 dpi reading | +0.00399237 |
| Primary reading with both Fig. 26 ordinates varied by ±2 pixels | +0.00294181 to +0.00567916 |
| Alternative matching on whole-aircraft lift, Fig. 6(a) | +0.00538416 |

The reading interval uses the four corners of a ±2 pixel box at 2.25
pixels per PDF point, chosen from line thickness before the comparison.
It excludes uncertainties in lift, thrust, linkage and configuration.
At α = 4°, the ±42° control points in Fig. 18(a) yield ΔCn/ΔCl about
−21/437 = −0.0481 versus −10/219.5 = −0.0456 in Fig. 26. With ±2
pixels per endpoint, the first ratio lies between −25/433 and −17/441.
The second lies between −12/217.5 and −8/221.5. They overlap.

An independent reading at 300 dpi used major grid lines on the same
three charts without seeing the model predictions. In order of α = 0°,
4° and 8° it gave Fig. 12(a) CL = (0.248, 0.535, 0.805) at zero thrust
and (0.261, 0.571, 0.860) at T′c = 0.095. Fig. 26 gave Cnδa per degree
≈ (0, 0.000057, 0.000135) and Clδa ≈ (−0.001304, −0.001362, −0.001394).
The yaw trace overlaps zero at the first point. In Fig. 18(a) that
reading gave +0.000064 and −0.001358 per degree at 4° for the full-travel
secant. In the alternative Fig. 6(a) read, CL = (1184 − y)/709 at
y = (1080, 861, 652) in the 2× enlarged crop (360, 555, 625, 1170)
of PDF p. 20 rendered at 2.25 pixels per point.

The whole-aircraft choice was investigated first and misses. We prefer
wing loading because the untrimmed tunnel aircraft had a −5° tailplane
setting versus −3° in the model. The tunnel aircraft had 5.0 ft² per
aileron versus the model's 5.4 ft², differential travel, offset fin
and different speed and power. Fig. 26's large-travel response is a proxy
for a local derivative. A fresh measurement at small deflections and the
target flight condition would distinguish these effects.

## Discretization and cache

The mesh uses uniform chord spacing, Sspace −2, 44 strips on each
main-wing half and 20 on each tail half or fin, with CORE 0 0.0001.
The small core reduces spurious inter-component smoothing on refinement.
The [discrete control calibration](avl-lattice-flap.md) recomputes the
gain for the actual lattice. The fixed-trim replay reproduced all 17
saved derivatives and both trim coefficients with zero difference at
the original 5.684e−12 reproduction threshold.

| Chord panels | Wing strips | Tail strips | Vortices | Derivatives in band | Multilevel inputs flagged, by derivative |
|---:|---:|---:|---:|---:|---:|
| 16 | 44 | 20 | 2368 | 17/17 | 9 |
| 24 | 44 | 20 | 3552 | 17/17 | 8 |
| 16 | 66 | 30 | 3552 | 17/17 | unavailable |
| 32 | 44 | 20 | 4736 | 17/17 | 5 |
| 16 | 88 | 40 | 4736 | 17/17 | 8 |

All 17 direct changes under separate 1.5× and 2× chord and span
refinements stayed below max(1% of base magnitude, 1e−4). The largest
fraction of this limit was 0.2955 for Cl_β. The separate multilevel
indicator still reports unconverged quantities, including on coarse
lattices. The 66/30 counts cannot be quartered, so that run contributes
only direct changes. This does not certify convergence of the full sweep.

Repeating the same five grids with `--unassisted` gave 16/17 derivatives
in band on every grid. Cn_δa ranged from +0.0089124 to +0.0089481 per
radian. All 17 direct changes remained within the numerical tolerance.
The aileron-yaw discrepancy persists across the tested refinements.

### Directional checks of the final derivatives

For each derivative, add the **absolute** changes from separate chord and
span refinements at the same factor. Apply the same tolerance to this sum.
Separately evaluate the existing AVL `lattice_error` function in each
direction and add its two estimates. A missing order estimate that leaves
the error indeterminate fails the check. For the last row the estimator
targets the doubled mesh, so add both absolute changes back to estimate
the error at the base mesh. Keep the trim and all corrections fixed.

| Test on the assisted case | Within limit | Largest finite fraction of limit |
|---|---:|---:|
| 1.5× changes added | 17/17 | 0.22706 |
| 2× changes added | 17/17 | 0.35268 |
| Quarter, half and base counts | 14/17 | 0.83375 |
| Half, base and doubled counts | 9/17 | 0.76743 |

The first sequence left CL_α, Cn_p and Cl_δa unresolved. The second left
CL_α, Cm_δe, Cl_p, Cl_r, Cl_δa, Cn_δa, CY_δr and Cn_δr unresolved.
All failures were indeterminate estimates. For example, on the second
sequence CL_α had observed orders −0.447 chordwise and −1.433 spanwise.
The changes are small but increase in magnitude. Neither the direct
checks nor the final-quantity estimates override AVL's input warnings.

### Cache behaviour

The 4.3 ft tail-root edit reran the ten dependent nodes and reused mass
and propulsion. [The regression tests](../../tests/test_m2_navion_slice.py)
compare the edited outputs with an empty cache. [Settings checks](../../tests/test_navion_invalidation.py)
also change one measured coefficient and verify that only derivatives,
dynamics and simulation invalidate.

## Reproduce

Run from the project root with the local AVL build and the project Python environment.

```sh
python examples/navion_slice.py --baseline --out runs/base
python examples/navion_slice.py --previous --out runs/old
python examples/navion_slice.py --unassisted --out runs/unassisted
python examples/navion_slice.py --out runs/assisted
python validation/scripts/navion_refinement.py runs/assisted/summary.json --json runs/refinement.json
python validation/scripts/navion_yaw_sensitivity.py runs/assisted/summary.json runs/refinement.json
python validation/scripts/navion_comparison.py runs/base/summary.json runs/assisted/summary.json runs/unassisted/summary.json --out runs/comparison.html
```

To require both three-level estimates as well, append `--directional` to
the refinement command. It reports all unresolved derivatives and returns
status 1 on this case.

## Installed example check

On 2026-12-15, built the macOS arm64 wheel from the source distribution
and installed it offline into a fresh Python 3.13 environment with the
aerodynamics dependencies and a separate copy of AVL 3.52. Ran both
CLI examples in isolated Python with an audit hook rejecting socket
connections and reads from the checkout’s Python, data, examples and
development environment directories. Both produced 12 fresh results out
of 12. The original AVL convergence warnings remained visible.

[Package checks](../../tests/test_navion_example.py) require exact JSON
equality with the model, chart readings and source records. They also
require CLI and HTTP graphs to agree exactly and both variants to differ
only in the measured aileron table. All six passed, including rejection
of a modified wing. The [browser checks](../../web/e2e/navion_slice.spec.ts)
passed for both choices and for ordinary file import. These checks verify
distribution and project setup. The physical limitations above still apply.
