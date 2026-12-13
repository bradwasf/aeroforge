
"""Numerically careful covariance helpers shared by all filters.

Covariances are symmetrised after every update, and every factorisation goes through
:func:`checked_cholesky`, which raises :class:`CovarianceError` with a diagnostic message
(matrix name, asymmetry, smallest eigenvalue) instead of NumPy's bare ``LinAlgError``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

import numpy as np
from numpy.typing import ArrayLike, NDArray

FloatArray = NDArray[np.float64]


class CovarianceError(ValueError):
    """A covariance matrix is not finite, not square, or not positive definite."""


def as_vector(x: ArrayLike, name: str = "x") -> FloatArray:
    """Return ``x`` as a 1-D float64 array (a copy), rejecting non-finite values."""
    v = np.array(x, dtype=np.float64).reshape(-1)
    if not np.all(np.isfinite(v)):
        raise ValueError(f"{name} contains non-finite values: {v}")
    return v


def as_square(m: ArrayLike, n: int, name: str) -> FloatArray:
    """Return ``m`` as an ``(n, n)`` float64 array (a copy), checking shape and finiteness."""
    a = np.array(m, dtype=np.float64)
    if a.ndim == 0:
        a = a * np.eye(n)
    if a.shape != (n, n):
        raise ValueError(f"{name} must have shape ({n}, {n}), got {a.shape}")
    if not np.all(np.isfinite(a)):
        raise CovarianceError(f"{name} contains non-finite values")
    return a


#: Unit round-off of IEEE-754 binary64 with rounding to nearest, ``u = 2⁻⁵³``.
UNIT_ROUNDOFF = 2.0**-53

#: Smallest positive subnormal binary64 number, ``η = 2⁻¹⁰⁷⁴`` (the underflow quantum).
UNDERFLOW_UNIT = 2.0**-1074
"""``η``: the smallest positive subnormal binary64 number (spacing of the subnormals)."""
_ETA = UNDERFLOW_UNIT

#: Unit of the strict tolerance of :func:`as_noise_covariance`. The tolerance applied to an
#: ``n × n`` matrix is :func:`noise_cov_rtol` ``(n) = 2·n·(n + 2)·NOISE_COV_RTOL`` (a few ulps,
#: dimension-aware); see that function for the derivation.
NOISE_COV_RTOL = UNIT_ROUNDOFF


def gamma(k: int) -> float:
    """``γ_k = k·u / (1 − k·u)``, the constant of the rounding bounds ([HIGHAMMARY2019] eq. 1.1)."""
    ku = k * UNIT_ROUNDOFF
    if not ku < 1.0:
        raise ValueError(f"gamma({k}) is undefined (k*u >= 1)")
    return ku / (1.0 - ku)


def noise_cov_rtol(n: int) -> float:
    """Strict, scale-free tolerance of :func:`as_noise_covariance` for an ``n × n`` matrix.

    ``τ(n) = 2·n·(n + 2)·u`` (``u`` = :data:`UNIT_ROUNDOFF`): 1.8e-15 at n = 2, 5.7e-14 at
    n = 15, 3.7e-13 at n = 40. It is applied to the correlation form ``C = D⁻¹ S D⁻¹``
    (``S = (M + Mᵀ)/2``, ``D = diag(√Sᵢᵢ)``), so the verdict does not depend on units.

    Derivation (what the tolerance must absorb for a covariance that was formed *without*
    cancellation): a Gram product ``M = fl(G Gᵀ)`` with ``G`` of size ``n × k`` has
    ``|M − G Gᵀ| ≤ γ_k |G||G|ᵀ`` (:func:`congruence_bound`), and ``(|G||G|ᵀ)ᵢⱼ ≤ ‖gᵢ‖‖gⱼ‖ = dᵢdⱼ``
    by Cauchy–Schwarz, so in correlation form every entry is within ``γ_k/(1 − γ_k)`` of a
    PSD matrix and the spectrum within ``n·γ_k/(1 − γ_k) ≈ n·k·u``. Forming ``C`` costs ≤ 4u
    per entry (``n·4u`` in the spectrum), and a backward-stable symmetric eigensolver adds
    ``p(n)·u·‖C‖₂`` with ``‖C‖₂ ≤ n``. For ``k ≤ n`` and ``p(n) ≤ n`` (an assumption: LAPACK
    states only that ``p(n)`` is a modest function of ``n``) the total is
    ``n·(n + 4 + n)·u ≤ 2·n·(n + 2)·u``. Products *with* cancellation (``Φ P Φᵀ`` in which a
    component's variance is much smaller than its terms) are not covered: their round-off is
    relative to the terms, not to the result, and must be declared with ``atol``.
    """
    return 2.0 * n * (n + 2) * NOISE_COV_RTOL


@dataclass(frozen=True)
class NoiseCovarianceInfo:
    """What :func:`check_noise_covariance` did to a matrix it accepted.

    Attributes
    ----------
    atol : ndarray or None
        The caller-declared entrywise absolute error bound (broadcast to ``(n, n)``), or
        ``None`` for the strict default rule.
    projected : bool
        True if the matrix was replaced by a PSD projection (eigenvalue clip of the scaled
        form); False if the returned matrix is the symmetrised input.
    min_eig : float
        Smallest eigenvalue of the scaled form that was tested (the correlation form for the
        strict rule; ``Dₐ⁻¹ S Dₐ⁻¹`` with ``Dₐ = diag(√(|Sᵢᵢ| + atolᵢᵢ))`` with ``atol``), before
        any projection. ``0.0`` if there is no component with positive scale; NaN if that
        scaled form overflows (a correlation far outside ``[−1, 1]``; round 4 no longer rejects
        such a matrix without a certificate).
    change : ndarray
        ``returned − M`` entrywise (in M's units): the projection size.
    max_change : float
        ``max |returned − M|``.
    max_change_ratio : float
        ``max |returned − M| / atol`` over the entries (0/0 counts as 0); 0.0 without ``atol``.
    decision : str
        ``"strict"`` (no ``atol``); with ``atol``: ``"within_atol"`` (the returned PSD matrix is
        within ``atol`` of ``M``, so ``max_change_ratio ≤ 1``) or ``"not_excluded"`` (no exact
        certificate excludes ``M``, but none of the candidates is within ``atol``: the returned
        PSD matrix is the closest candidate found, ``max_change_ratio > 1``).
    spectral_test : str
        What the exact spectral certificate did (round 6, R6-D5): ``"not_run"`` (strict rule),
        ``"closed"`` (its floating-point gate showed
        no exact work was needed), ``"exact"`` (it ran exactly and found no certificate),
        ``"rounded"`` (it ran with ``r`` rounded up to fit the exact-work budget, so it covers
        ``λ_min(S) < −r′`` for a slightly larger ``r′``) or ``"over_budget"`` (the gate was open
        but the exact test would exceed the per-call budget, so it was **skipped**). With
        ``"over_budget"`` or ``"rounded"`` the acceptance is **not** backed by the complete
        spectral test: an ``M`` with ``λ_min(S)`` just below ``−r`` may be accepted. Never the
        case for ``n ≤ 20`` (the exact-arithmetic order limit).
    """

    atol: FloatArray | None
    projected: bool
    min_eig: float
    change: FloatArray
    max_change: float
    max_change_ratio: float
    decision: str = "strict"
    spectral_test: str = "not_run"


def _sym_safe(a: FloatArray) -> FloatArray:
    """``(A + Aᵀ)/2`` without overflow (exact for a symmetric ``A``)."""
    with np.errstate(over="ignore"):
        s = 0.5 * (a + a.T)
    if not np.all(np.isfinite(s)):
        s = 0.5 * a + 0.5 * a.T  # entries ≳ 9e307: halve first (exact there, no underflow)
    return s


def _scaled_form(s: FloatArray, d: FloatArray, name: str) -> FloatArray:
    """``D⁻¹ S D⁻¹`` on the components with ``d > 0``, formed as ``(Sᵢⱼ/dᵢ)/dⱼ``.

    Dividing twice avoids forming ``dᵢdⱼ``, which underflows for subnormal variances. A
    non-finite result is an overflow of a correlation that is far outside ``[−1, 1]``.
    """
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        c = (s / d[:, None]) / d[None, :]
    if not np.all(np.isfinite(c)):
        raise CovarianceError(
            f"{name} is not positive semi-definite: a scaled entry S_ij/(d_i d_j) overflows "
            "(a correlation far outside [-1, 1]); rejected rather than evaluated"
        )
    return c


def _eigh_checked(c: FloatArray, name: str) -> tuple[FloatArray, FloatArray]:
    w, v = np.linalg.eigh(c)
    if not (np.all(np.isfinite(w)) and np.all(np.isfinite(v))):
        raise CovarianceError(f"{name}: eigen-decomposition of the scaled form is not finite")
    return w, v


def _resolution(w: FloatArray) -> float:
    """``η = m·u·‖C‖₂``: eigenvalues of ``C`` within ``η`` of 0 are not resolved by ``eigh``."""
    return w.size * UNIT_ROUNDOFF * max(1.0, float(np.max(np.abs(w))))


def _gram_projection(d: FloatArray, w: FloatArray, v: FloatArray) -> FloatArray:
    """``fl(G Gᵀ)`` with ``G = D V₊ Λ₊^½`` (eigenvalues ≤ 0 dropped): PSD up to its own rounding.

    The exact ``G Gᵀ`` is PSD; the computed product differs from it by ≤ ``γ_k |G||G|ᵀ`` and so,
    in correlation form, by ≤ ``γ_k/(1 − γ_k)`` per entry (see :func:`noise_cov_rtol`): it
    passes the strict rule. Rows of ``G`` that are zero give exactly zero rows and columns.
    """
    keep = w > 0.0
    g = d[:, None] * (v[:, keep] * np.sqrt(w[keep])[None, :])
    return _sym_safe(g @ g.T)


def _strict(a: FloatArray, name: str) -> tuple[FloatArray, bool, float]:
    """The default rule. Returns ``(S_out, projected, min_eig)`` or raises CovarianceError."""
    n = a.shape[0]
    tol = noise_cov_rtol(n)
    diag = np.diag(a).copy()
    neg = np.nonzero(diag < 0.0)[0]
    if neg.size:
        i = int(neg[0])
        raise CovarianceError(
            f"{name} is not positive semi-definite: diagonal entry [{i},{i}] = {diag[i]:.3e} is "
            "a negative variance (no tolerance without a declared error; pass atol if the matrix "
            "was computed)"
        )
    zero = diag == 0.0
    if np.any(zero):
        idx = np.nonzero(zero)[0]
        rows = a[idx, :].copy()
        cols = a[:, idx].T.copy()
        rows[np.arange(idx.size), idx] = 0.0
        cols[np.arange(idx.size), idx] = 0.0
        worst = float(max(np.max(np.abs(rows)), np.max(np.abs(cols))))
        if worst > 0.0:
            raise CovarianceError(
                f"{name} is not positive semi-definite: a component with zero variance has a "
                f"non-zero covariance (max |entry| {worst:.3e} in its row or column; must be "
                "exactly 0, or pass atol if the matrix was computed)"
            )
    s = _sym_safe(a)
    pos = ~zero
    if not np.any(pos):
        return s, False, 0.0
    ix = np.ix_(pos, pos)
    d = np.sqrt(diag[pos])
    with np.errstate(over="ignore", invalid="ignore"):
        asym_raw = np.abs(a[ix] - a[ix].T)
    if not np.all(np.isfinite(asym_raw)):
        asym_raw = np.abs(0.5 * a[ix] - 0.5 * a[ix].T) * 2.0
    asym = _scaled_form(asym_raw, d, name)
    if float(np.max(asym)) > tol:
        raise CovarianceError(
            f"{name} is not symmetric: max |M_ij - M_ji|/(d_i d_j) = {float(np.max(asym)):.3e} "
            f"> {tol:.2e}"
        )
    c = _scaled_form(s[ix], d, name)
    off = np.abs(c - np.diag(np.diag(c)))
    if off.size and float(np.max(off)) > 1.0 + tol:
        i, j = np.unravel_index(int(np.argmax(off)), off.shape)
        raise CovarianceError(
            f"{name} is not positive semi-definite: correlation |C_{i}{j}| = {float(off[i, j]):.6g} "
            f"> 1 + {tol:.2e}"
        )
    w, v = _eigh_checked(c, name)
    min_eig = float(w[0])
    if min_eig < -tol:
        raise CovarianceError(
            f"{name} is not positive semi-definite: smallest eigenvalue of its correlation form "
            f"is {min_eig:.3e} < -{tol:.2e} (pass atol if the matrix was computed with "
            "cancellation)"
        )
    if min_eig >= -_resolution(w):
        return s, False, min_eig
    out = np.zeros_like(s)
    out[ix] = _gram_projection(d, w, v)
    return out, True, min_eig


#: Candidate projections of the declared-error rule, tried in this order (see
#: :func:`check_noise_covariance`): ``(θ, scaling)`` with ``S′ = S + θ·diag(atol)``. "plain" is
#: no scaling (the Frobenius-nearest PSD matrix in M's own units), "white" scales by
#: ``√atolᵢᵢ`` (the error-whitened form), "corr" by ``√|S′ᵢᵢ|`` and "mixed" by
#: ``√(|S′ᵢᵢ| + atolᵢᵢ)``. The set was chosen on measured families (report §14.2): the plain
#: clip is exact when the error is one low-rank term, the whitened clip changes error-dominated
#: components by about the actual error, and the correlation clips keep precision when ``atol``
#: is many orders of magnitude below the variances.
_DECLARED_CANDIDATES = ((0.0, "plain"), (0.0, "white"), (0.25, "corr"), (0.0, "mixed"))


def _declared_candidate(
    s: FloatArray, atol: FloatArray, theta: float, scaling: str, name: str
) -> FloatArray:
    """One PSD candidate ``fl(G Gᵀ)`` (see :func:`_gram_projection`) for the declared rule."""
    ad = np.diag(atol)
    sp = s + theta * np.diag(ad)
    if scaling == "plain":
        d2 = np.ones_like(ad)
    elif scaling == "white":
        d2 = ad.copy()
    elif scaling == "corr":
        d2 = np.abs(np.diag(sp))
    else:
        d2 = np.abs(np.diag(sp)) + ad
    d = np.sqrt(d2)
    if not np.all(np.isfinite(d)):
        raise CovarianceError(f"{name}: |variance| + atol overflows")
    pos = d > 0.0
    out = np.zeros_like(s)
    if np.any(pos):
        ix = np.ix_(pos, pos)
        c = _scaled_form(sp[ix], d[pos], name)
        w, v = _eigh_checked(c, name)
        out[ix] = _gram_projection(d[pos], w, v)
    return out


_Best = tuple[float, int, int, float, FloatArray]


def _candidate_search(
    a: FloatArray, atol: FloatArray, name: str
) -> tuple[tuple[FloatArray, bool] | None, _Best | None, float]:
    """``(found, best, min_eig)``: the first candidate that passes the strict rule and is within
    ``atol`` (``found = (matrix, projected)``, or None), the strict-passing candidate with the
    smallest worst ratio ``|cand − M|/atol`` (``(ratio, i, j, change, matrix)``, or None), and
    the smallest eigenvalue of ``Dₐ⁻¹ S Dₐ⁻¹``, ``Dₐ = diag(√(|Sᵢᵢ| + atolᵢᵢ))``."""
    s = _sym_safe(a)
    ad = np.diag(atol)
    da = np.sqrt(np.abs(np.diag(s)) + ad)
    if not np.all(np.isfinite(da)):
        raise CovarianceError(f"{name}: |variance| + atol overflows")
    pos = da > 0.0
    min_eig = 0.0
    if np.any(pos):
        c = _scaled_form(s[np.ix_(pos, pos)], da[pos], name)
        min_eig = float(_eigh_checked(c, name)[0][0])
    best: _Best | None = None

    def candidates():  # lazily, in order: the first acceptable one is returned
        # candidate 0: the matrix itself (symmetrised), if the strict rule accepts it unchanged
        try:
            yield _strict(s, name)[:2]
        except CovarianceError:
            pass
        for theta, scaling in _DECLARED_CANDIDATES:
            try:
                cand = _declared_candidate(s, atol, theta, scaling, name)
                _strict(cand, name)  # post-condition: every returned matrix passes the strict rule
            except CovarianceError:
                continue
            yield cand, True

    for cand, projected in candidates():
        with np.errstate(over="ignore", invalid="ignore"):
            change = np.abs(cand - a)
        if not np.all(np.isfinite(change)):
            continue
        if np.all(change <= atol):
            return (cand, projected), best, min_eig
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(change > atol, change / atol, 0.0)
        worst = int(np.argmax(ratio))
        i, j = np.unravel_index(worst, ratio.shape)
        if best is None or float(ratio[i, j]) < best[0]:
            best = (float(ratio[i, j]), int(i), int(j), float(change[i, j]), cand)
    return None, best, min_eig


def _declared(a: FloatArray, atol: FloatArray, name: str) -> tuple[FloatArray, bool, float]:
    """The candidate search alone (earlier rule, kept for comparison): the first
    candidate that passes the strict rule and is within atol, else ``CovarianceError``.

    Since round 3 :func:`check_noise_covariance` decides with :func:`_declared_decide`, which
    uses this search only to choose the returned matrix."""
    found, best, min_eig = _candidate_search(a, atol, name)
    if found is not None:
        return found[0], found[1], min_eig
    if best is None:
        raise CovarianceError(f"{name}: no PSD candidate could be formed (overflow)")
    r, i, j, ch, _ = best
    raise CovarianceError(
        f"{name} is not within the declared error of a PSD matrix: the best PSD candidate "
        f"changes entry [{i},{j}] by {ch:.3e} > atol {float(atol[i, j]):.3e} (ratio {r:.3g}). "
        "This check is sufficient, not necessary: another PSD matrix within atol may exist"
    )


# --- exact certificates of infeasibility (round 3, R3-D4) ---------------------------------------


#: Largest dimension for which :func:`_test_vectors` builds restricted-support vectors (item 5)
#: from every negative eigenvector; above it, only from the most negative one. A cost limit,
#: not tuned on the measured families.
_RESTRICTED_MAX_N = 8


def _neg_eigvecs(c: FloatArray, lam_out: list[float] | None = None) -> list[FloatArray]:
    """Eigenvectors of a finite symmetric ``c`` with a negative computed eigenvalue. If
    ``lam_out`` is given, the computed smallest eigenvalue is appended to it (for reuse by
    :func:`_spectral_certificate`)."""
    if not np.all(np.isfinite(c)):
        return []
    try:
        w, v = np.linalg.eigh(c)
    except np.linalg.LinAlgError:  # pragma: no cover - eigh on a finite symmetric matrix
        return []
    if lam_out is not None and w.size:
        lam_out.append(float(w[0]))
    return [v[:, k] for k in np.nonzero(w < 0.0)[0]]


def _test_vectors(a: FloatArray, lam_out: list[float] | None = None) -> list[FloatArray]:
    """Certificate candidates, chosen from ``M`` alone (never from ``atol``, which keeps the
    verdict monotone in ``atol``). With ``S = sym(M)``:

    1. ``eᵢ`` for every ``Mᵢᵢ < 0``;
    2. the eigenvectors with a negative computed eigenvalue of ``S`` itself (always since round
       4, R4-D4: for a scalar ``atol = a`` and an exact min-eigenvector ``v``,
       ``vᵀMv + a‖v‖₁² ≤ (λ_min + n·a)‖v‖₂²``; the computed ``v`` is not exact, so near
       ``λ_min = −n·a`` this can fail, R5-D1, and :func:`_spectral_certificate` covers that);
    3. those of the correlation form ``D⁻¹ S D⁻¹`` over **all** components,
       ``D = diag(√|Sᵢᵢ|)`` (``Dᵢᵢ = 1`` where ``Sᵢᵢ = 0``), mapped back by ``D⁻¹`` (round 4:
       unit-invariant, and it sees components with a negative variance);
    4. those of the round-3 correlation form over the components with ``Sᵢᵢ > 0`` only;
    5. restricted supports: for a vector ``x`` of 3 in correlation coordinates and each
       ``k = 2 … n−1``, the min-eigenvector of the principal submatrix of that correlation form
       on the ``k`` largest ``|xᵢ|`` (if its eigenvalue is negative). Sparser vectors pay a
       smaller ``|v|ᵀ atol |v|``. For ``n ≤ 8`` (:data:`_RESTRICTED_MAX_N`) from every vector of
       3; for ``n > 8`` only from the one with the most negative eigenvalue, which bounds the
       cost at ``n − 2`` small eigen-decompositions. Every ``k`` since round 6 (project
       decision: round 5 used ``k ∈ {2, 4, 8, n−1}`` for ``n > 8``, which left 48 instead of 28
       slips on the round-6 verifier's n > 8 families; reports §21.4, §22).

    The arithmetic runs on ``fl(2ʲM)`` with ``2ʲ·max|Mᵢⱼ| ∈ [½, 1)``, so nothing overflows; ``j``
    depends on ``M`` alone, and the eigenvectors are scale-free, so the vectors are a function
    of ``M`` only. Each is scaled to ``max |vᵢ| = 1``. Any vector is a valid certificate
    candidate: correctness does not depend on how accurate these eigenvectors are, only how
    often a certificate is found. (The exact 2×2 test of :func:`_pair_certificate` complements
    them.) If ``lam_out`` is given, the computed smallest eigenvalue of ``fl(2ʲS)`` from item 2
    is appended to it; :func:`_spectral_certificate` reuses it instead of a second
    decomposition (round 5, cost)."""
    n = a.shape[0]
    out: list[FloatArray] = []
    diag = np.diag(a)
    for i in np.nonzero(diag < 0.0)[0]:
        e = np.zeros(n)
        e[i] = 1.0
        out.append(e)
    amax = float(np.max(np.abs(a))) if a.size else 0.0
    if amax == 0.0:
        return out
    an = np.ldexp(a, -int(np.frexp(amax)[1]))  # max |entry| in [½, 1): no overflow below
    s = 0.5 * (an + an.T)
    sd = np.diag(s)
    out.extend(_neg_eigvecs(s, lam_out))
    d_all = np.sqrt(np.abs(sd))
    d_all[d_all == 0.0] = 1.0
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        c_all = (s / d_all[:, None]) / d_all[None, :]
    neg_c = _neg_eigvecs(c_all)
    out.extend(x / d_all for x in neg_c)
    if n >= 3 and np.all(np.isfinite(c_all)):
        # 5: restricted supports (sparser vectors pay less |v|ᵀatol|v|); for n > 8 only from
        # the most negative eigenvector, to bound the cost (rounds 5–6)
        for x in neg_c if n <= _RESTRICTED_MAX_N else neg_c[:1]:
            order = np.argsort(-np.abs(x), kind="stable")
            for k in range(2, n):
                t = np.sort(order[:k])
                for y in _neg_eigvecs(c_all[np.ix_(t, t)])[:1]:
                    z = np.zeros(n)
                    z[t] = y / d_all[t]
                    out.append(z)
    pos = sd > 0.0
    if np.any(pos) and not np.all(pos):  # identical to the form above when every Sᵢᵢ > 0
        d = np.sqrt(sd[pos])
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            c = (s[np.ix_(pos, pos)] / d[:, None]) / d[None, :]
        for y in _neg_eigvecs(c):
            x = np.zeros(n)
            x[pos] = y / d
            out.append(x)
    scaled = []
    for x in out:
        m = float(np.max(np.abs(x)))
        if np.isfinite(m) and m > 0.0:
            scaled.append(x / m)
    return scaled


def _pair_certificate(a: FloatArray, atol: FloatArray) -> str | None:
    """Exact 2×2 test (round 4): a proof that some principal 2×2 submatrix of ``M`` is not
    within ``atol`` of any PSD 2×2 matrix, or None.

    For ``i < j`` let ``Uᵢ = Mᵢᵢ + atolᵢᵢ`` (the largest admissible variance) and
    ``I = [Mᵢⱼ − atolᵢⱼ, Mᵢⱼ + atolᵢⱼ] ∩ [Mⱼᵢ − atolⱼᵢ, Mⱼᵢ + atolⱼᵢ]`` (the admissible
    symmetric covariances), with ``δ = dist(0, I)``. A symmetric 2×2 ``P`` is PSD iff
    ``Pᵢᵢ ≥ 0``, ``Pⱼⱼ ≥ 0`` and ``Pᵢⱼ² ≤ PᵢᵢPⱼⱼ``; that is easiest to meet with the largest
    variances and the smallest ``|Pᵢⱼ|``, so the submatrix is within ``atol`` of a PSD matrix
    **iff** ``Uᵢ ≥ 0``, ``Uⱼ ≥ 0``, ``I ≠ ∅`` and ``δ² ≤ UᵢUⱼ``. Every principal submatrix of a
    PSD ``P`` is PSD, so a failure is a proof for ``M``. (``Uᵢ < 0`` and ``I = ∅`` are the
    ``eᵢ`` and asymmetry certificates; this function tests ``δ² > UᵢUⱼ ≥ 0``.)

    The condition is the exact feasibility of a sub-problem, a monotone property of ``atol``,
    so adding it keeps the verdict monotone even though the 2-sparse vector that it implies
    depends on ``atol`` — provided each pair is decided exactly, which it is: a pair is
    skipped only if it is *certainly* feasible, rejected only if *certainly* infeasible, and
    every other pair is evaluated in exact rationals. Screen: the signs of ``Uᵢ``, ``lo``, ``hi``
    are exact in floating point (``fl(x ± y)`` is zero or has the sign of ``x ± y``, with
    gradual underflow); ``lo`` and ``hi`` carry one relative rounding, ``δ²`` and ``UᵢUⱼ`` at most
    three, so margins of ``2u`` and ``4u`` decide when ``δ²`` and ``UᵢUⱼ`` lie in
    ``[2⁻¹⁰⁰⁰, 2¹⁰⁰⁰]`` (no underflow or overflow).
    """
    n = a.shape[0]
    if n < 2:
        return None
    u = UNIT_ROUNDOFF
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        ud = np.diag(a) + np.diag(atol)
        lo = a - atol
        lo = np.maximum(lo, lo.T)
        hi = a + atol
        hi = np.minimum(hi, hi.T)
        # δ: at most one of lo > 0, hi < 0 holds when I ≠ ∅ (if both hold, I = ∅ and the pair
        # is infeasible anyway, so any positive δ leads to a correct verdict)
        dist = np.maximum(lo, 0.0) + np.maximum(-hi, 0.0)
        lhs = dist * dist
        rhs = np.outer(ud, ud)
        i_ok = ((lo <= 0.0) & (hi >= 0.0)) | (
            (lo > 0.0) & (lo * (1 + 2 * u) <= hi * (1 - 2 * u))
        ) | ((hi < 0.0) & (-hi * (1 + 2 * u) <= -lo * (1 - 2 * u)))
        finite = np.isfinite(lhs) & np.isfinite(rhs) & np.isfinite(lo) & np.isfinite(hi)
        lim_lo, lim_hi = 2.0**-1000, 2.0**1000
        normal = finite & (lhs >= lim_lo) & (lhs <= lim_hi) & (rhs >= lim_lo) & (rhs <= lim_hi)
        udn = ud >= 0.0
        nonneg = np.outer(udn, udn) & finite
        # certainly feasible: δ = 0 (signs exact) with Uᵢ, Uⱼ ≥ 0, or δ² < UᵢUⱼ with margin
        sure_ok = nonneg & i_ok & ((dist == 0.0) | (normal & (lhs * (1 + 4 * u) < rhs * (1 - 4 * u))))
        # certainly infeasible: δ > 0 with a zero Uᵢ (exact), or δ² > UᵢUⱼ with margin
        udz = ud == 0.0
        sure_bad = (
            nonneg
            & (dist > 0.0)
            & ((udz[:, None] | udz[None, :]) | (normal & (lhs * (1 - 4 * u) > rhs * (1 + 4 * u))))
        )
    upper = np.triu(np.ones((n, n), dtype=bool), 1)
    sure_ok |= ~upper
    sure_bad &= upper
    if np.all(sure_ok) and not np.any(sure_bad):
        return None
    iu, ju = np.nonzero(upper)
    sure_ok, sure_bad = sure_ok[iu, ju], sure_bad[iu, ju]
    dist, ui, uj = dist[iu, ju], ud[iu], ud[ju]
    for k in np.nonzero(sure_bad)[0]:
        i, j = int(iu[k]), int(ju[k])
        return (
            f"the principal 2x2 submatrix [{i},{j}] is not within atol of any PSD matrix "
            f"(|covariance| >= {dist[k]:.3e}, variances <= {ui[k]:.3e}, {uj[k]:.3e})"
        )
    fa = Fraction
    for k in np.nonzero(~sure_ok)[0]:  # everything not certainly feasible: exact rationals
        i, j = int(iu[k]), int(ju[k])
        uii = fa(float(a[i, i])) + fa(float(atol[i, i]))
        ujj = fa(float(a[j, j])) + fa(float(atol[j, j]))
        aij, aji = fa(float(a[i, j])), fa(float(a[j, i]))
        tij, tji = fa(float(atol[i, j])), fa(float(atol[j, i]))
        lo_e, hi_e = max(aij - tij, aji - tji), min(aij + tij, aji + tji)
        de = lo_e if lo_e > 0 else (-hi_e if hi_e < 0 else fa(0))
        if uii < 0 or ujj < 0 or lo_e > hi_e or de * de > uii * ujj:
            return (
                f"the principal 2x2 submatrix [{i},{j}] is not within atol of any PSD matrix "
                f"(exact: variances <= {float(uii):.3e}, {float(ujj):.3e}; "
                f"|covariance| >= {float(de):.3e})"
            )
    return None


#: Gate width of :func:`_spectral_certificate`, in units of ``n·u·‖S‖_F``: the exact test runs
#: whenever the computed ``λ_min(S) + r`` is at most this many units above 0. Chosen as a
#: generous multiple of the backward error of a symmetric eigensolver (of order ``n·u·‖S‖``).
_SPECTRAL_GATE = 64.0

#: Exact-work budget of one declared check (bounding exact arithmetic per call): the largest
#: :func:`_bareiss_work` for which the exact PSD test of
#: :func:`_spectral_certificate` runs. 1e10 units is about 0.7 s on the reference host (measured
#: 6.5–7.3e-11 s per unit for n = 10–100, ``validation/scripts/r6_fix_measure.py calib``,
#: report §22). It covers every ``n ≤ 20`` input whatever
#: its exponent spread (a binary64 matrix spans at most about 2,110 bits), and ``n = 30`` at a
#: 2^±500 spread.
_EXACT_BUDGET = 1.0e10


def _bareiss_work(n: int, bits: int) -> float:
    """Cost bound, in budget units, of the fraction-free elimination (:func:`_exact_psd`) of an
    ``n × n`` integer matrix whose entries have at most ``bits`` bits. Step ``k`` updates
    ``(n−k)(n−k+1)/2`` entries; each is a minor of order ``k + 1``, so by Hadamard's bound it has
    at most about ``(k + 1)·(bits + log₂ n)`` bits, and a product of ``b``-bit integers costs
    about ``b^1.585`` (Karatsuba). Measured: 6.5–7.3e-11 s per unit for n = 10–100 (report
    §22)."""
    b = bits + max(n, 1).bit_length()
    return sum((n - k) * (n - k + 1) / 2 * max(k * b, 64) ** 1.585 for k in range(1, n))


@lru_cache(maxsize=256)
def _bits_allowed(n: int) -> int:
    """The largest bit spread ``B`` with ``_bareiss_work(n, B) ≤ _EXACT_BUDGET`` (−1 if none)."""
    lo, hi = -1, 8192
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _bareiss_work(n, mid) <= _EXACT_BUDGET:
            lo = mid
        else:
            hi = mid
    return lo


def _exact_psd(rows: list[list[Fraction]]) -> bool:
    """Exact PSD test of a symmetric rational matrix (round 6: fraction-free, R6-D5).

    The entries are brought to integers by one common denominator and divided by their common
    gcd (a positive scalar congruence, which keeps PSD-ness), then eliminated by Bareiss'
    fraction-free scheme without pivoting: ``zᵢⱼ ← (p·zᵢⱼ − zᵢₖ·zₖⱼ) / p_prev``, every division
    exact (each entry is a minor of the integer matrix). The pivots are the leading principal
    minors, so ``Dₖ = pₖ/p_prev`` of ``LDLᵀ`` has the sign of ``pₖ``. A negative pivot proves
    indefiniteness. A zero pivot with a non-zero remaining row does too (the 2×2 principal
    minor on that pivot and row is negative). A zero pivot with a zero row is a decoupled zero
    row of the Schur complement: it is dropped, and the elimination continues on the others with
    the same ``p_prev`` (the remaining entries are minors that do not involve it, so the
    divisions stay exact). If every pivot is ``≥ 0`` the matrix is ``LDLᵀ`` with ``D ≥ 0``:
    PSD. Up to the integer conversion this is the round-5 rational ``LDLᵀ`` with the same
    decisions, about 7× faster (no gcd per operation)."""
    n = len(rows)
    if n == 0:
        return True
    den = 1
    for row in rows:
        for x in row:
            den = math.lcm(den, Fraction(x).denominator)
    z = [[int(Fraction(x) * den) for x in row] for row in rows]
    g = math.gcd(*(x for row in z for x in row))
    if g > 1:
        z = [[x // g for x in row] for row in z]
    u = [z[i][i:] for i in range(n)]  # upper triangle: row i holds columns i … n−1
    prev = 1
    while u:
        top = u[0]
        p = top[0]
        if p < 0:
            return False
        if p == 0:
            if any(top[1:]):
                return False
            u = u[1:]
            continue
        u = [
            [(p * x - top[i] * y) // prev for x, y in zip(u[i], top[i:], strict=True)]
            for i in range(1, len(u))
        ]
        prev = p
    return True


def _spectral_certificate(
    a: FloatArray, atol: FloatArray, lam: float | None = None
) -> str | None:
    """Exact spectral test (round 5, R5-D1): a proof that ``λ_min(S) < −r`` with
    ``S = sym(M)`` and ``r = maxᵢ Σⱼ Âᵢⱼ``, ``Â = (atol + atolᵀ)/2`` (``r = n·a`` for a scalar
    ``atol = a``), or None. :func:`_spectral_test` also says whether it ran exactly.

    ``lam``, if given, must be the computed smallest eigenvalue of ``fl(2ʲS)`` (as
    :func:`_test_vectors` returns it through ``lam_out``); otherwise it is computed here."""
    return _spectral_test(a, atol, lam)[0]


def _spectral_test(
    a: FloatArray, atol: FloatArray, lam: float | None = None
) -> tuple[str | None, str]:
    """The spectral certificate and its status: ``(message or None, status)``, status one of
    ``"closed"`` (the gate is closed: no exact work needed), ``"exact"`` (the exact test ran and
    found ``S + rI`` PSD), ``"rounded"`` (it ran with ``r`` rounded up, see *Budget*) or
    ``"over_budget"`` (the gate is open but the exact test would exceed the budget: skipped,
    and the acceptance is flagged in ``NoiseCovarianceInfo.spectral_test``).

    *Why it is a certificate.* For symmetric PSD ``P`` with ``|M − P| ≤ atol``, ``E = S − P``
    satisfies ``|Eᵢⱼ| ≤ (|Mᵢⱼ − Pᵢⱼ| + |Mⱼᵢ − Pⱼᵢ|)/2 ≤ Âᵢⱼ``, so
    ``‖E‖₂ = max_{‖x‖=1} |xᵀEx| ≤ max |x|ᵀÂ|x| = ‖Â‖₂ ≤ ‖Â‖_∞ = r`` (``Â`` symmetric, so
    ``‖Â‖₂² ≤ ‖Â‖₁‖Â‖_∞``), and ``λ_min(S) ≥ λ_min(P) − ‖E‖₂ ≥ −r``. Hence ``S + rI`` not PSD
    proves infeasibility. Any ``r′ ≥ r`` gives a valid (stronger) certificate too.

    *Zero rows (round 6, R6-D4).* A row of ``S`` that is exactly zero (``Mᵢⱼ = −Mⱼᵢ`` for every
    ``j``) is the row ``r·eᵢ`` of ``S + rI``: decoupled, with pivot ``r ≥ 0``. So ``S + rI`` is
    PSD iff it is PSD with those rows and columns removed. They are removed (a property of ``M``
    alone) before the exact test, and the gate is evaluated twice: on ``S`` (whose ``λ̂`` is
    reused from the test vectors) and, only if that opens, on the reduced matrix. Both must
    open. Each check depends on ``M`` alone and closes as ``atol`` grows; if ``λ_min(S) < −r``
    exactly then ``λ_min(S) = λ_min(S_red)`` and both open (under the eigensolver assumption
    below). Without this, the ESKF's first-order ``Q_d`` (exactly zero position rows, so
    ``λ̂ ≈ 0``) opened the gate on every step.

    *Gate.* The exact test runs only when ``λ̂ + r̂ ≤ 64·n·u·‖Ŝ‖_F``. ``λ̂`` (of ``S``, then of
    the reduced matrix) and ``‖Ŝ‖_F`` are computed from ``fl(2ʲS)`` with ``j`` from ``max|M|``; ``r̂`` is the
    largest row sum of ``fl(½·2ʲatol) + fl(½·2ʲatolᵀ)``, formed from the **exactly scaled**
    ``2ʲatol`` (round 6, R6-N2: forming it unscaled rounded subnormal ties up by a third and
    overflowed past 2¹⁰²⁴). In the scaled units ``max|2ʲM| ∈ [½, 1)``, so ``r̂`` is within
    ``O(n·u)·r̂ + n·η`` of ``2ʲr`` whatever the range, far below the gate width. ``λ̂`` depends
    on ``M`` only and ``r̂`` is non-decreasing in ``atol``, so the gate only closes as ``atol``
    grows.

    *Budget.* Exact arithmetic is bounded per call: the exact test runs on integers whose bit spread is that
    of ``S``'s entries plus ``r``'s. Its cost bound :func:`_bareiss_work` must not exceed
    :data:`_EXACT_BUDGET`. The decision uses ``M`` alone: the spread of ``S`` (lowest set bit to
    an upper bound of ``max(|Sᵢⱼ|, r)`` that holds whenever the gate is open,
    ``2n·max|Sᵢⱼ|``). If that spread alone is over budget, the test is skipped
    (``"over_budget"``). Otherwise the allowed spread fixes a grid ``2^g`` (from ``M``), and ``r``
    is rounded **up** to it when it has bits below the grid (``"rounded"``; a valid certificate
    since ``r′ ≥ r``; it then covers ``λ_min(S) < −r′``, with ``r′ − r < 2^g``, about
    ``2^−B·max|S|`` for the allowed spread ``B``). Every ``n ≤ 20`` input is within budget with
    no rounding. Each condition (gate open, within budget, ``S + r′I`` not PSD) only weakens as
    ``atol`` grows (``r′`` is non-decreasing in ``r``), so the verdict stays monotone.

    *Consequence.* Every ``M`` with ``λ_min(S) < −r`` is rejected **provided** the computed
    ``λ̂`` exceeds the exact ``λ_min`` by less than the gate width (the eigensolver's backward
    error is of order ``n·u·‖S‖``; assumed, not proven), and the test is within budget and not
    rounded (always for ``n ≤ 20``). Measured gate margins on the ESKF's ``Q_d``: report §22."""
    n = a.shape[0]
    amax = float(np.max(np.abs(a))) if a.size else 0.0
    if n == 0 or amax == 0.0:
        return None, "closed"
    with np.errstate(all="ignore"):
        keep = ~np.all(a + a.T == 0.0, axis=1)  # fl(x + y) = 0 iff x = −y exactly
    idx = np.flatnonzero(keep)
    if idx.size == 0:
        return None, "closed"
    j = -int(np.frexp(amax)[1])
    with np.errstate(all="ignore"):
        an = np.ldexp(a, j)
        sn = 0.5 * (an + an.T)
        fro = float(np.linalg.norm(sn))
        at = np.ldexp(atol, j)
        r_hat = float(np.max(np.sum(0.5 * at + 0.5 * at.T, axis=1)))
        width = _SPECTRAL_GATE * n * UNIT_ROUNDOFF * fro
        try:
            if lam is None:
                lam = float(np.linalg.eigvalsh(sn)[0])
            gate = lam + r_hat <= width
            if gate and idx.size < n:
                # zero rows give S exact zero eigenvalues: the gate is re-checked on the reduced
                # matrix (the exact λ_min of S and of S_red agree whenever λ_min(S) < 0)
                lam = float(np.linalg.eigvalsh(sn[np.ix_(idx, idx)])[0])
                gate = lam + r_hat <= width
        except np.linalg.LinAlgError:  # pragma: no cover
            return None, "closed"
    if not (np.isfinite(lam) and gate):
        return None, "closed"
    f = Fraction
    sf = {
        (int(p), int(q)): (f(float(a[p, q])) + f(float(a[q, p]))) / 2
        for p in idx
        for q in idx
        if q >= p
    }
    nz = [x for x in sf.values() if x]
    # exponents (base 2) of S's entries: highest bit and lowest set bit
    top = max(x.numerator.bit_length() - x.denominator.bit_length() + 1 for x in nz) if nz else 0
    low = min(_v2(x) for x in nz) if nz else 0
    hi_bound = top + (2 * n).bit_length()  # ≥ log₂ of max(|Sᵢⱼ|, r) whenever the gate is open
    allowed = _bits_allowed(int(idx.size))
    if hi_bound - low > allowed:
        return None, "over_budget"
    tf = [[f(float(x)) for x in row] for row in atol]
    r = max(sum((tf[i][k] + tf[k][i]) / 2 for k in range(n)) for i in range(n))
    status = "exact"
    grid = hi_bound - allowed  # 2^grid: the finest bit the budget allows
    if r and _v2(r) < grid:
        r = Fraction(math.ceil(r / f(2) ** grid)) * f(2) ** grid
        status = "rounded"
    m = int(idx.size)
    shifted = [
        [sf[(int(idx[min(p, q)]), int(idx[max(p, q)]))] + (r if p == q else 0) for q in range(m)]
        for p in range(m)
    ]
    if _exact_psd(shifted):
        return None, status
    removed = n - m
    return (
        f"lambda_min(sym M) < -r = -{_fmt_rational(r)} (exact LDL^T of sym(M) + r I"
        + (f" with its {removed} exactly zero rows removed" if removed else "")
        + "; r is the largest row sum of sym(atol)"
        + (", rounded up" if status == "rounded" else "")
        + ", which bounds ||sym(M) - P||_2 for every P within atol)"
    ), status


def _fmt_rational(x: Fraction) -> str:
    """``x`` in ``%.3e`` form, also beyond the float range."""
    try:
        return f"{float(x):.3e}"
    except OverflowError:
        return f"2^{math.log2(x.numerator) - math.log2(x.denominator):.3f}"


def _v2(x: Fraction) -> int:
    """The exponent of the lowest set bit of a non-zero dyadic rational ``x`` (``x = odd·2^v``)."""
    p, q = x.numerator, x.denominator
    return ((p & -p).bit_length() - 1) - (q.bit_length() - 1)


def _exact_quadratic_slack(a: FloatArray, atol: FloatArray, v: FloatArray) -> Fraction:
    """``vᵀ M v + |v|ᵀ atol |v|`` in exact rational arithmetic."""
    idx = np.nonzero(v)[0]
    vf = {int(i): Fraction(float(v[i])) for i in idx}
    total = Fraction(0)
    for i, vi in vf.items():
        avi = abs(vi)
        for j, vj in vf.items():
            total += vi * Fraction(float(a[i, j])) * vj + avi * Fraction(float(atol[i, j])) * abs(vj)
    return total


def _certificate(
    a: FloatArray, atol: FloatArray, vectors: list[FloatArray] | None = None
) -> str | None:
    """A proof that no symmetric PSD ``P`` satisfies ``|M − P| ≤ atol`` entrywise, or None.

    Two kinds, each decided exactly (a floating-point screen with a rigorous error margin,
    then exact rational arithmetic where the screen cannot decide):

    * **asymmetry**: ``|Mᵢⱼ − Mⱼᵢ| > atolᵢⱼ + atolⱼᵢ``. For symmetric ``P``,
      ``|Mᵢⱼ − Mⱼᵢ| ≤ |Mᵢⱼ − Pᵢⱼ| + |Pⱼᵢ − Mⱼᵢ|``.
    * **quadratic form**: a vector ``v`` with ``vᵀ M v + |v|ᵀ atol |v| < 0``. For PSD ``P``,
      ``vᵀ M v = vᵀ P v + vᵀ (M − P) v ≥ 0 − |v|ᵀ |M − P| |v| ≥ −|v|ᵀ atol |v|``.

    The vectors come from :func:`_test_vectors` of ``M`` (independent of ``atol``), or are
    passed in (:func:`_declared_decide` passes those of the unscaled ``M`` when it evaluates
    on an exactly rescaled copy). Both conditions weaken as ``atol`` grows, so the set of
    rejected matrices shrinks: the verdict is monotone. Overflow or underflow in the screen
    only sends a case to the exact evaluation.
    """
    n = a.shape[0]
    u = UNIT_ROUNDOFF
    # asymmetry: fl(x − y) and fl(p + q) each carry one relative rounding (no underflow error:
    # sums and differences of floats are exact when the result is subnormal)
    with np.errstate(over="ignore", invalid="ignore"):
        d = np.abs(a - a.T)
        b = atol + atol.T
    hi_d, lo_d = d * (1 + 2 * u), d * (1 - 2 * u)
    hi_b, lo_b = b * (1 + 2 * u), b * (1 - 2 * u)
    sure = (lo_d > hi_b) & np.isfinite(d) & np.isfinite(b)
    if np.any(sure):
        i, j = (int(x) for x in np.argwhere(sure)[0])
        return (
            f"|M[{i},{j}] - M[{j},{i}]| = {d[i, j]:.3e} > atol[{i},{j}] + atol[{j},{i}] = "
            f"{b[i, j]:.3e} (no symmetric matrix is within atol)"
        )
    unsure = ~((hi_d < lo_b) & np.isfinite(d) & np.isfinite(b)) & (d > 0.0)
    for i, j in np.argwhere(np.triu(unsure, 1)):
        i, j = int(i), int(j)
        if abs(Fraction(float(a[i, j])) - Fraction(float(a[j, i]))) > Fraction(
            float(atol[i, j])
        ) + Fraction(float(atol[j, i])):
            return (
                f"|M[{i},{j}] - M[{j},{i}]| = {d[i, j]:.3e} > atol[{i},{j}] + atol[{j},{i}] = "
                f"{b[i, j]:.3e} (no symmetric matrix is within atol)"
            )
    pair = _pair_certificate(a, atol)
    if pair is not None:
        return pair
    # quadratic forms: |fl(vᵀ M v + |v|ᵀ atol |v|) − exact| ≤ γ_{2n+1}(|v|ᵀ|M||v| + |v|ᵀatol|v|)
    # + an underflow term (n² products of |v| ≤ 1, each ≤ η/2 absolute); doubled for the rounding
    # of the margin itself
    gam = gamma(2 * n + 1)
    absa = np.abs(a)
    for v in _test_vectors(a) if vectors is None else vectors:
        av = np.abs(v)
        with np.errstate(over="ignore", invalid="ignore"):
            q = float(v @ (a @ v))
            r = float(av @ (atol @ av))
            t = float(av @ (absa @ av))
            f = q + r
            margin = 2.0 * (gam * (t + r) + (n * n + 2 * n) * UNDERFLOW_UNIT)
        if np.isfinite(f) and np.isfinite(margin):
            if f > margin:
                continue
            if f < -margin:
                return f"vᵀMv + |v|ᵀ atol |v| = {f:.3e} < 0 for a certificate vector v"
        exact = _exact_quadratic_slack(a, atol, v)
        if exact < 0:
            return f"vᵀMv + |v|ᵀ atol |v| = {float(exact):.3e} < 0 for a certificate vector v"
    return None


#: Exponent window of the declared rule: if the largest ``|entry|`` of ``M`` and ``atol`` lies
#: in ``[2^-256, 2^256)``, nothing is rescaled (so normal-range results are bit-identical to
#: round 3); otherwise both are rescaled by an exact power of two (:func:`_pow2_exponent`).
_SCALE_WINDOW = 256


def _pow2_exponent(a: FloatArray, atol: FloatArray) -> int:
    """An even ``k`` such that ``2ᵏM`` and ``2ᵏ·atol`` are **exact** and in range (R4-D1/D2).

    Let ``x_max`` be the largest ``|entry|`` of ``M`` and ``atol`` with ``x_max = f·2ᵉ``,
    ``f ∈ [½, 1)``. If ``e − 1 ∈ [−256, 256)`` the result is 0. Otherwise the target is
    ``k_t = −e`` rounded down to even (``2^{k_t}·x_max ∈ [¼, 1)``), and

    ``k = max(k_t, k_lo)``, with ``k_lo = −1074 − q_min`` rounded up to even,

    where ``q_min`` is the smallest exponent of a lowest set bit over the non-zero entries
    (every binary64 ``x ≠ 0`` is ``x = m·2^q`` with ``m`` an odd integer, ``|m| < 2⁵³`` and
    ``q ≥ −1074``; ``q_min ≥ −1074`` so ``k_lo ≤ 0``).

    *Exactness.* ``2ᵏx = m·2^{q+k}`` is a binary64 number iff ``q + k ≥ −1074`` and
    ``|2ᵏx| < 2¹⁰²⁴``. The first holds since ``k ≥ k_lo ≥ −1074 − q``. For the second: if
    ``k ≤ 0``, ``|2ᵏx| ≤ |x|``; if ``k > 0`` then ``k = k_t`` and ``|2ᵏx| ≤ 2^{k_t}x_max < 1``.
    ``np.ldexp`` returns ``2ᵏx`` exactly when it is representable (IEEE ``scaleB``), so the
    scaled arrays are exact, and scaling back by ``2⁻ᵏ`` recovers ``M`` and ``atol`` bit for bit.
    When ``k_lo > k_t`` (dynamic range too wide to reach the target exactly) the scaling goes
    only as far as exactness allows; ``k`` is never chosen at the price of a rounding.
    """
    vals = np.concatenate([np.abs(a).ravel(), atol.ravel()])
    nz = vals[vals != 0.0]
    if nz.size == 0:
        return 0
    _, e = np.frexp(np.max(nz))
    e = int(e)
    if -_SCALE_WINDOW <= e - 1 < _SCALE_WINDOW:
        return 0
    k_t = -e - ((-e) % 2)
    mant, ex = np.frexp(nz)  # nz = mant·2^ex, mant ∈ [½, 1): 53-bit integer m = mant·2⁵³
    m_int = (mant * 2.0**53).astype(np.int64)
    low = (m_int & -m_int).astype(np.float64)  # lowest set bit of m, a power of two (exact)
    q_min = int(np.min(ex - 53 + np.log2(low).astype(np.int64)))
    k_lo = -1074 - q_min
    k_lo += k_lo % 2  # round up to even (k_lo ≤ 0 stays ≤ 0)
    return max(k_t, k_lo)


def _min_scaled_eig(s: FloatArray, atol: FloatArray, name: str) -> float:
    """λ_min of ``Dₐ⁻¹ S Dₐ⁻¹``, ``Dₐ = diag(√(|Sᵢᵢ| + atolᵢᵢ))`` (``NoiseCovarianceInfo.min_eig``),
    or NaN if that form overflows (a correlation far outside ``[−1, 1]``)."""
    with np.errstate(over="ignore", invalid="ignore"):
        da = np.sqrt(np.abs(np.diag(s)) + np.diag(atol))
    pos = da > 0.0
    if not np.any(pos):
        return 0.0
    try:
        c = _scaled_form(s[np.ix_(pos, pos)], da[pos], name)
        return float(_eigh_checked(c, name)[0][0])
    except (CovarianceError, np.linalg.LinAlgError):
        return float("nan")


def _returned_candidates(s: FloatArray, atol: FloatArray, name: str):
    """The PSD candidates of the declared rule for ``S = sym(M)`` (in the units of the arrays
    passed), lazily and in order: ``S`` itself as the strict rule returns it, the four
    projections of :data:`_DECLARED_CANDIDATES`, then the diagonal clip ``diag(max(Sᵢᵢ, 0))``
    (always formable, exactly PSD, and passes the strict rule). A candidate that cannot be
    formed (overflow, eigensolver failure) is skipped, never turned into a rejection."""
    try:
        yield _strict(s, name)[:2], False
    except (CovarianceError, np.linalg.LinAlgError):
        pass
    for theta, scaling in _DECLARED_CANDIDATES:
        try:
            cand = _declared_candidate(s, atol, theta, scaling, name)
        except (CovarianceError, np.linalg.LinAlgError):
            continue
        yield (cand, True), True
    yield (np.diag(np.maximum(np.diag(s), 0.0)), True), False


def _declared_decide(
    a: FloatArray, atol: FloatArray, name: str
) -> tuple[FloatArray, bool, float, str, str]:
    """The ``atol`` rule (round 4): reject iff an exact certificate shows that no PSD matrix
    lies within ``atol``; otherwise accept and return a PSD matrix.

    Returns ``(matrix, projected, min_eig, decision, spectral_test)``; ``spectral_test`` is the
    status of :func:`_spectral_test` (round 6). ``decision`` is ``"within_atol"`` (a
    candidate within ``atol`` was found and is returned) or ``"not_excluded"`` (no certificate,
    no candidate within ``atol``: the strict-passing candidate with the smallest worst ratio to
    ``atol`` is returned and may differ from ``M`` by more than ``atol``).

    *Whole double range (R4-D1, R4-D2).* ``M`` and ``atol`` are first rescaled by the exact
    power of two ``2ᵏ`` of :func:`_pow2_exponent` (``k = 0`` in the normal range). The verdict
    does not depend on ``k``:

    * *Feasibility is scale-invariant:* ``P ↦ 2ᵏP`` maps PSD matrices onto PSD matrices and
      ``|2ᵏM − 2ᵏP| ≤ 2ᵏatol ⇔ |M − P| ≤ atol``.
    * *So are the certificates:* the asymmetry gap ``|Mᵢⱼ − Mⱼᵢ| − atolᵢⱼ − atolⱼᵢ`` and the
      slack ``vᵀMv + |v|ᵀatol|v|`` are both multiplied by ``2ᵏ > 0`` (exactly, as the scaled
      arrays are exact), so their signs are unchanged. The vectors are those of the
      **unscaled** ``M`` (:func:`_test_vectors`, which depends on ``M`` alone), and each sign is
      decided exactly (:func:`_certificate`). The boolean computed on the scaled copy is
      therefore the one defined on ``(M, atol)``.
    * *Hence* monotonicity in ``atol`` (``k`` depends on ``atol``, the verdict does not) and
      completeness hold across the whole range, not just the normal range.
    * *No other rejection path:* a candidate that cannot be formed is skipped, and the
      diagonal clip ``diag(max(Mᵢᵢ, 0))`` always exists, so "no PSD candidate" cannot occur.

    The candidates are formed in the scaled units, where nothing overflows. They are scaled
    back by ``2⁻ᵏ`` and judged in M's units: the strict rule (re-checked whenever ``k ≠ 0``,
    since scaling back can round subnormals) and ``fl(|candidate − M|) ≤ atol``.
    """
    k = _pow2_exponent(a, atol)
    a_s, at_s = (np.ldexp(a, k), np.ldexp(atol, k)) if k else (a, atol)
    lam: list[float] = []
    cert = _certificate(a_s, at_s, _test_vectors(a, lam))
    spectral = "closed"
    if cert is None:
        cert, spectral = _spectral_test(a, atol, lam[0] if lam else None)
    if cert is not None:
        raise CovarianceError(
            f"{name} is not within the declared error of a PSD matrix (proven): {cert}"
        )
    s_s = _sym_safe(a_s)
    min_eig = _min_scaled_eig(s_s, at_s, name)
    best: tuple[float, FloatArray, bool] | None = None
    for (cand_s, projected), needs_check in _returned_candidates(s_s, at_s, name):
        cand = np.ldexp(cand_s, -k) if k else cand_s
        if needs_check or k:
            try:
                _strict(cand, name)  # post-condition: every returned matrix passes the strict rule
            except (CovarianceError, np.linalg.LinAlgError):
                continue
        with np.errstate(over="ignore", invalid="ignore"):
            change = np.abs(cand - a)
        if not np.all(np.isfinite(change)):
            continue
        if np.all(change <= atol):
            return cand, projected, min_eig, "within_atol", spectral
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            worst = float(np.max(np.where(change > atol, change / atol, 0.0)))
        if best is None or worst < best[0]:
            best = (worst, cand, projected)
    if best is None:  # pragma: no cover - the diagonal clip passes the strict rule (see above)
        raise AssertionError(f"{name}: the diagonal-clip candidate failed the strict rule")
    return best[1], best[2], min_eig, "not_excluded", spectral


def check_noise_covariance(
    m: ArrayLike, n: int, name: str, atol: ArrayLike | None = None
) -> tuple[FloatArray, NoiseCovarianceInfo]:
    """Validate a process/measurement noise covariance; return it with what was done to it.

    A matrix is a covariance iff it is symmetric positive semi-definite (PSD). Exact PSD-ness
    of a floating-point matrix formed by arithmetic cannot be decided from the matrix alone:
    a product with cancellation can equal, bit for bit, an indefinite input. The caller
    therefore chooses between two rules: strict unit-invariant acceptance by default, or
    declared round-off via ``atol``.

    **Strict rule** (``atol=None``, the default): the matrix is taken as exact up to a few
    ulps in its own units. With ``S = (M + Mᵀ)/2``, ``dᵢ = √Mᵢᵢ``, ``C = D⁻¹ S D⁻¹`` and
    ``τ = noise_cov_rtol(n)`` (≈ 2n(n+2)·u):

    1. shape and finiteness;
    2. no negative diagonal entry (no tolerance);
    3. a component with ``Mᵢᵢ = 0`` has exactly zero entries in its row **and** column;
    4. on the components with ``dᵢ > 0``: ``|Mᵢⱼ − Mⱼᵢ|/(dᵢdⱼ) ≤ τ``, ``|Cᵢⱼ| ≤ 1 + τ`` and
       ``λ_min(C) ≥ −τ``;
    5. every scaled intermediate is finite (an overflow is rejected, never evaluated).

    Every quantity in 2–4 is invariant under ``M → D M D`` (``D`` positive diagonal), so the
    verdict does not depend on units (up to the rounding of the scaling itself).

    **Declared-error rule** (``atol`` given; exact-certificate rejection):
    ``atol`` (scalar or array broadcastable to ``(n, n)``, ``≥ 0``, in M's units) is the
    caller's bound on the absolute error of each entry of ``M``; the caller asserts that some
    symmetric PSD matrix ``P`` satisfies ``|Mᵢⱼ − Pᵢⱼ| ≤ atolᵢⱼ``.

    *Verdict.* ``M`` is rejected **iff an exact certificate proves the assertion false**:

    * ``|Mᵢⱼ − Mⱼᵢ| > atolᵢⱼ + atolⱼᵢ`` for some ``i, j`` (no symmetric ``P`` is within
      ``atol``);
    * a principal 2×2 submatrix that is not within ``atol`` of any PSD 2×2 matrix (decided
      exactly, :func:`_pair_certificate`; round 4); or
    * ``vᵀ M v + |v|ᵀ atol |v| < 0`` for a vector ``v`` (for PSD ``P``,
      ``vᵀMv = vᵀPv + vᵀ(M − P)v ≥ −|v|ᵀ|M − P||v| ≥ −|v|ᵀ atol |v|``); or
    * ``sym(M) + r·I`` not PSD, decided by an exact rational ``LDLᵀ``, where ``r`` is the
      largest row sum of ``(atol + atolᵀ)/2`` (``r = n·a`` for a scalar ``a``), which bounds
      ``‖sym(M) − P‖₂`` for every ``P`` within ``atol`` (:func:`_spectral_certificate`; round 5,
      R5-D1). Tried only when the computed ``λ_min(sym M) + r`` is within a small margin of 0
      or below.

    Each condition is evaluated in floating point with a rigorous error margin and, where the
    margin cannot decide, in exact rational arithmetic, so a rejection is a proof. The vectors
    ``v`` are chosen from ``M`` alone (``eᵢ`` for negative diagonal entries; eigenvectors with
    negative eigenvalues of ``S``, of its correlation form over all components and over the
    positive-variance components; restricted-support vectors, for ``n > 8`` only from the most
    negative eigenvector;
    :func:`_test_vectors`), never from ``atol``. ``M`` and ``atol`` are first rescaled by an
    exact power of two (:func:`_pow2_exponent`), which provably leaves the verdict unchanged
    (:func:`_declared_decide`). Consequences, over the **whole binary64 range** (subnormal to
    near-overflow entries; round 4, R4-D1/R4-D2):

    * **complete**: every ``M`` that is within ``atol`` of a PSD matrix is accepted (no
      certificate can exist for it, and no other path rejects). With a scalar ``atol = a``,
      this includes every ``M`` whose Frobenius or spectral-norm distance to the PSD cone is
      ≤ ``a``, since both norms bound every entry;
    * **monotone**: if ``M`` is accepted with ``atol`` it is accepted with any ``atol′ ≥ atol``
      (entrywise), because every certificate condition only weakens as ``atol`` grows (the 2×2
      condition is the exact feasibility of a sub-problem, itself monotone);
    * **not exact**: an ``M`` farther than ``atol`` from every PSD matrix is rejected only if a
      certificate above exists. Exact feasibility is a semidefinite programme. Every ``M``
      with ``λ_min(S) < −r`` (``−n·a`` for a scalar ``atol = a``) is rejected by the spectral
      certificate, **provided** the computed ``λ_min`` exceeds the exact one by less than the
      gate width ``64·n·u·‖S‖_F`` (backward stability of ``eigvalsh`` gives an error of order
      ``n·u·‖S‖₂``, but that constant is not proven here; R5-D1). Measured slip rate (certified-infeasible matrices accepted as
      ``not_excluded``), ``validation/scripts/r4_fix_slip_rate.py``: 4 of 587 (0.7 %) on the
      round-4 verifier's family (round 3: 59, 10.1 %), 6 of 217 (2.8 %) on a family without
      negative variances (round 3: 18.0 %) and 5 of 139 (3.6 %) in the spectral gray zone
      ``−n·a ≤ λ_min(S) < −a`` (round 3: 21.6 %); no certified-feasible matrix rejected. For
      ``n = 9–15`` (the round-5 verifier's F2 family, ``validation/scripts/r5_fix_measure.py``):
      17 of 276 (6.2 %), 17 of 122 (13.9 %) in the gray zone (round 4: 10.9 %, 24.6 %). Every slip is
      flagged ``not_excluded`` with ``max_change_ratio > 1``; ``not_excluded`` therefore covers
      both feasible-but-unproven and infeasible-but-uncertified matrices.

    *Returned matrix.* The candidates below are tried in order; the first that passes the
    strict rule and satisfies ``fl(|candidate − M|) ≤ atol`` everywhere is returned
    (``info.decision == "within_atol"``). If none does but no certificate exists, the
    strict-passing candidate with the smallest worst ratio ``|candidate − M|/atol`` is returned
    (``info.decision == "not_excluded"``, ``info.max_change_ratio > 1``): ``M`` is not proven
    to be within ``atol``, only not proven outside it.

    0. ``S`` itself (as returned by the strict rule, if that accepts it);
    1. – 4. the PSD projection ``fl(G Gᵀ)``, ``G = A V₊ Λ₊^½``, of ``S′ = S + θ·diag(atol)``
       from the eigen-decomposition ``A⁻¹ S′ A⁻¹ = V Λ Vᵀ`` with eigenvalues ≤ 0 dropped (the
       Frobenius-nearest PSD matrix in that scaling; derivation in the module doc), for
       ``(θ, A) = (0, I)``, ``(0, diag(√atolᵢᵢ))``, ``(¼, diag(√|S′ᵢᵢ|))`` and
       ``(0, diag(√(|Sᵢᵢ| + atolᵢᵢ)))``; components with ``Aᵢᵢ = 0`` are set to zero;
    5. the diagonal clip ``diag(max(Mᵢᵢ, 0))`` (round 4: always formable, so an accepted
       ``M`` always has a returned matrix).

    The candidates are formed on the rescaled copy and scaled back exactly; a candidate that
    cannot be formed (overflow) is skipped. At subnormal scale the scaled-back Gram
    candidates are often rounded out of PSD and fail the strict rule, so most such matrices
    are returned as ``not_excluded`` (measured in report §18).

    No slack factor is needed: the round-2 rule accepted only when a candidate was within
    ``atol`` (sufficient, not necessary, and not monotone in ``atol``; R3-D4, report §15), and
    its recommendation to declare 2 × ``atol`` is withdrawn. A caller who inflates ``atol`` by
    ``k`` accepts matrices up to ``k·atol`` from PSD.

    Exact symmetry is not required: the asymmetric part counts against ``atol``.

    Under both rules the returned matrix is exactly symmetric, has a non-negative diagonal,
    exactly zero rows/columns where its variance is zero, and passes the strict rule. If its
    correlation form has an eigenvalue below ``−η`` (``η = n·u·‖C‖₂``, the resolution of the
    eigensolver), it is replaced by the Gram projection above, which is PSD up to the
    rounding of one product (no indefinite matrix is returned beyond that rounding).

    Parameters
    ----------
    m : (n, n) array_like or scalar
        The matrix (a scalar is a multiple of the identity).
    n : int
        Expected dimension.
    name : str
        Name used in error messages.
    atol : float or array_like, optional
        Declared absolute error bound of the entries of ``m`` (same units as ``m``). Use
        :func:`congruence` / :func:`aeroforge.estimation.discretize.van_loan_bounded` to compute
        one for ``Φ P Φᵀ`` and discretised process noise.

    Returns
    -------
    s : (n, n) ndarray
        The accepted covariance.
    info : NoiseCovarianceInfo
        Projection size, the tested eigenvalue and, with ``atol``, the ``decision``
        (``"within_atol"`` or ``"not_excluded"``).

    Raises
    ------
    CovarianceError
        If the matrix is non-finite, or not accepted by the selected rule (with ``atol``: the
        message states the certificate that proves it).
    ValueError
        If the shape is wrong or ``atol`` is negative, non-finite or of the wrong shape.
    """
    a = as_square(m, n, name)
    atol_arr: FloatArray | None = None
    if atol is not None:
        atol_arr = np.broadcast_to(np.asarray(atol, dtype=np.float64), (n, n)).copy()
        if not np.all(np.isfinite(atol_arr)) or np.any(atol_arr < 0.0):
            raise ValueError(f"atol for {name} must be finite and >= 0")
    decision = "strict" if atol_arr is None else "within_atol"
    spectral = "not_run"
    if a.size == 0:
        out, projected, min_eig = a, False, 0.0
    elif atol_arr is None:
        out, projected, min_eig = _strict(a, name)
    else:
        # every overflow and underflow in the declared rule is handled explicitly (skipped
        # candidates, exact fallbacks), so no floating-point warning or trap may escape (R5-N1)
        with np.errstate(all="ignore"):
            out, projected, min_eig, decision, spectral = _declared_decide(a, atol_arr, name)
    with np.errstate(all="ignore"):
        change = out - a
    max_change = float(np.max(np.abs(change))) if change.size else 0.0
    ratio = 0.0
    if atol_arr is not None and change.size:
        with np.errstate(all="ignore"):
            r = np.where(change == 0.0, 0.0, np.abs(change) / atol_arr)
        ratio = float(np.max(r))
    return out, NoiseCovarianceInfo(
        atol_arr, projected, min_eig, change, max_change, ratio, decision, spectral
    )


def as_noise_covariance(
    m: ArrayLike, n: int, name: str, atol: ArrayLike | None = None
) -> FloatArray:
    """Return a process/measurement noise covariance as a symmetric PSD ``(n, n)`` array.

    Same rules as :func:`check_noise_covariance` (strict by default; ``atol`` declares the
    absolute round-off of a computed matrix), returning only the matrix. With ``atol`` the
    verdict is complete and monotone (rejection only on an exact certificate); see
    :func:`check_noise_covariance`.
    """
    return check_noise_covariance(m, n, name, atol)[0]


def congruence_bound(a: ArrayLike, b: ArrayLike, b_atol: ArrayLike | None = None) -> FloatArray:
    """Rigorous entrywise bound on the error of ``a @ b @ a.T`` against an exact congruence.

    For ``A`` (m × k) and ``B`` (k × k) in binary64, NumPy evaluates ``A @ B @ Aᵀ`` as
    ``Y = fl(fl(A B) Aᵀ)``. Under the standard model ``fl(a op b) = (a op b)(1 + δ)``,
    ``|δ| ≤ u``, a computed inner product of length ``k`` is ``Σ aᵢbᵢ(1 + ψᵢ)`` with each
    ``1 + ψᵢ`` a product of at most ``k`` factors ``1 + δ``, for any order of summation
    ([HIGHAMMARY2019] eq. 3.5 and the remark after Theorem 3.4; with an FMA there are fewer
    factors). Their Lemma 2.2 gives ``|ψᵢ| ≤ γ_k``, hence ``|fl(X Z) − X Z| ≤ γ_k |X||Z|``
    entrywise (the deterministic bound of Higham 2002, §3.5, which [HIGHAMMARY2019] cite).
    Applied twice, with ``T = |A||B||A|ᵀ`` and ``(1 + γ_j)(1 + γ_k) ≤ 1 + γ_{j+k}`` (because
    ``(1 − ju)(1 − ku) ≥ 1 − (j + k)u``):

        |Y − A B Aᵀ| ≤ (2γ_k + γ_k²) T ≤ γ_{2k} T,
        |fl((Y + Yᵀ)/2) − A B Aᵀ| ≤ γ_{2k+1} T      (one more rounding, of the sum).

    If ``B`` itself is only within ``b_atol`` of the matrix ``B*`` that is meant (for example a
    PSD matrix that was rounded when it was formed), ``|A (B − B*) Aᵀ| ≤ |A| b_atol |A|ᵀ`` is
    added. The bound returned is ``2·γ_{2k+1}·fl(T) + (1 + 2γ_{4k+2})·fl(|A| b_atol |A|ᵀ) +
    2η(k(1 + ‖A‖_∞) + 1)``: the factor 2 and the ``γ_{4k+2}`` cover the rounding of computing
    the bound itself (all terms are non-negative, so ``T ≤ fl(T)/(1 − γ_{2k})``), and the ``η``
    term (``η = 2⁻¹⁰⁷⁴``) the absolute error of gradual underflow, which the model above
    excludes. It is valid for both ``Y`` and its symmetrisation, relative to ``A B* Aᵀ``,
    which is PSD whenever ``B*`` is. Inputs ``A``, ``B`` are taken as exact; overflow is
    rejected.

    Returns
    -------
    (m, m) ndarray
        The bound, in the units of ``A B Aᵀ``; pass it as ``atol``.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.ndim != 2 or b.ndim != 2 or b.shape != (a.shape[1], a.shape[1]):
        raise ValueError(f"incompatible shapes for A B Aᵀ: A {a.shape}, B {b.shape}")
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
        raise CovarianceError("congruence inputs contain non-finite values")
    k = a.shape[1]
    aa = np.abs(a)
    with np.errstate(over="ignore"):
        t = (aa @ np.abs(b)) @ aa.T
        bound = 2.0 * gamma(2 * k + 1) * t
        if b_atol is not None:
            e = np.broadcast_to(np.asarray(b_atol, dtype=np.float64), b.shape)
            if not np.all(np.isfinite(e)) or np.any(e < 0.0):
                raise ValueError("b_atol must be finite and >= 0")
            bound = bound + (1.0 + 2.0 * gamma(4 * k + 2)) * ((aa @ e) @ aa.T)
        row = float(np.max(np.sum(aa, axis=1))) if aa.size else 0.0
        bound = bound + 2.0 * _ETA * (k * (1.0 + row) + 1.0)
    if not np.all(np.isfinite(bound)):
        raise CovarianceError("congruence error bound overflows")
    return bound


def congruence(
    a: ArrayLike, b: ArrayLike, b_atol: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray]:
    """``(S, atol)``: ``S = (Y + Yᵀ)/2`` with ``Y = fl(fl(A B) Aᵀ)``, and its rigorous error bound.

    See :func:`congruence_bound`. Typical use: ``P, e = congruence(phi, p)`` then
    ``as_noise_covariance(P, n, "P", atol=e)``.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    bound = congruence_bound(a, b, b_atol)
    with np.errstate(over="ignore"):
        y = _sym_safe(a @ b @ a.T)
    if not np.all(np.isfinite(y)):
        raise CovarianceError("congruence product overflows")
    return y, bound


def symmetrize(p: FloatArray) -> FloatArray:
    """Return ``(P + Pᵀ)/2``: removes round-off asymmetry without changing a symmetric ``P``.

    Formed without overflow (:func:`_sym_safe`): entries above ``DBL_MAX/2`` are halved before
    the sum (exact there), so a finite ``P`` gives a finite result; wherever ``0.5·(P + Pᵀ)`` is
    finite the result is that, bit for bit."""
    return _sym_safe(np.asarray(p, dtype=np.float64))


def checked_cholesky(p: FloatArray, name: str = "P") -> FloatArray:
    """Lower Cholesky factor ``L`` with ``L Lᵀ = P``; raises :class:`CovarianceError` on failure.

    The matrix is symmetrised first. On failure the error message reports the relative
    asymmetry of the input and its smallest eigenvalue, which is what is needed to tell an
    ill-tuned filter (slightly negative eigenvalue from round-off) from a modelling error
    (large negative eigenvalue or NaN).
    """
    if p.ndim != 2 or p.shape[0] != p.shape[1]:
        raise CovarianceError(f"{name} must be square, got shape {p.shape}")
    if not np.all(np.isfinite(p)):
        raise CovarianceError(f"{name} contains non-finite values")
    ps = symmetrize(p)
    try:
        return np.linalg.cholesky(ps)
    except np.linalg.LinAlgError:
        scale = max(float(np.max(np.abs(p))), np.finfo(float).tiny)
        asym = float(np.max(np.abs(p - p.T))) / scale
        eig_min = float(np.min(np.linalg.eigvalsh(ps)))
        raise CovarianceError(
            f"{name} is not positive definite: smallest eigenvalue {eig_min:.3e}, "
            f"max |entry| {scale:.3e}, relative asymmetry {asym:.1e}"
        ) from None


def solve_spd(s: FloatArray, b: FloatArray, name: str = "S") -> FloatArray:
    """Solve ``S X = B`` for symmetric positive-definite ``S`` via a checked Cholesky factor."""
    import scipy.linalg as sla

    lower = checked_cholesky(s, name)
    return sla.cho_solve((lower, True), b)


def mahalanobis_sq(e: FloatArray, p: FloatArray, name: str = "P") -> float:
    """Squared Mahalanobis distance ``eᵀ P⁻¹ e`` computed through a Cholesky solve."""
    import scipy.linalg as sla

    lower = checked_cholesky(p, name)
    w = sla.solve_triangular(lower, e, lower=True)
    return float(w @ w)
