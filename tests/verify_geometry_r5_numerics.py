"""Round-5 re-check of geometry R4-G1…G4 (fifth independent verifier).

Expectations and tolerances: validation/reports/geometry-verification.md §15.1 (committed
before any check was run). Oracles and seeded generators: ``verify_geometry_r5_oracle.py``.
Defects found are strict xfails named R5-G<n>, each with a minimal reproducer.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
import verify_geometry_r5_oracle as O

import aeroforge.geometry.loft as loft
from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.mesh import _grid_pairs, self_intersections
from aeroforge.geometry.properties import (
    COARSE_FIELDS,
    TWO_LEVEL_UNCHECKED,
    coarsened_settings,
    refined_settings,
    richardson_errors,
)
from aeroforge.geometry.step_face import StepFaceError, step_face

DEEP = 1e-7  # m: §15.1 S1, 100 × the check's ε (1e-9 m)
U_TURN = V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012")


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    errs = richardson_errors(m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs),
                             unhalved)  # fmt: skip
    return m, props, errs


def _rot(rng) -> np.ndarray:
    q, r = np.linalg.qr(rng.normal(size=(3, 3)))
    return q * np.sign(np.diag(r))


def _pair_verdicts(T1: np.ndarray, T2: np.ndarray) -> tuple[float | None, int]:
    v = np.vstack([T1, T2])
    return O._exact_pair(T1, T2), self_intersections(v, [[0, 1, 2], [3, 4, 5]])


# ============================================================================ S1 soups
def _soup_cases(seed: int):
    """Adversarial triangle pairs (seeded): random, near-touching above / below a face by
    gap ∈ ±{1e-8 … 1e-3} m, exact vertex / edge contact, coplanar overlap, needles."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(200):  # random pairs in the unit cube
        out.append(("random", rng.random((3, 3)), rng.random((3, 3))))
    base = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    for g in [s * 10.0**k for k in range(-8, -2) for s in (1.0, -1.0)]:
        for _ in range(10):  # a tilted triangle whose lowest vertex sits at height g
            p = np.r_[rng.uniform(0.05, 0.4, 2), g]
            q = p + np.r_[rng.uniform(-0.3, 0.3, 2), rng.uniform(0.05, 0.5)]
            r = p + np.r_[rng.uniform(-0.3, 0.3, 2), rng.uniform(0.05, 0.5)]
            R = _rot(rng)
            out.append((f"gap {g:+.0e}", base @ R.T, np.array([p, q, r]) @ R.T))
    for _ in range(20):  # exact contact (axis-aligned, exactly representable)
        p = np.r_[rng.uniform(0.05, 0.4, 2), 0.0]
        q = p + np.r_[rng.uniform(-0.3, 0.3, 2), 0.25]
        r = p + np.r_[rng.uniform(-0.3, 0.3, 2), 0.5]
        out.append(("vertex on face", base, np.array([p, q, r])))
        p2 = np.r_[rng.uniform(0.05, 0.2, 2), 0.0]
        out.append(
            (
                "edge on face",
                base,
                np.array([p2, p2 + np.array([0.1, 0.05, 0.0]), p2 + np.array([0, 0, 0.5])]),
            )
        )
        out.append(("coplanar", base, np.c_[rng.uniform(0, 0.6, (3, 2)), np.zeros(3)]))
        w = 10.0 ** rng.uniform(-7, -3)  # needle of width w through the face
        a = np.r_[rng.uniform(0.1, 0.4, 2), -0.5]
        out.append(
            (
                f"needle {w:.0e}",
                base,
                np.array([a, a + np.array([w, 0, 1.0]), a + np.array([0, 0, 1.0])]),
            )
        )
        out.append(
            (
                "degenerate",
                base,
                np.array([a, a + np.array([0, 0, 0.5]), a + np.array([0, 0, 1.0])]),
            )
        )
    return out


@pytest.mark.parametrize("seed", [520001, 520002, 520003])
def test_s1_check_agrees_with_the_exact_oracle_on_adversarial_pairs(seed):
    """§15.1 S1: every exact crossing deeper than 1e-7 m is counted, no non-crossing pair is
    counted; pairs crossing by ≤ 1e-7 m (grazing) are not judged."""
    bad = []
    for kind, T1, T2 in _soup_cases(seed):
        dep, got = _pair_verdicts(T1, T2)
        if dep is None and got != 0:
            bad.append((kind, "false count"))
        if dep is not None and dep > DEEP and got != 1:
            bad.append((kind, f"missed, depth {dep:.1e}"))
    assert not bad, bad[:10]


# ============================================================================ S2 grid
def _brute(lo, hi):
    ov = np.all((lo[:, None] <= hi[None]) & (lo[None] <= hi[:, None]), axis=2)
    i, j = np.nonzero(np.triu(ov, 1))
    return {(int(a), int(b)) for a, b in zip(i, j, strict=True)}


@pytest.mark.parametrize("seed", [530001, 530002])
def test_s2_grid_pairs_equal_brute_force_on_adversarial_boxes(seed):
    rng = np.random.default_rng(seed)
    cell = np.array([0.01, 0.02, 0.005])
    lo = [rng.random((400, 3))]
    hi = [lo[0] + 1e-3 * rng.random((400, 3))]
    big = rng.random((6, 3)) * 0.2  # huge boxes spanning many cells
    lo.append(big)
    hi.append(big + 0.8)
    k = rng.integers(0, 80, (60, 3)).astype(float) * cell  # ends exactly on cell boundaries
    lo.append(k)
    hi.append(k + cell * rng.integers(0, 3, (60, 3)))
    pt = rng.random((40, 3))  # zero-extent boxes
    lo.append(pt)
    hi.append(pt)
    lo, hi = np.vstack(lo), np.vstack(hi)
    got = _grid_pairs(lo, hi, cell)
    got = {(min(a, b), max(a, b)) for a, b in got.tolist()}
    assert got == _brute(lo, hi)


# ============================================================================ S3 wings
@pytest.mark.parametrize("theta", [0.0, 11.56, 11.57, 12.0, 20.0])
def test_s3_tilted_u_turn_flagged_iff_the_exact_oracle_finds_a_crossing(theta):
    """My tilted U-turn family (panel 3 tilted up by θ toward panel 1): the mesh first
    intersects itself between θ = 11.56° and 11.57° (bisection, §15.3)."""
    secs, sym = O.uturn_tilt_wing(theta)
    ac = V._model(secs, sym)
    m, props, (e,) = _gated(ac)
    c = m.components[0]
    cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
    deep = sum(d > DEEP for d in cp.values())
    if deep:
        assert c.tags.get("self_intersecting") == deep and not c.closed
        assert props[0].volume is None and e.wetted_area is None and e.volume is None
    else:
        assert not cp and "self_intersecting" not in c.tags and c.closed
        assert e.method == "richardson"


@pytest.mark.xfail(
    strict=True,
    reason="defect R5-G1 (major by the brief's rule: an invalid shell reports a volume and "
    "an estimate; pre-existing, R4-G1's check does not see it): a symmetric wing whose two "
    "halves overlap across the mirror plane y = 0 (here root leading edge at y = 0.02 m, "
    "dihedral 30°, NACA 0012: the tilted root section reaches y < 0). Every crossing pair is "
    "a triangle and its own mirror image; they meet only on y = 0, where each edge crossing "
    "lies on the other triangle's boundary edge, so the strict-interior edge test never "
    "fires (exact oracle: 74 crossing pairs at 40/4, 142 at 80/8; check: 0)",
)
def test_r5_g1_halves_overlapping_across_the_mirror_plane_get_no_estimate():
    secs = V._secs_panels([(30, 3.0)], foil="0012", root=(0.0, 0.02, 0.0))
    ac = V._model(secs, True)
    m, props, (e,) = _gated(ac)
    cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
    assert sum(d > DEEP for d in cp.values()) > 0  # the oracle: the shell is not embedded
    assert m.components[0].tags.get("self_intersecting"), "not flagged"
    assert props[0].volume is None and e.volume is None and e.wetted_area is None


def test_s5_invalid_wings_are_excluded_and_reported_by_both_nodes():
    """§15.1 S5 / G3 through the graph: a self-intersecting wing, a mitre-invalid wing and a
    valid wing in one model."""
    from geometry_cases import doc

    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    def wing(secs, sym, dx):
        return {"role": "other", "symmetric": sym, "sections": [
            {"leading_edge": [s["le"][0] + dx, s["le"][1], s["le"][2]], "chord": s["chord"],
             "airfoil": "n" + s["foil"], "twist": s["twist"]} for s in secs]}  # fmt: skip

    good, _ = V.CASES["A3 kink 120"]
    bad_mitre = V._secs_panels([(0, 3.0), (170, 0.05)], foil="0012")  # panel shorter than trim
    foils = {"n" + s["foil"]: {"naca": s["foil"]} for s in [*good, *U_TURN, *bad_mitre]}
    ac = doc({"wings": {"good": wing(good, False, 0.0), "uturn": wing(U_TURN, False, 10.0),
                        "short": wing(bad_mitre, False, 20.0)}}, foils)  # fmt: skip
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode),
                                NodeSpec("props", GeometryPropertiesNode)]), MemoryStore())  # fmt: skip
    eng.run(ac)
    mesh_rows = {c["name"]: c for c in eng.result(ac, "mesh").outputs["components"]}
    out = eng.result(ac, "props").outputs
    rows = {c["name"]: c for c in out["components"]}
    m = build_mesh(ac, MeshSettings())
    tags = {c.name: c.tags for c in m.components}
    assert "self_intersecting" in tags["uturn"]
    invalid = {n for n in rows if "self_intersecting" in tags[n] or "mitre_invalid" in tags[n]}
    for n, r in rows.items():
        assert r["watertight"] == mesh_rows[n]["watertight"], n
        if n in invalid:
            assert not r["watertight"] and r["volume"] is None, n
            assert r["wetted_area_numerical_error"] is None and r["volume_numerical_error"] is None
    assert sorted(invalid) == out["total_wetted_area_excluded"]
    assert out["total_wetted_area"] == pytest.approx(
        sum(r["wetted_area"] for n, r in rows.items() if n not in invalid), rel=0, abs=0
    )
    assert out["total_wetted_area_numerical_error"] is None
    assert out["numerical_error_method"].startswith("unquantified: ")
    assert rows["good"]["numerical_error_method"] == "richardson"


def test_g4_three_argument_call_labels_lifting_surfaces_only():
    """§15.1 G4: same numbers as the gated call; lifting surfaces two_level_unchecked."""
    from aeroforge.testing import example_aircraft

    ac = example_aircraft()
    s = MeshSettings()
    m, props, gated = _gated(ac, s)
    ungated = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    kinds = {c.name: c.kind for c in m.components}
    for g, u in zip(gated, ungated, strict=True):
        if g.method == "richardson":
            assert (u.wetted_area, u.volume) == (g.wetted_area, g.volume)
        if kinds[u.name] in COARSE_FIELDS and not u.method.startswith("unquantified"):
            assert u.method == TWO_LEVEL_UNCHECKED, (u.name, kinds[u.name])
        elif not u.method.startswith("unquantified"):
            assert u.method == "richardson", (u.name, kinds[u.name])


# ============================================================================ F1–F3 step face
def _step_check(ac, s):
    m = build_mesh(ac, s)
    tri = m.triangles[m.group("w")]
    v = m.vertices
    worst, n = 0.0, 0
    for ss in m.sections:
        for j in O.joint_ring_pairs(ss.rings):
            A3, B3 = ss.rings[j], ss.rings[j + 1]
            o, basis, _ = O.plane_basis(np.vstack([A3, B3]))
            exact = O.sym_diff_area((A3 - o) @ basis[:2].T, (B3 - o) @ basis[:2].T)
            pm = O.plane_triangles(v, tri, o, basis[2])
            lo = np.minimum(A3.min(0), B3.min(0)) - 1e-9
            hi = np.maximum(A3.max(0), B3.max(0)) + 1e-9
            pm &= np.all((v[tri].mean(1) >= lo) & (v[tri].mean(1) <= hi), axis=1)
            worst = max(worst, abs(O.tri_area(v, tri[pm]) - exact))
            n += 1
    return m, worst, n


@pytest.mark.parametrize("name", [n for n in V.CASES if not n.startswith("A5")])
def test_f1_f2_step_faces_are_the_exact_boolean_and_the_shell_is_watertight(name):
    """§15.1 F1 (≤ 1e-8 m² per joint against my slab boolean) and F2 (every edge used twice,
    in opposite directions) at 40/4."""
    secs, sym = V.CASES[name]
    m, worst, _ = _step_check(V._model(secs, sym), MeshSettings())
    assert worst <= 1e-8
    eu = O.edge_use(m.triangles[m.group("w")])
    assert eu["boundary"] == eu["inconsistent"] == eu["nonmanifold"] == 0, eu


@pytest.mark.parametrize("seed", range(700000, 700012))
def test_f1_step_faces_of_my_high_camber_family(seed):
    secs, sym = O.camber_wing(seed)
    try:
        ac = V._model(secs, sym)
    except Exception:
        pytest.skip("model rejected by validation (not a geometry case)")
    m, worst, _ = _step_check(ac, MeshSettings())
    if "mitre_invalid" in m.components[0].tags:
        return
    assert worst <= 1e-8


def test_f6_fallback_is_unquantified_everywhere(monkeypatch):
    """§15.1 F6(a): step_face forced to fail on A4."""
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    def fail(*_a, **_k):
        raise StepFaceError("forced by the verifier")

    secs, sym = V.CASES["A4 kink 150"]
    ac = V._model(secs, sym)
    v_step = component_properties(build_mesh(ac, MeshSettings()), ac)[0].volume
    monkeypatch.setattr(loft, "step_face", fail)
    m, props, (e,) = _gated(ac)
    c = m.components[0]
    assert c.tags.get("mitre_step_fallback") == [1] and c.closed
    assert any("could not be computed" in w for w in m.warnings)
    assert e.wetted_area is None and e.volume is None and "mitre_step_fallback" not in e.method
    assert e.method.startswith("unquantified: step face")
    assert abs(props[0].volume - v_step) <= 1e-9 * v_step  # the strip encloses the same volume
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode),
                                NodeSpec("props", GeometryPropertiesNode)]), MemoryStore())  # fmt: skip
    eng.run(ac)
    po = eng.result(ac, "props").outputs
    (row,) = po["components"]
    assert row["wetted_area_numerical_error"] is None and row["volume_numerical_error"] is None
    assert po["total_wetted_area_numerical_error"] is None
    assert po["numerical_error_method"].startswith("unquantified: w: step face")


def _square(cx, cy, h, n=8):
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.c_[cx + h * np.cos(t), cy + h * np.sin(t), np.zeros(n)]


@pytest.mark.parametrize(
    "case",
    ["nested_no_contact", "disjoint", "point_on_edge", "collinear_overlap", "same", "crossing"],
)
def test_f6_direct_step_face_is_exact_or_refused(case):
    """§15.1 F6(b): crafted ring pairs; a returned face must match my exact boolean within
    1e-12 m² (convex octagons, no merging), otherwise StepFaceError."""
    A = _square(0, 0, 1.0)
    B = {
        "nested_no_contact": _square(0.1, 0.0, 0.5),
        "disjoint": _square(5.0, 0.0, 1.0),
        "point_on_edge": np.r_[
            [[0.5 * (A[0, 0] + A[1, 0]), 0.5 * (A[0, 1] + A[1, 1]), 0.0]],
            _square(0.9, 0.4, 0.5)[1:],
        ],
        "collinear_overlap": np.r_[A[:2], _square(1.2, 0.4, 0.8)[2:]],
        "same": A.copy(),
        "crossing": _square(0.7, 0.3, 0.9),
    }[case]
    try:
        sf = step_face(A, B, 4e-9)
    except StepFaceError:
        return
    exact = O.sym_diff_area(A[:, :2], B[:, :2])
    pts = np.vstack([A, B, sf.points])
    area = O.tri_area(pts, sf.triangles) if len(sf.triangles) else 0.0
    assert abs(area - exact) <= 1e-12 and abs(sf.area - exact) <= 1e-12, (case, area, exact)


# ============================================================================ S4 levels
THETA_S4 = 11.566234001102018  # between the 160/16 and the 80/8 thresholds (bisection, §15.3)


def _run_nodes(ac, settings: dict):
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode, settings),
                                NodeSpec("props", GeometryPropertiesNode)]), MemoryStore())  # fmt: skip
    eng.run(ac)
    return eng.result(ac, "mesh"), eng.result(ac, "props")


def test_s4_refined_level_self_intersection_makes_the_estimate_unquantified():
    """At 80/8 the base mesh of my tilted U-turn is embedded (exact oracle: no crossing) and
    its refined mesh (160/16) is not: the estimate must be unquantified with the reason."""
    secs, sym = O.uturn_tilt_wing(THETA_S4)
    ac = V._model(secs, sym)
    s = {"airfoil_intervals": 80, "spanwise_subdivisions": 8}
    m = build_mesh(ac, MeshSettings(**s))
    assert not O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
    fine = build_mesh(ac, refined_settings(MeshSettings(**s)))
    assert "self_intersecting" in fine.components[0].tags
    _, props = _run_nodes(ac, s)
    (row,) = props.outputs["components"]
    assert row["numerical_error_method"].startswith("unquantified: refined mesh: the surface")
    assert row["wetted_area_numerical_error"] is None and row["volume_numerical_error"] is None
    assert props.outputs["numerical_error_method"].startswith("unquantified: w: refined mesh")


@pytest.mark.xfail(
    strict=True,
    reason="defect R5-G2 (minor, reporting; §15.1 S4 rule fixed before the run): when only "
    "a finer level shows the surface intersecting itself, geometry.properties still reports "
    "the base volume, watertight = true and counts the wing in total_wetted_area, with no "
    "node warning (the only trace is the row's numerical_error_method). Invalid-shell "
    "reporting (R4-G3) reads only the base mesh's tags",
)
def test_r5_g2_self_intersection_on_another_level_is_warned():
    secs, sym = O.uturn_tilt_wing(THETA_S4)
    ac = V._model(secs, sym)
    _, props = _run_nodes(ac, {"airfoil_intervals": 80, "spanwise_subdivisions": 8})
    assert any("intersects itself" in w for w in props.warnings), props.warnings


# ============================================================================ K2 CAD export
def _cad_plane_area(shape, o, n) -> float:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    n = np.asarray(n, float) / np.linalg.norm(n)
    total = 0.0
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face(ex.Current())
        ad = BRepAdaptor_Surface(f)
        d = max(
            abs((np.array([(p := ad.Value(u, v)).X(), p.Y(), p.Z()]) - o) @ n)
            for u in np.linspace(ad.FirstUParameter(), ad.LastUParameter(), 11)
            for v in np.linspace(ad.FirstVParameter(), ad.LastVParameter(), 11)
        )
        if d <= 1e-7:  # a face lying in the joint plane: the step face
            g = GProp_GProps()
            BRepGProp.SurfaceProperties_s(f, g, 1e-9)
            total += g.Mass()
        ex.Next()
    return total


@pytest.mark.xfail(
    strict=True,
    reason="defect R5-G3 (minor; §15.1 K2 rule: CAD and mesh step faces differ by far more "
    "than the reported area error): cad.build_solids lofts the section rings with "
    "ThruSections(ruled), so at a trimmed joint the STEP solid still has the over-covering "
    "ruled strip C1 -> C2 that R4-G2 removed from the mesh. A4 at 40/4: CAD step faces "
    "0.3447 m², mesh 0.2806 m² (the exact exposed area 0.28083), difference 0.064 m² = 41x "
    "the reported area error; at 160/16 650x. The CAD area is not reported anywhere and "
    "BRepCheck finds the solid valid, so severity minor",
)
def test_r5_g3_cad_step_face_is_the_mesh_step_face_within_the_reported_error():
    pytest.importorskip("OCP")
    from aeroforge.geometry.cad import build_solids

    secs, sym = V.CASES["A4 kink 150"]
    ac = V._model(secs, sym)
    _, joints, _ = V._wing_spec(secs, sym)
    o, n = (np.asarray(x, float) for x in joints[1])
    m, _, (e,) = _gated(ac)
    tri = m.triangles[m.group("w")]
    mesh_step = O.tri_area(m.vertices, tri[O.plane_triangles(m.vertices, tri, o, n)])
    ((_, shape),) = build_solids(ac, MeshSettings())
    cad_step = _cad_plane_area(shape, o, n)
    assert cad_step > 0.0
    assert abs(cad_step - mesh_step) <= e.wetted_area, (cad_step, mesh_step, e.wetted_area)


@pytest.mark.xfail(
    strict=True,
    reason="defect R5-G4 (minor; §15.1 K2): cad.build_solids / write_step ignore the mesh's "
    "validity: a self_intersecting wing (the U-turn, 484 crossing pairs) is exported as a "
    "solid that BRepCheck_Analyzer calls valid, with no warning and no error, although "
    "geometry.mesh reports it as an invalid open shell",
)
def test_r5_g4_cad_export_of_an_invalid_wing_is_refused_or_warned():
    pytest.importorskip("OCP")
    import warnings

    from aeroforge.geometry.cad import CadError, build_solids

    ac = V._model(U_TURN, False)
    assert "self_intersecting" in build_mesh(ac, MeshSettings()).components[0].tags
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            solids = build_solids(ac, MeshSettings())
        except CadError:
            return  # refused: fine
    assert caught or not solids, "invalid wing exported silently"
