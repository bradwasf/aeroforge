"""R3-B1: finite inputs whose derived values overflow float64 (round-3 verifier).

The octahedron of round 2's fuzzer (V = 4/3, A = 4√3, circumradius 1), scaled by s, has
A ∝ s², V ∝ s³ and inertia ∝ s⁵ (×mass/V). Expected overflow thresholds (float64 max
1.8e308): area at s ≈ 1e154, volume at s ≈ 5e102, inertia at s ≈ 1e61 to 1e62. Each scale is
applied (a) as a glTF node scale on float32 positions, (b) as OBJ and ASCII STL coordinates,
(c) as an offset (all vertices translated by s, so the products cancel: v·(v×v) summed). Run
with round 2's probe (``gltf_fuzz.run_case``), which flags any non-finite number in the model
dump, the reference properties and the mesh vertices.

Usage: python nonfinite_r3.py <outdir>
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "r2" / "tools"))
import gltf_fuzz as G

SCALES = [1e60, 3e61, 1e62, 1e100, 5e102, 1e103, 1e150, 1e154, 1e155, 1e200, 1e300]


def cases() -> list[G.Case]:
    out = []
    for s in SCALES:
        d = G.base_doc()
        d["nodes"][0]["scale"] = [s, s, s]
        out.append(G._glb_case("R3B1", f"gltf_scale_{s:.0e}", d))
        d = G.base_doc()
        d["nodes"][0]["translation"] = [s, s, s]
        out.append(G._glb_case("R3B1", f"gltf_offset_{s:.0e}", d))
        v = G.OCT_V.astype(float) * s
        t = G.OCT_T.astype(int) + 1
        obj = "".join(f"v {float(x)!r} {float(y)!r} {float(z)!r}\n" for x, y, z in v)
        obj += "".join(f"f {a} {b} {c}\n" for a, b, c in t)
        out.append(G.Case("R3B1", f"obj_scale_{s:.0e}", obj.encode(), "obj", kw={"units": "m"}))
        vo = G.OCT_V.astype(float) + s
        obj = "".join(f"v {float(x)!r} {float(y)!r} {float(z)!r}\n" for x, y, z in vo)
        obj += "".join(f"f {a} {b} {c}\n" for a, b, c in t)
        out.append(G.Case("R3B1", f"obj_offset_{s:.0e}", obj.encode(), "obj", kw={"units": "m"}))
        stl = "solid s\n"
        for tri in G.OCT_T:
            stl += "facet normal 0 0 0\nouter loop\n"
            for i in tri:
                x, y, z = v[i]
                stl += f"vertex {float(x)!r} {float(y)!r} {float(z)!r}\n"
            stl += "endloop\nendfacet\n"
        stl += "endsolid s\n"
        out.append(G.Case("R3B1", f"stl_scale_{s:.0e}", stl.encode(), "stl", kw={"units": "m"}))
    # nested: 3 nodes each scale 1e40 (product 1e120 -> volume ~1e360)
    d = G.base_doc()
    d["nodes"] = [{"children": [1], "scale": [1e30] * 3}, {"children": [2], "scale": [1e30] * 3},
                  {"mesh": 0, "scale": [1e2] * 3}]  # fmt: skip
    d["scenes"] = [{"nodes": [0]}]
    out.append(G._glb_case("R3B1", "gltf_nested_1e62", d))
    _ = copy
    return out


if __name__ == "__main__":
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    for c in cases():
        row = G.run_case(c, work, timeout=30.0, rss_limit_mb=500.0)
        print(json.dumps(row), flush=True)
