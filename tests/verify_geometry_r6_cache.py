"""Round-6 verifier (§17): the verdict cache (C1–C5) and the prefilter counterexample (P1).

Criteria fixed in §17.1 before running. The exact crossing oracle is
``verify_geometry_r6_oracle.crossing_pairs`` (no code shared with ``mesh.py``).
"""

from __future__ import annotations

import math
import threading

import numpy as np
import pytest
import verify_geometry_r6_oracle as O

import aeroforge.geometry.mesh as mesh_mod
from aeroforge.geometry import MeshSettings, build_mesh
from aeroforge.geometry.mesh import checked_self_intersections, self_intersections
from aeroforge.testing import example_aircraft

FOILS = {f"n{c}": {"naca": c} for c in ("0012", "2412", "9405", "6440")}


def _counting(monkeypatch) -> list[int]:
    calls: list[int] = []
    real = mesh_mod.self_intersections

    def spy(v, t, *a, **k):
        calls.append(len(t))
        return real(v, t, *a, **k)

    monkeypatch.setattr(mesh_mod, "self_intersections", spy)
    mesh_mod._SI_CACHE.clear()
    return calls


def _pierce(shared: bool):
    """Two triangles: T2 passes through T1's interior and has a corner at T1's corner (0,0,0).
    With ``shared`` that corner is one vertex id (adjacent: not tested), otherwise two ids
    with identical coordinates (tested: one crossing)."""
    v = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0.2, 0.2, -1], [0.2, 0.2, 1], [0, 0, 0]], float)
    t = np.array([[0, 1, 2], [0 if shared else 5, 3, 4]])
    return v, t


# ============================================================================ C1
def test_c1_key_is_complete_unreferenced_vertices_do_not_matter(monkeypatch):
    calls = _counting(monkeypatch)
    m = build_mesh(example_aircraft(), MeshSettings())
    calls.clear()  # build_mesh checked (and cached) every wing
    t = m.triangles[m.group("main_wing")]
    v2 = m.vertices.copy()
    unused = np.setdiff1d(np.arange(len(v2)), np.unique(t))
    v2[unused] += 123.0  # other components moved: the check never reads them
    a = checked_self_intersections(m.vertices, t)
    b = checked_self_intersections(v2, t)
    assert a == b == self_intersections(v2, t)
    assert calls == []  # both are hits on build_mesh's entry: same ids, same referenced points


def test_c1_one_ulp_and_renumbering_are_new_keys(monkeypatch):
    calls = _counting(monkeypatch)
    m = build_mesh(example_aircraft(), MeshSettings())
    calls.clear()
    t = m.triangles[m.group("htail")]
    checked_self_intersections(m.vertices, t)  # hit (build_mesh's entry)
    v2 = m.vertices.copy()
    k = int(t[0, 0])
    v2[k, 1] = np.nextafter(v2[k, 1], np.inf)  # one ulp
    checked_self_intersections(v2, t)
    perm = np.random.default_rng(O.seed_of("r6-c1")).permutation(len(m.vertices))
    inv = np.empty_like(perm)
    inv[perm] = np.arange(len(perm))
    checked_self_intersections(m.vertices[perm], inv[t])  # same geometry, other ids
    assert len(calls) == 2  # the 1-ulp change and the renumbering are misses


def test_c1_adjacency_is_part_of_the_key():
    """Same coordinates, different vertex ids: the verdict differs and the cache keeps both."""
    mesh_mod._SI_CACHE.clear()
    vs, ts = _pierce(shared=True)
    vd, td = _pierce(shared=False)
    assert self_intersections(vs, ts) == 0 and self_intersections(vd, td) == 1
    assert checked_self_intersections(vs, ts) == 0
    assert checked_self_intersections(vd, td) == 1
    assert checked_self_intersections(vs, ts) == 0
    # the exact oracle agrees (it excludes pairs that share a vertex id)
    assert len(O.crossing_pairs(vd, td)) == 1 and len(O.crossing_pairs(vs, ts)) == 0


# ============================================================================ C3 / C4
def _small_wings(n: int, seed: str):
    rng = np.random.default_rng(O.seed_of(seed))
    out = []
    for _ in range(n):
        secs = O.panels([0, 0, 0], [(float(rng.uniform(-30, 120)), 1.0),
                                    (float(rng.uniform(60, 200)), float(rng.uniform(0.3, 1.0)))])
        m = build_mesh(O.wing_doc(secs, False, {"n0012": {"naca": "0012"}}),
                       MeshSettings(airfoil_intervals=8, spanwise_subdivisions=2))  # fmt: skip
        out.append((m.vertices, m.triangles[m.group("w")]))
    return out


def test_c3_memory_is_bounded_in_a_sweep():
    mesh_mod._SI_CACHE.clear()
    sizes = []
    for v, t in _small_wings(150, "r6-c3"):
        checked_self_intersections(v, t)
        sizes.append(len(mesh_mod._SI_CACHE))
    assert max(sizes) == mesh_mod._SI_CACHE_MAX == 64
    # an entry is a 32-byte digest and a Python int
    assert all(len(k) == 32 and isinstance(x, int) for k, x in mesh_mod._SI_CACHE.items())


def test_c4_threads_give_the_serial_verdicts():
    meshes = _small_wings(20, "r6-c4")
    serial = [self_intersections(v, t) for v, t in meshes]
    assert any(serial) and not all(serial)  # both verdicts occur
    mesh_mod._SI_CACHE.clear()
    errors: list[BaseException] = []
    wrong: list[tuple[int, int, int]] = []
    rng = np.random.default_rng(O.seed_of("r6-c4-order"))
    orders = [rng.integers(0, len(meshes), 200) for _ in range(16)]
    barrier = threading.Barrier(16)

    def work(order):
        try:
            barrier.wait()
            for i in order:
                got = checked_self_intersections(*meshes[int(i)])
                if got != serial[int(i)]:
                    wrong.append((int(i), got, serial[int(i)]))
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    th = [threading.Thread(target=work, args=(o,)) for o in orders]
    for x in th:
        x.start()
    for x in th:
        x.join()
    assert not errors and not wrong
    assert len(mesh_mod._SI_CACHE) <= 64


# ============================================================================ C5
@pytest.mark.parametrize(("numerical_error", "expected"), [("richardson", 9), ("off", 3)])
def test_c5_checks_per_graph_evaluation(monkeypatch, numerical_error, expected):
    """Example aircraft (3 lifting surfaces): base checked once (reused by the properties
    node), refined and coarse once each; with the estimate off only the base level."""
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    calls = _counting(monkeypatch)
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode),
                                NodeSpec("props", GeometryPropertiesNode,
                                         {"numerical_error": numerical_error})]), MemoryStore())  # fmt: skip
    eng.run(example_aircraft())
    assert len(calls) == expected


# ============================================================================ P1
def test_p1_single_slab_crossings_confirmed_by_the_exact_oracle():
    """9405 → 6440, −137.5° over one slab (§16.2): every one of the check's 545 pairs is an
    exact crossing deeper than 1e-7 m, and all lie in one panel (no non-adjacent panels)."""
    secs = [dict(le=[0, 0, 0], chord=1.0, twist=0.0, foil="n9405"),
            dict(le=[0, 1.5, 0], chord=1.0, twist=math.radians(-137.5), foil="n6440")]  # fmt: skip
    m = build_mesh(O.wing_doc(secs, False, FOILS),
                   MeshSettings(airfoil_intervals=40, spanwise_subdivisions=1))  # fmt: skip
    cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
    assert m.components[0].tags["self_intersecting"] == len(cp) == 545
    assert min(d for _, _, d in cp) > 1e-7
