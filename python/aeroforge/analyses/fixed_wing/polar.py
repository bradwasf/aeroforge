"""Parabolic drag polar and its least-squares fit from aerodynamic results.

Model: ``C_D = C_D0 + K (C_L − C_L,minD)²`` (``C_L,minD = 0`` gives the symmetric polar). The fit
is linear least squares of ``C_D = a + b C_L + c C_L²`` with ``K = c``, ``C_L,minD = −b/(2c)``,
``C_D0 = a − b²/(4c)`` (algebraic identity). Valid only inside the fitted ``C_L`` range, below
stall and below drag-divergence Mach; outside it, results carry warnings.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

__all__ = ["ParabolicPolar", "fit_parabolic_polar"]


@dataclass(frozen=True)
class ParabolicPolar:
    """``C_D = cd0 + k (C_L − cl_min_drag)²``; ``cl_range`` is the fitted validity range."""

    cd0: float
    k: float
    cl_min_drag: float = 0.0
    cl_range: tuple[float, float] = (-math.inf, math.inf)
    rms_residual: float = 0.0
    warnings: tuple[str, ...] = field(default_factory=tuple)
    cd0_se: float | None = None
    """Least-squares standard error of ``cd0`` (delta method); None for an exact fit."""
    k_se: float | None = None

    def __post_init__(self) -> None:
        if not (self.cd0 > 0 and self.k > 0):
            raise ValueError(f"polar needs cd0 > 0 and k > 0 (got {self.cd0}, {self.k})")

    def cd(self, cl: float | np.ndarray) -> float | np.ndarray:
        return self.cd0 + self.k * (np.asarray(cl) - self.cl_min_drag) ** 2

    def in_range(self, cl: float) -> bool:
        return self.cl_range[0] <= cl <= self.cl_range[1]

    @property
    def max_lift_to_drag(self) -> float:
        """Analytic ``(L/D)max`` and its ``C_L`` for the offset polar.

        ``d(C_L/C_D)/dC_L = 0`` ⇒ ``C_L*² = cd0/k + cl_min_drag²``.
        """
        cl = self.cl_max_ld
        return float(cl / self.cd(cl))

    @property
    def cl_max_ld(self) -> float:
        return math.sqrt(self.cd0 / self.k + self.cl_min_drag**2)


def fit_parabolic_polar(
    cl: Sequence[float], cd: Sequence[float], *, symmetric: bool = False
) -> ParabolicPolar:
    """Least-squares parabolic polar from ``(C_L, C_D)`` samples (e.g. an aero sweep below stall).

    Parameters
    ----------
    cl, cd : sequence of float
        Lift and drag coefficients [-], same length ≥ 3 (≥ 2 if ``symmetric``).
    symmetric : bool
        Force ``C_L,minD = 0`` (fit ``C_D = C_D0 + K C_L²``).
    """
    x = np.asarray(cl, float)
    y = np.asarray(cd, float)
    if x.shape != y.shape or x.ndim != 1:
        raise ValueError("cl and cd must be 1-D and the same length")
    nmin = 2 if symmetric else 3
    if x.size < nmin:
        raise ValueError(f"need at least {nmin} samples")
    if symmetric:
        a_mat = np.column_stack([np.ones_like(x), x**2])
        coef, *_ = np.linalg.lstsq(a_mat, y, rcond=None)
        cd0, k, clm = float(coef[0]), float(coef[1]), 0.0
        grads = (np.array([1.0, 0.0]), np.array([0.0, 1.0]))
    else:
        a_mat = np.column_stack([np.ones_like(x), x, x**2])
        coef, *_ = np.linalg.lstsq(a_mat, y, rcond=None)
        a, b, c = (float(v) for v in coef)
        if c <= 0:
            raise ValueError("fitted K ≤ 0: data are not a drag bucket (check stall / range)")
        k, clm = c, -b / (2 * c)
        cd0 = a - b * b / (4 * c)
        grads = (np.array([1.0, -b / (2 * c), b * b / (4 * c * c)]), np.array([0.0, 0.0, 1.0]))
    # coefficient covariance σ²(AᵀA)⁻¹, σ² = SSR/(n − p); delta method for cd0 and k
    dof = x.size - a_mat.shape[1]
    se: list[float | None] = [None, None]
    if dof > 0:
        r = y - a_mat @ coef
        cov = float(r @ r) / dof * np.linalg.inv(a_mat.T @ a_mat)
        se = [float(np.sqrt(max(g @ cov @ g, 0.0))) for g in grads]
    resid = y - (cd0 + k * (x - clm) ** 2)
    rms = float(np.sqrt(np.mean(resid**2)))
    warnings: list[str] = []
    rel = rms / float(np.mean(np.abs(y)))
    if rel > 0.02:
        warnings.append(
            f"parabolic fit RMS residual is {100 * rel:.1f}% of mean C_D: polar is not parabolic "
            "over the sampled range (narrow the C_L range or use the tabulated data)"
        )
    return ParabolicPolar(
        cd0, k, clm, (float(x.min()), float(x.max())), rms, tuple(warnings), se[0], se[1]
    )
