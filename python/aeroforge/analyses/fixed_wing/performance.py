"""Point performance, closed-form range/endurance and the level-flight envelope.

Quasi-steady point-mass model: ``L = n W`` (small flight-path angle: ``L ≈ W`` in climb, the
usual excess-power approximation), ``D = q S C_D(C_L)``, rate of climb
``RC = (T_avail − D) V / W``, climb gradient ``(T_avail − D)/W``.

Closed forms (derived in docs/modules/analyses.md, symbols SI; ``c_P`` = BSFC kg/J,
``c_T`` = TSFC kg/(N·s), masses ``m0 → m1``):

* Breguet range, propeller: ``R = η/(c_P g) · (L/D) · ln(m0/m1)``
* Breguet range, jet (constant V and L/D, i.e. cruise-climb): ``R = V/(c_T g) · (L/D) · ln(m0/m1)``
* Jet range at constant altitude and C_L:
  ``R = (2/(c_T g)) sqrt(2/(ρ S)) (√C_L / C_D) (√(m0 g) − √(m1 g))``
* Endurance, propeller, constant altitude and C_L:
  ``E = (η/c_P)(C_L^{3/2}/C_D) sqrt(2ρS) g^{−3/2} (m1^{−1/2} − m0^{−1/2})``
* Endurance, jet: ``E = (L/D) ln(m0/m1)/(c_T g)``
* Electric (constant mass): Hepperle (2012) eq. (8), see :mod:`...propulsion.electric`.

Optimal lift coefficients for the symmetric polar ``C_D = C_D0 + K C_L²``:
max L/D (prop range, jet endurance) at ``K C_L² = C_D0``; minimum power (prop endurance, max
``C_L^{3/2}/C_D``) at ``K C_L² = 3 C_D0``; jet range at constant altitude (max ``√C_L/C_D``) at
``3 K C_L² = C_D0``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.propulsion.models import PropulsionModel
from aeroforge.model.units import FPM

__all__ = [
    "PerformanceAircraft",
    "best_climb_speed",
    "breguet_endurance_jet",
    "breguet_endurance_prop",
    "breguet_range_jet",
    "breguet_range_prop",
    "flight_envelope",
    "glide_performance",
    "jet_range_constant_altitude_cl",
    "optimal_cl",
    "point_performance",
]


@dataclass(frozen=True)
class PerformanceAircraft:
    """Minimal performance description (SI): wing area m², polar, C_Lmax, propulsion."""

    wing_area: float
    polar: ParabolicPolar
    cl_max: float
    propulsion: PropulsionModel
    delta_isa: float = 0.0

    def drag(self, mass: float, airspeed: float, altitude: float, n: float = 1.0) -> float:
        rho = isa(altitude, self.delta_isa).density
        q = 0.5 * rho * airspeed**2
        cl = n * mass * G0 / (q * self.wing_area)
        return q * self.wing_area * float(self.polar.cd(cl))

    def v_stall(self, mass: float, altitude: float) -> float:
        rho = isa(altitude, self.delta_isa).density
        return math.sqrt(2 * mass * G0 / (rho * self.wing_area * self.cl_max))


# ------------------------------------------------------------------ closed forms
def _pos(**kw: float) -> None:
    for k, v in kw.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{k} must be finite and > 0")


def breguet_range_prop(
    efficiency: float, bsfc: float, lift_to_drag: float, m0: float, m1: float, g: float = G0
) -> float:
    """Propeller Breguet range, m (constant η, c_P, L/D)."""
    _pos(efficiency=efficiency, bsfc=bsfc, lift_to_drag=lift_to_drag, m0=m0, m1=m1)
    return efficiency / (bsfc * g) * lift_to_drag * math.log(m0 / m1)


def breguet_range_jet(
    airspeed: float, tsfc: float, lift_to_drag: float, m0: float, m1: float, g: float = G0
) -> float:
    """Jet Breguet range, m (constant V, c_T, L/D → cruise-climb)."""
    _pos(airspeed=airspeed, tsfc=tsfc, lift_to_drag=lift_to_drag, m0=m0, m1=m1)
    return airspeed / (tsfc * g) * lift_to_drag * math.log(m0 / m1)


def jet_range_constant_altitude_cl(
    rho: float,
    wing_area: float,
    cl: float,
    cd: float,
    tsfc: float,
    m0: float,
    m1: float,
    g: float = G0,
) -> float:
    """Jet range at constant altitude and C_L (speed decreasing with weight), m."""
    _pos(rho=rho, wing_area=wing_area, cl=cl, cd=cd, tsfc=tsfc, m0=m0, m1=m1)
    return (
        (2 / (tsfc * g))
        * math.sqrt(2 / (rho * wing_area))
        * math.sqrt(cl)
        / cd
        * (math.sqrt(m0 * g) - math.sqrt(m1 * g))
    )


def breguet_endurance_prop(
    efficiency: float,
    bsfc: float,
    cl: float,
    cd: float,
    rho: float,
    wing_area: float,
    m0: float,
    m1: float,
    g: float = G0,
) -> float:
    """Propeller endurance at constant altitude and C_L, s."""
    _pos(efficiency=efficiency, bsfc=bsfc, cl=cl, cd=cd, rho=rho, wing_area=wing_area, m0=m0, m1=m1)
    return (
        (efficiency / bsfc)
        * cl**1.5
        / cd
        * math.sqrt(2 * rho * wing_area)
        * g**-1.5
        * (m1**-0.5 - m0**-0.5)
    )


def breguet_endurance_jet(
    tsfc: float, lift_to_drag: float, m0: float, m1: float, g: float = G0
) -> float:
    """Jet endurance (constant L/D), s."""
    _pos(tsfc=tsfc, lift_to_drag=lift_to_drag, m0=m0, m1=m1)
    return lift_to_drag * math.log(m0 / m1) / (tsfc * g)


def optimal_cl(polar: ParabolicPolar, objective: str) -> float:
    """C_L maximising ``C_L/C_D`` ("max_ld"), ``C_L^{1.5}/C_D`` ("min_power") or
    ``C_L^{0.5}/C_D`` ("jet_range"), found numerically (works with a C_L offset)."""
    expo = {"max_ld": 1.0, "min_power": 1.5, "jet_range": 0.5}[objective]
    hi = 10 * polar.cl_max_ld + abs(polar.cl_min_drag)
    r = minimize_scalar(
        lambda cl: -(cl**expo) / float(polar.cd(cl)),
        bounds=(1e-9, hi),
        method="bounded",
        options={"xatol": 1e-12},
    )
    return float(r.x)


# ------------------------------------------------------------------ point performance
def point_performance(
    ac: PerformanceAircraft, mass: float, airspeed: float, altitude: float
) -> dict[str, float]:
    """Drag, available thrust, excess power and climb at one flight condition."""
    w = mass * G0
    d = ac.drag(mass, airspeed, altitude)
    t = ac.propulsion.max_thrust(airspeed, altitude)
    return {
        "drag": d,
        "thrust_available": t,
        "power_required": d * airspeed,
        "power_available": t * airspeed,
        "rate_of_climb": (t - d) * airspeed / w,
        "climb_gradient": (t - d) / w,
        "lift_to_drag": w / d,
    }


def _argmax(f: Callable[[float], float], lo: float, hi: float, n: int = 200) -> float:
    xs = np.linspace(lo, hi, n)
    ys = np.array([f(x) for x in xs])
    k = int(np.argmax(ys))
    a, b = xs[max(k - 1, 0)], xs[min(k + 1, n - 1)]
    r = minimize_scalar(
        lambda x: -f(x), bounds=(a, b), method="bounded", options={"xatol": 1e-10 * hi}
    )
    return float(r.x) if -r.fun >= ys[k] else float(xs[k])


@dataclass
class EnvelopePoint:
    altitude: float
    v_stall: float
    v_min: float  # max(V_stall, lowest V with T ≥ D)
    v_max: float  # nan if no level flight
    v_y: float
    v_x: float
    max_rate_of_climb: float
    max_climb_gradient: float
    v_min_power: float
    v_max_ld: float
    v_max_at_search_bound: bool = False
    """True when available thrust still exceeds drag at ``v_upper``: ``v_max`` is then the
    search limit, a *lower bound* on the true maximum level-flight speed, not a root."""


def envelope_at(
    ac: PerformanceAircraft, mass: float, altitude: float, v_upper: float
) -> EnvelopePoint:
    """Speeds at one altitude. ``v_upper`` bounds the search (e.g. a Mach / V_NE limit).

    ``v_max`` is the Brent root of ``T_avail − D`` above ``V_y`` (xtol 1e-10 m/s). If thrust
    still exceeds drag at ``v_upper`` there is no root inside the search range: ``v_max`` is
    then set to ``v_upper`` and ``v_max_at_search_bound`` is True — the value is a lower bound
    on the aircraft's maximum level speed. The search is deliberately not extended past
    ``v_upper``, because that bound is the limit of the inputs' validity (V_NE, aero-data Mach).
    """
    vs = ac.v_stall(mass, altitude)
    if v_upper <= vs:
        raise ValueError("v_upper must exceed the stall speed")
    excess = lambda v: ac.propulsion.max_thrust(v, altitude) - ac.drag(mass, v, altitude)  # noqa: E731
    vy = _argmax(lambda v: excess(v) * v, vs, v_upper)
    vx = _argmax(excess, vs, v_upper)
    rc = excess(vy) * vy / (mass * G0)
    grad = excess(vx) / (mass * G0)
    vmp = _argmax(lambda v: -ac.drag(mass, v, altitude) * v, vs, v_upper)
    vmd = _argmax(lambda v: -ac.drag(mass, v, altitude), vs, v_upper)
    v_max = v_min = math.nan
    bounded = False
    if excess(vy) > 0:
        bounded = excess(v_upper) >= 0
        v_max = v_upper if bounded else brentq(excess, vy, v_upper, xtol=1e-10)
        v_min = vs if excess(vs) >= 0 else brentq(excess, vs, vy, xtol=1e-10)
    return EnvelopePoint(altitude, vs, v_min, v_max, vy, vx, rc, grad, vmp, vmd, bounded)


def _rc_fn(ac: PerformanceAircraft, mass: float, h: float) -> Callable[[float], float]:
    return lambda v: (ac.propulsion.max_thrust(v, h) - ac.drag(mass, v, h)) * v / (mass * G0)


def best_climb_speed(ac: PerformanceAircraft, mass: float, h: float, v_upper: float) -> float:
    """V_y (m/s): the speed of maximum rate of climb on ``[V_stall, v_upper]`` at altitude
    ``h`` — the speed at which :func:`flight_envelope` evaluates the ceilings."""
    vs = ac.v_stall(mass, h)
    if vs >= v_upper:
        raise ValueError("v_upper must exceed the stall speed")
    return _argmax(_rc_fn(ac, mass, h), vs, v_upper)


def _max_rc(ac: PerformanceAircraft, mass: float, h: float, v_upper: float) -> float:
    if ac.v_stall(mass, h) >= v_upper:
        return -math.inf
    return _rc_fn(ac, mass, h)(best_climb_speed(ac, mass, h, v_upper))


def flight_envelope(
    ac: PerformanceAircraft,
    mass: float,
    altitudes: np.ndarray | list[float],
    v_upper: float,
    service_rate: float = 100 * FPM,
    h_search_max: float = 20_000.0,
) -> dict[str, object]:
    """Envelope on an altitude grid plus absolute and service ceilings (bisection, 0.1 m)."""
    pts = [envelope_at(ac, mass, float(h), v_upper) for h in altitudes]

    def ceiling(rate: float) -> float:
        if _max_rc(ac, mass, 0.0, v_upper) <= rate:
            return math.nan
        hi = h_search_max
        if _max_rc(ac, mass, hi, v_upper) > rate:
            return math.inf
        return brentq(lambda h: _max_rc(ac, mass, h, v_upper) - rate, 0.0, hi, xtol=0.1)

    return {
        "points": pts,
        "absolute_ceiling": ceiling(0.0),
        "service_ceiling": ceiling(service_rate),
    }


def glide_performance(
    polar: ParabolicPolar, wing_area: float, mass: float, altitude: float
) -> dict[str, float]:
    """Best glide (max L/D) and minimum sink (max C_L^{3/2}/C_D), power off, small γ."""
    rho = isa(altitude).density
    w = mass * G0
    cl_ld, cl_ms = optimal_cl(polar, "max_ld"), optimal_cl(polar, "min_power")
    v_bg = math.sqrt(2 * w / (rho * wing_area * cl_ld))
    v_ms = math.sqrt(2 * w / (rho * wing_area * cl_ms))
    ld = cl_ld / float(polar.cd(cl_ld))
    sink = v_ms * float(polar.cd(cl_ms)) / cl_ms
    return {
        "best_glide_ratio": ld,
        "v_best_glide": v_bg,
        "cl_best_glide": cl_ld,
        "min_sink_rate": sink,
        "v_min_sink": v_ms,
        "cl_min_sink": cl_ms,
    }
