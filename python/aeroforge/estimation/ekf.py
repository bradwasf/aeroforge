"""Extended Kalman filter with user Jacobians or a finite-difference fallback.

Model (additive noise):

    x_{k+1} = f(x_k, u_k) + w_k,   w_k ~ N(0, Q)
    z_k     = h(x_k) + v_k,        v_k ~ N(0, R)

Predict:  ``x⁻ = f(x, u)``, ``P⁻ = F P Fᵀ + Q`` with ``F = ∂f/∂x`` at the prior estimate.
Update:   ``H = ∂h/∂x`` at ``x⁻``; then the Joseph-form linear update with ``y = z ⊖ h(x⁻)``,
where ``⊖`` is an optional user residual (e.g. angle wrapping).

When no Jacobian is supplied it is computed by central differences
(:func:`numerical_jacobian`), whose truncation error is O(δ²)·‖f'''‖ and round-off error
O(ε‖f‖/δ); the step ``δ_j = ε^{1/3} · max(1, |x_j|)`` balances the two.
"""

from __future__ import annotations

from collections.abc import Callable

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
from aeroforge.estimation.kf import UpdateResult, joseph_update, kalman_gain, nis_from_factor

StateFn = Callable[..., ArrayLike]
Residual = Callable[[FloatArray, FloatArray], FloatArray]

_FD_STEP = float(np.finfo(float).eps ** (1.0 / 3.0))


def numerical_jacobian(fun: Callable[[FloatArray], ArrayLike], x: ArrayLike) -> FloatArray:
    """Central-difference Jacobian ``∂fun/∂x`` (shape ``(m, n)``).

    Step ``δ_j = ε^{1/3} max(1, |x_j|)`` with ``ε`` the float64 machine epsilon.
    """
    x = as_vector(x, "x")
    f0 = np.asarray(fun(x), dtype=np.float64).reshape(-1)
    jac = np.empty((f0.size, x.size))
    for j in range(x.size):
        d = _FD_STEP * max(1.0, abs(x[j]))
        xp = x.copy()
        xm = x.copy()
        xp[j] += d
        xm[j] -= d
        d_actual = xp[j] - xm[j]  # exact representable step
        fp = np.asarray(fun(xp), dtype=np.float64).reshape(-1)
        fm = np.asarray(fun(xm), dtype=np.float64).reshape(-1)
        jac[:, j] = (fp - fm) / d_actual
    return jac


class ExtendedKalmanFilter:
    """Extended Kalman filter (additive Gaussian noise).

    Parameters
    ----------
    x0 : (n,) array_like
        Initial state estimate.
    p0 : (n, n) array_like
        Initial covariance (positive definite).
    """

    def __init__(self, x0: ArrayLike, p0: ArrayLike) -> None:
        self.x = as_vector(x0, "x0")
        self.P = symmetrize(as_square(p0, self.x.size, "P0"))
        checked_cholesky(self.P, "P0")

    @property
    def n(self) -> int:
        """State dimension."""
        return self.x.size

    def predict(
        self,
        f: StateFn,
        q: ArrayLike,
        jac: Callable[..., ArrayLike] | None = None,
        u: ArrayLike | None = None,
    ) -> None:
        """Time update.

        Parameters
        ----------
        f : callable
            ``f(x)`` or, if ``u`` is given, ``f(x, u)``; returns the next state.
        q : (n, n) array_like
            Discrete process-noise covariance.
        jac : callable, optional
            ``jac(x[, u])`` returning ``∂f/∂x``; central differences if omitted.
        u : array_like, optional
            Known input passed through to ``f`` and ``jac``.
        """
        args = () if u is None else (u,)
        q = as_noise_covariance(q, self.n, "Q")
        if jac is None:
            fx = numerical_jacobian(lambda x: f(x, *args), self.x)
        else:
            fx = as_square(jac(self.x, *args), self.n, "F")
        self.x = as_vector(f(self.x, *args), "f(x)")
        self.P = symmetrize(fx @ self.P @ fx.T + q)

    def update(
        self,
        z: ArrayLike,
        h: StateFn,
        r: ArrayLike,
        jac: Callable[[FloatArray], ArrayLike] | None = None,
        residual: Residual | None = None,
    ) -> UpdateResult:
        """Measurement update for ``z = h(x) + v``, ``v ~ N(0, R)``.

        ``residual(z, h(x))`` defaults to subtraction; supply one for angles.
        """
        z = as_vector(z, "z")
        m = z.size
        r = as_noise_covariance(r, m, "R")
        hx = np.asarray(jac(self.x) if jac is not None else numerical_jacobian(h, self.x))
        hx = hx.reshape(m, self.n)
        zhat = as_vector(h(self.x), "h(x)")
        y = residual(z, zhat) if residual is not None else z - zhat
        pht = self.P @ hx.T
        s = symmetrize(hx @ pht + r)
        k, lower = kalman_gain(pht, s)
        self.x = self.x + k @ y
        self.P = joseph_update(self.P, k, hx, r)
        return UpdateResult(np.asarray(y, dtype=np.float64), s, k, nis_from_factor(y, lower))
