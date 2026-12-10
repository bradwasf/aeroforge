"""AeroSandbox 3-D aerodynamic adapters: VortexLatticeMethod, AeroBuildup, LiftingLine.

All three share the protocol implementation in :class:`_AsbAdapterBase`; they differ only in
the solver call (:meth:`_solve`) and manifest. Methods, sources and limitations are documented
in ``docs/modules/aero-adapters.md``.
"""

from __future__ import annotations

import itertools
import math
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, ClassVar

import numpy as np

from aeroforge.solvers.aero._asb import (
    COEFF_NAMES,
    SIGN_DEFINITE_MIN,
    AsbCase,
    ControlBinding,
    FlightCondition,
    Reference,
    any_deflected,
    apply_controls,
    coefficients_from_body,
    detect_package,
    infer_binding,
    op_point,
    shift_airplane,
    superposed_sections,
)
from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    CostClass,
    DomainBound,
    Fidelity,
    Manifest,
    Quantity,
    RawOutput,
    ResultFlag,
    SolverInputError,
    ValidationStatus,
    check_domain,
)
from aeroforge.solvers.execution import ExecutionContext

DEG = math.pi / 180.0

#: Derivative variables: (key, FlightCondition field or nondimensional rate, unit).
DERIV_VARS = (("alpha", "1/rad"), ("beta", "1/rad"), ("p", "1"), ("q", "1"), ("r", "1"))

#: Default central-difference half-steps. Angles 1e-3 rad and rates 1e-3 (non-dimensional):
#: small enough that the O(h²) truncation error is negligible for the smooth (VLM: linear in the
#: freestream components) responses, large enough to stay well above double-precision
#: cancellation (coefficients O(1), round-off ~1e-16/1e-3 = 1e-13).
DEFAULT_STEPS = {"alpha": 1e-3, "beta": 1e-3, "p": 1e-3, "q": 1e-3, "r": 1e-3}

_CONVENTIONS = (
    "geometry in structural axes (= AeroSandbox geometry axes); forces/moments converted from "
    "AeroSandbox body axes (FRD) to AeroForge coefficients (stability-axis CL/CD, body-axis "
    "CY/Cl/Cm/Cn about moment_ref_struct); configuration translated so p, q, r act about the "
    "moment reference; control deflections in radians with docs/conventions.md signs, mapped to "
    "AeroSandbox degrees with a geometry-inferred sign"
)

_COMMON_INPUTS = (
    Quantity("airplane", "-", "aerosandbox.Airplane in structural axes (x aft, y right, z up)"),
    Quantity("moment_ref_struct", "m", "moment reference point, structural frame"),
    Quantity("velocity", "m/s", "true airspeed"),
    Quantity("altitude", "m", "geometric altitude (converted to geopotential for ISA)"),
    Quantity("alpha", "rad", "angle of attack"),
    Quantity("beta", "rad", "sideslip angle"),
    Quantity("p, q, r", "rad/s", "body rates about the moment reference point"),
)


def _coeff_outputs(extra: tuple[Quantity, ...] = ()) -> tuple[Quantity, ...]:
    base = (
        Quantity("CL", "1", "lift coefficient, stability axes"),
        Quantity("CD", "1", "drag coefficient, stability axes (−F_s,x/qS)"),
        Quantity("CY", "1", "side-force coefficient, body axes"),
        Quantity("Cl", "1", "rolling-moment coefficient about ref, body axes (/qSb)"),
        Quantity("Cm", "1", "pitching-moment coefficient about ref, body axes (/qSc̄)"),
        Quantity("Cn", "1", "yawing-moment coefficient about ref, body axes (/qSb)"),
        Quantity("CD_wind", "1", "drag coefficient, wind axes"),
        Quantity("CY_wind", "1", "side-force coefficient, wind axes"),
        Quantity("mach", "1", "freestream Mach number"),
        Quantity("q_dyn", "Pa", "dynamic pressure"),
        Quantity("<C>_<v>", "1/rad or 1", "central-difference derivative of coefficient C wrt "
                 "v ∈ {alpha, beta} [1/rad] or nondimensional rate v ∈ {p, q, r} [1]"),
        Quantity("CN_alpha", "1/rad", "normal-force slope ∂(CL cos α + CD sin α)/∂α"),
        Quantity("x_np_struct", "m", "longitudinal neutral point x (structural) = "
                 "x_ref − Cm_alpha·c̄/CN_alpha (only with alpha derivatives)"),
    )
    return base + extra


def _conditions(conds_in: Any, aircraft: Any) -> tuple[list[FlightCondition], dict[str, float]]:
    """Flight conditions from settings; resolves canonical ``operating_condition`` names.

    Fixed deflections of named operating conditions must be identical across the list (they are
    applied once per case) and are returned keyed by canonical surface id.
    """
    conds: list[FlightCondition] = []
    defl: dict[str, float] | None = None
    for c in conds_in:
        if isinstance(c, FlightCondition):
            conds.append(c)
            this: dict[str, float] = {}
        else:
            d = dict(c)
            name = d.pop("operating_condition", None)
            this = {}
            if name is not None:
                if aircraft is None:
                    raise SolverInputError("'operating_condition' needs a canonical model")
                oc = aircraft.operating_conditions.get(name)
                if oc is None:
                    raise SolverInputError(f"unknown operating condition {name!r}")
                d.setdefault("altitude", oc.altitude)
                d.setdefault("delta_isa", oc.delta_isa)
                if "velocity" not in d:
                    if oc.true_airspeed is not None:
                        d["velocity"] = oc.true_airspeed
                    else:
                        conds.append(FlightCondition.from_mach(oc.mach, **d))
                        d = {}
                this = {k: float(v) for k, v in oc.deflections.items()}
            if d:
                try:
                    conds.append(FlightCondition(**d))
                except TypeError as e:
                    raise SolverInputError(f"bad flight condition {c!r}: {e}") from e
        if defl is None:
            defl = this
        elif this != defl:
            raise SolverInputError("operating conditions in one run must share fixed deflections")
    return conds, defl or {}


def _scalar(x: Any) -> float:
    """AeroSandbox returns floats or size-1 arrays depending on the analysis; unwrap either."""
    a = np.asarray(x, dtype=float)
    if a.size != 1:
        raise SolverInputError(f"expected a scalar solver output, got shape {a.shape}")
    return float(a.reshape(()))


class _AsbAdapterBase:
    """Shared implementation; subclasses set ``manifest`` and implement ``_solve``."""

    manifest: ClassVar[Manifest]
    supports_controls: ClassVar[bool] = True
    #: False when the underlying solver does not let body rates change the solution correctly;
    #: then non-zero rates are rejected and rate derivatives are reported as NaN.
    supports_rates: ClassVar[bool] = True

    # ---- protocol ---------------------------------------------------------------------------
    def detect(self) -> Availability:
        return detect_package("aerosandbox", "aerosandbox")

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> AsbCase:
        """Build an :class:`AsbCase`.

        ``model_view`` is one of

        * a canonical :class:`aeroforge.model.Aircraft` (translated by
          :func:`aeroforge.solvers.aero.translate.aircraft_to_asb`), or
          ``{"aircraft": Aircraft, "moment_ref_struct": [x, y, z]}``;
        * an ``asb.Airplane`` or ``{"airplane": asb.Airplane, "moment_ref_struct": [...]}``.

        Settings keys: ``conditions`` (list of :class:`FlightCondition` or dicts of its fields;
        with a canonical model a dict may name ``"operating_condition"`` to take altitude, TAS
        or Mach, ΔISA and fixed deflections from the model), ``controls`` ({role or canonical
        surface id: δ [rad]}), ``control_surfaces`` ({role: [AeroSandbox surface names]};
        derived automatically from a canonical model), ``derivatives`` (bool),
        ``derivative_vars``, ``steps`` (dict), ``options`` (solver options).
        """
        try:
            import aerosandbox as asb
        except ImportError as e:  # pragma: no cover - detect() guards this
            raise SolverInputError(str(e)) from e
        from aeroforge.model import Aircraft

        mref = None
        aircraft = None
        if isinstance(model_view, Aircraft):
            aircraft = model_view
        elif isinstance(model_view, Mapping):
            aircraft = model_view.get("aircraft")
            mref = model_view.get("moment_ref_struct")
        warnings: list[str] = []
        roles: dict[str, str] = {}
        if aircraft is not None:
            from aeroforge.solvers.aero.translate import aircraft_to_asb

            if not isinstance(aircraft, Aircraft):
                raise SolverInputError("'aircraft' must be an aeroforge.model.Aircraft")
            tr = aircraft_to_asb(aircraft, mref)
            airplane, ref, warnings = tr.airplane, tr.reference, list(tr.warnings)
            surfaces = {**tr.control_surfaces, **dict(settings.get("control_surfaces", {}))}
            roles = dict(tr.control_roles)
        else:
            airplane = model_view.get("airplane") if isinstance(model_view, Mapping) else (
                model_view)
            if not isinstance(airplane, asb.Airplane):
                raise SolverInputError(
                    "AeroSandbox adapters need an aeroforge.model.Aircraft or an "
                    f"aerosandbox.Airplane (got {type(airplane).__name__})"
                )
            if not airplane.wings:
                raise SolverInputError("airplane has no wings")
            ref = Reference.from_airplane(airplane, mref)
            surfaces = dict(settings.get("control_surfaces", {}))
        conds_in = settings.get("conditions")
        if not conds_in:
            raise SolverInputError("settings['conditions'] must list at least one flight condition")
        conds, op_defl = _conditions(conds_in, aircraft)
        controls = {**op_defl,
                    **{k: float(v) for k, v in dict(settings.get("controls", {})).items()}}
        missing = set(controls) - set(surfaces)
        if missing:
            raise SolverInputError(f"controls {sorted(missing)} have no 'control_surfaces' entry")
        # Bind every channel. A channel derived automatically from the canonical model that
        # cannot be bound only blocks runs that command it; otherwise it is reported and its
        # surfaces stay undeflected. Explicit ``control_surfaces`` entries are always strict.
        strict = set(controls) | set(dict(settings.get("control_surfaces", {})))
        bindings: dict[str, ControlBinding] = {}
        for key, names in surfaces.items():
            try:
                bindings[key] = infer_binding(airplane, roles.get(key, key), names)
            except SolverInputError as e:
                if key in strict:
                    raise
                warnings.append(f"control {key!r} not bound (not commanded in this run): {e}")
        if not self.supports_rates and any(c.p or c.q or c.r for c in conds):
            raise SolverInputError(
                f"{self.manifest.id} does not include body rates in its circulation solution "
                "(AeroSandbox 4.2.10); use asb.vlm or asb.aerobuildup for rotating conditions"
            )
        steps = {**DEFAULT_STEPS, **dict(settings.get("steps", {}))}
        if any(not (v > 0) for v in steps.values()):
            raise SolverInputError("finite-difference steps must be > 0")
        dvars = tuple(settings.get("derivative_vars", [v for v, _ in DERIV_VARS]))
        unknown = set(dvars) - {v for v, _ in DERIV_VARS}
        if unknown:
            raise SolverInputError(f"unknown derivative variables {sorted(unknown)}")
        case = AsbCase(
            airplane=airplane,
            reference=ref,
            conditions=conds,
            controls=controls,
            bindings=bindings,
            derivatives=bool(settings.get("derivatives", False)),
            derivative_vars=dvars,
            steps=steps,
            options={**self.default_options(), **dict(settings.get("options", {}))},
            warnings=warnings,
        )
        deflected = apply_controls(airplane, bindings, controls) if controls else airplane
        if not self.supports_controls and any_deflected(deflected):
            raise SolverInputError(
                f"{self.manifest.id} does not model control-surface deflections (AeroSandbox "
                "4.2.10 VLM meshes the airfoil camber line only); use asb.aerobuildup or "
                "asb.liftingline for control derivatives"
            )
        sup = superposed_sections(deflected)
        if sup:
            case.warnings.append(
                f"{len(sup)} section(s) carry two deflected co-located surfaces (mixed "
                "elevon/ruddervator command, e.g. "
                f"{sup[0][0]}[{sup[0][1]}]): AeroSandbox adds their effective-alpha shifts "
                "but multiplies their drag factors, so section profile drag is approximate")
        if any_deflected(deflected):
            case.flags.extend(self._control_flags(deflected, ref))
        return case

    def run(self, case: AsbCase, ctx: ExecutionContext) -> RawOutput:
        t0 = time.perf_counter()
        ap = apply_controls(case.airplane, case.bindings, case.controls) if case.controls else (
            case.airplane
        )
        ap0 = shift_airplane(ap, case.reference)
        ref = case.reference
        results = []
        for fc in case.conditions:
            ctx.check_deadline()
            base = self._solve(ap0, fc, ref, case.options, want_extras=True)
            rec: dict[str, Any] = {"base": base}
            if case.derivatives:
                rec["derivs"] = self._derivatives(ap0, fc, ref, case, ctx)
            results.append(rec)
        return RawOutput(payload=results, wall_time_s=time.perf_counter() - t0)

    def normalize(self, raw: RawOutput, case: AsbCase) -> AnalysisOutput:
        recs = raw.payload
        vals: dict[str, Any] = {}
        units: dict[str, str] = {}
        for c in COEFF_NAMES:
            vals[c] = np.array([r["base"]["coeffs"][c] for r in recs])
            units[c] = "1"
        for k in ("velocity", "altitude", "alpha", "beta", "p", "q", "r"):
            vals[k] = np.array([getattr(fc, k) for fc in case.conditions])
        vals["mach"] = np.array([r["base"]["mach"] for r in recs])
        vals["q_dyn"] = np.array([r["base"]["q_dyn"] for r in recs])
        vals["reynolds_cref"] = np.array([r["base"]["re_cref"] for r in recs])
        units.update(mach="1", q_dyn="Pa", reynolds_cref="1")
        if case.derivatives:
            for c in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
                for v, u in DERIV_VARS:
                    k = f"{c}_{v}"
                    if k in recs[0]["derivs"]:
                        vals[k] = np.array([r["derivs"][k] for r in recs])
                        units[k] = u
        if case.derivatives and "CL_alpha" in vals:
            # Neutral point = reference x where ∂Cm/∂α = 0. Moving the reference by Δx (struct)
            # changes Cm by (Δx/c̄)·CN with CN = CL cos α + CD sin α (body normal force), so
            # x_np = x_ref − Cm_α c̄ / CN_α,  CN_α = CL_α cos α − CL sin α + CD_α sin α + CD cos α.
            # (Using CL_α instead, as AeroSandbox does, is only the small-angle approximation.)
            a = vals["alpha"]
            cn_a = (vals["CL_alpha"] * np.cos(a) - vals["CL"] * np.sin(a)
                    + vals["CD_alpha"] * np.sin(a) + vals["CD"] * np.cos(a))
            with np.errstate(divide="ignore", invalid="ignore"):
                x_np = case.reference.moment_ref_struct[0] - vals["Cm_alpha"] * (
                    case.reference.cbar / cn_a
                )
            vals["CN_alpha"] = cn_a
            vals["x_np_struct"] = np.where(cn_a != 0, x_np, np.nan)
            units["CN_alpha"] = "1/rad"
            units["x_np_struct"] = "m"
        extras_keys = sorted({k for r in recs for k in r["base"].get("extras", {})})
        for k in extras_keys:
            # leading axis = condition index, also for a single condition
            vals[k] = np.array([r["base"]["extras"][k] for r in recs])
            units[k] = recs[0]["base"]["extras_units"][k]
        units.update(velocity="m/s", altitude="m", alpha="rad", beta="rad",
                     p="rad/s", q="rad/s", r="rad/s")
        warnings = list(case.warnings) + self._static_warnings(case)
        dom = check_domain(
            self.manifest.valid_domain,
            {"alpha": vals["alpha"], "beta": vals["beta"], "mach": vals["mach"],
             "reynolds_cref": vals["reynolds_cref"]},
        )
        return AnalysisOutput(
            adapter_id=self.manifest.id,
            solver_version=self.detect().version,
            analysis_type="aero_coefficients",
            values=vals,
            units=units,
            wall_time_s=raw.wall_time_s,
            warnings=warnings,
            domain_warnings=dom,
            flags=list(case.flags),
            settings={
                "options": dict(case.options),
                "steps": dict(case.steps),
                "derivative_vars": list(case.derivative_vars),
                "controls_rad": dict(case.controls),
                "control_gains_deg_per_rad": {
                    k: b.gains_by_surface for k, b in case.bindings.items()
                },
                "reference": {
                    "S": case.reference.S,
                    "b": case.reference.b,
                    "cbar": case.reference.cbar,
                    "moment_ref_struct": list(case.reference.moment_ref_struct),
                },
            },
        )

    # ---- helpers ----------------------------------------------------------------------------
    def default_options(self) -> dict[str, Any]:
        return {}

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        """Model-form flags for a run with deflected control surfaces (none by default)."""
        return []

    def _static_warnings(self, case: AsbCase) -> list[str]:
        if case.derivatives and not self.supports_rates:
            return [f"{self.manifest.id}: rate derivatives (p, q, r) not available; reported NaN"]
        return []

    def _derivatives(
        self, ap0: Any, fc: FlightCondition, ref: Reference, case: AsbCase, ctx: ExecutionContext
    ) -> dict[str, float]:
        """Central differences ``(f(x+h) − f(x−h)) / 2h`` for α, β [rad] and p̂, q̂, r̂ [-]."""
        out: dict[str, float] = {}
        V = fc.velocity
        p_hat = fc.p * ref.b / (2 * V)
        q_hat = fc.q * ref.cbar / (2 * V)
        r_hat = fc.r * ref.b / (2 * V)
        for v, _ in DERIV_VARS:
            if v not in case.derivative_vars:
                continue
            if v in ("p", "q", "r") and not self.supports_rates:
                for c in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
                    out[f"{c}_{v}"] = math.nan
                continue
            h = case.steps[v]
            pair = []
            for sgn in (+1.0, -1.0):
                ctx.check_deadline()
                if v in ("alpha", "beta"):
                    fcp = replace(fc, **{v: getattr(fc, v) + sgn * h})
                else:
                    ph, qh, rh = p_hat, q_hat, r_hat
                    if v == "p":
                        ph += sgn * h
                    elif v == "q":
                        qh += sgn * h
                    else:
                        rh += sgn * h
                    fcp = fc.with_nondim_rates(ph, qh, rh, ref.b, ref.cbar)
                pair.append(self._solve(ap0, fcp, ref, case.options, want_extras=False)["coeffs"])
            for c in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
                out[f"{c}_{v}"] = (pair[0][c] - pair[1][c]) / (2 * h)
        return out

    def _finish(self, res: Mapping[str, Any], fc: FlightCondition, ref: Reference, opp: Any):
        q_dyn = float(opp.dynamic_pressure())
        coeffs = coefficients_from_body(
            [_scalar(x) for x in res["F_b"]], [_scalar(x) for x in res["M_b"]], fc, q_dyn, ref
        )
        re_cref = float(opp.reynolds(ref.cbar))
        return {"coeffs": coeffs, "q_dyn": q_dyn, "mach": float(opp.mach()), "re_cref": re_cref,
                "asb": {k: _scalar(res[k]) for k in ("CL", "CD", "CY", "Cl", "Cm", "Cn")}}

    def _solve(
        self, ap0: Any, fc: FlightCondition, ref: Reference, options: Mapping[str, Any],
        *, want_extras: bool,
    ) -> dict[str, Any]:  # pragma: no cover - abstract
        raise NotImplementedError


# --------------------------------------------------------------------------------------------
# Model-form flags for control deflections (DECISIONS D-015; verification defects D4, D5)
# --------------------------------------------------------------------------------------------

#: D5. AeroSandbox 4.2.10 models a deflected surface only as an effective-angle shift of the
#: section (kulfan_airfoil.py: ``alpha + deflection·effectiveness``; CM is NeuralFoil's CM at
#: that angle), so the section pitching-moment increment of the flap camber change is absent.
FLAG_SECTION_MOMENT = "asb.control_section_moment_missing"
#: D4. LiftingLine trailing legs run along +x from every strip edge with a 1e-8 m core; a
#: lifting line downstream within this distance [× c̄] of the edge legs of a deflected surface
#: sits in a near-singular induced-velocity field and the control cross-coupling is unreliable.
#: Measured (verification geometry: flap η 0.05–0.45, tail 4 c̄ aft, α 2°, 5° flap) ΔCm =
#: 0.153 / 0.130 / 0.105 / 0.081 / 0.072 / 0.066 at tail offsets 0 / 0.01 / 0.02 / 0.05 / 0.1 /
#: 0.2 c̄ with spanwise_resolution 8, versus 0.138 / 0.057 / 0.060 / 0.063 / 0.063 / 0.061 with
#: resolution 16: below ~0.1 c̄ the answer depends on the discretisation, above it both
#: resolutions agree to 13 %; validation/reports/aero-adapters-fixes.md.
FLAG_COPLANAR_WAKE = "asb.liftingline_coplanar_control_wake"
COPLANAR_WAKE_TOL_CBAR = 0.1

_SECTION_MOMENT_LIMITATION = (
    "control surfaces are modelled as a section effective-alpha shift (AeroSandbox "
    "kulfan_airfoil.py); the section pitching-moment increment of the deflected surface is "
    "missing, so a TE-down flap gives ΔCm about c/4 of the wrong sign (tailless wing, 5° flap: "
    "+0.00203 AeroBuildup / +0.00051 LiftingLine vs thin-airfoil section −0.0567); runs with "
    f"deflections are flagged unvalidated for the affected moments ({FLAG_SECTION_MOMENT})"
)

_AXIS_MOMENT = ("Cl", "Cm", "Cn")  # body moment about a hinge axis component x, y, z


def _deflected_panels(ap: Any):
    """``(wing, panel index)`` for every deflected surface, defined half only."""
    for w in ap.wings:
        for i, xs in enumerate(w.xsecs[:-1]):
            if any(cs.deflection != 0 for cs in xs.control_surfaces):
                yield w, i


def section_moment_flag(ap: Any, adapter_id: str) -> ResultFlag | None:
    """D5 flag: moment coefficients about the hinge axes of deflected surfaces are unvalidated.

    The missing section moment acts about each deflected panel's hinge (spanwise) axis ``h``;
    its body components are flagged where ``|h_i| ≥ sin 15°`` (x → Cl, y → Cm, z → Cn).
    """
    qs: set[str] = set()
    for w, i in _deflected_panels(ap):
        _, h, _ = w._compute_frame_of_section(i)
        for k in range(3):
            if abs(float(h[k])) >= SIGN_DEFINITE_MIN:
                qs.add(_AXIS_MOMENT[k])
    if not qs:
        return None
    return ResultFlag(
        FLAG_SECTION_MOMENT,
        f"{adapter_id}: AeroSandbox models a control deflection as a section angle-of-attack "
        "shift and omits the section pitching-moment increment of the deflected surface; for a "
        "TE-down flap this gives ΔCm about c/4 of the wrong sign (measured +0.00203 AeroBuildup, "
        "+0.00051 LiftingLine for a tailless wing vs thin-airfoil −0.0567 per section, 5° flap, "
        "25 % chord). Moment increments that are not dominated by a tail-lift arm are "
        "unvalidated.",
        tuple(sorted(qs, key=_AXIS_MOMENT.index)),
    )


def _quarter_chord_line(w: Any) -> np.ndarray:
    pts = np.array([np.asarray(p, dtype=float) for p in w.mesh_line(x_nondim=0.25,
                                                                     add_camber=False)])
    return pts


def _mirror(p: np.ndarray) -> np.ndarray:
    return p * np.array([1.0, -1.0, 1.0])


def coplanar_wake_flag(ap: Any, ref: Reference) -> ResultFlag | None:
    """D4 flag: a deflected surface's edge trailing legs pass within ``0.1 c̄`` of a lifting
    line downstream (LiftingLine only).

    Legs are taken where the deflection changes between neighbouring panels (surface edges),
    as straight lines along +x from the quarter-chord point (AeroSandbox default,
    ``align_trailing_vortices_with_wind=False``); distances are measured in the y–z plane to
    every quarter-chord segment of every other wing whose closest point lies aft of the leg's
    origin. Mirror images are included for symmetric wings. At the root (y = 0) of a mirrored
    wing the two halves' legs cancel when every surface deflected there is symmetric (equal
    circulation on both sides of the plane), so that edge is skipped.
    """
    tol = COPLANAR_WAKE_TOL_CBAR * ref.cbar
    legs: list[tuple[str, np.ndarray]] = []
    for w in ap.wings:
        qc = _quarter_chord_line(w)
        state = [tuple(sorted((cs.name, cs.deflection) for cs in xs.control_surfaces
                              if cs.deflection != 0)) for xs in w.xsecs[:-1]]
        for j in range(len(w.xsecs)):
            left = state[j - 1] if j > 0 else ()
            right = state[j] if j < len(state) else ()
            if (j == 0 and w.symmetric and abs(float(qc[0][1])) < 1e-12
                    and all(cs.symmetric for cs in w.xsecs[0].control_surfaces
                            if cs.deflection != 0)):
                continue  # root legs of a symmetric deflection cancel across the plane
            if left != right:
                legs.append((w.name, qc[j]))
                if w.symmetric:
                    legs.append((w.name, _mirror(qc[j])))
    if not legs:
        return None
    hits: list[str] = []
    for w in ap.wings:
        qc = _quarter_chord_line(w)
        lines = [qc] + ([np.array([_mirror(p) for p in qc])] if w.symmetric else [])
        for wn, L in legs:
            if wn == w.name:
                continue
            for line in lines:
                for a, b in itertools.pairwise(line):
                    d = b[1:] - a[1:]
                    t = float(np.clip(np.dot(L[1:] - a[1:], d) / float(np.dot(d, d)), 0.0, 1.0))
                    c = a + t * (b - a)
                    if c[0] > L[0] and float(np.linalg.norm(c[1:] - L[1:])) < tol:
                        hits.append(f"{w.name} (leg of {wn} at y={L[1]:.3g} m, z={L[2]:.3g} m)")
                        break
    if not hits:
        return None
    return ResultFlag(
        FLAG_COPLANAR_WAKE,
        "asb.liftingline: trailing legs of a deflected surface's edges pass within "
        f"{COPLANAR_WAKE_TOL_CBAR} c̄ of the lifting line of {sorted(set(hits))[0]}"
        + (f" and {len(set(hits)) - 1} more" if len(set(hits)) > 1 else "")
        + "; the induced downwash there is near-singular (straight +x legs, 1e-8 m core) and "
        "control cross-coupling through that surface depends on its exact position and the "
        "spanwise resolution. Control increments are unvalidated; offset the surface "
        "vertically, or compare with asb.aerobuildup.",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )


# --------------------------------------------------------------------------------------------
# Vortex-lattice method
# --------------------------------------------------------------------------------------------

_VLM_DOMAIN = (
    DomainBound("alpha", -10 * DEG, 10 * DEG, "rad",
                "AeroForge policy for a linear, inviscid method without stall modelling"),
    DomainBound("beta", -10 * DEG, 10 * DEG, "rad",
                "AeroForge policy for a linear, inviscid method"),
    DomainBound("mach", 0.0, 0.3, "1",
                "no compressibility correction in the AeroSandbox 4.2.10 VLM; at M=0.3 the "
                "isentropic stagnation density rise (1+0.2M²)^2.5−1 is 4.6 %"),
)


class AsbVlmAdapter(_AsbAdapterBase):
    """AeroSandbox ``VortexLatticeMethod`` (horseshoe vortices on the camber surface)."""

    supports_controls = False
    manifest = Manifest(
        id="asb.vlm",
        name="AeroSandbox vortex-lattice method",
        licence="MIT (aerosandbox package metadata)",
        analysis_types=("aero_coefficients", "aero_derivatives", "span_loading", "aero_database"),
        inputs=_COMMON_INPUTS,
        outputs=_coeff_outputs((
            Quantity("span_y_struct", "m", "spanwise strip centres y (structural), per condition"),
            Quantity("span_z_struct", "m", "strip centres z (structural)"),
            Quantity("lift_per_span", "N/m", "strip lift per unit yz-length"),
            Quantity("cl_c", "m", "sectional lift coefficient × chord (= lift_per_span / q)"),
            Quantity("strip_wing_index", "-", "index of the wing each strip belongs to"),
        )),
        conventions=_CONVENTIONS,
        valid_domain=_VLM_DOMAIN,
        fidelity=Fidelity.POTENTIAL_FLOW,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.IMPLEMENTED,
        known_limitations=(
            "inviscid and incompressible: CD is near-field induced drag only, no Mach effect",
            "no stall; linear in angle",
            "fuselages are ignored (only lifting surfaces are meshed)",
            "control-surface deflections are not modelled (rejected with an error)",
            "trailing legs fixed along +x (geometry) unless align_trailing_vortices_with_wind",
            "dense O(N²) influence matrix rebuilt every call",
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"spanwise_resolution": 10, "chordwise_resolution": 10,
                "align_trailing_vortices_with_wind": False}

    def _static_warnings(self, case: AsbCase) -> list[str]:
        w = []
        if case.airplane.fuselages:
            w.append("asb.vlm ignores fuselages; their lift, moment and drag are absent")
        w.append("asb.vlm CD is inviscid induced drag only")
        return w

    def _solve(self, ap0, fc, ref, options, *, want_extras):
        import aerosandbox as asb

        opp = op_point(fc)
        vlm = asb.VortexLatticeMethod(
            airplane=ap0,
            op_point=opp,
            xyz_ref=[0.0, 0.0, 0.0],
            spanwise_resolution=int(options["spanwise_resolution"]),
            chordwise_resolution=int(options["chordwise_resolution"]),
            align_trailing_vortices_with_wind=bool(options["align_trailing_vortices_with_wind"]),
        )
        res = vlm.run()
        out = self._finish(res, fc, ref, opp)
        if want_extras:
            out["extras"], out["extras_units"] = _vlm_span_loading(vlm, opp, ap0, ref, options)
        return out


def _vlm_span_loading(vlm: Any, opp: Any, ap0: Any, ref: Reference, options: Mapping[str, Any]):
    """Strip-wise lift from the VLM panel forces (strips = chordwise panel groups)."""
    nc = int(options["chordwise_resolution"])
    F = np.asarray(vlm.forces_geometry)
    centers = np.asarray(vlm.vortex_centers)
    legs = np.asarray(vlm.vortex_bound_leg)
    n = F.shape[0]
    if n % nc:
        raise SolverInputError("unexpected VLM panel count (not a multiple of chordwise panels)")
    lift_dir = np.array(opp.convert_axes(0.0, 0.0, -1.0, from_axes="wind", to_axes="geometry"),
                        dtype=float)
    Fs = F.reshape(-1, nc, 3).sum(axis=1)
    c = centers.reshape(-1, nc, 3).mean(axis=1)
    width = np.linalg.norm(legs.reshape(-1, nc, 3)[:, :, 1:], axis=2).mean(axis=1)
    lift = Fs @ lift_dir
    lps = lift / width
    q = float(opp.dynamic_pressure())
    # wing index per strip: VLM concatenates wings in order; count strips per wing from mesh size
    counts = []
    for w in ap0.wings:
        n_sec = len(w.xsecs) - 1
        per_side = n_sec * max(int(options["spanwise_resolution"]), 1)
        counts.append(per_side * (2 if w.symmetric else 1))
    if sum(counts) == len(lift):
        widx = np.repeat(np.arange(len(counts)), counts)
    else:  # mesh differs from the expected layout; report unknown rather than guess
        widx = np.full(len(lift), -1)
    mref = np.asarray(ref.moment_ref_struct)
    extras = {
        "span_y_struct": c[:, 1] + mref[1],
        "span_z_struct": c[:, 2] + mref[2],
        "lift_per_span": lps,
        "cl_c": lps / q,
        "strip_wing_index": widx,
    }
    units = {"span_y_struct": "m", "span_z_struct": "m", "lift_per_span": "N/m", "cl_c": "m",
             "strip_wing_index": "-"}
    return extras, units


# --------------------------------------------------------------------------------------------
# AeroBuildup
# --------------------------------------------------------------------------------------------

_NF_ALPHA_NOTE = ("AeroSandbox blends NeuralFoil to an empirical post-stall model beyond "
                  "|α| ≈ 20° (kulfan_airfoil.py alpha_stall_positive/negative)")
_RE_NOTE = ("±2σ of NeuralFoil's training-input distribution in ln Re (shipped "
            "scaled_input_distribution.npz); a moment interval, not a hard support bound")
#: ±2σ Reynolds interval of NeuralFoil's training inputs, computed from the shipped
#: ``scaled_input_distribution.npz`` (index 21 is (ln Re − 12.5)/3.5); re-derived in
#: tests/test_solvers_neuralfoil.py so this constant cannot drift silently.
NF_RE_RANGE = (3.1e2, 3.0e8)

_BUILDUP_DOMAIN = (
    DomainBound("alpha", -20 * DEG, 20 * DEG, "rad", _NF_ALPHA_NOTE),
    DomainBound("beta", -20 * DEG, 20 * DEG, "rad", "AeroForge policy (not yet verified beyond)"),
    DomainBound("mach", 0.0, 0.3, "1",
                "AeroForge-verified range; AeroSandbox itself models compressibility beyond this"),
    DomainBound("reynolds_cref", NF_RE_RANGE[0], NF_RE_RANGE[1], "1", _RE_NOTE),
)


class AsbAeroBuildupAdapter(_AsbAdapterBase):
    """AeroSandbox ``AeroBuildup``: workbook-style component buildup with NeuralFoil sections."""

    manifest = Manifest(
        id="asb.aerobuildup",
        name="AeroSandbox AeroBuildup",
        licence="MIT (aerosandbox package metadata)",
        analysis_types=("aero_coefficients", "aero_derivatives", "aero_database"),
        inputs=_COMMON_INPUTS,
        outputs=_coeff_outputs((
            Quantity("CD_induced", "1", "induced-drag part of CD (AeroSandbox 'D_induced'/qS)"),
            Quantity("CD_profile", "1", "profile-drag part (AeroSandbox 'D_profile'/qS)"),
        )),
        conventions=_CONVENTIONS,
        valid_domain=_BUILDUP_DOMAIN,
        fidelity=Fidelity.EMPIRICAL,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.IMPLEMENTED,
        known_limitations=(
            "each lifting surface analysed in isolation: no wing→tail downwash or interference, "
            "so tail contributions to Cm_alpha and CL_alpha are not reduced by dε/dα",
            "finite-wing effects via empirical lift-slope ratio (Raymer/DATCOM form) and Oswald "
            "efficiency fits; induced drag from a single effective span (softmax over components)",
            "fuselage per Jorgensen (NASA TR R-474) slender-body model; body of revolution along x",
            "sectional aerodynamics from NeuralFoil (XFoil surrogate) with AeroSandbox's control-"
            "surface effective-alpha and drag-multiplier fits",
            "quasi-steady: no alpha-dot derivatives",
            "induced drag is added to the total force but applied AT the moment reference point "
            "(aero_buildup.py run(): D_induced enters F_g, not M_g), so moments do not transfer "
            "rigidly between reference points: Cm2 = Cm1 + Δx/c̄(CL cos α + CD sin α − "
            "CDi sin α cos β); the neutral point therefore depends slightly on the reference",
            "sideslip: section sweep for the mirrored (left) half uses the right-half quarter-"
            "chord direction, so the normal Mach passed to NeuralFoil is wrong under β on swept "
            "or tapered surfaces; results are not exactly mirror-symmetric in β unless "
            "include_wave_drag=False (which also disables compressibility)",
            _SECTION_MOMENT_LIMITATION,
            "elevator power unverified: 5° elevator ΔCm −0.295 vs −0.224 from a thin-airfoil "
            "flap effectiveness × lifting-line tail estimate (+32 %), verification report §1",
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"model_size": "large", "include_wave_drag": True}

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        f = section_moment_flag(deflected, self.manifest.id)
        return [f] if f is not None else []

    def _solve(self, ap0, fc, ref, options, *, want_extras):
        import aerosandbox as asb

        opp = op_point(fc)
        ab = asb.AeroBuildup(
            airplane=ap0,
            op_point=opp,
            xyz_ref=[0.0, 0.0, 0.0],
            model_size=options["model_size"],
            include_wave_drag=bool(options["include_wave_drag"]),
        )
        res = ab.run()
        out = self._finish(res, fc, ref, opp)
        if want_extras:
            qS = out["q_dyn"] * ref.S
            out["extras"] = {"CD_induced": _scalar(res["D_induced"]) / qS,
                             "CD_profile": _scalar(res["D_profile"]) / qS}
            out["extras_units"] = {"CD_induced": "1", "CD_profile": "1"}
        return out


# --------------------------------------------------------------------------------------------
# LiftingLine
# --------------------------------------------------------------------------------------------


class AsbLiftingLineAdapter(_AsbAdapterBase):
    """AeroSandbox ``LiftingLine`` (horseshoe vortices at quarter chord + NeuralFoil sections)."""

    supports_rates = False

    manifest = Manifest(
        id="asb.liftingline",
        name="AeroSandbox lifting line (NeuralFoil viscous sections)",
        licence="MIT (aerosandbox package metadata)",
        analysis_types=("aero_coefficients", "aero_derivatives", "aero_database"),
        inputs=_COMMON_INPUTS,
        outputs=_coeff_outputs(),
        conventions=_CONVENTIONS,
        valid_domain=_BUILDUP_DOMAIN,
        fidelity=Fidelity.POTENTIAL_FLOW_VISCOUS,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.IMPLEMENTED,
        known_limitations=(
            "one linear solve with a fixed 2π section lift slope around NeuralFoil's cl at the "
            "geometric angle (AeroSandbox 4.2.10 source); not an iterated nonlinear solution",
            "single chordwise vortex per strip: chordwise loading, camber-line shape and "
            "low-aspect-ratio effects are not resolved",
            "fuselages added via AeroBuildup's Jorgensen model, without interference",
            "body rates p, q, r enter only the Kutta-Joukowski force evaluation, not the "
            "circulation solve (lifting_line.py: alpha_geometrics from the steady freestream), so "
            "rate derivatives are wrong; the adapter rejects non-zero rates and reports NaN rate "
            "derivatives",
            "quasi-steady: no alpha-dot derivatives",
            _SECTION_MOMENT_LIMITATION,
            "control cross-coupling is position-singular when a downstream lifting surface lies "
            "in the plane of a deflected surface's edge trailing legs (straight +x legs, 1e-8 m "
            "vortex core): flap ΔCm with a coplanar tail 0.153 vs 0.081 with the tail 0.05 c̄ "
            "higher (spanwise resolution 8); results then depend on resolution. Detected when "
            f"legs pass within {COPLANAR_WAKE_TOL_CBAR} c̄ of a downstream quarter-chord line and "
            f"flagged unvalidated ({FLAG_COPLANAR_WAKE})",
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"model_size": "large", "spanwise_resolution": 8}

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        out = [section_moment_flag(deflected, self.manifest.id), coplanar_wake_flag(deflected, ref)]
        return [f for f in out if f is not None]

    def _solve(self, ap0, fc, ref, options, *, want_extras):
        import aerosandbox as asb

        opp = op_point(fc)
        ll = asb.LiftingLine(
            airplane=ap0,
            op_point=opp,
            xyz_ref=[0.0, 0.0, 0.0],
            model_size=options["model_size"],
            spanwise_resolution=int(options["spanwise_resolution"]),
        )
        res = ll.run()
        return self._finish(res, fc, ref, opp)
