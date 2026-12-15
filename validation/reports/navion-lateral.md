# Navion lateral stability at the Teper flight condition

This report covers `--previous`. See the [current paired yaw results](yaw-transfer.md).

**24 of 26** comparisons meet the original bands. Adding wing-body interference
and a fin response to sideslip and yaw rate brings side force in sideslip and
spiral stability into band while retaining the previous 22 agreements.
Yaw due to roll rate and yaw due to aileron remain outside. The full lattice
studies still warn. This is an experimental comparison at one flight condition.

On 2026-12-15 we ran the same aircraft and CG through each configuration
with the local accelerated AVL 3.52 build. The [previous report](avl-corrections.md)
defines the unchanged signs and tolerances. We knew the misses before
selecting the [model](../../docs/modules/navion-lateral.md). No Teper or
Suit derivative is a solver input.

| Example settings | Original bands | Teper-only derivative bands |
|---|---:|---:|
| Unmodified template, `--baseline` | 16/26 | 15/26 |
| Previous corrections, `--lattice-only` | 22/26 | 19/26 |
| Previous corrections with trailing-leg forces, `--trailing-leg-forces` | 22/26 | 19/26 |
| Trailing-leg forces and lateral buildup, `--previous` | 24/26 | 21/26 |

The denominator is 17 derivatives, eight mode quantities and one trim
angle. Cm_q, CL_δe and Cm_δe still require the Suit allowance. The
quasi-steady model lacks Cm_α̇. Teper's own equations show that omitting it
reduces short-period damping from 0.695740 to 0.570069. Agreement on that
mode can reflect compensation by Cm_q. The same angle datum and per-side
aileron travel remain assumptions.

| Quantity | Previous corrections | Current | Teper | Original band |
|---|---:|---:|---:|---|
| CY_β | −0.22132 | −0.50429 | −0.564 | ±0.141 |
| Cl_β | −0.087741 | −0.084743 | −0.074 | ±0.0185 |
| Cn_β | +0.084267 | +0.079089 | +0.0701 | ±0.017525 |
| Cl_r | +0.12463 | +0.12835 | +0.107 | ±0.02675 |
| Cn_r | −0.10724 | −0.13618 | −0.125 | ±0.035 |
| Dutch-roll ωn (rad/s) | 2.4785 | 2.4261 | 2.385 | ±0.59625 |
| Dutch-roll ζ | 0.14185 | 0.20674 | 0.204 | ±0.10 |
| Spiral inverse time (s⁻¹) | −0.004914 | +0.006528 | +0.00876 | Same sign, factor of three |
| Cn_p | −0.027337 | −0.026940 | −0.0575 | ±0.0175 |
| Cn_δa | +0.008497 | +0.008503 | +0.00346 | ±0.000865 |

The spiral entry is the negative of the eigenvalue. A positive value
means decay. Trailing-leg forces alone reverse the spiral verdict but
push Cl_β to −0.11251, outside its band. The paired wing-body and fin
calculation retains both agreements. Some quantities move farther from
Teper, including both yaw misses and Cl_r.

## Independent component check

We compiled the [DIGITAL-DATCOM source](../../SOURCES.md) and ran the
[SI input](../reference/navion-datcom.inp) twice, obtaining byte-identical
`datcom.out` files. The legacy compiler reported argument mismatches and
the runtime signalled floating-point underflow. The component values below
were finite. We excluded entries marked NDM (no method). DATCOM uses the
14 elliptical stations of the model, wing and tail fuselage penetrations
at root quarter chord, and the fin extended to the nose datum. Single
representative sections are 4415, 0012 and 0012. Mach is 0.157645, Reynolds
number per metre 3,673,000 and α 0.1129°. These rounded inputs are for
verification. The prediction uses its own ISA condition and trim.

The [component test](../../tests/test_navion_lateral.py) requires a relative
difference ≤10% on each derivative, twice a 5% engineering allowance for
section slope differences. This is a check on implementing related methods,
not a measured uncertainty. The CG arms use a separate 10⁻⁴ relative
tolerance for deck and print precision. Both passed. The roll increment
combines STB(13) and STB(14) with area, span and degree conversion.

| Contribution | Digital DATCOM | Relative difference in magnitude |
|---|---:|---:|
| Wing-body CY_β | −0.2391 | +0.00607% |
| Wing-body Cn_β | −0.05281 | −0.000216% |
| Wing-body ΔCl_β | +0.033681 | −0.000710% |
| Fin CY_β | −0.2619 | +1.251% |
| Fin Cn_β | +0.1302 | +1.304% |
| Fin Cl_β | −0.01942 | +1.277% |
| Fin Cn_r | −0.1296 | +1.244% |
| Fin Cl_r | +0.01932 | +1.271% |

DATCOM's combined solution at this incidence has CL ≈ 0.274, compared
with 0.40564 at the example's trim. Its full-aircraft Cn_p is −0.01913.
Using the same incidence does not establish a match in lift or trim.
The component test avoids treating this run as another flight measurement.

## Yaw discrepancies and mesh sensitivity

The [force-balance test](../../tests/test_m2_navion_slice.py) commands
±0.001 in stability-axis pb/(2V) or ±0.001 rad per side of aileron while
holding incidence and elevator fixed. Each FN surface gives body moments
in the global normalization. Form Cn cos α − Cl sin α and difference the
surface sums independently of the adapter's derivative output. Both
totals agree within the predeclared 10⁻⁶ absolute central-difference limit.

| Contribution | Cn_p | Cn_δa |
|---|---:|---:|
| Wing | −0.028117692 | +0.011394914 |
| Horizontal tail | +0.004159827 | +0.000030081 |
| Fin | −0.002981668 | −0.002922471 |
| Sum | −0.026939533 | +0.008502525 |

The largest contribution in each case is the wing. A common positive
aileron gain g must satisfy (|Teper| − band)/|prediction| ≤ g ≤
(|Teper| + band)/|prediction|. Roll requires 0.749–1.248 and yaw requires
0.305–0.509. No common travel conversion can meet both. Shivers Fig. 26
shows near-zero adverse yaw around zero incidence for the clean wing and
an increase with incidence. Neither that trend nor the force sum identifies
a missing term of known magnitude at Teper's condition.

At the fixed saved trim, the 16 × 32 replay of all 17 derivatives, CL and
Cm had zero maximum absolute difference against the 5.684 × 10⁻¹² scaled
replay limit. Each directional refinement kept 15/17 derivative agreements.

| Grid | Cn_p | Cn_δa | Derivatives with flagged inputs |
|---|---:|---:|---:|
| 16 × 32 | −0.0269395 | +0.0085025 | 13 |
| 24 × 32 | −0.0269783 | +0.0085570 | 10 |
| 16 × 48 | −0.0270397 | +0.0084851 | 8 |

All three global convergence flags are false. Flags for each derivative
follow the relevant full or fin-off columns. At fixed trim CY_β and Cn_β
are empirical, so mesh invariance of those entries is automatic. The
two yaw misses remain flagged in every study.

## Separate tunnel evidence

Shivers [NASA TN D-5857](https://ntrs.nasa.gov/citations/19700022370)
Fig. 15(a), printed p. 39, reports a different experiment. Read the
α = 0° markers on the 1373 × 1782 pixel rendering of PDF p. 43 at scale
2.25. A second reader independently located both endpoint symbols.
From the top left, x ≈ 578 px. The major vertical interval is 72.4 ± 1 px.
Use (y₋ − y₊) × interval value / (72.4 × radians(20)). Allow ±2 px per
marker and one pixel per interval in the digitization estimate.

| Slope per radian | y₋, y₊ (px) | Interval value | Tunnel secant | Model at α = 0° |
|---|---|---:|---:|---:|
| CY_β | 262.5, 452.5 | 0.10 | −0.752 ± 0.027 | −0.5043 |
| Cn_β | 785.5, 624 | 0.02 | +0.128 ± 0.0051 | +0.0791 |
| Cl_β | 1051.5, 1176.5 | 0.02 | −0.0989 ± 0.0047 | −0.0841 |

All three predicted magnitudes are smaller. The model column uses the
16 × 32 replay at zero incidence with the original elevator. The tunnel
used 93 ft/s, 180 ft², 25% MAC, and thrust coefficients 0.00 and 0.03 at
opposite endpoints. The error ranges cover digitization alone. Neither
a finite secant with unequal thrust nor the tunnel configuration is
interchangeable with a local derivative at the Teper condition.

## Cross-build verification

The first fresh pair with lateral buildup exposed nine differences in
slow-mode time constants and derived changes. The [altitude linearization
fix](altitude-linearization.md) reduced cancellation in the vertical
Jacobian column. A fresh pair with the same binaries, machine and thread
settings as the [speed report](avl-speed.md) passed the unchanged checker
with **zero differences above tolerance**. The raw wing array differences
peaked at 2.1114 × 10⁻¹². Both builds identified the same [three ratios
below numerical resolution](relative-change.md). The complete example
took 39.507678 s on stock and 5.095220 s on accelerated AVL (7.75×).
These are single runs during local testing. They do not establish a
portable speed guarantee.

## Reproduction

From the project root with AVL 3.52 installed and the oracle group synced,
use fresh output directories.

```sh
uv run --no-sync python examples/navion_slice.py --baseline --out runs/base
uv run --no-sync python examples/navion_slice.py --lattice-only --out runs/previous
uv run --no-sync python examples/navion_slice.py --trailing-leg-forces --out runs/legs
uv run --no-sync python examples/navion_slice.py --previous --out runs/combined
uv run --no-sync python validation/scripts/navion_refinement.py runs/combined/summary.json
uv run --no-sync python validation/scripts/navion_comparison.py runs/base/summary.json runs/combined/summary.json runs/legs/summary.json --out runs/comparison.html
uv run --no-sync pytest -s tests/test_navion_lateral.py tests/test_m2_navion_slice.py tests/test_navion_invalidation.py
```

For the independent DATCOM check, place the verified `datcom.f` from
the registry in a new `runs/datcom` folder and run

```sh
cp validation/reference/navion-datcom.inp runs/datcom/nav.inp
cd runs/datcom
gfortran -std=legacy -O1 -fallow-argument-mismatch datcom.f -o datcom
printf 'nav.inp\n' | ./datcom
```
