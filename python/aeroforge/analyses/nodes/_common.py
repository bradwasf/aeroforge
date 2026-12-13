"""Shared helpers for analysis graph nodes: model access and propulsion-model construction."""

from __future__ import annotations

import math
from typing import Annotated, Any

import numpy as np
from pydantic import BaseModel, ConfigDict

from aeroforge.analyses._atmosphere import G0, dynamic_viscosity, isa
from aeroforge.analyses.propulsion.models import (
    ActuatorDiskPropeller,
    ElectricPropulsion,
    PistonPropulsion,
    PropulsionModel,
)
from aeroforge.graph import NodeContext
from aeroforge.model import Wing, mac_leading_edge, mean_aerodynamic_chord, planform_area, span
from aeroforge.model.quantity import Q

M = Annotated[float, Q("m")]
M2 = Annotated[float, Q("m^2")]
KG = Annotated[float, Q("kg")]
N = Annotated[float, Q("N")]
W = Annotated[float, Q("W")]
MPS = Annotated[float, Q("m/s")]
PA = Annotated[float, Q("Pa")]
ONE = Annotated[float, Q("1")]
S = Annotated[float, Q("s")]
J = Annotated[float, Q("J")]
RAD = Annotated[float, Q("rad")]
INERTIA = Annotated[float, Q("kg*m^2")]

#: AeroSandbox's default propeller "coefficient of performance" (propulsion_propeller.py),
#: used as the default momentum-theory loss factor. An unvalidated assumption.
DEFAULT_K_LOSS = 0.8

REFERENCE_READS = ("/geometry/reference", "/geometry/wings/*")
PROPULSION_READS = ("/propulsion/engines", "/geometry/rotors", "/propulsion/energy")


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReferenceGeometry(Frozen):
    area: M2
    span: M
    mac: M
    mac_le_x: M
    source: str


def reference_geometry(ctx: NodeContext) -> ReferenceGeometry:
    """Reference values from ``/geometry/reference`` or, if absent, the (single) main wing."""
    ref = ctx.read("/geometry/reference")
    wings = ctx.match("/geometry/wings/*")
    mains = [(p, w) for p, w in wings.items() if w.get("role") == "main_wing"]
    if len(mains) != 1 and ref is None:
        raise ValueError("need geometry.reference or exactly one main_wing")
    if mains:
        wing = Wing.model_validate(mains[0][1])
        le = mac_leading_edge(wing)
        mac_w, s_w, b_w = mean_aerodynamic_chord(wing), planform_area(wing), span(wing)
    if ref is not None:
        if not mains:
            raise ValueError("main wing needed for the MAC leading-edge position")
        return ReferenceGeometry(
            area=ref["area"],
            span=ref["span"],
            mac=ref["chord"],
            mac_le_x=le[0],
            source="geometry.reference (MAC LE from main wing)",
        )
    return ReferenceGeometry(
        area=s_w, span=b_w, mac=mac_w, mac_le_x=le[0], source="main wing planform"
    )


def propulsion_model(
    ctx: NodeContext, k_loss: float, delta_isa: float = 0.0
) -> tuple[PropulsionModel, list[dict[str, Any]], list[str]]:
    """Propulsion model from the canonical model: every powered propeller rotor with its
    piston or electric powertrain, momentum-theory propeller with ``k_loss``.

    All powered propellers must be identical (same engine and radius); returns the combined
    model (``n_engines``), per-installation positions/axes, and assumption notes.
    """
    engines = ctx.read("/propulsion/engines") or {}
    rotors = ctx.read("/geometry/rotors") or {}
    props = [
        (rid, r)
        for rid, r in sorted(rotors.items())
        if r["role"] == "propeller" and r.get("powertrain")
    ]
    if not props:
        raise ValueError("no powered propeller rotors in the model (jets need a user lapse model)")
    notes = [
        f"propeller: actuator-disk momentum theory with loss factor k_loss={k_loss} (assumption)",
        "direct drive: propeller speed = engine max_rotation_speed unless the rotor sets "
        "rotation_speed_max (used only for torque)",
        "throttle = fraction of available shaft power",
    ]
    installs = []
    sig = set()
    built: PropulsionModel | None = None
    for rid, r in props:
        e = engines[r["powertrain"]]
        omega = r.get("rotation_speed_max") or e.get("max_rotation_speed") or 0.0
        prop = ActuatorDiskPropeller(diameter=2 * r["radius"], k_loss=k_loss, rotation_speed=omega)
        sig.add((e["type"], e.get("max_power"), r["radius"], e.get("bsfc"), e.get("efficiency")))
        if e["type"] == "piston":
            if e.get("bsfc") is None:
                raise ValueError(f"engine {r['powertrain']!r}: bsfc is required for fuel flow")
            built = PistonPropulsion(
                e["max_power"], e["bsfc"], prop, n_engines=len(props), delta_isa=delta_isa
            )
            notes.append(
                "piston: Gagg–Ferrar lapse (Gudmundsson 2014 eq. 7-16 via SUAVE), constant BSFC"
            )
        elif e["type"] == "electric":
            built = ElectricPropulsion(
                e["max_power"], e["efficiency"], prop, n_engines=len(props), delta_isa=delta_isa
            )
            notes.append("electric: no altitude lapse; model efficiency = battery-to-shaft")
        else:
            raise ValueError(f"engine type {e['type']!r} has no verified lapse model in analyses")
        hub = r["hub"]
        installs.append(
            {"id": rid, "position_struct": list(hub), "thrust_axis_struct": list(r["spin_axis"])}
        )
    if len(sig) != 1:
        raise ValueError("propulsion node supports identical powered propellers only")
    assert built is not None
    if any(not math.isclose(abs(i["thrust_axis_struct"][0]), 1.0) for i in installs):
        notes.append("thrust axis not along x: performance uses the full thrust as axial force")
    return built, installs, notes


def total_fuel_mass(ctx: NodeContext) -> float:
    tanks = (ctx.read("/propulsion/energy") or {}).get("fuel_tanks", {})
    return float(sum(t["usable_volume"] * t["density"] for t in tanks.values()))


def usable_battery_energy(ctx: NodeContext) -> float:
    bats = (ctx.read("/propulsion/energy") or {}).get("batteries", {})
    return float(sum(b["energy"] * b.get("usable_fraction", 1.0) for b in bats.values()))


#: Relative slack of every analyses domain check (validity flags): 16 ε ≈ 3.6e-15.
#: A value derived from a domain bound by a short chain of floating-point operations can exceed
#: it by rounding alone, e.g. C_L = 2mg/(ρSV²) evaluated at V_stall = sqrt(2mg/(ρS C_Lmax)):
#: about a dozen correctly rounded operations (each ≤ ε/2 relative), with the square of the
#: rounded square root doubling that error, bound the round trip by ≈ 8 ε. 16 ε covers it with
#: a factor 2 and is still 1e-12 times smaller than any physically meaningful excursion.
DOMAIN_RTOL = 16 * float(np.finfo(float).eps)


def flag_range(
    ctx: NodeContext,
    parameter: str,
    value: float,
    lo: float | None,
    hi: float | None,
    message: str,
) -> bool:
    """``ctx.flag_domain`` with the stated bounds, ignoring excursions within ``DOMAIN_RTOL``.

    Returns True when ``value`` is inside the (slackened) domain. The flag, when raised, records
    the unslackened bounds.
    """
    lo_s = None if lo is None or not math.isfinite(lo) else lo - DOMAIN_RTOL * abs(lo)
    hi_s = None if hi is None or not math.isfinite(hi) else hi + DOMAIN_RTOL * abs(hi)
    inside = (lo_s is None or value >= lo_s) and (hi_s is None or value <= hi_s)
    if inside:
        return True
    ctx.flag_domain(
        parameter,
        value,
        None if lo is None or not math.isfinite(lo) else lo,
        None if hi is None or not math.isfinite(hi) else hi,
        message=message,
    )
    return False


def check_flight_condition(
    ctx: NodeContext,
    polar: Any,
    label: str,
    *,
    mass: float,
    airspeed: float,
    altitude: float,
    wing_area: float,
    delta_isa: float = 0.0,
    cl_upper: float | None = None,
    cl_max: float | None = None,
    cl_value: float | None = None,
    check_cl: bool = True,
) -> bool:
    """Flag a quasi-steady level-flight condition outside the drag polar's validity domain.

    Checks (each raises a domain validity flag): ``C_L = m g/(q S)`` inside the polar's fitted C_L range
    (upper end ``cl_upper`` if given, else the fit maximum); ``C_L ≤ cl_max`` (below stall)
    when ``cl_max`` is given; Mach ``V/a`` inside the polar's ``mach_range`` and Reynolds number
    ``ρ V L/μ`` (``L`` = the sweep's reference length, Sutherland viscosity) inside its
    ``reynolds_range`` when the polar states them. ``polar`` is the polar node's output.

    ``cl_value`` (e.g. a ground-roll C_L): check only that C_L against the fit range; the
    flight condition arguments are then ignored. ``check_cl=False`` checks only Mach and Re
    (for a speed that does not evaluate the polar, e.g. V_stall from C_Lmax).

    Returns True when no flag was raised.
    """
    n_flags = len(ctx.validity)
    lo, hi = polar.cl_fit_min, polar.cl_fit_max if cl_upper is None else cl_upper
    if cl_value is not None:
        flag_range(
            ctx,
            f"CL@{label}",
            cl_value,
            lo,
            hi,
            f"{label}: C_L={cl_value:.3f} outside polar fit range [{lo:.3f}, {hi:.3f}]",
        )
        return len(ctx.validity) == n_flags
    atm = isa(altitude, delta_isa)
    q = 0.5 * atm.density * airspeed * airspeed
    cl = mass * G0 / (q * wing_area)
    if check_cl:
        flag_range(
            ctx,
            f"CL@{label}",
            cl,
            lo,
            hi,
            f"{label}: C_L={cl:.3f} outside polar fit range [{lo:.3f}, {hi:.3f}]",
        )
    if check_cl and cl_max is not None:
        flag_range(
            ctx,
            f"CL/CLmax@{label}",
            cl,
            None,
            cl_max,
            f"{label}: C_L={cl:.3f} above C_Lmax={cl_max:.3f} (airspeed below stall)",
        )
    mr = getattr(polar, "mach_range", None)
    if mr is not None:
        mach = airspeed / atm.speed_of_sound
        flag_range(
            ctx,
            f"Mach@{label}",
            mach,
            mr[0],
            mr[1],
            f"{label}: Mach {mach:.3f} outside polar validity [{mr[0]:.3f}, {mr[1]:.3f}]",
        )
    rr = getattr(polar, "reynolds_range", None)
    if rr is not None:
        re = atm.density * airspeed * polar.reynolds_ref_length / dynamic_viscosity(atm.temperature)
        flag_range(
            ctx,
            f"Re@{label}",
            re,
            rr[0],
            rr[1],
            f"{label}: Reynolds number {re:.3g} outside polar validity [{rr[0]:.3g}, {rr[1]:.3g}]",
        )
    return len(ctx.validity) == n_flags


def outside_domain_estimates(out: Any, path: str = "") -> list[str]:
    """Paths of every accuracy estimate (an object with a ``validity`` field) inside an upstream
    node's output whose validity is ``outside_domain``."""
    if isinstance(out, BaseModel):
        found = []
        if getattr(out, "validity", None) == "outside_domain" and hasattr(out, "value"):
            found.append(path or "/")
        for name in type(out).model_fields:
            found += outside_domain_estimates(getattr(out, name), f"{path}/{name}")
        return found
    if isinstance(out, (list, tuple)):
        return [p for i, v in enumerate(out) for p in outside_domain_estimates(v, f"{path}/{i}")]
    if isinstance(out, dict):
        return [p for k, v in out.items() for p in outside_domain_estimates(v, f"{path}/{k}")]
    return []


def inherit_upstream_validity(ctx: NodeContext, input_name: str, out: Any) -> bool:
    """Propagate an upstream node's ``outside_domain`` status to downstream outputs.

    If any estimate in ``out`` (the output of the node connected to ``input_name``) is
    ``outside_domain``, raise a domain flag ``upstream:<input_name>`` on this node, so that its
    own estimates computed from that input are marked ``outside_domain`` too. Returns True when
    the input is inside its domain (no flag).
    """
    bad = outside_domain_estimates(out)
    if not bad:
        return True
    ctx.flag_domain(
        f"upstream:{input_name}",
        None,
        message=f"input {input_name!r} is outside its validity domain (outside_domain "
        f"estimates: {', '.join(bad)}); results computed from it inherit outside_domain",
    )
    return False
