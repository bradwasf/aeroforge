# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_clp_l8.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
import sys, json, math, time
sys.path.insert(0, "tests")
import cross_aero as ca
from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry
from aeroforge.solvers.aero._asb import FlightCondition
ac = ca.fixture("tapered_swept_wing")
vlm = default_registry().get("asb.vlm")
fc = FlightCondition(velocity=30.0, alpha=math.radians(2))
out = {}
for lv in (1, 2, 4, 8):
    t = time.time()
    o = execute(vlm, ac, {"conditions": [fc], "derivatives": True, "options": ca.asb_mesh(lv)})
    out[lv] = {k: float(o[k][0]) for k in ("Cl_p", "CL_alpha", "Cm_q", "CL")}
    print(lv, out[lv], round(time.time()-t, 1), flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
