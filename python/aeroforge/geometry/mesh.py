"""Triangle-mesh data structure for aircraft geometry, plus topology and integral properties.

Units are metres and coordinates are in the **structural frame** (x aft, y right, z up,
origin at the model datum), exactly as in the canonical model. Triangles are oriented
counter-clockwise seen from outside (outward normals) for closed components.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

__all__ = [
    "FRAME",
    "MAX_TOPOLOGY_VERTICES",
    "UNITS",
    "Component",
    "Marker",
    "Mesh",
    "MeshBuilder",
    "MeshTopologyLimitError",
    "Polyline",
    "SectionSet",
    "TopologyReport",
]

FRAME = "structural"
"""Coordinate frame name (docs/conventions.md): x aft, y right (starboard), z up."""
FRAME_AXES = "x aft, y right (starboard), z up; origin at the model datum"
UNITS = "m"

MAX_TOPOLOGY_VERTICES = 2**31
"""Largest vertex count :meth:`Mesh.topology` accepts: its directed-edge keys
``2 (lo · n + hi) + 1 ≤ 2 n² − 1`` must fit in int64 (``n ≤ 2³¹``)."""

_TOPOLOGY_BLOCK = 1 << 13
"""Triangles processed per block in :meth:`Mesh.topology` (bounds its temporaries)."""


class MeshTopologyLimitError(ValueError):
    """The mesh exceeds a documented size limit of :meth:`Mesh.topology`."""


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
    rectangles, whose corners are sharp). ``steps``: indices ``j`` such that rings ``j`` and
    ``j + 1`` are the two crossings C₁, C₂ of a trimmed wing joint, whose step face the mesh
    builds as the exposed area D₁ △ D₂ (verification R4-G2); the B-rep does the same
    (R5-G3).
    """

    component: str
    kind: Literal["airfoil", "body"]
    rings: np.ndarray
    smooth: bool = True
    steps: tuple[int, ...] = ()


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

    def _selected_triangle_blocks(
        self, mask: np.ndarray | None
    ) -> tuple[int, Iterable[np.ndarray]]:
        """Number of selected triangles and an iterator over them in blocks of at most
        :data:`_TOPOLOGY_BLOCK` rows, in selection order.

        A boolean mask of one entry per triangle is applied block by block, so no copy of
        the selection is made; any other index (integer arrays, slices…) selects with NumPy
        semantics first (a copy of the selected rows, 24 B per triangle).
        """
        t = self.triangles
        sel = None
        if mask is not None:
            mk = np.asarray(mask)
            if mk.dtype == np.bool_ and mk.shape == (len(t),):
                sel = mk
            else:
                t = t[mask]
        if t.ndim != 2 or t.shape[1] != 3:
            raise ValueError(f"selected triangles must have shape (m, 3), not {t.shape}")
        m = len(t) if sel is None else int(np.count_nonzero(sel))

        def blocks() -> Iterable[np.ndarray]:
            for s in range(0, len(t), _TOPOLOGY_BLOCK):
                b = t[s : s + _TOPOLOGY_BLOCK]
                yield b if sel is None else b[sel[s : s + _TOPOLOGY_BLOCK]]

        return m, blocks()

    def topology(self, mask: np.ndarray | None = None) -> TopologyReport:
        """Edge-based closedness / manifoldness / orientation check of selected triangles.

        Every directed edge ``(a, b)`` of a selected triangle becomes one int64 key
        ``2 (min(a, b) · n + max(a, b)) + [a > b]`` (``n`` = number of vertices), a bijection
        of ordered vertex pairs; ``key >> 1`` is the undirected edge. One in-place sort puts
        equal keys, and equal undirected edges, in consecutive runs: a run of length 1 of
        undirected keys is a boundary edge, a run longer than 2 a non-manifold edge, and a run
        longer than 1 of full keys an edge traversed twice in the same direction.

        Memory (issue #49): one int64 key per edge and two one-byte run-start flags per edge,
        about 30 B per selected triangle, plus 1 B per vertex and fixed-size block
        temporaries (:data:`_TOPOLOGY_BLOCK` triangles); no Python object per edge or face.

        Raises
        ------
        MeshTopologyLimitError
            The mesh has more than :data:`MAX_TOPOLOGY_VERTICES` vertices (the edge keys
            would overflow int64).
        IndexError
            A selected triangle references a vertex index outside ``[0, n_vertices)``, or its
            indices are not integers.
        ValueError
            The selection does not have shape (m, 3).
        """
        nv_all = len(self.vertices)
        if nv_all > MAX_TOPOLOGY_VERTICES:
            raise MeshTopologyLimitError(
                f"Mesh.topology supports at most MAX_TOPOLOGY_VERTICES = {MAX_TOPOLOGY_VERTICES} "
                f"vertices (int64 edge keys); this mesh has {nv_all}"
            )
        m, blocks = self._selected_triangle_blocks(mask)
        n = 3 * m
        nvk = np.int64(max(nv_all, 1))
        keys = np.empty(n, np.int64)
        used = np.zeros(nv_all, np.bool_)
        n_deg = 0
        thr = 0.0
        if m and nv_all:
            scale = float(np.ptp(self.vertices, axis=0).max()) or 1.0
            thr = (1e-14 * scale) ** 2
        off = 0
        for t in blocks:
            k = len(t)
            if not k:
                continue
            if not np.issubdtype(t.dtype, np.integer):
                raise IndexError(f"triangle vertex indices must be integers, not {t.dtype}")
            lo, hi = int(t.min()), int(t.max())
            if lo < 0 or hi >= nv_all:
                raise IndexError(
                    f"triangle vertex index {lo if lo < 0 else hi} is outside [0, {nv_all})"
                )
            t = t.astype(np.int64, copy=False)
            used[t] = True
            for j in range(3):
                p, q = t[:, j], t[:, (j + 1) % 3]
                out = keys[j * m + off : j * m + off + k]
                np.minimum(p, q, out=out)
                out *= nvk
                out += np.maximum(p, q)
                out <<= 1
                out += p > q
            deg = (t[:, 0] == t[:, 1]) | (t[:, 1] == t[:, 2]) | (t[:, 0] == t[:, 2])
            v = self.vertices[t]
            area = 0.5 * np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1)
            deg |= area <= thr
            n_deg += int(np.count_nonzero(deg))
            off += k
        nv = int(np.count_nonzero(used))
        del used
        keys.sort()
        # run-start flags (True at index 0 and at both sentinels n, n + 1): S for undirected
        # edges (key >> 1), D for directed edges (the full key)
        S = np.ones(n + 2, np.bool_)
        D = np.ones(n + 2, np.bool_)
        for s in range(1, n, 3 * _TOPOLOGY_BLOCK):
            e = min(s + 3 * _TOPOLOGY_BLOCK, n)
            cur, prev = keys[s:e], keys[s - 1 : e - 1]
            np.not_equal(cur, prev, out=D[s:e])
            np.not_equal(cur >> 1, prev >> 1, out=S[s:e])
        del keys
        first, second, third = S[:n], S[1 : n + 1], S[2:]
        n_edges = int(np.count_nonzero(first))
        return TopologyReport(
            n_vertices=nv,
            n_edges=n_edges,
            n_triangles=m,
            boundary_edges=int(np.count_nonzero(first & second)),
            nonmanifold_edges=int(np.count_nonzero(first & ~(second | third))),
            inconsistent_edges=int(np.count_nonzero(D[:n] & ~D[1 : n + 1])),
            degenerate_triangles=n_deg,
            euler_characteristic=nv - n_edges + m,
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


def _grid_pairs(lo: np.ndarray, hi: np.ndarray, cell: np.ndarray) -> np.ndarray:
    """Candidate pairs ``(i, j)`` (indices into ``lo``) of boxes that overlap.

    Uniform grid: each box (``lo``, ``hi`` ≥ 0) is entered in every cell it overlaps, pairs are
    formed within a cell and kept only in the first cell the two boxes share (the per-axis
    maximum of their first cells), so no global de-duplication is needed; then the boxes are
    tested for overlap. Expected cost O(n log n) for boxes of comparable size.
    """
    n = len(lo)
    i0 = np.floor(lo / cell).astype(np.int64)
    span = np.floor(hi / cell).astype(np.int64) - i0 + 1
    dims = (i0 + span).max(axis=0) + 1
    stride = np.array([dims[1] * dims[2], dims[2], 1], dtype=np.int64)
    per = np.prod(span, axis=1)
    owner = np.repeat(np.arange(n, dtype=np.int64), per)
    local = np.arange(len(owner), dtype=np.int64) - np.repeat(np.cumsum(per) - per, per)
    sx, sy = span[owner, 0], span[owner, 1]
    key = (
        (i0[owner, 0] + local % sx) * stride[0]
        + (i0[owner, 1] + (local // sx) % sy) * stride[1]
        + (i0[owner, 2] + local // (sx * sy))
    )
    order = np.argsort(key)
    key, owner = key[order], owner[order]
    start = np.r_[0, np.nonzero(key[1:] != key[:-1])[0] + 1]
    size = np.diff(np.r_[start, len(key)])
    later = np.repeat(start + size, size) - np.arange(len(key)) - 1  # partners after each entry
    first = np.repeat(np.arange(len(key)), later)
    second = first + 1 + (np.arange(len(first)) - np.repeat(np.cumsum(later) - later, later))
    a, b = owner[first], owner[second]
    keep = key[first] == np.maximum(i0[a], i0[b]) @ stride
    a, b = a[keep], b[keep]
    keep = np.all((lo[a] <= hi[b]) & (lo[b] <= hi[a]), axis=1)
    return np.stack([a[keep], b[keep]], axis=1)


def _edge_crosses(
    p0: np.ndarray, p1: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray, eps: float
) -> np.ndarray:
    """Segment p0–p1 crosses triangle abc transversally: end points strictly on opposite sides
    (beyond ``eps``) and the crossing point strictly inside (heights above each edge > eps)."""
    nrm = np.cross(b - a, c - a)
    ln = np.linalg.norm(nrm, axis=1)
    ok = ln > 0
    nrm = nrm / np.where(ok, ln, 1.0)[:, None]
    d0 = np.einsum("ij,ij->i", p0 - a, nrm)
    d1 = np.einsum("ij,ij->i", p1 - a, nrm)
    hit = ok & (d0 * d1 < 0) & (np.abs(d0) > eps) & (np.abs(d1) > eps)
    if not np.any(hit):
        return hit
    t = np.where(hit, d0 / np.where(hit, d0 - d1, 1.0), 0.0)
    x = p0 + t[:, None] * (p1 - p0)

    def height(p: np.ndarray, q: np.ndarray) -> np.ndarray:
        e = q - p
        le = np.linalg.norm(e, axis=1)
        return np.einsum("ij,ij->i", np.cross(e, x - p), nrm) / np.where(le > 0, le, 1.0)

    return hit & (height(b, c) > eps) & (height(c, a) > eps) & (height(a, b) > eps)


def self_intersections(vertices: np.ndarray, triangles: np.ndarray, rel_eps: float = 1e-9) -> int:
    """Number of non-adjacent triangle pairs that intersect transversally.

    Two triangles sharing no vertex intersect transversally when an edge of one passes
    through the other with its end points strictly on opposite sides and the crossing point
    strictly inside (both beyond ``rel_eps × max(size, 1 m)``, ``size`` the largest extent of
    the triangles). Triangles that share a vertex (adjacent faces) are not tested, and
    coplanar overlaps are not transversal. Broad phase: a uniform grid with per-axis cells of
    twice the median triangle extent (:func:`_grid_pairs`), then box overlap.
    """
    tri = np.asarray(triangles, np.int64).reshape(-1, 3)
    if len(tri) < 2:
        return 0
    v = np.asarray(vertices, float)
    p = v[tri]  # (m, 3, 3)
    lo, hi = p.min(axis=1), p.max(axis=1)
    size = float(np.max(hi.max(axis=0) - lo.min(axis=0)))
    eps = rel_eps * max(size, 1.0)
    lo, hi = lo - eps, hi + eps
    ext = hi - lo
    cell = np.maximum(2.0 * np.median(ext, axis=0), 1e-3 * max(size, 1e-300))
    pairs = _grid_pairs(lo - lo.min(axis=0), hi - lo.min(axis=0), cell)
    if not len(pairs):
        return 0
    i, j = pairs[:, 0], pairs[:, 1]
    ti, tj = tri[i], tri[j]
    shared = (ti[:, :, None] == tj[:, None, :]).any(axis=(1, 2))
    i, j = i[~shared], j[~shared]
    # plane-side rejection both ways: a transversal crossing needs a vertex strictly on each
    # side of the other triangle's plane
    nrm = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    ln = np.linalg.norm(nrm, axis=1)
    nrm = nrm / np.where(ln > 0, ln, 1.0)[:, None]
    off = np.einsum("ij,ij->i", nrm, p[:, 0])

    def straddles(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        d = np.einsum("pkj,pj->pk", p[b], nrm[a]) - off[a][:, None]
        return (d.max(axis=1) > eps) & (d.min(axis=1) < -eps) & (ln[a] > 0)

    keep = straddles(i, j)
    i, j = i[keep], j[keep]
    keep = straddles(j, i)
    i, j = i[keep], j[keep]
    hit = np.zeros(len(i), bool)
    for k in range(3):
        for first, second in ((i, j), (j, i)):
            e0, e1 = p[first, k], p[first, (k + 1) % 3]
            hit |= _edge_crosses(e0, e1, p[second, 0], p[second, 1], p[second, 2], eps)
    return int(np.sum(hit))


_SI_CACHE: OrderedDict[bytes, int] = OrderedDict()
_SI_CACHE_MAX = 64
_SI_LOCK = threading.Lock()


def checked_self_intersections(vertices: np.ndarray, triangles: np.ndarray) -> int:
    """:func:`self_intersections`, memoised by the exact content of its input.

    The result depends only on the triangles' vertex ids (adjacency) and their coordinates,
    so the key is the SHA-256 of both (binary64 coordinates, int64 ids): an identical rebuild
    (``geometry.properties`` rebuilds the base mesh ``geometry.mesh`` already checked) reuses
    the verdict, and any change of geometry or settings that moves a vertex or changes the
    triangulation is a different key, so a verdict cannot go stale. Least recently used
    entries beyond :data:`_SI_CACHE_MAX` are dropped; thread-safe.
    """
    tri = np.ascontiguousarray(np.asarray(triangles, np.int64).reshape(-1, 3), dtype="<i8")
    pts = np.ascontiguousarray(np.asarray(vertices, float)[tri], dtype="<f8")
    h = hashlib.sha256(b"self_intersections/1\0")
    h.update(np.int64(len(tri)).tobytes())
    h.update(tri.tobytes())
    h.update(pts.tobytes())
    key = h.digest()
    with _SI_LOCK:
        if key in _SI_CACHE:
            _SI_CACHE.move_to_end(key)
            return _SI_CACHE[key]
    hits = self_intersections(vertices, tri)
    with _SI_LOCK:
        _SI_CACHE[key] = hits
        while len(_SI_CACHE) > _SI_CACHE_MAX:
            _SI_CACHE.popitem(last=False)
    return hits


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

    def mark(self) -> int:
        """Position in the triangle list (for :meth:`triangles_since`)."""
        return len(self._t)

    def triangles_since(self, mark: int) -> tuple[np.ndarray, np.ndarray]:
        """All vertices and the triangles added after :meth:`mark` (global vertex ids)."""
        v = np.vstack(self._v) if self._v else np.zeros((0, 3))
        t = self._t[mark:]
        return v, (np.vstack(t) if t else np.zeros((0, 3), dtype=np.int64))

    def build(self) -> Mesh:
        v = np.vstack(self._v) if self._v else np.zeros((0, 3))
        t = np.vstack(self._t) if self._t else np.zeros((0, 3), dtype=np.int64)
        c = np.concatenate(self._c) if self._c else np.zeros(0, dtype=np.int32)
        return Mesh(
            v, t, c, self.components, self.markers, self.lines, self.warnings, self.sections
        )
