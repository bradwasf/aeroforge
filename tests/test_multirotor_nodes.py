"""Multirotor graph nodes on the Crazyflie 2.0 canonical model: engine runs, input checks and
exposure through the service (default plugin discovery, the path HTTP and MCP use)."""

from __future__ import annotations

import copy
import math

import pytest

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor.endurance import battery_energy
from aeroforge.analyses.multirotor.hover import hover
from aeroforge.analyses.nodes import (
    NODE_TYPES,
    MultirotorAllocationNode,
    MultirotorEnduranceNode,
    MultirotorForwardFlightNode,
    MultirotorHoverNode,
)
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft

TYPES = {
    "hover": MultirotorHoverNode,
    "endurance": MultirotorEnduranceNode,
    "ff": MultirotorForwardFlightNode,
    "alloc": MultirotorAllocationNode,
}
TYPE_ID = {
    "hover": "multirotor.hover",
    "endurance": "multirotor.endurance",
    "ff": "multirotor.forward_flight",
    "alloc": "multirotor.allocation",
}


def settings() -> dict[str, dict]:
    st = cf.node_settings()
    return {k: st[TYPE_ID[k]] for k in TYPES}


def run(model: dict, st: dict[str, dict] | None = None) -> dict:
    st = st or settings()
    g = AnalysisGraph([NodeSpec(k, t, settings=st[k]) for k, t in TYPES.items()])
    rep = Engine(g).run(Aircraft.model_validate(model))
    return rep


def test_registered() -> None:
    ids = {n.type_id for n in NODE_TYPES}
    assert set(TYPE_ID.values()) <= ids


def test_nodes_equal_direct_analyses() -> None:
    rep = run(cf.canonical_model())
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    o = {k: v.outputs for k, v in rep.records.items()}
    rho = isa(0.0).density
    h = hover(cf.mass(), 4, cf.installed_rotor_map(), rho)
    assert o["hover"]["omega"] == pytest.approx(h.omega, rel=1e-15)
    assert o["hover"]["total_shaft_power"] == pytest.approx(h.total_shaft_power, rel=1e-15)
    ed = cf.electrical_derivation()
    e = battery_energy(0.24, 3.7, 1.0)
    p_el = h.total_shaft_power / ed["efficiency"] + ed["avionics_power"]
    assert o["endurance"]["usable_energy"] == pytest.approx(e, rel=1e-15)
    assert o["endurance"]["endurance"] == pytest.approx(e / p_el, rel=1e-12)
    rows = o["ff"]["rows"]
    assert rows[0]["airspeed"] == 0.0
    assert rows[0]["total_shaft_power"] == pytest.approx(h.total_shaft_power, rel=1e-9)
    a = o["alloc"]
    assert a["rank"] == 4
    th = cf.mass() * G0 / 4
    assert a["hover_thrusts"] == pytest.approx([th] * 4, rel=1e-12)
    # dQ/dT of the map at hover equals Förster's eq. 3.5 slope (the map is built from it);
    # agreement limited by the map's linear interpolation in rpm
    c = cf.source_data()["values"]["torque_vs_thrust"]["coefficients"][0]
    assert a["torque_per_thrust"] == pytest.approx(c, rel=5e-3)


def test_diameter_mismatch_refused() -> None:
    st = settings()
    st["hover"] = copy.deepcopy(st["hover"])
    st["hover"]["rotor_map"]["diameter"] *= 1.01
    rep = run(cf.canonical_model(), st)
    rec = rep.records["hover"]
    assert rec.status != "ok" and "diameter" in rec.error.message


def test_unequal_rotors_refused() -> None:
    m = cf.canonical_model()
    m["geometry"]["rotors"]["rotor_m1"]["radius"] *= 1.1
    rep = run(m)
    for k in ("hover", "ff", "alloc"):
        assert rep.records[k].status != "ok"
        assert "identical" in rep.records[k].error.message


def test_settings_without_sources_refused() -> None:
    from aeroforge.graph.engine import GraphError

    st = settings()
    st["endurance"] = {"avionics_power": 1.0}
    with pytest.raises(GraphError, match="avionics_power_source"):
        run(cf.canonical_model(), st)
    st = settings()
    st["ff"] = {k: v for k, v in st["ff"].items() if k != "parasite_drag_area_source"}
    with pytest.raises(GraphError, match="parasite_drag_area_source"):
        run(cf.canonical_model(), st)


def test_service_exposure(tmp_path) -> None:
    from aeroforge.service import AeroForgeService

    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    types = {t["type_id"] if "type_id" in t else t.get("type") for t in svc.list_node_types()}
    assert set(TYPE_ID.values()) <= types
    svc.create_project("Quad", model=cf.canonical_model(), by=me)
    st = settings()
    nodes = [{"name": k, "type": TYPE_ID[k], "settings": st[k]} for k in TYPES]
    svc.set_graph_definition("quad", {"nodes": nodes}, by=me)
    job = svc.run_analyses("quad", by=me, wait=True, timeout=120)
    assert job["state"] == "completed" and job["result"]["ok"], job
    res = {r["node"]: r for r in svc.get_results("quad")["results"]}
    q = {x["path"]: x for x in res["hover"]["quantities"]}
    assert q["/figure_of_merit"]["unit"] == "1"
    assert q["/total_shaft_power"]["unit"] == "W"
    assert math.isfinite(q["/total_shaft_power"]["value"])
