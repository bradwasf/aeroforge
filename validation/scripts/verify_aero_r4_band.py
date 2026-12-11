"""Round-4 re-check, E-N6: the 0.75-local-chord coplanar band on geometries outside the study.

LiftingLine (adapter, canonical models), flap 5° (25 % chord), α 2°, V 40 m/s. ΔC = C(flap) −
C(base) for Cm and CL at spanwise resolution 8, 16, 32 and the reference 128. Offsets d are in
units of c_e, the local chord at the leg nearest the downstream surface. All surfaces are
rectangular and unswept, so the N4 sweep flag does not apply.

* P: 10°-dihedral wing (chord 1.2 m, half-span 6 m, NACA 2412, flap η 0.10–0.35); flat tail
  (chord 0.6 m, half-span 3 m, NACA 0012) at x = 6 m, z = z_out + d c_e above the outboard leg.
* Q: tandem: two equal wings (chord 1.0 m, half-span 5 m, NACA 2412), flap η 0.10–0.40 on the
  front one; rear wing at x = 4 m, z = d c_e.
* R: canard (chord 0.4 m, half-span 1.5 m, NACA 0012, flap η 0–0.6, so one leg at y = 0.9 m)
  ahead of a wing (chord 1.5 m, half-span 6 m, NACA 2412) at x = 3 m, z = −d c_e (wing below).
* S: T-tail: flat wing (chord 1.2 m, half-span 6 m, NACA 2412, flap η 0.10–0.35), tail (chord
  0.6 m, half-span 2.5 m) at x = 6 m, z = +d c_e.
* T: high wing with 3° anhedral (as S otherwise), low tail at z = z_out − d c_e (below the
  outboard leg).

Writes validation/reports/aero-r4-band.json. Run:
uv run python validation/scripts/verify_aero_r4_band.py
"""

from __future__ import annotations

import json
import math
import pathlib
from concurrent.futures import ProcessPoolExecutor

DEG = math.pi / 180
OFFSETS = [0.6, 0.75, 0.8, 0.9, 1.0, 1.25, 1.5, 2.0, 3.0]
RES = [8, 16, 32, 128]
GEOMS = ["P", "Q", "R", "S", "T"]


def _s(le, c, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": 0.0,
            "airfoil": af}


def _flap(e0, e1):
    return {"kind": "flap", "chord_fraction": 0.25, "eta_start": e0, "eta_end": e1,
            "deflection_min": 0.0, "deflection_max": 0.5}


def model(g, d):
    from aeroforge.model import Aircraft

    if g in ("P", "S", "T"):
        dih = {"P": 10.0, "S": 0.0, "T": -3.0}[g]
        c, b2 = 1.2, 6.0
        gg = dih * DEG
        tip = (0.0, b2 * math.cos(gg), b2 * math.sin(gg))
        z_out = 0.35 * b2 * math.sin(gg)  # outboard flap edge on the dihedral line
        zt = z_out + d * c if g in ("P", "S") else z_out - d * c
        ts = 2.5 if g == "S" else 3.0
        wings = {"wing": {"role": "main_wing", "sections": [_s((0, 0, 0), c, "n2412"),
                                                             _s(tip, c, "n2412")],
                          "control_surfaces": {"flp": _flap(0.10, 0.35)}},
                 "htail": {"role": "horizontal_tail",
                           "sections": [_s((6.0, 0, zt), 0.6), _s((6.0, ts, zt), 0.6)]}}
        ref = {"area": 14.4, "span": 12.0, "chord": 1.2, "moment_reference": [0.3, 0, 0]}
    elif g == "Q":
        wings = {"wing": {"role": "main_wing", "sections": [_s((0, 0, 0), 1.0, "n2412"),
                                                             _s((0, 5, 0), 1.0, "n2412")],
                          "control_surfaces": {"flp": _flap(0.10, 0.40)}},
                 "rear": {"role": "other", "sections": [_s((4.0, 0, d), 1.0, "n2412"),
                                                        _s((4.0, 5, d), 1.0, "n2412")]}}
        ref = {"area": 20.0, "span": 10.0, "chord": 1.0, "moment_reference": [2.0, 0, 0]}
    else:  # R
        wings = {"canard": {"role": "canard", "sections": [_s((0, 0, 0), 0.4), _s((0, 1.5, 0), 0.4)],
                            "control_surfaces": {"flp": _flap(0.0, 0.6)}},
                 "wing": {"role": "main_wing",
                          "sections": [_s((3.0, 0, -d * 0.4), 1.5, "n2412"),
                                       _s((3.0, 6.0, -d * 0.4), 1.5, "n2412")]}}
        ref = {"area": 18.0, "span": 12.0, "chord": 1.5, "moment_reference": [3.2, 0, 0]}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": f"r4 band {g}", "vehicle_class": "fixed_wing",
                 "data_status": "test_fixture"},
        "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}},
        "geometry": {"wings": wings, "reference": ref}})


def one(job):
    g, d, res = job
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    ad = default_registry().get("asb.liftingline")
    out = {}
    for name, dl in (("base", 0.0), ("defl", 5 * DEG)):
        st = {"conditions": [FlightCondition(velocity=40.0, alpha=2 * DEG)],
              "options": {"spanwise_resolution": res}}
        if dl:
            st["controls"] = {"flap": dl}
        r = execute(ad, model(g, d), st)
        out[name] = (float(r.values["Cm"][0]), float(r.values["CL"][0]),
                     sorted({f.code for f in r.flags}))
    return {"geom": g, "d": d, "res": res, "dCm": out["defl"][0] - out["base"][0],
            "dCL": out["defl"][1] - out["base"][1], "flags": out["defl"][2]}


def analyse(rows):
    summary = {}
    for g in GEOMS:
        by = {(r["d"], r["res"]): r for r in rows if r["geom"] == g}
        flagged = {d: "asb.liftingline_coplanar_control_wake" in by[(d, 8)]["flags"]
                   for d in OFFSETS}
        other = sorted({f for d in OFFSETS for f in by[(d, 8)]["flags"]
                        if f.startswith("asb.liftingline_") and "coplanar" not in f})
        unfl = [d for d in OFFSETS if not flagged[d]]
        res = {"flagged": flagged, "first_unflagged": unfl[0] if unfl else None,
               "other_flags": other}
        for q in ("dCm", "dCL"):
            err = {(d, n): abs(by[(d, n)][q] - by[(d, 128)][q]) / abs(by[(d, 128)][q])
                   for d in OFFSETS for n in (8, 16, 32)}
            worst = 0.0
            for n in (8, 16, 32):
                for d in unfl:
                    worst = max(worst, err[(d, n)] / err[(1.0, n)])
            res[q] = {"err": {f"{d}@{n}": err[(d, n)] for d in OFFSETS for n in (8, 16, 32)},
                      "ref128": {str(d): by[(d, 128)][q] for d in OFFSETS},
                      "worst_ratio_vs_1c": worst,
                      "err8_first_unflagged": err[(unfl[0], 8)] if unfl else None}
        summary[g] = res
        print(g, "first unflagged", res["first_unflagged"], "other flags", other)
        for q in ("dCm", "dCL"):
            e = res[q]["err"]
            print(f"  {q}: worst ratio vs 1 c (unflagged, N 8/16/32) "
                  f"{res[q]['worst_ratio_vs_1c']:.2f}; err(8) at first unflagged "
                  f"{(res[q]['err8_first_unflagged'] or 0) * 100:.2f} %")
            for d in OFFSETS:
                print(f"    d {d:4.2f} {'F' if flagged[d] else ' '} ref {res[q]['ref128'][str(d)]:+.5f}"
                      f"  err 8/16/32 " + " / ".join(f"{e[f'{d}@{n}'] * 100:6.2f}" for n in (8, 16, 32)))
    return summary


def main() -> None:
    jobs = [(g, d, r) for g in GEOMS for d in OFFSETS for r in RES]
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(one, jobs))
    summary = analyse(rows)
    p = pathlib.Path(__file__).resolve().parents[2] / "validation/reports/aero-r4-band.json"
    p.write_text(json.dumps({"rows": rows, "summary": summary}, indent=1))


if __name__ == "__main__":
    main()
