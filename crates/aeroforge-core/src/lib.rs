//! AeroForge core: shared conventions, math foundations, and numerical kernels.
//!
//! # Conventions (binding for every crate; see `docs/conventions.md`)
//! * Units: SI throughout (m, kg, s, rad, N, Pa, K). Angles are radians internally.
//! * Floating point: `f64` everywhere.
//! * Frames: NED local-level (x north, y east, z down); body FRD (x forward, y right, z down).
//! * Attitude: Hamilton unit quaternion, scalar-first `[q0, q1, q2, q3]`, representing the
//!   rotation **body -> NED**: `v_ned = q ⊗ v_body ⊗ q*`, i.e. `C_nb`.
//!   Euler angles are the aerospace 3-2-1 (yaw ψ, pitch θ, roll φ) sequence with
//!   `C_nb = Rz(ψ) · Ry(θ) · Rx(φ)`.
//! * Quaternion kinematics: `q̇ = ½ q ⊗ [0, ω_b]` with `ω_b = [p, q, r]` in body axes.
//! * Aerodynamic angles: `α = atan2(w, u)`, `β = asin(v / V)` using air-relative body velocity.

pub mod constants;
pub mod error;
pub mod frames;
pub mod integrate;
pub mod interp;
pub mod numdiff;
pub mod quadrature;
pub mod roots;
pub mod rotation;
pub mod units;

pub use error::{CoreError, LeastSquaresStop, Result};

/// 3-vector alias (nalgebra).
pub type Vec3 = nalgebra::Vector3<f64>;
/// 3x3 matrix alias (nalgebra).
pub type Mat3 = nalgebra::Matrix3<f64>;
/// Unit quaternion alias (nalgebra). Represents the body -> NED rotation (see crate docs).
pub type Quat = nalgebra::UnitQuaternion<f64>;
