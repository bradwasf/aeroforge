"""Derived planform quantities of a lifting surface (pure geometry, no aerodynamics).

Definitions (exact for the piecewise-linear loft between sections that AeroForge, AVL and
AeroSandbox use: chord and leading-edge position vary linearly between adjacent sections):

* ``s`` — arc length of the leading-edge trace projected onto the structural y–z plane
  (sweep does not count, dihedral does). For a planar (zero-dihedral) wing ``s`` is the y
  coordinate; for a vertical tail it is the z coordinate.
* span ``b = k·s_tip`` with ``k = 2`` for symmetric surfaces, else 1. ``s`` starts at the
  *first section*, so the distance from the centreline to a root section at y > 0 (e.g. a
  tail mounted on a fuselage, or a wing defined from the fuselage side) is **not** included
  in ``b`` or ``S`` (no carry-through; same as AeroSandbox's default
  ``include_centerline_distance=False``). Define a section at y = 0 to include it.
* planform area ``S = k·∫ c ds``.
* mean aerodynamic chord ``c̄ = ∫ c² ds / ∫ c ds``.
* MAC leading-edge point ``r̄_LE = ∫ c·r_LE ds / ∫ c ds`` over the defined (starboard) half.
* aspect ratio ``AR = b² / S``.

Per panel with end chords ``c1, c2``, end points ``r1, r2`` and length ``Δs`` (linear
variation, integrals evaluated exactly):
``∫c ds = Δs (c1 + c2)/2``, ``∫c² ds = Δs (c1² + c1 c2 + c2²)/3``,
``∫c r ds = Δs (2 c1 r1 + c1 r2 + c2 r1 + 2 c2 r2)/6``.
"""

from __future__ import annotations

import itertools
import math

from aeroforge.model.aircraft import Body, Wing

__all__ = [
    "aspect_ratio",
    "body_volume",
    "mac_leading_edge",
    "mean_aerodynamic_chord",
    "planform_area",
    "section_eta",
    "span",
]


def _panels(wing: Wing) -> list[tuple[float, float, float, tuple[float, ...], tuple[float, ...]]]:
    out = []
    for a, b in zip(wing.sections, wing.sections[1:], strict=False):
        ds = math.hypot(
            b.leading_edge[1] - a.leading_edge[1], b.leading_edge[2] - a.leading_edge[2]
        )
        out.append((ds, a.chord, b.chord, a.leading_edge, b.leading_edge))
    return out


def _k(wing: Wing) -> float:
    return 2.0 if wing.symmetric else 1.0


def section_eta(wing: Wing) -> list[float]:
    """Normalised y–z arc-length coordinate η ∈ [0, 1] of each section (control-surface
    ``eta_start``/``eta_end`` use this measure)."""
    s = [0.0]
    for ds, *_ in _panels(wing):
        s.append(s[-1] + ds)
    return [v / s[-1] for v in s]


def span(wing: Wing) -> float:
    """Span ``b`` (m): y–z arc length, doubled for symmetric surfaces."""
    return _k(wing) * math.fsum(p[0] for p in _panels(wing))


def _int_c(wing: Wing) -> float:
    return math.fsum(ds * (c1 + c2) / 2.0 for ds, c1, c2, _, _ in _panels(wing))


def planform_area(wing: Wing) -> float:
    """Planform area ``S`` (m²), both halves for symmetric surfaces."""
    return _k(wing) * _int_c(wing)


def mean_aerodynamic_chord(wing: Wing) -> float:
    """Mean aerodynamic chord ``c̄ = ∫c² ds / ∫c ds`` (m)."""
    num = math.fsum(ds * (c1 * c1 + c1 * c2 + c2 * c2) / 3.0 for ds, c1, c2, _, _ in _panels(wing))
    return num / _int_c(wing)


def mac_leading_edge(wing: Wing) -> tuple[float, float, float]:
    """Chord-weighted leading-edge point of the MAC on the defined half (structural frame, m).

    For symmetric surfaces this is the starboard-half MAC position (its mirror image is the
    port MAC); x and z are those of the whole surface.
    """
    den = _int_c(wing)
    out = []
    for j in range(3):
        num = math.fsum(
            ds * (2 * c1 * r1[j] + c1 * r2[j] + c2 * r1[j] + 2 * c2 * r2[j]) / 6.0
            for ds, c1, c2, r1, r2 in _panels(wing)
        )
        out.append(num / den)
    return (out[0], out[1], out[2])


def aspect_ratio(wing: Wing) -> float:
    """Aspect ratio ``b²/S`` (−)."""
    return span(wing) ** 2 / planform_area(wing)


_SHAPE_EXACT = {"ellipse": math.pi / 4.0, "rectangle": 1.0}


def _area_factor(shape: str, exponent: float | None) -> float:
    if shape == "superellipse":
        assert exponent is not None
        # area of |2y/w|^n + |2z/h|^n <= 1 is w h Γ(1+1/n)² / Γ(1+2/n)
        return math.gamma(1.0 + 1.0 / exponent) ** 2 / math.gamma(1.0 + 2.0 / exponent)
    return _SHAPE_EXACT[shape]


def body_volume(body: Body) -> float:
    """Enclosed volume (m³) of a body lofted linearly in width and height between stations.

    Section area is ``k·w·h`` with ``k`` fixed by the shape (π/4 ellipse, 1 rectangle,
    Γ(1+1/n)²/Γ(1+2/n) superellipse); with w and h linear in x the area is quadratic, so
    Simpson's rule per segment is exact. Shifting section centres does not change the volume
    (Cavalieri). Defined only when every station has the same shape (and exponent);
    otherwise the loft between different shapes is ambiguous and ``ValueError`` is raised.
    """
    kinds = {(s.shape, s.exponent) for s in body.stations}
    if len(kinds) != 1:
        raise ValueError("body_volume needs all stations to share one shape/exponent")
    k = _area_factor(*kinds.pop())
    vol = []
    for a, b in itertools.pairwise(body.stations):
        dx = b.center[0] - a.center[0]
        a0, a1 = k * a.width * a.height, k * b.width * b.height
        am = k * (a.width + b.width) / 2.0 * (a.height + b.height) / 2.0
        vol.append(dx * (a0 + 4.0 * am + a1) / 6.0)
    return math.fsum(vol)
