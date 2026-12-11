# ruff: noqa: RUF002
"""UKF sigma-point spread study: which default α should ``MerweScaledSigmaPoints`` use?

Written by the independent re-check (validation/reports/estimation-verification.md §11) BEFORE
the first run; the expectations and the decision rule below were not changed afterwards.

Benchmarks (2-D nearly-constant-velocity target, state ``[p_N, p_E, v_N, v_E]``, Δt = 1 s,
q = 0.05 m²/s³, 30 epochs, first measurement at the initial time; identical to
tests/verify_estimation_nonlinear.py except for the prior / measurement listed):

* ``strong``  – range–bearing, ``R = diag(1 m², (0.01 rad)²)``, prior σ_pos = 50 m, σ_vel = 5 m/s
  at r = 200 m. Second-order range term ``σ⊥²/(2r) = 6.25 m = 6.25 σ_r`` (the verifier's §4 case).
* ``mild``    – the same with prior σ_pos = 15 m, σ_vel = 1.5 m/s: ``σ⊥²/(2r) = 0.56 m = 0.56 σ_r``,
  mixed bearing term ``σ_rσ⊥/r² = 3.8e-4 rad = 0.04 σ_b`` (mildly nonlinear).
* ``linear``  – position measurement ``z = [p_N, p_E] + v``, ``R = I m²``, prior as ``strong``.
  The UT is exact for affine maps, so every (α, κ) must give the KF result up to round-off.

Configurations: α ∈ {1e-3, 1e-2, 0.1, 0.5, 1}, β = 2, κ ∈ {0, 3 − n = −1}; plus the EKF.
Common random numbers: run j uses ``run_rng(SEED, j)`` for every configuration, so differences
between configurations are paired.

Statistics (N runs; each run is one i.i.d. sample, so run-level SE needs no model of the
correlation between epochs):
* ANEES (4 dof) at k = 1, 5, 30 and the time mean over k = 1..30, each with a 95 % CI
  ``mean ± 1.96·sd/√N``; reference: the Bonferroni band of the verifier
  (``chi2_interval(4, N, 1 − 0.05/3)``), 4.0 for the time mean.
* mean NIS (2 dof) at k = 1 and over all epochs, 95 % CI.
* position RMSE at k = 1, 5, 30 (√ of the run-mean squared error); the paired difference of the
  squared error against α = 1, κ = 0 with a 95 % CI.
* the number of runs aborted by a ``CovarianceError`` (non-PD sigma-point covariance).

Expectations (fixed in writing before running):
E1 linear: all configurations agree with the EKF (= KF here) to ≤ 1e-6 relative in x and P at
   every epoch of every run, and the ANEES is inside the band at k = 1, 5, 30.
E2 strong: the first-update ANEES decreases monotonically with α (κ = 0). Harness sanity: the
   EKF and α = 1e-3 / α = 1 values are of the size the verifier found (208.8, 104.2, 5.81 at
   N = 200); no exact match is expected because the random draws are made in another order.
E3 mild: every α is within or near the band; differences between α are much smaller than in the
   strong case.
E4 κ = −1 behaves like κ = 0 at the same λ-scale but has W₀ᵐ < 0 even at α = 1.
Decision rule for the recommended default (fixed before running):
  (i) no numerical failures on any benchmark;
  (ii) among those, the smallest worst-case |ANEES(k=1)/4 − 1| over strong and mild;
  (iii) position RMSE not significantly worse (paired 95 % CI excludes a degradation > 1 %)
        than the best configuration on any benchmark.

Usage::

    uv run python validation/scripts/ukf_alpha_study.py N_RUNS SEED > out.json
    uv run python validation/scripts/ukf_alpha_study.py N_RUNS SEED oracle   # k = 1 oracle only

Recorded runs: ``ukf_alpha_study_results.json`` (N = 2000, seed 31415) and
``ukf_alpha_study_oracle.json`` (same N and seed).
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from aeroforge.estimation import (
    CovarianceError,
    ExtendedKalmanFilter,
    MerweScaledSigmaPoints,
    UnscentedKalmanFilter,
    chi2_interval,
    nees,
    run_rng,
)
from aeroforge.estimation.quaternion import wrap_angle

DT, QPSD, N_STEPS = 1.0, 0.05, 30
F = np.block([[np.eye(2), DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
Q = QPSD * np.block(
    [[DT**3 / 3 * np.eye(2), DT**2 / 2 * np.eye(2)], [DT**2 / 2 * np.eye(2), DT * np.eye(2)]]
)
X0 = np.array([200.0, 0.0, 0.0, 10.0])
ALPHAS = (1e-3, 1e-2, 0.1, 0.5, 1.0)
KAPPAS = (0.0, -1.0)
EPOCHS = (1, 5, 30)


def h_rb(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def jac_rb(x):
    r2 = x[0] ** 2 + x[1] ** 2
    r = np.sqrt(r2)
    return np.array([[x[0] / r, x[1] / r, 0, 0], [-x[1] / r2, x[0] / r2, 0, 0]])


def resid_rb(a, b):
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    d[1] = wrap_angle(d[1])
    return d


H_LIN = np.array([[1.0, 0, 0, 0], [0, 1.0, 0, 0]])


def h_lin(x):
    return H_LIN @ x


def jac_lin(_x):
    return H_LIN


BENCH = {
    "strong": dict(
        h=h_rb,
        jac=jac_rb,
        resid=resid_rb,
        R=np.diag([1.0, 0.01**2]),
        P0=np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2]),
    ),
    "mild": dict(
        h=h_rb,
        jac=jac_rb,
        resid=resid_rb,
        R=np.diag([1.0, 0.01**2]),
        P0=np.diag([15.0**2, 15.0**2, 1.5**2, 1.5**2]),
    ),
    "linear": dict(
        h=h_lin,
        jac=jac_lin,
        resid=None,
        R=np.eye(2),
        P0=np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2]),
    ),
}


def configs():
    out = [("ekf", None, None)]
    out += [("ukf", a, k) for k in KAPPAS for a in ALPHAS]
    return out


def one_run(bench: str, seed: int, j: int):
    """All configurations on run j (common random numbers). Returns dict cfg -> arrays."""
    b = BENCH[bench]
    lq, lr, lp = (np.linalg.cholesky(m) for m in (Q, b["R"], b["P0"]))
    rng = run_rng(seed, j)
    xh0 = X0 + lp @ rng.standard_normal(4)
    truth, zs = [], []
    x = X0.copy()
    for k in range(1, N_STEPS + 1):
        if k > 1:
            x = F @ x + lq @ rng.standard_normal(4)
        truth.append(x.copy())
        zs.append(b["h"](x) + lr @ rng.standard_normal(2))
    res = {}
    for kind, alpha, kappa in configs():
        key = "ekf" if kind == "ekf" else f"a={alpha:g},k={kappa:g}"
        if kind == "ekf":
            filt = ExtendedKalmanFilter(xh0, b["P0"])
        else:
            pts = MerweScaledSigmaPoints(4, alpha=alpha, beta=2.0, kappa=kappa)
            filt = UnscentedKalmanFilter(xh0, b["P0"], pts)
        ne = np.full(N_STEPS + 1, np.nan)
        ni = np.full(N_STEPS + 1, np.nan)
        se = np.full(N_STEPS + 1, np.nan)
        xs = np.full((N_STEPS + 1, 4), np.nan)
        ps = np.full((N_STEPS + 1, 4, 4), np.nan)
        failed = False
        try:
            for k in range(1, N_STEPS + 1):
                if k > 1:
                    if kind == "ekf":
                        filt.predict(lambda s: F @ s, Q, jac=lambda s: F)
                    else:
                        filt.predict(lambda s: F @ s, Q)
                if kind == "ekf":
                    r = filt.update(zs[k - 1], b["h"], b["R"], jac=b["jac"], residual=b["resid"])
                else:
                    r = filt.update(zs[k - 1], b["h"], b["R"], residual=b["resid"])
                e = truth[k - 1] - filt.x
                ne[k] = nees(e, filt.P)
                ni[k] = r.nis
                se[k] = float(e[:2] @ e[:2])
                xs[k], ps[k] = filt.x, filt.P
        except CovarianceError:
            failed = True
        res[key] = dict(nees=ne, nis=ni, se=se, failed=failed, x=xs, P=ps)
    return res


def _ci(v):
    v = np.asarray(v, dtype=float)
    m = float(np.mean(v))
    h = 1.96 * float(np.std(v, ddof=1)) / np.sqrt(v.size)
    return [m, m - h, m + h]


def study(bench: str, n_runs: int, seed: int) -> dict:
    with ProcessPoolExecutor(max_workers=8) as ex:
        runs = list(ex.map(one_run, [bench] * n_runs, [seed] * n_runs, range(n_runs)))
    keys = list(runs[0].keys())
    lo, hi = chi2_interval(4, n_runs, 1 - 0.05 / 3)
    out = {"bench": bench, "n_runs": n_runs, "seed": seed, "band": [lo, hi], "configs": {}}
    ref = "a=1,k=0"
    lin_dev = {}
    for key in keys:
        ok = [r[key] for r in runs if not r[key]["failed"]]
        nf = n_runs - len(ok)
        ne = np.array([r["nees"] for r in ok])
        ni = np.array([r["nis"] for r in ok])
        se = np.array([r["se"] for r in ok])
        d = {"failed_runs": nf}
        for k in EPOCHS:
            d[f"anees_k{k}"] = _ci(ne[:, k])
            d[f"rmse_k{k}"] = float(np.sqrt(se[:, k].mean()))
        d["anees_time_mean"] = _ci(ne[:, 1:].mean(axis=1))
        d["nis_k1"] = _ci(ni[:, 1])
        d["nis_time_mean"] = _ci(ni[:, 1:].mean(axis=1))
        if nf == 0:
            ref_se = np.array([r[ref]["se"] for r in runs])
            for k in EPOCHS:
                d[f"paired_dse_vs_{ref}_k{k}"] = _ci(se[:, k] - ref_se[:, k])
        if bench == "linear" and key != "ekf":
            dx = max(
                float(
                    np.max(
                        np.abs(r[key]["x"][1:] - r["ekf"]["x"][1:])
                        / (np.abs(r["ekf"]["x"][1:]) + 1.0)
                    )
                )
                for r in runs
            )
            dp = max(
                float(
                    np.max(np.abs(r[key]["P"][1:] - r["ekf"]["P"][1:]))
                    / np.max(np.abs(r["ekf"]["P"][1:]))
                )
                for r in runs
            )
            lin_dev[key] = [dx, dp]
        out["configs"][key] = d
    if lin_dev:
        out["linear_max_rel_dev_vs_kf_x_P"] = lin_dev
    return out


def cancellation_probe() -> dict:
    """UT of the range–bearing map as the prior shrinks: the exact result tends to the
    linearised ``J P Jᵀ`` (curvature terms vanish as σ²), so the relative deviation of the UT
    covariance from ``J P Jᵀ`` must fall like σ (curvature) until round-off dominates. The
    round-off floor of the scaled UT grows like ε·|h|/(α σ)² through the W₀ ≈ −1/α² term."""
    from aeroforge.estimation.ukf import unscented_transform

    x = X0.copy()
    out = {}
    for alpha in ALPHAS:
        pts = MerweScaledSigmaPoints(4, alpha=alpha)
        wm, wc = pts.weights()
        row = []
        for sig in (1e1, 1e0, 1e-1, 1e-2, 1e-3, 1e-4, 1e-5, 1e-6):
            p = np.diag([sig**2, sig**2, (sig / 10) ** 2, (sig / 10) ** 2])
            chi = pts.sigma_points(x, p)
            zs = np.array([h_rb(c) for c in chi])
            _, s, _ = unscented_transform(zs, wm, wc, None, None, resid_rb)
            j = jac_rb(x)
            lin = j @ p @ j.T
            rel = float(np.max(np.abs(s - lin) / np.sqrt(np.outer(np.diag(lin), np.diag(lin)))))
            row.append([sig, rel])
        out[f"{alpha:g}"] = {"W0m": float(wm[0]), "W0c": float(wc[0]), "rel_dev": row}
    return out


def oracle_first_update(bench: str, n_runs: int, seed: int, m: int = 20_000) -> dict:
    """Exact-moment LMMSE first update (the verifier's §4 oracle) on the same draws as
    :func:`one_run` (``x̂₀`` and ``z₁`` are the first two draws of ``run_rng(seed, j)``), with
    the moments of ``h(x)``, ``x ~ N(x̂₀, P₀)`` estimated from ``m`` samples of an independent
    generator. Added after the main run to give a reference RMSE/ANEES at k = 1."""
    b = BENCH[bench]
    lr, lp = np.linalg.cholesky(b["R"]), np.linalg.cholesky(b["P0"])
    ne, se = np.empty(n_runs), np.empty(n_runs)
    for j in range(n_runs):
        rng = run_rng(seed, j)
        xh0 = X0 + lp @ rng.standard_normal(4)
        z = b["h"](X0) + lr @ rng.standard_normal(2)
        xs = xh0 + rng_samples(seed, j, m) @ lp.T
        hs = np.array([b["h"](x) for x in xs])
        zh = hs.mean(axis=0)
        dz = hs - zh
        dxs = xs - xs.mean(axis=0)
        s = dz.T @ dz / (m - 1) + b["R"]
        pxz = dxs.T @ dz / (m - 1)
        pxx = dxs.T @ dxs / (m - 1)
        k = np.linalg.solve(s, pxz.T).T
        y = b["resid"](z, zh) if b["resid"] is not None else z - zh
        xp = xs.mean(axis=0) + k @ y
        pp = pxx - k @ s @ k.T
        e = X0 - xp
        ne[j] = nees(e, pp)
        se[j] = float(e[:2] @ e[:2])
    return {"anees_k1": _ci(ne), "rmse_k1": float(np.sqrt(se.mean())), "m": m}


def rng_samples(seed: int, j: int, m: int):
    return np.random.default_rng([seed, j, 99]).standard_normal((m, 4))


def main() -> None:
    n_runs, seed = int(sys.argv[1]), int(sys.argv[2])
    if len(sys.argv) > 3 and sys.argv[3] == "oracle":
        print(json.dumps({b: oracle_first_update(b, n_runs, seed) for b in ("strong", "mild")}))
        return
    benches = sys.argv[3].split(",") if len(sys.argv) > 3 else list(BENCH)
    res = {b: study(b, n_runs, seed) for b in benches}
    res["cancellation"] = cancellation_probe()
    print(json.dumps(res))


if __name__ == "__main__":
    main()
