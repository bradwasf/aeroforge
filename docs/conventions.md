# AeroForge conventions (binding)

Every module, binding, data file and UI must follow these. A change requires a DECISIONS.md entry.

## Units and precision
- SI only inside the library: m, kg, s, rad, N, Pa, K, W. Angles are radians internally;
  degrees appear only at I/O boundaries and in UI labels, always explicitly suffixed (`alpha_deg`).
- Conversion factors live in `aeroforge_core::units` (exact NIST SP 811 definitions).
- All computation in `f64`. Tolerances in tests are stated as absolute and/or relative errors
  and justified (analytic, truncation-error estimate, or published-data precision).
- Altitude is **geometric** altitude above mean sea level unless a name says otherwise
  (`h_geopotential`).

## Reference frames
| Frame | Axes | Notes |
|---|---|---|
| ECEF | WGS 84 Earth-centred, Earth-fixed | geodetic lat/lon/height on WGS 84 ellipsoid |
| NED  | x north, y east, z down | local level, origin at a reference point; flat-Earth 6-DOF uses NED as inertial |
| Structural (geometry) | x aft, y right (starboard), z up | origin at a declared datum (default: nose). All canonical-model geometry, CG and mass-item positions use this frame (same as JSBSim's structural frame; matches AeroSandbox/AVL/OpenVSP axes) |
| Body (FRD) | x forward (nose), y right wing, z down | origin at the CG; `r_body = diag(-1, 1, -1)·(r_struct − r_cg_struct)` |
| Stability | body rotated by −α about y | x along projection of relative wind on symmetry plane |
| Wind | x along relative wind | `C_wb = R(β) R(−α)` per Stevens, Lewis & Johnson (2016) §2.3 |

## Attitude
- Unit quaternion, Hamilton product, **scalar-first** `[q0, q1, q2, q3]`.
- The stored quaternion `q` is the rotation **body → NED**: `v_ned = q ⊗ v_body ⊗ q*` (`C_nb`).
- Euler angles: 3-2-1 sequence, yaw ψ, pitch θ, roll φ; `C_nb = Rz(ψ)·Ry(θ)·Rx(φ)`.
  This equals nalgebra's `UnitQuaternion::from_euler_angles(φ, θ, ψ)`.
- Kinematics: `q̇ = ½ q ⊗ [0, ω_b]`, `ω_b = [p, q, r]` body rates relative to the inertial frame
  (NED for flat-Earth). Quaternion is renormalised after each integrator step (documented as a
  projection; drift is reported in validation).

## Aerodynamic angles and controls
- Air-relative body velocity `v_rel = [u, v, w] − C_bn · w_ned` (wind is the air velocity in NED).
- `V = |v_rel|`, `α = atan2(w, u)`, `β = asin(v / V)`.
- Non-dimensional rates: `p̂ = p b / (2V)`, `q̂ = q c̄ / (2V)`, `r̂ = r b / (2V)`.
- Control deflection signs (Stevens & Lewis convention). A **positive** deflection produces a
  **negative** moment about the corresponding body axis:
  - elevator `δe > 0`: trailing edge down → `Cm_δe < 0`
  - aileron  `δa > 0`: right aileron TE down / left TE up → `Cl_δa < 0`
  - rudder   `δr > 0`: trailing edge left → `Cn_δr < 0`
  - flap `δf ≥ 0` TE down. Throttle `δt ∈ [0, 1]`.
  Data imported from a source using another convention is sign-converted at load time and the
  conversion is recorded in the aircraft file's `source` block.

### Mirrored control surfaces (DECISIONS D-020)
Defined with the surface geometry only, never with "horizontal" or "vertical":
- Each panel's deflection is a rotation about its **hinge axis** `h` (local spanwise direction);
  the trailing edge moves along ± the local **surface normal** `n = ĉ × h` (ĉ: chord direction).
- A mirrored surface's port half is the reflection `R = diag(1, −1, 1)` (x–z plane) of the
  defined (starboard) half. Two parities exist: **symmetric** — the port half's deflected shape
  is the mirror image of the starboard half's (TE displacement `d_port = R·d_stbd`);
  **antisymmetric** — the negated mirror image (`d_port = −R·d_stbd`).
- Reflection maps forces `F → R F` and moments (pseudovectors) `M → −R M`. Hence, about a
  symmetric airframe at β = 0, a symmetric pair adds CL, CD, Cm and cancels CY, Cl, Cn; an
  antisymmetric pair adds CY, Cl, Cn and cancels CL, Cm to first order. This holds for any
  orientation — horizontal tails, twin fins, canted fins, V-tails.
- The **channel fixes the parity**: elevator and flap are symmetric; aileron and rudder are
  antisymmetric. So a rudder on mirrored twin (or canted) fins moves **both** trailing edges
  left for +δr, and a left aileron moves up when the right one moves down.
- The **sign** is fixed on the defined half by the TE direction the channel requires
  (elevator/flap −z, rudder −y, aileron −z on a right-hand panel / +z on a left-hand one); the
  port half follows from the parity. A channel whose TE motion is within 15° of perpendicular
  to that direction (`|t·d| < sin 15°`, e.g. a rudder on a horizontal surface) is ambiguous
  and rejected, never evaluated as zero.
- Mixed kinds: **ruddervator** = elevator + rudder channels, **elevon** = elevator + aileron
  channels; each channel keeps its own parity and sign, and commands superpose.
- On an unmirrored surface each panel is its own half: the same TE-direction rule applies per
  panel. An aileron panel that crosses or lies in y = 0 is ambiguous; one that only touches
  y = 0 with an end (e.g. the inboard panel of an explicitly entered half) is on the side of
  its other end.
- A surface marked mirrored that lies in the plane y = 0 (a centre-line fin) is its own mirror
  image; solver translations treat it as unmirrored, with a warning, rather than analysing it
  twice.
- The canonical `ControlSurface.mirror` field is therefore redundant for single-channel kinds and
  unused for mixed kinds; it is checked against the channel (see the model docstring).
- Force coefficients: `CL`, `CD` in the stability/wind frame (lift ⟂ relative wind, drag opposing it),
  `CY` body side force. Moment coefficients `Cl, Cm, Cn` about body axes at the aero reference point.

## 6-DOF state vector (rigid body, 13 states)
`x = [pN, pE, pD, u, v, w, q0, q1, q2, q3, p, q, r]` — NED position (m), body-axis velocity relative
to the inertial frame (m/s), body→NED quaternion, body angular rates (rad/s). Actuator and engine
states are appended after index 12 and documented by the model that adds them.

## Errors and domains
- Rust: functions that can leave their valid domain return `Result<_, Error>`; they never silently
  clamp unless the API name or docs say so (e.g. `Extrapolation::Clamp`).
- Every model documents its validity domain (altitude range, Mach range, angle range).
- Python raises `ValueError` for invalid inputs coming from the Rust `Err`.

## Randomness
- All stochastic code takes an explicit `u64` seed. Rust uses `rand_chacha::ChaCha8Rng`;
  per-run streams in Monte Carlo derive from `(seed, run_index)` via `set_stream`, so results are
  independent of thread scheduling.
