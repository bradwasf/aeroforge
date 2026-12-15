"""NeuralFoil 2-D airfoil polar adapter (through AeroSandbox's ``Airfoil.get_aero_from_neuralfoil``).

NeuralFoil is a physics-informed neural-network surrogate trained on XFoil runs (Sharpe &
Hansman, arXiv:2503.16323). Its core network has no Mach input; AeroSandbox's wrapper adds a
Laitone-type compressibility correction, a critical-Mach fit, control-surface effective-alpha
fits and a post-stall blend. AeroForge calls the wrapper so that Mach and flap deflection are
available, and reports which parts are surrogate vs. empirical in the module doc.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from aeroforge.solvers.aero._asb import (
    ADAPTER_VERSION,
    dependency_versions,
    detect_package,
    implementation_fingerprint,
)
from aeroforge.solvers.aero.asb3d import NF_RE_RANGE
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
    check_settings_keys,
)
from aeroforge.solvers.execution import ExecutionContext

DEG = math.pi / 180.0
MODEL_SIZES = ("xxsmall", "xsmall", "small", "medium", "large", "xlarge", "xxlarge", "xxxlarge")

#: Policy threshold below which a per-point warning is attached. NeuralFoil documents
#: ``analysis_confidence`` only qualitatively (1 = high, 0 = low); 0.5 is an AeroForge choice.
DEFAULT_CONFIDENCE_WARN = 0.5
#: Flag on ``cm`` of every run with a flap deflection: AeroSandbox's flap model is an
#: effective-alpha shift, so the flap's own section pitching-moment increment is absent.
FLAG_FLAP_MOMENT = "neuralfoil.flap_section_moment_missing"
#: Flag on the points where AeroSandbox's empirical post-stall blend
#: (``include_360_deg_effects``) changes cl, cd or cm by more than 3 × NeuralFoil's published
#: test-set MAE against XFoil (cl 0.013, ln cd 0.024, cm 0.002, model xlarge).
FLAG_POST_STALL_BLEND = "neuralfoil.post_stall_blend"
BLEND_TOL = {"cl": 3 * 0.013, "cd_ln": 3 * 0.024, "cm": 3 * 0.002}
#: Flags on runs or outputs outside the regime compared with XFOIL and NASA TM-4074.
FLAG_OUTSIDE_REGIME = "neuralfoil.outside_benchmark_regime"
FLAG_NOT_BENCHMARKED = "neuralfoil.quantity_not_benchmarked"
FLAG_ALPHA_OUTSIDE = "neuralfoil.alpha_outside_benchmarked_range"

#: Predicted outputs (``analysis_confidence`` is NeuralFoil's self-assessment, not a prediction).
PREDICTED = ("cl", "cd", "cm", "top_xtr", "bot_xtr", "cpmin", "mach_crit", "mach_dd")
#: Outputs never compared with a reference.
NOT_BENCHMARKED = ("top_xtr", "bot_xtr", "cpmin", "mach_crit", "mach_dd")
#: Settings of the compared runs; a run that differs in any of them is outside the regime.
BENCHMARK_SETTINGS = {"n_crit": 9.0, "xtr_upper": 1.0, "xtr_lower": 1.0, "model_size": "xlarge",
                      "flap_deflection": 0.0}
#: Compared Reynolds-number range and Mach number.
BENCHMARK_RE = (5.0e5, 6.0e6)
BENCHMARK_MACH = 0.0
#: Compared NACA 4-digit sections: max camber [% c], camber position [tenths of c], thickness [% c].
BENCHMARK_NACA = {"camber": (0, 6), "position": (0, 4), "thickness": (6, 18)}
#: Compared angle-of-attack range [deg] (lift-slope, zero-lift-angle and mean-cm fit range).
BENCHMARK_ALPHA_DEG = (-2.0, 4.0)


def post_stall_blend_flag(aero: Mapping[str, Any], shape: tuple[int, ...]) -> ResultFlag | None:
    """``unvalidated`` flag naming cl/cd/cm where the post-stall blend moved them beyond
    :data:`BLEND_TOL` (``None`` without the blend or where it changes nothing beyond it)."""
    raw = aero.get("_without_360")
    if raw is None:
        return None

    def pair(k: str) -> tuple[np.ndarray, np.ndarray]:
        return (np.broadcast_to(np.asarray(aero[k], float), shape),
                np.broadcast_to(np.asarray(raw[k], float), shape))

    (cl, cl0), (cd, cd0), (cm, cm0) = pair("CL"), pair("CD"), pair("CM")
    with np.errstate(divide="ignore", invalid="ignore"):
        moved = {"cl": np.abs(cl - cl0) > BLEND_TOL["cl"],
                 "cd": np.abs(np.log(cd / cd0)) > BLEND_TOL["cd_ln"],
                 "cm": np.abs(cm - cm0) > BLEND_TOL["cm"]}
    qs = tuple(k for k, m in moved.items() if np.any(m))
    if not qs:
        return None
    pts = moved["cl"] | moved["cd"] | moved["cm"]
    alpha = np.broadcast_to(np.asarray(aero["_alpha_deg"], float), shape)[pts]
    return ResultFlag(
        FLAG_POST_STALL_BLEND,
        f"neuralfoil: at α = {', '.join(f'{v:g}' for v in alpha)}° AeroSandbox's empirical "
        "post-stall blend (include_360_deg_effects) changes the NeuralFoil result by more than "
        "3 × its published error against XFoil; the blended values there are not those of the "
        "XFoil surrogate",
        qs)


def _naca_outside(naca: str | None) -> str | None:
    if naca is None:
        return "airfoil given as coordinates (compared: NACA 4-digit designations)"
    m, p, t = int(naca[0]), int(naca[1]), int(naca[2:])
    for name, v in (("camber", m), ("position", p), ("thickness", t)):
        lo, hi = BENCHMARK_NACA[name]
        if not lo <= v <= hi:
            return (f"NACA {naca}: {name} digit(s) {v} outside the compared {lo}–{hi} "
                    "(compared: NACA 00tt and m4tt, m ≤ 6, tt 06–18)")
    if m and p != 4:
        return f"NACA {naca}: camber position {p}/10 (compared: 4/10)"
    return None


def regime_flags(case: PolarCase) -> list[ResultFlag]:
    """Flags for the parts of a run outside the regime compared with XFOIL and NASA TM-4074.

    Outside the compared settings, airfoils, Reynolds-number range or Mach number every predicted
    output is ``unvalidated``; inside, the never-compared outputs are, and so are cl, cd and cm
    at α outside :data:`BENCHMARK_ALPHA_DEG`.
    """
    why = []
    have = {"n_crit": case.n_crit, "xtr_upper": case.xtr_upper, "xtr_lower": case.xtr_lower,
            "model_size": case.model_size, "flap_deflection": case.flap_deflection}
    for k, want in BENCHMARK_SETTINGS.items():
        if have[k] != want:
            why.append(f"{k} = {have[k]!r} (compared: {want!r})")
    if (r := _naca_outside(case.naca)) is not None:
        why.append(r)
    lo, hi = BENCHMARK_RE
    out_re = case.reynolds[(case.reynolds < lo) | (case.reynolds > hi)]
    if out_re.size:
        why.append(f"Re = {', '.join(f'{v:.3g}' for v in np.unique(out_re))} outside the "
                   f"compared {lo:.3g}–{hi:.3g}")
    out_m = case.mach[case.mach != BENCHMARK_MACH]
    if out_m.size:
        why.append(f"M = {', '.join(f'{v:g}' for v in np.unique(out_m))} (compared: "
                   f"M {BENCHMARK_MACH:g}; compressibility is an AeroSandbox correction)")
    if why:
        return [ResultFlag(
            FLAG_OUTSIDE_REGIME,
            f"neuralfoil: result outside the regime compared with XFOIL ({'; '.join(why)}); "
            "error unknown",
            PREDICTED)]
    flags = [ResultFlag(
        FLAG_NOT_BENCHMARKED,
        "neuralfoil: transition locations, cpmin, mach_crit and mach_dd have not been compared "
        "with a reference; error unknown",
        NOT_BENCHMARKED)]
    a_lo, a_hi = BENCHMARK_ALPHA_DEG
    a = np.degrees(case.alpha)
    out_a = a[(a < a_lo - 1e-9) | (a > a_hi + 1e-9)]
    if out_a.size:
        flags.append(ResultFlag(
            FLAG_ALPHA_OUTSIDE,
            f"neuralfoil: cl, cd, cm at α = {', '.join(f'{v:g}' for v in out_a)}° lie outside "
            f"the compared range [{a_lo:g}°, {a_hi:g}°] (cd was compared at cl 0.2, 0.4, 0.6)",
            ("cl", "cd", "cm")))
    return flags


@dataclass
class PolarCase:
    """Translated NeuralFoil input. Arrays broadcast together; angles in radians."""

    airfoil: Any  # aerosandbox.Airfoil
    airfoil_label: str
    alpha: np.ndarray
    reynolds: np.ndarray
    mach: np.ndarray
    n_crit: float = 9.0
    xtr_upper: float = 1.0
    xtr_lower: float = 1.0
    flap_deflection: float = 0.0  # rad, TE down positive
    flap_hinge_x_over_c: float = 0.75
    model_size: str = "xlarge"
    include_360_deg_effects: bool = True
    confidence_warn: float = DEFAULT_CONFIDENCE_WARN
    naca: str | None = None  # 4-digit designation when given as one
    extras: dict[str, Any] = field(default_factory=dict)


class NeuralFoilAdapter:
    """2-D polars: cl, cd, cm(c/4) vs α, Re, Mach for NACA 4-digit designations or coordinates."""

    manifest = Manifest(
        id="neuralfoil",
        name="NeuralFoil (via AeroSandbox Airfoil wrapper)",
        licence="MIT (neuralfoil and aerosandbox package metadata)",
        analysis_types=("airfoil_polar",),
        inputs=(
            Quantity("airfoil", "-", "{'naca': '2412'} or {'coordinates': (N,2) Selig order, x/c}"),
            Quantity("alpha", "rad", "angle of attack (array)"),
            Quantity("reynolds", "1", "chord Reynolds number (scalar or array)"),
            Quantity("mach", "1", "freestream Mach (scalar or array)"),
            Quantity("n_crit", "1", "e^N transition amplification factor"),
            Quantity("xtr_upper, xtr_lower", "1", "forced transition x/c (1 = free)"),
            Quantity("flap_deflection", "rad", "TE flap, TE down positive (AeroSandbox fit)"),
        ),
        outputs=(
            Quantity("cl", "1", "section lift coefficient"),
            Quantity("cd", "1", "section drag coefficient (viscous, XFoil-surrogate)"),
            Quantity("cm", "1", "section pitching moment about the quarter chord, nose-up +"),
            Quantity("analysis_confidence", "1", "NeuralFoil self-assessed confidence in [0, 1]"),
            Quantity("top_xtr", "1", "upper-surface transition x/c"),
            Quantity("bot_xtr", "1", "lower-surface transition x/c"),
            Quantity("mach_crit", "1", "critical Mach estimate (AeroSandbox Laitone-based fit)"),
            Quantity("mach_dd", "1", "drag-divergence Mach estimate (AeroSandbox)"),
            Quantity("cpmin", "1", "minimum pressure coefficient (compressible)"),
        ),
        conventions="α positive nose-up; cm about c/4 positive nose-up; chord-normalised x/c",
        valid_domain=(
            DomainBound("alpha", -20 * DEG, 20 * DEG, "rad",
                        "AeroSandbox blends to an empirical post-stall model near and beyond "
                        "stall, also inside this range (points it moves are flagged "
                        f"{FLAG_POST_STALL_BLEND})"),
            DomainBound("reynolds", NF_RE_RANGE[0], NF_RE_RANGE[1], "1",
                        "±2σ of NeuralFoil's training inputs in ln Re (shipped npz)"),
            DomainBound("mach", 0.0, 0.3, "1",
                        "AeroForge-verified range; NeuralFoil core is incompressible and "
                        "AeroSandbox adds an empirical correction above"),
        ),
        fidelity=Fidelity.SURROGATE,
        cost_class=CostClass.TRIVIAL,
        validation_status=ValidationStatus.NUMERICALLY_VERIFIED,
        known_limitations=(
            "surrogate of XFoil, not a flow solver: accuracy relative to XFoil is the package's "
            "published test-set MAE (README table), and XFoil's own limits (attached subsonic "
            "flow) apply",
            "airfoil is refit to 8+8 CST (Kulfan) weights before evaluation; fine geometric "
            "detail beyond that parameterisation is lost",
            "no Mach input in the neural network; compressibility via AeroSandbox fits",
            "flap via AeroSandbox effective-alpha and drag-multiplier fits (not a geometric flap): "
            "the flap's own nose-down cm increment is NOT modelled (measured Δcm = +0.0007 vs "
            "thin-airfoil −0.057 for 5° on a 25 % flap, NACA 0012, Re 3e6); flagged "
            f"({FLAG_FLAP_MOMENT})",
            "AeroSandbox's post-stall blend (include_360_deg_effects, default on) acts from "
            "about 14° on NACA 0012 at Re 8.9e6 and can reverse the sign of cm there; points "
            "where it moves cl, cd or cm by more than 3 × the published MAE are flagged "
            f"({FLAG_POST_STALL_BLEND})",
            "compared with XFOIL only at Mach 0, Re 5e5–6e6, NACA 4-digit sections (camber "
            "0–6 % at 0.4c, thickness 6–18 %), N_crit 9, free transition, model xlarge, no flap, "
            f"α −2…4°; other runs and outputs are flagged ({FLAG_OUTSIDE_REGIME}, "
            f"{FLAG_NOT_BENCHMARKED}, {FLAG_ALPHA_OUTSIDE})",
        ),
        homepage="https://github.com/peterdsharpe/NeuralFoil",
        version_source="importlib.metadata('neuralfoil')",
    )

    def detect(self) -> Availability:
        nf = detect_package("neuralfoil", "neuralfoil")
        if not nf.available:
            return nf
        asb = detect_package("aerosandbox", "aerosandbox")
        if not asb.available:
            return Availability(False, reason="AeroSandbox (needed for the wrapper) " + asb.reason)
        return Availability(True, version=nf.version, location=nf.location)

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> PolarCase:
        """``model_view``: ``{'naca': 'NNNN'}`` or ``{'coordinates': array (N, 2)}``.

        Settings: ``alpha`` [rad] (required), ``reynolds`` (required), ``mach`` (default 0),
        ``n_crit``, ``xtr_upper``, ``xtr_lower``, ``flap_deflection`` [rad],
        ``flap_hinge_x_over_c``, ``model_size``, ``include_360_deg_effects``, ``confidence_warn``.
        """
        check_settings_keys(self.manifest.id, settings, (
            "alpha", "reynolds", "mach", "n_crit", "xtr_upper", "xtr_lower", "model_size",
            "flap_deflection", "flap_hinge_x_over_c", "include_360_deg_effects", "confidence_warn",
        ))
        import aerosandbox as asb

        if not isinstance(model_view, Mapping):
            raise SolverInputError("airfoil spec must be a mapping with 'naca' or 'coordinates'")
        if "naca" in model_view:
            des = str(model_view["naca"]).strip().upper().removeprefix("NACA").strip()
            if not (len(des) == 4 and des.isdigit()):
                raise SolverInputError(f"only NACA 4-digit designations supported, got {des!r}")
            af = asb.Airfoil(f"naca{des}")
            label = f"NACA {des}"
            naca = des
        elif "coordinates" in model_view:
            xy = np.asarray(model_view["coordinates"], dtype=float)
            if xy.ndim != 2 or xy.shape[1] != 2 or xy.shape[0] < 10:
                raise SolverInputError("coordinates must be an (N≥10, 2) array")
            if not np.all(np.isfinite(xy)):
                raise SolverInputError("coordinates contain non-finite values")
            label = str(model_view.get("name", "coordinates"))
            naca = None
            af = asb.Airfoil(name=label, coordinates=xy)
        else:
            raise SolverInputError("airfoil spec needs 'naca' or 'coordinates'")
        if "alpha" not in settings or "reynolds" not in settings:
            raise SolverInputError("settings need 'alpha' [rad] and 'reynolds'")
        alpha = np.atleast_1d(np.asarray(settings["alpha"], dtype=float))
        re = np.atleast_1d(np.asarray(settings["reynolds"], dtype=float))
        mach = np.atleast_1d(np.asarray(settings.get("mach", 0.0), dtype=float))
        try:
            alpha, re, mach = np.broadcast_arrays(alpha, re, mach)
        except ValueError as e:
            raise SolverInputError(f"alpha/reynolds/mach do not broadcast: {e}") from e
        if np.any(re <= 0) or np.any(mach < 0) or not np.all(np.isfinite(alpha)):
            raise SolverInputError("need reynolds > 0, mach ≥ 0, finite alpha")
        size = str(settings.get("model_size", "xlarge"))
        if size not in MODEL_SIZES:
            raise SolverInputError(f"model_size must be one of {MODEL_SIZES}")
        return PolarCase(
            airfoil=af,
            airfoil_label=label,
            alpha=np.array(alpha),
            reynolds=np.array(re),
            mach=np.array(mach),
            n_crit=float(settings.get("n_crit", 9.0)),
            xtr_upper=float(settings.get("xtr_upper", 1.0)),
            xtr_lower=float(settings.get("xtr_lower", 1.0)),
            flap_deflection=float(settings.get("flap_deflection", 0.0)),
            flap_hinge_x_over_c=float(settings.get("flap_hinge_x_over_c", 0.75)),
            model_size=size,
            include_360_deg_effects=bool(settings.get("include_360_deg_effects", True)),
            confidence_warn=float(settings.get("confidence_warn", DEFAULT_CONFIDENCE_WARN)),
            naca=naca,
        )

    def run(self, case: PolarCase, ctx: ExecutionContext) -> RawOutput:
        import aerosandbox as asb

        ctx.check_deadline()
        t0 = time.perf_counter()
        cs = None
        if case.flap_deflection != 0.0:
            # AeroSandbox ControlSurface.deflection is degrees, "downwards-positive" = TE down,
            # which is the AeroForge flap sign; only the unit changes.
            cs = [asb.ControlSurface(name="flap", symmetric=True,
                                     deflection=math.degrees(case.flap_deflection),
                                     hinge_point=case.flap_hinge_x_over_c)]
        def evaluate(include_360: bool) -> dict[str, Any]:
            return dict(case.airfoil.get_aero_from_neuralfoil(
                alpha=np.degrees(case.alpha),
                Re=case.reynolds,
                mach=case.mach,
                n_crit=case.n_crit,
                xtr_upper=case.xtr_upper,
                xtr_lower=case.xtr_lower,
                model_size=case.model_size,
                control_surfaces=cs,
                include_360_deg_effects=include_360,
            ))

        aero = evaluate(case.include_360_deg_effects)
        if case.include_360_deg_effects:
            # the same evaluation without AeroSandbox's post-stall blend, to flag the points the
            # blend changes (normalize)
            aero["_without_360"] = evaluate(False)
            aero["_alpha_deg"] = np.degrees(case.alpha)
        return RawOutput(payload=aero, wall_time_s=time.perf_counter() - t0)

    def normalize(self, raw: RawOutput, case: PolarCase) -> AnalysisOutput:
        a = raw.payload
        n = case.alpha.shape

        def arr(k: str) -> np.ndarray:
            return np.broadcast_to(np.asarray(a[k], dtype=float), n).copy()

        vals = {
            "alpha": case.alpha,
            "reynolds": case.reynolds,
            "mach": case.mach,
            "cl": arr("CL"),
            "cd": arr("CD"),
            "cm": arr("CM"),
            "analysis_confidence": arr("analysis_confidence"),
            "top_xtr": arr("Top_Xtr"),
            "bot_xtr": arr("Bot_Xtr"),
            "mach_crit": arr("mach_crit"),
            "mach_dd": arr("mach_dd"),
            "cpmin": arr("Cpmin"),
        }
        units = {k: "1" for k in vals}
        units["alpha"] = "rad"
        warnings: list[str] = []
        low = vals["analysis_confidence"] < case.confidence_warn
        if np.any(low):
            warnings.append(
                f"{int(low.sum())} of {low.size} points have analysis_confidence < "
                f"{case.confidence_warn} (min {vals['analysis_confidence'].min():.3f})"
            )
        sup = case.mach > vals["mach_crit"]
        if np.any(sup):
            warnings.append(f"{int(sup.sum())} points exceed the estimated critical Mach number")
        flags: list[ResultFlag] = regime_flags(case)
        blend = post_stall_blend_flag(a, n)
        if blend is not None:
            flags.append(blend)
        if case.flap_deflection != 0.0:
            warnings.append("flap modelled by AeroSandbox effective-alpha/drag fits, not geometry")
            flags.append(ResultFlag(
                FLAG_FLAP_MOMENT,
                "neuralfoil: AeroSandbox models the flap as an angle-of-attack shift and omits "
                "the flap's section pitching-moment increment; for a TE-down flap cm about c/4 "
                "then lacks the nose-down increment",
                ("cm",)))
        return AnalysisOutput(
            adapter_id=self.manifest.id,
            solver_version=self.detect().version,
            analysis_type="airfoil_polar",
            values=vals,
            units=units,
            wall_time_s=raw.wall_time_s,
            warnings=warnings,
            flags=flags,
            domain_warnings=check_domain(
                self.manifest.valid_domain,
                {"alpha": case.alpha, "reynolds": case.reynolds, "mach": case.mach},
            ),
            settings={"airfoil": case.airfoil_label, "model_size": case.model_size,
                      "n_crit": case.n_crit, "xtr_upper": case.xtr_upper,
                      "xtr_lower": case.xtr_lower, "flap_deflection_rad": case.flap_deflection,
                      "include_360_deg_effects": case.include_360_deg_effects,
                      # the NeuralFoil distribution (version and installed files,
                      # weights included) is part of the fingerprint
                      "adapter_version": ADAPTER_VERSION,
                      "implementation": implementation_fingerprint(self),
                      "dependencies": dependency_versions()},
        )
