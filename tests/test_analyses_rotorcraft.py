"""Momentum-theory rotor relations: analytic limits and identities."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.analyses.propulsion.propeller import actuator_disk_ideal_power
from aeroforge.analyses.rotorcraft.momentum import (
    axial_climb_power,
    forward_flight_induced_power,
    hover_ideal_power,
    hover_induced_velocity,
    multirotor_hover_endurance,
    multirotor_hover_power,
)


def test_hover_closed_form() -> None:
    t, rho, a = 2000.0, 1.225, 10.0
    vh = math.sqrt(t / (2 * rho * a))
    assert hover_induced_velocity(t, rho, a) == pytest.approx(vh, rel=1e-15)
    assert hover_ideal_power(t, rho, a) == pytest.approx(t**1.5 / math.sqrt(2 * rho * a), rel=1e-14)


@given(t=st.floats(10, 1e5), vc=st.floats(0, 30), rho=st.floats(0.5, 1.3), a=st.floats(0.05, 100))
@settings(max_examples=200, deadline=None)
def test_climb_power_identities(t: float, vc: float, rho: float, a: float) -> None:
    # Axial climb = propeller in axial flow: must equal the actuator-disk ideal power (rel 1e-12).
    assert axial_climb_power(t, vc, rho, a, 1.0) == pytest.approx(
        actuator_disk_ideal_power(t, vc, rho, a), rel=1e-12
    )
    # V_c = 0 reduces to hover; FM divides power
    assert axial_climb_power(t, 0.0, rho, a, 0.7) == pytest.approx(
        hover_ideal_power(t, rho, a) / 0.7, rel=1e-13
    )


def test_forward_flight_limits() -> None:
    t, rho, a = 2000.0, 1.225, 10.0
    vh = hover_induced_velocity(t, rho, a)
    assert forward_flight_induced_power(t, 0.0, rho, a) == pytest.approx(t * vh, rel=1e-14)
    # high speed: v_i → v_h²/V (Glauert); at V = 50 v_h relative difference ~ (v_h/V)^4/4 ⇒ < 1e-7
    v = 50 * vh
    assert forward_flight_induced_power(t, v, rho, a) == pytest.approx(t * vh**2 / v, rel=1e-6)
    # v_i satisfies v_i = v_h² / sqrt(V² + v_i²) exactly (rel 1e-12)
    vi = forward_flight_induced_power(t, 7.0, rho, a) / t
    assert vi == pytest.approx(vh**2 / math.sqrt(49.0 + vi**2), rel=1e-12)
    with pytest.raises(ValueError):
        axial_climb_power(t, -1.0, rho, a, 0.7)


def test_multirotor_hover_endurance() -> None:
    # Hand calculation: 4 rotors, 20 kg, R = 0.3 m, FM 0.65, η 0.85.
    m, n, r, rho = 20.0, 4, 0.3, 1.225
    ti = m * 9.80665 / n
    p = n * ti**1.5 / math.sqrt(2 * rho * math.pi * r**2) / (0.65 * 0.85)
    assert multirotor_hover_power(m, n, r, rho, 0.65, 0.85) == pytest.approx(p, rel=1e-14)
    assert multirotor_hover_endurance(0.5 * 3.6e6, p) == pytest.approx(0.5 * 3.6e6 / p, rel=1e-15)
    # more rotors of the same size, same mass ⇒ lower disk loading ⇒ less power
    assert multirotor_hover_power(m, 8, r, rho, 0.65, 0.85) < p
