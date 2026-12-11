//! Error type for `aeroforge-dynamics`.
use aeroforge_core::CoreError;
use thiserror::Error;

/// Errors returned by the dynamics crate. User-reachable paths never panic; invalid models,
/// inputs and solver failures are reported here.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum DynamicsError {
    /// The model (JSON or programmatic) violates a documented requirement.
    #[error("invalid model: {0}")]
    InvalidModel(String),
    /// A runtime argument (state, schedule, options) is invalid.
    #[error("invalid input: {0}")]
    InvalidInput(String),
    /// Trim did not converge or converged to an unacceptable point.
    #[error("trim failed: {reason} (residual norm {residual:e} after {iterations} iterations)")]
    TrimFailed {
        /// Human-readable reason.
        reason: String,
        /// Scaled residual 2-norm at the last iterate.
        residual: f64,
        /// Iterations performed.
        iterations: usize,
    },
    /// Linearisation could not be performed (e.g. gimbal lock, zero airspeed for wind axes).
    #[error("linearisation failed: {0}")]
    Linearisation(String),
    /// Simulation aborted (non-finite state, integrator failure).
    #[error("simulation failed at t = {t} s: {reason}")]
    Simulation {
        /// Simulation time of the failure (s).
        t: f64,
        /// Reason.
        reason: String,
    },
    /// Error from a core numerical routine.
    #[error(transparent)]
    Core(#[from] CoreError),
    /// JSON (de)serialisation error.
    #[error("JSON: {0}")]
    Json(String),
}

impl From<serde_json::Error> for DynamicsError {
    fn from(e: serde_json::Error) -> Self {
        DynamicsError::Json(e.to_string())
    }
}

/// Result alias.
pub type Result<T> = std::result::Result<T, DynamicsError>;
