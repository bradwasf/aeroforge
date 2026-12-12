# Study script for #62 round 2 (branch fix/avl-xfoil-accuracy). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62r2_xfoil_cluster.py OUT.json
# Analysis and retry rule: validation/reports/aero62-r2-preregistration.md §2 (committed before
# this script).
"""Where the XFOIL Ladson failures sit: Re, alpha, transition, class, and XFOIL's own c_l maximum.

Re-runs every Ladson polar exactly as score.score_polar does (adapter defaults, retries on), and
each polar's conditions again on a dense 0.25 deg sweep 0..20 deg (adapter defaults) to locate
XFOIL's own c_l maximum on the converged part of the positive branch: a maximum counts only if a
converged point beyond it has a lower c_l (otherwise it is the last converged point, not a
maximum, and is reported as such).
"""
import json
import sys

import numpy as np

sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
import score

from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry

XF = default_registry().get("xfoil")


def settings(cond, alpha_deg):
    st = {"alpha": np.radians(alpha_deg), "reynolds": cond["reynolds"],
          "mach": cond.get("mach", 0.0), "n_crit": score.N_CRIT_FREE}
    tr = cond["transition"]
    if tr["type"] == "fixed":
        st["xtr_upper"], st["xtr_lower"] = tr["x_over_c_upper"], tr["x_over_c_lower"]
    return st


rows, dense_out = [], []
for case in bl.load_cases():
    if not case["id"].startswith("ladson1988"):
        continue
    view, _ = score.airfoil_spec(case["geometry"]["definition"]["naca"])
    for ds in case["measurements"]:
        if "rows" not in ds:
            continue
        cond = ds["conditions"]
        cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
        a = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
        cl_meas = np.array([r[cols["cl"]] for r in ds["rows"]], float)
        a_meas_max = float(a[int(np.nanargmax(cl_meas))])
        o = execute(XF, view, settings(cond, a))
        conv = np.asarray(o["converged"], bool)
        cl = np.asarray(o["cl"], float)
        cls = np.asarray(o["nonconvergence"])
        ad = np.round(np.arange(0.0, 20.0 + 1e-9, 0.25), 3)
        od = execute(XF, view, settings(cond, ad))
        cd_ok = np.asarray(od["converged"], bool)
        cld = np.asarray(od["cl"], float)
        good = np.where(cd_ok, cld, -np.inf)
        i = int(np.argmax(good))
        beyond = cd_ok & (ad > ad[i])
        is_max = bool(beyond.any() and np.any(cld[beyond] < cld[i]))
        last_conv = float(ad[cd_ok].max()) if cd_ok.any() else float("nan")
        dense_out.append({"case": case["id"], "dataset": ds["id"], "reynolds": cond["reynolds"],
                          "transition": cond["transition"]["type"],
                          "cl_max_dense": float(cld[i]), "alpha_cl_max_dense": float(ad[i]),
                          "is_true_maximum": is_max, "last_converged_dense": last_conv,
                          "dense_failed_alphas": [float(x) for x in ad[~cd_ok]],
                          "measured_alpha_cl_max": a_meas_max})
        for j in range(a.size):
            rows.append({"case": case["id"], "dataset": ds["id"], "reynolds": cond["reynolds"],
                         "transition": cond["transition"]["type"], "alpha": float(a[j]),
                         "pre_stall": bool(a[j] <= a_meas_max), "converged": bool(conv[j]),
                         "class": str(cls[j]), "cl": float(cl[j]) if conv[j] else None})
        print(case["id"], ds["id"], "failed:", [float(x) for x in a[~conv]],
              "| dense cl_max", round(float(cld[i]), 4), "at", ad[i], "true max" if is_max
              else "(last converged)", flush=True)

failed = [r for r in rows if not r["converged"]]
convd = [r for r in rows if r["converged"]]


def share(pred, rs):
    return sum(pred(r) for r in rs) / max(len(rs), 1)


props = {
    "transition == fixed": lambda r: r["transition"] == "fixed",
    "alpha >= 14": lambda r: r["alpha"] >= 14.0,
    "alpha >= 12": lambda r: r["alpha"] >= 12.0,
    "Re < 6e6": lambda r: r["reynolds"] < 6e6,
    "Re >= 6e6": lambda r: r["reynolds"] >= 6e6,
}
clusters = {}
for name, pr in props.items():
    clusters[name] = {"all_failed_have_it": all(pr(r) for r in failed),
                      "share_of_converged": share(pr, convd)}
    clusters[name]["is_cluster"] = (clusters[name]["all_failed_have_it"]
                                    and clusters[name]["share_of_converged"] <= 0.5)
dmax = {(d["case"], d["dataset"]): d for d in dense_out}
for r in failed:
    d = dmax[(r["case"], r["dataset"])]
    r["beyond_xfoil_cl_max"] = bool(d["is_true_maximum"] and r["alpha"] > d["alpha_cl_max_dense"])
    r["beyond_dense_last_converged"] = bool(r["alpha"] > d["last_converged_dense"])
out = {"failed": failed, "n_failed": len(failed),
       "n_failed_pre_stall": sum(r["pre_stall"] for r in failed),
       "n_converged": len(convd), "clusters": clusters, "dense": dense_out,
       "all_failed_beyond_xfoil_cl_max": all(r["beyond_xfoil_cl_max"] for r in failed)}
json.dump(out, open(sys.argv[1], "w"), indent=1)
print(json.dumps({k: v for k, v in out.items() if k not in ("failed", "dense")}, indent=1))
for r in failed:
    print(r)
