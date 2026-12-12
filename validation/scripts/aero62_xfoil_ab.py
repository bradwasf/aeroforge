# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_xfoil_ab.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""A/B on every benchmark polar: retry ladder (0.25 then 0.1) vs the old single 0.25 retry.
Converged-before points must be bit-identical; report which failures were recovered."""
import sys, json, math, time
import numpy as np
sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry
xf = default_registry().get("xfoil")
res = []
for c in bl.load_cases():
    if c["category"] != "airfoil_2d" or c["status"] != "active":
        continue
    for ds in c["measurements"]:
        if ds["kind"] != "polar":
            continue
        cond = ds["conditions"]; cols = {q["quantity"]: i for i, q in enumerate(ds["columns"])}
        a = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
        st = {"alpha": np.radians(a), "reynolds": cond["reynolds"], "mach": cond.get("mach", 0.0), "n_crit": 9.0}
        if cond["transition"]["type"] == "fixed":
            st["xtr_upper"] = cond["transition"]["x_over_c_upper"]; st["xtr_lower"] = cond["transition"]["x_over_c_lower"]
        t0 = time.time(); old = execute(xf, {"naca": c["geometry"]["definition"]["naca"]}, {**st, "retry_fine_step_deg": 0.0}); t1 = time.time()
        new = execute(xf, {"naca": c["geometry"]["definition"]["naca"]}, st); t2 = time.time()
        oc, nc = np.asarray(old["converged"]), np.asarray(new["converged"])
        same = all(np.array_equal(np.asarray(old[k])[oc], np.asarray(new[k])[oc]) for k in ("cl", "cd", "cm", "cdp", "top_xtr", "bot_xtr"))
        rec = {"case": c["id"], "dataset": ds["id"], "n": int(a.size), "old_failed": a[~oc].tolist(), "new_failed": a[~nc].tolist(),
               "recovered": a[nc & ~oc].tolist(), "lost": a[oc & ~nc].tolist(), "converged_identical": bool(same),
               "classes": {f"{x:g}": str(k) for x, k in zip(a[~nc], np.asarray(new["nonconvergence"])[~nc])},
               "recovered_values": {f"{x:g}": [float(new["cl"][i]), float(new["cd"][i]), float(new["cm"][i])] for i, x in enumerate(a) if nc[i] and not oc[i]},
               "t_old": round(t1 - t0, 1), "t_new": round(t2 - t1, 1)}
        res.append(rec); print(json.dumps(rec), flush=True)
json.dump(res, open(sys.argv[1], "w"), indent=1)
