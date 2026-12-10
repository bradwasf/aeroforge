# Contract: airfoil project and airfoil definition (v1 drafts)

Status: **drafts** (T22-02). They become the pydantic model and the `document_type`-aware project
store in T22-11; `python/aeroforge/model` is unchanged until then. Decisions: D-024 (second
document type), D-025 (no bundled third-party coordinates), D-027 (generator + typed edits).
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
| `naca4_modified` | `t`, `le_index`, `x_max`, optional `a0`, `d1` | `aeroforge.airfoil.families.naca_modified.four_digit_modified` |
| `naca5` | `designation` (`LP0TT`) | 5-digit (feat/geometry) |
| `naca5_reflexed` | `designation` (`LP1TT`, P = 2..5) | `naca_modified.naca5_reflexed_section` |
| `naca6` | `series` 63–67, `t`, `mean_lines` [{`a`, `cl_i`}], optional `low_drag_subscript` | `aeroforge.airfoil.naca6.naca6_section` |
| `naca6a` | `series` 63A–65A, `t`, `cl_i` | `naca6.naca6a_section` |
| `naca16` | `t`, `cl_i` | `naca_modified.naca16_section` |
| `cst` | `upper`, `lower` weights, `te_upper`, `te_lower`, `n1`, `n2` | `families.cst.CSTAirfoil` |
| `parsec` | `upper`, `lower`: {`x_crest`, `z_crest`, `curvature_crest`, `z_te`, `slope_te`, `le_radius`} | `families.parsec.ParsecAirfoil` (per-surface form; see module doc) |
| `bspline` | `upper`, `lower`: {`control`, `degree`} | `families.bspline.BSplineAirfoil` |
| `coordinates` | `data` [[x, y], ...] in Selig order, optional `normalisation` record | imported data (design §2.2) |
| `derived` | `parent` (airfoil id in the same project) | the parent's geometry followed by this definition's edits |

Edit ops and their parameters follow the design §2.4 table. Unknown ops and extra fields are
rejected. Constraint kinds: `thickness_max`, `thickness_max_x`, `thickness_at` (requires `x`),
`camber_max`, `camber_max_x`, `te_gap`, `te_angle`, `le_radius`, `area`, `closure`. Every kind
except `closure` needs at least one of `value`, `min`, `max`.

**Provenance.** `database` requires a `dataset` record {`id`, `url`, `retrieved`, `sha256`,
`licence_record`} (D-025: user-fetched files carry their provenance). `parents` lists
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
