"""Tables behind tests/verify_asb_tn1270.py and tests/verify_asb_neuralfoil_xfoil.py.

Usage::

    uv run --extra aero python validation/scripts/asb_benchmark_checks.py --out results.json \
        [--parts tn1270,xfoil,ladson]

tn1270: asb.vlm (default lattice, chordwise 20 and 40), asb.aerobuildup and asb.liftingline on the
seven NACA TN 1270 wings, per-wing predicted / measured / error / tolerance. xfoil: NeuralFoil vs
XFOIL 6.99 polar metrics on the extended grid. ladson: pre-stall RMS errors of NeuralFoil and
XFOIL against NASA TM-4074 (NACA 0012, M 0.15), paired (both finite) and over all pre-stall
points (NeuralFoil), split by the points the post-stall blend moves. Needs XFOIL (scripts/build_xfoil.sh) for the
last two.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import _verify_asb_helpers as vc  # noqa: E402

VISCOUS_ALPHAS = np.arange(-6.0, 22.0 + 1e-9, 1.0)


def tn1270(parts: list[str] | None = None) -> dict:
    out: dict = {}
    runs = {"asb.vlm default": ("asb.vlm", None, vc.FIT_ALPHAS),
            "asb.vlm canonical default": ("asb.vlm", None, vc.FIT_ALPHAS),
            "asb.vlm canonical chordwise 40": ("asb.vlm", {"spanwise_resolution": 10,
                                                           "chordwise_resolution": 40},
                                               vc.FIT_ALPHAS),
            "asb.vlm chordwise 20": ("asb.vlm", {"spanwise_resolution": 10,
                                                 "chordwise_resolution": 20}, vc.FIT_ALPHAS),
            "asb.vlm chordwise 40": ("asb.vlm", {"spanwise_resolution": 10,
                                                 "chordwise_resolution": 40}, vc.FIT_ALPHAS),
            "asb.aerobuildup": ("asb.aerobuildup", None, VISCOUS_ALPHAS),
            "asb.liftingline": ("asb.liftingline", None, VISCOUS_ALPHAS)}
    only = [k for k in runs if not parts or any(p in k for p in parts)]
    for label in only:
        sid, opts, alphas = runs[label]
        rows = []
        for c in vc.tn1270_cases():
            t0 = time.perf_counter()
            o = vc.wing_run(sid, c, alphas, opts, canonical="canonical" in label)
            viscous = sid != "asb.vlm"
            q = vc.wing_quantities(alphas, o["CL"], o["Cm"], o["CD"] if viscous else None)
            meas = vc.tn1270_measured(c)
            row = {"case": c["id"], "flags": sorted({f.code for f in o.flags}),
                   "wall_s": round(time.perf_counter() - t0, 2)}
            for k, v in q.items():
                if k in meas:
                    if k in vc.TN1270_TOL:
                        ok, err, tol = vc.within(k, v, meas[k])
                        row[k] = {"measured": meas[k], "predicted": v, "error": err, "tol": tol,
                                  "within": ok}
                    else:
                        row[k] = {"measured": meas[k], "predicted": v, "error": v - meas[k]}
            rows.append(row)
            print(label, c["id"], {k: round(v["error"], 5) for k, v in row.items()
                                   if isinstance(v, dict)}, flush=True)
        summ = {k: f"{sum(r[k]['within'] for r in rows)}/{len(rows)}" for k in vc.TN1270_TOL}
        out[label] = {"rows": rows, "within": summ}
        print(label, summ, flush=True)
    return out


def xfoil_grid(skip: list[str] | None = None) -> dict:
    import cross_aero as ca

    from aeroforge.solvers.base import SolverTimeoutError

    out = []
    for des in vc.EXT_AIRFOILS:
        for re in vc.EXT_REYNOLDS:
            if skip and f"{des}@{re:g}" in skip:
                continue
            t0 = time.perf_counter()
            try:
                r = ca.compare_polars(des, re)
            except SolverTimeoutError as e:  # XFOIL reference unavailable: not a NeuralFoil result
                out.append({"airfoil": des, "reynolds": re, "reference_unavailable": str(e)})
                print(des, f"{re:.0e}", "XFOIL timeout", flush=True)
                continue
            r["wall_s"] = round(time.perf_counter() - t0, 1)
            out.append(r)
            print(des, f"{re:.0e}", {k: v for k, v in r["checks"].items()},
                  "unconv", r["xfoil_unconverged_deg"], r["wall_s"], flush=True)
    return {"tol": ca.NF_TOL, "cells": out}


def _blend_moved(case: dict) -> set[tuple[str, float]]:
    """(dataset, α) of the points where AeroSandbox's post-stall blend moves the NeuralFoil
    result beyond 3 × the published MAE (report split only)."""
    from aeroforge.solvers import default_registry, execute

    ad = default_registry().get("neuralfoil")
    out = set()
    for ds in case["measurements"]:
        if ds["kind"] != "polar":
            continue
        cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
        alpha = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
        cond = ds["conditions"]
        st = {"alpha": np.radians(alpha), "reynolds": cond["reynolds"],
              "mach": cond.get("mach", 0.0), "n_crit": 9.0}
        if cond["transition"]["type"] == "fixed":
            st["xtr_upper"] = cond["transition"]["x_over_c_upper"]
            st["xtr_lower"] = cond["transition"]["x_over_c_lower"]
        on = execute(ad, {"naca": "0012"}, st)
        off = execute(ad, {"naca": "0012"}, {**st, "include_360_deg_effects": False})
        moved = ((np.abs(on["cl"] - off["cl"]) > 3 * 0.013)
                 | (np.abs(np.log(on["cd"] / off["cd"])) > 3 * 0.024)
                 | (np.abs(on["cm"] - off["cm"]) > 3 * 0.002))
        out |= {(ds["id"], float(a)) for a in alpha[moved]}
    return out


def ladson() -> dict:
    out = {}
    for c in vc.ladson_cases():
        nf = vc.polar_points("neuralfoil", c)
        xf = vc.polar_points("xfoil", c)
        res = {}
        for q in ("cl", "cm_c4", "cd"):
            r = vc.paired_rms(nf, xf, q)
            r["margin"] = 3 * vc.NF_MAE[q]
            r["pass"] = bool(r["rms_nf"] <= r["rms_xfoil"] + r["margin"])
            res[q] = r
        res["xfoil_non_finite"] = sum(not math.isfinite(p["predicted"]) for p in xf)
        blended = _blend_moved(c)
        for q in ("cl", "cm_c4", "cd"):  # all pre-stall points (NeuralFoil needs no XFOIL)
            r = vc.all_points_rms(nf, xf, q)
            r["margin"] = 3 * vc.NF_MAE[q]
            r["pass"] = bool(r["n_nf"] == r["n_nf_pre_stall"]
                             and r["rms_nf_all"] <= r["rms_xfoil"] + r["margin"])
            for name, keep in (("blend_moved", True), ("not_blend_moved", False)):
                sub = [p for p in nf if ((p["dataset"], p["alpha_deg"]) in blended) == keep]
                r[f"rms_nf_{name}"] = vc.all_points_rms(sub, [], q)["rms_nf_all"]
                r[f"n_{name}"] = vc.all_points_rms(sub, [], q)["n_nf"]
            res[f"all_points_{q}"] = r
        out[c["id"]] = res
        print(c["id"], json.dumps(res), flush=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--parts", default="tn1270,xfoil,ladson")
    ap.add_argument("--skip-cells", default="", help="e.g. 0006@200000,0006@500000")
    ap.add_argument("--tn1270-runs", default="", help="comma-separated substrings of run labels")
    a = ap.parse_args()
    res = {}
    sel = [x for x in a.tn1270_runs.split(",") if x]
    for p in a.parts.split(","):
        res[p] = (tn1270(sel) if p == "tn1270" else
                  xfoil_grid([x for x in a.skip_cells.split(",") if x]) if p == "xfoil" else
                  ladson())
    a.out.write_text(json.dumps(res, indent=1, default=float) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
