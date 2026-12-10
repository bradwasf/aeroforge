//! Re-check (second independent verifier) of the D1 fix: rotor axial inflow in all regimes.
//!
//! Reference: the re-check verifier's own descent solver `verify_ref::descent_ct_lambda`
//! (bisection on C_T, Johnson's printed expressions; see `verify_ref/mod.rs`), which replaced
//! the implementer's extension of the reference. Source read by the re-check verifier:
//! [JOHNSON2004] p. 2 (momentum branches, flow states) and p. 14 ("simpler baseline model").
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * RC-R1 Johnson coefficients: the printed exact expressions a = √5/6, b = (4√5 − 3)/6 must
//!   equal the momentum-matching solution (own derivation: G_cubic(−1) = G_normal(−1),
//!   G_cubic(−2) = G_windmill(−2)) to 1e-15, and round to the printed 0.373 / 0.991
//!   (|Δ| ≤ 5e-4, half a unit of the printed digit). The crate's `axial_inflow_ratio` must equal
//!   the verifier's `johnson_g` to 1e-14·(1 + |G|) on x ∈ [−6, 3].
//! * RC-R2 crate `operating_point` vs own reference over 3 × 4 × 3 rotors × 241 values of λ_c
//!   ∈ [+0.1, −0.5] (all regimes): C_T to 1e-10 relative; λ to 1e-10·(|λ| + λ_h) (λ is
//!   ill-conditioned in C_T only next to x = −2, by 1/√(x²/4 − 1)); regime label consistent
//!   with the reference x (boundary band 1e-9). All four regimes must be visited.
//! * RC-R3 momentum branches: C_T = 2λ_iλ (normal) and C_T = −2λ_iλ (windmill brake) to 1e-12
//!   relative; in windmill brake V_c + v_i < 0 and V_c + 2v_i ≤ 0 (flow up at disk and far
//!   wake); flags: windmill brake (x ≤ −2) unflagged at μ = 0, −2 ≤ x < 0 flagged.
//! * RC-R4 continuity at x = −1 and x = −2 (operating points constructed to sit exactly on the
//!   boundary): relative change of C_T ≤ 1e-6 for a relative change of λ_c of ±1e-8
//!   (C_T is Lipschitz in λ_c; a branch mismatch gives an O(1) jump).
//! * RC-R5 uniqueness / monotonicity: f(C_T) = C_T − (σa/2)(θe − λ(C_T)/2) strictly increasing
//!   on a 4000-point log grid for 300 random (σa, θe, λ_c) — hence exactly one sign change —
//!   and the crate's C_T lies in the bracketing grid cell.
//! * RC-R6 robustness at extreme and boundary-hugging inputs: finite, C_T > 0, BET residual
//!   ≤ 1e-12 × the magnitude of the terms summed, (σa/2)(|θe| + |λ|/2); agrees with the
//!   reference to 1e-9. CORRECTION after the first run: the residual was first scaled by C_T,
//!   which is itself the difference θe − λ/2 and cancels at θ0 = 1e-8 (θe/C_T·σa/2 ≈ 1e3);
//!   C_T agreed with the reference to 1e-16 there. The bound 1e-12 is unchanged; only the
//!   scale was wrong (same rule as T-RHS). The thrust comparison with the reference is scaled
//!   the same way: in climb at θ0 = 1e-8 rad, T = 2e-10 N is 8e6 times smaller than the terms
//!   it is the difference of, and both codes (and an exact momentum evaluation) differ there
//!   by 3e-10 relative to T.
//! * RC-R7 thrust non-increasing in V_c at fixed collective (descent sweep).
//! * RC-R8 (blade stall; DEFECT R1 if it fails): at V_c = −6 v_h,hover with the implementer's
//!   test rotor the thrust must reproduce the claimed 49.8 kN to 0.1 % (printed digits); the
//!   sample must then be flagged `rotor_validity` unless the mean blade lift coefficient
//!   6C_T/σ is ≤ 1.7, the highest NACA 0012 c_l,max in [MCCROSKEY1987] Fig. 13 (Re 2e5–2e7,
//!   M < 0.25). A linear-lift BET above every measured c_l,max is outside its domain.
//! * RC-R10 (zero thrust at θe ≤ 0 in descent; DEFECT R3 if it fails, pre-existing): for
//!   θe ≤ 0 < θe − λ_c/2 the BET + inflow law has a unique positive-thrust solution (the
//!   uniqueness argument of module doc §6 needs only θe − λ_c/2 > 0). The thrust must be
//!   continuous in collective across θe = 0: relative jump ≤ 1e-3 for Δθe = 2e-6.
//! * RC-R9 (edgewise inflow; DEFECT R2 if it fails, pre-existing): at μ = 0.05 (unflagged by
//!   the default mu_max = 0.1) the axial-only thrust must be within 10 % of BET + Glauert
//!   forward-flight momentum ([JOHNSON2004] p. 2: v = v_h²/√(V_x² + (V_z + v)²)), or flagged.
//!   10 % is the hover induced-loss uncertainty Johnson quotes (κ = 1.10–1.15, p. 3).
#![recursion_limit = "512"]
mod verify_ref;

use aeroforge_core::Vec3;
use aeroforge_dynamics::element::{ElementOutput, EvalContext, ForceElement};
use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::flags;
use aeroforge_dynamics::rotor::{
    InflowRegime, Param, RotationSense, RotorElement, RotorSpec, axial_inflow_ratio,
    vrs_baseline_coefficients,
};
use std::f64::consts::PI;
use verify_ref::*;

fn rotor(
    radius: f64,
    blades: u32,
    chord: f64,
    a: f64,
    twist: f64,
    th0: f64,
    om: f64,
) -> RotorElement {
    let s = RotorSpec {
        id: "r".into(),
        hub_struct: [0.0; 3],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius,
        blades,
        chord,
        lift_slope: a,
        cd0: 0.0,
        kappa: 1.0,
        twist,
        collective: Param::Value(th0),
        omega: Param::Value(om),
        polar_inertia: 0.0,
        mu_max: 0.1,
        cl_max: None,
    };
    RotorElement::new(&s, &|_| unreachable!(), &Vec3::zeros()).unwrap()
}

/// The implementer's D1 test rotor (verification_fixes.rs), used for the 49.8 kN claim.
const RHO: f64 = 1.225;
const OM: f64 = 30.0;
const TH0: f64 = 0.2;
fn test_rotor() -> RotorElement {
    rotor(5.0, 4, 0.3, 5.73, -0.14, TH0, OM)
}

#[test]
fn rc_r1_johnson_coefficients_and_crate_inflow_law() {
    // own derivation: G_c(x) = a x³ − b x. G_c(−1) = b − a = g1, G_c(−2) = 2b − 8a = g2
    // ⇒ a = (2 g1 − g2)/6, b = g1 + a.
    let g1 = -0.5 + 1.25f64.sqrt(); // normal root at x = −1: −1/2 + √(1/4 + 1)
    let g2 = -1.0; // windmill root at x = −2: −1 − √(1 − 1)
    let a_m = (2.0 * g1 - g2) / 6.0;
    let b_m = g1 + a_m;
    let r5 = 5f64.sqrt();
    let (a_j, b_j) = (r5 / 6.0, (4.0 * r5 - 3.0) / 6.0);
    println!("RC-R1: matched a = {a_m:.16}, b = {b_m:.16}; Johnson a = {a_j:.16}, b = {b_j:.16}");
    assert!((a_m - a_j).abs() <= 1e-15 && (b_m - b_j).abs() <= 1e-15);
    assert!((a_j - 0.373).abs() <= 5e-4 && (b_j - 0.991).abs() <= 5e-4);
    let (ac, bc) = vrs_baseline_coefficients();
    assert!((ac - a_j).abs() <= 1e-15 && (bc - b_j).abs() <= 1e-15);
    let mut worst: f64 = 0.0;
    for k in 0..=9000 {
        let x = -6.0 + k as f64 * 1e-3;
        let (gc, gv) = (axial_inflow_ratio(x), johnson_g(x));
        let e = (gc - gv).abs() / (1.0 + gv.abs());
        worst = worst.max(e);
        assert!(e <= 1e-14, "x = {x}: crate {gc} vs Johnson {gv}");
    }
    // continuity of the law itself at the two joints (|ΔG| ≤ 10·Δx; G' ≤ 3.5 on the cubic)
    for xb in [-1.0, -2.0] {
        let h = 1e-9;
        let d = (johnson_g(xb - h) - johnson_g(xb + h)).abs();
        // at x = −2 the windmill branch has a √ singularity: |ΔG| ≤ √(2h) + 10h
        assert!(d <= 10.0 * h + (2.0 * h).sqrt(), "jump {d} at {xb}");
    }
    println!("RC-R1: max |G_crate − G_Johnson|/(1+|G|) on [−6, 3] = {worst:.2e} (tol 1e-14)");
}

fn regime_of_x(x: f64, lc: f64) -> Option<InflowRegime> {
    let tol = 1e-9;
    if lc >= 0.0 {
        Some(InflowRegime::NormalWorking)
    } else if x >= -1.0 + tol {
        Some(InflowRegime::VortexRingMomentum)
    } else if x <= -1.0 - tol && x >= -2.0 + tol {
        Some(InflowRegime::TurbulentWakeEmpirical)
    } else if x <= -2.0 - tol {
        Some(InflowRegime::WindmillBrake)
    } else {
        None // within the boundary band: either label is acceptable
    }
}

#[test]
fn rc_r2_r3_operating_point_matches_own_reference_in_all_regimes() {
    let mut worst_ct: f64 = 0.0;
    let mut worst_l: f64 = 0.0;
    let mut worst_mom: f64 = 0.0;
    let mut seen = [0usize; 4];
    let mut n = 0;
    for &(blades, chord) in &[(2u32, 0.15), (4, 0.3), (6, 0.45)] {
        for &th0 in &[0.05, 0.12, 0.2, 0.3] {
            for &tw in &[0.0, -0.14, -0.3] {
                let r = rotor(5.0, blades, chord, 5.73, tw, th0, OM);
                let te = th0 / 3.0 + tw / 4.0;
                if te <= 0.0 {
                    continue;
                }
                let sa = r.solidity() * 5.73;
                let vt = OM * 5.0;
                for k in 0..=240 {
                    let lc = 0.1 - k as f64 * 0.0025;
                    let st = r.operating_point(RHO, OM, th0, lc * vt, 0.0);
                    if te - lc / 2.0 <= 0.0 {
                        // documented: BET thrust ≤ 0 even without induced flow → 0, flagged
                        assert!(st.thrust == 0.0 && st.invalid);
                        continue;
                    }
                    let (t_ref, vi_ref, _, _) = bemt(
                        RHO,
                        OM,
                        th0,
                        tw,
                        5.0,
                        blades,
                        chord,
                        5.73,
                        0.0,
                        1.0,
                        lc * vt,
                    );
                    let ct_ref = t_ref / (RHO * PI * 25.0 * vt * vt);
                    let lam_ref = lc + vi_ref / vt;
                    let lh = (ct_ref / 2.0).sqrt();
                    let x = lc / lh;
                    let e_ct = (st.ct - ct_ref).abs() / ct_ref;
                    let e_l = (st.lambda - lam_ref).abs() / (lam_ref.abs() + lh);
                    worst_ct = worst_ct.max(e_ct);
                    worst_l = worst_l.max(e_l);
                    assert!(
                        e_ct <= 1e-10,
                        "Nb {blades} θ0 {th0} tw {tw} λc {lc}: C_T {} vs {ct_ref}",
                        st.ct
                    );
                    assert!(e_l <= 1e-10, "λc {lc}: λ {} vs {lam_ref}", st.lambda);
                    if let Some(rg) = regime_of_x(x, lc) {
                        assert_eq!(st.regime, rg, "λc {lc}, x {x}");
                    }
                    let li = st.lambda - lc;
                    match st.regime {
                        InflowRegime::NormalWorking => {
                            seen[0] += 1;
                            let e = (st.ct - 2.0 * li * st.lambda).abs() / st.ct;
                            worst_mom = worst_mom.max(e);
                            assert!(e <= 1e-12);
                            assert!(!st.invalid);
                        }
                        InflowRegime::VortexRingMomentum => {
                            seen[1] += 1;
                            let e = (st.ct - 2.0 * li * st.lambda).abs() / st.ct;
                            worst_mom = worst_mom.max(e);
                            assert!(e <= 1e-12);
                            assert!(st.invalid, "VRS must be flagged");
                        }
                        InflowRegime::TurbulentWakeEmpirical => {
                            seen[2] += 1;
                            assert!(st.invalid, "turbulent wake must be flagged");
                        }
                        InflowRegime::WindmillBrake => {
                            seen[3] += 1;
                            let e = (st.ct + 2.0 * li * st.lambda).abs() / st.ct;
                            worst_mom = worst_mom.max(e);
                            assert!(e <= 1e-12, "windmill momentum {e}");
                            assert!(st.lambda < 0.0 && lc + 2.0 * li <= 1e-15, "flow must be up");
                            // flagged only if a hover-based guard applies (x_hover ≥ −2)
                            // IMPLEMENTER CHANGE (R1 resolution, dynamics-verification.md §11):
                            // … or the blade loading is above c_l,max = 1.7 (the stall flag
                            // this file's RC-R8 requires), evaluated here from the reference
                            // solution: mean c_l = 6C_T/σ or the 0.75 R section a·|α_75|,
                            // α_75 = θ0 + 0.75θ_tw − λ/0.75. A band of 1e-9 around 1.7 is left
                            // undecided (the two solutions agree to 1e-10).
                            let xh = lc * vt / st.v_hover;
                            let cl_ref = 6.0 * ct_ref / r.solidity();
                            let a75_ref = 5.73 * (th0 + 0.75 * tw - lam_ref / 0.75).abs();
                            let stall_ref = cl_ref.max(a75_ref);
                            if (stall_ref - 1.7).abs() > 1e-9 {
                                assert_eq!(
                                    st.invalid,
                                    xh >= -2.0 || stall_ref > 1.7,
                                    "WB flag, x_hover {xh}, c_l {stall_ref}"
                                );
                            }
                        }
                        InflowRegime::NoThrust => panic!("unexpected NoThrust at λc {lc}"),
                    }
                    let _ = sa;
                    n += 1;
                }
            }
        }
    }
    println!(
        "RC-R2/R3: {n} operating points; regimes [normal, VRS-momentum, turbulent-wake, windmill] = {seen:?}; \
         max rel ΔC_T = {worst_ct:.2e}, max Δλ/(|λ|+λ_h) = {worst_l:.2e} (tol 1e-10); \
         max momentum residual {worst_mom:.2e} (tol 1e-12)"
    );
    assert!(
        seen.iter().all(|&c| c > 0),
        "all regimes must be visited: {seen:?}"
    );
}

#[test]
fn rc_r4_continuity_at_branch_boundaries() {
    // Build θe so that the solution sits exactly at x = xb: choose λ_h, then λ_c = xb·λ_h,
    // C_T = 2λ_h², λ = λ_h G(xb) and θe = 2C_T/(σa) + λ/2 (the BET solved for θe).
    let r = test_rotor();
    let sa = r.solidity() * 5.73;
    let vt = OM * 5.0;
    let tw = -0.14;
    // at x = −2, θe = 4λ_h²/(σa) − λ_h/2 > 0 needs λ_h > σa/8 ≈ 0.055 (θe ≤ 0: defect R3)
    for (xb, lhs) in [(-1.0, [0.02, 0.04, 0.07]), (-2.0, [0.06, 0.08, 0.1])] {
        for lh in lhs {
            let lc = xb * lh;
            let ct = 2.0 * lh * lh;
            let lam = lh * johnson_g(xb);
            let te = 2.0 * ct / sa + lam / 2.0;
            let th0 = 3.0 * (te - tw / 4.0);
            let c0 = r.operating_point(RHO, OM, th0, lc * vt, 0.0).ct;
            assert!((c0 - ct).abs() <= 1e-9 * ct, "at boundary: {c0} vs {ct}");
            for s in [1.0 + 1e-8, 1.0 - 1e-8] {
                let c1 = r.operating_point(RHO, OM, th0, s * lc * vt, 0.0).ct;
                let rel = (c1 - c0).abs() / c0;
                println!("RC-R4: x = {xb}, λ_h = {lh}, λ_c×{s}: ΔC_T/C_T = {rel:.2e}");
                assert!(rel <= 1e-6, "jump at x = {xb}: {rel}");
            }
        }
    }
}

#[test]
fn rc_r5_unique_solution_and_crate_root_in_bracket() {
    let mut rng = Rng(0xEC0_0D1);
    let r = test_rotor();
    for case in 0..300 {
        let sa = rng.u(0.05, 1.0);
        let te = rng.u(0.005, 0.15);
        let lc = -rng.u(1e-4, 0.8);
        let f = |ct: f64| {
            let lh = (ct / 2.0).sqrt();
            ct - sa / 2.0 * (te - lh * johnson_g(lc / lh) / 2.0)
        };
        // upper bound: f(C_T) ≥ C_T − (σa/2)(θe − λ_c/2) since λ ≥ λ_c, so C_T* ≤ (σa/2)(θe − λ_c/2)
        let cmax = sa / 2.0 * (te - lc / 2.0) * 1.01;
        let npts = 4000;
        let mut prev = f64::NEG_INFINITY;
        let mut changes = 0;
        let mut bracket = (0.0, 0.0);
        let mut c_prev = 0.0;
        for i in 0..npts {
            let c = cmax * 10f64.powf(-12.0 * (1.0 - i as f64 / (npts - 1) as f64));
            let v = f(c);
            assert!(v > prev, "case {case}: f not increasing at C_T = {c}");
            if prev < 0.0 && v >= 0.0 && prev.is_finite() {
                changes += 1;
                bracket = (c_prev, c);
            }
            prev = v;
            c_prev = c;
        }
        assert!(
            f(cmax * 1e-12) < 0.0 && f(cmax) > 0.0 && changes == 1,
            "case {case}"
        );
        // evaluate the crate at the same (σa, θe, λ_c) by choosing the chord and collective
        let sigma = sa / 5.73;
        let chord = sigma * PI * 5.0 / 4.0;
        let rr = rotor(5.0, 4, chord, 5.73, 0.0, 3.0 * te, OM);
        let st = rr.operating_point(RHO, OM, 3.0 * te, lc * OM * 5.0, 0.0);
        assert!(
            st.ct >= bracket.0 * (1.0 - 1e-12) && st.ct <= bracket.1 * (1.0 + 1e-12),
            "case {case}: crate C_T {} outside bracket {bracket:?}",
            st.ct
        );
        let _ = &r;
    }
    println!(
        "RC-R5: 300 random cases: f strictly increasing on the grid, one sign change, crate root bracketed"
    );
}

#[test]
fn rc_r6_robustness_extreme_and_boundary_inputs() {
    let vt = OM * 5.0;
    let mut cases: Vec<(f64, f64, f64)> = Vec::new(); // (chord, θ0, λ_c)
    for &chord in &[1e-5, 0.3, 3.0] {
        for &th0 in &[1e-8, 0.2, 0.6] {
            for &lc in &[-1e-12, -1e-6, -0.01, -0.3, -3.0, -1e3, 1e-12, 5.0] {
                cases.push((chord, th0, lc));
            }
        }
    }
    // boundary-hugging: λ_c one ulp either side of the analytic x = −1, −2 points
    let r0 = test_rotor();
    let sa0 = r0.solidity() * 5.73;
    for xb in [-1.0f64, -2.0] {
        let lh = 0.08f64;
        let lam = lh * johnson_g(xb);
        let te = 2.0 * 2.0 * lh * lh / sa0 + lam / 2.0;
        for s in [1.0 - f64::EPSILON, 1.0, 1.0 + f64::EPSILON] {
            cases.push((0.3, 3.0 * te, xb * lh * s));
        }
    }
    let mut worst: f64 = 0.0;
    for (chord, th0, lc) in cases {
        let r = rotor(5.0, 4, chord, 5.73, 0.0, th0, OM);
        let st = r.operating_point(RHO, OM, th0, lc * vt, 0.0);
        assert!(st.thrust.is_finite() && st.lambda.is_finite() && st.power.is_finite());
        let te = th0 / 3.0;
        if te - lc / 2.0 <= 0.0 {
            assert_eq!(st.thrust, 0.0);
            continue;
        }
        let sa = r.solidity() * 5.73;
        let bet = sa / 2.0 * (te - st.lambda / 2.0);
        assert!(st.ct > 0.0, "chord {chord} θ0 {th0} λc {lc}");
        let e = (bet - st.ct).abs() / (sa / 2.0 * (te.abs() + st.lambda.abs() / 2.0));
        assert!(
            e <= 1e-12,
            "BET residual {e} at chord {chord} θ0 {th0} λc {lc}"
        );
        let (t_ref, _, _, _) = bemt(RHO, OM, th0, 0.0, 5.0, 4, chord, 5.73, 0.0, 1.0, lc * vt);
        // same scale as the BET residual: T is the difference θe − λ/2 (× σa/2 ρA(ΩR)²)
        let tscale = sa / 2.0 * (te.abs() + st.lambda.abs() / 2.0) * RHO * PI * 25.0 * vt * vt;
        let er = (st.thrust - t_ref).abs() / tscale;
        worst = worst.max(er);
        assert!(
            er <= 1e-9,
            "vs reference {er} at chord {chord} θ0 {th0} λc {lc}"
        );
    }
    println!(
        "RC-R6: extreme/boundary inputs finite, BET satisfied, max rel ΔT vs reference {worst:.2e} (tol 1e-9)"
    );
}

#[test]
fn rc_r7_thrust_monotone_in_descent_rate() {
    let r = test_rotor();
    let mut prev = f64::INFINITY;
    for k in 0..=3000 {
        let vc = -60.0 + k as f64 * 0.02; // −60 … 0 m/s (≈ −10.7 v_h,hover … hover)
        let t = r.operating_point(RHO, OM, TH0, vc, 0.0).thrust;
        assert!(
            t <= prev * (1.0 + 1e-12),
            "thrust rises with V_c at {vc}: {t} > {prev}"
        );
        prev = t;
    }
}

fn const_env() -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: RHO,
            speed_of_sound: 340.0,
            temperature: 288.15,
            pressure: 101_325.0,
        },
        gravity: GravityModel::Constant { g: 9.80665 },
        wind: None,
    }
}

/// Flags of the rotor element evaluated in a pure axial flow `v_c` (body z up = thrust axis).
fn flags_at(r: &RotorElement, v_c: f64, v_edge: f64) -> u32 {
    use aeroforge_dynamics::Environment;
    let env = const_env();
    let atm = env.atmosphere(0.0);
    // thrust axis struct +z = body −z; V_c = v_hub·u_b
    let u_b = r.axis_body();
    let e = if u_b.x.abs() < 0.9 {
        Vec3::x()
    } else {
        Vec3::y()
    };
    let edge = (e - u_b * e.dot(&u_b)).normalize();
    let v = u_b * v_c + edge * v_edge;
    let controls: [f64; 0] = [];
    let ctx = EvalContext {
        t: 0.0,
        altitude: 0.0,
        atmosphere: atm,
        gravity_b: Vec3::new(0.0, 0.0, 9.80665),
        v_rel_b: v,
        omega_b: Vec3::zeros(),
        airspeed: v.norm(),
        alpha: 0.0,
        beta: 0.0,
        mach: v.norm() / 340.0,
        qbar: 0.5 * RHO * v.norm_squared(),
        controls: &controls,
    };
    let mut out = ElementOutput::default();
    r.evaluate(&ctx, &mut out);
    out.flags
}

#[test]
fn rc_r8_blade_stall_region_is_flagged() {
    let r = test_rotor();
    let vh = r.operating_point(RHO, OM, TH0, 0.0, 0.0).v_induced;
    let st = r.operating_point(RHO, OM, TH0, -6.0 * vh, 0.0);
    let cl_mean = 6.0 * st.ct / r.solidity();
    println!(
        "RC-R8: V_c = −6 v_h,hover = {:.3} m/s: T = {:.1} N, x = {:.3}, regime {:?}, C_T/σ = {:.4}, \
         6C_T/σ = {cl_mean:.3}, α_75 = {:.2}°, invalid = {}",
        -6.0 * vh,
        st.thrust,
        st.descent_ratio,
        st.regime,
        st.ct / r.solidity(),
        st.alpha_75.to_degrees(),
        st.invalid
    );
    assert!(
        (st.thrust - 49_800.0).abs() <= 0.001 * 49_800.0,
        "claim 49.8 kN"
    );
    let fl = flags_at(&r, -6.0 * vh, 0.0);
    assert!(
        cl_mean <= 1.7 || fl & flags::ROTOR_VALIDITY != 0,
        "mean blade c_l {cl_mean:.2} > 1.7 (above every NACA 0012 c_l,max in McCroskey 1987 Fig. 13) \
         but the sample is not flagged"
    );
}

/// Informative: the windmill-brake branch can be entered with a mean blade c_l far below
/// c_l,max (low collective), so stall is not a reason to flag the whole branch.
#[test]
fn rc_r8b_windmill_brake_at_low_collective_is_attached_flow() {
    // θ0 = 0.11, θ_tw = −0.14: θe = 0.0017 (low collective); sweep the descent speed
    let r = rotor(5.0, 4, 0.3, 5.73, -0.14, 0.11, OM);
    let mut best: Option<(f64, f64, f64)> = None;
    for k in 1..=800 {
        let vc = -0.1 * k as f64;
        let st = r.operating_point(RHO, OM, 0.11, vc, 0.0);
        if st.regime == InflowRegime::WindmillBrake {
            let cl = 6.0 * st.ct / r.solidity();
            if best.is_none_or(|b| cl < b.1) {
                best = Some((vc, cl, st.alpha_75));
            }
        }
    }
    let (vc, cl, a75) = best.expect("windmill brake reached");
    println!(
        "RC-R8b: θ0 = 0.11: windmill brake at V_c = {vc:.1} m/s with 6C_T/σ = {cl:.3}, α_75 = {:.2}° \
         (attached flow, far below c_l,max)",
        a75.to_degrees()
    );
    assert!(cl < 1.0);
}

#[test]
fn rc_r10_thrust_continuous_in_collective_across_zero_pitch_in_descent() {
    let r = rotor(5.0, 4, 0.3, 5.73, 0.0, 0.0, OM);
    let vt = OM * 5.0;
    let lc = -0.04;
    let t_plus = r.operating_point(RHO, OM, 3e-6, lc * vt, 0.0);
    let t_minus = r.operating_point(RHO, OM, -3e-6, lc * vt, 0.0);
    let sa = r.solidity() * 5.73;
    let (ct_own, _) = descent_ct_lambda(sa, -1e-6, lc);
    println!(
        "RC-R10: λ_c = {lc}: T(θe = +1e-6) = {:.1} N ({:?}), T(θe = −1e-6) = {:.1} N (invalid {}); \
         own-law solution at θe = −1e-6: T = {:.1} N",
        t_plus.thrust,
        t_plus.regime,
        t_minus.thrust,
        t_minus.invalid,
        ct_own * RHO * PI * 25.0 * vt * vt
    );
    let jump = (t_plus.thrust - t_minus.thrust).abs() / t_plus.thrust;
    assert!(
        jump <= 1e-3,
        "thrust jumps by {:.1} % across θe = 0",
        100.0 * jump
    );
}

/// BET + Glauert forward-flight momentum at V_z = 0 (uniform inflow; BET μ² terms included):
/// C_T = 2λ√(μ² + λ²) and C_T = (σa/2)(θ0/3(1 + 3μ²/2) + θ_tw/4(1 + μ²) − λ/2).
fn glauert_ct(sa: f64, th0: f64, tw: f64, mu: f64) -> f64 {
    let te = th0 / 3.0 * (1.0 + 1.5 * mu * mu) + tw / 4.0 * (1.0 + mu * mu);
    let f = |l: f64| 2.0 * l * (mu * mu + l * l).sqrt() - sa / 2.0 * (te - l / 2.0);
    let (mut lo, mut hi) = (0.0f64, 1.0f64);
    for _ in 0..200 {
        let m = 0.5 * (lo + hi);
        if f(m) < 0.0 {
            lo = m;
        } else {
            hi = m;
        }
    }
    sa / 2.0 * (te - 0.5 * (lo + hi) / 2.0)
}

#[test]
fn rc_r9_edgewise_inflow_error_is_flagged_below_mu_max() {
    let r = test_rotor();
    let sa = r.solidity() * 5.73;
    let vt = OM * 5.0;
    for mu in [0.02, 0.05, 0.09] {
        let st = r.operating_point(RHO, OM, TH0, 0.0, mu * vt);
        let cg = glauert_ct(sa, TH0, -0.14, mu);
        let rel = (st.ct - cg) / cg;
        let fl = flags_at(&r, 0.0, mu * vt);
        println!(
            "RC-R9: μ = {mu}: V_x/v_h = {:.2}, C_T axial-only {:.5} vs Glauert {:.5} ({:+.1} %), flagged {}",
            mu * vt / (st.v_hover),
            st.ct,
            cg,
            100.0 * rel,
            fl & flags::ROTOR_VALIDITY != 0
        );
        assert!(
            rel.abs() <= 0.10 || fl & flags::ROTOR_VALIDITY != 0,
            "μ = {mu}: unflagged thrust error {:.1} %",
            100.0 * rel
        );
    }
}
