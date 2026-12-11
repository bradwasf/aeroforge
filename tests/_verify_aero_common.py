"""Helpers for the independent aero-adapter verification tests (tests/verify_aero_*.py).

Written by the verification reviewer, independently of the implementation's own test helpers
(tests/aero_geometry.py, tests/aero_checks.py are deliberately not imported). All geometries are
synthetic, round-number test configurations — not models of real aircraft.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

DEG = math.pi / 180.0


def sec(le, chord, twist=0.0, airfoil="n0012") -> dict[str, Any]:
    """Canonical wing section (SI, radians, structural frame x aft / y right / z up)."""
    return {"leading_edge": [float(v) for v in le], "chord": float(chord), "twist": float(twist),
            "airfoil": airfoil}


def ctrl(kind, chord_fraction, eta_start, eta_end, **kw) -> dict[str, Any]:
    lo = 0.0 if kind == "flap" else -0.5
    return {"kind": kind, "chord_fraction": chord_fraction, "eta_start": eta_start,
            "eta_end": eta_end, "deflection_min": lo, "deflection_max": 0.5, **kw}


def aircraft(wings: dict[str, Any], reference: dict[str, Any] | None = None,
             airfoils: dict[str, Any] | None = None):
    """Validated canonical Aircraft with only the parts the aero adapters read."""
    from aeroforge.model import Aircraft

    geo: dict[str, Any] = {"wings": wings}
    if reference is not None:
        geo["reference"] = reference
    d = {"schema_version": 1,
         "meta": {"name": "verify-aero synthetic", "vehicle_class": "fixed_wing",
                  "data_status": "test_fixture"},
         "geometry": geo,
         "airfoils": airfoils or {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}}
    return Aircraft.model_validate(d)


REF = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}


def conventional(*, dihedral_deg=3.0, with_tail=True, with_fin=True, fin_mirror=None,
                 twin_fins=False):
    """Rectangular AR-10 wing (c = 1 m, LE x = 0) + optional tail at x = 4 m + fin at x = 4 m.

    Ailerons η 0.5–0.95 (25 % chord), flaps η 0.05–0.45, elevator full span (30 %), rudder full
    height (30 %). Reference: S = 10 m², b = 10 m, c̄ = 1 m, moment reference x = 0.25 m.
    """
    zt = 5.0 * math.tan(dihedral_deg * DEG)
    wings: dict[str, Any] = {
        "wing": {"role": "main_wing", "sections": [sec((0, 0, 0), 1.0), sec((0, 5, zt), 1.0)],
                 "control_surfaces": {"ail": ctrl("aileron", 0.25, 0.5, 0.95),
                                      "flp": ctrl("flap", 0.25, 0.05, 0.45)}},
    }
    if with_tail:
        wings["htail"] = {"role": "horizontal_tail",
                          "sections": [sec((4, 0, 0), 0.8), sec((4, 1.5, 0), 0.8)],
                          "control_surfaces": {"elev": ctrl("elevator", 0.3, 0.0, 1.0)}}
    if with_fin:
        rud = ctrl("rudder", 0.3, 0.0, 1.0)
        if fin_mirror is not None:
            rud["mirror"] = fin_mirror
        if twin_fins:
            wings["fin"] = {"role": "vertical_tail", "symmetric": True,
                            "sections": [sec((4, 1.5, 0), 0.9), sec((4.2, 1.5, 1.2), 0.7)],
                            "control_surfaces": {"rud": rud}}
        else:
            wings["fin"] = {"role": "vertical_tail", "symmetric": False,
                            "sections": [sec((4, 0, 0), 0.9), sec((4.2, 0, 1.2), 0.7)],
                            "control_surfaces": {"rud": rud}}
    return aircraft(wings, REF)


def run(adapter_id: str, model: Any, conditions, **settings):
    from aeroforge.solvers.registry import default_registry, execute

    return execute(default_registry().get(adapter_id), model,
                   {"conditions": conditions, **settings})


def fc(V=40.0, alpha_deg=0.0, beta_deg=0.0, **kw):
    from aeroforge.solvers.aero._asb import FlightCondition

    return FlightCondition(velocity=V, alpha=alpha_deg * DEG, beta=beta_deg * DEG, **kw)


def scalar(out, key) -> float:
    return float(np.ravel(out[key])[0])
