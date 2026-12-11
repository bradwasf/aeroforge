"""Convergence study behind the widened LiftingLine coplanar-wake band (round-3 defect N6).

Combines the two earlier sweeps:

* the implementer's seven unswept geometries A–G (validation/scripts/aero_coplanar_wake_sweep.py:
  rectangular NACA 0012 wing, chord 1 or 2 m, flap η 0.05/0.15–0.45, rectangular tail 4 or 5 m
  aft, tail chord 0.4–1.6 m; offsets in wing chords), and
* the round-3 reviewer's independent unswept geometries K and L
  (validation/scripts/verify_aero_r3_wake_sweep.py: tapered, cambered NACA 2412 wing, root chord
  1.5 m, tip 0.6 m, tip twist −2°, flap η 0.10–0.35; offsets in units of c_e = 1.185 m, the local
  chord at the flap's outboard edge). The reviewer's swept geometries H–J are left out: they are
  dominated by the swept-surface non-convergence of LiftingLine (defect N4), which is flagged
  separately.

Quantity: flap ΔCm (deflected − undeflected at the same resolution and offset), through the
``asb.liftingline`` adapter. Reference: spanwise_resolution 128. Criterion (agreed in round 2 and
kept): the error at every offset at or beyond the band is at most twice the error at one chord,
at resolutions 8, 16 and 32. For each geometry the script reports, per resolution, the smallest
offset d* such that every sampled offset ≥ d* meets the criterion, and the band (in units of the
local chord at the leg origin) that makes every *unflagged* sampled offset meet it.

Offsets are measured to the legs' origin chord: for A–G the wing chord; for K/L the flagging
chord is the inboard leg's (1.41 m at η 0.10), so an offset of d c_e is unflagged when
d c_e ≥ band × 1.41 m.

Usage: ``uv run python validation/scripts/aero_r3_band_study.py --jobs 6 --json OUT``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
from concurrent.futures import ProcessPoolExecutor

DEG = math.pi / 180.0
OFFS = (0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 1.0, 1.25, 1.5, 2.0)
RES = (8, 16, 32, 128)
CRIT_RES = (8, 16, 32)
#: implementer's geometries: (scale, wing chord, tail chord, flap eta_start, tail x)
AG = {"A": (1.0, 1.0, 0.8, 0.05, 4.0), "B": (1.0, 1.0, 0.8, 0.15, 4.0),
      "C": (2.0, 1.0, 0.8, 0.05, 4.0), "D": (1.0, 1.0, 0.4, 0.05, 4.0),
      "E": (1.0, 2.0, 0.8, 0.05, 5.0), "F": (1.0, 1.0, 0.8, 0.15, 4.0),
      "G": (1.0, 1.0, 1.6, 0.05, 4.0)}
#: reviewer's unswept geometries: (alpha deg, flap deg)
KL = {"K": (2.0, 5.0), "L": (6.0, 10.0)}
C_E = 1.5 - 0.9 * 0.35  # K/L: local chord at the flap's outboard edge [m]
C_IN = 1.5 - 0.9 * 0.10  # K/L: local chord at the flap's inboard edge (the larger) [m]


def _sec(le, c, tw=0.0, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": c, "twist": tw, "airfoil": af}


def model(g: str, off: float):
    """Canonical model of geometry ``g`` with the tail at vertical offset ``off`` (units above)."""
    from aeroforge.model import Aircraft

    flap = {"kind": "flap", "chord_fraction": 0.25, "deflection_min": 0.0, "deflection_max": 0.5}
    if g in AG:
        S, cw, ct, eta0, xt = AG[g]
        d = off * S * cw
        wings = {
            "wing": {"role": "main_wing",
                     "sections": [_sec((0, 0, 0), S * cw), _sec((0, 5 * S, 0), S * cw)],
                     "control_surfaces": {"flp": {**flap, "eta_start": eta0, "eta_end": 0.45}}},
            "htail": {"role": "horizontal_tail",
                      "sections": [_sec((S * xt, 0, d), S * ct), _sec((S * xt, 1.5 * S, d), S * ct)]}}
        ref = {"area": 10.0 * S * S, "span": 10.0 * S, "chord": S,
               "moment_reference": [0.25 * S * cw, 0.0, 0.0]}
    else:
        d = off * C_E
        wings = {
            "wing": {"role": "main_wing",
                     "sections": [_sec((0, 0, 0), 1.5, 0.0, "n2412"),
                                  _sec((0, 6, 0), 0.6, -2 * DEG, "n2412")],
                     "control_surfaces": {"flp": {**flap, "eta_start": 0.10, "eta_end": 0.35}}},
            "htail": {"role": "horizontal_tail",
                      "sections": [_sec((6.0, 0, d), 0.7), _sec((6.0, 3.0, d), 0.7)]}}
        ref = {"area": 12.6, "span": 12.0, "chord": 1.1, "moment_reference": [0.6, 0.0, 0.0]}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "band study", "vehicle_class": "fixed_wing", "data_status": "test_fixture"},
        "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}},
        "geometry": {"wings": wings, "reference": ref}})


def one(job):
    g, off, res = job
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    alpha, flap = KL.get(g, (2.0, 5.0))
    ad = default_registry().get("asb.liftingline")
    cm = {}
    for name, dl in (("base", 0.0), ("defl", flap * DEG)):
        st = {"conditions": [FlightCondition(velocity=40.0, alpha=alpha * DEG)],
              "options": {"spanwise_resolution": res}}
        if dl:
            st["controls"] = {"flap": dl}
        cm[name] = float(execute(ad, model(g, off), st).values["Cm"][0])
    return {"geom": g, "off": off, "res": res, "dCm": cm["defl"] - cm["base"]}


def leg_chord(g: str) -> float:
    """Largest local chord at a flap edge leg passing under the tail, in the offset unit."""
    return 1.0 if g in AG else C_IN / C_E


def analyse(rows):
    """Per geometry and resolution: d* and the band needed; overall required band."""
    v = {(r["geom"], r["off"], r["res"]): r["dCm"] for r in rows}
    out = {}
    for g in sorted({r["geom"] for r in rows}):
        per = {}
        for n in CRIT_RES:
            err = {o: abs(v[(g, o, n)] - v[(g, o, 128)]) / abs(v[(g, o, 128)]) for o in OFFS}
            ratio = {o: err[o] / err[1.0] for o in OFFS}
            ok = [o for o in OFFS if all(ratio[p] <= 2.0 for p in OFFS if p >= o)]
            dstar = ok[0] if ok else None
            per[n] = {"err_pct": {str(o): 100 * err[o] for o in OFFS},
                      "ratio": {str(o): ratio[o] for o in OFFS},
                      "d_star": dstar,
                      "band_needed": None if dstar is None else dstar / leg_chord(g)}
        out[g] = per
    need = max(p["band_needed"] for per in out.values() for p in per.values())
    return out, need


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    jobs = list(itertools.product(list(AG) + list(KL), OFFS, RES))
    with ProcessPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(one, jobs))
    res, need = analyse(rows)
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"offsets": OFFS, "resolutions": RES, "rows": rows, "analysis": res,
                       "band_needed": need}, f, indent=1)
    for g, per in res.items():
        print(f"geometry {g} (offset unit: {'wing chord' if g in AG else 'c_e'})")
        for n, p in per.items():
            print(f"  N={n:<3} d* = {p['d_star']}  band needed {p['band_needed']:.3f}  ratios "
                  + " ".join(f"{o}:{p['ratio'][str(o)]:.2f}" for o in OFFS))
    print(f"\nsmallest band (local chords) with every unflagged sampled offset meeting the "
          f"criterion: {need:.3f}")


if __name__ == "__main__":
    main()
