"""Class-shape transformation (CST) airfoils and their least-squares fit.

[KULFAN-2008] eqs. 1, 4-9 (notation of the paper; ψ = x/c, ζ = z/c):

* ``ζ(ψ) = C(ψ) S(ψ) + ψ Δζ_TE``,
* class function ``C(ψ) = ψ^N1 (1 - ψ)^N2`` (N1 = 0.5, N2 = 1: round nose, sharp TE),
* shape function ``S(ψ) = Σ_{i=0}^{n} A_i K_{i,n} ψ^i (1 - ψ)^(n-i)``, ``K_{i,n} = n!/(i!(n-i)!)``
  (Bernstein polynomials of order n),
* for N1 = 0.5, N2 = 1: ``S(0) = sqrt(2 R_LE/c)`` and ``S(1) = tan β + Δζ_TE`` (β the boattail
  angle).

The upper and lower surfaces have independent weights (lower weights are negative for a
conventional section). The paper's eq. 2 typesets ξ_T where ζ_T is meant (see SOURCES.md).
Because ζ is linear in the weights, the fit to given coordinates is a linear least-squares
problem: exact data of a CST shape is recovered to rounding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import comb

import numpy as np

from aeroforge.airfoil.types import (
    NumericalError,
    SectionCoordinates,
    finite_array,
    given,
    require_finite,
    require_int,
    require_scalar,
    resolve_stations,
)

SOURCES = ("KULFAN-2008",)


def class_function(psi: np.ndarray | float, n1: float = 0.5, n2: float = 1.0) -> np.ndarray:
    """``ψ^N1 (1-ψ)^N2`` ([KULFAN-2008] eq. 4); 0^0 is taken as 1."""
    psi = np.atleast_1d(finite_array("psi", psi))
    require_scalar(n1=n1, n2=n2)
    n1, n2 = float(n1), float(n2)
    with np.errstate(divide="ignore", invalid="ignore"):
        a = np.where(psi == 0.0, 1.0 if n1 == 0.0 else 0.0, np.power(psi, n1))
        b = np.where(psi == 1.0, 1.0 if n2 == 0.0 else 0.0, np.power(1.0 - psi, n2))
    return a * b


def bernstein(psi: np.ndarray | float, order: int) -> np.ndarray:
    """``(len(psi), order+1)`` matrix of ``K_{i,n} ψ^i (1-ψ)^(n-i)`` ([KULFAN-2008] eq. 7)."""
    require_int(0, order=order)
    psi = np.atleast_1d(finite_array("psi", psi))
    i = np.arange(order + 1)
    k = np.array([comb(order, j) for j in i], dtype=float)
    return k * psi[:, None] ** i * (1.0 - psi[:, None]) ** (order - i)


def cst_basis(psi: np.ndarray | float, order: int, n1: float = 0.5, n2: float = 1.0) -> np.ndarray:
    """Design matrix ``C(ψ) B(ψ)``: ζ = basis @ weights + ψ Δζ_TE."""
    psi = np.atleast_1d(finite_array("psi", psi))
    return class_function(psi, n1, n2)[:, None] * bernstein(psi, order)


def cst_surface(
    psi: np.ndarray | float,
    weights: np.ndarray,
    te_offset: float = 0.0,
    n1: float = 0.5,
    n2: float = 1.0,
) -> np.ndarray:
    """``ζ(ψ) = C(ψ)S(ψ) + ψ Δζ_TE`` ([KULFAN-2008] eq. 1)."""
    w = finite_array("weights", weights)
    psi = np.atleast_1d(finite_array("psi", psi))
    require_scalar(te_offset=te_offset, n1=n1, n2=n2)
    if w.ndim != 1 or w.size == 0:
        raise ValueError("weights must be a non-empty sequence of numbers")
    te_offset = float(te_offset)
    return cst_basis(psi, w.size - 1, n1, n2) @ w + psi * te_offset


@dataclass(frozen=True)
class CSTAirfoil:
    """A two-surface CST airfoil.

    Attributes
    ----------
    upper, lower
        Bernstein weights A_i of each surface (same or different orders).
    te_upper, te_lower
        Δζ_TE of each surface (TE thickness = te_upper - te_lower).
    n1, n2
        Class-function exponents.
    """

    upper: tuple[float, ...]
    lower: tuple[float, ...]
    te_upper: float = 0.0
    te_lower: float = 0.0
    n1: float = 0.5
    n2: float = 1.0

    def __post_init__(self) -> None:
        require_finite(upper=self.upper, lower=self.lower)
        require_scalar(te_upper=self.te_upper, te_lower=self.te_lower, n1=self.n1, n2=self.n2)
        if np.ndim(self.upper) != 1 or np.ndim(self.lower) != 1:
            raise ValueError("upper and lower must be sequences of weights")
        if len(self.upper) == 0 or len(self.lower) == 0:
            raise ValueError("each surface needs at least one weight")
        if self.n1 < 0.0 or self.n2 < 0.0:
            raise ValueError("class-function exponents must be >= 0")

    @property
    def leading_edge_radius(self) -> tuple[float, float]:
        """``A_0^2/2`` of each surface (N1 = 0.5; [KULFAN-2008]: S(0) = sqrt(2 R_LE/c))."""
        if self.n1 != 0.5:
            raise ValueError("the LE-radius relation holds for N1 = 0.5")
        return 0.5 * self.upper[0] ** 2, 0.5 * self.lower[0] ** 2

    def surfaces(self, psi: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """Upper and lower ζ at chord stations ψ."""
        return (
            cst_surface(psi, np.array(self.upper), self.te_upper, self.n1, self.n2),
            cst_surface(psi, np.array(self.lower), self.te_lower, self.n1, self.n2),
        )

    def section(self, stations: np.ndarray | int = 100, name: str = "CST") -> SectionCoordinates:
        """Coordinates at the given stations (upper and lower share x)."""
        x = resolve_stations(stations)
        zu, zl = self.surfaces(x)
        return SectionCoordinates(
            name, x, np.column_stack([x, zu]), np.column_stack([x, zl]), sources=SOURCES
        )


@dataclass(frozen=True)
class FitResult:
    """Least-squares fit of a parametric surface."""

    parameters: np.ndarray
    residual_max: float
    residual_rms: float
    rank: int
    condition: float
    numerical_error: tuple[NumericalError, ...] = field(default=())


def fit_cst_surface(
    psi: np.ndarray,
    zeta: np.ndarray,
    order: int,
    *,
    te_offset: float | None = 0.0,
    n1: float = 0.5,
    n2: float = 1.0,
) -> FitResult:
    """Fit CST weights (and optionally Δζ_TE) to one surface by linear least squares.

    Parameters
    ----------
    psi, zeta
        Stations x/c and ordinates of one surface.
    order
        Bernstein order n (n + 1 weights).
    te_offset
        Fixed Δζ_TE, or ``None`` to fit it as an extra unknown (returned last).
    """
    psi = finite_array("psi", psi)
    zeta = finite_array("zeta", zeta)
    require_scalar(n1=n1, n2=n2, **given(te_offset=te_offset))
    require_int(0, order=order)
    basis = cst_basis(psi, order, n1, n2)
    rhs = zeta.copy()
    if te_offset is None:
        basis = np.column_stack([basis, psi])
    else:
        rhs = rhs - psi * te_offset
    sol, _, rank, sv = np.linalg.lstsq(basis, rhs, rcond=None)
    res = basis @ sol - rhs
    cond = float(sv[0] / sv[-1]) if sv[-1] > 0 else float("inf")
    return FitResult(
        parameters=sol,
        residual_max=float(np.max(np.abs(res))),
        residual_rms=float(np.sqrt(np.mean(res**2))),
        rank=int(rank),
        condition=cond,
        numerical_error=(
            NumericalError(
                "fit_residual_max",
                float(np.max(np.abs(res))),
                "c",
                "max |ζ_fit - ζ| at the fitted stations",
            ),
        ),
    )


def fit_cst(
    x: np.ndarray,
    upper: np.ndarray,
    lower: np.ndarray,
    order: int,
    *,
    fit_te: bool = False,
    n1: float = 0.5,
    n2: float = 1.0,
) -> tuple[CSTAirfoil, FitResult, FitResult]:
    """Fit a :class:`CSTAirfoil` to upper/lower ordinates given at stations ``x``.

    With ``fit_te=False`` the TE offsets are the ordinates at ``x = 1`` (which must be present).
    """
    x = finite_array("x", x)
    upper, lower = finite_array("upper", upper), finite_array("lower", lower)
    if x.ndim != 1 or x.size == 0:
        raise ValueError("x must be a non-empty sequence of stations")
    if fit_te:
        fu = fit_cst_surface(x, upper, order, te_offset=None, n1=n1, n2=n2)
        fl = fit_cst_surface(x, lower, order, te_offset=None, n1=n1, n2=n2)
        wu, tu = fu.parameters[:-1], float(fu.parameters[-1])
        wl, tl = fl.parameters[:-1], float(fl.parameters[-1])
    else:
        if x[-1] != 1.0:
            raise ValueError("x must end at 1 when the TE offsets are taken from the data")
        tu, tl = float(upper[-1]), float(lower[-1])
        fu = fit_cst_surface(x, upper, order, te_offset=tu, n1=n1, n2=n2)
        fl = fit_cst_surface(x, lower, order, te_offset=tl, n1=n1, n2=n2)
        wu, wl = fu.parameters, fl.parameters
    return CSTAirfoil(tuple(map(float, wu)), tuple(map(float, wl)), tu, tl, n1, n2), fu, fl
