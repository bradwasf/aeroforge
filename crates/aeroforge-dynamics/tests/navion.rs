//! Navion (Teper, NASA CR-96008) modes: linearise the nonlinear 6-DOF built from Teper's
//! nondimensional derivatives and compare with Teper's published mode characteristics.
//!
//! All inputs are read from data/reference/navion/source-data.json (research worker, verified
//! transcription) — nothing is hard-coded except unit conversion factors (NIST SP 811 via
//! aeroforge_core::units) and the documented modelling choices below.
//!
//! Modelling choices (documented in validation/reports/dynamics.md):
//! * S = 184 ft² (`teper.S_fig`): Teper's dimensional derivatives (from which the modes were
//!   computed) are consistent with 184 ft², not the 180 ft² printed in Table X-A (e.g.
//!   Xu = −2 CD q̄S/(mU) = −0.0451 1/s only with 184 ft²).
//! * Aileron sign flipped (Teper: δa > 0 gives positive rolling moment; AeroForge: negative).
//! * Teper's derivatives are **stability-axis** derivatives at the reference condition. The body
//!   x axis is therefore aligned with the reference stability axis (α measured from it), so the
//!   derivatives apply directly as body-axis derivatives: CL = CL_ref + CL_α α,
//!   CD = CD_ref + CD_α α, Cm = Cm_α α. HISTORY: the first run placed body x at the printed
//!   α0 = 0.6° from the stability axis and treated the stability-axis derivatives as body-axis
//!   ones; the spiral root then differed by −17.6 % (tolerance 15 %) because the 0.6° axis
//!   rotation shifts Cl_r/Cn_p by 3–5 % and the spiral root is a near-cancellation. Fixed by this
//!   axis choice; tolerances unchanged (see validation report).
//! * Missing derivatives (CL_q, CY_p, CY_r) are zero, as in Teper's tables.
//! * Thrust constant with speed (consistent with Teper's Xu = −2CD q̄S/(mU)), along body x at CG.
//! * Uniform atmosphere with Teper's ρ; constant g0; mass m = Teper's 85.4 slug.
use aeroforge_core::constants::G0;
use aeroforge_core::units::{DEG, FT, FT2, SLUG, SLUG_FT2};
use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::linear::{Mode, lateral_modes, longitudinal_modes};
use aeroforge_dynamics::{AircraftDynamicsModel, LinearizeOptions, TrimSpec, linearize, trim};
use serde_json::{Value, json};

fn values() -> Vec<Value> {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../data/reference/navion/source-data.json"
    );
    let d: Value =
        serde_json::from_str(&std::fs::read_to_string(p).expect("navion source data")).unwrap();
    d["values"].as_array().unwrap().clone()
}

fn get(vals: &[Value], id: &str) -> f64 {
    let v = vals
        .iter()
        .find(|v| v["id"] == id)
        .unwrap_or_else(|| panic!("missing {id}"));
    v["value"]
        .as_f64()
        .unwrap_or_else(|| panic!("{id} not numeric"))
}

fn find<'a>(ms: &'a [Mode], l: &str) -> &'a Mode {
    ms.iter()
        .find(|m| m.label == l)
        .unwrap_or_else(|| panic!("no {l}: {ms:?}"))
}

#[test]
fn navion_teper_modes() {
    let v = values();
    let g = |id: &str| get(&v, id);
    // flight condition and geometry (converted to SI)
    let vt = g("teper.flight.vt") * FT;
    let rho = g("teper.flight.rho") * SLUG / (FT * FT * FT);
    // printed α0 (body/fuselage reference) — reported only; see the axis note in module docs
    let alpha0 = g("teper.flight.alpha0") * DEG;
    let s = g("teper.S_fig") * FT2;
    let b = g("teper.b") * FT;
    let c = g("teper.c") * FT;
    let m = g("teper.m") * SLUG;
    let (ix, iy, iz, ixz) = (
        g("teper.Ix") * SLUG_FT2,
        g("teper.Iy") * SLUG_FT2,
        g("teper.Iz") * SLUG_FT2,
        g("teper.Ixz") * SLUG_FT2,
    );
    let d = |n: &str| g(&format!("deriv.teper.{n}"));
    let (cl, cd) = (d("CL"), d("CD"));
    let model = json!({
        "schema": "aeroforge.dynamics_model/1",
        "name": "Navion (Teper CR-96008 estimated derivatives)",
        "reference": {"S": s, "b": b, "cbar": c, "moment_ref_struct": [0.0, 0.0, 0.0]},
        "mass": {"mass": m, "cg_struct": [0.0, 0.0, 0.0], "inertia": {"ixx": ix, "iyy": iy, "izz": iz, "ixz": ixz}},
        "controls": [
            {"name": "elevator", "unit": "rad"}, {"name": "aileron", "unit": "rad"},
            {"name": "rudder", "unit": "rad"}, {"name": "throttle", "unit": "-", "default": 0.5}
        ],
        "elements": [
            {"type": "derivatives", "derivatives": {
                "CL0": cl, "CL_alpha": d("CL_alpha"), "CL_alphadot": d("CL_alphadot"),
                "CD0": cd, "CD_alpha": d("CD_alpha"),
                "Cm0": 0.0, "Cm_alpha": d("Cm_alpha"), "Cm_q": d("Cm_q"), "Cm_alphadot": d("Cm_alphadot"),
                "CY_beta": d("CY_beta"), "Cl_beta": d("Cl_beta"), "Cl_p": d("Cl_p"), "Cl_r": d("Cl_r"),
                "Cn_beta": d("Cn_beta"), "Cn_p": d("Cn_p"), "Cn_r": d("Cn_r"),
                "controls": {
                    "elevator": {"CL": d("CL_de"), "CD": d("CD_de"), "Cm": -0.0},
                    "aileron": {"CY": -d("CY_da"), "Cl": -d("Cl_da"), "Cn": -d("Cn_da")},
                    "rudder": {"CY": d("CY_dr"), "Cl": d("Cl_dr"), "Cn": d("Cn_dr")}
                },
                "validity": {"alpha": [-0.3, 0.3], "beta": [-0.3, 0.3], "mach": [0.0, 0.3]}
            }},
            {"type": "propulsion_table", "table": {
                "schema": "aeroforge.propulsion_table/1",
                "engines": [{"id": "e", "position_struct": [0.0, 0.0, 0.0], "thrust_axis_struct": [-1.0, 0.0, 0.0],
                    "axes": {"throttle": [0.0, 1.0], "airspeed": [0.0], "altitude": [0.0]},
                    "thrust": [0.0, 2.0 * m * G0], "fuel_flow": [0.0, 0.0], "power_draw": [0.0, 0.0]}]}}
        ]
    });
    let mut model = model;
    // Teper's Cm_δe (−11.1892 1/s² dimensional) is not in the nondimensional list we read; the
    // elevator only matters for trim (δe ≈ 0 here), so Cm_δe is taken from M_δe: Cm_δe =
    // M_δe·Iy/(q̄ S c̄). This does not affect the A matrix.
    let qbar = 0.5 * rho * vt * vt;
    let cm_de = g("dimderiv.teper.Mde") * iy / (qbar * s * c);
    model["elements"][0]["derivatives"]["controls"]["elevator"]["Cm"] = json!(cm_de);
    let ac = AircraftDynamicsModel::from_json(&model.to_string()).unwrap();
    let env = StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: rho,
            speed_of_sound: vt / g("teper.flight.mach"),
            temperature: 288.15,
            pressure: 101_325.0,
        },
        gravity: GravityModel::Constant { g: G0 },
        wind: None,
    };
    let tr = trim(&ac, &env, &TrimSpec::straight_level(vt, 0.0)).unwrap();
    let lm = linearize(&ac, &env, &tr, &LinearizeOptions::default()).unwrap();
    let lon = longitudinal_modes(&lm.longitudinal(&["elevator"]).unwrap().a);
    let lat = lateral_modes(&lm.lateral(&["aileron", "rudder"]).unwrap().a);
    let t = |n: &str| g(&format!("modes.teper.{n}"));
    let sp = find(&lon, "short_period");
    let ph = find(&lon, "phugoid");
    let dr = find(&lat, "dutch_roll");
    let ro = find(&lat, "roll_subsidence");
    let spi = find(&lat, "spiral");
    // (quantity, model, Teper, tolerance) — tolerances fixed before the first run, see module
    // docs and the validation report: 3 % for frequencies/roll root, 10 % (phugoid ζ) and 5 %
    // (Dutch-roll ζ) for damping ratios, 15 % for the spiral root (near-cancellation of
    // Clβ·Cnr − Cnβ·Clr makes it ≈ 7 % sensitive to 3-digit rounding).
    let rows = [
        ("short period wn", sp.wn, t("short_period.omega_n"), 0.03),
        ("short period zeta", sp.zeta, t("short_period.zeta"), 0.03),
        ("phugoid wn", ph.wn, t("phugoid.omega_n"), 0.03),
        ("phugoid zeta", ph.zeta, t("phugoid.zeta"), 0.10),
        ("dutch roll wn", dr.wn, t("dutch_roll.omega_n"), 0.03),
        ("dutch roll zeta", dr.zeta, t("dutch_roll.zeta"), 0.05),
        ("roll 1/T", -ro.re, t("roll.inv_T"), 0.03),
        ("spiral 1/T", -spi.re, t("spiral.inv_T"), 0.15),
    ];
    println!(
        "Navion trim: alpha (from reference stability axis) {:.5} rad (printed alpha0 {alpha0:.5} rad w.r.t. body reference), CL {:.4}, residual {:.2e}",
        tr.alpha,
        m * G0 / (qbar * s),
        tr.residual_norm
    );
    let mut ok = true;
    for (n, a, r, tol) in rows {
        let e = (a - r) / r;
        println!(
            "  {n:<18} model {a:>9.5}  Teper {r:>9.5}  diff {:+6.2} %  (tol {:.0} %)",
            100.0 * e,
            100.0 * tol
        );
        ok &= e.abs() <= tol;
    }
    assert!(
        ok,
        "Navion mode comparison outside tolerance (see table above)"
    );
}
