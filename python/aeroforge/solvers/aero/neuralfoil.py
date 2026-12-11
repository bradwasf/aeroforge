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
    SolverInputError,
    ValidationStatus,
    check_domain,
)
from aeroforge.solvers.execution import ExecutionContext

DEG = math.pi / 180.0
MODEL_SIZES = ("xxsmall", "xsmall", "small", "medium", "large", "xlarge", "xxlarge", "xxxlarge")

#: Policy threshold below which a per-point warning is attached. NeuralFoil documents
#: ``analysis_confidence`` only qualitatively (1 = high, 0 = low); 0.5 is an AeroForge choice.
DEFAULT_CONFIDENCE_WARN = 0.5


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
                        "beyond ≈±20° AeroSandbox blends to an empirical post-stall model"),
            DomainBound("reynolds", NF_RE_RANGE[0], NF_RE_RANGE[1], "1",
                        "±2σ of NeuralFoil's training inputs in ln Re (shipped npz)"),
            DomainBound("mach", 0.0, 0.3, "1",
                        "AeroForge-verified range; NeuralFoil core is incompressible and "
                        "AeroSandbox adds an empirical correction above"),
        ),
        fidelity=Fidelity.SURROGATE,
        cost_class=CostClass.TRIVIAL,
        validation_status=ValidationStatus.IMPLEMENTED,
        known_limitations=(
            "surrogate of XFoil, not a flow solver: accuracy relative to XFoil is the package's "
            "published test-set MAE (README table), and XFoil's own limits (attached subsonic "
            "flow) apply",
            "airfoil is refit to 8+8 CST (Kulfan) weights before evaluation; fine geometric "
            "detail beyond that parameterisation is lost",
            "no Mach input in the neural network; compressibility via AeroSandbox fits",
            "flap via AeroSandbox effective-alpha and drag-multiplier fits (not a geometric flap): "
            "the flap's own nose-down cm increment is NOT modelled (measured Δcm = +0.0007 vs "
            "thin-airfoil −0.057 for 5° on a 25 % flap, NACA 0012, Re 3e6)",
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
        import aerosandbox as asb

        if not isinstance(model_view, Mapping):
            raise SolverInputError("airfoil spec must be a mapping with 'naca' or 'coordinates'")
        if "naca" in model_view:
            des = str(model_view["naca"]).strip().upper().removeprefix("NACA").strip()
            if not (len(des) == 4 and des.isdigit()):
                raise SolverInputError(f"only NACA 4-digit designations supported, got {des!r}")
            af = asb.Airfoil(f"naca{des}")
            label = f"NACA {des}"
        elif "coordinates" in model_view:
            xy = np.asarray(model_view["coordinates"], dtype=float)
            if xy.ndim != 2 or xy.shape[1] != 2 or xy.shape[0] < 10:
                raise SolverInputError("coordinates must be an (N≥10, 2) array")
            if not np.all(np.isfinite(xy)):
                raise SolverInputError("coordinates contain non-finite values")
            label = str(model_view.get("name", "coordinates"))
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
        aero = case.airfoil.get_aero_from_neuralfoil(
            alpha=np.degrees(case.alpha),
            Re=case.reynolds,
            mach=case.mach,
            n_crit=case.n_crit,
            xtr_upper=case.xtr_upper,
            xtr_lower=case.xtr_lower,
            model_size=case.model_size,
            control_surfaces=cs,
            include_360_deg_effects=case.include_360_deg_effects,
        )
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
        if case.flap_deflection != 0.0:
            warnings.append("flap modelled by AeroSandbox effective-alpha/drag fits, not geometry")
        return AnalysisOutput(
            adapter_id=self.manifest.id,
            solver_version=self.detect().version,
            analysis_type="airfoil_polar",
            values=vals,
            units=units,
            wall_time_s=raw.wall_time_s,
            warnings=warnings,
            domain_warnings=check_domain(
                self.manifest.valid_domain,
                {"alpha": case.alpha, "reynolds": case.reynolds, "mach": case.mach},
            ),
            settings={"airfoil": case.airfoil_label, "model_size": case.model_size,
                      "n_crit": case.n_crit, "xtr_upper": case.xtr_upper,
                      "xtr_lower": case.xtr_lower, "flap_deflection_rad": case.flap_deflection,
                      "include_360_deg_effects": case.include_360_deg_effects,
                      # round-4 Q3: the NeuralFoil distribution (version and installed files,
                      # weights included) is part of the fingerprint
                      "adapter_version": ADAPTER_VERSION,
                      "implementation": implementation_fingerprint(self),
                      "dependencies": dependency_versions()},
        )
