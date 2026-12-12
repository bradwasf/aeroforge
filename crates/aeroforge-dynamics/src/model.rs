//! Vehicle dynamics model: rigid body + controls/actuators + force elements, and the flat-Earth
//! 6-DOF equations of motion.
//!
//! State vector (docs/conventions.md): `x = [pN, pE, pD, u, v, w, q0, q1, q2, q3, p, q, r]`
//! followed by one state per **lagged** actuator (controls with `tau > 0`), in control order.
//!
//! Equations (Stevens, Lewis & Johnson 2016, ch. 1–2, flat-Earth body-axis form):
//! ```text
//! ṗ_ned = C_nb v_b
//! v̇_b   = F_b/m + C_bn g_ned − ω_b × v_b
//! q̇     = ½ q ⊗ [0, ω_b]
//! ω̇_b   = J⁻¹ (M_b − ω_b × J ω_b)
//! δ̇_i   = sat_rate( (sat_pos(δ_cmd,i) − δ_i) / τ_i )      (lagged actuators)
//! ```
//! `F_b`, `M_b` are the sums of all force-element contributions (moments about the CG).
//! `C_nb` is computed from the normalised quaternion; the kinematics use the raw quaternion
//! (linear in q), so the norm drifts only through integration error and is projected back after
//! each step by the simulator. Mass and inertia are constant.
//!
//! α̇ coupling: aero elements may depend linearly on α̇ (`CL_α̇`, `Cm_α̇`). With the air-relative
//! velocity `v_r = v_b − C_bn w_ned` and a wind that is constant along the path,
//! `v̇_r = v̇_b + ω × (C_bn w_ned)` and `α̇ = (u_r ẇ_r − w_r u̇_r)/(u_r² + w_r²)`. Because
//! `F = F₀ + F_α̇·α̇`, this is a scalar linear equation `α̇ = α̇₀ + k·α̇` with
//! `k = (u_r F_α̇,z − w_r F_α̇,x)/(m(u_r²+w_r²))`, solved exactly: `α̇ = α̇₀/(1 − k)`.
//!
//! Rate bound (D3): the α̇ terms are linear only for `|α̇̂| = |α̇|c̄/(2V) ≤ nondim_rate_max`,
//! i.e. `|α̇| ≤ L = nondim_rate_max·2V/c̄` (the smallest `L` over the elements with α̇ terms).
//! Beyond it the terms are evaluated at `±L`, so the equation becomes
//! `α̇ = α̇₀ + k·clamp(α̇, −L, L)`. For `1 − k > 0` the map `α̇ − k·clamp(α̇)` is strictly
//! increasing, so the root is unique: `α̇₀/(1 − k)` if its magnitude is ≤ L, otherwise
//! `α̇ = α̇₀ + k·s·L` with `s = sign(α̇₀/(1 − k))` (flag `NONDIM_RATE_CLAMPED`). The α̇ force is
//! then at most `q̄S|CL_α̇|·nondim_rate_max` and vanishes like V² as V → 0. For `|1 − k| < 1e-6`,
//! or `k > 1` with the bound active (no unique root), the α̇ terms are dropped and the sample
//! is flagged `ALPHA_DOT_SINGULAR`; the same flag marks near-pure sideslip
//! (`u_r² + w_r² ≤ V_MIN_AERO²`), where α and α̇ are undefined. The reported `alpha_dot` is the
//! kinematic α̇ (not clamped).
use crate::aero::{
    AeroTable, AeroTableElement, DerivativeElement, DerivativeModel, ReferenceGeometry,
};
use crate::aero_buildup::{AeroBuildup, AeroBuildupElement};
use crate::element::{ElementOutput, EvalContext, ForceElement, V_MIN_AERO, flags};
use crate::environment::{AtmosphereSample, Environment};
use crate::error::{DynamicsError, Result};
use crate::mass::MassProperties;
use crate::propulsion::{PropulsionElement, PropulsionTable};
use crate::rotor::{BuoyancyElement, BuoyancySpec, RotorElement, RotorSpec};
use aeroforge_core::constants::G0;
use aeroforge_core::{Mat3, Vec3};
use nalgebra::{Quaternion, UnitQuaternion};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Number of rigid-body states.
pub const N_RIGID: usize = 13;
/// Maximum number of controls (stack buffers in the hot loop).
pub const MAX_CONTROLS: usize = 32;
/// Altitude scale (m) of [`AircraftDynamicsModel::altitude_scale`] for models without
/// altitude-tabulated elements: 10 km, so that the monitor's 5 % cap corresponds to 500 m,
/// the altitude change over which the US 1976 density changes by ≈ 5 % near sea level (its
/// density scale height is ≈ 9–10 km).
pub const DEFAULT_ALTITUDE_SCALE: f64 = 10_000.0;

/// State indices.
pub mod idx {
    /// North position (m).
    pub const PN: usize = 0;
    /// East position (m).
    pub const PE: usize = 1;
    /// Down position (m).
    pub const PD: usize = 2;
    /// Body x velocity (m/s).
    pub const U: usize = 3;
    /// Body y velocity (m/s).
    pub const V: usize = 4;
    /// Body z velocity (m/s).
    pub const W: usize = 5;
    /// Quaternion scalar part.
    pub const Q0: usize = 6;
    /// Roll rate (rad/s).
    pub const P: usize = 10;
    /// Pitch rate (rad/s).
    pub const Q: usize = 11;
    /// Yaw rate (rad/s).
    pub const R: usize = 12;
    /// Names of the 13 rigid-body states.
    pub const NAMES: [&str; 13] = [
        "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r",
    ];
    /// Units of the 13 rigid-body states.
    pub const UNITS: [&str; 13] = [
        "m", "m", "m", "m/s", "m/s", "m/s", "-", "-", "-", "-", "rad/s", "rad/s", "rad/s",
    ];
}

/// Whether trim treats a control as an unknown by default.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum TrimRole {
    /// Solved for by trim (default).
    #[default]
    Free,
    /// Held at its default value unless the trim spec says otherwise.
    Fixed,
}

/// Control (and actuator) definition.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ControlSpec {
    /// Unique name (e.g. "elevator", "throttle", "omega_1").
    pub name: String,
    /// Unit label (e.g. "rad", "-", "rad/s").
    #[serde(default)]
    pub unit: String,
    /// Lower position limit (None = unlimited).
    #[serde(default)]
    pub min: Option<f64>,
    /// Upper position limit (None = unlimited).
    #[serde(default)]
    pub max: Option<f64>,
    /// Rate limit magnitude (unit/s; requires `tau > 0`).
    #[serde(default)]
    pub rate_max: Option<f64>,
    /// First-order lag time constant (s); 0 = ideal actuator (no state).
    #[serde(default)]
    pub tau: f64,
    /// Default command (used when not trimmed or scheduled).
    #[serde(default)]
    pub default: f64,
    /// Trim role.
    #[serde(default)]
    pub trim: TrimRole,
}

/// Force-element specification (JSON `"type"` tag).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ElementSpec {
    /// Contract-v1 aero table; `control_map` maps table control names → model control names
    /// (identity by default).
    AeroTable {
        /// Element name.
        #[serde(default = "aero_name")]
        name: String,
        /// The table.
        table: Box<AeroTable>,
        /// Table → model control-name map.
        #[serde(default)]
        control_map: BTreeMap<String, String>,
    },
    /// Body-axis coefficient build-up, contract `aeroforge.aero_buildup/1`; `control_map` maps
    /// the contract's `control:<name>` names → model control names (identity by default).
    AeroBuildup {
        /// Element name.
        #[serde(default = "aero_name")]
        name: String,
        /// The build-up document.
        table: Box<AeroBuildup>,
        /// Contract → model control-name map.
        #[serde(default)]
        control_map: BTreeMap<String, String>,
    },
    /// Classical stability derivatives.
    Derivatives {
        /// Element name.
        #[serde(default = "aero_name")]
        name: String,
        /// Derivatives.
        derivatives: Box<DerivativeModel>,
    },
    /// Contract-v1 propulsion table; `throttle_controls` maps engine id → model control
    /// (default "throttle" for every engine).
    PropulsionTable {
        /// Element name.
        #[serde(default = "prop_name")]
        name: String,
        /// The table.
        table: Box<PropulsionTable>,
        /// Engine id → control name.
        #[serde(default)]
        throttle_controls: BTreeMap<String, String>,
    },
    /// Rotor / propeller (BEMT, hover and axial flight).
    Rotor(Box<RotorSpec>),
    /// Buoyancy (lighter-than-air).
    Buoyancy(BuoyancySpec),
}

fn aero_name() -> String {
    "aero".into()
}
fn prop_name() -> String {
    "propulsion".into()
}

/// Schema id of the dynamics model JSON.
pub const MODEL_SCHEMA: &str = "aeroforge.dynamics_model/1";

/// JSON model specification (`"schema": "aeroforge.dynamics_model/1"`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelSpec {
    /// Must equal [`MODEL_SCHEMA`].
    pub schema: String,
    /// Model name.
    pub name: String,
    /// Vehicle class label (free text, e.g. "fixed_wing", "multirotor").
    #[serde(default)]
    pub vehicle_class: Option<String>,
    /// Free-text description (state clearly if the data are fictional/academic).
    #[serde(default)]
    pub description: Option<String>,
    /// Model-level reference geometry (default for derivative elements).
    #[serde(default)]
    pub reference: Option<ReferenceGeometry>,
    /// Mass properties.
    pub mass: MassProperties,
    /// Controls / actuators.
    #[serde(default)]
    pub controls: Vec<ControlSpec>,
    /// Force elements.
    #[serde(default)]
    pub elements: Vec<ElementSpec>,
    /// Provenance (opaque).
    #[serde(default)]
    pub provenance: Option<serde_json::Value>,
}

/// Compiled control.
#[derive(Debug, Clone, PartialEq)]
pub struct Control {
    /// Specification.
    pub spec: ControlSpec,
    /// Lower limit (−∞ if none).
    pub min: f64,
    /// Upper limit (+∞ if none).
    pub max: f64,
    /// Rate limit (+∞ if none).
    pub rate_max: f64,
    /// Index of the actuator state in the full state vector (lagged actuators only).
    pub state_index: Option<usize>,
}

impl Control {
    /// Clamp a value to the position limits.
    pub fn saturate(&self, v: f64) -> f64 {
        v.clamp(self.min, self.max)
    }
}

/// Full evaluation of the equations of motion at one point.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Evaluation {
    /// Rigid-body state derivative.
    pub xdot: [f64; N_RIGID],
    /// Total external (non-gravitational) force, body axes (N).
    pub force_b: Vec3,
    /// Total moment about the CG, body axes (N·m).
    pub moment_b: Vec3,
    /// Air-relative velocity, body axes (m/s).
    pub v_rel_b: Vec3,
    /// Airspeed (m/s).
    pub airspeed: f64,
    /// α (rad).
    pub alpha: f64,
    /// β (rad).
    pub beta: f64,
    /// α̇ (rad/s) (constant-wind assumption, see module docs).
    pub alpha_dot: f64,
    /// Air-relative acceleration `v̇_r` in body axes (m/s²).
    pub v_rel_dot_b: Vec3,
    /// Mach.
    pub mach: f64,
    /// Dynamic pressure (Pa).
    pub qbar: f64,
    /// Geometric altitude (m).
    pub altitude: f64,
    /// Atmosphere.
    pub atmosphere: AtmosphereSample,
    /// Gravity in NED (m/s²).
    pub gravity_ned: Vec3,
    /// Wind in NED (m/s).
    pub wind_ned: Vec3,
    /// Specific force `F/m` in body axes (m/s²) (what an accelerometer at the CG measures).
    pub specific_force_b: Vec3,
    /// Flags ([`flags`]).
    pub flags: u32,
    /// Fuel flow (kg/s).
    pub fuel_flow: f64,
    /// Power (W).
    pub power: f64,
    /// Thrust sum (N).
    pub thrust: f64,
}

impl Evaluation {
    /// Load factors `[n_x, n_y, n_z] = [f_x, f_y, −f_z]/g0` (g0 = 9.80665 m/s²; `n_z = 1` in
    /// level unaccelerated flight with standard gravity).
    pub fn load_factors(&self) -> Vec3 {
        Vec3::new(
            self.specific_force_b.x,
            self.specific_force_b.y,
            -self.specific_force_b.z,
        ) / G0
    }
}

/// Compiled vehicle dynamics model.
#[derive(Debug)]
pub struct AircraftDynamicsModel {
    /// Name.
    pub name: String,
    /// Mass properties.
    pub mass: MassProperties,
    j: Mat3,
    j_inv: Mat3,
    controls: Vec<Control>,
    elements: Vec<Box<dyn ForceElement>>,
    n_states: usize,
    spec: Option<ModelSpec>,
}

impl AircraftDynamicsModel {
    /// Parse and compile a JSON model.
    pub fn from_json(s: &str) -> Result<Self> {
        let spec: ModelSpec = serde_json::from_str(s)?;
        Self::from_spec(spec)
    }

    /// Compile a model specification.
    pub fn from_spec(spec: ModelSpec) -> Result<Self> {
        if spec.schema != MODEL_SCHEMA {
            return Err(DynamicsError::InvalidModel(format!(
                "schema '{}' is not '{MODEL_SCHEMA}'",
                spec.schema
            )));
        }
        let mut m = Self::new_rigid_body(&spec.name, spec.mass, spec.controls.clone())?;
        let cg = m.mass.cg();
        for e in &spec.elements {
            let el: Box<dyn ForceElement> = match e {
                ElementSpec::AeroTable {
                    name,
                    table,
                    control_map,
                } => {
                    let f = |n: &str| {
                        let mn = control_map.get(n).map_or(n, |s| s.as_str());
                        m.control_index(mn)
                    };
                    Box::new(AeroTableElement::new(name, table, &f, &cg)?)
                }
                ElementSpec::AeroBuildup {
                    name,
                    table,
                    control_map,
                } => {
                    let f = |n: &str| {
                        let mn = control_map.get(n).map_or(n, |s| s.as_str());
                        m.control_index(mn)
                    };
                    Box::new(AeroBuildupElement::new(name, table, &f, &cg)?)
                }
                ElementSpec::Derivatives { name, derivatives } => {
                    let f = |n: &str| m.control_index(n);
                    Box::new(DerivativeElement::new(
                        name,
                        derivatives,
                        spec.reference.as_ref(),
                        &f,
                        &cg,
                    )?)
                }
                ElementSpec::PropulsionTable {
                    name,
                    table,
                    throttle_controls,
                } => {
                    let f = |id: &str| {
                        let mn = throttle_controls.get(id).map_or("throttle", |s| s.as_str());
                        m.control_index(mn)
                    };
                    Box::new(PropulsionElement::new(name, table, &f, &cg)?)
                }
                ElementSpec::Rotor(r) => {
                    let f = |n: &str| m.control_index(n);
                    Box::new(RotorElement::new(r, &f, &cg)?)
                }
                ElementSpec::Buoyancy(b) => Box::new(BuoyancyElement::new(b, &cg)?),
            };
            m.elements.push(el);
        }
        m.spec = Some(spec);
        Ok(m)
    }

    /// A rigid body with controls and no force elements (add them with
    /// [`push_element`](Self::push_element)).
    pub fn new_rigid_body(
        name: &str,
        mass: MassProperties,
        controls: Vec<ControlSpec>,
    ) -> Result<Self> {
        mass.validate()?;
        if controls.len() > MAX_CONTROLS {
            return Err(DynamicsError::InvalidModel(format!(
                "at most {MAX_CONTROLS} controls supported, got {}",
                controls.len()
            )));
        }
        let mut cs = Vec::new();
        let mut n_states = N_RIGID;
        for c in controls {
            if cs.iter().any(|o: &Control| o.spec.name == c.name) || c.name.is_empty() {
                return Err(DynamicsError::InvalidModel(format!(
                    "control names must be unique and non-empty ('{}')",
                    c.name
                )));
            }
            let min = c.min.unwrap_or(f64::NEG_INFINITY);
            let max = c.max.unwrap_or(f64::INFINITY);
            let rate = c.rate_max.unwrap_or(f64::INFINITY);
            if min.is_nan() || max.is_nan() || min > max || !c.default.is_finite() {
                return Err(DynamicsError::InvalidModel(format!(
                    "control {}: need min ≤ max and finite default",
                    c.name
                )));
            }
            if !(c.tau.is_finite() && c.tau >= 0.0) || rate.is_nan() || rate <= 0.0 {
                return Err(DynamicsError::InvalidModel(format!(
                    "control {}: tau must be ≥ 0 and rate_max > 0",
                    c.name
                )));
            }
            if c.rate_max.is_some() && c.tau == 0.0 {
                return Err(DynamicsError::InvalidModel(format!(
                    "control {}: a rate limit needs an actuator state (tau > 0)",
                    c.name
                )));
            }
            let state_index = if c.tau > 0.0 {
                n_states += 1;
                Some(n_states - 1)
            } else {
                None
            };
            cs.push(Control {
                spec: c,
                min,
                max,
                rate_max: rate,
                state_index,
            });
        }
        let j = mass.inertia.tensor();
        let j_inv = j
            .try_inverse()
            .ok_or_else(|| DynamicsError::InvalidModel("singular inertia".into()))?;
        Ok(Self {
            name: name.to_string(),
            mass,
            j,
            j_inv,
            controls: cs,
            elements: Vec::new(),
            n_states,
            spec: None,
        })
    }

    /// Add a force element (extension point for custom physics).
    pub fn push_element(&mut self, e: Box<dyn ForceElement>) {
        self.elements.push(e);
    }

    /// Force elements.
    pub fn elements(&self) -> &[Box<dyn ForceElement>] {
        &self.elements
    }

    /// The JSON specification this model was built from (if any).
    pub fn spec(&self) -> Option<&ModelSpec> {
        self.spec.as_ref()
    }

    /// Index of a control by name.
    pub fn control_index(&self, name: &str) -> Result<usize> {
        self.controls
            .iter()
            .position(|c| c.spec.name == name)
            .ok_or_else(|| DynamicsError::InvalidModel(format!("unknown control '{name}'")))
    }

    /// Controls.
    pub fn controls(&self) -> &[Control] {
        &self.controls
    }

    /// Default control commands.
    pub fn default_controls(&self) -> Vec<f64> {
        self.controls.iter().map(|c| c.spec.default).collect()
    }

    /// Total state dimension (13 + lagged actuators).
    pub fn n_states(&self) -> usize {
        self.n_states
    }

    /// Names of all states.
    pub fn state_names(&self) -> Vec<String> {
        let mut v: Vec<String> = idx::NAMES.iter().map(|s| s.to_string()).collect();
        for c in &self.controls {
            if c.state_index.is_some() {
                v.push(format!("act_{}", c.spec.name));
            }
        }
        v
    }

    /// Inertia tensor about the CG (body axes).
    pub fn inertia(&self) -> &Mat3 {
        &self.j
    }

    /// Altitude scale (m) on which the force model's direct altitude dependence varies, for
    /// the fixed-step stability monitor (R4-3): the smallest altitude-breakpoint spacing of the
    /// propulsion tables (multilinear interpolation, so the slope changes at breakpoints), and
    /// [`DEFAULT_ALTITUDE_SCALE`] when the model has none. Density, speed of sound and gravity
    /// are watched directly; this covers the remaining altitude dependence.
    pub(crate) fn altitude_scale(&self) -> f64 {
        let mut s = DEFAULT_ALTITUDE_SCALE;
        if let Some(spec) = &self.spec {
            for e in &spec.elements {
                if let ElementSpec::PropulsionTable { table, .. } = e {
                    for en in &table.engines {
                        for w in en.axes.altitude.windows(2) {
                            let d = w[1] - w[0];
                            if d > 0.0 {
                                s = s.min(d);
                            }
                        }
                    }
                }
            }
        }
        s
    }

    /// Effective control positions from state and commands: lagged actuators use their state
    /// (clamped to limits), ideal ones the saturated command. Returns flags.
    pub fn effective_controls(&self, x: &[f64], cmd: &[f64], out: &mut [f64]) -> u32 {
        let mut fl = 0;
        for (i, c) in self.controls.iter().enumerate() {
            out[i] = match c.state_index {
                Some(k) => c.saturate(x[k]),
                None => {
                    let s = c.saturate(cmd[i]);
                    if (s - cmd[i]).abs() > 0.0 {
                        fl |= flags::CONTROL_POSITION_LIMIT;
                    }
                    s
                }
            };
        }
        fl
    }

    /// Actuator state derivatives into `xdot[13..]`. Returns flags.
    pub fn actuator_derivatives(&self, x: &[f64], cmd: &[f64], xdot: &mut [f64]) -> u32 {
        let mut fl = 0;
        for (i, c) in self.controls.iter().enumerate() {
            if let Some(k) = c.state_index {
                let target = c.saturate(cmd[i]);
                if (target - cmd[i]).abs() > 0.0 {
                    fl |= flags::CONTROL_POSITION_LIMIT;
                }
                let rate = (target - x[k]) / c.spec.tau;
                let lim = rate.clamp(-c.rate_max, c.rate_max);
                if (lim - rate).abs() > 0.0 {
                    fl |= flags::CONTROL_RATE_LIMIT;
                }
                xdot[k] = lim;
            }
        }
        fl
    }

    /// Exact actuator states after `s ≥ 0` s with the commands `cmd` held constant, starting
    /// from the full state `x0`; written into the actuator entries of `out` (other entries are
    /// untouched). See [`actuator_exact`].
    pub fn actuator_exact_states(&self, x0: &[f64], cmd: &[f64], s: f64, out: &mut [f64]) {
        for (i, c) in self.controls.iter().enumerate() {
            if let Some(k) = c.state_index {
                out[k] = actuator_exact(x0[k], c.saturate(cmd[i]), c.spec.tau, c.rate_max, s);
            }
        }
    }

    /// Evaluate the rigid-body equations at time `t`, state `x` (≥ 13 entries; extra entries
    /// ignored) and **effective** control positions `controls` (model order, no actuator
    /// dynamics or limits applied here).
    pub fn evaluate(
        &self,
        env: &dyn Environment,
        t: f64,
        x: &[f64],
        controls: &[f64],
    ) -> Evaluation {
        let pos = Vec3::new(x[0], x[1], x[2]);
        let v_b = Vec3::new(x[3], x[4], x[5]);
        let qraw = [x[6], x[7], x[8], x[9]];
        let omega = Vec3::new(x[10], x[11], x[12]);
        let uq =
            UnitQuaternion::from_quaternion(Quaternion::new(qraw[0], qraw[1], qraw[2], qraw[3]));
        let c_nb = uq.to_rotation_matrix().into_inner();
        let c_bn = c_nb.transpose();
        let altitude = -pos.z;
        let atm = env.atmosphere(altitude);
        let g_ned = env.gravity_ned(&pos);
        let wind_ned = env.wind_ned(t, &pos);
        let wind_b = c_bn * wind_ned;
        let v_rel = v_b - wind_b;
        let vt = v_rel.norm();
        let mut fl = 0u32;
        if !atm.in_domain {
            fl |= flags::ATMOSPHERE_OUT_OF_DOMAIN;
        }
        let (alpha, beta) = if vt >= V_MIN_AERO {
            (
                v_rel.z.atan2(v_rel.x),
                v_rel.y.atan2(v_rel.x.hypot(v_rel.z)),
            )
        } else {
            (0.0, 0.0)
        };
        let gravity_b = c_bn * g_ned;
        let ctx = EvalContext {
            t,
            altitude,
            atmosphere: atm,
            v_rel_b: v_rel,
            airspeed: vt,
            alpha,
            beta,
            mach: vt / atm.speed_of_sound,
            qbar: 0.5 * atm.density * vt * vt,
            omega_b: omega,
            gravity_b,
            controls,
        };
        let mut out = ElementOutput::default();
        for e in &self.elements {
            e.evaluate(&ctx, &mut out);
        }
        fl |= out.flags;
        let m = self.mass.mass;
        let mut force = out.force_b;
        let mut moment = out.moment_b;
        let mut vdot = force / m + gravity_b - omega.cross(&v_b);
        let jw = self.j * omega;
        let mut wdot = self.j_inv * (moment - omega.cross(&jw));
        // α̇ (exact solution of the linear implicit equation; see module docs)
        let uw2 = v_rel.x * v_rel.x + v_rel.z * v_rel.z;
        let mut vrdot = vdot + omega.cross(&wind_b);
        let mut alpha_dot = 0.0;
        let fa = out.force_per_alpha_dot;
        let has_ad = fa != Vec3::zeros() || out.moment_per_alpha_dot != Vec3::zeros();
        if vt >= V_MIN_AERO && uw2 > V_MIN_AERO * V_MIN_AERO {
            let ad0 = (v_rel.x * vrdot.z - v_rel.z * vrdot.x) / uw2;
            if has_ad {
                let k = (v_rel.x * fa.z - v_rel.z * fa.x) / (m * uw2);
                let lim = out.alpha_dot_limit;
                // α̇ terms are evaluated at clamp(α̇, ±lim) (|α̇̂| ≤ nondim_rate_max); the
                // equation α̇ = α̇₀ + k·clamp(α̇, ±lim) is solved exactly (module docs).
                let lin = if (1.0 - k).abs() < 1e-6 {
                    None
                } else {
                    Some(ad0 / (1.0 - k))
                };
                let solved = match lin {
                    Some(a) if a.abs() <= lim => Some((a, a)),
                    // monotone h(α̇) = α̇ − k·clamp(α̇) when 1 − k > 0: unique clamped root
                    Some(a) if 1.0 - k > 0.0 => {
                        let eff = a.signum() * lim;
                        // R3-3: a clamped α̇̂ is never reported as validated
                        fl |= flags::NONDIM_RATE_CLAMPED | flags::NONDIM_RATE_UNVALIDATED;
                        Some((ad0 + k * eff, eff))
                    }
                    _ => None,
                };
                match solved {
                    Some((a, eff)) => {
                        alpha_dot = a;
                        if a.abs() > out.alpha_dot_validated_limit {
                            fl |= flags::NONDIM_RATE_UNVALIDATED;
                        }
                        force += fa * eff;
                        moment += out.moment_per_alpha_dot * eff;
                        vdot += fa * (eff / m);
                        vrdot += fa * (eff / m);
                        wdot += self.j_inv * out.moment_per_alpha_dot * eff;
                    }
                    None => {
                        fl |= flags::ALPHA_DOT_SINGULAR;
                        alpha_dot = ad0;
                    }
                }
            } else {
                alpha_dot = ad0;
            }
        } else if vt >= V_MIN_AERO && has_ad {
            // near-pure sideslip: α (hence α̇) undefined; α̇ terms dropped and flagged (O7)
            fl |= flags::ALPHA_DOT_SINGULAR;
        }
        let pdot = c_nb * v_b;
        let qd = aeroforge_core::rotation::quat_derivative(qraw, omega);
        Evaluation {
            xdot: [
                pdot.x, pdot.y, pdot.z, vdot.x, vdot.y, vdot.z, qd[0], qd[1], qd[2], qd[3], wdot.x,
                wdot.y, wdot.z,
            ],
            force_b: force,
            moment_b: moment,
            v_rel_b: v_rel,
            airspeed: vt,
            alpha,
            beta,
            alpha_dot,
            v_rel_dot_b: vrdot,
            mach: ctx.mach,
            qbar: ctx.qbar,
            altitude,
            atmosphere: atm,
            gravity_ned: g_ned,
            wind_ned,
            specific_force_b: force / m,
            flags: fl,
            fuel_flow: out.fuel_flow,
            power: out.power,
            thrust: out.thrust,
        }
    }

    /// Full right-hand side (rigid body + actuators) for commands `cmd`. Allocation-free.
    /// Returns the evaluation (for telemetry) — flags include actuator saturation.
    pub fn rhs(
        &self,
        env: &dyn Environment,
        t: f64,
        x: &[f64],
        cmd: &[f64],
        xdot: &mut [f64],
    ) -> Evaluation {
        let mut eff = [0.0; MAX_CONTROLS];
        let nc = self.controls.len();
        let mut fl = self.effective_controls(x, cmd, &mut eff[..nc]);
        fl |= self.actuator_derivatives(x, cmd, xdot);
        let mut ev = self.evaluate(env, t, x, &eff[..nc]);
        xdot[..N_RIGID].copy_from_slice(&ev.xdot);
        ev.flags |= fl;
        ev
    }
}

/// Exact solution of the rate-limited first-order lag
/// `δ̇ = sat_R((u − δ)/τ)` with the (position-saturated) target `u` held constant, after
/// `s ≥ 0` seconds from `δ(0) = x0` (`τ > 0`, `R = rate_max > 0`, possibly `+∞`).
///
/// With `e₀ = x0 − u`: if `|e₀| ≤ Rτ` the rate limit is never active and
/// `δ(s) = u + e₀ e^{−s/τ}`. Otherwise `δ` slews at `−sign(e₀)·R` until `|δ − u| = Rτ` at
/// `s_sw = (|e₀| − Rτ)/R`, then `δ(s) = u + sign(e₀)·Rτ·e^{−(s − s_sw)/τ}`. This is the exact
/// flow of the actuator right-hand side in [`AircraftDynamicsModel::actuator_derivatives`]
/// (the clamp is inactive exactly when `|u − δ| ≤ Rτ`), so it has no step-size stability limit.
pub fn actuator_exact(x0: f64, target: f64, tau: f64, rate_max: f64, s: f64) -> f64 {
    let s = s.max(0.0);
    let e0 = x0 - target;
    let excess = e0.abs() - rate_max * tau;
    if excess > 0.0 {
        let s_sw = excess / rate_max;
        if s <= s_sw {
            return x0 - e0.signum() * rate_max * s;
        }
        return target + e0.signum() * rate_max * tau * (-(s - s_sw) / tau).exp();
    }
    target + e0 * (-s / tau).exp()
}
