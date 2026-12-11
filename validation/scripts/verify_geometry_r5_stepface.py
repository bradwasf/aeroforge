"""Round-5 verifier: exposed step face checks F1–F4 (§15.1) on whole wings.

Usage: uv run python validation/scripts/verify_geometry_r5_stepface.py FAMILY START STOP OUT.json
FAMILY: cases (V.CASES, START/STOP index the list) | camber | symcross (seeded, see
tests/verify_geometry_r5_oracle.py). Per wing at 40/4 and 80/8:

* F1 every joint ring pair (two consecutive coplanar rings): exact |C1 △ C2| (slab boolean,
  Fraction) against the area of the mesh triangles in that plane;
* F2 edge use of the wing (boundary / inconsistent / non-manifold) and T-junctions near the
  joint planes;
* F3 winding number at each step triangle's centroid ± 1e-6 m along its normal;
* F4 signed volume of the same wing lofted by ``f62389f``'s loft.py (the ruled strip).
Observation script, not a test.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r5_oracle as O  # noqa: E402

from aeroforge.geometry import MeshSettings, build_mesh  # noqa: E402


def _old_loft():
    src = subprocess.run(["git", "-C", str(ROOT), "show", "f62389f:python/aeroforge/geometry/loft.py"],
                         check=True, capture_output=True, text=True).stdout  # fmt: skip
    path = Path(sys.argv[4]).with_suffix(".old_loft.py")
    path.write_text(src)
    spec = importlib.util.spec_from_file_location("old_loft_f62389f", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["old_loft_f62389f"] = mod
    spec.loader.exec_module(mod)
    return mod


def signed_volume(v, t) -> float:
    p = v[t]
    return float(np.sum(np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])))) / 6.0


def check(ac, s, old) -> dict:
    m = build_mesh(ac, s)
    comp = next(c for c in m.components if c.name == "w")
    tags = sorted(k for k in comp.tags if k not in ("role", "symmetric"))
    rec: dict = {"tags": tags}
    if "mitre_invalid" in tags:
        return rec
    tri = m.triangles[m.group("w")]
    v = m.vertices
    rec["edges"] = O.edge_use(tri)
    joints = []
    near = np.zeros(len(v), bool)
    step_mask = np.zeros(len(tri), bool)
    size = float(np.ptp(v[np.unique(tri)], axis=0).max())
    for ss in m.sections:
        if ss.component != "w":
            continue
        for j in O.joint_ring_pairs(ss.rings):
            A3, B3 = ss.rings[j], ss.rings[j + 1]
            o, basis, off = O.plane_basis(np.vstack([A3, B3]))
            A2, B2 = (A3 - o) @ basis[:2].T, (B3 - o) @ basis[:2].T
            exact = O.sym_diff_area(A2, B2)
            pm = O.plane_triangles(v, tri, o, basis[2], tol=1e-9 * max(size, 1.0))
            # only triangles inside the two rings' box (a mirrored joint lies elsewhere)
            lo = np.minimum(A3.min(0), B3.min(0)) - 1e-9
            hi = np.maximum(A3.max(0), B3.max(0)) + 1e-9
            cen = v[tri].mean(axis=1)
            pm &= np.all((cen >= lo) & (cen <= hi), axis=1)
            mesh_a = O.tri_area(v, tri[pm]) if pm.any() else 0.0
            joints.append({"exact": exact, "mesh": mesh_a, "diff": mesh_a - exact,
                           "strip_like": "mitre_step_fallback" in tags, "off_plane": off})  # fmt: skip
            step_mask |= pm
            d = np.abs((v - o) @ basis[2])
            near |= d <= 1e-6
    rec["joints"] = joints
    rec["t_junctions"] = O.t_junctions(v, tri, near, 1e-9) if near.any() else 0
    if step_mask.any() and comp.closed:
        st = tri[step_mask]
        p = v[st]
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        ar = np.linalg.norm(n, axis=1)
        n /= ar[:, None]
        inr = ar / sum(np.linalg.norm(p[:, (q + 1) % 3] - p[:, q], axis=1) for q in range(3))
        # offset 1e-6 m, but at most 1 % of the inradius: on a sliver (inradius down to
        # 1.4e-8 m) a 1e-6 m offset probes beyond the triangle (§15.2, disclosed)
        dl = np.minimum(1e-6, 0.01 * inr)[:, None]
        c = p.mean(axis=1)
        k = np.arange(len(st))
        if len(k) > 60:  # subsample deterministically (cost)
            k = np.linspace(0, len(st) - 1, 60).astype(int)
        w_out = O.winding_number(v, tri, c[k] + dl[k] * n[k])
        w_in = O.winding_number(v, tri, c[k] - dl[k] * n[k])
        rec["winding_bad"] = int(np.sum(np.abs(w_out) >= 0.5) + np.sum(np.abs(w_in - 1) >= 0.5))
        rec["winding_checked"] = len(k)
    vol_new = signed_volume(v, tri)
    mo = old.build_mesh(ac, s)
    to = mo.triangles[mo.group("w")]
    vol_old = signed_volume(mo.vertices, to)
    rec["vol_new"], rec["vol_old"] = vol_new, vol_old
    rec["vol_rel"] = abs(vol_new - vol_old) / max(abs(vol_old), 1e-300)
    rec["area_new_minus_old"] = O.tri_area(v, tri) - O.tri_area(mo.vertices, to)
    return rec


def main() -> None:
    fam, start, stop, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    old = _old_loft()
    names = list(V.CASES)
    res = []
    t0 = time.time()
    for k in range(start, stop):
        if fam == "cases":
            if k >= len(names):
                break
            secs, sym = V.CASES[names[k]]
            label = names[k]
        elif fam == "camber":
            secs, sym = O.camber_wing(k)
            label = str(k)
        else:
            secs, sym = O.symmetric_cross_wing(k)
            label = str(k)
        r = {"case": label}
        for a, b in ((40, 4), (80, 8)):
            try:
                r[f"{a}/{b}"] = check(V._model(secs, sym), MeshSettings(airfoil_intervals=a,
                                      spanwise_subdivisions=b), old)  # fmt: skip
            except Exception as exc:
                r[f"{a}/{b}"] = {"error": repr(exc)[:300]}
        res.append(r)
    Path(out).write_text(json.dumps(res, indent=1))
    print(f"{fam} {start}-{stop}: {len(res)} wings in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
