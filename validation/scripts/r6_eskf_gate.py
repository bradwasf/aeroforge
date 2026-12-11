"""Round-6 re-check (report §21, items 1f and 6): the spectral gate on ESKF ``Q_d``.

For each ``Q_d`` with its declared ``atol``, the gate margin is ``(λ̂ + r̂)/W``, where
``W = 64·n·u·‖Ŝ‖_F``. The gate opens iff the margin is ≤ 1. Cases (inputs from
:func:`r4_cost.qd_cases`, 200 random states each):
* tactical IMU, Δt = 0.01, Van Loan (the §20.2 claim: ≥ 1.1e5);
* VRW-only (zero bias-noise densities), Δt = 1, Van Loan (claim: ≥ 9e5);
* both noise models with ``first_order_bounded`` (the ESKF's ``discretization="first_order"``),
  whose ``atol`` is much tighter. These were not in §20.

Run: ``uv run python validation/scripts/r6_eskf_gate.py`` → ``r6_eskf_gate_results.json``.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from aeroforge.estimation import (  # noqa: E402
    InsNoise,
    NavState,
    first_order_bounded,
    van_loan_bounded,
)
from aeroforge.estimation import _linalg as la  # noqa: E402
from aeroforge.estimation.ins import error_dynamics  # noqa: E402
from aeroforge.estimation.quaternion import quat_from_euler  # noqa: E402
from r4_cost import TACTICAL, VRW_ONLY  # noqa: E402

OUT = HERE / "r6_eskf_gate_results.json"


def cases(noise: InsNoise, dt: float, disc, count=200, seed=7):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(count):
        s = NavState(
            rng.standard_normal(3) * 100,
            rng.standard_normal(3) * 30,
            quat_from_euler(*rng.uniform(-1, 1, 3)),
            rng.standard_normal(3) * 1e-4,
            rng.standard_normal(3) * 1e-2,
        )
        f, g, qc = error_dynamics(
            s, rng.standard_normal(3) * 0.2, rng.standard_normal(3) * 3, noise
        )
        d = disc(f, qc, dt, g)
        out.append((d.qd, d.atol))
    return out


def margin(a, atol):
    lam: list[float] = []
    la._test_vectors(a, lam)
    n = a.shape[0]
    j = -int(np.frexp(float(np.max(np.abs(a))))[1])
    sn = np.ldexp(a, j)
    sn = 0.5 * (sn + sn.T)
    w = la._SPECTRAL_GATE * n * la.UNIT_ROUNDOFF * float(np.linalg.norm(sn))
    rhat = float(np.ldexp(np.max(np.sum(0.5 * atol + 0.5 * atol.T, axis=1)), j))
    return (lam[0] + rhat) / w


def main():
    t0 = time.perf_counter()
    res = {}
    for name, noise, dt, disc in (
        ("tactical_vanloan_dt0.01", TACTICAL, 0.01, van_loan_bounded),
        ("vrw_only_vanloan_dt1", VRW_ONLY, 1.0, van_loan_bounded),
        ("tactical_firstorder_dt0.01", TACTICAL, 0.01, first_order_bounded),
        ("vrw_only_firstorder_dt1", VRW_ONLY, 1.0, first_order_bounded),
        ("vrw_only_firstorder_dt0.01", VRW_ONLY, 0.01, first_order_bounded),
    ):
        ms = [margin(a, t) for a, t in cases(noise, dt, disc)]
        decisions = {}
        for a, t in cases(noise, dt, disc, count=50):
            d = la.check_noise_covariance(a, 15, "Q_d", atol=t)[1].decision
            decisions[d] = decisions.get(d, 0) + 1
        res[name] = {
            "min_margin": min(ms),
            "median_margin": float(np.median(ms)),
            "gate_opened": sum(x <= 1.0 for x in ms),
            "count": len(ms),
            "decisions_first_50": decisions,
        }
        print(name, res[name], flush=True)
    res["runtime_s"] = time.perf_counter() - t0
    OUT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
