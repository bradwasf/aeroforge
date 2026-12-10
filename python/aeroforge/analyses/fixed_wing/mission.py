"""Mission analysis: segment-by-segment numerical integration of fuel/energy, time and distance.

Each segment integrates the quasi-steady point-mass equations with ``scipy.integrate.solve_ivp``
(DOP853, ``rtol = 1e-10``) over its natural independent variable — speed (takeoff roll),
altitude (climb/descent), distance (cruise) or time (loiter) — with states mass (fuel burn
``ṁ = −fuel_flow``), battery energy, time and ground distance (no wind).

Assumptions (also returned as notes): small flight-path angle for drag (``L = W``) in climb and
descent; thrust equals drag in cruise and loiter; descent at a fixed flight-path angle with
thrust ``T = D + W sin γ``, floored at zero (idle fuel flow not modelled); takeoff fuel is the
ground-roll burn at the segment throttle (air segment fuel is booked to climb); landing burns no
fuel.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft

__all__ = [
    "Climb",
    "Cruise",
    "Descent",
    "Landing",
    "Loiter",
    "MissionResult",
    "SegmentResult",
    "TakeoffRoll",
    "fly_mission",
    "payload_range",
    "solve_cruise_distance",
]

_RTOL = 1e-10


@dataclass(frozen=True)
class TakeoffRoll:
    altitude: float = 0.0
    cl_ground: float = 0.0
    cd_ground: float | None = None  # default: polar C_D at cl_ground
    mu: float = 0.02
    v_liftoff_over_v_stall: float = 1.2
    cl_max: float | None = None  # takeoff C_Lmax (default: aircraft cl_max)
    throttle: float = 1.0
    name: str = "takeoff"
    reserve: bool = False


@dataclass(frozen=True)
class Climb:
    altitude_end: float
    airspeed: float  # TAS, m/s, held constant
    throttle: float = 1.0
    name: str = "climb"
    reserve: bool = False


@dataclass(frozen=True)
class Cruise:
    distance: float
    altitude: float
    airspeed: float  # TAS at segment start
    schedule: Literal["constant_speed", "constant_cl"] = "constant_speed"
    name: str = "cruise"
    reserve: bool = False


@dataclass(frozen=True)
class Loiter:
    duration: float
    altitude: float
    airspeed: float  # TAS at segment start
    schedule: Literal["constant_speed", "constant_cl"] = "constant_speed"
    name: str = "loiter"
    reserve: bool = False


@dataclass(frozen=True)
class Descent:
    altitude_end: float
    airspeed: float
    flight_path_angle: float  # rad, < 0
    name: str = "descent"
    reserve: bool = False


@dataclass(frozen=True)
class Landing:
    name: str = "landing"
    reserve: bool = False


Segment = TakeoffRoll | Climb | Cruise | Loiter | Descent | Landing


@dataclass
class SegmentResult:
    name: str
    kind: str
    reserve: bool
    mass_start: float
    mass_end: float
    fuel: float
    energy: float
    time: float
    distance: float
    altitude_start: float
    altitude_end: float
    warnings: list[str] = field(default_factory=list)


@dataclass
class MissionResult:
    segments: list[SegmentResult]
    takeoff_mass: float
    fuel_used: float
    fuel_used_reserve: float
    energy_used: float
    energy_used_reserve: float
    time: float
    range: float  # ground distance of non-reserve segments
    fuel_available: float | None
    energy_available: float | None
    feasible: bool
    notes: list[str]

    @property
    def fuel_remaining(self) -> float | None:
        return (
            None
            if self.fuel_available is None
            else self.fuel_available - self.fuel_used - self.fuel_used_reserve
        )


NOTES = [
    "quasi-steady point mass, no wind, ISA (+ΔT) atmosphere stand-in",
    "L = W in climb/descent (small flight-path angle) when computing drag",
    "descent thrust floored at zero; idle fuel flow not modelled",
    "takeoff fuel = ground-roll burn; landing burns no fuel",
]


def _ivp(fun, t0: float, t1: float, y0: Sequence[float], rtol: float = _RTOL) -> np.ndarray:
    sol = solve_ivp(fun, (t0, t1), list(y0), method="DOP853", rtol=rtol, atol=[1e-9] * len(y0))
    if not sol.success:
        raise ValueError(f"mission integration failed: {sol.message}")
    return sol.y[:, -1]


def _seg_takeoff(
    ac: PerformanceAircraft, seg: TakeoffRoll, m: float, rtol: float = _RTOL
) -> tuple[SegmentResult, float]:
    rho = isa(seg.altitude, ac.delta_isa).density
    cl_max = seg.cl_max or ac.cl_max
    v_lof = seg.v_liftoff_over_v_stall * math.sqrt(2 * m * G0 / (rho * ac.wing_area * cl_max))
    cd = float(ac.polar.cd(seg.cl_ground)) if seg.cd_ground is None else seg.cd_ground
    s_ref = ac.wing_area

    def rhs(v: float, y: np.ndarray) -> list[float]:
        mass = y[3]
        q = 0.5 * rho * v * v
        t = ac.propulsion.thrust(seg.throttle, v, seg.altitude)
        a = (t - q * s_ref * cd - seg.mu * (mass * G0 - q * s_ref * seg.cl_ground)) / mass
        if a <= 0:
            raise ValueError(f"takeoff: no acceleration at V={v:.2f} m/s")
        r = ac.propulsion.rates_for_thrust(t, v, seg.altitude)
        return [v / a, 1 / a, r.power_draw / a, -r.fuel_flow / a]

    y = _ivp(rhs, 0.0, v_lof, [0.0, 0.0, 0.0, m], rtol=rtol)
    return SegmentResult(
        seg.name,
        "takeoff",
        seg.reserve,
        m,
        y[3],
        m - y[3],
        y[2],
        y[1],
        y[0],
        seg.altitude,
        seg.altitude,
    ), y[3]


def _seg_climb(
    ac: PerformanceAircraft, seg: Climb, m: float, h0: float, rtol: float = _RTOL
) -> tuple[SegmentResult, float]:
    if seg.altitude_end <= h0:
        raise ValueError(f"{seg.name}: climb end altitude must exceed start {h0:.1f} m")
    v = seg.airspeed

    def rhs(h: float, y: np.ndarray) -> list[float]:
        mass = y[3]
        t = ac.propulsion.thrust(seg.throttle, v, h)
        d = ac.drag(mass, v, h)
        rc = (t - d) * v / (mass * G0)
        if rc <= 0:
            raise ValueError(f"{seg.name}: no climb capability at h={h:.0f} m, V={v:.1f} m/s")
        r = ac.propulsion.rates_for_thrust(t, v, h)
        sin_g = min(rc / v, 1.0)
        return [v * math.sqrt(1 - sin_g**2) / rc, 1 / rc, r.power_draw / rc, -r.fuel_flow / rc]

    y = _ivp(rhs, h0, seg.altitude_end, [0.0, 0.0, 0.0, m], rtol=rtol)
    warn = []
    if v < ac.v_stall(m, seg.altitude_end) * 1.1:
        warn.append(f"{seg.name}: airspeed within 10 % of stall at top of climb")
    return SegmentResult(
        seg.name,
        "climb",
        seg.reserve,
        m,
        y[3],
        m - y[3],
        y[2],
        y[1],
        y[0],
        h0,
        seg.altitude_end,
        warn,
    ), y[3]


def _steady_rates(
    ac: PerformanceAircraft, mass: float, v: float, h: float, label: str
) -> tuple[float, float]:
    d = ac.drag(mass, v, h)
    tmax = ac.propulsion.max_thrust(v, h)
    if d > tmax * (1 + 1e-12):
        raise ValueError(
            f"{label}: drag {d:.1f} N exceeds available thrust {tmax:.1f} N at "
            f"V={v:.1f} m/s, h={h:.0f} m"
        )
    r = ac.propulsion.rates_for_thrust(d, v, h)
    return r.fuel_flow, r.power_draw


def _seg_cruise(
    ac: PerformanceAircraft, seg: Cruise, m: float, h0: float, rtol: float = _RTOL
) -> tuple[SegmentResult, float]:
    warn = []
    if abs(seg.altitude - h0) > 1e-6:
        warn.append(
            f"{seg.name}: starts at {h0:.0f} m but cruises at {seg.altitude:.0f} m "
            "(altitude change not integrated)"
        )
    rho = isa(seg.altitude, ac.delta_isa).density
    cl0 = m * G0 / (0.5 * rho * seg.airspeed**2 * ac.wing_area)

    def speed(mass: float) -> float:
        if seg.schedule == "constant_speed":
            return seg.airspeed
        return math.sqrt(2 * mass * G0 / (rho * ac.wing_area * cl0))

    def rhs(x: float, y: np.ndarray) -> list[float]:
        mass = y[3]
        v = speed(mass)
        ff, pd = _steady_rates(ac, mass, v, seg.altitude, seg.name)
        return [1.0, 1 / v, pd / v, -ff / v]

    if seg.distance < 0:
        raise ValueError("cruise distance must be ≥ 0")
    y = (
        _ivp(rhs, 0.0, seg.distance, [0.0, 0.0, 0.0, m], rtol=rtol)
        if seg.distance > 0
        else np.array([0, 0, 0, m])
    )
    return SegmentResult(
        seg.name,
        "cruise",
        seg.reserve,
        m,
        y[3],
        m - y[3],
        y[2],
        y[1],
        y[0],
        seg.altitude,
        seg.altitude,
        warn,
    ), y[3]


def _seg_loiter(
    ac: PerformanceAircraft, seg: Loiter, m: float, rtol: float = _RTOL
) -> tuple[SegmentResult, float]:
    rho = isa(seg.altitude, ac.delta_isa).density
    cl0 = m * G0 / (0.5 * rho * seg.airspeed**2 * ac.wing_area)

    def speed(mass: float) -> float:
        if seg.schedule == "constant_speed":
            return seg.airspeed
        return math.sqrt(2 * mass * G0 / (rho * ac.wing_area * cl0))

    def rhs(_t: float, y: np.ndarray) -> list[float]:
        v = speed(y[3])
        ff, pd = _steady_rates(ac, y[3], v, seg.altitude, seg.name)
        return [v, 1.0, pd, -ff]

    if seg.duration < 0:
        raise ValueError("loiter duration must be ≥ 0")
    y = (
        _ivp(rhs, 0.0, seg.duration, [0.0, 0.0, 0.0, m], rtol=rtol)
        if seg.duration > 0
        else np.array([0, 0, 0, m])
    )
    return SegmentResult(
        seg.name,
        "loiter",
        seg.reserve,
        m,
        y[3],
        m - y[3],
        y[2],
        y[1],
        y[0],
        seg.altitude,
        seg.altitude,
    ), y[3]


def _seg_descent(
    ac: PerformanceAircraft, seg: Descent, m: float, h0: float, rtol: float = _RTOL
) -> tuple[SegmentResult, float]:
    if not (seg.flight_path_angle < 0 and seg.altitude_end < h0):
        raise ValueError(f"{seg.name}: needs flight_path_angle < 0 and altitude_end below start")
    v, g = seg.airspeed, seg.flight_path_angle
    warn: list[str] = []

    def rhs(h: float, y: np.ndarray) -> list[float]:
        mass = y[3]
        t_req = ac.drag(mass, v, h) + mass * G0 * math.sin(g)
        r = ac.propulsion.rates_for_thrust(max(t_req, 0.0), v, h)
        hdot = v * math.sin(g)  # < 0
        return [v * math.cos(g) / -hdot, 1 / -hdot, r.power_draw / -hdot, -r.fuel_flow / -hdot]

    # integrate with decreasing altitude as the independent variable: use s = h0 - h
    def rhs_s(s: float, y: np.ndarray) -> list[float]:
        return rhs(h0 - s, y)

    y = _ivp(rhs_s, 0.0, h0 - seg.altitude_end, [0.0, 0.0, 0.0, m], rtol=rtol)
    t_end = ac.drag(y[3], v, seg.altitude_end) + y[3] * G0 * math.sin(g)
    if t_end < 0:
        warn.append(f"{seg.name}: glide steeper than γ needs drag devices (thrust floored at 0)")
    return SegmentResult(
        seg.name,
        "descent",
        seg.reserve,
        m,
        y[3],
        m - y[3],
        y[2],
        y[1],
        y[0],
        h0,
        seg.altitude_end,
        warn,
    ), y[3]


def fly_mission(
    ac: PerformanceAircraft,
    segments: Sequence[Segment],
    takeoff_mass: float,
    *,
    start_altitude: float = 0.0,
    fuel_available: float | None = None,
    energy_available: float | None = None,
    rtol: float = _RTOL,
) -> MissionResult:
    """Fly segments in order from ``takeoff_mass`` (kg). Feasible if fuel/energy suffice."""
    m, h = takeoff_mass, start_altitude
    out: list[SegmentResult] = []
    for seg in segments:
        if isinstance(seg, TakeoffRoll):
            r, m = _seg_takeoff(ac, seg, m, rtol=rtol)
            h = seg.altitude
        elif isinstance(seg, Climb):
            r, m = _seg_climb(ac, seg, m, h, rtol=rtol)
            h = seg.altitude_end
        elif isinstance(seg, Cruise):
            r, m = _seg_cruise(ac, seg, m, h, rtol=rtol)
            h = seg.altitude
        elif isinstance(seg, Loiter):
            r, m = _seg_loiter(ac, seg, m, rtol=rtol)
            h = seg.altitude
        elif isinstance(seg, Descent):
            r, m = _seg_descent(ac, seg, m, h, rtol=rtol)
            h = seg.altitude_end
        elif isinstance(seg, Landing):
            r = SegmentResult(seg.name, "landing", seg.reserve, m, m, 0.0, 0.0, 0.0, 0.0, h, h)
        else:
            raise TypeError(f"unknown segment {seg!r}")
        out.append(r)
    fuel = sum(s.fuel for s in out if not s.reserve)
    fuel_r = sum(s.fuel for s in out if s.reserve)
    en = sum(s.energy for s in out if not s.reserve)
    en_r = sum(s.energy for s in out if s.reserve)
    feasible = True
    if fuel_available is not None and fuel + fuel_r > fuel_available * (1 + 1e-9):
        feasible = False
    if energy_available is not None and en + en_r > energy_available * (1 + 1e-9):
        feasible = False
    return MissionResult(
        out,
        takeoff_mass,
        fuel,
        fuel_r,
        en,
        en_r,
        sum(s.time for s in out),
        sum(s.distance for s in out if not s.reserve),
        fuel_available,
        energy_available,
        feasible,
        list(NOTES),
    )


def solve_cruise_distance(
    ac: PerformanceAircraft,
    segments: Sequence[Segment],
    takeoff_mass: float,
    *,
    cruise_name: str = "cruise",
    fuel_available: float | None = None,
    energy_available: float | None = None,
    start_altitude: float = 0.0,
    max_distance: float = 2.0e7,
    rtol: float = _RTOL,
    xtol: float = 1.0,
) -> MissionResult:
    """Longest ``cruise_name`` distance for which fuel (or battery energy) is exactly used up.

    Brent's method on the cruise distance (fuel use is monotonic in it), root tolerance
    ``xtol`` (m, default 1 m); every mission evaluation integrates with ``rtol``.
    """
    if (fuel_available is None) == (energy_available is None):
        raise ValueError("give exactly one of fuel_available / energy_available")
    idx = [i for i, s in enumerate(segments) if isinstance(s, Cruise) and s.name == cruise_name]
    if len(idx) != 1:
        raise ValueError(f"need exactly one cruise segment named {cruise_name!r}")
    i = idx[0]

    def run(dist: float) -> MissionResult:
        segs = list(segments)
        segs[i] = replace(segs[i], distance=dist)  # type: ignore[arg-type]
        return fly_mission(
            ac,
            segs,
            takeoff_mass,
            start_altitude=start_altitude,
            fuel_available=fuel_available,
            energy_available=energy_available,
            rtol=rtol,
        )

    def surplus(dist: float) -> float:
        r = run(dist)
        if fuel_available is not None:
            return fuel_available - r.fuel_used - r.fuel_used_reserve
        assert energy_available is not None
        return energy_available - r.energy_used - r.energy_used_reserve

    if surplus(0.0) < 0:
        r = run(0.0)
        r.feasible = False
        return r
    hi = 1.0e5
    while surplus(hi) > 0:
        hi *= 2
        if hi > max_distance:
            raise ValueError("cruise distance exceeds max_distance (check fuel/energy inputs)")
    return run(brentq(surplus, 0.0, hi, xtol=xtol))


def payload_range(
    ac: PerformanceAircraft,
    segments: Sequence[Segment],
    *,
    operating_empty_mass: float,
    max_payload: float,
    max_fuel: float,
    max_takeoff_mass: float,
    cruise_name: str = "cruise",
    on_result: Callable[[str, MissionResult], None] | None = None,
) -> list[dict[str, float]]:
    """Corner points of the fuel-aircraft payload–range diagram (A, B, C, D).

    A: max payload, zero range; B: max payload with fuel to MTOW (or tank limit); C: max fuel
    with payload to MTOW; D: max fuel, zero payload (ferry). Ranges include reserve segments.
    ``on_result(label, mission)`` is called with each corner's flown mission (e.g. for domain
    checks by the caller).
    """
    pts: list[dict[str, float]] = [
        {"point": 0.0, "payload": max_payload, "fuel": 0.0, "range": 0.0}
    ]
    fuel_b = min(max_fuel, max_takeoff_mass - operating_empty_mass - max_payload)
    if fuel_b <= 0:
        raise ValueError("no fuel can be carried at max payload and MTOW")
    cases = [(max_payload, fuel_b)]
    pay_c = max_takeoff_mass - operating_empty_mass - max_fuel
    if fuel_b < max_fuel and pay_c > 0:
        cases.append((pay_c, max_fuel))
    cases.append((0.0, max_fuel))
    for k, (pay, fuel) in enumerate(cases, start=1):
        tom = operating_empty_mass + pay + fuel
        r = solve_cruise_distance(ac, segments, tom, cruise_name=cruise_name, fuel_available=fuel)
        if on_result is not None:
            on_result("BCD"[k - 1] if len(cases) == 3 else "BD"[k - 1], r)
        pts.append(
            {
                "point": float(k),
                "payload": pay,
                "fuel": fuel,
                "range": r.range,
                "takeoff_mass": tom,
                "feasible": float(r.feasible),
            }
        )
    return pts
