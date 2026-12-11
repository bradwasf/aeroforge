# ruff: noqa: RUF002
"""Round-6 re-check (report §21): the verifier's own exact PSD oracle.

Every binary64 number is a dyadic rational, so ``sym(M) + c·I`` (``c`` a dyadic shift) is turned
into an **integer** matrix by one power-of-two scaling. Its PSD test is fraction-free (Bareiss)
symmetric elimination, with the pivot chosen as the **largest** remaining diagonal entry.

* If the largest diagonal is < 0, the matrix is not PSD.
* If it is 0, PSD requires the remaining block to be exactly zero (a PSD matrix with a zero
  diagonal entry has a zero row).
* Otherwise the Schur complement ``(p·Aᵢⱼ − Aᵢₖ·Aₖⱼ)/p_prev`` is exact (Bareiss's division is
  exact) and has the sign pattern of the true Schur complement times ``p > 0``.

This is a different algorithm from the library's unpivoted rational ``LDLᵀ`` (``_exact_psd``).
It is cross-checked against the principal-minor definition in
``tests/verify_estimation_r6_noise_cov.py``.
"""

from __future__ import annotations

from fractions import Fraction
from itertools import combinations

import numpy as np


def dyadic(x: float) -> tuple[int, int]:
    """``x = num / 2**k`` with ``k ≥ 0`` (exact)."""
    num, den = float(x).as_integer_ratio()
    return num, den.bit_length() - 1


def sym_shift_int(m, shift: Fraction = Fraction(0)) -> list[list[int]]:
    """``2ᴷ·(sym(M) + shift·I)`` as integers, for a float matrix ``m`` and a dyadic ``shift``."""
    m = np.asarray(m, dtype=np.float64)
    n = m.shape[0]
    fr = [[Fraction(float(m[i, j])) + Fraction(float(m[j, i])) for j in range(n)] for i in range(n)]
    fr = [[x / 2 for x in row] for row in fr]
    for i in range(n):
        fr[i][i] += shift
    den = 1
    for row in fr:
        for x in row:
            if x.denominator > den:
                den = x.denominator
    assert den & (den - 1) == 0, "not dyadic"
    return [[int(x * den) for x in row] for row in fr]


def bareiss_psd(a: list[list[int]]) -> bool:
    """Exact PSD test of a symmetric integer matrix (fraction-free, diagonal pivoting)."""
    a = [row[:] for row in a]
    idx = list(range(len(a)))
    prev = 1
    while idx:
        k = max(idx, key=lambda i: a[i][i])
        p = a[k][k]
        if p < 0:
            return False
        if p == 0:
            return all(a[i][j] == 0 for i in idx for j in idx)
        rest = [i for i in idx if i != k]
        new = {}
        for i in rest:
            aik = a[i][k]
            for j in rest:
                if j < i:
                    continue
                v = p * a[i][j] - aik * a[k][j]
                q, r = divmod(v, prev)
                assert r == 0, "Bareiss division not exact"
                new[i, j] = q
        for (i, j), v in new.items():
            a[i][j] = v
            a[j][i] = v
        prev = p
        idx = rest
    return True


def psd_by_minors(a: list[list[Fraction]]) -> bool:
    """Definition: every principal minor ≥ 0 (n ≤ 6; for cross-checks only)."""
    n = len(a)
    for k in range(1, n + 1):
        for s in combinations(range(n), k):
            if _det([[a[i][j] for j in s] for i in s]) < 0:
                return False
    return True


def _det(b: list[list[Fraction]]) -> Fraction:
    b = [row[:] for row in b]
    n = len(b)
    d = Fraction(1)
    for c in range(n):
        piv = next((r for r in range(c, n) if b[r][c] != 0), None)
        if piv is None:
            return Fraction(0)
        if piv != c:
            b[c], b[piv] = b[piv], b[c]
            d = -d
        d *= b[c][c]
        for r in range(c + 1, n):
            f = b[r][c] / b[c][c]
            if f:
                for k in range(c, n):
                    b[r][k] -= f * b[c][k]
    return d


def shifted_not_psd(m, r: Fraction) -> bool:
    """True iff ``sym(M) + r·I`` is not PSD (exact)."""
    return not bareiss_psd(sym_shift_int(m, r))


def lam_min_below(m, c: Fraction) -> bool:
    """True iff ``λ_min(sym M) < c`` exactly (``sym M − c·I`` not PSD)."""
    return not bareiss_psd(sym_shift_int(m, -c))


def spectral_r(atol) -> Fraction:
    """``r = maxᵢ Σⱼ (atolᵢⱼ + atolⱼᵢ)/2``, exact."""
    t = np.asarray(atol, dtype=np.float64)
    n = t.shape[0]
    return max(
        sum((Fraction(float(t[i, k])) + Fraction(float(t[k, i]))) / 2 for k in range(n))
        for i in range(n)
    )
