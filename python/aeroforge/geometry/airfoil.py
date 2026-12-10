"""Airfoil sections: NACA 4- and 5-digit generators, ``.dat`` import, resampling, properties.

All coordinates are chord-normalised (``x/c``, ``y/c``): leading edge (LE) at ``(0, 0)``,
trailing-edge (TE) midpoint at ``(1, 0)``, ``y`` positive on the upper surface.

NACA equations (transcribed from the scanned primary sources, see ``docs/modules/geometry.md``)
-----------------------------------------------------------------------------------------------
Thickness [NACA-R460, p. 4]::

    ±y_t = (t/0.20)(0.29690√x − 0.12600x − 0.35160x² + 0.28430x³ − 0.10150x⁴)

defined by the conditions (1) maximum ordinate 0.1 at x = 0.3 with dy/dx = 0, (2) y = 0.002 at
x = 1, (3) dy/dx = −0.234 at x = 1, (4) y = 0.078 at x = 0.1, all for a 20 % section; the
report states that the equation satisfies them *approximately* (rounded coefficients).
Leading-edge radius ``r_t = ½((t/0.20)a₀)² = 1.10 t²`` [NACA-R460, p. 5].

Four-digit mean line [NACA-R460, p. 5], ``m`` = maximum ordinate, ``p`` = its position::

    y_c = m/p² (2px − x²)                    (x ≤ p, forward of maximum ordinate)
    y_c = m/(1−p)² [(1 − 2p) + 2px − x²]      (x ≥ p, aft of maximum ordinate)

Five-digit simple (non-reflexed) mean line [NACA-R537, p. 521, Table I p. 522]::

    y_c = (k₁/6)[x³ − 3mx² + m²(3 − m)x]      (0 ≤ x ≤ m)
    y_c = (k₁/6) m³ (1 − x)                   (m ≤ x ≤ 1)

with ``(m, k₁)`` from Table I for the 210…250 lines (design lift coefficient 0.3). Other
first digits scale the mean line linearly: "data for the NACA 430 mean line may be obtained by
multiplying the data for the NACA 230 mean line by the ratio 4:2" and "the design lift
coefficient in tenths is three-halves of the first integer" [NACA-R824, p. 5].

Combination [NACA-R460, p. 5; NACA-R824, eqs. (1)–(4)]: thickness is laid off perpendicular
to the mean line, ``θ = atan(dy_c/dx)``::

    x_U = x − y_t sin θ,  y_U = y_c + y_t cos θ
    x_L = x + y_t sin θ,  y_L = y_c − y_t cos θ
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.interpolate import CubicSpline

__all__ = [
    "NACA4_THICKNESS_COEFFS",
    "NACA5_SIMPLE_MEAN_LINES",
    "AirfoilError",
    "AirfoilProperties",
    "AirfoilSection",
    "NormalizationInfo",
    "airfoil_properties",
    "cosine_stations",
    "naca",
    "naca4",
    "naca4_camber",
    "naca5",
    "naca5_camber",
    "naca_thickness",
    "naca_thickness_closed",
    "normalize_coordinates",
    "parse_dat",
    "read_dat",
    "sample_coordinates",
    "validate_coordinates",
]

#: a₀…a₄ of the NACA thickness polynomial for a 20 % thick section [NACA-R460, p. 4].
NACA4_THICKNESS_COEFFS: tuple[float, float, float, float, float] = (
    0.29690,
    -0.12600,
    -0.35160,
    0.28430,
    -0.10150,
)

#: Five-digit simple mean lines, Table I of [NACA-R537]: designation → (p, m, k₁).
NACA5_SIMPLE_MEAN_LINES: dict[str, tuple[float, float, float]] = {
    "210": (0.05, 0.0580, 361.4),
    "220": (0.10, 0.1260, 51.64),
    "230": (0.15, 0.2025, 15.957),
    "240": (0.20, 0.2900, 6.643),
    "250": (0.25, 0.3910, 3.230),
}


class AirfoilError(ValueError):
    """Invalid airfoil designation or coordinates."""


# ----------------------------------------------------------------------------------------
# station distributions
# ----------------------------------------------------------------------------------------
def cosine_stations(n: int, insert: Sequence[float] = ()) -> np.ndarray:
    """Chordwise stations ``x_i = (1 − cos(π i/n))/2``, ``i = 0..n`` (LE→TE).

    Values in ``insert`` (e.g. hinge-line positions) are added; a cosine station closer than a
    quarter of the local spacing to an inserted value is replaced by it to avoid slivers.
    """
    if n < 2:
        raise AirfoilError("need at least 2 chordwise intervals")
    x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, n + 1)))
    x[0], x[-1] = 0.0, 1.0
    for v in sorted(set(float(v) for v in insert)):
        if not 0.0 < v < 1.0:
            raise AirfoilError(f"inserted station {v} must lie strictly inside (0, 1)")
        j = int(np.argmin(np.abs(x - v)))
        h = np.diff(x)
        local = min(h[max(j - 1, 0)], h[min(j, len(h) - 1)])
        if abs(x[j] - v) < 0.25 * local and 0 < j < len(x) - 1:
            x[j] = v
        else:
            x = np.sort(np.append(x, v))
    return x


# ----------------------------------------------------------------------------------------
# NACA definitions
# ----------------------------------------------------------------------------------------
def naca_thickness(x: np.ndarray | float, t: float) -> np.ndarray:
    """Half-thickness ``y_t(x)`` of the NACA 4/5-digit thickness form (chord units).

    Parameters
    ----------
    x : array_like
        Chordwise position ``x/c`` in [0, 1].
    t : float
        Maximum thickness as a fraction of chord (0.12 for a 12 % section).
    """
    x = np.asarray(x, dtype=float)
    a0, a1, a2, a3, a4 = NACA4_THICKNESS_COEFFS
    return (t / 0.20) * (a0 * np.sqrt(x) + x * (a1 + x * (a2 + x * (a3 + x * a4))))


def naca_thickness_closed(x: np.ndarray | float, t: float) -> np.ndarray:
    """Closed-TE variant used when ``closed_te=True``: ``y_t(x) − x·y_t(1)``.

    This is an **AeroForge construction, not a NACA definition**: a linear ramp removes the
    TE thickness ``y_t(1) = 0.00105·t/0.1`` (half-thickness) while keeping the LE shape exact.
    """
    x = np.asarray(x, dtype=float)
    return naca_thickness(x, t) - x * naca_thickness(1.0, t)


def naca4_camber(x: np.ndarray | float, m: float, p: float) -> tuple[np.ndarray, np.ndarray]:
    """Four-digit mean line ``(y_c, dy_c/dx)`` [NACA-R460, p. 5]."""
    x = np.asarray(x, dtype=float)
    if m == 0.0:
        return np.zeros_like(x), np.zeros_like(x)
    fwd = x < p
    yc = np.where(
        fwd, m / p**2 * (2 * p * x - x**2), m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x**2)
    )
    dyc = np.where(fwd, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    return yc, dyc


def naca5_camber(
    x: np.ndarray | float, mean_line: str, scale: float = 1.0
) -> tuple[np.ndarray, np.ndarray]:
    """Five-digit simple mean line ``(y_c, dy_c/dx)`` [NACA-R537] scaled by ``scale``.

    ``mean_line`` is one of ``"210"…"250"``; ``scale = L/2`` for first digit ``L``
    [NACA-R824, p. 5].
    """
    if mean_line not in NACA5_SIMPLE_MEAN_LINES:
        raise AirfoilError(f"unknown five-digit simple mean line {mean_line!r}")
    _, m, k1 = NACA5_SIMPLE_MEAN_LINES[mean_line]
    x = np.asarray(x, dtype=float)
    nose = x < m
    yc = np.where(
        nose, k1 / 6 * (x**3 - 3 * m * x**2 + m**2 * (3 - m) * x), k1 / 6 * m**3 * (1 - x)
    )
    dyc = np.where(nose, k1 / 6 * (3 * x**2 - 6 * m * x + m**2 * (3 - m)), -k1 / 6 * m**3)
    return scale * yc, scale * dyc


# ----------------------------------------------------------------------------------------
# sampled sections
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AirfoilSection:
    """An airfoil sampled at shared chordwise stations.

    ``upper[i]`` and ``lower[i]`` correspond to the same station ``stations[i]`` (for NACA
    sections the mean-line abscissa; for coordinate airfoils ``x/c`` on each surface).
    ``upper[0] == lower[0]`` is the LE point. Lofting connects equal station indices.
    """

    name: str
    stations: np.ndarray
    upper: np.ndarray
    """(n+1, 2) upper-surface points, LE → TE."""
    lower: np.ndarray
    """(n+1, 2) lower-surface points, LE → TE."""
    warnings: tuple[str, ...] = field(default=())

    @property
    def te_gap(self) -> float:
        """Distance between the upper and lower TE points (chord units)."""
        return float(np.hypot(*(self.upper[-1] - self.lower[-1])))

    def selig(self) -> np.ndarray:
        """Coordinates in Selig order (TE upper → LE → TE lower), LE once."""
        return np.vstack([self.upper[::-1], self.lower[1:]])


def naca4(code: str, stations: np.ndarray | int = 40, *, closed_te: bool = False) -> AirfoilSection:
    """NACA 4-digit section ``"MPTT"`` sampled at mean-line stations.

    Parameters
    ----------
    code : str
        e.g. ``"2412"``: max camber 2 % at 0.4 c, 12 % thick.
    stations : int or array
        Number of cosine intervals, or explicit stations in [0, 1] starting at 0, ending at 1.
    closed_te : bool
        Use :func:`naca_thickness_closed` (non-NACA linear-ramp closure) instead of the
        open NACA trailing edge.
    """
    if not re.fullmatch(r"\d{4}", code):
        raise AirfoilError(f"NACA 4-digit designation must be 4 digits, got {code!r}")
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    if t <= 0.0:
        raise AirfoilError(f"NACA {code}: zero thickness")
    if m > 0.0 and p == 0.0:
        raise AirfoilError(f"NACA {code}: camber without a camber position")
    x = _stations(stations)
    yc, dyc = naca4_camber(x, m, p) if m > 0 else (np.zeros_like(x), np.zeros_like(x))
    return _combine(f"NACA {code}", x, yc, dyc, t, closed_te)


def naca5(code: str, stations: np.ndarray | int = 40, *, closed_te: bool = False) -> AirfoilSection:
    """NACA 5-digit section ``"LPQTT"`` with a simple (``Q = 0``) mean line.

    ``L`` sets the design lift coefficient ``0.15·L`` (camber scaled by ``L/2`` relative to
    the 2PQ lines of Table I), ``P ∈ 1..5`` the max-camber position ``P/20``, ``TT`` the
    thickness in % chord. Reflexed (``Q = 1``) mean lines are not implemented.
    """
    if not re.fullmatch(r"\d{5}", code):
        raise AirfoilError(f"NACA 5-digit designation must be 5 digits, got {code!r}")
    L, P, Q, t = int(code[0]), int(code[1]), int(code[2]), int(code[3:]) / 100
    if Q != 0:
        raise AirfoilError(f"NACA {code}: reflexed five-digit mean lines are not implemented")
    if not 1 <= P <= 5:
        raise AirfoilError(f"NACA {code}: camber-position digit must be 1..5 (Table I)")
    if L == 0:
        raise AirfoilError(f"NACA {code}: first digit 0 has no camber (use a 4-digit 00TT)")
    if t <= 0.0:
        raise AirfoilError(f"NACA {code}: zero thickness")
    x = _stations(stations)
    yc, dyc = naca5_camber(x, f"2{P}0", scale=L / 2.0)
    return _combine(f"NACA {code}", x, yc, dyc, t, closed_te)


def naca(code: str, stations: np.ndarray | int = 40, *, closed_te: bool = False) -> AirfoilSection:
    """Dispatch to :func:`naca4` or :func:`naca5` by designation length."""
    if len(code) == 4:
        return naca4(code, stations, closed_te=closed_te)
    if len(code) == 5:
        return naca5(code, stations, closed_te=closed_te)
    raise AirfoilError(f"unsupported NACA designation {code!r}")


def _stations(stations: np.ndarray | int) -> np.ndarray:
    if isinstance(stations, int | np.integer):
        return cosine_stations(int(stations))
    x = np.asarray(stations, dtype=float)
    if x.ndim != 1 or len(x) < 3 or x[0] != 0.0 or x[-1] != 1.0 or np.any(np.diff(x) <= 0):
        raise AirfoilError("stations must increase strictly from 0 to 1")
    return x


def _combine(
    name: str, x: np.ndarray, yc: np.ndarray, dyc: np.ndarray, t: float, closed: bool
) -> AirfoilSection:
    yt = naca_thickness_closed(x, t) if closed else naca_thickness(x, t)
    th = np.arctan(dyc)
    s, c = np.sin(th), np.cos(th)
    upper = np.column_stack([x - yt * s, yc + yt * c])
    lower = np.column_stack([x + yt * s, yc - yt * c])
    upper[0] = lower[0] = (0.0, 0.0)  # y_t(0) = 0 and y_c(0) = 0 exactly
    return AirfoilSection(name, x.copy(), upper, lower)


# ----------------------------------------------------------------------------------------
# coordinate files
# ----------------------------------------------------------------------------------------
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?"


def _floats(line: str) -> list[float] | None:
    toks = line.replace(",", " ").split()
    if not toks or not all(re.fullmatch(_NUM, t) for t in toks):
        return None
    return [float(t.replace("d", "e").replace("D", "e")) for t in toks]


def parse_dat(text: str) -> tuple[str, np.ndarray, str]:
    """Parse a Selig- or Lednicer-format ``.dat`` airfoil file (legacy grammar, unchanged).

    Returns ``(name, coords, fmt)`` with ``coords`` in Selig order (TE upper → LE → TE lower)
    and ``fmt`` ∈ {``"selig"``, ``"lednicer"``}. Coordinates are *not* normalised here (see
    :func:`normalize_coordinates`). Lednicer files are recognised by a second line holding two
    point counts (> 1) followed by the upper (LE → TE) and lower (LE → TE) blocks.

    This is the pre-T22-06 grammar, kept exactly (fix round 1 of PR #41, VA-16): comment
    lines, inline comments, a numeric name line, leading blank lines, extra columns and
    trailing text are refused. The only change is that a count line of non-finite values
    (``1e999 1e999``), which crashed with ``OverflowError``, is refused as non-finite. For
    comments, other formats, diagnostics, repairs and normalisation use
    :func:`aeroforge.airfoil.import_airfoil`.

    Raises
    ------
    AirfoilError
        Malformed content (non-numeric rows, wrong counts, too few points, non-finite values).
    """
    lines = [ln.strip() for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise AirfoilError("empty airfoil file")
    name = lines[0] if _floats(lines[0]) is None else ""
    body = lines[1:] if name else lines
    rows: list[list[float]] = []
    for i, ln in enumerate(body):
        if not ln:
            continue
        v = _floats(ln)
        if v is None or len(v) != 2:
            raise AirfoilError(f"line {i + 1 + bool(name)}: expected two numbers, got {ln!r}")
        rows.append(v)
    if not rows:
        raise AirfoilError("no coordinates")
    first = rows[0]
    if (
        math.isfinite(first[0])
        and math.isfinite(first[1])
        and first[0] > 1.5
        and first[1] > 1.5
        and first[0] == int(first[0])
        and first[1] == int(first[1])
    ):
        nu, nl = int(first[0]), int(first[1])
        rest = rows[1:]
        if len(rest) != nu + nl:
            raise AirfoilError(f"Lednicer header announces {nu}+{nl} points, found {len(rest)}")
        up = np.array(rest[:nu])
        lo = np.array(rest[nu:])
        coords = np.vstack([up[::-1], lo[1:] if np.allclose(lo[0], up[0]) else lo])
        fmt = "lednicer"
    else:
        coords = np.array(rows)
        fmt = "selig"
    if len(coords) < 5:
        raise AirfoilError("need at least 5 coordinate points")
    if not np.all(np.isfinite(coords)):
        raise AirfoilError("non-finite coordinate")
    return name, coords, fmt


def read_dat(path: str | Path) -> tuple[str, np.ndarray, str]:
    """Read a ``.dat`` file (see :func:`parse_dat`)."""
    return parse_dat(Path(path).read_text(encoding="utf-8", errors="strict"))


@dataclass(frozen=True)
class NormalizationInfo:
    """Transform applied by :func:`normalize_coordinates` (original units)."""

    chord: float
    """Distance LE → TE midpoint before scaling."""
    rotation: float
    """Angle (rad) by which the input was rotated (positive counter-clockwise)."""
    leading_edge: tuple[float, float]
    le_index: int


def normalize_coordinates(
    coords: np.ndarray, le: Literal["sample", "spline"] = "sample"
) -> tuple[np.ndarray, NormalizationInfo]:
    """Translate, rotate and scale Selig-ordered coordinates to LE (0,0), TE midpoint (1,0).

    ``le="sample"`` (default, feat/geometry behaviour): the LE is the input point farthest
    from the TE midpoint (midpoint of the first and last points), i.e. the nearest sample to
    the true curve point. ``le="spline"``: the true LE of the arc-length spline, where the
    tangent is normal to the line to the TE midpoint (XFOIL ``LEFIND`` definition; see
    :mod:`aeroforge.airfoil.normalise`); ``le_index`` is then the nearest sample.
    """
    if le == "spline":
        from aeroforge.airfoil.normalise import normalise_coordinates

        out, rec = normalise_coordinates(np.asarray(coords, dtype=float))
        i = int(np.argmin(np.hypot(*out.T)))
        return out, NormalizationInfo(rec.chord, rec.rotation, rec.leading_edge, i)
    c = np.asarray(coords, dtype=float)
    te = 0.5 * (c[0] + c[-1])
    d = np.hypot(*(c - te).T)
    i = int(np.argmax(d))
    le = c[i]
    v = te - le
    chord = float(np.hypot(*v))
    if chord <= 0.0:
        raise AirfoilError("degenerate airfoil (zero chord)")
    ang = math.atan2(v[1], v[0])
    ca, sa = math.cos(-ang), math.sin(-ang)
    rot = np.array([[ca, -sa], [sa, ca]])
    out = ((c - le) @ rot.T) / chord
    out[i] = (0.0, 0.0)
    return out, NormalizationInfo(chord, -ang, (float(le[0]), float(le[1])), i)


def validate_coordinates(coords: np.ndarray, tol: float = 1e-9) -> list[str]:
    """Validate normalised Selig-ordered coordinates; returns warnings, raises on errors.

    Errors: fewer than 5 points; non-finite values; duplicate consecutive points; LE not an
    interior point; a surface that is not monotonic in x after the LE (beyond ``tol``);
    upper surface below lower surface (negative thickness) anywhere. Warnings: unusual TE gap
    (> 2 % chord), x outside [0, 1].
    """
    c = np.asarray(coords, dtype=float)
    if c.ndim != 2 or c.shape[1] != 2 or len(c) < 5:
        raise AirfoilError("coordinates must be an (n ≥ 5, 2) array")
    if not np.all(np.isfinite(c)):
        raise AirfoilError("non-finite coordinate")
    seg = np.hypot(*np.diff(c, axis=0).T)
    if np.any(seg <= tol):
        raise AirfoilError(f"duplicate consecutive points at index {int(np.argmin(seg))}")
    i = int(np.argmin(np.hypot(*c.T)))
    if not 0 < i < len(c) - 1:
        raise AirfoilError("leading edge must be an interior point (Selig order)")
    up, lo = c[i::-1], c[i:]
    for nm, s in (("upper", up), ("lower", lo)):
        dx = np.diff(s[:, 0])
        # allow a small non-monotonic region at the nose (round LE sampled past x_min)
        bad = np.nonzero(dx < -tol)[0]
        if bad.size and (s[bad[-1] + 1, 0] > 0.05):
            raise AirfoilError(f"{nm} surface is not monotonic in x (index {int(bad[-1])})")
    warns = []
    if c[:, 0].min() < -1e-6 or c[:, 0].max() > 1 + 1e-6:
        warns.append(f"x outside [0, 1]: [{c[:, 0].min():.6g}, {c[:, 0].max():.6g}]")
    gap = float(np.hypot(*(c[0] - c[-1])))
    if gap > 0.02:
        warns.append(f"trailing-edge gap {gap:.4g} c exceeds 2 % chord")
    xs = np.linspace(0.02, 0.98, 97)
    yu = _surface_y(up, xs)
    yl = _surface_y(lo, xs)
    if np.any(yu - yl < -tol):
        raise AirfoilError("upper surface lies below the lower surface (negative thickness)")
    return warns


def _surface_y(s: np.ndarray, xs: np.ndarray) -> np.ndarray:
    xm = np.maximum.accumulate(s[:, 0])
    keep = np.concatenate([[True], np.diff(xm) > 0])
    return np.interp(xs, xm[keep], s[keep, 1])


class _SurfaceSpline:
    """Cubic spline of one surface (LE → TE) parameterised by cumulative chord length."""

    def __init__(self, pts: np.ndarray) -> None:
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        self.s = s
        self.cx = CubicSpline(s, pts[:, 0])
        self.cy = CubicSpline(s, pts[:, 1])
        dense = np.linspace(0.0, s[-1], 64 * len(s))
        self._sd = dense
        self._xd = np.maximum.accumulate(self.cx(dense))

    def at_x(self, xt: np.ndarray) -> np.ndarray:
        keep = np.concatenate([[True], np.diff(self._xd) > 0])
        s = np.interp(xt, self._xd[keep], self._sd[keep])
        for _ in range(8):  # Newton on x(s) = x_t (monotone part)
            dx = self.cx(s, 1)
            ok = np.abs(dx) > 1e-12
            step = np.where(ok, (self.cx(s) - xt) / np.where(ok, dx, 1.0), 0.0)
            s = np.clip(s - step, 0.0, self.s[-1])
        s[xt <= 0.0] = 0.0
        s[xt >= self._xd[-1]] = self.s[-1]
        return np.column_stack([self.cx(s), self.cy(s)])


def sample_coordinates(
    coords: np.ndarray, stations: np.ndarray | int = 40, *, name: str = "", normalize: bool = True
) -> AirfoilSection:
    """Resample Selig-ordered coordinates at chordwise stations ``x/c`` on both surfaces.

    Each surface (split at the LE) is interpolated by a cubic spline in cumulative chord
    length; for each station ``x`` the spline parameter with ``x(s) = x`` is found by Newton
    iteration. With ``normalize=True`` the input is first normalised
    (:func:`normalize_coordinates`) and validated (:func:`validate_coordinates`); any
    non-identity normalisation is reported in ``warnings``.
    """
    c = np.asarray(coords, dtype=float)
    warns: list[str] = []
    if normalize:
        c, info = normalize_coordinates(c)
        if (
            abs(info.chord - 1) > 1e-6
            or abs(info.rotation) > 1e-6
            or max(map(abs, info.leading_edge)) > 1e-6
        ):
            warns.append(
                f"coordinates normalised: chord {info.chord:.6g}, rotation "
                f"{math.degrees(info.rotation):.4g} deg, LE {info.leading_edge}"
            )
    warns += validate_coordinates(c)
    i = int(np.argmin(np.hypot(*c.T)))
    x = _stations(stations)
    up = _SurfaceSpline(c[i::-1]).at_x(x)
    lo = _SurfaceSpline(c[i:]).at_x(x)
    up[0] = lo[0] = c[i]
    return AirfoilSection(name or "coordinates", x, up, lo, tuple(warns))


# ----------------------------------------------------------------------------------------
# properties
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class AirfoilProperties:
    """Geometric properties of a normalised airfoil (chord units).

    Thickness and camber are measured **perpendicular to the chord line** at equal ``x``
    (``t(x) = y_U(x) − y_L(x)``, ``camber(x) = (y_U + y_L)/2``). For NACA cambered sections
    this differs slightly from the defining mean line (thickness laid off normal to it).
    """

    max_thickness: float
    x_max_thickness: float
    max_camber: float
    x_max_camber: float
    area: float
    """Enclosed area (polygon of the given points, TE closed by a straight segment)."""
    te_gap: float


def _refine_max(x: np.ndarray, f: np.ndarray) -> tuple[float, float]:
    j = int(np.argmax(f))
    if 0 < j < len(f) - 1:
        x0, x1, x2 = x[j - 1 : j + 2]
        f0, f1, f2 = f[j - 1 : j + 2]
        den = (x0 - x1) * (x0 - x2) * (x1 - x2)
        a = (x2 * (f1 - f0) + x1 * (f0 - f2) + x0 * (f2 - f1)) / den
        b = (x2**2 * (f0 - f1) + x1**2 * (f2 - f0) + x0**2 * (f1 - f2)) / den
        if a < 0:
            xv = -b / (2 * a)
            cc = f1 - a * x1**2 - b * x1
            return float(a * xv**2 + b * xv + cc), float(xv)
    return float(f[j]), float(x[j])


def airfoil_properties(af: AirfoilSection | np.ndarray, n_dense: int = 4000) -> AirfoilProperties:
    """Max thickness/camber and their locations, enclosed area and TE gap.

    The section (or Selig coordinates) is resampled on ``n_dense`` cosine intervals with the
    surface splines of :func:`sample_coordinates`; maxima are refined by a parabola through
    the three samples around the discrete maximum. Area uses the shoelace formula on the
    *given* points.
    """
    pts = af.selig() if isinstance(af, AirfoilSection) else np.asarray(af, dtype=float)
    dense = sample_coordinates(pts, n_dense, normalize=False)
    x = dense.stations
    yu, yl = dense.upper[:, 1], dense.lower[:, 1]
    tmax, xt = _refine_max(x, yu - yl)
    cam = 0.5 * (yu + yl)
    sign = 1.0 if abs(cam.max()) >= abs(cam.min()) else -1.0
    cmax, xc = _refine_max(x, sign * cam)
    xs, ys = pts[:, 0], pts[:, 1]
    area = 0.5 * abs(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1)))
    gap = float(np.hypot(*(pts[0] - pts[-1])))
    if abs(cmax) < 1e-12:
        cmax, xc = 0.0, 0.0
    return AirfoilProperties(tmax, xt, sign * cmax, xc, float(area), gap)
