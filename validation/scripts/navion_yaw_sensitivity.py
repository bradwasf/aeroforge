"""Check the NASA TN D-5857 transfer against a second reading and alternate loading.

Pass the assisted summary and JSON output of navion_refinement.py. The raw chart
coordinates are in data/reference/navion/shivers-aileron.json. The 300 dpi
readings and the other chart calibrations are in validation/reports/yaw-transfer.md.
"""

from __future__ import annotations

import argparse
import json
import math
from itertools import product
from pathlib import Path

import numpy as np

from aeroforge.model import load_aircraft, mac_leading_edge

DATA = Path(__file__).resolve().parents[2] / "data/reference/navion"


def main() -> None:
    """Compute Cn per radian for the matched and alternate cases."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("meshes", type=Path)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text())
    mesh = json.loads(args.meshes.read_text())[0]
    d = summary["steps"]["4_aerodynamics"]["derivatives"]
    table = summary["validation"]["aileron_yaw"]
    if not table or mesh["wing_CL"] is None:
        raise ValueError("Use an assisted summary and its refinement study")
    readings = json.loads((DATA / "shivers-aileron.json").read_text())
    foil = readings["fig26"]
    wing = load_aircraft(json.loads((DATA / "navion.aircraft.json").read_text())).geometry.wings[
        "wing"
    ]
    center = mac_leading_edge(wing)[0] + table["moment_fraction"] * d["reference_chord"]
    shift = (d["cg_x"] - center) * d["CY_delta_aileron"] / d["reference_span"]
    vertical = (d["cg_z"] - table["moment_z"]) * d["CY_delta_aileron"] / d["reference_span"]
    c, s = math.cos(d["alpha_trim"]), math.sin(d["alpha_trim"])
    roll = c * (d["Cl_delta_aileron"] + vertical) + s * (d["Cn_delta_aileron"] - shift)
    weight = readings["thrust_coefficient"] / readings["fig12a"]["thrust_upper"]
    area = readings["area_ft2"] * 0.3048**2
    target = mesh["wing_CL"] * d["reference_area"] / area
    cl = np.array(table["lift_area"]) / area
    yaw_px, roll_px = np.array(foil["yaw_px"]), np.array(foil["roll_px"])

    def estimate(x, axis, yaw, lateral):
        if not axis[0] <= x <= axis[-1]:
            raise ValueError("outside chart")
        return (
            roll * np.interp(x, axis, yaw) / np.interp(x, axis, lateral) + c * shift + s * vertical
        )

    base = estimate(target, cl, yaw_px, roll_px)
    # Replay against the saved stability-axis derivative. At unit scale
    # allow 100 binary64 epsilons for interpolation and axis rotations.
    if abs(base - mesh["values"]["Cn_δa"]["value"]) > 100 * np.finfo(float).eps:
        raise ValueError("measured yaw transfer did not reproduce")
    err = foil["reading_error_px"]
    corners = [
        estimate(target, cl, yaw_px + a, roll_px + b) for a, b in product((-err, err), repeat=2)
    ]
    # Independent 300 dpi digitization of Figs. 12(a), 26 at 0, 4, 8 deg.
    second = estimate(
        target,
        (1 - weight) * np.array([0.248, 0.535, 0.805]) + weight * np.array([0.261, 0.571, 0.860]),
        [0, 0.000057, 0.000135],
        [-0.001304, -0.001362, -0.001394],
    )
    # Fig. 6(a), clean whole-aircraft curve at low power. Same angle knots.
    whole = estimate(
        d["CL_trim"] * d["reference_area"] / area,
        (1184 - np.array([1080, 861, 652])) / 709,
        yaw_px,
        roll_px,
    )
    print(f"Matched CL {target:.8f}, angle {np.interp(target, cl, readings['alpha_deg']):.5f} deg")
    print(f"Primary {base:.8f}, plot corners {min(corners):.8f} to {max(corners):.8f}")
    print(f"Second read {second:.8f}, whole-aircraft {whole:.8f}")


if __name__ == "__main__":
    main()
