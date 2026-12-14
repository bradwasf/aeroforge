"""Measure the AVL <-> AeroSandbox and XFOIL <-> NeuralFoil cross-validation numbers.

Run:  uv run --extra aero python validation/scripts/cross_validation_aero.py
Writes validation/results/cross-validation-aero.json and prints the tables (Markdown).
Uses the same harness as tests/test_cross_*.py (tests/cross_aero.py). Needs the project-local
AVL and XFOIL binaries (scripts/build_avl.sh, scripts/build_xfoil.sh).
"""

from __future__ import annotations

import json
import math
import os
import platform
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import cross_aero as ca  # noqa: E402

from aeroforge.solvers.aero.avl import AvlAdapter  # noqa: E402
from aeroforge.solvers.aero.xfoil import XfoilAdapter  # noqa: E402


def clean(o):
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, float | np.floating):
        return float(o) if math.isfinite(o) else None
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def fmt(v, d=4):
    return "—" if v is None or (isinstance(v, float) and not math.isfinite(v)) else f"{v:.{d}g}"


def avl_tables(studies):
    lines = []
    for st in studies:
        lines += [f"\n#### {st['case']} (c̄ = {st['cbar']:.4g} m; AVL vortices per level "
                  f"{st['n_vortex_avl']})\n",
                  "| quantity | AVL L1 / L2 / L4 | ASB-VLM L1 / L2 / L4 | p AVL / ASB | "
                  "E = ASB − AVL (L4) | tol | L4 converged AVL / ASB | E extrapolated | "
                  "asserted | verdict |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for k, r in st["rows"].items():
            if not r["asserted"] and all(abs(v) < ca.FLOOR for v in r["avl"] + r["asb"]):
                continue
            conv = (f"{'yes' if r['avl_converged'] else 'no'} / "
                    f"{'yes' if r['asb_converged'] else 'no'}") if r["asserted"] else "—"
            lines.append(
                f"| {k} | {' / '.join(fmt(v, 5) for v in r['avl'])} | "
                f"{' / '.join(fmt(v, 5) for v in r['asb'])} | {fmt(r['p_avl'], 2)} / "
                f"{fmt(r['p_asb'], 2)} | {fmt(r['E'], 3)} | {fmt(r['tol'], 3)} | {conv} | "
                f"{fmt(r['E_extrapolated'], 3)} | {'yes' if r['asserted'] else 'no'} | "
                f"{(r['verdict'].upper() if r['verdict'] == 'fail' else r['verdict']) if r['asserted'] else '—'} |")
    return "\n".join(lines)


def polar_tables(polars):
    lines = ["| airfoil | Re | cl_α XF / NF [1/rad] | α_L0 XF / NF [°] | cm_c/4 XF / NF | "
             "cd@0.2 XF / NF | cd@0.4 XF / NF | cd@0.6 XF / NF | cl_max XF / NF (α°) | "
             "XFOIL unconverged α° | all checks |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in polars:
        x, n = p["xfoil"], p["neuralfoil"]
        cds = " | ".join(f"{fmt(x['cd_at_cl'][t], 4)} / {fmt(n['cd_at_cl'][t], 4)}"
                         for t in ("0.2", "0.4", "0.6"))
        clmax = (f"{x['cl_max']:.3f}{'' if x['cl_max_resolved'] else '*'} "
                 f"({x['alpha_cl_max_deg']:g}) / {n['cl_max']:.3f} ({n['alpha_cl_max_deg']:g})")
        lines.append(
            f"| {p['airfoil']} | {p['reynolds']:.0e} | {x['cl_alpha']:.3f} / "
            f"{n['cl_alpha']:.3f} | {x['alpha_L0_deg']:.2f} / {n['alpha_L0_deg']:.2f} | "
            f"{x['cm_c4']:.4f} / {n['cm_c4']:.4f} | {cds} | {clmax} | "
            f"{', '.join(f'{v:g}' for v in p['xfoil_unconverged_deg']) or '—'} | "
            f"{'pass' if all(p['checks'].values()) else 'FAIL'} |")
    return "\n".join(lines)


def panel_table(studies):
    lines = ["| airfoil | cl (80/160/320) | p | cd (80/160/320) | p | cm (80/160/320) | p |",
             "|---|---|---|---|---|---|---|"]
    for s in studies:
        cells = []
        for k in ("cl", "cd", "cm"):
            v = s[k]
            cells += [" / ".join(fmt(x, 5) for x in v["values"]), fmt(v["p"], 2)]
        lines.append(f"| {s['airfoil']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    t0 = time.perf_counter()
    machine = {"platform": platform.platform(), "cpu_count": os.cpu_count(),
               "loadavg_start": list(os.getloadavg()) if hasattr(os, "getloadavg") else None}
    studies = [ca.run_study(c) for c in ca.CASES]
    polars = [ca.compare_polars(d, re) for d in ca.AIRFOILS for re in ca.REYNOLDS]
    panels = [ca.xfoil_panel_study(d) for d in ca.AIRFOILS]
    machine["loadavg_end"] = list(os.getloadavg()) if hasattr(os, "getloadavg") else None
    res = {"date": time.strftime("%Y-%m-%d"), "machine": machine,
           "versions": {"avl": AvlAdapter().detect().version,
                        "xfoil": XfoilAdapter().detect().version},
           "tolerances": {"stab": ca.STAB_TOL, "x_np_cbar": ca.XNP_TOL_CBAR,
                          "control": ca.CTRL_TOL, "neuralfoil": ca.NF_TOL},
           "avl_asb": studies, "xfoil_neuralfoil": polars, "xfoil_paneling": panels,
           "total_wall_s": time.perf_counter() - t0}
    out = ROOT / "validation" / "results" / "cross-validation-aero.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(clean(res), indent=1) + "\n")
    print("## AVL vs AeroSandbox VLM\n" + avl_tables(studies))
    print("\n## XFOIL vs NeuralFoil\n" + polar_tables(polars))
    print("\n## XFOIL paneling (Re 3e6, α 4°)\n" + panel_table(panels))
    print(f"\nwall {res['total_wall_s']:.0f} s; machine {machine}; -> {out}")


if __name__ == "__main__":
    main()
