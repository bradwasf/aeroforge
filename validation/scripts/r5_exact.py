# ruff: noqa: RUF002, RUF003
"""Round-5 re-check (report §19): exact oracles shared by the round-5 tests and scripts.

Written independently of the library and of the round-4 scripts. All decisions are exact
(``fractions.Fraction``); floating point is used only to *search* for witnesses.

* :func:`exact_psd` — rational LDLᵀ with pivoting on zeros (PSD iff every pivot ≥ 0 and a zero
  pivot has a zero row).
* :func:`sym_box` — the admissible entries of a *symmetric* ``P`` with ``|M − P| ≤ atol``:
  ``lo = max(M − A, Mᵀ − Aᵀ)``, ``hi = min(M + A, Mᵀ + Aᵀ)`` (exact).
* :func:`pair_feasible` — exact feasibility of one principal 2×2 sub-problem, derived from the
  rank-one dual (a 2×2 PSD ``Z`` restricted to a sign quadrant is a sum of rank-one terms of
  that quadrant): with ``Uᵢ = Mᵢᵢ + Aᵢᵢ``, the pair is feasible iff ``lo ≤ hi`` (exactly, for
  the off-diagonal entry), ``Uᵢ, Uⱼ ≥ 0``, and both quadrant forms are copositive:
  ``hi < 0 ⇒ hi² ≤ UᵢUⱼ`` (``xy > 0`` quadrant, worst covariance ``hi``) and
  ``lo > 0 ⇒ lo² ≤ UᵢUⱼ`` (``xy < 0`` quadrant). Not the library's formulation (``δ``).
* :func:`classify` — exact class of ``(M, atol)``: ``"feasible"`` (a rational Gram matrix
  ``GGᵀ`` in the box), ``"infeasible"`` (an empty box, or ``Z = VVᵀ ⪰ 0`` with
  ``max_{P ∈ box} ⟨Z, P⟩ < 0``, which no PSD ``P`` can satisfy since ``⟨Z, P⟩ ≥ 0``) or
  ``"undecided"``. Search: Dykstra's projection of ``M`` onto box ∩ PSD (primal, on boxes
  shrunk towards their centre so that rounding cannot push the witness out) and von Neumann
  alternating projections (dual: ``Z`` is the negative part of the box iterate, i.e. the
  separating direction of the closest pair).
"""

from __future__ import annotations

from fractions import Fraction

import numpy as np
from scipy.optimize import minimize

ETA = 2.0**-1074


def fr(x) -> Fraction:
    return Fraction(float(x))


def exact_psd(m) -> bool:
    a = [[Fraction(x) for x in row] for row in m]
    n = len(a)
    for k in range(n):
        piv = a[k][k]
        if piv < 0:
            return False
        if piv == 0:
            if any(a[k][j] != 0 or a[j][k] != 0 for j in range(k + 1, n)):
                return False
            continue
        for i in range(k + 1, n):
            f = a[i][k] / piv
            if f:
                for j in range(k + 1, n):
                    a[i][j] -= f * a[k][j]
    return True


def sym_exact(m):
    n = m.shape[0]
    return [[(fr(m[i, j]) + fr(m[j, i])) / 2 for j in range(n)] for i in range(n)]


def sym_box(m, atol):
    n = m.shape[0]
    lo = [
        [max(fr(m[i, j]) - fr(atol[i, j]), fr(m[j, i]) - fr(atol[j, i])) for j in range(n)]
        for i in range(n)
    ]
    hi = [
        [min(fr(m[i, j]) + fr(atol[i, j]), fr(m[j, i]) + fr(atol[j, i])) for j in range(n)]
        for i in range(n)
    ]
    return lo, hi


def pair_feasible(m, atol, i, j) -> bool:
    ui = fr(m[i, i]) + fr(atol[i, i])
    uj = fr(m[j, j]) + fr(atol[j, j])
    lo = max(fr(m[i, j]) - fr(atol[i, j]), fr(m[j, i]) - fr(atol[j, i]))
    hi = min(fr(m[i, j]) + fr(atol[i, j]), fr(m[j, i]) + fr(atol[j, i]))
    if lo > hi or ui < 0 or uj < 0:
        return False
    if hi < 0 and hi * hi > ui * uj:
        return False
    return not (lo > 0 and lo * lo > ui * uj)


def any_pair_infeasible(m, atol) -> bool:
    n = m.shape[0]
    return any(not pair_feasible(m, atol, i, j) for i in range(n) for j in range(i + 1, n))


def _gram(g):
    gf = [[fr(x) for x in row] for row in g]
    n, k = len(gf), len(gf[0]) if gf else 0
    return [[sum(gf[i][t] * gf[j][t] for t in range(k)) for j in range(n)] for i in range(n)]


def gram_in_box(g, lo, hi) -> bool:
    p = _gram(g)
    n = len(p)
    return all(lo[i][j] <= p[i][j] <= hi[i][j] for i in range(n) for j in range(n))


def dual_value(v, lo, hi) -> Fraction:
    """``max_{P ∈ box} ⟨VVᵀ, P⟩`` (exact): ``Zᵢⱼ·hiᵢⱼ`` where ``Zᵢⱼ > 0``, ``Zᵢⱼ·loᵢⱼ`` otherwise."""
    z = _gram(v)
    n = len(z)
    tot = Fraction(0)
    for i in range(n):
        for j in range(n):
            zij = z[i][j]
            tot += zij * (hi[i][j] if zij > 0 else lo[i][j])
    return tot


def _psd_part(y):
    w, v = np.linalg.eigh(0.5 * (y + y.T))
    return (v * np.clip(w, 0.0, None)) @ v.T, w, v


def classify(m, atol, iters=1500):
    """``("feasible" | "infeasible" | "undecided", witness)`` — exact, independent of the library."""
    n = m.shape[0]
    lo, hi = sym_box(m, atol)
    if any(lo[i][j] > hi[i][j] for i in range(n) for j in range(n)):
        return "infeasible", "empty box"
    scale = max(float(np.max(np.abs(m))), float(np.max(atol)))
    if scale == 0.0:
        return "feasible", "zero"
    # search coordinates: P = D P' D with D = diag(2^kᵢ) ≈ diag(√(|Mᵢᵢ| + atolᵢᵢ)) (powers of two,
    # so witnesses map back exactly); the PSD cone is invariant, the box scales entrywise
    u = np.abs(np.diag(m)) + np.diag(atol)
    u = np.where(u > 0, u, scale)
    d = np.ldexp(1.0, (np.frexp(np.sqrt(u))[1] - 1).astype(int))
    dd = d[:, None] * d[None, :]
    lof = np.array([[float(x) for x in row] for row in lo]) / dd
    hif = np.array([[float(x) for x in row] for row in hi]) / dd
    ms = 0.5 * (m + m.T) / dd

    def dual_from(x):
        _, w, v = _psd_part(x)
        neg = w < 0
        if np.any(neg):
            for cand in (v[:, neg] * np.sqrt(-w[neg]), v[:, :1]):
                cand = cand / d[:, None]
                if dual_value(cand, lo, hi) < 0:
                    return cand
        return None

    def gram_of(y):
        w, v = np.linalg.eigh(0.5 * (y + y.T))
        keep = w > 0
        if not np.any(keep):
            return np.zeros((n, 1))
        return d[:, None] * (v[:, keep] * np.sqrt(w[keep]))

    # dual: von Neumann alternating projections between the box and the PSD cone; the negative
    # part of the box iterate is the separating direction of the closest pair
    x = np.clip(ms, lof, hif)
    for it in range(iters):
        if it % 25 == 0:
            z = dual_from(x)
            if z is not None:
                return "infeasible", z
        k, _, _ = _psd_part(x)
        x_new = np.clip(k, lof, hif)
        if np.array_equal(x_new, x):
            break
        x = x_new
    z = dual_from(x)
    if z is not None:
        return "infeasible", z
    # dual refinement: minimise the smoothed max_{P ∈ box} ⟨VVᵀ, P⟩ over ‖V‖_F = 1 (L-BFGS),
    # from the AP direction, the negative eigenvectors of the box iterate and of sym(M)
    mid, rad = 0.5 * (lof + hif), 0.5 * (hif - lof)
    _, w, v = _psd_part(x)
    _, _ws, vs = _psd_part(ms)
    starts = [v[:, :1], vs[:, :1], v[:, w < 0] if np.any(w < 0) else v[:, :2], np.eye(n)]
    for v0 in starts:
        r = v0.shape[1]

        def obj(t, r=r):
            vv = t.reshape(n, r)
            vv = vv / np.sqrt(np.sum(vv * vv))
            zz = vv @ vv.T
            return float(np.sum(zz * mid) + np.sum(np.sqrt(zz * zz + 1e-24) * rad))

        res = minimize(obj, v0.ravel(), method="L-BFGS-B", options={"maxiter": 500})
        vv = res.x.reshape(n, r)
        if res.fun < 0 and dual_value(vv / d[:, None], lo, hi) < 0:
            return "infeasible", vv / d[:, None]
    # primal: alternating projections onto (box shrunk towards its centre) ∩ PSD; the PSD
    # iterate's Gram factor is the witness (exactly PSD as a rational Gram matrix)
    c = 0.5 * (lof + hif)
    for shrink in (0.0, 1e-3, 0.02, 0.1, 0.3):
        blo, bhi = lof + shrink * (c - lof), hif - shrink * (hif - c)
        x = np.clip(ms, blo, bhi)
        for it in range(iters):
            k, _, _ = _psd_part(x)
            if it % 25 == 24 and gram_in_box(gram_of(k), lo, hi):
                return "feasible", gram_of(k)
            x_new = np.clip(k, blo, bhi)
            if np.array_equal(x_new, x):
                break
            x = x_new
        for y in (k, x):
            g = gram_of(y)
            if gram_in_box(g, lo, hi):
                return "feasible", g
    # primal refinement: minimise Σ relu(|GGᵀ − mid| − 0.9·rad)² over G (L-BFGS), from the AP
    # iterate; the exact check decides
    g0 = gram_of(k) / d[:, None]
    for eps in (0.1, 0.01):

        def objp(t, eps=eps, r=g0.shape[1]):
            g = t.reshape(n, r)
            d = np.abs(g @ g.T - mid) - (1 - eps) * rad
            return float(np.sum(np.clip(d, 0, None) ** 2))

        res = minimize(objp, g0.ravel(), method="L-BFGS-B", options={"maxiter": 800})
        g = res.x.reshape(n, -1)
        g = d[:, None] * g
        if gram_in_box(g, lo, hi):
            return "feasible", g
    return "undecided", None


def verdict(m, atol):
    from aeroforge.estimation import CovarianceError, check_noise_covariance

    try:
        return check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except CovarianceError:
        return "rejected"
