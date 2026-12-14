"""Numerics follow-ups from the #70 review (issue #85): F1 and F2.

References are analytic (derived in each test). Tolerances (fixed before running):

* F1, ``frequency._csolve`` with a right-hand side whose row-scaled copy overflows: relative
  error <= 4 ulp (``4 * 2^-52``). The pencil, the right-hand side and the solution are exact
  binary64 values chosen so the scaled 2 x 2 system has condition number about 4; a backward
  stable solve then errs by a few rounding errors. The old code returned NaN (``inf - inf``).
* F1 fix round (review B1), a small right-hand-side entry beside a large one: the systems are
  diagonal with power-of-two entries, so every rounding is exact and the solution must equal
  the analytic one exactly (``G = 2^-100 / (j w + 2^600)``: relative error <= 4 ulp, as above,
  for the one complex division at ``w != 0``). The first version of the F1 fix flushed such
  entries to 0.
* F1, right-hand sides whose scaled copy stays in range: bit-identical (signed zeros
  included) to the pre-F1 formula, on 3000 seeded random scaled systems. Since #121, the
  unscaled draws whose pre-F1 result fails the row-scaled residual test (125 columns of 58
  draws) are compared against the #121 accuracy criterion C1 instead.
* F2, the peak gain of a ``G`` that is identically zero: exactly ``0`` for value and upper
  bound (the identity ``G = 0`` is proven, so no tolerance applies).
"""

from __future__ import annotations

import numpy as np
import pytest
from test_frequency_extreme_range import assert_main_bits_where_accepted, assert_main_or_exact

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
    """When ``Dr R`` stays in range the scaled path gives the old result."""
    t = 0.75 * 2.0**-599
    M = np.array([[t, t], [0.0, 1.0]])
    R = np.array([[3.0 * t], [1.0]])
    rs = np.array([2.0**599, 0.5])
    M1 = M * rs[:, None]
    cs = np.array([1.0, 1.0])  # column maxima of M1 are 0.75 and 0.75 -> scale 1
    old = np.linalg.solve(M1 * cs[None, :], R * rs[:, None]) * cs[:, None]
    assert np.array_equal(fr._csolve(M, R), old.astype(complex))


def test_csolve_small_rhs_entry_beside_large_one_is_not_flushed() -> None:
    """Review B1 repro 1: ``M = diag(1, 2^-600)``, ``R = (2^1000, 2^-1074)``.

    The exact solution ``x = (2^1000, 2^-474)`` is representable, and the pre-F1 code gave
    it. Shifting the whole column so its largest entry lands in ``[1/2, 1)`` sent the scaled
    ``2^-1074 * 2^599`` below ``2^-1074`` (to 0); the shift is now the least that brings the
    largest entry within ``2^+-480``, and entries still below the normal range are solved in a
    second pass.
    """
    M = np.diag([1.0, 2.0**-600])
    R = np.array([[2.0**1000], [2.0**-1074]])
    x = fr._csolve(M, R)
    assert np.array_equal(x, np.array([[2.0**1000], [2.0**-474]], complex))
    xb = fr._csolve(np.stack([M, M]), np.stack([R, 2 * R]))
    assert np.array_equal(xb[1], 2 * x)


def _b1_public_case() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Review B1 repro 2: ``A = diag(-1, -2^600)``, ``B = (2^1000, 2^-100)``, ``C = (0, 1)``.

    ``G(s) = 2^-100 / (s + 2^600)``, about ``1.90e-211`` on the imaginary axis below
    ``w = 2^600``. The large first input entry put the second one ``1220`` binary orders below
    the shifted maximum, so the first F1 version returned ``G = 0``.
    """
    A = np.diag([-1.0, -(2.0**600)])
    B = np.array([[2.0**1000], [2.0**-100]])
    C = np.array([[0.0, 1.0]])
    return A, B, C


@pytest.mark.parametrize("w", [0.0, 1.0, 1e3])
def test_small_gain_beside_large_input_entry_is_not_zero(w: float) -> None:
    A, B, C = _b1_public_case()
    true = 2.0**-100 / (1j * w + 2.0**600)
    g = fr.realisation((A, B, C, 0.0, None))(w)
    assert abs(g - true) <= 4 * ULP * abs(true)
    with fr.estimates_only():
        G, err = fr.evaluate_with_error(A, B, C, np.array([1j * w]))
    assert abs(G[0] - true) <= 4 * ULP * abs(true)
    assert abs(G[0] - true) <= err[0]  # the estimate covers the truth
    G, err = fr.evaluate_with_error(A, B, C, np.array([1j * w]))
    assert abs(G[0] - true) <= err[0]


def _csolve_pre_f1(M: np.ndarray, R: np.ndarray) -> np.ndarray:
    """The pre-#85-F1 ``_csolve`` (origin/main before PR #115), verbatim in its arithmetic."""
    M = np.asarray(M, complex)
    R = np.asarray(R, complex)
    with np.errstate(all="ignore"):
        mag = np.maximum(np.abs(M.real), np.abs(M.imag))
        nz = mag > 0
        e = np.frexp(np.where(nz, mag, 1.0))[1]
    bad = np.any(nz & (np.abs(e) > fr._SOLVE_SAFE_EXP), axis=(1, 2))
    out = np.empty(R.shape, complex)
    ok = ~bad
    if ok.any():
        out[ok] = np.linalg.solve(M[ok], R[ok])

    def pow2_inv(v: np.ndarray) -> np.ndarray:
        ex = np.frexp(np.where(v > 0, v, 1.0))[1]
        return np.ldexp(1.0, -np.clip(ex, -1020, 1020))

    with np.errstate(all="ignore"):
        rs = pow2_inv(mag[bad].max(axis=2))
        M1 = M[bad] * rs[:, :, None]
        cs = pow2_inv(np.maximum(np.abs(M1.real), np.abs(M1.imag)).max(axis=1))
        y = np.linalg.solve(M1 * cs[:, None, :], R[bad] * rs[:, :, None])
        out[bad] = y * cs[:, :, None]
    return out


def _bits(z: np.ndarray) -> np.ndarray:
    return np.stack([z.real.view(np.uint64), z.imag.view(np.uint64)])


def test_csolve_in_range_systems_bit_identical_to_pre_f1() -> None:
    """3000 random 4 x 4 pencils, row and column scaled by up to ``2^+-500`` and ``2^+-200``
    (about 60% take the scaled path), with three right-hand-side columns whose row-scaled
    entries have binary exponents in ``[-470, 470]`` and many signed zeros. F1 must not
    change a single bit of the solution there (review B1: the first version did, through
    the ``x + 1j y`` assembly and the shift).
    """
    rng = np.random.default_rng(85_1)
    N, n, m = 3000, 4, 3
    M0 = rng.standard_normal((N, n, n)) + 1j * rng.standard_normal((N, n, n))
    M0[rng.random((N, n, n)) < 0.3] = 0.0
    M0 += 3.0 * np.eye(n)
    er = rng.integers(-500, 500, (N, n))
    ec = rng.integers(-200, 200, (N, n))
    er[:300] = 0
    ec[:300] = 0  # some unscaled pencils too
    sc = er[:, :, None] + ec[:, None, :]
    M = np.empty_like(M0)
    M.real = np.ldexp(M0.real, sc)
    M.imag = np.ldexp(M0.imag, sc)
    mag = np.maximum(np.abs(M.real), np.abs(M.imag))
    ers = -np.clip(np.frexp(mag.max(axis=2))[1], -1020, 1020)  # row scale exponents
    R0 = rng.standard_normal((N, n, m)) + 1j * rng.standard_normal((N, n, m))
    u = rng.random((N, n, m))
    R0.real[u < 0.15] = 0.0
    R0.real[(u >= 0.15) & (u < 0.3)] = -0.0
    R0.imag[(u > 0.7) & (u <= 0.85)] = 0.0
    R0.imag[u > 0.85] = -0.0
    e_r = ers[:, :, None]
    # target exponents of Dr R, kept so that R itself stays finite (|shift| <= 1000)
    sh = np.clip(rng.integers(-470, 470, (N, n, m)), e_r - 1000, e_r + 1000) - e_r
    R = np.empty_like(R0)
    R.real = np.ldexp(R0.real, sh)
    R.imag = np.ldexp(R0.imag, sh)
    assert np.all(np.isfinite(M)) and np.all(np.isfinite(R))
    scaled = np.any((mag > 0) & (np.abs(np.frexp(mag)[1]) > fr._SOLVE_SAFE_EXP), axis=(1, 2))
    assert scaled.sum() > 1500
    ref = _csolve_pre_f1(M, R)
    # a few ill-conditioned draws have solutions beyond binary64 (9 of 3000 with this seed);
    # they are compared too: since #124 with the correctly rounded exact solution
    assert np.isfinite(ref).all(axis=(1, 2)).sum() >= 2950
    out = fr._csolve(M, R)
    # Issue #121 (restriction pre-registered in tests/test_frequency_extreme_range.py, C5):
    # on main's unscaled path a column is kept only where main's result passes the
    # row-scaled residual test. With row scales up to 2^+-480 some do not (macOS/Accelerate:
    # 125 columns of 58 draws, all unscaled, with row-scale spreads of 130-809 binary orders;
    # OpenBLAS builds reject fewer, e.g. 54 or 49 draws on the Windows runners). Which
    # columns fail depends on the LAPACK build's rounding of a solve that is not backward
    # stable in these units, so the count is not asserted (#131). Asserted instead: the
    # scaled draws and the unscaled-unscaled draws are kept; the kept columns are
    # bit-identical; every left-out column has an exact backward error above the level at
    # which the residual test provably accepts (``_rejection_floor``), and meets the #121
    # accuracy criterion C1 where it applies (tau <= 1/4).
    kept = np.ones((N, m), bool)
    kept[~scaled] = fr._unscaled_accepted(M[~scaled], R[~scaled], ref[~scaled], mag[~scaled])[0]
    assert kept[:300].all() and kept[scaled].all()  # unscaled-unscaled and scaled draws
    # #124: a kept column whose result fails the componentwise test is the exact solution
    assert_main_or_exact(M, R, out, ref, kept)
    rejected, asserted, _ = assert_main_bits_where_accepted(M[~scaled], R[~scaled],
                                                            out[~scaled], ref[~scaled])
    assert rejected == (~kept).sum()
    # the left-out branch is exercised (row-scale spreads of hundreds of binary orders make
    # partial pivoting on the unscaled rows lose the residual test on every build seen)
    assert rejected > 0 and asserted > 0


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


def test_identically_zero_reads_the_clock_inside_a_krylov_step(monkeypatch) -> None:
    """The time budget is read per row of ``A_S v`` too, not only once per Markov parameter.

    The cancellation case has ``S = {0, 1, 2}``: three steps of three rows each. A clock that
    expires on its fourth reading used to be read only three times (once per step), so the
    test finished; now it is read inside the first step and the answer is "undecided".
    """
    reads = []

    def clock() -> None:
        reads.append(1)
        if len(reads) > 3:
            raise fr.ex.ExactBudgetExceeded("test clock")

    monkeypatch.setattr(fr.ex, "_tick", clock)
    assert fr._identically_zero(_cancelling_zero()) is None
    assert len(reads) == 4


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
