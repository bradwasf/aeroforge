//! Rotor / propeller force element: blade-element + uniform-inflow momentum theory (BEMT) in
//! hover, axial flight and edgewise (forward) flight.
//!
//! Geometry: hub at `hub_struct`; unit thrust axis `axis_struct` (direction of positive
//! thrust); rotation sense `right_handed` (spin vector `+Ω·axis`) or `left_handed`
//! (`−Ω·axis`). Rectangular blades: `blades` × chord `c`, radius `R`, solidity
//! `σ = N c/(πR)`, lift-curve slope `a` (1/rad, symmetric section `c_l = aα`), linear twist
//! `θ_tw` (tip minus root, rad), root collective `θ0` (rad), profile drag `cd0`, induced-power
//! factor `κ`.
//!
//! Equations (derived in docs/modules/dynamics.md §6):
//! * blade element, uniform inflow, untapered blade with linear twist, no flapping, averaged
//!   over the azimuth with tangential velocity `ΩR(r + μ sin ψ)`:
//!   `C_T = (σa/2)(θe − λ/2)`, `θe = θ0/3·(1 + 3μ²/2) + θ_tw/4·(1 + μ²)`,
//!   `λ = λ_c + λ_i`, `λ_c = V_c/(ΩR)`, `λ_i = v_i/(ΩR)`, `μ = V_x/(ΩR)`;
//!   `V_c` = component of the hub's air-relative velocity along the thrust axis (positive =
//!   climb), `V_x` = its component in the disk plane (edgewise speed).
//! * induced velocity from the inflow law of W. Johnson (2004), written with the velocities
//!   scaled by `v_h = √(T/(2ρA))` of the **same** thrust (`λ_h = √(C_T/2)`):
//!   `x = V_c/v_h`, `y = V_x/v_h`, `G(x, y) = (V_c + v_i)/v_h` (total flow through the disk):
//!   - momentum theory (Glauert; Johnson 2004 p. 3): `v = v_h²/√(V_x² + (V_c + v)²)`, i.e.
//!     `u − 1/√(y² + u²) = x` for `u = G`. It has one root for `y > y* = 0.6204` and up to
//!     three for smaller `y` in descent; the root on the branch connected to `x → +∞`
//!     (normal working) is used to the right of the empirical region and the root connected
//!     to `x → −∞` (windmill brake) to its left. At `y = 0` these are the closed forms
//!     `G = x/2 + √(x²/4 + 1)` and `G = x/2 − √(x²/4 − 1)`.
//!   - inside `1.5y² + (2x + 3)² < 1` (vortex-ring / turbulent-wake states): Johnson's
//!     "simpler baseline model" (2004, p. 14) `G = x(a x² − b + c y²)`, `a = √5/6 ≈ 0.373`,
//!     `b = (4√5 − 3)/6 ≈ 0.991`, `c = 0.598`. `a` and `b` are the unique cubic matching axial
//!     momentum theory at `x = −1` and `x = −2` (re-derived in the module doc and in a test);
//!     `c` matches forward-flight momentum theory at `y = 1, x = −1.5` (re-derived in a test).
//!     At `y = 0` the law is continuous; for `y > 0` it jumps at the edge of the ellipse
//!     (Johnson: "there are small jumps at the transitions from this curve to momentum theory
//!     for V_x > 0"; at most 0.063 in `G`, measured in a test).
//!
//!   On every piece `λ = λ_h G(λ_c/λ_h, μ/λ_h)` is strictly increasing in `λ_h`, so the
//!   residual `2λ_h² − (σa/2)(θe − λ/2)` is strictly increasing between jumps, negative as
//!   `λ_h → 0` (when `θe − λ_c/2 > 0`) and positive for large `λ_h`. In axial flow (`μ = 0`) the
//!   law is continuous and the solution unique; the closed form of each branch is used, with a
//!   bisection fallback. In edgewise flow the root is bracketed and found by a safeguarded
//!   regula falsi; when the root falls on a jump of the law (only possible inside the flagged
//!   vortex-ring range) the sample is flagged.
//! * `T = C_T ρ A (ΩR)²`, `A = πR²`; `v_i = λ_i ΩR`;
//!   power `P = T (V_c + κ v_i) + ρ A (ΩR)³ σ cd0/8`; shaft torque `Q = P/Ω`.
//! * On the airframe: force `T·u_b` at the hub; reaction torque `−s·Q·u_b`
//!   (`s = +1` right-handed); gyroscopic moment `−ω_b × (I_p Ω s u_b)` if a polar inertia is
//!   given (rotor speed treated as constant in that term).
//!
//! Validity (flagged with `ROTOR_VALIDITY`, model still evaluated):
//! * descent in the vortex-ring / turbulent-wake range `−2 ≤ V_c/v_h < 0` at edgewise speed
//!   `V_x < 0.95 v_h` (Johnson 2004, Table 4: `V_xM = 0.95`, the forward speed at which his
//!   flight-test-based VRS boundary closes), tested with `v_h` of the solved thrust **and**
//!   with `v_h,hover` of the hover solution at the same ρ, Ω and collective;
//! * blade stall: mean lift coefficient `c̄_l = 6C_T/(σ(1 + 3μ²/2))` or the 0.75 R section
//!   value `a|α_75|` above `cl_max` (default 1.7, the highest NACA 0012 `C_l,max` of
//!   McCroskey 1987, Fig. 13). The model is linear-lift (no stall). The default is a
//!   high-Reynolds value: a rotor without `cl_max` whose 0.75 R section Reynolds number is
//!   below `CL_MAX_DEFAULT_MIN_RE` = 2.5·10⁶ (where 1.7 comes within 10 % of Fig. 13's upper
//!   curve) is flagged separately with
//!   `ROTOR_CL_MAX_DEFAULT_LOW_RE` (not part of `ROTOR_VALIDITY`), because its stall flag
//!   would fire far too late;
//! * edgewise advance ratio `μ > mu_max` (flapping, H-force, inflow non-uniformity and reverse
//!   flow are not modelled);
//! * `θe − λ_c/2 ≤ 0` (the BET gives no positive thrust even without induced inflow; thrust is
//!   set to zero — the negative-thrust state is not modelled);
//! * a root that falls on a jump of the inflow law (see above).
//!
//! The uniform-inflow BET is a small-inflow-angle model (`|λ| ≪ 1`) in every regime; very fast
//! descent or climb at low rotor speed violates that without a flag.
//!
//! Reference: W. Johnson, "Model for Vortex Ring State Influence on Rotorcraft Flight
//! Dynamics", AHS 4th Decennial Specialist's Conference on Aeromechanics, San Francisco, 2004
//! (NASA Ames, public PDF; see SOURCES.md).
use crate::element::{ElementOutput, EvalContext, ForceElement, flags};
use crate::error::{DynamicsError, Result};
use crate::mass::struct_to_body_axes;
use aeroforge_core::Vec3;
use serde::{Deserialize, Serialize};
use std::f64::consts::PI;

/// Fixed value or model-control–driven parameter.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Param {
    /// Constant value.
    Value(f64),
    /// Taken from a named model control (value used directly, in the parameter's unit).
    Control {
        /// Model control name.
        control: String,
    },
}

/// Rotation sense about the thrust axis.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RotationSense {
    /// Spin vector along +thrust axis (counter-clockwise seen from the thrust side).
    RightHanded,
    /// Spin vector along −thrust axis.
    LeftHanded,
}

/// Default blade-section maximum lift coefficient used for the stall flag when the rotor spec
/// gives none: 1.7, the highest NACA 0012 `C_l,max` in W. J. McCroskey, NASA TM-100019 (1987),
/// Fig. 13 (Re = 2·10⁵ … 2·10⁷, M < 0.25; read from the figure). It flags only blade loadings
/// that no conventional section reaches; at rotor Mach numbers the real value is lower, so
/// producers should supply the section- and Mach-specific value.
pub const DEFAULT_CL_MAX: f64 = 1.7;

/// Section Reynolds number below which [`DEFAULT_CL_MAX`] overestimates the measured NACA 0012
/// `C_l,max` by more than 10 %: 2.5·10⁶. Source: McCroskey (1987) Fig. 13
/// ("Maximum lift vs. Reynolds number; Groups 1-2, no trip; M < 0.25", printed p. 1-11),
/// upper bounding curve, digitised from a 300 dpi render of the NTRS scan
/// (axes calibrated on the printed ticks): 1.49 at Re = 2·10⁶, 1.55 at 2.5·10⁶, 1.58 at 3·10⁶,
/// 1.63 at 4·10⁶, 1.66 at 5·10⁶, 1.71 at 10⁷ (lower curve 1.35, 1.50, 1.53, 1.58 at 2·10⁶,
/// 4·10⁶, 5·10⁶, 10⁷). The upper curve reaches 1.7/1.10 = 1.545 at Re ≈ 2.5·10⁶; below it the
/// default exceeds every Fig. 13 value by more than 10 % (≈ 26 % at 2·10⁶ against the lower
/// curve, ≈ 33–47 % at 10⁶, ≈ 70–95 % at 2·10⁵). A rotor that relies on the default (`cl_max`
/// absent) and runs with `Re_75 < CL_MAX_DEFAULT_MIN_RE` is flagged
/// `ROTOR_CL_MAX_DEFAULT_LOW_RE`. Between 2.5·10⁶ and ≈ 8·10⁶ the default still exceeds the
/// upper curve by up to 10 % (and the lower curve by up to ≈ 20 %), unflagged.
pub const CL_MAX_DEFAULT_MIN_RE: f64 = 2.5e6;

/// Measured `C_l,max` of a thin symmetric section at low Reynolds number, for small rotors
/// (multirotor propellers): 0.84, NACA 0009, clean model, free-stream turbulence < 0.1 %, at
/// Re = 79 900 (rising α 0.838 at 10.79°, falling α 0.841 at 9.85°; 0.852, 0.837 and 0.836 at
/// Re = 40 600, 60 900 and 100 700). Source: Selig, Guglielmo, Broeren and Giguère, *Summary of
/// Low-Speed Airfoil Data*, Vol. 1 (1995), Fig. 4.64, tabulated in the UIUC data file
/// `volume01/LIFT01.TXT`, run MS00281 (SOURCES.md [SELIG1995]); data produced under the UIUC
/// Low-Speed Airfoil Tests program (https://m-selig.ae.illinois.edu/). The section's measured lift
/// slope near zero lift (≈ 5.6–5.8 /rad at these Re, fitted to that data) matches the
/// academic quad's `lift_slope` 5.7. Cambered thin sections reach ≈ 1.0–1.25 at the same Re
/// (SD7003, E387 in the same source), so this is a conservative choice for an unspecified
/// section: set the actual section's value when it is known.
pub const LOW_RE_CL_MAX_NACA0009: f64 = 0.84;

/// Coefficient `c` of the forward-speed term of Johnson's (2004, p. 14) baseline inflow curve
/// `(V_c + v_i)/v_h = x(a x² − b + c y²)` (printed value; it matches forward-flight momentum
/// theory at `y = 1`, `x = −1.5`).
pub const VRS_BASELINE_C: f64 = 0.598;

/// Edgewise speed `V_x/v_h` at and above which descent with `−2 ≤ V_c/v_h < 0` is not flagged:
/// `V_xM = 0.95` of Johnson (2004), Table 4, where the VRS stability boundary built from
/// helicopter and tiltrotor flight tests (his Fig. 2) closes.
pub const VRS_EDGEWISE_LIMIT: f64 = 0.95;

/// Rotor specification.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RotorSpec {
    /// Identifier.
    pub id: String,
    /// Hub position, structural frame (m).
    pub hub_struct: [f64; 3],
    /// Unit thrust axis, structural frame.
    pub axis_struct: [f64; 3],
    /// Rotation sense.
    pub rotation: RotationSense,
    /// Radius R (m).
    pub radius: f64,
    /// Number of blades.
    pub blades: u32,
    /// Blade chord c (m).
    pub chord: f64,
    /// Blade-section lift-curve slope a (1/rad).
    pub lift_slope: f64,
    /// Blade-section profile drag coefficient.
    #[serde(default)]
    pub cd0: f64,
    /// Induced-power factor κ (1 = ideal).
    #[serde(default = "one")]
    pub kappa: f64,
    /// Linear twist θ_tw = θ(tip) − θ(root) (rad).
    #[serde(default)]
    pub twist: f64,
    /// Root collective pitch θ0 (rad).
    pub collective: Param,
    /// Rotor speed Ω (rad/s, ≥ 0).
    pub omega: Param,
    /// Polar moment of inertia of the rotating parts (kg·m²) for gyroscopic moments.
    #[serde(default)]
    pub polar_inertia: f64,
    /// Edgewise advance-ratio validity limit (default 0.1): above it flapping, H-force and
    /// non-uniform inflow, which the element does not model, are flagged as significant.
    #[serde(default = "mu_max_default")]
    pub mu_max: f64,
    /// Blade-section maximum lift coefficient for the stall flag (> 0; default
    /// [`DEFAULT_CL_MAX`] = 1.7, a high-Reynolds-number value). Supply the value of the actual
    /// section at the rotor's Mach and Reynolds numbers. Small rotors need it: when it is
    /// absent and the 0.75 R section Reynolds number is below [`CL_MAX_DEFAULT_MIN_RE`], every
    /// sample is flagged `ROTOR_CL_MAX_DEFAULT_LOW_RE`. For a thin symmetric section at
    /// Re ≈ 4·10⁴–10⁵, [`LOW_RE_CL_MAX_NACA0009`] (0.84, measured) is a sourced value.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cl_max: Option<f64>,
}

fn one() -> f64 {
    1.0
}
fn mu_max_default() -> f64 {
    0.1
}

#[derive(Debug, Clone, Copy)]
enum CParam {
    Value(f64),
    Control(usize),
}

impl CParam {
    fn get(&self, c: &[f64]) -> f64 {
        match *self {
            CParam::Value(v) => v,
            CParam::Control(i) => c[i],
        }
    }
}

/// Rotor operating point (for tests and telemetry).
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct RotorState {
    /// Thrust (N).
    pub thrust: f64,
    /// Induced velocity v_i (m/s).
    pub v_induced: f64,
    /// Axial (climb) velocity V_c (m/s).
    pub v_climb: f64,
    /// Total shaft power (W).
    pub power: f64,
    /// Shaft torque (N·m).
    pub torque: f64,
    /// Thrust coefficient C_T = T/(ρA(ΩR)²).
    pub ct: f64,
    /// Total inflow ratio λ.
    pub lambda: f64,
    /// Edgewise advance ratio μ.
    pub mu: f64,
    /// True when outside the validity domain (see module docs).
    pub invalid: bool,
    /// Inflow regime used. In edgewise flight `VortexRingMomentum` means "descent, momentum
    /// root on the normal-working branch" and `WindmillBrake` "momentum root on the
    /// windmill-brake branch"; whether the sample is flagged follows the module-doc rules.
    pub regime: InflowRegime,
    /// `x = V_c/v_h` with `v_h = √(T/(2ρA))` of this sample's thrust (0 if no thrust).
    pub descent_ratio: f64,
    /// `y = V_x/v_h` with the same `v_h` (0 if no thrust).
    pub edgewise_ratio: f64,
    /// Hover induced velocity `v_h,hover` (m/s) at the same ρ, Ω and collective (0 if none).
    pub v_hover: f64,
    /// Blade-section angle of attack at 0.75 R, `θ0 + 0.75 θ_tw − λ/0.75` (rad; small-angle
    /// inflow, azimuth-averaged tangential velocity).
    pub alpha_75: f64,
    /// Mean blade lift coefficient `c̄_l = 6C_T/(σ(1 + 3μ²/2))`: the uniform section `c_l`
    /// that produces this thrust (module docs).
    pub cl_mean: f64,
    /// True when `c̄_l` or `a|α_75|` exceeds the spec's `cl_max` (stall flag; the model itself
    /// has no stall).
    pub stall: bool,
    /// True when the edgewise solve closed on a jump of the inflow law instead of a root
    /// (possible only inside the flagged vortex-ring range; the sample is flagged).
    pub root_on_law_jump: bool,
}

/// Inflow regime of the rotor model (see module docs for the equations).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum InflowRegime {
    /// No thrust solution (zero rotor speed or density, or `θe − λ_c/2 ≤ 0`).
    #[default]
    NoThrust,
    /// Climb or hover (`V_c ≥ 0`): momentum theory, normal working state.
    NormalWorking,
    /// Descent, momentum root on the normal-working branch (axial: `−1 ≤ V_c/v_h < 0`).
    VortexRingMomentum,
    /// Inside Johnson's (2004) empirical baseline region `1.5y² + (2x + 3)² < 1`
    /// (axial: `−2 < V_c/v_h < −1`).
    TurbulentWakeEmpirical,
    /// Momentum root on the windmill-brake branch (axial: `V_c/v_h ≤ −2`).
    WindmillBrake,
}

/// Coefficients `(a, b)` of the empirical baseline inflow curve
/// `(V_c + v_i)/v_h = x(a x² − b + c y²)`, `x = V_c/v_h` (Johnson 2004, p. 14): `a = √5/6`,
/// `b = (4√5 − 3)/6`. Derivation: matching momentum theory at `x = −2` (windmill-brake root,
/// `G = −1`) gives `4a − b = 1/2`; at `x = −1` (normal-working root, `G = (√5 − 1)/2`) gives
/// `b − a = (√5 − 1)/2`.
pub fn vrs_baseline_coefficients() -> (f64, f64) {
    let r5 = 5f64.sqrt();
    (r5 / 6.0, (4.0 * r5 - 3.0) / 6.0)
}

/// Total axial flow through the disk scaled by `v_h`, `G(x) = (V_c + v_i)/v_h`, of the inflow
/// law used by the rotor element in axial flow (`x = V_c/v_h`, `V_x = 0`; see module docs).
pub fn axial_inflow_ratio(x: f64) -> f64 {
    if x >= -1.0 {
        x / 2.0 + (x * x / 4.0 + 1.0).sqrt()
    } else if x > -2.0 {
        let (a, b) = vrs_baseline_coefficients();
        x * (a * x * x - b)
    } else {
        x / 2.0 - (x * x / 4.0 - 1.0).max(0.0).sqrt()
    }
}

/// `y*²`: for `y² ≥ y*² = 2/(3√3)` (`y* = 0.6204`) the scaled momentum curve
/// `x(u) = u − 1/√(y² + u²)` is monotone (one momentum root for every `x`).
const Y_STAR_SQ: f64 = 0.384_900_179_459_750_5; // 2/(3√3)

/// Edgewise ratios below this are treated as axial flow (the law differs from its `y = 0`
/// value by `O(y²)`, i.e. below 1e-200).
const Y_AXIAL: f64 = 1e-100;

/// Turning point of `x(u) = u − 1/√(y² + u²)` for `0 < y < y*`: `u_up` (`upper = true`) or
/// `u_lo` (`u_lo < u_up < 0`; `x` increases on `(−∞, u_lo]` and `[u_up, ∞)`). With `s = −u`,
/// `x'(u) = 0` is `s^{2/3} − s² = y²`; `g(s) = s^{2/3} − s² − y²` is concave, so Newton
/// converges monotonically from `s = y³/2` (left root, `u_up`) and from `s = 1` (right root,
/// `u_lo`), where `g ≤ 0`.
fn momentum_turning_point(y: f64, upper: bool) -> f64 {
    let y2 = y * y;
    let s_peak = 3f64.powf(-0.75);
    let mut s: f64 = if upper { 0.5 * y2 * y } else { 1.0 };
    for _ in 0..200 {
        let c = s.cbrt();
        let g = c * c - s * s - y2;
        let dg = 2.0 / (3.0 * c) - 2.0 * s;
        let step = g / dg;
        if !step.is_finite() {
            break;
        }
        let sn = (s - step).clamp(0.0, 1.0);
        let done = (sn - s).abs() <= 2.0 * f64::EPSILON * s.abs();
        s = sn;
        if done {
            break;
        }
    }
    if upper {
        -s.min(s_peak)
    } else {
        -s.max(s_peak)
    }
}

/// Root `u` of `u − 1/√(y² + u²) = x` (`y > 0`) on the branch connected to `x → +∞`
/// (`upper = true`, normal working) or to `x → −∞` (windmill brake). The caller guarantees
/// that the branch exists at `x` (module docs; checked in a test over the whole range).
fn momentum_root(x: f64, y: f64, upper: bool) -> f64 {
    let y2 = y * y;
    let monotone = y2 >= Y_STAR_SQ;
    // v = 1/√(y² + u²) ∈ (0, 1/y], so x < u ≤ x + 1/y; h increases on the chosen branch.
    // The normal-working branch needs the turning point only when x < 0 (u_up < 0 ≤ x else).
    let (mut lo, mut hi) = if upper {
        let lo = if monotone || x >= 0.0 {
            x
        } else {
            momentum_turning_point(y, true).max(x)
        };
        (lo, x + 1.0 / y)
    } else {
        let hi = if monotone {
            x + 1.0 / y
        } else {
            momentum_turning_point(y, false).min(x + 1.0 / y)
        };
        (x, hi)
    };
    let guess = if upper {
        x / 2.0 + (x * x / 4.0 + 1.0).sqrt()
    } else {
        x / 2.0 - (x * x / 4.0 - 1.0).max(0.0).sqrt()
    };
    let mut u = if guess > lo && guess < hi {
        guess
    } else {
        0.5 * (lo + hi)
    };
    for _ in 0..200 {
        let r2 = y2 + u * u;
        let r = r2.sqrt();
        let f = u - 1.0 / r - x;
        if f == 0.0 {
            return u;
        }
        if f > 0.0 {
            hi = u;
        } else {
            lo = u;
        }
        let mut un = u - f / (1.0 + u / (r2 * r));
        if !(un > lo && un < hi) {
            un = 0.5 * (lo + hi);
        }
        if (un - u).abs() <= 2.0 * f64::EPSILON * u.abs().max(f64::MIN_POSITIVE)
            || hi - lo <= 2.0 * f64::EPSILON * u.abs()
        {
            return un;
        }
        u = un;
    }
    u
}

/// Inflow law `G(x, y) = (V_c + v_i)/v_h` and the regime it uses (module docs).
fn inflow(x: f64, y: f64) -> (f64, InflowRegime) {
    if y <= Y_AXIAL {
        let g = axial_inflow_ratio(x);
        let rg = if x >= 0.0 {
            InflowRegime::NormalWorking
        } else if x >= -1.0 {
            InflowRegime::VortexRingMomentum
        } else if x > -2.0 {
            InflowRegime::TurbulentWakeEmpirical
        } else {
            InflowRegime::WindmillBrake
        };
        return (g, rg);
    }
    if x >= 0.0 {
        return (momentum_root(x, y, true), InflowRegime::NormalWorking);
    }
    let e = 1.5 * y * y + (2.0 * x + 3.0) * (2.0 * x + 3.0);
    if e < 1.0 {
        let (a, b) = vrs_baseline_coefficients();
        (
            x * (a * x * x - b + VRS_BASELINE_C * y * y),
            InflowRegime::TurbulentWakeEmpirical,
        )
    } else if x > -1.5 {
        (momentum_root(x, y, true), InflowRegime::VortexRingMomentum)
    } else {
        (momentum_root(x, y, false), InflowRegime::WindmillBrake)
    }
}

/// Inflow law `G(x, y) = (V_c + v_i)/v_h` of the rotor element for `x = V_c/v_h`,
/// `y = V_x/v_h ≥ 0` (module docs; equals [`axial_inflow_ratio`] at `y = 0`).
pub fn inflow_ratio(x: f64, y: f64) -> f64 {
    inflow(x, y).0
}

/// Solution `(λ, C_T, regime)` of the BET + axial inflow law for `sa = σa`,
/// `te = θ0/3 + θ_tw/4 > λ_c/2` (any sign of `te` in descent).
fn solve_axial(sa: f64, te: f64, lc: f64) -> (f64, f64, InflowRegime) {
    const TOL: f64 = 1e-9;
    if te <= 0.0 {
        // only reachable in descent (te > λ_c/2); the closed forms below assume te > 0
        return solve_axial_bisection(sa, te, lc);
    }
    let ct_of = |lam: f64| sa / 2.0 * (te - lam / 2.0);
    // 1. normal-working root (closed form; exact for climb/hover)
    let bq = sa / 8.0 - lc;
    let cq = sa / 4.0 * te;
    let disc = (bq * bq + 4.0 * cq).sqrt();
    let lam = if bq > 0.0 {
        2.0 * cq / (bq + disc)
    } else {
        (-bq + disc) / 2.0
    };
    let ct = ct_of(lam);
    if lc >= 0.0 {
        return (lam, ct, InflowRegime::NormalWorking);
    }
    if ct > 0.0 && lc / (ct / 2.0).sqrt() >= -1.0 - TOL {
        return (lam, ct, InflowRegime::VortexRingMomentum);
    }
    // 2. empirical baseline cubic: λ = λ_c(a x² − b), x² = 2λ_c²/C_T, so
    //    C_T² − (σa/2)(te + b λ_c/2) C_T + (σa/2) a λ_c³ = 0 (one positive root since λ_c < 0).
    let (a, b) = vrs_baseline_coefficients();
    let bb = sa / 2.0 * (te + b * lc / 2.0);
    let cc = sa / 2.0 * a * lc * lc * lc;
    let s = (bb * bb - 4.0 * cc).sqrt();
    let ct = if bb >= 0.0 {
        (bb + s) / 2.0
    } else {
        2.0 * cc / (bb - s)
    };
    if ct > 0.0 {
        let x = lc / (ct / 2.0).sqrt();
        if (-2.0 - TOL..=-1.0 + TOL).contains(&x) {
            return (
                lc * (a * x * x - b),
                ct,
                InflowRegime::TurbulentWakeEmpirical,
            );
        }
    }
    // 3. windmill-brake branch: λ² − (λ_c + σa/8) λ + (σa/4) te = 0, root with λ ≤ λ_c/2.
    let sw = lc + sa / 8.0;
    let dw = sw * sw - sa * te;
    if dw >= 0.0 {
        let lam = (sw - dw.sqrt()) / 2.0;
        let ct = ct_of(lam);
        if lam <= lc / 2.0 && ct > 0.0 && lc / (ct / 2.0).sqrt() <= -2.0 + TOL {
            return (lam, ct, InflowRegime::WindmillBrake);
        }
    }
    // 4. fallback (rounding at a branch boundary)
    solve_axial_bisection(sa, te, lc)
}

/// Descent (`λ_c < 0`) solution by bisection on `λ_h` of
/// `R(λ_h) = 2λ_h² − (σa/2)(te − λ_h G(λ_c/λ_h)/2)`, which is strictly increasing with
/// `R(0+) = −(σa/2)(te − λ_c/2) < 0` (module doc §6), so the root is unique; `te` may be ≤ 0.
/// Fallback of [`solve_axial`]; also used by the unit test that cross-checks the closed forms.
fn solve_axial_bisection(sa: f64, te: f64, lc: f64) -> (f64, f64, InflowRegime) {
    let r = |lh: f64| 2.0 * lh * lh - sa / 2.0 * (te - lh * axial_inflow_ratio(lc / lh) / 2.0);
    let mut hi = (sa * te.max(0.0)).sqrt().max(-lc).max(1e-12);
    while r(hi) <= 0.0 && hi < 1e6 {
        hi *= 2.0;
    }
    let mut lo = 0.0;
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if mid <= lo || mid >= hi {
            break;
        }
        if r(mid) > 0.0 {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    let lh = 0.5 * (lo + hi);
    let x = lc / lh;
    let regime = if x >= -1.0 {
        InflowRegime::VortexRingMomentum
    } else if x > -2.0 {
        InflowRegime::TurbulentWakeEmpirical
    } else {
        InflowRegime::WindmillBrake
    };
    (lh * axial_inflow_ratio(x), 2.0 * lh * lh, regime)
}

/// Edgewise-flight solution `(λ, C_T, regime, exact)` of the BET + inflow law for `μ > 0`,
/// `sa = σa`, `te = θe(μ) > λ_c/2`: root in `λ_h` of
/// `f(λ_h) = 2λ_h² − (σa/2)(te − λ_h G(λ_c/λ_h, μ/λ_h)/2)` by a regula falsi (Illinois)
/// safeguarded by bisection. `f(0+) = −(σa/2)(te − λ_c/2) < 0` (as `λ_h → 0`, `y → ∞` and
/// `λ → λ_c`) and, since `λ > λ_c`, `f > 0` for `λ_h ≥ √((σa/4)(te − λ_c/2))`. `exact` is
/// false when the bracket closed on a jump of the law instead of a root.
fn solve_edgewise(sa: f64, te: f64, lc: f64, mu: f64) -> (f64, f64, InflowRegime, bool) {
    if lc >= 0.0 || 3.0 * mu * mu >= lc * lc {
        return solve_edgewise_momentum(sa, te, lc, mu);
    }
    let eval = |lh: f64| {
        let (g, rg) = inflow(lc / lh, mu / lh);
        let lam = lh * g;
        (2.0 * lh * lh - sa / 2.0 * (te - lam / 2.0), lam, rg)
    };
    let (mut a, mut fa) = (0.0, -sa / 2.0 * (te - lc / 2.0));
    let mut b = (sa / 4.0 * (te - lc / 2.0)).sqrt() * 1.01 + 1e-300;
    let mut fb = eval(b).0;
    while (fb.is_nan() || fb <= 0.0) && b < 1e6 {
        b *= 2.0;
        fb = eval(b).0;
    }
    let mut side = 0i8;
    let mut since_halving = 0u8;
    let mut width = b - a;
    for _ in 0..400 {
        if b - a <= 4.0 * f64::EPSILON * b {
            break;
        }
        let mut c = (a * fb - b * fa) / (fb - fa);
        if !(c > a && c < b) || since_halving >= 3 {
            c = 0.5 * (a + b);
        }
        let (fc, lam_c, _) = eval(c);
        // residual at rounding level of the terms it is the difference of: c is a root
        let scale_c = sa / 2.0 * (te.abs() + lam_c.abs() / 2.0) + 2.0 * c * c;
        if fc.abs() <= 8.0 * f64::EPSILON * scale_c {
            a = c;
            b = c;
            break;
        }
        if fc < 0.0 {
            a = c;
            fa = fc;
            if side == -1 {
                fb *= 0.5;
            }
            side = -1;
        } else {
            b = c;
            fb = fc;
            if side == 1 {
                fa *= 0.5;
            }
            side = 1;
        }
        if b - a <= 0.5 * width {
            width = b - a;
            since_halving = 0;
        } else {
            since_halving += 1;
        }
    }
    // a == b (> 0) after an exact root: the midpoint is a itself
    let lh = if a > 0.0 { 0.5 * (a + b) } else { b };
    let (f, lam, rg) = eval(lh);
    let ct = sa / 2.0 * (te - lam / 2.0);
    let scale = sa / 2.0 * (te.abs() + lam.abs() / 2.0) + 2.0 * lh * lh;
    (lam, ct, rg, f.abs() <= 1e-9 * scale)
}

/// Fast path of [`solve_edgewise`] when `λ_c ≥ 0` or `3μ² ≥ λ_c²`. Then the ray
/// `(x, y) = (λ_c, μ)/λ_h`, `λ_h > 0`, never enters the ellipse `1.5y² + (2x + 3)² < 1` (it
/// does iff `(1.5μ² + 4λ_c²)t² + 12λ_c t + 8 < 0` has real roots for `t > 0`, i.e. `λ_c < 0`
/// and `μ² < λ_c²/3`), and every point of it with `x ≤ −1.5` has `y ≥ 0.866 > y*`, where the
/// momentum root is unique: the law along the ray is the momentum root of the normal-working
/// branch, continuous. The solution is the root of
/// `F(λ) = 2(λ − λ_c)√(μ² + λ²) − (σa/2)(te − λ/2)` with
/// `F' = 2(μ² + 2λ² − λ_cλ)/√(μ² + λ²) + σa/4 > 0` (for `λ_c < 0` the quadratic has the
/// discriminant `λ_c² − 8μ² < 0`; for `λ_c ≥ 0` it is ≥ 0 on `λ ≥ λ_c`), so the root is unique
/// in `[λ_c, 2te]` (`F(λ_c) < 0 < F(2te)`); safeguarded Newton.
fn solve_edgewise_momentum(sa: f64, te: f64, lc: f64, mu: f64) -> (f64, f64, InflowRegime, bool) {
    let mu2 = mu * mu;
    let (mut lo, mut hi) = (lc, 2.0 * te);
    // start from the axial normal-working closed form (an upper estimate of λ)
    let bq = sa / 8.0 - lc;
    let cq = sa / 4.0 * te;
    let lam0 = if bq > 0.0 {
        2.0 * cq / (bq + (bq * bq + 4.0 * cq).sqrt())
    } else {
        (-bq + (bq * bq + 4.0 * cq).sqrt()) / 2.0
    };
    let mut lam = if lam0 > lo && lam0 < hi {
        lam0
    } else {
        0.5 * (lo + hi)
    };
    for _ in 0..200 {
        let r = (mu2 + lam * lam).sqrt();
        let f = 2.0 * (lam - lc) * r - sa / 2.0 * (te - lam / 2.0);
        if f == 0.0 {
            break;
        }
        if f > 0.0 {
            hi = lam;
        } else {
            lo = lam;
        }
        let df = 2.0 * (mu2 + 2.0 * lam * lam - lc * lam) / r + sa / 4.0;
        let mut ln = lam - f / df;
        if !(ln > lo && ln < hi) {
            ln = 0.5 * (lo + hi);
        }
        let done = (ln - lam).abs() <= 2.0 * f64::EPSILON * lam.abs().max(f64::MIN_POSITIVE)
            || hi - lo <= 2.0 * f64::EPSILON * lam.abs();
        lam = ln;
        if done {
            break;
        }
    }
    let ct = sa / 2.0 * (te - lam / 2.0);
    let regime = if lc >= 0.0 {
        InflowRegime::NormalWorking
    } else if lc / (ct / 2.0).sqrt() > -1.5 {
        InflowRegime::VortexRingMomentum
    } else {
        InflowRegime::WindmillBrake
    };
    (lam, ct, regime, true)
}

/// Compiled rotor element.
#[derive(Debug, Clone)]
pub struct RotorElement {
    spec: RotorSpec,
    r_b: Vec3,
    u_b: Vec3,
    sense: f64,
    sigma: f64,
    area: f64,
    cl_max: f64,
    cl_max_default: bool,
    collective: CParam,
    omega: CParam,
}

impl RotorElement {
    /// Compile.
    pub fn new(
        s: &RotorSpec,
        control_index: &dyn Fn(&str) -> Result<usize>,
        cg_struct: &Vec3,
    ) -> Result<Self> {
        let bad = |m: &str| Err(DynamicsError::InvalidModel(format!("rotor {}: {m}", s.id)));
        let u = Vec3::from(s.axis_struct);
        if (u.norm() - 1.0).abs() >= 1e-6 || u.iter().any(|v| !v.is_finite()) {
            return bad("axis_struct must be a unit vector");
        }
        let pos = [s.radius, s.chord, s.lift_slope];
        if pos.iter().any(|v| !(v.is_finite() && *v > 0.0)) || s.blades == 0 {
            return bad("radius, chord, lift_slope must be > 0 and blades ≥ 1");
        }
        let nn = [s.cd0, s.polar_inertia, s.mu_max];
        if nn.iter().any(|v| !(v.is_finite() && *v >= 0.0))
            || !(s.kappa.is_finite() && s.kappa >= 1.0)
            || !s.twist.is_finite()
            || s.hub_struct.iter().any(|v| !v.is_finite())
        {
            return bad("cd0, polar_inertia, mu_max must be ≥ 0, kappa ≥ 1, finite twist/hub");
        }
        let cl_max = s.cl_max.unwrap_or(DEFAULT_CL_MAX);
        if !(cl_max.is_finite() && cl_max > 0.0) {
            return bad("cl_max must be finite and > 0");
        }
        let cp = |p: &Param| -> Result<CParam> {
            Ok(match p {
                Param::Value(v) if v.is_finite() => CParam::Value(*v),
                Param::Value(_) => {
                    return Err(DynamicsError::InvalidModel(format!(
                        "rotor {}: non-finite parameter",
                        s.id
                    )));
                }
                Param::Control { control } => CParam::Control(control_index(control)?),
            })
        };
        Ok(Self {
            r_b: struct_to_body_axes(&(Vec3::from(s.hub_struct) - cg_struct)),
            u_b: struct_to_body_axes(&u.normalize()),
            sense: match s.rotation {
                RotationSense::RightHanded => 1.0,
                RotationSense::LeftHanded => -1.0,
            },
            sigma: s.blades as f64 * s.chord / (PI * s.radius),
            area: PI * s.radius * s.radius,
            cl_max,
            cl_max_default: s.cl_max.is_none(),
            collective: cp(&s.collective)?,
            omega: cp(&s.omega)?,
            spec: s.clone(),
        })
    }

    /// Rotor thrust axis in body axes (unit).
    pub fn axis_body(&self) -> Vec3 {
        self.u_b
    }

    /// Disk area πR² (m²).
    pub fn disk_area(&self) -> f64 {
        self.area
    }

    /// Solidity σ.
    pub fn solidity(&self) -> f64 {
        self.sigma
    }

    /// Blade-section maximum lift coefficient used for the stall flag.
    pub fn cl_max(&self) -> f64 {
        self.cl_max
    }

    /// True when the spec gave no `cl_max` and [`DEFAULT_CL_MAX`] is used.
    pub fn cl_max_is_default(&self) -> bool {
        self.cl_max_default
    }

    /// Blade-section Reynolds number at 0.75 R from rotation alone,
    /// `Re_75 = ρ (0.75 Ω R) c / μ(T)`, with Sutherland's viscosity law
    /// (`aeroforge_atmos::isa::sutherland_viscosity`). Density `rho` (kg/m³), rotor speed
    /// `omega` (rad/s), temperature `temperature` (K). Edgewise and inflow velocities are
    /// ignored (they change the section speed by a factor `√(1 + …)` of order 1 within the
    /// model's validity `μ ≤ mu_max`).
    pub fn reynolds_75(&self, rho: f64, omega: f64, temperature: f64) -> f64 {
        let s = &self.spec;
        rho * 0.75 * omega.abs() * s.radius * s.chord
            / aeroforge_atmos::isa::sutherland_viscosity(temperature)
    }

    /// Operating point for density `rho`, rotor speed `omega` (rad/s), collective `theta0`
    /// (rad), axial velocity `v_c` (m/s, positive in the thrust direction = climb) and edgewise
    /// speed `v_edge` (m/s, ≥ 0). See module docs for the equations.
    pub fn operating_point(
        &self,
        rho: f64,
        omega: f64,
        theta0: f64,
        v_c: f64,
        v_edge: f64,
    ) -> RotorState {
        let s = &self.spec;
        if omega.is_nan() || omega <= 0.0 || rho.is_nan() || rho <= 0.0 {
            return RotorState {
                v_climb: v_c,
                ..Default::default()
            };
        }
        let vt = omega * s.radius;
        let lc = v_c / vt;
        let mu = v_edge.abs() / vt;
        let sa = self.sigma * s.lift_slope;
        let mu2 = mu * mu;
        let theta_eff = theta0 / 3.0 * (1.0 + 1.5 * mu2) + s.twist / 4.0 * (1.0 + mu2);
        let mut invalid = mu > s.mu_max;
        let margin = theta_eff - lc / 2.0;
        let p0 = rho * self.area * vt * vt * vt * self.sigma * s.cd0 / 8.0;
        if margin.is_nan() || margin <= 0.0 {
            // BET thrust ≤ 0 even without induced inflow: the positive-thrust solution does
            // not exist; thrust set to zero (continuous: C_T → 0 at the boundary) and flagged.
            // The spinning blades still absorb the profile power: P = T(V_c + κv_i) + P_0 with
            // T = 0 (continuous with θe − λ_c/2 → 0⁺).
            return RotorState {
                v_climb: v_c,
                mu,
                power: p0,
                torque: p0 / omega,
                invalid: true,
                ..Default::default()
            };
        }
        let (lambda, ct, regime, exact) = if mu <= 0.0 {
            let (l, c, r) = solve_axial(sa, theta_eff, lc);
            (l, c, r, true)
        } else {
            solve_edgewise(sa, theta_eff, lc, mu)
        };
        let li = lambda - lc;
        let thrust = ct * rho * self.area * vt * vt;
        let vi = li * vt;
        let vh = (thrust.max(0.0) / (2.0 * rho * self.area)).sqrt();
        // hover reference at the same ρ, Ω and collective (closed form, λ_c = μ = 0)
        let te0 = theta0 / 3.0 + s.twist / 4.0;
        let v_hover = if te0 > 0.0 {
            let (bq0, cq0) = (sa / 8.0, sa / 4.0 * te0);
            2.0 * cq0 / (bq0 + (bq0 * bq0 + 4.0 * cq0).sqrt()) * vt
        } else {
            0.0
        };
        let (descent_ratio, edgewise_ratio) = if vh > 0.0 {
            (v_c / vh, v_edge.abs() / vh)
        } else {
            (0.0, 0.0)
        };
        let vrs_thrust = descent_ratio >= -2.0 && edgewise_ratio < VRS_EDGEWISE_LIMIT;
        let vrs_hover = v_c >= -2.0 * v_hover && v_edge.abs() < VRS_EDGEWISE_LIMIT * v_hover;
        if v_c < 0.0 && (vrs_thrust || vrs_hover) {
            invalid = true;
        }
        let alpha_75 = theta0 + 0.75 * s.twist - lambda / 0.75;
        let cl_mean = 6.0 * ct / (self.sigma * (1.0 + 1.5 * mu2));
        let stall = cl_mean > self.cl_max || s.lift_slope * alpha_75.abs() > self.cl_max;
        if stall || !exact || ct <= 0.0 || li < 0.0 {
            invalid = true;
        }
        let power = thrust * (v_c + s.kappa * vi) + p0;
        RotorState {
            thrust,
            v_induced: vi,
            v_climb: v_c,
            power,
            torque: power / omega,
            ct,
            lambda,
            mu,
            invalid,
            regime,
            descent_ratio,
            edgewise_ratio,
            v_hover,
            alpha_75,
            cl_mean,
            stall,
            root_on_law_jump: !exact,
        }
    }

    /// Operating point at an evaluation context.
    pub fn state_at(&self, ctx: &EvalContext<'_>) -> RotorState {
        let v_hub = ctx.v_rel_b + ctx.omega_b.cross(&self.r_b);
        let v_c = v_hub.dot(&self.u_b);
        let v_edge = (v_hub - self.u_b * v_c).norm();
        self.operating_point(
            ctx.atmosphere.density,
            self.omega.get(ctx.controls),
            self.collective.get(ctx.controls),
            v_c,
            v_edge,
        )
    }
}

impl ForceElement for RotorElement {
    fn name(&self) -> &str {
        &self.spec.id
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        let st = self.state_at(ctx);
        if st.invalid {
            out.flags |= flags::ROTOR_VALIDITY;
        }
        if self.cl_max_default
            && self.reynolds_75(
                ctx.atmosphere.density,
                self.omega.get(ctx.controls),
                ctx.atmosphere.temperature,
            ) < CL_MAX_DEFAULT_MIN_RE
        {
            out.flags |= flags::ROTOR_CL_MAX_DEFAULT_LOW_RE;
        }
        let f = self.u_b * st.thrust;
        out.force_b += f;
        out.moment_b += self.r_b.cross(&f) - self.u_b * (self.sense * st.torque);
        let om = self.omega.get(ctx.controls);
        if self.spec.polar_inertia > 0.0 && om > 0.0 {
            let h = self.u_b * (self.spec.polar_inertia * om * self.sense);
            out.moment_b -= ctx.omega_b.cross(&h);
        }
        out.power += st.power;
        out.thrust += st.thrust;
    }
}

/// Buoyancy element (lighter-than-air): `F_ned = −ρ(h)·Vol·g_ned` acting at the centre of
/// buoyancy. Added (apparent) mass and hull aerodynamics are **not** modelled.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BuoyancySpec {
    /// Identifier.
    #[serde(default = "buoy_id")]
    pub id: String,
    /// Displaced volume (m³).
    pub volume: f64,
    /// Centre of buoyancy, structural frame (m).
    pub center_struct: [f64; 3],
}

fn buoy_id() -> String {
    "buoyancy".into()
}

/// Compiled buoyancy element.
#[derive(Debug, Clone)]
pub struct BuoyancyElement {
    id: String,
    volume: f64,
    r_b: Vec3,
}

impl BuoyancyElement {
    /// Compile.
    pub fn new(s: &BuoyancySpec, cg_struct: &Vec3) -> Result<Self> {
        if !(s.volume.is_finite() && s.volume >= 0.0)
            || s.center_struct.iter().any(|v| !v.is_finite())
        {
            return Err(DynamicsError::InvalidModel(format!(
                "buoyancy {}: volume must be ≥ 0 and centre finite",
                s.id
            )));
        }
        Ok(Self {
            id: s.id.clone(),
            volume: s.volume,
            r_b: struct_to_body_axes(&(Vec3::from(s.center_struct) - cg_struct)),
        })
    }
}

impl ForceElement for BuoyancyElement {
    fn name(&self) -> &str {
        &self.id
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        let f = -ctx.gravity_b * (ctx.atmosphere.density * self.volume);
        out.force_b += f;
        out.moment_b += self.r_b.cross(&f);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The closed form of each descent branch agrees with the bisection on the unique root
    /// (tolerance 1e-12 relative: both are exact up to rounding; the bisection runs to
    /// adjacent floating-point numbers).
    #[test]
    fn closed_forms_match_bisection_in_descent() {
        let sigma = 4.0 * 0.3 / (PI * 5.0);
        let sa = sigma * 5.73;
        let te = 0.2 / 3.0 - 0.14 / 4.0;
        let mut seen = [false; 3];
        for k in 1..=400 {
            let lc = -0.001 * k as f64;
            let (l1, c1, r1) = solve_axial(sa, te, lc);
            let (l2, c2, r2) = solve_axial_bisection(sa, te, lc);
            assert!((c1 - c2).abs() <= 1e-12 * c2, "λc {lc}: C_T {c1} vs {c2}");
            assert!(
                (l1 - l2).abs() <= 1e-12 * c2.sqrt(),
                "λc {lc}: λ {l1} vs {l2}"
            );
            assert_eq!(r1, r2, "λc {lc}");
            match r1 {
                InflowRegime::VortexRingMomentum => seen[0] = true,
                InflowRegime::TurbulentWakeEmpirical => seen[1] = true,
                InflowRegime::WindmillBrake => seen[2] = true,
                _ => {}
            }
        }
        assert_eq!(
            seen, [true; 3],
            "sweep must cover all three descent branches"
        );
    }
}
