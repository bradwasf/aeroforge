//! Physical and geodetic constants (SI). Each constant cites its defining source;
//! see SOURCES.md for full references.

/// Standard acceleration of gravity, m/s² (exact; CGPM 1901, also US Std. Atm. 1976).
pub const G0: f64 = 9.806_65;

/// WGS 84 semi-major axis, m (NIMA TR8350.2, Table 3.1).
pub const WGS84_A: f64 = 6_378_137.0;
/// WGS 84 inverse flattening (NIMA TR8350.2, Table 3.1).
pub const WGS84_INV_F: f64 = 298.257_223_563;
/// WGS 84 flattening.
pub const WGS84_F: f64 = 1.0 / WGS84_INV_F;
/// WGS 84 semi-minor axis, m (derived: a(1-f)).
pub const WGS84_B: f64 = WGS84_A * (1.0 - WGS84_F);
/// WGS 84 first eccentricity squared (derived: f(2-f)).
pub const WGS84_E2: f64 = WGS84_F * (2.0 - WGS84_F);
/// WGS 84 Earth gravitational constant GM incl. atmosphere, m³/s² (NIMA TR8350.2, Table 3.1).
pub const WGS84_GM: f64 = 3.986_004_418e14;
/// WGS 84 nominal mean angular velocity of the Earth, rad/s (NIMA TR8350.2, Table 3.1).
pub const WGS84_OMEGA: f64 = 7.292_115e-5;
/// WGS 84 normal gravity at the equator, m/s² (NIMA TR8350.2, Table 3.4).
pub const WGS84_GAMMA_E: f64 = 9.780_325_335_9;
/// WGS 84 normal gravity at the poles, m/s² (NIMA TR8350.2, Table 3.4).
pub const WGS84_GAMMA_P: f64 = 9.832_184_937_8;
/// Somigliana normal-gravity constant k = (b·γp)/(a·γe) − 1 (NIMA TR8350.2, Eq. 4-1).
pub const WGS84_SOMIGLIANA_K: f64 = 0.001_931_852_652_41;

/// Ratio of specific heats for air (calorically perfect gas assumption).
pub const GAMMA_AIR: f64 = 1.4;
