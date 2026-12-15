"""Graph nodes over the 6-DOF dynamics core (:mod:`aeroforge.dynamics`): trim, linear modes
and a time simulation of a derivative-model aircraft.

Both nodes assemble the same ``aeroforge.dynamics_model/1`` from upstream outputs, with no
physics of their own:

* ``derivatives`` (an ``aero.derivatives`` node): lift, moment and side-force derivatives about
  the CG, body axes. ``CL_α̇`` and ``Cm_α̇`` are 0: a steady vortex-lattice solution has no
  α̇ term (stated as a warning).
* ``polar`` (a ``performance.drag_polar`` node): the drag polar
  ``C_D = C_D0 + K (C_L − C_L,minD)²`` expanded exactly into the core's form
  ``C_D = CD0' + CD_α' α + K C_L,s² + Σ CD_δ' δ`` with ``C_L,s = CL0 + CL_α α + Σ CL_δ δ``:
  ``CD0' = C_D0 + K C_L,minD² − 2 K C_L,minD CL0``, ``CD_α' = −2 K C_L,minD CL_α`` and
  ``CD_δ' = −2 K C_L,minD CL_δ``.
* ``propulsion`` (a ``propulsion.table`` node): its ``aeroforge.propulsion_table/1`` table,
  throttle control ``throttle``.
* ``mass``: mass, CG and inertia of one mass case (structural → body axes: ``Ixz`` is
  unchanged, ``Ixy`` and ``Iyz`` change sign and must be 0, which the core assumes).

Control limits are the model's control-surface deflection limits (``/geometry/wings``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

from aeroforge.analyses.nodes._common import KG, MPS, ONE, RAD, Frozen, M, S
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

PER_S = Annotated[float, Q("1/s")]
RAD_S = Annotated[float, Q("rad/s")]

CONTROL_ROLES = ("elevator", "aileron", "rudder")
DYNAMICS_NEEDS = ("derivatives", "polar", "propulsion", "mass")
DYNAMICS_READS = ("/geometry/wings/*/control_surfaces/*",)


class DynamicsSettings(Frozen):
    mass_case: str = "all_items"
    """Mass case of the ``mass`` input (must be the one the derivatives were trimmed for)."""
    alpha_range: tuple[float, float] = (-0.15, 0.3)
    """Validity box of the derivative model in α, rad (outside it the core clamps and flags).
    Default about −8.6° to 17°; set it from the aero data actually fitted."""
    beta_range: tuple[float, float] = (-0.2, 0.2)
    """Validity box in β, rad."""


def _control_limits(ctx: NodeContext) -> dict[str, tuple[float, float]]:
    """Deflection limits per control role: the intersection over the surfaces of that kind."""
    lim: dict[str, tuple[float, float]] = {}
    for cs in ctx.match("/geometry/wings/*/control_surfaces/*").values():
        kind = cs.get("kind")
        if kind not in CONTROL_ROLES:
            continue
        lo, hi = float(cs["deflection_min"]), float(cs["deflection_max"])
        if kind in lim:
            lo, hi = max(lo, lim[kind][0]), min(hi, lim[kind][1])
        lim[kind] = (lo, hi)
    return lim


def dynamics_model(ctx: NodeContext, st: DynamicsSettings) -> tuple[dict[str, Any], Any]:
    """``(aeroforge.dynamics_model/1 document, derivatives output)`` from the upstream
    outputs (see the module docstring)."""
    import json

    d = ctx.input("derivatives")
    pol = ctx.input("polar")
    prop = ctx.input("propulsion")
    cases = {c.name: c for c in ctx.input("mass").cases}  # type: ignore[attr-defined]
    if st.mass_case not in cases:
        raise ValueError(f"mass case {st.mass_case!r} not in the mass input ({sorted(cases)})")
    mc = cases[st.mass_case]
    cg = [float(mc.cg_x.value), float(mc.cg_y.value), float(mc.cg_z.value)]
    dg = [float(d.cg_x), float(d.cg_y), float(d.cg_z)]  # type: ignore[attr-defined]
    if any(abs(a - b) > 1e-9 for a, b in zip(cg, dg, strict=True)) or abs(
        float(mc.mass.value) - float(d.mass)  # type: ignore[attr-defined]
    ) > 1e-9 * float(d.mass):  # type: ignore[attr-defined]
        raise ValueError(
            f"mass case {st.mass_case!r} differs from the one the derivatives were computed "
            "for (mass or CG): use the same mass_case in both nodes"
        )
    ixy, iyz = float(mc.ixy.value), float(mc.iyz.value)
    ixx, iyy, izz = float(mc.ixx.value), float(mc.iyy.value), float(mc.izz.value)
    if abs(ixy) > 1e-9 * ixx or abs(iyz) > 1e-9 * izz:
        raise ValueError("Ixy or Iyz ≠ 0: the dynamics model takes only Ixz (symmetric aircraft)")

    k, clmd = float(pol.k), float(pol.cl_min_drag)  # type: ignore[attr-defined]
    der = {f: float(getattr(d, f)) for f in (
        "CL0", "CL_alpha", "CL_q", "Cm0", "Cm_alpha", "Cm_q", "CY_beta", "CY_p", "CY_r",
        "Cl_beta", "Cl_p", "Cl_r", "Cn_beta", "Cn_p", "Cn_r")}
    der.update(
        CL_alphadot=0.0,
        Cm_alphadot=0.0,
        CD0=float(pol.cd0) + k * clmd**2 - 2 * k * clmd * der["CL0"],  # type: ignore[attr-defined]
        CD_alpha=-2 * k * clmd * der["CL_alpha"],
        CD_k=k,
    )
    lim = _control_limits(ctx)
    ctrl_der: dict[str, dict[str, float]] = {}
    for role, coeffs in (("elevator", ("CL", "Cm")), ("aileron", ("CY", "Cl", "Cn")),
                         ("rudder", ("CY", "Cl", "Cn"))):
        vals = {c: getattr(d, f"{c}_delta_{role}") for c in coeffs}
        if role not in lim or any(v is None for v in vals.values()):
            continue
        entry = {c: float(v) for c, v in vals.items()}
        if "CL" in entry:
            entry["CD"] = -2 * k * clmd * entry["CL"]
        ctrl_der[role] = entry
    der["controls"] = ctrl_der  # type: ignore[assignment]
    mach = float(d.mach)  # type: ignore[attr-defined]
    der["validity"] = {  # type: ignore[assignment]
        "alpha": list(st.alpha_range),
        "beta": list(st.beta_range),
        "mach": [0.0, max(0.3, 1.5 * mach)],
    }
    controls = [
        {"name": r, "min": lim[r][0], "max": lim[r][1]} for r in CONTROL_ROLES if r in ctrl_der
    ]
    controls.append({"name": "throttle", "min": 0.0, "max": 1.0, "default": 0.5})
    model = {
        "schema": "aeroforge.dynamics_model/1",
        "name": f"{ctx.name}",
        "reference": {
            "S": float(d.reference_area),  # type: ignore[attr-defined]
            "b": float(d.reference_span),  # type: ignore[attr-defined]
            "cbar": float(d.reference_chord),  # type: ignore[attr-defined]
            "moment_ref_struct": dg,
        },
        "mass": {
            "mass": float(mc.mass.value),
            "cg_struct": cg,
            "inertia": {"ixx": ixx, "iyy": iyy, "izz": izz, "ixz": float(mc.ixz.value)},
        },
        "controls": controls,
        "elements": [
            {"type": "derivatives", "derivatives": der},
            {"type": "propulsion_table", "table": json.loads(prop.table_json)},  # type: ignore[attr-defined]
        ],
    }
    ctx.warn("dynamics model: CL_α̇ = Cm_α̇ = 0 (the steady aero solver gives no α̇ terms)")
    return model, d


# Match the dynamics core's default (trim.rs, tol_d). Keep the solver's
# stopping criterion and the comparison's residual scale tied together.
_TRIM_TOL = 1e-10


def _trim_spec(d: Any) -> dict[str, float]:
    return {"airspeed": float(d.airspeed), "altitude": float(d.altitude), "tolerance": _TRIM_TOL}


# --------------------------------------------------------------------------- stability.dynamic
class Mode(Frozen):
    label: str
    re: PER_S
    im: RAD_S
    wn: RAD_S
    zeta: ONE | None
    time_constant: S | None
    period: S | None


class DynamicStabilityOutput(Frozen):
    airspeed: MPS
    altitude: M
    mass: KG
    trim_alpha: RAD
    trim_theta: RAD
    trim_elevator: RAD | None
    trim_aileron: RAD | None
    trim_rudder: RAD | None
    trim_beta: RAD
    trim_phi: RAD
    trim_throttle: ONE
    trim_residual: ONE
    trim_saturated: list[str]
    short_period_wn: RAD_S | None
    short_period_zeta: ONE | None
    phugoid_wn: RAD_S | None
    phugoid_zeta: ONE | None
    dutch_roll_wn: RAD_S | None
    dutch_roll_zeta: ONE | None
    roll_time_constant: S | None
    spiral_eigenvalue: PER_S | None
    """Real spiral root (negative: convergent); None if not identified."""
    modes: list[Mode]
    """Every labelled mode of the coupled 12-state linearisation (neutral roots omitted)."""
    longitudinal_eigenvalues_re: list[PER_S]
    longitudinal_eigenvalues_im: list[RAD_S]
    lateral_eigenvalues_re: list[PER_S]
    lateral_eigenvalues_im: list[RAD_S]
    physics_revision: Annotated[int, Field(json_schema_extra={"unit": "1"})]


def _mode(modes: list[Mode], label: str) -> Mode | None:
    hits = [m for m in modes if m.label == label]
    if len(hits) > 1:
        raise ValueError(f"more than one {label!r} mode identified")
    return hits[0] if hits else None


class DynamicStabilityNode(AnalysisNode):
    """Trim (core Newton solver, all forces incl. drag and thrust) and linear modes."""

    type_id = "stability.dynamic"
    version = "3"  # Physics revision 4 scales body velocity steps by airspeed.
    reads = DYNAMICS_READS
    needs = DYNAMICS_NEEDS
    produces = DynamicStabilityOutput
    fidelity = "low"
    provenance = "solver_output"  # derived from aero-solver derivatives
    settings_model = DynamicsSettings

    @classmethod
    def relative_change_floors(cls, settings: Mapping[str, Any]) -> dict[str, float]:
        """The trim solver accepts any scaled residual norm up to this value."""
        return {"/trim_residual": _TRIM_TOL}

    def run(self, ctx: NodeContext) -> DynamicStabilityOutput:
        import numpy as np

        from aeroforge import dynamics as dyn

        st = DynamicsSettings.model_validate(ctx.settings)
        model, d = dynamics_model(ctx, st)
        spec = _trim_spec(d)
        lin = dyn.linearize(model, spec)
        tr = lin.trim
        for w in tr.warnings:
            ctx.warn(f"trim: {w}")
        if tr.saturated:
            ctx.flag_domain("trim_saturated", None,
                            message=f"trim saturates controls {tr.saturated}")
        modes = [
            Mode(
                label=str(m["label"]),
                re=float(m["re"]),
                im=float(m["im"]),
                wn=float(m["wn"]),
                zeta=m.get("zeta"),
                time_constant=m.get("time_constant"),
                period=m.get("period"),
            )
            for m in lin.full.modes
            if m["label"] != "neutral"
        ]
        sp, ph = _mode(modes, "short_period"), _mode(modes, "phugoid")
        dr, rl, spl = _mode(modes, "dutch_roll"), _mode(modes, "roll_subsidence"), _mode(
            modes, "spiral"
        )
        for lab, m in (("short_period", sp), ("phugoid", ph), ("dutch_roll", dr),
                       ("roll_subsidence", rl), ("spiral", spl)):
            if m is None:
                ctx.warn(f"mode {lab!r} not identified by the core's labelling")
        lon = np.linalg.eigvals(lin.longitudinal.A) if lin.longitudinal is not None else []
        lat = np.linalg.eigvals(lin.lateral.A) if lin.lateral is not None else []
        lon = sorted(lon, key=lambda z: (z.real, z.imag))
        lat = sorted(lat, key=lambda z: (z.real, z.imag))
        return DynamicStabilityOutput(
            airspeed=float(spec["airspeed"]),
            altitude=float(spec["altitude"]),
            mass=float(model["mass"]["mass"]),
            trim_alpha=tr.alpha,
            trim_theta=tr.theta,
            trim_elevator=tr.controls.get("elevator"),
            trim_aileron=tr.controls.get("aileron"),
            trim_rudder=tr.controls.get("rudder"),
            trim_beta=tr.beta,
            trim_phi=tr.phi,
            trim_throttle=tr.controls["throttle"],
            trim_residual=tr.residual_norm,
            trim_saturated=list(tr.saturated),
            short_period_wn=sp.wn if sp else None,
            short_period_zeta=sp.zeta if sp else None,
            phugoid_wn=ph.wn if ph else None,
            phugoid_zeta=ph.zeta if ph else None,
            dutch_roll_wn=dr.wn if dr else None,
            dutch_roll_zeta=dr.zeta if dr else None,
            roll_time_constant=rl.time_constant if rl else None,
            spiral_eigenvalue=spl.re if spl else None,
            modes=modes,
            longitudinal_eigenvalues_re=[float(z.real) for z in lon],
            longitudinal_eigenvalues_im=[float(z.imag) for z in lon],
            lateral_eigenvalues_re=[float(z.real) for z in lat],
            lateral_eigenvalues_im=[float(z.imag) for z in lat],
            physics_revision=dyn.PHYSICS_REVISION,
        )


# ---------------------------------------------------------------------------- simulation.six_dof
class SimulationSettings(DynamicsSettings):
    input_control: str = "elevator"
    input_type: str = Field("doublet", pattern="^(doublet|step|pulse)$")
    input_t0: float = Field(1.0, ge=0.0)
    """Start of the input, s."""
    input_width: float = Field(1.0, gt=0.0)
    """Doublet half-period / pulse width, s."""
    input_amplitude: float = 0.035
    """Control amplitude (rad for surfaces, fraction for throttle). Default 2°."""
    duration: float = Field(30.0, gt=0.0, le=600.0)
    dt: float = Field(0.01, gt=0.0, le=0.1)
    output_every: int = Field(10, ge=1)
    """Keep every n-th integration step in the stored time series."""


class SimulationOutput(Frozen):
    t: list[S]
    airspeed: list[MPS]
    altitude: list[M]
    alpha: list[RAD]
    beta: list[RAD]
    theta: list[RAD]
    phi: list[RAD]
    q: list[RAD_S]
    p: list[RAD_S]
    r: list[RAD_S]
    nz: list[Annotated[float, Q("1")]]
    """Normal load factor, g units."""
    control: list[Annotated[float, Q("1")]]
    """Position of ``input_control`` (rad for surfaces)."""
    input_control: str
    max_alpha_change: RAD
    max_nz_change: ONE
    final_airspeed_change: MPS
    final_altitude_change: M
    steps: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    flagged_samples: Annotated[int, Field(json_schema_extra={"unit": "1"})]
    flag_names: list[str]
    max_quaternion_norm_error: ONE
    physics_revision: Annotated[int, Field(json_schema_extra={"unit": "1"})]


class Simulation6DofNode(AnalysisNode):
    """Fixed-step RK4 simulation from trim with one control input (default elevator doublet)."""

    type_id = "simulation.six_dof"
    version = "2"  # Telemetry records physics revision 4.
    reads = DYNAMICS_READS
    needs = DYNAMICS_NEEDS
    produces = SimulationOutput
    fidelity = "low"
    provenance = "solver_output"
    settings_model = SimulationSettings

    @classmethod
    def relative_change_floors(cls, settings: Mapping[str, Any]) -> dict[str, float]:
        """Keep at least half the binary64 fraction bits for the norm defect."""
        # r = |norm(q) - 1| before projection. A one-ulp perturbation of
        # norm(q) near unity changes r relatively by up to eps/r. Requiring
        # eps/r < sqrt(eps) gives this denominator floor, not an error bound.
        return {"/max_quaternion_norm_error": math.sqrt(math.ulp(1.0))}

    def run(self, ctx: NodeContext) -> SimulationOutput:
        import numpy as np

        from aeroforge import dynamics as dyn

        st = SimulationSettings.model_validate(ctx.settings)
        model, d = dynamics_model(ctx, st)
        names = [c["name"] for c in model["controls"]]
        if st.input_control not in names:
            raise ValueError(f"input_control {st.input_control!r} not in the model ({names})")
        sig: dict[str, Any] = {"type": st.input_type, "t0": st.input_t0,
                               "amplitude": st.input_amplitude}
        if st.input_type in ("doublet", "pulse"):
            sig["width"] = st.input_width
        scenario: dict[str, Any] = {
            "initial": {"type": "trim", "spec": _trim_spec(d)},
            "inputs": {st.input_control: [sig]},
            "dt": st.dt,
            "duration": st.duration,
            "integrator": {"type": "rk4"},
            "output_every": st.output_every,
        }
        tel = dyn.simulate(model, scenario)
        meta = tel.meta
        if meta.get("stopped_early"):
            ctx.warn("simulation stopped early (see the core's stop reason in its log)")
        flags = np.asarray(tel.flags)
        n_flag = int(np.count_nonzero(flags))
        if n_flag:
            ctx.flag_domain(
                "simulation_flags", float(n_flag), 0.0, 0.0,
                message=f"{n_flag} samples flagged by the dynamics core: {meta.get('flag_names')}",
            )

        def ch(name: str) -> list[float]:
            return [float(x) for x in np.asarray(tel[name])]

        a, nz = np.asarray(tel["alpha"]), np.asarray(tel["nz"])
        v, h = np.asarray(tel["airspeed"]), np.asarray(tel["altitude"])
        return SimulationOutput(
            t=ch("t"),
            airspeed=ch("airspeed"),
            altitude=ch("altitude"),
            alpha=ch("alpha"),
            beta=ch("beta"),
            theta=ch("theta"),
            phi=ch("phi"),
            q=ch("q"),
            p=ch("p"),
            r=ch("r"),
            nz=ch("nz"),
            control=ch(st.input_control),
            input_control=st.input_control,
            max_alpha_change=float(np.max(np.abs(a - a[0]))),
            max_nz_change=float(np.max(np.abs(nz - nz[0]))),
            final_airspeed_change=float(v[-1] - v[0]),
            final_altitude_change=float(h[-1] - h[0]),
            steps=int(meta.get("steps", 0)),
            flagged_samples=n_flag,
            flag_names=[str(x) for x in meta.get("flag_names", [])],
            max_quaternion_norm_error=float(meta.get("max_quat_norm_error", math.nan)),
            physics_revision=dyn.PHYSICS_REVISION,
        )
