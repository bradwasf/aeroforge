"""Round-6 re-check (verifier): fresh realistic geometries for R5-6 (junction stations), R5-1 (VLM
core radius), R5-2 / R5-3 / R5-7 (V-surface Cl / Cn, tip-to-tip and two-half V-tails, H / U
tails) and R5-4 (domain edges). Expectations: validation/reports/aero-adapters-verification.md,
"Round-6 re-check", committed before this script was run.

Every geometry here is the verifier's own (not the implementer's study rows). Every run is α 4°,
β 4°. Each run records CL, CD, CY, Cl, Cm, Cn and its flags (code, status, quantities, message).

Usage (each shard is one CPU-heavy job; run each through the machine's cpu-slot wrapper):
  uv run python validation/scripts/verify_aero_r6_recheck_study.py run SET K N DIR
      SET = conv | core | main; results appended to DIR/SET-K.jsonl (restartable)
  uv run python validation/scripts/verify_aero_r6_recheck_study.py merge DIR
      → validation/reports/aero-r6-recheck.json
"""

from __future__ import annotations

import json
import math
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

DEG = math.pi / 180.0
REF80 = {"spanwise_resolution": 80, "chordwise_resolution": 20}
REF40 = {"spanwise_resolution": 40, "chordwise_resolution": 20}
SOLVERS = ("asb.aerobuildup", "asb.liftingline", "asb.vlm")
KEYS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


# ------------------------------------------------------------------------------ geometry
def _s(le, c, af="n0012"):
    return {"leading_edge": [float(v) for v in le], "chord": float(c), "twist": 0.0,
            "airfoil": af}


def _ac(wings, ref=None, name="r6 recheck"):
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": name, "vehicle_class": "other", "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref or {
            "area": 1.0, "span": 1.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}})


def _mfin(y, h, cr=1.0, lam=1.0, sw=0.0, x0=0.0, z0=0.0, down=False, sym=True,
          role="vertical_tail"):
    """Vertical fin of height h from (x0, y, z0) up (or down), root chord cr, taper lam,
    quarter-chord sweep sw [deg]; mirrored about y = 0 when sym."""
    ct = lam * cr
    xt = x0 + 0.25 * cr - 0.25 * ct + h * math.tan(sw * DEG)
    zt = z0 - h if down else z0 + h
    return {"role": role, "symmetric": sym,
            "sections": [_s((x0, y, z0), cr), _s((xt, y, zt), ct)]}


def _wing(semispan, cr, lam=1.0, sw=0.0, gam=0.0, x0=0.0, z0=0.0, role="main_wing", af="n0012"):
    """Mirrored straight-tapered surface from y = 0: quarter-chord sweep sw, dihedral gam."""
    ct = lam * cr
    xt = x0 + 0.25 * cr - 0.25 * ct + semispan * math.tan(sw * DEG)
    return {"role": role, "symmetric": True,
            "sections": [_s((x0, 0, z0), cr, af),
                         _s((xt, semispan, z0 + semispan * math.tan(gam * DEG)), ct, af)]}


def _ref(area, span, chord, x):
    return {"area": area, "span": span, "chord": chord, "moment_reference": [x, 0.0, 0.0]}


def _transport_wing(gam=5.0):
    """AR 9 tapered wing: semispan 6, cr 1.8, ct 0.867 (λ 0.48), Λ¼ 10°, NACA 2412."""
    return _wing(6.0, 1.8, 0.48, 10.0, gam, af="n2412")


def model(c: dict):
    f = c["fam"]
    # --- R5-6 layouts (also judged in "main")
    if f == "TWI":  # twin fins rooted inboard on a semispan-2 tailplane
        return _ac({"tail": _wing(2.0, 1.0, role="horizontal_tail"),
                    "fin": _mfin(c["y"], c["ar"])})
    if f == "TWS":  # tapered swept twin fins, root chord 0.8 at x 0.1, on the tailplane
        return _ac({"tail": _wing(2.0, 1.0, role="horizontal_tail"),
                    "fin": _mfin(0.9, 1.6 * 0.8 * 0.8, cr=0.8, lam=0.6, sw=30.0, x0=0.1)})
    if f == "TWC":  # close twin fins: y ±0.3, h 1.5 (gap / height 0.4)
        return _ac({"tail": _wing(2.0, 1.0, role="horizontal_tail"), "fin": _mfin(0.3, 1.5)})
    if f in ("HT", "UT"):  # H / U tail: tailplane AR ar, plate height / semispan q
        ar, q, lam = c["ar"], c["q"], c.get("lam", 1.0)
        cr = 1.0
        semi = ar * cr * (1 + lam) / 4
        h = q * semi
        ct = lam * cr
        xt = 0.25 * cr - 0.25 * ct
        z0 = -h / 2 if f == "HT" else 0.0
        return _ac({"tail": _wing(semi, cr, lam, role="horizontal_tail"),
                    "fin": {"role": "vertical_tail", "symmetric": True, "sections": [
                        _s((xt, semi, z0), ct), _s((xt, semi, z0 + h), ct)]}},
                   ref=_ref(semi * cr * (1 + lam), 2 * semi, cr, 0.25))
    if f in ("PYR", "PYT"):  # pylon under an AR-8 wing at y ±2 (root / tip on the wing)
        wing = _wing(4.0, 1.0)
        py = _mfin(2.0, 0.4, cr=0.6, x0=0.2, z0=0.0 if f == "PYR" else -0.4,
                   down=(f == "PYR"), role="other")
        return _ac({"wing": wing, "pylon": py}, ref=_ref(8.0, 8.0, 1.0, 0.25))
    if f == "IW":  # inboard fence / winglet at y ±3 on an AR-8 wing
        return _ac({"wing": _wing(4.0, 1.0), "fence": _mfin(3.0, 0.6, cr=0.8, x0=0.1,
                                                             role="other")},
                   ref=_ref(8.0, 8.0, 1.0, 0.25))
    if f == "WLT":  # tip winglets, height h, cant from horizontal
        g, h = c["cant"] * DEG, c["h"]
        wl = {"role": "other", "symmetric": True, "sections": [
            _s((0.0, 4.0, 0.0), 1.0), _s((0.35, 4.0 + h * math.cos(g), h * math.sin(g)), 0.5)]}
        return _ac({"wing": _wing(4.0, 1.0), "wl": wl}, ref=_ref(8.0, 8.0, 1.0, 0.25))
    if f == "TFA":  # twin-fin aircraft: AR-9 wing, tailplane x 6, fins at y ±1 on it
        return _ac({"wing": _transport_wing(), "tail": _wing(2.2, 1.0, 0.6, 15.0, x0=6.0,
                                                            role="horizontal_tail"),
                    "fin": _mfin(1.0, 1.3, cr=0.75, lam=0.6, sw=30.0, x0=6.32)},
                   ref=_ref(16.0, 12.0, 1.4, 0.6))
    # --- R5-2 / R5-3 / R5-7 realistic cases
    if f == "DW":  # dihedral main wing alone
        ar, lam, g = c["ar"], c["lam"], c["gam"]
        semi = ar * (1 + lam) / 4
        return _ac({"wing": _wing(semi, 1.0, lam, 0.0, g)},
                   ref=_ref(semi * (1 + lam), 2 * semi, (1 + lam) / 2, 0.25))
    if f == "PH":  # polyhedral: inner 60 % flat, outer 40 % at 6°, λ 0.5, AR 10
        semi, cr, ct = 3.75, 1.0, 0.5
        y1, c1 = 0.6 * semi, 1.0 - 0.6 * 0.5
        s = [_s((0, 0, 0), cr), _s((0.25 - 0.25 * c1, y1, 0), c1),
             _s((0.25 - 0.25 * ct, semi, 0.4 * semi * math.tan(6 * DEG)), ct)]
        return _ac({"wing": {"role": "main_wing", "symmetric": True, "sections": s}},
                   ref=_ref(5.625, 7.5, 0.75, 0.25))
    if f in ("VT", "VTT", "VTH"):  # V-tail, mirrored / tip to tip / two halves
        ar, g, sw, lam = c["ar"], c["gam"], c.get("sw", 0.0), 0.6
        ell = ar * (1 + lam) / 4
        ct = lam
        xt = 0.25 - 0.25 * ct + ell * math.tan(sw * DEG)
        tip = (xt, ell * math.cos(g * DEG), ell * math.sin(g * DEG))
        ref = _ref(ell * (1 + lam), 2 * ell, 0.8, 0.25)
        if f == "VT":
            return _ac({"v": {"role": "other", "symmetric": True,
                              "sections": [_s((0, 0, 0), 1.0), _s(tip, ct)]}}, ref=ref)
        port = (tip[0], -tip[1], tip[2])
        if f == "VTT":
            return _ac({"v": {"role": "other", "symmetric": False, "sections": [
                _s(port, ct), _s((0, 0, 0), 1.0), _s(tip, ct)]}}, ref=ref)
        return _ac({"vs": {"role": "other", "symmetric": False,
                           "sections": [_s((0, 0, 0), 1.0), _s(tip, ct)]},
                    "vp": {"role": "other", "symmetric": False,
                           "sections": [_s((0, 0, 0), 1.0), _s(port, ct)]}}, ref=ref)
    if f == "ACVT":  # aircraft: AR-9 wing + V-tail (Γ 35°, AR 4) at x 6
        ell = 4 * 1.6 / 4 * 1.0
        g = 35 * DEG
        tip = (6.0 + 0.1 + ell * math.tan(25 * DEG), ell * math.cos(g), ell * math.sin(g))
        return _ac({"wing": _transport_wing(), "v": {"role": "other", "symmetric": True,
                    "sections": [_s((6.0, 0, 0), 1.0), _s(tip, 0.6)]}},
                   ref=_ref(16.0, 12.0, 1.4, 0.6))
    if f in ("ACV", "ACT"):  # conventional / T-tail aircraft of mine
        fin_h, sw = 1.6, 35.0
        fin = _mfin(0.0, fin_h, cr=1.2, lam=0.6, sw=sw, x0=5.8, sym=False)
        if f == "ACV":
            tail = _wing(2.2, 1.0, 0.6, 15.0, x0=6.0, role="horizontal_tail")
        else:
            xt = fin["sections"][1]["leading_edge"][0]
            tail = _wing(2.2, 0.72, 0.6, 15.0, x0=xt, z0=fin_h, role="horizontal_tail")
        return _ac({"wing": _transport_wing(), "tail": tail, "fin": fin},
                   ref=_ref(16.0, 12.0, 1.4, 0.6))
    if f in ("TT", "CF"):  # T-tail / conventional tail alone: swept tapered fin + tailplane
        ar, sw, q = c["ar"], c["sw"], c["q"]
        lam, cr = 0.6, 1.0
        h = ar * cr * (1 + lam) / 2
        fin = _mfin(0.0, h, cr=cr, lam=lam, sw=sw, sym=False)
        if f == "CF":
            tail = _wing(q * h, 1.0, 0.6, 10.0, x0=0.1, role="horizontal_tail")
        else:
            le = fin["sections"][1]["leading_edge"]
            tail = _wing(q * h, 0.7, 0.6, 10.0, x0=le[0] - 0.05, z0=le[2],
                         role="horizontal_tail")
        return _ac({"fin": fin, "tail": tail}, ref=_ref(h * cr * (1 + lam) / 2, h, 0.8, 0.25))
    if f == "TBA":  # twin-boom aircraft: AR-8 wing + H-tail at x 4 (booms not modelled)
        semi, h = 1.5, 1.2
        return _ac({"wing": _wing(4.0, 1.0, role="main_wing", af="n2412"),
                    "tail": _wing(semi, 0.8, x0=4.0, role="horizontal_tail"),
                    "fin": {"role": "vertical_tail", "symmetric": True, "sections": [
                        _s((4.0, semi, -0.4), 0.8), _s((4.0, semi, h - 0.4), 0.8)]}},
                   ref=_ref(8.0, 8.0, 1.0, 0.25))
    if f == "CAN":  # canard aircraft: canard AR c["ar"] chord 0.6 at x −3, z 0.2; AR-8 wing
        semi = c["ar"] * 0.6 / 2
        return _ac({"wing": _wing(4.0, 1.0, 0.6, 15.0, af="n2412"),
                    "canard": _wing(semi, 0.6, x0=-3.0, z0=0.2, role="canard")},
                   ref=_ref(6.4, 8.0, 0.8, 0.0))
    if f == "CONV":
        from _verify_aero_common import conventional

        return conventional(dihedral_deg=c["gam"])
    raise KeyError(f)


AIRCRAFT = {"TFA", "ACVT", "ACV", "ACT", "TBA", "CAN", "CONV", "PYR", "PYT", "IW", "WLT"}


def judged(c: dict) -> tuple[str, ...]:
    """Quantities judged for the case (fixed with the expectations)."""
    f = c["fam"]
    if f == "CAN":
        return ("CL", "CY", "Cl", "Cn", "Cm")
    if f in AIRCRAFT:
        return ("CL", "CY", "Cl", "Cn")
    if f in ("DW", "PH"):
        return ("CL", "CY", "Cl", "Cn")
    if f in ("VT", "VTT", "VTH"):
        return ("CY", "Cl", "Cn")
    if f in ("HT", "UT"):
        return ("CL",)
    if f in ("TT", "CF", "TWI", "TWS", "TWC"):
        return ("CY",)
    raise KeyError(f)


R56 = ([{"fam": "TWI", "y": y, "ar": a} for y in (0.5, 0.9, 1.3) for a in (1.5, 2.5)]
       + [{"fam": "TWS"}, {"fam": "TWC"}, {"fam": "HT", "ar": 4.0, "q": 1.0},
          {"fam": "UT", "ar": 4.0, "q": 1.0}, {"fam": "PYR"}, {"fam": "PYT"}, {"fam": "IW"},
          {"fam": "WLT", "h": 0.6, "cant": 90.0}, {"fam": "TFA"}])


def cases() -> list[dict]:
    out: list[dict] = list(R56)
    out += [{"fam": "DW", "ar": a, "lam": lam, "gam": g} for lam in (1.0, 0.5)
            for a in (6.0, 8.0, 12.0, 16.0) for g in (2.0, 4.0, 6.0, 8.0)]
    out += [{"fam": "PH"}]
    out += [{"fam": "VT", "ar": a, "gam": g} for a in (3.0, 5.0) for g in (30.0, 35.0, 40.0, 45.0)]
    out += [{"fam": "VT", "ar": 3.0, "gam": g, "sw": 25.0} for g in (30.0, 35.0, 40.0, 45.0)]
    out += [{"fam": f, "ar": 4.0, "gam": g} for f in ("VTT", "VTH") for g in (35.0, 40.0)]
    out += [{"fam": "VT", "ar": 4.0, "gam": g} for g in (35.0, 40.0)]  # VTT / VTH twins
    out += [{"fam": "ACVT"}, {"fam": "ACV"}, {"fam": "ACT"}, {"fam": "TBA"}]
    out += [{"fam": f, "ar": a, "q": q} for f in ("HT", "UT") for a in (3.0, 4.0, 5.0)
            for q in (0.5, 1.0, 1.5) if not (a == 4.0 and q == 1.0)]
    out += [{"fam": "HT", "ar": 4.0, "q": 1.0, "lam": 0.6}]
    out += [{"fam": "WLT", "h": h, "cant": cant} for h in (0.4, 0.8) for cant in (90.0, 70.0)]
    out += [{"fam": "CAN", "ar": a} for a in (5.0, 7.0)]
    out += [{"fam": f, "ar": a, "sw": sw, "q": 1.0} for f in ("TT", "CF") for a in (1.2, 1.6)
            for sw in (30.0, 40.0)]
    return out


CORE_MODELS = [{"fam": "CONV", "gam": 0.0}, {"fam": "CONV", "gam": 3.0}, {"fam": "ACV"},
               {"fam": "CAN", "ar": 5.0}]
CORE_OPTS = [{"spanwise_resolution": 10, "chordwise_resolution": 10},
             {"spanwise_resolution": 20, "chordwise_resolution": 10},
             {"spanwise_resolution": 40, "chordwise_resolution": 20},
             {"spanwise_resolution": 80, "chordwise_resolution": 20}]


# Added after the first look at the flag decisions (before any solver result was read): T-tail
# and conventional fins at aspect ratio 2 … 2.5, where the junction flag is silent.
EXTRA = [{"fam": f, "ar": a, "sw": sw, "q": q} for f in ("TT", "CF") for a in (2.0, 2.5)
         for sw in (0.0, 30.0, 40.0) for q in (1.0, 1.5)]


def jobs(which: str) -> list[tuple]:
    if which == "extra":
        return [(c, s, o, "ship") for c in EXTRA
                for s, o in (("asb.vlm", REF80), ("asb.vlm", REF40), *((x, None) for x in SOLVERS))]
    if which == "conv":
        return [(c, s, {"spanwise_resolution": n, "chordwise_resolution": 10}, "ship")
                for c in R56 for s in ("asb.vlm", "asb.liftingline") for n in (10, 20, 40, 80)]
    if which == "core":
        return [(c, "asb.vlm", o, rc) for c in CORE_MODELS for o in CORE_OPTS
                for rc in ("ship", "1e-8")]
    if which == "main":
        return [(c, s, o, "ship") for c in cases()
                for s, o in (("asb.vlm", REF80), ("asb.vlm", REF40), *((x, None) for x in SOLVERS))]
    raise KeyError(which)


# ------------------------------------------------------------------------------ evaluation
def evaluate(job) -> dict:
    from _verify_aero_common import fc, run, scalar

    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.base import SolverError

    c, solver, opts, rc = job
    orig = asb3d.core_radius_for
    if rc == "1e-8":
        asb3d.core_radius_for = lambda w_min, extent, default=1e-8: default
    t0 = time.perf_counter()
    try:
        o = run(solver, model(c), [fc(alpha_deg=4.0, beta_deg=4.0)],
                **({"options": opts} if opts else {}))
    except SolverError as e:
        return {"case": c, "solver": solver, "opts": opts, "rc": rc,
                **dict.fromkeys(KEYS, math.nan), "flags": [], "error": str(e),
                "seconds": time.perf_counter() - t0}
    finally:
        asb3d.core_radius_for = orig
    return {"case": c, "solver": solver, "opts": opts, "rc": rc,
            **{k: scalar(o.values, k) for k in KEYS},
            "flags": [{"code": f.code, "status": f.status, "quantities": list(f.quantities),
                       "message": f.message} for f in o.flags],
            "seconds": time.perf_counter() - t0}


def _key(r) -> str:
    return json.dumps([r["case"], r["solver"], r["opts"], r["rc"]], sort_keys=True)


def main(argv: list[str]) -> None:
    if argv[0] == "run":
        which, k, n, d = argv[1], int(argv[2]), int(argv[3]), pathlib.Path(argv[4])
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{which}-{k}.jsonl"
        done = set()
        if path.exists():
            done = {_key(json.loads(x)) for x in path.read_text().splitlines() if x.strip()}
        todo = [j for i, j in enumerate(jobs(which)) if i % n == k]
        with path.open("a") as fh:
            for j in todo:
                if json.dumps([j[0], j[1], j[2], j[3]], sort_keys=True) in done:
                    continue
                r = evaluate(j)
                fh.write(json.dumps(r) + "\n")
                fh.flush()
        return
    if argv[0] == "merge":
        d = pathlib.Path(argv[1])
        out: dict[str, list] = {}
        for which in ("conv", "core", "main", "extra"):
            rows = []
            for p in sorted(d.glob(f"{which}-*.jsonl")):
                rows += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
            out[which] = rows
        dest = ROOT / "validation" / "reports" / "aero-r6-recheck.json"
        dest.write_text(json.dumps(out, indent=1) + "\n")
        print(dest, {k: len(v) for k, v in out.items()})
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
