"""The ESKF's discretised process noise through the declared-error path (report §14.8; strict by default, round-off declared via ``atol``).

1. Acceptance: for five ``InsNoise`` configurations and both discretisations, 300 random
   nominal states (Δt cycling through 0.0025, 0.01, 0.1, 1 s): how many ``Q_d`` the strict rule
   rejects, how many the declared rule (``atol`` from ``*_bounded``) rejects, and the largest
   change of an accepted matrix relative to ``atol``.
   Round 3 (report §16): each strict rejection is classified by its cause (negative variance,
   zero variance with a non-zero covariance, correlation > 1, negative eigenvalue of the
   correlation form), with the most negative diagonal entry, for nit N3.
2. Cost: the extra time per IMU step of ``*_bounded`` + ``check_noise_covariance`` over the bare
   ``van_loan`` / ``first_order`` call, timed interleaved on the same inputs (so machine load
   affects both alike), and the total ESKF step time. Round 3 adds the round-2 decision rule
   (candidate search only, ``_linalg._declared``) against the round-3 rule
   (``_linalg._declared_decide``: candidate search plus exact certificates) on the same
   ``Q_d``, interleaved. Min of 9 repetitions. The host is shared (load average 20–40), so
   absolute times are inflated; the ratios are the comparable quantities.

Usage::

    uv run python validation/scripts/eskf_qd_declared.py > validation/scripts/eskf_qd_declared_results.json
"""

from __future__ import annotations

import json
import platform
import time

import numpy as np
from aeroforge.estimation import (
    CovarianceError,
    GnssInsEskf,
    InsNoise,
    NavState,
    check_noise_covariance,
    first_order,
    first_order_bounded,
    van_loan,
    van_loan_bounded,
)
from aeroforge.estimation import _linalg
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

CONFIGS = {
    "vrw_arw_only": InsNoise(1e-3, 1e-4),
    "random_walk_bias": InsNoise(1e-3, 1e-4, 1e-6, 1e-5),
    "gauss_markov_bias": InsNoise(1e-3, 1e-4, 1e-6, 1e-5, 100.0, 300.0),
    "tactical": InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0),
    "zero_noise": InsNoise(0.0, 0.0),
}
DTS = (0.0025, 0.01, 0.1, 1.0)
CAUSES = {
    "negative_variance": "negative variance",
    "zero_variance_nonzero_covariance": "zero variance",
    "correlation_above_1": "correlation |C",
    "negative_correlation_eigenvalue": "smallest eigenvalue",
    "other": "",
}
PAIRS = {
    "van_loan": (van_loan, van_loan_bounded),
    "first_order": (first_order, first_order_bounded),
}


def _cases(noise, n_cases=300, seed=1):
    rng = np.random.default_rng(seed)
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
        yield f, g, qc, DTS[k % len(DTS)]


def acceptance():
    out = {}
    for name, noise in CONFIGS.items():
        for disc, (_, bounded) in PAIRS.items():
            strict_rej = declared_rej = 0
            by_dt = dict.fromkeys(map(str, DTS), 0)
            causes = dict.fromkeys(CAUSES, 0)
            worst = 0.0
            min_diag = 0.0
            for f, g, qc, dt in _cases(noise):
                res = bounded(f, qc, dt, g)
                try:
                    check_noise_covariance(res.qd, 15, "Qd")
                except CovarianceError as err:
                    strict_rej += 1
                    by_dt[str(dt)] += 1
                    causes[next(c for c, key in CAUSES.items() if key in str(err))] += 1
                    min_diag = min(min_diag, float(np.min(np.diag(res.qd))))
                try:
                    _, info = check_noise_covariance(res.qd, 15, "Qd", atol=res.atol)
                    worst = max(worst, info.max_change_ratio)
                except CovarianceError:
                    declared_rej += 1
            out[f"{name}/{disc}"] = {
                "cases": 300,
                "strict_rejected": strict_rej,
                "strict_rejected_by_dt": by_dt,
                "strict_rejected_by_cause": causes,
                "most_negative_diagonal_of_a_rejected_qd": min_diag,
                "declared_rejected": declared_rej,
                "max_change_over_atol": worst,
            }
    return out


def cost(reps=9, n_cases=200):
    cases = list(_cases(CONFIGS["tactical"], n_cases=n_cases, seed=2))
    out = {}
    for disc, (bare, bounded) in PAIRS.items():
        t_bare, t_new = [], []
        for _ in range(reps):  # interleaved repetitions; the minimum is reported
            t0 = time.perf_counter()
            for f, g, qc, dt in cases:
                bare(f, qc, dt, g)
            t1 = time.perf_counter()
            for f, g, qc, dt in cases:
                r = bounded(f, qc, dt, g)
                check_noise_covariance(r.qd, 15, "Qd", atol=r.atol)
            t2 = time.perf_counter()
            t_bare.append((t1 - t0) / n_cases)
            t_new.append((t2 - t1) / n_cases)
        s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
        kf = GnssInsEskf(s, np.eye(15) * 1e-2, CONFIGS["tactical"], discretization=disc)
        gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
        steps = []
        for _ in range(reps):
            t0 = time.perf_counter()
            for _ in range(n_cases):
                kf.propagate(gy, ac, gy, ac, 0.01)
            steps.append((time.perf_counter() - t0) / n_cases)
        qds = [bounded(f, qc, dt, g) for f, g, qc, dt in cases]
        t_r2, t_r3 = [], []
        for _ in range(reps):
            t0 = time.perf_counter()
            for r in qds:
                _linalg._declared(r.qd, r.atol, "Qd")
            t1 = time.perf_counter()
            for r in qds:
                _linalg._declared_decide(r.qd, r.atol, "Qd")
            t2 = time.perf_counter()
            t_r2.append((t1 - t0) / n_cases)
            t_r3.append((t2 - t1) / n_cases)
        out[disc] = {
            "rule_round2_ms": 1e3 * min(t_r2),
            "rule_round3_ms": 1e3 * min(t_r3),
            "rule_round3_over_round2": min(t_r3) / min(t_r2),
            "bare_discretisation_ms": 1e3 * min(t_bare),
            "bounded_plus_check_ms": 1e3 * min(t_new),
            "added_per_step_ms": 1e3 * (min(t_new) - min(t_bare)),
            "eskf_step_ms": 1e3 * min(steps),
        }
    return out


if __name__ == "__main__":
    print(
        json.dumps(
            {
                "machine": f"{platform.machine()} {platform.system()} {platform.python_version()}",
                "acceptance": acceptance(),
                "cost": cost(),
            },
            indent=1,
        )
    )
