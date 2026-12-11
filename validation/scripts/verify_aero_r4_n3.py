"""Round-4 re-check, E-N3.1/E-N3.2/E-N3.3: mirrored root unfolded tip to tip.

* Mirrored canonical wing vs the same wing entered tip to tip (canonical), VLM spanwise
  10/20/40/80/160 (chordwise 10) and LiftingLine 8/16/32/64; NACA 2412 AR 10 (chord 1 m,
  half-span 5 m along the dihedral line), dihedral 2/4/7/15°, root twist 0 and +2°; and a
  35° V-tail (root chord 1.0, tip 0.6, span 1.5 m, NACA 0012, incidence −2°).
* E-N3.3: the D12 wing (chord 1.3 m, half-span 5 m, 3° dihedral, NACA 2412, α 2°) with its root
  LE at y0 = 0, 2e-9, 1e-6, 1e-4, 1e-3 m, VLM n × n = 10, 16, 26, 32.

Writes validation/reports/aero-r4-n3.json. Run: uv run python validation/scripts/verify_aero_r4_n3.py
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tests"))

from _verify_aero_common import DEG, fc, run, scalar

FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}


def _ac(wings, ref, vehicle="fixed_wing"):
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r4 n3", "vehicle_class": vehicle, "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref}, "airfoils": FOILS})


def _s(le, c, tw=0.0, af="n2412"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": float(tw),
            "airfoil": af}


def wing(form, dih, root_tw=0.0, foil="n2412", y0=0.0, chord=1.0, b2=5.0):
    g = dih * DEG

    def tip(s):
        return (0.0, s * (y0 + b2 * math.cos(g)), b2 * math.sin(g))

    ref = {"area": 2 * b2 * chord, "span": 2 * b2, "chord": chord,
           "moment_reference": [0.25 * chord, 0.0, 0.0]}
    if form == "mirrored":
        w = {"role": "main_wing", "sections": [_s((0, y0, 0), chord, root_tw, foil),
                                                _s(tip(1), chord, 0.0, foil)]}
    else:
        w = {"role": "main_wing", "symmetric": False,
             "sections": [_s(tip(-1), chord, 0.0, foil), _s((0, 0, 0), chord, root_tw, foil),
                          _s(tip(1), chord, 0.0, foil)]}
    return _ac({"w": w}, ref)


def vtail(form, inc=-2.0):
    g = 35 * DEG
    tip = lambda s: (0.4, s * 1.5 * math.cos(g), 1.5 * math.sin(g))  # noqa: E731
    th = inc * DEG
    ref = {"area": 2.4, "span": 2.46, "chord": 0.8, "moment_reference": [0.2, 0.0, 0.0]}
    if form == "mirrored":
        w = {"role": "v_tail", "sections": [_s((0, 0, 0), 1.0, th, "n0012"),
                                             _s(tip(1), 0.6, th, "n0012")]}
    else:
        w = {"role": "v_tail", "symmetric": False,
             "sections": [_s(tip(-1), 0.6, th, "n0012"), _s((0, 0, 0), 1.0, th, "n0012"),
                          _s(tip(1), 0.6, th, "n0012")]}
    return _ac({"v": w}, ref, "other")


def cl(method, model, alpha, **opt):
    o = run(method, model, [fc(alpha_deg=alpha)], options=opt)
    return scalar(o.values, "CL"), [f.code for f in o.flags]


def main() -> None:
    out: dict = {"pairs": [], "gap": []}
    cases = [(f"AR10 2412 dih {d} tw {t}", (lambda f, d=d, t=t: wing(f, d, t * DEG)))
             for d in (2.0, 4.0, 7.0, 15.0) for t in (0.0, 2.0)]
    cases.append(("V-tail 35 inc -2", vtail))
    for name, mk in cases:
        for method, res_list, key in (("asb.vlm", (10, 20, 40, 80, 160), "spanwise_resolution"),
                                      ("asb.liftingline", (8, 16, 32, 64), "spanwise_resolution")):
            rows = []
            for r in res_list:
                opt = {key: r}
                if method == "asb.vlm":
                    opt["chordwise_resolution"] = 10
                m, _ = cl(method, mk("mirrored"), 4.0, **opt)
                t, _ = cl(method, mk("tip"), 4.0, **opt)
                rows.append({"res": r, "mirrored": m, "tip_to_tip": t,
                             "rel": abs(m - t) / max(abs(m), abs(t))})
            c = [x["mirrored"] for x in rows]
            d1 = [c[i + 1] - c[i] for i in range(len(c) - 1)]
            mono = all(x * d1[0] > 0 for x in d1) and all(
                abs(d1[i + 1]) < abs(d1[i]) for i in range(len(d1) - 1))
            out["pairs"].append({"case": name, "method": method, "rows": rows,
                                 "max_rel": max(x["rel"] for x in rows),
                                 "monotone_shrinking": mono})
            print(f"{name:26s} {method:16s} max rel {max(x['rel'] for x in rows):.1e} "
                  f"CL {' / '.join(f'{v:.5f}' for v in c)} monotone+shrinking {mono}", flush=True)
    for y0 in (0.0, 2e-9, 1e-6, 1e-4, 1e-3):
        row = {"y0": y0, "cl": {}}
        for n in (10, 16, 26, 32):
            v, flags = cl("asb.vlm", wing("mirrored", 3.0, y0=y0, chord=1.3), 2.0,
                          spanwise_resolution=n, chordwise_resolution=n)
            row["cl"][n] = v
            row.setdefault("flags", {})[n] = flags
        out["gap"].append(row)
        print("gap y0", y0, row["cl"], row["flags"][32], flush=True)
    p = pathlib.Path(__file__).resolve().parents[2] / "validation/reports/aero-r4-n3.json"
    p.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
