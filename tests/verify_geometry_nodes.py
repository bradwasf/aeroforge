"""Independent verification of the ``geometry.mesh`` / ``geometry.properties`` graph nodes.

Checks: every model field the code reads invalidates the cached result when mutated; fields
the code does not read do not; settings enter the key; outputs equal a direct computation;
determinism (in-process, fresh interpreter, dict-order permutation); provenance ``analytical``;
units; D-015 metadata (numerical error estimates where computable).
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys

import pytest

from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode, MeshSettings, build_mesh
from aeroforge.geometry.properties import component_properties
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict


def _engine(settings=None):
    g = AnalysisGraph(
        [
            NodeSpec("mesh", GeometryMeshNode, settings=settings or {}),
            NodeSpec("props", GeometryPropertiesNode),
        ]
    )
    return Engine(g, MemoryStore())


def _set(d, path, value):
    cur = d
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value


READ_MUTATIONS = {
    "wing twist": (("geometry", "wings", "main_wing", "sections", 1, "twist"), "1 deg"),
    "wing control chord": (
        ("geometry", "wings", "main_wing", "control_surfaces", "aileron", "chord_fraction"),
        0.3,
    ),
    "body width": (("geometry", "bodies", "fuselage", "stations", 2, "width"), "1.3 m"),
    "rotor radius": (("geometry", "rotors", "prop", "radius"), "0.9 m"),
    "gear position": (("geometry", "landing_gear", "nose", "position"), ["0.5 m", 0, "-0.8 m"]),
    "used airfoil": (("airfoils", "naca2412", "naca"), "4412"),
}

UNREAD_MUTATIONS = {
    "datum text": (("geometry", "datum"), "nose tip, waterline 0"),
    "reference values": (
        ("geometry", "reference"),
        {"area": "16 m^2", "span": "11 m", "chord": "1.5 m", "moment_reference": ["2.5 m", 0, 0]},
    ),
    "pilot mass": (("mass", "items", "pilot", "mass"), "95 kg"),
    "meta name": (("meta", "name"), "renamed"),
}


def _aileron_key(d):
    cs = d["geometry"]["wings"]["main_wing"]["control_surfaces"]
    return next(iter(cs))


@pytest.mark.parametrize("label", list(READ_MUTATIONS))
def test_read_field_mutation_invalidates(label):
    eng = _engine()
    d = example_aircraft_dict()
    assert set(eng.run(Aircraft.model_validate(d)).executed) == {"mesh", "props"}
    path, value = READ_MUTATIONS[label]
    if "control_surfaces" in path:
        path = (*path[:4], _aileron_key(d), path[-1])
    d2 = copy.deepcopy(d)
    _set(d2, path, value)
    rep = eng.run(Aircraft.model_validate(d2))
    assert set(rep.executed) == {"mesh", "props"}, (label, rep.outcomes)


@pytest.mark.parametrize("label", list(UNREAD_MUTATIONS))
def test_unread_field_mutation_keeps_cache(label):
    eng = _engine()
    d = example_aircraft_dict()
    eng.run(Aircraft.model_validate(d))
    d2 = copy.deepcopy(d)
    path, value = UNREAD_MUTATIONS[label]
    _set(d2, path, value)
    rep = eng.run(Aircraft.model_validate(d2))
    assert set(rep.cached) == {"mesh", "props"}, (label, rep.outcomes)


def test_settings_enter_the_key_and_outputs_match_direct_computation():
    d = example_aircraft_dict()
    ac = Aircraft.model_validate(d)
    eng = _engine({"airfoil_intervals": 16, "body_segments": 24})
    eng.run(ac)
    mesh_rec = eng.result(ac, "mesh")
    props = eng.result(ac, "props")
    assert mesh_rec.provenance == props.provenance == "analytical"
    m = build_mesh(ac, MeshSettings(airfoil_intervals=16, body_segments=24))
    assert mesh_rec.outputs["mesh_sha256"] == m.sha256()
    direct = {c.name: c for c in component_properties(m, ac)}
    for c in props.outputs["components"]:
        dc = direct[c["name"]]
        assert c["wetted_area"] == dc.wetted_area and c["volume"] == dc.volume
    assert props.units["/components/*/volume"] == "m^3"
    # same engine/store, different settings → different key → re-executed
    eng.graph = AnalysisGraph(
        [
            NodeSpec("mesh", GeometryMeshNode, settings={"airfoil_intervals": 24}),
            NodeSpec("props", GeometryPropertiesNode),
        ]
    )
    assert set(eng.run(ac).executed) == {"mesh", "props"}


def test_determinism_fresh_interpreter_and_dict_order():
    d = example_aircraft_dict()
    h1 = build_mesh(Aircraft.model_validate(d)).sha256()
    h2 = build_mesh(Aircraft.model_validate(d)).sha256()
    d_rev = copy.deepcopy(d)
    d_rev["geometry"]["wings"] = dict(reversed(list(d["geometry"]["wings"].items())))
    h3 = build_mesh(Aircraft.model_validate(d_rev)).sha256()
    code = (
        "from aeroforge.geometry import build_mesh; from aeroforge.testing import example_aircraft;"
        "print(build_mesh(example_aircraft()).sha256())"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert h1 == h2 == h3 == out.stdout.strip()


@pytest.mark.xfail(
    strict=True,
    reason="defect D2: geometry.mesh fails with numpy 'zero-size array to reduction operation "
    "minimum' for a model with no lofted geometry (empty geometry, e.g. a new project) — "
    "mesh.py:185-188 bounds() on an empty mesh, called from nodes.py:114",
)
@pytest.mark.parametrize(
    "geometry",
    [
        {},  # valid model without lofted geometry (vehicle_class "other")
        {"bodies": {"b": {"role": "other", "stations": [
            {"center": [0, 0, 0], "width": 0, "height": 0},
            {"center": [1, 0, 0], "width": 0, "height": 0}]}}},
    ],
    ids=["empty", "all-zero-body"],
)  # fmt: skip
@pytest.mark.filterwarnings("ignore:Mean of empty slice:RuntimeWarning")
@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_d2_empty_geometry_mesh_node(geometry):
    from geometry_cases import doc

    ac = doc(geometry)  # model validation succeeds (precondition of the defect)
    eng = _engine()
    rep = eng.run(ac)
    assert rep.outcomes["mesh"] == "executed", rep.records["mesh"].error


@pytest.mark.xfail(
    strict=True,
    reason="defect D4: the rotor pitch-axis assumption (x/c = 0.25) is recorded only in "
    "Component.tags / the viewport payload; geometry.mesh results (ComponentSummary, warnings) "
    "and the GLB node extras do not carry it (nodes.py:61-71, export.py:244-250)",
)
def test_d4_pitch_axis_assumption_surfaced_in_node_result():
    d = example_aircraft_dict()
    d["geometry"]["rotors"]["prop"].pop("solidity")
    d["geometry"]["rotors"]["prop"]["airfoil"] = "naca0012"
    d["geometry"]["rotors"]["prop"]["stations"] = [
        {"r": 0.2, "chord": "0.1 m", "twist": "30 deg"},
        {"r": 1.0, "chord": "0.05 m", "twist": "12 deg"},
    ]
    ac = Aircraft.model_validate(d)
    eng = _engine()
    eng.run(ac)
    rec = eng.result(ac, "mesh")
    text = json.dumps(rec.outputs) + " ".join(rec.warnings)
    assert "pitch" in text.lower()


@pytest.mark.xfail(
    strict=True,
    reason="defect D5 (D-015 §3a): geometry.properties reports wetted areas and volumes of a "
    "discretised loft (O(h²): 1.58e-4 rel wetted area for a NACA 0012 wing at the default 40 "
    "intervals; 0.64 % volume for K = 32 bodies) without any numerical error estimate; only "
    "bodies get a > 5 % volume flag (nodes.py:184-220)",
)
def test_d5_numerical_error_estimate_present():
    ac = Aircraft.model_validate(example_aircraft_dict())
    eng = _engine()
    eng.run(ac)
    out = eng.result(ac, "props").outputs
    comp = out["components"][0]
    assert any(k for k in comp if "error" in k or "uncertainty" in k)
