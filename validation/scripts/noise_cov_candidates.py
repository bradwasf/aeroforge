# ruff: noqa: RUF002
"""Evidence for the candidate list of the declared-error rule (report §14.1; noise-covariance acceptance strict by default, round-off declared via ``atol``).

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
* ``eskf-qd`` (added in round 2): the ESKF's Van Loan ``Q_d`` (15 states, zero bias-noise
  densities, random states, Δt ∈ {0.0025, 0.01, 0.1, 1} s) with ``atol`` from
  ``van_loan_bounded``.

* ``eig-1e-13-10k`` (round 3): the verifier's 10,000-matrix re-run of ``eig-1e-13``
  (seed 2026_33, report §15.3, 3b).
* ``eig-beyond-λ`` (round 3): ``V diag(1, 0.3, λ) Vᵀ``, λ ∈ {−1.2, −1.6, −1.9}·1e-13, with the
  ``atol`` of the −1e-13 family (seed 3, as the verifier's 3c test). Each matrix is checked
  exactly to be farther than ``atol`` from every PSD matrix (``certified_infeasible``); the
  rule must reject those at 1×.

Slack (round 2, report §14.8): for every case the *required slack* is the smallest ratio
``max |cand − M|/atol`` over the strict-accepted candidates (the matrix itself counts with
ratio 0), and the declared rule is re-run with ``k·atol`` for ``k`` in ``SLACKS``. The
recommendation rule ("the smallest power of two ≥ the largest required slack") was written into
this script before it was first run in that session, but it was committed together with its
results in ba3866f, so the git history does not show it was fixed first (R3-D5, report §15).
The recommendation is withdrawn in round 3: the declared rule is now monotone in ``atol`` and
complete, so no slack is needed (report §16). The ``required_slack_*`` fields are kept as the
record; ``declared_accepted*`` now use the round-3 rule, and ``declared_accepted_round2_rule``
the round-2 rule (candidate search only, ``_linalg._declared``) for comparison.

Usage::

    uv run python validation/scripts/noise_cov_candidates.py > validation/scripts/noise_cov_candidates_results.json
"""

from __future__ import annotations

import json
from fractions import Fraction

import numpy as np
from aeroforge.estimation import (
    CovarianceError,
    InsNoise,
    NavState,
    _linalg,
    as_noise_covariance,
    check_noise_covariance,
    congruence_bound,
    van_loan_bounded,
)
from aeroforge.estimation._linalg import (
    _DECLARED_CANDIDATES,
    _declared_candidate,
    _strict,
    _sym_safe,
    gamma,
)
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

SLACKS = (1.0, 1.25, 1.5, 2.0, 4.0)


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


def fam_eig(n_cases=100, seed=3, lam_neg=-1e-13):
    rng = np.random.default_rng(seed)
    lams = np.array([1.0, 0.3, lam_neg])
    for _ in range(n_cases):
        q, _ = np.linalg.qr(rng.standard_normal((3, 3)))
        yield (
            (q * lams) @ q.T,
            congruence_bound(q, np.diag([1.0, 0.3, -1e-13]), b_atol=np.diag([0.0, 0.0, 1e-13])),
        )


def _certified_infeasible(m, atol, v):
    """Exact: vᵀMv + |v|ᵀ atol |v| < 0 proves that no PSD X has |M − X| ≤ atol."""
    vf = [Fraction(float(x)) for x in v]
    n = len(vf)
    quad = sum(vf[i] * Fraction(float(m[i, j])) * vf[j] for i in range(n) for j in range(n))
    slack = sum(
        abs(vf[i]) * Fraction(float(atol[i, j])) * abs(vf[j]) for i in range(n) for j in range(n)
    )
    return quad + slack < 0


def evaluate_beyond(lam_neg, n_cases=200):
    rng = np.random.default_rng(3)
    cert = rej1 = rej2 = 0
    for _ in range(n_cases):
        q, _ = np.linalg.qr(rng.standard_normal((3, 3)))
        m = (q * np.array([1.0, 0.3, lam_neg])) @ q.T
        atol = congruence_bound(q, np.diag([1.0, 0.3, -1e-13]), b_atol=np.diag([0.0, 0.0, 1e-13]))
        cert += _certified_infeasible(m, atol, q[:, 2])
        rej1 += not _accepts(m, atol)
        rej2 += not _accepts(m, 2.0 * atol)
    return {
        "cases": n_cases,
        "certified_infeasible": cert,
        "rejected_at_1": rej1,
        "rejected_at_2": rej2,
    }


def _accepts(m, atol):
    try:
        as_noise_covariance(m, m.shape[0], "M", atol=atol)
        return True
    except CovarianceError:
        return False


def fam_eskf(n_cases=300):
    rng = np.random.default_rng(1)
    noise = InsNoise(1e-3, 1e-4)
    for k in range(n_cases):
        e = rng.uniform(-np.pi, np.pi, 3)
        e[1] /= 2.0
        s = NavState(
            p=rng.normal(size=3) * 1e3,
            v=rng.normal(size=3) * 50.0,
            q=quat_from_euler(*e),
            bg=rng.normal(size=3) * 1e-3,
            ba=rng.normal(size=3) * 1e-2,
        )
        f, g, qc = error_dynamics(
            s, rng.normal(size=3) * 0.5, rng.normal(size=3) * 3 + [0, 0, -9.8], noise
        )
        res = van_loan_bounded(f, qc, (0.0025, 0.01, 0.1, 1.0)[k % 4], g)
        yield res.qd, res.atol


def _ratio(cand, m, atol):
    """``max |cand − m|/atol`` (an entry with ``atol = 0`` counts 0 if unchanged, else ∞)."""
    change = np.abs(cand - m)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(atol > 0, change / atol, np.where(change > 0, np.inf, 0.0))
    return float(np.max(r))


def evaluate(family):
    n = strict_rej = declared_acc = 0
    alone = [0] * len(_DECLARED_CANDIDATES)
    worst_alone = [0.0] * len(_DECLARED_CANDIDATES)
    slack_acc = [0] * len(SLACKS)
    required: list[float] = []
    r2_acc = 0
    decisions = {"within_atol": 0, "not_excluded": 0, "rejected": 0}
    monotone = True
    for m, atol in family:
        n += 1
        best = np.inf
        try:
            as_noise_covariance(m, m.shape[0], "M")
            best = 0.0
        except CovarianceError:
            strict_rej += 1
        verdicts = []
        for i_k, k in enumerate(SLACKS):
            ok = _accepts(m, k * atol)
            slack_acc[i_k] += ok
            verdicts.append(ok)
        monotone &= verdicts == sorted(verdicts)
        try:
            _linalg._declared(m, atol, "M")
            r2_acc += 1
        except CovarianceError:
            pass
        try:
            _, info = check_noise_covariance(m, m.shape[0], "M", atol=atol)
            decisions[info.decision] += 1
        except CovarianceError:
            decisions["rejected"] += 1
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
            ratio = _ratio(cand, m, atol)
            worst_alone[c_i] = max(worst_alone[c_i], ratio)
            alone[c_i] += ratio <= 1.0
            best = min(best, ratio)
        required.append(best)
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
        "required_slack_max": max(required),
        "required_slack_p99": float(np.quantile(required, 0.99)),
        "required_slack_over_1": int(sum(r > 1.0 for r in required)),
        "declared_accepted_at_slack": {f"{k:g}": a for k, a in zip(SLACKS, slack_acc, strict=True)},
        "declared_accepted_round2_rule": r2_acc,
        "decisions_at_1": decisions,
        "verdict_monotone_over_slacks": bool(monotone),
    }


if __name__ == "__main__":
    out = {
        "t3-0": evaluate(fam_t3(0.0)),
        "t3-1e-6": evaluate(fam_t3(1e-6)),
        "t3-1e-3": evaluate(fam_t3(1e-3)),
        "general": evaluate(fam_general()),
        "user": evaluate(fam_user()),
        "eig-1e-13": evaluate(fam_eig()),
        "eskf-qd": evaluate(fam_eskf()),
        "eig-1e-13-10k": evaluate(fam_eig(10_000, 2026_33)),
    }
    for lam in (-1.2e-13, -1.6e-13, -1.9e-13):
        out[f"eig-beyond-{lam:g}"] = evaluate_beyond(lam)
    print(json.dumps(out, indent=1))
