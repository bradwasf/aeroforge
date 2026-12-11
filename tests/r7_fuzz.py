"""Round-7 AVL re-check: fresh fold and legitimate-shape cases (report §24.1 R7-1).

Not a test file (its name matches no pytest pattern). Run as a script under the CPU semaphore::

    bash .local-tools/cpu-slot.sh uv run python tests/r7_fuzz.py OUT.jsonl [N_PER_FAMILY]

Own generator (``numpy.random.default_rng(20261213)``); no family or parameter is taken from
§22 or §23. Ground truth, flag and miss definitions: §24.1. Uses the verifier-r6 harness only for
the model builder, the r5 exact oracle pairs and the §22.1 thresholds.
"""

from __future__ import annotations

import json
import math
import sys
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))

import r6_harness as h

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.base import SolverError

SEED = 20261213
LATS_A = ((6, 12), (12, 24), (24, 48))
LATS_B = ((6, 24), (12, 48), (24, 96))
LATS_C = ((6, 48), (12, 96), (24, 192))  # short connectors; half model ≤ 4 608 vortices
NUMERICAL = ("avl.lattice_unconverged", "avl.lattice_not_assessed")


# ------------------------------------------------------------------ geometry
def base_wing(rng):
    n = int(rng.integers(3, 7))
    b = rng.uniform(2.0, 6.0)
    cr = rng.uniform(0.4, 2.5)
    lam = rng.uniform(0.25, 1.0)
    sw = math.radians(rng.uniform(-5, 35))
    dh = math.radians(rng.uniform(-3, 10))
    ys = np.sort(np.concatenate([[0.0, b], rng.uniform(0.1 * b, 0.95 * b, n - 2)]))
    secs = []
    for y in ys:
        c = cr * (1 - (1 - lam) * y / b)
        secs.append(((y * math.tan(sw), float(y), y * math.tan(dh)), c))
    return secs


def fold(rng, fam):
    """A base wing cut at a random section k ≥ 1 with a fold attached there."""
    for _ in range(100):
        secs = base_wing(rng)
        k = int(rng.integers(1, len(secs)))
        secs = secs[: k + 1]
        (x, y, z), c = secs[-1]
        e_lo, e_hi = 0.3 * c, 0.9 * y
        if e_hi <= e_lo:
            continue
        e = rng.uniform(e_lo, e_hi)
        f = math.exp(rng.uniform(math.log(0.03), math.log(1.0)))
        hh = f * c * (1 if rng.random() < 0.5 else -1)
        st = rng.uniform(-0.3, 0.3) * c
        tp = rng.uniform(0.5, 1.0)
        par = {"fam": fam, "k": k, "e": e, "f": f, "h": hh, "stagger": st, "taper": tp,
               "c_local": c, "cmax": max(ch for _, ch in secs)}
        if fam == "F1":  # hairpin
            secs = [*secs, ((x + st, y - e, z + hh), c * tp)]
        elif fam == "F2":  # C-fold: vertical connector, then inboard
            secs = [*secs, ((x, y, z + hh), c), ((x + st, y - e, z + hh), c * tp)]
        elif fam == "F3":  # Z-fold: back inboard, then forward outboard again
            e2 = 0.8 * e
            secs = [*secs, ((x + st, y - e, z + hh), c * tp),
                    ((x, y - e + e2, z + 2 * hh), c * tp)]
        elif fam == "F4":  # rounded hairpin: short connector, then back inboard and up
            r = rng.uniform(0.1, 0.6)
            par["r"] = r
            secs = [*secs, ((x, y, z + r * hh), c), ((x + st, y - e, z + hh), c * tp)]
        return secs, par
    raise RuntimeError("no fold")


def legit(rng, i):
    """Legitimate shapes (fresh grid). Returns ({id: (secs, mirrored[, role])}, params)."""
    kind = ["joined1", "joined2", "box", "winglet", "cwing", "gull", "tandem", "canard"][i % 8]
    b = rng.uniform(3, 6)
    c = rng.uniform(0.6, 1.6)
    par = {"kind": kind, "b": b, "c": c}
    if kind in ("joined1", "joined2"):
        H = rng.uniform(0.1, 1.2) * c
        stag = rng.uniform(1.0, 3.0) * c
        yj = rng.uniform(0.7, 1.0) * b
        sw = math.radians(rng.uniform(5, 30))
        front = [((0.0, 0.0, 0.0), c), ((yj * math.tan(sw), yj, 0.0), 0.6 * c)]
        xj, cj = front[-1][0][0], 0.6 * c
        rear = [((xj, yj, 0.0), cj), ((xj + stag, 0.0, H), 0.8 * c)]
        par.update(H=H, stagger=stag)
        if kind == "joined1":  # one surface: front out to the joint, rear back in
            return {"w": (front + rear[1:], True)}, par
        return {"w": (front, True), "r": (rear[::-1], True, "horizontal_tail")}, par
    if kind == "box":
        H = rng.uniform(0.3, 1.0) * b * 0.3
        st = rng.uniform(0.5, 2.0) * c
        secs = [((0.0, 0.0, 0.0), c), ((0.3 * c, b, 0.0), 0.7 * c), ((0.3 * c, b, H), 0.7 * c),
                ((st, 0.0, H), c)]
        par.update(H=H)
        return {"w": (secs, True)}, par
    if kind == "winglet":
        cant = math.radians(rng.uniform(45, 90)) * (1 if rng.random() < 0.7 else -1)
        hw = rng.uniform(0.1, 0.25) * b
        toe = rng.uniform(0, 0.1) * c
        secs = [((0.0, 0.0, 0.0), c), ((0.2 * b, b, 0.05 * b), 0.5 * c),
                ((0.2 * b + 0.3 * c + toe, b + hw * math.cos(cant), 0.05 * b + hw * math.sin(cant)),
                 0.25 * c)]
        par.update(cant=math.degrees(cant))
        return {"w": (secs, True)}, par
    if kind == "cwing":
        hf = rng.uniform(0.15, 0.3) * b
        ext = rng.uniform(0.2, 0.5) * b
        secs = [((0.0, 0.0, 0.0), c), ((0.3 * c, b, 0.0), 0.6 * c), ((0.4 * c, b, hf), 0.5 * c),
                ((0.5 * c, b - ext, hf), 0.4 * c)]
        par.update(hf=hf, ext=ext)
        return {"w": (secs, True)}, par
    if kind == "gull":
        n = int(rng.integers(5, 10))
        ys = np.linspace(0, b, n)
        secs = [((0.1 * y, float(y), 0.15 * b * math.sin(math.pi * y / b) + 0.05 * y),
                 c * (1 - 0.5 * y / b)) for y in ys]
        par.update(n=n)
        return {"w": (secs, True)}, par
    if kind == "tandem":
        g = rng.uniform(0.1, 0.5) * c
        return {"w": ([((0, 0, 0), c), ((0, b, 0), c)], True),
                "t": ([((3 * c, 0, g), c), ((3 * c, b, g), c)], True, "horizontal_tail")}, \
            {**par, "gap": g}
    g = rng.uniform(0.0, 0.3) * c  # canard
    return {"c": ([((0, 0, g), 0.5 * c), ((0, 0.4 * b, g), 0.4 * c)], True, "canard"),
            "w": ([((3 * c, 0, 0), c), ((3 * c + 0.2 * b, b, 0.05 * b), 0.5 * c)], True)}, \
        {**par, "gap": g}


# ------------------------------------------------------------------ truth / flag
def _spec(nc, ns, conv=False, allow=True):
    return {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(5.0), beta=0.0)],
            "convergence": conv,
            "options": {"nchord": nc, "nspan": ns, "allow_uncored_overlap": allow}}


def _placeable_all(ac, lats):
    try:
        g = avl.aircraft_to_avl(ac, options={"nchord": 6, "nspan": 12})
    except SolverError:
        return False
    for _, ns in lats:
        for s in g.surfaces:
            if not avl._placeable(s, ns):
                return False
    return True


def truth(ac):
    lats = next((L for L in (LATS_A, LATS_B, LATS_C) if _placeable_all(ac, L)), None)
    if lats is None:
        return {"na": True}
    cl, cd, why = [], [], []
    with h.half_model():
        for nc, ns in lats:
            try:
                o = execute(h.ADAPTER, ac, _spec(nc, ns))
                a, d = float(o.values["CL"][0]), float(o.values["CD"][0])
            except SolverError as e:
                why.append(f"B1 {nc}x{ns}: {type(e).__name__}: {str(e)[:80]}")
                a = d = math.nan
            if not why and not (math.isfinite(a) and math.isfinite(d)):
                why.append("B1 non-finite")
            cl.append(a)
            cd.append(d)
    if not why:
        if min(cl) <= 0:
            why.append("B2")
        if min(cd) <= 0:
            why.append("B3")
        if abs(cl[2] - cl[1]) > 0.02 * abs(cl[2]) or abs(cl[1] - cl[0]) > 0.05 * abs(cl[2]):
            why.append("B4")
        if abs(cd[2] - cd[1]) > 0.10 * cd[2]:
            why.append("B5")
    return {"na": False, "lats": lats[0][1], "broken": bool(why), "why": why, "cl": cl, "cd": cd}


def flag(ac):
    """Adapter behaviour with default settings: translation, then a default run."""
    try:
        g = avl.aircraft_to_avl(ac)
    except SolverError as e:
        return {"flag": "raise", "msg": str(e)[:160]}
    near = any(f.code == avl.FLAG_NEAR_COINCIDENT for f in g.flags)
    try:
        o = execute(h.ADAPTER, ac, {"conditions": [FlightCondition(
            velocity=30.0, alpha=math.radians(5.0), beta=0.0)]})
    except SolverError as e:
        return {"flag": "near" if near else "run-raise", "msg": str(e)[:160]}
    codes = sorted({f.code for f in o.flags})
    return {"flag": "near" if near else "", "codes": codes,
            "numerical": [c for c in codes if c in NUMERICAL],
            "CL": float(o.values["CL"][0]), "CD": float(o.values["CD"][0])}


def overlap_pairs(wings):
    """Strict near-parallel pair count and smallest separation over the cmax (r5 oracle)."""
    n, dmin = 0, math.inf
    items = list(wings.values())
    for w in items:
        ps = h.self_pairs(w[0])
        n += len(ps)
        cm = max(ch for _, ch in w[0])
        dmin = min([dmin] + [p.sep / cm for p in ps])
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            ps = h.cross_pairs(a[0], a[1], b[0], b[1])
            n += len(ps)
            cm = max(max(ch for _, ch in a[0]), max(ch for _, ch in b[0]))
            dmin = min([dmin] + [p.sep / cm for p in ps])
    return n, float(dmin)


def near_area(ac):
    g = avl.aircraft_to_avl(ac, options={"allow_uncored_overlap": True})
    out = {}
    for s in g.surfaces:
        pan = [avl._Panel(q) for q in avl._lattice_quads(s)][: len(s.sections) - 1]
        c = max(sec.chord for sec in s.sections)
        sh = avl._sheet_distance(pan, pan, c, same=True)
        out[s.name] = {"d_over_c": sh.d / c if math.isfinite(sh.d) else None,
                       "W_over_c2": sh.near_area / c ** 2}
    return out


def run_case(cid, wings, par):
    rec = {"id": cid, **{k: (float(v) if isinstance(v, (float, np.floating)) else v)
                         for k, v in par.items()}}
    try:
        ac = h.model(wings)
    except Exception as e:
        rec["model_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return rec
    rec["n_pairs"], rec["dmin_over_c"] = overlap_pairs(wings)
    try:
        rec["W"] = near_area(ac)
    except SolverError as e:
        rec["W"] = f"{type(e).__name__}"
    rec.update(flag(ac))
    rec["truth"] = truth(ac)
    t = rec["truth"]
    rec["flagged"] = rec["flag"] != ""
    if not t["na"]:
        rec["miss"] = t["broken"] and not rec["flagged"] and rec["n_pairs"] > 0
        rec["silent_miss"] = rec["miss"] and not rec.get("numerical")
        rec["fp"] = (not t["broken"]) and rec["flagged"]
    return rec


def main():
    out = Path(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    # optional: a second batch of some families only, from SEED + 1 (§24.2: F2/F4 top-up)
    fams = sys.argv[3].split(",") if len(sys.argv) > 3 else ["F1", "F2", "F3", "F4"]
    rng = np.random.default_rng(SEED if len(sys.argv) <= 3 else SEED + 1)
    warnings.simplefilter("ignore")
    with out.open("w") as fh:
        for fam in fams:
            for i in range(n if fam != "F3" else max(20, n // 2)):
                secs, par = fold(rng, fam)
                rec = run_case(f"{fam}-{i:03d}", {"w": (secs, True)}, par)
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
        for i in range(48 if len(sys.argv) <= 3 else 0):
            wings, par = legit(rng, i)
            rec = run_case(f"L-{i:03d}-{par['kind']}", wings, par)
            fh.write(json.dumps(rec) + "\n")
            fh.flush()


if __name__ == "__main__":
    main()
