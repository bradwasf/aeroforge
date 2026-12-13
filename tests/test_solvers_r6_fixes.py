"""Fix round 6: the round-5 re-check's findings R5-1 … R5-7 (validation/reports/
aero-adapters-verification.md, "Round-5 re-check"; docs/modules/aero-adapters.md, "Fix round 6").

Data: validation/reports/aero-r6-study.json (validation/scripts/aero_r6_study.py) and the
re-merged validation/reports/aero-r5-low-ar-study.json. The verifier's own tests are
tests/verify_aero_r5_recheck.py.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import numpy as np
import pytest
from _verify_aero_common import conventional, fc, run, scalar

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "scripts"))
R6_JSON = ROOT / "validation" / "reports" / "aero-r6-study.json"
LOW_AR_JSON = ROOT / "validation" / "reports" / "aero-r5-low-ar-study.json"


def _r6():
    return json.loads(R6_JSON.read_text())


def _ap(model):
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    return aircraft_to_asb(model).airplane


def _geometry_flags(ap, solver):
    from aeroforge.solvers.aero import asb3d

    fs = [asb3d.mirrored_pair_flag(ap, solver), asb3d.vtail_cy_flag(ap, solver)]
    if solver == "asb.aerobuildup":
        fs.append(asb3d.junction_flag(ap))
    if solver == "asb.liftingline":
        fs += [asb3d.low_aspect_ratio_flag(ap), asb3d.swept_lifting_line_flag(ap)]
    return [f for f in fs if f is not None]


def _study_case(row):
    return {k: v for k, v in row.items() if k not in ("ref", "ref_check_rel", "ref_ok",
                                                         "solvers")}


# ------------------------------------------------------------------ the round-6 study
def test_r6_study_every_error_beyond_25_percent_is_flagged():
    """Criterion fixed before the run (as for Q4 and F-R5): every solver result of the round-6
    study (H / U tip plates, off-centre twin fins JTW, swept / tapered / canted fins on a plate
    JS / JC) whose error against converged VLM exceeds 25 % carries an unvalidated flag
    (geometry flags recomputed with the current code, plus those the run recorded)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aero_r6_study as st

    rows = _r6()["cases"]
    assert len(rows) == len(st.cases()) + len(st.extra_cases())
    missed, n = [], 0
    for r in rows:
        ap = _ap(st.model(_study_case(r)))
        for s, d in r["solvers"].items():
            bad = {k: e for k, e in d["err_rel"].items() if abs(e) > 0.25}
            n += bool(bad)
            codes = {f.code for f in _geometry_flags(ap, s)} | set(d["flags"])
            if bad and not codes:
                missed.append((_study_case(r), s, bad))
    assert missed == [] and n == 19  # results beyond 25 % in the study


def test_r6_reference_rule_and_unaccepted_rows():
    """Every table row's 80 × 20 reference is within 1 % of 40 × 20. The two AR-0.5 fins on
    semispan-3 / 6 plates miss the rule twice (40 → 80 and 80 → 160 > 1 %) and are not table
    data; their AeroBuildup and LiftingLine errors are beyond 25 % against either reference."""
    d = _r6()
    assert all(r["ref_ok"] for r in d["cases"])
    assert len(d["unaccepted"]) == 2
    for u in d["unaccepted"]:
        ref = u["ref_CY"]
        assert abs(ref["40x20"] / ref["80x20"] - 1) > 0.01
        assert abs(ref["160x20"] / ref["80x20"] - 1) > 0.01 - 1e-12
        for s in ("asb.aerobuildup", "asb.liftingline"):
            e = u["solvers"][s]
            assert abs(e["err_rel_80"]) > 0.25 and abs(e["err_rel_160"]) > 0.25
            assert math.copysign(1, e["err_rel_80"]) == math.copysign(1, e["err_rel_160"])


def test_r6_tables_are_the_study_data():
    """TIP_PLATE_ERRORS (R5-7) are the round-6 study's H / U rows; VTAIL_ROLL_ERRORS and
    VTAIL_YAW_ERRORS (R5-2) are the low-AR study's V rows (AR 8: the larger of λ 0.5 and 1)."""
    from aeroforge.solvers.aero import asb3d

    rows = _r6()["cases"]
    for s, tabs in asb3d.TIP_PLATE_ERRORS.items():
        for kind, tab in tabs.items():
            for ar, pts in tab:
                got = sorted((r["q"], round(r["solvers"][s]["err_rel"]["CL"], 3))
                             for r in rows if r["fam"] == kind and r["ar"] == ar)
                assert [tuple(p) for p in pts] == got, (s, kind, ar)
            assert sorted({r["ar"] for r in rows if r["fam"] == kind}) == [a for a, _ in tab]
    low = json.loads(LOW_AR_JSON.read_text())
    for ch, tabs in (("Cl", asb3d.VTAIL_ROLL_ERRORS), ("Cn", asb3d.VTAIL_YAW_ERRORS)):
        for s, tab in tabs.items():
            for i, ar in enumerate(asb3d.VTAIL_AR):
                for j, g in enumerate(asb3d.VTAIL_GAMMA):
                    vs = [r["solvers"][s]["err_rel"][ch] for r in low
                          if r["fam"] == "V" and r["ar"] == ar and r["gam"] == g]
                    assert vs and tab[i][j] == round(max(vs, key=abs), 3), (ch, s, ar, g)
    # Γ = 0 is recorded, not judged, for the moments (as CY there)
    flat = [r for r in low if r["fam"] == "V" and r["gam"] == 0.0]
    assert flat and all("Cl" not in r["ref"] for r in flat)


# ------------------------------------------------------------------ R5-6
def test_r5_6_twin_fin_roots_get_host_stations():
    """R5-6: the host gets a station where a fin root rests on it, also when the fin pair is
    'joined' for its aspect ratio (gap / height 0.48 < 0.6: AR 2.5 fins at y ±0.6, the case
    the round-6 study found unstationed: VLM CL 0.99 … 1.22 at spanwise 20 … 160)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aero_r6_study as st

    from aeroforge.solvers.aero import asb3d

    for ar, yf in ((1.2, 1.2), (2.5, 0.6)):
        ap = _ap(st.model({"fam": "JTW", "ar": ar, "yf": yf}))
        fin, tail = ap.wings
        assert not asb3d.root_meets_mirror(fin)
        assert [(e, o.name) for e, o in asb3d.surface_junctions(ap, fin)] == [("root", "tail")]
        pts = asb3d.junction_points(ap)[id(tail)]
        w, _, ratios = asb3d.split_at_junctions(tail, asb3d.canonical_panel_values(tail), pts, 10)
        assert [float(x.xyz_le[1]) for x in w.xsecs] == pytest.approx([0.0, yf, 2.0])
        assert sum(ratios) == 10
        assert asb3d.stations_missing(ap) == ["tail (root of fin)"]


def test_r5_6_vlm_converges_on_twin_fins():
    """R5-6 fixed: VLM CL on twin fins rooted inboard on a tailplane falls monotonically with
    spanwise resolution 10 … 160, each step smaller than the last, 80 → 160 within 0.2 %."""
    seqs: dict[str, list[tuple[int, float]]] = {}
    for r in _r6()["conv"]:
        if r["case"]["fam"] == "JTW":
            seqs.setdefault(json.dumps(r["case"]), []).append(
                (r["opts"]["spanwise_resolution"], r["CL"]))
    assert len(seqs) == 2
    for seq in seqs.values():
        cl = [v for _, v in sorted(seq)]
        steps = np.diff(cl)
        assert np.all(steps < 0) and np.all(np.diff(np.abs(steps)) < 0)
        assert abs(cl[-1] / cl[-2] - 1) < 0.002


def test_r5_6_native_input_without_a_host_station_is_flagged():
    """Native AeroSandbox input is solved as given: a host without a station at a junction is
    flagged unvalidated (asb.vlm and asb.liftingline), with one it is not."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aerosandbox as asb

    from aeroforge.solvers.aero import asb3d

    af = asb.Airfoil("naca0012")

    def xs(*le):
        return [asb.WingXSec(xyz_le=list(p), chord=1.0, airfoil=af) for p in le]

    fin = asb.Wing(name="fin", symmetric=True, xsecs=xs((0, 1.2, 0), (0, 1.2, 1.2)))
    for stations, flagged in ((((0, 0, 0), (0, 2, 0)), True),
                              (((0, 0, 0), (0, 1.2, 0), (0, 2, 0)), False)):
        tail = asb.Wing(name="tail", symmetric=True, xsecs=xs(*stations))
        ap = asb.Airplane(wings=[fin, tail], s_ref=1.0, c_ref=1.0, b_ref=1.0)
        for adapter in ("asb.vlm", "asb.liftingline"):
            f = asb3d.junction_station_flag(ap, adapter)
            assert (f is not None) is flagged
            if flagged:
                assert f.code == asb3d.FLAG_JUNCTION_OFF_STATION[adapter]
                assert f.status == "unvalidated" and "tail (root of fin)" in f.message


# ------------------------------------------------------------------ R5-1
def test_r5_1_core_radius_scales_with_the_lattice_only_where_it_must():
    """R5-1: the horseshoe core shrinks below AeroSandbox's 1e-8 m only when the narrowest leg
    is so short that 1e-8 m would smear the legs over neighbouring collocation points."""
    from aeroforge.solvers.aero.asb3d import core_radius_for

    assert core_radius_for(0.01, 10.0) == 1e-8  # a 1 cm leg on a 10 m aircraft: unchanged
    assert core_radius_for(1e-4, 1.0) == pytest.approx(1e-2 * (0.5e-4) ** 2 / 2.0)
    assert core_radius_for(0.0, 1.0) == 1e-8 and core_radius_for(1e-4, 0.0) == 1e-8


def test_r5_1_fine_spanwise_low_ar_fin_is_regular_at_any_scale():
    """R5-1 fixed: the re-check's AR-0.3, λ-0.3 untwisted fin, spanwise 40 … 320 at chordwise
    10 and 20: CY changes monotonically, CL stays ≈ 0 (≤ 2e-4), and the 0.1-scale fin gives the
    same coefficients (1e-3 relative). Before: CL 1.12 at 160 × 20, SolverError at 240."""
    seqs: dict[tuple[float, int], list[tuple[int, float, float]]] = {}
    for r in _r6()["conv"]:
        if r["case"]["fam"] == "FIN03":
            assert "error" not in r
            seqs.setdefault((r["case"]["scale"], r["opts"]["chordwise_resolution"]), []).append(
                (r["opts"]["spanwise_resolution"], r["CY"], r["CL"]))
    assert len(seqs) == 4
    for seq in seqs.values():
        seq.sort()
        cy = np.array([c for _, c, _ in seq])
        assert np.all(np.diff(cy) > 0) and max(abs(c) for _, _, c in seq) <= 2e-4
    for nc in (10, 20):
        a, b = seqs[(1.0, nc)], seqs[(0.1, nc)]
        assert all(x[1] == pytest.approx(y[1], rel=1e-3) for x, y in zip(a, b, strict=True))


# ------------------------------------------------------------------ R5-2
def test_r5_2_dihedral_wing_roll_and_yaw_are_flagged_by_channel():
    """R5-2: AeroBuildup on a rectangular AR-10 wing at Γ 5°: CY inside 25 % on its cell, Cl and
    Cn beyond it; the flag names Cl and Cn (quantities and message)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import verify_aero_r5_recheck_study as m

    from aeroforge.solvers.aero.asb3d import FLAG_VTAIL_CY, vtail_cy_flag

    f = vtail_cy_flag(_ap(m.model({"fam": "DW", "gam": 5.0})), "asb.aerobuildup")
    assert f.code == FLAG_VTAIL_CY["asb.aerobuildup"] and f.status == "unvalidated"
    assert f.quantities == ("Cl", "Cn")
    assert "Cl/Cn beyond 25 %" in f.message and "Affected: Cl, Cn." in f.message
    assert "estimated Cl error +36 %" in f.message and "estimated Cn error +60 %" in f.message


# ------------------------------------------------------------------ R5-3
def _v_three_ways(ar, gam):
    """The same λ-0.5 V-surface entered mirrored, tip to tip, and as two halves."""
    import aero_r5_low_ar_study as low

    from aeroforge.model import Aircraft

    d = low.model({"fam": "V", "ar": ar, "gam": gam, "lam": 0.5}).model_dump()
    s = d["geometry"]["wings"].pop("s")
    root, tip = s["sections"]
    port = {**tip, "leading_edge": [tip["leading_edge"][0], -tip["leading_edge"][1],
                                    tip["leading_edge"][2]]}
    mirrored = {**d, "geometry": {**d["geometry"], "wings": {"s": s}}}
    tip_to_tip = {**d, "geometry": {**d["geometry"], "wings": {"s": {
        **s, "symmetric": False, "sections": [port, root, tip]}}}}
    halves = {**d, "geometry": {**d["geometry"], "wings": {
        "r": {**s, "symmetric": False, "sections": [root, tip]},
        "l": {**s, "symmetric": False, "sections": [root, port]}}}}
    return [Aircraft.model_validate(x) for x in (mirrored, tip_to_tip, halves)]


def test_r5_3_v_surface_is_flagged_however_it_is_entered():
    """R5-3: the shallow-V flag and the Q4 flag see the same surface whether it is mirrored,
    entered tip to tip, or entered as two mirror-image halves."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.aero import asb3d

    for ar, gam in ((5.7, 4.5), (4.0, 45.0)):
        got = []
        for model in _v_three_ways(ar, gam):
            ap = _ap(model)
            surfs = asb3d.lifting_surfaces(ap)
            assert len(surfs) == 1
            a, g, joined = asb3d.surface_metrics(surfs[0])
            assert a == pytest.approx(ar) and g == pytest.approx(gam) and joined
            got.append([(f.code, f.quantities) for s in ("asb.aerobuildup", "asb.liftingline",
                                                         "asb.vlm")
                        for f in (asb3d.vtail_cy_flag(ap, s), asb3d.mirrored_pair_flag(ap, s))
                        if f is not None])
        assert got[0] and got[0] == got[1] == got[2]
    # a free end of a tip-to-tip surface is its port tip, not a joint
    ap = _ap(_v_three_ways(5.7, 4.5)[1])
    assert not asb3d.root_meets_mirror(ap.wings[0])


# ------------------------------------------------------------------ R5-4
@pytest.mark.parametrize("case, code", [
    ({"fam": "D", "ar": 1.0}, "asb.liftingline_low_aspect_ratio"),
    ({"fam": "F", "ar": 0.3, "lam": 0.3}, "asb.liftingline_low_aspect_ratio"),
    ({"fam": "WL", "h": 0.5, "cant": 60.0}, "asb.aerobuildup_surface_junction"),
    ({"fam": "JTW", "ar": 1.2}, "asb.aerobuildup_surface_junction"),
])
def test_r5_4_outside_the_measured_domain_the_flag_gives_no_number(case, code):
    """R5-4: a delta (λ 0.1, swept), an AR-0.3 fin (below the table), a 60°-canted winglet and
    off-centre fins are flagged, with 'error unquantified (outside measured domain: …)' and no
    numeric estimate."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import verify_aero_r5_recheck_study as m

    ap = _ap(m.model(case))
    f = next(f for s in ("asb.aerobuildup", "asb.liftingline") for f in _geometry_flags(ap, s)
             if f.code == code)
    assert "error unquantified (outside measured domain: " in f.message
    assert "estimated error" not in f.message


def test_r5_4_swept_t_tail_fin_beyond_the_measured_sweep_has_no_number():
    """R5-4: AeroBuildup's T-tail estimate holds within 5 pp to 10° quarter-chord sweep (JS
    tip rows: 4.4 / 4.7 pp at 10°, 5.8 / 6.4 pp at 20°); a fin swept 40° under its T-tail is
    unquantified, the same fin rooted on the plate (within 3 pp to 40°) keeps its number."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aero_r6_study as st

    from aeroforge.solvers.aero.asb3d import junction_flag

    f = junction_flag(_ap(st.model({"fam": "JS", "end": "tip", "ar": 1.5, "lam": 0.5,
                                     "sw": 40.0})))
    assert f is None or "estimated error" not in f.message
    f = junction_flag(_ap(st.model({"fam": "JS", "end": "root", "ar": 1.5, "lam": 0.5,
                                     "sw": 40.0})))
    assert "estimated error -31 % of its CY" in f.message  # measured −28.9 %


def test_r5_4_shape_margin_flags_the_tapered_swept_fins():
    """The tapered swept fins at fin AR 2 (AeroBuildup −27.2 % / −26.5 % measured, estimate
    −24 %) are flagged: a shape off the table's own family flags from 25 % − 5 pp."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aero_r6_study as st

    from aeroforge.solvers.aero.asb3d import JUNCTION_SHAPE_MARGIN, junction_flag

    assert JUNCTION_SHAPE_MARGIN == 0.05
    for sw in (10.0, 20.0):
        f = junction_flag(_ap(st.model({"fam": "JS", "end": "root", "ar": 2.0, "lam": 0.5,
                                         "sw": sw})))
        assert "estimated error -24 % of its CY" in f.message


def test_r5_4_inside_the_domain_conventional_keeps_its_estimate():
    """conventional(): the fin (AR 1.5, λ 0.78, 7° quarter-chord sweep, root on the tailplane
    centre) is inside AeroBuildup's measured junction domain: −31 % (measured: Γ 3° CY −31.0 %,
    Cn −35.3 %; Γ 0° CY −35.3 %, Cn −32.1 %; fin alone −31.1 %)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.aero.asb3d import junction_flag, low_aspect_ratio_flag

    for gam in (0.0, 3.0):
        f = junction_flag(_ap(conventional(dihedral_deg=gam)))
        assert "root on htail (plate semispan / height 1.25): estimated error -31 % of its CY" \
            in f.message
    assert low_aspect_ratio_flag(_ap(conventional())) is None


# ------------------------------------------------------------------ R5-7
def test_r5_7_h_tail_tailplane_has_its_own_entry():
    """R5-7: a tailplane whose tips rest on fins through them (H) is estimated from the
    H-tail table (CL), not the T-tail fin table: AR 3, q 2: −27 % (measured −27.2 %); the
    U-tail (fins above) at AR 2, q 2: −31 % (measured −31.1 %). LiftingLine's tailplane is
    within 25 % there and is not flagged for it."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import aero_r6_study as st

    from aeroforge.solvers.aero.asb3d import junction_flag, low_aspect_ratio_flag

    for c, est in (({"fam": "H", "ar": 3.0, "q": 2.0}, "(H, plate height / semispan 2.00): "
                                                       "estimated error -27 % of its CL"),
                   ({"fam": "U", "ar": 2.0, "q": 2.0}, "(U, plate height / semispan 2.00): "
                                                       "estimated error -31 % of its CL")):
        ap = _ap(st.model(c))
        f = junction_flag(ap)
        assert f.status == "unvalidated" and "CL" in f.quantities and est in f.message
        ll = low_aspect_ratio_flag(ap)
        assert ll is None or "tail (aspect ratio" not in ll.message  # the plate may be


def test_r5_7_aerobuildup_h_tail_live():
    """The re-check's H-tail (tail semispan 1.5, fins z −2 … +2 at y ±1.5) through the adapter:
    flagged with CL in its quantities and the H-tail estimate (−28 %; the verifier measured
    −28 %)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    import verify_aero_r5_recheck_study as m

    fin = {"role": "vertical_tail", "symmetric": True,
           "sections": [m._s((0, 1.5, -2.0), 1.0), m._s((0, 1.5, 2.0), 1.0)]}
    o = run("asb.aerobuildup", m._ac({"fin": fin, "tail": m._plate(1.5, 1.0, 0.0, 0.0)}),
            [fc(alpha_deg=4.0, beta_deg=4.0)])
    f = next(f for f in o.flags if f.code == "asb.aerobuildup_surface_junction")
    assert "CL" in f.quantities and "estimated error -28 % of its CL" in f.message
    assert scalar(o.values, "CL") > 0
