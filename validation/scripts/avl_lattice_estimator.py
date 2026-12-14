# Measurement script for issue #39. Run from the repository root:
#   uv run --extra aero python validation/scripts/avl_lattice_estimator.py OUT.json
"""#39: AVL lattice error indicators against AVL on a 2x chordwise, 4x spanwise finer lattice.

For each wing (tests/aero_canonical rectangular and tapered-swept wings, the seven TN 1270
benchmark wings built by validation/benchmarks/score.wing_aircraft) and every scalar output, the
reported value is AVL on the default 12 x 24 lattice. Its "true" error is the difference from
AVL on 24 x 96, at alpha = 2 deg, Mach 0. Two indicators are compared with it:

* coupled: ``lattice_error`` from 3 x 6, 6 x 12, 12 x 24 (the study before #39);
* 2d: ``lattice_error_2d``, the coupled indicator plus one halving per direction
  (6 x 24 and 12 x 12), as the adapter reports it now.

Recorded per wing: the ratio indicator / true error where the true error exceeds 1e-4 |f| and
1e-9 (smaller differences are at the level of the reference's own error), the quantities
reported converged although their true error exceeds the study tolerance ("false converged"),
and those reported unconverged although within it ("false unconverged").
"""

import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "tests")
sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
import score
from aero_canonical import rectangular_wing, tapered_swept_wing

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    CONVERGENCE_DEFAULTS,
    AvlAdapter,
    lattice_error,
    lattice_error_2d,
)

A = AvlAdapter()
COND = [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]
LATTICES = ((12, 24), (3, 6), (6, 12), (6, 24), (12, 12), (24, 96))
SKIP = ("velocity", "altitude", "alpha", "beta", "p", "q", "r", "mach", "q_dyn")


def wings() -> dict:
    out = {"rectangular": rectangular_wing(aileron=True), "tapered_swept": tapered_swept_wing()}
    for case in bl.load_cases():
        if case["geometry"].get("kind") == "wing":
            out[case["id"]] = score.wing_aircraft(case)
    return out


def run(ac, nc: int, ns: int) -> dict[str, float]:
    hinge = any(w.control_surfaces for w in ac.geometry.wings.values())
    o = execute(A, ac, {"conditions": COND, "mach": 0.0, "derivatives": True, "strips": False,
                        "hinge_moments": hinge, "convergence": False,
                        "options": {"nchord": nc, "nspan": ns}})
    return {k: float(np.asarray(v)[0]) for k, v in o.values.items()
            if np.asarray(v).shape == (1,) and np.issubdtype(np.asarray(v).dtype, np.floating)
            and k not in SKIP}


def evaluate(lat: dict[str, dict[str, float]], cbar: float) -> dict:
    rows = []
    for k, f in lat["12x24"].items():
        if any(k not in lat[x] for x in lat):
            continue
        if k.startswith("x_np"):
            tol, scale = CONVERGENCE_DEFAULTS["xnp_tol_cbar"] * cbar, cbar
        else:
            tol, scale = max(CONVERGENCE_DEFAULTS["rel_tol"] * abs(f),
                             CONVERGENCE_DEFAULTS["abs_floor"]), 1.0
        a = [np.array([lat[x][k]]) for x in ("3x6", "6x12", "12x24", "6x24", "12x12")]
        e1 = float(lattice_error(a[0], a[1], a[2], np.array([tol]), scale)[0][0])
        e2 = float(lattice_error_2d(*a, np.array([tol]), scale)[0][0])
        true = abs(f - lat["24x96"][k])
        rows.append({"q": k, "value": f, "true": true, "tol": tol, "coupled": e1, "2d": e2})
    out = {}
    for est in ("coupled", "2d"):
        meas = [r for r in rows if r["true"] > max(1e-4 * abs(r["value"]), 1e-9)]
        ratios = sorted((r[est] / r["true"], r["q"]) for r in meas if math.isfinite(r[est]))
        out[est] = {
            "n_measurable": len(meas), "n_nan": sum(not math.isfinite(r[est]) for r in meas),
            "min_ratio": ratios[0] if ratios else None,
            "max_ratio": ratios[-1] if ratios else None,
            "below_1": [(q, round(x, 3)) for x, q in ratios if x < 1.0],
            "false_converged": [r["q"] for r in rows if r["true"] > r["tol"]
                                and math.isfinite(r[est]) and r[est] <= r["tol"]],
            "false_unconverged": [r["q"] for r in rows if r["true"] <= r["tol"]
                                  and not (r[est] <= r["tol"])]}
    return {"summary": out, "rows": rows}


if __name__ == "__main__":
    W = wings()
    res = {}
    for w, ac in W.items():
        lat = {f"{nc}x{ns}": run(ac, nc, ns) for nc, ns in LATTICES}
        res[w] = evaluate(lat, float(ac.geometry.reference.chord))
        s = res[w]["summary"]
        print(w, {e: (s[e]["min_ratio"], len(s[e]["false_converged"]),
                      len(s[e]["false_unconverged"]), s[e]["n_nan"]) for e in s}, flush=True)
    Path(sys.argv[1]).write_text(json.dumps(res, indent=1) + "\n")
