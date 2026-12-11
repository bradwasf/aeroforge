"""Whole-wing validity and how an invalid wing is reported (verification R4-G1, R4-G3, R4-G4;
validation/reports/geometry-verification.md §13–§14).

R4-G1: the joint checks only see adjacent panels, so a wing whose panels pass through each
other away from a joint used to report a volume and an error estimate. After lofting, every
wing is checked for transversal intersections between triangles that share no vertex
(``mesh.self_intersections``, uniform-grid broad phase); a hit makes the wing an invalid (open)
shell, like an invalid joint. Independent reference: the verifier's brute-force edge–triangle
test (``verify_geometry_r4_oracle.self_intersections``), which tests every edge against every
triangle.

R4-G3: both nodes report an invalid wing the same way, and it is left out of the total.
R4-G4: an estimate without the coarse level is never labelled ``richardson``.
"""

from __future__ import annotations

import itertools

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
import verify_geometry_r4_oracle as O
from geometry_cases import doc

from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.mesh import _grid_pairs, self_intersections
from aeroforge.geometry.properties import (
    TWO_LEVEL_UNCHECKED,
    coarsened_settings,
    refined_settings,
    richardson_errors,
)
from aeroforge.testing import example_aircraft


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    errs = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    return m, props, errs


# the verifier's minimal reproducer: +y 3 m, then 100° up 0.4 m, then 230° (back and down)
U_TURN = V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012")
# high-camber wings found by the implementer's seeded search (§14; the verifier's seeds 300133
# and 300359 come from a generator that is not in the repository): every joint is valid, but
# a later panel passes through an earlier one (900288), or the outboard panel of a symmetric
# wing folds back through the mirrored half (900997)
CAMBER_900288 = [
    {"le": [0.0, 0.0, 0.0], "chord": 0.6008, "twist": -0.0326, "foil": "8509"},
    {"le": [-0.0541, 0.5987, 0.1062], "chord": 0.4026, "twist": -0.2227, "foil": "7210"},
    {"le": [-0.0448, 0.5322, -0.1595], "chord": 0.5187, "twist": 0.0777, "foil": "8514"},
    {"le": [0.2729, 0.184, 0.397], "chord": 0.3075, "twist": 0.0183, "foil": "8210"},
]
CAMBER_900997 = [
    {"le": [0.0, 0.0, 0.0], "chord": 1.3896, "twist": 0.018, "foil": "7215"},
    {"le": [1.9785, 2.6564, 0.3738], "chord": 1.4621, "twist": -0.2524, "foil": "7617"},
    {"le": [1.7595, 0.7426, 2.9489], "chord": 1.591, "twist": -0.6249, "foil": "6613"},
]


# ------------------------------------------------------------------ the check itself
def test_crossing_triangles_are_counted_and_adjacent_or_coplanar_ones_are_not():
    v = np.array(
        [
            [0, 0, 0], [1, 0, 0], [0, 1, 0],  # triangle in z = 0
            [0.2, 0.2, -1], [0.2, 0.2, 1], [1.5, 1.5, 0.5],  # pierces it
            [0, 0, 0], [0, -1, 0], [1, 0, 1],  # shares vertex 0's position (welded id below)
            [0.1, 0.1, 0], [0.6, 0.1, 0], [0.1, 0.6, 0],  # coplanar overlap
        ],
        float,
    )  # fmt: skip
    assert self_intersections(v, [[0, 1, 2], [3, 4, 5]]) == 1
    assert self_intersections(v, [[0, 1, 2], [0, 7, 8]]) == 0  # adjacent (shared vertex)
    assert self_intersections(v, [[0, 1, 2], [9, 10, 11]]) == 0  # coplanar: not transversal
    assert self_intersections(v, [[0, 1, 2], [3, 4, 5], [0, 7, 8], [9, 10, 11]]) >= 1


def test_closed_convex_shell_has_no_self_intersection():
    # UV sphere, 64 × 32: many thin triangles near the poles, a crowded grid
    th, ph = np.meshgrid(np.linspace(0, np.pi, 33)[1:-1], np.linspace(0, 2 * np.pi, 65)[:-1])
    pts = np.c_[np.sin(th).ravel() * np.cos(ph).ravel(), np.sin(th).ravel() * np.sin(ph).ravel(),
                np.cos(th).ravel()]  # fmt: skip
    v = np.vstack([pts, [[0, 0, 1], [0, 0, -1]]])
    n_lat, n_lon = 31, 64
    idx = np.arange(n_lat * n_lon).reshape(n_lon, n_lat).T
    tri = []
    for i in range(n_lat - 1):
        for j in range(n_lon):
            a, b = idx[i, j], idx[i, (j + 1) % n_lon]
            c, d = idx[i + 1, (j + 1) % n_lon], idx[i + 1, j]
            tri += [(a, b, c), (a, c, d)]
    for j in range(n_lon):
        tri += [(len(v) - 2, idx[0, (j + 1) % n_lon], idx[0, j])]
        tri += [(len(v) - 1, idx[-1, j], idx[-1, (j + 1) % n_lon])]
    assert self_intersections(v, np.array(tri)) == 0


def test_grid_broad_phase_finds_every_overlapping_pair_once():
    rng = np.random.default_rng(11)
    lo = rng.uniform(0, 10, (400, 3)) * np.array([1.0, 0.2, 1.0])
    hi = lo + rng.exponential(0.3, (400, 3)) * rng.choice([0.1, 1.0, 8.0], (400, 1))
    cell = np.maximum(2 * np.median(hi - lo, axis=0), 1e-3)
    got = _grid_pairs(lo, hi, cell)
    pairs = {tuple(sorted(p)) for p in got.tolist()}
    assert len(pairs) == len(got)  # each pair once
    want = {
        (i, j)
        for i, j in itertools.combinations(range(400), 2)
        if np.all((lo[i] <= hi[j]) & (lo[j] <= hi[i]))
    }
    assert pairs == want


# ------------------------------------------------------------------ R4-G1 on wings
@pytest.mark.parametrize(
    ("secs", "sym"), [(U_TURN, False), (CAMBER_900288, False), (CAMBER_900997, True)],
    ids=["u_turn", "camber_900288", "camber_900997_cross_half"],
)  # fmt: skip
def test_interpenetrating_wing_is_an_invalid_shell_without_estimate(secs, sym):
    ac = V._model(secs, sym)
    m, props, (e,) = _gated(ac)
    assert O.self_intersections(m, "w") > 0  # independent check: the shell is not embedded
    c = m.top_level()[0]
    assert not c.closed and c.tags["self_intersecting"] > 0
    assert any("intersects itself" in w for w in m.warnings)
    assert props[0].volume is None
    assert e.wetted_area is None and e.volume is None
    assert e.method.startswith("unquantified") and "intersects itself" in e.method


@pytest.mark.parametrize("name", [n for n in V.CASES if not n.startswith("A5")])
def test_valid_cases_are_not_flagged(name):
    secs, sym = V.CASES[name]
    m = build_mesh(V._model(secs, sym))
    c = m.top_level()[0]
    assert "self_intersecting" not in c.tags
    assert O.self_intersections(m, "w") == 0


@pytest.mark.parametrize("level", [(40, 4), (80, 8)])
def test_example_aircraft_is_not_flagged(level):
    m = build_mesh(
        example_aircraft(),
        MeshSettings(airfoil_intervals=level[0], spanwise_subdivisions=level[1]),
    )
    assert not any("self_intersecting" in c.tags for c in m.top_level())
    assert not any("intersects itself" in w for w in m.warnings)


# ------------------------------------------------------------------ R4-G3 / R4-G4: reporting
def test_invalid_wing_is_reported_consistently_and_left_out_of_the_total():
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    bad = V._model(U_TURN, False).model_dump(mode="json")
    good = V._model(V.CASES["A3 kink 120"][0], False).model_dump(mode="json")
    wings = {"w": bad["geometry"]["wings"]["w"], "ok": good["geometry"]["wings"]["w"]}
    ac = doc({"wings": wings}, {**bad["airfoils"], **good["airfoils"]})
    g = AnalysisGraph(
        [NodeSpec("mesh", GeometryMeshNode), NodeSpec("props", GeometryPropertiesNode)]
    )
    eng = Engine(g, MemoryStore())
    eng.run(ac)
    mesh_rows = {r["name"]: r for r in eng.result(ac, "mesh").outputs["components"]}
    res = eng.result(ac, "props")
    out = res.outputs
    rows = {r["name"]: r for r in out["components"]}
    assert rows["w"]["watertight"] is False and mesh_rows["w"]["watertight"] is False
    assert rows["ok"]["watertight"] is True and mesh_rows["ok"]["watertight"] is True
    assert rows["w"]["volume"] is None
    assert rows["ok"]["numerical_error_method"] == "richardson"
    assert out["total_wetted_area"] == pytest.approx(rows["ok"]["wetted_area"], rel=1e-15)
    assert out["total_wetted_area_excluded"] == ["w"]
    assert out["total_wetted_area_numerical_error"] is None
    assert out["numerical_error_method"].startswith("unquantified: w: ")
    assert any("invalid shell" in w for w in res.warnings)


def test_estimate_without_coarse_level_is_labelled_unchecked():
    secs, sym = V.CASES["A3 kink 120"]
    ac = V._model(secs, sym)
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    assert e.method == TWO_LEVEL_UNCHECKED and e.wetted_area is not None
    cs, unhalved = coarsened_settings(s)
    (g,) = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    assert g.method == "richardson" and g.wetted_area == e.wetted_area
