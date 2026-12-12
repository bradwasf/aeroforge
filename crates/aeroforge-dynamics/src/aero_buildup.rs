//! Tabulated body-axis coefficient build-up: contract `aeroforge.aero_buildup/1`
//! (docs/contracts/aero-buildup.md).
//!
//! Some published simulation models are not a base table plus independent control increments.
//! NASA TP 1538 (Nguyen et al. 1979, Appendix B), for example, tabulates body-axis
//! `CX, CY, CZ, Cl, Cm, Cn` as functions of (α, β, δh), adds increments that are functions of
//! (α, β) scaled by `(1 − δlef/25°)` or `δa/20°`, multiplies `Cm` by a stabilator-effectiveness
//! factor `η(δh)`, and adds rate terms whose derivatives also scale with `(1 − δlef/25°)`.
//! The contract-v1 aero table (`aero.rs`) has stability-axis `CL/CD`, control increments that do
//! not depend on β, and no products of inputs, so it cannot represent such a model exactly.
//!
//! This element evaluates, for each body-axis coefficient `C ∈ {CX, CY, CZ, Cl, Cm, Cn}`,
//!
//! ```text
//! C = Σ_k  T_k(v_k1, …, v_kn) · Π_j f_kj(v_kj)        (n = 1 … 3 table axes per term)
//! ```
//!
//! where `T_k` is a multilinear table lookup (`interp.rs`: exact for functions affine in each
//! coordinate; outside an axis the query is clamped and flagged, never extrapolated) and each
//! factor `f` is either affine, `offset + slope·v` (unbounded, no clamping), or a 1-D piecewise
//! linear table of `v` (clamped and flagged). Variables are `alpha`, `beta` (rad), `mach`,
//! the nondimensional rates `p_hat = pb/2V`, `q_hat = qc̄/2V`, `r_hat = rb/2V`, and
//! `control:<name>` (a model control position, units of that control).
//!
//! Before any lookup α, β and Mach are clamped to `validity` (flags `ALPHA/BETA/MACH_CLAMPED`)
//! and the rates are clamped to `validity.nondim_rate_max` (flags as in `aero.rs`). A term whose
//! factor product is exactly zero is skipped: it contributes nothing, so its table is not read
//! and cannot raise a clamp flag (e.g. a leading-edge-flap increment tabulated only to α = 45°
//! while the flap is at the deflection where its factor vanishes).
//!
//! Forces: `F = q̄S·[CX, CY, CZ]` along body FRD axes. Moments about the moment reference point
//! `L = q̄Sb·Cl`, `M = q̄Sc̄·Cm`, `N = q̄Sb·Cn`, transferred to the CG with
//! `M_cg = M_mrp + r_mrp × F` (same as `aero.rs`). There are no α̇ terms.
use crate::aero::{ReferenceGeometry, Validity, nondim_rates};
use crate::element::{ElementOutput, EvalContext, ForceElement, V_MIN_AERO, flags};
use crate::error::{DynamicsError, Result};
use crate::interp::{Grid, MAX_DIM};
use crate::mass::struct_to_body_axes;
use aeroforge_core::Vec3;
use serde::{Deserialize, Serialize};

/// Schema id of the build-up contract consumed here.
pub const AERO_BUILDUP_SCHEMA: &str = "aeroforge.aero_buildup/1";

/// Body-axis coefficient a term adds to.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum BodyCoefficient {
    /// Force coefficient along body +x (forward).
    CX,
    /// Force coefficient along body +y (right wing).
    CY,
    /// Force coefficient along body +z (down).
    CZ,
    /// Rolling moment about body x at the MRP (reference length b).
    Cl,
    /// Pitching moment about body y at the MRP (reference length c̄).
    Cm,
    /// Yawing moment about body z at the MRP (reference length b).
    Cn,
}

impl BodyCoefficient {
    fn index(self) -> usize {
        match self {
            Self::CX => 0,
            Self::CY => 1,
            Self::CZ => 2,
            Self::Cl => 3,
            Self::Cm => 4,
            Self::Cn => 5,
        }
    }
}

/// One table axis of a term.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TermAxis {
    /// Variable name (`alpha`, `beta`, `mach`, `p_hat`, `q_hat`, `r_hat`, `control:<name>`).
    pub variable: String,
    /// Strictly increasing breakpoints (SI: rad for angles).
    pub breakpoints: Vec<f64>,
}

/// A multiplicative factor of a term.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Factor {
    /// `offset + slope·v` (not clamped).
    Affine {
        /// Variable name.
        variable: String,
        /// Constant part.
        offset: f64,
        /// Slope per unit of the variable.
        slope: f64,
    },
    /// 1-D piecewise-linear table of `v` (clamped and flagged outside the breakpoints).
    Table {
        /// Variable name.
        variable: String,
        /// Strictly increasing breakpoints.
        breakpoints: Vec<f64>,
        /// Factor values at the breakpoints.
        values: Vec<f64>,
    },
}

/// One term `T(axes) · Π factors` added to one coefficient.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BuildupTerm {
    /// Term name (for messages and provenance).
    pub name: String,
    /// Coefficient the term adds to.
    pub coefficient: BodyCoefficient,
    /// 1 to 3 table axes with distinct variables.
    pub axes: Vec<TermAxis>,
    /// Table values, row-major over `axes` (last axis fastest).
    pub values: Vec<f64>,
    /// Multiplicative factors (empty = 1).
    #[serde(default)]
    pub factors: Vec<Factor>,
}

/// Contract `aeroforge.aero_buildup/1`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AeroBuildup {
    /// Must equal [`AERO_BUILDUP_SCHEMA`].
    pub schema: String,
    /// Reference geometry and moment reference point.
    pub reference: ReferenceGeometry,
    /// Validity box and rate bounds (as in contract v1).
    pub validity: Validity,
    /// The terms.
    pub terms: Vec<BuildupTerm>,
    /// Provenance (opaque to the consumer).
    #[serde(default)]
    pub provenance: Option<serde_json::Value>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Var {
    Alpha,
    Beta,
    Mach,
    PHat,
    QHat,
    RHat,
    Control(usize),
}

impl Var {
    fn parse(s: &str, control_index: &dyn Fn(&str) -> Result<usize>, who: &str) -> Result<Self> {
        Ok(match s {
            "alpha" => Self::Alpha,
            "beta" => Self::Beta,
            "mach" => Self::Mach,
            "p_hat" => Self::PHat,
            "q_hat" => Self::QHat,
            "r_hat" => Self::RHat,
            _ => match s.strip_prefix("control:") {
                Some(n) if !n.is_empty() => Self::Control(control_index(n)?),
                _ => {
                    return Err(DynamicsError::InvalidModel(format!(
                        "{who}: unknown variable '{s}' (alpha, beta, mach, p_hat, q_hat, r_hat \
                         or control:<name>)"
                    )));
                }
            },
        })
    }

    fn is_rate(self) -> bool {
        matches!(self, Self::PHat | Self::QHat | Self::RHat)
    }

    /// Flag raised when a table lookup on this variable is clamped.
    fn clamp_flag(self) -> u32 {
        match self {
            Self::Alpha => flags::ALPHA_CLAMPED,
            Self::Beta => flags::BETA_CLAMPED,
            Self::Mach => flags::MACH_CLAMPED,
            Self::PHat | Self::QHat | Self::RHat => flags::NONDIM_RATE_CLAMPED,
            Self::Control(_) => flags::CONTROL_TABLE_CLAMPED,
        }
    }
}

#[derive(Debug, Clone)]
enum CompiledFactor {
    Affine {
        var: Var,
        offset: f64,
        slope: f64,
    },
    Table {
        var: Var,
        grid: Grid,
        values: Vec<f64>,
    },
}

#[derive(Debug, Clone)]
struct CompiledTerm {
    coef: usize,
    vars: [Var; MAX_DIM],
    nvars: usize,
    grid: Grid,
    values: Vec<f64>,
    factors: Vec<CompiledFactor>,
}

/// Build-up force element (compiled; evaluation does not allocate).
#[derive(Debug, Clone)]
pub struct AeroBuildupElement {
    name: String,
    reference: ReferenceGeometry,
    r_mrp_b: Vec3,
    validity: Validity,
    terms: Vec<CompiledTerm>,
    uses_rates: bool,
}

impl AeroBuildupElement {
    /// Compile a contract document. `control_index(name)` maps each `control:<name>` to a
    /// model control index (errors if unknown). `cg_struct`: CG, structural frame (m).
    pub fn new(
        name: &str,
        t: &AeroBuildup,
        control_index: &dyn Fn(&str) -> Result<usize>,
        cg_struct: &Vec3,
    ) -> Result<Self> {
        if t.schema != AERO_BUILDUP_SCHEMA {
            return Err(DynamicsError::InvalidModel(format!(
                "{name}: schema '{}' is not '{AERO_BUILDUP_SCHEMA}'",
                t.schema
            )));
        }
        t.reference.validate(name)?;
        t.validity.validate(name)?;
        if t.terms.is_empty() {
            return Err(DynamicsError::InvalidModel(format!("{name}: no terms")));
        }
        let mut terms = Vec::with_capacity(t.terms.len());
        let mut uses_rates = false;
        for term in &t.terms {
            let who = format!("{name}.terms['{}']", term.name);
            let n = term.axes.len();
            if n == 0 || n > MAX_DIM {
                return Err(DynamicsError::InvalidModel(format!(
                    "{who}: a term needs 1..={MAX_DIM} table axes, got {n}"
                )));
            }
            let mut vars = [Var::Alpha; MAX_DIM];
            for (k, ax) in term.axes.iter().enumerate() {
                let v = Var::parse(&ax.variable, control_index, &who)?;
                if vars[..k].contains(&v) {
                    return Err(DynamicsError::InvalidModel(format!(
                        "{who}: variable '{}' used for two axes",
                        ax.variable
                    )));
                }
                uses_rates |= v.is_rate();
                vars[k] = v;
            }
            let grid = Grid::new(
                &who,
                term.axes.iter().map(|a| a.breakpoints.clone()).collect(),
            )?;
            grid.check_data(&format!("{who}.values"), &term.values)?;
            let mut factors = Vec::with_capacity(term.factors.len());
            for (j, f) in term.factors.iter().enumerate() {
                let fw = format!("{who}.factors[{j}]");
                factors.push(match f {
                    Factor::Affine {
                        variable,
                        offset,
                        slope,
                    } => {
                        if !(offset.is_finite() && slope.is_finite()) {
                            return Err(DynamicsError::InvalidModel(format!(
                                "{fw}: offset and slope must be finite"
                            )));
                        }
                        let var = Var::parse(variable, control_index, &fw)?;
                        uses_rates |= var.is_rate();
                        CompiledFactor::Affine {
                            var,
                            offset: *offset,
                            slope: *slope,
                        }
                    }
                    Factor::Table {
                        variable,
                        breakpoints,
                        values,
                    } => {
                        let var = Var::parse(variable, control_index, &fw)?;
                        uses_rates |= var.is_rate();
                        let grid = Grid::new(&fw, vec![breakpoints.clone()])?;
                        grid.check_data(&format!("{fw}.values"), values)?;
                        CompiledFactor::Table {
                            var,
                            grid,
                            values: values.clone(),
                        }
                    }
                });
            }
            terms.push(CompiledTerm {
                coef: term.coefficient.index(),
                vars,
                nvars: n,
                grid,
                values: term.values.clone(),
                factors,
            });
        }
        let mrp = Vec3::from(t.reference.moment_ref_struct);
        Ok(Self {
            name: name.to_string(),
            reference: t.reference,
            r_mrp_b: struct_to_body_axes(&(mrp - cg_struct)),
            validity: t.validity,
            terms,
            uses_rates,
        })
    }

    /// Reference geometry.
    pub fn reference(&self) -> &ReferenceGeometry {
        &self.reference
    }

    /// Body-axis coefficients `[CX, CY, CZ, Cl, Cm, Cn]` at the context (moments about the
    /// MRP), and the flags.
    pub fn coefficients(&self, ctx: &EvalContext<'_>) -> ([f64; 6], u32) {
        let (a, b, m, mut fl) = self.validity.clamp(ctx.alpha, ctx.beta, ctx.mach);
        let (ph, qh, rh) = if self.uses_rates {
            let (p, q, r, rf) = nondim_rates(ctx, &self.reference, &self.validity);
            fl |= rf;
            (p, q, r)
        } else {
            (0.0, 0.0, 0.0)
        };
        let value = |v: Var| match v {
            Var::Alpha => a,
            Var::Beta => b,
            Var::Mach => m,
            Var::PHat => ph,
            Var::QHat => qh,
            Var::RHat => rh,
            Var::Control(i) => ctx.controls[i],
        };
        let mut c = [0.0; 6];
        for t in &self.terms {
            let mut scale = 1.0;
            let mut tfl = 0;
            for f in &t.factors {
                scale *= match f {
                    CompiledFactor::Affine { var, offset, slope } => offset + slope * value(*var),
                    CompiledFactor::Table { var, grid, values } => {
                        let w = grid.locate(&[value(*var)]);
                        if w.clamped != 0 {
                            tfl |= var.clamp_flag();
                        }
                        w.apply(values)
                    }
                };
            }
            if scale == 0.0 {
                continue; // contributes nothing: no lookup, no flags (module docs)
            }
            let vars = &t.vars[..t.nvars];
            let mut x = [0.0; MAX_DIM];
            for (xk, v) in x.iter_mut().zip(vars) {
                *xk = value(*v);
            }
            let w = t.grid.locate(&x[..t.nvars]);
            for (k, v) in vars.iter().enumerate() {
                if w.clamped & (1 << k) != 0 {
                    tfl |= v.clamp_flag();
                }
            }
            fl |= tfl;
            c[t.coef] += scale * w.apply(&t.values);
        }
        (c, fl)
    }
}

impl ForceElement for AeroBuildupElement {
    fn name(&self) -> &str {
        &self.name
    }

    fn evaluate(&self, ctx: &EvalContext<'_>, out: &mut ElementOutput) {
        if ctx.airspeed < V_MIN_AERO {
            out.flags |= flags::LOW_AIRSPEED;
            return;
        }
        let (c, fl) = self.coefficients(ctx);
        out.flags |= fl;
        let rf = &self.reference;
        let qs = ctx.qbar * rf.s;
        let f = Vec3::new(qs * c[0], qs * c[1], qs * c[2]);
        let m = Vec3::new(qs * rf.b * c[3], qs * rf.cbar * c[4], qs * rf.b * c[5])
            + self.r_mrp_b.cross(&f);
        out.force_b += f;
        out.moment_b += m;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::environment::AtmosphereSample;

    fn ctx<'a>(alpha: f64, beta: f64, omega: Vec3, controls: &'a [f64]) -> EvalContext<'a> {
        let v = 100.0;
        EvalContext {
            t: 0.0,
            altitude: 0.0,
            atmosphere: AtmosphereSample {
                temperature: 288.15,
                pressure: 101_325.0,
                density: 1.225,
                speed_of_sound: 340.294,
                in_domain: true,
            },
            v_rel_b: Vec3::new(
                v * alpha.cos() * beta.cos(),
                v * beta.sin(),
                v * alpha.sin() * beta.cos(),
            ),
            airspeed: v,
            alpha,
            beta,
            mach: v / 340.294,
            qbar: 0.5 * 1.225 * v * v,
            omega_b: omega,
            gravity_b: Vec3::zeros(),
            controls,
        }
    }

    fn reference() -> serde_json::Value {
        serde_json::json!({"S": 2.0, "b": 4.0, "cbar": 0.5, "moment_ref_struct": [1.0, 0.0, 0.0]})
    }

    fn validity() -> serde_json::Value {
        serde_json::json!({"alpha": [-0.5, 1.0], "beta": [-0.4, 0.4], "mach": [0.0, 0.9]})
    }

    fn idx(n: &str) -> Result<usize> {
        match n {
            "dh" => Ok(0),
            "lef" => Ok(1),
            _ => Err(DynamicsError::InvalidModel(format!(
                "unknown control '{n}'"
            ))),
        }
    }

    // f(α, β, δh) affine in each coordinate separately -> reproduced exactly by the lookup.
    fn f3(a: f64, b: f64, d: f64) -> f64 {
        0.1 - 0.3 * a + 0.7 * b + 0.2 * d + 1.5 * a * b - 0.4 * b * d + 0.9 * a * b * d
    }

    fn doc() -> AeroBuildup {
        let al = [-0.4, 0.0, 0.3, 0.9];
        let be = [-0.3, 0.0, 0.3];
        let dh = [-0.4, 0.0, 0.4];
        let mut vals = Vec::new();
        for &a in &al {
            for &b in &be {
                for &d in &dh {
                    vals.push(f3(a, b, d));
                }
            }
        }
        let lef_al = [-0.4, 0.0, 0.5];
        let lef_vals: Vec<f64> = lef_al.iter().map(|a| 0.05 + 0.2 * a).collect();
        serde_json::from_value(serde_json::json!({
            "schema": AERO_BUILDUP_SCHEMA,
            "reference": reference(),
            "validity": validity(),
            "terms": [
                {"name": "Cm3", "coefficient": "Cm",
                 "axes": [{"variable": "alpha", "breakpoints": al},
                          {"variable": "beta", "breakpoints": be},
                          {"variable": "control:dh", "breakpoints": dh}],
                 "values": vals,
                 "factors": [{"kind": "table", "variable": "control:dh",
                              "breakpoints": [-0.4, 0.0, 0.4], "values": [0.5, 1.0, 0.8]}]},
                {"name": "dCZ_lef", "coefficient": "CZ",
                 "axes": [{"variable": "alpha", "breakpoints": lef_al}],
                 "values": lef_vals,
                 "factors": [{"kind": "affine", "variable": "control:lef",
                              "offset": 1.0, "slope": -2.0}]},
                {"name": "CZq", "coefficient": "CZ",
                 "axes": [{"variable": "alpha", "breakpoints": [0.0]}],
                 "values": [-3.0],
                 "factors": [{"kind": "affine", "variable": "q_hat", "offset": 0.0, "slope": 1.0}]}
            ]
        }))
        .unwrap()
    }

    #[test]
    fn lookup_exact_for_multilinear_data_and_factors() {
        // Tolerance 1e-14: the data are affine in each coordinate, so the lookup is exact up to
        // rounding (|values| < 2, a few dozen flops).
        let el = AeroBuildupElement::new("t", &doc(), &idx, &Vec3::new(1.0, 0.0, 0.0)).unwrap();
        let eta = |d: f64| {
            if d < 0.0 {
                1.0 + (d / 0.4) * 0.5
            } else {
                1.0 - (d / 0.4) * 0.2
            }
        };
        for &(a, b, d, lef) in &[
            (0.1, 0.05, 0.17, 0.0),
            (-0.35, -0.29, -0.33, 0.25),
            (0.8, 0.2, 0.0, 0.5),
            (0.45, -0.1, 0.39, 0.1),
        ] {
            let u = [d, lef];
            let (c, fl) = el.coefficients(&ctx(a, b, Vec3::zeros(), &u));
            assert_eq!(fl, 0, "no clamping inside the axes at {a},{b},{d}");
            let cm = f3(a, b, d) * eta(d);
            assert!((c[4] - cm).abs() < 1e-14, "Cm {} vs {}", c[4], cm);
            let a_l = a.min(0.5); // lef table ends at 0.5 rad (no clamp unless factor != 0)
            let cz = (0.05 + 0.2 * a_l) * (1.0 - 2.0 * lef);
            assert!((c[2] - cz).abs() < 1e-14, "CZ {} vs {}", c[2], cz);
        }
    }

    #[test]
    fn zero_factor_skips_lookup_and_flags() {
        let el = AeroBuildupElement::new("t", &doc(), &idx, &Vec3::new(1.0, 0.0, 0.0)).unwrap();
        // α = 0.8 rad is beyond the lef table (0.5) but inside validity; lef = 0.5 → factor 0.
        let u = [0.0, 0.5];
        let (c, fl) = el.coefficients(&ctx(0.8, 0.0, Vec3::zeros(), &u));
        assert_eq!(fl, 0);
        assert_eq!(c[2], 0.0);
        // Same α with lef = 0: the term counts, the lookup clamps at 0.5 rad and is flagged.
        let u = [0.0, 0.0];
        let (c, fl) = el.coefficients(&ctx(0.8, 0.0, Vec3::zeros(), &u));
        assert_eq!(fl, flags::ALPHA_CLAMPED);
        assert!((c[2] - (0.05 + 0.2 * 0.5)).abs() < 1e-15);
    }

    #[test]
    fn control_and_validity_clamps_are_flagged() {
        let el = AeroBuildupElement::new("t", &doc(), &idx, &Vec3::new(1.0, 0.0, 0.0)).unwrap();
        let u = [0.6, 0.0]; // dh beyond its table (and the eta factor table)
        let (c, fl) = el.coefficients(&ctx(0.1, 0.0, Vec3::zeros(), &u));
        assert_eq!(fl, flags::CONTROL_TABLE_CLAMPED);
        assert!((c[4] - f3(0.1, 0.0, 0.4) * 0.8).abs() < 1e-14);
        let (c2, fl) = el.coefficients(&ctx(0.1, 0.6, Vec3::zeros(), &[0.0, 0.0]));
        assert_eq!(fl, flags::BETA_CLAMPED); // validity β max 0.4; table β max 0.3 is the same flag
        assert!((c2[4] - f3(0.1, 0.3, 0.0)).abs() < 1e-14);
    }

    #[test]
    fn rate_factor_uses_nondimensional_rate() {
        let el = AeroBuildupElement::new("t", &doc(), &idx, &Vec3::new(1.0, 0.0, 0.0)).unwrap();
        let q = 2.0; // rad/s -> q_hat = q cbar / 2V = 2*0.5/200 = 0.005
        let (c, fl) = el.coefficients(&ctx(0.0, 0.0, Vec3::new(0.0, q, 0.0), &[0.0, 1.0]));
        assert_eq!(fl, 0);
        // lef = 1 -> factor (1 - 2) = -1 on dCZ_lef(0) = 0.05
        let want = -3.0 * 0.005 - 0.05;
        assert!((c[2] - want).abs() < 1e-15, "{} vs {want}", c[2]);
    }

    #[test]
    fn forces_are_body_axis_and_moments_transfer_to_cg() {
        // One constant term per coefficient; CG 0.2 m aft of the MRP (structural x aft), so
        // r_mrp_b = (+0.2, 0, 0) in body axes (MRP ahead of the CG).
        let one = |c: &str, v: f64| {
            serde_json::json!({"name": c, "coefficient": c,
                "axes": [{"variable": "alpha", "breakpoints": [0.0]}], "values": [v]})
        };
        let d: AeroBuildup = serde_json::from_value(serde_json::json!({
            "schema": AERO_BUILDUP_SCHEMA, "reference": reference(), "validity": validity(),
            "terms": [one("CX", 0.1), one("CY", 0.2), one("CZ", -0.5),
                      one("Cl", 0.01), one("Cm", 0.02), one("Cn", 0.03)]
        }))
        .unwrap();
        let el = AeroBuildupElement::new("t", &d, &idx, &Vec3::new(1.2, 0.0, 0.0)).unwrap();
        let u = [0.0, 0.0];
        let cx = ctx(0.2, 0.1, Vec3::zeros(), &u);
        let mut out = ElementOutput::default();
        el.evaluate(&cx, &mut out);
        let qs = cx.qbar * 2.0;
        let f = Vec3::new(0.1 * qs, 0.2 * qs, -0.5 * qs);
        let r = Vec3::new(0.2, 0.0, 0.0);
        let m = Vec3::new(qs * 4.0 * 0.01, qs * 0.5 * 0.02, qs * 4.0 * 0.03) + r.cross(&f);
        // Tolerance: relative 1e-14 of the force/moment magnitude (a few flops of rounding).
        assert!((out.force_b - f).norm() <= 1e-14 * f.norm());
        assert!((out.moment_b - m).norm() <= 1e-14 * m.norm());
        // Pitching moment check by hand: M = qS c Cm - r_x F_z -> nose-up for CZ < 0 with MRP
        // ahead of the CG (CG aft destabilises), i.e. the TP 1538 term +CZ (x_ref - x_cg).
        assert!(((m.y - qs * 0.5 * 0.02) - (-0.2 * f.z)).abs() < 1e-9);
        assert!(out.moment_per_alpha_dot == Vec3::zeros());
    }

    #[test]
    fn rejects_invalid_documents() {
        let base = serde_json::to_value(doc()).unwrap();
        let bad = |edit: &dyn Fn(&mut serde_json::Value)| {
            let mut v = base.clone();
            edit(&mut v);
            match serde_json::from_value::<AeroBuildup>(v) {
                Err(_) => true,
                Ok(d) => AeroBuildupElement::new("t", &d, &idx, &Vec3::zeros()).is_err(),
            }
        };
        assert!(bad(&|v| v["schema"] = "aeroforge.aero_table/1".into()));
        assert!(bad(&|v| v["terms"] = serde_json::json!([])));
        assert!(bad(
            &|v| v["terms"][0]["axes"][1]["variable"] = "alpha".into()
        ));
        assert!(bad(
            &|v| v["terms"][0]["axes"][0]["variable"] = "gamma".into()
        ));
        assert!(bad(
            &|v| v["terms"][0]["axes"][2]["variable"] = "control:nope".into()
        ));
        assert!(bad(&|v| v["terms"][0]["values"]
            .as_array_mut()
            .unwrap()
            .pop()
            .map(|_| ())
            .unwrap()));
        assert!(bad(
            &|v| v["terms"][1]["factors"][0]["slope"] = serde_json::json!(null)
        ));
        assert!(bad(
            &|v| v["terms"][0]["factors"][0]["values"] = serde_json::json!([1.0])
        ));
        assert!(bad(&|v| v["terms"][0]["coefficient"] = "CL".into()));
        assert!(bad(&|v| v["terms"][0]["axes"] = serde_json::json!([])));
        assert!(bad(&|v| v["terms"][0]["extra"] = 1.into()));
        let four = serde_json::json!({"variable": "mach", "breakpoints": [0.0, 1.0]});
        assert!(bad(&|v| v["terms"][0]["axes"]
            .as_array_mut()
            .unwrap()
            .push(four.clone())));
        // A valid document compiles.
        assert!(!bad(&|_| {}));
    }

    #[test]
    fn low_airspeed_contributes_nothing() {
        let el = AeroBuildupElement::new("t", &doc(), &idx, &Vec3::zeros()).unwrap();
        let u = [0.0, 0.0];
        let mut c = ctx(0.0, 0.0, Vec3::zeros(), &u);
        c.airspeed = 0.5 * V_MIN_AERO;
        let mut out = ElementOutput::default();
        el.evaluate(&c, &mut out);
        assert_eq!(out.flags, flags::LOW_AIRSPEED);
        assert_eq!(out.force_b, Vec3::zeros());
    }
}
