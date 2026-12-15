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
  8.4e-12 -> 1.0e-16, 1 step, 3.6e-7; before the rounding-level acceptance test of #181 the
  DARE took 3 steps to 6.3e-17) were measured with Accelerate (macOS arm64). The
  Schur solution's error is set by the LAPACK build's rounding on a problem with cond P ~ 1e8
  (OpenBLAS builds: CARE 5.7e-8 or 3.2e-8, DARE 8.4e-11 or 3.7e-11), so the figures are not
  asserted (#131). Asserted instead, on every build: refinement takes 1 to 4 steps and lowers
  the backward error, and the Schur solution's error is its residual mapped back through the
  Frechet derivative ``L`` of the Riccati map at the reference, to first order:
  ``||L^-1 vec(res(P_Schur)) - vec(P_Schur - P*)|| <= 0.1 ||P_Schur - P*||``. The 10 % rests
  on the measured size of what the first-order statement drops for these solutions (the
  quadratic term of the residual, the rounding of the computed residual, and the solve with
  ``L``, cond ~ 5e9 / 4e10): mismatches of 2.6e-7 and 2.7e-5 (CARE, DARE) with Accelerate,
  1.2e-7 and 3.1e-8 with OpenBLAS. It is not an a-priori bound: the a-priori bound on the
  quadratic term, ``||G|| ||E|| / sigma_min(L)`` relative, is of order 1e9 here.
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


def _frechet(A, B, R, P, discrete):
    """Matrix of the Frechet derivative of the CARE/DARE map at ``P`` on ``vec`` (column-major):
    ``Ac' D + D Ac`` or ``Ac' D Ac - D`` with ``Ac = A - B K(P)``."""
    n = A.shape[0]
    if discrete:
        K = np.linalg.solve(R + B.T @ P @ B, B.T @ P @ A)
        ac = A - B @ K
        return np.kron(ac.T, ac.T) - np.eye(n * n)
    ac = A - B @ np.linalg.solve(R, B.T @ P)
    return np.kron(np.eye(n), ac.T) + np.kron(ac.T, np.eye(n))


def _terms(A, B, Q, R, P, discrete):
    if discrete:
        G = R + B.T @ P @ B
        return [A.T @ P @ A, -P, -(A.T @ P @ B) @ np.linalg.solve(G, B.T @ P @ A), Q]
    return [A.T @ P, P @ A, -(P @ B) @ np.linalg.solve(R, B.T @ P), Q]


def _residual(A, B, Q, R, P, discrete):
    """The Riccati residual ``sum_i T_i`` at ``P`` (zero at the solution)."""
    return sum(_terms(A, B, Q, R, P, discrete))


def _residual_and_scale(A, B, Q, R, P, discrete):
    """``||res||_F`` and ``sum_i ||T_i||_F`` (the scaled residual is their ratio)."""
    T = _terms(A, B, Q, R, P, discrete)
    return float(np.linalg.norm(sum(T))), float(sum(np.linalg.norm(t) for t in T))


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
    # refinement: accepted only while the backward error decreases, at most 4 steps
    assert 1 <= res.refinement_steps <= 4
    assert res.backward_error < res.backward_error_initial
    assert res.backward_error == pytest.approx(
        _documented_be(m.A, m.B, Q, R, res.P, discrete), rel=1e-12)
    assert res.backward_error_initial == pytest.approx(
        _documented_be(m.A, m.B, Q, R, P0, discrete), rel=1e-12)
    # first order: the Schur solution's error is L^-1 of its residual (module doc; 10 % rests
    # on the measured second-order size, 3e-8 to 3e-5 relative, not on an a-priori bound)
    err = (P0 - Pref).ravel(order="F")
    back = np.linalg.solve(_frechet(m.A, m.B, R, Pref, discrete),
                           _residual(m.A, m.B, Q, R, P0, discrete).ravel(order="F"))  # fmt: skip
    assert np.linalg.norm(back - err) <= 0.1 * np.linalg.norm(err)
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
    """The reported number is a residual measure, not an accuracy estimate (docs say so): on
    the DARE example a forward error of 1e-6 has a scaled residual about 1e5 times smaller.

    Shown on a perturbation fixed in advance, not on the Schur solution (whose error depends
    on the LAPACK build, #131): ``P = P* + delta ||P*||_F V`` with ``V`` the unit symmetric
    direction of least gain of the Frechet derivative ``L`` (``sigma_min`` on symmetric
    matrices) and ``delta = 1e-6``. To first order its residual is ``sigma_min delta
    ||P*||_F``, so its scaled residual is ``delta / kappa`` with ``kappa = sum_i ||T_i||_F /
    (sigma_min ||P*||_F)``, 2.6e8 here; the computed residual adds at most ``~6 u
    sum_i ||T_i||_F`` (four terms, products of 5 x 5 matrices). The quadratic term is not
    bounded a priori here; measured, the scaled residual is 3.9e-15, equal to ``delta / kappa``
    to three digits with Accelerate and with OpenBLAS. Asserted: ``kappa >= 1e6`` and a scaled
    residual below ``delta / 1e3`` (a factor 2.6e5 of room)."""
    m = _long_h().discretize(TS)
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    _, P0, _ = ct.dlqr(m.A, m.B, Q, R)
    Pref, _ = riccati_reference(m.A, m.B, Q, R, np.asarray(P0), True)
    n = 5
    # orthonormal basis of the symmetric 5 x 5 matrices (Frobenius inner product), as vec
    basis = []
    for i in range(n):
        for j in range(i, n):
            E = np.zeros((n, n))
            E[i, j] = E[j, i] = 1.0
            basis.append((E / np.linalg.norm(E)).ravel(order="F"))
    S = np.array(basis).T  # (25, 15)
    _, sv, vt = np.linalg.svd(_frechet(m.A, m.B, R, Pref, True) @ S, full_matrices=False)
    V = (S @ vt[-1]).reshape((n, n), order="F")
    V = (V + V.T) / 2
    V /= np.linalg.norm(V)
    _, scale = _residual_and_scale(m.A, m.B, Q, R, Pref, True)
    kappa = scale / (sv[-1] * np.linalg.norm(Pref))
    assert kappa >= 1e6
    delta = 1e-6
    P = Pref + delta * np.linalg.norm(Pref) * V
    assert _fwd(P, Pref) == pytest.approx(delta, rel=1e-6)
    assert are_residual(m, Q, R, P) <= delta / 1e3


def test_are_residual_on_linear_model_api():
    m = _long_h()
    Q, R = np.diag(np.linspace(1.0, 3.0, 5)), np.array([[0.5]])
    P = lqr(m, Q, R).P
    assert are_residual(m, Q, R, P) == pytest.approx(_documented_be(m.A, m.B, Q, R, P, False),
                                                      rel=1e-12)
    assert isinstance(m, LinearModel)
