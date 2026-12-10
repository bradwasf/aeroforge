"""Property tests for airfoil import (T22-06): export → import round trip, normalisation
invariants, repanel convergence and preserved quantities, edit operations and constraints.

All reference geometry comes from AeroForge's NACA generators. Tolerances are fixed before
running, with the reasoning next to each.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.airfoil import (
    AirfoilImportError,
    EditRejectedError,
    apply_edit,
    apply_edits,
    evaluate_constraints,
    export_text,
    import_airfoil,
    normalise_coordinates,
    repanel,
)
from aeroforge.airfoil.checks import geometry_properties
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge
from aeroforge.airfoil.repanel import _le_resolved
from aeroforge.geometry.airfoil import naca, naca4, naca_thickness

HYP = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@st.composite
def naca_sections(draw):
    m = draw(st.integers(0, 9))
    p = draw(st.integers(1, 9)) if m else 0
    t = draw(st.integers(6, 24))
    n = draw(st.integers(20, 120))
    closed = draw(st.booleans())
    return naca4(f"{m}{p}{t:02d}", n, closed_te=closed).selig()


@st.composite
def affine(draw):
    scale = draw(st.floats(0.01, 1000.0))
    deg = draw(st.floats(-20.0, 20.0))
    off = (draw(st.floats(-1000.0, 1000.0)), draw(st.floats(-1000.0, 1000.0)))
    return scale, math.radians(deg), np.array(off)


def _apply(c, tr):
    s, a, off = tr
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return s * c @ r.T + off


# ======================================================================================
# round trip and normalisation invariants
# ======================================================================================
@HYP
@given(naca_sections(), affine(), st.sampled_from(["selig", "xfoil_plain", "lednicer",
                                                   "table", "json"]))
def test_round_trip_export_import(c, tr, fmt):
    """export → import → equal. 17-digit text and JSON round-trip doubles exactly, so the
    raw coordinates must be bit-identical. The normalised result must equal the
    normalisation of the untransformed section: rounding of the transformed values is
    ≤ 1e-16·(|offset|/scale + 1) ≤ 1e-11 relative to the chord, amplified at most
    2/(hκ_LE) ≤ 2/(1e-3·10) (LE sensitivity, see the corpus module) → ≤ 2e-9; 1e-8."""
    moved = _apply(c, tr)
    text = (json.dumps({"coordinates": moved.tolist()}) if fmt == "json"
            else export_text(moved, "rt", fmt))
    try:
        import_airfoil(export_text(c, "ref"))
    except AirfoilImportError as e:
        # Refused sections (design rule: x non-monotonic beyond the nose region; NACA
        # m ≥ 7, p = 1, t ≥ 18 % curl their lower surface back) are refused in every frame.
        assert e.code == "non_monotonic_surface"
        with pytest.raises(AirfoilImportError) as ei:
            import_airfoil(text)
        assert ei.value.code == e.code
        return
    r = import_airfoil(text)
    np.testing.assert_array_equal(r.raw_coordinates, moved)
    ref = normalise_coordinates(c)[0]
    assert float(np.max(np.abs(r.coordinates - ref))) <= 1e-8


@HYP
@given(naca_sections(), affine())
def test_normalisation_invariants(c, tr):
    """TE midpoint ↦ (1, 0) and spline LE ↦ (0, 0) (round-off, 1e-12 for O(1) values after
    the map; the map's own rounding is relative to |offset|/scale ≤ 1e5 → 1e-11);
    normalising again is the identity (1e-10: the LE root is re-solved to xtol 1e-14·L);
    the LE condition holds (residual ≤ 1e-10)."""
    out, rec = normalise_coordinates(_apply(c, tr))
    np.testing.assert_allclose(0.5 * (out[0] + out[-1]), [1.0, 0.0], atol=1e-10)
    sp = LoopSpline(out)
    le = find_leading_edge(out, sp)
    assert max(abs(le.point[0]), abs(le.point[1])) <= 1e-10
    assert abs(le.residual) <= 1e-10
    again, rec2 = normalise_coordinates(out)
    assert np.max(np.abs(np.asarray(rec2.matrix) - np.eye(2))) <= 1e-10
    assert max(map(abs, rec2.offset)) <= 1e-10
    np.testing.assert_allclose(again, out, atol=1e-10)
    np.testing.assert_allclose(rec.invert(out), _apply(c, tr), rtol=0,
                               atol=1e-12 * (1 + float(np.abs(_apply(c, tr)).max())))


def test_le_condition_tangent_normal_to_chord():
    """The spline LE of NACA 2412 satisfies (r − r_TE)·r' = 0 and is not the sample (0, 0):
    the NACA nose point is where thickness starts on the mean line, whose tangent is not
    normal to the chord for a cambered section."""
    c = naca4("2412", 200).selig()
    sp = LoopSpline(c)
    le = find_leading_edge(c, sp)
    te = 0.5 * (c[0] + c[-1])
    t = sp(le.s, 1)
    assert abs(float(np.dot(np.asarray(le.point) - te, t))) <= 1e-12
    assert 1e-5 < float(np.hypot(*le.point)) < 5e-3


# ======================================================================================
# repaneling
# ======================================================================================
def _surface_gap(a: np.ndarray, b: np.ndarray, exclude: tuple[float, float] | None = None
                 ) -> float:
    """Max normal (closest-point) distance from the spline of ``a`` to the spline of ``b``.

    ``b`` is sampled as a 400 000-vertex polyline (chord–arc error h²κ/8 ≤ 1e-9 for
    h = 5e-6 and κ ≤ 300); each of 20 000 points of ``a`` is projected onto the two
    segments at its nearest vertex. Points with x inside ``exclude`` are skipped.
    """
    from scipy.spatial import cKDTree

    sa, sb = LoopSpline(a), LoopSpline(b)
    q = sa(np.linspace(0.0, sa.length, 20001))
    if exclude is not None:
        q = q[(q[:, 0] < exclude[0]) | (q[:, 0] > exclude[1])]
    poly = sb(np.linspace(0.0, sb.length, 400001))
    _, k = cKDTree(poly).query(q)
    best = np.full(len(q), np.inf)
    for off in (-1, 0):
        i = np.clip(k + off, 0, len(poly) - 2)
        p0, p1 = poly[i], poly[i + 1]
        d = p1 - p0
        t = np.clip(np.einsum("ij,ij->i", q - p0, d) / np.einsum("ij,ij->i", d, d), 0, 1)
        best = np.minimum(best, np.hypot(*(q - (p0 + t[:, None] * d)).T))
    return float(best.max())


@pytest.mark.parametrize("code", ["0012", "23012", "2412"])
@pytest.mark.parametrize("spacing", ["cosine", "curvature"])
def test_repanel_converges(code, spacing):
    """Repanelled nodes lie on the input spline; the repanelled spline converges to it.
    Pre-registered: the max surface deviation decreases at every doubling with observed
    order ≥ 2 (any C² cubic interpolant of a smooth curve converges at least O(h²); cubic
    splines O(h⁴) away from the ends), and is ≤ 1e-6 c at 321 nodes.

    Deviation measure: normal (closest-point) distance. The first run measured the
    vertical deviation at equal x, which is ill-conditioned at the nose (dy/dx → ∞: a
    tangential LE shift of the spline shows as a large Δy); its maxima sat at x ≈ 0 for the
    curvature spacing (orders 1.50 for 23012, 1.72 for 2412 at 161 → 321).

    Smoothness matters: the NACA 4-digit mean line has a curvature jump at x = p
    (NACA-R460; docs/modules/geometry.md). The first run found the 2412 cosine order
    dropping to 1.36 at 161 → 321 with the maximum at x ≈ 0.40 = p, so for 2412 the order
    criterion is applied outside 0.35 < x < 0.45; the 1e-6 bound is global. 23012 was meant
    as the smooth cambered case, but its simple 5-digit mean line (cubic → linear at
    m = 0.2025, NACA-R537) has a jump in the third derivative there; with the normal
    distance the first run found its maximum at x ≈ 0.20 and order 1.91 at 161 → 321
    (curvature spacing; 3.0 over 161 → 641). The same ±0.05 window around the definition's
    singular station is applied. 0012 (no mean line) uses the full criterion."""
    c = normalise_coordinates(naca(code, 200).selig())[0]
    excl = {"2412": (0.35, 0.45), "23012": (0.1525, 0.2525)}.get(code)
    errs = [_surface_gap(repanel(c, n, spacing).coordinates, c, excl) for n in (41, 81, 161, 321)]
    assert _surface_gap(repanel(c, 321, spacing).coordinates, c) <= 1e-6
    orders = [math.log2(errs[i] / errs[i + 1]) for i in range(3)]
    assert all(o >= 2.0 for o in orders), (errs, orders)
    assert errs[-1] <= 1e-6, errs


@pytest.mark.parametrize("code", ["0012", "2412", "4415", "23012", "0006"])
@pytest.mark.parametrize("spacing", ["cosine", "curvature"])
@pytest.mark.parametrize("n", [121, 161, 241])
def test_repanel_preserves_quantities(code, spacing, n):
    """Stated tolerances (``PRESERVED_TOLERANCES``, fixed in repanel.py before this test)
    for ≥ 121 nodes from a 100-interval NACA input. The LE radius tolerance applies inside
    its resolution domain (``LE_RESOLUTION``, h/r ≤ 0.2 for input and output, added after
    the first run, see repanel.py; derived and extended by the kink condition in fix round 1,
    VA-11); outside it the comparison must be flagged unresolved."""
    c = normalise_coordinates(naca(code, 100).selig())[0]
    rp = repanel(c, n, spacing)
    assert rp.n_points == n and len(rp.coordinates) == n
    np.testing.assert_array_equal(rp.coordinates[[0, -1]], c[[0, -1]])
    pres = rp.preserved
    bad = {k: v for k, v in pres.items() if not v["ok"] and k != "le_radius"}
    assert not bad, bad
    le = pres["le_radius"]
    if le["resolved"]:
        assert le["ok"], le
    else:  # outside the derived domain (fix round 1, VA-11): never claimed
        assert not (_le_resolved(rp.le_h_over_r[0], rp.before.le_radius)
                    and _le_resolved(rp.le_h_over_r[1], rp.after.le_radius))
        assert not le["ok"]
    assert np.max(np.abs(rp.coordinates[rp.le_index])) <= 1e-9  # LE node on the spline LE


def test_repanel_cosine_spacing_shape():
    c = normalise_coordinates(naca4("0012", 100).selig())[0]
    rp = repanel(c, 161, "cosine")
    seg = np.hypot(*np.diff(rp.coordinates, axis=0).T)
    assert seg[0] < seg[40] and seg[79] < seg[40]  # clustered at TE and LE
    with pytest.raises(Exception, match="n_points"):
        repanel(c, 5)


# ======================================================================================
# edits and constraints
# ======================================================================================
def _p(c):
    return geometry_properties(normalise_coordinates(c)[0])


@pytest.fixture(scope="module")
def n0012():
    return normalise_coordinates(naca4("0012", 100).selig())[0]


@pytest.fixture(scope="module")
def n2412():
    return normalise_coordinates(naca4("2412", 100).selig())[0]


def test_scale_thickness_and_camber(n0012, n2412):
    """Scaling at equal x is exact for the points; the spline-measured maxima follow to the
    interpolation error of 100-interval data (≤ 1e-7 c, cf. the feat/geometry resampling
    bound), so ratios to 1e-6 relative. Measured in the frame the edit acted in
    (TFAC semantics: thickness and camber at equal chord-line x). Re-normalising after a
    camber change measures against a different chord line, because the spline LE moves;
    the first test run did that and found 2 × 0.99992 (finding recorded in the report)."""
    p0 = geometry_properties(n0012)
    p1 = geometry_properties(apply_edit(n0012, {"op": "scale_thickness", "factor": 1.25}))
    assert p1.max_thickness / p0.max_thickness == pytest.approx(1.25, rel=1e-6)
    assert abs(p1.max_camber) <= 1e-9
    q0 = geometry_properties(n2412)
    q1 = geometry_properties(apply_edit(n2412, {"op": "scale_camber", "factor": 2.0}))
    assert q1.max_camber / q0.max_camber == pytest.approx(2.0, rel=1e-6)
    assert q1.max_thickness == pytest.approx(q0.max_thickness, rel=1e-6)


def test_set_thickness_and_camber_reach_targets(n2412):
    """The factor is iterated until the measured value is within 1e-12 (≤ 6 iterations);
    tolerance 1e-9 leaves room for the iteration cap."""
    t = _p(apply_edit(n2412, {"op": "set_thickness", "t": 0.15})).max_thickness
    assert abs(t - 0.15) <= 1e-9
    c = _p(apply_edit(n2412, {"op": "set_camber", "camber": 0.035})).max_camber
    assert abs(c - 0.035) <= 1e-9
    with pytest.raises(EditRejectedError):
        apply_edit(normalise_coordinates(naca4("0012", 40).selig())[0],
                   {"op": "set_camber", "camber": 0.02})


def test_set_te_gap(n0012, n2412):
    """XFOIL TGAP behaviour: end points move by ±½Δgap·x̄·tfac along the gap unit vector.
    When the gap is normal to the chord (symmetric section) x̄ = tfac = 1 at both ends and
    the new gap is exact (1e-14). For a gap tilted by φ from the chord normal (NACA 2412:
    φ ≈ |dy_c/dx|(1) = 0.067) x̄ = 1 ± ½g·sin φ at the two ends; the first-order terms cancel
    and the gap error is second order, ≈ |Δgap|·(½g φ)²·(1/blend) ≈ 1e-11 → bound 1e-10.
    (The first test run assumed exactness for 2412 and measured 1.4e-11; recorded in the
    report.) The LE point (x̄ = 0) does not move; closing sets the gap to 0; opening a
    closed TE moves the ends perpendicular to the TE bisector (1e-9 rad)."""
    sym = apply_edit(n0012, {"op": "set_te_gap", "gap": 0.01, "blend": 0.8})
    assert float(np.hypot(*(sym[0] - sym[-1]))) == pytest.approx(0.01, abs=1e-14)
    out = apply_edit(n2412, {"op": "set_te_gap", "gap": 0.01, "blend": 0.8})
    assert float(np.hypot(*(out[0] - out[-1]))) == pytest.approx(0.01, abs=1e-10)
    j = int(np.argmin(np.hypot(*n2412.T)))
    assert float(np.max(np.abs(out[j] - n2412[j]))) <= 2e-6  # nearest sample, x̄ ≈ 1e-4
    closed = apply_edit(n2412, {"op": "set_te_gap", "gap": 0.0, "blend": 0.5})
    assert float(np.hypot(*(closed[0] - closed[-1]))) <= 1e-10  # same tilted-gap bound
    c4 = normalise_coordinates(naca4("4415", 100, closed_te=True).selig())[0]
    op = apply_edit(c4, {"op": "set_te_gap", "gap": 0.005, "blend": 1.0})
    g = op[0] - op[-1]
    assert float(np.hypot(*g)) == pytest.approx(0.005, abs=1e-14)
    sp = LoopSpline(c4)
    tu = sp(0.0, 1) / np.hypot(*sp(0.0, 1))
    tl = -sp(sp.length, 1) / np.hypot(*sp(sp.length, 1))
    bis = tu + tl
    assert abs(float(np.dot(g, bis))) / (np.hypot(*g) * np.hypot(*bis)) <= 1e-9


def test_set_le_radius():
    """LERSCL: the half-thickness near the nose is scaled by √factor, so the LE radius
    (∝ thickness²) scales by ``factor`` in the limit x → 0. Spline curvature of 200-interval
    data at the LE is accurate to O((h/r)²) ≈ 1e-3; tolerance 1 %."""
    c = normalise_coordinates(naca4("0012", 200).selig())[0]
    r0 = _p(c).le_radius
    r1 = _p(apply_edit(c, {"op": "set_le_radius", "factor": 2.0, "blend": 0.3})).le_radius
    assert r1 / r0 == pytest.approx(2.0, rel=0.01)
    assert r0 == pytest.approx(1.1019 * 0.12**2, rel=0.01)  # NACA-R460: r = 1.1019 t²


def test_affine_ops(n2412):
    a = 0.1
    r = apply_edit(n2412, {"op": "rotate", "angle": a})
    te = 0.5 * (r[0] + r[-1])
    # XFOIL ROTATE convention: clockwise positive, TE at (cos a, −sin a)
    np.testing.assert_allclose(te, [math.cos(a), -math.sin(a)], atol=1e-12)
    d = apply_edit(r, {"op": "derotate"})
    fr = geometry_properties(normalise_coordinates(d)[0])
    rec = normalise_coordinates(d)[1]
    assert abs(rec.rotation) <= 1e-12 and fr.max_thickness > 0
    t = apply_edit(n2412, {"op": "translate", "dx": 2.0, "dy": -1.0})
    np.testing.assert_allclose(t - n2412, np.tile([2.0, -1.0], (len(t), 1)), atol=1e-15)
    s = apply_edit(n2412, {"op": "scale", "factor": 3.0})
    np.testing.assert_allclose(s, 3 * n2412, rtol=1e-15)
    nrm = apply_edit(s, {"op": "normalise"})
    np.testing.assert_allclose(nrm, n2412, atol=1e-12)


@pytest.mark.parametrize("edit,code", [
    ({"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.2, "delta": 0.1}, "flap_hinge_outside"),
    ({"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.0, "delta": 2.0}, "invalid_edit"),
    ({"op": "move_highpoints", "x_thickness": 1.5}, "invalid_edit"),
    ({"op": "move_highpoints", "x_thickness": 0.02}, "invalid_edit"),  # map folds
    ({"op": "smooth", "x_from": 0.005, "x_to": 0.3}, "invalid_edit"),  # nose
    ({"op": "smooth", "x_from": 0.5, "x_to": 1.0}, "invalid_edit"),  # would move the TE
    ({"op": "smooth", "x_from": 0.5, "x_to": 0.4}, "invalid_edit"),
    ({"op": "move_control_point", "surface": "upper", "index": 1, "delta": 0.01},
     "edit_not_applicable"),
    ({"op": "explode"}, "invalid_edit"),
    ({"op": "scale", "factor": 2, "extra": 1}, "invalid_edit"),
    ({"op": "scale", "factor": -1}, "invalid_edit"),
    ({"op": "translate", "dx": float("nan"), "dy": 0}, "invalid_edit"),
    ({"op": "set_te_gap", "gap": 0.01, "blend": 0.0}, "invalid_edit"),
])
def test_edit_refusals(n2412, edit, code):
    with pytest.raises(EditRejectedError) as ei:
        apply_edit(n2412, edit)
    assert ei.value.code == code


def test_constraints_and_rejection(n2412):
    cons = [{"kind": "thickness_max", "min": 0.11}, {"kind": "thickness_at", "x": 0.3,
            "min": 0.10}, {"kind": "le_radius", "min": 0.01}, {"kind": "te_angle", "max": 0.5},
            {"kind": "closure", "hard": False}, {"kind": "area", "min": 0.05},
            {"kind": "camber_max", "value": 0.02}, {"kind": "camber_max_x", "max": 0.5},
            {"kind": "thickness_max_x", "min": 0.2}, {"kind": "te_gap", "max": 0.01}]
    res = evaluate_constraints(n2412, cons)
    assert [r.kind for r in res] == [c["kind"] for c in cons]
    by = {r.kind: r for r in res}
    assert by["closure"].ok is False and by["closure"].hard is False
    # camber of NACA 2412 measured vertically ≈ 0.0191 (not the 0.02 of the mean line)
    assert by["camber_max"].ok is False
    assert all(r.ok for r in res if r.kind not in ("closure", "camber_max"))
    hard = [c for c in cons if c["kind"] != "camber_max"]
    _, log = apply_edits(n2412, [{"op": "scale_thickness", "factor": 1.05}], hard)
    assert len(log) == 1
    with pytest.raises(EditRejectedError) as ei:
        apply_edits(n2412, [{"op": "scale_thickness", "factor": 1.05},
                            {"op": "set_thickness", "t": 0.10}], hard)
    assert ei.value.code == "constraint_violated"
    assert ei.value.diagnostic.data["edit_index"] == 1
    assert ei.value.diagnostic.data["constraint"]["kind"] == "thickness_max"
    # soft constraint never rejects
    apply_edits(n2412, [{"op": "set_te_gap", "gap": 0.02, "blend": 0.5}],
                [{"kind": "te_gap", "max": 0.01, "hard": False}])
    with pytest.raises(EditRejectedError):
        evaluate_constraints(n2412, [{"kind": "le_radius"}])


def test_thickness_from_naca_reference():
    """Independent check of the measured properties on analytic data: NACA 0012 max
    thickness 2·max y_t = 0.12·1.000288 (R460 coefficients, feat/geometry measurement) to
    2e-6 (spline interpolation of 200-interval data and parabolic refinement)."""
    c = normalise_coordinates(naca4("0012", 200).selig())[0]
    pr = _p(c)
    x = np.linspace(0.29, 0.31, 20001)
    assert pr.max_thickness == pytest.approx(2 * float(np.max(naca_thickness(x, 0.12))),
                                             abs=2e-6)
