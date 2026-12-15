# Sealed flap response on a finite chord lattice

The [experimental control gain](../../docs/modules/avl-corrections.md#finite-chord-lattice)
uses the same NACA Report 721 Fig. 1(b) effectiveness and p. 6 incidence slope on
every mesh. These checks verify the discrete calculation. They cannot establish
how accurately NACA 0009 data describe another aircraft.

Run `uv run pytest -o addopts='' -q -s tests/test_avl_lattice_flap.py` with the
project-local AVL 3.52 binary. All limits were set before running the corresponding
check. Errors below are the maximum absolute relative differences.

| Check | Independent reference | Limit | Measured |
|---|---|---:|---:|
| 192 section responses | Direct circulation solve at 1–128 chord panels, CLAF 0.7, 1.0 and 1.1, spacing 0, 1 and ±2, flap fraction 0.25 and 0.40 | 1e−10 | 3.77476e−15 |
| 59 CONTROL records across five lattices on each of two fixtures | Direct section solve times the signed deck gain, with original aileron, rudder, elevator and flap signs and parity | 6e−6 | 6.02334e−7 |
| 16 full-span flap derivatives from AVL | Independent finite-wing horseshoe calculation on a flat rectangular wing at Mach zero | 1e−4 | 3.79365e−6 |

The first test allows for cancellation near cosine-spaced endpoints and floating
point accumulation. The deck test additionally allows for six significant digits
in the gain. A separate tapered single-panel calculation checks the integrated
mean CLAF against 8/9 for linear chord 1 to 1/2 and factor 1 to 3/4. For one
uniform panel the exact unscaled response is 2π f̄ r. The test passed at 1e−10.

The finite-wing test uses eight strips, each 1 m wide, on a wing of 1 m chord,
with a 25% chord flap. It compares lift per radian of deflection at 4, 8, 16 and
32 chord panels for both uniform and cosine spacing, CLAF 0.9 and 1.0. The test
integrates the bound and both trailing legs by Biot–Savart, independently solves
for circulation, and obtains lift from Kutta–Joukowski. The core-free reference
differs locally from AVL by order (core radius / distance)⁴ at these spacings.
The radius is 0.0001 m and the nearest distance exceeds 0.0015 m. The tolerance
includes this effect and the deck formatting.

## Why the initial infinite-span test failed

An exploratory attempt to approximate an infinite section by increasing the
span to 100,000 m while retaining eight strips gave negative derivatives at
four chord panels and a solver bounds error at eight. In AVL's `aic.f` the
same-component core is 0.0001 times the strip width, or 1.25 m for this grid.
That exceeds the entire chord. The large-span sequence therefore cannot be
used to approach an unregularised infinite section. The new option rejects
this case even with `CORE 0 0`, as verified by the regression test. The finite
wing test above kept the 1e−4 relative limit and computed the actual finite-span
effect separately. No Navion or Neely data enter these calculations.
