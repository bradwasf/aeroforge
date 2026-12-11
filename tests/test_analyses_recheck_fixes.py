"""Regression tests for the re-check defects R1–R6 (validation/reports/analyses-verification.md,
"Re-check of fixes"), written by the implementer when fixing them.

Tolerances are fixed before the first run and justified inline. Domain-flag tests are exact
(a flag is present or absent) apart from a 1e-12 relative margin when deciding, from the
test's own C_L, whether a value is inside a bound: the node's 16 ε slack is 3.6e-15, so 1e-12
separates "inside" from "outside" with no ambiguity for the cases used.
"""

from __future__ import annotations

import copy
import dataclasses
import math
from pathlib import Path
from typing import Any

import analyses_stub_aero as stub
import numpy as np
import pytest
import test_analyses_nodes as tn

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft, best_climb_speed
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes import (
    DragPolarNode,
    EnvelopeNode,
    MassBuildupNode,
    MissionNode,
    StaticStabilityNode,
)
from aeroforge.analyses.nodes._common import propulsion_model, reference_geometry
from aeroforge.analyses.nodes.aero import AeroSweepOutput
from aeroforge.analyses.nodes.performance import _ROUND_FLOOR_ULPS, _mission_error, _to_segment
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.graph.node import NodeContext
from aeroforge.model import Aircraft

ROOT = Path(__file__).resolve().parents[1]
EPS = float(np.finfo(float).eps)
ENV = {"cl_max": 1.5, "v_upper": 90.0}


def _params(rec: Any) -> list[str]:
    return [f.parameter for f in rec.validity]


def _run(nodes: list[NodeSpec], model: Aircraft | None = None) -> Any:
    rep = Engine(AnalysisGraph(nodes)).run(model or tn.model())
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    return rep


def _polar_spec(settings: dict[str, Any] | None = None, aero: type = stub.StubAeroSweep) -> list:
    return [
        NodeSpec("aero", aero),
        NodeSpec("polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings=settings or {}),
    ]


class _ModelCtx:
    """Read-only stand-in for NodeContext.read/match on a canonical model (test helper)."""

    def __init__(self, m: Aircraft) -> None:
        self.d = m.model_dump(mode="json")

    def read(self, p: str) -> Any:
        node: Any = self.d
        for k in p.strip("/").split("/"):
            node = node.get(k) if isinstance(node, dict) else None
        return node

    def match(self, p: str) -> dict[str, Any]:
        base = self.read(p.rsplit("/", 1)[0]) or {}
        return {f"{p.rsplit('/', 1)[0]}/{k}": v for k, v in base.items()}


def _aircraft(m: Aircraft, pol: dict[str, Any], cl_max: float) -> PerformanceAircraft:
    ctx = _ModelCtx(m)
    model, _, _ = propulsion_model(ctx, 0.8)  # type: ignore[arg-type]
    polar = ParabolicPolar(
        pol["cd0"], pol["k"], pol["cl_min_drag"], (pol["cl_fit_min"], pol["cl_fit_max"])
    )
    return PerformanceAircraft(reference_geometry(ctx).area, polar, cl_max, model)  # type: ignore[arg-type]


def _cl(ac: PerformanceAircraft, mass: float, h: float, v: float) -> float:
    return mass * G0 / (0.5 * isa(h).density * v * v * ac.wing_area)


# ============================================================================ R3
_ROW_SPEEDS = {
    "v_min": ("v_min",),
    "v_max": ("v_max",),
    "v_y": ("v_y", "max_rate_of_climb"),
    "v_x": ("v_x", "max_climb_gradient"),
    "v_min_power": ("v_min_power",),
    "v_max_lift_to_drag": ("v_max_lift_to_drag",),
}


@pytest.mark.parametrize("env_cl_max", [1.0, 1.5])
def test_r3_every_envelope_speed_is_checked_against_the_polar_fit_range(env_cl_max: float) -> None:
    """The quantities listed as outside_domain are exactly those whose own C_L (computed here)
    lies outside the polar fit range, and each has a CL@ flag. With C_Lmax 1.0 below the
    stub's fit max (≈ 1.047), nothing may be flagged; with 1.5 the low-speed end must be."""
    m = tn.model()
    rep = _run(
        [*_polar_spec(), NodeSpec("env", EnvelopeNode, settings={**ENV, "cl_max": env_cl_max})], m
    )
    pol = rep.records["polar"].outputs
    lo, hi = pol["cl_fit_min"], pol["cl_fit_max"]
    ac = _aircraft(m, pol, env_cl_max)
    mass = m.mass.max_takeoff_mass
    rec = rep.records["env"]
    any_outside = False
    for row in rec.outputs["rows"]:
        expect: set[str] = set()
        for k, deps in _ROW_SPEEDS.items():
            v = row[k]
            if v is None:
                continue
            cl = _cl(ac, mass, row["altitude"], v)
            if cl > hi * (1 + 1e-12) or cl < lo - 1e-12 * abs(lo):
                expect.update(deps)
        assert set(row["outside_domain"]) == expect, (row["altitude"], row["outside_domain"])
        any_outside |= bool(expect)
    cl_flags = [p for p in _params(rec) if p.startswith("CL@")]
    assert bool(cl_flags) == any_outside
    assert any_outside == (env_cl_max == 1.5)  # precondition of the two cases
    est = rec.outputs["v_max_sea_level"]["validity"]
    assert est == ("outside_domain" if any_outside else "unvalidated")


def test_r3_ceilings_checked_at_v_y_of_the_ceiling_altitude() -> None:
    m = tn.model()
    rep = _run([*_polar_spec(), NodeSpec("env", EnvelopeNode, settings=ENV)], m)
    pol, out = rep.records["polar"].outputs, rep.records["env"].outputs
    ac = _aircraft(m, pol, ENV["cl_max"])
    mass = m.mass.max_takeoff_mass
    expect = []
    for k in ("absolute_ceiling", "service_ceiling"):
        h = out[k]
        assert h is not None  # precondition: both ceilings found below 20 km
        cl = _cl(ac, mass, h, best_climb_speed(ac, mass, h, ENV["v_upper"]))
        if cl > pol["cl_fit_max"] * (1 + 1e-12):
            expect.append(k)
    assert out["ceilings_outside_domain"] == expect
    assert expect  # precondition: this aircraft climbs to its ceilings beyond the fit range
    assert any(p.startswith("CL@service_ceiling") for p in _params(rep.records["env"]))
    assert out["service_ceiling_estimate"]["validity"] == "outside_domain"


def test_r3_v_stall_alone_checks_only_mach_and_reynolds() -> None:
    """V_stall does not evaluate the polar: with C_Lmax above the fit max and V_min a root
    above V_stall, no CL@ flag may name V_stall alone."""
    rep = _run([*_polar_spec(), NodeSpec("env", EnvelopeNode, settings=ENV)])
    for p in _params(rep.records["env"]):
        if p.startswith(("CL@", "CL/CLmax@")) and p.endswith("]"):
            assert p[p.index("[") + 1 : -1] != "v_stall", p


# ============================================================================ R4
def test_r4_overweight_case_estimates_outside_domain_and_others_not() -> None:
    d = tn.model().model_dump(mode="json")
    base = _run([NodeSpec("mass", MassBuildupNode)]).records["mass"].outputs["cases"]
    heavy = max(c["mass"]["value"] for c in base)
    light = min(c["mass"]["value"] for c in base)
    assert light < heavy  # precondition: zero-fuel case is lighter
    d["mass"]["max_takeoff_mass"] = f"{0.5 * (light + heavy)!r} kg"
    m = Aircraft.model_validate(d)
    rep = _run(
        [
            NodeSpec("aero", stub.StubAeroSweep),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ],
        m,
    )
    cases = rep.records["mass"].outputs["cases"]
    keys = ("mass", "cg_x", "cg_y", "cg_z", "ixx", "iyy", "izz", "ixy", "ixz", "iyz")
    for c in cases:
        over = c["mass"]["value"] > 0.5 * (light + heavy)
        for k in keys:
            assert c[k]["validity"] == ("outside_domain" if over else "unvalidated"), (c["name"], k)
    # the stability node inherits it per case (R5 applied to the mass input)
    st = rep.records["stability"]
    for c, sm in zip(cases, st.outputs["cases"], strict=True):
        over = c["mass"]["value"] > 0.5 * (light + heavy)
        assert sm["static_margin"]["validity"] == ("outside_domain" if over else "unvalidated")
        assert (f"upstream:mass/{c['name']}" in _params(st)) == over
    assert st.outputs["neutral_point"]["validity"] == "unvalidated"  # independent of mass


# ============================================================================ R5
class _Kinked(stub.StubAeroSweep):
    """Stub sweep with a drag rise above C_L 0.6, so the parabolic fit fails its RMS check."""

    type_id = "test.kinked_sweep"

    def run(self, ctx: NodeContext) -> AeroSweepOutput:
        out = super().run(ctx)
        cd = [
            c + (0.6 * (cl - 0.6) ** 2 if cl > 0.6 else 0.0)
            for cl, c in zip(out.CL, out.CD, strict=True)
        ]
        return out.model_copy(update={"CD": cd})


@pytest.mark.parametrize("kinked", [False, True])
def test_r5_polar_status_propagates_to_mission_and_envelope(kinked: bool) -> None:
    mission = copy.deepcopy(tn.MISSION)
    del mission["payload_range"]
    rep = _run(
        [
            *_polar_spec(aero=_Kinked if kinked else stub.StubAeroSweep),
            NodeSpec("env", EnvelopeNode, settings=ENV),
            NodeSpec("mission", MissionNode, settings=mission),
        ]
    )
    assert ("polar_relative_rms" in _params(rep.records["polar"])) == kinked  # precondition
    for node in ("env", "mission"):
        assert ("upstream:polar" in _params(rep.records[node])) == kinked, node
    if kinked:
        assert rep.records["mission"].outputs["range_estimate"]["validity"] == "outside_domain"
        assert rep.records["env"].outputs["v_max_sea_level"]["validity"] == "outside_domain"


# ============================================================================ R1
def test_r1_max_range_errors_contain_the_fine_root_bracket_effect() -> None:
    """Moving the fine level's cruise distance by Brent's guaranteed bracket δR = xtol + 4ε|R|
    (both ways) changes fuel, time and energy by no more than the root term the node adds.
    The node's root term is error − |mid − fine| − floor; it must be > 0 and contain the
    change measured here with the library (independent re-run, same rtol)."""
    m = tn.model()
    mission = copy.deepcopy(tn.MISSION)
    del mission["payload_range"]
    rep = _run([*_polar_spec(), NodeSpec("mission", MissionNode, settings=mission)], m)
    out = rep.records["mission"].outputs
    ac = _aircraft(m, rep.records["polar"].outputs, mission["cl_max"])
    from aeroforge.analyses.nodes.performance import MissionSettings

    segs = [_to_segment(s) for s in MissionSettings.model_validate(mission).segments]
    fuel = sum(
        t["usable_volume"] * t["density"]
        for t in m.model_dump(mode="json")["propulsion"]["energy"]["fuel_tanks"].values()
    )
    tom = m.mass.max_takeoff_mass
    runs = [
        ms.solve_cruise_distance(ac, segs, tom, fuel_available=fuel, rtol=rt, xtol=xt)
        for rt, xt in ((1e-8, 1.0), (1e-10, 1e-2), (1e-12, 1e-4))
    ]
    i_cr = next(i for i, s in enumerate(segs) if isinstance(s, ms.Cruise))
    r_f = runs[2].segments[i_cr].distance
    d_r = 1e-4 + 4 * EPS * r_f
    shifted = []
    for sgn in (-1, 1):
        sg = list(segs)
        sg[i_cr] = dataclasses.replace(sg[i_cr], distance=r_f + sgn * d_r)  # type: ignore[arg-type]
        shifted.append(ms.fly_mission(ac, sg, tom, rtol=1e-12))
    for q in ("fuel_used", "time", "energy_used"):
        vals = [getattr(x, q) for x in runs]
        assert out[f"{q}_estimate"]["value"] == vals[1]  # same computation as the node
        floor = _ROUND_FLOOR_ULPS * EPS * max(abs(v) for v in vals)
        root = out[f"{q}_estimate"]["numerical_error"] - abs(vals[1] - vals[2]) - floor
        change = max(abs(getattr(s, q) - vals[2]) for s in shifted)
        assert root > 0, q
        assert change <= root, (q, change, root)
        assert "fine root term" in out[f"{q}_estimate"]["numerical_error_method"]


def test_r1_fixed_mode_has_no_root_term() -> None:
    mission = {
        "mode": "fixed",
        "cl_max": 1.5,
        "segments": [{"kind": "cruise", "distance": 300e3, "altitude": 2000.0, "airspeed": 60.0}],
    }
    out = (
        _run([*_polar_spec(), NodeSpec("mission", MissionNode, settings=mission)])
        .records["mission"]
        .outputs
    )
    for q in ("range", "fuel_used", "time", "energy_used"):
        vals = [row[q] for row in out["tolerance_study"]]  # totals = non-reserve here
        floor = _ROUND_FLOOR_ULPS * EPS * max(abs(v) for v in vals)
        assert out[f"{q}_estimate"]["numerical_error"] == pytest.approx(
            abs(vals[1] - vals[2]) + floor, rel=1e-12, abs=0.0
        )


# ============================================================================ R2
class _Ctx:
    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warn(self, m: str) -> None:
        self.warnings.append(m)


def test_r2_rounding_level_differences_do_not_warn() -> None:
    x = 1.9e9  # J, the order of the node test mission's energy (verifier's M1)
    ctx = _Ctx()
    # 4.8e-7 then 1.9e-6 J (the verifier's measured case, ≈ 1e-15 relative)
    vals = [x + 4.8e-7, x, x + 1.9e-6]  # values as stored (x has a 2.4e-7 J ulp)
    err = _mission_error(ctx, "energy_used", vals, 0.0)  # type: ignore[arg-type]
    assert ctx.warnings == []
    floor = _ROUND_FLOOR_ULPS * EPS * max(vals)
    assert err == pytest.approx(abs(vals[1] - vals[2]) + floor, rel=1e-12)


def test_r2_real_divergence_still_warns() -> None:
    x = 1.9e9
    ctx = _Ctx()
    err = _mission_error(ctx, "energy_used", [x + 1.0, x, x + 10.0], 0.5)  # type: ignore[arg-type]
    assert any("not converging" in w for w in ctx.warnings)
    assert err >= 10.0 + 0.5


def test_r2_error_never_below_rounding_floor() -> None:
    ctx = _Ctx()
    err = _mission_error(ctx, "fuel_used", [100.0, 100.0, 100.0], 0.0)  # type: ignore[arg-type]
    assert err == pytest.approx(_ROUND_FLOOR_ULPS * EPS * 100.0, rel=1e-15) and err > 0


# ============================================================================ R6 / O2
REPORT = (ROOT / "validation/reports/analyses.md").read_text()


def test_r6_report_states_the_c_x_term_and_no_unsourced_power_state() -> None:
    sec = REPORT[REPORT.index("Not the C_Lα ≈ −C_Zα approximation") :]
    sec = sec[: sec.index("Plausible causes")]
    assert "C_X cos α" in sec
    assert "power on" not in REPORT.lower()
    # the power statement now rests on transcribed values (Suit Table II T_c')
    assert "0.02255" in REPORT and "0.05716" in REPORT


def test_o2_sigma_uses_test_cg_c_m_alpha() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "nav", ROOT / "validation/scripts/analyses_navion_reference.py"
    )
    assert spec is not None and spec.loader is not None
    nav = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(nav)
    rows = nav.compare()["neutral_point"]
    sig = {r["source"].split(" (")[0]: r["x_np_sigma_mac"] for r in rows if r["x_np_sigma_mac"]}
    # hand propagation with Suit's printed σ (test-CG C_mα in the C_Lα term), 1e-12
    for key, cla, s_cla, cm_t, s_cm in (
        ("Suit FTC I", 4.33, 0.007, -0.63, 0.006),
        ("Suit FTC II", 4.86, 0.09, -0.70, 0.011),
    ):
        assert sig[key] == pytest.approx(math.hypot(s_cm / cla, cm_t * s_cla / cla**2), rel=1e-12)
    assert round(100 * sig["Suit FTC II"], 2) == 0.35
    assert "| 0.35 |" in REPORT and "0.14 / 0.35 %MAC" in REPORT
