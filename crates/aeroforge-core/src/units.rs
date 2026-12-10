//! Exact unit conversion factors to SI. Internally AeroForge is SI-only; these exist
//! for importing/exporting data that uses other units. Multiply a value in the named
//! unit by the constant to obtain SI. Definitions: NIST SP 811 (2008), Appendix B.

/// International foot, m (exact).
pub const FT: f64 = 0.3048;
/// International inch, m (exact).
pub const INCH: f64 = 0.0254;
/// International nautical mile, m (exact).
pub const NMI: f64 = 1852.0;
/// Statute mile, m (exact).
pub const MILE: f64 = 1609.344;
/// Knot, m/s (exact: 1852/3600).
pub const KNOT: f64 = 1852.0 / 3600.0;
/// Feet per minute, m/s (exact).
pub const FPM: f64 = 0.3048 / 60.0;
/// Avoirdupois pound mass, kg (exact).
pub const LBM: f64 = 0.453_592_37;
/// Pound force, N (exact: lbm · g0).
pub const LBF: f64 = 0.453_592_37 * 9.806_65;
/// Slug, kg (exact: lbf·s²/ft).
pub const SLUG: f64 = LBF / FT;
/// Slug·ft², kg·m².
pub const SLUG_FT2: f64 = SLUG * FT * FT;
/// Square foot, m².
pub const FT2: f64 = FT * FT;
/// Pound per square foot, Pa.
pub const PSF: f64 = LBF / FT2;
/// Pound per square inch, Pa.
pub const PSI: f64 = LBF / (INCH * INCH);
/// Mechanical horsepower (550 ft·lbf/s), W.
pub const HP: f64 = 550.0 * FT * LBF;
/// Degree, rad.
pub const DEG: f64 = std::f64::consts::PI / 180.0;
/// Hour, s.
pub const HOUR: f64 = 3600.0;
/// Degree Rankine interval, K (exact 5/9).
pub const RANKINE: f64 = 5.0 / 9.0;
/// US gallon, m³ (exact: 231 in³).
pub const US_GALLON: f64 = 231.0 * INCH * INCH * INCH;

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn derived_units_match_nist_values() {
        // NIST SP 811 Appendix B.8 tabulated values.
        assert!((LBF - 4.448_222).abs() < 1e-6);
        assert!((SLUG - 14.593_90).abs() < 1e-5);
        assert!((PSI - 6.894_757e3).abs() < 1e-3);
        assert!((HP - 745.699_9).abs() < 1e-4);
    }
}
