//! Trim: steady flight conditions for a general vehicle with named controls.
//!
//! Specification (all SI): air-relative speed `V ≥ 0`, geometric altitude `h`, air-relative
//! flight-path angle `γ`, air-relative track (heading of the air-velocity vector) `χ`, and a
//! turn condition. Unknowns:
//! * the free controls (default: controls with `trim = "free"`, minus those fixed in the spec),
//! * pitch θ and roll φ,
//! * if `V > 0`: yaw relative to the air track `ψ_rel = ψ − χ` (equivalently sideslip),
//! * for a turn specified by bank angle: the turn rate `ψ̇`.
//!
//! Residuals: body accelerations `[u̇, v̇, ẇ]/g0` and `[ṗ, q̇, ṙ]` (rad/s²), plus for `V > 0`:
//! * straight flight: `φ` (wings level, default) or `β` (zero sideslip);
//! * turn: coordination `f_y/g0 = 0` (zero body lateral specific force: "ball centred"), and for a
//!   bank-specified turn `φ − φ_spec`.
//!
//! The state is built as: `q = q(φ, θ, χ + ψ_rel)`, `v_ned = V[cosγ cosχ, cosγ sinχ, −sinγ] +
//! wind`, `v_b = C_bn v_ned`, `ω_b = ψ̇·[−sinθ, sinφ cosθ, cosφ cosθ]` (3-2-1 kinematics with
//! `φ̇ = θ̇ = 0`), actuator states = trimmed control values. Turning trims are steady only in still
//! air (a constant wind rotates relative to the body).
//!
//! Solver: square systems use `aeroforge_core::roots::newton_system` (damped Newton with LM
//! fallback, central-difference Jacobian). Non-square systems (e.g. more rotors than
//! equations), and square systems where the core solver fails, use the local
//! Levenberg–Marquardt least-squares iteration below (the core solver is square-only and does
//! not return its last iterate); on failure the flags at LM's last iterate are reported, which
//! identifies conditions made infeasible by table clamping or validity limits. Controls are
//! **not** clamped during the solve; a solution outside a control's position limits is reported
//! in `saturated` and is an error unless `allow_saturation` is set.
//!
//! Robustness to the initial guess (verification report O3): the solvers are local. If the
//! solve fails from the requested α seed it is repeated from each of
//! [`FALLBACK_ALPHA_SEEDS`]; the seed that converged, the number of attempts and a warning are
//! reported in the result. If every seed fails, the error lists the seeds and the flags at the
//! first attempt's last iterate, and says that both infeasibility and a poor initial guess can
//! cause the failure. A converged trim is an equilibrium; with several equilibria, a fallback
//! seed may find a different one than the requested seed would have.
//!
//! Spec handling (D4): fixed values always win. A control may not be both listed in
//! `free_controls` and fixed in `fixed_controls` (error), and an `initial_controls` guess for a
//! control that is not free is ignored with a warning in [`TrimResult::warnings`].
use crate::environment::Environment;
use crate::error::{DynamicsError, Result};
use crate::model::{AircraftDynamicsModel, Evaluation, TrimRole};
use aeroforge_core::Vec3;
use aeroforge_core::constants::G0;
use aeroforge_core::roots::{NewtonMethod, NewtonOptions, newton_system};
use aeroforge_core::rotation::{
    body_rates_from_euler321_rates, dcm_bn, quat_from_euler321, quat_to_array,
};
use nalgebra::DVector;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Turn condition.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize, Default)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Turn {
    /// Straight flight (`ψ̇ = 0`).
    #[default]
    None,
    /// Coordinated turn with given bank (roll) angle φ (rad).
    Bank {
        /// φ (rad).
        phi: f64,
    },
    /// Coordinated turn with given turn rate ψ̇ (rad/s, positive right).
    Rate {
        /// ψ̇ (rad/s).
        psi_dot: f64,
    },
}

/// Lateral condition for straight flight with `V > 0`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum Lateral {
    /// φ = 0.
    #[default]
    WingsLevel,
    /// β = 0.
    ZeroSideslip,
}

/// Trim specification.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrimSpec {
    /// Airspeed (m/s, ≥ 0).
    pub airspeed: f64,
    /// Geometric altitude (m).
    pub altitude: f64,
    /// Air-relative flight-path angle γ (rad).
    #[serde(default)]
    pub gamma: f64,
    /// Air-relative track χ (rad from north).
    #[serde(default)]
    pub heading: f64,
    /// Turn condition.
    #[serde(default)]
    pub turn: Turn,
    /// Lateral condition (straight flight).
    #[serde(default)]
    pub lateral: Lateral,
    /// Free controls (default: controls with `trim = "free"` not listed in `fixed_controls`).
    #[serde(default)]
    pub free_controls: Option<Vec<String>>,
    /// Fixed control values (others not free stay at their default).
    #[serde(default)]
    pub fixed_controls: BTreeMap<String, f64>,
    /// Initial guesses for free controls. A guess for a control that is **not** free is
    /// ignored (the fixed or default value always wins) and reported in
    /// [`TrimResult::warnings`].
    #[serde(default)]
    pub initial_controls: BTreeMap<String, f64>,
    /// Initial guess for α (rad) used to seed θ = γ + α (default 0.05 rad if V > 0, else 0).
    /// If the solve fails from this seed it is retried from the fallback seeds
    /// [`FALLBACK_ALPHA_SEEDS`] (see module docs); the seed that converged is reported.
    #[serde(default)]
    pub initial_alpha: Option<f64>,
    /// Convergence tolerance on the scaled residual 2-norm (default 1e-10).
    #[serde(default = "tol_d")]
    pub tolerance: f64,
    /// Maximum iterations (default 100).
    #[serde(default = "iter_d")]
    pub max_iterations: usize,
    /// Accept solutions outside control position limits (default false).
    #[serde(default)]
    pub allow_saturation: bool,
}

fn tol_d() -> f64 {
    1e-10
}
fn iter_d() -> usize {
    100
}

impl TrimSpec {
    /// Straight and level flight preset.
    pub fn straight_level(airspeed: f64, altitude: f64) -> Self {
        Self {
            airspeed,
            altitude,
            gamma: 0.0,
            heading: 0.0,
            turn: Turn::None,
            lateral: Lateral::WingsLevel,
            free_controls: None,
            fixed_controls: BTreeMap::new(),
            initial_controls: BTreeMap::new(),
            initial_alpha: None,
            tolerance: tol_d(),
            max_iterations: iter_d(),
            allow_saturation: false,
        }
    }

    /// Steady climb (γ > 0) or descent (γ < 0) preset.
    pub fn climb(airspeed: f64, altitude: f64, gamma: f64) -> Self {
        Self {
            gamma,
            ..Self::straight_level(airspeed, altitude)
        }
    }

    /// Steady coordinated level turn at bank φ (rad).
    pub fn turn_bank(airspeed: f64, altitude: f64, phi: f64) -> Self {
        Self {
            turn: Turn::Bank { phi },
            ..Self::straight_level(airspeed, altitude)
        }
    }

    /// Steady coordinated level turn at rate ψ̇ (rad/s).
    pub fn turn_rate(airspeed: f64, altitude: f64, psi_dot: f64) -> Self {
        Self {
            turn: Turn::Rate { psi_dot },
            ..Self::straight_level(airspeed, altitude)
        }
    }

    /// Hover preset (V = 0).
    pub fn hover(altitude: f64) -> Self {
        Self::straight_level(0.0, altitude)
    }
}

/// Fallback α seeds (rad) tried, in order, when the solve fails from the requested seed
/// (duplicates of seeds already tried are skipped). A local solver can fail from a poor seed
/// even when the condition is feasible (verification report O3).
pub const FALLBACK_ALPHA_SEEDS: [f64; 5] = [0.05, 0.0, 0.1, -0.05, 0.2];

/// Trim result.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TrimResult {
    /// Full state (13 + actuator states).
    pub state: Vec<f64>,
    /// All control values by name (model order).
    pub controls: Vec<(String, f64)>,
    /// Airspeed (m/s).
    pub airspeed: f64,
    /// α (rad).
    pub alpha: f64,
    /// β (rad).
    pub beta: f64,
    /// Roll φ (rad).
    pub phi: f64,
    /// Pitch θ (rad).
    pub theta: f64,
    /// Yaw ψ (rad).
    pub psi: f64,
    /// Turn rate ψ̇ (rad/s).
    pub psi_dot: f64,
    /// γ (rad).
    pub gamma: f64,
    /// Load factors `[nx, ny, nz]` (g).
    pub load_factors: [f64; 3],
    /// Scaled residual 2-norm.
    pub residual_norm: f64,
    /// Residuals by name (scaled).
    pub residuals: Vec<(String, f64)>,
    /// Iterations.
    pub iterations: usize,
    /// Unknown names.
    pub unknowns: Vec<String>,
    /// Free controls outside their position limits.
    pub saturated: Vec<String>,
    /// More unknowns than residuals (solution not unique; LM picked one near the guess).
    pub underdetermined: bool,
    /// Flags at the trim point.
    pub flags: u32,
    /// Estimated error of each unknown implied by the final residual: `|J⁺ r|` (D-015).
    pub unknown_error_estimate: Vec<(String, f64)>,
    /// Sensitivity of each unknown to the tolerance: `tol·‖row_i(J⁺)‖₂`, the largest change of
    /// unknown i compatible with a residual of norm `tol` (D-015).
    pub unknown_tolerance_sensitivity: Vec<(String, f64)>,
    /// 2-norm condition number of the residual Jacobian at the solution.
    pub jacobian_condition: f64,
    /// α seed (rad) of the attempt that converged.
    #[serde(default)]
    pub initial_alpha_used: f64,
    /// Number of α seeds tried (1 = converged from the requested seed).
    #[serde(default)]
    pub seed_attempts: usize,
    /// Non-fatal notes (ignored initial guesses, fallback seeds used).
    #[serde(default)]
    pub warnings: Vec<String>,
    /// [`crate::PHYSICS_REVISION`] of the code that produced this result (R3-2), so a saved
    /// result carries the revision it is valid for. 0 when read from a result saved before the
    /// field existed (revision unknown).
    #[serde(default)]
    pub physics_revision: u32,
}

impl TrimResult {
    /// Control vector in model order.
    pub fn control_vector(&self, _model: &AircraftDynamicsModel) -> Vec<f64> {
        self.controls.iter().map(|(_, v)| *v).collect()
    }

    /// Value of a named control.
    pub fn control(&self, name: &str) -> Option<f64> {
        self.controls
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| *v)
    }
}

struct Problem<'a> {
    model: &'a AircraftDynamicsModel,
    env: &'a dyn Environment,
    spec: &'a TrimSpec,
    free: Vec<usize>,
    base: Vec<f64>,
    has_psi_rel: bool,
    has_psi_dot: bool,
    names: Vec<String>,
    res_names: Vec<String>,
}

struct Built {
    x: Vec<f64>,
    controls: Vec<f64>,
    phi: f64,
    theta: f64,
    psi: f64,
    psi_dot: f64,
}

impl Problem<'_> {
    fn build(&self, z: &[f64]) -> Built {
        let s = self.spec;
        let nf = self.free.len();
        let mut controls = self.base.clone();
        for (k, &i) in self.free.iter().enumerate() {
            controls[i] = z[k];
        }
        let theta = z[nf];
        let phi = z[nf + 1];
        let mut k = nf + 2;
        let psi_rel = if self.has_psi_rel {
            k += 1;
            z[k - 1]
        } else {
            0.0
        };
        let psi_dot = if self.has_psi_dot {
            z[k]
        } else if let Turn::Rate { psi_dot } = s.turn {
            psi_dot
        } else {
            0.0
        };
        let psi = s.heading + psi_rel;
        let q = quat_from_euler321(phi, theta, psi);
        let pos = Vec3::new(0.0, 0.0, -s.altitude);
        let (sg, cg) = s.gamma.sin_cos();
        let (sc, cc) = s.heading.sin_cos();
        let v_ned = Vec3::new(cg * cc, cg * sc, -sg) * s.airspeed + self.env.wind_ned(0.0, &pos);
        let v_b = dcm_bn(&q) * v_ned;
        let w = body_rates_from_euler321_rates(phi, theta, Vec3::new(0.0, 0.0, psi_dot));
        let mut x = vec![0.0; self.model.n_states()];
        x[2] = pos.z;
        x[3..6].copy_from_slice(v_b.as_slice());
        x[6..10].copy_from_slice(&quat_to_array(&q));
        x[10..13].copy_from_slice(w.as_slice());
        for (i, c) in self.model.controls().iter().enumerate() {
            if let Some(si) = c.state_index {
                x[si] = controls[i];
            }
        }
        Built {
            x,
            controls,
            phi,
            theta,
            psi,
            psi_dot,
        }
    }

    fn eval(&self, z: &[f64]) -> (Built, Evaluation) {
        let b = self.build(z);
        let ev = self.model.evaluate(self.env, 0.0, &b.x, &b.controls);
        (b, ev)
    }

    fn residual(&self, z: &[f64], r: &mut [f64]) {
        let (b, ev) = self.eval(z);
        let xd = ev.xdot;
        r[0] = xd[3] / G0;
        r[1] = xd[4] / G0;
        r[2] = xd[5] / G0;
        r[3] = xd[10];
        r[4] = xd[11];
        r[5] = xd[12];
        if self.spec.airspeed > 0.0 {
            match self.spec.turn {
                Turn::None => {
                    r[6] = match self.spec.lateral {
                        crate::trim::Lateral::WingsLevel => b.phi,
                        crate::trim::Lateral::ZeroSideslip => ev.beta,
                    };
                }
                Turn::Rate { .. } => r[6] = ev.specific_force_b.y / G0,
                Turn::Bank { phi } => {
                    r[6] = ev.specific_force_b.y / G0;
                    r[7] = b.phi - phi;
                }
            }
        }
    }
}

/// Trim the model. See module docs.
pub fn trim(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    spec: &TrimSpec,
) -> Result<TrimResult> {
    let bad = |m: String| Err(DynamicsError::InvalidInput(format!("trim spec: {m}")));
    if !(spec.airspeed.is_finite() && spec.airspeed >= 0.0) {
        return bad("airspeed must be finite and ≥ 0".into());
    }
    if ![spec.altitude, spec.gamma, spec.heading]
        .iter()
        .all(|v| v.is_finite())
    {
        return bad("non-finite altitude/gamma/heading".into());
    }
    if spec.tolerance.is_nan() || spec.tolerance <= 0.0 || spec.max_iterations == 0 {
        return bad("tolerance must be > 0 and max_iterations ≥ 1".into());
    }
    if spec.airspeed == 0.0 && spec.gamma != 0.0 {
        return bad("gamma is undefined at zero airspeed".into());
    }
    if spec.airspeed == 0.0 && matches!(spec.turn, Turn::Bank { .. }) {
        return bad("a bank-specified turn needs airspeed > 0".into());
    }
    let mut base = model.default_controls();
    for (k, v) in &spec.fixed_controls {
        base[model.control_index(k)?] = *v;
    }
    let free: Vec<usize> = match &spec.free_controls {
        Some(list) => list
            .iter()
            .map(|n| model.control_index(n))
            .collect::<Result<_>>()?,
        None => model
            .controls()
            .iter()
            .enumerate()
            .filter(|(_, c)| {
                c.spec.trim == TrimRole::Free && !spec.fixed_controls.contains_key(&c.spec.name)
            })
            .map(|(i, _)| i)
            .collect(),
    };
    for name in spec.fixed_controls.keys() {
        if free.contains(&model.control_index(name)?) {
            return bad(format!(
                "control '{name}' is both listed in free_controls and fixed in fixed_controls"
            ));
        }
    }
    let mut warnings = Vec::new();
    // D4: initial guesses only seed free controls; fixed/default values always win.
    for (k, v) in &spec.initial_controls {
        let i = model.control_index(k)?;
        if !v.is_finite() {
            return bad(format!("initial guess for '{k}' is not finite"));
        }
        if free.contains(&i) {
            base[i] = *v;
        } else {
            warnings.push(format!(
                "initial guess {v} for '{k}' ignored: the control is not free (held at {})",
                base[i]
            ));
        }
    }
    let moving = spec.airspeed > 0.0;
    let has_psi_dot = matches!(spec.turn, Turn::Bank { .. });
    let mut names: Vec<String> = free
        .iter()
        .map(|&i| model.controls()[i].spec.name.clone())
        .collect();
    names.push("theta".into());
    names.push("phi".into());
    if moving {
        names.push("psi_rel".into());
    }
    if has_psi_dot {
        names.push("psi_dot".into());
    }
    let mut res_names: Vec<String> = ["udot/g0", "vdot/g0", "wdot/g0", "pdot", "qdot", "rdot"]
        .iter()
        .map(|s| s.to_string())
        .collect();
    if moving {
        match spec.turn {
            Turn::None => res_names.push(match spec.lateral {
                Lateral::WingsLevel => "phi".into(),
                Lateral::ZeroSideslip => "beta".into(),
            }),
            Turn::Rate { .. } => res_names.push("f_y/g0".into()),
            Turn::Bank { .. } => {
                res_names.push("f_y/g0".into());
                res_names.push("phi - phi_spec".into());
            }
        }
    }
    let p = Problem {
        model,
        env,
        spec,
        free: free.clone(),
        base: base.clone(),
        has_psi_rel: moving,
        has_psi_dot,
        names: names.clone(),
        res_names: res_names.clone(),
    };
    // initial guess (θ seed from the α seed; retried from FALLBACK_ALPHA_SEEDS on failure)
    let alpha_req = spec
        .initial_alpha
        .unwrap_or(if moving { 0.05 } else { 0.0 });
    if !alpha_req.is_finite() {
        return bad("initial_alpha must be finite".into());
    }
    let z0_for = |alpha0: f64| -> Vec<f64> {
        let mut z0: Vec<f64> = free.iter().map(|&i| base[i]).collect();
        z0.push(spec.gamma + alpha0);
        let phi0 = match spec.turn {
            Turn::Bank { phi } => phi,
            Turn::Rate { psi_dot } => (spec.airspeed * psi_dot / G0).atan(),
            Turn::None => 0.0,
        };
        z0.push(phi0);
        if moving {
            z0.push(0.0);
        }
        if let Turn::Bank { phi } = spec.turn {
            z0.push(G0 * phi.tan() / spec.airspeed);
        }
        z0
    };
    let n = names.len();
    let m = res_names.len();
    let f = |z: &[f64], r: &mut [f64]| p.residual(z, r);
    // Square systems: core damped Newton first; on failure (or non-square) the local LM, whose
    // last iterate is used to explain a failure (e.g. table clamping makes trim infeasible).
    let solve = |z0: &[f64]| -> std::result::Result<(Vec<f64>, usize), LmFailure> {
        if n == m {
            let opts = NewtonOptions {
                method: NewtonMethod::DampedNewton,
                ftol: spec.tolerance,
                max_iter: spec.max_iterations,
            };
            if let Ok(r) = newton_system(f, z0, &opts) {
                return Ok((r.x, r.iterations));
            }
        }
        levenberg_marquardt(
            |z: &[f64], r: &mut [f64]| p.residual(z, r),
            z0,
            m,
            spec.tolerance,
            spec.max_iterations,
        )
    };
    let mut seeds = vec![alpha_req];
    for a in FALLBACK_ALPHA_SEEDS {
        if !seeds.iter().any(|s| (s - a).abs() < 1e-12) {
            seeds.push(a);
        }
    }
    let mut first_failure: Option<LmFailure> = None;
    let mut solved = None;
    for (k, &a0) in seeds.iter().enumerate() {
        match solve(&z0_for(a0)) {
            Ok(v) => {
                solved = Some((v, a0, k + 1));
                break;
            }
            Err(fail) => {
                if first_failure.is_none() {
                    first_failure = Some(fail);
                }
            }
        }
    }
    let ((z, iterations), alpha_used, attempts) = match solved {
        Some(s) => s,
        None => {
            let fail = first_failure.expect("at least one seed tried");
            let (_, ev) = p.eval(&fail.x);
            let names = crate::sim::flag_names(ev.flags);
            let solver = if n == m {
                "damped Newton and Levenberg–Marquardt"
            } else {
                "Levenberg–Marquardt"
            };
            let seed_list: Vec<String> = seeds.iter().map(|a| format!("{a}")).collect();
            return Err(DynamicsError::TrimFailed {
                reason: format!(
                    "{solver} did not converge from any of {} α seeds [{}] rad (first attempt: \
                     {}); flags at the first attempt's last iterate: [{}]{}",
                    seeds.len(),
                    seed_list.join(", "),
                    fail.why,
                    names.join(", "),
                    if names.is_empty() {
                        " — the condition may be infeasible, or the initial guesses for the \
                         controls (initial_controls) may be too far from the solution"
                    } else {
                        " — these limits were active at that iterate: a clamped table or validity \
                         limit can make the condition infeasible, but the local solver can also \
                         stop there from poor initial guesses (initial_controls)"
                    }
                ),
                residual: fail.residual,
                iterations: fail.iterations,
            });
        }
    };
    if attempts > 1 {
        warnings.push(format!(
            "converged from fallback α seed {alpha_used} rad after {} failed seed(s) starting \
             with the requested {alpha_req} rad; check that this is the intended equilibrium",
            attempts - 1
        ));
    }
    let mut r = vec![0.0; m];
    p.residual(&z, &mut r);
    let rn = DVector::from_vec(r.clone()).norm();
    if rn.is_nan() || rn > spec.tolerance {
        return Err(DynamicsError::TrimFailed {
            reason: "residual above tolerance".into(),
            residual: rn,
            iterations,
        });
    }
    let (b, ev) = p.eval(&z);
    let mut saturated = Vec::new();
    for &i in &free {
        let c = &model.controls()[i];
        let v = b.controls[i];
        if v < c.min || v > c.max {
            saturated.push(c.spec.name.clone());
        }
    }
    if !saturated.is_empty() && !spec.allow_saturation {
        let detail: Vec<String> = saturated
            .iter()
            .map(|n| {
                let i = model.control_index(n).unwrap_or(0);
                let c = &model.controls()[i];
                format!("{n} = {} outside [{}, {}]", b.controls[i], c.min, c.max)
            })
            .collect();
        return Err(DynamicsError::TrimFailed {
            reason: format!("control saturation: {}", detail.join("; ")),
            residual: rn,
            iterations,
        });
    }
    let v_air_ned =
        aeroforge_core::rotation::dcm_nb(&quat_from_euler321(b.phi, b.theta, b.psi)) * ev.v_rel_b;
    let gamma = if ev.airspeed > 0.0 {
        (-v_air_ned.z / ev.airspeed).clamp(-1.0, 1.0).asin()
    } else {
        0.0
    };
    let n_f = ev.load_factors();
    // Error estimate (D-015): J⁺ via SVD of the central-difference Jacobian at the solution.
    let jac =
        aeroforge_core::numdiff::jacobian(|z: &[f64], out: &mut [f64]| p.residual(z, out), &z, m);
    let svd = jac.clone().svd(true, true);
    let smax = svd.singular_values.max();
    let smin = svd.singular_values.min();
    let pinv = svd
        .pseudo_inverse(1e-14 * smax)
        .unwrap_or_else(|_| nalgebra::DMatrix::zeros(n, m));
    let dz = &pinv * DVector::from_column_slice(&r);
    let unknown_error_estimate = p
        .names
        .iter()
        .cloned()
        .zip(dz.iter().map(|v| v.abs()))
        .collect();
    let unknown_tolerance_sensitivity = p
        .names
        .iter()
        .cloned()
        .zip((0..n).map(|i| spec.tolerance * pinv.row(i).norm()))
        .collect();
    Ok(TrimResult {
        state: b.x,
        controls: model
            .controls()
            .iter()
            .zip(b.controls.iter())
            .map(|(c, v)| (c.spec.name.clone(), *v))
            .collect(),
        airspeed: ev.airspeed,
        alpha: ev.alpha,
        beta: ev.beta,
        phi: b.phi,
        theta: b.theta,
        psi: b.psi,
        psi_dot: b.psi_dot,
        gamma,
        load_factors: [n_f.x, n_f.y, n_f.z],
        residual_norm: rn,
        residuals: p.res_names.iter().cloned().zip(r).collect(),
        iterations,
        unknowns: p.names.clone(),
        saturated,
        underdetermined: n > m,
        flags: ev.flags,
        unknown_error_estimate,
        unknown_tolerance_sensitivity,
        jacobian_condition: if smin > 0.0 {
            smax / smin
        } else {
            f64::INFINITY
        },
        initial_alpha_used: alpha_used,
        seed_attempts: attempts,
        warnings,
        physics_revision: crate::PHYSICS_REVISION,
    })
}

/// Levenberg–Marquardt least squares for `m` residuals in `n = x0.len()` unknowns:
/// `(JᵀJ + μ diag(JᵀJ) + μ·1e-12 I) δ = −Jᵀr` with central-difference `J`
/// (`aeroforge_core::numdiff::jacobian`), `μ ← μ/3` on success and `μ ← 4μ` on failure
/// (Nielsen-style simple schedule). Stops when `‖r‖₂ ≤ tol`.
struct LmFailure {
    x: Vec<f64>,
    residual: f64,
    iterations: usize,
    why: &'static str,
}

fn levenberg_marquardt<F: Fn(&[f64], &mut [f64])>(
    f: F,
    x0: &[f64],
    m: usize,
    tol: f64,
    max_iter: usize,
) -> std::result::Result<(Vec<f64>, usize), LmFailure> {
    let n = x0.len();
    let mut x = x0.to_vec();
    let mut r = vec![0.0; m];
    f(&x, &mut r);
    let mut rn = DVector::from_column_slice(&r).norm();
    let mut mu = 1e-3;
    let mut xt = vec![0.0; n];
    let mut rt = vec![0.0; m];
    for it in 0..max_iter {
        if rn <= tol {
            return Ok((x, it));
        }
        let j = aeroforge_core::numdiff::jacobian(&f, &x, m);
        let rv = DVector::from_column_slice(&r);
        let jtj = j.transpose() * &j;
        let g = j.transpose() * rv;
        let mut improved = false;
        for _ in 0..30 {
            let mut a = jtj.clone();
            for i in 0..n {
                a[(i, i)] += mu * jtj[(i, i)] + mu * 1e-12 + 1e-300;
            }
            let delta = match a.clone().cholesky() {
                Some(c) => c.solve(&(-&g)),
                None => {
                    mu *= 4.0;
                    continue;
                }
            };
            for i in 0..n {
                xt[i] = x[i] + delta[i];
            }
            f(&xt, &mut rt);
            let rnt = DVector::from_column_slice(&rt).norm();
            if rnt.is_finite() && rnt < rn {
                x.copy_from_slice(&xt);
                r.copy_from_slice(&rt);
                rn = rnt;
                mu = (mu / 3.0).max(1e-15);
                improved = true;
                break;
            }
            mu *= 4.0;
        }
        if !improved {
            return Err(LmFailure {
                x,
                residual: rn,
                iterations: it,
                why: "no step reduces the residual",
            });
        }
    }
    if rn <= tol {
        Ok((x, max_iter))
    } else {
        Err(LmFailure {
            x,
            residual: rn,
            iterations: max_iter,
            why: "maximum iterations reached",
        })
    }
}
