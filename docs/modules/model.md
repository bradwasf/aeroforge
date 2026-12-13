# Module: `aeroforge.model` — canonical aircraft model

Status: **implemented** (unit tests pass; not yet independently verified).

## Purpose
Single source of truth for an aircraft design (ARCHITECTURE.md §1): a pydantic v2 model
(`Aircraft`), stored in SI, serialised as canonical JSON, with an exported JSON Schema
(`schemas/aircraft.schema.json`, regenerate with `uv run python -m aeroforge.model.schema`).

## Public API
| Entry point | Purpose |
|---|---|
| `Aircraft` and section classes (`Wing`, `WingSection`, `ControlSurface`, `Fuselage`, `PistonEngine`, …) | validated model |
| `load_aircraft(mapping)`, `load_aircraft_json(text)`, `load_aircraft_file(Path)` | migrate + validate (text is never treated as a path) |
| `migrate(doc)`, `MIGRATIONS` | schema-version upgrade hook |
| `canonical_json(obj)`, `sha256_hex(obj)` | canonical text and hash |
| `unit_at(pointer, data=None)` | SI unit declared at a JSON-pointer path |
| `span`, `planform_area`, `mean_aerodynamic_chord`, `mac_leading_edge`, `aspect_ratio`, `section_eta` | derived planform quantities |
| `parse_quantity`, `to_si`, `parse_unit_expression`, `Quantity`, `Q` | units |
| `ModelWarning`, `IN_PLANE_REL_TOL` | warning category for models that validate but are probably unintended; in-plane tolerance of the symmetric-surface checks |
| `aeroforge.model.pointer` | JSON-pointer resolve / `*` pattern matching |
| `body_volume` | enclosed volume of a body loft |
| `aeroforge.testing.example_aircraft()`, `example_multirotor_dict()` | **test-only** fixtures (made-up numbers, `data_status="test_fixture"`) |

## Conventions
- **SI storage**; angles in rad. Each numeric leaf's JSON Schema has `"unit"` (SI symbol) and
  `"x-dimension"`. Inputs may be `"36 ft"`, `{"value": 36, "unit": "ft"}` or a bare number
  (already SI). Unknown units, wrong dimensions, NaN/Inf and affine temperatures (degC/degF)
  are rejected. A test walks the schema and fails if any numeric leaf lacks a unit.
- **Positions** (`leading_edge`, `center`, `hub`, `cg`, `position`, `centroid`,
  `moment_reference`): structural frame — x aft, y right, z up, origin at `geometry.datum`
  (default nose). `r_body = diag(-1, 1, -1)·(r_struct − r_cg_struct)` (docs/conventions.md).
  `thrust_axis` (turbofans), `spin_axis` (rotors) and tilt axes are unit vectors in the same
  frame (forward thrust = `[-1, 0, 0]`); unit vectors must be normalised to 1e-9 (not
  silently renormalised).
- **Rotors** (`geometry.rotors`, used for propellers, lift/main/tail rotors): `spin_axis` is
  the positive-thrust direction; `rotation = right_hand` means the angular velocity points along
  `+spin_axis` (a US-style main rotor, CCW from above with `spin_axis=[0,0,1]`; a tractor
  propeller turning clockwise seen from the cockpit with `spin_axis=[-1,0,0]`). Blade geometry
  is either `stations` (r/R, chord, twist relative to the disk plane at zero collective, LE
  toward +spin_axis positive) or a thrust-weighted `solidity`. `powertrain` references an
  engine (a turbofan cannot drive a rotor); `tilt` (axis + angle range containing 0) models
  tiltrotors.
- **Inertia** (`InertiaTensor`): about the item CG, structural axes, products by the integral
  definition `ixy = ∫xy dm`; in body FRD `ixz` keeps its sign, `ixy`/`iyz` flip.
- **Control surfaces**: `chord_fraction` measured from the TE, span range `eta_start..eta_end`
  in the y–z arc-length measure (`section_eta`), deflection limits in rad, sign convention
  `aeroforge-1` = docs/conventions.md (elevator TE down +, right aileron TE down +, rudder TE
  left +, flap TE down ≥ 0). `mirror` (default antisymmetric for ailerons) says how the port
  half moves. Control-surface ids are unique across the aircraft.
- **Named collections are objects keyed by id** (`^[A-Za-z][A-Za-z0-9_-]{0,63}$`), so pointers
  like `/geometry/wings/main_wing/sections/0/chord` stay stable when other items are added and
  need no escaping. All lifting surfaces (including tails) live in `geometry.wings` with a `role`.
- `Wing.symmetric` (default true) mirrors the starboard definition. A surface lying in the
  symmetry plane would mirror onto itself and double its span and area, so:
  * a `vertical_tail` that **omits** `symmetric` and has every section within
    `IN_PLANE_REL_TOL` (1e-6) × its largest chord of y = 0 is a centre-line fin, and
    `symmetric` is set to false. The dumped document then says `"symmetric": false`.
    Twin fins off the centre line keep the default;
  * an explicit `symmetric: true` (or the default on any other role) with every section at
    exactly y = 0, or with any panel between two consecutive sections at y = 0, is
    **rejected**: the schema defines `symmetric` as mirroring a starboard half, so this is
    unambiguous;
  * a symmetric surface within 1e-6 chord of the plane but not in it (two nearly
    coincident copies) emits `ModelWarning`, a `UserWarning`: the schema cannot tell
    intent. The tolerance is the one the aero adapters use when translating such surfaces
    (PR #20, R1).
- Twist: chord-line incidence about the section's local spanwise axis through the LE, positive
  LE up. Lofting between sections is linear in chord and LE position.

## Sections (schema version 1)
`meta` (name, **`vehicle_class`** — required, `data_status`, `sources` incl. sign
conversions) · `requirements` (id-keyed; `target` is a generic `Quantity` whose dimension must
match `kind`) · `geometry` (`datum`, optional `reference` values, `wings`, `bodies` — fuselage,
nacelle, pod, boom, float, hull or LTA envelope by stations with width/height/shape and
optional `lifting_gas` —, `rotors`, `landing_gear` contact points) · `airfoils` (NACA
4/5-digit or Selig coordinates) · `propulsion` (`engines` discriminated by `type`:
piston/electric/turboshaft (turboprop or helicopter)/turbofan; `energy` fuel tanks and
batteries) · `mass` (items with mass, CG, optional inertia, `basis` given|estimated; MTOW,
MLW) · `structures` (materials, wing boxes) · `operating_conditions` (geometric altitude, exactly
one of TAS/Mach, ΔISA, load factor, configuration, fixed deflections) · `control` (actuator rate
limits/lag, pilot channel → surface gearing, autopilot configs with unit-carrying gains) ·
`constraints` (`expression <=|>= bound`, expression over `analysis.output` names, restricted
safe grammar, requirement traceability) · `uncertainty` (normal/uniform/triangular on a JSON
pointer; units must match the target field's unit).

Every component section is optional. Vehicle-class checks are applied only where they follow
from the class definition: fixed_wing/glider/lift_cruise_evtol need a `main_wing`;
rotorcraft a `main_rotor`; multirotor ≥ 2 `lift_rotor`s; lift_cruise_evtol a `lift_rotor`;
tiltrotor a rotor with `tilt`; lighter_than_air a body with `lifting_gas`; `other` nothing.

**Vehicle-class scope (scope amendment, 2026-12-10).** Active scope is airplanes
(`fixed_wing`, civil and military; `glider`, which shares the fixed-wing code path) and
quadcopters (`multirotor`). The values `rotorcraft`, `tiltrotor`, `lift_cruise_evtol` and
`lighter_than_air` are **schema only**. They stay in the schema with the structural checks
above, but no analysis is dedicated to them, nothing about them is validated, and no
feature is being added for them. Documents of these classes load and hash like any other;
results computed for them carry no validation claim.

Cross-references (airfoils incl. rotor blades, rotor powertrains, tanks, batteries, body engines, wing-box wing and
material, deflection/actuator/channel surfaces, constraint requirements, uncertainty pointers)
are validated on the whole `Aircraft`.

## Canonical JSON and hashing
Sorted keys, compact separators, UTF-8 literal, floats via `repr` (shortest round-trip),
`-0.0 → 0.0`, NaN/Inf rejected, ints/bools as-is. `sha256_hex` hashes this text. A value given
as `"160 cm"` and as `1.6` hash identically (both validate to the same float).

## Units and parity with Rust
`units.py` writes each factor with the *same expression* as `crates/aeroforge-core/src/units.rs`
(NIST SP 811 exact definitions); `tests/test_units.py` parses the Rust source, evaluates each
`pub const` and asserts bit-equality, and fails if Rust gains a constant without a Python twin.
Plane angle is a separate base dimension (so angles and ratios cannot be confused).
Compound expressions (`"lbf*s^2/ft"`, `"rad/(rad/s)"`) are parsed from table atoms; a `/`
must be the last operator at its parenthesis level (`kg/m*s`, `m/s/s` are rejected as
ambiguous). JSON-pointer array indices are ASCII digits only (RFC 6901).

## Derived planform quantities (`derived.py`)
`body_volume`: section area `k·w·h` (k = π/4 ellipse, 1 rectangle, Γ(1+1/n)²/Γ(1+2/n)
superellipse) is quadratic in x for a linear loft, so Simpson per segment is exact; tested
against elliptic frustum, cone, cylinder and box closed forms.

With `s` the arc length of the LE trace projected on the y–z plane and `k = 2` for symmetric
surfaces: `b = k·s_tip`, `S = k∫c ds`, `c̄ = ∫c² ds / ∫c ds`, MAC LE `= ∫c·r_LE ds / ∫c ds`
(starboard half), `AR = b²/S`. `s` starts at the first section, so the centreline-to-root
distance of a surface rooted at y > 0 is excluded from `b` and `S` (no carry-through; same as
AeroSandbox's default); add a section at y = 0 to include it; per-panel integrals are exact for linear lofts (formulas in the
module docstring). Tests: trapezoid closed forms (any sweep, dihedral offset) to 1e-12
relative; panel-split and dihedral-rotation invariance (hypothesis); elliptic planform
convergence with an a-priori truncation-error bound `|ΔS/S| ≤ 1/n²` (leading term `π²/(24n²)`)
and a measured second-order error ratio.

## Migrations
`schema_version` is required. `MIGRATIONS[n]` maps a raw v`n` document to v`n+1`; documents
newer than the code are rejected. The registry is empty at v1; a test exercises the hook with a
synthetic v0.

## Limitations
- Only multiplicative units; affine temperatures rejected by design.
- `span`/`area` are y–z-arc (“planform”) measures; projected-on-xy variants are not provided.
- `body_volume` is exact for linear lofts with one shape per body; mixed-shape bodies raise
  (ambiguous). Wetted areas are left to the geometry analysis.
- Rotor derived quantities (solidity from stations, disk loading) are left to analyses
  because their weighting conventions differ between methods.
- Uncertainty supports three distributions; correlations are not modelled.
- Constraint expressions are evaluated in SI with no unit algebra: the bound's unit is
  documentation and must equal the expression's SI unit.
