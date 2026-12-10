"""Round-4 re-check (report §17, item 7): cost of the round-3 declared verdict
(``_declared_decide``: candidate search + exact certificates) against the round-2 rule
(``_declared``: candidate search only), on ESKF ``Q_d``.

Interleaved A/B (order alternates per round), min of 9 repetitions per variant and round,
``ROUNDS`` rounds; the host is shared, so only ratios and differences are meaningful.
Run: ``uv run python validation/scripts/r4_cost.py``.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
from aeroforge.estimation import GnssInsEskf, InsNoise, NavState, van_loan_bounded
from aeroforge.estimation import _linalg as la
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

OUT = Path(__file__).with_name("r4_cost_results.json")
ROUNDS = int(os.environ.get("R4_ROUNDS", "6"))
REPS = 9
TACTICAL = InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0)
VRW_ONLY = InsNoise(1e-3, 1e-4)


def qd_cases(noise, dt, count=200, seed=7):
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
        d = van_loan_bounded(f, qc, dt, g)
        out.append((d.qd, d.atol))
    return out


def round2(a, atol, name):  # same return shape as _declared_decide
    m, p, e = la._declared(a, atol, name)
    return m, p, e, "within_atol"


ROUND3 = la._declared_decide


def time_decision(cases, fn):
    best = np.inf
    for _ in range(REPS):
        t0 = time.perf_counter()
        for a, atol in cases:
            fn(a, atol, "Q_d")
        best = min(best, time.perf_counter() - t0)
    return best / len(cases)


def time_eskf(fn, steps=200):
    la._declared_decide = fn
    try:
        best = np.inf
        for _ in range(REPS):
            s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
            f = GnssInsEskf(s, np.eye(15) * 1e-2, TACTICAL)
            gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
            t0 = time.perf_counter()
            for _ in range(steps):
                f.propagate(gy, ac, gy, ac, 0.01)
            best = min(best, time.perf_counter() - t0)
        return best / steps
    finally:
        la._declared_decide = ROUND3


def main():
    sets = {"tactical_dt0.01": qd_cases(TACTICAL, 0.01), "vrw_only_dt1": qd_cases(VRW_ONLY, 1.0)}
    rows = []
    for r in range(ROUNDS):
        order = (("r2", round2), ("r3", ROUND3)) if r % 2 == 0 else (("r3", ROUND3), ("r2", round2))
        row = {"round": r, "load": os.getloadavg()[0]}
        for name, cases in sets.items():
            for v, fn in order:
                row[f"{name}/{v}"] = time_decision(cases, fn)
        for v, fn in order:
            row[f"eskf_step/{v}"] = time_eskf(fn)
        rows.append(row)
        print(row, flush=True)
    summ = {}
    for key in (*sets, "eskf_step"):
        ratios = [x[f"{key}/r3"] / x[f"{key}/r2"] for x in rows]
        added = [(x[f"{key}/r3"] - x[f"{key}/r2"]) * 1e3 for x in rows]
        summ[key] = {
            "ratio_min": min(ratios),
            "ratio_median": float(np.median(ratios)),
            "ratio_max": max(ratios),
            "added_ms_min": min(added),
            "added_ms_median": float(np.median(added)),
            "added_ms_max": max(added),
        }
    OUT.write_text(json.dumps({"rounds": rows, "summary": summ}, indent=1) + "\n")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
