"""Graph node: neutral point, static margin and CG-envelope check."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from aeroforge.analyses.accuracy import estimate, estimate_type
from aeroforge.analyses.fixed_wing.stability import (
    cg_envelope_check,
    fit_longitudinal_slopes,
    neutral_point,
    neutral_point_standard_error,
)
from aeroforge.analyses.nodes._common import ONE, Frozen, M
from aeroforge.analyses.nodes.aero import sweep_arrays
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class StabilitySettings(Frozen):
    alpha_min: float = -0.0873
    """Lower end of the linear α fit window, rad (default −5°)."""
    alpha_max: float = 0.1396
    """Upper end, rad (default 8°)."""
    min_static_margin: float = Field(0.05, ge=0.0)
    """Required static margin (fraction of MAC) — a design choice, set it per programme."""
    x_cg_forward_limit: float | None = None
    x_cg_aft_limit: float | None = None


class CaseMargin(Frozen):
    name: str
    x_cg: M
    static_margin: ONE
    ok: bool
    issues: list[str]


EstM = estimate_type("m")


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
    version = "2"
    needs = ("aero_sweep", "mass")
    reads = ("/geometry/wings/*", "/geometry/reference")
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
        if sl.max_residual > 0.01:
            ctx.warn(
                f"linear fit residual {sl.max_residual:.3g}: aero data not linear in the α window"
            )
        mac = a["mac"]
        if abs(mac - ref.mac) > 1e-6 * ref.mac:
            ctx.warn("aero_sweep MAC differs from model reference MAC; using the aero_sweep value")
        x_np = neutral_point(sl, mac)
        cases = [{"name": c.name, "x_cg": c.cg_x.value} for c in ctx.input("mass").cases]  # type: ignore[attr-defined]
        rows = cg_envelope_check(
            cases,
            x_np,
            mac,
            min_static_margin=st.min_static_margin,
            x_cg_forward_limit=st.x_cg_forward_limit,
            x_cg_aft_limit=st.x_cg_aft_limit,
        )
        se = neutral_point_standard_error(sl, mac)
        return StabilityOutput(
            neutral_point=estimate(
                "m",
                x_np,
                numerical_error=se,
                method="regression standard error of the α-sweep slopes (delta method)",
                basis="inherits the aero solver's model-form uncertainty (unquantified until benchmarked); "
                "linear moment transfer neglects drag and vertical offsets",
                validity="outside_domain" if sl.max_residual > 0.01 else "unvalidated",
            ),
            cl_alpha=sl.cl_alpha,
            cm_alpha=sl.cm_alpha,
            moment_ref_x=sl.moment_ref_x,
            neutral_point_x=x_np,
            neutral_point_mac_fraction=(x_np - ref.mac_le_x) / mac,
            mac=mac,
            cases=[CaseMargin(**r) for r in rows],
            all_ok=all(r["ok"] for r in rows),
        )
