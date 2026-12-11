"""The exposed step face of a mitre joint (verification R4-G2; geometry-verification.md §13–§14).

At a trimmed joint the inboard panel ends on the outline C₁ and the outboard panel starts on
C₂, both in the joint plane. The step face is the exposed part of the plane, D₁ △ D₂, computed
as a polygon boolean (``step_face.step_face``); the ruled strip C₁ → C₂ it replaces also
covers D₁ ∩ D₂ and can fold (A4: +0.063 m², 42× the reported error).

References, all independent of ``step_face``:

* convex outline pairs: Sutherland–Hodgman clipping, |A △ B| = |A| + |B| − 2 |A ∩ B|;
* wings: the exact exposed area of the verifier's oracle curves (``V._wing_spec`` panels and
  crossings, 4 000–16 000 points per outline), as a polygon boolean in shapely, run outside the
  project environment (``uv run --with shapely``, §14.2); converged to ≤ 1e-9 m² under
  doubling. Shapely is not a project dependency, so the values are constants here;
* the wetted area of the documented surface: the verifier's r3 oracle (``V._oracle``) with
  its ruled strip replaced by that exposed area.

Tolerances (fixed before the runs): the brief's accepted-estimate band rho ∈ [0.95, 1.05]; step
face against the exposed area within the reported area error; volume equal to the strip
version's to 1e-12 relative (the polygon boolean only re-triangulates a planar face; vertex
merges within 4 nm can move a point by that much, ≤ 8e-12 measured on 1 027 random wings).
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
from geometry_cases import doc

import aeroforge.geometry.loft as loft
from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.properties import coarsened_settings, refined_settings, richardson_errors
from aeroforge.geometry.step_face import StepFaceError, orient_like_strip, step_face

# exact |D₁ △ D₂| of the oracle curves at joint 1 (shapely, 16 000 points, extrapolated; §14.2)
EXPOSED = {"A4 kink 150": 0.280830549, "A3 kink 120": 0.101101200, "A9 kink down -60": 0.041737064}


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    errs = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    return m, props, errs


def _strip_only(monkeypatch):
    def fail(*_a, **_k):
        raise StepFaceError("disabled by the test")

    monkeypatch.setattr(loft, "step_face", fail)


def _plane_area(m, name, o, n, tol=1e-9) -> float:
    tri = m.triangles[m.group(name)]
    p = m.vertices[tri]
    n = np.asarray(n, float) / np.linalg.norm(n)
    on = (np.abs((p - np.asarray(o)) @ n) < tol).all(axis=1)
    return 0.5 * float(
        np.linalg.norm(np.cross(p[on, 1] - p[on, 0], p[on, 2] - p[on, 0]), axis=1).sum()
    )


# ---------------------------------------------------------------- the polygon boolean
def _poly_area(p: np.ndarray) -> float:
    return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))


def _clip_convex(subject: np.ndarray, clip: np.ndarray) -> np.ndarray:
    """Sutherland–Hodgman: subject ∩ clip, both convex and counter-clockwise."""
    out = list(subject)
    for a, b in zip(clip, np.roll(clip, -1, axis=0), strict=True):
        inp, out = out, []

        def side(p, a=a, b=b):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

        for p, q in zip(inp, inp[1:] + inp[:1], strict=True):
            sp, sq = side(p), side(q)
            if sp >= 0:
                out.append(p)
            if sp * sq < 0:
                out.append(p + (q - p) * (sp / (sp - sq)))
        if not out:
            return np.zeros((0, 2))
    return np.array(out)


def _lift(p2: np.ndarray, rot: np.ndarray, o: np.ndarray) -> np.ndarray:
    return o + np.c_[p2, np.zeros(len(p2))] @ rot.T


def _check_face(A3, B3, sf):
    """Coverage and orientation of a computed face, independent of how it was built."""
    R = len(A3)
    pts = np.vstack([A3, B3, sf.points])
    t = sf.triangles
    if len(t):
        tri_area = 0.5 * np.linalg.norm(
            np.cross(pts[t[:, 1]] - pts[t[:, 0]], pts[t[:, 2]] - pts[t[:, 0]]), axis=1
        )
        assert abs(tri_area.sum() - sf.area) <= 1e-12 * max(1.0, sf.area)
        # oriented like the strip: vector areas add up to S(A) − S(B) (same enclosed volume)
        tt = orient_like_strip(pts, t, sf.in_a, A3, B3)
        va = 0.5 * np.cross(pts[tt[:, 1]] - pts[tt[:, 0]], pts[tt[:, 2]] - pts[tt[:, 0]]).sum(
            axis=0
        )

        def S(r):
            return 0.5 * np.cross(r, np.roll(r, -1, axis=0)).sum(axis=0)

        # (vertex merges and touching points move a point by ≤ the 4 nm merge tolerance)
        perim = sum(
            np.linalg.norm(np.diff(r, axis=0, append=r[:1]), axis=1).sum() for r in (A3, B3)
        )
        assert np.abs(va - (S(A3) - S(B3))).max() <= 4e-9 * perim + 1e-12
    # the face's boundary is exactly the outline pieces that separate exposed from unexposed
    # area: every boundary edge of the triangles is a piece of an outline edge
    alias = lambda i: sf.alias.get(i, i)  # noqa: E731
    pieces = set()
    for k in range(2 * R):
        u, v = alias(k), alias((k + 1) % R + (R if k >= R else 0))
        if u == v:
            continue
        chain = [u, *sf.splits.get((u, v), []), v] if (u, v) in sf.splits else [u, v]
        if (v, u) in sf.splits and (u, v) not in sf.splits:
            chain = [u, *sf.splits[(v, u)][::-1], v]
        pieces |= {frozenset(e) for e in itertools.pairwise(chain)}
    count: dict[frozenset, int] = {}
    for tr in t.tolist():
        for e in ((tr[0], tr[1]), (tr[1], tr[2]), (tr[2], tr[0])):
            count[frozenset(e)] = count.get(frozenset(e), 0) + 1
    boundary = {e for e, c in count.items() if c == 1}
    assert boundary <= pieces
    assert all(c <= 2 for c in count.values())
    _ = R


@pytest.mark.parametrize("seed", range(40))
def test_convex_outlines_match_sutherland_hodgman(seed):
    rng = np.random.default_rng(seed)
    R = int(rng.integers(5, 40))
    ang = np.sort(rng.uniform(0, 2 * math.pi, R))
    A = np.c_[np.cos(ang), 0.4 * np.sin(ang)] * rng.uniform(0.5, 2.0)
    # B: the same number of points, scaled, sheared and shifted: crossings anywhere
    angb = np.sort(rng.uniform(0, 2 * math.pi, R))
    B = np.c_[np.cos(angb), rng.uniform(0.2, 0.6) * np.sin(angb)] * rng.uniform(0.5, 2.0)
    B = B @ np.array([[1.0, rng.uniform(-0.3, 0.3)], [0.0, 1.0]]) + rng.uniform(-0.4, 0.4, 2)
    # share a point, as C₁ and C₂ share the leading edge (translated: B stays convex)
    B += A[R // 2] - B[R // 2]
    inter = _clip_convex(A, B)
    want = _poly_area(A) + _poly_area(B) - 2 * (_poly_area(inter) if len(inter) else 0.0)
    rot, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    o = rng.normal(size=3)
    A3, B3 = _lift(A, rot, o), _lift(B, rot, o)
    sf = step_face(A3, B3, 4e-9)
    assert sf.area == pytest.approx(want, rel=1e-10, abs=1e-12)
    _check_face(A3, B3, sf)


def test_nested_outlines_and_identical_outlines():
    t = np.linspace(0, 2 * math.pi, 33)[:-1]
    A = np.c_[np.cos(t), np.sin(t), np.zeros(32)]
    B = A * [0.5, 0.5, 1.0] + [0.5, 0.0, 0.0]  # inside A, touching it at (1, 0)
    sf = step_face(A, B, 4e-9)
    assert sf.area == pytest.approx(_poly_area(A[:, :2]) - _poly_area(B[:, :2]), rel=1e-12)
    assert sf.in_a.all()  # only the annulus in A
    _check_face(A, B, sf)
    same = step_face(A, A.copy(), 4e-9)
    assert same.area == 0.0 and len(same.triangles) == 0


def test_nearly_touching_vertices_at_a_crossing():
    """Two outlines that cross where a point of one is 6.5 nm from a point of the other: just
    outside the merge tolerance (4 nm). Found on a realistic random wing (seed 800136 of the
    §14 sweep): the crossing has to be snapped to the nearby point, or D₁ ∩ D₂ merges with
    the outside and the face is wrong (the consistency check then raised)."""
    t = np.linspace(0, 2 * math.pi, 41)[:-1]
    A = np.c_[np.cos(t), 0.3 * np.sin(t)]
    s = np.where(np.arange(40) < 13, 1.0005, 0.9995)
    B = A * s[:, None]
    B[13] = A[13] + [6.5e-9, 0.0]  # B switches from outside to inside A at point 13
    inter = _clip_convex(A, B)
    want = _poly_area(A) + _poly_area(B) - 2 * _poly_area(inter)
    A3, B3 = np.c_[A, np.zeros(40)], np.c_[B, np.zeros(40)]
    sf = step_face(A3, B3, 4e-9)
    assert sf.area == pytest.approx(want, rel=1e-6, abs=1e-12)
    _check_face(A3, B3, sf)


def test_outlines_without_a_common_point_are_refused():
    t = np.linspace(0, 2 * math.pi, 21)[:-1]
    A = np.c_[np.cos(t), np.sin(t), np.zeros(20)]
    with pytest.raises(StepFaceError, match="do not meet"):
        step_face(A, A * [0.5, 0.5, 1.0], 4e-9)  # nested, not touching
    with pytest.raises(StepFaceError, match="do not meet"):
        step_face(A, A + np.array([3.0, 0.0, 0.0]), 4e-9)  # disjoint


def test_opposite_outline_directions_are_refused():
    t = np.linspace(0, 2 * math.pi, 21)[:-1]
    A = np.c_[np.cos(t), np.sin(t), np.zeros(20)]
    with pytest.raises(StepFaceError, match="opposite directions"):
        step_face(A, (A * [0.9, 0.9, 1.0])[::-1], 4e-9)


# ---------------------------------------------------------------- on wings
@pytest.mark.parametrize("name", list(V.CASES))
def test_volume_is_the_strip_volume_and_the_shell_stays_watertight(name, monkeypatch):
    secs, sym = V.CASES[name]
    ac = V._model(secs, sym)
    m = build_mesh(ac)
    p = component_properties(m, ac)[0]
    assert "mitre_step_fallback" not in m.top_level()[0].tags
    _strip_only(monkeypatch)
    p0 = component_properties(build_mesh(ac), ac)[0]
    assert p.topology.watertight == p0.topology.watertight
    if p0.volume is not None:
        assert p.topology.watertight
        assert abs(p.volume - p0.volume) <= 1e-12 * abs(p0.volume)
    assert p.wetted_area <= p0.wetted_area + 1e-12 * p0.wetted_area  # never more than the strip


def test_symmetric_wing_step_faces_are_mirror_images():
    for name in ("A6s same, symmetric root on y=0, dihedral 6", "P2 36deg kink, twist -28.6 (RC2)"):
        secs, sym = V.CASES[name]
        assert sym
        m = build_mesh(V._model(secs, sym))
        p = np.round(m.vertices[m.triangles] / 1e-9).astype(np.int64)
        key = {tuple(sorted(map(tuple, t))) for t in p.tolist()}
        mirrored = {tuple(sorted((x, -y, z) for x, y, z in t)) for t in p.tolist()}
        assert key == mirrored


def test_fallback_keeps_the_strip_and_leaves_the_area_unquantified(monkeypatch):
    _strip_only(monkeypatch)
    secs, sym = V.CASES["A4 kink 150"]
    m, props, (e,) = _gated(V._model(secs, sym))
    c = m.top_level()[0]
    assert c.closed and c.tags["mitre_step_fallback"] == [1]
    assert any("step face at section 1 could not be computed" in w for w in m.warnings)
    assert props[0].volume is not None and props[0].topology.watertight
    assert e.wetted_area is None and e.volume is None
    assert "ruled strip" in e.method


def test_control_surface_across_a_kink_keeps_its_part_of_the_step_face():
    secs, sym = V.CASES["A6s same, symmetric root on y=0, dihedral 6"]
    base = V._model(secs, sym).model_dump(mode="json")
    w = base["geometry"]["wings"]["w"]
    w["control_surfaces"] = {
        "ail": {
            "kind": "aileron",
            "chord_fraction": 0.3,
            "eta_start": 0.3,
            "eta_end": 0.9,
            "deflection_min": -0.3,
            "deflection_max": 0.3,
        }
    }
    ac = doc({"wings": {"w": w}}, base["airfoils"])
    m = build_mesh(ac)
    _, joints, _ = V._wing_spec(secs, sym)
    o, n = (np.asarray(x, float) for x in joints[1])
    n = n / np.linalg.norm(n)
    le = np.asarray(secs[1]["le"], float)
    chord = float(secs[1]["chord"])
    areas = {}
    for side, sgn in (("starboard", 1.0), ("port", -1.0)):
        f = np.array([1.0, sgn, 1.0])
        tri = m.triangles[m.group(f"w.ail.{side}")]
        p = m.vertices[tri] * f  # starboard frame
        in_plane = np.abs((p - o) @ n) < 1e-9
        on = in_plane.all(axis=1)
        assert on.any(), side  # the aileron owns part of the step face
        # and none of it lies forward of where the aileron's own skin meets the joint plane
        # (its hinge points on C₁ and C₂)
        skin = in_plane.any(axis=1) & ~on
        assert (p[on][..., 0] >= p[skin][in_plane[skin]][:, 0].min() - 1e-9).all()
        assert ((p[on][..., 0] - le[0]) / chord > 0.6).all()
        areas[side] = (
            0.5 * np.linalg.norm(np.cross(p[on, 1] - p[on, 0], p[on, 2] - p[on, 0]), axis=1).sum()
        )
    assert areas["starboard"] == pytest.approx(areas["port"], rel=1e-12)


@pytest.mark.parametrize("name", list(EXPOSED))
def test_step_face_converges_to_the_exposed_area(name):
    secs, sym = V.CASES[name]
    _, joints, _ = V._wing_spec(secs, sym)
    o, n = joints[1]
    d = []
    for a, b in ((40, 4), (80, 8)):
        m = build_mesh(
            V._model(secs, sym), MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b)
        )
        d.append(_plane_area(m, "w", o, n) - EXPOSED[name])
    # second order (measured ratios 3.9–4.3 on A3/A4; A9's error is below 4e-6 m²)
    assert abs(d[1]) <= max(abs(d[0]) / 3.0, 1e-5), d


@pytest.mark.slow
def test_a4_step_face_is_the_exposed_area_within_the_reported_error():
    """The verifier's R4-G2 criterion, on the mesh's own step triangles (the verifier's test
    measures the strip rebuilt from the section rings, which the fix does not change; §14)."""
    secs, sym = V.CASES["A4 kink 150"]
    s = MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)
    m, _, (e,) = _gated(V._model(secs, sym), s)
    _, joints, _ = V._wing_spec(secs, sym)
    o, n = joints[1]
    step = _plane_area(m, "w", o, n)
    assert e.wetted_area is not None
    assert abs(step - EXPOSED["A4 kink 150"]) <= e.wetted_area, (step, e.wetted_area)


@pytest.mark.slow
@pytest.mark.parametrize("name", list(EXPOSED))
@pytest.mark.parametrize("level", [(40, 4), (80, 8)])
def test_accepted_area_estimates_are_in_band_against_the_exposed_surface(name, level):
    """rho = reported / true area error ∈ [0.95, 1.05], true = the documented surface with its
    step face the exposed area (before the fix, A4 at 40/4: true error 0.061 m², reported
    0.0016, rho = 0.026). Measured: 0.9999–1.0004 at 40/4 … 160/16."""
    secs, sym = V.CASES[name]
    o = V._oracle(secs, sym)
    a_true = o["A_spec"] - o["step_area"] + EXPOSED[name]
    s = MeshSettings(airfoil_intervals=level[0], spanwise_subdivisions=level[1])
    _, props, (e,) = _gated(V._model(secs, sym), s)
    assert e.method == "richardson"
    assert 0.95 <= e.wetted_area / abs(props[0].wetted_area - a_true) <= 1.05
    assert 0.95 <= e.volume / abs(props[0].volume - o["V_spec"]) <= 1.05
