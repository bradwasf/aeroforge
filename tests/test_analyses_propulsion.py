"""Verification of propulsion models: atmosphere stand-in, momentum theory, maps, lapse, tables."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.analyses._atmosphere import isa, sigma
from aeroforge.analyses.propulsion.electric import (
    battery_endurance,
    electric_endurance_constant_ld,
    electric_power_draw,
    electric_range_hepperle,
)
from aeroforge.analyses.propulsion.models import (
    ActuatorDiskPropeller,
    ConstantEfficiencyPropeller,
    ElectricPropulsion,
    PistonPropulsion,
)
from aeroforge.analyses.propulsion.piston import gagg_ferrar_power_ratio, piston_available_power
from aeroforge.analyses.propulsion.propeller import (
    PropellerMap,
    actuator_disk_ideal_efficiency,
    actuator_disk_ideal_power,
    actuator_disk_static_thrust,
    actuator_disk_thrust_from_power,
)
from aeroforge.analyses.propulsion.table import (
    build_engine_entry,
    build_propulsion_table,
    validate_propulsion_table,
)

# ---------------------------------------------------------------- atmosphere stand-in


def test_isa_sea_level_defining_values() -> None:
    # Exact US1976 sea-level values; ρ0 = p0 M0/(R* T0) evaluated by hand from the constants.
    s = isa(0.0)
    assert s.temperature == 288.15
    assert s.pressure == 101325.0
    rho0 = 101325.0 * 0.0289644 / (8.31432 * 288.15)
    assert s.density == pytest.approx(rho0, rel=1e-15)
    assert sigma([0.0])[0] == pytest.approx(1.0, rel=1e-15)


def test_isa_tropopause_temperature() -> None:
    # H = 11 km geopotential ⇒ z = r0 H/(r0 − H); T must be exactly 216.65 K (to fp rounding).
    r0 = 6_356_766.0
    z = r0 * 11_000.0 / (r0 - 11_000.0)
    assert isa(z).temperature == pytest.approx(216.65, abs=1e-9)


def test_isa_domain() -> None:
    with pytest.raises(ValueError):
        isa(40_000.0)


@pytest.mark.oracle
@pytest.mark.parametrize("h_geopotential", [0.0, 1500.0, 5000.0, 11_000.0, 15_000.0, 25_000.0])
def test_isa_matches_aerosandbox(h_geopotential: float) -> None:
    asb = pytest.importorskip("aerosandbox")
    # Same US1976 constants in both; AeroSandbox takes geopotential altitude. Tolerance 1e-10
    # relative: differences are only floating-point ordering (base T as °C + 273.15).
    r0 = 6_356_766.0
    z = r0 * h_geopotential / (r0 - h_geopotential)
    a = asb.Atmosphere(altitude=h_geopotential, method="isa")
    s = isa(z)
    assert s.pressure == pytest.approx(float(a.pressure()), rel=1e-10)
    assert s.temperature == pytest.approx(float(a.temperature()), rel=1e-10)
    assert s.density == pytest.approx(float(a.density()), rel=1e-10)


# ---------------------------------------------------------------- momentum theory


def test_actuator_disk_efficiency_limits() -> None:
    # η_i → 1 as T → 0; η_i = 0 at V = 0; closed form at T/(qA) = 3: η = 2/(1+2) = 2/3.
    assert actuator_disk_ideal_efficiency(1e-12, 50.0, 1.2, 2.0) == pytest.approx(1.0, abs=1e-12)
    assert actuator_disk_ideal_efficiency(1000.0, 0.0, 1.2, 2.0) == 0.0
    q = 0.5 * 1.2 * 30.0**2
    t = 3 * q * 2.0
    assert actuator_disk_ideal_efficiency(t, 30.0, 1.2, 2.0) == pytest.approx(2 / 3, rel=1e-14)


@given(
    t=st.floats(1.0, 1e5), v=st.floats(1.0, 150.0), rho=st.floats(0.3, 1.3), a=st.floats(0.1, 20.0)
)
@settings(max_examples=200, deadline=None)
def test_actuator_disk_properties(t: float, v: float, rho: float, a: float) -> None:
    eta = actuator_disk_ideal_efficiency(t, v, rho, a)
    assert 0 < eta < 1
    # η = TV/P_i identity (rel 1e-12: a few roundings)
    assert eta == pytest.approx(t * v / actuator_disk_ideal_power(t, v, rho, a), rel=1e-12)
    # more thrust on the same disk ⇒ lower ideal efficiency
    assert actuator_disk_ideal_efficiency(1.1 * t, v, rho, a) < eta
    # power→thrust inversion round trip; brentq xtol 1e-12·T_static ⇒ rel 1e-9 is generous
    p = actuator_disk_ideal_power(t, v, rho, a) / 0.85
    assert actuator_disk_thrust_from_power(p, v, rho, a, 0.85) == pytest.approx(t, rel=1e-9)


def test_static_thrust_closed_form() -> None:
    # Hover momentum theory: P = T^{3/2}/sqrt(2ρA) ⇒ T = (P sqrt(2ρA))^{2/3}.
    p, rho, a = 100e3, 1.225, 3.0
    t = actuator_disk_static_thrust(p, rho, a, 1.0)
    assert t**1.5 / math.sqrt(2 * rho * a) == pytest.approx(p, rel=1e-13)
    assert actuator_disk_ideal_power(t, 0.0, rho, a) == pytest.approx(p, rel=1e-13)


@pytest.mark.oracle
@pytest.mark.parametrize("t,v", [(500.0, 20.0), (2000.0, 60.0), (100.0, 80.0)])
def test_propeller_power_matches_aerosandbox(t: float, v: float) -> None:
    lib = pytest.importorskip("aerosandbox.library.propulsion_propeller")
    # Identical momentum-theory expression ⇒ rel 1e-12.
    p_asb = lib.propeller_shaft_power_from_thrust(
        t, 1.8, v, 1.1, propeller_coefficient_of_performance=0.8
    )
    assert actuator_disk_ideal_power(t, v, 1.1, 1.8) / 0.8 == pytest.approx(float(p_asb), rel=1e-12)


def test_propeller_map_identities() -> None:
    pm = PropellerMap(
        1.9,
        [0.0, 0.4, 0.8, 1.0],
        [0.12, 0.10, 0.05, 0.01],
        [0.06, 0.058, 0.045, 0.02],
        source="synthetic test map",
    )
    n = 40.0
    perf = pm.performance(0.5 * n * 1.9, 1.225, n)
    ct, cp = pm.coefficients(0.5)
    assert perf["advance_ratio"] == pytest.approx(0.5, rel=1e-15)
    assert perf["thrust"] == pytest.approx(ct * 1.225 * n**2 * 1.9**4, rel=1e-14)
    assert perf["efficiency"] == pytest.approx(0.5 * ct / cp, rel=1e-14)
    assert perf["torque"] * 2 * math.pi * n == pytest.approx(perf["power"], rel=1e-14)
    n2 = pm.rev_per_s_for_power(perf["power"], 0.5 * n * 1.9, 1.225, n_max=60.0)
    assert n2 == pytest.approx(n, rel=1e-9)  # brentq xtol 1e-12·n_hi
    with pytest.raises(ValueError):
        pm.coefficients(1.2)  # no extrapolation


# ---------------------------------------------------------------- piston / electric


def test_gagg_ferrar_points() -> None:
    # (σ − 0.117)/0.883: σ = 1 → 1 exactly; σ = 0.117 → 0; linear in σ.
    assert gagg_ferrar_power_ratio(1.0) == pytest.approx(1.0, rel=1e-15)
    assert gagg_ferrar_power_ratio(0.117) == 0.0
    assert gagg_ferrar_power_ratio(0.5) == pytest.approx((0.5 - 0.117) / 0.883, rel=1e-15)
    assert gagg_ferrar_power_ratio(0.05) == 0.0  # clamped
    p = [piston_available_power(150e3, h) for h in (0, 2000, 4000, 8000)]
    assert p[0] == pytest.approx(150e3, rel=1e-14)
    assert all(a > b for a, b in itertools.pairwise(p))


def test_electric_relations() -> None:
    assert electric_power_draw(90e3, 0.9, 0.95) == pytest.approx(90e3 / 0.855, rel=1e-15)
    assert battery_endurance(3.6e8, 1e5, 0.8) == pytest.approx(2880.0, rel=1e-15)
    # Hepperle (2012) eq. 8 with E = E* m_b: R = E* η (1/g)(L/D)(m_b/m)
    e_star, m_b, m, eta, ld = 200 * 3600.0, 300.0, 1000.0, 0.75, 15.0
    r = electric_range_hepperle(e_star * m_b, eta, ld, m)
    assert r == pytest.approx(e_star * eta / 9.80665 * ld * m_b / m, rel=1e-15)
    assert electric_endurance_constant_ld(e_star * m_b, eta, ld, m, 40.0) == pytest.approx(
        r / 40.0, rel=1e-15
    )


def test_propulsion_models_consistency() -> None:
    prop = ActuatorDiskPropeller(diameter=1.9, k_loss=0.85, rotation_speed=2700 * 2 * math.pi / 60)
    eng = PistonPropulsion(sea_level_power=120e3, bsfc=8.0e-8, propeller=prop)
    t = eng.thrust(0.7, 50.0, 1500.0)
    r = eng.rates_for_thrust(t, 50.0, 1500.0)
    # power for that thrust equals 0.7 × available power (inversion; brentq rel ~1e-12)
    assert r.shaft_power == pytest.approx(0.7 * piston_available_power(120e3, 1500.0), rel=1e-9)
    assert r.fuel_flow == pytest.approx(8.0e-8 * r.shaft_power, rel=1e-15)
    el = ElectricPropulsion(
        80e3, 0.92, ConstantEfficiencyPropeller(0.8), controller_efficiency=0.97
    )
    t = el.thrust(1.0, 40.0, 0.0)
    assert t == pytest.approx(0.8 * 80e3 / 40.0, rel=1e-15)
    re = el.rates_for_thrust(t, 40.0, 0.0)
    assert re.power_draw == pytest.approx(80e3 / (0.92 * 0.97), rel=1e-14)
    assert re.fuel_flow == 0.0


# ---------------------------------------------------------------- table contract


def test_propulsion_table_layout_and_contract() -> None:
    prop = ActuatorDiskPropeller(diameter=1.9, k_loss=0.85, rotation_speed=250.0)
    eng = PistonPropulsion(sea_level_power=120e3, bsfc=8.0e-8, propeller=prop)
    thr, vs, hs = [0.2, 0.6, 1.0], [0.0, 30.0, 60.0, 80.0], [0.0, 3000.0]
    e = build_engine_entry(
        "engine-1",
        eng,
        position_struct=[0.5, 0, 0.3],
        thrust_axis_struct=[-1, 0, 0],
        throttle=thr,
        airspeed=vs,
        altitude=hs,
    )
    table = build_propulsion_table([e], {"solver": "aeroforge.analyses", "notes": "test"})
    validate_propulsion_table(table)
    assert len(e["thrust"]) == 3 * 4 * 2
    # row-major (throttle, airspeed, altitude): index = (i·4 + j)·2 + k
    i, j, k = 1, 2, 1
    assert e["thrust"][(i * 4 + j) * 2 + k] == pytest.approx(
        eng.thrust(thr[i], vs[j], hs[k]), rel=1e-15
    )
    # monotonic in throttle at fixed V, h
    t = np.array(e["thrust"]).reshape(3, 4, 2)
    assert np.all(np.diff(t, axis=0) > 0)
    bad = dict(table)
    bad["engines"] = [dict(e, thrust=e["thrust"][:-1])]
    with pytest.raises(ValueError):
        validate_propulsion_table(bad)
