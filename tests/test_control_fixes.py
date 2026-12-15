"""Regression tests for verification defects D4-D7, D10 and the contract clarifications.

References: hand-derived values in each test; exact IEEE-754 binary64 results where the
contract fixes the evaluation order (docs/contracts/controller.md, "Arithmetic").
"""

import json
import math

import numpy as np
import pytest
from control_models import lateral, longitudinal

from aeroforge.control import autopilot
from aeroforge.control.analysis import analyse, trim_flags
from aeroforge.control.contract import ControllerExecutor, validate
from aeroforge.control.lti import are_residual, lqi, lqr, modes_from_poles
from aeroforge.control.pid import DiscretePID, PIDGains

TS = 0.02


def _pid_spec(**over):
    b = {"type": "pid", "id": "p", "measured": "theta", "reference": {"channel": "cmd_theta"},
         "gains": {"kp": -2.0, "ki": -0.5}, "ts": TS, "output": "elevator",
         "limits": {"min": -0.35, "max": 0.35}}
    b.update(over)
    return {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": [b]}


# --------------------------------------------------------------------------------------
# D5: deadbeat discrete pole
# --------------------------------------------------------------------------------------
def test_deadbeat_pole_definition():
    (m,) = modes_from_poles([0.0], TS)
    assert m.zeta == 1.0 and m.wn == math.inf and m.time_constant == 0.0
    assert m.eigenvalue.real == -math.inf
    # continuity: z -> 0 along any direction gives zeta -> 1 (ln|z| dominates arg z)
    for z in (1e-300, -1e-300, 1e-300j):
        (mm,) = modes_from_poles([z], TS)
        assert mm.zeta == pytest.approx(1.0, abs=1e-2)


# --------------------------------------------------------------------------------------
# D4: channel validation in analyse
# --------------------------------------------------------------------------------------
def test_analyse_rejects_channel_the_plant_lacks():
    with pytest.raises(ValueError, match="does not output"):
        analyse(longitudinal(), _pid_spec(measured="phi"))


def test_analyse_rejects_undriven_actuator_and_bad_step_pairs():
    with pytest.raises(ValueError, match="not plant"):
        analyse(longitudinal(), _pid_spec(output="aileron", limits=None))
    with pytest.raises(ValueError, match="step output"):
        analyse(longitudinal(), _pid_spec(), [("cmd_theta", "thetta")])
    with pytest.raises(ValueError, match="step input"):
        analyse(longitudinal(), _pid_spec(), [("cmd_h", "theta")])


def test_analyse_accepts_valid_channels():
    an = analyse(longitudinal(), _pid_spec(), [("cmd_theta", "theta")])
    assert set(an.margins) == {"elevator"}


# --------------------------------------------------------------------------------------
# D6: trim at a limit is flagged (structured accuracy finding) or refused
# --------------------------------------------------------------------------------------
def test_trim_flags_structure():
    spec = _pid_spec(output="throttle", measured="V", reference={"channel": "cmd_V"},
                     gains={"kp": 0.1}, limits={"min": 0.0, "max": 1.0})
    (f,) = trim_flags(spec)
    assert f["code"] == "trim_at_limit" and f["severity"] == "error"
    assert f["channel"] == "throttle" and f["trim"] == 0.0 and f["limits"] == [0.0, 1.0]
    spec["blocks"][0]["output_bias"] = 0.05  # 5 % headroom < 10 %
    (f,) = trim_flags(spec)
    assert f["code"] == "trim_near_limit" and f["severity"] == "warning"
    spec["blocks"][0]["output_bias"] = 0.5
    assert trim_flags(spec) == []


def test_default_trim_design_is_unvalidated_and_can_be_refused():
    m = longitudinal()
    d = autopilot.altitude_hold(m, ts=TS)
    assert d.analysis.status == "unvalidated"
    codes = {(f["code"], f["channel"]) for f in d.analysis.flags}
    assert ("trim_at_limit", "throttle") in codes
    assert d.analysis.summary()["status"] == "unvalidated"
    with pytest.raises(ValueError, match="throttle"):
        analyse(m, d.spec, trim_policy="raise")
    ok = autopilot.altitude_hold(m, ts=TS, trim={"throttle": 0.5})
    assert ok.analysis.status == "ok" and not ok.analysis.flags


# --------------------------------------------------------------------------------------
# D7 / A9: non-finite telemetry is rejected and the state is untouched
# --------------------------------------------------------------------------------------
def _alt_spec():
    return autopilot.altitude_hold(longitudinal(), ts=TS, trim={"throttle": 0.5}).spec


def test_nan_sample_rejected_state_unchanged():
    spec = _alt_spec()
    a, b = ControllerExecutor(spec), ControllerExecutor(spec)
    sig = {"h": 1.0, "theta": 0.01, "q": 0.0, "V": 0.2, "cmd_h": 0.0, "cmd_V": 0.0}
    for ex in (a, b):
        ex.step(sig)
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="not finite"):
            a.step({**sig, "theta": bad})
    assert a.k == b.k
    # identical continuation, bit for bit
    for k in range(50):
        s2 = {**sig, "h": 1.0 - 0.01 * k}
        assert a.step(s2) == b.step(s2)


def test_missing_channel_mid_step_leaves_state_unchanged():
    # The altitude block runs (and would update its integrator) before the pitch block
    # discovers that "q" is missing; the step must be all-or-nothing.
    spec = _alt_spec()
    a, b = ControllerExecutor(spec), ControllerExecutor(spec)
    sig = {"h": 1.0, "theta": 0.01, "q": 0.0, "V": 0.2, "cmd_h": 0.0, "cmd_V": 0.0}
    a.step(sig)
    b.step(sig)
    with pytest.raises(ValueError, match="missing channel 'q'"):
        a.step({k: v for k, v in sig.items() if k != "q"})
    assert a.k == b.k and a.held == b.held
    for _ in range(20):
        assert a.step(sig) == b.step(sig)


def test_nan_in_unread_channel_is_ignored():
    ex = ControllerExecutor(_alt_spec())
    sig = {"h": 1.0, "theta": 0.01, "q": 0.0, "V": 0.2, "cmd_h": 0.0, "cmd_V": 0.0}
    ex.step({**sig, "beta": math.nan})  # not read by this controller


def test_discrete_pid_rejects_nan_input():
    p = DiscretePID(PIDGains(kp=1.0, ki=1.0, ts=TS))
    p.update(1.0, 0.0)
    before = (p.integral, p.d_state, p.x_prev, p.last_v)
    with pytest.raises(ValueError):
        p.update(math.nan, 0.0)
    assert (p.integral, p.d_state, p.x_prev, p.last_v) == before


# --------------------------------------------------------------------------------------
# contract clarifications
# --------------------------------------------------------------------------------------
def test_engage_out_of_range_start_value_is_clamped():
    # A8: u0 = 0.5 > max 0.35 -> start from 0.35, integrator not wound up beyond it.
    ex = ControllerExecutor(_pid_spec())
    ex.engage({"elevator": 0.5, "theta": 0.0, "cmd_theta": 0.0})
    out = ex.step({"theta": 0.0, "cmd_theta": 0.0})
    assert out["elevator"] == 0.35
    pid = ex.blocks[0][1].pid
    assert pid.integral == 0.35  # ((0.35 - 0) - kp*0) - 0
    assert pid.last_v == 0.35


def test_wrap_with_error_derivative_is_rejected():
    spec = _pid_spec(measured="psi", reference={"channel": "cmd_psi"}, output="aileron",
                     gains={"kp": 1.0, "kd": 0.1}, wrap_error=True)
    with pytest.raises(ValueError, match="wrap_error"):
        validate(spec)
    spec["blocks"][0]["derivative"] = {"source": "measurement", "tf": 0.05}
    validate(spec)
    spec["blocks"][0]["gains"] = {"kp": 1.0}
    del spec["blocks"][0]["derivative"]
    validate(spec)  # kd = 0: no derivative, wrapping allowed


def test_state_space_sum_order_is_left_to_right():
    # A5: y = ((C0 x0 + C1 x1) + D0 w0) left to right. With x = [1e16, 1], w = -1e16:
    # (1e16 + 1) rounds to 1e16 (spacing 2 at 1e16), then - 1e16 -> 0.0 exactly. Any other
    # association ((1e16 - 1e16) + 1) would give 1.0.
    spec = {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": [
        {"type": "state_space", "id": "ss", "ts": TS, "A": [[1.0, 0.0], [0.0, 1.0]],
         "B": [[0.0], [0.0]], "C": [[1.0, 1.0]], "D": [[1.0]], "x0": [1e16, 1.0],
         "inputs": [{"channel": "r"}], "outputs": [{"channel": "rudder"}]}]}
    out = ControllerExecutor(spec).step({"r": -1e16})
    assert out["rudder"] == 0.0


def test_pid_sum_order_is_left_to_right():
    # v = ((bias + P) + I) + D: bias = 1e16, P = 1, I = -1e16 -> (1e16 + 1) - 1e16 = 0.0.
    p = DiscretePID(PIDGains(kp=1.0, ts=TS, bias=1e16, anti_windup="none"))
    p.integral = -1e16
    assert p.update(1.0, 0.0) == 0.0


def test_hold_schedule_breakpoint_and_clamping():
    # A7: hold takes the new segment's value at a breakpoint; clamped outside [t0, tN].
    spec = _pid_spec(reference={"schedule": {"t": [0.04, 0.08], "value": [1.0, 2.0],
                                             "interpolation": "hold"}},
                     gains={"kp": 1.0}, limits=None, measured="theta")
    ex = ControllerExecutor(spec)
    outs = [ex.step({"theta": 0.0})["elevator"] for _ in range(6)]
    # t = 0, 0.02 -> 1 (before t0, clamped); 0.04 -> 1; 0.06 -> 1; 0.08 -> 2; 0.10 -> 2
    assert outs == [1.0, 1.0, 1.0, 1.0, 2.0, 2.0]


def test_linear_schedule_formula():
    spec = _pid_spec(reference={"schedule": {"t": [0.0, 0.06], "value": [0.0, 0.3]}},
                     gains={"kp": 1.0}, limits=None)
    ex = ControllerExecutor(spec)
    outs = [ex.step({"theta": 0.0})["elevator"] for _ in range(5)]
    slope = (0.3 - 0.0) / (0.06 - 0.0)
    assert outs == [slope * (k * TS - 0.0) + 0.0 if k * TS < 0.06 else 0.3 for k in range(5)]


def test_spec_roundtrip_json_unchanged_by_executor():
    spec = _alt_spec()
    txt = json.dumps(spec, sort_keys=True)
    ControllerExecutor(spec).step({"h": 0.0, "theta": 0.0, "q": 0.0, "V": 0.0,
                                   "cmd_h": 0.0, "cmd_V": 0.0})
    assert json.dumps(spec, sort_keys=True) == txt


# --------------------------------------------------------------------------------------
# D10: Riccati accuracy
# --------------------------------------------------------------------------------------
def _long_h():
    return longitudinal().subsystem(["V", "alpha", "q", "theta", "h"], ["elevator"])


def test_ill_conditioned_care_refined_and_reported():
    # Backward error tolerance 1e-11 (same as the verifier's, ~5e4 eps).
    m = _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    res = lqr(m, Q, R)
    assert res.backward_error_initial > 1e-9  # the Schur solution alone (measured 1.7e-7)
    assert res.backward_error <= 1e-11 and res.refinement_steps >= 1
    assert are_residual(m, Q, R, res.P) == res.backward_error
    np.testing.assert_allclose(res.K, np.linalg.solve(R, m.B.T @ res.P), rtol=1e-12)
    assert np.all(np.linalg.eigvals(m.A - m.B @ res.K).real < 0)


def test_discrete_and_cross_term_refinement():
    m = _long_h().discretize(TS)
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    res = lqr(m, Q, R)
    assert res.backward_error <= 1e-11
    N = 0.01 * np.ones((5, 1))
    mc = _long_h()
    rc = lqr(mc, Q, R, N)
    assert rc.backward_error <= 1e-11
    # continuous cross-term gain K = R^-1 (B'P + N')
    np.testing.assert_allclose(rc.K, np.linalg.solve(R, mc.B.T @ rc.P + N.T), rtol=1e-12)


def test_lqi_uses_refined_solution():
    m = lateral().subsystem(["beta", "p", "r", "phi"], ["aileron"])
    r = lqi(m, np.eye(5), np.array([[1.0]]), ["phi"])
    aug = r.augmented
    assert are_residual(aug, np.eye(5), np.array([[1.0]]), r.P) <= 1e-11


def test_are_residual_is_scale_invariant():
    # Backward error is unchanged when the whole equation is scaled (Q, R and P by c).
    # c = 2^20 makes every scaled operation exact in binary64, so equality is exact.
    m = _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    P = lqr(m, Q, R).P
    c = 2.0**20
    assert are_residual(m, c * Q, c * R, c * P) == are_residual(m, Q, R, P)


@pytest.mark.parametrize("discrete", [False, True])
def test_refinement_rounding_scale_retains_cancelled_terms(discrete):
    from aeroforge.control.lti import _residual_rounding

    # Scalar system. W = B + N = 1 in both cases. For the discrete equation
    # G = R + B² = 1 too. The inputs to these sums are much larger in case 2.
    one = np.ones((1, 1))

    def estimate(b):
        r = 1 - b * b if discrete else 1
        return _residual_rounding(one, b * one, one, r * one, one, (1 - b) * one, one, discrete)

    assert estimate(2**16) > estimate(1)
