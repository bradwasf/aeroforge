"""Regression tests for the verification defects D1–D11 (validation/reports/
analyses-verification.md), written by the implementer when fixing them.

Tolerances are fixed before the first run and justified inline: analytic identities 1e-12
relative; exact-arithmetic comparisons use the computed rounding bound itself; domain-flag
tests are exact (a flag is present or absent).
"""

from __future__ import annotations

import copy
import importlib.util
import math
from fractions import Fraction
from pathlib import Path
from typing import Any

import analyses_stub_aero as stub
import numpy as np
import pytest
import test_analyses_nodes as tn

from aeroforge.analyses._atmosphere import G0, dynamic_viscosity, isa
from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.fixed_wing.sizing import Cruise, Propulsion, Stall, constraint_analysis
from aeroforge.analyses.mass_properties import MassItemData, combine
from aeroforge.analyses.nodes import (
    DragPolarNode,
    EnvelopeNode,
    MassBuildupNode,
    MissionNode,
    StaticStabilityNode,
)
from aeroforge.analyses.nodes._common import DOMAIN_RTOL, flag_range
from aeroforge.analyses.nodes.mass import _inertia_rounding_bound
from aeroforge.analyses.nodes.performance import _STUDY_LEVELS
from aeroforge.analyses.propulsion.models import ConstantEfficiencyPropeller, PistonPropulsion
from aeroforge.analyses.rotorcraft.momentum import axial_climb_power, hover_ideal_power
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.graph.node import NodeContext

ROOT = Path(__file__).resolve().parents[1]
EPS = float(np.finfo(float).eps)


# ----------------------------------------------------------------------------- D6
def test_d6_climb_power_constant_profile_power() -> None:
    # Hand values at V_c = v_h, FM = 0.7: v_i = v_h(√1.25 − 0.5), P_0 = T v_h (1/0.7 − 1)
    # ⇒ P/(T v_h) = 1 + √1.25 − 0.5 + 3/7 = 2.04646... (analytic, 1e-12)
    t, rho, a, fm = 9000.0, 1.1, 40.0, 0.7
    vh = math.sqrt(t / (2 * rho * a))
    expect = 1 + math.sqrt(1.25) - 0.5 + (1 / fm - 1)
    assert axial_climb_power(t, vh, rho, a, fm) / (t * vh) == pytest.approx(expect, rel=1e-12)
    # V_c = 0 ⇒ hover power / FM, for any FM (identity, 1e-12)
    assert axial_climb_power(t, 0.0, rho, a, fm) == pytest.approx(
        hover_ideal_power(t, rho, a) / fm, rel=1e-12
    )
    # extra power over hover grows like the ideal climb power, independent of FM (identity)
    d1 = axial_climb_power(t, 5.0, rho, a, 0.6) - axial_climb_power(t, 0.0, rho, a, 0.6)
    d2 = axial_climb_power(t, 5.0, rho, a, 0.9) - axial_climb_power(t, 0.0, rho, a, 0.9)
    assert d1 == pytest.approx(d2, rel=1e-12)
    with pytest.raises(ValueError):
        axial_climb_power(t, 1.0, rho, a, 1.2)


# ----------------------------------------------------------------------------- D2
def _ac() -> PerformanceAircraft:
    pol = ParabolicPolar(0.028, 0.045)
    return PerformanceAircraft(
        16.0, pol, 1.6, PistonPropulsion(120e3, 8.5e-8, ConstantEfficiencyPropeller(0.8))
    )


def test_d2_tolerance_study_bounds_the_error_of_an_independent_reference() -> None:
    """The node's study levels, applied to a climb + cruise + reserve-loiter mission, give an
    error estimate that bounds |R_reported − R_ref| for a reference one level tighter still
    (rtol 1e-13, xtol 1e-6 m), and the successive differences shrink."""
    segs = [
        ms.Climb(2500.0, 40.0),
        ms.Cruise(0.0, 2500.0, 55.0),
        ms.Loiter(1800.0, 2500.0, 35.0, reserve=True),
    ]

    def solve(rtol: float, xtol: float) -> float:
        return ms.solve_cruise_distance(
            _ac(), segs, 1150.0, fuel_available=100.0, rtol=rtol, xtol=xtol
        ).range

    r = [solve(*lv) for lv in _STUDY_LEVELS]
    err = abs(r[1] - r[2]) + _STUDY_LEVELS[2][1]
    ref = solve(1e-13, 1e-6)
    assert abs(r[1] - r[2]) < abs(r[0] - r[1])
    assert abs(r[1] - ref) <= err


# ----------------------------------------------------------------------------- D3 / Mach / Re
def _graph(polar_settings: dict[str, Any], mission: dict[str, Any] | None = None) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("aero", stub.StubAeroSweep),
            NodeSpec("mass", MassBuildupNode),
            NodeSpec(
                "polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings=polar_settings
            ),
            NodeSpec("envelope", EnvelopeNode, settings={"cl_max": 1.5, "v_upper": 90.0}),
            NodeSpec("mission", MissionNode, settings=mission or tn.MISSION),
            NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
        ]
    )


def _params(rec: Any) -> list[str]:
    return [f.parameter for f in rec.validity]


WIDE = {"cl_max": 1.2, "mach_range": (0.0, 0.5), "reynolds_range": (1e5, 1e8)}


def test_d3_mission_in_domain_has_no_flags() -> None:
    rep = Engine(_graph(WIDE)).run(tn.model())
    assert rep.ok
    rec = rep.records["mission"]
    assert rec.validity == []
    assert rec.outputs["range_estimate"]["validity"] == "unvalidated"


@pytest.mark.parametrize(
    "settings,prefix",
    [
        ({**WIDE, "mach_range": (0.0, 0.1)}, "Mach@"),  # cruise at 60 m/s ≈ M 0.18
        ({**WIDE, "reynolds_range": (1e5, 2e6)}, "Re@"),  # cruise Re ≈ 5e6 on a ~1.3 m MAC
    ],
)
def test_d3_mission_flags_mach_and_reynolds_outside_stated_range(
    settings: dict[str, Any], prefix: str
) -> None:
    rep = Engine(_graph(settings)).run(tn.model())
    assert rep.ok
    rec = rep.records["mission"]
    assert any(p.startswith(prefix) for p in _params(rec))
    assert rec.outputs["range_estimate"]["validity"] == "outside_domain"
    # the envelope checks the same domain
    assert any(p.startswith(prefix) for p in _params(rep.records["envelope"]))


def test_d3_mission_flags_speed_below_stall_and_payload_range_corners() -> None:
    mission = copy.deepcopy(tn.MISSION)
    # loiter at 25 m/s is below stall at MTOM-ish masses: C_L > C_Lmax 1.5 (and > fit max)
    mission["segments"][4] = {**mission["segments"][4], "airspeed": 25.0}
    rep = Engine(_graph(WIDE, mission)).run(tn.model())
    assert rep.ok
    params = _params(rep.records["mission"])
    assert any(p.startswith("CL/CLmax@mission/reserve") for p in params)
    assert any(p.startswith("CL/CLmax@payload-range") for p in params)


def test_unstated_polar_domain_is_warned_not_invented() -> None:
    rep = Engine(_graph({"cl_max": 1.2})).run(tn.model())
    assert rep.ok
    assert any("not checked" in w for w in rep.records["mission"].warnings)
    assert rep.records["polar"].outputs["mach_range"] is None


# ----------------------------------------------------------------------------- D4
def test_d4_vmax_lower_bound_reported_as_such() -> None:
    g = AnalysisGraph(
        [
            NodeSpec("aero", stub.StubAeroSweep),
            NodeSpec("polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings=WIDE),
            NodeSpec("envelope", EnvelopeNode, settings={"cl_max": 1.5, "v_upper": 45.0}),
        ]
    )
    rec = Engine(g).run(tn.model()).records["envelope"]
    row0 = rec.outputs["rows"][0]
    assert row0["v_max_is_lower_bound"] and row0["v_max"] == 45.0
    est = rec.outputs["v_max_sea_level"]
    assert est["numerical_error"] is None and "lower bound" in est["numerical_error_method"]
    assert est["validity"] == "outside_domain"
    assert any(p.startswith("T_avail/D@h=0m") for p in _params(rec))
    # with a high enough bound V_max is a root again
    rep = Engine(_graph(WIDE)).run(tn.model())
    assert not rep.records["envelope"].outputs["rows"][0]["v_max_is_lower_bound"]


# ----------------------------------------------------------------------------- D9
def test_d9_flag_range_slack_is_a_few_ulp() -> None:
    ctx = NodeContext.__new__(NodeContext)
    ctx.validity = []  # only the validity list is used by flag_domain
    assert flag_range(ctx, "x", 1.2 * (1 + 8 * EPS), 0.0, 1.2, "m")
    assert flag_range(ctx, "x", -(1 + 8 * EPS), -1.0, 2.0, "m")
    assert not flag_range(ctx, "x", 1.2 * (1 + 1e-12), 0.0, 1.2, "m")
    assert len(ctx.validity) == 1 and ctx.validity[0].domain_max == 1.2
    assert DOMAIN_RTOL == 16 * EPS


# ----------------------------------------------------------------------------- D7
def test_d7_inertia_rounding_bound_contains_exact_arithmetic_error() -> None:
    m = tn.model()
    items = [
        MassItemData(k, v.mass, tuple(v.cg), None, v.category)  # type: ignore[arg-type]
        for k, v in sorted(m.mass.items.items())
    ]
    mp = combine(items)
    bound = _inertia_rounding_bound(items, mp.cg)
    # exact rational arithmetic of the same parallel-axis sum (point masses)
    ms_ = [Fraction(it.mass) for it in items]
    rs = [[Fraction(c) for c in it.cg] for it in items]
    tot = sum(ms_)
    cg = [sum(mi * r[k] for mi, r in zip(ms_, rs, strict=True)) / tot for k in range(3)]
    ixx = sum(
        mi * ((r[1] - cg[1]) ** 2 + (r[2] - cg[2]) ** 2) for mi, r in zip(ms_, rs, strict=True)
    )
    ixz = sum(mi * (r[0] - cg[0]) * (r[2] - cg[2]) for mi, r in zip(ms_, rs, strict=True))
    assert abs(Fraction(mp.inertia[0, 0]) - ixx) <= Fraction(bound)
    assert abs(Fraction(-mp.inertia[0, 2]) - ixz) <= Fraction(bound)
    assert 0 < bound < 1e-9 * float(ixx)


def test_d7_static_margin_estimate_matches_value_and_propagates_errors() -> None:
    rep = Engine(tn.graph()).run(tn.model())
    st = rep.records["stability"].outputs
    case = rep.records["mass"].outputs["cases"][0]
    sm = st["cases"][0]["static_margin"]
    assert sm["value"] == pytest.approx(
        (st["neutral_point_x"] - case["cg_x"]["value"]) / st["mac"], rel=1e-12
    )
    expect = math.hypot(st["neutral_point"]["numerical_error"], case["cg_x"]["numerical_error"])
    assert sm["numerical_error"] == pytest.approx(expect / st["mac"], rel=1e-12)
    assert "unquantified" in case["ixx"]["model_uncertainty_basis"]
    assert "+44.4 %" in case["ixx"]["model_uncertainty_basis"]


# ----------------------------------------------------------------------------- D8
JET = Propulsion("jet")
POLAR = ParabolicPolar(cd0=0.03, k=0.05)
RHO0 = isa(0.0).density


def test_d8_design_point_error_contains_analytic_optimum() -> None:
    # Cruise-only: minimum T/W = 2√(C_D0 K) at W/S* = q√(C_D0/K) (analytic)
    q = 0.5 * RHO0 * 80.0**2
    ws_star = q * math.sqrt(0.03 / 0.05)
    r = constraint_analysis(
        [Cruise(80.0, 0.0, POLAR), Stall(60.0, 2.0, name="stall")],
        JET,
        np.linspace(300, 6000, 60),
    )
    dp = r.design_point
    assert dp is not None and r.design_point_kind == "minimiser"
    assert abs(dp["wing_loading"] - ws_star) <= dp["wing_loading_error"]
    assert abs(dp["loading"] - 2 * math.sqrt(0.03 * 0.05)) <= dp["loading_error"]
    assert dp["loading_error"] > 0


def test_d8_design_point_on_search_edge_is_reported() -> None:
    # W/S* ≈ 3036 Pa lies above a grid ending at 3000 Pa: the optimum is outside the range
    r = constraint_analysis(
        [Cruise(80.0, 0.0, POLAR), Stall(60.0, 2.0, name="stall")],
        JET,
        np.linspace(500, 3000, 37),
    )
    assert r.design_point is not None and r.design_point["wing_loading"] == 3000.0
    assert r.design_point_search_edge is not None
    side, slope = r.design_point_search_edge
    assert side == "upper" and slope < 0


# ----------------------------------------------------------------------------- polar / stability
def test_polar_non_parabolic_data_is_flagged() -> None:
    class Kinked(stub.StubAeroSweep):
        type_id = "test.kinked"

        def run(self, ctx: Any) -> Any:
            out = super().run(ctx)
            cd = [
                c + (0.02 * (cl - 0.8) ** 2 if cl > 0.8 else 0.0) * 30
                for cl, c in zip(out.CL, out.CD, strict=True)
            ]
            return out.model_copy(update={"CD": cd})

    g = AnalysisGraph(
        [
            NodeSpec("aero", Kinked),
            NodeSpec("polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings=WIDE),
        ]
    )
    rec = Engine(g).run(tn.model()).records["polar"]
    assert "polar_relative_rms" in _params(rec)
    assert rec.outputs["cd0_estimate"]["validity"] == "outside_domain"


# ----------------------------------------------------------------------------- viscosity
@pytest.mark.oracle
def test_sutherland_viscosity_matches_aerosandbox() -> None:
    asb = pytest.importorskip("aerosandbox")
    for h in (0.0, 5000.0, 11000.0, 20000.0):
        # Compare the formula at AeroSandbox's own temperature: its Atmosphere(h) altitude is
        # not our geometric altitude (temperatures differ by up to 5e-4 relative at 11 km),
        # which the atmosphere oracle test handles separately. Same constants, same
        # expression ⇒ round-off only (1e-14).
        a = asb.Atmosphere(h, method="isa")
        ref = float(a.dynamic_viscosity())
        assert dynamic_viscosity(float(a.temperature())) == pytest.approx(ref, rel=1e-14)


def test_reynolds_check_uses_sweep_reference_length() -> None:
    rep = Engine(_graph(WIDE)).run(tn.model())
    pol = rep.records["polar"].outputs
    assert pol["reynolds_ref_length"] == pytest.approx(rep.records["aero"].outputs["mac"], 0)
    atm = isa(2400.0)
    re = atm.density * 60.0 * pol["reynolds_ref_length"] / dynamic_viscosity(atm.temperature)
    assert 1e6 < re < 1e7  # sanity of the magnitude used by the Re test above (light GA)


# ----------------------------------------------------------------------------- D5
def test_d5_navion_neutral_point_uses_25pct_values_consistently() -> None:
    spec = importlib.util.spec_from_file_location(
        "navion_ref", ROOT / "validation" / "scripts" / "analyses_navion_reference.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = mod.compare()["neutral_point"]
    cm25 = mod.suit_cm_alpha_at_25pct()
    assert cm25 == (-0.77, -0.84)
    for row, c in zip(rows[:2], cm25, strict=True):
        assert row["x_ref_mac"] == 0.25 and row["cm_alpha"] == c
        # moment transfer back to the implied test CG reproduces the printed test-CG value
        back = c + row["cl_alpha"] * (row["implied_test_cg_mac"] - 0.25)
        assert back == pytest.approx(row["cm_alpha_at_test_cg"], rel=1e-12)
    report = (ROOT / "validation" / "reports" / "analyses.md").read_text()
    for x in rows:
        assert f"{100 * x['x_np_mac']:.1f}" in report


def test_g0_constant_is_exact() -> None:
    assert G0 == 9.80665
