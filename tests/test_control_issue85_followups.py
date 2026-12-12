"""Numerics follow-ups from the #70 review (issue #85): F1 and F2.

References are analytic (derived in each test). Tolerances (fixed before running):

* F1, ``frequency._csolve`` with a right-hand side whose row-scaled copy overflows: relative
  error <= 4 ulp (``4 * 2^-52``). The pencil, the right-hand side and the solution are exact
  binary64 values chosen so the scaled 2 x 2 system has condition number about 4; a backward
  stable solve then errs by a few rounding errors. The old code returned NaN (``inf - inf``).
* F2, the peak gain of a ``G`` that is identically zero: exactly ``0`` for value and upper
  bound (the identity ``G = 0`` is proven, so no tolerance applies).
"""

from __future__ import annotations

import numpy as np
import pytest

from aeroforge.control import frequency as fr

ULP = 2.0**-52


# ------------------------------------------------------------------------------------------
# F1: a large right-hand side must not overflow in the row scaling
# ------------------------------------------------------------------------------------------
def _overflow_case() -> tuple[np.ndarray, np.ndarray, float]:
    """``M x = R`` with ``x = (X, X)``, ``X = 1.5 * 2^1023`` (finite, about 1.35e308).

    Row 0 of ``M`` is ``(t, t)`` with ``t = 0.75 * 2^-599`` (binary exponent beyond +-480, so
    the scaled path is taken); its row scale is ``2^599``, and ``R_0 = 2 t X = 2.25 * 2^424``
    is finite. The row-scaled ``R_0 * 2^599 = 1.125 * 2^1024`` overflows, although the
    solution is representable: every value here is an exact power-of-two multiple.
    """
    t = 0.75 * 2.0**-599
    X = 1.5 * 2.0**1023
    M = np.array([[t, t], [0.0, 1.0]])
    R = np.array([[2.0 * t * X], [X]])
    with np.errstate(over="ignore"):
        assert np.all(np.isfinite(R)) and np.isinf(R[0, 0] * 2.0**599)
    return M, R, X


def test_csolve_large_rhs_does_not_overflow() -> None:
    M, R, X = _overflow_case()
    x = fr._csolve(M, R)
    assert np.all(np.isfinite(x))
    assert np.max(np.abs(x[:, 0] - X)) <= 4 * ULP * X


def test_csolve_large_rhs_batched_and_via_evaluate() -> None:
    M, R, X = _overflow_case()
    xb = fr._csolve(np.stack([M, M]), np.stack([R, R]))
    assert np.max(np.abs(xb[..., 0] - X)) <= 4 * ULP * X
    # The same system as a transfer function at p = 0: A = -M, B = R, C = (1/4, 1/4) gives
    # G(0) = C (-A)^-1 B = (X + X) / 4 = X / 2 (large B entries, finite gain).
    g = fr.evaluate(-M, R, np.array([[0.25, 0.25]]), 0.0, np.array([0.0]))
    assert np.isfinite(g[0]) and abs(g[0] - X / 2) <= 4 * ULP * X / 2


def test_csolve_in_range_rhs_still_bit_identical_on_scaled_path() -> None:
    """``k = 0`` when ``Dr R`` stays in range: the scaled path gives the old result."""
    t = 0.75 * 2.0**-599
    M = np.array([[t, t], [0.0, 1.0]])
    R = np.array([[3.0 * t], [1.0]])
    rs = np.array([2.0**599, 0.5])
    M1 = M * rs[:, None]
    cs = np.array([1.0, 1.0])  # column maxima of M1 are 0.75 and 0.75 -> scale 1
    old = np.linalg.solve(M1 * cs[None, :], R * rs[:, None]) * cs[:, None]
    assert np.array_equal(fr._csolve(M, R), old.astype(complex))


# ------------------------------------------------------------------------------------------
# F2: a G that is zero only through uncontrollable / unobservable modes has peak 0
# ------------------------------------------------------------------------------------------
N_FLOAT = 24  # above EXACT_MAX_STATES = 20: the floating-point peak search runs


def _decoupled_zero() -> fr.Realisation:
    """Two decoupled stable blocks; B drives only block 1, C reads only block 2.

    Block 1 (states 0-11) is controllable but unobservable, block 2 (12-23) observable but
    uncontrollable, so every Markov parameter ``C A^k B`` is 0 and ``G = 0`` identically,
    although ``B`` and ``C`` are both nonzero.
    """
    n, h = N_FLOAT, N_FLOAT // 2
    A = np.zeros((n, n))
    for i in range(n):
        A[i, i] = -1.0 - 0.1 * i
        if i + 1 < n and i + 1 != h:
            A[i + 1, i] = 0.5  # chain inside each block only
    B = np.zeros((n, 1))
    B[:h, 0] = 1.0
    C = np.zeros((1, n))
    C[0, h:] = 1.0
    return fr.Realisation(A, B, C, 0.0, None)


def _cancelling_zero() -> fr.Realisation:
    """Structurally connected, but ``G = 0`` by exact cancellation.

    State 0 (``x0' = -x0 + u``) drives states 1 and 2 identically (``x1' = -2 x1 + x0``,
    ``x2' = -2 x2 + x0``) and ``y = x1 - x2``, so ``x1 = x2`` and ``G = 0`` identically;
    states 3.. are a decoupled stable chain that pads the order above 20.
    """
    n = N_FLOAT
    A = np.diag(-1.0 - 0.1 * np.arange(n))
    A[1, 1] = A[2, 2] = -2.0
    A[1, 0] = A[2, 0] = 1.0
    B = np.zeros((n, 1))
    B[0, 0] = 1.0
    C = np.zeros((1, n))
    C[0, 1], C[0, 2] = 1.0, -1.0
    return fr.Realisation(A, B, C, 0.0, None)


@pytest.mark.parametrize("make", [_decoupled_zero, _cancelling_zero])
def test_peak_of_identically_zero_g_is_zero(make) -> None:
    r = make()
    assert r.n > fr.EXACT_MAX_STATES
    pk = fr.hinf_norm(r)  # raised ValueError ("|G| evaluated to 0 at every sample") before
    assert (pk.value, pk.upper, pk.exact) == (0.0, 0.0, False)
    assert fr._identically_zero(r) is True


def test_identically_zero_detects_nonzero_markov_parameter() -> None:
    """Breaking the cancellation (``y = x1 - x2 + x0``) makes ``C B != 0``: not zero."""
    r = _cancelling_zero()
    C = r.C.copy()
    C[0, 0] = 1.0
    assert fr._identically_zero(fr.Realisation(r.A, r.B, C, 0.0, None)) is False
    # a later Markov parameter: perturb only the second drive, C A B = 1 - 1.5 != 0
    A = r.A.copy()
    A[2, 0] = 1.5
    assert fr._identically_zero(fr.Realisation(A, r.B, r.C, 0.0, None)) is False
    assert fr._identically_zero(fr.Realisation(r.A, r.B, r.C, 1e-3, None)) is False
