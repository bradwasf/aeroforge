# Contract: airfoil project and airfoil definition (v1 drafts)

Status: **drafts** (T22-02). They become the pydantic model and the `document_type`-aware project
store in T22-11; `python/aeroforge/model` is unchanged until then. Design rules: standalone airfoil
projects are a second document type in the revision store, third-party airfoil coordinate databases
are never bundled, and airfoil geometry is stored as a generator plus ordered typed edits.
Design: `docs/design/airfoil-workspace.md` §§2.3, 2.4, 8.1. Schemas (JSON Schema 2020-12):

- [`schemas/airfoil_definition-1.schema.json`](schemas/airfoil_definition-1.schema.json): `AirfoilDefinition`
- [`schemas/airfoil_project-1.schema.json`](schemas/airfoil_project-1.schema.json): `aeroforge.airfoil_project/1`

Coordinates are in chord units (x/c, y/c), and angles are in radians.

## AirfoilDefinition
```jsonc
{
  "generator":   {"family": "<family>", "params": {...}},
  "edits":       [{"op": "<op>", ...}, ...],          // applied in order (design §2.4)
  "constraints": [{"kind": "<kind>", "min"|"max"|"value": ..., "x"?: ..., "hard"?: true}],
  "provenance":  {"kind": "generated|imported|database|derived|optimised|inverse_design",
                  "dataset": {...} | null, "parents": [...], "notes": "..."}
}
```

| `family` | `params` | Generator |
|---|---|---|
| `naca4` | `m`, `p`, `t` | 4-digit (feat/geometry) |
| `naca4_modified` | `t`, `le_index` (0–8, or 9), `x_max`, optional `a0`, `d1`; without `d1`, `x_max` ∈ {0.2, 0.3, 0.4, 0.5, 0.6} | `aeroforge.airfoil.families.naca_modified.naca4_modified_section` |
| `naca5` | `designation` (`LP0TT`) | 5-digit (feat/geometry) |
| `naca5_reflexed` | `designation` (`LP1TT`, P = 2..5, TT = 01..39) | `naca_modified.naca5_reflexed_section` |
| `naca6` | `series` 63–67, `t`, `mean_lines` [{`a`, `cl_i`}], optional `low_drag_subscript` | `aeroforge.airfoil.naca6.naca6_section` |
| `naca6a` | `series` 63A–65A, `t`, `cl_i` | `naca6.naca6a_section` |
| `naca16` | `t`, `cl_i` (\|c_li\| ≤ 1.5) | `naca_modified.naca16_section` |
| `cst` | `upper`, `lower` weights, `te_upper`, `te_lower`, `n1`, `n2` | `families.cst.CSTAirfoil` |
| `parsec` | `upper`, `lower`: {`x_crest` ∈ [0.05, 0.95], `z_crest`, `z_te` ∈ [−1, 1], `curvature_crest` ∈ [−1000, 1000], `slope_te` ∈ [−10, 10], `le_radius` ∈ [0, 0.5]} | `families.parsec.ParsecAirfoil` (per-surface form; bounds derived in module doc §5) |
| `bspline` | `upper`, `lower`: {`control`, `degree`}, `len(control)` ≥ `degree` + 1 | `families.bspline.BSplineAirfoil` |
| `coordinates` | `data` [[x, y], ...] in Selig order, optional `normalisation` record | imported data (design §2.2) |
| `derived` | `parent` (airfoil id in the same project) | the parent's geometry followed by this definition's edits |

**Parameter domains.** The schema states the domain each generator accepts, so a schema-valid
`params` object generates finite geometry. One condition cannot be expressed in JSON Schema: for
`naca4_modified` with an explicit `d1` (any `0 < x_max < 1`), the solved polynomials can make the
half-thickness cross zero. The generator then raises `ValueError` and never returns negative
thickness (verification VD-09). Mean lines in `naca6.mean_lines` may have opposite-sign `cl_i`;
the end slopes are the analytic limits of the sum (VD-02).

Round 2 of the verification added two bounds, both stricter than the code:
- `naca16.cl_i` is limited to [−1.5, 1.5], the range over which the trailing-edge blend is measured
  and documented (L ≤ 0.0122 c). The generator accepts larger values while a monotone blend exists
  (VD-15).
- The PARSEC bounds in the table keep every schema-valid surface finite: each ordinate is linear
  in the six parameters, and over these bounds it is at most 4.25×10⁴ c. The generator accepts
  0 < x_crest < 1 and raises `ValueError` if the coefficients or ordinates overflow (VD-14).

Every invalid argument to a generator raises `ValueError`, never another exception type (VD-13,
VD-16; one shared check, module doc §1).

**Numbers.** Every number is finite. JSON (RFC 8259) has no NaN or Infinity, but Python's `json`
reads and writes the tokens `NaN`/`Infinity` by default. Rules (verification VD-03):
- Writers serialise with `allow_nan=False`. Readers reject the tokens, e.g.
  `json.loads(text, parse_constant=reject)`.
- Each schema's root applies `$defs/finite`, which rejects non-finite numbers anywhere in the
  document, including free-form objects such as `settings` and `normalisation`. Infinity fails
  bounds at the largest finite double. NaN fails an unsatisfiable `not` (every comparison with
  NaN is false). The guard is a no-op on standard JSON.
- The T22-11 model must reject them as well (pydantic `allow_inf_nan=False`).

Edit ops and their parameters follow the design §2.4 table. Unknown ops and extra fields are
rejected. Constraint kinds: `thickness_max`, `thickness_max_x`, `thickness_at` (requires `x`),
`camber_max`, `camber_max_x`, `te_gap`, `te_angle`, `le_radius`, `area`, `closure`. Every kind
except `closure` needs at least one of `value`, `min`, `max`.

**Provenance.** `database` requires a `dataset` record {`id`, `url`, `retrieved`, `sha256`,
`licence_record`} (third-party databases are never bundled; user-fetched files carry their provenance). `parents` lists
{`project`, `revision`, `airfoil`} for derived and optimised definitions.

Evaluated coordinates are not stored for generated airfoils (design §8.1, item 2). The
definition's canonical-JSON SHA-256 (see [section-polar.md](section-polar.md#identity-and-provenance))
identifies it in results.

## Airfoil project — `"schema": "aeroforge.airfoil_project/1"`
```jsonc
{
  "schema": "aeroforge.airfoil_project/1",
  "meta": {"name": "...", "description": "...", "sources": ["..."]},
  "airfoils":    {"<id>": AirfoilDefinition},
  "conditions":  {"<id>": {"reynolds": [...], "mach": [...],
                           "alpha": [...] | {"start", "stop", "step"},
                           "n_crit"?, "xtr_upper"?, "xtr_lower"?}},
  "studies":     {"<id>": {"kind": "polar|sweep|comparison|pressure|boundary_layer|optimisation",
                           "airfoils": ["<id>"], "conditions": "<id>",
                           "solver"?: "xfoil|neuralfoil|su2", "settings"?: {...},
                           "experiments"?: ["<id>"], "problem"?: {...}}},
  "experiments": {"<id>": {"dataset": "...", "case": "...", "url"?, "sha256"?, "notes"?}}
}
```
Ids match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`. Studies hold inputs only; results live in the
result store and are keyed as in ARCHITECTURE §3. The optimisation `problem` schema arrives with
T22-13. Cross-references (study → airfoil, conditions, experiment ids) are checked by the model in
T22-11, not by JSON Schema.
