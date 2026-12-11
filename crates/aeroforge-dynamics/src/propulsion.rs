//! Propulsion-table force element (contract `aeroforge.propulsion_table/1`).
//!
//! Each engine: thrust `T(δt, V, h)` along the unit thrust axis applied at `position_struct`;
//! reaction torque `Q(δt, V, h)` about the thrust axis (positive = moment on the airframe along
//! +thrust axis); fuel flow and power draw are reported (mass is constant in the 6-DOF).
//! Body force `F = T·u_b`, `u_b = D·u_struct`; moment about the CG `M = r_b × F + Q·u_b`.
//! `V` is the airspeed of the CG; `h` the geometric altitude. Queries outside the axes are
//! clamped and flagged ([`flags::PROPULSION_CLAMPED`]).
use crate::element::{ElementOutput, EvalContext, ForceElement, flags};
use crate::error::{DynamicsError, Result};
use crate::interp::Grid;
use crate::mass::struct_to_body_axes;
use aeroforge_core::Vec3;
use serde::{Deserialize, Serialize};

/// Schema id of the propulsion-table contract.
pub const PROPULSION_TABLE_SCHEMA: &str = "aeroforge.propulsion_table/1";

/// Engine table axes: f(throttle, airspeed, altitude).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EngineAxes {
    /// Throttle breakpoints (–, normally within [0, 1]).
    pub throttle: Vec<f64>,
    /// Airspeed breakpoints (m/s).
    pub airspeed: Vec<f64>,
    /// Geometric altitude breakpoints (m).
    pub altitude: Vec<f64>,
}

/// One engine of a propulsion table.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EngineTable {
    /// Engine id.
    pub id: String,
    /// Thrust application point, structural frame (m).
    pub position_struct: [f64; 3],
    /// Unit thrust direction, structural frame.
    pub thrust_axis_struct: [f64; 3],
    /// Axes in the order (throttle, airspeed, altitude).
    pub axes: EngineAxes,
    /// Thrust (N).
    pub thrust: Vec<f64>,
    /// Fuel mass flow (kg/s).
    pub fuel_flow: Vec<f64>,
    /// Power draw (W).
    pub power_draw: Vec<f64>,
    /// Reaction torque about the thrust axis (N·m); optional.
    #[serde(default)]
    pub torque: Option<Vec<f64>>,
}

/// Propulsion table (contract v1).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PropulsionTable {
    /// Must equal [`PROPULSION_TABLE_SCHEMA`].
    pub schema: String,
    /// Engines.
    pub engines: Vec<EngineTable>,
    /// Provenance (opaque).
    #[serde(default)]
    pub provenance: Option<serde_json::Value>,
}

#[derive(Debug, Clone)]
struct CompiledEngine {
    control: usize,
    grid: Grid,
    thrust: Vec<f64>,
    fuel: Vec<f64>,
    power: Vec<f64>,
    torque: Option<Vec<f64>>,
    r_b: Vec3,
    u_b: Vec3,
}

/// Compiled propulsion element.
#[derive(Debug, Clone)]
pub struct PropulsionElement {
    name: String,
    engines: Vec<CompiledEngine>,
}

impl PropulsionElement {
    /// Compile. `throttle_control(engine_id)` returns the model control index driving it.
    pub fn new(
        name: &str,
        t: &PropulsionTable,
        throttle_control: &dyn Fn(&str) -> Result<usize>,
        cg_struct: &Vec3,
    ) -> Result<Self> {
        if t.schema != PROPULSION_TABLE_SCHEMA {
            return Err(DynamicsError::InvalidModel(format!(
                "{name}: schema '{}' is not '{PROPULSION_TABLE_SCHEMA}'",
                t.schema
            )));
        }
        let mut engines = Vec::new();
        for e in &t.engines {
            let en = format!("{name}.{}", e.id);
            let grid = Grid::new(
                &en,
                vec![
                    e.axes.throttle.clone(),
                    e.axes.airspeed.clone(),
                    e.axes.altitude.clone(),
                ],
            )?;
            grid.check_data(&format!("{en}.thrust"), &e.thrust)?;
            grid.check_data(&format!("{en}.fuel_flow"), &e.fuel_flow)?;
            grid.check_data(&format!("{en}.power_draw"), &e.power_draw)?;
            if let Some(q) = &e.torque {
                grid.check_data(&format!("{en}.torque"), q)?;
            }
            let u = Vec3::from(e.thrust_axis_struct);
            if !(u.iter().all(|v| v.is_finite()) && (u.norm() - 1.0).abs() < 1e-6) {
                return Err(DynamicsError::InvalidModel(format!(
                    "{en}: thrust_axis_struct must be a unit vector (|u| = {})",
                    u.norm()
                )));
            }
            let p = Vec3::from(e.position_struct);
            if p.iter().any(|v| !v.is_finite()) {
                return Err(DynamicsError::InvalidModel(format!(
                    "{en}: non-finite position"
                )));
            }
            engines.push(CompiledEngine {
                control: throttle_control(&e.id)?,
                grid,
                thrust: e.thrust.clone(),
                fuel: e.fuel_flow.clone(),
                power: e.power_draw.clone(),
                torque: e.torque.clone(),
                r_b: struct_to_body_axes(&(p - cg_struct)),
                u_b: struct_to_body_axes(&u.normalize()),
            });
        }
        Ok(Self {
            name: name.to_string(),
            engines,
        })
    }
}

impl ForceElement for PropulsionElement {
    fn name(&self) -> &str {
        &self.name
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        for e in &self.engines {
            let w = e
                .grid
                .locate(&[ctx.controls[e.control], ctx.airspeed, ctx.altitude]);
            if w.clamped != 0 {
                out.flags |= flags::PROPULSION_CLAMPED;
            }
            let t = w.apply(&e.thrust);
            let f = e.u_b * t;
            out.force_b += f;
            out.moment_b += e.r_b.cross(&f);
            if let Some(q) = &e.torque {
                out.moment_b += e.u_b * w.apply(q);
            }
            out.fuel_flow += w.apply(&e.fuel);
            out.power += w.apply(&e.power);
            out.thrust += t;
        }
    }
}
