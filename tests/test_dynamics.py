"""Python-level checks of the dynamics bindings (analytic references in comments)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge import dynamics as dyn

DATA = Path(__file__).resolve().parents[1] / "crates/aeroforge-dynamics/tests/data"
GA = DATA / "academic_ga.json"
QUAD = DATA / "academic_quad.json"
G0 = 9.80665


def test_validate_and_summary():
    s = dyn.validate_model(GA)
    assert s["n_states"] == 17
    assert [c["name"] for c in s["controls"]] == ["elevator", "aileron", "rudder", "throttle"]
    with pytest.raises(ValueError):
        dyn.load_model('{"schema": "nope"}')


def test_trim_level_and_turn():
    r = dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0})
    # Tolerance: the trim tolerance (1e-10 scaled residual).
    assert r.residual_norm <= 1e-10
    assert r.saturated == []
    # Unaccelerated flight: body load factors (sin θ, 0, cos θ) (analytic), trim tol → 1e-9.
    assert np.allclose(r.load_factors, [math.sin(r.theta), 0.0, math.cos(r.theta)], atol=1e-9)
    t = dyn.trim(
        GA, {"airspeed": 50.0, "altitude": 1000.0, "turn": {"type": "rate", "psi_dot": 0.1}}
    )
    assert abs(t.psi_dot - 0.1) < 1e-12
    with pytest.raises(ValueError, match="trim failed"):
        dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0, "gamma": 0.3})


def test_linearize_modes_and_step_study():
    lin = dyn.linearize(GA, {"airspeed": 50.0, "altitude": 1000.0})
    assert lin.full.A.shape == (12, 12)
    assert lin.longitudinal is not None and lin.longitudinal.state_names == ["u", "w", "q", "theta"]
    labels = {m["label"] for m in lin.full.modes}
    assert {"short_period", "phugoid", "dutch_roll", "roll_subsidence", "spiral"} <= labels
    # The Python eigen-analysis of the returned A must agree with the Rust labels: NumPy's
    # eigenvalues of the longitudinal A (independent LAPACK path) vs Rust (nalgebra Schur).
    ev = np.linalg.eigvals(lin.longitudinal.A)
    sp = next(m for m in lin.longitudinal.modes if m["label"] == "short_period")
    # Tolerance 1e-9 relative: two backward-stable eigen-solvers on a well-conditioned 4x4.
    assert np.min(np.abs(ev - complex(sp["re"], sp["im"]))) < 1e-9 * sp["wn"]
    assert lin.full.step_study is not None and lin.full.step_study["a_max_rel"] < 1e-6
    m = dyn.modes(lin.lateral.A, "lateral")
    assert any(x["label"] == "dutch_roll" for x in m)


def test_simulate_doublet_numpy_out():
    sc = {
        "initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}},
        "inputs": {"elevator": [{"type": "doublet", "t0": 1.0, "width": 0.5, "amplitude": 0.02}]},
        "dt": 0.01,
        "duration": 5.0,
        "error_estimate": True,
    }
    tel = dyn.simulate(GA, sc)
    assert tel["t"].shape == (501,)
    assert tel.units["alpha"] == "rad"
    assert tel.flags.dtype == np.uint32
    assert tel.meta["error_estimate"]["channels"]
    # Positive elevator → nose-down pitch rate during the first half of the doublet.
    q = tel["q"]
    assert q[100:150].min() < -1e-3
    # Quaternion channel stays unit (projection after every step): ≤ 1e-15.
    qn = np.sqrt(tel["q0"] ** 2 + tel["q1"] ** 2 + tel["q2"] ** 2 + tel["q3"] ** 2)
    assert np.max(np.abs(qn - 1.0)) <= 1e-15


def test_ballistic_matches_analytic():
    # Rigid body without force elements in vacuum with constant g0: p(t) = p0 + v0 t + ½ g t².
    # RK4 integrates the quadratic exactly; rounding bound 1e-8 m (see Rust test).
    model = {
        "schema": "aeroforge.dynamics_model/1",
        "name": "ballistic",
        "mass": {"mass": 2.0, "cg_struct": [0, 0, 0], "inertia": {"ixx": 1, "iyy": 1, "izz": 1}},
    }
    env = {
        "atmosphere": {"type": "constant", "density": 0.0, "speed_of_sound": 340.0},
        "gravity": {"type": "constant"},
    }
    sc = {
        "initial": {
            "type": "euler",
            "position_ned": [0.0, 0.0, -500.0],
            "velocity_body": [30.0, 0.0, -5.0],
            "euler": [0.0, 0.0, 0.0],
        },
        "dt": 0.01,
        "duration": 4.0,
        "environment": env,
    }
    tel = dyn.simulate(model, sc)
    t = tel["t"]
    assert np.max(np.abs(tel["pN"] - 30.0 * t)) < 1e-8
    assert np.max(np.abs(tel["pD"] - (-500.0 - 5.0 * t + 0.5 * G0 * t**2))) < 1e-8


def test_quad_hover_thrust_equals_weight():
    r = dyn.trim(QUAD, {"airspeed": 0.0, "altitude": 100.0})
    w = list(r.controls.values())
    # Symmetric quadrotor: equal rotor speeds (analytic), solver tolerance → 1e-6 relative.
    assert np.allclose(w, w[0], rtol=1e-6)
    sc = {
        "initial": {"type": "trim", "spec": {"airspeed": 0.0, "altitude": 100.0}},
        "dt": 0.01,
        "duration": 1.0,
    }
    tel = dyn.simulate(QUAD, sc)
    assert abs(tel["thrust"][0] - 1.5 * G0) < 1e-8 * 1.5 * G0


def test_flag_bits():
    bits = dyn.flag_bits()
    assert bits["alpha_clamped"] == 1
    assert len(set(bits.values())) == len(bits)


def test_json_roundtrip_of_trim_raw():
    r = dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0})
    assert json.loads(json.dumps(r.raw))["iterations"] == r.iterations
