//! Shared helpers for integration tests.
#![allow(dead_code)]
use aeroforge_core::Vec3;
use aeroforge_dynamics::environment::{AtmosphereModel, GravityModel, StandardEnvironment};
use aeroforge_dynamics::{AircraftDynamicsModel, ModelSpec};

pub fn data(name: &str) -> String {
    let p = format!("{}/tests/data/{name}", env!("CARGO_MANIFEST_DIR"));
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{p}: {e}"))
}

pub fn ga_spec() -> ModelSpec {
    serde_json::from_str(&data("academic_ga.json")).unwrap()
}

pub fn ga() -> AircraftDynamicsModel {
    AircraftDynamicsModel::from_spec(ga_spec()).unwrap()
}

/// GA aircraft with ideal (instantaneous) actuators: 13 states.
pub fn ga_ideal() -> AircraftDynamicsModel {
    let mut s = ga_spec();
    for c in &mut s.controls {
        c.tau = 0.0;
        c.rate_max = None;
    }
    AircraftDynamicsModel::from_spec(s).unwrap()
}

pub fn quad() -> AircraftDynamicsModel {
    AircraftDynamicsModel::from_json(&data("academic_quad.json")).unwrap()
}

/// Standard environment: US 1976, constant g0, still air.
pub fn std_env() -> StandardEnvironment {
    StandardEnvironment::default()
}

/// Vacuum, zero gravity (torque-free tests).
pub fn space_env() -> StandardEnvironment {
    StandardEnvironment {
        atmosphere: AtmosphereModel::Constant {
            density: 0.0,
            speed_of_sound: 340.0,
            temperature: 288.15,
            pressure: 0.0,
        },
        gravity: GravityModel::Constant { g: 0.0 },
        wind: None,
    }
}

/// Vacuum with constant gravity g0.
pub fn vacuum_g_env() -> StandardEnvironment {
    StandardEnvironment {
        gravity: GravityModel::Constant {
            g: aeroforge_core::constants::G0,
        },
        ..space_env()
    }
}

pub fn quat(x: &[f64]) -> aeroforge_core::Quat {
    aeroforge_core::Quat::from_quaternion(nalgebra::Quaternion::new(x[6], x[7], x[8], x[9]))
}

pub fn v3(x: &[f64], i: usize) -> Vec3 {
    Vec3::new(x[i], x[i + 1], x[i + 2])
}
