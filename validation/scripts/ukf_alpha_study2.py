# ruff: noqa: RUF002
"""Independent reproduction of the UKF α study (re-check 2 of b2b8e59).

The criteria C1–C4 and the verdict rule are in validation/reports/estimation-verification.md
§13.1, committed (84ed871) before this script was first run. The script shares no code with
``ukf_alpha_study.py``: own truth/measurement generation, own RNG streams
(``np.random.default_rng([SEED, run, stream])``), own NEES (``numpy.linalg.solve``), and its own
textbook UKF (:func:`ref_ukf_run`, written from Wan & van der Merwe 2000 eq. 15) used to
cross-check the package filter (C1). The scenario parameters are those documented in §4/§11.4.

Designs
-------
* ``replica``  – fixed truth X0, x̂₀ ~ N(X0, P0) (as §11.4);
* ``bayes``    – fixed x̂₀ = X0, truth ~ N(x̂₀, P0) (E[NEES] = n is a theorem for the exact
  Bayesian / exact-moment LMMSE first update).

Large n (C4): K independent targets (own sensor each) stacked into one UKF, n = 4K. Each
target's measurement depends only on its own 4 states, so only the effective spread of its
sigma points changes (±√n σ at α = 1; equivalent to κ_eff = n − 4 in a 4-state filter).

Usage::

    uv run python validation/scripts/ukf_alpha_study2.py all > validation/scripts/ukf_alpha_study2_results.json
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from aeroforge.estimation import CovarianceError, MerweScaledSigmaPoints, UnscentedKalmanFilter

SEED = 4242
DT, QPSD, N_STEPS = 1.0, 0.05, 30
F1 = np.block([[np.eye(2), DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
Q1 = QPSD * np.block(
    [[DT**3 / 3 * np.eye(2), DT**2 / 2 * np.eye(2)], [DT**2 / 2 * np.eye(2), DT * np.eye(2)]]
)
X01 = np.array([200.0, 0.0, 0.0, 10.0])
SIG = {"strong": (50.0, 5.0), "mild": (15.0, 1.5), "linear": (50.0, 5.0)}
EPOCHS = (1, 5, 30)


def wrap(a):
    return (np.asarray(a) + np.pi) % (2.0 * np.pi) - np.pi


def make_model(scen: str, k_targets: int):
    n = 4 * k_targets
    f = np.kron(np.eye(k_targets), F1)
    q = np.kron(np.eye(k_targets), Q1)
    sp, sv = SIG[scen]
    p0 = np.kron(np.eye(k_targets), np.diag([sp**2, sp**2, sv**2, sv**2]))
    x0 = np.tile(X01, k_targets)
    if scen == "linear":
        r = np.eye(2 * k_targets)

        def h(x):
            return np.concatenate([x[4 * i : 4 * i + 2] for i in range(k_targets)])

        resid = None
    else:
        r = np.kron(np.eye(k_targets), np.diag([1.0, 0.01**2]))

        def h(x):
            out = np.empty(2 * k_targets)
            for i in range(k_targets):
                px, py = x[4 * i], x[4 * i + 1]
                out[2 * i] = np.sqrt(px * px + py * py)
                out[2 * i + 1] = np.arctan2(py, px)
            return out

        def resid(a, b):
            d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
            d[1::2] = wrap(d[1::2])
            return d

    return dict(n=n, f=f, q=q, p0=p0, x0=x0, r=r, h=h, resid=resid, k=k_targets)


def circ_mean(k_targets):
    def fn(zs, wm):
        out = wm @ zs
        b = zs[:, 1::2]
        out[1::2] = np.arctan2(wm @ np.sin(b), wm @ np.cos(b))
        return out

    return fn


def draw(model, design: str, j: int):
    """Truth trajectory, measurements and x̂₀ for run j (own streams per quantity)."""
    n, k = model["n"], model["k"]
    lp = np.linalg.cholesky(model["p0"])
    lq = np.linalg.cholesky(model["q"])
    lr = np.linalg.cholesky(model["r"])
    g0 = np.random.default_rng([SEED, j, 0])
    gq = np.random.default_rng([SEED, j, 1])
    gr = np.random.default_rng([SEED, j, 2])
    w0 = lp @ g0.standard_normal(n)
    if design == "replica":
        x_true, xh0 = model["x0"].copy(), model["x0"] + w0
    else:
        x_true, xh0 = model["x0"] + w0, model["x0"].copy()
    truth, zs = [], []
    x = x_true
    for step in range(1, N_STEPS + 1):
        if step > 1:
            x = model["f"] @ x + lq @ gq.standard_normal(n)
        truth.append(x.copy())
        zs.append(model["h"](x) + lr @ gr.standard_normal(2 * k))
    return xh0, truth, zs


def my_nees(e, p):
    return float(e @ np.linalg.solve(p, e))


def pkg_run(model, xh0, truth, zs, alpha, zmean=None):
    pts = MerweScaledSigmaPoints(model["n"], alpha=alpha, beta=2.0, kappa=0.0)
    filt = UnscentedKalmanFilter(xh0, model["p0"], pts)
    ne = np.full(N_STEPS + 1, np.nan)
    se = np.full(N_STEPS + 1, np.nan)
    xs, ps = [], []
    for step in range(1, N_STEPS + 1):
        if step > 1:
            filt.predict(lambda s: model["f"] @ s, model["q"])
        filt.update(zs[step - 1], model["h"], model["r"], residual=model["resid"], z_mean_fn=zmean)
        e = truth[step - 1] - filt.x
        ne[step] = my_nees(e, filt.P)
        se[step] = float(e[:2] @ e[:2])
        xs.append(filt.x.copy())
        ps.append(filt.P.copy())
    return ne, se, np.array(xs), np.array(ps)


def ref_ukf_run(model, xh0, zs, alpha, beta=2.0, kappa=0.0):
    """Textbook scaled UKF (Wan & van der Merwe 2000, eq. 15), additive noise, plain NumPy."""
    n = model["n"]
    lam = alpha**2 * (n + kappa) - n
    c = n + lam
    wm = np.full(2 * n + 1, 1.0 / (2.0 * c))
    wc = wm.copy()
    wm[0] = lam / c
    wc[0] = lam / c + 1.0 - alpha**2 + beta
    x, p = xh0.copy(), model["p0"].copy()
    resid = model["resid"] or (lambda a, b: a - b)
    xs, ps = [], []

    def points(x, p):
        s = np.linalg.cholesky(c * p)
        return np.vstack([x, x + s.T, x - s.T])

    for step in range(1, N_STEPS + 1):
        if step > 1:
            chi = points(x, p) @ model["f"].T
            x = wm @ chi
            d = chi - x
            p = (d.T * wc) @ d + model["q"]
            p = 0.5 * (p + p.T)
        chi = points(x, p)
        zc = np.array([model["h"](s) for s in chi])
        zh = wm @ zc
        dz = np.array([resid(zz, zh) for zz in zc])
        dx = chi - x
        s_ = (dz.T * wc) @ dz + model["r"]
        pxz = (dx.T * wc) @ dz
        k = np.linalg.solve(s_, pxz.T).T
        x = x + k @ resid(zs[step - 1], zh)
        p = p - k @ s_ @ k.T
        p = 0.5 * (p + p.T)
        xs.append(x.copy())
        ps.append(p.copy())
    return np.array(xs), np.array(ps)


def one(args):
    scen, design, k_targets, j, cross = args
    model = make_model(scen, k_targets)
    xh0, truth, zs = draw(model, design, j)
    out = {}
    cfgs = [("a=0.001", 1e-3, None), ("a=1", 1.0, None)]
    if k_targets > 1 and scen != "linear":
        cfgs.append(("a=1,circ", 1.0, circ_mean(k_targets)))
    for key, alpha, zm in cfgs:
        try:
            ne, se, xs, ps = pkg_run(model, xh0, truth, zs, alpha, zm)
            out[key] = dict(ne=ne, se=se, failed=False)
            if cross and key == "a=1":
                rx, rp = ref_ukf_run(model, xh0, zs, 1.0)
                out["cross_dx"] = float(np.max(np.abs(xs - rx) / (np.abs(rx) + 1.0)))
                out["cross_dp"] = float(
                    max(
                        np.max(np.abs(ps[i] - rp[i])) / np.max(np.abs(rp[i]))
                        for i in range(N_STEPS)
                    )
                )
            if scen == "linear":
                out[key]["x"], out[key]["P"] = xs, ps
        except (CovarianceError, np.linalg.LinAlgError) as exc:
            out[key] = dict(ne=None, se=None, failed=True, err=str(exc)[:120])
    if scen == "linear":  # KF reference (own implementation)
        x, p = xh0.copy(), model["p0"].copy()
        hm = np.zeros((2 * k_targets, model["n"]))
        for i in range(k_targets):
            hm[2 * i, 4 * i] = hm[2 * i + 1, 4 * i + 1] = 1.0
        kx, kp = [], []
        for step in range(1, N_STEPS + 1):
            if step > 1:
                x = model["f"] @ x
                p = model["f"] @ p @ model["f"].T + model["q"]
            s_ = hm @ p @ hm.T + model["r"]
            kg = np.linalg.solve(s_, hm @ p).T
            x = x + kg @ (zs[step - 1] - hm @ x)
            ikh = np.eye(model["n"]) - kg @ hm
            p = ikh @ p @ ikh.T + kg @ model["r"] @ kg.T
            kx.append(x.copy())
            kp.append(p.copy())
        kx, kp = np.array(kx), np.array(kp)
        dev = 0.0
        for key in ("a=0.001", "a=1"):
            if not out[key]["failed"]:
                dx = np.max(np.abs(out[key]["x"] - kx) / (np.abs(kx) + 1.0))
                dp = max(
                    np.max(np.abs(out[key]["P"][i] - kp[i])) / np.max(np.abs(kp[i]))
                    for i in range(N_STEPS)
                )
                out[key]["kf_dev"] = [float(dx), float(dp)]
                dev = max(dev, dx, dp)
            del out[key]["x"], out[key]["P"]
    return out


def ci(v):
    v = np.asarray(v, dtype=float)
    m = float(v.mean())
    h = 1.96 * float(v.std(ddof=1)) / np.sqrt(v.size)
    return [m, m - h, m + h]


def summarise(scen, design, k_targets, n_runs, cross=False):
    with ProcessPoolExecutor(max_workers=8) as ex:
        runs = list(
            ex.map(one, [(scen, design, k_targets, j, cross) for j in range(n_runs)], chunksize=8)
        )
    n = 4 * k_targets
    res = {"scen": scen, "design": design, "n": n, "runs": n_runs, "configs": {}}
    keys = [k for k in runs[0] if not k.startswith("cross")]
    for key in keys:
        ok = [r[key] for r in runs if not r[key]["failed"]]
        d = {"failed": n_runs - len(ok)}
        if d["failed"]:
            d["first_error"] = next(r[key]["err"] for r in runs if r[key]["failed"])
        if ok:
            ne = np.array([r["ne"] for r in ok]) / n  # normalised NEES (target 1)
            se = np.array([r["se"] for r in ok])
            for k in EPOCHS:
                d[f"anees_n_k{k}"] = ci(ne[:, k])
                d[f"rmse_k{k}"] = float(np.sqrt(se[:, k].mean()))
            d["anees_n_tmean"] = ci(ne[:, 1:].mean(axis=1))
            if scen == "linear":
                d["max_kf_dev_x_P"] = [
                    max(r["kf_dev"][0] for r in ok),
                    max(r["kf_dev"][1] for r in ok),
                ]
        res["configs"][key] = d
    both = [r for r in runs if not r["a=1"]["failed"] and not r["a=0.001"]["failed"]]
    if both:
        a1 = np.array([r["a=1"]["ne"] for r in both]) / n
        a3 = np.array([r["a=0.001"]["ne"] for r in both]) / n
        s1 = np.array([r["a=1"]["se"] for r in both])
        s3 = np.array([r["a=0.001"]["se"] for r in both])
        res["paired_a1_minus_a1e-3"] = {
            "runs": len(both),
            "anees_n_k1": ci(a1[:, 1] - a3[:, 1]),
            "anees_n_tmean": ci(a1[:, 1:].mean(axis=1) - a3[:, 1:].mean(axis=1)),
            **{f"dmse_k{k}": ci(s1[:, k] - s3[:, k]) for k in EPOCHS},
        }
    if cross:
        res["cross_max_dx"] = max(r["cross_dx"] for r in runs if "cross_dx" in r)
        res["cross_max_dp"] = max(r["cross_dp"] for r in runs if "cross_dp" in r)
    return res


def h_rb_vec(xs):
    return np.stack([np.hypot(xs[:, 0], xs[:, 1]), np.arctan2(xs[:, 1], xs[:, 0])], axis=1)


def _lmmse(xh0, p0, z, r, samples):
    """Exact-moment (sampled) LMMSE first update; returns (x̂, P)."""
    xs = xh0 + samples @ np.linalg.cholesky(p0).T
    hs = h_rb_vec(xs)
    m = xs.shape[0]
    zh = hs.mean(axis=0)
    dz = hs - zh
    dz[:, 1] = wrap(dz[:, 1])
    dx = xs - xs.mean(axis=0)
    s_ = dz.T @ dz / (m - 1) + r
    pxz = dx.T @ dz / (m - 1)
    k = np.linalg.solve(s_, pxz.T).T
    y = z - zh
    y[1] = wrap(y[1])
    return xs.mean(axis=0) + k @ y, dx.T @ dx / (m - 1) - k @ s_ @ k.T


def oracle_k1(scen: str, design: str, n_runs: int, m: int = 20_000) -> dict:
    """ADDED AFTER THE FIRST RUN (harness validation, not a pre-registered criterion).

    First-update LMMSE with sampled exact moments on the same draws as :func:`draw`. In the
    ``bayes`` design x̂₀ is fixed, so P_LMMSE is deterministic and E[NEES] = n exactly (the LMMSE
    error covariance is P_LMMSE without any Gaussian assumption); one sample set of 10·m points
    is shared by all runs. In the ``replica`` design no such identity holds (the truth is not
    distributed as the filter's prior given x̂₀), so this shows what that design measures.
    """
    model = make_model(scen, 1)
    ne = np.empty(n_runs)
    shared = np.random.default_rng([SEED, 10**6, 9]).standard_normal((10 * m, 4))
    for j in range(n_runs):
        xh0, truth, zs = draw(model, design, j)
        smp = (
            shared
            if design == "bayes"
            else np.random.default_rng([SEED, j, 9]).standard_normal((m, 4))
        )
        xp, pp = _lmmse(xh0, model["p0"], zs[0], model["r"], smp)
        ne[j] = my_nees(truth[0] - xp, pp) / 4.0
    return {"scen": scen, "design": design, "runs": n_runs, "oracle_anees_n_k1": ci(ne)}


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    out = []
    if what in ("all", "n4"):
        for design in ("replica", "bayes"):
            for scen in ("strong", "mild", "linear"):
                out.append(
                    summarise(
                        scen, design, 1, 2000, cross=(scen == "strong" and design == "replica")
                    )
                )
                print(json.dumps(out[-1]), file=sys.stderr)
    if what in ("all", "oracle"):
        for design in ("replica", "bayes"):
            for scen in ("strong", "mild"):
                out.append(oracle_k1(scen, design, 2000))
                print(json.dumps(out[-1]), file=sys.stderr)
    if what in ("all", "extended"):
        # ADDED AFTER THE FIRST RUN: NEES is heavy-tailed (oracle max 396 in 2e5 draws), so the
        # N = 2000 normal-approximation CIs under-cover; strong case re-run with N = 20 000.
        for design in ("replica", "bayes"):
            r = summarise("strong", design, 1, 20_000)
            r["extended"] = True
            out.append(r)
            print(json.dumps(out[-1]), file=sys.stderr)
    if what in ("all", "large"):
        for k_targets in (3, 10):
            for scen in ("strong", "mild"):
                out.append(summarise(scen, "bayes", k_targets, 500))
                print(json.dumps(out[-1]), file=sys.stderr)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
