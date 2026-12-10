# ruff: noqa: RUF002  (mathematical notation in docstrings is intentional)
"""Continuous → discrete conversion of linear stochastic models.

For ``ẋ = F x + G w`` with ``w`` zero-mean white noise of power spectral density ``Qc``
(``E[w(t) w(s)ᵀ] = Qc δ(t − s)``), the exact discrete model over a step ``Δt`` (``F``, ``G``,
``Qc`` constant over the step) is ``x_{k+1} = Φ x_k + w_k`` with

    Φ   = exp(F Δt)
    Q_d = ∫₀^Δt exp(F s) G Qc Gᵀ exp(Fᵀ s) ds .

Both are obtained from one matrix exponential (Van Loan, 1978): with ``W = G Qc Gᵀ``,

    M = [[−F, W], [0, Fᵀ]] Δt ,   exp(M) = [[·, Φ⁻¹ Q_d], [0, Φᵀ]] ,

so ``Φ = (exp(M)₂₂)ᵀ`` and ``Q_d = Φ · exp(M)₁₂``. The block identity is derived in
``docs/modules/estimation.md`` and verified in the tests against direct quadrature of the
integral (``scipy.integrate.quad_vec``) and against the closed form for a double integrator.
"""

from __future__ import annotations

import numpy as np
import scipy.linalg as sla
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import FloatArray, as_square, symmetrize


def van_loan(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray]:
    """Exact discretisation ``(Φ, Q_d)`` of ``ẋ = F x + G w``, ``E[w wᵀ] = Qc δ``.

    Parameters
    ----------
    f : (n, n) array_like
        Continuous system matrix ``F`` (units 1/s).
    qc : (m, m) array_like
        Power spectral density of ``w`` (units of ``w``² · s). With ``g=None`` it is the
        ``(n, n)`` state-noise density ``G Qc Gᵀ``.
    dt : float
        Step ``Δt`` (s), ``> 0``.
    g : (n, m) array_like, optional
        Noise input matrix; identity if omitted.

    Returns
    -------
    phi : (n, n) ndarray
        State transition matrix ``exp(F Δt)``.
    qd : (n, n) ndarray
        Discrete process-noise covariance (symmetric).
    """
    if not (dt > 0.0 and np.isfinite(dt)):
        raise ValueError(f"dt must be positive and finite, got {dt}")
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    if g is None:
        w = as_square(qc, n, "Qc")
    else:
        g = np.asarray(g, dtype=np.float64)
        if g.ndim != 2 or g.shape[0] != n:
            raise ValueError(f"G must have shape ({n}, m), got {g.shape}")
        w = g @ as_square(qc, g.shape[1], "Qc") @ g.T
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = symmetrize(w)
    m[n:, n:] = f.T
    e = sla.expm(m * dt)
    phi = e[n:, n:].T
    qd = symmetrize(phi @ e[:n, n:])
    return phi, qd


def first_order(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray]:
    """First-order approximation ``Φ ≈ I + F Δt``, ``Q_d ≈ G Qc Gᵀ Δt``.

    Local truncation error is O(Δt²) in ``Φ`` and O(Δt²) in ``Q_d``; provided for speed
    when ``‖F‖ Δt ≪ 1``. Use :func:`van_loan` when in doubt.
    """
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    if g is None:
        w = as_square(qc, n, "Qc")
    else:
        g = np.asarray(g, dtype=np.float64)
        w = g @ as_square(qc, g.shape[1], "Qc") @ g.T
    return np.eye(n) + f * dt, symmetrize(w) * dt
