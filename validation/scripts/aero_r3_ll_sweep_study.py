"""Convergence study behind the LiftingLine swept-surface limit (round-3 defect N4).

AeroSandbox ``LiftingLine`` (4.2.x) collocates on the bound vortex and runs the trailing legs
along +x from the bound-vortex nodes. On a swept bound vortex the legs of the neighbouring
strips induce a downwash ∝ sin Λ / |d| at each collocation point, whose sum over the strips
grows like ln N: there is no converged solution under spanwise refinement.

Wings: mirrored, NACA 0012, half-span 5 m, quarter-chord sweep Λ (constant), aspect ratio and
taper as listed, α 4°, V 40 m/s, called directly through AeroSandbox (no adapter). Grids:

* ``main``: Λ 0–45°, (AR 10, taper 1) and (AR 6, taper 0.4), LiftingLine at spanwise
  resolution 4–256, VortexLatticeMethod at 20 and 40 (chordwise 12) for reference;
* ``fine``: Λ −5…5° in 1° steps, five planforms (AR 4–12), resolution 8 / 32 / 128;
* ``limit``: Λ −20, −10, 0, 1.5, 2, 2.5° on AR 3–10, resolution 8 / 32 / 128 / 256.

Measure: the resolution drift CL(8)/CL(128) − 1. Unswept it is 0.8–3.7 % (ordinary
discretisation error, converging: 128 → 256 changes CL by ≤ 0.13 %). The *sweep-induced* part
is the drift minus the unswept drift of the same planform; the adapter's limit (1.5°) is the
largest sweep at which it stays below 1 % of CL on every planform (measured ≤ 0.86 %).

Usage: ``uv run python validation/scripts/aero_r3_ll_sweep_study.py --jobs 6 --json OUT``.
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor

DEG = math.pi / 180.0

GRIDS = {
    "main": ([0, 2.5, 5, 7.5, 10, 12.5, 15, 20, 30, 45], [(10, 1.0), (6, 0.4)],
             (4, 8, 16, 32, 64, 128, 256), (20, 40)),
    "fine": ([-5, 0, 1, 2, 3, 4, 5], [(4, 1.0), (6, 0.4), (8, 0.6), (10, 1.0), (12, 0.3)],
             (8, 32, 128), ()),
    "limit": ([-20, -10, 0, 1.5, 2, 2.5], [(3, 1.0), (4, 1.0), (6, 0.4), (10, 1.0)],
              (8, 32, 128, 256), ()),
}


def wing(sweep: float, aspect: float, taper: float):
    import aerosandbox as asb

    hs = 5.0
    cr = 2 * hs * 2 / (aspect * (1 + taper))
    ct = cr * taper
    xle_t = 0.25 * cr + hs * math.tan(sweep * DEG) - 0.25 * ct  # quarter-chord sweep = sweep
    af = asb.Airfoil("naca0012")
    w = asb.Wing(symmetric=True, xsecs=[asb.WingXSec(xyz_le=[0, 0, 0], chord=cr, airfoil=af),
                                        asb.WingXSec(xyz_le=[xle_t, hs, 0], chord=ct,
                                                     airfoil=af)])
    s = hs * (cr + ct)
    return asb.Airplane(wings=[w], s_ref=s, b_ref=2 * hs, c_ref=s / (2 * hs), xyz_ref=[0, 0, 0])


def job(args):
    import aerosandbox as asb
    import numpy as np

    sweep, aspect, taper, meth, res = args
    ap = wing(sweep, aspect, taper)
    opp = asb.OperatingPoint(velocity=40, alpha=4)
    if meth == "vlm":
        r = asb.VortexLatticeMethod(airplane=ap, op_point=opp, spanwise_resolution=res,
                                    chordwise_resolution=12).run()
    else:
        r = asb.LiftingLine(airplane=ap, op_point=opp, spanwise_resolution=res,
                            model_size="large").run()
    return args, float(np.ravel(r["CL"])[0]), float(np.ravel(r["Cm"])[0])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    jobs = []
    for grid, (sweeps, cfg, ll_res, vlm_res) in GRIDS.items():
        for s in sweeps:
            for ar, t in cfg:
                jobs += [(grid, (s, ar, t, "ll", r)) for r in ll_res]
                jobs += [(grid, (s, ar, t, "vlm", r)) for r in vlm_res]
    rows = []
    with ProcessPoolExecutor(a.jobs) as ex:
        for (grid, _), (args, cl, cm) in zip(jobs, ex.map(job, [j for _, j in jobs]),
                                             strict=True):
            rows.append({"grid": grid, "sweep": args[0], "AR": args[1], "taper": args[2],
                         "method": args[3], "res": args[4], "CL": cl, "Cm": cm})
    cl = {(r["grid"], r["sweep"], r["AR"], r["taper"], r["res"]): r["CL"]
          for r in rows if r["method"] == "ll"}
    drift = {}
    for (g, s, ar, t, res), v in cl.items():
        if res == 8 and (g, s, ar, t, 128) in cl:
            drift[(g, s, ar, t)] = v / cl[(g, s, ar, t, 128)] - 1.0
    analysis = []
    for (g, s, ar, t), d in sorted(drift.items()):
        d0 = drift.get((g, 0, ar, t))
        analysis.append({"grid": g, "sweep": s, "AR": ar, "taper": t, "drift_8_128": d,
                         "sweep_induced": None if d0 is None else d - d0})
        print(f"{g:5s} sweep {s:6.1f} AR {ar:4.1f} taper {t:.1f}: drift 8→128 {d * 100:6.2f} %"
              + ("" if d0 is None else f"  sweep-induced {(d - d0) * 100:+6.2f} %"))
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"rows": rows, "analysis": analysis}, f, indent=1)


if __name__ == "__main__":
    main()
