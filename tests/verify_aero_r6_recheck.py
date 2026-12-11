"""Round-6 re-check (verifier) of fix round 6 (R5-1 … R5-7): independent checks and strict xfails.

Expectations: validation/reports/aero-adapters-verification.md, "Round-6 re-check" (committed
before any run). Data: validation/reports/aero-r6-recheck.json, produced by
validation/scripts/verify_aero_r6_recheck_study.py (the verifier's own geometries) and analysed
by validation/scripts/verify_aero_r6_recheck_analyse.py.
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "scripts"))

pytest.importorskip("aerosandbox")

import verify_aero_r6_recheck_study as st  # noqa: E402
from _verify_aero_common import fc, run, scalar  # noqa: E402

RECHECK = ROOT / "validation" / "reports" / "aero-r6-recheck.json"
REF80 = {"spanwise_resolution": 80, "chordwise_resolution": 20}


def _ap(model):
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    return aircraft_to_asb(model).airplane


# ------------------------------------------------------------------ R6-E2(a): the kernel
@pytest.mark.parametrize(("rc", "L"), [(1e-8, 0.1), (1e-8, 1.0), (1e-8, 5.0), (1e-10, 1.0)])
def test_e2a_kernel_trailing_leg_cutoff_is_sqrt_2_l_rc(rc, L):
    """AeroSandbox's horseshoe kernel regularises |a| − a·u with x / (x² + r_c²): beside a
    trailing leg, L downstream of its start, the induced velocity falls to half its r_c = 0
    value at d = √(2 L r_c) (within 5 %), not at d = r_c."""
    from aerosandbox.aerodynamics.aero_3D.singularities.uniform_strength_horseshoe_singularities import (
        calculate_induced_velocity_horseshoe as k,
    )

    a = np.array
    ds = np.logspace(-9, -1, 1601)

    def w(r):
        with np.errstate(divide="ignore", invalid="ignore"):
            return k(np.full_like(ds, L), -ds, 0 * ds, a([0.0]), a([0.0]), a([0.0]), a([0.0]),
                     a([1e7]), a([0.0]), gamma=1.0, trailing_vortex_direction=a([1.0, 0, 0]),
                     vortex_core_radius=r)[2]

    ratio = np.abs(w(rc) / w(0.0))
    half = ds[np.argmin(np.abs(ratio - 0.5))]
    assert half == pytest.approx(math.sqrt(2 * L * rc), rel=0.05)


# ------------------------------------------------------------------ R6-E1(c, d): flags
@pytest.mark.parametrize("case", st.R56, ids=lambda c: json.dumps(c, sort_keys=True))
def test_e1c_native_input_off_station_is_flagged_and_station_clears_it(case):
    """Each R5-6 layout of mine entered as AeroSandbox input: flagged by both adapters when a
    host lacks a station at a junction; with the stations of ``split_at_junctions`` no flag.
    Layouts whose junction is already on a station (U-tail, tip winglet) are never flagged."""
    import aerosandbox as asb

    from aeroforge.solvers.aero import asb3d

    ap = _ap(st.model(case))
    hosts = asb3d.junction_points(ap)
    ws = [asb3d.split_at_junctions(w, asb3d.canonical_panel_values(w), hosts.get(id(w), []),
                                   10)[0] for w in ap.wings]
    fixed = asb.Airplane(wings=ws, s_ref=1.0, c_ref=1.0, b_ref=1.0)
    expect = case["fam"] not in ("UT", "WLT")
    for a in ("asb.vlm", "asb.liftingline"):
        f = asb3d.junction_station_flag(ap, a)
        assert (f is not None) is expect
        if expect:
            assert f.code == asb3d.FLAG_JUNCTION_OFF_STATION[a] and f.status == "unvalidated"
        assert asb3d.junction_station_flag(fixed, a) is None


def test_e1c_no_false_positive_on_conventional():
    from _verify_aero_common import conventional

    from aeroforge.solvers.aero import asb3d

    for m in (conventional(), conventional(twin_fins=True)):
        assert asb3d.stations_missing(_ap(m)) == []


def test_e1d_root_meets_mirror():
    """A V-tail or wing root on y = 0 is not a free end; close twin fins (gap / height 0.4) are."""
    from aeroforge.solvers.aero import asb3d

    for c in ({"fam": "VT", "ar": 4.0, "gam": 35.0},
              {"fam": "DW", "ar": 8.0, "lam": 1.0, "gam": 4.0}):
        (w,) = _ap(st.model(c)).wings
        assert asb3d.root_meets_mirror(w)
    ap = _ap(st.model({"fam": "TWC"}))
    tail, fin = ap.wings
    assert asb3d.root_meets_mirror(tail) and not asb3d.root_meets_mirror(fin)
    assert [(e, o.name) for e, o in asb3d.surface_junctions(ap, fin)] == [("root", "tail")]


# ------------------------------------------------------------------ R6-E1(a): recorded data
def test_e1a_vlm_cl_is_monotone_on_every_r56_layout():
    """Recorded study: VLM CL at spanwise 10 / 20 / 40 / 80 (chordwise 10) on my 15 R5-6
    layouts has no sign change and successive changes that shrink (slack 0.2 % of CL₈₀), and
    the default is within 5 % of 80. (Round 5: CL 0.76 … 1.21 on twin fins.)"""
    seqs: dict[str, dict[int, float]] = {}
    for r in json.loads(RECHECK.read_text())["conv"]:
        if r["solver"] == "asb.vlm":
            seqs.setdefault(json.dumps(r["case"]), {})[r["opts"]["spanwise_resolution"]] = r["CL"]
    assert len(seqs) == len(st.R56)
    for d in seqs.values():
        v = [d[n] for n in (10, 20, 40, 80)]
        steps = np.diff(v)
        assert all(abs(steps[i + 1]) <= abs(steps[i]) + 0.002 * abs(v[-1]) for i in range(2))
        assert abs(v[0] / v[-1] - 1) <= 0.05


# ------------------------------------------------------------------ R6-1 (blocking, rule a)
@pytest.mark.xfail(strict=True, reason="R6-1: AeroBuildup gives no sweep contribution to the "
                   "rolling moment of a wing with zero dihedral (Cl +0.00035 against VLM "
                   "−0.00248 at Λ¼ 15°, −114 %), and no flag names Cl: the R5-2 region needs "
                   "Γ > 0")
def test_r6_1_aerobuildup_swept_flat_wing_roll_is_accurate_or_flagged():
    """Requirement (rule fixed before the study): Cl within 25 % of VLM 80 × 20 or a flag naming
    Cl. AR-8 wing, λ 0.6, Λ¼ 15°, NACA 2412, Γ 0 (the wing of my canard aircraft), α 4°, β 4°."""
    m = st._ac({"wing": st._wing(4.0, 1.0, 0.6, 15.0, af="n2412")},
               ref=st._ref(6.4, 8.0, 0.8, 0.0))
    cond = [fc(alpha_deg=4.0, beta_deg=4.0)]
    ref = scalar(run("asb.vlm", m, cond, options=REF80).values, "Cl")
    o = run("asb.aerobuildup", m, cond)
    ok = abs(scalar(o.values, "Cl") / ref - 1) <= 0.25
    assert ok or any("Cl" in f.quantities for f in o.flags)
