"""Graph nodes: level-flight envelope and mission / payload–range."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import Field

from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses._atmosphere import density as isa_density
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
    check_flight_condition,
    propulsion_model,
    reference_geometry,
    total_fuel_mass,
    usable_battery_energy,
)
from aeroforge.graph import AnalysisNode, NodeContext


def _polar(ctx: NodeContext) -> ParabolicPolar:
    p = ctx.input("polar")
    return ParabolicPolar(p.cd0, p.k, p.cl_min_drag, (p.cl_fit_min, p.cl_fit_max))  # type: ignore[attr-defined]


def _warn_unstated_polar_domain(ctx: NodeContext, pol_out: object) -> None:
    missing = [
        n
        for n, k in (("Mach", "mach_range"), ("Reynolds number", "reynolds_range"))
        if getattr(pol_out, k, None) is None
    ]
    if missing:
        ctx.warn(
            f"polar states no {' / '.join(missing)} validity range: not checked "
            "(set it on the polar node)"
        )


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
    v_max_is_lower_bound: bool = False
    """True when thrust exceeds drag at ``v_upper``: ``v_max`` is the search limit."""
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
    version = "3"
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
        pol_out = ctx.input("polar")
        for p in env["points"]:  # type: ignore[union-attr]
            fin = lambda x: None if not math.isfinite(x) else x  # noqa: E731
            rows.append(
                EnvelopeRow(
                    altitude=p.altitude,
                    v_stall=p.v_stall,
                    v_min=fin(p.v_min),
                    v_max=fin(p.v_max),
                    v_max_is_lower_bound=p.v_max_at_search_bound,
                    v_y=p.v_y,
                    v_x=p.v_x,
                    max_rate_of_climb=p.max_rate_of_climb,
                    max_climb_gradient=p.max_climb_gradient,
                    v_min_power=p.v_min_power,
                    v_max_lift_to_drag=p.v_max_ld,
                )
            )
            # validity: C_L (and Mach / Re when the polar states them) at the speed extremes
            # must lie inside the polar's domain; at V_stall C_L = cl_max by construction, so
            # the C_L upper end is max(fit max, cl_max) and checks carry DOMAIN_RTOL slack
            for v in (p.v_stall, p.v_max):
                if math.isfinite(v):
                    check_flight_condition(
                        ctx,
                        pol_out,
                        f"h={p.altitude:.0f}m,V={v:.1f}m/s",
                        mass=mass,
                        airspeed=v,
                        altitude=p.altitude,
                        wing_area=ac.wing_area,
                        cl_upper=max(polar.cl_range[1], st.cl_max),
                    )
            if p.v_max_at_search_bound:
                # a root T_avail = D inside the search range needs T_avail/D ≤ 1 at v_upper
                t_av = model.max_thrust(p.v_max, p.altitude)
                drag = ac.drag(mass, p.v_max, p.altitude)
                ctx.flag_domain(
                    f"T_avail/D@h={p.altitude:.0f}m,V=v_upper",
                    t_av / drag,
                    None,
                    1.0,
                    message=f"h={p.altitude:.0f} m: thrust exceeds drag at v_upper="
                    f"{st.v_upper:.1f} m/s (T/D = {t_av / drag:.3f}), so V_max is bounded by "
                    "the search limit (reported value is a lower bound, not a root)",
                )
        _warn_unstated_polar_domain(ctx, pol_out)
        ceil = {k: env[k] for k in ("absolute_ceiling", "service_ceiling")}
        for k, v in ceil.items():
            if v is not None and math.isinf(v):  # type: ignore[arg-type]
                ctx.warn(f"{k} above the 20 km search limit")
        r0 = rows[0] if rows else None
        outside = bool(ctx.validity)
        vmax_est = None
        if r0 is not None and r0.v_max is not None:
            at_bound = r0.v_max_is_lower_bound
            vmax_est = estimate(
                "m/s",
                r0.v_max,
                numerical_error=None if at_bound else 1e-10,
                method="not a root: search limit v_upper (T_avail > D there); value is a lower "
                "bound on V_max"
                if at_bound
                else "Brent root bracket xtol (T_avail = D)",
                basis=_BASIS,
                validity="outside_domain" if outside else "unvalidated",
                notes=[
                    f"at altitude {r0.altitude:.0f} m (first envelope altitude)",
                    *(
                        [f"lower bound: thrust exceeds drag at v_upper={st.v_upper:.1f} m/s"]
                        if at_bound
                        else []
                    ),
                ],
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


class ToleranceStudyRow(Frozen):
    """One level of the mission's numerical tolerance study (totals include reserves)."""

    rtol: ONE
    xtol: M | None
    range: M
    fuel_used: KG
    time: S
    energy_used: J


#: (integrator rtol, cruise-distance root xtol in m) per study level; the middle one is reported.
_STUDY_LEVELS = ((1e-8, 1.0), (1e-10, 1e-2), (1e-12, 1e-4))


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
    tolerance_study: list[ToleranceStudyRow]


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
    version = "3"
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

        # numerical error: three-level tolerance study (integrator rtol and, in max_range mode,
        # cruise-distance root xtol tightened 100× per level). The reported value is the middle
        # level; its error estimate is |middle − fine| (+ the fine level's root bracket), valid
        # when the successive differences shrink (checked; otherwise the larger one is used).
        def solve(rtol: float, xtol: float) -> ms.MissionResult:
            if st.mode == "fixed":
                return ms.fly_mission(
                    ac, segs, tom, fuel_available=fuel, energy_available=energy, rtol=rtol
                )
            return ms.solve_cruise_distance(
                ac, segs, tom, fuel_available=fuel, energy_available=energy, rtol=rtol, xtol=xtol
            )

        levels = _STUDY_LEVELS
        runs = [solve(rt, xt) for rt, xt in levels]
        coarse, r, r_fine = runs
        xtol_fine = 0.0 if st.mode == "fixed" else levels[2][1]
        study = [
            ToleranceStudyRow(
                rtol=rt,
                xtol=None if st.mode == "fixed" else xt,
                range=x.range,
                fuel_used=x.fuel_used + x.fuel_used_reserve,
                time=x.time,
                energy_used=x.energy_used + x.energy_used_reserve,
            )
            for (rt, xt), x in zip(levels, runs, strict=True)
        ]
        err_method = (
            "tolerance study: DOP853 rtol "
            + "/".join(f"{rt:.0e}" for rt, _ in levels)
            + (
                ""
                if st.mode == "fixed"
                else ", cruise-distance root xtol " + "/".join(f"{xt:g}" for _, xt in levels) + " m"
            )
            + "; error = |value(middle) − value(fine)|"
            + ("" if st.mode == "fixed" else f" + fine root bracket {xtol_fine:g} m")
            + " (successive differences checked to decrease)"
        )

        def nerr(name: str, get: Callable[[ms.MissionResult], float], add: float = 0.0) -> float:
            d_c, d_f = abs(get(coarse) - get(r)), abs(get(r) - get(r_fine))
            if d_f <= d_c:
                return d_f + add
            ctx.warn(
                f"{name}: tolerance study not converging (|Δ| {d_c:.3g} → {d_f:.3g}); "
                "the larger difference is reported as the numerical error"
            )
            return max(d_c, d_f) + add

        # D-015 domain checks on every segment of the flown mission (and payload-range corners)
        pol_out = ctx.input("polar")
        _check_mission_domain(ctx, ac, pol_out, st, r, "mission", st.cl_max)
        _warn_unstated_polar_domain(ctx, pol_out)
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
                    on_result=lambda lab, res: _check_mission_domain(
                        ctx, ac, pol_out, st, res, f"payload-range {lab}", st.cl_max
                    ),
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
                numerical_error=nerr("range", lambda x: x.range, xtol_fine),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            fuel_used_estimate=estimate(
                "kg",
                r.fuel_used,
                numerical_error=nerr("fuel_used", lambda x: x.fuel_used),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            time_estimate=estimate(
                "s",
                r.time,
                numerical_error=nerr("time", lambda x: x.time),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            energy_used_estimate=estimate(
                "J",
                r.energy_used,
                numerical_error=nerr("energy_used", lambda x: x.energy_used),
                method=err_method,
                basis=_BASIS,
                validity=vflag,
            ),
            tolerance_study=study,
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


def _check_mission_domain(
    ctx: NodeContext,
    ac: PerformanceAircraft,
    pol_out: object,
    st: MissionSettings,
    res: ms.MissionResult,
    label: str,
    cl_max: float,
) -> None:
    """Flag segment flight conditions outside the polar's domain (C_L fit range, C_L ≤ C_Lmax,
    stated Mach / Reynolds ranges), at both end points of every air segment, and the takeoff
    ground-roll C_L when the polar supplies the ground-roll drag. End points bound C_L for
    cruise and loiter (C_L monotonic in mass at fixed altitude and speed, or constant); for
    climb and descent C_L varies with density and mass together and is checked at the ends.
    """
    if len(res.segments) != len(st.segments):
        raise AssertionError("segment results do not match the mission settings")
    for spec, seg in zip(st.segments, res.segments, strict=True):
        tag = f"{label}/{seg.name}"
        if isinstance(spec, SegTakeoff):
            # ground roll uses the polar at cl_ground (cd_ground is not a node setting)
            check_flight_condition(
                ctx,
                pol_out,
                f"{tag}(ground roll C_L)",
                mass=0.0,
                airspeed=0.0,
                altitude=spec.altitude,
                wing_area=ac.wing_area,
                cl_value=spec.cl_ground,
            )
            continue
        if isinstance(spec, SegLanding):
            continue
        h0, h1 = seg.altitude_start, seg.altitude_end
        if isinstance(spec, SegCruise) and spec.schedule == "constant_cl":
            rho = isa_density(spec.altitude, ac.delta_isa)
            cl0 = seg.mass_start * G0 / (0.5 * rho * spec.airspeed**2 * ac.wing_area)
            v0 = spec.airspeed
            v1 = math.sqrt(2 * seg.mass_end * G0 / (rho * ac.wing_area * cl0))
        else:
            v0 = v1 = spec.airspeed
        for where, m, h, v in (("start", seg.mass_start, h0, v0), ("end", seg.mass_end, h1, v1)):
            check_flight_condition(
                ctx,
                pol_out,
                f"{tag}@{where}",
                mass=m,
                airspeed=v,
                altitude=h,
                wing_area=ac.wing_area,
                delta_isa=ac.delta_isa,
                cl_max=cl_max,
            )
