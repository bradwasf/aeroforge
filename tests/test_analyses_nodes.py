"""Analysis graph nodes: end-to-end on the test fixture with an analytic stub aero sweep."""

from __future__ import annotations

import copy
import json
import math

import analyses_stub_aero as stub
import numpy as np
import pytest

from aeroforge.analyses.mass_properties import MassItemData, combine
from aeroforge.analyses.nodes import (
    NODE_TYPES,
    ConstraintAnalysisNode,
    DragPolarNode,
    EnvelopeNode,
    MassBuildupNode,
    MissionNode,
    PropulsionTableNode,
    StaticStabilityNode,
)
from aeroforge.analyses.propulsion.table import validate_propulsion_table
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft, mac_leading_edge, mean_aerodynamic_chord
from aeroforge.testing import example_aircraft_dict

SIZING = dict(
    cd0=0.027,
    k=0.05,
    cl_max_clean=1.5,
    cl_max_takeoff=1.8,
    cl_max_landing=2.0,
    propeller_efficiency=0.8,
    takeoff_lift_to_drag_climb=9.0,
    takeoff_cl_ground=0.4,
)
MISSION = dict(
    cl_max=1.5,
    segments=[
        {"kind": "takeoff", "cl_ground": 0.4, "cl_max": 1.8},
        {"kind": "climb", "altitude_end": 2400.0, "airspeed": 40.0},
        {"kind": "cruise", "altitude": 2400.0, "airspeed": 60.0},
        {"kind": "descent", "altitude_end": 300.0, "airspeed": 55.0, "flight_path_angle": -0.05},
        {
            "kind": "loiter",
            "name": "reserve",
            "duration": 2700.0,
            "altitude": 300.0,
            "airspeed": 35.0,
            "reserve": True,
        },
        {"kind": "landing"},
    ],
    payload_range={"operating_empty_mass": 750.0, "max_payload": 250.0},
)


def model() -> Aircraft:
    d = example_aircraft_dict()
    d["requirements"]["REQ-STALL"] = {
        "kind": "stall_speed",
        "title": "Stall",
        "comparator": "<=",
        "target": "61 kt",
    }
    d["requirements"]["REQ-CLIMB"] = {
        "kind": "climb_rate",
        "title": "Climb",
        "comparator": ">=",
        "target": "700 ft/min",
    }
    d["requirements"]["REQ-LDG"] = {
        "kind": "landing_field_length",
        "title": "Landing",
        "comparator": "<=",
        "target": "600 m",
    }
    d["requirements"]["REQ-TO"] = {
        "kind": "takeoff_field_length",
        "title": "Takeoff",
        "comparator": "<=",
        "target": "650 m",
    }
    return Aircraft.model_validate(d)


def graph() -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("aero", stub.StubAeroSweep),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec("prop_table", PropulsionTableNode),
            NodeSpec("sizing", ConstraintAnalysisNode, settings=SIZING),
            NodeSpec(
                "polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings={"cl_max": 1.2}
            ),
            NodeSpec("envelope", EnvelopeNode, settings={"cl_max": 1.5, "v_upper": 90.0}),
            NodeSpec("mission", MissionNode, settings=MISSION),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ]
    )


def test_node_declarations() -> None:
    for n in NODE_TYPES:
        assert n.version and n.provenance in ("analytical", "solver_output")
        assert n._units  # every numeric output carries a unit


def test_graph_end_to_end_and_incremental() -> None:
    eng = Engine(graph())
    m = model()
    rep = eng.run(m)
    assert rep.ok, {
        k: (v.error.message if v.error else None)
        for k, v in rep.records.items()
        if v.status != "ok"
    }
    out = {k: v.outputs for k, v in rep.records.items()}

    # mass: equals direct buildup of the fixture items (exact arithmetic path, rel 1e-14)
    items = m.mass.items
    direct = combine([MassItemData(k, v.mass, v.cg) for k, v in sorted(items.items())])
    case = out["mass"]["cases"][0]
    assert case["mass"]["value"] == pytest.approx(direct.mass, rel=1e-14)
    assert case["cg_x"]["value"] == pytest.approx(direct.cg[0], rel=1e-14)
    assert out["mass"]["cases"][1]["mass"]["value"] == pytest.approx(
        direct.mass - items["fuel"].mass, rel=1e-14
    )

    # polar recovers the stub's analytic CD0, K (noise-free data ⇒ 1e-10)
    assert out["polar"]["cd0"] == pytest.approx(stub.CD0, rel=1e-10)
    assert out["polar"]["k"] == pytest.approx(stub.K, rel=1e-10)

    # neutral point: x_ref − Cmα/CLα · c̄ (analytic)
    w = m.geometry.wings["main_wing"]
    mac = mean_aerodynamic_chord(w)
    x_ref = mac_leading_edge(w)[0] + 0.25 * mac
    x_np = x_ref - stub.CM_ALPHA / stub.CL_ALPHA * mac
    assert out["stability"]["neutral_point_x"] == pytest.approx(x_np, rel=1e-12)
    assert out["stability"]["cases"][0]["static_margin"]["value"] == pytest.approx(
        (x_np - case["cg_x"]["value"]) / mac, rel=1e-10
    )

    # propulsion table is contract-valid
    validate_propulsion_table(json.loads(out["prop_table"]["table_json"]))

    # sizing maps every performance requirement, reports range as unmapped
    reqs = {row["requirement_id"] for row in out["sizing"]["feasibility"]}
    assert {"REQ-STALL", "REQ-CLIMB", "REQ-LDG", "REQ-TO", "REQ-CRUISE"} <= reqs
    assert out["sizing"]["unmapped_requirements"] == ["REQ-RANGE"]
    assert out["sizing"]["design_wing_loading"] > 0

    # envelope ordering and mission bookkeeping
    row0 = out["envelope"]["rows"][0]
    # V_x may sit on the stall boundary: momentum-theory thrust is largest at low speed
    assert row0["v_stall"] <= row0["v_x"] <= row0["v_y"] < row0["v_max"]
    mi = out["mission"]
    assert mi["fuel_used"] + mi["fuel_reserve"] == pytest.approx(144.0, rel=1e-6)  # all usable fuel
    assert mi["requirement_checks"][0]["requirement_id"] == "REQ-RANGE"
    pr = [p["range"] for p in mi["payload_range"]]
    assert pr == sorted(pr)

    # cached on re-run; mass change re-runs exactly the mass-dependent nodes
    assert eng.run(m).executed == []
    d = m.model_dump(mode="json")
    d["mass"]["items"]["pilot"]["mass"] = 90.0
    rep2 = eng.run(Aircraft.model_validate(d))
    assert sorted(rep2.executed) == ["mass", "stability"]
    d2 = copy.deepcopy(d)
    d2["mass"]["max_takeoff_mass"] = 1150.0
    rep3 = eng.run(Aircraft.model_validate(d2))
    assert sorted(rep3.executed) == ["envelope", "mass", "mission", "sizing", "stability"]


def test_engine_change_only_hits_propulsion_consumers() -> None:
    eng = Engine(graph())
    m = model()
    assert eng.run(m).ok
    d = m.model_dump(mode="json")
    d["propulsion"]["engines"]["engine"]["max_power"] *= 1.1
    rep = eng.run(Aircraft.model_validate(d))
    assert sorted(rep.executed) == ["envelope", "mission", "prop_table", "sizing"]
    assert not math.isnan(rep.records["envelope"].outputs["rows"][0]["v_max"])


def test_accuracy_fields_and_mass_monte_carlo() -> None:
    d = model().model_dump(mode="json")
    d["uncertainty"]["pilot_mass"] = {
        "pointer": "/mass/items/pilot/mass",
        "distribution": {"kind": "normal", "std": "5 kg"},
    }
    m = Aircraft.model_validate(d)
    rep = Engine(graph(), base_seed=7).run(m)
    assert rep.ok
    case = rep.records["mass"].outputs["cases"][0]["mass"]
    # 500 samples of N(nominal, 5 kg): sample std has relative standard error
    # 1/sqrt(2·499) ≈ 3.2 %; mean has standard error 5/sqrt(500) ≈ 0.22 kg. 4σ bounds:
    assert case["mc_samples"] == 500
    assert case["mc_std"] == pytest.approx(5.0, rel=4 * 0.032)
    assert case["mc_mean"] == pytest.approx(case["value"], abs=4 * 0.224)
    assert case["validity"] == "unvalidated"
    # same seed ⇒ identical result in a fresh engine (deterministic sampling)
    rep2 = Engine(graph(), base_seed=7).run(m)
    assert rep2.records["mass"].outputs == rep.records["mass"].outputs

    # Mission numerical error: a real tolerance study (verification defect D2). The former
    # check here, 1 m ≤ err ≤ 1 m + 1e-6 R, passed only because rtol never reached the
    # integrator (err was always exactly the 1 m root xtol); it is replaced by checks on the
    # study itself. Exact (1e-12 relative) bookkeeping checks; convergence is a strict
    # inequality, no tolerance.
    out_m = rep.records["mission"].outputs
    mi = out_m["range_estimate"]
    study = out_m["tolerance_study"]
    assert [row["rtol"] for row in study] == [1e-8, 1e-10, 1e-12]
    assert [row["xtol"] for row in study] == [1.0, 1e-2, 1e-4]
    ranges = [row["range"] for row in study]
    assert mi["value"] == ranges[1]  # the reported value is the middle level
    d_coarse, d_fine = abs(ranges[0] - ranges[1]), abs(ranges[1] - ranges[2])
    assert d_fine < d_coarse  # successive differences shrink: the study converges
    # error = |mid − fine| + 2·|∂R/∂R_cruise|·(xtol_fine + 4ε R_cruise) + 64ε max|R| (defects
    # R1, R2). Range is the sum of segment distances and only the cruise distance changes with
    # R_cruise, so ∂R/∂R_cruise = 1 up to the rounding of a difference of ~1e6 m over a
    # ≥ 1 m step (≤ ~1e-9 relative): the bookkeeping is checked at 1e-6.
    eps = float(np.finfo(float).eps)
    r_cruise = next(s["distance"] for s in out_m["segments"] if s["name"] == "cruise")
    expect = d_fine + 2 * (1e-4 + 4 * eps * r_cruise) + 64 * eps * max(ranges)
    assert mi["numerical_error"] == pytest.approx(expect, rel=1e-6)
    assert "tolerance study" in mi["numerical_error_method"]
    assert mi["model_uncertainty"] is None and "unquantified" in mi["model_uncertainty_basis"]
    pol = rep.records["polar"].outputs["cd0_estimate"]
    assert pol["numerical_error"] < 1e-12  # noise-free stub data ⇒ zero regression error
    np_ = rep.records["stability"].outputs["neutral_point"]
    assert np_["numerical_error"] < 1e-12


def test_nodes_do_not_mutate_model_or_inputs() -> None:
    """Nodes treat reads and upstream outputs as read-only (MC sampling works on copies)."""
    d = model().model_dump(mode="json")
    d["uncertainty"]["pilot_mass"] = {
        "pointer": "/mass/items/pilot/mass",
        "distribution": {"kind": "normal", "std": "5 kg"},
    }
    m = Aircraft.model_validate(d)
    before = m.model_dump(mode="json")
    rep = Engine(graph(), base_seed=3).run(m)
    assert rep.ok
    assert m.model_dump(mode="json") == before
    snap = {k: json.dumps(v.inputs, sort_keys=True, default=str) for k, v in rep.records.items()}
    rep2 = Engine(graph(), base_seed=3).run(m)
    assert {
        k: json.dumps(v.inputs, sort_keys=True, default=str) for k, v in rep2.records.items()
    } == snap


# ------------------------------------------------------------------ issue #174: downwash flag
def flying_wing_dict() -> dict:
    """The fixture made tailless: main wing only (no tailplane, fin or fuselage), no pitch
    control channel (it drove the tailplane's elevator)."""
    d = example_aircraft_dict()
    for k in ("htail", "vtail"):
        del d["geometry"]["wings"][k]
    d["geometry"]["bodies"] = {}
    d.pop("control", None)
    return d


def _stability_with_sweep_solver(
    solver: str, htail_role: str = "horizontal_tail", model: dict | None = None,
    solver_warnings: list[str] | None = None,
):
    """stability.static fed by the stub sweep relabelled as ``solver``; the fixture's tailplane
    gets the role ``htail_role`` (unless ``model`` is given)."""

    class _Relabelled(stub.StubAeroSweep):
        type_id = "test.stub_aero_sweep_relabelled"

        def run(self, ctx):  # type: ignore[no-untyped-def]
            return super().run(ctx).model_copy(
                update={"solver": solver, "solver_warnings": list(solver_warnings or [])})

    d = model if model is not None else example_aircraft_dict()
    if model is None:
        d["geometry"]["wings"]["htail"]["role"] = htail_role
    g = AnalysisGraph(
        [
            NodeSpec("aero", _Relabelled),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ]
    )
    rep = Engine(g).run(Aircraft.model_validate(d))
    rec = rep.records["stability"]
    assert rec.status == "ok", rec.error
    return rec


@pytest.mark.parametrize("role", ["horizontal_tail", "v_tail", "canard"])
def test_static_stability_flags_a_sweep_without_wing_tail_downwash(role) -> None:
    """A sweep from AeroBuildup (each surface in isolation) on a model with a horizontal tail,
    V-tail or canard: the neutral point and every static margin are outside the domain, with a
    named flag."""
    rec = _stability_with_sweep_solver("asb.aerobuildup 4.2.10", role)
    flags = [f for f in rec.validity if f.parameter == "wing_tail_downwash"]
    assert len(flags) == 1 and role in (flags[0].message or "")
    out = rec.outputs
    assert out["neutral_point"]["validity"] == "outside_domain"
    assert all(c["static_margin"]["validity"] == "outside_domain" for c in out["cases"])


@pytest.mark.parametrize(
    ("solver", "htail_role"),
    [("avl 3.52+sha256:0", "horizontal_tail"), ("asb.vlm 4.2.10", "horizontal_tail"),
     ("asb.aerobuildup 4.2.10", "other")],
)
def test_static_stability_downwash_flag_only_where_it_applies(solver, htail_role) -> None:
    """No flag for a lattice sweep, or for AeroBuildup on a model without a surface in the
    wing's downwash (the tailplane tagged ``other``)."""
    rec = _stability_with_sweep_solver(solver, htail_role)
    assert not [f for f in rec.validity if f.parameter == "wing_tail_downwash"]
    assert rec.outputs["neutral_point"]["validity"] == "unvalidated"


def test_static_stability_tailless_model_is_not_flagged_for_downwash() -> None:
    """A real tailless model (main wing only) fed by AeroBuildup: nothing sits in the wing's
    downwash, so no flag, and the estimates stay ``unvalidated``."""
    rec = _stability_with_sweep_solver("asb.aerobuildup 4.2.10", model=flying_wing_dict())
    assert not [f for f in rec.validity if f.parameter in ("wing_tail_downwash",
                                                           "bodies_not_modelled")]
    assert rec.outputs["neutral_point"]["validity"] == "unvalidated"


@pytest.mark.parametrize("solver", ["avl 3.52+sha256:0", "asb.vlm 4.2.10"])
def test_static_stability_flags_a_lattice_sweep_without_the_bodies(solver) -> None:
    """A lattice sweep (lifting surfaces only) on a model with a fuselage: flag
    ``bodies_not_modelled`` and a warning naming the body; validity unchanged."""
    rec = _stability_with_sweep_solver(solver)
    flags = [f for f in rec.validity if f.parameter == "bodies_not_modelled"]
    assert len(flags) == 1 and "fuselage" in (flags[0].message or "")
    assert any("bodies ['fuselage']" in w for w in rec.warnings)
    assert rec.outputs["neutral_point"]["validity"] == "unvalidated"


@pytest.mark.parametrize(("solver", "model"), [
    ("asb.aerobuildup 4.2.10", None),  # AeroBuildup models the fuselage
    ("avl 3.52+sha256:0", "flying_wing"),  # no body to leave out
])
def test_static_stability_bodies_flag_only_where_it_applies(solver, model) -> None:
    rec = _stability_with_sweep_solver(
        solver, model=flying_wing_dict() if model == "flying_wing" else None)
    assert not [f for f in rec.validity if f.parameter == "bodies_not_modelled"]


def test_static_stability_passes_on_the_sweep_solver_warnings() -> None:
    w = "avl [lattice_not_converged, warn]: Cm changes 3 % between lattices"
    rec = _stability_with_sweep_solver("avl 3.52+sha256:0", solver_warnings=[w])
    assert f"aero_sweep: {w}" in rec.warnings


def test_template_tailless_model_keeps_the_aerobuildup_sweep() -> None:
    """Issue #174 decision: the AVL lattice feeds the static stability only when a surface sits
    in the wing's downwash. A tailless model's static stability reads the AeroBuildup sweep."""
    from aeroforge.analyses.nodes.templates import fixed_wing_template

    def canonical(d: dict) -> dict:  # SI numbers, as the service hands the model over
        return Aircraft.model_validate(d).model_dump(mode="json")

    nodes = {n["name"]: n for n in fixed_wing_template(canonical(flying_wing_dict()))}
    assert "aero_lattice" not in nodes
    assert nodes["static_stability"]["inputs"] == {"aero_sweep": "aero", "mass": "mass"}
    tailed = {n["name"]: n for n in fixed_wing_template(canonical(example_aircraft_dict()))}
    assert tailed["static_stability"]["inputs"]["aero_sweep"] == "aero_lattice"


def test_template_tailless_static_stability_runs_without_avl(tmp_path, monkeypatch) -> None:
    """With no AVL installed (empty tools directory) the tailless model's static stability is
    computed (AeroBuildup), while the AVL derivatives are unavailable."""
    pytest.importorskip("aerosandbox")
    from aeroforge.service import AeroForgeService

    tools = tmp_path / "tools"
    (tools / "bin").mkdir(parents=True)
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tools))
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    proj = svc.create_project("tailless", model=flying_wing_dict(), template="auto", by=me)
    run = svc.run_analyses(proj["id"], proj["head"], by=me, wait=True, timeout=1800,
                           targets=["static_stability", "derivatives"])
    outcomes = run["result"]["outcomes"]
    assert outcomes["derivatives"] == "unavailable"
    assert outcomes["static_stability"] == "executed", run
    res = {r["node"]: r for r in svc.get_results(proj["id"], proj["head"])["results"]}
    st = res["static_stability"]
    assert not [f for f in st["validity"] if f["parameter"] == "wing_tail_downwash"]


@pytest.mark.parametrize(("settings", "expected"), [
    ({}, None), ({"convergence": True}, None), ({"convergence": False}, False)])
def test_aero_sweep_passes_the_study_opt_out_to_the_adapter(monkeypatch, settings, expected
                                                            ) -> None:
    # The AVL lattice study adds ≈ 60–70 % run time; aero.sweep can skip it (convergence:
    # false), and passes the key only then, so adapters without the setting never see it.
    from types import SimpleNamespace

    from aeroforge.analyses.nodes import aero_solver as m

    seen = {}

    def run_adapter(ctx, model, adapter_settings):
        seen.update(adapter_settings)
        n = len(adapter_settings["conditions"])
        return SimpleNamespace(values={"CL": [0.1] * n, "CD": [0.01] * n, "Cm": [0.0] * n},
                               adapter_id="avl", solver_version="3.52", warnings=[], flags=[], settings={})

    monkeypatch.setattr(m, "run_adapter", run_adapter)
    monkeypatch.setattr(m, "aero_view", lambda ctx: object())
    monkeypatch.setattr(m, "flight_condition", lambda ctx, c: SimpleNamespace(
        velocity=50.0, altitude=0.0, delta_isa=0.0, mach=0.15, reynolds_per_m=3.4e6))
    monkeypatch.setattr(m, "_reference", lambda ctx, model: (16.0, 10.0, 1.6, [2.0, 0.0, 0.0]))
    ctx = SimpleNamespace(settings={"condition": "cruise", **settings})
    m.AeroSweepNode().run(ctx)
    assert seen.get("convergence") is expected
    assert ("convergence" in seen) == (expected is not None)
