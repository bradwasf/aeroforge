"""Verifier script (PR #32): 3-D wing scores at the test Reynolds number (defect D1).

The scorer runs the TN 1270 wings at ISA sea level, M 0.15, which gives Re_MAC = 0.37-0.55 x the
test Re. Force and moment coefficients are scale-invariant, so scaling every length of the case
geometry by k = R_test / R_solver reproduces the test Re at the same Mach number. This script
re-scores LiftingLine and AeroBuildup both ways, using score.py's own characteristic extraction.

Usage: uv run --extra aero python validation/scripts/verify_benchmarks_wing_re.py OUT.json
Output is quoted in validation/reports/benchmarks-verification.md §5.
"""

from __future__ import annotations

import copy
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation" / "benchmarks"))

import benchlib as bl  # noqa: E402
import score as sc  # noqa: E402

from aeroforge.solvers import default_registry, execute  # noqa: E402
from aeroforge.solvers.aero._asb import FlightCondition  # noqa: E402

QUANTITIES = ("CD_min", "CL_max", "LD_max", "CL_alpha", "alpha_L0")
REG = default_registry()


def run(adapter_id: str, view: object, settings: dict) -> object:
    return execute(REG.get(adapter_id), view, settings)


def scaled(case: dict, k: float) -> dict:
    big = copy.deepcopy(case)
    g = big["geometry"]
    for s in g["sections"]:
        for key in ("y_m", "x_le_m", "z_le_m", "chord_m"):
            s[key] *= k
    r = g["reference"]
    r["area_m2"] *= k * k
    r["span_m"] *= k
    r["chord_m"] *= k
    r["moment_ref_m"] = [x * k for x in r["moment_ref_m"]]
    return big


def main(out_path: str) -> None:
    nu = sc._nu_sea_level()
    v = FlightCondition.from_mach(sc.WING_MACH).velocity
    out: dict[str, dict] = {}
    for case in bl.load_cases():
        if case["category"] != "wing_3d":
            continue
        ds = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
        meas = {x["quantity"]: x["value"] for x in ds["values"]}
        r_test = ds["conditions"]["reynolds"]
        r_solver = v * case["geometry"]["reference"]["chord_m"] / nu
        big = scaled(case, r_test / r_solver)
        for aid in ("asb.liftingline", "asb.aerobuildup"):
            p0 = sc.wing_characteristics(aid, case, run)
            p1 = sc.wing_characteristics(aid, big, run)
            out[f"{case['id']}|{aid}"] = {
                "R_test": r_test, "R_solver": r_solver, "R_matched": p1["reynolds_mac"],
                **{q: [meas[q], p0[q], p1[q]] for q in QUANTITIES}}
    for aid in ("asb.liftingline", "asb.aerobuildup"):
        rows = [r for k, r in out.items() if k.endswith(aid)]
        print(aid)
        for q in QUANTITIES:
            for label, j in (("as scored", 1), ("Re matched", 2)):
                e = [r[q][j] - r[q][0] for r in rows]
                print(f"  {q:9s} {label:10s} bias {sum(e) / len(e):+.4g}  "
                      f"rms {math.sqrt(sum(x * x for x in e) / len(e)):.4g}")
    Path(out_path).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
