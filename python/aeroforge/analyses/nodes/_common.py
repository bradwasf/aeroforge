"""Shared helpers for analysis graph nodes: model access and propulsion-model construction."""

from __future__ import annotations

import math
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict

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
