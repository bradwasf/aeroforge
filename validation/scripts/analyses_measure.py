"""Print the measured errors of the analyses verification checks (for the validation report).

Each case mirrors a test in tests/test_analyses_*.py (same inputs); the test holds the
tolerance, this script prints the actual error. Run:
``uv run python validation/scripts/analyses_measure.py``.
"""

from __future__ import annotations

import math

import numpy as np

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.field import constant_thrust_ground_roll, ground_roll
from aeroforge.analyses.fixed_wing.mission import Cruise, Loiter, fly_mission, solve_cruise_distance
from aeroforge.analyses.fixed_wing.performance import (
    PerformanceAircraft,
    breguet_endurance_jet,
    breguet_endurance_prop,
    breguet_range_prop,
    envelope_at,
    jet_range_constant_altitude_cl,
    optimal_cl,
)
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.propulsion.electric import electric_range_hepperle
from aeroforge.analyses.propulsion.models import (
    ConstantEfficiencyPropeller,
    ElectricPropulsion,
    PistonPropulsion,
    SimpleJet,
)

P = ParabolicPolar(0.028, 0.045)
S = 16.0


def rel(a: float, b: float) -> float:
    return abs(a / b - 1)


def main() -> None:
    rows: list[tuple[str, float, str]] = []
    pist = PistonPropulsion(120e3, 8.5e-8, ConstantEfficiencyPropeller(0.8))
    ac = PerformanceAircraft(S, P, 1.6, pist)
    r = fly_mission(ac, [Cruise(800e3, 2500.0, 55.0, schedule="constant_cl")], 1150.0)
    cl = 1150 * G0 / (0.5 * isa(2500).density * 55**2 * S)
    rows.append(
        (
            "Breguet prop range vs integrated cruise",
            rel(
                breguet_range_prop(0.8, 8.5e-8, cl / float(P.cd(cl)), 1150, r.segments[0].mass_end),
                800e3,
            ),
            "1e-8",
        )
    )
    jet = PerformanceAircraft(S, P, 1.6, SimpleJet(20e3, 1.8e-5, lapse=lambda v, h: 1.0))
    r = fly_mission(jet, [Cruise(1200e3, 6000.0, 110.0, schedule="constant_cl")], 1150.0)
    rho = isa(6000).density
    cl = 1150 * G0 / (0.5 * rho * 110**2 * S)
    rows.append(
        (
            "Jet const-alt/const-CL range vs integration",
            rel(
                jet_range_constant_altitude_cl(
                    rho, S, cl, float(P.cd(cl)), 1.8e-5, 1150, r.segments[0].mass_end
                ),
                1200e3,
            ),
            "1e-8",
        )
    )
    r = fly_mission(ac, [Loiter(5 * 3600.0, 1000.0, 40.0, schedule="constant_cl")], 1150.0)
    rho = isa(1000).density
    cl = 1150 * G0 / (0.5 * rho * 40**2 * S)
    rows.append(
        (
            "Prop endurance closed form vs loiter integration",
            rel(
                breguet_endurance_prop(
                    0.8, 8.5e-8, cl, float(P.cd(cl)), rho, S, 1150, r.segments[0].mass_end
                ),
                5 * 3600.0,
            ),
            "1e-8",
        )
    )
    r = fly_mission(jet, [Loiter(2 * 3600.0, 1000.0, 40.0, schedule="constant_cl")], 1150.0)
    rows.append(
        (
            "Jet endurance closed form vs loiter integration",
            rel(
                breguet_endurance_jet(1.8e-5, cl / float(P.cd(cl)), 1150, r.segments[0].mass_end),
                2 * 3600.0,
            ),
            "1e-8",
        )
    )
    el = PerformanceAircraft(
        S, P, 1.6, ElectricPropulsion(80e3, 0.92, ConstantEfficiencyPropeller(0.8))
    )
    r = solve_cruise_distance(el, [Cruise(1.0, 1000.0, 50.0)], 1100.0, energy_available=150 * 3.6e6)
    cl = 1100 * G0 / (0.5 * isa(1000).density * 50**2 * S)
    rows.append(
        (
            "Electric range (Hepperle eq. 8) vs integration + root find",
            rel(
                r.range,
                electric_range_hepperle(150 * 3.6e6, 0.8 * 0.92, cl / float(P.cd(cl)), 1100),
            ),
            "2e-5",
        )
    )
    rows.append(
        (
            "C_L at max L/D vs sqrt(CD0/K)",
            rel(optimal_cl(P, "max_ld"), math.sqrt(P.cd0 / P.k)),
            "1e-6",
        )
    )
    rows.append(
        (
            "C_L at min power vs sqrt(3 CD0/K)",
            rel(optimal_cl(P, "min_power"), math.sqrt(3 * P.cd0 / P.k)),
            "1e-6",
        )
    )
    rows.append(
        (
            "C_L at jet range optimum vs sqrt(CD0/(3K))",
            rel(optimal_cl(P, "jet_range"), math.sqrt(P.cd0 / (3 * P.k))),
            "1e-6",
        )
    )
    pt = envelope_at(ac, 1100.0, 2000.0, 90.0)
    rho = isa(2000).density
    rows.append(
        (
            "Envelope min-power speed vs K CL² = 3 CD0",
            rel(pt.v_min_power, math.sqrt(2 * 1100 * G0 / (rho * S * math.sqrt(3 * P.cd0 / P.k)))),
            "1e-6",
        )
    )
    kw = dict(mass=1100.0, wing_area=S, rho=1.225, cl_ground=0.4, cd_ground=0.05, mu=0.03)
    g = ground_roll(**kw, v_start=0.0, v_end=30.0, thrust=lambda v: 3000.0)
    rows.append(
        (
            "Ground roll quadrature vs closed form",
            rel(g.distance, constant_thrust_ground_roll(**kw, v_liftoff=30.0, thrust=3000.0)),
            "1e-9",
        )
    )
    print("| check | measured relative error | test tolerance |")
    print("|---|---|---|")
    for name, err, tol in rows:
        print(f"| {name} | {err:.2e} | {tol} |")
    tolerance_studies()


def tolerance_studies() -> None:
    """Mission tolerance study (node levels) and sizing design-point error (fix of D2, D8).

    Mirrors tests/test_analyses_fixes.py: the mission is climb + max-range cruise + reserve
    loiter on 100 kg of fuel; the reference is one level tighter than the node's finest.
    """
    from aeroforge.analyses.fixed_wing import mission as ms
    from aeroforge.analyses.fixed_wing.sizing import Cruise as CruiseC
    from aeroforge.analyses.fixed_wing.sizing import Propulsion, Stall, constraint_analysis
    from aeroforge.analyses.nodes.performance import (
        _ROUND_FLOOR_ULPS,
        _STUDY_LEVELS,
        cruise_root_terms,
    )

    ac = PerformanceAircraft(
        S, P, 1.6, PistonPropulsion(120e3, 8.5e-8, ConstantEfficiencyPropeller(0.8))
    )
    segs = [
        ms.Climb(2500.0, 40.0),
        ms.Cruise(0.0, 2500.0, 55.0),
        ms.Loiter(1800.0, 2500.0, 35.0, reserve=True),
    ]

    def solve(rtol: float, xtol: float) -> ms.MissionResult:
        return solve_cruise_distance(ac, segs, 1150.0, fuel_available=100.0, rtol=rtol, xtol=xtol)

    runs = [solve(*lv) for lv in _STUDY_LEVELS]
    ref_run = solve(1e-13, 1e-6)
    r = [x.range for x in runs]
    ref = ref_run.range
    print()
    print("| level (rtol, xtol m) | range m | |Δ| to previous level m |")
    print("|---|---|---|")
    for k, ((rt, xt), x) in enumerate(zip(_STUDY_LEVELS, r, strict=True)):
        d = "—" if k == 0 else f"{abs(x - r[k - 1]):.3e}"
        print(f"| ({rt:.0e}, {xt:g}) | {x:.6f} | {d} |")
    print(f"| reference (1e-13, 1e-06) | {ref:.6f} | |R_mid − R_ref| = {abs(r[1] - ref):.3e} |")
    # the node's error formula (defects R1, R2): |mid − fine| + root term + rounding floor
    roots, _h = cruise_root_terms(
        ac, segs, 1150.0, runs[2], 1, xtol=_STUDY_LEVELS[2][1], rtol=_STUDY_LEVELS[2][0]
    )
    print("\n| quantity | estimate | |mid − reference| |")
    print("|---|---|---|")
    for q, unit in (("range", "m"), ("fuel_used", "kg"), ("time", "s")):
        vals = [getattr(x, q) for x in runs]
        floor = _ROUND_FLOOR_ULPS * float(np.finfo(float).eps) * max(abs(v) for v in vals)
        err = abs(vals[1] - vals[2]) + roots[q] + floor
        print(f"| {q} ({unit}) | {err:.3e} | {abs(vals[1] - getattr(ref_run, q)):.3e} |")

    rho0 = isa(0.0).density
    q = 0.5 * rho0 * 80.0**2
    res = constraint_analysis(
        [CruiseC(80.0, 0.0, ParabolicPolar(0.03, 0.05)), Stall(60.0, 2.0, name="stall")],
        Propulsion("jet"),
        [300 + (6000 - 300) * i / 59 for i in range(60)],
    )
    dp = res.design_point
    assert dp is not None
    ws_star, l_star = q * math.sqrt(0.03 / 0.05), 2 * math.sqrt(0.03 * 0.05)
    print()
    print("| design point (cruise-only, analytic optimum) | actual error | estimated error |")
    print("|---|---|---|")
    print(
        f"| W/S ({res.design_point_kind}) | {abs(dp['wing_loading'] - ws_star):.3e} Pa | "
        f"{dp['wing_loading_error']:.3e} Pa |"
    )
    print(f"| T/W | {abs(dp['loading'] - l_star):.3e} | {dp['loading_error']:.3e} |")


if __name__ == "__main__":
    main()
