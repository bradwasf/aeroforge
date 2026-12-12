"""Multirotor analyses: verification checks A1–A5 of validation/reports/multirotor.md (tolerances
pre-registered there) plus input checks."""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor.allocation import (
    allocate,
    attainable_moment_set,
    effectiveness_matrix,
    moment_limits_at_thrust,
)
from aeroforge.analyses.multirotor.endurance import (
    battery_energy,
    derive_efficiency,
    electrical_power,
    endurance,
)
from aeroforge.analyses.multirotor.forward_flight import (
    RotorDrag,
    forward_flight,
    glauert_induced_velocity,
)
from aeroforge.analyses.multirotor.hover import hover
from aeroforge.analyses.multirotor.rotor_map import (
    MapRangeError,
    StaticRotorMap,
    figure_of_merit_propeller,
    figure_of_merit_rotorcraft,
    propeller_to_rotorcraft,
)

RHO = isa(0.0).density
MAPS = {"installed": cf.installed_rotor_map(), "uiuc1": cf.uiuc_rotor_map(1)}


# --- A1: figure of merit, both forms ----------------------------------------------------------
@pytest.mark.parametrize("kind", sorted(MAPS))
def test_a1_figure_of_merit_forms_agree(kind: str) -> None:
    rmap = MAPS[kind]
    for rpm in np.linspace(rmap.rpm_min, rmap.rpm_max, 7):
        ct, cp = rmap.coefficients(float(rpm))
        fm_p = figure_of_merit_propeller(ct, cp)
        fm_rc = figure_of_merit_rotorcraft(*propeller_to_rotorcraft(ct, cp))
        t = rmap.thrust(float(rpm), RHO)
        p = rmap.power(float(rpm), RHO)
        fm_mom = t * math.sqrt(t / (2 * RHO * math.pi * rmap.diameter**2 / 4)) / p
        assert fm_rc == pytest.approx(fm_p, rel=1e-12)
        assert fm_mom == pytest.approx(fm_p, rel=1e-12)
    h = hover(cf.mass(), 4, rmap, RHO)
    assert h.figure_of_merit == pytest.approx(h.figure_of_merit_coefficients, rel=1e-12)


def test_rotorcraft_conversion_closed_form() -> None:
    ct_rc, cp_rc = propeller_to_rotorcraft(0.1, 0.05)
    assert ct_rc == pytest.approx(4 * 0.1 / math.pi**3, rel=1e-15)
    assert cp_rc == pytest.approx(4 * 0.05 / math.pi**4, rel=1e-15)


# --- A2: hover solve ---------------------------------------------------------------------------
@pytest.mark.parametrize("kind", sorted(MAPS))
def test_a2_hover_solve(kind: str) -> None:
    rmap = MAPS[kind]
    h = hover(cf.mass(), 4, rmap, RHO)
    w = cf.mass() * G0
    assert rmap.thrust(h.rpm, RHO) == pytest.approx(w / 4, rel=1e-10)
    assert h.thrust == pytest.approx(w / 4, rel=1e-15)
    assert h.total_shaft_power == pytest.approx(4 * rmap.power(h.rpm, RHO), rel=1e-12)
    assert h.induced_velocity == pytest.approx(
        math.sqrt(w / 4 / (2 * RHO * math.pi * rmap.diameter**2 / 4)), rel=1e-12
    )
    assert h.omega == pytest.approx(h.rpm * math.pi / 30, rel=1e-15)


def test_hover_outside_map_raises() -> None:
    with pytest.raises(MapRangeError):
        hover(1.0, 4, MAPS["installed"], RHO)


def test_rotor_map_input_checks() -> None:
    with pytest.raises(ValueError, match="source"):
        StaticRotorMap(0.05, (1000.0, 2000.0), (0.1, 0.1), (0.05, 0.05), " ")
    with pytest.raises(ValueError, match="increasing"):
        StaticRotorMap(0.05, (2000.0, 1000.0), (0.1, 0.1), (0.05, 0.05), "x")
    with pytest.raises(MapRangeError):
        MAPS["installed"].coefficients(MAPS["installed"].rpm_max * 1.01)


# --- A3: Glauert inflow closed forms -----------------------------------------------------------
@pytest.mark.parametrize("vh", [0.5, 3.0, 10.0])
@pytest.mark.parametrize("v", [0.0, 0.3, 2.0, 15.0])
def test_a3_glauert_closed_forms(vh: float, v: float) -> None:
    # axial flow: v = -V/2 + sqrt((V/2)^2 + vh^2)
    axial = -v / 2 + math.sqrt((v / 2) ** 2 + vh**2)
    assert glauert_induced_velocity(vh, v, 0.0) == pytest.approx(axial, rel=1e-12)
    # edgewise flow: v^2 = -V^2/2 + sqrt(V^4/4 + vh^4), written without cancellation
    edge = vh**2 / math.sqrt(v**2 / 2 + math.sqrt(v**4 / 4 + vh**4))
    assert glauert_induced_velocity(vh, 0.0, v) == pytest.approx(edge, rel=1e-12)


# --- A4: forward-flight trim -------------------------------------------------------------------
def test_a4_forward_flight_trim_and_hover_limit() -> None:
    rmap = MAPS["installed"]
    m = cf.mass()
    h = hover(m, 4, rmap, RHO)
    p0 = forward_flight(m, 4, rmap, RHO, 0.0, 0.0)
    assert p0.total_shaft_power == pytest.approx(h.total_shaft_power, rel=1e-9)
    assert p0.force_residual <= 1e-9 * m * G0
    drag = cf.rotor_drag()
    for v in (0.5, 2.0, 4.0):
        for cda, rd in ((0.0, None), (0.0, drag), (1e-3, drag)):
            p = forward_flight(m, 4, rmap, RHO, v, cda, rd)
            assert p.force_residual <= 1e-9 * m * G0, (v, cda, rd)
            if cda == 0.0 and rd is None:
                assert p.pitch == 0.0  # no drag force: no tilt needed
            else:
                assert p.pitch < 0  # nose down to fly forward against drag
    tiny = forward_flight(m, 4, rmap, RHO, 1e-6, 0.0)
    assert tiny.total_shaft_power == pytest.approx(h.total_shaft_power, rel=1e-9)


def test_rotor_drag_needs_source_and_sign() -> None:
    with pytest.raises(ValueError):
        RotorDrag(-1e-7, 0.0, source="")
    with pytest.raises(ValueError):
        RotorDrag(1e-7, 0.0, source="x")


# --- endurance ---------------------------------------------------------------------------------
def test_endurance_arithmetic() -> None:
    e = battery_energy(0.24, 3.7, 0.9)
    assert e == pytest.approx(0.24 * 3600 * 3.7 * 0.9, rel=1e-15)
    pel = electrical_power(3.0, 0.5, 1.0)
    assert pel == pytest.approx(7.0, rel=1e-15)
    assert endurance(e, pel) == pytest.approx(e / 7.0, rel=1e-15)
    assert derive_efficiency(3.0, 7.0, 1.0) == pytest.approx(0.5, rel=1e-15)
    with pytest.raises(ValueError):
        derive_efficiency(3.0, 1.0, 1.0)


# --- A5: allocation ----------------------------------------------------------------------------
def _b() -> np.ndarray:
    return effectiveness_matrix(cf.rotor_layout())[1]


def test_a5_rank_and_inverse() -> None:
    b = _b()
    assert np.linalg.matrix_rank(b) == 4
    np.testing.assert_allclose(b @ np.linalg.pinv(b), np.eye(4), rtol=0, atol=1e-12)


def test_a5_x_mixer_closed_form() -> None:
    b = _b()
    c = cf.source_data()["values"]["torque_vs_thrust"]["coefficients"][0]
    lx = ly = cf.ARM_LENGTH * math.cos(math.pi / 4)
    rng = np.random.default_rng(3)
    for _ in range(20):
        d = np.array([0.28, *rng.normal(0, 1e-3, 3)])
        t = np.linalg.pinv(b) @ d
        for (_, x, y, ccw), ti in zip(cf.MOTORS, t, strict=True):
            # body FRD rotor position (x, -y, 0), thrust along -z: L = -Σ y_b t, M = Σ x_b t,
            # N = Σ s c t (s = +1 for CCW seen from above); with |x_b| = |y_b| = l:
            xb, yb = x, -y
            s = 1.0 if ccw else -1.0
            closed = (
                d[0] / 4
                - np.sign(yb) * d[1] / (4 * ly)
                + np.sign(xb) * d[2] / (4 * lx)
                + s * d[3] / (4 * c)
            )
            assert ti == pytest.approx(closed, rel=1e-12, abs=1e-12 * abs(d[0]))


def test_a5_firmware_cap_preserves_moments() -> None:
    b = _b()
    t_hover = cf.mass() * G0
    t_max = 0.15
    for d in ([t_hover * 2.0, 3e-3, -2e-3, 4e-4], [0.56, 2e-3, 2e-3, 0.0], [0.58, 0.0, 0.0, 1e-3]):
        r = allocate(b, d, 0.0, t_max, "firmware_cap")
        assert r.saturated
        assert r.thrusts.max() <= t_max + 1e-15
        # demands chosen so that no rotor reaches t_min after the shift: the cap then only
        # lowers the collective and keeps the three moments exactly
        assert r.thrusts.min() > 0.0
        np.testing.assert_allclose(r.achieved[1:], d[1:], rtol=0, atol=1e-12)
        assert r.achieved[0] < d[0]


def test_a5_lp_bound_equals_closed_form() -> None:
    b = _b()
    t_max = cf.installed_rotor_map().thrust_range(RHO)[1]
    th = cf.mass() * G0 / 4
    lim = moment_limits_at_thrust(b, 4 * th, 0.0, t_max)
    l_arm = cf.ARM_LENGTH * math.cos(math.pi / 4)
    expect = 4 * l_arm * min(t_max - th, th)
    for ax in ("roll", "pitch"):
        assert lim[ax][1] == pytest.approx(expect, rel=1e-9)
        assert lim[ax][0] == pytest.approx(-expect, rel=1e-9)


def test_allocation_strategies() -> None:
    b = _b()
    th = cf.mass() * G0
    inside = allocate(b, [th, 1e-4, 0, 0], 0.0, 0.15, "yaw_first")
    assert not inside.saturated
    np.testing.assert_allclose(inside.achieved, [th, 1e-4, 0, 0], rtol=0, atol=1e-14)
    yaw = allocate(b, [th, 2e-3, 0, 5e-3], 0.0, 0.15, "yaw_first")
    assert yaw.saturated and 0 <= yaw.scale_yaw < 1
    assert yaw.achieved[1] == pytest.approx(2e-3, abs=1e-15)
    assert np.all(yaw.thrusts >= -1e-15) and np.all(yaw.thrusts <= 0.15 + 1e-15)
    clip = allocate(b, [th, 2e-2, 0, 0], 0.0, 0.15, "clip")
    assert clip.saturated and np.all(clip.thrusts >= 0)
    with pytest.raises(ValueError):
        allocate(b, [th, 2e-2, 0, 0], 0.0, 0.15, "nope")


def test_attainable_moment_set_zonotope_volume() -> None:
    """Additional check (not in the report's pre-registered list; tolerance fixed here before
    the first run): the moment set over all thrusts is the zonotope generated by the columns
    ``(t_max - t_min) B_m[:, i]``; its volume is Σ over column triples of ``|det|``."""
    from itertools import combinations

    b = _b()
    t_max = 0.15
    g = b[1:] * t_max
    exact = sum(abs(np.linalg.det(g[:, list(c)])) for c in combinations(range(4), 3))
    full = attainable_moment_set(b, 0.0, t_max)
    assert full["volume"] == pytest.approx(exact, rel=1e-10)
    sl = attainable_moment_set(b, 0.0, t_max, thrust=cf.mass() * G0)
    assert 0 < sl["volume"] < full["volume"]
