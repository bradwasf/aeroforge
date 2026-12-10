"""Graph nodes: level-flight envelope and mission / payload–range."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import Field

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.accuracy import estimate, estimate_type
from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft, flight_envelope
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes._common import (
    DEFAULT_K_LOSS,
    KG,
    MPS,
    ONE,
    PROPULSION_READS,
    REFERENCE_READS,
    Frozen,
    J,
    M,
    S,
    propulsion_model,
    reference_geometry,
    total_fuel_mass,
    usable_battery_energy,
)
from aeroforge.graph import AnalysisNode, NodeContext


def _polar(ctx: NodeContext) -> ParabolicPolar:
    p = ctx.input("polar")
    return ParabolicPolar(p.cd0, p.k, p.cl_min_drag, (p.cl_fit_min, p.cl_fit_max))  # type: ignore[attr-defined]


class EnvelopeSettings(Frozen):
    cl_max: float = Field(gt=0)
    """Clean C_Lmax (from aero data or an assumption — say which in the project notes)."""
    altitudes: list[float] = Field(default_factory=lambda: [0.0, 1500.0, 3000.0, 4500.0])
    v_upper: float = Field(gt=0)
    """Upper speed bound for searches (e.g. V_NE or the aero-data Mach limit), m/s."""
    mass: float | None = None
    """kg; default the model's max_takeoff_mass."""
    k_loss: float = Field(DEFAULT_K_LOSS, gt=0, le=1)


class EnvelopeRow(Frozen):
    altitude: M
    v_stall: MPS
    v_min: MPS | None
    v_max: MPS | None
    v_y: MPS
    v_x: MPS
    max_rate_of_climb: MPS
    max_climb_gradient: ONE
    v_min_power: MPS
    v_max_lift_to_drag: MPS


EstM = estimate_type("m")
EstMps = estimate_type("m/s")
EstKg = estimate_type("kg")
EstS = estimate_type("s")
EstJ = estimate_type("J")

_BASIS = (
    "unquantified: polar from the aero solver, momentum-theory propeller with an assumed loss "
    "factor, Gagg–Ferrar lapse with unverified data range; no benchmark yet"
)


class EnvelopeOutput(Frozen):
    mass: KG
    rows: list[EnvelopeRow]
    absolute_ceiling: M | None
    service_ceiling: M | None
    v_max_sea_level: EstMps | None  # type: ignore[valid-type]
    service_ceiling_estimate: EstM | None  # type: ignore[valid-type]
    notes: list[str]


class EnvelopeNode(AnalysisNode):
    type_id = "performance.envelope"
    version = "2"
    needs = ("polar",)
    reads = ("/mass/max_takeoff_mass", *REFERENCE_READS, *PROPULSION_READS)
    produces = EnvelopeOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = EnvelopeSettings

    def run(self, ctx: NodeContext) -> EnvelopeOutput:
        st = EnvelopeSettings.model_validate(ctx.settings)
        mass = st.mass or ctx.read("/mass/max_takeoff_mass")
        if not mass:
            raise ValueError("no mass: set settings.mass or mass.max_takeoff_mass")
        model, _, notes = propulsion_model(ctx, st.k_loss)
        polar = _polar(ctx)
        ac = PerformanceAircraft(reference_geometry(ctx).area, polar, st.cl_max, model)
        env = flight_envelope(ac, mass, st.altitudes, st.v_upper)
        rows = []
        for p in env["points"]:  # type: ignore[union-attr]
            fin = lambda x: None if not math.isfinite(x) else x  # noqa: E731
            rows.append(
                EnvelopeRow(
                    altitude=p.altitude,
                    v_stall=p.v_stall,
                    v_min=fin(p.v_min),
                    v_max=fin(p.v_max),
                    v_y=p.v_y,
                    v_x=p.v_x,
                    max_rate_of_climb=p.max_rate_of_climb,
                    max_climb_gradient=p.max_climb_gradient,
                    v_min_power=p.v_min_power,
                    v_max_lift_to_drag=p.v_max_ld,
                )
            )
            # validity: C_L at the speed extremes must lie inside the fitted polar range
            rho = isa(p.altitude).density
            for v in (p.v_stall, p.v_max):
                if math.isfinite(v):
                    cl = 2 * mass * G0 / (rho * ac.wing_area * v * v)
                    ctx.flag_domain(
                        f"CL@h={p.altitude:.0f}m,V={v:.1f}m/s",
                        cl,
                        polar.cl_range[0],
                        max(polar.cl_range[1], st.cl_max),
                        message=f"C_L={cl:.3f} outside polar fit range {polar.cl_range}",
                    )
        ceil = {k: env[k] for k in ("absolute_ceiling", "service_ceiling")}
        for k, v in ceil.items():
            if v is not None and math.isinf(v):  # type: ignore[arg-type]
                ctx.warn(f"{k} above the 20 km search limit")
        r0 = rows[0] if rows else None
        outside = bool(ctx.validity)
        vmax_est = None
        if r0 is not None and r0.v_max is not None:
            vmax_est = estimate(
                "m/s",
                r0.v_max,
                numerical_error=1e-10,
                method="Brent root bracket xtol (T_avail = D)",
                basis=_BASIS,
                validity="outside_domain" if outside else "unvalidated",
                notes=[f"at altitude {r0.altitude:.0f} m (first envelope altitude)"],
            )
        sc = ceil["service_ceiling"]
        sc_est = None
        if sc is not None and math.isfinite(sc):  # type: ignore[arg-type]
            sc_est = estimate(
                "m",
                sc,
                numerical_error=0.1,  # type: ignore[arg-type]
                method="Brent bisection xtol on altitude",
                basis=_BASIS,
                validity="outside_domain" if outside else "unvalidated",
            )
        return EnvelopeOutput(
            v_max_sea_level=vmax_est,
            service_ceiling_estimate=sc_est,
            mass=mass,
            rows=rows,
            absolute_ceiling=None
            if not math.isfinite(ceil["absolute_ceiling"])
            else ceil["absolute_ceiling"],  # type: ignore[arg-type]
            service_ceiling=None
            if not math.isfinite(ceil["service_ceiling"])
            else ceil["service_ceiling"],  # type: ignore[arg-type]
            notes=[
                *notes,
                "quasi-steady point mass; L = W; small flight-path angle",
                "service ceiling: max rate of climb = 100 ft/min",
            ],
        )


# ------------------------------------------------------------------------------- mission
class SegTakeoff(Frozen):
    kind: Literal["takeoff"] = "takeoff"
    name: str = "takeoff"
    altitude: float = 0.0
    cl_ground: float = 0.0
    mu: float = 0.02
    v_liftoff_over_v_stall: float = 1.2
    cl_max: float | None = None
    reserve: bool = False


class SegClimb(Frozen):
    kind: Literal["climb"] = "climb"
    name: str = "climb"
    altitude_end: float
    airspeed: float
    throttle: float = 1.0
    reserve: bool = False


class SegCruise(Frozen):
    kind: Literal["cruise"] = "cruise"
    name: str = "cruise"
    distance: float = 0.0
    altitude: float
    airspeed: float
    schedule: Literal["constant_speed", "constant_cl"] = "constant_speed"
    reserve: bool = False


class SegLoiter(Frozen):
    kind: Literal["loiter"] = "loiter"
    name: str = "loiter"
    duration: float
    altitude: float
    airspeed: float
    reserve: bool = False


class SegDescent(Frozen):
    kind: Literal["descent"] = "descent"
    name: str = "descent"
    altitude_end: float
    airspeed: float
    flight_path_angle: float
    reserve: bool = False


class SegLanding(Frozen):
    kind: Literal["landing"] = "landing"
    name: str = "landing"
    reserve: bool = False


Seg = Annotated[
    SegTakeoff | SegClimb | SegCruise | SegLoiter | SegDescent | SegLanding,
    Field(discriminator="kind"),
]


class PayloadRangeSettings(Frozen):
    operating_empty_mass: float = Field(gt=0)
    max_payload: float = Field(gt=0)


class MissionSettings(Frozen):
    segments: list[Seg] = Field(min_length=1)
    cl_max: float = Field(gt=0)
    mode: Literal["fixed", "max_range"] = "max_range"
    """``fixed``: fly the segments as given; ``max_range``: stretch the cruise segment named
    ``cruise`` until the usable fuel/energy is used (reserves included)."""
    takeoff_mass: float | None = None
    fuel_mass: float | None = None
    """kg of usable fuel at takeoff; default: all tanks full (usable volume × density)."""
    k_loss: float = Field(DEFAULT_K_LOSS, gt=0, le=1)
    payload_range: PayloadRangeSettings | None = None


class SegmentOut(Frozen):
    name: str
    kind: str
    reserve: bool
    mass_start: KG
    mass_end: KG
    fuel: KG
    energy: J
    time: S
    distance: M
    altitude_start: M
    altitude_end: M


class PayloadRangePoint(Frozen):
    payload: KG
    fuel: KG
    range: M


class MissionOutput(Frozen):
    range_estimate: EstM  # type: ignore[valid-type]
    fuel_used_estimate: EstKg  # type: ignore[valid-type]
    time_estimate: EstS  # type: ignore[valid-type]
    energy_used_estimate: EstJ  # type: ignore[valid-type]
    segments: list[SegmentOut]
    takeoff_mass: KG
    fuel_used: KG
    fuel_reserve: KG
    energy_used: J
    energy_reserve: J
    time: S
    range: M
    feasible: bool
    payload_range: list[PayloadRangePoint]
    requirement_checks: list[dict[str, str | bool]]
    notes: list[str]


def _to_segment(s: Seg) -> ms.Segment:
    d = s.model_dump(exclude={"kind"})
    return {
        "takeoff": ms.TakeoffRoll,
        "climb": ms.Climb,
        "cruise": ms.Cruise,
        "loiter": ms.Loiter,
        "descent": ms.Descent,
        "landing": ms.Landing,
    }[s.kind](**d)


class MissionNode(AnalysisNode):
    type_id = "performance.mission"
    version = "2"
    needs = ("polar",)
    reads = ("/mass/max_takeoff_mass", "/requirements", *REFERENCE_READS, *PROPULSION_READS)
    produces = MissionOutput
    fidelity = "low"
    provenance = "analytical"
    settings_model = MissionSettings

    def run(self, ctx: NodeContext) -> MissionOutput:
        st = MissionSettings.model_validate(ctx.settings)
        model, _, notes = propulsion_model(ctx, st.k_loss)
        ac = PerformanceAircraft(reference_geometry(ctx).area, _polar(ctx), st.cl_max, model)
        tom = st.takeoff_mass or ctx.read("/mass/max_takeoff_mass")
        if not tom:
            raise ValueError("no takeoff mass")
        segs = [_to_segment(s) for s in st.segments]
        electric = usable_battery_energy(ctx) > 0 and total_fuel_mass(ctx) == 0
        fuel = (
            None
            if electric
            else (st.fuel_mass if st.fuel_mass is not None else total_fuel_mass(ctx))
        )
        energy = usable_battery_energy(ctx) if electric else None

        # numerical error: repeat with the integrator tolerance tightened 100× (same root
        # tolerance for the range solve); |difference| + root xtol bounds the error
        def solve(rtol: float) -> ms.MissionResult:
            if st.mode == "fixed":
                return ms.fly_mission(
                    ac, segs, tom, fuel_available=fuel, energy_available=energy, rtol=rtol
                )
            return ms.solve_cruise_distance(
                ac, segs, tom, fuel_available=fuel, energy_available=energy, rtol=rtol, xtol=1.0
            )

        r = solve(1e-10)
        r_fine = solve(1e-12)
        xtol = 0.0 if st.mode == "fixed" else 1.0
        err_method = "|Δ| between DOP853 rtol 1e-10 and 1e-12 runs" + (
            " + cruise-distance root xtol 1 m" if xtol else ""
        )
        pr: list[PayloadRangePoint] = []
        if st.payload_range is not None:
            if electric:
                ctx.warn("payload-range corner points are defined for fuel aircraft only")
            else:
                mtom = ctx.read("/mass/max_takeoff_mass")
                pts = ms.payload_range(
                    ac,
                    segs,
                    operating_empty_mass=st.payload_range.operating_empty_mass,
                    max_payload=st.payload_range.max_payload,
                    max_fuel=total_fuel_mass(ctx),
                    max_takeoff_mass=mtom,
                )
                pr = [
                    PayloadRangePoint(payload=p["payload"], fuel=p["fuel"], range=p["range"])
                    for p in pts
                ]
        checks: list[dict[str, str | bool]] = []
        for rid, req in sorted((ctx.read("/requirements") or {}).items()):
            if req["kind"] == "range" and req.get("target") is not None:
                tgt = req["target"]["value"]
                ok = r.range >= tgt if req["comparator"] == ">=" else r.range <= tgt
                checks.append(
                    {
                        "requirement_id": rid,
                        "kind": "range",
                        "satisfied": bool(ok),
                        "detail": f"mission range {r.range / 1000:.1f} km vs target {tgt / 1000:.1f} km",
                    }
                )
        for s in r.segments:
            for w in s.warnings:
                ctx.warn(w)
        vflag = "outside_domain" if ctx.validity else "unvalidated"
        return MissionOutput(
            range_estimate=estimate(
                "m",
                r.range,
                numerical_error=abs(r.range - r_fine.range) + xtol,
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            fuel_used_estimate=estimate(
                "kg",
                r.fuel_used,
                numerical_error=abs(r.fuel_used - r_fine.fuel_used),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            time_estimate=estimate(
                "s",
                r.time,
                numerical_error=abs(r.time - r_fine.time),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            energy_used_estimate=estimate(
                "J",
                r.energy_used,
                numerical_error=abs(r.energy_used - r_fine.energy_used),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            segments=[
                SegmentOut(
                    name=s.name,
                    kind=s.kind,
                    reserve=s.reserve,
                    mass_start=s.mass_start,
                    mass_end=s.mass_end,
                    fuel=s.fuel,
                    energy=s.energy,
                    time=s.time,
                    distance=s.distance,
                    altitude_start=s.altitude_start,
                    altitude_end=s.altitude_end,
                )
                for s in r.segments
            ],
            takeoff_mass=tom,
            fuel_used=r.fuel_used,
            fuel_reserve=r.fuel_used_reserve,
            energy_used=r.energy_used,
            energy_reserve=r.energy_used_reserve,
            time=r.time,
            range=r.range,
            feasible=r.feasible,
            payload_range=pr,
            requirement_checks=checks,
            notes=[*notes, *r.notes],
        )
