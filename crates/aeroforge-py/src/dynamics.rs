//! Bindings for `aeroforge-dynamics`: JSON in (models, scenarios, specs), NumPy arrays out.
//! Long computations release the GIL (`Python::detach`).
use aeroforge_dynamics as dy;
use aeroforge_dynamics::linear::{
    LinearModel, Mode, eigen_modes, full_modes, lateral_modes, longitudinal_modes,
};
use numpy::{PyArray1, PyArrayMethods, PyReadonlyArray2};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;

fn verr<E: std::fmt::Display>(e: E) -> PyErr {
    PyValueError::new_err(e.to_string())
}

fn model(json: &str) -> PyResult<dy::AircraftDynamicsModel> {
    dy::AircraftDynamicsModel::from_json(json).map_err(verr)
}

fn env(json: Option<&str>) -> PyResult<dy::StandardEnvironment> {
    let e: dy::StandardEnvironment = match json {
        None => dy::StandardEnvironment::default(),
        Some(s) => serde_json::from_str(s).map_err(verr)?,
    };
    e.validate().map_err(verr)?;
    Ok(e)
}

fn mat<'py>(py: Python<'py>, m: &nalgebra::DMatrix<f64>) -> PyResult<Bound<'py, PyAny>> {
    let (r, c) = (m.nrows(), m.ncols());
    let mut v = Vec::with_capacity(r * c);
    for i in 0..r {
        for j in 0..c {
            v.push(m[(i, j)]);
        }
    }
    Ok(PyArray1::from_vec(py, v).reshape([r, c])?.into_any())
}

/// Validate and summarise a dynamics model JSON. Returns a JSON string with `name`,
/// `n_states`, `state_names`, `controls` and `elements`. Raises ValueError if invalid.
#[pyfunction]
fn dynamics_validate_model(model_json: &str) -> PyResult<String> {
    let m = model(model_json)?;
    let v = serde_json::json!({
        "name": m.name,
        "n_states": m.n_states(),
        "state_names": m.state_names(),
        "controls": m.controls().iter().map(|c| serde_json::json!({
            "name": c.spec.name, "unit": c.spec.unit,
            "min": if c.min.is_finite() { Some(c.min) } else { None },
            "max": if c.max.is_finite() { Some(c.max) } else { None },
            "tau": c.spec.tau, "default": c.spec.default, "state_index": c.state_index,
        })).collect::<Vec<_>>(),
        "elements": m.elements().iter().map(|e| e.name().to_string()).collect::<Vec<_>>(),
    });
    Ok(v.to_string())
}

/// Trim a model. `trim_json` is a TrimSpec; `env_json` an optional environment. Returns the
/// TrimResult as a JSON string. Raises ValueError on failure (message gives the reason).
#[pyfunction]
#[pyo3(signature = (model_json, trim_json, env_json=None))]
fn dynamics_trim(
    py: Python<'_>,
    model_json: &str,
    trim_json: &str,
    env_json: Option<&str>,
) -> PyResult<String> {
    let m = model(model_json)?;
    let e = env(env_json)?;
    let spec: dy::TrimSpec = serde_json::from_str(trim_json).map_err(verr)?;
    let r = py.detach(|| dy::trim(&m, &e, &spec)).map_err(verr)?;
    serde_json::to_string(&r).map_err(verr)
}

fn modes_json(ms: &[Mode]) -> String {
    serde_json::to_string(ms).unwrap_or_else(|_| "[]".into())
}

fn linear_dict<'py>(py: Python<'py>, lm: &LinearModel) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("A", mat(py, &lm.a)?)?;
    d.set_item("B", mat(py, &lm.b)?)?;
    d.set_item("C", mat(py, &lm.c)?)?;
    d.set_item("D", mat(py, &lm.d)?)?;
    d.set_item("state_names", lm.state_names.clone())?;
    d.set_item("input_names", lm.input_names.clone())?;
    d.set_item("output_names", lm.output_names.clone())?;
    d.set_item("x0", PyArray1::from_vec(py, lm.x0.clone()))?;
    d.set_item("u0", PyArray1::from_vec(py, lm.u0.clone()))?;
    d.set_item("y0", PyArray1::from_vec(py, lm.y0.clone()))?;
    if let Some(s) = &lm.step_study {
        d.set_item("step_study", serde_json::to_string(s).map_err(verr)?)?;
    }
    Ok(d)
}

/// Trim, then linearise. Returns a dict with the full 12-state model (`A, B, C, D`, names,
/// operating point, `step_study` JSON), `trim` (JSON), and — when the model has the inputs —
/// the decoupled longitudinal/lateral sub-models and labelled modes (JSON).
/// `options_json`: LinearizeOptions; `long_inputs`/`lat_inputs`: control names for the
/// decoupled sub-models (defaults: elevator+throttle / aileron+rudder when present).
#[pyfunction]
#[pyo3(signature = (model_json, trim_json, options_json=None, env_json=None, long_inputs=None, lat_inputs=None))]
fn dynamics_linearize<'py>(
    py: Python<'py>,
    model_json: &str,
    trim_json: &str,
    options_json: Option<&str>,
    env_json: Option<&str>,
    long_inputs: Option<Vec<String>>,
    lat_inputs: Option<Vec<String>>,
) -> PyResult<Bound<'py, PyDict>> {
    let m = model(model_json)?;
    let e = env(env_json)?;
    let spec: dy::TrimSpec = serde_json::from_str(trim_json).map_err(verr)?;
    let opts: dy::LinearizeOptions = match options_json {
        None => dy::LinearizeOptions::default(),
        Some(s) => serde_json::from_str(s).map_err(verr)?,
    };
    let (tr, lm) = py
        .detach(|| -> dy::Result<_> {
            let tr = dy::trim(&m, &e, &spec)?;
            let lm = dy::linearize(&m, &e, &tr, &opts)?;
            Ok((tr, lm))
        })
        .map_err(verr)?;
    let d = linear_dict(py, &lm)?;
    d.set_item("trim", serde_json::to_string(&tr).map_err(verr)?)?;
    let names: Vec<String> = m.controls().iter().map(|c| c.spec.name.clone()).collect();
    let pick = |given: Option<Vec<String>>, defaults: &[&str]| -> Vec<String> {
        given.unwrap_or_else(|| {
            defaults
                .iter()
                .filter(|n| names.iter().any(|x| x == *n))
                .map(|s| s.to_string())
                .collect()
        })
    };
    let li = pick(long_inputs, &["elevator", "throttle"]);
    let ai = pick(lat_inputs, &["aileron", "rudder"]);
    if !opts.include_actuators {
        let lr: Vec<&str> = li.iter().map(|s| s.as_str()).collect();
        let ar: Vec<&str> = ai.iter().map(|s| s.as_str()).collect();
        let long = lm.longitudinal(&lr).map_err(verr)?;
        let lat = lm.lateral(&ar).map_err(verr)?;
        let lmodes = longitudinal_modes(&long.a);
        let amodes = lateral_modes(&lat.a);
        let fmodes = full_modes(&lm, &lmodes, &amodes, 0.05);
        d.set_item("longitudinal", linear_dict(py, &long)?)?;
        d.set_item("lateral", linear_dict(py, &lat)?)?;
        d.set_item("longitudinal_modes", modes_json(&lmodes))?;
        d.set_item("lateral_modes", modes_json(&amodes))?;
        d.set_item("modes", modes_json(&fmodes))?;
    } else {
        d.set_item("modes", modes_json(&eigen_modes(&lm.a)))?;
    }
    Ok(d)
}

/// Eigen-analysis of a square state matrix. `kind`: "generic", "longitudinal" or "lateral"
/// (selects the labelling heuristic). Returns JSON list of modes.
#[pyfunction]
#[pyo3(signature = (a, kind="generic"))]
fn dynamics_modes(a: PyReadonlyArray2<'_, f64>, kind: &str) -> PyResult<String> {
    let arr = a.as_array();
    let (r, c) = (arr.nrows(), arr.ncols());
    if r != c || r == 0 || arr.iter().any(|v| !v.is_finite()) {
        return Err(PyValueError::new_err(
            "A must be a finite, non-empty square matrix",
        ));
    }
    let m = nalgebra::DMatrix::from_fn(r, c, |i, j| arr[[i, j]]);
    let modes = match kind {
        "generic" => eigen_modes(&m),
        "longitudinal" => longitudinal_modes(&m),
        "lateral" => lateral_modes(&m),
        _ => {
            return Err(PyValueError::new_err(
                "kind must be generic|longitudinal|lateral",
            ));
        }
    };
    Ok(modes_json(&modes))
}

/// Run a scenario (JSON, schema `aeroforge.dynamics_scenario/1`). Returns a dict:
/// `channels` {name: float64 array}, `units` {name: unit}, `flags` (uint32 array),
/// `meta` (JSON: trim, steps, any_flags, flag names, max quaternion projection, error estimate,
/// `physics_revision` of the core that produced it).
#[pyfunction]
fn dynamics_simulate<'py>(
    py: Python<'py>,
    model_json: &str,
    scenario_json: &str,
) -> PyResult<Bound<'py, PyDict>> {
    let m = model(model_json)?;
    let sc: dy::Scenario = serde_json::from_str(scenario_json).map_err(verr)?;
    let tel = py.detach(|| dy::simulate(&m, &sc)).map_err(verr)?;
    let d = PyDict::new(py);
    let ch = PyDict::new(py);
    let units = PyDict::new(py);
    for c in tel.channels.iter() {
        ch.set_item(&c.name, PyArray1::from_slice(py, &c.data))?;
        units.set_item(&c.name, &c.unit)?;
    }
    d.set_item("channels", ch)?;
    d.set_item("units", units)?;
    d.set_item("flags", PyArray1::from_slice(py, &tel.flags))?;
    let meta = serde_json::json!({
        "trim": tel.trim,
        "steps": tel.steps,
        "any_flags": tel.any_flags,
        "flag_names": dy::sim::flag_names(tel.any_flags),
        "max_quat_norm_error": tel.max_quat_norm_error,
        "stopped_early": tel.stopped_early,
        "error_estimate": tel.error_estimate,
        "physics_revision": tel.physics_revision,
    });
    d.set_item("meta", meta.to_string())?;
    Ok(d)
}

/// Telemetry flag bits: {name: bit value}.
#[pyfunction]
fn dynamics_flag_bits(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    let d = PyDict::new(py);
    for (n, b) in dy::flags::ALL {
        d.set_item(n, b)?;
    }
    Ok(d)
}

/// Physics/numerics revision of the dynamics core (`aeroforge_dynamics::PHYSICS_REVISION`).
#[pyfunction]
fn dynamics_physics_revision() -> u32 {
    dy::PHYSICS_REVISION
}

/// Register the dynamics functions on the extension module.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(dynamics_validate_model, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_trim, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_linearize, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_modes, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_simulate, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_flag_bits, m)?)?;
    m.add_function(wrap_pyfunction!(dynamics_physics_revision, m)?)?;
    Ok(())
}
