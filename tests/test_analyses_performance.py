"""Verification of drag polar, point performance, closed forms vs mission integration, fields."""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.field import (
    constant_thrust_ground_roll,
    ground_roll,
    landing_distance_torenbeek,
    takeoff_distance_torenbeek,
)
from aeroforge.analyses.fixed_wing.mission import (
    Climb,
    Cruise,
    Descent,
    Landing,
    Loiter,
    TakeoffRoll,
    fly_mission,
    payload_range,
    solve_cruise_distance,
)
from aeroforge.analyses.fixed_wing.performance import (
    PerformanceAircraft,
    breguet_endurance_jet,
    breguet_endurance_prop,
    breguet_range_prop,
    envelope_at,
    flight_envelope,
    glide_performance,
    jet_range_constant_altitude_cl,
    optimal_cl,
)
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar, fit_parabolic_polar
from aeroforge.analyses.propulsion.electric import electric_range_hepperle
from aeroforge.analyses.propulsion.models import (
    ActuatorDiskPropeller,
    ConstantEfficiencyPropeller,
    ElectricPropulsion,
    PistonPropulsion,
    SimpleJet,
)

POLAR = ParabolicPolar(cd0=0.028, k=0.045)
S = 16.0


def piston(eta: float = 0.8, bsfc: float = 8.5e-8) -> PistonPropulsion:
    return PistonPropulsion(
        sea_level_power=120e3, bsfc=bsfc, propeller=ConstantEfficiencyPropeller(eta)
    )


# ---------------------------------------------------------------- polar


def test_polar_fit_recovers_exact_parabola() -> None:
    # Noise-free data from a known offset polar: lstsq must recover it to round-off (1e-10).
    cl = np.linspace(-0.2, 1.2, 15)
    cd = 0.025 + 0.05 * (cl - 0.15) ** 2
    p = fit_parabolic_polar(cl, cd)
    assert (p.cd0, p.k, p.cl_min_drag) == pytest.approx((0.025, 0.05, 0.15), rel=1e-10)
    assert p.rms_residual < 1e-14
    ps = fit_parabolic_polar(cl, 0.025 + 0.05 * cl**2, symmetric=True)
    assert (ps.cd0, ps.k) == pytest.approx((0.025, 0.05), rel=1e-10)


def test_polar_fit_flags_non_parabolic_data() -> None:
    cl = np.linspace(0, 1.4, 15)
    cd = 0.025 + 0.05 * cl**2 + 0.2 * np.maximum(cl - 1.1, 0) ** 2 * 10
    assert fit_parabolic_polar(cl, cd).warnings


# ---------------------------------------------------------------- optima (analytic)


def test_optimal_cl_analytic_relations() -> None:
    # Symmetric polar: max L/D at K CL² = CD0; min power at K CL² = 3 CD0;
    # jet range (max √CL/CD) at 3 K CL² = CD0. Bounded minimisation of a flat optimum is
    # accurate to ~sqrt(eps)·scale in CL ⇒ tolerance 1e-6 relative.
    cd0, k = POLAR.cd0, POLAR.k
    assert optimal_cl(POLAR, "max_ld") == pytest.approx(math.sqrt(cd0 / k), rel=1e-6)
    assert optimal_cl(POLAR, "min_power") == pytest.approx(math.sqrt(3 * cd0 / k), rel=1e-6)
    assert optimal_cl(POLAR, "jet_range") == pytest.approx(math.sqrt(cd0 / (3 * k)), rel=1e-6)
    assert POLAR.max_lift_to_drag == pytest.approx(1 / (2 * math.sqrt(cd0 * k)), rel=1e-14)


def test_power_required_minimum_where_induced_is_three_cd0() -> None:
    # Envelope's minimum-power speed must equal V at K CL² = 3 CD0 (analytic). The search uses
    # a 200-point grid then bounded refinement (xatol 1e-10·V_upper) ⇒ 1e-6 relative on V.
    ac = PerformanceAircraft(S, POLAR, 1.6, piston())
    m, h = 1100.0, 2000.0
    pt = envelope_at(ac, m, h, v_upper=90.0)
    rho = isa(h).density
    cl_mp = math.sqrt(3 * POLAR.cd0 / POLAR.k)
    cl_md = math.sqrt(POLAR.cd0 / POLAR.k)
    v_mp = math.sqrt(2 * m * G0 / (rho * S * cl_mp))
    v_md = math.sqrt(2 * m * G0 / (rho * S * cl_md))
    assert pt.v_min_power == pytest.approx(v_mp, rel=1e-6)
    assert pt.v_max_ld == pytest.approx(v_md, rel=1e-6)


def test_vy_for_constant_power_prop_equals_min_power_speed() -> None:
    # With T = ηP/V (constant power), excess power ηP − DV is maximal at the min-power speed.
    ac = PerformanceAircraft(S, POLAR, 1.6, piston())
    pt = envelope_at(ac, 1100.0, 0.0, v_upper=95.0)
    assert pt.v_y == pytest.approx(pt.v_min_power, rel=1e-6)
    # V_max: η P_avail = D V at V_max (root, xtol 1e-10)
    d = ac.drag(1100.0, pt.v_max, 0.0)
    assert d * pt.v_max == pytest.approx(0.8 * 120e3, rel=1e-8)


def test_ceilings_ordering_and_definition() -> None:
    ac = PerformanceAircraft(S, POLAR, 1.6, piston())
    env = flight_envelope(ac, 1100.0, [0.0, 2000.0], v_upper=95.0)
    assert 0 < env["service_ceiling"] < env["absolute_ceiling"]
    # At the absolute ceiling the best rate of climb is ~0 (bisection xtol 0.1 m ⇒ |RC| tiny).
    top = envelope_at(ac, 1100.0, env["absolute_ceiling"], v_upper=95.0)
    assert abs(top.max_rate_of_climb) < 2e-3


def test_glide_analytic() -> None:
    g = glide_performance(POLAR, S, 1000.0, 0.0)
    assert g["best_glide_ratio"] == pytest.approx(POLAR.max_lift_to_drag, rel=1e-10)
    # min sink: w = V CD/CL at CL = sqrt(3 CD0/K); analytic value
    cl = math.sqrt(3 * POLAR.cd0 / POLAR.k)
    v = math.sqrt(2 * 1000 * G0 / (isa(0).density * S * cl))
    assert g["min_sink_rate"] == pytest.approx(v * (POLAR.cd0 + POLAR.k * cl**2) / cl, rel=1e-10)


# ---------------------------------------------------------------- closed forms vs integration
# DOP853 with rtol 1e-10 on smooth exponential/power-law solutions: global relative error
# well below 1e-9, so 1e-8 relative is the agreed tolerance (set before running).
RTOL_MISSION = 1e-8


def test_breguet_prop_range_matches_constant_cl_cruise_integration() -> None:
    eta, bsfc = 0.8, 8.5e-8
    ac = PerformanceAircraft(S, POLAR, 1.6, piston(eta, bsfc))
    m0, h, v0 = 1150.0, 2500.0, 55.0
    res = fly_mission(ac, [Cruise(800e3, h, v0, schedule="constant_cl")], m0)
    m1 = res.segments[0].mass_end
    cl = m0 * G0 / (0.5 * isa(h).density * v0**2 * S)
    ld = cl / float(POLAR.cd(cl))
    assert breguet_range_prop(eta, bsfc, ld, m0, m1) == pytest.approx(800e3, rel=RTOL_MISSION)


def test_jet_range_constant_altitude_cl_matches_integration() -> None:
    jet = SimpleJet(20e3, 1.8e-5, lapse=lambda v, h: 1.0)
    ac = PerformanceAircraft(S, POLAR, 1.6, jet)
    m0, h, v0 = 1150.0, 6000.0, 110.0
    res = fly_mission(ac, [Cruise(1200e3, h, v0, schedule="constant_cl")], m0)
    m1 = res.segments[0].mass_end
    rho = isa(h).density
    cl = m0 * G0 / (0.5 * rho * v0**2 * S)
    r = jet_range_constant_altitude_cl(rho, S, cl, float(POLAR.cd(cl)), 1.8e-5, m0, m1)
    assert r == pytest.approx(1200e3, rel=RTOL_MISSION)


def test_endurance_closed_forms_match_loiter_integration() -> None:
    eta, bsfc, h, v0, m0 = 0.8, 8.5e-8, 1000.0, 40.0, 1150.0
    ac = PerformanceAircraft(S, POLAR, 1.6, piston(eta, bsfc))
    res = fly_mission(ac, [Loiter(5 * 3600.0, h, v0, schedule="constant_cl")], m0)
    m1 = res.segments[0].mass_end
    rho = isa(h).density
    cl = m0 * G0 / (0.5 * rho * v0**2 * S)
    e = breguet_endurance_prop(eta, bsfc, cl, float(POLAR.cd(cl)), rho, S, m0, m1)
    assert e == pytest.approx(5 * 3600.0, rel=RTOL_MISSION)
    jet = PerformanceAircraft(S, POLAR, 1.6, SimpleJet(20e3, 1.8e-5, lapse=lambda v, h: 1.0))
    resj = fly_mission(jet, [Loiter(2 * 3600.0, h, v0, schedule="constant_cl")], m0)
    ej = breguet_endurance_jet(1.8e-5, cl / float(POLAR.cd(cl)), m0, resj.segments[0].mass_end)
    assert ej == pytest.approx(2 * 3600.0, rel=RTOL_MISSION)


def test_electric_range_matches_hepperle() -> None:
    eta_p, eta_m = 0.8, 0.92
    el = ElectricPropulsion(80e3, eta_m, ConstantEfficiencyPropeller(eta_p))
    ac = PerformanceAircraft(S, POLAR, 1.6, el)
    m, h, v = 1100.0, 1000.0, 50.0
    usable = 150 * 3.6e6  # 150 kWh
    res = solve_cruise_distance(ac, [Cruise(1.0, h, v)], m, energy_available=usable)
    cl = m * G0 / (0.5 * isa(h).density * v**2 * S)
    r = electric_range_hepperle(usable, eta_p * eta_m, cl / float(POLAR.cd(cl)), m)
    # brentq xtol 1 m on ~1e5 m plus integration error ⇒ 2e-5 relative bound.
    assert res.range == pytest.approx(r, rel=2e-5)


def test_mission_conservation_and_monotonicity() -> None:
    prop = ActuatorDiskPropeller(diameter=1.9, k_loss=0.85, rotation_speed=270.0)
    ac = PerformanceAircraft(S, POLAR, 1.6, PistonPropulsion(120e3, 8.5e-8, prop))
    segs = [
        TakeoffRoll(cl_ground=0.4, cl_max=1.9),
        Climb(2500.0, 40.0),
        Cruise(300e3, 2500.0, 55.0),
        Descent(300.0, 50.0, math.radians(-3)),
        Loiter(45 * 60.0, 300.0, 35.0, name="reserve", reserve=True),
        Landing(),
    ]
    r = fly_mission(ac, segs, 1150.0, fuel_available=150.0)
    # mass conservation: start − end = Σ fuel (rel 1e-12)
    assert sum(s.fuel for s in r.segments) == pytest.approx(
        1150.0 - r.segments[-1].mass_end, rel=1e-12
    )
    for a, b in zip(r.segments, r.segments[1:], strict=False):
        assert b.mass_start == a.mass_end
    assert r.feasible
    # more payload (higher takeoff mass, same fuel) ⇒ shorter range
    ranges = [
        solve_cruise_distance(ac, segs, tom, fuel_available=150.0).range
        for tom in (1050.0, 1150.0, 1250.0)
    ]
    assert ranges[0] > ranges[1] > ranges[2] > 0


def test_payload_range_corner_points() -> None:
    ac = PerformanceAircraft(S, POLAR, 1.6, piston())
    segs = [
        Climb(2500.0, 40.0),
        Cruise(1.0, 2500.0, 55.0),
        Loiter(1800.0, 2500.0, 40.0, reserve=True),
    ]
    pts = payload_range(
        ac,
        segs,
        operating_empty_mass=750.0,
        max_payload=320.0,
        max_fuel=180.0,
        max_takeoff_mass=1200.0,
    )
    pays = [p["payload"] for p in pts]
    rngs = [p["range"] for p in pts]
    assert pays == [320.0, 320.0, 270.0, 0.0]
    assert rngs[0] == 0 < rngs[1] < rngs[2] < rngs[3]


# ---------------------------------------------------------------- field lengths


def test_ground_roll_matches_closed_form() -> None:
    # quad epsrel 1e-12 ⇒ 1e-9 relative is safe.
    kw = dict(mass=1100.0, wing_area=S, rho=1.225, cl_ground=0.4, cd_ground=0.05, mu=0.03)
    gr = ground_roll(**kw, v_start=0.0, v_end=30.0, thrust=lambda v: 3000.0)
    cf = constant_thrust_ground_roll(**kw, v_liftoff=30.0, thrust=3000.0)
    assert gr.distance == pytest.approx(cf, rel=1e-9)
    # no aero, no friction: s = V²/(2a), t = V/a
    gr0 = ground_roll(
        mass=1000.0,
        wing_area=S,
        rho=1.225,
        cl_ground=0,
        cd_ground=0,
        mu=0,
        v_start=0,
        v_end=30,
        thrust=lambda v: 2000.0,
    )
    assert (gr0.distance, gr0.time) == pytest.approx((900 / 4, 15.0), rel=1e-12)


@pytest.mark.oracle
def test_torenbeek_air_segments_match_aerosandbox() -> None:
    fl = pytest.importorskip("aerosandbox.library.field_lengths")
    asb = pytest.importorskip("aerosandbox")
    m, t, ld, clmax, s = 1100.0, 0.5 * 1100 * 9.81, 10.0, 1.8, S
    ref = fl.field_length_analysis_torenbeek(
        design_mass_TOGW=m,
        thrust_at_liftoff=t,
        lift_over_drag_climb=ld,
        CL_max=clmax,
        s_ref=s,
        n_engines=1,
        atmosphere=asb.Atmosphere(0.0, method="isa"),
    )
    vs = float(ref["V_stall"])
    to = takeoff_distance_torenbeek(
        v_stall=vs,
        thrust_to_weight=0.5,
        lift_to_drag_climb=ld,
        ground_roll_fn=lambda v: ground_roll(
            mass=1,
            wing_area=1,
            rho=1,
            cl_ground=0,
            cd_ground=0,
            mu=0,
            v_start=0,
            v_end=v,
            thrust=lambda _v: 1.0,
        ),
        g=9.81,
    )
    # AeroSandbox's smooth max differs from the hard max by ≤ ln(1+e^-12.4)/100 ≈ 4e-8 on the
    # V_LOF ratio here (γ = 0.4) ⇒ tolerance 1e-6 relative.
    assert to["v_liftoff"] == pytest.approx(float(ref["V_liftoff"]), rel=1e-6)
    assert to["airborne_distance"] == pytest.approx(
        float(ref["takeoff_airborne_distance"]), rel=1e-6
    )
    ld_ = landing_distance_torenbeek(v_stall=vs, g=9.81)
    assert ld_["airborne_distance"] == pytest.approx(
        float(ref["landing_airborne_distance"]), rel=1e-6
    )
    assert ld_["ground_roll"] == pytest.approx(float(ref["landing_ground_roll_distance"]), rel=1e-6)
