"""Round-5 findings F-R5-1 / F-R5-2 (and F-R5-3, found here): LiftingLine on low-aspect-ratio
surfaces, AeroBuildup and LiftingLine on shallow V-surfaces, AeroBuildup on fins end-plated by a
tailplane.

Criterion (fixed before the run, the same as the Q4 study): a solver at its default settings is
*accurate* for a geometry when |C − C_ref| / |C_ref| ≤ 25 %, with C the coefficient the surface
produces (CY of fins and V-surfaces at α 4°, β 4°; CL of flat wings at the same point).
C_ref = asb.vlm at spanwise 80 × chordwise 20, accepted if within 1 % of 40 × 20 ("ref_ok"
records the rule). The low-aspect-ratio fins miss it by ≤ 0.46 pp (40 → 80 ≤ +1.46 %); 160 × 20
was run on five rows including the largest miss ("ref160_rel": 80 × 20 within 0.7 % of
160 × 20; against the value extrapolated from 40 / 80 / 160 the verifier finds 1.0 … 1.4 %,
round-5 re-check), so the reference error does not move a 25 % boundary. A CY that vanishes by symmetry (Γ = 0) has no
relative error and is reported only in absolute terms ("err_abs").

Families (NACA 0012, root chord 1 m, tip chord λ m, quarter-chord line unswept so LiftingLine's
sweep flag N4 does not apply; aspect ratio AR as the adapters' flags define it
(``asb3d.surface_metrics``): a mirrored surface whose halves are joined is one surface of span
2ℓ and area 2S_half, any other surface or half is its own surface, span ℓ, area S_half):

* F: isolated vertical fin, unmirrored, AR 0.5 … 12, λ 1 and 0.5 (F-R5-1's case);
* F45: isolated unmirrored surface at 45° dihedral, AR 1, 2, 4 (does orientation matter?);
* T: twin vertical fins, mirrored, root LE y = height (gap / height 2, outside every Q4 region),
  half AR 1, 2, 4;
* W: flat mirrored wing, root on the plane, AR 1 … 12, λ 1 and 0.5 (LiftingLine CL);
* V: mirrored V-surface, root on the plane, AR 2 … 64 × Γ 0 … 75°, λ 0.5; λ 1 at AR 8
  (F-R5-2's case is Γ 5.7°, AR 35.5);
* C: the verifier's conventional() aircraft (AR-10 wing, tail, AR-1.5 fin on the tail plane) at
  dihedral 0, 3, 6°: whole-aircraft CY, CL, Cn, to check the flags on a real layout;
* JL / JT: rectangular fin (chord 1, AR 1 … 3) with its root (JL) or tip (JT, a T-tail) on a
  flat mirrored tailplane (chord 1, semispan 1.5); JLS / JTS: the same with semispan 0.75, 3, 6,
  and (fix round 6, computed by validation/scripts/aero_r6_study.py with the same model and
  evaluation) fin AR 4 and 6 at semispan 0.75 … 6 and AR 0.5 at 0.75 and 1.5 (fin CY; Cn about
  x = 0.25 m is ill-conditioned there and not used).

"flags" are the unvalidated flags each run carried when the study ran (before the round-5
F-R5 flags existed); tests/test_solvers_r5_fixes.py recomputes the geometry flags.

Writes validation/reports/aero-r5-low-ar-study.json.
Run (each shard is one CPU-heavy job; the project's machine runs them through its cpu-slot
wrapper): uv run python validation/scripts/aero_r5_low_ar_study.py run K N DIR  (K = 0 … N−1;
jobs already in DIR/part*.json are skipped; start all shards together), then:
uv run python validation/scripts/aero_r5_low_ar_study.py merge DIR
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

TOL = 0.25
SOLVERS = ["asb.aerobuildup", "asb.liftingline", "asb.vlm"]
REF_OPTS = [{"spanwise_resolution": 80, "chordwise_resolution": 20},
            {"spanwise_resolution": 40, "chordwise_resolution": 20}]
AR_F = [0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 6.0, 8.0, 12.0]
AR_W = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 6.0, 8.0, 12.0]
AR_V = [2.0, 4.0, 8.0, 16.0, 32.0, 64.0]
GAM_V = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0, 12.0, 14.0, 20.0, 30.0, 45.0, 60.0,
         75.0]
AR_J = [1.0, 1.5, 2.0, 3.0]
AR_J6 = (0.5, 4.0, 6.0)


def cases() -> list[dict]:
    out = []
    for lam in (1.0, 0.5):
        out += [{"fam": "F", "ar": a, "gam": 90.0, "lam": lam} for a in AR_F]
        out += [{"fam": "W", "ar": a, "gam": 0.0, "lam": lam} for a in AR_W]
    out += [{"fam": "F45", "ar": a, "gam": 45.0, "lam": 1.0} for a in (1.0, 2.0, 4.0)]
    out += [{"fam": "T", "ar": a, "gam": 90.0, "lam": 1.0} for a in (1.0, 2.0, 4.0)]
    out += [{"fam": "V", "ar": a, "gam": g, "lam": 0.5} for a in AR_V for g in GAM_V]
    out += [{"fam": "V", "ar": 8.0, "gam": g, "lam": 1.0} for g in GAM_V]
    out += [{"fam": "C", "ar": None, "gam": g, "lam": None} for g in (0.0, 3.0, 6.0)]
    out += [{"fam": f, "ar": a, "gam": 90.0, "lam": 1.0} for f in ("JL", "JT") for a in AR_J]
    out += [{"fam": f, "ar": a, "gam": 90.0, "lam": 1.0, "ts": ts} for f in ("JLS", "JTS")
            for a in AR_J for ts in (0.75, 3.0, 6.0)]
    # fix round 6 (R5-4: the junction table's aspect-ratio domain), run by aero_r6_study.py
    # (AR 0.5 on semispan 3 and 6: 80 × 20 misses both the 40 × 20 and the 160 × 20 rule, 1.9 % /
    # 1.4 %; not accepted as references, recorded in validation/reports/aero-r6-study.json)
    out += [{"fam": f, "ar": a, "gam": 90.0, "lam": 1.0, "ts": ts} for f in ("JLS", "JTS")
            for a in AR_J6 for ts in ((0.75, 1.5) if a < 1 else (0.75, 1.5, 3.0, 6.0))]
    return out


#: Cases whose 80 × 20 reference misses the 1 % rule, re-checked at 160 × 20.
REF160 = [{"fam": "F", "ar": a, "gam": 90.0, "lam": 1.0} for a in (0.5, 1.0, 2.5)] + [
    {"fam": "V", "ar": 2.0, "gam": 10.0, "lam": 0.5}, {"fam": "V", "ar": 8.0, "gam": 75.0,
                                                      "lam": 0.5}]
REF160_OPTS = {"spanwise_resolution": 160, "chordwise_resolution": 20}


def model(c: dict):
    from aeroforge.model import Aircraft

    if c["fam"] == "C":
        from _verify_aero_common import conventional

        return conventional(dihedral_deg=c["gam"])

    def s(le, ch):
        return {"leading_edge": [float(v) for v in le], "chord": ch, "twist": 0.0,
                "airfoil": "n0012"}

    if c["fam"] in ("JL", "JT", "JLS", "JTS"):
        h = c["ar"]  # chord 1, AR = h
        zt = h if c["fam"] in ("JT", "JTS") else 0.0
        ts = c.get("ts", 1.5)
        wings = {"fin": {"role": "vertical_tail", "symmetric": False,
                         "sections": [s((0.0, 0.0, 0.0), 1.0), s((0.0, 0.0, h), 1.0)]},
                 "tail": {"role": "horizontal_tail", "symmetric": True,
                          "sections": [s((0.0, 0.0, zt), 1.0), s((0.0, ts, zt), 1.0)]}}
        return Aircraft.model_validate({
            "schema_version": 1,
            "meta": {"name": f"r5 junction {c['fam']}", "vehicle_class": "other",
                     "data_status": "test_fixture"},
            "geometry": {"wings": wings, "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                       "moment_reference": [0.25, 0.0, 0.0]}},
            "airfoils": {"n0012": {"naca": "0012"}}})
    lam, ar, g = c["lam"], c["ar"], math.radians(c["gam"])
    cm = 0.5 * (1.0 + lam)
    joined = c["fam"] in ("W", "V")
    ell = 0.5 * ar * cm if joined else ar * cm  # AR = (2ℓ)²/(2ℓ c̄) or ℓ²/(ℓ c̄)
    y0 = ell if c["fam"] == "T" else 0.0
    tip = (0.25 * (1.0 - lam), y0 + ell * math.cos(g), ell * math.sin(g))
    w = {"role": "other", "symmetric": c["fam"] in ("W", "V", "T"),
         "sections": [s((0.0, y0, 0.0), 1.0), s(tip, lam)]}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": f"r5 low-AR {c['fam']}", "vehicle_class": "other",
                 "data_status": "test_fixture"},
        "geometry": {"wings": {"s": w}, "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                      "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def jobs() -> list[tuple[int, str, dict | None]]:
    out = []
    for i, c in enumerate(cases()):
        out += [(i, "asb.vlm", o) for o in REF_OPTS]
        out += [(i, s, None) for s in SOLVERS]
        if c in REF160:
            out.append((i, "asb.vlm", REF160_OPTS))
    return out


def evaluate(job) -> dict:
    from _verify_aero_common import fc, run, scalar

    i, solver, opts = job
    c = cases()[i]
    o = run(solver, model(c), [fc(alpha_deg=4.0, beta_deg=4.0)],
            **({"options": opts} if opts else {}))
    return {"case": c, "solver": solver, "opts": opts,
            **{k: scalar(o.values, k) for k in ("CL", "CY", "CD", "Cl", "Cn")},
            "flags": sorted({f.code for f in o.flags if f.status == "unvalidated"})}


def keys(c: dict) -> list[str]:
    """Judged coefficients. V rows (fix round 6, R5-2): also the rolling and yawing moments,
    except on the flat surface (Γ = 0), whose reference Cl (≈ −2e-4) is < 1 % of its value at
    Γ 1° and not converged (40 → 80 × 20: 2 … 8 %); it is recorded, not judged, as CY there."""
    if c["fam"] == "V":
        return ["CY", "CL"] + (["Cl", "Cn"] if c["gam"] > 0 else [])
    return {"F": ["CY"], "T": ["CY"], "W": ["CL"], "F45": ["CY", "CL"],
            "C": ["CY", "CL", "Cn"], "JL": ["CY"], "JT": ["CY"], "JLS": ["CY"], "JTS": ["CY"]}[c["fam"]]


def done_rows(d: pathlib.Path) -> list[dict]:
    rows = []
    for f in sorted(d.glob("part*.json")):
        rows += json.loads(f.read_text())
    return rows


def merge() -> None:
    rows = done_rows(pathlib.Path(sys.argv[2]))
    out = []
    for c in cases():
        by = [r for r in rows if r["case"] == c]
        ref = next(r for r in by if r["opts"] == REF_OPTS[0])
        mid = next(r for r in by if r["opts"] == REF_OPTS[1])
        ks = keys(c)
        vanish = {k for k in ks if abs(ref[k]) < 1e-9}
        row = {**c, "ref": {k: ref[k] for k in ks},
               "ref_check_rel": {k: (None if k in vanish else mid[k] / ref[k] - 1) for k in ks},
               "ref_ok": all(abs(mid[k] / ref[k] - 1) <= 0.01 for k in ks if k not in vanish),
               **({"ref160_rel": {k: fine[k] / ref[k] - 1 for k in ks}} if (fine := next(
                   (r for r in by if r["opts"] == REF160_OPTS), None)) else {}),
               "solvers": {}}
        for s in SOLVERS:
            r = next(r for r in by if r["solver"] == s and r["opts"] is None)
            e = {k: (None if k in vanish else r[k] / ref[k] - 1) for k in ks}
            row["solvers"][s] = {"value": {k: r[k] for k in ks}, "err_rel": e,
                                 "err_abs": {k: r[k] - ref[k] for k in ks},
                                 "accurate": all(abs(v) <= TOL for v in e.values()
                                                 if v is not None),
                                 "flags": r["flags"]}
        out.append(row)
        print(f"{c['fam']:3s} AR {c['ar'] or 0:5.2f} Γ {c['gam']:4.1f} λ {c['lam'] or 0:.1f} "
              + " ".join(f"ref {k} {ref[k]:+.5f}" for k in ks)
              + f" {'ok' if row['ref_ok'] else 'REF?'} | " + " | ".join(
                  f"{s.split('.')[1][:5]} " + " ".join(
                      (f"{k} {e * 100:+6.1f}%" if (e := row['solvers'][s]['err_rel'][k])
                       is not None else f"{k} Δ{row['solvers'][s]['err_abs'][k]:+.4f}")
                      for k in ks) + ("F" if row["solvers"][s]["flags"] else "")
                  for s in SOLVERS))
    p = ROOT / "validation/reports/aero-r5-low-ar-study.json"
    p.write_text(json.dumps(out, indent=1))


def main() -> None:
    if sys.argv[1] == "run":
        k, n, d = int(sys.argv[2]), int(sys.argv[3]), pathlib.Path(sys.argv[4])
        have = {json.dumps([r["case"], r["solver"], r["opts"]]) for r in done_rows(d)}
        todo = [j for j in jobs()
                if json.dumps([cases()[j[0]], j[1], j[2]]) not in have]
        mine = [j for t, j in enumerate(todo) if t % n == k]
        res = []
        for t, j in enumerate(mine):
            res.append(evaluate(j))
            print(f"shard {k}: {t + 1}/{len(mine)}", flush=True)
        stamp = len(list(d.glob("part*.json")))
        (d / f"part{stamp:02d}_{k}.json").write_text(json.dumps(res))
    else:
        merge()


if __name__ == "__main__":
    main()
