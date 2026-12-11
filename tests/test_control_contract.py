"""Controller contract: validation, executor semantics, parity with python-control."""

import copy
import json

import control as ct
import numpy as np
import pytest
from control_models import lateral, longitudinal

from aeroforge.control import autopilot
from aeroforge.control.analysis import closed_loop, discrete_plant
from aeroforge.control.contract import (
    SCHEMA,
    ControllerExecutor,
    controller_statespace,
    validate,
)


def _pid(bid="a", measured="q", output="elevator", **kw):
    b = {"type": "pid", "id": bid, "measured": measured, "reference": {"constant": 0.0},
         "gains": {"kp": 1.0}, "ts": 0.02, "output": output}
    b.update(kw)
    return b


def _spec(*blocks, base_ts=0.02):
    return {"schema": SCHEMA, "base_ts": base_ts, "blocks": list(blocks)}


@pytest.mark.parametrize("bad", [
    {"schema": "other/1", "base_ts": 0.02, "blocks": [_pid()]},
    _spec(_pid(output="q")),                                      # cannot write telemetry
    _spec(_pid(measured="bogus")),                                # unknown channel
    _spec(_pid(reference={"channel": "sig_x"})),                  # sig read before written
    _spec(_pid("a"), _pid("b")),                                  # two writers of elevator
    _spec(_pid(ts=0.03)),                                         # not a multiple of base
    _spec(_pid(reference={"constant": 1.0, "channel": "cmd_q"})), # two reference kinds
    _spec(_pid(reference={"schedule": {"t": [0, 0], "value": [1, 2]}})),
])
def test_validation_rejects(bad):
    with pytest.raises(ValueError):
        validate(bad)


def _no_limits(spec):
    s = copy.deepcopy(spec)
    for b in s["blocks"]:
        if b["type"] == "pid":
            b["limits"] = {"min": None, "max": None}
        else:
            for o in b["outputs"]:
                o["min"] = o["max"] = None
    return s


def _run_parity(model, spec, commands, N):
    """Executor + plant recursion vs python-control forced_response of the closed loop."""
    ts = spec["base_ts"]
    pd = discrete_plant(model, ts)
    ctrl = controller_statespace(spec)
    cl = closed_loop(pd, ctrl)
    U = np.zeros((cl.ninputs, N))
    for name, val in commands.items():
        U[cl.input_labels.index(name)] = val
    resp = ct.forced_response(cl, timepts=np.arange(N) * ts, inputs=U)
    Y = np.asarray(resp.outputs)

    ex = ControllerExecutor(spec)
    x = np.zeros(len(pd.states))
    log = {name: np.empty(N) for name in cl.output_labels}
    for k in range(N):
        y = pd.C @ x  # D = 0 for state outputs: no algebraic loop
        sig = dict(zip(pd.outputs, y, strict=True)) | commands
        out = ex.step(sig)
        u = np.array([out.get(a, 0.0) for a in pd.inputs])
        for name in log:
            log[name][k] = sig[name] if name in sig else out[name]
        x = pd.A @ x + pd.B @ u
    return cl, Y, log


@pytest.mark.parametrize("which", ["altitude", "heading"])
def test_executor_matches_python_control_closed_loop(which):
    if which == "altitude":
        model = longitudinal()
        spec = _no_limits(autopilot.altitude_hold(model).spec)
        cmds = {"cmd_h": 10.0, "cmd_V": 1.0}
    else:
        model = lateral()
        spec = _no_limits(autopilot.heading_hold(model).spec)
        cmds = {"cmd_psi": 0.2}
    N = 3000
    cl, Y, log = _run_parity(model, spec, cmds, N)
    for i, name in enumerate(cl.output_labels):
        scale = max(np.max(np.abs(Y[i])), 1e-300)
        # Both evaluate the same discrete linear recursion in float64 with different
        # operation order. Round-off per step ~ eps * scale, amplified by the closed loop's
        # l1 impulse-response gain (bounded here by ~1e2) over N = 3000 steps:
        # 3000 * 1e2 * 2.2e-16 ~ 7e-11 relative. Tolerance 1e-9 * scale.
        np.testing.assert_allclose(log[name], Y[i], rtol=0, atol=1e-9 * scale, err_msg=name)


def test_json_round_trip_and_multirate_hold():
    spec = _spec(_pid("slow", measured="theta", output="elevator", ts=0.04,
                      gains={"kp": 2.0, "ki": 1.0}),
                 base_ts=0.02)
    spec2 = json.loads(json.dumps(spec))
    e1, e2 = ControllerExecutor(spec), ControllerExecutor(spec2)
    ys = [0.1, 0.2, 0.3, 0.4]
    o1 = [e1.step({"theta": y})["elevator"] for y in ys]
    o2 = [e2.step({"theta": y})["elevator"] for y in ys]
    assert o1 == o2
    # ts = 2 base steps: updates at k = 0, 2; holds at k = 1, 3.
    # k=0: e=-0.1 -> u = 2*(-0.1) + 0 = -0.2 ; I = 1*0.04*(-0.1) = -0.004
    # k=2: e=-0.3 -> u = -0.6 - 0.004 = -0.604
    np.testing.assert_allclose(o1, [-0.2, -0.2, -0.604, -0.604], atol=1e-15)


def test_schedule_reference_and_limits():
    sched = {"t": [0.0, 0.1], "value": [0.0, 1.0], "interpolation": "linear"}
    spec = _spec(_pid(reference={"schedule": sched}, gains={"kp": 1.0},
                      limits={"min": -0.5, "max": 0.5}))
    ex = ControllerExecutor(spec)
    out = [ex.step({"q": 0.0})["elevator"] for _ in range(8)]
    # r(t) linear 0 -> 1 over 0.1 s at t = 0, .02, .04, ...; clamped by limits at 0.5;
    # clamped to the end value after t = 0.1.
    np.testing.assert_allclose(out, [0.0, 0.2, 0.4, 0.5, 0.5, 0.5, 0.5, 0.5], atol=1e-14)
    hold = dict(sched, interpolation="hold")
    ex = ControllerExecutor(_spec(_pid(reference={"schedule": hold})))
    out = [ex.step({"q": 0.0})["elevator"] for _ in range(7)]
    np.testing.assert_allclose(out, [0, 0, 0, 0, 0, 1, 1], atol=0)


def test_executor_engage_is_bumpless_through_cascade():
    d = autopilot.altitude_hold(longitudinal())
    ex = ControllerExecutor(d.spec)
    sig = {"V": 0.0, "alpha": 0.0, "q": 0.01, "theta": 0.03, "h": 5.0, "cmd_h": 0.0,
           "cmd_V": 0.0, "elevator": 0.02, "throttle": 0.4}
    ex.engage(sig)
    out = ex.step(sig)
    # Actuators start from their current commands, sig_theta_cmd from the current theta.
    assert out["elevator"] == pytest.approx(0.02, abs=1e-15)
    assert out["throttle"] == pytest.approx(0.4, abs=1e-15)
    assert out["sig_theta_cmd"] == pytest.approx(0.03, abs=1e-15)


def test_missing_channel_is_reported():
    ex = ControllerExecutor(_spec(_pid()))
    with pytest.raises(ValueError, match="missing channel"):
        ex.step({})
