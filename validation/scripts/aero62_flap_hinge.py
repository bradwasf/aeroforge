# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62_flap_hinge.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""Does AVL's CL_delta_flap on the tapered wing change by sqrt(1-hx^2) when the hinge axis is
streamwise-perpendicular (0, cosG, sinG) instead of the swept hinge line?"""
import math, sys
sys.path.insert(0, "tests")
import numpy as np
import cross_aero as ca
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl as avlmod
from aeroforge.solvers.aero._asb import FlightCondition

ac = ca.fixture("tapered_swept_wing")
orig = avlmod.aircraft_to_avl
mode = {"hvec": None}
def patched(*a, **k):
    g = orig(*a, **k)
    if mode["hvec"] is not None:
        for s in g.surfaces:
            for sec in s.sections:
                for c in sec.controls:
                    c.hvec = mode["hvec"]
    return g
avlmod.aircraft_to_avl = patched
G = math.atan2(5*math.tan(math.radians(4)), 5.0)
# hinge line direction (x/c = 0.75): root (1.2, 0, 0) -> tip (tip_x + 0.6, 5, tip_z)
tip_x = 5*math.tan(math.radians(25)); tip_z = 5*math.tan(math.radians(4))
h = np.array([tip_x + 0.6 - 1.2, 5.0, tip_z]); h /= np.linalg.norm(h)
print("hinge unit", h, "sqrt(1-hx^2)", math.sqrt(1-h[0]**2))
for lv in (1, 2, 4):
    res = {}
    for lab, hv in (("hingeline", None), ("perp-x", (0.0, math.cos(G), math.sin(G)))):
        mode["hvec"] = hv
        out = execute(avlmod.AvlAdapter(), ac, {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2))],
              "mach": 0.0, "derivatives": True, "strips": False, "hinge_moments": False,
              "convergence": False, "options": ca.avl_mesh(lv)})
        res[lab] = float(out["CL_delta_flap"][0])
    print(lv, res, "ratio hinge/perp", res["hingeline"]/res["perp-x"])
