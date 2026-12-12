# Study script for #62 round 2 (branch fix/avl-xfoil-accuracy). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62r2_clp_direction.py OUT.json
# Protocol: validation/reports/aero62-r2-preregistration.md §3 (an isolating experiment for each
# failing cross-validation comparison; no tolerance or verdict rule changes).
"""Tapered-wing Cl_p (the one failing AVL <-> AeroSandbox comparison): which refinement moves it.

From the cross-validation L4 lattice (16 x 16 per section panel) refine only the chordwise or only
the spanwise resolution.

Post-review note (PR #116 fix round): the committed JSON also has a "camber_normal" block. It was
measured with an opt-in option (commit 1e339f9) that was removed after review, because its camber
slope was faulty at fine chordwise resolution. That block is recorded data only: it is not used as
evidence, and this script no longer produces it.
"""
import json
import math
import sys

sys.path.insert(0, "tests")
import cross_aero as ca

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.registry import default_registry

ac = ca.fixture("tapered_swept_wing")
vlm = default_registry().get("asb.vlm")
fc = FlightCondition(velocity=ca.VELOCITY, alpha=math.radians(ca.ALPHA_DEG))


def clp(c, s):
    o = execute(vlm, ac, {"conditions": [fc], "derivatives": True,
                          "derivative_vars": ["p"],
                          "options": {"chordwise_resolution": c, "spanwise_resolution": s}})
    return float(o["Cl_p"][0])


out = {"direction": {}}
for c, s in ((16, 16), (32, 16), (64, 16), (16, 32), (16, 64)):
    out["direction"][f"c{c}/s{s}"] = clp(c, s)
    print("direction", c, s, out["direction"][f"c{c}/s{s}"], flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
