# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero46_fold_asb.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""#46: AeroSandbox VLM / lifting line / AeroBuildup on folded wings against the same planform
with its sections in order (chord-1 mirrored rectangle, NACA 0012, α 5°). Run at the commit
before the fix to reproduce the unguarded results; after it the folds are rejected.

    uv run --extra aero python validation/scripts/aero46_fold_asb.py OUT.json
"""
import json
import math
import sys
import warnings

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.registry import default_registry

warnings.simplefilter("ignore")
REG = default_registry()


def model(ys, dz=0.0):
    secs = [{"leading_edge": [0.0, float(y), dz if k == len(ys) - 1 else 0.0], "chord": 1.0,
             "twist": 0.0, "airfoil": "af"} for k, y in enumerate(ys)]
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY fold", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": {"a": {"role": "main_wing", "symmetric": True, "sections": secs}},
                     "reference": {"area": 8.0, "span": 8.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


cases = {"in_order_0_2_4": (0.0, 2.0, 4.0), "fold_0_4_2": (0.0, 4.0, 2.0),
         "in_order_0_1_2": (0.0, 1.0, 2.0), "fold_0_2_1": (0.0, 2.0, 1.0)}
out = {}
for sid in ("asb.vlm", "asb.liftingline", "asb.aerobuildup"):
    for name, ys in cases.items():
        for dz in (0.0, 0.01, 0.05):
            if dz and "fold" not in name:
                continue
            try:
                o = execute(REG.get(sid), model(ys, dz), {"conditions": [FlightCondition(
                    velocity=30.0, alpha=math.radians(5.0), beta=0.0)]})
                r = {k: float(o.values[k][0]) for k in ("CL", "CD", "Cm")}
                r["flags"] = [f.code for f in o.flags]
            except Exception as e:  # noqa: BLE001 - recorded as the outcome
                r = {"error": f"{type(e).__name__}: {e}"[:200]}
            out[f"{sid}|{name}|dz={dz}"] = r
            print(sid, name, dz, r, flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
