"""Installed Navion example, for the clean, low-power reference configuration.

The generated JSON includes the original figure readings, calibration, reading
uncertainty and NASA citations. No benchmark targets enter the analysis graph.
See docs/modules/yaw-transfer.md for applicability and frame conventions.
"""

from __future__ import annotations

import json
import math
from importlib.resources import files
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aeroforge.service.graphdef import GraphDefinition


def reference_data() -> dict[str, Any]:
    """Read a fresh copy of the aircraft, chart measurements and source records."""
    return json.loads(files(__package__).joinpath("navion.json").read_bytes())


def shivers_aileron() -> dict[str, Any]:
    """Convert the Shivers clean-wing chart to L/q [m²] and slopes [/rad]."""
    from aeroforge.analyses.nodes._yaw import AileronYawData

    data = reference_data()["shivers"]
    lift, controls = data["fig12a"], data["fig26"]
    w = data["thrust_coefficient"] / lift["thrust_upper"]
    area = data["area_ft2"] * 0.3048**2
    scale = math.degrees(0.001 / controls["pixels_per_milli_per_degree"])
    loading = [
        area * (lift["zero_y"] - ((1 - w) * low + w * high)) / lift["pixels_per_cl"]
        for low, high in zip(lift["zero_thrust_y"], lift["upper_thrust_y"], strict=True)
    ]
    return AileronYawData(
        wing_sha256=data["wing_sha256"],
        moment_z=data["moment_z_ft"] * 0.3048,
        source=data["source"],
        moment_fraction=data["moment_fraction"],
        lift_area=tuple(loading),
        roll=tuple(scale * p for p in controls["roll_px"]),
        yaw=tuple(scale * p for p in controls["yaw_px"]),
    ).model_dump(mode="json")


def configure(graph: GraphDefinition, *, assisted: bool) -> None:
    """Apply the experimental Navion settings to a fresh fixed-wing graph."""
    for node in graph.nodes:
        if node.solver != "avl":
            continue
        # Resolve section slopes from the current airfoils after every edit.
        # The 6410 tip substitute exceeds R824's 4% camber evidence.
        node.settings["options"] = {
            **node.settings["options"],
            "claf_by_airfoil": "smooth_naca",
            "sealed_plain_flaps": "lattice_section_force",
            "slender_body_pitch": True,
            "join_partial_tails": True,
            "trailing_leg_forces": True,
            "nchord": 16,
            "nspan": 44,
            "nspan_by_surface": {"htail": 20, "fin": 20},
            "cspace": 0.0,
            "sspace": -2.0,
            "vortex_core": [0.0, 0.0001],
        }
        if node.type == "aero.derivatives":
            node.settings.update(
                refine_trim=True,
                lateral_buildup=True,
                roll_yaw=True,
                aileron_yaw=shivers_aileron() if assisted else None,
            )
