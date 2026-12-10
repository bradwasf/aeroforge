"""Independent verification of LQR / LQI in ``aeroforge.control.lti`` (reviewer-written).

References (derived here, not taken from the implementation):
* CARE ``A'P + PA - PBR^-1B'P + Q = 0``, ``K = R^-1 B'P``; DARE
  ``A'PA - P - A'PB(R + B'PB)^-1 B'PA + Q = 0``, ``K = (R + B'PB)^-1 B'PA``.
* Kalman's return-difference identity (continuous, N = 0), obtained by adding
  ``P(sI - A) + (-sI - A')P`` to the CARE and multiplying by ``B'Phi(-s)'`` / ``Phi(s)B``:
  ``|1 + K Phi(jw) B|^2 R = R + (Phi B)^* Q (Phi B)``, ``Phi(s) = (sI - A)^-1``.
  Hence ``|1 + L| >= 1`` and every gain crossover has ``|PM| >= 60 deg``.
* Discrete analogue: ``(1 + L)^* (R + B'PB) (1 + L) = R + (Phi B)^* Q (Phi B)`` on ``|z| = 1``,
  ``L = K (zI - A)^-1 B``, so ``|1 + L|^2 >= R/(R + B'PB)``.
* LQI: integrator ``z' = r - Ct x`` (continuous) or ``z+ = z + h (r - Ct x)``; with a stable
  closed loop the steady state has ``Ct x = r`` for *any* constant disturbance.

Tolerances: Riccati residual as a normwise *backward* error, ``||res||_F`` divided by the sum of
the Frobenius norms of the residual's terms, <= 1e-11 (Schur/QZ solvers give O(n eps) times a
modest growth factor; 1e-11 ~ 5e4 eps). [Reviewer note: a first draft normalised by ``||Q||``
alone assuming cond(P) < 1e4; that assumption is false for the 5-state longitudinal model
(``||P|| ~ 1e6`` because altitude is weighted and only weakly controllable at low frequency),
so the normalisation, not the tolerance, was corrected.]
Other tolerances fixed before running: identity 1e-9 relative (dense solves with cond(jwI - A) < 1e6
on the grid); steady-state tracking 1e-10 absolute (one dense solve, cond < 1e6).
"""

import numpy as np
import pytest
from aeroforge.control.lti import LinearModel, crossovers, lqi, lqr
from control_models import lateral, longitudinal
from control_verify_oracle import crossings, zoh

TS = 0.02


def _siso_long():
    return longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator"])


def _siso_long_with_h():
    return longitudinal().subsystem(["V", "alpha", "q", "theta", "h"], ["elevator"])


def _siso_lat():
    return lateral().subsystem(["beta", "p", "r", "phi"], ["aileron"])


def _backward(terms):
    nrm = np.linalg.norm
    return nrm(sum(terms)) / sum(nrm(x) for x in terms)


def _care_res(A, B, Q, R, P):
    return _backward([A.T @ P, P @ A, -P @ B @ np.linalg.solve(R, B.T @ P), Q])


def _dare_res(A, B, Q, R, P):
    G = R + B.T @ P @ B
    return _backward([A.T @ P @ A, -P, -A.T @ P @ B @ np.linalg.solve(G, B.T @ P @ A), Q])


@pytest.mark.parametrize("mk", [_siso_long, _siso_lat])
def test_continuous_siso_lqr_kalman_properties(mk):
    m = mk()
    n = m.A.shape[0]
    Q = np.diag(np.linspace(1.0, 3.0, n))
    R = np.array([[0.5]])
    res = lqr(m, Q, R)
    A, B, K, P = m.A, m.B, res.K, res.P
    assert _care_res(A, B, Q, R, P) <= 1e-11
    np.testing.assert_allclose(K, np.linalg.solve(R, B.T @ P), rtol=1e-10, atol=1e-12)
    assert np.all(np.linalg.eigvalsh(0.5 * (P + P.T)) > 0)
    assert np.all(np.linalg.eigvals(A - B @ K).real < 0)
    Ql = np.linalg.cholesky(Q)
    for w in np.geomspace(1e-3, 1e3, 2000):
        PhiB = np.linalg.solve(1j * w * np.eye(n) - A, B)
        lhs = abs(1 + (K @ PhiB)[0, 0]) ** 2 * R[0, 0]
        rhs = R[0, 0] + np.linalg.norm(Ql.T @ PhiB) ** 2
        assert lhs == pytest.approx(rhs, rel=1e-9)
        assert abs(1 + (K @ PhiB)[0, 0]) >= 1.0 - 1e-12
    # Every gain crossover of L = K Phi B has |PM| >= 60 deg (grid-free oracle).
    C = K
    o = crossings(A, B, C, np.zeros((1, 1)))
    assert o["gc"].size >= 1
    for w in o["gc"]:
        L = (K @ np.linalg.solve(1j * w * np.eye(n) - A, B))[0, 0]
        pm = (np.degrees(np.angle(L)) + 360.0) % 360.0 - 180.0
        assert abs(pm) >= 60.0 - 1e-9
    # and the module's own locator finds the same crossovers
    import control as ct
    cr = crossovers(ct.ss(A, B, C, 0))
    np.testing.assert_allclose(np.sort(cr.omega_gc), o["gc"], rtol=1e-9)


@pytest.mark.parametrize("mk", [_siso_long, _siso_lat])
def test_discrete_siso_lqr_return_difference(mk):
    mc = mk()
    Ad, Bd = zoh(mc.A, mc.B, TS)
    m = LinearModel.from_arrays(Ad, Bd, states=mc.states, inputs=mc.inputs, dt=TS)
    n = Ad.shape[0]
    Q = np.diag(np.linspace(1.0, 3.0, n))
    R = np.array([[0.5]])
    res = lqr(m, Q, R)
    K, P = res.K, res.P
    assert _dare_res(Ad, Bd, Q, R, P) <= 1e-11
    G = R + Bd.T @ P @ Bd
    np.testing.assert_allclose(K, np.linalg.solve(G, Bd.T @ P @ Ad), rtol=1e-9, atol=1e-12)
    assert np.all(np.abs(np.linalg.eigvals(Ad - Bd @ K)) < 1.0)
    for th in np.linspace(1e-4, np.pi, 1500):
        PhiB = np.linalg.solve(np.exp(1j * th) * np.eye(n) - Ad, Bd)
        one_L = 1 + (K @ PhiB)[0, 0]
        lhs = abs(one_L) ** 2 * G[0, 0]
        rhs = R[0, 0] + np.real(PhiB.conj().T @ Q @ PhiB)[0, 0]
        assert lhs == pytest.approx(rhs, rel=1e-9)
        assert abs(one_L) ** 2 >= R[0, 0] / G[0, 0] * (1 - 1e-12)


def _plant4():
    return longitudinal().subsystem(["V", "alpha", "q", "theta"], ["elevator", "throttle"])


@pytest.mark.parametrize("discrete", [False, True])
def test_lqi_augmentation_and_zero_steady_state_error(discrete):
    mc = _plant4()
    if discrete:
        Ad, Bd = zoh(mc.A, mc.B, TS)
        m = LinearModel.from_arrays(Ad, Bd, states=mc.states, inputs=mc.inputs, dt=TS)
    else:
        m = mc
    tracked = ["theta", "V"]
    n, nt = 4, 2
    Ct = m.C[[m.outputs.index(t) for t in tracked]]
    Q = np.diag([1.0, 1.0, 1.0, 1.0, 4.0, 0.5])
    R = np.diag([1.0, 1.0])
    res = lqi(m, Q, R, tracked)
    # augmentation exactly as derived in the module docstring
    Aa_expect = (np.block([[m.A, np.zeros((n, nt))], [-TS * Ct, np.eye(nt)]]) if discrete
                 else np.block([[m.A, np.zeros((n, nt))], [-Ct, np.zeros((nt, nt))]]))
    np.testing.assert_array_equal(res.augmented.A, Aa_expect)
    np.testing.assert_array_equal(res.augmented.B, np.vstack([m.B, np.zeros((nt, 2))]))
    # closed loop with reference r and a constant state disturbance d (independent build)
    Kx, Ki = res.Kx, res.Ki
    Acl = np.block([[m.A - m.B @ Kx, -m.B @ Ki], [-(TS if discrete else 1.0) * Ct,
                                                   np.eye(nt) if discrete else np.zeros((nt, nt))]])
    if discrete:
        assert np.all(np.abs(np.linalg.eigvals(Acl)) < 1.0)
    else:
        assert np.all(np.linalg.eigvals(Acl).real < 0.0)
    rng = np.random.default_rng(3)
    for _ in range(5):
        r = rng.normal(size=nt)
        d = rng.normal(size=n)
        Br = np.concatenate([np.zeros(n), (TS if discrete else 1.0) * r])
        Bdist = np.concatenate([d, np.zeros(nt)])
        M = (np.eye(n + nt) - Acl) if discrete else -Acl
        xss = np.linalg.solve(M, Br + Bdist)
        np.testing.assert_allclose(Ct @ xss[:n], r, atol=1e-10)


def test_lqi_rejects_feedthrough_and_bad_weights():
    m = _plant4()
    md = LinearModel(m.A, m.B, m.C, np.ones_like(m.D), m.states, m.inputs, m.outputs)
    with pytest.raises(ValueError):
        lqi(md, np.eye(5), np.eye(2), ["theta"])
    with pytest.raises(ValueError):  # Q must be (n + nt) square
        lqi(m, np.eye(4), np.eye(2), ["theta"])
    with pytest.raises(ValueError):
        lqi(m, np.eye(5), np.eye(2), ["nonexistent"])


@pytest.mark.xfail(strict=True, reason="limitation (low): with altitude weighted, the CARE is "
                   "ill-conditioned (cond(P) ~ 1e8, closed-loop pole at -1.2e-3); SciPy's Schur "
                   "solver (used via python-control) returns P with backward error 1.7e-7 and "
                   "~1e-7 relative error; no refinement or accuracy diagnostic is provided")
def test_ill_conditioned_care_backward_error():
    m = _siso_long_with_h()
    Q = np.diag(np.linspace(1.0, 3.0, 5))
    R = np.array([[0.5]])
    res = lqr(m, Q, R)
    assert _care_res(m.A, m.B, Q, R, res.P) <= 1e-11
