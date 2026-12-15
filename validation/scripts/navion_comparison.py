"""Build an offline Navion and Neely comparison.

Pass the baseline, data-assisted and --unassisted summary JSON files
from examples/navion_slice.py in that order. Older triples with trailing-leg
sensitivity as the third run remain supported. Every Navion verdict comes from
the slice, including the separate diagnostic with a 25% derivative band.
The wing tab uses the archived AVL benchmark and the isolated slope model.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from aeroforge.solvers.aero.avl_corrections import isolated_wing_slope


def _wing_series() -> list[dict[str, Any]]:
    """Recompute the isolated slopes from the archived AVL sweep, in degrees⁻¹."""
    bench = Path(__file__).resolve().parents[1] / "benchmarks"
    archive = json.loads((bench / "results/avl.json").read_text())
    cases = {p.stem: p for p in (bench / "cases").glob("neely1947.wing-*.json")}
    points = [p for p in archive["points"] if p["case"] in cases and p["quantity"] == "CL_alpha"]
    if len(points) != 7 or {p["case"] for p in points} != set(cases):
        raise ValueError("Expected one AVL lift slope for each of the seven TN 1270 wings")
    wings = []
    for point in points:
        case = json.loads(cases[point["case"]].read_text())
        root, tip = case["geometry"]["sections"]
        mach = point["mach_solver"]
        raw = {str(mach): point["predicted"], **point["mach_sensitivity"]}
        if set(raw) != {"0.06", "0.15", "0.25"}:
            raise ValueError(f"Unexpected Mach samples for {point['case']}")
        slopes = {}
        for m, a in raw.items():
            estimate = isolated_wing_slope(
                math.degrees(a),
                float(m),
                tip["chord_m"] / root["chord_m"],
                float(root["airfoil"]["naca"][2:]) / 100,
                float(tip["airfoil"]["naca"][2:]) / 100,
            )
            slopes[m] = [a, math.radians(estimate)]
        wings.append(
            {
                "name": point["case"].removeprefix("neely1947.wing-"),
                "ref": point["measured"],
                "slopes": slopes,
            }
        )
    return wings


def comparison(baseline: Path, corrected: Path, sensitivity: Path) -> str:
    """Render comparable runs at identical flight conditions as self-contained HTML."""
    runs = [json.loads(p.read_text()) for p in (baseline, corrected, sensitivity)]
    data = [r["validation"] for r in runs]
    a, b, c = [v["corrections"] for v in data]
    hybrid = data[1].get("lateral_buildup", False)
    assisted = bool(data[1].get("aileron_yaw"))
    if assisted:
        if (
            a
            or not hybrid
            or not data[1].get("roll_yaw")
            or not b.get("trailing_leg_forces")
            or data[2].get("aileron_yaw")
            or not data[2].get("roll_yaw")
            or not data[2].get("lateral_buildup")
            or c != b
        ):
            raise ValueError("Expected baseline, measured aileron transfer, then unassisted")
    elif (
        a
        or not b
        or data[2].get("lateral_buildup")
        or bool(b.get("trailing_leg_forces")) != hybrid
        or c != {**b, "trailing_leg_forces": True}
    ):
        raise ValueError("Expected baseline, corrected, then trailing-leg forces on")
    derivatives = [r["steps"]["4_aerodynamics"]["derivatives"] for r in runs]
    for key in ("airspeed", "altitude", "mach", "mass", "cg_x", "cg_y", "cg_z"):
        if len({d[key] for d in derivatives}) != 1:
            raise ValueError(f"Runs differ in {key}")
    solver = derivatives[0]["solver"]
    expected = solver + " + experimental DATCOM lateral buildup" if hybrid else solver
    if assisted:
        expected += " + DATCOM wing yaw due to roll"
    third = expected if assisted else solver
    if assisted:
        expected += " + measured aileron yaw"
    if derivatives[2]["solver"] != third or derivatives[1]["solver"] != expected:
        raise ValueError("Runs differ in solver")
    rows = []
    for triple in zip(*(v["rows"] for v in data), strict=True):
        first = triple[0]
        if first["status"] not in ("agree", "disagree"):
            continue
        for key in ("quantity", "kind", "teper", "suit", "band", "teper_band", "rule"):
            if any(r.get(key) != first.get(key) for r in triple):
                raise ValueError(f"Incompatible {key} for {first['quantity']}")
        rows.append(
            {
                "name": first["quantity"],
                "ref": first["teper"],
                "band": first.get("band"),
                "strict": first.get("teper_band", first.get("band")),
                "values": [r["slice"] for r in triple],
                "passes": [r["status"] == "agree" for r in triple],
                "usesSuit": [first["quantity"] in v["suit_dependent"] for v in data],
            }
        )
    if len(rows) != 26:
        raise ValueError("Expected Teper's 17 derivatives, eight mode quantities and trim angle")
    payload: dict[str, Any] = {
        "hybrid": hybrid,
        "assisted": assisted,
        "rows": rows,
        "wings": _wing_series(),
        "speed": derivatives[0]["airspeed"],
        "convergence": [v["lattice_converged"] for v in data],
    }
    # Keep even a literal closing script tag in a label inert.
    encoded = json.dumps(payload, allow_nan=False).replace("<", r"\u003c")
    return Path(__file__).with_suffix(".html").read_text().replace("/*PAYLOAD*/", encoded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "corrected", "sensitivity"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(
        comparison(args.baseline, args.corrected, args.sensitivity), encoding="utf-8"
    )
