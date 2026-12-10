//! Error type for the atmosphere crate.
use thiserror::Error;

/// Errors returned by atmosphere, gravity, wind and turbulence models.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum AtmosError {
    /// An input lies outside the documented validity domain of the model.
    #[error("out of valid domain: {0}")]
    OutOfDomain(String),
    /// An input is not a valid value (NaN, infinite, wrong sign, …).
    #[error("invalid input: {0}")]
    InvalidInput(String),
    /// A numerical step failed (e.g. a covariance factorisation was not positive semi-definite).
    #[error("numerical failure: {0}")]
    Numerical(String),
}

/// Result alias for this crate.
pub type Result<T> = std::result::Result<T, AtmosError>;

/// Returns `Err(InvalidInput)` unless `x` is finite.
pub(crate) fn require_finite(name: &str, x: f64) -> Result<()> {
    if x.is_finite() {
        Ok(())
    } else {
        Err(AtmosError::InvalidInput(format!(
            "{name} must be finite, got {x}"
        )))
    }
}

/// Returns `Err(InvalidInput)` unless `x` is finite and strictly positive.
pub(crate) fn require_positive(name: &str, x: f64) -> Result<()> {
    require_finite(name, x)?;
    if x > 0.0 {
        Ok(())
    } else {
        Err(AtmosError::InvalidInput(format!(
            "{name} must be > 0, got {x}"
        )))
    }
}

/// Returns `Err(InvalidInput)` unless `x` is finite and non-negative.
pub(crate) fn require_non_negative(name: &str, x: f64) -> Result<()> {
    require_finite(name, x)?;
    if x >= 0.0 {
        Ok(())
    } else {
        Err(AtmosError::InvalidInput(format!(
            "{name} must be >= 0, got {x}"
        )))
    }
}
