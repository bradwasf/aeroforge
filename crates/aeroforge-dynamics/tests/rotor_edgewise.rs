//! Implementer regression tests for the resolution of re-check findings R1–R3
//! (validation/reports/dynamics-verification.md §11): edgewise (forward-flight) inflow,
//! blade-stall flag, and thrust continuity in collective.
//!
//! References:
//! * [JOHNSON2004] p. 3 (Glauert forward-flight momentum `v = v_h²/√(V_x² + (V_z + v)²)`),
//!   p. 14 (baseline curve `V_z + v = V_z(a V_z² − b + c V_x²)` inside
//!   `1.5V_x² + (2V_z + 3)² < 1`, c = 0.598 matched at V_x = 1, V_z = −1.5), Table 4
//!   (`V_xM = 0.95`).
//! * [MCCROSKEY1987] Fig. 13 (NACA 0012 C_l,max ≤ ≈ 1.7).
//! * The reference solver `verify_ref::bemt_ff` (implementer-written, different algorithm:
//!   quartic roots via closed-form critical points, largest/smallest-root branch rule,
//!   bisection on C_T, BET by quadrature).
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * E1 c re-derivation: forward-flight momentum at y = 1, x = −1.5 solved by bisection here;
//!   c = G/x − a x² + b must round to the printed 0.598 (|Δ| ≤ 5e-4).
//! * E2 inflow law: crate `inflow_ratio` = reference `johnson_g_ff` to 1e-12·(1 + |G|) on a
//!   grid x ∈ [−6, 3] × y ∈ [0, 3] (both are exact up to rounding; the comparison exercises the
//!   branch choice through the turning points of the momentum curve).
//! * E3 jumps of the law at the ellipse edge for y > 0 (a property of Johnson's printed model):
//!   max |ΔG| ≤ 0.07 (a scipy prototype written before this test measured 0.0625); continuous
//!   at y = 0. CORRECTION after the first run: the y = 0 bound was 1e-6 for a 1e-9 step, which
//!   ignores the square-root singularity of the windmill-brake root at x = −2 (G' unbounded);
//!   the bound is now 10h + √(2h), the one RC-R1 uses for the same check (test-design error,
//!   not a change of the model).
//! * E4 operating point vs reference over 3 rotors × 3 collectives × 97 λ_c ∈ [−0.5, 0.1] ×
//!   9 μ ∈ [1e-7, 0.4]: C_T to 1e-10 relative, except samples whose solve closed on a jump
//!   (`root_on_law_jump`, which must then be flagged); forward-flight momentum identity
//!   C_T = 2λ_i√(μ² + λ²) to 1e-12 on the momentum branches; every regime visited.
//! * E5 continuity in μ at μ = 0: |ΔC_T|/C_T ≤ 1e-6 between μ = 0 and μ = 1e-9 on a descent
//!   sweep crossing x = −1 and −2 (the law is C¹ in y at y = 0 away from the edges).
//! * E6 edgewise VRS flag: with −2 ≤ x < 0, flagged iff y < 0.95 (or a hover guard, stall,
//!   μ > mu_max applies); hover → forward flight at fixed collective raises the thrust
//!   (translational lift) for μ ≤ 0.1.
//! * E7 stall flag: `stall` ⇔ max(6C_T/(σ(1 + 1.5μ²)), a|α_75|) > cl_max, for the default
//!   1.7 and a custom value; invalid `cl_max` rejected; JSON field optional.
//! * E9 branch existence: for y ∈ (0, 0.8165) the right edge of the ellipse lies at or to the
//!   right of the upper turning point x(u_up) of the momentum curve x(u) = u − 1/√(y² + u²),
//!   and the left edge at or to the left of the lower turning point x(u_lo) (turning points
//!   found here by bisection on dx/du = 0, independently of the crate); margins reported.
//! * E8 R3: thrust continuous in collective across θe = 0 in descent at μ = 0 and μ = 0.05
//!   (relative jump ≤ 1e-3 for Δθ0 = 6e-6, as in RC-R10).
#![recursion_limit = "512"]
mod verify_ref;

use aeroforge_core::Vec3;
use aeroforge_dynamics::rotor::{
    DEFAULT_CL_MAX, InflowRegime, Param, RotationSense, RotorElement, RotorSpec, VRS_BASELINE_C,
    inflow_ratio, vrs_baseline_coefficients,
};
use std::f64::consts::PI;
use verify_ref::{bemt_ff, johnson_g_ff};

const RHO: f64 = 1.225;
const OM: f64 = 30.0;

#[allow(clippy::too_many_arguments)]
fn rotor(blades: u32, chord: f64, twist: f64, th0: f64, cl_max: Option<f64>) -> RotorElement {
    let s = RotorSpec {
        id: "r".into(),
        hub_struct: [0.0; 3],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius: 5.0,
        blades,
        chord,
        lift_slope: 5.73,
        cd0: 0.01,
        kappa: 1.15,
        twist,
        collective: Param::Value(th0),
        omega: Param::Value(OM),
        polar_inertia: 0.0,
        mu_max: 0.5,
        cl_max,
    };
    RotorElement::new(&s, &|_| unreachable!(), &Vec3::zeros()).unwrap()
}

#[test]
fn e1_forward_speed_coefficient_rederived() {
    // u − 1/√(1 + u²) = −1.5 has one root (y = 1 > y* = 0.62); bisection on [−1.5, −0.5]
    let h = |u: f64| u - 1.0 / (1.0 + u * u).sqrt() + 1.5;
    let (mut lo, mut hi) = (-1.5f64, -0.5f64);
    assert!(h(lo) < 0.0 && h(hi) > 0.0);
    for _ in 0..200 {
        let m = 0.5 * (lo + hi);
        if h(m) < 0.0 {
            lo = m;
        } else {
            hi = m;
        }
    }
    let g = 0.5 * (lo + hi);
    let (a, b) = vrs_baseline_coefficients();
    let x = -1.5;
    let c = g / x - a * x * x + b;
    println!("E1: G(−1.5, 1) = {g:.12}, matched c = {c:.6} (printed 0.598)");
    assert!((c - 0.598).abs() <= 5e-4);
    assert_eq!(VRS_BASELINE_C, 0.598);
}

#[test]
fn e2_inflow_law_matches_reference_on_grid() {
    let mut worst: f64 = 0.0;
    let mut n = 0;
    for i in 0..=900 {
        let x = -6.0 + i as f64 * 0.01;
        for j in 0..=300 {
            let y = j as f64 * 0.01;
            let (gc, gr) = (inflow_ratio(x, y), johnson_g_ff(x, y));
            let e = (gc - gr).abs() / (1.0 + gr.abs());
            worst = worst.max(e);
            assert!(e <= 1e-12, "x {x}, y {y}: crate {gc} vs reference {gr}");
            n += 1;
        }
    }
    println!("E2: {n} points, max |ΔG|/(1+|G|) = {worst:.2e} (tol 1e-12)");
}

#[test]
fn e3_jumps_of_the_law_at_the_ellipse_edge() {
    let mut worst: f64 = 0.0;
    let mut at = (0.0, 0.0);
    let d = 1e-9;
    for j in 1..=816 {
        let y = j as f64 * 1e-3;
        let h = 1.0 - 1.5 * y * y;
        if h <= 0.0 {
            continue;
        }
        for xe in [(-3.0 - h.sqrt()) / 2.0, (-3.0 + h.sqrt()) / 2.0] {
            let jump = (inflow_ratio(xe + d, y) - inflow_ratio(xe - d, y)).abs();
            if jump > worst {
                worst = jump;
                at = (xe, y);
            }
        }
    }
    println!(
        "E3: max |ΔG| at the ellipse edge = {worst:.4} at (x, y) = ({:.3}, {:.3}) (bound 0.07)",
        at.0, at.1
    );
    assert!(worst <= 0.07);
    for xe in [-1.0, -2.0] {
        let jump = (inflow_ratio(xe + d, 0.0) - inflow_ratio(xe - d, 0.0)).abs();
        assert!(
            jump <= 10.0 * d + (2.0 * d).sqrt(),
            "y = 0 jump {jump} at {xe}"
        );
    }
}

#[test]
fn e4_operating_point_matches_reference_in_edgewise_flight() {
    let mut worst: f64 = 0.0;
    let mut worst_mom: f64 = 0.0;
    let (mut n, mut on_jump) = (0, 0);
    let mut seen = [0usize; 4];
    for &(blades, chord, tw) in &[(2u32, 0.15, 0.0), (4, 0.3, -0.14), (6, 0.45, -0.3)] {
        for &th0 in &[0.08, 0.2, 0.35] {
            let r = rotor(blades, chord, tw, th0, None);
            let vt = OM * 5.0;
            for k in 0..=96 {
                let lc = 0.1 - k as f64 * 0.00625;
                for &mu in &[1e-7, 0.005, 0.01, 0.02, 0.05, 0.1, 0.15, 0.25, 0.4] {
                    let st = r.operating_point(RHO, OM, th0, lc * vt, mu * vt);
                    let (t_ref, vi_ref, _, _) = bemt_ff(
                        RHO,
                        OM,
                        th0,
                        tw,
                        5.0,
                        blades,
                        chord,
                        5.73,
                        0.01,
                        1.15,
                        lc * vt,
                        mu * vt,
                    );
                    if t_ref == 0.0 {
                        assert!(st.thrust == 0.0 && st.invalid, "λc {lc} μ {mu}");
                        continue;
                    }
                    n += 1;
                    if st.root_on_law_jump {
                        on_jump += 1;
                        assert!(st.invalid, "jump root must be flagged");
                        continue;
                    }
                    let e = (st.thrust - t_ref).abs() / t_ref;
                    worst = worst.max(e);
                    assert!(
                        e <= 1e-10,
                        "Nb {blades} θ0 {th0} λc {lc} μ {mu}: T {} vs {t_ref} ({:?})",
                        st.thrust,
                        st.regime
                    );
                    assert!((st.v_induced - vi_ref).abs() <= 1e-9 * (vi_ref.abs() + 1.0));
                    let li = st.lambda - lc;
                    match st.regime {
                        InflowRegime::NormalWorking
                        | InflowRegime::VortexRingMomentum
                        | InflowRegime::WindmillBrake => {
                            let e = (st.ct - 2.0 * li * (mu * mu + st.lambda * st.lambda).sqrt())
                                .abs()
                                / st.ct;
                            worst_mom = worst_mom.max(e);
                            assert!(e <= 1e-12, "momentum residual {e}");
                        }
                        _ => {}
                    }
                    seen[match st.regime {
                        InflowRegime::NormalWorking => 0,
                        InflowRegime::VortexRingMomentum => 1,
                        InflowRegime::TurbulentWakeEmpirical => 2,
                        InflowRegime::WindmillBrake => 3,
                        InflowRegime::NoThrust => unreachable!(),
                    }] += 1;
                }
            }
        }
    }
    println!(
        "E4: {n} samples ({on_jump} closed on a jump of the law, flagged); regimes {seen:?}; \
         max rel ΔT vs reference {worst:.2e} (tol 1e-10); max momentum residual {worst_mom:.2e}"
    );
    assert!(seen.iter().all(|&c| c > 0));
}

#[test]
fn e5_continuous_in_mu_at_zero() {
    let r = rotor(4, 0.3, -0.14, 0.2, None);
    let vt = OM * 5.0;
    let mut worst: f64 = 0.0;
    for k in 1..=400 {
        let lc = -0.0015 * k as f64;
        let a = r.operating_point(RHO, OM, 0.2, lc * vt, 0.0);
        let b = r.operating_point(RHO, OM, 0.2, lc * vt, 1e-9 * vt);
        let e = (a.ct - b.ct).abs() / a.ct;
        worst = worst.max(e);
        assert!(e <= 1e-6, "λc {lc}: {} vs {}", a.ct, b.ct);
    }
    println!("E5: max |ΔC_T|/C_T between μ = 0 and 1e-9 = {worst:.2e} (tol 1e-6)");
}

#[test]
fn e6_edgewise_vrs_flag_and_translational_lift() {
    let r = rotor(4, 0.3, -0.14, 0.2, Some(10.0)); // stall flag out of the way
    let vt = OM * 5.0;
    let mut checked = [0usize; 2];
    for i in 0..=60 {
        for j in 0..=40 {
            let vc = -0.5 * i as f64; // 0 … −30 m/s
            let ve = 1.0 * j as f64; // 0 … 40 m/s (μ ≤ 0.27 < mu_max 0.5)
            let st = r.operating_point(RHO, OM, 0.2, vc, ve);
            if st.thrust == 0.0 || vc == 0.0 {
                continue;
            }
            let (x, y) = (st.descent_ratio, st.edgewise_ratio);
            let guard = (vc >= -2.0 * st.v_hover) && ve < 0.95 * st.v_hover;
            let expect = (x >= -2.0 && y < 0.95) || guard || st.root_on_law_jump;
            assert_eq!(st.invalid, expect, "V_c {vc} V_x {ve}: x {x:.3} y {y:.3}");
            checked[usize::from(st.invalid)] += 1;
        }
    }
    println!("E6: [unflagged, flagged] = {checked:?}");
    assert!(checked[0] > 0 && checked[1] > 0);
    // translational lift: thrust rises from hover with edgewise speed (μ ≤ 0.1)
    let mut prev = r.operating_point(RHO, OM, 0.2, 0.0, 0.0).thrust;
    let t0 = prev;
    for j in 1..=30 {
        let t = r.operating_point(RHO, OM, 0.2, 0.0, 0.5 * j as f64).thrust;
        assert!(t > prev, "thrust must rise with V_x near hover");
        prev = t;
    }
    println!(
        "E6: hover T = {t0:.1} N, at V_x = 15 m/s (μ = {:.3}) T = {prev:.1} N",
        15.0 / vt
    );
}

#[test]
fn e7_stall_flag() {
    for cl_max in [None, Some(1.2)] {
        let r = rotor(4, 0.3, -0.14, 0.2, cl_max);
        let lim = cl_max.unwrap_or(DEFAULT_CL_MAX);
        assert_eq!(r.cl_max(), lim);
        let mut seen = [0usize; 2];
        for i in 0..=120 {
            for &ve in &[0.0, 10.0, 30.0] {
                let vc = 20.0 - 0.5 * i as f64;
                let st = r.operating_point(RHO, OM, 0.2, vc, ve);
                if st.thrust == 0.0 {
                    continue;
                }
                let mu = ve / (OM * 5.0);
                let cl = 6.0 * st.ct / (r.solidity() * (1.0 + 1.5 * mu * mu));
                let a75 = 5.73 * (0.2 + 0.75 * -0.14 - st.lambda / 0.75).abs();
                assert!((st.cl_mean - cl).abs() <= 1e-12 * cl);
                assert_eq!(st.stall, cl.max(a75) > lim, "V_c {vc} V_x {ve}");
                if st.stall {
                    assert!(st.invalid);
                }
                seen[usize::from(st.stall)] += 1;
            }
        }
        println!("E7: cl_max {lim}: [attached, stall-flagged] = {seen:?}");
        assert!(seen[0] > 0 && seen[1] > 0);
    }
    let bad = RotorSpec {
        cl_max: Some(0.0),
        ..serde_json::from_value(serde_json::json!({
            "id": "r", "hub_struct": [0, 0, 0], "axis_struct": [0, 0, 1],
            "rotation": "right_handed", "radius": 1.0, "blades": 2, "chord": 0.1,
            "lift_slope": 5.7, "collective": 0.1, "omega": 100.0
        }))
        .unwrap()
    };
    assert!(bad.cl_max == Some(0.0));
    assert!(RotorElement::new(&bad, &|_| unreachable!(), &Vec3::zeros()).is_err());
    let ok = RotorSpec {
        cl_max: None,
        ..bad.clone()
    };
    assert!(RotorElement::new(&ok, &|_| unreachable!(), &Vec3::zeros()).is_ok());
    let with: RotorSpec = serde_json::from_value(serde_json::json!({
        "id": "r", "hub_struct": [0, 0, 0], "axis_struct": [0, 0, 1],
        "rotation": "right_handed", "radius": 1.0, "blades": 2, "chord": 0.1,
        "lift_slope": 5.7, "collective": 0.1, "omega": 100.0, "cl_max": 1.4
    }))
    .unwrap();
    assert_eq!(with.cl_max, Some(1.4));
}

#[test]
fn e8_thrust_continuous_in_collective_across_zero_pitch() {
    let r = rotor(4, 0.3, 0.0, 0.0, None);
    let vt = OM * 5.0;
    for &mu in &[0.0, 0.05] {
        for &lc in &[-0.01, -0.04, -0.1] {
            let p = r.operating_point(RHO, OM, 3e-6, lc * vt, mu * vt);
            let m = r.operating_point(RHO, OM, -3e-6, lc * vt, mu * vt);
            let jump = (p.thrust - m.thrust).abs() / p.thrust;
            println!(
                "E8: μ {mu}, λc {lc}: T(+) {:.2} N, T(−) {:.2} N, rel jump {jump:.2e}",
                p.thrust, m.thrust
            );
            assert!(p.thrust > 0.0 && jump <= 1e-3);
        }
    }
    let _ = PI;
}

#[test]
fn e9_momentum_branches_exist_at_the_ellipse_edges() {
    let x_of = |u: f64, y: f64| u - 1.0 / (y * y + u * u).sqrt();
    let dx = |u: f64, y: f64| 1.0 + u / (y * y + u * u).powf(1.5);
    let bis = |mut lo: f64, mut hi: f64, y: f64| {
        // root of dx/du on [lo, hi] (sign change)
        let slo = dx(lo, y) < 0.0;
        for _ in 0..200 {
            let m = 0.5 * (lo + hi);
            if (dx(m, y) < 0.0) == slo {
                lo = m;
            } else {
                hi = m;
            }
        }
        0.5 * (lo + hi)
    };
    let (mut min_r, mut min_l) = (f64::INFINITY, f64::INFINITY);
    for j in 1..=8164 {
        let y = j as f64 * 1e-4;
        let h = 1.0 - 1.5 * y * y;
        if h <= 0.0 {
            continue;
        }
        let (xl, xr) = ((-3.0 - h.sqrt()) / 2.0, (-3.0 + h.sqrt()) / 2.0);
        let um = -y / 2f64.sqrt(); // dx/du is smallest here
        if dx(um, y) >= 0.0 {
            continue; // monotone: one root everywhere
        }
        let u_up = bis(um, 0.0, y);
        let u_lo = bis(-2.0, um, y);
        let (z_up, z_lo) = (x_of(u_up, y), x_of(u_lo, y));
        min_r = min_r.min(xr - z_up);
        min_l = min_l.min(z_lo - xl);
        assert!(
            xr >= z_up && xl <= z_lo,
            "y {y}: edges ({xl}, {xr}), turning ({z_lo}, {z_up})"
        );
    }
    println!("E9: min margin right edge − x(u_up) = {min_r:.4}, x(u_lo) − left edge = {min_l:.4}");
}
