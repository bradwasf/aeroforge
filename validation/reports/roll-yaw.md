# Wing yaw due to roll verification

On 2026-12-15 the [reduced SUBRYW model](../../docs/modules/roll-yaw.md)
passed the 17-point comparison with Digital DATCOM. This tests the
implementation of an idealized wing method. There are no measured wing
yaw coefficients in the test.

## Independent calculation

[The deck](../reference/roll-yaw-datcom.inp) uses the geometry and Mach
of [the lateral check](navion-lateral.md). EXPR01 supplies a manufactured
polar at integer incidences from −8° to 8°. With α in radians, it sets
CLW = 4.5 (α + 5.25π/180), CDW = CLW²/(πA), CMW = 0. The offset and
slope exercise both signs of lift and put the zero crossing between
samples. A is based on the rounded deck span and area. DATCOM retains
the small sweep and estimates the polar gradients from the samples.

| Check | Limit fixed before comparison | Measured |
|---|---:|---:|
| Wing-alone CNP, 17 samples | 1% relative per point | 0.03120% maximum |
| Fig. 7.1.2.3-12 interpolation vs DYN(95), per degree | 10⁻⁹ absolute | −7.35816062 × 10⁻⁵ vs −7.35816 × 10⁻⁵ |
| All 48 chart entries vs Fortran YUP | 3 × 10⁻⁷ relative | 5.52 × 10⁻⁸ or less |
| Aircraft reference rescaling and rectangular-wing identity | 10⁻¹³ relative | Both passed |

The first limit allows for polar differencing, small sweep and printed
precision. The second covers six-digit deck geometry. The third allows
about 2.5 single-precision epsilons for unpacking and printing. The
analytical identities allow for order 100 floating-point operations.
In the [test](../../tests/test_roll_yaw.py), the reference column is
the wing-alone dynamic CNP column per unit pb/(2V). The separate chart
check called the source's YUP(i,M,Y12312) for i = 1…48 with M(1) = 1
and reversed the six rows to increasing taper.

## Sensitivity to the wing polar

For a separate check, we held the [previous 16 × 32 trim](navion-lateral.md)
fixed at α = 0.11255939°. We supplied AVL wing surface sums of CL, CD
and Cm to DATCOM EXPR01 around this incidence, using the same deck
geometry and Mach as above. All yaw coefficients are in stability axes.
The two cases use the isolated wing or the wing portion of the full AVL
solution. The latter tests sensitivity to wing loading with the tail
present.

| AVL wing data | CL at trim | DATCOM 2° step | 1° step | 0.5° step | Reduced model |
|---|---:|---:|---:|---:|---:|
| Isolated | 0.45113902 | −0.04463 | −0.04464 | −0.04464 | −0.0446173 |
| Full geometry | 0.44798426 | −0.04440 | −0.04441 | −0.04441 | −0.0443038 |

All six comparisons meet the same 1% criterion. The sweeps used four
steps each side of trim for 2°, eight each side for 1° and 0.5°. The
1° polar factors K from DYN(164) were 1.00033 and 1.00128 respectively.
The reduced model sets K = 1. These measurements cover the local
approximation at trim only.

On this saved configuration, at the unrounded Mach, the full AVL
Cn_p was −0.02693953 and the isolated value was −0.02851559. Replacing
the isolated response with −0.04461732 gives **−0.04304127**. The
difference from Teper's −0.0575 meets the original ±0.0175 allowance
but exceeds the Teper-only ±0.014375 by about 0.000084. We selected the
method after seeing the original discrepancy. The original lattice
warnings still apply to this replay. Neither a successful component
check nor a single comparison establishes physical accuracy across the
flight envelope.

## Reproduction

Run the Python comparison from the repository root. To regenerate the
Fortran column, put the verified [DIGITAL-DATCOM](../../SOURCES.md)
source file in a fresh directory named `runs/roll-yaw`.

```sh
uv run --no-sync pytest -q -s tests/test_roll_yaw.py
cp validation/reference/roll-yaw-datcom.inp runs/roll-yaw/nav.inp
cd runs/roll-yaw
gfortran -std=legacy -O1 -fallow-argument-mismatch datcom.f -o datcom
printf 'nav.inp\n' | ./datcom
```

The compiler reported legacy argument mismatches and the Fortran
runtime signalled underflow. A repeated run gave byte-identical
`datcom.out`. All compared entries were finite.
