"""Graph nodes for multirotor (quadcopter) analyses: hover, endurance, forward flight and
control allocation (:mod:`aeroforge.analyses.multirotor`).

The canonical model supplies the vehicle: lift rotors (``role = lift_rotor``: hub, spin axis,
sense of rotation, radius), the mass (``max_takeoff_mass`` and the mass items for the CG),
electric powertrains (motor efficiency, batteries) and battery energy. The **measured static
rotor map** (``C_T``, ``C_P`` against rotor speed) is a node setting, with its source: the
canonical rotor carries blade geometry, not test data, and the maps are the measurement these
analyses rest on. The map's diameter must equal the rotors' diameter (relative 1e-6).

All lift rotors are taken as identical and their thrust as shared equally in hover; nodes
refuse models with rotors of different radius.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, model_validator

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.multirotor.allocation import (
    RotorLayout,
    allocate,
    attainable_moment_set,
    effectiveness_matrix,
    moment_limits_at_thrust,
)
from aeroforge.analyses.multirotor.endurance import electrical_power, endurance
from aeroforge.analyses.multirotor.forward_flight import RotorDrag, forward_flight
from aeroforge.analyses.multirotor.hover import hover
from aeroforge.analyses.multirotor.rotor_map import MapRangeError, StaticRotorMap
from aeroforge.analyses.nodes._common import (
    KG,
    MPS,
    ONE,
    PA,
    RAD,
    Frozen,
    J,
    N,
    S,
    W,
    inherit_upstream_validity,
)
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

__all__ = [
    "MultirotorAllocationNode",
    "MultirotorEnduranceNode",
    "MultirotorForwardFlightNode",
    "MultirotorHoverNode",
    "RotorMapSettings",
]

RADPS = Annotated[float, Q("rad/s")]
NM = Annotated[float, Q("N*m")]
N_PER_W = Annotated[float, Q("N/W")]
KG_M3 = Annotated[float, Q("kg/m^3")]
M_ = Annotated[float, Q("m")]
PER_M = Annotated[float, Q("1/m")]

ROTOR_READS = ("/geometry/rotors",)
MASS_READS = ("/mass",)
STRUCT_TO_BODY = np.diag([-1.0, 1.0, -1.0])


class RotorMapSettings(Frozen):
    """Measured static rotor map (propeller convention, :class:`StaticRotorMap`)."""

    diameter: float = Field(gt=0.0)
    """True rotor diameter the coefficients refer to, m."""
    rpm: list[float]
    """Strictly increasing rotor speeds, rev/min."""
    ct: list[float]
    cp: list[float]
    source: str = Field(min_length=1)
    """Citation (document, page, table) of the measurement."""
    kind: Literal["isolated_propeller", "installed"] = "isolated_propeller"

    def build(self) -> StaticRotorMap:
        return StaticRotorMap(
            self.diameter, tuple(self.rpm), tuple(self.ct), tuple(self.cp), self.source, self.kind
        )


def _lift_rotors(ctx: NodeContext) -> dict[str, dict]:
    rotors = ctx.read("/geometry/rotors") or {}
    lift = {k: v for k, v in sorted(rotors.items()) if v.get("role") == "lift_rotor"}
    if len(lift) < 2:
        raise ValueError("multirotor analyses need at least two rotors with role 'lift_rotor'")
    radii = {round(float(r["radius"]), 12) for r in lift.values()}
    if len(radii) != 1:
        raise ValueError(f"lift rotors must be identical; radii differ: {sorted(radii)}")
    return lift


def _checked_map(st: RotorMapSettings, lift: dict[str, dict]) -> StaticRotorMap:
    rmap = st.build()
    d_model = 2.0 * float(next(iter(lift.values()))["radius"])
    if abs(rmap.diameter - d_model) > 1e-6 * d_model:
        raise ValueError(
            f"rotor map diameter {rmap.diameter} m differs from the model's lift-rotor diameter "
            f"{d_model} m; the coefficients would be applied to the wrong disk"
        )
    return rmap


def _mass(ctx: NodeContext) -> float:
    m = ctx.read("/mass/max_takeoff_mass")
    if m is None:
        raise ValueError("mass.max_takeoff_mass is required (hover weight)")
    return float(m)


def _map_notes(rmap: StaticRotorMap) -> list[str]:
    notes = [f"rotor map: {rmap.kind}, {rmap.rpm_min:.0f}–{rmap.rpm_max:.0f} rpm; {rmap.source}"]
    if rmap.kind == "isolated_propeller":
        notes.append(
            "isolated-propeller map: installation effects (arm and body blockage, rotor-rotor "
            "interference) are not included"
        )
    notes.append(
        "coefficients assumed independent of density and Reynolds number when used at "
        "another atmosphere than the measurement's"
    )
    return notes


# --- hover -------------------------------------------------------------------------------------
class HoverSettings(Frozen):
    rotor_map: RotorMapSettings
    altitude: float = 0.0
    """Geometric altitude, m (US 1976)."""
    delta_isa: float = 0.0
    """Temperature offset, K."""


class HoverOutput(Frozen):
    n_rotors: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    mass: KG
    density: KG_M3
    thrust_per_rotor: N
    omega: RADPS
    """Rotor speed, rad/s (rpm = 30 ω/π)."""
    ct: ONE
    cp: ONE
    ct_rotorcraft: ONE
    cp_rotorcraft: ONE
    torque_per_rotor: NM
    shaft_power_per_rotor: W
    total_shaft_power: W
    induced_velocity: MPS
    ideal_power_per_rotor: W
    figure_of_merit: ONE
    """``P_ideal/P`` (momentum theory over measured power)."""
    figure_of_merit_coefficients: ONE
    """``√(2/π) C_T^{3/2}/C_P``: the same quantity from the coefficients (check A1)."""
    tip_speed: MPS
    disk_loading: PA
    power_loading: N_PER_W
    map_kind: str
    notes: list[str]
    validity: str = "unvalidated"
    model_uncertainty_basis: str = (
        "the measured rotor map's own uncertainty (see its source); thrust shared equally, no "
        "interference, download or ground effect; see validation/reports/multirotor.md B1–B3"
    )
    numerical_error_method: str = (
        "rotor speed by Brent root on the interpolated map (xtol 1e-13·rpm_max): negligible"
    )


def _hover(ctx: NodeContext, st: HoverSettings) -> HoverOutput:
    lift = _lift_rotors(ctx)
    rmap = _checked_map(st.rotor_map, lift)
    mass = _mass(ctx)
    rho = isa(st.altitude, st.delta_isa).density
    n = len(lift)
    try:
        h = hover(mass, n, rmap, rho)
    except MapRangeError as e:
        ctx.flag_domain("thrust_per_rotor", mass * G0 / n, message=str(e), severity="error")
        raise
    notes = _map_notes(rmap)
    notes.append(f"weight shared equally by {n} lift rotors (assumption)")
    return HoverOutput(
        n_rotors=n,
        mass=mass,
        density=rho,
        thrust_per_rotor=h.thrust,
        omega=h.omega,
        ct=h.ct,
        cp=h.cp,
        ct_rotorcraft=h.ct_rotorcraft,
        cp_rotorcraft=h.cp_rotorcraft,
        torque_per_rotor=h.torque,
        shaft_power_per_rotor=h.shaft_power,
        total_shaft_power=h.total_shaft_power,
        induced_velocity=h.induced_velocity,
        ideal_power_per_rotor=h.ideal_power,
        figure_of_merit=h.figure_of_merit,
        figure_of_merit_coefficients=h.figure_of_merit_coefficients,
        tip_speed=h.tip_speed,
        disk_loading=h.disk_loading,
        power_loading=h.power_loading,
        map_kind=rmap.kind,
        notes=notes,
    )


class MultirotorHoverNode(AnalysisNode):
    type_id = "multirotor.hover"
    version = "1"
    reads = ("/mass/max_takeoff_mass", *ROTOR_READS)
    produces = HoverOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = HoverSettings

    def run(self, ctx: NodeContext) -> HoverOutput:
        st = HoverSettings.model_validate(ctx.settings)
        if st.rotor_map.kind == "isolated_propeller":
            ctx.warn("isolated-propeller rotor map: installed thrust and power may differ")
        return _hover(ctx, st)


# --- endurance ---------------------------------------------------------------------------------
class EnduranceSettings(Frozen):
    avionics_power: float = Field(0.0, ge=0.0)
    """Electrical power not delivered to the motors (electronics, radio, LEDs), W."""
    avionics_power_source: str = ""
    efficiency: float | None = Field(None, gt=0.0, le=1.0)
    """Battery-to-shaft efficiency (ESC × motor); default: the lift-rotor motors' efficiency."""
    efficiency_source: str = ""

    @model_validator(mode="after")
    def _sources(self) -> EnduranceSettings:
        if self.avionics_power > 0 and not self.avionics_power_source.strip():
            raise ValueError("avionics_power needs avionics_power_source")
        if self.efficiency is not None and not self.efficiency_source.strip():
            raise ValueError("efficiency needs efficiency_source")
        return self


class EnduranceOutput(Frozen):
    usable_energy: J
    efficiency: ONE
    avionics_power: W
    shaft_power: W
    electrical_power: W
    endurance: S
    batteries: list[str]
    notes: list[str]
    validity: str = "unvalidated"
    model_uncertainty_basis: str = (
        "constant power over the discharge (no voltage sag, no capacity-rate effect, usable "
        "fraction as given); see validation/reports/multirotor.md B5"
    )
    numerical_error_method: str = "closed form: E_usable/P_el (exact)"


class MultirotorEnduranceNode(AnalysisNode):
    type_id = "multirotor.endurance"
    version = "1"
    needs = ("hover",)
    reads = (*ROTOR_READS, "/propulsion/engines", "/propulsion/energy")
    produces = EnduranceOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = EnduranceSettings

    def run(self, ctx: NodeContext) -> EnduranceOutput:
        st = EnduranceSettings.model_validate(ctx.settings)
        hv = ctx.input("hover")
        inherit_upstream_validity(ctx, "hover", hv)
        lift = _lift_rotors(ctx)
        engines = ctx.read("/propulsion/engines") or {}
        energy = ctx.read("/propulsion/energy") or {}
        bats_all = energy.get("batteries") or {}
        etas, bats = set(), set()
        for rid, r in lift.items():
            eid = r.get("powertrain")
            if not eid or eid not in engines or engines[eid].get("type") != "electric":
                raise ValueError(f"lift rotor {rid!r} needs an electric powertrain")
            etas.add(float(engines[eid]["efficiency"]))
            bats.update(engines[eid].get("batteries") or [])
        if not bats:
            raise ValueError("the lift-rotor motors reference no batteries")
        missing = sorted(b for b in bats if b not in bats_all)
        if missing:
            raise ValueError(f"batteries not defined in propulsion.energy: {missing}")
        notes = [
            "constant electrical power at the hover point for the whole discharge (assumption)",
            "usable energy = Σ battery energy × usable_fraction",
        ]
        if st.efficiency is not None:
            eta = st.efficiency
            notes.append(f"efficiency {eta:.4g} from settings: {st.efficiency_source}")
        else:
            if len(etas) != 1:
                raise ValueError(f"lift-rotor motors have different efficiencies {sorted(etas)}")
            eta = etas.pop()
            notes.append(f"efficiency {eta:.4g} from the motors' canonical efficiency")
        if st.avionics_power > 0:
            notes.append(f"avionics power {st.avionics_power:.4g} W: {st.avionics_power_source}")
        else:
            ctx.warn("avionics power 0 W: electronics consumption not included")
        e_us = sum(
            float(bats_all[b]["energy"]) * float(bats_all[b].get("usable_fraction", 1.0))
            for b in sorted(bats)
        )
        p_shaft = float(hv.total_shaft_power)  # type: ignore[attr-defined]
        p_el = electrical_power(p_shaft, eta, st.avionics_power)
        return EnduranceOutput(
            usable_energy=e_us,
            efficiency=eta,
            avionics_power=st.avionics_power,
            shaft_power=p_shaft,
            electrical_power=p_el,
            endurance=endurance(e_us, p_el),
            batteries=sorted(bats),
            notes=notes,
        )


# --- forward flight ----------------------------------------------------------------------------
class RotorDragSettings(Frozen):
    kappa_perp: float = Field(0.0, le=0.0)
    """In-plane drag per (rotor-speed sum × in-plane air velocity), kg/rad (≤ 0)."""
    kappa_par: float = Field(0.0, le=0.0)
    """Axial counterpart, kg/rad (≤ 0)."""
    max_speed: float = Field(math.inf, gt=0.0)
    """Highest airspeed of the identification, m/s (results above are flagged)."""
    source: str = ""


class ForwardFlightSettings(Frozen):
    rotor_map: RotorMapSettings
    airspeeds: list[float] = Field(default_factory=lambda: [0.0, 1.0, 2.0, 3.0, 4.0])
    """Level-flight true airspeeds, m/s."""
    parasite_drag_area: float = Field(ge=0.0)
    """Body drag area ``C_D A``, m²."""
    parasite_drag_area_source: str = Field(min_length=1)
    rotor_drag: RotorDragSettings | None = None
    mu_max: float = Field(0.1, gt=0.0)
    """Advance ratio above which the static map is flagged as outside its domain."""
    altitude: float = 0.0
    delta_isa: float = 0.0


class ForwardFlightRow(Frozen):
    airspeed: MPS
    pitch: RAD | None = None
    thrust_per_rotor: N | None = None
    omega: RADPS | None = None
    advance_ratio: ONE | None = None
    induced_velocity: MPS | None = None
    parasite_drag: N | None = None
    rotor_drag_x: N | None = None
    total_induced_power: W | None = None
    total_profile_power: W | None = None
    total_shaft_power: W | None = None
    flags: list[str] = Field(default_factory=list)
    error: str | None = None


class ForwardFlightOutput(Frozen):
    rows: list[ForwardFlightRow]
    min_power_airspeed: MPS | None
    """Airspeed of the lowest total shaft power among the converged rows (grid value)."""
    notes: list[str]
    validity: str = "unvalidated"
    model_uncertainty_basis: str = (
        "unquantified: no published forward-flight power data for the reference vehicle "
        "(validation/reports/multirotor.md B7); static map used in edgewise flow up to mu_max"
    )
    numerical_error_method: str = (
        "trim residual ≤ 1e-12 m g (damped Newton), induced velocity by safeguarded Newton to "
        "rounding: negligible"
    )


class MultirotorForwardFlightNode(AnalysisNode):
    type_id = "multirotor.forward_flight"
    version = "1"
    reads = ("/mass/max_takeoff_mass", *ROTOR_READS)
    produces = ForwardFlightOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = ForwardFlightSettings

    def run(self, ctx: NodeContext) -> ForwardFlightOutput:
        st = ForwardFlightSettings.model_validate(ctx.settings)
        lift = _lift_rotors(ctx)
        rmap = _checked_map(st.rotor_map, lift)
        mass = _mass(ctx)
        rho = isa(st.altitude, st.delta_isa).density
        drag = None
        if st.rotor_drag is not None:
            rd = st.rotor_drag
            drag = RotorDrag(rd.kappa_perp, rd.kappa_par, rd.max_speed, rd.source)
        notes = [
            *_map_notes(rmap),
            "edgewise momentum theory (Glauert inflow) with the static map's C_T(Ω), C_P(Ω)",
            "profile power P0 (1 + μ²) with P0 from the static map at hover; H-force via the "
            "rotor-drag term only",
            f"parasite drag area {st.parasite_drag_area} m²: {st.parasite_drag_area_source}",
        ]
        if drag is None or (drag.kappa_perp == 0 and drag.kappa_par == 0):
            ctx.warn("no rotor drag model: in-plane rotor drag (H-force) omitted")
        else:
            notes.append(f"rotor drag: {drag.source}")
        rows = []
        for v in st.airspeeds:
            try:
                p = forward_flight(
                    mass, len(lift), rmap, rho, v, st.parasite_drag_area, drag, st.mu_max
                )
            except (MapRangeError, ValueError, ArithmeticError) as e:
                ctx.flag_domain(f"airspeed={v}", v, message=str(e), severity="error")
                rows.append(ForwardFlightRow(airspeed=v, error=str(e)))
                continue
            for f in p.flags:
                ctx.flag_domain(f"airspeed={v}", v, message=f)
            rows.append(
                ForwardFlightRow(
                    airspeed=v,
                    pitch=p.pitch,
                    thrust_per_rotor=p.thrust,
                    omega=p.omega,
                    advance_ratio=p.advance_ratio,
                    induced_velocity=p.induced_velocity,
                    parasite_drag=p.parasite_drag,
                    rotor_drag_x=p.rotor_drag_x,
                    total_induced_power=p.total_induced_power,
                    total_profile_power=p.total_profile_power,
                    total_shaft_power=p.total_shaft_power,
                    flags=list(p.flags),
                )
            )
        ok = [r for r in rows if r.total_shaft_power is not None]
        best = min(ok, key=lambda r: r.total_shaft_power).airspeed if ok else None  # type: ignore[arg-type, return-value]
        if best is not None and best == max(r.airspeed for r in ok):
            notes.append(
                "lowest power at the highest airspeed computed: the minimum-power speed may lie "
                "above the grid"
            )
        return ForwardFlightOutput(rows=rows, min_power_airspeed=best, notes=notes)


# --- control allocation ------------------------------------------------------------------------
class AllocationSettings(Frozen):
    rotor_map: RotorMapSettings
    strategy: Literal["clip", "firmware_cap", "yaw_first"] = "yaw_first"
    thrust_min: float = Field(0.0, ge=0.0)
    """Lowest thrust per rotor, N (default 0: motor stopped)."""
    thrust_max: float | None = Field(None, gt=0.0)
    """Highest thrust per rotor, N (default: the map's highest measured point)."""
    torque_per_thrust: float | None = Field(None, gt=0.0)
    """Reaction torque per thrust ``dQ/dT``, m (default: local slope of the map at hover)."""
    demands: list[list[float]] = Field(default_factory=list)
    """Wrenches ``[T (N), L, M, N (N·m)]`` to allocate (body FRD, about the CG)."""
    altitude: float = 0.0
    delta_isa: float = 0.0


class Wrench(Frozen):
    """Thrust and moments about the CG, body FRD."""

    thrust: N
    roll: NM
    pitch: NM
    yaw: NM

    @classmethod
    def of(cls, v: np.ndarray | list[float]) -> Wrench:
        return cls(thrust=float(v[0]), roll=float(v[1]), pitch=float(v[2]), yaw=float(v[3]))


class EffectivenessColumn(Frozen):
    """Column of ``B`` for one rotor: wrench per unit rotor thrust."""

    rotor_id: str
    thrust: ONE
    roll: M_
    pitch: M_
    yaw: M_


class PseudoInverseRow(Frozen):
    """Row of ``B⁺`` for one rotor: rotor thrust per unit demand on each axis."""

    rotor_id: str
    per_thrust: ONE
    per_roll: PER_M
    per_pitch: PER_M
    per_yaw: PER_M


class AllocationCase(Frozen):
    demand: Wrench
    thrusts: list[N]
    achieved: Wrench
    saturated: bool
    scale_roll_pitch: ONE
    scale_yaw: ONE


class AxisLimits(Frozen):
    roll_min: NM
    roll_max: NM
    pitch_min: NM
    pitch_max: NM
    yaw_min: NM
    yaw_max: NM


class AllocationOutput(Frozen):
    rotor_ids: list[str]
    effectiveness: list[EffectivenessColumn]
    """``B`` (4 × n), by column: ``[T, L, M, N]`` per unit rotor thrust."""
    rank: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    condition_number: ONE
    pseudo_inverse: list[PseudoInverseRow]
    """``B⁺`` (n × 4), by row."""
    torque_per_thrust: Annotated[float, Q("m")]
    thrust_min: N
    thrust_max: N
    hover_thrusts: list[N]
    """``B⁺ [m g, 0, 0, 0]``, N per rotor."""
    hover_moment_limits: AxisLimits
    """Largest single-axis moments with the other two zero at hover thrust (LP, HiGHS)."""
    attainable_volume: Annotated[float, Q("N^3*m^3")]
    """Volume of the attainable moment set over all thrusts, (N·m)³."""
    attainable_vertices: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    hover_slice_volume: Annotated[float, Q("N^3*m^3")]
    """Volume of the attainable moment set at hover thrust, (N·m)³."""
    cases: list[AllocationCase]
    notes: list[str]
    validity: str = "unvalidated"
    model_uncertainty_basis: str = (
        "rigid geometry from the model; dQ/dT from the rotor map; thrust limits as set"
    )
    numerical_error_method: str = (
        "linear algebra on a 4 × n matrix (rounding); LP feasibility tolerance 1e-9"
    )


def _cg(ctx: NodeContext) -> np.ndarray:
    items = ctx.read("/mass/items") or {}
    tot = sum(float(i["mass"]) for i in items.values())
    if tot <= 0:
        raise ValueError("mass.items with positive mass are needed for the CG")
    return sum(float(i["mass"]) * np.asarray(i["cg"], float) for i in items.values()) / tot


def _torque_slope(rmap: StaticRotorMap, thrust: float, rho: float) -> float:
    """``dQ/dT`` at ``thrust`` by central differences in rotor speed on the map."""
    rpm = rmap.rpm_for_thrust(thrust, rho)
    h = 1e-4 * rpm
    lo, hi = max(rpm - h, rmap.rpm_min), min(rpm + h, rmap.rpm_max)
    dq = rmap.torque(hi, rho) - rmap.torque(lo, rho)
    dt = rmap.thrust(hi, rho) - rmap.thrust(lo, rho)
    return dq / dt


class MultirotorAllocationNode(AnalysisNode):
    type_id = "multirotor.allocation"
    version = "1"
    reads = ("/mass", *ROTOR_READS)
    produces = AllocationOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = AllocationSettings

    def run(self, ctx: NodeContext) -> AllocationOutput:
        st = AllocationSettings.model_validate(ctx.settings)
        lift = _lift_rotors(ctx)
        rmap = _checked_map(st.rotor_map, lift)
        mass = _mass(ctx)
        rho = isa(st.altitude, st.delta_isa).density
        n = len(lift)
        t_hover = mass * G0 / n
        t_max = st.thrust_max if st.thrust_max is not None else rmap.thrust_range(rho)[1]
        if not st.thrust_min < t_hover < t_max:
            raise ValueError(
                f"hover thrust per rotor {t_hover:.6g} N is outside ({st.thrust_min}, {t_max}) N"
            )
        notes = ["CG from mass items; geometry from the canonical rotors (body FRD)"]
        if st.torque_per_thrust is not None:
            c = st.torque_per_thrust
            notes.append(f"dQ/dT = {c:.6g} m from settings")
        else:
            c = _torque_slope(rmap, t_hover, rho)
            notes.append(f"dQ/dT = {c:.6g} m: central difference of the rotor map at hover")
        if st.thrust_max is None:
            notes.append(
                f"thrust_max {t_max:.6g} N: the map's highest measured point, not a rating"
            )
        cg = _cg(ctx)
        layouts = []
        for r in lift.values():
            pos = STRUCT_TO_BODY @ (np.asarray(r["hub"], float) - cg)
            axis = STRUCT_TO_BODY @ np.asarray(r["spin_axis"], float)
            sense = 1 if r["rotation"] == "right_hand" else -1
            layouts.append(RotorLayout(tuple(pos), tuple(axis), sense, c))  # type: ignore[arg-type]
        _, b = effectiveness_matrix(layouts)
        rank = int(np.linalg.matrix_rank(b))
        if rank < 4:
            ctx.flag_domain("rank", rank, 4, 4, "effectiveness matrix is rank-deficient")
        sv = np.linalg.svd(b, compute_uv=False)
        lim = moment_limits_at_thrust(b, mass * G0, st.thrust_min, t_max)
        ams = attainable_moment_set(b, st.thrust_min, t_max)
        ams_h = attainable_moment_set(b, st.thrust_min, t_max, thrust=mass * G0)
        cases = []
        for d in st.demands:
            if len(d) != 4:
                raise ValueError("each demand is [T, L, M, N]")
            res = allocate(b, d, st.thrust_min, t_max, st.strategy)
            cases.append(
                AllocationCase(
                    demand=Wrench.of(d),
                    thrusts=res.thrusts.tolist(),
                    achieved=Wrench.of(res.achieved),
                    saturated=res.saturated,
                    scale_roll_pitch=res.scale_roll_pitch,
                    scale_yaw=res.scale_yaw,
                )
            )
        return AllocationOutput(
            rotor_ids=list(lift),
            effectiveness=[
                EffectivenessColumn(
                    rotor_id=rid, thrust=col[0], roll=col[1], pitch=col[2], yaw=col[3]
                )
                for rid, col in zip(lift, b.T.tolist(), strict=True)
            ],
            rank=rank,
            condition_number=float(sv[0] / sv[-1]) if sv[-1] > 0 else math.inf,
            pseudo_inverse=[
                PseudoInverseRow(
                    rotor_id=rid, per_thrust=r[0], per_roll=r[1], per_pitch=r[2], per_yaw=r[3]
                )
                for rid, r in zip(lift, np.linalg.pinv(b).tolist(), strict=True)
            ],
            torque_per_thrust=c,
            thrust_min=st.thrust_min,
            thrust_max=t_max,
            hover_thrusts=(np.linalg.pinv(b) @ np.array([mass * G0, 0, 0, 0])).tolist(),
            hover_moment_limits=AxisLimits(
                roll_min=lim["roll"][0],
                roll_max=lim["roll"][1],
                pitch_min=lim["pitch"][0],
                pitch_max=lim["pitch"][1],
                yaw_min=lim["yaw"][0],
                yaw_max=lim["yaw"][1],
            ),
            attainable_volume=float(ams["volume"]),
            attainable_vertices=int(ams["vertices"]),
            hover_slice_volume=float(ams_h["volume"]),
            cases=cases,
            notes=notes,
        )
