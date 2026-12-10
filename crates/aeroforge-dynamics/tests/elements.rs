//! Force-element, frame and sign-convention checks.
mod common;
use aeroforge_core::Vec3;
use aeroforge_dynamics::aero::{
    AeroTable, BaseAxes, BaseBlock, ControlAxes, ControlBlock, DampingAxes, DampingBlock,
    ReferenceGeometry, Validity,
};
use aeroforge_dynamics::model::{ElementSpec, ModelSpec};
use aeroforge_dynamics::sim::state_from_euler;
use aeroforge_dynamics::{AircraftDynamicsModel, Environment, flags};
use common::*;
use std::collections::BTreeMap;

/// Level flight state at V = 50 m/s, α = 0.05 rad, h = 1000 m.
fn level_state(m: &AircraftDynamicsModel) -> Vec<f64> {
    let (v, a) = (50.0_f64, 0.05_f64);
    let mut c = m.default_controls();
    c[3] = 0.4;
    state_from_euler(
        m,
        [0.0, 0.0, -1000.0],
        [v * a.cos(), 0.0, v * a.sin()],
        [0.0, a, 0.0],
        [0.0; 3],
        &c,
    )
}

fn xdot(m: &AircraftDynamicsModel, x: &[f64], c: &[f64]) -> [f64; 13] {
    m.evaluate(&std_env(), 0.0, x, c).xdot
}

#[test]
fn control_sign_conventions() {
    // docs/conventions.md: positive deflection → negative moment about the body axis.
    let m = ga_ideal();
    let x = level_state(&m);
    let base = vec![0.0, 0.0, 0.0, 0.4];
    let x0 = xdot(&m, &x, &base);
    let with = |i: usize, d: f64| {
        let mut c = base.clone();
        c[i] = d;
        xdot(&m, &x, &c)
    };
    let de = with(0, 0.05);
    assert!(
        de[11] < x0[11],
        "positive elevator must pitch nose down (q̇ decreases)"
    );
    let da = with(1, 0.05);
    assert!(
        da[10] < x0[10],
        "positive aileron must roll left (ṗ decreases)"
    );
    let dr = with(2, 0.05);
    assert!(
        dr[12] < x0[12],
        "positive rudder (TE left) must yaw left (ṙ decreases)"
    );
    assert!(
        dr[4] > x0[4],
        "positive rudder gives positive side force (v̇ increases)"
    );
    let dt = with(3, 0.8);
    assert!(
        dt[3] > x0[3],
        "more throttle must accelerate forward (u̇ increases)"
    );
    // Static stability: more α (w up) → nose-down pitch acceleration (Cm_α < 0).
    let mut xa = x.clone();
    xa[5] += 1.0;
    assert!(xdot(&m, &xa, &base)[11] < x0[11]);
    // Gravity: at θ = 0, zero airspeed-free body (no elements) accelerates +w (down).
    let b = AircraftDynamicsModel::new_rigid_body("b", m.mass, vec![]).unwrap();
    let xb = state_from_euler(&b, [0.0; 3], [0.0; 3], [0.0; 3], [0.0; 3], &[]);
    let e = b.evaluate(&std_env(), 0.0, &xb, &[]);
    assert!((e.xdot[5] - aeroforge_core::constants::G0).abs() < 1e-12);
    // Pitched up θ = 0.3 → gravity has −x body component.
    let xb = state_from_euler(&b, [0.0; 3], [0.0; 3], [0.0, 0.3, 0.0], [0.0; 3], &[]);
    let e = b.evaluate(&std_env(), 0.0, &xb, &[]);
    assert!((e.xdot[3] + aeroforge_core::constants::G0 * 0.3_f64.sin()).abs() < 1e-12);
    // Kinematics: positive p, q, r increase φ, θ, ψ (from wings level): q̇0-free check via
    // Euler rates.
    let er = aeroforge_core::rotation::euler321_rates(0.0, 0.0, Vec3::new(0.1, 0.2, 0.3)).unwrap();
    assert!(er.x > 0.0 && er.y > 0.0 && er.z > 0.0);
}

/// Contract table sampled from a linear derivative set: multilinear interpolation reproduces an
/// affine-in-each-coordinate function exactly, so table and derivative elements must agree to
/// rounding. CD_k = 0 keeps CD affine.
fn table_from_derivatives(mrp: [f64; 3]) -> AeroTable {
    let alpha = vec![-0.2, -0.05, 0.1, 0.35];
    let beta = vec![-0.4, 0.0, 0.4];
    let mach = vec![0.0, 0.5];
    let mut b = BaseBlock {
        axes: BaseAxes {
            alpha: alpha.clone(),
            beta: beta.clone(),
            mach: mach.clone(),
        },
        CL: vec![],
        CD: vec![],
        CY: vec![],
        Cl: vec![],
        Cm: vec![],
        Cn: vec![],
    };
    for &a in &alpha {
        for &bb in &beta {
            for _ in &mach {
                b.CL.push(0.25 + 4.6 * a);
                b.CD.push(0.03 + 0.1 * a);
                b.CY.push(-0.31 * bb);
                b.Cl.push(-0.09 * bb);
                b.Cm.push(0.04 - 0.9 * a);
                b.Cn.push(0.065 * bb);
            }
        }
    }
    let delta = vec![-0.4, 0.4];
    let n = alpha.len() * 2 * 2;
    let mut el = ControlBlock {
        axes: ControlAxes {
            alpha: alpha.clone(),
            mach: mach.clone(),
            delta: delta.clone(),
        },
        dCL: vec![0.0; n],
        dCD: vec![0.0; n],
        dCY: vec![0.0; n],
        dCl: vec![0.0; n],
        dCm: vec![0.0; n],
        dCn: vec![0.0; n],
    };
    let mut k = 0;
    for _ in &alpha {
        for _ in &mach {
            for &d in &delta {
                el.dCL[k] = 0.43 * d;
                el.dCm[k] = -1.28 * d;
                k += 1;
            }
        }
    }
    let nd = alpha.len() * 2;
    let damping = DampingBlock {
        axes: DampingAxes {
            alpha: alpha.clone(),
            mach: mach.clone(),
        },
        CL_q: Some(vec![3.9; nd]),
        Cm_q: Some(vec![-12.4; nd]),
        CY_p: Some(vec![-0.04; nd]),
        Cl_p: Some(vec![-0.47; nd]),
        Cn_p: Some(vec![-0.03; nd]),
        CY_r: Some(vec![0.21; nd]),
        Cl_r: Some(vec![0.10; nd]),
        Cn_r: Some(vec![-0.099; nd]),
        CL_alphadot: Some(vec![1.7; nd]),
        Cm_alphadot: Some(vec![-5.2; nd]),
    };
    let mut controls = BTreeMap::new();
    controls.insert("elevator".to_string(), el);
    AeroTable {
        schema: "aeroforge.aero_table/1".into(),
        reference: ReferenceGeometry {
            s: 16.2,
            b: 10.9,
            cbar: 1.5,
            moment_ref_struct: mrp,
        },
        base: b,
        controls,
        damping: Some(damping),
        validity: Validity {
            alpha: [-0.17, 0.30],
            beta: [-0.35, 0.35],
            mach: [0.0, 0.4],
            nondim_rate_max: aeroforge_dynamics::aero::DEFAULT_NONDIM_RATE_MAX,
            nondim_rate_validated: aeroforge_dynamics::aero::DEFAULT_NONDIM_RATE_VALIDATED,
        },
        provenance: None,
    }
}

fn ga_with_table(mrp: [f64; 3]) -> (AircraftDynamicsModel, AircraftDynamicsModel) {
    let mut deriv = ga_spec();
    for c in &mut deriv.controls {
        c.tau = 0.0;
        c.rate_max = None;
    }
    if let ElementSpec::Derivatives { derivatives, .. } = &mut deriv.elements[0] {
        derivatives.CD_k = 0.0;
        derivatives.CD0 = 0.03;
        derivatives.controls.retain(|k, _| k == "elevator");
        // match the table's CD = 0.03 + 0.1 α: emulate via polar-free derivative model is not
        // possible, so compare CD separately below (set table CD slope to zero instead).
    }
    let mut table = table_from_derivatives(mrp);
    table.base.CD.fill(0.03);
    let mut tspec: ModelSpec = deriv.clone();
    tspec.elements[0] = ElementSpec::AeroTable {
        name: "aero".into(),
        table: Box::new(table),
        control_map: BTreeMap::new(),
    };
    (
        AircraftDynamicsModel::from_spec(deriv).unwrap(),
        AircraftDynamicsModel::from_spec(tspec).unwrap(),
    )
}

#[test]
fn table_element_matches_derivative_element() {
    let (d, t) = ga_with_table([2.4, 0.0, 0.0]);
    let mut x = level_state(&d);
    x[4] = 2.0; // sideslip
    x[10] = 0.1;
    x[11] = -0.05;
    x[12] = 0.08;
    let c = [0.03, 0.0, 0.0, 0.4];
    let a = d.evaluate(&std_env(), 0.0, &x, &c);
    let b = t.evaluate(&std_env(), 0.0, &x, &c);
    // Tolerance: rounding only (exact reproduction of affine data): 1e-10 relative to |F|, |M|.
    let ef = (a.force_b - b.force_b).norm() / a.force_b.norm();
    let em = (a.moment_b - b.moment_b).norm() / a.moment_b.norm();
    println!("table vs derivatives: rel force diff {ef:.2e}, rel moment diff {em:.2e}");
    assert!(ef < 1e-10 && em < 1e-10);
    assert!((a.alpha_dot - b.alpha_dot).abs() < 1e-10 * a.alpha_dot.abs().max(1.0));
}

#[test]
fn moment_reference_transfer() {
    // Table with only CL = 0.5 (constant) and all moments zero about an MRP 0.2 m aft of the CG
    // (structural +x). At α = β = 0, p=q=r=0 the lift L = q̄S·0.5 acts along −z_b at
    // r = (−0.2, 0, 0) (body), so M_cg = r × F = (0, −0.2·L, 0): nose-down (analytic).
    let mut table = table_from_derivatives([2.6, 0.0, 0.0]);
    for v in table.base.CL.iter_mut() {
        *v = 0.5;
    }
    for arr in [
        &mut table.base.CD,
        &mut table.base.CY,
        &mut table.base.Cl,
        &mut table.base.Cm,
        &mut table.base.Cn,
    ] {
        arr.iter_mut().for_each(|v| *v = 0.0);
    }
    table.controls.clear();
    table.damping = None;
    let mut s = ga_spec();
    s.elements = vec![ElementSpec::AeroTable {
        name: "aero".into(),
        table: Box::new(table),
        control_map: BTreeMap::new(),
    }];
    let m = AircraftDynamicsModel::from_spec(s).unwrap();
    let x = state_from_euler(
        &m,
        [0.0, 0.0, -1000.0],
        [50.0, 0.0, 0.0],
        [0.0; 3],
        [0.0; 3],
        &m.default_controls(),
    );
    let e = m.evaluate(&std_env(), 0.0, &x, &m.default_controls());
    let l = e.qbar * 16.2 * 0.5;
    assert!((e.force_b - Vec3::new(0.0, 0.0, -l)).norm() < 1e-9 * l);
    assert!((e.moment_b - Vec3::new(0.0, -0.2 * l, 0.0)).norm() < 1e-9 * l);
}

#[test]
fn alpha_dot_is_consistent_with_state_derivative() {
    // The implicitly solved α̇ (with CL_α̇, Cm_α̇ ≠ 0) must equal dα/dt along ẋ. Central
    // difference of α(x ± hẋ) with h = 1e-6 s: error O(h²·α''') + rounding ε/h ≈ 1e-10 → 1e-7.
    let m = ga_ideal();
    let env = std_env();
    let mut x = level_state(&m);
    x[5] += 3.0;
    x[11] = 0.2;
    let c = vec![0.02, 0.0, 0.0, 0.4];
    let e = m.evaluate(&env, 0.0, &x, &c);
    let h = 1e-6;
    let alpha_at = |s: f64| {
        let xs: Vec<f64> = x
            .iter()
            .zip(e.xdot.iter())
            .map(|(a, d)| a + s * d)
            .collect();
        m.evaluate(&env, 0.0, &xs, &c).alpha
    };
    let fd = (alpha_at(h) - alpha_at(-h)) / (2.0 * h);
    println!(
        "alpha_dot: solved {:.12}, finite difference {fd:.12}",
        e.alpha_dot
    );
    assert!((fd - e.alpha_dot).abs() < 1e-7);
}

#[test]
fn validity_clamp_and_flags() {
    let m = ga_ideal();
    let mut x = level_state(&m);
    x[5] = 30.0; // α ≈ 0.54 rad > 0.30
    let e = m.evaluate(&std_env(), 0.0, &x, &[0.0, 0.0, 0.0, 0.4]);
    assert!(e.flags & flags::ALPHA_CLAMPED != 0);
    // Above the atmosphere domain: flagged.
    let mut x = level_state(&m);
    x[2] = -100_000.0;
    let e = m.evaluate(&std_env(), 0.0, &x, &[0.0, 0.0, 0.0, 0.4]);
    assert!(e.flags & flags::ATMOSPHERE_OUT_OF_DOMAIN != 0);
    // Zero airspeed: aero skipped, flagged, no NaN.
    let x = state_from_euler(
        &m,
        [0.0; 3],
        [0.0; 3],
        [0.0; 3],
        [0.0; 3],
        &m.default_controls(),
    );
    let e = m.evaluate(&std_env(), 0.0, &x, &m.default_controls());
    assert!(e.flags & flags::LOW_AIRSPEED != 0);
    assert!(e.xdot.iter().all(|v| v.is_finite()));
}

#[test]
fn wind_gives_air_relative_velocity() {
    // Ground velocity 50 m/s north with a 10 m/s headwind (air moving south): airspeed 60 m/s.
    let m = ga_ideal();
    let env = aeroforge_dynamics::StandardEnvironment {
        wind: Some(aeroforge_dynamics::environment::WindModel::Constant {
            wind_ned: [-10.0, 0.0, 0.0],
        }),
        ..std_env()
    };
    let x = state_from_euler(
        &m,
        [0.0, 0.0, -1000.0],
        [50.0, 0.0, 0.0],
        [0.0; 3],
        [0.0; 3],
        &m.default_controls(),
    );
    let e = m.evaluate(&env, 0.0, &x, &m.default_controls());
    assert!((e.airspeed - 60.0).abs() < 1e-12);
    assert!((env.wind_ned(0.0, &Vec3::zeros()) - Vec3::new(-10.0, 0.0, 0.0)).norm() == 0.0);
}

#[test]
fn model_json_validation_errors() {
    let good = data("academic_ga.json");
    assert!(AircraftDynamicsModel::from_json(&good).is_ok());
    let bad_schema = good.replace("aeroforge.dynamics_model/1", "x/1");
    assert!(AircraftDynamicsModel::from_json(&bad_schema).is_err());
    let unknown_ctrl = good.replace("\"rudder\":   {", "\"rudderX\": {");
    assert!(AircraftDynamicsModel::from_json(&unknown_ctrl).is_err());
    let bad_mass = good.replace("\"mass\": 1100.0", "\"mass\": -1.0");
    assert!(AircraftDynamicsModel::from_json(&bad_mass).is_err());
    let bad_axis = good.replace("[-1.0, 0.0, 0.0]", "[-2.0, 0.0, 0.0]");
    assert!(AircraftDynamicsModel::from_json(&bad_axis).is_err());
    // f64 round trip through JSON is exact (serde_json float_roundtrip).
    let spec = ga_spec();
    let s = serde_json::to_string(&spec).unwrap();
    let back: ModelSpec = serde_json::from_str(&s).unwrap();
    assert_eq!(spec, back);
}
