//! # aeroforge-dynamics
//!
//! Table-driven rigid-body 6-DOF flight dynamics for any air vehicle: a general rigid body that
//! sums forces and moments from force elements (contract-v1 aero tables, body-axis coefficient
//! build-ups (`aero_buildup`), classical stability derivatives, contract-v1 propulsion tables,
//! BEMT rotors, buoyancy), named controls with first-order actuators, trim, linearisation with
//! modal analysis, and time simulation with columnar telemetry.
//!
//! Conventions (binding, docs/conventions.md): SI units, NED inertial (flat Earth), body FRD,
//! structural frame x-aft/y-right/z-up for geometry, Hamilton scalar-first body→NED quaternion,
//! 13-state rigid-body vector with actuator states appended. Equations and validity:
//! `docs/modules/dynamics.md`.
#![warn(missing_docs)]

pub mod aero;
pub mod aero_buildup;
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

/// Revision of the physics and numerics of this crate: bumped whenever an unchanged model and
/// input produce different outputs (values, flags or errors). Analysis-graph nodes and caches
/// must include it in their version (ARCHITECTURE.md §3). History:
/// * 1 — up to commit ce9ded2 (verifier fixes D1–D4).
/// * 2 — re-check resolution R1–R4 (docs/modules/dynamics.md §6, §9): edgewise rotor inflow
///   and blade-element μ² terms; blade-stall flag; positive thrust for θe ≤ 0 < θe − λ_c/2;
///   along-trajectory fixed-step stability monitor; `nondim_rate_unvalidated` flag.
///   Extended by the round-3 resolution before PR #30 merged (no result with revision 2 had
///   left the unmerged branch, and the round-3 verifier test pins the value 2): the monitor
///   re-linearises on air-relative velocity, rates, density, gravity direction and controls
///   (R3-1); clamped rates are always flagged `nondim_rate_unvalidated` (R3-3); new flag
///   `rotor_cl_max_default_low_re` (O-R3-1); the revision is recorded in telemetry and trim
///   results (R3-2). Extended again by the round-4 resolution, still before the merge: the
///   monitor re-linearises at once on a margin-scaled allowance and also watches speed of
///   sound, altitude, gravity magnitude and wind gradient (R4-1 … R4-3; refusal times change);
///   `rotor_cl_max_default_low_re` is set below Re_75 = 2.5·10⁶ instead of 2·10⁵ (R4-4).
///   Results produced on the PR branch at fc99253 carry 2 with the round-3 behaviour. The next
///   change after the merge must bump it to 3.
pub const PHYSICS_REVISION: u32 = 2;

pub use element::{ElementOutput, EvalContext, ForceElement, flags};
pub use environment::{Environment, StandardEnvironment};
pub use error::{DynamicsError, Result};
pub use linear::{LinearModel, LinearizeOptions, Mode, VelocityStates, linearize, linearize_at};
pub use mass::{Inertia, MassProperties};
pub use model::{AircraftDynamicsModel, ControlSpec, Evaluation, ModelSpec, N_RIGID};
pub use sim::{Integrator, Scenario, Signal, Telemetry, simulate, simulate_with};
pub use trim::{TrimResult, TrimSpec, trim};
