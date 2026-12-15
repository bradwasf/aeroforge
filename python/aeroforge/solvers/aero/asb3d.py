"""AeroSandbox 3-D aerodynamic adapters: VortexLatticeMethod, AeroBuildup, LiftingLine.

All three share the protocol implementation in :class:`_AsbAdapterBase`; they differ only in
the solver call (:meth:`_solve`) and manifest. Methods, sources and limitations are documented
in ``docs/modules/aero-adapters.md``.
"""

from __future__ import annotations

import copy
import dataclasses
import itertools
import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, ClassVar

import numpy as np

from aeroforge.solvers.aero._asb import (
    ADAPTER_VERSION,
    COEFF_NAMES,
    KINK_TOL,
    AsbCase,
    ControlBinding,
    FlightCondition,
    Reference,
    _airfoil_key,
    any_deflected,
    apply_controls,
    coefficients_from_body,
    dependency_versions,
    detect_package,
    implementation_fingerprint,
    infer_binding,
    kink_stretch,
    mitre_section,
    op_point,
    panel_section,
    shift_airplane,
    superposed_sections,
)
from aeroforge.solvers.aero._camber import camber_line, meshed_camber_line, smooth_camber_airfoil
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
    SolverError,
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


#: Options every AeroSandbox adapter accepts besides its ``default_options`` keys (read where
#: they apply; absent means off).
_EXTRA_OPTIONS = ("allow_uncored_overlap",)
#: AVL's lattice options (``avl.DEFAULT_OPTIONS`` less ``allow_uncored_overlap``). A graph that
#: switches its ``aero_lattice`` / ``aero_derivatives`` adapter from avl to an AeroSandbox
#: adapter still passes them; they are accepted, ignored and named in a warning instead of
#: refused like any other unknown key.
AVL_LATTICE_OPTIONS = ("nchord", "cspace", "nspan", "sspace", "nspan_by_surface", "vortex_core")
#: The top-level settings keys the AeroSandbox adapters read (``translate``); any other key is
#: refused, so a misplaced or misspelt setting no longer runs the default (#275).
#: ``convergence`` is AVL's lattice-study switch, read here only to warn when it is False.
SETTINGS_KEYS = ("conditions", "controls", "control_surfaces", "options", "steps", "derivatives",
                 "derivative_vars", "convergence")
#: AVL's other top-level settings (``avl.AvlAdapter.translate``). As for AVL_LATTICE_OPTIONS, a
#: caller that switches its adapter from avl still passes them; they are accepted, ignored and
#: named in a warning.
AVL_SETTINGS = ("mach", "strips", "hinge_moments")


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
        ``derivative_vars``, ``steps`` (dict), ``options`` (solver options). Any other key is
        refused (:data:`SETTINGS_KEYS`), except AVL's (``convergence``, :data:`AVL_SETTINGS`),
        which are ignored with a warning.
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
        unknown = sorted(str(k) for k in set(settings) - {*SETTINGS_KEYS, *AVL_SETTINGS})
        if unknown:
            opts = sorted(set(unknown) & {*self.default_options(), *_EXTRA_OPTIONS})
            raise SolverInputError(
                f"{self.manifest.id}: unknown setting(s) {unknown}; accepted: {sorted(SETTINGS_KEYS)}"
                + (f" ({opts} {'is a solver option' if len(opts) == 1 else 'are solver options'}: "
                   f"pass {'it' if len(opts) == 1 else 'them'} in settings['options'])" if opts else ""))
        avl_settings = sorted(set(settings) & set(AVL_SETTINGS))
        if avl_settings:
            warnings.append(f"{self.manifest.id}: setting(s) {avl_settings} are AVL settings and "
                            "do not apply here; ignored")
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
        user_opts = dict(settings.get("options", {}))
        allowed = {*self.default_options(), *_EXTRA_OPTIONS}
        avl_keys = sorted(set(user_opts) & (set(AVL_LATTICE_OPTIONS) - allowed))
        if avl_keys:
            for k in avl_keys:
                del user_opts[k]
            warnings.append(
                f"{self.manifest.id}: option(s) {avl_keys} are AVL lattice options and do not "
                "apply here; ignored"
                + (" (the AeroSandbox VLM lattice is set by spanwise_resolution and "
                   "chordwise_resolution)" if "spanwise_resolution" in allowed else ""))
        if settings.get("convergence", True) is False:
            warnings.append(
                f"{self.manifest.id}: settings['convergence'] = False switches off AVL's lattice "
                "study; it does not apply here and is ignored")
        bad_keys = sorted(set(user_opts) - allowed)
        if bad_keys:
            raise SolverInputError(
                f"{self.manifest.id}: unknown option(s) {bad_keys}; accepted: {sorted(allowed)}")
        if aircraft is not None and tr.folded:
            check_folded(tr.folded, user_opts, tr_flags, warnings)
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
            options={**self.default_options(), **user_opts},
            warnings=warnings,
            flags=tr_flags,
            translation_version=translation_version,
        )
        self._check_options(case.options)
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
        case.flags.extend(self._geometry_flags(deflected, case))
        self._resolve_default_options(case, user_opts, deflected)
        return case

    def _resolve_default_options(self, case: AsbCase, user_opts: Mapping[str, Any],
                                 deflected: Any) -> None:
        """Adjust option values the user left at their default for this case (no-op here)."""

    def run(self, case: AsbCase, ctx: ExecutionContext) -> RawOutput:
        t0 = time.perf_counter()
        ap = apply_controls(case.airplane, case.bindings, case.controls) if case.controls else (
            case.airplane
        )
        ap_s, opts = self._solver_input(ap, case)
        ap0 = shift_airplane(ap_s, case.reference)
        ref = case.reference
        results = []
        for fc in case.conditions:
            ctx.check_deadline()
            base = self._solve(ap0, fc, ref, opts, want_extras=True)
            rec: dict[str, Any] = {"base": base}
            if case.derivatives:
                rec["derivs"] = self._derivatives(ap0, fc, ref, case, ctx, opts)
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
            flags=list(case.flags) + self._result_flags(recs),
            settings={
                "options": dict(case.options),
                "steps": dict(case.steps),
                "derivative_vars": list(case.derivative_vars),
                "translation_version": case.translation_version,
                "adapter_version": ADAPTER_VERSION,
                "implementation": implementation_fingerprint(self),
                "dependencies": dependency_versions(),
                "controls_rad": dict(case.controls),
                "control_gains_deg_per_rad": {
                    k: b.gains_by_surface for k, b in case.bindings.items()
                },
                # cos Λ_h of each surface's hinge: δ about the hinge → streamwise section
                # deflection (_asb.streamwise_deflection, #81)
                "control_hinge_cos": {
                    k: b.hinge_cos_by_surface for k, b in case.bindings.items()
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

    def _check_options(self, options: Mapping[str, Any]) -> None:
        """Raise ``SolverInputError`` for an invalid option value (keys are checked in
        :meth:`prepare`)."""

    def _control_flags(self, deflected: Any, ref: Reference) -> list[ResultFlag]:
        """Model-form flags for a run with deflected control surfaces (none by default)."""
        return []

    def _result_flags(self, recs: list[dict[str, Any]]) -> list[ResultFlag]:
        """Flags found while solving (none by default; VLM: lattice clearance and conditioning)."""
        return []

    def _geometry_flags(self, deflected: Any, case: AsbCase) -> list[ResultFlag]:
        """Model-form flags that depend on the (deflected) geometry only (none by default)."""
        return []

    def _prepare_airplane(self, ap: Any) -> Any:
        """Solver-specific, exact re-representation of the deflected airplane before the
        reference shift (identity by default)."""
        return ap

    def _solver_input(self, ap: Any, case: AsbCase) -> tuple[Any, dict[str, Any]]:
        """The airplane and options handed to the solver for the deflected airplane ``ap``
        (default: :meth:`_prepare_airplane` and the case options)."""
        return self._prepare_airplane(ap), dict(case.options)

    def _static_warnings(self, case: AsbCase) -> list[str]:
        if case.derivatives and not self.supports_rates:
            return [f"{self.manifest.id}: rate derivatives (p, q, r) not available; reported NaN"]
        return []

    def _derivatives(
        self, ap0: Any, fc: FlightCondition, ref: Reference, case: AsbCase, ctx: ExecutionContext,
        options: Mapping[str, Any],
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
                pair.append(self._solve(ap0, fcp, ref, options, want_extras=False)["coeffs"])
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
# Model-form flags for control deflections (results outside a validated regime are flagged)
# --------------------------------------------------------------------------------------------

#: AeroSandbox 4.2.10 models a deflected surface only as an effective-angle shift of the
#: section (kulfan_airfoil.py: ``alpha + deflection·effectiveness``; CM is NeuralFoil's CM at
#: that angle), so the section pitching-moment increment of the flap camber change is absent.
FLAG_SECTION_MOMENT = "asb.control_section_moment_missing"
#: LiftingLine trailing legs run along +x from every strip edge with a 1e-8 m core; a
#: lifting line downstream close to the edge legs of a deflected surface sits in a steep
#: induced-velocity field (singular at zero distance) and the control cross-coupling depends on
#: the discretisation. Band: distance (y–z plane) < ``COPLANAR_WAKE_BAND_CHORD`` × the local
#: chord of the deflected surface at the leg's origin section. Length scale: the edge leg's
#: strength is ΔΓ = ½ V c Δc_l, so the induced angle it causes at distance d is
#: ≈ c Δc_l / (4π d): a function of d / c, independent of the declared reference chord and of the
#: strip spacing. Value from a convergence study of nine unswept geometries — the
#: seven of validation/scripts/aero_coplanar_wake_sweep.py (wing chord 1–2 m, tail chord
#: 0.4–1.6 m, leg under or inside the tail) and an independently built tapered,
#: cambered, twisted wing K and L (α 2°/6°, flap 5°/10°) — with the agreed criterion: the error
#: of flap ΔCm against resolution 128 at every unflagged offset is ≤ 2× the error at one chord,
#: at resolutions 8, 16 and 32. The seven meet it from 0.5 c; L needs 0.75 c_e and K
#: 0.80–0.85 c_e, i.e. 0.63 and 0.67–0.71 of the inboard leg's own chord (validation/scripts/
#: aero_r3_band_study.py; data in validation/reports/aero-r3-band-study.json); 0.75 leaves the
#: first unflagged offset of K at 0.89 c_e, ratio ≤ 1.48. The seven geometries alone
#: would give 0.5. The decision does not follow the strip spacing.
#: The length is ``max(c_e, c_d)`` with ``c_d`` the downstream surface's local chord
#: at the closest point (was ``c_e`` alone). A canard flap (c_e 0.4 m) ahead of a wing (c_d
#: 1.5 m): the excess ΔCL error decays over ≈ 0.8 m ≈ 0.5 c_d, not over c_e; with ``c_e`` the
#: first unflagged offset (0.3 m) had 4.0× the error at one length (27.5 % vs 6.8 % at
#: resolution 8), with ``max(c_e, c_d)`` it is 1.12 m and 1.54 / 1.50 / 1.58× at resolution
#: 8 / 16 / 32 (criterion ≤ 2×). Where c_e ≥ c_d (all nine geometries above) the band is unchanged.
FLAG_COPLANAR_WAKE = "asb.liftingline_coplanar_control_wake"
COPLANAR_WAKE_BAND_CHORD = 0.75

_MIXED_CHANNEL_LIMITATION = (
    "mixed-channel commands (elevon/ruddervator with both channels deflected) multiply the "
    "co-located surfaces' profile-drag factors (kulfan_airfoil.py): ΔCn 14–19 % off vs the "
    "same deflection on explicit halves; such runs are flagged unvalidated on CD "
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

#: Smallest component of the parity-projected section-moment axis (per half, unit section
#: moment) for which a body moment counts as reached: 1 % of the missing section moment.
#: Components below it are zero by symmetry up to geometric round-off or come from sub-degree
#: misalignment (dihedral or twist under 0.6°); an analytic estimate puts the missing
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
    """Flag for body moments reached by the missing section moments of deflected surfaces.

    For every deflected AeroSandbox surface, :func:`section_moment_reach` projects the strip
    axis through the surface's parity on mirrored wings; every body moment with a component
    ``≥ SECTION_MOMENT_REACH_MIN`` is flagged (an aileron on a dihedral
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


#: Mixed-channel command: two co-located AeroSandbox surfaces deflected on one section.
FLAG_MIXED_CHANNEL = "asb.control_mixed_channel_drag"


def mixed_channel_flag(ap: Any, ref: Reference, adapter_id: str) -> ResultFlag | None:
    """Flag for profile drag of sections with several deflected co-located surfaces.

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
        "moments it causes are approximate (ΔCn 14–19 % off for δe 4°, δa 2° on a "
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
    """Flag for a deflected surface's edge trailing legs pass within
    ``COPLANAR_WAKE_BAND_CHORD`` × max(its local chord, the downstream surface's local chord)
    of a lifting line downstream (LiftingLine only).

    Legs are taken where the deflection changes between neighbouring panels (surface edges),
    as straight lines along +x from the quarter-chord point (AeroSandbox default,
    ``align_trailing_vortices_with_wind=False``); the band is ``COPLANAR_WAKE_BAND_CHORD`` × the
    larger of the chord of the cross-section the leg leaves from and the downstream surface's
    chord interpolated at the closest point. Distances are measured in the y–z plane to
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
                c_e = float(w.xsecs[j].chord)
                legs.append((w.name, qc[j], c_e))
                if w.symmetric:
                    legs.append((w.name, _mirror(qc[j]), c_e))
    if not legs:
        return None
    hits: list[str] = []
    for w in ap.wings:
        qc = _quarter_chord_line(w)
        chords = [float(x.chord) for x in w.xsecs]
        lines = [qc] + ([np.array([_mirror(p) for p in qc])] if w.symmetric else [])
        for wn, L, c_e in legs:
            if wn == w.name:
                continue
            for line in lines:
                for k, (a, b) in enumerate(itertools.pairwise(line)):
                    d = b[1:] - a[1:]
                    t = float(np.clip(np.dot(L[1:] - a[1:], d) / float(np.dot(d, d)), 0.0, 1.0))
                    c = a + t * (b - a)
                    dist = float(np.linalg.norm(c[1:] - L[1:]))
                    c_d = chords[k] + t * (chords[k + 1] - chords[k])
                    band = COPLANAR_WAKE_BAND_CHORD * max(c_e, c_d)
                    if c[0] > L[0] and dist < band:
                        hits.append(f"{w.name} (leg of {wn} at y={L[1]:.3g} m, z={L[2]:.3g} m, "
                                    f"{dist:.3g} m < {band:.3g} m)")
                        break
    if not hits:
        return None
    return ResultFlag(
        FLAG_COPLANAR_WAKE,
        "asb.liftingline: trailing legs of a deflected surface's edges pass within "
        f"{COPLANAR_WAKE_BAND_CHORD} × max(its local chord, the downstream chord) of the "
        "lifting line of "
        f"{sorted(set(hits))[0]}"
        + (f" and {len(set(hits)) - 1} more" if len(set(hits)) > 1 else "")
        + "; the induced downwash there is steep (singular on the leg: straight +x legs, 1e-8 m "
        "core), so control cross-coupling through that surface depends on its exact position "
        "and on the spanwise resolution. Control increments are unvalidated; offset the surface "
        "vertically, or compare with asb.aerobuildup.",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )


# --------------------------------------------------------------------------------------------
# Solver input of the vortex methods for canonical models
# --------------------------------------------------------------------------------------------

#: The geometry module's tolerance for "the root LE of a symmetric surface lies on y = 0"
#: (``loft._WELD``, 1e-9 m): such a root is joined to its mirror image in the plane y = 0.
#: It is the floor of :func:`root_round_off`, not the whole criterion.
ROOT_ON_PLANE_TOL = 1e-9
#: A mirrored wing whose root lies on y = 0 with dihedral, and with camber or root twist:
#: each half's root section crosses y = 0 into the other half (VLM/LiftingLine near-singular).
#: Structured caveat (status ``unverified``): a surface lies over itself (#46, the AVL path's
#: rule) and the user accepted the result with ``options["allow_uncored_overlap"]``.
FLAG_FOLDED_UNVERIFIED = "asb.folded_surface_unverified"


def check_folded(folded: Sequence[str], options: Mapping[str, Any], flags: list[ResultFlag],
                 warnings: list[str]) -> None:
    """#46: reject a canonical model with surfaces that lie over themselves (listed by
    :func:`aeroforge.solvers.aero.translate.aircraft_to_asb`, which also flagged them), or,
    with ``options["allow_uncored_overlap"]`` (the AVL adapter's opt-in), flag the result
    ``unverified``. Native ``asb.Airplane`` input is solved as given."""
    names = ", ".join(repr(w) for w in folded)
    why = (f"surface(s) {names} lie over themselves (sections entered out of spanwise order): "
           "AeroSandbox solves both parts as given and returns non-physical results "
           "(measured, #46: CL −1.46 and CD < 0 from the VLM for a wing whose fold is 0.01 c "
           "above it)")
    if not options.get("allow_uncored_overlap", False):
        raise SolverInputError(
            f"{why}. Enter the sections in order along the span, or set "
            "options['allow_uncored_overlap'] = True to accept a result flagged 'unverified'")
    msg = f"{why}; accepted by options['allow_uncored_overlap']"
    warnings.append(msg)
    flags.append(ResultFlag(FLAG_FOLDED_UNVERIFIED, msg, (), status="unverified"))


FLAG_MIRRORED_ROOT = "asb.mirrored_root_overlap"
#: A canonical mirrored root off y = 0 by less than its root section's crossing
#: (:func:`root_crossing`) is moved onto y = 0 and unfolded (a "warning": the geometry changes
#: by at most that crossing, which is where the two halves' sections overlap anyway).
FLAG_ROOT_MOVED = "asb.mirrored_root_moved_to_plane"


def root_round_off(w: Any) -> float:
    """Round-off scale of a wing's coordinates [m]: ``max(ROOT_ON_PLANE_TOL, 64 ε L)`` with
    ``L`` the largest LE coordinate or chord magnitude (a root computed as a difference of
    such coordinates is exact to a few ulp of ``L``)."""
    size = max([float(np.max(np.abs(np.asarray(x.xyz_le, dtype=float)))) for x in w.xsecs]
               + [float(x.chord) for x in w.xsecs])
    return max(ROOT_ON_PLANE_TOL, 64.0 * float(np.finfo(float).eps) * size)


def root_crossing(w: Any) -> float:
    """How far [m] a mirrored wing's root section leaves the plane y = y_LE, as
    AeroSandbox meshes it (panel-normal root frame, twist, mean line), on either side:
    ``max_X c |X x̂_y + y_c(X) ẑ_y|``, with dihedral Γ and twist θ about
    ``c |y_c cos θ − X sin θ| sin Γ``. A root LE closer to y = 0 than this makes the two halves'
    root sections cross (or open a wedge) instead of meeting in the plane y = 0."""
    if not w.symmetric or len(w.xsecs) < 2:
        return 0.0
    y_le = float(np.asarray(w.xsecs[0].xyz_le, dtype=float)[1])
    pts = _section_points(w, 0, camber=True, x=np.linspace(0.0, 1.0, 101))
    return float(np.max(np.abs(pts[:, 1] - y_le)))


def root_on_plane(w: Any) -> bool:
    """Mirrored wing whose first panel runs toward +y and whose root LE is within
    :func:`root_crossing` + :func:`root_round_off` of y = 0 (formerly a fixed
    1e-9 m): the root is the geometry module's joint in the plane y = 0, or its two halves'
    root sections overlap there."""
    if not w.symmetric or len(w.xsecs) < 2:
        return False
    le0 = np.asarray(w.xsecs[0].xyz_le, dtype=float)
    le1 = np.asarray(w.xsecs[1].xyz_le, dtype=float)
    if float(le1[1] - le0[1]) <= 0.0:
        return False
    return abs(float(le0[1])) <= root_crossing(w) + root_round_off(w)


def root_moved_flag(ap: Any, adapter_id: str) -> ResultFlag | None:
    """A "warning" for canonical mirrored roots moved onto y = 0 by more than round-off."""
    moved = {}
    for w in ap.wings:
        y0 = float(np.asarray(w.xsecs[0].xyz_le, dtype=float)[1]) if w.xsecs else 0.0
        if (root_on_plane(w) and _root_tan_dihedral(w) > 1e-12
                and abs(y0) > root_round_off(w)):
            moved[w.name] = y0
    if not moved:
        return None
    return ResultFlag(
        FLAG_ROOT_MOVED,
        f"{adapter_id}: the root LE of mirrored wing(s) "
        + ", ".join(f"{k} (y = {v:.3g} m)" for k, v in sorted(moved.items()))
        + " lies off y = 0 by less than its root section's own crossing of the plane, so the "
        "two halves' sections overlap. The root was moved onto y = 0 and the wing re-meshed "
        "tip to tip with the geometry module's joint (as for a root on the plane); the "
        "geometry changes by that offset.",
        (), status="warning")


def _root_tan_dihedral(w: Any) -> float:
    d = np.asarray(w.xsecs[1].xyz_le, dtype=float) - np.asarray(w.xsecs[0].xyz_le, dtype=float)
    return abs(float(d[2])) / float(d[1])


def mirrored_root_overlaps(w: Any) -> bool:
    """Mirrored root with dihedral whose camber line or twisted chord crosses y = 0 into the
    mirror half (AeroSandbox keeps the root section normal to the panel; it reaches
    ``c (y_c cos θ − X sin θ) sin Γ`` past the root LE): the root LE is within
    :func:`root_crossing` (+ round-off) of y = 0 and that crossing exceeds
    round-off."""
    if not root_on_plane(w) or _root_tan_dihedral(w) <= 1e-12:
        return False
    return root_crossing(w) > root_round_off(w)


def _mirror_controls(cs_list: list[Any]) -> list[Any]:
    """The port-half deflections of a mirrored wing's surfaces, for a port half entered as part
    of an unmirrored wing (left tip → right tip). A left panel's local normal is then the x–z
    reflection of its starboard partner's (:func:`as_mirrored_wing`), so a mirror-image
    (``symmetric``) deflection keeps its value and an antisymmetric one changes sign — the
    port-half rule of AeroSandbox's mirrored wings (``lifting_line.py``
    ``mirror_control_surface``)."""
    import aerosandbox as asb

    return [asb.ControlSurface(name=c.name, symmetric=c.symmetric, hinge_point=c.hinge_point,
                               deflection=c.deflection if c.symmetric else -c.deflection,
                               trailing_edge=c.trailing_edge) for c in cs_list]


def unfold_mirrored_root(w: Any, panel_values: list[tuple[float, float]]
                         ) -> tuple[Any, list[tuple[float, float]]]:
    """The unmirrored wing (left tip → right tip) equivalent to a mirrored wing whose root
    is on y = 0, with the root as the geometry module's joint in the plane y = 0.

    AeroSandbox's mirrored wing keeps each half's root section normal to the root panel, so
    with dihedral Γ and camber or root twist the two root sections cross y = 0 into each other
    (VortexLatticeMethod collocation points then sit next to the other half's vortex legs). Entered tip to tip, the root becomes an interior xsec in the bisector frame
    ŷ with the normal stretched by ``1/cos Γ`` — the plane y = 0 of the geometry module's
    joint (``loft.py``) — and its section is set to the mitre of the root section
    (:func:`mitre_section`, κ = 2Γ), so its LE and TE are the geometry's. Port-half xsecs are
    the x–z reflections of the starboard ones with equal chord, twist and airfoil (the mirror
    image in AeroSandbox's convention), carrying the port-half control deflections
    (:func:`_mirror_controls`). ``panel_values`` are the panel-frame ``(twist [deg], chord)``
    of every xsec (equal to its own except at kinks); they are returned for the new xsec list.
    """
    import aerosandbox as asb

    xs = list(w.xsecs)
    left, lvals = [], []
    for k in range(len(xs) - 1, 0, -1):
        src = xs[k]
        left.append(asb.WingXSec(
            xyz_le=list(np.asarray(src.xyz_le, dtype=float) * np.array([1.0, -1.0, 1.0])),
            chord=src.chord, twist=src.twist, airfoil=src.airfoil,
            control_surfaces=_mirror_controls(xs[k - 1].control_surfaces)))
        lvals.append(panel_values[k])
    r = xs[0]
    root_le = np.asarray(r.xyz_le, dtype=float).copy()
    root_le[1] = 0.0
    s = kink_stretch([left[-1].xyz_le, root_le, xs[1].xyz_le])[1]
    tw, ch = panel_values[0]
    if s > 1.0 + KINK_TOL:
        tw, ch = mitre_section(tw, ch, s)
    root = asb.WingXSec(xyz_le=list(root_le), chord=ch, twist=tw, airfoil=r.airfoil,
                        control_surfaces=list(r.control_surfaces))
    new = asb.Wing(name=w.name, symmetric=False, xsecs=[*left, root, *xs[1:]])
    return new, [*lvals, panel_values[0], *panel_values[1:]]


def kink_trim_length(chord: float, twist_deg: float, s: float, airfoil: Any | None) -> float:
    """Largest spanwise distance by which the geometry module's mitre moves a point of the panel
    section ``(θ, c)`` at a kink: ``c |−X sin θ + y_c(X) cos θ| tan(κ/2)`` (``tan(κ/2) =
    √(s² − 1)``), over the chord line (``airfoil`` None) or the mean line. Panel stations closer
    to the kink than this would fold over the mitre section."""
    th = math.radians(twist_deg)
    x = np.linspace(0.0, 1.0, 101)
    yc = (np.zeros_like(x) if airfoil is None
          else np.asarray(airfoil.local_camber(x_over_c=x), dtype=float))
    return float(chord * np.max(np.abs(-x * math.sin(th) + yc * math.cos(th)))
                 * math.sqrt(max(s * s - 1.0, 0.0)))


#: AeroSandbox's horseshoes leave each bound leg
#: (¼ of the panel) straight along +x, while the panel's collocation point (¾) follows the
#: twisted, cambered surface, so it sits a distance δ off its own trailing legs. A strip much
#: narrower than δ barely sees its own horseshoe (two opposite legs at δ ≫ w act like a dipole)
#: and spanwise zig-zag modes of Γ become nearly invisible to the boundary condition: the lattice
#: turns singular. Cosine spacing makes the strips at every xsec end O(1/n²) narrow, so this
#: appears under spanwise refinement at twisted tips (V-tail −2°: CL −7 % at 128 strips × 4
#: chordwise, sign change at 160; the near-null vector of the influence matrix lies on the tip
#: strips) and cambered roots (winglet, planar mirrored root: −33 % at 128). The adapter's strip
#: floor is this multiple of δ (a soft floor: every strip is at least half of it wide; study:
#: docs/modules/aero-adapters.md).
STRIP_OFFSET_RATIO_MIN = 1.0


def leg_offset(w: Any, i: int, chordwise: int) -> float:
    """Largest distance, normal to x, between a collocation point of xsec ``i``'s section and
    the start of its own trailing legs, as VortexLatticeMethod meshes it (camber line,
    ``chordwise`` cosine-spaced panels, bound leg at ¼ and collocation at ¾ of each panel, in
    AeroSandbox's frame of the xsec)."""
    import aerosandbox.numpy as anp

    xv = np.asarray(anp.cosspace(0.0, 1.0, chordwise + 1), dtype=float)
    pts = _section_points(w, i, True, xv) - np.asarray(w.xsecs[i].xyz_le, dtype=float)
    bound = 0.75 * pts[:-1] + 0.25 * pts[1:]
    col = 0.25 * pts[:-1] + 0.75 * pts[1:]
    return float(np.max(np.hypot(col[:, 1] - bound[:, 1], col[:, 2] - bound[:, 2])))


def _section_points(w: Any, i: int, camber: bool, x: np.ndarray | None = None) -> np.ndarray:
    """Points of xsec ``i`` as AeroSandbox meshes them (its own frame: bisector and normal
    stretch at kinks, twist), at chord fractions ``x`` (default 0…1 in 41 steps; mean line if
    ``camber``, chord line otherwise)."""
    if x is None:
        x = np.linspace(0.0, 1.0, 41)
    xs = w.xsecs[i]
    yc = (np.asarray(xs.airfoil.local_camber(x_over_c=x), dtype=float) if camber
          else np.zeros_like(x))
    xg, _, zg = (np.asarray(v, dtype=float) for v in w._compute_frame_of_WingXSec(i))
    le = np.asarray(xs.xyz_le, dtype=float)
    return le[None, :] + float(xs.chord) * (x[:, None] * xg[None, :] + yc[:, None] * zg[None, :])


def _panel_fractions(n: int, length: float, a: float, b: float, need_a: float, need_b: float,
                     ) -> np.ndarray:
    """Station fractions 0 … 1 of a panel of yz-length ``length`` split into ``n`` strips:
    AeroSandbox's cosine spacing (exactly ``cosspace`` when nothing below applies), with

    * a wedge strip ``[0, a]`` / ``[1 − b, 1]`` (fractions) at a twisted kink end, only where
      AeroSandbox's first cosine strip there is narrower than the wedge (so coarse and default
      resolutions keep AeroSandbox's stations exactly);
    * a C¹ floor on the strip widths, ``f(w) = w`` for ``w ≥ 2 r`` and ``r + w²/(4 r)`` below,
      with ``r`` interpolated linearly along the panel between ``need_a`` and ``need_b`` [m]
      (the floor at each end is that end's own: an end whose sections have no collocation
      offset keeps its cosine strips), the widths then rescaled to the panel length;
    * fewer strips if the rescaling would bring a strip below half its floor (refinement then
      saturates there).
    """
    import aerosandbox.numpy as anp

    c0 = np.asarray(anp.cosspace(0.0, 1.0, n + 1), dtype=float)
    if a > 0.0 and c0[1] >= a:
        a = 0.0  # AeroSandbox's own first strip is already wider than the wedge
    if b > 0.0 and 1.0 - c0[-2] >= b:
        b = 0.0
    lo, hi = a, 1.0 - b
    m = max(n - (a > 0.0) - (b > 0.0), 1)
    span = (hi - lo) * length
    while True:
        c = np.asarray(anp.cosspace(0.0, 1.0, m + 1), dtype=float)
        if m == 1 or span <= 0.0 or max(need_a, need_b) <= 0.0:
            break
        w = np.diff(c) * span
        mid = 0.5 * (c[:-1] + c[1:])
        need = need_a * (1.0 - mid) + need_b * mid
        if np.all(w >= 2.0 * need):
            break  # the floor does not bind: AeroSandbox's cosine spacing, unchanged
        with np.errstate(divide="ignore", invalid="ignore"):
            f = np.where(w >= 2.0 * need, w, need + w * w / (4.0 * np.where(need > 0, need, 1.0)))
        scale = span / float(np.sum(f))
        if np.all(f * scale >= 0.5 * need):
            c = np.concatenate([[0.0], np.cumsum(f * scale)]) / span
            c[-1] = 1.0
            break
        m -= 1
    t = lo + (hi - lo) * c if (lo, hi) != (0.0, 1.0) else c
    head = [0.0] if a > 0.0 else []
    tail = [1.0] if b > 0.0 else []
    return np.asarray([*head, *t, *tail], dtype=float)


def _wedge_fraction(kink_wing: Any, k: int, toward: int, x_a: Any, x_b: Any, length: float,
                    need: float, camber: bool) -> float:
    """Smallest fraction ``t`` of the panel from kink xsec ``k`` toward xsec ``toward`` such that
    a panel-frame station there leaves a strip whose narrowest spanwise width (over the chord)
    is at least ``need`` against the kink's mitre section (and never folds over it)."""
    import aerosandbox as asb

    pk = _section_points(kink_wing, k, camber)
    lek = np.asarray(kink_wing.xsecs[k].xyz_le, dtype=float)
    e = np.asarray(kink_wing.xsecs[toward].xyz_le, dtype=float) - lek
    e[0] = 0.0
    e /= float(np.linalg.norm(e))

    def min_gap(t: float) -> float:
        st = asb.Wing(xsecs=[x_a, x_b]).subdivide_sections(
            ratio=2, spacing_function=lambda *_: np.array([0.0, t, 1.0])).xsecs[1]
        pw = asb.Wing(xsecs=[st, x_b])
        return float(np.min((_section_points(pw, 0, camber) - pk) @ e))

    if min_gap(1e-9) >= need:
        return 0.0  # no lean (untwisted, uncambered or the outer side): no wedge needed
    lo_t, hi_t = 0.0, 0.5
    if min_gap(hi_t) < need:
        return hi_t
    for _ in range(40):
        mid = 0.5 * (lo_t + hi_t)
        lo_t, hi_t = (mid, hi_t) if min_gap(mid) < need else (lo_t, mid)
    return hi_t


def presubdivided_wing(w: Any, ratio: int, panel_values: list[tuple[float, float]],
                       camber: bool, chordwise: int | None = None,
                       ratios: list[int] | None = None) -> Any:
    """The spanwise stations of VortexLatticeMethod and LiftingLine for a canonical wing.

    * Count and spacing are AeroSandbox's own (``ratio`` strips per panel, cosine spacing,
      ``Wing.subdivide_sections``) wherever nothing below applies.
    * Every station inside a panel is interpolated from the **panel-frame** sections, as the
      geometry module lofts each panel in its own frame, and the xsec's own (mitre) section is
      kept at every kink (AeroSandbox's own subdivision would over-twist the
      adjacent panels by up to ``θ' − θ``: winglet κ 75°, θ −2°, CL −4.5 to −5 %).
    * At a twisted or cambered kink the mitre section leans against the panel-normal stations
      (:func:`kink_trim_length`); the first strip is a wedge reaching to where a panel-frame
      station leaves a strip at least ``need`` wide at every chord point (earlier, stations in
      the lean were dropped, which left slivers of arbitrary width).
    * For the VLM (``chordwise`` given) no strip is narrower than
      :data:`STRIP_OFFSET_RATIO_MIN` times the collocation offset :func:`leg_offset` of the
      panel's sections: the cosine spacing is blended toward uniform at fine resolution, and
      the count saturates (:func:`_panel_fractions`). At default resolutions the
      spacing is AeroSandbox's cosine spacing, unchanged.

    ``ratios`` gives the strips of each panel instead of ``ratio`` for all.

    Solve the result with spanwise resolution 1.
    """
    import aerosandbox as asb

    xs = list(w.xsecs)
    ratios = list(ratios) if ratios is not None else [ratio] * (len(xs) - 1)
    base = [asb.WingXSec(xyz_le=x.xyz_le, chord=pv[1], twist=pv[0], airfoil=x.airfoil,
                         control_surfaces=x.control_surfaces)
            for x, pv in zip(xs, panel_values, strict=True)]
    s = kink_stretch([x.xyz_le for x in xs])
    is_kink = [sk > 1.0 + KINK_TOL for sk in s]
    kw = asb.Wing(name=w.name, symmetric=w.symmetric, xsecs=[
        asb.WingXSec(xyz_le=x.xyz_le, chord=float(x.chord), twist=float(x.twist),
                     airfoil=x.airfoil) for x in xs])  # kink sections as the solver frames them
    stations: list[Any] = []
    for k in range(len(xs) - 1):
        ratio = ratios[k]
        xa, xb = base[k], base[k + 1]
        d = np.asarray(xb.xyz_le, dtype=float) - np.asarray(xa.xyz_le, dtype=float)
        length = float(math.hypot(float(d[1]), float(d[2])))
        need_a = need_b = 0.0
        if chordwise is not None:
            pw = asb.Wing(xsecs=[xa, xb])
            off_a = max([leg_offset(pw, 0, chordwise)]
                        + ([leg_offset(kw, k, chordwise)] if is_kink[k] else []))
            off_b = max([leg_offset(pw, 1, chordwise)]
                        + ([leg_offset(kw, k + 1, chordwise)] if is_kink[k + 1] else []))
            need_a = STRIP_OFFSET_RATIO_MIN * off_a
            need_b = STRIP_OFFSET_RATIO_MIN * off_b
        a = (_wedge_fraction(kw, k, k + 1, xa, xb, length, need_a, camber)
             if is_kink[k] and ratio > 1 else 0.0)
        b = (_wedge_fraction(kw, k + 1, k, xb, xa, length, need_b, camber)
             if is_kink[k + 1] and ratio > 1 else 0.0)
        if ratio > 1:
            fr = _panel_fractions(ratio, length, a, b, need_a, need_b)
            sub = asb.Wing(xsecs=[xa, xb]).subdivide_sections(
                ratio=len(fr) - 1, spacing_function=lambda *_, f=fr: f)
            panel = list(sub.xsecs[:-1])
        else:
            panel = [xa]
        if is_kink[k]:
            panel[0].twist, panel[0].chord = float(xs[k].twist), float(xs[k].chord)
        stations.extend(panel)
    last = base[-1]
    if is_kink[-1]:
        last.twist, last.chord = float(xs[-1].twist), float(xs[-1].chord)
    stations.append(last)
    return asb.Wing(name=w.name, symmetric=w.symmetric, xsecs=stations)


def canonical_panel_values(w: Any) -> list[tuple[float, float]]:
    """Panel-frame ``(twist [deg], chord)`` of every xsec of a wing translated from a canonical
    model: the inverse mitre (:func:`panel_section`) at kinks, the xsec's own values elsewhere."""
    s = kink_stretch([x.xyz_le for x in w.xsecs])
    return [panel_section(float(x.twist), float(x.chord), sk) if sk > 1.0 + KINK_TOL
            else (float(x.twist), float(x.chord)) for x, sk in zip(w.xsecs, s, strict=True)]


_VORTEX_MESH_LIMITATION = (
    "canonical models are re-meshed by the adapter: a mirrored wing rooted on "
    "y = 0 with dihedral is solved tip to tip with the geometry module's joint in the plane "
    "y = 0 (AeroSandbox's own mirrored root sections cross into each other when the root is "
    "cambered or twisted: VLM CL +7.8 % at 40 strips, erratic), and the spanwise stations are "
    "AeroSandbox's own count and cosine spacing but interpolated from the panel-frame sections, "
    "with the geometry module's mitre section at kinks and no station inside its trim length. "
    "Residual: AeroSandbox stretches the whole kink section normal, the mitre only its "
    "in-panel part, so a cambered kink section's mean line is off by c·y_c·sin θ·(s² − 1) along "
    "x (s = 1/cos(κ/2)). Native AeroSandbox input is solved as given; an overlapping mirrored "
    f"root is then flagged unvalidated ({FLAG_MIRRORED_ROOT})"
)


class _VortexSolverInput:
    """Solver input of VortexLatticeMethod and LiftingLine.

    For a canonical model (``case.translation_version`` set) every wing is re-meshed by the
    adapter: a mirrored wing whose root lies on y = 0 with dihedral is unfolded tip to tip with
    the geometry module's joint at y = 0 (:func:`unfold_mirrored_root`), and the panels are
    subdivided from the panel-frame sections with mitre sections at the kinks
    (:func:`presubdivided_wing`); the solver then runs at spanwise resolution 1 on these
    stations, which are AeroSandbox's own (same count and cosine spacing). Native AeroSandbox
    input is AeroSandbox's geometry definition and is solved as given; the root-section overlap is then
    flagged (:data:`FLAG_MIRRORED_ROOT`).
    """

    #: the solver meshes the camber line (VLM) rather than the chord line (LiftingLine)
    meshes_camber: ClassVar[bool] = False

    def _solver_input(self, ap: Any, case: AsbCase) -> tuple[Any, dict[str, Any]]:
        import aerosandbox as asb

        opts = dict(case.options)
        if case.translation_version is None:
            return ap, opts
        ratio = max(int(opts["spanwise_resolution"]), 1)
        hosts = junction_points(ap)  # stations where other surfaces rest
        wings = []
        for w in ap.wings:
            vals = canonical_panel_values(w)
            w, vals, ratios = split_at_junctions(w, vals, hosts.get(id(w), []), ratio)
            if root_on_plane(w) and _root_tan_dihedral(w) > 1e-12:
                w, vals = unfold_mirrored_root(w, vals)
                ratios = [*ratios[::-1], *ratios]
            wings.append(presubdivided_wing(
                w, ratio, vals, self.meshes_camber,
                int(opts["chordwise_resolution"]) if self.meshes_camber else None, ratios))
        opts["spanwise_resolution"] = 1
        return asb.Airplane(name=ap.name, xyz_ref=ap.xyz_ref, wings=wings,
                            fuselages=ap.fuselages, s_ref=ap.s_ref, c_ref=ap.c_ref,
                            b_ref=ap.b_ref), opts


def mirrored_root_flag(ap: Any, adapter_id: str) -> ResultFlag | None:
    """Flag for native AeroSandbox input (canonical models are unfolded instead)."""
    bad = [w.name for w in ap.wings if mirrored_root_overlaps(w)]
    if not bad:
        return None
    return ResultFlag(
        FLAG_MIRRORED_ROOT,
        f"{adapter_id}: mirrored wing(s) {bad} are rooted on y = 0 with dihedral and a cambered "
        "or twisted root section; AeroSandbox keeps each half's root section normal to the "
        "panel, so the two root sections cross y = 0 into each other and the solution is "
        "near-singular there (e.g. cambered AR-10 wing, 4° dihedral, VLM CL "
        "+0.4 % / +1.1 % / +7.8 % at 10 / 20 / 40 strips; −2° V-tail +19 % VLM, +26 % "
        "LiftingLine against the regular form). Canonical AeroForge models are re-meshed tip to "
        "tip with the geometry module's joint and are not affected; for AeroSandbox input, "
        "enter the wing tip to tip (symmetric=False).",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )


# --------------------------------------------------------------------------------------------
# Vortex-lattice method
# --------------------------------------------------------------------------------------------

#: A collocation point next to another horseshoe's
#: trailing leg (1e-8 m core) makes the influence matrix near-singular: measured on a mirrored,
#: cambered wing whose root sections overlap, CL 629 / 896 / 223 / 8844 at 26 /
#: 28 / 30 / 32 panels per direction, with 1-norm condition numbers κ₁ 4.3e5 – 4.6e7. Regular
#: lattices measured κ₁ ≤ 5.65e4 (N 16 – 15 296 panels: wing + tail + fin, the example
#: aircraft, winglets, V-tails, swept and coplanar-tail wings; docs/modules/aero-adapters.md),
#: so results with κ₁ > ``LATTICE_COND_MAX`` are flagged unvalidated.
FLAG_LATTICE = "asb.vlm_lattice_ill_conditioned"
LATTICE_COND_MAX = 3.0e5
#: The onset of the near-singularity is not visible in κ₁ (CL −1.1 % against 48
#: strips at κ₁ 5.3e3 while regular lattices reach 5.65e4), so κ₁ cannot be thresholded by
#: error; it only detects
#: the gross cases. The onset is geometric: a horseshoe's bound leg narrower than its own
#: collocation point's offset from the trailing-leg plane (:data:`STRIP_OFFSET_RATIO_MIN`).
#: Measured on native AeroSandbox lattices (cosine spacing; NACA 0012 θ −2°/−4°, NACA 2412
#: θ 0°/−2°, chordwise 4 and 10, 8–256 strips; docs/modules/aero-adapters.md): CL departs
#: from the smooth refinement trend by 0.05–0.8 % once min(bound-leg width / offset) ≤ 0.14,
#: and by ≥ 0.2 % to sign changes below 0.10; no departure was measurable (< 0.01 %) at
#: ratios ≥ 0.217. The threshold lies above every ratio with a measurable departure (margin
#: 1.8 on 0.14); canonical (AeroForge) lattices keep the ratio ≥ 0.5 by construction
#: (:func:`presubdivided_wing`), so they are never flagged by it. Proximity between different
#: surfaces (a native mirrored root on y = 0) is not measured by this ratio; it is covered by
#: κ₁ and :data:`FLAG_MIRRORED_ROOT`.
LATTICE_STRIP_RATIO_MIN = 0.25
#: Force coefficients beyond this multiple of (panel area / S_ref) cannot come from a
#: potential-flow lattice (a flat plate's sectional cl is at most 2π); raise instead.
NONPHYSICAL_CF_FACTOR = 4.0 * math.pi
#: AeroSandbox takes
#: each panel's normal from its diagonals, i.e. from the mean camber slope over the panel, but
#: applies it at the ¾-chord collocation point, an O(h) error on curved camber lines (none on
#: flat ones). ``lattice_diagnostics`` estimates the resulting coefficient errors per run; above
#: these tolerances the result is flagged unvalidated. ``camber_normals = "collocation"``
#: (#118) takes the normal from the slope at the collocation point instead.
FLAG_CAMBER_BC = "asb.vlm_camber_discretisation"
CAMBER_BC_TOL_CL_REL = 0.01
CAMBER_BC_TOL_CM = 0.002
#: Under ``camber_normals = "panel_mean"`` a NACA 4-digit section is meshed on AeroSandbox's
#: mid-point camber of its ordinates, not on the NACA mean line it is defined by (the thickness
#: is applied normal to the mean line, so the two differ near the leading edge). The
#: coefficient difference between the two lines is estimated per run (``dCL_camber_def``);
#: above the same tolerances the result carries this flag. Chordwise refinement does not
#: reduce it; ``camber_normals = "collocation"`` meshes the mean line.
FLAG_CAMBER_DEF = "asb.vlm_camber_definition"


def _vlm_meshed_wings(vlm: Any) -> list[Any]:
    """The wings exactly as ``VortexLatticeMethod.run`` meshes them (its spanwise subdivision)."""
    out = []
    for w in vlm.airplane.wings:
        if vlm.spanwise_resolution > 1:
            w = w.subdivide_sections(ratio=vlm.spanwise_resolution,
                                     spacing_function=vlm.spanwise_spacing_function)
        out.append(w)
    return out


def _panel_angles(vlm: Any, wings: Sequence[Any] | None,
                  row: Callable[[Any, np.ndarray, np.ndarray, float], np.ndarray]) -> np.ndarray:
    """Per panel (AeroSandbox's face order): ``row(airfoil, x, xc, stretch)`` of each meshed
    section (x the chordwise nodes, xc the ¾ collocation stations, stretch AeroSandbox's kink
    stretch of the section normal), averaged over each strip's two end sections as the
    lattice blends them. ``wings``: the wings as meshed (default: :func:`_vlm_meshed_wings`)."""
    nc = int(vlm.chordwise_resolution)
    x = np.asarray(vlm.chordwise_spacing_function(0.0, 1.0, nc + 1), dtype=float)
    xc = x[:-1] + 0.75 * np.diff(x)
    cache: dict[int, np.ndarray] = {}
    out = []
    for w in (_vlm_meshed_wings(vlm) if wings is None else wings):
        stretch = kink_stretch([xs.xyz_le for xs in w.xsecs])
        rows = []
        for xs, sk in zip(w.xsecs, stretch, strict=True):
            key = (id(xs.airfoil), float(sk))
            if key not in cache:
                cache[key] = np.asarray(row(xs.airfoil, x, xc, float(sk)), dtype=float)
            rows.append(cache[key])
        strips = [0.5 * (rows[i] + rows[i + 1]) for i in range(len(rows) - 1)]
        half = np.concatenate(strips) if strips else np.zeros(0)
        out.append(np.concatenate([half, half]) if w.symmetric else half)
    return np.concatenate(out)


def _camber_bc_angles(vlm: Any, wings: Sequence[Any] | None = None, *,
                      meshed: bool = False) -> np.ndarray:
    """Per panel: the angle between the camber slope at the collocation point and the panel's
    mean (diagonal) slope over the meshed camber ``local_camber``, in the section plane, with
    AeroSandbox's kink stretch applied. The slope is :func:`camber_line`'s (the collocation
    normals: the NACA mean line where it applies) or, with ``meshed``, that of the camber the
    lattice meshes (:func:`meshed_camber_line`; the panel-mean rule's discretisation error,
    which vanishes under refinement). Raises ``SolverInputError`` for an airfoil whose camber
    slope is undefined."""
    def row(af: Any, x: np.ndarray, xc: np.ndarray, sk: float) -> np.ndarray:
        line = meshed_camber_line(af) if meshed else (
            getattr(af, "_aeroforge_camber_line", None) or camber_line(af))
        z = np.asarray(af.local_camber(x_over_c=x), dtype=float)
        mean = np.diff(z) / np.diff(x)
        return np.arctan(sk * np.asarray(line.slope(xc), dtype=float)) - np.arctan(sk * mean)

    return _panel_angles(vlm, wings, row)


def _camber_def_angles(vlm: Any) -> np.ndarray:
    """Per panel: the angle between the NACA mean line's slope and the meshed mid-point camber's
    slope at the collocation point, for sections whose :func:`camber_line` is the analytic NACA
    mean line (zero elsewhere): the camber-definition difference of the panel-mean rule."""
    def row(af: Any, x: np.ndarray, xc: np.ndarray, sk: float) -> np.ndarray:
        line = camber_line(af)
        if line.source != "naca4_mean_line":
            return np.zeros_like(xc)
        mesh = meshed_camber_line(af)
        return (np.arctan(sk * np.asarray(line.slope(xc), dtype=float))
                - np.arctan(sk * np.asarray(mesh.slope(xc), dtype=float)))

    return _panel_angles(vlm, None, row)


def _smooth_camber_wing(wing: Any, cache: dict[int, Any]) -> Any:
    """Shallow copy of ``wing`` whose sections mesh :func:`camber_line`'s z(x)
    (:func:`smooth_camber_airfoil`); ``cache`` maps airfoil id → its copy."""
    xsecs = []
    for xs in wing.xsecs:
        af = xs.airfoil
        if id(af) not in cache:
            cache[id(af)] = (af, smooth_camber_airfoil(af))
        x2 = copy.copy(xs)
        x2.airfoil = cache[id(af)][1]
        xsecs.append(x2)
    out = copy.copy(wing)
    out.xsecs = xsecs
    return out


def _rotated_normals(nn: np.ndarray, delta: np.ndarray, fl: np.ndarray, bl: np.ndarray,
                     br: np.ndarray, fr: np.ndarray) -> np.ndarray:
    """Panel normals ``nn`` turned by ``delta`` (rad, nose-up camber slope positive) about the
    panel's spanwise axis: n' = cos δ n − sin δ ĉ, ĉ the panel's chordwise direction made
    normal to n."""
    chat = 0.5 * ((bl - fl) + (br - fr))
    chat = chat - np.sum(chat * nn, axis=1)[:, None] * nn
    chat = chat / np.linalg.norm(chat, axis=1)[:, None]
    return np.cos(delta)[:, None] * nn - np.sin(delta)[:, None] * chat


#: ``asb.vlm`` ``camber_normals`` values. ``"panel_mean"``: AeroSandbox's normal from the
#: panel diagonals (the mean camber slope over the panel), first order in the chordwise panel
#: size on cambered surfaces. ``"collocation"`` (the default since adapter v7, #118): that
#: normal turned to the camber slope at the ¾-chord collocation point
#: (:func:`_camber_bc_angles`), on a lattice meshed on the same smooth camber line
#: (:func:`_smooth_camber_wing`; the NACA mean line for NACA 4-digit sections).
CAMBER_NORMALS = ("panel_mean", "collocation")


def undefined_camber_note(ap: Any, spanwise_resolution: int) -> str | None:
    """Why some section of ``ap``, as the VLM meshes it at ``spanwise_resolution`` with
    AeroSandbox's default spanwise spacing, has no camber slope
    (:func:`aeroforge.solvers.aero._camber.camber_line`), or None when every one has one."""
    import inspect

    import aerosandbox as asb

    spacing = inspect.signature(asb.VortexLatticeMethod.__init__).parameters[
        "spanwise_spacing_function"].default
    probe = type("_Probe", (), {"airplane": ap, "spanwise_resolution": spanwise_resolution,
                                "spanwise_spacing_function": staticmethod(spacing)})()
    seen: set[int] = set()
    for w in _vlm_meshed_wings(probe):
        for xs in w.xsecs:
            if id(xs.airfoil) in seen:
                continue
            seen.add(id(xs.airfoil))
            try:
                camber_line(xs.airfoil)
            except SolverInputError as e:
                return str(e)
    return None


#: Rows of the influence matrix built per block by :class:`LeanVortexLattice` (each block's
#: kernel temporaries are a few × rows × N floats).
_KERNEL_BLOCK_ELEMENTS = 2_000_000

#: AeroSandbox's horseshoe kernel regularises every reciprocal with
#: ``x / (x² + r_c²)`` (Kaufmann core, ``vortex_core_radius`` r_c = 1e-8 m). For the trailing
#: legs it applies this to ``|a| − a·u``, which is ≈ d² / 2L for a point a distance d beside the
#: leg and L downstream of its start, so the leg's induction is cut off within d ≈ √(2 L r_c) of
#: it (1.4e-4 m at L = 1 m), not within r_c. A strip narrower than a few times that loses its
#: own legs' induction at its downstream collocation points: an untwisted AR-0.3 fin (chord 1 m)
#: gives CL 1.119 instead of 1e-4 at 160 × 20 and raises at 144 × 10; scaled ×10 it is regular
#: to 200 strips, ×0.1 erratic from 120 (absolute-size dependence). The lean solve therefore
#: lowers r_c, per lattice, to :data:`CORE_RADIUS_FRACTION` × (w_min/2)² / (2 L), w_min the
#: narrowest bound leg and L the lattice extent, so the cut-off stays below 1 % of the
#: narrowest half-strip's d²/2L. A lattice with w_min ≥ 2.8e-3 √(L / 1 m) m keeps 1e-8 m (at the
#: default 10 cosine strips per panel: every panel longer than 0.12 √(L / 1 m) m). Where it
#: binds, the 80 × 20 references of the low-aspect-ratio study move by ≤ 0.08 % (10 rows
#: recomputed), and ``conventional()`` at 10 × 10 (w_min 6.1 mm) by 4e-9 relative. After: the AR-0.3 fin is monotone in CY to 320 strips with CL ≤ 1.4e-4, at
#: 1 × and 0.1 × scale alike (validation/reports/aero-r6-study.json "conv").
CORE_RADIUS_FRACTION = 1e-2


def core_radius_for(w_min: float, extent: float, default: float = 1e-8) -> float:
    """The Kaufmann core radius the lean VLM uses (see :data:`CORE_RADIUS_FRACTION`)."""
    if not (w_min > 0.0 and extent > 0.0):
        return default
    return min(default, CORE_RADIUS_FRACTION * (0.5 * w_min) ** 2 / (2.0 * extent))


_LEAN_VLM_CLASS: Any = None


def _blocked_kernel(vlm: Any, field: np.ndarray, gamma: Any, reduce: bool):
    """AeroSandbox's horseshoe kernel (``calculate_induced_velocity_horseshoe``, the trailing
    direction and core radius of ``vlm``) at ``field`` points, evaluated in row blocks.
    ``reduce``: return the induced velocity summed over the horseshoes, ``N_field × 3``;
    otherwise yield ``(rows, u, v, w)`` blocks. The kernel is looked up in AeroSandbox's
    ``vortex_lattice_method`` module at call time, exactly as its ``run()`` does."""
    from aerosandbox.aerodynamics.aero_3D import vortex_lattice_method as vm

    calculate_induced_velocity_horseshoe = vm.calculate_induced_velocity_horseshoe
    lv, rv = vlm.left_vortex_vertices, vlm.right_vortex_vertices
    n = len(lv)
    direction = (vlm.steady_freestream_direction if vlm.align_trailing_vortices_with_wind
                 else np.array([1, 0, 0]))
    step = max(1, _KERNEL_BLOCK_ELEMENTS // max(n, 1))
    out = np.empty((len(field), 3)) if reduce else None
    blocks = []
    for r0 in range(0, len(field), step):
        f = field[r0:r0 + step]
        u, v, w = calculate_induced_velocity_horseshoe(
            x_field=f[:, 0].reshape(-1, 1), y_field=f[:, 1].reshape(-1, 1),
            z_field=f[:, 2].reshape(-1, 1),
            x_left=lv[:, 0].reshape(1, -1), y_left=lv[:, 1].reshape(1, -1),
            z_left=lv[:, 2].reshape(1, -1),
            x_right=rv[:, 0].reshape(1, -1), y_right=rv[:, 1].reshape(1, -1),
            z_right=rv[:, 2].reshape(1, -1),
            trailing_vortex_direction=direction, gamma=gamma,
            vortex_core_radius=vlm.vortex_core_radius)
        if reduce:
            assert out is not None
            out[r0:r0 + step] = np.stack(
                [np.sum(u, axis=1), np.sum(v, axis=1), np.sum(w, axis=1)], axis=1)
        else:
            blocks.append((slice(r0, r0 + step), u, v, w))
    return out if reduce else blocks


def lean_vortex_lattice_class() -> Any:
    """:class:`aerosandbox.VortexLatticeMethod` with ``run()`` re-implemented to hold one dense
    matrix.

    AeroSandbox's ``run()`` (4.2.10) builds the influence matrix and the induced velocities at
    the vortex centres as full ``N × N`` kernels (about 30 ``N²`` float64 temporaries: 16.7 GiB
    at N 8192) and discards the LU factors of ``np.linalg.solve``. This subclass performs the
    same steps with the same AeroSandbox functions and expressions — meshing
    (``Wing.mesh_thin_surface``), normals, vortex and collocation points, freestream,
    ``calculate_induced_velocity_horseshoe`` with the same trailing direction and core, the
    Kutta–Joukowski panel forces, axis conversions and coefficients — but evaluates the kernels
    in row blocks (elementwise, so every matrix element is the same expression) and solves with
    one LU factorisation (LAPACK ``getrf``/``getrs``, as ``np.linalg.solve``), kept as ``_lu``
    with the matrix 1-norm ``_aic_norm1`` for :func:`lattice_diagnostics`. Equivalence with
    AeroSandbox's own ``run()``: ``tests/test_solvers_r5_fixes.py`` (Γ and all six coefficients
    to 1e-10 relative on the test aircraft).
    """
    global _LEAN_VLM_CLASS
    if _LEAN_VLM_CLASS is not None:
        return _LEAN_VLM_CLASS
    import aerosandbox as asb
    import scipy.linalg as sla

    class LeanVortexLattice(asb.VortexLatticeMethod):
        def run(self) -> dict[str, Any]:
            flv, blv, brv, frv, ite = [], [], [], [], []
            colloc_normals = getattr(self, "camber_normals", "panel_mean") == "collocation"
            meshed: list[Any] = []
            smooth: dict[int, Any] = {}
            for wing in self.airplane.wings:
                if self.spanwise_resolution > 1:
                    wing = wing.subdivide_sections(
                        ratio=self.spanwise_resolution,
                        spacing_function=self.spanwise_spacing_function)
                if colloc_normals:
                    wing = _smooth_camber_wing(wing, smooth)
                meshed.append(wing)
                points, faces = wing.mesh_thin_surface(
                    method="quad", chordwise_resolution=self.chordwise_resolution,
                    chordwise_spacing_function=self.chordwise_spacing_function,
                    add_camber=True)
                flv.append(points[faces[:, 0], :])
                blv.append(points[faces[:, 1], :])
                brv.append(points[faces[:, 2], :])
                frv.append(points[faces[:, 3], :])
                ite.append((np.arange(len(faces)) + 1) % self.chordwise_resolution == 0)
            fl, bl = np.concatenate(flv), np.concatenate(blv)
            br, fr = np.concatenate(brv), np.concatenate(frv)
            cross = np.cross(fr - bl, fl - br)
            cross_norm = np.linalg.norm(cross, axis=1)
            normals = cross / cross_norm.reshape(-1, 1)
            if colloc_normals:
                normals = _rotated_normals(normals, _camber_bc_angles(self, meshed),
                                           fl, bl, br, fr)
            lv = 0.75 * fl + 0.25 * bl
            rv = 0.75 * fr + 0.25 * br
            centers = (lv + rv) / 2
            legs = rv - lv
            colloc = 0.5 * (0.25 * fl + 0.75 * bl) + 0.5 * (0.25 * fr + 0.75 * br)
            self.front_left_vertices, self.back_left_vertices = fl, bl
            self.back_right_vertices, self.front_right_vertices = br, fr
            self.is_trailing_edge = np.concatenate(ite)
            self.normal_directions, self.areas = normals, cross_norm / 2
            self.left_vortex_vertices, self.right_vortex_vertices = lv, rv
            self.vortex_centers, self.vortex_bound_leg = centers, legs
            self.collocation_points = colloc
            allv = np.concatenate([fl, bl, br, fr])
            self.vortex_core_radius = core_radius_for(
                float(np.min(np.linalg.norm(legs, axis=1))),
                float(np.linalg.norm(np.ptp(allv, axis=0))), float(self.vortex_core_radius))

            vfs = self.op_point.compute_freestream_velocity_geometry_axes()
            self.steady_freestream_velocity = vfs
            self.steady_freestream_direction = vfs / np.linalg.norm(vfs)
            fsv = np.add(vfs.reshape(1, -1),
                         self.op_point.compute_rotation_velocity_geometry_axes(colloc))
            self.freestream_velocities = fsv
            rhs = -np.sum(fsv * normals, axis=1)

            n = len(colloc)
            aic = np.empty((n, n))
            for rows, u, v, w in _blocked_kernel(self, colloc, 1.0, reduce=False):
                aic[rows] = (u * normals[rows, 0].reshape(-1, 1)
                             + v * normals[rows, 1].reshape(-1, 1)
                             + w * normals[rows, 2].reshape(-1, 1))
            self._aic_norm1 = float(np.abs(aic).sum(axis=0).max())
            self._lu = sla.lu_factor(aic, overwrite_a=True, check_finite=False)
            del aic
            self.vortex_strengths = sla.lu_solve(self._lu, rhs, check_finite=False)

            v_ind = _blocked_kernel(self, centers, self.vortex_strengths.reshape(1, -1),
                                    reduce=True)
            v_centers = v_ind + np.add(
                vfs.reshape(1, -1),
                self.op_point.compute_rotation_velocity_geometry_axes(centers))
            forces = (self.op_point.atmosphere.density() * np.cross(v_centers, legs, axis=1)
                      * self.vortex_strengths.reshape(-1, 1))
            moments = np.cross(np.add(centers, -np.array(self.xyz_ref).reshape(1, -1)),
                               forces)
            fg, mg = np.sum(forces, axis=0), np.sum(moments, axis=0)
            opp = self.op_point
            fb = opp.convert_axes(fg[0], fg[1], fg[2], from_axes="geometry", to_axes="body")
            fw = opp.convert_axes(fb[0], fb[1], fb[2], from_axes="body", to_axes="wind")
            mb = opp.convert_axes(mg[0], mg[1], mg[2], from_axes="geometry", to_axes="body")
            mw = opp.convert_axes(mb[0], mb[1], mb[2], from_axes="body", to_axes="wind")
            self.forces_geometry, self.moments_geometry = forces, moments
            self.force_geometry, self.force_body, self.force_wind = fg, fb, fw
            self.moment_geometry, self.moment_body, self.moment_wind = mg, mb, mw
            q = opp.dynamic_pressure()
            s_ref, b_ref, c_ref = self.airplane.s_ref, self.airplane.b_ref, self.airplane.c_ref
            lift, drag, side = -fw[2], -fw[0], fw[1]
            return {"F_g": fg, "F_b": fb, "F_w": fw, "M_g": mg, "M_b": mb, "M_w": mw,
                    "L": lift, "D": drag, "Y": side,
                    "l_b": mb[0], "m_b": mb[1], "n_b": mb[2],
                    "CL": lift / q / s_ref, "CD": drag / q / s_ref, "CY": side / q / s_ref,
                    "Cl": mb[0] / q / s_ref / b_ref, "Cm": mb[1] / q / s_ref / c_ref,
                    "Cn": mb[2] / q / s_ref / b_ref}

    _LEAN_VLM_CLASS = LeanVortexLattice
    return LeanVortexLattice


def strip_offset_ratio(vlm: Any) -> float:
    """Onset metric of a solved lattice: the smallest ratio, over panels, of the bound-leg
    length to the distance of the panel's own collocation point from the bound leg's centre
    measured normal to the trailing legs (``inf`` when every offset is zero)."""
    lv = np.asarray(vlm.left_vortex_vertices, dtype=float)
    rv = np.asarray(vlm.right_vortex_vertices, dtype=float)
    c = np.asarray(vlm.collocation_points, dtype=float)
    t = (np.asarray(vlm.steady_freestream_direction, dtype=float)
         if vlm.align_trailing_vortices_with_wind else np.array([1.0, 0.0, 0.0]))
    d = c - 0.5 * (lv + rv)
    d = d - (d @ t)[:, None] * t[None, :]
    off = np.linalg.norm(d, axis=1)
    width = np.linalg.norm(rv - lv, axis=1)
    pos = off > 0.0
    return float(np.min(width[pos] / off[pos])) if np.any(pos) else math.inf


def lattice_diagnostics(vlm: Any, s_ref: float, c_ref: float) -> dict[str, Any]:
    """Lattice diagnostics of a solved ``VortexLatticeMethod`` (no change to its result).

    * ``cond``: 1-norm condition number estimate (LAPACK ``dgecon`` on the LU factors) of the
      influence matrix, rebuilt with AeroSandbox's own horseshoe kernel, trailing direction and
      core radius (vortex_lattice_method.py ``run``);
    * ``strip_ratio``: :func:`strip_offset_ratio`;
    * ``dCL``, ``dCm``: first-order estimate of the panel-mean rule's discretisation error,
      the change if every panel normal were taken from the slope, at its collocation point,
      of the camber the lattice meshes (:func:`meshed_camber_line`) instead of the panel
      mean: δΓ = A⁻¹(−V·δn − (A_δn) Γ) with the same LU factors, forces by Kutta–Joukowski
      with the freestream (δF = ρ Σ δΓ V × l), axes and moment reference as AeroSandbox's,
      coefficients on ``s_ref`` / ``c_ref`` as the adapter's (``coefficients_from_body``).
      First order in the chordwise panel size; it tends to zero under refinement.
    * ``dCL_camber_def``, ``dCm_camber_def``: the same first-order estimate for turning the
      normals from the meshed mid-point camber's slope to the NACA mean line's, on NACA 4-digit
      sections (the camber-definition difference; not reduced by refinement). Zero without
      such sections.

    All four are zero when the lattice was solved with ``camber_normals = "collocation"``; the
    first two are NaN, with the reason in ``camber_note``, when a section's camber slope is
    undefined (the definition difference is then zero).
    """
    import scipy.linalg as sla
    from aerosandbox.aerodynamics.aero_3D.singularities.uniform_strength_horseshoe_singularities import (
        calculate_induced_velocity_horseshoe,
    )

    c = np.asarray(vlm.collocation_points, dtype=float)
    lv = np.asarray(vlm.left_vortex_vertices, dtype=float)
    rv = np.asarray(vlm.right_vortex_vertices, dtype=float)
    nn = np.asarray(vlm.normal_directions, dtype=float)
    gam = np.asarray(vlm.vortex_strengths, dtype=float)
    if getattr(vlm, "_lu", None) is not None:  # solved by LeanVortexLattice: reuse its LU
        lu, anorm = vlm._lu, vlm._aic_norm1
        v_ind = _blocked_kernel(vlm, c, gam.reshape(1, -1), reduce=True)
    else:  # a plain AeroSandbox solve: rebuild the matrix with its kernel
        direction = (vlm.steady_freestream_direction if vlm.align_trailing_vortices_with_wind
                     else np.array([1.0, 0.0, 0.0]))
        u, v, w = calculate_induced_velocity_horseshoe(
            x_field=c[:, :1], y_field=c[:, 1:2], z_field=c[:, 2:],
            x_left=lv[None, :, 0], y_left=lv[None, :, 1], z_left=lv[None, :, 2],
            x_right=rv[None, :, 0], y_right=rv[None, :, 1], z_right=rv[None, :, 2],
            trailing_vortex_direction=direction, gamma=1.0,
            vortex_core_radius=vlm.vortex_core_radius)
        v_ind = np.column_stack([u @ gam, v @ gam, w @ gam])
        aic = u * nn[:, :1] + v * nn[:, 1:2] + w * nn[:, 2:]
        del u, v, w
        anorm = float(np.abs(aic).sum(axis=0).max())
        lu = sla.lu_factor(aic, overwrite_a=True, check_finite=False)
    rcond = float(sla.lapack.dgecon(lu[0], anorm, norm="1")[0])
    out: dict[str, Any] = {"cond": math.inf if rcond <= 0.0 else 1.0 / rcond,
                           "n_panels": float(len(c)),
           "strip_ratio": strip_offset_ratio(vlm), "dCL": 0.0, "dCm": 0.0,
                           "dCL_camber_def": 0.0, "dCm_camber_def": 0.0}

    if getattr(vlm, "camber_normals", "panel_mean") == "collocation":
        return out  # the normals already follow the collocation-point slope
    fl, bl = np.asarray(vlm.front_left_vertices, float), np.asarray(vlm.back_left_vertices, float)
    fr, br = (np.asarray(vlm.front_right_vertices, float),
              np.asarray(vlm.back_right_vertices, float))
    vfs = np.asarray(vlm.freestream_velocities, dtype=float)
    vinf = np.asarray(vlm.steady_freestream_velocity, dtype=float)
    rho = float(vlm.op_point.atmosphere.density())
    leg = rv - lv
    centres = 0.5 * (lv + rv) - np.asarray(vlm.xyz_ref, dtype=float)[None, :]
    q = float(vlm.op_point.dynamic_pressure())

    def coeffs(delta: np.ndarray) -> tuple[float, float]:
        if len(delta) != len(c) or not np.any(delta):
            return 0.0, 0.0
        dn = _rotated_normals(nn, delta, fl, bl, br, fr) - nn
        rhs = -np.sum(vfs * dn, axis=1) - np.sum(v_ind * dn, axis=1)
        dgam = sla.lu_solve(lu, rhs, check_finite=False)
        df = rho * dgam[:, None] * np.cross(vinf[None, :], leg)
        dm = np.cross(centres, df).sum(axis=0)
        fw = vlm.op_point.convert_axes(*df.sum(axis=0), from_axes="geometry", to_axes="wind")
        mb = vlm.op_point.convert_axes(*dm, from_axes="geometry", to_axes="body")
        return float(-fw[2]) / (q * s_ref), float(mb[1]) / (q * s_ref * c_ref)

    try:
        out["dCL"], out["dCm"] = coeffs(_camber_bc_angles(vlm, meshed=True))
        out["dCL_camber_def"], out["dCm_camber_def"] = coeffs(_camber_def_angles(vlm))
    except SolverInputError as e:  # a camber slope is undefined: no estimate, flagged
        out["dCL"] = out["dCm"] = math.nan
        out["dCL_camber_def"] = out["dCm_camber_def"] = 0.0
        out["camber_note"] = str(e)
    return out


def lattice_flags(diag: Mapping[str, Any], cl: float, adapter_id: str) -> list[ResultFlag]:
    """Flags from :func:`lattice_diagnostics` (worst condition over the run)."""
    flags = []
    six = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
    ratio = diag.get("strip_ratio", math.inf)
    if diag["cond"] > LATTICE_COND_MAX or ratio < LATTICE_STRIP_RATIO_MIN:
        flags.append(ResultFlag(
            FLAG_LATTICE,
            f"{adapter_id}: near-singular vortex lattice (1-norm condition {diag['cond']:.3g}, "
            f"flagged above {LATTICE_COND_MAX:.1e}; smallest bound-leg width / collocation "
            f"offset {ratio:.3g}, flagged below {LATTICE_STRIP_RATIO_MIN:g}; "
            f"{int(diag['n_panels'])} panels): a collocation point lies next to a trailing leg "
            "and the result depends erratically on the lattice. Measured: CL off the refinement "
            "trend by 0.05–0.8 % at ratio 0.12–0.14 and by sign changes below 0.08, "
            "CL 223–8844 at κ₁ 4e5–5e7. Usual causes: native AeroSandbox input with "
            "fine spanwise resolution on twisted or cambered surfaces, overlapping surfaces, a "
            "lifting surface in another's trailing-leg plane. Reduce the spanwise resolution, "
            "pass AeroForge geometry, or change the geometry.", six))
    dcl, dcm = diag["dCL"], diag["dCm"]
    dcl_def, dcm_def = diag.get("dCL_camber_def", 0.0), diag.get("dCm_camber_def", 0.0)

    def over(a: float, b: float) -> bool:
        return abs(a) > CAMBER_BC_TOL_CL_REL * abs(cl) or abs(b) > CAMBER_BC_TOL_CM

    # the camber-definition difference is flagged when it alone exceeds the tolerance, or when
    # the total difference to the mean-line result does in CL (Cm) and the definition part is
    # the larger part of it there (refinement alone would then not meet the tolerance)
    tot_cl, tot_cm = dcl + dcl_def, dcm + dcm_def
    def_flagged = (math.isfinite(tot_cl) and math.isfinite(tot_cm)
                   and (over(dcl_def, dcm_def)
                        or (over(tot_cl, 0.0) and abs(dcl_def) >= abs(dcl))
                        or (over(0.0, tot_cm) and abs(dcm_def) >= abs(dcm))))
    if def_flagged:
        flags.append(ResultFlag(
            FLAG_CAMBER_DEF,
            f"{adapter_id}: camber_normals='panel_mean' meshes NACA 4-digit sections on "
            "AeroSandbox's mid-point camber of their ordinates, not on the NACA mean line they "
            "are defined by (the thickness is applied normal to the mean line, so the two "
            f"differ near the leading edge): estimated ΔCL {dcl_def:+.4f} "
            f"({dcl_def / cl * 100 if cl else math.inf:+.2f} %), ΔCm {dcm_def:+.4f} from the "
            "mesh camber to the mean line; with the chordwise discretisation error, ΔCL "
            f"{tot_cl:+.4f} ({tot_cl / cl * 100 if cl else math.inf:+.2f} %), ΔCm "
            f"{tot_cm:+.4f} to the mean-line result (tolerance "
            f"{CAMBER_BC_TOL_CL_REL * 100:g} % of CL, {CAMBER_BC_TOL_CM:g} in Cm). Chordwise "
            "refinement does not reduce the definition difference; "
            "camber_normals='collocation' meshes the mean line.", six))
    if not (math.isfinite(dcl) and math.isfinite(dcm)):
        flags.append(ResultFlag(
            FLAG_CAMBER_BC,
            f"{adapter_id}: the chordwise discretisation error on cambered surfaces could not "
            f"be estimated: {diag.get('camber_note', 'camber slope undefined')}. AeroSandbox "
            "applies each panel's mean camber slope at its ¾-chord collocation point, an error "
            "first order in the chordwise panel size.", six))
    elif abs(dcl) > CAMBER_BC_TOL_CL_REL * abs(cl) or abs(dcm) > CAMBER_BC_TOL_CM:
        flags.append(ResultFlag(
            FLAG_CAMBER_BC,
            f"{adapter_id}: chordwise discretisation error on cambered surfaces, estimated "
            f"ΔCL {dcl:+.4f} ({dcl / cl * 100 if cl else math.inf:+.2f} %), ΔCm {dcm:+.4f} "
            f"(tolerance {CAMBER_BC_TOL_CL_REL * 100:g} % of CL, {CAMBER_BC_TOL_CM:g} in Cm), "
            "against normals taken from the slope of the meshed camber at each collocation "
            "point. "
            "AeroSandbox applies each panel's mean camber slope at its ¾-chord collocation "
            "point, a first-order error in the chordwise panel size (uncambered "
            "surfaces converge at second order). The error halves when "
            "chordwise_resolution doubles"
            + (_camber_refinement_hint(dcl, dcm, cl) if not def_flagged else
               f"; refinement alone leaves the camber-definition difference ({FLAG_CAMBER_DEF})"
               ", so use camber_normals='collocation', which removes both")
            + ("" if def_flagged else
               "; camber_normals='collocation' removes it (second order on the study wings)")
            + ".", six))
    return flags


def _camber_refinement_hint(dcl: float, dcm: float, cl: float) -> str:
    """#62: the chordwise refinement factor that the first-order estimate predicts meets the
    tolerance (the default stays 10 panels: 64 costs ~11× the time and ~41× the matrix memory;
    docs/modules/aero-adapters.md)."""
    f = max(abs(dcl) / (CAMBER_BC_TOL_CL_REL * abs(cl)) if cl else math.inf,
            abs(dcm) / CAMBER_BC_TOL_CM)
    if not math.isfinite(f):
        return ""
    return (f"; to meet the tolerance, raise chordwise_resolution about {f:.2g}× (first-order "
            "estimate; on the study wings 64 panels met it, #62)")


def check_physical(coeffs: Mapping[str, float], panel_area: float, s_ref: float,
                   adapter_id: str) -> None:
    """Raise ``SolverError`` for a non-finite or non-physical force coefficient."""
    bound = NONPHYSICAL_CF_FACTOR * panel_area / s_ref
    bad = {k: coeffs[k] for k in ("CL", "CD", "CY")
           if not math.isfinite(coeffs[k]) or abs(coeffs[k]) > bound}
    bad.update({k: coeffs[k] for k in ("Cl", "Cm", "Cn") if not math.isfinite(coeffs[k])})
    if bad:
        raise SolverError(
            f"{adapter_id}: non-physical result {bad}: force coefficients beyond 4π × lifting "
            f"area / S_ref = {bound:.3g} (or non-finite) mean a near-singular vortex "
            "lattice; not returned")


_VLM_DOMAIN = (
    DomainBound("alpha", -10 * DEG, 10 * DEG, "rad",
                "AeroForge policy for a linear, inviscid method without stall modelling"),
    DomainBound("beta", -10 * DEG, 10 * DEG, "rad",
                "AeroForge policy for a linear, inviscid method"),
    DomainBound("mach", 0.0, 0.3, "1",
                "no compressibility correction in the AeroSandbox 4.2.10 VLM; at M=0.3 the "
                "isentropic stagnation density rise (1+0.2M²)^2.5−1 is 4.6 %"),
)


class AsbVlmAdapter(_VortexSolverInput, _AsbAdapterBase):
    """AeroSandbox ``VortexLatticeMethod`` (horseshoe vortices on the camber surface)."""

    supports_controls = False
    meshes_camber = True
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
        validation_status=ValidationStatus.NUMERICALLY_VERIFIED,
        known_limitations=(
            "inviscid and incompressible: CD is near-field induced drag only, no Mach effect",
            "no stall; linear in angle",
            "fuselages are ignored (only lifting surfaces are meshed)",
            "control-surface deflections are not modelled (rejected with an error)",
            "trailing legs fixed along +x (geometry) unless align_trailing_vortices_with_wind",
            "dense O(N²) influence matrix built every call (memory ≈ N² float64: 0.5 GiB at "
            "N 8192, built in row blocks and factorised once; the lattice diagnostics reuse the "
            "factorisation: +25 % of the solve time at N 8192)",
            "camber_normals='collocation' (the default since adapter v7, #118) takes each panel "
            "normal from the camber slope at the ¾-chord collocation point and meshes the same "
            "camber line (NACA 2412 wing of docs/modules/aero-adapters.md, spanwise 4: 16 and "
            "32 chordwise panels 0.009 % apart). AeroSandbox's own rule, "
            "camber_normals='panel_mean', takes each normal from the mean camber slope over the "
            "panel and converges at first order in the chordwise panel size on cambered "
            "surfaces (NACA 2412, AR 10: CL 5.0 % low at 10 cosine-spaced chordwise panels, 16 "
            "and 32 panels 1.6 % apart); with it the error is estimated per run and flagged "
            f"({FLAG_CAMBER_BC}, and {FLAG_CAMBER_DEF} for the camber definition) above "
            f"{CAMBER_BC_TOL_CL_REL * 100:g} % of CL or {CAMBER_BC_TOL_CM:g} in Cm, not "
            "corrected. A section whose camber slope is undefined (a surface not single-valued "
            "in x) is refused under an explicit 'collocation'; left at the default, the run "
            f"uses 'panel_mean' with a warning and the {FLAG_CAMBER_BC} flag",
            "camber line: an unmodified AeroSandbox NACA 4-digit section uses its analytic "
            "mean line in the collocation normals and the discretisation estimate; every other "
            "section the mean of its two surfaces at equal x (as AeroSandbox meshes it), "
            "spline-interpolated. The two definitions differ near a round leading edge: "
            "NACA 2412 entered as coordinates gives CL 0.9 % above the analytic mean line "
            "(AR 8, α 2°, 16–128 panels)",
            "roll damping Cl_p converges slowly with spanwise lattice refinement on tapered "
            "swept wings: against AVL 3.52 it differs by 3.4 % at 16 × 16 panels per section "
            "and agrees within 3 % only at finer spanwise lattices; the default 10 × 10 lattice "
            "is coarser",
            "AeroSandbox's VLM has no lattice-convergence option or check; the adapter flags an "
            f"ill-conditioned influence matrix ({FLAG_LATTICE}, κ₁ > {LATTICE_COND_MAX:.0e}) and "
            "raises SolverError for non-finite coefficients or |CL|, |CD|, |CY| > 4π × lifting "
            "area / S_ref",
            _VORTEX_MESH_LIMITATION,
        ),
        homepage="https://github.com/peterdsharpe/AeroSandbox",
        version_source="importlib.metadata('aerosandbox')",
    )

    def default_options(self) -> dict[str, Any]:
        return {"spanwise_resolution": 10, "chordwise_resolution": 10,
                "align_trailing_vortices_with_wind": False, "camber_normals": "collocation"}

    def _resolve_default_options(self, case: AsbCase, user_opts: Mapping[str, Any],
                                 deflected: Any) -> None:
        """The default ``camber_normals = "collocation"`` needs a camber slope on every meshed
        section. Where one is undefined and the user did not ask for "collocation", the run
        uses AeroSandbox's "panel_mean" rule (whose error is then flagged unestimated,
        :func:`lattice_flags`) instead of failing; an explicit "collocation" is refused at
        the solve."""
        if "camber_normals" in user_opts or case.options["camber_normals"] != "collocation":
            return
        ap_s, opts = self._solver_input(deflected, case)
        note = undefined_camber_note(ap_s, int(opts["spanwise_resolution"]))
        if note is not None:
            case.options = {**case.options, "camber_normals": "panel_mean"}
            case.warnings.append(
                f"{self.manifest.id}: the default camber_normals='collocation' was not applied "
                f"({note}); this run uses camber_normals='panel_mean', whose chordwise "
                "discretisation error on cambered surfaces is first order and is flagged")

    def _check_options(self, options: Mapping[str, Any]) -> None:
        if options["camber_normals"] not in CAMBER_NORMALS:
            raise SolverInputError(
                f"{self.manifest.id}: camber_normals must be one of {list(CAMBER_NORMALS)}, "
                f"got {options['camber_normals']!r}")

    def _geometry_flags(self, deflected: Any, case: AsbCase) -> list[ResultFlag]:
        if case.translation_version is not None:  # unfolded tip to tip
            f, j = root_moved_flag(deflected, self.manifest.id), None
        else:  # native input: solved as given (stations not added)
            f = mirrored_root_flag(deflected, self.manifest.id)
            j = junction_station_flag(deflected, self.manifest.id)
        return [g for g in (f, j, mirrored_pair_flag(deflected, self.manifest.id),
                            vtail_cy_flag(deflected, self.manifest.id)) if g is not None]

    def _static_warnings(self, case: AsbCase) -> list[str]:
        w = []
        if case.airplane.fuselages:
            w.append("asb.vlm ignores fuselages; their lift, moment and drag are absent")
        w.append("asb.vlm CD is inviscid induced drag only")
        return w

    def _solve(self, ap0, fc, ref, options, *, want_extras):

        opp = op_point(fc)
        vlm = lean_vortex_lattice_class()(
            airplane=ap0,
            op_point=opp,
            xyz_ref=[0.0, 0.0, 0.0],
            spanwise_resolution=int(options["spanwise_resolution"]),
            chordwise_resolution=int(options["chordwise_resolution"]),
            align_trailing_vortices_with_wind=bool(options["align_trailing_vortices_with_wind"]),
        )
        vlm.camber_normals = options["camber_normals"]
        res = vlm.run()
        out = self._finish(res, fc, ref, opp)
        check_physical(out["coeffs"], float(np.sum(vlm.areas)), ref.S, self.manifest.id)
        if want_extras:
            out["extras"], out["extras_units"] = _vlm_span_loading(vlm, opp, ap0, ref, options)
            out["lattice"] = lattice_diagnostics(vlm, ref.S, ref.cbar)
        return out

    def _result_flags(self, recs: list[dict[str, Any]]) -> list[ResultFlag]:
        by_code: dict[str, ResultFlag] = {}
        for r in recs:  # one flag per code: the first condition that triggers it
            b = r["base"]
            if "lattice" in b:
                for f in lattice_flags(b["lattice"], b["coeffs"]["CL"], self.manifest.id):
                    by_code.setdefault(f.code, f)
        return list(by_code.values())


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


#: An unmirrored wing crossing y = 0 that AeroBuildup sees with the wrong wing-level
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
    ``None`` when there is none.

    AeroBuildup (aero_buildup.py ``wing_aero``) computes the wing-level MAC, taper, mean sweep
    and mean dihedral from the first to the last cross-section, so a swept or tapered wing
    entered tip to tip is treated as unswept and untapered (+2.6 % CL, +3.8 % CD at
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

    def xsec(src: Any, xyz: Any, cs: list[Any], tc: tuple[float, float] | None = None) -> Any:
        tw, ch = (src.twist, src.chord) if tc is None else tc
        return asb.WingXSec(xyz_le=list(np.asarray(xyz, dtype=float)), chord=ch,
                            twist=tw, airfoil=src.airfoil, control_surfaces=cs)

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
        tc = None
        if i == first and n % 2 == 1:
            pt[1] = 0.0
            # the middle xsec is a kink in the bisector frame ŷ (dihedral at the root); as the
            # root of a mirrored wing it is in the panel frame: take the panel section whose
            # mitre it is
            s_mid = kink_stretch(list(le))[m]
            if s_mid > 1.0 + KINK_TOL:
                tc = panel_section(float(xs[i].twist), float(xs[i].chord), s_mid)
        new.append(xsec(xs[i], pt, cs, tc))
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


#: A mirrored wing rooted on y = 0 with dihedral Γ and root twist θ: the
#: root section stays normal to the panel, while the geometry module joins the halves in the
#: plane y = 0, so the root quarter-chord point — and AeroBuildup's sectional span and area
#: measured from it — differ by ``¼ c |sin θ| tan Γ`` from the joint's.
FLAG_AB_ROOT_SLIVER = "asb.aerobuildup_mirrored_root_area"
#: Relative area of a surface below which the root sliver is not flagged: 0.1 %, five times
#: below a 0.5 %-of-CL residual criterion — the estimate is
#: first order and the surface may carry a whole coefficient (a V-tail: CY, Cn).
AB_ROOT_SLIVER_REL = 1e-3


def root_sliver_estimate(w: Any) -> float:
    """Relative change of a mirrored wing's area if its y = 0 root were the geometry module's
    joint instead of AeroBuildup's panel-normal section: ``¼ c_r² |sin θ_r| tan Γ / A_half``
    (``A_half`` from AeroSandbox's sectional areas, the quantity AeroBuildup uses)."""
    if not root_on_plane(w):
        return 0.0
    tg = _root_tan_dihedral(w)
    x0 = w.xsecs[0]
    if tg <= 1e-12 or float(x0.twist) == 0.0:
        return 0.0
    c = float(x0.chord)
    a_half = float(sum(w.area(_sectional=True)))
    return 0.25 * c * c * abs(math.sin(math.radians(float(x0.twist)))) * tg / a_half


def root_sliver_flag(ap: Any) -> ResultFlag | None:
    """For AeroBuildup: :func:`root_sliver_estimate` ≥ :data:`AB_ROOT_SLIVER_REL`."""
    est = {w.name: root_sliver_estimate(w) for w in ap.wings}
    bad = {k: v for k, v in est.items() if v >= AB_ROOT_SLIVER_REL}
    if not bad:
        return None
    return ResultFlag(
        FLAG_AB_ROOT_SLIVER,
        "asb.aerobuildup: mirrored wing(s) "
        + ", ".join(f"{k} ({100 * v:.2g} % of its area)" for k, v in sorted(bad.items()))
        + " are rooted on y = 0 with dihedral and root twist. AeroBuildup keeps each half's "
        "root section normal to the panel, so the root region is counted twice or not at all "
        "against the geometry module's joint in y = 0 (estimate ¼ c² |sin θ| tan Γ / area; "
        "the surface's forces scale with it). The vortex methods (asb.vlm, asb.liftingline) "
        "represent the joint exactly.",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )


# --------------------------------------------------------------------------------------------
# Mirrored surfaces close to their own mirror image
# --------------------------------------------------------------------------------------------

#: A mirrored surface whose two halves are close to each other relative to their
#: height (a V-tail, twin fins a short distance apart) interferes with its own mirror image.
#: AeroBuildup analyses each half without that interference, LiftingLine resolves it with one
#: vortex per strip, and VLM at its default resolution loses the small lift of a near-vertical
#: V-tail. Error against converged VLM (80 × 20 spanwise × chordwise), default
#: settings, criterion 25 %, measured by validation/scripts/aero_r5_near_plane_study.py
#: (validation/reports/aero-r5-near-plane-study.json) on V-tails (halves joined at y = 0, by dihedral Γ), parallel
#: fin pairs (by gap / height) and low-aspect-ratio flat wings; the region of each solver is where
#: the error crosses 25 % (linear interpolation between the measured points). Parameters:
#: :func:`mirrored_pair_metrics`. The near-plane *rejection* (``translate.NEAR_PLANE_REL``,
#: max |y_LE| < 5 % c) is unchanged: it is about ambiguity (one centre-line surface or a twin
#: pair), not accuracy.
FLAG_MIRROR_PAIR = {"asb.aerobuildup": "asb.aerobuildup_mirrored_pair_interference",
                    "asb.liftingline": "asb.liftingline_mirrored_pair_interference",
                    "asb.vlm": "asb.vlm_mirrored_pair_interference"}
#: Gap / height below which the halves interfere, per solver. AeroBuildup's CY error on parallel
#: fins crosses 25 % at gap/height 0.58 (0.56 unswept); LiftingLine uses the same bound (its
#: parallel-fin error beyond it, ≈ +35 %, is that of an isolated low-aspect-ratio fin, reported
#: separately: :data:`FLAG_LL_LOW_AR`); VLM is within 8.1 % on parallel fins down to
#: 0.068, the smallest gap measured,
#: so only V-tails (halves joined) count for it.
MIRROR_PAIR_GAP_REL = {"asb.aerobuildup": 0.6, "asb.liftingline": 0.6, "asb.vlm": 0.068}
#: Smallest |Γ| [deg] of an interfering pair whose error exceeds 25 %: AeroBuildup CY 13.8°
#: (13.9° unswept; CY +3.6 % at 8.5°, +26 % at 14°, +40 % … +97 % from 21° to 88°);
#: LiftingLine CY 38.6° (quarter-chord unswept, i.e. not covered by its sweep flag; +20 % at
#: 31°, +29 % at 45°); VLM CL 86.2° (+24 % at 86.2°, +105 % at 88.1°; CY ≤ 6.6 %).
MIRROR_PAIR_DIHEDRAL_MIN = {"asb.aerobuildup": 13.8, "asb.liftingline": 38.6, "asb.vlm": 86.2}
#: Measured relative errors (Γ [deg] or gap/height, CY, CL) for the flag's estimate, quarter-
#: chord-unswept families V0 / P0 of the study (CL of vertical parallel fins is zero: nan).
_G = (88.05, 86.19, 80.54, 71.57, 56.31, 45.0, 30.96, 20.56, 14.04, 8.53)
_P = (0.068, 0.133, 0.333, 0.667, 1.333, 2.0, 3.333, 5.333)
_NAN = math.nan
MIRROR_PAIR_ERRORS: dict[str, dict[str, list[tuple[float, float, float]]]] = {
    "asb.aerobuildup": {
        "V": list(zip(_G, (0.959, 0.861, 0.690, 0.588, 0.584, 0.594, 0.528, 0.393, 0.251, 0.028),
                      (-0.933, -0.873, -0.734, -0.563, -0.317, -0.161, -0.022, 0.029, 0.039,
                       0.037), strict=True)),
        "P": list(zip(_P, (0.812, 0.647, 0.372, 0.192, 0.101, 0.080, 0.070, 0.066),
                      (_NAN,) * 8, strict=True))},
    "asb.liftingline": {
        "V": list(zip(_G, (0.730, 0.686, 0.585, 0.474, 0.357, 0.289, 0.204, 0.134, 0.096, 0.088),
                      (-0.836, -0.689, -0.415, -0.177, 0.009, 0.062, 0.074, 0.059, 0.044,
                       0.030), strict=True)),
        "P": list(zip(_P, (0.660, 0.602, 0.480, 0.393, 0.357, 0.353, 0.352, 0.353),
                      (_NAN,) * 8, strict=True))},
    "asb.vlm": {
        "V": list(zip(_G, (0.064, 0.066, 0.065, 0.062, 0.060, 0.058, 0.051, 0.043, 0.036, 0.027),
                      (1.052, 0.238, -0.012, -0.015, 0.006, 0.015, 0.018, 0.017, 0.014, 0.011),
                      strict=True)),
        "P": list(zip(_P, (0.050, 0.057, 0.066, 0.074, 0.079, 0.080, 0.081, 0.081),
                      (_NAN,) * 8, strict=True))},
}


def mirrored_pair_metrics(w: Any) -> tuple[float, float]:
    """Mirror-pair parameters of a mirrored wing: (|Γ| [deg], gap / height). Γ is the
    length-weighted dihedral of the half's leading-edge trace in the y–z plane
    (``asin(Σ|Δz| / Σ ℓ)``), the height its y–z length ``Σ ℓ``, the gap ``2 min y_LE`` (the
    smallest distance between the half's leading edge and its mirror image's)."""
    p = np.array([np.asarray(x.xyz_le, dtype=float) for x in w.xsecs])
    seg = np.diff(p[:, 1:], axis=0)
    ell = np.linalg.norm(seg, axis=1)
    h = float(np.sum(ell))
    crossing = _crosses_plane(w)  # entered tip to tip, the halves joined at y = 0
    if not (w.symmetric or crossing) or h <= 0.0:
        return 0.0, math.inf
    gamma = math.degrees(math.asin(min(1.0, float(np.sum(np.abs(seg[:, 1]))) / h)))
    return gamma, 0.0 if crossing else max(0.0, 2.0 * float(np.min(p[:, 1]))) / h


def _pair_error_estimate(solver: str, gamma: float, gap_rel: float) -> tuple[float, float, str]:
    """Interpolated (CY, CL) relative errors from :data:`MIRROR_PAIR_ERRORS` and the family used."""
    tab = MIRROR_PAIR_ERRORS[solver]

    def interp(rows, x):
        xs = [r[0] for r in rows]
        order = np.argsort(xs)
        xs = np.asarray(xs, float)[order]
        cy = np.asarray([r[1] for r in rows], float)[order]
        cl = np.asarray([r[2] for r in rows], float)[order]
        return float(np.interp(x, xs, cy)), float(np.interp(x, xs, cl))

    v = interp(tab["V"], gamma)
    if gap_rel < 0.5 * min(r[0] for r in tab["P"]):
        return (*v, "V-tail (halves joined)")
    pp = interp(tab["P"], gap_rel)
    if gamma >= 60.0:
        return (*pp, "parallel fins")
    return (max(v[0], pp[0], key=abs), v[1],
            "canted fins apart (not measured: the larger of the V-tail and parallel-fin errors)")


def mirrored_pair_flag(ap: Any, solver: str) -> ResultFlag | None:
    """Flag :data:`FLAG_MIRROR_PAIR` of ``solver``: some mirrored wing has gap / height below
    the solver's :data:`MIRROR_PAIR_GAP_REL` and |Γ| ≥ its :data:`MIRROR_PAIR_DIHEDRAL_MIN`."""
    hits = []
    for w in lifting_surfaces(ap):  # however the surface is entered
        gamma, gap = mirrored_pair_metrics(w)
        if gap < MIRROR_PAIR_GAP_REL[solver] and gamma >= MIRROR_PAIR_DIHEDRAL_MIN[solver]:
            cy, cl, fam = _pair_error_estimate(solver, gamma, gap)
            ar = surface_metrics(w)[0]
            if fam.startswith("V-tail") and gamma <= VTAIL_GAMMA[-1]:
                cy = vtail_cy_cell(solver, ar, gamma)[0]  # by aspect ratio too
                fam = f"V-surface, aspect ratio {ar:.1f}"
            est = f"CY {cy * 100:+.0f} %" + ("" if math.isnan(cl) else f", CL {cl * 100:+.0f} %")
            hits.append(f"{w.name} (Γ {gamma:.1f}°, gap/height {gap:.2f}: estimated error {est} "
                        f"of the surface's own contribution, {fam})")
    if not hits:
        return None
    why = {"asb.aerobuildup": "analyses each half without the interference of its mirror image",
           "asb.liftingline": "resolves the interference between the two halves with one vortex "
                              "per strip",
           "asb.vlm": "loses the small lift of a near-vertical V-tail at this resolution (the "
                      "error falls with spanwise_resolution)"}[solver]
    return ResultFlag(
        FLAG_MIRROR_PAIR[solver],
        f"{solver}: mirrored surface(s) " + "; ".join(hits) + " have halves close to each other "
        f"relative to their height (gap/height < {MIRROR_PAIR_GAP_REL[solver]:g}, dihedral ≥ "
        f"{MIRROR_PAIR_DIHEDRAL_MIN[solver]:g}°). {solver} {why}: against converged VLM its "
        "error exceeds 25 % there (validation/reports/aero-r5-near-plane-study.json; estimates "
        "interpolated from it). "
        + ("Use asb.vlm for such surfaces." if solver != "asb.vlm" else
           "Refine the spanwise resolution and check convergence."),
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )


# --------------------------------------------------------------------------------------------
# Aspect ratio, shallow V-surfaces, surface junctions
# --------------------------------------------------------------------------------------------

#: Error against converged VLM (80 × 20, accepted within 1 % of 40 × 20 or re-checked at
#: 160 × 20), default settings, criterion 25 % (fixed before the run), measured by
#: validation/scripts/aero_r5_low_ar_study.py (validation/reports/aero-r5-low-ar-study.json),
#: NACA 0012, quarter-chord unswept (outside LiftingLine's sweep flag), α 4°, β 4°.
#: Parameters: :func:`surface_metrics` (aspect ratio of the lifting surface, dihedral) and
#: :func:`surface_junctions` (a free end of one surface lying on another surface).
#:
#: LiftingLine over-predicts the normal force of a low-aspect-ratio surface, by about the
#: same amount for a vertical fin (CY), a flat mirrored wing (CL), a 45° surface and twin fins:
#: one bound vortex per strip on the quarter-chord line has no low-aspect-ratio correction. The
#: families differ by 3.2 … 6.0 pp at each aspect ratio 1 … 12 (flat wings lowest; the
#: earlier study families up to 16 pp at AR ≤ 0.6); the table takes the largest
#: (fins), so flat wings, whose own error crosses 25 % at AR ≈ 2.3, are flagged up to 2.77.
#: Largest measured error per aspect ratio:
FLAG_LL_LOW_AR = "asb.liftingline_low_aspect_ratio"
LL_LOW_AR_ERRORS: tuple[tuple[float, float], ...] = (
    (0.5, 0.793), (0.75, 0.646), (1.0, 0.544), (1.5, 0.408), (2.0, 0.326), (2.5, 0.271),
    (3.0, 0.232), (4.0, 0.181), (6.0, 0.128), (8.0, 0.1), (12.0, 0.073))
#: Where the free-surface error crosses 25 % (linear interpolation: AR 2.77).
LL_LOW_AR_MAX = 2.77
#: A mirrored surface whose halves are this close (gap / height, the mirror-pair interference bound)
#: is one lifting surface of span 2ℓ; otherwise each half is a surface of span ℓ.
SURFACE_JOINED_GAP_REL = 0.6

#: A fin whose root (or tip) lies on another surface (a tailplane, a T-tail) is
#: end-plated by it. AeroBuildup analyses every wing alone and misses the end plate (CY too
#: small); LiftingLine's low-aspect-ratio excess shrinks. CY errors by fin aspect ratio (chord
#: 1, rectangular) and plate size q = plate semispan / fin height; rows: (AR, ((q, error), …)).
#: Rows AR 0.5, 4 and 6 (AR 0.5 only at q 1.5 and 3: on larger
#: plates the 80 × 20 reference misses the reference rule, validation/reports/aero-r6-study.json
#: "unaccepted").
FLAG_AB_JUNCTION = "asb.aerobuildup_surface_junction"
JUNCTION_ERRORS: dict[str, dict[str, tuple[tuple[float, tuple[tuple[float, float], ...]], ...]]] = {
    "asb.aerobuildup": {
        "root": ((0.5, ((1.5, -0.466), (3, -0.504))),
                  (1.0, ((0.75, -0.357), (1.5, -0.397), (3, -0.428), (6, -0.481))),
                  (1.5, ((0.5, -0.26), (1, -0.306), (2, -0.332), (4, -0.363))),
                  (2.0, ((0.375, -0.188), (0.75, -0.234), (1.5, -0.259), (3, -0.281))),
                  (3.0, ((0.25, -0.095), (0.5, -0.136), (1, -0.16), (2, -0.177))),
                  (4.0, ((0.1875, -0.043), (0.375, -0.079), (0.75, -0.101), (1.5, -0.115))),
                  (6.0, ((0.125, 0.005), (0.25, -0.022), (0.5, -0.038), (1, -0.05)))),
        "tip": ((0.5, ((1.5, -0.396), (3, -0.404))),
                  (1.0, ((0.75, -0.312), (1.5, -0.328), (3, -0.34), (6, -0.389))),
                  (1.5, ((0.5, -0.225), (1, -0.25), (2, -0.257), (4, -0.28))),
                  (2.0, ((0.375, -0.159), (0.75, -0.186), (1.5, -0.193), (3, -0.207))),
                  (3.0, ((0.25, -0.073), (0.5, -0.099), (1, -0.108), (2, -0.115))),
                  (4.0, ((0.1875, -0.027), (0.375, -0.049), (0.75, -0.058), (1.5, -0.063))),
                  (6.0, ((0.125, 0.016), (0.25, -0.001), (0.5, -0.007), (1, -0.011))))},
    "asb.liftingline": {
        "root": ((0.5, ((1.5, 0.545), (3, 0.556))),
                  (1.0, ((0.75, 0.298), (1.5, 0.279), (3, 0.275), (6, 0.274))),
                  (1.5, ((0.5, 0.215), (1, 0.19), (2, 0.181), (4, 0.18))),
                  (2.0, ((0.375, 0.172), (0.75, 0.147), (1.5, 0.138), (3, 0.136))),
                  (3.0, ((0.25, 0.128), (0.5, 0.107), (1, 0.098), (2, 0.095))),
                  (4.0, ((0.1875, 0.104), (0.375, 0.086), (0.75, 0.078), (1.5, 0.076))),
                  (6.0, ((0.125, 0.078), (0.25, 0.065), (0.5, 0.059), (1, 0.057)))),
        "tip": ((0.5, ((1.5, 0.183), (3, 0.106))),
                  (1.0, ((0.75, 0.16), (1.5, 0.108), (3, 0.089), (6, 0.088))),
                  (1.5, ((0.5, 0.138), (1, 0.095), (2, 0.079), (4, 0.077))),
                  (2.0, ((0.375, 0.123), (0.75, 0.086), (1.5, 0.072), (3, 0.07))),
                  (3.0, ((0.25, 0.102), (0.5, 0.074), (1, 0.063), (2, 0.061))),
                  (4.0, ((0.1875, 0.088), (0.375, 0.066), (0.75, 0.057), (1.5, 0.055))),
                  (6.0, ((0.125, 0.069), (0.25, 0.055), (0.5, 0.049), (1, 0.047))))},
}
#: The measured domain of :data:`JUNCTION_ERRORS`. Fins rooted on (or, T-tail, tipped by)
#: a flat mirrored plate at its plane of symmetry; rectangular in the table, and in
#: validation/reports/aero-r6-study.json (families JS / JC, rule fixed before the run: the
#: table's estimate within 5 pp of the measured error) also tapered λ 0.5 with quarter-chord
#: sweep — AeroBuildup root 10°, 20°, 40°: within 3.0 pp; AeroBuildup tip 10°: ≤ 4.7 pp, 20°:
#: up to 6.4 pp; LiftingLine 10°: up to 6.5 pp — and canted to Γ 80° and 85° (≤ 3.3 pp). Outside it the
#: flag says "error unquantified (outside measured domain: …)".
JUNCTION_DOMAIN_SWEEP_DEG = {("asb.aerobuildup", "root"): 40.0, ("asb.aerobuildup", "tip"): 10.0,
                             ("asb.liftingline", "root"): 1.5, ("asb.liftingline", "tip"): 1.5}
#: Smallest taper (min / max chord) inside the junction domain: 0.5 where sweep was measured
#: (AeroBuildup), 1 (rectangular) for LiftingLine.
JUNCTION_DOMAIN_TAPER_MIN = {"asb.aerobuildup": 0.5, "asb.liftingline": 1.0}
#: Smallest fin dihedral [deg] inside the junction domain (JC: 80° and 85° measured).
JUNCTION_DOMAIN_FIN_GAMMA_MIN = 80.0
#: Largest host (plate) dihedral [deg] inside the junction and tip-plate domains: the measured
#: plates are flat; 1° moves a flat surface's own CL by < 0.03 % (V rows, AR 2 … 64).
DOMAIN_HOST_GAMMA_MAX = 1.0
#: Largest quarter-chord sweep [deg] inside the free-surface and V-surface domains: every study
#: family is unswept; 1.5° is LiftingLine's own sweep bound, the flag above it.
DOMAIN_SWEEP_MAX_DEG = 1.5
#: Smallest taper inside the free-surface and V-surface domains (measured: λ 0.5 and 1).
DOMAIN_TAPER_MIN = 0.5

#: A flat surface whose *tip* rests on a vertical plate — an H-tail (plate
#: through the tip, z −h/2 … h/2), a U-tail or 90° winglet (plate above it, z 0 … h) — is
#: end-plated at its tip; AeroBuildup misses the plate as for a fin (the T-tail fin
#: table would leave an H-tail tailplane, CL −28 %, unflagged). CL error of the
#: surface (flat mirrored tailplane, chord 1, AR 2 … 8, NACA 0012; plates chord 1) by aspect
#: ratio and q = plate height / surface semispan; rows (AR, ((q, error), …)), keyed "H" / "U";
#: validation/scripts/aero_r6_study.py (validation/reports/aero-r6-study.json), VLM 80 × 20
#: reference (all rows within 1 % of 40 × 20), α 4°, β 4°.
TIP_PLATE_ERRORS: dict[str, dict[str, tuple[tuple[float, tuple[tuple[float, float], ...]], ...]]] = {
    "asb.aerobuildup": {
        "H": ((2.0, ((0.25, -0.092), (0.5, -0.189), (1, -0.293), (2, -0.375), (3, -0.405))),
               (3.0, ((0.25, -0.056), (0.5, -0.137), (1, -0.216), (2, -0.272), (3, -0.29))),
               (4.0, ((0.25, -0.036), (0.5, -0.103), (1, -0.164), (2, -0.202), (3, -0.215))),
               (6.0, ((0.25, -0.016), (0.5, -0.063), (1, -0.1), (2, -0.121), (3, -0.129))),
               (8.0, ((0.25, -0.005), (0.5, -0.04), (1, -0.065), (2, -0.078), (3, -0.084)))),
        "U": ((2.0, ((0.25, -0.108), (0.5, -0.194), (1, -0.269), (2, -0.311), (3, -0.321))),
               (3.0, ((0.25, -0.067), (0.5, -0.131), (1, -0.18), (2, -0.203), (3, -0.209))),
               (4.0, ((0.25, -0.042), (0.5, -0.091), (1, -0.124), (2, -0.138), (3, -0.142))),
               (6.0, ((0.25, -0.014), (0.5, -0.044), (1, -0.061), (2, -0.069), (3, -0.073))),
               (8.0, ((0.25, 0), (0.5, -0.019), (1, -0.029), (2, -0.035), (3, -0.039))))},
    "asb.liftingline": {
        "H": ((2.0, ((0.25, 0.197), (0.5, 0.131), (1, 0.045), (2, -0.036), (3, -0.071))),
               (3.0, ((0.25, 0.124), (0.5, 0.071), (1, 0.009), (2, -0.038), (3, -0.057))),
               (4.0, ((0.25, 0.086), (0.5, 0.042), (1, -0.002), (2, -0.033), (3, -0.045))),
               (6.0, ((0.25, 0.049), (0.5, 0.019), (1, -0.007), (2, -0.022), (3, -0.029))),
               (8.0, ((0.25, 0.032), (0.5, 0.01), (1, -0.006), (2, -0.015), (3, -0.019)))),
        "U": ((2.0, ((0.25, 0.205), (0.5, 0.145), (1, 0.081), (2, 0.037), (3, 0.024))),
               (3.0, ((0.25, 0.13), (0.5, 0.086), (1, 0.049), (2, 0.027), (3, 0.021))),
               (4.0, ((0.25, 0.092), (0.5, 0.06), (1, 0.036), (2, 0.024), (3, 0.02))),
               (6.0, ((0.25, 0.056), (0.5, 0.037), (1, 0.026), (2, 0.02), (3, 0.018))),
               (8.0, ((0.25, 0.04), (0.5, 0.029), (1, 0.022), (2, 0.019), (3, 0.017))))},
}
#: Measured domain of :data:`TIP_PLATE_ERRORS` besides AR and q: the surface rectangular,
#: unswept and flat (:data:`DOMAIN_HOST_GAMMA_MAX`), the plate vertical (Γ 90°, measured only
#: there) and of the surface's tip chord, the surface's tip quarter-chord at the plate's middle
#: (H) or root (U), within this fraction of the plate's length.
TIP_PLATE_POSITION_TOL = 0.01
TIP_PLATE_CHORD_TOL_REL = 1e-6
#: The domain rule's tolerance (5 pp, above). A surface whose shape is not the table's own
#: measured family (rectangular, unswept, vertical fin or flat surface, centred, inside the
#: rows) is flagged from an estimate of 25 % − this margin: the tapered swept fins JS at fin
#: AR 2 are −27 % / −27 % with an estimate of −24 %.
JUNCTION_SHAPE_MARGIN = 0.05

#: A section point is on another surface when within this fraction of its chord of it.
JUNCTION_TOL_CHORD = 0.05

#: CY of a mirrored V-surface (halves joined, :data:`SURFACE_JOINED_GAP_REL`) by aspect
#: ratio (rows) and dihedral Γ (columns), λ 0.5 (AR 8: the larger of λ 0.5 and 1). The
#: surface's CY vanishes as Γ → 0 while AeroBuildup and LiftingLine keep a finite side force on
#: a flat wing (AR 8, λ 0.5, α 4°, β 4°: CY +0.0038 and −0.0019 for S = 4.5 m², S_ref 1 m²; VLM
#: 0), so the relative error grows without bound there; Γ = 0 is not flagged (no CY contribution to be wrong about in relative
#: terms; the absolute spurious CY is in the study). Above :data:`MIRROR_PAIR_DIHEDRAL_MIN` the
#: mirror-pair flag applies instead (and takes its estimate from this table up to 75°).
FLAG_VTAIL_CY = {"asb.aerobuildup": "asb.aerobuildup_vtail_cy",
                 "asb.liftingline": "asb.liftingline_vtail_cy",
                 "asb.vlm": "asb.vlm_vtail_cy"}
VTAIL_AR = (2.0, 4.0, 8.0, 16.0, 32.0, 64.0)
VTAIL_GAMMA = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0, 12.0, 14.0, 20.0, 30.0, 45.0, 60.0,
               75.0)
VTAIL_CY_ERRORS: dict[str, tuple[tuple[float, ...], ...]] = {
    "asb.aerobuildup": (
        (-1.952, 1.516, 1.541, 1.487, 1.439, 1.4, 1.369, 1.343, 1.303, 1.27, 1.243, 1.173, 1.059,
         0.873, 0.705, 0.659),
        (-15.289, -1.679, -0.069, 0.406, 0.602, 0.698, 0.751, 0.782, 0.812, 0.823, 0.826, 0.815,
         0.771, 0.679, 0.592, 0.608),
        (-15.863, -2.832, -0.847, -0.251, 0.081, 0.23, 0.317, 0.371, 0.432, 0.463, 0.48, 0.499,
         0.495, 0.464, 0.436, 0.482),
        (-15.032, -3.18, -1.179, -0.504, -0.199, -0.036, 0.061, 0.123, 0.195, 0.233, 0.255, 0.285,
         0.298, 0.294, 0.289, 0.33),
        (-14.213, -3.254, -1.315, -0.648, -0.343, -0.178, -0.08, -0.016, 0.058, 0.098, 0.122,
         0.157, 0.176, 0.182, 0.183, 0.21),
        (-13.624, -3.248, -1.369, -0.717, -0.417, -0.255, -0.157, -0.094, -0.019, 0.021, 0.046,
         0.081, 0.103, 0.112, 0.115, 0.13)),
    "asb.liftingline": (
        (63.777, 7.227, 3.138, 1.942, 1.425, 1.152, 0.989, 0.883, 0.759, 0.692, 0.651, 0.598,
         0.58, 0.587, 0.617, 0.687),
        (18.072, 3.542, 1.665, 1.06, 0.788, 0.641, 0.552, 0.495, 0.427, 0.39, 0.369, 0.343, 0.338,
         0.352, 0.385, 0.474),
        (8.845, 2.059, 0.98, 0.616, 0.448, 0.358, 0.303, 0.267, 0.225, 0.203, 0.191, 0.178, 0.18,
         0.192, 0.219, 0.305),
        (5.833, 1.424, 0.663, 0.4, 0.279, 0.213, 0.173, 0.148, 0.118, 0.103, 0.095, 0.088, 0.091,
         0.101, 0.119, 0.169),
        (4.591, 1.13, 0.51, 0.294, 0.195, 0.141, 0.108, 0.088, 0.064, 0.052, 0.046, 0.041, 0.046,
         0.054, 0.065, 0.096),
        (4.008, 0.984, 0.433, 0.241, 0.152, 0.104, 0.075, 0.057, 0.036, 0.026, 0.021, 0.018,
         0.023, 0.03, 0.037, 0.054)),
    "asb.vlm": (
        (0.251, 0.109, 0.093, 0.087, 0.084, 0.082, 0.08, 0.079, 0.078, 0.077, 0.076, 0.075, 0.074,
         0.072, 0.07, 0.071),
        (0.124, 0.084, 0.075, 0.071, 0.069, 0.068, 0.067, 0.066, 0.065, 0.065, 0.064, 0.063,
         0.062, 0.061, 0.061, 0.061),
        (0.074, 0.058, 0.054, 0.052, 0.051, 0.05, 0.05, 0.049, 0.049, 0.049, 0.049, 0.049, 0.049,
         0.049, 0.048, 0.05),
        (0.045, 0.039, 0.037, 0.036, 0.035, 0.035, 0.034, 0.034, 0.034, 0.034, 0.034, 0.033,
         0.033, 0.033, 0.033, 0.035),
        (0.028, 0.025, 0.024, 0.024, 0.023, 0.023, 0.023, 0.023, 0.023, 0.023, 0.023, 0.022,
         0.022, 0.023, 0.023, 0.025),
        (0.018, 0.016, 0.016, 0.016, 0.015, 0.015, 0.015, 0.015, 0.015, 0.015, 0.015, 0.015,
         0.015, 0.015, 0.016, 0.017)),
}
#: The same surfaces' rolling (Cl) and yawing (Cn) moment errors, about the
#: study's moment reference (x = 0.25 m on the root chord, i.e. the surface's own moments; on an
#: aircraft the side-force error adds CY × arm to Cn, which the CY table covers), same grid and
#: rule (re-merged validation/reports/aero-r5-low-ar-study.json; Γ = 0 not judged: its reference
#: Cl ≈ −2e-4 is < 1 % of Cl at Γ 1° and not converged, 40 → 80 × 20 2 … 8 %). AeroBuildup's Cl
#: is +4 … +79 % and Cn −5 … +117 % (AR 64 … 2), LiftingLine's Cl +21 … +66 % at AR 2 and its
#: Cn down to −94 % at Γ 75° (AR 2); VLM ≤ 7.8 %.
VTAIL_ROLL_ERRORS: dict[str, tuple[tuple[float, ...], ...]] = {
    "asb.aerobuildup": (
        (0.544, 0.677, 0.726, 0.752, 0.767, 0.776, 0.782, 0.786, 0.789, 0.788, 0.784, 0.76,
         0.694, 0.555, 0.42, 0.388),
        (0.529, 0.546, 0.551, 0.554, 0.555, 0.556, 0.556, 0.555, 0.554, 0.552, 0.549, 0.535,
         0.499, 0.42, 0.342, 0.353),
        (0.449, 0.447, 0.446, 0.445, 0.444, 0.444, 0.443, 0.442, 0.44, 0.438, 0.436, 0.429,
         0.411, 0.371, 0.334, 0.371),
        (0.179, 0.177, 0.176, 0.175, 0.175, 0.174, 0.174, 0.174, 0.174, 0.173, 0.173, 0.172,
         0.169, 0.157, 0.142, 0.162),
        (0.091, 0.09, 0.089, 0.089, 0.089, 0.089, 0.089, 0.089, 0.089, 0.089, 0.089, 0.09,
         0.092, 0.089, 0.083, 0.092),
        (0.044, 0.044, 0.043, 0.043, 0.043, 0.043, 0.043, 0.044, 0.044, 0.044, 0.045, 0.047,
         0.051, 0.052, 0.05, 0.053)),
    "asb.liftingline": (
        (0.211, 0.326, 0.369, 0.393, 0.407, 0.418, 0.426, 0.433, 0.443, 0.452, 0.46, 0.481,
         0.509, 0.544, 0.586, 0.658),
        (0.204, 0.228, 0.237, 0.242, 0.245, 0.247, 0.249, 0.251, 0.255, 0.258, 0.262, 0.275,
         0.293, 0.318, 0.352, 0.433),
        (0.138, 0.138, 0.139, 0.139, 0.14, 0.141, 0.142, 0.143, 0.145, 0.148, 0.15, 0.158,
         0.17, 0.184, 0.207, 0.278),
        (0.037, 0.038, 0.039, 0.039, 0.04, 0.04, 0.041, 0.042, 0.043, 0.045, 0.048, 0.056,
         0.067, 0.079, 0.09, 0.122),
        (0.002, 0.003, 0.003, 0.003, 0.004, 0.004, 0.005, 0.006, 0.007, 0.009, 0.011, 0.018,
         0.029, 0.038, 0.044, 0.058),
        (-0.014, -0.014, -0.014, -0.013, -0.013, -0.012, -0.012, -0.011, -0.01, -0.008, -0.006,
         0.001, 0.011, 0.019, 0.023, 0.027)),
    "asb.vlm": (
        (0.063, 0.07, 0.073, 0.075, 0.075, 0.076, 0.077, 0.077, 0.077, 0.078, 0.078, 0.078,
         0.078, 0.078, 0.077, 0.074),
        (0.061, 0.064, 0.065, 0.065, 0.066, 0.066, 0.066, 0.066, 0.066, 0.066, 0.066, 0.067,
         0.067, 0.066, 0.066, 0.064),
        (0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054, 0.054,
         0.054, 0.054, 0.054, 0.053),
        (0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033, 0.033,
         0.033, 0.033, 0.034, 0.034),
        (0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021, 0.021,
         0.021, 0.021, 0.021, 0.022),
        (0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013, 0.013,
         0.013, 0.013, 0.014, 0.014)),
}
VTAIL_YAW_ERRORS: dict[str, tuple[tuple[float, ...], ...]] = {
    "asb.aerobuildup": (
        (0.926, 1.108, 1.155, 1.169, 1.17, 1.165, 1.156, 1.145, 1.118, 1.089, 1.058, 0.961,
         0.799, 0.576, 0.415, 0.413),
        (0.83, 0.888, 0.906, 0.914, 0.918, 0.919, 0.919, 0.918, 0.914, 0.908, 0.9, 0.868,
         0.793, 0.661, 0.549, 0.533),
        (0.744, 0.753, 0.756, 0.756, 0.756, 0.755, 0.754, 0.752, 0.749, 0.745, 0.74, 0.725,
         0.689, 0.612, 0.515, 0.424),
        (0.269, 0.269, 0.269, 0.269, 0.269, 0.269, 0.268, 0.268, 0.267, 0.266, 0.265, 0.261,
         0.25, 0.222, 0.187, 0.156),
        (0.123, 0.122, 0.121, 0.121, 0.121, 0.121, 0.12, 0.12, 0.12, 0.12, 0.119, 0.118, 0.113,
         0.098, 0.067, -0.006),
        (0.044, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043, 0.043,
         0.043, 0.036, 0.015, -0.046)),
    "asb.liftingline": (
        (-0.052, -0.076, -0.099, -0.121, -0.142, -0.162, -0.182, -0.2, -0.235, -0.268, -0.3,
         -0.386, -0.513, -0.682, -0.828, -0.937),
        (0.059, 0.053, 0.047, 0.041, 0.036, 0.03, 0.024, 0.019, 0.007, -0.005, -0.017, -0.056,
         -0.135, -0.301, -0.54, -0.82),
        (0.062, 0.061, 0.06, 0.059, 0.058, 0.056, 0.055, 0.054, 0.052, 0.049, 0.047, 0.038,
         0.017, -0.051, -0.218, -0.632),
        (0.002, 0.002, 0.003, 0.003, 0.003, 0.003, 0.004, 0.004, 0.004, 0.005, 0.006, 0.007,
         0.007, -0.003, -0.049, -0.268),
        (-0.027, -0.027, -0.027, -0.027, -0.026, -0.026, -0.026, -0.025, -0.024, -0.023,
         -0.022, -0.019, -0.015, -0.013, -0.023, -0.086),
        (-0.044, -0.043, -0.043, -0.043, -0.043, -0.042, -0.042, -0.042, -0.041, -0.04, -0.039,
         -0.035, -0.03, -0.026, -0.029, -0.037)),
    "asb.vlm": (
        (0.069, 0.067, 0.066, 0.064, 0.063, 0.061, 0.06, 0.059, 0.056, 0.054, 0.052, 0.045,
         0.037, 0.026, 0.018, 0.013),
        (0.066, 0.065, 0.065, 0.064, 0.063, 0.062, 0.062, 0.061, 0.06, 0.058, 0.057, 0.053,
         0.044, 0.03, 0.012, -0.002),
        (0.058, 0.058, 0.058, 0.058, 0.057, 0.057, 0.057, 0.057, 0.056, 0.056, 0.055, 0.053,
         0.05, 0.041, 0.024, -0.005),
        (0.038, 0.038, 0.038, 0.038, 0.038, 0.038, 0.037, 0.037, 0.037, 0.037, 0.037, 0.036,
         0.035, 0.032, 0.025, 0.005),
        (0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.025, 0.024,
         0.024, 0.023, 0.021, 0.012),
        (0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016, 0.016,
         0.016, 0.016, 0.015, 0.012)),
}
#: Channel tables of the V-surface flag (:func:`vtail_cy_flag`).
VTAIL_ERRORS = {"CY": VTAIL_CY_ERRORS, "Cl": VTAIL_ROLL_ERRORS, "Cn": VTAIL_YAW_ERRORS}
#: Dihedral [deg] at or below which a surface counts as flat (no V).
VTAIL_FLAT_DEG = 1e-6


def surface_metrics(w: Any) -> tuple[float, float, bool]:
    """(aspect ratio, |Γ| [deg], joined) of the lifting surface ``w`` stands for. ℓ = Σ y–z
    length of the leading-edge trace, S = Σ ℓᵢ (cᵢ + cᵢ₊₁)/2; a mirrored wing with gap / height
    < :data:`SURFACE_JOINED_GAP_REL` is one surface (span 2ℓ, area 2S: AR = 2ℓ²/S), any other
    wing or half is AR = ℓ²/S. Γ as in :func:`mirrored_pair_metrics` (also for unmirrored
    wings). An unmirrored wing whose trace crosses y = 0 (a surface entered
    tip to tip) is joined as well; its trace is already the whole span."""
    p = np.array([np.asarray(x.xyz_le, dtype=float) for x in w.xsecs])
    c = np.array([float(x.chord) for x in w.xsecs])
    seg = np.diff(p[:, 1:], axis=0)
    ell = np.linalg.norm(seg, axis=1)
    h = float(np.sum(ell))
    area = float(np.sum(ell * 0.5 * (c[1:] + c[:-1])))
    if h <= 0.0 or area <= 0.0:
        return math.inf, 0.0, False
    gamma = math.degrees(math.asin(min(1.0, float(np.sum(np.abs(seg[:, 1]))) / h)))
    mirrored = bool(w.symmetric) and mirrored_pair_metrics(w)[1] < SURFACE_JOINED_GAP_REL
    return (2.0 if mirrored else 1.0) * h * h / area, gamma, mirrored or _crosses_plane(w)


def _ordered_from_root(w: Any) -> list[Any]:
    """Sections of ``w`` from the end nearer y = 0."""
    xs = list(w.xsecs)
    y = [abs(float(np.asarray(x.xyz_le, dtype=float)[1])) for x in xs]
    return xs if y[0] <= y[-1] else xs[::-1]


def _mirror_halves(a: Any, b: Any) -> bool:
    """Unmirrored ``a`` and ``b`` are each other's mirror image (sections pairwise, to
    :data:`MIRROR_IMAGE_TOL_REL`) and meet at y = 0 (a surface entered as two halves)."""
    if a.symmetric or b.symmetric or len(a.xsecs) != len(b.xsecs):
        return False
    sa, sb = _ordered_from_root(a), _ordered_from_root(b)
    la = np.array([np.asarray(x.xyz_le, dtype=float) for x in sa])
    lb = np.array([np.asarray(x.xyz_le, dtype=float) for x in sb])
    size = max(float(np.ptp(la[:, 1:], axis=0).max()), max(float(x.chord) for x in sa))
    tol = MIRROR_IMAGE_TOL_REL * max(size, 1e-12)
    return (abs(float(la[0, 1])) <= tol and float(np.ptp(la[:, 1])) > tol
            and float(np.max(np.abs(la - lb * np.array([1.0, -1.0, 1.0])))) <= tol
            and all(abs(float(x.chord) - float(z.chord)) <= tol for x, z in zip(sa, sb, strict=True)))


def lifting_surfaces(ap: Any) -> list[Any]:
    """The wings of ``ap`` as the flags see them. Two unmirrored wings that are each
    other's mirror image and meet at y = 0 (:func:`_mirror_halves`) are one surface, entered
    tip to tip (an ``asb.Wing`` from the port tip to the starboard tip), so a V-surface is
    measured the same however it is entered: mirrored, tip to tip, or as two halves."""
    import aerosandbox as asb

    ws, out, used = list(ap.wings), [], set()
    for i, a in enumerate(ws):
        if i in used:
            continue
        j = next((j for j in range(i + 1, len(ws)) if j not in used and _mirror_halves(a, ws[j])),
                 None)
        if j is None:
            out.append(a)
            continue
        used.add(j)
        sa, sb = _ordered_from_root(a), _ordered_from_root(ws[j])
        port, star = (sa, sb) if float(np.asarray(sa[-1].xyz_le)[1]) < 0.0 else (sb, sa)
        out.append(asb.Wing(name=f"{a.name}+{ws[j].name}", symmetric=False, xsecs=[
            asb.WingXSec(xyz_le=x.xyz_le, chord=float(x.chord), twist=float(x.twist),
                         airfoil=x.airfoil) for x in [*port[::-1], *star[1:]]]))
    return out


def _yz_length(w: Any) -> float:
    """Σ y–z length of the leading-edge trace of ``w`` (one half if mirrored)."""
    p = np.array([np.asarray(x.xyz_le, dtype=float)[1:] for x in w.xsecs])
    return float(np.sum(np.linalg.norm(np.diff(p, axis=0), axis=1)))


def _chord_points(w: Any, i: int, mirror: bool = False) -> np.ndarray:
    """LE, ¼-, ½-chord and TE points of section ``i`` on the chord line (optionally mirrored)."""
    pts = np.array([np.asarray(w._compute_xyz_of_WingXSec(i, x_nondim=x, z_nondim=0),
                               dtype=float) for x in (0.0, 0.25, 0.5, 1.0)])
    if mirror:
        pts[:, 1] *= -1.0
    return pts


def _point_triangle_distance(p: np.ndarray, a: np.ndarray, b: np.ndarray,
                             c: np.ndarray) -> float:
    """Euclidean distance from ``p`` to the triangle abc (Ericson, Real-Time Collision
    Detection, 5.1.5)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = ab @ ap, ac @ ap
    if d1 <= 0 and d2 <= 0:
        return float(np.linalg.norm(ap))
    bp = p - b
    d3, d4 = ab @ bp, ac @ bp
    if d3 >= 0 and d4 <= d3:
        return float(np.linalg.norm(bp))
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return float(np.linalg.norm(p - (a + ab * d1 / (d1 - d3))))
    cp = p - c
    d5, d6 = ab @ cp, ac @ cp
    if d6 >= 0 and d5 <= d6:
        return float(np.linalg.norm(cp))
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return float(np.linalg.norm(p - (a + ac * d2 / (d2 - d6))))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        return float(np.linalg.norm(p - (b + (c - b) * (d4 - d3) / ((d4 - d3) + (d5 - d6)))))
    den = 1.0 / (va + vb + vc)
    return float(np.linalg.norm(p - (a + ab * vb * den + ac * vc * den)))


def _surface_distance(p: np.ndarray, w: Any) -> float:
    """Distance from ``p`` to the chord surface of ``w`` (and of its mirror image)."""
    best = math.inf
    for mirror in ((False, True) if w.symmetric else (False,)):
        secs = [_chord_points(w, i, mirror) for i in range(len(w.xsecs))]
        for s0, s1 in itertools.pairwise(secs):
            for tri in ((s0[0], s1[0], s1[3]), (s0[0], s1[3], s0[3])):
                best = min(best, _point_triangle_distance(p, *tri))
    return best


def root_meets_mirror(w: Any) -> bool:
    """The root of mirrored ``w`` touches its own mirror image: its quarter-chord point is within
    :data:`JUNCTION_TOL_CHORD` × its chord of y = 0 (a V-tail, a wing). The
    *joined* test of :func:`surface_metrics` (gap / height < 0.6, the aspect-ratio rule) is
    not this: twin fins 1.2 apart, 2.5 high, are one surface for their aspect ratio, but each
    fin's root is a free end, here on a tailplane (stations were missed: VLM CL 0.99 …
    1.22 at spanwise 20 … 160)."""
    p = _chord_points(w, 0)[1]
    return bool(w.symmetric) and abs(float(p[1])) <= JUNCTION_TOL_CHORD * float(w.xsecs[0].chord)


def surface_junctions(ap: Any, w: Any, others: list[Any] | None = None) -> list[tuple[str, Any]]:
    """Free ends of ``w`` lying on another surface (``others``, default ``ap.wings``):
    [("root" | "tip", other)]. An end is free unless it is the root of a mirrored wing that
    meets its mirror image (:func:`root_meets_mirror`); it lies on the other surface when its
    quarter- and half-chord points are within :data:`JUNCTION_TOL_CHORD` × its chord of that
    surface's chord surface."""
    out = []
    for end, i in (("root", 0), ("tip", len(w.xsecs) - 1)):
        if end == "root" and root_meets_mirror(w):
            continue
        pts = _chord_points(w, i)[1:3]
        tol = JUNCTION_TOL_CHORD * float(w.xsecs[i].chord)
        for o in (ap.wings if others is None else others):
            if o is w:
                continue
            if all(_surface_distance(q, o) <= tol for q in pts):
                out.append((end, o))
                break
    return out


def _interp_rows(rows, ar: float, q: float) -> float:
    """Table error: per aspect-ratio row linear in q (clamped), then linear in AR (clamped)."""
    ars = [r[0] for r in rows]
    vals = [float(np.interp(q, [x[0] for x in r[1]], [x[1] for x in r[1]])) for r in rows]
    return float(np.interp(ar, ars, vals))


def _rows_domain(rows, ar: float, q: float, what: str) -> list[str]:
    """Where (``ar``, ``q``) leaves the measured rows of a junction table (q range
    interpolated between the aspect-ratio rows)."""
    ars = [r[0] for r in rows]
    if not ars[0] <= ar <= ars[-1]:
        return [f"aspect ratio {ar:.2f} outside {ars[0]:g} … {ars[-1]:g}"]
    lo = float(np.interp(ar, ars, [r[1][0][0] for r in rows]))
    hi = float(np.interp(ar, ars, [r[1][-1][0] for r in rows]))
    if not lo * (1 - 1e-9) <= q <= hi * (1 + 1e-9):
        return [f"{what} {q:.2f} outside {lo:.2f} … {hi:.2f} at this aspect ratio"]
    return []


def _taper(w: Any) -> float:
    c = [float(x.chord) for x in w.xsecs]
    return min(c) / max(c)


def _trace_fraction(o: Any, p: np.ndarray) -> float:
    """Fraction (0 at the root … 1 at the tip) of the y–z length of ``o``'s leading-edge trace
    at the point nearest ``p``."""
    k, t, _ = _station_of(o, p)
    le = np.array([np.asarray(x.xyz_le, dtype=float)[1:] for x in o.xsecs])
    ell = np.linalg.norm(np.diff(le, axis=0), axis=1)
    total = float(np.sum(ell))
    return (float(np.sum(ell[:k])) + t * float(ell[k])) / total if total > 0 else 0.0


def _unquantified(issues: list[str]) -> str:
    return "error unquantified (outside measured domain: " + "; ".join(dict.fromkeys(issues)) + ")"


@dataclasses.dataclass
class _JunctionEstimate:
    value: float  # decision value: the table, interpolated and clamped
    how: str
    issues: list[str]  # empty inside the measured domain (only then is ``value`` printed)
    channel: str  # "CY" (fin) or "CL" (surface end-plated at its tip)
    exact: bool  # the table's own family: the flag threshold is 25 %, else 25 % − margin

    @property
    def threshold(self) -> float:
        return 0.25 if self.exact else 0.25 - JUNCTION_SHAPE_MARGIN


def _fin_junction(solver: str, w: Any, end: str, o: Any, ar: float, gamma: float
                  ) -> _JunctionEstimate:
    i = 0 if end == "root" else len(w.xsecs) - 1
    h = _yz_length(w)
    semispan = _yz_length(o) * (1.0 if o.symmetric else 0.5)
    q = semispan / h if h > 0 else math.inf
    rows = JUNCTION_ERRORS[solver][end]
    issues = _rows_domain(rows, ar, q, "plate semispan / height")
    p = _chord_points(w, i)[1]
    if abs(float(p[1])) > JUNCTION_TOL_CHORD * float(w.xsecs[i].chord):
        issues.append(f"not on the plate's plane of symmetry (y = {float(p[1]):.2f})")
    if gamma < JUNCTION_DOMAIN_FIN_GAMMA_MIN:
        issues.append(f"fin dihedral {gamma:.0f}° < {JUNCTION_DOMAIN_FIN_GAMMA_MIN:g}°")
    hg = surface_metrics(o)[1]
    if hg > DOMAIN_HOST_GAMMA_MAX:
        issues.append(f"plate dihedral {hg:.1f}° > {DOMAIN_HOST_GAMMA_MAX:g}°")
    if (lam := _taper(w)) < JUNCTION_DOMAIN_TAPER_MIN[solver] - 1e-9:
        issues.append(f"taper {lam:.2f} < {JUNCTION_DOMAIN_TAPER_MIN[solver]:g}")
    if (sw := max_quarter_chord_sweep_deg(w)) > JUNCTION_DOMAIN_SWEEP_DEG[(solver, end)]:
        issues.append(f"quarter-chord sweep {sw:.1f}° > {JUNCTION_DOMAIN_SWEEP_DEG[(solver, end)]:g}°")
    exact = not issues and lam >= 1.0 - 1e-9 and sw <= DOMAIN_SWEEP_MAX_DEG and gamma >= 90.0 - 1e-6
    return _JunctionEstimate(_interp_rows(rows, ar, q),
                             f"{end} on {o.name} (plate semispan / height {q:.2f})", issues, "CY",
                             exact)


def _tip_plate_junction(solver: str, w: Any, o: Any, ar: float, gamma: float
                        ) -> _JunctionEstimate:
    i = len(w.xsecs) - 1
    s = _yz_length(w) * (1.0 if w.symmetric else 0.5)
    q = _yz_length(o) / s if s > 0 else math.inf
    f = _trace_fraction(o, _chord_points(w, i)[1])
    kinds = [k for k, at in (("H", 0.5), ("U", 0.0)) if abs(f - at) <= TIP_PLATE_POSITION_TOL]
    issues = [] if kinds else [f"tip at {f:.2f} of the plate's height (measured: the middle, H, "
                               "or the root, U)"]
    tabs = TIP_PLATE_ERRORS[solver]
    vals = {k: _interp_rows(tabs[k], ar, q) for k in (kinds or ("H", "U"))}
    kind = max(vals, key=lambda k: abs(vals[k]))
    issues += _rows_domain(tabs[kind], ar, q, "plate height / surface semispan")
    if gamma > DOMAIN_HOST_GAMMA_MAX:
        issues.append(f"surface dihedral {gamma:.1f}° > {DOMAIN_HOST_GAMMA_MAX:g}°")
    if (lam := _taper(w)) < 1.0 - 1e-9:
        issues.append(f"taper {lam:.2f} (measured: 1)")
    if (sw := max_quarter_chord_sweep_deg(w)) > DOMAIN_SWEEP_MAX_DEG:
        issues.append(f"quarter-chord sweep {sw:.1f}° > {DOMAIN_SWEEP_MAX_DEG:g}°")
    if (pg := surface_metrics(o)[1]) < 90.0 - 1e-6:
        issues.append(f"plate dihedral {pg:.1f}° (measured: 90°)")
    tip = float(w.xsecs[i].chord)
    if any(abs(float(x.chord) / tip - 1.0) > TIP_PLATE_CHORD_TOL_REL for x in o.xsecs):
        issues.append("plate chord ≠ the surface's tip chord (measured: equal)")
    return _JunctionEstimate(vals[kind], f"tip end-plated by {o.name} ({kind}, plate height / "
                             f"semispan {q:.2f})", issues, "CL", not issues)


def _junction_estimate(solver: str, ap: Any, w: Any, surfs: list[Any] | None = None
                       ) -> _JunctionEstimate | None:
    """Largest-magnitude error estimate of ``w``'s junctions for ``solver``: a fin-like end on
    another surface (:data:`JUNCTION_ERRORS`, CY), or a flat surface's tip on a fin-like plate
    (:data:`TIP_PLATE_ERRORS`, CL)."""
    surfs = lifting_surfaces(ap) if surfs is None else surfs
    best = None
    ar, gamma, _ = surface_metrics(w)
    for end, o in surface_junctions(ap, w, surfs):
        if end == "tip" and gamma < 45.0 <= surface_metrics(o)[1]:
            e = _tip_plate_junction(solver, w, o, ar, gamma)
        else:
            e = _fin_junction(solver, w, end, o, ar, gamma)
        if best is None or abs(e.value) > abs(best.value):
            best = e
    return best


#: Quantities a surface's own force error reaches: a fin-like surface (|Γ| ≥ 60°) its side
#: force and the lateral moments, any other surface all six.
_LATERAL = ("CY", "Cl", "Cn")
_ALL6 = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


def _quantities(gammas: list[float]) -> tuple[str, ...]:
    return _LATERAL if all(g >= 60.0 for g in gammas) else _ALL6


def _table_range(rows, ar_lo: float, ar_hi: float) -> str:
    v = [e for a, pts in rows if ar_lo <= a <= ar_hi for _, e in pts]
    return f"{min(v) * 100:+.0f} … {max(v) * 100:+.0f} %"


def low_aspect_ratio_flag(ap: Any) -> ResultFlag | None:
    """Flag :data:`FLAG_LL_LOW_AR`: a lifting surface whose estimated LiftingLine error
    exceeds 25 %. Free surfaces: :data:`LL_LOW_AR_ERRORS` (AR < :data:`LL_LOW_AR_MAX`). An
    end-plated surface: :data:`JUNCTION_ERRORS` / :data:`TIP_PLATE_ERRORS`; outside their
    measured domain the free-surface value, which bounds every measured end-plated
    error, decides — unless the surface is swept beyond :data:`LL_SWEEP_LIMIT_DEG`, where
    :data:`FLAG_LL_SWEPT` already marks every coefficient unvalidated. Outside a measured domain
    the message gives no number."""
    hits, gammas = [], []
    surfs = lifting_surfaces(ap)
    xs, ys = zip(*LL_LOW_AR_ERRORS, strict=True)
    for w in surfs:
        ar, gamma, _ = surface_metrics(w)
        free = float(np.interp(ar, xs, ys))
        sweep = max_quarter_chord_sweep_deg(w)
        issues = [] if xs[0] <= ar <= xs[-1] else [
            f"aspect ratio {ar:.2f} outside {xs[0]:g} … {xs[-1]:g}"]
        if (lam := _taper(w)) < DOMAIN_TAPER_MIN - 1e-9:
            issues.append(f"taper {lam:.2f} < {DOMAIN_TAPER_MIN:g}")
        if sweep > DOMAIN_SWEEP_MAX_DEG:
            issues.append(f"quarter-chord sweep {sweep:.1f}° > {DOMAIN_SWEEP_MAX_DEG:g}°")
        j = _junction_estimate("asb.liftingline", ap, w, surfs)
        if j is None:
            e, how, threshold = free, "free surface", 0.25
        else:
            e, how, issues, threshold = j.value, f"end-plated: {j.how}", j.issues + issues, \
                j.threshold
            if j.issues and sweep <= LL_SWEEP_LIMIT_DEG:
                e = max(e, free)
                how += " (decided on the free-surface value, which bounds it)"
        if e > threshold:
            gammas.append(gamma)
            est = (f"estimated error {e * 100:+.0f} % of the surface's own force" if not issues
                   else _unquantified(issues))
            hits.append(f"{w.name} (aspect ratio {ar:.2f}, {how}: {est})")
    if not hits:
        return None
    return ResultFlag(
        FLAG_LL_LOW_AR,
        "asb.liftingline: surface(s) " + "; ".join(hits) + ". LiftingLine places one bound "
        "vortex per strip on the quarter-chord line, with no low-aspect-ratio correction, and "
        "over-predicts the normal force of low-aspect-ratio surfaces: against converged VLM the "
        f"error exceeds 25 % below aspect ratio {LL_LOW_AR_MAX:g} for a free surface (largest "
        "measured: +79 % at 0.5, +54 % at 1, +33 % at 2, +23 % at 3; fins, flat wings, 45° "
        "surfaces and twin fins differ by 3.2 … 6.0 pp at each aspect ratio 1 … 12, flat wings "
        "lowest; other families 3.4 … 16 pp) and below 1.1 … 1.3 for a fin end-plated at its "
        "root (validation/reports/aero-r5-low-ar-study.json, aero-r6-study.json; estimates interpolated from them, none "
        "outside the measured shapes). Use asb.vlm for such surfaces.",
        _quantities(gammas),
    )


def junction_flag(ap: Any) -> ResultFlag | None:
    """Flag :data:`FLAG_AB_JUNCTION`: a surface end-plated by another surface
    with an estimated AeroBuildup error beyond 25 % (:data:`JUNCTION_ERRORS` for a fin-like end,
    :data:`TIP_PLATE_ERRORS` for a flat surface's tip on a plate; the decision interpolates
    the table, clamped; outside its measured domain the message gives no number)."""
    hits, gammas = [], []
    surfs = lifting_surfaces(ap)
    for w in surfs:
        j = _junction_estimate("asb.aerobuildup", ap, w, surfs)
        if j is not None and abs(j.value) > j.threshold:
            ar, gamma, _ = surface_metrics(w)
            gammas.append(gamma)
            est = (f"estimated error {j.value * 100:+.0f} % of its {j.channel}" if not j.issues
                   else _unquantified(j.issues))
            hits.append(f"{w.name} (aspect ratio {ar:.2f}, {j.how}: {est})")
    if not hits:
        return None
    ab, tp = JUNCTION_ERRORS["asb.aerobuildup"], TIP_PLATE_ERRORS["asb.aerobuildup"]
    return ResultFlag(
        FLAG_AB_JUNCTION,
        "asb.aerobuildup: surface(s) " + "; ".join(hits) + " end on another surface, which "
        "acts as an end plate. AeroBuildup analyses every wing alone and misses it: against "
        f"converged VLM a fin's side force is {_table_range(ab['root'], 0.5, 3.0)} (root on a "
        f"tailplane, fin aspect ratio 0.5 … 3) and {_table_range(ab['tip'], 0.5, 3.0)} (T-tail), "
        f"more with a larger plate; a flat surface end-plated at its tips loses "
        f"{_table_range(tp['H'], 2.0, 8.0)} of its CL (H-tail, aspect ratio 2 … 8) and "
        f"{_table_range(tp['U'], 2.0, 8.0)} (U-tail) (the conventional() test "
        "aircraft: Γ 3° CY −31 %, Cn −35 %; validation/reports/aero-r5-low-ar-study.json, aero-r6-study.json; estimates "
        "interpolated from them, none outside the measured shapes). Use asb.vlm.",
        _quantities(gammas),
    )


def vtail_cy_cell(solver: str, ar: float, gamma: float, channel: str = "CY"
                  ) -> tuple[float, float, float]:
    """(interpolated, min, max) ``channel`` error (:data:`VTAIL_ERRORS`) at (``ar``,
    ``gamma``): bilinear in (log₂ AR, Γ), both clamped to the table; min / max over the cell's
    corners (the error changes sign and grows without bound towards Γ = 0, so the region test
    uses the corners, not the interpolated value)."""
    tab = np.asarray(VTAIL_ERRORS[channel][solver], dtype=float)
    xa = np.log2(np.asarray(VTAIL_AR))
    xg = np.asarray(VTAIL_GAMMA)
    a = float(np.clip(math.log2(max(ar, 1e-12)), xa[0], xa[-1]))
    g = float(np.clip(gamma, xg[0], xg[-1]))
    i = int(np.clip(np.searchsorted(xa, a) - 1, 0, len(xa) - 2))
    j = int(np.clip(np.searchsorted(xg, g) - 1, 0, len(xg) - 2))
    ta = (a - xa[i]) / (xa[i + 1] - xa[i])
    tg = (g - xg[j]) / (xg[j + 1] - xg[j])
    corners = tab[i:i + 2, j:j + 2]
    # A point on a grid line only touches the cells on that line.
    rows = [i] if ta == 0.0 else [i + 1] if ta == 1.0 else [i, i + 1]
    cols = [j] if tg == 0.0 else [j + 1] if tg == 1.0 else [j, j + 1]
    touched = tab[np.ix_(rows, cols)]
    v = ((1 - ta) * (1 - tg) * corners[0, 0] + ta * (1 - tg) * corners[1, 0]
         + (1 - ta) * tg * corners[0, 1] + ta * tg * corners[1, 1])
    return float(v), float(touched.min()), float(touched.max())


def vtail_cy_flag(ap: Any, solver: str) -> ResultFlag | None:
    """Flag :data:`FLAG_VTAIL_CY` of ``solver``: a joined V-surface (mirrored,
    entered tip to tip, or as two mirror-image halves: :func:`lifting_surfaces`) with
    0 < Γ < :data:`MIRROR_PAIR_DIHEDRAL_MIN` (above it the mirror-pair flag applies) whose CY, Cl or Cn
    error at some corner of its :data:`VTAIL_ERRORS` cell exceeds 25 %. The flag names the
    channels beyond 25 %; a CY error carries Cl and Cn with it (the side force acts at the
    surface's arm). Outside the measured domain (AR 2 … 64, Γ 1 … 75°, taper ≥ 0.5, unswept)
    the decision uses the clamped cell and the message gives no number."""
    hits, chans = [], set()
    for w in lifting_surfaces(ap):
        ar, gamma, joined = surface_metrics(w)
        if not (joined and VTAIL_FLAT_DEG < gamma < MIRROR_PAIR_DIHEDRAL_MIN[solver]):
            continue
        cells = {ch: vtail_cy_cell(solver, ar, gamma, ch) for ch in VTAIL_ERRORS}
        over = [ch for ch, (_, lo, hi) in cells.items() if max(abs(lo), abs(hi)) > 0.25]
        if not over:
            continue
        chans.update(over)
        issues = [] if VTAIL_AR[0] <= ar <= VTAIL_AR[-1] else [
            f"aspect ratio {ar:.1f} outside {VTAIL_AR[0]:g} … {VTAIL_AR[-1]:g}"]
        if not VTAIL_GAMMA[0] <= gamma <= VTAIL_GAMMA[-1]:
            issues.append(f"Γ {gamma:.2g}° outside {VTAIL_GAMMA[0]:g} … {VTAIL_GAMMA[-1]:g}°"
                          + (", where the error grows without bound as Γ → 0"
                             if gamma < VTAIL_GAMMA[0] and solver != "asb.vlm" else ""))
        if (lam := _taper(w)) < DOMAIN_TAPER_MIN - 1e-9:
            issues.append(f"taper {lam:.2f} < {DOMAIN_TAPER_MIN:g}")
        if (sw := max_quarter_chord_sweep_deg(w)) > DOMAIN_SWEEP_MAX_DEG:
            issues.append(f"quarter-chord sweep {sw:.1f}° > {DOMAIN_SWEEP_MAX_DEG:g}°")
        est = _unquantified(issues) if issues else "; ".join(
            f"estimated {ch} error {cells[ch][0] * 100:+.0f} % of the surface's own {ch}, "
            f"measured {cells[ch][1] * 100:+.0f} … {cells[ch][2] * 100:+.0f} % around it"
            for ch in over)
        hits.append(f"{w.name} (aspect ratio {ar:.1f}, Γ {gamma:.2g}°, {'/'.join(over)} beyond "
                    f"25 %: {est})")
    if not hits:
        return None
    why = {"asb.aerobuildup": "keeps a side force on a flat wing (VLM: none) and analyses each "
                              "half without its mirror image",
           "asb.liftingline": "keeps a side force on a flat wing (VLM: none) and over-predicts "
                              "the roll of a low-aspect-ratio surface",
           "asb.vlm": "under-resolves the small side force of a nearly flat V at the default "
                      "resolution"}[solver]
    affected = ("CY", "Cl", "Cn") if "CY" in chans else tuple(c for c in ("Cl", "Cn")
                                                                if c in chans)
    return ResultFlag(
        FLAG_VTAIL_CY[solver],
        f"{solver}: V-shaped surface(s) " + "; ".join(hits) + f". Affected: {', '.join(affected)}. "
        f"The surface's CY vanishes as Γ → 0 and {solver} {why}: against converged VLM its "
        "error in these channels exceeds 25 % in this (aspect ratio, Γ) region "
        "(validation/reports/aero-r5-low-ar-study.json; estimates interpolated from it, none outside the measured "
        "shapes). " + ("Use asb.vlm for such surfaces." if solver != "asb.vlm" else
                       "Refine the spanwise resolution and check convergence."),
        affected,
    )


#: AeroBuildup has no sweep term in the rolling moment. A swept wing at
#: Γ 0 gives Cl ≈ 0 at β 4° where VLM gives −0.0014 … −0.0054 (Λ¼ 15 … 30°: −99 … −114 %).
FLAG_AB_SWEPT_FLAT_ROLL = "asb.aerobuildup_swept_flat_roll"


def swept_flat_roll_flag(ap: Any) -> ResultFlag | None:
    """A lifting surface swept beyond :data:`DOMAIN_SWEEP_MAX_DEG` with |Γ| below the
    V tables' first row (:data:`VTAIL_GAMMA`, where :func:`vtail_cy_flag` takes over, so no gap)."""
    hits = [f"{w.name} (Λ¼ {max_quarter_chord_sweep_deg(w):.1f}°, Γ {g:.2g}°)"
            for w in lifting_surfaces(ap) if (g := surface_metrics(w)[1]) < VTAIL_GAMMA[0]
            and max_quarter_chord_sweep_deg(w) > DOMAIN_SWEEP_MAX_DEG]
    if not hits:
        return None
    return ResultFlag(
        FLAG_AB_SWEPT_FLAT_ROLL,
        "asb.aerobuildup: swept surface(s) at (near-)zero dihedral " + "; ".join(hits) + ". "
        "AeroBuildup has no sweep contribution to the rolling moment under sideslip "
        "(Cl ≈ 0 against VLM −0.0014 … −0.0054 at Λ¼ 15 … 30°, −99 … −114 %). "
        "Affected: Cl; error unquantified (not modelled). Use asb.vlm.",
        ("Cl",),
    )


# --------------------------------------------------------------------------------------------
# Stations at junctions (VortexLatticeMethod, LiftingLine)
# --------------------------------------------------------------------------------------------

#: A surface whose free end rests on another surface between that surface's stations (twin
#: fins rooted inboard on a tailplane, a pylon or fin on a wing) leaves its root trailing legs
#: running along +x *inside* the host's lattice plane, between two of the host's legs. Every
#: host collocation point of that chordwise row then sits at a spanwise distance |y_c − y_end|
#: from those legs, which changes erratically with the host's station spacing. The result
#: depends on the resolution with no trend: twin fins at y ±1.2 on a 2-semispan tailplane, VLM CL
#: 1.160 / 0.989 / 1.150 / 1.011 at spanwise 10 / 20 / 40 / 80, unflagged. A host station at
#: the end makes the end's legs coincide with the host's own edge legs, and no collocation point
#: lies near them: CL 1.0722 / 1.0549 / 1.0457 / 1.0414 / 1.0397 at 10 … 160 (chordwise 10,
#: validation/reports/aero-r6-study.json "conv"; fixed). For canonical models the adapter
#: inserts such a station (:func:`split_at_junctions`) for every free end resting on another
#: surface (fins, pylons, winglets mounted inboard: :func:`surface_junctions`); native
#: AeroSandbox input is solved as given and flagged :data:`FLAG_JUNCTION_OFF_STATION` when a
#: host lacks one.
FLAG_JUNCTION_OFF_STATION = {"asb.vlm": "asb.vlm_junction_off_station",
                             "asb.liftingline": "asb.liftingline_junction_off_station"}
#: An end within this fraction of the host's local chord of a host station counts as on it
#: (spanwise, in the host's y–z trace).
JUNCTION_STATION_TOL_CHORD = 1e-6


def junction_points(ap: Any) -> dict[int, list[np.ndarray]]:
    """``id(host wing)`` → quarter-chord points of the other surfaces' free ends that rest on it
    (:func:`surface_junctions`)."""
    out: dict[int, list[np.ndarray]] = {}
    for w in ap.wings:
        for end, host in surface_junctions(ap, w):
            i = 0 if end == "root" else len(w.xsecs) - 1
            out.setdefault(id(host), []).append(_chord_points(w, i)[1])
    return out


def _station_of(host: Any, p: np.ndarray) -> tuple[int, float, float]:
    """(segment k, fraction t along it, distance in chords to the nearest existing station) of
    the host LE-trace point (y–z, folded onto the starboard half if the host is mirrored)
    nearest ``p``."""
    q = np.array([abs(float(p[1])) if host.symmetric else float(p[1]), float(p[2])])
    le = np.array([np.asarray(x.xyz_le, dtype=float)[1:] for x in host.xsecs])
    best = (math.inf, 0, 0.0)
    for k in range(len(le) - 1):
        d = le[k + 1] - le[k]
        n2 = float(d @ d)
        t = 0.0 if n2 == 0.0 else float(np.clip((q - le[k]) @ d / n2, 0.0, 1.0))
        dist = float(np.linalg.norm(le[k] + t * d - q))
        if dist < best[0]:
            best = (dist, k, t)
    _, k, t = best
    length = float(np.linalg.norm(le[k + 1] - le[k]))
    chord = (1 - t) * float(host.xsecs[k].chord) + t * float(host.xsecs[k + 1].chord)
    gap = min(t, 1 - t) * length / max(chord, 1e-12)
    return k, t, gap


def stations_missing(ap: Any) -> list[str]:
    """Hosts (with the resting surfaces) lacking a station at a junction: '<host> (<end of>)'."""
    out = []
    for w in ap.wings:
        for end, host in surface_junctions(ap, w):
            i = 0 if end == "root" else len(w.xsecs) - 1
            if _station_of(host, _chord_points(w, i)[1])[2] > JUNCTION_STATION_TOL_CHORD:
                out.append(f"{host.name} ({end} of {w.name})")
    return out


def split_at_junctions(w: Any, panel_values: list[tuple[float, float]], points: list[np.ndarray],
                       ratio: int) -> tuple[Any, list[tuple[float, float]], list[int]]:
    """``w`` with a station at every junction point not already on a station, interpolated
    from the panel-frame sections as AeroSandbox's ``subdivide_sections`` does (LE, chord,
    twist linear; airfoils blended; the panel's control surfaces kept). Returns the wing, its
    panel values and the strips per panel: ``ratio`` split between the two parts in proportion
    to their lengths (at least 1 each), so the strip count stays AeroSandbox's."""
    import aerosandbox as asb

    xs, vals = list(w.xsecs), list(panel_values)
    ratios = [ratio] * (len(xs) - 1)
    cuts: dict[int, list[float]] = {}
    for p in points:
        k, t, gap = _station_of(w, p)
        if gap > JUNCTION_STATION_TOL_CHORD:
            cuts.setdefault(k, []).append(t)
    if not cuts:
        return w, vals, ratios
    nx, nv, nr = [], [], []
    for k in range(len(xs) - 1):
        ts = sorted(set(cuts.get(k, [])))
        a = asb.WingXSec(xyz_le=xs[k].xyz_le, chord=vals[k][1], twist=vals[k][0],
                         airfoil=xs[k].airfoil, control_surfaces=xs[k].control_surfaces)
        b = asb.WingXSec(xyz_le=xs[k + 1].xyz_le, chord=vals[k + 1][1], twist=vals[k + 1][0],
                         airfoil=xs[k + 1].airfoil)
        nx.append(xs[k])
        nv.append(vals[k])
        edges = [0.0, *ts, 1.0]
        for t in ts:
            sub = asb.Wing(xsecs=[a, b]).subdivide_sections(
                ratio=2, spacing_function=lambda *_, t=t: np.array([0.0, t, 1.0]))
            m = sub.xsecs[1]
            nx.append(asb.WingXSec(xyz_le=m.xyz_le, chord=float(m.chord), twist=float(m.twist),
                                   airfoil=m.airfoil, control_surfaces=xs[k].control_surfaces))
            nv.append((float(m.twist), float(m.chord)))
        nr.extend(max(1, round(ratios[k] * (e1 - e0))) for e0, e1 in itertools.pairwise(edges))
    nx.append(xs[-1])
    nv.append(vals[-1])
    return asb.Wing(name=w.name, symmetric=w.symmetric, xsecs=nx), nv, nr


def junction_station_flag(ap: Any, adapter_id: str) -> ResultFlag | None:
    """Flag for native AeroSandbox input: a host without a station at a junction."""
    bad = stations_missing(ap)
    if not bad:
        return None
    return ResultFlag(
        FLAG_JUNCTION_OFF_STATION[adapter_id],
        f"{adapter_id}: surface(s) rest on {bad} between that surface's stations. Their end "
        "trailing legs run inside the host's lattice between its own legs, next to its "
        "collocation points, and the result changes erratically with the resolution (e.g. "
        "twin fins on a tailplane, VLM CL 1.160 / 0.989 / 1.150 / 1.011 at "
        "spanwise 10 / 20 / 40 / 80). Canonical AeroForge models get a host station there; for "
        "AeroSandbox input, add a cross-section to the host at the junction.",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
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
            "so tail contributions to Cm_alpha and CL_alpha are not reduced by dε/dα; no end-"
            "plate effect of a tailplane on a fin (flag asb.aerobuildup_surface_junction); the "
            "side force of a shallow V-surface is unreliable (flag asb.aerobuildup_vtail_cy); "
            "no sweep term in the rolling moment of a flat swept wing (flag "
            "asb.aerobuildup_swept_flat_roll)",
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
            "flap effectiveness × lifting-line tail estimate (+32 %)",
            "wing-level MAC, taper, mean sweep and dihedral are taken from the first to the last "
            "cross-section (aero_buildup.py wing_aero): an unmirrored wing entered tip to tip "
            "is re-represented as a mirrored wing when its halves (and deflections) are exact "
            "mirror images; otherwise, if it is swept, tapered or has dihedral, the result is "
            "flagged unvalidated (asb.aerobuildup_unmirrored_wing_planform; CL "
            "+2.6 %, CD +3.8 % at 20.6° sweep, taper 0.4)",
            "every wing is analysed as a mirrored wing (or a single half), so a mirrored wing "
            "rooted on y = 0 with dihedral Γ and root twist θ keeps AeroSandbox's root section "
            "normal to the panel: each half's root wedge (about ¼ c_r² |sin θ| tan Γ) overlaps its "
            "image or leaves a gap against the geometry module's joint. Estimated relative to the "
            f"half area and flagged unvalidated above {AB_ROOT_SLIVER_REL:g} "
            f"({FLAG_AB_ROOT_SLIVER}; "
            "−2° V-tail at 35°: 0.51 %). Kink sections carry the geometry module's mitre "
            "section, which AeroBuildup reads per xsec",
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
        """Explicitly two-sided wings that are mirror images (deflections included) are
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

    def _geometry_flags(self, deflected: Any, case: AsbCase) -> list[ResultFlag]:
        out = []
        prepared = self._prepare_airplane(deflected)
        for f in (root_sliver_flag(prepared), mirrored_pair_flag(deflected, self.manifest.id),
                  vtail_cy_flag(prepared, self.manifest.id), junction_flag(prepared),
                  swept_flat_roll_flag(prepared)):
            if f is not None:
                out.append(f)
        bad = [w.name for w in deflected.wings
               if _crosses_plane(w) and not _is_straight(w) and as_mirrored_wing(w) is None]
        if not bad:
            return out
        return [*out, ResultFlag(
            FLAG_AB_CROSSING_WING,
            f"asb.aerobuildup: unmirrored wing(s) {bad} cross the plane of symmetry and are not "
            "swept-free, untapered and flat; AeroBuildup computes wing-level MAC, taper, mean "
            "sweep and dihedral from the first to the last cross-section (aero_buildup.py "
            "wing_aero), i.e. tip to tip, so the planform parameters of the halves are lost "
            "(20.6° sweep, taper 0.4 → CL +2.6 %, CD +3.8 %). The wing could not be "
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

#: LiftingLine on a swept bound vortex: no converged solution under spanwise refinement.
FLAG_LL_SWEPT = "asb.liftingline_swept_unconverged"
#: Largest quarter-chord sweep [deg] of any panel (|Δx| over the y–z length of the panel's
#: quarter-chord line, i.e. relative to the y–z plane, for any dihedral or cant) for which a
#: LiftingLine result is not flagged. From the convergence study
#: validation/scripts/aero_r3_ll_sweep_study.py (docs/modules/aero-adapters.md): the sweep-induced excess of the CL change from spanwise resolution 8 to 128
#: over the unswept wing's own change is ≤ 0.86 % of CL at 1.5° on the wings sampled there
#: (aspect ratio 3–10, taper 0.4–1), and up to 1.23 % at 2° (aspect ratio 3); it grows with
#: sweep. Under refinement: at 30° CL is still falling at 256; at
#: 1.5° the CL change 128 → 256 is −0.28 % (AR 6) / −0.18 % (AR 10) and 256 → 512 −0.07 % /
#: −0.06 %, i.e. decelerating (at 5°: −1.04 % then −0.61 %). The statement that it
#: grows without bound (∝ sin Λ · ln N) is a heuristic for large sweep, not a measurement.
LL_SWEEP_LIMIT_DEG = 1.5


def max_quarter_chord_sweep_deg(w: Any) -> float:
    """Largest |quarter-chord sweep| [deg] of a wing's panels, measured against the y–z length
    of each panel's quarter-chord line (AeroSandbox LiftingLine puts the bound vortex there)."""
    qc = [np.asarray(w._compute_xyz_of_WingXSec(i, x_nondim=0.25, z_nondim=0), dtype=float)
          for i in range(len(w.xsecs))]
    worst = 0.0
    for a, b in itertools.pairwise(qc):
        d = b - a
        worst = max(worst, math.degrees(math.atan2(abs(float(d[0])),
                                                   math.hypot(float(d[1]), float(d[2])))))
    return worst


def swept_lifting_line_flag(ap: Any) -> ResultFlag | None:
    """Any panel's quarter-chord sweep above :data:`LL_SWEEP_LIMIT_DEG`."""
    sw = {w.name: max_quarter_chord_sweep_deg(w) for w in ap.wings}
    bad = {k: v for k, v in sw.items() if v > LL_SWEEP_LIMIT_DEG}
    if not bad:
        return None
    worst = max(bad, key=bad.get)
    return ResultFlag(
        FLAG_LL_SWEPT,
        f"asb.liftingline: wing(s) {sorted(bad)} have quarter-chord sweep up to "
        f"{bad[worst]:.3g}° ({worst}) > {LL_SWEEP_LIMIT_DEG}°. AeroSandbox's LiftingLine places "
        "its collocation points on the bound vortex and its trailing legs along +x; on a swept "
        "bound vortex the legs of neighbouring strips induce a downwash that grows like "
        "sin Λ · ln(resolution), so the solution does not converge under spanwise refinement "
        "(30° sweep, AR 10: CL 0.2785 / 0.2613 / 0.2460 / 0.2394 at resolution 8 / 32 / 128 / "
        "256, VLM 0.304; docs/modules/aero-adapters.md). All coefficients are unvalidated; "
        "use asb.vlm (inviscid) or asb.aerobuildup for swept surfaces.",
        ("CL", "CD", "CY", "Cl", "Cm", "Cn"),
    )



class AsbLiftingLineAdapter(_VortexSolverInput, _AsbAdapterBase):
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
            "low-aspect-ratio effects are not resolved (normal force > +25 % below aspect ratio "
            "2.77 against converged VLM; flag asb.liftingline_low_aspect_ratio)",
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
            "downstream quarter-chord line (band from a convergence study of nine geometries "
            "to resolution 128) and "
            f"flagged unvalidated ({FLAG_COPLANAR_WAKE})",
            _VORTEX_MESH_LIMITATION,
            "no converged solution on swept surfaces: AeroSandbox collocates on the bound "
            "vortex with trailing legs along +x, so on a swept bound vortex the neighbouring "
            "legs induce a downwash growing like sin Λ · ln(resolution) (30° sweep, AR 10: CL "
            "0.2785 / 0.2613 / 0.2460 / 0.2394 at resolution 8 / 32 / 128 / 256 vs VLM 0.304). "
            f"Validity: quarter-chord sweep ≤ {LL_SWEEP_LIMIT_DEG}° on every panel (sweep-induced "
            "resolution drift 8 → 128 ≤ 0.86 % of CL, AR 3–10); beyond, results are flagged "
            f"unvalidated ({FLAG_LL_SWEPT}). Upstream behaviour, not changed by the adapter",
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

    def _geometry_flags(self, deflected: Any, case: AsbCase) -> list[ResultFlag]:
        out = [swept_lifting_line_flag(deflected), mirrored_pair_flag(deflected, self.manifest.id),
               vtail_cy_flag(deflected, self.manifest.id), low_aspect_ratio_flag(deflected)]
        if case.translation_version is None:
            out.append(mirrored_root_flag(deflected, self.manifest.id))
            out.append(junction_station_flag(deflected, self.manifest.id))
        else:  # unfolded tip to tip
            out.append(root_moved_flag(deflected, self.manifest.id))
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
