"""6-DOF reference quadcopter: verification checks A6–A8 of validation/reports/multirotor.md
(tolerances pre-registered there)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge import dynamics as dyn
from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor import simulation as sim


@pytest.fixture(scope="module")
def model() -> dict:
    return sim.dynamics_model()


def test_model_is_valid(model: dict) -> None:
    dyn.validate_model(model)
    assert [c["name"] for c in model["controls"]] == list(sim.CONTROLS)
    tau = cf.motor_time_constant()
    assert all(c["tau"] == tau for c in model["controls"])
    # Förster H2(z): pole 0.9695404 at 500 Hz <=> tau = -1/(500 ln 0.9695404)
    assert tau == pytest.approx(-1 / (500 * math.log(0.9695404)), rel=1e-15)


def test_a6_hover_trim(model: dict) -> None:
    tr = sim.hover_trim(model)
    w = cf.mass() * G0
    u_exact = cf.command_from_thrust(w / 4) / cf.CMD_FULL
    total = sum(cf.thrust_from_command(u * cf.CMD_FULL) for u in tr.controls.values())
    assert total == pytest.approx(w, rel=1e-6)  # through the exact quadratic (grid error)
    tel = dyn.simulate(
        model,
        {
            "initial": {"type": "trim", "spec": {"airspeed": 0.0, "altitude": 0.0}},
            "dt": 1e-3,
            "duration": 1e-3,
        },
    )
    assert float(tel["thrust"][0]) == pytest.approx(w, rel=1e-9)  # the model's own thrust
    for u in tr.controls.values():
        assert u == pytest.approx(u_exact, rel=1e-6)
    assert abs(tr.phi) <= 1e-9 and abs(tr.theta) <= 1e-9
    assert tr.residual_norm <= 1e-10
    assert not tr.saturated


def test_a7_open_loop_roll_step() -> None:
    c0 = cf.command_from_thrust(cf.mass() * G0 / 4)
    r = sim.open_loop_roll_step(0.01 * c0, duration=0.2)
    assert r.flags == []
    p = r.channels["p"]
    ref = sim.analytic_roll_step_rate(0.01 * c0, r.t)
    assert np.max(np.abs(p - ref)) <= 0.02 * np.max(np.abs(p))
    assert p[-1] > 0  # left motors up: right side down, positive roll rate


def test_a8_closed_loop_roll_step_vs_linear() -> None:
    nl = sim.closed_loop_attitude_step("roll", 2.0, duration=1.0)
    li = sim.linear_closed_loop_attitude_step("roll", 2.0, duration=1.0)
    assert nl.flags == []
    diff = np.degrees(np.max(np.abs(nl.channels["phi"] - li.channels["phi"])))
    assert diff <= 0.05 * 2.0
    # the step is actually followed (not a trivial pass with both responses at zero)
    assert np.degrees(nl.channels["phi"][-1]) == pytest.approx(2.0, abs=0.5)


def test_a8_zoh_matches_python_control() -> None:
    """The ZOH discretisation in :func:`linear_closed_loop_attitude_step` equals
    ``control.c2d(..., method='zoh')`` (A8 names python-control)."""
    control = pytest.importorskip("control")
    from scipy.linalg import expm

    model = sim.dynamics_model()
    lin = dyn.linearize(model, {"airspeed": 0.0, "altitude": 0.0}, {"include_actuators": True})
    a, b = lin.full.A, lin.full.B
    ns, ni = a.shape[0], b.shape[1]
    m = np.zeros((ns + ni, ns + ni))
    m[:ns, :ns] = a * sim.DT_CONTROL
    m[:ns, ns:] = b * sim.DT_CONTROL
    e = expm(m)
    sysd = control.c2d(control.ss(a, b, np.eye(ns), np.zeros((ns, ni))), sim.DT_CONTROL, "zoh")
    np.testing.assert_allclose(e[:ns, :ns], sysd.A, rtol=0, atol=1e-12)
    np.testing.assert_allclose(e[:ns, ns:], sysd.B, rtol=0, atol=1e-12)


def test_firmware_pid_signs() -> None:
    """Positive roll error raises the left motors (M3, M4); positive pitch error (nose-up wanted)
    raises the front motors (M1, M4) (legacy mixer, controller_pid.c signs)."""
    ctl = sim.FirmwarePID(30000.0)
    ctl.setpoint["roll"] = 5.0
    m = ctl.step(0, 0, 0, 0, 0, 0)
    assert m[2] > 30000 and m[3] > 30000 and m[0] < 30000 and m[1] < 30000
    ctl = sim.FirmwarePID(30000.0)
    ctl.setpoint["pitch"] = 5.0
    m = ctl.step(0, 0, 0, 0, 0, 0)
    assert m[0] > 30000 and m[3] > 30000 and m[1] < 30000 and m[2] < 30000


@pytest.mark.parametrize(
    ("axis", "step", "channel", "sign"), [("pitch", 2.0, "theta", 1.0), ("yaw", 5.0, "psi", -1.0)]
)
def test_closed_loop_pitch_and_yaw_move_the_right_way(
    axis: str, step: float, channel: str, sign: float
) -> None:
    """Sign check of the other two loops (not a pre-registered tolerance): the firmware yaw
    setpoint is counter-clockwise from above, i.e. negative FRD heading."""
    r = sim.closed_loop_attitude_step(axis, step, duration=0.5)
    assert r.flags == []
    final = np.degrees(r.channels[channel][-1]) * sign
    assert 0.0 < final < 1.5 * step
