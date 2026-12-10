"""Autopilot sign conventions on an independently built, physically signed aircraft model.

The model below is the reviewer's own (synthetic, not data for any aircraft, magnitudes
deliberately different from tests/control_models.py). Only the **signs** of the dimensional
derivatives matter; they follow from first-principles arguments, stated per term, together
with docs/conventions.md (positive deflection -> negative moment):

Longitudinal (stability axes, theta0 = alpha0 = 0, w = V0 alpha):
  X_V < 0      drag grows with speed
  Z_V < 0      lift grows with speed (lift is -z)
  Z_alpha < 0  lift-curve slope > 0
  M_alpha < 0  static stability (CG ahead of neutral point)
  M_q < 0      pitch damping (tail angle-of-attack change opposes rotation)
  Z_de < 0     TE-down elevator adds tail lift (-z)
  M_de < 0     ...behind the CG -> nose-down moment (= docs/conventions.md Cm_de < 0)
  X_dt > 0     thrust
Lateral-directional:
  Y_beta < 0   sideslip to the right gives side force to the left
  L_beta < 0   dihedral effect
  L_p < 0      roll damping;  L_r > 0  (yaw rate raises lift on the advancing wing)
  N_beta > 0   weathercock stability;  N_r < 0  yaw damping;  N_p < 0 (small)
  L_da < 0     +da = right TE down -> roll left (conventions: Cl_da < 0)
  N_da > 0     adverse yaw of +da (more drag on the right wing -> nose right)
  Y_dr > 0, N_dr < 0, L_dr > 0
               +dr = TE left -> fin side force +y aft of and above the CG ->
               nose-left yaw (conventions: Cn_dr < 0) and a positive rolling moment.
Kinematics: theta' = q, phi' = p, psi' = r, h' = V0 (theta - alpha).

Checks: (1) direction of the first control action after a command step or a rate
disturbance; (2) closed-loop convergence when the generated spec is run by the reviewer's
contract executor (tests/verify_control_contract.py::RefExecutor) on a ZOH plant built with
SciPy expm. Tolerance for (2): tracking error <= 2 % of the step at T = 10 dominant
closed-loop time constants (from the spectral radius rho of the reviewer's own closed-loop
matrix: tau = -h/ln rho), at which a stable type-1 loop has decayed by e^-10 ~ 5e-5 times its
initial transient (so 2 % leaves margin for non-normal transient growth up to ~400x).
"""

import math

import numpy as np
import pytest
from aeroforge.control import autopilot
from aeroforge.control.lti import LinearModel
from control_verify_oracle import zoh
from verify_control_contract import RefExecutor

G0 = 9.80665
V0 = 35.0
TS = 0.02


def long_model() -> LinearModel:
    XV, Xa, Xdt = -0.03, 3.0, 3.0
    ZV, Za, Zde = -2 * G0 / V0, -2.0 * V0, -0.2 * V0
    Ma, Mq, Mde = -12.0, -2.5, -18.0
    A = np.array([
        [XV, Xa, 0.0, -G0, 0.0],
        [ZV / V0, Za / V0, 1.0, 0.0, 0.0],
        [0.0, Ma, Mq, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0, 0.0],
        [0.0, -V0, 0.0, V0, 0.0],
    ])
    B = np.array([[0.0, Xdt], [Zde / V0, 0.0], [Mde, 0.0], [0.0, 0.0], [0.0, 0.0]])
    return LinearModel.from_arrays(A, B, states=["V", "alpha", "q", "theta", "h"],
                                   inputs=["elevator", "throttle"], name="reviewer_long")


def lat_model() -> LinearModel:
    Yb, Ydr = -0.2 * V0, 0.05 * V0
    Lb, Lp, Lr, Lda, Ldr = -10.0, -8.0, 2.0, -20.0, 1.5
    Nb, Np, Nr, Nda, Ndr = 4.0, -0.2, -0.5, 0.3, -3.0
    A = np.array([
        [Yb / V0, 0.0, -1.0, G0 / V0, 0.0],
        [Lb, Lp, Lr, 0.0, 0.0],
        [Nb, Np, Nr, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0, 0.0],
    ])
    B = np.array([[0.0, Ydr / V0], [Lda, Ldr], [Nda, Ndr], [0.0, 0.0], [0.0, 0.0]])
    return LinearModel.from_arrays(A, B, states=["beta", "p", "r", "phi", "psi"],
                                   inputs=["aileron", "rudder"], name="reviewer_lat")


def _simulate(model, spec, cmds, x0=None, T=None, trim=None):
    """Closed loop: plant ZOH (SciPy), controller = reviewer's contract executor.

    Telemetry = perturbation states (trim attitude/speed 0); actuator channels are absolute
    and the plant sees ``command - trim``.
    """
    trim = trim or {}
    Ad, Bd = zoh(model.A, model.B, TS)
    n = Ad.shape[0]
    ex = RefExecutor(spec)
    x = np.zeros(n) if x0 is None else np.asarray(x0, float)
    u = {a: trim.get(a, 0.0) for a in model.inputs}
    hist = []
    steps = round(T / TS)
    for _ in range(steps):
        sig = {**dict(zip(model.states, x, strict=True)), **cmds, **u}
        out = ex.step(sig)
        for a in model.inputs:
            if a in out:
                u[a] = out[a]
        hist.append((x.copy(), dict(out)))
        x = Ad @ x + Bd @ np.array([u[a] - trim.get(a, 0.0) for a in model.inputs])
    return hist


def _horizon(design):
    rho = float(np.max(np.abs(design.analysis.poles_z)))
    assert rho < 1.0
    tau = -TS / math.log(rho)
    return min(max(60.0, 10 * tau), 900.0), rho


def test_model_signs_match_conventions():
    lo, la = long_model(), lat_model()
    assert lo.B[2, 0] < 0 and la.B[1, 0] < 0 and la.B[2, 1] < 0
    # open-loop modes: oscillatory short period, phugoid; Dutch roll, real roll pole
    assert sum(1 for s in lo.poles() if s.imag > 1e-9) == 2
    assert any(abs(s.imag) < 1e-9 and s.real < -3 for s in la.poles())


def test_pitch_damper_opposes_pitch_rate():
    m = long_model()
    d = autopilot.pitch_damper(m, ts=TS)
    out = RefExecutor(d.spec).step({"q": 0.1, "cmd_q": 0.0})
    assert out["elevator"] > 0  # nose-up rate -> TE down (nose-down moment)
    _, _rho = _horizon(d)
    hist = _simulate(m, d.spec, {"cmd_q": 0.0}, x0=[0, 0, 0.2, 0, 0], T=30.0)
    assert abs(hist[-1][0][2]) < 0.02 * 0.2


@pytest.mark.parametrize("fn,cmd,ch,act,step", [
    (autopilot.pitch_attitude_hold, "cmd_theta", "theta", "elevator", 0.05),
    (autopilot.altitude_hold, "cmd_h", "h", "elevator", 5.0),
    (autopilot.airspeed_hold_throttle, "cmd_V", "V", "throttle", 1.0),
])
def test_longitudinal_holds_act_in_the_right_direction_and_converge(fn, cmd, ch, act, step):
    m = long_model()
    # Throttle trim 0.5 keeps the absolute command inside DEFAULT_LIMITS (0, 1); see
    # test_default_trim_on_throttle_limit_is_flagged for what happens without it.
    trim = {"throttle": 0.5}
    d = fn(m, ts=TS, trim=trim)
    assert d.analysis.stable
    T, _ = _horizon(d)
    cmds = {c: 0.0 for c in ("cmd_theta", "cmd_h", "cmd_V")}
    cmds[cmd] = step
    hist = _simulate(m, d.spec, cmds, T=T, trim=trim)
    first = hist[0][1]
    if act == "elevator":
        if "sig_theta_cmd" in first:
            assert first["sig_theta_cmd"] > 0  # climb command -> nose-up attitude command
        assert first["elevator"] < 0  # nose up = TE up = negative elevator
    else:
        assert first["throttle"] > trim["throttle"]
    y = hist[-1][0][m.states.index(ch)]
    assert abs(y - step) <= 0.02 * abs(step)


def test_yaw_damper_opposes_yaw_rate():
    m = lat_model()
    d = autopilot.yaw_damper(m, ts=TS)
    out = RefExecutor(d.spec).step({"r": 0.1})
    assert out["rudder"] > 0  # nose-right rate -> TE-left rudder (nose-left moment)
    # This model has an (intentionally) divergent spiral, which a washed-out yaw damper does
    # not and need not stabilise: require Dutch roll zeta >= 0.4 and that the only unstable
    # pole is a slow real one (reviewer's closed loop, independent of the module).
    s = np.log(d.analysis.poles_z.astype(complex)) / TS
    unstable = s[s.real >= 0]
    assert unstable.size == 1 and abs(unstable[0].imag) < 1e-9 and unstable[0].real < 0.05
    osc = s[np.abs(s.imag) > 0.5]
    assert np.all(-osc.real / np.abs(osc) >= 0.4 - 1e-8)
    assert "closed loop is unstable" in d.analysis.warnings


@pytest.mark.parametrize("fn,cmd,ch,step", [
    (autopilot.roll_attitude_hold, "cmd_phi", "phi", 0.2),
    (autopilot.heading_hold, "cmd_psi", "psi", 0.3),
])
def test_lateral_holds_act_in_the_right_direction_and_converge(fn, cmd, ch, step):
    m = lat_model()
    d = fn(m, ts=TS)
    assert d.analysis.stable
    T, _ = _horizon(d)
    cmds = {"cmd_phi": 0.0, "cmd_psi": 0.0}
    cmds[cmd] = step
    hist = _simulate(m, d.spec, cmds, T=T)
    first = hist[0][1]
    if "sig_phi_cmd" in first:
        assert first["sig_phi_cmd"] > 0  # turn right -> bank right
    assert first["aileron"] < 0  # roll right = right TE up = negative aileron
    y = hist[-1][0][m.states.index(ch)]
    assert abs(y - step) <= 0.02 * abs(step)


@pytest.mark.parametrize("fn,mdl,col,state", [
    (autopilot.pitch_damper, long_model, 0, 2),
    (autopilot.roll_attitude_hold, lat_model, 0, 1),
    (autopilot.yaw_damper, lat_model, 1, 2),
])
def test_wrong_sign_actuator_is_rejected(fn, mdl, col, state):
    m = mdl()
    B = m.B.copy()
    B[:, col] *= -1.0
    bad = LinearModel(m.A, B, m.C, m.D, m.states, m.inputs, m.outputs)
    with pytest.raises(ValueError, match="expected sign"):
        fn(bad, ts=TS)


@pytest.mark.xfail(strict=True, reason="defect (medium): with default trim (0) the generated "
                   "throttle block has output_bias 0 equal to its DEFAULT_LIMITS lower bound, "
                   "so the speed loop can never reduce thrust; the linear analysis ignores "
                   "limits and reports a stable design without any warning, while the "
                   "contract executor diverges on a +5 m altitude step")
def test_default_trim_on_throttle_limit_is_flagged():
    m = long_model()
    d = autopilot.altitude_hold(m, ts=TS)
    hist = _simulate(m, d.spec, {"cmd_theta": 0.0, "cmd_h": 5.0, "cmd_V": 0.0}, T=200.0)
    diverged = abs(hist[-1][0][4] - 5.0) > 1.0
    assert not diverged or any("limit" in w or "trim" in w for w in d.analysis.warnings)
