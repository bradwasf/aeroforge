"""Shared AeroSandbox plumbing: flight conditions, frames, coefficient normalisation, controls.

Frames (docs/conventions.md):

* AeroSandbox *geometry axes* (x aft, y right, z up) are identical to AeroForge's **structural**
  frame, so geometry and ``moment_ref_struct`` pass through unchanged.
* AeroSandbox *body axes* are x forward, y right, z down (``F_b``/``M_b``) — the AeroForge body
  (FRD) frame. Moments returned by AeroSandbox are about the analysis ``xyz_ref``.
* AeroForge coefficients are computed here from ``F_b``/``M_b`` rather than taken from
  AeroSandbox's ``CL``/``CY``/``CD`` keys, because AeroSandbox reports ``CY`` (and ``CD``) in
  wind axes while the AeroForge contract (docs/contracts/aero-table.md) uses body ``CY`` and
  stability-axis ``CL``/``CD``.

Rates: AeroSandbox's VLM and LiftingLine compute the rotational inflow ``ω × r`` about the
geometry **origin**, whereas AeroBuildup uses ``xyz_ref`` (read from the 4.2.10 source). To make
``p, q, r`` act about the moment reference point for every method, :func:`shift_airplane`
translates the whole configuration so that the reference point is at the origin before the
solver is called; translation does not change any force, and moments are then about the
reference point by construction.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from aeroforge.solvers.base import Availability, SolverInputError

if TYPE_CHECKING:  # pragma: no cover
    import aerosandbox as asb

#: Effective Earth radius used by the U.S. Standard Atmosphere 1976 to relate geometric and
#: geopotential altitude, H = r0 Z / (r0 + Z) [m]. AeroSandbox's Atmosphere takes geopotential
#: altitude (its docstring), AeroForge flight conditions are geometric (conventions.md).
R0_US1976 = 6_356_766.0


def detect_package(dist: str, module: str) -> Availability:
    """Availability of an importable distribution (version from ``importlib.metadata``)."""
    import importlib
    import importlib.metadata as md

    try:
        mod = importlib.import_module(module)
    except Exception as e:  # ImportError or a broken install
        return Availability(False, reason=f"cannot import {module!r}: {e}")
    try:
        ver = md.version(dist)
    except md.PackageNotFoundError:
        ver = getattr(mod, "__version__", None)
    return Availability(True, version=ver, location=getattr(mod, "__file__", None))


@dataclass(frozen=True)
class FlightCondition:
    """One aerodynamic operating point (SI, radians).

    Parameters
    ----------
    velocity : float
        True airspeed [m/s], > 0.
    altitude : float
        Geometric altitude above MSL [m].
    alpha, beta : float
        Angle of attack and sideslip [rad] (``α = atan2(w, u)``, ``β = asin(v/V)``).
    p, q, r : float
        Body rates [rad/s] about the moment reference point.
    delta_isa : float
        Temperature offset from the standard atmosphere [K].
    """

    velocity: float
    altitude: float = 0.0
    alpha: float = 0.0
    beta: float = 0.0
    p: float = 0.0
    q: float = 0.0
    r: float = 0.0
    delta_isa: float = 0.0

    def __post_init__(self) -> None:
        if not (self.velocity > 0 and math.isfinite(self.velocity)):
            raise SolverInputError(f"velocity must be finite and > 0, got {self.velocity}")
        for k in ("altitude", "alpha", "beta", "p", "q", "r", "delta_isa"):
            if not math.isfinite(getattr(self, k)):
                raise SolverInputError(f"{k} must be finite")

    @classmethod
    def from_mach(cls, mach: float, altitude: float = 0.0, delta_isa: float = 0.0,
                  **kw: float) -> FlightCondition:
        """Build from Mach number using the (ISA + ΔT) speed of sound at geometric ``altitude``."""
        a = atmosphere(altitude, delta_isa).speed_of_sound()
        return cls(velocity=float(mach * a), altitude=altitude, delta_isa=delta_isa, **kw)

    def with_nondim_rates(self, p_hat: float, q_hat: float, r_hat: float, b: float, c: float):
        """Return a copy with rates set from ``p̂ = p b/(2V)``, ``q̂ = q c̄/(2V)``, ``r̂ = r b/(2V)``."""
        V = self.velocity
        return replace(self, p=2 * V * p_hat / b, q=2 * V * q_hat / c, r=2 * V * r_hat / b)


def atmosphere(altitude_geometric: float, delta_isa: float = 0.0) -> asb.Atmosphere:
    """AeroSandbox exact-ISA atmosphere at a geometric altitude [m] with offset ΔT [K]."""
    import aerosandbox as asb

    h_geopotential = R0_US1976 * altitude_geometric / (R0_US1976 + altitude_geometric)
    return asb.Atmosphere(altitude=h_geopotential, method="isa", temperature_deviation=delta_isa)


def op_point(fc: FlightCondition) -> asb.OperatingPoint:
    """AeroSandbox OperatingPoint (degrees for α, β per its API; rates in rad/s)."""
    import aerosandbox as asb

    return asb.OperatingPoint(
        atmosphere=atmosphere(fc.altitude, fc.delta_isa),
        velocity=fc.velocity,
        alpha=math.degrees(fc.alpha),
        beta=math.degrees(fc.beta),
        p=fc.p,
        q=fc.q,
        r=fc.r,
    )


@dataclass(frozen=True)
class Reference:
    """Reference quantities for non-dimensionalisation.

    ``moment_ref_struct`` is in the structural frame (x aft, y right, z up) [m].
    """

    S: float
    b: float
    cbar: float
    moment_ref_struct: tuple[float, float, float]

    def __post_init__(self) -> None:
        for k in ("S", "b", "cbar"):
            v = getattr(self, k)
            if not (v > 0 and math.isfinite(v)):
                raise SolverInputError(f"reference {k} must be finite and > 0, got {v}")

    @classmethod
    def from_airplane(cls, airplane: asb.Airplane, moment_ref_struct: Sequence[float] | None = None):
        ref = airplane.xyz_ref if moment_ref_struct is None else moment_ref_struct
        return cls(
            S=float(airplane.s_ref),
            b=float(airplane.b_ref),
            cbar=float(airplane.c_ref),
            moment_ref_struct=tuple(float(x) for x in np.asarray(ref, dtype=float)),  # type: ignore[arg-type]
        )


def shift_airplane(airplane: asb.Airplane, ref: Reference) -> asb.Airplane:
    """Copy of ``airplane`` translated so ``ref.moment_ref_struct`` sits at the origin.

    Reference area/span/chord are taken from ``ref`` and ``xyz_ref`` becomes ``[0, 0, 0]``.
    """
    import aerosandbox as asb

    d = -np.asarray(ref.moment_ref_struct, dtype=float)
    return asb.Airplane(
        name=airplane.name,
        xyz_ref=[0.0, 0.0, 0.0],
        wings=[w.translate(d) for w in airplane.wings],
        fuselages=[f.translate(d) for f in airplane.fuselages],
        s_ref=ref.S,
        c_ref=ref.cbar,
        b_ref=ref.b,
    )


def body_to_stability(alpha: float) -> np.ndarray:
    """Rotation matrix ``C_sb`` (stability ← body) for angle of attack α [rad]."""
    ca, sa = math.cos(alpha), math.sin(alpha)
    return np.array([[ca, 0.0, sa], [0.0, 1.0, 0.0], [-sa, 0.0, ca]])


def body_to_wind(alpha: float, beta: float) -> np.ndarray:
    """``C_wb = R(β) R(−α)`` (Stevens, Lewis & Johnson 2016 §2.3; conventions.md)."""
    cb, sb = math.cos(beta), math.sin(beta)
    Rb = np.array([[cb, sb, 0.0], [-sb, cb, 0.0], [0.0, 0.0, 1.0]])
    return Rb @ body_to_stability(alpha)


#: Names of the coefficients produced by :func:`coefficients_from_body` (all dimensionless).
COEFF_NAMES = ("CL", "CD", "CY", "Cl", "Cm", "Cn", "CD_wind", "CY_wind")


def coefficients_from_body(
    F_b: Sequence[float], M_b: Sequence[float], fc: FlightCondition, q_dyn: float, ref: Reference
) -> dict[str, float]:
    """AeroForge coefficients from body-axis force [N] and moment about the reference [N·m].

    * ``CL = −F_s,z /(qS)``, ``CD = −F_s,x /(qS)`` — stability axes (equal to wind-axis lift;
      equal to wind-axis drag at β = 0). With body ``CY`` this is an orthogonal decomposition:
      ``F_b = qS · C_sbᵀ [−CD, CY, −CL]``.
    * ``CY = F_b,y /(qS)`` — body side force.
    * ``Cl, Cm, Cn = M_b /(qS·{b, c̄, b})`` — body axes, positive right-wing-down / nose-up /
      nose-right.
    * ``CD_wind``, ``CY_wind`` — wind-axis drag and side force, for reference.
    """
    F = np.asarray(F_b, dtype=float).reshape(3)
    M = np.asarray(M_b, dtype=float).reshape(3)
    qS = q_dyn * ref.S
    Fs = body_to_stability(fc.alpha) @ F
    Fw = body_to_wind(fc.alpha, fc.beta) @ F
    return {
        "CL": float(-Fs[2] / qS),
        "CD": float(-Fs[0] / qS),
        "CY": float(F[1] / qS),
        "Cl": float(M[0] / (qS * ref.b)),
        "Cm": float(M[1] / (qS * ref.cbar)),
        "Cn": float(M[2] / (qS * ref.b)),
        "CD_wind": float(-Fw[0] / qS),
        "CY_wind": float(Fw[1] / qS),
    }


# --------------------------------------------------------------------------------------------
# Control surfaces
# --------------------------------------------------------------------------------------------

#: AeroForge control roles and the body axis / sign their positive deflection is defined by
#: (docs/conventions.md): elevator & flap TE down; aileron right TE down; rudder TE left.
CONTROL_ROLES = ("elevator", "aileron", "rudder", "flap")


@dataclass(frozen=True)
class ControlBinding:
    """Maps one AeroForge control to AeroSandbox control surfaces.

    ``asb_deflection_deg = gain_deg_per_rad · δ`` with δ in radians (AeroForge sign convention).
    ``gain_deg_per_rad = ±180/π``; the sign is inferred from geometry by :func:`infer_binding`.
    """

    role: str
    surface_names: tuple[str, ...]
    gain_deg_per_rad: float


def _te_motion_for_positive_asb_deflection(wing: asb.Wing, xsec_index: int) -> np.ndarray:
    """Direction (structural axes) the trailing edge moves for a positive AeroSandbox deflection.

    AeroSandbox documents ``ControlSurface.deflection`` as "downwards-positive", i.e. along
    ``−z_local`` of the section frame returned by ``Wing._compute_frame_of_section``; for the
    last cross-section we use the frame of the preceding section.
    """
    i = min(xsec_index, len(wing.xsecs) - 2)
    _, _, z_local = wing._compute_frame_of_section(i)
    return -np.asarray(z_local, dtype=float)


def find_surfaces(airplane: asb.Airplane, name: str) -> list[tuple[asb.Wing, int, Any]]:
    """All ``(wing, xsec_index, ControlSurface)`` with the given name."""
    hits = []
    for w in airplane.wings:
        for i, xs in enumerate(w.xsecs):
            for cs in xs.control_surfaces:
                if cs.name == name:
                    hits.append((w, i, cs))
    return hits


def infer_binding(airplane: asb.Airplane, role: str, surface_names: Sequence[str]
                  ) -> ControlBinding:
    """Infer the AeroSandbox ↔ AeroForge sign for a control role from the geometry.

    Positive AeroForge deflections (conventions.md): elevator/flap TE down (−z_struct); aileron
    right-wing TE down, left TE up; rudder TE left (−y_struct). For each named surface the
    trailing-edge motion of a positive AeroSandbox deflection is computed from the section frame
    (on the side where the surface is defined, i.e. its ``xsecs`` y ≥ 0 for mirrored wings) and
    compared with the required direction. All named surfaces must agree.

    Raises
    ------
    SolverInputError
        Unknown role, missing surface, wrong symmetry type, or ambiguous orientation.
    """
    if role not in CONTROL_ROLES:
        raise SolverInputError(f"unknown control role {role!r}; expected one of {CONTROL_ROLES}")
    signs = []
    for nm in surface_names:
        hits = find_surfaces(airplane, nm)
        if not hits:
            raise SolverInputError(f"control surface {nm!r} not found in airplane")
        for wing, idx, cs in hits:
            te = _te_motion_for_positive_asb_deflection(wing, idx)
            y_side = float(np.mean([xs.xyz_le[1] for xs in wing.xsecs]))
            if role in ("elevator", "flap"):
                if not cs.symmetric:
                    raise SolverInputError(f"{role} surface {nm!r} must be symmetric")
                want = np.array([0.0, 0.0, -1.0])
            elif role == "aileron":
                if cs.symmetric or not wing.symmetric:
                    raise SolverInputError(
                        f"aileron {nm!r} must be an antisymmetric surface on a mirrored wing"
                    )
                # Defined side: right (y > 0) → TE down is positive; left → TE up is positive.
                want = np.array([0.0, 0.0, -1.0]) if y_side >= 0 else np.array([0.0, 0.0, 1.0])
            else:  # rudder
                want = np.array([0.0, -1.0, 0.0])
            proj = float(te @ want)
            if abs(proj) < 0.5:
                raise SolverInputError(
                    f"cannot infer sign of {role} {nm!r}: TE motion {te.round(3)} is not aligned "
                    f"with the required direction {want}"
                )
            signs.append(math.copysign(1.0, proj))
    if len(set(signs)) != 1:
        raise SolverInputError(f"{role}: surfaces {surface_names} have inconsistent orientations")
    return ControlBinding(role, tuple(surface_names), signs[0] * 180.0 / math.pi)


def apply_controls(
    airplane: asb.Airplane, bindings: Mapping[str, ControlBinding], deflections: Mapping[str, float]
) -> asb.Airplane:
    """Deep copy of ``airplane`` with control deflections (AeroForge δ [rad]) applied.

    Surfaces not mentioned keep their current deflection. Unknown roles raise.
    """
    ap = copy.deepcopy(airplane)
    for role, delta in deflections.items():
        if role not in bindings:
            raise SolverInputError(f"no binding for control {role!r}")
        bnd = bindings[role]
        for nm in bnd.surface_names:
            for _, _, cs in find_surfaces(ap, nm):
                cs.deflection = bnd.gain_deg_per_rad * float(delta)
    return ap


def any_deflected(airplane: asb.Airplane) -> bool:
    return any(
        cs.deflection != 0 for w in airplane.wings for xs in w.xsecs for cs in xs.control_surfaces
    )


# --------------------------------------------------------------------------------------------
# Fingerprint (inputs hash for provenance)
# --------------------------------------------------------------------------------------------


def _airfoil_key(af: Any) -> Any:
    coords = getattr(af, "coordinates", None)
    if coords is None:
        return getattr(af, "name", repr(af))
    return [getattr(af, "name", ""), np.round(np.asarray(coords, dtype=float), 12).tolist()]


def airplane_fingerprint(airplane: asb.Airplane) -> str:
    """sha256 over the geometry that the aerodynamic analyses read (deterministic)."""
    d: dict[str, Any] = {
        "s_ref": airplane.s_ref,
        "b_ref": airplane.b_ref,
        "c_ref": airplane.c_ref,
        "xyz_ref": np.asarray(airplane.xyz_ref, dtype=float).tolist(),
        "wings": [
            {
                "symmetric": bool(w.symmetric),
                "xsecs": [
                    {
                        "xyz_le": np.asarray(xs.xyz_le, dtype=float).tolist(),
                        "chord": float(xs.chord),
                        "twist": float(xs.twist),
                        "airfoil": _airfoil_key(xs.airfoil),
                        "controls": [
                            [cs.name, bool(cs.symmetric), float(cs.deflection), float(cs.hinge_point)]
                            for cs in xs.control_surfaces
                        ],
                    }
                    for xs in w.xsecs
                ],
            }
            for w in airplane.wings
        ],
        "fuselages": [
            {
                "xsecs": [
                    [np.asarray(xs.xyz_c, dtype=float).tolist(), float(xs.width), float(xs.height)]
                    for xs in f.xsecs
                ]
            }
            for f in airplane.fuselages
        ],
    }
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


@dataclass
class AsbCase:
    """Translated input for the AeroSandbox 3-D adapters.

    Parameters
    ----------
    airplane : asb.Airplane
        Geometry in structural axes (AeroSandbox geometry axes).
    reference : Reference
        S, b, c̄ and the moment reference point (structural frame).
    conditions : list of FlightCondition
        Operating points to evaluate.
    controls : dict
        AeroForge control deflections [rad] by role, applied through ``bindings``.
    bindings : dict
        Role → :class:`ControlBinding`.
    derivatives : bool
        Also compute derivatives by central differences.
    derivative_vars : tuple of str
        Subset of ``alpha, beta, p, q, r`` to differentiate with respect to.
    steps : dict
        Central-difference half-steps: ``alpha``, ``beta`` [rad]; ``p_hat``, ``q_hat``, ``r_hat`` [-].
    options : dict
        Solver-specific options (mesh resolution, NeuralFoil model size).
    """

    airplane: Any
    reference: Reference
    conditions: list[FlightCondition]
    controls: dict[str, float] = field(default_factory=dict)
    bindings: dict[str, ControlBinding] = field(default_factory=dict)
    derivatives: bool = False
    derivative_vars: tuple[str, ...] = ("alpha", "beta", "p", "q", "r")
    steps: dict[str, float] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
