# Relative changes in zero-target diagnostics

The original [AVL comparison](avl-speed.md) divided three signed changes by
baselines close to zero. The archived run reproduces three failures per pair
on all three pairs. The largest disagreement suggests that the dynamics trim
residual fell by 1.38% on one executable and rose by 51.75% on the other.
Both revisions satisfy the same 10⁻¹⁰ residual requirement by several orders
of magnitude. That percentage cannot establish an improvement or regression.

## Reporting rule

For each diagnostic below, report the relative change (B − A)/|A| only when
|A| exceeds its threshold. Otherwise keep A, B and B − A, and return a null
percentage with reason `within_resolution`. The baseline alone sets the
decision. A large deterioration remains visible in the signed difference.
The service applies no common absolute cutoff across units or outputs.

| Diagnostic | Threshold | Basis |
|---|---:|---|
| Iterated Cm at trim | 10⁻⁸ | Absolute zero-moment stopping tolerance from [the aerodynamic trim solve](../../python/aeroforge/analyses/nodes/aero_solver.py). The single linear step lacks this guarantee and retains an ordinary comparison. |
| Dynamic trim residual | 10⁻¹⁰ | Stopping tolerance for the scaled residual 2-norm, from [the dynamics solver](../../crates/aeroforge-dynamics/src/trim.rs). The node now passes that original default explicitly. |
| Maximum quaternion norm defect | 2⁻²⁶ | Half the binary64 fraction precision, derived below. |

The [simulation](../../crates/aeroforge-dynamics/src/sim.rs) measures the
maximum of |‖q‖ − 1| before projection. At unit norm, one upward representable
step is ε = 2⁻⁵². On the scale of a defect r > 0 this step has relative size
ε/r. The reporting policy requires ε/r < √ε, retaining more than 26 of 52
fraction bits against that perturbation. Equivalently r > √ε = 2⁻²⁶.
This is a conditioning policy for the denominator. It provides neither a
bound on the integration error nor a guarantee about the final percentage.

## Fresh cross-build check

These measurements use the earlier lattice-only example. Fresh pairs also
cover the [lateral model](navion-lateral.md#cross-build-verification) and
the [current yaw models and dynamics linearization](dynamics-heading.md#paired-build-check).

The rules above were chosen after observing the original misses and before
the following fresh solves. A new reference/accelerated pair on the same
Mac used the exact executable hashes listed in [the speed report](avl-speed.md).
The registered [checker](../scripts/avl_speed_check.py) ran unchanged.
The numerical limits remained 10⁻⁹ × max(1, |reference|) for the aerodynamic
outputs and 10⁻⁷ × max(1, |reference|) for the summary. Status strings and
nullability must match exactly. **Zero differences exceeded tolerance.**

| Quantity | AVL build | A | B | B − A | Former ratio |
|---|---|---:|---:|---:|---:|
| Cm at trim | Reference | 5.530518e−10 | 6.813785e−10 | +1.283267e−10 | +0.232034 |
| Cm at trim | Accelerated | 5.530340e−10 | 6.813775e−10 | +1.283436e−10 | +0.232072 |
| Trim residual | Reference | 2.504006e−15 | 2.469472e−15 | −3.453398e−17 | −0.0137915 |
| Trim residual | Accelerated | 2.477336e−15 | 3.759373e−15 | +1.282037e−15 | +0.517506 |
| Norm defect | Reference | 1.974199e−12 | 2.245759e−12 | +2.715606e−13 | +0.137555 |
| Norm defect | Accelerated | 1.974421e−12 | 2.245759e−12 | +2.713385e−13 | +0.137427 |

Against the archived first pair on the same respective executable, all 379
comparison rows per build retained **exactly** the same raw values and
signed changes. All other relative changes were identical. The original
ratios can still be reconstructed from the raw values. Both builds now
identify the three percentages as unresolved.

The [unit tests](../../tests/test_relative_change.py) exercise both signs,
the threshold and its two floating-point neighbours, tiny unscaled values,
zero, overflow and disagreement between status codes. The [Navion test](../../tests/test_m2_navion_slice.py)
checks the actual projection into the service and HTTP responses. In the
[web test](../../web/tests/unit/compare-render.test.ts), the revision table
preserves A, B and the signed change and shows the threshold.

To reproduce with the reference and accelerated builds from the speed report,
choose a new output directory and run

```sh
export OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=1
uv run python validation/scripts/avl_speed.py "$AEROFORGE_AVL_REFERENCE_DIR" runs/ratio-check --pairs 1
uv run pytest tests/test_relative_change.py tests/test_m2_navion_slice.py
(cd web && npm run test -- tests/unit/compare-render.test.ts)
```
