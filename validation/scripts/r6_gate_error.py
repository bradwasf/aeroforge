# ruff: noqa: RUF002
"""Round-6 re-check (report §21, item 1d): how far LAPACK's computed ``λ̂ = λ_min(sym M)`` lies
from the exact value, in units of the spectral gate ``W = 64·n·u·‖Ŝ‖_F``. Also, whether any
matrix with ``λ_min(S) < −r`` exactly passes the public verdict.

For each matrix, ``λ̂`` is the value the library itself computes (``_test_vectors(M, lam_out)``,
on ``fl(2ʲS)``). The error is bracketed exactly with :mod:`r6_exact`:
``λ_min < λ̂ − t·W`` (an upward error larger than ``t·W``) and ``λ_min > λ̂ + t·W`` (downward),
for ``t ∈ {1, 2⁻⁴, 2⁻⁸, 2⁻¹², 2⁻¹⁶, 2⁻²⁰}``. A slip past the gate is possible only if the upward
error exceeds ``W`` (up to the ``O(n·u·r)`` rounding of ``r̂``).

Threshold slips: for the families with ``n ≤ 12``, ``a`` is the largest double with
``S + n·a·I`` not PSD (exact bisection over the binary64 grid). The public verdict at that
``a`` must be ``rejected``.

Run: ``uv run python validation/scripts/r6_gate_error.py`` → ``r6_gate_error_results.json``.
"""

from __future__ import annotations

import json
import sys
import time
import zlib
from fractions import Fraction
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r6_exact as X
from aeroforge.estimation import CovarianceError, check_noise_covariance
from aeroforge.estimation import _linalg as la

OUT = Path(__file__).with_name("r6_gate_error_results.json")
U = 2.0**-53
TS = [1.0, 2.0**-4, 2.0**-8, 2.0**-12, 2.0**-16, 2.0**-20]
NS = (3, 6, 10, 15, 20, 30)
PER = int(__import__("os").environ.get("R6_PER", "12"))


def _rng(tag: str) -> np.random.Generator:
    return np.random.default_rng(zlib.crc32(tag.encode()))


def _orth(rng, n):
    q, r = np.linalg.qr(rng.standard_normal((n, n)))
    return q * np.sign(np.diag(r))


def _sym(m):
    return 0.5 * (m + m.T)


def fam_cluster(rng, n):
    k = int(rng.integers(2, min(10, n - 1) + 1)) if n > 2 else 1
    lam = np.concatenate([-np.ones(k), 10.0 ** rng.uniform(0, 8, n - k)])
    if rng.random() < 0.5:
        lam[:k] += rng.uniform(-1e-14, 1e-14, k)
    q = _orth(rng, n)
    return _sym((q * lam) @ q.T)


def fam_graded(rng, n):
    lam = np.concatenate([[-1.0], rng.uniform(-1, 1e3, n - 1)])
    q = _orth(rng, n)
    c = _sym((q * lam) @ q.T)
    d = 10.0 ** rng.permutation(np.linspace(-150, 150, n))
    return _sym(d[:, None] * c * d[None, :])


def fam_nonnormal(rng, n):
    s = fam_cluster(rng, n)
    g = rng.standard_normal((n, n))
    k = (g - g.T) * 1e8 * float(np.max(np.abs(s)))
    return s + k  # sym(M) is formed by the library (Sterbenz: exact in the normal range)


def fam_wide(rng, n):
    e = rng.uniform(-500, 500, (n, n))
    m = rng.choice([-1.0, 1.0], (n, n)) * 2.0 ** np.round(e)
    return np.triu(m) + np.triu(m, 1).T


def fam_rank1(rng, n):
    v = rng.standard_normal(n)
    e = rng.standard_normal((n, n)) * 1e-10
    return _sym(1e3 * np.outer(v, v) + _sym(e))


def fam_flat(rng, n):
    h = np.array([[1.0]])
    while h.shape[0] < n:
        h = np.block([[h, h], [h, -h]])
    m = h.shape[0]
    lam = np.concatenate([[-1.0], 10.0 ** rng.uniform(4, 12, m - 1)])
    return _sym((h * lam) @ h.T / m)


FAMILIES = {
    "cluster": fam_cluster,
    "graded_1e150": fam_graded,
    "nonnormal_skew_1e8": fam_nonnormal,
    "wide_2^500": fam_wide,
    "near_rank1": fam_rank1,
    "hadamard_flat": fam_flat,
}


def lam_hat_and_width(m):
    lam: list[float] = []
    la._test_vectors(m, lam)
    j = -int(np.frexp(float(np.max(np.abs(m))))[1])
    sn = _sym(np.ldexp(m, j))
    w = la._SPECTRAL_GATE * m.shape[0] * la.UNIT_ROUNDOFF * float(np.linalg.norm(sn))
    return lam[0], w, j


def error_bins(m):
    lam, w, j = lam_hat_and_width(m)
    scale = Fraction(2) ** -j  # λ_min(S) = 2⁻ʲ·λ_min(2ʲS)
    up = down = 0.0
    for t in TS:  # largest t first
        c = (Fraction(lam) - Fraction(t) * Fraction(w)) * scale
        if X.lam_min_below(m, c):
            up = t
            break
    for t in TS:
        c = (Fraction(lam) + Fraction(t) * Fraction(w)) * scale
        if not X.lam_min_below(m, c):  # λ_min ≥ λ̂ + tW
            down = t
            break
    return up, down


def verdict(m, atol):
    try:
        return check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except CovarianceError:
        return "rejected"


def threshold_a(m):
    n = m.shape[0]
    lam = float(np.linalg.eigvalsh(_sym(m))[0])
    if not lam < 0:
        return None
    f2i = lambda x: int(np.float64(x).view(np.int64))  # noqa: E731
    i2f = lambda i: float(np.int64(i).view(np.float64))  # noqa: E731
    lo, hi = f2i(-lam / n * 0.5), f2i(-lam / n * 2.0)
    if not X.shifted_not_psd(m, n * Fraction(i2f(lo))) or X.shifted_not_psd(
        m, n * Fraction(i2f(hi))
    ):
        return None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if X.shifted_not_psd(m, n * Fraction(i2f(mid))):
            lo = mid
        else:
            hi = mid
    return i2f(lo)


def main():
    t0 = time.perf_counter()
    res: dict = {"ts": TS, "families": {}}
    for name, gen in FAMILIES.items():
        rows = []
        for n in NS:
            if name == "hadamard_flat" and n not in (3, 6, 10, 15):
                continue
            rng = _rng(f"r6-gate-{name}-{n}")
            for _ in range(PER):
                m = gen(rng, n)
                if not np.all(np.isfinite(m)):
                    continue
                up, down = error_bins(m)
                row = {"n": int(m.shape[0]), "up": up, "down": down}
                if m.shape[0] <= 12:
                    a = threshold_a(m)
                    if a is not None and a > 0:
                        nn = m.shape[0]
                        row["threshold_verdict"] = verdict(m, np.full((nn, nn), a))
                rows.append(row)
        ups = [r["up"] for r in rows]
        tv = [r["threshold_verdict"] for r in rows if "threshold_verdict" in r]
        res["families"][name] = {
            "count": len(rows),
            "max_up_bin": max(ups),
            "up_ge_W": sum(u >= 1.0 for u in ups),
            "max_down_bin": max(r["down"] for r in rows),
            "threshold_cases": len(tv),
            "threshold_not_rejected": sum(v != "rejected" for v in tv),
            "rows": rows,
        }
        print(name, {k: v for k, v in res["families"][name].items() if k != "rows"}, flush=True)
    res["runtime_s"] = time.perf_counter() - t0
    OUT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
