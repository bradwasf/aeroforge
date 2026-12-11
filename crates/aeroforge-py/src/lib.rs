//! Python bindings: exposed as `aeroforge._core`.
use pyo3::prelude::*;

mod dynamics;

/// Version of the compiled core.
#[pyfunction]
fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(core_version, m)?)?;
    dynamics::register(m)?;
    Ok(())
}
