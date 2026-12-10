# ruff: noqa: RUF002, RUF003  (mathematical notation in docstrings and comments is intentional)
"""Numerically careful covariance helpers shared by all filters.

Covariances are symmetrised after every update, and every factorisation goes through
:func:`checked_cholesky`, which raises :class:`CovarianceError` with a diagnostic message
(matrix name, asymmetry, smallest eigenvalue) instead of NumPy's bare ``LinAlgError``.
"""

from __future__ import annotations

from dataclasses import dataclass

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
_ETA = 2.0**-1074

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
        any projection. ``0.0`` if there is no component with positive scale.
    change : ndarray
        ``returned − M`` entrywise (in M's units): the projection size.
    max_change : float
        ``max |returned − M|``.
    max_change_ratio : float
        ``max |returned − M| / atol`` over the entries (0/0 counts as 0); 0.0 without ``atol``.
    """

    atol: FloatArray | None
    projected: bool
    min_eig: float
    change: FloatArray
    max_change: float
    max_change_ratio: float


def _sym_safe(a: FloatArray) -> FloatArray:
    """``(A + Aᵀ)/2`` without overflow (exact for a symmetric ``A``)."""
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


def _declared(a: FloatArray, atol: FloatArray, name: str) -> tuple[FloatArray, bool, float]:
    """The ``atol`` rule: the first candidate that passes the strict rule and is within atol."""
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
    best: tuple[float, int, int, float] | None = None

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
            return cand, projected, min_eig
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(change > atol, change / atol, 0.0)
        worst = int(np.argmax(ratio))
        i, j = np.unravel_index(worst, ratio.shape)
        if best is None or float(ratio[i, j]) < best[0]:
            best = (float(ratio[i, j]), int(i), int(j), float(change[i, j]))
    if best is None:
        raise CovarianceError(f"{name}: no PSD candidate could be formed (overflow)")
    r, i, j, ch = best
    raise CovarianceError(
        f"{name} is not within the declared error of a PSD matrix: the best PSD candidate "
        f"changes entry [{i},{j}] by {ch:.3e} > atol {float(atol[i, j]):.3e} (ratio {r:.3g}). "
        "This check is sufficient, not necessary: another PSD matrix within atol may exist"
    )


def check_noise_covariance(
    m: ArrayLike, n: int, name: str, atol: ArrayLike | None = None
) -> tuple[FloatArray, NoiseCovarianceInfo]:
    """Validate a process/measurement noise covariance; return it with what was done to it.

    A matrix is a covariance iff it is symmetric positive semi-definite (PSD). Exact PSD-ness
    of a floating-point matrix formed by arithmetic cannot be decided from the matrix alone:
    a product with cancellation can equal, bit for bit, an indefinite input. The caller
    therefore chooses between two rules (decision D-035 in ``DECISIONS.md``).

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

    **Declared-error rule** (``atol`` given): ``atol`` (scalar or array broadcastable to
    ``(n, n)``, ``≥ 0``, in M's units) is the caller's bound on the absolute error of each
    entry of ``M``; the caller asserts that some PSD matrix ``P`` satisfies
    ``|Mᵢⱼ − Pᵢⱼ| ≤ atolᵢⱼ``. Exactly what is checked: ``M`` is accepted iff one of the
    following candidates, tried in order, passes the strict rule and satisfies
    ``fl(|candidate − M|) ≤ atol`` in every entry; the first such candidate is returned.

    0. ``S`` itself (as returned by the strict rule, if that accepts it);
    1. – 4. the PSD projection ``fl(G Gᵀ)``, ``G = A V₊ Λ₊^½``, of ``S′ = S + θ·diag(atol)``
       from the eigen-decomposition ``A⁻¹ S′ A⁻¹ = V Λ Vᵀ`` with eigenvalues ≤ 0 dropped (the
       Frobenius-nearest PSD matrix in that scaling; derivation in the module doc), for
       ``(θ, A) = (0, I)``, ``(0, diag(√atolᵢᵢ))``, ``(¼, diag(√|S′ᵢᵢ|))`` and
       ``(0, diag(√(|Sᵢᵢ| + atolᵢᵢ)))``; components with ``Aᵢᵢ = 0`` are set to zero.

    **Limitation: the test is sufficient, not necessary.** A rejection does not prove that no
    PSD matrix lies within ``atol``: the candidates are a few projections, not the solution of
    the feasibility problem. Measured (report §14.2 and §14.8,
    ``validation/scripts/noise_cov_candidates.py``): on ``V diag(1, 0.3, −1e-13) Vᵀ`` with the
    exact, zero-slack ``atol`` of its construction, 12 of 100 matrices are rejected although
    the exact PSD matrix lies within ``atol`` (the best candidate needs up to 1.053·atol); on
    the other families (cancelling ``Φ P Φᵀ``, general congruences, user-declared scalars and
    the ESKF's Van Loan ``Q_d``; 1,400 matrices) every matrix is accepted and no case needs
    more than 0.58·atol. **Recommended slack: declare ``2 × atol``** when ``atol`` is a tight
    bound with no margin (e.g. computed exactly from a known construction). The factor is the
    smallest power of two above the largest slack needed in any measured case (1.053; all 100
    are accepted from 1.25×). The bounds of :func:`congruence_bound`, :func:`congruence`,
    :func:`~aeroforge.estimation.discretize.first_order_bounded` and
    :func:`~aeroforge.estimation.discretize.van_loan_bounded` are worst-case bounds whose
    rounding terms already carry a factor ≥ 2 over the first-order rounding error; with them
    no rejection was measured (1,200 matrices), so no extra slack is recommended there. Their
    propagated-input term (``b_atol``) and the expm estimate carry no such factor: add the
    slack to an input error you declare yourself. A slack of ``k`` weakens the guarantee
    accordingly: a matrix up to ``k·atol`` from PSD is accepted.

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
        Projection size and the tested eigenvalue.

    Raises
    ------
    CovarianceError
        If the matrix is non-finite, or not accepted by the selected rule.
    ValueError
        If the shape is wrong or ``atol`` is negative, non-finite or of the wrong shape.
    """
    a = as_square(m, n, name)
    atol_arr: FloatArray | None = None
    if atol is not None:
        atol_arr = np.broadcast_to(np.asarray(atol, dtype=np.float64), (n, n)).copy()
        if not np.all(np.isfinite(atol_arr)) or np.any(atol_arr < 0.0):
            raise ValueError(f"atol for {name} must be finite and >= 0")
    if a.size == 0:
        out, projected, min_eig = a, False, 0.0
    elif atol_arr is None:
        out, projected, min_eig = _strict(a, name)
    else:
        out, projected, min_eig = _declared(a, atol_arr, name)
    change = out - a
    max_change = float(np.max(np.abs(change))) if change.size else 0.0
    ratio = 0.0
    if atol_arr is not None and change.size:
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(change == 0.0, 0.0, np.abs(change) / atol_arr)
        ratio = float(np.max(r))
    return out, NoiseCovarianceInfo(atol_arr, projected, min_eig, change, max_change, ratio)


def as_noise_covariance(
    m: ArrayLike, n: int, name: str, atol: ArrayLike | None = None
) -> FloatArray:
    """Return a process/measurement noise covariance as a symmetric PSD ``(n, n)`` array.

    Same rules as :func:`check_noise_covariance` (strict by default; ``atol`` declares the
    absolute round-off of a computed matrix), returning only the matrix. The ``atol`` test is
    sufficient, not necessary; see :func:`check_noise_covariance` for the measured limitation
    and the recommended slack factor (2× for a tight, margin-free ``atol``).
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
    """Return ``(P + Pᵀ)/2``: removes round-off asymmetry without changing a symmetric ``P``."""
    return 0.5 * (p + p.T)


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
