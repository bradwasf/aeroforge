"""Implementer regression tests (Python surface) for the resolution of re-check findings R1-R6.

See validation/reports/dynamics-verification.md §11. Expectations (written before the first run):

* R6: ``TrimResult`` exposes ``warnings`` (list of str), ``seed_attempts`` (int ≥ 1) and
  ``initial_alpha_used`` (float) equal to the core's JSON (``raw``); a normal trim has no warning.
* ``flag_bits()`` exposes ``nondim_rate_unvalidated`` = 1 << 12 next to ``nondim_rate_clamped``.
* R1: a rotor model with an explicit ``cl_max`` validates; ``cl_max`` = 0 is rejected.
* R4: a fixed-step run whose step leaves the stability region along the trajectory raises
  ``RuntimeError``/``ValueError`` from ``simulate`` instead of returning wrong telemetry.
* ``PHYSICS_REVISION`` is the core's revision (2 after this change; 3 since the rotor
  zero-thrust profile-power fix).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aeroforge import dynamics as dyn

DATA = Path(__file__).resolve().parents[1] / "crates/aeroforge-dynamics/tests/data"
GA = DATA / "academic_ga.json"
QUAD = DATA / "academic_quad.json"


def test_r6_trim_notes_are_typed_and_match_raw() -> None:
    r = dyn.trim(GA, {"airspeed": 50.0, "altitude": 1000.0})
    assert r.warnings == [] and r.raw["warnings"] == []
    assert isinstance(r.seed_attempts, int) and r.seed_attempts >= 1
    assert r.seed_attempts == r.raw["seed_attempts"]
    assert isinstance(r.initial_alpha_used, float)
    assert r.initial_alpha_used == r.raw["initial_alpha_used"]
    spec = {
        "airspeed": 50.0,
        "altitude": 1000.0,
        "free_controls": ["elevator", "throttle", "aileron"],
        "fixed_controls": {"rudder": 0.0},
        "initial_controls": {"rudder": 0.2},
    }
    r2 = dyn.trim(GA, spec)
    assert r2.warnings == r2.raw["warnings"]
    assert any("rudder" in w and "ignored" in w for w in r2.warnings)


def test_new_flag_bit_exposed() -> None:
    bits = dyn.flag_bits()
    assert bits["nondim_rate_unvalidated"] == 1 << 12
    assert bits["nondim_rate_clamped"] == 1 << 11


def test_r1_cl_max_field() -> None:
    model = json.loads(QUAD.read_text())
    rotors = [e for e in model["elements"] if e["type"] == "rotor"]
    assert rotors
    for e in rotors:
        e["cl_max"] = 1.4
    dyn.validate_model(model)
    rotors[0]["cl_max"] = 0.0
    with pytest.raises(ValueError, match="cl_max"):
        dyn.validate_model(model)


def test_r4_late_instability_raises() -> None:
    model = json.loads(GA.read_text())
    model["elements"][0]["derivatives"]["Cl_p"] *= 10.0
    scenario = {
        "initial": {"type": "trim", "spec": {"airspeed": 50.0, "altitude": 1000.0}},
        "inputs": {
            "elevator": [{"type": "step", "t0": 0.0, "amplitude": 0.06}],
            "throttle": [{"type": "step", "t0": 0.0, "amplitude": 0.5}],
            "aileron": [{"type": "pulse", "t0": 1.0, "width": 0.1, "amplitude": 0.01}],
        },
        "dt": 0.025,
        "duration": 6.0,
        "integrator": {"type": "rk4"},
    }
    with pytest.raises((RuntimeError, ValueError), match="along the trajectory"):
        dyn.simulate(model, scenario)


def test_physics_revision() -> None:
    assert dyn.PHYSICS_REVISION == 3
