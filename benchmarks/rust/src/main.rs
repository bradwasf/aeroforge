//! `aeroforge-bench` — kernel throughput probes driven by the Python harness in `benchmarks/`.
//!
//! Each invocation runs one kernel and prints exactly one JSON object on stdout:
//! `{"kernel", "size", "threads", "iters", "elapsed_s", "setup_s", "rate_per_s", "rate_unit",
//!   "checksum"}`. `elapsed_s` covers the timed loop only (not process start-up or setup);
//! the harness separately measures whole-process wall time, CPU time and peak RSS.
//!
//! Kernels (all `f64`, SI units, see `docs/conventions.md`):
//! * `rk4`     — classical RK4 (`step_fixed`) on `size/2` decoupled harmonic oscillators
//!   (`x'' = −ω_i² x`, state dimension `size`); `iters` steps of `h = 1e-3 s`. Rate: steps/s.
//! * `dopri5`  — adaptive Dormand–Prince 5(4) on the same system over `iters` seconds of
//!   simulated time (`rtol = 1e-8`, `atol = 1e-10`). Rate: RHS evaluations/s.
//! * `quat`    — quaternion kinematics `q̇ = ½ q ⊗ [0, ω_b]` with a time-varying body rate,
//!   RK4 step + renormalisation per step, `iters` steps of 1e-3 s. Rate: steps/s.
//! * `grid`    — 4-D multilinear `GridInterp::eval` on a `size⁴` table (an aero table shape:
//!   e.g. α × β × Mach × altitude), `iters` pseudo-random in-domain queries. Rate: evals/s.
//! * `gridmem` — build a 3-D `GridInterp` holding ≈`size` values (`⌈size^{1/3}⌉³`), then
//!   `iters` evaluations. Used for memory-vs-table-size fits; rate: evals/s.
//!
//! `--threads T` runs `T` independent copies of the kernel concurrently with `std::thread`
//! (each copy does the full `iters`); the rate is aggregated over all copies. There is no
//! parallel product code on main yet, so this measures how independent kernel instances (the
//! Monte Carlo / process-pool pattern) scale on the host — not Rayon.
//!
//! This binary is a measurement tool: it panics with a message on invalid arguments.
#![allow(clippy::cast_precision_loss)]

use aeroforge_core::Vec3;
use aeroforge_core::integrate::{
    Dopri5, Dopri5Options, FixedMethod, FixedWorkspace, OdeSystem, step_fixed,
};
use aeroforge_core::interp::{Extrapolation, GridInterp};
use aeroforge_core::rotation::{normalize_quat, quat_derivative};
use std::hint::black_box;
use std::ops::ControlFlow;
use std::time::Instant;

/// `size/2` decoupled oscillators; ω_i = 1 + i/n rad/s.
struct Oscillators {
    n: usize,
}

impl OdeSystem for Oscillators {
    fn dim(&self) -> usize {
        self.n
    }
    fn rhs(&self, _t: f64, x: &[f64], dxdt: &mut [f64]) {
        let m = self.n / 2;
        for i in 0..m {
            let w = 1.0 + i as f64 / m as f64;
            dxdt[2 * i] = x[2 * i + 1];
            dxdt[2 * i + 1] = -w * w * x[2 * i];
        }
    }
}

/// Quaternion kinematics with a smooth time-varying body rate (rad/s).
struct QuatKin;

impl OdeSystem for QuatKin {
    fn dim(&self) -> usize {
        4
    }
    fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]) {
        let w = Vec3::new(0.3 * (0.5 * t).sin(), 0.2, -0.1 * (0.2 * t).cos());
        let d = quat_derivative([x[0], x[1], x[2], x[3]], w);
        dxdt.copy_from_slice(&d);
    }
}

/// Deterministic 64-bit LCG (Knuth MMIX constants) mapped to [0, 1); avoids an RNG dependency.
struct Lcg(u64);

impl Lcg {
    fn next_unit(&mut self) -> f64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        (self.0 >> 11) as f64 / (1u64 << 53) as f64
    }
}

fn axis(n: usize) -> Vec<f64> {
    (0..n).map(|i| i as f64 / (n - 1) as f64).collect()
}

fn build_grid(ndim: usize, per_axis: usize) -> GridInterp {
    let axes: Vec<Vec<f64>> = (0..ndim).map(|_| axis(per_axis)).collect();
    let total = per_axis.pow(ndim as u32);
    let values: Vec<f64> = (0..total)
        .map(|i| ((i % 1013) as f64 * 1e-3).sin())
        .collect();
    GridInterp::new(axes, values, Extrapolation::Clamp).expect("valid grid")
}

struct Outcome {
    iters_done: f64,
    unit: &'static str,
    checksum: f64,
}

fn run_rk4(size: usize, iters: usize) -> Outcome {
    let sys = Oscillators { n: size };
    let mut ws = FixedWorkspace::new(size);
    let mut x = vec![1.0; size];
    let h = 1e-3;
    for i in 0..iters {
        step_fixed(&sys, FixedMethod::Rk4, i as f64 * h, &mut x, h, &mut ws).expect("rk4 step");
    }
    Outcome {
        iters_done: iters as f64,
        unit: "steps/s",
        checksum: black_box(x.iter().sum()),
    }
}

fn run_dopri5(size: usize, iters: usize) -> Outcome {
    let sys = Oscillators { n: size };
    let opts = Dopri5Options {
        rtol: 1e-8,
        atol: 1e-10,
        max_steps: usize::MAX,
        ..Dopri5Options::default()
    };
    let mut ig = Dopri5::new(size, opts).expect("dopri5 options");
    let x0 = vec![1.0; size];
    let mut out = vec![0.0; size];
    let stats = ig
        .integrate(&sys, 0.0, &x0, iters as f64, &mut out, |_| {
            ControlFlow::Continue(())
        })
        .expect("dopri5 integrate");
    Outcome {
        iters_done: stats.n_rhs as f64,
        unit: "rhs_evals/s",
        checksum: black_box(out.iter().sum()),
    }
}

fn run_quat(iters: usize) -> Outcome {
    let sys = QuatKin;
    let mut ws = FixedWorkspace::new(4);
    let mut q = [1.0, 0.0, 0.0, 0.0];
    let h = 1e-3;
    for i in 0..iters {
        step_fixed(&sys, FixedMethod::Rk4, i as f64 * h, &mut q, h, &mut ws).expect("quat step");
        normalize_quat(&mut q).expect("normalise");
    }
    Outcome {
        iters_done: iters as f64,
        unit: "steps/s",
        checksum: black_box(q.iter().sum()),
    }
}

fn run_grid_eval(g: &GridInterp, seed: u64, iters: usize) -> Outcome {
    let nd = g.ndim();
    let mut rng = Lcg(seed);
    let mut q = vec![0.0; nd];
    let mut acc = 0.0;
    for _ in 0..iters {
        for c in q.iter_mut() {
            *c = rng.next_unit();
        }
        acc += g.eval(&q).expect("grid eval");
    }
    Outcome {
        iters_done: iters as f64,
        unit: "evals/s",
        checksum: black_box(acc),
    }
}

struct Args {
    kernel: String,
    size: usize,
    iters: usize,
    threads: usize,
}

fn parse_args() -> Args {
    let mut a = Args {
        kernel: String::new(),
        size: 0,
        iters: 0,
        threads: 1,
    };
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let mut i = 0;
    while i < argv.len() {
        let key = argv[i].as_str();
        let val = || {
            argv.get(i + 1)
                .unwrap_or_else(|| panic!("missing value for {key}"))
                .parse::<usize>()
                .unwrap_or_else(|e| panic!("bad value for {key}: {e}"))
        };
        match key {
            "--size" => a.size = val(),
            "--iters" => a.iters = val(),
            "--threads" => a.threads = val(),
            k if !k.starts_with("--") && a.kernel.is_empty() => {
                a.kernel = k.to_string();
                i += 1;
                continue;
            }
            other => panic!("unknown argument {other}"),
        }
        i += 2;
    }
    assert!(a.threads >= 1, "--threads must be >= 1");
    assert!(a.iters >= 1, "--iters must be >= 1");
    a
}

fn main() {
    let a = parse_args();
    let setup_start = Instant::now();
    // Shared read-only tables are built once (setup), then evaluated by every thread.
    let grid = match a.kernel.as_str() {
        "grid" => {
            assert!(a.size >= 2, "grid: --size (points per axis) must be >= 2");
            Some(build_grid(4, a.size))
        }
        "gridmem" => {
            assert!(a.size >= 8, "gridmem: --size (total values) must be >= 8");
            let per_axis = ((a.size as f64).cbrt().ceil() as usize).max(2);
            Some(build_grid(3, per_axis))
        }
        "rk4" | "dopri5" => {
            assert!(
                a.size >= 2 && a.size % 2 == 0,
                "{}: --size (state dimension) must be even and >= 2",
                a.kernel
            );
            None
        }
        "quat" => None,
        k => panic!("unknown kernel {k:?} (rk4|dopri5|quat|grid|gridmem)"),
    };
    let setup_s = setup_start.elapsed().as_secs_f64();
    let values_held = grid.as_ref().map_or(0, |g| g.values().len());

    let start = Instant::now();
    let outcomes: Vec<Outcome> = std::thread::scope(|s| {
        let handles: Vec<_> = (0..a.threads)
            .map(|tid| {
                let (kernel, grid) = (a.kernel.as_str(), grid.as_ref());
                let (size, iters) = (a.size, a.iters);
                s.spawn(move || match kernel {
                    "rk4" => run_rk4(size, iters),
                    "dopri5" => run_dopri5(size, iters),
                    "quat" => run_quat(iters),
                    _ => run_grid_eval(grid.expect("grid built"), 0x5eed + tid as u64, iters),
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|h| h.join().expect("worker thread"))
            .collect()
    });
    let elapsed_s = start.elapsed().as_secs_f64();
    let total: f64 = outcomes.iter().map(|o| o.iters_done).sum();
    let checksum: f64 = outcomes.iter().map(|o| o.checksum).sum();
    let out = serde_json::json!({
        "kernel": a.kernel,
        "size": a.size,
        "threads": a.threads,
        "iters": a.iters,
        "values_held": values_held,
        "setup_s": setup_s,
        "elapsed_s": elapsed_s,
        "work_units": total,
        "rate_per_s": total / elapsed_s,
        "rate_unit": outcomes[0].unit,
        "checksum": checksum,
    });
    println!("{out}");
}
