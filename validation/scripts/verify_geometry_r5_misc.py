"""Round-5 verifier: S2 grid-entry counts, S4 level dependence, N3 regression (§15.1).

Usage: uv run python validation/scripts/verify_geometry_r5_misc.py OUT.json
Observation script, not a test.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r5_oracle as O  # noqa: E402

import aeroforge.geometry.mesh as M  # noqa: E402
from aeroforge.geometry import MeshSettings, build_mesh, component_properties  # noqa: E402
from aeroforge.geometry.properties import (  # noqa: E402
    coarsened_settings,
    refined_settings,
    richardson_errors,
)
from aeroforge.testing import example_aircraft  # noqa: E402


def grid_entries(out):
    rec = []
    orig = M._grid_pairs

    def spy(lo, hi, cell):
        i0 = np.floor(lo / cell).astype(np.int64)
        span = np.floor(hi / cell).astype(np.int64) - i0 + 1
        per = np.prod(span, axis=1)
        rec.append((len(lo), int(per.sum()), int(per.max())))
        return orig(lo, hi, cell)

    M._grid_pairs = spy
    try:
        for label, ac, s in [
            ("example 40/4", example_aircraft(), MeshSettings()),
            ("example 160/16 body 128/4", example_aircraft(),
             MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16, body_segments=128,
                          body_subdivisions=4)),
            ("A4 320/32", V._model(*V.CASES["A4 kink 150"]),
             MeshSettings(airfoil_intervals=320, spanwise_subdivisions=32)),
            ("A1 400/4", V._model(*V.CASES["A1 kink 0.5"]),
             MeshSettings(airfoil_intervals=400, spanwise_subdivisions=4)),
            ("A1 4/200", V._model(*V.CASES["A1 kink 0.5"]),
             MeshSettings(airfoil_intervals=4, spanwise_subdivisions=200)),
        ]:  # fmt: skip
            rec.clear()
            build_mesh(ac, s)
            out[label] = [{"triangles": n, "grid_entries": e, "max_per_triangle": mx}
                          for n, e, mx in rec]  # fmt: skip
            print(label, out[label], flush=True)
    finally:
        M._grid_pairs = orig


def flagged(theta, a, b):
    secs, sym = O.uturn_tilt_wing(theta)
    m = build_mesh(V._model(secs, sym), MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b))
    return "self_intersecting" in m.components[0].tags


def level_dependence(out):
    th = {}
    for a, b in ((20, 2), (40, 4), (80, 8), (160, 16)):
        lo, hi = 11.0, 12.0
        assert not flagged(lo, a, b) and flagged(hi, a, b)
        for _ in range(45):
            mid = 0.5 * (lo + hi)
            lo, hi = (lo, mid) if flagged(mid, a, b) else (mid, hi)
        th[f"{a}/{b}"] = (lo, hi)
    out["tilt_thresholds_deg"] = th
    print("thresholds", th, flush=True)
    # a θ between two thresholds: what does the gated estimate / node say?
    ts = sorted(v[1] for v in th.values())
    for k in range(len(ts) - 1):
        if ts[k + 1] - ts[k] > 1e-9:
            theta = 0.5 * (ts[k] + ts[k + 1])
            secs, sym = O.uturn_tilt_wing(theta)
            ac = V._model(secs, sym)
            for a, b in ((20, 2), (40, 4), (80, 8)):
                s = MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b)
                m = build_mesh(ac, s)
                p = component_properties(m, ac)[0]
                cs, un = coarsened_settings(s)
                (e,) = richardson_errors(m, [p], build_mesh(ac, refined_settings(s)),
                                         build_mesh(ac, cs), un)  # fmt: skip
                cp = O.crossing_pairs(m.vertices, m.triangles[m.group("w")])
                out.setdefault("between", []).append({
                    "theta": theta, "level": f"{a}/{b}",
                    "base_tags": sorted(t for t in m.components[0].tags if t not in ("role", "symmetric")),
                    "base_oracle_pairs": len(cp), "volume": p.volume, "method": e.method})  # fmt: skip
                print(out["between"][-1], flush=True)


def n3_old_loft(out):
    src = subprocess.run(["git", "-C", str(ROOT), "show", "91f0a4a:python/aeroforge/geometry/loft.py"],
                         check=True, capture_output=True, text=True).stdout  # fmt: skip
    p = Path(sys.argv[1]).with_suffix(".loft91f0a4a.py")
    p.write_text(src)
    spec = importlib.util.spec_from_file_location("loft_91f0a4a", p)
    old = importlib.util.module_from_spec(spec)
    sys.modules["loft_91f0a4a"] = old
    spec.loader.exec_module(old)
    secs, sym = V.CASES["A12 short twisted 0024 panel after 90 kink"]
    ref = V._oracle(secs, sym)
    ac = V._model(secs, sym)
    for label, bm in (("current", build_mesh), ("91f0a4a", old.build_mesh)):
        s = MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)
        m = bm(ac, s)
        props = component_properties(m, ac)
        cs, un = coarsened_settings(s)
        (e,) = richardson_errors(m, props, bm(ac, refined_settings(s)), bm(ac, cs), un)
        r = {"method": e.method}
        if e.volume is not None:
            r["rho_V"] = e.volume / abs(props[0].volume - ref["V_spec"])
            r["rho_A"] = e.wetted_area / abs(props[0].wetted_area - ref["A_spec"])
        out[f"N3 {label}"] = r
        print("N3", label, r, flush=True)


def main() -> None:
    out: dict = {}
    grid_entries(out)
    n3_old_loft(out)
    level_dependence(out)
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
