"""Interface consumed by aero-dependent nodes, and the drag-polar node.

``AeroSweepOutput`` is the contract an upstream aerodynamic node (an adapter-backed node from
``aeroforge.solvers``) must satisfy for role ``aero_sweep``: an α sweep at fixed flight
condition with lift, drag and pitching moment about ``moment_ref_x`` (structural frame).
Any pydantic output with these fields works (duck typing on field names).
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from aeroforge.analyses.accuracy import Validity, estimate, estimate_type
from aeroforge.analyses.fixed_wing.polar import fit_parabolic_polar
from aeroforge.analyses.nodes._common import ONE, Frozen, M, flag_range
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
    mach: Annotated[float, Q("1")] | None = None
    """Freestream Mach number of the sweep, if the upstream node states it."""
    reynolds: Annotated[float, Q("1")] | None = None
    """Reynolds number of the sweep based on ``mac``, if the upstream node states it."""
    body_cm_alpha: Annotated[float, Q("1/rad")] | None = None
    """Isolated fuselage pitch slope included in the sweep, if estimated separately."""
    solver_warnings: list[str] = Field(default_factory=list)
    """The solver adapter's warnings and flags for this sweep (e.g. an unconverged lattice), so
    that consumers can pass them on; empty if the upstream node states none."""


def sweep_arrays(up: Any) -> dict[str, Any]:
    try:
        out = {k: getattr(up, k) for k in ("alpha", "CL", "CD", "Cm", "moment_ref_x", "mac")}
    except AttributeError as e:
        raise ValueError(f"upstream aero_sweep output lacks a required field: {e}") from e
    out["mach"] = getattr(up, "mach", None)
    out["reynolds"] = getattr(up, "reynolds", None)
    return out


class PolarSettings(Frozen):
    cl_min: float = -10.0
    cl_max: float = 10.0
    """Fit only samples with ``cl_min ≤ C_L ≤ cl_max`` (exclude stall / non-parabolic data)."""
    symmetric: bool = False
    mach_range: tuple[float, float] | None = None
    """Mach range over which this polar is accepted (its validity domain), e.g. the span of the
    solver runs it represents or a drag-divergence limit. ``None``: not stated — consumers then
    cannot check Mach and say so in a warning."""
    reynolds_range: tuple[float, float] | None = None
    """Reynolds-number range (based on the sweep's ``mac``) over which this polar is accepted.
    ``None``: not stated (not checked; consumers warn)."""
    max_relative_rms: float = Field(0.02, gt=0)
    """Largest RMS fit residual, as a fraction of mean C_D, for which the parabolic model is
    considered to represent the data (method domain; exceeding it raises a domain flag)."""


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
    mach_range: tuple[ONE, ONE] | None = None
    reynolds_range: tuple[ONE, ONE] | None = None
    reynolds_ref_length: M
    sweep_mach: ONE | None = None
    sweep_reynolds: ONE | None = None


class DragPolarNode(AnalysisNode):
    """Least-squares parabolic polar ``C_D = C_D0 + K (C_L − C_L,minD)²`` of an aero sweep."""

    type_id = "performance.drag_polar"
    version = "3"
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
        # method domain: the parabolic model must represent the data (domain validity flag, not a warning)
        mean_cd = sum(abs(y) for _, y in pts) / len(pts)
        rel_rms = p.rms_residual / mean_cd
        fit_ok = flag_range(
            ctx,
            "polar_relative_rms",
            rel_rms,
            None,
            st.max_relative_rms,
            f"parabolic fit RMS residual {100 * rel_rms:.2f} % of mean C_D exceeds "
            f"{100 * st.max_relative_rms:.1f} %: data are not parabolic over the fit window",
        )
        for name, val, rng in (
            ("Mach", a["mach"], st.mach_range),
            ("Reynolds", a["reynolds"], st.reynolds_range),
        ):
            if rng is not None and rng[0] > rng[1]:
                raise ValueError(f"{name.lower()}_range must be (low, high)")
            if rng is None:
                ctx.warn(
                    f"polar {name} validity range not stated (settings.{name.lower()}_range): "
                    f"downstream nodes cannot check {name}"
                )
            elif val is not None and not rng[0] <= val <= rng[1]:
                ctx.warn(f"sweep {name} {val:.4g} lies outside the stated polar range {rng}")
        method = "least-squares standard error of the fit (delta method)"
        basis = "inherits the aero solver's model-form uncertainty (unquantified until benchmarked)"
        validity: Validity = "unvalidated" if fit_ok else "outside_domain"
        return PolarOutput(
            cd0_estimate=estimate(
                "1",
                p.cd0,
                numerical_error=p.cd0_se,
                method=method,
                basis=basis,
                validity=validity,
                notes=list(p.warnings),
            ),
            k_estimate=estimate(
                "1",
                p.k,
                numerical_error=p.k_se,
                method=method,
                basis=basis,
                validity=validity,
            ),
            cd0=p.cd0,
            k=p.k,
            cl_min_drag=p.cl_min_drag,
            cl_fit_min=p.cl_range[0],
            cl_fit_max=p.cl_range[1],
            rms_residual=p.rms_residual,
            max_lift_to_drag=p.max_lift_to_drag,
            cl_max_lift_to_drag=p.cl_max_ld,
            n_points=len(pts),
            mach_range=st.mach_range,
            reynolds_range=st.reynolds_range,
            reynolds_ref_length=a["mac"],
            sweep_mach=a["mach"],
            sweep_reynolds=a["reynolds"],
        )
