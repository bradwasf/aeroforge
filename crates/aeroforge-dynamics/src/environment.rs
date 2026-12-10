//! Environment seen by the 6-DOF: atmosphere, gravity and wind (flat Earth, NED inertial).
//!
//! Altitude is geometric height above mean sea level, `h = −p_D` (the NED origin is at MSL).
//!
//! The [`Environment`] trait is the extension point; [`StandardEnvironment`] is the JSON-
//! configurable implementation. Atmosphere: U.S. Standard Atmosphere 1976 via
//! `aeroforge_atmos::isa::us1976` when that crate provides it; until `feat/atmos` is merged a
//! local implementation of the 1976 temperature/pressure layers (geopotential 0–84.852 km,
//! valid here for geometric −5 km … 80 km, where the molecular weight is constant) is used —
//! see [`us1976_local`]. Outside the domain the sample is clamped and flagged.
use aeroforge_core::Vec3;
use aeroforge_core::constants::{G0, GAMMA_AIR};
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
    /// Inverse-square with US 1976 effective Earth radius r0 = 6 356 766 m:
    /// `g(h) = g0 (r0/(r0+h))²`.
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
    fn atmosphere(&self, h: f64) -> AtmosphereSample {
        match self.atmosphere {
            AtmosphereModel::Us1976 { delta_t } => us1976_local(h, delta_t),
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
                let h = -p.z;
                let r = R0 / (R0 + h);
                Vec3::new(0.0, 0.0, G0 * r * r)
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

/// US 1976 effective Earth radius for geopotential altitude (m).
pub const R0: f64 = 6_356_766.0;
/// US 1976 universal gas constant R* (J/(kmol·K)).
pub const R_STAR: f64 = 8_314.32;
/// US 1976 sea-level mean molecular weight M0 (kg/kmol).
pub const M0: f64 = 28.9644;
/// Sea-level pressure (Pa).
pub const P0: f64 = 101_325.0;
/// Sea-level temperature (K).
pub const T0: f64 = 288.15;
/// Lower geometric altitude limit of the local model (m).
pub const H_MIN: f64 = -5_000.0;
/// Upper geometric altitude limit of the local model (m) (molecular weight constant below 80 km).
pub const H_MAX: f64 = 80_000.0;

const LAYER_H: [f64; 8] = [
    0.0, 11_000.0, 20_000.0, 32_000.0, 47_000.0, 51_000.0, 71_000.0, 84_852.0,
];
const LAYER_L: [f64; 7] = [-6.5e-3, 0.0, 1.0e-3, 2.8e-3, 0.0, -2.8e-3, -2.0e-3];

/// Local U.S. Standard Atmosphere 1976 (NOAA-S/T 76-1562, defining constants and layer table)
/// for geometric altitude `h` (m) and temperature offset `delta_t` (K).
///
/// `H = r0 h/(r0 + h)` (geopotential), `T_M = T_b + L_b (H − H_b)`,
/// `p = p_b (T_b/T_M)^{g0 M0/(R* L_b)}` (L_b ≠ 0) or `p = p_b exp(−g0 M0 (H−H_b)/(R* T_b))`,
/// `ρ = p M0/(R* T)`, `a = √(γ R* T/M0)`, with `T = T_M + ΔT`. Layer base pressures are
/// computed by chaining the same formulas from `P0`. Clamped and flagged outside
/// [`H_MIN`, `H_MAX`]. Stop-gap until `aeroforge_atmos::isa::us1976` is merged.
pub fn us1976_local(h: f64, delta_t: f64) -> AtmosphereSample {
    let in_domain = (H_MIN..=H_MAX).contains(&h);
    let hc = if h.is_nan() {
        0.0
    } else {
        h.clamp(H_MIN, H_MAX)
    };
    let hg = R0 * hc / (R0 + hc);
    let k = G0 * M0 / R_STAR;
    let mut tb = T0;
    let mut pb = P0;
    let mut i = 0;
    // walk layers; layer 0 also covers negative H (US 1976 extends the first layer downward)
    while i < 6 && hg > LAYER_H[i + 1] {
        let dh = LAYER_H[i + 1] - LAYER_H[i];
        let l = LAYER_L[i];
        let t_top = tb + l * dh;
        pb = if l == 0.0 {
            pb * (-k * dh / tb).exp()
        } else {
            pb * (tb / t_top).powf(k / l)
        };
        tb = t_top;
        i += 1;
    }
    let l = LAYER_L[i];
    let dh = hg - LAYER_H[i];
    let tm = tb + l * dh;
    let p = if l == 0.0 {
        pb * (-k * dh / tb).exp()
    } else {
        pb * (tb / tm).powf(k / l)
    };
    let t = tm + delta_t;
    AtmosphereSample {
        density: p * M0 / (R_STAR * t),
        pressure: p,
        temperature: t,
        speed_of_sound: (GAMMA_AIR * R_STAR * t / M0).sqrt(),
        in_domain: in_domain && t > 0.0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sea_level_and_tropopause() {
        // Sea level: US 1976 tabulates ρ0 = 1.2250 kg/m³ and a0 = 340.294 m/s (rounded to the
        // printed digits); tolerances are half a unit in the last printed digit.
        let s = us1976_local(0.0, 0.0);
        assert!((s.pressure - P0).abs() < 1e-9);
        assert!((s.density - 1.2250).abs() < 5e-5);
        assert!((s.speed_of_sound - 340.294).abs() < 5e-4);
        // At geopotential 11 km: T = 288.15 − 6.5·11 = 216.65 K exactly (defining lapse rate).
        let h11 = R0 * 11_000.0 / (R0 - 11_000.0); // geometric altitude of H = 11 km
        let s = us1976_local(h11, 0.0);
        assert!((s.temperature - 216.65).abs() < 1e-9);
        // Isothermal layer continuity: just above and below 11 km agree in pressure to 1e-6 rel.
        let a = us1976_local(h11 - 1e-3, 0.0).pressure;
        let b = us1976_local(h11 + 1e-3, 0.0).pressure;
        assert!((a - b).abs() / a < 1e-6);
        // Out of domain: flagged and clamped.
        let s = us1976_local(1e6, 0.0);
        assert!(!s.in_domain);
        assert_eq!(s, us1976_local(1e6, 0.0));
        // ISA+ΔT: same pressure, density from gas law.
        let s0 = us1976_local(3000.0, 0.0);
        let s1 = us1976_local(3000.0, 15.0);
        assert!((s1.pressure - s0.pressure).abs() < 1e-9);
        assert!((s1.density * s1.temperature - s0.density * s0.temperature).abs() < 1e-9);
    }
}
