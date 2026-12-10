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

import math
from dataclasses import dataclass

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


@dataclass(frozen=True)
class BoundedDiscretization:
    """Discrete model ``(Φ, Q_d)`` with an entrywise error declaration for ``Q_d``.

    ``atol = atol_rigorous + atol_estimated`` is what to pass to
    :func:`~aeroforge.estimation._linalg.check_noise_covariance`. The two parts are kept apart
    so that callers and reports can see how much of the declaration is proven.

    Attributes
    ----------
    phi, qd : (n, n) ndarray
        Identical to the unbounded function's result.
    atol : (n, n) ndarray
        Total declared entrywise error of ``qd``.
    atol_rigorous : (n, n) ndarray
        Part that is a rigorous rounding bound given its inputs.
    atol_estimated : (n, n) ndarray
        Part that is an **estimate, not a bound** (zero when there is none).
    method : str
        ``"van_loan"`` or ``"first_order"``.
    estimate : str
        What ``atol_estimated`` estimates and how (empty when there is no estimated part).
    excludes : str
        Error sources not covered by ``atol`` at all.
    """

    phi: FloatArray
    qd: FloatArray
    atol: FloatArray
    atol_rigorous: FloatArray
    atol_estimated: FloatArray
    method: str
    estimate: str
    excludes: str

    @property
    def is_rigorous(self) -> bool:
        """True iff no part of ``atol`` is an estimate."""
        return not self.estimate


_EXPM_CONDITIONING = ("bound", "exact")


def _norm2_upper(a: FloatArray) -> float:
    """An upper bound of ``‖A‖₂``: ``min(‖A‖_F, √(‖A‖₁‖A‖_∞))``."""
    return min(
        float(np.linalg.norm(a)),
        math.sqrt(float(np.linalg.norm(a, 1)) * float(np.linalg.norm(a, np.inf))),
    )


def _frechet_norm_bound(f_dt: FloatArray, w_dt: FloatArray) -> float:
    """Upper bound on the Frobenius operator norm of ``L(A, ·)`` at ``A = [[−FΔt, WΔt], [0, FᵀΔt]]``.

    ``L(A, E) = ∫₀¹ e^{A(1−s)} E e^{As} ds`` (differentiate ``Ẋ = (A + εE)X`` in ``ε``), so
    ``‖L‖ ≤ ∫₀¹ ‖e^{A(1−s)}‖₂ ‖e^{As}‖₂ ds``. With ``φ ≥ ‖FΔt‖₂`` and ``ω ≥ ‖WΔt‖₂``,
    ``e^{As} = [[e^{−FΔt s}, X(s)], [0, e^{FᵀΔt s}]]`` with ``X(s) = ∫₀ˢ e^{−FΔt(s−r)} WΔt
    e^{FᵀΔt r} dr``, so ``‖X(s)‖₂ ≤ s ω e^{φ s}`` and ``‖e^{As}‖₂ ≤ e^{φ s}(1 + s ω)`` (the
    2-norm of a block-triangular matrix is at most the larger diagonal-block norm plus the
    off-diagonal one). Integrating, ``‖L‖ ≤ e^{φ} (1 + ω + ω²/6)``.
    """
    phi_n, w_n = _norm2_upper(f_dt), _norm2_upper(w_dt)
    if phi_n > 700.0:
        raise ValueError(
            f"‖FΔt‖ ≈ {phi_n:.3g} is too large for the cheap expm error estimate; use "
            "expm_conditioning='exact'"
        )
    return math.exp(phi_n) * (1.0 + w_n + w_n * w_n / 6.0)


def van_loan_bounded(
    f: ArrayLike,
    qc: ArrayLike,
    dt: float,
    g: ArrayLike | None = None,
    expm_conditioning: str = "bound",
) -> BoundedDiscretization:
    """:func:`van_loan` plus an entrywise error declaration of ``Q_d`` to pass as ``atol``.

    ``Φ`` and ``Q_d`` are identical to :func:`van_loan`. ``atol = e_round + e_expm``:

    * ``e_round`` (``atol_rigorous``) is rigorous given the computed exponential blocks: the
      rounding of ``Q_d = sym(Φ · E₁₂)`` is ≤ ``γ_n |Φ||E₁₂|`` plus ``u|Q_d|`` for the
      symmetrisation (bound as in :func:`~aeroforge.estimation._linalg.congruence_bound`),
      doubled to cover the rounding of the bound itself.
    * ``e_expm`` (``atol_estimated``) is a first-order **estimate**, not a bound, of the error
      inherited from the matrix exponential, and is labelled so in the result
      (``estimate``). No rigorous floating-point error bound is available for
      ``scipy.linalg.expm`` (scaling and squaring with a Padé approximant: its truncation is
      backward stable in exact arithmetic, but no a-priori bound on its rounding errors is
      available to us; the algorithm is the one SciPy cites, Al-Mohy & Higham 2009). It
      assumes a relative backward perturbation ``δ = u + Δt‖E_W‖_F/‖M Δt‖_F`` of ``M Δt``
      (``E_W`` the rigorous rounding bound of ``W = G Qc Gᵀ``) and propagates it through the
      Fréchet derivative ``L``: ``‖ΔE‖_F ≈ ‖L‖ δ ‖M Δt‖_F``, which bounds every entry of
      ``ΔΦ`` and ``ΔE₁₂``, so ``|ΔQ_d|ᵢⱼ ≲ ‖ΔE‖_F (Σₗ|E₁₂|ₗⱼ + Σₗ|Φ|ᵢₗ)``.

    Parameters
    ----------
    f, qc, dt, g
        As for :func:`van_loan`.
    expm_conditioning : {"bound", "exact"}
        How ``‖L‖`` is obtained. ``"bound"`` (default; one norm, cheap enough per filter step)
        uses the upper bound ``‖L‖ ≤ e^{‖FΔt‖₂}(1 + ω + ω²/6)``, ``ω = ‖WΔt‖₂`` (derived in
        :func:`_frechet_norm_bound`), which is tight when ``‖M Δt‖ ≪ 1`` and pessimistic when
        it is large. ``"exact"`` uses the
        Frobenius condition number from ``scipy.linalg.expm_cond`` (``‖L‖ = κ‖E‖_F/‖M Δt‖_F``),
        whose cost grows as ``(2n)⁵``: for validation and set-up, not a per-step loop.
    """
    if expm_conditioning not in _EXPM_CONDITIONING:
        raise ValueError(f"expm_conditioning must be one of {_EXPM_CONDITIONING}")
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
        e_est = np.zeros_like(qd)
        label = ""
    else:
        if expm_conditioning == "exact":
            l_norm = float(sla.expm_cond(md)) * float(np.linalg.norm(e)) / norm_md
        else:
            l_norm = _frechet_norm_bound(f * dt, w * dt)
        delta = u + dt * float(np.linalg.norm(e_w)) / norm_md
        de = l_norm * delta * norm_md
        if not math.isfinite(de):
            raise ValueError("expm error estimate overflows; the model is badly scaled")
        e_expm = de * (
            np.sum(np.abs(e12), axis=0)[None, :] + np.sum(np.abs(phi), axis=1)[:, None]
        )
        # Q_d is symmetrised: its error is at most the larger of the two transposed estimates
        e_est = np.maximum(e_expm, e_expm.T)
        label = (
            "expm term: first-order estimate (assumed backward error δ, ‖L‖ via "
            f"{'an upper bound' if expm_conditioning == 'bound' else 'scipy.linalg.expm_cond'}"
            "), not a bound"
        )
    return BoundedDiscretization(
        phi=phi,
        qd=qd,
        atol=e_round + e_est,
        atol_rigorous=e_round,
        atol_estimated=e_est,
        method="van_loan",
        estimate=label,
        excludes="model error (F, G, Qc held constant over the step)",
    )


def first_order_bounded(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> BoundedDiscretization:
    """:func:`first_order` plus a rigorous rounding bound of ``Q_d = G Qc Gᵀ Δt``.

    ``atol = (1 + 2γ_2)·Δt·e_W + 2u·|Q_d|``, where ``e_W`` is :func:`congruence_bound` of
    ``G Qc Gᵀ`` (zero without ``G``) and the second term the rounding of the product with
    ``Δt``. It bounds the rounding only (``atol_estimated`` is zero, ``is_rigorous`` is true);
    the O(Δt²) truncation error of the first-order model is not included (``excludes``).
    """
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    w, e_w = _noise_input(n, qc, g)
    qd = w * dt
    e = (1.0 + 2.0 * gamma(2)) * dt * e_w + 2.0 * UNIT_ROUNDOFF * np.abs(qd)
    return BoundedDiscretization(
        phi=np.eye(n) + f * dt,
        qd=qd,
        atol=e,
        atol_rigorous=e,
        atol_estimated=np.zeros_like(qd),
        method="first_order",
        estimate="",
        excludes="O(Δt²) truncation of the first-order model; model error",
    )
