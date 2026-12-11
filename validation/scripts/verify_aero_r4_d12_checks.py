"""Round-4 re-check, E-D12.2 (non-physical guard) and E-D12.3 (condition-number flag).

* ``guard``: legitimate high-lift VLM cases; reports |CL| / bound (bound = 4π × lifting area /
  S_ref, the adapter's) and any SolverError.
* ``cond``: regular lattices chosen to push κ₁ up (low aspect ratio with fine spanwise and
  chordwise spacing, very fine chordwise spacing, strong sweep); κ₁ from the adapter's own
  ``lattice_diagnostics`` (captured), CL at the lattice and at a coarser one.
* ``coplanar``: wing (chord 1 m, half-span 5 m, NACA 0012) + coplanar tail (chord 0.6 m, z = 0,
  x = 4 m) whose half-span is scanned in small steps so that tail collocation points pass the
  wing's trailing legs; CL and κ₁ per span. A CL spike with κ₁ ≤ 3e5 is a missed flag.

Writes validation/reports/aero-r4-d12-checks-<mode>.json. Run:
uv run python validation/scripts/verify_aero_r4_d12_checks.py guard|cond|coplanar
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

DEG = math.pi / 180


def _s(le, c, af="n0012", tw=0.0):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": float(tw),
            "airfoil": af}


def _ac(wings, ref, vehicle="fixed_wing"):
    from aeroforge.model import Aircraft

    foils = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"},
             "n6412": {"naca": "6412"}, "n9412": {"naca": "9412"}}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r4 d12", "vehicle_class": vehicle,
                                      "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref}, "airfoils": foils})


def rect(b2, c, af="n0012", sweep=0.0, z=0.0, x=0.0, role="main_wing"):
    return {"role": role, "sections": [_s((x, 0, z), c, af),
                                       _s((x + b2 * math.tan(sweep * DEG), b2, z), c, af)]}


def solve(model, opts=None, alpha=4.0, **fckw):
    from _verify_aero_common import fc, run, scalar

    from aeroforge.solvers.aero import asb3d

    cap = {}
    orig = asb3d.lattice_diagnostics

    def wrap(vlm, s, c):
        out = orig(vlm, s, c)
        cap["d"], cap["area"] = out, float(np.sum(vlm.areas))
        return out

    asb3d.lattice_diagnostics = wrap
    try:
        o = run("asb.vlm", model, [fc(alpha_deg=alpha, **fckw)], options=opts or {})
        res = {"CL": scalar(o.values, "CL"), "flags": sorted(f.code for f in o.flags),
               "error": None}
    except Exception as e:
        res = {"CL": math.nan, "flags": [], "error": f"{type(e).__name__}: {str(e)[:120]}"}
    finally:
        asb3d.lattice_diagnostics = orig
    if "d" in cap:
        res["cond"] = cap["d"]["cond"]
        res["n_panels"] = cap["d"]["n_panels"]
        res["lifting_area"] = cap["area"]
    return res


def guard():
    ref10 = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]}
    cases = {
        "AR10 NACA 6412 α10": (_ac({"w": rect(5, 1, "n6412")}, ref10), {}, 10.0, {}),
        "AR10 NACA 9412 α10": (_ac({"w": rect(5, 1, "n9412")}, ref10), {}, 10.0, {}),
        "AR10 NACA 9412 α10 32x32": (_ac({"w": rect(5, 1, "n9412")}, ref10),
                                     {"spanwise_resolution": 32, "chordwise_resolution": 32},
                                     10.0, {}),
        "AR1 NACA 0012 α10": (_ac({"w": rect(0.5, 1)}, {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                         "moment_reference": [0.25, 0, 0]}),
                              {}, 10.0, {}),
        "biplane gap 0.3c 2412 α10": (_ac({"w": rect(5, 1, "n2412"),
                                           "u": rect(5, 1, "n2412", z=0.3, role="other")},
                                          ref10), {}, 10.0, {}),
        "S_ref = 0.1 × area, 9412 α10": (_ac({"w": rect(5, 1, "n9412")},
                                             {"area": 1.0, "span": 10.0, "chord": 1.0,
                                              "moment_reference": [0.25, 0, 0]}), {}, 10.0, {}),
        "wing+tail q̂ rate (q 2 rad/s, V 40)": (
            _ac({"w": rect(5, 1, "n2412"), "t": rect(1.5, 0.6, x=4.0, role="horizontal_tail")},
                ref10), {}, 10.0, {"q": 2.0}),
        "wing p̂ (p 2 rad/s)": (_ac({"w": rect(5, 1, "n2412")}, ref10), {}, 10.0, {"p": 2.0}),
    }
    out = {}
    for name, (m, o, a, kw) in cases.items():
        r = solve(m, o, a, **kw)
        bound = 4 * math.pi * r.get("lifting_area", math.nan) / m.geometry.reference.area
        r["bound"] = bound
        r["CL_over_bound"] = abs(r["CL"]) / bound if r["error"] is None else None
        out[name] = r
        print(f"{name:40s} CL {r['CL']:.4f} bound {bound:.3g} ratio {r['CL_over_bound']} "
              f"err {r['error']}", flush=True)
    return out


def cond():
    cases = [
        ("AR0.5 64x64", rect(0.25, 1.0), {"spanwise_resolution": 64, "chordwise_resolution": 64}),
        ("AR0.5 48x48", rect(0.25, 1.0), {"spanwise_resolution": 48, "chordwise_resolution": 48}),
        ("AR1 96x32", rect(0.5, 1.0), {"spanwise_resolution": 96, "chordwise_resolution": 32}),
        ("AR1 48x32", rect(0.5, 1.0), {"spanwise_resolution": 48, "chordwise_resolution": 32}),
        ("AR10 10x150", rect(5, 1.0), {"spanwise_resolution": 10, "chordwise_resolution": 150}),
        ("AR10 10x75", rect(5, 1.0), {"spanwise_resolution": 10, "chordwise_resolution": 75}),
        ("AR10 200x4", rect(5, 1.0), {"spanwise_resolution": 200, "chordwise_resolution": 4}),
        ("AR10 100x4", rect(5, 1.0), {"spanwise_resolution": 100, "chordwise_resolution": 4}),
        ("AR4 sweep60 64x32", rect(2, 1.0, sweep=60), {"spanwise_resolution": 64,
                                                       "chordwise_resolution": 32}),
        ("AR4 sweep60 32x16", rect(2, 1.0, sweep=60), {"spanwise_resolution": 32,
                                                       "chordwise_resolution": 16}),
        ("AR2 sweep70 64x32", rect(1, 1.0, sweep=70), {"spanwise_resolution": 64,
                                                       "chordwise_resolution": 32}),
        ("AR2 sweep70 32x16", rect(1, 1.0, sweep=70), {"spanwise_resolution": 32,
                                                       "chordwise_resolution": 16}),
    ]
    out = {}
    for name, w, o in cases:
        b2 = w["sections"][1]["leading_edge"][1]
        m = _ac({"w": w}, {"area": 2 * b2, "span": 2 * b2, "chord": 1.0,
                           "moment_reference": [0.25, 0, 0]})
        r = solve(m, o)
        out[name] = r
        print(f"{name:22s} N {r.get('n_panels')} CL {r['CL']:.5f} cond {r.get('cond', 0):.3g} "
              f"flags {[f for f in r['flags'] if 'camber' not in f]} {r['error'] or ''}",
              flush=True)
    return out


def coplanar():
    out = {}
    ref = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]}
    for b2t in np.round(np.linspace(1.50, 1.70, 41), 4):
        m = _ac({"w": rect(5, 1.0), "t": rect(float(b2t), 0.6, x=4.0, role="horizontal_tail")},
                ref)
        r = solve(m, {"spanwise_resolution": 10, "chordwise_resolution": 10})
        out[str(b2t)] = r
        print(f"tail half-span {b2t:.4f} CL {r['CL']:.6f} cond {r.get('cond', 0):.3g} "
              f"{[f for f in r['flags'] if 'camber' not in f]} {r['error'] or ''}", flush=True)
    return out


if __name__ == "__main__":
    mode = sys.argv[1]
    res = {"guard": guard, "cond": cond, "coplanar": coplanar}[mode]()
    (ROOT / f"validation/reports/aero-r4-d12-checks-{mode}.json").write_text(
        json.dumps(res, indent=1, default=str))
