//! Mean-wind fields.
//!
//! **Wind is the velocity of the air mass expressed in NED** (m/s), per `docs/conventions.md`:
//! the air-relative body velocity is `v_rel = v_body − C_bn · wind_ned`. A "wind from the west"
//! (meteorological direction 270°) therefore has a positive *east* component.
//!
//! Profiles depend on height above ground `h_agl = ground_down − pos_ned.z` (m), where
//! `ground_down` is the NED down coordinate of the local ground surface (0 when the NED origin
//! is on the ground). Profiles are horizontal (zero vertical component) and time-invariant.

use aeroforge_core::Vec3;
use aeroforge_core::units::FT;

use crate::error::{AtmosError, Result, require_finite, require_non_negative, require_positive};

/// A wind field: air velocity in NED (m/s) at time `t` (s) and NED position `pos_ned` (m).
pub trait WindField: Send + Sync {
    /// Air-mass velocity in NED, m/s.
    fn wind_ned(&self, t: f64, pos_ned: Vec3) -> Vec3;
}

/// Uniform, steady wind.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ConstantWind {
    /// Air velocity in NED, m/s.
    pub wind_ned: Vec3,
}

impl ConstantWind {
    /// Wind of the given NED air velocity (m/s).
    pub fn new(wind_ned: Vec3) -> Self {
        Self { wind_ned }
    }

    /// Horizontal wind of `speed` (m/s) blowing **from** meteorological direction
    /// `direction_from` (rad, clockwise from true north).
    pub fn from_direction(speed: f64, direction_from: f64) -> Result<Self> {
        require_non_negative("speed", speed)?;
        require_finite("direction_from", direction_from)?;
        Ok(Self {
            wind_ned: horizontal(speed, direction_from),
        })
    }
}

impl WindField for ConstantWind {
    fn wind_ned(&self, _t: f64, _pos_ned: Vec3) -> Vec3 {
        self.wind_ned
    }
}

fn horizontal(speed: f64, direction_from: f64) -> Vec3 {
    // Air moves toward direction_from + π.
    Vec3::new(
        -speed * direction_from.cos(),
        -speed * direction_from.sin(),
        0.0,
    )
}

/// Power-law boundary-layer profile `U(h) = U_ref (h / h_ref)^α` for `h_agl > 0`, zero at and
/// below ground.
///
/// The exponent α is a user parameter (it depends on terrain roughness and atmospheric
/// stability); no default is asserted by this crate. Accepted range `0 ≤ α < 1`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PowerLawWind {
    speed_ref: f64,
    height_ref: f64,
    exponent: f64,
    direction_from: f64,
    ground_down: f64,
}

impl PowerLawWind {
    /// * `speed_ref` — wind speed at `height_ref`, m/s (≥ 0)
    /// * `height_ref` — reference height above ground, m (> 0)
    /// * `exponent` — α, dimensionless, `0 ≤ α < 1`
    /// * `direction_from` — meteorological direction the wind blows from, rad clockwise from north
    /// * `ground_down` — NED down coordinate of the ground, m
    pub fn new(
        speed_ref: f64,
        height_ref: f64,
        exponent: f64,
        direction_from: f64,
        ground_down: f64,
    ) -> Result<Self> {
        require_non_negative("speed_ref", speed_ref)?;
        require_positive("height_ref", height_ref)?;
        require_non_negative("exponent", exponent)?;
        if exponent >= 1.0 {
            return Err(AtmosError::InvalidInput(format!(
                "power-law exponent must be < 1, got {exponent}"
            )));
        }
        require_finite("direction_from", direction_from)?;
        require_finite("ground_down", ground_down)?;
        Ok(Self {
            speed_ref,
            height_ref,
            exponent,
            direction_from,
            ground_down,
        })
    }

    /// Wind speed (m/s) at height above ground `h_agl` (m); 0 for `h_agl ≤ 0`.
    pub fn speed(&self, h_agl: f64) -> f64 {
        if h_agl <= 0.0 {
            0.0
        } else {
            self.speed_ref * (h_agl / self.height_ref).powf(self.exponent)
        }
    }
}

impl WindField for PowerLawWind {
    fn wind_ned(&self, _t: f64, pos_ned: Vec3) -> Vec3 {
        horizontal(
            self.speed(self.ground_down - pos_ned.z),
            self.direction_from,
        )
    }
}

/// Logarithmic boundary-layer profile `U(h) = U_ref ln(h/z0) / ln(h_ref/z0)` for `h_agl > z0`,
/// zero for `h_agl ≤ z0` (the log law is negative below the roughness length; zero is the
/// documented continuation).
///
/// This is the mean-wind form of MIL-F-8785C §3.7.3.2, `u_w = u20 ln(h/z0)/ln(20/z0)` (h in ft),
/// available via [`LogWind::mil_f_8785c`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LogWind {
    speed_ref: f64,
    height_ref: f64,
    roughness_length: f64,
    direction_from: f64,
    ground_down: f64,
}

/// MIL-F-8785C §3.7.3.2 roughness length for Category C flight phases: 0.15 ft, in m.
pub const MIL_F_8785C_Z0_CATEGORY_C: f64 = 0.15 * FT;
/// MIL-F-8785C §3.7.3.2 roughness length for other flight phases: 2.0 ft, in m.
pub const MIL_F_8785C_Z0_OTHER: f64 = 2.0 * FT;
/// MIL-F-8785C reference height for `u20`: 20 ft, in m.
pub const MIL_F_8785C_H_REF: f64 = 20.0 * FT;

impl LogWind {
    /// * `speed_ref` — wind speed at `height_ref`, m/s (≥ 0)
    /// * `height_ref` — reference height above ground, m (> `roughness_length`)
    /// * `roughness_length` — z0, m (> 0)
    /// * `direction_from` — meteorological direction the wind blows from, rad clockwise from north
    /// * `ground_down` — NED down coordinate of the ground, m
    pub fn new(
        speed_ref: f64,
        height_ref: f64,
        roughness_length: f64,
        direction_from: f64,
        ground_down: f64,
    ) -> Result<Self> {
        require_non_negative("speed_ref", speed_ref)?;
        require_positive("roughness_length", roughness_length)?;
        require_positive("height_ref", height_ref)?;
        if height_ref <= roughness_length {
            return Err(AtmosError::InvalidInput(format!(
                "height_ref ({height_ref}) must exceed roughness_length ({roughness_length})"
            )));
        }
        require_finite("direction_from", direction_from)?;
        require_finite("ground_down", ground_down)?;
        Ok(Self {
            speed_ref,
            height_ref,
            roughness_length,
            direction_from,
            ground_down,
        })
    }

    /// MIL-F-8785C §3.7.3.2 mean wind: reference speed `u20` (m/s) at 20 ft, z0 = 0.15 ft for
    /// Category C flight phases (`category_c = true`) and 2.0 ft otherwise.
    pub fn mil_f_8785c(
        u20: f64,
        category_c: bool,
        direction_from: f64,
        ground_down: f64,
    ) -> Result<Self> {
        let z0 = if category_c {
            MIL_F_8785C_Z0_CATEGORY_C
        } else {
            MIL_F_8785C_Z0_OTHER
        };
        Self::new(u20, MIL_F_8785C_H_REF, z0, direction_from, ground_down)
    }

    /// Wind speed (m/s) at height above ground `h_agl` (m); 0 for `h_agl ≤ z0`.
    pub fn speed(&self, h_agl: f64) -> f64 {
        if h_agl <= self.roughness_length {
            0.0
        } else {
            self.speed_ref * (h_agl / self.roughness_length).ln()
                / (self.height_ref / self.roughness_length).ln()
        }
    }
}

impl WindField for LogWind {
    fn wind_ned(&self, _t: f64, pos_ned: Vec3) -> Vec3 {
        horizontal(
            self.speed(self.ground_down - pos_ned.z),
            self.direction_from,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f64::consts::PI;

    fn assert_vec_close(a: Vec3, b: Vec3, tol: f64) {
        assert!((a - b).norm() <= tol, "{a:?} vs {b:?}");
    }

    #[test]
    fn direction_convention_is_meteorological_from() {
        // Wind from the west (270°): air moves east. Tolerance: cos(3π/2) is ~1.8e-16 in f64.
        let w = ConstantWind::from_direction(10.0, 1.5 * PI).unwrap();
        assert_vec_close(
            w.wind_ned(0.0, Vec3::zeros()),
            Vec3::new(0.0, 10.0, 0.0),
            1e-14,
        );
        // Wind from the north: air moves south (negative N).
        let w = ConstantWind::from_direction(5.0, 0.0).unwrap();
        assert_vec_close(
            w.wind_ned(3.0, Vec3::new(1.0, 2.0, -3.0)),
            Vec3::new(-5.0, 0.0, 0.0),
            0.0,
        );
    }

    #[test]
    fn power_law_reference_and_scaling() {
        let w = PowerLawWind::new(8.0, 10.0, 0.2, 0.0, 0.0).unwrap();
        // h = h_ref → U_ref exactly; h = 2 h_ref → U_ref 2^α (analytic).
        assert_eq!(w.speed(10.0), 8.0);
        assert!((w.speed(20.0) - 8.0 * 2f64.powf(0.2)).abs() < 1e-14);
        assert_eq!(w.speed(0.0), 0.0);
        assert_eq!(w.speed(-5.0), 0.0);
        // NED: altitude 20 m above ground at ground_down = 0 → pos.z = -20.
        assert!((w.wind_ned(0.0, Vec3::new(0.0, 0.0, -20.0)).x + w.speed(20.0)).abs() < 1e-14);
        assert!(PowerLawWind::new(1.0, 10.0, 1.0, 0.0, 0.0).is_err());
    }

    #[test]
    fn log_profile_mil_f_8785c_form() {
        let u20 = 15.0;
        let w = LogWind::mil_f_8785c(u20, true, 0.0, 0.0).unwrap();
        // At 20 ft the profile returns u20 (ln ratio = 1): tolerance a few ulp.
        assert!((w.speed(20.0 * FT) - u20).abs() < 1e-13);
        // At h the form u20 ln(h/z0)/ln(20/z0) with h, z0 in ft — evaluated in ft independently.
        let h_ft = 300.0;
        let expected = u20 * (h_ft / 0.15f64).ln() / (20.0f64 / 0.15).ln();
        assert!((w.speed(h_ft * FT) - expected).abs() < 1e-12);
        assert_eq!(w.speed(0.1 * FT), 0.0);
        let other = LogWind::mil_f_8785c(u20, false, 0.0, 0.0).unwrap();
        let expected = u20 * (h_ft / 2.0f64).ln() / (20.0f64 / 2.0).ln();
        assert!((other.speed(h_ft * FT) - expected).abs() < 1e-12);
    }

    #[test]
    fn trait_objects_are_send_sync() {
        let fields: Vec<Box<dyn WindField>> = vec![
            Box::new(ConstantWind::new(Vec3::new(1.0, 0.0, 0.0))),
            Box::new(PowerLawWind::new(5.0, 10.0, 0.14, 0.0, 0.0).unwrap()),
            Box::new(LogWind::new(5.0, 10.0, 0.03, 0.0, 0.0).unwrap()),
        ];
        let handle = std::thread::spawn(move || fields.len());
        assert_eq!(handle.join().unwrap(), 3);
    }
}
