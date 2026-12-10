//! Error type shared by core numerical routines.
use thiserror::Error;

#[derive(Debug, Error, Clone, PartialEq)]
pub enum CoreError {
    #[error("invalid input: {0}")]
    InvalidInput(String),
    #[error("out of valid domain: {0}")]
    OutOfDomain(String),
    #[error("failed to converge after {iterations} iterations (residual {residual:e})")]
    NoConvergence { iterations: usize, residual: f64 },
    #[error("bracket does not contain a sign change: f(a)={fa:e}, f(b)={fb:e}")]
    BadBracket { fa: f64, fb: f64 },
    #[error("step size underflow at t={t}")]
    StepSizeUnderflow { t: f64 },
}

pub type Result<T> = std::result::Result<T, CoreError>;
