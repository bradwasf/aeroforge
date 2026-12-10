"""Canonical aircraft model → AeroSandbox geometry (phase 2 ``translate``).

Mapping (canonical model: docs/modules/model.md; conventions: docs/conventions.md):

* Frames: canonical positions are in the structural frame (x aft, y right, z up), which *is*
  AeroSandbox's geometry frame → coordinates pass through unchanged.
* ``geometry.wings[id]`` → ``asb.Wing(name=id, symmetric=…)``; each ``WingSection`` →
  ``asb.WingXSec(xyz_le=leading_edge, chord, twist=degrees(twist))``. Both define twist as a
  LE-up rotation about the local spanwise axis through the leading edge (AeroSandbox uses the
  y–z-projected direction to the next section, bisected at interior sections).
* Mirroring (re-check defect R1): a surface marked ``symmetric`` whose leading-edge trace lies
  in the plane of symmetry y = 0 (every section's |y_LE| ≤ :data:`IN_PLANE_TOL_REL` × its largest
  chord; e.g. a centre-line fin with the schema default ``symmetric: true``) would be reflected
  onto itself and analysed twice. It is translated **unmirrored**, with a warning and a
  structured :class:`~aeroforge.solvers.base.ResultFlag` (:data:`FLAG_IN_PLANE_MIRROR`, status
  ``"warning"``). A mirrored surface with some panels in the plane and others out of it, or
  with a leading edge on the port side (y < 0), is ambiguous and raises ``SolverInputError``.
  See :func:`mirroring`.
* ``airfoils`` → ``asb.Airfoil('nacaXXXX[X]')`` or ``asb.Airfoil(coordinates=…)``.
* ``ControlSurface`` (span range ``eta_start..eta_end`` in y–z arc length) → AeroSandbox
  surfaces live on whole panels (between consecutive cross-sections), so cross-sections are
  inserted at the η boundaries (linear loft: LE, chord and twist interpolated; airfoil blended
  by AeroSandbox's ``blend_with_another_airfoil`` when the neighbours differ). Every panel
  inside the range gets one ``asb.ControlSurface(hinge_point=1 − chord_fraction)`` per control
  channel of the surface's kind (:data:`~aeroforge.solvers.aero._asb.KIND_CHANNELS`): a single
  surface named ``<id>`` for elevator/aileron/rudder/flap, two co-located surfaces named
  ``<id>:elevator`` + ``<id>:rudder`` (ruddervator) or ``<id>:elevator`` + ``<id>:aileron``
  (elevon). AeroSandbox's ``symmetric`` flag (port half = mirror image, or negated mirror
  image) is the parity the **channel** needs (:data:`~aeroforge.solvers.aero._asb.
  CHANNEL_SYMMETRIC`; docs/conventions.md "Mirrored control surfaces"), so a rudder on mirrored
  twin fins or a V-tail moves both trailing edges left. The canonical ``mirror`` field is
  checked against it: an explicit contradiction (elevator/flap ``antisymmetric``, aileron
  ``symmetric``) is kept, so binding it raises a clear error; a rudder's ``symmetric`` is the
  schema-v1 default fill and indistinguishable from an omission, so it is translated as
  antisymmetric with a warning. The deflection sign is not assumed: it is inferred per panel
  from the section frame by :func:`~aeroforge.solvers.aero._asb.infer_binding` when bound.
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

from aeroforge.solvers.aero._asb import CHANNEL_SYMMETRIC, CONTROL_ROLES, KIND_CHANNELS, Reference
from aeroforge.solvers.base import ResultFlag, SolverInputError

#: AeroSandbox fuselage ``shape`` used for canonical rectangular stations (see module doc).
RECTANGLE_SHAPE = 10.0

#: Tolerance for "a leading-edge point lies in the plane of symmetry y = 0", relative to the
#: surface's largest chord: 1e-6 (1 µm on a 1 m chord). Well above double-precision round-off of
#: coordinates entered or interpolated in metres (~1e-16 relative), and far below any intended
#: lateral offset; a surface mirrored across a gap this small would coincide with its image.
IN_PLANE_TOL_REL = 1e-6
#: A mirrored surface whose whole leading-edge trace stays within this fraction of its largest
#: chord from y = 0 (but outside :data:`IN_PLANE_TOL_REL`) nearly coincides with its mirror
#: image; it is translated as entered, with a warning.
NEAR_PLANE_REL = 0.05
#: Structured warning code: a mirrored surface lying in y = 0 was translated unmirrored (R1).
FLAG_IN_PLANE_MIRROR = "translate.symmetric_ignored_in_plane"


@dataclass
class Translated:
    """Result of :func:`aircraft_to_asb`."""

    airplane: Any  # aerosandbox.Airplane
    reference: Reference
    #: control key (role, canonical surface id, or ``<id>:<channel>`` for mixed surfaces) →
    #: AeroSandbox surface names
    control_surfaces: dict[str, list[str]]
    warnings: list[str] = field(default_factory=list)
    #: control key → channel role (elevator, aileron, rudder, flap)
    control_roles: dict[str, str] = field(default_factory=dict)
    #: structured caveats of the translation (status ``"warning"``), copied to the result flags
    flags: list[ResultFlag] = field(default_factory=list)


def mirroring(wid: str, wing: Any, warnings: list[str], flags: list[ResultFlag]) -> bool:
    """AeroSandbox ``symmetric`` flag for a canonical wing (re-check defect R1).

    Each section's leading edge is classified as *in the plane* when
    ``|y_LE| ≤ IN_PLANE_TOL_REL · max(chord)``; a panel (consecutive sections) is in the plane
    when both its ends are. For a wing with ``symmetric = True``:

    * every panel in the plane → the surface coincides with its own mirror image (a centre-line
      fin, a ventral strake); mirroring would analyse it twice, so it is translated
      **unmirrored**, with a warning and a :data:`FLAG_IN_PLANE_MIRROR` flag;
    * some panels in the plane and some out of it (e.g. a centre-line fin continuing into an
      outboard surface), or any leading edge at ``y < −tol`` (the half crosses the plane) →
      ``SolverInputError``: mirroring would duplicate part of the surface or overlap it with its
      image, and which part was meant to be mirrored cannot be inferred;
    * otherwise the surface is mirrored. A root section on y = 0 is the normal case (one end of
      the root panel only). If the whole trace stays within ``NEAR_PLANE_REL · max(chord)`` of
      the plane the halves nearly coincide, which is warned about but translated as entered.

    Twist can move a root section's trailing edge across y = 0 on a dihedral surface; the
    leading-edge trace defines the planform's side (the canonical model requires y_LE ≥ 0 on
    mirrored surfaces), so trailing edges are not tested.
    """
    if not wing.symmetric:
        return False
    y = np.array([float(s.leading_edge[1]) for s in wing.sections])
    cmax = max(float(s.chord) for s in wing.sections)
    tol = IN_PLANE_TOL_REL * cmax
    if np.any(y < -tol):
        raise SolverInputError(
            f"wing {wid!r} is mirrored (symmetric=True) but sections "
            f"{np.flatnonzero(y < -tol).tolist()} have leading edges at y < 0: the defined half "
            "crosses the plane of symmetry and would overlap its mirror image; define the "
            "starboard half only, or set symmetric=false and enter both halves")
    on = np.abs(y) <= tol
    in_plane = on[:-1] & on[1:]
    if in_plane.all():
        msg = (f"{wid}: symmetric=True ignored — the surface lies in the plane of symmetry "
               f"y = 0 (|y_LE| ≤ {tol:.3g} m for every section) and would coincide with its "
               "mirror image, analysing it twice; translated unmirrored (set symmetric: false "
               "for centre-line surfaces)")
        warnings.append(msg)
        flags.append(ResultFlag(FLAG_IN_PLANE_MIRROR, msg, (), status="warning"))
        return False
    if in_plane.any():
        raise SolverInputError(
            f"wing {wid!r} is mirrored (symmetric=True) but panels "
            f"{np.flatnonzero(in_plane).tolist()} lie in the plane of symmetry y = 0 while "
            f"panels {np.flatnonzero(~in_plane).tolist()} do not: mirroring would analyse the "
            "in-plane part twice; split it into an unmirrored centre-line surface "
            "(symmetric: false) and a mirrored one")
    if float(np.max(np.abs(y))) < NEAR_PLANE_REL * cmax:
        warnings.append(
            f"{wid}: mirrored surface lies within {np.max(np.abs(y)):.3g} m of the plane of "
            "symmetry, so it nearly coincides with its mirror image; check that "
            "symmetric=True is intended")
    return True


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


def _wing_to_asb(aircraft: Any, wid: str, wing: Any, warnings: list[str],
                 flags: list[ResultFlag]):
    import aerosandbox as asb

    mirrored = mirroring(wid, wing, warnings, flags)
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
    # AeroSandbox surfaces per canonical surface: (name, symmetric flag) per channel
    asb_surfs: dict[str, list[tuple[str, bool]]] = {}
    for cid, cs in wing.control_surfaces.items():
        channels = KIND_CHANNELS.get(cs.kind)
        if channels is None:  # pragma: no cover - ControlKind is a closed Literal
            continue
        if len(channels) == 1:
            ch = channels[0]
            stated = cs.mirror == "symmetric"
            sym = stated  # unmirrored surface: the flag has no effect; passed through
            if mirrored:
                sym = CHANNEL_SYMMETRIC[ch]
                if ch == "rudder" and stated:
                    warnings.append(
                        f"{wid}.{cid}: rudder on a mirrored surface translated with "
                        "antisymmetric parity (both trailing edges move left for +δr); "
                        "mirror='symmetric' is the schema-v1 default for rudders and would "
                        "cancel the yaw moment (docs/conventions.md, 'Mirrored control "
                        "surfaces')")
                elif stated != sym:
                    sym = stated  # explicit contradiction: binding this channel will raise
            asb_surfs[cid] = [(cid, sym)]
        else:
            asb_surfs[cid] = [(f"{cid}:{ch}", CHANNEL_SYMMETRIC[ch]) for ch in channels]
    # attach control surfaces to panels whose η-midpoint lies inside the surface range
    for i in range(len(xsecs) - 1):
        mid = 0.5 * (cuts_sorted[i] + cuts_sorted[i + 1])
        for cid, cs in wing.control_surfaces.items():
            if cs.eta_start <= mid <= cs.eta_end:
                for name, sym in asb_surfs.get(cid, []):
                    xsecs[i].control_surfaces.append(asb.ControlSurface(
                        name=name, symmetric=sym,
                        hinge_point=1.0 - float(cs.chord_fraction), deflection=0.0))
    return asb.Wing(name=wid, symmetric=mirrored, xsecs=xsecs)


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
        No lifting surfaces, no main wing and no declared reference values, a control-surface
        id that collides with a different control role name, or a mirrored surface that is
        partly in the plane of symmetry or crosses it (:func:`mirroring`).
    """
    import aerosandbox as asb

    from aeroforge.model import derived

    geo = aircraft.geometry
    warnings: list[str] = []
    flags: list[ResultFlag] = []
    if not geo.wings:
        raise SolverInputError("aircraft has no lifting surfaces (geometry.wings is empty)")
    wings = [_wing_to_asb(aircraft, wid, w, warnings, flags) for wid, w in geo.wings.items()]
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

    # control bindings: by role (every surface channel of that role, mixed surfaces included)
    # and by surface id (single-channel kinds) or "<id>:<channel>" (elevon, ruddervator)
    surfaces: dict[str, list[str]] = {}
    roles: dict[str, str] = {r: r for r in CONTROL_ROLES}
    for w in geo.wings.values():
        for cid, cs in w.control_surfaces.items():
            channels = KIND_CHANNELS[cs.kind]
            if len(channels) == 1 and cid in CONTROL_ROLES and channels != (cid,):
                raise SolverInputError(f"control id {cid!r} collides with role {cid!r} but is "
                                       f"a {cs.kind}")
            for ch in channels:
                name = cid if len(channels) == 1 else f"{cid}:{ch}"
                surfaces.setdefault(ch, []).append(name)
                if name not in CONTROL_ROLES:
                    surfaces[name] = [name]
                    roles[name] = ch
    roles = {k: v for k, v in roles.items() if k in surfaces}
    return Translated(airplane=airplane, reference=ref, control_surfaces=surfaces,
                      warnings=warnings, control_roles=roles, flags=flags)


def surface_roles(aircraft: Any) -> dict[str, str]:
    """Canonical control-surface id → kind (``elevon``/``ruddervator`` are two channels; see
    :attr:`Translated.control_roles` for the binding keys)."""
    return {cid: cs.kind for w in aircraft.geometry.wings.values()
            for cid, cs in w.control_surfaces.items()}
