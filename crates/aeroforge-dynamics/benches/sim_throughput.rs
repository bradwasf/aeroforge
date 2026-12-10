//! Simulation throughput benchmark: simulated seconds per wall-clock second.
//!
//! Run: `cargo bench -p aeroforge-dynamics --bench sim_throughput`.
//! Model: AF-ACADEMIC-GA1 (fictional academic aircraft), 13 rigid-body + 4 lagged actuator
//! states = 17 states, RK4, dt = 0.01 s, elevator doublet + aileron 3-2-1-1 inputs, from trim.
//! Cases: derivative aero element; contract aero table (30×11×3 base grid + control tables +
//! damping) sampled from the same derivatives; each with telemetry recorded every step and with
//! recording off (only initial/final samples). Median of 5 repetitions is reported.
use aeroforge_dynamics::aero::{
    AeroTable, BaseAxes, BaseBlock, ControlAxes, ControlBlock, DampingAxes, DampingBlock,
    ReferenceGeometry, Validity,
};
use aeroforge_dynamics::model::{ElementSpec, ModelSpec};
use aeroforge_dynamics::sim::{InputSchedule, Signal, SimOptions, simulate_with};
use aeroforge_dynamics::{AircraftDynamicsModel, Integrator, StandardEnvironment, TrimSpec, trim};
use std::collections::BTreeMap;
use std::time::Instant;

fn linspace(a: f64, b: f64, n: usize) -> Vec<f64> {
    (0..n)
        .map(|i| a + (b - a) * i as f64 / (n - 1) as f64)
        .collect()
}

fn table() -> AeroTable {
    let (alpha, beta, mach) = (
        linspace(-0.2, 0.35, 30),
        linspace(-0.4, 0.4, 11),
        vec![0.0, 0.2, 0.4],
    );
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
                let cl = 0.25 + 4.6 * a;
                b.CL.push(cl);
                b.CD.push(0.03 + 0.055 * cl * cl);
                b.CY.push(-0.31 * bb);
                b.Cl.push(-0.09 * bb);
                b.Cm.push(0.04 - 0.9 * a);
                b.Cn.push(0.065 * bb);
            }
        }
    }
    let delta = linspace(-0.5, 0.5, 11);
    let mut controls = BTreeMap::new();
    for (name, d) in [
        ("elevator", [0.43, 0.0, 0.0, 0.0, -1.28, 0.0]),
        ("aileron", [0.0, 0.0, 0.0, -0.18, 0.0, 0.005]),
        ("rudder", [0.0, 0.0, 0.19, 0.015, 0.0, -0.066]),
    ] {
        let mut c = ControlBlock {
            axes: ControlAxes {
                alpha: alpha.clone(),
                mach: mach.clone(),
                delta: delta.clone(),
            },
            dCL: vec![],
            dCD: vec![],
            dCY: vec![],
            dCl: vec![],
            dCm: vec![],
            dCn: vec![],
        };
        for _ in &alpha {
            for _ in &mach {
                for &x in &delta {
                    c.dCL.push(d[0] * x);
                    c.dCD.push(d[1] * x);
                    c.dCY.push(d[2] * x);
                    c.dCl.push(d[3] * x);
                    c.dCm.push(d[4] * x);
                    c.dCn.push(d[5] * x);
                }
            }
        }
        controls.insert(name.to_string(), c);
    }
    let nd = alpha.len() * mach.len();
    let k = |v: f64| Some(vec![v; nd]);
    AeroTable {
        schema: "aeroforge.aero_table/1".into(),
        reference: ReferenceGeometry {
            s: 16.2,
            b: 10.9,
            cbar: 1.5,
            moment_ref_struct: [2.4, 0.0, 0.0],
        },
        base: b,
        controls,
        damping: Some(DampingBlock {
            axes: DampingAxes { alpha, mach },
            CL_q: k(3.9),
            Cm_q: k(-12.4),
            CY_p: k(-0.04),
            Cl_p: k(-0.47),
            Cn_p: k(-0.03),
            CY_r: k(0.21),
            Cl_r: k(0.10),
            Cn_r: k(-0.099),
            CL_alphadot: k(1.7),
            Cm_alphadot: k(-5.2),
        }),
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

fn bench(label: &str, m: &AircraftDynamicsModel, record: bool) {
    let env = StandardEnvironment::default();
    let r = trim(m, &env, &TrimSpec::straight_level(50.0, 1000.0)).expect("trim");
    let mut sig = BTreeMap::new();
    sig.insert(
        "elevator".to_string(),
        vec![Signal::Doublet {
            t0: 1.0,
            width: 0.5,
            amplitude: 0.02,
        }],
    );
    sig.insert(
        "aileron".to_string(),
        vec![Signal::Multistep3211 {
            t0: 5.0,
            dt: 0.5,
            amplitude: 0.02,
        }],
    );
    let sched = InputSchedule::new(m, r.control_vector(m), &sig).unwrap();
    let duration = 600.0;
    let opts = SimOptions {
        dt: 0.01,
        duration,
        integrator: Integrator::Rk4,
        output_every: if record { 1 } else { 0 },
        renormalize_quaternion: true,
        stop_below_altitude: None,
        error_estimate: false,
    };
    let mut times = Vec::new();
    for _ in 0..5 {
        let t0 = Instant::now();
        let tel = simulate_with(m, &env, &sched, &r.state, &opts).unwrap();
        times.push(t0.elapsed().as_secs_f64());
        std::hint::black_box(tel);
    }
    times.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let med = times[2];
    println!(
        "{label:<44} states {:>2}  steps {:>6}  wall median {:>8.4} s (min {:.4}, max {:.4})  => {:>9.0} sim-s/wall-s, {:.3} µs/step",
        m.n_states(),
        (duration / 0.01) as usize,
        med,
        times[0],
        times[4],
        duration / med,
        med / (duration / 0.01) * 1e6
    );
}

fn main() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/academic_ga.json");
    let spec: ModelSpec = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let deriv = AircraftDynamicsModel::from_spec(spec.clone()).unwrap();
    let mut ts = spec;
    ts.elements[0] = ElementSpec::AeroTable {
        name: "aero".into(),
        table: Box::new(table()),
        control_map: BTreeMap::new(),
    };
    let tab = AircraftDynamicsModel::from_spec(ts).unwrap();
    println!("sim_throughput: RK4, dt = 0.01 s, 600 s simulated per run, 5 runs");
    bench("derivative aero, telemetry every step", &deriv, true);
    bench("derivative aero, no telemetry", &deriv, false);
    bench("aero table 30x11x3, telemetry every step", &tab, true);
    bench("aero table 30x11x3, no telemetry", &tab, false);
    rotor_bench();
}

/// Cost of one rotor operating point: axial flow (closed forms) vs edgewise flow (iterative
/// inflow solve, re-check resolution R2), over a sweep of descent/climb rates.
fn rotor_bench() {
    use aeroforge_dynamics::rotor::{Param, RotationSense, RotorElement, RotorSpec};
    let s = RotorSpec {
        id: "r".into(),
        hub_struct: [0.0; 3],
        axis_struct: [0.0, 0.0, 1.0],
        rotation: RotationSense::RightHanded,
        radius: 5.0,
        blades: 4,
        chord: 0.3,
        lift_slope: 5.73,
        cd0: 0.01,
        kappa: 1.15,
        twist: -0.14,
        collective: Param::Value(0.2),
        omega: Param::Value(30.0),
        polar_inertia: 0.0,
        mu_max: 0.1,
        cl_max: None,
    };
    let r = RotorElement::new(&s, &|_| unreachable!(), &aeroforge_core::Vec3::zeros()).unwrap();
    for (label, ve) in [("axial (V_x = 0)", 0.0), ("edgewise (V_x = 10 m/s)", 10.0)] {
        let n = 200_000;
        let mut times = Vec::new();
        for _ in 0..5 {
            let t0 = Instant::now();
            let mut acc = 0.0;
            for k in 0..n {
                let vc = -30.0 + 40.0 * (k % 1000) as f64 / 1000.0;
                acc += r.operating_point(1.225, 30.0, 0.2, vc, ve).thrust;
            }
            std::hint::black_box(acc);
            times.push(t0.elapsed().as_secs_f64());
        }
        times.sort_by(|a, b| a.partial_cmp(b).unwrap());
        println!(
            "rotor operating point, {label:<24} median {:.3} µs/call (V_c −30 … +10 m/s)",
            times[2] / n as f64 * 1e6
        );
    }
}
