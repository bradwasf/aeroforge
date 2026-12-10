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
}

/// Result alias using [`CoreError`].
pub type Result<T> = std::result::Result<T, CoreError>;
