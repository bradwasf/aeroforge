"""Round-4 fix (report §18): cost of the round-4 declared verdict against round 3.

Round 3 is ``_declared_decide`` of the library at ``4087c60`` (its ``_linalg.py`` loaded from
git); round 4 is the working tree. Same ESKF ``Q_d`` inputs as the verifier's
``r4_cost.py``. Interleaved A/B (order alternates per round), min of 9 repetitions per
variant and round, ``ROUNDS`` rounds. The host is shared, so only ratios and differences are
meaningful. Run: ``uv run python validation/scripts/r4_fix_cost.py``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from aeroforge.estimation import GnssInsEskf, NavState
from aeroforge.estimation import _linalg as la
from aeroforge.estimation.quaternion import quat_from_euler

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from r4_cost import TACTICAL, VRW_ONLY, qd_cases  # noqa: E402  (the verifier's inputs)
from r4_fix_slip_rate import R3  # noqa: E402  (round-3 _linalg, loaded from git)

OUT = HERE / "r4_fix_cost_results.json"
ROUNDS = int(os.environ.get("R4_ROUNDS", "6"))
REPS = 9
ROUND4 = la._declared_decide
ROUND3 = R3._declared_decide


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
        la._declared_decide = ROUND4


def main():
    sets = {"tactical_dt0.01": qd_cases(TACTICAL, 0.01), "vrw_only_dt1": qd_cases(VRW_ONLY, 1.0)}
    # same verdicts on these inputs (both accept every Q_d)
    for cases in sets.values():
        for a, atol in cases:
            assert ROUND3(a, atol, "Q_d")[3] == ROUND4(a, atol, "Q_d")[3]
    rows = []
    for r in range(ROUNDS):
        order = (("r3", ROUND3), ("r4", ROUND4)) if r % 2 == 0 else (("r4", ROUND4), ("r3", ROUND3))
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
        ratios = [x[f"{key}/r4"] / x[f"{key}/r3"] for x in rows]
        added = [(x[f"{key}/r4"] - x[f"{key}/r3"]) * 1e3 for x in rows]
        summ[key] = {
            "r3_ms_min": min(x[f"{key}/r3"] for x in rows) * 1e3,
            "r4_ms_min": min(x[f"{key}/r4"] for x in rows) * 1e3,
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
