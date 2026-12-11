"""Round-5 fix Q4: error of mirrored surfaces close to their mirror image vs the offset.

Criterion (fixed before the run): a solver at its default settings is *accurate* for a family
at offset d when |C − C_ref| / |C_ref| ≤ 25 % (the round-4 re-check's Q4 requirement), with
C = CY at α 4°, β 4° for the vertical families, CL at α 4°, β 0 for the V-tails as well (added
after the first run, when the re-check's own data showed AeroBuildup's V-tail CL −56 … −93 %;
vertical parallel fins carry no lift) and CL for the horizontal one.
C_ref = asb.vlm at spanwise 80 × chordwise 20, accepted if within 1 % of 40 × 20 (the re-check's
reference rule). d is the offset measure the adapters use, max |y_LE| / max chord.

Families (chord 1 m at the root, 0.7 m at the tip, NACA 0012, mirrored, LE x 0 → 0.3 m):

* V: narrow V-tail, root LE (0, 0, 0), tip LE (0.3, d, 1.5) (the re-check's fin(d));
* P: parallel fin pair, root LE (0, d, 0), tip LE (0.3, d, 1.5) (twin fins 2d apart);
* W: low-aspect-ratio flat wing, root LE (0, 0, 0), tip LE (0.3, d, 0) (semispan d);
* V0, P0: V and P with an unswept quarter-chord line (tip LE x = 0.075 m), so LiftingLine is not
  covered by its sweep flag (N4, > 1.5° quarter-chord sweep).

V is extended to d = 6, 10, 15 (dihedral 14°, 8.5°, 5.7°) to bound AeroBuildup's region. The
P reference at d ≥ 0.5 misses the 1 % rule by ≤ 0.2 pp (40 → 80: +1.09 … +1.20 %); 160 × 20 was
run for d = 0.5, 1, 4 and differs from 80 × 20 by −0.55 / −0.57 / −0.60 %, so the P reference
error is about 0.6 %, which does not move any conclusion (rows keep 80 × 20; "ref_ok" records
the rule).

Writes validation/reports/aero-r5-near-plane-study.json.
Run: uv run python validation/scripts/aero_r5_near_plane_study.py
"""

from __future__ import annotations

import json
import pathlib
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tests"))

BASE = [0.051, 0.1, 0.25, 0.5, 1.0, 1.5, 2.5, 4.0]
OFFSETS = {"V": [*BASE, 6.0, 10.0, 15.0], "P": BASE, "W": BASE, "V0": [*BASE, 6.0, 10.0],
           "P0": BASE}
FAMILIES = list(OFFSETS)
SOLVERS = ["asb.aerobuildup", "asb.liftingline", "asb.vlm"]
TOL = 0.25


def model(fam: str, d: float):
    from aeroforge.model import Aircraft

    def s(le, c):
        return {"leading_edge": [float(v) for v in le], "chord": c, "twist": 0.0,
                "airfoil": "n0012"}

    root, tip = {"V": ((0, 0, 0), (0.3, d, 1.5)), "P": ((0, d, 0), (0.3, d, 1.5)),
                 "W": ((0, 0, 0), (0.3, d, 0.0)), "V0": ((0, 0, 0), (0.075, d, 1.5)),
                 "P0": ((0, d, 0), (0.075, d, 1.5))}[fam]
    w = {"role": "vertical_tail" if fam != "W" else "other", "symmetric": True,
         "sections": [s(root, 1.0), s(tip, 0.7)]}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": f"r5 near-plane {fam}", "vehicle_class": "other",
                 "data_status": "test_fixture"},
        "geometry": {"wings": {"s": w}, "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                      "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def coeff(job):
    fam, d, solver, opts = job
    from _verify_aero_common import fc, run, scalar

    kw = {"options": opts} if opts else {}
    o = run(solver, model(fam, d), [fc(alpha_deg=4.0)], **kw)
    out = {"fam": fam, "d": d, "solver": solver, "opts": opts, "CL": scalar(o.values, "CL"),
           "flags": sorted({f.code for f in o.flags if f.status == "unvalidated"})}
    if fam != "W":
        o = run(solver, model(fam, d), [fc(alpha_deg=4.0, beta_deg=4.0)], **kw)
        out["CY"] = scalar(o.values, "CY")
        out["flags"] = sorted({*out["flags"],
                               *(f.code for f in o.flags if f.status == "unvalidated")})
    return out


def main() -> None:
    ref_opts = [{"spanwise_resolution": 80, "chordwise_resolution": 20},
                {"spanwise_resolution": 40, "chordwise_resolution": 20}]
    jobs = [(f, d, "asb.vlm", o) for f in FAMILIES for d in OFFSETS[f] for o in ref_opts]
    jobs += [(f, d, s, None) for f in FAMILIES for d in OFFSETS[f] for s in SOLVERS]
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(coeff, jobs))
    out = []
    for f in FAMILIES:
        for d in OFFSETS[f]:
            by = [r for r in rows if r["fam"] == f and r["d"] == d]
            keys = {"W": ["CL"], "P": ["CY"], "P0": ["CY"]}.get(f, ["CY", "CL"])
            ref = next(r for r in by if r["opts"] == ref_opts[0])
            mid = next(r for r in by if r["opts"] == ref_opts[1])
            row = {"fam": f, "d": d, "ref": {k: ref[k] for k in keys},
                   "ref_check_rel": {k: mid[k] / ref[k] - 1 for k in keys},
                   "ref_ok": all(abs(mid[k] / ref[k] - 1) <= 0.01 for k in keys),
                   "solvers": {}}
            for s in SOLVERS:
                r = next(r for r in by if r["solver"] == s and r["opts"] is None)
                e = {k: r[k] / ref[k] - 1 for k in keys}
                row["solvers"][s] = {"value": {k: r[k] for k in keys}, "err_rel": e,
                                     "accurate": all(abs(v) <= TOL for v in e.values()),
                                     "flags": r["flags"]}
            out.append(row)
            print(f"{f} d {d:5.3f} " + " ".join(
                f"ref {k} {ref[k]:+.5f} (40x20 {row['ref_check_rel'][k] * 100:+.2f} %)"
                for k in keys) + " | " + " | ".join(
                f"{s.split('.')[1]} " + " ".join(
                    f"{k} {row['solvers'][s]['err_rel'][k] * 100:+6.1f} %" for k in keys)
                + ("F" if row["solvers"][s]["flags"] else "") for s in SOLVERS), flush=True)
    p = pathlib.Path(__file__).resolve().parents[2] / "validation/reports/aero-r5-near-plane-study.json"
    p.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
