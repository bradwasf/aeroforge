"""Fix round 6 (round-5 re-check R5-1, R5-6, R5-7, R5-4): measurements behind the round-6 fixes.

Criterion (fixed before the run, as for Q4 and F-R5): a solver at its default settings is
*accurate* when |C − C_ref| / |C_ref| ≤ 25 %; C_ref = asb.vlm at spanwise 80 × chordwise 20,
accepted if within 1 % of 40 × 20 ("ref_ok"). α 4°, β 4°, NACA 0012, quarter-chord unswept.

Families:

* H / U (R5-7): a flat mirrored tailplane (chord 1, semispan AR/2, AR 2 … 8) end-plated at its
  tips by vertical plates (chord 1) of height q × semispan (q 0.25 … 2), through the tailplane
  (H, z −h/2 … h/2) or above it only (U, z 0 … h: a 90° winglet or twin-boom fins). C = CL.
* JLS / JTS (R5-4 domain): the F-R5-3 fin-on-tailplane families extended to fin AR 0.5, 4
  and 6 (plate semispan 0.75 … 6), C = CY. Computed here, recorded in
  validation/reports/aero-r5-low-ar-study.json with the other junction rows (the table source).
* JTW (R5-6): twin fins (chord 1, AR 1.2 and 2.5) rooted at y 0.6 or 1.2 on a tailplane of
  chord 1 and semispan 2, now measurable (the adapter inserts the host stations). C = CY, CL.
* JS / JC (R5-4 domain of the junction table): fins (AR 1.5 and 2, plate semispan = height)
  tapered λ 0.5 with quarter-chord sweep 10°, 20°, 40° (root on the plate or T-tail), and
  rectangular fins canted to Γ 80° and 85° (root on the plate). C = CY. The junction table's
  domain extends to a fin shape when its estimate is within 5 pp of the measured error there
  (rule fixed before the run).
* unaccepted (R5-4): the AR-0.5 fin rooted on a plate of semispan 3 and 6 (JLS): 80 × 20 misses
  the reference rule (40 → 80 −1.2 % / −1.9 %, 80 → 160 +1.0 % / +1.4 %), so these rows are not
  table data; recorded with errors against both 80 × 20 and 160 × 20.
* conv: VLM refinement sequences of the round-6 fixes (no reference): JTW (R5-6; AR 2.5 at
  y 0.6 is the pair whose fin roots were taken for joined before the fix) and the untwisted
  AR-0.3 fin at scale 1 and 0.1 (R5-1).

Writes validation/reports/aero-r6-study.json.
Run: uv run python validation/scripts/aero_r6_study.py run[-extra] K N DIR  (K = 0 … N−1, one CPU-heavy
job each; the project's machine wraps each in its cpu-slot script), then
uv run python validation/scripts/aero_r6_study.py merge DIR
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "validation" / "scripts"))

TOL = 0.25
SOLVERS = ["asb.aerobuildup", "asb.liftingline", "asb.vlm"]
UNACCEPTED = [{"fam": "JLS", "ar": 0.5, "gam": 90.0, "lam": 1.0, "ts": ts} for ts in (3.0, 6.0)]
REF160_OPTS = {"spanwise_resolution": 160, "chordwise_resolution": 20}
REF_OPTS = [{"spanwise_resolution": 80, "chordwise_resolution": 20},
            {"spanwise_resolution": 40, "chordwise_resolution": 20}]
AR_H = [2.0, 3.0, 4.0, 6.0, 8.0]
Q_H = [0.25, 0.5, 1.0, 2.0]
CONV_N = [10, 20, 40, 80, 160]
CONV_FIN_N = [40, 80, 120, 144, 160, 200, 240, 280, 320]


def cases() -> list[dict]:
    out = [{"fam": f, "ar": a, "q": q} for f in ("H", "U") for a in AR_H for q in Q_H]
    out += [{"fam": "JTW", "ar": a, "yf": y} for a in (1.2, 2.5) for y in (0.6, 1.2)]
    return out


def extra_cases() -> list[dict]:
    """Second batch (run with ``run-extra``): H / U at q 3 (the re-check's H-tail has q 2.67),
    and the JS / JC junction-domain fins."""
    out = [{"fam": f, "ar": a, "q": 3.0} for f in ("H", "U") for a in AR_H]
    out += [{"fam": "JS", "end": e, "ar": a, "lam": 0.5, "sw": sw}
            for e in ("root", "tip") for a in (1.5, 2.0) for sw in (10.0, 20.0, 40.0)]
    out += [{"fam": "JC", "ar": 2.0, "gam": g} for g in (80.0, 85.0)]
    return out


def conv_cases() -> list[tuple[dict, dict]]:
    out = [({"fam": "JTW", "ar": a, "yf": y},
            {"spanwise_resolution": n, "chordwise_resolution": 10})
           for a, y in ((1.2, 1.2), (2.5, 0.6)) for n in CONV_N]
    out += [({"fam": "FIN03", "scale": s}, {"spanwise_resolution": n, "chordwise_resolution": nc})
            for s in (1.0, 0.1) for nc in (10, 20) for n in CONV_FIN_N]
    return out


def _s(le, c):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": 0.0,
            "airfoil": "n0012"}


def _ac(wings, ref=None, name="r6 study"):
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": name, "vehicle_class": "other", "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref or {
            "area": 1.0, "span": 1.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def model(c: dict):
    f = c["fam"]
    if f in ("H", "U"):
        s = c["ar"] / 2.0
        h = c["q"] * s
        z0, z1 = (-h / 2, h / 2) if f == "H" else (0.0, h)
        return _ac({"tail": {"role": "horizontal_tail", "symmetric": True,
                             "sections": [_s((0, 0, 0), 1.0), _s((0, s, 0), 1.0)]},
                    "plate": {"role": "vertical_tail", "symmetric": True,
                              "sections": [_s((0, s, z0), 1.0), _s((0, s, z1), 1.0)]}})
    if f in ("JLS", "JTS"):
        import aero_r5_low_ar_study as low

        return low.model(c)
    if f == "JTW":
        h = c["ar"]
        return _ac({"fin": {"role": "vertical_tail", "symmetric": True,
                            "sections": [_s((0, c["yf"], 0), 1.0), _s((0, c["yf"], h), 1.0)]},
                    "tail": {"role": "horizontal_tail", "symmetric": True,
                             "sections": [_s((0, 0, 0), 1.0), _s((0, 2.0, 0), 1.0)]}})
    if f == "JS":  # tapered, swept fin on a plate (semispan = height) at its root or tip
        lam = c["lam"]
        h = c["ar"] * (1 + lam) / 2
        xt = 0.25 * (1 - lam) + h * math.tan(math.radians(c["sw"]))
        zp, xp = (0.0, 0.0) if c["end"] == "root" else (h, xt)
        return _ac({"fin": {"role": "vertical_tail", "symmetric": False,
                            "sections": [_s((0, 0, 0), 1.0), _s((xt, 0, h), lam)]},
                    "tail": {"role": "horizontal_tail", "symmetric": True,
                             "sections": [_s((xp, 0, zp), 1.0), _s((xp, h, zp), 1.0)]}})
    if f == "JC":  # rectangular fin canted to Γ, root on a plate (semispan = height)
        h, g = c["ar"], math.radians(c["gam"])
        return _ac({"fin": {"role": "vertical_tail", "symmetric": False,
                            "sections": [_s((0, 0, 0), 1.0),
                                         _s((0, h * math.cos(g), h * math.sin(g)), 1.0)]},
                    "tail": {"role": "horizontal_tail", "symmetric": True,
                             "sections": [_s((0, 0, 0), 1.0), _s((0, h, 0), 1.0)]}})
    if f == "FIN03":  # the re-check's AR-0.3, λ-0.3 untwisted fin, scaled
        sc, lam = c["scale"], 0.3
        h = 0.3 * (1 + lam) / 2
        return _ac({"fin": {"role": "vertical_tail", "symmetric": False, "sections": [
            _s((0, 0, 0), sc), _s((0.25 * sc * (1 - lam), 0, h * sc), lam * sc)]}},
            ref={"area": sc * sc, "span": sc, "chord": sc, "moment_reference": [0.25 * sc, 0, 0]})
    raise ValueError(f)


def keys(c: dict) -> list[str]:
    return {"H": ["CL"], "U": ["CL"], "JLS": ["CY"], "JTS": ["CY"], "JTW": ["CY", "CL"],
            "JS": ["CY"], "JC": ["CY"]}[c["fam"]]


def jobs(extra: bool = False) -> list[tuple[dict, str, dict | None]]:
    out = []
    for c in (extra_cases() if extra else cases()):
        out += [(c, "asb.vlm", o) for o in REF_OPTS]
        out += [(c, s, None) for s in SOLVERS]
    if not extra:
        out += [(c, "asb.vlm", o) for c, o in conv_cases()]
    return out


def evaluate(job) -> dict:
    from _verify_aero_common import fc, run, scalar

    c, solver, opts = job
    try:
        o = run(solver, model(c), [fc(alpha_deg=4.0, beta_deg=4.0)],
                **({"options": opts} if opts else {}))
    except Exception as e:  # recorded, not hidden (a refinement sequence may raise)
        return {"case": c, "solver": solver, "opts": opts, "error": f"{type(e).__name__}: {e}"}
    return {"case": c, "solver": solver, "opts": opts,
            **{k: scalar(o.values, k) for k in ("CL", "CY", "CD", "Cl", "Cn")},
            "flags": sorted({f.code for f in o.flags if f.status == "unvalidated"})}


def merge(d: pathlib.Path) -> None:
    rows = []
    for f in sorted(d.glob("part*.json")):
        rows += json.loads(f.read_text())
    out: dict[str, list] = {"cases": [], "conv": []}
    missing = []
    for c in cases() + extra_cases():  # JLS / JTS: aero_r5_low_ar_study.py merges them
        by = [r for r in rows if r["case"] == c]
        if not by:
            missing.append(c)
            continue
        ref = next(r for r in by if r["opts"] == REF_OPTS[0])
        mid = next(r for r in by if r["opts"] == REF_OPTS[1])
        ks = keys(c)
        row = {**c, "ref": {k: ref[k] for k in ks},
               "ref_check_rel": {k: mid[k] / ref[k] - 1 for k in ks},
               "ref_ok": all(abs(mid[k] / ref[k] - 1) <= 0.01 for k in ks), "solvers": {}}
        for s in SOLVERS:
            r = next(r for r in by if r["solver"] == s and r["opts"] is None)
            e = {k: r[k] / ref[k] - 1 for k in ks}
            row["solvers"][s] = {"value": {k: r[k] for k in ks}, "err_rel": e,
                                 "accurate": all(abs(v) <= TOL for v in e.values()),
                                 "flags": r["flags"]}
        out["cases"].append(row)
        print(f"{c} " + " ".join(f"ref {k} {ref[k]:+.5f}" for k in ks)
              + f" {'ok' if row['ref_ok'] else 'REF?'} | " + " | ".join(
                  f"{s.split('.')[1][:5]} " + " ".join(
                      f"{k} {row['solvers'][s]['err_rel'][k] * 100:+6.1f}%" for k in ks)
                  + ("F" if row["solvers"][s]["flags"] else "") for s in SOLVERS))
    out["unaccepted"] = []
    for c in UNACCEPTED:
        by = [r for r in rows if r["case"] == c]
        if len(by) < 6:
            missing.append(c)
            continue
        ref = {lbl: next(r for r in by if r["opts"] == o)["CY"]
               for lbl, o in (("40x20", REF_OPTS[1]), ("80x20", REF_OPTS[0]),
                              ("160x20", REF160_OPTS))}
        out["unaccepted"].append({**c, "ref_CY": ref, "solvers": {
            s: {"CY": (v := next(r for r in by if r["solver"] == s and r["opts"] is None)["CY"]),
                "err_rel_80": v / ref["80x20"] - 1, "err_rel_160": v / ref["160x20"] - 1}
            for s in SOLVERS}})
        print("unaccepted", c, ref)
    for c, o in conv_cases():
        r = next(r for r in rows if r["case"] == c and r["opts"] == o)
        out["conv"].append(r)
        print("conv", c, o["spanwise_resolution"], o["chordwise_resolution"],
              r.get("error") or f"CL {r['CL']:+.6f} CY {r['CY']:+.6f} {r['flags']}")
    if missing:  # never write a partial study
        raise SystemExit(f"{len(missing)} cases not run yet, e.g. {missing[0]}")
    (ROOT / "validation/reports/aero-r6-study.json").write_text(json.dumps(out, indent=1))


def main() -> None:
    if sys.argv[1] in ("run", "run-extra"):
        k, n, d = int(sys.argv[2]), int(sys.argv[3]), pathlib.Path(sys.argv[4])
        extra = sys.argv[1] == "run-extra"
        mine = [j for t, j in enumerate(jobs(extra)) if t % n == k]
        res = []
        for t, j in enumerate(mine):
            res.append(evaluate(j))
            print(f"shard {k}: {t + 1}/{len(mine)}", flush=True)
        (d / f"part_{'extra_' if extra else ''}{k}.json").write_text(json.dumps(res))
    else:
        merge(pathlib.Path(sys.argv[2]))


if __name__ == "__main__":
    main()
