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
from aeroforge.analyses.nodes.structures import _req_load_factors
from aeroforge.analyses.structures import typical_material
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
        "materials": {"al2024": typical_material("al2024_t3_sheet")},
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


def test_wing_box_node_convergence_estimate_is_halved_mesh_difference():
    r40 = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=16)
    r20 = run_box(aircraft(), equivalent_airspeed=60.0, n_elements=8, convergence_check=False)
    m40, m20 = r40.outputs["box_mass_half_wing"], r20.outputs["box_mass_half_wing"]
    assert m20["numerical_error"] is None
    assert m40["numerical_error"] == pytest.approx(abs(m40["value"] - m20["value"]), rel=1e-12)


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
