//! Force-element abstraction: the 6-DOF is a general rigid body that sums forces and moments
//! from a list of force elements (aero table, rotor/propeller, buoyancy, gear).
//!
//! Each element receives an [`EvalContext`] (air data, body rates, gravity, effective control
//! positions) and **adds** its contribution to an [`ElementOutput`]: force in body axes and
//! moment about the CG in body axes. Elements whose force depends on α̇ (aero `CL_α̇`, `Cm_α̇`)
//! report that dependence separately (`*_per_alpha_dot`, per rad/s) so the equations of
//! motion can solve the implicit α̇ coupling exactly (see `model.rs`).
//!
//! Extension point: implement [`ForceElement`] for new physics (ground contact, slung loads,
//! blade-element rotors …) and add it with `AircraftDynamicsModel::push_element`.
use crate::environment::AtmosphereSample;
use aeroforge_core::Vec3;

/// Telemetry/validity flags (bit set). A flag means the sample was clamped or a model was used
/// outside its documented validity domain; it never means data were extrapolated silently.
pub mod flags {
    /// α outside the aero model validity range (clamped for coefficient lookup).
    pub const ALPHA_CLAMPED: u32 = 1 << 0;
    /// β outside validity (clamped).
    pub const BETA_CLAMPED: u32 = 1 << 1;
    /// Mach outside validity (clamped).
    pub const MACH_CLAMPED: u32 = 1 << 2;
    /// A control deflection outside its aero-table axis (clamped).
    pub const CONTROL_TABLE_CLAMPED: u32 = 1 << 3;
    /// Propulsion table query (throttle, airspeed, altitude) outside its axes (clamped).
    pub const PROPULSION_CLAMPED: u32 = 1 << 4;
    /// Altitude outside the atmosphere model domain (clamped).
    pub const ATMOSPHERE_OUT_OF_DOMAIN: u32 = 1 << 5;
    /// Airspeed below `V_MIN_AERO`: α, β set to 0, airspeed-normalised aero terms omitted.
    pub const LOW_AIRSPEED: u32 = 1 << 6;
    /// Rotor outside the validity of its blade-element / momentum model: descent through the
    /// vortex-ring range, blade stall (mean or 0.75 R lift coefficient above `cl_max`), edgewise
    /// advance ratio above `mu_max`, no positive-thrust solution, or a root on a jump of the
    /// empirical inflow law (module `rotor`).
    pub const ROTOR_VALIDITY: u32 = 1 << 7;
    /// α̇ terms were dropped for this sample: the implicit α̇ equation was (near-)singular, or
    /// α is undefined because the air velocity has (almost) no component in the symmetry plane
    /// (`u_r² + w_r² ≤ V_MIN_AERO²` while `V ≥ V_MIN_AERO`, near-pure sideslip).
    pub const ALPHA_DOT_SINGULAR: u32 = 1 << 8;
    /// A control command exceeded its position limit (saturated).
    pub const CONTROL_POSITION_LIMIT: u32 = 1 << 9;
    /// An actuator was rate limited.
    pub const CONTROL_RATE_LIMIT: u32 = 1 << 10;
    /// A nondimensional rate (`p̂`, `q̂`, `r̂` or `α̇̂`) exceeded the aero model's
    /// `validity.nondim_rate_max`; the rate term was evaluated at the bound.
    pub const NONDIM_RATE_CLAMPED: u32 = 1 << 11;

    /// A nondimensional rate (`p̂`, `q̂`, `r̂` or `α̇̂`) exceeded the aero model's
    /// `validity.nondim_rate_validated` (default 0.25): outside the rate range of validated
    /// damping data (flagged unvalidated); the value is used unchanged up to the clamp.
    pub const NONDIM_RATE_UNVALIDATED: u32 = 1 << 12;

    /// A rotor without an explicit `cl_max` (so using the high-Reynolds default 1.7) runs at a
    /// 0.75 R section Reynolds number below `rotor::CL_MAX_DEFAULT_MIN_RE` (2.5·10⁶, where the
    /// default stops exceeding the NACA 0012 data of McCroskey 1987 Fig. 13 by more than 10 %):
    /// its blade stall flag fires too late (low-Re sections stall near `C_l` ≈ 0.84–1.25, and
    /// ≈ 1.3–1.5 at Re = 10⁶–2·10⁶). Set the rotor's `cl_max` (O-R3-1, R4-4).
    pub const ROTOR_CL_MAX_DEFAULT_LOW_RE: u32 = 1 << 13;

    /// `(name, bit)` pairs for telemetry consumers.
    pub const ALL: [(&str, u32); 14] = [
        ("alpha_clamped", ALPHA_CLAMPED),
        ("beta_clamped", BETA_CLAMPED),
        ("mach_clamped", MACH_CLAMPED),
        ("control_table_clamped", CONTROL_TABLE_CLAMPED),
        ("propulsion_clamped", PROPULSION_CLAMPED),
        ("atmosphere_out_of_domain", ATMOSPHERE_OUT_OF_DOMAIN),
        ("low_airspeed", LOW_AIRSPEED),
        ("rotor_validity", ROTOR_VALIDITY),
        ("alpha_dot_singular", ALPHA_DOT_SINGULAR),
        ("control_position_limit", CONTROL_POSITION_LIMIT),
        ("control_rate_limit", CONTROL_RATE_LIMIT),
        ("nondim_rate_clamped", NONDIM_RATE_CLAMPED),
        ("nondim_rate_unvalidated", NONDIM_RATE_UNVALIDATED),
        ("rotor_cl_max_default_low_re", ROTOR_CL_MAX_DEFAULT_LOW_RE),
    ];
}

/// Airspeed (m/s) below which α, β are undefined and the aero elements are skipped (flagged
/// `LOW_AIRSPEED`).
///
/// The cutoff is a (small) discontinuity, kept deliberately and bounded: every aero force and
/// moment is `q̄·S·(coefficient)` with all coefficients bounded — α, β and Mach are clamped to
/// the validity box, and the nondimensional rates (including `α̇̂`) to
/// `validity.nondim_rate_max` — so the force just above the cutoff is at most
/// `½ρV_MIN²·S·max|C| ≤ 6.2e-7 Pa · S · max|C|` at sea level (e.g. ≈ 4e-5 N for the
/// 16 m² academic GA model with |C| ≤ 4), and it vanishes as `V²` towards the cutoff.
pub const V_MIN_AERO: f64 = 1e-3;

/// Inputs to a force element at one evaluation.
#[derive(Debug, Clone, Copy)]
pub struct EvalContext<'a> {
    /// Time (s).
    pub t: f64,
    /// Geometric altitude (m).
    pub altitude: f64,
    /// Atmosphere at the CG.
    pub atmosphere: AtmosphereSample,
    /// Air-relative velocity of the CG in body axes (m/s).
    pub v_rel_b: Vec3,
    /// Airspeed |v_rel_b| (m/s).
    pub airspeed: f64,
    /// Angle of attack (rad); 0 if `airspeed < V_MIN_AERO`.
    pub alpha: f64,
    /// Sideslip (rad); 0 if `airspeed < V_MIN_AERO`.
    pub beta: f64,
    /// Mach number.
    pub mach: f64,
    /// Dynamic pressure ½ρV² (Pa).
    pub qbar: f64,
    /// Body angular rate w.r.t. NED (rad/s).
    pub omega_b: Vec3,
    /// Gravitational acceleration in body axes (m/s²).
    pub gravity_b: Vec3,
    /// Effective control positions in model order (units per control definition).
    pub controls: &'a [f64],
}

/// Accumulated element output (all elements add into one instance).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ElementOutput {
    /// Force, body axes (N).
    pub force_b: Vec3,
    /// Moment about the CG, body axes (N·m).
    pub moment_b: Vec3,
    /// ∂force/∂α̇ (N per rad/s), body axes.
    pub force_per_alpha_dot: Vec3,
    /// ∂moment/∂α̇ (N·m per rad/s), body axes, about CG.
    pub moment_per_alpha_dot: Vec3,
    /// Largest |α̇| (rad/s) for which the α̇ terms are linear: elements that report α̇ terms
    /// lower it to `nondim_rate_max·2V/c̄`; beyond it the α̇ terms are evaluated at the bound
    /// (flag `NONDIM_RATE_CLAMPED`). With several elements the smallest bound applies to all
    /// (conservative). `+∞` when no element limits it.
    pub alpha_dot_limit: f64,
    /// Largest |α̇| (rad/s) inside the validated rate range of the α̇ data
    /// (`nondim_rate_validated·2V/c̄`, smallest over the elements); beyond it the sample is
    /// flagged `NONDIM_RATE_UNVALIDATED`. `+∞` when no element limits it.
    pub alpha_dot_validated_limit: f64,
    /// Validity flags ([`flags`]).
    pub flags: u32,
    /// Fuel mass flow (kg/s); mass is *not* depleted by the 6-DOF (constant-mass model).
    pub fuel_flow: f64,
    /// Power drawn from the energy source or delivered to rotors (W).
    pub power: f64,
    /// Total propulsive thrust magnitude summed over engines/rotors (N, informational).
    pub thrust: f64,
}

impl Default for ElementOutput {
    fn default() -> Self {
        Self {
            force_b: Vec3::zeros(),
            moment_b: Vec3::zeros(),
            force_per_alpha_dot: Vec3::zeros(),
            moment_per_alpha_dot: Vec3::zeros(),
            alpha_dot_limit: f64::INFINITY,
            alpha_dot_validated_limit: f64::INFINITY,
            flags: 0,
            fuel_flow: 0.0,
            power: 0.0,
            thrust: 0.0,
        }
    }
}

/// A source of external force and moment on the rigid body.
pub trait ForceElement: Send + Sync + std::fmt::Debug {
    /// Element identifier (for reports).
    fn name(&self) -> &str;
    /// Add this element's contribution to `out`. Must not allocate.
    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput);
}
