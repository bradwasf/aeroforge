# Contract: section polar (v1)

Producers: section-aerodynamics adapters (XFOIL, NeuralFoil, SU2; design
`docs/design/airfoil-workspace.md` §§4–5). Consumers: the airfoil workspace views, the AVL `CDCL`
translation, the proposed `aero.strip_viscous` node feeding `aeroforge.aero_table/1`, and the
planned blade-element rotor element (design §8.3). JSON, SI units, radians. Machine-readable
schema: [`schemas/section_polar-1.schema.json`](schemas/section_polar-1.schema.json) (JSON Schema
2020-12). Status: **v1 draft**, written in T22-02; the producers are wired in T22-04 onwards.

## Section polar — `"schema": "aeroforge.section_polar/1"`
```jsonc
{
  "schema": "aeroforge.section_polar/1",
  "airfoil": {"definition_hash": "<sha256>", "name": "NACA 2412",
              "project": "…", "revision": "…"},                    // project/revision optional
  "axes": {"alpha": [...], "reynolds": [...], "mach": [...]},       // rad, 1, 1; strictly increasing
  "transition": {"n_crit": 9.0, "xtr_upper": 1.0, "xtr_lower": 1.0},
  "cl": [...], "cd": [...], "cm": [...],                            // row-major; null = no value
  "state": [...],                                                   // per point, §State
  "regime": [...],                                                  // optional, per point, §Regime
  "accuracy": {"cl": {"numerical_error": [...], "model_uncertainty": [...], "validity": [...]},
               "cd": {...}, "cm": {...}},
  "validity": {"alpha": [lo, hi], "reynolds": [lo, hi], "mach": [lo, hi]},
  "provenance": {"solver": "xfoil", "solver_version": "6.99", "inputs_hash": "<sha256>",
                 "settings": {...}, "notes": "…"}
}
```

### Layout
- Every per-point array (`cl`, `cd`, `cm`, `state`, `regime` and each `accuracy` array) has
  `len(alpha) × len(reynolds) × len(mach)` entries, row-major in the axis order alpha, reynolds,
  mach, last axis fastest, as in [aero-table.md](aero-table.md).
- `cl`, `cd` are section lift and drag coefficients and `cm` is the pitching moment about the
  quarter chord, nose-up positive (docs/conventions.md). The reference length is the chord.
- `transition`: `n_crit` is the eⁿ amplification factor and `xtr_*` the forced-transition x/c
  (1 = free transition). These are inputs, recorded so a consumer can tell polars apart.

### Missing values
JSON has no NaN. A point without a value is `null` in JSON and NaN in memory. The tokens
`NaN`/`Infinity` are invalid in a document: writers use `allow_nan=False`, and the schema's root
`$defs/finite` guard rejects them ([airfoil-project.md](airfoil-project.md), "Numbers"). A
missing point is never interpolated or filled: consumers keep the gap (design §9.1). Rules (checked by
`tests/test_contract_schemas.py::section_polar_semantic_errors`):
- `state` is `failed` or `not_run` **if and only if** `cl`, `cd` or `cm` is null at that point.
- `retried` and `converged_with_warnings` points carry values. Their numerical error is widened by
  the producer (design §9.1).

### State
One of `converged`, `converged_with_warnings`, `hysteresis`, `retried`, `failed`, `not_run`
(point-level convergence states; meanings in design §9.1). For `hysteresis`, the polar carries the branch of the sweep
direction recorded in `provenance.settings`. The other branch is a second polar.

### Regime
Optional tags from the regime classifier (design §9.2): `attached`, `trailing-edge separation`,
`post-stall`, `laminar-bubble dominated`, `low-Re`, `supercritical-weak`, `transonic`,
`outside training domain`. `null` means the point was not classified. The classifier's thresholds
are part of the producer's settings.

### Accuracy
- `numerical_error`: the producer's numerical-error estimate per point, in the coefficient's
  units, from a paneling/grid study where one was run. `null` means not estimated.
- `model_uncertainty`: `U_mf` of the validation cell covering the point (`max|e|` for `3 ≤ n < 20`
  and the 95th percentile of `|e|` for `n ≥ 20`). `null` means unquantified
  (fewer than three comparison points), which is never shown as zero.
- `validity`: `validated` (the point lies in a cell that met its acceptance bounds),
  `unvalidated`, or `not_applicable` (no value at the point).

### Validity
`validity.<axis> = [lo, hi]`, with `lo ≤ hi`, gives the input box the producer vouches for. It is
normally the axis span, narrowed where the solver's documented domain is smaller. Outside it a
consumer flags the sample and never extrapolates silently (the same rule as `aero_table`).

### Identity and provenance
- `airfoil.definition_hash` is the SHA-256 of the **canonical JSON** of the `AirfoilDefinition`
  that was analysed: keys sorted, separators `,` and `:` with no whitespace, UTF-8, non-ASCII
  characters unescaped, non-finite numbers refused. That is Python's
  `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)`.
  It is the
  definition slice of the cache key (design §8.2).
- `provenance.inputs_hash` is the SHA-256 of the exact solver input (stdin script or config
  file). `settings` holds the solver settings that enter the cache key (paneling, iteration
  limits, sweep direction). `notes` is free text.

### Consumer notes
- **AVL `CDCL`**: three (cl, cd) points per section Reynolds number are fitted from converged
  points only. The fit residual over the attached range is reported as a model-form addition
  (design §8.3).
- **Strip theory / aero tables**: the polar is evaluated at each strip's cl and Re. A strip beyond
  the polar's cl_max, or outside `validity`, is flagged. It is never extrapolated.

## Versioning
A change that a v1 consumer could misread (units, layout, meaning of null) requires
`aeroforge.section_polar/2`. Adding an optional field is allowed within v1. The schema keeps
`additionalProperties: false`, so it must be extended alongside any such addition.
