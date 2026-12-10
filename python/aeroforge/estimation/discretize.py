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

from aeroforge.estimation._linalg import (
    UNIT_ROUNDOFF,
    FloatArray,
    as_square,
    congruence,
    gamma,
    symmetrize,
)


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


def _noise_input(n: int, qc: ArrayLike, g: ArrayLike | None) -> tuple[FloatArray, FloatArray]:
    """``(W, bound)``: ``W = sym(G Qc Gᵀ)`` and its rigorous rounding bound (zero if no ``G``)."""
    if g is None:
        w = symmetrize(as_square(qc, n, "Qc"))
        return w, np.zeros((n, n))
    g = np.asarray(g, dtype=np.float64)
    if g.ndim != 2 or g.shape[0] != n:
        raise ValueError(f"G must have shape ({n}, m), got {g.shape}")
    return congruence(g, as_square(qc, g.shape[1], "Qc"))


def van_loan_bounded(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """:func:`van_loan` plus an entrywise error estimate of ``Q_d`` to pass as ``atol``.

    Returns ``(Φ, Q_d, e)`` with ``Φ`` and ``Q_d`` identical to :func:`van_loan` and
    ``e = e_round + e_expm``:

    * ``e_round`` is rigorous given the computed exponential blocks: the rounding of
      ``Q_d = sym(Φ · E₁₂)`` is ≤ ``γ_n |Φ||E₁₂|`` plus ``u|Q_d|`` for the symmetrisation
      (bound as in :func:`~aeroforge.estimation._linalg.congruence_bound`), doubled to cover
      the rounding of the bound itself.
    * ``e_expm`` is a first-order **estimate**, not a bound, of the error inherited from the
      matrix exponential. No rigorous floating-point error bound is available for
      ``scipy.linalg.expm`` (scaling and squaring with a Padé approximant: its truncation is
      backward stable in exact arithmetic, but no a-priori bound on its rounding errors is
      available to us; the algorithm is the one SciPy cites, Al-Mohy & Higham 2009). With the
      relative condition
      number ``κ`` of ``exp`` at ``M Δt`` in the Frobenius norm (``scipy.linalg.expm_cond``)
      and a relative backward perturbation ``δ = u + Δt‖E_W‖_F/‖M Δt‖_F`` (``E_W`` the rigorous
      rounding bound of ``W = G Qc Gᵀ``), ``‖ΔE‖_F ≈ κ δ ‖E‖_F`` bounds every entry of ``ΔΦ``
      and ``ΔE₁₂``, so ``|ΔQ_d|ᵢⱼ ≲ ‖ΔE‖_F (Σₗ|E₁₂|ₗⱼ + Σₗ|Φ|ᵢₗ)``.

    The cost of ``expm_cond`` grows as ``(2n)⁵``; use this for validation and set-up, not in
    a per-step loop of a large model.
    """
    if not (dt > 0.0 and np.isfinite(dt)):
        raise ValueError(f"dt must be positive and finite, got {dt}")
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    w, e_w = _noise_input(n, qc, g)
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = w
    m[n:, n:] = f.T
    md = m * dt
    e = sla.expm(md)
    phi = e[n:, n:].T
    e12 = e[:n, n:]
    qd = symmetrize(phi @ e12)
    u = UNIT_ROUNDOFF
    e_round = 2.0 * (gamma(n) * (np.abs(phi) @ np.abs(e12)) + u * np.abs(qd))
    norm_md = float(np.linalg.norm(md))
    if norm_md == 0.0:
        return phi, qd, e_round
    kappa = float(sla.expm_cond(md))
    delta = u + dt * float(np.linalg.norm(e_w)) / norm_md
    de = kappa * delta * float(np.linalg.norm(e))
    e_expm = de * (np.sum(np.abs(e12), axis=0)[None, :] + np.sum(np.abs(phi), axis=1)[:, None])
    # Q_d is symmetrised: its error is at most the larger of the two transposed estimates
    return phi, qd, e_round + np.maximum(e_expm, e_expm.T)


def first_order_bounded(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """:func:`first_order` plus a rigorous rounding bound ``e`` of ``Q_d = G Qc Gᵀ Δt``.

    ``e = (1 + 2γ_2)·Δt·e_W + 2u·|Q_d|``, where ``e_W`` is :func:`congruence_bound` of
    ``G Qc Gᵀ`` (zero without ``G``) and the second term the rounding of the product with
    ``Δt``. It bounds the rounding only; the O(Δt²) truncation error of the first-order model
    is not included.
    """
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    w, e_w = _noise_input(n, qc, g)
    qd = w * dt
    e = (1.0 + 2.0 * gamma(2)) * dt * e_w + 2.0 * UNIT_ROUNDOFF * np.abs(qd)
    return np.eye(n) + f * dt, qd, e
