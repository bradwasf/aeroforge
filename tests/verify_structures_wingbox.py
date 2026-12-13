"""Independent verification of the wing-box sizing (``size_wing_box``) and the
``structures.wing_box`` node: loads, sized-section re-check, deflection, twist, mass,
validation. The convergence and error-estimate checks (W7, W8) are in
tests/verify_structures_wingbox_convergence.py.

Pre-registered in validation/reports/structures-verification.md Part 1 §1.5 before any of these
tests was run. Oracles (tests/_verify_structures_oracles.py): O-load (exact rational
reconstruction of the loads from the span-load data), O-green / O-flow / O-warp on each sized
section, O-poly for deflection and twist. Tolerances: 1e-11 loads, 1e-12 section stiffness and
mass, 1e-10 deflection/twist from per-element data, 1e-9 sizing optimality.
"""

from __future__ import annotations

import itertools
import math
from fractions import Fraction as F
from functools import cache

import numpy as np
import pytest
from _verify_structures_oracles import ThinCell, cantilever, peval

from aeroforge.analyses.nodes import WingBoxNode
from aeroforge.analyses.structures import (
    HANDBOOK_MATERIALS,
    BoxGeometry,
    LoadCase,
    MaterialAllowables,
    PointMass,
    SpanLoadShape,
    size_wing_box,
)
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec

G0 = F("9.80665")  # standard gravity (exact by definition)
B = 5.0
S_REF = 15.0
Q = 2500.0
MASS = 1000.0
TM = HANDBOOK_MATERIALS["al2024_t3_sheet_mil5j_b"]
MAT = MaterialAllowables(TM.density, TM.youngs_modulus, TM.shear_modulus, TM.yield_strength,
                         TM.ultimate_strength, TM.shear_ultimate_strength)
CASES = (
    LoadCase("limit +", "limit", 3.8, Q),
    LoadCase("limit -", "limit", -1.52, Q),
    LoadCase("ult +", "ultimate", 5.7, Q),
)
TMIN = 8e-4


def geometry(root: float = 0.0) -> BoxGeometry:
    """Case (A): planar trapezoid, chord 2 → 1 m over 5 m, symmetric 12 % box at 15–60 %
    chord (quarter-chord line straight). ``root`` > 0 gives case (C): the same wing cut at
    y = root."""
    y = np.array([root, B])
    c = 2.0 - y / B
    z = 0.06 * c
    return BoxGeometry(y=y, le_x=0.25 * (2.0 - c), chord=c, z_up_front=z, z_lo_front=-z,
                       z_up_rear=z, z_lo_rear=-z, front_spar=0.15, rear_spar=0.6,
                       sweep_box=0.0, dihedral=0.0)


def span_load(off_grid: bool = False) -> SpanLoadShape:
    y = 0.25 + B * (np.arange(31) + 0.37) / 31 * 0.95 if off_grid else np.arange(1, 10) * B / 10
    ell = np.sqrt(1 - (y / (B + 0.01)) ** 2)
    b = ell / (np.sum(ell) * B / len(y)) * S_REF / 2
    a = 0.02 * (1 - 2 * y / B)
    cl = np.array([0.2, 0.8])
    return SpanLoadShape(y, np.array([a + c * b for c in cl]), cl, np.array([Q, Q]), S_REF)


@cache
def sized(n: int = 20, root: float = 0.0, off_grid: bool = False):
    return size_wing_box(geometry(root), MAT, span_load(off_grid), CASES, MASS,
                         t_cover_min=TMIN, t_web_min=TMIN, n_elements=n)


# --------------------------------------------------------------------------------------------
# O-load
# --------------------------------------------------------------------------------------------
def exact_fit(sl: SpanLoadShape):
    """Two conditions: b = (c₂ − c₁)/(C_L2 − C_L1), a = c₁ − C_L1 b, per strip, exact."""
    c1, c2 = sl.cl_c
    L1, L2 = (F(v) for v in sl.CL)
    b = [(F(x2) - F(x1)) / (L2 - L1) for x1, x2 in zip(c1, c2, strict=True)]
    a = [F(x1) - L1 * bb for x1, bb in zip(c1, b, strict=True)]
    return a, b


def lift_pieces(geo: BoxGeometry, sl: SpanLoadShape, case: LoadCase):
    """(yy, ll) breakpoints of the documented piecewise-linear L' (constant inboard of the
    first strip, linear to zero at the tip), exact; and C_L."""
    a, b = exact_fit(sl)
    q = F(case.dynamic_pressure)
    CL = F(case.load_factor) * F(MASS) * G0 / (q * F(sl.reference_area))
    tip, root = F(geo.tip), F(geo.root)
    yy = [F(v) for v in sl.y if F(v) < tip] + [tip]
    ll = [q * (aa + CL * bb) for v, aa, bb in zip(sl.y, a, b, strict=True) if F(v) < tip] + [F(0)]
    if yy[0] > root:
        yy, ll = [root, *yy], [ll[0], *ll]
    return yy, ll, CL


def lift_poly(yy, ll, a, b):
    """Linear L' on [a, b] (inside one piece) as a polynomial in y."""
    for k in range(len(yy) - 1):
        if yy[k] <= a and b <= yy[k + 1]:
            s = (ll[k + 1] - ll[k]) / (yy[k + 1] - yy[k])
            return [ll[k] - s * yy[k], s]
    raise AssertionError("element straddles a lift breakpoint")


def lift_integral(yy, ll, lo, hi):
    """∫_lo^hi L' dy, exact (L' as interpolated, constant extension below yy[0])."""
    tot = F(0)
    pts = sorted({lo, hi, *[v for v in yy if lo < v < hi]})
    for a, b in itertools.pairwise(pts):
        def val(y):
            if y <= yy[0]:
                return ll[0]
            for k in range(len(yy) - 1):
                if yy[k] <= y <= yy[k + 1]:
                    return ll[k] + (ll[k + 1] - ll[k]) * (y - yy[k]) / (yy[k + 1] - yy[k])
            raise AssertionError
        tot += (val(a) + val(b)) / 2 * (b - a)
    return tot


def cell(sec) -> ThinCell:
    return ThinCell([(F(x), F(z)) for x, z in sec.nodes], [F(t) for t in sec.thickness],
                    [F(b) for b in sec.booms])


@cache
def cells(n=20, root=0.0, off_grid=False):
    return [cell(s) for s in sized(n, root, off_grid).sections]


def oracle_case(r, k: int, geo: BoxGeometry, sl: SpanLoadShape, cl_cells):
    case = r.cases[k].case
    yy, ll, CL = lift_pieces(geo, sl, case)
    y = [F(v) for v in r.y_nodes]
    ng = F(case.load_factor) * G0
    c0, c1 = F(geo.chord[0]), F(geo.chord[1])
    le0, le1 = F(geo.le_x[0]), F(geo.le_x[1])
    g0, g1 = F(geo.y[0]), F(geo.y[1])
    x_ref = le0 + c0 / 4
    # x_l(y) = le(y) + c(y)/4, linear between the two geometry stations
    xl = [le0 + c0 / 4 - (le1 + c1 / 4 - le0 - c0 / 4) / (g1 - g0) * g0,
          (le1 + c1 / 4 - le0 - c0 / 4) / (g1 - g0)]
    p, tau = [], []
    for j in range(len(y) - 1):
        lp = lift_poly(yy, ll, y[j], y[j + 1])
        m = F(r.mass_per_span[j])
        xm = cl_cells[j].props[0]
        p.append([lp[0] - ng * m, lp[1]])
        # τ = −(x_l − x_ref) L' + n g m' (x_m − x_ref)
        d = [xl[0] - x_ref, xl[1]]
        prod = [-(d[0] * lp[0]), -(d[0] * lp[1] + d[1] * lp[0]), -(d[1] * lp[1])]
        prod[0] += ng * m * (xm - x_ref)
        tau.append(prod)
    ex = cantilever(y, p, tau, {}, {}, [F(v) for v in r.ei], [F(v) for v in r.gj],
                    [F(0)] * (len(y) - 1), [F(v) for v in r.x_sc], x_ref)
    lift = lift_integral(yy, ll, F(geo.root), F(geo.tip))
    relief = ng * sum((F(r.mass_per_span[j]) * (y[j + 1] - y[j]) for j in range(len(y) - 1)), F(0))
    return ex, lift, relief, CL


def rel(a, b, scale=None) -> float:
    sc = abs(F(b)) if scale is None else abs(F(scale))
    return float(abs(F(a) - F(b)) / sc)


# --------------------------------------------------------------------------------------------
# W1, W2 loads; W5 deflection/twist
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", range(3))
def test_W1_W2_W5_case_A(k):
    r, geo, sl = sized(), geometry(), span_load()
    ex, lift, relief, CL = oracle_case(r, k, geo, sl, cells())
    c = r.cases[k]
    assert rel(c.CL, CL) < 1e-14
    assert rel(c.beam.shear[0], lift - relief) < 1e-11
    assert rel(c.lift_half, lift) < 1e-11
    assert rel(c.relief_half, relief) < 1e-11
    assert rel(c.beam.shear[0], ex.shear[0]) < 1e-11
    assert rel(c.beam.moment[0], ex.moment[0]) < 1e-11
    assert rel(c.beam.deflection[-1], ex.deflection[-1]) < 1e-10
    assert rel(c.beam.twist[-1], ex.twist[-1]) < 1e-10
    print(f"[measure] W1/W2/W5 {c.case.name}: S0 {c.beam.shear[0]:.6f} N (rel {rel(c.beam.shear[0], ex.shear[0]):.1e}), "
          f"M0 {c.beam.moment[0]:.4f} (rel {rel(c.beam.moment[0], ex.moment[0]):.1e}), "
          f"w_tip {c.beam.deflection[-1]:.6f} (rel {rel(c.beam.deflection[-1], ex.deflection[-1]):.1e}), "
          f"θ_tip {c.beam.twist[-1]:.6e} (rel {rel(c.beam.twist[-1], ex.twist[-1]):.1e})")


@pytest.mark.parametrize("k", range(3))
def test_W1_case_C_root_cut_beam_loads(k):
    """Case (C): box root at y = 1.2 m, strips at 0.5 and 1.0 m lie inboard of it. The beam
    loads must integrate L' over the box span only."""
    r, geo, sl = sized(20, 1.2), geometry(1.2), span_load()
    ex, lift, relief, _ = oracle_case(r, k, geo, sl, cells(20, 1.2))
    c = r.cases[k]
    assert rel(c.beam.shear[0], lift - relief) < 1e-11
    assert rel(c.beam.moment[0], ex.moment[0]) < 1e-11
    assert rel(c.beam.deflection[-1], ex.deflection[-1]) < 1e-10


SV5 = ("SV-5 (medium): with a box root cut by root_y inboard of span-load strips, the reported "
       "lift_half (node: lift_half_wing) integrates L' from the first strip, not from the box "
       "root, so lift − relief no longer equals the root shear; the beam loads themselves are "
       "correct")


@pytest.mark.xfail(strict=True, reason=SV5)
@pytest.mark.parametrize("k", range(3))
def test_W1_case_C_root_cut_reported_lift(k):
    r, geo, sl = sized(20, 1.2), geometry(1.2), span_load()
    _, lift, _, _ = oracle_case(r, k, geo, sl, cells(20, 1.2))
    c = r.cases[k]
    assert rel(c.lift_half, lift) < 1e-11
    assert rel(c.lift_half - c.relief_half, c.beam.shear[0]) < 1e-11


# --------------------------------------------------------------------------------------------
# W3 decomposition
# --------------------------------------------------------------------------------------------
def test_W3_basic_additional_fit():
    sl = span_load()
    a, b, linear = sl.decomposition()
    ea, eb = exact_fit(sl)
    assert linear
    sa = max(abs(v) for v in ea)
    sb = max(abs(v) for v in eb)
    assert all(rel(x, y, sa) < 1e-12 for x, y in zip(a, ea, strict=True))
    assert all(rel(x, y, sb) < 1e-12 for x, y in zip(b, eb, strict=True))


# --------------------------------------------------------------------------------------------
# W4 sized sections re-checked; W6 mass; W9 symmetric shear centre
# --------------------------------------------------------------------------------------------
GX = [(1 + x) / 2 for x in np.polynomial.legendre.leggauss(6)[0]]


def _allow(kind):
    fy = F(MAT.yield_strength)
    tau_y = MAT.yield_strength / math.sqrt(3.0)
    if kind == "limit":
        return fy, fy, F(tau_y)
    return F(MAT.ultimate_strength), fy, F(MAT.shear_ultimate)


@pytest.mark.parametrize("root,off_grid", [(0.0, False), (0.0, True)], ids=["A", "A-offgrid"])
def test_W4_W6_W9_sized_sections(root, off_grid):
    r, geo, sl = sized(20, root, off_grid), geometry(root), span_load(off_grid)
    cl = cells(20, root, off_grid)
    E, G = F(MAT.youngs_modulus), F(MAT.shear_modulus)
    mass = F(0)
    for j, c in enumerate(cl):
        _, _, Izz, Ixx, Ixz = c.props
        assert rel(r.ei[j], E * (Izz * Ixx - Ixz * Ixz) / Ixx) < 1e-12
        assert rel(r.gj[j], G * c.J) < 1e-12
        chord = F(geo.at(r.y_mid[j], "chord"))
        assert rel(r.x_sc[j], c.centre_of_twist[0], chord) < 1e-12
        # W9: symmetric box (equal webs, horizontal covers): shear centre at mid-width
        xm = (c.nodes[0][0] + c.nodes[1][0]) / 2
        assert rel(r.x_sc[j], xm, chord) < 1e-12
        mass += F(MAT.density) * c.material_area * (F(r.y_nodes[j + 1]) - F(r.y_nodes[j]))
        assert rel(r.mass_per_span[j], F(MAT.density) * c.material_area) < 1e-12
    assert rel(r.box_mass_half, mass) < 1e-12
    # direct and shear utilisation at loads from O-load
    worst = F(0)
    caps = any(a > 0 for a in r.cap_area)
    need_c = [F(0)] * len(cl)
    need_w = [F(0)] * len(cl)
    for k in range(len(r.cases)):
        ex, *_ = oracle_case(r, k, geo, sl, cl)
        x_ref = F(geo.le_x[0]) + F(geo.chord[0]) / 4
        ft, fc, ts = _allow(r.cases[k].case.kind)
        for j, c in enumerate(cl):
            a, b = F(r.y_nodes[j]), F(r.y_nodes[j + 1])
            ss = [a, b, *[a + (b - a) * F(g) for g in GX], *[a + (b - a) * F(i, 10) for i in range(1, 10)]]
            ua, ub = c.unit_bending()
            cx, cz = c.props[:2]
            for s in ss:
                M = peval(ex.M_in[j], s)
                for x, z in c.nodes:
                    sig = M * (ua * (x - cx) + ub * (z - cz))
                    worst = max(worst, sig / ft, -sig / fc)
                fl = c.flow(peval(ex.S_in[j], s), x_ref, peval(ex.T_in[j], s))
                mx = fl.max_abs()
                need_c[j] = max(need_c[j], mx[0] / ts, mx[2] / ts)
                need_w[j] = max(need_w[j], mx[1] / ts, mx[3] / ts)
    print(f"[measure] W4 worst direct utilisation {float(worst):.12f}")
    assert worst <= 1 + F(1, 10**9)
    if caps:
        assert worst >= 1 - F(1, 10**9)
    for j in range(len(cl)):
        for need, t in ((need_c[j], r.t_cover[j]), (need_w[j], r.t_web[j])):
            if t == TMIN:
                assert need <= F(TMIN) * (1 + F(1, 10**9))
            else:
                assert rel(need, t) < 1e-9


# --------------------------------------------------------------------------------------------
# W10 input validation
# --------------------------------------------------------------------------------------------
def _size(**kw):
    args = {"t_cover_min": TMIN, "t_web_min": TMIN, "n_elements": 10}
    cases = kw.pop("cases", CASES)
    args.update(kw)
    return size_wing_box(geometry(), MAT, span_load(), cases, MASS, **args)


SV6 = ("SV-6 (medium): size_wing_box (public Python API) does not validate its load inputs: "
       "q = 0 raises ZeroDivisionError; q < 0 returns a finite sized box; NaN q or load factor "
       "returns NaN loads with infinite margins; NaN cm_ac, lift_chord_fraction or point-mass x "
       "returns NaN twist while covers and webs are sized ignoring torque (NaN shear demands are "
       "dropped by max()) with an infinite shear margin; n_elements = 0 silently drops a load "
       "breakpoint. Not reachable through the node (validated settings; canonical JSON "
       "rejects NaN)")


@pytest.mark.xfail(strict=True, reason=SV6)
@pytest.mark.parametrize("case", ["q-zero", "q-negative", "q-nan", "n-nan", "cm-nan", "lcf-nan",
                                  "pm-x-nan", "n-elements-zero"])
def test_W10_invalid_inputs_rejected(case):
    kw: dict = {}
    if case == "q-zero":
        kw["cases"] = (LoadCase("x", "limit", 3.8, 0.0),)
    elif case == "q-negative":
        kw["cases"] = (LoadCase("x", "limit", 3.8, -Q),)
    elif case == "q-nan":
        kw["cases"] = (LoadCase("x", "limit", 3.8, math.nan),)
    elif case == "n-nan":
        kw["cases"] = (LoadCase("x", "limit", math.nan, Q),)
    elif case == "cm-nan":
        kw["cm_ac"] = math.nan
    elif case == "lcf-nan":
        kw["lift_chord_fraction"] = math.nan
    elif case == "pm-x-nan":
        kw["point_masses"] = [PointMass(2.0, 30.0, math.nan)]
    elif case == "n-elements-zero":
        kw["n_elements"] = 0
    with pytest.raises(ValueError):
        _size(**kw)


def test_W10_invalid_inputs_already_rejected():
    for kw in ({"point_masses": [PointMass(math.nan, 30.0)]}, {"point_masses": [PointMass(6.0, 30.0)]}):
        with pytest.raises(ValueError):
            _size(**kw)
    with pytest.raises(ValueError):
        size_wing_box(geometry(), MAT, span_load(), CASES, math.nan, t_cover_min=TMIN, t_web_min=TMIN)
    with pytest.raises(ValueError):
        MaterialAllowables(math.nan, 7e10, 2.7e10, 3e8, 4e8)


SV7 = ("SV-7 (low): a point mass within 1e-9 of the span from a mesh node is merged away by "
       "_mesh, after which solve_cantilever rejects it as 'not on a beam node' (ValueError on "
       "valid input)")


@pytest.mark.xfail(strict=True, reason=SV7)
def test_W10_point_mass_near_node_carried():
    y = 2.0 + 0.3e-9 * B  # 1.5e-9 m from the node at y = 2.0 of the n = 10 mesh
    base = _size(box_mass_relief=False)
    r = _size(point_masses=[PointMass(y, 30.0, 1.0)], box_mass_relief=False)
    for cb, c in zip(base.cases, r.cases, strict=True):
        dS = c.beam.shear[0] - cb.beam.shear[0]
        assert rel(dS, -F(c.case.load_factor) * G0 * 30) < 1e-10


def _tsn():
    import importlib

    return importlib.import_module("test_structures_nodes")


def test_W10_node_rejects_nan_cm_ac():
    """Node setting cm_ac = NaN must not give an 'ok' record with finite sizing. (Measured:
    the engine refuses the graph, "canonical JSON cannot contain NaN or infinity".)"""
    tsn = _tsn()
    g = AnalysisGraph([NodeSpec("span_load", tsn.StubSpanLoad),
                       NodeSpec("wing_box", WingBoxNode,
                                settings={"equivalent_airspeed": 60.0, "n_elements": 8,
                                          "cm_ac": float("nan"), "convergence_check": False})])
    try:
        rec = Engine(g).run(tsn.aircraft()).records["wing_box"]
    except ValueError:
        return
    assert rec.status != "ok"


@pytest.mark.xfail(strict=True, reason=SV5)
def test_W1_node_root_y_lift_balance():
    """Through the node: root_y = 1.0 m cuts the stub strips at 0.25 and 0.75 m; the record
    must satisfy root_shear = lift_half_wing − relief_half_wing (1e-11)."""
    tsn = _tsn()
    rec = tsn.run_box(tsn.aircraft(), equivalent_airspeed=60.0, n_elements=8,
                      convergence_check=False, root_y=1.0)
    assert rec.status == "ok", rec.error
    for c in rec.outputs["cases"]:
        assert rel(c["root_shear"], c["lift_half_wing"] - c["relief_half_wing"]) < 1e-11
