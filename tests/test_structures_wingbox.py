"""Wing-box sizing (aeroforge.analyses.structures.wingbox).

Pre-registered tolerances (fixed before the first run):

* Load balance (root shear = ∫L' − n g Σm; beam total = root shear): exact integrals of
  piecewise-linear/constant loads, 1e-11 relative.
* Inertia-relief fixed point is iterated to 1e-10 relative mass change, so quantities that
  compare the sizing demands with the final evaluation (margins, cap closed form, shear
  thickness optimality) are held to 1e-9 relative (margins ≥ −1e-9).
* Point/distributed-mass load increments: linear superposition, 1e-10 relative.
* Basic/additional decomposition of exactly linear data: 1e-12 relative.
* Box depth from a NACA 0012 section: 1e-4 relative (the airfoil is sampled from 400-point
  coordinates; linear interpolation there costs ≈ 1.5e-5 at x/c = 0.15).
* Spanwise-discretisation convergence (n = 10, 20, 40, 80): each element's section is taken
  at mid-element and sized for the worst load over the element, a first-order scheme, so
  pre-registered: successive differences of box mass and tip deflection decrease
  monotonically, observed order ≥ 0.8, and the node's error estimate |m(40) − m(20)| is
  within a factor 2 of the first-order Richardson estimate |m(40) − (2 m(80) − m(40))|.
"""

from __future__ import annotations

import math
from functools import cache

import numpy as np
import pytest

from aeroforge.analyses.structures import (
    BoxGeometry,
    DistributedMass,
    LoadCase,
    MaterialAllowables,
    PointMass,
    SpanLoadShape,
    WingBoxInputError,
    box_geometry_from_model,
    handbook_material,
    size_wing_box,
    typical_material,
)
from aeroforge.analyses.structures.materials import (
    HANDBOOK_MATERIALS,
    KSI,
    LB_PER_IN3,
    MATERIAL_KEY_ALIASES,
    TYPICAL_MATERIALS,
)
from aeroforge.analyses.structures.wingbox import G0, MESH_MERGE_REL, VON_MISES_SHEAR, box_section
from aeroforge.model import Aircraft, Material
from aeroforge.testing import example_aircraft_dict

B = 5.0  # half span, m
S_REF = 15.0
Q = 2500.0
MASS = 1000.0
TM = HANDBOOK_MATERIALS["al2024_t3_sheet_mil5j_b"]
MAT = MaterialAllowables(
    TM.density, TM.youngs_modulus, TM.shear_modulus, TM.yield_strength, TM.ultimate_strength,
    TM.shear_ultimate_strength,
)
CASES = (
    LoadCase("limit +", "limit", 3.8, Q),
    LoadCase("limit -", "limit", -1.52, Q),
    LoadCase("ult +", "ultimate", 5.7, Q),
)


def geometry(taper: bool = True, depth: float = 0.12) -> BoxGeometry:
    """Planar unswept-quarter-chord trapezoid, symmetric box ±depth/2·c at both spars."""
    c = np.array([2.0, 1.0]) if taper else np.array([1.5, 1.5])
    z = 0.5 * depth * c
    return BoxGeometry(
        y=np.array([0.0, B]), le_x=0.25 * (c[0] - c), chord=c, z_up_front=z, z_lo_front=-z,
        z_up_rear=z, z_lo_rear=-z, front_spar=0.15, rear_spar=0.6, sweep_box=0.0, dihedral=0.0,
    )


def span_load() -> SpanLoadShape:
    """Stations at multiples of B/10 (nodes of every uniform mesh with n divisible by 10);
    near-elliptic additional loading plus a wash-out basic loading."""
    y = np.arange(1, 10) * B / 10
    ell = np.sqrt(1 - (y / B) ** 2)
    b = ell / (np.sum(ell) * B / 10) * S_REF / 2
    a = 0.02 * (1 - 2 * y / B)
    cl = np.array([0.2, 0.8])
    return SpanLoadShape(y, np.array([a + c * b for c in cl]), cl, np.array([Q, Q]), S_REF)


@cache
def sized(n: int = 20, relief: bool = True, taper: bool = True):
    return size_wing_box(
        geometry(taper), MAT, span_load(), CASES, MASS, t_cover_min=8e-4, t_web_min=8e-4,
        n_elements=n, box_mass_relief=relief,
    )


# --- load balance -------------------------------------------------------------------------------
def test_root_shear_balances_lift_minus_relief():
    r = sized()
    for c in r.cases:
        assert c.beam.shear[0] == pytest.approx(c.lift_half - c.relief_half, rel=1e-11)
        assert c.beam.total_load == pytest.approx(c.beam.shear[0], rel=1e-11)
        assert c.relief_half == pytest.approx(c.case.load_factor * G0 * r.box_mass_half, rel=1e-11)
        # case C_L balances the aircraft weight n m g on the reference area
        assert c.CL == pytest.approx(c.case.load_factor * MASS * G0 / (Q * S_REF), rel=1e-14)


def test_lift_integral_matches_decomposition():
    """∫L' over the box = q(∫a + C_L ∫b) with L' constant inboard of the first station and
    linear to zero at the tip (exact piecewise-linear integral, computed independently)."""
    r = sized()
    sl = span_load()
    a, b, linear = sl.decomposition()
    assert linear
    for c in r.cases:
        lp = Q * (a + c.CL * b)
        yy = np.concatenate([[0.0], sl.y, [B]])
        ll = np.concatenate([[lp[0]], lp, [0.0]])
        assert c.lift_half == pytest.approx(float(np.sum(0.5 * (ll[1:] + ll[:-1]) * np.diff(yy))), rel=1e-11)


# --- sizing optimality --------------------------------------------------------------------------
def test_margins_non_negative_and_governing_case_zero():
    r = sized()
    margins = [c.min_margin_normal for c in r.cases]
    assert min(margins) >= -1e-9
    assert min(margins) <= 1e-9  # spar caps are active somewhere: some case governs exactly
    shear = [c.min_margin_shear for c in r.cases]
    assert min(shear) >= -1e-9


def test_cap_area_matches_symmetric_box_closed_form():
    """Doubly symmetric box (covers t_c, webs t_w, midline height h = d − t_c, width
    w = (x_rs − x_fs) c, four booms A): σ_max = |M| (h/2)/I with
    I = 2 w t_c (h/2)² + 2 t_w h³/12 + 4 A (h/2)². Every case's allowable on the symmetric
    section is min(F_t, F_c) = F_y (limit: F_y; ultimate: min(F_tu, F_y)), hence
    A = max(0, (|M|max h/(2 F_y) − I_walls)/h²)."""
    r = sized()
    geo = geometry()
    for j, ym in enumerate(r.y_mid):
        c = float(np.interp(ym, geo.y, geo.chord))
        tc, tw = r.t_cover[j], r.t_web[j]
        h = 0.12 * c - tc
        w = 0.45 * c
        i_walls = 2 * w * tc * (h / 2) ** 2 + 2 * tw * h**3 / 12
        m = max(max(abs(cr.beam.elem_max_moment[j]), abs(cr.beam.elem_min_moment[j])) for cr in r.cases)
        expect = max(0.0, (m * h / (2 * MAT.yield_strength) - i_walls) / h**2)
        assert r.cap_area[j] == pytest.approx(expect, rel=1e-9, abs=1e-9 * w * tc)


def test_shear_thicknesses_are_minimal():
    """Each wall group is at its minimum gauge or exactly at τ = τ_allow somewhere."""
    r = sized()
    for j, sec in enumerate(r.sections):
        need = np.zeros(2)  # covers, webs
        for c in r.cases:
            tau = VON_MISES_SHEAR * MAT.yield_strength if c.case.kind == "limit" else MAT.shear_ultimate
            smp = c.beam.elem_samples[j]
            for s, t in zip(smp["S"], smp["T_ref"], strict=True):
                q = sec.shear_flow(float(s), r.x_ref, float(t)).max_abs() / tau
                need = np.maximum(need, [max(q[0], q[2]), max(q[1], q[3])])
        assert r.t_cover[j] == pytest.approx(max(8e-4, need[0]), rel=1e-9)
        assert r.t_web[j] == pytest.approx(max(8e-4, need[1]), rel=1e-9)


# --- inertia relief and carried masses ----------------------------------------------------------
def test_inertia_relief_fixed_point():
    r = sized()
    assert r.relief_iterations >= 2
    rho_a = np.array([MAT.density * s.material_area for s in r.sections])
    np.testing.assert_allclose(r.mass_per_span, rho_a, rtol=1e-9)
    off = sized(relief=False)
    for c_on, c_off in zip(r.cases, off.cases, strict=True):
        assert c_off.relief_half == 0.0
        # relief unloads the wing for n > 0
        assert abs(c_on.beam.moment[0]) < abs(c_off.beam.moment[0])


def test_point_and_distributed_mass_increments():
    """Masses carried by the box (relief of the box itself off so that resizing does not move
    the loads): ΔS₀ = −n g m, ΔM₀ = −n g m y_m, ΔT₀(x_ref) = n g m (x_m − x_ref)."""
    geo = geometry()
    kw = dict(t_cover_min=8e-4, t_web_min=8e-4, n_elements=10, box_mass_relief=False)
    base = size_wing_box(geo, MAT, span_load(), CASES, MASS, **kw)
    x_ref = base.x_ref
    pm = PointMass(2.0, 35.0, x_ref + 0.4, "tank")
    dm = DistributedMass(1.0, 3.0, 6.0, x_ref - 0.1, "fuel")
    r = size_wing_box(geo, MAT, span_load(), CASES, MASS, point_masses=[pm], distributed_masses=[dm], **kw)
    for c0, c1 in zip(base.cases, r.cases, strict=True):
        ng = c0.case.load_factor * G0
        md = dm.mass_per_span * (dm.y_end - dm.y_start)
        y_d = 0.5 * (dm.y_start + dm.y_end)
        scale = abs(c0.beam.shear[0])
        assert c1.beam.shear[0] - c0.beam.shear[0] == pytest.approx(-ng * (pm.mass + md), rel=1e-10, abs=1e-10 * scale)
        assert c1.beam.moment[0] - c0.beam.moment[0] == pytest.approx(
            -ng * (pm.mass * pm.y + md * y_d), rel=1e-10, abs=1e-10 * abs(c0.beam.moment[0])
        )
        assert c1.beam.torque[0] - c0.beam.torque[0] == pytest.approx(
            ng * (pm.mass * (pm.x - x_ref) + md * (dm.x - x_ref)), rel=1e-10, abs=1e-10 * scale
        )
        assert c1.relief_half == pytest.approx(ng * (pm.mass + md), rel=1e-11)


def test_lift_ahead_of_shear_centre_twists_nose_up():
    r = sized()
    c = r.cases[0]
    assert c.case.load_factor > 0
    assert np.all(r.x_sc > r.x_ref)  # box centre is aft of the root quarter chord
    assert c.beam.twist[-1] > 0.0 and c.beam.deflection[-1] > 0.0


# --- convergence of the spanwise discretisation -------------------------------------------------
def test_spanwise_convergence_first_order():
    ns = (10, 20, 40, 80)
    res = [sized(n) for n in ns]
    for get in (lambda r: r.box_mass_half, lambda r: r.cases[0].beam.deflection[-1]):
        v = np.array([get(r) for r in res])
        d = np.abs(np.diff(v))
        assert d[1] < d[0] and d[2] < d[1], v
        orders = np.log2(d[:-1] / d[1:])
        assert np.all(orders >= 0.8), (v, orders)
    m = [r.box_mass_half for r in res]
    ratio = abs(m[2] - m[1]) / abs(m[2] - (2 * m[3] - m[2]))
    assert 0.5 <= ratio <= 2.0, ratio


# --- inputs -------------------------------------------------------------------------------------
def test_decomposition_recovers_basic_and_additional():
    y = np.linspace(0.3, 4.7, 12)
    a = 0.03 * np.cos(y)
    b = 1.0 + 0.1 * y
    cl = np.array([0.1, 0.45, 0.9])
    sl = SpanLoadShape(y, np.array([a + c * b for c in cl]), cl, np.full(3, 900.0), 10.0)
    a2, b2, linear = sl.decomposition()
    assert linear
    np.testing.assert_allclose(a2, a, rtol=1e-12, atol=1e-12 * np.max(np.abs(a)))
    np.testing.assert_allclose(b2, b, rtol=1e-12)
    one = SpanLoadShape(y, [0.5 * b], [0.5], [900.0], 10.0)
    a1, b1, lin1 = one.decomposition()
    assert not lin1 and np.all(a1 == 0.0)
    np.testing.assert_allclose(b1, b, rtol=1e-14)
    with pytest.raises(ValueError):
        SpanLoadShape(y[::-1], [b], [0.5], [900.0], 10.0)


def test_box_geometry_from_model_naca0012():
    """Horizontal tail of the example (NACA 0012, sections y = 0 and 1.7 m): the depth at
    x/c is 2 y_t c with y_t = 5t(0.2969√x − 0.1260x − 0.3516x² + 0.2843x³ − 0.1015x⁴)
    (open trailing edge; coefficients as printed in [NASA-TM4741] p. 3), t = 0.12."""
    ac = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
    wing = ac["geometry"]["wings"]["htail"]
    geo = box_geometry_from_model(wing, ac["airfoils"], 0.15, 0.6)

    def yt(x):
        return 5 * 0.12 * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)

    for k, s in enumerate(wing["sections"]):
        c, z0 = s["chord"], s["leading_edge"][2]
        assert geo.y[k] == s["leading_edge"][1] and geo.chord[k] == c
        for x, up, lo in ((0.15, geo.z_up_front, geo.z_lo_front), (0.6, geo.z_up_rear, geo.z_lo_rear)):
            assert up[k] - z0 == pytest.approx(yt(x) * c, rel=1e-4)
            assert lo[k] - z0 == pytest.approx(-yt(x) * c, rel=1e-4)
    assert geo.dihedral == 0.0
    # cut at a root station: interpolated root, original tip
    cut = box_geometry_from_model(wing, ac["airfoils"], 0.15, 0.6, root_y=0.5)
    assert cut.root == 0.5 and cut.tip == geo.tip
    assert cut.chord[0] == pytest.approx(np.interp(0.5, geo.y, geo.chord), rel=1e-14)
    with pytest.raises(ValueError):
        box_geometry_from_model(ac["geometry"]["wings"]["vtail"], ac["airfoils"], 0.15, 0.6)


def test_box_section_layout():
    geo = geometry()
    sec = box_section(geo, 0.0, 1e-3, 2e-3, 1e-4)
    assert sec.signed_enclosed_area > 0  # counter-clockwise in x–z
    assert sec.enclosed_area == pytest.approx(0.9 * (0.24 - 1e-3), rel=1e-12)
    with pytest.raises(ValueError):
        box_section(geo, 0.0, 0.25, 2e-3, 0.0)  # covers thicker than the box depth


# --- materials ----------------------------------------------------------------------------------
def test_typical_materials_transcribed_values():
    """MIL-HDBK-5J values (2024-T3 sheet, Table 3.2.3.0(b1); 7075-T6 sheet, Table 3.7.6.0(b1))
    converted with 1 ksi = 6.894757293168e6 Pa, 1 lb/in³ = 27679.9047102 kg/m³."""
    ksi, lbin3 = 6.894757293168e6, 27679.9047102
    assert KSI == pytest.approx(ksi, rel=1e-12)
    assert LB_PER_IN3 == pytest.approx(lbin3, rel=1e-10)
    for key, ftu, fy, e, g, w in (
        ("al2024_t3_sheet_mil5j_b", 65, 40, 10.5e3, 4.0e3, 0.100),
        ("al7075_t6_sheet_mil5j_b", 80, 71, 10.3e3, 3.9e3, 0.101),
    ):
        m = Material.model_validate(handbook_material(key))
        assert m.ultimate_strength == pytest.approx(ftu * ksi, rel=1e-12)
        assert m.yield_strength == pytest.approx(fy * ksi, rel=1e-12)
        assert m.youngs_modulus == pytest.approx(e * ksi, rel=1e-12)
        assert m.shear_modulus == pytest.approx(g * ksi, rel=1e-12)
        assert m.density == pytest.approx(w * lbin3, rel=1e-10)
        # issue #86: the values are MIL-HDBK-5J B-basis allowables, and the source says so
        assert m.source.startswith("MIL-HDBK-5J B-basis allowables: ")
        assert "typical" not in m.source.lower()
        assert m.source.count("MIL-HDBK-5J") == 1 and m.source.count("B-basis") == 1
    with pytest.raises(KeyError):
        handbook_material("unobtainium")


def test_material_key_aliases_keep_the_earlier_names():
    """Issue #86: the earlier keys and names still resolve, to the same entries."""
    assert sorted(HANDBOOK_MATERIALS) == ["al2024_t3_sheet_mil5j_b", "al7075_t6_sheet_mil5j_b"]
    for old, new in (("al2024_t3_sheet", "al2024_t3_sheet_mil5j_b"),
                     ("al7075_t6_sheet", "al7075_t6_sheet_mil5j_b")):
        assert MATERIAL_KEY_ALIASES[old] == new
        assert typical_material(old) == handbook_material(new) == typical_material(new)
        assert old in TYPICAL_MATERIALS and TYPICAL_MATERIALS[old] is HANDBOOK_MATERIALS[new]
    assert list(TYPICAL_MATERIALS) == list(HANDBOOK_MATERIALS)  # each entry listed once
    with pytest.raises(KeyError):
        typical_material("unobtainium")


# --- input validation and reported quantities (verification findings SV-5, SV-6, SV-7) ---------
def _size(**kw):
    args = {"t_cover_min": 8e-4, "t_web_min": 8e-4, "n_elements": 10}
    cases = kw.pop("cases", CASES)
    args.update(kw)
    return size_wing_box(geometry(), MAT, span_load(), cases, MASS, **args)


@pytest.mark.parametrize("kw,field", [
    ({"cases": ()}, "cases"),
    ({"cases": (LoadCase("x", "limit", 3.8, 0.0),)}, "cases[0].dynamic_pressure"),
    ({"cases": (CASES[0], LoadCase("x", "limit", 3.8, -Q))}, "cases[1].dynamic_pressure"),
    ({"cases": (LoadCase("x", "limit", 3.8, math.nan),)}, "cases[0].dynamic_pressure"),
    ({"cases": (LoadCase("x", "limit", math.inf, Q),)}, "cases[0].load_factor"),
    ({"cases": (LoadCase("x", "proof", 3.8, Q),)}, "cases[0].kind"),
    ({"cm_ac": math.nan}, "cm_ac"),
    ({"lift_chord_fraction": math.nan}, "lift_chord_fraction"),
    ({"lift_chord_fraction": 1.5}, "lift_chord_fraction"),
    ({"point_masses": [PointMass(2.0, 30.0, math.nan)]}, "point_masses[0].x"),
    ({"point_masses": [PointMass(2.0, math.nan)]}, "point_masses[0].mass"),
    ({"point_masses": [PointMass(2.0, 1.0), PointMass(6.0, 1.0)]}, "point_masses[1].y"),
    ({"distributed_masses": [DistributedMass(1.0, 2.0, math.nan)]}, "distributed_masses[0].mass_per_span"),
    ({"distributed_masses": [DistributedMass(1.0, 2.0, 3.0, math.inf)]}, "distributed_masses[0].x"),
    ({"n_elements": 0}, "n_elements"),
    ({"n_elements": 2.5}, "n_elements"),
    ({"t_cover_min": 0.0}, "t_cover_min"),
    ({"cap_area_min": math.nan}, "cap_area_min"),
])
def test_invalid_inputs_raise_a_typed_error_naming_the_field(kw, field):
    with pytest.raises(WingBoxInputError) as e:
        _size(**kw)
    assert e.value.field == field
    assert isinstance(e.value, ValueError) and str(e.value).startswith(field + ":")


def test_root_cut_lift_is_the_lift_the_beam_carries():
    """SV-5: box root cut at y = 1.2 m with strips at 0.5 and 1.0 m inboard of it.
    lift_half = ∫ L' over [1.2, B] of the piecewise-linear loading (computed independently),
    and root shear = lift_half − relief_half (1e-11)."""
    y0 = 1.2
    c = 2.0 - np.array([y0, B]) / B
    z = 0.06 * c
    geo = BoxGeometry(y=np.array([y0, B]), le_x=0.25 * (2.0 - c), chord=c, z_up_front=z,
                      z_lo_front=-z, z_up_rear=z, z_lo_rear=-z, front_spar=0.15,
                      rear_spar=0.6, sweep_box=0.0, dihedral=0.0)
    sl = span_load()
    r = size_wing_box(geo, MAT, sl, CASES, MASS, t_cover_min=8e-4, t_web_min=8e-4, n_elements=20)
    a, b, _ = sl.decomposition()
    for cr in r.cases:
        lp = Q * (a + cr.CL * b)
        yy = np.concatenate([sl.y, [B]])
        ll = np.concatenate([lp, [0.0]])
        l0 = float(np.interp(y0, yy, ll))
        keep = yy > y0
        yc = np.concatenate([[y0], yy[keep]])
        lc = np.concatenate([[l0], ll[keep]])
        lift = float(np.sum(0.5 * (lc[1:] + lc[:-1]) * np.diff(yc)))
        assert cr.lift_half == pytest.approx(lift, rel=1e-11)
        assert cr.beam.shear[0] == pytest.approx(cr.lift_half - cr.relief_half, rel=1e-11)


def test_point_mass_merged_into_a_mesh_node_is_applied_at_that_node():
    """SV-7: a point mass 0.3 MESH_MERGE_REL of the span from a node of the n = 10 mesh is
    applied at the node: ΔS₀ = −n g m and ΔM₀ = −n g m (y_node − y_root), 1e-10."""
    y_node = 2.0
    y = y_node + 0.3 * MESH_MERGE_REL * B
    base = _size(box_mass_relief=False)
    r = _size(point_masses=[PointMass(y, 30.0, 1.0)], box_mass_relief=False)
    assert y_node in r.y_nodes and y not in r.y_nodes
    for cb, c in zip(base.cases, r.cases, strict=True):
        ng = c.case.load_factor * G0
        assert c.beam.shear[0] - cb.beam.shear[0] == pytest.approx(-ng * 30.0, rel=1e-10)
        assert c.beam.moment[0] - cb.beam.moment[0] == pytest.approx(-ng * 30.0 * y_node, rel=1e-10)
