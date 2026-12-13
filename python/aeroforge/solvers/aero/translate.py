"""Canonical aircraft model → AeroSandbox geometry (phase 2 ``translate``).

Mapping (canonical model: docs/modules/model.md; conventions: docs/conventions.md):

* Frames: canonical positions are in the structural frame (x aft, y right, z up), which *is*
  AeroSandbox's geometry frame → coordinates pass through unchanged.
* ``geometry.wings[id]`` → ``asb.Wing(name=id, symmetric=…)``; each ``WingSection`` →
  ``asb.WingXSec(xyz_le=leading_edge, chord, twist=degrees(twist))``. Both define twist as a
  LE-up rotation about the local spanwise axis through the leading edge (AeroSandbox uses the
  y–z-projected direction to the next section, bisected at interior sections).
* Kink sections (round-3 defect N5): at an interior section where the y–z direction turns by
  κ, the geometry module joins the two panels in the mitre plane and keeps the twist θ in each
  panel's own plane; AeroSandbox rotates the xsec about the bisector. The kink xsec is emitted
  with ``tan θ' = tan θ / cos(κ/2)`` and ``c' = c √(cos²θ + sin²θ / cos²(κ/2))``
  (:func:`~aeroforge.solvers.aero._asb.mitre_section`), so its LE and TE are the geometry's
  mitre section. AeroBuildup uses the xsecs as given; VortexLatticeMethod and LiftingLine
  interpolate twist into the panels, so their adapters re-mesh the panels from the panel-frame
  values (``asb3d``, "solver input").
* Section orientation (geometry-recheck defect RC1): "up" is the geometry module's
  ``û₀ = σ (x̂ × ŝ)`` (docs/modules/geometry.md, "Lofting"), with σ = sign(ŝ_y) of the first
  panel that is not vertical (|ŝ_y| > :data:`VERTICAL_TOL`), else sign(ŝ_z) (:func:`up_sign`).
  AeroSandbox's section frame is ``zg = x̂ × ŝ_asb`` with ŝ_asb the direction of increasing
  xsec index, i.e. it always has σ = +1. When σ = −1 (a single surface whose first
  non-vertical panel runs toward −y, a ventral fin, a surface defined starboard tip → port tip)
  AeroSandbox's normal is therefore −û₀, and the section is emitted **mirrored about its chord
  line**: airfoil ``y → −y`` (``Airfoil.scale(1, −1)``, renamed ``<name>~flipped``) and
  ``twist → −twist``. With ``xg = cos(−θ) x̂ − sin(−θ)(−û₀) = ĉ`` and ``zg = −û`` every
  section point ``LE + c(X xg + (−Y) zg) = LE + c(X ĉ + Y û)`` is the geometry module's.
  The xsec order (root first, as entered) is kept on purpose: AeroBuildup takes the taper
  ratio and the mean sweep from ``xsecs[0]`` → ``xsecs[-1]``, so reversing the order instead
  (the other exact fix of the section shape) would flip the sweep sign and invert the taper
  (measured: ΔCm = −0.56 on a 31°-swept −y wing). Before the fix such a surface was analysed
  with opposite camber and twist (TE off by 2c sin θ).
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

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from aeroforge.solvers.aero._asb import (
    CHANNEL_SYMMETRIC,
    CONTROL_ROLES,
    KIND_CHANNELS,
    KINK_TOL,
    Reference,
    kink_stretch,
    mitre_section,
)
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
#: image. It is rejected as ambiguous (round-3 defect N1): analysed as entered it counts the
#: surface twice (side force ×2.00 AeroBuildup, ×1.35 LiftingLine at 1.1e-6 c), and whether a
#: centre-line surface or a twin pair is meant cannot be inferred.
NEAR_PLANE_REL = 0.05
#: Structured warning code: a mirrored surface lying in y = 0 was translated unmirrored (R1).
FLAG_IN_PLANE_MIRROR = "translate.symmetric_ignored_in_plane"
#: Version of the canonical model → AeroSandbox mapping. It is part of the aero-table inputs
#: hash of canonical models (``database.build_aero_table``) and of the adapter result settings,
#: so results of an older mapping are never mistaken for current ones.
#: 1: initial; 2: section orientation σ of the geometry module (geometry re-check RC1);
#: 3: mitre sections at kinks (round-3 N5) and rejection of near-plane mirrored surfaces (N1);
#: 4: folded surfaces (#46) rejected, or flagged with ``allow_uncored_overlap``;
#: 5: the mapping in this module is unchanged. The bump marks #81 (PR #99), whose change is in
#: ``_asb.apply_controls``: control deflections are taken as rotations about the hinge axis
#: (docs/conventions.md) and converted to the streamwise section deflection AeroSandbox applies
#: (``_asb.streamwise_deflection``). This version is part of the canonical aero-table inputs
#: hash, so bumping it invalidates canonical tables built with the old control convention (the
#: adapter results carry ``_asb.ADAPTER_VERSION`` 5 for the same reason). Reworded for #103.
TRANSLATION_VERSION = 5
#: Structured warning code: a surface lies over itself (its sections fold back; #46, the AVL
#: path's N1g/N1h rule, :func:`aeroforge.solvers.aero.avl.surface_self_overlap`).
FLAG_FOLDED_SURFACE = "translate.folded_surface"
#: Consequence stated in the #46 warning of the AeroSandbox path. Measured (see
#: docs/modules/aero-adapters.md "Folded and near-vertical surfaces", data in
#: ``validation/reports/aero46-fold-asb.json``): a mirrored chord-1 wing with sections at
#: y = 0, 4, 2 (tip 0.01 c above the panel below) gives VLM CL −1.46, CD −0.148, lifting line
#: CD −0.54, AeroBuildup CL 0.70, against 0.41 / 0.0066, 0.014 and 0.43 for the same planform
#: in order (α 5°); the exact fold divides by zero in all three.
FOLD_ASB_NOTE = ("AeroSandbox's VLM, lifting line and AeroBuildup solve both parts as given, "
                 "and give non-physical results (measured, #46: VLM CL −1.46 and CD < 0, "
                 "lifting-line CD −0.54, AeroBuildup CL 0.70, against 0.41 / 0.0066 / 0.43 for "
                 "the same planform in order)")
#: A panel whose unit y–z direction has ``|ŝ_y|`` at or below this counts as vertical for
#: :func:`up_sign`. Identical to the geometry module's threshold (``loft._VERTICAL_TOL``), so
#: both modules put the inherent orientation jump at exactly the same place.
VERTICAL_TOL = 1e-12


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
    #: ids of surfaces that lie over themselves (#46; :data:`FLAG_FOLDED_SURFACE`): the
    #: adapter rejects the run unless ``options["allow_uncored_overlap"]``
    folded: list[str] = field(default_factory=list)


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
    * the whole trace within ``NEAR_PLANE_REL · max(chord)`` of the plane (but not in it) →
      ``SolverInputError`` (round-3 defect N1): the halves nearly coincide, the surface would be
      counted twice, and a centre-line surface cannot be told from a twin pair;
    * otherwise the surface is mirrored. A root section on y = 0 is the normal case (one end of
      the root panel only).

    Twist or camber can move a root section's trailing edge or camber line across y = 0 on a
    dihedral surface; the leading-edge trace defines the planform's side (the canonical model
    requires y_LE ≥ 0 on mirrored surfaces), so those points are not tested here. The vortex
    methods re-represent such a root as the geometry module's mitre joint (round-3 defect N3,
    ``asb3d.unfold_mirrored_root``).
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
        raise SolverInputError(
            f"wing {wid!r} is mirrored (symmetric=True) but its whole leading edge lies within "
            f"{np.max(np.abs(y)):.3g} m (< {NEAR_PLANE_REL:g} × its largest chord) of the "
            "plane of symmetry y = 0: it is mirrored into two nearly coincident copies, which "
            "would be analysed as two surfaces (about twice the side force and area). Whether "
            "one centre-line surface or a twin pair is meant cannot be inferred: set "
            "symmetric: false for a single centre-line surface, or move the starboard copy "
            "to its real lateral position")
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


def up_sign(sections: Sequence[Any]) -> float:
    """σ of the section up vector ``û₀ = σ (x̂ × ŝ)`` of a lifting surface (geometry rule).

    ŝ is the unit y–z direction of each panel (consecutive leading edges, root → tip as
    entered). σ = sign(ŝ_y) of the first panel with ``|ŝ_y| > VERTICAL_TOL``, so that û₀ has a
    positive z component there for surfaces defined toward +y or −y alike; if every panel is
    vertical, σ = sign(ŝ_z), giving û₀ = −ŷ (upper side to port) for fins pointing up or down.
    This is the rule of the geometry module (``aeroforge.geometry.loft._up_sign``,
    docs/modules/geometry.md "Lofting"), reimplemented here so that aero and geometry describe
    the same section shape.

    Parameters
    ----------
    sections
        Canonical ``WingSection`` objects (``leading_edge`` in m, structural frame).

    Returns
    -------
    float
        +1.0 or −1.0.
    """
    dirs = []
    for a, b in itertools.pairwise(sections):
        d = np.array([0.0, float(b.leading_edge[1]) - float(a.leading_edge[1]),
                      float(b.leading_edge[2]) - float(a.leading_edge[2])])
        n = float(np.linalg.norm(d))
        if n == 0.0:  # pragma: no cover - the model rejects zero y–z separation
            raise SolverInputError("lifting surface has a panel with zero y–z extent")
        dirs.append(d / n)
    for d in dirs:
        if abs(d[1]) > VERTICAL_TOL:
            return 1.0 if d[1] > 0.0 else -1.0
    return 1.0 if dirs[0][2] > 0.0 else -1.0


def _wing_to_asb(aircraft: Any, wid: str, wing: Any, warnings: list[str],
                 flags: list[ResultFlag]):
    import aerosandbox as asb

    mirrored = mirroring(wid, wing, warnings, flags)
    secs = list(wing.sections)
    eta = _arc_eta(secs)
    # RC1: σ = −1 → AeroSandbox's normal is −û₀; mirror each section about its chord line
    flip = up_sign(secs) < 0.0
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
        if flip:
            af = af.scale(1.0, -1.0)
            af.name = f"{af.name}~flipped"
            twist = -twist
        xsecs.append(asb.WingXSec(xyz_le=le.tolist(), chord=float(chord),
                                  twist=math.degrees(twist), airfoil=af))
    # N5: kink xsecs carry the geometry module's mitre section (LE and TE exact). Cuts inserted
    # inside a panel are collinear (s = 1) and unchanged.
    for x, s_k in zip(xsecs, kink_stretch([x.xyz_le for x in xsecs]), strict=True):
        if s_k > 1.0 + KINK_TOL:
            tw, ch = mitre_section(float(x.twist), float(x.chord), s_k)
            x.twist, x.chord = tw, ch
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
        id that collides with a different control role name, a mirrored surface that is
        partly in the plane of symmetry or crosses it (:func:`mirroring`), or a surface that
        lies exactly on itself (#46; a near fold is flagged and listed in ``folded``).
    """
    import aerosandbox as asb

    from aeroforge.model import derived

    geo = aircraft.geometry
    warnings: list[str] = []
    flags: list[ResultFlag] = []
    if not geo.wings:
        raise SolverInputError("aircraft has no lifting surfaces (geometry.wings is empty)")
    # #46: the AVL path's exact fold test (N1g/N1h), same thresholds, before the translation
    # (its kink mitre divides by zero on an exact fold). Imported here: avl imports this module.
    from aeroforge.solvers.aero.avl import surface_self_overlap

    folded = [wid for wid, w in geo.wings.items()
              if surface_self_overlap(wid, [(s.leading_edge, s.chord) for s in w.sections],
                                      warnings, flags, code=FLAG_FOLDED_SURFACE,
                                      consequence=FOLD_ASB_NOTE) is not None]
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
                      warnings=warnings, control_roles=roles, flags=flags, folded=folded)


def surface_roles(aircraft: Any) -> dict[str, str]:
    """Canonical control-surface id → kind (``elevon``/``ruddervator`` are two channels; see
    :attr:`Translated.control_roles` for the binding keys)."""
    return {cid: cs.kind for w in aircraft.geometry.wings.values()
            for cid, cs in w.control_surfaces.items()}
