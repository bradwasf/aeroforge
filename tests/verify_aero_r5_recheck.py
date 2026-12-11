"""Round-5 re-check (verifier) of F-R5-1 … F-R5-3: independent checks and strict xfails.

Expectations: validation/reports/aero-adapters-verification.md, "Round-5 re-check" (committed
before any run). Data: validation/reports/aero-r5-recheck.json, produced by
validation/scripts/verify_aero_r5_recheck_study.py (the verifier's own geometries). Each defect is a
strict xfail with a minimal reproducer that runs at default settings plus one VLM 80 × 20
reference.
"""

from __future__ import annotations

import itertools
import json
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "scripts"))

pytest.importorskip("aerosandbox")

from _verify_aero_common import fc, run, scalar  # noqa: E402

STUDY = ROOT / "validation" / "reports" / "aero-r5-low-ar-study.json"
RECHECK = ROOT / "validation" / "reports" / "aero-r5-recheck.json"
REF80 = {"spanwise_resolution": 80, "chordwise_resolution": 20}


def _study():
    return json.loads(STUDY.read_text())


# ------------------------------------------------------------------ E6: tables vs JSON
def test_e6_ll_low_ar_table_is_the_largest_free_surface_error_per_ar():
    """Independent derivation: per aspect ratio, the largest LiftingLine error over the free-
    surface families F, W, T, F45 (every key), rounded to 3 decimals."""
    from aeroforge.solvers.aero import asb3d

    best: dict[float, float] = {}
    for r in _study():
        if r["fam"] in ("F", "W", "T", "F45"):
            for e in r["solvers"]["asb.liftingline"]["err_rel"].values():
                best[r["ar"]] = max(best.get(r["ar"], -math.inf), e)
    assert {a: round(v, 3) for a, v in best.items()} == dict(asb3d.LL_LOW_AR_ERRORS)
    xs = sorted(best)
    a, b = next((a, b) for a, b in itertools.pairwise(xs) if best[a] > 0.25 >= best[b])
    assert a + (b - a) * (best[a] - 0.25) / (best[a] - best[b]) == pytest.approx(
        asb3d.LL_LOW_AR_MAX, abs=0.005)


def test_e6_vtail_and_junction_tables_are_the_json_values():
    from aeroforge.solvers.aero import asb3d

    rows = _study()
    for s, tab in asb3d.VTAIL_CY_ERRORS.items():
        for i, ar in enumerate(asb3d.VTAIL_AR):
            for j, g in enumerate(asb3d.VTAIL_GAMMA):
                vs = [r["solvers"][s]["err_rel"]["CY"] for r in rows
                      if r["fam"] == "V" and r["ar"] == ar and r["gam"] == g]
                assert vs and tab[i][j] == round(max(vs, key=abs), 3), (s, ar, g)
    for s, ends in asb3d.JUNCTION_ERRORS.items():
        for end, tab in ends.items():
            fams = ("JL", "JLS") if end == "root" else ("JT", "JTS")
            for ar, pts in tab:
                got = sorted((round(r.get("ts", 1.5) / ar, 4),
                              round(r["solvers"][s]["err_rel"]["CY"], 3))
                             for r in rows if r["fam"] in fams and r["ar"] == ar)
                assert [tuple(p) for p in pts] == got, (s, end, ar)


def test_e6_reruns_reproduce_the_json():
    """12 implementer rows rerun by the verifier (all solvers, both references): the JSON
    values reproduce to 1e-6 relative."""
    if not RECHECK.exists():
        pytest.skip("verifier data not generated")
    reruns = json.loads(RECHECK.read_text())["rerun"]
    rows = _study()
    n = 0
    for rr in reruns:
        c = rr["case"]["row"]
        row = next(r for r in rows if {k: r[k] for k in ("fam", "ar", "gam", "lam", "ts")
                                       if k in r} == c)
        for k, ref in row["ref"].items():
            if rr["solver"] == "asb.vlm" and rr["opts"] == REF80:
                assert rr[k] == pytest.approx(ref, rel=1e-6, abs=1e-12)
                n += 1
            elif rr["opts"] is None:
                v = row["solvers"][rr["solver"]]["value"][k]
                assert rr[k] == pytest.approx(v, rel=1e-6, abs=1e-12)
                n += 1
    assert n >= 12 * 4


# ------------------------------------------------------------------ verifier data checks
def _recheck():
    if not RECHECK.exists():
        pytest.skip("verifier data not generated")
    by: dict[str, dict] = {}
    for r in json.loads(RECHECK.read_text())["main"]:
        d = by.setdefault(json.dumps(r["case"], sort_keys=True), {"case": r["case"]})
        d[r["solver"] if r["opts"] is None else f"ref{r['opts']['spanwise_resolution']}"] = r
    return list(by.values())


def _unval(r, k):
    return [f["code"] for f in r["flags"] if f["status"] == "unvalidated" and k in f["quantities"]]


def test_e1_free_unswept_surfaces_beyond_27_percent_carry_the_low_ar_flag():
    """E1(a) on the verifier's geometries: isolated ¼-chord-unswept fins and flat wings, AR
    0.3 … 20, λ 0.3 / 0.7, plus twin fins on booms: every LiftingLine error > 27 % carries
    asb.liftingline_low_aspect_ratio; none above AR 3.3 does."""
    n = 0
    for d in _recheck():
        c = d["case"]
        if c["fam"] not in ("F", "W", "TBN") or c.get("sw"):
            continue
        k = "CL" if c["fam"] == "W" else "CY"
        e = d["asb.liftingline"][k] / d["ref80"][k] - 1
        codes = {f["code"] for f in d["asb.liftingline"]["flags"]}
        if e > 0.27:
            n += 1
            assert "asb.liftingline_low_aspect_ratio" in codes, (c, e)
        if c["ar"] >= 3.3:
            assert "asb.liftingline_low_aspect_ratio" not in codes, c
    assert n == 19  # 13 fins, 4 wings, 2 twin-fin pairs (AR ≤ 2.6, λ 0.3 and 0.7)


def test_e3_aerobuildup_end_plate_error_grows_with_plate_size_and_is_estimated():
    """E3(b): AeroBuildup fin CY error is negative and grows in magnitude with q at fixed AR
    (root and T-tail); where flagged above AR 1, the estimate is within 5 pp."""
    import re

    rows = [d for d in _recheck() if d["case"]["fam"] in ("JR", "JT") and "cp" not in d["case"]
            and "sw" not in d["case"]]
    for fam in ("JR", "JT"):
        for ar in (0.8, 1.2, 1.7, 2.5):
            es = [d["asb.aerobuildup"]["CY"] / d["ref80"]["CY"] - 1
                  for d in sorted((d for d in rows if d["case"]["fam"] == fam
                                   and d["case"]["ar"] == ar), key=lambda d: d["case"]["q"])]
            assert all(e < 0 for e in es) and es[0] > es[1] > es[2], (fam, ar, es)
    for d in rows:
        f = [f for f in d["asb.aerobuildup"]["flags"]
             if f["code"] == "asb.aerobuildup_surface_junction"]
        if f and d["case"]["ar"] >= 1.0:
            est = float(re.search(r"estimated error ([+\-]\d+) %", f[0]["message"]).group(1))
            e = d["asb.aerobuildup"]["CY"] / d["ref80"]["CY"] - 1
            assert abs(est - 100 * e) <= 5.0, (d["case"], est, e)


def test_e3_conventional_fin_estimate_matches_the_fins_own_error():
    """E3(c): conventional()'s fin + tailplane without the wing: AeroBuildup CY −31.1 %
    against VLM 80 × 20; the junction flag's estimate is −31 %."""
    d = next(d for d in _recheck() if d["case"] == {"fam": "CFT"})
    e = d["asb.aerobuildup"]["CY"] / d["ref80"]["CY"] - 1
    assert e == pytest.approx(-0.311, abs=0.005)
    assert "estimated error -31 %" in next(
        f["message"] for f in d["asb.aerobuildup"]["flags"]
        if f["code"] == "asb.aerobuildup_surface_junction")


def test_e2_off_grid_v_errors_lie_in_their_cells():
    """E2(b): unswept λ 0.5 V-surfaces off the table grid (AR 3 … 45, Γ 1.5 … 35°): the
    measured CY error of each solver lies within its cell's corner range, widened by
    max(5 pp, 10 % of the largest corner) (150 of 150)."""
    from aeroforge.solvers.aero import asb3d

    n = 0
    for d in _recheck():
        c = d["case"]
        if c["fam"] != "V" or c["lam"] != 0.5 or c.get("sw") or c["gam"] < 1.0:
            continue
        for s in ("asb.aerobuildup", "asb.liftingline", "asb.vlm"):
            e = d[s]["CY"] / d["ref80"]["CY"] - 1
            _, lo, hi = asb3d.vtail_cy_cell(s, c["ar"], c["gam"])
            w = max(0.05, 0.1 * max(abs(lo), abs(hi)))
            assert lo - w <= e <= hi + w, (c, s, e, lo, hi)
            n += 1
    assert n == 150


# ------------------------------------------------------------------ defects (strict xfail)
def _m():
    import verify_aero_r5_recheck_study as m

    return m


def _ref(model, k):
    return scalar(run("asb.vlm", model, [fc(alpha_deg=4.0, beta_deg=4.0)],
                      options=REF80).values, k)


@pytest.mark.xfail(strict=True, reason="R5-1: VLM on an untwisted, uncambered low-aspect-ratio "
                   "fin turns erratic under spanwise refinement (CL 1.12 for a vertical fin at "
                   "160 × 20, CY +26 %), unflagged and not caught by the non-physical guard")
def test_r5_1_vlm_fine_spanwise_low_ar_fin_is_regular_or_flagged():
    """Requirement (D-015, as for Q6): a refined VLM result is within 2 % of 80 × 20 (CY) with
    |CL| ≤ 0.01 (a vertical fin), or it is flagged unvalidated. Fin AR 0.3, λ 0.3, NACA 0012,
    no twist (the Q6 strip floor does not apply: zero collocation offset)."""
    m = _m()
    model = m.model({"fam": "F", "ar": 0.3, "lam": 0.3})
    o = run("asb.vlm", model, [fc(alpha_deg=4.0, beta_deg=4.0)],
            options={"spanwise_resolution": 160, "chordwise_resolution": 20})
    ok = (abs(scalar(o.values, "CY") / _ref(model, "CY") - 1) <= 0.02
          and abs(scalar(o.values, "CL")) <= 0.01)
    assert ok or any(f.status == "unvalidated" for f in o.flags)


@pytest.mark.xfail(strict=True, reason="R5-2: AeroBuildup's rolling moment of a dihedral wing "
                   "is +37 % (Cn +62 %) at AR 10 for every Γ; the F-R5-2 region follows the CY "
                   "table only, so Γ 5° is unflagged")
def test_r5_2_aerobuildup_dihedral_wing_roll_is_accurate_or_flagged():
    """Requirement (criterion fixed before the study): Cl within 25 % of VLM 80 × 20, or a flag
    naming Cl. Rectangular AR-10 wing, Γ 5°, α 4°, β 4°."""
    m = _m()
    model = m.model({"fam": "DW", "gam": 5.0})
    o = run("asb.aerobuildup", model, [fc(alpha_deg=4.0, beta_deg=4.0)])
    ok = abs(scalar(o.values, "Cl") / _ref(model, "Cl") - 1) <= 0.25
    assert ok or any(f.status == "unvalidated" and "Cl" in f.quantities for f in o.flags)


def test_r5_3_precondition_tip_to_tip_v_is_the_same_liftingline_result():
    """The V entered tip to tip (symmetric=false) and mirrored give the same LiftingLine CY."""
    m = _m()
    c = [fc(alpha_deg=4.0, beta_deg=4.0)]
    a = run("asb.liftingline", m.model({"fam": "VU", "ar": 5.7, "gam": 4.5}), c)
    b = run("asb.liftingline", m.model({"fam": "V", "ar": 5.7, "gam": 4.5, "lam": 0.5}), c)
    assert scalar(a.values, "CY") == pytest.approx(scalar(b.values, "CY"), rel=1e-3)
    assert "asb.liftingline_vtail_cy" in {f.code for f in b.flags}


@pytest.mark.xfail(strict=True, reason="R5-3: the shallow-V flag requires symmetric=true; the "
                   "same V entered tip to tip is unflagged in LiftingLine (CY +67 %)")
def test_r5_3_tip_to_tip_v_is_flagged_like_the_mirrored_one():
    m = _m()
    o = run("asb.liftingline", m.model({"fam": "VU", "ar": 5.7, "gam": 4.5}),
            [fc(alpha_deg=4.0, beta_deg=4.0)])
    assert "asb.liftingline_vtail_cy" in {f.code for f in o.flags}


def _estimates(flags, code):
    import re

    msg = next(f.message for f in flags if f.code == code)
    return [float(x) for x in re.findall(r"estimated error (?:≤ )?([+\-]\d+) %", msg)]


@pytest.mark.xfail(strict=True, reason="R5-4: the low-AR estimate is applied outside its "
                   "measured (unswept) domain: delta wing AR 1, LiftingLine CL −57 %, the flag "
                   "says +54 %")
def test_r5_4_low_ar_estimate_has_the_measured_sign_on_a_delta():
    """Requirement (E1(d)/message accuracy): the flag's estimate within 10 pp of the measured
    error. Delta (straight TE, λ 0.1), AR 1."""
    m = _m()
    model = m.model({"fam": "D", "ar": 1.0})
    o = run("asb.liftingline", model, [fc(alpha_deg=4.0, beta_deg=4.0)])
    e = 100 * (scalar(o.values, "CL") / _ref(model, "CL") - 1)
    assert all(abs(x - e) <= 10 for x in _estimates(o.flags, "asb.liftingline_low_aspect_ratio"))


@pytest.mark.xfail(strict=True, reason="R5-4: the junction estimate is applied outside its "
                   "measured domain: a 60°-canted winglet, AeroBuildup aircraft CY +65 %, the "
                   "flag says ≤ −48 %")
def test_r5_4_junction_estimate_has_the_measured_sign_on_a_canted_winglet():
    m = _m()
    model = m.model({"fam": "WL", "h": 0.5, "cant": 60.0})
    o = run("asb.aerobuildup", model, [fc(alpha_deg=4.0, beta_deg=4.0)])
    e = 100 * (scalar(o.values, "CY") / _ref(model, "CY") - 1)
    assert all(abs(x - e) <= 10 for x in _estimates(o.flags, "asb.aerobuildup_surface_junction"))


@pytest.mark.xfail(strict=True, reason="R5-5 (documentation): 'fins, flat wings, 45° surfaces "
                   "and twin fins agree within 2 pp': the study's own JSON spreads 3.2–6.0 pp "
                   "(flat wings lowest); the verifier's data 3.4–16 pp")
def test_r5_5_low_ar_driver_spread_is_within_the_claimed_2_pp():
    spread: dict[float, list[float]] = {}
    for r in _study():
        if r["fam"] in ("F", "W", "T", "F45"):
            spread.setdefault(r["ar"], []).extend(r["solvers"]["asb.liftingline"]["err_rel"].values())
    assert all(max(v) - min(v) <= 0.04 for v in spread.values() if len(v) > 1)


@pytest.mark.xfail(strict=True, reason="R5-6: VLM on twin fins rooted on a tailplane away from "
                   "its stations is erratic at every resolution (spanwise 10 … 120: CL 0.76 … "
                   "1.21, Cl −0.53 … +0.70), including the default, and unflagged")
def test_r5_6_vlm_fin_rooted_inboard_on_a_tailplane_converges_or_is_flagged():
    """Requirement (D-015): spanwise 20 and 40 (chordwise default) agree within 5 % in CL, or
    the results are flagged unvalidated. Tailplane chord 1, semispan 2; rectangular fins (chord
    1, height 1.2) rooted on it at y ±1.2."""
    m = _m()
    model = m.model({"fam": "JTW", "ar": 1.2})
    c = [fc(alpha_deg=4.0, beta_deg=4.0)]
    a = run("asb.vlm", model, c, options={"spanwise_resolution": 20})
    b = run("asb.vlm", model, c, options={"spanwise_resolution": 40})
    ok = abs(scalar(a.values, "CL") / scalar(b.values, "CL") - 1) <= 0.05
    assert ok or all(any(f.status == "unvalidated" for f in o.flags) for o in (a, b))


@pytest.mark.xfail(strict=True, reason="R5-7: H-tail (fins through the tailplane tips): "
                   "AeroBuildup tailplane CL −28 % against VLM 80 × 20, unflagged; the junction "
                   "estimate borrows the T-tail fin table (≈ −11 %)")
def test_r5_7_aerobuildup_h_tail_tailplane_is_accurate_or_flagged():
    """Requirement (criterion fixed before the study): CL within 25 % of VLM 80 × 20 or a flag
    naming CL. Tailplane chord 1, semispan 1.5; fins chord 1, z −2 … +2 at y ±1.5."""
    m = _m()
    fin = {"role": "vertical_tail", "symmetric": True,
           "sections": [m._s((0, 1.5, -2.0), 1.0), m._s((0, 1.5, 2.0), 1.0)]}
    model = m._ac({"fin": fin, "tail": m._plate(1.5, 1.0, 0.0, 0.0)})
    o = run("asb.aerobuildup", model, [fc(alpha_deg=4.0, beta_deg=4.0)])
    ok = abs(scalar(o.values, "CL") / _ref(model, "CL") - 1) <= 0.25
    assert ok or any(f.status == "unvalidated" and "CL" in f.quantities for f in o.flags)
