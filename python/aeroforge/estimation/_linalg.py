# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Numerically careful covariance helpers shared by all filters.

Covariances are symmetrised after every update, and every factorisation goes through
:func:`checked_cholesky`, which raises :class:`CovarianceError` with a diagnostic message
(matrix name, asymmetry, smallest eigenvalue) instead of NumPy's bare ``LinAlgError``.
"""

from __future__ import annotations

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


#: Relative tolerance of :func:`as_noise_covariance` (asymmetry and negative eigenvalues are
#: measured relative to the largest absolute entry). Forming a covariance from products
#: (``G Qc Gᵀ``, ``Φ P Φᵀ``, a matrix exponential) perturbs it by a few ``k·ε ≈ 1e-14…1e-12``
#: relative; 1e-9 leaves ≥ 3 orders of margin for such round-off, while any modelling error
#: (a sign error, a mistyped entry) is O(1) relative and is rejected.
NOISE_COV_RTOL = 1e-9


def as_noise_covariance(m: ArrayLike, n: int, name: str) -> FloatArray:
    """Return a process/measurement noise covariance as a symmetric PSD ``(n, n)`` array.

    Checks shape and finiteness (:func:`as_square`), then symmetry and positive
    semi-definiteness with relative tolerance :data:`NOISE_COV_RTOL` (scale = largest absolute
    entry): ``max|M − Mᵀ| ≤ rtol·scale`` and ``λ_min((M + Mᵀ)/2) ≥ −rtol·scale``. A singular
    (e.g. zero) matrix is accepted. Returns the symmetrised matrix.

    Raises
    ------
    CovarianceError
        If ``m`` is asymmetric or indefinite beyond the tolerance, or non-finite.
    ValueError
        If the shape is wrong.
    """
    a = as_square(m, n, name)
    scale = float(np.max(np.abs(a))) if a.size else 0.0
    if scale == 0.0:
        return a
    asym = float(np.max(np.abs(a - a.T)))
    if asym > NOISE_COV_RTOL * scale:
        raise CovarianceError(
            f"{name} is not symmetric: max |M - Mᵀ| = {asym:.3e} > {NOISE_COV_RTOL:g} x "
            f"max |entry| ({scale:.3e})"
        )
    s = symmetrize(a)
    eig_min = float(np.min(np.linalg.eigvalsh(s)))
    if eig_min < -NOISE_COV_RTOL * scale:
        raise CovarianceError(
            f"{name} is not positive semi-definite: smallest eigenvalue {eig_min:.3e} "
            f"< -{NOISE_COV_RTOL:g} x max |entry| ({scale:.3e})"
        )
    return s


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
