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
    AsbCase,
    ControlBinding,
    FlightCondition,
    Reference,
    _airfoil_key,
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
        tr_flags: list[ResultFlag] = []
        roles: dict[str, str] = {}
        translation_version: int | None = None
        if aircraft is not None:
            from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb

            if not isinstance(aircraft, Aircraft):
                raise SolverInputError("'aircraft' must be an aeroforge.model.Aircraft")
            tr = aircraft_to_asb(aircraft, mref)
            airplane, ref, warnings = tr.airplane, tr.reference, list(tr.warnings)
            tr_flags = list(tr.flags)
            surfaces = {**tr.control_surfaces, **dict(settings.get("control_surfaces", {}))}
            roles = dict(tr.control_roles)
            translation_version = TRANSLATION_VERSION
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
            flags=tr_flags,
            translation_version=translation_version,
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
            f = mixed_channel_flag(deflected, ref, self.manifest.id)
            if f is not None:
                case.flags.append(f)
        if any_deflected(deflected):
            case.flags.extend(self._control_flags(deflected, ref))
        case.flags.extend(self._geometry_flags(deflected))
        return case

    def run(self, case: AsbCase, ctx: ExecutionContext) -> RawOutput:
        t0 = time.perf_counter()
        ap = apply_controls(case.airplane, case.bindings, case.controls) if case.controls else (
            case.airplane
        )
        ap0 = shift_airplane(self._prepare_airplane(ap), case.reference)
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
                "translation_version": case.translation_version,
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

    def _geometry_flags(self, deflected: Any) -> list[ResultFlag]:
        """Model-form flags that depend on the (deflected) geometry only (none by default)."""
        return []

    def _prepare_airplane(self, ap: Any) -> Any:
        """Solver-specific, exact re-representation of the deflected airplane before the
        reference shift (identity by default)."""
        return ap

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
#: D4/R4. LiftingLine trailing legs run along +x from every strip edge with a 1e-8 m core; a
#: lifting line downstream close to the edge legs of a deflected surface sits in a steep
#: induced-velocity field (singular at zero distance) and the control cross-coupling depends on
#: the discretisation. Band: distance (y–z plane) < ``COPLANAR_WAKE_BAND_CHORD`` × the local
#: chord of the deflected surface at the leg's origin section. Length scale: the edge leg's
#: strength is ΔΓ = ½ V c Δc_l, so the induced angle it causes at distance d is
#: ≈ c Δc_l / (4π d): a function of d / c, independent of the declared reference chord and of the
#: strip spacing. Value from a resolution sweep (spanwise_resolution 4–128, seven geometries
#: varying wing chord 1–2 m, tail chord 0.4–1.6 m and the leg position on the tail; flap 5°,
#: α 2°; docs/modules/aero-adapters.md "Coplanar control wake"): with the error of ΔCm against
#: resolution 128, every offset ≥ 0.5 c has an error ≤ 1.71× the error at 1 c, at resolutions 8,
#: 16 and 32 alike (the verifier's pre-set criterion is ≤ 2×); the boundary is 0.01–0.50 c
#: across geometries and resolutions and does not follow the strip spacing (0.04–6.8 strip
#: widths). Reproduce with validation/scripts/aero_coplanar_wake_sweep.py.
FLAG_COPLANAR_WAKE = "asb.liftingline_coplanar_control_wake"
COPLANAR_WAKE_BAND_CHORD = 0.5

_MIXED_CHANNEL_LIMITATION = (
    "mixed-channel commands (elevon/ruddervator with both channels deflected) multiply the "
    "co-located surfaces' profile-drag factors (kulfan_airfoil.py): ΔCn 14–19 % off vs the "
    "same deflection on explicit halves (re-check R2); such runs are flagged unvalidated on CD "
    "and the moments the drag error reaches (asb.control_mixed_channel_drag)"
)

_SECTION_MOMENT_LIMITATION = (
    "control surfaces are modelled as a section effective-alpha shift (AeroSandbox "
    "kulfan_airfoil.py); the section pitching-moment increment of the deflected surface is "
    "missing, so a TE-down flap gives ΔCm about c/4 of the wrong sign (tailless wing, 5° flap: "
    "+0.00203 AeroBuildup / +0.00051 LiftingLine vs thin-airfoil section −0.0567); runs with "
    f"deflections are flagged unvalidated for the affected moments ({FLAG_SECTION_MOMENT})"
)

_AXIS_MOMENT = ("Cl", "Cm", "Cn")  # body moment about a hinge axis component x, y, z

#: R5. Smallest component of the parity-projected section-moment axis (per half, unit section
#: moment) for which a body moment counts as reached: 1 % of the missing section moment.
#: Components below it are zero by symmetry up to geometric round-off or come from sub-degree
#: misalignment (dihedral or twist under 0.6°); the re-check's analytic estimate puts the missing
#: aileron yaw at ≈ 25 % of the solver's aileron ΔCn at 10° dihedral (component 0.17), scaling
#: with sin Γ, so 1 % of the section moment is ≈ 1.5 % of that ΔCn.
SECTION_MOMENT_REACH_MIN = 0.01

#: x–z reflection of the structural frame (port half of a mirrored surface)
_R = np.diag([1.0, -1.0, 1.0])


def _deflected_surfaces(ap: Any):
    """``(wing, panel index, ControlSurface)`` for every deflected surface, defined half only."""
    for w in ap.wings:
        for i, xs in enumerate(w.xsecs[:-1]):
            for cs in xs.control_surfaces:
                if cs.deflection != 0:
                    yield w, i, cs


def section_moment_reach(wing: Any, panel: int, symmetric_parity: bool) -> np.ndarray:
    """Body-axis components ``(Cl, Cm, Cn)`` reached by a unit section moment of panel ``panel``
    and, on a mirrored wing, of its mirror image with the given parity (per half; magnitudes).

    Derivation (docs/modules/aero-adapters.md, "Missing section moment"). AeroSandbox applies a
    section pitching moment along the strip's axis ``h`` = the y–z projection of the panel's
    quarter-chord line (``Wing._compute_frame_of_section``: AeroBuildup ``M_direction_g``;
    LiftingLine ``bound_leg_YZ``), so ``h_x = 0`` by construction. The missing moment of the
    defined half is ``M_s = m h``. The port half is the reflection ``R = diag(1, −1, 1)``;
    moments are pseudovectors, so its moment is ``M_p = −s R M_s`` with ``s = +1`` for a
    symmetric (mirror-image) pair and ``s = −1`` for an antisymmetric pair. The pair sums to
    ``(I − s R) M_s``: ``diag(0, 2, 0) m h`` (symmetric → Cm only) or ``diag(2, 0, 2) m h``
    (antisymmetric → Cl, Cn; Cl is zero because ``h_x = 0``). Unmirrored: ``m h``. Structural →
    body axes is ``diag(−1, 1, −1)``, which changes signs only. Halving the pair sum gives the
    per-half reach returned here.
    """
    _, h, _ = wing._compute_frame_of_section(panel)
    h = np.asarray(h, dtype=float)
    if not wing.symmetric:
        return np.abs(h)
    s = 1.0 if symmetric_parity else -1.0
    return np.abs(0.5 * (np.eye(3) - s * _R) @ h)


def section_moment_flag(ap: Any, adapter_id: str) -> ResultFlag | None:
    """D5 flag: body moments reached by the missing section moments of deflected surfaces.

    For every deflected AeroSandbox surface, :func:`section_moment_reach` projects the strip
    axis through the surface's parity on mirrored wings; every body moment with a component
    ``≥ SECTION_MOMENT_REACH_MIN`` is flagged (re-check defect R5: an aileron on a dihedral
    wing reaches Cn, not Cm).
    """
    qs: set[str] = set()
    for w, i, cs in _deflected_surfaces(ap):
        reach = section_moment_reach(w, i, bool(cs.symmetric))
        for k in range(3):
            if reach[k] >= SECTION_MOMENT_REACH_MIN:
                qs.add(_AXIS_MOMENT[k])
    if not qs:
        return None
    return ResultFlag(
        FLAG_SECTION_MOMENT,
        f"{adapter_id}: AeroSandbox models a control deflection as a section angle-of-attack "
        "shift and omits the section pitching-moment increment of the deflected surface; for a "
        "TE-down flap this gives ΔCm about c/4 of the wrong sign (measured +0.00203 AeroBuildup, "
        "+0.00051 LiftingLine for a tailless wing vs thin-airfoil −0.0567 per section, 5° flap, "
        "25 % chord). The missing moment acts about each strip's spanwise axis; the flagged "
        "body moments are those it reaches after the mirrored half's parity (symmetric: Cm; "
        "antisymmetric: Cn on dihedral or canted surfaces).",
        tuple(sorted(qs, key=_AXIS_MOMENT.index)),
    )


#: R2. Mixed-channel command: two co-located AeroSandbox surfaces deflected on one section.
FLAG_MIXED_CHANNEL = "asb.control_mixed_channel_drag"


def mixed_channel_flag(ap: Any, ref: Reference, adapter_id: str) -> ResultFlag | None:
    """R2 flag: profile drag of sections with several deflected co-located surfaces.

    AeroSandbox 4.2.10 (kulfan_airfoil.py) adds the surfaces' effective-α shifts, which is the
    exact superposition of the deflections, but **multiplies** their drag factors
    ``2 + (δ/11.5)² − √(1 + (δ/11.5)²)`` instead of evaluating the factor once at the combined
    deflection. With different net deflections on the two halves (any elevon/ruddervator mix)
    the section profile drag error differs between the halves. Re-check measurement
    (rectangular elevon wing, δe 4°, δa 2°): ΔCn 19 % off in LiftingLine and 14 % in
    AeroBuildup against the same physical deflection on explicit halves; lift-type
    coefficients agree to < 1e-3.

    Flagged: CD, and the moments a drag error ``ΔD x̂`` at the section's quarter-chord point
    ``r`` (relative to the reference, either half) reaches: ``r × ΔD x̂ = ΔD (0, r_z, −r_y)``
    → Cm when ``|r_z| ≥ 0.01 |r_yz|``, Cn when ``|r_y| ≥ 0.01 |r_yz|`` (same 1 % reach
    criterion as :data:`SECTION_MOMENT_REACH_MIN`).
    """
    qs = {"CD"}
    ref_pt = np.asarray(ref.moment_ref_struct, dtype=float)
    hits = []
    for w in ap.wings:
        qc = None
        for i, xs in enumerate(w.xsecs[:-1]):
            if sum(1 for cs in xs.control_surfaces if cs.deflection != 0) < 2:
                continue
            if qc is None:
                qc = _quarter_chord_line(w)
            hits.append(f"{w.name}[{i}]")
            mid = 0.5 * (qc[i] + qc[i + 1])
            for p in (mid, _mirror(mid)) if w.symmetric else (mid,):
                r = p - ref_pt
                n = math.hypot(r[1], r[2])
                if n == 0.0:
                    continue
                if abs(r[2]) >= SECTION_MOMENT_REACH_MIN * n:
                    qs.add("Cm")
                if abs(r[1]) >= SECTION_MOMENT_REACH_MIN * n:
                    qs.add("Cn")
    if not hits:
        return None
    return ResultFlag(
        FLAG_MIXED_CHANNEL,
        f"{adapter_id}: sections {', '.join(hits)} carry two deflected co-located control "
        "surfaces (mixed elevon/ruddervator command); AeroSandbox multiplies their profile-drag "
        "factors instead of evaluating the combined deflection, so profile drag and the "
        "moments it causes are approximate (re-check: ΔCn 14–19 % off for δe 4°, δa 2° on a "
        "rectangular elevon wing). Command one channel per run, or enter the halves "
        "explicitly with one surface each, for validated values.",
        tuple(c for c in ("CD", "Cm", "Cn") if c in qs),
    )


def _quarter_chord_line(w: Any) -> np.ndarray:
    pts = np.array([np.asarray(p, dtype=float) for p in w.mesh_line(x_nondim=0.25,
                                                                     add_camber=False)])
    return pts


def _mirror(p: np.ndarray) -> np.ndarray:
    return p * np.array([1.0, -1.0, 1.0])


def coplanar_wake_flag(ap: Any) -> ResultFlag | None:
    """D4/R4 flag: a deflected surface's edge trailing legs pass within
    ``COPLANAR_WAKE_BAND_CHORD`` × its local chord of a lifting line downstream (LiftingLine
    only).

    Legs are taken where the deflection changes between neighbouring panels (surface edges),
    as straight lines along +x from the quarter-chord point (AeroSandbox default,
    ``align_trailing_vortices_with_wind=False``); the band is ``COPLANAR_WAKE_BAND_CHORD`` × the
    chord of the cross-section the leg leaves from. Distances are measured in the y–z plane to
    every quarter-chord segment of every other wing whose closest point lies aft of the leg's
    origin. Mirror images are included for symmetric wings. At the root (y = 0) of a mirrored
    wing the two halves' legs cancel when every surface deflected there is symmetric (equal
    circulation on both sides of the plane), so that edge is skipped. The decision depends on
    the geometry only: not on the reference chord or the spanwise resolution.
    """
    legs: list[tuple[str, np.ndarray, float]] = []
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
                band = COPLANAR_WAKE_BAND_CHORD * float(w.xsecs[j].chord)
                legs.append((w.name, qc[j], band))
                if w.symmetric:
                    legs.append((w.name, _mirror(qc[j]), band))
    if not legs:
        return None
    hits: list[str] = []
    for w in ap.wings:
        qc = _quarter_chord_line(w)
        lines = [qc] + ([np.array([_mirror(p) for p in qc])] if w.symmetric else [])
        for wn, L, band in legs:
            if wn == w.name:
                continue
            for line in lines:
                for a, b in itertools.pairwise(line):
                    d = b[1:] - a[1:]
                    t = float(np.clip(np.dot(L[1:] - a[1:], d) / float(np.dot(d, d)), 0.0, 1.0))
                    c = a + t * (b - a)
                    dist = float(np.linalg.norm(c[1:] - L[1:]))
                    if c[0] > L[0] and dist < band:
                        hits.append(f"{w.name} (leg of {wn} at y={L[1]:.3g} m, z={L[2]:.3g} m, "
                                    f"{dist:.3g} m < {band:.3g} m)")
                        break
    if not hits:
        return None
    return ResultFlag(
        FLAG_COPLANAR_WAKE,
        "asb.liftingline: trailing legs of a deflected surface's edges pass within "
        f"{COPLANAR_WAKE_BAND_CHORD} × its local chord of the lifting line of "
        f"{sorted(set(hits))[0]}"
        + (f" and {len(set(hits)) - 1} more" if len(set(hits)) > 1 else "")
        + "; the induced downwash there is steep (singular on the leg: straight +x legs, 1e-8 m "
        "core), so control cross-coupling through that surface depends on its exact position "
        "and on the spanwise resolution. Control increments are unvalidated; offset the surface "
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


#: R3. An unmirrored wing crossing y = 0 that AeroBuildup sees with the wrong wing-level
#: planform parameters (see :func:`as_mirrored_wing`).
FLAG_AB_CROSSING_WING = "asb.aerobuildup_unmirrored_wing_planform"
#: Relative tolerance (of the wing's size) for "the two halves are mirror images": far above the
#: round-off of linearly interpolated section coordinates (~1e-16), far below any real asymmetry.
MIRROR_IMAGE_TOL_REL = 1e-9


def _mirror_pairs(right: list[Any], left: list[Any]) -> list[Any] | None:
    """Mirrored-wing control surfaces for a right panel and its mirror-image left panel.

    Undeflected surfaces are dropped: AeroSandbox's section model (kulfan_airfoil.py) adds
    ``0 × effectiveness`` to α and multiplies the drag by ``2 + 0 − 1 = 1``, exactly. Deflected
    ones are paired by hinge point and |deflection|; equal deflections are a mirror-image
    (``symmetric``) pair, opposite ones an antisymmetric pair. On an unmirrored wing entered
    left tip → right tip, a left panel's local normal is the reflection of its right partner's
    (``z = x × y`` with ``y`` pointing to +y on both), so these are exactly the AeroSandbox
    ``symmetric`` semantics of a mirrored wing. Returns ``None`` if no pairing exists.
    """
    import aerosandbox as asb

    def key(c: Any) -> tuple[float, float]:
        return (float(c.hinge_point), abs(float(c.deflection)))

    r = sorted((c for c in right if c.deflection != 0), key=key)
    lft = sorted((c for c in left if c.deflection != 0), key=key)
    if len(r) != len(lft):
        return None
    out = []
    for a, b in zip(r, lft, strict=True):
        da, db = float(a.deflection), float(b.deflection)
        if abs(float(a.hinge_point) - float(b.hinge_point)) > 1e-12:
            return None
        if abs(db - da) <= 1e-12 * abs(da):
            sym = True
        elif abs(db + da) <= 1e-12 * abs(da):
            sym = False
        else:
            return None
        out.append(asb.ControlSurface(name=a.name, symmetric=sym, hinge_point=a.hinge_point,
                                      deflection=da))
    return out


def as_mirrored_wing(w: Any) -> Any | None:
    """The mirrored ``asb.Wing`` equivalent to an unmirrored, explicitly two-sided wing, or
    ``None`` when there is none (re-check defect R3).

    AeroBuildup (aero_buildup.py ``wing_aero``) computes the wing-level MAC, taper, mean sweep
    and mean dihedral from the first to the last cross-section, so a swept or tapered wing
    entered tip to tip is treated as unswept and untapered (re-check: +2.6 % CL, +3.8 % CD at
    20.6° sweep, taper 0.4). When the cross-sections, read left tip → right tip, are pairwise
    mirror images (LE reflected, chord, twist and airfoil equal, to
    :data:`MIRROR_IMAGE_TOL_REL`) and every deflected surface has a mirror partner with equal
    or opposite deflection (:func:`_mirror_pairs`), the starboard half with
    ``symmetric=True`` describes the same deflected geometry exactly; a centre panel crossing
    y = 0 is split at its midpoint (linear loft, mirror-image ends: exact) and keeps its
    deflection as a symmetric pair.
    """
    import aerosandbox as asb

    xs = list(w.xsecs)
    n = len(xs)
    if w.symmetric or n < 2:
        return None
    le = np.array([np.asarray(x.xyz_le, dtype=float) for x in xs])
    if not (le[0, 1] < 0.0 < le[-1, 1]):
        return None
    size = max(float(np.ptp(le[:, 1])), max(float(x.chord) for x in xs))
    tol = MIRROR_IMAGE_TOL_REL * size
    for k in range(n):
        a, b = xs[k], xs[n - 1 - k]
        if (np.max(np.abs(le[k] - le[n - 1 - k] * np.array([1.0, -1.0, 1.0]))) > tol
                or abs(float(a.chord) - float(b.chord)) > tol
                or abs(float(a.twist) - float(b.twist)) > 1e-9
                or _airfoil_key(a.airfoil) != _airfoil_key(b.airfoil)):
            return None

    def xsec(src: Any, xyz: Any, cs: list[Any]) -> Any:
        return asb.WingXSec(xyz_le=list(np.asarray(xyz, dtype=float)), chord=src.chord,
                            twist=src.twist, airfoil=src.airfoil, control_surfaces=cs)

    new = []
    m = n // 2
    if n % 2 == 1:  # middle cross-section on y = 0
        first = m
    else:  # middle panel m-1 → m crosses y = 0: split it
        mid_cs = _mirror_pairs(xs[m - 1].control_surfaces, xs[m - 1].control_surfaces)
        if mid_cs is None:  # pragma: no cover - a surface always pairs with itself
            return None
        root = 0.5 * (le[m - 1] + le[m])
        root[1] = 0.0
        new.append(xsec(xs[m], root, [c for c in mid_cs if c.symmetric]))
        first = m
    for i in range(first, n):
        if i == n - 1:
            cs: list[Any] = []
        else:
            pairs = _mirror_pairs(xs[i].control_surfaces, xs[n - 2 - i].control_surfaces)
            if pairs is None:
                return None
            cs = pairs
        pt = le[i].copy()
        if i == first and n % 2 == 1:
            pt[1] = 0.0
        new.append(xsec(xs[i], pt, cs))
    return asb.Wing(name=w.name, symmetric=True, xsecs=new)


def _is_straight(w: Any) -> bool:
    """Constant chord, LE x and LE z: AeroBuildup's first-to-last-section planform parameters
    (sweep 0, taper 1, dihedral 0) are then exact for either representation."""
    le = np.array([np.asarray(x.xyz_le, dtype=float) for x in w.xsecs])
    ch = np.array([float(x.chord) for x in w.xsecs])
    size = max(float(np.ptp(le[:, 1])), float(ch.max()))
    tol = MIRROR_IMAGE_TOL_REL * size
    return bool(np.ptp(ch) <= tol and np.ptp(le[:, 0]) <= tol and np.ptp(le[:, 2]) <= tol)


def _crosses_plane(w: Any) -> bool:
    y = np.array([float(np.asarray(x.xyz_le, dtype=float)[1]) for x in w.xsecs])
    return (not w.symmetric) and bool(y.min() < 0.0 < y.max())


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
            _MIXED_CHANNEL_LIMITATION,
            "elevator power unverified: 5° elevator ΔCm −0.295 vs −0.224 from a thin-airfoil "
            "flap effectiveness × lifting-line tail estimate (+32 %), verification report §1",
            "wing-level MAC, taper, mean sweep and dihedral are taken from the first to the last "
            "cross-section (aero_buildup.py wing_aero): an unmirrored wing entered tip to tip "
            "is re-represented as a mirrored wing when its halves (and deflections) are exact "
            "mirror images; otherwise, if it is swept, tapered or has dihedral, the result is "
            "flagged unvalidated (asb.aerobuildup_unmirrored_wing_planform; re-check R3: CL "
            "+2.6 %, CD +3.8 % at 20.6° sweep, taper 0.4)",
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"model_size": "large", "include_wave_drag": True}

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        f = section_moment_flag(deflected, self.manifest.id)
        return [f] if f is not None else []

    def _prepare_airplane(self, ap: Any) -> Any:
        """R3: explicitly two-sided wings that are mirror images (deflections included) are
        analysed as mirrored wings, so AeroBuildup's wing-level sweep/taper/dihedral are those
        of one half (:func:`as_mirrored_wing`)."""
        import aerosandbox as asb

        wings = []
        changed = False
        for w in ap.wings:
            mw = as_mirrored_wing(w) if _crosses_plane(w) else None
            wings.append(w if mw is None else mw)
            changed |= mw is not None
        if not changed:
            return ap
        return asb.Airplane(name=ap.name, xyz_ref=ap.xyz_ref, wings=wings,
                            fuselages=ap.fuselages, s_ref=ap.s_ref, c_ref=ap.c_ref,
                            b_ref=ap.b_ref)

    def _geometry_flags(self, deflected: Any) -> list[ResultFlag]:
        bad = [w.name for w in deflected.wings
               if _crosses_plane(w) and not _is_straight(w) and as_mirrored_wing(w) is None]
        if not bad:
            return []
        return [ResultFlag(
            FLAG_AB_CROSSING_WING,
            f"asb.aerobuildup: unmirrored wing(s) {bad} cross the plane of symmetry and are not "
            "swept-free, untapered and flat; AeroBuildup computes wing-level MAC, taper, mean "
            "sweep and dihedral from the first to the last cross-section (aero_buildup.py "
            "wing_aero), i.e. tip to tip, so the planform parameters of the halves are lost "
            "(re-check: 20.6° sweep, taper 0.4 → CL +2.6 %, CD +3.8 %). The wing could not be "
            "re-represented as mirrored because its halves, or their deflections, are not mirror "
            "images. Use asb.liftingline, or a mirrored wing.",
            ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
        )]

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
            _MIXED_CHANNEL_LIMITATION,
            "control cross-coupling is position-singular when a downstream lifting surface lies "
            "in the plane of a deflected surface's edge trailing legs (straight +x legs, 1e-8 m "
            "vortex core): flap ΔCm with a coplanar tail 0.153 vs 0.081 with the tail 0.05 c̄ "
            "higher (spanwise resolution 8); results then depend on resolution. Detected when "
            f"legs pass within {COPLANAR_WAKE_BAND_CHORD} × the deflected surface's local chord of a "
            "downstream quarter-chord line (band from a resolution sweep to 128) and "
            f"flagged unvalidated ({FLAG_COPLANAR_WAKE})",
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"model_size": "large", "spanwise_resolution": 8}

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        out = [section_moment_flag(deflected, self.manifest.id),
               coplanar_wake_flag(deflected)]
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
