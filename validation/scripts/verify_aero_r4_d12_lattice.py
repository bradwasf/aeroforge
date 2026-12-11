"""Round-4 re-check, E-D12.1 (singular-lattice root cause) and the twisted-kink lattices (Q6).

Runs the canonical D12 wing (rectangular, chord 1.3 m, half-span 5 m along the 3° dihedral
line, NACA 2412 or 0012, α 2°) through the ``asb.vlm`` adapter of whatever AeroForge is on the
import path (run once normally and once with PYTHONPATH pointing at a ``git archive`` of
717f4bf) and captures the solved ``VortexLatticeMethod`` with a wrapper around its ``run``
(results unchanged). For each lattice it reports CL and the smallest distance from a
collocation point to a trailing leg of a *different* horseshoe (semi-infinite, from the
left/right vortex vertices along the trailing direction), divided by the smallest strip width
(|right − left| of the bound legs): a regular lattice has this ratio O(0.5) (a collocation point
sits mid-strip between its own legs, and neighbouring strips share those legs); a value ≪ 0.5
means a collocation point lies next to a foreign leg.

Usage: uv run python validation/scripts/verify_aero_r4_d12_lattice.py LABEL [cases...]
cases: d12 (n × n 16, 26, 28, 30, 32 for 2412 and 0012), d12v (the verifier's exact\nthree-section wing), vtail, winglet.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))


def min_foreign_leg_distance(vlm) -> tuple[float, float]:
    """(min distance [m], min distance / min strip width) over collocation points and the
    trailing legs of other horseshoes."""
    c = np.asarray(vlm.collocation_points, float)
    lv = np.asarray(vlm.left_vortex_vertices, float)
    rv = np.asarray(vlm.right_vortex_vertices, float)
    d = (np.asarray(vlm.steady_freestream_direction, float)
         if vlm.align_trailing_vortices_with_wind else np.array([1.0, 0.0, 0.0]))
    d = d / np.linalg.norm(d)
    n = len(c)
    best = np.full(n, np.inf)
    for verts in (lv, rv):
        for s in range(0, n, 512):
            cc = c[s:s + 512, None, :]
            rel = cc - verts[None, :, :]
            t = np.clip(rel @ d, 0.0, None)
            perp = rel - t[..., None] * d
            dist = np.linalg.norm(perp, axis=2)
            idx = np.arange(s, min(s + 512, n))
            # exclude the point's own horseshoe; a leg shared with an adjacent horseshoe at the
            # same vertex is the own leg too: exclude legs whose vertex coincides with one of
            # the own horseshoe's vertices
            own_l, own_r = lv[idx], rv[idx]
            same = (np.linalg.norm(verts[None, :, :] - own_l[:, None, :], axis=2) < 1e-12) | (
                np.linalg.norm(verts[None, :, :] - own_r[:, None, :], axis=2) < 1e-12)
            dist[same] = np.inf
            best[idx] = np.minimum(best[idx], dist.min(axis=1))
    width = float(np.min(np.linalg.norm(rv - lv, axis=1)))
    m = float(best.min())
    return m, m / width


def run_case(model, opts, alpha=2.0):
    import aerosandbox as asb
    from _verify_aero_common import fc, run, scalar

    cap = {}
    orig = asb.VortexLatticeMethod.run

    def wrapped(self, *a, **k):
        cap["vlm"] = self
        return orig(self, *a, **k)

    asb.VortexLatticeMethod.run = wrapped
    try:
        o = run("asb.vlm", model, [fc(alpha_deg=alpha)], options=opts)
        cl, err = scalar(o.values, "CL"), None
        flags = [f.code for f in o.flags]
    except Exception as e:  # SolverError on the guarded code
        cl, err, flags = math.nan, f"{type(e).__name__}", []
    finally:
        asb.VortexLatticeMethod.run = orig
    dist, ratio = min_foreign_leg_distance(cap["vlm"])
    return {"CL": cl, "error": err, "flags": flags, "min_leg_dist_m": dist,
            "min_leg_dist_over_width": ratio, "n_panels": len(cap["vlm"].collocation_points)}


def d12_wing(foil, verifier=False):
    """``verifier=True``: the AVL/XFOIL round-2 verifier's exact wing (``doc(tail=False,
    fin=False, taper=False)`` on verify/avl-xfoil-r2: sections at y = 0, 2.5, 5 m, z = y tan 3°)."""
    from aeroforge.model import Aircraft

    g = 3 * math.pi / 180

    def s(le):
        return {"leading_edge": list(le), "chord": 1.3, "twist": 0.0, "airfoil": foil}

    if verifier:
        secs = [s((0, 0, 0)), s((0, 2.5, 2.5 * math.tan(g))), s((0, 5.0, 5.0 * math.tan(g)))]
    else:
        secs = [s((0, 0, 0)), s((0, 5 * math.cos(g), 5 * math.sin(g)))]
    w = {"role": "main_wing", "sections": secs}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "d12", "vehicle_class": "fixed_wing",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 13.0, "span": 10.0, "chord": 1.3,
                                                       "moment_reference": [0.325, 0, 0]}},
        "airfoils": {"n2412": {"naca": "2412"}, "n0012": {"naca": "0012"}}})


def main() -> None:
    label = sys.argv[1]
    cases = sys.argv[2:] or ["d12"]
    out = {}
    if "d12" in cases:
        for foil in ("n2412", "n0012"):
            for n in (16, 26, 28, 30, 32):
                r = run_case(d12_wing(foil), {"spanwise_resolution": n, "chordwise_resolution": n})
                out[f"d12 {foil} {n}"] = r
                print(label, "d12", foil, n, r, flush=True)
    if "d12v" in cases:
        for foil in ("n2412", "n0012"):
            for n in (16, 26, 28, 30, 32):
                r = run_case(d12_wing(foil, True),
                             {"spanwise_resolution": n, "chordwise_resolution": n})
                out[f"d12v {foil} {n}"] = r
                print(label, "d12v", foil, n, r, flush=True)
    if "vtail" in cases or "winglet" in cases:
        sys.path.insert(0, str(ROOT / "validation" / "scripts"))
        import verify_aero_r3_orientation as r3
        import verify_aero_r4_n3 as m

        for name, model in (("vtail -2", m.vtail("mirrored", -2.0)),
                            ("vtail 0", m.vtail("mirrored", 0.0)),
                            ("winglet", r3._winglet())):
            if name.split()[0] not in cases:
                continue
            for res in (32, 128, 200, 240):
                r = run_case(model, {"spanwise_resolution": res}, alpha=4.0)
                out[f"{name} {res}"] = r
                print(label, name, res, r, flush=True)
    p = ROOT / f"validation/reports/aero-r4-d12-lattice-{label}.json"
    p.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
