"""Thin-walled single-cell section (aeroforge.analyses.structures.section).

References and pre-registered tolerances (fixed before the first run):

* [ASM-B8.3] NASA TM X-73306 (Vol. II), §B8.3 Example Problem 1, pp. 20–21: rectangular tube
  6 in × 3 in outside, t = 0.2 in (mean line 5.8 × 2.8 in), M_t = 1e5 in-lb, L = 60 in,
  G = 4.0e6 psi. Printed: A = 16.24 in², C = 17.2 in, K = 12.27 in⁴, τ = 15,394 psi,
  φ = 0.122 rad. Tolerance: half a unit in the last printed digit (published precision).
* Closed forms derived in the test docstrings (thin-walled rectangle, booms-only box): exact
  identities, so the tolerance is round-off: 1e-12 relative (a few dozen flops, ε ≈ 2.2e-16).
* Equilibrium/consistency identities on random polygons: 1e-10 relative (sums of O(10)
  terms of mixed sign with O(1) geometry; cancellation can cost a few orders of ε, while any
  sign or formula error shows up at O(1)).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.analyses.structures import CellSection


def rect(b: float, h: float, tc: float, tw: float, boom: float = 0.0, walls: bool = True):
    """Box b (chordwise) × h (vertical), midline, corners counter-clockwise from (0, 0)."""
    nodes = np.array([[0.0, 0.0], [b, 0.0], [b, h], [0.0, h]])
    return CellSection(nodes, np.array([tc, tw, tc, tw]), np.full(4, boom), walls)


# --- [ASM-B8.3] Example Problem 1 ------------------------------------------------------------
def test_asm_b83_example_1_bredt_batho():
    sec = rect(2.8, 5.8, 0.2, 0.2)  # inches; the example is unit-consistent (in, lb, psi)
    assert sec.enclosed_area == pytest.approx(16.24, abs=0.005)
    assert float(np.sum(sec.lengths)) == pytest.approx(17.2, abs=0.05)
    assert sec.torsion_constant == pytest.approx(12.27, abs=0.005)
    flow = sec.shear_flow(0.0, 0.0, 1.0e5)
    tau = np.abs(flow.q_start) / sec.thickness
    assert np.allclose(tau, 15394.0, atol=0.5, rtol=0.0)
    phi = sec.twist_rate(flow, 4.0e6) * 60.0
    assert phi == pytest.approx(0.122, abs=0.0005)


# --- closed forms -----------------------------------------------------------------------------
def test_rectangle_properties_closed_form():
    """Thin-walled rectangle b × h, covers t_c, webs t_w, four corner booms B:
    Izz = 2 b t_c (h/2)² + 2 t_w h³/12 + 4 B (h/2)²; Ixx likewise with b ↔ h;
    Ixz = 0 (two axes of symmetry); A = b h; J = 4 (b h)² / (2b/t_c + 2h/t_w)."""
    b, h, tc, tw, B = 0.7, 0.13, 1.6e-3, 2.5e-3, 3.0e-4
    sec = rect(b, h, tc, tw, B)
    izz, ixx, ixz = sec.second_moments
    assert izz == pytest.approx(2 * b * tc * (h / 2) ** 2 + 2 * tw * h**3 / 12 + 4 * B * (h / 2) ** 2, rel=1e-12)
    assert ixx == pytest.approx(2 * h * tw * (b / 2) ** 2 + 2 * tc * b**3 / 12 + 4 * B * (b / 2) ** 2, rel=1e-12)
    assert abs(ixz) <= 1e-12 * izz
    assert sec.centroid == pytest.approx((b / 2, h / 2), rel=1e-12)
    assert sec.enclosed_area == pytest.approx(b * h, rel=1e-12)
    assert sec.torsion_constant == pytest.approx(4 * (b * h) ** 2 / (2 * b / tc + 2 * h / tw), rel=1e-12)
    # σ = −M z̃/Izz on a doubly symmetric section; w'' = M/(E Izz)
    M, E = 1234.5, 7.0e10
    sig = sec.node_stress(M)
    assert sig == pytest.approx(-M * (sec.nodes[:, 1] - h / 2) / izz, rel=1e-12)
    w2, u2 = sec.curvatures(M, E)
    assert w2 == pytest.approx(M / (E * izz), rel=1e-12)
    assert abs(u2) <= 1e-12 * abs(w2)


def test_booms_only_box_shear_flow_and_shear_area():
    """Booms-only idealisation (walls carry shear only), four equal booms, S through the shear
    centre: joint equilibrium q_out − q_in = S B z̃/Izz [LAGACE-U15 p. 17] gives the same flow
    S/(2h) in both webs and zero in the covers. By symmetry the shear centre is x = b/2.
    Shear flexibility f_s = ∮ q₁²/t ds = 2 (1/(2h))² h/t_w = 1/(2 h t_w)."""
    b, h, tc, tw, B = 0.5, 0.1, 1e-3, 2e-3, 4e-4
    sec = rect(b, h, tc, tw, B, walls=False)
    assert sec.shear_centre_x == pytest.approx(b / 2, rel=1e-12)
    S = 5000.0
    flow = sec.shear_flow(S, b / 2, 0.0)
    q = flow.max_abs()
    assert q[1] == pytest.approx(S / (2 * h), rel=1e-12)
    assert q[3] == pytest.approx(S / (2 * h), rel=1e-12)
    assert q[0] <= 1e-12 * S / h and q[2] <= 1e-12 * S / h
    assert sec.shear_flexibility == pytest.approx(1.0 / (2 * h * tw), rel=1e-12)


def test_thin_walled_rectangle_web_shear_flow_parabolic():
    """Walls carry direct stress, no booms, S through the shear centre (x = b/2). Cut at the
    bottom-cover midpoint (q = 0 by symmetry); along the bottom cover from its middle to the
    corner q grows linearly to q_c = S t_c (b/2)(h/2)/Izz; up the web (s from the corner)
    it adds S t_w (h s/2 − s²/2)/Izz, a parabola whose maximum, at mid-height s = h/2, is
    q_max = q_c + S t_w (h/2)²/(2 Izz)."""
    b, h, tc, tw = 0.6, 0.12, 1.2e-3, 1.8e-3
    sec = rect(b, h, tc, tw)
    izz = sec.second_moments[0]
    S = 1.0e4
    flow = sec.shear_flow(S, sec.shear_centre_x, 0.0)
    qc = S * tc * (b / 2) * (h / 2) / izz
    qmax = qc + S * tw * (h / 2) ** 2 / (2 * izz)
    assert sec.shear_centre_x == pytest.approx(b / 2, rel=1e-12)
    assert flow.max_abs()[1] == pytest.approx(qmax, rel=1e-12)
    assert flow.max_abs()[3] == pytest.approx(qmax, rel=1e-12)
    assert flow.max_abs()[0] == pytest.approx(qc, rel=1e-12)


# --- random polygons: equilibrium and consistency ---------------------------------------------
def _crosses(nodes: np.ndarray) -> bool:
    """Independent simplicity test for the random cells (not the module's): whether two
    non-adjacent walls intersect, by solving P + t (Q − P) = R + u (S − R) for each pair; walls
    meet when 0 ≤ t, u ≤ 1. Random float cells have no collinear wall pairs."""
    n = len(nodes)
    for i in range(n):
        p, q = nodes[i], nodes[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # adjacent through the closing wall
            r, s = nodes[j], nodes[(j + 1) % n]
            d = (q[0] - p[0]) * (s[1] - r[1]) - (q[1] - p[1]) * (s[0] - r[0])
            if d == 0.0:
                continue
            t = ((r[0] - p[0]) * (s[1] - r[1]) - (r[1] - p[1]) * (s[0] - r[0])) / d
            u = ((r[0] - p[0]) * (q[1] - p[1]) - (r[1] - p[1]) * (q[0] - p[0])) / d
            if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
                return True
    return False


def _random_cell(rng: np.random.Generator, walls: bool) -> CellSection:
    n = int(rng.integers(3, 9))
    # vertices sorted by angle about (0.3, −0.2) at random radii: the polygon is simple unless
    # the angles fit in an arc shorter than π and the closing wall crosses another wall. A cell
    # must not self-intersect (SV-1), so only a crossing draw is redrawn; every simple first
    # draw is kept as it was.
    while True:
        ang = np.sort(rng.uniform(0, 2 * math.pi, n))
        r = rng.uniform(0.5, 1.5, n)
        nodes = np.column_stack([0.3 + r * np.cos(ang), -0.2 + 0.4 * r * np.sin(ang)])
        if not _crosses(nodes):
            break
    if rng.random() < 0.5:
        nodes = nodes[::-1]  # either orientation
    return CellSection(nodes, rng.uniform(1e-3, 5e-3, n), rng.uniform(0, 2e-3, n), walls)


@pytest.mark.parametrize("seed", range(12))
def test_shear_flow_is_equipollent_to_the_applied_loads(seed):
    rng = np.random.default_rng(seed)
    sec = _random_cell(rng, walls=bool(seed % 2))
    S, xs, T = rng.uniform(-1e4, 1e4), rng.uniform(-0.5, 1.0), rng.uniform(-3e3, 3e3)
    fx, fz, ty = sec.resultants(sec.shear_flow(S, xs, T))
    scale = abs(S) + abs(T)
    assert abs(fx) <= 1e-10 * scale
    assert fz == pytest.approx(S, rel=1e-10)
    assert ty == pytest.approx(-xs * S + T, rel=1e-10, abs=1e-10 * scale)


@pytest.mark.parametrize("seed", range(12))
def test_twist_rate_consistent_with_shear_centre_and_bredt(seed):
    """θ' from ∮ q/t ds [LAGACE-U15 p. 21] must equal T_sc/(G J) with T_sc the torque about
    the shear centre and J the Bredt–Batho constant: an exact identity of the linear theory."""
    rng = np.random.default_rng(100 + seed)
    sec = _random_cell(rng, walls=bool(seed % 2))
    G = 2.7e10
    S, xs, T = rng.uniform(-1e4, 1e4), rng.uniform(-0.5, 1.0), rng.uniform(-3e3, 3e3)
    rate = sec.twist_rate(sec.shear_flow(S, xs, T), G)
    t_sc = T - (xs - sec.shear_centre_x) * S
    expect = t_sc / (G * sec.torsion_constant)
    assert rate == pytest.approx(expect, rel=1e-10, abs=1e-10 * (abs(S) + abs(T)) / (G * sec.torsion_constant))
    # pure torsion: constant flow T/(2A), positive torque → positive twist, either orientation
    flow = sec.shear_flow(0.0, 0.0, T)
    assert np.allclose(np.abs(flow.q_start), abs(T) / (2 * sec.enclosed_area), rtol=1e-12, atol=0)
    assert sec.twist_rate(flow, G) == pytest.approx(T / (G * sec.torsion_constant), rel=1e-12)


@pytest.mark.parametrize("seed", range(8))
def test_bending_stress_resultants_by_independent_quadrature(seed):
    """σ = a x̃ + b z̃ must satisfy ∫σ z̃ dA = −M and ∫σ x̃ dA = 0 on an unsymmetric section.
    Checked by Simpson's rule on every wall (exact: σ·z̃ is quadratic along a straight wall)
    plus the boom terms, independently of the closed-form inertia sums."""
    rng = np.random.default_rng(200 + seed)
    sec = _random_cell(rng, walls=True)
    M = rng.uniform(-5e3, 5e3)
    a, b = sec.stress_coefficients(M)
    cx, cz = sec.centroid
    mz = mx = 0.0
    n = len(sec.nodes)
    for i in range(n):
        p1, p2 = sec.nodes[i], sec.nodes[(i + 1) % n]
        pm = 0.5 * (p1 + p2)
        w = sec.thickness[i] * sec.lengths[i] / 6.0
        for p, k in ((p1, 1.0), (pm, 4.0), (p2, 1.0)):
            x, z = p[0] - cx, p[1] - cz
            s = a * x + b * z
            mz += k * w * s * z
            mx += k * w * s * x
    for (x, z), B in zip(sec.nodes - (cx, cz), sec.booms, strict=True):
        s = a * x + b * z
        mz += B * s * z
        mx += B * s * x
    assert mz == pytest.approx(-M, rel=1e-10)
    assert abs(mx) <= 1e-10 * abs(M) * max(abs(cx), 1.0)


def test_invalid_sections_are_rejected():
    with pytest.raises(ValueError):
        CellSection(np.array([[0, 0], [1, 0], [2, 0]]), np.ones(3) * 1e-3)  # zero area
    with pytest.raises(ValueError):
        rect(1.0, 0.1, 0.0, 1e-3)  # zero-thickness wall: the cell is not closed
    with pytest.raises(ValueError):
        CellSection(np.array([[0, 0], [1, 0], [1, 1], [0, 1]]), np.ones(4) * 1e-3, -np.ones(4))


@pytest.mark.parametrize("nodes", [
    [[0, 0], [2, 1], [2, 0], [0, 2]],  # bow-tie: walls 0 and 2 cross
    [[0, 0], [4, 0], [4, 2], [1, -1], [0, 2]],  # wall 2 crosses wall 0
    [[0, 0], [2, 0], [2, 2], [1, 0], [0, 2]],  # node 3 touches wall 0 (not adjacent)
    [[0, 0], [2, 0], [1, 0], [1, 1]],  # walls 0 and 1 fold back onto each other
    [[0, 0], [3, 0], [3, 1], [2, 0], [1, 1]],  # node 3 on wall 0 between its ends
], ids=["bowtie", "crossing", "touching", "fold-back", "vertex-on-wall"])
def test_self_intersecting_midline_rejected(nodes):
    """SV-1: a non-simple midline (crossing, touching or overlapping walls) is rejected."""
    p = np.array(nodes, float)
    with pytest.raises(ValueError, match="self-intersecting"):
        CellSection(p, np.full(len(p), 1e-3))


@pytest.mark.parametrize("nodes", [
    [[0, 0], [3, 0], [3, 1], [1, 1], [1, 3], [0, 3]],  # L-shape (non-convex)
    [[0, 0], [1, 0], [2, 0], [1, 1]],  # collinear adjacent walls in the same direction
    [[0, 0], [4, 0], [4, 2], [2, 0.5], [0, 2]],  # deep notch, no contact
], ids=["L-shape", "collinear-straight", "notch"])
def test_simple_non_convex_midlines_accepted(nodes):
    p = np.array(nodes, float)
    s = CellSection(p, np.full(len(p), 1e-3))
    assert s.enclosed_area > 0


@pytest.mark.parametrize("offset", [1e3, 1e5])
def test_shear_centre_and_flow_far_from_the_origin(offset):
    """SV-2: integer-coordinate cell translated by an integer offset (exact float input).
    Pre-registered: the shear centre moves by exactly the offset to 1e-10 of the width (the
    only loss left is rounding the absolute result, ε × offset ≈ 2e-11 of the width at 1e5),
    and the closing flow, wall flows and shear flexibility are unchanged to 1e-11 relative."""
    p = np.array([[0, 0], [7, 1], [9, 4], [4, 6], [1, 3]], float)
    t = np.array([0.03, 0.05, 0.02, 0.04, 0.06])
    b = np.array([0.0, 0.01, 0.0, 0.02, 0.0])
    w = 9.0
    d = np.array([round(offset * w), -round(0.5 * offset * w)], float)
    s0, s1 = CellSection(p, t, b), CellSection(p + d, t, b)
    assert abs((s1.shear_centre_x - d[0]) - s0.shear_centre_x) <= 1e-10 * w
    assert s1.shear_flexibility == pytest.approx(s0.shear_flexibility, rel=1e-11)
    f0 = s0.shear_flow(-250.0, 3.0, 40.0)
    f1 = s1.shear_flow(-250.0, 3.0 + d[0], 40.0)
    qmax = float(np.max(f0.max_abs()))
    assert np.max(np.abs(f1.q_start - f0.q_start)) <= 1e-11 * qmax
    assert np.max(np.abs(f1.q_end - f0.q_end)) <= 1e-11 * qmax
    fx, fz, ty = s1.resultants(f1)
    assert abs(fx) <= 1e-11 * 250.0
    assert fz == pytest.approx(-250.0, rel=1e-11)
    assert ty == pytest.approx(-(3.0 + d[0]) * -250.0 + 40.0, rel=1e-11)
