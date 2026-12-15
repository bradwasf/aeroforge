# AVL 3.52 wall time and numerical agreement

The three historical pairs below predate the fin-off and isolated-wing
calculations. The same command now runs the [data-assisted Navion example](yaw-transfer.md).
See the [current timings and numerical comparison](dynamics-heading.md#paired-build-check)
and the [earlier lateral model](navion-lateral.md#cross-build-verification).

Local measurement on 2026-12-15 with Apple M5 Pro, macOS 27.2.1, GNU Fortran
16.2.0, Python 3.13.7, `OMP_NUM_THREADS=8` and `OPENBLAS_NUM_THREADS=1`.
The [adapter notes](../../docs/modules/avl-xfoil.md#avl-numerical-backends)
describe the matrix solves, reuse conditions, platform limits and fallback.
The reference and accelerated runs use the **same current Python adapter**.
This isolates the effect of the binary and leaves the Python speedups out
of the comparison. Both builds use the pinned upstream archive [AVL-3.52].

## Three paired runs

Median wall seconds, followed by the ratio of medians. Build order alternated.
Each sweep starts fresh AVL processes and includes deck translation, file I/O
and result normalization. Binary discovery and benchmark input preparation
precede the timers. Each Navion run starts with a new service home and includes
both revisions and two report generations. The last three rows are parts of
that run. The medians need not add.

| Workload | Reference (s) | Accelerated (s) | Speedup |
|---|---:|---:|---:|
| Neely 12 × 24, 29 angles | 1.321579 | 0.094868 | 13.93× |
| Neely 24 × 48, 29 angles | 21.815954 | 0.226195 | 96.45× |
| Neely 24 × 96, 11 angles | 39.853808 | 0.554766 | 71.84× |
| Complete corrected Navion | 34.327045 | 4.359624 | 7.87× |
| Initial Navion graph | 16.781202 | 1.790915 | 9.37× |
| Chord edit and rerun | 16.883954 | 1.872656 | 9.02× |
| Both reports | 0.561322 | 0.565154 | 0.99× |

The dense 29-angle sweep ranged from 21.815 to 21.823 s on the reference
build and 0.224 to 0.230 s on the accelerated build. Full Navion ranged
from 34.252 to 34.414 s and 4.229 to 4.416 s respectively. A 50× Navion
run would take 0.687 s, of which report generation alone currently takes
about 0.565 s. Navion has active controls and repeated trim solves, so the
uncontrolled wing's six-column velocity reuse does not apply.

The single-grid measurements use Neely TN 1270 wing 2.5-10-44.20 with
Mach 0.15 and lengths scaled to the registered test Reynolds number.
Grid sizes are chordwise panels × strips per half-wing. Full sweeps cover
−6° through 22° at 1° intervals. The 11-angle run covers the registered
−4° through 6° fit window only. All three use that window for a free-intercept
fit. Each requests the analytic angle-of-attack derivatives. These isolated
timings disable the mesh study on both sides. No production settings change.

## Seven-wing sweep with convergence enabled

One additional full-study pair took **243.397 s and 3.991 s (60.99×)** on
the same machine. It includes all seven matched-Re TN 1270 smooth wings,
29 angles each, analytic α derivatives, the registered fit and all five
lattices (24 × 48, 6 × 12, 12 × 24, 12 × 48 and 24 × 24 per half-wing).
The timer includes model generation, the solves and the scorer's derived
wing characteristics. Loading the dataset, importing the ISA and saving
the comparison files are outside the timer for both builds.

All **553 output arrays** passed the checks below. The maximum physical
output difference was 2.76 × 10⁻¹³ (CD_α). The maximum diagnostic difference
was 7.38 × 10⁻⁸ (observed order of CL_avl). Both builds marked the same
13 or 14 quantities unconverged on each wing. These mesh warnings remain.

The first full-study pair took 244.476 s and 4.636 s. It exposed 82 failed
checks of finite masks or values for observed orders of lateral quantities.
On these symmetric wings both successive changes were within the adapter's
existing roundoff floor. Dividing them produced meaningless orders whenever
the last bits happened to have the same sign. The adapter now reports an
undefined order in that case. The existing error magnitude, convergence
decision and tolerances are unchanged. The analytic regression uses a
monotone sequence with increments in the exact ratio 2 to 1. It requires
an undefined order below the floor and order one above it. The study
was rerun in full on both builds. A further Navion and single-grid pair
reproduced the same three relative-change discrepancies below.

## Desktop distribution

The strict macOS solver bundle built with a measured minimum of macOS 26.0.
The packaged binary links dynamically only to Accelerate and libSystem.
It reproduced the accelerated build's seven-wing arrays exactly, including
NaN positions. Its SHA-256 was
`a6277f70e39f1e1300fc3b5aa5d639bdebd5c0a7b295ec55de9d552b6362ba6c`.
The portable batched build also passed the mixed-Mach and control tests
against the reference on macOS. The strict Linux package build was tested
in the project's offline Ubuntu 22.04 image. No Linux speed is inferred.
These are checks of the solver payload. No signed release was published.

## Agreement

Criteria fixed before timing require the same classifications, finite masks,
mode stability signs and warnings. For a reference x, require
|difference| ≤ tolerance × max(1, |x|). The tolerance is 10⁻⁹ for aerodynamic
coefficients and derivatives, allowing double-precision dense-solve and
output roundoff, and 10⁻⁷ for derived states and diagnostics, allowing
conditioning of differences and eigenvalues. Repeats of the same build
must agree exactly. Solver SHA-256 and the corresponding graph keys are
build-specific. The comparison verifies the selected executable digest.

All 32 arrays per isolated grid agreed. Maximum absolute differences were
1.33 × 10⁻¹⁴, 2.76 × 10⁻¹³ and 2.11 × 10⁻¹² in table order. Repeats within
each build gave identical arrays, Navion aerodynamic outputs and summaries.
Separate fresh-process tests against the original binary also passed at
10⁻⁹ absolute tolerance with mixed Mach, varying incidence, sideslip, body
rates, deflected controls, strip loads and hinge moments. The airfoil test
requires identical deck text and coordinates at all five study levels.

The largest scaled difference in the two Navion aerodynamic nodes was
8.13 × 10⁻¹⁴ for CL at trim. All 26 [Navion verdicts](avl-corrections.md) and mode stability signs were
unchanged. Both builds matched 22 of 26 under the registered bands and
19 of 26 using Teper alone. Both retained the unconverged lattice warning,
reran ten nodes and reused mass and propulsion. Report hashes reproduced
within each run. The accelerated solver does not resolve the four model
discrepancies in CY_β, Cn_p, Cn_δa and spiral stability.

**Historical result.** The original comparison failed on three relative changes in each
pair. The [follow-up audit](relative-change.md) preserves absolute deltas and flags
percentages below numerical resolution. The unchanged checker passed on fresh runs. These are ratios (B − A)/|A| for the tail edit. All underlying
values and absolute changes pass. The denominator is tiny in each case,
so the relative changes, especially the sign of the change in trim residual,
are unreliable across builds. Replaying the archived pairs still demonstrates the original failure.

| Diagnostic | Reference A | Accelerated A | Reference ratio | Accelerated ratio |
|---|---:|---:|---:|---:|
| Cm at trim | 5.53052 × 10⁻¹⁰ | 5.53034 × 10⁻¹⁰ | 0.232034 | 0.232072 |
| Dynamics trim residual | 2.50401 × 10⁻¹⁵ | 2.47734 × 10⁻¹⁵ | −0.0137915 | 0.517506 |
| Maximum quaternion norm error | 1.97420 × 10⁻¹² | 1.97442 × 10⁻¹² | 0.137555 | 0.137427 |

## Geometry and singular systems

The import/export oracle previously compared a deck containing a fuselage
and an empty Pod with an export that explicitly reported the body loss.
On the reference build the empty Pod produced NaNs, which the verifier
silently omitted. The verifier now retains nonfinite values and requires
matching labels. It checks the exported surfaces alone and again with
the same valid fuselage appended to both decks. Both comparisons passed
on the reference and accelerated binaries at the original tolerance of
two units of the last printed digit. At 3° incidence and 2° sideslip the
two builds printed Cm = −0.08185 without the body and −0.07336 with it.
The body remains an export limitation.

For the two fins whose coordinates collapse to one sheet at AVL file
precision, the reference build returned extreme loads and the accelerated
build returned NaNs. Both now raise SolverInputError with the overlap
diagnosis. Missing output alone still raises SolverError.

## Reproduction

Use a macOS checkout with the aero and oracle dependencies installed.
Choose fresh run directories. The paired command performs its audit after
writing the measurements, so a nonzero audit result preserves the inputs
for inspection. The separate checker can rerun without timing.

```sh
export OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=1
AVL_BACKEND=accelerate bash scripts/build_avl.sh
export AEROFORGE_AVL_REFERENCE_DIR="$PWD/.tools/avl-reference"
AVL_BACKEND=reference AEROFORGE_TOOLS_DIR="$AEROFORGE_AVL_REFERENCE_DIR" bash scripts/build_avl.sh
uv run pytest tests/test_avl_speed.py
uv run python desktop/scripts/build_solvers.py --runtime runs/avl-desktop --strict --require
AEROFORGE_TOOLS_DIR="$PWD/runs/avl-desktop/tools" uv run pytest tests/test_avl_speed.py
uv run python validation/scripts/avl_speed.py "$AEROFORGE_AVL_REFERENCE_DIR" runs/avl-study --study --pairs 1
uv run python validation/scripts/avl_speed.py "$AEROFORGE_AVL_REFERENCE_DIR" runs/avl-pairs
uv run python validation/scripts/avl_speed_check.py runs/avl-pairs
```

Binaries measured on this machine, identified by SHA-256

- Reference `8b60a41ae9fc6f517b4ba6cc83a79d39c797ba580bd44dec67751f4e315dabfe`
- Accelerated `86dbf5eeb0339d1373d1f5a05c19a36f527590cdd0f67ed9c29a93034491df2e`
