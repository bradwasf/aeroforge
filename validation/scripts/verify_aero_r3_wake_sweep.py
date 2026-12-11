"""Independent resolution sweep of the LiftingLine coplanar-wake band (round-3 re-check of R4).

Written by the round-3 reviewer, independently of ``aero_coplanar_wake_sweep.py`` (not
imported, different geometries). Geometries (synthetic round numbers, not real aircraft):

==  ===========================================================================================
id  description
==  ===========================================================================================
H   mirrored swept, tapered, cambered wing: root chord 1.5 m, tip chord 0.6 m at y = 6 m, LE
    sweep 15°, NACA 2412, tip twist −2°; flap η 0.10–0.35, 25 % chord (edge legs at
    y = 0.6 m and 2.1 m, local chords 1.41 m and 1.185 m); mirrored flat tail, NACA 0012,
    chord 0.7 m, half-span 3 m, LE at x = 6 m, z = d. Flap 5°, α 2°.
I   H at α 6°, flap 10°.
J   H with the tail swept 30° and tapered 0.5 (tip chord 0.35 m).
K   H with an unswept wing (LE sweep 0): added after H–J showed that LiftingLine does not
    converge on swept surfaces at all (round-3 defect N4), which confounds H–J.
L   K at α 6°, flap 10°.
==  ===========================================================================================

Offsets d are in units of c_e = 1.185 m, the local wing chord at the flap's outboard edge.
Quantities: flap ΔCm and ΔCL (deflected − undeflected run at the same resolution and offset),
through the AeroForge adapter (``asb.liftingline``), so the reported flag is the adapter's own.
Reference: spanwise_resolution 128. Criteria (written in the report before running):
E-R4.1 err(N) ≤ 2 err(N, 1 c) for N = 8, 16, 32 at offsets ≥ 0.5 c; E-R4.2 err(8) ≤
2 err(8, 3 c) at offsets ≥ 0.5 c; E-R4.4 |v64 − v128| ≤ ½ err(8, 1 c).

Usage: ``uv run python validation/scripts/verify_aero_r3_wake_sweep.py --jobs 4 --json OUT``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
from concurrent.futures import ProcessPoolExecutor

DEG = math.pi / 180.0
RES = (8, 16, 32, 64, 128)
OFFS = (0.0, 0.1, 0.25, 0.4, 0.5, 0.6, 0.75, 1.0, 1.5, 2.0, 3.0)
C_E = 1.5 - 0.9 * 0.35  # local chord at the flap's outboard edge (η 0.35 of a 6 m half-span)
#: id: (alpha deg, flap deg, tail sweep deg, tail taper, wing LE sweep deg)
GEOMS = {"H": (2.0, 5.0, 0.0, 1.0, 15.0), "I": (6.0, 10.0, 0.0, 1.0, 15.0),
         "J": (2.0, 5.0, 30.0, 0.5, 15.0), "K": (2.0, 5.0, 0.0, 1.0, 0.0),
         "L": (6.0, 10.0, 0.0, 1.0, 0.0)}


def model(g: str, d_over_c: float):
    from aeroforge.model import Aircraft

    _, _, sweep_t, taper_t, sweep_w = GEOMS[g]
    d = d_over_c * C_E

    def sec(le, c, tw=0.0, af="n0012"):
        return {"leading_edge": [float(v) for v in le], "chord": c, "twist": tw, "airfoil": af}

    xt_tip = 6.0 + 3.0 * math.tan(sweep_t * DEG)
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r3 wake sweep", "vehicle_class": "fixed_wing",
                 "data_status": "test_fixture"},
        "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}},
        "geometry": {
            "wings": {
                "wing": {"role": "main_wing",
                         "sections": [sec((0, 0, 0), 1.5, 0.0, "n2412"),
                                      sec((6 * math.tan(sweep_w * DEG), 6, 0), 0.6, -2 * DEG,
                                          "n2412")],
                         "control_surfaces": {"flp": {
                             "kind": "flap", "chord_fraction": 0.25, "eta_start": 0.10,
                             "eta_end": 0.35, "deflection_min": 0.0, "deflection_max": 0.5}}},
                "htail": {"role": "horizontal_tail",
                          "sections": [sec((6.0, 0, d), 0.7), sec((xt_tip, 3.0, d), 0.7 * taper_t)]},
            },
            "reference": {"area": 12.6, "span": 12.0, "chord": 1.1,
                          "moment_reference": [0.6, 0.0, 0.0]}}})


def one(job):
    g, off, res = job
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    alpha, flap = GEOMS[g][:2]
    ad = default_registry().get("asb.liftingline")
    out = {}
    for name, dl in (("base", 0.0), ("defl", flap * DEG)):
        settings = {"conditions": [FlightCondition(velocity=40.0, alpha=alpha * DEG)],
                    "options": {"spanwise_resolution": res}}
        if dl:
            settings["controls"] = {"flap": dl}
        r = execute(ad, model(g, off), settings)
        out[name] = {k: float(r.values[k][0]) for k in ("CL", "Cm")}
        if dl:
            out["flagged"] = any(f.code == "asb.liftingline_coplanar_control_wake"
                                 for f in r.flags)
    return {"geom": g, "off": off, "res": res, "dCm": out["defl"]["Cm"] - out["base"]["Cm"],
            "dCL": out["defl"]["CL"] - out["base"]["CL"], "flagged": out["flagged"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", default=None)
    ap.add_argument("--geoms", default="".join(GEOMS))
    a = ap.parse_args()
    geoms = [g for g in GEOMS if g in a.geoms]
    jobs = list(itertools.product(geoms, OFFS, RES))
    with ProcessPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(one, jobs))
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"c_e": C_E, "rows": rows}, f, indent=1)
    for g in geoms:
        print(f"geometry {g}")
        for q in ("dCm", "dCL"):
            print(f"  {q}: offset/c_e | " + " | ".join(f"res {r}" for r in RES)
                  + " | err8 | err16 | err32 | flagged")
            for off in OFFS:
                v = {r["res"]: r[q] for r in rows if r["geom"] == g and r["off"] == off}
                fl = next(r["flagged"] for r in rows if r["geom"] == g and r["off"] == off)
                ref = v[128]
                errs = [(v[n] - ref) / abs(ref) * 100 for n in (8, 16, 32)]
                print(f"  {off:5.2f} | " + " | ".join(f"{v[n]:+.5f}" for n in RES) + " | "
                      + " | ".join(f"{e:+6.1f} %" for e in errs) + f" | {fl}")


if __name__ == "__main__":
    main()
