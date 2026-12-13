# Contract: aerodynamic and propulsion tables (v1)

Producers: aero/propulsion analyses (Python adapters). Consumer: `aeroforge-dynamics` (Rust 6-DOF).
JSON, SI units, radians, arrays row-major (last axis fastest). Schema id strings are versioned.

## Aero table — `"schema": "aeroforge.aero_table/1"`
```jsonc
{
  "schema": "aeroforge.aero_table/1",
  "reference": { "S": 16.2, "b": 11.0, "cbar": 1.49,
                 "moment_ref_struct": [x, y, z] },        // m, structural frame (x aft, z up)
  "base": {                                               // f(alpha, beta, mach)
    "axes": { "alpha": [...], "beta": [...], "mach": [...] },
    "CL": [...], "CD": [...], "CY": [...], "Cl": [...], "Cm": [...], "Cn": [...]
  },
  "controls": {                                           // increments, f(alpha, mach, delta)
    "elevator": { "axes": { "alpha": [...], "mach": [...], "delta": [...] },
                  "dCL": [...], "dCD": [...], "dCY": [...], "dCl": [...], "dCm": [...], "dCn": [...] },
    "aileron":  { ... }, "rudder": { ... }, "flap": { ... }
  },
  "damping": {                                            // per unit p̂, q̂, r̂; f(alpha, mach)
    "axes": { "alpha": [...], "mach": [...] },
    "CL_q": [...], "Cm_q": [...], "CY_p": [...], "Cl_p": [...], "Cn_p": [...],
    "CY_r": [...], "Cl_r": [...], "Cn_r": [...], "CL_alphadot": [...], "Cm_alphadot": [...]
  },
  "validity": { "alpha": [min, max], "beta": [min, max], "mach": [min, max],
                "nondim_rate_validated": 0.25,            // optional, default 0.25
                "nondim_rate_max": 0.5 },                 // optional, default 0.5
  "provenance": { "solver": "...", "solver_version": "...", "inputs_hash": "...", "notes": "..." }
}
```
- `CL`, `CD`: stability/wind-frame lift and drag; `CY`: body side force; `Cl, Cm, Cn`: body-axis moments
  about `moment_ref_struct`. Control deflections follow docs/conventions.md signs. Missing damping
  entries mean zero, and the analysis must say so in `provenance.notes`.
- Total coefficient = base + Σ control increments + Σ damping·(nondimensional rate).
- The consumer evaluates with multilinear interpolation. Outside `validity` it flags the sample
  (telemetry flag) and clamps; it never extrapolates silently.
- Optional `provenance` keys (producers may add them; consumers that do not use them ignore
  them): `flags` — list of `{code, status, quantities, message, blocks, quantities_by_block}`
  caveats, one per `code` (`status: "unvalidated"` when outside any validated solver domain, or `"warning"` for a
  structured notice that does not invalidate anything; `blocks` names the table parts affected,
  e.g. `"controls.flap"`; `quantities` is the union over those blocks and `quantities_by_block`
  maps each block to its own list, e.g. `{"controls.elevator": ["Cm"], "controls.rudder":
  ["Cn"]}`); `unvalidated` — true if any flag has status `"unvalidated"`; `extrapolated_deflections` —
  `{role: {delta: [...], limits: [lo, hi], surfaces: [...]}}` for control deflections tabulated
  outside the aircraft model's deflection limits on explicit request.
- Optional `validity.nondim_rate_validated` (default 0.25, > 0): the upper end of the validated
  range of `|p̂|, |q̂|, |r̂|, |α̇̂|` for the damping terms. Beyond it the sample is flagged
  `nondim_rate_unvalidated` (status `unvalidated`), but the values are not changed. The default
  is sourced from the forced-oscillation test envelopes in [BRANDON2004] Table 2 and
  [HOE-FASER-FO] (rationale: docs/modules/dynamics.md §4).
- Optional `validity.nondim_rate_max` (default 0.5): an unsourced numerical safeguard. Beyond it
  the rate is clamped for the damping terms and the sample is flagged `nondim_rate_clamped`.
- Producers should set both fields to the rate range of their data. Omitting them keeps older
  tables valid.

## Propulsion table — `"schema": "aeroforge.propulsion_table/1"`
```jsonc
{
  "schema": "aeroforge.propulsion_table/1",
  "engines": [{
    "id": "engine-1",
    "position_struct": [x, y, z],              // m, thrust application point
    "thrust_axis_struct": [ux, uy, uz],        // unit vector, structural frame
    "axes": { "throttle": [...], "airspeed": [...], "altitude": [...] },   // -, m/s, m (geometric)
    "thrust": [...],                            // N along thrust axis
    "fuel_flow": [...],                         // kg/s (0 for electric)
    "power_draw": [...],                        // W from the energy source (shaft power / eta for electric)
    "torque": [...]                             // N·m reaction about thrust axis (optional, may be zeros)
  }],
  "provenance": { ... }
}
```
