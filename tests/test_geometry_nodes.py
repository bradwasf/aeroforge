"""geometry.mesh / geometry.properties graph nodes."""

from __future__ import annotations

from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode, MeshSettings, build_mesh
from aeroforge.geometry.export import mesh_payload, payload_sha256
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict


def graph():
    return AnalysisGraph(
        [
            NodeSpec("mesh", GeometryMeshNode, settings={"airfoil_intervals": 24}),
            NodeSpec("geometry_properties", GeometryPropertiesNode),
        ]
    )


def test_nodes_run_and_cache():
    eng = Engine(graph(), MemoryStore())
    ac = Aircraft.model_validate(example_aircraft_dict())
    rep = eng.run(ac)
    assert set(rep.executed) == {"mesh", "geometry_properties"}
    rec = eng.result(ac, "mesh")
    assert rec is not None and rec.provenance == "analytical" and rec.status == "ok"
    m = build_mesh(ac, MeshSettings(airfoil_intervals=24))
    assert rec.outputs["mesh_sha256"] == m.sha256()
    assert rec.outputs["payload_sha256"] == payload_sha256(mesh_payload(m))
    assert rec.units["/bounds_min/0"] == "m" and rec.outputs["frame"] == "structural"
    assert any("disk representation" in w for w in rec.warnings)
    props = eng.result(ac, "geometry_properties")
    assert props is not None and props.provenance == "analytical"
    comps = {c["name"]: c for c in props.outputs["components"]}
    assert comps["main_wing"]["watertight"] and comps["main_wing"]["volume"] > 0
    assert comps["prop"]["volume"] is None
    assert props.units["/components/*/wetted_area"] == "m^2"
    pl = {p["wing"]: p for p in props.outputs["planforms"]}
    assert abs(pl["main_wing"]["span_mesh"] - pl["main_wing"]["span"]) < 1e-12

    # unrelated edit (mass) → both cached; geometry edit → both re-run
    d = example_aircraft_dict()
    d["mass"]["items"]["pilot"]["mass"] = "90 kg"
    assert set(eng.run(Aircraft.model_validate(d)).cached) == {"mesh", "geometry_properties"}
    d["geometry"]["wings"]["htail"]["sections"][0]["chord"] = "0.95 m"
    assert set(eng.run(Aircraft.model_validate(d)).executed) == {"mesh", "geometry_properties"}
