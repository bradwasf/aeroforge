"""Round-4 re-check (independent reviewer): N1, N3 and N4 of the round-3 fixes.

Expectations were committed before running (validation/reports/aero-adapters-verification.md,
"Round-4 re-check"). Exact comparisons: 1e-9 relative + 1e-12 absolute. Defects are strict
xfails named Q1, Q2, … (report table).
"""

from __future__ import annotations

import math
import pathlib
import sys

import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, fc, run, scalar

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))

SIX = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
METHODS = ("asb.aerobuildup", "asb.liftingline", "asb.vlm")


def _close(a, b, rel=1e-9, abs_=1e-12):
    return abs(a - b) <= rel * max(abs(a), abs(b)) + abs_


# ============================================================================== N1
@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("d", [1.01e-6, 1e-3, 0.049])
def test_n1_near_plane_band_is_rejected(method, d):
    """E-N1.1: whole LE trace within 1.01e-6 c … 4.9 % c of y = 0 → SolverInputError."""
    from verify_aero_r4_near_plane import fin

    from aeroforge.solvers.base import SolverInputError

    with pytest.raises(SolverInputError, match="nearly coincident"):
        run(method, fin(d), [fc(alpha_deg=2.0, beta_deg=2.0)])


@pytest.mark.parametrize("method", METHODS)
def test_n1_just_outside_band_is_mirrored_without_warning(method):
    """E-N1.1: at 5.1 % c the fin is mirrored, with no near-plane warning or R1 flag."""
    from verify_aero_r4_near_plane import fin

    o = run(method, fin(0.051), [fc(alpha_deg=2.0, beta_deg=2.0)])
    assert not [w for w in o.warnings if "plane" in w]
    assert not [f for f in o.flags if f.code.startswith("translate.")]


# Q4 (round 4): the 5 % c edge is not an error bound. Just outside it (tip LE at 5.1 % c, a
# narrow V whose halves are 10 % c apart), AeroBuildup analyses the two halves without mutual
# interference: CY ×1.94 a single fin against ×1.05 in converged VLM, i.e. +97 % CY against VLM
# (+84 % after AeroBuildup's own single-fin offset of +7 %). The error decays slowly (+70 % at
# 25 % c, +59 % at 50 % c) and carries no flag; the manifest's interference limitation names
# wing→tail downwash only. LiftingLine is +70 % but flagged unvalidated (N4, the fin is swept).
@pytest.mark.xfail(strict=True, reason="Q4: AeroBuildup CY +97 % against converged VLM for a "
                   "mirrored fin pair just outside the 5 % c band, unflagged")
def test_q4_aerobuildup_just_outside_band_is_accurate_or_flagged():
    """Requirement (D-015): CY at α 4°, β 4° within 25 % of VLM 80 × 20 (reference; 40 → 80 →
    160 spanwise changes it by −0.9 % / −0.4 %), or the result is flagged unvalidated."""
    from verify_aero_r4_near_plane import coeffs, fin

    ref = coeffs("asb.vlm", fin(0.051), options={"spanwise_resolution": 80,
                                                 "chordwise_resolution": 20})[0]
    o = run("asb.aerobuildup", fin(0.051), [fc(alpha_deg=4.0, beta_deg=4.0)])
    cy = scalar(o.values, "CY")
    print("AB CY", cy, "VLM ref", ref, f"{(cy / ref - 1) * 100:+.1f} %")
    assert abs(cy / ref - 1) <= 0.25 or any(f.status == "unvalidated" for f in o.flags)


# ============================================================================== N3
def _n3():
    import verify_aero_r4_n3 as m

    return m


@pytest.mark.parametrize("dih,tw", [(2.0, 0.0), (7.0, 2.0), (15.0, 0.0)])
@pytest.mark.parametrize("method,res", [("asb.vlm", 10), ("asb.vlm", 40),
                                        ("asb.liftingline", 8), ("asb.liftingline", 32)])
def test_n3_mirrored_equals_tip_to_tip(dih, tw, method, res):
    """E-N3.1: canonical mirrored wing = the same wing entered tip to tip (exact)."""
    m = _n3()
    opt = {"spanwise_resolution": res}
    if method == "asb.vlm":
        opt["chordwise_resolution"] = 10
    a, _ = m.cl(method, m.wing("mirrored", dih, tw * DEG), 4.0, **opt)
    b, _ = m.cl(method, m.wing("tip", dih, tw * DEG), 4.0, **opt)
    assert _close(a, b), (a, b)


def test_n3_vtail_mirrored_equals_tip_to_tip_vlm():
    """E-N3.1: −2° V-tail (35°), VLM default and 40 strips (exact)."""
    m = _n3()
    for res in (10, 40):
        a, _ = m.cl("asb.vlm", m.vtail("mirrored"), 4.0, spanwise_resolution=res)
        b, _ = m.cl("asb.vlm", m.vtail("tip"), 4.0, spanwise_resolution=res)
        assert _close(a, b), (res, a, b)


def test_n3_vlm_converges_monotonically():
    """E-N3.2: VLM CL monotone with shrinking increments at 10/20/40/80 strips (4° dihedral,
    NACA 2412)."""
    m = _n3()
    c = [m.cl("asb.vlm", m.wing("mirrored", 4.0), 4.0, spanwise_resolution=r,
              chordwise_resolution=10)[0] for r in (10, 20, 40, 80)]
    d = [c[i + 1] - c[i] for i in range(3)]
    print(c)
    assert all(x < 0 for x in d) and abs(d[2]) < abs(d[1]) < abs(d[0])


# Q5 (round 4): the unfolding applies only when the root LE is within ROOT_ON_PLANE_TOL = 1e-9 m
# of y = 0 (the geometry module's weld). A root at 2e-9 m … ~1e-4 m is not unfolded and not
# flagged (canonical input gets no N3 flag), but its root sections still cross y = 0 by up to
# c·y_c·sin Γ (1.3 m × 0.02 × sin 3° = 1.4 mm on the D12 wing): VLM CL +0.9 % at n × n 16 and
# +2.3 % at 32 against the on-plane wing, and rising under refinement (0.32976 → 0.33693).
@pytest.mark.xfail(strict=True, reason="Q5: mirrored cambered dihedral root 2e-9 m off y = 0 is "
                   "neither unfolded nor flagged; VLM CL +2.3 % at 32 × 32 and rising")
def test_q5_root_just_off_plane_matches_on_plane_or_is_flagged():
    """Requirement (as for N3): within 0.5 % CL of the on-plane wing at n × n = 32, or flagged
    unvalidated (the camber-discretisation flag is about chordwise resolution and does not
    count)."""
    m = _n3()
    opt = {"spanwise_resolution": 32, "chordwise_resolution": 32}
    on = run("asb.vlm", m.wing("mirrored", 3.0, y0=0.0, chord=1.3), [fc(alpha_deg=2.0)],
             options=opt)
    off = run("asb.vlm", m.wing("mirrored", 3.0, y0=2e-9, chord=1.3), [fc(alpha_deg=2.0)],
              options=opt)
    a, b = scalar(on.values, "CL"), scalar(off.values, "CL")
    print("on", a, "off 2e-9 m", b, f"{(b / a - 1) * 100:+.2f} %", [f.code for f in off.flags])
    flagged = any(f.status == "unvalidated" and f.code != "asb.vlm_camber_discretisation"
                  for f in off.flags)
    assert abs(b / a - 1) <= 5e-3 or flagged


def _native_mirrored(foil, twist=0.0, dih=4.0):
    import aerosandbox as asb

    g = dih * DEG
    af = asb.Airfoil(foil)
    xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, twist=twist, airfoil=af),
          asb.WingXSec(xyz_le=[0, 5 * math.cos(g), 5 * math.sin(g)], chord=1.0, airfoil=af)]
    return asb.Airplane(name="nat", xyz_ref=[0.25, 0, 0],
                        wings=[asb.Wing(name="w", symmetric=True, xsecs=xs)],
                        s_ref=10.0, b_ref=10.0, c_ref=1.0)


def _native_flags(method, ap):
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    r = execute(default_registry().get(method), {"airplane": ap, "moment_ref_struct": [0.25, 0, 0]},
                {"conditions": [FlightCondition(velocity=40.0, alpha=2 * DEG)]})
    return {f.code: f for f in r.flags}


@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline"])
def test_n3_native_overlap_flag(method):
    """E-N3.5: native mirrored cambered (or twisted) dihedral root on y = 0 → the overlap flag
    (unvalidated, six coefficients); NACA 0012 untwisted → none; canonical input → none."""
    f = _native_flags(method, _native_mirrored("naca2412"))["asb.mirrored_root_overlap"]
    assert f.status == "unvalidated" and set(f.quantities) == set(SIX)
    assert "asb.mirrored_root_overlap" in _native_flags(method, _native_mirrored("naca0012", 2.0))
    assert "asb.mirrored_root_overlap" not in _native_flags(method, _native_mirrored("naca0012"))
    m = _n3()
    o = run(method, m.wing("mirrored", 4.0), [fc(alpha_deg=2.0)])
    assert "asb.mirrored_root_overlap" not in {g.code for g in o.flags}


@pytest.mark.parametrize("theta,flagged", [(0.0, False), (-0.2, False), (-2.0, True)])
def test_n3_aerobuildup_root_wedge_flag(theta, flagged):
    """E-N3.4: the AB wedge flag is present iff ¼ c_r² |sin θ_r| tan Γ / A_half ≥ 0.1 %
    (V-tail: c_r 1.0, Γ 35°, A_half from AeroSandbox's sectional area = 1.2 m²; θ −2°:
    0.25 × 0.0349 × 0.700 / 1.2 = 0.51 %; θ −0.2°: 0.051 %)."""
    m = _n3()
    o = run("asb.aerobuildup", m.vtail("mirrored", theta), [fc(alpha_deg=2.0)])
    codes = {f.code: f for f in o.flags}
    assert ("asb.aerobuildup_mirrored_root_area" in codes) is flagged
    if flagged:
        est = 0.25 * math.sin(2 * DEG) * math.tan(35 * DEG) / 1.2
        assert f"{100 * est:.2g} %" in codes["asb.aerobuildup_mirrored_root_area"].message


def test_n3_aerobuildup_camber_alone_not_flagged():
    """E-N3.4: camber without root twist → no AB wedge flag (AB reads sections)."""
    m = _n3()
    o = run("asb.aerobuildup", m.wing("mirrored", 7.0), [fc(alpha_deg=2.0)])
    assert "asb.aerobuildup_mirrored_root_area" not in {f.code for f in o.flags}


# ============================================================================== N4
def test_n4_flag_is_carried_in_manifest_result_and_table():
    """E-N4.4: manifest limitation; result flag unvalidated on all six; aero table provenance
    unvalidated and listing the flag."""
    from aeroforge.solvers.aero.database import build_aero_table
    from aeroforge.solvers.registry import default_registry

    man = default_registry().get("asb.liftingline").manifest
    assert any("swept" in lim and "1.5" in lim for lim in man.known_limitations)
    m = _n3()
    sw = m._ac({"w": {"role": "main_wing", "sections": [
        m._s((0, 0, 0), 1.0, 0.0, "n0012"), m._s((5 * math.tan(10 * DEG), 5, 0), 1.0, 0.0,
                                                 "n0012")]}},
        {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]})
    o = run("asb.liftingline", sw, [fc(alpha_deg=2.0)])
    (f,) = [g for g in o.flags if g.code == "asb.liftingline_swept_unconverged"]
    assert f.status == "unvalidated" and set(f.quantities) == set(SIX)
    t = build_aero_table("asb.liftingline", sw, alpha=[0.0, 0.05], beta=[0.0], mach=[0.1],
                         damping=False)
    assert t["provenance"]["unvalidated"] is True
    assert any("asb.liftingline_swept_unconverged" in str(x) for x in t["provenance"]["flags"])


def test_n4_reach_on_practical_planforms_recorded():
    """E-N4.3 (characterisation): a straight-LE tapered wing (AR 8, λ 0.5: Λ_c/4 = 2.4°) and the
    repository's example aircraft (htail 4.2°, fin 15°) are flagged; the flag covers all six
    coefficients even when only the fin is swept."""
    from aeroforge.testing import example_aircraft

    m = _n3()
    cr, ct, b2 = 1.0, 0.5, 3.0  # S = 4.5 m², b = 6 m → AR 8
    tw = m._ac({"w": {"role": "main_wing", "sections": [
        m._s((0, 0, 0), cr, 0.0, "n0012"), m._s((0, b2, 0), ct, 0.0, "n0012")]}},
        {"area": 4.5, "span": 6.0, "chord": 0.75, "moment_reference": [0.2, 0, 0]})
    for model in (tw, example_aircraft()):
        o = run("asb.liftingline", model, [fc(alpha_deg=2.0)])
        assert "asb.liftingline_swept_unconverged" in {f.code for f in o.flags}
