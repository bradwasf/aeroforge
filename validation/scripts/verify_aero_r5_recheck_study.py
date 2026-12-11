"""Round-5 re-check (verifier): independent geometries for F-R5-1 … F-R5-3, the reference
convergence (E4), the JSON reruns (E6) and Q6 (E7). Expectations: validation/reports/
aero-adapters-verification.md, "Round-5 re-check", fixed before this script was run.

Geometries are the verifier's own (not the implementer's 200 rows): see ``cases()``. Every run is
α 4°, β 4°. Per case: asb.vlm 80 × 20 (reference) and 40 × 20 (reference check), and
asb.aerobuildup, asb.liftingline, asb.vlm at default settings. Each run records CL, CD, CY, Cl,
Cm, Cn and its flags (code, status, quantities, message).

Usage (each shard is one CPU-heavy job; run each through the machine's cpu-slot wrapper):
  uv run python validation/scripts/verify_aero_r5_recheck_study.py run SET K N DIR
      SET = main | ref | rerun | q6; results appended to DIR/SET-K.jsonl (restartable)
  uv run python validation/scripts/verify_aero_r5_recheck_study.py merge DIR
      → validation/reports/aero-r5-recheck.json
"""

from __future__ import annotations

import json
import math
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "validation" / "scripts"))

DEG = math.pi / 180.0
REF80 = {"spanwise_resolution": 80, "chordwise_resolution": 20}
REF40 = {"spanwise_resolution": 40, "chordwise_resolution": 20}
SOLVERS = ("asb.aerobuildup", "asb.liftingline", "asb.vlm")
KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


# ------------------------------------------------------------------------------ geometry
def _s(le, c, tw=0.0, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": float(tw),
            "airfoil": af}


def _ac(wings, bodies=None, ref=None, name="r5 recheck"):
    from aeroforge.model import Aircraft

    geo = {"wings": wings, "reference": ref or {"area": 1.0, "span": 1.0, "chord": 1.0,
                                                "moment_reference": [0.25, 0.0, 0.0]}}
    if bodies:
        geo["bodies"] = bodies
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": name, "vehicle_class": "other", "data_status": "test_fixture"},
        "geometry": geo, "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}})


def _fin(ar, lam, sweep_q=0.0, x0=0.0, y0=0.0, z0=0.0, cr=1.0):
    """Unmirrored vertical fin, root chord cr at (x0, y0, z0): AR = h² / S."""
    h = ar * cr * (1 + lam) / 2
    xt = x0 + 0.25 * cr * (1 - lam) + h * math.tan(sweep_q * DEG)
    return {"role": "vertical_tail", "symmetric": False,
            "sections": [_s((x0, y0, z0), cr), _s((xt, y0, z0 + h), lam * cr)]}


def _vsurf(ar, gam, lam, sweep_q=0.0, cr=1.0, x0=0.0, z0=0.0, role="other"):
    """Mirrored surface rooted on y = 0 (joined): AR = (2ℓ)² / (2 S_half) = 2ℓ / c̄."""
    ell = ar * cr * (1 + lam) / 4
    g = gam * DEG
    tip = (x0 + 0.25 * cr * (1 - lam) + ell * math.tan(sweep_q * DEG), ell * math.cos(g),
           z0 + ell * math.sin(g))
    return {"role": role, "symmetric": True, "sections": [_s((x0, 0, z0), cr), _s(tip, lam * cr)]}


def _plate(semispan, chord, x_le, z, role="horizontal_tail"):
    return {"role": role, "symmetric": True,
            "sections": [_s((x_le, 0, z), chord), _s((x_le, semispan, z), chord)]}


def _fuselage(z_top=0.4):
    r = z_top
    return {"fus": {"role": "fuselage", "stations": [
        {"center": [-3.0, 0, 0], "width": 0.0, "height": 0.0},
        {"center": [-2.0, 0, 0], "width": 2 * r, "height": 2 * r, "shape": "ellipse"},
        {"center": [0.6, 0, 0], "width": 2 * r, "height": 2 * r, "shape": "ellipse"},
        {"center": [1.6, 0, 0.1], "width": 0.1, "height": 0.1, "shape": "ellipse"}]}}


def model(c: dict):
    f = c["fam"]
    if f == "F":  # isolated fin (E1)
        return _ac({"fin": _fin(c["ar"], c["lam"], c.get("sw", 0.0))})
    if f in ("W", "V"):  # flat wing / V-surface, mirrored, joined (E1, E2)
        return _ac({"s": _vsurf(c["ar"], c.get("gam", 0.0), c["lam"], c.get("sw", 0.0))})
    if f == "D":  # delta-like: straight TE, λ 0.1
        lam, ar = 0.1, c["ar"]
        ell = ar * (1 + lam) / 4
        return _ac({"s": {"role": "other", "symmetric": True, "sections": [
            _s((0, 0, 0), 1.0), _s((1 - lam, ell, 0), lam)]}})
    if f == "FUS":  # fin on a fuselage, no tailplane (E1, E3)
        return _ac({"fin": _fin(c["ar"], 0.5, z0=0.4)}, bodies=_fuselage(0.4))
    if f == "CAN":  # canard (chord 0.8) ahead of an AR-8 wing (E1, E3)
        ref = {"area": 8.0, "span": 8.0, "chord": 1.0, "moment_reference": [0.0, 0.0, 0.0]}
        return _ac({"wing": _plate(4.0, 1.0, 0.0, 0.0, "main_wing"),
                    "canard": _plate(c["ar"] * 0.8 / 2, 0.8, -3.0, 0.2, "canard")}, ref=ref)
    if f in ("TB", "TBN"):  # twin booms: fins at y ±1.5 (on the tailplane tips for TB)
        h = c["ar"] * 0.7
        fin = {"role": "vertical_tail", "symmetric": True,
               "sections": [_s((0, 1.5, 0), 0.8), _s((0.1, 1.5, h), 0.6)]}
        w = {"fin": fin}
        if f == "TB":
            w["tail"] = _plate(1.5, 0.8, 0.0, 0.0)
        return _ac(w)
    if f in ("JR", "JT", "JX"):  # fin root / tip / middle on a tailplane (E1, E3)
        lam, sw, cp = c.get("lam", 1.0), c.get("sw", 0.0), c.get("cp", 1.0)
        fin = _fin(c["ar"], lam, sw)
        h = fin["sections"][1]["leading_edge"][2]
        z = {"JR": 0.0, "JT": h, "JX": 0.5 * h}[f]
        x_le = 0.5 - 0.5 * cp if f != "JT" else fin["sections"][1]["leading_edge"][0] + \
            0.5 * lam - 0.5 * cp
        return _ac({"fin": fin, "tail": _plate(c["q"] * h, cp, x_le, z)})
    if f == "JH":  # H-tail: fins through the tailplane tips (y = 1.5), z −h/2 … h/2
        h = c["ar"]
        fin = {"role": "vertical_tail", "symmetric": True,
               "sections": [_s((0, 1.5, -h / 2), 1.0), _s((0, 1.5, h / 2), 1.0)]}
        return _ac({"fin": fin, "tail": _plate(1.5, 1.0, 0.0, 0.0)})
    if f == "JTW":  # twin fins rooted on a tailplane inboard of its tips
        h = c["ar"]
        fin = {"role": "vertical_tail", "symmetric": True,
               "sections": [_s((0, 1.2, 0), 1.0), _s((0, 1.2, h), 1.0)]}
        return _ac({"fin": fin, "tail": _plate(2.0, 1.0, 0.0, 0.0)})
    if f == "WL":  # AR-8 wing + winglets (root on the wing tip), cant c["cant"] from horizontal
        g = c["cant"] * DEG
        h = c["h"]
        wl = {"role": "other", "symmetric": True,
              "sections": [_s((0.1, 4.0, 0), 0.8), _s((0.4, 4.0 + h * math.cos(g),
                                                       h * math.sin(g)), 0.4)]}
        ref = {"area": 8.0, "span": 8.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}
        return _ac({"wing": _plate(4.0, 1.0, 0.0, 0.0, "main_wing"), "wl": wl}, ref=ref)
    if f == "CONV":
        from _verify_aero_common import conventional

        return conventional(dihedral_deg=c["gam"])
    if f in ("CFT", "CFO"):  # conventional()'s fin + tailplane / fin only, no wing
        from _verify_aero_common import conventional

        d = conventional().model_dump(mode="json")
        d["geometry"]["wings"].pop("wing")
        if f == "CFO":
            d["geometry"]["wings"].pop("htail")
        for w in d["geometry"]["wings"].values():
            w["control_surfaces"] = {}
        d["meta"]["vehicle_class"] = "other"
        from aeroforge.model import Aircraft

        return Aircraft.model_validate(d)
    if f == "VU":  # the V entered tip to tip, unmirrored
        ell = c["ar"] * 0.75 / 2
        g = c["gam"] * DEG
        xt = 0.25 * 0.5
        return _ac({"s": {"role": "other", "symmetric": False, "sections": [
            _s((xt, -ell * math.cos(g), ell * math.sin(g)), 0.5), _s((0, 0, 0), 1.0),
            _s((xt, ell * math.cos(g), ell * math.sin(g)), 0.5)]}})
    if f == "VA":  # unequal halves 3° / 7°, tip to tip
        ell = c["ar"] * 0.75 / 2
        a, b = 3.0 * DEG, 7.0 * DEG
        xt = 0.125
        return _ac({"s": {"role": "other", "symmetric": False, "sections": [
            _s((xt, -ell * math.cos(a), ell * math.sin(a)), 0.5), _s((0, 0, 0), 1.0),
            _s((xt, ell * math.cos(b), ell * math.sin(b)), 0.5)]}})
    if f == "VG":  # gull: inner 30 % of ℓ at 8°, outer at 2°, λ 0.5
        ell = c["ar"] * 0.75 / 2
        a, b = 8.0 * DEG, 2.0 * DEG
        p1 = (0.0375, 0.3 * ell * math.cos(a), 0.3 * ell * math.sin(a))
        p2 = (0.125, p1[1] + 0.7 * ell * math.cos(b), p1[2] + 0.7 * ell * math.sin(b))
        return _ac({"s": {"role": "other", "symmetric": True, "sections": [
            _s((0, 0, 0), 1.0), _s(p1, 0.85), _s(p2, 0.5)]}})
    if f == "NPV":  # the finding's V (near-plane study, V d = 15)
        import aero_r5_near_plane_study as nps

        return nps.model("V", 15.0)
    if f == "DW":  # mildly dihedral main wing alone, rectangular AR 10
        return _ac({"wing": _vsurf(10.0, c["gam"], 1.0, role="main_wing")})
    if f == "IMPL":  # an implementer study row (E4, E6)
        import aero_r5_low_ar_study as st

        return st.model(c["row"])
    raise KeyError(f)


def cases() -> list[dict]:
    out: list[dict] = []
    # E1 free surfaces
    for lam in (0.3, 0.7):
        out += [{"fam": "F", "ar": a, "lam": lam}
                for a in (0.3, 0.4, 0.6, 0.9, 1.25, 1.75, 2.2, 2.6, 2.9, 3.3, 5.0, 10.0, 20.0)]
    for sw in (20.0, 40.0):
        out += [{"fam": "F", "ar": a, "lam": 0.5, "sw": sw} for a in (0.6, 1.25, 2.2, 2.9, 5.0)]
    out += [{"fam": "W", "ar": a, "lam": 0.3}
            for a in (0.3, 0.6, 1.25, 2.2, 2.6, 2.9, 3.3, 5.0, 10.0, 20.0)]
    out += [{"fam": "D", "ar": a} for a in (1.0, 2.0, 3.0)]
    out += [{"fam": "FUS", "ar": a} for a in (0.9, 1.75, 2.6)]
    out += [{"fam": "CAN", "ar": a} for a in (1.5, 2.5, 4.0)]
    out += [{"fam": f, "ar": a} for f in ("TB", "TBN") for a in (1.2, 2.2)]
    # E3 junctions
    for f in ("JR", "JT"):
        out += [{"fam": f, "ar": a, "q": q} for a in (0.8, 1.2, 1.7, 2.5) for q in (0.4, 1.0, 2.5)]
    out += [{"fam": "JR", "ar": 1.2, "q": 1.0, "cp": cp} for cp in (0.6, 1.5)]
    out += [{"fam": "JR", "ar": a, "q": 1.0, "lam": 0.5, "sw": 20.0} for a in (1.2, 1.7)]
    out += [{"fam": "JX", "ar": a, "q": 1.0} for a in (1.2, 2.5)]
    out += [{"fam": f, "ar": a} for f in ("JH", "JTW") for a in (1.2, 2.5)]
    out += [{"fam": "WL", "h": h, "cant": cant} for h in (0.5, 1.0) for cant in (90.0, 60.0)]
    out += [{"fam": "CONV", "gam": g} for g in (0.0, 3.0, 6.0)]
    out += [{"fam": "CFT"}, {"fam": "CFO"}]
    # E2 V-surfaces
    out += [{"fam": "V", "ar": a, "gam": g, "lam": 0.5} for a in (3.0, 5.7, 11.0, 23.0, 45.0)
            for g in (0.5, 1.5, 2.5, 4.5, 6.5, 9.0, 11.0, 13.0, 17.0, 25.0, 35.0)]
    for a in (5.7, 23.0):
        for g in (2.5, 6.5, 11.0):
            out.append({"fam": "V", "ar": a, "gam": g, "lam": 0.5, "sw": 25.0})
            out += [{"fam": "V", "ar": a, "gam": g, "lam": lam} for lam in (0.25, 1.0)]
    out += [{"fam": "VU", "ar": a, "gam": g} for a in (5.7, 23.0) for g in (4.5, 6.5)]
    out += [{"fam": "VA", "ar": a} for a in (11.0, 23.0)]
    out += [{"fam": "VG", "ar": a} for a in (11.0, 23.0)]
    out += [{"fam": "NPV"}]
    out += [{"fam": "DW", "gam": g} for g in (1.0, 3.0, 5.0)]
    return out


# E4: reference convergence cases (spanwise 160, 320 × 20 and 80 × 40 on top of 40/80 × 20)
REF_CASES = [
    {"fam": "IMPL", "row": {"fam": "F", "ar": 0.5, "gam": 90.0, "lam": 1.0}},
    {"fam": "F", "ar": 0.3, "lam": 0.3}, {"fam": "F", "ar": 1.25, "lam": 0.7},
    {"fam": "F", "ar": 2.9, "lam": 0.3},
    {"fam": "W", "ar": 1.25, "lam": 0.3}, {"fam": "V", "ar": 5.7, "gam": 4.5, "lam": 0.5},
    {"fam": "JR", "ar": 1.2, "q": 1.0}, {"fam": "JT", "ar": 1.2, "q": 1.0},
    {"fam": "CONV", "gam": 3.0}]
REF_OPTS = [{"spanwise_resolution": 160, "chordwise_resolution": 20},
            {"spanwise_resolution": 320, "chordwise_resolution": 20},
            {"spanwise_resolution": 80, "chordwise_resolution": 40},
            {"spanwise_resolution": 40, "chordwise_resolution": 20},
            {"spanwise_resolution": 80, "chordwise_resolution": 20}]

# E6: implementer rows rerun (all solver runs of the row)
RERUN_ROWS = [
    {"fam": "F", "ar": 0.5, "gam": 90.0, "lam": 1.0}, {"fam": "F", "ar": 2.5, "gam": 90.0, "lam": 0.5},
    {"fam": "W", "ar": 1.5, "gam": 0.0, "lam": 1.0}, {"fam": "F45", "ar": 2.0, "gam": 45.0, "lam": 1.0},
    {"fam": "T", "ar": 2.0, "gam": 90.0, "lam": 1.0}, {"fam": "V", "ar": 8.0, "gam": 4.0, "lam": 1.0},
    {"fam": "V", "ar": 32.0, "gam": 6.0, "lam": 0.5}, {"fam": "V", "ar": 64.0, "gam": 1.0, "lam": 0.5},
    {"fam": "C", "ar": None, "gam": 3.0, "lam": None}, {"fam": "JL", "ar": 1.5, "gam": 90.0, "lam": 1.0},
    {"fam": "JTS", "ar": 2.0, "gam": 90.0, "lam": 1.0, "ts": 3.0},
    {"fam": "JLS", "ar": 1.0, "gam": 90.0, "lam": 1.0, "ts": 0.75}]


def jobs(which: str) -> list[tuple]:
    if which == "main":
        return [(c, s, o) for c in cases()
                for s, o in (("asb.vlm", REF80), ("asb.vlm", REF40), *((x, None) for x in SOLVERS))]
    if which == "ref":
        out = []
        for c in REF_CASES:
            for o in REF_OPTS:
                if c["fam"] == "CONV" and o["spanwise_resolution"] > 160:
                    continue  # 3 surfaces × 2 halves × 320 × 20: beyond the memory budget
                out.append((c, "asb.vlm", o))
        return out
    if which == "rerun":
        return [({"fam": "IMPL", "row": r}, s, o) for r in RERUN_ROWS
                for s, o in (("asb.vlm", REF80), ("asb.vlm", REF40), *((x, None) for x in SOLVERS))]
    if which == "q6":
        return [("q6", sp, n) for sp in ("cos", "uni")
                for n in (32, 64, 128, 160, 200, 256, 320)] + \
               [("q6rect", "cos", n) for n in (32, 64, 128, 160, 200, 256)]
    raise KeyError(which)


# ------------------------------------------------------------------------------ evaluation
def evaluate(job) -> dict:
    from _verify_aero_common import fc, run, scalar

    c, solver, opts = job
    from aeroforge.solvers.base import SolverError

    t0 = time.perf_counter()
    try:
        o = run(solver, model(c), [fc(alpha_deg=4.0, beta_deg=4.0)],
                **({"options": opts} if opts else {}))
    except SolverError as e:  # recorded, not fatal (e.g. the non-physical-result guard)
        return {"case": c, "solver": solver, "opts": opts, **dict.fromkeys(KEYS, math.nan),
                "flags": [], "error": str(e), "seconds": time.perf_counter() - t0}
    return {"case": c, "solver": solver, "opts": opts,
            **{k: scalar(o.values, k) for k in KEYS},
            "flags": [{"code": f.code, "status": f.status, "quantities": list(f.quantities),
                       "message": f.message} for f in o.flags],
            "seconds": time.perf_counter() - t0}


def _winglet():
    import verify_aero_r3_orientation as r3

    return r3._winglet()


def _twisted_rect():
    """Unmirrored cambered rectangle, no kink and no root: chord 1, span 5, twist −2°."""
    w = {"role": "main_wing", "symmetric": False,
         "sections": [_s((0, 0, 0), 1.0, -2 * DEG, "n2412"), _s((0, 5, 0), 1.0, -2 * DEG, "n2412")]}
    return _ac({"w": w}, ref={"area": 5.0, "span": 5.0, "chord": 1.0,
                              "moment_reference": [0.25, 0.0, 0.0]})


def evaluate_q6(job) -> dict:
    """Q6: CL at α 4° (default chordwise 10) by spanwise strips; 'uni' replaces the cosine
    spacing of the adapter's spanwise subdivision (``asb3d._panel_fractions``) by uniform."""
    import aerosandbox.numpy as anp
    from _verify_aero_common import fc, run, scalar

    from aeroforge.solvers.aero import asb3d

    geom, spacing, n = job
    orig_pf, orig_cos = asb3d._panel_fractions, anp.cosspace

    def uniform_pf(*a, **k):
        anp.cosspace = lambda lo, hi, m: anp.linspace(lo, hi, m)
        try:
            return orig_pf(*a, **k)
        finally:
            anp.cosspace = orig_cos

    if spacing == "uni":
        asb3d._panel_fractions = uniform_pf
    try:
        mdl = _winglet() if geom == "q6" else _twisted_rect()
        o = run("asb.vlm", mdl, [fc(alpha_deg=4.0)], options={"spanwise_resolution": n})
    finally:
        asb3d._panel_fractions = orig_pf
    return {"case": geom, "spacing": spacing, "n": n, "CL": scalar(o.values, "CL"),
            "flags": [f.code for f in o.flags]}


def main() -> None:
    if sys.argv[1] == "run":
        which, k, n, d = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), pathlib.Path(sys.argv[5])
        d.mkdir(parents=True, exist_ok=True)
        out = d / f"{which}-{k}.jsonl"
        have = set()
        if out.exists():
            for line in out.read_text().splitlines():
                r = json.loads(line)
                have.add(json.dumps([r["case"], r.get("solver", r.get("spacing")),
                                     r.get("opts", r.get("n"))], sort_keys=True))
        mine = [j for t, j in enumerate(jobs(which)) if t % n == k]
        for t, j in enumerate(mine):
            if json.dumps([j[0], j[1], j[2]], sort_keys=True) in have:
                continue
            r = evaluate_q6(j) if which == "q6" else evaluate(j)
            with out.open("a") as fh:
                fh.write(json.dumps(r) + "\n")
            print(f"{which} {k}: {t + 1}/{len(mine)}", flush=True)
    elif sys.argv[1] == "merge":
        d = pathlib.Path(sys.argv[2])
        res: dict[str, list] = {}
        for f in sorted(d.glob("*.jsonl")):
            res.setdefault(f.stem.split("-")[0], []).extend(
                json.loads(x) for x in f.read_text().splitlines())
        (ROOT / "validation/reports/aero-r5-recheck.json").write_text(json.dumps(res, indent=0))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
