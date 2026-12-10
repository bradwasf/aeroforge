# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Unscented Kalman filter with the scaled unscented transform (additive noise).

Sigma points and weights (scaled unscented transform as parameterised by Wan & van der Merwe,
2000, eq. 15; see ``docs/modules/estimation.md`` for what was verified against the paper):

    λ        = α² (n + κ) − n
    χ₀       = x̄,   χᵢ = x̄ + (√((n+λ) P))ᵢ,   χᵢ₊ₙ = x̄ − (√((n+λ) P))ᵢ,   i = 1..n
    W₀^(m)   = λ / (n + λ)
    W₀^(c)   = λ / (n + λ) + (1 − α² + β)
    Wᵢ^(m,c) = 1 / (2 (n + λ))

where ``(√A)ᵢ`` is the i-th column of the lower Cholesky factor of ``A``. ``β = 2, κ = 0`` by
default; **α has no default** (DECISIONS D-035 addendum) and must be passed by the caller. The
weights satisfy ``Σ W^(m) = 1`` and reproduce the mean and covariance of the prior exactly;
``β = 2`` makes the fourth-order term exact for a Gaussian prior (shown analytically for
``y = x²`` in the tests).

Numerics (stable form; equal to the formulas above in exact arithmetic): with
``Aᵢ = 𝒴ᵢ − 𝒴₀`` and ``m = ȳ − 𝒴₀ = Σ_{i≥1} Wᵢ Aᵢ``,

    ȳ = 𝒴₀ + m,    P = Σ_{i≥1} Wᵢ Aᵢ Aᵢᵀ − s mᵀ − m sᵀ + (Σ W^(c)) m mᵀ,   s = Σ_{i≥1} Wᵢ Aᵢ,

with ``Σ W^(c) = 2 − α² + β`` in closed form (cross-covariances alike). Only the outer weights
``1/(2(n+λ))`` appear, so the central weight ``W₀ ≈ −1/α²`` no longer cancels against them.
Measured against exact rational arithmetic (validation/scripts/ukf_ut_roundoff.py, report
§14.3), the error at α = 1e-3 falls from 1.1e-11 to 2.2e-16 relative (``y = x²`` at mean 0) and
from 2.4e-14 to 2.3e-15 (range–bearing, σ = 10 m). What remains is inherent: sigma points spaced
``α√(n+κ)σ`` from a mean of size ``‖x‖`` carry ``u‖x‖`` absolute rounding, a relative
``u‖x‖/(ασ)`` (7.3e-6 against J P Jᵀ at α = 1e-3, σ = 1e-6 m, r = 200 m; 5e-9 at α = 1).

**α is required** (no default). The pre-registered study (report §14.4–14.5,
validation/scripts/ukf_alpha_study3.py; Bayesian design; α ∈ {1e-3, 1e-2, 0.1, 0.5, 1};
range–bearing at n = 4, 12, 40 and the UNGM benchmark of Arulampalam et al. 2002) found no α
that is consistent within its CI of the best on every benchmark, and the trade-off is large, so
no value is safe as a default. The evidence table and selection guidance are in
``docs/modules/estimation.md`` §1.4. In short:

* UNGM (n = 1): α = 1e-3 and 1e-2 diverge (time-averaged RMSE 1.1e6 and 1.4e4 against 7.8 at
  α = 1), and α = 0.1 reaches 99.
* Strong range–bearing at n = 40: α = 1 is the only consistent choice (ANEES/n 0.95, against
  6.9 at 1e-3), but its first-update RMSE is 2.6× the best (32.4 m against 12.3 m).
* Strong range–bearing at n = 4: every α is overconfident (time-averaged ANEES/n ≈ 2.8, first
  update ≈ 12), and α = 1 is slightly worse (2.85, 12.6).
* Mild and linear cases: all α within 1–2 % in RMSE.

The measurement update uses ``P⁺ = P⁻ − K S Kᵀ`` (there is no Joseph form for the UKF, since no
``H`` exists); the result is symmetrised and Cholesky-checked at the next sigma-point draw.
"""

from __future__ import annotations

import math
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

ALPHA_GUIDANCE = "docs/modules/estimation.md §1.4"
"""Where the evidence for choosing the UKF spread alpha is published (alpha has no default)."""

_ALPHA_REQUIRED = (
    "the UKF sigma-point spread alpha is required and has no default (DECISIONS D-035): no "
    "value was consistent on every benchmark, and the trade-off is large. Choose it for the "
    f"problem using the evidence table and selection guidance in {ALPHA_GUIDANCE}"
)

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
        Spread of the points about the mean, ``0 < α ≤ 1``. **Required, no default**: omitting
        it raises ``TypeError`` pointing to ``docs/modules/estimation.md`` §1.4, where the
        evidence table and selection guidance are published.
    beta : float
        Prior-distribution parameter; 2 is optimal for a Gaussian prior.
    kappa : float
        Secondary scaling parameter, usually 0.
    """

    n: int
    alpha: float | None = None  # required; None only so that omission gets a helpful error
    beta: float = 2.0
    kappa: float = 0.0

    def __post_init__(self) -> None:
        if self.n < 1:
            raise ValueError(f"n must be >= 1, got {self.n}")
        if self.alpha is None:
            raise TypeError(_ALPHA_REQUIRED)
        if not (0.0 < self.alpha <= 1.0):
            raise ValueError(f"alpha must be in (0, 1], got {self.alpha}")
        if self.n + self.lam <= 0.0:
            raise ValueError(f"n + lambda must be positive (n={self.n}, lambda={self.lam})")

    @property
    def _a(self) -> float:
        a = self.alpha
        if a is None:  # unreachable after __post_init__; keeps the type narrow
            raise TypeError(_ALPHA_REQUIRED)
        return a

    @property
    def lam(self) -> float:
        """``λ = α²(n + κ) − n``."""
        return self._a**2 * (self.n + self.kappa) - self.n

    @property
    def num_points(self) -> int:
        """``2n + 1``."""
        return 2 * self.n + 1

    def weights(self) -> tuple[FloatArray, FloatArray]:
        """Mean and covariance weights ``(W^(m), W^(c))``, each of length ``2n + 1``."""
        c = self._a**2 * (self.n + self.kappa)  # = n + λ, formed directly (no cancellation)
        wm = np.full(self.num_points, 0.5 / c)
        wc = wm.copy()
        wm[0] = self.lam / c
        wc[0] = self.lam / c + (1.0 - self._a**2 + self.beta)
        return wm, wc

    @property
    def wc_sum(self) -> float:
        """``Σ W^(c) = 2 − α² + β`` in closed form (``W₀^(c)`` itself is only accurate to
        ``u·|W₀^(c)| ≈ u/α²`` absolute, so summing the array would reintroduce that error)."""
        return (1.0 - self._a**2) + 1.0 + self.beta

    def sigma_points(self, x: FloatArray, p: FloatArray) -> FloatArray:
        """Sigma points as rows, shape ``(2n + 1, n)``."""
        lower = checked_cholesky(
            self._a**2 * (self.n + self.kappa) * p, "(n+λ)P in sigma-point generation"
        )
        pts = np.empty((self.num_points, self.n))
        pts[0] = x
        pts[1 : self.n + 1] = x + lower.T
        pts[self.n + 1 :] = x - lower.T
        return pts


def _weighted_mean(points: FloatArray, wm: FloatArray) -> FloatArray:
    """``𝒴₀ + Σ_{i≥1} Wᵢ (𝒴ᵢ − 𝒴₀)`` (equals ``Σ Wᵢ 𝒴ᵢ`` since ``Σ W = 1``)."""
    return points[0] + wm[1:] @ (points[1:] - points[0])


def _split(dev: FloatArray) -> tuple[FloatArray, FloatArray]:
    """``(Aᵢ = devᵢ − dev₀ for i ≥ 1, m = −dev₀)`` so that ``devᵢ = Aᵢ − m`` (``A₀ = 0``)."""
    return dev[1:] - dev[0], -dev[0]


def _weighted_outer(
    big_a: FloatArray,
    m_a: FloatArray,
    big_b: FloatArray,
    m_b: FloatArray,
    wc: FloatArray,
    wc_sum: float | None = None,
) -> FloatArray:
    """``Σᵢ Wᶜᵢ aᵢ bᵢᵀ`` for ``aᵢ = Aᵢ − m_a``, ``A₀ = 0`` (likewise b), without the big weight.

    Exactly, for any weights,

        Σᵢ Wᶜᵢ aᵢ bᵢᵀ = Σ_{i≥1} Wᶜᵢ Aᵢ Bᵢᵀ − s_a m_bᵀ − m_a s_bᵀ + (Σᵢ Wᶜᵢ) m_a m_bᵀ,
        s_a = Σ_{i≥1} Wᶜᵢ Aᵢ.

    Only the outer weights ``Wᶜᵢ = 1/(2(n+λ))`` (i ≥ 1) and ``Σ Wᶜ = 2 − α² + β`` appear, so the
    ``W₀ᶜ ≈ −1/α²`` term no longer cancels against the outer terms (module doc §1.4; measured in
    validation/scripts/ukf_ut_roundoff.py). ``Σ Wᶜ`` is ``wc_sum`` if given (the UKF passes the
    closed form ``2 − α² + β``), else the exactly rounded sum of ``wc`` (``math.fsum``).
    """
    w = wc[1:]
    s_a = w @ big_a
    s_b = w @ big_b
    swc = math.fsum(wc.tolist()) if wc_sum is None else wc_sum
    return (
        (big_a.T * w) @ big_b - np.outer(s_a, m_b) - np.outer(m_a, s_b) + swc * np.outer(m_a, m_b)
    )


def unscented_transform(
    points: FloatArray,
    wm: FloatArray,
    wc: FloatArray,
    noise_cov: FloatArray | None = None,
    mean_fn: MeanFn | None = None,
    residual: Residual | None = None,
    wc_sum: float | None = None,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Mean, covariance and deviations of transformed sigma points.

    Returns ``(mean, cov, dev)`` where ``dev[i] = residual(points[i], mean)``. The mean is
    ``𝒴₀ + Σ_{i≥1} Wᵐᵢ (𝒴ᵢ − 𝒴₀)`` and the covariance ``Σ Wᶜᵢ devᵢ devᵢᵀ`` is evaluated in the
    form of :func:`_weighted_outer` (equal in exact arithmetic; no large weights).
    """
    mean = mean_fn(points, wm) if mean_fn is not None else _weighted_mean(points, wm)
    if residual is None:
        dev = points - mean
        big_a, m_a = points[1:] - points[0], mean - points[0]  # one rounding each
    else:
        dev = np.array([residual(pt, mean) for pt in points])
        big_a, m_a = _split(dev)
    cov = _weighted_outer(big_a, m_a, big_a, m_a, wc, wc_sum)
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
        Sigma-point parameters. Give exactly one of ``points`` and ``alpha``.
    alpha : float, optional (keyword)
        Shorthand for ``points=MerweScaledSigmaPoints(n, alpha)`` (``β = 2, κ = 0``).

    α is required: there is no default (DECISIONS D-035). Passing neither ``points`` nor
    ``alpha`` raises ``TypeError`` pointing to ``docs/modules/estimation.md`` §1.4.
    """

    def __init__(
        self,
        x0: ArrayLike,
        p0: ArrayLike,
        points: MerweScaledSigmaPoints | None = None,
        *,
        alpha: float | None = None,
    ) -> None:
        if points is None and alpha is None:
            raise TypeError(_ALPHA_REQUIRED)
        if points is not None and alpha is not None:
            raise ValueError("give either points or alpha, not both")
        self.x = as_vector(x0, "x0")
        self.P = symmetrize(as_square(p0, self.x.size, "P0"))
        checked_cholesky(self.P, "P0")
        self.points = (
            points if points is not None else MerweScaledSigmaPoints(self.x.size, alpha=alpha)
        )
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
        self.x, self.P, _ = unscented_transform(
            prop, self._wm, self._wc, q, mean_fn, residual, self.points.wc_sum
        )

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
        zhat, s, dz = unscented_transform(
            zs, self._wm, self._wc, r, z_mean_fn, residual, self.points.wc_sum
        )
        if x_residual is None:
            dx = chi - self.x
        else:
            dx = np.array([x_residual(c, self.x) for c in chi])
        pxz = _weighted_outer(*_split(dx), *_split(dz), self._wc, self.points.wc_sum)
        k, lower = kalman_gain(pxz, s)
        y = residual(z, zhat) if residual is not None else z - zhat
        self.x = self.x + k @ y
        self.P = symmetrize(self.P - k @ s @ k.T)
        return UpdateResult(np.asarray(y, dtype=np.float64), s, k, nis_from_factor(y, lower))
