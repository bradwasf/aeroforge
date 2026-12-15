"""Adapter-backed aerodynamic graph nodes: an α sweep and a trimmed stability-derivative set.

Both nodes run a solver adapter from :mod:`aeroforge.solvers` (resolved by the graph's solver
resolver from the node's ``solver`` capability; ``NodeDefinition.solver`` picks the adapter)
on an aerodynamic view of the canonical model. The optional lateral buildup combines two AVL
configurations with low-speed DATCOM estimates for sideslip and yaw rate. The derivative node solves for lift equal
to weight and zero pitching moment about the CG using the adapter's Jacobian. It can
iterate to remove the nonlinear residual before the final discretisation study.

The aerodynamic view holds ``/meta`` name and vehicle class, ``/geometry/reference``, the wings,
the bodies (without their engine association, which no aero adapter uses) and the airfoils.
Rotors, propulsion, mass and requirements are not read, so editing them does not re-run these
nodes.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

from aeroforge.analyses._atmosphere import dynamic_viscosity, isa
from aeroforge.analyses.nodes._common import KG, M2, MPS, ONE, PA, RAD, Frozen, M
from aeroforge.analyses.nodes.aero import AeroSweepOutput
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import pointer as jp
from aeroforge.model.quantity import Q

from ._yaw import AileronYawData

PER_RAD = Annotated[float, Q("1/rad")]

#: Model slices every aero view reads (``{condition}`` is filled from the node settings).
AERO_READS = (
    "/meta/name",
    "/meta/vehicle_class",
    "/geometry/reference",
    "/geometry/wings/*",
    "/geometry/bodies/*",
    "/airfoils/*",
    "/operating_conditions/{condition}",
)


class _CtxCancel:
    """``aeroforge.solvers`` cancel token backed by the graph context's cancellation flag."""

    def __init__(self, ctx: NodeContext) -> None:
        self._ctx = ctx

    @property
    def cancelled(self) -> bool:
        return self._ctx.cancelled

    def raise_if_cancelled(self) -> None:
        if self._ctx.cancelled:
            from aeroforge.solvers.base import SolverCancelledError

            raise SolverCancelledError("run cancelled")


def _one(ctx: NodeContext, pointer: str) -> Any:
    return ctx.match(pointer).get(pointer)


def _by_id(ctx: NodeContext, pattern: str) -> dict[str, Any]:
    return {jp.split(k)[-1]: v for k, v in ctx.match(pattern).items()}


def aero_view(ctx: NodeContext) -> Any:
    """The aerodynamic view of the model as an :class:`aeroforge.model.Aircraft`."""
    from aeroforge.model import Aircraft

    bodies = {}
    for bid, b in _by_id(ctx, "/geometry/bodies/*").items():
        bodies[bid] = {k: v for k, v in b.items() if k != "engine"}
    geometry: dict[str, Any] = {
        "wings": _by_id(ctx, "/geometry/wings/*"),
        "bodies": bodies,
    }
    ref = _one(ctx, "/geometry/reference")
    if ref is not None:
        geometry["reference"] = ref
    doc = {
        "meta": {
            "name": _one(ctx, "/meta/name"),
            "vehicle_class": _one(ctx, "/meta/vehicle_class"),
        },
        "geometry": geometry,
        "airfoils": _by_id(ctx, "/airfoils/*"),
    }
    return Aircraft.model_validate(doc)


class Condition(Frozen):
    name: str
    velocity: MPS
    altitude: M
    delta_isa: float
    density: float
    q_dyn: PA
    mach: ONE
    reynolds_per_m: float


def flight_condition(ctx: NodeContext, name: str) -> Condition:
    oc = _one(ctx, f"/operating_conditions/{name}")
    if oc is None:
        raise ValueError(f"operating condition {name!r} is not in the model")
    h = float(oc["altitude"])
    dt = float(oc.get("delta_isa", 0.0))
    at = isa(h, dt)
    if oc.get("true_airspeed") is not None:
        v = float(oc["true_airspeed"])
    elif oc.get("mach") is not None:
        v = float(oc["mach"]) * at.speed_of_sound
    else:
        raise ValueError(f"operating condition {name!r} has neither true_airspeed nor mach")
    if not v > 0:
        raise ValueError(f"operating condition {name!r}: airspeed must be > 0")
    if (oc.get("deflections") or {}) or oc.get("load_factor", 1.0) != 1.0:
        ctx.warn(
            f"operating condition {name!r}: deflections and load factor are not used by this "
            "node (it trims for 1 g level flight itself)"
        )
    return Condition(
        name=name,
        velocity=v,
        altitude=h,
        delta_isa=dt,
        density=at.density,
        q_dyn=0.5 * at.density * v * v,
        mach=v / at.speed_of_sound,
        reynolds_per_m=at.density * v / dynamic_viscosity(at.temperature),
    )


def run_adapter(
    ctx: NodeContext, model_view: Any, settings: dict[str, Any], *, report: bool = True
) -> Any:
    """Execute ``ctx.solver`` on ``model_view``; adapter warnings and flags become graph
    warnings (unless ``report`` is false: an intermediate run whose model warnings the final
    run repeats), adapter domain warnings always become graph domain flags."""
    from aeroforge.solvers.execution import RunLimits
    from aeroforge.solvers.registry import execute

    if ctx.solver is None:
        raise RuntimeError(f"{ctx.name}: no solver resolved")
    timeout = None
    if ctx.deadline is not None:
        timeout = max(1.0, ctx.deadline - time.monotonic())
    out = execute(
        ctx.solver.adapter,
        model_view,
        settings,
        limits=RunLimits(timeout_s=timeout if timeout is not None else RunLimits().timeout_s),
        cancel=_CtxCancel(ctx),  # type: ignore[arg-type]
    )
    if report:
        for w in out.warnings:
            ctx.warn(f"{out.adapter_id}: {w}")
        for f in out.flags:
            ctx.warn(f"{out.adapter_id} [{f.code}, {f.status}]: {f.message}")
    for d in out.domain_warnings:
        ctx.flag_domain(
            f"{out.adapter_id}:{d.variable}",
            float(d.value),
            d.bound.lo,
            d.bound.hi,
            message=f"{out.adapter_id}: {d.variable} = {d.value:.4g} outside the adapter's "
            f"valid domain [{d.bound.lo:.4g}, {d.bound.hi:.4g}] {d.bound.unit}",
        )
    return out


def _reference(ctx: NodeContext, model: Any) -> tuple[float, float, float, list[float]]:
    """``(S, b, c̄, moment reference)``: ``/geometry/reference``, else the main wing's
    planform area, span and MAC with the MAC quarter chord as moment reference (the aero
    adapters' own default)."""
    from aeroforge.model import mac_leading_edge, mean_aerodynamic_chord, planform_area, span

    ref = model.geometry.reference
    if ref is not None:
        return (float(ref.area), float(ref.span), float(ref.chord),
                [float(x) for x in ref.moment_reference])
    mains = [w for w in model.geometry.wings.values() if w.role == "main_wing"]
    if len(mains) != 1:
        raise ValueError("need /geometry/reference or exactly one main_wing")
    w = mains[0]
    mac = float(mean_aerodynamic_chord(w))
    le = [float(x) for x in mac_leading_edge(w)]
    ctx.warn("no /geometry/reference: reference values from the main wing, moment reference "
             "at its MAC quarter chord")
    return float(planform_area(w)), float(span(w)), mac, [le[0] + 0.25 * mac, 0.0, le[2]]


# ----------------------------------------------------------------------------- aero.sweep
class SweepSettings(Frozen):
    condition: str
    """Operating condition id (airspeed and altitude of the sweep)."""
    alpha_deg: list[float] = Field(
        default_factory=lambda: [-4.0, -2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0], min_length=3
    )
    """Angles of attack, degrees (body x axis = −structural x)."""
    options: dict[str, Any] = Field(default_factory=dict)
    """Adapter-specific options passed through (AVL: ``nchord``, ``nspan``, …), as for
    ``aero.derivatives``."""
    convergence: bool = True
    """Let the adapter run its discretisation study (AVL: :data:`~aeroforge.solvers.aero.avl.
    STUDY_LEVELS`, four extra lattices, ≈ 60–70 % more run time; an unconverged quantity
    appears in ``solver_warnings``). ``False`` skips it (AVL then flags the result
    ``avl.lattice_not_assessed``); only passed to the adapter when ``False``."""


class AeroSweepNode(AnalysisNode):
    """α sweep at one operating condition from an ``aero_coefficients`` adapter; output is the
    :class:`~aeroforge.analyses.nodes.aero.AeroSweepOutput` contract (role ``aero_sweep``)."""

    type_id = "aero.sweep"
    #: 8: AVL translation v6, optional discrete control gains.
    #: 7: AVL translation v4, isolated fuselage pitch slope in the output.
    #: 6: AeroSandbox adapter v8 (#275: unknown top-level settings refused);
    #: 4: adapter v6 (#118: camber_normals option, camber-discretisation flag estimate,
    #: camber-definition flag, unknown solver options refused, AVL lattice options dropped
    #: with a warning); 3 was #238, 2 #234
    version = "8"
    reads = AERO_READS
    produces = AeroSweepOutput
    solver = "aero_coefficients"
    fidelity = "low"
    provenance = "solver_output"
    settings_model = SweepSettings
    timeout_s = 600.0

    def run(self, ctx: NodeContext) -> AeroSweepOutput:
        from aeroforge.solvers.aero._asb import FlightCondition

        st = SweepSettings.model_validate(ctx.settings)
        model = aero_view(ctx)
        cond = flight_condition(ctx, st.condition)
        area, _span, chord, mref = _reference(ctx, model)
        alphas = [math.radians(a) for a in st.alpha_deg]
        out = run_adapter(
            ctx,
            {"aircraft": model, "moment_ref_struct": mref},
            {
                "conditions": [
                    FlightCondition(
                        velocity=cond.velocity,
                        altitude=cond.altitude,
                        alpha=a,
                        delta_isa=cond.delta_isa,
                    )
                    for a in alphas
                ],
                **({"options": dict(st.options)} if st.options else {}),
                **({} if st.convergence else {"convergence": False}),
            },
        )
        v = out.values
        return AeroSweepOutput(
            alpha=alphas,
            CL=[float(x) for x in v["CL"]],
            CD=[float(x) for x in v["CD"]],
            Cm=[float(x) for x in v["Cm"]],
            moment_ref_x=mref[0],
            reference_area=area,
            mac=chord,
            solver=f"{out.adapter_id} {out.solver_version or ''}".strip(),
            mach=cond.mach,
            reynolds=cond.reynolds_per_m * chord,
            body_cm_alpha=out.settings.get("body_cm_alpha"),
            solver_warnings=[f"{out.adapter_id}: {w}" for w in out.warnings]
            + [f"{out.adapter_id} [{f.code}, {f.status}]: {f.message}" for f in out.flags],
        )


# ------------------------------------------------------------------------ aero.derivatives
class DerivativeSettings(Frozen):
    roll_yaw: bool = False
    """Replace isolated-wing yaw due to roll with the low-speed DATCOM approximation."""
    aileron_yaw: AileronYawData | None = None
    """Optional measured aileron yaw/roll relationship as a function of wing loading."""
    lateral_buildup: bool = False
    """Experimental DATCOM wing-body and fin response to sideslip and yaw.
    Requires AVL with trailing-leg forces and a conventional low-wing layout."""
    refine_trim: bool = False
    """Iterate the local two-equation solve until both coefficient residuals are ≤1e-8.
    Requires elevator derivatives. The default remains the single linear step."""
    condition: str
    """Operating condition id (airspeed, altitude)."""
    mass_case: str = "all_items"
    """Mass case of the ``mass`` input: weight to trim and the moment reference (its CG)."""
    convergence: bool = True
    """Run the adapter's discretisation study at the trim point and report whether it
    converged (``lattice_converged``). AVL: the lattice halved once and twice in both
    directions and once in each direction alone (:data:`~aeroforge.solvers.aero.avl.
    STUDY_LEVELS`), ≈ 60–70 % more run time."""
    options: dict[str, Any] = Field(default_factory=dict)
    """Adapter-specific options passed through (AVL: ``nchord``, ``nspan``, …)."""


#: (output field, adapter key) of every derivative reported; the adapter's body-axis
#: derivatives about the CG (rates per p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V).
DERIVATIVE_KEYS = (
    ("CL_alpha", "CL_alpha"),
    ("CL_q", "CL_q"),
    ("Cm_alpha", "Cm_alpha"),
    ("Cm_q", "Cm_q"),
    ("CY_beta", "CY_beta"),
    ("CY_p", "CY_p"),
    ("CY_r", "CY_r"),
    ("Cl_beta", "Cl_beta"),
    ("Cl_p", "Cl_p"),
    ("Cl_r", "Cl_r"),
    ("Cn_beta", "Cn_beta"),
    ("Cn_p", "Cn_p"),
    ("Cn_r", "Cn_r"),
)
#: (output field, adapter key) of the control derivatives, by AeroForge control role.
CONTROL_KEYS = (
    ("CL_delta_elevator", "CL_delta_elevator"),
    ("Cm_delta_elevator", "Cm_delta_elevator"),
    ("CY_delta_aileron", "CY_delta_aileron"),
    ("Cl_delta_aileron", "Cl_delta_aileron"),
    ("Cn_delta_aileron", "Cn_delta_aileron"),
    ("CY_delta_rudder", "CY_delta_rudder"),
    ("Cl_delta_rudder", "Cl_delta_rudder"),
    ("Cn_delta_rudder", "Cn_delta_rudder"),
)


class DerivativesOutput(Frozen):
    condition: str
    airspeed: MPS
    altitude: M
    density: Annotated[float, Q("kg/m^3")]
    mach: ONE
    q_dyn: PA
    mass: KG
    cg_x: M
    cg_y: M
    cg_z: M
    reference_area: M2
    reference_span: M
    reference_chord: M
    cl_required: ONE
    """Lift coefficient of 1 g level flight, m g / (q̄ S)."""
    alpha_trim: RAD
    """α of the adapter's trim (lift = weight, C_m = 0 about the CG)."""
    elevator_trim: RAD | None
    """Elevator of that trim (None: no elevator in the model; then C_m is not trimmed)."""
    CL_trim: ONE
    """C_L of the adapter run at the trim point (differs from ``cl_required`` by the
    nonlinearity of the adapter between the two runs)."""
    Cm_trim: ONE
    """C_m about the CG of the adapter run at the trim point."""
    CL0: ONE
    """``CL_trim − CL_α α_trim − CL_δe δe_trim``: intercept of the linear model at the trim."""
    Cm0: ONE
    """``Cm_trim − Cm_α α_trim − Cm_δe δe_trim``."""
    CL_alpha: PER_RAD
    CL_q: ONE
    Cm_alpha: PER_RAD
    Cm_q: ONE
    CY_beta: PER_RAD
    CY_p: ONE
    CY_r: ONE
    Cl_beta: PER_RAD
    Cl_p: ONE
    Cl_r: ONE
    Cn_beta: PER_RAD
    Cn_p: ONE
    Cn_r: ONE
    CL_delta_elevator: PER_RAD | None = None
    Cm_delta_elevator: PER_RAD | None = None
    CY_delta_aileron: PER_RAD | None = None
    Cl_delta_aileron: PER_RAD | None = None
    Cn_delta_aileron: PER_RAD | None = None
    CY_delta_rudder: PER_RAD | None = None
    Cl_delta_rudder: PER_RAD | None = None
    Cn_delta_rudder: PER_RAD | None = None
    neutral_point_x: M | None = None
    """Adapter neutral point (structural x), if it reports one."""
    static_margin: ONE | None = None
    """``(x_np − x_cg)/c̄``."""
    lattice_converged: bool | None = None
    """Adapter discretisation study verdict (None: not run or not reported)."""
    axes: str = "body axes (x fwd, y right, z down) about the CG; rates per p̂, q̂, r̂"
    solver: str


def _scalar(values: dict[str, Any], key: str) -> float | None:
    if key not in values:
        return None
    v = values[key]
    try:
        return float(v[0])
    except (TypeError, IndexError):
        return float(v)


# Algebraic residual target, four decades below AVL's 1e-4 lattice study
# floor. This certifies only the equation solve at the selected mesh.
_TRIM_TOL = 1e-8


def _trim_increment(values: dict[str, Any], required: float) -> tuple[float, float]:
    """Newton correction to α and elevator [rad] at fixed q and reference CG."""
    keys = ("CL", "Cm", "CL_alpha", "Cm_alpha", "CL_delta_elevator", "Cm_delta_elevator")
    row = [_scalar(values, key) for key in keys]
    if any(x is None or not math.isfinite(x) for x in row):
        raise ValueError("refining trim requires finite lift, moment and α/elevator derivatives")
    cl, cm, cla, cma, cle, cme = (x for x in row if x is not None)
    det = cla * cme - cle * cma
    if not math.isfinite(det) or abs(det) < 1e-12 * max(1.0, abs(cla * cme), abs(cle * cma)):
        raise ValueError("singular trim equations (CL_α Cm_δe − CL_δe Cm_α ≈ 0)")
    da = ((required - cl) * cme + cle * cm) / det
    de = (-cm * cla - cma * (required - cl)) / det
    if not (math.isfinite(da) and math.isfinite(de)):
        raise ValueError("nonfinite trim correction")
    return da, de


class AeroDerivativesNode(AnalysisNode):
    """Stability and control derivatives about the CG at the 1 g trim point of one operating
    condition, from an ``aero_derivatives`` adapter (AVL preferred: it has control
    derivatives and a discretisation study)."""

    type_id = "aero.derivatives"
    #: 8: optional wing yaw models and matched-load transfer.
    #: 7: optional low-speed lateral buildup.
    #: 6: AVL translation v4, experimental section, flap and fuselage corrections.
    #: 5: AeroSandbox adapter v8 (#275: unknown top-level settings refused);
    #: 3: adapter v6 (#118: camber_normals option, camber-discretisation flag estimate,
    #: camber-definition flag, unknown solver options refused, AVL lattice options dropped
    #: with a warning); 2 was #238
    version = "8"
    reads = AERO_READS
    needs = ("mass",)
    produces = DerivativesOutput
    solver = "aero_derivatives"
    fidelity = "low"
    provenance = "solver_output"
    settings_model = DerivativeSettings
    timeout_s = 900.0

    @classmethod
    def relative_change_floors(cls, settings: Mapping[str, Any]) -> dict[str, float]:
        """Only iterated trim solves for zero moment to a specified tolerance."""
        return {"/Cm_trim": _TRIM_TOL} if settings.get("refine_trim") else {}

    def run(self, ctx: NodeContext) -> DerivativesOutput:
        from aeroforge.analyses._atmosphere import G0
        from aeroforge.solvers.aero._asb import FlightCondition

        st = DerivativeSettings.model_validate(ctx.settings)
        if (st.roll_yaw or st.aileron_yaw is not None) and not st.lateral_buildup:
            raise ValueError("wing yaw corrections require lateral_buildup")
        model = aero_view(ctx)
        cond = flight_condition(ctx, st.condition)
        area, span_, chord, _mref = _reference(ctx, model)
        cases = {c.name: c for c in ctx.input("mass").cases}  # type: ignore[attr-defined]
        if st.mass_case not in cases:
            raise ValueError(f"mass case {st.mass_case!r} not in the mass input ({sorted(cases)})")
        mc = cases[st.mass_case]
        mass = float(mc.mass.value)
        cg = [float(mc.cg_x.value), float(mc.cg_y.value), float(mc.cg_z.value)]
        cl_req = mass * G0 / (cond.q_dyn * area)
        view = {"aircraft": model, "moment_ref_struct": cg}

        def fc(alpha: float) -> Any:
            return FlightCondition(
                velocity=cond.velocity, altitude=cond.altitude, alpha=alpha,
                delta_isa=cond.delta_isa,
            )

        # 1. linear model at α = 0, controls neutral (no discretisation study: only a guess)
        opts = {"options": dict(st.options)} if st.options else {}
        base = run_adapter(ctx, view, {"conditions": [fc(0.0)], "derivatives": True,
                                       "convergence": False, **opts}, report=False).values
        cl0, cm0 = _scalar(base, "CL"), _scalar(base, "Cm")
        cla, cma = _scalar(base, "CL_alpha"), _scalar(base, "Cm_alpha")
        cle, cme = _scalar(base, "CL_delta_elevator"), _scalar(base, "Cm_delta_elevator")
        if None in (cl0, cm0, cla, cma):
            raise ValueError("the adapter did not report CL, Cm and their α derivatives")
        assert cl0 is not None and cm0 is not None and cla is not None and cma is not None
        # 2. trim of that linear model: CL = CL_req and Cm = 0 (2×2 linear solve)
        if cle is not None and cme is not None:
            a_t, de_t = _trim_increment(base, cl_req)
            if st.refine_trim:
                # Re-linearize at the new point. Keep the expensive mesh
                # study for the final state, which is checked independently.
                for _ in range(4):
                    trial = run_adapter(
                        ctx, view, {"conditions": [fc(a_t)], "controls": {"elevator": de_t},
                                    "derivatives": True, "convergence": False, **opts},
                        report=False,
                    ).values
                    cl, cm = _scalar(trial, "CL"), _scalar(trial, "Cm")
                    if (cl is not None and cm is not None
                            and abs(cl - cl_req) <= _TRIM_TOL and abs(cm) <= _TRIM_TOL):
                        break
                    da, de_step = _trim_increment(trial, cl_req)
                    a_t, de_t = a_t + da, de_t + de_step
            controls = {"elevator": de_t}
        else:
            if st.refine_trim:
                raise ValueError("refine_trim requires elevator derivatives")
            ctx.warn("no elevator: α trimmed for lift only, C_m about the CG left untrimmed")
            a_t, de_t, controls = (cl_req - cl0) / cla, None, {}
        # 3. derivatives at the trim point, with the adapter's discretisation study
        out = run_adapter(
            ctx,
            view,
            {
                "conditions": [fc(a_t)],
                "controls": controls,
                "derivatives": True,
                "convergence": st.convergence,
                **opts,
            },
        )
        v = out.values
        vals = {f: _scalar(v, k) for f, k in (*DERIVATIVE_KEYS, *CONTROL_KEYS)}
        missing = [f for f, _ in DERIVATIVE_KEYS if vals[f] is None]
        if missing:
            raise ValueError(f"adapter {out.adapter_id} did not report {missing}")
        cl_t, cm_t = _scalar(v, "CL"), _scalar(v, "Cm")
        assert cl_t is not None and cm_t is not None
        if st.refine_trim and not (abs(cl_t - cl_req) <= _TRIM_TOL and abs(cm_t) <= _TRIM_TOL):
            raise ValueError(f"trim solve failed: CL residual {cl_t - cl_req:.6g}, "
                             f"Cm {cm_t:.6g}, tolerance {_TRIM_TOL:g}")
        if abs(cl_t - cl_req) > 0.01 * abs(cl_req) or abs(cm_t) > 0.005:
            ctx.warn(
                f"trim residual after the linear step: C_L {cl_t:.4f} vs required "
                f"{cl_req:.4f}, C_m {cm_t:.2e} (adapter nonlinear between α=0 and α_trim)"
            )
        cla_t, cma_t = vals["CL_alpha"], vals["Cm_alpha"]
        assert cla_t is not None and cma_t is not None
        cle_t, cme_t = vals["CL_delta_elevator"] or 0.0, vals["Cm_delta_elevator"] or 0.0
        de = de_t or 0.0
        x_np = _scalar(v, "x_np_struct")
        conv = v.get("lattice_converged")
        if conv is not None:
            try:
                conv = bool(conv[0])
            except (TypeError, IndexError):
                conv = bool(conv)
        # The adapter's per-quantity discretisation indicators are indicators, not bounds:
        # nothing here turns them into an error bar, so the numerical error stays unquantified.
        if conv is False:
            ctx.warn(
                f"{out.adapter_id} discretisation study did not converge at the trim point "
                "(lattice_converged = false); numerical error of the derivatives is unquantified"
            )
        solver = f"{out.adapter_id} {out.solver_version or ''}".strip()
        if st.lateral_buildup:
            import numpy as np

            from ._lateral import buildup, fin_off

            if out.adapter_id != "avl" or st.options.get("trailing_leg_forces") is not True:
                raise ValueError("lateral buildup requires AVL with trailing_leg_forces enabled")
            lat = buildup(model, cg, a_t, cond.mach, cond.reynolds_per_m)
            bare, bare_options = fin_off(model, st.options)
            no_fin = run_adapter(
                ctx, {**view, "aircraft": bare},
                {"conditions": [fc(a_t)], "controls": controls, "derivatives": True,
                 "convergence": st.convergence, "options": bare_options},
            ).values
            if st.convergence:
                bare_ok = bool(np.all(no_fin.get("lattice_converged", False)))
                if not bare_ok:
                    ctx.warn("Fin-off AVL discretisation study did not converge at the trim point")
                conv = bool(conv and bare_ok)
            reduced = {k: float(no_fin[k][0]) for _, k in DERIVATIVE_KEYS}
            vals.update(lat.apply({k: float(v[k][0]) for _, k in DERIVATIVE_KEYS}, reduced, a_t))
            solver += " + experimental DATCOM lateral buildup"
            ctx.warn("Experimental wing-body and fin sideslip and yaw-rate buildup. "
                     "Fin-off AVL uses the same trim. Lattice flags cover the AVL solves only.")
            if st.roll_yaw or st.aileron_yaw is not None:
                from ._yaw import yaw_updates

                wing, wing_options = fin_off(model, st.options, wing_only=True)
                isolated = run_adapter(
                    ctx, {**view, "aircraft": wing},
                    {"conditions": [fc(a_t)], "derivatives": True, "convergence": st.convergence,
                     "options": wing_options},
                ).values
                if st.convergence:
                    wing_ok = bool(np.all(isolated.get("lattice_converged", False)))
                    if not wing_ok:
                        ctx.warn("Isolated wing AVL discretisation study did not converge")
                    conv = bool(conv and wing_ok)
                wing_vals = {k: float(isolated[k][0]) for k in ("CL", "Cl_p", "Cn_p", "Cl_r", "Cn_r")}
                vals.update(yaw_updates(model, cg[0], cg[2], a_t, cond.mach, vals, wing_vals,
                                        roll_yaw_enabled=st.roll_yaw, aileron=st.aileron_yaw))
                if st.roll_yaw:
                    solver += " + DATCOM wing yaw due to roll"
                    ctx.warn("Isolated wing yaw due to roll uses the DATCOM induced-polar approximation")
                if st.aileron_yaw is not None:
                    solver += " + measured aileron yaw"
                    ctx.warn(f"Experimental transfer at matched wing loading from {st.aileron_yaw.source}. "
                             "Digitization and configuration differences affect the prediction.")

        return DerivativesOutput(
            condition=cond.name,
            airspeed=cond.velocity,
            altitude=cond.altitude,
            density=cond.density,
            mach=cond.mach,
            q_dyn=cond.q_dyn,
            mass=mass,
            cg_x=cg[0],
            cg_y=cg[1],
            cg_z=cg[2],
            reference_area=area,
            reference_span=span_,
            reference_chord=chord,
            cl_required=cl_req,
            alpha_trim=a_t,
            elevator_trim=de_t,
            CL_trim=cl_t,
            Cm_trim=cm_t,
            CL0=cl_t - cla_t * a_t - cle_t * de,
            Cm0=cm_t - cma_t * a_t - cme_t * de,
            neutral_point_x=x_np,
            static_margin=None if x_np is None else (x_np - cg[0]) / chord,
            lattice_converged=conv,
            solver=solver,
            **vals,  # type: ignore[arg-type]
        )
