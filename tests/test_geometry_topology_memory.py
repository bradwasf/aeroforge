"""Issue #49: ``Mesh.topology`` with compact int64 edge keys (one in-place sort, run-start
flags) instead of per-call (3m, 2) edge copies, two ``np.unique`` sorts and an (m, 3, 3)
vertex gather.

Tolerances were fixed before the first run:
- topology reports are integers and must equal the reference exactly;
- peak traced memory of one call on a 400 000-triangle closed torus is at most 60 B per
  triangle. Derivation: 8 B × 3 edge keys + 2 × 1 B × 3 run-start flags = 30 B, plus 1 B
  per vertex (0.5 B per triangle on a torus) and fixed block temporaries (≈ 1.5 MB for
  8192 triangles, ≈ 4 B per triangle at this size), so about 35 B; 60 B leaves room for a
  sort implementation that allocates a buffer, and is far below the 357 B per triangle the
  previous implementation measured on the same mesh (issue #49 target: well under 100 B).
"""

from __future__ import annotations

import tracemalloc
from collections import Counter

import numpy as np
import pytest

import aeroforge.geometry.mesh as mesh_mod
from aeroforge.geometry.mesh import (
    MAX_TOPOLOGY_VERTICES,
    Mesh,
    MeshTopologyLimitError,
    TopologyReport,
)


def _mesh(v, t) -> Mesh:
    t = np.asarray(t)
    return Mesh(np.asarray(v, float), t, np.zeros(len(t), np.int32), [])


def _torus(n: int, k: int) -> Mesh:
    """Closed, consistently oriented n × k torus grid (2nk triangles, genus 1, χ = 0)."""
    i, j = np.meshgrid(np.arange(n), np.arange(k), indexing="ij")
    u, w = 2 * np.pi * i.ravel() / n, 2 * np.pi * j.ravel() / k
    rr = 1.0 + 0.3 * np.cos(w)
    v = np.stack([rr * np.cos(u), rr * np.sin(u), 0.3 * np.sin(w)], axis=1)
    a, b = (i * k + j).ravel(), (((i + 1) % n) * k + j).ravel()
    c, d = (((i + 1) % n) * k + (j + 1) % k).ravel(), (i * k + (j + 1) % k).ravel()
    t = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)]).astype(np.int64)
    return _mesh(v, t)


def _counter_topology(mesh: Mesh, mask=None) -> TopologyReport:
    """Independent reference: Python Counters over vertex-index tuples, triangle by triangle
    (the definitions in TopologyReport's docstrings, with the same zero-area threshold)."""
    tri = mesh.triangles if mask is None else mesh.triangles[mask]
    und: Counter = Counter()
    dirc: Counter = Counter()
    verts: set[int] = set()
    deg = 0
    thr = ((1e-14 * (float(np.ptp(mesh.vertices, axis=0).max()) or 1.0)) ** 2) if len(tri) else 0
    for a, b, c in tri.tolist():
        verts.update((a, b, c))
        for p, q in ((a, b), (b, c), (c, a)):
            und[(min(p, q), max(p, q))] += 1
            dirc[(p, q)] += 1
        pts = mesh.vertices[[a, b, c]]
        cr = np.cross((pts[1] - pts[0])[None], (pts[2] - pts[0])[None])
        area = 0.5 * np.linalg.norm(cr, axis=1)[0]
        deg += a == b or b == c or a == c or area <= thr
    nv, ne = len(verts), len(und)
    return TopologyReport(
        nv, ne, len(tri), sum(x == 1 for x in und.values()), sum(x > 2 for x in und.values()),
        sum(x > 1 for x in dirc.values()), int(deg), nv - ne + len(tri),
    )  # fmt: skip


def _adversarial(rng: np.random.Generator) -> Mesh:
    """Random soups or a torus, with flipped, duplicated, index- and area-degenerate
    triangles, a second component, unreferenced vertices and a non-manifold fan."""
    if rng.random() < 0.4:
        base = _torus(int(rng.integers(3, 8)), int(rng.integers(3, 8)))
        v, t = base.vertices, base.triangles.copy()
    else:
        nv = int(rng.integers(1, 40))
        v, t = rng.normal(size=(nv, 3)), rng.integers(0, nv, size=(int(rng.integers(0, 80)), 3))
    if len(t):
        f = rng.random(len(t)) < 0.2
        t[f] = t[f, ::-1]
        t = np.concatenate([t, t[rng.integers(0, len(t), int(rng.integers(0, 6)))]])
        r = rng.integers(0, len(t), 2)
        t[r, 1] = t[r, 0]
    b0 = len(v)  # collinear and coincident-vertex triangles (zero area, distinct indices)
    v = np.concatenate([v, [[0, 0, 0], [1, 1, 1], [2, 2, 2], [1, 1, 1]]])
    t = np.concatenate([t, [[b0, b0 + 1, b0 + 2], [b0 + 1, b0 + 3, b0 + 2]]])
    if rng.random() < 0.5:  # second component and unreferenced vertices
        t = np.concatenate([t, t + len(v)])
        v = np.concatenate([v, v + 5.0, rng.normal(size=(3, 3))])
    b0 = len(v)  # three triangles on one edge: non-manifold fan
    v = np.concatenate([v, rng.normal(size=(5, 3))])
    t = np.concatenate([t, [[b0, b0 + 1, b0 + q] for q in (2, 3, 4)]])
    return _mesh(v, t.astype(np.int32 if rng.random() < 0.3 else np.int64))


@pytest.mark.parametrize("block", [1, 3, 7, 1 << 13])
def test_topology_equals_counter_reference_on_adversarial_meshes(monkeypatch, block):
    # small blocks put block and run boundaries everywhere
    monkeypatch.setattr(mesh_mod, "_TOPOLOGY_BLOCK", block)
    rng = np.random.default_rng(49)
    seen = Counter()
    for _ in range(150):
        m = _adversarial(rng)
        n = len(m.triangles)
        masks = [None, np.zeros(n, bool), rng.random(n) < 0.5, rng.integers(0, n, size=12)]
        for mask in masks:
            r = m.topology(mask)
            assert r == _counter_topology(m, mask)
            seen.update(
                k for k in ("boundary_edges", "nonmanifold_edges", "inconsistent_edges",
                            "degenerate_triangles") if getattr(r, k)
            )  # fmt: skip
    # every defect class was exercised
    assert min(seen.values()) > 0 and len(seen) == 4


def test_closed_torus_and_flips():
    m = _torus(9, 7)
    r = m.topology()
    assert r == TopologyReport(63, 189, 126, 0, 0, 0, 0, 0) and r.watertight
    t = m.triangles.copy()
    t[0] = t[0, ::-1]  # one flipped triangle: its 3 edges become same-direction duplicates
    assert _mesh(m.vertices, t).topology().inconsistent_edges == 3
    assert _mesh(m.vertices, np.zeros((0, 3), np.int64)).topology() == TopologyReport(
        0, 0, 0, 0, 0, 0, 0, 0
    )


@pytest.mark.parametrize("bad", [-1, 4])
def test_out_of_range_vertex_index_is_an_index_error(bad):
    m = _mesh(np.eye(4, 3), [[0, 1, 2], [0, 2, bad]])
    with pytest.raises(IndexError, match="outside"):
        m.topology()
    # a deselected bad triangle is not inspected
    assert m.topology(np.array([True, False])).n_triangles == 1


def test_vertex_limit_is_typed_and_matches_the_int64_key_bound(monkeypatch):
    # largest key 2 (lo n + hi) + 1 with lo = hi = n − 1 is 2n² − 1; at n = 2³¹ it is 2⁶³ − 1
    n = MAX_TOPOLOGY_VERTICES
    assert 2 * ((n - 1) * n + (n - 1)) + 1 == 2**63 - 1
    monkeypatch.setattr(mesh_mod, "MAX_TOPOLOGY_VERTICES", 3)
    with pytest.raises(MeshTopologyLimitError, match="at most MAX_TOPOLOGY_VERTICES = 3"):
        _mesh(np.eye(4, 3), [[0, 1, 2]]).topology()
    assert issubclass(MeshTopologyLimitError, ValueError)


def test_peak_memory_per_triangle():
    m = _torus(400, 500)  # 400 000 triangles, 200 000 vertices
    expected = m.topology()
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        base = tracemalloc.get_traced_memory()[0]
        r = m.topology()
        peak = tracemalloc.get_traced_memory()[1] - base
    finally:
        tracemalloc.stop()
    assert r == expected and r.watertight and r.euler_characteristic == 0
    per_tri = peak / m.n_triangles
    assert per_tri <= 60.0, f"{per_tri:.1f} B per triangle"
