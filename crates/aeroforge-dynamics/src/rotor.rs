//! Rotor / propeller force element: blade-element + uniform-inflow momentum theory (BEMT) for
//! hover and axial flight.
//!
//! Geometry: hub at `hub_struct`; unit thrust axis `axis_struct` (direction of positive
//! thrust); rotation sense `right_handed` (spin vector `+Ω·axis`) or `left_handed`
//! (`−Ω·axis`). Rectangular blades: `blades` × chord `c`, radius `R`, solidity
//! `σ = N c/(πR)`, lift-curve slope `a` (1/rad), linear twist `θ_tw` (tip minus root, rad),
//! root collective `θ0` (rad), profile drag `cd0`, induced-power factor `κ`.
//!
//! Equations (derived in docs/modules/dynamics.md §6, following the classical hover/axial
//! BEMT of Leishman 2006, ch. 2–3; that text was not opened — every relation is re-derived in
//! the module doc):
//! * blade element, uniform inflow, untapered blade with linear twist:
//!   `C_T = (σa/2)(θ0/3 + θ_tw/4 − λ/2)`, `λ = λ_c + λ_i`, `λ_c = V_c/(ΩR)`, `λ_i = v_i/(ΩR)`;
//!   `V_c` = component of the hub's air-relative velocity along the thrust axis (positive = climb).
//! * induced velocity from an axial inflow law written with `x = V_c/v_h`,
//!   `v_h = √(T/(2ρA))` of the **same** thrust (`λ_h = √(C_T/2)`), and
//!   `G(x) = (V_c + v_i)/v_h` (total flow through the disk):
//!   - `x ≥ −1`: momentum theory, normal-working root, `G = x/2 + √(x²/4 + 1)`
//!     (equivalently `C_T = 2λ_i λ`, solved in closed form with the BET as
//!     `λ² + (σa/8 − λ_c) λ − (σa/4)(θ0/3 + θ_tw/4) = 0`, positive root). For `−1 ≤ x < 0`
//!     (vortex-ring state) momentum theory is not valid; the root is kept as the estimate used
//!     by Johnson (2004) for small descent rates and the sample is **flagged**.
//!   - `−2 < x < −1` (vortex-ring / turbulent-wake states): the empirical baseline curve
//!     `G = x(a x² − b)`, `a = √5/6 ≈ 0.373`, `b = (4√5 − 3)/6 ≈ 0.991` (Johnson 2004, p. 14,
//!     "simpler baseline model", axial-flow case `V_x = 0`). The two coefficients are the unique
//!     cubic of that form matching momentum theory at `x = −1` (normal-working root) and
//!     `x = −2` (windmill-brake root); this is re-derived in the module doc and checked in a
//!     test. **Flagged** (empirical, low confidence; D-015 model-form uncertainty).
//!   - `x ≤ −2`: windmill-brake branch of momentum theory, flow upward everywhere:
//!     `C_T = −2λ_i λ` (`λ < 0`), `G = x/2 − √(x²/4 − 1)`; with the BET
//!     `λ² − (λ_c + σa/8) λ + (σa/4)(θ0/3 + θ_tw/4) = 0`, root with `λ ≤ λ_c/2`.
//!
//!   `G` is continuous and strictly increasing, and `λ_h·G(λ_c/λ_h)` is strictly increasing in
//!   `λ_h` on every branch, so the BET/inflow system has exactly one solution (module doc §6).
//!   The closed form of each branch is tried and accepted if its `x` lies in that branch;
//!   a bisection on `λ_h` is the fallback (rounding at a branch boundary).
//! * `T = C_T ρ A (ΩR)²`, `A = πR²`; `v_i = λ_i ΩR`;
//!   power `P = T (V_c + κ v_i) + ρ A (ΩR)³ σ cd0/8`; shaft torque `Q = P/Ω`.
//! * On the airframe: force `T·u_b` at the hub; reaction torque `−s·Q·u_b`
//!   (`s = +1` right-handed); gyroscopic moment `−ω_b × (I_p Ω s u_b)` if a polar inertia is
//!   given (rotor speed treated as constant in that term).
//!
//! Validity (flagged with `ROTOR_VALIDITY`, model still evaluated):
//! * descent in the vortex-ring / turbulent-wake range `−2 ≤ V_c/v_h < 0`, tested with `v_h`
//!   of the solved thrust **and** with `v_h,hover` of the hover solution at the same ρ, Ω and
//!   collective (the second test is implied by the first because thrust rises monotonically
//!   with descent rate at fixed collective, and is kept as an explicit guard);
//! * edgewise advance ratio `μ > mu_max` (forward-flight inflow, H-force and flapping are not
//!   modelled);
//! * effective pitch `θ0/3 + θ_tw/4 − λ_c/2 ≤ 0` (thrust set to zero).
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
    /// Edgewise advance-ratio validity limit (default 0.1).
    #[serde(default = "mu_max_default")]
    pub mu_max: f64,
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
    /// Axial inflow regime used.
    pub regime: InflowRegime,
    /// `x = V_c/v_h` with `v_h = √(T/(2ρA))` of this sample's thrust (0 if no thrust).
    pub descent_ratio: f64,
    /// Hover induced velocity `v_h,hover` (m/s) at the same ρ, Ω and collective (0 if none).
    pub v_hover: f64,
    /// Blade-section angle of attack at 0.75 R, `θ0 + 0.75 θ_tw − λ/0.75` (rad; small-angle
    /// inflow). Diagnostic only: the model has no stall, so a large value (e.g. in fast
    /// windmill-brake descent at positive collective) means the linear-lift BET is outside
    /// its domain; it is reported, not flagged, because the rotor spec carries no stall data.
    pub alpha_75: f64,
}

/// Axial inflow regime of the rotor model (see module docs for the equations).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum InflowRegime {
    /// No thrust solution (zero rotor speed or density, or non-positive blade pitch).
    #[default]
    NoThrust,
    /// Climb or hover (`V_c ≥ 0`): momentum theory, normal working state.
    NormalWorking,
    /// Slow descent `−1 ≤ V_c/v_h < 0`: momentum normal-working root (flagged).
    VortexRingMomentum,
    /// `−2 < V_c/v_h < −1`: Johnson (2004) empirical baseline curve (flagged).
    TurbulentWakeEmpirical,
    /// `V_c/v_h ≤ −2`: windmill-brake branch of momentum theory.
    WindmillBrake,
}

/// Coefficients `(a, b)` of the empirical baseline inflow curve
/// `(V_c + v_i)/v_h = x(a x² − b)`, `x = V_c/v_h` (Johnson 2004, p. 14): `a = √5/6`,
/// `b = (4√5 − 3)/6`. Derivation: matching momentum theory at `x = −2` (windmill-brake root,
/// `G = −1`) gives `4a − b = 1/2`; at `x = −1` (normal-working root, `G = (√5 − 1)/2`) gives
/// `b − a = (√5 − 1)/2`.
pub fn vrs_baseline_coefficients() -> (f64, f64) {
    let r5 = 5f64.sqrt();
    (r5 / 6.0, (4.0 * r5 - 3.0) / 6.0)
}

/// Total axial flow through the disk scaled by `v_h`, `G(x) = (V_c + v_i)/v_h`, of the inflow
/// law used by the rotor element (`x = V_c/v_h`; see module docs).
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

/// Solution `(λ, C_T, regime)` of the BET + axial inflow law for `sa = σa`,
/// `te = θ0/3 + θ_tw/4 > λ_c/2`, `te > 0`.
fn solve_axial(sa: f64, te: f64, lc: f64) -> (f64, f64, InflowRegime) {
    const TOL: f64 = 1e-9;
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
/// `R(0+) < 0` (module doc §6), so the root is unique. Fallback of [`solve_axial`]; also used
/// by the unit test that cross-checks the closed forms.
fn solve_axial_bisection(sa: f64, te: f64, lc: f64) -> (f64, f64, InflowRegime) {
    let r = |lh: f64| 2.0 * lh * lh - sa / 2.0 * (te - lh * axial_inflow_ratio(lc / lh) / 2.0);
    let mut hi = (sa * te).sqrt().max(-lc).max(1e-12);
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

/// Compiled rotor element.
#[derive(Debug, Clone)]
pub struct RotorElement {
    spec: RotorSpec,
    r_b: Vec3,
    u_b: Vec3,
    sense: f64,
    sigma: f64,
    area: f64,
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

    /// Operating point for density `rho`, rotor speed `omega` (rad/s), collective `theta0`
    /// (rad), axial velocity `v_c` (m/s, positive in the thrust direction = climb) and edgewise
    /// speed `v_edge` (m/s). See module docs for the equations.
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
        let mu = v_edge / vt;
        let sa = self.sigma * s.lift_slope;
        let theta_eff = theta0 / 3.0 + s.twist / 4.0;
        let mut invalid = mu > s.mu_max;
        if theta_eff <= 0.0 || theta_eff - lc / 2.0 <= 0.0 {
            // Non-positive pitch, or BET thrust ≤ 0 even without induced inflow: the
            // positive-thrust momentum branch does not apply; thrust set to zero and flagged.
            return RotorState {
                v_climb: v_c,
                mu,
                invalid: true,
                ..Default::default()
            };
        }
        let (lambda, ct, regime) = solve_axial(sa, theta_eff, lc);
        let li = lambda - lc;
        let thrust = ct * rho * self.area * vt * vt;
        let vi = li * vt;
        let vh = (thrust.max(0.0) / (2.0 * rho * self.area)).sqrt();
        // hover reference at the same ρ, Ω and collective (closed form, λ_c = 0)
        let (bq0, cq0) = (sa / 8.0, sa / 4.0 * theta_eff);
        let v_hover = 2.0 * cq0 / (bq0 + (bq0 * bq0 + 4.0 * cq0).sqrt()) * vt;
        let descent_ratio = if vh > 0.0 { v_c / vh } else { 0.0 };
        if v_c < 0.0 && (descent_ratio >= -2.0 || v_c >= -2.0 * v_hover) {
            invalid = true;
        }
        if ct <= 0.0 || li < 0.0 {
            invalid = true;
        }
        let p0 = rho * self.area * vt * vt * vt * self.sigma * s.cd0 / 8.0;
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
            v_hover,
            alpha_75: theta0 + 0.75 * s.twist - lambda / 0.75,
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
