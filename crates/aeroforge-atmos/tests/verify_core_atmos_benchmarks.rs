//! Benchmark checks of `aeroforge-atmos` against established independent implementations:
//! boule 0.7.0 (exact WGS 84 normal gravity at height), windpowerlib 0.2.2 (logarithmic and
//! Hellman wind profiles), MetPy 1.7.1 (wind components from speed and direction), scipy.stats
//! (normal and log-normal quantiles), and NIMA TR8350.2 Table 3.4 (m).
//!
//! Reference values: `tests/data/core_atmos_external_reference.rs`, written by
//! `validation/scripts/core_atmos_external_reference.py`. Tolerances were fixed before the first
//! comparison; each test states them and why.
#![allow(clippy::float_cmp)]

// Generated literals (e.g. latitude π/4 written as a decimal) are data, not constants.
#[allow(clippy::approx_constant)]
mod reference {
    include!("data/core_atmos_external_reference.rs");
}

use aeroforge_atmos::gravity;
use aeroforge_atmos::uncertainty::EnvironmentUncertainty;
use aeroforge_atmos::wind::{ConstantWind, LogWind, PowerLawWind, WindField};
use aeroforge_core::Vec3;
use aeroforge_core::units::FT;
use reference::*;

const EPS: f64 = f64::EPSILON;
const A: f64 = 6_378_137.0;
const F: f64 = 1.0 / 298.257_223_563;

/// C11a/C11b: Somigliana on the ellipsoid (≤ 1e-10 m/s²: the crate uses the 11-digit
/// Table 3.4 constants) and the eq. 4-3 height series (≤ [16f²|h|/a + 4f(h/a)² + 6(|h|/a)³]γ +
/// 2e-9 m/s², the truncation bound of eq. 4-3) vs boule's exact closed form. C11c (h < 0): boule
/// documents its formula as valid only for h ≥ 0 and warns otherwise, so those cases are not
/// applicable (`BOULE_ACCEPTS_NEGATIVE_HEIGHT = false`).
#[test]
fn normal_gravity_matches_boule_exact_closed_form() {
    let mut w0 = 0.0_f64;
    let mut wr = 0.0_f64;
    let mut n = 0;
    for r in BOULE_NORMAL_GRAVITY.chunks(3) {
        let (lat, h, g) = (r[0], r[1], r[2]);
        if h == 0.0 {
            let c = gravity::wgs84_normal_gravity_ellipsoid(lat).unwrap();
            w0 = w0.max((c - g).abs());
        }
        let c = gravity::wgs84_normal_gravity(lat, h).unwrap();
        let ha = h.abs() / A;
        let bound = (16.0 * F * F * ha + 4.0 * F * ha * ha + 6.0 * ha.powi(3)) * g + 2e-9;
        wr = wr.max((c - g).abs() / bound);
        n += 1;
    }
    eprintln!(
        "[verify] C11a Somigliana vs boule: max |Δ| = {w0:e} m/s² (tol 1e-10); C11b eq. 4-3 vs boule \
         exact: max |Δ|/bound = {wr:.3} over {n} points; C11c applicable = {BOULE_ACCEPTS_NEGATIVE_HEIGHT}"
    );
    assert!(w0 <= 1e-10 && wr <= 1.0);
}

/// C11d: m = ω²a²b/GM vs TR8350.2 Table 3.4 (0.00344978650684), ≤ 5e-15 + 4ε·m.
#[test]
fn wgs84_m_matches_tr8350_2_table_3_4() {
    let m = gravity::wgs84_m();
    let d = (m - 0.003_449_786_506_84).abs();
    eprintln!("[verify] C11d m: crate {m:.17}, Table 3.4 0.00344978650684, |Δ| = {d:e}");
    assert!(d <= 5e-15 + 4.0 * EPS * m);
}

/// C12a–C12c: log and power-law profiles vs windpowerlib, relative ≤ 1e-14.
#[test]
fn wind_profiles_match_windpowerlib() {
    let mut wl = 0.0_f64;
    for r in WINDPOWERLIB_LOG.chunks(5) {
        let (u, href, z0, h, uref) = (r[0], r[1], r[2], r[3], r[4]);
        let p = LogWind::new(u, href, z0, 0.3, 0.0).unwrap();
        wl = wl.max((p.speed(h) - uref).abs() / uref.abs());
        // C12b: the MIL-F-8785C constructor is the same profile for (20 ft, 0.15 ft / 2 ft).
        if href == 20.0 * FT && (z0 == 0.15 * FT || z0 == 2.0 * FT) {
            let m = LogWind::mil_f_8785c(u, z0 == 0.15 * FT, 0.3, 0.0).unwrap();
            wl = wl.max((m.speed(h) - uref).abs() / uref.abs());
        }
    }
    let mut wp = 0.0_f64;
    for r in WINDPOWERLIB_HELLMAN.chunks(5) {
        let (u, href, alpha, h, uref) = (r[0], r[1], r[2], r[3], r[4]);
        let p = PowerLawWind::new(u, href, alpha, 0.3, 0.0).unwrap();
        wp = wp.max((p.speed(h) - uref).abs() / uref.abs());
    }
    eprintln!(
        "[verify] C12a/b log profile vs windpowerlib: max rel |Δ| = {wl:e}; C12c power law vs \
         windpowerlib.hellman: max rel |Δ| = {wp:e} (tol 1e-14)"
    );
    assert!(wl <= 1e-14 && wp <= 1e-14);
}

/// C12d: meteorological "from" direction → (north, east) vs MetPy `wind_components`
/// (u east, v north), ≤ 4ε·speed.
#[test]
fn wind_direction_convention_matches_metpy() {
    let mut w = 0.0_f64;
    for r in METPY_WIND_COMPONENTS.chunks(4) {
        let (s, dir, u_east, v_north) = (r[0], r[1], r[2], r[3]);
        let c = ConstantWind::from_direction(s, dir).unwrap();
        let v = c.wind_ned(0.0, Vec3::zeros());
        w = w
            .max((v.x - v_north).abs())
            .max((v.y - u_east).abs())
            .max(v.z.abs());
    }
    eprintln!(
        "[verify] C12d wind components vs MetPy: max |Δ| = {w:e} m/s (tol {:e})",
        4.0 * EPS * 12.5
    );
    assert!(w <= 4.0 * EPS * 12.5);
}

/// C13a–C13c: 20 000 samples (seed 20261214, run_index 0…n−1). Empirical CDF at the
/// scipy.stats quantiles q_p: |F_n(q_p) − p| ≤ 1.95/√n (KS critical value, α = 0.001); sample
/// mean of f_ρ within 5 SE of the log-normal mean (= 1).
#[test]
fn uncertainty_samples_follow_scipy_reference_distributions() {
    const N: usize = 20_000;
    let crit = 1.95 / (N as f64).sqrt();
    let np = QUANTILE_P.len();
    let block = 3 + 2 * np + 1;
    let mut ok = true;
    for r in SCIPY_QUANTILES.chunks(block) {
        let (mu, sig, s) = (r[0], r[1], r[2]);
        let qn = &r[3..3 + np];
        let ql = &r[3 + np..3 + 2 * np];
        let mean_ref = r[3 + 2 * np];
        let u = EnvironmentUncertainty::new(mu, sig, s).unwrap();
        let samples: Vec<_> = (0..N as u64).map(|i| u.sample(20_261_214, i)).collect();
        let (mut dn, mut dl) = (0.0_f64, 0.0_f64);
        for k in 0..np {
            let fn_ = samples.iter().filter(|x| x.delta_t <= qn[k]).count() as f64 / N as f64;
            let fl = samples.iter().filter(|x| x.density_factor <= ql[k]).count() as f64 / N as f64;
            dn = dn.max((fn_ - QUANTILE_P[k]).abs());
            dl = dl.max((fl - QUANTILE_P[k]).abs());
        }
        let mean = samples.iter().map(|x| x.density_factor).sum::<f64>() / N as f64;
        let se = ((s * s).exp_m1() / N as f64).sqrt();
        let dm = (mean - mean_ref).abs();
        eprintln!(
            "[verify] C13 (μ={mu}, σ={sig}, s={s}): max |F_n − p| ΔT {dn:.4}, f_ρ {dl:.4} (crit {crit:.4}); \
             mean f_ρ {mean:.6} vs {mean_ref} ({:.2} SE)",
            dm / se
        );
        ok &= dn <= crit && dl <= crit && dm <= 5.0 * se;
    }
    assert!(ok);
}

// ------------------------------------------------------------------- turbulence vs JSBSim

#[allow(clippy::approx_constant)]
mod jsbsim_ref {
    include!("data/core_atmos_jsbsim_turbulence.rs");
}

/// σ̂ (population) and normalised autocorrelation ρ̂(k), with standard errors from equal batch
/// means — the same estimators as `validation/scripts/core_atmos_jsbsim_turbulence.py`.
fn batch_stats(x: &[f64], lags: &[usize], batches: usize) -> (f64, f64, Vec<f64>, Vec<f64>) {
    fn sigma(y: &[f64]) -> f64 {
        let m = y.iter().sum::<f64>() / y.len() as f64;
        (y.iter().map(|v| (v - m).powi(2)).sum::<f64>() / y.len() as f64).sqrt()
    }
    fn rho(y: &[f64], k: usize) -> f64 {
        let n = y.len();
        let m = y.iter().sum::<f64>() / n as f64;
        let c: Vec<f64> = y.iter().map(|v| v - m).collect();
        let num: f64 = (0..n - k).map(|i| c[i] * c[i + k]).sum::<f64>() / (n - k) as f64;
        num / (c.iter().map(|v| v * v).sum::<f64>() / n as f64)
    }
    fn se(v: &[f64]) -> f64 {
        let n = v.len() as f64;
        let m = v.iter().sum::<f64>() / n;
        (v.iter().map(|x| (x - m).powi(2)).sum::<f64>() / (n - 1.0)).sqrt() / n.sqrt()
    }
    let len = x.len() / batches;
    let parts: Vec<&[f64]> = (0..batches).map(|b| &x[b * len..(b + 1) * len]).collect();
    let s = sigma(x);
    let s_se = se(&parts.iter().map(|p| sigma(p)).collect::<Vec<_>>());
    let r: Vec<f64> = lags.iter().map(|&k| rho(x, k)).collect();
    let r_se: Vec<f64> = lags
        .iter()
        .map(|&k| se(&parts.iter().map(|p| rho(p, k)).collect::<Vec<_>>()))
        .collect();
    (s, s_se, r, r_se)
}

/// C14a–C14d: crate Dryden generator vs JSBSim 1.3.3 (FGWinds, turbulence type Tustin)
/// at matched MIL-F-8785C low-altitude conditions (h = 500 ft, W20 = 15 m/s, V = 60 m/s,
/// b = JSBSim c172x span, dt = 0.01 s, 2²¹ samples after 20 000 warm-up steps).
/// C14a σ̂_u,v,w: |Δ| ≤ 5·√(SE_c² + SE_j²) + 2e-3·σ; C14b ρ̂ at 0.25, 0.5, 1, 2 L: |Δ| ≤
/// 5·√(SE_c² + SE_j²) + 2e-3; C14c σ̂_q, σ̂_r: |Δ| ≤ 5·√(SE_c² + SE_j²) + 2e-2·σ (Tustin of
/// the rate filters). C14d records the sign of E[r_k(v_{k+1} − v_{k−1})] on both sides
/// (MIL-F-8785C r_g = −∂v_g/∂x gives a negative value; JSBSim's eq. (25) has no minus sign).
/// σ_p is not compared (JSBSim uses the MIL-HDBK-1797 p form, not MIL-F-8785C).
#[test]
fn dryden_statistics_match_jsbsim_tustin_turbulence() {
    use aeroforge_atmos::turbulence::{DrydenParams, DrydenTurbulence};
    use jsbsim_ref as j;
    let params =
        DrydenParams::mil_f_8785c_low_altitude(j::H_M, j::U20_MS, Some(j::WINGSPAN_M)).unwrap();
    // Informational: crate σ and L vs JSBSim's formulas (same MIL-F-8785C Figs. 10/11).
    let rel = |a: f64, b: f64| (a - b).abs() / b;
    eprintln!(
        "[verify] C14 params vs JSBSim formulas: rel |Δ| σ_u {:e}, σ_w {:e}, L_u {:e}, L_w {:e}; \
         JSBSim frozen ground speed at end {} m/s",
        rel(params.sigma_u, j::JSB_SIGMA_U_MS),
        rel(params.sigma_w, j::JSB_SIGMA_W_MS),
        rel(params.length_u, j::JSB_LU_M),
        rel(params.length_w, j::JSB_LW_M),
        j::VG_END_MS
    );
    let mut turb = DrydenTurbulence::new(params, j::V_MS, j::DT, 20_261_214).unwrap();
    for _ in 0..j::WARMUP {
        turb.step();
    }
    let mut ch: Vec<Vec<f64>> = (0..5).map(|_| Vec::with_capacity(j::N)).collect();
    for _ in 0..j::N {
        let s = turb.step();
        let r = s.rates.unwrap();
        for (c, v) in ch
            .iter_mut()
            .zip([s.velocity.x, s.velocity.y, s.velocity.z, r.y, r.z])
        {
            c.push(v);
        }
    }
    let sig_par = [params.sigma_u, params.sigma_v, params.sigma_w];
    let std = turb.stationary_std();
    let sig_rates = std.rates.unwrap();
    let mut ok = true;
    let mut off = 0;
    for (c, name) in ["u", "v", "w"].iter().enumerate() {
        let lags = if c == 2 { j::LAGS_W } else { j::LAGS_U };
        let (s, s_se, r, r_se) = batch_stats(&ch[c], &lags, j::BATCHES);
        let js = &j::JSB_STATS[off..off + 10];
        off += 10;
        let tol_s = 5.0 * s_se.hypot(js[1]) + 2e-3 * sig_par[c];
        let ds = (s - js[0]).abs();
        eprintln!(
            "[verify] C14a σ̂_{name}: crate {s:.5} ± {s_se:.5}, JSBSim {:.5} ± {:.5}, spec {:.5}; |Δ| = {ds:.5} (tol {tol_s:.5})",
            js[0], js[1], sig_par[c]
        );
        ok &= ds <= tol_s;
        for k in 0..4 {
            let tol_r = 5.0 * r_se[k].hypot(js[6 + k]) + 2e-3;
            let dr = (r[k] - js[2 + k]).abs();
            eprintln!(
                "[verify] C14b ρ̂_{name}(lag {} steps): crate {:.4} ± {:.4}, JSBSim {:.4} ± {:.4}; |Δ| = {dr:.4} (tol {tol_r:.4})",
                lags[k],
                r[k],
                r_se[k],
                js[2 + k],
                js[6 + k]
            );
            ok &= dr <= tol_r;
        }
    }
    for (c, (name, sig)) in [("q", sig_rates.y), ("r", sig_rates.z)].iter().enumerate() {
        let (s, s_se, _, _) = batch_stats(&ch[3 + c], &[1], j::BATCHES);
        let js = &j::JSB_STATS[off..off + 2];
        off += 2;
        let tol = 5.0 * s_se.hypot(js[1]) + 2e-2 * sig;
        let d = (s - js[0]).abs();
        eprintln!(
            "[verify] C14c σ̂_{name}: crate {s:.6} ± {s_se:.6}, JSBSim {:.6} ± {:.6}, crate spec {sig:.6}; |Δ| = {d:.6} (tol {tol:.6})",
            js[0], js[1]
        );
        ok &= d <= tol;
    }
    let (v, r) = (&ch[1], &ch[4]);
    let cross = (1..j::N - 1)
        .map(|k| r[k] * (v[k + 1] - v[k - 1]))
        .sum::<f64>()
        / (j::N - 2) as f64;
    eprintln!(
        "[verify] C14d E[r_k(v_k+1 − v_k−1)]: crate {cross:e} (MIL-F-8785C sign: negative), JSBSim {:e}",
        j::JSB_R_DV_CROSS
    );
    assert!(cross < 0.0, "crate r_g sign");
    assert!(ok, "C14 failed (see [verify] lines)");
}
