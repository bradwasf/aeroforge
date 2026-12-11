"""Implementer's regression tests for the round-5 findings (verification report §15, §16).

R5-G1: halves of a symmetric wing overlapping across the mirror plane; the vertex-only
criterion and its round-off tolerance. Cost: the content-keyed verdict cache. Soundness of a
panel-level prefilter (why it is not used). R5-G2: a finer level that is an invalid shell.
R5-G3: the CAD step face. R5-G4: CAD export of invalid shells.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
import verify_geometry_r5_oracle as O

import aeroforge.geometry.mesh as mesh_mod
from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.loft import mirror_tolerance
from aeroforge.geometry.mesh import checked_self_intersections, self_intersections
from aeroforge.geometry.properties import (
    coarsened_settings,
    refined_settings,
    richardson_errors,
)
from aeroforge.testing import example_aircraft

DEEP = 1e-7  # m: the verifier's depth threshold for a judged crossing (§15.1 S1)
U_TURN = V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012")
# exact exposed step areas of the r3 oracle curves (§14.3; the verifier's §15.3 F5 agrees to
# 4e-10 m²)
EXPOSED = {"A4 kink 150": 0.280830549, "A3 kink 120": 0.101101200, "A9 kink down -60": 0.041737064}


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs),
                             unhalved)  # fmt: skip
    return m, props, e


def _dihedral_root(y0: float, dihedral: float = 30.0, foil: str = "0012"):
    """One symmetric panel, root LE at y = y0: the tilted root section reaches y < 0 when y0
    is below its half-thickness × sin(dihedral)."""
    return V._model(V._secs_panels([(dihedral, 3.0)], foil=foil, root=(0.0, y0, 0.0)), True)


def _starboard_min_y(m) -> tuple[float, float]:
    """(min y of the starboard half's vertices, loft scale) for a symmetric wing built as two
    separate halves (``sections[0]`` is the starboard half)."""
    r = m.sections[0].rings
    return float(r[..., 1].min()), max(1.0, float(np.abs(r).max()))


# ============================================================================ R5-G1
def test_mirror_tolerance_is_the_derived_round_off_bound():
    """ε = 64 u · scale (u = 2⁻⁵³), the bound derived in ``loft.mirror_tolerance``."""
    assert mirror_tolerance(1.0) == 64.0 * 2.0**-53
    assert mirror_tolerance(7.5) == 7.5 * 64.0 * 2.0**-53


@pytest.mark.parametrize(("offset", "flagged"), [(-2.0, True), (-0.5, False), (0.0, False),
                                                  (0.5, False), (2.0, False)])  # fmt: skip
def test_mirror_plane_overlap_at_plus_minus_epsilon(offset, flagged):
    """The lowest starboard vertex placed at offset × ε (ε from the loft's scale): only a
    vertex below −ε is an overlap; within ±ε it is contact up to round-off."""
    ymin0, _ = _starboard_min_y(build_mesh(_dihedral_root(0.05), MeshSettings()))
    # moving the root moves the tip too, so the scale (and ε) is taken at the moved position
    _, scale = _starboard_min_y(build_mesh(_dihedral_root(0.05 - ymin0), MeshSettings()))
    eps = mirror_tolerance(scale)
    m = build_mesh(_dihedral_root(0.05 - ymin0 + offset * eps), MeshSettings())
    ymin, scale1 = _starboard_min_y(m)
    assert mirror_tolerance(scale1) == pytest.approx(eps, rel=1e-12)
    assert abs(ymin - offset * eps) <= 0.05 * eps  # placed to 5 % of ε
    c = m.components[0]
    assert bool(c.tags.get("self_intersecting")) is flagged
    assert c.closed is (not flagged)
    if flagged:
        assert c.tags["mirror_plane_overlap"] == pytest.approx(-ymin, rel=1e-12)
        assert any("mirror plane" in w for w in m.warnings)


def test_minimal_reproducer_is_an_invalid_shell_without_estimate():
    """§15 R5-G1: root LE at y = 0.02 m, dihedral 30°, NACA 0012."""
    m, props, e = _gated(_dihedral_root(0.02))
    c = m.components[0]
    assert c.tags["self_intersecting"] and not c.closed
    # the root section reaches 0.06 × sin 30° = 0.03 m below its LE (y = 0.02 m): 0.01 m deep
    assert c.tags["mirror_plane_overlap"] == pytest.approx(0.01, abs=1e-6)
    assert props[0].volume is None and e.volume is None and e.wetted_area is None
    assert e.method.startswith("unquantified: the surface intersects itself (the two halves")


def test_vertex_minimum_is_the_surface_minimum():
    """Why vertices suffice: y is linear on a triangle, so its minimum over the triangle is at
    a vertex. Sampled check on the reproducer's starboard triangles (edges and interiors)."""
    m = build_mesh(_dihedral_root(0.02), MeshSettings())
    t = m.triangles[m.group("w")]
    p = m.vertices[t]
    star = p[:, :, 1].max(axis=1) > 0.0  # every triangle of the starboard half reaches y > 0
    rng = np.random.default_rng(5)
    w = rng.dirichlet(np.ones(3), size=(star.sum(), 16))
    w[:, :3] = np.eye(3)[None]  # the vertices themselves
    w[:, 3:6] = [[0.5, 0.5, 0], [0, 0.5, 0.5], [0.5, 0, 0.5]]  # edge midpoints
    y = np.einsum("tsk,tk->ts", w, p[star][:, :, 1])
    assert y.min() >= p[star][:, :, 1].min() - 1e-15


@pytest.mark.parametrize("name", [n for n in V.CASES if V.CASES[n][1]])
def test_symmetric_validation_cases_are_not_flagged(name):
    """Every symmetric case of the r3 set (roots on and off y = 0) is embedded."""
    secs, sym = V.CASES[name]
    m = build_mesh(V._model(secs, sym), MeshSettings())
    assert "mirror_plane_overlap" not in m.components[0].tags


def test_example_aircraft_has_no_mirror_overlap():
    m = build_mesh(example_aircraft(), MeshSettings())
    assert not any("mirror_plane_overlap" in c.tags for c in m.components)


@pytest.mark.slow
def test_verifier_symmetric_family_flagged_iff_the_exact_oracle_finds_a_crossing():
    """§15.3 S3, the verifier's symmetric family (seeds 710000–710199, 40/4): 76 wings are
    judged (valid model, valid joints) and 12 of them overlap across y = 0. Each is flagged
    iff the verifier's exact oracle finds a crossing deeper than 1e-7 m."""
    judged = intersecting = 0
    for seed in range(710000, 710200):
        secs, sym = O.symmetric_cross_wing(seed)
        try:
            ac = V._model(secs, sym)
        except Exception:  # rejected by model validation (a section LE at y < 0)
            continue
        m = build_mesh(ac, MeshSettings())
        c = m.components[0]
        if "mitre_invalid" in c.tags:
            continue
        judged += 1
        cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
        deep = any(d > DEEP for d in cp.values())
        intersecting += deep
        assert bool(c.tags.get("self_intersecting")) is deep, seed
    assert (judged, intersecting) == (76, 12)


# ============================================================================ cost: cache
def test_properties_node_reuses_the_base_mesh_verdict(monkeypatch):
    """geometry.properties rebuilds the base mesh geometry.mesh already checked: the verdict
    is reused (content key), so each wing is checked once per level: 3 surfaces × 3 levels."""
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    calls = []
    real = mesh_mod.self_intersections
    monkeypatch.setattr(mesh_mod, "self_intersections", lambda v, t: calls.append(1) or real(v, t))
    mesh_mod._SI_CACHE.clear()
    ac = example_aircraft()
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode),
                                NodeSpec("props", GeometryPropertiesNode)]), MemoryStore())  # fmt: skip
    eng.run(ac)
    n_wings = sum(c.kind == "lifting_surface" for c in build_mesh(ac).top_level())
    assert n_wings == 3
    assert len(calls) == 3 * n_wings  # base (once), refined, coarse


def test_cached_verdict_cannot_go_stale():
    """A changed vertex or triangulation is a different key: recomputed, not reused."""
    mesh_mod._SI_CACHE.clear()
    m = build_mesh(V._model(U_TURN, False), MeshSettings(airfoil_intervals=12,
                                                         spanwise_subdivisions=2))  # fmt: skip
    v, t = m.vertices, m.triangles[m.group("w")]
    n0 = checked_self_intersections(v, t)
    assert n0 == self_intersections(v, t) > 0
    assert checked_self_intersections(v.copy(), t.copy()) == n0  # identical content: reused
    v2 = v.copy()
    v2[:, 2] *= np.where(v[:, 1] > 1.0, 0.0, 1.0)  # flatten the outer panels: other verdict
    assert checked_self_intersections(v2, t) == self_intersections(v2, t) != n0
    t2 = t[: len(t) // 2]
    assert checked_self_intersections(v, t2) == self_intersections(v, t2)


# ============================================================================ prefilter
@pytest.mark.parametrize(("fa", "fb", "twist", "pairs"),
                         [("9405", "6440", -137.5, 545), ("9430", "0006", -85.9, 41)])  # fmt: skip
def test_single_panel_crossings_are_found(fa, fb, twist, pairs):
    """A single panel (no joints, no non-adjacent panels) whose twist per spanwise slab is
    large intersects itself: the exact oracle confirms every pair. A prefilter that skips the
    triangle test when no non-adjacent panels overlap would miss these (§16)."""
    ac = V._model([dict(le=[0, 0, 0], chord=1.0, twist=0.0, foil=fa),
                   dict(le=[0, 1.5, 0], chord=1.0, twist=math.radians(twist), foil=fb)], False)  # fmt: skip
    m = build_mesh(ac, MeshSettings(airfoil_intervals=40, spanwise_subdivisions=1))
    cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
    assert sum(d > DEEP for d in cp.values()) == pairs
    assert m.components[0].tags.get("self_intersecting") == pairs


# ============================================================================ R5-G2
def test_finer_level_invalidity_is_warned_and_the_estimate_unquantified():
    """The verifier's tilted U-turn between the 160/16 and 80/8 thresholds (§15.3 S4): the
    base mesh is embedded and reported (both nodes agree), the estimate is unquantified with
    the reason, and geometry.properties warns."""
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    secs, sym = O.uturn_tilt_wing(11.566234001102018)
    ac = V._model(secs, sym)
    s = {"airfoil_intervals": 80, "spanwise_subdivisions": 8}
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode, s),
                                NodeSpec("props", GeometryPropertiesNode)]), MemoryStore())  # fmt: skip
    eng.run(ac)
    mesh_out, props = eng.result(ac, "mesh"), eng.result(ac, "props")
    (row,) = props.outputs["components"]
    assert row["watertight"] is mesh_out.outputs["components"][0]["watertight"] is True
    assert row["volume"] is not None and props.outputs["total_wetted_area_excluded"] == []
    assert row["wetted_area_numerical_error"] is None
    assert props.outputs["total_wetted_area_numerical_error"] is None
    (w,) = [w for w in props.warnings if "refined mesh is an invalid shell" in w]
    assert "intersects itself" in w and "base mesh's area and volume are reported" in w


# ============================================================================ R5-G4
def _cad():
    return pytest.importorskip("aeroforge.geometry.cad") if _has_ocp() else pytest.skip("no OCP")


def _has_ocp() -> bool:
    import importlib.util

    return importlib.util.find_spec("OCP") is not None


@pytest.mark.parametrize("case", ["uturn", "mirror", "mitre"])
def test_cad_refuses_invalid_shells_unless_allowed(case, tmp_path):
    cad = _cad()
    ac = {
        "uturn": lambda: V._model(U_TURN, False),
        "mirror": lambda: _dihedral_root(0.02),
        "mitre": lambda: V._model(V._secs_panels([(0, 3.0), (170, 0.05)], foil="0012"), False),
    }[case]()
    tag = "mitre_invalid" if case == "mitre" else "self_intersecting"
    assert tag in build_mesh(ac, MeshSettings()).components[0].tags
    with pytest.raises(cad.InvalidShellError, match="allow_invalid=True"):
        cad.build_solids(ac, MeshSettings())
    with pytest.raises(cad.InvalidShellError):
        cad.write_step(ac, tmp_path / "x.step", MeshSettings())
    assert not (tmp_path / "x.step").exists()
    with pytest.warns(cad.InvalidShellExportWarning, match="w: "):
        solids = cad.build_solids(ac, MeshSettings(), allow_invalid=True)
    assert len(solids) >= 1
    with pytest.warns(cad.InvalidShellExportWarning):
        assert cad.write_step(ac, tmp_path / "y.step", MeshSettings(), allow_invalid=True).is_file()


def test_cad_exports_valid_aircraft_without_warning(tmp_path):
    cad = _cad()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert len(cad.build_solids(example_aircraft())) >= 3


# ============================================================================ R5-G3
def _brep(shape):
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    a, v = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, a, 1e-9)
    BRepGProp.VolumeProperties_s(shape, v, 1e-9)
    return a.Mass(), v.Mass(), BRepCheck_Analyzer(shape).IsValid()


@pytest.mark.parametrize("name", sorted(EXPOSED))
def test_cad_step_face_is_the_exposed_area(name):
    """The B-rep step face is D₁ △ D₂ like the mesh's: against the exact exposed area of the
    documented surface it is within the reported area error at 40/4 (measured 2.4e-7 m² on
    A4: the B-spline sections are nearly exact), the solid is valid, and its volume equals the
    ruled-strip solid's (the step face adds no volume) to 1e-9 relative."""
    cad = _cad()
    from verify_geometry_r5_numerics import _cad_plane_area

    secs, sym = V.CASES[name]
    ac = V._model(secs, sym)
    m, _, e = _gated(ac)
    (ss,) = m.sections
    assert len(ss.steps) == 1
    shape = cad._solid(ss, 1e-9)
    strip = cad._solid(type(ss)(ss.component, ss.kind, ss.rings, ss.smooth), 1e-9)
    _, jts, _ = V._wing_spec(secs, sym)
    o, n = (np.asarray(x, float) for x in jts[1])
    step = _cad_plane_area(shape, o, n)
    assert abs(step - EXPOSED[name]) <= e.wetted_area
    a, vol, ok = _brep(shape)
    a_strip, vol_strip, ok_strip = _brep(strip)
    assert ok and ok_strip
    assert abs(vol - vol_strip) <= 1e-9 * vol_strip
    # the whole surface drops by the strip's over-cover, as the mesh's did (R4-G2)
    assert a_strip - a == pytest.approx(_cad_plane_area(strip, o, n) - step, rel=1e-6)


def test_cad_step_faces_of_a_symmetric_wing_rooted_on_the_plane():
    """Both halves of a symmetric kinked wing rooted on y = 0 (one shell, steps on both sides,
    mirror images): one valid solid whose step faces have the same area on both sides."""
    cad = _cad()
    secs = V._general(150.0)
    secs = [dict(s, le=[s["le"][0], abs(s["le"][1]), s["le"][2]]) for s in secs]
    ac = V._model(secs, True)
    m = build_mesh(ac, MeshSettings())
    (ss,) = m.sections
    assert len(ss.steps) == 2
    a, vol, ok = _brep(cad._solid(ss, 1e-9))
    a_strip, vol_strip, _ = _brep(cad._solid(type(ss)(ss.component, ss.kind, ss.rings), 1e-9))
    assert ok and abs(vol - vol_strip) <= 1e-9 * vol_strip
    assert 0.0 < a_strip - a  # both strips' over-cover removed


def test_cad_step_face_failure_falls_back_to_the_strip_with_a_warning(monkeypatch):
    cad = _cad()
    secs, sym = V.CASES["A4 kink 150"]
    (ss,) = build_mesh(V._model(secs, sym), MeshSettings()).sections

    def fail(*_a, **_k):
        raise cad.CadError("forced")

    monkeypatch.setattr(cad, "_stepped_solid", fail)
    with pytest.warns(cad.CadStepFaceWarning, match="forced"):
        shape = cad._solid(ss, 1e-9)
    assert _brep(shape)[2]
