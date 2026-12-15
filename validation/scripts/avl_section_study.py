"""Paired AVL runs, using the original TN 1270 benchmark protocol.

Run from the repository root with the aero extra and local AVL installed.
The inputs to the correction come from section geometry and R824 only.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from statistics import fmean
from typing import Any

from aeroforge.solvers import execute
from aeroforge.solvers.aero.avl import AvlAdapter
from aeroforge.solvers.aero.avl_corrections import isolated_wing_slope, smooth_naca_claf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import benchlib
import score


def _run(
    case: dict[str, Any], re: float, corrected: bool, lattice: tuple[int, int], mach: float
) -> dict[str, Any]:
    def run3d(sid: str, view: dict, settings: dict) -> Any:
        options: dict[str, Any] = {"nchord": lattice[0], "nspan": lattice[1]}
        if corrected:
            # Same s0, s1 coordinate airfoils as score.wing_aircraft, including
            # fractional section thicknesses (e.g. 4414.7).
            factors = {
                f"s{i}": smooth_naca_claf(float(s["airfoil"]["naca"][2:]) / 100)
                for i, s in enumerate(case["geometry"]["sections"])
            }
            options["claf_by_airfoil"] = factors
        return execute(AvlAdapter(), view, {**settings, "options": options})

    return score.wing_at_test_reynolds("avl", case, re, mach, run3d)[0]


def compare(
    lattice: tuple[int, int] = (12, 24),
    *,
    mach_bound: str | None = None,
) -> tuple[dict[str, list[float]], dict[str, list[tuple[str, str]]]]:
    """Return relative slope errors and (wing, quantity) misses for each method.

    Parameters
    ----------
    lattice
        Chordwise panels and spanwise strips per half-wing, respectively.
    mach_bound
        Use the case's "min" or "max" test Mach bound, or nominal Mach if omitted.
    """
    if mach_bound not in {None, "min", "max"}:
        raise ValueError("mach_bound must be min, max or None")
    print(f"AVL lattice {lattice[0]} × {lattice[1]} per half-wing")
    errors: dict[str, list[float]] = {"baseline": [], "claf": [], "isolated": []}
    outside: dict[str, list[tuple[str, str]]] = {k: [] for k in errors}
    for case in benchlib.load_cases():
        if not case["id"].startswith("neely1947.wing-"):
            continue
        block = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
        ref = {v["quantity"]: v["value"] for v in block["values"]}
        mach = block["conditions"]["mach_bounds"][mach_bound] if mach_bound else score.WING_MACH
        print(case["id"], f"M={mach:g}")
        re = block["conditions"]["reynolds"]
        raw = _run(case, re, False, lattice, mach)
        root, tip = case["geometry"]["sections"]
        slope = isolated_wing_slope(
            math.degrees(raw["CL_alpha"]),
            mach,
            tip["chord_m"] / root["chord_m"],
            float(root["airfoil"]["naca"][2:]) / 100,
            float(tip["airfoil"]["naca"][2:]) / 100,
        )
        # The isolated estimate changes incidence per unit CL only. No
        # independent prediction of the moment relation or zero-lift angle.
        predictions = {
            "baseline": raw,
            "claf": _run(case, re, True, lattice, mach),
            "isolated": {**raw, "CL_alpha": math.radians(slope)},
        }
        for label, group in errors.items():
            pred = predictions[label]
            err = pred["CL_alpha"] / ref["CL_alpha"] - 1
            group.append(err)
            misses = []
            for key, (kind, tol) in score.ACCEPTANCE_TOL.items():
                band = tol * abs(ref[key]) if kind == "rel" else tol
                if not math.isfinite(pred[key]) or abs(pred[key] - ref[key]) > band:
                    misses.append(key)
                    outside[label].append((case["id"], key))
            indicator = pred["_indicator"]
            flagged = sorted({"CL", "CL_alpha"}.intersection(indicator["unconverged"]))
            print(
                f"  {label}: {ref['CL_alpha']:.6f} {pred['CL_alpha']:.6f} {err:+.3%}"
                f"  misses={misses} lattice_converged={indicator['lattice_converged_all']}"
                f" lift_flags={flagged}",
                flush=True,
            )
    for label, group in errors.items():
        print(
            f"{label}: bias={fmean(group):+.3%} MAE={fmean(map(abs, group)):.3%} "
            f"RMS={math.sqrt(fmean(e * e for e in group)):.3%} max={max(map(abs, group)):.3%}"
        )
    return errors, outside


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refine", action="store_true", help="also double each axis separately")
    parser.add_argument(
        "--mach-bounds", action="store_true", help="repeat at both test Mach bounds"
    )
    args = parser.parse_args()
    compare()
    if args.refine:
        compare((24, 24))
        compare((12, 48))
    if args.mach_bounds:
        for bound in ("min", "max"):
            compare(mach_bound=bound)
