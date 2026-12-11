# ruff: noqa: RUF002
"""Round-4 re-check (report §17, items 4c, 4e, 4f): how often does a matrix outside ``atol``
slip through the declared verdict as ``not_excluded``?

Every matrix is classified **independently of the library** and **exactly**:

* *feasible*: a float matrix ``G`` is found with ``|M − G Gᵀ| ≤ atol`` checked in exact
  rationals (``G Gᵀ`` is exactly PSD, being a Gram matrix of rationals);
* *infeasible*: a float matrix ``V`` is found with ``⟨M, Z⟩ + ⟨atol, |Z|⟩ < 0`` for
  ``Z = V Vᵀ`` (exactly PSD), evaluated in exact rationals. This is the separating-hyperplane
  certificate: for PSD ``P`` with ``|M − P| ≤ atol``, ``⟨M, Z⟩ = ⟨P, Z⟩ + ⟨M − P, Z⟩ ≥
  0 − ⟨atol, |Z|⟩``; conversely the PSD cone and the box are closed, convex and (the box)
  compact, so if they are disjoint such a ``Z ⪰ 0`` exists. The library's certificates are
  the rank-one special case ``Z = v vᵀ``;
* *undecided*: neither search succeeded.

Searches: ``scipy.optimize.minimize`` (L-BFGS-B) on smooth surrogates, several starts. The
search is heuristic; only the exact check decides a class.

Run: ``uv run python validation/scripts/r4_declared_verdict.py`` (writes
``r4_declared_verdict_results.json`` next to this file).
"""

from __future__ import annotations

import json
import os
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
from aeroforge.estimation import CovarianceError, check_noise_covariance
from scipy.optimize import minimize

OUT = Path(__file__).with_name("r4_declared_verdict_results.json")


def fr(a):
    return [[Fraction(float(x)) for x in row] for row in np.asarray(a)]


def gram_exact(g):
    gf = fr(g)
    n, k = len(gf), len(gf[0])
    return [[sum(gf[i][t] * gf[j][t] for t in range(k)) for j in range(n)] for i in range(n)]


def exact_psd(a) -> bool:
    m = [[Fraction(x) for x in row] for row in a]
    n = len(m)
    for k in range(n):
        piv = m[k][k]
        if piv < 0:
            return False
        if piv == 0:
            if any(m[k][j] != 0 for j in range(k + 1, n)):
                return False
            continue
        for i in range(k + 1, n):
            f = m[i][k] / piv
            if f:
                for j in range(k + 1, n):
                    m[i][j] -= f * m[k][j]
    return True


def exact_within(m, atol, p) -> bool:
    mf, af = fr(m), fr(atol)
    n = len(mf)
    return all(abs(mf[i][j] - Fraction(p[i][j])) <= af[i][j] for i in range(n) for j in range(n))


def exact_dual_value(m, atol, v):
    z = gram_exact(v)
    mf, af = fr(m), fr(atol)
    n = len(mf)
    return sum(mf[i][j] * z[i][j] + af[i][j] * abs(z[i][j]) for i in range(n) for j in range(n))


def _sabs(x, eps):
    return np.sqrt(x * x + eps * eps)


def find_infeasibility(m, atol, rng, starts=12):
    """Minimise ⟨M, VVᵀ⟩ + ⟨A, |VVᵀ|⟩ over ‖V‖_F = 1 (smooth |·|), V of rank 1 and n."""
    n = m.shape[0]
    s = 0.5 * (m + m.T)
    scale = max(float(np.max(np.abs(s))), float(np.max(atol)), 1e-300)
    ms, a = s / scale, atol / scale
    _, ev = np.linalg.eigh(ms)
    d = np.sqrt(np.clip(np.abs(np.diag(ms)), 1e-300, None))
    _, ec = np.linalg.eigh(ms / d[:, None] / d[None, :])
    inits = [ev[:, [0]], (ec[:, [0]] / d[:, None])]
    for _ in range(starts):
        r = int(rng.choice([1, n]))
        inits.append(rng.standard_normal((n, r)))
    best = None
    for v0 in inits:
        r = v0.shape[1]

        def obj(x, r=r):
            v = x.reshape(n, r)
            nv = np.sqrt(np.sum(v * v))
            v = v / nv
            z = v @ v.T
            return float(np.sum(ms * z) + np.sum(a * _sabs(z, 1e-12)))

        res = minimize(obj, v0.ravel(), method="L-BFGS-B", options={"maxiter": 400})
        v = res.x.reshape(n, r)
        v = v / np.sqrt(np.sum(v * v))
        if best is None or res.fun < best[0]:
            best = (res.fun, v)
        if res.fun < -1e-9 and exact_dual_value(m, atol, v) < 0:
            return v
    if best is not None and exact_dual_value(m, atol, best[1]) < 0:
        return best[1]
    return None


def find_feasibility(m, atol, rng, starts=6):
    """Minimise Σ relu(|M − GGᵀ| − (1 − ε)A)² over G (n × n); verify exactly."""
    n = m.shape[0]
    s = 0.5 * (m + m.T)
    scale = max(float(np.max(np.abs(s))), float(np.max(atol)), 1e-300)
    ms, a = s / scale, atol / scale
    # Dykstra between the PSD cone and the box as a start
    x = ms.copy()
    p = np.zeros_like(x)
    q = np.zeros_like(x)
    for _ in range(300):
        y = x + p
        w, v = np.linalg.eigh(0.5 * (y + y.T))
        yp = (v * np.clip(w, 0, None)) @ v.T
        p = y - yp
        z = yp + q
        zb = np.clip(z, ms - a, ms + a)
        q = z - zb
        x = zb
    w, v = np.linalg.eigh(0.5 * (x + x.T))
    inits = [v * np.sqrt(np.clip(w, 0, None))]
    w, v = np.linalg.eigh(ms)
    inits.append(v * np.sqrt(np.clip(w, 0, None)))
    inits += [
        rng.standard_normal((n, n)) * np.sqrt(max(float(np.max(np.abs(ms))), 1e-12))
        for _ in range(starts)
    ]
    for eps in (0.05, 0.01, 0.0):
        for g0 in inits:

            def obj(xx, eps=eps):
                g = xx.reshape(n, n)
                r = np.abs(ms - g @ g.T) - (1 - eps) * a
                return float(np.sum(np.clip(r, 0, None) ** 2))

            res = minimize(obj, g0.ravel(), method="L-BFGS-B", options={"maxiter": 600})
            g = res.x.reshape(n, n) * np.sqrt(scale)
            if res.fun == 0.0 or res.fun < 1e-30:
                if exact_within(m, atol, gram_exact(g)):
                    return g
    return None


def family(rng, kind):
    n = int(rng.integers(2, 6))
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    lam = 10.0 ** rng.uniform(-2, 1, n)
    if kind == "scalar":
        atol = np.ones((n, n))
    else:
        b = np.abs(rng.standard_normal((n, n)))
        atol = 0.5 * (b + b.T)
    c = rng.uniform(0.8, 1.5 * n)
    lam[0] = -c * float(np.mean(atol))
    m = (q * lam) @ q.T
    m = 0.5 * (m + m.T)
    d = 2.0 ** rng.integers(-6, 7, n).astype(float)  # different variances per component
    return m * d[:, None] * d[None, :], atol * d[:, None] * d[None, :], c


def verdict(m, atol):
    try:
        out, info = check_noise_covariance(m, m.shape[0], "M", atol=atol)
        return info.decision, out
    except CovarianceError:
        return "rejected", None


def main(n_per_family=None, seed=2026_47):
    if n_per_family is None:
        n_per_family = int(os.environ.get("R4_N", "400"))
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    table = {}
    within_exact = {
        "cases": 0,
        "not_exactly_psd": 0,
        "not_exactly_within": 0,
        "max_ulps_outside": 0.0,
    }
    clip_outside_feasible = 0
    feasible_total = 0
    examples = []
    slips = {"total": 0, "caught_by_S_min_eigvec": 0, "max_c": 0.0}
    for kind in ("scalar", "entrywise"):
        for _ in range(n_per_family):
            m, atol, c = family(rng, kind)
            dec, out = verdict(m, atol)
            cls = "undecided"
            if find_feasibility(m, atol, rng) is not None:
                cls = "feasible"
            elif find_infeasibility(m, atol, rng) is not None:
                cls = "infeasible"
            key = f"{kind}/{cls}"
            table.setdefault(key, {"rejected": 0, "within_atol": 0, "not_excluded": 0})
            table[key][dec] += 1
            if cls == "infeasible" and dec != "rejected":
                slips["total"] += 1
                slips["max_c"] = max(slips["max_c"], c)
                _, v = np.linalg.eigh(0.5 * (m + m.T))
                x = v[:, 0] / np.max(np.abs(v[:, 0]))
                slips["caught_by_S_min_eigvec"] += exact_dual_value(m, atol, x[:, None]) < 0
            if cls == "infeasible" and dec != "rejected" and len(examples) < 3:
                examples.append(
                    {"kind": kind, "c": c, "decision": dec, "m": m.tolist(), "atol": atol.tolist()}
                )
            if dec == "within_atol":
                within_exact["cases"] += 1
                within_exact["not_exactly_psd"] += not exact_psd(fr(out))
                ok = exact_within(m, atol, out)
                within_exact["not_exactly_within"] += not ok
            if cls == "feasible":
                feasible_total += 1
                w, v = np.linalg.eigh(m)
                clip = (v * np.clip(w, 0, None)) @ v.T
                clip_outside_feasible += not bool(np.all(np.abs(clip - m) <= atol))
    # 4f: cost of an exact LDLᵀ at n = 15 on float data
    rng2 = np.random.default_rng(1)
    a = rng2.standard_normal((15, 15))
    a = a @ a.T
    t1 = time.perf_counter()
    for _ in range(5):
        exact_psd(fr(a))
    ldl_ms = (time.perf_counter() - t1) / 5 * 1e3
    res = {
        "seed": seed,
        "n_per_family": n_per_family,
        "classes_vs_verdict": table,
        "within_atol_exactness": within_exact,
        "feasible_whose_frobenius_clip_is_outside_atol": [clip_outside_feasible, feasible_total],
        "exact_ldl_n15_ms": ldl_ms,
        "slips_infeasible_accepted": slips,
        "slip_examples": examples,
        "runtime_s": time.perf_counter() - t0,
    }
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: v for k, v in res.items() if k != "slip_examples"}, indent=1))


if __name__ == "__main__":
    main()
