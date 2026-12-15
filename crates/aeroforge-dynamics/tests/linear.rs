//! Linearisation and modal-analysis verification.
mod common;
use aeroforge_core::constants::G0;
use aeroforge_dynamics::linear::{Mode, full_modes, lateral_modes, longitudinal_modes};
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{Integrator, LinearizeOptions, TrimSpec, VelocityStates, linearize, trim};
use common::*;
use nalgebra::{DMatrix, DVector};

fn level() -> (
    aeroforge_dynamics::AircraftDynamicsModel,
    aeroforge_dynamics::TrimResult,
) {
    let m = ga_ideal();
    let r = trim(&m, &std_env(), &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    (m, r)
}

fn find<'a>(ms: &'a [Mode], label: &str) -> &'a Mode {
    ms.iter()
        .find(|m| m.label == label)
        .unwrap_or_else(|| panic!("no {label} in {ms:?}"))
}

#[test]
fn a_matrix_step_size_insensitive() {
    // Central differences: truncation ∝ h², rounding ∝ ε/h. For relative steps 1e-4 … 1e-6 both
    // are ≤ ~1e-8 relative to max|A| for this smooth model, so entries must agree to 1e-6.
    let (m, r) = level();
    let lin = |h: f64| {
        linearize(
            &m,
            &std_env(),
            &r,
            &LinearizeOptions {
                step: h,
                ..Default::default()
            },
        )
        .unwrap()
        .a
    };
    let (a1, a2, a3) = (lin(1e-4), lin(f64::EPSILON.cbrt()), lin(1e-6));
    let scale = a2.abs().max();
    let d12 = (&a1 - &a2).abs().max() / scale;
    let d23 = (&a3 - &a2).abs().max() / scale;
    println!(
        "A step sensitivity: |A(1e-4)−A(6e-6)| {d12:.2e}, |A(1e-6)−A(6e-6)| {d23:.2e} (relative to max|A| = {scale:.3})"
    );
    assert!(d12 < 1e-6 && d23 < 1e-6);
}

fn rk4_linear(a: &DMatrix<f64>, x0: &DVector<f64>, dt: f64, n: usize) -> Vec<DVector<f64>> {
    let mut out = vec![x0.clone()];
    let mut x = x0.clone();
    for _ in 0..n {
        let k1 = a * &x;
        let k2 = a * (&x + &k1 * (dt / 2.0));
        let k3 = a * (&x + &k2 * (dt / 2.0));
        let k4 = a * (&x + &k3 * dt);
        x += (k1 + k2 * 2.0 + k3 * 2.0 + k4) * (dt / 6.0);
        out.push(x.clone());
    }
    out
}

#[test]
fn linear_vs_nonlinear_error_scales_quadratically() {
    let (m, r) = level();
    let lm = linearize(&m, &std_env(), &r, &LinearizeOptions::default()).unwrap();
    // Perturbation direction (12-state body form): Δv, Δw = 50ε m/s (≈ ε rad of β, α),
    // Δp = ε, Δq = 0.5ε rad/s.
    let mut d = DVector::zeros(12);
    d[4] = 50.0;
    d[5] = 50.0;
    d[9] = 1.0;
    d[10] = 0.5;
    let (dt, tf) = (0.01, 10.0);
    let n = (tf / dt) as usize;
    let err = |eps: f64| -> (f64, f64) {
        let dx0 = &d * eps;
        let xl = rk4_linear(&lm.a, &dx0, dt, n);
        let xe0: Vec<f64> = lm.x0.iter().zip(dx0.iter()).map(|(a, b)| a + b).collect();
        let x0 = aeroforge_dynamics::sim::state_from_euler(
            &m,
            [xe0[0], xe0[1], xe0[2]],
            [xe0[3], xe0[4], xe0[5]],
            [xe0[6], xe0[7], xe0[8]],
            [xe0[9], xe0[10], xe0[11]],
            &r.control_vector(&m),
        );
        let t = simulate_with(
            &m,
            &std_env(),
            &InputSchedule::constant(r.control_vector(&m)),
            &x0,
            &SimOptions {
                dt,
                duration: tf,
                integrator: Integrator::Rk4,
                output_every: 1,
                renormalize_quaternion: true,
                stop_below_altitude: None,
                error_estimate: false,
            },
        )
        .unwrap();
        let names = [
            "pN", "pE", "pD", "u", "v", "w", "phi", "theta", "psi", "p", "q", "r",
        ];
        // nominal trajectory: trim state with positions advancing at the trim velocity
        let xd0 = m
            .evaluate(&std_env(), 0.0, &r.state, &r.control_vector(&m))
            .xdot;
        let (mut emax, mut lmax): (f64, f64) = (0.0, 0.0);
        #[allow(clippy::needless_range_loop)]
        for k in 0..=n {
            let tk = k as f64 * dt;
            for (j, nm) in names.iter().enumerate() {
                let mut nom = lm.x0[j];
                if j < 3 {
                    nom += xd0[j] * tk;
                }
                let dnl = t.get(nm).unwrap()[k] - nom;
                emax = emax.max((dnl - xl[k][j]).abs());
                lmax = lmax.max(xl[k][j].abs());
            }
        }
        (emax, lmax)
    };
    let (e1, l1) = err(0.02);
    let (e2, l2) = err(0.01);
    let (e3, l3) = err(0.005);
    println!(
        "linear vs nonlinear (10 s): eps 0.02 err {e1:.3e} (rel {:.2e}), 0.01 err {e2:.3e} (rel {:.2e}), 0.005 err {e3:.3e} (rel {:.2e}); ratios {:.3}, {:.3}",
        e1 / l1,
        e2 / l2,
        e3 / l3,
        e1 / e2,
        e2 / e3
    );
    // The neglected Taylor terms are O(ε²) (+ O(ε³)); FD error in A (~1e-9 relative) and RK4
    // error (common to both) are orders of magnitude smaller. Halving ε must divide the error by
    // 4·(1 + O(ε)): band [3.6, 4.4].
    assert!((3.6..=4.4).contains(&(e1 / e2)) && (3.6..=4.4).contains(&(e2 / e3)));
}

#[test]
fn modes_vs_textbook_approximations() {
    // APPROXIMATION CHECK, not a benchmark: compares the decoupled 4-state eigenvalues of the
    // linearised nonlinear model with the classical short-period and phugoid (Lanchester)
    // approximate formulas (Nelson 1998, ch. 4), evaluated with the same derivatives.
    let (m, r) = level();
    let lm = linearize(&m, &std_env(), &r, &LinearizeOptions::default()).unwrap();
    let long = lm.longitudinal(&["elevator", "throttle"]).unwrap();
    let modes = longitudinal_modes(&long.a);
    let sp = find(&modes, "short_period");
    let ph = find(&modes, "phugoid");
    let d = match &ga_spec().elements[0] {
        ElementSpec::Derivatives { derivatives, .. } => (**derivatives).clone(),
        _ => unreachable!(),
    };
    let (s, c, mass, iyy) = (16.2, 1.5, 1100.0, 1800.0);
    let rho = aeroforge_dynamics::environment::us1976_sample(1000.0, 0.0).density;
    let u0 = r.airspeed;
    let q = 0.5 * rho * u0 * u0;
    let cl_trim = mass * G0 / (q * s);
    let cd_trim = d.CD0 + d.CD_k * cl_trim * cl_trim;
    // Short period: ωn² = Zα Mq/u0 − Mα, 2ζωn = −(Mq + Mα̇ + Zα/u0), with
    // Zα = −(CLα + CD)q̄S/m, Mα = Cmα q̄Sc̄/Iyy, Mq = Cmq (c̄/2u0) q̄Sc̄/Iyy, Mα̇ likewise.
    let z_a = -(d.CL_alpha + cd_trim) * q * s / mass;
    let m_a = d.Cm_alpha * q * s * c / iyy;
    let m_q = d.Cm_q * (c / (2.0 * u0)) * q * s * c / iyy;
    let m_ad = d.Cm_alphadot * (c / (2.0 * u0)) * q * s * c / iyy;
    let wn_sp = (z_a * m_q / u0 - m_a).sqrt();
    let z_sp = -(m_q + m_ad + z_a / u0) / (2.0 * wn_sp);
    // Phugoid (Lanchester): ωn = √2 g/u0, ζ = CD/(√2 CL).
    let wn_ph = std::f64::consts::SQRT_2 * G0 / u0;
    let z_ph = cd_trim / (std::f64::consts::SQRT_2 * cl_trim);
    // Reduced-order phugoid with quasi-steady short period (ẇ = q̇ = 0, q = θ̇; derivation in
    // docs/modules/dynamics.md §8.3): ωn² = (−g Zu/u0)·Mα/(Mα − Zα Mq/u0) with Mu = 0 and
    // Zu = −2 CL q̄S/(m u0) (no Mach or thrust-speed effects in this model) — i.e. Lanchester's
    // ωn² = 2g²/u0² times the pitch-stiffness factor.
    let k_stiff = m_a / (m_a - z_a * m_q / u0);
    let wn_ph_r = wn_ph * k_stiff.sqrt();
    println!(
        "short period: model wn {:.4} zeta {:.4} | approx wn {wn_sp:.4} zeta {z_sp:.4}",
        sp.wn, sp.zeta
    );
    println!(
        "phugoid:      model wn {:.4} zeta {:.4} | Lanchester wn {wn_ph:.4} ({:+.1} %) zeta {z_ph:.4} | reduced-order wn {wn_ph_r:.4} ({:+.2} %)",
        ph.wn,
        ph.zeta,
        100.0 * (ph.wn / wn_ph - 1.0),
        100.0 * (ph.wn / wn_ph_r - 1.0)
    );
    // Tolerances (approximation error, not numerical error). Fixed before the first run:
    // short-period approximation neglects speed coupling (ω_ph/ω_sp ≈ 0.06) → ωn within 5 %,
    // ζ within 10 %; Lanchester damping is known to be crude → ζ_ph within 50 %.
    assert!((sp.wn - wn_sp).abs() <= 0.05 * wn_sp);
    assert!((sp.zeta - z_sp).abs() <= 0.10 * z_sp);
    assert!((ph.zeta - z_ph).abs() <= 0.50 * z_ph);
    // HISTORY: the first run asserted the Lanchester ωn
    // within 10 % and failed (−14.8 %). The difference is the pitch-stiffness factor above
    // (predicted −15.3 % before comparing with the model), so the Lanchester ωn is now reported
    // only, and the reduced-order formula is asserted within 5 % (the remaining neglected terms
    // are ẇ, q̇ and Xw coupling, O(ω_ph²/ω_sp²) ≈ 0.3 % plus Xw effects). This tolerance was
    // chosen after the Lanchester failure was observed.
    assert!((ph.wn - wn_ph_r).abs() <= 0.05 * wn_ph_r);
}

#[test]
fn lateral_labels_and_form_invariance() {
    let (m, r) = level();
    let body = linearize(&m, &std_env(), &r, &LinearizeOptions::default()).unwrap();
    let wind = linearize(
        &m,
        &std_env(),
        &r,
        &LinearizeOptions {
            velocity: VelocityStates::Wind,
            ..Default::default()
        },
    )
    .unwrap();
    let lat = lateral_modes(&body.lateral(&["aileron", "rudder"]).unwrap().a);
    for l in &lat {
        println!(
            "lateral {}: re {:.5} im {:.5} wn {:.4} zeta {:.4} tau {:.3}",
            l.label, l.re, l.im, l.wn, l.zeta, l.time_constant
        );
    }
    let dr = find(&lat, "dutch_roll");
    let roll = find(&lat, "roll_subsidence");
    let sp = find(&lat, "spiral");
    assert!(dr.im > 0.0 && roll.im == 0.0 && sp.im == 0.0 && roll.wn > sp.wn);
    // Spiral stability expected from Clβ·Cnr > Cnβ·Clr for these derivatives (0.0089 > 0.0065).
    assert!(sp.stable);
    // Eigenvalues are invariant under the (u,v,w) ↔ (V,α,β) change of coordinates: compare
    // the non-neutral modes of both 12-state matrices; FD errors ~1e-9 → tolerance 1e-6·|λ|.
    let eb = aeroforge_dynamics::linear::eigen_modes(&body.a);
    let ew = aeroforge_dynamics::linear::eigen_modes(&wind.a);
    for mb in eb.iter().filter(|m| m.wn > 1e-4) {
        let best = ew
            .iter()
            .map(|mw| ((mb.re - mw.re).powi(2) + (mb.im - mw.im).powi(2)).sqrt())
            .fold(f64::INFINITY, f64::min);
        assert!(
            best <= 1e-6 * mb.wn.max(1.0),
            "mode {mb:?} not found in wind form (min dist {best:e})"
        );
    }
    // Wind-form decoupled subsystems label the same modes.
    let lw = longitudinal_modes(&wind.longitudinal(&["elevator"]).unwrap().a);
    assert!(
        lw.iter().any(|m| m.label == "short_period") && lw.iter().any(|m| m.label == "phugoid")
    );
    // Full-system labelling by matching to decoupled modes (5 % relative distance).
    let long = longitudinal_modes(&body.longitudinal(&["elevator"]).unwrap().a);
    let full = full_modes(&body, &long, &lat, 0.05);
    for l in [
        "short_period",
        "phugoid",
        "dutch_roll",
        "roll_subsidence",
        "spiral",
    ] {
        assert!(
            full.iter().any(|m| m.label == l),
            "{l} missing in full model: {full:?}"
        );
    }
    for f in &full {
        println!("full {}: re {:.6} im {:.6}", f.label, f.re, f.im);
    }
}

#[test]
fn actuator_states_in_linear_model() {
    // With lagged actuators included, each actuator contributes an eigenvalue −1/τ (decoupled
    // from the airframe in the A matrix): elevator τ = 0.05 s → −20 1/s.
    let m = ga();
    let r = trim(&m, &std_env(), &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let lm = linearize(
        &m,
        &std_env(),
        &r,
        &LinearizeOptions {
            include_actuators: true,
            ..Default::default()
        },
    )
    .unwrap();
    assert_eq!(lm.a.nrows(), 16);
    let i = lm
        .state_names
        .iter()
        .position(|s| s == "act_elevator")
        .unwrap();
    assert!((lm.a[(i, i)] + 20.0).abs() < 1e-6);
    assert!((lm.b[(i, 0)] - 20.0).abs() < 1e-6);
}

#[test]
fn step_study_reported() {
    // Default linearisation carries a step study; for this smooth model the variation is
    // at the FD noise level (≤ 1e-6 relative, as in a_matrix_step_size_insensitive).
    let (m, r) = level();
    let lm = linearize(&m, &std_env(), &r, &LinearizeOptions::default()).unwrap();
    let st = lm.step_study.unwrap();
    println!("step study: {st:?}");
    assert!(st.a_max_rel < 1e-6 && st.b_max_rel < 1e-6 && st.eigenvalue_max_abs < 1e-5);
}

#[test]
fn sea_level_altitude_column_matches_hydrostatics() {
    use aeroforge_atmos::isa::{LAYER_LAPSE, M0, R_STAR, T0};
    use aeroforge_dynamics::AircraftDynamicsModel;

    // With acceleration derivatives disabled, the fixed-state aerodynamic
    // force scales with density. Thrust is axial and g is constant. At level
    // trim, F_aero,z/m = -g cos(theta). At sea level dH/dh = 1 and pD = -h,
    // so hydrostatics and rho = p/(RT) give d ln rho / d pD = (g/R + L)/T.
    let mut spec = ga_spec();
    let ElementSpec::Derivatives { derivatives: d, .. } = &mut spec.elements[0] else {
        panic!("expected the academic GA derivative element")
    };
    d.CL_alphadot = 0.0;
    d.Cm_alphadot = 0.0;
    let m = AircraftDynamicsModel::from_spec(spec).unwrap();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 0.0)).unwrap();
    let lm = linearize(&m, &env, &tr, &LinearizeOptions::default()).unwrap();
    let exact = -G0 * lm.x0[7].cos() * (G0 * M0 / R_STAR + LAYER_LAPSE[0]) / T0;
    let error = (lm.a[(5, 2)] / exact - 1.0).abs();
    println!(
        "sea-level d(w_dot)/d(pD): {:.12e}, analytic {exact:.12e}, relative error {error:.3e}",
        lm.a[(5, 2)]
    );
    // Leading relative error O(eps^(2/3)) ~ 4e-11 with a pressure-height
    // scale. Allow 2e-9 for atmosphere evaluation, force sums and trim residual.
    assert!(error < 2e-9);
}
