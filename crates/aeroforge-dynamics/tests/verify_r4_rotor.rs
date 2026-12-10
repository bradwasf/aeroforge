//! Round-4 re-check of the low-Reynolds `cl_max` resolution (O-R3-1) and of the VRS-flag
//! documentation. validation/reports/dynamics-verification.md §14.
//!
//! EXPECTATIONS (copied from §14.1, written before the first run):
//! * R4-Q2 academic quad hover with `cl_max` = `LOW_RE_CL_MAX_NACA0009`: the crate's operating
//!   point (ρ 1.225, Ω 600, θ0 0.25, axial, no edgewise speed) equals my closed form
//!   (`2λ² = (σa/2)(θ0/3 − λ/2)`, untwisted blade, uniform inflow) to 1e-12 relative in λ, C_T,
//!   c̄_l and α_75: λ = 0.080643, c̄_l = 0.7355, a·α_75 = 0.8121; the stall flag switches at
//!   my θ0* = 14.714° (relative 1e-9 in θ0).
//! * R4-Q3 (observation, asserted as a fact): with uniform inflow on the untwisted blade the
//!   own tip section c_l = a(θ0 − λ) = 0.965 exceeds 0.84, while the crate's stall flag, which
//!   looks at c̄_l and the 0.75 R section only, is false in hover.
//! * R4-Q5 a rotor without `cl_max` at Re_75 = 10⁶ (McCroskey Fig. 13: C_l,max ≈ 1.1–1.25,
//!   ≥ 26 % below the default 1.7) should carry `rotor_cl_max_default_low_re`. Expected FAIL
//!   (the threshold is 2·10⁵). Control: the same rotor at Re_75 = 1.6·10⁵ is flagged.
//! * R4-D1 docs §6: the VRS flag fires on the local descent at a hub caused by body rates at
//!   zero climb rate: academic quad at hover trim with p = 0.3 rad/s and zero translational
//!   velocity is flagged `rotor_validity`; with p = 0 it is not.
#![recursion_limit = "512"]
mod common;

use aeroforge_core::Vec3;
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::rotor::{LOW_RE_CL_MAX_NACA0009, Param, RotorElement, RotorSpec};
use aeroforge_dynamics::{AircraftDynamicsModel, Environment, ModelSpec, TrimSpec, flags, trim};
use common::*;

fn quad_spec() -> ModelSpec {
    serde_json::from_str(&data("academic_quad.json")).unwrap()
}

fn first_rotor(s: &ModelSpec) -> RotorSpec {
    s.elements
        .iter()
        .find_map(|e| match e {
            ElementSpec::Rotor(r) => Some((**r).clone()),
            _ => None,
        })
        .unwrap()
}

/// Own hover closed form for the untwisted blade: (λ, C_T).
fn own_hover(sigma: f64, a: f64, th0: f64) -> (f64, f64) {
    let (qa, qb, qc) = (2.0, sigma * a / 4.0, -sigma * a / 2.0 * th0 / 3.0);
    let lam = (-qb + (qb * qb - 4.0 * qa * qc).sqrt()) / (2.0 * qa);
    (lam, 2.0 * lam * lam)
}

#[test]
fn r4_q2_q3_quad_hover_with_low_re_cl_max() {
    let mut spec = first_rotor(&quad_spec());
    spec.cl_max = Some(LOW_RE_CL_MAX_NACA0009);
    assert_eq!(spec.twist, 0.0, "the academic quad blade is untwisted");
    let (r, c, nb, a, th0) = (
        spec.radius,
        spec.chord,
        spec.blades as f64,
        spec.lift_slope,
        0.25,
    );
    let sigma = nb * c / (std::f64::consts::PI * r);
    let el = RotorElement::new(&spec, &|_| Ok(0), &Vec3::zeros()).unwrap();
    let st = el.operating_point(1.225, 600.0, th0, 0.0, 0.0);
    let (lam, ct) = own_hover(sigma, a, th0);
    let cl_mean = 6.0 * ct / sigma;
    let a75 = th0 - lam / 0.75;
    let t_own = ct * 1.225 * std::f64::consts::PI * r * r * (600.0 * r).powi(2);
    let rel = |x: f64, y: f64| ((x - y) / y).abs();
    println!(
        "R4-Q2: crate T {:.10} N, c̄_l {:.10}, α_75 {:.10}; own T {t_own:.10}, c̄_l {cl_mean:.10}, \
         α_75 {a75:.10}, λ {lam:.10}, a·α_75 {:.6}",
        st.thrust,
        st.cl_mean,
        st.alpha_75,
        a * a75
    );
    assert!(rel(st.thrust, t_own) <= 1e-12);
    assert!(rel(st.cl_mean, cl_mean) <= 1e-12);
    assert!(rel(st.alpha_75, a75) <= 1e-12);
    assert!(!st.stall);
    // stall switch: own bisection of max(c̄_l, a·α_75) = 0.84 in θ0
    let load = |t: f64| {
        let (l, c) = own_hover(sigma, a, t);
        (6.0 * c / sigma).max(a * (t - l / 0.75))
    };
    let (mut lo, mut hi) = (0.05, 0.6);
    for _ in 0..200 {
        let mid = 0.5 * (lo + hi);
        if load(mid) > LOW_RE_CL_MAX_NACA0009 {
            hi = mid
        } else {
            lo = mid
        }
    }
    let th_star = 0.5 * (lo + hi);
    let stall = |t: f64| {
        let mut s = spec.clone();
        s.collective = Param::Value(t);
        RotorElement::new(&s, &|_| Ok(0), &Vec3::zeros())
            .unwrap()
            .operating_point(1.225, 600.0, t, 0.0, 0.0)
            .stall
    };
    println!(
        "R4-Q2: own switch θ0* = {th_star:.9} rad = {:.4}°, hover θ0 = {:.4}°, margin {:.3}°",
        th_star.to_degrees(),
        th0.to_degrees(),
        (th_star - th0).to_degrees()
    );
    assert!(!stall(th_star * (1.0 - 1e-9)) && stall(th_star * (1.0 + 1e-9)));
    // R4-Q3: tip section of the untwisted blade, uniform inflow
    let cl_tip = a * (th0 - lam);
    let r_over = lam / (th0 - LOW_RE_CL_MAX_NACA0009 / a);
    println!(
        "R4-Q3: own c_l(r) = a(θ0 − λ/r): tip {cl_tip:.4} > {LOW_RE_CL_MAX_NACA0009} outboard of \
         r/R = {r_over:.4}; crate hover stall flag {}",
        st.stall
    );
    assert!(cl_tip > LOW_RE_CL_MAX_NACA0009 && !st.stall);
}

/// Quad model whose four rotors have radius `r`, chord `c` and no `cl_max`; evaluated in hover
/// attitude at rest with all rotor speeds `om`. Returns (flags, crate Re_75).
fn scaled_quad_flags(r: f64, c: f64, om: f64) -> (u32, f64) {
    let mut s = quad_spec();
    for e in &mut s.elements {
        if let ElementSpec::Rotor(rs) = e {
            rs.radius = r;
            rs.chord = c;
            rs.cl_max = None;
        }
    }
    let q = AircraftDynamicsModel::from_spec(s.clone()).unwrap();
    let env = std_env();
    let mut u = q.default_controls();
    for i in 0..4 {
        u[q.control_index(&format!("omega_{}", i + 1)).unwrap()] = om;
    }
    let mut x = vec![0.0; q.n_states()];
    x[2] = -100.0;
    x[6] = 1.0;
    for (i, ctl) in q.controls().iter().enumerate() {
        if let Some(k) = ctl.state_index {
            x[k] = u[i];
        }
    }
    let ev = q.evaluate(&env, 0.0, &x, &u);
    let el = RotorElement::new(&first_rotor(&s), &|_| Ok(0), &Vec3::zeros()).unwrap();
    let atm = env.atmosphere(100.0);
    (ev.flags, el.reynolds_75(atm.density, om, atm.temperature))
}

#[test]
#[ignore = "defect R4-4 (low): rotor_cl_max_default_low_re uses Re_75 < 2e5 (lowest Re of McCroskey Fig. 13, a data-range edge); the default 1.7 is >= 26 % too high up to Re ~ 1e6-3e6 and is used there unflagged (validation/reports/dynamics-verification.md §14)"]
fn r4_q5_default_cl_max_unflagged_between_2e5_and_1e6() {
    // R = 0.6 m, c = 0.15 m (σ 0.159): Re_75 = 10⁶ at Ω ≈ 216 rad/s (tip speed ≈ 130 m/s)
    let env = std_env();
    let atm = env.atmosphere(100.0);
    let mu = 1.458e-6 * atm.temperature.powf(1.5) / (atm.temperature + 110.4);
    let om_for = |re: f64| re * mu / (atm.density * 0.75 * 0.6 * 0.15);
    let bit = flags::ROTOR_CL_MAX_DEFAULT_LOW_RE;
    let (f_lo, re_lo) = scaled_quad_flags(0.6, 0.15, om_for(1.6e5));
    let (f_hi, re_hi) = scaled_quad_flags(0.6, 0.15, om_for(1.0e6));
    println!(
        "R4-Q5: Re_75 {re_lo:.4e}: flagged {}; Re_75 {re_hi:.4e}: flagged {} (McCroskey Fig. 13 \
         at 10⁶: C_l,max ≈ 1.1–1.25 vs default 1.7)",
        f_lo & bit != 0,
        f_hi & bit != 0
    );
    assert!(f_lo & bit != 0, "control: the flag logic is reached");
    assert!(
        f_hi & bit != 0,
        "default cl_max 1.7 used unflagged at Re_75 = {re_hi:.3e}"
    );
}

#[test]
fn r4_d1_vrs_flag_from_body_rate_at_zero_climb() {
    let q = quad();
    let env = std_env();
    let th = trim(&q, &env, &TrimSpec::hover(100.0)).unwrap();
    let u = th.control_vector(&q);
    let mut x = th.state.clone();
    x[3..6].fill(0.0); // zero translational velocity
    let f0 = q.evaluate(&env, 0.0, &x, &u).flags & flags::ROTOR_VALIDITY;
    x[10] = 0.3; // roll rate: hubs at ±0.25 m see ∓0.075 m/s axial velocity
    let f1 = q.evaluate(&env, 0.0, &x, &u).flags & flags::ROTOR_VALIDITY;
    println!(
        "R4-D1: hover, zero velocity: rotor_validity {}; with p = 0.3 rad/s: {}",
        f0 != 0,
        f1 != 0
    );
    assert!(f0 == 0 && f1 != 0);
}
