# Study script for #62 / #46 / #39 (branch fix/aero-geometry). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero46_vconv_asb.py OUT.json
# (aero62_d9_eval.py takes the aero62_d9_study.py JSON instead). Results: validation/reports/.
"""#46: asb.vlm spanwise convergence on a straight V at the plane of symmetry (chord 1, half
span 3, NACA 0012, α 4°, 8 chordwise panels), dihedral 0–89°.

    uv run --extra aero python validation/scripts/aero46_vconv_asb.py OUT.json
"""
import json
import math
import sys

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.registry import default_registry

REG = default_registry()
FC = [FlightCondition(velocity=30.0, alpha=math.radians(4))]


def doc(gamma, y0=0.0, half_span=3.0):
    g = math.radians(gamma)
    secs = [{"leading_edge": [0.0, y0, 0.0], "chord": 1.0, "airfoil": "af"},
            {"leading_edge": [0.0, y0 + half_span * math.cos(g), half_span * math.sin(g)],
             "chord": 1.0, "airfoil": "af"}]
    return {"schema_version": 1,
            "meta": {"name": "TEST-ONLY dihedral", "data_status": "test_fixture",
                     "vehicle_class": "fixed_wing"},
            "geometry": {"wings": {"w": {"role": "main_wing", "symmetric": True,
                                         "sections": secs}},
                         "reference": {"area": 6.0, "span": 6.0, "chord": 1.0,
                                       "moment_reference": [0.25, 0, 0]}},
            "airfoils": {"af": {"naca": "0012"}}}


out = {}
for G in (0, 45, 60, 75, 80, 85, 87, 88, 89):
    ac = load_aircraft(doc(G))
    row = []
    for s in (8, 16, 32, 64, 128):
        o = execute(REG.get("asb.vlm"), ac, {"conditions": FC, "options": {
            "chordwise_resolution": 8, "spanwise_resolution": s}})
        row.append(float(o["CL"][0]))
    out[G] = {"spanwise": [8, 16, 32, 64, 128], "CL": row}
    print(G, row, flush=True)
json.dump(out, open(sys.argv[1], "w"), indent=1)
