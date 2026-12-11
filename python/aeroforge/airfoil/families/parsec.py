"""PARSEC surfaces, as given by a secondary source.

**Source status.** The original definition (H. Sobieczky, "Parametric Airfoils and Wings", Notes
on Numerical Fluid Mechanics 68, Vieweg 1999, doi:10.1007/978-3-322-89952-1_4) is paywalled and
was not read. Everything here follows [GREY-CONSTANTINE-2017] (arXiv:1702.02909v1): eq. 8
(p. 8) and Appendix A (pp. 33-34).

* Each surface is ``s(l) = Σ_{j=1}^{6} a_j l^(j-1/2)`` (eq. 8), with its own coefficients.
* The six coefficients solve ``M a = p`` (Appendix A) built from six constraints:
  ``s(l_int)`` (crest ordinate at the interior point l_int), ``s(1)`` (TE ordinate),
  ``s'(l_int) = 0`` (crest), ``s'(1)`` (TE slope), ``s''(l_int)`` (crest curvature) and
  ``a_1 = ±sqrt(2 ε)`` with ε the leading-edge radius (+ upper, - lower; App. A proof).

The source's Table 1 lists eleven airfoil-level parameters (domain and shape coordinates of each
crest, TE offset/"shape coord.", TE half-thickness, wedge angle and half-angle, two "inflection"
(curvature) values, LE radius), but it does **not** state how the TE offset, half-thickness and
the two angles enter ``s(1)`` and ``s'(1)`` of each surface, nor the angle units. This module
therefore takes the per-surface TE ordinate and TE slope directly and does not provide an
eleven-parameter mapping (no formula is invented; to be added when the primary source is read).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aeroforge.airfoil.types import (
    SectionCoordinates,
    finite_array,
    require_finite,
    require_int,
    require_scalar,
    resolve_stations,
)

SOURCES = ("GREY-CONSTANTINE-2017",)
_EXP = np.arange(1, 7) - 0.5  # j - 1/2


def basis(x: np.ndarray | float, derivative: int = 0) -> np.ndarray:
    """``(len(x), 6)`` matrix of ``d^k/dx^k x^(j-1/2)``, j = 1..6."""
    x = np.atleast_1d(finite_array("x", x))
    require_int(0, derivative=derivative)
    coef = np.ones(6)
    e = _EXP.copy()
    for _ in range(derivative):
        coef = coef * e
        e = e - 1.0
    with np.errstate(divide="ignore"):
        return coef * np.power(x[:, None], e)


@dataclass(frozen=True)
class ParsecSurface:
    """One PARSEC surface by its six constraints ([GREY-CONSTANTINE-2017] App. A).

    Attributes
    ----------
    x_crest, z_crest, curvature_crest
        Interior point l_int, ``s(l_int)`` and ``s''(l_int)`` (``s'(l_int) = 0``).
    z_te, slope_te
        ``s(1)`` and ``s'(1)``.
    le_radius
        ε > 0; ``a_1 = +sqrt(2ε)`` for an upper and ``-sqrt(2ε)`` for a lower surface.
    upper
        Surface side (sign of ``a_1``).
    """

    x_crest: float
    z_crest: float
    curvature_crest: float
    z_te: float
    slope_te: float
    le_radius: float
    upper: bool = True

    def __post_init__(self) -> None:
        require_scalar(
            x_crest=self.x_crest,
            z_crest=self.z_crest,
            curvature_crest=self.curvature_crest,
            z_te=self.z_te,
            slope_te=self.slope_te,
            le_radius=self.le_radius,
        )

    def coefficients(self) -> np.ndarray:
        """Solve ``M a = p`` (App. A row order: s(l_int), s(1), s'(l_int), s'(1), s''(l_int), a_1)."""
        if not (0.0 < self.x_crest < 1.0):
            raise ValueError("x_crest must be in (0, 1)")
        if self.le_radius < 0.0:
            raise ValueError("le_radius must be >= 0")
        xi = self.x_crest
        m = np.vstack(
            [
                basis(xi)[0],
                basis(1.0)[0],
                basis(xi, 1)[0],
                basis(1.0, 1)[0],
                basis(xi, 2)[0],
                np.eye(6)[0],
            ]
        )
        sign = 1.0 if self.upper else -1.0
        p = np.array(
            [
                self.z_crest,
                self.z_te,
                0.0,
                self.slope_te,
                self.curvature_crest,
                sign * np.sqrt(2.0 * self.le_radius),
            ]
        )
        with np.errstate(over="ignore", invalid="ignore"):
            a = np.linalg.solve(m, p)
        if not np.all(np.isfinite(a)):
            raise ValueError(
                "PARSEC coefficients overflow for these parameters (x_crest = "
                f"{self.x_crest:g}, z_crest = {self.z_crest:g}, curvature_crest = "
                f"{self.curvature_crest:g}, z_te = {self.z_te:g}, slope_te = {self.slope_te:g}, "
                f"le_radius = {self.le_radius:g}); see the schema bounds (VD-14)"
            )
        return a

    def __call__(self, x: np.ndarray | float, derivative: int = 0) -> np.ndarray:
        """Surface ordinate (or derivative) at x; ``ValueError`` if any value is not finite."""
        xs = np.atleast_1d(finite_array("x", x))
        with np.errstate(over="ignore", invalid="ignore"):
            out = basis(xs, derivative) @ self.coefficients()
        # derivatives of x^(1/2) are infinite at x = 0 by definition; only ordinates must be finite
        check = out if derivative == 0 else out[xs > 0.0]
        if not np.all(np.isfinite(check)):
            raise ValueError(
                "PARSEC surface ordinates overflow for these parameters; see the schema bounds "
                "(VD-14)"
            )
        return out


@dataclass(frozen=True)
class ParsecAirfoil:
    """Upper and lower PARSEC surfaces (independent coefficient vectors, eq. 8)."""

    upper: ParsecSurface
    lower: ParsecSurface

    def __post_init__(self) -> None:
        if not self.upper.upper or self.lower.upper:
            raise ValueError("upper must have upper=True and lower upper=False")

    def section(self, stations: np.ndarray | int = 100, name: str = "PARSEC") -> SectionCoordinates:
        x = resolve_stations(stations)
        return SectionCoordinates(
            name,
            x,
            np.column_stack([x, self.upper(x)]),
            np.column_stack([x, self.lower(x)]),
            sources=SOURCES,
        )


def recover_parameters(coefficients: np.ndarray, *, upper: bool = True) -> ParsecSurface:
    """Recover the six constraints from coefficients (crest = interior zero of s').

    The crest is the root of ``s'`` in (0, 1) nearest to the maximum of ``|s|`` on a grid.
    """
    from scipy.optimize import brentq

    a = np.asarray(coefficients, dtype=float)

    def ds(x: float) -> float:
        return float(basis(x, 1)[0] @ a)

    grid = np.linspace(1e-4, 1.0 - 1e-4, 4001)
    vals = basis(grid) @ a
    k = int(np.argmax(np.abs(vals)))
    lo, hi = grid[max(k - 1, 0)], grid[min(k + 1, grid.size - 1)]
    xc = brentq(ds, lo, hi, xtol=1e-15)
    return ParsecSurface(
        x_crest=float(xc),
        z_crest=float(basis(xc)[0] @ a),
        curvature_crest=float(basis(xc, 2)[0] @ a),
        z_te=float(basis(1.0)[0] @ a),
        slope_te=float(basis(1.0, 1)[0] @ a),
        le_radius=float(a[0] ** 2 / 2.0),
        upper=upper,
    )


def fit_parsec_surface(x: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, float]:
    """Linear least-squares fit of the six coefficients to one surface; returns (a, max residual)."""
    require_finite(x=x, z=z)
    b = basis(np.asarray(x, dtype=float))
    a, *_ = np.linalg.lstsq(b, np.asarray(z, dtype=float), rcond=None)
    return a, float(np.max(np.abs(b @ a - z)))
