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

#: Parity each control channel needs on a mirrored surface (docs/conventions.md, "Mirrored
#: control surfaces"): True = the port half's deflected shape is the mirror image of the
#: starboard half's (AeroSandbox ``symmetric=True``), which doubles CL/CD/Cm and cancels
#: CY/Cl/Cn; False = negated mirror image (``symmetric=False``), which doubles CY/Cl/Cn and
#: cancels CL/Cm to first order. Follows from the x–z reflection alone, for any surface
#: orientation (horizontal, vertical twin fins, canted, V-tail).
CHANNEL_SYMMETRIC = {"elevator": True, "flap": True, "aileron": False, "rudder": False}

#: Channels mixed on one canonical surface by control kind (ruddervator: V-tail; elevon:
#: tailless). Single-channel kinds map to themselves.
KIND_CHANNELS = {"elevator": ("elevator",), "aileron": ("aileron",), "rudder": ("rudder",),
                 "flap": ("flap",), "ruddervator": ("elevator", "rudder"),
                 "elevon": ("elevator", "aileron")}

#: Smallest |TE-motion · required direction| for which a channel's sign is considered defined:
#: sin 15°. Below it the surface normal is within 15° of perpendicular to the direction the
#: channel acts along (e.g. a rudder on a horizontal surface), the channel's authority is under
#: 26 % of an aligned surface and its sign flips under small geometric changes; such bindings
#: are rejected as ambiguous instead of producing a near-zero or wrong-signed increment.
SIGN_DEFINITE_MIN = math.sin(math.radians(15.0))


@dataclass(frozen=True)
class ControlTarget:
    """One AeroSandbox control surface driven by a binding.

    ``wing_index``/``xsec_index``/``surface_index`` locate it in ``airplane.wings[…].xsecs[…]
    .control_surfaces[…]`` (stable under ``copy.deepcopy``). ``gain_deg_per_rad`` (±180/π)
    carries the AeroSandbox ↔ AeroForge sign and unit; ``hinge_cos`` is cos Λ_h of the
    surface's hinge (:func:`hinge_sweep_cos`). The AeroSandbox deflection [deg] for an
    AeroForge δ [rad] about the hinge is ``degrees(streamwise_deflection(sign(gain)·δ,
    hinge_cos))`` (:func:`apply_controls`), ``gain · hinge_cos · δ`` to first order.
    """

    name: str
    wing_index: int
    xsec_index: int
    surface_index: int
    gain_deg_per_rad: float
    hinge_cos: float = 1.0


@dataclass(frozen=True)
class ControlBinding:
    """Maps one AeroForge control channel to AeroSandbox control surfaces.

    δ is a rotation about each surface's hinge axis, in radians (AeroForge sign convention,
    docs/conventions.md); :func:`apply_controls` converts it to the AeroSandbox deflection
    ``degrees(streamwise_deflection(sign(gain)·δ, target.hinge_cos))``. Gains are ``±180/π``;
    the sign is inferred per surface from the geometry by :func:`infer_binding`, so a channel
    may drive surfaces of opposite AeroSandbox sign (e.g. both halves of an explicitly entered
    wing).
    """

    role: str
    surface_names: tuple[str, ...]
    targets: tuple[ControlTarget, ...]

    @property
    def gains_by_surface(self) -> dict[str, float | list[float]]:
        """Gain per AeroSandbox surface name (a list when one name carries several signs)."""
        out: dict[str, list[float]] = {}
        for t in self.targets:
            g = out.setdefault(t.name, [])
            if t.gain_deg_per_rad not in g:
                g.append(t.gain_deg_per_rad)
        return {k: v[0] if len(v) == 1 else v for k, v in out.items()}

    @property
    def hinge_cos_by_surface(self) -> dict[str, float | list[float]]:
        """cos Λ_h per AeroSandbox surface name (a list when one name spans several panels
        whose hinge sweeps differ)."""
        out: dict[str, list[float]] = {}
        for t in self.targets:
            g = out.setdefault(t.name, [])
            if t.hinge_cos not in g:
                g.append(t.hinge_cos)
        return {k: v[0] if len(v) == 1 else v for k, v in out.items()}

    @property
    def gain_deg_per_rad(self) -> float:
        """The common gain of all targets; raises ``ValueError`` if they differ in sign."""
        gains = {t.gain_deg_per_rad for t in self.targets}
        if len(gains) != 1:
            raise ValueError(f"{self.role}: targets have different gains {sorted(gains)}")
        return gains.pop()


def _te_motion_for_positive_asb_deflection(wing: asb.Wing, xsec_index: int) -> np.ndarray:
    """Direction (structural axes) the trailing edge moves for a positive AeroSandbox deflection.

    AeroSandbox documents ``ControlSurface.deflection`` as "downwards-positive", i.e. along
    ``−z_local`` of the section frame returned by ``Wing._compute_frame_of_section``
    (``z_local = x_local × y_local``: chord direction × hinge/span direction, the local surface
    normal); for the last cross-section we use the frame of the preceding section.
    """
    i = min(xsec_index, len(wing.xsecs) - 2)
    _, _, z_local = wing._compute_frame_of_section(i)
    return -np.asarray(z_local, dtype=float)


#: Largest |hinge-axis deflection| [rad] that :func:`streamwise_deflection` accepts: at 90°
#: the flap stands normal to the surface; beyond it there is no aft-pointing flap section.
MAX_HINGE_DEFLECTION = math.pi / 2


def hinge_sweep_cos(wing: asb.Wing, xsec_index: int, hinge_point: float) -> float:
    """cos Λ_h of a control surface's hinge axis on panel ``xsec_index`` → ``xsec_index + 1``.

    Frame: AeroSandbox's own section frame (``Wing._compute_frame_of_section``, the frame
    AeroBuildup evaluates the section in), orthonormalised: ``n`` = surface normal, ``s`` =
    the span axis made normal to ``n``, ``c = s × n`` the in-surface chord direction. The
    airfoil section plane is span(c, n) (AeroSandbox's span axis has no x component, so this is
    the streamwise section). The hinge points are ``LE + hinge_point·(TE − LE)`` of the two
    cross-sections, twist included; ``h`` is their difference projected into the surface plane
    (the part along ``n``, from twist varying along the panel, is dropped; it changes cos Λ_h
    only at second order). Then ``h = sin Λ_h c + cos Λ_h s`` and the result is
    ``|h·s| / |h|``: exactly 1.0 when the hinge has no chordwise component (h_x = 0).
    For the last cross-section the preceding panel is used (AeroSandbox applies a
    cross-section's surfaces to the panel outboard of it, so that surface is inert).
    """
    i = min(xsec_index, len(wing.xsecs) - 2)
    p = []
    for k in (i, i + 1):
        le = np.asarray(wing._compute_xyz_le_of_WingXSec(k), dtype=float)
        te = np.asarray(wing._compute_xyz_te_of_WingXSec(k), dtype=float)
        p.append(le + float(hinge_point) * (te - le))
    _, y_local, z_local = wing._compute_frame_of_section(i)
    n = np.asarray(z_local, dtype=float)
    n = n / np.linalg.norm(n)
    s = np.asarray(y_local, dtype=float)
    s = s - (s @ n) * n
    s = s / np.linalg.norm(s)
    c = np.cross(s, n)
    h = p[1] - p[0]
    hc, hs = float(h @ c), float(h @ s)
    norm = math.hypot(hc, hs)
    if not norm > 0.0:
        raise SolverInputError(
            f"wing {wing.name!r} panel {i}: the hinge line has no extent in the surface plane"
        )
    return abs(hs) / norm


def streamwise_deflection(delta: float, hinge_cos: float) -> float:
    """Streamwise-section flap angle [rad] of a rotation ``delta`` [rad] about a hinge axis
    with cos Λ_h = ``hinge_cos`` (docs/conventions.md, "Hinge-axis deflection in streamwise
    section methods"):

        δ_s = atan2(cos Λ_h · sin δ, cos δ),   i.e.   tan δ_s = cos Λ_h · tan δ.

    Derivation, in the surface frame of :func:`hinge_sweep_cos` (c chord, s span, n normal;
    hinge ``h = sin Λ_h c + cos Λ_h s``). The flap's in-surface direction normal to the hinge,
    ``e = cos Λ_h c − sin Λ_h s``, rotates to ``e' = cos δ e − sin δ n`` (TE along −n for
    δ > 0, AeroSandbox's "downwards-positive"); the deflected flap is the plane span(h, e').
    Its intersection with the section plane span(c, n) is ``d = a h + b e'`` with ``d·s = 0``:
    ``b = cos Λ_h``, ``a = sin Λ_h cos δ`` give ``d = cos δ c − cos Λ_h sin δ n``. So the
    section's flap leaves the hinge at the angle δ_s above, and the trailing edge (a TE line
    parallel to the hinge, Δx aft of it) is at ``Δx·d``.

    Properties: odd in δ; exact identity when cos Λ_h = 1 (returned without rounding);
    increasing on [−90°, 90°] with δ_s(±90°) = ±90°; δ_s = cos Λ_h δ + O(δ³), the factor AVL
    applies (amake.f rotates the normals about the hinge vector, linearised about δ = 0:
    Δn = (h × n) δ, whose streamwise component is cos Λ_h δ).

    Raises ``SolverInputError`` for |δ| > 90° (:data:`MAX_HINGE_DEFLECTION`).
    """
    d = float(delta)
    if not abs(d) <= MAX_HINGE_DEFLECTION:
        raise SolverInputError(
            f"control deflection {math.degrees(d):.6g}° about the hinge exceeds ±90°; there is "
            "no aft-pointing flap section to give AeroSandbox"
        )
    if hinge_cos == 1.0:
        return d
    return math.atan2(float(hinge_cos) * math.sin(d), math.cos(d))


def find_surfaces(airplane: asb.Airplane, name: str) -> list[tuple[asb.Wing, int, Any]]:
    """All ``(wing, xsec_index, ControlSurface)`` with the given name."""
    return [(w, i, cs) for w, _, i, _, cs in _find_indexed(airplane, name)]


def _find_indexed(airplane: asb.Airplane, name: str):
    hits = []
    for wi, w in enumerate(airplane.wings):
        for i, xs in enumerate(w.xsecs):
            for k, cs in enumerate(xs.control_surfaces):
                if cs.name == name:
                    hits.append((w, wi, i, k, cs))
    return hits


def _panel_side(wing: asb.Wing, i: int) -> float:
    """Signed side (+1 right, −1 left, 0 straddling/on the plane) of panel ``i`` (xsec i → i+1)."""
    j = min(i, len(wing.xsecs) - 2)
    y0, y1 = float(wing.xsecs[j].xyz_le[1]), float(wing.xsecs[j + 1].xyz_le[1])
    if y0 >= 0 and y1 >= 0 and (y0 > 0 or y1 > 0):
        return 1.0
    if y0 <= 0 and y1 <= 0 and (y0 < 0 or y1 < 0):
        return -1.0
    return 0.0


def infer_binding(airplane: asb.Airplane, role: str, surface_names: Sequence[str]
                  ) -> ControlBinding:
    """Infer the AeroSandbox ↔ AeroForge sign of each surface of a control channel.

    Semantics (docs/conventions.md, "Mirrored control surfaces"). For each AeroSandbox surface
    on panel ``i`` the trailing-edge motion ``t`` of a positive AeroSandbox deflection is the
    negated local surface normal (chord direction × hinge/span direction). The surface's gain is
    ``sign(t · d) · 180/π`` where ``d`` is the direction a positive AeroForge command must move
    the TE of that panel:

    * elevator, flap: ``d = −z`` (TE down);
    * rudder: ``d = −y`` (TE left);
    * aileron: ``d = −z`` on a right-hand panel, ``+z`` on a left-hand panel (right TE down,
      left TE up); a panel crossing or lying in the x–z plane is ambiguous (a panel with
      only one end on it is on the side of its other end).

    On a mirrored wing (``wing.symmetric``) the port half is not checked separately: its motion
    follows from the parity, which must be :data:`CHANNEL_SYMMETRIC` for the channel (the x–z
    reflection then makes the port TE move along ``d`` reflected as the channel requires — both
    rudders TE left, left aileron TE up, both elevators TE down).

    Raises
    ------
    SolverInputError
        Unknown role, missing surface, wrong parity on a mirrored wing, or an ambiguous
        orientation (``|t · d| < sin 15°``).
    """
    if role not in CONTROL_ROLES:
        raise SolverInputError(f"unknown control role {role!r}; expected one of {CONTROL_ROLES}")
    want_sym = CHANNEL_SYMMETRIC[role]
    targets: list[ControlTarget] = []
    for nm in surface_names:
        hits = _find_indexed(airplane, nm)
        if not hits:
            raise SolverInputError(f"control surface {nm!r} not found in airplane")
        for wing, wi, idx, k, cs in hits:
            if wing.symmetric and bool(cs.symmetric) != want_sym:
                need = ("mirror-image (AeroSandbox symmetric=True)" if want_sym
                        else "antisymmetric (AeroSandbox symmetric=False)")
                raise SolverInputError(
                    f"{role} surface {nm!r} on mirrored wing {wing.name!r} has symmetric="
                    f"{bool(cs.symmetric)}; a {role} channel needs {need} motion of the two "
                    "halves, otherwise its moment cancels (docs/conventions.md, 'Mirrored "
                    "control surfaces')"
                )
            te = _te_motion_for_positive_asb_deflection(wing, idx)
            if role in ("elevator", "flap"):
                want = np.array([0.0, 0.0, -1.0])
            elif role == "rudder":
                want = np.array([0.0, -1.0, 0.0])
            else:  # aileron
                side = _panel_side(wing, idx)
                if side == 0.0:
                    raise SolverInputError(
                        f"aileron {nm!r} on wing {wing.name!r}: panel {idx} crosses or lies in "
                        "the x–z plane, so 'right' and 'left' aileron are undefined; split the "
                        "surface at y = 0"
                    )
                want = np.array([0.0, 0.0, -side])
            proj = float(te @ want)
            if abs(proj) < SIGN_DEFINITE_MIN:
                raise SolverInputError(
                    f"cannot infer sign of {role} {nm!r} on wing {wing.name!r}: its TE moves "
                    f"along {te.round(3)} (surface normal), nearly perpendicular to the "
                    f"direction {want} the {role} channel acts along (|cos| = {abs(proj):.3f} "
                    f"< sin 15°)"
                )
            targets.append(ControlTarget(nm, wi, idx, k, math.copysign(180.0 / math.pi, proj),
                                         hinge_sweep_cos(wing, idx, float(cs.hinge_point))))
    return ControlBinding(role, tuple(surface_names), tuple(targets))


def apply_controls(
    airplane: asb.Airplane, bindings: Mapping[str, ControlBinding], deflections: Mapping[str, float]
) -> asb.Airplane:
    """Deep copy of ``airplane`` with control deflections (AeroForge δ [rad]) applied.

    δ is a rotation about the surface's hinge axis (docs/conventions.md). AeroBuildup and
    LiftingLine apply ``ControlSurface.deflection`` as the flap angle of the streamwise airfoil
    section (aerosandbox 4.2.10 ``Airfoil.get_aero_from_neuralfoil``: a section α shift
    ``deflection·(1 − x_h^2.75)`` and a drag factor), so each surface receives
    ``degrees(streamwise_deflection(sign(gain)·δ, hinge_cos))``: on a swept hinge that is
    smaller than δ (×cos Λ_h to first order), on an unswept one exactly δ.

    Deflections of bindings that drive the same AeroSandbox surface add before the conversion
    (rotations about one axis add; a role command and a per-surface command on the same surface
    superpose). Co-located surfaces (same wing, section, hinge point and hinge: the two channels
    of an elevon or ruddervator panel) are one physical flap, so the conversion is applied to
    its physical angle on each side, not per channel: AeroSandbox adds the co-located
    deflections (``kulfan_airfoil.py``) and negates a ``symmetric=False`` surface on the
    mirrored half (``aero_buildup.py``, ``lifting_line.py``), so with S the sum of the
    symmetric channels and A of the antisymmetric ones the starboard flap is at S + A and the
    port flap at S − A; the symmetric surfaces together receive
    ``(conv(S+A) + conv(S−A))/2`` and the antisymmetric ones ``(conv(S+A) − conv(S−A))/2``
    (each set shared in proportion to its commands). Surfaces not mentioned keep their current
    deflection. Unknown keys raise, and so does a physical |δ| above 90° on either side.
    """
    ap = copy.deepcopy(airplane)
    acc: dict[tuple[int, int, int], float] = {}
    hinge_cos: dict[tuple[int, int, int], float] = {}
    for key, delta in deflections.items():
        if key not in bindings:
            raise SolverInputError(f"no binding for control {key!r}")
        for t in bindings[key].targets:
            idx = (t.wing_index, t.xsec_index, t.surface_index)
            acc[idx] = acc.get(idx, 0.0) + math.copysign(1.0, t.gain_deg_per_rad) * float(delta)
            hinge_cos[idx] = t.hinge_cos
    # one physical flap per (wing, section, hinge point, hinge)
    panels: dict[tuple[int, int, float, float], list[tuple[int, int, int]]] = {}
    for idx in acc:
        wi, i, k = idx
        cs = ap.wings[wi].xsecs[i].control_surfaces[k]
        panels.setdefault((wi, i, float(cs.hinge_point), hinge_cos[idx]), []).append(idx)
    for (wi, _i, _hp, hc), members in panels.items():
        mirrored = bool(ap.wings[wi].symmetric)

        parity = {m: not mirrored or bool(ap.wings[m[0]].xsecs[m[1]].control_surfaces[m[2]].symmetric)
                  for m in members}
        sym = [m for m in members if parity[m]]
        anti = [m for m in members if not parity[m]]
        s_tot = sum(acc[m] for m in sym)
        a_tot = sum(acc[m] for m in anti)
        starboard = streamwise_deflection(s_tot + a_tot, hc)
        port = streamwise_deflection(s_tot - a_tot, hc) if mirrored else starboard
        for group, total, target in ((sym, s_tot, (starboard + port) / 2),
                                     (anti, a_tot, (starboard - port) / 2)):
            for m in group:
                if len(group) == 1:
                    share = target  # exact, no rescaling round-off
                else:
                    share = acc[m] * (target / total) if total != 0 else acc[m]
                w, i, k = m
                ap.wings[w].xsecs[i].control_surfaces[k].deflection = math.degrees(share)
    return ap


def superposed_sections(airplane: asb.Airplane) -> list[tuple[str, int]]:
    """``(wing name, xsec index)`` of sections where more than one surface is deflected.

    AeroSandbox (kulfan_airfoil.py, 4.2.10) adds the effective-α shifts of co-located surfaces
    (exact superposition of the deflections) but **multiplies** their drag factors, so the
    section profile drag of a mixed elevon/ruddervator command is approximate there.
    """
    out = []
    for w in airplane.wings:
        for i, xs in enumerate(w.xsecs):
            if sum(1 for cs in xs.control_surfaces if cs.deflection != 0) > 1:
                out.append((w.name, i))
    return out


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


# --------------------------------------------------------------------------------------------
# Implementation version (inputs hash)
# --------------------------------------------------------------------------------------------

#: Version of the AeroSandbox adapter implementation (``asb3d``, this module and
#: ``translate``). Bump it whenever an adapter changes its outputs for an unchanged input; it
#: is part of every result's settings and of the aero-table inputs hash, together with
#: :func:`implementation_fingerprint`, so results of an older implementation are never taken
#: for current ones — for native AeroSandbox input as well, where no translation version
#: applies. 1: up to ee98a56; 2: mirrored roots unfolded tip to tip, mitre kink sections,
#: near-plane rejection, LiftingLine sweep flag, wider coplanar-wake band; 3: fingerprint
#: scope, error-based near-plane criterion, sliver-free kink stations, scale-aware root weld,
#: coplanar band on the reference chord; 4: host stations at junctions, lattice-scaled vortex
#: core, junction, aspect-ratio and V-surface flags; 5: #81 hinge-axis deflection (``apply_controls`` converts
#: δ about the hinge to the streamwise section angle; mixed panels on their physical angle),
#: which changes AeroBuildup/LiftingLine outputs for native input with swept-hinge controls;
#: 6: #118 asb.vlm ``camber_normals`` option, the camber-discretisation estimate (and so its
#: flag) from a spline or analytic camber slope instead of a 1e-6 difference of the
#: piecewise-linear camber, plus a camber-definition estimate and flag for NACA sections meshed
#: on their ordinates (``asb.vlm_camber_definition``); unknown option keys refused, except AVL
#: lattice keys, which are dropped with a warning; 7: #118 asb.vlm default
#: ``camber_normals = "collocation"`` (by the pre-registered criterion in
#: docs/modules/aero-adapters.md), falling back to "panel_mean" with a warning and flag where a
#: section's camber slope is undefined; a NACA section mirrored about its chord line (a −y
#: surface) takes the negated NACA mean line, as its +y image takes the mean line; 8: #275 the
#: 3-D adapters refuse unknown top-level settings keys (AVL's are ignored with a warning).
ADAPTER_VERSION = 8

#: Modules whose live code is always fingerprinted; every AeroForge module they reach (through
#: an imported module, function or class) is added transitively (e.g.
#: ``aeroforge.solvers.base``, ``registry``, ``execution``).
_FINGERPRINT_MODULES = (
    "aeroforge.solvers.aero._asb",
    "aeroforge.solvers.aero.asb3d",
    "aeroforge.solvers.aero.translate",
    "aeroforge.solvers.aero.database",
)

#: Installed distributions whose contents an adapter result depends on, with the
#: depth of their identity: ``"files"`` = name, version, the SHA-256 of ``RECORD`` and a digest
#: of the content of every file ``RECORD`` lists (code and data, e.g. NeuralFoil's weights);
#: ``"record"`` = name, version and the SHA-256 of ``RECORD`` (which lists every installed file
#: with its own hash, so any reinstall or upgrade changes it). AeroSandbox and NeuralFoil are
#: the solvers (AeroBuildup and LiftingLine evaluate every section with NeuralFoil); CasADi is
#: AeroSandbox's numerical backend; NumPy and SciPy carry the dense solves.
SOLVER_DISTRIBUTIONS: tuple[tuple[str, str], ...] = (
    ("aerosandbox", "files"),
    ("neuralfoil", "files"),
    ("casadi", "record"),
    ("numpy", "record"),
    ("scipy", "record"),
)

#: ``(distribution, RECORD path, RECORD (size, mtime_ns)) -> (RECORD sha256, content digest)``:
#: read once per process and RECORD version (installing, upgrading or reinstalling a
#: distribution rewrites its RECORD). A file edited in place after installation while a process
#: runs is seen by the next process.
_dist_cache: dict[tuple[str, str, tuple[int, int]], tuple[str, str | None]] = {}
#: ``distribution -> (version, RECORD path)`` found by parsing the distribution's file list
#: (tens of ms for CasADi), re-validated on every call by the live version and the path.
_dist_path_cache: dict[str, tuple[str, str | None]] = {}
#: Module-level process caches: their contents depend on what ran before, not on the code (the
#: code that fills them is hashed with the function that builds them: the lean VLM class with
#: ``lean_vortex_lattice_class``, the default registry with ``default_registry``).
_FINGERPRINT_EXCLUDE = frozenset({
    ("aeroforge.solvers.aero._asb", "_dist_cache"),
    ("aeroforge.solvers.aero._asb", "_dist_path_cache"),
    ("aeroforge.solvers.aero.asb3d", "_LEAN_VLM_CLASS"),
    ("aeroforge.solvers.registry", "_DEFAULT"),
    # #34: executable digests keyed by stat; filled by ``executable_sha256``, which is hashed
    ("aeroforge.solvers.execution", "_SHA_CACHE"),
    ("aeroforge.solvers.aero.avl", "_DETECT_CACHE"),  # #34: AVL/XFOIL ``detect`` results
})


def _dist_identity(name: str, depth: str) -> dict[str, Any]:
    import importlib.metadata as md
    import os

    try:
        version = md.version(name)  # read live (a monkeypatched version is seen)
    except md.PackageNotFoundError:
        return {"installed": False}
    cached = _dist_path_cache.get(name)
    if cached is None or cached[0] != version or (
            cached[1] is not None and not os.path.isfile(cached[1])):
        dist = md.distribution(name)
        recs = [f for f in dist.files or [] if f.name == "RECORD"
                and f.parent.name.endswith(".dist-info")]
        cached = (version, str(recs[0].locate()) if recs else None)
        _dist_path_cache[name] = cached
    rec_path = cached[1]
    try:
        st = os.stat(rec_path) if rec_path is not None else None
    except OSError:
        st = None
    if st is None:  # no RECORD (e.g. an editable or legacy install): version only
        return {"version": version, "record": None}
    key = (name, str(rec_path), (st.st_size, st.st_mtime_ns))
    hit = _dist_cache.get(key)
    if hit is None:
        dist = md.distribution(name)
        record = dist.read_text("RECORD") or ""
        rsha = hashlib.sha256(record.encode()).hexdigest()
        content = None
        if depth == "files":
            h = hashlib.sha256()
            for f in sorted(dist.files or [], key=str):
                p = f.locate()
                if f.name == "RECORD" or not os.path.isfile(p):
                    continue
                with open(p, "rb") as fh:
                    h.update(f"{f}\0".encode() + hashlib.sha256(fh.read()).digest())
            content = h.hexdigest()
        hit = (rsha, content)
        _dist_cache[key] = hit
    out: dict[str, Any] = {"version": version, "record": hit[0]}
    if hit[1] is not None:
        out["content"] = hit[1]
    return out


def dependency_identity() -> dict[str, dict[str, Any]]:
    """Identity of every distribution in :data:`SOLVER_DISTRIBUTIONS`."""
    return {n: _dist_identity(n, d) for n, d in SOLVER_DISTRIBUTIONS}


def dependency_versions() -> dict[str, str | None]:
    """``{distribution: version}`` of :data:`SOLVER_DISTRIBUTIONS` (readable provenance)."""
    return {n: v.get("version") for n, v in dependency_identity().items()}


def _code_key(code: Any) -> Any:
    """Deterministic, location-independent description of a code object (bytecode, names and
    constants, recursively; no file names or line numbers)."""
    return ["code", code.co_code.hex(), list(code.co_names), list(code.co_varnames),
            list(code.co_freevars), [_const_key(c) for c in code.co_consts]]


def _const_key(c: Any) -> Any:
    if hasattr(c, "co_code"):
        return _code_key(c)
    if isinstance(c, (frozenset, set)):
        return ["set", sorted(repr(_const_key(x)) for x in c)]
    if isinstance(c, (tuple, list)):
        return [type(c).__name__, [_const_key(x) for x in c]]
    if c is None or isinstance(c, (bool, int, float, complex, str, bytes)):
        return [type(c).__name__, repr(c)]
    return [type(c).__name__]


_MAX_DEPTH = 12


def _func_key(f: Any, depth: int) -> Any:
    """A Python function: code, default and keyword-default values, closure values and the
    function it wraps."""
    cells = []
    for c in getattr(f, "__closure__", None) or ():
        try:
            cells.append(_value_key(c.cell_contents, depth + 1))
        except ValueError:  # empty cell
            cells.append(["empty"])
    out = ["func", _code_key(f.__code__),
           _value_key(getattr(f, "__defaults__", None), depth + 1),
           _value_key(getattr(f, "__kwdefaults__", None), depth + 1), cells]
    wrapped = getattr(f, "__wrapped__", None)
    if wrapped is not None:
        out.append(_value_key(wrapped, depth + 1))
    return out


def _value_key(v: Any, depth: int = 0) -> Any:
    """JSON-able, deterministic, address-free key of a value that can affect a result: plain
    data by value (also nested containers, numpy arrays, enums and dataclass instances such as
    the adapter ``Manifest`` with its validity domain), functions by
    :func:`_func_key`; other objects by their type name only."""
    import dataclasses
    import enum
    import functools

    if depth > _MAX_DEPTH:
        return ["deep", type(v).__qualname__]
    if v is None or isinstance(v, (bool, int, float, complex, str, bytes)):
        return [type(v).__name__, repr(v)]
    if isinstance(v, enum.Enum):
        return ["enum", type(v).__qualname__, _value_key(v.value, depth + 1)]
    if isinstance(v, np.ndarray):
        if v.dtype.hasobject:
            return ["ndarray", "object", list(v.shape),
                    [_value_key(x, depth + 1) for x in v.ravel().tolist()]]
        return ["ndarray", v.dtype.str, list(v.shape),
                hashlib.sha256(np.ascontiguousarray(v).tobytes()).hexdigest()]
    if isinstance(v, np.generic):
        return [type(v).__name__, repr(v.item())]
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return ["dataclass", type(v).__module__, type(v).__qualname__,
                [[f.name, _value_key(getattr(v, f.name), depth + 1)]
                 for f in dataclasses.fields(v)]]
    if isinstance(v, (tuple, list)):
        return [type(v).__name__, [_value_key(x, depth + 1) for x in v]]
    if isinstance(v, (set, frozenset)):
        return [type(v).__name__, sorted(json.dumps(_value_key(x, depth + 1)) for x in v)]
    if isinstance(v, Mapping):
        return ["dict", [[_value_key(k, depth + 1), _value_key(x, depth + 1)]
                         for k, x in v.items()]]
    if isinstance(v, functools.partial):
        return ["partial", _value_key(v.func, depth + 1), _value_key(v.args, depth + 1),
                _value_key(v.keywords, depth + 1)]
    if isinstance(v, (staticmethod, classmethod)):
        return [type(v).__name__, _value_key(v.__func__, depth + 1)]
    if isinstance(v, property):
        return ["property", [_value_key(f, depth + 1) for f in (v.fget, v.fset, v.fdel)]]
    if getattr(v, "__code__", None) is not None:
        return _func_key(v, depth)
    wrapped = getattr(v, "__wrapped__", None)  # e.g. functools.lru_cache
    if wrapped is not None:
        return ["wrapper", type(v).__qualname__, _value_key(wrapped, depth + 1)]
    if isinstance(v, type):
        return ["type", v.__module__, v.__qualname__]
    return ["object", type(v).__module__, type(v).__qualname__]


#: Class-dict entries that are interpreter bookkeeping, not behaviour. ``__slotnames__`` is a
#: cache that ``copyreg`` adds to a class the first time one of its instances is copied or
#: pickled: hashing it made the fingerprint depend on what the process had done before
#: (found by the parallel gate; ``tests/test_solvers_r5_fixes.py``).
_CLASS_KEY_SKIP = frozenset({"__dict__", "__weakref__", "__doc__", "__module__", "__qualname__",
                             "__firstlineno__", "__static_attributes__", "__slotnames__"})


def _class_key(cls: type) -> Any:
    return [cls.__module__, cls.__qualname__,
            [[k, _value_key(v)] for k, v in sorted(vars(cls).items())
             if k not in _CLASS_KEY_SKIP]]


def _reachable_modules(roots: Sequence[str]) -> list[str]:
    """``roots`` and every AeroForge module reachable from them through module globals."""
    import importlib
    import sys
    import types

    seen: set[str] = set()
    stack = list(roots)
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        mod = sys.modules.get(name) or importlib.import_module(name)
        for v in vars(mod).values():
            m = v.__name__ if isinstance(v, types.ModuleType) else getattr(v, "__module__", None)
            if isinstance(m, str) and m.startswith("aeroforge.") and m not in seen:
                stack.append(m)
    return sorted(seen)


def implementation_fingerprint(adapter: Any) -> str:
    """sha256 of the code and data that turn an input into an adapter result.

    Covers, read at call time (so a change made at run time is seen as well):

    * the adapter's class hierarchy, every attribute (methods with their defaults and
      closures, the ``Manifest`` with its validity domain and limitations, constants);
    * every member of the AeroSandbox adapter modules (translation, shared plumbing, adapters,
      table builder) and of every AeroForge module they reach (``aeroforge.solvers.base``,
      ``registry``, ``execution``): functions by code, defaults and closures, classes by
      their attributes, data by value (nested containers, arrays, dataclasses, enums);
    * the identity of the solver distributions (:func:`dependency_identity`: AeroSandbox and
      NeuralFoil by the content of every installed file, CasADi, NumPy and SciPy by their
      ``RECORD``).

    Bytecode is Python-version specific, so the fingerprint also changes across interpreter
    versions (conservative: a cache miss, never a stale hit). Not covered: a third-party
    function replaced in memory (monkeypatched) with an unchanged installation.
    """
    import sys
    import types

    parts: list[Any] = [ADAPTER_VERSION, list(sys.version_info[:2])]
    for cls in type(adapter).__mro__:
        if cls is not object:
            parts.append(_class_key(cls))
    for name in _reachable_modules(sorted({*_FINGERPRINT_MODULES, type(adapter).__module__})):
        mod = sys.modules[name]
        members = []
        for k, v in sorted(vars(mod).items()):
            if (k.startswith("__") or isinstance(v, types.ModuleType)
                    or (name, k) in _FINGERPRINT_EXCLUDE):
                continue
            if isinstance(v, type):
                # classes are keyed in full where they are defined; elsewhere by name
                key = _class_key(v) if v.__module__ == name else _value_key(v)
            else:
                key = _value_key(v)
            members.append([k, key])
        parts.append([name, members])
    parts.append(["dependencies", dependency_identity()])
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


# --------------------------------------------------------------------------------------------
# Kink (mitre) sections and solver-side re-representation
# --------------------------------------------------------------------------------------------


def _yz_unit(v: np.ndarray) -> np.ndarray:
    d = np.array([0.0, float(v[1]), float(v[2])])
    n = float(np.linalg.norm(d))
    if n == 0.0:
        raise SolverInputError("lifting surface has a panel with zero y–z extent")
    return d / n


#: ``s − 1`` below which a cross-section is not a kink: ``1/cos(κ/2) − 1 ≈ κ²/8``, so this is
#: κ ≈ 3e-6 rad, far below any intended kink and far above the round-off of the y–z directions
#: of collinear panels (~1e-16), which would otherwise perturb collinear xsecs by round-off.
KINK_TOL = 1e-12


def kink_stretch(les: Sequence[Any]) -> list[float]:
    """``s = 1/cos(κ/2)`` at every cross-section (1 at the ends), κ the turn between the y–z
    directions of the adjacent panels: AeroSandbox's normal stretch at an interior xsec
    (``Wing._compute_frame_of_WingXSec``: ``z_scale = √(2/(1 + cos κ))``), and the geometry
    module's mitre stretch (``loft.py``, joints)."""
    pts = [np.asarray(p, dtype=float) for p in les]
    out = [1.0] * len(pts)
    for k in range(1, len(pts) - 1):
        c = float(np.dot(_yz_unit(pts[k] - pts[k - 1]), _yz_unit(pts[k + 1] - pts[k])))
        if 1.0 + c <= 0.0:  # #46: the trace turns back on itself (κ = 180° to round-off)
            raise SolverInputError(
                f"lifting surface turns back on itself at section {k}: its leading-edge trace "
                "reverses direction in the y–z plane (kink 180° to round-off), so the mitre "
                "section is unbounded. Enter the sections in order along the span")
        out[k] = math.sqrt(2.0 / (1.0 + c))
    return out


def mitre_section(twist_deg: float, chord: float, s: float) -> tuple[float, float]:
    """AeroSandbox ``(twist [deg], chord)`` of a kink xsec whose LE and TE are those of the
    geometry module's mitre section ``M`` of a panel section ``(θ, c)``.

    The geometry module (``loft.py``, joints) keeps θ in each adjacent panel's own plane and
    maps the panel section into the mitre plane: the component along x̂ is kept, the component
    along the panel's û₀ is stretched by ``s = 1/cos(κ/2)`` and laid along the bisector's û₀.
    The panel TE ``c (cos θ x̂ − sin θ û₀)`` becomes ``c (cos θ x̂ − s sin θ û_b)``. AeroSandbox
    rotates its chord about the bisector: TE ``c' (cos θ' x̂ − sin θ' û_b)``. Equal for
    ``tan θ' = s tan θ`` and ``c' = c √(cos²θ + s² sin²θ)``. A point (X, Y) off the chord line
    is then off by ``c Y sin θ (s² − 1)`` along x̂ (AeroSandbox stretches the normal of the
    rotated frame, the mitre the normal of the unrotated one).
    """
    th = math.radians(twist_deg)
    return (math.degrees(math.atan(s * math.tan(th))),
            chord * math.sqrt(math.cos(th) ** 2 + (s * math.sin(th)) ** 2))


def panel_section(twist_deg: float, chord: float, s: float) -> tuple[float, float]:
    """Inverse of :func:`mitre_section`: the panel section ``(θ [deg], c)`` whose mitre is the
    given AeroSandbox kink xsec."""
    th = math.radians(twist_deg)
    tp = math.atan(math.tan(th) / s)
    return math.degrees(tp), chord * math.cos(th) / math.cos(tp)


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
    translation_version : int or None
        ``translate.TRANSLATION_VERSION`` when the airplane was translated from a canonical
        model, else None (native AeroSandbox input).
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
    flags: list[Any] = field(default_factory=list)  # aeroforge.solvers.base.ResultFlag
    translation_version: int | None = None
