"""Re-check of the fixes for D2–D5 (independent verifier).

Expectations (fixed before running; validation/reports/geometry-verification.md §9.1):

* E7, Richardson validity. rho = estimate/|true error|, with true = Q(h) − Q_exact.
  - Q_exact is analytic: superellipse area 4ab Γ(1+1/n)²/Γ(1+2/n), which follows from
    integrating |y/a|^n + |z/b|^n ≤ 1 with the Beta function, times the length; ellipse
    perimeter 4a E(e²).
  - On smooth shapes at K ≥ 16, rho ∈ [0.95, 1.05] reproduces the implementer's claim.
  - At default settings on any valid model, rho ≥ 0.5. Below that is a defect (D-015 §3a).
* E8: the round-off floor bounds |float − exact| for the same float vertices, evaluated
  exactly with ``fractions.Fraction``; areas use a 60-digit Decimal sqrt.
* E9: ``numerical_error = "off"`` gives None (null), never 0, and an "unquantified" method.
* E11 (D2): empty geometry, an all-zero body and rotor disks only give
  status = no_lofted_geometry, null bounds and a warning, and both nodes execute.
* E12 (D3): degenerate means no enclosed volume. It is never watertight and carries a warning.
* E13 (D4): the assumption is in ``ComponentSummary.assumptions`` and in the GLB extras,
  equal to ``ROTOR_PITCH_AXIS_ASSUMPTION``.
* E14: both node versions are bumped (the outputs changed).
"""

from __future__ import annotations

import json
import math
from decimal import Decimal, getcontext
from fractions import Fraction

import numpy as np
import pytest
from geometry_cases import cylinder, doc
from scipy.special import ellipe, gamma

from aeroforge.geometry import (
    GeometryMeshNode,
    GeometryPropertiesNode,
    MeshSettings,
    build_mesh,
    component_properties,
)
from aeroforge.geometry.export import glb_bytes
from aeroforge.geometry.loft import ROTOR_PITCH_AXIS_ASSUMPTION
from aeroforge.geometry.properties import (
    _EPS,
    _abs_volume_terms,
    refined_settings,
    richardson_errors,
)
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model import Aircraft, body_volume
from aeroforge.testing import example_aircraft_dict


def _engine(props_settings=None):
    return Engine(
        AnalysisGraph(
            [
                NodeSpec("mesh", GeometryMeshNode),
                NodeSpec("props", GeometryPropertiesNode, settings=props_settings or {}),
            ]
        ),
        MemoryStore(),
    )


def _estimate(ac, s, name):
    m = build_mesh(ac, s)
    p = {q.name: q for q in component_properties(m, ac)}
    e = {
        q.name: q
        for q in richardson_errors(m, list(p.values()), build_mesh(ac, refined_settings(s)))
    }
    return p[name], e[name]


def _prism(n, K, shape="superellipse"):
    st = {"width": 2.0, "height": 1.0, "shape": shape}
    if shape == "superellipse":
        st["exponent"] = n
    ac = doc(
        {
            "bodies": {
                "b": {
                    "role": "other",
                    "stations": [{"center": [0, 0, 0], **st}, {"center": [3, 0, 0], **st}],
                }
            }
        }
    )
    return ac, MeshSettings(body_segments=K)


def _superellipse_area(n, a=1.0, b=0.5):
    return 4 * a * b * gamma(1 + 1 / n) ** 2 / gamma(1 + 2 / n)


# ------------------------------------------------------------------------------- E7
@pytest.mark.parametrize("n", [1.05, 1.2, 1.5, 2.0, 2.5, 4.0, 10.0, 50.0])
@pytest.mark.parametrize("K", [16, 32, 64])
def test_e7_richardson_ratio_superellipse_prisms(n, K):
    ac, s = _prism(n, K)
    p, e = _estimate(ac, s, "b")
    true = abs(p.volume - 3.0 * _superellipse_area(n))
    assert 0.95 <= e.volume / true <= 1.05, e.volume / true


@pytest.mark.parametrize("K", [16, 32, 64])
def test_e7_richardson_ratio_elliptic_cylinder_area_and_volume(K):
    ac, s = _prism(None, K, shape="ellipse")
    p, e = _estimate(ac, s, "b")
    a, b = 1.0, 0.5
    exact_area = 4 * a * ellipe(1 - (b / a) ** 2) * 3.0 + 2 * math.pi * a * b
    assert 0.95 <= e.wetted_area / abs(p.wetted_area - exact_area) <= 1.05
    assert 0.95 <= e.volume / abs(p.volume - math.pi * a * b * 3.0) <= 1.05


def test_e7_rectangle_body_is_exact_and_estimate_is_round_off_only():
    ac, s = _prism(None, 32, shape="rectangle")
    p, e = _estimate(ac, s, "b")
    assert abs(p.volume - 6.0) < 1e-13 and 0.0 < e.volume < 1e-11


def _winglet(kink_deg=80.0, twist_kink_deg=0.0):
    k = math.radians(kink_deg)
    secs = [
        {"leading_edge": [0, 0, 0], "chord": 1.5, "airfoil": "n2412", "twist": math.radians(2)},
        {
            "leading_edge": [0.6, 5, 0],
            "chord": 0.6,
            "airfoil": "n2412",
            "twist": math.radians(twist_kink_deg),
        },
        {
            "leading_edge": [0.9, 5 + 0.8 * math.cos(k), 0.8 * math.sin(k)],
            "chord": 0.3,
            "airfoil": "n2412",
            "twist": math.radians(twist_kink_deg - 2),
        },
    ]
    return doc(
        {"wings": {"w": {"role": "main_wing", "symmetric": True, "sections": secs}}},
        {"n2412": {"naca": "2412"}},
    )


@pytest.mark.xfail(
    strict=True,
    reason="defect RC2 (D-015 §3a): on a wing with an 80° winglet kink, the default two-level "
    "Richardson wetted-area estimate (1.29e-2 m²) is 5.4× smaller than |A(default) − "
    "A(80 intervals, 200 spanwise)| = 7.0e-2 m², a lower bound since A keeps growing with "
    "spanwise refinement (RC3) — 8–14× against 800 spanwise at 160 intervals; "
    "because the loft does not converge at kinks (RC3); properties.py assumes p = 2 without "
    "checking the observed order",
)
def test_rc2_richardson_does_not_underestimate_on_kinked_wing_at_default_settings():
    ac = _winglet()
    p, e = _estimate(ac, MeshSettings(), "w")
    ref = component_properties(
        build_mesh(ac, MeshSettings(airfoil_intervals=80, spanwise_subdivisions=200))
    )[0]
    # |A(h) − A(ref)| is a LOWER bound on the true error here (A keeps growing, RC3)
    assert e.wetted_area >= 0.5 * abs(p.wetted_area - ref.wetted_area)


@pytest.mark.xfail(
    strict=True,
    reason="defect RC3 (pre-existing loft defect, exposed by D5): at a kink the section ring "
    "uses the bisector frame while the adjacent loft stations use the panel frames "
    "(loft.py:332-342 sec_dir, :364 d = dirs[i], :370), so the surface has an O(1) pleat whose shape depends on the "
    "spanwise step; wetted area does not converge under spanwise refinement (80° winglet: "
    "successive differences 0.0165, 0.0172 m² for 50→100→200 subdivisions)",
)
def test_rc3_wetted_area_converges_under_spanwise_refinement_at_a_kink():
    ac = _winglet()
    a = [
        component_properties(build_mesh(ac, MeshSettings(spanwise_subdivisions=s)))[0].wetted_area
        for s in (50, 100, 200)
    ]
    # Tolerance: order ≥ 1 (difference at least halves). Second order would give 1/4.
    assert abs(a[2] - a[1]) <= 0.5 * abs(a[1] - a[0])


# ------------------------------------------------------------------------------- E8
def _exact_area_volume(m, mask):
    getcontext().prec = 60
    tri, v = m.triangles[mask], m.vertices
    vol, area = Fraction(0), Decimal(0)
    for a, b, c in tri:
        p0, p1, p2 = ([Fraction(float(x)) for x in v[i]] for i in (a, b, c))
        e1 = [p1[k] - p0[k] for k in range(3)]
        e2 = [p2[k] - p0[k] for k in range(3)]
        cr = [
            e1[1] * e2[2] - e1[2] * e2[1],
            e1[2] * e2[0] - e1[0] * e2[2],
            e1[0] * e2[1] - e1[1] * e2[0],
        ]
        n2 = sum(x * x for x in cr)
        area += (Decimal(n2.numerator) / Decimal(n2.denominator)).sqrt() / 2
        c12 = [
            p1[1] * p2[2] - p1[2] * p2[1],
            p1[2] * p2[0] - p1[0] * p2[2],
            p1[0] * p2[1] - p1[1] * p2[0],
        ]
        vol += sum(p0[k] * c12[k] for k in range(3))
    return float(area), float(vol / 6)


@pytest.mark.parametrize(
    "ac",
    [
        cylinder(0.5, 2.0),
        doc({"bodies": {"c": {"role": "other", "stations": [
            {"center": [100, 30, 10], "width": 1, "height": 1},
            {"center": [102, 30, 10], "width": 1, "height": 1}]}}}),
        doc({"bodies": {"c": {"role": "other", "stations": [
            {"center": [60, 20, -3], "width": 0.1, "height": 0.1},
            {"center": [60.3, 20, -3], "width": 0.1, "height": 0.08}]}}}),
    ],
    ids=["origin", "x=100m", "small-far"],
)  # fmt: skip
def test_e8_round_off_floor_bounds_actual_float_error(ac):
    m = build_mesh(ac, MeshSettings(body_segments=64, body_subdivisions=8))
    name = m.top_level()[0].name
    mask = m.group(name)
    p = component_properties(m)[0]
    area, vol = _exact_area_volume(m, mask)
    n = int(mask.sum())
    assert abs(p.wetted_area - area) <= n * _EPS * p.wetted_area
    assert abs(p.volume - vol) <= n * _EPS * _abs_volume_terms(m, mask)


# ------------------------------------------------------------------------------- E9
def test_e9_off_reports_unquantified_null_not_zero():
    ac = Aircraft.model_validate(example_aircraft_dict())
    eng = _engine({"numerical_error": "off"})
    eng.run(ac)
    out = eng.result(ac, "props").outputs
    raw = json.loads(json.dumps(out))
    assert raw["total_wetted_area_numerical_error"] is None
    assert raw["numerical_error_method"].startswith("unquantified")
    for c in raw["components"]:
        for k in (
            "wetted_area_numerical_error",
            "volume_numerical_error",
            "wetted_area_richardson",
            "volume_richardson",
        ):
            assert c[k] is None, (c["name"], k)
        assert c["numerical_error_method"].startswith("unquantified")


def test_e9_default_reports_positive_errors_never_zero():
    ac = Aircraft.model_validate(example_aircraft_dict())
    eng = _engine()
    eng.run(ac)
    out = eng.result(ac, "props").outputs
    assert (
        out["numerical_error_method"] == "richardson"
        and out["total_wetted_area_numerical_error"] > 0
    )
    for c in out["components"]:
        if c["representation"] == "loft":
            assert c["wetted_area_numerical_error"] > 0
            if c["volume"] is not None:
                assert c["volume_numerical_error"] > 0


# ------------------------------------------------------------------------------- E11 D2
_EMPTY_CASES = {
    "empty": {},
    "all-zero body": {"bodies": {"b": {"role": "other", "stations": [
        {"center": [0, 0, 0], "width": 0, "height": 0}, {"center": [1, 0, 0], "width": 0, "height": 0}]}}},
    "rotor disk only": {"rotors": {"r": {"role": "lift_rotor", "hub": [0, 0, 1], "spin_axis": [0, 0, 1],
        "rotation": "right_hand", "radius": 1.0, "blade_count": 2, "solidity": 0.05}}},
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(_EMPTY_CASES))
def test_e11_no_lofted_geometry_status_and_unquantified_properties(name):
    ac = doc(_EMPTY_CASES[name])
    eng = _engine()
    rep = eng.run(ac)
    assert rep.outcomes["mesh"] == "executed" and rep.outcomes["props"] == "executed"
    rec = eng.result(ac, "mesh")
    assert rec.outputs["status"] == "no_lofted_geometry"
    assert any("no lofted geometry" in w for w in rec.warnings)
    if name != "rotor disk only":
        assert rec.outputs["bounds_min"] is None and rec.outputs["bounds_max"] is None
    props = eng.result(ac, "props").outputs
    assert props["total_wetted_area_numerical_error"] is None
    assert props["numerical_error_method"].startswith("unquantified")


# ------------------------------------------------------------------------------- E12 D3
def test_e12_flat_plate_body_is_degenerate_not_watertight():
    ac = doc({"bodies": {"b": {"role": "other", "stations": [
        {"center": [0, 0, 0], "width": 0, "height": 1.0}, {"center": [2, 0, 0], "width": 0, "height": 0.5}]}}})  # fmt: skip
    m = build_mesh(ac)
    p = component_properties(m, ac)[0]
    assert m.components[0].tags.get("degenerate") and not p.topology.watertight
    assert p.volume == 0.0 and body_volume(ac.geometry.bodies["b"]) == 0.0
    assert any("degenerate" in w for w in m.warnings)


def test_e12_apex_body_still_lofted_and_watertight():
    ac = doc({"bodies": {"b": {"role": "other", "stations": [
        {"center": [0, 0, 0], "width": 0, "height": 0}, {"center": [1, 0, 0], "width": 1, "height": 1},
        {"center": [2, 0, 0], "width": 0, "height": 0}]}}})  # fmt: skip
    p = component_properties(build_mesh(ac), ac)[0]
    assert p.topology.watertight and p.volume > 0


@pytest.mark.xfail(
    strict=True,
    reason="defect RC4 (regression from the D3 fix): a body whose stations each have zero "
    "area but whose segments enclose volume (vertical knife edge → horizontal knife edge; "
    "analytic body_volume = π/12 = 0.2618 m³) is flagged degenerate and reported with volume "
    "exactly 0.0; before the fix it lofted watertight, V = 0.26012 (polygon factor 0.99359). "
    "loft.py:553 tests each station instead of each segment; one-line fix: degenerate iff "
    "every consecutive pair has both widths 0 or both heights 0",
)
def test_rc4_knife_edge_body_enclosing_volume_is_not_degenerate():
    ac = doc({"bodies": {"b": {"role": "other", "stations": [
        {"center": [0, 0, 0], "width": 0, "height": 1.0}, {"center": [2, 0, 0], "width": 1.0, "height": 0}]}}})  # fmt: skip
    ana = body_volume(ac.geometry.bodies["b"])
    assert ana == pytest.approx(math.pi / 12, rel=1e-12)  # ∫ π/4 · (x/2)(1 − x/2) dx on [0, 2]
    m = build_mesh(ac)
    p = component_properties(m, ac)[0]
    assert not m.components[0].tags.get("degenerate")
    # 1 %: the K = 32 polygon factor (K/2π) sin(2π/K) = 0.99359 lies inside it
    assert p.volume is not None and abs(p.volume - ana) <= 0.01 * ana


# ------------------------------------------------------------------------------- E13 D4
def _bladed():
    d = example_aircraft_dict()
    r = d["geometry"]["rotors"]["prop"]
    r.pop("solidity")
    r["airfoil"] = "naca0012"
    r["stations"] = [
        {"r": 0.2, "chord": "0.1 m", "twist": "30 deg"},
        {"r": 1.0, "chord": "0.05 m", "twist": "12 deg"},
    ]
    return Aircraft.model_validate(d)


def test_e13_assumption_in_node_result_and_glb_extras_equal_the_record():
    ac = _bladed()
    eng = _engine()
    eng.run(ac)
    comps = {c["name"]: c for c in eng.result(ac, "mesh").outputs["components"]}
    assert comps["prop"]["assumptions"] == [ROTOR_PITCH_AXIS_ASSUMPTION]
    assert all(c["assumptions"] == [] for n, c in comps.items() if n != "prop")
    raw = glb_bytes(build_mesh(ac))
    (js_len,) = np.frombuffer(raw[12:16], "<u4")
    gltf = json.loads(raw[20 : 20 + int(js_len)])
    node = next(n for n in gltf["nodes"] if n.get("name") == "prop")
    assert node["extras"]["assumptions"] == [ROTOR_PITCH_AXIS_ASSUMPTION]


# ------------------------------------------------------------------------------- E14
def test_e14_node_versions_bumped():
    assert GeometryMeshNode.version == "2" and GeometryPropertiesNode.version == "2"
