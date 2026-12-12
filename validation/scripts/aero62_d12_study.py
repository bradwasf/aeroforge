# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_d12_study.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""D12 panel-convergence study of asb.vlm on the cambered rectangle of the D12 test."""
import sys, json, math, time
sys.path.insert(0, "tests")
from verify_avl_xfoil_r2_crossval import doc, FC
from aeroforge.solvers import execute
from aeroforge.solvers.registry import default_registry
vlm = default_registry().get("asb.vlm")
res = {"chord_study": {}, "span_study": {}}
def run(ac, c, s):
    t = time.time()
    o = execute(vlm, ac, {"conditions": FC, "derivatives": False,
                          "options": {"chordwise_resolution": c, "spanwise_resolution": s}})
    return {"CL": float(o["CL"][0]), "Cm": float(o["Cm"][0]), "CD": float(o["CD"][0]),
            "t": round(time.time() - t, 2), "flags": [f.code for f in o.flags]}
for name, kw in (("n2412", {}), ("n0012", {"wing_af": "n0012"})):
    ac = doc(tail=False, fin=False, taper=False, **kw)
    for s_fixed in (4, 16):
        for c in (4, 8, 16, 32, 64, 128):
            r = run(ac, c, s_fixed); print(name, "chord", c, "span", s_fixed, r, flush=True)
            res["chord_study"][f"{name}/s{s_fixed}/c{c}"] = r
    for c_fixed in (16, 64):
        for s in (4, 8, 16, 32, 64):
            if c_fixed * s * 4 > 9000: continue
            r = run(ac, c_fixed, s); print(name, "chord", c_fixed, "span", s, r, flush=True)
            res["span_study"][f"{name}/c{c_fixed}/s{s}"] = r
    json.dump(res, open(sys.argv[1], "w"), indent=1)
