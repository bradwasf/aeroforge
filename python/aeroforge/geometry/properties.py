"""Geometric properties from the mesh, with analytic cross-checks against the model.

* **Wetted area** of a component: sum of its triangle areas (including child control-surface
  patches, tip caps and trailing-edge bases). It is the *gross* area of the component's own
  closed shell — intersections with other components (wing–fuselage junction) are **not**
  removed.
* **Volume**: divergence theorem on the closed, consistently oriented shell
  (``V = (1/6) Σ v₀·(v₁ × v₂)``), reported only for components that pass the watertightness
  check.
* **Planform**: span, area, MAC and aspect ratio from ``aeroforge.model.derived`` (exact for
  the linear loft), compared with the same quantities measured on the lofted leading/trailing
  edge lines (``span_mesh`` from the y–z arc length of the LE line; ``chord_surface_area``
  from the ruled surface between the LE and TE lines). The two agree to round-off for
  untwisted wings; twist that varies along the span makes the LE–TE ruled surface
  non-planar, so its area slightly exceeds the planform area (+8e-5 relative on the
  test-fixture tailplane with −2° root twist).
* **Body volume**: the model's analytic ``body_volume`` is reported next to the mesh volume.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from aeroforge.geometry.mesh import Mesh, TopologyReport
from aeroforge.model import (
    Aircraft,
    Geometry,
    aspect_ratio,
    body_volume,
    mean_aerodynamic_chord,
    planform_area,
    span,
)

__all__ = [
    "ComponentProperties",
    "PlanformCheck",
    "component_properties",
    "planform_checks",
]


@dataclass(frozen=True)
class ComponentProperties:
    name: str
    kind: str
    representation: str
    wetted_area: float
    """m² (gross, own shell)."""
    volume: float | None
    """m³, closed watertight components only."""
    analytic_volume: float | None
    """m³, ``aeroforge.model.body_volume`` for single-shape bodies, else None."""
    topology: TopologyReport


@dataclass(frozen=True)
class PlanformCheck:
    wing: str
    span: float
    area: float
    mac: float
    aspect_ratio: float
    span_mesh: float
    chord_surface_area: float


def _geometry(model: Aircraft | Geometry | None) -> Geometry | None:
    return model.geometry if isinstance(model, Aircraft) else model


def component_properties(
    mesh: Mesh, model: Aircraft | Geometry | None = None
) -> list[ComponentProperties]:
    """Wetted area, volume and topology of each top-level component.

    With ``model`` given, bodies also report the analytic ``aeroforge.model.body_volume``.
    """
    geo = _geometry(model)
    out = []
    for c in mesh.top_level():
        mask = mesh.group(c.name)
        topo = mesh.topology(mask)
        vol = mesh.volume(mask) if (c.closed and topo.watertight) else None
        ana = None
        if geo is not None and c.kind == "body" and c.name in geo.bodies:
            try:
                ana = body_volume(geo.bodies[c.name])
            except ValueError:
                ana = None
        out.append(
            ComponentProperties(c.name, c.kind, c.representation, mesh.area(mask), vol, ana, topo)
        )
    return out


def _arc_yz(p: np.ndarray) -> float:
    d = np.diff(p[:, 1:], axis=0)
    return float(math.fsum(np.hypot(d[:, 0], d[:, 1])))


def _ruled_area(le: np.ndarray, te: np.ndarray) -> float:
    """Area of the ruled surface between two polylines (two triangles per quad)."""
    a, b, c, d = le[:-1], le[1:], te[1:], te[:-1]
    t1 = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    t2 = 0.5 * np.linalg.norm(np.cross(c - a, d - a), axis=1)
    return float(math.fsum(t1) + math.fsum(t2))


def planform_checks(mesh: Mesh, model: Aircraft | Geometry) -> list[PlanformCheck]:
    """Model planform quantities next to the same quantities measured on the lofted lines."""
    geo = _geometry(model)
    assert geo is not None
    out = []
    lines = {ln.name: ln for ln in mesh.lines}
    for wid in sorted(geo.wings):
        w = geo.wings[wid]
        sfx = ".starboard" if w.symmetric else ""
        le = lines[f"{wid}{sfx}.leading_edge"].points
        te = lines[f"{wid}{sfx}.trailing_edge"].points
        k = 2.0 if w.symmetric else 1.0
        out.append(
            PlanformCheck(
                wid,
                span(w),
                planform_area(w),
                mean_aerodynamic_chord(w),
                aspect_ratio(w),
                k * _arc_yz(le),
                k * _ruled_area(le, te),
            )
        )
    return out
