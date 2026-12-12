# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_xfoil_ab_sec.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""A/B of the XFOIL retry ladder on the section-characteristic sweeps the scorer runs (Report 586)."""
import sys, json, time
import numpy as np
sys.path.insert(0, "validation/benchmarks")
import benchlib as bl, score
from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry
xf = default_registry().get("xfoil")
res = []
for c in bl.load_cases():
    if c["category"] != "airfoil_2d" or c["status"] != "active":
        continue
    for ds in c["measurements"]:
        if ds["kind"] != "scalars" or not any(v["use"] in bl.COMPARED_USES for v in ds["values"]):
            continue
        view, _ = score.airfoil_spec(c["geometry"]["definition"]["naca"])
        a = score.SECTION_ALPHAS
        st = {"alpha": np.radians(a), "reynolds": ds["conditions"]["reynolds"], "mach": 0.0, "n_crit": score.N_CRIT_FREE}
        t0 = time.time(); old = execute(xf, view, {**st, "retry_fine_step_deg": 0.0}); t1 = time.time()
        new = execute(xf, view, st); t2 = time.time()
        oc, nc = np.asarray(old["converged"]), np.asarray(new["converged"])
        same = all(np.array_equal(np.asarray(old[k])[oc], np.asarray(new[k])[oc]) for k in ("cl", "cd", "cm", "cdp", "top_xtr", "bot_xtr"))
        rec = {"case": c["id"], "dataset": ds["id"], "reynolds": ds["conditions"]["reynolds"], "old_failed": a[~oc].tolist(), "new_failed": a[~nc].tolist(),
               "recovered": a[nc & ~oc].tolist(), "lost": a[oc & ~nc].tolist(), "converged_identical": bool(same),
               "classes": {f"{x:g}": str(k) for x, k in zip(a[~nc], np.asarray(new["nonconvergence"])[~nc])},
               "t_old": round(t1 - t0, 1), "t_new": round(t2 - t1, 1)}
        res.append(rec); print(json.dumps(rec), flush=True)
json.dump(res, open(sys.argv[1], "w"), indent=1)
