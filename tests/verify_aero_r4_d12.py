"""Round-4 re-check, D12 (independent reviewer): camber estimate against an exact re-solve,
non-physical guard, condition flag, and the lattices of twisted kinks (Q6).

Expectations (E-D12.*) were committed before running. Defects are strict xfails named Q1, Q2,
….

The exact re-solve below is the reviewer's own code, not the adapter's ``lattice_diagnostics``:
it takes AeroSandbox's solved lattice (vertices, kernel, core, trailing direction), rotates each
panel normal by δ = atan(y_c'(x_¾)) − atan(mean slope), where the mean slope is measured on the
panel's own camber-line vertices and y_c' is the slope of the NACA mean line the section was
generated from (#118 replaced the reviewer's central difference of ``Airfoil.local_camber``: on
that piecewise-linear camber an h = 1e-6 difference is not a slope estimate near the leading
edge, and its limit differs from the mean line by about 1 % in CL), re-solves the full system, and evaluates the
forces as ``VortexLatticeMethod.run`` does (ρ Γ (V∞ + v_ind(centre)) × l, summed, converted to wind
axes). With δ = 0 it must reproduce AeroSandbox's CL (checked to 1e-9).
"""

from __future__ import annotations

import math
import pathlib
import sys

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, fc, run, scalar

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "validation" / "scripts"))


def _flat_wing(naca="naca2412", b2=5.0, c=1.0):
    import aerosandbox as asb

    af = asb.Airfoil(naca)
    xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=c, airfoil=af),
          asb.WingXSec(xyz_le=[0, b2, 0], chord=c, airfoil=af)]
    return asb.Airplane(name="d12r", xyz_ref=[0.25 * c, 0, 0],
                        wings=[asb.Wing(name="w", symmetric=True, xsecs=xs)],
                        s_ref=2 * b2 * c, b_ref=2 * b2, c_ref=c), af


def _vlm(ap, nc, ns=8, alpha=2.0):
    import aerosandbox as asb

    v = asb.VortexLatticeMethod(airplane=ap, op_point=asb.OperatingPoint(velocity=40.0,
                                                                        alpha=alpha),
                                spanwise_resolution=ns, chordwise_resolution=nc)
    r = v.run()
    return v, float(np.ravel(r["CL"])[0]), float(np.ravel(r["Cm"])[0])


def exact_resolve(v, af, chord=1.0, rotate=True):
    """Reviewer's exact re-solve of AeroSandbox's lattice with ¾-point camber-slope normals.
    Valid for an untwisted, undihedralled wing with LE on x = 0 (the case below)."""
    from aerosandbox.aerodynamics.aero_3D.singularities.uniform_strength_horseshoe_singularities import (
        calculate_induced_velocity_horseshoe,
    )

    fl, bl = np.asarray(v.front_left_vertices), np.asarray(v.back_left_vertices)
    fr, br = np.asarray(v.front_right_vertices), np.asarray(v.back_right_vertices)
    n = np.asarray(v.normal_directions, float)
    lv, rv = np.asarray(v.left_vortex_vertices), np.asarray(v.right_vortex_vertices)
    col = np.asarray(v.collocation_points)
    front, back = 0.5 * (fl + fr), 0.5 * (bl + br)
    if rotate:
        mean = (back[:, 2] - front[:, 2]) / (back[:, 0] - front[:, 0])
        xc = col[:, 0] / chord
        digits = af.name.lower().removeprefix("naca")
        m, p = int(digits[0]) / 100, int(digits[1]) / 10
        at = np.where(xc <= p, 2 * m / p**2 * (p - xc), 2 * m / (1 - p) ** 2 * (p - xc))
        delta = np.arctan(at) - np.arctan(mean)
    else:
        delta = np.zeros(len(n))
    chat = back - front
    chat -= np.sum(chat * n, axis=1)[:, None] * n
    chat /= np.linalg.norm(chat, axis=1)[:, None]
    n2 = np.cos(delta)[:, None] * n - np.sin(delta)[:, None] * chat
    tdir = np.array([1.0, 0.0, 0.0])
    kw = dict(x_left=lv[None, :, 0], y_left=lv[None, :, 1], z_left=lv[None, :, 2],
              x_right=rv[None, :, 0], y_right=rv[None, :, 1], z_right=rv[None, :, 2],
              trailing_vortex_direction=tdir, gamma=1.0,
              vortex_core_radius=v.vortex_core_radius)
    u, vv, w = calculate_induced_velocity_horseshoe(x_field=col[:, :1], y_field=col[:, 1:2],
                                                    z_field=col[:, 2:], **kw)
    aic = u * n2[:, :1] + vv * n2[:, 1:2] + w * n2[:, 2:]
    vfs = np.asarray(v.freestream_velocities, float)
    gam = np.linalg.solve(aic, -np.sum(vfs * n2, axis=1))
    cen = 0.5 * (lv + rv)
    uc, vc, wc = calculate_induced_velocity_horseshoe(x_field=cen[:, :1], y_field=cen[:, 1:2],
                                                      z_field=cen[:, 2:], **kw)
    vcen = np.column_stack([uc @ gam, vc @ gam, wc @ gam]) + np.asarray(
        v.steady_freestream_velocity, float)[None, :]
    f = v.op_point.atmosphere.density() * np.cross(vcen, rv - lv) * gam[:, None]
    fg = f.sum(axis=0)
    fw = v.op_point.convert_axes(*fg, from_axes="geometry", to_axes="wind")
    q = v.op_point.dynamic_pressure()
    return float(-fw[2]) / (q * v.airplane.s_ref)


def test_reviewer_resolve_reproduces_aerosandbox_unrotated():
    """Validation of the re-solve: δ = 0 → AeroSandbox's own CL to 1e-9 relative."""
    ap, af = _flat_wing()
    v, cl, _ = _vlm(ap, 16)
    assert abs(exact_resolve(v, af, rotate=False) / cl - 1) < 1e-9


@pytest.mark.parametrize("nc", [4, 16, 64])
def test_d12_camber_estimate_within_0p1_percent_of_exact_resolve(nc):
    """E-D12.5: |CL + ΔCL_est − CL_resolve| ≤ 0.1 % of CL_resolve (AR 10, NACA 2412, α 2°,
    8 spanwise, cosine chordwise). The re-solve uses the NACA mean line; since the #118 review
    the adapter states the estimate in two parts, the discretisation error against the meshed
    mid-point camber and the camber-definition difference to the mean line, so ΔCL_est is
    their sum."""
    from aeroforge.solvers.aero.asb3d import lattice_diagnostics

    ap, af = _flat_wing()
    v, cl, _ = _vlm(ap, nc)
    diag = lattice_diagnostics(v, ap.s_ref, ap.c_ref)
    est = diag["dCL"] + diag["dCL_camber_def"]
    ex = exact_resolve(v, af)
    print(f"nc {nc}: ASB {cl:.5f} est {cl + est:.5f} (ΔCL {est:+.5f}) re-solve {ex:.5f} "
          f"diff {(cl + est) / ex - 1:+.4%}")
    assert abs((cl + est) / ex - 1) <= 1e-3


def test_d12_uncambered_estimate_is_zero():
    from aeroforge.solvers.aero.asb3d import lattice_diagnostics

    ap, _ = _flat_wing("naca0012")
    v, _, _ = _vlm(ap, 16)
    assert lattice_diagnostics(v, ap.s_ref, ap.c_ref)["dCL"] == 0.0


@pytest.mark.parametrize("case,alpha,kw", [("n9412", 10.0, {}), ("biplane", 10.0, {}),
                                           ("rate_q", 10.0, {"q": 2.0})])
def test_d12_guard_has_no_false_rejection(case, alpha, kw):
    """E-D12.2: legitimate high-lift cases are not rejected and stay ≤ 0.5 × the bound."""
    import verify_aero_r4_d12_checks as d

    ref10 = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0, 0]}
    m = {"n9412": d._ac({"w": d.rect(5, 1, "n9412")}, ref10),
         "biplane": d._ac({"w": d.rect(5, 1, "n2412"),
                           "u": d.rect(5, 1, "n2412", z=0.3, role="other")}, ref10),
         "rate_q": d._ac({"w": d.rect(5, 1, "n2412"),
                          "t": d.rect(1.5, 0.6, x=4.0, role="horizontal_tail")}, ref10)}[case]
    r = d.solve(m, {}, alpha, **kw)
    assert r["error"] is None
    assert abs(r["CL"]) <= 0.5 * 4 * math.pi * r["lifting_area"] / 10.0


# Q6 (round 4): twisted kinks and twisted unfolded roots become singular under spanwise
# refinement. ``presubdivided_wing`` drops panel stations only up to the mitre trim length, so
# the first kept station's trailing edge lies arbitrarily close to the kink section's (35° V-tail,
# θ −2°: TE gap 2.4 / 1.9 / 1.05 mm at 128 / 200 / 240 strips while the LE gap stays ~21 mm): the
# strip next to the kink is a sliver at the TE, and its collocation points approach the TE
# corners' trailing legs. V-tail CL 0.07191 (128) → 0.06997 (200, −2.7 %, κ₁ 4.1e4, unflagged) →
# 0.04745 (240, −34 %, flagged) → SolverError (320); the N5 winglet 0.46089 (128) → 0.34161
# (200, flagged) → SolverError (256). The untwisted V-tail converges monotonically to 240.
# Round 5 (implementer): Q6 fixed (strip floor in ``presubdivided_wing``); marker removed.
def test_q6_twisted_root_converges_or_is_flagged_under_refinement():
    """Requirement (accuracy policy, N3/N5 'monotone convergence' claim): CL at 200 strips within 0.5 % of
    128 strips, or the 200-strip result is flagged unvalidated (camber flag excluded)."""
    import verify_aero_r4_n3 as m

    a = run("asb.vlm", m.vtail("mirrored", -2.0), [fc(alpha_deg=4.0)],
            options={"spanwise_resolution": 128})
    b = run("asb.vlm", m.vtail("mirrored", -2.0), [fc(alpha_deg=4.0)],
            options={"spanwise_resolution": 200})
    ca, cb = scalar(a.values, "CL"), scalar(b.values, "CL")
    print(ca, cb, [f.code for f in b.flags])
    flagged = any(f.status == "unvalidated" and f.code != "asb.vlm_camber_discretisation"
                  for f in b.flags)
    assert abs(cb / ca - 1) <= 5e-3 or flagged


def test_d12_condition_flag_and_guard_catch_the_extreme_q6_lattices():
    """Characterisation. Round 5 (implementer), intended change: after the Q6 fix the V-tail's
    240- and 320-strip lattices are regular (formerly flagged / ``SolverError``), so they are
    returned unflagged within 0.5 % of 128 strips. The flag and the guard are exercised on the
    same singular mechanism in native AeroSandbox input (a twisted rectangle at fine spanwise
    resolution, θ −4°: flagged at 96 strips, strip/offset ratio 0.11 with κ₁ only 7e2; the guard
    raises at 256 strips, CL −684)."""
    import aerosandbox as asb
    import verify_aero_r4_n3 as m

    from aeroforge.solvers.base import SolverError

    ref = scalar(run("asb.vlm", m.vtail("mirrored", -2.0), [fc(alpha_deg=4.0)],
                     options={"spanwise_resolution": 128}).values, "CL")
    for n in (240, 320):
        o = run("asb.vlm", m.vtail("mirrored", -2.0), [fc(alpha_deg=4.0)],
                options={"spanwise_resolution": n})
        assert "asb.vlm_lattice_ill_conditioned" not in {f.code for f in o.flags}
        assert abs(scalar(o.values, "CL") / ref - 1) <= 5e-3

    af = asb.Airfoil("naca0012")
    xs = [asb.WingXSec(xyz_le=[0, y, 0], chord=1.0, twist=-4.0, airfoil=af) for y in (0.0, 5.0)]
    ap = asb.Airplane(wings=[asb.Wing(symmetric=True, xsecs=xs)], s_ref=10.0, c_ref=1.0,
                      b_ref=10.0, xyz_ref=[0.25, 0.0, 0.0])
    opts = {"chordwise_resolution": 4}
    o = run("asb.vlm", ap, [fc(alpha_deg=5.0)], options={**opts, "spanwise_resolution": 96})
    assert "asb.vlm_lattice_ill_conditioned" in {f.code for f in o.flags}
    with pytest.raises(SolverError, match="non-physical"):
        run("asb.vlm", ap, [fc(alpha_deg=5.0)], options={**opts, "spanwise_resolution": 256})
    assert DEG > 0


def test_d12_avl_r2_convergence_criterion_still_fails_as_specified():
    """E-D12.6: the AVL/XFOIL round-2 verifier's test (verify/avl-xfoil-r2,
    ``test_asb_vlm_cambered_wing_converges_under_chordwise_refinement``) cannot run on this branch
    (it needs the AVL adapter and its fixtures), so its two assertions are replayed on its exact
    wing (``doc(tail=False, fin=False, taper=False)``) through this branch's adapter: spanwise 4,
    chordwise 4/16/32, α 2°, with camber_normals='panel_mean' (AeroSandbox's rule, the
    default before adapter v7; the default 'collocation' converges, see
    verify_avl_xfoil_r2_crossval, whose D12 test runs the default and passes since then). The
    uncambered control converges (≤ 1 %); under panel_mean the cambered wing still changes by
    more than 1 % between 16 and 32. The camber flag, estimated against the camber the lattice
    meshes, is on at 4, 16 and 32 panels (at 32: +1.37 % still to come; CL does rise 0.33828 →
    0.34313 to 128, +1.43 %) and off at 64 and 128, where the result is also within 1 % of the
    mean-line (collocation) result (+0.33 %, +0.93 %), so no camber-definition flag either
    (#118 review: the estimate against the NACA mean line flagged 128 panels again)."""
    import verify_aero_r4_d12_lattice as lat

    def cl(foil, c):  # AeroSandbox's rule, the default before adapter v7 (#118)
        o = run("asb.vlm", lat.d12_wing(foil, True), [fc(V=30.0, alpha_deg=2.0)],
                options={"chordwise_resolution": c, "spanwise_resolution": 4,
                         "camber_normals": "panel_mean"},
                derivatives=False)
        return scalar(o.values, "CL"), {f.code for f in o.flags}

    cam = [cl("n2412", c) for c in (4, 16, 32, 64, 128)]
    flat = [cl("n0012", c) for c in (16, 32)]
    print("cambered", [round(x[0], 5) for x in cam], f"16→32 {cam[2][0] / cam[1][0] - 1:+.2%}",
          "flat", [round(x[0], 5) for x in flat])
    assert abs(flat[1][0] / flat[0][0] - 1) <= 0.01
    assert abs(cam[2][0] / cam[1][0] - 1) > 0.01
    assert all("asb.vlm_camber_discretisation" in f for _, f in cam[:3])
    assert not any(c in f for _, f in cam[3:]
                   for c in ("asb.vlm_camber_discretisation", "asb.vlm_camber_definition"))
    assert cam[4][0] / cam[2][0] - 1 > 0.01  # the flag at 32 was right: CL still moves
    o = run("asb.vlm", lat.d12_wing("n2412", True), [fc(V=30.0, alpha_deg=2.0)],
            options={"chordwise_resolution": 128, "spanwise_resolution": 4,
                     "camber_normals": "collocation"}, derivatives=False)
    assert abs(cam[4][0] / scalar(o.values, "CL") - 1) <= 0.01
