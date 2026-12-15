"""Graph node: constraint analysis against the model's requirements, with feasibility report."""

from __future__ import annotations

import math
from typing import Annotated

import numpy as np
from pydantic import Field

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.accuracy import estimate, estimate_type
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes._common import (
    DEFAULT_K_LOSS,
    ONE,
    PA,
    PROPULSION_READS,
    REFERENCE_READS,
    Frozen,
)
from aeroforge.analyses.propulsion.piston import gagg_ferrar_power_ratio
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class SizingSettings(Frozen):
    """Sizing-stage aerodynamic and propulsion assumptions (reported with the result)."""

    cd0: float = Field(gt=0)
    k: float = Field(gt=0)
    cl_max_clean: float = Field(gt=0)
    cl_max_takeoff: float = Field(gt=0)
    cl_max_landing: float = Field(gt=0)
    propeller_efficiency: float = Field(gt=0, le=1)
    k_loss: float = Field(DEFAULT_K_LOSS, gt=0, le=1)
    takeoff_cl_ground: float = 0.0
    takeoff_cd_ground: float | None = None
    takeoff_lift_to_drag_climb: float = Field(gt=0)
    runway_mu: float = 0.02
    landing_weight_fraction: float = Field(1.0, gt=0, le=1)
    cruise_throttle: float = Field(0.75, gt=0, le=1)
    climb_altitude: float = 0.0
    wing_loading_min: float = Field(300.0, gt=0)
    wing_loading_max: float = Field(3000.0, gt=0)
    n_points: int = Field(55, ge=5)


class CurveOut(Frozen):
    name: str
    requirement_id: str | None
    required_power_loading: list[Annotated[float, Q("W/N")] | None]


class LimitOut(Frozen):
    name: str
    requirement_id: str | None
    max_wing_loading: PA


class FeasibilityRow(Frozen):
    constraint: str
    requirement_id: str | None
    margin: ONE | None
    satisfied: bool
    note: str = ""


EstPa = estimate_type("Pa")
EstWN = estimate_type("W/N")


class SizingOutput(Frozen):
    design_wing_loading_estimate: EstPa | None  # type: ignore[valid-type]
    design_power_loading_estimate: EstWN | None  # type: ignore[valid-type]
    wing_loading: list[PA]
    curves: list[CurveOut]
    limits: list[LimitOut]
    design_wing_loading: PA | None
    design_power_loading: Annotated[float, Q("W/N")] | None
    aircraft_wing_loading: PA | None
    aircraft_power_loading: Annotated[float, Q("W/N")] | None
    feasibility: list[FeasibilityRow]
    unmapped_requirements: list[str]
    assumptions: list[str]


def _req_value(reqs: dict, kind: str) -> list[tuple[str, float]]:
    return [
        (rid, r["target"]["value"])
        for rid, r in sorted(reqs.items())
        if r["kind"] == kind and r.get("target") is not None
    ]


class ConstraintAnalysisNode(AnalysisNode):
    """Propeller-aircraft constraint diagram (P_SL/W_TO vs W_TO/S) from requirements."""

    type_id = "sizing.constraints"
    version = "3"
    reads = ("/requirements", "/mass/max_takeoff_mass", *REFERENCE_READS, *PROPULSION_READS)
    produces = SizingOutput
    fidelity = "empirical"
    provenance = "analytical"
    settings_model = SizingSettings

    def run(self, ctx: NodeContext) -> SizingOutput:
        from aeroforge.analyses.fixed_wing import sizing as sz
        from aeroforge.analyses.nodes._common import reference_geometry

        st = SizingSettings.model_validate(ctx.settings)
        reqs = ctx.read("/requirements") or {}
        polar = ParabolicPolar(st.cd0, st.k)
        prop = sz.Propulsion(
            "prop",
            propeller_efficiency=st.propeller_efficiency,
            disk_loading=None,
            k_loss=st.k_loss,
        )
        engines = ctx.read("/propulsion/engines") or {}
        rotors = ctx.read("/geometry/rotors") or {}
        kinds = {e["type"] for e in engines.values()}
        if kinds - {"piston", "electric"}:
            raise ValueError("sizing node supports propeller aircraft with piston/electric engines")

        def lapse(h: float) -> float:
            if kinds == {"electric"}:
                return 1.0
            return gagg_ferrar_power_ratio(isa(h).density / isa(0.0).density)

        mtom = ctx.read("/mass/max_takeoff_mass")
        props = [r for r in rotors.values() if r["role"] == "propeller" and r.get("powertrain")]
        if props and mtom:
            disk = sum(math.pi * r["radius"] ** 2 for r in props)
            prop = sz.Propulsion(
                "prop",
                propeller_efficiency=st.propeller_efficiency,
                disk_loading=mtom * G0 / disk,
                k_loss=st.k_loss,
            )
        cruise_alt = [v for _, v in _req_value(reqs, "cruise_altitude")]
        h_cr = cruise_alt[0] if cruise_alt else 0.0
        cons: list[sz.Constraint] = []
        mapped: set[str] = set()
        for rid, v in _req_value(reqs, "stall_speed"):
            cons.append(
                sz.Stall(
                    v,
                    st.cl_max_landing,
                    weight_fraction=st.landing_weight_fraction,
                    requirement_id=rid,
                    name=f"stall:{rid}",
                )
            )
            mapped.add(rid)
        for rid, v in _req_value(reqs, "landing_field_length"):
            cons.append(
                sz.Landing(
                    v,
                    st.cl_max_landing,
                    weight_fraction=st.landing_weight_fraction,
                    requirement_id=rid,
                    name=f"landing:{rid}",
                )
            )
            mapped.add(rid)
        for rid, v in _req_value(reqs, "takeoff_field_length"):
            if prop.disk_loading is None:
                ctx.warn(
                    "takeoff constraint skipped: no powered propeller or MTOM for disk loading"
                )
                continue
            cdg = (
                st.takeoff_cd_ground
                if st.takeoff_cd_ground is not None
                else float(polar.cd(st.takeoff_cl_ground))
            )
            cons.append(
                sz.Takeoff(
                    v,
                    st.cl_max_takeoff,
                    st.takeoff_cl_ground,
                    cdg,
                    st.takeoff_lift_to_drag_climb,
                    mu=st.runway_mu,
                    requirement_id=rid,
                    name=f"takeoff:{rid}",
                )
            )
            mapped.add(rid)
        for rid, v in _req_value(reqs, "climb_rate"):
            cons.append(
                sz.ClimbRate(
                    v,
                    st.climb_altitude,
                    polar,
                    lapse=lapse(st.climb_altitude),
                    cl_max=st.cl_max_clean,
                    requirement_id=rid,
                    name=f"climb:{rid}",
                )
            )
            mapped.add(rid)
        for rid, v in _req_value(reqs, "cruise_speed"):
            cons.append(
                sz.Cruise(
                    v,
                    h_cr,
                    polar,
                    lapse=lapse(h_cr),
                    throttle=st.cruise_throttle,
                    requirement_id=rid,
                    name=f"cruise:{rid}",
                )
            )
            mapped.add(rid)
        for rid, v in _req_value(reqs, "service_ceiling"):
            cons.append(
                sz.service_ceiling(
                    v,
                    polar,
                    lapse=lapse(v),
                    cl_max=st.cl_max_clean,
                    requirement_id=rid,
                    name=f"ceiling:{rid}",
                )
            )
            mapped.add(rid)
        mapped.update(_req_value_ids(reqs, "cruise_altitude"))
        if not cons:
            raise ValueError("no requirement maps to a sizing constraint")
        ws = np.linspace(st.wing_loading_min, st.wing_loading_max, st.n_points)
        res = sz.constraint_analysis(cons, prop, ws)
        for w in res.warnings[:20]:
            ctx.warn(w)
        ref = reference_geometry(ctx)
        ws_ac = pw_ac = None
        rows: list[FeasibilityRow] = []
        if mtom:
            ws_ac = mtom * G0 / ref.area
            p_tot = sum(engines[r["powertrain"]]["max_power"] for r in props)
            pw_ac = p_tot / (mtom * G0)
            for r in sz.feasibility_report(res, cons, prop, ws_ac, pw_ac):
                rows.append(
                    FeasibilityRow(
                        constraint=str(r["constraint"]),
                        requirement_id=r["requirement_id"],  # type: ignore[arg-type]
                        margin=None
                        if not math.isfinite(float(r["margin"]))
                        else float(r["margin"]),  # type: ignore[arg-type]
                        satisfied=bool(r["satisfied"]),
                        note=str(r.get("error", "")),
                    )
                )
        else:
            ctx.warn("no max_takeoff_mass: aircraft feasibility not evaluated")
        curves = [
            CurveOut(
                name=n,
                requirement_id=res.requirement_ids[n],
                required_power_loading=[None if not np.isfinite(x) else float(x) for x in v],
            )
            for n, v in res.curves.items()
        ]
        limits = [
            LimitOut(name=n, requirement_id=res.requirement_ids[n], max_wing_loading=v)
            for n, v in res.limits.items()
        ]
        dp = res.design_point
        unmapped = sorted(set(reqs) - mapped)
        basis = (
            "unquantified: sizing-stage polar, C_Lmax and propeller-efficiency assumptions "
            "(settings); Torenbeek field-length approximations; no benchmark yet"
        )
        dpw = dpl = None
        if dp is not None and res.design_point_search_edge is not None:
            side, slope = res.design_point_search_edge
            # inside the search range only if the envelope rises beyond the edge
            ctx.flag_domain(
                f"d(P/W)/d(W/S)@{side} search edge",
                slope,
                0.0 if side == "upper" else None,
                0.0 if side == "lower" else None,
                message=f"design point on the {side} edge of the W/S search range and the "
                f"required loading still falls towards it (slope {slope:.3g} W/N per Pa): the "
                "optimum lies outside [wing_loading_min, wing_loading_max]; widen the range",
            )
        if dp is not None:
            kind = res.design_point_kind
            w_method = {
                "minimiser": "bounded-Brent bracket on W/S: 2·(√ε_machine·|W/S| + xatol/3)",
                "grid": "grid point (exact W/S value)",
                "limit": "binding stall/landing W/S limit: closed form (8ε) or Brent root on "
                "V_S (xtol 1e-12 m/s)",
            }.get(kind or "", "")
            dpw = estimate(
                "Pa",
                dp["wing_loading"],
                numerical_error=dp["wing_loading_error"],
                method=w_method,
                basis=basis,
                validity="outside_domain" if ctx.validity else "unvalidated",
                notes=[f"design point type: {kind}"],
            )
            dpl = estimate(
                "W/N",
                dp["loading"],
                numerical_error=dp["loading_error"],
                method="perturbation study: max |P/W(W/S ± δ(W/S)) − P/W| with δ(W/S) the "
                "wing-loading numerical error, plus 2e-12 relative curve-evaluation error "
                "(takeoff Brent xtol 1e-12 on ln loading, quad epsrel 1e-12)",
                basis=basis,
                validity="outside_domain" if ctx.validity else "unvalidated",
                notes=[f"design point type: {kind}"],
            )
        return SizingOutput(
            design_wing_loading_estimate=dpw,
            design_power_loading_estimate=dpl,
            wing_loading=[float(x) for x in ws],
            curves=curves,
            limits=limits,
            design_wing_loading=None if dp is None else dp["wing_loading"],
            design_power_loading=None if dp is None else dp["loading"],
            aircraft_wing_loading=ws_ac,
            aircraft_power_loading=pw_ac,
            feasibility=rows,
            unmapped_requirements=unmapped,
            assumptions=[
                f"parabolic polar CD0={st.cd0}, K={st.k} (settings)",
                f"CLmax clean/takeoff/landing = {st.cl_max_clean}/{st.cl_max_takeoff}/{st.cl_max_landing}",
                f"propeller efficiency {st.propeller_efficiency} in flight; takeoff momentum theory "
                f"k_loss={st.k_loss}",
                "power lapse: Gagg–Ferrar (piston) / none (electric)",
                f"cruise at {st.cruise_throttle:.0%} of available power, altitude {h_cr:.0f} m",
                "field lengths: Torenbeek air segments with AeroSandbox default factors",
            ],
        )


def _req_value_ids(reqs: dict, kind: str) -> set[str]:
    return {rid for rid, r in reqs.items() if r["kind"] == kind}
