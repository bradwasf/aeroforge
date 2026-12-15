"""Analytic checks for near-marginal continuous Riccati refinement."""

from fractions import Fraction

import numpy as np
import pytest

from aeroforge.control.lti import _care_polish, _exact_care_defect, _refine_are


def test_exact_diagonal_penalties_and_cross_term() -> None:
    # With P = I, A = Q = 0 and B + N = [[1, 2], [1, 0]], the defect
    # is -[1,1][1,1]' / 3 - [2,0][2,0]' / 5. Demand exact equality.
    zero, eye = np.zeros((2, 2)), np.eye(2)
    cross = np.array([[0, 2], [1, -1]])
    result = _exact_care_defect(zero, eye, zero, np.diag([3, 5]), eye, cross)
    third = Fraction(-1, 3)
    assert result.tolist() == [[third - Fraction(4, 5), third], [third, third]]


def test_resolve_slow_mode_below_fast_mode_roundoff() -> None:
    # A=0, B=R=I gives P^2=Q. Choose a dyadic slow root and
    # a small relative perturbation, so its residual is below unit
    # roundoff on the scale set by the fast root. One Newton step
    # for sqrt(q) is (p + q/p)/2. Allow two ulps for the solve.
    zero, eye = np.zeros((2, 2)), np.eye(2)
    root = 2.0**-24
    p = root * (1 + 2.0**-10)
    q = np.diag([root**2, 1.0])
    initial = np.diag([p, 1.0])
    result, steps = _refine_are(zero, eye, q, eye, initial, zero, False, max_steps=1)
    assert steps == 1
    expected = (p + root**2 / p) / 2
    assert abs(result[0, 0] - expected) <= 2 * np.spacing(expected)
    assert abs(result[0, 0] - root) < abs(p - root)
    assert np.array_equal(result[1], [0, 1])
    assert np.array_equal(initial, np.diag([p, 1.0]))


@pytest.mark.parametrize("reason", ["large", "coupled", "unstable", "fast", "zero"])
def test_outside_polish_domain_retains_original(
    reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import aeroforge.control.lti as lti

    # No rational computation outside the guard, including a positive
    # closed-loop eigenvalue. A zero reported residual cannot decrease.
    def unexpected(*_args):
        pytest.fail("unexpected rational computation")

    monkeypatch.setattr(lti, "_exact_care_defect", unexpected)
    eye = np.eye(9 if reason == "large" else 2)
    zero = np.zeros_like(eye)
    r, p = eye.copy(), eye.copy()
    if reason == "coupled":
        r[0, 1] = r[1, 0] = 0.25
    if reason != "fast":
        p[0, 0] = -(2.0**-24) if reason == "unstable" else 2.0**-24
    initial = 0 if reason == "zero" else np.finfo(float).eps
    assert _care_polish(zero, eye, eye, r, p, zero, initial) is p
