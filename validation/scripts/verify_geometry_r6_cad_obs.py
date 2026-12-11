"""§17 B1–B5: the B-rep step face against the exact exposed area (one case per process).

Prints one JSON object. Run in a fresh ``python -I`` process per case (OCP can SIGSEGV;
a crash is the caller's exit code, never this script's problem):

``python -I validation/scripts/verify_geometry_r6_cad_obs.py CASE SCALE LEVEL [strip]``

CASE is a key of ``CASES`` below; SCALE multiplies every length; LEVEL 0 = 40/4, 1 = 80/8.
Per wing solid: BRepCheck, shells, free edges (``ShapeAnalysis_FreeBounds``), volume
(adaptive ``BRepGProp``, eps 1e-12 and 1e-13), area of the planar faces lying in each joint
plane (the step faces), the exact |D₁ △ D₂| of the same C₁, C₂ rings
(``verify_geometry_r6_oracle.sym_diff_area``), the mesh volume and area, the reported errors,
and the warnings. With ``strip`` the stepped construction is disabled (the fallback).
"""

from __future__ import annotations

import json
import math
import sys
import time
import warnings
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "python"))

import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r6_oracle as O  # noqa: E402

R = math.radians


def _general(kink, sign=1.0, dihedral=0.0, c=(2.0, 1.0, 0.4), tw=(5, -8, 10), sweep=(0.8, 0.5)):
    d, k = R(dihedral), R(dihedral + kink)
    y1, z1 = sign * 3.0 * math.cos(d), 3.0 * math.sin(d)
    return [
        dict(le=[0.0, 0.0, 0.0], chord=c[0], twist=R(tw[0]), foil="2412"),
        dict(le=[sweep[0], y1, z1], chord=c[1], twist=R(tw[1]), foil="2412"),
        dict(le=[sweep[0] + sweep[1], y1 + sign * math.cos(k), z1 + math.sin(k)], chord=c[2],
             twist=R(tw[2]), foil="0012"),
    ]  # fmt: skip


CASES: dict[str, tuple[list, bool]] = {
    n: V.CASES[n]
    for n in ("A3 kink 120", "A4 kink 150", "A9 kink down -60", "A6 kink 50, twist+taper+sweep+blend",
              "A6s same, symmetric root on y=0, dihedral 6", "P2 36deg kink, twist -28.6 (RC2)",
              "A7 close kinks 20/20/20, 0.1 m panels", "A5 kink 170 (fold risk)")
} | {
    "X1 kink 160": (_general(160.0), False),
    "X2 kink -150": (_general(-150.0), False),
    "X3 kink 90 chord 2->0.3 jump": (_general(90.0, c=(2.0, 2.0, 0.3), sweep=(0.2, 1.5)), False),
    "X4 kink 120 twist jump": (_general(120.0, tw=(0, 25, -25)), False),
    "X5 kink 60 symmetric dihedral 20": (_general(60.0, dihedral=20.0), True),
    "X6 kink 165 thin->thick": (
        [dict(le=[0, 0, 0], chord=1.5, twist=0.0, foil="0006"),
         dict(le=[0.3, 2.5, 0], chord=1.2, twist=R(3), foil="0006"),
         dict(le=[0.5, 2.5 + math.cos(R(165)), math.sin(R(165))], chord=0.8, twist=R(-4),
              foil="0018")], False),  # fmt: skip
}


def scaled(secs, k):
    return [dict(s, le=[k * x for x in s["le"]], chord=k * s["chord"]) for s in secs]


def model(secs, sym):
    return V._model(secs, sym)


def main() -> None:
    name, k, lv = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
    strip = len(sys.argv) > 4 and sys.argv[4] == "strip"
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    import aeroforge.geometry.cad as cad
    from aeroforge.geometry import MeshSettings, build_mesh, component_properties
    from aeroforge.geometry.properties import coarsened_settings, refined_settings, richardson_errors

    secs, sym = CASES[name]
    ac = model(scaled(secs, k), sym)
    s = MeshSettings(airfoil_intervals=40 * 2**lv, spanwise_subdivisions=4 * 2**lv)
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unh = coarsened_settings(s)
    (err,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unh)
    if strip:
        def _no(*a, **kw):
            raise cad.CadError("disabled by the verifier (strip variant)")

        cad._stepped_solid = _no
    with warnings.catch_warnings(record=True) as wl:
        warnings.simplefilter("always")
        t0 = time.perf_counter()
        try:
            solids = cad.build_solids(ac, s)
            fail = None
        except cad.CadError as exc:
            solids, fail = [], f"{type(exc).__name__}: {exc}"
        t_cad = time.perf_counter() - t0
    out = {"case": name, "scale": k, "level": lv, "strip": strip, "build_error": fail,
           "t_build_solids": t_cad,
           "warnings": [f"{w.category.__name__}: {str(w.message)[:160]}" for w in wl],
           "mesh_volume": props[0].volume, "mesh_area": props[0].wetted_area,
           "vol_err": err.volume, "area_err": err.wetted_area, "method": err.method,
           "tags": sorted(t for t in m.components[0].tags if t not in ("role", "symmetric"))}  # fmt: skip
    ss = next(x for x in m.sections if x.component == "w")
    joints = []
    for j in ss.steps:
        A, B = ss.rings[j], ss.rings[j + 1]
        c0 = A.mean(axis=0)
        _, _, vt = np.linalg.svd(np.vstack([A, B]) - c0)
        nrm = vt[2]
        a2, f = O.project_to_plane(A, nrm)
        b2, _ = O.project_to_plane(B, nrm)
        exact = float(O.sym_diff_area(a2, b2)) * f
        joints.append({"j": j, "origin": c0, "normal": nrm, "exact": exact, "cad": 0.0,
                       "faces": 0})  # fmt: skip
    solids_out = []
    for comp, shape in solids:
        if comp != "w":
            continue
        rec = {"valid": bool(BRepCheck_Analyzer(shape).IsValid())}
        shells = 0
        ex = TopExp_Explorer(shape, TopAbs_SHELL)
        while ex.More():
            shells += 1
            ex.Next()
        rec["shells"] = shells
        fb = ShapeAnalysis_FreeBounds(shape, 1e-7, False, False)
        rec["free_wires"] = 0
        exw = TopExp_Explorer(fb.GetOpenWires(), TopAbs_EDGE)
        while exw.More():
            rec["free_wires"] += 1
            exw.Next()
        for eps in (1e-12, 1e-13):
            g = GProp_GProps()
            BRepGProp.VolumeProperties_s(shape, g, eps)
            rec[f"volume_{eps:g}"] = g.Mass()
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(shape, g, 1e-12)
        rec["area"] = g.Mass()
        exf = TopExp_Explorer(shape, TopAbs_FACE)
        while exf.More():
            fc = TopoDS.Face_s(exf.Current()) if hasattr(TopoDS, "Face_s") else TopoDS.Face(exf.Current())
            ad = BRepAdaptor_Surface(fc)
            if ad.GetType() == GeomAbs_Plane:
                pl = ad.Plane()
                d = pl.Axis().Direction()
                n = np.array([d.X(), d.Y(), d.Z()])
                loc = pl.Location()
                o = np.array([loc.X(), loc.Y(), loc.Z()])
                for jt in joints:
                    scl = max(1.0, float(np.abs(ss.rings).max()))
                    if abs(abs(n @ jt["normal"]) - 1) < 1e-9 and abs((o - jt["origin"]) @ jt["normal"]) < 1e-7 * scl:
                        gf = GProp_GProps()
                        BRepGProp.SurfaceProperties_s(fc, gf, 1e-12)
                        jt["cad"] += gf.Mass()
                        jt["faces"] += 1
            exf.Next()
        _ = BRep_Tool
        solids_out.append(rec)
    out["solids"] = solids_out
    out["joints"] = [{k2: (v.tolist() if isinstance(v, np.ndarray) else v) for k2, v in jt.items()
                      if k2 not in ("origin", "normal")} for jt in joints]  # fmt: skip
    print(json.dumps(out))


if __name__ == "__main__":
    main()
