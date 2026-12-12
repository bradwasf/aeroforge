# Contract: tabulated body-axis coefficient build-up (v1)

Producers: reference-vehicle builders (Python, e.g. `aeroforge.reference.f16_tp1538`).
Consumer: `aeroforge-dynamics` (Rust 6-DOF), element `aero_buildup` (`aero_buildup.rs`).
JSON, SI units, radians, arrays row-major (last axis fastest). The schema id is versioned.

## Why a second aero contract
Published simulation models are often not "base table + independent control increments".
NASA TP 1538 Appendix B (Nguyen et al. 1979), for example:
- tabulates body-axis `CX, CY, CZ, Cl, Cm, Cn` against (α, β, δh);
- adds (α, β) increments scaled by `(1 − δlef/25°)` or `δa/20°`;
- multiplies `Cm` by a stabilator-effectiveness factor `η(δh)`;
- scales the rate derivatives by `(1 − δlef/25°)` as well.

`aeroforge.aero_table/1` (docs/contracts/aero-table.md) uses stability-axis `CL/CD`. Its control
increments do not depend on β, and it has no products of inputs, so it cannot hold such a model
exactly. This contract adds the smallest element that can: a sum of tables, each multiplied by
factors.

## Document — `"schema": "aeroforge.aero_buildup/1"`
```jsonc
{
  "schema": "aeroforge.aero_buildup/1",
  "reference": { "S": 27.87, "b": 9.144, "cbar": 3.450,
                 "moment_ref_struct": [x, y, z] },        // m, structural frame (x aft, z up)
  "validity": { "alpha": [min, max], "beta": [min, max], "mach": [min, max],
                "nondim_rate_validated": 0.25,            // optional, as in aero_table/1
                "nondim_rate_max": 0.5 },                 // optional, as in aero_table/1
  "terms": [
    { "name": "Cm(alpha,beta,dh)", "coefficient": "Cm",   // CX CY CZ Cl Cm Cn
      "axes": [ { "variable": "alpha",             "breakpoints": [...] },
                { "variable": "beta",              "breakpoints": [...] },
                { "variable": "control:stabilator", "breakpoints": [...] } ],
      "values": [...],                                    // row-major over axes
      "factors": [ { "kind": "table",  "variable": "control:stabilator",
                     "breakpoints": [...], "values": [...] } ] },
    { "name": "dCm.lef", "coefficient": "Cm",
      "axes": [ { "variable": "alpha", "breakpoints": [...] },
                { "variable": "beta",  "breakpoints": [...] } ],
      "values": [...],
      "factors": [ { "kind": "affine", "variable": "control:lef",
                     "offset": 1.0, "slope": -2.2918 } ] }   // 1 − δlef/25° (δlef in rad)
  ],
  "provenance": { ... }                                   // opaque to the consumer
}
```

## Semantics
For each body-axis coefficient `C ∈ {CX, CY, CZ, Cl, Cm, Cn}`:

```
C = Σ_k  T_k(v_k1, …, v_kn) · Π_j f_kj(v_kj)        (n = 1 … 3 table axes per term)
```

- **Variables:**
  - `alpha` and `beta` (rad);
  - `mach`;
  - `p_hat = pb/2V`, `q_hat = qc̄/2V` and `r_hat = rb/2V`;
  - `control:<name>`, a model control position in that control's units. An unknown control is a
    model error.
- **Tables:**
  - `T_k` is a multilinear lookup with 1 to 3 axes. The axes use distinct variables and strictly
    increasing breakpoints.
  - It is exact for functions that are affine in each coordinate.
  - Outside an axis the query is clamped to the end value and flagged. Nothing is extrapolated.
- **Factors:**
  - `affine`: `offset + slope·v`, neither clamped nor flagged.
  - `table`: 1-D piecewise linear in `v`, clamped and flagged outside its breakpoints.
  - An empty factor list means a factor of 1.
- **Zero-factor terms:** a term whose factor product is exactly zero is skipped. Its table is not
  read, so it cannot raise a clamp flag. Example: a leading-edge-flap increment tabulated only to
  α = 45°, at the flap position where its factor `(1 − δlef/25°)` vanishes.
- **Validity:**
  - α, β and Mach are clamped to `validity` before any lookup, with flags
    `ALPHA/BETA/MACH_CLAMPED`.
  - The rates follow the `nondim_rate_validated` / `nondim_rate_max` rules of aero_table/1
    (flags `NONDIM_RATE_UNVALIDATED` / `NONDIM_RATE_CLAMPED`).
  - A clamped control-table lookup raises `CONTROL_TABLE_CLAMPED`.
  - The force transform always uses the true state.
- **Forces:** `F = q̄S·[CX, CY, CZ]` along body FRD axes (x forward, y right, z down).
- **Moments:**
  - About the moment reference point: `L = q̄Sb·Cl`, `M = q̄Sc̄·Cm` and `N = q̄Sb·Cn`.
  - Transferred to the CG with `M_cg = M_mrp + r_mrp × F`, the same as aero_table/1.
  - This transfer is equivalent to TP 1538's explicit `CZ(xref − xcg)` and
    `−CY(xref − xcg)c̄/b` terms.
- **Low airspeed:** below `V_MIN_AERO` the element adds nothing and raises `LOW_AIRSPEED`,
  as aero_table/1 does.
- **Not supported:** α̇ terms.
- **Signs:** control and rate signs follow docs/conventions.md. The producer converts its
  source's units and signs into factor slopes (for example `δa/20°` with δa in rad becomes
  `slope = 1/(20°)` = 2.8648 per rad).

## Validation by the consumer
The consumer rejects the following when it compiles the element:
- a wrong schema id;
- invalid reference or validity data (the same checks as aero_table/1);
- no terms;
- a term with 0 or more than 3 axes, or with a repeated axis variable;
- non-increasing or non-finite breakpoints;
- a values length that does not equal the product of the axis lengths;
- non-finite values or factor parameters;
- an unknown variable or control.

## Tests
- Rust unit tests in `aero_buildup.rs`:
  - exactness on functions affine in each coordinate;
  - clamping and flags;
  - zero-factor skipping;
  - rate factors;
  - the body-axis forces and the moment transfer;
  - the low-airspeed cut-off;
  - the rejections listed above.
- `crates/aeroforge-dynamics/tests/f16_tp1538.rs` checks the TP 1538 model against Appendix B
  sums at every Table III grid point: 4410 values, worst |diff| 3.55e-15.
