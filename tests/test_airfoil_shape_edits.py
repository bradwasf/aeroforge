"""deflect_flap, move_highpoints, smooth and AirfoilDefinition edits (T22-06 follow-up).

Tolerances are fixed before the tests were run; each is justified next to it. The XFOIL
oracle checks of FLAP and HIGH are in ``test_airfoil_import_xfoil.py``.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from airfoil_import_corpus import FIXTURES

from aeroforge.airfoil import (
    EditRejectedError,
    edit_coordinates,
    edit_definition,
    evaluate_definition,
    import_airfoil,
    normalise_coordinates,
)
from aeroforge.airfoil.checks import check_geometry, geometry_properties
from aeroforge.airfoil.normalise import LoopSpline
from aeroforge.airfoil.shape_edits import _rot
from aeroforge.geometry.airfoil import naca


def _norm(code: str, n: int, closed: bool = False) -> np.ndarray:
    return normalise_coordinates(naca(code, n, closed_te=closed).selig())[0]


def _flap(c, xh, yh, deg):
    r = edit_coordinates(c, {"op": "deflect_flap", "x_hinge": xh, "y_hinge": yh,
                             "delta": math.radians(deg)})
    return r, next(d for d in r.diagnostics if d.code == "flap_deflected").data


# ======================================================================================
# deflect_flap
# ======================================================================================
FLAPS = [("2412", 60, False, 0.7, 0.015, 5.0), ("2412", 60, False, 0.7, 0.015, -12.0),
         ("0012", 100, False, 0.75, 0.0, 20.0), ("4415", 80, True, 0.8, 0.02, -10.0),
         ("23012", 100, False, 0.65, 0.01, 30.0)]


@pytest.mark.parametrize(("code", "n", "closed", "xh", "yh", "deg"), FLAPS)
def test_flap_is_exact_rigid_rotation_with_arc_and_trim(code, n, closed, xh, yh, deg):
    """Every output point is (a) an input point (fixed part, bit-identical), (b) the rotated
    image of an input point (flap part; 1e-15 = a few ulps of O(1) values), (c) on the gap
    arc (|q − h| = rho_f to 1e-14) or (d) the closing corner P₁. The gap arc is tangent to the
    surface at P_f (radius ⟂ tangent, 1e-12 relative), R(P₂) = P₁ (1e-12: the root solves are
    to 1e-15·perimeter), the TE gap is unchanged and the TE midpoint rotates rigidly
    (1e-15), and the result passes the geometry checks."""
    c = _norm(code, n, closed)
    r, d = _flap(c, xh, yh, deg)
    q = r.coordinates
    h = np.array([xh, yh])
    a = math.radians(deg)
    rot = _rot(c, h, a)
    pf = np.asarray(d["gap_break"])
    p1, p2 = (np.asarray(v) for v in d["overlap_breaks"])
    for pt in q:
        fixed = np.min(np.max(np.abs(c - pt), axis=1)) == 0.0
        moved = np.min(np.max(np.abs(rot - pt), axis=1)) <= 1e-15
        on_arc = abs(float(np.hypot(*(pt - h))) - d["gap_radius"]) <= 1e-14
        corner = float(np.max(np.abs(pt - p1))) == 0.0
        assert fixed or moved or on_arc or corner, pt
    sp = LoopSpline(c)
    tf = sp(d["gap_break_s"], 1)
    assert abs(float(np.dot(pf - h, tf))) <= 1e-12 * np.hypot(*(pf - h)) * np.hypot(*tf)
    assert float(np.hypot(*(_rot(p2, h, a)[0] - p1))) <= 1e-12
    assert float(np.hypot(*(q[0] - q[-1]))) == pytest.approx(
        float(np.hypot(*(c[0] - c[-1]))), abs=1e-15)
    np.testing.assert_allclose(0.5 * (q[0] + q[-1]), _rot(0.5 * (c[0] + c[-1]), h, a)[0],
                               atol=1e-15)
    _, chk = check_geometry(normalise_coordinates(q)[0])
    assert not [x for x in chk if x.severity == "error"], [x.code for x in chk]
    assert d["n_points_after"] == len(q)


def test_flap_mirror_symmetry_and_zero():
    """NACA 0012 with the hinge on the chord: flap(−δ) is the mirror image of flap(δ)
    (y → −y, order reversed) to round-off (1e-14: independent root solves on mirrored
    data). δ = 0 returns the input."""
    c = _norm("0012", 100)
    up, _ = _flap(c, 0.75, 0.0, 15.0)
    dn, _ = _flap(c, 0.75, 0.0, -15.0)
    mirror = dn.coordinates[::-1] * np.array([1.0, -1.0])
    assert up.coordinates.shape == mirror.shape
    assert float(np.max(np.abs(up.coordinates - mirror))) <= 1e-14
    z, _ = _flap(c, 0.75, 0.0, 0.0)
    np.testing.assert_array_equal(z.coordinates, c)


def test_flap_refusals():
    c = _norm("2412", 60)
    for edit, code in [
        ({"x_hinge": 0.7, "y_hinge": 0.3, "delta": 0.1}, "flap_hinge_outside"),
        # hinge near the nose: the closing break would have to pass the leading edge
        ({"x_hinge": 0.05, "y_hinge": 0.02, "delta": 1.5}, "flap_overlap_unresolved"),
        ({"x_hinge": 0.7, "y_hinge": 0.0, "delta": 1.6}, "invalid_edit"),
    ]:
        with pytest.raises(EditRejectedError) as ei:
            edit_coordinates(c, {"op": "deflect_flap", **edit})
        assert ei.value.code in (code, "self_intersection"), ei.value.code


# ======================================================================================
# move_highpoints
# ======================================================================================
def test_highpoints_identity_map_is_identity():
    """x_new = x_old for both: the map is the identity and y is rebuilt as c ± h at each
    point's own x, which is the point itself (1e-12: Newton inversion of x(s) to round-off)."""
    c = _norm("2412", 100)
    p = geometry_properties(c)
    r = edit_coordinates(c, {"op": "move_highpoints", "x_thickness": p.x_max_thickness,
                             "x_camber": p.x_max_camber})
    assert float(np.max(np.abs(r.coordinates - c))) <= 1e-12


@pytest.mark.parametrize(("code", "xt", "xc"), [("2412", 0.35, 0.5), ("4415", 0.25, 0.3),
                                                ("0012", 0.4, None), ("23012", 0.33, 0.2)])
def test_highpoints_reach_targets_and_keep_values(code, xt, xc):
    """Measured in the edit frame (TFAC/HIGH semantics act at equal chord-line x): the new
    high points are at the targets within 2e-3 (flat maxima, same resolution as the repanel
    x tolerance); max thickness and camber values are unchanged within 1e-5 (sliding along x
    keeps the values; interpolation of 100-interval data); x of every point and the TE
    points are unchanged (exact)."""
    c = _norm(code, 100)
    p0 = geometry_properties(c)
    e = {"op": "move_highpoints", "x_thickness": xt}
    if xc is not None:
        e["x_camber"] = xc
    r = edit_coordinates(c, e)
    q = r.coordinates
    p1 = geometry_properties(q)
    assert abs(p1.x_max_thickness - xt) <= 2e-3
    assert abs(p1.max_thickness - p0.max_thickness) <= 1e-5
    if xc is not None:
        assert abs(p1.x_max_camber - xc) <= 2e-3
        assert abs(p1.max_camber - p0.max_camber) <= 1e-5
    np.testing.assert_array_equal(q[:, 0], c[:, 0])
    np.testing.assert_array_equal(q[[0, -1]], c[[0, -1]])


def test_highpoints_le_radius_scales_by_x_ratio():
    """Thickness move on a symmetric section: near x = 0, h_new(x) = h(x·x_old/x_new), so the
    LE radius scales by x_old/x_new exactly in the limit; LE-radius tolerance 2 % (resolved
    domain: 200 intervals, h/r < 0.2)."""
    c = _norm("0012", 200)
    p0 = geometry_properties(c)
    r = edit_coordinates(c, {"op": "move_highpoints", "x_thickness": 0.4})
    p1 = geometry_properties(r.coordinates)
    assert p1.le_radius / p0.le_radius == pytest.approx(p0.x_max_thickness / 0.4, rel=0.02)


# ======================================================================================
# smooth
# ======================================================================================
def _yt6_max(a: float, t: float) -> float:
    """max |d⁶y_t/dx⁶| on [a, ·] for the NACA thickness form: only the √x term contributes,
    d⁶√x/dx⁶ = −(945/64) x^(−11/2), largest at x = a."""
    return (t / 0.2) * 0.29690 * 945.0 / 64.0 * a ** -5.5


@pytest.mark.parametrize(("a", "b"), [(0.3, 0.4), (0.2, 0.6)])
def test_smooth_shape_change_within_hermite_bound(a, b):
    """NACA 0012, 200 intervals, upper and lower surfaces: max |Δy| ≤ (L/2)⁶·max|y⁽⁶⁾|/6!
    (Hermite remainder with triple nodes at both ends) + 1e-6. The 1e-6 covers the end
    conditions taken from the spline rather than the exact curve: the cubic spline's y''
    error at x = a is ≈ h²y⁗/12 ≤ 1.6e-4 (h ≈ 6.3e-3 at x = 0.2), entering through the
    curvature basis function (max L²·0.0173) as ≤ 4.4e-7; the slope term is smaller."""
    c = _norm("0012", 200)
    r = edit_coordinates(c, {"op": "smooth", "x_from": a, "x_to": b})
    bound = (0.5 * (b - a)) ** 6 * _yt6_max(a, 0.12) / math.factorial(6) + 1e-6
    dy = float(np.max(np.abs(r.coordinates - c)))
    assert dy <= bound, (dy, bound)
    d = next(x for x in r.diagnostics if x.code == "smoothed").data
    assert max(d["upper"]["max_abs_dy"], d["lower"]["max_abs_dy"]) == pytest.approx(dy)


def test_smooth_preserves_outside_te_and_le_exactly():
    c = _norm("2412", 100, closed=False)
    r = edit_coordinates(c, {"op": "smooth", "x_from": 0.2, "x_to": 0.6, "surface": "upper"})
    q = r.coordinates
    inside = np.zeros(len(c), bool)
    sp = LoopSpline(c)
    from aeroforge.airfoil.normalise import find_leading_edge

    le = find_leading_edge(c, sp)
    inside[(sp.s <= le.s) & (c[:, 0] > 0.2) & (c[:, 0] < 0.6)] = True
    np.testing.assert_array_equal(q[~inside], c[~inside])
    np.testing.assert_allclose(q[inside, 0], c[inside, 0], rtol=0, atol=1e-15)
    codes = [x.code for x in r.diagnostics]
    assert "te_gap_changed" not in codes and "leading_edge_moved" not in codes


def test_smooth_removes_a_bump():
    """NACA 2412 (100 intervals) with a C¹ bump A·sin²(π(x − 0.35)/0.1), A = 5e-4, on the
    upper surface for 0.35 < x < 0.45. Smoothing x ∈ (0.25, 0.55) on the bumped and on the
    clean section must agree to 1e-5 (= A/50): the quintic depends only on the end
    conditions, which the bump perturbs through the global spline; the perturbation of the
    spline moments (≈ A/h² ≈ 2) decays by ≈ 0.268 per knot over ≥ 6 knots (≈ 8e-4 in y'' at
    the ends), giving ≈ 1.2e-6 in y. The smoothed bumped surface has no more curvature
    reversals than the clean section, the bumped one has more."""
    c = _norm("2412", 100)
    sp = LoopSpline(c)
    from aeroforge.airfoil.normalise import find_leading_edge

    up = sp.s <= find_leading_edge(c, sp).s
    bump = c.copy()
    m = up & (c[:, 0] > 0.35) & (c[:, 0] < 0.45)
    bump[m, 1] += 5e-4 * np.sin(math.pi * (c[m, 0] - 0.35) / 0.1) ** 2
    e = {"op": "smooth", "x_from": 0.25, "x_to": 0.55, "surface": "upper"}
    sb = edit_coordinates(bump, e).coordinates
    sc = edit_coordinates(c, e).coordinates
    assert float(np.max(np.abs(sb - sc))) <= 1e-5
    rev = geometry_properties
    assert rev(bump).curvature_reversals_upper > rev(c).curvature_reversals_upper
    assert rev(sb).curvature_reversals_upper <= rev(c).curvature_reversals_upper


# ======================================================================================
# diagnostics on every edit; definitions and provenance
# ======================================================================================
@pytest.mark.parametrize("edit", [
    {"op": "set_te_gap", "gap": 0.01, "blend": 0.8},
    {"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.015, "delta": 0.1},
    {"op": "scale_thickness", "factor": 1.1},
    {"op": "translate", "dx": 0.1, "dy": 0.0},
    {"op": "move_highpoints", "x_thickness": 0.35},
    {"op": "smooth", "x_from": 0.2, "x_to": 0.6},
])
def test_te_gap_and_le_changes_are_never_silent(edit):
    c = _norm("2412", 60)
    r = edit_coordinates(c, edit)
    q = r.coordinates
    sp0, sp1 = LoopSpline(c), LoopSpline(q)
    from aeroforge.airfoil.normalise import find_leading_edge

    dg = abs(float(np.hypot(*(q[0] - q[-1]))) - float(np.hypot(*(c[0] - c[-1]))))
    dle = float(np.hypot(*np.subtract(find_leading_edge(q, sp1).point,
                                       find_leading_edge(c, sp0).point)))
    codes = [x.code for x in r.diagnostics]
    assert (dg > 1e-12) == ("te_gap_changed" in codes)
    assert (dle > 1e-12) == ("leading_edge_moved" in codes)
    assert r.diagnostics  # every edit reports something


def _database_definition():
    r = import_airfoil(FIXTURES / "lednicer_naca2412.dat")
    return r.to_definition(provenance_kind="database", dataset={
        "id": "test", "url": "https://example.invalid/naca2412.dat",
        "retrieved": "2026-12-10T00:00:00Z", "sha256": r.sha256, "licence_record": "test"})


def test_edit_definition_keeps_provenance_chain():
    jsonschema = pytest.importorskip("jsonschema")
    from pathlib import Path

    schema = json.loads((Path(__file__).parent / "fixtures" / "contracts" /
                         "airfoil_definition-1.snapshot.schema.json").read_text())
    d0 = _database_definition()
    edits = [{"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.015, "delta": 0.1},
             {"op": "smooth", "x_from": 0.2, "x_to": 0.5, "surface": "upper"}]
    res = edit_definition(d0, edits, [{"kind": "thickness_max", "min": 0.1}])
    d1 = res.definition
    jsonschema.validate(d1, schema)
    assert d1["generator"] == d0["generator"] and d1["provenance"] == d0["provenance"]
    assert d1["edits"] == edits and d0["edits"] == []
    assert {"flap_deflected", "smoothed"} <= {x.code for x in res.diagnostics}
    coords, _ = evaluate_definition(d1)
    np.testing.assert_allclose(coords, res.coordinates, rtol=0, atol=1e-12)
    # re-import: edits applied, provenance (kind, dataset) and constraints carried over,
    # applied edits recorded
    r = import_airfoil(json.dumps(d1))
    assert "definition_edits_applied" in r.codes()
    d2 = r.to_definition()
    jsonschema.validate(d2, schema)
    assert d2["provenance"]["kind"] == "database"
    assert d2["provenance"]["dataset"] == d0["provenance"]["dataset"]
    assert d2["constraints"] == d1["constraints"]
    src = d2["generator"]["params"]["normalisation"]["source_definition"]
    assert src["edits_applied"] == edits and src["generator_family"] == "coordinates"


def test_edit_definition_rejects_constraint_violation_without_change():
    d0 = _database_definition()
    with pytest.raises(EditRejectedError) as ei:
        edit_definition(d0, [{"op": "set_thickness", "t": 0.09}],
                        [{"kind": "thickness_max", "min": 0.1}])
    assert ei.value.code == "constraint_violated"
    assert d0["edits"] == [] and d0["constraints"] == []
