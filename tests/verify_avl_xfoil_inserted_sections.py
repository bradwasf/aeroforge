"""AVL deck: sections inserted at control-surface breaks between two different airfoils.

Issue #173: an inserted section took the nearer airfoil, so the deck carried the outer
section's full camber from the aileron's inner edge outward. The model's section there is the
linear blend of the two neighbouring sections' ordinates (surface loft), so its mean line is the
linear blend of their mean lines.

Oracles (neither calls the adapter's blending):

1. Deck: the mean line of each inserted section's AFILE, read as AVL reads an AFILE (average of
   the upper and lower surfaces at the same x, airutil.f GETCAM), against the blend at the
   section's span fraction of the camber AVL uses at the two neighbours: the analytic NACA
   4-digit mean line for the NACA keyword (Abbott & von Doenhoff), the same-x average of the
   ordinates for coordinate airfoils. AVL uses the camber slope only, so the mean lines are
   compared up to a constant. Tolerance 2·10⁻⁴ c (resampling; NACA 6410's maximum camber is
   6·10⁻² c).
2. Aerodynamics: undeflected controls do not change the geometry, so the wing with an aileron
   must give the same C_Lα, α_L0 and C_m(L=0) as the same wing without it, whose deck has only
   the two defining sections and which AVL interpolates itself. AVL interpolates the camber
   slope weighted by chord (amake.f SLOPEC), the loft the chord-normalised ordinates; the two
   agree only at constant chord, so this wing is untapered (same twist, sweep and airfoils).
   Tolerances: α_L0 0.02°, C_Lα 0.5 %, C_m(L=0) 0.001 — the spanwise node shift from the two
   extra sections. The check must discriminate: the nearer-airfoil deck must miss α_L0 by more
   than 5 × 0.02°. Measured (AVL 3.52, 12 × 40, NACA keyword): with the aileron α_L0 −0.0002°,
   C_m(L=0) −4·10⁻⁵ from the plain wing; with the nearer airfoil −0.386° and −0.015.
"""

from __future__ import annotations

import math
import sys
from functools import cache
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_avl_xfoil_wings import ADAPTER, naca4_coordinates, run

from aeroforge.model import load_aircraft
from aeroforge.solvers.aero.avl import aircraft_to_avl

#: Navion-like panel (root NACA 4415, tip NACA 6410, aileron η 0.659 … 0.963), metres, degrees.
ROOT_SEC = {"x_le": 2.00, "y": 0.0, "chord": 2.20, "twist_deg": 1.5, "naca": "4415"}
TIP_SEC = {"x_le": 2.27, "y": 5.08, "chord": 1.18, "twist_deg": -1.0, "naca": "6410"}
AILERON = (0.659, 0.963)
REF = {"area": 17.1, "span": 10.16, "chord": 1.74, "moment_reference": [2.5, 0.0, 0.0]}
#: Untapered variant for the aerodynamic comparison (oracle 2).
TIP_UNTAPERED = TIP_SEC | {"chord": ROOT_SEC["chord"]}
LATTICE = (12, 40)
TOL_MEAN_LINE = 2e-4
TOL = {"alpha_L0": 0.02, "CL_alpha": 0.005, "Cm_L0": 0.001}


def same_x_mean(xy: np.ndarray, x: np.ndarray) -> np.ndarray:
    i = int(np.argmin(xy[:, 0]))
    up, lo = xy[i::-1], xy[i:]
    return 0.5 * (np.interp(x, up[:, 0], up[:, 1]) + np.interp(x, lo[:, 0], lo[:, 1]))


def camber(kind: str, code: str, x: np.ndarray) -> np.ndarray:
    if kind == "coords":
        return same_x_mean(np.array(naca4_coordinates(code, 161)), x)
    m, p = int(code[0]) / 100, int(code[1]) / 10
    return np.where(x < p, m / p**2 * (2 * p * x - x**2),
                    m / (1 - p)**2 * (1 - 2 * p + 2 * p * x - x**2))


def aircraft(kind: str, sections: list[dict], aileron: bool) -> object:
    afs = {f"n{s['naca']}": ({"naca": s["naca"]} if kind == "naca"
                             else {"coordinates": naca4_coordinates(s["naca"])})
           for s in sections}
    w: dict = {"role": "main_wing", "symmetric": True, "sections": [
        {"leading_edge": [s["x_le"], s["y"], 0.0], "chord": s["chord"],
         "twist": math.radians(s["twist_deg"]), "airfoil": f"n{s['naca']}"} for s in sections]}
    if aileron:
        w["control_surfaces"] = {"ail": {"kind": "aileron", "chord_fraction": 0.24,
                                         "eta_start": AILERON[0], "eta_end": AILERON[1],
                                         "deflection_min": -0.35, "deflection_max": 0.35}}
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "inserted-sections", "data_status": "public_reference",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {"wing": w}, "reference": REF}, "airfoils": afs})


def at(eta: float, tip: dict, naca: str) -> dict:
    return {k: (1 - eta) * ROOT_SEC[k] + eta * tip[k]
            for k in ("x_le", "y", "chord", "twist_deg")} | {"naca": naca}


@pytest.mark.parametrize("kind", ["naca", "coords"])
def test_inserted_sections_carry_the_blended_mean_line(kind: str) -> None:
    deck = aircraft_to_avl(aircraft(kind, [ROOT_SEC, TIP_SEC], aileron=True))
    (surf,) = deck.surfaces
    secs = sorted(surf.sections, key=lambda s: s.le[1])
    # the two aileron breaks, and (#204) the sections inserted for AVL's chord-weighted
    # interpolation on this tapered, twisted panel: every one between root and tip is a blend
    etas = [s.le[1] / TIP_SEC["y"] for s in secs]
    assert len(secs) > 4
    assert all(min(abs(e - a) for e in etas) < 1e-9 for a in AILERON)
    x = np.linspace(0.02, 0.98, 49)
    for s in secs[1:-1]:
        eta = s.le[1] / TIP_SEC["y"]
        assert s.airfoil[0] == "afile", s.airfoil
        xy = deck.airfoil_files[s.airfoil[1]]
        assert len(xy) <= 300  # AVL AFILE limit (ainput.f IBX)
        mean = same_x_mean(xy, x)
        want = (1 - eta) * camber(kind, "4415", x) + eta * camber(kind, "6410", x)
        d = mean - want
        err = float(np.max(np.abs(d - d.mean())))
        assert err < TOL_MEAN_LINE, f"η={eta:.3f}: mean line off by {err:.2e} c"
    assert not any("uses" in w for w in deck.warnings), deck.warnings


@cache
def aero(kind: str) -> dict[str, dict[str, float]]:
    tip = TIP_UNTAPERED
    nearer = [ROOT_SEC, at(AILERON[0], tip, tip["naca"]), at(AILERON[1], tip, tip["naca"]), tip]
    return {"plain": run(aircraft(kind, [ROOT_SEC, tip], False), 0.15, LATTICE),
            "aileron": run(aircraft(kind, [ROOT_SEC, tip], True), 0.15, LATTICE),
            "nearer": run(aircraft(kind, nearer, False), 0.15, LATTICE)}


@pytest.mark.skipif(not ADAPTER.detect().available, reason="AVL binary not built: run "
                    "scripts/build_avl.sh (installs .tools/bin/avl)")
@pytest.mark.parametrize("kind", ["naca", "coords"])
def test_undeflected_aileron_leaves_the_wing_unchanged(kind: str) -> None:
    r = aero(kind)
    p, a, n = r["plain"], r["aileron"], r["nearer"]
    # the check discriminates: the nearer-airfoil deck is well outside the α_L0 tolerance
    assert abs(n["alpha_L0"] - p["alpha_L0"]) > 5 * TOL["alpha_L0"], (p, n)
    assert abs(a["alpha_L0"] - p["alpha_L0"]) < TOL["alpha_L0"], (p, a)
    assert abs(a["CL_alpha"] / p["CL_alpha"] - 1) < TOL["CL_alpha"], (p, a)
    assert abs(a["Cm_L0"] - p["Cm_L0"]) < TOL["Cm_L0"], (p, a)
