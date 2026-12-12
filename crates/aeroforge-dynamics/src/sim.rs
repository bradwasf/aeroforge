//! Time simulation: input schedules, scenario JSON, integration and columnar telemetry.
//!
//! Integration scheme of [`simulate_with`] (D2 of the verification report):
//! * Commands are sampled at each step start `t_k` and held over `[t_k, t_{k+1})`.
//! * Lagged actuators depend only on their own state and the held command, so they are
//!   advanced with their **exact** solution ([`crate::model::actuator_exact`]); the chosen
//!   integrator advances the 13 rigid-body states, and every stage sees the exact actuator
//!   trajectory at its stage time. An actuator therefore has no step-size stability limit
//!   (with RK4 a lag with `dt > 2.785 τ` used to give a spurious limit cycle or divergence).
//!   [`VehicleOde`] (public, full state) still integrates the lags with the generic method.
//! * Fixed-step methods are refused when the linearisation of the rigid-body equations at the
//!   initial state has a stable eigenvalue λ (Re λ < 0) outside the method's stability region
//!   that would grow by more than a factor of 2 over the run (`|R(dt·λ)|^n > 2`, `R` the
//!   method's stability polynomial), at the initial state and then along the run by a monitor
//!   that re-linearises at once when the quantities the Jacobian depends on (air-relative
//!   velocity, rates, density, speed of sound, altitude, gravity in body axes, wind gradient,
//!   controls) change by more than a margin-scaled allowance, and every 64 steps
//!   (docs/modules/dynamics.md §9). Dopri5 is not checked: its step-size control keeps it
//!   stable (at the cost of more steps).
//! * Telemetry convention: the sample at `t_k` reports `x(t_k)` with the commands sampled at
//!   `t_k` — the value held over the *next* step — and the controls, forces, moments and flags
//!   evaluated with them. At an input switch the sample therefore shows the post-switch
//!   command and its forces (the state is continuous). The first sample (t = 0) follows the
//!   same rule.
use crate::element::flags;
use crate::environment::{Environment, StandardEnvironment};
use crate::error::{DynamicsError, Result};
use crate::model::{AircraftDynamicsModel, Evaluation, MAX_CONTROLS, N_RIGID, idx};
use crate::trim::{TrimResult, TrimSpec, trim};
use aeroforge_core::integrate::{
    Dopri5, Dopri5Options, FixedMethod, FixedWorkspace, OdeSystem, step_fixed,
};
use aeroforge_core::rotation::euler321_from_quat;
use nalgebra::{Quaternion, UnitQuaternion};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::ops::ControlFlow;

/// Command signal added to a control's base value. Times in s, amplitudes in control units.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Signal {
    /// Constant offset.
    Constant {
        /// Value.
        value: f64,
    },
    /// `amplitude` for `t ≥ t0`.
    Step {
        /// Start (s).
        t0: f64,
        /// Amplitude.
        amplitude: f64,
    },
    /// `amplitude` on `[t0, t0 + width)`.
    Pulse {
        /// Start (s).
        t0: f64,
        /// Width (s).
        width: f64,
        /// Amplitude.
        amplitude: f64,
    },
    /// `+A` on `[t0, t0+w)`, `−A` on `[t0+w, t0+2w)`.
    Doublet {
        /// Start (s).
        t0: f64,
        /// Half-width w (s).
        width: f64,
        /// Amplitude A.
        amplitude: f64,
    },
    /// 3-2-1-1 multistep: `+A` for 3Δ, `−A` for 2Δ, `+A` for Δ, `−A` for Δ.
    Multistep3211 {
        /// Start (s).
        t0: f64,
        /// Unit width Δ (s).
        dt: f64,
        /// Amplitude A.
        amplitude: f64,
    },
    /// Piecewise-linear table (held constant outside the time range).
    Table {
        /// Strictly increasing times (s).
        t: Vec<f64>,
        /// Values.
        value: Vec<f64>,
    },
}

impl Signal {
    fn validate(&self) -> Result<()> {
        let ok = match self {
            Signal::Constant { value } => value.is_finite(),
            Signal::Step { t0, amplitude } => t0.is_finite() && amplitude.is_finite(),
            Signal::Pulse {
                t0,
                width,
                amplitude,
            }
            | Signal::Doublet {
                t0,
                width,
                amplitude,
            } => t0.is_finite() && *width > 0.0 && width.is_finite() && amplitude.is_finite(),
            Signal::Multistep3211 { t0, dt, amplitude } => {
                t0.is_finite() && *dt > 0.0 && dt.is_finite() && amplitude.is_finite()
            }
            Signal::Table { t, value } => {
                !t.is_empty()
                    && t.len() == value.len()
                    && t.windows(2).all(|w| w[1] > w[0])
                    && t.iter().chain(value.iter()).all(|v| v.is_finite())
            }
        };
        if ok {
            Ok(())
        } else {
            Err(DynamicsError::InvalidInput(format!(
                "invalid signal {self:?}"
            )))
        }
    }

    /// Value at time `t`.
    pub fn value(&self, t: f64) -> f64 {
        let inside = |a: f64, b: f64| t >= a && t < b;
        match *self {
            Signal::Constant { value } => value,
            Signal::Step { t0, amplitude } => {
                if t >= t0 {
                    amplitude
                } else {
                    0.0
                }
            }
            Signal::Pulse {
                t0,
                width,
                amplitude,
            } => {
                if inside(t0, t0 + width) {
                    amplitude
                } else {
                    0.0
                }
            }
            Signal::Doublet {
                t0,
                width,
                amplitude,
            } => {
                if inside(t0, t0 + width) {
                    amplitude
                } else if inside(t0 + width, t0 + 2.0 * width) {
                    -amplitude
                } else {
                    0.0
                }
            }
            Signal::Multistep3211 { t0, dt, amplitude } => {
                let s = (t - t0) / dt;
                if !(0.0..7.0).contains(&s) {
                    0.0
                } else if s < 3.0 {
                    amplitude
                } else if s < 5.0 {
                    -amplitude
                } else if s < 6.0 {
                    amplitude
                } else {
                    -amplitude
                }
            }
            Signal::Table {
                t: ref ts,
                ref value,
            } => {
                if t <= ts[0] {
                    value[0]
                } else if t >= ts[ts.len() - 1] {
                    value[value.len() - 1]
                } else {
                    let i = ts.partition_point(|&v| v <= t) - 1;
                    let w = (t - ts[i]) / (ts[i + 1] - ts[i]);
                    value[i] + w * (value[i + 1] - value[i])
                }
            }
        }
    }
}

/// Source of control commands.
pub trait CommandSource: Sync {
    /// Write commands (model control order) at time `t` into `out`.
    fn commands(&self, t: f64, out: &mut [f64]);
}

/// Compiled input schedule: per control, base value plus a sum of signals.
#[derive(Debug, Clone, PartialEq)]
pub struct InputSchedule {
    base: Vec<f64>,
    signals: Vec<Vec<Signal>>,
}

impl InputSchedule {
    /// Build from base values (model order) and signals keyed by control name.
    pub fn new(
        model: &AircraftDynamicsModel,
        base: Vec<f64>,
        signals: &BTreeMap<String, Vec<Signal>>,
    ) -> Result<Self> {
        if base.len() != model.controls().len() || base.iter().any(|v| !v.is_finite()) {
            return Err(DynamicsError::InvalidInput(
                "base command vector length/finite mismatch".into(),
            ));
        }
        let mut sig = vec![Vec::new(); base.len()];
        for (name, list) in signals {
            let i = model
                .control_index(name)
                .map_err(|e| DynamicsError::InvalidInput(e.to_string()))?;
            for s in list {
                s.validate()?;
            }
            sig[i].extend(list.iter().cloned());
        }
        Ok(Self { base, signals: sig })
    }

    /// Constant commands.
    pub fn constant(base: Vec<f64>) -> Self {
        let n = base.len();
        Self {
            base,
            signals: vec![Vec::new(); n],
        }
    }
}

impl CommandSource for InputSchedule {
    fn commands(&self, t: f64, out: &mut [f64]) {
        for (i, o) in out.iter_mut().enumerate() {
            *o = self.base[i] + self.signals[i].iter().map(|s| s.value(t)).sum::<f64>();
        }
    }
}

/// The model + environment + command source as an ODE system (core `OdeSystem`).
pub struct VehicleOde<'a> {
    /// Model.
    pub model: &'a AircraftDynamicsModel,
    /// Environment.
    pub env: &'a dyn Environment,
    /// Commands.
    pub commands: &'a dyn CommandSource,
}

impl VehicleOde<'_> {
    /// Evaluate (for telemetry) at `(t, x)`; also writes commands into `cmd`.
    pub fn evaluate(&self, t: f64, x: &[f64], cmd: &mut [f64], xdot: &mut [f64]) -> Evaluation {
        self.commands.commands(t, cmd);
        self.model.rhs(self.env, t, x, cmd, xdot)
    }
}

impl OdeSystem for VehicleOde<'_> {
    fn dim(&self) -> usize {
        self.model.n_states()
    }

    fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]) {
        let mut cmd = [0.0; MAX_CONTROLS];
        let nc = self.model.controls().len();
        self.commands.commands(t, &mut cmd[..nc]);
        self.model.rhs(self.env, t, x, &cmd[..nc], dxdt);
    }
}

/// The 13 rigid-body states as an ODE system; lagged actuators follow their exact held-command
/// solution from the step-start state `x_start` at time `t_start` (see module docs).
struct RigidExactActuators<'a> {
    model: &'a AircraftDynamicsModel,
    env: &'a dyn Environment,
    cmd: &'a [f64],
    t_start: f64,
    x_start: &'a [f64],
}

impl OdeSystem for RigidExactActuators<'_> {
    fn dim(&self) -> usize {
        N_RIGID
    }

    fn rhs(&self, t: f64, x: &[f64], dxdt: &mut [f64]) {
        let n = self.model.n_states();
        let mut full = [0.0; N_RIGID + MAX_CONTROLS];
        let mut xd = [0.0; N_RIGID + MAX_CONTROLS];
        full[..N_RIGID].copy_from_slice(&x[..N_RIGID]);
        self.model
            .actuator_exact_states(self.x_start, self.cmd, t - self.t_start, &mut full[..n]);
        self.model
            .rhs(self.env, t, &full[..n], self.cmd, &mut xd[..n]);
        dxdt[..N_RIGID].copy_from_slice(&xd[..N_RIGID]);
    }
}

/// Integrator choice.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Integrator {
    /// Forward Euler (order 1).
    Euler,
    /// Heun / RK2.
    Heun,
    /// Classical RK4 (default).
    Rk4,
    /// Dormand–Prince 5(4), restarted on every output interval `dt` (the quaternion is
    /// renormalised at interval ends).
    Dopri5 {
        /// Relative tolerance.
        #[serde(default = "rtol_d")]
        rtol: f64,
        /// Absolute tolerance.
        #[serde(default = "atol_d")]
        atol: f64,
    },
}

fn rtol_d() -> f64 {
    1e-8
}
fn atol_d() -> f64 {
    1e-10
}

/// Initial condition.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Initial {
    /// Trim first; start from the trimmed state with trimmed controls as base commands.
    Trim {
        /// Trim specification.
        spec: TrimSpec,
    },
    /// Full state vector (13 + actuator states) and optional base commands by name
    /// (default: control defaults).
    State {
        /// State.
        state: Vec<f64>,
        /// Base commands.
        #[serde(default)]
        controls: BTreeMap<String, f64>,
    },
    /// Euler-angle initial condition.
    Euler {
        /// NED position (m).
        position_ned: [f64; 3],
        /// Body velocity u, v, w (m/s).
        velocity_body: [f64; 3],
        /// Roll, pitch, yaw (rad).
        euler: [f64; 3],
        /// Body rates p, q, r (rad/s).
        #[serde(default)]
        rates: [f64; 3],
        /// Base commands by name (default: control defaults); actuator states start there.
        #[serde(default)]
        controls: BTreeMap<String, f64>,
    },
}

/// Scenario (`"schema": "aeroforge.dynamics_scenario/1"`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    /// Schema id.
    #[serde(default = "scenario_schema")]
    pub schema: String,
    /// Initial condition.
    pub initial: Initial,
    /// Signals per control name (added to the base commands).
    #[serde(default)]
    pub inputs: BTreeMap<String, Vec<Signal>>,
    /// Output (and fixed-step) interval (s).
    pub dt: f64,
    /// Duration (s).
    pub duration: f64,
    /// Integrator (default RK4).
    #[serde(default = "rk4")]
    pub integrator: Integrator,
    /// Environment.
    #[serde(default)]
    pub environment: StandardEnvironment,
    /// Record every n-th step (default 1).
    #[serde(default = "one_usize")]
    pub output_every: usize,
    /// Project the quaternion to unit norm after each step (default true).
    #[serde(default = "true_b")]
    pub renormalize_quaternion: bool,
    /// Stop when altitude drops below this (m), if given.
    #[serde(default)]
    pub stop_below_altitude: Option<f64>,
    /// Attach an integrator error estimate (step doubling or tightened Dopri5 tolerances).
    #[serde(default)]
    pub error_estimate: bool,
}

fn scenario_schema() -> String {
    "aeroforge.dynamics_scenario/1".into()
}
fn rk4() -> Integrator {
    Integrator::Rk4
}
fn one_usize() -> usize {
    1
}
fn true_b() -> bool {
    true
}

/// Named telemetry channel.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Channel {
    /// Name.
    pub name: String,
    /// Unit.
    pub unit: String,
    /// Samples.
    pub data: Vec<f64>,
}

/// Columnar telemetry.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Telemetry {
    /// Channels (first is `t`).
    pub channels: Vec<Channel>,
    /// Flags per sample.
    pub flags: Vec<u32>,
    /// OR of all flags.
    pub any_flags: u32,
    /// Trim result if the scenario started from trim.
    pub trim: Option<TrimResult>,
    /// Integration steps taken (fixed-step) or accepted (Dopri5).
    pub steps: usize,
    /// Max |‖q‖ − 1| observed before each renormalisation (projection size).
    pub max_quat_norm_error: f64,
    /// True if stopped early (altitude limit).
    pub stopped_early: bool,
    /// Numerical (integrator) error estimate, if requested (D-015).
    pub error_estimate: Option<ErrorEstimate>,
    /// [`crate::PHYSICS_REVISION`] of the code that produced this telemetry (R3-2).
    pub physics_revision: u32,
}

/// Integrator error estimate attached to telemetry (D-015).
///
/// Fixed-step methods: the run is repeated with `dt/2` (commands still sampled on the same
/// zero-order-hold grid of the coarse run where switching times are multiples of `dt`) and
/// the Richardson estimate of the coarse run's error is `|x_dt − x_dt/2|·2^p/(2^p − 1)`
/// (`p` = method order), maximised over the common output times. Dopri5: repeated with
/// `rtol/100`, `atol/100`; the estimate is `|x − x_ref|`.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ErrorEstimate {
    /// Description of the method.
    pub method: String,
    /// `(channel, max estimated absolute error)` for states and key derived channels.
    pub channels: Vec<(String, f64)>,
}

/// Channels included in the error estimate.
pub const ERROR_CHANNELS: [&str; 20] = [
    "pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r", "airspeed", "alpha",
    "beta", "phi", "theta", "psi", "altitude",
];

impl Telemetry {
    /// Channel by name.
    pub fn get(&self, name: &str) -> Option<&[f64]> {
        self.channels
            .iter()
            .find(|c| c.name == name)
            .map(|c| c.data.as_slice())
    }

    /// Number of samples.
    pub fn len(&self) -> usize {
        self.flags.len()
    }

    /// True if empty.
    pub fn is_empty(&self) -> bool {
        self.flags.is_empty()
    }
}

struct Recorder {
    channels: Vec<Channel>,
    flags: Vec<u32>,
    n_act: usize,
}

impl Recorder {
    fn new(model: &AircraftDynamicsModel, cap: usize) -> Self {
        let mut ch: Vec<(String, String)> = vec![("t".into(), "s".into())];
        for (n, u) in idx::NAMES.iter().zip(idx::UNITS.iter()) {
            ch.push((n.to_string(), u.to_string()));
        }
        let mut n_act = 0;
        for c in model.controls() {
            if c.state_index.is_some() {
                ch.push((format!("act_{}", c.spec.name), c.spec.unit.clone()));
                n_act += 1;
            }
        }
        for (n, u) in [
            ("altitude", "m"),
            ("airspeed", "m/s"),
            ("alpha", "rad"),
            ("beta", "rad"),
            ("alpha_dot", "rad/s"),
            ("mach", "-"),
            ("qbar", "Pa"),
            ("phi", "rad"),
            ("theta", "rad"),
            ("psi", "rad"),
            ("gamma", "rad"),
            ("ground_speed", "m/s"),
            ("nx", "g"),
            ("ny", "g"),
            ("nz", "g"),
            ("Fx", "N"),
            ("Fy", "N"),
            ("Fz", "N"),
            ("L", "N*m"),
            ("M", "N*m"),
            ("N", "N*m"),
            ("thrust", "N"),
            ("fuel_flow", "kg/s"),
            ("power", "W"),
            ("density", "kg/m^3"),
            ("quat_norm", "-"),
        ] {
            ch.push((n.into(), u.into()));
        }
        for c in model.controls() {
            ch.push((format!("cmd_{}", c.spec.name), c.spec.unit.clone()));
        }
        for c in model.controls() {
            ch.push((c.spec.name.clone(), c.spec.unit.clone()));
        }
        Self {
            channels: ch
                .into_iter()
                .map(|(name, unit)| Channel {
                    name,
                    unit,
                    data: Vec::with_capacity(cap),
                })
                .collect(),
            flags: Vec::with_capacity(cap),
            n_act,
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn record(
        &mut self,
        model: &AircraftDynamicsModel,
        t: f64,
        x: &[f64],
        ev: &Evaluation,
        cmd: &[f64],
        qnorm: f64,
    ) {
        let mut k = 0;
        let mut push = |v: f64, ch: &mut Vec<Channel>| {
            ch[k].data.push(v);
            k += 1;
        };
        let ch = &mut self.channels;
        push(t, ch);
        for &v in &x[..N_RIGID + self.n_act] {
            push(v, ch);
        }
        let uq = UnitQuaternion::from_quaternion(Quaternion::new(x[6], x[7], x[8], x[9]));
        let (phi, theta, psi) = euler321_from_quat(&uq);
        let vg = ev.xdot;
        let ground = (vg[0] * vg[0] + vg[1] * vg[1] + vg[2] * vg[2]).sqrt();
        // air-relative flight-path angle: sin γ = −(C_nb v_r)_D / V
        let v_air_ned = uq * ev.v_rel_b;
        let gamma = if ev.airspeed > 0.0 {
            (-v_air_ned.z / ev.airspeed).clamp(-1.0, 1.0).asin()
        } else {
            0.0
        };
        let n = ev.load_factors();
        let mut eff = [0.0; MAX_CONTROLS];
        let nc = model.controls().len();
        model.effective_controls(x, cmd, &mut eff[..nc]);
        for v in [
            ev.altitude,
            ev.airspeed,
            ev.alpha,
            ev.beta,
            ev.alpha_dot,
            ev.mach,
            ev.qbar,
            phi,
            theta,
            psi,
            gamma,
            ground,
            n.x,
            n.y,
            n.z,
            ev.force_b.x,
            ev.force_b.y,
            ev.force_b.z,
            ev.moment_b.x,
            ev.moment_b.y,
            ev.moment_b.z,
            ev.thrust,
            ev.fuel_flow,
            ev.power,
            ev.atmosphere.density,
            qnorm,
        ] {
            push(v, ch);
        }
        for &c in cmd {
            push(c, ch);
        }
        for &e in &eff[..nc] {
            push(e, ch);
        }
        self.flags.push(ev.flags);
    }
}

fn quat_norm(x: &[f64]) -> f64 {
    (x[6] * x[6] + x[7] * x[7] + x[8] * x[8] + x[9] * x[9]).sqrt()
}

fn renormalize(x: &mut [f64]) -> Result<f64> {
    let n = quat_norm(x);
    if !(n.is_finite() && n > 1e-12) {
        return Err(DynamicsError::InvalidInput(format!(
            "quaternion norm {n} invalid"
        )));
    }
    for v in &mut x[6..10] {
        *v /= n;
    }
    Ok((n - 1.0).abs())
}

/// Options for [`simulate_with`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SimOptions {
    /// Step / output interval (s).
    pub dt: f64,
    /// Duration (s).
    pub duration: f64,
    /// Integrator.
    pub integrator: Integrator,
    /// Record every n-th step (0 = record only initial and final samples).
    pub output_every: usize,
    /// Quaternion projection after each step.
    pub renormalize_quaternion: bool,
    /// Stop below this altitude (m).
    pub stop_below_altitude: Option<f64>,
    /// Attach an integrator error estimate (doubles to triples the cost).
    pub error_estimate: bool,
}

/// Simulate from `x0` with commands `commands`. The number of steps is
/// `n = round(duration/dt)` (duration must be a multiple of dt within 1e-9 relative).
/// Commands are sampled at each step start and held over the step (zero-order hold).
pub fn simulate_with(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    commands: &dyn CommandSource,
    x0: &[f64],
    opts: &SimOptions,
) -> Result<Telemetry> {
    let mut tel = simulate_once(model, env, commands, x0, opts)?;
    if opts.error_estimate {
        let (ref_opts, factor, method) = match opts.integrator {
            Integrator::Dopri5 { rtol, atol } => (
                SimOptions {
                    integrator: Integrator::Dopri5 {
                        rtol: rtol / 100.0,
                        atol: atol / 100.0,
                    },
                    error_estimate: false,
                    ..*opts
                },
                1.0,
                format!(
                    "Dopri5 rerun with rtol {:e}, atol {:e}",
                    rtol / 100.0,
                    atol / 100.0
                ),
            ),
            m => {
                let p = match m {
                    Integrator::Euler => 1,
                    Integrator::Heun => 2,
                    _ => 4,
                };
                let f = 2f64.powi(p) / (2f64.powi(p) - 1.0);
                (
                    SimOptions {
                        dt: opts.dt / 2.0,
                        output_every: opts.output_every * 2,
                        error_estimate: false,
                        ..*opts
                    },
                    f,
                    format!("step doubling (dt/2), Richardson factor 2^{p}/(2^{p}-1) = {f:.4}"),
                )
            }
        };
        let r = simulate_once(model, env, commands, x0, &ref_opts)?;
        let tc = tel.get("t").unwrap_or(&[]);
        let tr = r.get("t").unwrap_or(&[]);
        let mut channels = Vec::new();
        for name in ERROR_CHANNELS {
            let (Some(a), Some(b)) = (tel.get(name), r.get(name)) else {
                continue;
            };
            let mut e: f64 = 0.0;
            let mut j = 0;
            for (i, &t) in tc.iter().enumerate() {
                while j < tr.len() && tr[j] < t - 1e-9 * opts.dt {
                    j += 1;
                }
                if j < tr.len() && (tr[j] - t).abs() <= 1e-9 * opts.dt.max(t.abs()) {
                    let mut d = a[i] - b[j];
                    if matches!(name, "phi" | "psi") {
                        d = aeroforge_core::rotation::wrap_pi(d);
                    }
                    e = e.max(d.abs() * factor);
                }
            }
            channels.push((name.to_string(), e));
        }
        tel.error_estimate = Some(ErrorEstimate { method, channels });
    }
    Ok(tel)
}

fn fixed_method(i: Integrator) -> Option<FixedMethod> {
    match i {
        Integrator::Euler => Some(FixedMethod::Euler),
        Integrator::Heun => Some(FixedMethod::Heun),
        Integrator::Rk4 => Some(FixedMethod::Rk4),
        Integrator::Dopri5 { .. } => None,
    }
}

/// Stability function `R(z)` of an explicit fixed-step method applied to `ẏ = λy`
/// (`y_{k+1} = R(hλ) y_k`): the Taylor polynomial of `e^z` of the method's order
/// (exact for explicit Runge–Kutta methods with as many stages as their order: Euler,
/// Heun, classical RK4).
pub fn stability_function(m: FixedMethod, z: nalgebra::Complex<f64>) -> nalgebra::Complex<f64> {
    let p = m.order();
    let mut term = nalgebra::Complex::new(1.0, 0.0);
    let mut sum = term;
    for k in 1..=p {
        term = term * z / k as f64;
        sum += term;
    }
    sum
}

/// Eigenvalues of the rigid-body linearisation at `(t, x)` with the commands `cmd` held
/// (actuators advanced exactly, as in the integration). `None` when the Jacobian is not finite
/// or the bounded Schur iteration does not converge (no check possible).
fn rigid_eigenvalues(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    cmd: &[f64],
    t: f64,
    x: &[f64],
) -> Option<Vec<nalgebra::Complex<f64>>> {
    let sys = RigidExactActuators {
        model,
        env,
        cmd,
        t_start: t,
        x_start: x,
    };
    let jac = forward_jacobian(&sys, t, &x[..N_RIGID]);
    if jac.iter().any(|v| !v.is_finite()) {
        return None;
    }
    // bounded Schur iteration: nalgebra's `complex_eigenvalues` iterates without limit and
    // can fail to converge for some (e.g. torque-free, defective) Jacobians
    let schur = nalgebra::linalg::Schur::try_new(jac, f64::EPSILON, 100 * N_RIGID)?;
    Some(schur.complex_eigenvalues().iter().copied().collect())
}

/// Forward-difference Jacobian of the rigid-body right-hand side (`N_RIGID + 1` evaluations;
/// step `√ε·max(|x_j|, 1)`). Eigenvalue error against the central-difference Jacobian
/// (R4 report §15): ≤ 2.3·10⁻⁶ relative for |λ| > 10⁻³ s⁻¹ and ≤ 2.5·10⁻⁹ in |R(dt·λ)| on the
/// GA trim, the stiff-roll dive and the quad hover — far below the margins the monitor
/// resolves (≥ 10⁻³ in `ln|R|`).
fn forward_jacobian(sys: &RigidExactActuators<'_>, t: f64, x: &[f64]) -> nalgebra::DMatrix<f64> {
    let mut f0 = [0.0; N_RIGID];
    let mut fp = [0.0; N_RIGID];
    sys.rhs(t, x, &mut f0);
    let mut z = [0.0; N_RIGID];
    z.copy_from_slice(x);
    let mut jac = nalgebra::DMatrix::zeros(N_RIGID, N_RIGID);
    for c in 0..N_RIGID {
        let h = (x[c] + f64::EPSILON.sqrt() * x[c].abs().max(1.0)) - x[c];
        z[c] = x[c] + h;
        sys.rhs(t, &z, &mut fp);
        z[c] = x[c];
        for r in 0..N_RIGID {
            jac[(r, c)] = (fp[r] - f0[r]) / h;
        }
    }
    jac
}

/// `ln|R(z)|` of the method's stability polynomial, accurate also for small `|z|`
/// (`R = 1 + w`, `ln|R| = ½ ln(1 + 2 Re w + |w|²)`), and `z^p/p!` (so `R'(z) = R(z) − z^p/p!`).
fn ln_abs_r(m: FixedMethod, z: nalgebra::Complex<f64>) -> (f64, nalgebra::Complex<f64>) {
    let mut term = nalgebra::Complex::new(1.0, 0.0);
    let mut w = nalgebra::Complex::new(0.0, 0.0);
    for k in 1..=m.order() {
        term = term * z / k as f64;
        w += term;
    }
    (0.5 * (2.0 * w.re + w.norm_sqr()).ln_1p(), term)
}

/// Largest amplification `|R(h·λ)|` over the decaying modes (`Re λ < 0`) of the rigid-body
/// linearisation at `(t, x)`, and that `λ`. `None` when there is no decaying mode or no check
/// is possible ([`rigid_eigenvalues`]).
#[allow(clippy::too_many_arguments)]
fn max_amplification(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    method: FixedMethod,
    cmd: &[f64],
    t: f64,
    x: &[f64],
    h: f64,
) -> Option<(f64, nalgebra::Complex<f64>)> {
    rigid_eigenvalues(model, env, cmd, t, x)?
        .iter()
        .filter(|lam| lam.re < 0.0)
        .map(|lam| (stability_function(method, lam * h).norm(), *lam))
        .max_by(|a, b| a.0.total_cmp(&b.0))
}

/// Result of one monitor linearisation.
struct MonitorLinearisation {
    /// `ln|R(h λ)|` of the worst decaying mode (−∞ … ; > 0 when it is amplified).
    ln_g: f64,
    /// That mode.
    lam: nalgebra::Complex<f64>,
    /// Relative change of the scheduling quantities ([`Schedule::change`]) allowed before the
    /// next linearisation (R4-1), ≤ [`MONITOR_REL_CHANGE`].
    allowed: f64,
    /// `|λ|` of the mode that set `allowed` (the worst mode when none did) (s⁻¹): scale of
    /// the wind-gradient criterion.
    lam_scale: f64,
}

/// `ln|R(z)|` of a decaying mode `z = hλ` and the relative radial change of λ it allows
/// before the next linearisation ([`monitor_linearise`]), at most `MONITOR_REL_CHANGE`.
///
/// `eta` is the absolute per-step growth error tolerated near the stability boundary (R5-1,
/// [`MONITOR_ABS_GROWTH`]): the allowance is at least `eta / |S|`, with the radial sensitivity
/// `S = Re(z R'(z)/R(z))`, so a change within it moves `ln|R|` by at most `eta` per step to
/// first order. `eta = 0` gives the bare margin-scaled rule (R4-1).
fn mode_allowance(method: FixedMethod, z: nalgebra::Complex<f64>, eta: f64) -> (f64, f64) {
    let (ln_g, zp) = ln_abs_r(method, z);
    let r = stability_function(method, z);
    // radial sensitivity d ln|R(s z)|/ds at s = 1 (R' = R − z^p/p!); 0 where R = 0
    let sens = if r.norm() > 0.0 {
        (z * (r - zp) / r).re.abs()
    } else {
        0.0
    };
    let a = if ln_g > 0.0 {
        let s = sens;
        if s > 0.0 {
            (ln_g / (MONITOR_MARGIN_SAFETY * s)).min(MONITOR_REL_CHANGE)
        } else {
            MONITOR_REL_CHANGE
        }
    } else {
        let s_hi = 1.0 + MONITOR_MARGIN_SAFETY * MONITOR_REL_CHANGE;
        if ln_abs_r(method, z * s_hi).0 <= 0.0 {
            MONITOR_REL_CHANGE
        } else {
            let (mut lo, mut hi) = (1.0, s_hi);
            for _ in 0..30 {
                let mid = 0.5 * (lo + hi);
                if ln_abs_r(method, z * mid).0 <= 0.0 {
                    lo = mid;
                } else {
                    hi = mid;
                }
            }
            (lo - 1.0) / MONITOR_MARGIN_SAFETY
        }
    };
    // absolute floor (R5-1): without it the allowance is 0 at |R| = 1 and a run at the
    // boundary dt re-linearises on (almost) every step
    let floor = if eta > 0.0 && sens > 0.0 {
        eta / sens
    } else if eta > 0.0 {
        MONITOR_REL_CHANGE
    } else {
        0.0
    };
    (ln_g, a.max(floor).min(MONITOR_REL_CHANGE))
}

/// Linearise for the monitor: the worst decaying mode and the margin-scaled change allowed
/// before the next linearisation (R4-1). For each decaying mode `z = hλ`, under a radial
/// change of λ by the relative amount `r` (eigenvalues of aerodynamic modes scale roughly
/// with airspeed, density and rotor speed):
/// * a mode inside the stability region may move by `(s* − 1)/MONITOR_MARGIN_SAFETY`, where
///   `s*` is the radial scale at which `|R(s* z)|` reaches 1 (bisection on `[1, 1 + 3·5 %]`;
///   a mode still inside at the end of that interval does not constrain);
/// * an amplified mode may move by `ln|R| / (MONITOR_MARGIN_SAFETY · |S|)` with the radial
///   sensitivity `S = d ln|R(s z)|/ds = Re(z R'(z)/R(z))`, so the true growth stays within
///   a third of the held growth (to first order) until the next linearisation;
/// * in either case at least `eta / |S|` (R5-1; `eta` = [`MONITOR_ABS_GROWTH`] / number of
///   steps), so near `|R| = 1` the held growth may be off by up to `eta` per step.
#[allow(clippy::too_many_arguments)]
fn monitor_linearise(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    method: FixedMethod,
    cmd: &[f64],
    t: f64,
    x: &[f64],
    h: f64,
    eta: f64,
) -> Option<MonitorLinearisation> {
    let eigs = rigid_eigenvalues(model, env, cmd, t, x)?;
    let mut worst: Option<(f64, nalgebra::Complex<f64>)> = None;
    let mut allowed = MONITOR_REL_CHANGE;
    let mut crit: Option<f64> = None;
    for lam in eigs.iter().filter(|l| l.re < 0.0) {
        let z = lam * h;
        let (ln_g, a) = mode_allowance(method, z, eta);
        if worst.is_none_or(|(w, _)| ln_g > w) {
            worst = Some((ln_g, *lam));
        }
        if a < allowed {
            allowed = a;
            crit = Some(lam.norm());
        }
    }
    let (ln_g, lam) = worst?;
    Some(MonitorLinearisation {
        ln_g,
        lam,
        allowed,
        lam_scale: crit.unwrap_or(lam.norm()),
    })
}

/// Largest stable step along the ray of `lam` (bisection; `|R| ≤ 1` near 0).
fn largest_stable_step(method: FixedMethod, lam: nalgebra::Complex<f64>, h: f64) -> f64 {
    let (mut lo, mut hi) = (0.0, h);
    for _ in 0..100 {
        let mid = 0.5 * (lo + hi);
        if stability_function(method, lam * mid).norm() <= 1.0 {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    lo
}

/// Refuse a fixed-step run whose step size makes a decaying mode of the initial-state
/// linearisation grow (module docs). Returns `Ok` when the check passes or cannot be made
/// (non-finite Jacobian).
fn check_fixed_step_stability(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    commands: &dyn CommandSource,
    x0: &[f64],
    opts: &SimOptions,
    n_steps: usize,
) -> Result<()> {
    let Some(method) = fixed_method(opts.integrator) else {
        return Ok(());
    };
    if n_steps == 0 {
        return Ok(());
    }
    let nc = model.controls().len();
    let mut cmd = vec![0.0; nc];
    commands.commands(0.0, &mut cmd);
    let h = opts.dt;
    if let Some((g, lam)) = max_amplification(model, env, method, &cmd, 0.0, x0, h)
        && g > 1.0
        && n_steps as f64 * g.ln() > std::f64::consts::LN_2
    {
        let lo = largest_stable_step(method, lam, h);
        return Err(DynamicsError::InvalidInput(format!(
            "step size dt = {h} s is outside the {method:?} stability region for the decaying \
             mode λ = {:.4e} {:+.4e}i of the initial-state linearisation: |R(dt·λ)| = {g:.4} \
             per step, so a mode that physically decays would grow by e^{:.1} over {n_steps} \
             steps. Use dt ≤ {lo:.4e} s or the adaptive Dopri5 integrator",
            lam.re,
            lam.im,
            n_steps as f64 * g.ln()
        )));
    }
    Ok(())
}

/// Re-linearisation rule of the along-trajectory stability monitor (R4-1, R4-2): before every
/// step the scheduling quantities are compared with those of the last linearisation
/// ([`Schedule::change`]); when their relative change exceeds the amount the last
/// linearisation allows ([`monitor_linearise`]: at most `MONITOR_REL_CHANGE`, less near the
/// stability boundary) the monitor re-linearises at once, at that step's state, and in any
/// case every `MONITOR_MAX_GAP` steps. Cost: one 13-column forward-difference Jacobian
/// (14 right-hand-side evaluations) and a 13 × 13 eigenvalue problem per linearisation, plus
/// four wind, one atmosphere and one gravity evaluation per step for the trigger.
const MONITOR_MAX_GAP: usize = 64;
/// Largest relative change of the scheduling quantities between linearisations (5 %).
const MONITOR_REL_CHANGE: f64 = 0.05;
/// Safety factor of the margin-scaled allowance (R4-1): a third of the radial distance to the
/// stability boundary, or of the change that would alter the held growth by its own size.
const MONITOR_MARGIN_SAFETY: f64 = 3.0;
/// Absolute error in the accumulated growth that the allowance floor may cause over a whole
/// run (R5-1): `ln 2 / 6`, spread evenly over the run's `N` steps (`eta = ln 2/(6N)` per step).
///
/// Why this floor is safe (re-derived for issue #85 F3). Between linearisations the monitor
/// holds `H = ln|R|` of the critical mode and accumulates the exposure `X = Σ max(H, 0)`; the
/// oracle's true growth is `E = Σ max(T, 0)` with `T` the true per-step `ln|R|`
/// (verification report §14.1). A relative radial change `r` of λ moves `ln|R|` by `|S|·r` to
/// first order (`S` as in [`mode_allowance`]). The margin-scaled rule (`r ≤ H/(3|S|)` for
/// `H > 0`) bounds the error by a third of the *held* growth, `|T − H| ≤ H/3`, so
/// `T ∈ [2H/3, 4H/3]`, i.e. `H ∈ [3T/4, 3T/2]`; for `H ≤ 0` it keeps the mode inside the
/// stability region (`T ≤ 0`, both terms 0). It demands `r → 0` as `|R| → 1`, so a run at the
/// boundary dt used to re-linearise on 302 of 347 steps (verification report §16.5). With the
/// floor `r ≤ eta/|S|` a step is held either under the margin rule (as above) or under the
/// floor, where `|T − H| ≤ eta` and hence `|max(H, 0) − max(T, 0)| ≤ eta`. Summing over the
/// run (`E ≥ 0` on both kinds of step) and with `N·eta = ln 2 / 6`:
/// `X ∈ [3E/4 − ln 2/6, 3E/2 + ln 2/6]`. The run is refused when `X > ln 2`: no refusal
/// before `E` reaches `(2/3)(1 − 1/6)·ln 2 = (5/9)·ln 2 ≈ 0.385 > ln √2 ≈ 0.347`, and refusal
/// by the time `E` reaches `(4/3)(1 + 1/6)·ln 2 = (14/9)·ln 2 ≈ 1.078 < ln 4 ≈ 1.386` —
/// inside the per-step growth oracle's acceptance band (refusal not before `E = ln √2`, not
/// after `E = ln 4`; report §14.1), with margin for the second-order terms. (The earlier text
/// took the error as a third of the *true* growth and stated `[5/8, 7/4]·ln 2`.) The result
/// is a deterministic function of the trajectory and `N`; `monitor_tests::
/// f3_refusal_band_inside_the_oracle_band` recomputes the band from the constants.
const MONITOR_ABS_GROWTH: f64 = std::f64::consts::LN_2 / 6.0;
/// Speed floor (m/s) of the air-velocity criterion, so that hover is not re-checked on noise.
const MONITOR_SPEED_FLOOR: f64 = 1.0;
/// Position step (m) of the forward differences of the wind field (wind gradient).
const MONITOR_WIND_DELTA: f64 = 1.0;

/// The quantities the monitor's Jacobian depends on (R3-1, R4-3). The linearised right-hand
/// side `f(t, x_rigid; actuators(t), cmd, env)` depends on
/// * the air-relative body velocity `v_r = v_b − C_bn·w(t, p)` (airspeed, α, β, and so wind
///   and gusts, not only the inertial velocity),
/// * the body rates ω (rate damping, gyroscopic and kinematic coupling),
/// * the environment's atmosphere at the current altitude: density ρ and speed of sound a
///   (Mach-dependent tables),
/// * the altitude itself (propulsion tables; [`AircraftDynamicsModel::altitude_scale`]),
/// * the gravity vector in body axes `C_bn·g(p)` (attitude, and magnitude if the
///   environment's gravity varies),
/// * the spatial wind gradient `∂w/∂p` (it enters the Jacobian's position columns),
/// * the effective control positions (e.g. rotor speed, surface deflections).
///
/// Heading does not enter except through the wind, which is in `v_r`. Time-varying
/// environment parameters other than these, and custom force elements with their own state
/// or time dependence, are covered only by the `MONITOR_MAX_GAP` re-check.
#[derive(Clone, Copy)]
struct Schedule {
    v_air: nalgebra::Vector3<f64>,
    rho: f64,
    a: f64,
    h: f64,
    omega: nalgebra::Vector3<f64>,
    g_b: nalgebra::Vector3<f64>,
    wind_grad: nalgebra::Matrix3<f64>,
    controls: [f64; MAX_CONTROLS],
}

/// `|new − old| / |old|`: 0 when equal, +∞ when `old` is 0 and `new` is not.
fn rel_change(new: f64, old: f64) -> f64 {
    let d = (new - old).abs();
    if d > 0.0 { d / old.abs() } else { 0.0 }
}

impl Schedule {
    fn sample(
        model: &AircraftDynamicsModel,
        env: &dyn Environment,
        cmd: &[f64],
        t: f64,
        x: &[f64],
    ) -> Self {
        let pos = aeroforge_core::Vec3::new(x[0], x[1], x[2]);
        let uq = UnitQuaternion::from_quaternion(Quaternion::new(x[6], x[7], x[8], x[9]));
        let c_bn = uq.to_rotation_matrix().into_inner().transpose();
        let v_b = nalgebra::Vector3::new(x[3], x[4], x[5]);
        let w = env.wind_ned(t, &pos);
        let mut wind_grad = nalgebra::Matrix3::zeros();
        for j in 0..3 {
            let mut p = pos;
            p[j] += MONITOR_WIND_DELTA;
            wind_grad.set_column(j, &((env.wind_ned(t, &p) - w) / MONITOR_WIND_DELTA));
        }
        let mut controls = [0.0; MAX_CONTROLS];
        let nc = model.controls().len();
        model.effective_controls(x, cmd, &mut controls[..nc]);
        let atm = env.atmosphere(-x[2]);
        Self {
            v_air: v_b - c_bn * w,
            rho: atm.density,
            a: atm.speed_of_sound,
            h: -x[2],
            omega: nalgebra::Vector3::new(x[10], x[11], x[12]),
            g_b: c_bn * env.gravity_ned(&pos),
            wind_grad,
            controls,
        }
    }

    /// Relative change of `self` from the reference `r`, as the sum of
    /// * air velocity and rates, `(|Δv_r| + ℓ|Δω|) / max(|v_r|, 1 m/s)`, where
    ///   `ℓ = √(3 I_max/m)` (half-length of the uniform rod with the vehicle's largest radius
    ///   of gyration) converts a rate change into the local air-velocity change it causes at
    ///   the vehicle's extremities;
    /// * density and speed of sound, `|Δρ|/ρ` and `|Δa|/a`;
    /// * gravity in body axes, `|Δg_b|/|g_b|` (0.05 ≈ 2.9° of pitch or bank);
    /// * altitude, `|Δh| / altitude_scale`;
    /// * wind gradient, `‖Δ∂w/∂p‖_F / |λ|` with `|λ|` of the critical mode (the gradient adds
    ///   to the Jacobian directly, so it is compared with the eigenvalue it could move);
    /// * the largest control change `|Δu|/s` with `s = min(range, max(|u|, range/10))` for a
    ///   finite range (rotor speed relative to its value, a surface near neutral relative to
    ///   a tenth of its travel), `s = max(|u|, 1)` otherwise.
    ///
    /// The terms are summed: changes of several quantities in the same direction (e.g. speed
    /// and density, both of which scale the aerodynamic eigenvalues) add.
    fn change(
        &self,
        r: &Schedule,
        model: &AircraftDynamicsModel,
        ell: f64,
        h_scale: f64,
        lam_scale: f64,
    ) -> f64 {
        let v_scale = r.v_air.norm().max(MONITOR_SPEED_FLOOR);
        let dv = ((self.v_air - r.v_air).norm() + ell * (self.omega - r.omega).norm()) / v_scale;
        let dg = (self.g_b - r.g_b).norm();
        let dg = if dg > 0.0 { dg / r.g_b.norm() } else { 0.0 };
        let dw = (self.wind_grad - r.wind_grad).norm();
        let dw = if dw > 0.0 { dw / lam_scale } else { 0.0 };
        let du = model
            .controls()
            .iter()
            .enumerate()
            .map(|(i, c)| {
                let range = c.max - c.min;
                let s = if range.is_finite() && range > 0.0 {
                    range.min(r.controls[i].abs().max(0.1 * range))
                } else {
                    r.controls[i].abs().max(1.0)
                };
                (self.controls[i] - r.controls[i]).abs() / s
            })
            .fold(0.0, f64::max);
        let terms = [
            dv,
            rel_change(self.rho, r.rho),
            rel_change(self.a, r.a),
            dg,
            (self.h - r.h).abs() / h_scale,
            dw,
            du,
        ];
        terms.iter().sum()
    }
}

/// Along-trajectory fixed-step stability monitor (R4; module docs §9). It accumulates the
/// growth `Σ ln|R(dt·λ)|` that the step size imposes on the worst decaying mode of the current
/// linearisation (held piecewise constant between linearisations; contraction is not
/// credited), and the run fails once the accumulated growth exceeds a factor 2 — the criterion
/// the initial-state check applies to the whole run.
struct StabilityMonitor {
    method: FixedMethod,
    last_step: usize,
    reference: Schedule,
    /// Length scale ℓ of the rate criterion (m).
    ell: f64,
    /// Altitude scale of the altitude criterion (m).
    h_scale: f64,
    ln_g: f64,
    lam: nalgebra::Complex<f64>,
    allowed: f64,
    lam_scale: f64,
    exposure: f64,
    /// Absolute per-step growth tolerance of the allowance floor (R5-1).
    eta: f64,
    /// Number of linearisations so far (cost diagnostics and tests).
    linearisations: usize,
}

impl StabilityMonitor {
    #[allow(clippy::too_many_arguments)]
    fn new(
        model: &AircraftDynamicsModel,
        env: &dyn Environment,
        method: FixedMethod,
        cmd: &[f64],
        x: &[f64],
        h: f64,
        n_steps: usize,
    ) -> Self {
        let j = model.inertia();
        let i_max = j[(0, 0)].max(j[(1, 1)]).max(j[(2, 2)]);
        let mut m = Self {
            method,
            last_step: 0,
            reference: Schedule::sample(model, env, cmd, 0.0, x),
            ell: (3.0 * i_max / model.mass.mass).sqrt(),
            h_scale: model.altitude_scale(),
            ln_g: 0.0,
            lam: nalgebra::Complex::new(0.0, 0.0),
            allowed: MONITOR_REL_CHANGE,
            lam_scale: f64::INFINITY,
            exposure: 0.0,
            eta: MONITOR_ABS_GROWTH / n_steps.max(1) as f64,
            linearisations: 0,
        };
        m.relinearise(model, env, cmd, 0.0, x, h, 0, m.reference);
        m
    }

    #[allow(clippy::too_many_arguments)]
    fn relinearise(
        &mut self,
        model: &AircraftDynamicsModel,
        env: &dyn Environment,
        cmd: &[f64],
        t: f64,
        x: &[f64],
        h: f64,
        step: usize,
        now: Schedule,
    ) {
        self.reference = now;
        self.last_step = step;
        self.linearisations += 1;
        match monitor_linearise(model, env, self.method, cmd, t, x, h, self.eta) {
            Some(l) => {
                self.ln_g = l.ln_g;
                self.lam = l.lam;
                self.allowed = l.allowed;
                self.lam_scale = l.lam_scale;
            }
            None => {
                self.ln_g = 0.0;
                self.allowed = MONITOR_REL_CHANGE;
                self.lam_scale = f64::INFINITY;
            }
        }
    }

    /// Called before step `step` (state `x` at time `t`, commands `cmd` held over the step).
    #[allow(clippy::too_many_arguments)]
    fn before_step(
        &mut self,
        model: &AircraftDynamicsModel,
        env: &dyn Environment,
        cmd: &[f64],
        t: f64,
        x: &[f64],
        h: f64,
        step: usize,
    ) -> Result<()> {
        if step > 0 {
            let now = Schedule::sample(model, env, cmd, t, x);
            // re-linearise at once (no minimum gap, R4-2) when the change exceeds the
            // margin-scaled allowance (R4-1), and in any case every MONITOR_MAX_GAP steps
            let r = now.change(
                &self.reference,
                model,
                self.ell,
                self.h_scale,
                self.lam_scale,
            );
            if step - self.last_step >= MONITOR_MAX_GAP || r > self.allowed {
                self.relinearise(model, env, cmd, t, x, h, step, now);
            }
        }
        if self.ln_g > 0.0 {
            self.exposure += self.ln_g;
            if self.exposure > std::f64::consts::LN_2 {
                let lo = largest_stable_step(self.method, self.lam, h);
                let v = self.reference.v_air.norm();
                return Err(DynamicsError::Simulation {
                    t,
                    reason: format!(
                        "fixed step dt = {h} s left the {:?} stability region along the \
                         trajectory: the decaying mode λ = {:.4e} {:+.4e}i of the linearisation \
                         at t = {t} s (airspeed {v:.4} m/s) is amplified by |R(dt·λ)| = {:.4} \
                         per step, and the accumulated growth of a physically decaying mode has \
                         exceeded a factor 2. Results would be numerically wrong. Use \
                         dt ≤ {lo:.4e} s or the adaptive Dopri5 integrator. That bound is exact \
                         for this mode at this linearisation only: a smaller dt is needed if \
                         another mode is nearly as critical or the flight condition keeps \
                         changing (e.g. accelerating in a dive), where Dopri5 is preferable",
                        self.method,
                        self.lam.re,
                        self.lam.im,
                        self.ln_g.exp()
                    ),
                });
            }
        }
        Ok(())
    }
}

fn simulate_once(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    commands: &dyn CommandSource,
    x0: &[f64],
    opts: &SimOptions,
) -> Result<Telemetry> {
    simulate_once_counted(model, env, commands, x0, opts).map(|(t, _)| t)
}

/// [`simulate_once`] and the number of stability-monitor linearisations (0 without monitor).
fn simulate_once_counted(
    model: &AircraftDynamicsModel,
    env: &dyn Environment,
    commands: &dyn CommandSource,
    x0: &[f64],
    opts: &SimOptions,
) -> Result<(Telemetry, usize)> {
    if x0.len() != model.n_states() || x0.iter().any(|v| !v.is_finite()) {
        return Err(DynamicsError::InvalidInput(format!(
            "initial state must have {} finite entries",
            model.n_states()
        )));
    }
    if !(opts.dt > 0.0 && opts.dt.is_finite() && opts.duration >= 0.0 && opts.duration.is_finite())
    {
        return Err(DynamicsError::InvalidInput(
            "need dt > 0 and duration ≥ 0".into(),
        ));
    }
    let nf = opts.duration / opts.dt;
    let n = nf.round() as usize;
    if (nf - n as f64).abs() > 1e-9 * nf.max(1.0) {
        return Err(DynamicsError::InvalidInput(
            "duration must be an integer multiple of dt".into(),
        ));
    }
    check_fixed_step_stability(model, env, commands, x0, opts, n)?;
    let sys = VehicleOde {
        model,
        env,
        commands,
    };
    let dim = model.n_states();
    let nc = model.controls().len();
    let mut x = x0.to_vec();
    let mut xdot = vec![0.0; dim];
    let mut cmd = vec![0.0; nc];
    let every = opts.output_every;
    let cap = n.checked_div(every).unwrap_or(0) + 2;
    let mut rec = Recorder::new(model, cap);
    let ev = sys.evaluate(0.0, &x, &mut cmd, &mut xdot);
    rec.record(model, 0.0, &x, &ev, &cmd, quat_norm(&x));
    let mut max_qerr: f64 = 0.0;
    let mut fixed_ws = FixedWorkspace::new(N_RIGID);
    let mut dp = match opts.integrator {
        Integrator::Dopri5 { rtol, atol } => Some(Dopri5::new(
            N_RIGID,
            Dopri5Options {
                rtol,
                atol,
                ..Default::default()
            },
        )?),
        _ => None,
    };
    let mut xn = vec![0.0; N_RIGID];
    let mut x_start = vec![0.0; dim];
    let mut steps = 0usize;
    let mut stopped = false;
    let mut held = vec![0.0; nc];
    let mut monitor = fixed_method(opts.integrator).filter(|_| n > 0).map(|m| {
        commands.commands(0.0, &mut held);
        StabilityMonitor::new(model, env, m, &held, &x, opts.dt, n)
    });
    for i in 0..n {
        let t = i as f64 * opts.dt;
        let t1 = (i + 1) as f64 * opts.dt;
        // Zero-order hold: commands sampled at the step start and held over the step, so the
        // right-hand side is smooth within every step (no input discontinuity inside a step).
        commands.commands(t, &mut held);
        if let Some(mon) = monitor.as_mut() {
            mon.before_step(model, env, &held, t, &x, opts.dt, i)?;
        }
        x_start.copy_from_slice(&x);
        let rsys = RigidExactActuators {
            model,
            env,
            cmd: &held,
            t_start: t,
            x_start: &x_start,
        };
        match opts.integrator {
            Integrator::Euler | Integrator::Heun | Integrator::Rk4 => {
                let m = fixed_method(opts.integrator).expect("fixed-step method");
                step_fixed(&rsys, m, t, &mut x[..N_RIGID], t1 - t, &mut fixed_ws)?;
                steps += 1;
            }
            Integrator::Dopri5 { .. } => {
                let d = dp.as_mut().expect("constructed above");
                let st = d.integrate(&rsys, t, &x[..N_RIGID], t1, &mut xn, |_| {
                    ControlFlow::Continue(())
                })?;
                steps += st.n_accepted;
                x[..N_RIGID].copy_from_slice(&xn);
            }
        }
        model.actuator_exact_states(&x_start, &held, t1 - t, &mut x);
        if x.iter().any(|v| !v.is_finite()) {
            return Err(DynamicsError::Simulation {
                t: t1,
                reason: "non-finite state".into(),
            });
        }
        let qn = quat_norm(&x);
        if opts.renormalize_quaternion {
            max_qerr =
                max_qerr.max(renormalize(&mut x).map_err(|e| DynamicsError::Simulation {
                    t: t1,
                    reason: e.to_string(),
                })?);
        } else {
            max_qerr = max_qerr.max((qn - 1.0).abs());
        }
        let last = i + 1 == n;
        let below = opts.stop_below_altitude.is_some_and(|h| -x[2] < h);
        if (every > 0 && (i + 1) % every == 0) || last || below {
            // telemetry convention (module docs): commands sampled at t1
            let ev = sys.evaluate(t1, &x, &mut cmd, &mut xdot);
            rec.record(model, t1, &x, &ev, &cmd, qn);
        }
        if below {
            stopped = true;
            break;
        }
    }
    let any = rec.flags.iter().fold(0, |a, f| a | f);
    let telemetry = Telemetry {
        channels: rec.channels,
        flags: rec.flags,
        any_flags: any,
        trim: None,
        steps,
        max_quat_norm_error: max_qerr,
        stopped_early: stopped,
        error_estimate: None,
        physics_revision: crate::PHYSICS_REVISION,
    };
    Ok((telemetry, monitor.map_or(0, |m| m.linearisations)))
}

/// Run a scenario.
pub fn simulate(model: &AircraftDynamicsModel, sc: &Scenario) -> Result<Telemetry> {
    sc.environment.validate()?;
    let env = &sc.environment;
    let nc = model.controls().len();
    let base_from = |m: &BTreeMap<String, f64>| -> Result<Vec<f64>> {
        let mut b = model.default_controls();
        for (k, v) in m {
            b[model
                .control_index(k)
                .map_err(|e| DynamicsError::InvalidInput(e.to_string()))?] = *v;
        }
        Ok(b)
    };
    let (x0, base, tr) = match &sc.initial {
        Initial::Trim { spec } => {
            let r = trim(model, env, spec)?;
            let base = r.control_vector(model);
            (r.state.clone(), base, Some(r))
        }
        Initial::State { state, controls } => (state.clone(), base_from(controls)?, None),
        Initial::Euler {
            position_ned,
            velocity_body,
            euler,
            rates,
            controls,
        } => {
            let base = base_from(controls)?;
            let x = state_from_euler(model, *position_ned, *velocity_body, *euler, *rates, &base);
            (x, base, None)
        }
    };
    debug_assert_eq!(base.len(), nc);
    let sched = InputSchedule::new(model, base, &sc.inputs)?;
    let opts = SimOptions {
        dt: sc.dt,
        duration: sc.duration,
        integrator: sc.integrator,
        output_every: sc.output_every,
        renormalize_quaternion: sc.renormalize_quaternion,
        stop_below_altitude: sc.stop_below_altitude,
        error_estimate: sc.error_estimate,
    };
    let mut tel = simulate_with(model, env, &sched, &x0, &opts)?;
    tel.trim = tr;
    Ok(tel)
}

/// Build a full state from Euler-angle quantities; actuator states set to `controls` (model
/// order, saturated to limits).
pub fn state_from_euler(
    model: &AircraftDynamicsModel,
    position_ned: [f64; 3],
    velocity_body: [f64; 3],
    euler: [f64; 3],
    rates: [f64; 3],
    controls: &[f64],
) -> Vec<f64> {
    let q = aeroforge_core::rotation::quat_from_euler321(euler[0], euler[1], euler[2]);
    let qa = aeroforge_core::rotation::quat_to_array(&q);
    let mut x = vec![0.0; model.n_states()];
    x[..3].copy_from_slice(&position_ned);
    x[3..6].copy_from_slice(&velocity_body);
    x[6..10].copy_from_slice(&qa);
    x[10..13].copy_from_slice(&rates);
    for (i, c) in model.controls().iter().enumerate() {
        if let Some(k) = c.state_index {
            x[k] = c.saturate(controls[i]);
        }
    }
    x
}

/// Flag names set in `f`.
pub fn flag_names(f: u32) -> Vec<&'static str> {
    flags::ALL
        .iter()
        .filter(|(_, b)| f & b != 0)
        .map(|(n, _)| *n)
        .collect()
}

#[cfg(test)]
mod monitor_tests {
    //! Unit tests of the stability monitor's trigger inputs (R4-3) and of its margin-scaled
    //! allowance (R4-1). Reference values: relative changes set by construction, and the RK4
    //! real-axis stability boundary `z* = −2.785293563…` (`|R(z*)| = 1`), computed here by
    //! bisection on the polynomial itself, independently of `mode_allowance`.
    use super::*;
    use crate::model::{ElementSpec, ModelSpec};
    use aeroforge_core::Vec3;
    use nalgebra::Complex;

    fn ga_spec() -> ModelSpec {
        let p = format!("{}/tests/data/academic_ga.json", env!("CARGO_MANIFEST_DIR"));
        serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
    }

    /// Environment with settable gravity magnitude, speed of sound and a linear wind field
    /// `w(p) = G·p` (NED).
    struct Env {
        g: f64,
        a: f64,
        grad: nalgebra::Matrix3<f64>,
    }
    impl Environment for Env {
        fn atmosphere(&self, h: f64) -> crate::environment::AtmosphereSample {
            let mut s = StandardEnvironment::default().atmosphere(h);
            s.speed_of_sound = self.a;
            s
        }
        fn gravity_ned(&self, _p: &Vec3) -> Vec3 {
            Vec3::new(0.0, 0.0, self.g)
        }
        fn wind_ned(&self, _t: f64, p: &Vec3) -> Vec3 {
            self.grad * p
        }
    }

    fn base() -> Env {
        Env {
            g: 9.80665,
            a: 336.4,
            grad: nalgebra::Matrix3::zeros(),
        }
    }

    fn state(m: &AircraftDynamicsModel) -> Vec<f64> {
        let mut x = vec![0.0; m.n_states()];
        x[2] = -1000.0;
        x[3] = 50.0;
        x[6] = 1.0;
        x
    }

    fn change(m: &AircraftDynamicsModel, e0: &Env, e1: &Env, x1: &[f64], lam: f64) -> f64 {
        let cmd = vec![0.0; m.controls().len()];
        let s0 = Schedule::sample(m, e0, &cmd, 0.0, &state(m));
        let s1 = Schedule::sample(m, e1, &cmd, 0.0, x1);
        s1.change(&s0, m, 1.0, m.altitude_scale(), lam)
    }

    #[test]
    fn r4_3_trigger_inputs() {
        let m = AircraftDynamicsModel::from_spec(ga_spec()).unwrap();
        let e0 = base();
        let x = state(&m);
        assert_eq!(change(&m, &e0, &base(), &x, 100.0), 0.0);
        // speed of sound −10 %: change 0.1
        let e = Env {
            a: 0.9 * e0.a,
            ..base()
        };
        assert!((change(&m, &e0, &e, &x, 100.0) - 0.1).abs() < 1e-12);
        // gravity magnitude +10 %: change 0.1
        let e = Env {
            g: 1.1 * e0.g,
            ..base()
        };
        assert!((change(&m, &e0, &e, &x, 100.0) - 0.1).abs() < 1e-12);
        // wind gradient ∂w_N/∂p_D = 5 s⁻¹ at p = 0, where the wind itself stays zero:
        // ‖ΔG‖/|λ| = 5/100
        let mut e = base();
        e.grad[(0, 2)] = 5.0;
        let mut x0 = x.clone();
        x0[2] = 0.0;
        let cmd = vec![0.0; m.controls().len()];
        let s0 = Schedule::sample(&m, &e0, &cmd, 0.0, &x0);
        let s1 = Schedule::sample(&m, &e, &cmd, 0.0, &x0);
        assert_eq!(
            (s1.v_air - s0.v_air).norm(),
            0.0,
            "wind value unchanged at p = 0"
        );
        let r = s1.change(&s0, &m, 1.0, m.altitude_scale(), 100.0);
        assert!((r - 0.05).abs() < 1e-9, "{r}");
        // altitude: 10 km default scale without altitude-tabulated elements
        assert_eq!(m.altitude_scale(), crate::model::DEFAULT_ALTITUDE_SCALE);
    }

    #[test]
    fn r4_3_altitude_scale_from_propulsion_breakpoints() {
        let mut spec = ga_spec();
        for e in &mut spec.elements {
            if let ElementSpec::PropulsionTable { table, .. } = e {
                for en in &mut table.engines {
                    assert_eq!(en.axes.altitude.len(), 1);
                    en.axes.altitude = vec![0.0, 250.0, 1000.0];
                    let tri = |v: &Vec<f64>| v.iter().flat_map(|&a| [a, a, a]).collect();
                    en.thrust = tri(&en.thrust);
                    en.fuel_flow = tri(&en.fuel_flow);
                    en.power_draw = tri(&en.power_draw);
                    en.torque = en.torque.as_ref().map(tri);
                }
            }
        }
        let m = AircraftDynamicsModel::from_spec(spec).unwrap();
        assert_eq!(m.altitude_scale(), 250.0);
        let e = base();
        let mut x1 = state(&m);
        x1[2] -= 25.0; // climb 25 m: a tenth of the smallest breakpoint spacing
        let r = change(&m, &e, &e, &x1, 100.0);
        // `Env` keeps a, g and wind fixed; the US 1976 density changes too: subtract it
        let d_rho = rel_change(e.atmosphere(1025.0).density, e.atmosphere(1000.0).density);
        assert!((r - d_rho - 0.1).abs() < 1e-12, "{r} {d_rho}");
    }

    /// Own real-axis RK4 boundary: `|R(x)| = 1` for x < 0 by bisection on the polynomial.
    fn rk4_boundary() -> f64 {
        let r = |x: f64| 1.0 + x + x * x / 2.0 + x.powi(3) / 6.0 + x.powi(4) / 24.0;
        let (mut lo, mut hi) = (-3.0, -2.0); // R(-3) = 1.375, R(-2) = 1/3
        for _ in 0..200 {
            let mid = 0.5 * (lo + hi);
            if r(mid).abs() > 1.0 {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        hi
    }

    #[test]
    fn r4_1_margin_scaled_allowance() {
        let zb = rk4_boundary();
        assert!((zb + 2.785_293_563).abs() < 1e-8, "{zb}");
        let m = FixedMethod::Rk4;
        // far inside: the cap
        assert_eq!(
            mode_allowance(m, Complex::new(-0.5, 0.0), 0.0).1,
            MONITOR_REL_CHANGE
        );
        // near the boundary (M2's z ≈ −2.76): a third of the radial distance
        let z = -2.76;
        let (ln_g, a) = mode_allowance(m, Complex::new(z, 0.0), 0.0);
        assert!(ln_g < 0.0);
        let want = (zb / z - 1.0) / 3.0;
        assert!((a - want).abs() < 1e-8, "{a} vs {want}");
        // amplified: ln|R| / (3 |z R'/R|), checked against a finite difference of ln|R(s z)|
        let z = Complex::new(-2.9, 0.0);
        let (ln_g, a) = mode_allowance(m, z, 0.0);
        let lnr = |s: f64| stability_function(m, z * s).norm().ln();
        let sens = (lnr(1.0 + 1e-6) - lnr(1.0 - 1e-6)) / 2e-6;
        assert!((ln_g - lnr(1.0)).abs() < 1e-14);
        assert!((a - ln_g / (3.0 * sens.abs())).abs() < 1e-6 * a, "{a}");
        // tiny |z|: ln|R| accurate (no cancellation) and the cap applies
        let (ln_g, a) = mode_allowance(m, Complex::new(-1e-12, 0.0), 0.0);
        assert!((ln_g + 1e-12).abs() < 1e-20, "{ln_g}");
        assert_eq!(a, MONITOR_REL_CHANGE);
    }

    /// R5-1: the allowance floor. At the RK4 boundary `|R(z*)| = 1` the bare rule allows no
    /// change at all; with `eta` it allows `eta/|S|` (S by a central difference of
    /// `ln|R(s z)|`, independent of `mode_allowance`), and a radial change of that size moves
    /// `ln|R|` by at most `eta` (to 1e-3 relative: the second-order term is O(a²)).
    #[test]
    fn r5_1_allowance_floor_at_the_boundary() {
        let m = FixedMethod::Rk4;
        let z = Complex::new(rk4_boundary(), 0.0);
        let (ln_g0, a0) = mode_allowance(m, z, 0.0);
        assert!(ln_g0.abs() < 1e-12 && a0 < 1e-9, "{ln_g0} {a0}");
        let lnr = |s: f64| stability_function(m, z * s).norm().ln();
        let sens = ((lnr(1.0 + 1e-6) - lnr(1.0 - 1e-6)) / 2e-6).abs();
        for eta in [1e-3, 1e-5, 1e-7] {
            let (_, a) = mode_allowance(m, z, eta);
            assert!((a - eta / sens).abs() <= 1e-6 * a, "{a} vs {}", eta / sens);
            for s in [1.0 + a, 1.0 - a] {
                assert!((lnr(s) - lnr(1.0)).abs() <= eta * (1.0 + 1e-3));
            }
        }
        // a complex mode on the boundary: same bound along its ray
        let theta: f64 = 2.0;
        let mut r = 2.5;
        for _ in 0..200 {
            let zz = Complex::from_polar(r, theta);
            r *= stability_function(m, zz).norm().powf(-0.2);
        }
        let zc = Complex::from_polar(r, theta);
        let (_, a) = mode_allowance(m, zc, 1e-4);
        let lnc = |s: f64| stability_function(m, zc * s).norm().ln();
        assert!((lnc(1.0 + a) - lnc(1.0)).abs() <= 1e-4 * (1.0 + 1e-3));
        // the floor never exceeds the cap, and far inside the region the cap still applies
        assert_eq!(mode_allowance(m, z, 10.0).1, MONITOR_REL_CHANGE);
        assert_eq!(
            mode_allowance(m, Complex::new(-0.5, 0.0), 1e-4).1,
            MONITOR_REL_CHANGE
        );
    }

    fn stiff_roll_ga() -> AircraftDynamicsModel {
        let mut s = ga_spec();
        for e in &mut s.elements {
            if let ElementSpec::Derivatives { derivatives, .. } = e {
                derivatives.Cl_p *= 10.0;
            }
        }
        AircraftDynamicsModel::from_spec(s).unwrap()
    }

    /// R5-1 (verifier test `r5_t1`, made deterministic): a trimmed stiff-roll GA run with RK4
    /// at the step where the monitor's own linearisation puts the stiffest decaying mode on
    /// the boundary (`|R(dt·λ)| = 1`), 347 steps, roll-rate perturbation 0.002 rad/s. Before
    /// the floor it re-linearised on 302 of 347 steps (scratch counter, report §16.5) against 6
    /// at 0.999 × that dt. Criterion (fixed before running): at most twice the number of
    /// linearisations of the identical run at 0.999 × dt, and both runs accepted.
    #[test]
    fn r5_1_no_thrashing_at_the_boundary_dt() {
        let m = stiff_roll_ga();
        let env = StandardEnvironment::default();
        let tr = trim(&m, &env, &TrimSpec::straight_level(50.0, 1000.0)).unwrap();
        let (xt, u) = (tr.state.clone(), tr.control_vector(&m));
        let lam = rigid_eigenvalues(&m, &env, &u, 0.0, &xt)
            .unwrap()
            .into_iter()
            .filter(|l| l.re < 0.0)
            .max_by(|a, b| a.norm().total_cmp(&b.norm()))
            .unwrap();
        let (mut lo, mut hi) = (0.5 / lam.norm(), 3.2 / lam.norm());
        for _ in 0..200 {
            let mid = 0.5 * (lo + hi);
            if stability_function(FixedMethod::Rk4, lam * mid).norm() < 1.0 {
                lo = mid;
            } else {
                hi = mid;
            }
        }
        let dt_b = lo;
        let sched = InputSchedule::new(&m, u.clone(), &BTreeMap::new()).unwrap();
        let mut x0 = xt.clone();
        x0[10] += 0.002;
        let count = |dt: f64| {
            let o = SimOptions {
                dt,
                duration: 347.0 * dt,
                integrator: Integrator::Rk4,
                output_every: 0,
                renormalize_quaternion: true,
                stop_below_altitude: None,
                error_estimate: false,
            };
            simulate_once_counted(&m, &env, &sched, &x0, &o).unwrap().1
        };
        let (nb, ni) = (count(dt_b), count(0.999 * dt_b));
        eprintln!(
            "[measure] R5-1: linearisations at the boundary dt {dt_b:e}: {nb}; at 0.999 dt: {ni}"
        );
        assert!(nb <= 2 * ni, "{nb} vs {ni}");
    }

    /// Issue #85 F3: the refusal band implied by the allowance constants (derivation in the
    /// doc comment of `MONITOR_ABS_GROWTH`). With a margin rule that bounds the per-step error
    /// by `H/k` of the held growth (`k = MONITOR_MARGIN_SAFETY`), `H ∈ [T k/(k+1), T k/(k−1)]`;
    /// the floor adds at most `F = MONITOR_ABS_GROWTH` in total, so
    /// `X ∈ [E k/(k+1) − F, E k/(k−1) + F]` and refusal at `X > ln 2` happens for
    /// `E ∈ [(ln 2 − F)(k−1)/k, (ln 2 + F)(k+1)/k]`. Reference: `[5/9, 14/9]·ln 2` for
    /// `k = 3`, `F = ln 2/6` (hand derivation), which must lie inside the oracle band
    /// `[ln √2, ln 4]` (report §14.1). Tolerance: 4 ulp of the band ends (a few roundings).
    #[test]
    fn f3_refusal_band_inside_the_oracle_band() {
        let (k, f, ln2) = (
            MONITOR_MARGIN_SAFETY,
            MONITOR_ABS_GROWTH,
            std::f64::consts::LN_2,
        );
        let lo = (ln2 - f) * (k - 1.0) / k;
        let hi = (ln2 + f) * (k + 1.0) / k;
        let tol = 4.0 * f64::EPSILON * ln2 * 2.0;
        assert!((lo - 5.0 / 9.0 * ln2).abs() < tol, "{lo}");
        assert!((hi - 14.0 / 9.0 * ln2).abs() < tol, "{hi}");
        assert!(
            lo > 0.5 * ln2 && hi < 2.0 * ln2,
            "[{lo}, {hi}] not inside [ln √2, ln 4]"
        );
        // the doc comment states the re-derived band, not the superseded [5/8, 7/4]
        let src = include_str!("sim.rs");
        let doc = &src[src.find("/// Why this floor is safe").unwrap()
            ..src.find("const MONITOR_ABS_GROWTH").unwrap()];
        assert!(doc.contains("(5/9)·ln 2") && doc.contains("(14/9)·ln 2"));
        assert!(!doc.contains("(5/8)·ln 2") && !doc.contains("(7/4)·ln 2"));
    }
}
