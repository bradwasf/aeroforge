"""Derived planform quantities vs analytic trapezoid and elliptic results.

Trapezoidal half-wing, root chord c_r at y=0, tip chord c_t = λ c_r at y = b/2, chord linear
in y, leading edge x linear in y (any sweep). Direct integration gives:

* S   = 2 ∫_0^{b/2} c dy = (c_r + c_t) b / 2
* c̄   = ∫ c² dy / ∫ c dy = (2/3) c_r (1 + λ + λ²)/(1 + λ)
* ȳ   = ∫ c y dy / ∫ c dy = (b/2)(1 + 2λ) / (3 (1 + λ))   (spanwise MAC station)
* x̄_LE = x_r + (x_t − x_r) ȳ/(b/2)                         (LE is linear in y)
* AR  = b² / S

Elliptic planform c(y) = c0 √(1 − (2y/b)²):  S = π c0 b / 4,
c̄ = ∫c² dy / ∫c dy = (c0² · 2b/3) / (π c0 b/4) = 8 c0 / (3π).
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aeroforge.model import (
    Body,
    Wing,
    aspect_ratio,
    body_volume,
    mac_leading_edge,
    mean_aerodynamic_chord,
    planform_area,
    section_eta,
    span,
)

# Exact formulas evaluated in floating point: allow a few ulps of accumulated round-off.
REL_ROUNDOFF = 1e-12


def _wing(sections, symmetric=True, role="main_wing"):
    return Wing.model_validate(
        {
            "role": role,
            "symmetric": symmetric,
            "sections": [
                {"leading_edge": list(le), "chord": c, "airfoil": "a"} for le, c in sections
            ],
        }
    )


pos = st.floats(min_value=0.05, max_value=20.0)


@given(cr=pos, lam=st.floats(0.05, 1.5), half=pos, sweep=st.floats(-10, 10), z=st.floats(-1, 1))
def test_trapezoid_matches_analytic(cr, lam, half, sweep, z):
    ct = lam * cr
    xr, xt = 1.0, 1.0 + sweep
    w = _wing([((xr, 0.0, z), cr), ((xt, half, z), ct)])
    b = 2 * half
    assert span(w) == pytest.approx(b, rel=REL_ROUNDOFF)
    assert planform_area(w) == pytest.approx((cr + ct) * b / 2, rel=REL_ROUNDOFF)
    assert mean_aerodynamic_chord(w) == pytest.approx(
        2 / 3 * cr * (1 + lam + lam**2) / (1 + lam), rel=REL_ROUNDOFF
    )
    ybar = half * (1 + 2 * lam) / (3 * (1 + lam))
    xle, yle, zle = mac_leading_edge(w)
    assert yle == pytest.approx(ybar, rel=REL_ROUNDOFF)
    assert xle == pytest.approx(xr + (xt - xr) * ybar / half, rel=REL_ROUNDOFF, abs=1e-12)
    assert zle == pytest.approx(z, rel=REL_ROUNDOFF, abs=1e-12)
    assert aspect_ratio(w) == pytest.approx(b**2 / ((cr + ct) * b / 2), rel=REL_ROUNDOFF)


@given(cr=pos, lam=st.floats(0.05, 1.5), half=pos, t=st.floats(0.01, 0.99), sweep=st.floats(-5, 5))
def test_splitting_a_linear_panel_changes_nothing(cr, lam, half, t, sweep):
    """Inserting a section on the linear loft must leave all integrals unchanged."""
    ct = lam * cr
    a = ((0.0, 0.0, 0.0), cr)
    c = ((sweep, half, 0.0), ct)
    mid = ((t * sweep, t * half, 0.0), cr + t * (ct - cr))
    w1, w2 = _wing([a, c]), _wing([a, mid, c])
    for f in (span, planform_area, mean_aerodynamic_chord, aspect_ratio):
        assert f(w2) == pytest.approx(f(w1), rel=REL_ROUNDOFF)
    for u, v in zip(mac_leading_edge(w1), mac_leading_edge(w2), strict=True):
        assert v == pytest.approx(u, rel=REL_ROUNDOFF, abs=1e-12)


@given(phi=st.floats(0.0, 1.4), cr=pos, lam=st.floats(0.1, 1.0), half=pos)
def test_dihedral_rotation_invariance(phi, cr, lam, half):
    """Rotating a planar half-wing about the x axis (pure dihedral) keeps b, S, c̄."""
    flat = _wing([((0, 0, 0), cr), ((0.3, half, 0), lam * cr)])
    tilted = _wing([((0, 0, 0), cr), ((0.3, half * math.cos(phi), half * math.sin(phi)), lam * cr)])
    for f in (span, planform_area, mean_aerodynamic_chord):
        assert f(tilted) == pytest.approx(f(flat), rel=REL_ROUNDOFF)


def test_vertical_tail_uses_z_extent_and_is_not_doubled():
    w = _wing([((6.6, 0, 0.5), 1.1), ((7.1, 0, 1.9), 0.6)], symmetric=False, role="vertical_tail")
    assert span(w) == pytest.approx(1.4, rel=REL_ROUNDOFF)
    assert planform_area(w) == pytest.approx((1.1 + 0.6) / 2 * 1.4, rel=REL_ROUNDOFF)


def test_section_eta():
    w = _wing([((0, 0, 0), 2.0), ((0, 1, 0), 1.5), ((0, 4, 0), 1.0)])
    assert section_eta(w) == [0.0, 0.25, 1.0]


def _elliptic(n, c0=2.0, b=10.0):
    th = [i * (math.pi / 2) / n for i in range(n + 1)]
    secs = [((0.0, b / 2 * math.sin(t), 0.0), max(c0 * math.cos(t), 1e-9)) for t in th]
    return _wing(secs)


@pytest.mark.parametrize("n", [50, 100, 200])
def test_elliptic_planform_converges_to_analytic(n):
    """Elliptic wing discretised with sections at y = (b/2) sin θ_i, θ_i = iπ/(2n).

    Tolerance derived before running: the piecewise-linear loft is the trapezoid rule in y.
    Panel error = −Δy³ c''(ξ)/12 with Δy ≈ (b/2) cosθ Δθ and c'' = −4 c0/(b² cos³θ), i.e.
    c0 b Δθ³/24 per panel independent of θ; summed over n panels and divided by
    S/2 = π c0 b/8 the relative area error is ≈ π²/(24 n²) ≈ 0.41/n², and negative (the
    chord is concave, so linear interpolation underestimates). We bound |error| by 1/n²
    (≈2.4× the leading term, covering higher-order terms) and require the sign. The MAC
    integrand c² has the same panel-uniform Δθ³ error structure, so the same 1/n² bound is
    used for c̄. (The tip chord is set to 1e-9 m instead of 0 because chords must be > 0;
    its effect, < 1e-9·Δy, is far below the bound.)
    """
    c0, b = 2.0, 10.0
    w = _elliptic(n, c0, b)
    s_exact = math.pi * c0 * b / 4
    mac_exact = 8 * c0 / (3 * math.pi)
    err_s = planform_area(w) / s_exact - 1
    err_mac = mean_aerodynamic_chord(w) / mac_exact - 1
    assert -1 / n**2 <= err_s < 0
    assert abs(err_mac) <= 1 / n**2
    assert span(w) == pytest.approx(b, rel=REL_ROUNDOFF)


def test_elliptic_error_is_second_order():
    """Halving Δθ must cut the area error by ≈4 (second order, from the analysis above)."""
    c0, b = 2.0, 10.0
    s_exact = math.pi * c0 * b / 4
    e1 = abs(planform_area(_elliptic(100, c0, b)) - s_exact)
    e2 = abs(planform_area(_elliptic(200, c0, b)) - s_exact)
    assert 3.6 < e1 / e2 < 4.4


def _body(stations, shape="ellipse", exponent=None):
    return Body.model_validate(
        {
            "role": "fuselage",
            "stations": [
                {"center": list(c), "width": w, "height": h, "shape": shape, "exponent": exponent}
                for c, w, h in stations
            ],
        }
    )


@given(
    L=pos,
    w0=st.floats(0, 5),
    w1=st.floats(0, 5),
    h0=st.floats(0, 5),
    h1=st.floats(0, 5),
    dz=st.floats(-2, 2),
)
def test_body_volume_elliptic_frustum(L, w0, w1, h0, h1, dz):
    """V = (π/4)∫ w h dx with w, h linear: (π/4) L [w0h0/3 + (w0h1 + w1h0)/6 + w1h1/3]
    (direct integration of the product of two linear functions); centre shift dz must not
    matter (Cavalieri)."""
    b = _body([((0, 0, 0), w0, h0), ((L, 0, dz), w1, h1)])
    exact = math.pi / 4 * L * (w0 * h0 / 3 + (w0 * h1 + w1 * h0) / 6 + w1 * h1 / 3)
    assert body_volume(b) == pytest.approx(exact, rel=REL_ROUNDOFF, abs=1e-300)


def test_body_volume_cone_cylinder_and_box():
    D, L = 2.0, 3.0
    assert body_volume(_body([((0, 0, 0), 0, 0), ((L, 0, 0), D, D)])) == pytest.approx(
        math.pi * D**2 * L / 12, rel=REL_ROUNDOFF
    )  # cone: π R² L / 3
    assert body_volume(_body([((0, 0, 0), D, D), ((L, 0, 0), D, D)])) == pytest.approx(
        math.pi * D**2 * L / 4, rel=REL_ROUNDOFF
    )  # cylinder
    box = _body([((0, 0, 0), 2, 3), ((4, 0, 0), 2, 3)], shape="rectangle")
    assert body_volume(box) == pytest.approx(24.0, rel=REL_ROUNDOFF)
    # superellipse with n = 2 is the ellipse
    se = _body([((0, 0, 0), D, D), ((L, 0, 0), D, D)], shape="superellipse", exponent=2.0)
    assert body_volume(se) == pytest.approx(math.pi * D**2 * L / 4, rel=REL_ROUNDOFF)


def test_body_volume_mixed_shapes_is_ambiguous():
    b = Body.model_validate(
        {
            "role": "fuselage",
            "stations": [
                {"center": [0, 0, 0], "width": 1, "height": 1},
                {"center": [1, 0, 0], "width": 1, "height": 1, "shape": "rectangle"},
            ],
        }
    )
    with pytest.raises(ValueError, match="share one shape"):
        body_volume(b)
