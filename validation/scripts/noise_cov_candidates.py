# ruff: noqa: RUF002
"""Evidence for the candidate list of the declared-error rule (report §14.1, decision D-035).

For several families of matrices that are PSD up to a declared error ``atol``, count how often
each PSD candidate of :func:`aeroforge.estimation._linalg._declared_candidate` (taken alone) is
within ``atol``, how often the strict rule rejects the matrix, and how often the full declared
rule (all candidates, in order) accepts it.

Families
--------
* ``t3-δ``: the verifier's T3 matrices (seed 13_2026 + 4, rank-1 P, a cancelling component of
  exact variance 0 or ~δ²), atol = congruence bound + rounding of P (as in the companion test).
* ``general``: Φ P Φᵀ with P = B Bᵀ of rank 1…n, rows of Φ and B scaled by 10^±5 / 10^±10, half of
  them with two nearly equal rows of Φ (cancellation); atol = congruence bound.
* ``user``: a user-declared scalar atol = 1e-6 on V diag(λ) Vᵀ with λ ∈ 10^[-3, 6] and one
  eigenvalue −10^[-9, -7] (within the declared error).
* ``eig-1e-13``: V diag(1, 0.3, −1e-13) Vᵀ with the error declared as a congruence of the
  rank-one deviation (the companion of the earlier 1e-13 test).

Usage::

    uv run python validation/scripts/noise_cov_candidates.py > validation/scripts/noise_cov_candidates_results.json
"""

from __future__ import annotations

import json

import numpy as np
from aeroforge.estimation import CovarianceError, as_noise_covariance, congruence_bound
from aeroforge.estimation._linalg import (
    _DECLARED_CANDIDATES,
    _declared_candidate,
    _strict,
    _sym_safe,
    gamma,
)


def fam_t3(delta, n_cases=200):
    rng = np.random.default_rng(13_2026 + 4)
    for _ in range(n_cases):
        n = int(rng.integers(3, 6))
        v = rng.standard_normal(n)
        p = np.outer(v, v) * 10.0 ** rng.uniform(-8, 8)
        phi = rng.standard_normal((n, n))
        phi[0] = delta * rng.standard_normal(n)
        phi[0, 0] += v[1]
        phi[0, 1] -= v[0]
        yield phi @ p @ phi.T, congruence_bound(phi, p, b_atol=2.0 * gamma(3) * np.abs(p))


def fam_general(n_cases=300):
    rng = np.random.default_rng(5)
    for _ in range(n_cases):
        n = int(rng.integers(2, 8))
        k = int(rng.integers(1, n + 1))
        b = rng.standard_normal((n, k)) * 10.0 ** rng.uniform(-10, 10, (n, 1))
        p = b @ b.T
        phi = rng.standard_normal((n, n)) * 10.0 ** rng.uniform(-5, 5, (n, 1))
        if rng.random() < 0.5:
            phi[0] = phi[1] * (1 + 1e-9 * rng.standard_normal())
        yield phi @ p @ phi.T, congruence_bound(phi, p)


def fam_user(n_cases=200):
    rng = np.random.default_rng(9)
    for _ in range(n_cases):
        n = int(rng.integers(2, 7))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-3, 6, n)
        lam[0] = -(10.0 ** rng.uniform(-9, -7))
        yield (q * lam) @ q.T, np.full((n, n), 1e-6)


def fam_eig(n_cases=100):
    rng = np.random.default_rng(3)
    lams = np.array([1.0, 0.3, -1e-13])
    for _ in range(n_cases):
        q, _ = np.linalg.qr(rng.standard_normal((3, 3)))
        yield (
            (q * lams) @ q.T,
            congruence_bound(q, np.diag(lams), b_atol=np.diag([0.0, 0.0, 1e-13])),
        )


def evaluate(family):
    n = strict_rej = declared_acc = 0
    alone = [0] * len(_DECLARED_CANDIDATES)
    worst_alone = [0.0] * len(_DECLARED_CANDIDATES)
    for m, atol in family:
        n += 1
        try:
            as_noise_covariance(m, m.shape[0], "M")
        except CovarianceError:
            strict_rej += 1
        try:
            as_noise_covariance(m, m.shape[0], "M", atol=atol)
            declared_acc += 1
        except CovarianceError:
            pass
        s = _sym_safe(m)
        for c_i, (theta, scaling) in enumerate(_DECLARED_CANDIDATES):
            try:
                cand = _declared_candidate(s, atol, theta, scaling, "M")
                _strict(cand, "M")
            except CovarianceError:
                continue
            ratio = float(np.max(np.where(atol > 0, np.abs(cand - m) / atol, np.inf * (cand != m))))
            worst_alone[c_i] = max(worst_alone[c_i], ratio)
            alone[c_i] += ratio <= 1.0
    return {
        "cases": n,
        "strict_rejected": strict_rej,
        "declared_accepted": declared_acc,
        "candidate_alone_within_atol": dict(
            zip([f"{t}/{s}" for t, s in _DECLARED_CANDIDATES], alone, strict=True)
        ),
        "candidate_alone_worst_ratio": dict(
            zip([f"{t}/{s}" for t, s in _DECLARED_CANDIDATES], worst_alone, strict=True)
        ),
    }


if __name__ == "__main__":
    out = {
        "t3-0": evaluate(fam_t3(0.0)),
        "t3-1e-6": evaluate(fam_t3(1e-6)),
        "t3-1e-3": evaluate(fam_t3(1e-3)),
        "general": evaluate(fam_general()),
        "user": evaluate(fam_user()),
        "eig-1e-13": evaluate(fam_eig()),
    }
    print(json.dumps(out, indent=1))
