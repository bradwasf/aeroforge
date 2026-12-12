# Study script for #39 (branch fix/avl-xfoil-accuracy). Run from the repository root:
#   uv run --extra aero python validation/scripts/aero62r2_d9_estimators.py RAW.json EVAL.json
# Criteria, candidates and sets: validation/reports/aero62-r2-preregistration.md §4 (committed
# before this script). RAW.json is reused if it exists (delete it to re-run AVL).
"""#39: lattice-error estimators E1-E6 against AVL 24 x 96 on set A (verifier) and B (held out)."""
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, "tests")
sys.path.insert(0, "validation/benchmarks")
import benchlib as bl
import score
from aero_canonical import rectangular_wing, tapered_swept_wing

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import ROUND_OFF_REL, AvlAdapter, lattice_error

A = AvlAdapter()
COND = [FlightCondition(velocity=30.0, alpha=math.radians(2.0))]
LATTICES = ((12, 24), (3, 6), (6, 12), (3, 24), (6, 24), (12, 6), (12, 12), (24, 96))
SKIP = ("velocity", "altitude", "alpha", "beta", "p", "q", "r", "mach", "q_dyn")


def wings():
    out = {"A/rectangular": rectangular_wing(aileron=True), "A/tapered_swept": tapered_swept_wing()}
    for case in bl.load_cases():
        if case["geometry"].get("kind") == "wing":
            out["B/" + case["id"]] = score.wing_aircraft(case)
    return out


def run(ac, nc, ns):
    hinge = any(w.control_surfaces for w in ac.geometry.wings.values())
    o = execute(A, ac, {"conditions": COND, "mach": 0.0, "derivatives": True, "strips": False,
                        "hinge_moments": hinge, "convergence": False,
                        "options": {"nchord": nc, "nspan": ns}})
    return {k: float(np.asarray(v)[0]) for k, v in o.values.items()
            if np.asarray(v).shape == (1,) and np.issubdtype(np.asarray(v).dtype, np.floating)
            and k not in SKIP and not k.endswith(("_num_err", "_num_order"))}


def scale_of(k, cb):
    return cb if k.startswith("x_np") else 1.0


def directional(f1, f2, f4, k, cb, rule):
    """(signed error of f4, round-off magnitude) in one direction; NaN when none can be formed."""
    sc = scale_of(k, cb)
    d1, d2 = f1 - f2, f2 - f4
    big = max(sc, abs(f1), abs(f2), abs(f4))
    if max(abs(d1), abs(d2)) <= ROUND_OFF_REL * big:
        return 0.0, max(abs(d1), abs(d2))
    e, _, _ = lattice_error(np.array([f1]), np.array([f2]), np.array([f4]), np.array([1.0]), sc)
    mag = float(e[0])
    mono = d1 * d2 > 0
    if rule == "R" and mono:
        pr = math.log2(d1 / d2)
        if 0.5 <= pr <= 4:
            mag = abs(d2) / (2**pr - 1)
    if not math.isfinite(mag):
        return float("nan"), 0.0
    sign = math.copysign(1.0, d2) if mono else -math.copysign(1.0, d2)
    return sign * mag, 0.0


def estimates(L, k, cb):
    f = L["12x24"][k]
    e1 = float(lattice_error(np.array([L["3x6"][k]]), np.array([L["6x12"][k]]), np.array([f]),
                             np.array([1.0]), scale_of(k, cb))[0][0])
    out = {"E1": e1}
    for rule in ("L", "R"):
        sc_, nc_ = directional(L["3x24"][k], L["6x24"][k], f, k, cb, rule)
        ss_, ns_ = directional(L["12x6"][k], L["12x12"][k], f, k, cb, rule)
        mag = abs(sc_) + abs(ss_) + nc_ + ns_
        sgn = abs(sc_ + ss_) + nc_ + ns_
        out["E2" if rule == "L" else "E3"] = mag
        out["E4" if rule == "L" else "E5"] = sgn
    out["E6"] = max(out["E1"], out["E4"]) if math.isfinite(out["E1"]) and math.isfinite(
        out["E4"]) else float("nan")
    return out


CANDS = ("E1", "E2", "E3", "E4", "E5", "E6")
N_LATTICES = {"E1": 2, "E2": 4, "E3": 4, "E4": 4, "E5": 4, "E6": 6}


def evaluate(raw, refchord):
    per = {}
    for w, L in raw.items():
        cb = refchord[w]
        rows = []
        for k in L["12x24"]:
            if any(k not in L[lat] for lat in L):
                continue
            f, true = L["12x24"][k], abs(L["12x24"][k] - L["24x96"][k])
            if not true > max(1e-4 * abs(f), 1e-9):
                continue
            est = estimates(L, k, cb)
            rows.append({"q": k, "value": f, "true": true,
                         **{c: (est[c] / true if math.isfinite(est[c]) else None)
                            for c in CANDS}})
        per[w] = rows
    summ = {}
    for c in CANDS:
        s = {}
        for w, rows in per.items():
            fin = [r[c] for r in rows if r[c] is not None]
            s[w] = {"n": len(rows), "n_nan": len(rows) - len(fin),
                    "min": min(fin, default=None), "max": max(fin, default=None),
                    "frac_in_0.5_5": (sum(0.5 <= x <= 5 for x in fin) / len(fin)) if fin else 0.0,
                    "under_1": sorted([(r["q"], round(r[c], 3)) for r in rows
                                       if r[c] is not None and r[c] < 1], key=lambda t: t[1])}
        summ[c] = s
    # selection rule (pre-registration §4)
    def nan_ok(c):
        return all(summ[c][w]["n_nan"] <= summ["E1"][w]["n_nan"] + 0.10 * summ[c][w]["n"]
                   for w in per)

    def min_ratio(c):
        return min((summ[c][w]["min"] for w in per if summ[c][w]["min"] is not None),
                   default=math.inf)

    def max_ratio(c):
        return max((summ[c][w]["max"] for w in per if summ[c][w]["max"] is not None),
                   default=math.inf)

    step1 = [c for c in CANDS if nan_ok(c) and min_ratio(c) >= 1.0]
    sel = {"step1_eligible": step1}
    if step1:
        win = min(step1, key=lambda c: (max_ratio(c), N_LATTICES[c]))
        sel |= {"step": 1, "winner": win, "metric": "max ratio",
                "winner_metric": max_ratio(win),
                "E1_eligible": "E1" in step1}
        replaces = win != "E1" and ("E1" not in step1 or max_ratio(win) < max_ratio("E1"))
    else:
        step2 = [c for c in CANDS if nan_ok(c) and min_ratio(c) >= 0.5]
        sel["step2_eligible"] = step2

        def minfrac(c):
            return min(summ[c][w]["frac_in_0.5_5"] for w in per)

        if step2:
            win = max(step2, key=lambda c: (minfrac(c), -max_ratio(c)))
            sel |= {"step": 2, "winner": win, "metric": "min over wings of frac in [0.5, 5]",
                    "winner_metric": minfrac(win), "E1_metric": minfrac("E1"),
                    "E1_eligible": "E1" in step2}
            replaces = win != "E1" and ("E1" not in step2 or minfrac(win) > minfrac("E1"))
        else:
            sel |= {"step": None, "winner": None}
            replaces = False
    sel["replaces_E1"] = bool(replaces)
    sel["min_ratio"] = {c: min_ratio(c) for c in CANDS}
    sel["max_ratio"] = {c: max_ratio(c) for c in CANDS}
    sel["nan_ok"] = {c: nan_ok(c) for c in CANDS}
    return per, summ, sel


if __name__ == "__main__":
    raw_path, eval_path = Path(sys.argv[1]), Path(sys.argv[2])
    W = wings()
    refchord = {w: float(ac.geometry.reference.chord) for w, ac in W.items()}
    raw = json.loads(raw_path.read_text()) if raw_path.exists() else {}
    for w, ac in W.items():
        if w in raw:
            continue
        raw[w] = {}
        for nc, ns in LATTICES:
            raw[w][f"{nc}x{ns}"] = run(ac, nc, ns)
            print(w, nc, ns, flush=True)
        raw_path.write_text(json.dumps(raw, indent=1))
    per, summ, sel = evaluate(raw, refchord)
    eval_path.write_text(json.dumps({"selection": sel, "summary": summ, "per_quantity": per},
                                    indent=1))
    for c in CANDS:
        for w, s in summ[c].items():
            print(f"{c} {w}: n={s['n']} nan={s['n_nan']} min={s['min']} max={s['max']} "
                  f"in[0.5,5]={s['frac_in_0.5_5']:.0%} under1={s['under_1'][:4]}")
    print(json.dumps(sel, indent=1))
