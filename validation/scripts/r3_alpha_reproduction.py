# ruff: noqa: RUF002, RUF003
"""Round-3 re-check: independent reproduction of two rows of the §1.4 α evidence tables.

Independent of ``ukf_alpha_study3.py`` and of the package UKF: own scaled-UT filter written from
the formulas in ``docs/modules/estimation.md`` §1.4 (moments about the central point, my own
derivation; vectorised over the sigma points), own truth and measurement generator, own seeds
``np.random.default_rng([3_2026, benchmark, run, stream])``. Benchmark specifications are those of
report §14.4 (RB-S40: 10 stacked range–bearing targets, σ_pos/σ_vel = 50/5, 500 runs, 30 epochs;
UNGM: Arulampalam et al. 2002 §VI with prior N(0, 10), 2000 runs, 100 steps). Tolerances were
fixed in report §15.1 (1d) before this script was first run.

Usage::

    uv run python validation/scripts/r3_alpha_reproduction.py 8 > validation/scripts/r3_alpha_reproduction_results.json
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

SEED = 3_2026
# Diagnostic added after the first run (report §15.3): ``--study-seeds`` runs this independent
# filter on the exact random streams of ukf_alpha_study3.py (seed 2027, benchmark indices 5 and 7)
# to separate filter differences from Monte-Carlo sampling differences.
STREAMS = {"RB-S40": (SEED, 0), "UNGM": (SEED, 1)}
ALPHAS = (1e-3, 1e-2, 0.1, 0.5, 1.0)


class PlainUkf:
    """Additive-noise UKF, scaled UT (β = 2, κ = 0).

    Moments are formed about the central point to avoid the cancellation of the huge negative
    W₀ (a plain textbook sum lost definiteness at α = 1e-3, n = 40 in a first attempt). With
    Aᵢ = 𝒴ᵢ − 𝒴₀, Wᵢ = 1/(2(n+λ)) (i ≥ 1) and m = Σ_{i≥1} Wᵢ Aᵢ, my own derivation from the
    textbook sum Σᵢ W⁽ᶜ⁾ᵢ (Aᵢ − m)(Aᵢ − m)ᵀ (A₀ = 0, ΣW⁽ᶜ⁾ = 2 − α² + β) gives
    ȳ = 𝒴₀ + m and P = Σ_{i≥1} Wᵢ AᵢAᵢᵀ + (β − α²) m mᵀ; the cross-covariance alike, where the
    state offset is exactly 0 for symmetric points.
    """

    def __init__(self, x0, p0, alpha):
        self.x = np.array(x0, dtype=float)
        self.p = np.array(p0, dtype=float)
        n = self.x.size
        self.c = alpha**2 * n  # n + λ with κ = 0
        self.w = 0.5 / self.c
        self.k_mm = 2.0 - alpha**2  # β − α² with β = 2

    def _points(self):
        s = np.linalg.cholesky(self.c * self.p)
        return np.vstack([self.x, self.x + s.T, self.x - s.T])

    def _moments(self, y, wrap_idx=None):
        a = y[1:] - y[0]
        if wrap_idx is not None:
            a[:, wrap_idx] = (a[:, wrap_idx] + np.pi) % (2 * np.pi) - np.pi
        m = self.w * a.sum(axis=0)
        cov = self.w * (a.T @ a) + self.k_mm * np.outer(m, m)
        return y[0] + m, a, m, cov

    def predict(self, f, q):
        self.x, _, _, cov = self._moments(f(self._points()))
        self.p = cov + q

    def update(self, z, h, r, wrap_idx=None):
        chi = self._points()
        zm, az, _, s = self._moments(h(chi), wrap_idx)
        s = s + r
        pxz = self.w * ((chi[1:] - chi[0]).T @ az)
        k = np.linalg.solve(s, pxz.T).T
        y = z - zm
        if wrap_idx is not None:
            y[wrap_idx] = (y[wrap_idx] + np.pi) % (2 * np.pi) - np.pi
        self.x = self.x + k @ y
        self.p = self.p - k @ s @ k.T
        self.p = 0.5 * (self.p + self.p.T)


# ---- RB-S40 -----------------------------------------------------------------------------------
K, DT, QPSD, EPOCHS = 10, 1.0, 0.05, 30
F1 = np.array([[1, 0, DT, 0], [0, 1, 0, DT], [0, 0, 1, 0], [0, 0, 0, 1]], dtype=float)
Q1 = QPSD * np.array(
    [
        [DT**3 / 3, 0, DT**2 / 2, 0],
        [0, DT**3 / 3, 0, DT**2 / 2],
        [DT**2 / 2, 0, DT, 0],
        [0, DT**2 / 2, 0, DT],
    ]
)


def rb_run(j, base=(SEED, 0)):
    n = 4 * K
    f = np.kron(np.eye(K), F1)
    q = np.kron(np.eye(K), Q1)
    p0 = np.kron(np.eye(K), np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2]))
    x0 = np.tile([200.0, 0.0, 0.0, 10.0], K)
    r = np.kron(np.eye(K), np.diag([1.0, 0.01**2]))
    g_truth, g_proc, g_meas = (np.random.default_rng([*base, j, s]) for s in range(3))
    x = x0 + np.sqrt(np.diag(p0)) * g_truth.standard_normal(n)
    lq = np.linalg.cholesky(q)
    sr = np.sqrt(np.diag(r))

    def h(pts):  # pts: (N, n) -> (N, 2K)
        xy = pts.reshape(pts.shape[0], K, 4)[:, :, :2]
        out = np.empty((pts.shape[0], K, 2))
        out[:, :, 0] = np.hypot(xy[..., 0], xy[..., 1])
        out[:, :, 1] = np.arctan2(xy[..., 1], xy[..., 0])
        return out.reshape(pts.shape[0], 2 * K)

    truth, zs = [], []
    for k in range(EPOCHS):
        if k:
            x = f @ x + lq @ g_proc.standard_normal(n)
        truth.append(x.copy())
        zs.append(h(x[None])[0] + sr * g_meas.standard_normal(2 * K))
    wrap = np.arange(1, 2 * K, 2)
    pos = np.zeros(n, dtype=bool)
    pos.reshape(K, 4)[:, :2] = True
    se = np.full((len(ALPHAS), EPOCHS), np.nan)
    ne = np.full((len(ALPHAS), EPOCHS), np.nan)
    for a, alpha in enumerate(ALPHAS):
        u = PlainUkf(x0, p0, alpha)
        for k in range(EPOCHS):
            if k:
                u.predict(lambda pts: pts @ f.T, q)
            u.update(zs[k], h, r, wrap)
            e = u.x - truth[k]
            se[a, k] = e[pos] @ e[pos] / (2 * K)
            ne[a, k] = e @ np.linalg.solve(u.p, e) / n
    return se, ne


# ---- UNGM -------------------------------------------------------------------------------------
def ungm_f(x, k):
    return x / 2 + 25 * x / (1 + x * x) + 8 * np.cos(1.2 * k)


def ungm_run(j, base=(SEED, 1)):
    g_truth, g_proc, g_meas = (np.random.default_rng([*base, j, s]) for s in range(3))
    x = np.sqrt(10.0) * g_truth.standard_normal()
    truth, zs = [], []
    for k in range(1, 101):
        x = ungm_f(x, k) + np.sqrt(10.0) * g_proc.standard_normal()
        truth.append(x)
        zs.append(x * x / 20 + g_meas.standard_normal())
    se = np.full((len(ALPHAS), 100), np.nan)
    ne = np.full((len(ALPHAS), 100), np.nan)
    for a, alpha in enumerate(ALPHAS):
        u = PlainUkf([0.0], [[10.0]], alpha)
        for k in range(1, 101):
            u.predict(lambda pts, k=k: ungm_f(pts, k), np.array([[10.0]]))
            u.update(np.array([zs[k - 1]]), lambda pts: pts * pts / 20, np.array([[1.0]]))
            e = u.x[0] - truth[k - 1]
            se[a, k - 1] = e * e
            ne[a, k - 1] = e * e / u.p[0, 0]
    return se, ne


def summarise(se, ne):
    """se, ne: (α, run, epoch). Means and standard errors across independent runs."""
    n_runs = se.shape[1]
    out = {}
    for label, per_run in (("first", se[:, :, 0]), ("time", se.mean(axis=2))):
        m = per_run.mean(axis=1)
        sem = per_run.std(axis=1, ddof=1) / np.sqrt(n_runs)
        rmse = np.sqrt(m)
        out[f"rmse_{label}"] = rmse.tolist()
        out[f"rmse_{label}_se"] = (sem / (2 * rmse)).tolist()  # delta method
        out[f"rmse_{label}_ratio"] = (rmse / rmse.min()).tolist()
    for label, per_run in (("time", ne.mean(axis=2)), ("first", ne[:, :, 0])):
        out[f"anees_{label}"] = per_run.mean(axis=1).tolist()
        out[f"anees_{label}_se"] = (per_run.std(axis=1, ddof=1) / np.sqrt(n_runs)).tolist()
    out["runs"] = n_runs
    return out


if __name__ == "__main__":
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    if "--study-seeds" in sys.argv:
        STREAMS.update({"RB-S40": (2027, 5), "UNGM": (2027, 7)})
    res = {"alphas": ALPHAS, "streams": STREAMS}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for name, fn, runs in (("RB-S40", rb_run, 500), ("UNGM", ungm_run, 2000)):
            out = list(pool.map(fn, range(runs), [STREAMS[name]] * runs, chunksize=10))
            se = np.stack([o[0] for o in out], axis=1)
            ne = np.stack([o[1] for o in out], axis=1)
            res[name] = summarise(se, ne)
    print(json.dumps(res, indent=1))
