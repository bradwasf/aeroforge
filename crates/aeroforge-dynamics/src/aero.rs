//! Aerodynamic force elements: contract-v1 aero tables and classical linear stability
//! derivatives.
//!
//! Coefficient buildup (docs/contracts/aero-table.md):
//! `C = C_base(α, β, M) + Σ_controls ΔC(α, M, δ) + Σ C_rate(α, M)·(nondimensional rate)`,
//! with `p̂ = p b/(2V)`, `q̂ = q c̄/(2V)`, `r̂ = r b/(2V)`, `α̇̂ = α̇ c̄/(2V)`.
//!
//! Forces: `CL`, `CD` are resolved in **stability axes** (lift ⟂ to the projection of the
//! relative wind on the symmetry plane, drag opposite to it), `CY` along body y. Stability → body
//! (Stevens, Lewis & Johnson 2016, ch. 2, `C_bs = R_y(−α)`):
//!
//! ```text
//! X = q̄S(−CD cos α + CL sin α),  Y = q̄S·CY,  Z = q̄S(−CD sin α − CL cos α)
//! ```
//! Moments about the moment reference point (MRP): `L = q̄Sb·Cl`, `M = q̄Sc̄·Cm`,
//! `N = q̄Sb·Cn`, transferred to the CG with `M_cg = M_mrp + r_mrp × F`, where `r_mrp` is the
//! body-axis vector from the CG to the MRP (`r = D(r_struct,mrp − r_struct,cg)`).
//!
//! Validity: α, β and Mach are clamped to the declared `validity` box for coefficient lookup
//! and the sample is flagged. The force *transform* uses the true α (geometry is exact).
use crate::element::{ElementOutput, EvalContext, ForceElement, V_MIN_AERO, flags};
use crate::error::{DynamicsError, Result};
use crate::interp::Grid;
use crate::mass::struct_to_body_axes;
use aeroforge_core::Vec3;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Reference geometry (contract `reference` block).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ReferenceGeometry {
    /// Reference area S (m²).
    #[serde(rename = "S")]
    pub s: f64,
    /// Reference span b (m).
    pub b: f64,
    /// Reference (mean aerodynamic) chord c̄ (m).
    pub cbar: f64,
    /// Moment reference point, structural frame (m; x aft, y right, z up).
    pub moment_ref_struct: [f64; 3],
}

impl ReferenceGeometry {
    pub(crate) fn validate(&self, who: &str) -> Result<()> {
        if !(self.s > 0.0 && self.b > 0.0 && self.cbar > 0.0)
            || !(self.s.is_finite() && self.b.is_finite() && self.cbar.is_finite())
            || self.moment_ref_struct.iter().any(|v| !v.is_finite())
        {
            return Err(DynamicsError::InvalidModel(format!(
                "{who}: reference S, b, cbar must be finite and > 0"
            )));
        }
        Ok(())
    }
}

/// Default numerical clamp on the nondimensional rates `|p̂|, |q̂|, |r̂|, |α̇̂|` (see
/// [`Validity::nondim_rate_max`]; an unsourced numerical safeguard).
pub const DEFAULT_NONDIM_RATE_MAX: f64 = 0.5;

/// Default upper end of the nondimensional-rate range covered by validated damping data (see
/// [`Validity::nondim_rate_validated`]): 0.25, just above the largest forced-oscillation
/// `|p̂| = 0.238` of J. M. Brandon et al., NTRS 20040110349, Table 2 (transport 0.018–0.113,
/// fighter 0.005–0.238); FASER forced-oscillation tests reached `|p̂| ≤ 0.098`,
/// `|r̂| ≤ 0.133` (G. Hoe et al., NTRS 20120014506).
pub const DEFAULT_NONDIM_RATE_VALIDATED: f64 = 0.25;

fn nondim_rate_max_default() -> f64 {
    DEFAULT_NONDIM_RATE_MAX
}

fn nondim_rate_validated_default() -> f64 {
    DEFAULT_NONDIM_RATE_VALIDATED
}

/// Validity box (rad, rad, –) and the bound on the nondimensional rates.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Validity {
    /// `[min, max]` angle of attack (rad).
    pub alpha: [f64; 2],
    /// `[min, max]` sideslip (rad).
    pub beta: [f64; 2],
    /// `[min, max]` Mach number.
    pub mach: [f64; 2],
    /// Numerical clamp on `|p̂|, |q̂|, |r̂|, |α̇̂|` (`p̂ = pb/2V`, `q̂ = qc̄/2V`, `r̂ = rb/2V`,
    /// `α̇̂ = α̇c̄/2V`) for the linear rate terms (default [`DEFAULT_NONDIM_RATE_MAX`] = 0.5).
    /// Beyond it the rate is clamped for the rate terms and the sample is flagged
    /// `NONDIM_RATE_CLAMPED`.
    ///
    /// **An unsourced numerical safeguard**, not a validity statement (validity is
    /// [`Validity::nondim_rate_validated`]). It is needed for the low-speed limit: the α̇ term
    /// is `q̄S·CL_α̇·α̇̂`; with `α̇ ≈ g/V` as V → 0 (gravity turns the air-velocity vector) the
    /// unclamped term tends to the V-independent `ρSc̄·CL_α̇·g/4` (defect D3), whereas with the
    /// clamp every aero force is `q̄S` × a bounded coefficient and vanishes like V². The value
    /// 0.5 is twice the validated default and keeps the linear model unchanged in the whole
    /// validated range; a value large enough never to clamp reproduces the unclamped model.
    #[serde(default = "nondim_rate_max_default")]
    pub nondim_rate_max: f64,
    /// Upper end of the nondimensional-rate range `|p̂|, |q̂|, |r̂|, |α̇̂|` covered by the
    /// damping data (default [`DEFAULT_NONDIM_RATE_VALIDATED`] = 0.25). Beyond it the sample is
    /// flagged `NONDIM_RATE_UNVALIDATED` (result outside validated domain); the value itself is not
    /// changed (that is the clamp's job). Source of the default: forced-oscillation damping
    /// data are measured at `|p̂| ≤ 0.238` (Brandon et al. 2004, Table 2) and `|r̂| ≤ 0.133`,
    /// `|p̂| ≤ 0.098` (Hoe et al., FASER); linear damping derivatives vary with amplitude near
    /// stall (Brandon et al.). `q̂` and `α̇̂` share the bound (pitch forced-oscillation data
    /// measure the q and α̇ terms together). Producers should set it from their own data.
    ///
    /// It may exceed [`Validity::nondim_rate_max`]; the validated range then ends at the clamp:
    /// every clamped sample (`NONDIM_RATE_CLAMPED`) is also flagged `NONDIM_RATE_UNVALIDATED`.
    #[serde(default = "nondim_rate_validated_default")]
    pub nondim_rate_validated: f64,
}

impl Validity {
    pub(crate) fn validate(&self, who: &str) -> Result<()> {
        for (n, r) in [
            ("alpha", self.alpha),
            ("beta", self.beta),
            ("mach", self.mach),
        ] {
            if !(r[0].is_finite() && r[1].is_finite() && r[0] <= r[1]) {
                return Err(DynamicsError::InvalidModel(format!(
                    "{who}: validity.{n} must be finite [min, max] with min ≤ max"
                )));
            }
        }
        if self.nondim_rate_max.is_nan() || self.nondim_rate_max <= 0.0 {
            return Err(DynamicsError::InvalidModel(format!(
                "{who}: validity.nondim_rate_max must be > 0"
            )));
        }
        if self.nondim_rate_validated.is_nan() || self.nondim_rate_validated <= 0.0 {
            return Err(DynamicsError::InvalidModel(format!(
                "{who}: validity.nondim_rate_validated must be > 0"
            )));
        }
        Ok(())
    }

    /// Clamp `(α, β, M)` to the box; returns clamped values and flags.
    pub fn clamp(&self, alpha: f64, beta: f64, mach: f64) -> (f64, f64, f64, u32) {
        let mut f = 0;
        let c = |x: f64, r: [f64; 2], bit: u32, f: &mut u32| {
            if x < r[0] {
                *f |= bit;
                r[0]
            } else if x > r[1] {
                *f |= bit;
                r[1]
            } else {
                x
            }
        };
        let a = c(alpha, self.alpha, flags::ALPHA_CLAMPED, &mut f);
        let b = c(beta, self.beta, flags::BETA_CLAMPED, &mut f);
        let m = c(mach, self.mach, flags::MACH_CLAMPED, &mut f);
        (a, b, m, f)
    }
}

// ------------------------------------------------------------------------------------------
// Contract v1 serde structures
// ------------------------------------------------------------------------------------------

/// Axes of the base block: f(alpha, beta, mach).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BaseAxes {
    /// α breakpoints (rad).
    pub alpha: Vec<f64>,
    /// β breakpoints (rad).
    pub beta: Vec<f64>,
    /// Mach breakpoints.
    pub mach: Vec<f64>,
}

/// Six coefficient arrays (row-major over the block's axes, last axis fastest).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[allow(non_snake_case)]
pub struct BaseBlock {
    /// Axes in the order (alpha, beta, mach).
    pub axes: BaseAxes,
    /// Lift coefficient (stability axes).
    pub CL: Vec<f64>,
    /// Drag coefficient (stability axes).
    pub CD: Vec<f64>,
    /// Side-force coefficient (body y).
    pub CY: Vec<f64>,
    /// Rolling-moment coefficient about the MRP (body x).
    pub Cl: Vec<f64>,
    /// Pitching-moment coefficient about the MRP (body y).
    pub Cm: Vec<f64>,
    /// Yawing-moment coefficient about the MRP (body z).
    pub Cn: Vec<f64>,
}

/// Axes of a control-increment block: f(alpha, mach, delta).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ControlAxes {
    /// α breakpoints (rad).
    pub alpha: Vec<f64>,
    /// Mach breakpoints.
    pub mach: Vec<f64>,
    /// Deflection breakpoints (rad; sign convention docs/conventions.md).
    pub delta: Vec<f64>,
}

/// Control increment block.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[allow(non_snake_case, missing_docs)]
pub struct ControlBlock {
    /// Axes in the order (alpha, mach, delta).
    pub axes: ControlAxes,
    pub dCL: Vec<f64>,
    pub dCD: Vec<f64>,
    pub dCY: Vec<f64>,
    pub dCl: Vec<f64>,
    pub dCm: Vec<f64>,
    pub dCn: Vec<f64>,
}

/// Axes of the damping block: f(alpha, mach).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DampingAxes {
    /// α breakpoints (rad).
    pub alpha: Vec<f64>,
    /// Mach breakpoints.
    pub mach: Vec<f64>,
}

/// Rate-derivative block (per unit nondimensional rate). Missing entries mean zero.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[allow(non_snake_case, missing_docs)]
pub struct DampingBlock {
    /// Axes in the order (alpha, mach).
    pub axes: DampingAxes,
    #[serde(default)]
    pub CL_q: Option<Vec<f64>>,
    #[serde(default)]
    pub Cm_q: Option<Vec<f64>>,
    #[serde(default)]
    pub CY_p: Option<Vec<f64>>,
    #[serde(default)]
    pub Cl_p: Option<Vec<f64>>,
    #[serde(default)]
    pub Cn_p: Option<Vec<f64>>,
    #[serde(default)]
    pub CY_r: Option<Vec<f64>>,
    #[serde(default)]
    pub Cl_r: Option<Vec<f64>>,
    #[serde(default)]
    pub Cn_r: Option<Vec<f64>>,
    #[serde(default)]
    pub CL_alphadot: Option<Vec<f64>>,
    #[serde(default)]
    pub Cm_alphadot: Option<Vec<f64>>,
}

/// Aero table, contract `aeroforge.aero_table/1`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AeroTable {
    /// Must equal [`AERO_TABLE_SCHEMA`].
    pub schema: String,
    /// Reference geometry and MRP.
    pub reference: ReferenceGeometry,
    /// Base coefficients.
    pub base: BaseBlock,
    /// Control increments keyed by table control name (elevator, aileron, rudder, flap, …).
    #[serde(default)]
    pub controls: BTreeMap<String, ControlBlock>,
    /// Rate derivatives.
    #[serde(default)]
    pub damping: Option<DampingBlock>,
    /// Validity box.
    pub validity: Validity,
    /// Provenance (opaque to the consumer).
    #[serde(default)]
    pub provenance: Option<serde_json::Value>,
}

/// Schema id of the aero-table contract consumed here.
pub const AERO_TABLE_SCHEMA: &str = "aeroforge.aero_table/1";

// ------------------------------------------------------------------------------------------
// Shared force assembly
// ------------------------------------------------------------------------------------------

/// Total coefficients `[CL, CD, CY, Cl, Cm, Cn]` excluding α̇ terms, plus α̇ derivatives
/// `[CL_α̇̂, Cm_α̇̂]` (per unit α̇c̄/(2V)).
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Coefficients {
    /// `[CL, CD, CY, Cl, Cm, Cn]`.
    pub c: [f64; 6],
    /// `CL_α̇̂`.
    pub cl_alphadot: f64,
    /// `Cm_α̇̂`.
    pub cm_alphadot: f64,
}

/// Add forces/moments for coefficients `co` to `out` (see module docs for equations).
/// `r_mrp_b`: body-axis vector CG → MRP (m). `validity`: its `nondim_rate_max` lowers
/// `out.alpha_dot_limit` to `nondim_rate_max·2V/c̄` and its `nondim_rate_validated` lowers
/// `out.alpha_dot_validated_limit` to `nondim_rate_validated·2V/c̄` when the element has α̇
/// terms (the clamp and the flag are applied in the implicit α̇ solve).
pub fn add_aero_forces(
    co: &Coefficients,
    ctx: &EvalContext<'_>,
    rf: &ReferenceGeometry,
    r_mrp_b: &Vec3,
    validity: &Validity,
    out: &mut ElementOutput,
) {
    let qs = ctx.qbar * rf.s;
    let (sa, ca) = ctx.alpha.sin_cos();
    let [cl, cd, cy, cll, cm, cn] = co.c;
    let f = Vec3::new(
        qs * (-cd * ca + cl * sa),
        qs * cy,
        qs * (-cd * sa - cl * ca),
    );
    let m = Vec3::new(qs * rf.b * cll, qs * rf.cbar * cm, qs * rf.b * cn) + r_mrp_b.cross(&f);
    out.force_b += f;
    out.moment_b += m;
    if co.cl_alphadot != 0.0 || co.cm_alphadot != 0.0 {
        // per rad/s of α̇: α̇̂ = α̇ c̄/(2V)
        let k = qs * rf.cbar / (2.0 * ctx.airspeed);
        let fa = Vec3::new(k * co.cl_alphadot * sa, 0.0, -k * co.cl_alphadot * ca);
        let ma = Vec3::new(0.0, k * rf.cbar * co.cm_alphadot, 0.0) + r_mrp_b.cross(&fa);
        out.force_per_alpha_dot += fa;
        out.moment_per_alpha_dot += ma;
        out.alpha_dot_limit = out
            .alpha_dot_limit
            .min(validity.nondim_rate_max * 2.0 * ctx.airspeed / rf.cbar);
        out.alpha_dot_validated_limit = out
            .alpha_dot_validated_limit
            .min(validity.nondim_rate_validated * 2.0 * ctx.airspeed / rf.cbar);
    }
}

/// Nondimensional rates `(p̂, q̂, r̂)` clamped to `±nondim_rate_max`, and the flags
/// (`NONDIM_RATE_UNVALIDATED` above `nondim_rate_validated`, `NONDIM_RATE_CLAMPED` above the
/// clamp).
pub(crate) fn nondim_rates(
    ctx: &EvalContext<'_>,
    rf: &ReferenceGeometry,
    validity: &Validity,
) -> (f64, f64, f64, u32) {
    let k = 1.0 / (2.0 * ctx.airspeed);
    let (rate_max, validated) = (validity.nondim_rate_max, validity.nondim_rate_validated);
    let mut fl = 0;
    let mut c = |v: f64| {
        if v.abs() > validated {
            fl |= flags::NONDIM_RATE_UNVALIDATED;
        }
        if v.abs() > rate_max {
            // R3-3: a clamped rate is altered, so it is never reported as validated, also when
            // `nondim_rate_validated > nondim_rate_max` (accepted: a clamp lowered below the
            // default validated bound is a legitimate configuration).
            fl |= flags::NONDIM_RATE_CLAMPED | flags::NONDIM_RATE_UNVALIDATED;
            v.clamp(-rate_max, rate_max)
        } else {
            v
        }
    };
    let (p, q, r) = (
        c(ctx.omega_b.x * rf.b * k),
        c(ctx.omega_b.y * rf.cbar * k),
        c(ctx.omega_b.z * rf.b * k),
    );
    (p, q, r, fl)
}

// ------------------------------------------------------------------------------------------
// Aero table element
// ------------------------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct CompiledControl {
    table_name: String,
    control: usize,
    grid: Grid,
    data: [Vec<f64>; 6],
}

#[derive(Debug, Clone)]
struct CompiledDamping {
    grid: Grid,
    // CL_q, Cm_q, CY_p, Cl_p, Cn_p, CY_r, Cl_r, Cn_r, CL_ad, Cm_ad  (None = zero)
    data: [Option<Vec<f64>>; 10],
}

/// Aero-table force element (compiled, allocation-free evaluation).
#[derive(Debug, Clone)]
pub struct AeroTableElement {
    name: String,
    reference: ReferenceGeometry,
    r_mrp_b: Vec3,
    validity: Validity,
    base_grid: Grid,
    base: [Vec<f64>; 6],
    controls: Vec<CompiledControl>,
    damping: Option<CompiledDamping>,
}

impl AeroTableElement {
    /// Compile a contract table. `control_index(table_control_name)` maps each table control to
    /// a model control index (errors if unmapped). `cg_struct`: CG (structural frame, m).
    pub fn new(
        name: &str,
        t: &AeroTable,
        control_index: &dyn Fn(&str) -> Result<usize>,
        cg_struct: &Vec3,
    ) -> Result<Self> {
        if t.schema != AERO_TABLE_SCHEMA {
            return Err(DynamicsError::InvalidModel(format!(
                "{name}: schema '{}' is not '{AERO_TABLE_SCHEMA}'",
                t.schema
            )));
        }
        t.reference.validate(name)?;
        t.validity.validate(name)?;
        let b = &t.base;
        let base_grid = Grid::new(
            &format!("{name}.base"),
            vec![
                b.axes.alpha.clone(),
                b.axes.beta.clone(),
                b.axes.mach.clone(),
            ],
        )?;
        for (n, d) in [
            ("CL", &b.CL),
            ("CD", &b.CD),
            ("CY", &b.CY),
            ("Cl", &b.Cl),
            ("Cm", &b.Cm),
            ("Cn", &b.Cn),
        ] {
            base_grid.check_data(&format!("{name}.base.{n}"), d)?;
        }
        let mut controls = Vec::new();
        for (cn, cb) in &t.controls {
            let grid = Grid::new(
                &format!("{name}.controls.{cn}"),
                vec![
                    cb.axes.alpha.clone(),
                    cb.axes.mach.clone(),
                    cb.axes.delta.clone(),
                ],
            )?;
            for (n, d) in [
                ("dCL", &cb.dCL),
                ("dCD", &cb.dCD),
                ("dCY", &cb.dCY),
                ("dCl", &cb.dCl),
                ("dCm", &cb.dCm),
                ("dCn", &cb.dCn),
            ] {
                grid.check_data(&format!("{name}.controls.{cn}.{n}"), d)?;
            }
            controls.push(CompiledControl {
                table_name: cn.clone(),
                control: control_index(cn)?,
                grid,
                data: [
                    cb.dCL.clone(),
                    cb.dCD.clone(),
                    cb.dCY.clone(),
                    cb.dCl.clone(),
                    cb.dCm.clone(),
                    cb.dCn.clone(),
                ],
            });
        }
        let damping = match &t.damping {
            None => None,
            Some(d) => {
                let grid = Grid::new(
                    &format!("{name}.damping"),
                    vec![d.axes.alpha.clone(), d.axes.mach.clone()],
                )?;
                let data = [
                    d.CL_q.clone(),
                    d.Cm_q.clone(),
                    d.CY_p.clone(),
                    d.Cl_p.clone(),
                    d.Cn_p.clone(),
                    d.CY_r.clone(),
                    d.Cl_r.clone(),
                    d.Cn_r.clone(),
                    d.CL_alphadot.clone(),
                    d.Cm_alphadot.clone(),
                ];
                for v in data.iter().flatten() {
                    grid.check_data(&format!("{name}.damping"), v)?;
                }
                Some(CompiledDamping { grid, data })
            }
        };
        let mrp = Vec3::from(t.reference.moment_ref_struct);
        Ok(Self {
            name: name.to_string(),
            reference: t.reference,
            r_mrp_b: struct_to_body_axes(&(mrp - cg_struct)),
            validity: t.validity,
            base_grid,
            base: [
                b.CL.clone(),
                b.CD.clone(),
                b.CY.clone(),
                b.Cl.clone(),
                b.Cm.clone(),
                b.Cn.clone(),
            ],
            controls,
            damping,
        })
    }

    /// Table control names in evaluation order.
    pub fn control_names(&self) -> Vec<&str> {
        self.controls
            .iter()
            .map(|c| c.table_name.as_str())
            .collect()
    }

    /// Total coefficients at the context (α, β, M clamped to validity; flags returned).
    pub fn coefficients(&self, ctx: &EvalContext<'_>) -> (Coefficients, u32) {
        let (a, b, m, mut fl) = self.validity.clamp(ctx.alpha, ctx.beta, ctx.mach);
        let w = self.base_grid.locate(&[a, b, m]);
        fl |= grid_flags(
            w.clamped,
            &[
                flags::ALPHA_CLAMPED,
                flags::BETA_CLAMPED,
                flags::MACH_CLAMPED,
            ],
        );
        let mut co = Coefficients::default();
        let base: [&[f64]; 6] = std::array::from_fn(|i| self.base[i].as_slice());
        w.apply_many(&base, &mut co.c[..6]);
        for c in &self.controls {
            let w = c.grid.locate(&[a, m, ctx.controls[c.control]]);
            fl |= grid_flags(
                w.clamped,
                &[
                    flags::ALPHA_CLAMPED,
                    flags::MACH_CLAMPED,
                    flags::CONTROL_TABLE_CLAMPED,
                ],
            );
            let data: [&[f64]; 6] = std::array::from_fn(|i| c.data[i].as_slice());
            let mut d = [0.0; 6];
            w.apply_many(&data, &mut d);
            for i in 0..6 {
                co.c[i] += d[i];
            }
        }
        if let Some(d) = &self.damping {
            let w = d.grid.locate(&[a, m]);
            fl |= grid_flags(w.clamped, &[flags::ALPHA_CLAMPED, flags::MACH_CLAMPED]);
            let v = |k: usize| d.data[k].as_ref().map_or(0.0, |x| w.apply(x));
            let (ph, qh, rh, rf) = nondim_rates(ctx, &self.reference, &self.validity);
            fl |= rf;
            co.c[0] += v(0) * qh;
            co.c[4] += v(1) * qh;
            co.c[2] += v(2) * ph + v(5) * rh;
            co.c[3] += v(3) * ph + v(6) * rh;
            co.c[5] += v(4) * ph + v(7) * rh;
            co.cl_alphadot = v(8);
            co.cm_alphadot = v(9);
        }
        (co, fl)
    }
}

fn grid_flags(clamped: u8, bits: &[u32]) -> u32 {
    let mut f = 0;
    for (k, b) in bits.iter().enumerate() {
        if clamped & (1 << k) != 0 {
            f |= b;
        }
    }
    f
}

impl ForceElement for AeroTableElement {
    fn name(&self) -> &str {
        &self.name
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        if ctx.airspeed < V_MIN_AERO {
            out.flags |= flags::LOW_AIRSPEED;
            return;
        }
        let (co, fl) = self.coefficients(ctx);
        out.flags |= fl;
        add_aero_forces(
            &co,
            ctx,
            &self.reference,
            &self.r_mrp_b,
            &self.validity,
            out,
        );
    }
}

// ------------------------------------------------------------------------------------------
// Classical derivative model
// ------------------------------------------------------------------------------------------

/// Control derivatives (per rad of deflection, or per unit for non-angular controls).
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
#[allow(non_snake_case, missing_docs)]
pub struct ControlDerivatives {
    #[serde(default)]
    pub CL: f64,
    #[serde(default)]
    pub CD: f64,
    #[serde(default)]
    pub CY: f64,
    #[serde(default)]
    pub Cl: f64,
    #[serde(default)]
    pub Cm: f64,
    #[serde(default)]
    pub Cn: f64,
}

/// Classical linear stability-derivative model (e.g. for textbook validation):
///
/// ```text
/// CL_s = CL0 + CL_α α + Σ CL_δ δ                     (static lift)
/// CL   = CL_s + CL_q q̂ + CL_α̇ α̇̂
/// CD   = CD0 + CD_α α + k·CL_s² + Σ CD_δ δ           (polar on static lift)
/// CY   = CY_β β + CY_p p̂ + CY_r r̂ + Σ CY_δ δ
/// Cl   = Cl_β β + Cl_p p̂ + Cl_r r̂ + Σ Cl_δ δ
/// Cm   = Cm0 + Cm_α α + Cm_q q̂ + Cm_α̇ α̇̂ + Σ Cm_δ δ
/// Cn   = Cn_β β + Cn_p p̂ + Cn_r r̂ + Σ Cn_δ δ
/// ```
/// No Mach dependence (Mach outside `validity.mach` is flagged). α and β are clamped to the
/// validity box. All derivatives per rad / per unit nondimensional rate.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
#[allow(non_snake_case, missing_docs)]
pub struct DerivativeModel {
    /// Reference geometry; if absent, the model-level `reference` is used.
    #[serde(default)]
    pub reference: Option<ReferenceGeometry>,
    #[serde(default)]
    pub CL0: f64,
    #[serde(default)]
    pub CL_alpha: f64,
    #[serde(default)]
    pub CL_q: f64,
    #[serde(default)]
    pub CL_alphadot: f64,
    #[serde(default)]
    pub CD0: f64,
    /// Drag-curve slope term `CD_α` (per rad) in `CD = CD0 + CD_α α + k CL²`.
    #[serde(default)]
    pub CD_alpha: f64,
    /// Induced-drag factor k in `CD = CD0 + CD_α α + k CL²`.
    #[serde(default)]
    pub CD_k: f64,
    #[serde(default)]
    pub CY_beta: f64,
    #[serde(default)]
    pub CY_p: f64,
    #[serde(default)]
    pub CY_r: f64,
    #[serde(default)]
    pub Cl_beta: f64,
    #[serde(default)]
    pub Cl_p: f64,
    #[serde(default)]
    pub Cl_r: f64,
    #[serde(default)]
    pub Cm0: f64,
    #[serde(default)]
    pub Cm_alpha: f64,
    #[serde(default)]
    pub Cm_q: f64,
    #[serde(default)]
    pub Cm_alphadot: f64,
    #[serde(default)]
    pub Cn_beta: f64,
    #[serde(default)]
    pub Cn_p: f64,
    #[serde(default)]
    pub Cn_r: f64,
    /// Control derivatives keyed by **model** control name.
    #[serde(default)]
    pub controls: BTreeMap<String, ControlDerivatives>,
    /// Validity box.
    pub validity: Validity,
}

/// Compiled derivative-model element.
#[derive(Debug, Clone)]
pub struct DerivativeElement {
    name: String,
    d: DerivativeModel,
    reference: ReferenceGeometry,
    r_mrp_b: Vec3,
    ctrl: Vec<(usize, ControlDerivatives)>,
}

impl DerivativeElement {
    /// Compile. `fallback_ref`: model-level reference geometry.
    pub fn new(
        name: &str,
        d: &DerivativeModel,
        fallback_ref: Option<&ReferenceGeometry>,
        control_index: &dyn Fn(&str) -> Result<usize>,
        cg_struct: &Vec3,
    ) -> Result<Self> {
        let reference = d.reference.or(fallback_ref.copied()).ok_or_else(|| {
            DynamicsError::InvalidModel(format!(
                "{name}: derivative model needs a reference (own or model-level)"
            ))
        })?;
        reference.validate(name)?;
        d.validity.validate(name)?;
        let all = [
            d.CL0,
            d.CL_alpha,
            d.CL_q,
            d.CL_alphadot,
            d.CD0,
            d.CD_alpha,
            d.CD_k,
            d.CY_beta,
            d.CY_p,
            d.CY_r,
            d.Cl_beta,
            d.Cl_p,
            d.Cl_r,
            d.Cm0,
            d.Cm_alpha,
            d.Cm_q,
            d.Cm_alphadot,
            d.Cn_beta,
            d.Cn_p,
            d.Cn_r,
        ];
        if all.iter().any(|v| !v.is_finite()) {
            return Err(DynamicsError::InvalidModel(format!(
                "{name}: non-finite derivative"
            )));
        }
        let mut ctrl = Vec::new();
        for (cn, cd) in &d.controls {
            let v = [cd.CL, cd.CD, cd.CY, cd.Cl, cd.Cm, cd.Cn];
            if v.iter().any(|x| !x.is_finite()) {
                return Err(DynamicsError::InvalidModel(format!(
                    "{name}: non-finite control derivative for {cn}"
                )));
            }
            ctrl.push((control_index(cn)?, *cd));
        }
        let mrp = Vec3::from(reference.moment_ref_struct);
        Ok(Self {
            name: name.to_string(),
            d: d.clone(),
            reference,
            r_mrp_b: struct_to_body_axes(&(mrp - cg_struct)),
            ctrl,
        })
    }

    /// Coefficients at the context (see [`DerivativeModel`]).
    pub fn coefficients(&self, ctx: &EvalContext<'_>) -> (Coefficients, u32) {
        let d = &self.d;
        let (a, b, _m, mut fl) = d.validity.clamp(ctx.alpha, ctx.beta, ctx.mach);
        let (ph, qh, rh, rf) = nondim_rates(ctx, &self.reference, &d.validity);
        fl |= rf;
        let mut cls = d.CL0 + d.CL_alpha * a;
        let mut c = [0.0; 6];
        for (i, cd) in &self.ctrl {
            let x = ctx.controls[*i];
            cls += cd.CL * x;
            c[1] += cd.CD * x;
            c[2] += cd.CY * x;
            c[3] += cd.Cl * x;
            c[4] += cd.Cm * x;
            c[5] += cd.Cn * x;
        }
        c[0] = cls + d.CL_q * qh;
        c[1] += d.CD0 + d.CD_alpha * a + d.CD_k * cls * cls;
        c[2] += d.CY_beta * b + d.CY_p * ph + d.CY_r * rh;
        c[3] += d.Cl_beta * b + d.Cl_p * ph + d.Cl_r * rh;
        c[4] += d.Cm0 + d.Cm_alpha * a + d.Cm_q * qh;
        c[5] += d.Cn_beta * b + d.Cn_p * ph + d.Cn_r * rh;
        (
            Coefficients {
                c,
                cl_alphadot: d.CL_alphadot,
                cm_alphadot: d.Cm_alphadot,
            },
            fl,
        )
    }

    /// Reference geometry in use.
    pub fn reference(&self) -> &ReferenceGeometry {
        &self.reference
    }

    /// Underlying derivatives.
    pub fn derivatives(&self) -> &DerivativeModel {
        &self.d
    }
}

impl ForceElement for DerivativeElement {
    fn name(&self) -> &str {
        &self.name
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        if ctx.airspeed < V_MIN_AERO {
            out.flags |= flags::LOW_AIRSPEED;
            return;
        }
        let (co, fl) = self.coefficients(ctx);
        out.flags |= fl;
        add_aero_forces(
            &co,
            ctx,
            &self.reference,
            &self.r_mrp_b,
            &self.d.validity,
            out,
        );
    }
}
