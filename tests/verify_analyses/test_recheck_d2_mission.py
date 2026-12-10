"""Re-check of D2: does the mission node's three-level tolerance study bound the true error?

The truth is the verifier's independent 40-digit re-implementation of the mission equations
(``_recheck_mission_ref``). Tolerances, fixed BEFORE the first run (report "Re-check of
fixes", expectations): for range, fuel_used, time and energy_used,
``|x_node − x_ref| ≤ numerical_error + e_ref + 1e-14·|x|`` where ``e_ref`` is the reference's
own error (asserted ≤ 1e-3 of the allowance, else the comparison is inconclusive) and
``1e-14·|x|`` (≈ 45 ε) is the float64 evaluation floor of the implementation.

Recorded deviation from the written expectation: ``e_ref`` was first the Richardson difference
of the last two extrapolants, which proved far too conservative (reference values at N and 2N
agreed to every printed digit while that estimate failed the precondition). It is now the
empirical difference between the Richardson-extrapolated reference at N and at 2N steps per
sub-interval. This changes only the precondition on the reference, not the claim tolerance.
"""

from __future__ import annotations

import copy
import functools
import math
from decimal import Decimal
from typing import Any

import _recheck_mission_ref as ref
import pytest
from test_verify_nodes import VerifyAero, model_dict

from aeroforge.analyses.nodes import DragPolarNode, MissionNode
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft, Wing, planform_area

pytestmark = pytest.mark.slow  # ≈ 2 min: 40-digit reference integrations

Dec = Decimal
FLOOR = 1e-14
QTY = ("range", "fuel_used", "time", "energy_used")

M1 = dict(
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
)
# near-ceiling climb: RC at the top of climb ≈ 0.1 m/s (1/RC integrand nearly singular)
M2 = dict(
    cl_max=1.5,
    segments=[
        {"kind": "climb", "altitude_end": 6900.0, "airspeed": 46.0},
        {"kind": "cruise", "altitude": 6900.0, "airspeed": 47.0},
        {
            "kind": "loiter",
            "name": "reserve",
            "duration": 1800.0,
            "altitude": 6900.0,
            "airspeed": 46.0,
            "reserve": True,
        },
    ],
)
# constant-C_L cruise starting near stall: C_L ≈ 1.40 at 1100 kg, 1000 m (C_Lmax 1.5)
_V_NEAR_STALL = 28.0
M3 = dict(
    cl_max=1.5,
    segments=[
        {"kind": "climb", "altitude_end": 1000.0, "airspeed": 40.0},
        {
            "kind": "cruise",
            "altitude": 1000.0,
            "airspeed": _V_NEAR_STALL,
            "schedule": "constant_cl",
        },
        {
            "kind": "loiter",
            "name": "reserve",
            "duration": 1800.0,
            "altitude": 1000.0,
            "airspeed": 35.0,
            "reserve": True,
        },
    ],
)
# electric: climb through the tropopause kink (11 km geopotential) to 12 km
M4 = dict(
    cl_max=1.5,
    segments=[
        {"kind": "climb", "altitude_end": 12000.0, "airspeed": 70.0},
        {"kind": "cruise", "altitude": 12000.0, "airspeed": 90.0},
        {"kind": "descent", "altitude_end": 3000.0, "airspeed": 70.0, "flight_path_angle": -0.04},
        {
            "kind": "loiter",
            "name": "reserve",
            "duration": 1200.0,
            "altitude": 3000.0,
            "airspeed": 45.0,
            "reserve": True,
        },
    ],
)
M5 = copy.deepcopy(M1)
M5["mode"] = "fixed"
M5["segments"][2] = {**M5["segments"][2], "distance": 300e3}


def _electric(d: dict[str, Any]) -> dict[str, Any]:
    d = copy.deepcopy(d)
    d["propulsion"]["engines"]["engine"] = {
        "type": "electric",
        "position": ["0.3 m", 0, "0.1 m"],
        "max_power": "150 kW",
        "max_rotation_speed": "2700 rpm",
        "efficiency": 0.9,
    }
    d["propulsion"]["energy"] = {"batteries": {"pack": {"energy": "1500 MJ"}}}
    return d


def _run(mission: dict[str, Any], electric: bool) -> tuple[Any, Aircraft]:
    d = _electric(model_dict()) if electric else model_dict()
    ac = Aircraft.model_validate(d)
    g = AnalysisGraph(
        [
            NodeSpec("aero", VerifyAero),
            NodeSpec(
                "polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings={"cl_max": 1.2}
            ),
            NodeSpec("mission", MissionNode, settings=mission),
        ]
    )
    rep = Engine(g).run(ac)
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    return rep, ac


def _ref_aircraft(rep: Any, ac: Aircraft) -> ref.RefAircraft:
    d = ac.model_dump(mode="json")
    pol = rep.records["polar"].outputs
    eng = d["propulsion"]["engines"]["engine"]
    rotor = d["geometry"]["rotors"]["prop"]
    diameter = 2 * rotor["radius"]
    wing = Wing.model_validate(d["geometry"]["wings"]["main_wing"])
    return ref.RefAircraft(
        wing_area=Dec(planform_area(wing)),
        cd0=Dec(pol["cd0"]),
        k=Dec(pol["k"]),
        cl_min_drag=Dec(pol["cl_min_drag"]),
        cl_max=Dec(1.5),
        kind=eng["type"],
        power=Dec(eng["max_power"]),
        n_engines=1,
        disk_area=Dec(math.pi * diameter**2 / 4),  # the node's own input value
        k_loss=Dec(0.8),
        bsfc=Dec(eng.get("bsfc") or 0),
        efficiency=Dec(eng.get("efficiency") or 1),
    )


def _fly_ref(
    mission: dict[str, Any],
    rac: ref.RefAircraft,
    tom: float,
    fuel: float | None,
    energy: float | None,
) -> ref.MissionRef:
    """Fly ``mission`` with the reference (max_range unless mode == 'fixed')."""
    segs = mission["segments"]
    fixed = mission.get("mode") == "fixed"

    def fly(seg: dict[str, Any], m: Decimal, h: Decimal) -> tuple[ref.SegOut, Decimal]:
        k = seg["kind"]
        res = bool(seg.get("reserve", False))
        if k == "takeoff":
            return ref.takeoff(
                rac,
                m,
                Dec(0),
                Dec(seg["cl_ground"]),
                Dec("0.02"),
                Dec("1.2"),
                Dec(seg["cl_max"]),
                res,
            ), Dec(0)
        if k == "climb":
            return ref.climb(rac, m, h, Dec(seg["altitude_end"]), Dec(seg["airspeed"]), res), Dec(
                seg["altitude_end"]
            )
        if k == "descent":
            return ref.descent(
                rac,
                m,
                h,
                Dec(seg["altitude_end"]),
                Dec(seg["airspeed"]),
                Dec(seg["flight_path_angle"]),
                res,
            ), Dec(seg["altitude_end"])
        if k == "loiter":
            return ref.loiter(
                rac,
                m,
                Dec(seg["altitude"]),
                Dec(seg["airspeed"]),
                Dec(seg["duration"]),
                reserve=res,
            ), Dec(seg["altitude"])
        if k == "landing":
            return ref.SegOut(m, Dec(0), Dec(0), Dec(0), Dec(0), res, [Dec(0)] * 4), h
        if k == "cruise" and fixed:
            return ref.cruise_by_distance(
                rac,
                m,
                Dec(seg["altitude"]),
                Dec(seg["airspeed"]),
                Dec(seg["distance"]),
                seg.get("schedule") == "constant_cl",
                res,
            ), Dec(seg["altitude"])
        raise AssertionError(k)

    def go() -> ref.MissionRef:
        m, h = Dec(tom), Dec(0)
        i_cr = next(i for i, s in enumerate(segs) if s["kind"] == "cruise")
        if fixed:
            out = []
            for s in segs:
                r, h = fly(s, m, h)
                m = r.m_end
                out.append(r)
            return ref.totals(out)
        pre = []
        for s in segs[:i_cr]:
            r, h = fly(s, m, h)
            m = r.m_end
            pre.append(r)
        cr = segs[i_cr]
        h_cr = Dec(cr["altitude"])
        cl_sched = cr.get("schedule") == "constant_cl"

        def post(m_c: Decimal) -> list[ref.SegOut]:
            out, mm, hh = [], m_c, h_cr
            for s in segs[i_cr + 1 :]:
                r, hh = fly(s, mm, hh)
                mm = r.m_end
                out.append(r)
            return out

        if rac.kind == "electric":
            post_segs = post(m)
            e_pre = sum((r.energy for r in pre), Dec(0))
            e_post = sum((r.energy for r in post_segs), Dec(0))
            e_cr = Dec(energy) - e_pre - e_post
            v = Dec(cr["airspeed"])
            _, p_draw = rac.rates_for_thrust(rac.drag(m, v, h_cr), v, h_cr)
            t_cr = e_cr / p_draw
            cruise = ref.SegOut(m, Dec(0), e_cr, t_cr, v * t_cr, False, [Dec(0)] * 4)
            # energy errors of the other segments shift the cruise energy (closed form)
            de = sum((r.err[2] for r in [*pre, *post_segs]), Dec(0))
            return ref.totals(
                [*pre, cruise, *post_segs], {"range": de * v / p_draw, "time": de / p_draw}
            )
        m_final = Dec(tom) - Dec(fuel)
        m_c = ref.secant(
            lambda mc: post(mc)[-1].m_end - m_final, m_final + 5, m_final + 15, Dec(10) ** -30
        )
        cruise = ref.cruise_to_mass(rac, m, m_c, h_cr, Dec(cr["airspeed"]), cl_sched)
        post_segs = post(m_c)
        # mass errors of the other segments shift the end-of-cruise mass m_c; propagate with
        # the cruise's local sensitivities at m_c (dx/dm = V/ff, dt/dm = 1/ff, dE/dm = P/ff)
        dm = sum((r.err[3] for r in [*pre, *post_segs]), Dec(0))
        v_c = Dec(cr["airspeed"])
        if cl_sched:
            rho = rac.atm.density(h_cr)
            cl0 = m * ref.G0 / (rho * v_c * v_c / 2 * rac.wing_area)
            v_c = (2 * m_c * ref.G0 / (rho * rac.wing_area * cl0)).sqrt()
        ff, pd = rac.rates_for_thrust(rac.drag(m_c, v_c, h_cr), v_c, h_cr)
        return ref.totals(
            [*pre, cruise, *post_segs],
            {"range": dm * v_c / ff, "time": dm / ff, "energy_used": dm * pd / ff},
        )

    return ref.run_with_context(go)


# (mission, electric, RK4 steps per sub-interval of the reference: chosen so that the
# reference's own Richardson error passes the e_ref ≤ 1e-3·allowance precondition)
CASES = {
    "M1-node-mission": (M1, False, 24),
    "M2-near-ceiling-climb": (M2, False, 32),
    "M3-near-stall-constant-cl": (M3, False, 24),
    "M4-electric-tropopause": (M4, True, 32),
    "M5-fixed-mode": (M5, False, 24),
}


_R1 = pytest.mark.xfail(
    strict=True,
    reason="defect R1: in max_range mode the fuel/time/energy numerical_error is |mid − fine| "
    "only; the cruise-distance root error common to all study levels (bounded for range by the "
    "+1e-4 m bracket) is not propagated, so the true error exceeds the estimate (fuel_used "
    "estimate is exactly 0.0 on the node's own test mission)",
)
_R2 = pytest.mark.xfail(
    strict=True,
    reason="defect R2: the convergence check has no rounding floor; on the node's own test "
    "mission energy_used differences of 4.8e-7 J then 1.9e-6 J (≈ 1e-15 relative) raise a "
    "spurious 'tolerance study not converging' warning",
)
_FAILS_R1 = {
    (c, q)
    for c in ("M1-node-mission", "M2-near-ceiling-climb", "M3-near-stall-constant-cl")
    for q in ("fuel_used", "time", "energy_used")
}


@functools.cache
def _case(name: str) -> dict[str, Any]:
    mission, electric, n_steps = CASES[name]
    rep, ac = _run(mission, electric)
    out = rep.records["mission"].outputs
    rac = _ref_aircraft(rep, ac)
    d = ac.model_dump(mode="json")
    tanks = d["propulsion"]["energy"].get("fuel_tanks", {})
    fuel = sum(t["usable_volume"] * t["density"] for t in tanks.values()) if tanks else None
    bats = d["propulsion"]["energy"].get("batteries", {})
    energy = (
        sum(b["energy"] * b.get("usable_fraction", 1.0) for b in bats.values()) if bats else None
    )
    runs = []
    for n in (n_steps, 2 * n_steps):  # two mesh resolutions: empirical reference error
        ref.N = n
        runs.append(_fly_ref(mission, rac, d["mass"]["max_takeoff_mass"], fuel, energy))
    e_ref = {q: abs(getattr(runs[0], q) - getattr(runs[1], q)) for q in QTY}
    return {
        "name": name,
        "out": out,
        "ref": runs[1],
        "e_ref": e_ref,
        "warnings": rep.records["mission"].warnings,
    }


@pytest.mark.parametrize("name", list(CASES))
def test_reference_segments_match_node_segment_structure(name: str) -> None:
    case = _case(name)
    # Sanity guard of the comparison itself (not a claim check): same segment count and
    # per-segment distance within 1e-5 relative, which only rules out comparing different
    # missions. Recorded deviation: the guard was first written at 1e-6 and was widened after
    # M4 showed a 2.0e-6 per-segment difference (the node's middle-level climb error across
    # the tropopause, 0.62 m on 3.0e5 m), which is a real numerical error, not a mismatch.
    segs, rsegs = case["out"]["segments"], case["ref"].segments
    assert len(segs) == len(rsegs)
    for s, r in zip(segs, rsegs, strict=True):
        assert s["distance"] == pytest.approx(float(r.dist), rel=1e-5, abs=1e-6)


@pytest.mark.parametrize(
    "name", [pytest.param(n, marks=_R2) if n == "M1-node-mission" else n for n in CASES]
)
def test_tolerance_study_converges_without_warning(name: str) -> None:
    case = _case(name)
    assert len(case["out"]["tolerance_study"]) == 3
    for q in QTY:
        assert case["out"][f"{q}_estimate"]["numerical_error"] is not None
    assert not any("not converging" in w for w in case["warnings"]), case["warnings"]


@pytest.mark.parametrize(
    "name,qty",
    [pytest.param(c, q, marks=_R1) if (c, q) in _FAILS_R1 else (c, q) for c in CASES for q in QTY],
)
def test_numerical_error_bounds_true_error(name: str, qty: str) -> None:
    case = _case(name)
    est = case["out"][f"{qty}_estimate"]
    x = est["value"]
    x_ref = float(getattr(case["ref"], qty))
    allowance = est["numerical_error"] + FLOOR * abs(x)
    e_ref = float(case["e_ref"][qty])
    assert e_ref <= 1e-3 * allowance, f"reference not accurate enough: {e_ref:.3g}"
    actual = abs(x - x_ref)
    assert actual <= allowance + e_ref, (
        f"{name} {qty}: |node − ref| = {actual:.3e} > estimate "
        f"{est['numerical_error']:.3e} + floor {FLOOR * abs(x):.3e}"
    )
