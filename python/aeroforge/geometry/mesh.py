"""Triangle-mesh data structure for aircraft geometry, plus topology and integral properties.

Units are metres and coordinates are in the **structural frame** (x aft, y right, z up,
origin at the model datum), exactly as in the canonical model. Triangles are oriented
counter-clockwise seen from outside (outward normals) for closed components.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

__all__ = [
    "FRAME",
    "UNITS",
    "Component",
    "Marker",
    "Mesh",
    "MeshBuilder",
    "Polyline",
    "SectionSet",
    "TopologyReport",
]

FRAME = "structural"
"""Coordinate frame name (docs/conventions.md): x aft, y right (starboard), z up."""
FRAME_AXES = "x aft, y right (starboard), z up; origin at the model datum"
UNITS = "m"

ComponentKind = Literal["lifting_surface", "control_surface", "body", "rotor_blade", "rotor_disk"]


@dataclass(frozen=True)
class Component:
    """A labelled group of triangles.

    ``parent`` links a patch (control surface) to the component whose closed shell it is part
    of; integral properties of closed shells are reported for top-level components including
    their child patches.
    """

    name: str
    kind: ComponentKind
    source: str
    """JSON pointer of the model object this component was built from."""
    parent: str | None = None
    closed: bool = True
    """True if the component (with its children) is meant to be a closed shell."""
    representation: Literal["loft", "disk"] = "loft"
    tags: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Marker:
    """A point of interest (landing-gear contact, rotor hub…), structural frame, m."""

    name: str
    kind: str
    position: tuple[float, float, float]
    source: str
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Polyline:
    """A polyline (e.g. control-surface hinge line), structural frame, m."""

    name: str
    kind: str
    points: np.ndarray
    component: str
    source: str


@dataclass(frozen=True)
class SectionSet:
    """Ordered loft rings of one shell, kept for B-rep (STEP) reconstruction.

    ``rings`` has shape (stations, points, 3) in the structural frame. ``kind`` is
    ``"airfoil"`` (Selig-ordered rings: upper TE → LE → lower TE; the TE base closes the
    ring) or ``"body"`` (periodic rings; zero-size rings are apex points). ``smooth`` says
    whether a smooth curve through the ring points represents the section (False for
    rectangles, whose corners are sharp).
    """

    component: str
    kind: Literal["airfoil", "body"]
    rings: np.ndarray
    smooth: bool = True


@dataclass(frozen=True)
class TopologyReport:
    """Edge-based topology check of a set of triangles."""

    n_vertices: int
    n_edges: int
    n_triangles: int
    boundary_edges: int
    """Undirected edges used by exactly one triangle (0 for a closed surface)."""
    nonmanifold_edges: int
    """Undirected edges used by more than two triangles."""
    inconsistent_edges: int
    """Edges traversed twice in the same direction (inconsistent orientation)."""
    degenerate_triangles: int
    """Triangles with repeated vertex indices or zero area."""
    euler_characteristic: int
    """V − E + F over referenced vertices (2 for a closed genus-0 shell)."""

    @property
    def watertight(self) -> bool:
        """Non-empty, closed, edge-manifold, consistently oriented, no degenerate triangles.

        An empty triangle set has no boundary edges but encloses nothing; it is not watertight.
        """
        return (
            self.n_triangles > 0
            and self.boundary_edges == 0
            and self.nonmanifold_edges == 0
            and self.inconsistent_edges == 0
            and self.degenerate_triangles == 0
        )


@dataclass
class Mesh:
    """Indexed triangle mesh with per-triangle component labels.

    Attributes
    ----------
    vertices : (n, 3) float64
        Structural frame, metres.
    triangles : (m, 3) int64
        Vertex indices, counter-clockwise seen from outside.
    triangle_component : (m,) int32
        Index into ``components`` for each triangle.
    """

    vertices: np.ndarray
    triangles: np.ndarray
    triangle_component: np.ndarray
    components: list[Component]
    markers: list[Marker] = field(default_factory=list)
    lines: list[Polyline] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sections: list[SectionSet] = field(default_factory=list)
    """Loft rings per shell (not part of :meth:`sha256`; derived data for CAD export)."""
    frame: str = FRAME
    units: str = UNITS

    # --- basic geometry ---------------------------------------------------------------
    @property
    def n_vertices(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def n_triangles(self) -> int:
        return int(self.triangles.shape[0])

    def _cross(self) -> np.ndarray:
        v = self.vertices[self.triangles]
        return np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])

    @property
    def triangle_areas(self) -> np.ndarray:
        """Area of each triangle (m²)."""
        return 0.5 * np.linalg.norm(self._cross(), axis=1)

    @property
    def face_normals(self) -> np.ndarray:
        """Unit outward normal of each triangle (zero for degenerate triangles)."""
        c = self._cross()
        n = np.linalg.norm(c, axis=1, keepdims=True)
        return np.divide(c, n, out=np.zeros_like(c), where=n > 0)

    def vertex_normals(self) -> np.ndarray:
        """Area-weighted average of incident face normals (unit; smooth across creases)."""
        acc = np.zeros_like(self.vertices)
        c = self._cross()
        for k in range(3):
            np.add.at(acc, self.triangles[:, k], c)
        n = np.linalg.norm(acc, axis=1, keepdims=True)
        return np.divide(acc, n, out=np.zeros_like(acc), where=n > 0)

    def bounds(self) -> tuple[np.ndarray, np.ndarray] | None:
        """Axis-aligned bounds (min, max) of referenced vertices (m); None for an empty mesh.

        Without triangles, all vertices count (a mesh with neither has no bounds).
        """
        used = self.vertices[np.unique(self.triangles)] if self.n_triangles else self.vertices
        if not len(used):
            return None
        return used.min(axis=0), used.max(axis=0)

    # --- selection --------------------------------------------------------------------
    def component_index(self, name: str) -> int:
        for i, c in enumerate(self.components):
            if c.name == name:
                return i
        raise KeyError(name)

    def group(self, name: str) -> np.ndarray:
        """Boolean triangle mask of component ``name`` and its child patches."""
        idx = [i for i, c in enumerate(self.components) if c.name == name or c.parent == name]
        return np.isin(self.triangle_component, idx)

    def top_level(self) -> list[Component]:
        return [c for c in self.components if c.parent is None]

    def submesh(self, mask: np.ndarray) -> Mesh:
        """Triangles selected by ``mask`` with compacted vertices and the same components."""
        tri = self.triangles[mask]
        used, inv = np.unique(tri, return_inverse=True)
        return Mesh(
            self.vertices[used],
            inv.reshape(-1, 3).astype(np.int64),
            self.triangle_component[mask],
            list(self.components),
            frame=self.frame,
            units=self.units,
        )

    # --- integral properties ----------------------------------------------------------
    def area(self, mask: np.ndarray | None = None) -> float:
        """Surface area (m²) of the selected triangles."""
        a = self.triangle_areas
        return float(np.sum(a if mask is None else a[mask]))

    def volume(self, mask: np.ndarray | None = None) -> float:
        """Enclosed volume (m³) by the divergence theorem, ``V = (1/6) Σ v₀·(v₁ × v₂)``.

        Exact for the polyhedron when the selected triangles form a closed, consistently
        oriented surface (check :meth:`topology`); positive for outward orientation.
        """
        tri = self.triangles if mask is None else self.triangles[mask]
        v = self.vertices[tri]
        # translate to the centroid to reduce cancellation for bodies far from the origin
        o = v.reshape(-1, 3).mean(axis=0) if len(v) else np.zeros(3)
        v = v - o
        return float(np.sum(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))) / 6.0)

    def projected_area(self, direction: Iterable[float], mask: np.ndarray | None = None) -> float:
        """Shadow area (m²) on the plane normal to ``direction``: ``½ Σ |n̂·d̂| A``.

        Equals the projected (planform) area when every line parallel to ``direction`` meets
        the closed surface at most twice (true for an untwisted planar wing seen along its
        normal).
        """
        d = np.asarray(list(direction), dtype=float)
        d = d / np.linalg.norm(d)
        c = self._cross()
        if mask is not None:
            c = c[mask]
        return float(0.25 * np.sum(np.abs(c @ d)))

    def topology(self, mask: np.ndarray | None = None) -> TopologyReport:
        """Edge-based closedness / manifoldness / orientation check of selected triangles."""
        tri = self.triangles if mask is None else self.triangles[mask]
        m = len(tri)
        e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]).astype(np.int64)
        # each (directed / undirected) edge as one int64 key: 1-D unique is ~10× faster than
        # np.unique(axis=0) on pairs and gives the same counts (nv² < 2⁶³ for nv < 3e9)
        nv_all = np.int64(max(len(self.vertices), 1))
        lo, hi = np.minimum(e[:, 0], e[:, 1]), np.maximum(e[:, 0], e[:, 1])
        _, cnt = np.unique(lo * nv_all + hi, return_counts=True)
        _, dcnt = np.unique(e[:, 0] * nv_all + e[:, 1], return_counts=True)
        deg = (tri[:, 0] == tri[:, 1]) | (tri[:, 1] == tri[:, 2]) | (tri[:, 0] == tri[:, 2])
        if m:
            v = self.vertices[tri]
            area = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
            scale = float(np.ptp(self.vertices, axis=0).max()) or 1.0
            deg |= area <= (1e-14 * scale) ** 2
        nv = len(np.unique(tri)) if m else 0
        return TopologyReport(
            n_vertices=nv,
            n_edges=len(cnt),
            n_triangles=m,
            boundary_edges=int(np.sum(cnt == 1)),
            nonmanifold_edges=int(np.sum(cnt > 2)),
            inconsistent_edges=int(np.sum(dcnt > 1)),
            degenerate_triangles=int(np.sum(deg)),
            euler_characteristic=nv - len(cnt) + m,
        )

    # --- identity ---------------------------------------------------------------------
    def sha256(self) -> str:
        """SHA-256 of the canonical binary content (vertices as little-endian f64, triangles
        as i64, component ids as i32, then component names/kinds/parents)."""
        h = hashlib.sha256()
        h.update(b"aeroforge.mesh/1\0")
        h.update(np.ascontiguousarray(self.vertices, dtype="<f8").tobytes())
        h.update(np.ascontiguousarray(self.triangles, dtype="<i8").tobytes())
        h.update(np.ascontiguousarray(self.triangle_component, dtype="<i4").tobytes())
        for c in self.components:
            h.update(f"{c.name}\0{c.kind}\0{c.parent or ''}\0{c.representation}\0".encode())
        for mk in self.markers:
            h.update(f"{mk.name}\0{mk.kind}\0{mk.position!r}\0".encode())
        for ln in self.lines:
            h.update(f"{ln.name}\0".encode())
            h.update(np.ascontiguousarray(ln.points, dtype="<f8").tobytes())
        return h.hexdigest()


class MeshBuilder:
    """Accumulates vertices/triangles for several components into one :class:`Mesh`."""

    def __init__(self) -> None:
        self._v: list[np.ndarray] = []
        self._t: list[np.ndarray] = []
        self._c: list[np.ndarray] = []
        self._nv = 0
        self.components: list[Component] = []
        self.markers: list[Marker] = []
        self.lines: list[Polyline] = []
        self.warnings: list[str] = []
        self.sections: list[SectionSet] = []

    def add_component(self, comp: Component) -> int:
        if any(c.name == comp.name for c in self.components):
            raise ValueError(f"duplicate component name {comp.name!r}")
        self.components.append(comp)
        return len(self.components) - 1

    def add_vertices(self, v: np.ndarray) -> int:
        """Append vertices; returns the index offset of the first one."""
        v = np.asarray(v, dtype=float).reshape(-1, 3)
        off = self._nv
        self._v.append(v)
        self._nv += len(v)
        return off

    def add_triangles(self, tri: np.ndarray, comp: np.ndarray | int) -> None:
        tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
        cid = np.broadcast_to(np.asarray(comp, dtype=np.int32), (len(tri),)).copy()
        self._t.append(tri)
        self._c.append(cid)

    def build(self) -> Mesh:
        v = np.vstack(self._v) if self._v else np.zeros((0, 3))
        t = np.vstack(self._t) if self._t else np.zeros((0, 3), dtype=np.int64)
        c = np.concatenate(self._c) if self._c else np.zeros(0, dtype=np.int32)
        return Mesh(
            v, t, c, self.components, self.markers, self.lines, self.warnings, self.sections
        )
