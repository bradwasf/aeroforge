"""Independent verification of ``CellSection`` (thin-walled single cell).

Pre-registered in validation/reports/structures-verification.md Part 1 §1.3 (checks S1–S13 and
the NASA example) before any of these tests was run. Oracles: tests/_verify_structures_oracles.py
(exact rational arithmetic, no module code). Tolerances: 1e-12 relative for closed-form
quantities, 1e-11 for shear flows, 1e-9 for translation by up to 1e3 widths and for the
conditioning-amplified adversarial geometry.
"""

from __future__ import annotations

import math
import random
from fractions import Fraction as F

import numpy as np
import pytest
from _verify_structures_oracles import ThinCell, green_moments, rel

from aeroforge.analyses.structures import CellSection

TOL = 1e-12
TOL_FLOW = 1e-11

SV2 = ("SV-2 (low): the shear centre and the closing shear flow are computed from moments about "
       "the global origin and lose precision quadratically with the section's distance from it "
       "(exact float input: 1e-12 of the width at 100 widths, 1e-10 at 1000, 1e-6 at 1e5); "
       "5.8e-9 of the width at 1000 widths and 2.4e-10 on a near-flat triangle 10 widths out")


def _cases(ks, bad):
    return [pytest.param(k, marks=pytest.mark.xfail(strict=True, reason=SV2)) if k in bad else k for k in ks]


def module(cell: ThinCell) -> CellSection:
    return CellSection(
        np.array([[float(x), float(z)] for x, z in cell.nodes]),
        np.array([float(t) for t in cell.t]),
        np.array([float(b) for b in cell.booms]),
        walls_carry_direct_stress=cell.walls_direct,
    )


# --------------------------------------------------------------------------------------------
# rational test sections (every wall length rational; coordinates dyadic, so the float input
# equals the rational one exactly)
# --------------------------------------------------------------------------------------------
def _circle_polygon(rng: random.Random, n: int) -> list[tuple[F, F]]:
    """Convex n-gon inscribed in a circle with all chords rational: angles θ = 2 arctan u with
    u = (m² − 1)/(2m), so 1 + u² = ((m² + 1)/(2m))² and every chord
    2R|u₁ − u₂|/√((1 + u₁²)(1 + u₂²)) is rational. Scaled to integer coordinates."""
    ms = set()
    while len(ms) < n:
        ms.add(F(rng.randint(2, 40), rng.randint(1, 13)))
    pts = []
    for m in ms:
        u = (m * m - 1) / (2 * m)
        c, s = (1 - u * u) / (1 + u * u), 2 * u / (1 + u * u)
        pts.append((math.atan2(float(s), float(c)), c, s))
    pts.sort()
    den = 1
    for _, c, s in pts:
        den = math.lcm(den, c.denominator, s.denominator)
    # scale to integers, then by a power of two to O(1)..O(10) magnitudes (exact)
    sc = F(den) / F(2) ** max(0, den.bit_length() - 3)
    return [(c * sc, s * sc) for _, c, s in pts]


NONCONVEX = [
    # arrow / notched pentagon with 3-4-5 edges
    [(0, 0), (8, 0), (8, 6), (4, 3), (0, 6)],
    # L shape
    [(0, 0), (6, 0), (6, 2), (2, 2), (2, 5), (0, 5)],
    # U shape with a 5-12-13 slope
    [(0, 0), (10, 0), (10, 8), (5, 20), (5, 4), (3, 4), (3, 8), (0, 8)],
    # staircase
    [(0, 0), (4, 0), (4, 1), (3, 1), (3, 2), (2, 2), (2, 3), (1, 3), (1, 4), (0, 4)],
]


def _dyadic(rng: random.Random, lo: int, hi: int, den: int = 64) -> F:
    return F(rng.randint(lo, hi), den)


def random_cells(seed: int = 20261212, count: int = 40) -> list[ThinCell]:
    rng = random.Random(seed)
    cells = []
    for k in range(count):
        if k % 4 == 3:
            poly = [(F(x), F(z)) for x, z in NONCONVEX[(k // 4) % len(NONCONVEX)]]
        else:
            poly = _circle_polygon(rng, rng.randint(3, 9))
        if k % 2:
            poly = poly[::-1]
        n = len(poly)
        sc = max(max(abs(x), abs(z)) for x, z in poly)
        t = [_dyadic(rng, 1, 16, 1024) * sc for _ in range(n)]
        booms = [_dyadic(rng, 1, 8, 4096) * sc * sc if (k % 3 or k % 5 == 4) else F(0) for _ in range(n)]
        cells.append(ThinCell(poly, t, booms, walls_direct=(k % 5 != 4)))
    return cells


CELLS = random_cells()


def rect(b, h, tc, tw, B=0, x0=0, z0=0) -> ThinCell:
    """Nodes front-lower → rear-lower → rear-upper → front-upper (CCW); walls lower cover,
    rear web, upper cover, front web."""
    b, h, x0, z0 = F(b), F(h), F(x0), F(z0)
    nodes = [(x0, z0), (x0 + b, z0), (x0 + b, z0 + h), (x0, z0 + h)]
    return ThinCell(nodes, [tc, tw, tc, tw], [B] * 4)


# --------------------------------------------------------------------------------------------
# oracle self-consistency (must hold before any comparison is trusted)
# --------------------------------------------------------------------------------------------
def test_oracles_agree_on_shear_centre():
    """O-flow (∮q/t ds = 0) and O-warp (centre of twist) are separately derived; they must
    agree exactly on every rational test section."""
    for c in CELLS:
        assert c.shear_centre_flow == c.centre_of_twist[0]


def test_oracle_green_identity_on_rectangle_is_exact():
    """O-green on a rectangle equals the textbook thin-wall sums exactly."""
    c = rect(F(7, 2), F(5, 4), F(1, 32), F(1, 16), F(1, 256))
    b, h, tc, tw, B = F(7, 2), F(5, 4), F(1, 32), F(1, 16), F(1, 256)
    _, _, Izz, Ixx, Ixz = c.props
    assert Izz == 2 * tc * b * (h / 2) ** 2 + 2 * tw * h**3 / 12 + 4 * B * (h / 2) ** 2
    assert Ixx == 2 * tw * h * (b / 2) ** 2 + 2 * tc * b**3 / 12 + 4 * B * (b / 2) ** 2
    assert Ixz == 0


# --------------------------------------------------------------------------------------------
# S1 rectangular box, closed forms
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("B", [0, F(3, 1024)])
def test_S1_rectangular_box_closed_forms(B):
    """Thin box b × h (midline), covers t_c, webs t_w, four booms B:
    A_mat = 2b t_c + 2h t_w + 4B; centroid at the centre; Izz = t_c b h²/2 + t_w h³/6 + B h²;
    Ixx = t_w h b²/2 + t_c b³/6 + B b²; Ixz = 0; A = bh; J = 4b²h²/(2b/t_c + 2h/t_w)."""
    b, h, tc, tw, x0, z0 = F(3, 2), F(1, 4), F(1, 512), F(3, 1024), F(5, 8), F(-1, 16)
    s = module(rect(b, h, tc, tw, B, x0, z0))
    A = 2 * b * tc + 2 * h * tw + 4 * B
    Izz = tc * b * h * h / 2 + tw * h**3 / 6 + B * h * h
    Ixx = tw * h * b * b / 2 + tc * b**3 / 6 + B * b * b
    J = 4 * b * b * h * h / (2 * b / tc + 2 * h / tw)
    assert rel(s.material_area, A) < TOL
    cx, cz = s.centroid
    assert rel(cx, x0 + b / 2, b) < TOL and rel(cz, z0 + h / 2, b) < TOL
    izz, ixx, ixz = s.second_moments
    assert rel(izz, Izz) < TOL and rel(ixx, Ixx) < TOL and rel(ixz, 0, Ixx) < TOL
    assert rel(s.enclosed_area, b * h) < TOL
    assert rel(s.torsion_constant, J) < TOL


# --------------------------------------------------------------------------------------------
# S2 random polygons against O-green
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", range(len(CELLS)))
def test_S2_polygon_section_properties_green(k):
    c = CELLS[k]
    s = module(c)
    cx, cz, Izz, Ixx, Ixz = c.props
    width = max(x for x, _ in c.nodes) - min(x for x, _ in c.nodes)
    mx, mz = s.centroid
    assert rel(mx, cx, width) < TOL and rel(mz, cz, width) < TOL
    izz, ixx, ixz = s.second_moments
    big = max(Izz, Ixx)
    assert rel(izz, Izz) < TOL and rel(ixx, Ixx) < TOL and rel(ixz, Ixz, big) < TOL
    assert rel(s.signed_enclosed_area, c.signed_area) < TOL
    assert rel(s.material_area, c.material_area) < TOL
    assert rel(s.direct_area, c.moments.A) < TOL


# --------------------------------------------------------------------------------------------
# S3 thin versus thick wall
# --------------------------------------------------------------------------------------------
def test_S3_thin_vs_thick_rectangle_exact_difference():
    """Exact hollow rectangle (outer (b+t) × (h+t) minus inner (b−t) × (h−t)) by O-green
    minus thin-wall Izz = t³(b + 3h)/6 exactly: [(b+t)(h+t)³ − (b−t)(h−t)³]/12
    = t b h²/2 + t h³/6 + t³(b + 3h)/6."""
    b, h, t = F(2), F(1, 2), F(1, 64)
    outer = [(-(b + t) / 2, -(h + t) / 2), ((b + t) / 2, -(h + t) / 2), ((b + t) / 2, (h + t) / 2), (-(b + t) / 2, (h + t) / 2)]
    inner = [(-(b - t) / 2, -(h - t) / 2), ((b - t) / 2, -(h - t) / 2), ((b - t) / 2, (h - t) / 2), (-(b - t) / 2, (h - t) / 2)]
    exact = green_moments(outer) - green_moments(inner)
    Izz_exact = exact.central()[2]
    izz_thin = module(rect(b, h, t, t, 0, -b / 2, -h / 2)).second_moments[0]
    assert rel(Izz_exact - F(izz_thin), t**3 * (b + 3 * h) / 6, Izz_exact) < TOL
    print(f"[measure] S3 thick/thin Izz relative difference {float((Izz_exact - F(izz_thin)) / Izz_exact):.6e}")


# --------------------------------------------------------------------------------------------
# S4 regular N-gon tubes
# --------------------------------------------------------------------------------------------
def ngon(N, R, t, phase=0.0):
    th = phase + 2 * np.pi * np.arange(N) / N
    return CellSection(np.column_stack([R * np.cos(th), R * np.sin(th)]), np.full(N, t))


@pytest.mark.parametrize("N", [3, 4, 7, 64, 1024])
def test_S4_regular_ngon_closed_forms(N):
    """Circumradius R, apothem a = R cos(π/N), side s = 2R sin(π/N):
    Izz = Ixx = N t (a² s + s³/12)/2 (polar ∫r² dA = N t ∫(a² + u²) du over a side, halved by
    symmetry), Ixz = 0, A = N a s/2, J = 4A²t/(N s) = N a² s t."""
    R, t = 0.75, 0.002
    s = ngon(N, R, t, phase=0.1)
    a, sd = R * math.cos(math.pi / N), 2 * R * math.sin(math.pi / N)
    i_n = N * t * (a * a * sd + sd**3 / 12) / 2
    izz, ixx, ixz = s.second_moments
    assert abs(izz - i_n) / i_n < TOL and abs(ixx - i_n) / i_n < TOL and abs(ixz) / i_n < TOL
    assert abs(s.enclosed_area - N * a * sd / 2) / (N * a * sd / 2) < TOL
    assert abs(s.torsion_constant - N * a * a * sd * t) / (N * a * a * sd * t) < TOL
    print(f"[measure] S4 N={N} I/(πR³t) − 1 = {i_n / (math.pi * R**3 * t) - 1:.3e}, "
          f"J/(2πR³t) − 1 = {s.torsion_constant / (2 * math.pi * R**3 * t) - 1:.3e}, "
          f"J/J_thick_exact − 1 = {s.torsion_constant / (2 * math.pi * R**3 * t + math.pi * R * t**3 / 2) - 1:.3e}")


# --------------------------------------------------------------------------------------------
# S5 booms only (parallel-axis theorem)
# --------------------------------------------------------------------------------------------
def test_S5_booms_only_parallel_axis():
    rng = random.Random(5)
    nodes = [(F(0), F(0)), (F(3), F(0)), (F(3), F(4)), (F(0), F(4))]
    booms = [F(rng.randint(1, 9), 16) for _ in range(4)]
    c = ThinCell(nodes, [F(1, 100)] * 4, booms, walls_direct=False)
    s = module(c)
    A = sum(booms)
    cx = sum(B * x for (x, _), B in zip(nodes, booms, strict=True)) / A
    cz = sum(B * z for (_, z), B in zip(nodes, booms, strict=True)) / A
    Izz = sum(B * (z - cz) ** 2 for (_, z), B in zip(nodes, booms, strict=True))
    Ixx = sum(B * (x - cx) ** 2 for (x, _), B in zip(nodes, booms, strict=True))
    Ixz = sum(B * (x - cx) * (z - cz) for (x, z), B in zip(nodes, booms, strict=True))
    izz, ixx, ixz = s.second_moments
    assert rel(s.centroid[0], cx, 3) < TOL and rel(s.centroid[1], cz, 3) < TOL
    assert rel(izz, Izz) < TOL and rel(ixx, Ixx) < TOL and rel(ixz, Ixz, max(Izz, Ixx)) < TOL


# --------------------------------------------------------------------------------------------
# S6 unsymmetric bending
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", range(0, len(CELLS), 3))
def test_S6_unsymmetric_bending(k):
    c = CELLS[k]
    s = module(c)
    M, E = 1234.5, 7.0e10
    sig = c.node_stress(M)
    smax = max(abs(v) for v in sig)
    for got, want in zip(s.node_stress(M), sig, strict=True):
        assert rel(got, want, smax) < TOL
    _, _, Izz, Ixx, Ixz = c.props
    Ieff = (Izz * Ixx - Ixz * Ixz) / Ixx
    assert rel(s.effective_izz, Ieff) < TOL
    w2, _ = s.curvatures(M, E)
    assert rel(w2, F(M) / (F(E) * Ieff)) < TOL


# --------------------------------------------------------------------------------------------
# S7 shear centre
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", _cases(range(len(CELLS)), {36}))
def test_S7a_shear_centre_random_polygons(k):
    c = CELLS[k]
    width = max(x for x, _ in c.nodes) - min(x for x, _ in c.nodes)
    assert rel(module(c).shear_centre_x, c.centre_of_twist[0], width) < TOL


def test_S7b_symmetric_box_shear_centre_at_mid_width():
    for B in (0, F(1, 128)):
        s = module(rect(F(3, 2), F(1, 4), F(1, 512), F(3, 1024), B, F(5, 8), F(-1, 16)))
        assert rel(s.shear_centre_x, F(5, 8) + F(3, 4), F(3, 2)) < TOL
        assert rel(s.shear_centre_x, s.centroid[0], F(3, 2)) < TOL


def test_S7c_vertically_symmetric_trapezoid():
    """Isosceles trapezoid symmetric about x = 4 (3-4-5 legs), symmetric thickness: the
    shear centre of a vertical shear lies on the axis."""
    c = ThinCell([(0, 0), (8, 0), (5, 4), (3, 4)], [F(1, 32), F(1, 16), F(1, 64), F(1, 16)],
                 [F(1, 50), F(1, 50), F(1, 90), F(1, 90)])
    s = module(c)
    assert rel(s.shear_centre_x, 4, 8) < TOL and rel(s.centroid[0], 4, 8) < TOL


@pytest.mark.parametrize("t1,t2", [(F(1, 100), F(1, 100)), (F(1, 100), F(3, 100)), (F(4, 100), F(1, 100))])
def test_S7d_booms_only_box_unequal_webs(t1, t2):
    """Booms-only box, width b, height h, four equal booms, covers t_c, front web t₁, rear
    web t₂. Joint equilibrium makes every wall flow constant: covers c, rear web
    c + S/(2h), front web c − S/(2h) (vertical equilibrium (q_r − q_f) h = S). No twist,
    ∮q/t ds = 0: c (2b/t_c + h/t₁ + h/t₂) = (S/2)(1/t₁ − 1/t₂). Moment about the front web
    gives x_sc S = b h (q_r + c), so
    x_sc = b/2 + b h (1/t₁ − 1/t₂)/(2b/t_c + h/t₁ + h/t₂) from the front web;
    f_s = 2c²b/t_c + (c + 1/(2h))² h/t₂ + (c − 1/(2h))² h/t₁ for S = 1."""
    b, h, tc, B = F(2), F(1, 2), F(1, 200), F(1, 1000)
    nodes = [(F(0), -h / 2), (b, -h / 2), (b, h / 2), (F(0), h / 2)]
    c_ = ThinCell(nodes, [tc, t2, tc, t1], [B] * 4, walls_direct=False)
    s = module(c_)
    den = 2 * b / tc + h / t1 + h / t2
    xsc = b / 2 + b * h * (1 / t1 - 1 / t2) / den
    assert rel(s.shear_centre_x, xsc, b) < TOL
    cc = (1 / t1 - 1 / t2) / (2 * den)
    fs = 2 * cc * cc * b / tc + (cc + 1 / (2 * h)) ** 2 * h / t2 + (cc - 1 / (2 * h)) ** 2 * h / t1
    assert rel(s.shear_flexibility, fs) < TOL_FLOW


# --------------------------------------------------------------------------------------------
# S8 torsion
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", range(0, len(CELLS), 2))
def test_S8_pure_torsion(k):
    c = CELLS[k]
    s = module(c)
    T, G = 987.0, 2.7e10
    fl = s.shear_flow(0.0, 0.0, T)
    q = -F(T) / (2 * c.signed_area)  # constant; sign: q along the node order
    for v in (*fl.q_start, *fl.q_end):
        assert rel(v, q) < TOL
    assert np.all(fl.coeff1 == 0) and np.all(fl.coeff2 == 0)
    assert rel(s.torsion_constant, c.J) < TOL
    assert rel(s.twist_rate(fl, G), F(T) / (F(G) * c.J)) < TOL
    assert s.twist_rate(fl, G) > 0  # positive torque, positive twist for either orientation


# --------------------------------------------------------------------------------------------
# S9 shear flow at an arbitrary shear position with torque
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", _cases(range(len(CELLS)), {36}))
def test_S9_shear_flow_against_exact(k):
    c = CELLS[k]
    s = module(c)
    S, xS, T = -321.25, float(c.nodes[0][0]) + 0.375, 17.5
    fl = s.shear_flow(S, xS, T)
    ex = c.flow(S, xS, T)
    qs, qe = ex.at_ends()
    qmax = max(ex.max_abs())
    for i in range(c.n):
        assert rel(fl.q_start[i], qs[i], qmax) < TOL_FLOW
        assert rel(fl.q_end[i], qe[i], qmax) < TOL_FLOW
    for got, want in zip(fl.max_abs(), ex.max_abs(), strict=True):
        assert rel(got, want, qmax) < TOL_FLOW
    fx, fz, ty = s.resultants(fl)
    L = max(x for x, _ in c.nodes) - min(x for x, _ in c.nodes)
    assert abs(fx) / abs(S) < TOL_FLOW and rel(fz, S) < TOL_FLOW
    assert rel(ty, -F(xS) * F(S) + F(T), abs(F(S)) * L) < TOL_FLOW


# --------------------------------------------------------------------------------------------
# S10 shear flexibility
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("k", range(0, len(CELLS), 2))
def test_S10_shear_flexibility(k):
    c = CELLS[k]
    assert rel(module(c).shear_flexibility, c.shear_flex()) < TOL_FLOW


# --------------------------------------------------------------------------------------------
# S11 invariance
# --------------------------------------------------------------------------------------------
def _props(s: CellSection):
    return (s.material_area, *s.second_moments, s.torsion_constant, s.shear_flexibility, s.enclosed_area)


def _close(p1, p0, tol):
    """Compare _props tuples; Ixz (index 3) relative to max(Izz, Ixx) (Part 1 §1.2)."""
    imax = max(abs(p0[1]), abs(p0[2]))
    for i, (a, b) in enumerate(zip(p1, p0, strict=True)):
        ref = imax if i == 3 else abs(b)
        assert abs(a - b) <= tol * ref, (i, a, b)


def _translated(k, offset):
    c = CELLS[k]
    s0 = module(c)
    w = float(max(x for x, _ in c.nodes) - min(x for x, _ in c.nodes))
    d = np.array([offset * w, -0.5 * offset * w])
    return s0, CellSection(s0.nodes + d, s0.thickness, s0.booms, s0.walls_carry_direct_stress), d, w


@pytest.mark.parametrize("offset", [1e2, 1e3])
def test_S11_translation_properties(offset):
    for k in (0, 1, 3, 7, 11):
        s0, s1, _, _ = _translated(k, offset)
        _close(_props(s1), _props(s0), 1e-9)


@pytest.mark.parametrize("offset", [1e2, pytest.param(1e3, marks=pytest.mark.xfail(strict=True, reason=SV2))])
def test_S11_translation_shear_centre(offset):
    for k in (0, 1, 3, 7, 11):
        s0, s1, d, w = _translated(k, offset)
        assert abs((s1.shear_centre_x - d[0]) - s0.shear_centre_x) <= 1e-9 * w


@pytest.mark.parametrize("k_scale", [1e-3, 1e3])
def test_S11_scaling(k_scale):
    for k in (0, 2, 3, 9):
        s0 = module(CELLS[k])
        s1 = CellSection(s0.nodes * k_scale, s0.thickness * k_scale, s0.booms * k_scale**2,
                         s0.walls_carry_direct_stress)
        powers = (2, 4, 4, 4, 4, -2, 2)
        _close(tuple(a / k_scale**p for a, p in zip(_props(s1), powers, strict=True)), _props(s0), TOL)
        assert abs(s1.shear_centre_x / (s0.shear_centre_x * k_scale) - 1) < TOL


def test_S11_rotation_and_relabelling():
    rot = (F(3, 5), F(4, 5))
    for k in (0, 1, 3, 5):
        c = CELLS[k]
        cs, sn = rot
        rc = ThinCell([(cs * x - sn * z, sn * x + cs * z) for x, z in c.nodes], c.t, c.booms, c.walls_direct)
        s, sr = module(c), module(rc)
        izz, ixx, ixz = s.second_moments
        rz, rx, rxz = sr.second_moments
        assert abs((rz + rx) / (izz + ixx) - 1) < TOL
        assert abs((rz * rx - rxz**2) / (izz * ixx - ixz**2) - 1) < 1e-11
        assert abs(sr.torsion_constant / s.torsion_constant - 1) < TOL
        assert abs(sr.enclosed_area / s.enclosed_area - 1) < TOL
        # reversed node order (wall i joins node i, i+1: reverse nodes and walls together)
        n = c.n
        rn = c.nodes[::-1]
        rt = [c.t[(n - 2 - i) % n] for i in range(n)]
        rb = c.booms[::-1]
        rev = module(ThinCell(rn, rt, rb, c.walls_direct))
        _close(_props(rev), _props(s), TOL)
        assert abs(rev.shear_centre_x - s.shear_centre_x) < TOL * float(max(x for x, _ in c.nodes) - min(x for x, _ in c.nodes))
        G, T = 2.6e10, 55.0
        assert abs(rev.twist_rate(rev.shear_flow(0, 0, T), G) / s.twist_rate(s.shear_flow(0, 0, T), G) - 1) < TOL
        # cyclic relabelling
        sh = module(ThinCell(c.nodes[2:] + c.nodes[:2], c.t[2:] + c.t[:2], c.booms[2:] + c.booms[:2], c.walls_direct))
        _close(_props(sh), _props(s), TOL)


# --------------------------------------------------------------------------------------------
# S12 adversarial geometry
# --------------------------------------------------------------------------------------------
TOL_ADV = 1e-9


@pytest.mark.parametrize("b,h,t", [(1, F(1, 2), F(1, 2**27)), (1024, 1, F(1, 64)), (F(1, 1024), 1, F(1, 2**16))])
def test_S12_thin_and_high_aspect_boxes(b, h, t):
    """t/L ≈ 7e-9; b/h ≈ 1e3; b/h ≈ 1e-3 (powers of two, exact in float)."""
    c = rect(b, h, t, t, 0, F(3, 4), F(-1, 8))
    s = module(c)
    _, _, Izz, Ixx, Ixz = c.props
    izz, ixx, ixz = s.second_moments
    assert rel(izz, Izz) < TOL_ADV and rel(ixx, Ixx) < TOL_ADV and rel(ixz, Ixz, max(Izz, Ixx)) < TOL_ADV
    assert rel(s.torsion_constant, c.J) < TOL_ADV
    assert rel(s.shear_centre_x, c.centre_of_twist[0], b) < TOL_ADV
    assert rel(s.shear_flexibility, c.shear_flex()) < TOL_ADV


def test_S12_sliver_triangle():
    """Isosceles triangle from the Pythagorean triple (k, (k² − 1)/2, (k² + 1)/2), k = 2e6 + 1:
    height/half-base = 2k/(k² − 1) ≈ 1e-6, all walls rational; scaled by 2⁻⁴¹ (exact)."""
    k = 2_000_001
    a, hh = F(k * k - 1, 2), F(k)
    sc = F(1, 2**41)
    c = ThinCell([(-a * sc, F(0)), (a * sc, F(0)), (F(0), hh * sc)], [F(1, 2**20)] * 3)
    s = module(c)
    _, _, Izz, Ixx, Ixz = c.props
    izz, ixx, ixz = s.second_moments
    assert rel(izz, Izz) < TOL_ADV and rel(ixx, Ixx) < TOL_ADV and rel(ixz, Ixz, max(Izz, Ixx)) < TOL_ADV
    assert rel(s.torsion_constant, c.J) < TOL_ADV
    width = 2 * a * sc
    assert rel(s.shear_centre_x, c.centre_of_twist[0], width) < TOL_ADV
    assert rel(s.shear_flexibility, c.shear_flex()) < TOL_ADV


def test_S12_4096_wall_polygon():
    N, R, t = 4096, 1.0, 1e-3
    s = ngon(N, R, t)
    a, sd = R * math.cos(math.pi / N), 2 * R * math.sin(math.pi / N)
    i_n = N * t * (a * a * sd + sd**3 / 12) / 2
    assert abs(s.second_moments[0] / i_n - 1) < TOL_ADV
    assert abs(s.torsion_constant / (N * a * a * sd * t) - 1) < TOL_ADV
    assert abs(s.shear_centre_x - s.centroid[0]) < TOL_ADV * R


# --------------------------------------------------------------------------------------------
# S13 input validation
# --------------------------------------------------------------------------------------------
SQ = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
T4 = np.full(4, 0.01)


@pytest.mark.parametrize(
    "nodes,t,booms",
    [
        (np.array([[0.0, 0.0], [np.nan, 0.0], [1.0, 1.0], [0.0, 1.0]]), T4, None),
        (np.array([[0.0, 0.0], [np.inf, 0.0], [1.0, 1.0], [0.0, 1.0]]), T4, None),
        (SQ, np.array([0.01, np.nan, 0.01, 0.01]), None),
        (SQ, T4, np.array([0.0, np.nan, 0.0, 0.0])),
        (SQ, np.array([0.01, 0.0, 0.01, 0.01]), None),
        (SQ, np.array([0.01, -0.01, 0.01, 0.01]), None),
        (SQ, T4, np.array([0.0, -1e-6, 0.0, 0.0])),
        (SQ[:2], T4[:2], None),
        (np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 0.0], [0.0, 1.0]]), T4, None),
        (np.array([[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]]), T4[:3], None),
        (SQ, T4[:3], None),
        (SQ, T4, np.zeros(3)),
    ],
    ids=["nan-node", "inf-node", "nan-t", "nan-boom", "zero-t", "neg-t", "neg-boom", "two-nodes",
         "repeated-node", "collinear", "short-t", "short-booms"],
)
def test_S13_invalid_sections_rejected(nodes, t, booms):
    with pytest.raises(ValueError):
        CellSection(nodes, t, booms)


def test_S13_booms_only_without_booms_rejected_on_use():
    s = CellSection(SQ, T4, np.zeros(4), walls_carry_direct_stress=False)
    with pytest.raises(ValueError):
        _ = s.second_moments


@pytest.mark.xfail(strict=True, reason="SV-1 (low): CellSection accepts a self-intersecting "
                   "midline polygon (documented as required to be simple, not checked); Bredt–Batho "
                   "results for it are meaningless")
@pytest.mark.parametrize("nodes", [
    np.array([[0.0, 0.0], [2.0, 1.0], [2.0, 0.0], [0.0, 2.0]]),  # bow-tie, unequal lobes
    np.array([[np.cos(a), np.sin(a)] for a in np.pi / 2 + 4 * np.pi / 5 * np.arange(5)]),  # pentagram
], ids=["bowtie", "pentagram"])
def test_S13_self_intersecting_rejected(nodes):
    with pytest.raises(ValueError):
        CellSection(nodes, np.full(len(nodes), 0.01))


# --------------------------------------------------------------------------------------------
# NASA TM X-73306 §B8.3.0 Example Problem 1 (pp. 20–21)
# --------------------------------------------------------------------------------------------
def test_nasa_asm_b83_example_problem_1():
    """[ASM-B8.3] Example Problem 1, Section B8.3.0 pp. 20–21 (31 Dec 1967), Figure B8.3.4-1:
    rectangular tube a = 6 in, b = 3 in (outer), t = 0.2 in, L = 60 in, G = 4.0e6 psi,
    M_t = 1e5 in-lb. Printed: A = ab − t(a + b) + t² = 16.24 in², τ = M_t/(2At) = 15,394 psi,
    C = 2(a + b − 2t) = 17.2, K = 4A²t/C = 12.27, φ(max) = M_t L/(GK) = 0.122 rad.
    Mean line 5.8 × 2.8 in (A is the mean-line area). Compared to half a unit in the last
    printed digit. (The corner stress τ(max) = 26,170 psi uses a stress-concentration chart
    for the 0.1 in corner radius: the module has no fillets; not compared.)"""
    s = CellSection(np.array([[0, 0], [5.8, 0], [5.8, 2.8], [0, 2.8]]), np.full(4, 0.2))
    T, L, G = 1e5, 60.0, 4.0e6
    A = s.enclosed_area
    C = float(np.sum(s.lengths))
    K = s.torsion_constant
    fl = s.shear_flow(0.0, 0.0, T)
    tau = float(np.max(fl.max_abs() / s.thickness))
    phi = s.twist_rate(fl, G) * L
    print(f"[measure] NASA B8.3 EP1: A={A:.6f} C={C:.6f} K={K:.6f} tau={tau:.4f} phi={phi:.6f}")
    assert abs(A - 16.24) <= 0.005
    assert abs(C - 17.2) <= 0.05
    assert abs(K - 12.27) <= 0.005
    assert abs(tau - 15394) <= 0.5
    assert abs(phi - 0.122) <= 0.0005
