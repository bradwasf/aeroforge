//! Re-check (second independent verifier) of the D3 fix: nondimensional-rate clamp
//! (`validity.nondim_rate_max`, default 0.5), low-airspeed force behaviour, the V_MIN_AERO
//! cutoff, and backward compatibility of the aero contract change.
//!
//! EXPECTATIONS AND TOLERANCES (written before the first run):
//! * RC-C1 normal flight unchanged: GA runs (a) the elevator-doublet/aileron-pulse scenario of
//!   `sim_api.rs` and (b) an aggressive full-aileron roll with elevator pull, each with the
//!   default bound and with nondim_rate_max = 1e12 (no clamp): telemetry identical bit for bit
//!   (tolerance 0) and `nondim_rate_clamped` never set. The rates reached are reported and must
//!   stay below 0.25 (the largest |p̂| in the forced-oscillation data of [BRANDON2004] Table 2 is
//!   0.238; Gilruth's roll requirement is pb/2V ≥ 0.07, [NACA-R755]).
//! * RC-C2 low airspeed: with every coefficient clamped, |F_aero| ≤ q̄S·C_max where C_max is the
//!   verifier's own bound from the GA data, the validity box, the control limits and the rate
//!   bound (computed in the test). Checked at V = 1 … 1.001e-3 m/s for three flow directions and
//!   ω ≠ 0 (rounding factor 1 + 1e-12). Just below V_MIN_AERO the aero force is 0, so the jump at
//!   the cutoff is ≤ ½ρV_MIN²S·C_max (same bound). Informative: with nondim_rate_max = 1e12 the
//!   D3 force (≈ 73 N, V-independent) reappears — the clamp is what fixes D3.
//! * RC-C3 contract backward compatibility: a validity object without the field parses to
//!   0.5; an explicit value is used; 0 and negative values are rejected when the model is built.
//!   Informative: a misspelt key is silently ignored (the validity object accepts unknown keys).
#![recursion_limit = "512"]
mod common;
use aeroforge_dynamics::aero::{DEFAULT_NONDIM_RATE_MAX, Validity};
use aeroforge_dynamics::model::ElementSpec;
use aeroforge_dynamics::sim::{InputSchedule, SimOptions, simulate_with};
use aeroforge_dynamics::{
    AircraftDynamicsModel, Environment, Integrator, ModelSpec, Signal, TrimSpec, flags, trim,
};
use common::*;
use std::collections::BTreeMap;

fn with_rate_max(rmax: f64) -> ModelSpec {
    let mut s = ga_spec();
    for e in &mut s.elements {
        if let ElementSpec::Derivatives { derivatives, .. } = e {
            derivatives.validity.nondim_rate_max = rmax;
        }
    }
    s
}

fn run(spec: &ModelSpec, sig: &[(&str, Signal)]) -> (aeroforge_dynamics::Telemetry, Vec<f64>) {
    let m = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let env = std_env();
    let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
    let mut map: BTreeMap<String, Vec<Signal>> = BTreeMap::new();
    for (n, s) in sig {
        map.entry(n.to_string()).or_default().push(s.clone());
    }
    let s = InputSchedule::new(&m, tr.control_vector(&m), &map).unwrap();
    let o = SimOptions {
        dt: 0.01,
        duration: 8.0,
        integrator: Integrator::Rk4,
        output_every: 1,
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    };
    let tel = simulate_with(&m, &env, &s, &tr.state, &o).unwrap();
    let t = tel.get("t").unwrap();
    let (v, p, q, r, ad) = (
        tel.get("airspeed").unwrap(),
        tel.get("p").unwrap(),
        tel.get("q").unwrap(),
        tel.get("r").unwrap(),
        tel.get("alpha_dot").unwrap(),
    );
    let (b, c) = (10.9, 1.5);
    let mut mx = vec![0.0f64; 4];
    for i in 0..t.len() {
        let k = 1.0 / (2.0 * v[i]);
        mx[0] = mx[0].max((p[i] * b * k).abs());
        mx[1] = mx[1].max((q[i] * c * k).abs());
        mx[2] = mx[2].max((r[i] * b * k).abs());
        mx[3] = mx[3].max((ad[i] * c * k).abs());
    }
    (tel, mx)
}

#[test]
fn rc_c1_normal_flight_is_unchanged_by_the_clamp() {
    let scenarios: [(&str, Vec<(&str, Signal)>); 2] = [
        (
            "doublet/pulse (sim_api)",
            vec![
                (
                    "elevator",
                    Signal::Doublet {
                        t0: 1.0,
                        width: 0.5,
                        amplitude: 0.02,
                    },
                ),
                (
                    "aileron",
                    Signal::Pulse {
                        t0: 2.0,
                        width: 0.5,
                        amplitude: 0.02,
                    },
                ),
            ],
        ),
        (
            "full aileron roll + pull",
            vec![
                (
                    "aileron",
                    Signal::Pulse {
                        t0: 0.5,
                        width: 1.5,
                        amplitude: -0.35,
                    },
                ),
                (
                    "elevator",
                    Signal::Pulse {
                        t0: 0.5,
                        width: 2.0,
                        amplitude: -0.1,
                    },
                ),
            ],
        ),
    ];
    for (name, sig) in scenarios {
        let (a, mx) = run(&with_rate_max(DEFAULT_NONDIM_RATE_MAX), &sig);
        let (b, _) = run(&with_rate_max(1e12), &sig);
        assert_eq!(a.channels.len(), b.channels.len());
        let mut identical = true;
        for (ca, cb) in a.channels.iter().zip(&b.channels) {
            for (x, y) in ca.data.iter().zip(&cb.data) {
                if x.to_bits() != y.to_bits() {
                    identical = false;
                }
            }
        }
        println!(
            "RC-C1 {name}: max |p̂| {:.4}, |q̂| {:.4}, |r̂| {:.4}, |α̇̂| {:.4}; identical with/without clamp: {identical}; \
             clamp flag set: {}",
            mx[0],
            mx[1],
            mx[2],
            mx[3],
            a.any_flags & flags::NONDIM_RATE_CLAMPED != 0
        );
        assert!(identical, "{name}: clamp changed a normal-flight result");
        assert_eq!(a.any_flags & flags::NONDIM_RATE_CLAMPED, 0);
        assert!(mx.iter().all(|v| *v < 0.25), "{name}: {mx:?}");
    }
}

/// Verifier's own bound on |(CL, CD, CY)| for the GA data with every input clamped.
fn ga_cmax(rmax: f64) -> f64 {
    let s = ga_spec();
    let d = s
        .elements
        .iter()
        .find_map(|e| match e {
            ElementSpec::Derivatives { derivatives, .. } => Some(derivatives.clone()),
            _ => None,
        })
        .unwrap();
    let amax = d.validity.alpha[0].abs().max(d.validity.alpha[1].abs());
    let bmax = d.validity.beta[0].abs().max(d.validity.beta[1].abs());
    let lim = |name: &str| {
        let c = s.controls.iter().find(|c| c.name == name).unwrap();
        c.min.unwrap().abs().max(c.max.unwrap().abs())
    };
    let mut cl_s = d.CL0.abs() + d.CL_alpha.abs() * amax;
    let mut cd = d.CD0.abs() + d.CD_alpha.abs() * amax;
    let mut cy = d.CY_beta.abs() * bmax + (d.CY_p.abs() + d.CY_r.abs()) * rmax;
    for (n, c) in &d.controls {
        cl_s += c.CL.abs() * lim(n);
        cd += c.CD.abs() * lim(n);
        cy += c.CY.abs() * lim(n);
    }
    cd += d.CD_k.abs() * cl_s * cl_s;
    let cl = cl_s + (d.CL_q.abs() + d.CL_alphadot.abs()) * rmax;
    (cl * cl + cd * cd + cy * cy).sqrt()
}

fn low_v_state(v: f64, dir: [f64; 3]) -> Vec<f64> {
    let n = (dir[0] * dir[0] + dir[1] * dir[1] + dir[2] * dir[2]).sqrt();
    vec![
        0.0,
        0.0,
        -1000.0,
        v * dir[0] / n,
        v * dir[1] / n,
        v * dir[2] / n,
        1.0,
        0.0,
        0.0,
        0.0,
        0.3,
        -0.2,
        0.25,
    ]
}

#[test]
fn rc_c2_aero_force_bounded_by_qbar_and_bounded_cutoff_jump() {
    let env = std_env();
    let rho = env.atmosphere(1000.0).density;
    let s_ref = 16.2;
    let cmax = ga_cmax(DEFAULT_NONDIM_RATE_MAX);
    let m = AircraftDynamicsModel::from_spec(with_rate_max(DEFAULT_NONDIM_RATE_MAX)).unwrap();
    let m_unclamped = AircraftDynamicsModel::from_spec(with_rate_max(1e12)).unwrap();
    // effective controls: elevator, aileron, rudder at mid-range values; throttle 0 (no thrust)
    let u = [0.1, -0.05, 0.08, 0.0];
    let vmin = aeroforge_dynamics::element::V_MIN_AERO;
    let mut worst_ratio: f64 = 0.0;
    for dir in [[1.0, 0.0, 0.2], [-0.3, 0.1, 1.0], [0.2, -0.9, 0.1]] {
        for v in [1.0, 0.1, 0.01, 0.002, vmin * 1.001] {
            let x = low_v_state(v, dir);
            let ev = m.evaluate(&env, 0.0, &x, &u);
            let f = ev.force_b.norm();
            let bound = 0.5 * rho * v * v * s_ref * cmax;
            worst_ratio = worst_ratio.max(f / bound);
            assert!(
                f <= bound * (1.0 + 1e-12),
                "V = {v}, dir {dir:?}: |F| = {f:.3e} > {bound:.3e}"
            );
            if v < 0.01 {
                let fu = m_unclamped.evaluate(&env, 0.0, &x, &u).force_b.norm();
                println!(
                    "RC-C2: V = {v:.4e}, dir {dir:?}: |F| = {f:.3e} N (bound {bound:.3e}); unclamped model {fu:.3e} N; \
                     flags {:#x}",
                    ev.flags
                );
            }
        }
        let below = m
            .evaluate(&env, 0.0, &low_v_state(vmin * 0.999, dir), &u)
            .force_b
            .norm();
        let above = m
            .evaluate(&env, 0.0, &low_v_state(vmin * 1.001, dir), &u)
            .force_b
            .norm();
        let jump_bound = 0.5 * rho * (vmin * 1.001f64).powi(2) * s_ref * cmax;
        println!(
            "RC-C2: cutoff jump {:.3e} N (bound {jump_bound:.3e} N)",
            (above - below).abs()
        );
        assert_eq!(below, 0.0);
        assert!((above - below).abs() <= jump_bound);
    }
    println!("RC-C2: C_max = {cmax:.4}; max |F|/(q̄S C_max) = {worst_ratio:.3}");
}

#[test]
fn rc_c3_contract_field_is_optional_and_validated() {
    let v: Validity =
        serde_json::from_str(r#"{"alpha": [-0.2, 0.3], "beta": [-0.3, 0.3], "mach": [0.0, 0.5]}"#)
            .unwrap();
    assert_eq!(v.nondim_rate_max, 0.5);
    let v: Validity = serde_json::from_str(
        r#"{"alpha": [-0.2, 0.3], "beta": [-0.3, 0.3], "mach": [0.0, 0.5], "nondim_rate_max": 0.3}"#,
    )
    .unwrap();
    assert_eq!(v.nondim_rate_max, 0.3);
    for bad in [0.0, -0.2] {
        assert!(
            AircraftDynamicsModel::from_spec(with_rate_max(bad)).is_err(),
            "{bad} accepted"
        );
    }
    // the shipped GA file (no field) builds and gets the default
    let s = ga_spec();
    let d = s
        .elements
        .iter()
        .find_map(|e| match e {
            ElementSpec::Derivatives { derivatives, .. } => Some(derivatives.validity),
            _ => None,
        })
        .unwrap();
    assert_eq!(d.nondim_rate_max, DEFAULT_NONDIM_RATE_MAX);
    // informative: a misspelt key is not rejected
    let typo: std::result::Result<Validity, _> = serde_json::from_str(
        r#"{"alpha": [-0.2, 0.3], "beta": [-0.3, 0.3], "mach": [0.0, 0.5], "nondim_rate_mx": 0.1}"#,
    );
    println!(
        "RC-C3: validity with a misspelt 'nondim_rate_mx' parses: {} (value used: {:?})",
        typo.is_ok(),
        typo.map(|v| v.nondim_rate_max).ok()
    );
}
