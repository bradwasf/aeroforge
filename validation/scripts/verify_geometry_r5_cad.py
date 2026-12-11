"""Round-5 verifier: CAD export step faces vs the mesh (§15.1 row K2).

Run in a fresh isolated interpreter (OCP can SIGSEGV; its unit statics are process-global):
    uv run python -I validation/scripts/verify_geometry_r5_cad.py OUT.json
For A3, A4, A9 at 40/4 and 160/16: the B-rep of ``cad.build_solids`` (``BRepGProp`` adaptive area of
every face and volume, ``BRepCheck_Analyzer``), the faces lying in the joint plane (sampled on a
21×21 parameter grid, max distance ≤ 1e-7 m), against the mesh's triangles in that plane and
the gated area / volume error. Also: what ``build_solids`` does with a ``self_intersecting``
and a ``mitre_invalid`` wing. Observation script, not a test.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r5_oracle as O  # noqa: E402

from aeroforge.geometry import MeshSettings, build_mesh, component_properties  # noqa: E402
from aeroforge.geometry.cad import build_solids  # noqa: E402
from aeroforge.geometry.properties import (  # noqa: E402
    coarsened_settings,
    refined_settings,
    richardson_errors,
)


def brep(shape, o, n):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    n = np.asarray(n, float) / np.linalg.norm(n)
    vp = GProp_GProps()
    # adaptive integration: the default fixed-order rule under-integrates B-spline faces
    # (tests/test_geometry_cad.py, −20 % on a NACA prism)
    BRepGProp.VolumeProperties_s(shape, vp, 1e-9, True)
    sp = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, sp, 1e-9)
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    faces = []
    while ex.More():
        f = TopoDS.Face(ex.Current())
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(f, g, 1e-9)
        ad = BRepAdaptor_Surface(f)
        us = np.linspace(ad.FirstUParameter(), ad.LastUParameter(), 21)
        vs = np.linspace(ad.FirstVParameter(), ad.LastVParameter(), 21)
        d = 0.0
        for u in us:
            for v in vs:
                p = ad.Value(u, v)
                d = max(d, abs((np.array([p.X(), p.Y(), p.Z()]) - o) @ n))
        faces.append({"area": float(g.Mass()), "plane_dist": float(d)})
        ex.Next()
    return {
        "valid": bool(BRepCheck_Analyzer(shape).IsValid()),
        "volume": vp.Mass(),
        "area": sp.Mass(),
        "faces": faces,
    }


def main() -> None:
    out = {}
    for name in ("A4 kink 150", "A3 kink 120", "A9 kink down -60"):
        secs, sym = V.CASES[name]
        ac = V._model(secs, sym)
        _, joints, _ = V._wing_spec(secs, sym)
        o, n = (np.asarray(x, float) for x in joints[1])
        for a, b in ((40, 4), (160, 16)):
            s = MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b)
            m = build_mesh(ac, s)
            props = component_properties(m, ac)
            cs, un = coarsened_settings(s)
            (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)),
                                     build_mesh(ac, cs), un)  # fmt: skip
            tri = m.triangles[m.group("w")]
            pm = O.plane_triangles(m.vertices, tri, o, n)
            ((_, shape),) = build_solids(ac, s)
            b_ = brep(shape, o, n)
            step_cad = sum(f["area"] for f in b_["faces"] if f["plane_dist"] <= 1e-7)
            out[f"{name} {a}/{b}"] = {
                "mesh_area": props[0].wetted_area, "mesh_volume": props[0].volume,
                "err_area": e.wetted_area, "err_volume": e.volume, "method": e.method,
                "mesh_step": O.tri_area(m.vertices, tri[pm]),
                "cad_step": step_cad, "cad_area": b_["area"], "cad_volume": b_["volume"],
                "cad_valid": b_["valid"], "n_faces": len(b_["faces"]),
                "n_plane_faces": int(sum(f["plane_dist"] <= 1e-7 for f in b_["faces"])),
            }  # fmt: skip
            print(name, a, b, json.dumps(out[f"{name} {a}/{b}"]), flush=True)
    # invalid wings: are they exported, and with what warning?
    u_turn = V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012")
    sym_root = V._secs_panels([(30, 3.0)], foil="0012", root=(0.0, 0.02, 0.0))
    for label, secs, sym in (("u_turn (self_intersecting)", u_turn, False),
                             ("symmetric root y=0.02, dihedral 30", sym_root, True)):  # fmt: skip
        ac = V._model(secs, sym)
        m = build_mesh(ac, MeshSettings())
        solids = build_solids(ac, MeshSettings())
        out[label] = {
            "mesh_tags": sorted(k for k in m.components[0].tags if k not in ("role", "symmetric")),
            "mesh_warnings": len(m.warnings),
            "solids_exported": len(solids),
            "valid": [
                brep(sh, np.zeros(3), np.array([0.0, 1.0, 0.0]))["valid"] for _, sh in solids
            ],
        }
        print(label, json.dumps(out[label]), flush=True)
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
