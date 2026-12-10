"""Interface consumed by aero-dependent nodes, and the drag-polar node.

``AeroSweepOutput`` is the contract an upstream aerodynamic node (an adapter-backed node from
``aeroforge.solvers``) must satisfy for role ``aero_sweep``: an α sweep at fixed flight
condition with lift, drag and pitching moment about ``moment_ref_x`` (structural frame).
Any pydantic output with these fields works (duck typing on field names).
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from aeroforge.analyses.accuracy import estimate, estimate_type
from aeroforge.analyses.fixed_wing.polar import fit_parabolic_polar
from aeroforge.analyses.nodes._common import ONE, Frozen, M
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class AeroSweepOutput(Frozen):
    alpha: list[Annotated[float, Q("rad")]]
    CL: list[Annotated[float, Q("1")]]
    CD: list[Annotated[float, Q("1")]]
    Cm: list[Annotated[float, Q("1")]]
    moment_ref_x: M
    reference_area: Annotated[float, Q("m^2")]
    mac: M
    solver: str = ""


def sweep_arrays(up: Any) -> dict[str, Any]:
    try:
        return {k: getattr(up, k) for k in ("alpha", "CL", "CD", "Cm", "moment_ref_x", "mac")}
    except AttributeError as e:
        raise ValueError(f"upstream aero_sweep output lacks a required field: {e}") from e


class PolarSettings(Frozen):
    cl_min: float = -10.0
    cl_max: float = 10.0
    """Fit only samples with ``cl_min ≤ C_L ≤ cl_max`` (exclude stall / non-parabolic data)."""
    symmetric: bool = False


EstOne = estimate_type("1")


class PolarOutput(Frozen):
    cd0_estimate: EstOne  # type: ignore[valid-type]
    k_estimate: EstOne  # type: ignore[valid-type]
    cd0: ONE
    k: ONE
    cl_min_drag: ONE
    cl_fit_min: ONE
    cl_fit_max: ONE
    rms_residual: ONE
    max_lift_to_drag: ONE
    cl_max_lift_to_drag: ONE
    n_points: Annotated[int, Field(json_schema_extra={"unit": "1"})]


class DragPolarNode(AnalysisNode):
    """Least-squares parabolic polar ``C_D = C_D0 + K (C_L − C_L,minD)²`` of an aero sweep."""

    type_id = "performance.drag_polar"
    version = "2"
    needs = ("aero_sweep",)
    produces = PolarOutput
    fidelity = "low"
    provenance = "solver_output"  # post-processing of solver data
    settings_model = PolarSettings

    def run(self, ctx: NodeContext) -> PolarOutput:
        st = PolarSettings.model_validate(ctx.settings)
        a = sweep_arrays(ctx.input("aero_sweep"))
        pts = [
            (cl, cd)
            for cl, cd in zip(a["CL"], a["CD"], strict=True)
            if st.cl_min <= cl <= st.cl_max
        ]
        if len(pts) < 3:
            raise ValueError("fewer than 3 samples inside the C_L fit window")
        p = fit_parabolic_polar([x for x, _ in pts], [y for _, y in pts], symmetric=st.symmetric)
        for w in p.warnings:
            ctx.warn(w)
        method = "least-squares standard error of the fit (delta method)"
        basis = "inherits the aero solver's model-form uncertainty (unquantified until benchmarked)"
        return PolarOutput(
            cd0_estimate=estimate(
                "1",
                p.cd0,
                numerical_error=p.cd0_se,
                method=method,
                basis=basis,
                notes=list(p.warnings),
            ),
            k_estimate=estimate("1", p.k, numerical_error=p.k_se, method=method, basis=basis),
            cd0=p.cd0,
            k=p.k,
            cl_min_drag=p.cl_min_drag,
            cl_fit_min=p.cl_range[0],
            cl_fit_max=p.cl_range[1],
            rms_residual=p.rms_residual,
            max_lift_to_drag=p.max_lift_to_drag,
            cl_max_lift_to_drag=p.cl_max_ld,
            n_points=len(pts),
        )
