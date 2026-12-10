"""Canonical aircraft model → AeroSandbox geometry (phase 2 ``translate``).

Mapping (canonical model: docs/modules/model.md; conventions: docs/conventions.md):

* Frames: canonical positions are in the structural frame (x aft, y right, z up), which *is*
  AeroSandbox's geometry frame → coordinates pass through unchanged.
* ``geometry.wings[id]`` → ``asb.Wing(name=id, symmetric=…)``; each ``WingSection`` →
  ``asb.WingXSec(xyz_le=leading_edge, chord, twist=degrees(twist))``. Both define twist as a
  LE-up rotation about the local spanwise axis through the leading edge (AeroSandbox uses the
  y–z-projected direction to the next section, bisected at interior sections).
* ``airfoils`` → ``asb.Airfoil('nacaXXXX[X]')`` or ``asb.Airfoil(coordinates=…)``.
* ``ControlSurface`` (span range ``eta_start..eta_end`` in y–z arc length) → AeroSandbox
  surfaces live on whole panels (between consecutive cross-sections), so cross-sections are
  inserted at the η boundaries (linear loft: LE, chord and twist interpolated; airfoil blended
  by AeroSandbox's ``blend_with_another_airfoil`` when the neighbours differ). Every panel
  inside the range gets ``asb.ControlSurface(name=<id>, symmetric=(mirror=='symmetric'),
  hinge_point=1 − chord_fraction)``. The deflection sign is not assumed: it is inferred from
  the section frame by :func:`~aeroforge.solvers.aero._asb.infer_binding` when bound.
* ``geometry.bodies`` → ``asb.Fuselage`` with ``FuselageXSec(xyz_c=center, width, height,
  shape)``; ellipse → shape 2, superellipse → its exponent (same |2y/w|^n + |2z/h|^n = 1
  definition); rectangle → shape 10 (AeroSandbox's docstring: "a high value of, say, 10, will
  get you a square-ish shape"; area deficit Γ(1.1)²/Γ(1.2) − 1 = −1.4 %), with a warning.
* Rotors, landing gear, engines and nacelle thrust are not aerodynamic inputs of these
  methods and are reported as ignored.
* Reference values: ``geometry.reference`` if present, else the main wing's derived span, area
  and mean aerodynamic chord (``aeroforge.model.derived``). Moment reference: explicit
  argument, else ``geometry.reference.moment_reference``, else the main-wing MAC quarter-chord
  point (warning).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from aeroforge.solvers.aero._asb import CONTROL_ROLES, Reference
from aeroforge.solvers.base import SolverInputError

#: AeroSandbox fuselage ``shape`` used for canonical rectangular stations (see module doc).
RECTANGLE_SHAPE = 10.0


@dataclass
class Translated:
    """Result of :func:`aircraft_to_asb`."""

    airplane: Any  # aerosandbox.Airplane
    reference: Reference
    control_surfaces: dict[str, list[str]]  # role or surface id → AeroSandbox surface names
    warnings: list[str] = field(default_factory=list)


def _asb_airfoil(aircraft: Any, key: str):
    import aerosandbox as asb

    af = aircraft.airfoils.get(key)
    if af is None:  # pragma: no cover - the model validates cross-references
        raise SolverInputError(f"airfoil {key!r} not defined")
    if af.naca is not None:
        return asb.Airfoil(name=f"naca{af.naca}")
    return asb.Airfoil(name=key, coordinates=np.asarray(af.coordinates, dtype=float))


def _arc_eta(sections: Sequence[Any]) -> np.ndarray:
    """Normalised y–z arc length of the LE trace at each section (``section_eta`` measure)."""
    le = np.array([s.leading_edge for s in sections], dtype=float)
    seg = np.hypot(np.diff(le[:, 1]), np.diff(le[:, 2]))
    s = np.concatenate([[0.0], np.cumsum(seg)])
    return s / s[-1]


def _wing_to_asb(aircraft: Any, wid: str, wing: Any, warnings: list[str]):
    import aerosandbox as asb

    secs = list(wing.sections)
    eta = _arc_eta(secs)
    # breakpoints: existing sections plus control-surface η limits
    cuts = set(np.round(eta, 15).tolist())
    for cs in wing.control_surfaces.values():
        cuts.update([float(cs.eta_start), float(cs.eta_end)])
    cuts_sorted = sorted(cuts)
    xsecs = []
    for e in cuts_sorted:
        j = int(np.searchsorted(eta, e, side="right") - 1)
        j = min(max(j, 0), len(secs) - 2)
        e0, e1 = eta[j], eta[j + 1]
        t = 0.0 if e1 == e0 else (e - e0) / (e1 - e0)
        t = min(max(t, 0.0), 1.0)
        a, b = secs[j], secs[j + 1]
        le = (1 - t) * np.asarray(a.leading_edge) + t * np.asarray(b.leading_edge)
        chord = (1 - t) * a.chord + t * b.chord
        twist = (1 - t) * a.twist + t * b.twist
        af_a = _asb_airfoil(aircraft, a.airfoil)
        if t in (0.0, 1.0) or a.airfoil == b.airfoil:
            af = af_a if t < 1.0 else _asb_airfoil(aircraft, b.airfoil)
        else:
            af = af_a.blend_with_another_airfoil(_asb_airfoil(aircraft, b.airfoil),
                                                 blend_fraction=t)
        xsecs.append(asb.WingXSec(xyz_le=le.tolist(), chord=float(chord),
                                  twist=math.degrees(twist), airfoil=af))
    # attach control surfaces to panels whose η-midpoint lies inside the surface range
    for i in range(len(xsecs) - 1):
        mid = 0.5 * (cuts_sorted[i] + cuts_sorted[i + 1])
        for cid, cs in wing.control_surfaces.items():
            if cs.eta_start <= mid <= cs.eta_end:
                xsecs[i].control_surfaces.append(asb.ControlSurface(
                    name=cid, symmetric=(cs.mirror == "symmetric"),
                    hinge_point=1.0 - float(cs.chord_fraction), deflection=0.0))
    if not wing.symmetric:
        for cid, cs in wing.control_surfaces.items():
            if cs.mirror == "antisymmetric":
                warnings.append(f"{wid}.{cid}: antisymmetric mirror ignored on a non-mirrored "
                                "surface")
    return asb.Wing(name=wid, symmetric=bool(wing.symmetric), xsecs=xsecs)


def _body_to_asb(bid: str, body: Any, warnings: list[str]):
    import aerosandbox as asb

    xs = []
    for st in body.stations:
        if st.shape == "ellipse":
            shape = 2.0
        elif st.shape == "superellipse":
            shape = float(st.exponent)
        else:
            shape = RECTANGLE_SHAPE
            msg = (f"body {bid}: rectangular stations approximated by superellipse n=10 "
                   "(area -1.4 %)")
            if msg not in warnings:
                warnings.append(msg)
        xs.append(asb.FuselageXSec(xyz_c=list(st.center), width=float(st.width),
                                   height=float(st.height), shape=shape))
    return asb.Fuselage(name=bid, xsecs=xs)


def aircraft_to_asb(aircraft: Any, moment_ref_struct: Sequence[float] | None = None) -> Translated:
    """Translate a canonical :class:`aeroforge.model.Aircraft` into an ``asb.Airplane``.

    Raises
    ------
    SolverInputError
        No lifting surfaces, no main wing and no declared reference values, or a control-surface
        id that collides with a different control role name.
    """
    import aerosandbox as asb

    from aeroforge.model import derived

    geo = aircraft.geometry
    warnings: list[str] = []
    if not geo.wings:
        raise SolverInputError("aircraft has no lifting surfaces (geometry.wings is empty)")
    wings = [_wing_to_asb(aircraft, wid, w, warnings) for wid, w in geo.wings.items()]
    bodies = [_body_to_asb(bid, b, warnings) for bid, b in geo.bodies.items()]
    if geo.rotors:
        warnings.append(f"rotors {sorted(geo.rotors)} ignored (no slipstream/rotor model)")

    mains = [w for w in geo.wings.values() if w.role == "main_wing"]
    if geo.reference is not None:
        S, b, c = geo.reference.area, geo.reference.span, geo.reference.chord
        mref_default = tuple(geo.reference.moment_reference)
    elif mains:
        mw = mains[0]
        S, b, c = derived.planform_area(mw), derived.span(mw), derived.mean_aerodynamic_chord(mw)
        le = derived.mac_leading_edge(mw)
        mref_default = (le[0] + 0.25 * c, 0.0, le[2])
        if moment_ref_struct is None:
            warnings.append("moment reference defaulted to the main-wing MAC quarter chord "
                            f"{tuple(round(v, 6) for v in mref_default)} m (structural)")
    else:
        raise SolverInputError("need geometry.reference or a wing with role 'main_wing'")
    mref = tuple(float(v) for v in (moment_ref_struct if moment_ref_struct is not None
                                    else mref_default))
    ref = Reference(S=float(S), b=float(b), cbar=float(c), moment_ref_struct=mref)  # type: ignore[arg-type]

    airplane = asb.Airplane(name=aircraft.meta.name, xyz_ref=list(mref), wings=wings,
                            fuselages=bodies, s_ref=ref.S, b_ref=ref.b, c_ref=ref.cbar)

    # control bindings: by role (all surfaces of that kind) and by surface id
    surfaces: dict[str, list[str]] = {}
    for wid, w in geo.wings.items():
        for cid, cs in w.control_surfaces.items():
            if cs.kind in CONTROL_ROLES:
                surfaces.setdefault(cs.kind, []).append(cid)
            else:
                warnings.append(f"{wid}.{cid}: control kind {cs.kind!r} has no aero-table role "
                                "(contract roles: elevator, aileron, rudder, flap); not bound")
    for w in geo.wings.values():
        for cid, cs in w.control_surfaces.items():
            if cs.kind not in CONTROL_ROLES:
                continue
            if cid in CONTROL_ROLES and cid != cs.kind:
                raise SolverInputError(f"control id {cid!r} collides with role {cid!r} but is "
                                       f"a {cs.kind}")
            if cid not in CONTROL_ROLES:
                surfaces[cid] = [cid]
    return Translated(airplane=airplane, reference=ref, control_surfaces=surfaces,
                      warnings=warnings)


def surface_roles(aircraft: Any) -> dict[str, str]:
    """Canonical control-surface id → kind."""
    return {cid: cs.kind for w in aircraft.geometry.wings.values()
            for cid, cs in w.control_surfaces.items()}
