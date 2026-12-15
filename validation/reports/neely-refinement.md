# Neely fitted lift-slope refinement

**Seven of seven** TN 1270 smooth wings passed the directional checks for both
the raw AVL slope and the isolated section correction on a common 20 × 120
grid. The largest summed indicator was **0.00894%** against a 1% tolerance.
The original 24 × 48 cosine grid still passes five of seven. These results
concern the slope fitted over −4° through +6°. A [separate check](#static-lift-and-pitching-moment)
covers lift and pitching moment at all 29 incidences. Both leave the production
lattice, individual angle warnings and [tunnel comparison](avl-corrections.md)
unchanged.

## Protocol

The [study](../scripts/neely_refinement.py) uses the same matched Reynolds
numbers, nominal Mach 0.15 and free-intercept fit at eleven angles as the
original. Grid sizes are chordwise panels × spanwise strips **per half-wing**.
The finer study puts more resolution along the long dimension of these
aspect-ratio 8–12 wings. It uses 4,800 explicit vortices, up from 2,304.

* Chordwise panels are uniform. With 5, 10, 20 and 40 panels the nominal
  NACA 44xx camber break at x/c = 0.4 is always a panel edge. Earlier grids
  use AVL's cosine spacing, whose interior chordwise edges depend on 4N + 2
  in CSPACER and do not nest when N doubles. The actual camber still comes
  from AVL's reading of the original airfoil coordinates.
* Fit slopes with 5, 10 and 20 chordwise panels at 120 strips, then 30,
  60 and 120 cosine-spaced strips at 20 panels. For each direction use
  the unchanged AVL `lattice_error` function. A monotone sequence with
  observed order below 0.5 still fails, even if its changes are small.
* Require the sum of directional indicators and, separately, the sum of
  absolute changes to 40 × 120 and 20 × 240 to be at most
  max(1% of the fitted slope, 10⁻⁴ rad⁻¹). This is the original tolerance.
  Neither doubled grid contributes to the indicator.
* The mesh was chosen after studying the numerical failures below. To
  check it on **fresh solves**, fix a further pair of tests before running
  them. Apply the same absolute-sum criterion to 30 × 120 and 20 × 180.
  Separately require the change from each of the four earlier fine grids
  to stay within that tolerance. No tunnel slope enters the tests.

The holdouts would require up to 9,600 explicit vortices, above AVL 3.52's
5,000 limit. At zero sideslip and rates with no controls, reflection about
y = 0 gives the same lift. The study uses one wing half with `iYsym = 1`
and full reference area and span for the oversized solves. AVL doubles the
symmetric forces internally. On the 20 × 120 grid, each of the eleven CL
values and the slope must agree between explicit and image solves within
10⁻⁹ × max(1, |explicit|), the arithmetic allowance for different matrix
factorizations in the [speed study](avl-speed.md). The largest scaled
difference across all seven wings was 2.23 × 10⁻¹⁵.

## Results

Local run on 2026-12-15 with the accelerated AVL 3.52 binary identified in
[the timing report](avl-speed.md). Slopes are per radian. The indicator,
orders and signed changes below are for the isolated estimate. Each change
is relative to the 20 × 120 value.

| Wing | AVL | Isolated | Chord order | Span order | Indicator | To 40 × 120 | To 20 × 240 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2.5-10-44.20 | 5.03396404 | 4.85190286 | 1.61076 | 1.03052 | 0.00628% | +0.00186% | −0.00112% |
| 2.5-12-44.24 | 5.22138492 | 4.96540352 | 1.46747 | 0.92977 | 0.00588% | +0.00147% | −0.00122% |
| 2.5-8-44.16 | 4.77103617 | 4.64556955 | 1.83627 | 1.19251 | 0.00691% | +0.00228% | −0.00087% |
| 2.5-8-44.24 | 4.76732217 | 4.55301259 | 1.91410 | 1.19638 | 0.00648% | +0.00215% | −0.00086% |
| 3.5-10-44.18.4 | 5.03721462 | 4.86953207 | 1.03267 | 1.04593 | 0.00826% | +0.00235% | −0.00178% |
| 3.5-12-44.22.1 | 5.22864003 | 5.00151701 | 0.85833 | 0.97204 | 0.00813% | +0.00187% | −0.00191% |
| 3.5-8-44.14.7 | 4.77016802 | 4.65618378 | 1.36503 | 1.17282 | 0.00873% | +0.00288% | −0.00143% |

| Largest test value | AVL | Isolated | Limit |
|---|---:|---:|---:|
| Sum of the two indicators | 0.00894% | 0.00873% | 1% |
| Sum of absolute changes at 2× | 0.00442% | 0.00431% | 1% |
| Sum of absolute changes at 1.5× | 0.00300% | 0.00293% | 1% |
| Difference from any earlier grid | 0.01171% | 0.01143% | 1% |

### Earlier sequences

The count is the same for raw and isolated slopes. All these cases passed
the doubled-grid change check. Each unresolved indicator still makes the
corresponding run exit with status 1.

| `--grid` | Grid | Chord spacing | Passed | Unresolved |
|---|---:|---|---:|---|
| `original` | 24 × 48 | cosine | 5/7 | 2.5-12 span order 0.08904 and 3.5-8 chord order 0.29197 for isolated slopes |
| `cosine32` | 32 × 64 | cosine | 0/7 | all chord orders below 0.5 |
| `cosine36` | 36 × 68 | cosine | 0/7 | all chord orders below 0.5 |
| `uniform40` | 40 × 60 | uniform | 6/7 | 2.5-12 span order 0.48612 for the isolated slope |

These trials show that satisfying the observed-order test depends on the
mesh family. They do not identify a unique cause for the low orders or
bound the error of other quantities.

## Static lift and pitching moment

On 2026-12-15 the [static study](../scripts/neely_static_holdouts.py) checked
the raw AVL coefficients from −6° through 22° in 1° steps. For each wing,
incidence and coefficient, the limit was max(1% of its absolute 20 × 120
value, 10⁻⁴). At each refinement factor we added the absolute changes from
refining chord and span separately. Opposite signs cannot cancel. Each of
the 406 coefficient values met this limit at both factors.

| Coefficient | Factor | Largest fraction of limit | Wing | Incidence |
|---|---:|---:|---|---:|
| CL | 1.5× | 0.46027 | 3.5-8-44.14.7 | −3° |
| CL | 2× | 0.65549 | 3.5-8-44.14.7 | −3° |
| Cm | 1.5× | 0.21730 | 3.5-8-44.14.7 | 22° |
| Cm | 2× | 0.28993 | 3.5-8-44.14.7 | 22° |

The largest scaled difference between image and explicit solves at
20 × 120 was 2.82 × 10⁻¹⁵ against the same 10⁻⁹ limit. The script exits
with an error on missing or nonfinite data, image mismatch or an excessive
change. These direct comparisons do not test observed order, resolve the
adapter's other convergence flags or demonstrate that AVL models separated
flow at high incidence.

## Reproduction

Use the project-local AVL 3.52 and the aero dependencies. Select an earlier
sequence with `--grid` as listed above.

```sh
OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 uv run --no-sync python validation/scripts/neely_refinement.py
OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 uv run --no-sync python validation/scripts/neely_static_holdouts.py
uv run --no-sync pytest -q tests/test_neely_refinement.py
```

All eight [regression tests](../../tests/test_neely_refinement.py) passed,
including cancellation and holdout failure cases, the vortex budget,
panel nesting and full-wing versus image lift parity.

References in [SOURCES.md](../../SOURCES.md) include [AVL-DOC] on the header
and YDUPLICATE, [AVL-3.52] on CSPACER, ADIMEN.INC and the image-force
calculation in aero.f, and the TN 1270 and R824 references of the
[original comparison](avl-corrections.md).
