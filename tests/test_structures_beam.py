"""Cantilever beam integration (aeroforge.analyses.structures.beam).

Closed forms (upward load, tip deflection positive up; [ASM-B4] Table B4.1.1-2 gives the same
magnitudes with the load downward, Vol. I §B4 pp. 3–4):

* uniform load w on L: S₀ = wL, M₀ = wL²/2, w_tip = wL⁴/(8EI), θ_tip = wL³/(6EI);
* tip force P: w_tip = PL³/(3EI), θ_tip = PL²/(2EI);
* force P at a < L: w_tip = Pa²(3L − a)/(6EI);
* uniform w on [0, a]: w_tip = wa³(4L − a)/(24EI);
* triangular load w₀(1 − y/L): S₀ = w₀L/2, M₀ = w₀L²/6, w_tip = w₀L⁴/(30EI) (derived by
  four integrations of the load; independent of [ASM-B4]);
* shear deflection of a tip force: w_s = P L f_s/G; twist under a tip torque: θ = TL/(GJ).

Pre-registered tolerances (fixed before the first run):

* closed forms with loads that are polynomial in every element: the integration is exact, so
  only round-off remains: 1e-11 relative for meshes up to 64 elements (n·ε ≈ 1.4e-14 with a
  three-orders margin for the recurrences);
* elliptic load (√ singularity at the tip, so not polynomial): 6-point Gauss on the tip
  element has error ∝ h^1.5, hence observed order of the root shear and moment in
  [1.4, 1.6] from n = 16 → 32 → 64, and relative error < 1e-4 at n = 64.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.analyses.structures.beam import (
    BeamInputError,
    ElementStiffness,
    PointLoad,
    solve_cantilever,
)

L = 3.7
EI = 2.3e5
GJ = 8.1e4
REL = 1e-11


def zero(s, j):
    return np.zeros_like(s)


def const(v):
    return lambda s, j: np.full_like(s, v)


def stiff(n, ei=EI, gj=GJ, flex=0.0, xsc=0.0):
    return ElementStiffness(np.full(n, ei), np.full(n, gj), np.full(n, flex), np.full(n, xsc))


@pytest.mark.parametrize("n", [1, 3, 16, 64])
def test_uniform_load(n):
    w = 410.0
    y = np.linspace(0.0, L, n + 1)
    r = solve_cantilever(y, const(w), zero, [], stiff(n), 0.0)
    assert r.shear[0] == pytest.approx(w * L, rel=REL)
    assert r.moment[0] == pytest.approx(w * L**2 / 2, rel=REL)
    assert r.deflection[-1] == pytest.approx(w * L**4 / (8 * EI), rel=REL)
    assert r.slope[-1] == pytest.approx(w * L**3 / (6 * EI), rel=REL)
    assert r.total_load == pytest.approx(w * L, rel=REL)
    # interior node: M(y) = w (L − y)²/2, w(y) = w y²(6L² − 4Ly + y²)/(24 EI)
    k = n // 2
    yk = y[k]
    assert r.moment[k] == pytest.approx(w * (L - yk) ** 2 / 2, rel=REL, abs=REL * w * L**2)
    assert r.deflection[k] == pytest.approx(
        w * yk**2 * (6 * L**2 - 4 * L * yk + yk**2) / (24 * EI), rel=REL, abs=REL * w * L**4 / EI
    )


@pytest.mark.parametrize("n", [1, 5, 32])
def test_tip_point_load(n):
    P = -1250.0
    y = np.linspace(0.0, L, n + 1)
    r = solve_cantilever(y, zero, zero, [PointLoad(L, force=P)], stiff(n), 0.0)
    assert r.deflection[-1] == pytest.approx(P * L**3 / (3 * EI), rel=REL)
    assert r.slope[-1] == pytest.approx(P * L**2 / (2 * EI), rel=REL)
    assert r.shear[-1] == pytest.approx(P, rel=REL)  # inboard limit includes the tip load
    assert np.allclose(r.shear, P, rtol=REL, atol=0.0)


@pytest.mark.parametrize("n", [4, 20, 64])
def test_intermediate_point_load(n):
    P, a = 900.0, L / 4  # a is a node of every mesh with n divisible by 4
    y = np.linspace(0.0, L, n + 1)
    r = solve_cantilever(y, zero, zero, [PointLoad(a, force=P)], stiff(n), 0.0)
    assert r.deflection[-1] == pytest.approx(P * a**2 * (3 * L - a) / (6 * EI), rel=REL)
    k = n // 4
    assert r.shear[k] == pytest.approx(P, rel=REL)
    assert abs(r.shear[k + 1]) <= REL * P
    assert np.allclose(r.moment[k:], 0.0, atol=REL * P * L)


@pytest.mark.parametrize("n", [4, 12, 64])
def test_partial_uniform_load(n):
    w, a = 300.0, L / 2
    y = np.linspace(0.0, L, n + 1)

    def load(s, j):
        return np.where(y[j] < a - 1e-15, w, 0.0) * np.ones_like(s)

    r = solve_cantilever(y, load, zero, [], stiff(n), 0.0)
    assert r.deflection[-1] == pytest.approx(w * a**3 * (4 * L - a) / (24 * EI), rel=REL)


@pytest.mark.parametrize("n", [1, 7, 64])
def test_triangular_load_is_integrated_exactly(n):
    w0 = 520.0
    y = np.linspace(0.0, L, n + 1)
    r = solve_cantilever(y, lambda s, j: w0 * (1 - s / L), zero, [], stiff(n), 0.0)
    assert r.shear[0] == pytest.approx(w0 * L / 2, rel=REL)
    assert r.moment[0] == pytest.approx(w0 * L**2 / 6, rel=REL)
    assert r.deflection[-1] == pytest.approx(w0 * L**4 / (30 * EI), rel=REL)


def test_stepped_stiffness():
    """Tip force P, EI₁ on [0, a], EI₂ on [a, L]: w_a = P(La²/2 − a³/6)/EI₁,
    θ_a = P(La − a²/2)/EI₁, w_tip = w_a + θ_a(L − a) + P(L − a)³/(3 EI₂)."""
    P, a, ei1, ei2 = 700.0, 1.5, 4.0e5, 1.1e5
    y = np.array([0.0, 0.5, 1.0, a, 2.5, L])
    ei = np.where(y[:-1] < a, ei1, ei2)
    st = ElementStiffness(ei, np.full(5, GJ), np.zeros(5), np.zeros(5))
    r = solve_cantilever(y, zero, zero, [PointLoad(L, force=P)], st, 0.0)
    wa = P * (L * a**2 / 2 - a**3 / 6) / ei1
    ta = P * (L * a - a**2 / 2) / ei1
    assert r.deflection[-1] == pytest.approx(wa + ta * (L - a) + P * (L - a) ** 3 / (3 * ei2), rel=REL)


def test_shear_deflection_and_twist():
    """Tip force P acting on the axis x_ref = 0.3 with the shear centre at x_sc = 0.1: the
    torque about the shear centre is T_sc = T_ref − (x_ref − x_sc) S, so a tip torque T plus
    the offset force gives θ_tip = (T − 0.2 P) L/(GJ); shear deflection w_s = P L f."""
    P, T, f = 800.0, 150.0, 3.0e-7
    y = np.linspace(0.0, L, 9)
    st = stiff(8, flex=f, xsc=0.1)
    r = solve_cantilever(y, zero, zero, [PointLoad(L, force=P, torque=T)], st, 0.3)
    assert r.shear_deflection[-1] == pytest.approx(P * L * f, rel=REL)
    assert r.twist[-1] == pytest.approx((T - 0.2 * P) * L / GJ, rel=REL)
    # distributed torque t: θ_tip = t L²/(2 GJ)
    t = 40.0
    r2 = solve_cantilever(y, zero, const(t), [], stiff(8), 0.0)
    assert r2.torque[0] == pytest.approx(t * L, rel=REL)
    assert r2.twist[-1] == pytest.approx(t * L**2 / (2 * GJ), rel=REL)


def test_load_balance_and_superposition():
    """Root shear equals the summed applied load; results are linear in the loads."""
    y = np.linspace(0.0, L, 11)
    loads = [PointLoad(y[3], force=-200.0), PointLoad(y[7], force=55.0, torque=9.0)]

    def p(s, j):
        return 100.0 + 30.0 * s - 4.0 * s**3

    r = solve_cantilever(y, p, zero, loads, stiff(10), 0.0)
    applied = 100.0 * L + 15.0 * L**2 - L**4 - 200.0 + 55.0
    assert r.shear[0] == pytest.approx(applied, rel=REL)
    assert r.total_load == pytest.approx(applied, rel=REL)
    ra = solve_cantilever(y, p, zero, [], stiff(10), 0.0)
    rb = solve_cantilever(y, zero, zero, loads, stiff(10), 0.0)
    for k in ("shear", "moment", "torque", "deflection", "twist"):
        np.testing.assert_allclose(
            getattr(r, k), getattr(ra, k) + getattr(rb, k), rtol=REL, atol=REL * np.max(np.abs(getattr(r, k)))
        )


def test_elliptic_load_converges_at_order_1_5():
    """p = p₀√(1 − y²/L²): S₀ = πp₀L/4, M₀ = p₀L²/3."""
    p0 = 1000.0

    def p(s, j):
        return p0 * np.sqrt(np.clip(1 - (s / L) ** 2, 0.0, None))

    errs_s, errs_m = [], []
    for n in (16, 32, 64):
        r = solve_cantilever(np.linspace(0.0, L, n + 1), p, zero, [], None, 0.0)
        errs_s.append(abs(r.shear[0] / (math.pi * p0 * L / 4) - 1))
        errs_m.append(abs(r.moment[0] / (p0 * L**2 / 3) - 1))
    for errs in (errs_s, errs_m):
        orders = [math.log2(errs[i] / errs[i + 1]) for i in range(2)]
        assert all(1.4 <= o <= 1.6 for o in orders), (errs, orders)
        assert errs[-1] < 1e-4


def test_rejects_bad_input():
    with pytest.raises(ValueError):
        solve_cantilever([0.0, 1.0, 1.0], zero, zero, [], None, 0.0)
    with pytest.raises(ValueError):
        solve_cantilever([0.0, 1.0, 2.0], zero, zero, [PointLoad(0.5, force=1.0)], None, 0.0)


@pytest.mark.parametrize("case,field", [
    ("nan-point-y", "point_loads[0].y"), ("inf-point-torque", "point_loads[0].torque"),
    ("nan-x-ref", "x_ref"), ("inf-node", "y"), ("negative-shear-flex", "stiffness.shear_flex"),
    ("nan-x-sc", "stiffness.x_sc"), ("short-ei", "stiffness.ei"), ("short-gj", "stiffness.gj"),
    ("long-shear-flex", "stiffness.shear_flex"), ("short-x-sc", "stiffness.x_sc"),
])
def test_rejects_nonfinite_and_nonphysical_input(case, field):
    """SV-3, SV-4: every invalid input raises BeamInputError, a ValueError naming the field
    (never IndexError or a silent result)."""
    y = [0.0, 1.0, 2.0]
    pls: list[PointLoad] = []
    st = stiff(2)
    x_ref = 0.0
    if case == "nan-point-y":
        pls = [PointLoad(math.nan, force=1.0)]
    elif case == "inf-point-torque":
        pls = [PointLoad(2.0, torque=-math.inf)]
    elif case == "nan-x-ref":
        x_ref = math.nan
    elif case == "inf-node":
        y = [0.0, 1.0, math.inf]
    elif case == "negative-shear-flex":
        st = stiff(2, flex=-1e-9)
    elif case == "nan-x-sc":
        st = stiff(2, xsc=math.nan)
    else:
        name, size = {"short-ei": ("ei", 1), "short-gj": ("gj", 1),
                      "long-shear-flex": ("shear_flex", 3), "short-x-sc": ("x_sc", 1)}[case]
        kw = {k: getattr(st, k) for k in ("ei", "gj", "shear_flex", "x_sc")}
        kw[name] = np.resize(kw[name], size)
        st = ElementStiffness(**kw)
    with pytest.raises(BeamInputError) as e:
        solve_cantilever(y, const(1.0), zero, pls, st, x_ref)
    assert isinstance(e.value, ValueError) and e.value.field == field


def test_off_node_point_load_names_its_index():
    with pytest.raises(BeamInputError) as e:
        solve_cantilever([0.0, 1.0, 2.0], zero, zero,
                         [PointLoad(1.0, force=1.0), PointLoad(1.5, force=1.0)], None, 0.0)
    assert e.value.field == "point_loads[1].y"


def test_loads_only_needs_no_stiffness_check():
    r = solve_cantilever([0.0, 1.0], const(2.0), zero, [PointLoad(1.0, force=-1.0)], None, 0.0)
    assert r.shear[0] == pytest.approx(1.0, rel=1e-15)
