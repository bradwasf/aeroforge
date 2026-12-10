"""Independent verification: geometry-derived planform and body quantities.

Oracles used (none of them reuses the implementation's per-panel closed forms):
* closed-form trapezoid relations from c(y) = c_r [1 − (1 − λ) y/(b/2)] (derived below);
* shoelace area of the planform outline polygon;
* Gauss–Legendre quadrature (3 points per panel, exact for the quadratic integrands c², c·x_LE);
* an exact closed form for the inscribed elliptic planform (fan of triangles, derived below);
* polar-integral evaluation of superellipse areas (periodic trapezoid rule).

Frame: structural, x aft, y right (starboard), z up (docs/conventions.md).
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.model import (
    Body,
    Wing,
    aspect_ratio,
    body_volume,
    mac_leading_edge,
    mean_aerodynamic_chord,
    planform_area,
    span,
)
from aeroforge.model.derived import section_eta

REL = 1e-12  # round-off only: every oracle below is exact in exact arithmetic


def wing(points, chords, *, symmetric=True, role="main_wing"):
    return Wing.model_validate(
        {
            "role": role,
            "symmetric": symmetric,
            "sections": [
                {"leading_edge": list(p), "chord": c, "airfoil": "a"}
                for p, c in zip(points, chords, strict=True)
            ],
        }
    )


# --- trapezoid: closed forms -------------------------------------------------------------
@settings(max_examples=200, deadline=None)
@given(
    cr=st.floats(0.2, 10.0),
    lam=st.floats(0.05, 2.0),
    semi=st.floats(0.5, 40.0),
    sweep=st.floats(-1.0, 1.2),
    x0=st.floats(-5, 20),
    z0=st.floats(-2, 2),
)
def test_trapezoid_closed_forms(cr, lam, semi, sweep, x0, z0):
    """c(y) = c_r (1 − (1−λ) η), η = y/s, s = b/2, x_LE(y) = x0 + y tanΛ.
    S = 2∫0^s c dy = c_r s (1+λ);  c̄ = ∫c² / ∫c = (2/3) c_r (1+λ+λ²)/(1+λ);
    ȳ = ∫c y / ∫c = (s/3)(1+2λ)/(1+λ);  x̄_LE = x0 + ȳ tanΛ;  AR = (2s)²/S."""
    ct = lam * cr
    t = math.tan(sweep)
    w = wing([(x0, 0.0, z0), (x0 + semi * t, semi, z0)], [cr, ct])
    S = cr * semi * (1 + lam)
    assert span(w) == pytest.approx(2 * semi, rel=REL)
    assert planform_area(w) == pytest.approx(S, rel=REL)
    assert mean_aerodynamic_chord(w) == pytest.approx(
        2 / 3 * cr * (1 + lam + lam**2) / (1 + lam), rel=REL
    )
    ybar = semi / 3 * (1 + 2 * lam) / (1 + lam)
    xm, ym, zm = mac_leading_edge(w)
    assert ym == pytest.approx(ybar, rel=REL)
    assert xm == pytest.approx(x0 + ybar * t, rel=REL, abs=REL * (abs(x0) + semi))
    assert zm == pytest.approx(z0, rel=REL, abs=1e-12)
    assert aspect_ratio(w) == pytest.approx(4 * semi**2 / S, rel=REL)
    assert section_eta(w) == [0.0, 1.0]


# --- cranked planforms vs. shoelace + Gauss-Legendre ------------------------------------
GL_X, GL_W = np.polynomial.legendre.leggauss(3)


def oracle_planar(points, chords):
    """Planar (z = const) half-wing: area by shoelace on the outline polygon; ∫c², ∫c x_LE,
    ∫c y by 3-point Gauss–Legendre per panel (exact for quadratics)."""
    le = [(p[0], p[1]) for p in points]
    te = [(p[0] + c, p[1]) for p, c in zip(points, chords, strict=True)]
    poly = le + te[::-1]
    xs, ys = np.array([p[0] for p in poly]), np.array([p[1] for p in poly])
    half_area = 0.5 * abs(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1)))
    i_c = i_c2 = i_cx = i_cy = 0.0
    for (p1, c1), (p2, c2) in zip(
        zip(points, chords, strict=True), zip(points[1:], chords[1:], strict=True), strict=False
    ):
        dy = p2[1] - p1[1]
        for xi, wi in zip(GL_X, GL_W, strict=True):
            t = (xi + 1) / 2
            c = c1 + (c2 - c1) * t
            x = p1[0] + (p2[0] - p1[0]) * t
            y = p1[1] + dy * t
            wt = wi * dy / 2
            i_c += wt * c
            i_c2 += wt * c * c
            i_cx += wt * c * x
            i_cy += wt * c * y
    return half_area, i_c, i_c2 / i_c, i_cx / i_c, i_cy / i_c


@settings(max_examples=200, deadline=None)
@given(
    n=st.integers(2, 6),
    data=st.data(),
)
def test_cranked_planar_wing_vs_shoelace_and_quadrature(n, data):
    ys = sorted(set(data.draw(st.lists(st.floats(0.0, 30.0), min_size=n, max_size=n))))
    if len(ys) < 2 or min(b - a for a, b in itertools.pairwise(ys)) < 1e-3:
        return
    xs = data.draw(st.lists(st.floats(-3.0, 10.0), min_size=len(ys), max_size=len(ys)))
    cs = data.draw(st.lists(st.floats(0.05, 8.0), min_size=len(ys), max_size=len(ys)))
    pts = [(x, y, 0.3) for x, y in zip(xs, ys, strict=True)]
    w = wing(pts, cs)
    half_area, i_c, cbar, xbar, ybar = oracle_planar(pts, cs)
    # shoelace on a possibly self-intersecting outline is not an area; skip those (swept
    # back then forward with large jumps) by requiring LE < TE ordering which always holds
    # here (c > 0), so the outline is simple for monotone y.
    assert planform_area(w) == pytest.approx(2 * half_area, rel=1e-11)
    assert planform_area(w) == pytest.approx(2 * i_c, rel=1e-11)
    assert mean_aerodynamic_chord(w) == pytest.approx(cbar, rel=1e-11)
    xm, ym, _ = mac_leading_edge(w)
    scale = max(abs(x) for x in xs) + max(ys)
    assert xm == pytest.approx(xbar, rel=1e-11, abs=1e-11 * scale)
    assert ym == pytest.approx(ybar, rel=1e-11, abs=1e-11 * scale)
    assert span(w) == pytest.approx(2 * (ys[-1] - ys[0]), rel=REL)


def test_cranked_wing_mac_is_area_weighted_panel_mac():
    """MAC of a two-panel wing = Σ S_i c̄_i / Σ S_i (additivity of ∫c² and ∫c)."""
    pts = [(0.0, 0.0, 0.0), (0.5, 3.0, 0.0), (1.5, 9.0, 0.0)]
    cs = [4.0, 2.5, 1.0]
    w = wing(pts, cs)
    p1 = wing(pts[:2], cs[:2])
    p2 = wing([(0.0, 0.0, 0.0), (1.0, 6.0, 0.0)], cs[1:])
    s1, s2 = planform_area(p1), planform_area(p2)
    want = (s1 * mean_aerodynamic_chord(p1) + s2 * mean_aerodynamic_chord(p2)) / (s1 + s2)
    assert planform_area(w) == pytest.approx(s1 + s2, rel=REL)
    assert mean_aerodynamic_chord(w) == pytest.approx(want, rel=REL)


# --- elliptic planform: exact area of the inscribed polygonal planform --------------------
@pytest.mark.parametrize("n", [3, 10, 57, 400])
@pytest.mark.parametrize("theta_tip", [0.6, 1.2, 0.95 * math.pi / 2])
def test_elliptic_planform_inscribed_polygon_exact(n, theta_tip):
    """Sections on the ellipse c(y) = c0 √(1 − (2y/b)²) at θ_i = i θ_tip / n,
    y_i = (b/2) sin θ_i, c_i = c0 cos θ_i, straight LE at x = 0.

    In coordinates (Y, X) = (2y/b, x/c0) the half planform is the polygon
    O, P_0 … P_n, T with P_i = (sin θ_i, cos θ_i) on the unit circle and T = (sin θ_n, 0).
    It is the fan of n triangles O P_i P_{i+1} (each ½ sin Δθ) plus the right triangle
    O P_n T (½ sin θ_n cos θ_n). Scaling back and doubling for both halves:
    S = c0 b [ (n/2) sin(θ_tip/n) + ½ sin θ_tip cos θ_tip ]   (exact, no truncation error)."""
    c0, b = 2.0, 12.0
    th = [i * theta_tip / n for i in range(n + 1)]
    w = wing([(0.0, b / 2 * math.sin(t), 0.0) for t in th], [c0 * math.cos(t) for t in th])
    want = (
        c0 * b * (n / 2 * math.sin(theta_tip / n) + 0.5 * math.sin(theta_tip) * math.cos(theta_tip))
    )
    # Tolerance: n-term fsum of O(1) terms: 1e-12 relative is ample.
    assert planform_area(w) == pytest.approx(want, rel=1e-12)
    assert span(w) == pytest.approx(b * math.sin(theta_tip), rel=1e-12)


# --- dihedral, vertical tails, frame conventions ----------------------------------------
def test_dihedral_uses_yz_arc_length_not_projection():
    """Convention (derived.py docstring; AeroSandbox's default 'yz' span is the same):
    span and area are measured along the y–z trace, so a 30° dihedral panel of length L has
    b = 2L (projected tip-to-tip would be 2L cos 30°)."""
    L, g = 5.0, math.radians(30)
    w = wing([(0, 0, 0), (0.4, L * math.cos(g), L * math.sin(g))], [2.0, 1.0])
    assert span(w) == pytest.approx(2 * L, rel=REL)
    assert planform_area(w) == pytest.approx(L * 3.0, rel=REL)
    xm, ym, zm = mac_leading_edge(w)
    # MAC point lies on the LE line at the chord-weighted station: ȳ/L = (1+2λ)/(3(1+λ))
    f = (1 + 2 * 0.5) / (3 * 1.5)
    assert (xm, ym, zm) == pytest.approx((0.4 * f, L * math.cos(g) * f, L * math.sin(g) * f))
    assert zm > 0  # z up: positive dihedral raises the MAC


def test_vertical_tail_non_symmetric():
    vt = wing([(6.6, 0, 0.5), (7.1, 0, 1.9)], [1.1, 0.6], symmetric=False, role="vertical_tail")
    h = 1.4
    assert span(vt) == pytest.approx(h, rel=REL)
    assert planform_area(vt) == pytest.approx(h * (1.1 + 0.6) / 2, rel=REL)
    lam = 0.6 / 1.1
    _, ym, zm = mac_leading_edge(vt)
    assert ym == 0.0
    assert zm == pytest.approx(0.5 + h / 3 * (1 + 2 * lam) / (1 + lam), rel=REL)


def test_symmetric_surface_rejects_port_side_sections():
    with pytest.raises(ValueError):
        wing([(0, 0, 0), (0, -3, 0)], [1, 1])


def test_root_offset_from_centreline_is_excluded_from_span():
    """Characterisation (documented in the report as a convention to state in the docs):
    a symmetric surface whose root section sits at y = 0.3 m reports b = 2(y_tip − y_root),
    i.e. without the 0.6 m carry-through; S likewise. Same as AeroSandbox's default
    ``include_centerline_distance=False``."""
    w = wing([(0, 0.3, 0), (0, 2.0, 0)], [1.0, 1.0], role="horizontal_tail")
    assert span(w) == pytest.approx(3.4, rel=REL)
    assert planform_area(w) == pytest.approx(3.4, rel=REL)


@pytest.mark.xfail(
    strict=True,
    reason="defect (major): `symmetric` defaults to True and a surface lying entirely in the "
    "symmetry plane (all y = 0, e.g. a vertical tail) is accepted and mirrored onto itself, "
    "silently doubling span and area (aircraft.py:238, 245-252)",
)
def test_surface_in_symmetry_plane_cannot_be_mirrored():
    try:
        vt = Wing.model_validate(
            {
                "role": "vertical_tail",  # user forgot symmetric=false
                "sections": [
                    {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "a"},
                    {"leading_edge": [0, 0, 2.0], "chord": 1.0, "airfoil": "a"},
                ],
            }
        )
    except ValueError:
        return  # acceptable fix: rejected
    assert planform_area(vt) == pytest.approx(2.0)  # the physical fin area


# --- bodies --------------------------------------------------------------------------------
def body(stations, shape="ellipse", exponent=None):
    return Body.model_validate(
        {
            "role": "fuselage",
            "stations": [
                {
                    "center": list(c),
                    "width": w,
                    "height": h,
                    "shape": shape,
                    **({"exponent": exponent} if exponent is not None else {}),
                }
                for c, w, h in stations
            ],
        }
    )


@settings(max_examples=200, deadline=None)
@given(
    w0=st.floats(0, 3),
    h0=st.floats(0, 3),
    w1=st.floats(0, 3),
    h1=st.floats(0, 3),
    L=st.floats(0.1, 20),
    dz=st.floats(-1, 1),
)
def test_box_and_elliptic_frustum_volume(w0, h0, w1, h1, L, dz):
    """∫0^L (w0 + Δw t/L)(h0 + Δh t/L) dt = L [w0 h0 + (w0 Δh + h0 Δw)/2 + Δw Δh/3];
    ellipse = π/4 × the same (area k·w·h); centre offsets do not matter (parallel sections)."""
    dw, dh = w1 - w0, h1 - h0
    box = L * (w0 * h0 + (w0 * dh + h0 * dw) / 2 + dw * dh / 3)
    st_ = [((1.0, 0, 0), w0, h0), ((1.0 + L, 0.2, dz), w1, h1)]
    assert body_volume(body(st_, "rectangle")) == pytest.approx(box, rel=1e-12, abs=1e-12 * L * 9)
    assert body_volume(body(st_)) == pytest.approx(math.pi / 4 * box, rel=1e-12, abs=1e-12 * L * 9)


def test_cone_and_cylinder_volume():
    D, L = 1.3, 4.0
    cone = body([((0, 0, 0), 0.0, 0.0), ((L, 0, 0), D, D)])
    assert body_volume(cone) == pytest.approx(math.pi * D**2 * L / 12, rel=1e-13)
    cyl = body([((0, 0, 0), D, D), ((1, 0, 0.5), D, D), ((L, 0, 0.1), D, D)])
    assert body_volume(cyl) == pytest.approx(math.pi * D**2 / 4 * L, rel=1e-13)


def _superellipse_area_polar(n: float, m: int = 20000) -> float:
    """Unit 'radius' (a = b = 1) superellipse area = ½∮ r(θ)² dθ,
    r = (|cos θ|^n + |sin θ|^n)^(−1/n). Periodic trapezoid rule (spectrally accurate for
    smooth n; algebraic O(h^{n+1}) for non-integer n ≥ 1)."""
    th = np.linspace(0, 2 * np.pi, m, endpoint=False)
    r2 = (np.abs(np.cos(th)) ** n + np.abs(np.sin(th)) ** n) ** (-2.0 / n)
    return float(0.5 * r2.sum() * (2 * np.pi / m))


@pytest.mark.parametrize("n", [1.0, 1.5, 2.0, 2.5, 4.0, 10.0])
def test_superellipse_section_area_factor(n):
    """Body with constant section w × h over length L: V = k(n) w h L where the unit
    superellipse area is 4 k(n) (w = h = 2)."""
    w, h, L = 2.0, 2.0, 1.0
    v = body([((0, 0, 0), w, h), ((L, 0, 0), w, h)], "superellipse", n)
    # Tolerance: n = 1 has a kink at the axes (trapezoid error ~h² ≈ 1e-7); others are
    # smoother. 1e-6 relative is fixed for all.
    assert body_volume(v) == pytest.approx(_superellipse_area_polar(n), rel=1e-6)


def test_mixed_shapes_rejected():
    b = Body.model_validate(
        {
            "role": "fuselage",
            "stations": [
                {"center": [0, 0, 0], "width": 1, "height": 1, "shape": "ellipse"},
                {"center": [1, 0, 0], "width": 1, "height": 1, "shape": "rectangle"},
            ],
        }
    )
    with pytest.raises(ValueError):
        body_volume(b)
