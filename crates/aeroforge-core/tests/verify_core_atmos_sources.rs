//! `constants`, `units` and `frames` against primary sources and established implementations.
//!
//! * NIMA TR8350.2, *DoD World Geodetic System 1984*, 3rd ed. incl. Amendment 1 (3 Jan 2000):
//!   Table 3.1 (p. 3-5), Tables 3.3 and 3.4 (p. 3-7). Values typed from the document.
//! * NIST SP 811 (2008), *Guide for the Use of the International System of Units*, Appendix B.8
//!   and its footnotes 22 (pound) and 23 (pound-force, g_n = 9.806 65 m/s² exactly).
//! * PROJ 9.8.1 via pyproj 3.8.0, pymap3d 3.2.0 and boule 0.7.0: reference values in
//!   `tests/data/core_atmos_external_reference.json`, written by
//!   `validation/scripts/core_atmos_external_reference.py`.
//!
//! Tolerances were fixed before the first comparison; each test states them and why.
#![allow(clippy::float_cmp)]

use std::sync::OnceLock;

use aeroforge_core::Vec3;
use aeroforge_core::constants::*;
use aeroforge_core::frames::{
    Geodetic, ecef_to_geodetic, ecef_to_ned_point, geodetic_to_ecef, ned_to_ecef_vector,
};
use aeroforge_core::units::*;
use serde_json::Value;

const EPS: f64 = f64::EPSILON;

fn data() -> &'static Value {
    static D: OnceLock<Value> = OnceLock::new();
    D.get_or_init(|| {
        serde_json::from_str(include_str!("data/core_atmos_external_reference.json"))
            .expect("reference JSON parses")
    })
}

fn f(v: &Value) -> f64 {
    v.as_f64().expect("number")
}

fn fv(v: &Value) -> Vec<f64> {
    v.as_array().expect("array").iter().map(f).collect()
}

/// C1a, C1b, C1d: defining and tabulated constants are the printed decimals, bitwise.
#[test]
fn wgs84_constants_equal_tr8350_2_printed_values() {
    let cases = [
        ("a (Table 3.1)", WGS84_A, "6378137.0"),
        ("1/f (Table 3.1)", WGS84_INV_F, "298.257223563"),
        ("GM (Table 3.1)", WGS84_GM, "3986004.418e8"),
        ("ω (Table 3.1)", WGS84_OMEGA, "7292115.0e-11"),
        ("γe (Table 3.4)", WGS84_GAMMA_E, "9.7803253359"),
        ("γp (Table 3.4)", WGS84_GAMMA_P, "9.8321849378"),
        ("k (Table 3.4)", WGS84_SOMIGLIANA_K, "0.00193185265241"),
        ("g_n (SP 811 B.8)", G0, "9.80665"),
    ];
    let mut bad = Vec::new();
    for (name, crate_v, printed) in cases {
        let p: f64 = printed.parse().unwrap();
        eprintln!(
            "[verify] C1 {name}: crate {crate_v:e}, printed {printed}, equal = {}",
            crate_v == p
        );
        if crate_v != p {
            bad.push(name);
        }
    }
    assert!(bad.is_empty(), "C1 mismatches: {bad:?}");
}

/// C1c: derived constants vs Table 3.3 within half a unit of the last printed digit
/// (+ 4ε·value).
#[test]
fn wgs84_derived_constants_match_tr8350_2_table_3_3() {
    let cases = [
        ("b", WGS84_B, 6_356_752.314_2, 5e-5),
        ("e²", WGS84_E2, 6.694_379_990_14e-3, 5e-15),
        ("b/a", WGS84_B / WGS84_A, 0.996_647_189_335, 5e-13),
    ];
    let mut ok = true;
    for (name, v, table, half) in cases {
        let d = (v - table).abs();
        let tol = half + 4.0 * EPS * table.abs();
        eprintln!(
            "[verify] C1c {name}: crate {v:.15e}, Table 3.3 {table:e}, |Δ| = {d:e} (tol {tol:e})"
        );
        ok &= d <= tol;
    }
    assert!(ok);
}

/// C2a–C2d: WGS 84 constants vs PROJ (pyproj) and boule. Asserted: a, 1/f, GM, ω exactly;
/// b, f within 4ε / 2ε; γe within 5.1e-11 m/s²; crate e² vs the exact f(2 − f) ≤ 2ε and PROJ's
/// e² vs the crate ≤ (PROJ's e² error vs exact) + 2ε. Printed only: the strict e² comparison
/// with PROJ (4ε), γp vs boule (5.1e-11; Table 3.4 prints γp to 11 digits, boule evaluates the
/// closed form) and k from boule's γ (6e-15). The effect of the printed γp/k digits on the
/// computed normal gravity is bounded in `aeroforge-atmos` check C11a.
#[test]
fn wgs84_constants_match_proj_and_boule() {
    let c = &data()["constants"];
    let (p, b) = (&c["proj"], &c["boule"]);
    let rel = |x: f64, y: f64| (x - y).abs() / y.abs();
    let checks: Vec<(&str, f64, f64)> = vec![
        ("PROJ a", rel(WGS84_A, f(&p["a"])), 0.0),
        ("PROJ 1/f", rel(WGS84_INV_F, f(&p["inv_f"])), 0.0),
        ("PROJ b", rel(WGS84_B, f(&p["b"])), 4.0 * EPS),
        ("boule a", rel(WGS84_A, f(&b["a"])), 0.0),
        ("boule GM", rel(WGS84_GM, f(&b["GM"])), 0.0),
        ("boule ω", rel(WGS84_OMEGA, f(&b["omega"])), 0.0),
        ("boule f", rel(WGS84_F, f(&b["f"])), 2.0 * EPS),
    ];
    let mut ok = true;
    for (name, d, tol) in &checks {
        eprintln!("[verify] C2a/b {name}: relative |Δ| = {d:e} (tol {tol:e})");
        ok &= d <= tol;
    }
    // e²: exact value of f(2 − f), f = 1/298.257223563 (mpmath, 50 digits).
    let e2_exact: f64 = "0.006694379990141316996137234".parse().unwrap();
    let es = f(&p["es"]);
    let d_proj = rel(WGS84_E2, es);
    let err_proj = rel(es, e2_exact);
    let err_crate = rel(WGS84_E2, e2_exact);
    eprintln!(
        "[verify] C2a PROJ e²: relative |Δ| = {d_proj:e} (strict tol 4ε: {}); C2a′ crate vs exact {err_crate:e} \
         (tol 2ε), PROJ vs exact {err_proj:e}",
        if d_proj <= 4.0 * EPS {
            "within"
        } else {
            "outside"
        }
    );
    ok &= err_crate <= 2.0 * EPS && d_proj <= err_proj + 2.0 * EPS;
    let (ge, gp) = (f(&b["gamma_e"]), f(&b["gamma_p"]));
    let dge = (WGS84_GAMMA_E - ge).abs();
    let dgp = (WGS84_GAMMA_P - gp).abs();
    let k = f(&b["b"]) * gp / (f(&b["a"]) * ge) - 1.0;
    let dk = (WGS84_SOMIGLIANA_K - k).abs();
    eprintln!(
        "[verify] C2c γe: crate {WGS84_GAMMA_E:.13}, boule {ge:.15}, |Δ| = {dge:e} (tol 5.1e-11); γp: \
         crate {WGS84_GAMMA_P:.13}, boule {gp:.15}, |Δ| = {dgp:e} (printed only, tol 5.1e-11: {}; \
         Table 3.4 digits)",
        if dgp <= 5.1e-11 { "within" } else { "outside" }
    );
    eprintln!(
        "[verify] C2d k: crate {WGS84_SOMIGLIANA_K:.17}, from boule γ {k:.17}, |Δ| = {dk:e} (printed \
         only, tol 6e-15; boule's f64 γe carries ~1e-13 relative error)"
    );
    ok &= dge <= 5.1e-11;
    assert!(ok);
}

/// C3: unit factors vs NIST SP 811 Appendix B.8. Exact factors (complete printed
/// decimal, or exact value given in footnotes 22/23): relative ≤ 2ε. Rounded 7-digit factors:
/// within half a unit of the 7th significant digit (+ 4ε·value). The knot is also asserted
/// bitwise equal to 1852/3600 (footnote 20: 1 kn = 1852 m/h exactly).
#[test]
fn unit_factors_match_nist_sp811_appendix_b8() {
    // (name, crate value, SP 811 value, exact?)
    let cases = [
        ("foot", FT, 3.048e-1, true),
        ("inch", INCH, 2.54e-2, true),
        ("nautical mile (fn. 20)", NMI, 1.852e3, true),
        ("mile", MILE, 1.609_344e3, true),
        ("foot per minute", FPM, 5.08e-3, true),
        ("hour", HOUR, 3.6e3, true),
        ("square foot", FT2, 9.290_304e-2, true),
        ("pound avoirdupois (fn. 22)", LBM, 4.535_923_7e-1, true),
        ("pound-force (fn. 23)", LBF, 4.448_221_615_260_5, true),
        ("knot", KNOT, 5.144_444e-1, false),
        ("slug", SLUG, 1.459_390e1, false),
        ("pound-force per square foot", PSF, 4.788_026e1, false),
        ("pound-force per square inch", PSI, 6.894_757e3, false),
        ("horsepower (550 ft·lbf/s)", HP, 7.456_999e2, false),
        ("degree (angle)", DEG, 1.745_329e-2, false),
        ("degree Rankine (interval)", RANKINE, 5.555_556e-1, false),
        ("gallon (U.S.)", US_GALLON, 3.785_412e-3, false),
    ];
    let knot_exact = 1852.0 / 3600.0;
    eprintln!("[verify] C3 knot: crate {KNOT:.17e}, 1852/3600 = {knot_exact:.17e}");
    assert_eq!(KNOT, knot_exact, "C3: knot = 1852 m / 3600 s exactly");
    let mut ok = true;
    for (name, v, sp, exact) in cases {
        if exact {
            let r = (v - sp).abs() / sp;
            eprintln!(
                "[verify] C3 {name}: crate {v:.17e}, SP 811 {sp:e} (exact), rel |Δ| = {r:e} (tol 2ε)"
            );
            ok &= r <= 2.0 * EPS;
        } else {
            // half unit of the 7th significant digit
            let half = 0.5 * 10f64.powi(sp.abs().log10().floor() as i32 - 6);
            let d = (v - sp).abs();
            eprintln!(
                "[verify] C3 {name}: crate {v:.10e}, SP 811 {sp:e} (7 digits), |Δ| = {d:e} (tol {:e})",
                half + 4.0 * EPS * sp
            );
            ok &= d <= half + 4.0 * EPS * sp;
        }
    }
    assert!(ok);
}

/// C5a/C5b: geodetic ↔ ECEF vs PROJ (EPSG:4979 ↔ EPSG:4978). Forward: ‖Δr‖ ≤ 8ε(‖r‖ + a).
/// Inverse, for h ≤ 10 km: agreement with PROJ to 1e-11 rad / 1e-4 m (printed for the whole
/// grid). C5b′, at every point: the crate's inverse reproduces the generating input to |Δlat|·(N + h) ≤ 8ε(‖r‖ + a) and |Δh| ≤ 8ε(‖r‖ + a), and differs from
/// PROJ by no more than PROJ's own error vs that input (+1e-15 rad, +1e-8 m). Longitude is not
/// compared where cos(lat) < 1e-12 (undefined at the pole).
#[test]
fn geodetic_ecef_conversions_match_proj() {
    let pts = data()["frames"]["geodetic"].as_array().unwrap();
    assert_eq!(pts.len(), 720, "C0: geodetic grid points");
    let (mut wf, mut wlat, mut wlon, mut wh) = (0.0_f64, 0.0_f64, 0.0_f64, 0.0_f64);
    let (mut wlat10, mut wh10) = (0.0_f64, 0.0_f64);
    let (mut w_self, mut w_cons) = (0.0_f64, 0.0_f64);
    for p in pts {
        let g = Geodetic {
            lat: f(&p["lat"]),
            lon: f(&p["lon"]),
            h: f(&p["h"]),
        };
        let r = fv(&p["ecef"]);
        let rv = Vec3::new(r[0], r[1], r[2]);
        let c = geodetic_to_ecef(&g);
        let scale = 8.0 * EPS * (rv.norm() + WGS84_A);
        wf = wf.max((c - rv).norm() / scale);
        let inv = fv(&p["inv"]);
        let gi = ecef_to_geodetic(&rv).unwrap();
        let (dlat, dh) = ((gi.lat - inv[0]).abs(), (gi.h - inv[2]).abs());
        wlat = wlat.max(dlat);
        wh = wh.max(dh);
        if g.h <= 1e4 {
            wlat10 = wlat10.max(dlat);
            wh10 = wh10.max(dh);
        }
        if g.lat.cos().abs() >= 1e-12 {
            let d = (gi.lon - inv[1]).rem_euclid(2.0 * std::f64::consts::PI);
            wlon = wlon.max(d.min(2.0 * std::f64::consts::PI - d));
        }
        // C5b′: crate vs the generating input, and consistency with PROJ's own error.
        let n_rad = WGS84_A / (1.0 - WGS84_E2 * g.lat.sin().powi(2)).sqrt();
        let (clat, ch) = ((gi.lat - g.lat).abs(), (gi.h - g.h).abs());
        w_self = w_self.max((clat * (n_rad + g.h)).max(ch) / scale);
        let (plat, ph) = ((inv[0] - g.lat).abs(), (inv[2] - g.h).abs());
        w_cons = w_cons.max((dlat / (plat + 1e-15)).max(dh / (ph + 1e-8)));
    }
    eprintln!(
        "[verify] C5a/b {} points: forward ‖Δr‖/(8ε(‖r‖+a)) = {wf:.3}; inverse vs PROJ |Δlat| = \
         {wlat:e} rad, |Δlon| = {wlon:e} rad, |Δh| = {wh:e} m (tol 1e-11 rad / 1e-4 m: {}); \
         h ≤ 10 km: |Δlat| = {wlat10:e}, |Δh| = {wh10:e}",
        pts.len(),
        if wlat <= 1e-11 && wlon <= 1e-11 && wh <= 1e-4 {
            "within"
        } else {
            "outside (h > 10 km: PROJ inverse error, see C5b′)"
        }
    );
    eprintln!(
        "[verify] C5b′ crate inverse vs generating input: max error/(8ε(‖r‖+a)) = {w_self:.3}; \
         crate–PROJ difference / (PROJ error + slack) = {w_cons:.3}"
    );
    assert!(wf <= 1.0 && wlon <= 1e-11);
    assert!(wlat10 <= 1e-11 && wh10 <= 1e-4);
    assert!(w_self <= 1.0 && w_cons <= 1.0);
}

/// C5c/C5d: ECEF→NED point vs `pymap3d.ecef2ned` (≤ 1e-7 m) and NED→ECEF vector vs
/// `pymap3d.enu2uvw` (≤ 16ε‖v‖).
#[test]
fn ned_conversions_match_pymap3d() {
    let (mut wp, mut wv) = (0.0_f64, 0.0_f64);
    assert_eq!(
        data()["frames"]["ned"].as_array().unwrap().len(),
        60,
        "C0: NED cases"
    );
    for c in data()["frames"]["ned"].as_array().unwrap() {
        let o = fv(&c["origin"]);
        let origin = Geodetic {
            lat: o[0],
            lon: o[1],
            h: o[2],
        };
        let e = fv(&c["ecef"]);
        let n = fv(&c["ned"]);
        let p = ecef_to_ned_point(&Vec3::new(e[0], e[1], e[2]), &origin);
        wp = wp.max((p - Vec3::new(n[0], n[1], n[2])).norm());
        let v = fv(&c["v_ned"]);
        let vr = fv(&c["v_ecef"]);
        let ve = ned_to_ecef_vector(&Vec3::new(v[0], v[1], v[2]), o[0], o[1]);
        let vn = Vec3::new(v[0], v[1], v[2]).norm();
        wv = wv.max((ve - Vec3::new(vr[0], vr[1], vr[2])).norm() / (16.0 * EPS * vn));
    }
    eprintln!(
        "[verify] C5c ECEF→NED point vs pymap3d: max ‖Δ‖ = {wp:e} m (tol 1e-7); C5d NED→ECEF vector: max ‖Δ‖/(16ε‖v‖) = {wv:.3}"
    );
    assert!(wp <= 1e-7 && wv <= 1.0);
}
