"""Independent directional mesh checks on the fitted TN 1270 smooth-wing slopes.

Use the registered angles, free-intercept fit, matched Re and nominal Mach.
Apply AVL's existing one-dimensional indicator to the fitted slope in each
direction separately. Add magnitudes to avoid cancellation. Hold the next
doubling in each direction out of that calculation and check both changes.
This diagnostic cannot override the adapter's per-angle convergence flags.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import CONVERGENCE_DEFAULTS, AvlAdapter, lattice_error
from aeroforge.solvers.aero.avl_corrections import isolated_wing_slope

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import benchlib
import score

# Two independent doublings beyond 24 × 48 each use 4608 vortices.
# Doubling both would exceed AVL's NVMAX. Do not use the extra runs to
# estimate order. Require both the summed indicator and summed absolute
# changes to meet the original 1% / 1e-4 (per radian) AVL tolerance.
CHORD = ((6, 48), (12, 48), (24, 48))
SPAN = ((24, 12), (24, 24), (24, 48))
CHECK = ((48, 48), (24, 96))


def _slopes(case: dict[str, Any]) -> dict[tuple[int, int], tuple[float, float]]:
    mach = score.WING_MACH
    re = next(
        b["conditions"]["reynolds"] for b in case["measurements"] if b["conditions"].get("reynolds")
    )
    scaled = score.scaled_wing_case(case, re / score.sea_level_reynolds(case, mach))
    view = {
        "aircraft": score.wing_aircraft(scaled),
        "moment_ref_struct": scaled["geometry"]["reference"]["moment_ref_m"],
    }
    a = score.WING_ALPHAS
    angles = a[(a >= score.WING_FIT[0]) & (a <= score.WING_FIT[1])]
    speed = FlightCondition.from_mach(mach).velocity
    settings = {
        "conditions": [{"velocity": speed, "alpha": math.radians(x)} for x in angles],
        "strips": False,
        "hinge_moments": False,
        "convergence": False,
    }
    root, tip = case["geometry"]["sections"]
    slopes = {}
    for c, s in dict.fromkeys((*CHORD, *SPAN, (12, 24), *CHECK)):
        out = execute(AvlAdapter(), view, {**settings, "options": {"nchord": c, "nspan": s}})
        slope, _ = score.linear_fit(np.radians(angles), out["CL"])
        isolated = isolated_wing_slope(
            slope,
            mach,
            tip["chord_m"] / root["chord_m"],
            float(root["airfoil"]["naca"][2:]) / 100,
            float(tip["airfoil"]["naca"][2:]) / 100,
        )
        slopes[c, s] = slope, isolated
    return slopes


def main() -> int:
    """Print per-wing directional changes in percent of the 24 × 48 slope."""
    cases = [c for c in benchlib.load_cases() if c["id"].startswith("neely1947.wing-")]
    if len(cases) != 7:
        raise ValueError("Expected the seven smooth wings in TN 1270 Table II")
    passed = True
    print(
        "wing  method  slope[/rad]  coupled  chord  span  indicator  next_chord  next_span  p_chord  p_span  pass"
    )
    for case in cases:
        slopes = _slopes(case)
        for i, method in enumerate(("AVL", "isolated")):
            fine = slopes[24, 48][i]
            tol = max(CONVERGENCE_DEFAULTS["abs_floor"], CONVERGENCE_DEFAULTS["rel_tol"] * fine)
            studies = [
                lattice_error(*(np.asarray(slopes[k][i]) for k in axis), np.asarray(tol))
                for axis in (CHORD, SPAN)
            ]
            indicator = sum(float(err) for err, _, _ in studies)
            nxt = [slopes[k][i] - fine for k in CHECK]
            ok = indicator <= tol and sum(map(abs, nxt)) <= tol
            passed &= ok
            values = [fine - slopes[k][i] for k in ((12, 24), CHORD[1], SPAN[1])]
            print(
                case["id"],
                method,
                f"{fine:.8f}",
                *(
                    f"{v / fine:+.5%}" if math.isfinite(v) else "unresolved"
                    for v in [*values, indicator, *nxt]
                ),
                *(f"{float(order):.5f}" for _, order, _ in studies),
                ok,
                flush=True,
            )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
