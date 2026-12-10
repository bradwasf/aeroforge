"""Geometric properties from the mesh, with analytic cross-checks against the model.

* **Wetted area** of a component: sum of its triangle areas (including child control-surface
  patches, tip caps and trailing-edge bases). It is the *gross* area of the component's own
  closed shell — intersections with other components (wing–fuselage junction) are **not**
  removed.
* **Volume**: divergence theorem on the closed, consistently oriented shell
  (``V = (1/6) Σ v₀·(v₁ × v₂)``), reported only for components that pass the watertightness
  check — except degenerate bodies (no segment encloses volume), which are empty,
  flagged, never watertight, and report the exact volume 0.
* **Planform**: span, area, MAC and aspect ratio from ``aeroforge.model.derived`` (exact for
  the linear loft), compared with the same quantities measured on the lofted leading/trailing
  edge lines (``span_mesh`` from the y–z arc length of the LE line; ``chord_surface_area``
  from the ruled surface between the LE and TE lines). The two agree to round-off for
  untwisted wings; twist that varies along the span makes the LE–TE ruled surface
  non-planar, so its area slightly exceeds the planform area (+8e-5 relative on the
  test-fixture tailplane with −2° root twist).
* **Body volume**: the model's analytic ``body_volume`` is reported next to the mesh volume.
* **Numerical error** (D-015 §3a): two-level Richardson extrapolation. The lofted areas and
  volumes converge as ``Q(h) = Q* + C h^p + O(h^{p+1})`` with formal order ``p = 2`` (piecewise
  linear interpolation of a smooth surface; observed orders 2.000 for wing wetted area and
  1.998 for body volume in validation/reports/geometry*.md). With ``Q(h/2)`` from a mesh in
  which every resolution count is doubled (:func:`refined_settings`), eliminating ``C``
  gives the error of the reported value ``Q(h) − Q* ≈ (Q(h) − Q(h/2)) · r^p / (r^p − 1)``,
  ``r = 2`` (factor 4/3). The reported magnitude adds the floating-point summation bound
  ``N ε Σ|terms|`` (``N`` triangles, ``ε`` = 2.2e-16), so it is never 0 for a non-empty
  component. Validity on piecewise-smooth geometry: the area and volume integrands are
  smooth inside every refinement cell except at kinks, and kinks never lie inside a cell —
  wing sections (kinks, the symmetric root) are always loft stations at every resolution,
  each panel is a smooth surface trimmed by its joints' mitre planes (``loft.py``), body
  stations are always rings, and rectangle corners are always ring points (K ≡ 0 mod 8).
  So both levels discretise the same piecewise-smooth surface and the O(h²) expansion
  holds per smooth piece; measured estimate/true-error ratios are 0.99–1.00 on kinked wings
  (80° winglet, 36° kink with 28.6° twist, symmetric V with a kink; validation/reports/
  geometry-verification.md §10). Reported as ``unquantified`` (null, with the reason)
  instead of a number: components without triangles or missing from the refined mesh,
  wings whose mitre trim exceeds half a panel (``mitre_fold_risk``: the surface may fold,
  and the asymptotic range is not established), and everything when
  ``numerical_error = "off"``. Coarse meshes outside the asymptotic range can still be
  mis-estimated (coarsest allowed settings: ratio 0.86 for a smooth wing).
  Cost: one extra loft and property pass on a mesh with every resolution count doubled
  (≈ 3–4× the triangles). Measured on macOS arm64 (18 cores, load average ≈ 10): +17 ms
  for ``geometry.properties`` in the graph (median of 15; 15 ms → 32 ms) and +20 ms
  isolated for the example aircraft at default settings (5 678 → 18 118 triangles); +207 ms
  on a 54 594-triangle mesh (total wall time 4.2× that of the base loft and properties).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from aeroforge.geometry.loft import MeshSettings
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
    "RESOLUTION_FIELDS",
    "RICHARDSON_ORDER",
    "RICHARDSON_RATIO",
    "ComponentProperties",
    "NumericalError",
    "PlanformCheck",
    "component_properties",
    "planform_checks",
    "refined_settings",
    "richardson_errors",
]

#: Mesh-resolution counts doubled for the refined (h/2) mesh of the Richardson estimate.
RESOLUTION_FIELDS = (
    "airfoil_intervals",
    "spanwise_subdivisions",
    "body_segments",
    "body_subdivisions",
    "blade_subdivisions",
    "disk_segments",
)
RICHARDSON_RATIO = 2.0
"""Refinement ratio r = h / h_fine."""
RICHARDSON_ORDER = 2.0
"""Formal order p of the area / volume discretisation error."""
_EPS = float(np.finfo(float).eps)


@dataclass(frozen=True)
class ComponentProperties:
    name: str
    kind: str
    representation: str
    wetted_area: float
    """m² (gross, own shell)."""
    volume: float | None
    """m³, closed watertight components; exactly 0 for components tagged ``degenerate``
    (no cross-section area); None otherwise."""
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
        if c.closed and topo.watertight:
            vol: float | None = mesh.volume(mask)
        elif c.tags.get("degenerate"):
            vol = 0.0  # exact: no cross-section area (flagged, not watertight)
        else:
            vol = None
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


# ----------------------------------------------------------------------------------------
# numerical error (Richardson extrapolation)
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class NumericalError:
    """Estimated magnitude of the numerical error of one component's reported properties."""

    name: str
    wetted_area: float | None
    """m²; |Richardson estimate| + summation round-off bound. None if unquantified."""
    volume: float | None
    """m³; same, for the volume. None when no volume is reported or it is unquantified."""
    wetted_area_richardson: float | None
    """m²; Richardson-extrapolated wetted area ``Q(h) − (Q(h) − Q(h/2))·r^p/(r^p − 1)``."""
    volume_richardson: float | None
    """m³; Richardson-extrapolated volume."""
    method: str
    """``"richardson"`` or ``"unquantified"`` (with the reason after a colon)."""


def refined_settings(settings: MeshSettings) -> MeshSettings:
    """``settings`` with every resolution count in :data:`RESOLUTION_FIELDS` doubled (h/2).

    Built without validation so the refined mesh may exceed the user-facing upper limits;
    cosine chordwise stations of ``2n`` intervals contain those of ``n``.
    """
    d = settings.model_dump()
    for k in RESOLUTION_FIELDS:
        d[k] = 2 * d[k]
    return MeshSettings.model_construct(**d)


def _abs_volume_terms(mesh: Mesh, mask: np.ndarray) -> float:
    v = mesh.vertices[mesh.triangles[mask]]
    if not len(v):
        return 0.0
    v = v - v.reshape(-1, 3).mean(axis=0)
    return float(np.sum(np.abs(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))))) / 6


def richardson_errors(
    mesh: Mesh, props: list[ComponentProperties], fine: Mesh
) -> list[NumericalError]:
    """Two-level Richardson error estimate of ``props`` (from ``mesh``) using ``fine``.

    ``fine`` must be the same geometry lofted with :func:`refined_settings`. Components with
    no triangles, or absent / not closed in ``fine``, are reported ``unquantified``.
    """
    factor = RICHARDSON_RATIO**RICHARDSON_ORDER / (RICHARDSON_RATIO**RICHARDSON_ORDER - 1.0)
    fine_props = {p.name: p for p in component_properties(fine)}
    out = []
    for p in props:
        mask = mesh.group(p.name)
        n = int(np.sum(mask))
        f = fine_props.get(p.name)
        comp = next(c for c in mesh.components if c.name == p.name)
        reason = None
        if n == 0:
            reason = "no triangles"
        elif f is None:
            reason = "component missing from the refined mesh"
        elif comp.tags.get("mitre_fold_risk"):
            # a joint trims more than half of a panel: the trimmed surface may fold back on
            # itself, and the asymptotic O(h²) behaviour that the estimate relies on is not
            # established for that case
            reason = (
                "mitre trim exceeds half a panel at section(s) "
                f"{comp.tags['mitre_fold_risk']} (surface may fold)"
            )
        if reason is not None:
            out.append(NumericalError(p.name, None, None, None, None, f"unquantified: {reason}"))
            continue
        d_area = (p.wetted_area - f.wetted_area) * factor
        area_err = abs(d_area) + n * _EPS * p.wetted_area
        vol_err = vol_rich = None
        if p.volume is not None and f.volume is not None:
            d_vol = (p.volume - f.volume) * factor
            vol_err = abs(d_vol) + n * _EPS * _abs_volume_terms(mesh, mask)
            vol_rich = p.volume - d_vol
        out.append(
            NumericalError(
                p.name, area_err, vol_err, p.wetted_area - d_area, vol_rich, "richardson"
            )
        )
    return out
