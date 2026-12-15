"""Graph node: neutral point, static margin and CG-envelope check."""

from __future__ import annotations

import math
from typing import Annotated

from pydantic import Field

from aeroforge.analyses.accuracy import Validity, estimate, estimate_type
from aeroforge.analyses.fixed_wing.stability import (
    cg_envelope_check,
    fit_longitudinal_slopes,
    neutral_point,
    neutral_point_standard_error,
)
from aeroforge.analyses.nodes._common import (
    ONE,
    Frozen,
    M,
    flag_range,
    outside_domain_estimates,
)
from aeroforge.analyses.nodes.aero import sweep_arrays
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class StabilitySettings(Frozen):
    alpha_min: float = -0.0873
    """Lower end of the linear α fit window, rad (default −5°)."""
    alpha_max: float = 0.1396
    """Upper end, rad (default 8°)."""
    max_linear_residual: float = Field(0.01, gt=0)
    """Largest |residual| of the linear C_L(α), C_m(α) fits for which the slopes (and the
    neutral point) are within the method's domain; exceeding it raises a domain flag."""
    min_static_margin: float = Field(0.05, ge=0.0)
    """Required static margin (fraction of MAC) — a design choice, set it per programme."""
    x_cg_forward_limit: float | None = None
    x_cg_aft_limit: float | None = None


#: Sweep solvers (adapter ids) that analyse each lifting surface in isolation: no wing→tail
#: downwash, so a tail's contribution to C_L,α and C_m,α is not reduced by (1 − dε/dα) and the
#: neutral point lies aft of the true one (issue #174: Navion 57 % MAC against AVL's 50 %).
NO_DOWNWASH_SOLVERS = ("asb.aerobuildup",)
#: Wing roles that sit in another surface's downwash (or put the main wing in their upwash).
DOWNWASH_ROLES = ("horizontal_tail", "v_tail", "canard")
#: Sweep solvers (adapter ids) that model lifting surfaces only: a fuselage or other body in the
#: model is left out, and its (usually destabilising) C_m,α with it, so the neutral point tends
#: to lie aft of the true one and the static margin is overstated by an unquantified amount.
NO_BODY_SOLVERS = ("avl", "asb.vlm")

EstM = estimate_type("m")
EstOne = estimate_type("1")


class CaseMargin(Frozen):
    name: str
    x_cg: M
    static_margin: EstOne  # type: ignore[valid-type]
    """``(x_np − x_cg)/c̄`` with accuracy metadata (fraction of MAC)."""
    ok: bool
    issues: list[str]


class StabilityOutput(Frozen):
    neutral_point: EstM  # type: ignore[valid-type]
    cl_alpha: Annotated[float, Q("1/rad")]
    cm_alpha: Annotated[float, Q("1/rad")]
    moment_ref_x: M
    neutral_point_x: M
    neutral_point_mac_fraction: ONE
    mac: M
    cases: list[CaseMargin]
    all_ok: bool


class StaticStabilityNode(AnalysisNode):
    type_id = "stability.static"
    version = "7"
    needs = ("aero_sweep", "mass")
    reads = ("/geometry/wings/*", "/geometry/bodies/*", "/geometry/reference")
    produces = StabilityOutput
    fidelity = "low"
    provenance = "solver_output"
    settings_model = StabilitySettings

    def run(self, ctx: NodeContext) -> StabilityOutput:
        from aeroforge.analyses.nodes._common import reference_geometry

        st = StabilitySettings.model_validate(ctx.settings)
        a = sweep_arrays(ctx.input("aero_sweep"))
        ref = reference_geometry(ctx)
        sl = fit_longitudinal_slopes(
            a["alpha"], a["CL"], a["Cm"], a["moment_ref_x"], (st.alpha_min, st.alpha_max)
        )
        linear = flag_range(
            ctx,
            "linear_fit_max_residual",
            sl.max_residual,
            None,
            st.max_linear_residual,
            f"linear fit residual {sl.max_residual:.3g}: aero data not linear in the α window",
        )
        mac = a["mac"]
        if abs(mac - ref.mac) > 1e-6 * ref.mac:
            ctx.warn("aero_sweep MAC differs from model reference MAC; using the aero_sweep value")
        x_np = neutral_point(sl, mac)
        mass_cases = list(ctx.input("mass").cases)  # type: ignore[attr-defined]
        cases = [{"name": c.name, "x_cg": c.cg_x.value} for c in mass_cases]
        rows = cg_envelope_check(
            cases,
            x_np,
            mac,
            min_static_margin=st.min_static_margin,
            x_cg_forward_limit=st.x_cg_forward_limit,
            x_cg_aft_limit=st.x_cg_aft_limit,
        )
        se = neutral_point_standard_error(sl, mac)
        basis = (
            "inherits the aero solver's model-form uncertainty (unquantified until "
            "benchmarked); linear moment transfer neglects drag and vertical offsets"
        )
        solver_id = str(getattr(ctx.input("aero_sweep"), "solver", "")).split(" ")[0]
        roles = sorted({
            str(w.get("role"))
            for w in ctx.match("/geometry/wings/*").values()
            if w.get("role") in DOWNWASH_ROLES
        })
        downwash_ok = True
        if solver_id in NO_DOWNWASH_SOLVERS and roles:
            downwash_ok = False
            ctx.flag_domain(
                "wing_tail_downwash",
                None,
                message=f"the aero_sweep solver {solver_id!r} analyses each lifting surface in "
                f"isolation (no wing→tail downwash), but the model has a {', '.join(roles)}: "
                "the tail's lift slope is not reduced by (1 − dε/dα), so the neutral point is "
                "aft of the true one and the static margin is too large. Feed the node from a "
                "sweep that models the wake (e.g. aero.sweep with solver 'avl')",
            )
        bodies = sorted(p.rsplit("/", 1)[-1] for p in ctx.match("/geometry/bodies/*"))
        body_slope = getattr(ctx.input("aero_sweep"), "body_cm_alpha", None)
        if body_slope is not None:
            basis += f"; isolated fuselage pitch slope {body_slope:.6g}/rad, no interference"
        elif solver_id in NO_BODY_SOLVERS and bodies:
            msg = (
                f"the aero_sweep solver {solver_id!r} models lifting surfaces only: the "
                f"bodies {bodies} are not in the sweep. A fuselage's C_m,α is usually "
                "destabilising, so the neutral point tends to lie aft of the true one and the "
                "static margin to be overstated (by an unquantified amount)"
            )
            ctx.flag_domain("bodies_not_modelled", None, message=msg)
            ctx.warn(msg)
            basis += f"; bodies {bodies} not modelled by {solver_id}"
        for w in getattr(ctx.input("aero_sweep"), "solver_warnings", None) or ():
            ctx.warn(f"aero_sweep: {w}")
        validity: Validity = "unvalidated" if linear and downwash_ok else "outside_domain"
        margins = []
        for row, mc in zip(rows, mass_cases, strict=True):
            # Upstream domain propagation: a mass case outside its domain (e.g. heavier than MTOM)
            # makes that case's static margin outside_domain too
            case_validity = validity
            bad = outside_domain_estimates(mc)
            if bad:
                ctx.flag_domain(
                    f"upstream:mass/{mc.name}",
                    None,
                    message=f"mass case {mc.name!r} is outside its validity domain "
                    f"(outside_domain estimates: {', '.join(bad)}); its static margin "
                    "inherits outside_domain",
                )
                case_validity = "outside_domain"
            cg_err = mc.cg_x.numerical_error or 0.0
            notes = []
            if mc.cg_x.mc_samples:
                notes.append(
                    f"CG Monte Carlo σ(x_cg) = {mc.cg_x.mc_std:.4g} m ⇒ σ(SM) = "
                    f"{mc.cg_x.mc_std / mac:.4g} MAC from the mass node's uncertainty sampling"
                )
            margins.append(
                CaseMargin(
                    name=str(row["name"]),
                    x_cg=float(row["x_cg"]),  # type: ignore[arg-type]
                    static_margin=estimate(
                        "1",
                        float(row["static_margin"]),  # type: ignore[arg-type]
                        numerical_error=math.hypot(se or 0.0, cg_err) / mac,
                        method="hypot(neutral-point regression standard error"
                        + (" [exact 2-point fit: 0]" if se is None else "")
                        + ", CG rounding bound) / MAC",
                        basis=basis,
                        validity=case_validity,
                        notes=notes,
                    ),
                    ok=bool(row["ok"]),
                    issues=list(row["issues"]),  # type: ignore[call-overload]
                )
            )
        return StabilityOutput(
            neutral_point=estimate(
                "m",
                x_np,
                numerical_error=se,
                method="regression standard error of the α-sweep slopes (delta method)",
                basis=basis,
                validity=validity,
            ),
            cl_alpha=sl.cl_alpha,
            cm_alpha=sl.cm_alpha,
            moment_ref_x=sl.moment_ref_x,
            neutral_point_x=x_np,
            neutral_point_mac_fraction=(x_np - ref.mac_le_x) / mac,
            mac=mac,
            cases=margins,
            all_ok=all(r["ok"] for r in rows),
        )
