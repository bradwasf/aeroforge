"""Cross-validation: AVL 3.52 vs AeroSandbox's vortex-lattice method.

Configurations (tests/aero_canonical.py): rectangular wing with aileron, tapered/swept/dihedral
wing with washout and flap, wing + horizontal tail + fin with aileron/elevator/rudder.
Quantities: CL_α, neutral point, Cl_p, Cm_q, Cn_r, Cl_β, Cn_β, CY_β and the primary control
derivatives. Protocol, tolerances and their justification: tests/cross_aero.py
(``STAB_TOL``, ``CTRL_TOL``, ``compare``); the measured numbers are printed by
validation/scripts/cross_validation_aero.py. Neither code is tuned: both run their
documented defaults; only the lattice density varies (levels 1, 2, 4).
"""

from __future__ import annotations

import functools
import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

import cross_aero as ca

from aeroforge.solvers.aero.avl import AvlAdapter, aircraft_to_avl, junction_components

HAVE_AVL = AvlAdapter().detect().available
pytestmark = [pytest.mark.oracle,
              pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                                 "scripts/build_avl.sh (installs .tools/bin/avl)")]


def test_split_mirrored_wing_reproduces_symmetric_wing():
    # The harness splits a mirrored wing into right + left(tip → root) wings for
    # antisymmetric deflections; undeflected, that must equal AeroSandbox's own mirror to
    # round-off (same panels, same order of summation up to permutation): 1e-10.
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")

    def xs(y):
        return asb.WingXSec(xyz_le=np.array([0.1 * abs(y), y, 0.05 * abs(y)]), chord=1.0,
                            airfoil=af)

    op = asb.OperatingPoint(velocity=30.0, alpha=4.0, beta=3.0)

    def run(wings):
        ap = asb.Airplane(wings=wings, s_ref=10, c_ref=1, b_ref=10, xyz_ref=[0.25, 0, 0])
        r = asb.VortexLatticeMethod(ap, op, spanwise_resolution=6,
                                    chordwise_resolution=4).run()
        return np.array([float(r[k]) for k in ("CL", "CY", "Cl", "Cm", "Cn")])

    sym = run([asb.Wing(symmetric=True, xsecs=[xs(0), xs(5)])])
    split = run([asb.Wing(symmetric=False, xsecs=[xs(0), xs(5)]),
                 asb.Wing(symmetric=False, xsecs=[xs(-5), xs(0)])])
    np.testing.assert_allclose(split, sym, rtol=1e-10, atol=1e-12)


def test_camber_emulated_deflection_is_antisymmetric_for_aileron():
    # ±δ aileron on a symmetric wing: Cl odd in δ, CL even (exact by mirror symmetry of the
    # split geometry): 1e-10.
    import aerosandbox as asb

    from aeroforge.solvers.aero.translate import aircraft_to_asb

    tr = aircraft_to_asb(ca.fixture("rectangular_wing"))
    op = asb.OperatingPoint(velocity=30.0, alpha=2.0)
    res = []
    for d in (2.0, -2.0):
        ap = ca.deflected_airplane(tr.airplane, {"ail": d}, 4)
        r = asb.VortexLatticeMethod(ap, op, spanwise_resolution=1, chordwise_resolution=4).run()
        res.append((float(r["CL"]), float(r["Cl"])))
    assert res[0][1] == pytest.approx(-res[1][1], rel=1e-10)
    assert res[0][0] == pytest.approx(res[1][0], rel=1e-10)
    assert abs(res[0][1]) > 1e-3


def test_tail_surfaces_share_an_avl_component():
    # avl_doc (COMPONENT): a T-/cruciform tail's horizontal and vertical surfaces form one
    # component, otherwise AVL's finite-core model acts across the junction.
    comps = junction_components(ca.fixture("conventional").geometry.wings)
    assert comps["htail"] == comps["fin"] != comps["wing"]
    assert len(set(junction_components(ca.fixture("tapered_swept_wing").geometry.wings)
                   .values())) == 1


@functools.cache
def _study(case: str) -> dict:
    return ca.run_study(case)


def _rows():
    """(case, quantity) of every comparison that can be asserted (fixed by the protocol)."""
    out = []
    for case, (_, ctrl) in ca.CASES.items():
        out += [(case, k) for k in (*ca.STAB_TOL, "x_np_struct")]
        out += [(case, f"{c}_delta_{role}") for role in ctrl for c in ca.PRIMARY[role]]
    return out


#: Root cause of the control-derivative failures since the asb.vlm default became
#: camber_normals='collocation' (adapter v7, #118; regenerated results).
_KINK = "camber_normals='collocation' (the asb.vlm default since adapter v7, #118) takes each panel normal from the camber slope at its 3/4-chord point; the harness emulates the control as a camber kink at the hinge, and a pointwise slope samples that jump, so the panel containing the hinge gets all or none of the deflection (first order, sign set by where the hinge falls). panel_mean averages it over the panel (#265)"

#: Comparisons that fail the pre-registered rule. They stay failures; each reason gives the
#: root cause.
KNOWN_FAILURES = {
    ("tapered_swept", "Cl_p"): "|E| 0.0161 > tol 0.0143 (3.4 % vs 3 %) at level 4. Root cause "
    "(#62): AeroSandbox's lattice is not converged at the protocol's finest level (L1/L2/L4/L8 "
    "-0.5197/-0.5031/-0.4940/-0.4902, observed order 0.86 then 1.28); at L8 |E| = 0.0123 <= tol "
    "and its L2/L4/L8 Richardson limit is 2.0 % from AVL "
    "(test_tapered_cl_p_failure_is_aerosandbox_discretisation). AVL cannot run L8 (6144 > NVMAX "
    "5000 vortices), so the protocol keeps L4 and the failure stays",
    ('rectangular', 'Cl_delta_aileron'): ("|E| 0.0474 > tol 0.0325. AVL -0.2862/-0.3120/-0.3254, ASB collocation -0.4401/-0.3670/-0.3728 (panel_mean -0.3013/-0.3241/-0.3341, |E| 0.0087). "
                 + _KINK),
    ('tapered_swept', 'CL_delta_flap'): ("|E| 0.183 > tol 0.123. AVL 1.0279/1.1682/1.2294, ASB collocation 1.6687/1.4174/1.4122 (panel_mean 1.1084/1.2409/1.2486, |E| 0.019). "
                 + _KINK),
    ('tapered_swept', 'Cm_delta_flap'): ("|E| 0.0222 > tol 0.0087. AVL -0.0882/-0.0866/-0.0875, ASB collocation +0.0354/-0.0405/-0.0653 (panel_mean -0.0530/-0.0586/-0.0897, |E| 0.0022). "
                 + _KINK),
    ('wing_tail', 'Cl_delta_aileron'): ("|E| 0.0565 > tol 0.0338. AVL -0.2927/-0.3211/-0.3376, ASB collocation -0.4707/-0.3893/-0.3941 (panel_mean -0.3198/-0.3436/-0.3548, |E| 0.0173). "
                 + _KINK),
    ("wing_tail", "Cl_p"): "|E| 0.01481 > tol 0.01475 at level 4 (ASB -0.5384/-0.5185/-0.5066 with collocation, -0.5383/-0.5184/-0.5065 with panel_mean, |E| 0.01471: the camber rule moves it by 1e-4 across the tolerance). AeroSandbox's roll damping is not converged at level 4 (as tapered_swept Cl_p)",
    # ("tapered_swept", "CL_delta_flap") was listed here (|E| 0.126 > tol 0.123, 10.3 % vs 10 %)
    # until #62: the harness rotated the streamwise camber by δ, while AVL and docs/conventions.md
    # rotate about the swept hinge axis (streamwise flap angle atan2(cos Λ_h sin δ, cos δ),
    # cos Λ_h = 0.945 here: 5.8 % more deflection in the emulation). The harness applies the
    # convention with the product's _asb.streamwise_deflection (#81); the verdict is decided by
    # the unchanged rule.
    # ("wing_tail", "CL_alpha") was listed here (|E| 0.134 > tol 0.102) until main's final #20
    # AeroSandbox VLM was merged (adapter v4, round-6 VLM core radius): its finest-level CL_alpha
    # moved to 5.1897 (AVL 5.1111), |E| 0.0786 <= tol 0.102, verdict "inconclusive" (ASB still
    # converging, 5.324 / 5.237 / 5.190). The strict xfail XPASSed, so the entry was removed.
}


@pytest.mark.slow
@pytest.mark.parametrize("case,quantity", [
    pytest.param(c, k, marks=[pytest.mark.xfail(strict=True, raises=AssertionError,
                                                 reason="D5: " + KNOWN_FAILURES[(c, k)])]
                 if (c, k) in KNOWN_FAILURES else [], id=f"{c}-{k}")
    for c, k in _rows()])
def test_avl_and_aerosandbox_vlm_agree(case, quantity):
    # Pre-registered rule only: |E| = |ASB − AVL| on the finest lattice ≤ tol (tests/
    # cross_aero.py STAB_TOL/XNP_TOL_CBAR/CTRL_TOL, fixed before the first run); no allowance.
    row = _study(case)["rows"][quantity]
    if not row["asserted"]:
        return  # below FLOOR in AVL's fine solution: tabulated only (protocol)
    assert abs(row["E"]) <= row["tol"], (
        f"{case} {quantity}: AVL {row['avl'][-1]:.5g} ASB {row['asb'][-1]:.5g} "
        f"|E| {abs(row['E']):.3g} > tol {row['tol']:.3g}")


def test_compare_has_no_post_hoc_allowance():
    # D5: a difference just above the tolerance fails even when both codes are unconverged.
    r = ca.compare([1.0, 1.1, 1.2], [1.0, 1.2, 1.31], 0.1)
    assert r["E"] == pytest.approx(0.11) and not r["ok"] and r["verdict"] == "fail"
    assert "allowance" not in r
    # within tolerance but unconverged (last change 0.1 > tol/4, p = 0): inconclusive
    r = ca.compare([1.0, 1.1, 1.2], [1.0, 1.1, 1.25], 0.1)
    assert r["ok"] and r["verdict"] == "inconclusive"
    # converged and within tolerance: pass
    r = ca.compare([1.0, 1.01, 1.011], [1.0, 1.01, 1.012], 0.1)
    assert r["verdict"] == "pass"


def test_avl_tail_component_makes_fin_lift_mesh_converged():
    # Before tail surfaces were grouped, AVL's CY_β of wing + tail changed by ~6 % per mesh
    # doubling (finite core shrinking with the strip width). With one component it is
    # mesh-converged: change between levels 2 and 4 below 0.5 % (fixed before running).
    ac = ca.fixture("conventional")
    vals = [ca.avl_results(ac, lv, {})["CY_beta"] for lv in (2, 4)]
    assert abs(vals[1] / vals[0] - 1.0) < 5e-3
    assert aircraft_to_avl(ac).surfaces[1].component == aircraft_to_avl(ac).surfaces[2].component
    assert math.isfinite(vals[1])


@pytest.mark.slow
def test_tapered_cl_p_failure_is_aerosandbox_discretisation():
    # #62 item 4, root cause of the remaining KNOWN_FAILURES entry (expectations written before
    # this ran): one level finer than the protocol (L8, 32 x 32 per section panel), AeroSandbox's
    # Cl_p (i) keeps converging monotonically towards AVL, (ii) is within the pre-registered
    # tolerance of AVL's L4 value (AVL is converged there: L1/L2/L4 change 0.03 %), and (iii) its
    # L2/L4/L8 Richardson limit (0.5 <= p <= 4) is within the same tolerance of AVL.
    import aerosandbox  # noqa: F401  (needs the aero extra, as the module)

    from aeroforge.solvers import execute
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry

    ac = ca.fixture("tapered_swept_wing")
    vlm = default_registry().get("asb.vlm")
    fc = [FlightCondition(velocity=ca.VELOCITY, alpha=math.radians(ca.ALPHA_DEG))]
    asb = [float(execute(vlm, ac, {"conditions": fc, "derivatives": True,
                                   "derivative_vars": ["p"],
                                   "options": ca.asb_mesh(lv)})["Cl_p"][0]) for lv in (2, 4, 8)]
    avl = ca.avl_results(ac, 4, {})["Cl_p"]
    tol = ca.STAB_TOL["Cl_p"] * abs(avl)
    assert abs(asb[0] - avl) > abs(asb[1] - avl) > abs(asb[2] - avl), (asb, avl)
    assert abs(asb[2] - avl) <= tol, (asb, avl, tol)
    r = ca.richardson(*asb)
    assert 0.5 <= r["p"] <= 4.0 and abs(r["extrapolated"] - avl) <= tol, (r, avl, tol)
