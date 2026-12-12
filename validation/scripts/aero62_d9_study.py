# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_d9_study.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""#39 / D9: coupled vs per-direction lattice error indicators against the 24x96 truth."""
import sys, json, math
sys.path.insert(0, "tests")
import numpy as np
from aero_canonical import rectangular_wing, tapered_swept_wing
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter
A = AvlAdapter()
COND = [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]
def run(ac, nc, ns):
    o = execute(A, ac, {"conditions": COND, "mach": 0.0, "derivatives": True, "strips": False,
                        "hinge_moments": True, "convergence": False, "options": {"nchord": nc, "nspan": ns}})
    return {k: float(np.asarray(v)[0]) for k, v in o.values.items()
            if np.asarray(v).shape == (1,) and np.issubdtype(np.asarray(v).dtype, np.floating)}
out = {}
for name, ac in (("rectangular", rectangular_wing(aileron=True)), ("tapered_swept", tapered_swept_wing())):
    lat = {}
    for nc, ns in ((12, 24), (3, 6), (6, 12), (3, 24), (6, 24), (12, 6), (12, 12), (24, 96), (24, 24), (12, 48), (48, 24), (12, 96)):
        lat[f"{nc}x{ns}"] = run(ac, nc, ns)
        print(name, nc, ns, flush=True)
    out[name] = lat
json.dump(out, open(sys.argv[1], "w"), indent=1)
