"""Round-3 verifier (PR #41): exact kink constant of the 7-node LE-radius stencil (VB-1).

The degree-6 polynomial p interpolating f(t) = |t|³ at the nodes t_i = i − σ (i = −3 … 3; the
kink at t = 0 lies a fraction σ of a spacing from the centre node) has p''(0) = G(σ). With
x(y) = y²/a² − (2b/a⁴)|y|³ + … the interpolant's curvature error is G·|b/a|·h/a (h the node
spacing), so G is the constant of the kink bound.

G(σ) = Σ_i |i − σ|³ · L_i''(σ) in the variable u = t + σ, where L_i(u) = Π_{k≠i}(u − k)/(i − k).
For 0 ≤ σ < 1, |i − σ|³ = (i − σ)³ for i ≥ 1 and (σ − i)³ for i ≤ 0, so G is a polynomial in σ
there with rational coefficients, computed here exactly with ``fractions.Fraction``.

Also: the worst non-uniform 7-node stencil (longest gap 1, kink within half the adjacent gap of
the centre node), by random search with local refinement in float64, the best candidates
re-evaluated in exact rationals; and the smooth-nose (circle) error E_s at h/r = 0.1, 0.15, 0.2.

Pure Python (fractions, random, math) plus NumPy for the float search. Run:
``uv run python validation/scripts/airfoil_import_r3_kink_exact.py``.
"""

from __future__ import annotations

import math
import random
import zlib
from fractions import Fraction as F

Poly = list[F]  # coefficients, increasing degree


def pmul(a: Poly, b: Poly) -> Poly:
    out = [F(0)] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[i + j] += x * y
    return out


def padd(a: Poly, b: Poly) -> Poly:
    n = max(len(a), len(b))
    return [(a[i] if i < len(a) else F(0)) + (b[i] if i < len(b) else F(0)) for i in range(n)]


def pscale(a: Poly, c: F) -> Poly:
    return [x * c for x in a]


def pder(a: Poly) -> Poly:
    return [a[i] * i for i in range(1, len(a))] or [F(0)]


def peval(a: Poly, x: F) -> F:
    r = F(0)
    for c in reversed(a):
        r = r * x + c
    return r


def G_poly() -> Poly:
    """G(σ) as a polynomial in σ, valid for 0 ≤ σ < 1."""
    nodes = range(-3, 4)
    g: Poly = [F(0)]
    for i in nodes:
        num: Poly = [F(1)]
        den = F(1)
        for k in nodes:
            if k != i:
                num = pmul(num, [F(-k), F(1)])  # (u − k)
                den *= i - k
        l2 = pscale(pder(pder(num)), 1 / den)  # L_i''(u), evaluated at u = σ: same polynomial
        base = [F(i), F(-1)] if i >= 1 else [F(-i), F(1)]  # (i − σ) or (σ − i)
        f = pmul(pmul(base, base), base)
        g = padd(g, pmul(f, l2))
    while len(g) > 1 and g[-1] == 0:
        g.pop()
    return g


def G_nodes_exact(t: list[F]) -> F:
    """p''(0) for the interpolant of |t|³ at arbitrary rational nodes (Lagrange form)."""
    tot = F(0)
    for i, ti in enumerate(t):
        num: Poly = [F(1)]
        den = F(1)
        for k, tk in enumerate(t):
            if k != i:
                num = pmul(num, [-tk, F(1)])
                den *= ti - tk
        tot += abs(ti) ** 3 * 2 * num[2] / den  # p''(0) = 2·(coefficient of t²)
    return tot


def roots_in(p: Poly, lo: F, hi: F, tol: F = F(1, 10**30)) -> list[F]:
    """Real roots of p in [lo, hi] by exact sign-change bisection on a fine rational grid."""
    out = []
    n = 2000
    xs = [lo + (hi - lo) * k / n for k in range(n + 1)]
    vs = [peval(p, x) for x in xs]
    for k in range(n):
        a, b, fa, fb = xs[k], xs[k + 1], vs[k], vs[k + 1]
        if fa == 0:
            out.append(a)
            continue
        if fa * fb < 0:
            while b - a > tol:
                m = (a + b) / 2
                fm = peval(p, m)
                if fa * fm <= 0:
                    b = m
                else:
                    a, fa = m, fm
            out.append((a + b) / 2)
    if vs[-1] == 0:
        out.append(hi)
    return out


def nonuniform_search(n_starts: int = 20000, seed: str = "r3-vb1") -> tuple[float, list[float]]:
    import numpy as np

    rng = random.Random(zlib.crc32(seed.encode()))

    def g_of(gaps: list[float], sig: float) -> float:
        # nodes: t_0 = −σ·(adjacent gap on the kink side); gaps g1..g6 left to right
        m = max(gaps)
        gaps = [x / m for x in gaps]
        pos = [0.0]
        for x in gaps:
            pos.append(pos[-1] + x)
        c = pos[3]  # centre node j
        side = gaps[3] if sig >= 0 else gaps[2]
        kink = c + sig * side  # |σ| ≤ ½ of the adjacent gap
        t = np.array(pos) - kink
        v = np.vander(t, 7, increasing=True)
        coef = np.linalg.solve(v, np.abs(t) ** 3)
        return 2.0 * coef[2]

    best, arg = -math.inf, None
    pool = []
    for _ in range(n_starts):  # plain random stencils
        gaps = [rng.uniform(0.05, 1.0) for _ in range(6)]
        sig = rng.uniform(-0.5, 0.5)
        pool.append((g_of(gaps, sig), gaps, sig))
    pool.sort(key=lambda r: -r[0])
    starts = pool[:200] + rng.sample(pool[200:], 300)  # refine the best 200 and 300 others
    for val, gaps, sig in starts:
        step = 0.1
        for _ in range(300):  # coordinate-wise hill climb with shrinking step
            improved = False
            for k in range(7):
                for d in (step, -step):
                    gg, ss = list(gaps), sig
                    if k < 6:
                        gg[k] = min(1.0, max(1e-3, gg[k] + d))
                    else:
                        ss = min(0.5, max(-0.5, ss + d))
                    v2 = g_of(gg, ss)
                    if v2 > val:
                        gaps, sig, val, improved = gg, ss, v2, True
            if not improved:
                step *= 0.5
                if step < 1e-9:
                    break
        if val > best:
            best, arg = val, [*gaps, sig]
    return best, arg


def circle_error(h_over_r: float, sigma: float) -> float:
    """Relative radius error of the 7-node degree-6 x(y) fit on a unit circle, nodes equally
    spaced in arc angle with chord h between neighbours, LE at θ = 0 a fraction σ off node j."""
    import numpy as np

    dth = 2 * math.asin(h_over_r / 2)
    th = (np.arange(-3, 4) - sigma) * dth
    y, x = np.sin(th), 1 - np.cos(th)
    c = np.linalg.solve(np.vander(y, 7, increasing=True), x)
    x1, x2 = c[1], 2 * c[2]
    return (1 + x1 * x1) ** 1.5 / abs(x2) - 1.0


def main() -> None:
    g = G_poly()
    print("G(σ) coefficients (σ^0 … σ^n):", [str(c) for c in g])
    for s in (F(0), F(1, 5), F(3, 10), F(1, 2)):
        print(f"G({s}) = {peval(g, s)} = {float(peval(g, s)):.6f}")
    crit = roots_in(pder(g), F(0), F(1, 2))
    cands = [F(0), F(1, 2), *crit]
    vals = [(peval(g, c), c) for c in cands]
    gmax, smax = max(vals)
    gmin = min(peval(g, F(k, 1000)) for k in range(0, 501))
    print("critical points of G in [0, 1/2]:", [float(c) for c in crit])
    print(f"max G on [0, 1/2] = {gmax} = {float(gmax):.8f} at σ = {float(smax)}")
    print("20791/11520 =", F(20791, 11520), "equal:", gmax == F(20791, 11520))
    print(f"min G on a 1/1000 grid of [0, 1/2] = {float(gmin):.6f} (> 0: kink error one-signed)")
    print("G(σ) for σ in (1/2, 1) (if the stencil were not re-centred):",
          [round(float(peval(g, F(k, 10))), 4) for k in range(5, 10)])
    # exact check of the uniform result with the general routine
    for s in (F(0), F(1, 2)):
        print(f"exact nodes check σ={s}:", G_nodes_exact([F(i) - s for i in range(-3, 4)]))
    best, arg = nonuniform_search()
    print(f"non-uniform search: best G = {best:.10f} (20791/11520 = {20791 / 11520:.10f})")
    print("  at gaps/σ:", [round(v, 6) for v in arg])
    # re-evaluate the best candidate exactly (rationalised)
    gaps = [F(v).limit_denominator(10**6) for v in arg[:6]]
    m = max(gaps)
    gaps = [x / m for x in gaps]
    sig = F(arg[6]).limit_denominator(10**6)
    pos = [F(0)]
    for x in gaps:
        pos.append(pos[-1] + x)
    side = gaps[3] if sig >= 0 else gaps[2]
    kink = pos[3] + sig * side
    ex = G_nodes_exact([p - kink for p in pos])
    print(f"  exact at the rationalised candidate: {float(ex):.10f}; "
          f"≤ 20791/11520: {ex <= F(20791, 11520)}")
    for hr in (0.1, 0.15, 0.2):
        worst = max(abs(circle_error(hr, s / 100)) for s in range(0, 51))
        print(f"circle E_s(h/r = {hr}) worst over σ = {worst:.4e}")
    es = max(abs(circle_error(0.2, s / 100)) for s in range(0, 51))
    ek = 20791 / 11520 * 0.45 * 0.0211
    print(f"E_k at the domain edge (G·0.45·0.0211) = {ek:.5f}; "
          f"preservation E_k + 2E_s = {ek + 2 * es:.5f} (≤ 0.02: {ek + 2 * es <= 0.02}); "
          f"accuracy E_k + E_s = {ek + es:.5f} (≤ 0.0186: {ek + es <= 0.0186})")
    print(f"largest admissible kink coefficient: (0.02 − 2E_s)/(G·0.45) = "
          f"{(0.02 - 2 * es) / (20791 / 11520 * 0.45):.5f}")


if __name__ == "__main__":
    main()
