# ruff: noqa: RUF002, RUF003  (mathematical notation in docstrings and comments is intentional)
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
import numbers
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import scipy.linalg as sla
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import (
    UNDERFLOW_UNIT,
    UNIT_ROUNDOFF,
    FloatArray,
    as_square,
    congruence,
    gamma,
    symmetrize,
)


def _check_dt(dt: float) -> float:
    """``Δt`` as a float, finite and ``> 0``, else ``ValueError`` (every public discretisation
    validates it: the error bounds are proven only for finite ``Δt > 0``).

    Only a **real number** is accepted (round 6, R6-D3/R6-N1): an instance of
    :class:`numbers.Real` (Python and NumPy integers and floats, ``Fraction``) or a
    :class:`~decimal.Decimal`, but not a ``bool``/``np.bool_``; a 0-d array counts as its
    element. Complex numbers (also NumPy's, whose ``float()`` would drop the imaginary part),
    strings, bytes-like objects and booleans are refused by type. A value too large for a float
    (``10**400``; ``float`` raises ``OverflowError``) is reported as ``ValueError`` (R5-D2)."""
    x0 = dt[()] if isinstance(dt, np.ndarray) and dt.ndim == 0 else dt
    real = isinstance(x0, (numbers.Real, Decimal)) and not isinstance(x0, (bool, np.bool_))
    if not real:
        raise ValueError(f"dt must be a positive finite real number, got {dt!r}")
    try:
        x = float(x0)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"dt must be a positive finite number, got {dt!r}") from None
    if not (x > 0.0 and math.isfinite(x)):
        raise ValueError(f"dt must be positive and finite, got {dt}")
    return x


#: Largest ``‖FΔt‖₁`` handed to ``scipy.linalg.expm`` (round 6, R6-D6). The relative condition
#: number of the matrix exponential at ``A`` is at least ``‖A‖₂`` (Van Loan 1977; Higham,
#: *Functions of Matrices*, 2008, §10.2), and the input ``fl(FΔt)`` already carries a relative
#: rounding ``u`` per entry, so beyond ``u·‖FΔt‖ ≈ 2⁻¹⁰`` (``‖FΔt‖₁ > 2⁴³ ≈ 8.8e12``) the rounding
#: of the input alone can change ``Φ`` by about 0.1 % relative. Far beyond it SciPy's ``expm``
#: was measured to run for minutes (``‖FΔt‖ ≈ 1e57``: 101 s) or to return a finite, wrong
#: ``Φ = −I`` (``‖FΔt‖ ≈ 1e100``; report §21). Such steps are refused before ``expm`` runs.
_EXPM_FDT_LIMIT = 2.0**43


def _expm_guard(what: str, dt: float, f_dt: FloatArray, md: FloatArray) -> None:
    """``ValueError`` before ``expm`` if ``M·Δt`` is not finite or ``‖FΔt‖₁`` exceeds
    :data:`_EXPM_FDT_LIMIT` (R6-D6)."""
    _finite_or_raise(what, dt, md)  # expm refuses an infinite argument with SciPy's message
    norm = float(np.linalg.norm(f_dt, 1)) if f_dt.size else 0.0
    if not norm <= _EXPM_FDT_LIMIT:
        raise ValueError(
            f"{what}: the result overflows or loses all accuracy at dt = {dt!r}: "
            f"‖F·dt‖₁ ≈ {norm:.3g} exceeds {_EXPM_FDT_LIMIT:.3g}, beyond which the rounding of "
            "F·dt alone can change Phi by more than about 0.1 %; the step is too large for "
            "this model"
        )


def _finite_or_raise(what: str, dt: float, *arrays: FloatArray) -> None:
    """``ValueError`` if any output is not finite (R5-D3): a finite ``Δt`` so large that
    ``Φ``, ``Q_d`` or the error bound overflows has no meaningful result."""
    if not all(np.all(np.isfinite(x)) for x in arrays):
        raise ValueError(
            f"{what}: the result overflows at dt = {dt!r} (non-finite Phi, Q_d or bound); "
            "the step is too large for this model"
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
    dt = _check_dt(dt)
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
    with np.errstate(over="ignore", invalid="ignore"):
        md = m * dt
        _expm_guard("van_loan", dt, f * dt, md)
        e = sla.expm(md)
        phi = e[n:, n:].T
        qd = symmetrize(phi @ e[:n, n:])
    _finite_or_raise("van_loan", dt, phi, qd)
    return phi, qd


def first_order(
    f: ArrayLike, qc: ArrayLike, dt: float, g: ArrayLike | None = None
) -> tuple[FloatArray, FloatArray]:
    """First-order approximation ``Φ ≈ I + F Δt``, ``Q_d ≈ G Qc Gᵀ Δt``.

    Local truncation error is O(Δt²) in ``Φ`` and O(Δt²) in ``Q_d``; provided for speed
    when ``‖F‖ Δt ≪ 1``. Use :func:`van_loan` when in doubt. ``Δt`` must be finite and
    ``> 0`` (``ValueError`` otherwise).
    """
    dt = _check_dt(dt)
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    if g is None:
        w = as_square(qc, n, "Qc")
    else:
        g = np.asarray(g, dtype=np.float64)
        w = g @ as_square(qc, g.shape[1], "Qc") @ g.T
    with np.errstate(over="ignore", invalid="ignore"):
        phi, qd = np.eye(n) + f * dt, symmetrize(w) * dt
    _finite_or_raise("first_order", dt, phi, qd)
    return phi, qd


def _noise_input(n: int, qc: ArrayLike, g: ArrayLike | None) -> tuple[FloatArray, FloatArray]:
    """``(W, bound)``: ``W = sym(G Qc Gᵀ)`` and its rigorous rounding bound.

    Without ``G`` the bound is zero if ``Qc`` is exactly symmetric (``½(a + a) = a`` exactly
    barring overflow) and ``2(u|W| + η)`` otherwise (one rounded sum, one halving).
    """
    if g is None:
        q = as_square(qc, n, "Qc")
        w = symmetrize(q)
        if np.array_equal(q, q.T):
            return w, np.zeros((n, n))
        return w, 2.0 * (UNIT_ROUNDOFF * np.abs(w) + UNDERFLOW_UNIT)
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

    * ``e_round`` (``atol_rigorous``) is a rigorous bound on ``|Q̂_d − sym(Φ̂ Ê₁₂)|``, the
      rounding of ``Q̂_d = fl(½ fl(Ĉ + Ĉᵀ))``, ``Ĉ = fl(Φ̂ Ê₁₂)``, relative to the exact
      symmetrised product of the computed blocks:

          e_round = 2(γ_n · max(B, Bᵀ) + u|Q̂_d|) + 2(n + 2)η,   B = fl(|Φ̂||Ê₁₂|),

      with ``max`` entrywise and ``η = 2⁻¹⁰⁷⁴`` (:data:`UNDERFLOW_UNIT`). *Proof.* Model:
      every scalar operation (multiply, add, fused multiply–add) is correctly rounded to
      nearest with gradual underflow, so ``fl(x op y) = (x op y)(1 + δ) + ε`` with
      ``|δ| ≤ u``, ``|ε| ≤ η/2`` (half the subnormal spacing, ``ε ≠ 0`` only for a subnormal
      result, ``δ = 0`` then); a sum whose exact value is subnormal is exact, because both
      operands are multiples of ``η``. (1) An inner product of length ``n`` in any order then
      satisfies ``|fl(Σ xₖyₖ) − Σ xₖyₖ| ≤ γ_n Σ|xₖyₖ| + (1 + γ_n) n η/2`` (the relative part as
      in :func:`~aeroforge.estimation._linalg.congruence_bound`; each of the ≤ n absolute
      ``ε`` is carried through the later relative roundings), so
      ``|Ĉ − C| ≤ γ_n B* + 0.51 n η`` with ``C = Φ̂ Ê₁₂``, ``B* = |Φ̂||Ê₁₂|``. (2) The
      symmetrisation adds one relative rounding of the sum and at most ``η/2`` for the halving,
      so ``|Q̂ᵢⱼ − (Cᵢⱼ + Cⱼᵢ)/2| ≤ ½γ_n(B*ᵢⱼ + B*ⱼᵢ) + u|Q̂ᵢⱼ|(1 + 2u) + (0.51n + 1)η ≤
      γ_n max(B*, B*ᵀ)ᵢⱼ + …`` — the transposed term is why ``max(B, Bᵀ)`` is needed
      (``½(Bᵢⱼ + Bⱼᵢ)`` is not bounded by a multiple of ``Bᵢⱼ`` alone). (3) The computed
      ``B`` satisfies ``B* ≤ (B + 0.51nη)/(1 − γ_n)``; the factor 2 covers this, the ``2u``
      against ``u(1 + 2u)``, and the relative rounding of evaluating ``e_round`` (≤ 5
      operations). The ``η`` term is doubled because, added to a normal-range value, it may be
      absorbed by rounding; that happens only when the rest is ≥ ``2⁻¹⁰²²``, where the factor
      2 margin (≥ ``γ_n·2⁻¹⁰²²`` ≫ ``nη``) covers it. Checked against exact rationals, including
      subnormal inputs, in the tests.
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
    dt = _check_dt(dt)
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    w, e_w = _noise_input(n, qc, g)
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = w
    m[n:, n:] = f.T
    # overflow at a huge Δt is detected and reported as ValueError below, not as a warning
    with np.errstate(over="ignore", invalid="ignore"):
        md = m * dt
        _expm_guard("van_loan_bounded", dt, f * dt, md)
        norm_md = float(np.linalg.norm(md))
        # the cheap estimate's range check does not need expm: run it first (R6-D6)
        l_bound = (
            _frechet_norm_bound(f * dt, w * dt)
            if expm_conditioning == "bound" and norm_md != 0.0
            else None
        )
        e = sla.expm(md)
        phi = e[n:, n:].T
        e12 = e[:n, n:]
        # expm_cond needs a finite exponential; refuse an overflowing one first (R6-D2)
        _finite_or_raise("van_loan_bounded", dt, phi, e12)
        qd = symmetrize(phi @ e12)
        u = UNIT_ROUNDOFF
        b = np.abs(phi) @ np.abs(e12)
        e_round = 2.0 * (gamma(n) * np.maximum(b, b.T) + u * np.abs(qd)) + 2.0 * (n + 2) * UNDERFLOW_UNIT
        if norm_md == 0.0:
            e_est = np.zeros_like(qd)
            label = ""
        else:
            if l_bound is None:
                try:
                    l_norm = float(sla.expm_cond(md)) * float(np.linalg.norm(e)) / norm_md
                except (OverflowError, ValueError):  # SciPy's own overflow paths (R6-D2)
                    l_norm = math.inf
            else:
                l_norm = l_bound
            delta = u + dt * float(np.linalg.norm(e_w)) / norm_md
            de = l_norm * delta * norm_md
            if not math.isfinite(de):
                raise ValueError(
                    "van_loan_bounded: the expm error estimate overflows at dt = "
                    f"{dt!r}; the model is badly scaled or the step is too large"
                )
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
        atol = e_round + e_est
    _finite_or_raise("van_loan_bounded", dt, phi, qd, e_round, e_est)
    if not np.all(np.isfinite(atol)):
        # R6-D1: both parts are finite but their sum rounds past the largest double. The
        # rigorous part is kept whole (e_round ≤ the largest double); only the non-rigorous
        # estimate is truncated, and the label says so.
        atol = np.minimum(atol, np.finfo(np.float64).max)
        label += "; atol saturated at the largest double (estimate truncated)"
    return BoundedDiscretization(
        phi=phi,
        qd=qd,
        atol=atol,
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

    ``atol = (1 + 4γ_3)·Δt·e_W + 2u·|Q_d| + 4η`` bounds ``|Q̂_d − W* Δt|``, where ``W*`` is the
    exact ``G Qc Gᵀ`` (``e_W`` its :func:`congruence_bound`; without ``G``, ``W* = Qc``:
    ``e_W = 0`` when ``Qc`` is exactly symmetric, since then ``sym(Qc) = Qc`` exactly, else
    ``2(u|W| + η)`` for the rounded symmetrisation). *Proof*, in the model of
    :func:`van_loan_bounded`: ``Q̂_d = fl(Ŵ Δt) = ŴΔt(1 + δ) + ε``, ``|ε| ≤ η/2``, so
    ``|Q̂_d − W*Δt| ≤ Δt e_W + u|ŴΔt| + η/2`` and ``u|ŴΔt| ≤ u(|Q̂_d| + η/2)(1 + 2u)``. The
    factors ``4γ_3`` and 2 cover the relative rounding of evaluating ``atol`` (≤ 5 operations)
    and the absolute ≤ ``η/2`` lost by each of its multiplications if it underflows; ``4η``
    covers ``ε`` and is large enough to survive absorption as in :func:`van_loan_bounded`.
    Example: ``Qc = [[3η]]``, ``Δt = 0.5`` gives ``Q̂_d = 2η`` against ``1.5η`` exactly, inside
    ``atol = 4η``. It bounds the rounding only (``atol_estimated`` is zero, ``is_rigorous`` is
    true); the O(Δt²) truncation error of the first-order model is not included (``excludes``).
    The proof needs ``Δt`` finite and ``> 0``; anything else raises ``ValueError`` (a negative
    or NaN ``Δt`` would otherwise give a negative or NaN "rigorous" ``atol``, R4-D3), and so
    does a ``Δt`` for which ``Φ``, ``Q_d`` or ``atol`` overflows (R5-D3).
    """
    dt = _check_dt(dt)
    f = np.asarray(f, dtype=np.float64)
    n = f.shape[0]
    f = as_square(f, n, "F")
    w, e_w = _noise_input(n, qc, g)
    with np.errstate(over="ignore", invalid="ignore"):
        qd = w * dt
        e = (1.0 + 4.0 * gamma(3)) * dt * e_w + 2.0 * UNIT_ROUNDOFF * np.abs(qd) + 4.0 * UNDERFLOW_UNIT
        phi = np.eye(n) + f * dt
    # a finite but huge Δt can overflow Φ, Q_d or the bound: never report is_rigorous with an
    # infinite atol (R5-D3)
    _finite_or_raise("first_order_bounded", dt, phi, qd, e)
    return BoundedDiscretization(
        phi=phi,
        qd=qd,
        atol=e,
        atol_rigorous=e,
        atol_estimated=np.zeros_like(qd),
        method="first_order",
        estimate="",
        excludes="O(Δt²) truncation of the first-order model; model error",
    )
