# ruff: noqa: RUF002
"""Round-4 re-check (report §17, item 1c, observation): is the *total* declared ``atol`` of
``van_loan_bounded`` (rigorous rounding + labelled expm estimate) larger than the true error
``|Q̂_d − Q_d|``, with ``Q_d`` from a 60-digit ``mpmath.expm`` of the exact float inputs?

Not a pass criterion: the expm part is documented as an estimate. Run with an ephemeral mpmath
(not a project dependency): ``uv run --with mpmath python validation/scripts/r4_vanloan_total_mp.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import mpmath as mp
import numpy as np
from aeroforge.estimation import InsNoise, NavState, van_loan_bounded
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

mp.mp.dps = 60
OUT = Path(__file__).with_name("r4_vanloan_total_mp_results.json")


def exact_qd(f, w, dt):
    n = f.shape[0]
    m = mp.zeros(2 * n, 2 * n)
    for i in range(n):
        for j in range(n):
            m[i, j] = -mp.mpf(float(f[i, j])) * mp.mpf(dt)
            m[i, n + j] = mp.mpf(float(w[i, j])) * mp.mpf(dt)
            m[n + i, n + j] = mp.mpf(float(f[j, i])) * mp.mpf(dt)
    e = mp.expm(m)
    phi = mp.matrix(n, n)
    e12 = mp.matrix(n, n)
    for i in range(n):
        for j in range(n):
            phi[i, j] = e[n + j, n + i]
            e12[i, j] = e[i, n + j]
    q = phi * e12
    return [[(q[i, j] + q[j, i]) / 2 for j in range(n)] for i in range(n)]


def cases(rng, count):
    for t in range(count):
        if t % 3 == 0:
            s = NavState(
                rng.standard_normal(3) * 100,
                rng.standard_normal(3) * 30,
                quat_from_euler(*rng.uniform(-1, 1, 3)),
                rng.standard_normal(3) * 1e-4,
                rng.standard_normal(3) * 1e-2,
            )
            noise = InsNoise(1e-3, 1e-4, 1e-7, 1e-5, 3600.0, 3600.0)
            f, g, qc = error_dynamics(
                s, rng.standard_normal(3) * 0.2, rng.standard_normal(3) * 3, noise
            )
            yield "eskf", f, g @ qc @ g.T, float(rng.choice([0.01, 0.1, 1.0]))
        else:
            n = int(rng.integers(1, 6))
            f = rng.standard_normal((n, n)) * 10 ** rng.uniform(-2, 1)
            a = rng.standard_normal((n, n))
            yield "random", f, a @ a.T * 10 ** rng.uniform(-6, 6), float(10 ** rng.uniform(-3, 0))


def main(count=150, seed=2026_48):
    rng = np.random.default_rng(seed)
    out = {
        "cases": 0,
        "total_misses": 0,
        "rigorous_only_misses": 0,
        "max_err_over_total_atol": 0.0,
        "max_err_over_rigorous_atol": 0.0,
    }
    for _kind, f, w, dt in cases(rng, count):
        w = 0.5 * (w + w.T)
        r = van_loan_bounded(f, w, dt)
        ex = exact_qd(f, w, dt)
        n = f.shape[0]
        out["cases"] += 1
        miss_t = miss_r = False
        for i in range(n):
            for j in range(n):
                err = abs(mp.mpf(float(r.qd[i, j])) - ex[i][j])
                if err > r.atol[i, j]:
                    miss_t = True
                if err > r.atol_rigorous[i, j]:
                    miss_r = True
                if r.atol[i, j] > 0:
                    out["max_err_over_total_atol"] = max(
                        out["max_err_over_total_atol"], float(err / r.atol[i, j])
                    )
                if r.atol_rigorous[i, j] > 0:
                    out["max_err_over_rigorous_atol"] = max(
                        out["max_err_over_rigorous_atol"], float(err / r.atol_rigorous[i, j])
                    )
        out["total_misses"] += miss_t
        out["rigorous_only_misses"] += miss_r
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
