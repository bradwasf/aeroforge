//! # aeroforge-dynamics
//!
//! Table-driven rigid-body 6-DOF flight dynamics for any air vehicle: a general rigid body that
//! sums forces and moments from force elements (contract-v1 aero tables, classical stability
//! derivatives, contract-v1 propulsion tables, BEMT rotors, buoyancy), named controls with
//! first-order actuators, trim, linearisation with modal analysis, and time simulation with
//! columnar telemetry.
//!
//! Conventions (binding, docs/conventions.md): SI units, NED inertial (flat Earth), body FRD,
//! structural frame x-aft/y-right/z-up for geometry, Hamilton scalar-first body→NED quaternion,
//! 13-state rigid-body vector with actuator states appended. Equations and validity:
//! `docs/modules/dynamics.md`.
#![warn(missing_docs)]

pub mod aero;
pub mod element;
pub mod environment;
pub mod error;
pub mod interp;
pub mod linear;
pub mod mass;
pub mod model;
pub mod propulsion;
pub mod rotor;
pub mod sim;
pub mod trim;

pub use element::{ElementOutput, EvalContext, ForceElement, flags};
pub use environment::{Environment, StandardEnvironment};
pub use error::{DynamicsError, Result};
pub use linear::{LinearModel, LinearizeOptions, Mode, VelocityStates, linearize, linearize_at};
pub use mass::{Inertia, MassProperties};
pub use model::{AircraftDynamicsModel, ControlSpec, Evaluation, ModelSpec, N_RIGID};
pub use sim::{Integrator, Scenario, Signal, Telemetry, simulate, simulate_with};
pub use trim::{TrimResult, TrimSpec, trim};
