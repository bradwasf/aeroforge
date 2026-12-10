"""Independent verification of the T08 graph nodes: reads / cache invalidation, determinism,
input immutability and D-015 accuracy metadata.

Tolerances, fixed BEFORE the first run: graph bookkeeping checks are exact (sets of executed
nodes, equality of JSON outputs); numerical comparisons are analytic identities at 1e-12
relative.
"""

from __future__ import annotations

import copy
import json
import math
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest

from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes import (
    ConstraintAnalysisNode,
    DragPolarNode,
    EnvelopeNode,
    MassBuildupNode,
    MissionNode,
    PropulsionTableNode,
    StaticStabilityNode,
)
from aeroforge.analyses.nodes.aero import AeroSweepOutput
from aeroforge.analyses.propulsion.models import ConstantEfficiencyPropeller, PistonPropulsion
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeContext, NodeSpec
from aeroforge.model import Aircraft, Wing, mac_leading_edge, mean_aerodynamic_chord, planform_area
from aeroforge.testing import example_aircraft_dict


class VerifyAero(AnalysisNode):
    """Verifier's own analytic sweep: C_L = 4.8(α+0.04), C_D = 0.03 + 0.055 C_L², C_m about the
    quarter-MAC point = 0.05 − 0.75 α. Synthetic, not a solver."""

    type_id = "verify.analytic_sweep"
    version = "1"
    reads = ("/geometry/wings/main_wing",)
    produces = AeroSweepOutput
    provenance = "ai_hypothesis"

    def run(self, ctx: NodeContext) -> AeroSweepOutput:
        w = Wing.model_validate(ctx.read("/geometry/wings/main_wing"))
        c = mean_aerodynamic_chord(w)
        a = [math.radians(x) for x in range(-4, 11)]
        cl = [4.8 * (x + 0.04) for x in a]
        return AeroSweepOutput(
            alpha=a,
            CL=cl,
            CD=[0.03 + 0.055 * y * y for y in cl],
            Cm=[0.05 - 0.75 * x for x in a],
            moment_ref_x=mac_leading_edge(w)[0] + 0.25 * c,
            reference_area=planform_area(w),
            mac=c,
        )


SIZING = dict(
    cd0=0.03,
    k=0.055,
    cl_max_clean=1.5,
    cl_max_takeoff=1.8,
    cl_max_landing=2.0,
    propeller_efficiency=0.8,
    takeoff_lift_to_drag_climb=9.0,
)
MISSION_FIXED = dict(
    cl_max=1.5,
    mode="fixed",
    segments=[{"kind": "cruise", "distance": 300e3, "altitude": 2000.0, "airspeed": 60.0}],
)


def model_dict() -> dict[str, Any]:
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
    return d


def graph(polar_settings: dict | None = None, env: dict | None = None) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("aero", VerifyAero),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec("prop_table", PropulsionTableNode),
            NodeSpec("sizing", ConstraintAnalysisNode, settings=SIZING),
            NodeSpec(
                "polar",
                DragPolarNode,
                inputs={"aero_sweep": "aero"},
                settings=polar_settings or {"cl_max": 1.0},
            ),
            NodeSpec("envelope", EnvelopeNode, settings=env or {"cl_max": 1.5, "v_upper": 90.0}),
            NodeSpec("mission", MissionNode, settings=MISSION_FIXED),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ]
    )


def run(d: dict[str, Any], **kw: Any):
    rep = Engine(graph(**kw), base_seed=11).run(Aircraft.model_validate(d))
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    return rep


# ----------------------------------------------------------------------------- reads / cache
PROP_CONSUMERS = {"prop_table", "sizing", "envelope", "mission"}


@pytest.mark.parametrize(
    "pointer,new,expected",
    [
        # fields no analysis node declares: nothing may re-run
        ("/meta/description", "changed", set()),
        ("/operating_conditions/cruise", None, set()),
        ("/constraints", {}, set()),
        ("/geometry/bodies", {}, set()),
        # declared reads: exactly the declaring nodes and their downstream re-run
        ("/requirements/REQ-RANGE/target", "900 km", {"sizing", "mission"}),
        ("/geometry/rotors/prop/radius", "1.0 m", PROP_CONSUMERS),
        ("/propulsion/engines/engine/bsfc", "0.5 lb/(hp*h)", PROP_CONSUMERS),
        (
            "/propulsion/energy/fuel_tanks/wing_tanks/usable_volume",
            "180 L",
            PROP_CONSUMERS | {"mass", "stability"},
        ),
        ("/mass/items/empty/cg/0", "2.5 m", {"mass", "stability"}),
        ("/uncertainty/U-CHORD", None, {"mass", "stability"}),
    ],
)
def test_cache_invalidation_matches_declared_reads(pointer: str, new: Any, expected: set) -> None:
    d = model_dict()
    eng = Engine(graph(), base_seed=11)
    assert eng.run(Aircraft.model_validate(d)).ok
    segs = pointer.strip("/").split("/")
    d2 = copy.deepcopy(d)
    parent = d2
    for s in segs[:-1]:
        parent = parent[int(s)] if isinstance(parent, list) else parent[s]
    last = segs[-1]
    if new is None:
        if isinstance(parent, dict):
            del parent[last]
    elif isinstance(parent, list):
        parent[int(last)] = new
    else:
        parent[last] = new
    rep = eng.run(Aircraft.model_validate(d2))
    assert rep.ok
    assert set(rep.executed) == expected


def test_unread_fields_do_not_change_any_output() -> None:
    """Fresh engines (no cache): perturbing only undeclared fields leaves every output equal."""
    d = model_dict()
    out1 = {k: v.outputs for k, v in run(d).records.items()}
    d2 = copy.deepcopy(d)
    d2["meta"]["description"] = "perturbed"
    d2["operating_conditions"] = {}
    d2["geometry"]["bodies"] = {}
    d2["constraints"] = {}
    out2 = {k: v.outputs for k, v in run(d2).records.items()}
    assert json.dumps(out1, sort_keys=True, default=str) == json.dumps(
        out2, sort_keys=True, default=str
    )


def test_determinism_and_seed_scope() -> None:
    d = model_dict()
    d["uncertainty"]["pilot_mass"] = {
        "pointer": "/mass/items/pilot/mass",
        "distribution": {"kind": "normal", "std": "5 kg"},
    }
    m = Aircraft.model_validate(d)
    a = Engine(graph(), base_seed=1).run(m)
    b = Engine(graph(), base_seed=1).run(m)
    c = Engine(graph(), base_seed=2).run(m)
    for k in a.records:
        assert a.records[k].outputs == b.records[k].outputs, k
    # only the seeded node (mass MC) and its consumer may depend on the seed
    differs = {k for k in a.records if a.records[k].outputs != c.records[k].outputs}
    assert differs <= {"mass", "stability"} and "mass" in differs


def test_nodes_do_not_mutate_inputs() -> None:
    d = model_dict()
    m = Aircraft.model_validate(d)
    before = m.model_dump(mode="json")
    eng = Engine(graph(), base_seed=3)
    rep = eng.run(m)
    assert m.model_dump(mode="json") == before
    snap = json.dumps({k: v.outputs for k, v in rep.records.items()}, sort_keys=True, default=str)
    # a second run on the same model object with a fresh engine sees identical inputs/outputs
    rep2 = Engine(graph(), base_seed=3).run(m)
    assert snap == json.dumps(
        {k: v.outputs for k, v in rep2.records.items()}, sort_keys=True, default=str
    )


# ----------------------------------------------------------------------------- D-015
def _estimates(x: Any, path: str = "") -> Iterator[tuple[str, dict]]:
    if isinstance(x, dict):
        if "value" in x and "numerical_error_method" in x:
            yield path, x
        for k, v in x.items():
            yield from _estimates(v, f"{path}/{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _estimates(v, f"{path}/{i}")


def test_every_estimate_has_d015_fields() -> None:
    rep = run(model_dict())
    found = 0
    for name, rec in rep.records.items():
        for path, e in _estimates(rec.outputs):
            found += 1
            where = f"{name}{path}"
            assert e["validity"] in ("unvalidated", "outside_domain", "validated"), where
            # model-form uncertainty must be a sourced number or explicitly unquantified
            assert (
                e["model_uncertainty"] is not None
                or "unquantified" in e["model_uncertainty_basis"]
                # mass buildup: exact relations; input uncertainty carried by the MC section
                or "uncertainty section" in e["model_uncertainty_basis"]
            ), where
            # no invented percentages anywhere yet (no benchmark exists): D-015 §3
            assert e["model_uncertainty"] is None, where
            assert e["validity"] != "validated", where
            if e["numerical_error"] is not None:
                assert e["numerical_error_method"], where
    assert found >= 10


@pytest.mark.xfail(
    strict=True,
    reason="defect D7: mass-node inertias and stability per-case static margins are plain "
    "floats without D-015 numerical-error / model-uncertainty / validity metadata",
)
def test_inertia_and_static_margin_carry_estimates() -> None:
    rep = run(model_dict())
    case = rep.records["mass"].outputs["cases"][0]
    assert isinstance(case["ixx"], dict) and "numerical_error" in case["ixx"]
    sm = rep.records["stability"].outputs["cases"][0]["static_margin"]
    assert isinstance(sm, dict) and "numerical_error" in sm


@pytest.mark.xfail(
    strict=True,
    reason="defect D8: sizing design_power_loading numerical_error is the constant 0.0 although "
    "the value comes from Brent roots (xtol 1e-12 on log loading) and bounded minimisation",
)
def test_sizing_design_loading_error_is_not_a_hard_zero() -> None:
    est = run(model_dict()).records["sizing"].outputs["design_power_loading_estimate"]
    assert est["numerical_error"] > 0.0


# ----------------------------------------------------------------------------- mission error
def _ac() -> PerformanceAircraft:
    pol = ParabolicPolar(0.028, 0.045)
    return PerformanceAircraft(
        16.0, pol, 1.6, PistonPropulsion(120e3, 8.5e-8, ConstantEfficiencyPropeller(0.8))
    )


@pytest.mark.xfail(
    strict=True,
    reason="defect D2: solve_cruise_distance does not pass rtol to fly_mission, so the mission "
    "node's 'rtol 1e-10 vs 1e-12' numerical-error estimate compares two identical runs",
)
def test_solve_cruise_distance_forwards_rtol() -> None:
    seen: list[Any] = []
    orig = ms.fly_mission

    def spy(*a: Any, **k: Any) -> Any:
        seen.append(k.get("rtol"))
        return orig(*a, **k)

    with mock.patch.object(ms, "fly_mission", spy):
        ms.solve_cruise_distance(
            _ac(), [ms.Cruise(0.0, 2500.0, 55.0)], 1150.0, fuel_available=100.0, rtol=1e-12
        )
    assert seen and set(seen) == {1e-12}


def test_d2_consequence_identical_results_for_any_rtol() -> None:
    """Demonstrates D2: range is bit-identical for rtol 1e-3 and 1e-12 (no effect)."""
    r = [
        ms.solve_cruise_distance(
            _ac(), [ms.Cruise(0.0, 2500.0, 55.0)], 1150.0, fuel_available=100.0, rtol=tol
        ).range
        for tol in (1e-3, 1e-12)
    ]
    assert r[0] == r[1]


# ----------------------------------------------------------------------------- domain flags
NARROW_POLAR = {"cl_min": 0.55, "cl_max": 1.0}


def test_mission_cruise_cl_is_outside_polar_fit_range() -> None:
    """Precondition for D3: cruise C_L < lower end of the fitted polar range."""
    rep = run(model_dict(), polar_settings=NARROW_POLAR)
    pol = rep.records["polar"].outputs
    d = model_dict()
    m = Aircraft.model_validate(d)
    from aeroforge.analyses._atmosphere import isa
    from aeroforge.model import planform_area

    s = planform_area(m.geometry.wings["main_wing"])
    cl = m.mass.max_takeoff_mass * 9.80665 / (0.5 * isa(2000.0).density * 60.0**2 * s)
    assert cl < pol["cl_fit_min"]


@pytest.mark.xfail(
    strict=True,
    reason="defect D3: mission node never flags out-of-domain inputs (cruise C_L outside the "
    "fitted polar range still yields validity='unvalidated' and no validity flag)",
)
def test_mission_flags_cl_outside_polar_range() -> None:
    rep = run(model_dict(), polar_settings=NARROW_POLAR)
    rec = rep.records["mission"]
    assert rec.validity
    assert rec.outputs["range_estimate"]["validity"] == "outside_domain"


@pytest.mark.xfail(
    strict=True,
    reason="defect D4: envelope returns V_max = v_upper (the search bound) when T > D there, "
    "labelled as a Brent root with numerical_error 1e-10 and no domain flag",
)
def test_envelope_vmax_at_search_bound_is_flagged() -> None:
    # cl_max 0.9 lies inside the fitted polar range (≤ 0.946), so no other flag can mask D4
    rep = run(model_dict(), env={"cl_max": 0.9, "v_upper": 45.0})
    rec = rep.records["envelope"]
    vmax = rec.outputs["v_max_sea_level"]
    assert vmax["value"] == pytest.approx(45.0, rel=1e-12)  # precondition: bound reached
    assert vmax["validity"] == "outside_domain" or any(
        "v_upper" in (f.message or "") or "bound" in (f.message or "") for f in rec.validity
    )


@pytest.mark.xfail(
    strict=True,
    reason="defect D9: envelope flags C_L at V_stall as outside the polar domain when cl_max is "
    "the domain's upper end, depending only on floating-point rounding of 2mg/(ρSV_S²)",
)
@pytest.mark.parametrize("cl_max", [1.2, 1.3, 1.4, 1.5])
def test_envelope_no_spurious_flag_at_stall(cl_max: float) -> None:
    # The node's domain upper bound is max(polar fit max, cl_max) = cl_max here, and at V_stall
    # C_L = cl_max by definition, so no flag is warranted at the stall speed.
    # Any flag whose value equals the bound to 1e-12 relative is a rounding artefact.
    rep = run(model_dict(), env={"cl_max": cl_max, "v_upper": 45.0})
    flags = [
        (f.parameter, f.value)
        for f in rep.records["envelope"].validity
        if f.domain_max is not None and abs(f.value / f.domain_max - 1) <= 1e-12
    ]
    assert flags == []
