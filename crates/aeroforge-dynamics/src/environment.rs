//! Environment seen by the 6-DOF: atmosphere, gravity and wind (flat Earth, NED inertial).
//!
//! Altitude is geometric height above mean sea level, `h = −p_D` (the NED origin is at MSL).
//!
//! The [`Environment`] trait is the extension point; [`StandardEnvironment`] is the JSON-
//! configurable implementation. Atmosphere: U.S. Standard Atmosphere 1976 (+ΔT) from
//! `aeroforge_atmos` (geometric −5 km … 86 km); outside the domain the altitude is clamped and
//! the sample flagged. Gravity: constant or the US 1976 inverse-square law from
//! `aeroforge_atmos::gravity`. Wind: constant (turbulence is not part of the ODE right-hand side;
//! see docs/modules/dynamics.md, limitations).
use aeroforge_core::Vec3;
use aeroforge_core::constants::G0;
use serde::{Deserialize, Serialize};

/// Atmospheric state at a point.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct AtmosphereSample {
    /// Density (kg/m³).
    pub density: f64,
    /// Static pressure (Pa).
    pub pressure: f64,
    /// Static temperature (K).
    pub temperature: f64,
    /// Speed of sound (m/s).
    pub speed_of_sound: f64,
    /// False when the altitude was outside the model domain (value is the clamped one).
    pub in_domain: bool,
}

/// Environment model consumed by the equations of motion. Implementations must be cheap and
/// allocation-free (called several times per integrator step).
pub trait Environment: Send + Sync {
    /// Characteristic vertical length (m) for central differences in NED down.
    /// Custom environments retain a one-metre minimum scale by default.
    fn altitude_scale(&self) -> f64 {
        1.0
    }
    /// Atmosphere at geometric altitude `h` (m).
    fn atmosphere(&self, h: f64) -> AtmosphereSample;
    /// Gravitational acceleration in NED (m/s²) at NED position `p` (m).
    fn gravity_ned(&self, p: &Vec3) -> Vec3;
    /// Wind (air velocity w.r.t. ground) in NED (m/s) at time `t` (s) and position `p` (m).
    fn wind_ned(&self, t: f64, p: &Vec3) -> Vec3;
}

/// Atmosphere model selection.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum AtmosphereModel {
    /// US 1976 standard atmosphere with optional temperature offset `delta_t` (K, ISA+ΔT:
    /// pressure profile unchanged, temperature shifted, density from the gas law).
    Us1976 {
        /// Temperature offset (K).
        #[serde(default)]
        delta_t: f64,
    },
    /// Uniform atmosphere (tests, vacuum with `density = 0`).
    Constant {
        /// Density (kg/m³).
        density: f64,
        /// Speed of sound (m/s).
        speed_of_sound: f64,
        /// Temperature (K).
        #[serde(default = "default_t")]
        temperature: f64,
        /// Pressure (Pa).
        #[serde(default = "default_p")]
        pressure: f64,
    },
}

fn default_t() -> f64 {
    288.15
}
fn default_p() -> f64 {
    101_325.0
}

/// Gravity model selection (direction always NED +z, flat Earth).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum GravityModel {
    /// Constant magnitude `g` (m/s²); default standard gravity g0 = 9.80665 m/s².
    Constant {
        /// Magnitude (m/s²).
        #[serde(default = "default_g")]
        g: f64,
    },
    /// Inverse-square with the US 1976 effective Earth radius (`aeroforge_atmos::gravity`):
    /// `g(h) = g0 (r0/(r0+h))²`, r0 = 6 356 766 m.
    InverseSquare,
}

fn default_g() -> f64 {
    G0
}

/// Wind model selection.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum WindModel {
    /// Constant wind vector in NED (m/s), i.e. the velocity of the air mass.
    Constant {
        /// `[N, E, D]` m/s.
        wind_ned: [f64; 3],
    },
}

/// JSON-configurable environment. Defaults: US 1976 (ΔT = 0), constant g0, no wind.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StandardEnvironment {
    /// Atmosphere.
    #[serde(default = "default_atm")]
    pub atmosphere: AtmosphereModel,
    /// Gravity.
    #[serde(default = "default_grav")]
    pub gravity: GravityModel,
    /// Wind (None = still air).
    #[serde(default)]
    pub wind: Option<WindModel>,
}

fn default_atm() -> AtmosphereModel {
    AtmosphereModel::Us1976 { delta_t: 0.0 }
}
fn default_grav() -> GravityModel {
    GravityModel::Constant { g: G0 }
}

impl Default for StandardEnvironment {
    fn default() -> Self {
        Self {
            atmosphere: default_atm(),
            gravity: default_grav(),
            wind: None,
        }
    }
}

impl StandardEnvironment {
    /// Validate parameters (finite, non-negative density, positive speed of sound).
    pub fn validate(&self) -> crate::Result<()> {
        let bad = |m: &str| {
            Err(crate::DynamicsError::InvalidInput(format!(
                "environment: {m}"
            )))
        };
        match self.atmosphere {
            AtmosphereModel::Us1976 { delta_t } if !delta_t.is_finite() => {
                return bad("non-finite delta_t");
            }
            AtmosphereModel::Constant {
                density,
                speed_of_sound,
                temperature,
                pressure,
            } if !(density >= 0.0
                && speed_of_sound > 0.0
                && temperature > 0.0
                && pressure >= 0.0
                && density.is_finite()
                && speed_of_sound.is_finite()) =>
            {
                return bad("constant atmosphere needs density ≥ 0 and positive a, T");
            }
            _ => {}
        }
        if let GravityModel::Constant { g } = self.gravity
            && !g.is_finite()
        {
            return bad("non-finite gravity");
        }
        if let Some(WindModel::Constant { wind_ned }) = self.wind
            && wind_ned.iter().any(|v| !v.is_finite())
        {
            return bad("non-finite wind");
        }
        Ok(())
    }
}

impl Environment for StandardEnvironment {
    fn altitude_scale(&self) -> f64 {
        use aeroforge_atmos::isa::{M0, R_STAR, T0};
        match self.atmosphere {
            // Hydrostatic pressure scale height at MSL: p/(rho g) = R T / g.
            AtmosphereModel::Us1976 { .. } => R_STAR * T0 / (M0 * G0),
            AtmosphereModel::Constant { .. } => 1.0,
        }
    }

    fn atmosphere(&self, h: f64) -> AtmosphereSample {
        match self.atmosphere {
            AtmosphereModel::Us1976 { delta_t } => us1976_sample(h, delta_t),
            AtmosphereModel::Constant {
                density,
                speed_of_sound,
                temperature,
                pressure,
            } => AtmosphereSample {
                density,
                pressure,
                temperature,
                speed_of_sound,
                in_domain: true,
            },
        }
    }

    fn gravity_ned(&self, p: &Vec3) -> Vec3 {
        match self.gravity {
            GravityModel::Constant { g } => Vec3::new(0.0, 0.0, g),
            GravityModel::InverseSquare => {
                // aeroforge_atmos::gravity::inverse_square errors only for h ≤ −r0 or non-finite
                // h; such states are non-physical and give NaN (caught by the simulator).
                let g = aeroforge_atmos::gravity::inverse_square(-p.z).unwrap_or(f64::NAN);
                Vec3::new(0.0, 0.0, g)
            }
        }
    }

    fn wind_ned(&self, _t: f64, _p: &Vec3) -> Vec3 {
        match self.wind {
            None => Vec3::zeros(),
            Some(WindModel::Constant { wind_ned }) => Vec3::from(wind_ned),
        }
    }
}

/// Lower geometric altitude limit of the US 1976 model (m).
pub const H_MIN: f64 = aeroforge_atmos::isa::H_GEOMETRIC_MIN;
/// Upper geometric altitude limit of the US 1976 model (m).
pub const H_MAX: f64 = aeroforge_atmos::isa::H_GEOMETRIC_MAX;

/// US 1976 (+ΔT) via `aeroforge_atmos::us1976_delta_t`, with the dynamics convention for
/// leaving the domain: the altitude is clamped to [`H_MIN`, `H_MAX`] and the sample is flagged
/// (`in_domain = false`). If the temperature offset makes the temperature non-positive, the
/// standard day is used and the sample is flagged.
pub fn us1976_sample(h: f64, delta_t: f64) -> AtmosphereSample {
    let in_range = (H_MIN..=H_MAX).contains(&h);
    let hc = if h.is_nan() {
        0.0
    } else {
        h.clamp(H_MIN, H_MAX)
    };
    let (st, ok) = match aeroforge_atmos::us1976_delta_t(hc, delta_t) {
        Ok(s) => (s, true),
        Err(_) => (
            aeroforge_atmos::us1976(hc).expect("clamped altitude is inside the US 1976 domain"),
            false,
        ),
    };
    AtmosphereSample {
        density: st.density,
        pressure: st.pressure,
        temperature: st.temperature,
        speed_of_sound: st.speed_of_sound,
        in_domain: in_range && ok,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn delegates_to_atmos_and_flags_out_of_domain() {
        // Inside the domain the sample is exactly the aeroforge-atmos value.
        let a = aeroforge_atmos::us1976(3000.0).unwrap();
        let s = us1976_sample(3000.0, 0.0);
        assert!(s.in_domain);
        assert_eq!(s.density, a.density);
        assert_eq!(s.speed_of_sound, a.speed_of_sound);
        // Outside: clamped to the boundary value and flagged.
        let top = aeroforge_atmos::us1976(H_MAX).unwrap();
        let s = us1976_sample(1.0e6, 0.0);
        assert!(!s.in_domain);
        assert_eq!(s.density, top.density);
        let s = us1976_sample(f64::NAN, 0.0);
        assert!(!s.in_domain);
        // Impossible ΔT: standard day used, flagged.
        let s = us1976_sample(0.0, -1000.0);
        assert!(!s.in_domain);
        assert!(s.temperature > 0.0);
    }

    #[test]
    fn gravity_models() {
        let e = StandardEnvironment {
            gravity: GravityModel::InverseSquare,
            ..Default::default()
        };
        let g0 = e.gravity_ned(&Vec3::zeros());
        assert!((g0.z - G0).abs() < 1e-12 && g0.x == 0.0 && g0.y == 0.0);
        // analytic inverse square at 10 km
        let r0 = 6_356_766.0_f64;
        let g = e.gravity_ned(&Vec3::new(0.0, 0.0, -10_000.0)).z;
        assert!((g - G0 * (r0 / (r0 + 10_000.0)).powi(2)).abs() < 1e-12);
    }
}
