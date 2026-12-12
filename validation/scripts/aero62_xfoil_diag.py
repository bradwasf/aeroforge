# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_xfoil_diag.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""Classify the XFOIL benchmark non-convergences (issue #62 item 3)."""
import sys, json, math
import numpy as np
sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry
xf = default_registry().get("xfoil")
out = []
def run(alpha_deg, cond, **kw):
    st = {"alpha": np.radians(alpha_deg), "reynolds": cond["reynolds"], "mach": cond.get("mach", 0.0), "n_crit": 9.0}
    tr = cond["transition"]
    if tr["type"] == "fixed":
        st["xtr_upper"] = tr["x_over_c_upper"]; st["xtr_lower"] = tr["x_over_c_lower"]
    st.update(kw)
    return execute(xf, {"naca": "0012"}, st)
cases = {c["id"]: c for c in bl.load_cases()}
targets = [("ladson1988.naca0012.m015.free", "table-I.re-11.90e6")] + [
    ("ladson1988.naca0012.m015.grit80", d) for d in ("table-IX.re-2.00e6", "table-IX.re-3.99e6", "table-IX.re-5.95e6")]
for cid, did in targets:
    ds = next(d for d in cases[cid]["measurements"] if d["id"] == did)
    cond = ds["conditions"]
    cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
    a_tab = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
    base = run(a_tab, cond)
    dense_a = np.round(np.arange(0.0, 20.01, 0.25), 3)
    dense = run(dense_a, cond, retry=False)
    turb = run(a_tab, cond, xtr_upper=0.001, xtr_lower=0.001, retry=False)
    rec = {"case": cid, "dataset": did, "reynolds": cond["reynolds"], "transition": cond["transition"]["type"],
           "tab": [{"alpha": float(a), "conv": bool(c), "cl": float(l), "top_xtr": float(x), "retried": bool(rt)}
                   for a, c, l, x, rt in zip(a_tab, base["converged"], base["cl"], base["top_xtr"], base["retried"])],
           "dense": [{"alpha": float(a), "conv": bool(c), "cl": float(l), "top_xtr": float(x)}
                     for a, c, l, x in zip(dense_a, dense["converged"], dense["cl"], dense["top_xtr"])],
           "turb": [{"alpha": float(a), "conv": bool(c), "cl": float(l)} for a, c, l in zip(a_tab, turb["converged"], turb["cl"])]}
    out.append(rec)
    print(cid, did, "failed tab:", [r["alpha"] for r in rec["tab"] if not r["conv"]])
    dc = np.array([r["cl"] for r in rec["dense"]]); okd = np.array([r["conv"] for r in rec["dense"]])
    i = int(np.nanargmax(np.where(okd, dc, -np.inf)))
    print("   dense: cl_max", dc[i], "at", dense_a[i], "; dense failures:", list(dense_a[~okd]))
    print("   turb failures:", [r["alpha"] for r in rec["turb"] if not r["conv"]])
json.dump(out, open(sys.argv[1], "w"), indent=1)
