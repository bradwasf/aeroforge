"""Cross-validation: AVL 3.52 vs AeroSandbox's vortex-lattice method.

Configurations (tests/aero_canonical.py): rectangular wing with aileron, tapered/swept/dihedral
wing with washout and flap, wing + horizontal tail + fin with aileron/elevator/rudder.
Quantities: CL_α, neutral point, Cl_p, Cm_q, Cn_r, Cl_β, Cn_β, CY_β and the primary control
derivatives. Protocol, tolerances and their justification: tests/cross_aero.py
(``STAB_TOL``, ``CTRL_TOL``, ``compare``); results and discussion:
validation/reports/cross-validation-aero.md. Neither code is tuned: both run their
documented defaults; only the lattice density varies (levels 1, 2, 4).
"""

from __future__ import annotations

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


@pytest.fixture(scope="module", params=list(ca.CASES))
def study(request):
    return ca.run_study(request.param)


@pytest.mark.slow
def test_avl_and_aerosandbox_vlm_agree(study):
    failures = []
    for k, row in study["rows"].items():
        if row["asserted"] and not row["ok"]:
            failures.append(f"{k}: AVL {row['avl'][-1]:.5g} ASB {row['asb'][-1]:.5g} "
                            f"|E| {abs(row['E']):.3g} > {row['allowance']:.3g}")
    assert not failures, f"{study['case']}: " + "; ".join(failures)


def test_avl_tail_component_makes_fin_lift_mesh_converged():
    # Before tail surfaces were grouped, AVL's CY_β of wing + tail changed by ~6 % per mesh
    # doubling (finite core shrinking with the strip width). With one component it is
    # mesh-converged: change between levels 2 and 4 below 0.5 % (fixed before running).
    ac = ca.fixture("conventional")
    vals = [ca.avl_results(ac, lv, {})["CY_beta"] for lv in (2, 4)]
    assert abs(vals[1] / vals[0] - 1.0) < 5e-3
    assert aircraft_to_avl(ac).surfaces[1].component == aircraft_to_avl(ac).surfaces[2].component
    assert math.isfinite(vals[1])
