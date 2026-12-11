"""Arc-length spline of a Selig loop, true leading edge, and chord normalisation.

Leading-edge definition (design §2.2; XFOIL 6.99 ``xgeom.f`` subroutine ``LEFIND``, read as a
specification only and re-implemented here): with ``r(s)`` the cubic spline of the
coordinates in the secant arc-length parameter ``s`` and ``r_TE`` the trailing-edge midpoint
(midpoint of the first and last points), the leading edge is the spline point where

    (r(s) − r_TE) · r'(s) = 0,

i.e. the surface tangent is normal to the line from the trailing-edge midpoint. Equivalently
it is a stationary point of the distance ``|r(s) − r_TE|``; the root is bracketed around the
sample farthest from ``r_TE`` and solved with Brent's method.

Normalisation (AeroForge convention, design §2.1): translate the leading edge to (0, 0), rotate
so that the trailing-edge midpoint lies on +x, scale so that it is at (1, 0). The affine map
``p_norm = M p_raw + b`` is recorded so the raw coordinates are reproducible.

``mode="xfoil_norm"`` reproduces XFOIL's documented ``NORM`` behaviour instead (``xgeom.f``
subroutine ``NORM``, read as a specification): translate the leading edge to the origin and
scale by ``1/(x_TE − x_LE)``, **without rotation**. It exists for cross-checking against XFOIL.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Literal

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import brentq

from aeroforge.airfoil.diagnostics import AirfoilImportError, jsonable

__all__ = [
    "LeadingEdge",
    "LoopSpline",
    "NormalisationRecord",
    "find_leading_edge",
    "normalise_coordinates",
]

#: A sample whose turning angle exceeds this is treated as a corner (sharp leading edge): the
#: spline would overshoot a corner, so the sample itself is the leading edge (policy value).
SHARP_LE_TURN_DEG = 90.0


class LoopSpline:
    """Cubic spline ``(x(s), y(s))`` through Selig-ordered points, ``s`` = cumulative secant
    arc length (as XFOIL ``SCALC``). Not-a-knot end conditions (SciPy default).

    Consecutive duplicate points must have been removed (``s`` strictly increasing).
    """

    def __init__(self, pts: np.ndarray) -> None:
        p = np.asarray(pts, dtype=float)
        seg = np.hypot(*np.diff(p, axis=0).T)
        if p.ndim != 2 or len(p) < 4 or np.any(seg <= 0.0) or not np.all(np.isfinite(p)):
            raise AirfoilImportError(
                "degenerate_points", "spline needs ≥ 4 finite points without duplicates"
            )
        self.pts = p
        self.s = np.concatenate([[0.0], np.cumsum(seg)])
        # A short segment after long ones can vanish in the cumulative sum (round-off): the
        # parameter must be strictly increasing, checked exactly.
        if not (np.all(np.diff(self.s) > 0.0) and math.isfinite(float(self.s[-1]))):
            k = int(np.argmin(np.diff(self.s)))
            raise AirfoilImportError(
                "degenerate_spacing",
                f"segment {k} (length {seg[k]:.3g}) is below the round-off of the arc length "
                f"{self.s[k]:.3g} accumulated before it: the points are not resolvable as one "
                "curve (an outlier point or a near-duplicate)",
                data={"segment": k, "length": float(seg[k]), "arc_length": float(self.s[k])})
        self.length = float(self.s[-1])
        self.cx = CubicSpline(self.s, p[:, 0])
        self.cy = CubicSpline(self.s, p[:, 1])

    def __call__(self, s: Any, nu: int = 0) -> np.ndarray:
        s = np.asarray(s, dtype=float)
        return np.stack([self.cx(s, nu), self.cy(s, nu)], axis=-1)

    def curvature(self, s: Any) -> np.ndarray:
        """Signed curvature ``(x'y'' − y'x'')/|r'|³`` (positive turning counter-clockwise)."""
        d1, d2 = self(s, 1), self(s, 2)
        num = d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]
        return num / np.maximum(np.hypot(d1[..., 0], d1[..., 1]), 1e-300) ** 3


@dataclass(frozen=True)
class LeadingEdge:
    """Leading edge of a Selig loop (input units)."""

    s: float
    """Spline parameter (arc length from the first point)."""
    point: tuple[float, float]
    index: int
    """Index of the sample nearest to the leading edge along the loop."""
    method: Literal["spline", "sample", "sharp_corner"]
    residual: float
    """``(r − r_TE)·r'/|r − r_TE|`` at the root (0 for an exact root)."""


def _turn_deg(p: np.ndarray, i: int) -> float:
    a, b = p[i] - p[i - 1], p[i + 1] - p[i]
    c = float(np.clip(np.dot(a, b) / (np.hypot(*a) * np.hypot(*b)), -1.0, 1.0))
    return math.degrees(math.acos(c))


def find_leading_edge(
    pts: np.ndarray, spline: LoopSpline | None = None, *, method: str = "spline"
) -> LeadingEdge:
    """Leading edge by the ``LEFIND`` condition (module docstring).

    ``method="sample"`` returns the sample farthest from the TE midpoint (the feat/geometry
    definition). With ``"spline"`` the sample is used only when it is a corner (turning angle
    above :data:`SHARP_LE_TURN_DEG`) or when no root is bracketed within three samples.

    Raises
    ------
    AirfoilImportError
        ``leading_edge_not_interior`` if the farthest sample is an end point.
    """
    p = np.asarray(pts, dtype=float)
    te = 0.5 * (p[0] + p[-1])
    d = np.hypot(*(p - te).T)
    i = int(np.argmax(d))
    if not 0 < i < len(p) - 1:
        raise AirfoilImportError(
            "leading_edge_not_interior",
            "the point farthest from the trailing-edge midpoint is an end point; the data "
            "are not ordered trailing edge → leading edge → trailing edge",
        )
    sp = spline or LoopSpline(p)
    sample = LeadingEdge(float(sp.s[i]), (float(p[i, 0]), float(p[i, 1])), i, "sample", 0.0)
    if method == "sample":
        return sample
    if _turn_deg(p, i) > SHARP_LE_TURN_DEG:
        return LeadingEdge(sample.s, sample.point, i, "sharp_corner", 0.0)

    def f(s: float) -> float:
        r, r1 = sp(s), sp(s, 1)
        return float(np.dot(r - te, r1))

    for w in (1, 2, 3):
        lo, hi = sp.s[max(i - w, 0)], sp.s[min(i + w, len(p) - 1)]
        flo, fhi = f(lo), f(hi)
        if flo > 0.0 > fhi:
            s_le = float(brentq(f, lo, hi, xtol=1e-14 * sp.length, rtol=4 * np.finfo(float).eps))
            r = sp(s_le)
            res = f(s_le) / max(float(np.hypot(*(r - te))), 1e-300)
            j = int(np.argmin(np.abs(sp.s - s_le)))
            return LeadingEdge(s_le, (float(r[0]), float(r[1])), j, "spline", res)
        if flo == 0.0:
            return LeadingEdge(float(lo), tuple(map(float, sp(lo))), max(i - w, 0), "spline", 0.0)  # type: ignore[arg-type]
    return sample


@dataclass(frozen=True)
class NormalisationRecord:
    """Affine map raw → normalised, ``p_norm = matrix @ p_raw + offset`` (design §2.2).

    ``rotation`` is the counter-clockwise angle (rad) applied to the raw data; ``chord`` is the
    raw distance from the leading edge to the trailing-edge midpoint (``xfoil_norm``: the
    x-distance). ``le_method`` records how the leading edge was found.
    """

    mode: Literal["chord_line", "xfoil_norm"]
    leading_edge: tuple[float, float]
    te_midpoint: tuple[float, float]
    chord: float
    rotation: float
    scale: float
    matrix: tuple[tuple[float, float], tuple[float, float]]
    offset: tuple[float, float]
    le_method: str
    le_s: float
    le_residual: float

    def apply(self, raw: np.ndarray) -> np.ndarray:
        """Map raw coordinates to the normalised frame."""
        return np.asarray(raw, dtype=float) @ np.asarray(self.matrix).T + np.asarray(self.offset)

    def invert(self, norm: np.ndarray) -> np.ndarray:
        """Map normalised coordinates back to the raw frame."""
        m = np.asarray(self.matrix)
        return (np.asarray(norm, dtype=float) - np.asarray(self.offset)) @ np.linalg.inv(m).T

    @property
    def is_identity(self) -> bool:
        """True when the input was already normalised to 1e-9 (chord units)."""
        m = np.asarray(self.matrix)
        return bool(np.max(np.abs(m - np.eye(2))) <= 1e-9 and max(map(abs, self.offset)) <= 1e-9)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "leading_edge": jsonable(self.leading_edge),
            "te_midpoint": jsonable(self.te_midpoint),
            "chord": self.chord,
            "rotation_rad": self.rotation,
            "scale": self.scale,
            "matrix": jsonable(self.matrix),
            "offset": jsonable(self.offset),
            "le_method": self.le_method,
            "le_s": self.le_s,
            "le_residual": self.le_residual,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> NormalisationRecord:
        return cls(
            mode=d["mode"],
            leading_edge=tuple(d["leading_edge"]),  # type: ignore[arg-type]
            te_midpoint=tuple(d["te_midpoint"]),  # type: ignore[arg-type]
            chord=float(d["chord"]),
            rotation=float(d["rotation_rad"]),
            scale=float(d["scale"]),
            matrix=tuple(tuple(r) for r in d["matrix"]),  # type: ignore[arg-type]
            offset=tuple(d["offset"]),  # type: ignore[arg-type]
            le_method=str(d["le_method"]),
            le_s=float(d["le_s"]),
            le_residual=float(d["le_residual"]),
        )


def normalise_coordinates(
    pts: np.ndarray,
    *,
    mode: Literal["chord_line", "xfoil_norm"] = "chord_line",
    le_method: str = "spline",
) -> tuple[np.ndarray, NormalisationRecord]:
    """Normalise Selig-ordered coordinates (module docstring).

    Returns the normalised points (same count and order) and the :class:`NormalisationRecord`.
    The leading edge maps to (0, 0) and the trailing-edge midpoint to (1, 0) to round-off
    (``xfoil_norm``: the TE midpoint maps to (1, y) with y unchanged up to the scale).

    Raises
    ------
    AirfoilImportError
        ``zero_chord`` when the leading edge coincides with the trailing-edge midpoint.
    """
    p = np.asarray(pts, dtype=float)
    # Work in a frame centred on the first point. A floating-point difference is rounded
    # relative to its result, so ``q`` carries no error from a large offset, and the spline
    # and LE root see O(size) coordinates. Evaluated at the raw coordinates instead, a file
    # placed |offset|/size = 6.6e4 from the origin put the re-found LE 1.4e-10 c from the
    # origin (fix round 1 of PR #41; the same conditioning is the verifier's E-5).
    ref = p[0].copy() if p.ndim == 2 and len(p) and p.shape[1] == 2 else np.zeros(2)
    q = p - ref
    sp = LoopSpline(q)
    le_q = find_leading_edge(q, sp, method=le_method)
    le = replace(le_q, point=(float(le_q.point[0] + ref[0]), float(le_q.point[1] + ref[1])))
    te_q = 0.5 * (q[0] + q[-1])
    te = te_q + ref
    v = te_q - np.asarray(le_q.point)
    if mode == "xfoil_norm":
        chord = float(v[0])
        ang = 0.0
    else:
        chord = float(np.hypot(*v))
        ang = -math.atan2(float(v[1]), float(v[0]))
    if not (math.isfinite(chord) and chord > 0.0):
        raise AirfoilImportError(
            "zero_chord", f"degenerate airfoil: chord {chord!r} from leading edge to TE midpoint"
        )
    ca, sa = math.cos(ang), math.sin(ang)
    m = np.array([[ca, -sa], [sa, ca]]) / chord
    b = -m @ np.asarray(le.point)
    d = q - np.asarray(le_q.point)
    # elementwise, not a BLAS matmul: BLAS kernels may round rows differently, and identical
    # input points (a closed TE) must map to identical output points
    out = np.column_stack([d[:, 0] * m[0, 0] + d[:, 1] * m[0, 1],
                           d[:, 0] * m[1, 0] + d[:, 1] * m[1, 1]])
    rec = NormalisationRecord(
        mode=mode,
        leading_edge=le.point,
        te_midpoint=(float(te[0]), float(te[1])),
        chord=chord,
        rotation=ang,
        scale=1.0 / chord,
        matrix=((float(m[0, 0]), float(m[0, 1])), (float(m[1, 0]), float(m[1, 1]))),
        offset=(float(b[0]), float(b[1])),
        le_method=le.method,
        le_s=le.s,
        le_residual=le.residual,
    )
    return out, rec
