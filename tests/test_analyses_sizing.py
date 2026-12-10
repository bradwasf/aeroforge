"""Constraint analysis reproduces hand-derived values; design point and feasibility logic."""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.field import (
    constant_thrust_ground_roll,
    landing_distance_torenbeek,
)
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.fixed_wing.sizing import (
    ClimbGradient,
    ClimbRate,
    Cruise,
    Landing,
    Propulsion,
    Stall,
    SustainedTurn,
    Takeoff,
    constraint_analysis,
    feasibility_report,
    max_wing_loading,
    required_loading,
    service_ceiling,
)
from aeroforge.model.units import FPM, FT

POLAR = ParabolicPolar(cd0=0.03, k=0.05)
JET = Propulsion("jet")
PROP = Propulsion("prop", propeller_efficiency=0.8, disk_loading=600.0, k_loss=0.85)
RHO0 = 101325.0 * 0.0289644 / (8.31432 * 288.15)  # US1976 sea-level density by hand


def test_stall_limit_by_hand() -> None:
    # W/S = ½ρ V² CLmax / β = 0.5·ρ0·30²·1.6/0.95
    c = Stall(30.0, 1.6, weight_fraction=0.95)
    assert max_wing_loading(c) == pytest.approx(0.5 * RHO0 * 900 * 1.6 / 0.95, rel=1e-14)


def test_cruise_jet_by_hand() -> None:
    # T/W = (β/α)[q CD0/(β W/S) + K β W/S / q] at h = 0, V = 100, W/S = 2000, α = 0.8, β = 0.9.
    c = Cruise(100.0, 0.0, POLAR, lapse=0.8, weight_fraction=0.9)
    q = 0.5 * RHO0 * 100.0**2
    ws = 2000.0
    expected = (0.9 / 0.8) * (q * 0.03 / (0.9 * ws) + 0.05 * 0.9 * ws / q)
    assert required_loading(c, ws, JET)[0] == pytest.approx(expected, rel=1e-14)


def test_prop_loading_is_jet_loading_times_v_over_eta() -> None:
    c = SustainedTurn(2.0, 60.0, 1000.0, POLAR)
    tw = required_loading(c, 800.0, JET)[0]
    assert required_loading(c, 800.0, PROP)[0] == pytest.approx(tw * 60.0 / 0.8, rel=1e-14)
    # turn: CL = n W/S / q
    q = 0.5 * isa(1000.0).density * 3600
    assert tw == pytest.approx(q * 0.03 / 800 + 0.05 * 4 * 800 / q, rel=1e-14)


def test_climb_gradient_by_hand() -> None:
    # n = cos γ = sqrt(1 − G²); V = 1.2 V_S; T/W = G + q CD(CL)/(W/S) (α = 0.5 OEI twin)
    c = ClimbGradient(
        0.024, 0.0, POLAR, airspeed_over_v_stall=1.2, cl_max=1.6, operative_fraction=0.5
    )
    ws = 1500.0
    vs = math.sqrt(2 * ws / (RHO0 * 1.6))
    v = 1.2 * vs
    q = 0.5 * RHO0 * v * v
    cl = math.sqrt(1 - 0.024**2) * ws / q
    expected = (1 / 0.5) * (q * (0.03 + 0.05 * cl**2) / ws + 0.024)
    assert required_loading(c, ws, JET)[0] == pytest.approx(expected, rel=1e-13)


def test_best_rate_climb_prop_matches_min_power_speed() -> None:
    # Prop, constant η: P/W = (1/η)[V_v + ρ V³ CD0/(2 W/S) + 2 K (W/S)/(ρ V)] minimised at
    # V⁴ = 4 K (W/S)² / (3 ρ² CD0). Bounded minimisation ⇒ 1e-9 relative on the loading.
    ws, rate = 900.0, 4.0
    c = ClimbRate(rate, 0.0, POLAR, cl_max=1.5)
    v = (4 * 0.05 * ws**2 / (3 * RHO0**2 * 0.03)) ** 0.25
    expected = (rate + RHO0 * v**3 * 0.03 / (2 * ws) + 2 * 0.05 * ws / (RHO0 * v)) / 0.8
    assert required_loading(c, ws, PROP)[0] == pytest.approx(expected, rel=1e-9)
    sc = service_ceiling(3000.0, POLAR, cl_max=1.5)
    assert sc.rate == pytest.approx(100 * FPM, rel=1e-15)


def test_jet_takeoff_ground_roll_inverts_closed_form() -> None:
    # Required T/W from the constraint must reproduce the target ground roll in the closed form.
    c = Takeoff(
        450.0,
        cl_max=1.8,
        cl_ground=0.3,
        cd_ground=0.06,
        lift_to_drag_climb=8.0,
        metric="ground_roll",
        mu=0.03,
    )
    ws = 1800.0
    tw = required_loading(c, ws, JET)[0]
    vlof = 1.2 * math.sqrt(2 * ws / (RHO0 * 1.8))
    m_per_s = ws / G0  # mass per unit wing area
    s = constant_thrust_ground_roll(
        mass=m_per_s,
        wing_area=1.0,
        rho=RHO0,
        cl_ground=0.3,
        cd_ground=0.06,
        mu=0.03,
        v_liftoff=vlof,
        thrust=tw * ws,
    )
    assert s == pytest.approx(450.0, rel=1e-8)  # brentq xtol 1e-12 on log(T/W) + quad 1e-12


def test_prop_takeoff_monotonic_in_wing_loading() -> None:
    c = Takeoff(500.0, cl_max=1.8, cl_ground=0.4, cd_ground=0.05, lift_to_drag_climb=9.0)
    vals = [required_loading(c, ws, PROP)[0] for ws in (600.0, 900.0, 1200.0)]
    assert vals[0] < vals[1] < vals[2]


def test_landing_limit_by_hand() -> None:
    # Total = a V_s² + b V_s + c with
    # a = (k_A² − k_TD²)/(2g γ̄) + k_TD²/(2 a_b g),  b = t_i k_TD,  c = h_obs/γ̄;  solve quadratic.
    c = Landing(600.0, cl_max=2.0)
    gbar = 2 * math.tan(math.radians(3))
    a = (1.3**2 - 1.2**2) / (2 * G0 * gbar) + 1.2**2 / (2 * 0.37 * G0)
    b = 4.5 * 1.2
    cc = 35 * FT / gbar - 600.0
    vs = (-b + math.sqrt(b * b - 4 * a * cc)) / (2 * a)
    assert max_wing_loading(c) == pytest.approx(0.5 * RHO0 * vs**2 * 2.0, rel=1e-10)
    assert landing_distance_torenbeek(v_stall=vs)["total_distance"] == pytest.approx(
        600.0, rel=1e-12
    )


def test_design_point_unconstrained_minimum() -> None:
    # Only a cruise curve: minimum T/W = 2 sqrt(CD0 K) at W/S* = q sqrt(CD0/K) (analytic).
    # Stall limit set far above W/S*. Flat minimum ⇒ 1e-7 relative on the loading.
    q = 0.5 * RHO0 * 80.0**2
    ws_star = q * math.sqrt(0.03 / 0.05)
    cons = [Cruise(80.0, 0.0, POLAR), Stall(60.0, 2.0, name="stall")]
    r = constraint_analysis(cons, JET, np.linspace(300, 6000, 60))
    assert r.design_point is not None
    assert r.design_point["loading"] == pytest.approx(2 * math.sqrt(0.03 * 0.05), rel=1e-7)
    assert r.design_point["wing_loading"] == pytest.approx(ws_star, rel=2e-3)


def test_design_point_at_stall_limit_when_binding() -> None:
    q = 0.5 * RHO0 * 80.0**2
    ws_star = q * math.sqrt(0.03 / 0.05)
    stall = Stall(25.0, 1.5, name="stall", requirement_id="REQ-VS")
    ws_lim = max_wing_loading(stall)
    assert ws_lim < ws_star
    r = constraint_analysis(
        [Cruise(80.0, 0.0, POLAR, requirement_id="REQ-VC"), stall], JET, np.linspace(100, 3000, 80)
    )
    assert r.design_point is not None
    assert r.design_point["wing_loading"] == pytest.approx(ws_lim, rel=1e-12)
    rows = feasibility_report(
        r,
        [Cruise(80.0, 0.0, POLAR, requirement_id="REQ-VC"), stall],
        JET,
        wing_loading=ws_lim * 1.1,
        loading=0.5,
    )
    by_req = {row["requirement_id"]: row for row in rows}
    assert by_req["REQ-VS"]["satisfied"] is False  # 10 % over the stall limit
    assert by_req["REQ-VC"]["satisfied"] is True
    assert by_req["REQ-VS"]["margin"] == pytest.approx(-0.1, rel=1e-12)
