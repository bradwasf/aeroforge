"""Lofting, topology and integral properties of the geometry mesh.

Every reference value is analytic (derived in the test) or an independent quadrature.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from geometry_cases import cylinder, doc, ellipsoid_body, rect_wing, trapezoid
from scipy import integrate

from aeroforge.geometry import MeshSettings, build_mesh, component_properties, planform_checks
from aeroforge.model import body_volume, planform_area, span
from aeroforge.testing import example_aircraft, example_multirotor_dict

A = (0.29690, -0.12600, -0.35160, 0.28430, -0.10150)  # [NACA-R460] p. 4


def naca00_perimeter_and_area(t: float) -> tuple[float, float]:
    """Exact contour length (incl. the open TE base) and area of a NACA 00tt section.

    Arc length by adaptive quadrature in β with x = (1 − cos β)/2 (√x = sin(β/2) makes the
    integrand smooth); area in closed form.
    """
    k = t / 0.2

    def ds(b: float) -> float:
        x = 0.5 * (1 - math.cos(b))
        dx = 0.5 * math.sin(b)
        dy = k * (
            A[0] * 0.5 * math.cos(b / 2)
            + (A[1] + 2 * A[2] * x + 3 * A[3] * x**2 + 4 * A[4] * x**3) * dx
        )
        return math.hypot(dx, dy)

    arc = integrate.quad(ds, 0.0, math.pi, epsabs=1e-14, epsrel=1e-13, limit=400)[0]
    yte = k * sum(A)
    area = 2 * k * (A[0] * 2 / 3 + A[1] / 2 + A[2] / 3 + A[3] / 4 + A[4] / 5)
    return 2 * arc + 2 * yte, area


# --- wetted area -----------------------------------------------------------------------
def test_rectangular_wing_wetted_area_converges():
    # Analytic estimate S_wet = P·b + 2A (perimeter × span plus two tip caps; open TE base
    # included in P). The mesh replaces the contour by a chordal polygon: second-order error
    # in the cosine-spacing parameter. A-priori magnitude at n = 40: ≈ Δβ²/24·∫κ²|r'|³dβ
    # ≈ 1e-4 relative; we require < 1e-3 at n = 40 and an observed order in [1.8, 2.2].
    b, c = 4.0, 1.0
    P, Aa = naca00_perimeter_and_area(0.12)
    exact = P * b * c + 2 * Aa * c * c
    errs = []
    for n in (20, 40, 80, 160):
        m = build_mesh(rect_wing(b, c), MeshSettings(airfoil_intervals=n, spanwise_subdivisions=1))
        errs.append(abs(m.area() - exact) / exact)
        if n == 40:
            assert errs[-1] < 1e-3
    order = math.log2(errs[-2] / errs[-1])
    assert 1.8 <= order <= 2.2, (errs, order)


def test_volume_of_rectangular_wing_is_section_area_times_span():
    # Prism with polygonal section: V = A_poly·b exactly (divergence theorem on a prism);
    # A_poly from the shoelace formula on the same section points. Round-off tolerance 1e-12.
    from aeroforge.geometry import airfoil_properties, naca4

    n = 40
    m = build_mesh(rect_wing(3.0, 2.0), MeshSettings(airfoil_intervals=n))
    a_poly = airfoil_properties(naca4("0012", n)).area * 4.0
    assert m.volume() == pytest.approx(a_poly * 3.0, rel=1e-12)


# --- planform cross-check ---------------------------------------------------------------
@pytest.mark.parametrize("dihedral", [0.0, 7.0])
def test_planform_matches_model_derived(dihedral):
    # Untwisted linear loft: LE line arc length and the ruled LE–TE surface are the model's
    # span and planform area exactly (round-off 1e-12 relative).
    ac = trapezoid(dihedral)
    m = build_mesh(ac)
    (pc,) = planform_checks(m, ac)
    w = ac.geometry.wings["w"]
    assert pc.span_mesh == pytest.approx(span(w), rel=1e-12)
    assert pc.chord_surface_area == pytest.approx(planform_area(w), rel=1e-12)
    assert pc.span == span(w) and pc.area == planform_area(w)
    if dihedral == 0.0:
        # shadow of the closed shell on the x–y plane = planform (symmetric section spans
        # x/c ∈ [0, 1] exactly; every vertical line crosses upper and lower surface once)
        assert m.projected_area((0, 0, 1)) == pytest.approx(planform_area(w), rel=1e-12)


# --- symmetry and frames ----------------------------------------------------------------
def _index(v: np.ndarray) -> dict[tuple[int, int, int], int]:
    return {tuple(k): i for i, k in enumerate(np.round(v / 1e-9).astype(np.int64))}


@pytest.mark.parametrize("wid", ["main_wing", "htail"])
def test_mirrored_surfaces_produce_mirrored_meshes(wid):
    m = build_mesh(example_aircraft())
    mask = m.group(wid)
    tri = m.triangles[mask]
    used = np.unique(tri)
    idx = _index(m.vertices)
    mir = m.vertices[used] * np.array([1.0, -1.0, 1.0])
    keys = np.round(mir / 1e-9).astype(np.int64)
    mapping = {int(u): idx[tuple(k)] for u, k in zip(used, keys, strict=True)}
    # mirrored triangles (orientation reversed by the reflection) are exactly the triangles
    mt = np.vectorize(mapping.__getitem__)(tri)[:, ::-1]

    def canon(t):
        r = np.argmin(t, axis=1)
        return {tuple(np.roll(row, -k)) for row, k in zip(t, r, strict=True)}

    assert canon(mt) == canon(tri)
    # starboard/port control-surface patches have equal area and mirrored hinge lines
    for c in m.components:
        if c.parent == wid and c.name.endswith(".starboard"):
            port = c.name.replace(".starboard", ".port")
            a_s = m.area(m.triangle_component == m.component_index(c.name))
            a_p = m.area(m.triangle_component == m.component_index(port))
            assert a_s == pytest.approx(a_p, rel=1e-12)
            hs = next(ln for ln in m.lines if ln.name == f"{c.name}.hinge").points
            hp = next(ln for ln in m.lines if ln.name == f"{port}.hinge").points
            np.testing.assert_allclose(hp, hs * np.array([1, -1, 1]), atol=1e-15)


def test_frame_conventions():
    ac = example_aircraft()
    m = build_mesh(ac)

    def centroid(name, include_children=True):
        mask = (
            m.group(name) if include_children else (m.triangle_component == m.component_index(name))
        )
        return m.vertices[m.triangles[mask]].reshape(-1, 3).mean(axis=0)

    # right (starboard) wing tip at +y; ailerons on their own side
    lo, hi = (
        m.vertices[m.triangles[m.group("main_wing")]].reshape(-1, 3).min(0),
        m.vertices[m.triangles[m.group("main_wing")]].reshape(-1, 3).max(0),
    )
    assert hi[1] == pytest.approx(5.5, abs=0.05) and lo[1] == pytest.approx(-5.5, abs=0.05)
    assert centroid("main_wing.aileron.starboard", False)[1] > 3.0
    assert centroid("main_wing.aileron.port", False)[1] < -3.0
    # control surfaces sit aft of the hinge: aileron centroid x behind the wing centroid
    assert centroid("main_wing.aileron.starboard", False)[0] > centroid("main_wing")[0]
    # vertical tail rises to +z (tip LE z = 1.9 m) and stays near y = 0
    vt = m.vertices[m.triangles[m.group("vtail")]].reshape(-1, 3)
    assert vt[:, 2].max() == pytest.approx(1.9, abs=0.05)
    assert np.abs(vt[:, 1]).max() < 0.1
    # fuselage nose apex at the datum, x aft
    fu = m.vertices[m.triangles[m.group("fuselage")]].reshape(-1, 3)
    assert fu[:, 0].min() == pytest.approx(0.0, abs=1e-12)
    assert fu[:, 0].max() == pytest.approx(7.5, abs=1e-12)
    # gear markers reproduce model positions
    mk = {k.name: k for k in m.markers}
    assert mk["right"].position == (2.9, 1.2, -1.0) and mk["left"].position[1] == -1.2
    # rotor given only by solidity → flagged disk, normal along spin axis (−x)
    disk = next(c for c in m.components if c.name == "prop")
    assert disk.representation == "disk" and not disk.closed and "solidity" in disk.tags["reason"]
    nrm = m.face_normals[m.group("prop")]
    np.testing.assert_allclose(nrm, np.tile([-1.0, 0, 0], (len(nrm), 1)), atol=1e-12)


def test_rotor_blades_follow_rotation_and_pitch_sign():
    m = build_mesh(example_multirotor_dict())
    ac_d = example_multirotor_dict()
    n = MeshSettings().airfoil_intervals
    for ss in m.sections:
        if not ss.component.startswith("r"):
            continue
        rot = ac_d["geometry"]["rotors"][ss.component]
        a = np.array(rot["spin_axis"], float)
        sense = 1.0 if rot["rotation"] == "right_hand" else -1.0
        hub = np.array(rot["hub"], float)
        ring = ss.rings[0]  # root station (20 deg pitch)
        le, te = ring[n], 0.5 * (ring[0] + ring[-1])
        er = le + 0.25 * (te - le) - hub  # pitch axis at the quarter chord
        er -= np.dot(er, a) * a
        er /= np.linalg.norm(er)
        motion = sense * np.cross(a, er)
        assert np.dot(le - te, motion) > 0  # LE leads in the direction of rotation
        assert np.dot(le - te, a) > 0  # positive pitch: LE toward +spin_axis
        # pitch angle of the chord line relative to the disk plane = 20 deg
        ch = le - te
        assert math.degrees(math.atan2(np.dot(ch, a), np.dot(ch, motion))) == pytest.approx(
            20.0, abs=1e-9
        )


# --- bodies: volumes and convergence ---------------------------------------------------
def test_cylinder_volume_exact_polygon_and_second_order():
    # Polygonal prism: V = L·(K/2)·sin(2π/K)·r² exactly; relative error vs πr²L is
    # 1 − sin(2π/K)/(2π/K) = (2π/K)²/6 + O(K⁻⁴): observed order → 2.
    r, L = 0.7, 3.0
    errs = []
    for K in (16, 32, 64, 128):
        m = build_mesh(cylinder(r, L), MeshSettings(body_segments=K))
        v = m.volume()
        assert v == pytest.approx(L * K / 2 * math.sin(2 * math.pi / K) * r * r, rel=1e-12)
        assert m.topology().watertight
        errs.append(abs(v - math.pi * r * r * L) / (math.pi * r * r * L))
    assert math.log2(errs[-2] / errs[-1]) == pytest.approx(2.0, abs=0.01)


def test_circular_body_volume_equals_model_loft_times_polygon_factor():
    # Circular stations (w = h) with moving centres: each quad between rings is a planar
    # trapezoid, so the polyhedron is exactly the linear loft of K-gons inscribed in the
    # circles; its volume is body_volume (Simpson, exact) × K sin(2π/K)/(2π). Round-off 1e-12.
    ac = doc(
        {
            "bodies": {
                "b": {
                    "role": "fuselage",
                    "stations": [
                        {"center": [0, 0, 0], "width": 0, "height": 0},
                        {"center": [0.8, 0, 0.1], "width": 0.9, "height": 0.9},
                        {"center": [3.0, 0, 0.25], "width": 1.2, "height": 1.2},
                        {"center": [7.0, 0, 0.5], "width": 0.25, "height": 0.25},
                    ],
                }
            }
        }
    )
    K = 48
    m = build_mesh(ac, MeshSettings(body_segments=K))
    ref = body_volume(ac.geometry.bodies["b"]) * K * math.sin(2 * math.pi / K) / (2 * math.pi)
    assert m.volume() == pytest.approx(ref, rel=1e-12)
    (cp,) = component_properties(m, ac)
    assert cp.analytic_volume == body_volume(ac.geometry.bodies["b"])
    assert cp.topology.watertight and cp.topology.euler_characteristic == 2


def test_ellipsoid_volume_converges_second_order():
    # Tri-axial ellipsoid (b ≠ c: non-planar quads, the general case), cosine-spaced
    # stations with apexes, K = 2n segments. Both discretisations are secant approximations
    # of a surface that is smooth in (θ, φ): O(n⁻²). Require monotone decrease and an
    # observed order in [1.8, 2.2] between the two finest levels.
    a, b, c = 2.0, 0.5, 0.3
    exact = 4 / 3 * math.pi * a * b * c
    errs = []
    for n in (8, 16, 32, 64):
        m = build_mesh(ellipsoid_body(a, b, c, n), MeshSettings(body_segments=2 * n))
        assert m.topology().watertight
        errs.append(abs(m.volume() - exact) / exact)
    assert all(e1 > e2 for e1, e2 in itertools.pairwise(errs))
    order = math.log2(errs[-2] / errs[-1])
    assert 1.8 <= order <= 2.2, (errs, order)


@pytest.mark.parametrize(
    ("shape", "extra", "factor"),
    [
        ("rectangle", {}, 1.0),
        ("superellipse", {"exponent": 4.0}, math.gamma(1.25) ** 2 / math.gamma(1.5)),
    ],
)
def test_noncircular_body_shapes(shape, extra, factor):
    st = [
        {"center": [0, 0, 0], "width": 1.0, "height": 0.6, "shape": shape, **extra},
        {"center": [2.0, 0, 0], "width": 1.0, "height": 0.6, "shape": shape, **extra},
    ]
    ac = doc({"bodies": {"b": {"role": "pod", "stations": st}}})
    m = build_mesh(ac, MeshSettings(body_segments=64))
    assert m.topology().watertight
    exact = factor * 1.0 * 0.6 * 2.0
    if shape == "rectangle":
        # corners are mesh points (K ≡ 0 mod 8): the box is represented exactly
        assert m.volume() == pytest.approx(exact, rel=1e-12)
    else:
        # inscribed polygon of a convex section: volume below the exact value, within 1 %
        assert 0.99 * exact < m.volume() < exact


# --- watertightness ---------------------------------------------------------------------
def _assert_closed(m, shells: dict[str, int]):
    for name, n_shells in shells.items():
        t = m.topology(m.group(name))
        assert t.watertight, (name, t)
        assert t.euler_characteristic == 2 * n_shells, (name, t)


def test_example_aircraft_closed_components_are_watertight():
    m = build_mesh(example_aircraft())
    _assert_closed(m, {"main_wing": 1, "htail": 1, "vtail": 1, "fuselage": 1})
    m = build_mesh(example_multirotor_dict())
    _assert_closed(m, {"hub": 1, "r0": 2, "r1": 2, "r2": 2, "r3": 2})
    for p in component_properties(m):
        assert p.volume is not None and p.volume > 0


def test_variants_are_watertight():
    # closed TE, symmetric wing with root off the symmetry plane (two shells), coordinate
    # airfoil, kinked wing with dihedral break
    m = build_mesh(example_aircraft(), MeshSettings(closed_trailing_edge=True))
    _assert_closed(m, {"main_wing": 1, "htail": 1, "vtail": 1})
    gap = doc(
        {
            "wings": {
                "w": {
                    "role": "other",
                    "symmetric": True,
                    "sections": [
                        {"leading_edge": [0, 0.5, 0], "chord": 1.0, "airfoil": "n0012"},
                        {"leading_edge": [0.2, 3.0, 0.3], "chord": 0.6, "airfoil": "n0012"},
                    ],
                }
            }
        }
    )
    _assert_closed(build_mesh(gap), {"w": 2})
    from aeroforge.geometry import naca4

    coords = [tuple(map(float, p)) for p in naca4("2412", 60).selig()]
    kinked = doc(
        {
            "wings": {
                "w": {
                    "role": "main_wing",
                    "sections": [
                        {"leading_edge": [0, 0, 0], "chord": 1.5, "airfoil": "dat", "twist": 0.05},
                        {"leading_edge": [0.1, 2.0, 0.0], "chord": 1.2, "airfoil": "n0012"},
                        {
                            "leading_edge": [0.4, 4.0, 0.6],
                            "chord": 0.6,
                            "airfoil": "dat",
                            "twist": -0.03,
                        },
                    ],
                }
            }
        },
        {"n0012": {"naca": "0012"}, "dat": {"coordinates": coords}},
    )
    m = build_mesh(kinked)
    _assert_closed(m, {"w": 1})
    assert m.volume() > 0


# --- control surfaces -------------------------------------------------------------------
def test_control_surface_patch_location_and_hinge():
    b, c = 4.0, 1.0
    ac = rect_wing(
        b,
        c,
        flap={
            "kind": "flap",
            "chord_fraction": 0.3,
            "eta_start": 0.2,
            "eta_end": 0.6,
            "deflection_min": 0.0,
            "deflection_max": 0.5,
        },
    )
    m = build_mesh(ac, MeshSettings(airfoil_intervals=40))
    sel = m.triangle_component == m.component_index("w.flap")
    pts = m.vertices[m.triangles[sel]].reshape(-1, 3)
    # NACA 0012 is symmetric so surface x equals the station: patch spans x/c ∈ [0.7, 1]
    assert pts[:, 0].min() == pytest.approx(0.7, abs=1e-12)
    assert pts[:, 0].max() == pytest.approx(1.0, abs=1e-12)
    assert pts[:, 1].min() == pytest.approx(0.2 * b, abs=1e-12)
    assert pts[:, 1].max() == pytest.approx(0.6 * b, abs=1e-12)
    hinge = next(ln for ln in m.lines if ln.name == "w.flap.hinge").points
    np.testing.assert_allclose(hinge[[0, -1]], [[0.7, 0.8, 0.0], [0.7, 2.4, 0.0]], atol=1e-12)
    # patch + skin = whole shell; patch area = (aft upper + lower arc + TE base)·0.4 b
    from aeroforge.geometry import cosine_stations, naca4

    sec = naca4("0012", cosine_stations(40, [0.7]))
    st = sec.stations
    j = int(np.argmin(np.abs(st - 0.7)))
    arc = np.sum(np.hypot(*np.diff(sec.upper[j:], axis=0).T))
    expect = (2 * arc + sec.te_gap) * 0.4 * b
    assert m.area(sel) == pytest.approx(expect, rel=1e-12)
    assert m.topology(m.group("w")).watertight


def test_mesh_is_deterministic_and_sensitive():
    a = build_mesh(example_aircraft())
    b = build_mesh(example_aircraft())
    assert a.sha256() == b.sha256()
    d = example_aircraft().model_dump(mode="json")
    d["geometry"]["wings"]["main_wing"]["sections"][1]["chord"] = 1.21
    from aeroforge.model import Aircraft

    assert build_mesh(Aircraft.model_validate(d)).sha256() != a.sha256()
