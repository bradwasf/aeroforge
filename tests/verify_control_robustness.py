"""Independent check of the parametric Monte Carlo (``aeroforge.control.robustness``).

The fixed controller is a pitch damper (``elevator = kq q``, no controller states), so the
closed loop of every sample is, independently of python-control, ``Ad + kq Bd[:, e] e_q^T``
with ``(Ad, Bd)`` the SciPy-expm ZOH of the sampled plant. Spectral radius tolerance 1e-12
absolute (eigenvalues of the same 4x4 matrix computed by two dense routes; |z| ~ 1).
"""

import numpy as np
import pytest
from control_models import longitudinal
from control_verify_oracle import zoh

from aeroforge.control import autopilot
from aeroforge.control.lti import LinearModel
from aeroforge.control.robustness import Normal, Uniform, monte_carlo

TS = 0.02


def _plant(p):
    m = longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator", "throttle"])
    A = m.A.copy()
    A[2, 1] *= p["k_Malpha"]  # M_alpha scale; a negative factor makes the airframe statically unstable
    A[2, 2] *= p["k_Mq"]
    return LinearModel(A, m.B, m.C, m.D, m.states, m.inputs, m.outputs)


@pytest.mark.slow
def test_monte_carlo_matches_independent_closed_loop_and_is_deterministic():
    nominal = _plant({"k_Malpha": 1.0, "k_Mq": 1.0})
    d = autopilot.pitch_damper(nominal, ts=TS)
    kq = d.design["kq"]
    dist = {"k_Malpha": Uniform(-1.5, 2.0), "k_Mq": Normal(1.0, 0.3)}
    r1 = monte_carlo(_plant, d.spec, dist, 60, seed=11)
    r2 = monte_carlo(_plant, d.spec, dist, 60, seed=11)
    np.testing.assert_array_equal(r1.max_abs_pole_z, r2.max_abs_pole_z)
    for k in dist:
        np.testing.assert_array_equal(r1.params[k], r2.params[k])
    rho = []
    for i in range(r1.n):
        m = _plant({k: r1.params[k][i] for k in dist})
        Ad, Bd = zoh(m.A, m.B, TS)
        Acl = Ad + kq * np.outer(Bd[:, 0], np.eye(4)[2])
        rho.append(np.max(np.abs(np.linalg.eigvals(Acl))))
    rho = np.array(rho)
    np.testing.assert_allclose(r1.max_abs_pole_z, rho, atol=1e-12)
    np.testing.assert_array_equal(r1.stable, rho < 1.0)
    assert 0 < r1.stable.sum() < r1.n  # the sweep exercises both outcomes
    for key in ("gm_db", "pm_deg", "delay_margin_s", "disk_alpha"):
        assert np.all(r1.margins["elevator"][key][~r1.stable] == 0.0)
