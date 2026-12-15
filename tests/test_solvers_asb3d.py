"""AeroSandbox 3-D adapters: symmetry, invariances, derivative signs, sign-convention mapping.

Applies to asb.vlm and asb.aerobuildup (and asb.liftingline where it supports the feature).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from aero_checks import run
from aero_geometry import CONTROL_SURFACES, conventional_airplane, rectangular_wing_airplane

from aeroforge.solvers import SolverInputError
from aeroforge.solvers.aero._asb import infer_binding

R = math.radians
METHODS = ("asb.vlm", "asb.aerobuildup", "asb.liftingline")
FAST = {"asb.vlm": {"spanwise_resolution": 4, "chordwise_resolution": 4},
        "asb.aerobuildup": {}, "asb.liftingline": {"spanwise_resolution": 4}}
LAT = ("CY", "Cl", "Cn")
LON = ("CL", "CD", "Cm")


@pytest.fixture(scope="module")
def airplane():
    return conventional_airplane()


@pytest.mark.parametrize("aid", METHODS)
def test_planar_symmetric_wing_zero_lateral_at_zero_beta(aid):
    ap = rectangular_wing_airplane(n_sections=2)
    out = run(aid, ap, [{"velocity": 30, "alpha": R(a)} for a in (0.0, 5.0)], options=FAST[aid])
    for k in LAT:
        # Exact mirror symmetry → lateral coefficients are round-off only: 1e-10 absolute.
        np.testing.assert_allclose(out[k], 0.0, atol=1e-10)


# AeroBuildup is exactly mirror-symmetric only without its Mach path (see
# test_aerobuildup_sideslip_asymmetry_characterisation); test the symmetry there.
SYM_OPTS = {**FAST, "asb.aerobuildup": {"include_wave_drag": False}}


@pytest.mark.parametrize("aid", METHODS)
def test_mirror_symmetry_in_beta(aid, airplane):
    # The configuration is symmetric about the xz plane (fin on the centreline), so
    # β → −β flips CY, Cl, Cn and leaves CL, CD, Cm unchanged. Tolerance 1e-9 relative to the
    # coefficient scale (round-off in mirrored meshes / sums).
    out = run(aid, airplane, [{"velocity": 40, "alpha": R(3), "beta": R(b)} for b in (4.0, -4.0)],
              options=SYM_OPTS[aid])
    for k in LAT:
        assert out[k][0] == pytest.approx(-out[k][1], abs=1e-9)
        assert abs(out[k][0]) > 1e-4  # non-trivial
    for k in LON:
        assert out[k][0] == pytest.approx(out[k][1], rel=1e-9, abs=1e-12)


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_mirror_symmetry_in_roll_and_yaw_rate(aid, airplane):
    conds = [{"velocity": 40, "alpha": R(3), "p": s * 0.2, "r": s * 0.1} for s in (1.0, -1.0)]
    out = run(aid, airplane, conds, options=SYM_OPTS[aid])
    for k in LAT:
        assert out[k][0] == pytest.approx(-out[k][1], abs=1e-9)
    for k in LON:
        assert out[k][0] == pytest.approx(out[k][1], rel=1e-9, abs=1e-12)


@pytest.mark.parametrize("aid", METHODS)
def test_reference_point_transfer_lever_arm(aid, airplane):
    # Moving the moment reference aft by Δx (structural +x) at zero rates:
    #   M2 = M1 + (r1 − r2)×F,  r1 − r2 = (+Δx, 0, 0) in body axes, F_b = qS·C_sbᵀ[−CD, CY, −CL]
    #   ⇒ Cm2 = Cm1 + (Δx/c̄)(CL cos α + CD sin α),  Cn2 = Cn1 + (Δx/b) CY,  Cl2 = Cl1,
    # forces unchanged. Exact identity → tolerance 1e-9 (round-off).
    a = R(5)
    cond = [{"velocity": 40, "alpha": a, "beta": R(3)}]
    o1 = run(aid, {"airplane": airplane, "moment_ref_struct": [0.25, 0, 0]}, cond, options=FAST[aid])
    dx = 0.8
    o2 = run(aid, {"airplane": airplane, "moment_ref_struct": [0.25 + dx, 0, 0]}, cond,
             options=FAST[aid])
    c, b = airplane.c_ref, airplane.b_ref
    for k in ("CL", "CD", "CY"):
        assert o2[k][0] == pytest.approx(o1[k][0], rel=1e-9)
    assert o2["Cl"][0] == pytest.approx(o1["Cl"][0], rel=1e-9, abs=1e-12)
    # AeroBuildup applies its induced drag at the reference point (no lever arm): that force,
    # F_i = −qS·CDi·[cα cβ, sβ, sα cβ] (body), must be removed from the transfer. Characterises
    # a documented limitation; exact identity.
    cdi = o1["CD_induced"][0] if aid == "asb.aerobuildup" else 0.0
    cm_pred = o1["Cm"][0] + dx / c * (o1["CL"][0] * math.cos(a) + o1["CD"][0] * math.sin(a)
                                      - cdi * math.sin(a) * math.cos(R(3)))
    assert o2["Cm"][0] == pytest.approx(cm_pred, rel=1e-9, abs=1e-12)
    cn_pred = o1["Cn"][0] + dx / b * (o1["CY"][0] + cdi * math.sin(R(3)))
    assert o2["Cn"][0] == pytest.approx(cn_pred, rel=1e-9, abs=1e-12)
    if aid == "asb.aerobuildup":  # the effect is real, not round-off
        rigid = o1["Cm"][0] + dx / c * (o1["CL"][0] * math.cos(a) + o1["CD"][0] * math.sin(a))
        assert abs(o2["Cm"][0] - rigid) > 1e-4


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_whole_configuration_translation_invariance_with_rates(aid, airplane):
    # Translating geometry and moment reference together must not change anything, including
    # rate effects (checks that rates act about the reference point, not the geometry origin —
    # AeroSandbox's VLM uses the origin, the adapter shifts the configuration). 1e-9 relative.
    import copy

    shifted = copy.deepcopy(airplane)
    d = np.array([3.0, 0.0, -1.0])
    shifted.wings = [w.translate(d) for w in shifted.wings]
    cond = [{"velocity": 40, "alpha": R(4), "beta": R(2), "p": 0.3, "q": 0.2, "r": -0.1}]
    o1 = run(aid, {"airplane": airplane, "moment_ref_struct": [0.4, 0, 0]}, cond, options=FAST[aid])
    o2 = run(aid, {"airplane": shifted, "moment_ref_struct": list(np.array([0.4, 0, 0]) + d)},
             cond, options=FAST[aid])
    for k in LON + LAT:
        assert o2[k][0] == pytest.approx(o1[k][0], rel=1e-9, abs=1e-12), k


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_derivative_signs_conventional_tail(aid):
    fwd = conventional_airplane(x_cg=0.25)
    out = run(aid, fwd, [{"velocity": 40, "alpha": R(2)}], derivatives=True, options=FAST[aid])
    g = {k: float(v[0]) for k, v in out.values.items() if np.ndim(v) == 1 and len(v) == 1}
    assert g["x_np_struct"] > 0.25  # CG ahead of neutral point …
    assert g["Cm_alpha"] < 0  # … ⇒ statically stable
    assert g["CL_alpha"] > 0
    assert g["Cn_beta"] > 0  # weathercock stability from the fin
    assert g["CY_beta"] < 0
    assert g["Cl_beta"] < 0  # 3° dihedral
    assert g["Cl_p"] < 0 and g["Cm_q"] < 0 and g["Cn_r"] < 0  # damping
    # CG moved behind the neutral point ⇒ Cm_alpha > 0 (NP invariance itself is tested in
    # test_neutral_point_independent_of_reference_vlm).
    aft = conventional_airplane(x_cg=g["x_np_struct"] + 0.5)
    o2 = run(aid, aft, [{"velocity": 40, "alpha": R(2)}], derivatives=True,
             derivative_vars=["alpha"], options=FAST[aid])
    assert o2["Cm_alpha"][0] > 0


def test_neutral_point_independent_of_reference_vlm():
    # With rigid moment transfer, x_np = x_ref − Cm_α c̄/CN_α is exactly invariant; the only
    # error is central-difference truncation O(h²) ≈ 1e-6 → tolerance 1e-4·c̄.
    xs = []
    for x_cg in (0.25, 2.0):
        o = run("asb.vlm", conventional_airplane(x_cg=x_cg), [{"velocity": 40, "alpha": R(4)}],
                derivatives=True, derivative_vars=["alpha"], options=FAST["asb.vlm"])
        xs.append(o["x_np_struct"][0])
    assert xs[1] == pytest.approx(xs[0], abs=1e-4 * conventional_airplane().c_ref)


def test_neutral_point_reference_dependence_aerobuildup_characterisation():
    # AeroBuildup's induced drag acts at the reference (see lever-arm test), so moving the
    # reference by Δx changes Cm_α by (Δx/c̄)(CN_α − ∂(CDi sin α)/∂α) instead of (Δx/c̄)CN_α.
    # Predicted NP shift: Δx · ∂(CDi sin α)/∂α / CN_α (β = 0); tolerance 1e-4·c̄ (FD truncation).
    a, h, dx = R(4), 1e-3, 1.75
    o = []
    for x_cg in (0.25, 0.25 + dx):
        o.append(run("asb.aerobuildup", conventional_airplane(x_cg=x_cg),
                     [{"velocity": 40, "alpha": a}], derivatives=True, derivative_vars=["alpha"]))
    pm = run("asb.aerobuildup", conventional_airplane(),
             [{"velocity": 40, "alpha": a + s * h} for s in (1, -1)])
    d_cdi_sin = (pm["CD_induced"][0] * math.sin(a + h)
                 - pm["CD_induced"][1] * math.sin(a - h)) / (2 * h)
    shift = o[1]["x_np_struct"][0] - o[0]["x_np_struct"][0]
    assert shift == pytest.approx(dx * d_cdi_sin / o[0]["CN_alpha"][0],
                                  abs=1e-4 * conventional_airplane().c_ref)
    assert abs(shift) > 1e-3  # a real, documented effect


def test_aerobuildup_sideslip_asymmetry_characterisation(airplane):
    # Upstream defect (AeroSandbox 4.2.10 aero_buildup.py): the mirrored half's sweep uses the
    # right half's quarter-chord direction; it enters only through the normal Mach number.
    # With include_wave_drag=False (Mach 0 to NeuralFoil) symmetry is exact; with it, a small
    # asymmetry remains on this tapered/swept configuration.
    conds = [{"velocity": 40, "alpha": R(3), "beta": R(b)} for b in (4.0, -4.0)]
    on = run("asb.aerobuildup", airplane, conds, options={"include_wave_drag": True})
    off = run("asb.aerobuildup", airplane, conds, options={"include_wave_drag": False})
    assert off["CL"][0] == off["CL"][1]
    assert on["CL"][0] != on["CL"][1]
    assert abs(on["CL"][0] / on["CL"][1] - 1) < 1e-3  # small at M ≈ 0.12


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_fin_provides_directional_stability(aid):
    ap = conventional_airplane()
    nofin = conventional_airplane()
    nofin.wings = [w for w in nofin.wings if w.name != "fin"]
    c = [{"velocity": 40, "alpha": R(2)}]
    kw = {"derivatives": True, "derivative_vars": ["beta"], "options": FAST[aid]}
    assert run(aid, ap, c, **kw)["Cn_beta"][0] > run(aid, nofin, c, **kw)["Cn_beta"][0]


@pytest.mark.parametrize("aid", ("asb.vlm", "asb.aerobuildup"))
def test_central_difference_step_insensitivity(aid, airplane):
    # Central differences have O(h²) truncation error: halving h changes a smooth derivative by
    # ≈ ¾ of the error at h. Require |D(h) − D(h/2)| ≤ 1e-3·|D| for CL_alpha and Cm_q.
    c = [{"velocity": 40, "alpha": R(2)}]
    vals = []
    for h in (2e-3, 1e-3):
        o = run(aid, airplane, c, derivatives=True, derivative_vars=["alpha", "q"],
                steps={"alpha": h, "q": h}, options=FAST[aid])
        vals.append((o["CL_alpha"][0], o["Cm_q"][0]))
    for i in range(2):
        assert vals[1][i] == pytest.approx(vals[0][i], rel=1e-3)


@pytest.mark.parametrize("aid", METHODS)
def test_coefficients_agree_with_aerosandbox_own_keys(aid, airplane):
    # Plumbing: AeroForge CL (stability) = AeroSandbox CL (wind lift); body Cl/Cm/Cn equal;
    # AeroForge CY_wind = AeroSandbox CY (documented as wind axes). Same numbers through two
    # paths → 1e-12 relative.
    import aerosandbox as asb

    from aeroforge.solvers.aero._asb import FlightCondition, Reference, op_point, shift_airplane

    fc = FlightCondition(velocity=40, alpha=R(5), beta=R(6))
    # asb.vlm with AeroSandbox's own panel-normal rule, so that both paths solve one lattice
    # (the adapter's default camber_normals='collocation' turns the normals, adapter v7)
    opts = {**FAST[aid], **({"camber_normals": "panel_mean"} if aid == "asb.vlm" else {})}
    out = run(aid, airplane, [fc], options=opts)
    ap0 = shift_airplane(airplane, Reference.from_airplane(airplane))
    cls = {"asb.vlm": asb.VortexLatticeMethod, "asb.aerobuildup": asb.AeroBuildup,
           "asb.liftingline": asb.LiftingLine}[aid]
    kw = {"asb.vlm": dict(spanwise_resolution=4, chordwise_resolution=4),
          "asb.aerobuildup": dict(model_size="large"),
          "asb.liftingline": dict(model_size="large", spanwise_resolution=4)}[aid]
    ref = cls(airplane=ap0, op_point=op_point(fc), xyz_ref=[0, 0, 0], **kw).run()
    for ours, theirs in (("CL", "CL"), ("Cl", "Cl"), ("Cm", "Cm"), ("Cn", "Cn"),
                         ("CY_wind", "CY"), ("CD_wind", "CD")):
        assert out[ours][0] == pytest.approx(float(np.ravel(ref[theirs])[0]), rel=1e-12, abs=1e-14)
    # body CY differs from wind CY at β ≠ 0 (the reason AeroForge recomputes it)
    assert abs(out["CY"][0] - out["CY_wind"][0]) > 1e-4


def test_asb_control_sign_mapping_explicit(airplane):
    # AeroSandbox: ControlSurface.deflection is "downwards-positive" in the section frame. For
    # elevator and the right aileron that is TE down = AeroForge positive. For a fin built
    # root→tip along +z the section normal is −y, so AeroSandbox-positive moves the TE to +y
    # (right) while AeroForge rudder δr > 0 is TE left: the gain must be negative.
    gains = {r: infer_binding(airplane, r, CONTROL_SURFACES[r]).gain_deg_per_rad
             for r in CONTROL_SURFACES}
    assert gains["elevator"] == pytest.approx(180 / math.pi)
    assert gains["aileron"] == pytest.approx(180 / math.pi)
    assert gains["rudder"] == pytest.approx(-180 / math.pi)


@pytest.mark.parametrize("aid", ("asb.aerobuildup", "asb.liftingline"))
def test_control_derivative_signs_follow_conventions(aid, airplane):
    # docs/conventions.md: Cm_δe < 0, Cl_δa < 0, Cn_δr < 0 (and CY_δr > 0: TE-left rudder pushes
    # the fin to the right). Central difference over ±5°.
    c = [{"velocity": 40, "alpha": R(2)}]
    d = {}
    for role in ("elevator", "aileron", "rudder"):
        o = [run(aid, airplane, c, control_surfaces=CONTROL_SURFACES, controls={role: s * R(5)},
                 options=FAST[aid]) for s in (1, -1)]
        d[role] = {k: (o[0][k][0] - o[1][k][0]) / R(10) for k in ("CL", "CY", "Cl", "Cm", "Cn")}
    assert d["elevator"]["Cm"] < 0 and d["elevator"]["CL"] > 0
    assert d["aileron"]["Cl"] < 0
    assert d["rudder"]["Cn"] < 0 and d["rudder"]["CY"] > 0


def test_vlm_rejects_control_deflections(airplane):
    with pytest.raises(SolverInputError, match="does not model control-surface"):
        run("asb.vlm", airplane, [{"velocity": 40}], control_surfaces=CONTROL_SURFACES,
            controls={"elevator": R(5)})


def test_liftingline_rejects_rates_and_reports_nan_rate_derivatives(airplane):
    with pytest.raises(SolverInputError, match="body rates"):
        run("asb.liftingline", airplane, [{"velocity": 40, "q": 0.1}])
    o = run("asb.liftingline", airplane, [{"velocity": 40, "alpha": R(2)}], derivatives=True,
            options=FAST["asb.liftingline"])
    assert math.isnan(o["Cm_q"][0]) and math.isfinite(o["Cm_alpha"][0])
    assert any("rate derivatives" in w for w in o.warnings)


def test_vlm_warns_fuselage_and_domain():
    import aerosandbox as asb

    ap = rectangular_wing_airplane()
    ap.fuselages = [asb.Fuselage(xsecs=[asb.FuselageXSec(xyz_c=[x, 0, 0], radius=0.2)
                                        for x in (-1, 0, 2)])]
    o = run("asb.vlm", ap, [{"velocity": 150, "alpha": R(14)}], options=FAST["asb.vlm"])
    assert any("ignores fuselages" in w for w in o.warnings)
    assert {w.variable for w in o.domain_warnings} == {"alpha", "mach"}


def test_input_errors(airplane):
    with pytest.raises(SolverInputError):
        run("asb.vlm", "not an airplane", [{"velocity": 40}])
    with pytest.raises(SolverInputError):
        run("asb.vlm", airplane, [])
    with pytest.raises(SolverInputError):
        run("asb.vlm", airplane, [{"velocity": -1}])
    with pytest.raises(SolverInputError):
        run("asb.aerobuildup", airplane, [{"velocity": 40}], controls={"elevator": 0.1})
    with pytest.raises(SolverInputError):
        run("asb.aerobuildup", airplane, [{"velocity": 40}],
            control_surfaces={"rudder": ["elevator"]})
