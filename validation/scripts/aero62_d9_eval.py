# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_d9_eval.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
import json, sys, math
import numpy as np
from aeroforge.solvers.aero.avl import lattice_error
d = json.load(open(sys.argv[1]))
CB = {"rectangular": 1.0, "tapered_swept": 1.2444}
def le(f1, f2, f4, k, cb):
    tol = 0.01 * cb if k.startswith("x_np") else max(0.01 * abs(f4), 1e-4)
    sc = cb if k.startswith("x_np") else 1.0
    e, p, ok = lattice_error(np.array([f1]), np.array([f2]), np.array([f4]), np.array([tol]), sc)
    return float(e[0]), float(p[0])
def rich(f1, f2, f4, k, cb):
    d1, d2 = f1 - f2, f2 - f4
    if d1 * d2 > 0:
        p = math.log2(d1 / d2)
        if 0.5 <= p <= 4:
            return abs(d2) / (2**p - 1)
    return le(f1, f2, f4, k, cb)[0]
for name, L in d.items():
    base, tru = L["12x24"], L["24x96"]
    rows = {"E1": [], "E2": [], "E3": []}
    for k in base:
        if k.endswith("_num_err") or k.endswith("_num_order") or k in ("velocity","altitude","alpha","beta","p","q","r","mach","q_dyn"):
            continue
        if k not in tru or k not in L["3x6"]:
            continue
        f = base[k]; true = abs(f - tru[k])
        if not (true > max(1e-4 * abs(f), 1e-9)):
            continue
        cb = CB[name]
        e1 = le(L["3x6"][k], L["6x12"][k], f, k, cb)[0]
        e2 = le(L["3x24"][k], L["6x24"][k], f, k, cb)[0] + le(L["12x6"][k], L["12x12"][k], f, k, cb)[0]
        e3 = rich(L["3x24"][k], L["6x24"][k], f, k, cb) + rich(L["12x6"][k], L["12x12"][k], f, k, cb)
        for lab, e in (("E1", e1), ("E2", e2), ("E3", e3)):
            if math.isfinite(e):
                rows[lab].append((k, e / true))
            else:
                rows[lab].append((k, float("nan")))
    for lab, r in rows.items():
        fin = [x for x in r if math.isfinite(x[1])]
        inb = [x for x in fin if 0.5 <= x[1] <= 5]
        under = sorted([x for x in fin if x[1] < 0.5], key=lambda x: x[1])
        over = sorted([x for x in fin if x[1] > 5], key=lambda x: -x[1])
        print(f"{name} {lab}: n={len(r)} finite={len(fin)} in[0.5,5]={len(inb)} ({len(inb)/max(len(fin),1):.0%}) under={[(k, round(v,3)) for k,v in under]} over={[(k, round(v,1)) for k,v in over[:6]]} worst-over={max([v for _,v in fin], default=0):.1f}")
