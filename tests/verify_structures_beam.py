"""Independent verification of ``solve_cantilever`` (Euler–Bernoulli bending, additive shear
deflection, St Venant twist).

Pre-registered in validation/reports/structures-verification.md Part 1 §1.4 (B1–B8) before
any of these tests was run. Oracle: exact rational piecewise-polynomial integration
(tests/_verify_structures_oracles.py, ``cantilever``). Meshes, loads and stiffnesses are
dyadic, so the float input equals the rational one. Tolerance 1e-12 relative to the largest
magnitude of each quantity along the beam.
"""

from __future__ import annotations

import itertools
import math
import random
from fractions import Fraction as F

import numpy as np
import pytest
from _verify_structures_oracles import cantilever, poly_to_callable

from aeroforge.analyses.structures import ElementStiffness, PointLoad, solve_cantilever

TOL = 1e-12
L = F(2)
EI, GJ, FS = F(1536), F(640), F(1, 4096)  # N m², N m², 1/N (f_s/G)


def mesh(kind: str) -> list[F]:
    if kind == "1":
        return [F(0), L]
    if kind == "3":
        return [F(0), F(1, 2), F(5, 4), L]
    rng = random.Random(17)
    inner = sorted({F(rng.randint(1, 255), 128) for _ in range(40)})[:16]
    pts = sorted(set([F(0), F(1, 2), *inner, L]))
    return pts


def run(y, polys, tpolys=None, pf=None, pt=None, ei=None, gj=None, fs=None, xsc=None, x_ref=F(0)):
    n = len(y) - 1
    tpolys = tpolys or [[F(0)]] * n
    pf, pt = pf or {}, pt or {}
    ei = ei or [EI] * n
    gj = gj or [GJ] * n
    fs = fs or [FS] * n
    xsc = xsc or [F(0)] * n
    ex = cantilever(y, polys, tpolys, pf, pt, ei, gj, fs, xsc, x_ref)
    pls = [PointLoad(float(y[k]), force=float(pf.get(k, 0)), torque=float(pt.get(k, 0)))
           for k in sorted(set(pf) | set(pt))]
    stiff = ElementStiffness(np.array([float(v) for v in ei]), np.array([float(v) for v in gj]),
                             np.array([float(v) for v in fs]), np.array([float(v) for v in xsc]))
    res = solve_cantilever([float(v) for v in y], poly_to_callable(polys), poly_to_callable(tpolys),
                           pls, stiff, float(x_ref))
    return ex, res


def assert_matches(ex, res, tol=TOL):
    for name in ("shear", "moment", "slope", "deflection", "shear_deflection", "twist"):
        want = getattr(ex, name)
        got = getattr(res, name)
        scale = max(abs(v) for v in want) or F(1)
        for g, w in zip(got, want, strict=True):
            assert abs(F(float(g)) - w) <= tol * scale, (name, float(g), float(w))
    assert abs(F(res.total_load) - ex.total_load) <= TOL * abs(ex.total_load)


# --------------------------------------------------------------------------------------------
# B1 closed forms [ASM-B4 Table B4.1.1-2], upward loads
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["1", "3", "17"])
def test_B1_uniform_load(kind):
    """S₀ = wL, M₀ = wL²/2, w(L) = wL⁴/(8EI), θ(L) = wL³/(6EI)."""
    y = mesh(kind)
    w = F(3, 4)
    ex, res = run(y, [[w]] * (len(y) - 1))
    assert_matches(ex, res)
    for got, want in ((res.shear[0], w * L), (res.moment[0], w * L**2 / 2),
                      (res.deflection[-1], w * L**4 / (8 * EI)), (res.slope[-1], w * L**3 / (6 * EI))):
        assert abs(F(float(got)) - want) <= TOL * abs(want)


@pytest.mark.parametrize("kind", ["1", "3", "17"])
def test_B1_tip_load(kind):
    """w(L) = PL³/(3EI), θ(L) = PL²/(2EI), S = P everywhere."""
    y = mesh(kind)
    P = F(5, 8)
    ex, res = run(y, [[F(0)]] * (len(y) - 1), pf={len(y) - 1: P})
    assert_matches(ex, res)
    assert abs(F(float(res.deflection[-1])) - P * L**3 / (3 * EI)) <= TOL * P * L**3 / (3 * EI)
    assert abs(F(float(res.slope[-1])) - P * L**2 / (2 * EI)) <= TOL * P * L**2 / (2 * EI)
    assert all(abs(F(float(s)) - P) <= TOL * P for s in res.shear)


@pytest.mark.parametrize("kind", ["3", "17"])
def test_B1_intermediate_point_load(kind):
    """Load P at a = L/4: w(L) = P a²(3L − a)/(6EI)."""
    y = mesh(kind)
    a = L / 4
    assert a in y
    P = F(7, 16)
    ex, res = run(y, [[F(0)]] * (len(y) - 1), pf={y.index(a): P})
    assert_matches(ex, res)
    want = P * a * a * (3 * L - a) / (6 * EI)
    assert abs(F(float(res.deflection[-1])) - want) <= TOL * want


@pytest.mark.parametrize("kind", ["1", "3", "17"])
def test_B1_triangular_load(kind):
    """p = w₀(1 − y/L): S₀ = w₀L/2, M₀ = w₀L²/6, w(L) = w₀L⁴/(30EI)."""
    y = mesh(kind)
    w0 = F(9, 8)
    ex, res = run(y, [[w0, -w0 / L]] * (len(y) - 1))
    assert_matches(ex, res)
    for got, want in ((res.shear[0], w0 * L / 2), (res.moment[0], w0 * L**2 / 6),
                      (res.deflection[-1], w0 * L**4 / (30 * EI))):
        assert abs(F(float(got)) - want) <= TOL * abs(want)


# --------------------------------------------------------------------------------------------
# B2 polynomial loads up to the documented degree 8
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("deg", [3, 8])
@pytest.mark.parametrize("kind", ["3", "17"])
def test_B2_polynomial_loads(deg, kind):
    y = mesh(kind)
    rng = random.Random(deg * 100 + len(y))
    polys = [[F(rng.randint(-64, 64), 64) for _ in range(deg + 1)] for _ in range(len(y) - 1)]
    ex, res = run(y, polys)
    assert_matches(ex, res)


# --------------------------------------------------------------------------------------------
# B3 shear (Timoshenko) deflection
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["1", "17"])
def test_B3_shear_deflection(kind):
    """Tip load: w_s(L) = P L f_s/G and total PL³/(3EI) + P L f_s/G (Timoshenko with
    κGA ≡ G/f_s); uniform load: w_s(L) = w L² f_s/(2G)."""
    y = mesh(kind)
    n = len(y) - 1
    P, w = F(3, 2), F(5, 4)
    _, res = run(y, [[F(0)]] * n, pf={n: P})
    assert abs(F(float(res.shear_deflection[-1])) - P * L * FS) <= TOL * P * L * FS
    tot = F(float(res.deflection[-1])) + F(float(res.shear_deflection[-1]))
    want = P * L**3 / (3 * EI) + P * L * FS
    assert abs(tot - want) <= TOL * want
    _, res = run(y, [[w]] * n)
    assert abs(F(float(res.shear_deflection[-1])) - w * L * L * FS / 2) <= TOL * w * L * L * FS / 2


# --------------------------------------------------------------------------------------------
# B4 twist
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["1", "3", "17"])
def test_B4_twist(kind):
    """Tip torque: θ(L) = T L/(GJ). Tip force P on the axis x_ref with the shear centre at
    x_sc: T_sc = T − (x_ref − x_sc) P, θ(L) = T_sc L/(GJ). Linear distributed torque
    τ = τ₀(1 − y/L): T(y) = τ₀(L − y)²/(2L), θ(L) = ∫₀ᴸ T(y)/GJ = τ₀L²/(6GJ).
    (First run: the docstring had τ₀L²/(3GJ), a derivation error in this test, corrected.)"""
    y = mesh(kind)
    n = len(y) - 1
    zero = [[F(0)]] * n
    T, P, xr, xs = F(3, 4), F(1, 2), F(1, 8), F(3, 8)
    _, res = run(y, zero, pt={n: T})
    assert abs(F(float(res.twist[-1])) - T * L / GJ) <= TOL * T * L / GJ
    ex, res = run(y, zero, pf={n: P}, pt={n: T}, xsc=[xs] * n, x_ref=xr)
    want = (T - (xr - xs) * P) * L / GJ
    assert abs(F(float(res.twist[-1])) - want) <= TOL * abs(want)
    assert_matches(ex, res)
    t0 = F(5, 16)
    ex, res = run(y, zero, tpolys=[[t0, -t0 / L]] * n)
    assert abs(F(float(res.twist[-1])) - t0 * L * L / (6 * GJ)) <= TOL * t0 * L * L / (6 * GJ)
    assert_matches(ex, res)


# --------------------------------------------------------------------------------------------
# B5 element-wise stiffness, mixed loads
# --------------------------------------------------------------------------------------------
def test_B5_stepped_stiffness_mixed_loads():
    y = mesh("17")
    n = len(y) - 1
    rng = random.Random(55)
    ei = [F(rng.randint(512, 4096)) for _ in range(n)]
    gj = [F(rng.randint(128, 1024)) for _ in range(n)]
    fs = [F(rng.randint(1, 32), 2**16) for _ in range(n)]
    xsc = [F(rng.randint(-32, 32), 64) for _ in range(n)]
    cubic = [F(1), F(-1, 2), F(3, 8), F(-1, 16)]
    polys = [cubic] * n
    tpolys = [[F(1, 8), F(1, 32)]] * n
    pf = {3: F(-5, 4), 9: F(7, 8), n: F(1, 2)}
    pt = {5: F(1, 16), n: F(-3, 32)}
    ex, res = run(y, polys, tpolys, pf, pt, ei, gj, fs, xsc, x_ref=F(1, 4))
    assert_matches(ex, res)


# --------------------------------------------------------------------------------------------
# B6 smooth non-polynomial load
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("n", [4, 16])
def test_B6_cosine_load(n):
    """p = cos(k y), k = π/(2L): M(y) = (L − y)/k − cos(ky)/k², S₀ = 1/k, M₀ = L/k − 1/k²,
    θ(L) = (L²/(2k) − 1/k³)/EI, w(L) = (L³/(3k) − 1/k⁴)/EI (derived in the report)."""
    Lf, ei = 2.0, 1536.0
    k = math.pi / (2 * Lf)
    y = np.linspace(0.0, Lf, n + 1)
    stiff = ElementStiffness(np.full(n, ei), np.full(n, 1.0), np.zeros(n), np.zeros(n))
    res = solve_cantilever(y, lambda s, j: np.cos(k * s), lambda s, j: np.zeros_like(s), [], stiff, 0.0)
    for got, want in ((res.shear[0], 1 / k), (res.moment[0], Lf / k - 1 / k**2),
                      (res.slope[-1], (Lf**2 / (2 * k) - 1 / k**3) / ei),
                      (res.deflection[-1], (Lf**3 / (3 * k) - 1 / k**4) / ei)):
        assert abs(got - want) <= TOL * abs(want), (got, want)


# --------------------------------------------------------------------------------------------
# B7 load balance
# --------------------------------------------------------------------------------------------
def test_B7_load_balance():
    y = mesh("17")
    n = len(y) - 1
    polys = [[F(1, 2), F(1, 4)]] * n
    pf = {0: F(3), 4: F(-1, 2), n: F(1, 8)}
    _ex, res = run(y, polys, pf=pf)
    total = sum(((F(1, 2) * (b - a) + F(1, 8) * (b * b - a * a)) for a, b in itertools.pairwise(y)), F(0)) + sum(pf.values())
    assert abs(F(res.total_load) - total) <= TOL * abs(total)
    assert abs(F(float(res.shear[0])) - total) <= TOL * abs(total)


# --------------------------------------------------------------------------------------------
# B8 input validation
# --------------------------------------------------------------------------------------------
def _stiff(n, ei=1.0, gj=1.0):
    return ElementStiffness(np.full(n, ei), np.full(n, gj), np.zeros(n), np.zeros(n))


def _zero(s, j):
    return np.zeros_like(s)


def _one(s, j):
    return np.ones_like(s)


@pytest.mark.parametrize("y,pls", [
    ([0.0, 1.0, 1.0, 2.0], []),
    ([0.0, 2.0, 1.0], []),
    ([0.0, 1.0, 2.0], [PointLoad(1.5, force=1.0)]),
], ids=["repeated-node", "decreasing", "off-node-load"])
def test_B8_invalid_inputs_rejected(y, pls):
    with pytest.raises(ValueError):
        solve_cantilever(y, _one, _zero, pls, _stiff(len(y) - 1), 0.0)


SV3 = ("SV-3 (medium): solve_cantilever applies a point load whose position is NaN at the "
       "root node without error (argmin of NaN distances is 0 and the off-node check compares "
       "NaN), giving a finite, plausible-looking result")
SV4 = ("SV-4 (low): solve_cantilever does not reject a NaN node (passes the monotonicity check), "
       "an infinite point force, zero/negative/NaN EI or GJ, or stiffness arrays of the wrong "
       "length (IndexError)")


@pytest.mark.xfail(strict=True, reason=SV3)
def test_B8_nan_point_load_position_rejected():
    with pytest.raises(ValueError):
        solve_cantilever([0.0, 1.0, 2.0], _zero, _zero, [PointLoad(math.nan, force=1.0)], _stiff(2), 0.0)


@pytest.mark.xfail(strict=True, reason=SV4)
@pytest.mark.parametrize("case", ["nan-node", "inf-force", "zero-ei",
                                  "negative-gj", "nan-ei", "short-stiffness"])
def test_B8_nonfinite_and_nonphysical_rejected(case):
    y = [0.0, 1.0, 2.0]
    pls: list[PointLoad] = []
    st = _stiff(2)
    if case == "nan-node":
        y = [0.0, math.nan, 2.0]
    elif case == "inf-force":
        pls = [PointLoad(2.0, force=math.inf)]
    elif case == "zero-ei":
        st = _stiff(2, ei=0.0)
    elif case == "negative-gj":
        st = _stiff(2, gj=-1.0)
    elif case == "nan-ei":
        st = _stiff(2, ei=math.nan)
    elif case == "short-stiffness":
        st = _stiff(1)
    with pytest.raises(ValueError):
        solve_cantilever(y, _one, _zero, pls, st, 0.0)
