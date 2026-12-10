//! Independent verification of the force elements (aero table frames, MRP transfer, damping
//! normalisation, clamping; propulsion clamping; rotor BEMT vs closed-form momentum theory,
//! including descent states) and of the actuator model (lag, rate and position limits, and
//! stiff lags under fixed-step RK4).
//!
//! TOLERANCES (fixed before the first run; see validation/reports/dynamics-verification.md §1):
//! * T-AT: aero-table force/moment vs hand computation: ≤ 1e-10·(1 + |ref|) per component.
//! * T-ROT-H: hover inflow, C_T and power vs the closed form λ_h = (σa/16)(√(1 + 64θ.75/(3σa)) − 1):
//!   ≤ 1e-12 relative.
//! * T-ROT-WB: windmill-brake descent (V_c = −3 v_h): the sample must either be flagged
//!   `rotor_validity` or carry a solution with a consistent flow direction (V_c + v_i ≤ 0).
//! * T-ACT-LAG: lag response vs c(1 − e^{−t/τ}): ≤ 1e-9 (RK4 local error ≈ (dt/τ)^5/120).
//! * T-ACT-RATE: slope during the slew = rate_max to 1e-12 (exact clamping, linear in t).
//! * T-ACT-STIFF: a lag that has settled (true response: |δ − δ_cmd| < 1e-20 after 50 τ) must be
//!   within 1e-6 of the command, or the simulator must refuse/flag the step size.
#![recursion_limit = "512"]
mod verify_ref;

use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::mass::{Inertia, MassProperties};
use aeroforge_dynamics::model::ControlSpec;
use aeroforge_dynamics::rotor::{Param, RotationSense, RotorElement, RotorSpec};
use aeroforge_dynamics::sim::{InputSchedule, Signal, SimOptions, simulate_with};
use aeroforge_dynamics::{AircraftDynamicsModel, Integrator, flags};
use serde_json::json;
use std::collections::BTreeMap;
use verify_ref::*;

fn const_env(rho: f64) -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: rho,
            speed_of_sound: 340.0,
            temperature: 288.15,
            pressure: 101_325.0,
        },
        gravity: GravityModel::Constant { g: 9.80665 },
        wind: None,
    }
}

// ---------------------------------------------------------------------------------------------
// Aero table
// ---------------------------------------------------------------------------------------------

const S: f64 = 12.0;
const B: f64 = 9.0;
const CBAR: f64 = 1.4;
const CG: [f64; 3] = [2.0, 0.05, -0.1];
const MRP: [f64; 3] = [2.35, -0.2, 0.3];

/// Base coefficients, affine in (α, β, M) so multilinear interpolation is exact inside the box.
fn base_coef(a: f64, b: f64, m: f64) -> [f64; 6] {
    [
        0.3 + 4.5 * a + 0.1 * m,
        0.03 + 0.2 * a + 0.05 * b + 0.02 * m,
        -0.35 * b + 0.01 * a,
        -0.08 * b + 0.01 * a,
        0.05 - 0.9 * a + 0.02 * b,
        0.07 * b - 0.01 * a,
    ]
}
const DAMP: [f64; 10] = [
    3.8, -11.0, -0.05, -0.45, -0.04, 0.22, 0.11, -0.12, 1.6, -4.8,
]; // CL_q, Cm_q, CY_p, Cl_p, Cn_p, CY_r, Cl_r, Cn_r, CL_ad, Cm_ad
fn elev_coef(d: f64) -> [f64; 6] {
    [0.4 * d, 0.03 * d, 0.0, 0.0, -1.25 * d, 0.0]
}

fn aero_table_model() -> AircraftDynamicsModel {
    let al = [-0.2, 0.3];
    let be = [-0.3, 0.3];
    let ma = [0.0, 0.5];
    let mut arr: [Vec<f64>; 6] = Default::default();
    for &a in &al {
        for &b in &be {
            for &m in &ma {
                let c = base_coef(a, b, m);
                for k in 0..6 {
                    arr[k].push(c[k]);
                }
            }
        }
    }
    let de = [-0.3, 0.3];
    let mut ctl: [Vec<f64>; 6] = Default::default();
    for _a in 0..1 {
        for _m in 0..1 {
            for &d in &de {
                let c = elev_coef(d);
                for k in 0..6 {
                    ctl[k].push(c[k]);
                }
            }
        }
    }
    let s = json!({
        "schema": "aeroforge.dynamics_model/1", "name": "verify-aero-table",
        "mass": {"mass": 900.0, "cg_struct": CG, "inertia": {"ixx": 1200.0, "iyy": 1700.0, "izz": 2600.0, "ixz": 60.0}},
        "controls": [{"name": "elevator"}],
        "elements": [{"type": "aero_table", "table": {
            "schema": "aeroforge.aero_table/1",
            "reference": {"S": S, "b": B, "cbar": CBAR, "moment_ref_struct": MRP},
            "base": {"axes": {"alpha": al, "beta": be, "mach": ma},
                     "CL": arr[0], "CD": arr[1], "CY": arr[2], "Cl": arr[3], "Cm": arr[4], "Cn": arr[5]},
            "controls": {"elevator": {"axes": {"alpha": [0.0], "mach": [0.0], "delta": de},
                "dCL": ctl[0], "dCD": ctl[1], "dCY": ctl[2], "dCl": ctl[3], "dCm": ctl[4], "dCn": ctl[5]}},
            "damping": {"axes": {"alpha": [0.0], "mach": [0.0]},
                "CL_q": [DAMP[0]], "Cm_q": [DAMP[1]], "CY_p": [DAMP[2]], "Cl_p": [DAMP[3]], "Cn_p": [DAMP[4]],
                "CY_r": [DAMP[5]], "Cl_r": [DAMP[6]], "Cn_r": [DAMP[7]], "CL_alphadot": [DAMP[8]], "Cm_alphadot": [DAMP[9]]},
            "validity": {"alpha": [-0.2, 0.3], "beta": [-0.3, 0.3], "mach": [0.0, 0.5]}
        }}]
    });
    AircraftDynamicsModel::from_json(&s.to_string()).unwrap()
}

/// Hand computation of the aero-table force and moment about the CG (body axes), given the
/// α̇ to use (verified separately in verify_eom.rs).
fn expected_table(x: &[f64], delta: f64, rho: f64, alpha_dot: f64) -> (V3, V3, u32) {
    let v = [x[3], x[4], x[5]];
    let vt = norm(v);
    let alpha = v[2].atan2(v[0]);
    let beta = (v[1] / vt).asin();
    let mach = vt / 340.0;
    let mut fl = 0;
    let mut cl = |val: f64, lo: f64, hi: f64, bit: u32| {
        if val < lo || val > hi {
            fl |= bit;
        }
        val.clamp(lo, hi)
    };
    let a = cl(alpha, -0.2, 0.3, flags::ALPHA_CLAMPED);
    let b = cl(beta, -0.3, 0.3, flags::BETA_CLAMPED);
    let m = cl(mach, 0.0, 0.5, flags::MACH_CLAMPED);
    let d = cl(delta, -0.3, 0.3, flags::CONTROL_TABLE_CLAMPED);
    let mut c = base_coef(a, b, m);
    let e = elev_coef(d);
    for k in 0..6 {
        c[k] += e[k];
    }
    let (p, q, r) = (x[10], x[11], x[12]);
    let ph = p * B / (2.0 * vt);
    let qh = q * CBAR / (2.0 * vt);
    let rh = r * B / (2.0 * vt);
    let adh = alpha_dot * CBAR / (2.0 * vt);
    c[0] += DAMP[0] * qh + DAMP[8] * adh;
    c[4] += DAMP[1] * qh + DAMP[9] * adh;
    c[2] += DAMP[2] * ph + DAMP[5] * rh;
    c[3] += DAMP[3] * ph + DAMP[6] * rh;
    c[5] += DAMP[4] * ph + DAMP[7] * rh;
    let qs = 0.5 * rho * vt * vt * S;
    let (sa, ca) = alpha.sin_cos(); // TRUE α in the stability→body transform
    let f = [
        qs * (-c[1] * ca + c[0] * sa),
        qs * c[2],
        qs * (-c[1] * sa - c[0] * ca),
    ];
    let rm = d_(sub(MRP, CG));
    let mo = add(
        [qs * B * c[3], qs * CBAR * c[4], qs * B * c[5]],
        cross(rm, f),
    );
    (f, mo, fl)
}
fn d_(v: V3) -> V3 {
    [-v[0], v[1], -v[2]]
}

#[test]
fn verify_aero_table_frames_mrp_damping_and_clamping() {
    let m = aero_table_model();
    let rho = 1.1;
    let env = const_env(rho);
    let q = quat321(0.2, 0.1, 0.5);
    // (V, α, β, δe): inside, α beyond max, β beyond, Mach beyond, δ beyond
    let cases = [
        (60.0_f64, 0.12_f64, 0.08_f64, 0.1_f64, 0u32),
        (60.0, 0.8, 0.05, 0.0, flags::ALPHA_CLAMPED),
        (
            60.0,
            -0.5,
            -0.6,
            0.0,
            flags::ALPHA_CLAMPED | flags::BETA_CLAMPED,
        ),
        (200.0, 0.05, 0.0, 0.0, flags::MACH_CLAMPED),
        (60.0, 0.05, 0.0, 0.5, flags::CONTROL_TABLE_CLAMPED),
    ];
    for (k, &(vt, a, b, de, want_flags)) in cases.iter().enumerate() {
        let x = vec![
            0.0,
            0.0,
            -1000.0,
            vt * a.cos() * b.cos(),
            vt * b.sin(),
            vt * a.sin() * b.cos(),
            q[0],
            q[1],
            q[2],
            q[3],
            0.4,
            -0.3,
            0.25,
        ];
        let ev = m.evaluate(&env, 0.0, &x, &[de]);
        let (f, mo, fl) = expected_table(&x, de, rho, ev.alpha_dot);
        assert_eq!(ev.flags, want_flags, "case {k}: flags {:b}", ev.flags);
        assert_eq!(fl, want_flags);
        let fi = [ev.force_b.x, ev.force_b.y, ev.force_b.z];
        let mi = [ev.moment_b.x, ev.moment_b.y, ev.moment_b.z];
        for i in 0..3 {
            assert!(
                (fi[i] - f[i]).abs() <= 1e-10 * (1.0 + f[i].abs()),
                "case {k} F[{i}] impl {} hand {}",
                fi[i],
                f[i]
            );
            assert!(
                (mi[i] - mo[i]).abs() <= 1e-10 * (1.0 + mo[i].abs()),
                "case {k} M[{i}] impl {} hand {}",
                mi[i],
                mo[i]
            );
        }
        assert!(fi.iter().chain(mi.iter()).all(|v| v.is_finite()));
    }
    println!(
        "T-AT: 5 cases (inside, α/β/Mach/δ beyond the table) match the hand computation; flags as expected"
    );
}

// ---------------------------------------------------------------------------------------------
// Rotor
// ---------------------------------------------------------------------------------------------

fn rotor(kappa: f64, cd0: f64) -> RotorElement {
    let s = RotorSpec {
        id: "r".into(),
        hub_struct: [0.0, 0.0, 0.0],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius: 5.0,
        blades: 4,
        chord: 0.3,
        lift_slope: 5.73,
        cd0,
        kappa,
        twist: -0.14,
        collective: Param::Value(0.2),
        omega: Param::Value(30.0),
        polar_inertia: 0.0,
        mu_max: 0.1,
    };
    RotorElement::new(&s, &|_| unreachable!(), &aeroforge_core::Vec3::zeros()).unwrap()
}

#[test]
fn verify_rotor_hover_closed_form() {
    // Closed-form hover inflow for a linearly twisted blade (re-derived in the report §2.5):
    // λ_h = (σa/16)(√(1 + 64 θ_.75/(3σa)) − 1), θ_.75 = θ0 + 0.75 θ_tw; C_T = 2 λ_h²;
    // P = κ T v_h + ρ A (ΩR)³ σ c_d0 / 8.
    let (kappa, cd0) = (1.15, 0.011);
    let r = rotor(kappa, cd0);
    let (rho, om, th0, tw, rad) = (1.225, 30.0, 0.2, -0.14, 5.0);
    let sigma = 4.0 * 0.3 / (std::f64::consts::PI * rad);
    let sa = sigma * 5.73;
    let th75 = th0 + 0.75 * tw;
    let lam = sa / 16.0 * ((1.0 + 64.0 * th75 / (3.0 * sa)).sqrt() - 1.0);
    let ct = 2.0 * lam * lam;
    let area = std::f64::consts::PI * rad * rad;
    let vt = om * rad;
    let t = ct * rho * area * vt * vt;
    let vh = lam * vt;
    let p = kappa * t * vh + rho * area * vt.powi(3) * sigma * cd0 / 8.0;
    let st = r.operating_point(rho, om, th0, 0.0, 0.0);
    let rel = |a: f64, b: f64| (a - b).abs() / b.abs();
    println!(
        "T-ROT-H: λ_h impl {} closed {} | T impl {} closed {} | P impl {} closed {}",
        st.lambda, lam, st.thrust, t, st.power, p
    );
    assert!(rel(st.lambda, lam) <= 1e-12);
    assert!(rel(st.thrust, t) <= 1e-12);
    assert!(rel(st.v_induced, vh) <= 1e-12);
    assert!(rel(st.power, p) <= 1e-12);
    assert!(!st.invalid);
    // momentum-theory identity in hover: v_h = √(T/(2ρA))
    assert!(rel(st.v_induced, (t / (2.0 * rho * area)).sqrt()) <= 1e-12);
}

/// Windmill-brake state: for V_c < −2 v_h the flow is upward through the disk (V_c + v_i < 0),
/// and the climb momentum relation T = 2ρA v_i (V_c + v_i) no longer holds; the module doc
/// claims validity outside −2v_h ≤ V_c < 0. The element must flag the sample or return a
/// solution whose flow direction is consistent with the momentum branch it used.
#[test]
#[ignore = "defect D1: rotor BEMT returns an unflagged normal-working-state solution with reversed flow (V_c + v_i > 0) in fast axial descent V_c < -2 v_h (windmill-brake region); see validation/reports/dynamics-verification.md"]
fn verify_rotor_windmill_brake_descent_flagged_or_consistent() {
    let r = rotor(1.0, 0.0);
    let (rho, om, th0) = (1.225, 30.0, 0.2);
    let hover = r.operating_point(rho, om, th0, 0.0, 0.0);
    let vh = hover.v_induced;
    let mut bad = Vec::new();
    for k in [2.5, 3.0, 4.0, 6.0] {
        let vc = -k * vh;
        let st = r.operating_point(rho, om, th0, vc, 0.0);
        let flow_at_disk = vc + st.v_induced; // > 0: downward through the disk
        println!(
            "V_c = {:.1} v_h: T = {:.1} N, v_i = {:.3} m/s, V_c + v_i = {:+.3} m/s, flagged = {}",
            -k, st.thrust, st.v_induced, flow_at_disk, st.invalid
        );
        if !st.invalid && flow_at_disk > 0.0 {
            bad.push(k);
        }
    }
    assert!(
        bad.is_empty(),
        "unflagged reversed-flow solutions at V_c/v_h = {bad:?}"
    );
}

#[test]
fn verify_rotor_climb_momentum_identity_and_descent_flag() {
    // Climb: momentum v_i = −V_c/2 + √(V_c²/4 + v_h(T)²) with v_h(T) = √(T/(2ρA)) of the SAME
    // thrust (exact identity of the combined solution); 1e-12 relative.
    let r = rotor(1.0, 0.0);
    let (rho, om, th0) = (1.225, 30.0, 0.2);
    let area = r.disk_area();
    for vc in [0.5, 3.0, 8.0] {
        let st = r.operating_point(rho, om, th0, vc, 0.0);
        let vh = (st.thrust / (2.0 * rho * area)).sqrt();
        let vi = -vc / 2.0 + (vc * vc / 4.0 + vh * vh).sqrt();
        assert!((st.v_induced - vi).abs() <= 1e-12 * vi);
        assert!(!st.invalid);
    }
    // Slow descent (vortex-ring region) is flagged.
    let vh0 = r.operating_point(rho, om, th0, 0.0, 0.0).v_induced;
    for k in [0.2, 1.0, 1.8] {
        assert!(r.operating_point(rho, om, th0, -k * vh0, 0.0).invalid);
    }
}

// ---------------------------------------------------------------------------------------------
// Actuators
// ---------------------------------------------------------------------------------------------

fn act_model(tau: f64, rate: Option<f64>, lim: f64) -> AircraftDynamicsModel {
    AircraftDynamicsModel::new_rigid_body(
        "act",
        MassProperties {
            mass: 1.0,
            cg_struct: [0.0; 3],
            inertia: Inertia {
                ixx: 1.0,
                iyy: 1.0,
                izz: 1.0,
                ixy: 0.0,
                ixz: 0.0,
                iyz: 0.0,
            },
        },
        vec![ControlSpec {
            name: "elevator".into(),
            unit: "rad".into(),
            min: Some(-lim),
            max: Some(lim),
            rate_max: rate,
            tau,
            default: 0.0,
            trim: Default::default(),
        }],
    )
    .unwrap()
}

fn run_act(
    m: &AircraftDynamicsModel,
    step: f64,
    t0: f64,
    dt: f64,
    dur: f64,
) -> aeroforge_dynamics::Result<aeroforge_dynamics::Telemetry> {
    let env = const_env(0.0);
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Step {
            t0,
            amplitude: step,
        }],
    );
    let sched = InputSchedule::new(m, vec![0.0], &sig).unwrap();
    let mut x0 = vec![0.0; m.n_states()];
    x0[6] = 1.0;
    simulate_with(
        m,
        &env,
        &sched,
        &x0,
        &SimOptions {
            dt,
            duration: dur,
            integrator: Integrator::Rk4,
            output_every: 1,
            renormalize_quaternion: true,
            stop_below_altitude: None,
            error_estimate: false,
        },
    )
}

#[test]
fn verify_actuator_lag_rate_and_position_limits() {
    // first-order lag
    let m = act_model(0.1, None, 1.0);
    let tel = run_act(&m, 0.1, 0.0, 0.001, 1.0).unwrap();
    let t = tel.get("t").unwrap();
    let a = tel.get("act_elevator").unwrap();
    let mut worst: f64 = 0.0;
    for (ti, ai) in t.iter().zip(a) {
        worst = worst.max((ai - 0.1 * (1.0 - (-ti / 0.1).exp())).abs());
    }
    println!("T-ACT-LAG: max |δ − c(1−e^(−t/τ))| = {worst:.3e} (tol 1e-9)");
    assert!(worst <= 1e-9);
    // rate limit: τ = 0.01 s, 0.5 rad/s, step 0.2 → linear slew for the first ≈ 0.39 s
    let m = act_model(0.01, Some(0.5), 1.0);
    let tel = run_act(&m, 0.2, 0.0, 0.001, 0.6).unwrap();
    let t = tel.get("t").unwrap();
    let a = tel.get("act_elevator").unwrap();
    for (i, (ti, ai)) in t.iter().zip(a).enumerate() {
        if *ti <= 0.35 {
            assert!((ai - 0.5 * ti).abs() <= 1e-12, "t {ti}: {ai}");
            if i > 0 {
                assert!(tel.flags[i] & flags::CONTROL_RATE_LIMIT != 0);
            }
        }
    }
    // position limit: command 0.7 > 0.44 → settles at 0.44, flagged
    let m = act_model(0.05, None, 0.44);
    let tel = run_act(&m, 0.7, 0.0, 0.001, 1.0).unwrap();
    let a = tel.get("act_elevator").unwrap();
    let e = tel.get("elevator").unwrap();
    assert!((a.last().unwrap() - 0.44).abs() <= 1e-6);
    assert!(e.iter().all(|v| *v <= 0.44));
    assert!(tel.flags.last().unwrap() & flags::CONTROL_POSITION_LIMIT != 0);
}

/// A rate-limited actuator with τ = 2 ms integrated by RK4 at dt = 10 ms (dt/τ = 5, beyond RK4's
/// real-axis stability limit 2.785). The physical response settles in ≈ 0.07 s; the simulator
/// neither rejects the step size nor reports the instability.
#[test]
#[ignore = "defect D2: no stiffness guard — RK4 with dt > 2.785·tau silently produces a spurious actuator limit cycle (bounded by the rate limit), flagged only as control_rate_limit; see validation/reports/dynamics-verification.md"]
fn verify_stiff_actuator_lag_is_rejected_or_settles() {
    let m = act_model(0.002, Some(1.0), 1.0);
    match run_act(&m, 0.05, 0.5, 0.01, 2.0) {
        Err(e) => println!("rejected: {e}"),
        Ok(tel) => {
            let t = tel.get("t").unwrap();
            let a = tel.get("act_elevator").unwrap();
            let mut worst: f64 = 0.0;
            for (ti, ai) in t.iter().zip(a) {
                if *ti >= 1.0 {
                    worst = worst.max((ai - 0.05).abs());
                }
            }
            println!(
                "T-ACT-STIFF: max |δ − δ_cmd| for t ≥ 1 s = {worst:.3e} (tol 1e-6); flags raised: {:?}",
                aeroforge_dynamics::sim::flag_names(tel.any_flags)
            );
            assert!(
                worst <= 1e-6,
                "spurious oscillation amplitude {worst:.3e} rad"
            );
        }
    }
}

/// Every derivative must be validated as finite at compile time (the module validates all of
/// them in a list; `CD_alpha` was missing from that list).
#[test]
fn verify_non_finite_derivative_rejected() {
    let p = format!("{}/tests/data/academic_ga.json", env!("CARGO_MANIFEST_DIR"));
    let base: aeroforge_dynamics::ModelSpec =
        serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
    for field in 0..3 {
        let mut s = base.clone();
        for e in &mut s.elements {
            if let aeroforge_dynamics::model::ElementSpec::Derivatives { derivatives, .. } = e {
                match field {
                    0 => derivatives.CD_alpha = f64::NAN,
                    1 => derivatives.CD_k = f64::INFINITY,
                    _ => derivatives.Cm_alpha = f64::NAN,
                }
            }
        }
        assert!(
            AircraftDynamicsModel::from_spec(s).is_err(),
            "non-finite derivative #{field} accepted"
        );
    }
}
