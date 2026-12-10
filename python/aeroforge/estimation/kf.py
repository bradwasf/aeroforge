# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Linear Kalman filter with Joseph-form covariance update.

Model (discrete time):

    x_{k+1} = F x_k + B u_k + w_k,   w_k ~ N(0, Q)
    z_k     = H x_k + v_k,           v_k ~ N(0, R)

Predict:  ``x⁻ = F x + B u``, ``P⁻ = F P Fᵀ + Q``.
Update:   ``y = z − H x⁻``, ``S = H P⁻ Hᵀ + R``, ``K = P⁻ Hᵀ S⁻¹``, ``x⁺ = x⁻ + K y``,
          ``P⁺ = (I − K H) P⁻ (I − K H)ᵀ + K R Kᵀ``   (Joseph form).

The Joseph form is algebraically equal to ``(I − K H) P⁻`` for the optimal gain but is a sum of
two positive-semidefinite terms, so it stays symmetric positive semidefinite under round-off and
remains valid for any (sub-optimal) gain. ``S⁻¹`` is never formed: the gain is obtained from a
Cholesky solve, and a non-positive-definite ``S`` raises :class:`CovarianceError`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.linalg as sla
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import (
    FloatArray,
    as_noise_covariance,
    as_square,
    as_vector,
    checked_cholesky,
    symmetrize,
)


@dataclass(frozen=True)
class UpdateResult:
    """Diagnostics of one measurement update (shared by KF, EKF, UKF and the GNSS/INS filter).

    Attributes
    ----------
    innovation : (m,) ndarray
        ``y = z − ẑ`` in measurement units.
    s : (m, m) ndarray
        Innovation covariance.
    gain : (n, m) ndarray
        Kalman gain.
    nis : float
        Normalised innovation squared ``yᵀ S⁻¹ y`` (χ² with m dof under a consistent filter).
    accepted : bool
        ``False`` if an innovation gate rejected the measurement (only
        :class:`~aeroforge.estimation.ins.GnssInsEskf` gates); the state and covariance were
        then left unchanged and ``gain`` is the zero matrix (the correction actually applied).
    threshold : float or None
        Gate threshold on the NIS that was applied (``inf`` if gating is disabled), or ``None``
        for filters without a gate.
    """

    innovation: FloatArray
    s: FloatArray
    gain: FloatArray
    nis: float
    accepted: bool = True
    threshold: float | None = None


def kalman_gain(p_xz: FloatArray, s: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Gain ``K = P_xz S⁻¹`` via a checked Cholesky factor of ``S``.

    Returns ``(K, L)`` with ``L`` the lower Cholesky factor of ``S`` (reused for the NIS).
    """
    lower = checked_cholesky(s, "innovation covariance S")
    k = sla.cho_solve((lower, True), p_xz.T).T
    return k, lower


def nis_from_factor(y: FloatArray, lower: FloatArray) -> float:
    """``yᵀ S⁻¹ y`` given the lower Cholesky factor of ``S``."""
    w = sla.solve_triangular(lower, y, lower=True)
    return float(w @ w)


def joseph_update(p: FloatArray, k: FloatArray, h: FloatArray, r: FloatArray) -> FloatArray:
    """Joseph-form update ``(I − K H) P (I − K H)ᵀ + K R Kᵀ`` (symmetrised)."""
    a = np.eye(p.shape[0]) - k @ h
    return symmetrize(a @ p @ a.T + k @ r @ k.T)


class KalmanFilter:
    """Linear Kalman filter.

    Parameters
    ----------
    x0 : (n,) array_like
        Initial state estimate.
    p0 : (n, n) array_like
        Initial estimation-error covariance (must be positive definite).
    """

    def __init__(self, x0: ArrayLike, p0: ArrayLike) -> None:
        self.x = as_vector(x0, "x0")
        n = self.x.size
        self.P = symmetrize(as_square(p0, n, "P0"))
        checked_cholesky(self.P, "P0")

    @property
    def n(self) -> int:
        """State dimension."""
        return self.x.size

    def predict(
        self,
        f: ArrayLike,
        q: ArrayLike,
        b: ArrayLike | None = None,
        u: ArrayLike | None = None,
    ) -> None:
        """Time update ``x ← F x + B u``, ``P ← F P Fᵀ + Q``."""
        f = as_square(f, self.n, "F")
        q = as_noise_covariance(q, self.n, "Q")
        x = f @ self.x
        if b is not None and u is not None:
            x = x + np.asarray(b, dtype=np.float64) @ as_vector(u, "u")
        self.x = x
        self.P = symmetrize(f @ self.P @ f.T + q)

    def update(self, z: ArrayLike, h: ArrayLike, r: ArrayLike) -> UpdateResult:
        """Measurement update with ``z = H x + v``, ``v ~ N(0, R)`` (Joseph form)."""
        z = as_vector(z, "z")
        m = z.size
        h = np.asarray(h, dtype=np.float64).reshape(m, self.n)
        r = as_noise_covariance(r, m, "R")
        y = z - h @ self.x
        pht = self.P @ h.T
        s = symmetrize(h @ pht + r)
        k, lower = kalman_gain(pht, s)
        self.x = self.x + k @ y
        self.P = joseph_update(self.P, k, h, r)
        return UpdateResult(y, s, k, nis_from_factor(y, lower))
