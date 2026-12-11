"""Round-5 verifier: exact exposed step areas of the r3 oracle curves, rho on A3/A4/A9, and the
g5_g6 area orders against the exact reference (§15.1 rows F5, T3, T4).

Usage: uv run python validation/scripts/verify_geometry_r5_exposed.py OUT.json
The curves C₁, C₂ are the r3 oracle's exact crossing loops (as in
``verify_geometry_r4_oracle.exposed_step_area``), sampled at n = 4 000 / 8 000 / 16 000
points; |D₁ △ D₂| of each polygon is computed with my exact slab boolean and extrapolated in n
(error O(n⁻²) for an inscribed polygon). Observation script, not a test.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r4_oracle as O4  # noqa: E402
import verify_geometry_r5_oracle as O  # noqa: E402

from aeroforge.geometry import MeshSettings, build_mesh, component_properties  # noqa: E402
from aeroforge.geometry.properties import (  # noqa: E402
    coarsened_settings,
    refined_settings,
    richardson_errors,
)


def curves(secs, sym, k, n):
    panels, joints, _ = V._wing_spec(secs, sym)
    p1, p2 = panels[k - 1], panels[k]
    o, nn = joints[k]
    n1, n2 = V._oriented(p1, nn, "hi"), V._oriented(p2, nn, "lo")
    ts = np.linspace(0, 2 * math.pi, n + 1)
    C1 = np.array([p1.eval(t, V._crossing(p1, t, o, n1, 1.0))[0] for t in ts])
    C2 = np.array([p2.eval(t, V._crossing(p2, t, o, n2, 0.0))[0] for t in ts])
    e = nn / np.linalg.norm(nn)
    a1 = np.cross(e, [1.0, 0.0, 0.0])
    a1 /= np.linalg.norm(a1)
    a2 = np.cross(e, a1)
    return (np.c_[(C1 - o) @ a1, (C1 - o) @ a2], np.c_[(C2 - o) @ a1, (C2 - o) @ a2])


def exact_exposed(secs, sym, k):
    vals = {}
    for n in (4000, 8000, 16000):
        P1, P2 = curves(secs, sym, k, n)
        vals[n] = O.sym_diff_area(P1[:-1], P2[:-1])  # ts includes 2π = 0 twice: drop last
    ext = vals[16000] + (vals[16000] - vals[8000]) / 3.0
    return vals, ext


def main() -> None:
    out = {}
    names = ["A4 kink 150", "A3 kink 120", "A9 kink down -60"]
    for name in names:
        secs, sym = V.CASES[name]
        vals, ext = exact_exposed(secs, sym, 1)
        r = {"exact_n": vals, "exact": ext,
             "raster3000": O4.exposed_step_area(secs, sym, grid=3000),
             "raster6000": O4.exposed_step_area(secs, sym, grid=6000)}  # fmt: skip
        o = V._oracle(secs, sym)
        kk = 2.0 if sym else 1.0
        a_true = o["A_spec"] - o["step_area"] + kk * ext
        a_mesh_ref = o["A_mesh"] - o["step_area"] + kk * ext
        ac = V._model(secs, sym)
        rho = {}
        for a, b in ((40, 4), (80, 8), (160, 16)):
            s = MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b)
            m = build_mesh(ac, s)
            props = component_properties(m, ac)
            cs, un = coarsened_settings(s)
            (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)),
                                     build_mesh(ac, cs), un)  # fmt: skip
            rho[f"{a}/{b}"] = {
                "method": e.method, "area": props[0].wetted_area,
                "rho_A": e.wetted_area / abs(props[0].wetted_area - a_true) if e.wetted_area else None,
                "rho_V": e.volume / abs(props[0].volume - o["V_spec"]) if e.volume else None,
            }  # fmt: skip
        r["rho"] = rho
        # g5_g6 orders (levels 0, 1, 2 = 40/4, 80/8, 160/16), against A_mesh with the step swap
        areas = [rho[k]["area"] for k in ("40/4", "80/8", "160/16")]
        for ref_name, exposed in (("exact", ext), ("raster3000", r["raster3000"]),
                                  ("raster6000", r["raster6000"])):  # fmt: skip
            ref = o["A_mesh"] - o["step_area"] + kk * exposed
            err = [abs(x - ref) for x in areas]
            r[f"orders_{ref_name}"] = [math.log2(err[0] / err[1]), math.log2(err[1] / err[2])]
        r["a_mesh_ref_exact"] = a_mesh_ref
        out[name] = r
        print(name, json.dumps(r), flush=True)
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
