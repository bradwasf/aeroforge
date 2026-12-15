"""Exact cache-key dependencies of the Navion, without running optional solvers.

ARCHITECTURE.md §3 requires invalidating the changed read slices or settings and
their descendants. The sets below follow the fixed-wing wiring in
docs/modules/analyses.md and the Navion mass assumption A13 in docs/slice/navion-model.md.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from aeroforge.analyses.nodes import NODE_TYPES, fixed_wing_template
from aeroforge.geometry.nodes import GeometryMeshNode
from aeroforge.graph import Engine, ResolvedSolver, SolverIdentity, explain
from aeroforge.model.pointer import resolve_pointer
from aeroforge.service.graphdef import build_graph, parse_definition
from aeroforge.service.plugins import NodeTypeRegistry

NAVION = Path(__file__).resolve().parents[1] / "data/reference/navion/navion.aircraft.json"


class _PlanningSolvers:
    """Constant identities isolate model and settings changes. No execution."""

    def resolve(self, capability: str, preferred: str | None) -> ResolvedSolver:
        assert preferred is not None
        return ResolvedSolver(SolverIdentity(preferred, "planning-only"))


def _nodes(model: dict[str, Any]) -> dict[str, Any]:
    return {n["name"]: n for n in fixed_wing_template(model)}


def _engine(nodes: dict[str, Any]) -> Engine:
    registry = NodeTypeRegistry((*NODE_TYPES, GeometryMeshNode))
    built = build_graph(parse_definition({"nodes": list(nodes.values())}), registry)
    assert not built.excluded
    return Engine(built.graph, solvers=_PlanningSolvers())


def test_template_mutable_settings_belong_to_one_node_and_one_project() -> None:
    """A change to an editable template must not leak to a sibling or a new project."""
    model = json.loads(NAVION.read_text())
    a, b = _nodes(model), _nodes(model)
    for name, key in [
        ("propulsion", "altitude"),
        ("aero", "alpha_deg"),
        ("aero_lattice", "alpha_deg"),
        ("aero_lattice", "options"),
        ("derivatives", "options"),
    ]:
        assert a[name]["settings"][key] is not b[name]["settings"][key], (name, key)
    assert a["dynamics"]["inputs"] is not a["simulation"]["inputs"]
    assert a["derivatives"]["settings"]["options"] is not a["aero_lattice"]["settings"]["options"]


# A mass item drives CG, stability, trim and dynamics. Mission and envelope
# use max_takeoff_mass, not the individual mass items. Propeller geometry
# also affects the mesh, while engine power alone does not.
_MASS = {"mass", "derivatives", "static_stability", "dynamics", "simulation"}
_POWER = {"propulsion", "envelope", "mission", "dynamics", "simulation"}
_SHAPE = {
    "geometry",
    "aero",
    "polar",
    "aero_lattice",
    "derivatives",
    "static_stability",
    "dynamics",
    "simulation",
    "envelope",
    "mission",
}


@pytest.mark.parametrize(
    ("pointer", "changed"),
    [
        ("/mass/items/airplane/mass", _MASS),
        ("/mass/max_takeoff_mass", _MASS | {"mission", "envelope"}),
        ("/propulsion/engines/engine/max_power", _POWER),
        ("/geometry/rotors/propeller/radius", _POWER | {"geometry"}),
        ("/propulsion/energy/fuel_tanks/wing_tanks/usable_volume", _POWER | _MASS),
        ("/geometry/bodies/fuselage/stations/1/width", _SHAPE),
    ],
)
def test_corrected_navion_model_impact(pointer: str, changed: set[str]) -> None:
    original = json.loads(NAVION.read_text())
    nodes = _nodes(original)
    for name in ("derivatives", "aero_lattice"):
        nodes[name]["settings"]["options"].update(slender_body_pitch=True, sealed_plain_flaps=True)
    edited = deepcopy(original)
    parent, key = pointer.rsplit("/", 1)
    # A synthetic perturbation, not a new reference datum. No tolerance:
    # cache keys must change exactly when the corresponding input changes.
    resolve_pointer(edited, parent)[key] *= 0.99 if key == "mass" else 1.01
    impact = _engine(nodes).impact(original, edited)
    assert set(impact) == changed
    assert {p for reasons in impact.values() for r in reasons for p in r.paths} == {pointer}


def test_navion_mass_and_propulsion_recompute_independently() -> None:
    """Exercise the two real nodes reused after a chord edit, then undo both edits."""
    original = json.loads(NAVION.read_text())
    engine = _engine(_nodes(original))
    targets = {"mass", "propulsion"}
    first = engine.run(original, targets=targets)
    assert first.ok and set(first.executed) == targets

    edited = deepcopy(original)
    # Synthetic edits. A13 has only one item, so its mass survives summation exactly.
    edited["mass"]["items"]["airplane"]["mass"] -= 1.0  # kg
    lighter = engine.run(edited, targets=targets)
    assert lighter.ok and lighter.executed == ["mass"] and lighter.cached == ["propulsion"]
    mass = lighter.records["mass"].outputs["cases"][0]["mass"]["value"]
    assert mass == edited["mass"]["items"]["airplane"]["mass"]

    edited["propulsion"]["engines"]["engine"]["max_power"] *= 0.99
    derated = engine.run(edited, targets=targets)
    assert derated.ok and derated.executed == ["propulsion"] and derated.cached == ["mass"]
    assert derated.records["propulsion"].outputs != first.records["propulsion"].outputs

    restored = engine.run(original, targets=targets)
    assert restored.ok and set(restored.cached) == targets
    for name in targets:
        assert restored.records[name].outputs == first.records[name].outputs


@pytest.mark.parametrize(
    "option", ["slender_body_pitch", "sealed_plain_flaps", "claf_by_airfoil", "join_partial_tails"]
)
@pytest.mark.parametrize(
    ("name", "consumers"),
    [("aero_lattice", {"static_stability"}), ("derivatives", {"dynamics", "simulation"})],
)
def test_correction_changes_only_the_selected_branch(
    name: str, consumers: set[str], option: str
) -> None:
    model = json.loads(NAVION.read_text())
    nodes = _nodes(model)
    baseline, unavailable = _engine(nodes).compute_inputs(model)
    assert not unavailable
    nodes[name]["settings"]["options"][option] = {
        "claf_by_airfoil": "smooth_naca",
        "sealed_plain_flaps": "section_force",
    }.get(option, True)
    corrected, unavailable = _engine(nodes).compute_inputs(model)
    assert not unavailable
    assert {n for n in baseline if baseline[n].key != corrected[n].key} == {name} | consumers
    reasons = explain(baseline[name].doc, corrected[name].doc)
    assert [(r.kind, r.paths) for r in reasons] == [("settings", [f"/options/{option}"])]
    for n in consumers:
        assert [r.kind for r in explain(baseline[n].doc, corrected[n].doc)] == ["upstream_changed"]
    fresh, unavailable = _engine(_nodes(model)).compute_inputs(model)
    assert not unavailable
    assert all(fresh[n].key == baseline[n].key for n in baseline)


def test_lateral_buildup_invalidates_derivatives_and_consumers_only() -> None:
    model = json.loads(NAVION.read_text())
    nodes = _nodes(model)
    settings = nodes["derivatives"]["settings"]
    settings["options"]["trailing_leg_forces"] = True
    before, unavailable = _engine(nodes).compute_inputs(model)
    assert not unavailable
    settings["lateral_buildup"] = True
    after, unavailable = _engine(nodes).compute_inputs(model)
    assert not unavailable
    assert {k for k in before if before[k].key != after[k].key} == {
        "derivatives",
        "dynamics",
        "simulation",
    }


def test_yaw_settings_and_measurement_changes_invalidate_consumers() -> None:
    model = json.loads(NAVION.read_text())
    nodes = _nodes(model)
    settings = nodes["derivatives"]["settings"]
    settings["options"]["trailing_leg_forces"] = True
    settings["lateral_buildup"] = True
    before, unavailable = _engine(nodes).compute_inputs(model)
    assert not unavailable
    # Two synthetic tables differ only in the last measured yaw coefficient.
    for key, value in [
        ("roll_yaw", True),
        *(
            (
                "aileron_yaw",
                dict(
                    source="test",
                    moment_z=0.0,
                    wing_sha256="a" * 64,
                    moment_fraction=0.25,
                    lift_area=[1, 10],
                    roll=[-1, -1],
                    yaw=[0, slope],
                ),
            )
            for slope in [0.1, 0.2]
        ),
    ]:
        settings[key] = value
        after, unavailable = _engine(nodes).compute_inputs(model)
        assert not unavailable
        assert {k for k in before if before[k].key != after[k].key} == {
            "derivatives",
            "dynamics",
            "simulation",
        }
        before = after
