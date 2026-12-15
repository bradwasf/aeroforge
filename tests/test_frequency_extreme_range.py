"""Issue #121: ``frequency._csolve`` on extreme-range systems, NaN propagation, wasted solves.

Every criterion below was fixed and committed before the fix was written or measured.

Notation. ``u = 2^-53``. For a complex ``v``, ``|v|_box = max(|Re v|, |Im v|)``. For a matrix
``M``, ``mag_ij = |M_ij|_box`` and ``e_ij`` is the binary exponent of ``mag_ij``
(``2^(e-1) <= mag < 2^e``). The power-of-two equilibration used to state accuracy is

* row exponents ``er_i = max_j e_ij`` (over nonzero entries), ``Dr = diag(2^-er)``;
* column exponents ``ec_j = max_i (e_ij - er_i)``, ``Dc = diag(2^-ec)``;
* ``M2 = Dr M Dc`` (every row and column maximum of ``|M2|_box`` in ``[1/2, 1)``), formed
  exactly in rational arithmetic, and ``z = Dc^-1 x``.

``kappa = ||M2||_inf ||M2^-1||_inf`` (modulus row sums; ``M2^-1`` exact, then rounded).

C1, accuracy on extreme-range systems (the issue's item 1). For the computed ``xh`` and the
exact rational solution ``x`` of the binary64 data,

    err = max_i max(0, |xh_i - x_i|_box - 4 * 2^-1074) * 2^ec_i  /  max_i |x_i|_box * 2^ec_i

must satisfy ``err <= tau = 128 n u kappa`` and ``xh`` must be finite, for every system with
``tau <= 1/4`` (worse conditioned ones are counted, not asserted). Why this measure: column
scaling is a change of units of the unknowns, so the error is measured in the units in which
the columns of ``M`` are of size one, and ``kappa`` is the condition number in those units
(row scaling does not change the solution). Plain normwise errors against ``kappa(M)`` cannot
see the defect: on ``bad_12_558`` (below) ``kappa(M)`` is about ``2^514``, so a returned 0
"satisfies" ``err <= c n u kappa(M)``, while ``kappa`` above is about 4. The ``4 * 2^-1074``
allowance is the unavoidable rounding of a subnormal result component (at most one half-unit
of ``2^-1074`` per pass of the solver, at most three passes, plus slack). Why 128: a result
accepted from the unscaled LU passes a row-scaled residual test with threshold ``32 n u``
(``eta <= 32 n u``); the computed residual errs by at most about ``(n + 3) u``, so the true
``eta <= 36 n u`` and the forward error is at most ``2 kappa eta / (1 - kappa eta) <=
72 n u kappa / (1 - 9/128)`` in the modulus norm, times ``sqrt 2`` in ``|.|_box``: below
``110 n u kappa``. Results from the equilibrated LU (backward error typically ``<= 3 n u``,
measured on ordinary systems while choosing the threshold) are well inside. Corpus: 2400
seeded systems, ``n`` in {2, 3, 4}, real and complex (half each), one right-hand side;
matrix entry exponents uniform in ``[-1000, 1000]`` (family A) or ``[-480, 480]`` (family B:
main's unscaled path), right-hand-side exponents uniform in ``[-1000, 1000]``, 20% zero matrix
entries, 25% zero right-hand-side entries; exactly singular draws and draws whose exact
solution is not finite in binary64 are redrawn. At least 1200 systems must be asserted (the
corpus must have power).

C2, regression ``bad_12_558`` (issue #121): entry exponents ``[[57, -343], [-60, -457]]``,
``R = (1.03e-296, 0)``; main returns ``x_2 = 0`` against an exact ``x_2`` of about ``-4.5e-194``.
C1 must hold, and ``x_2`` must be nonzero with relative error ``<= 2^-40``; the same through
``evaluate`` (``A = -M``, ``B = R``, ``C = (0, 1)``, ``G(0) = x_2``).

C3, NaN (item 3): ``_csolve(diag(1, 2^-600), (2^1000, nan))`` has a NaN in ``x_2`` (main:
``(2^1000, 0)``); a NaN imaginary part likewise; a clean system in the same batch is unchanged.

C4, wasted solves (item 4): ``M = diag(2^600, 1)`` with right-hand sides ``(2^1000,
2^-1074)`` (two passes), ``(2^1000, 2^1000)`` (one pass) and ``(2^600, 1)`` (in range, no pass):
the batched call factors exactly 4 matrices (main: 7), and each result is bit-identical to
the same system solved alone and to main.

C5, bit identity with main (752b1ca, verbatim copy below):
(a) ordinary systems: real and complex Gaussian matrices (20% zeros), rows and columns scaled
by ``2^k``, ``|k| <= 2``, sizes 1-8, 12, 20, 30, one to three right-hand sides with entries
scaled by ``2^k``, ``|k| <= 60``, signed zeros; and pencils ``j w I - A`` (``w`` from 1e-3 to 1e3)
of random ``A``: every bit (signed zeros included) equal to main where main's column passes the
residual test, and, for a column that does not, its exact backward error above the level at
which the test provably accepts (:func:`_rejection_floor`) and C1 asserted on it (restriction
added for #131: whether such a column of an ordinary system passes depends on the LAPACK
build's rounding; OpenBLAS rejects one column of the ``n = 2`` draws, at 0.68 of the threshold
in exact arithmetic, Accelerate none);
(b) scaled-path matrices whose ``Dr R`` columns leave the range (main's passes), no NaN, rows
scaled by up to ``2^+-500``: every bit equal to main.
The existing ``test_csolve_in_range_systems_bit_identical_to_pre_f1`` (PR #115) also covers
pencils on main's unscaled path with row scales up to ``2^+-480``. The fix keeps main's bits on
that path exactly where main's result passes the residual test; if some of those 3000 draws
fail it, that test is restricted to the draws that pass, and the number left out is recorded,
with C1 asserted on them instead.
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest

from aeroforge.control import frequency as fr

U = 2.0**-53
TINY_ALLOWANCE = Fraction(4) * Fraction(2) ** -1074
C1_FACTOR = 128


# ------------------------------------------------------------------------------------------
# main's _csolve (752b1ca, PR #115), verbatim in its arithmetic: the bit-identity reference
# ------------------------------------------------------------------------------------------
def _csolve_main(M: np.ndarray, R: np.ndarray) -> np.ndarray:
    M = np.asarray(M, complex)
    single = M.ndim == 2
    if single:
        M = M[None]
        R = np.asarray(R, complex)[None]
    R = np.broadcast_to(np.asarray(R, complex), (M.shape[0], *np.shape(R)[1:]))
    safe = 480
    with np.errstate(all="ignore"):
        mag = np.maximum(np.abs(M.real), np.abs(M.imag))
        nz = mag > 0
        e = np.frexp(np.where(nz, mag, 1.0))[1]
    bad = np.any(nz & (np.abs(e) > safe), axis=(1, 2))
    if not bad.any():
        out = np.linalg.solve(M, R)
    else:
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
            M2 = M1 * cs[:, None, :]
            Rb = R[bad]
            base = np.linalg.solve(M2, Rb * rs[:, :, None]) * cs[:, :, None]
            ers = np.frexp(rs)[1] - 1
            ecs = np.frexp(cs)[1] - 1
            rmag = np.maximum(np.abs(Rb.real), np.abs(Rb.imag))
            rnz = rmag > 0
            er = np.frexp(np.where(rnz, rmag, 1.0))[1] + ers[:, :, None]
            low = -1021
            out_of_range = rnz & ((er > safe) | (er < low))
            all_small = np.all(~rnz | (er < -safe), axis=1) & np.any(rnz, axis=1)
            needy = np.any(out_of_range, axis=1) | all_small
            if needy.any():
                bi, ci = np.nonzero(needy)
                Rn = Rb[bi, :, ci]
                ern = er[bi, :, ci]
                left = rnz[bi, :, ci]
                sh_r = ers[bi]
                Mn = M2[bi]
                ox_c = ecs[bi]
                xr = np.zeros(Rn.shape)
                xi = np.zeros(Rn.shape)
                while left.any():
                    kmax = np.where(left, ern, -(1 << 30)).max(axis=1)
                    k = np.where(kmax > safe, kmax - safe,
                                 np.where(kmax < -safe, kmax + safe, 0))
                    k = np.where(left.any(axis=1), k, 0)
                    take = left & (ern - k[:, None] >= low)
                    sh = sh_r - k[:, None]
                    rhs = np.zeros(Rn.shape, complex)
                    rhs.real = np.where(take, np.ldexp(Rn.real, sh), 0.0)
                    rhs.imag = np.where(take, np.ldexp(Rn.imag, sh), 0.0)
                    y = np.linalg.solve(Mn, rhs[:, :, None])[:, :, 0]
                    ox = ox_c + k[:, None]
                    xr += np.ldexp(y.real, ox)
                    xi += np.ldexp(y.imag, ox)
                    left &= ~take
                xn = np.empty(Rn.shape, complex)
                xn.real = xr
                xn.imag = xi
                base[bi, :, ci] = xn
            out[bad] = base
    return out[0] if single else out


def _bits(z: np.ndarray) -> np.ndarray:
    z = np.asarray(z, complex)
    return np.stack([z.real.view(np.uint64), z.imag.view(np.uint64)])


# ------------------------------------------------------------------------------------------
# exact rational reference
# ------------------------------------------------------------------------------------------
Cx = tuple[Fraction, Fraction]


def _fr(v: complex) -> Cx:
    return Fraction(float(v.real)), Fraction(float(v.imag))


def _exact_solve(M: list[list[Cx]], R: list[list[Cx]]) -> list[list[Cx]]:
    """Solve ``M X = R`` exactly (complex rationals as pairs; Gauss-Jordan, any nonzero
    pivot). Raises ``ZeroDivisionError`` if ``M`` is singular."""
    n, m = len(M), len(R[0])
    A = [list(M[i]) + list(R[i]) for i in range(n)]
    for k in range(n):
        piv = next((i for i in range(k, n) if A[i][k] != (0, 0)), None)
        if piv is None:
            raise ZeroDivisionError("singular")
        A[k], A[piv] = A[piv], A[k]
        ar, ai = A[k][k]
        d = ar * ar + ai * ai
        ir, ii = ar / d, -ai / d
        A[k] = [(cr * ir - ci * ii, cr * ii + ci * ir) for cr, ci in A[k]]
        for i in range(n):
            if i == k or A[i][k] == (0, 0):
                continue
            fr_, fi = A[i][k]
            A[i] = [(a[0] - (fr_ * b[0] - fi * b[1]), a[1] - (fr_ * b[1] + fi * b[0]))
                    for a, b in zip(A[i], A[k], strict=True)]
    return [row[n:n + m] for row in A]


def _box(v: Cx) -> Fraction:
    return max(abs(v[0]), abs(v[1]))


def _modulus(v: Cx) -> float:
    try:
        return math.hypot(float(v[0]), float(v[1]))
    except OverflowError:
        return math.inf


def _exponent(q: Fraction) -> int:
    """Binary exponent ``e`` with ``2^(e-1) <= q < 2^e`` (``q > 0``)."""
    e = q.numerator.bit_length() - q.denominator.bit_length()
    while Fraction(2) ** e <= q:
        e += 1
    while Fraction(2) ** (e - 1) > q:
        e -= 1
    return e


def _equilibration(M: np.ndarray) -> tuple[list[int], list[int]]:
    n = M.shape[0]
    mag = [[_box(_fr(M[i, j])) for j in range(n)] for i in range(n)]
    ex = [[_exponent(mag[i][j]) if mag[i][j] else None for j in range(n)] for i in range(n)]
    er = [max(e for e in ex[i] if e is not None) for i in range(n)]
    ec = [max(ex[i][j] - er[i] for i in range(n) if ex[i][j] is not None) for j in range(n)]
    return er, ec


def _c1_error(M: np.ndarray, R: np.ndarray, xh: np.ndarray, x: list[Cx] | None = None
              ) -> tuple[float, float, list[Cx]]:
    """``(err, tau, x)`` of criterion C1 for one system (``R`` and ``xh`` of shape (n, 1));
    ``x`` is the exact solution, computed if not given."""
    n = M.shape[0]
    Mq = [[_fr(M[i, j]) for j in range(n)] for i in range(n)]
    if x is None:
        x = [r[0] for r in _exact_solve(Mq, [[_fr(R[i, 0])] for i in range(n)])]
    er, ec = _equilibration(M)
    two = Fraction(2)
    M2 = [[(Mq[i][j][0] * two ** (-er[i] - ec[j]), Mq[i][j][1] * two ** (-er[i] - ec[j]))
           for j in range(n)] for i in range(n)]
    eye = [[(Fraction(int(i == j)), Fraction(0)) for j in range(n)] for i in range(n)]
    inv = _exact_solve(M2, eye)
    norm2 = max(sum(_modulus(v) for v in row) for row in M2)
    norm_inv = max(sum(_modulus(v) for v in row) for row in inv)
    kappa = norm2 * norm_inv
    tau = C1_FACTOR * n * U * kappa
    zmax = max(_box(x[i]) * two ** ec[i] for i in range(n))
    if not np.all(np.isfinite(xh)):
        return math.inf, tau, x
    num = Fraction(0)
    for i in range(n):
        xi = _fr(xh[i, 0])
        d = max(Fraction(0), _box((xi[0] - x[i][0], xi[1] - x[i][1])) - TINY_ALLOWANCE)
        num = max(num, d * two ** ec[i])
    if zmax == 0:
        return (0.0 if num == 0 else math.inf), tau, x
    try:
        err = float(num / zmax)
    except OverflowError:
        err = math.inf
    return err, tau, x


# ------------------------------------------------------------------------------------------
# C1: the extreme-range corpus
# ------------------------------------------------------------------------------------------
N_CHUNKS, PER_CHUNK = 8, 300
MAX_FINITE = Fraction(float(np.finfo(float).max))


def _rand_part(rng: np.random.Generator, shape: tuple[int, ...], lo: int, hi: int,
               pzero: float) -> np.ndarray:
    mant = rng.uniform(0.5, 1.0, shape) * rng.choice([-1.0, 1.0], shape)
    v = np.ldexp(mant, rng.integers(lo, hi + 1, shape))
    v[rng.random(shape) < pzero] = 0.0
    return v


def _draw(rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, list[Cx]]:
    while True:
        n = int(rng.integers(2, 5))
        lo, hi = (-1000, 1000) if rng.random() < 0.5 else (-480, 480)
        cplx = rng.random() < 0.5
        M = _rand_part(rng, (n, n), lo, hi, 0.2).astype(complex)
        R = _rand_part(rng, (n, 1), -1000, 1000, 0.25).astype(complex)
        if cplx:
            M.imag = _rand_part(rng, (n, n), lo, hi, 0.2)
            R.imag = _rand_part(rng, (n, 1), -1000, 1000, 0.25)
        if not np.any(R):
            continue
        Mq = [[_fr(M[i, j]) for j in range(n)] for i in range(n)]
        try:
            x = [r[0] for r in _exact_solve(Mq, [[_fr(R[i, 0])] for i in range(n)])]
        except ZeroDivisionError:
            continue
        if all(_box(v) <= MAX_FINITE for v in x):
            return M, R, x


@pytest.mark.parametrize("chunk", range(N_CHUNKS))
def test_c1_extreme_range_accuracy(chunk: int) -> None:
    rng = np.random.default_rng(121_000 + chunk)
    asserted, failures = 0, []
    for k in range(PER_CHUNK):
        M, R, x = _draw(rng)
        with np.errstate(all="ignore"):
            try:
                xh = fr._csolve(M, R)
            except np.linalg.LinAlgError:
                xh = np.full(R.shape, np.nan, complex)
        err, tau, _ = _c1_error(M, R, xh, x)
        if tau <= 0.25:
            asserted += 1
            if not err <= tau:
                failures.append((k, err, tau))
    # C1 needs at least 1200 of 2400 asserted: 150 per chunk on average; checked per chunk
    # with the same proportion so that every chunk has power
    assert asserted >= PER_CHUNK // 2, asserted
    assert not failures, failures[:10]


# ------------------------------------------------------------------------------------------
# C2: bad_12_558
# ------------------------------------------------------------------------------------------
def _bad_12_558() -> tuple[np.ndarray, np.ndarray]:
    M = np.array([[np.ldexp(0.75, 57), np.ldexp(-0.6, -343)],
                  [np.ldexp(0.9, -60), np.ldexp(0.55, -457)]])
    assert [[int(np.frexp(abs(v))[1]) for v in row] for row in M] == [[57, -343], [-60, -457]]
    R = np.array([[1.03e-296], [0.0]])
    return M, R


def test_c2_bad_12_558_no_false_zero() -> None:
    M, R = _bad_12_558()
    xh = fr._csolve(M, R)
    err, tau, x = _c1_error(M, R, xh)
    assert tau <= 0.25 and err <= tau, (err, tau)
    x2 = x[1][0]
    assert 1e-195 < abs(float(x2)) < 1e-193  # about -4.5e-194
    assert xh[1, 0] != 0
    assert abs(Fraction(float(xh[1, 0].real)) - x2) <= Fraction(2) ** -40 * abs(x2)
    g = fr.evaluate(-M, R, np.array([[0.0, 1.0]]), 0.0, np.array([0.0]))
    assert g[0] != 0
    assert abs(Fraction(float(g[0].real)) - x2) <= Fraction(2) ** -40 * abs(x2)


# ------------------------------------------------------------------------------------------
# C3: NaN propagation
# ------------------------------------------------------------------------------------------
def test_c3_nan_in_rhs_propagates() -> None:
    M = np.diag([1.0, 2.0**-600])
    with np.errstate(all="ignore"):
        x = fr._csolve(M, np.array([[2.0**1000], [np.nan]]))
        assert np.isnan(x[1, 0].real) or np.isnan(x[1, 0].imag)
        Ri = np.array([[2.0**1000], [complex(0.0, np.nan)]])
        x = fr._csolve(M, Ri)
        assert np.isnan(x[1, 0].real) or np.isnan(x[1, 0].imag)
        clean = np.array([[2.0**1000], [2.0**-1074]])
        xb = fr._csolve(np.stack([M, M]), np.stack([Ri, clean]))
    assert np.isnan(xb[0, 1, 0].real) or np.isnan(xb[0, 1, 0].imag)
    assert np.array_equal(_bits(xb[1]), _bits(fr._csolve(M, clean)))
    assert np.array_equal(fr._csolve(M, clean), np.array([[2.0**1000], [2.0**-474]], complex))


# ------------------------------------------------------------------------------------------
# C4: no wasted solves
# ------------------------------------------------------------------------------------------
def test_c4_only_unfinished_pairs_are_solved(monkeypatch) -> None:
    M = np.diag([2.0**600, 1.0])
    Rs = [np.array([[2.0**1000], [2.0**-1074]]), np.array([[2.0**1000], [2.0**1000]]),
          np.array([[2.0**600], [1.0]])]
    exact = [(2.0**400, 2.0**-1074), (2.0**400, 2.0**1000), (1.0, 1.0)]
    Mb, Rb = np.stack([M] * 3), np.stack(Rs)
    singles = [fr._csolve(M, R) for R in Rs]
    ref = _csolve_main(Mb, Rb)
    real_solve = np.linalg.solve
    count = [0]

    def spy(a, b):
        count[0] += 1 if np.ndim(a) == 2 else int(np.shape(a)[0])
        return real_solve(a, b)

    monkeypatch.setattr(np.linalg, "solve", spy)
    out = fr._csolve(Mb, Rb)
    monkeypatch.undo()
    assert count[0] == 4, count[0]
    for k in range(3):
        assert np.array_equal(out[k], np.array(exact[k], complex)[:, None])
        assert np.array_equal(_bits(out[k]), _bits(singles[k]))
        assert np.array_equal(_bits(out[k]), _bits(ref[k]))


# ------------------------------------------------------------------------------------------
# C5: bit identity with main where main is kept
# ------------------------------------------------------------------------------------------
def _sprinkle_signed_zeros(rng: np.random.Generator, R: np.ndarray) -> None:
    u = rng.random(R.shape)
    R.real[u < 0.1] = 0.0
    R.real[(u >= 0.1) & (u < 0.2)] = -0.0
    R.imag[(u > 0.8) & (u <= 0.9)] = 0.0
    R.imag[u > 0.9] = -0.0


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6, 8, 12, 20, 30])
def test_c5a_ordinary_systems_bit_identical_to_main(n: int) -> None:
    rng = np.random.default_rng(121_500 + n)
    K = 4000 if n <= 8 else 400
    for cplx in (False, True):
        M = rng.standard_normal((K, n, n))
        if cplx:
            M = M + 1j * rng.standard_normal((K, n, n))
        M = np.asarray(M, complex)
        M[rng.random((K, n, n)) < 0.2] = 0.0
        M += 0.5 * np.eye(n)
        sc = rng.integers(-2, 3, (K, n))[:, :, None] + rng.integers(-2, 3, (K, n))[:, None, :]
        M = M * np.ldexp(1.0, sc)
        m = int(rng.integers(1, 4))
        R = rng.standard_normal((K, n, m)) + (1j * rng.standard_normal((K, n, m)) if cplx else 0)
        R = np.asarray(R, complex) * np.ldexp(1.0, rng.integers(-60, 61, (K, n, m)))
        _sprinkle_signed_zeros(rng, R)
        try:
            ref = _csolve_main(M, R)
        except np.linalg.LinAlgError:  # pragma: no cover - seeded draws are nonsingular
            pytest.fail("singular draw")
        assert_main_bits_where_accepted(M, R, fr._csolve(M, R), ref)
    # pencils j w I - A of random A, as evaluate() forms them
    A = rng.standard_normal((n, n)) * np.ldexp(1.0, rng.integers(-3, 4, (n, n)))
    B = rng.standard_normal((n, 1))
    w = np.geomspace(1e-3, 1e3, 2001)
    P = 1j * w[:, None, None] * np.eye(n) - A
    Rp = np.broadcast_to(B.astype(complex), (w.size, n, 1))
    # pencils of this kind pass the componentwise test with main's solve (worst omega about
    # 2.5 n u measured, against 32 n u): none is recomputed
    assert assert_main_bits_where_accepted(P, Rp, fr._csolve(P, Rp), _csolve_main(P, Rp))[2] == 0


def _exact_backward_error(M: np.ndarray, r: np.ndarray, x: np.ndarray) -> float:
    """``eta = ||r2 - M2 z||_inf / (||M2||_inf ||z||_inf + ||r2||_inf)`` of one column, in the
    units of :func:`fr._unscaled_accepted` (``M2 = Dr M Dc`` from the power-of-two
    equilibration, ``z = Dc^-1 x``, ``r2 = Dr r``; complex moduli), with the residual formed in
    exact rational arithmetic from the binary64 data. The moduli are rounded once each
    (relative ``2^-53``), far below what :func:`_rejection_floor` leaves."""
    n = M.shape[0]
    er, ec = _equilibration(M)
    two = Fraction(2)
    Mq = [[_fr(M[i, j]) for j in range(n)] for i in range(n)]
    M2 = [[(Mq[i][j][0] * two ** (-er[i] - ec[j]), Mq[i][j][1] * two ** (-er[i] - ec[j]))
           for j in range(n)] for i in range(n)]
    z = [(_fr(x[j])[0] * two ** ec[j], _fr(x[j])[1] * two ** ec[j]) for j in range(n)]
    r2 = [(_fr(r[i])[0] * two ** -er[i], _fr(r[i])[1] * two ** -er[i]) for i in range(n)]
    res = []
    for i in range(n):
        re, im = r2[i]
        for j in range(n):
            (a, b), (c, d) = M2[i][j], z[j]
            re, im = re - (a * c - b * d), im - (a * d + b * c)
        res.append(_modulus((re, im)))
    den = (max(sum(_modulus(v) for v in row) for row in M2) * max(_modulus(v) for v in z)
           + max(_modulus(v) for v in r2))
    return max(res) / den if den > 0 else 0.0


def _rejection_floor(n: int) -> float:
    """Exact backward error below which :func:`fr._unscaled_accepted` must keep a column.

    The test compares a floating-point residual with ``_RESID_FACTOR n u`` times a denominator
    taken from below. That denominator is at least 1/4 of the true one (``||M2||_inf`` by box
    row sums, at least ``1/sqrt 2`` of the modulus sums; ``||z||``, ``||r||`` by the exponent of
    the largest box entry, at least ``1/(2 sqrt 2)`` of the modulus), and the computed residual
    differs from the exact one by at most ``(n + 4) u`` times the true denominator (``n``-term
    complex dot product, each product within ``sqrt 2 gamma_2``, one subtraction; Higham,
    *Accuracy and Stability*, Lemma 3.5 and section 3.6). So the computed ratio is at most
    ``4 (eta + (n + 4) u)``, and a column with ``eta <= (_RESID_FACTOR n / 4 - n - 4) u`` is
    accepted. The ``2^-20`` margin covers the second-order terms dropped here."""
    return (fr._RESID_FACTOR * n / 4 - n - 4) * U * (1 - 2.0**-20)


def _round_exact(q: Fraction) -> float:
    try:
        return float(q)
    except OverflowError:
        return math.inf if q > 0 else -math.inf


def _exact_cw_omega(M: np.ndarray, r: np.ndarray, x: np.ndarray) -> Fraction:
    """Exact Oettli-Prager backward error ``max_i |r - M x|_i / (|r| + |M| |x|)_i`` of one
    column, box moduli, ``0/0 = 0`` (the quantity :func:`fr._componentwise_accepted` tests)."""
    n = M.shape[0]
    worst = Fraction(0)
    for i in range(n):
        re, im = _fr(r[i])
        den = _box((re, im))
        for j in range(n):
            (a, b), (c, d) = _fr(M[i, j]), _fr(x[j])
            re, im = re - (a * c - b * d), im - (a * d + b * c)
            den += _box((a, b)) * _box((c, d))
        num = _box((re, im))
        if num:  # then some term is nonzero, so den > 0
            worst = max(worst, num / den)
    return worst


def assert_main_or_exact(M: np.ndarray, R: np.ndarray, out: np.ndarray, ref: np.ndarray,
                         keep: np.ndarray) -> int:
    """#124: among the columns ``keep`` (``(k, m)`` bool) of main's result ``ref``, those that
    pass the componentwise test (:func:`fr._componentwise_accepted`) are bit-identical to main
    (signed zeros included). Each of the others has an exact componentwise backward error
    (:func:`_exact_cw_omega`, rational arithmetic) of at most ``40 n u``, or is the exact
    solution with each part correctly rounded (:func:`_exact_solve`). ``40 n u`` is the test's
    ``_CW_FACTOR n u = 32 n u`` plus the rounding of the computed ratio: a computed residual of
    at most ``n + 2`` rounded complex box terms, each within ``2 u`` of its box modulus, exceeds
    the exact one by at most about ``2 (n + 3) u <= 8 n u`` of the denominator. Main's result is
    not sent there wrongly: where it is finite, its exact backward error is above ``_CW_FACTOR
    n u / 4 = 8 n u``, and a computed ratio from an exact one of at most ``8 n u`` is below
    ``16 n u + 6 u <= 32 n u``. Returns the number of columns recomputed."""
    M = np.asarray(M, complex)
    R = np.broadcast_to(np.asarray(R, complex), (M.shape[0], *np.shape(R)[1:]))
    n = M.shape[-1]
    mag = np.maximum(np.abs(M.real), np.abs(M.imag))
    with np.errstate(all="ignore"):
        e = np.frexp(np.where(mag > 0, mag, 1.0))[1]
    m_ok = ~np.any((mag > 0) & (np.abs(e) > fr._SOLVE_SAFE_EXP), axis=(1, 2))
    finite = np.isfinite(R).all(axis=1) & np.isfinite(mag).all(axis=(1, 2))[:, None]
    cw = fr._componentwise_accepted(M, R, ref, mag, m_ok) | ~finite
    same = keep & cw
    sel = np.broadcast_to(same[None, :, None, :], (2, *ref.shape))
    assert np.array_equal(_bits(out)[sel], _bits(ref)[sel])
    redo = keep & ~cw
    floor = Fraction(fr._CW_FACTOR * n, 4) * Fraction(U)
    lim = Fraction(40 * n) * Fraction(U)
    for i, c in zip(*np.nonzero(redo), strict=True):
        good = (np.isfinite(out[i][:, c]).all()
                and _exact_cw_omega(M[i], R[i][:, c], out[i][:, c]) <= lim)
        if not good:
            Mq = [[_fr(M[i, a, b]) for b in range(n)] for a in range(n)]
            x = _exact_solve(Mq, [[_fr(R[i, a, c])] for a in range(n)])
            want = np.array([complex(_round_exact(v[0][0]), _round_exact(v[0][1])) for v in x])
            assert np.array_equal(_bits(out[i][:, c]), _bits(want)), (i, c)
        if np.isfinite(ref[i][:, c]).all():
            assert _exact_cw_omega(M[i], R[i][:, c], ref[i][:, c]) > floor, (i, c)
    return int(redo.sum())


def assert_main_bits_where_accepted(M: np.ndarray, R: np.ndarray, out: np.ndarray,
                                    ref: np.ndarray) -> tuple[int, int, int]:
    """Every column of an unscaled-path system that main's result passes the residual test
    with is main's where main's result also passes the componentwise test of #124, and within
    it otherwise (:func:`assert_main_or_exact`). A
    column that fails the residual test was not rejected wrongly (its exact backward error is
    above :func:`_rejection_floor`) and meets C1 where C1 applies (``tau <= 1/4``). Returns
    ``(rejected, asserted, recomputed)``: the number of rejected columns, of those C1 was
    asserted on, and of kept columns recomputed."""
    M = np.asarray(M, complex)
    R = np.broadcast_to(np.asarray(R, complex), (M.shape[0], *np.shape(R)[1:]))
    mag = np.maximum(np.abs(M.real), np.abs(M.imag))
    with np.errstate(all="ignore"):
        e = np.frexp(np.where(mag > 0, mag, 1.0))[1]
    assert not np.any((mag > 0) & (np.abs(e) > fr._SOLVE_SAFE_EXP))  # unscaled path only
    kept = fr._unscaled_accepted(M, R, ref, mag)[0]
    recomputed = assert_main_or_exact(M, R, out, ref, kept)
    n = M.shape[-1]
    asserted = 0
    for i, c in zip(*np.nonzero(~kept), strict=True):
        if np.all(np.isfinite(ref[i][:, c])):  # a non-finite x from finite data is never kept
            eta = _exact_backward_error(M[i], R[i][:, c], ref[i][:, c])
            assert eta > _rejection_floor(n), (i, c, eta / (fr._RESID_FACTOR * n * U))
        err, tau, _ = _c1_error(M[i], R[i][:, [c]], out[i][:, [c]])
        if tau <= 0.25:
            asserted += 1
            assert err <= tau, (i, c, err, tau)
    return int((~kept).sum()), asserted, recomputed


def test_c5b_scaled_path_passes_bit_identical_to_main() -> None:
    rng = np.random.default_rng(121_600)
    K, n, m = 3000, 4, 2
    M0 = rng.standard_normal((K, n, n)) + 1j * rng.standard_normal((K, n, n))
    M0[rng.random((K, n, n)) < 0.3] = 0.0
    M0 += 3.0 * np.eye(n)
    er = rng.integers(-500, 501, (K, n))
    er[:, 0] = 600  # every matrix on main's scaled path
    M = np.empty_like(M0)
    M.real = np.ldexp(M0.real, er[:, :, None])
    M.imag = np.ldexp(M0.imag, er[:, :, None])
    R = rng.standard_normal((K, n, m)) + 1j * rng.standard_normal((K, n, m))
    R = R * np.ldexp(1.0, rng.integers(-1000, 1001, (K, n, m)))
    _sprinkle_signed_zeros(rng, R)
    # This accuracy corpus needs hundreds of exact fallbacks in one call. Use
    # the outer calculation budget so the per-call deadline does not test CPU speed.
    with np.errstate(all="ignore"), fr.ex.budget():
        ref = _csolve_main(M, R)
        out = fr._csolve(M, R)
    # #124: main's bits where its result passes the componentwise test, else within it
    assert_main_or_exact(M, R, out, ref, np.ones(ref.shape[::2], bool))


# ------------------------------------------------------------------------------------------
# Item 2 (regression guards, added after the measurement): the
# estimates_only error estimate covers the exact error on extreme realisations
# ------------------------------------------------------------------------------------------
def _estimate_misses(A: np.ndarray, B: np.ndarray, C: np.ndarray, pts: np.ndarray) -> list:
    with fr.estimates_only(), np.errstate(all="ignore"):
        G, err = fr.evaluate_with_error(A, B, C, pts)
    out = []
    for p, g, e in zip(pts, G, err, strict=True):
        if not (np.isfinite(g) and np.isfinite(e)):
            continue  # flagged (inf), not a silent miss
        try:
            gr, gi = fr.exact_evaluate(A, B, C, 0.0, Fraction(float(p.real)),
                                       Fraction(float(p.imag)))
        except ZeroDivisionError:
            continue
        dr, di = Fraction(float(g.real)) - gr, Fraction(float(g.imag)) - gi
        if dr * dr + di * di > Fraction(float(e)) ** 2:
            out.append((p, g, e))
    return out


@pytest.mark.parametrize("chunk", range(3))
def test_estimates_only_covers_extreme_realisations(chunk: int) -> None:
    """300 realisations of the design corpus (seeds 121 700+): ``n`` in {2, 3}, entries of
    ``A``, ``B``, ``C`` with exponents in ``[-400, 400]`` and 20% zeros, one point ``j w`` with
    ``w`` in {0, 1, 2^k}. Main missed 133 of the 2300 (some by 1e14). Measured with the
    PR #123 fix-round estimate: 0 misses here and in the holdout corpus (the estimate is still
    not a bound; see ``tests/test_frequency_estimate_coverage.py``)."""
    rng = np.random.default_rng(121_700 + chunk)
    misses = []
    for _ in range(100):
        n = int(rng.integers(2, 4))
        A = _rand_part(rng, (n, n), -400, 400, 0.2)
        B = _rand_part(rng, (n, 1), -400, 400, 0.2)
        C = _rand_part(rng, (1, n), -400, 400, 0.2)
        while not B.any():
            B = _rand_part(rng, (n, 1), -400, 400, 0.2)
        while not C.any():
            C = _rand_part(rng, (1, n), -400, 400, 0.2)
        t = rng.integers(0, 3)
        w = 0.0 if t == 0 else 1.0 if t == 1 else float(np.ldexp(1.0, int(rng.integers(-400, 401))))
        misses += _estimate_misses(A, B, C, np.array([1j * w]))
    assert not misses, misses[:5]


def test_estimates_only_covers_all_pass_and_bad_12_558() -> None:
    """The round-3 all-pass case (R3-D4: actual/estimate 1.1e14 at ``p = 0``) and the
    ``bad_12_558`` system as a transfer function, under ``estimates_only``."""
    import scipy.signal as sig

    num = np.polymul([-1.0, 2.0], [1.0, -3.0])
    den = np.polymul([1.0, 2.0], [1.0, 3.0])
    A, B, C, _ = sig.tf2ss(np.polydiv(num, den)[1], den)
    pts = np.concatenate([[0j], 1j * np.geomspace(1e-3, 1e3, 41)])
    assert not _estimate_misses(A, B, C, pts)
    M, R = _bad_12_558()
    assert not _estimate_misses(-M, R, np.array([[0.0, 1.0]]), np.array([0j, 1j, 1e3j]))
