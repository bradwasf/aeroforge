//! Error type shared by core numerical routines.
use thiserror::Error;

/// Errors returned by `aeroforge-core` routines. No routine panics on user-reachable input;
/// invalid inputs and domain violations are reported through this type.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum CoreError {
    /// An argument violates a documented precondition (wrong length, non-finite, unsorted, …).
    #[error("invalid input: {0}")]
    InvalidInput(String),
    /// The input is well-formed but outside the documented validity domain of the routine.
    #[error("out of valid domain: {0}")]
    OutOfDomain(String),
    /// An iterative method did not reach its tolerance.
    #[error("failed to converge after {iterations} iterations (residual {residual:e})")]
    NoConvergence { iterations: usize, residual: f64 },
    /// A root bracket `[a, b]` has `f(a)` and `f(b)` of the same strict sign.
    #[error("bracket does not contain a sign change: f(a)={fa:e}, f(b)={fb:e}")]
    BadBracket { fa: f64, fb: f64 },
    /// An adaptive integrator needed a step smaller than its minimum step size.
    #[error("step size underflow at t={t}")]
    StepSizeUnderflow { t: f64 },
    /// An adaptive integrator exceeded its step budget.
    #[error("maximum number of steps ({steps}) exceeded at t={t}")]
    MaxStepsExceeded { t: f64, steps: usize },
    /// A least-squares iteration ([`crate::roots::least_squares`]) stopped before reaching its
    /// tolerance. `last_iterate` is its last accepted iterate (every accepted step lowers
    /// `‖r‖₂`, so it is the best point found) and `residual` is `‖r(last_iterate)‖₂`, the
    /// quantity [`crate::roots::LeastSquaresResult::residual_norm`] reports on success (the
    /// field keeps its name for compatibility; [`CoreError::residual_norm`] reads it under the
    /// result's name, issue #85 F4). It is returned for diagnosis only and is never presented
    /// as a solution.
    #[error("least squares stopped: {stop} after {iterations} iterations (residual {residual:e})")]
    LeastSquaresStopped {
        stop: LeastSquaresStop,
        iterations: usize,
        residual: f64,
        last_iterate: Vec<f64>,
    },
}

impl CoreError {
    /// `‖r‖₂` at the last accepted iterate of a [`CoreError::LeastSquaresStopped`] (its
    /// `residual` field), named like [`crate::roots::LeastSquaresResult::residual_norm`];
    /// `None` for every other variant.
    pub fn residual_norm(&self) -> Option<f64> {
        match self {
            CoreError::LeastSquaresStopped { residual, .. } => Some(*residual),
            _ => None,
        }
    }
}

/// Why [`crate::roots::least_squares`] stopped without converging.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Error)]
pub enum LeastSquaresStop {
    /// `max_iter` Jacobian evaluations were used.
    #[error("maximum iterations reached")]
    MaxIterations,
    /// No damped step (damping raised up to its limit) lowered `‖r‖₂`: a local minimum of
    /// `‖r‖₂` above the tolerance, or a point where the Jacobian is useless.
    #[error("no step reduces the residual")]
    NoDescent,
    /// The residual at the initial guess is not finite.
    #[error("non-finite residual at the initial guess")]
    NonFiniteStart,
}

/// Result alias using [`CoreError`].
pub type Result<T> = std::result::Result<T, CoreError>;
