# Study script for #62 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_avl_wing_lattice.py OUT.json
# Results: validation/reports/aero62-avl-wing-lattice.json.
"""Scored AVL wing quantities (TN 1270) on the default lattice (12 x 24) and on 24 x 48 and 32 x 64 (AVL NVMAX = 5000 vortices).

The benchmark scorer runs AVL at its default lattice (12 x 24); its lattice study does not
certify CL, CL_alpha and Cm_alpha to 1 % on these wings. This measures how far the four scored
quantities move under refinement in both directions, at the test Reynolds number and nominal
Mach exactly as the scorer runs them (each run with its own lattice study).
"""
import json
import sys

sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
import score

from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry

reg = default_registry()
QS = ("CL_alpha", "alpha_L0", "Cm_L0", "dCm_dCL_L0")
LATTICES = ((12, 24), (24, 48), (32, 64))  # 32 x 64 x 2 halves = 4096 < NVMAX 5000
res = []
for c in bl.load_cases():
    if not c["id"].startswith("neely1947.wing"):
        continue
    ds = next(d for d in c["measurements"] if d["conditions"].get("reynolds"))
    re_test = ds["conditions"]["reynolds"]
    rec = {"case": c["id"], "lattices": {}}
    for nc, ns in LATTICES:
        def run3d(sid, view, st, nc=nc, ns=ns):
            return execute(reg.get(sid), view, {**st, "options": {"nchord": nc, "nspan": ns}})
        r, _, _ = score.wing_at_test_reynolds("avl", c, re_test, score.WING_MACH, run3d)
        rec["lattices"][f"{nc}x{ns}"] = {q: float(r[q]) for q in QS}
    measured = {v["quantity"]: v["value"] for v in ds["values"]}
    rec["measured"] = {q: measured.get(q) for q in QS}
    res.append(rec)
    print(json.dumps(rec), flush=True)
json.dump(res, open(sys.argv[1], "w"), indent=1)
