//! U.S. Standard Atmosphere, 1976 (NOAA/NASA/USAF, NASA-TM-X-74335) from −5 km to 86 km
//! geometric altitude, plus the ISA+ΔT variant.
//!
//! Equation numbers refer to Part 1 of the standard ("[US76] eq. n"):
//! * geopotential altitude `H = r0·Z / (r0 + Z)` (eq. 18, Γ = g0/g0' = 1 m/m'), inverse eq. 19;
//! * molecular-scale temperature `TM = TM,b + LM,b (H − Hb)` (eq. 23) with the seven layers of
//!   Table 4;
//! * pressure: gradient layers eq. 33a, isothermal layers eq. 33b;
//! * kinetic temperature `T = TM · M/M0` (eq. 22) with `M/M0` from Table 8 between 80 and 86 km
//!   (linearly interpolated in geometric altitude between the tabulated 0.5 km nodes —
//!   the interpolation rule is our choice; the standard tabulates only the nodes);
//! * density `ρ = P·M0 / (R*·TM)` (eq. 42);
//! * speed of sound `Cs = (γ R* TM / M0)^½` (eq. 50);
//! * dynamic viscosity (Sutherland) `μ = β T^{3/2} / (T + S)` (eq. 51, S = 110.4 K per §1.3.11);
//! * kinematic viscosity `ν = μ / ρ` (eq. 52).
//!
//! Validity: geometric altitude `Z ∈ [−5 000 m, 86 000 m]`; outside this range the functions
//! return [`AtmosError::OutOfDomain`]. Dry air, hydrostatic equilibrium, perfect gas,
//! homogeneous mixing (assumptions of [US76] §1.2.2).

use std::sync::OnceLock;

use aeroforge_core::constants::G0;
use serde::{Deserialize, Serialize};

use crate::error::{AtmosError, Result, require_finite};

/// Effective Earth radius r0 used for geopotential altitude, m ([US76] Table 2B: 6.356766×10³ km).
pub const R0: f64 = 6_356_766.0;
/// Universal gas constant R*, J/(kmol·K) ([US76] Table 2A: 8.31432×10³ N·m/(kmol·K)).
pub const R_STAR: f64 = 8_314.32;
/// Sea-level mean molecular weight M0, kg/kmol ([US76] §1.2.4: 28.9644 kg/kmol).
pub const M0: f64 = 28.9644;
/// Sea-level pressure P0, Pa ([US76] Table 2B: 1.013250×10⁵ N/m²).
pub const P0: f64 = 101_325.0;
/// Sea-level temperature T0, K ([US76] Table 2B: 288.15 K).
pub const T0: f64 = 288.15;
/// Ratio of specific heats γ, dimensionless ([US76] Table 2B: 1.40).
pub const GAMMA: f64 = 1.40;
/// Sutherland coefficient β, kg/(s·m·K^½) ([US76] Table 2B and §1.3.11: 1.458×10⁻⁶).
pub const SUTHERLAND_BETA: f64 = 1.458e-6;
/// Sutherland constant S, K ([US76] §1.3.11, text below eq. 51: 110.4 K. Table 2B prints the
/// value rounded as "110 K"; Table III values are reproduced with 110.4 K, see validation report).
pub const SUTHERLAND_S: f64 = 110.4;
/// Lower limit of the validity domain, geometric altitude, m.
pub const H_GEOMETRIC_MIN: f64 = -5_000.0;
/// Upper limit of the validity domain, geometric altitude, m (Z7 = 86 km).
pub const H_GEOMETRIC_MAX: f64 = 86_000.0;
/// Upper limit of the kinetic temperature accepted by [`us1976_delta_t`], K.
///
/// Engineering bound derived from the model's own assumptions, not a value from the standard.
/// ISA+ΔT keeps the 1976 standard's thermodynamic model: dry air of fixed composition, a perfect
/// gas with **constant** γ = 1.40 ([US76] Table 2B, §1.3.10) and Sutherland's viscosity law,
/// which [US76] §1.3.11 itself says "fails for conditions of very high and very low
/// temperatures". The warmest temperature in the standard's domain is 320.65 K (Z = −5 km);
/// 500 K leaves ≈ 180 K of margin for hot-day and sensitivity studies, far beyond temperature
/// deviations found in the atmosphere below 86 km. At higher temperatures vibrational
/// excitation of N₂ and O₂ raises the specific heats, so a constant γ = 1.40 (and hence
/// `Cs = (γR*T/M)^½`) is no longer an appropriate model; the bound also keeps `T^{3/2}` in
/// Sutherland's law finite (verification defect D5: ΔT = 10³⁰⁰ K gave μ = ν = ∞).
/// Corroborated by the re-check: NACA Report 1135 gives γ = 1.387 at 500 K, so constant
/// γ = 1.40 is 0.93 % high there (speed of sound 0.46 % high).
pub const TEMPERATURE_MAX: f64 = 500.0;

/// Lowest kinetic temperature (K) accepted by [`us1976_delta_t`].
///
/// The US76 Sutherland constants (β = 1.458e-6, S = 110.4 K) come from the NBS Circular 564
/// air-viscosity table, whose range starts at 100 K and which is stated reliable "within
/// 2 percent"; nitrogen and oxygen boil at 77.34 K and 90.2 K (NIST), so below 100 K the dry
/// perfect-gas model has no physical meaning. Temperatures between 100 K and the standard's own
/// minimum still occur (US76 Fig. 25 shows cold extremes near 123 K) and are accepted
/// (independent re-check of PR #19, defect R1; sources in SOURCES.md).
pub const TEMPERATURE_MIN: f64 = 100.0;

/// Layer base geopotential altitudes Hb, m' ([US76] Table 4; H7 = 84.8520 km').
pub const LAYER_BASE_H: [f64; 8] = [
    0.0, 11_000.0, 20_000.0, 32_000.0, 47_000.0, 51_000.0, 71_000.0, 84_852.0,
];
/// Molecular-scale temperature gradients LM,b, K/m' ([US76] Table 4, given there in K/km').
pub const LAYER_LAPSE: [f64; 7] = [-6.5e-3, 0.0, 1.0e-3, 2.8e-3, 0.0, -2.8e-3, -2.0e-3];

/// `M/M0` versus geometric altitude Z (m) between 80 and 86 km ([US76] Table 8, right-hand
/// columns "Z, H, M/M0"). Below 80 km the ratio is exactly 1.
const MOLECULAR_WEIGHT_RATIO: [(f64, f64); 13] = [
    (80_000.0, 1.000000),
    (80_500.0, 0.999996),
    (81_000.0, 0.999989),
    (81_500.0, 0.999971),
    (82_000.0, 0.999941),
    (82_500.0, 0.999909),
    (83_000.0, 0.999870),
    (83_500.0, 0.999829),
    (84_000.0, 0.999786),
    (84_500.0, 0.999741),
    (85_000.0, 0.999694),
    (85_500.0, 0.999641),
    (86_000.0, 0.999579),
];

/// g0'·M0/R*, K/m' — the hydrostatic constant appearing in eqs. 33a/33b (g0' = 9.80665 m²/(s²·m')).
const GMR: f64 = G0 * M0 / R_STAR;

/// Thermodynamic state of the standard atmosphere at one point. All fields SI.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct AtmosphereState {
    /// Geometric altitude above mean sea level Z, m.
    pub h_geometric: f64,
    /// Geopotential altitude H, m' (standard geopotential metres).
    pub h_geopotential: f64,
    /// Index b of the [US76] Table 4 layer containing H (0..=6; layer 0 is extended below H = 0).
    pub layer: usize,
    /// Temperature offset ΔT applied to the kinetic temperature, K (0 for the standard day).
    pub delta_t: f64,
    /// Kinetic temperature T, K (includes ΔT).
    pub temperature: f64,
    /// Molecular-scale temperature TM = T·M0/M, K (includes ΔT·M0/M).
    pub molecular_scale_temperature: f64,
    /// Static pressure P, Pa.
    pub pressure: f64,
    /// Mass density ρ, kg/m³.
    pub density: f64,
    /// Speed of sound Cs, m/s.
    pub speed_of_sound: f64,
    /// Dynamic viscosity μ (Sutherland), Pa·s.
    pub dynamic_viscosity: f64,
    /// Kinematic viscosity ν = μ/ρ, m²/s.
    pub kinematic_viscosity: f64,
    /// Mean molecular weight M, kg/kmol.
    pub molecular_weight: f64,
}

struct LayerBases {
    tm: [f64; 8],
    p: [f64; 8],
}

/// Base molecular-scale temperatures and pressures of the 8 layer boundaries, computed once from
/// T0, P0 and Table 4 using eqs. 23, 33a and 33b ([US76] §1.3.1: "Values of Pb for b = 1 through 6
/// are obtained from the application of the appropriate member of the pair eq (33a) and (33b)").
fn layer_bases() -> &'static LayerBases {
    static BASES: OnceLock<LayerBases> = OnceLock::new();
    BASES.get_or_init(|| {
        let mut tm = [0.0; 8];
        let mut p = [0.0; 8];
        tm[0] = T0;
        p[0] = P0;
        for b in 0..7 {
            let dh = LAYER_BASE_H[b + 1] - LAYER_BASE_H[b];
            tm[b + 1] = tm[b] + LAYER_LAPSE[b] * dh;
            p[b + 1] = layer_pressure(b, p[b], tm[b], dh);
        }
        LayerBases { tm, p }
    })
}

/// Pressure at height `dh` (m') above the base of layer `b`, given base pressure and temperature.
fn layer_pressure(b: usize, p_b: f64, tm_b: f64, dh: f64) -> f64 {
    let lapse = LAYER_LAPSE[b];
    if lapse == 0.0 {
        // eq. 33b (isothermal layer)
        p_b * (-GMR * dh / tm_b).exp()
    } else {
        // eq. 33a (constant-gradient layer)
        p_b * (tm_b / (tm_b + lapse * dh)).powf(GMR / lapse)
    }
}

/// Geopotential altitude H (m') from geometric altitude Z (m): `H = r0 Z/(r0 + Z)` ([US76] eq. 18).
///
/// Valid for any finite `Z > −r0`; otherwise returns [`AtmosError::InvalidInput`].
pub fn geopotential_from_geometric(h_geometric: f64) -> Result<f64> {
    require_finite("h_geometric", h_geometric)?;
    if h_geometric <= -R0 {
        return Err(AtmosError::InvalidInput(format!(
            "h_geometric must exceed -r0 = {}, got {h_geometric}",
            -R0
        )));
    }
    Ok(R0 * h_geometric / (R0 + h_geometric))
}

/// Geometric altitude Z (m) from geopotential altitude H (m'): `Z = r0 H/(r0 − H)` ([US76] eq. 19).
///
/// Valid for any finite `H < r0`; otherwise returns [`AtmosError::InvalidInput`].
pub fn geometric_from_geopotential(h_geopotential: f64) -> Result<f64> {
    require_finite("h_geopotential", h_geopotential)?;
    if h_geopotential >= R0 {
        return Err(AtmosError::InvalidInput(format!(
            "h_geopotential must be below r0 = {R0}, got {h_geopotential}"
        )));
    }
    Ok(R0 * h_geopotential / (R0 - h_geopotential))
}

/// Ratio M/M0 of mean molecular weight to its sea-level value at geometric altitude `Z` (m).
///
/// Exactly 1 for `Z ≤ 80 km`; between 80 and 86 km, linear interpolation of [US76] Table 8
/// (geometric-altitude columns, 0.5 km nodes). Returns [`AtmosError::OutOfDomain`] above 86 km
/// or below −5 km.
pub fn molecular_weight_ratio(h_geometric: f64) -> Result<f64> {
    check_domain(h_geometric)?;
    Ok(mm0_unchecked(h_geometric))
}

fn mm0_unchecked(z: f64) -> f64 {
    let first = MOLECULAR_WEIGHT_RATIO[0].0;
    if z <= first {
        return 1.0;
    }
    for w in MOLECULAR_WEIGHT_RATIO.windows(2) {
        let (z0, r0) = w[0];
        let (z1, r1) = w[1];
        if z <= z1 {
            return r0 + (r1 - r0) * (z - z0) / (z1 - z0);
        }
    }
    MOLECULAR_WEIGHT_RATIO[MOLECULAR_WEIGHT_RATIO.len() - 1].1
}

fn check_domain(h_geometric: f64) -> Result<()> {
    require_finite("h_geometric", h_geometric)?;
    if !(H_GEOMETRIC_MIN..=H_GEOMETRIC_MAX).contains(&h_geometric) {
        return Err(AtmosError::OutOfDomain(format!(
            "US Standard Atmosphere 1976 implemented for geometric altitude in [{H_GEOMETRIC_MIN}, \
             {H_GEOMETRIC_MAX}] m, got {h_geometric} m"
        )));
    }
    Ok(())
}

/// Layer index b for geopotential altitude `h` (m'); layer 0 also covers H < 0 and layer 6 the
/// sliver H7 < H ≤ H(86 km) = 84 852.05 m' (0.05 m' above H7 because of rounding of H7).
fn layer_index(h: f64) -> usize {
    (1..7).rev().find(|&b| h >= LAYER_BASE_H[b]).unwrap_or(0)
}

/// Standard-day molecular-scale temperature (K) and pressure (Pa) at geopotential altitude `h`.
fn tm_and_pressure(h: f64) -> (usize, f64, f64) {
    let bases = layer_bases();
    let b = layer_index(h);
    let dh = h - LAYER_BASE_H[b];
    let tm = bases.tm[b] + LAYER_LAPSE[b] * dh;
    let p = layer_pressure(b, bases.p[b], bases.tm[b], dh);
    (b, tm, p)
}

/// Sutherland dynamic viscosity μ (Pa·s) at kinetic temperature `t` (K) ([US76] eq. 51).
///
/// The source warns the law "fails for conditions of very high and very low temperatures"; it is
/// used here only for the 1976 standard domain (T ≈ 180–330 K) and modest ΔT offsets.
pub fn sutherland_viscosity(t: f64) -> f64 {
    SUTHERLAND_BETA * t.powf(1.5) / (t + SUTHERLAND_S)
}

/// U.S. Standard Atmosphere 1976 at geometric altitude `h_geometric` (m).
///
/// Domain: `−5 000 m ≤ h_geometric ≤ 86 000 m`, else [`AtmosError::OutOfDomain`].
pub fn us1976(h_geometric: f64) -> Result<AtmosphereState> {
    us1976_delta_t(h_geometric, 0.0)
}

/// ISA+ΔT: the 1976 standard with the kinetic temperature offset by `delta_t` (K) while the
/// **pressure at a given geopotential altitude is unchanged** (P(H) is the standard-day value).
///
/// Convention (documented choice): this is the "pressure altitude + temperature deviation"
/// convention of aircraft performance work. Pressure altitude (what a standard altimeter
/// indicates) maps to exactly the same static pressure as on the standard day, so a ΔT study
/// isolates the effect of temperature on density, speed of sound and viscosity. The offset is not
/// hydrostatically re-integrated: a warmer column would in reality have a higher pressure aloft at
/// the same geometric altitude. Derived quantities: `T = T_std + ΔT`,
/// `ρ = P·M/(R*·T)`, `Cs = (γ R* T / M)^½`, `μ = Sutherland(T)`, `ν = μ/ρ`, `TM = T·M0/M`.
///
/// Domain: as [`us1976`]; additionally `delta_t` must be finite ([`AtmosError::InvalidInput`]
/// otherwise) and [`TEMPERATURE_MIN`] = 100 K `≤ T_std + ΔT ≤` [`TEMPERATURE_MAX`] = 500 K
/// ([`AtmosError::OutOfDomain`] otherwise). Inside that range Sutherland's law and constant γ
/// lose accuracy towards both ends (> 3 % viscosity disagreement with the Keyes formula below
/// ≈ 111 K, NASA TN D-6945; γ off 1.40 by > 0.1 % above ≈ 333 K, NACA Report 1135).
pub fn us1976_delta_t(h_geometric: f64, delta_t: f64) -> Result<AtmosphereState> {
    check_domain(h_geometric)?;
    require_finite("delta_t", delta_t)?;
    let h = geopotential_from_geometric(h_geometric)?;
    let (layer, tm_std, pressure) = tm_and_pressure(h);
    let ratio = mm0_unchecked(h_geometric);
    let molecular_weight = M0 * ratio;
    let temperature = tm_std * ratio + delta_t;
    if temperature < TEMPERATURE_MIN {
        return Err(AtmosError::OutOfDomain(format!(
            "temperature offset {delta_t} K gives T = {temperature} K below the ISA+ΔT limit \
             {TEMPERATURE_MIN} K (Sutherland constants fitted from 100 K; air liquefies below ≈ 90 K)"
        )));
    }
    if temperature > TEMPERATURE_MAX {
        return Err(AtmosError::OutOfDomain(format!(
            "temperature offset {delta_t} K gives T = {temperature} K above the ISA+ΔT limit \
             {TEMPERATURE_MAX} K (constant-γ perfect gas and Sutherland viscosity assumed)"
        )));
    }
    let density = pressure * molecular_weight / (R_STAR * temperature);
    let speed_of_sound = (GAMMA * R_STAR * temperature / molecular_weight).sqrt();
    let dynamic_viscosity = sutherland_viscosity(temperature);
    Ok(AtmosphereState {
        h_geometric,
        h_geopotential: h,
        layer,
        delta_t,
        temperature,
        molecular_scale_temperature: temperature / ratio,
        pressure,
        density,
        speed_of_sound,
        dynamic_viscosity,
        kinematic_viscosity: dynamic_viscosity / density,
        molecular_weight,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    fn rel(a: f64, b: f64) -> f64 {
        ((a - b) / b).abs()
    }

    #[test]
    fn delta_t_upper_temperature_limit() {
        // D5 regression: T = T_std + ΔT ≤ TEMPERATURE_MAX is accepted (boundary inclusive),
        // above is OutOfDomain; the accepted state is finite. At Z = 0, T_std = T0 = 288.15 K
        // exactly ([US76] Table 2B), so ΔT = 500 − 288.15 = 211.85 K reaches the limit (up to
        // one rounding of the sum, hence the 1e-9 K step on either side).
        let dt_max = TEMPERATURE_MAX - T0;
        let s = us1976_delta_t(0.0, dt_max - 1e-9).unwrap();
        assert!(s.dynamic_viscosity.is_finite() && s.kinematic_viscosity.is_finite());
        for dt in [dt_max + 1e-9, 1e3, 1e300, f64::MAX] {
            assert!(
                matches!(us1976_delta_t(0.0, dt), Err(AtmosError::OutOfDomain(_))),
                "ΔT={dt}"
            );
        }
        // The limit applies to T, so it bites at a different ΔT at another altitude.
        let t_low = us1976(-5_000.0).unwrap().temperature;
        assert!(us1976_delta_t(-5_000.0, TEMPERATURE_MAX - t_low - 1e-9).is_ok());
        assert!(us1976_delta_t(-5_000.0, TEMPERATURE_MAX - t_low + 1e-9).is_err());
    }

    #[test]
    fn layer_base_temperatures_match_table4_derivation() {
        // Analytic from Table 4 with TM,0 = 288.15 K (eq. 23):
        // 288.15-6.5*11 = 216.65; +0*9; +1.0*12 = 228.65; +2.8*15 = 270.65; +0*4;
        // -2.8*20 = 214.65; -2.0*13.852 = 186.946.
        let expected = [
            288.15, 216.65, 216.65, 228.65, 270.65, 270.65, 214.65, 186.946,
        ];
        let tm = layer_bases().tm;
        for (b, (&got, &want)) in tm.iter().zip(expected.iter()).enumerate() {
            // Tolerance: exact decimal arithmetic would give equality; allow 1e-10 K for
            // binary floating-point representation of the lapse rates and heights.
            assert!((got - want).abs() < 1e-10, "layer {b}: {got} vs {want}");
        }
        // Kinetic temperature at 86 km: T7 = TM,7 * 0.9995788 = 186.8673 K ([US76] p. 10).
        // Differences allowed: Table 8 node 0.999579 is rounded to 6 decimals (186.946*0.5e-6 =
        // 0.93e-4 K); 186.8673 is rounded to 4 decimals (0.5e-4 K); H(86 km) = 84852.05 m' exceeds
        // the rounded H7 = 84852.0 m' by 0.05 m', i.e. 2.0e-3 K/m' * 0.05 = 1.0e-4 K.
        // Sum = 2.4e-4 K.
        let s = us1976(86_000.0).unwrap();
        assert!(
            (s.temperature - 186.8673).abs() < 2.4e-4,
            "T(86 km) = {}",
            s.temperature
        );
    }

    #[test]
    fn pressure_is_continuous_across_layer_boundaries() {
        // At each internal boundary the pressure from the layer below (evaluated at its top) must
        // equal the base pressure of the next layer. The two values are computed by the same
        // recursion, so the check guards the indexing of the evaluation path: tolerance 1e-12 rel.
        let bases = layer_bases();
        for b in 1..7 {
            let h = LAYER_BASE_H[b];
            let below = layer_pressure(
                b - 1,
                bases.p[b - 1],
                bases.tm[b - 1],
                h - LAYER_BASE_H[b - 1],
            );
            let (_, _, at) = tm_and_pressure(h);
            assert!(rel(below, at) < 1e-12, "boundary {b}: {below} vs {at}");
            let (_, _, just_below) = tm_and_pressure(h - 1e-6);
            assert!(rel(just_below, at) < 1e-9, "boundary {b} not continuous");
        }
    }

    #[test]
    fn sea_level_values_are_the_defined_constants() {
        let s = us1976(0.0).unwrap();
        assert_eq!(s.temperature, T0);
        assert_eq!(s.pressure, P0);
        // rho0 = P0*M0/(R* T0) = 101325*28.9644/(8314.32*288.15) = 1.2250 kg/m^3 (eq. 42);
        // reproduced here with independent arithmetic order.
        let rho0 = (P0 / R_STAR) * (M0 / T0);
        assert!(rel(s.density, rho0) < 1e-14);
        assert_eq!(s.layer, 0);
    }

    #[test]
    fn hydrostatic_equation_holds() {
        // dP/dZ = -rho g(Z) with g = g0 (r0/(r0+Z))^2 ([US76] eqs. 4, 17). Central difference with
        // step d = 1 m: truncation ~ (d/Hp)^2/6 < 1e-8 relative for scale height Hp > 5 km;
        // round-off ~ eps*Hp/d < 1e-11. Tolerance 1e-7 relative.
        for &z in &[
            -4_000.0, 1_000.0, 15_000.0, 25_000.0, 40_000.0, 49_000.0, 60_000.0, 78_000.0, 83_000.0,
        ] {
            let d = 1.0;
            let up = us1976(z + d).unwrap().pressure;
            let dn = us1976(z - d).unwrap().pressure;
            let dpdz = (up - dn) / (2.0 * d);
            let s = us1976(z).unwrap();
            let g = G0 * (R0 / (R0 + z)).powi(2);
            let expected = -s.density * g;
            assert!(rel(dpdz, expected) < 1e-7, "z={z}: {dpdz} vs {expected}");
        }
    }

    #[test]
    fn delta_t_keeps_pressure_and_scales_density() {
        for &z in &[-3_000.0, 0.0, 11_000.0, 30_000.0, 84_000.0] {
            let std = us1976(z).unwrap();
            for &dt in &[-30.0, 15.0] {
                let hot = us1976_delta_t(z, dt).unwrap();
                assert_eq!(hot.pressure, std.pressure);
                assert_eq!(hot.temperature, std.temperature + dt);
                // perfect gas at fixed P and M: rho ∝ 1/T (eq. 1); a ∝ sqrt(T) (eq. 50 with T).
                assert!(rel(hot.density, std.density * std.temperature / hot.temperature) < 1e-14);
                assert!(
                    rel(
                        hot.speed_of_sound,
                        std.speed_of_sound * (hot.temperature / std.temperature).sqrt()
                    ) < 1e-14
                );
            }
        }
    }

    #[test]
    fn domain_is_enforced() {
        assert!(matches!(us1976(-5_000.1), Err(AtmosError::OutOfDomain(_))));
        assert!(matches!(us1976(86_000.1), Err(AtmosError::OutOfDomain(_))));
        assert!(us1976(-5_000.0).is_ok());
        assert!(us1976(86_000.0).is_ok());
        assert!(matches!(us1976(f64::NAN), Err(AtmosError::InvalidInput(_))));
        assert!(matches!(
            us1976_delta_t(0.0, f64::INFINITY),
            Err(AtmosError::InvalidInput(_))
        ));
        assert!(matches!(
            us1976_delta_t(0.0, -400.0),
            Err(AtmosError::OutOfDomain(_))
        ));
        assert!(geopotential_from_geometric(-R0).is_err());
        assert!(geometric_from_geopotential(R0).is_err());
    }

    #[test]
    fn molecular_weight_ratio_nodes_and_continuity() {
        assert_eq!(molecular_weight_ratio(79_999.0).unwrap(), 1.0);
        for &(z, r) in &MOLECULAR_WEIGHT_RATIO {
            // nodes reproduced up to the binary representation of the interpolation weights
            assert!((molecular_weight_ratio(z).unwrap() - r).abs() < 1e-15);
        }
        // midpoint between nodes is the mean of the nodes (linear interpolation)
        let mid = molecular_weight_ratio(85_750.0).unwrap();
        assert!((mid - 0.5 * (0.999641 + 0.999579)).abs() < 1e-15);
    }

    proptest! {
        #[test]
        fn geopotential_round_trip(z in -5_000.0f64..1.0e6) {
            // Z -> H -> Z with eqs. 18/19: both are rational functions, error ~ few ulp of Z.
            let h = geopotential_from_geometric(z).unwrap();
            let back = geometric_from_geopotential(h).unwrap();
            prop_assert!((back - z).abs() <= 1e-9 * z.abs().max(1.0));
            prop_assert!(h <= z || z < 0.0);
        }
    }
}
