"""Structures graph nodes: aero.span_load and structures.wing_box.

Pre-registered tolerances (fixed before the first run): load balance through the graph and
JSON round trip, 1e-11 relative (same exact integrals as tests/test_structures_wingbox.py);
the node's convergence estimate must equal |value(n) − value(n/2)| from direct calls, 1e-12
relative (same computation, deterministic).
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
import pytest

from aeroforge.analyses.nodes import NODE_TYPES, SpanLoadNode, SpanLoadOutput, WingBoxNode
from aeroforge.analyses.nodes import structures as structures_node
from aeroforge.analyses.nodes.structures import _req_load_factors
from aeroforge.analyses.structures import handbook_material
from aeroforge.analyses.structures.wingbox import G0
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeContext, NodeSpec
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict

S_REF = 16.0
Q = 1600.0


class StubSpanLoad(AnalysisNode):
    """TEST-ONLY analytic span loading of the example main wing (not a product feature)."""

    type_id = "test.stub_span_load"
    version = "1"
    reads = ("/geometry/wings/main_wing",)
    produces = SpanLoadOutput
    provenance = "ai_hypothesis"

    def run(self, ctx: NodeContext) -> SpanLoadOutput:
        y = np.linspace(0.25, 5.25, 11)
        ell = np.sqrt(1 - (y / 5.5) ** 2)
        b = ell / np.trapezoid(ell, y) * S_REF / 2
        a = 0.01 * (1 - y / 5.5)
        cl = [0.3, 0.7]
        return SpanLoadOutput(
            wing="main_wing", y=y.tolist(), cl_c=[(a + c * b).tolist() for c in cl], CL=cl,
            dynamic_pressure=[Q, Q], reference_area=S_REF, alpha=[0.0, 0.07], solver="stub",
        )


def aircraft(requirements: dict | None = None) -> Aircraft:
    d = example_aircraft_dict()
    d["requirements"].update(
        requirements
        if requirements is not None
        else {
            "REQ-NLIM": {"kind": "limit_load_factor", "title": "n+", "comparator": ">=", "target": 3.8},
            "REQ-NNEG": {"kind": "limit_load_factor", "title": "n-", "comparator": "<=", "target": -1.52},
        }
    )
    d["structures"] = {
        "materials": {"al2024": handbook_material("al2024_t3_sheet_mil5j_b")},
        "wing_boxes": {
            "main": {
                "wing": "main_wing", "front_spar": 0.15, "rear_spar": 0.6, "material": "al2024",
                "skin_thickness": "0.8 mm", "spar_web_thickness": "0.8 mm",
            }
        },
    }
    return Aircraft.model_validate(d)


def run_box(ac: Aircraft, **settings):
    g = AnalysisGraph(
        [NodeSpec("span_load", StubSpanLoad), NodeSpec("wing_box", WingBoxNode, settings=settings)]
    )
    return Engine(g).run(ac).records["wing_box"]


def test_registered():
    ids = {n.type_id for n in NODE_TYPES}
    assert {"aero.span_load", "structures.wing_box"} <= ids
    assert SpanLoadNode.solver == "span_loading" and WingBoxNode.needs == ("span_load",)


def test_requirement_load_factors():
    reqs = {
        "A": {"kind": "limit_load_factor", "comparator": ">=", "target": {"value": 3.8}},
        "B": {"kind": "limit_load_factor", "comparator": ">=", "target": {"value": 4.4}},
        "C": {"kind": "limit_load_factor", "comparator": "<=", "target": {"value": -1.76}},
        "D": {"kind": "ultimate_load_factor", "comparator": ">=", "target": {"value": 6.6}},
    }
    assert _req_load_factors(reqs, "limit_load_factor") == (
        4.4, -1.76, ["limit_load_factor +: requirement B", "limit_load_factor -: requirement C"]
    )
    assert _req_load_factors(reqs, "ultimate_load_factor")[:2] == (6.6, None)
    with pytest.raises(ValueError):
        _req_load_factors({"X": {"kind": "limit_load_factor", "comparator": ">=", "target": {"value": -1}}},
                          "limit_load_factor")


def test_wing_box_node_end_to_end():
    rec = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=20)
    assert rec.status == "ok", rec.error
    o = rec.outputs
    assert [c["name"] for c in o["cases"]] == [
        "limit_positive", "limit_negative", "ultimate_positive", "ultimate_negative"
    ]
    assert "ultimate +: 1.5 × limit (14 CFR 25.303)" in o["load_case_sources"]
    q = 0.5 * 1.225 * 60.0**2
    mtom = aircraft().mass.max_takeoff_mass
    for c in o["cases"]:
        assert c["dynamic_pressure"] == pytest.approx(q, rel=1e-6)  # ISA ρ₀ = 1.225 kg/m³
        assert c["root_shear"] == pytest.approx(c["lift_half_wing"] - c["relief_half_wing"], rel=1e-11)
        assert c["CL"] == pytest.approx(c["load_factor"] * mtom * G0 / (c["dynamic_pressure"] * S_REF), rel=1e-12)
    up = o["cases"][2]
    assert up["load_factor"] == pytest.approx(1.5 * 3.8, rel=1e-15)
    assert up["min_margin_direct"] >= -1e-9
    assert min(c["min_margin_direct"] for c in o["cases"]) <= 1e-9
    m = o["box_mass_half_wing"]
    assert m["value"] > 0 and m["numerical_error"] > 0
    assert m["numerical_error_method"].startswith("|value(n=20) − value(n=10)|")
    # the case C_L values (e.g. limit+ ≈ 1.6) lie outside the stub sweep [0.3, 0.7]: flagged
    assert rec.validity and m["validity"] == "outside_domain"
    assert any("F_y/√3" in w for w in rec.warnings)


def _recording_sizer(monkeypatch) -> list:
    """Record every (bisect flag, result) of the node's size_wing_box calls."""
    calls: list = []
    real = structures_node.size_wing_box

    def rec(*a, **k):
        r = real(*a, **k)
        calls.append((k["bisect_elements"], r))
        return r

    monkeypatch.setattr(structures_node, "size_wing_box", rec)
    return calls


def test_wing_box_node_convergence_estimate_is_halved_mesh_difference(monkeypatch):
    """Issue #86: the estimate is |value(fine) − value(coarse)| where every element of the
    coarse mesh (uniform elements plus the strip and section breakpoints) is bisected to give
    the fine one, i.e. an exact halving of every element length."""
    calls = _recording_sizer(monkeypatch)
    r16 = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=16)
    (fb, fine), (cb, coarse) = calls
    assert (fb, cb) == (True, False)
    yf, yc = fine.y_nodes, coarse.y_nodes
    assert len(yf) == 2 * len(yc) - 1 and np.array_equal(yf[::2], yc)
    hc, hf = np.diff(yc), np.diff(yf)
    assert np.allclose(hf[0::2], 0.5 * hc, rtol=1e-12) and np.allclose(hf[1::2], 0.5 * hc, rtol=1e-12)
    m = r16.outputs["box_mass_half_wing"]
    assert m["value"] == fine.box_mass_half
    assert m["numerical_error"] == pytest.approx(abs(fine.box_mass_half - coarse.box_mass_half), rel=1e-12)
    assert r16.outputs["n_elements"] == len(fine.y_mid)
    # without the check the reported mesh (and value) is the same bisected mesh
    calls.clear()
    r16b = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=16, convergence_check=False)
    assert [b for b, _ in calls] == [True]
    assert r16b.outputs["box_mass_half_wing"]["numerical_error"] is None
    assert r16b.outputs["box_mass_half_wing"]["value"] == m["value"]


class OffGridSpanLoad(StubSpanLoad):
    """TEST-ONLY: the stub loading at 31 strip stations that lie off the uniform beam meshes
    (the review's third case for issue #86)."""

    type_id = "test.offgrid_span_load"

    def run(self, ctx: NodeContext) -> SpanLoadOutput:
        y = 0.25 + 5.0 * (np.arange(31) + 0.37) / 31
        ell = np.sqrt(1 - (y / 5.5) ** 2)
        b = ell / np.trapezoid(ell, y) * S_REF / 2
        a = 0.01 * (1 - y / 5.5)
        cl = [0.3, 0.7]
        return SpanLoadOutput(
            wing="main_wing", y=y.tolist(), cl_c=[(a + c * b).tolist() for c in cl], CL=cl,
            dynamic_pressure=[Q, Q], reference_area=S_REF, alpha=[0.0, 0.07], solver="stub",
        )


def test_wing_box_error_estimate_on_off_grid_strips(monkeypatch):
    """Issue #86 regression: with 31 strip stations off the uniform meshes, halving only the
    uniform count was not a halving and the true error was 2.0–2.3 × the estimate.

    Truth: first-order Richardson extrapolation 2 v(fine) − v(coarse) of the node's own nested
    pair at n_elements = 320. Pre-registered (before the run): true ÷ estimate in [0.5, 1.1]
    at n_elements = 20 for the box mass and the limit+ tip deflection. The estimate is the
    first-order Richardson estimate of a true halving: asymptotically exact for order 1, and
    1/(2^p − 1) ≥ 0.5 of the true error for an order p ≤ 1.58 (observed 1.06–1.31, validation
    report §4); 1.1 admits a locally observed order down to 0.93.
    """
    calls = _recording_sizer(monkeypatch)

    def run(**kw):
        g = AnalysisGraph([NodeSpec("span_load", OffGridSpanLoad),
                           NodeSpec("wing_box", WingBoxNode,
                                    settings={"equivalent_airspeed": 60.0, **kw})])
        rec = Engine(g).run(aircraft()).records["wing_box"]
        assert rec.status == "ok", rec.error
        return rec.outputs

    o = run(n_elements=20)
    calls.clear()
    run(n_elements=320)
    (_, fine), (_, coarse) = calls
    truth_m = 2 * fine.box_mass_half - coarse.box_mass_half
    truth_d = 2 * fine.cases[0].beam.deflection[-1] - coarse.cases[0].beam.deflection[-1]
    for est, truth in ((o["box_mass_half_wing"], truth_m), (o["cases"][0]["tip_deflection"], truth_d)):
        ratio = abs(est["value"] - truth) / est["numerical_error"]
        print(f"[measure] issue86 off-grid true/estimate {ratio:.4f}")
        assert 0.5 <= ratio <= 1.1, ratio


def test_wing_box_rejects_left_half_mass_items():
    """Issue #86: a mass item at y < 0 is not mirrored onto the right-half box (which used to
    let a box listed with both engines carry both)."""
    d = aircraft().model_dump(mode="json")
    d["mass"]["items"] = {
        "eng_r": {"category": "propulsion", "mass": 40.0, "cg": [2.0, 2.0, 0.0],
                  "basis": "given"},
        "eng_l": {"category": "propulsion", "mass": 40.0, "cg": [2.0, -2.0, 0.0],
                  "basis": "given"},
    }
    ac = Aircraft.model_validate(d)
    ok = run_box(ac, equivalent_airspeed=60.0, n_elements=8, convergence_check=False,
                 mass_items=["eng_r"])
    assert ok.status == "ok", ok.error
    bad = run_box(ac, equivalent_airspeed=60.0, n_elements=8, convergence_check=False,
                  mass_items=["eng_r", "eng_l"])
    assert bad.status != "ok" and "eng_l" in bad.error.message and "y >= 0" in bad.error.message


def test_wing_box_halves_centreline_mass_items():
    """An item at y = 0 lies on the plane of symmetry: the half-wing box carries half of it.

    Carried whole, its implied mirror image would count it twice (double inertia relief,
    unconservative). Reference: the same box with a 15 kg ``point_masses`` entry at y = 0
    (half-model input, taken as given); results must agree exactly.
    """
    d = aircraft().model_dump(mode="json")
    assert d["geometry"]["wings"]["main_wing"]["sections"][0]["leading_edge"][1] == 0  # root y = 0
    d["mass"]["items"] = {
        "tank_c": {"category": "fuel", "mass": 30.0, "cg": [1.5, 0.0, 0.0], "basis": "given"},
    }
    ac = Aircraft.model_validate(d)
    kw = {"equivalent_airspeed": 60.0, "n_elements": 8, "convergence_check": False}
    item = run_box(ac, mass_items=["tank_c"], **kw)
    assert item.status == "ok", item.error
    half = run_box(ac, point_masses=[{"y": 0.0, "mass": 15.0, "x": 1.5, "name": "tank_c"}], **kw)
    whole = run_box(ac, point_masses=[{"y": 0.0, "mass": 30.0, "x": 1.5, "name": "tank_c"}], **kw)
    reliefs = [[c["relief_half_wing"] for c in r.outputs["cases"]] for r in (item, half, whole)]
    assert reliefs[0] == reliefs[1]
    assert reliefs[0] != reliefs[2]
    assert any("tank_c" in w and "centreline" in w for w in item.warnings)


def test_wing_box_node_requirements_and_settings_errors():
    rec = run_box(aircraft({}), equivalent_airspeed=60.0)
    assert rec.status != "ok" and "limit_load_factor" in rec.error.message
    rec = run_box(aircraft(), equivalent_airspeed=60.0, wing_box="nope")
    assert rec.status != "ok" and "unknown wing box" in rec.error.message
    # without an airspeed the span-load q is used, with a warning
    rec = run_box(aircraft(), n_elements=8, convergence_check=False)
    assert rec.status == "ok"
    assert rec.outputs["cases"][0]["dynamic_pressure"] == Q
    assert any("span-load conditions" in w for w in rec.warnings)
    # explicit ultimate requirement overrides the factor of safety
    reqs = {
        "N": {"kind": "limit_load_factor", "title": "n", "comparator": ">=", "target": 3.8},
        "U": {"kind": "ultimate_load_factor", "title": "u", "comparator": ">=", "target": 6.0},
    }
    rec = run_box(aircraft(reqs), equivalent_airspeed=60.0, n_elements=8, convergence_check=False)
    assert rec.status == "ok"
    names = [c["name"] for c in rec.outputs["cases"]]
    assert names == ["limit_positive", "ultimate_positive"]
    assert rec.outputs["cases"][1]["load_factor"] == 6.0
    assert any("no negative limit_load_factor" in w for w in rec.warnings)


def test_span_load_node_with_asb_vlm():
    pytest.importorskip("aerosandbox")
    from aeroforge.service.plugins import AdapterRegistryCatalog
    from aeroforge.solvers import default_registry

    g = AnalysisGraph(
        [
            NodeSpec(
                "span_load", SpanLoadNode, solver="asb.vlm",
                settings={"wing": "main_wing", "velocity": 50.0, "altitude": 1000.0,
                          "alphas": [0.0, math.radians(4.0)],
                          "options": {"spanwise_resolution": 4, "chordwise_resolution": 4}},
            ),
            NodeSpec("wing_box", WingBoxNode, settings={"equivalent_airspeed": 60.0, "n_elements": 16}),
        ]
    )
    rep = Engine(g, solvers=AdapterRegistryCatalog(default_registry()).resolver()).run(aircraft())
    sl = rep.records["span_load"]
    assert sl.status == "ok", sl.error
    o = sl.outputs
    y = np.asarray(o["y"])
    assert np.all(y > 0) and np.all(np.diff(y) > 0) and y[-1] < 5.5
    assert o["CL"][1] > o["CL"][0] > 0  # cambered wing: positive lift at α = 0
    assert np.all(np.asarray(o["cl_c"][1]) > np.asarray(o["cl_c"][0]))
    assert o["solver"].startswith("asb.vlm")
    wb = rep.records["wing_box"]
    assert wb.status == "ok", wb.error
    for c in wb.outputs["cases"]:
        assert c["root_shear"] == pytest.approx(c["lift_half_wing"] - c["relief_half_wing"], rel=1e-11)
    assert wb.outputs["cases"][0]["tip_twist"]["value"] > 0  # lift ahead of the shear centre


def test_span_load_node_refuses_other_adapters():
    class Fake:
        class manifest:
            id = "avl"

    class Ctx:
        settings: ClassVar[dict] = {"wing": "main_wing", "velocity": 50.0}
        solver = type("S", (), {"adapter": Fake()})()

    with pytest.raises(ValueError, match=r"asb\.vlm only"):
        SpanLoadNode().run(Ctx())  # type: ignore[arg-type]


def test_wing_box_root_cut_lift_balances_root_shear():
    """SV-5, end to end: root_y = 1.0 m cuts the stub strips at 0.25 and 0.75 m. Each case
    reports lift_half_wing = ∫ L' over [root_y, tip] (computed here from the stub loading)
    and root_shear = lift_half_wing − relief_half_wing (1e-11)."""
    rec = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=8, convergence_check=False,
                  root_y=1.0)
    assert rec.status == "ok", rec.error
    tip = float(aircraft().geometry.wings["main_wing"].sections[-1].leading_edge[1])
    y = np.linspace(0.25, 5.25, 11)
    ell = np.sqrt(1 - (y / 5.5) ** 2)
    b = ell / np.trapezoid(ell, y) * S_REF / 2
    a = 0.01 * (1 - y / 5.5)
    cl = np.array([0.3, 0.7])
    cc = np.array([a + c * b for c in cl])
    slope = (cc[1] - cc[0]) / (cl[1] - cl[0])
    basic = cc[0] - cl[0] * slope
    for c in rec.outputs["cases"]:
        lp = c["dynamic_pressure"] * (basic + c["CL"] * slope)
        yy = np.concatenate([y[y < tip], [tip]])
        ll = np.concatenate([lp[y < tip], [0.0]])
        keep = yy > 1.0
        yc = np.concatenate([[1.0], yy[keep]])
        lc = np.concatenate([[np.interp(1.0, yy, ll)], ll[keep]])
        lift = float(np.sum(0.5 * (lc[1:] + lc[:-1]) * np.diff(yc)))
        assert c["lift_half_wing"] == pytest.approx(lift, rel=1e-11)
        assert c["root_shear"] == pytest.approx(c["lift_half_wing"] - c["relief_half_wing"], rel=1e-11)


def test_span_load_node_with_asb_vlm_root_cut_balance():
    """SV-5 with real asb.vlm strips: root_y = 1.0 m lies outboard of the first strips; the
    reported lift minus relief equals the root shear in every case (1e-11)."""
    pytest.importorskip("aerosandbox")
    from aeroforge.service.plugins import AdapterRegistryCatalog
    from aeroforge.solvers import default_registry

    g = AnalysisGraph(
        [
            NodeSpec(
                "span_load", SpanLoadNode, solver="asb.vlm",
                settings={"wing": "main_wing", "velocity": 50.0, "altitude": 1000.0,
                          "alphas": [0.0, math.radians(4.0)],
                          "options": {"spanwise_resolution": 4, "chordwise_resolution": 4}},
            ),
            NodeSpec("wing_box", WingBoxNode, settings={"equivalent_airspeed": 60.0,
                                                         "n_elements": 16, "root_y": 1.0}),
        ]
    )
    rep = Engine(g, solvers=AdapterRegistryCatalog(default_registry()).resolver()).run(aircraft())
    assert rep.records["span_load"].status == "ok", rep.records["span_load"].error
    assert min(rep.records["span_load"].outputs["y"]) < 1.0  # strips inboard of the cut
    wb = rep.records["wing_box"]
    assert wb.status == "ok", wb.error
    for c in wb.outputs["cases"]:
        assert c["root_shear"] == pytest.approx(c["lift_half_wing"] - c["relief_half_wing"], rel=1e-11)


def test_wing_box_error_estimates_within_indicative_range_at_default_n(monkeypatch):
    """Drift guard for the documented indicative error estimate. SV-8 (low) is accepted as a
    limitation: the estimate is not a bound, and on this case the verifier measured
    true ÷ estimate 1.0136 for the tip deflection. Pre-registered: with 31 off-grid strips at
    the default n_elements = 40, true ÷ estimate ≤ 1.1 for every reported estimate (box mass,
    and the tip deflection and tip twist of each case). The estimate is the first-order
    Richardson value; at observed order p, true ÷ estimate = 1/(2^p − 1), which is ≤ 1.1 for
    p ≥ log₂(1 + 1/1.1) = 0.933. Truth: 2 v(fine) − v(coarse) of the node's nested pair at
    n_elements = 320."""
    calls = _recording_sizer(monkeypatch)

    def run(n):
        g = AnalysisGraph([NodeSpec("span_load", OffGridSpanLoad),
                           NodeSpec("wing_box", WingBoxNode,
                                    settings={"equivalent_airspeed": 60.0, "n_elements": n})])
        rec = Engine(g).run(aircraft()).records["wing_box"]
        assert rec.status == "ok", rec.error
        return rec.outputs

    o = run(40)
    calls.clear()
    run(320)
    (_, fine), (_, coarse) = calls
    pairs = [(o["box_mass_half_wing"], 2 * fine.box_mass_half - coarse.box_mass_half)]
    for i, c in enumerate(o["cases"]):
        fb, cb = fine.cases[i].beam, coarse.cases[i].beam
        pairs.append((c["tip_deflection"], 2 * fb.deflection[-1] - cb.deflection[-1]))
        pairs.append((c["tip_twist"], 2 * fb.twist[-1] - cb.twist[-1]))
    ratios = [abs(est["value"] - truth) / est["numerical_error"] for est, truth in pairs]
    print(f"[measure] off-grid n=40 true/estimate {[round(float(r), 4) for r in ratios]}")
    assert max(ratios) <= 1.1, ratios
