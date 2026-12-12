"""B-spline airfoil surfaces and their least-squares fit.

[SAMAREH-1999] eqs. 5-6 (p. 337): a curve ``R(u) = Σ_i P_i N_{i,p}(u)`` with B-spline basis
functions ``N_{i,p}`` of degree p on a knot vector (NURBS add weights; not needed here). Each
surface is the graph ``z(x)`` of a clamped (open-uniform) B-spline in ``u = sqrt(x/c)``. The
square-root parameter makes a round leading edge representable by a polynomial in u (``z ~ a u``
near the nose, as ``sqrt(x)`` in the NACA forms); this choice is AeroForge's, stated here. The
basis is evaluated with SciPy's :class:`scipy.interpolate.BSpline` (de Boor recursion).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.interpolate import BSpline

from aeroforge.airfoil.types import (
    SectionCoordinates,
    finite_array,
    require_finite,
    require_int,
    resolve_stations,
)

SOURCES = ("SAMAREH-1999",)


def clamped_knots(n_control: int, degree: int) -> np.ndarray:
    """Open-uniform knot vector on [0, 1]: ``degree + 1`` repeated end knots."""
    require_int(1, n_control=n_control, degree=degree)
    if n_control <= degree:
        raise ValueError("need more control points than the degree")
    inner = np.linspace(0.0, 1.0, n_control - degree + 1)
    return np.concatenate([np.zeros(degree), inner, np.ones(degree)])


def basis_matrix(u: np.ndarray | float, n_control: int, degree: int = 3) -> np.ndarray:
    """``(len(u), n_control)`` matrix of ``N_{i,p}(u)``."""
    u = np.atleast_1d(finite_array("u", u))
    t = clamped_knots(n_control, degree)
    return BSpline.design_matrix(u, t, degree).toarray()


@dataclass(frozen=True)
class BSplineSurface:
    """One surface ``z(x) = Σ P_i N_{i,p}(sqrt(x))``."""

    control: tuple[float, ...]
    degree: int = 3

    def __post_init__(self) -> None:
        c = finite_array("control", self.control)
        require_int(1, degree=self.degree)
        if c.ndim != 1:
            raise ValueError("control must be a sequence of ordinates")
        # VD-21: stored as floats, so Decimal/Fraction ordinates behave exactly like their float
        object.__setattr__(self, "control", tuple(c.tolist()))
        object.__setattr__(self, "degree", int(self.degree))
        if len(self.control) <= self.degree:
            raise ValueError("need more control points than the degree")

    def spline(self) -> BSpline:
        c = np.asarray(self.control, dtype=float)
        return BSpline(clamped_knots(c.size, self.degree), c, self.degree)

    def __call__(self, x: np.ndarray | float) -> np.ndarray:
        x = np.atleast_1d(finite_array("x", x))
        return self.spline()(np.sqrt(x))


@dataclass(frozen=True)
class BSplineAirfoil:
    upper: BSplineSurface
    lower: BSplineSurface

    def section(
        self, stations: np.ndarray | int = 100, name: str = "B-spline"
    ) -> SectionCoordinates:
        x = resolve_stations(stations)
        return SectionCoordinates(
            name,
            x,
            np.column_stack([x, self.upper(x)]),
            np.column_stack([x, self.lower(x)]),
            sources=SOURCES,
        )


def fit_bspline_surface(
    x: np.ndarray, z: np.ndarray, n_control: int, degree: int = 3
) -> tuple[BSplineSurface, float]:
    """Least-squares control ordinates for one surface; returns (surface, max residual)."""
    require_finite(x=x, z=z)
    require_int(1, n_control=n_control, degree=degree)
    b = basis_matrix(np.sqrt(np.asarray(x, dtype=float)), n_control, degree)
    c, *_ = np.linalg.lstsq(b, np.asarray(z, dtype=float), rcond=None)
    return BSplineSurface(tuple(map(float, c)), degree), float(np.max(np.abs(b @ c - z)))
