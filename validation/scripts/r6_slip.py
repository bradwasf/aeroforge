# ruff: noqa: RUF002
"""Round-6 re-check (report §21, item 5): slip rates for n > 8 on **new** generators, plus the
"every k" alternative of §20.3.

Classifier: the round-5 verifier's exact classifier (:mod:`r5_exact`; Dykstra / alternating
projections with witnesses checked in rationals). It is not the implementer's code. A *slip*
is a matrix that is certified infeasible exactly but accepted by the library.

Generators (``λ_min`` tied to ``c·mean(atol)``; "gray" means ``c ≤`` the support size):
* ``G1_hidden_block``: a feasible PD background of size ``n − b`` plus an indefinite block of
  size ``b ∈ {3, 5, 6, 7}``, weakly coupled, under a random permutation, ``n`` = 9–20. These
  ``b`` are deliberately not in ``{2, 4, 8, n−1}``. ``c ~ U(0.8, 1.5b)``.
* ``G2_toeplitz``: symmetric banded Toeplitz ``tₖ = cos(θk)·e^{−k/L}``, shifted so that
  ``λ_min = −c·mean(atol)``, ``n`` = 9–20, ``c ~ U(0.8, 1.5n)``.
* ``G3_mixed_var``: a correlation pattern that is infeasible on 3–5 coordinates, under variances
  spread over 1e±6. ``atol`` is scale-consistent (``a·DᵢDⱼ·bᵢⱼ``), ``n`` = 9–20,
  ``c ~ U(0.8, 1.5k)``.
* ``G4_F2_large``: the round-5 F2 construction with ``n`` = 16–30.

Monotonicity: every accepted case gets 3 random entrywise ``atol`` increases (it must stay
accepted), and every rejected case gets 3 random entrywise decreases (it must stay rejected).

The variant (``every_k``) is the library's ``_test_vectors`` with ``sorted({2, 4, 8, n - 1})``
replaced by ``range(2, n)``. It is made by source substitution in memory, so nothing is
committed. Same matrices, same classes.

Run: ``uv run python validation/scripts/r6_slip.py [per_family]`` → ``r6_slip_results.json``.
"""

from __future__ import annotations

import inspect
import json
import sys
import time
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r5_exact as X  # noqa: E402
from aeroforge.estimation import _linalg as la  # noqa: E402

OUT = HERE / "r6_slip_results.json"


def _atol(rng, n):
    a = 10.0 ** rng.uniform(-3, -1)
    if rng.random() < 0.5:
        return "scalar", np.full((n, n), a)
    b = np.abs(rng.standard_normal((n, n)))
    return "entrywise", a * 0.5 * (b + b.T)


def _orth(rng, n):
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    return q


def _sym(m):
    return 0.5 * (m + m.T)


def g1_hidden_block(rng):
    n = int(rng.integers(9, 21))
    b = int(rng.choice([3, 5, 6, 7]))
    kind, atol = _atol(rng, n)
    c = rng.uniform(0.8, 1.5 * b)
    lam_n = 10.0 ** rng.uniform(-1, 1, b)
    lam_n[0] = -c * float(np.mean(atol))
    qb = _orth(rng, b)
    nb = (qb * lam_n) @ qb.T
    qp = _orth(rng, n - b)
    p = (qp * 10.0 ** rng.uniform(-1, 1, n - b)) @ qp.T
    m = np.zeros((n, n))
    m[:b, :b] = nb
    m[b:, b:] = p
    cpl = 1e-3 * rng.standard_normal((b, n - b))
    m[:b, b:] = cpl
    m[b:, :b] = cpl.T
    perm = rng.permutation(n)
    m = _sym(m[np.ix_(perm, perm)])
    return kind, c, b, m, atol


def g2_toeplitz(rng):
    n = int(rng.integers(9, 21))
    kind, atol = _atol(rng, n)
    c = rng.uniform(0.8, 1.5 * n)
    theta, ell = rng.uniform(0.3, 3.0), rng.uniform(1.0, 6.0)
    t = np.cos(theta * np.arange(n)) * np.exp(-np.arange(n) / ell)
    m = np.array([[t[abs(i - j)] for j in range(n)] for i in range(n)])
    lam = float(np.linalg.eigvalsh(m)[0])
    m = m - (lam + c * float(np.mean(atol))) * np.eye(n)
    return kind, c, n, _sym(m), atol


def g3_mixed_var(rng):
    n = int(rng.integers(9, 21))
    k = int(rng.integers(3, 6))
    a = 10.0 ** rng.uniform(-3, -1)
    bb = np.abs(rng.standard_normal((n, n)))
    rel = a * 0.5 * (bb + bb.T)
    c = rng.uniform(0.8, 1.5 * k)
    corr = np.eye(n)
    qk = _orth(rng, k)
    lam_k = rng.uniform(0.2, 2.0, k)
    lam_k *= k / lam_k.sum()
    lam_k[0] = -c * float(np.mean(rel[:k, :k]))
    blk = (qk * lam_k) @ qk.T
    corr[:k, :k] = blk
    perm = rng.permutation(n)
    corr = _sym(corr[np.ix_(perm, perm)])
    d = 10.0 ** rng.uniform(-6, 6, n)
    m = _sym(d[:, None] * corr * d[None, :])
    atol = d[:, None] * rel * d[None, :]
    return "scaled", c, k, m, atol


def g4_f2_large(rng):
    n = int(rng.integers(16, 31))
    kind, atol = _atol(rng, n)
    lam = 10.0 ** rng.uniform(-2, 1, n)
    c = rng.uniform(0.8, 1.5 * n)
    lam[0] = -c * float(np.mean(atol))
    if rng.random() < 0.3:
        lam[1] = -rng.uniform(0.1, 1.0) * c * float(np.mean(atol))
    q = _orth(rng, n)
    m = _sym((q * lam) @ q.T)
    d = 2.0 ** rng.integers(-6, 7, n).astype(float)
    return kind, c, n, m * d[:, None] * d[None, :], atol * d[:, None] * d[None, :]


GENS = {
    "G1_hidden_block": g1_hidden_block,
    "G2_toeplitz": g2_toeplitz,
    "G3_mixed_var": g3_mixed_var,
    "G4_F2_large": g4_f2_large,
}

_ROUND5_TV = la._test_vectors


def every_k_test_vectors():
    src = inspect.getsource(_ROUND5_TV)
    assert src.count("sorted({2, 4, 8, n - 1})") == 1
    src = src.replace("sorted({2, 4, 8, n - 1})", "range(2, n)")
    ns: dict = {}
    exec(compile(src, "<every_k>", "exec"), la.__dict__, ns)
    return ns["_test_vectors"]


EVERY_K = every_k_test_vectors()


def verdict_with(tv, m, atol):
    la._test_vectors = tv
    try:
        return X.verdict(m, atol)
    finally:
        la._test_vectors = _ROUND5_TV


def monotone_violations(rng, m, atol, v):
    bad = 0
    for _ in range(3):
        f = 10.0 ** rng.uniform(0, 1, atol.shape)
        if v == "rejected":
            if X.verdict(m, atol / f) != "rejected":
                bad += 1
        elif X.verdict(m, atol * f) == "rejected":
            bad += 1
    return bad


def run(name, gen, count):
    rng = np.random.default_rng(zlib.crc32(name.encode()))
    mrng = np.random.default_rng(zlib.crc32((name + "-mono").encode()))
    rows = []
    while len(rows) < count:
        case = gen(rng)
        if case is None:
            continue
        kind, c, supp, m, atol = case
        cls, _ = X.classify(m, atol)
        v = X.verdict(m, atol)
        rows.append(
            {
                "kind": kind,
                "n": int(m.shape[0]),
                "support": int(supp),
                "c": float(c),
                "gray": bool(c <= supp),
                "cls": cls,
                "verdict": v,
                "verdict_every_k": verdict_with(EVERY_K, m, atol),
                "mono_bad": monotone_violations(mrng, m, atol, v),
            }
        )
    return rows


def summarise(rows, key):
    inf = [r for r in rows if r["cls"] == "infeasible"]
    feas = [r for r in rows if r["cls"] == "feasible"]
    slips = [r for r in inf if r[key] != "rejected"]
    gray = [r for r in inf if r["gray"]]
    return {
        "certified_infeasible": len(inf),
        "slips": len(slips),
        "slip_rate": len(slips) / len(inf) if inf else None,
        "slips_within_atol": sum(r[key] == "within_atol" for r in slips),
        "gray_infeasible": len(gray),
        "gray_slips": sum(r[key] != "rejected" for r in gray),
        "certified_feasible": len(feas),
        "feasible_rejected": sum(r[key] == "rejected" for r in feas),
        "undecided": sum(r["cls"] == "undecided" for r in rows),
    }


def main():
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    t0 = time.perf_counter()
    res: dict = {"per_family": per}
    for name, gen in GENS.items():
        rows = run(name, gen, per)
        res[name] = {
            "adopted": summarise(rows, "verdict"),
            "every_k": summarise(rows, "verdict_every_k"),
            "monotone_violations": sum(r["mono_bad"] for r in rows),
            "monotone_checks": 3 * len(rows),
            "rows": rows,
        }
        print(name, json.dumps({k: v for k, v in res[name].items() if k != "rows"}), flush=True)
    res["runtime_s"] = time.perf_counter() - t0
    OUT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
