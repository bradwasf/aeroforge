"""Section orientation of lifting surfaces independent of the sign of the span direction (D1).

Model definitions checked (``aeroforge.model.aircraft``): ``WingSection.twist`` is "positive
leading edge up, rotation about the section's local spanwise axis through the leading edge";
``Wing.symmetric`` mirrors the starboard definition about the x–z plane. A single surface
defined toward −y must therefore be the exact mirror image of the same surface defined
toward +y, and must equal the port half of the corresponding symmetric surface.

Tolerances: the mirrored definition differs from the original only by exact sign flips of
y (IEEE negation is exact, and ``û₀`` of the mirror is computed from negated components), so
vertices agree to round-off; 1e-12 m is used. Mesh keys are rounded to the 1e-9 m weld grid.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from geometry_cases import doc

from aeroforge.geometry import build_mesh, component_properties

MIRROR = np.array([1.0, -1.0, 1.0])
FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}


def _panel(dihedral_deg: float, length: float = 3.0) -> np.ndarray:
    g = math.radians(dihedral_deg)
    return np.array([0.4, length * math.cos(g), length * math.sin(g)])


# root, then one or more panel vectors (dx, dy, dz) from the previous section
CASES = {
    "planar": [_panel(0.0)],
    "dihedral_7": [_panel(7.0)],
    "anhedral_-15": [_panel(-15.0)],
    "canted_60": [_panel(60.0, 1.5)],
    "near_vertical_89": [_panel(89.0, 1.5)],
    "gull_kink": [_panel(12.0, 1.5), _panel(-4.0, 2.5)],
    "winglet": [_panel(0.0, 3.0), _panel(90.0, 0.6)],
}


TWISTS = tuple(math.radians(t) for t in (5.0, -2.0, 1.0))


def _sections(root, panels, twists=TWISTS):
    les = [np.asarray(root, float)]
    for p in panels:
        les.append(les[-1] + p)
    chords = np.linspace(1.4, 0.6, len(les))
    return [
        {
            "leading_edge": le.tolist(),
            "chord": float(c),
            "airfoil": "n2412",
            "twist": float(twists[i % len(twists)]),
        }
        for i, (le, c) in enumerate(zip(les, chords, strict=True))
    ]


def _wing(sections, symmetric=False, flap=True):
    w = {"role": "other", "symmetric": symmetric, "sections": sections}
    if flap:
        w["control_surfaces"] = {
            "flap": {
                "kind": "flap",
                "chord_fraction": 0.25,
                "eta_start": 0.1,
                "eta_end": 0.5,
                "deflection_min": 0.0,
                "deflection_max": 0.5,
            }
        }
    return doc({"wings": {"w": w}}, FOILS)


def _mirror_sections(sections):
    return [
        {**s, "leading_edge": (np.asarray(s["leading_edge"]) * MIRROR).tolist()} for s in sections
    ]


def _keys(v):
    return [tuple(k) for k in np.round(v / 1e-9).astype(np.int64)]


def _tri_set(v, tri):
    k = _keys(v)
    return {frozenset((k[a], k[b], k[c])) for a, b, c in tri}


def _line(m, name):
    return next(ln for ln in m.lines if ln.name == name).points


@pytest.mark.parametrize("case", list(CASES))
def test_minus_y_surface_is_mirror_of_plus_y_surface(case):
    secs = _sections([1.0, 0.3, 0.1], CASES[case])
    a = build_mesh(_wing(secs))
    b = build_mesh(_wing(_mirror_sections(secs)))
    assert a.n_vertices == b.n_vertices and a.n_triangles == b.n_triangles
    # identical geometry: vertex sets and triangle sets are mirror images
    va = np.array(sorted(map(tuple, a.vertices * MIRROR)))
    vb = np.array(sorted(map(tuple, b.vertices)))
    np.testing.assert_allclose(vb, va, atol=1e-12, rtol=0)
    assert _tri_set(a.vertices * MIRROR, a.triangles) == _tri_set(b.vertices, b.triangles)
    # same labelling of control-surface patches, mirrored lines
    for comp in a.components:
        ma = a.triangle_component == a.component_index(comp.name)
        mb = b.triangle_component == b.component_index(comp.name)
        assert _tri_set(a.vertices * MIRROR, a.triangles[ma]) == _tri_set(
            b.vertices, b.triangles[mb]
        )
    for ln in a.lines:
        np.testing.assert_allclose(_line(b, ln.name), ln.points * MIRROR, atol=1e-12, rtol=0)
    (pa,), (pb,) = component_properties(a), component_properties(b)
    assert pa.topology.watertight and pb.topology.watertight
    assert pb.wetted_area == pytest.approx(pa.wetted_area, rel=1e-12)
    assert pb.volume == pytest.approx(pa.volume, rel=1e-12) and pa.volume > 0


@pytest.mark.parametrize("case", [c for c in CASES if c != "winglet"])
def test_minus_y_surface_equals_port_half_of_symmetric_surface(case):
    secs = _sections([1.0, 0.3, 0.1], CASES[case])  # root off the plane: two shells
    sym = build_mesh(_wing(secs, symmetric=True, flap=False))
    single = build_mesh(_wing(_mirror_sections(secs), flap=False))
    port = sym.triangles[np.all(sym.vertices[sym.triangles][:, :, 1] < 0, axis=1)]
    assert len(port) == single.n_triangles
    assert _tri_set(sym.vertices, port) == _tri_set(single.vertices, single.triangles)
    np.testing.assert_allclose(
        _line(single, "w.leading_edge"), _line(sym, "w.port.leading_edge"), atol=1e-12, rtol=0
    )
    np.testing.assert_allclose(
        _line(single, "w.trailing_edge"), _line(sym, "w.port.trailing_edge"), atol=1e-12, rtol=0
    )


@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("dihedral_deg", [0.0, 7.0, -15.0, 60.0])
def test_positive_twist_raises_le_and_camber_points_up(sign, dihedral_deg):
    """Exact frame: û₀ = σ x̂ × ŝ with û₀·ẑ > 0. The TE line point is LE + c ĉ (chord line,
    X = 1) with ĉ = cos θ x̂ − sin θ û₀, so (LE − TE)·û₀ = c sin θ exactly (to round-off)."""
    th, c = math.radians(8.0), 1.2
    d = _panel(dihedral_deg) * np.array([0.0, sign, 1.0])
    s_hat = d / np.linalg.norm(d)
    u0 = np.cross([1.0, 0.0, 0.0], s_hat)
    u0 = u0 if u0[2] > 0 else -u0  # expected: up has a positive z component
    secs = [
        {"leading_edge": [0.0, 0.0, 0.0], "chord": c, "airfoil": "n2412", "twist": th},
        {"leading_edge": d.tolist(), "chord": c, "airfoil": "n2412", "twist": th},
    ]
    m = build_mesh(_wing(secs, flap=False))
    le, te = _line(m, "w.leading_edge"), _line(m, "w.trailing_edge")
    # TE point is the mid-point of the open NACA TE (on the chord line, X = 1)
    np.testing.assert_allclose((le - te) @ u0, c * math.sin(th), atol=1e-12)
    # untwisted: cambered section bulges toward +û₀ (mean of the section above the chord)
    secs0 = [{**s, "twist": 0.0} for s in secs]
    m0 = build_mesh(_wing(secs0, flap=False))
    assert float(np.mean(m0.vertices @ u0)) > 0.0


@pytest.mark.parametrize("dz", [1.5, -1.5], ids=["fin_up", "ventral_fin"])
def test_vertical_surfaces_upper_side_faces_port(dz):
    th = math.radians(6.0)
    secs = [
        {"leading_edge": [5.0, 0.0, 0.0], "chord": 1.0, "airfoil": "n2412", "twist": th},
        {"leading_edge": [5.3, 0.0, dz], "chord": 0.7, "airfoil": "n2412", "twist": th},
    ]
    m = build_mesh(_wing(secs, flap=False))
    le, te = _line(m, "w.leading_edge"), _line(m, "w.trailing_edge")
    # û₀ = −ŷ for vertical surfaces either way up: positive twist moves the LE to port
    np.testing.assert_allclose(
        (le - te)[[0, -1], 1], -np.array([1.0, 0.7]) * math.sin(th), atol=1e-12, rtol=0
    )
    m0 = build_mesh(_wing([{**s, "twist": 0.0} for s in secs], flap=False))
    assert float(np.mean(m0.vertices[:, 1])) < 0.0
    assert component_properties(m0)[0].topology.watertight


def test_surface_folding_past_vertical_stays_continuous_and_closed():
    # C-shaped surface: out to +y, up, then back toward −y over the top. σ is fixed by the
    # first non-vertical panel, so the section orientation is continuous (no flipped rings).
    secs = _sections([0.0, 0.0, 0.0], [_panel(0.0, 2.0), _panel(90.0, 0.8), _panel(180.0, 1.0)])
    m = build_mesh(_wing(secs, flap=False))
    (p,) = component_properties(m)
    assert p.topology.watertight and p.topology.euler_characteristic == 2
    assert p.volume is not None and p.volume > 0
