"""§17 U1: mesh outputs of a package tree (observation; run once per tree).

``python -I validation/scripts/verify_geometry_r6_hashes.py PKG_PARENT OUT.json``

``PKG_PARENT`` is put first on ``sys.path`` (a directory holding an ``aeroforge`` package),
so the same script lofts with ``6f9054c``'s or ``1d19e5a``'s geometry modules. Per mesh:
SHA-256, triangle count, per-component closed flag and tags, wetted areas and volumes.
Cases: the example aircraft and the 33 r3 cases at 40/4 and 80/8 (68 meshes, §16.4), and
the round-6 mirror family seeds 720000–720199 at 40/4.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(1, str(ROOT / "tests"))

import aeroforge  # noqa: E402
import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r6_oracle as O  # noqa: E402

from aeroforge.geometry import MeshSettings, build_mesh, component_properties  # noqa: E402
from aeroforge.testing import example_aircraft  # noqa: E402

assert Path(aeroforge.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve()), (
    aeroforge.__file__
)


def record(ac):
    out = {}
    for name, s in (("40/4", MeshSettings()),
                    ("80/8", MeshSettings(airfoil_intervals=80, spanwise_subdivisions=8))):  # fmt: skip
        if name == "80/8" and ac is None:
            continue
        m = build_mesh(ac, s)
        props = component_properties(m, ac)
        out[name] = {
            "sha256": m.sha256(),
            "triangles": int(len(m.triangles)),
            "components": [[c.name, c.closed, json.dumps(c.tags, sort_keys=True, default=str)]
                           for c in m.components],  # fmt: skip
            "props": [[p.name, p.wetted_area, p.volume] for p in props],
        }
    return out


def main() -> None:
    res = {"example": record(example_aircraft())}
    for n, (secs, sym) in V.CASES.items():
        res[f"r3 {n}"] = record(V._model(secs, sym))
    for seed in range(720000, 720200):
        secs, foils = O.mirror_family(seed)
        try:
            ac = O.wing_doc(secs, True, foils)
        except ValueError:
            continue
        m = build_mesh(ac, MeshSettings())
        props = component_properties(m, ac)
        res[f"family {seed}"] = {"40/4": {
            "sha256": m.sha256(), "triangles": int(len(m.triangles)),
            "components": [[c.name, c.closed, json.dumps(c.tags, sort_keys=True, default=str)]
                           for c in m.components],
            "props": [[p.name, p.wetted_area, p.volume] for p in props]}}  # fmt: skip
    Path(sys.argv[2]).write_text(json.dumps(res, sort_keys=True))
    print(f"{len(res)} models, {sum(len(v) for v in res.values())} meshes")


if __name__ == "__main__":
    main()
