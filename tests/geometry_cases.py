"""TEST-ONLY geometry fixtures (made-up shapes for analytic checks; not aircraft data)."""

from __future__ import annotations

import math
from typing import Any

from aeroforge.model import Aircraft


def doc(geometry: dict[str, Any], airfoils: dict[str, Any] | None = None) -> Aircraft:
    return Aircraft.model_validate(
        {
            "schema_version": 1,
            "meta": {
                "name": "TEST-ONLY geometry case",
                "vehicle_class": "other",
                "data_status": "test_fixture",
            },
            "geometry": geometry,
            "airfoils": airfoils if airfoils is not None else {"n0012": {"naca": "0012"}},
        }
    )


def rect_wing(span: float = 4.0, chord: float = 1.0, symmetric: bool = False, **cs) -> Aircraft:
    w: dict[str, Any] = {
        "role": "other",
        "symmetric": symmetric,
        "sections": [
            {"leading_edge": [0, 0, 0], "chord": chord, "airfoil": "n0012"},
            {"leading_edge": [0, span, 0], "chord": chord, "airfoil": "n0012"},
        ],
    }
    if cs:
        w["control_surfaces"] = cs
    return doc({"wings": {"w": w}})


def trapezoid(dihedral_deg: float = 0.0, sweep: float = 0.3, symmetric: bool = True) -> Aircraft:
    g = math.radians(dihedral_deg)
    s = 3.0
    return doc(
        {
            "wings": {
                "w": {
                    "role": "main_wing",
                    "symmetric": symmetric,
                    "sections": [
                        {"leading_edge": [1.0, 0, 0.2], "chord": 1.5, "airfoil": "n0012"},
                        {
                            "leading_edge": [1.0 + sweep, s * math.cos(g), 0.2 + s * math.sin(g)],
                            "chord": 0.6,
                            "airfoil": "n0012",
                        },
                    ],
                }
            }
        }
    )


def ellipsoid_body(a: float, b: float, c: float, n: int) -> Aircraft:
    """Stations at x = a(1 − cos θ_i), θ_i = iπ/n: w = 2b sin θ, h = 2c sin θ (apex ends)."""
    st = []
    for i in range(n + 1):
        th = math.pi * i / n
        sn = 0.0 if i in (0, n) else math.sin(th)
        st.append(
            {"center": [a * (1 - math.cos(th)), 0, 0], "width": 2 * b * sn, "height": 2 * c * sn}
        )
    return doc({"bodies": {"e": {"role": "other", "stations": st}}})


def cylinder(r: float, length: float) -> Aircraft:
    return doc(
        {
            "bodies": {
                "c": {
                    "role": "other",
                    "stations": [
                        {"center": [0, 0, 0], "width": 2 * r, "height": 2 * r},
                        {"center": [length, 0, 0], "width": 2 * r, "height": 2 * r},
                    ],
                }
            }
        }
    )
