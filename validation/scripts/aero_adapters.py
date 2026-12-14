"""Measure the aero-adapter accuracy numbers (see docs/modules/aero-adapters.md).

Run:  uv run --extra aero python validation/scripts/aero_adapters.py > /tmp/aero.json
Uses the same helpers as tests/test_solvers_*.py (tests/aero_checks.py). Prints JSON.
"""

from __future__ import annotations

import json
import math
import platform
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

from aero_checks import (
    elliptic_convergence,
    helmbold_cla,
    lifting_line_cla,
    method_comparison,
    naca4_thin_airfoil,
    run,
    vlm_elliptic,
)
from aero_geometry import conventional_airplane

from aeroforge.solvers import default_registry, execute
from aeroforge.solvers.aero.database import build_aero_table

R = math.radians


def timed(f, *a, **k):
    t0 = time.perf_counter()
    out = f(*a, **k)
    return out, time.perf_counter() - t0


def main() -> None:
    res: dict = {"platform": platform.platform(), "python": sys.version.split()[0],
                 "versions": {k: v.version for k, v in default_registry().detect_all().items()}}
    nf = default_registry().get("neuralfoil")

    # --- NeuralFoil
    a = np.radians(np.linspace(-2, 2, 5))
    o = execute(nf, {"naca": "0012"}, {"alpha": a, "reynolds": 6e6, "model_size": "xxxlarge"})
    s0 = np.polyfit(a, execute(nf, {"naca": "0012"}, {"alpha": a, "reynolds": 6e6})["cl"], 1)[0]
    s3 = np.polyfit(a, execute(nf, {"naca": "0012"}, {"alpha": a, "reynolds": 6e6,
                                                       "mach": 0.3})["cl"], 1)[0]
    al0_th, cm_th = naca4_thin_airfoil(0.02, 0.4)
    a2 = np.radians(np.linspace(-4, 0, 9))
    o2 = execute(nf, {"naca": "2412"}, {"alpha": a2, "reynolds": 6e6, "model_size": "xxxlarge"})
    fit = np.polyfit(a2, o2["cl"], 1)
    sym = execute(nf, {"naca": "0012"}, {"alpha": np.radians([-6, -3, -1, 0, 1, 3, 6]),
                                         "reynolds": 3e6})
    flap0 = execute(nf, {"naca": "0012"}, {"alpha": [0.0], "reynolds": 3e6})["cm"][0]
    flap5 = execute(nf, {"naca": "0012"}, {"alpha": [0.0], "reynolds": 3e6,
                                           "flap_deflection": R(5)})["cm"][0]
    th = math.acos(1 - 2 * 0.75)
    big = np.radians(np.linspace(-10, 10, 1000))
    _, t_batch = timed(execute, nf, {"naca": "2412"}, {"alpha": big, "reynolds": 3e6})
    single = [timed(execute, nf, {"naca": "2412"}, {"alpha": [0.05], "reynolds": 3e6})[1]
              for _ in range(5)]
    res["neuralfoil"] = {
        "cl_alpha_0012_over_2pi": float(np.polyfit(a, o["cl"], 1)[0] / (2 * math.pi)),
        "symmetry_max_abs_cl_plus_reversed": float(np.max(np.abs(sym["cl"] + sym["cl"][::-1]))),
        "symmetry_abs_cl_at_0": float(abs(sym["cl"][3])),
        "alpha_L0_2412_deg": float(math.degrees(-fit[1] / fit[0])),
        "alpha_L0_thin_deg": math.degrees(al0_th),
        "cm_2412_mean": float(np.mean(o2["cm"])), "cm_thin": cm_th,
        "pg_ratio_M03": float(s3 / s0), "pg_theory": 1 / math.sqrt(1 - 0.09),
        "flap_dcm_5deg": float(flap5 - flap0),
        "flap_dcm_thin_theory": -0.5 * math.sin(th) * (1 - math.cos(th)) * R(5),
        "confidence_0012_range": [float(o["analysis_confidence"].min()),
                                  float(o["analysis_confidence"].max())],
        "wall_1000pt_polar_s": t_batch, "wall_single_point_median_s": float(np.median(single)),
    }

    # --- VLM elliptic wing
    conv = elliptic_convergence(8.0)
    res["vlm_elliptic_AR8"] = conv
    res["vlm_high_AR"] = []
    for AR in (4.0, 8.0, 16.0, 32.0):
        r = vlm_elliptic(AR, 32, 8)
        res["vlm_high_AR"].append({"AR": AR, "CL_alpha": r["CL_alpha"],
                                   "lifting_line": lifting_line_cla(AR),
                                   "helmbold": helmbold_cla(AR),
                                   "dev_LL": r["CL_alpha"] / lifting_line_cla(AR) - 1,
                                   "dev_helmbold": r["CL_alpha"] / helmbold_cla(AR) - 1})

    # --- cross-method + conventional derivatives
    res["method_comparison_rect_AR8"] = method_comparison(8.0)
    ap = conventional_airplane()
    res["conventional_derivatives"] = {}
    for aid, opts in (("asb.vlm", {}), ("asb.aerobuildup", {}), ("asb.liftingline", {})):
        out, t = timed(run, aid, ap, [{"velocity": 40, "alpha": R(2)}], derivatives=True,
                       options=opts)
        res["conventional_derivatives"][aid] = {
            k: float(out[k][0]) for k in ("CL", "CD", "Cm", "CL_alpha", "Cm_alpha", "CY_beta",
                                          "Cl_beta", "Cn_beta", "Cl_p", "Cm_q", "Cn_r",
                                          "x_np_struct")} | {"wall_s_11_solves": t}

    # --- table build timings
    r10 = list(np.radians([-10.0, 0.0, 10.0]))
    ctr = {k: {"surfaces": [k], "delta": r10} for k in ("elevator", "aileron", "rudder")}
    alpha = np.radians(np.arange(-4, 13, 2.0))
    beta = np.radians([-10.0, -5.0, 0.0, 5.0, 10.0])
    res["table_build"] = {}
    for aid, c in (("asb.vlm", {}), ("asb.aerobuildup", ctr), ("asb.liftingline", ctr)):
        t, dt = timed(build_aero_table, aid, ap, alpha=alpha, beta=beta, mach=[0.1, 0.2],
                      controls=c)
        res["table_build"][aid] = {"grid": "9 alpha x 5 beta x 2 mach", "controls": sorted(c),
                                   "wall_s": dt, "json_bytes": len(json.dumps(t))}
    print(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
