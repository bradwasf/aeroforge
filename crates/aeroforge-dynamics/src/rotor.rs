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
//! BEMT of Leishman 2006, ch. 2–3):
//! * blade element, uniform inflow, untapered blade with linear twist:
//!   `C_T = (σa/2)(θ0/3 + θ_tw/4 − λ/2)`
//! * axial momentum (climb/hover): `C_T = 2 λ_i (λ_i + λ_c)`, `λ = λ_c + λ_i`
//! * eliminating `C_T`: `λ² + (σa/8 − λ_c) λ − (σa/4)(θ0/3 + θ_tw/4) = 0` (positive root),
//!   `λ_c = V_c/(ΩR)`, `V_c` = component of the hub's air-relative velocity along the axis.
//! * `T = C_T ρ A (ΩR)²`, `A = πR²`; `v_i = λ_i ΩR`;
//!   power `P = T (V_c + κ v_i) + ρ A (ΩR)³ σ cd0/8`; shaft torque `Q = P/Ω`.
//! * On the airframe: force `T·u_b` at the hub; reaction torque `−s·Q·u_b`
//!   (`s = +1` right-handed); gyroscopic moment `−ω_b × (I_p Ω s u_b)` if a polar inertia is
//!   given (rotor speed treated as constant in that term).
//!
//! Validity (flagged with `ROTOR_VALIDITY`, model still evaluated): descent with
//! `−2 v_h ≤ V_c < 0` (vortex-ring/turbulent-wake states where momentum theory is invalid),
//! edgewise advance ratio `μ > mu_max` (forward-flight inflow, H-force and flapping are not
//! modelled), or effective pitch `θ0/3 + θ_tw/4 − λ_c/2 ≤ 0` (thrust set to zero).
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
        let bq = sa / 8.0 - lc;
        let cq = sa / 4.0 * theta_eff;
        // positive root of λ² + bq λ − cq = 0; cq > 0 because θ_eff > 0 here;
        // use the cancellation-free form when bq > 0.
        let disc = (bq * bq + 4.0 * cq).sqrt();
        let lambda = if bq > 0.0 {
            2.0 * cq / (bq + disc)
        } else {
            (-bq + disc) / 2.0
        };
        let li = lambda - lc;
        let ct = sa / 2.0 * (theta_eff - lambda / 2.0);
        let thrust = ct * rho * self.area * vt * vt;
        let vi = li * vt;
        let vh = (thrust.max(0.0) / (2.0 * rho * self.area)).sqrt();
        if v_c < 0.0 && v_c >= -2.0 * vh {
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
