"""Verifier script (PR #32): independent NeuralFoil re-run and 2-D lift-slope comparison.

Re-runs NeuralFoil through AeroSandbox directly (not through score.py or the adapter) for every
TM-4074 point and compares with the stored predictions (tolerance T7), then fits lift slopes:
TM-4074 measured (|alpha| <= 6 deg), NeuralFoil at the same conditions, and NeuralFoil versus the
Report 586 a0 at R_e >= 3e6.

Usage: uv run --extra aero python validation/scripts/verify_benchmarks_neuralfoil.py
Output is quoted in validation/reports/benchmarks-verification.md §3 and §4.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import aerosandbox as asb
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "validation" / "benchmarks"
_DOC = json.loads((BENCH / "results" / "neuralfoil.json").read_text())
# reference-only points (Report 586 a0 etc.) are stored separately since the D4 fix
POINTS = _DOC["points"] + _DOC.get("reference_points", [])
CASES = {d["id"]: d for d in (json.loads(p.read_text()) for p in (BENCH / "cases").glob("*.json"))}
LADSON = ("ladson1988.naca0012.m015.free", "ladson1988.naca0012.m015.grit80")


def polar(airfoil: asb.Airfoil, alpha: np.ndarray, cond: dict, mach: float) -> dict:
    kw = {"alpha": alpha, "Re": cond["reynolds"], "mach": mach, "n_crit": 9.0,
          "model_size": "xlarge"}
    tr = cond.get("transition", {})
    if tr.get("type") == "fixed":
        kw |= {"xtr_upper": tr["x_over_c_upper"], "xtr_lower": tr["x_over_c_lower"]}
    return airfoil.get_aero_from_neuralfoil(**kw)


def columns(ds: dict, *names: str) -> list[np.ndarray]:
    q = [c["quantity"] for c in ds["columns"]]
    return [np.array([r[q.index(n)] for r in ds["rows"]], dtype=object) for n in names]


def stored(case: str, dataset: str, quantity: str, alpha: float | None = None) -> float:
    return next(p["predicted"] for p in POINTS if p["case"] == case and p["dataset"] == dataset
                and p["quantity"] == quantity and (alpha is None or p["alpha_deg"] == alpha))


def rerun_points() -> None:
    af = asb.Airfoil("naca0012")
    worst, n, low = 0.0, 0, []
    for cid in LADSON:
        for ds in CASES[cid]["measurements"]:
            (a,) = columns(ds, "alpha")
            a = a.astype(float)
            o = polar(af, a, ds["conditions"], ds["conditions"]["mach"])
            for q, k in (("cl", "CL"), ("cd", "CD"), ("cm_c4", "CM")):
                (meas,) = columns(ds, q)
                for i, m in enumerate(meas):
                    if m is None:
                        continue
                    pv = float(np.atleast_1d(o[k])[i])
                    d = abs(pv - stored(cid, ds["id"], q, a[i]))
                    worst = max(worst, d / max(abs(pv) * 0.02, 1e-4))
                    n += 1
                    if abs(a[i]) <= 4.0:
                        low.append((q, pv - m))
    print(f"re-run points {n}; worst normalised difference {worst:.3g} (<= 1 passes T7)")
    for q in ("cl", "cd", "cm_c4"):
        e = [x for qq, x in low if qq == q]
        print(f"  {q} |alpha|<=4: n {len(e)} bias {np.mean(e):+.4g} "
              f"rms {math.sqrt(np.mean(np.square(e))):.4g}")


def slopes() -> None:
    af = asb.Airfoil("naca0012")
    print("TM-4074 measured slope (|alpha|<=6) vs NeuralFoil (-4..6 deg, same conditions):")
    for cid in LADSON:
        for ds in CASES[cid]["measurements"]:
            a, cl = (x.astype(float) for x in columns(ds, "alpha", "cl"))
            w = np.abs(a) <= 6.0
            s = np.polyfit(a[w], cl[w], 1)[0]
            grid = np.arange(-4.0, 6.0 + 1e-9, 0.25)
            snf = np.polyfit(grid, polar(af, grid, ds["conditions"], 0.15)["CL"], 1)[0]
            print(f"  {ds['id']:22s} n={w.sum():2d} meas {s:.4f}  NF {snf:.4f}  ratio {snf / s:.3f}")
    print("Report 586 a0 vs NeuralFoil (fit [alpha_L0-2, alpha_L0+8], M 0), R_e >= 3e6:")
    grid = np.arange(-10.0, 24.0 + 1e-9, 0.25)
    for sec in ("0012", "2412", "23012", "4412"):
        c = CASES[f"jacobs1937.naca{sec}.vdt"]
        af_s = asb.Airfoil(f"naca{sec}")
        for ds in c["measurements"]:
            v = {x["name"]: x["value"] for x in ds["values"]}
            if "a0" not in v or ds["conditions"]["reynolds"] < 3e6:
                continue
            cl = np.asarray(polar(af_s, grid, ds["conditions"], 0.0)["CL"])
            i = int(np.nonzero((cl[:-1] < 0) & (cl[1:] >= 0))[0][0])
            a0 = grid[i] - cl[i] * (grid[i + 1] - grid[i]) / (cl[i + 1] - cl[i])
            w = (grid >= a0 - 2) & (grid <= a0 + 8)
            s = np.polyfit(grid[w], cl[w], 1)[0]
            sp = stored(c["id"], ds["id"], "cl_alpha")
            print(f"  {ds['id']:20s} R586 {v['a0']:.3f}  NF {s:.4f} (stored {sp:.4f})  "
                  f"NF/R586 {s / v['a0']:.3f}  R586/0.96 {v['a0'] / 0.96:.4f}")


if __name__ == "__main__":
    rerun_points()
    slopes()
