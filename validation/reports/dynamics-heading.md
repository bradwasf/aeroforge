# Heading symmetry in the flight-dynamics linearization

The [linearizer](../../crates/aeroforge-dynamics/src/linear.rs) now evaluates
the heading column analytically in a vertical gravity field with zero
horizontal wind. This removes feedback into the slow altitude mode that
arose when finite differences subtracted nearly identical quaternion
rotations. It also uses the airspeed scale for transverse velocity
increments. See [the equations](../../docs/modules/dynamics.md#8-trim-and-linearisation)
and [the regression tests](../../tests/test_dynamics.py).

At 50 m/s and heading 0.73 rad, the derivative of horizontal ground
velocity with respect to heading must be 50 (−sin 0.73, cos 0.73) m/s
per radian. All four combinations of body or wind coordinates and 0 or
2 m/s downward wind passed at 1e−12 absolute for the two horizontal
components. All other state-rate entries were exactly zero and only
the heading output had a unit derivative. With 8 m/s east wind and the
aircraft flying north, dV/dψ at fixed body velocity was −7.9999999996 m/s per
radian within 2e−8, as required by rotating the ground velocity.

At zero sideslip, Δv/V = 0.001 gives the centered finite difference
V·Δβ/Δv = atan(0.001)/0.001. The value was 0.9999996666668667 against
0.9999996666668668, within the 100 binary64 epsilons set for reconstruction
and trigonometry.

## Paired-build check

The [unchanged checker](../scripts/avl_speed_check.py) requires 1e−9 on
aerodynamic outputs and 1e−7 on derived quantities, each relative to
max(1, |reference|). It checks the time constant **and its change**
after editing the horizontal tail. The change subtracts two values
near 2250 seconds. The velocity scaling alone left a discrepancy of
1.5771e−6 s on a change of −6.84057 s. Cross-checking the two Jacobians
isolated the dominant terms in the heading column, specifically the
vertical position rate and forward acceleration. Both derivatives vanish
analytically here. No threshold or rounding change was used.

After using the analytical heading column the stock and accelerated
builds gave -6.8405728052 and -6.8405728156 s, an absolute difference of
1.033e-08 s against a limit of 6.841e-07 s. The full pair
had zero differences outside tolerance. The largest absolute difference
in any of the 96 wing arrays was 2.112e−12 or less.

One pair on this Mac with OMP_NUM_THREADS=8 took 37.82 s and 6.32 s
for the complete Navion example, including two graph runs and reporting.
The two dense wing workloads improved by 95.03× (24×48×29) and 71.92×
(24×96×11). The smaller 12×24×29 case improved by 14.03×. Report generation
alone took 0.67 s and 0.92 s. These single-pair timings are a consistency
check, not a throughput guarantee. See [the build protocol](avl-speed.md).

```sh
OMP_NUM_THREADS=8 python validation/scripts/avl_speed.py runs/speed/stock runs/heading-check --pairs 1
```
