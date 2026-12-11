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


def exposed_area_reference(secs, symmetric: bool, oracle: dict, grid: int = 6000) -> dict:
    """The r3 oracle's areas (``A_spec``, ``A_mesh``) with each joint's ruled step face
    replaced by its exposed area |D₁ △ D₂| (``verify_geometry_r4_oracle.exposed_step_area``,
    ``grid²`` raster): the surface the loft documents since the step-face fix (verification
    R4-G2, §14). Volumes are unaffected.

    Raster accuracy (A9, against an exact polygon boolean): 4.8e-6 m² at 3000², 2.3e-7 m² at
    6000², and 6000² agrees with 12000² to 2.2e-8 m². At 3000² the reference error is 3 % of
    A9's error at the finest G5 level (1.5e-4 m²) and shifts the observed order by 0.036
    (2.177 exact, 2.214 at 3000²), so 6000² is the default."""
    import verify_geometry_r3_numerics as V
    import verify_geometry_r4_oracle as O

    n_panels = len(V._wing_spec(secs, symmetric)[0])
    kk = 2.0 if symmetric else 1.0
    exposed = sum(O.exposed_step_area(secs, symmetric, k=k, grid=grid) for k in range(1, n_panels))
    d = kk * exposed - oracle["step_area"]
    return {"A_spec": oracle["A_spec"] + d, "A_mesh": oracle["A_mesh"] + d}
