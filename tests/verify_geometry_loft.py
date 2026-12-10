"""Independent verification: lofting, frames, control surfaces, bodies, rotors, topology and
the convergence claims of ``validation/reports/geometry.md``.

Independent oracles (no reuse of ``Mesh.volume`` / ``Mesh.area`` / ``Mesh.topology``):

* volume by the divergence theorem with the field F = (x, 0, 0):
  V = ∮ x n_x dA = Σ_T x̄_T (A n̂)_x,T (exact for planar triangles; different formula from the
  library's tetrahedral sum);
* triangle areas by Kahan's numerically stable Heron formula;
* an edge/orientation check written with Python dicts;
* the exact NACA 0012 contour length by Gauss–Kronrod quadrature after x = u² (smooth integrand).

Frame: structural, x aft, y right (starboard), z up (docs/conventions.md).
Tolerances: T8–T10, T14 (fixed before running; see validation/reports/geometry-verification.md).
"""

from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import pytest
from geometry_cases import cylinder, doc, ellipsoid_body, rect_wing
from scipy.integrate import quad

from aeroforge.geometry import MeshSettings, build_mesh
from aeroforge.geometry.airfoil import naca4
from aeroforge.geometry.properties import component_properties, planform_checks
from aeroforge.model import body_volume, planform_area, span
from aeroforge.testing import example_aircraft

A = (0.29690, -0.12600, -0.35160, 0.28430, -0.10150)  # [NACA-R460] p. 4 (verifier's reading)


# ======================================================================================
# independent mesh integrals
# ======================================================================================
def own_volume(v: np.ndarray, tri: np.ndarray) -> float:
    p = v[tri]
    an = 0.5 * np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])  # A n̂ (outward if CCW)
    xbar = p[:, :, 0].mean(axis=1)
    return math.fsum(xbar * an[:, 0])


def own_area(v: np.ndarray, tri: np.ndarray) -> float:
    p = v[tri]
    a = np.linalg.norm(p[:, 1] - p[:, 0], axis=1)
    b = np.linalg.norm(p[:, 2] - p[:, 1], axis=1)
    c = np.linalg.norm(p[:, 0] - p[:, 2], axis=1)
    s = np.sort(np.stack([a, b, c]), axis=0)[::-1]  # a ≥ b ≥ c (Kahan)
    a, b, c = s
    q = (a + (b + c)) * (c - (a - b)) * (c + (a - b)) * (a + (b - c))
    return math.fsum(0.25 * np.sqrt(np.maximum(q, 0.0)))


def own_topology(tri: np.ndarray) -> dict[str, int]:
    directed: dict[tuple[int, int], int] = defaultdict(int)
    undirected: dict[tuple[int, int], int] = defaultdict(int)
    for t in tri.tolist():
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            directed[(a, b)] += 1
            undirected[(min(a, b), max(a, b))] += 1
    verts = {i for t in tri.tolist() for i in t}
    return {
        "boundary": sum(1 for c in undirected.values() if c == 1),
        "nonmanifold": sum(1 for c in undirected.values() if c > 2),
        "same_direction_twice": sum(1 for c in directed.values() if c > 1),
        "euler": len(verts) - len(undirected) + len(tri),
    }


def shells(tri: np.ndarray) -> list[np.ndarray]:
    """Connected triangle sets (sharing an edge)."""
    parent = list(range(len(tri)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[tuple[int, int], int] = {}
    for k, t in enumerate(tri.tolist()):
        for i in range(3):
            e = (min(t[i], t[(i + 1) % 3]), max(t[i], t[(i + 1) % 3]))
            if e in owner:
                parent[find(k)] = find(owner[e])
            else:
                owner[e] = k
    groups: dict[int, list[int]] = defaultdict(list)
    for k in range(len(tri)):
        groups[find(k)].append(k)
    return [tri[np.array(g)] for g in groups.values()]


def check_closed_outward(mesh, name):
    mask = mesh.group(name)
    tri = mesh.triangles[mask]
    topo = own_topology(tri)
    assert topo["boundary"] == topo["nonmanifold"] == topo["same_direction_twice"] == 0, (
        name,
        topo,
    )
    sh = shells(tri)
    assert topo["euler"] == 2 * len(sh), (name, topo, len(sh))
    for s in sh:  # each shell encloses positive volume → outward normals everywhere
        assert own_volume(mesh.vertices, s) > 0, name
    return len(sh)


# ======================================================================================
# T8: library integrals vs independent integrals
# ======================================================================================
def test_t8_library_integrals_equal_independent_integrals():
    ac = example_aircraft()
    m = build_mesh(ac)
    for c in m.top_level():
        if c.representation != "loft":
            continue
        mask = m.group(c.name)
        tri = m.triangles[mask]
        assert m.area(mask) == pytest.approx(own_area(m.vertices, tri), rel=1e-12)
        assert m.volume(mask) == pytest.approx(own_volume(m.vertices, tri), rel=1e-12)
        check_closed_outward(m, c.name)


# ======================================================================================
# T10: convergence claims (validation/reports/geometry.md)
# ======================================================================================
def _naca0012_exact_perimeter_and_area():
    t = 0.12
    k = t / 0.2

    def dy_du(u):  # y(u²) = k(a0 u + a1 u² + a2 u⁴ + a3 u⁶ + a4 u⁸)
        return k * (A[0] + 2 * A[1] * u + 4 * A[2] * u**3 + 6 * A[3] * u**5 + 8 * A[4] * u**7)

    arc, _ = quad(
        lambda u: math.hypot(2 * u, dy_du(u)), 0.0, 1.0, epsabs=1e-14, epsrel=1e-12, limit=200
    )
    te = 2 * k * sum(A)
    area = 2 * k * (A[0] * 2 / 3 + A[1] / 2 + A[2] / 3 + A[3] / 4 + A[4] / 5)
    return 2 * arc + te, area


def test_t10_wetted_area_order_two():
    P, Asec = _naca0012_exact_perimeter_and_area()
    b = 4.0
    exact = P * b + 2 * Asec
    ns = [20, 40, 80, 160]
    errs = []
    for n in ns:
        m = build_mesh(rect_wing(b, 1.0), MeshSettings(airfoil_intervals=n))
        errs.append((exact - own_area(m.vertices, m.triangles)) / exact)
    orders = [math.log2(errs[i] / errs[i + 1]) for i in range(3)]
    # implementer's printed values (validation/reports/geometry.md)
    claimed_err = [6.327e-04, 1.579e-04, 3.944e-05, 9.860e-06]
    claimed_ord = [2.002, 2.001, 2.000]
    for e, ce in zip(errs, claimed_err, strict=True):
        assert abs(e - ce) <= 0.0006 * ce  # 4 printed significant figures
    for o, co in zip(orders, claimed_ord, strict=True):
        assert abs(o - co) <= 0.0015  # T10
    # Richardson (p = 2) estimate of the limit agrees with the exact area far better
    rich = errs[-1] - (errs[-2] - errs[-1]) / 3
    assert abs(rich) < errs[-1] / 50


def test_t10_ellipsoid_volume_order_two():
    a, b, c = 2.0, 0.5, 0.3
    exact = 4 / 3 * math.pi * a * b * c
    ns = [8, 16, 32, 64]
    errs, vols = [], []
    for n in ns:
        m = build_mesh(ellipsoid_body(a, b, c, n), MeshSettings(body_segments=2 * n))
        check_closed_outward(m, "e")
        v = own_volume(m.vertices, m.triangles)
        vols.append(v)
        errs.append((exact - v) / exact)
    orders = [math.log2(errs[i] / errs[i + 1]) for i in range(3)]
    claimed_err = [6.259e-02, 1.596e-02, 4.009e-03, 1.004e-03]
    claimed_ord = [1.972, 1.993, 1.998]
    for e, ce in zip(errs, claimed_err, strict=True):
        assert abs(e - ce) <= 0.0006 * ce
    for o, co in zip(orders, claimed_ord, strict=True):
        assert abs(o - co) <= 0.0015
    assert all(e > 0 for e in errs)  # inscribed polyhedron: monotone from below
    rich = vols[-1] + (vols[-1] - vols[-2]) / 3
    assert abs(rich - exact) / exact < errs[-1] / 50


@pytest.mark.parametrize("K", [16, 32, 64, 128])
def test_t9_cylinder_polygon_volume_exact(K):
    r, L = 0.7, 3.0
    m = build_mesh(cylinder(r, L), MeshSettings(body_segments=K))
    exact = L * K / 2 * math.sin(2 * math.pi / K) * r * r
    assert own_volume(m.vertices, m.triangles) == pytest.approx(exact, rel=1e-12)


def test_t9_circular_body_with_moving_centres_and_radii():
    st = [
        {"center": [0.0, 0.0, 0.0], "width": 0.4, "height": 0.4},
        {"center": [1.0, 0.1, 0.2], "width": 1.2, "height": 1.2},
        {"center": [2.5, -0.05, 0.3], "width": 0.9, "height": 0.9},
        {"center": [4.0, 0.0, 0.5], "width": 0.2, "height": 0.2},
    ]
    ac = doc({"bodies": {"b": {"role": "other", "stations": st}}})
    for K in (16, 48):
        m = build_mesh(ac, MeshSettings(body_segments=K))
        exact = body_volume(ac.geometry.bodies["b"]) * K * math.sin(2 * math.pi / K) / (2 * math.pi)
        assert own_volume(m.vertices, m.triangles) == pytest.approx(exact, rel=1e-12)


def test_rect_wing_volume_is_polygon_prism():
    b = 4.0
    m = build_mesh(rect_wing(b, 1.0), MeshSettings(airfoil_intervals=30))
    sec = naca4("0012", 30).selig()
    x, y = sec[:, 0], sec[:, 1]
    apoly = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    assert own_volume(m.vertices, m.triangles) == pytest.approx(apoly * b, rel=1e-12)


# ======================================================================================
# T14: frames, dihedral, sweep, twist, mirroring
# ======================================================================================
def _wing(sections, symmetric=True, cs=None, airfoils=None):
    w = {"role": "main_wing", "symmetric": symmetric, "sections": sections}
    if cs:
        w["control_surfaces"] = cs
    return doc(
        {"wings": {"w": w}}, airfoils or {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}
    )


def _line(m, name):
    return next(ln for ln in m.lines if ln.name == name).points


@pytest.mark.parametrize("dihedral_deg", [0.0, 7.0, 35.0])
@pytest.mark.parametrize("twist_deg", [0.0, 4.0, -3.0])
def test_t14_dihedral_sweep_twist_exact_le_te(dihedral_deg, twist_deg):
    g, th = math.radians(dihedral_deg), math.radians(twist_deg)
    s, sweep = 3.0, 0.8
    root = np.array([1.0, 0.4, 0.2])  # off the plane: two shells, no root-plane special case
    tip = root + np.array([sweep, s * math.cos(g), s * math.sin(g)])
    ac = _wing(
        [
            {"leading_edge": root.tolist(), "chord": 1.5, "airfoil": "n0012", "twist": th},
            {"leading_edge": tip.tolist(), "chord": 0.6, "airfoil": "n0012", "twist": th},
        ]
    )
    m = build_mesh(ac, MeshSettings(spanwise_subdivisions=3))
    le = _line(m, "w.starboard.leading_edge")
    te = _line(m, "w.starboard.trailing_edge")
    assert np.allclose(le[0], root, atol=1e-12) and np.allclose(le[-1], tip, atol=1e-12)
    # twist: rotation about ŝ = (0, cos Γ, sin Γ) through the LE, positive LE up.
    # chord direction = R_ŝ(θ) x̂ = cos θ x̂ − sin θ (x̂ × ŝ)  (right-hand rotation about ŝ)
    shat = np.array([0.0, math.cos(g), math.sin(g)])
    u0 = np.cross([1.0, 0, 0], shat)
    chat = math.cos(th) * np.array([1.0, 0, 0]) - math.sin(th) * u0
    # NACA 0012 open TE: TE midpoint is at chord 1 on the chord line
    for p_le, p_te, c in ((le[0], te[0], 1.5), (le[-1], te[-1], 0.6)):
        assert np.allclose(p_te, p_le + c * chat, atol=1e-12)
        if twist_deg > 0:
            assert p_le[2] - p_te[2] > 0  # LE up for positive twist (starboard, Γ < 90°)
    # port side is the exact mirror image (y → −y)
    lp = _line(m, "w.port.leading_edge")
    assert np.allclose(lp, le * [1, -1, 1], atol=0)
    pc = planform_checks(m, ac)[0]
    assert pc.span_mesh == pytest.approx(span(ac.geometry.wings["w"]), rel=1e-12)
    if twist_deg == 0.0:
        assert pc.chord_surface_area == pytest.approx(
            planform_area(ac.geometry.wings["w"]), rel=1e-12
        )
    assert check_closed_outward(m, "w") == 2  # root off the plane → two shells


def test_t14_symmetric_triangle_set_is_mirror_invariant():
    ac = example_aircraft()
    m = build_mesh(ac)
    for name in ("main_wing", "htail"):
        tri = m.triangles[m.group(name)]
        p = m.vertices[tri]
        key = {tuple(np.round(np.sort(t.reshape(-1)), 12)) for t in p.reshape(len(p), -1)}
        q = p * [1, -1, 1]
        keym = {tuple(np.round(np.sort(t.reshape(-1)), 12)) for t in q.reshape(len(q), -1)}
        assert key == keym


def test_t14_camber_and_twist_orientation_starboard_and_mirrored_port():
    # cambered NACA 2412, symmetric: both halves must have camber toward +z
    ac = _wing(
        [
            {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "n2412"},
            {"leading_edge": [0, 3, 0], "chord": 1.0, "airfoil": "n2412"},
        ]
    )
    m = build_mesh(ac)
    v = m.vertices[np.unique(m.triangles)]
    assert v[v[:, 1] > 0.1, 2].mean() > 0 and v[v[:, 1] < -0.1, 2].mean() > 0


@pytest.mark.xfail(
    strict=True,
    reason="defect D1: a non-symmetric surface defined toward −y is lofted upside down "
    "(û₀ = x̂ × ŝ = −ẑ) — camber points down and positive twist puts the LE DOWN, contrary to "
    "WingSection.twist ('positive leading edge up') — loft.py:233-237 / :284-298",
)
def test_d1_port_going_single_surface_orientation():
    th = math.radians(10.0)
    ac = _wing(
        [
            {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "n2412", "twist": th},
            {"leading_edge": [0, -3, 0], "chord": 1.0, "airfoil": "n2412", "twist": th},
        ],
        symmetric=False,
    )
    m = build_mesh(ac)
    le, te = _line(m, "w.leading_edge"), _line(m, "w.trailing_edge")
    assert le[0][2] - te[0][2] > 0  # positive twist: LE above TE
    m0 = build_mesh(
        _wing(
            [
                {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "n2412"},
                {"leading_edge": [0, -3, 0], "chord": 1.0, "airfoil": "n2412"},
            ],
            symmetric=False,
        )
    )
    assert m0.vertices[:, 2].mean() > 0  # camber toward +z, like its starboard counterpart


def test_vertical_fin_documented_orientation():
    # documented: ŝ = +z → û₀ = −y, the upper surface faces port
    ac = _wing(
        [
            {"leading_edge": [5, 0, 0], "chord": 1.0, "airfoil": "n2412"},
            {"leading_edge": [5.3, 0, 1.5], "chord": 0.7, "airfoil": "n2412"},
        ],
        symmetric=False,
    )
    m = build_mesh(ac)
    assert m.vertices[:, 1].mean() < 0
    check_closed_outward(m, "w")


# ======================================================================================
# control surfaces and hinge lines
# ======================================================================================
def _section_arc(points):
    return float(np.sum(np.linalg.norm(np.diff(points, axis=0), axis=1)))


@pytest.mark.parametrize("symmetric", [False, True])
def test_flap_patch_region_area_and_hinge(symmetric):
    b, c, n = 4.0, 1.0, 40
    cs = {
        "flap": {
            "kind": "flap",
            "chord_fraction": 0.3,
            "eta_start": 0.2,
            "eta_end": 0.6,
            "deflection_min": 0.0,
            "deflection_max": 0.6,
        }
    }
    ac = rect_wing(b, c, symmetric=symmetric, **cs)
    m = build_mesh(ac, MeshSettings(airfoil_intervals=n))
    sides = ["starboard", "port"] if symmetric else [None]
    from aeroforge.geometry.airfoil import cosine_stations, naca

    st = cosine_stations(n, [0.7])
    sec = naca("0012", st)
    j = int(np.where(st == 0.7)[0][0])
    # patch skin: upper arc hinge→TE + lower arc hinge→TE + TE base, times 0.4 b
    arc = _section_arc(sec.upper[j:]) + _section_arc(sec.lower[j:]) + sec.te_gap
    for side in sides:
        name = "w.flap" + (f".{side}" if side else "")
        mask = m.triangle_component == m.component_index(name)
        v = m.vertices[np.unique(m.triangles[mask])]
        sgn = -1.0 if side == "port" else 1.0
        assert v[:, 0].min() >= 0.7 - 1e-12 and v[:, 0].max() <= 1.0 + 1e-12
        ys = sgn * v[:, 1]
        assert ys.min() == pytest.approx(0.2 * b, abs=1e-12)
        assert ys.max() == pytest.approx(0.6 * b, abs=1e-12)
        assert own_area(m.vertices, m.triangles[mask]) == pytest.approx(arc * 0.4 * b, rel=1e-12)
        hinge = _line(m, name + ".hinge")
        assert np.allclose(hinge[0], [0.7, sgn * 0.2 * b, 0.0], atol=1e-12)
        assert np.allclose(hinge[-1], [0.7, sgn * 0.6 * b, 0.0], atol=1e-12)
    check_closed_outward(m, "w")


def test_hinge_on_tapered_dihedral_wing_follows_eta_and_mean_line():
    # η is the normalised y–z arc length; for a cambered NACA section the hinge point is the
    # mean-line point (x_h, y_c(x_h)) of the section (docs).
    g = math.radians(10.0)
    root = np.array([0.0, 0.0, 0.0])
    tip = np.array([0.5, 4 * math.cos(g), 4 * math.sin(g)])
    cs = {
        "ail": {
            "kind": "aileron",
            "chord_fraction": 0.25,
            "eta_start": 0.5,
            "eta_end": 0.9,
            "deflection_min": -0.3,
            "deflection_max": 0.3,
        }
    }
    ac = _wing(
        [
            {"leading_edge": root.tolist(), "chord": 1.6, "airfoil": "n2412"},
            {"leading_edge": tip.tolist(), "chord": 0.8, "airfoil": "n2412"},
        ],
        cs=cs,
    )
    m = build_mesh(ac)
    h = _line(m, "w.ail.starboard.hinge")
    ym = 0.02 / 0.6**2 * ((1 - 0.8) + 0.8 * 0.75 - 0.75**2)  # [NACA-R460] aft branch, x = 0.75
    shat = np.array([0.0, math.cos(g), math.sin(g)])
    u0 = np.cross([1.0, 0, 0], shat)
    for eta, p in ((0.5, h[0]), (0.9, h[-1])):
        le = root + eta * (tip - root)
        c = 1.6 + eta * (0.8 - 1.6)
        exp = le + c * (0.75 * np.array([1.0, 0, 0]) + ym * u0)
        assert np.allclose(p, exp, atol=1e-12), (p, exp)
    hp = _line(m, "w.ail.port.hinge")
    assert np.allclose(hp, h * [1, -1, 1], atol=0)


# ======================================================================================
# bodies, rotors, disks
# ======================================================================================
def test_box_and_apex_bodies():
    st = [
        {"center": [0, 0, 0], "width": 0.0, "height": 0.0},
        {"center": [1, 0, 0], "width": 1.0, "height": 0.6},
        {"center": [3, 0, 0.1], "width": 1.0, "height": 0.6},
        {"center": [4, 0, 0.2], "width": 0.0, "height": 0.0},
    ]
    ac = doc({"bodies": {"b": {"role": "other", "stations": st}}})
    m = build_mesh(ac, MeshSettings(body_segments=24))
    check_closed_outward(m, "b")
    # apex vertices are single points
    v = m.vertices
    assert np.sum(np.all(np.abs(v - [0, 0, 0]) < 1e-12, axis=1)) == 1
    box = [{**s, "shape": "rectangle"} for s in st[1:3]]
    mb = build_mesh(
        doc({"bodies": {"b": {"role": "other", "stations": box}}}), MeshSettings(body_segments=64)
    )
    assert own_volume(mb.vertices, mb.triangles) == pytest.approx(2.0 * 1.0 * 0.6, rel=1e-12)


def _rotor_ac(rotation, spin_axis, twist=0.3, n_blades=3, stations=True, airfoil="n0012"):
    r = {
        "role": "lift_rotor",
        "hub": [1.0, 2.0, 3.0],
        "spin_axis": spin_axis,
        "rotation": rotation,
        "radius": 1.0,
        "blade_count": n_blades,
    }
    if stations:
        r["stations"] = [
            {"r": 0.2, "chord": 0.2, "twist": twist},
            {"r": 1.0, "chord": 0.1, "twist": twist},
        ]
        if airfoil:
            r["airfoil"] = airfoil
    else:
        r["solidity"] = 0.05
    return doc({"rotors": {"r": r}})


@pytest.mark.parametrize("rotation", ["right_hand", "left_hand"])
@pytest.mark.parametrize("axis", [[0, 0, 1], [-1, 0, 0], [0, 0.6, 0.8]])
def test_rotor_blade_sense_pitch_axis_and_closure(rotation, axis):
    th = 0.3
    ac = _rotor_ac(rotation, axis, th)
    m = build_mesh(ac)
    a = np.array(axis, float)
    hub = np.array([1.0, 2.0, 3.0])
    omega = a if rotation == "right_hand" else -a  # angular velocity direction
    rings = [s.rings for s in m.sections if s.component == "r"]
    assert len(rings) == 3
    n = (rings[0].shape[1] - 1) // 2
    for rr in rings:
        for ring, (rad, chord) in ((rr[0], (0.2, 0.2)), (rr[-1], (1.0, 0.1))):
            le, te = ring[n], 0.5 * (ring[0] + ring[-1])
            qc = le + 0.25 * (te - le)
            er = qc - hub
            # pitch axis (quarter chord, on the chord line) lies on the radial line at r
            assert np.linalg.norm(er) == pytest.approx(rad, abs=1e-12)
            assert abs(np.dot(er, a)) <= 1e-12
            vel = np.cross(omega, er)  # blade velocity at the quarter chord
            chord_dir = (te - le) / np.linalg.norm(te - le)
            assert np.dot(le - te, vel) > 0  # LE leads
            # pitch: angle between chord and disk plane, LE toward +spin_axis, = θ
            assert math.asin(np.dot(-chord_dir, a)) == pytest.approx(th, abs=1e-12)
            assert np.linalg.norm(te - le) == pytest.approx(chord, rel=1e-12)
    comp = m.components[m.component_index("r")]
    assert comp.tags["pitch_axis_x_over_c"] == 0.25 and "assumption" in comp.tags["note"]
    assert check_closed_outward(m, "r") == 3


@pytest.mark.parametrize("stations,airfoil", [(False, None), (True, None)])
def test_disk_fallback_flagged_and_excluded(stations, airfoil):
    ac = _rotor_ac("right_hand", [0, 0, 1], stations=stations, airfoil=airfoil)
    m = build_mesh(ac)
    c = m.components[m.component_index("r")]
    assert c.representation == "disk" and c.closed is False and c.kind == "rotor_disk"
    assert "reason" in c.tags and any("disk representation" in w for w in m.warnings)
    (p,) = component_properties(m, ac)
    assert p.volume is None
    # disk is a planar fan normal to the spin axis, radius R
    v = m.vertices[np.unique(m.triangles)] - [1.0, 2.0, 3.0]
    assert np.max(np.abs(v[:, 2])) <= 1e-12
    assert np.max(np.linalg.norm(v, axis=1)) == pytest.approx(1.0, abs=1e-12)


# ======================================================================================
# watertightness sweep
# ======================================================================================
def _random_aircraft(rng):
    coords = [list(map(float, p)) for p in naca4("4412", 30).selig()]

    def wing(tag):
        ns = int(rng.integers(2, 5))
        y0 = 0.0 if rng.random() < 0.6 else float(rng.uniform(0.1, 0.5))
        le = np.array([float(rng.uniform(-1, 1)), y0, float(rng.uniform(-0.3, 0.3))])
        secs = []
        for _ in range(ns):
            secs.append(
                {
                    "leading_edge": le.tolist(),
                    "chord": float(rng.uniform(0.3, 2)),
                    "twist": float(rng.uniform(-0.15, 0.15)),
                    "airfoil": str(rng.choice(["a", "b", "c", "d"])),
                }
            )
            g = math.radians(rng.uniform(-20, 60))
            L = float(rng.uniform(0.5, 3))
            le = le + np.array([rng.uniform(-0.2, 1.0) * L, L * math.cos(g), L * math.sin(g)])
        cs = {}
        if rng.random() < 0.7:
            e0 = float(rng.uniform(0, 0.6))
            cs[f"f{tag}"] = {
                "kind": "flap",
                "chord_fraction": float(rng.uniform(0.1, 0.4)),
                "eta_start": e0,
                "eta_end": float(min(1.0, e0 + rng.uniform(0.1, 0.5))),
                "deflection_min": 0.0,
                "deflection_max": 0.5,
            }
        return {"role": "other", "symmetric": bool(rng.random() < 0.6), "sections": secs,
                "control_surfaces": cs}  # fmt: skip

    def body():
        n = int(rng.integers(2, 6))
        shape = str(rng.choice(["ellipse", "rectangle", "superellipse"]))
        st, x = [], 0.0
        for i in range(n):
            zero = i in (0, n - 1) and n > 2 and rng.random() < 0.5
            s = {
                "center": [x, float(rng.uniform(-0.2, 0.2)), float(rng.uniform(-0.2, 0.2))],
                "width": 0.0 if zero else float(rng.uniform(0.2, 1.5)),
                "height": 0.0 if zero else float(rng.uniform(0.2, 1.5)),
                "shape": shape,
            }
            if shape == "superellipse":
                s["exponent"] = float(rng.uniform(1.5, 5))
            st.append(s)
            x += float(rng.uniform(0.3, 2))
        return {"role": "other", "stations": st}

    ax = rng.normal(size=3)
    ax /= np.linalg.norm(ax)
    rotor = {
        "role": "lift_rotor",
        "hub": rng.uniform(-2, 2, 3).tolist(),
        "spin_axis": ax.tolist(),
        "rotation": str(rng.choice(["right_hand", "left_hand"])),
        "radius": float(rng.uniform(0.3, 2)),
        "blade_count": int(rng.integers(2, 6)),
        "airfoil": "a",
        "stations": [
            {"r": 0.2, "chord": 0.1, "twist": 0.4},
            {"r": 0.6, "chord": 0.08, "twist": 0.2},
            {"r": 1.0, "chord": 0.05, "twist": 0.1},
        ],
    }
    foils = {"a": {"naca": "0012"}, "b": {"naca": "23015"}, "c": {"coordinates": coords},
             "d": {"naca": "2412"}}  # fmt: skip
    return doc({"wings": {"w0": wing(0), "w1": wing(1)}, "bodies": {"b": body()},
                "rotors": {"r": rotor}}, foils)  # fmt: skip


def test_watertight_outward_random_sweep():
    rng = np.random.default_rng(20261210)
    built = 0
    for _ in range(60):
        try:
            ac = _random_aircraft(rng)
        except ValueError:  # pragma: no cover - the generator only produces valid models
            continue
        s = MeshSettings(
            airfoil_intervals=int(rng.integers(8, 41)),
            spanwise_subdivisions=int(rng.integers(1, 5)),
            body_segments=8 * int(rng.integers(1, 6)),
            closed_trailing_edge=bool(rng.random() < 0.3),
        )
        m = build_mesh(ac, s)
        for c in m.top_level():
            check_closed_outward(m, c.name)
        built += 1
    assert built == 60


# ======================================================================================
# degenerate inputs
# ======================================================================================
@pytest.mark.xfail(
    strict=True,
    reason="defect D3: a body whose stations all have zero size is accepted by the model and "
    "lofted into an EMPTY component that component_properties reports as watertight with "
    "volume 0.0 and no warning (loft.py:504-546, mesh.py:251-274)",
)
def test_d3_all_zero_body_flagged():
    st = [
        {"center": [0, 0, 0], "width": 0, "height": 0},
        {"center": [1, 0, 0], "width": 0, "height": 0},
    ]
    ac = doc({"bodies": {"b": {"role": "other", "stations": st}}})
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # numpy "Mean of empty slice"
        m = build_mesh(ac)
    (p,) = component_properties(m, ac)
    assert m.n_triangles == 0 and p.volume == 0.0  # what happens today (precondition)
    assert m.warnings or not p.topology.watertight  # expected: flagged
