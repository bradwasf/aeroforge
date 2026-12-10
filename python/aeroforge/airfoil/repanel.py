"""Repaneling: redistribute nodes along the arc-length spline of a normalised airfoil.

The new nodes lie **on the input spline** (:class:`~aeroforge.airfoil.normalise.LoopSpline`);
the two trailing-edge end points are kept exactly and a node is placed at the spline leading
edge. Two spacings are available (both AeroForge constructions, stated here; XFOIL's ``PANE``
code was not used):

``cosine``
    On each surface, with ``u ∈ [0, 1]`` running from the leading edge to the trailing edge,
    ``s(u) = s_LE ± L_surface·(1 − cos πu)/2``: nodes cluster at both the leading and the
    trailing edge (cosine spacing in arc length).

``curvature``
    Node density ``w(s) ∝ √(|κ̃(s)| + κ_floor)``, where ``κ̃`` is the spline curvature smoothed
    by a Gaussian of width ``smooth`` (fraction of the loop length). For a circular arc of
    length ``h`` and curvature ``κ`` the chord–arc deviation is ``h²κ/8``; ``h ∝ κ^{-1/2}``
    equidistributes it. ``κ_floor`` (per chord) limits the panel length where the surface is
    flat. A trailing-edge refinement raises the density near each end to at least
    ``te_ratio`` × the leading-edge density, decaying exponentially over ``te_decay`` of the
    surface length. Nodes are placed at equal increments of ``∫w ds`` on each surface.

Preserved quantities (``RepanelResult.preserved``): leading-edge radius, maximum thickness
and camber with their positions, enclosed area and trailing-edge gap, each measured on the
spline before and after (:func:`aeroforge.airfoil.checks.geometry_properties`). Tolerances and
the measured convergence are in ``docs/modules/airfoil-import.md`` and
``validation/reports/airfoil-import.md``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from aeroforge.airfoil.checks import GeometryProperties, geometry_properties
from aeroforge.airfoil.diagnostics import AirfoilImportError, jsonable
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge

__all__ = ["PRESERVED_TOLERANCES", "RepanelResult", "repanel"]

#: Stated a-priori tolerances for repaneling a smooth, normalised airfoil to ≥ 121 nodes
#: (chord units unless noted). Rationale in docs/modules/airfoil-import.md (cubic-spline
#: interpolation error (5/384)h⁴|r⁗| on the output spacing; LE radius from the spline second
#: derivative, relative error O((h/r)²)).
PRESERVED_TOLERANCES: dict[str, float] = {
    "max_thickness": 1e-5,
    "max_camber": 1e-5,
    "x_max_thickness": 2e-3,
    "x_max_camber": 2e-3,
    "area": 1e-5,
    "te_gap": 1e-12,
    "le_radius_rel": 0.02,
}

#: The LE-radius comparison is meaningful only when both point sets resolve the nose: the
#: mean length h of the two panels at the leading-edge node must satisfy h/r_LE ≤ 0.2. For a
#: circle sampled at spacing h the cubic-spline curvature error is ≈ (h/r)²/12 relative
#: (second derivative error h²|r⁗|/12 with |r⁗| = 1/r³), i.e. 0.33 % at h/r = 0.2, a 6×
#: margin to the 2 % tolerance for the non-circular, non-uniformly sampled nose. This domain
#: was added after the first test run (NACA 0006, 100-interval input, 121 cosine nodes:
#: h/r = 0.36 in and out, LE radius changed by 2.9 %); see validation/reports/airfoil-import.md.
LE_RESOLUTION = 0.2


def _le_h_over_r(p: np.ndarray, radius: float) -> float:
    sp = LoopSpline(p)
    j = find_leading_edge(p, sp).index
    h = 0.5 * (float(np.hypot(*(p[j] - p[j - 1]))) + float(np.hypot(*(p[j + 1] - p[j]))))
    return h / radius if radius > 0 else math.inf


@dataclass(frozen=True)
class RepanelResult:
    """Repanelled coordinates (Selig order, normalised frame) and the preserved quantities."""

    coordinates: np.ndarray
    spacing: str
    n_points: int
    le_index: int
    before: GeometryProperties
    after: GeometryProperties
    params: dict[str, Any]

    le_h_over_r: tuple[float, float] = (0.0, 0.0)
    """Mean LE panel length over the LE radius, input and output (:data:`LE_RESOLUTION`)."""

    @property
    def preserved(self) -> dict[str, dict[str, Any]]:
        """``{quantity: {before, after, delta, tolerance, ok}}`` (LE radius: relative delta,
        plus ``resolved``: both h/r ≤ :data:`LE_RESOLUTION`; ``ok`` needs ``resolved``)."""
        out: dict[str, dict[str, Any]] = {}
        for k, tol in PRESERVED_TOLERANCES.items():
            q = k.removesuffix("_rel")
            b, a = getattr(self.before, q), getattr(self.after, q)
            d = (a - b) / b if k.endswith("_rel") and b else a - b
            out[q] = {"before": b, "after": a, "delta": d, "tolerance": tol,
                      "ok": bool(abs(d) <= tol)}
        res = max(self.le_h_over_r) <= LE_RESOLUTION
        out["le_radius"].update(resolved=res, h_over_r=list(self.le_h_over_r),
                                ok=bool(res and out["le_radius"]["ok"]))
        return out

    def to_dict(self) -> dict[str, Any]:
        return jsonable({
            "spacing": self.spacing, "n_points": self.n_points, "le_index": self.le_index,
            "params": self.params, "preserved": self.preserved,
        })


def _cosine(n: int) -> np.ndarray:
    return 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, n + 1)))


def _equidistribute(w: np.ndarray, s: np.ndarray, n: int) -> np.ndarray:
    """``n`` equal increments of the cumulative trapezoidal integral of ``w`` over ``s``."""
    cum = np.concatenate([[0.0], np.cumsum(0.5 * (w[1:] + w[:-1]) * np.diff(s))])
    return np.interp(np.linspace(0.0, cum[-1], n + 1), cum, s)


def repanel(
    coords: np.ndarray,
    n_points: int = 161,
    spacing: Literal["cosine", "curvature"] = "cosine",
    *,
    kappa_floor: float = 1.0,
    smooth: float = 0.002,
    te_ratio: float = 0.0,
    te_decay: float = 0.05,
) -> RepanelResult:
    """Repanel normalised Selig coordinates to ``n_points`` nodes (module docstring).

    The node count is split between the surfaces in proportion to their weighted lengths
    (``cosine``: equally); the leading-edge node is shared.

    Raises
    ------
    AirfoilImportError
        ``invalid_repanel`` for ``n_points < 11`` or out-of-range parameters.
    """
    if not isinstance(n_points, int | np.integer) or not 11 <= n_points <= 100_000:
        raise AirfoilImportError("invalid_repanel", f"n_points must be 11..100000, got {n_points!r}")
    if spacing not in ("cosine", "curvature"):
        raise AirfoilImportError("invalid_repanel", f"unknown spacing {spacing!r}")
    if not (kappa_floor > 0 and 0 < smooth < 0.5 and te_ratio >= 0 and 0 < te_decay <= 1):
        raise AirfoilImportError("invalid_repanel", "kappa_floor > 0, 0 < smooth < 0.5, "
                                 "te_ratio ≥ 0 and 0 < te_decay ≤ 1 are required")
    p = np.asarray(coords, dtype=float)
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    s_le, length = le.s, sp.length
    if spacing == "cosine":
        n_up = (n_points - 1) // 2 + (n_points - 1) % 2
        n_lo = n_points - 1 - n_up
        s_up = s_le - s_le * _cosine(n_up)  # LE → TE upper (decreasing s)
        s_lo = s_le + (length - s_le) * _cosine(n_lo)
    else:
        sd = np.linspace(0.0, length, max(20 * len(p), 4000))
        k = np.abs(sp.curvature(sd))
        sig = smooth * length
        h = sd[1] - sd[0]
        half = int(min(4 * sig / h, len(sd) - 1))
        ker = np.exp(-0.5 * ((np.arange(-half, half + 1) * h) / sig) ** 2)
        ker /= ker.sum()
        kpad = np.pad(k, half, mode="edge")
        ks = np.convolve(kpad, ker, mode="valid")
        w = np.sqrt(ks + kappa_floor)
        if te_ratio > 0.0:
            w_le = float(np.interp(s_le, sd, w))
            d_te = np.where(sd <= s_le, sd / max(s_le, 1e-300),
                            (length - sd) / max(length - s_le, 1e-300))
            w = np.maximum(w, te_ratio * w_le * np.exp(-d_te / te_decay))
        mu, ml = sd <= s_le, sd >= s_le
        su, wu = np.append(sd[mu], s_le), np.append(w[mu], np.interp(s_le, sd, w))
        sl, wl = np.insert(sd[ml], 0, s_le), np.insert(w[ml], 0, np.interp(s_le, sd, w))
        iu = float(np.trapezoid(wu, su))
        il = float(np.trapezoid(wl, sl))
        n_up = max(2, min(n_points - 3, round((n_points - 1) * iu / (iu + il))))
        n_lo = n_points - 1 - n_up
        s_up = _equidistribute(wu, su, n_up)[::-1]  # LE → TE upper
        s_lo = _equidistribute(wl, sl, n_lo)
    s_new = np.concatenate([s_up[::-1], s_lo[1:]])
    s_new[0], s_new[-1] = 0.0, length
    out = sp(s_new)
    out[0], out[-1] = p[0], p[-1]
    before = geometry_properties(p)
    after = geometry_properties(out)
    params = {"kappa_floor": kappa_floor, "smooth": smooth, "te_ratio": te_ratio,
              "te_decay": te_decay} if spacing == "curvature" else {}
    hr = (_le_h_over_r(p, before.le_radius), _le_h_over_r(out, after.le_radius))
    return RepanelResult(out, spacing, len(out), n_up, before, after, params, hr)
