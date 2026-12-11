# ruff: noqa: RUF002, RUF003
"""UKF α default chosen on data: the protocol pre-registered in
validation/reports/estimation-verification.md §14.4 (committed before this script was first run).

Bayesian design only (x̂₀ fixed, truth x₀ ~ N(x̂₀, P₀)), common random numbers across α,
candidates α ∈ {1e-3, 1e-2, 0.1, 0.5, 1} (β = 2, κ = 0), eight benchmarks: range–bearing
strong/mild/linear at n = 4, strong/mild at n = 12 and 40 (stacked independent targets, as in
§13.4), and the univariate nonstationary growth model (UNGM) of Arulampalam et al. (2002) §VI,
eqs. (79)–(83). The decision rule (admissibility by consistency, worst-case RMSE ratio, paired
bootstrap) is implemented in :func:`decide` exactly as written in §14.4.

Usage::

    uv run python validation/scripts/ukf_alpha_study3.py > validation/scripts/ukf_alpha_study3_results.json
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from aeroforge.estimation import CovarianceError, MerweScaledSigmaPoints, UnscentedKalmanFilter

SEED = 2027
ALPHAS = (1e-3, 1e-2, 0.1, 0.5, 1.0)
N_BOOT = 2000

# --- range–bearing family (§11.4 / §13.1 spec) -------------------------------------------------
DT, QPSD, EPOCHS_RB = 1.0, 0.05, 30
F1 = np.block([[np.eye(2), DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
Q1 = QPSD * np.block(
    [[DT**3 / 3 * np.eye(2), DT**2 / 2 * np.eye(2)], [DT**2 / 2 * np.eye(2), DT * np.eye(2)]]
)
X01 = np.array([200.0, 0.0, 0.0, 10.0])
SIG = {"strong": (50.0, 5.0), "mild": (15.0, 1.5), "linear": (50.0, 5.0)}

# --- UNGM (Arulampalam et al. 2002, §VI, eqs. 79-83) ---------------------------------------------
UNGM_Q, UNGM_R, UNGM_STEPS = 10.0, 1.0, 100
UNGM_X0, UNGM_P0 = 0.0, 10.0  # prior: not given in the paper; our choice (§14.4)

BENCHMARKS = {
    "RB-S4": ("rb", "strong", 1, 2000),
    "RB-M4": ("rb", "mild", 1, 2000),
    "LIN4": ("rb", "linear", 1, 2000),
    "RB-S12": ("rb", "strong", 3, 500),
    "RB-M12": ("rb", "mild", 3, 500),
    "RB-S40": ("rb", "strong", 10, 500),
    "RB-M40": ("rb", "mild", 10, 500),
    "UNGM": ("ungm", None, 1, 2000),
}


def _wrap(a):
    return (np.asarray(a) + np.pi) % (2.0 * np.pi) - np.pi


def _rb_model(scen: str, k: int):
    f = np.kron(np.eye(k), F1)
    q = np.kron(np.eye(k), Q1)
    sp, sv = SIG[scen]
    p0 = np.kron(np.eye(k), np.diag([sp**2, sp**2, sv**2, sv**2]))
    x0 = np.tile(X01, k)
    if scen == "linear":
        r = np.eye(2 * k)

        def h(x):
            return x.reshape(k, 4)[:, :2].reshape(-1)

        resid = None
    else:
        r = np.kron(np.eye(k), np.diag([1.0, 0.01**2]))

        def h(x):
            xy = x.reshape(k, 4)[:, :2]
            return np.column_stack(
                [np.hypot(xy[:, 0], xy[:, 1]), np.arctan2(xy[:, 1], xy[:, 0])]
            ).reshape(-1)

        def resid(a, b):
            d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
            d[1::2] = _wrap(d[1::2])
            return d

    return f, q, p0, x0, r, h, resid


def run_rb(b_idx: int, scen: str, k: int, j: int):
    """One Monte Carlo run of a range–bearing benchmark for every α (common random numbers).

    Returns ``(se, ne, fail)``: per α and epoch the squared position error per coordinate
    (‖e_pos‖² / (2k)), NEES / n, and a failure flag.
    """
    f, q, p0, x0, r, h, resid = _rb_model(scen, k)
    n = 4 * k
    g0, gq, gr = (np.random.default_rng([SEED, b_idx, j, s]) for s in range(3))
    x = x0 + np.linalg.cholesky(p0) @ g0.standard_normal(n)  # truth ~ N(x̂₀, P₀)
    lq, lr = np.linalg.cholesky(q), np.linalg.cholesky(r)
    truth, zs = [], []
    for step in range(EPOCHS_RB):
        if step > 0:
            x = f @ x + lq @ gq.standard_normal(n)
        truth.append(x.copy())
        zs.append(h(x) + lr @ gr.standard_normal(2 * k))
    se = np.full((len(ALPHAS), EPOCHS_RB), np.nan)
    ne = np.full((len(ALPHAS), EPOCHS_RB), np.nan)
    fail = np.zeros(len(ALPHAS), dtype=bool)
    pos = np.zeros(n, dtype=bool)
    pos.reshape(k, 4)[:, :2] = True
    for a_i, alpha in enumerate(ALPHAS):
        ukf = UnscentedKalmanFilter(
            x0, p0, MerweScaledSigmaPoints(n, alpha=alpha, beta=2.0, kappa=0.0)
        )
        try:
            for step in range(EPOCHS_RB):
                if step > 0:
                    ukf.predict(lambda s: f @ s, q)
                ukf.update(zs[step], h, r, residual=resid)
                e = ukf.x - truth[step]
                se[a_i, step] = float(e[pos] @ e[pos]) / (2 * k)
                ne[a_i, step] = float(e @ np.linalg.solve(ukf.P, e)) / n
        except CovarianceError:
            fail[a_i] = True
    return se, ne, fail


def _ungm_f(x, k):
    return x / 2.0 + 25.0 * x / (1.0 + x * x) + 8.0 * np.cos(1.2 * k)


def run_ungm(b_idx: int, j: int):
    """One UNGM run for every α: truth and measurements per eqs. (81)-(83), k = 1…100."""
    g0, gq, gr = (np.random.default_rng([SEED, b_idx, j, s]) for s in range(3))
    x = UNGM_X0 + np.sqrt(UNGM_P0) * g0.standard_normal()
    truth, zs = [], []
    for k in range(1, UNGM_STEPS + 1):
        x = _ungm_f(x, k) + np.sqrt(UNGM_Q) * gq.standard_normal()
        truth.append(x)
        zs.append(x * x / 20.0 + np.sqrt(UNGM_R) * gr.standard_normal())
    se = np.full((len(ALPHAS), UNGM_STEPS), np.nan)
    ne = np.full((len(ALPHAS), UNGM_STEPS), np.nan)
    fail = np.zeros(len(ALPHAS), dtype=bool)
    for a_i, alpha in enumerate(ALPHAS):
        ukf = UnscentedKalmanFilter([UNGM_X0], [[UNGM_P0]], MerweScaledSigmaPoints(1, alpha=alpha))
        try:
            for k in range(1, UNGM_STEPS + 1):
                ukf.predict(lambda s, k=k: _ungm_f(s, k), [[UNGM_Q]])
                ukf.update([zs[k - 1]], lambda s: s * s / 20.0, [[UNGM_R]])
                e = float(ukf.x[0] - truth[k - 1])
                se[a_i, k - 1] = e * e
                ne[a_i, k - 1] = e * e / float(ukf.P[0, 0])
        except CovarianceError:
            fail[a_i] = True
    return se, ne, fail


def _job(args):
    b_idx, name, j = args
    kind, scen, k, _ = BENCHMARKS[name]
    return run_rb(b_idx, scen, k, j) if kind == "rb" else run_ungm(b_idx, j)


def simulate(workers: int = 12):
    data = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for b_idx, (name, (_, _, _, n_runs)) in enumerate(BENCHMARKS.items()):
            res = list(pool.map(_job, [(b_idx, name, j) for j in range(n_runs)], chunksize=20))
            se = np.stack([r[0] for r in res], axis=1)  # (α, run, epoch)
            ne = np.stack([r[1] for r in res], axis=1)
            fail = np.stack([r[2] for r in res], axis=1).any(axis=1)
            data[name] = (se, ne, fail)
    return data


def _ci(per_run):
    m = float(np.mean(per_run))
    h = 1.96 * float(np.std(per_run, ddof=1)) / np.sqrt(per_run.size)
    return [m, m - h, m + h]


def _ratio_ci(b_r, best):
    q = b_r / b_r[best]
    return np.percentile(q, [2.5, 97.5], axis=1).T.tolist()


def decide(data):
    """The §14.4 decision rule, verbatim."""
    rng = np.random.default_rng(SEED)
    na = len(ALPHAS)
    summary, ratio_reps, admissible = {}, [], np.ones(na, dtype=bool)
    for name, (se, ne, fail) in data.items():
        n_runs = se.shape[1]
        admissible &= ~fail
        se1, set_, net = se[:, :, 0], se.mean(axis=2), ne.mean(axis=2)  # (α, run)
        idx = rng.integers(0, n_runs, (N_BOOT, n_runs))
        rmse1 = np.sqrt(se1.mean(axis=1))
        rmset = np.sqrt(set_.mean(axis=1))
        anees = net.mean(axis=1)
        b_rmse1 = np.sqrt(np.stack([se1[a][idx].mean(axis=1) for a in range(na)]))  # (α, B)
        b_rmset = np.sqrt(np.stack([set_[a][idx].mean(axis=1) for a in range(na)]))
        b_anees = np.stack([net[a][idx].mean(axis=1) for a in range(na)])
        loss = np.abs(np.log(anees))
        b_loss = np.abs(np.log(b_anees))
        best = int(np.argmin(loss))
        diff_lo = np.percentile(b_loss - b_loss[best], 2.5, axis=1)
        adm_b = diff_lo <= 0.0
        admissible &= adm_b
        for b_r in (b_rmse1, b_rmset):
            ratio_reps.append(b_r / b_r.min(axis=0))
        summary[name] = {
            "rmse_first": rmse1.tolist(),
            "rmse_time": rmset.tolist(),
            "rmse_first_ratio": (rmse1 / rmse1.min()).tolist(),
            "rmse_time_ratio": (rmset / rmset.min()).tolist(),
            "anees_time_ci": [_ci(net[a]) for a in range(na)],
            "anees_first_ci": [_ci(ne[a, :, 0]) for a in range(na)],
            "consistency_loss": loss.tolist(),
            "consistency_best_alpha": ALPHAS[best],
            "loss_minus_best_ci_low": diff_lo.tolist(),
            "admissible": adm_b.tolist(),
            "failures": fail.tolist(),
            "runs": n_runs,
            # Added in round 2, after the decision (report §14.8); no new random draws, so the
            # fields above are unchanged: 95 % paired-bootstrap percentile CI of RMSE(α)/RMSE(α*)
            # with α* the point-best α of that metric (its own ratio is exactly 1).
            "rmse_first_ratio_ci": _ratio_ci(b_rmse1, int(np.argmin(rmse1))),
            "rmse_time_ratio_ci": _ratio_ci(b_rmset, int(np.argmin(rmset))),
        }
    point = []
    for name in data:
        point.append(np.array(summary[name]["rmse_first_ratio"]))
        point.append(np.array(summary[name]["rmse_time_ratio"]))
    s_point = np.max(np.stack(point), axis=0)
    s_reps = np.max(np.stack(ratio_reps), axis=0)  # (α, B)
    order = [a for a in np.argsort(s_point) if admissible[a]]
    decision = {"S": s_point.tolist(), "admissible": admissible.tolist()}
    if not order:
        decision.update(rule="5: no admissible alpha -> literature default", alpha=1e-3)
    elif len(order) == 1:
        decision.update(rule="4: single admissible alpha", alpha=ALPHAS[order[0]])
    else:
        b, s2 = order[0], order[1]
        q = s_reps[s2] / s_reps[b]
        lo, hi = np.percentile(q, [2.5, 97.5])
        decision.update(second=ALPHAS[s2], ratio_second_over_best_ci=[float(lo), float(hi)])
        if lo > 1.0:
            decision.update(rule="4: clearly better", alpha=ALPHAS[b])
        else:
            decision.update(rule="5: no clear winner -> literature default", alpha=1e-3)
    return summary, decision


if __name__ == "__main__":
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    sim = simulate(workers)
    summ, dec = decide(sim)
    print(
        json.dumps(
            {
                "alphas": ALPHAS,
                "seed": SEED,
                "bootstrap": N_BOOT,
                "benchmarks": summ,
                "decision": dec,
            },
            indent=1,
        )
    )
