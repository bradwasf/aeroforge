//! Independent verification of `aeroforge_atmos::turbulence` (Dryden, MIL-F-8785C).
//!
//! Source read by the reviewer: MIL-F-8785C (5 Nov 1980), everyspec.com scan
//! (MIL-F-8785C.028392.pdf), page images: §3.7.1.2 Dryden spectra (printed p. 47, idx 46);
//! §3.7.2/3.7.2.1 isotropy and L = 1750 ft (p. 48, idx 47); §3.7.3.2 log wind (p. 51, idx 50);
//! §3.7.3.4 σw = 0.1 u20 (p. 53, idx 52); Figures 10/11 low-altitude L and σ (pp. 55–56,
//! idx 54–55); §3.7.5 angular-rate definitions and spectra (p. 58, idx 57) and the
//! independence/correlation statement and axes for the low-altitude model (p. 60, idx 59):
//!
//! ```text
//! Φu = σu² (2Lu/π) / (1 + (Lu Ω)²)
//! Φv = σv² (Lv/π) (1 + 3(Lv Ω)²) / [1 + (Lv Ω)²]²      (Φw identical with w)
//! −α̇g = qg = ∂wg/∂x,   pg = −∂wg/∂y,   rg = −∂vg/∂x
//! Φp = (σw²/Lw) · 0.8 (π Lw/(4b))^{1/3} / [1 + (4bΩ/π)²]
//! Φq = Ω² / [1 + (4bΩ/π)²] · Φw,   Φr = Ω² / [1 + (3bΩ/π)²] · Φv
//! ```
//! "ug, vg, wg and pg shall be considered mutually independent … qg is correlated with wg, and rg
//! is correlated with vg."
//!
//! Frozen turbulence (reviewer's assumption, standard): the aircraft moves along +x at V, so the
//! sample at time t is the field at x = V t, `∂/∂x = (1/V) d/dt`, and the temporal one-sided PSD is
//! `Φ(ω/V)/V`. Autocovariances (reviewer-derived, confirmed numerically below against the spec
//! PSDs by the inverse relation Φ(Ω) = (2/π)∫₀^∞ R(ξ) cos(Ωξ) dξ):
//! `R_u(ξ) = σ² e^{−ξ/L}`, `R_{v,w}(ξ) = σ² (1 − ξ/(2L)) e^{−ξ/L}`.

use aeroforge_atmos::turbulence::{DrydenParams, DrydenTurbulence};
use aeroforge_core::units::FT;
use std::f64::consts::PI;
use std::sync::mpsc;
use std::time::Duration;

// ---------------- spec spectra (spatial, one-sided, Ω in rad/m) ----------------
fn phi_u(s: f64, l: f64, om: f64) -> f64 {
    s * s * (2.0 * l / PI) / (1.0 + (l * om).powi(2))
}
fn phi_vw(s: f64, l: f64, om: f64) -> f64 {
    let x = (l * om).powi(2);
    s * s * (l / PI) * (1.0 + 3.0 * x) / (1.0 + x).powi(2)
}
fn phi_p(sw: f64, lw: f64, b: f64, om: f64) -> f64 {
    sw * sw / lw * 0.8 * (PI * lw / (4.0 * b)).cbrt() / (1.0 + (4.0 * b * om / PI).powi(2))
}
fn phi_q(sw: f64, lw: f64, b: f64, om: f64) -> f64 {
    om * om / (1.0 + (4.0 * b * om / PI).powi(2)) * phi_vw(sw, lw, om)
}
fn phi_r(sv: f64, lv: f64, b: f64, om: f64) -> f64 {
    om * om / (1.0 + (3.0 * b * om / PI).powi(2)) * phi_vw(sv, lv, om)
}
fn r_u(s: f64, l: f64, xi: f64) -> f64 {
    s * s * (-xi.abs() / l).exp()
}
fn r_vw(s: f64, l: f64, xi: f64) -> f64 {
    s * s * (1.0 - xi.abs() / (2.0 * l)) * (-xi.abs() / l).exp()
}

/// ∫₀^∞ f(Ω) dΩ with Ω = tan θ / ℓ (ℓ = `length`, m), composite Simpson in θ ∈ [0, π/2] (n even).
/// For integrands decaying like Ω^{-2} the transformed integrand is bounded and smooth.
fn integrate_0_inf(f: impl Fn(f64) -> f64, length: f64, n: usize) -> f64 {
    let h = (PI / 2.0) / n as f64;
    let g = |th: f64| -> f64 {
        if th >= PI / 2.0 {
            // f ~ C Ω^-2 ⇒ f(tanθ/ℓ)·sec²θ/ℓ → C ℓ/sin²θ: finite; evaluate just below π/2.
            let th2 = PI / 2.0 - 1e-9;
            let c = th2.cos();
            return f(th2.tan() / length) / (c * c) / length;
        }
        let c = th.cos();
        f(th.tan() / length) / (c * c) / length
    };
    let mut s = g(0.0) + g(PI / 2.0);
    for i in 1..n {
        s += if i % 2 == 1 { 4.0 } else { 2.0 } * g(i as f64 * h);
    }
    s * h / 3.0
}

fn rel(a: f64, b: f64) -> f64 {
    ((a - b) / b).abs()
}

#[test]
fn closed_form_autocovariances_reproduce_the_spec_spectra() {
    // Φ(Ω) = (2/π) ∫₀^∞ R(ξ) cos(Ωξ) dξ; Simpson on ξ ∈ [0, 60 L] with 600 000 panels
    // (h = 1e-4 L; error ≈ h⁴ |f⁗|/180 · 60L ≲ 1e-12 relative for ΩL ≤ 10; tail e^{-60} ≈ 1e-26).
    // Tolerance 1e-8 relative.
    let (s, l) = (1.3, 250.0);
    for oml in [0.0, 0.1, 0.5, 1.0, 3.0, 10.0] {
        let om = oml / l;
        let n = 600_000;
        let h = 60.0 * l / n as f64;
        let mut acc = [0.0f64; 2];
        for i in 0..=n {
            let xi = i as f64 * h;
            let w = if i == 0 || i == n {
                1.0
            } else if i % 2 == 1 {
                4.0
            } else {
                2.0
            };
            acc[0] += w * r_u(s, l, xi) * (om * xi).cos();
            acc[1] += w * r_vw(s, l, xi) * (om * xi).cos();
        }
        let fu = 2.0 / PI * acc[0] * h / 3.0;
        let fw = 2.0 / PI * acc[1] * h / 3.0;
        assert!(
            rel(fu, phi_u(s, l, om)) < 1e-8,
            "u ΩL={oml}: {fu} vs {}",
            phi_u(s, l, om)
        );
        assert!(
            rel(fw, phi_vw(s, l, om)) < 1e-8,
            "w ΩL={oml}: {fw} vs {}",
            phi_vw(s, l, om)
        );
    }
}

/// Parameter sets used by the deterministic checks.
fn param_sets() -> Vec<(DrydenParams, &'static str)> {
    vec![
        (
            DrydenParams::isotropic(1.0, 1750.0 * FT, Some(10.0)).unwrap(),
            "isotropic 1750 ft b=10",
        ),
        (
            DrydenParams::mil_f_8785c_low_altitude(100.0 * FT, 15.0, Some(30.0)).unwrap(),
            "low-alt 100 ft b=30",
        ),
        (
            DrydenParams::new([1.5, 2.0, 0.7], [300.0, 150.0, 60.0], Some(12.0)).unwrap(),
            "anisotropic b=12",
        ),
        (
            DrydenParams::new([0.4, 0.9, 2.5], [40.0, 900.0, 15.0], Some(2.0)).unwrap(),
            "extreme ratios b=2",
        ),
    ]
}

#[test]
fn stationary_std_equals_integrals_of_the_spec_spectra_for_any_v_and_dt() {
    // σ² = ∫₀^∞ Φ dΩ by quadrature of the spec formulas (not the crate's closed forms).
    // Simpson with 200 000 panels after Ω = tanθ/s: smooth bounded integrand, error ≪ 1e-9.
    // Tolerance 1e-7 relative (crate: Lyapunov LU solve on ≤ 9×9 Kronecker system, ~1e-12).
    // Spatial statistics must be independent of V (frozen turbulence) and of dt (exact
    // discretisation preserves P∞): crate values compared across V ∈ {5, 50, 250} m/s and
    // dt ∈ {0.004, 0.02, 0.2} s.
    let (mut ran, mut skipped) = (0, 0);
    for (p, name) in param_sets() {
        let b = p.wingspan.unwrap();
        let n = 200_000;
        let su = integrate_0_inf(|o| phi_u(p.sigma_u, p.length_u, o), p.length_u, n).sqrt();
        let sv = integrate_0_inf(|o| phi_vw(p.sigma_v, p.length_v, o), p.length_v, n).sqrt();
        let sw = integrate_0_inf(|o| phi_vw(p.sigma_w, p.length_w, o), p.length_w, n).sqrt();
        let sp = integrate_0_inf(|o| phi_p(p.sigma_w, p.length_w, b, o), 4.0 * b / PI, n).sqrt();
        let sq =
            integrate_0_inf(|o| phi_q(p.sigma_w, p.length_w, b, o), p.length_w.min(b), n).sqrt();
        let sr =
            integrate_0_inf(|o| phi_r(p.sigma_v, p.length_v, b, o), p.length_v.min(b), n).sqrt();
        assert!(
            rel(su, p.sigma_u) < 1e-7 && rel(sv, p.sigma_v) < 1e-7 && rel(sw, p.sigma_w) < 1e-7
        );
        for &v in &[5.0, 50.0, 250.0] {
            for &dt in &[0.004, 0.02, 0.2] {
                let t = match DrydenTurbulence::new(p, v, dt, 7) {
                    Ok(t) => t,
                    // Err for valid inputs is defect D1 (covered by an ignored test below); skip the
                    // statistical comparison for that combination but record it.
                    Err(e) => {
                        println!("{name} V={v} dt={dt}: Err({e}) — see defect D1");
                        skipped += 1;
                        continue;
                    }
                };
                ran += 1;
                let s = t.stationary_std();
                let r = s.rates.unwrap();
                for (what, ours, reference) in [
                    ("u", s.velocity.x, su),
                    ("v", s.velocity.y, sv),
                    ("w", s.velocity.z, sw),
                    ("p", r.x, sp),
                    ("q", r.y, sq),
                    ("r", r.z, sr),
                ] {
                    assert!(
                        rel(ours, reference) < 1e-7,
                        "{name} V={v} dt={dt} σ_{what}: crate {ours} vs ∫Φ {reference}"
                    );
                }
            }
        }
        println!("{name}: σp={sp:.6e} σq={sq:.6e} σr={sr:.6e} rad/s (quadrature of spec PSDs)");
    }
    // Guard against a vacuous pass: at most 2 of the 36 combinations may hit D1.
    println!("combinations checked: {ran}, skipped (D1): {skipped}");
    assert!(
        ran >= 34,
        "too many combinations rejected by the constructor: {skipped}"
    );
}

/// Runs `n` steps on `streams` independent streams and returns the per-step samples.
fn simulate(p: DrydenParams, v: f64, dt: f64, n: usize, stream: u64) -> Vec<[f64; 6]> {
    let mut t = DrydenTurbulence::with_stream(p, v, dt, 20_261_210, stream).unwrap();
    let mut out = Vec::with_capacity(n);
    for _ in 0..n {
        let s = t.step();
        let r = s.rates.unwrap_or_default();
        out.push([s.velocity.x, s.velocity.y, s.velocity.z, r.x, r.y, r.z]);
    }
    out
}

#[test]
fn sampled_autocovariance_equals_continuous_autocovariance_at_lags() {
    // Two configurations with the same spatial sample spacing V·dt = 50 m and L = 100 m
    // (frozen-turbulence V-invariance): (V=50, dt=1.0) and (V=200, dt=0.25). dt = T/2 is very
    // coarse: a forward-Euler discretisation would give lag-1 correlation 0.5 for u instead of
    // e^{-1/2} = 0.607, i.e. ~100 standard errors off.
    // Estimator: γ̂(k) = mean over streams of (1/(N−k)) Σ x_i x_{i+k} (mean known = 0).
    // Standard error (Bartlett, Gaussian, mean known): Var γ̂(k) ≈ (1/N_tot) Σ_m [R(m)² + R(m+k)R(m−k)]
    // evaluated with the analytic R. Tolerance: 5 standard errors (per check; 40 checks →
    // family-wise false-alarm probability < 40·5.7e-7 ≈ 2e-5).
    let p = DrydenParams::new([1.0, 0.8, 1.2], [100.0, 100.0, 100.0], Some(10.0)).unwrap();
    for &(v, dt) in &[(50.0, 1.0), (200.0, 0.25)] {
        let (n, streams) = (250_000usize, 8u64);
        let runs: Vec<_> = (0..streams).map(|s| simulate(p, v, dt, n, s)).collect();
        for (c, sigma, l, r_fn) in [
            (
                0usize,
                p.sigma_u,
                p.length_u,
                r_u as fn(f64, f64, f64) -> f64,
            ),
            (1, p.sigma_v, p.length_v, r_vw as fn(f64, f64, f64) -> f64),
            (2, p.sigma_w, p.length_w, r_vw as fn(f64, f64, f64) -> f64),
        ] {
            for k in [0usize, 1, 2, 4, 8] {
                let mut est = 0.0;
                for run in &runs {
                    let mut acc = 0.0;
                    for i in 0..n - k {
                        acc += run[i][c] * run[i + k][c];
                    }
                    est += acc / (n - k) as f64;
                }
                est /= streams as f64;
                let rr = |m: i64| r_fn(sigma, l, m as f64 * v * dt);
                let mut var = 0.0;
                for m in -400i64..=400 {
                    var += rr(m).powi(2) + rr(m + k as i64) * rr(m - k as i64);
                }
                let se = (var / (n as f64 * streams as f64)).sqrt();
                let reference = rr(k as i64);
                println!(
                    "V={v} dt={dt} ch={c} lag ξ={:.0} m: est {est:+.5} ref {reference:+.5} ({:+.2} SE)",
                    k as f64 * v * dt,
                    (est - reference) / se
                );
                assert!(
                    (est - reference).abs() <= 5.0 * se,
                    "V={v} dt={dt} ch={c} k={k}"
                );
            }
        }
    }
}

/// Note for integrators (report O2), reviewer's derivation. Body FRD axes, point r on the
/// airframe, relative air velocity `v_air(r) − v_ac(r) = [v_g + (r·∇)v_g] − [v_cg + ω × r]`.
/// * Nose, r = (l,0,0), pitch ω = (0,q,0): ω×r = (0,0,−ql), so the z-relative flow is
///   `w_g + l ∂w_g/∂x − w + q l`. A gust gradient therefore acts like an airplane pitch rate
///   `+∂w_g/∂x = +q_g`, whereas the uniform gust acts like an airplane velocity `−w_g`.
/// * Right tip, r = (0,l,0), roll ω = (p,0,0): ω×r = (0,0,pl), relative flow
///   `l ∂w_g/∂y − p l`, which equals airplane roll rate `−∂w_g/∂y = +p_g`.
/// * Nose, yaw ω = (0,0,r): ω×r = (0,rl,0), relative flow `l ∂v_g/∂x − r l`, which equals airplane
///   yaw rate `−∂v_g/∂x = +r_g`.
///
/// Hence, with MIL-F-8785C's definitions, the aerodynamic rates are ω + ω_g while the velocities
/// are v − v_g ("equivalent in effect to airplane angular velocities", §3.7.5).
#[test]
fn angular_rate_signs_and_independence_follow_mil_f_8785c() {
    // q_g = +∂w_g/∂x and r_g = −∂v_g/∂x (§3.7.5). With x = V t, a positive q must go with w
    // increasing along the path: C_q = E[q_k (w_{k+1} − w_{k−1})] > 0, while
    // C_r = E[r_k (v_{k+1} − v_{k−1})] < 0. Independence (§3.7.5): E[p w] = E[p v] = E[q v] =
    // E[r w] = E[u q] = 0. Standard errors by batch means (64 batches ≫ correlation length).
    // Criteria (fixed before running): sign tests require |C| ≥ 10 SE with the stated sign;
    // independence requires |normalised cross-correlation| ≤ 5 SE.
    let p = DrydenParams::isotropic(1.0, 100.0, Some(10.0)).unwrap();
    let (v, dt) = (50.0, 0.05);
    let x = simulate(p, v, dt, 1 << 20, 3);
    let batch_stat = |f: &dyn Fn(usize) -> f64| -> (f64, f64) {
        let nb = 64;
        let len = (x.len() - 2) / nb;
        let means: Vec<f64> = (0..nb)
            .map(|b| (0..len).map(|i| f(1 + b * len + i)).sum::<f64>() / len as f64)
            .collect();
        let m = means.iter().sum::<f64>() / nb as f64;
        let var = means.iter().map(|a| (a - m).powi(2)).sum::<f64>() / (nb as f64 - 1.0);
        (m, (var / nb as f64).sqrt())
    };
    let (cq, se_q) = batch_stat(&|k| x[k][4] * (x[k + 1][2] - x[k - 1][2]));
    let (cr, se_r) = batch_stat(&|k| x[k][5] * (x[k + 1][1] - x[k - 1][1]));
    println!(
        "C_q = {cq:+.4e} ({:+.1} SE), C_r = {cr:+.4e} ({:+.1} SE)",
        cq / se_q,
        cr / se_r
    );
    assert!(cq >= 10.0 * se_q, "q_g sign: expected +∂w/∂x");
    assert!(cr <= -10.0 * se_r, "r_g sign: expected −∂v/∂x");
    for (a, b, name) in [
        (3, 2, "p·w"),
        (3, 1, "p·v"),
        (4, 1, "q·v"),
        (5, 2, "r·w"),
        (0, 4, "u·q"),
        (0, 2, "u·w"),
    ] {
        let (c, se) = batch_stat(&|k| x[k][a] * x[k][b]);
        println!("E[{name}] = {c:+.3e} ({:+.2} SE)", c / se);
        assert!(c.abs() <= 5.0 * se, "{name} should be uncorrelated");
    }
}

#[test]
fn low_altitude_parameters_reviewer_evaluation() {
    // Figures 10/11 and §3.7.3.4 evaluated in ft by the reviewer; tolerance 1e-12 relative.
    for &h_ft in &[10.0, 17.3, 50.0, 200.0, 512.0, 999.0, 1000.0] {
        let u20 = 12.0;
        let p = DrydenParams::mil_f_8785c_low_altitude(h_ft * FT, u20, None).unwrap();
        let base: f64 = 0.177 + 0.000823 * h_ft;
        assert!(rel(p.sigma_w, 0.1 * u20) < 1e-12);
        assert!(rel(p.sigma_u, 0.1 * u20 / base.powf(0.4)) < 1e-12);
        assert!(rel(p.sigma_v, p.sigma_u) < 1e-15);
        assert!(rel(p.length_u / FT, h_ft / base.powf(1.2)) < 1e-12);
        assert!(rel(p.length_v, p.length_u) < 1e-15);
        assert!(rel(p.length_w / FT, h_ft) < 1e-12);
    }
    assert!(
        (aeroforge_atmos::turbulence::MIL_F_8785C_DRYDEN_SCALE_LENGTH_HIGH_ALTITUDE - 533.4).abs()
            < 1e-9
    );
}

#[test]
fn reproducibility_and_seed_edges() {
    let p = DrydenParams::isotropic(1.0, 300.0, Some(10.0)).unwrap();
    for seed in [0u64, 1, u64::MAX] {
        let a = simulate(p, 60.0, 0.01, 1000, 5);
        let b = simulate(p, 60.0, 0.01, 1000, 5);
        assert_eq!(a, b, "seed {seed}");
        let mut t = DrydenTurbulence::with_stream(p, 60.0, 0.01, seed, u64::MAX).unwrap();
        for _ in 0..100 {
            let s = t.step();
            assert!(s.velocity.iter().all(|x| x.is_finite()));
        }
    }
    assert_ne!(
        simulate(p, 60.0, 0.01, 10, 1),
        simulate(p, 60.0, 0.01, 10, 2)
    );
}

#[test]
fn invalid_inputs_are_errors() {
    let ok = DrydenParams::isotropic(1.0, 300.0, Some(10.0)).unwrap();
    for v in [0.0, -1.0, f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
        assert!(DrydenTurbulence::new(ok, v, 0.01, 0).is_err(), "V={v}");
    }
    for dt in [0.0, -0.01, f64::NAN, f64::INFINITY] {
        assert!(DrydenTurbulence::new(ok, 50.0, dt, 0).is_err(), "dt={dt}");
    }
    for s in [-1.0, f64::NAN, f64::INFINITY] {
        assert!(DrydenParams::isotropic(s, 300.0, None).is_err(), "σ={s}");
    }
    for l in [0.0, -5.0, f64::NAN, f64::INFINITY] {
        assert!(DrydenParams::isotropic(1.0, l, None).is_err(), "L={l}");
    }
    for b in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        assert!(
            DrydenParams::isotropic(1.0, 300.0, Some(b)).is_err(),
            "b={b}"
        );
    }
    for h in [f64::NAN, 9.9 * FT, 1000.1 * FT, -1.0] {
        assert!(
            DrydenParams::mil_f_8785c_low_altitude(h, 10.0, None).is_err(),
            "h={h}"
        );
    }
    assert!(DrydenParams::mil_f_8785c_low_altitude(100.0 * FT, -1.0, None).is_err());
    // Validation is also applied to struct-literal params (fields are pub).
    let mut bad = ok;
    bad.sigma_w = f64::NAN;
    assert!(DrydenTurbulence::new(bad, 50.0, 0.01, 0).is_err());
}

/// Runs a constructor + 1000 steps in a thread with a timeout; returns a description.
fn outcome(sigma: f64, l: f64, b: Option<f64>, v: f64, dt: f64) -> Result<String, String> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let r = std::panic::catch_unwind(move || {
            let p = DrydenParams::isotropic(sigma, l, b).map_err(|e| format!("params: {e}"))?;
            let mut t = DrydenTurbulence::new(p, v, dt, 1).map_err(|e| format!("new: {e}"))?;
            let std = t.stationary_std();
            let mut finite = true;
            for _ in 0..1000 {
                let s = t.step();
                finite &= s.velocity.iter().all(|x| x.is_finite());
                if let Some(r) = s.rates {
                    finite &= r.iter().all(|x| x.is_finite());
                }
            }
            let sig_ok = std
                .velocity
                .iter()
                .all(|x| (x - sigma).abs() <= 1e-6 * sigma);
            Ok::<_, String>(format!("Ok finite={finite} σ_ok={sig_ok}"))
        });
        let _ = tx.send(match r {
            Ok(x) => x.map_err(|e| format!("Err: {e}")),
            Err(_) => Err("PANIC".to_string()),
        });
    });
    match rx.recv_timeout(Duration::from_secs(60)) {
        Ok(Ok(s)) => Ok(s),
        Ok(Err(s)) if s == "PANIC" => panic!("panic for σ={sigma} L={l} b={b:?} V={v} dt={dt}"),
        Ok(Err(s)) => Err(s),
        Err(_) => panic!("hang (> 60 s) for σ={sigma} L={l} b={b:?} V={v} dt={dt}"),
    }
}

#[test]
fn extreme_inputs_never_panic_or_hang() {
    // Requirement: errors, not panics (and no infinite loops in the eigen/Lyapunov solvers).
    let mut cases = vec![];
    for v in [1e-300, 1e-12, 1e-3, 0.1, 1e6, 1e300] {
        cases.push((1.0, 500.0, Some(10.0), v, 0.01));
    }
    for dt in [1e-300, 1e-12, 1e-6, 1e3, 1e300] {
        cases.push((1.0, 500.0, Some(10.0), 50.0, dt));
    }
    for s in [0.0, 1e-300, 1e150, 1e200, f64::MAX] {
        cases.push((s, 500.0, Some(10.0), 50.0, 0.01));
    }
    for l in [1e-300, 1e-12, 1e12, 1e300] {
        cases.push((1.0, l, Some(10.0), 50.0, 0.01));
    }
    for b in [1e-300, 1e-9, 1e9, 1e300] {
        cases.push((1.0, 500.0, Some(b), 50.0, 0.01));
    }
    for (s, l, b, v, dt) in cases {
        let r = outcome(s, l, b, v, dt);
        println!("σ={s:e} L={l:e} b={b:?} V={v:e} dt={dt:e}: {r:?}");
    }
}

#[test]
#[ignore = "defect D1 (high): DrydenTurbulence::new returns Err(Numerical) for valid, common inputs \
            (dt ≪ L/V, e.g. L=1750 ft, b=10 m, V=12 m/s, dt=1 ms); Qd = P∞ − ΦP∞Φᵀ cancellation vs \
            psd_sqrt tolerance — see validation/reports/atmosphere-verification.md"]
fn valid_small_dt_or_low_speed_configurations_construct() {
    let l1750 = 1750.0 * FT;
    let cases = [
        (l1750, 10.0, 12.0, 0.001, "b=10 m, V=12 m/s, 1 kHz"),
        (l1750, 1.0, 30.0, 0.001, "b=1 m small UAV, V=30 m/s, 1 kHz"),
        (l1750, 1.0, 5.0, 0.01, "b=1 m, V=5 m/s, 100 Hz"),
        (
            l1750,
            10.0,
            0.5,
            0.005,
            "b=10 m, V=0.5 m/s (near hover), 200 Hz",
        ),
        (500.0, 10.0, 50.0, 1e-6, "dt=1 µs"),
    ];
    let mut failures = vec![];
    for (l, b, v, dt, what) in cases {
        let p = DrydenParams::isotropic(1.0, l, Some(b)).unwrap();
        match DrydenTurbulence::new(p, v, dt, 1) {
            Ok(t) => assert!(rel(t.stationary_std().velocity.z, 1.0) < 1e-9),
            Err(e) => failures.push(format!("{what}: {e}")),
        }
    }
    assert!(
        failures.is_empty(),
        "valid inputs rejected:\n{}",
        failures.join("\n")
    );
}

#[test]
#[ignore = "defect D2 (low): extreme but accepted inputs (V=1e300, V=1e-300, L=1e-300, L=1e300, \
            dt=1e300, b=1e-300, σ=f64::MAX) return Ok with NaN/inf samples or zero v/w variance \
            instead of Err — see validation/reports/atmosphere-verification.md"]
fn accepted_inputs_give_finite_correct_output() {
    let cases = [
        (1.0, 500.0, Some(10.0), 1e300, 0.01),
        (1.0, 500.0, Some(10.0), 1e-300, 0.01),
        (1.0, 1e-300, Some(10.0), 50.0, 0.01),
        (1.0, 1e300, Some(10.0), 50.0, 0.01),
        (1.0, 500.0, Some(10.0), 50.0, 1e300),
        (1.0, 500.0, Some(1e-300), 50.0, 0.01),
        (f64::MAX, 500.0, Some(10.0), 50.0, 0.01),
    ];
    let mut bad = vec![];
    for (s, l, b, v, dt) in cases {
        if let Ok(desc) = outcome(s, l, b, v, dt) {
            if desc != "Ok finite=true σ_ok=true" {
                bad.push(format!("σ={s:e} L={l:e} b={b:?} V={v:e} dt={dt:e}: {desc}"));
            }
        }
    }
    assert!(
        bad.is_empty(),
        "accepted inputs with wrong output:\n{}",
        bad.join("\n")
    );
}
