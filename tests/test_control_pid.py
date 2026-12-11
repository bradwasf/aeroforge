"""Reference discrete PID: hand-computed steps, linear equivalence, anti-windup, bumpless."""

import math

import numpy as np
import pytest

from aeroforge.control.pid import DiscretePID, PIDGains, pid_statespace, wrap_pi


def test_first_steps_match_hand_computation():
    # kp=2, ki=1, kd=0.5, tf=0.1, h=0.1 -> ad = tf/(tf+h) = 0.5, bd = kd/(tf+h) = 2.5
    # r = 1, y = [0, 0.1, 0.3]:
    # k=0: e=1.0  P=2.0  D=0 (no history)                   I=0     v=2.0    I+=0.1*1.0
    # k=1: e=0.9  P=1.8  D=0.5*0     + 2.5*(0.9-1.0)=-0.25  I=0.1   v=1.65   I+=0.09
    # k=2: e=0.7  P=1.4  D=0.5*-0.25 + 2.5*(0.7-0.9)=-0.625 I=0.19  v=0.965
    pid = DiscretePID(PIDGains(kp=2, ki=1, kd=0.5, tf=0.1, ts=0.1, anti_windup="none"))
    out = [pid.update(1.0, y) for y in (0.0, 0.1, 0.3)]
    # A few float operations per step: 1e-14 absolute.
    np.testing.assert_allclose(out, [2.0, 1.65, 0.965], rtol=0, atol=1e-14)


def test_derivative_on_measurement_avoids_setpoint_kick():
    g = dict(kp=0.0, kd=1.0, tf=0.0, ts=0.1, anti_windup="none")
    pe = DiscretePID(PIDGains(**g, derivative="error"))
    pm = DiscretePID(PIDGains(**g, derivative="measurement"))
    for p in (pe, pm):
        p.update(0.0, 0.0)
    # Setpoint step 0 -> 1 with y = 0: error derivative = kd*(1-0)/h = 10; measurement: 0.
    assert pe.update(1.0, 0.0) == pytest.approx(10.0, abs=1e-14)
    assert pm.update(1.0, 0.0) == 0.0


def test_rate_channel_derivative():
    pid = DiscretePID(PIDGains(kp=1.0, kd=0.3, ts=0.02, derivative="rate", anti_windup="none"))
    assert pid.update(0.5, 0.1, rate=2.0) == pytest.approx(0.4 - 0.6, abs=1e-15)


@pytest.mark.parametrize("deriv", ["error", "measurement", "rate"])
def test_statespace_form_equals_recursion(deriv):
    g = PIDGains(kp=1.3, ki=0.7, kd=0.4, tf=0.0 if deriv == "rate" else 0.05, ts=0.02,
                 derivative=deriv, anti_windup="none", bias=0.0)
    rng = np.random.default_rng(1)
    N = 500
    r, y, q = rng.normal(size=(3, N))
    pid = DiscretePID(g)
    u_rec = np.array([pid.update(r[k], y[k], q[k] if deriv == "rate" else None)
                      for k in range(N)])
    s = pid_statespace(g)
    x = np.zeros(s.nstates)
    u_ss = np.empty(N)
    A, B, C, D = (np.asarray(m) for m in (s.A, s.B, s.C, s.D))
    for k in range(N):
        w = np.array([r[k], y[k], q[k]]) if deriv == "rate" else np.array([r[k], y[k]])
        # First sample: recursion uses x[k-1] = x[k] (no derivative kick). Match by
        # initialising the stored previous derivative signal.
        if k == 0 and s.nstates == 3:
            x[2] = w[0] - w[1] if deriv == "error" else -w[1]
        u_ss[k] = (C @ x + D @ w)[0]
        x = A @ x + B @ w
    # Same linear recursion with different operation order: round-off ~ N * eps * scale.
    np.testing.assert_allclose(u_ss, u_rec, rtol=0, atol=1e-11)


def test_transfer_function_of_pid():
    kp, ki, kd, tf, h = 2.0, 0.5, 0.3, 0.05, 0.01
    s = pid_statespace(PIDGains(kp=kp, ki=ki, kd=kd, tf=tf, ts=h, anti_windup="none"))
    for w in (0.1, 3.0, 100.0):
        z = np.exp(1j * w * h)
        # Analytic: C(z) = kp + ki h/(z-1) + kd (z-1)/((tf+h) z - tf), from e to v.
        ref = kp + ki * h / (z - 1) + kd * (z - 1) / ((tf + h) * z - tf)
        got = complex(np.asarray(s(z))[0, 0])  # input 0 is r (e = r - y)
        assert abs(got - ref) <= 1e-12 * abs(ref)


def _simulate(method: str, N: int = 2000) -> tuple[np.ndarray, np.ndarray]:
    """First-order plant x' = -x + u (ZOH, h = 0.01 s), |u| <= 1, setpoint 0.9 at t = 0."""
    h = 0.01
    a, b = math.exp(-h), 1 - math.exp(-h)  # exact ZOH of 1/(s+1)
    kp, ki = 0.5, 4.0
    g = PIDGains(kp=kp, ki=ki, ts=h, u_min=-1.0, u_max=1.0, anti_windup=method,
                 kt=ki / kp if method == "back_calculation" else 0.0)
    pid = DiscretePID(g)
    x = 0.0
    ys, us = np.empty(N), np.empty(N)
    for k in range(N):
        u = pid.update(0.9, x)
        ys[k], us[k] = x, u
        x = a * x + b * u
    return ys, us


def _metrics(y: np.ndarray, r: float = 0.9, h: float = 0.01) -> tuple[float, float]:
    overshoot = max(0.0, (y.max() - r) / r)
    outside = np.nonzero(np.abs(y - r) > 0.02 * r)[0]
    settle = (outside[-1] + 1) * h if outside.size else 0.0
    return overshoot, settle


def test_anti_windup_recovers_faster_than_naive_integrator():
    naive = _metrics(_simulate("none")[0])
    for method in ("back_calculation", "conditional"):
        ys, us = _simulate(method)
        ov, st = _metrics(ys)
        # Acceptance (fixed in advance): overshoot at most half and 2 % settling time at
        # most 70 % of the naive integrator's in this saturating step.
        assert ov <= 0.5 * naive[0], (method, ov, naive)
        assert st <= 0.7 * naive[1], (method, st, naive)
        assert np.all(np.abs(us) <= 1.0)


def test_bumpless_engage_and_retune():
    pid = DiscretePID(PIDGains(kp=-2.0, ki=-0.5, kd=-0.8, ts=0.02, derivative="rate",
                               bias=0.01, u_min=-0.3, u_max=0.3))
    pid.engage(0.123, r=0.05, y=0.04, rate=0.2)
    assert pid.update(0.05, 0.04, 0.2) == pytest.approx(0.123, abs=1e-15)
    v_before = pid.last_v
    pid.retune(PIDGains(kp=-3.0, ki=-1.0, kd=-0.5, ts=0.02, derivative="rate", bias=0.01,
                        u_min=-0.3, u_max=0.3), r=0.05, y=0.04, rate=0.2)
    assert pid.update(0.05, 0.04, 0.2) == pytest.approx(v_before, abs=1e-15)

    pf = DiscretePID(PIDGains(kp=1.0, ki=1.0, kd=0.5, tf=0.05, ts=0.02))
    pf.engage(-0.4, r=1.0, y=0.2)
    assert pf.update(1.0, 0.2) == pytest.approx(-0.4, abs=1e-15)


def test_error_wrap_and_validation():
    assert wrap_pi(3 * math.pi) == pytest.approx(math.pi)
    pid = DiscretePID(PIDGains(kp=1.0, ts=0.1, wrap_error=True))
    # r - y = 6.2 rad -> 6.2 - 2 pi
    assert pid.update(3.1, -3.1) == pytest.approx(6.2 - 2 * math.pi, abs=1e-14)
    with pytest.raises(ValueError):
        PIDGains(kp=1.0, ts=0.0)
    with pytest.raises(ValueError):
        PIDGains(kp=1.0, ts=0.1, u_min=1.0, u_max=0.0)
    with pytest.raises(ValueError):
        PIDGains(kp=1.0, ts=0.1, derivative="bogus")
