//! Independent verification of `aeroforge_atmos::gravity`.
//!
//! Constants were re-typed by the reviewer from NIMA TR8350.2, 3rd ed. incl. Amendment 1
//! (copy: gis-lab.info/docs/nima-tr8350.2-wgs84fin.pdf; text layer + page images):
//! Table 3.1 (a = 6378137.0 m, 1/f = 298.257223563, ω = 7292115.0e-11 rad/s,
//! GM = 3986004.418e8 m³/s²), Table 3.3 (e² = 6.69437999014e-3, b = 6356752.3142 m),
//! Table 3.4 (γe = 9.7803253359, γp = 9.8321849378 m/s², k = 0.00193185265241,
//! m = 0.00344978650684). Equations: 4-1 (Somigliana), 4-3 (second-order height series), and
//! the exact ellipsoidal-coordinate formulas 4-4…4-15 (pp. 4-3/4-4, eq. 4-9 as amended).
//!
//! Oracles:
//! * Somigliana in the classical equivalent form `γ = (a γe cos²φ + b γp sin²φ)/√(a²cos²φ + b²sin²φ)`
//!   (algebraically identical to eq. 4-1 with k = bγp/(aγe) − 1, b/a = √(1−e²)) — a different
//!   formula and different constants (γp, b instead of k, e²);
//! * the exact normal-gravity magnitude from eqs. 4-4…4-15, used to measure the truncation error
//!   of eq. 4-3 over the crate's accepted height range (−5…86 km).

use aeroforge_atmos::gravity;
use std::f64::consts::{FRAC_PI_2, FRAC_PI_4};

const A: f64 = 6_378_137.0;
const INV_F: f64 = 298.257_223_563;
const OMEGA: f64 = 7_292_115.0e-11;
const GM: f64 = 3_986_004.418e8;
const GAMMA_E: f64 = 9.780_325_335_9;
const GAMMA_P: f64 = 9.832_184_937_8;
const K_TABLE: f64 = 0.001_931_852_652_41;
const M_TABLE: f64 = 0.003_449_786_506_84;

fn b_axis() -> f64 {
    A * (1.0 - 1.0 / INV_F)
}

fn somigliana_classical(phi: f64) -> f64 {
    let (s2, c2) = (phi.sin().powi(2), phi.cos().powi(2));
    let b = b_axis();
    (A * GAMMA_E * c2 + b * GAMMA_P * s2) / (A * A * c2 + b * b * s2).sqrt()
}

fn eq_4_3(phi: f64, h: f64) -> f64 {
    let f = 1.0 / INV_F;
    let s2 = phi.sin().powi(2);
    // reviewer's eq. 4-1 with Table 3.4 k and e² = f(2 − f)
    let e2 = f * (2.0 - f);
    let g = GAMMA_E * (1.0 + K_TABLE * s2) / (1.0 - e2 * s2).sqrt();
    g * (1.0 - 2.0 / A * (1.0 + f + M_TABLE - 2.0 * f * s2) * h + 3.0 / (A * A) * h * h)
}

/// Exact normal gravity magnitude at geodetic (φ, h), TR8350.2 eqs. 4-4…4-15 (λ = 0).
fn normal_gravity_exact(phi: f64, h: f64) -> f64 {
    let f = 1.0 / INV_F;
    let b = b_axis();
    let e2 = f * (2.0 - f);
    let ee = (A * A - b * b).sqrt(); // 4-7, linear eccentricity
    let n = A / (1.0 - e2 * phi.sin().powi(2)).sqrt(); // 4-15
    let x = (n + h) * phi.cos(); // 4-14 (λ = 0 → y = 0)
    let z = ((b * b) / (A * A) * n + h) * phi.sin();
    let r2 = x * x + z * z;
    let d = r2 - ee * ee;
    let u = (0.5 * d * (1.0 + (1.0 + 4.0 * ee * ee * z * z / (d * d)).sqrt())).sqrt(); // 4-8
    let sq = (u * u + ee * ee).sqrt();
    let beta = (z * sq / (u * x)).atan(); // 4-9 (amended form)
    let w = ((u * u + ee * ee * beta.sin().powi(2)) / (u * u + ee * ee)).sqrt(); // 4-10
    let q = 0.5 * ((1.0 + 3.0 * u * u / (ee * ee)) * (ee / u).atan() - 3.0 * u / ee); // 4-11
    let q0 = 0.5 * ((1.0 + 3.0 * b * b / (ee * ee)) * (ee / b).atan() - 3.0 * b / ee); // 4-12
    let qp = 3.0 * (1.0 + u * u / (ee * ee)) * (1.0 - u / ee * (ee / u).atan()) - 1.0; // 4-13
    let (sb, cb) = (beta.sin(), beta.cos());
    let gu = -(1.0 / w)
        * (GM / (u * u + ee * ee)
            + OMEGA * OMEGA * A * A * ee / (u * u + ee * ee)
                * (qp / q0)
                * (0.5 * sb * sb - 1.0 / 6.0))
        + (1.0 / w) * OMEGA * OMEGA * u * cb * cb; // 4-5
    let gb = (1.0 / w) * (OMEGA * OMEGA * A * A / sq) * (q / q0) * sb * cb
        - (1.0 / w) * OMEGA * OMEGA * sq * sb * cb; // 4-6
    (gu * gu + gb * gb).sqrt() // 4-4
}

#[test]
fn table_constants_and_somigliana_at_equator_pole_45() {
    // Derived-constant cross-checks (Table 3.3/3.4 print 12 significant digits): tolerance 1e-14.
    let f = 1.0 / INV_F;
    let b = b_axis();
    assert!((OMEGA * OMEGA * A * A * b / GM - M_TABLE).abs() < 1e-14);
    assert!((f * (2.0 - f) - 6.694_379_990_14e-3).abs() < 1e-14);
    assert!((b - 6_356_752.314_2).abs() < 1e-4); // Table 3.3 b printed to 0.1 mm
    // Crate vs classical-form Somigliana. γe, γp carry 11 significant digits (5e-11 m/s² rounding
    // each) and k is derived from them: tolerance 1e-10 m/s².
    for phi in [0.0, FRAC_PI_4, -FRAC_PI_4, FRAC_PI_2, -FRAC_PI_2, 0.3, 1.2] {
        let ours = gravity::wgs84_normal_gravity_ellipsoid(phi).unwrap();
        let reference = somigliana_classical(phi);
        assert!(
            (ours - reference).abs() < 1e-10,
            "φ={phi}: {ours} vs {reference}"
        );
    }
    assert!((gravity::wgs84_normal_gravity_ellipsoid(0.0).unwrap() - GAMMA_E).abs() < 1e-15);
    assert!((gravity::wgs84_normal_gravity_ellipsoid(FRAC_PI_2).unwrap() - GAMMA_P).abs() < 1e-10);
    let g45 = gravity::wgs84_normal_gravity_ellipsoid(FRAC_PI_4).unwrap();
    println!(
        "γ(45°) = {g45:.10} m/s² (classical form {:.10})",
        somigliana_classical(FRAC_PI_4)
    );
}

#[test]
fn exact_formula_reproduces_somigliana_on_ellipsoid() {
    // Validates the reviewer's implementation of eqs. 4-4…4-15: at h = 0, γβ = 0 and the result
    // must equal eq. 4-1 (TR8350.2 p. 4-3). Tolerance 1e-9 m/s² (Table 3.4 constants 11–12 digits;
    // q/q0 and atan evaluations ~1e-13 relative).
    for deg in [0.0f64, 10.0, 30.0, 45.0, 60.0, 80.0, 89.9] {
        let phi = deg.to_radians();
        let exact = normal_gravity_exact(phi, 0.0);
        let somi = somigliana_classical(phi);
        assert!((exact - somi).abs() < 1e-9, "φ={deg}°: {exact} vs {somi}");
    }
}

#[test]
fn eq_4_3_height_series_matches_reviewer_and_bounds_truncation() {
    // (1) Crate vs reviewer's eq. 4-3: same formula, tolerance 1e-12 m/s².
    // (2) Crate vs exact eqs. 4-4…4-15 — this measures the truncation of the SOURCE formula 4-3,
    //     whose coefficients are exact only to first order in the small parameters f and m (≈ f).
    //     Neglected terms: O(f²)·(2h/a)γ in the linear coefficient, O(f)(h/a)²γ in the quadratic
    //     one, and the point-mass cubic term 4(h/a)³γ. Bound:
    //       |γ_4-3 − γ_exact| ≤ [8 f² (2|h|/a) + 4 f (h/a)² + 6 (|h|/a)³] γ + 2e-9 m/s²
    //     (8 f²: f², m², fm with m ≈ 1.03 f and coefficients O(1), ×2 margin; 6 > 4 for the cubic).
    //     Review note: the first a-priori bound used only the cubic term and failed at φ = 0,
    //     h = −5 km (|err| = 6.9e-7 m/s², linear in h — the O(f²) term). The crate equals eq. 4-3 to
    //     1e-12, so this is a property of the source formula; the bound above is the corrected
    //     derivation, recorded in validation/reports/atmosphere-verification.md.
    let f = 1.0 / INV_F;
    let mut worst = (0.0f64, 0.0, 0.0);
    for deg in [0.0f64, 15.0, 30.0, 45.0, 60.0, 75.0, 89.9] {
        for h in [-5000.0, 0.0, 1000.0, 10_000.0, 20_000.0, 50_000.0, 86_000.0] {
            let phi = deg.to_radians();
            let ours = gravity::wgs84_normal_gravity(phi, h).unwrap();
            assert!((ours - eq_4_3(phi, h)).abs() < 1e-12, "φ={deg} h={h}");
            let exact = normal_gravity_exact(phi, h);
            let err = (ours - exact).abs();
            let x = h.abs() / A;
            let bound = (8.0 * f * f * 2.0 * x + 4.0 * f * x * x + 6.0 * x.powi(3)) * exact + 2e-9;
            assert!(
                err <= bound,
                "φ={deg} h={h}: eq4-3 {ours} exact {exact} err {err:e} > {bound:e}"
            );
            if err > worst.0 {
                worst = (err, deg, h);
            }
        }
    }
    let rel = worst.0 / normal_gravity_exact(worst.1.to_radians(), worst.2);
    println!(
        "max |eq.4-3 − exact| = {:.3e} m/s² (relative {:.2e}) at φ={}°, h={} m",
        worst.0, rel, worst.1, worst.2
    );
}

#[test]
#[ignore = "diagnostic table, run manually"]
fn print_error_table() {
    for deg in [0.0f64, 45.0, 89.9] {
        for h in [
            -5000.0f64, -1000.0, 1000.0, 5000.0, 10_000.0, 20_000.0, 50_000.0, 86_000.0,
        ] {
            let phi = deg.to_radians();
            let e = gravity::wgs84_normal_gravity(phi, h).unwrap() - normal_gravity_exact(phi, h);
            println!("phi={deg:5} h={h:8}: err={e:+.4e}  err/h={:+.4e}", e / h);
        }
    }
}

#[test]
fn inverse_square_and_adversarial() {
    // eq. 17 of US76, reviewer's evaluation: tolerance 2 ulp.
    for z in [-5000.0f64, 0.0, 11_000.0, 86_000.0, 1.0e6] {
        let reference = 9.80665 * (6_356_766.0 / (6_356_766.0 + z)).powi(2);
        let ours = gravity::inverse_square(z).unwrap();
        assert!(
            (ours - reference).abs() <= 2.0 * f64::EPSILON * reference,
            "{z}"
        );
    }
    for bad in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        assert!(gravity::inverse_square(bad).is_err());
        assert!(gravity::wgs84_normal_gravity_ellipsoid(bad).is_err());
        assert!(gravity::wgs84_normal_gravity(bad, 0.0).is_err());
        assert!(gravity::wgs84_normal_gravity(0.5, bad).is_err());
    }
    assert!(gravity::wgs84_normal_gravity(FRAC_PI_2 + 1e-12, 0.0).is_err());
    assert!(gravity::wgs84_normal_gravity(0.5, -5000.1).is_err());
    assert!(gravity::wgs84_normal_gravity(0.5, 86_000.1).is_err());
    assert!(gravity::inverse_square_with(0.0, 1.0, 0.0).is_err());
    assert!(gravity::inverse_square_with(9.8, -1.0, 0.0).is_err());
}
