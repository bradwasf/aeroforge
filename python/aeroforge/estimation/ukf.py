# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Unscented Kalman filter with the scaled unscented transform (additive noise).

Sigma points and weights (scaled unscented transform as parameterised by Wan & van der Merwe,
2000, eq. 15; see ``docs/modules/estimation.md`` for what was verified against the paper):

    λ        = α² (n + κ) − n
    χ₀       = x̄,   χᵢ = x̄ + (√((n+λ) P))ᵢ,   χᵢ₊ₙ = x̄ − (√((n+λ) P))ᵢ,   i = 1..n
    W₀^(m)   = λ / (n + λ)
    W₀^(c)   = λ / (n + λ) + (1 − α² + β)
    Wᵢ^(m,c) = 1 / (2 (n + λ))

where ``(√A)ᵢ`` is the i-th column of the lower Cholesky factor of ``A``. Defaults
``α = 1, β = 2, κ = 0`` (chosen from measured consistency, see below). The weights satisfy ``Σ W^(m) = 1`` and reproduce the mean and
covariance of the prior exactly; ``β = 2`` makes the fourth-order term exact for a Gaussian
prior (shown analytically for ``y = x²`` in the tests).

Numerics: weighted means are accumulated relative to the central point,
``ȳ = 𝒴₀ + Σ Wᵢ^(m) (𝒴ᵢ − 𝒴₀)`` (identical in exact arithmetic because ``Σ W^(m) = 1``), which
avoids cancelling the large ``|W₀|`` ≈ 1/α² against the other weights.

Default α = 1 (not the commonly quoted 1e-3). Wan & van der Merwe (2000, §3) only say α is
"usually set to a small positive value (e.g., 1e-3)" and give no consistency evidence for it.
The independent re-check of PR #21 (validation/reports/estimation-verification.md §11,
validation/scripts/ukf_alpha_study.py; 2000 Monte Carlo runs per setting, common random numbers,
exact-moment oracle) measured first-update ANEES on a strongly nonlinear range–bearing case of
101 [61, 142] at α = 1e-3 versus 5.90 [5.61, 6.19] at α = 1 (oracle 3.97, band [3.85, 4.15]);
time-mean ANEES 17.2 vs 4.31; mildly nonlinear case 4.44 vs 4.06 (band [3.92, 4.20]); all α agree
with the KF on a linear case. Small α also gives W₀ = −999 999 and a 600× higher covariance
round-off floor. Trade-off: α = 1 has the larger RMS error at the first update of the strong case
(19.7 m vs 16.1 m) and the smaller one from step 5 on. The study used n = 4; re-check for large n.
The measurement update uses ``P⁺ = P⁻ − K S Kᵀ`` (there is no Joseph form for the UKF, since no
``H`` exists); the result is symmetrised and Cholesky-checked at the next sigma-point draw.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import (
    FloatArray,
    as_noise_covariance,
    as_square,
    as_vector,
    checked_cholesky,
    symmetrize,
)
from aeroforge.estimation.kf import UpdateResult, kalman_gain, nis_from_factor

Residual = Callable[[FloatArray, FloatArray], FloatArray]
MeanFn = Callable[[FloatArray, FloatArray], FloatArray]


@dataclass(frozen=True)
class MerweScaledSigmaPoints:
    """Scaled sigma-point set (Wan & van der Merwe, 2000) for an ``n``-dimensional state.

    Parameters
    ----------
    n : int
        State dimension.
    alpha : float
        Spread of the points about the mean, ``0 < α ≤ 1``. Default 1, chosen from measured
        filter consistency (module docstring); the often-quoted 1e-3 is available explicitly.
    beta : float
        Prior-distribution parameter; 2 is optimal for a Gaussian prior.
    kappa : float
        Secondary scaling parameter, usually 0.
    """

    n: int
    alpha: float = 1.0
    beta: float = 2.0
    kappa: float = 0.0

    def __post_init__(self) -> None:
        if self.n < 1:
            raise ValueError(f"n must be >= 1, got {self.n}")
        if not (0.0 < self.alpha <= 1.0):
            raise ValueError(f"alpha must be in (0, 1], got {self.alpha}")
        if self.n + self.lam <= 0.0:
            raise ValueError(f"n + lambda must be positive (n={self.n}, lambda={self.lam})")

    @property
    def lam(self) -> float:
        """``λ = α²(n + κ) − n``."""
        return self.alpha**2 * (self.n + self.kappa) - self.n

    @property
    def num_points(self) -> int:
        """``2n + 1``."""
        return 2 * self.n + 1

    def weights(self) -> tuple[FloatArray, FloatArray]:
        """Mean and covariance weights ``(W^(m), W^(c))``, each of length ``2n + 1``."""
        c = self.alpha**2 * (self.n + self.kappa)  # = n + λ, formed directly (no cancellation)
        wm = np.full(self.num_points, 0.5 / c)
        wc = wm.copy()
        wm[0] = self.lam / c
        wc[0] = self.lam / c + (1.0 - self.alpha**2 + self.beta)
        return wm, wc

    def sigma_points(self, x: FloatArray, p: FloatArray) -> FloatArray:
        """Sigma points as rows, shape ``(2n + 1, n)``."""
        lower = checked_cholesky(
            self.alpha**2 * (self.n + self.kappa) * p, "(n+λ)P in sigma-point generation"
        )
        pts = np.empty((self.num_points, self.n))
        pts[0] = x
        pts[1 : self.n + 1] = x + lower.T
        pts[self.n + 1 :] = x - lower.T
        return pts


def _weighted_mean(points: FloatArray, wm: FloatArray) -> FloatArray:
    """``𝒴₀ + Σ_{i≥1} Wᵢ (𝒴ᵢ − 𝒴₀)`` (equals ``Σ Wᵢ 𝒴ᵢ`` since ``Σ W = 1``)."""
    return points[0] + wm[1:] @ (points[1:] - points[0])


def unscented_transform(
    points: FloatArray,
    wm: FloatArray,
    wc: FloatArray,
    noise_cov: FloatArray | None = None,
    mean_fn: MeanFn | None = None,
    residual: Residual | None = None,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Mean, covariance and deviations of transformed sigma points.

    Returns ``(mean, cov, dev)`` where ``dev[i] = residual(points[i], mean)``.
    """
    mean = mean_fn(points, wm) if mean_fn is not None else _weighted_mean(points, wm)
    if residual is None:
        dev = points - mean
    else:
        dev = np.array([residual(pt, mean) for pt in points])
    cov = (dev.T * wc) @ dev
    if noise_cov is not None:
        cov = cov + noise_cov
    return mean, symmetrize(cov), dev


class UnscentedKalmanFilter:
    """Unscented Kalman filter for additive process and measurement noise.

    Parameters
    ----------
    x0 : (n,) array_like
        Initial state.
    p0 : (n, n) array_like
        Initial covariance (positive definite).
    points : MerweScaledSigmaPoints, optional
        Sigma-point parameters; defaults to ``α=1, β=2, κ=0``.
    """

    def __init__(
        self, x0: ArrayLike, p0: ArrayLike, points: MerweScaledSigmaPoints | None = None
    ) -> None:
        self.x = as_vector(x0, "x0")
        self.P = symmetrize(as_square(p0, self.x.size, "P0"))
        checked_cholesky(self.P, "P0")
        self.points = points if points is not None else MerweScaledSigmaPoints(self.x.size)
        if self.points.n != self.x.size:
            raise ValueError(f"sigma points built for n={self.points.n}, state has {self.x.size}")
        self._wm, self._wc = self.points.weights()

    @property
    def n(self) -> int:
        """State dimension."""
        return self.x.size

    def predict(
        self,
        f: Callable[..., ArrayLike],
        q: ArrayLike,
        u: ArrayLike | None = None,
        mean_fn: MeanFn | None = None,
        residual: Residual | None = None,
    ) -> None:
        """Time update: propagate sigma points through ``f(x[, u])`` and add ``Q``.

        ``mean_fn``/``residual`` allow states containing angles.
        """
        args = () if u is None else (u,)
        q = as_noise_covariance(q, self.n, "Q")
        chi = self.points.sigma_points(self.x, self.P)
        prop = np.array([np.asarray(f(c, *args), dtype=np.float64).reshape(-1) for c in chi])
        self.x, self.P, _ = unscented_transform(prop, self._wm, self._wc, q, mean_fn, residual)

    def update(
        self,
        z: ArrayLike,
        h: Callable[[FloatArray], ArrayLike],
        r: ArrayLike,
        residual: Residual | None = None,
        z_mean_fn: MeanFn | None = None,
        x_residual: Residual | None = None,
    ) -> UpdateResult:
        """Measurement update for ``z = h(x) + v``, ``v ~ N(0, R)``.

        Sigma points are redrawn from the current ``(x, P)``.
        """
        z = as_vector(z, "z")
        m = z.size
        r = as_noise_covariance(r, m, "R")
        chi = self.points.sigma_points(self.x, self.P)
        zs = np.array([np.asarray(h(c), dtype=np.float64).reshape(-1) for c in chi])
        zhat, s, dz = unscented_transform(zs, self._wm, self._wc, r, z_mean_fn, residual)
        if x_residual is None:
            dx = chi - self.x
        else:
            dx = np.array([x_residual(c, self.x) for c in chi])
        pxz = (dx.T * self._wc) @ dz
        k, lower = kalman_gain(pxz, s)
        y = residual(z, zhat) if residual is not None else z - zhat
        self.x = self.x + k @ y
        self.P = symmetrize(self.P - k @ s @ k.T)
        return UpdateResult(np.asarray(y, dtype=np.float64), s, k, nis_from_factor(y, lower))
