"""Regression tests for the implementer's fixes of the round-4 aero re-check (Q1–Q7, T1).

See docs/modules/aero-adapters.md. Geometries are synthetic round-number test
configurations, not models of real aircraft.
"""

from __future__ import annotations

import itertools
import math
import pathlib
import subprocess
import sys

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

from _verify_aero_common import DEG, conventional, fc, run, scalar

COEF = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


# ============================================================================ Q1–Q3 hash
def test_q3_solver_distributions_carry_a_content_digest():
    """AeroSandbox and NeuralFoil (weights included) are digested file by file; CasADi, NumPy and
    SciPy by their RECORD. All of it enters the implementation fingerprint."""
    from aeroforge.solvers.aero._asb import dependency_identity

    ids = dependency_identity()
    for name in ("aerosandbox", "neuralfoil"):
        assert len(ids[name]["content"]) == 64 and len(ids[name]["record"]) == 64
    for name in ("casadi", "numpy", "scipy"):
        assert len(ids[name]["record"]) == 64 and "content" not in ids[name]


def test_q3_neuralfoil_weights_change_the_fingerprint(monkeypatch):
    """A different NeuralFoil content digest (e.g. other weights under the same version) gives a
    different fingerprint."""
    from aeroforge.solvers.aero import _asb
    from aeroforge.solvers.aero.asb3d import AsbAeroBuildupAdapter

    ad = AsbAeroBuildupAdapter()
    a = _asb.implementation_fingerprint(ad)
    real = _asb.dependency_identity

    def fake():
        d = real()
        d["neuralfoil"] = {**d["neuralfoil"], "content": "0" * 64}
        return d

    monkeypatch.setattr(_asb, "dependency_identity", fake)
    assert _asb.implementation_fingerprint(ad) != a


def test_q1_q2_fingerprint_is_identical_across_processes():
    """The fingerprint is a pure function of code, defaults, manifest and dependencies: two fresh
    interpreters give the same value as this one, after this one has filled its process caches
    (a VLM solve through the default registry: the lean VLM class and the registry singleton;
    the gate run found the cached class hashed)."""
    from aeroforge.solvers.aero._asb import implementation_fingerprint
    from aeroforge.solvers.aero.asb3d import AsbVlmAdapter

    run("asb.vlm", conventional(), [fc(alpha_deg=2.0)],
        options={"spanwise_resolution": 4, "chordwise_resolution": 4})

    code = ("from aeroforge.solvers.aero._asb import implementation_fingerprint as f;"
            "from aeroforge.solvers.aero.asb3d import AsbVlmAdapter as A;print(f(A()))")
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           check=True).stdout.strip() for _ in range(2)}
    assert outs == {implementation_fingerprint(AsbVlmAdapter())}


_FRESH_FINGERPRINT = ("from aeroforge.solvers.aero._asb import implementation_fingerprint as f;"
                      "from aeroforge.solvers.aero.asb3d import AsbVlmAdapter as A;print(f(A()))")


def test_copying_a_raw_output_leaves_the_fingerprint_unchanged():
    """Copying or pickling an instance makes ``copyreg`` cache ``__slotnames__`` in its class's
    dict. The parallel gate found it: the test above failed whenever an earlier test in the same
    worker had copied a ``RawOutput`` (an AVL adapter test), because ``_class_key`` hashed that
    cache and the fingerprint then differed from a fresh interpreter's."""
    import copy

    from aeroforge.solvers.aero._asb import implementation_fingerprint
    from aeroforge.solvers.aero.asb3d import AsbVlmAdapter
    from aeroforge.solvers.base import RawOutput

    fresh = subprocess.run([sys.executable, "-c", _FRESH_FINGERPRINT], capture_output=True,
                           text=True, check=True).stdout.strip()
    copy.copy(RawOutput(payload=None, wall_time_s=0.0))
    assert "__slotnames__" in vars(RawOutput)  # the cache is there ...
    assert implementation_fingerprint(AsbVlmAdapter()) == fresh  # ... and is not hashed


def test_adapter_version_is_8():
    """Round 5: v3 (Q1–Q7); fix round 6: v4 (R5-6 stations, R5-1 core radius change outputs);
    #81: v5 (hinge-axis deflection changes swept-hinge control outputs for native input);
    #118: v6 (camber-discretisation estimate and flag, camber_normals option); v7 (asb.vlm
    default camber_normals="collocation"); #275: v8 (unknown top-level settings refused)."""
    from aeroforge.solvers.aero._asb import ADAPTER_VERSION

    assert ADAPTER_VERSION == 8


# ============================================================================ lean VLM
@pytest.mark.parametrize("align", [False, True])
def test_lean_vlm_equals_aerosandbox_run(align):
    """The adapter's VLM (blocked kernels, one LU) reproduces AeroSandbox's own ``run()``:
    Γ, the six coefficients and the panel forces to 1e-10 relative (measured ≤ 3.4e-12 over 48
    cases)."""
    import aerosandbox as asb

    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ap = aircraft_to_asb(conventional()).airplane
    opp = asb.OperatingPoint(velocity=30.0, alpha=-3.0, beta=5.0, p=0.3, q=-0.2, r=0.1)
    kw = {"airplane": ap, "op_point": opp, "spanwise_resolution": 6, "chordwise_resolution": 5,
          "align_trailing_vortices_with_wind": align}
    a = asb.VortexLatticeMethod(**kw)
    b = asb3d.lean_vortex_lattice_class()(**kw)
    ra, rb = a.run(), b.run()
    ga = np.asarray(a.vortex_strengths)
    assert np.max(np.abs(b.vortex_strengths - ga)) <= 1e-10 * np.max(np.abs(ga))
    for k in COEF:
        assert float(rb[k]) == pytest.approx(float(ra[k]), rel=1e-10, abs=1e-13), k
    fa = np.asarray(a.forces_geometry)
    assert np.max(np.abs(b.forces_geometry - fa)) <= 1e-10 * np.max(np.abs(fa))


def test_lean_vlm_diagnostics_reuse_the_factorisation():
    """``lattice_diagnostics`` on a lean solve equals the rebuilt-matrix path (κ₁ and the camber
    estimate)."""
    import aerosandbox as asb

    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ap = aircraft_to_asb(conventional()).airplane
    kw = {"airplane": ap, "op_point": asb.OperatingPoint(velocity=30.0, alpha=4.0),
          "spanwise_resolution": 6, "chordwise_resolution": 5}
    a = asb.VortexLatticeMethod(**kw)
    a.run()
    b = asb3d.lean_vortex_lattice_class()(**kw)
    b.run()
    da, db = asb3d.lattice_diagnostics(a, 10.0, 1.0), asb3d.lattice_diagnostics(b, 10.0, 1.0)
    assert db["cond"] == pytest.approx(da["cond"], rel=1e-8)
    assert db["dCL"] == pytest.approx(da["dCL"], rel=1e-8, abs=1e-14)
    assert db["strip_ratio"] == da["strip_ratio"]


# ============================================================================ Q6
def test_q6_twisted_v_tail_converges_monotonically_to_256_strips():
    """The re-check's −2° V-tail (α 4°): CL decreases monotonically from 64 to 256 strips with
    shrinking steps, no lattice flag (before: −2.7 % at 200 unflagged, SolverError at 320)."""
    import verify_aero_r4_n3 as m

    cl, codes = [], set()
    for n in (64, 128, 256):
        o = run("asb.vlm", m.vtail("mirrored", -2.0), [fc(alpha_deg=4.0)],
                options={"spanwise_resolution": n})
        cl.append(scalar(o.values, "CL"))
        codes |= {f.code for f in o.flags}
    d = np.diff(cl)
    assert np.all(d < 0.0) and abs(d[1]) < abs(d[0])
    assert "asb.vlm_lattice_ill_conditioned" not in codes


def test_q6_canonical_lattices_keep_the_strip_offset_ratio():
    """Every strip of a canonical lattice is at least half its collocation offset wide (ratio
    ≥ 0.5 > LATTICE_STRIP_RATIO_MIN), at 256 strips on the twisted V-tail."""
    import verify_aero_r4_n3 as m

    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero._asb import AsbCase, op_point
    from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb

    tr = aircraft_to_asb(m.vtail("mirrored", -2.0))
    ad = asb3d.AsbVlmAdapter()
    case = AsbCase(airplane=tr.airplane, reference=tr.reference, conditions=[],
                   options={**ad.default_options(), "spanwise_resolution": 256},
                   translation_version=TRANSLATION_VERSION)
    ap_s, opts = ad._solver_input(tr.airplane, case)
    v = asb3d.lean_vortex_lattice_class()(
        airplane=ap_s, op_point=op_point(fc(alpha_deg=4.0)), spanwise_resolution=1,
        chordwise_resolution=int(opts["chordwise_resolution"]))
    v.run()
    assert asb3d.strip_offset_ratio(v) >= 0.5


def test_q6_native_onset_is_flagged_by_the_strip_ratio_not_by_kappa():
    """Native AeroSandbox twisted rectangle (NACA 0012, −4°, chordwise 4) at 96 strips: ratio
    0.11, κ₁ ≈ 7e2 (far below 3e5) → flagged; at 48 strips (ratio 0.43) not flagged."""
    import aerosandbox as asb

    af = asb.Airfoil("naca0012")
    xs = [asb.WingXSec(xyz_le=[0, y, 0], chord=1.0, twist=-4.0, airfoil=af) for y in (0.0, 5.0)]
    ap = asb.Airplane(wings=[asb.Wing(symmetric=True, xsecs=xs)], s_ref=10.0, c_ref=1.0,
                      b_ref=10.0, xyz_ref=[0.25, 0.0, 0.0])
    flagged = {}
    for n in (48, 96):
        o = run("asb.vlm", ap, [fc(alpha_deg=5.0)],
                options={"chordwise_resolution": 4, "spanwise_resolution": n})
        flagged[n] = "asb.vlm_lattice_ill_conditioned" in {f.code for f in o.flags}
    assert flagged == {48: False, 96: True}


# ============================================================================ Q5
def _d12_wing(y0):
    import verify_aero_r4_n3 as m

    return m.wing("mirrored", 3.0, y0=y0, chord=1.3)


def test_q5_root_crossing_is_the_root_sections_reach():
    """D12 wing (NACA 2412, chord 1.3 m, Γ 3°): the root section leaves y = y_LE by
    ≈ c·max|y_c|·sin Γ = 1.3 × 0.02 × sin 3° = 1.36 mm."""
    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    w = aircraft_to_asb(_d12_wing(0.0)).airplane.wings[0]
    assert asb3d.root_crossing(w) == pytest.approx(1.3 * 0.02 * math.sin(3 * DEG), rel=0.02)
    assert asb3d.root_round_off(w) == pytest.approx(1e-9)


@pytest.mark.parametrize("y0", [2e-9, 1e-4, 1.3e-3])
def test_q5_root_within_its_crossing_is_unfolded_with_a_warning(y0):
    """A root off y = 0 by less than its crossing is moved onto the plane: CL within 0.1 % of the
    on-plane wing at 16 × 16, flag ``asb.mirrored_root_moved_to_plane`` (status warning)."""
    opt = {"options": {"spanwise_resolution": 16, "chordwise_resolution": 16}}
    on = scalar(run("asb.vlm", _d12_wing(0.0), [fc(alpha_deg=2.0)], **opt).values, "CL")
    o = run("asb.vlm", _d12_wing(y0), [fc(alpha_deg=2.0)], **opt)
    assert scalar(o.values, "CL") == pytest.approx(on, rel=1e-3)
    f = [f for f in o.flags if f.code == "asb.mirrored_root_moved_to_plane"]
    assert len(f) == 1 and f[0].status == "warning"


def test_q5_root_beyond_its_crossing_is_a_split_wing():
    """At 1.4 mm (> 1.36 mm) the halves no longer overlap: not moved, no flag, a regular lattice
    whose CL converges monotonically with shrinking steps under refinement (16 / 32 / 48:
    0.33231 / 0.32886 / 0.32777 with the default camber_normals='collocation' of adapter v7;
    0.32561 / 0.32729 / 0.32795 with 'panel_mean', whose first-order chordwise error made the
    sequence rise)."""
    cl = []
    for n in (16, 32, 48):
        o = run("asb.vlm", _d12_wing(1.4e-3), [fc(alpha_deg=2.0)],
                options={"spanwise_resolution": n, "chordwise_resolution": n})
        assert not [f for f in o.flags if f.code in ("asb.mirrored_root_moved_to_plane",
                                                     "asb.vlm_lattice_ill_conditioned")]
        cl.append(scalar(o.values, "CL"))
    d = np.diff(cl)
    assert d[0] * d[1] > 0.0 and abs(d[1]) < abs(d[0]), cl


def test_q5_native_root_just_off_plane_is_flagged():
    """Native input: the overlap flag uses the same crossing test (was: exactly 1e-9 m)."""
    import aerosandbox as asb

    from aeroforge.solvers.aero import asb3d

    af = asb.Airfoil("naca2412")
    g = 3 * DEG
    w = asb.Wing(symmetric=True, xsecs=[
        asb.WingXSec(xyz_le=[0, 1e-5, 0], chord=1.3, airfoil=af),
        asb.WingXSec(xyz_le=[0, 1e-5 + 5 * math.cos(g), 5 * math.sin(g)], chord=1.3, airfoil=af)])
    assert asb3d.mirrored_root_overlaps(w)


# ============================================================================ Q7
def test_q7_band_scales_with_the_downstream_chord():
    """Canard flap (chord 0.4 m) ahead of a wing (chord 1.5 m): the band is 0.75 × 1.5 m, so the
    flag is on at 2.8 c_e (1.12 m) and off at 2.82 c_e (formerly off from 0.75 c_e)."""
    import verify_aero_r4_band as band

    from aeroforge.solvers.aero.asb3d import FLAG_COPLANAR_WAKE

    def flagged(d):
        o = run("asb.liftingline", band.model("R", d), [fc(alpha_deg=2.0)],
                options={"spanwise_resolution": 4}, controls={"flap": 5 * DEG})
        return FLAG_COPLANAR_WAKE in {f.code for f in o.flags}

    assert flagged(0.75) and flagged(2.8) and not flagged(2.82)


# ============================================================================ Q4
def test_q4_pair_metrics():
    """V-tail (root on y = 0, tip LE (0.3, 0.051, 1.5)): Γ 88.05°, gap 0; parallel fins at
    y = ±0.25 m, height 1.5 m: gap/height 1/3."""
    import aero_r5_near_plane_study as st

    from aeroforge.solvers.aero.asb3d import mirrored_pair_metrics
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    g, gap = mirrored_pair_metrics(aircraft_to_asb(st.model("V", 0.051)).airplane.wings[0])
    assert g == pytest.approx(math.degrees(math.atan2(1.5, 0.051)), abs=1e-9) and gap == 0.0
    g, gap = mirrored_pair_metrics(aircraft_to_asb(st.model("P", 0.25)).airplane.wings[0])
    assert g == pytest.approx(90.0) and gap == pytest.approx(1 / 3)


@pytest.mark.parametrize(("fam", "d", "expected"), [
    ("V", 0.051, {"asb.aerobuildup", "asb.liftingline", "asb.vlm"}),
    ("V", 1.5, {"asb.aerobuildup", "asb.liftingline"}),   # Γ 45°
    ("V", 2.5, {"asb.aerobuildup"}),                       # Γ 31°
    ("V", 10.0, set()),                                    # Γ 8.5°
    ("P", 0.25, {"asb.aerobuildup", "asb.liftingline"}),   # gap/height 0.33
    ("P", 0.5, set()),                                     # gap/height 0.67
    ("W", 0.051, set()),                                   # flat: Γ 0
])
def test_q4_flags_follow_the_measured_regions(fam, d, expected):
    import aero_r5_near_plane_study as st

    from aeroforge.solvers.aero.asb3d import FLAG_MIRROR_PAIR, mirrored_pair_flag
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ap = aircraft_to_asb(st.model(fam, d)).airplane
    got = {s for s in FLAG_MIRROR_PAIR if mirrored_pair_flag(ap, s) is not None}
    assert got == expected


def test_q4_estimate_is_quantified_and_conventional_aircraft_are_not_flagged():
    import aero_r5_near_plane_study as st

    from aeroforge.solvers.aero.asb3d import FLAG_MIRROR_PAIR, mirrored_pair_flag
    from aeroforge.solvers.aero.translate import aircraft_to_asb
    from aeroforge.testing import example_aircraft

    f = mirrored_pair_flag(aircraft_to_asb(st.model("V", 0.051)).airplane, "asb.aerobuildup")
    assert "CY +96 %" in f.message and "CL -93 %" in f.message and f.status == "unvalidated"
    for model in (conventional(), example_aircraft()):
        ap = aircraft_to_asb(model).airplane
        assert all(mirrored_pair_flag(ap, s) is None for s in FLAG_MIRROR_PAIR)


# ================================================================ F-R5-1 … F-R5-3
_LOW_AR_JSON = pathlib.Path(__file__).resolve().parents[1] / "validation" / "reports" / \
    "aero-r5-low-ar-study.json"


def _low_ar_rows():
    import json

    return json.loads(_LOW_AR_JSON.read_text())


def _case(row):
    return {k: row[k] for k in ("fam", "ar", "gam", "lam", "ts") if k in row}


def _geometry_flags(ap, solver):
    from aeroforge.solvers.aero import asb3d

    fs = [asb3d.mirrored_pair_flag(ap, solver), asb3d.vtail_cy_flag(ap, solver)]
    if solver == "asb.aerobuildup":
        fs.append(asb3d.junction_flag(ap))
    if solver == "asb.liftingline":
        fs += [asb3d.low_aspect_ratio_flag(ap), asb3d.swept_lifting_line_flag(ap)]
    return {f.code for f in fs if f is not None}


def test_f_r5_every_measured_error_beyond_25_percent_is_flagged():
    """Criterion fixed before the study: every solver result of
    validation/reports/aero-r5-low-ar-study.json whose error against converged VLM exceeds 25 %
    carries an unvalidated flag (geometry flags recomputed here, plus those the run recorded)."""
    import aero_r5_low_ar_study as st

    from aeroforge.solvers.aero.translate import aircraft_to_asb

    rows = _low_ar_rows()
    assert len(rows) == len(st.cases())
    missed = []
    for r in rows:
        ap = aircraft_to_asb(st.model(_case(r))).airplane
        for s, d in r["solvers"].items():
            bad = {k: e for k, e in d["err_rel"].items() if e is not None and abs(e) > 0.25}
            if bad and not (_geometry_flags(ap, s) | set(d["flags"])):
                missed.append((_case(r), s, bad))
    assert missed == []


def test_f_r5_tables_are_the_study_data():
    """The adapter's error tables are the study's measurements (transcription check)."""
    from aeroforge.solvers.aero import asb3d

    rows = _low_ar_rows()

    def err(r, s, k="CY"):
        return r["solvers"][s]["err_rel"][k]

    free = {}
    for r in rows:
        if r["fam"] in ("F", "W", "T", "F45"):
            for e in r["solvers"]["asb.liftingline"]["err_rel"].values():
                free[r["ar"]] = max(free.get(r["ar"], -math.inf), e)
    assert dict(asb3d.LL_LOW_AR_ERRORS) == pytest.approx({a: round(v, 3) for a, v in free.items()},
                                                         abs=1e-9)
    xs = sorted(free)
    cross = next(a + (b - a) * (free[a] - 0.25) / (free[a] - free[b])
                 for a, b in itertools.pairwise(xs) if free[a] > 0.25 >= free[b])
    assert asb3d.LL_LOW_AR_MAX == pytest.approx(cross, abs=0.005)
    for s, ends in asb3d.JUNCTION_ERRORS.items():
        for end, tab in ends.items():
            fams = ("JL", "JLS") if end == "root" else ("JT", "JTS")
            for ar, pts in tab:
                got = sorted((round(r.get("ts", 1.5) / r["ar"], 4), round(err(r, s), 3))
                             for r in rows if r["fam"] in fams and r["ar"] == ar)
                assert list(pts) == got
    for s, tab in asb3d.VTAIL_CY_ERRORS.items():
        for i, ar in enumerate(asb3d.VTAIL_AR):
            for j, g in enumerate(asb3d.VTAIL_GAMMA):
                vs = [err(r, s) for r in rows if r["fam"] == "V" and r["ar"] == ar
                      and r["gam"] == g]
                assert tab[i][j] == round(max(vs, key=abs), 3)


def test_f_r5_reference_rule():
    """Where 80 × 20 misses the 1 % rule against 40 × 20, 160 × 20 was run on representative
    rows, including the largest miss (isolated fin, AR 0.5: 40 → 80 +1.46 %), and 80 × 20 is
    within 1 % of it."""
    rows = _low_ar_rows()
    worst = max((r for r in rows if not r["ref_ok"]),
                key=lambda r: max(abs(v) for v in r["ref_check_rel"].values() if v is not None))
    fine = [r for r in rows if "ref160_rel" in r]
    assert len(fine) == 5 and worst in fine
    assert all(abs(v) <= 0.01 for r in fine for v in r["ref160_rel"].values())


def test_f_r5_surface_metrics_and_junctions():
    import aero_r5_low_ar_study as st

    from aeroforge.solvers.aero.asb3d import surface_junctions, surface_metrics
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    for c, joined in (({"fam": "F", "ar": 1.5, "gam": 90.0, "lam": 0.5}, False),
                      ({"fam": "W", "ar": 6.0, "gam": 0.0, "lam": 0.5}, True),
                      ({"fam": "T", "ar": 2.0, "gam": 90.0, "lam": 1.0}, False),
                      ({"fam": "V", "ar": 16.0, "gam": 7.0, "lam": 0.5}, True)):
        ar, g, j = surface_metrics(aircraft_to_asb(st.model(c)).airplane.wings[0])
        assert ar == pytest.approx(c["ar"]) and g == pytest.approx(c["gam"]) and j is joined
    for fam, end in (("JL", "root"), ("JT", "tip")):
        ap = aircraft_to_asb(st.model({"fam": fam, "ar": 1.5, "gam": 90.0, "lam": 1.0})).airplane
        fin, tail = ap.wings
        assert [(e, o.name) for e, o in surface_junctions(ap, fin)] == [(end, tail.name)]
        assert surface_junctions(ap, tail) == []
    ap = aircraft_to_asb(conventional()).airplane
    by = {w.name: w for w in ap.wings}
    assert [(e, o.name) for e, o in surface_junctions(ap, by["fin"])] == [("root", "htail")]
    assert surface_junctions(ap, by["wing"]) == [] and surface_junctions(ap, by["htail"]) == []


def test_f_r5_1_isolated_fin_is_flagged_with_its_estimate():
    """F-R5-1: the unmirrored P0 fin (AR 1.76): LiftingLine CY +35.3 % measured, flagged
    with an estimate of +36 % (free-surface table)."""
    import aero_r5_near_plane_study as nps

    from aeroforge.model import Aircraft
    from aeroforge.solvers.aero.asb3d import FLAG_LL_LOW_AR

    d = nps.model("P0", 4.0).model_dump()
    d["geometry"]["wings"]["s"]["symmetric"] = False
    o = run("asb.liftingline", Aircraft.model_validate(d), [fc(alpha_deg=4.0, beta_deg=4.0)])
    f = next(f for f in o.flags if f.code == FLAG_LL_LOW_AR)
    assert f.status == "unvalidated" and "aspect ratio 1.76" in f.message
    assert "estimated error +36 %" in f.message


def test_f_r5_2_shallow_v_tail_is_flagged_for_aerobuildup_only():
    """F-R5-2: the V family at d = 15 (AR 35.5, Γ 5.7°): AeroBuildup CY −25.3 % measured,
    flagged (its cell spans −42 … −18 %); LiftingLine (+14.4 %) and VLM (+2.1 %) are not."""
    import aero_r5_near_plane_study as nps

    from aeroforge.solvers.aero.asb3d import FLAG_VTAIL_CY, vtail_cy_flag
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ap = aircraft_to_asb(nps.model("V", 15.0)).airplane
    f = vtail_cy_flag(ap, "asb.aerobuildup")
    assert f.code == FLAG_VTAIL_CY["asb.aerobuildup"] and f.status == "unvalidated"
    assert "measured -42 … -18 %" in f.message
    assert vtail_cy_flag(ap, "asb.liftingline") is None and vtail_cy_flag(ap, "asb.vlm") is None
    flat = aircraft_to_asb(conventional(dihedral_deg=0.0)).airplane
    assert all(vtail_cy_flag(flat, s) is None for s in FLAG_VTAIL_CY)


def test_f_r5_3_conventional_fin_on_tailplane_is_flagged_for_aerobuildup():
    """F-R5-3: conventional(): AeroBuildup CY −35 %, Cn −32 % against VLM 80 × 20; the fin's
    root lies on the tailplane: flagged with −31 %. LiftingLine's fin (AR 1.5, end-plated,
    +19 % measured) is not low-aspect-ratio flagged."""
    from aeroforge.solvers.aero.asb3d import FLAG_AB_JUNCTION, junction_flag, low_aspect_ratio_flag
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    for dihedral in (0.0, 3.0):
        o = run("asb.aerobuildup", conventional(dihedral_deg=dihedral),
                [fc(alpha_deg=4.0, beta_deg=4.0)])
        f = next(f for f in o.flags if f.code == FLAG_AB_JUNCTION)
        assert "root on htail" in f.message and "estimated error -31 %" in f.message
    ap = aircraft_to_asb(conventional(with_tail=False)).airplane
    assert junction_flag(ap) is None
    assert low_aspect_ratio_flag(aircraft_to_asb(conventional()).airplane) is None
