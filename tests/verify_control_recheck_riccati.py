"""Re-check of D10: Newton (Kleinman / Hewer) refinement and the Riccati backward error.

Reference: ``control_recheck_oracle.riccati_reference``, Newton steps solved **exactly** in
rational arithmetic (Lyapunov/Stein equations by exact Gaussian elimination). Iterates are
rounded to 240 significant bits. The exact Riccati residual of the reference is checked in
each test, measured at about 1e-65 against ``||P|| ~ 1e7``.

Expectations and tolerances (fixed before running)
--------------------------------------------------
* The reference is a solution: exact residual ``<= 1e-40 ||P||``.
* Refined forward error ``||P - P*||/||P*|| <= 1e-9``. ``cond(P) ~ 1e8`` and the operator
  conditioning give a binary64 floor of about ``eps * 1e7``.
* The documented claim "the correction ``||P - P_Schur||`` is the forward error of the
  unrefined solution to first order" holds within 10 %.
* The figures in docs/modules/control.md (CARE 1.69e-7 -> 9.1e-13, 1 step, 1.05e-7; DARE
  8.4e-12 -> 6.3e-17, 3 steps, 3.6e-7) agree with measurement to the 2 or 3 digits printed.
* ``are_residual`` equals the documented formula, recomputed independently here, to 1e-12
  relative.
* Each refinement stops with a backward error no larger than the initial one, and the gain
  ``K`` agrees with the reference gain to 1e-9.
"""

from __future__ import annotations

import control as ct
import numpy as np
import pytest
from control_models import lateral, longitudinal
from control_recheck_oracle import riccati_reference, riccati_residual_exact

from aeroforge.control.lti import LinearModel, are_residual, lqi, lqr

TS = 0.02


def _long_h():
    return longitudinal().subsystem(["V", "alpha", "q", "theta", "h"], ["elevator"])


def _fwd(P, Pref):
    return float(np.linalg.norm(P - Pref) / np.linalg.norm(Pref))


def _documented_be(A, B, Q, R, P, discrete):
    # docs/modules/control.md: ||sum T_i||_F / sum ||T_i||_F with the listed terms
    n = np.linalg.norm
    if discrete:
        G = R + B.T @ P @ B
        T = [A.T @ P @ A, -P, -(A.T @ P @ B) @ np.linalg.solve(G, B.T @ P @ A), Q]
    else:
        T = [A.T @ P, P @ A, -(P @ B) @ np.linalg.solve(R, B.T @ P), Q]
    return n(sum(T)) / sum(n(t) for t in T)


@pytest.mark.parametrize("discrete", [False, True])
def test_altitude_weighted_are_against_exact_newton(discrete):
    m = _long_h().discretize(TS) if discrete else _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    _, P0, _ = (ct.dlqr if discrete else ct.lqr)(m.A, m.B, Q, R)
    P0 = np.asarray(P0)
    Pref, Pex = riccati_reference(m.A, m.B, Q, R, P0, discrete)
    assert riccati_residual_exact(m.A, m.B, Q, R, Pex, discrete) <= 1e-40 * np.linalg.norm(Pref)
    res = lqr(m, Q, R)
    fe_schur, fe_ref = _fwd(P0, Pref), _fwd(res.P, Pref)
    corr = float(np.linalg.norm(res.P - P0) / np.linalg.norm(res.P))
    assert fe_ref <= 1e-9
    assert corr == pytest.approx(fe_schur, rel=0.1)
    doc = {False: (1.69e-7, 9.1e-13, 1, 1.05e-7), True: (8.4e-12, 6.3e-17, 3, 3.6e-7)}[discrete]
    assert res.backward_error_initial == pytest.approx(doc[0], rel=0.01)
    assert res.backward_error == pytest.approx(doc[1], rel=0.01)
    assert res.refinement_steps == doc[2]
    assert corr == pytest.approx(doc[3], rel=0.01)
    assert res.backward_error == pytest.approx(
        _documented_be(m.A, m.B, Q, R, res.P, discrete), rel=1e-12)
    G = R + m.B.T @ Pref @ m.B if discrete else R
    Kref = np.linalg.solve(G, m.B.T @ Pref @ (m.A if discrete else np.eye(5)))
    np.testing.assert_allclose(res.K, Kref, rtol=1e-9)


@pytest.mark.parametrize("case", ["lqi_lateral", "tiny_q", "discrete_lqi"])
def test_further_cases_against_exact_newton(case):
    discrete = case == "discrete_lqi"
    if case in ("lqi_lateral", "discrete_lqi"):
        lat = lateral().subsystem(["beta", "p", "r", "phi"], ["aileron"])
        if discrete:
            lat = lat.discretize(TS)
        aug = lqi(lat, np.eye(5), np.array([[1.0]]), ["phi"]).augmented
        m, Q, R = aug, np.eye(5), np.array([[1.0]])
    else:  # tiny_q: Q = 1e-8 I, R = 1e4 (badly scaled weights)
        m, Q, R = _long_h(), 1e-8 * np.eye(5), np.array([[1e4]])
    res = lqr(m, Q, R)
    _, P0, _ = (ct.dlqr if discrete else ct.lqr)(m.A, m.B, Q, R)
    Pref, Pex = riccati_reference(m.A, m.B, Q, R, np.asarray(P0), discrete)
    assert riccati_residual_exact(m.A, m.B, Q, R, Pex, discrete) <= 1e-40 * np.linalg.norm(Pref)
    assert _fwd(res.P, Pref) <= 1e-9
    assert res.backward_error <= res.backward_error_initial


def test_cross_term_matches_transformed_problem():
    # With N, the CARE is the N = 0 CARE of (A - B R^-1 N', Q - N R^-1 N') (completing the
    # square); solve that exactly and compare.
    m = _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    N = 0.01 * np.ones((5, 1))
    res = lqr(m, Q, R, N)
    At = m.A - m.B @ np.linalg.solve(R, N.T)
    Qt = Q - N @ np.linalg.solve(R, N.T)
    Pref, _ = riccati_reference(At, m.B, Qt, R, res.P, False)
    # At and Qt carry one rounding each (relative ~1e-16 of entries); with cond ~1e8 the
    # comparison floor is ~1e-8, so 1e-7 here.
    assert _fwd(res.P, Pref) <= 1e-7


def test_backward_error_is_a_scaled_residual_not_forward_error():
    # The DARE Schur solution has backward error 8.4e-12 but forward error 3.6e-7: the
    # reported number is a residual measure, not an accuracy estimate (docs say so).
    m = _long_h().discretize(TS)
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    res = lqr(m, Q, R)
    assert res.backward_error_initial < 1e-10
    _, P0, _ = ct.dlqr(m.A, m.B, Q, R)
    Pref, _ = riccati_reference(m.A, m.B, Q, R, np.asarray(P0), True)
    assert _fwd(np.asarray(P0), Pref) > 1e-7


def test_are_residual_on_linear_model_api():
    m = _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    P = lqr(m, Q, R).P
    assert are_residual(m, Q, R, P) == pytest.approx(_documented_be(m.A, m.B, Q, R, P, False),
                                                      rel=1e-12)
    assert isinstance(m, LinearModel)
