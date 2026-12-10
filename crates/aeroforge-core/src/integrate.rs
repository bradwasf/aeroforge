//! ODE integration. CONTRACT (other crates depend on this signature):
//!
//! ```ignore
//! pub trait OdeSystem {
//!     fn dim(&self) -> usize;
//!     fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]);
//! }
//! ```
//! Fixed-step methods: Euler, Heun (RK2), RK4. Adaptive: Dormand–Prince 5(4) with
//! PI step control and dense output. Implementation owned by the core-math worker.

/// A first-order ODE system x' = f(t, x).
pub trait OdeSystem {
    /// State dimension.
    fn dim(&self) -> usize;
    /// Evaluate the right-hand side into `dxdt` (length `dim()`).
    fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]);
}
