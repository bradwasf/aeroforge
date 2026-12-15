//! Linearisation about a trim point and modal analysis.
//!
//! **Quaternion → Euler reduction.** The 13-state quaternion model has a redundant attitude
//! coordinate (unit-norm constraint), which would give a spurious zero eigenvalue and a
//! non-minimal realisation. We therefore linearise a 12-state representation
//! `x_e = [pN, pE, pD, (u, v, w) | (V, α, β), φ, θ, ψ, p, q, r]` (+ lagged actuator states if
//! requested). A perturbed `x_e` is mapped to the 13-state vector with
//! `q = q(φ, θ, ψ)` (3-2-1, exactly unit), the full nonlinear right-hand side is evaluated, and
//! its derivative is mapped back with the 3-2-1 kinematics
//! `φ̇ = p + tanθ(q sinφ + r cosφ)`, `θ̇ = q cosφ − r sinφ`, `ψ̇ = (q sinφ + r cosφ)/cosθ`
//! (Stevens, Lewis & Johnson 2016, ch. 1). Singular at θ = ±90° (reported as an error).
//!
//! Wind-axis velocity form: `u_r = V cosα cosβ`, `v_r = V sinβ`, `w_r = V sinα cosβ` (air-
//! relative, plus wind), and `V̇ = v_r·v̇_r/V`, `α̇ = (u_r ẇ_r − w_r u̇_r)/(u_r² + w_r²)`,
//! `β̇ = (V v̇_r − v_r V̇)/(V² cos β)` with `v̇_r` from the model evaluation (constant wind).
//!
//! Jacobians by central differences with step `h_j = ε_rel·max(|x_j|, scale_j)`.
//! Heading uses an analytic column when gravity and wind have no horizontal
//! component at the linearisation point (rotation about NED down).
//! Body velocities share the trim airspeed scale (at least 1 m/s), pD uses
//! the environment's altitude scale (m), and other coordinates use one.
//! Default
//! `ε_rel = ε^{1/3}` (core numdiff rationale). Inputs are the control *positions* (actuators
//! bypassed) unless `include_actuators`, in which case inputs are commands and the lagged
//! actuator states are appended.
//!
//! Outputs `y = [V, α, β, φ, θ, ψ, p, q, r, h, γ, nx, ny, nz]`.
use crate::environment::Environment;
use crate::error::{DynamicsError, Result};
use crate::model::{AircraftDynamicsModel, MAX_CONTROLS, N_RIGID};
use crate::trim::TrimResult;
use aeroforge_core::Vec3;
use aeroforge_core::rotation::{
    euler321_from_quat, euler321_rates, quat_from_euler321, quat_to_array,
};
use nalgebra::{Complex, DMatrix, Quaternion, UnitQuaternion};
use serde::{Deserialize, Serialize};

/// Velocity coordinates of the 12-state representation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum VelocityStates {
    /// Body components `u, v, w` (inertial velocity).
    #[default]
    Body,
    /// Airspeed, angle of attack, sideslip `V, α, β`.
    Wind,
}

/// Linearisation options.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LinearizeOptions {
    /// Velocity coordinates.
    #[serde(default)]
    pub velocity: VelocityStates,
    /// Include lagged actuator states, inputs = commands.
    #[serde(default)]
    pub include_actuators: bool,
    /// Relative FD step ε_rel (default ε^{1/3} ≈ 6.06e-6).
    #[serde(default = "step_d")]
    pub step: f64,
    /// Repeat the Jacobians with steps ×10 and ÷10 and report the variation as the numerical
    /// error estimate. Default true.
    #[serde(default = "true_b")]
    pub step_study: bool,
}

fn true_b() -> bool {
    true
}

/// Finite-difference step study: maximum deviation of the matrices and eigenvalues
/// computed with steps `10·h` and `h/10` from those with `h`.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct StepStudy {
    /// Steps used (relative).
    pub steps: [f64; 3],
    /// max |ΔA| (absolute).
    pub a_max_abs: f64,
    /// max |ΔA| / max|A|.
    pub a_max_rel: f64,
    /// max |ΔB| (absolute).
    pub b_max_abs: f64,
    /// max |ΔB| / max|B| (0 if B = 0).
    pub b_max_rel: f64,
    /// max over eigenvalues of the distance to the nearest eigenvalue of the perturbed-step A
    /// (1/s).
    pub eigenvalue_max_abs: f64,
}

fn step_d() -> f64 {
    f64::EPSILON.cbrt()
}

impl Default for LinearizeOptions {
    fn default() -> Self {
        Self {
            velocity: VelocityStates::Body,
            include_actuators: false,
            step: step_d(),
            step_study: true,
        }
    }
}

/// Linear state-space model `ẋ = A x + B u`, `y = C x + D u` (perturbations about `x0, u0`).
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LinearModel {
    /// State matrix.
    pub a: DMatrix<f64>,
    /// Input matrix.
    pub b: DMatrix<f64>,
    /// Output matrix.
    pub c: DMatrix<f64>,
    /// Feedthrough.
    pub d: DMatrix<f64>,
    /// State names.
    pub state_names: Vec<String>,
    /// Input names.
    pub input_names: Vec<String>,
    /// Output names.
    pub output_names: Vec<String>,
    /// Operating-point state.
    pub x0: Vec<f64>,
    /// Operating-point input.
    pub u0: Vec<f64>,
    /// Operating-point output.
    pub y0: Vec<f64>,
    /// Numerical error estimate from the step study (None if not requested / for subsystems).
    pub step_study: Option<StepStudy>,
}

/// Output names.
pub const OUTPUT_NAMES: [&str; 14] = [
    "V", "alpha", "beta", "phi", "theta", "psi", "p", "q", "r", "h", "gamma", "nx", "ny", "nz",
];

struct Lin<'a> {
    model: &'a AircraftDynamicsModel,
    env: &'a dyn Environment,
    opts: LinearizeOptions,
    n: usize,
}

impl Lin<'_> {
    /// Map x_e → full state.
    fn to_full(&self, xe: &[f64], u: &[f64]) -> Result<Vec<f64>> {
        let mut x = vec![0.0; self.model.n_states()];
        x[..3].copy_from_slice(&xe[..3]);
        let (phi, theta, psi) = (xe[6], xe[7], xe[8]);
        let q = quat_from_euler321(phi, theta, psi);
        x[6..10].copy_from_slice(&quat_to_array(&q));
        x[10..13].copy_from_slice(&xe[9..12]);
        match self.opts.velocity {
            VelocityStates::Body => x[3..6].copy_from_slice(&xe[3..6]),
            VelocityStates::Wind => {
                let (v, a, b) = (xe[3], xe[4], xe[5]);
                let vr = Vec3::new(v * a.cos() * b.cos(), v * b.sin(), v * a.sin() * b.cos());
                let pos = Vec3::new(xe[0], xe[1], xe[2]);
                let wb = aeroforge_core::rotation::dcm_bn(&q) * self.env.wind_ned(0.0, &pos);
                x[3..6].copy_from_slice((vr + wb).as_slice());
            }
        }
        // actuators: from x_e tail when included; else set to positions u (unused by evaluate)
        let mut k = 12;
        for (i, c) in self.model.controls().iter().enumerate() {
            if let Some(si) = c.state_index {
                x[si] = if self.opts.include_actuators {
                    k += 1;
                    xe[k - 1]
                } else {
                    u[i]
                };
            }
        }
        Ok(x)
    }

    /// f(x_e, u) → (ẋ_e, y).
    fn f(&self, xe: &[f64], u: &[f64], xd: &mut [f64], y: &mut [f64]) -> Result<()> {
        let x = self.to_full(xe, u)?;
        let mut full = vec![0.0; self.model.n_states()];
        let ev = if self.opts.include_actuators {
            self.model.rhs(self.env, 0.0, &x, u, &mut full)
        } else {
            let e = self.model.evaluate(self.env, 0.0, &x, u);
            full[..N_RIGID].copy_from_slice(&e.xdot);
            e
        };
        xd[..3].copy_from_slice(&full[..3]);
        match self.opts.velocity {
            VelocityStates::Body => xd[3..6].copy_from_slice(&full[3..6]),
            VelocityStates::Wind => {
                let vr = ev.v_rel_b;
                let vrd = ev.v_rel_dot_b;
                let v = vr.norm();
                if v < 1e-6 {
                    return Err(DynamicsError::Linearisation(
                        "wind-axis states need airspeed > 0".into(),
                    ));
                }
                let vdot = vr.dot(&vrd) / v;
                let uw2 = vr.x * vr.x + vr.z * vr.z;
                let adot = (vr.x * vrd.z - vr.z * vrd.x) / uw2;
                let b = xe[5];
                let bdot = (v * vrd.y - vr.y * vdot) / (v * v * b.cos());
                xd[3] = vdot;
                xd[4] = adot;
                xd[5] = bdot;
            }
        }
        let (phi, theta) = (xe[6], xe[7]);
        let w = Vec3::new(xe[9], xe[10], xe[11]);
        let er = euler321_rates(phi, theta, w)
            .map_err(|e| DynamicsError::Linearisation(format!("Euler kinematics: {e}")))?;
        xd[6..9].copy_from_slice(er.as_slice());
        xd[9..12].copy_from_slice(&full[10..13]);
        let mut k = 12;
        if self.opts.include_actuators {
            for c in self.model.controls() {
                if let Some(si) = c.state_index {
                    xd[k] = full[si];
                    k += 1;
                }
            }
        }
        // outputs
        let n = ev.load_factors();
        let q = UnitQuaternion::from_quaternion(Quaternion::new(x[6], x[7], x[8], x[9]));
        let va = q * ev.v_rel_b;
        let gamma = if ev.airspeed > 0.0 {
            (-va.z / ev.airspeed).clamp(-1.0, 1.0).asin()
        } else {
            0.0
        };
        let vals = [
            ev.airspeed,
            ev.alpha,
            ev.beta,
            xe[6],
            xe[7],
            xe[8],
            xe[9],
            xe[10],
            xe[11],
            ev.altitude,
            gamma,
            n.x,
            n.y,
            n.z,
        ];
        y.copy_from_slice(&vals);
        Ok(())
    }
}

/// Linearise about a trim result (or any state `x0` with control positions `u0` via
/// [`linearize_at`]).
pub fn linearize(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    trim: &TrimResult,
    opts: &LinearizeOptions,
) -> Result<LinearModel> {
    let u0: Vec<f64> = trim.controls.iter().map(|(_, v)| *v).collect();
    linearize_at(model, env, &trim.state, &u0, opts)
}

/// Linearise about full state `x0` (13 + actuators) and control vector `u0` (positions, or
/// commands when `include_actuators`).
pub fn linearize_at(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    x0: &[f64],
    u0: &[f64],
    opts: &LinearizeOptions,
) -> Result<LinearModel> {
    if x0.len() != model.n_states() || u0.len() != model.controls().len() {
        return Err(DynamicsError::InvalidInput(
            "x0/u0 dimension mismatch".into(),
        ));
    }
    if !(opts.step > 0.0 && opts.step < 0.1) {
        return Err(DynamicsError::InvalidInput(
            "step must be in (0, 0.1)".into(),
        ));
    }
    if model.controls().len() > MAX_CONTROLS {
        return Err(DynamicsError::InvalidInput("too many controls".into()));
    }
    let n_act = if opts.include_actuators {
        model.n_states() - N_RIGID
    } else {
        0
    };
    let n = 12 + n_act;
    let lin = Lin {
        model,
        env,
        opts: *opts,
        n,
    };
    // x_e at the operating point
    let uq = UnitQuaternion::from_quaternion(Quaternion::new(x0[6], x0[7], x0[8], x0[9]));
    let (phi, theta, psi) = euler321_from_quat(&uq);
    let mut xe = vec![0.0; n];
    xe[..3].copy_from_slice(&x0[..3]);
    match opts.velocity {
        VelocityStates::Body => xe[3..6].copy_from_slice(&x0[3..6]),
        VelocityStates::Wind => {
            let ev = model.evaluate(env, 0.0, x0, u0);
            xe[3] = ev.airspeed;
            xe[4] = ev.alpha;
            xe[5] = ev.beta;
        }
    }
    xe[6] = phi;
    xe[7] = theta;
    xe[8] = psi;
    xe[9..12].copy_from_slice(&x0[10..13]);
    if opts.include_actuators {
        xe[12..].copy_from_slice(&x0[N_RIGID..]);
    }
    let mut names: Vec<String> = ["pN", "pE", "pD"].iter().map(|s| s.to_string()).collect();
    names.extend(
        match opts.velocity {
            VelocityStates::Body => ["u", "v", "w"],
            VelocityStates::Wind => ["V", "alpha", "beta"],
        }
        .iter()
        .map(|s| s.to_string()),
    );
    names.extend(
        ["phi", "theta", "psi", "p", "q", "r"]
            .iter()
            .map(|s| s.to_string()),
    );
    if opts.include_actuators {
        for c in model.controls() {
            if c.state_index.is_some() {
                names.push(format!("act_{}", c.spec.name));
            }
        }
    }
    let ny = OUTPUT_NAMES.len();
    let mut y0 = vec![0.0; ny];
    let mut xd0 = vec![0.0; n];
    lin.f(&xe, u0, &mut xd0, &mut y0)?;
    let (a, b, c, d) = jacobians(&lin, &xe, u0, &xd0, y0[0], opts.step)?;
    let step_study = if opts.step_study {
        let mut st = StepStudy {
            steps: [opts.step / 10.0, opts.step, opts.step * 10.0],
            a_max_abs: 0.0,
            a_max_rel: 0.0,
            b_max_abs: 0.0,
            b_max_rel: 0.0,
            eigenvalue_max_abs: 0.0,
        };
        let ev0 = a.clone().complex_eigenvalues();
        for h in [opts.step / 10.0, (opts.step * 10.0).min(0.09)] {
            let (a2, b2, _, _) = jacobians(&lin, &xe, u0, &xd0, y0[0], h)?;
            let da = (&a2 - &a).abs().max();
            let db = (&b2 - &b).abs().max();
            st.a_max_abs = st.a_max_abs.max(da);
            st.b_max_abs = st.b_max_abs.max(db);
            st.a_max_rel = st.a_max_rel.max(da / a.abs().max().max(f64::MIN_POSITIVE));
            if b.abs().max() > 0.0 {
                st.b_max_rel = st.b_max_rel.max(db / b.abs().max());
            }
            let ev2 = a2.complex_eigenvalues();
            for l in ev0.iter() {
                let dmin = ev2
                    .iter()
                    .map(|k| (l - k).norm())
                    .fold(f64::INFINITY, f64::min);
                st.eigenvalue_max_abs = st.eigenvalue_max_abs.max(dmin);
            }
        }
        Some(st)
    } else {
        None
    };
    Ok(LinearModel {
        a,
        b,
        c,
        d,
        state_names: names,
        input_names: model
            .controls()
            .iter()
            .map(|c| c.spec.name.clone())
            .collect(),
        output_names: OUTPUT_NAMES.iter().map(|s| s.to_string()).collect(),
        x0: xe,
        u0: u0.to_vec(),
        y0,
        step_study,
    })
}

type Mats = (DMatrix<f64>, DMatrix<f64>, DMatrix<f64>, DMatrix<f64>);

fn jacobians(
    lin: &Lin<'_>,
    xe: &[f64],
    u0: &[f64],
    xd0: &[f64],
    airspeed: f64,
    step: f64,
) -> Result<Mats> {
    let n = lin.n;
    let m = u0.len();
    let ny = OUTPUT_NAMES.len();
    let mut a = DMatrix::zeros(n, n);
    let mut c = DMatrix::zeros(ny, n);
    let mut b = DMatrix::zeros(n, m);
    let mut d = DMatrix::zeros(ny, m);
    let (mut fp, mut fm) = (vec![0.0; n], vec![0.0; n]);
    let (mut yp, mut ym) = (vec![0.0; ny], vec![0.0; ny]);
    let mut xw = xe.to_vec();
    for j in 0..n {
        if j == 8 {
            let pos = Vec3::new(xe[0], xe[1], xe[2]);
            let g = lin.env.gravity_ned(&pos);
            let wind = lin.env.wind_ned(0.0, &pos);
            if g.x == 0.0 && g.y == 0.0 && wind.x == 0.0 && wind.y == 0.0 {
                // Changing ψ rotates NED velocity about down, so dV/dψ =
                // e_D × V. Body forces see no heading change in a vertical
                // field, and only ψ itself changes among the outputs.
                // Differencing the quaternion rotation here would introduce
                // spurious feedback from an otherwise cyclic coordinate.
                a[(0, j)] = -xd0[1];
                a[(1, j)] = xd0[0];
                c[(5, j)] = 1.0;
                continue;
            }
        }
        // Pressure and density change over kilometres. At sea level,
        // differencing over micrometres loses precision in the slow modes.
        let scale = if j == 2 {
            lin.env.altitude_scale()
        } else if (3..6).contains(&j) && lin.opts.velocity == VelocityStates::Body {
            // The angle change from a transverse velocity increment is
            // approximately h/V. Match the angular step in wind coordinates
            // even for a nearly axial flow where v and w approach zero.
            airspeed.max(1.0)
        } else {
            1.0
        };
        let h = (xe[j] + step * xe[j].abs().max(scale)) - xe[j];
        xw[j] = xe[j] + h;
        lin.f(&xw, u0, &mut fp, &mut yp)?;
        xw[j] = xe[j] - h;
        lin.f(&xw, u0, &mut fm, &mut ym)?;
        xw[j] = xe[j];
        for i in 0..n {
            a[(i, j)] = (fp[i] - fm[i]) / (2.0 * h);
        }
        for i in 0..ny {
            c[(i, j)] = (yp[i] - ym[i]) / (2.0 * h);
        }
    }
    let mut uw = u0.to_vec();
    for j in 0..m {
        let h = (u0[j] + step * u0[j].abs().max(1.0)) - u0[j];
        uw[j] = u0[j] + h;
        lin.f(xe, &uw, &mut fp, &mut yp)?;
        uw[j] = u0[j] - h;
        lin.f(xe, &uw, &mut fm, &mut ym)?;
        uw[j] = u0[j];
        for i in 0..n {
            b[(i, j)] = (fp[i] - fm[i]) / (2.0 * h);
        }
        for i in 0..ny {
            d[(i, j)] = (yp[i] - ym[i]) / (2.0 * h);
        }
    }
    Ok((a, b, c, d))
}

impl LinearModel {
    /// Sub-model with the named states and inputs (decoupling: coupling terms to other states
    /// are dropped). Outputs are kept with the selected columns.
    pub fn subsystem(&self, states: &[&str], inputs: &[&str]) -> Result<LinearModel> {
        let find = |names: &[String], n: &str| {
            names
                .iter()
                .position(|s| s == n)
                .ok_or_else(|| DynamicsError::InvalidInput(format!("unknown name '{n}'")))
        };
        let si: Vec<usize> = states
            .iter()
            .map(|n| find(&self.state_names, n))
            .collect::<Result<_>>()?;
        let ui: Vec<usize> = inputs
            .iter()
            .map(|n| find(&self.input_names, n))
            .collect::<Result<_>>()?;
        let ny = self.c.nrows();
        Ok(LinearModel {
            a: DMatrix::from_fn(si.len(), si.len(), |i, j| self.a[(si[i], si[j])]),
            b: DMatrix::from_fn(si.len(), ui.len(), |i, j| self.b[(si[i], ui[j])]),
            c: DMatrix::from_fn(ny, si.len(), |i, j| self.c[(i, si[j])]),
            d: DMatrix::from_fn(ny, ui.len(), |i, j| self.d[(i, ui[j])]),
            state_names: si.iter().map(|&i| self.state_names[i].clone()).collect(),
            input_names: ui.iter().map(|&i| self.input_names[i].clone()).collect(),
            output_names: self.output_names.clone(),
            x0: si.iter().map(|&i| self.x0[i]).collect(),
            u0: ui.iter().map(|&i| self.u0[i]).collect(),
            y0: self.y0.clone(),
            step_study: None,
        })
    }

    /// Longitudinal subsystem `[u, w, q, θ]` (body) or `[V, α, q, θ]` (wind) with the given
    /// inputs.
    pub fn longitudinal(&self, inputs: &[&str]) -> Result<LinearModel> {
        if self.state_names.iter().any(|s| s == "alpha") {
            self.subsystem(&["V", "alpha", "q", "theta"], inputs)
        } else {
            self.subsystem(&["u", "w", "q", "theta"], inputs)
        }
    }

    /// Lateral-directional subsystem `[v, p, r, φ]` (body) or `[β, p, r, φ]` (wind).
    pub fn lateral(&self, inputs: &[&str]) -> Result<LinearModel> {
        if self.state_names.iter().any(|s| s == "beta") {
            self.subsystem(&["beta", "p", "r", "phi"], inputs)
        } else {
            self.subsystem(&["v", "p", "r", "phi"], inputs)
        }
    }
}

/// One eigenvalue (complex pairs reported once, with `im > 0`) and its characteristics.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Mode {
    /// Real part σ (1/s).
    pub re: f64,
    /// Imaginary part ω_d (rad/s), ≥ 0.
    pub im: f64,
    /// Natural frequency `ωn = |λ|` (rad/s).
    pub wn: f64,
    /// Damping ratio `ζ = −σ/ωn` (1 or −1 for real roots; NaN for λ = 0).
    pub zeta: f64,
    /// Time constant `τ = −1/σ` (s) (∞ if σ = 0; negative if unstable).
    pub time_constant: f64,
    /// Damped period `2π/ω_d` (s), None for real roots.
    pub period: Option<f64>,
    /// Time to half amplitude `ln2/(−σ)` if stable, time to double `ln2/σ` if unstable (s).
    pub t_half_or_double: f64,
    /// Stable (σ < 0)?
    pub stable: bool,
    /// Heuristic label.
    pub label: String,
}

/// Threshold below which |λ| is considered a neutral (zero) root (1/s).
pub const NEUTRAL_TOL: f64 = 1e-7;

fn mode_from(l: Complex<f64>) -> Mode {
    let (re, im) = (l.re, l.im.abs());
    let wn = l.norm();
    Mode {
        re,
        im,
        wn,
        zeta: if wn > 0.0 { -re / wn } else { f64::NAN },
        time_constant: if re != 0.0 { -1.0 / re } else { f64::INFINITY },
        period: if im > 0.0 {
            Some(2.0 * std::f64::consts::PI / im)
        } else {
            None
        },
        t_half_or_double: if re != 0.0 {
            std::f64::consts::LN_2 / re.abs()
        } else {
            f64::INFINITY
        },
        stable: re < 0.0,
        label: if wn < NEUTRAL_TOL {
            "neutral".into()
        } else {
            "unlabelled".into()
        },
    }
}

/// Eigenvalues of `a` as modes (complex pairs once). Imaginary parts with
/// `|im| ≤ 1e-9·max(1, |λ|)` are treated as real.
pub fn eigen_modes(a: &DMatrix<f64>) -> Vec<Mode> {
    let ev = a.clone().complex_eigenvalues();
    let mut out = Vec::new();
    for l in ev.iter() {
        let tol = 1e-9 * l.norm().max(1.0);
        if l.im < -tol {
            continue; // conjugate reported with the positive one
        }
        let l = if l.im.abs() <= tol {
            Complex::new(l.re, 0.0)
        } else {
            *l
        };
        out.push(mode_from(l));
    }
    out.sort_by(|a, b| b.wn.partial_cmp(&a.wn).unwrap_or(std::cmp::Ordering::Equal));
    out
}

/// Modes of a decoupled **longitudinal** 4-state model labelled with the heuristics:
/// two oscillatory pairs → higher ωn = "short_period", lower = "phugoid"; one pair + two real
/// roots → the pair is "phugoid" if its ωn is below the smaller real |λ| (short period split into
/// two real roots, labelled "short_period_real"), else "short_period" with the real roots
/// "phugoid_real"; four real roots → two largest |λ| "short_period_real", two smallest
/// "phugoid_real". Neutral roots stay "neutral".
pub fn longitudinal_modes(a: &DMatrix<f64>) -> Vec<Mode> {
    let mut m = eigen_modes(a);
    let osc: Vec<usize> = (0..m.len()).filter(|&i| m[i].im > 0.0).collect();
    let real: Vec<usize> = (0..m.len())
        .filter(|&i| m[i].im == 0.0 && m[i].wn >= NEUTRAL_TOL)
        .collect();
    match (osc.len(), real.len()) {
        (2, _) => {
            m[osc[0]].label = "short_period".into(); // sorted by descending ωn
            m[osc[1]].label = "phugoid".into();
        }
        (1, nr) if nr >= 1 => {
            let min_real = real.iter().map(|&i| m[i].wn).fold(f64::INFINITY, f64::min);
            if m[osc[0]].wn < min_real {
                m[osc[0]].label = "phugoid".into();
                for &i in &real {
                    m[i].label = "short_period_real".into();
                }
            } else {
                m[osc[0]].label = "short_period".into();
                for &i in &real {
                    m[i].label = "phugoid_real".into();
                }
            }
        }
        (1, 0) => m[osc[0]].label = "short_period".into(),
        (0, nr) => {
            for (k, &i) in real.iter().enumerate() {
                m[i].label = if k < nr.div_ceil(2) {
                    "short_period_real".into()
                } else {
                    "phugoid_real".into()
                };
            }
        }
        _ => {}
    }
    m
}

/// Modes of a decoupled **lateral-directional** 4-state model labelled with the heuristics:
/// one oscillatory pair → "dutch_roll"; of the real roots, the largest |λ| is
/// "roll_subsidence" and the smallest "spiral"; with two oscillatory pairs the higher-ωn pair is
/// "dutch_roll" and the other "roll_spiral_coupled". Neutral roots stay "neutral".
pub fn lateral_modes(a: &DMatrix<f64>) -> Vec<Mode> {
    let mut m = eigen_modes(a);
    let osc: Vec<usize> = (0..m.len()).filter(|&i| m[i].im > 0.0).collect();
    let real: Vec<usize> = (0..m.len())
        .filter(|&i| m[i].im == 0.0 && m[i].wn >= NEUTRAL_TOL)
        .collect();
    if let Some(&i) = osc.first() {
        m[i].label = "dutch_roll".into();
    }
    if osc.len() >= 2 {
        m[osc[1]].label = "roll_spiral_coupled".into();
    }
    if !real.is_empty() {
        m[real[0]].label = "roll_subsidence".into(); // descending ωn
        if real.len() >= 2 {
            m[*real.last().expect("non-empty")].label = "spiral".into();
        }
    }
    m
}

/// Modes of a full 12-state model, labelled by matching each eigenvalue to the closest
/// decoupled longitudinal/lateral eigenvalue (relative distance ≤ `match_tol`); otherwise
/// "neutral" (|λ| < [`NEUTRAL_TOL`]) or "unlabelled". No "height" label is assigned: a slow
/// real root from the density gradient (when the matrix has `pD`) that does not match a
/// decoupled mode is reported as "unlabelled" (or "neutral" if |λ| < [`NEUTRAL_TOL`]).
pub fn full_modes(lm: &LinearModel, long: &[Mode], lat: &[Mode], match_tol: f64) -> Vec<Mode> {
    let mut m = eigen_modes(&lm.a);
    for mode in &mut m {
        if mode.wn < NEUTRAL_TOL {
            continue;
        }
        let mut best: Option<(f64, &str)> = None;
        for c in long.iter().chain(lat.iter()) {
            let d = Complex::new(mode.re - c.re, mode.im - c.im).norm() / c.wn.max(1e-12);
            if d <= match_tol && best.is_none_or(|(bd, _)| d < bd) {
                best = Some((d, c.label.as_str()));
            }
        }
        mode.label = match best {
            Some((_, l)) => l.to_string(),
            None => "unlabelled".into(),
        };
    }
    m
}
