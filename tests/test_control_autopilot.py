"""Autopilot workflows: design targets re-verified independently of python-control.

Plants are ZOH-discretised here with SciPy's expm (Van Loan block form) so the checks do not
reuse python-control's discretisation or interconnection.
"""

import json
import math

import numpy as np
import pytest
import scipy.linalg as sla
from control_models import lateral, longitudinal

from aeroforge.control import autopilot
from aeroforge.control.contract import validate
from aeroforge.control.lti import LinearModel

TS = 0.02


def _zoh(m: LinearModel, h: float = TS):
    n, k = m.B.shape
    M = np.zeros((n + k, n + k))
    M[:n, :n], M[:n, n:] = m.A, m.B
    E = sla.expm(M * h)
    return E[:n, :n], E[:n, n:]


def _s(z):
    return np.log(z.astype(complex)) / TS


def _nearest(poles, s0):
    return poles[np.argmin(np.abs(poles - s0))]


def test_pitch_damper_reaches_target_damping():
    m = longitudinal()
    d = autopilot.pitch_damper(m, ts=TS, zeta_target=0.7)
    kq = d.design["kq"]
    assert d.spec["blocks"][0]["gains"]["kp"] == -kq  # elevator = kq q  (sign convention)
    Ad, Bd = _zoh(m)
    poles = _s(np.linalg.eigvals(Ad + kq * np.outer(Bd[:, 0], m.C[2])))
    sp = _nearest(poles, d.design["short_period_closed"])
    # brentq to xtol 1e-12 on a smooth damping-vs-gain curve: 1e-8 on damping.
    assert -sp.real / abs(sp) == pytest.approx(0.7, abs=1e-8)
    assert d.analysis.stable


def test_pitch_attitude_hold_crossover_and_tracking():
    m = longitudinal()
    d = autopilot.pitch_attitude_hold(m, ts=TS)
    kq, kth, ki, wc = (d.design[k] for k in ("kq", "k_theta", "ki_theta", "wc"))
    Ad, Bd = _zoh(m)
    Ain = Ad + kq * np.outer(Bd[:, 0], m.C[2])
    z = np.exp(1j * wc * TS)
    G = m.C[3] @ np.linalg.solve(z * np.eye(5) - Ain, Bd[:, 0])
    L = (kth + ki * TS / (z - 1)) * (-G)
    # Crossover placed exactly at wc (closed-form gain): |L| = 1 to round-off.
    assert abs(L) == pytest.approx(1.0, abs=1e-10)
    assert d.analysis.stable
    # Integral action: unit steady-state step response (DC gain 1, round-off only).
    assert d.analysis.step["theta/cmd_theta"].steady_state == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("fn,pair", [
    (autopilot.altitude_hold, "h/cmd_h"),
    (autopilot.airspeed_hold_throttle, "V/cmd_V"),
])
def test_longitudinal_outer_loops_track(fn, pair):
    d = fn(longitudinal(), ts=TS)
    assert d.analysis.stable
    # Altitude: h is an integrator in the loop (type 1); airspeed: PI. Both give DC gain 1.
    assert d.analysis.step[pair].steady_state == pytest.approx(1.0, abs=1e-9)
    validate(json.loads(json.dumps(d.spec)))


def test_yaw_damper_reaches_target_damping():
    m = lateral()
    d = autopilot.yaw_damper(m, ts=TS, zeta_target=0.4, washout_tau=1.0)
    k = d.design["k_r"]
    Ad, Bd = _zoh(m)
    w = 1.0
    aw, bw = math.exp(-w * TS), (1 - math.exp(-w * TS)) / w   # ZOH of x' = -w x + r
    # washout output = k (r - w x_w); rudder column of Bd is index 1; r is state 2.
    A = np.zeros((6, 6))
    A[:5, :5] = Ad + k * np.outer(Bd[:, 1], m.C[2])
    A[:5, 5] = -k * w * Bd[:, 1]
    A[5, :5] = bw * m.C[2]
    A[5, 5] = aw
    dr = _nearest(_s(np.linalg.eigvals(A)), d.design["dutch_roll_closed"])
    assert -dr.real / abs(dr) == pytest.approx(0.4, abs=1e-8)
    assert d.analysis.stable


def test_roll_and_heading_hold():
    m = lateral()
    r = autopilot.roll_attitude_hold(m, ts=TS)
    Ad, Bd = _zoh(m)
    poles = _s(np.linalg.eigvals(Ad + r.design["k_p"] * np.outer(Bd[:, 0], m.C[1])))
    roll = _nearest(poles, r.design["roll_closed"])
    # Roll pole placed at -1/roll_tau (default tau = half of open loop) to brentq accuracy.
    assert roll.real == pytest.approx(2 * r.design["roll_open"].real, rel=1e-8)
    assert r.analysis.step["phi/cmd_phi"].steady_state == pytest.approx(1.0, abs=1e-9)
    h = autopilot.heading_hold(m, ts=TS)
    assert h.analysis.stable
    assert h.analysis.step["psi/cmd_psi"].steady_state == pytest.approx(1.0, abs=1e-9)
    assert [b["id"] for b in h.spec["blocks"]] == ["heading", "roll_hold", "yaw_damper"]


def test_wrong_sign_convention_is_rejected():
    m = longitudinal()
    flipped = LinearModel(m.A, -m.B, m.C, m.D, m.states, m.inputs, m.outputs)
    with pytest.raises(ValueError, match="sign"):
        autopilot.pitch_damper(flipped)


def test_unreachable_target_reports_best_value():
    with pytest.raises(ValueError, match="best along the tracked locus"):
        autopilot.yaw_damper(lateral(), zeta_target=0.9)
