"""Camber-line slope of an AeroSandbox airfoil at arbitrary chord stations (#118).

The vortex-lattice method needs the camber slope at each panel's ¾-chord collocation point:
for the collocation-slope panel normal (``camber_normals = "collocation"`` of ``asb.vlm``) and
for the estimate of the panel-mean rule's error (``lattice_diagnostics``). AeroSandbox's
``Airfoil.local_camber`` is the mean of the two surfaces linearly interpolated in x
(``np.interp`` over the ordinates), so its derivative is piecewise constant and a central
difference on it is not a slope estimate: with h = 1e-6 on NACA 2412 it gave first-panel
rotations of +1.6° / −29.8° / −55.5° at 32 / 64 / 96 chordwise panels (#118).

Each source gives the camber line z(x) and its slope; with collocation-slope normals the
lattice is meshed on the same z(x) (:func:`smooth_camber_airfoil`), so that every panel's
normal and its own geometry describe one curve. On AeroSandbox's piecewise-linear camber a
sparse coordinate set leaves panels tilted up to 30° against the smooth slope near the
leading edge (Eppler 387, 56 TM-4062 points, 128 chordwise panels), and CL then drifted by
0.5–0.8 % per doubling instead of converging.

Two sources, chosen per airfoil:

* ``"naca4_mean_line"``: an airfoil whose coordinates are exactly AeroSandbox's own 4-digit
  generator output for its name (``get_NACA_coordinates``, as ``asb.Airfoil("naca2412")``
  builds them) uses the generator's analytic mean line, the definition the coordinates were
  built from (and the one AVL's ``NACA`` keyword uses). z = m/p² (2px − x²) for x ≤ p,
  m/(1 − p)² ((1 − 2p) + 2px − x²) beyond; dz/dx = 2m/p² (p − x), 2m/(1 − p)² (p − x);
  p = 0 is taken as 0.5, as the generator does.
* ``"ordinate_spline"``: any other airfoil uses the camber AeroSandbox meshes, the mean of the
  two surfaces at equal x, with each surface interpolated by a cubic spline instead of
  linearly. The spline parameter is t = √((x − x_LE)/(x_TE − x_LE)), in which a round
  leading edge (y ∝ √(x − x_LE)) is smooth and the trailing edge regular;
  dz/dx = (dz/dt) / (2 (x_TE − x_LE) t). Each surface must
  be single-valued in x (strictly increasing from its leading-edge point after exact
  repeats are dropped); otherwise the slope is undefined and ``SolverInputError`` is raised.
  The midpoint camber is a different curve from a mean line built normal to the camber
  (NACA): near a round leading edge its slope differs and can grow like (x − x_LE)^−½,
  which the collocation points sample only on the first panel.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np

from aeroforge.solvers.base import SolverInputError

__all__ = [
    "SLOPE_SOURCES",
    "CamberLine",
    "camber_line",
    "camber_slope",
    "meshed_camber_line",
    "naca4_mean_line",
    "naca4_mean_line_slope",
    "smooth_camber_airfoil",
]

SLOPE_SOURCES = ("naca4_mean_line", "ordinate_spline")

_NACA4 = re.compile(r"^naca(\d)(\d)(\d\d)$")

SlopeFn = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True)
class CamberLine:
    """Camber z(x) and slope dz/dx (chord 1, x/c) of one airfoil, and their source."""

    z: SlopeFn
    slope: SlopeFn
    source: str


def naca4_mean_line(m: float, p: float, x: np.ndarray) -> np.ndarray:
    """z of the NACA 4-digit mean line (max camber ``m`` at ``p``; chord 1)."""
    x = np.asarray(x, dtype=float)
    if m == 0.0:
        return np.zeros_like(x)
    p = 0.5 if p == 0.0 else p
    return np.where(
        x <= p,
        m / p**2 * (2.0 * p * x - x**2),
        m / (1.0 - p) ** 2 * ((1.0 - 2.0 * p) + 2.0 * p * x - x**2),
    )


def naca4_mean_line_slope(m: float, p: float, x: np.ndarray) -> np.ndarray:
    """dz/dx of the NACA 4-digit mean line (max camber ``m``, its position ``p``; chord 1)."""
    x = np.asarray(x, dtype=float)
    if m == 0.0:
        return np.zeros_like(x)
    p = 0.5 if p == 0.0 else p
    return np.where(x <= p, 2.0 * m / p**2 * (p - x), 2.0 * m / (1.0 - p) ** 2 * (p - x))


@lru_cache(maxsize=64)
def _naca4_generator_coordinates(name: str) -> np.ndarray | None:
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates

    try:
        return np.asarray(get_NACA_coordinates(name=name), dtype=float)
    except (ValueError, NotImplementedError):
        return None


#: Name suffix of a section mirrored about its chord line by the translation
#: (``translate``: ``Airfoil.scale(1, −1)`` for a surface built toward −y).
FLIPPED_SUFFIX = "~flipped"


def _naca4_params(af: Any) -> tuple[float, float] | None:
    """(m, p) when ``af`` holds exactly AeroSandbox's generated 4-digit coordinates for its
    name; ``None`` otherwise (renamed, repanelled, blended or user coordinates). A section the
    translation mirrored about its chord line (name ``<name>~flipped``, coordinates exactly the
    generator's with y negated and the order reversed, as ``Airfoil.scale(1, −1)`` makes them)
    is the mirror image of that NACA section, whose mean line is the negated one: (−m, p)."""
    name = str(getattr(af, "name", "") or "").lower().strip()
    sign = 1.0
    if name.endswith(FLIPPED_SUFFIX):
        name, sign = name[: -len(FLIPPED_SUFFIX)], -1.0
    mt = _NACA4.match(name)
    if mt is None:
        return None
    ref = _naca4_generator_coordinates(name)
    if ref is None:
        return None
    if sign < 0.0:
        ref = (ref * np.array([1.0, -1.0]))[::-1]
    coords = np.asarray(af.coordinates, dtype=float)
    if ref.shape != coords.shape or not np.array_equal(ref, coords):
        return None
    return sign * int(mt.group(1)) / 100.0, int(mt.group(2)) / 10.0


def _surface(xy: np.ndarray, which: str, label: str) -> np.ndarray:
    """One surface, leading edge to trailing edge, exact repeats dropped; must be strictly
    increasing in x."""
    keep = np.ones(len(xy), dtype=bool)
    keep[1:] = np.any(np.diff(xy, axis=0) != 0.0, axis=1)
    xy = xy[keep]
    if len(xy) < 3 or not np.all(np.diff(xy[:, 0]) > 0.0):
        raise SolverInputError(
            f"airfoil {label!r}: the {which} surface is not single-valued in x (x must increase "
            "strictly from the leading-edge point, the minimum-x point, to the trailing edge), "
            "so its camber slope is undefined"
        )
    return xy


def _ordinate_spline(af: Any) -> CamberLine:
    from scipy.interpolate import CubicSpline

    xy = np.asarray(af.coordinates, dtype=float)
    if xy.ndim != 2 or xy.shape[1] != 2 or not np.all(np.isfinite(xy)):
        raise SolverInputError(f"airfoil {af.name!r}: coordinates must be finite N × 2")
    le = int(np.argmin(xy[:, 0]))
    up = _surface(xy[: le + 1][::-1], "upper", af.name)
    lo = _surface(xy[le:], "lower", af.name)
    x0 = float(xy[le, 0])
    x1 = float(max(up[-1, 0], lo[-1, 0]))
    span = x1 - x0

    def param(x: np.ndarray) -> np.ndarray:
        return np.sqrt(np.clip((np.asarray(x, dtype=float) - x0) / span, 0.0, 1.0))

    su = CubicSpline(param(up[:, 0]), up[:, 1])
    sl = CubicSpline(param(lo[:, 0]), lo[:, 1])

    def z(x: np.ndarray) -> np.ndarray:
        t = param(x)  # clamped to the chord, as np.interp in Airfoil.local_camber
        return 0.5 * (su(t) + sl(t))

    def slope(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        if np.any(x <= x0) or np.any(x >= x1):
            raise SolverInputError(
                f"airfoil {af.name!r}: camber slope requested outside its chord ({x0:g}, {x1:g})"
            )
        t = param(x)
        return 0.5 * (su(t, 1) + sl(t, 1)) / (2.0 * span * t)

    return CamberLine(z, slope, "ordinate_spline")


def camber_line(af: Any) -> CamberLine:
    """The camber line of AeroSandbox airfoil ``af`` (chord 1, functions of x/c) from one of
    :data:`SLOPE_SOURCES` (see the module docstring). Raises ``SolverInputError`` when a
    surface is not single-valued in x."""
    params = _naca4_params(af)
    if params is not None:
        m, p = params
        return CamberLine(
            lambda x: naca4_mean_line(m, p, x),
            lambda x: naca4_mean_line_slope(m, p, x),
            "naca4_mean_line",
        )
    return _ordinate_spline(af)


def meshed_camber_line(af: Any) -> CamberLine:
    """The camber line the vortex lattice meshes for ``af``: the line of an airfoil made by
    :func:`smooth_camber_airfoil` (collocation normals), otherwise AeroSandbox's own
    ``local_camber``, the x-matched mid-point of the ordinates, as an ordinate spline (also
    for NACA 4-digit sections, whose analytic mean line :func:`camber_line` gives instead).
    Raises ``SolverInputError`` when a surface is not single-valued in x."""
    line = getattr(af, "_aeroforge_camber_line", None)
    return line if line is not None else _ordinate_spline(af)


def camber_slope(af: Any) -> tuple[SlopeFn, str]:
    """The camber slope dz/dx of ``af`` as a function of x/c, and its source."""
    line = camber_line(af)
    return line.slope, line.source


def smooth_camber_airfoil(af: Any, line: CamberLine | None = None) -> Any:
    """A shallow copy of ``af`` whose ``local_camber`` (what ``Wing.mesh_thin_surface`` meshes)
    is :func:`camber_line`'s z(x) instead of the linear interpolation of the ordinates."""
    line = camber_line(af) if line is None else line
    out = copy.copy(af)

    def local_camber(x_over_c: Any = np.linspace(0, 1, 101)) -> np.ndarray:  # noqa: B008
        return np.asarray(line.z(np.asarray(x_over_c, dtype=float)), dtype=float)

    out.local_camber = local_camber
    out._aeroforge_camber_line = line
    return out
