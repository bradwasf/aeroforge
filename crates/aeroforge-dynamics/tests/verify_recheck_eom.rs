//! Re-check (second independent verifier): regression of the equations of motion after the
//! fixes, against the independent reference RHS (`verify_ref`, whose descent rotor branch and
//! rate clamp were written by the re-check verifier), on random states that exercise the new
//! code paths; and the implementer's claim about the RK4 error-estimate table.
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * RC-E1 (T-RHS, unchanged tolerance): |ẋ_impl − ẋ_ref|_i ≤ 1e-10·max(1, s_i) and
//!   |Δα̇| ≤ 1e-10·max(1, |α̇|) on 900 random models/states. A third of the states are at low
//!   airspeed (1.001e-3 … 3 m/s, large ω) so the p̂, q̂, r̂ and α̇̂ clamps are active; a third are
//!   axial flows along the rotor axis with V_c chosen to cover x = V_c/v_h,hover ∈ [−6, 0.5]
//!   (first run used [−4, 0.5]: only 17 windmill-brake cases, below the stated 20 — range
//!   widened and 600 → 900 cases, tolerance unchanged); the rest
//!   are the original verifier's distribution. The crate's `nondim_rate_clamped` flag must equal
//!   the reference's own clamp detection. Every rotor regime (normal, VRS-momentum,
//!   turbulent-wake, windmill brake) and the clamp must each occur at least 20 times.
//! * RC-E2 removed in the round-3 resolution (report §12.7, §13): it asserted the withdrawn claim
//!   "errors 2–60× smaller" and could never pass. The corrected per-state table is checked by
//!   `verify_r3_eom.rs::r3_e1_per_state_error_table` (±10 %) and its cause by `r3_e2`.
#![recursion_limit = "512"]
mod common;
mod verify_ref;

use aeroforge_dynamics::environment::{
    AtmosphereModel, GravityModel, StandardEnvironment, WindModel,
};
use aeroforge_dynamics::{AircraftDynamicsModel, ModelSpec, flags};
use serde_json::json;
use verify_ref::*;

/// Random model as in `verify_eom.rs` (copied, not shared), except: random collective
/// θ0 ∈ [0.1, 0.4] and a random nondim_rate_max ∈ [0.2, 1.0].
fn random_model(rng: &mut Rng) -> (ModelSpec, [f64; 3], [f64; 3]) {
    let ii = random_inertia(rng);
    let cg = [rng.u(1.0, 3.0), rng.u(-0.1, 0.1), rng.u(-0.2, 0.2)];
    let mut r = || rng.u(-1.0, 1.0);
    let mrp = [cg[0] + 0.4 * r(), cg[1] + 0.2 * r(), cg[2] + 0.3 * r()];
    let axis = {
        let a = [-1.0, 0.1 * r(), 0.15 * r()];
        let n = norm(a);
        [a[0] / n, a[1] / n, a[2] / n]
    };
    let raxis = {
        let a = [0.2 * r(), 0.1 * r(), 1.0];
        let n = norm(a);
        [a[0] / n, a[1] / n, a[2] / n]
    };
    let hub = [cg[0] + 0.5 * r(), 0.8 * r(), 0.5 + 0.2 * r()];
    let rot = if r() > 0.0 {
        "right_handed"
    } else {
        "left_handed"
    };
    let th0 = 0.25 + 0.15 * r();
    let rmax = 0.6 + 0.4 * r();
    let z12 = vec![0.0; 12];
    let s = json!({
        "schema": "aeroforge.dynamics_model/1",
        "name": "recheck-random",
        "reference": {"S": 16.0, "b": 11.0, "cbar": 1.5, "moment_ref_struct": mrp},
        "mass": {"mass": 1000.0 + 500.0 * r(), "cg_struct": cg,
                 "inertia": {"ixx": ii[0], "iyy": ii[1], "izz": ii[2], "ixy": ii[3], "ixz": ii[4], "iyz": ii[5]}},
        "controls": [
            {"name": "elevator"}, {"name": "aileron"}, {"name": "rudder"},
            {"name": "throttle", "default": 0.5}, {"name": "omega_1", "default": 400.0}
        ],
        "elements": [
            {"type": "derivatives", "derivatives": {
                "CL0": 0.2 + 0.1 * r(), "CL_alpha": 4.8 + r(), "CL_q": 4.0 + r(), "CL_alphadot": 1.5 + r(),
                "CD0": 0.03, "CD_alpha": 0.1 * r(), "CD_k": 0.05,
                "CY_beta": -0.3 + 0.1 * r(), "CY_p": 0.05 * r(), "CY_r": 0.2 + 0.05 * r(),
                "Cl_beta": -0.09 + 0.02 * r(), "Cl_p": -0.45 + 0.1 * r(), "Cl_r": 0.1 + 0.05 * r(),
                "Cm0": 0.03 * r(), "Cm_alpha": -0.8 + 0.2 * r(), "Cm_q": -12.0 + 2.0 * r(), "Cm_alphadot": -5.0 + r(),
                "Cn_beta": 0.07 + 0.02 * r(), "Cn_p": -0.03 + 0.02 * r(), "Cn_r": -0.1 + 0.03 * r(),
                "controls": {
                    "elevator": {"CL": 0.4, "CD": 0.02 * r(), "CY": 0.01 * r(), "Cl": 0.01 * r(), "Cm": -1.2, "Cn": 0.01 * r()},
                    "aileron": {"CL": 0.01 * r(), "CD": 0.01 * r(), "CY": 0.02 * r(), "Cl": -0.18, "Cn": 0.01 * r(), "Cm": 0.01 * r()},
                    "rudder": {"CL": 0.0, "CD": 0.01 * r(), "CY": 0.19, "Cl": 0.015, "Cm": 0.01 * r(), "Cn": -0.07}
                },
                "validity": {"alpha": [-1.0, 1.0], "beta": [-1.0, 1.0], "mach": [0.0, 0.9], "nondim_rate_max": rmax}
            }},
            {"type": "propulsion_table", "table": {
                "schema": "aeroforge.propulsion_table/1",
                "engines": [{"id": "e1",
                    "position_struct": [cg[0] - 2.0, 0.3 * r(), 0.2 * r()],
                    "thrust_axis_struct": axis,
                    "axes": {"throttle": [0.0, 0.4, 1.0], "airspeed": [0.0, 100.0], "altitude": [0.0, 4000.0]},
                    "thrust": [0.0, 0.0, 0.0, 0.0, 1200.0, 900.0, 1000.0, 700.0, 3000.0, 2400.0, 2600.0, 2000.0],
                    "fuel_flow": z12.clone(), "power_draw": z12.clone(),
                    "torque": [0.0, 0.0, 0.0, 0.0, 40.0, 30.0, 35.0, 25.0, 90.0, 70.0, 80.0, 60.0]}]}},
            {"type": "rotor", "id": "r1", "hub_struct": hub,
             "axis_struct": raxis, "rotation": rot, "radius": 0.6, "blades": 3, "chord": 0.06,
             "lift_slope": 5.7, "cd0": 0.011, "kappa": 1.15, "twist": -0.15, "collective": th0,
             "omega": {"control": "omega_1"}, "polar_inertia": 0.4, "mu_max": 10.0},
            {"type": "buoyancy", "volume": 0.5 + 0.2 * r(),
             "center_struct": [cg[0] + 0.3 * r(), 0.1 * r(), cg[2] + 0.5 + 0.2 * r()]}
        ]
    });
    (
        serde_json::from_value(s).unwrap(),
        raxis,
        [th0, hub[0] - cg[0], 0.0],
    )
}

fn env_with_wind(w: [f64; 3]) -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Us1976 { delta_t: 5.0 },
        gravity: GravityModel::InverseSquare,
        wind: Some(WindModel::Constant { wind_ned: w }),
    }
}

fn controls(rng: &mut Rng) -> Vec<f64> {
    vec![
        rng.u(-0.3, 0.3),
        rng.u(-0.3, 0.3),
        rng.u(-0.3, 0.3),
        rng.u(0.0, 1.0),
        rng.u(200.0, 600.0),
    ]
}

#[test]
fn rc_e1_rhs_matches_reference_with_clamps_and_all_rotor_regimes() {
    let mut rng = Rng(0x5EED_EC01);
    let (mut worst, mut worst_ad): (f64, f64) = (0.0, 0.0);
    let mut regimes = [0usize; 4];
    let mut clamped = 0;
    let n_cases = 900;
    for case in 0..n_cases {
        let (spec, raxis, _) = random_model(&mut rng);
        let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
        let u = controls(&mut rng);
        let kind = case % 3;
        let q = quat321(rng.u(-3.0, 3.0), rng.u(-1.4, 1.4), rng.u(-3.0, 3.0));
        let kq = rng.u(0.995, 1.005);
        let alt = rng.u(50.0, 6000.0);
        let (v, w, wind) = match kind {
            0 => {
                // low airspeed, large rates: clamps active
                let vv = 10f64.powf(rng.u((1.001e-3f64).log10(), 3f64.log10()));
                let d = [rng.u(-1.0, 1.0), rng.u(-1.0, 1.0), rng.u(-1.0, 1.0)];
                let n = norm(d);
                (
                    [vv * d[0] / n, vv * d[1] / n, vv * d[2] / n],
                    [rng.u(-1.5, 1.5), rng.u(-1.0, 1.0), rng.u(-1.0, 1.0)],
                    [0.0; 3],
                )
            }
            1 => {
                // axial flow along the rotor axis (body), no wind and ω = 0 so V_c = v·u_b
                let ub = d(raxis);
                let x = rng.u(-6.0, 0.5);
                let om = u[4];
                // v_h,hover-scaled target speed; v_h ≈ λ_h ΩR with λ_h ≈ 0.04–0.07 here
                let vc = x * 0.055 * om * 0.6;
                ([ub[0] * vc, ub[1] * vc, ub[2] * vc], [0.0; 3], [0.0; 3])
            }
            _ => {
                let vv = rng.u(20.0, 90.0);
                let (a, b) = (rng.u(-0.5, 0.5), rng.u(-0.5, 0.5));
                (
                    [vv * a.cos() * b.cos(), vv * b.sin(), vv * a.sin() * b.cos()],
                    [rng.u(-1.5, 1.5), rng.u(-1.0, 1.0), rng.u(-1.0, 1.0)],
                    [rng.u(-15.0, 15.0), rng.u(-15.0, 15.0), rng.u(-3.0, 3.0)],
                )
            }
        };
        let env = env_with_wind(wind);
        let x = vec![
            rng.u(-500.0, 500.0),
            rng.u(-500.0, 500.0),
            -alt,
            v[0],
            v[1],
            v[2],
            q[0] * kq,
            q[1] * kq,
            q[2] * kq,
            q[3] * kq,
            w[0],
            w[1],
            w[2],
        ];
        // with wind ≠ 0 the body velocity is not the air velocity; for kind 1 wind = 0
        let ev = m.evaluate(&env, 0.0, &x, &u);
        let rf = ref_rhs(&spec, &env, &x, &u);
        for i in 0..13 {
            let e = (ev.xdot[i] - rf.xdot[i]).abs() / rf.scale[i].max(1.0);
            worst = worst.max(e);
            assert!(
                e <= 1e-10,
                "case {case} (kind {kind}) comp {i}: {} vs {} ({e:.2e})",
                ev.xdot[i],
                rf.xdot[i]
            );
        }
        let e_ad = (ev.alpha_dot - rf.alpha_dot).abs() / rf.alpha_dot.abs().max(1.0);
        worst_ad = worst_ad.max(e_ad);
        assert!(
            e_ad <= 1e-10,
            "case {case}: α̇ {} vs {}",
            ev.alpha_dot,
            rf.alpha_dot
        );
        let fl = ev.flags & flags::NONDIM_RATE_CLAMPED != 0;
        assert_eq!(fl, rf.rate_clamped, "case {case}: clamp flag");
        if fl {
            clamped += 1;
        }
        // rotor regime from the verifier's own descent solver (only meaningful for kind 1)
        if kind == 1 {
            let ub = d(raxis);
            let vc = dot(v, ub); // ω = 0, no wind
            let sigma = 3.0 * 0.06 / (std::f64::consts::PI * 0.6);
            let th0 = match &spec.elements[2] {
                aeroforge_dynamics::model::ElementSpec::Rotor(r) => match r.collective {
                    aeroforge_dynamics::rotor::Param::Value(v) => v,
                    _ => unreachable!(),
                },
                _ => unreachable!(),
            };
            let te = th0 / 3.0 - 0.15 / 4.0;
            let lc = vc / (u[4] * 0.6);
            let k = if lc >= 0.0 {
                0
            } else {
                let (ct, _) = descent_ct_lambda(sigma * 5.7, te, lc);
                let xr = lc / (ct / 2.0).sqrt();
                if xr >= -1.0 {
                    1
                } else if xr > -2.0 {
                    2
                } else {
                    3
                }
            };
            regimes[k] += 1;
        }
    }
    println!(
        "RC-E1: {n_cases} cases: max scaled |Δẋ| = {worst:.2e}, max rel |Δα̇| = {worst_ad:.2e} (tol 1e-10); \
         clamp active in {clamped}; rotor regimes [normal, VRS, turbulent wake, windmill] = {regimes:?}"
    );
    assert!(
        clamped >= 20 && regimes.iter().all(|&c| c >= 20),
        "coverage: {clamped}, {regimes:?}"
    );
}
