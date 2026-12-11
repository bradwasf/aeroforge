"""Implementer regression tests for the geometry re-check (validation/reports/
geometry-verification.md §9; resolution in §10): RC4 per-segment degeneracy, RC8 topology
counting, RC2 unquantified estimate on fold-risk joints.

Tolerances were fixed before the first run: volume within 1 % of the analytic value (the
K = 32 polygon factor (K/2π) sin(2π/K) = 0.99359 lies inside it); topology reports identical
(integers) to the pair-based reference.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from geometry_cases import doc

from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.mesh import TopologyReport
from aeroforge.geometry.properties import refined_settings, richardson_errors
from aeroforge.model import body_volume
from aeroforge.testing import example_aircraft_dict

FOILS = {"n0012": {"naca": "0012"}}


def _body(*wh: tuple[float, float]):
    st = [{"center": [float(i), 0, 0], "width": w, "height": h} for i, (w, h) in enumerate(wh)]
    return doc({"bodies": {"b": {"role": "other", "stations": st}}})


# ----------------------------------------------------------------------------------- RC4
def test_body_with_knife_edges_at_both_ends_is_closed_and_has_its_volume():
    # vertical knife edge → full ellipse → horizontal knife edge: both end stations have zero
    # area, every segment encloses volume
    ac = _body((0.0, 1.0), (1.0, 1.0), (1.0, 0.0))
    m = build_mesh(ac)
    comp = m.components[0]
    assert not comp.tags.get("degenerate") and comp.closed
    assert not any("enclose no volume" in w or "degenerate" in w for w in m.warnings)
    topo = m.topology(m.group("b"))
    assert topo.boundary_edges == topo.nonmanifold_edges == topo.inconsistent_edges == 0
    ana = body_volume(ac.geometry.bodies["b"])
    # ∫ π/4 w h dx: segment 0 w = x, h = 1 → π/8; segment 1 w = 1, h = 1 − x → π/8
    assert ana == pytest.approx(math.pi / 4, rel=1e-12)
    (p,) = component_properties(m, ac)
    assert p.volume is not None and abs(p.volume - ana) <= 0.01 * ana


def test_partially_flat_body_is_lofted_with_a_warning():
    ac = _body((0.0, 1.0), (0.0, 2.0), (1.0, 1.0))  # segment 0: zero width at both ends
    m = build_mesh(ac)
    assert not m.components[0].tags.get("degenerate")
    assert any("segment(s) [0] enclose no volume" in w for w in m.warnings)
    (p,) = component_properties(m, ac)
    assert p.volume is None  # flat fin: not a closed 2-manifold, no volume reported


@pytest.mark.parametrize(
    "wh", [((0.0, 1.0), (0.0, 2.0)), ((1.0, 0.0), (2.0, 0.0), (3.0, 0.0)), ((0.0, 0.0),) * 2]
)
def test_body_with_no_volume_segment_is_degenerate(wh):
    m = build_mesh(_body(*wh))
    c = m.components[0]
    assert c.tags.get("degenerate") and not c.closed and m.group("b").sum() == 0
    assert any("degenerate, not lofted" in w for w in m.warnings)


# ----------------------------------------------------------------------------------- RC8
def _pair_topology(mesh, mask=None) -> TopologyReport:
    """The pre-RC8 implementation (np.unique over (n, 2) edge pairs), kept as the reference."""
    tri = mesh.triangles if mask is None else mesh.triangles[mask]
    m = len(tri)
    e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    _, cnt = np.unique(np.sort(e, axis=1), axis=0, return_counts=True)
    _, dcnt = np.unique(e, axis=0, return_counts=True)
    deg = (tri[:, 0] == tri[:, 1]) | (tri[:, 1] == tri[:, 2]) | (tri[:, 0] == tri[:, 2])
    if m:
        area = mesh.triangle_areas if mask is None else mesh.triangle_areas[mask]
        scale = float(np.ptp(mesh.vertices, axis=0).max()) or 1.0
        deg |= area <= (1e-14 * scale) ** 2
    nv = len(np.unique(tri)) if m else 0
    return TopologyReport(
        nv, len(cnt), m, int(np.sum(cnt == 1)), int(np.sum(cnt > 2)), int(np.sum(dcnt > 1)),
        int(np.sum(deg)), nv - len(cnt) + m,
    )  # fmt: skip


def _corrupted(m):
    t = m.triangles.copy()
    t[::7] = t[::7, ::-1]  # flipped → inconsistent edges
    t = np.concatenate([t[::3], t[:5], [[0, 0, 1]]])  # dropped → boundary; repeated → non-manifold
    comp = np.concatenate([m.triangle_component[::3], m.triangle_component[:5], [0]])
    return replace(m, triangles=t, triangle_component=comp.astype(np.int32))


def test_topology_equals_the_pair_based_reference():
    from aeroforge.model import Aircraft

    m = build_mesh(Aircraft.model_validate(example_aircraft_dict()))
    bad = _corrupted(m)
    for mesh in (m, bad):
        masks = [None] + [mesh.group(c.name) for c in mesh.top_level()]
        masks.append(np.zeros(len(mesh.triangles), bool))
        for mask in masks:
            assert mesh.topology(mask) == _pair_topology(mesh, mask)
    r = bad.topology()
    assert r.boundary_edges and r.nonmanifold_edges and r.inconsistent_edges
    assert r.degenerate_triangles >= 1


# ----------------------------------------------------------------------------------- RC2
def test_fold_risk_wing_is_unquantified_not_a_number():
    # chord-3 NACA 0012 on a 0.2 m panel after a 90° kink: the mitre trim exceeds half of the
    # short panel (tests/test_geometry_kinks.py::test_large_trim_is_warned)
    secs = [
        {"leading_edge": le, "chord": 3.0, "airfoil": "n0012"}
        for le in ([0, 0, 0], [0, 3.0, 0], [0, 3.0, 0.2])
    ]
    ac = doc({"wings": {"w": {"role": "main_wing", "sections": secs}}}, FOILS)
    m = build_mesh(ac)
    assert m.components[0].tags.get("mitre_fold_risk") == [1]
    props = component_properties(m, ac)
    (err,) = richardson_errors(m, props, build_mesh(ac, refined_settings(MeshSettings())))
    assert err.method.startswith("unquantified") and "mitre" in err.method
    assert err.wetted_area is None and err.volume is None
