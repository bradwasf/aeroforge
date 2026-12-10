"""Constraint analysis (wing loading vs thrust or power loading) and design-point selection.

All constraints follow from the point-mass equations (derivation in docs/modules/analyses.md):
with ``W/S`` the *takeoff* wing loading, ``β = W/W_TO`` the weight fraction at the condition,
``α`` the thrust (jet) or shaft-power (prop) lapse ``T/T_SL`` or ``P/P_SL``, ``q = ½ρV²``,
load factor ``n`` and specific excess power ``P_s = V_v + (V/g) dV/dt``:

    C_L = n β (W/S) / q,
    T_SL/W_TO = (β/α) [ q C_D(C_L) / (β W/S) + P_s / V ],          (jet)
    P_SL/W_TO = (β/α) (V/η_p) [ q C_D(C_L) / (β W/S) + P_s / V ],  (prop, constant η_p)

Stall: ``W/S ≤ ½ρV_S² C_Lmax / β``. Climb gradient ``G = sin γ``: ``n = cos γ`` and
``P_s/V = G``. Service/absolute ceiling: ``V_v`` = 0.508 m/s (100 ft/min) / 0. Field lengths use
:mod:`aeroforge.analyses.fixed_wing.field`. Propeller takeoff thrust uses momentum theory with the
disk loading ``W_TO/A_disk`` and a loss factor ``k_loss`` (assumptions, reported).

Units: wing loading N/m², thrust loading N/N, power loading W/N.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing.field import (
    ground_roll,
    landing_distance_torenbeek,
    takeoff_distance_torenbeek,
)
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.propulsion.propeller import actuator_disk_thrust_from_power
from aeroforge.model.units import FPM, FT

__all__ = [
    "SERVICE_CEILING_RATE",
    "ClimbGradient",
    "ClimbRate",
    "ConstraintResult",
    "Cruise",
    "Landing",
    "Propulsion",
    "Stall",
    "SustainedTurn",
    "Takeoff",
    "constraint_analysis",
    "feasibility_report",
    "max_wing_loading",
    "required_loading",
    "service_ceiling",
]

Kind = Literal["jet", "prop"]


@dataclass(frozen=True)
class Propulsion:
    """Propulsion assumptions for constraint analysis.

    ``kind="prop"`` → loadings are ``P_SL/W_TO`` (W/N) with constant ``propeller_efficiency`` in
    flight; takeoff uses momentum theory with ``disk_loading`` (N/m²) and ``k_loss``.
    ``kind="jet"`` → loadings are ``T_SL/W_TO`` (N/N).
    """

    kind: Kind
    propeller_efficiency: float | None = None
    disk_loading: float | None = None
    k_loss: float | None = None

    def __post_init__(self) -> None:
        if self.kind == "prop" and not (
            self.propeller_efficiency and 0 < self.propeller_efficiency <= 1
        ):
            raise ValueError("prop constraint analysis needs 0 < propeller_efficiency ≤ 1")


@dataclass(frozen=True)
class _Base:
    requirement_id: str | None = field(default=None, kw_only=True)
    name: str = field(default="", kw_only=True)
    delta_isa: float = field(default=0.0, kw_only=True)


@dataclass(frozen=True)
class Stall(_Base):
    v_stall: float
    cl_max: float
    altitude: float = 0.0
    weight_fraction: float = 1.0


@dataclass(frozen=True)
class Landing(_Base):
    """Landing distance from the obstacle ≤ ``distance`` (Torenbeek, see field.py)."""

    distance: float
    cl_max: float
    altitude: float = 0.0
    weight_fraction: float = 1.0
    v_touchdown_over_v_stall: float = 1.2
    v_approach_over_v_stall: float = 1.3
    obstacle_height: float = 35 * FT
    approach_angle: float = math.radians(3.0)
    braking_deceleration_g: float = 0.37
    inertia_time: float = 4.5


@dataclass(frozen=True)
class Takeoff(_Base):
    """Takeoff ground roll (``metric="ground_roll"``) or distance to obstacle ≤ ``distance``."""

    distance: float
    cl_max: float
    cl_ground: float
    cd_ground: float
    lift_to_drag_climb: float
    metric: Literal["ground_roll", "total"] = "total"
    altitude: float = 0.0
    mu: float = 0.02
    thrust_lapse: float = 1.0
    obstacle_height: float = 35 * FT
    v_obstacle_over_v_stall: float = 1.3
    min_v_liftoff_over_v_stall: float = 1.2


@dataclass(frozen=True)
class ClimbRate(_Base):
    rate: float
    altitude: float
    polar: ParabolicPolar
    lapse: float = 1.0
    weight_fraction: float = 1.0
    airspeed: float | None = None
    """None → best-rate airspeed found by bounded minimisation over ``[V_S, 5 V_S]``."""
    cl_max: float | None = None


@dataclass(frozen=True)
class ClimbGradient(_Base):
    gradient: float
    altitude: float
    polar: ParabolicPolar
    airspeed_over_v_stall: float
    cl_max: float
    lapse: float = 1.0
    weight_fraction: float = 1.0
    operative_fraction: float = 1.0
    """Fraction of installed thrust/power available (e.g. (N−1)/N one engine inoperative)."""


@dataclass(frozen=True)
class Cruise(_Base):
    airspeed: float
    altitude: float
    polar: ParabolicPolar
    lapse: float = 1.0
    weight_fraction: float = 1.0
    throttle: float = 1.0
    """Fraction of available power/thrust allowed in cruise (e.g. 0.75 cruise rating)."""


SERVICE_CEILING_RATE = 100 * FPM
"""Climb rate defining the service ceiling, 100 ft/min = 0.508 m/s (customary definition)."""


def service_ceiling(altitude: float, polar: ParabolicPolar, **kw: object) -> ClimbRate:
    """Ceiling constraint: best-rate climb of 100 ft/min at ``altitude`` (a :class:`ClimbRate`)."""
    return ClimbRate(SERVICE_CEILING_RATE, altitude, polar, **kw)  # type: ignore[arg-type]


@dataclass(frozen=True)
class SustainedTurn(_Base):
    load_factor: float
    airspeed: float
    altitude: float
    polar: ParabolicPolar
    lapse: float = 1.0
    weight_fraction: float = 1.0


Constraint = Stall | Landing | Takeoff | ClimbRate | ClimbGradient | Cruise | SustainedTurn


def _flight_loading(
    ws: float,
    v: float,
    rho: float,
    polar: ParabolicPolar,
    n: float,
    ps_over_v: float,
    beta: float,
    alpha: float,
    prop: Propulsion,
) -> tuple[float, list[str]]:
    q = 0.5 * rho * v * v
    cl = n * beta * ws / q
    warn = [] if polar.in_range(cl) else [f"C_L={cl:.3f} outside polar fit range {polar.cl_range}"]
    tw = (beta / alpha) * (q * float(polar.cd(cl)) / (beta * ws) + ps_over_v)
    if prop.kind == "jet":
        return tw, warn
    assert prop.propeller_efficiency is not None
    return tw * v / prop.propeller_efficiency, warn


def _climb_loading(c: ClimbRate, ws: float, prop: Propulsion) -> tuple[float, list[str]]:
    rho = isa(c.altitude, c.delta_isa).density
    if c.airspeed is not None:
        return _flight_loading(
            ws, c.airspeed, rho, c.polar, 1.0, c.rate / c.airspeed, c.weight_fraction, c.lapse, prop
        )
    if c.cl_max is None:
        raise ValueError("best-rate climb constraint needs cl_max (sets the speed search bounds)")
    vs = math.sqrt(2 * c.weight_fraction * ws / (rho * c.cl_max))

    def f(v: float) -> float:
        return _flight_loading(
            ws, v, rho, c.polar, 1.0, c.rate / v, c.weight_fraction, c.lapse, prop
        )[0]

    res = minimize_scalar(f, bounds=(vs, 5 * vs), method="bounded", options={"xatol": 1e-8 * vs})
    warn = []
    if res.x > 4.99 * vs or res.x < 1.001 * vs:
        warn.append("best climb speed found at the search bound; constraint may be inaccurate")
    _, w2 = _flight_loading(
        ws, float(res.x), rho, c.polar, 1.0, c.rate / res.x, c.weight_fraction, c.lapse, prop
    )
    return float(res.fun), warn + w2


def _takeoff_loading(c: Takeoff, ws: float, prop: Propulsion) -> float:
    rho = isa(c.altitude, c.delta_isa).density
    vs = math.sqrt(2 * ws / (rho * c.cl_max))
    s_ref = 1.0  # per unit wing area: mass per area m/S = (W/S)/g

    def distance(loading: float) -> float:
        m = ws * s_ref / G0
        if prop.kind == "jet":
            thrust_w = loading * c.thrust_lapse  # T/W at the runway

            def thrust(_v: float) -> float:
                return thrust_w * ws * s_ref
        else:
            if prop.disk_loading is None or prop.k_loss is None:
                raise ValueError("prop takeoff constraint needs disk_loading and k_loss")
            p = loading * c.thrust_lapse * ws * s_ref  # shaft power for unit wing area
            area = ws * s_ref / prop.disk_loading

            def thrust(v: float) -> float:
                return actuator_disk_thrust_from_power(p, v, rho, area, prop.k_loss)

        def roll(v_lof: float):
            return ground_roll(
                mass=m,
                wing_area=s_ref,
                rho=rho,
                cl_ground=c.cl_ground,
                cd_ground=c.cd_ground,
                mu=c.mu,
                v_start=0.0,
                v_end=v_lof,
                thrust=thrust,
            )

        if c.metric == "ground_roll":
            return roll(c.min_v_liftoff_over_v_stall * vs).distance
        # climb-gradient thrust evaluated at the obstacle speed (documented approximation)
        tw_lof = thrust(c.v_obstacle_over_v_stall * vs) / (ws * s_ref)
        return takeoff_distance_torenbeek(
            v_stall=vs,
            thrust_to_weight=tw_lof,
            lift_to_drag_climb=c.lift_to_drag_climb,
            ground_roll_fn=roll,
            obstacle_height=c.obstacle_height,
            v_obstacle_over_v_stall=c.v_obstacle_over_v_stall,
            min_v_liftoff_over_v_stall=c.min_v_liftoff_over_v_stall,
        )["total_distance"]

    def g(log_loading: float) -> float:
        try:
            return distance(math.exp(log_loading)) - c.distance
        except ValueError:
            return math.inf  # cannot take off at this loading → too short of thrust

    lo, hi = math.log(1e-4), math.log(1e3 if prop.kind == "prop" else 10.0)
    # find a feasible upper bracket
    if not g(hi) < 0:
        raise ValueError(f"takeoff distance {c.distance} m not achievable at W/S={ws:.1f} N/m²")
    # move lo up until g(lo) > 0 (too little thrust)
    while g(lo) < 0:
        lo -= 2.0
    return math.exp(brentq(lambda x: g(x) if math.isfinite(g(x)) else 1e12, lo, hi, xtol=1e-12))


def required_loading(c: Constraint, ws: float, prop: Propulsion) -> tuple[float, list[str]]:
    """Required ``T_SL/W_TO`` (jet) or ``P_SL/W_TO`` (prop) for a horizontal-type constraint."""
    if isinstance(c, Takeoff):
        return _takeoff_loading(c, ws, prop), []
    if isinstance(c, ClimbRate):
        return _climb_loading(c, ws, prop)
    rho = isa(c.altitude, c.delta_isa).density
    if isinstance(c, Cruise):
        val, w = _flight_loading(
            ws, c.airspeed, rho, c.polar, 1.0, 0.0, c.weight_fraction, c.lapse * c.throttle, prop
        )
        return val, w
    if isinstance(c, ClimbGradient):
        vs = math.sqrt(2 * c.weight_fraction * ws / (rho * c.cl_max))
        v = c.airspeed_over_v_stall * vs
        n = math.sqrt(1 - c.gradient**2)
        return _flight_loading(
            ws,
            v,
            rho,
            c.polar,
            n,
            c.gradient,
            c.weight_fraction,
            c.lapse * c.operative_fraction,
            prop,
        )
    if isinstance(c, SustainedTurn):
        return _flight_loading(
            ws, c.airspeed, rho, c.polar, c.load_factor, 0.0, c.weight_fraction, c.lapse, prop
        )
    raise TypeError(f"{type(c).__name__} is a wing-loading limit, not a loading curve")


def max_wing_loading(c: Stall | Landing) -> float:
    """Upper wing-loading limit (N/m², at takeoff weight) of a stall or landing constraint."""
    rho = isa(c.altitude, c.delta_isa).density
    if isinstance(c, Stall):
        return 0.5 * rho * c.v_stall**2 * c.cl_max / c.weight_fraction

    def dist(vs: float) -> float:
        return (
            landing_distance_torenbeek(
                v_stall=vs,
                v_touchdown_over_v_stall=c.v_touchdown_over_v_stall,
                v_approach_over_v_stall=c.v_approach_over_v_stall,
                obstacle_height=c.obstacle_height,
                approach_angle=c.approach_angle,
                braking_deceleration_g=c.braking_deceleration_g,
                inertia_time=c.inertia_time,
            )["total_distance"]
            - c.distance
        )

    if dist(1e-3) > 0:
        raise ValueError("landing distance requirement below the zero-speed air distance")
    hi = 1.0
    while dist(hi) < 0:
        hi *= 2
    vs = brentq(dist, 1e-3, hi, xtol=1e-12)
    return 0.5 * rho * vs**2 * c.cl_max / c.weight_fraction


@dataclass
class ConstraintResult:
    wing_loading: np.ndarray  # N/m²
    curves: dict[str, np.ndarray]  # required loading per constraint (nan where undefined)
    limits: dict[str, float]  # max W/S per vertical constraint
    envelope: np.ndarray  # max of curves
    feasible: np.ndarray  # bool per W/S
    design_point: dict[str, float] | None
    loading_unit: str
    requirement_ids: dict[str, str | None]
    warnings: list[str]
    design_point_kind: str | None = None
    """``grid``, ``minimiser`` (interior minimum) or ``limit`` (stall/landing W/S limit)."""
    design_point_search_edge: tuple[str, float] | None = None
    """(``lower``/``upper``, one-sided d(loading)/d(W/S)) when the design point lies on the edge
    of the W/S search grid. A negative slope at the upper edge (positive at the lower) means the
    unconstrained optimum lies outside the searched range."""


def constraint_analysis(
    constraints: Sequence[Constraint], prop: Propulsion, wing_loading: Sequence[float]
) -> ConstraintResult:
    """Evaluate all constraints on a wing-loading grid and select a design point.

    Design point: the W/S (≤ every stall/landing limit) minimising the required-loading envelope
    — the grid minimum refined by bounded scalar minimisation, compared with the envelope at the
    binding W/S limit itself; exact ties go to the higher W/S (smaller wing).
    """
    ws = np.asarray(wing_loading, float)
    if ws.ndim != 1 or ws.size < 2 or np.any(ws <= 0):
        raise ValueError("wing_loading must be a 1-D array of positive values")
    names: list[str] = []
    curves: dict[str, np.ndarray] = {}
    limits: dict[str, float] = {}
    req: dict[str, str | None] = {}
    warnings: list[str] = []
    for i, c in enumerate(constraints):
        name = c.name or f"{type(c).__name__.lower()}_{i}"
        if name in req:
            raise ValueError(f"duplicate constraint name {name!r}")
        names.append(name)
        req[name] = c.requirement_id
        if isinstance(c, Stall | Landing):
            limits[name] = max_wing_loading(c)
            continue
        vals = np.full(ws.shape, np.nan)
        for j, w in enumerate(ws):
            try:
                vals[j], w_ = required_loading(c, float(w), prop)
                warnings.extend(f"{name} @ W/S={w:.0f}: {m}" for m in w_)
            except ValueError as e:
                warnings.append(f"{name} @ W/S={w:.0f}: {e}")
        curves[name] = vals
    ws_max = min(limits.values(), default=math.inf)
    env = np.nanmax(np.vstack(list(curves.values())), axis=0) if curves else np.zeros_like(ws)
    feasible = (ws <= ws_max) & np.isfinite(env)
    dp: dict[str, float] | None = None
    design_kind: str | None = None
    edge: tuple[str, float] | None = None
    if np.any(feasible) and curves:

        def envelope_at(w: float) -> float:
            return max(
                required_loading(c, w, prop)[0]
                for c in constraints
                if not isinstance(c, Stall | Landing)
            )

        idx = np.where(feasible)[0]
        best = int(idx[np.argmin(env[idx])])
        lo = float(ws[max(best - 1, 0)])
        hi = float(min(ws[min(best + 1, ws.size - 1)], ws_max))
        cands: list[tuple[float, float]] = [(float(env[best]), float(ws[best]))]
        if hi > lo:
            r = minimize_scalar(
                envelope_at, bounds=(lo, hi), method="bounded", options={"xatol": 1e-10 * hi}
            )
            cands.append((float(r.fun), float(r.x)))
        if math.isfinite(ws_max) and ws_max >= ws[0]:
            try:
                cands.append((envelope_at(ws_max), ws_max))
            except ValueError:
                pass
        # lowest loading; exact ties go to the higher wing loading (smaller wing)
        l_dp, w_dp = min(cands, key=lambda c: (c[0], -c[1]))
        dp = {"wing_loading": w_dp, "loading": l_dp}
        # numerical error of the design point (see _design_point_errors)
        if math.isfinite(ws_max) and w_dp == ws_max:
            binding = min(limits, key=lambda k: limits[k])
            kind, dw = (
                "limit",
                _limit_error(
                    next(c for c, n in zip(constraints, names, strict=True) if n == binding), w_dp
                ),
            )
        elif w_dp == float(ws[best]) and l_dp == float(env[best]):
            kind, dw = "grid", 0.0
        else:
            # scipy's bounded Brent stops when the minimum is bracketed within
            # 2·(sqrt(2.2e-16)·|x| + xatol/3) of the returned x (_minimize_scalar_bounded)
            kind, dw = "minimiser", 2 * (math.sqrt(2.2e-16) * abs(w_dp) + 1e-10 * hi / 3)
        dp.update(_design_point_errors(envelope_at, w_dp, l_dp, dw))
        design_kind = kind
        # a design point on the edge of the W/S search range is a true minimum only if the
        # envelope rises beyond it; record the one-sided slope there (checked by callers)
        if kind != "limit" and w_dp in (float(ws[0]), float(ws[-1])):
            upper = w_dp == float(ws[-1])
            h = 1e-6 * w_dp
            inner = w_dp - h if upper else w_dp + h
            try:
                slope = (l_dp - envelope_at(inner)) / (w_dp - inner)
            except ValueError:
                slope = math.nan
            edge = ("upper", slope) if upper else ("lower", slope)
    elif not curves and math.isfinite(ws_max):
        binding = min(limits, key=lambda k: limits[k])
        c_b = next(c for c, n in zip(constraints, names, strict=True) if n == binding)
        dp = {
            "wing_loading": ws_max,
            "loading": 0.0,
            "wing_loading_error": _limit_error(c_b, ws_max),
            "loading_error": 0.0,
        }
        design_kind = "limit"
    return ConstraintResult(
        ws,
        curves,
        limits,
        env,
        feasible,
        dp,
        "W/N" if prop.kind == "prop" else "N/N",
        req,
        warnings,
        design_kind,
        edge,
    )


#: Relative error of one evaluation of a required-loading curve: the takeoff curve is a Brent
#: root on ln(loading) with xtol 1e-12 (≤ 1e-12 + 4ε|ln L| relative in L) of a ground roll
#: integrated by quad with epsrel 1e-12; climb curves are bounded minimisations over speed whose
#: value error is second order in the speed tolerance (≈ 1e-15); the rest are closed forms.
CURVE_EVAL_RTOL = 2e-12


def _limit_error(c: Constraint, ws_limit: float) -> float:
    """Numerical error (N/m²) of a stall or landing wing-loading limit."""
    eps = float(np.finfo(float).eps)
    if isinstance(c, Landing):
        # W/S ∝ V_S²; V_S is a Brent root with xtol 1e-12 m/s (+ 4ε|V_S| relative)
        rho = isa(c.altitude, c.delta_isa).density
        vs = math.sqrt(2 * c.weight_fraction * ws_limit / (rho * c.cl_max))
        return 2 * ws_limit * (1e-12 + 4 * eps * vs) / vs
    return 8 * eps * ws_limit  # closed form ½ρV²C_L/β: a few rounded operations


def _design_point_errors(
    envelope_at: Callable[[float], float], w: float, loading: float, dw: float
) -> dict[str, float]:
    """Perturbation study of the design point: the required loading re-evaluated at
    ``w ± dw`` (the wing-loading numerical error) bounds the loading's sensitivity to it, plus
    the curves' own evaluation error ``CURVE_EVAL_RTOL``. At a smooth interior minimum the
    first term is second order; at a kink (two curves crossing) or a limit it is |slope|·dw."""
    pert = 0.0
    if dw > 0:
        for x in (w - dw, w + dw):
            try:
                pert = max(pert, abs(envelope_at(x) - loading))
            except ValueError:
                pass
    return {
        "wing_loading_error": dw,
        "loading_error": pert + CURVE_EVAL_RTOL * abs(loading),
    }


def feasibility_report(
    result: ConstraintResult,
    constraints: Sequence[Constraint],
    prop: Propulsion,
    wing_loading: float,
    loading: float,
) -> list[dict[str, object]]:
    """Margins of an actual design (``W_TO/S``, ``P_SL/W_TO`` or ``T_SL/W_TO``) per constraint.

    ``margin`` > 0 means satisfied: for limits ``1 − (W/S)/(W/S)_max``; for curves
    ``loading/required − 1``.
    """
    rows: list[dict[str, object]] = []
    for i, c in enumerate(constraints):
        name = c.name or f"{type(c).__name__.lower()}_{i}"
        if isinstance(c, Stall | Landing):
            lim = max_wing_loading(c)
            margin = 1 - wing_loading / lim
            rows.append(
                {
                    "constraint": name,
                    "requirement_id": c.requirement_id,
                    "type": "wing_loading_limit",
                    "limit": lim,
                    "actual": wing_loading,
                    "margin": margin,
                    "satisfied": margin >= 0,
                }
            )
        else:
            try:
                need, _ = required_loading(c, wing_loading, prop)
                margin = loading / need - 1
                rows.append(
                    {
                        "constraint": name,
                        "requirement_id": c.requirement_id,
                        "type": "loading",
                        "required": need,
                        "actual": loading,
                        "margin": margin,
                        "satisfied": margin >= 0,
                    }
                )
            except ValueError as e:
                rows.append(
                    {
                        "constraint": name,
                        "requirement_id": c.requirement_id,
                        "type": "loading",
                        "required": math.inf,
                        "actual": loading,
                        "margin": -math.inf,
                        "satisfied": False,
                        "error": str(e),
                    }
                )
    return rows
