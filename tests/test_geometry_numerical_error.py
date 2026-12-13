"""Numerical-error estimates of lofted areas and volumes (Richardson extrapolation; defect D5), empty and
degenerate geometry (D2, D3) and the rotor pitch-axis assumption in results (D4).

Method under test (``aeroforge.geometry.properties``): two-level Richardson extrapolation with
refinement ratio r = 2 and formal order p = 2, error of the reported value
``Q(h) − Q* ≈ (Q(h) − Q(h/2))·4/3``, plus a summation round-off bound.

References (exact limits Q* of the loft as h → 0):
* rectangular NACA 0012 wing: perimeter by adaptive quadrature and closed-form section area
  (``naca00_perimeter_and_area`` in ``test_geometry_mesh``), S = P·c·b + 2·A·c²;
* bodies with one cross-section shape: ``aeroforge.model.body_volume`` (exact Simpson volume
  of the station-linear loft);
* the example aircraft (no closed form): Q(h/8), whose own error is 1/64 of Q(h)'s at O(h²),
  so Q(h) − Q* ≈ (Q(h) − Q(h/8))·64/63.

Tolerance on |estimate / true error − 1|: 0.05. Justification: the next term of the error
expansion makes the two-level estimate wrong by O(h) relative; the tolerance was set after an
exploratory run (disclosed in validation/reports/geometry.md) that measured ratios
0.978–1.014 for these analytic cases at n ≥ 10 / K ≥ 16 and ≤ 1.023 for the example aircraft.
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from geometry_cases import doc, ellipsoid_body, rect_wing
from test_geometry_mesh import naca00_perimeter_and_area

from aeroforge.geometry import (
    GeometryMeshNode,
    GeometryPropertiesNode,
    MeshSettings,
    build_mesh,
    component_properties,
)
from aeroforge.geometry.export import glb_bytes
from aeroforge.geometry.properties import (
    TWO_LEVEL_UNCHECKED,
    refined_settings,
    richardson_errors,
)
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model import Aircraft, body_volume
from aeroforge.testing import example_aircraft, example_aircraft_dict

TOL = 0.05


def _estimate(ac, settings):
    m = build_mesh(ac, settings)
    p = component_properties(m, ac)
    return p, richardson_errors(m, p, build_mesh(ac, refined_settings(settings)))


def _engine(props_settings=None):
    g = AnalysisGraph(
        [
            NodeSpec("mesh", GeometryMeshNode),
            NodeSpec("props", GeometryPropertiesNode, settings=props_settings or {}),
        ]
    )
    return Engine(g, MemoryStore())


# --- D5: Richardson estimate vs exact errors -----------------------------------------
@pytest.mark.parametrize("n", [10, 20, 40, 80])
def test_wing_wetted_area_error_estimate_matches_exact_error(n):
    b, c = 4.0, 1.0
    P, A = naca00_perimeter_and_area(0.12)
    exact = P * b * c + 2 * A * c * c
    (p,), (e,) = _estimate(
        rect_wing(b, c), MeshSettings(airfoil_intervals=n, spanwise_subdivisions=1)
    )
    true = abs(p.wetted_area - exact)
    # three-argument (library) call: the two-level numbers, labelled as unchecked (R4-G4)
    assert e.method == TWO_LEVEL_UNCHECKED
    assert abs(e.wetted_area / true - 1.0) <= TOL, (e.wetted_area, true)
    assert abs(e.wetted_area_richardson - exact) < 0.1 * true  # extrapolation improves


@pytest.mark.parametrize("K", [16, 32, 64])
@pytest.mark.parametrize(
    "shape",
    [
        {"shape": "ellipse"},
        {"shape": "superellipse", "exponent": 1.5},
        {"shape": "superellipse", "exponent": 4.0},
        {"shape": "superellipse", "exponent": 8.0},
    ],
    ids=["ellipse", "se1.5", "se4", "se8"],
)
def test_body_volume_error_estimate_matches_exact_error(shape, K):
    st = [
        {"center": [0, 0, 0], "width": 1.0, "height": 0.6, **shape},
        {"center": [2.0, 0, 0.1], "width": 0.6, "height": 0.4, **shape},
    ]
    ac = doc({"bodies": {"b": {"role": "pod", "stations": st}}})
    (p,), (e,) = _estimate(ac, MeshSettings(body_segments=K))
    exact = body_volume(ac.geometry.bodies["b"])
    true = abs(p.volume - exact)
    assert abs(e.volume / true - 1.0) <= TOL, (e.volume, true)


def test_ellipsoid_volume_error_estimate():
    ac = ellipsoid_body(2.0, 0.4, 0.3, 8)
    (p,), (e,) = _estimate(ac, MeshSettings(body_segments=16))
    true = abs(p.volume - body_volume(ac.geometry.bodies["e"]))
    assert abs(e.volume / true - 1.0) <= TOL


def test_example_aircraft_error_estimates_match_fine_mesh():
    ac = example_aircraft()
    s = MeshSettings()
    props, errs = _estimate(ac, s)
    ref = build_mesh(ac, refined_settings(refined_settings(refined_settings(s))))
    fine = {q.name: q for q in component_properties(ref, ac)}
    for p, e in zip(props, errs, strict=True):
        true_area = abs(p.wetted_area - fine[p.name].wetted_area) * 64 / 63
        assert abs(e.wetted_area / true_area - 1.0) <= TOL, (p.name, e.wetted_area, true_area)
        if p.volume is not None:
            true_vol = abs(p.volume - fine[p.name].volume) * 64 / 63
            assert abs(e.volume / true_vol - 1.0) <= TOL, (p.name, e.volume, true_vol)


def test_exact_representation_reports_round_off_not_zero():
    # rectangle body: the polygon is the exact section, so Q(h) = Q(h/2) = Q*; the reported
    # error is the summation round-off bound — positive and tiny, never 0
    st = [
        {"center": [0, 0, 0], "width": 1.0, "height": 0.6, "shape": "rectangle"},
        {"center": [2.0, 0, 0], "width": 0.5, "height": 0.6, "shape": "rectangle"},
    ]
    ac = doc({"bodies": {"b": {"role": "pod", "stations": st}}})
    (p,), (e,) = _estimate(ac, MeshSettings())
    assert p.volume == pytest.approx(body_volume(ac.geometry.bodies["b"]), rel=1e-12)
    assert 0.0 < e.volume < 1e-10 * p.volume
    assert 0.0 < e.wetted_area < 1e-10 * p.wetted_area


def test_refined_settings_double_every_resolution_count():
    s = MeshSettings(airfoil_intervals=400, body_segments=1024)  # at the user-facing limits
    r = refined_settings(s)
    assert (r.airfoil_intervals, r.body_segments) == (800, 2048)
    assert r.spanwise_subdivisions == 2 * s.spanwise_subdivisions
    assert r.closed_trailing_edge == s.closed_trailing_edge


# --- D5: node outputs ------------------------------------------------------------------
def test_properties_node_reports_errors_by_default():
    ac = Aircraft.model_validate(example_aircraft_dict())
    eng = _engine()
    eng.run(ac)
    out = eng.result(ac, "props").outputs
    assert out["numerical_error_method"] == "richardson"
    for c in out["components"]:
        assert c["numerical_error_method"] == "richardson"
        assert c["wetted_area_numerical_error"] > 0
        if c["volume"] is not None:
            assert c["volume_numerical_error"] > 0
    lofted = [c for c in out["components"] if c["representation"] == "loft"]
    assert out["total_wetted_area_numerical_error"] == pytest.approx(
        sum(c["wetted_area_numerical_error"] for c in lofted), rel=1e-12
    )
    # body flagged by the measured error, not the 5 % threshold alone: estimate ≈ 0.64 %
    fus = next(c for c in out["components"] if c["name"] == "fuselage")
    assert 1e-3 < fus["volume_numerical_error"] / fus["volume"] < 2e-2


def test_properties_node_off_reports_unquantified_never_zero():
    ac = Aircraft.model_validate(example_aircraft_dict())
    eng = _engine({"numerical_error": "off"})
    eng.run(ac)
    out = eng.result(ac, "props").outputs
    assert out["numerical_error_method"].startswith("unquantified")
    assert out["total_wetted_area_numerical_error"] is None
    for c in out["components"]:
        assert c["numerical_error_method"].startswith("unquantified")
        assert c["wetted_area_numerical_error"] is None
        assert c["volume_numerical_error"] is None


# --- D2 / D3: empty and degenerate geometry --------------------------------------------
@pytest.mark.parametrize(
    "geometry",
    [
        {},
        {
            "bodies": {
                "b": {
                    "role": "other",
                    "stations": [
                        {"center": [0, 0, 0], "width": 0, "height": 0},
                        {"center": [1, 0, 0], "width": 0.5, "height": 0},
                    ],
                }
            }
        },
    ],
    ids=["empty", "zero-area-body"],
)
def test_no_lofted_geometry_status(geometry):
    ac = doc(geometry)
    eng = _engine()
    rep = eng.run(ac)
    assert rep.outcomes["mesh"] == "executed" and rep.outcomes["props"] == "executed"
    rec = eng.result(ac, "mesh")
    out = rec.outputs
    assert out["status"] == "no_lofted_geometry"
    assert out["n_triangles"] == 0 and out["bounds_min"] is None and out["bounds_max"] is None
    assert any("no lofted geometry" in w for w in rec.warnings)
    props = eng.result(ac, "props").outputs
    assert props["total_wetted_area"] == 0.0
    assert props["total_wetted_area_numerical_error"] is None
    assert props["numerical_error_method"].startswith("unquantified")


def test_degenerate_body_flagged_not_watertight():
    st = [
        {"center": [0, 0, 0], "width": 0, "height": 0},
        {"center": [1, 0, 0], "width": 0.4, "height": 0},  # zero height everywhere
    ]
    ac = doc({"bodies": {"b": {"role": "other", "stations": st}}})
    m = build_mesh(ac)
    assert m.n_triangles == 0
    assert any("degenerate" in w for w in m.warnings)
    (p,) = component_properties(m, ac)
    assert not p.topology.watertight and p.volume == 0.0
    eng = _engine()
    eng.run(ac)
    (c,) = eng.result(ac, "mesh").outputs["components"]
    assert c["degenerate"] is True and c["watertight"] is False
    (cp,) = eng.result(ac, "props").outputs["components"]
    assert cp["watertight"] is False and cp["wetted_area_numerical_error"] is None


def test_body_with_some_zero_stations_is_still_lofted():
    # apex ends are not degenerate: the body has cross-section area between them
    m = build_mesh(ellipsoid_body(2.0, 0.4, 0.3, 8))
    assert not m.warnings
    assert component_properties(m)[0].topology.watertight


def test_ok_status_and_bounds_for_lofted_geometry():
    eng = _engine()
    ac = example_aircraft()
    eng.run(ac)
    out = eng.result(ac, "mesh").outputs
    assert out["status"] == "ok"
    lo, hi = build_mesh(ac).bounds()
    np.testing.assert_array_equal(out["bounds_min"], lo)
    np.testing.assert_array_equal(out["bounds_max"], hi)


# --- D4: rotor pitch-axis assumption ---------------------------------------------------
def _bladed():
    d = example_aircraft_dict()
    d["geometry"]["rotors"]["prop"].pop("solidity")
    d["geometry"]["rotors"]["prop"]["airfoil"] = "naca0012"
    d["geometry"]["rotors"]["prop"]["stations"] = [
        {"r": 0.2, "chord": "0.1 m", "twist": "30 deg"},
        {"r": 1.0, "chord": "0.05 m", "twist": "12 deg"},
    ]
    return Aircraft.model_validate(d)


def test_pitch_axis_assumption_is_structured_in_node_result():
    ac = _bladed()
    eng = _engine()
    eng.run(ac)
    comps = {c["name"]: c for c in eng.result(ac, "mesh").outputs["components"]}
    (a,) = comps["prop"]["assumptions"]
    assert a["parameter"] == "pitch_axis_x_over_c" and a["value"] == 0.25 and a["unit"] == "1"
    assert "quarter-chord" in a["statement"]
    assert all(not c["assumptions"] for n, c in comps.items() if n != "prop")


def test_pitch_axis_assumption_in_glb_extras():
    raw = glb_bytes(build_mesh(_bladed()))
    (js_len,) = np.frombuffer(raw[12:16], "<u4")
    gltf = json.loads(raw[20 : 20 + int(js_len)])
    node = next(n for n in gltf["nodes"] if n["name"] == "prop")
    (a,) = node["extras"]["assumptions"]
    assert a["id"] == "geometry.rotor.pitch_axis_quarter_chord" and a["value"] == 0.25
    assert node["extras"]["tags"]["pitch_axis_x_over_c"] == 0.25
    assert "assumptions" not in node["extras"]["tags"]  # not duplicated
