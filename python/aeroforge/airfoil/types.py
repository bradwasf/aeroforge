"""Result types shared by the airfoil generators.

Coordinates are in chord units (x/c, y/c): leading edge at (0, 0), trailing-edge station at
x/c = 1, y up on the upper surface (docs/design/airfoil-workspace.md §2.1). ``SectionCoordinates``
mirrors the field layout of ``aeroforge.geometry.airfoil.AirfoilSection`` (feat/geometry, PR #27)
so the two can be merged when that branch lands.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

NOSE_REGION = 0.05
"""Generating stations below this x/c form the "nose region" of design §2.5, where x need not be
monotone on a surface (a cambered nose wraps round the leading edge)."""


@dataclass(frozen=True)
class NumericalError:
    """A numerical-error estimate attached to a generated result (DECISIONS D-015 item 3a).

    Attributes
    ----------
    quantity
        What the estimate applies to, e.g. ``"ordinate"`` or ``"thickness_ratio"``.
    value
        Size of the estimate in ``unit``.
    unit
        ``"c"`` for chord fractions, ``"1"`` for dimensionless ratios, ``"rad"`` for angles.
    method
        How it was obtained (one sentence).
    """

    quantity: str
    value: float
    unit: str
    method: str


@dataclass(frozen=True)
class SectionCoordinates:
    """An airfoil section sampled at shared stations of the generating abscissa.

    ``upper[i]`` and ``lower[i]`` belong to ``stations[i]``, the abscissa at which thickness and
    camber were evaluated (for cambered NACA sections the surface points lie on the normal to the
    mean line, so ``upper[i, 0] != stations[i]`` in general).

    Attributes
    ----------
    name
        Designation or description.
    stations
        Generating abscissae x/c, ascending, starting at 0 and ending at 1.
    upper, lower
        ``(n, 2)`` arrays of (x/c, y/c), leading edge to trailing edge.
    numerical_error
        D-015 numerical-error estimates of the generation step.
    sources
        SOURCES.md keys of the equations used.
    warnings
        Validity-domain notes (never silent).
    """

    name: str
    stations: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    numerical_error: tuple[NumericalError, ...] = field(default=())
    sources: tuple[str, ...] = field(default=())
    warnings: tuple[str, ...] = field(default=())

    @property
    def te_gap(self) -> float:
        """Distance between the upper and lower trailing-edge points (chord units)."""
        return float(np.hypot(*(self.upper[-1] - self.lower[-1])))

    def selig(self) -> np.ndarray:
        """Coordinates in Selig order (TE upper → LE → TE lower), the LE point once."""
        return np.vstack([self.upper[::-1], self.lower[1:]])


def require_finite(**values: float | Iterable[float] | None) -> None:
    """Raise ``ValueError`` naming the first parameter that is NaN or infinite.

    Scalars and iterables of numbers are accepted; ``None`` (an omitted optional) is skipped.
    Every generator entry point calls this on its numeric inputs (verification VD-03).
    """
    for name, value in values.items():
        if value is None:
            continue
        arr = np.asarray(value, dtype=float)
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name} must be finite (got {value!r})")


def resolve_stations(stations: np.ndarray | int) -> np.ndarray:
    """Generating stations: ``n`` cosine intervals, or an explicit ascending array from 0 to 1."""
    if isinstance(stations, (int, np.integer)):
        return cosine_stations(int(stations))
    x = np.asarray(stations, dtype=float)
    if (
        x.ndim != 1
        or x.size < 3
        or not np.all(np.isfinite(x))
        or x[0] != 0.0
        or x[-1] != 1.0
        or np.any(np.diff(x) <= 0.0)
    ):
        raise ValueError("stations must be finite, ascending from 0 to 1, with at least 3 values")
    return x


def monotonicity_warnings(
    stations: np.ndarray, upper: np.ndarray, lower: np.ndarray
) -> tuple[str, ...]:
    """Warnings for surfaces whose x is not strictly increasing beyond the nose region.

    Design §2.5 requires x to be monotonic on each surface beyond the nose region
    (stations >= :data:`NOSE_REGION`). Normal combination of thickness and camber can violate
    this for extreme parameters ([NASA-TM4741] p. 9: such profiles "are geometrically
    discontinuous and aerodynamically useless"); the geometry is returned as defined, with a
    warning that states the largest reversal (verification VD-06).
    """
    sel = np.asarray(stations) >= NOSE_REGION
    out: list[str] = []
    for side, pts in (("upper", upper), ("lower", lower)):
        x = pts[sel, 0]
        if x.size < 2:
            continue
        back = x[:-1] - x[1:]
        if np.any(back >= 0.0):
            i = int(np.argmax(back))
            out.append(
                f"{side} surface x is not monotonic beyond the nose region: x/c decreases by "
                f"{back[i]:.3g} after x/c = {x[i]:.6f} (max x/c on the surface {x.max():.6f}); "
                "design §2.5, NASA TM-4741 p. 9"
            )
    return tuple(out)


def cosine_stations(n: int) -> np.ndarray:
    """``n + 1`` cosine-spaced stations on [0, 1] (dense at both ends).

    Parameters
    ----------
    n
        Number of intervals, ``n >= 2``.
    """
    if n < 2:
        raise ValueError("need at least 2 intervals")
    return 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, n + 1)))


def combine_normal(
    x: np.ndarray, yt: np.ndarray, yc: np.ndarray, dyc: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Lay a thickness distribution off normal to a mean line.

    ``x_u = x - y_t sin δ``, ``y_u = y_c + y_t cos δ``, ``x_l = x + y_t sin δ``,
    ``y_l = y_c - y_t cos δ`` with ``tan δ = dy_c/dx`` ([NACA-R824] eqs. 1-4 p. 4;
    [NASA-TMX3069] p. 5; [NASA-TM4741] p. 9).

    Returns
    -------
    upper, lower
        ``(n, 2)`` arrays.
    """
    delta = np.arctan(dyc)
    s, c = np.sin(delta), np.cos(delta)
    upper = np.column_stack([x - yt * s, yc + yt * c])
    lower = np.column_stack([x + yt * s, yc - yt * c])
    return upper, lower
