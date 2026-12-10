//! `aeroforge-atmos` — atmosphere and environment models for the AeroForge simulation core.
//!
//! * [`isa`]: U.S. Standard Atmosphere 1976 from −5 km to 86 km geometric altitude, and the
//!   ISA+ΔT variant.
//! * [`gravity`]: constant, inverse-square (US 1976 eq. 17) and WGS 84 normal gravity
//!   (NIMA TR8350.2 eqs. 4-1 and 4-3).
//! * [`wind`]: the [`wind::WindField`] trait and constant, power-law and logarithmic
//!   boundary-layer mean-wind profiles.
//! * [`turbulence`]: Dryden continuous turbulence (MIL-F-8785C §3.7) with exact discretisation.
//! * [`uncertainty`]: seeded sampling of temperature offset and density perturbation.
//!
//! Units are SI throughout (m, s, K, Pa, kg/m³). Altitude is **geometric** altitude above mean
//! sea level unless a name says otherwise (`h_geopotential`). Equations, sources, validity
//! domains and limitations are documented in `docs/modules/atmosphere.md`.

pub mod error;
pub mod gravity;
pub mod isa;
mod linear;
pub mod turbulence;
pub mod uncertainty;
pub mod wind;

pub use error::{AtmosError, Result};
pub use isa::{AtmosphereState, us1976, us1976_delta_t};
pub use wind::WindField;
