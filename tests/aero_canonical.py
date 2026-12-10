"""Canonical-model test geometries for the AVL / AeroSandbox cross-validation.

Synthetic configurations defined here (``data_status = test_fixture``), not real aircraft.
All coordinates are in the structural frame (x aft, y right, z up), SI units, angles in rad.
"""

from __future__ import annotations

import math
from typing import Any

from aeroforge.model import Aircraft, load_aircraft

R = math.radians
_CS = {"deflection_min": -0.4, "deflection_max": 0.4}


def _doc(name: str, wings: dict[str, Any], airfoils: dict[str, Any],
         reference: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "schema_version": 1,
        "meta": {"name": f"TEST-ONLY {name}", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": wings},
        "airfoils": airfoils,
    }
    if reference is not None:
        d["geometry"]["reference"] = reference
    return d


def rectangular_wing(span: float = 10.0, chord: float = 1.0, naca: str = "0012",
                     x_ref: float = 0.25, aileron: bool = False) -> Aircraft:
    """Planar untwisted rectangular wing, AR = span/chord; moment reference at x_ref."""
    secs = [{"leading_edge": [0.0, 0.0, 0.0], "chord": chord, "airfoil": "af"},
            {"leading_edge": [0.0, span / 2, 0.0], "chord": chord, "airfoil": "af"}]
    w: dict[str, Any] = {"role": "main_wing", "symmetric": True, "sections": secs}
    if aileron:
        w["control_surfaces"] = {"ail": {"kind": "aileron", "chord_fraction": 0.25,
                                         "eta_start": 0.6, "eta_end": 1.0, **_CS}}
    ref = {"area": span * chord, "span": span, "chord": chord,
           "moment_reference": [x_ref, 0.0, 0.0]}
    return load_aircraft(_doc("rectangular wing", {"wing": w}, {"af": {"naca": naca}}, ref))


def tapered_swept_wing(x_ref: float | None = None) -> Aircraft:
    """Tapered (λ = 0.5), swept (25° LE), 4° dihedral wing with 2° washout and a flap.

    Span 10 m, root chord 1.6 m, tip chord 0.8 m, NACA 2412. Reference: S, b, MAC from the
    planform (geometry.reference omitted → derived values), moment reference at x_ref (default:
    the MAC quarter chord).
    """
    tip_x = 5.0 * math.tan(R(25.0))
    tip_z = 5.0 * math.tan(R(4.0))
    secs = [{"leading_edge": [0.0, 0.0, 0.0], "chord": 1.6, "airfoil": "af"},
            {"leading_edge": [tip_x, 5.0, tip_z], "chord": 0.8, "twist": R(-2.0),
             "airfoil": "af"}]
    w = {"role": "main_wing", "symmetric": True, "sections": secs,
         "control_surfaces": {"flp": {"kind": "flap", "chord_fraction": 0.25, "eta_start": 0.1,
                                      "eta_end": 0.5, "deflection_min": 0.0,
                                      "deflection_max": 0.6}}}
    from aeroforge.model import derived

    ac = load_aircraft(_doc("tapered swept wing", {"wing": w}, {"af": {"naca": "2412"}}))
    mw = ac.geometry.wings["wing"]
    c = derived.mean_aerodynamic_chord(mw)
    le = derived.mac_leading_edge(mw)
    xr = le[0] + 0.25 * c if x_ref is None else x_ref
    doc = _doc("tapered swept wing", {"wing": w}, {"af": {"naca": "2412"}},
               {"area": derived.planform_area(mw), "span": derived.span(mw), "chord": c,
                "moment_reference": [xr, 0.0, 0.0]})
    return load_aircraft(doc)


def conventional(x_ref: float = 0.25) -> Aircraft:
    """Wing + horizontal tail + fin with aileron, elevator and rudder.

    Same planform numbers as ``aero_geometry.conventional_airplane`` (AeroSandbox fixture):
    wing span 10 m, chords 1.6/1.3/1.0 m at y = 0/2.5/5 m, LE x = 0/0.15/0.3 m, 3° dihedral,
    NACA 2412, aileron on the outer panel (25 % chord); tail span 3.6 m, chords 0.8/0.6 m,
    LE (4.5, 0, 0.2) → (4.6, 1.8, 0.2), NACA 0012, full-span elevator (40 % chord); fin root
    (4.4, 0, 0.2) chord 1.0 → tip (4.9, 0, 1.6) chord 0.6, NACA 0012, rudder (40 % chord).
    Reference: wing area, span and MAC (computed here exactly as derived.py does).
    """
    dz = math.tan(R(3.0))
    wing = {"role": "main_wing", "symmetric": True, "sections": [
        {"leading_edge": [0.0, 0.0, 0.0], "chord": 1.6, "airfoil": "n2412"},
        {"leading_edge": [0.15, 2.5, 2.5 * dz], "chord": 1.3, "airfoil": "n2412"},
        {"leading_edge": [0.3, 5.0, 5.0 * dz], "chord": 1.0, "airfoil": "n2412"}],
        "control_surfaces": {"ail": {"kind": "aileron", "chord_fraction": 0.25,
                                     "eta_start": 0.5, "eta_end": 1.0, **_CS}}}
    htail = {"role": "horizontal_tail", "symmetric": True, "sections": [
        {"leading_edge": [4.5, 0.0, 0.2], "chord": 0.8, "airfoil": "n0012"},
        {"leading_edge": [4.6, 1.8, 0.2], "chord": 0.6, "airfoil": "n0012"}],
        "control_surfaces": {"elev": {"kind": "elevator", "chord_fraction": 0.4,
                                      "eta_start": 0.0, "eta_end": 1.0, **_CS}}}
    fin = {"role": "vertical_tail", "symmetric": False, "sections": [
        {"leading_edge": [4.4, 0.0, 0.2], "chord": 1.0, "airfoil": "n0012"},
        {"leading_edge": [4.9, 0.0, 1.6], "chord": 0.6, "airfoil": "n0012"}],
        "control_surfaces": {"rud": {"kind": "rudder", "chord_fraction": 0.4,
                                     "eta_start": 0.0, "eta_end": 1.0, **_CS}}}
    af = {"n2412": {"naca": "2412"}, "n0012": {"naca": "0012"}}
    from aeroforge.model import derived

    ac = load_aircraft(_doc("conventional", {"wing": wing, "htail": htail, "fin": fin}, af))
    mw = ac.geometry.wings["wing"]
    ref = {"area": derived.planform_area(mw), "span": derived.span(mw),
           "chord": derived.mean_aerodynamic_chord(mw), "moment_reference": [x_ref, 0.0, 0.0]}
    return load_aircraft(_doc("conventional", {"wing": wing, "htail": htail, "fin": fin}, af,
                              ref))
