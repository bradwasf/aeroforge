"""Round-4 re-check, E-N4.1/E-N4.2: part of the implementer's LiftingLine sweep study.

Uses the study's own wing definition (imported from aero_r3_ll_sweep_study.py, so the inputs
are identical) for the "limit" planforms AR 6 λ 0.4 and AR 10 λ 1 at quarter-chord sweep 0,
1.5, 2, 3 and 5°, LiftingLine at resolution 8, 32, 128, 256 and 512, and VLM at 40 and 80
spanwise × 12 chordwise as an inviscid reference. Reports (i) the reproduction of the JSON rows,
(ii) the continued drift 128 → 256 → 512, and (iii) a user-facing measure: the sweep-induced
change of LL(8)/VLM(80) against the unswept wing.

Writes validation/reports/aero-r4-ll-sweep.json. Run:
uv run python validation/scripts/verify_aero_r4_ll_sweep.py
"""

from __future__ import annotations

import json
import pathlib
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from aero_r3_ll_sweep_study import job  # noqa: E402

PLAN = [(6, 0.4), (10, 1.0)]
SWEEPS = [0, 1.5, 2, 3, 5]


def main() -> None:
    jobs = []
    for ar, t in PLAN:
        for s in SWEEPS:
            jobs += [(s, ar, t, "ll", r) for r in (8, 32, 128, 256, 512)]
            jobs += [(s, ar, t, "vlm", r) for r in (40, 80)]
    with ProcessPoolExecutor(4) as ex:
        res = list(ex.map(job, jobs))
    cl = {a: c for a, c, _ in res}
    ref = json.loads((HERE.parents[1] / "validation/reports/aero-r3-ll-sweep-study.json")
                     .read_text())["rows"]
    repro = []
    for r in ref:
        k = (r["sweep"], r["AR"], r["taper"], r["method"], r["res"])
        if r["grid"] == "limit" and k in cl:
            repro.append({"key": k, "study": r["CL"], "here": cl[k],
                          "rel": abs(cl[k] / r["CL"] - 1)})
    print("reproduced rows:", len(repro), "max rel diff",
          max(x["rel"] for x in repro) if repro else None)
    table = []
    for ar, t in PLAN:
        u = cl[(0, ar, t, "ll", 8)] / cl[(0, ar, t, "vlm", 80)]
        for s in SWEEPS:
            g = {r: cl[(s, ar, t, "ll", r)] for r in (8, 32, 128, 256, 512)}
            v40, v80 = cl[(s, ar, t, "vlm", 40)], cl[(s, ar, t, "vlm", 80)]
            row = {"AR": ar, "taper": t, "sweep": s, "ll": g, "vlm40": v40, "vlm80": v80,
                   "drift_8_128": g[8] / g[128] - 1, "d_128_256": g[256] / g[128] - 1,
                   "d_256_512": g[512] / g[256] - 1,
                   "ll8_over_vlm80": g[8] / v80,
                   "sweep_induced_vs_vlm": g[8] / v80 / u - 1}
            table.append(row)
            print(f"AR {ar:2d} λ {t:.1f} Λ {s:4.1f}°: LL 8/32/128/256/512 "
                  + " / ".join(f"{g[r]:.5f}" for r in (8, 32, 128, 256, 512))
                  + f"  drift8→128 {row['drift_8_128'] * 100:+.2f} %"
                  f"  128→256 {row['d_128_256'] * 100:+.3f} %  256→512 "
                  f"{row['d_256_512'] * 100:+.3f} %  VLM40/80 {v40:.5f}/{v80:.5f}"
                  f"  LL8/VLM {row['ll8_over_vlm80']:.4f}"
                  f"  sweep-induced vs VLM {row['sweep_induced_vs_vlm'] * 100:+.2f} %",
                  flush=True)
    out = HERE.parents[1] / "validation/reports/aero-r4-ll-sweep.json"
    out.write_text(json.dumps({"reproduction": repro, "table": table}, indent=1, default=str))


if __name__ == "__main__":
    main()
