"""Round-6 re-check (verifier): analysis of validation/reports/aero-r6-recheck.json under the
rules committed in validation/reports/aero-adapters-verification.md, "Round-6 re-check".

  uv run python validation/scripts/verify_aero_r6_recheck_analyse.py
"""

from __future__ import annotations

import itertools
import json
import math
import pathlib
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation" / "scripts"))

import verify_aero_r6_recheck_study as st  # noqa: E402

MOMENT_FLOOR = 0.002  # |C_ref| below which a moment's relative error is not judged
FORCE_FLOOR = 0.002   # the same for CY / CL (a flat surface's CY is not judged)
MISS, BAND_LO = 0.27, 0.23


def _k(c):
    return json.dumps(c, sort_keys=True)


def conv(rows):
    seqs = defaultdict(dict)
    for r in rows:
        seqs[(_k(r["case"]), r["solver"])][r["opts"]["spanwise_resolution"]] = r
    print("== R6-E1 convergence (chordwise 10; spanwise 10 / 20 / 40 / 80)")
    out = []
    for (ck, s), d in sorted(seqs.items()):
        ns = sorted(d)
        line = [f"{ck} {s}"]
        ok_all = True
        for q in ("CL", "CY", "Cn"):
            v = [d[n][q] for n in ns]
            if any(math.isnan(x) for x in v):
                line.append(f"  {q}: error {[d[n].get('error') for n in ns]}")
                ok_all = False
                continue
            fin = v[-1]
            if abs(fin) < 1e-3:
                line.append(f"  {q}: {[f'{x:.5f}' for x in v]} (|C| < 1e-3, not judged)")
                continue
            steps = [b - a for a, b in itertools.pairwise(v)]
            slack = 0.002 * abs(fin)
            shrink = all(abs(steps[i + 1]) <= abs(steps[i]) + slack for i in range(len(steps) - 1))
            nosign = all(x * fin > 0 for x in v)
            dflt = abs(v[0] / fin - 1)
            if s == "asb.vlm":
                lim = 0.05 if q == "CL" else 0.10
                ok = shrink and nosign and (q == "Cn" or dflt <= lim)
            else:
                ok = abs(v[-1] / v[-2] - 1) <= 0.02 and (q == "Cn" or dflt <= 0.05) and nosign
            ok_all &= ok
            line.append(f"  {q}: {[f'{x:.5f}' for x in v]} steps {[f'{x:+.5f}' for x in steps]} "
                        f"default {dflt * 100:.2f} % {'ok' if ok else 'FAIL'}")
        flags = sorted({f["code"] for n in ns for f in d[n]["flags"]})
        line.append(f"  flags: {flags}")
        print("\n".join(line))
        out.append((ck, s, ok_all, flags))
    return out


def core(rows):
    print("== R6-E2(b) core radius: shipped vs r_c 1e-8 (relative difference)")
    d = {(_k(r["case"]), json.dumps(r["opts"]), r["rc"]): r for r in rows}
    worst = 0.0
    for c in st.CORE_MODELS:
        for o in st.CORE_OPTS:
            a, b = d.get((_k(c), json.dumps(o), "ship")), d.get((_k(c), json.dumps(o), "1e-8"))
            if a is None or b is None:
                continue
            rel = {q: abs(a[q] - b[q]) / max(abs(b[q]), 1e-12) for q in st.KEYS}
            worst = max(worst, max(rel[q] for q in ("CL", "CD", "Cm", "CY", "Cn")))
            print(f"{_k(c)} {o['spanwise_resolution']}x{o['chordwise_resolution']}: "
                  + " ".join(f"{q} {a[q]:.6f} Δ {rel[q]:.1e}" for q in st.KEYS))
    print(f"worst relative difference (CL CD Cm CY Cn): {worst:.2e}")


def main_set(rows):
    print("== R6-E3 fresh realistic cases (α 4°, β 4°)")
    by = defaultdict(dict)
    for r in rows:
        tag = r["solver"] if r["opts"] is None else f"ref{r['opts']['spanwise_resolution']}"
        by[_k(r["case"])][tag] = r
    stats = defaultdict(lambda: {"carried_needed": 0, "over": 0, "over_cases": []})
    misses, band, unaccepted = [], [], []
    for ck, d in by.items():
        c = json.loads(ck)
        ref, r40 = d.get("ref80"), d.get("ref40")
        if ref is None or r40 is None:
            continue
        for s in st.SOLVERS:
            r = d.get(s)
            if r is None:
                continue
            errs = {}
            for q in st.judged(c):
                floor = MOMENT_FLOOR if q in ("Cl", "Cm", "Cn") else FORCE_FLOOR
                if abs(ref[q]) < floor:
                    continue
                if abs(ref[q] / r40[q] - 1) > 0.01:
                    unaccepted.append((ck, q, ref[q] / r40[q] - 1))
                    continue
                errs[q] = r[q] / ref[q] - 1
            named = defaultdict(list)
            for f in r["flags"]:
                for q in f["quantities"]:
                    named[q].append(f["code"])
            for q, e in errs.items():
                if abs(e) > MISS and not named.get(q):
                    misses.append((ck, s, q, e, sorted({f["code"] for f in r["flags"]})))
                elif BAND_LO <= abs(e) <= MISS and not named.get(q):
                    band.append((ck, s, q, e))
            for f in r["flags"]:
                fq = [q for q in f["quantities"] if q in errs]
                if not fq:
                    continue
                if any(abs(errs[q]) > MISS for q in fq):
                    stats[f["code"]]["carried_needed"] += 1
                elif all(abs(errs[q]) < BAND_LO for q in fq):
                    stats[f["code"]]["over"] += 1
                    stats[f["code"]]["over_cases"].append(f"{ck} {s}")
            print(f"{ck} {s}: " + " ".join(f"{q} {e * 100:+.1f}%" for q, e in errs.items())
                  + f" | flags {sorted({f['code'] for f in r['flags']})}")
    print("\n== reference not accepted (80 vs 40 × 20 > 1 %):")
    for u in unaccepted:
        print(f"  {u[0]} {u[1]} {u[2] * 100:+.2f} %")
    print("\n== MISSES (|error| > 27 %, no flag names the quantity):")
    for m in misses:
        print(f"  {m[0]} {m[1]} {m[2]} {m[3] * 100:+.1f} % flags {m[4]}")
    print("\n== band 23 … 27 %, unflagged:")
    for b in band:
        print(f"  {b[0]} {b[1]} {b[2]} {b[3] * 100:+.1f} %")
    print("\n== per flag: carried where needed / over-flags")
    for code, v in sorted(stats.items()):
        print(f"  {code}: needed+carried {v['carried_needed']}, over-flags {v['over']}")
        for oc in v["over_cases"]:
            print(f"      over: {oc}")


def main() -> None:
    data = json.loads((ROOT / "validation" / "reports" / "aero-r6-recheck.json").read_text())
    conv(data.get("conv", []))
    core(data.get("core", []))
    main_set(data.get("main", []) + data.get("extra", []))


if __name__ == "__main__":
    main()
