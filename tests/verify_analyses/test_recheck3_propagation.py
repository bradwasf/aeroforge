"""Round-3 re-check of R4 (mass case vs MTOM) and R5 (outside_domain propagation).

Expectations fixed BEFORE the first run (report "Round-3 re-check"): exact bookkeeping — an
over-MTOM case marks exactly that case's ten mass estimates and its static margin
``outside_domain``; an outside-domain polar marks every envelope and mission estimate; an
in-domain polar raises no upstream flag.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from test_recheck_d2_mission import M1
from test_recheck_d3_domain import ENV, Kinked, _graph, _run
from test_verify_nodes import VerifyAero, model_dict

from aeroforge.analyses.nodes import MassBuildupNode, StaticStabilityNode
from aeroforge.graph import AnalysisGraph, NodeSpec

EST10 = ("mass", "cg_x", "cg_y", "cg_z", "ixx", "iyy", "izz", "ixy", "ixz", "iyz")
ROOT = Path(__file__).resolve().parents[2]


def _params(rec: Any) -> list[str]:
    return [f.parameter for f in rec.validity]


def _mass_stab(d: dict[str, Any]) -> Any:
    g = AnalysisGraph(
        [
            NodeSpec("aero", VerifyAero),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ]
    )
    return _run(g, d)


def test_over_mtom_case_marks_exactly_that_case_through_mass_and_stability() -> None:
    base = _mass_stab(model_dict()).records["mass"].outputs["cases"]
    masses = sorted(c["mass"]["value"] for c in base)
    assert len(masses) >= 2 and masses[0] < masses[-1]  # precondition: cases differ
    mtom = 0.5 * (masses[-1] + masses[-2]) if masses[-2] < masses[-1] else masses[-1] * 0.999
    d = model_dict()
    d["mass"]["max_takeoff_mass"] = f"{mtom!r} kg"
    rep = _mass_stab(d)
    mass_cases = rep.records["mass"].outputs["cases"]
    over = {c["name"] for c in mass_cases if c["mass"]["value"] > mtom}
    assert over and len(over) < len(mass_cases)
    for c in mass_cases:
        want = "outside_domain" if c["name"] in over else "unvalidated"
        assert all(c[k]["validity"] == want for k in EST10), (c["name"], want)
    st = rep.records["stability"]
    for c in st.outputs["cases"]:
        want = "outside_domain" if c["name"] in over else "unvalidated"
        assert c["static_margin"]["validity"] == want, c["name"]
    assert {p for p in _params(st) if p.startswith("upstream:")} == {
        f"upstream:mass/{n}" for n in over
    }
    # the neutral point does not depend on the mass cases
    assert st.outputs["neutral_point"]["validity"] == "unvalidated"


def _consumers(aero: type) -> Any:
    mission = {**M1}
    return _run(_graph({"cl_max": 1.2}, mission, ENV, aero=aero))


def test_outside_domain_polar_marks_every_envelope_and_mission_estimate() -> None:
    rep = _consumers(Kinked)
    assert "polar_relative_rms" in _params(rep.records["polar"])  # precondition
    mis, env = rep.records["mission"], rep.records["envelope"]
    for rec in (mis, env):
        assert "upstream:polar" in _params(rec)
    for q in ("range", "fuel_used", "time", "energy_used"):
        assert mis.outputs[f"{q}_estimate"]["validity"] == "outside_domain", q
    for k in ("v_max_sea_level", "service_ceiling_estimate"):
        assert env.outputs[k]["validity"] == "outside_domain", k


def test_in_domain_polar_raises_no_upstream_flag() -> None:
    rep = _consumers(VerifyAero)
    assert not rep.records["polar"].validity  # precondition: polar inside its domain
    for node in ("mission", "envelope"):
        assert not any(p.startswith("upstream:") for p in _params(rep.records[node])), node


def test_docs_state_the_graph_limitation() -> None:
    doc = (ROOT / "docs/modules/analyses.md").read_text()
    assert "The graph engine\nitself does not propagate validity." in doc or (
        "graph engine" in doc and "does not propagate validity" in doc
    )
