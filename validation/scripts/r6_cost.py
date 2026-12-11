# ruff: noqa: RUF002
"""Round-6 re-check (report §21, items 1f and 7): cost of round 5 (``253ea5a``) against round 4
(``_linalg.py`` at ``00c3f86``, loaded from git into its own module).

This is my own harness, not ``r5_fix_measure.py``. Per round the jobs run in a fresh random
order; each timing is the min of 9 repetitions; 10 rounds; only per-round ratios r5/r4 are
reported, because the host is shared and loaded. Jobs:
* the decision (``_declared_decide``) on 100 Van Loan ``Q_d`` each: tactical at Δt = 0.01 and
  VRW-only at Δt = 1 (the §20.3 claims: 1.07×, 1.12×);
* a full ESKF ``propagate`` (Van Loan, tactical, Δt = 0.01; claim 1.04×);
* **not in §20:** the same with ``discretization="first_order"``, whose ``Q_d`` opens the
  spectral gate on every step (``r6_eskf_gate.py``). Both the decision on 100 first-order
  ``Q_d`` and the full step.

Both versions must give the same decision on every ``Q_d`` (asserted).

Run: ``uv run python validation/scripts/r6_cost.py`` → ``r6_cost_results.json``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from aeroforge.estimation import (  # noqa: E402
    GnssInsEskf,
    NavState,
    first_order_bounded,
    van_loan_bounded,
)
from aeroforge.estimation import _linalg as la  # noqa: E402
from aeroforge.estimation.quaternion import quat_from_euler  # noqa: E402
from r4_cost import TACTICAL, VRW_ONLY  # noqa: E402
from r6_eskf_gate import cases  # noqa: E402

OUT = HERE / "r6_cost_results.json"
ROUND4 = "00c3f86"
REPS, ROUNDS = 9, int(os.environ.get("R6_ROUNDS", "10"))


def round4():
    src = subprocess.run(
        ["git", "show", f"{ROUND4}:python/aeroforge/estimation/_linalg.py"],
        cwd=HERE.parents[1],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    spec = importlib.util.spec_from_loader("r6_linalg_round4", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(src, f"{ROUND4}:_linalg.py", "exec"), mod.__dict__)
    return mod


def main():
    variants = {"r4": round4()._declared_decide, "r5": la._declared_decide}
    orig = la._declared_decide

    def t_decide(cs, fn):
        best = np.inf
        for _ in range(REPS):
            t0 = time.perf_counter()
            for a, atol in cs:
                fn(a, atol, "Q_d")
            best = min(best, time.perf_counter() - t0)
        return best / len(cs) * 1e3

    def t_eskf(fn, disc, steps=100):
        la._declared_decide = fn
        try:
            best = np.inf
            gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
            for _ in range(REPS):
                s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
                f = GnssInsEskf(s, np.eye(15) * 1e-2, TACTICAL, discretization=disc)
                t0 = time.perf_counter()
                for _ in range(steps):
                    f.propagate(gy, ac, gy, ac, 0.01)
                best = min(best, time.perf_counter() - t0)
            return best / steps * 1e3
        finally:
            la._declared_decide = orig

    sets = {
        "decide_tactical_vanloan": cases(TACTICAL, 0.01, van_loan_bounded, count=100),
        "decide_vrw_vanloan": cases(VRW_ONLY, 1.0, van_loan_bounded, count=100),
        "decide_tactical_firstorder": cases(TACTICAL, 0.01, first_order_bounded, count=100),
    }
    for cs in sets.values():
        for a, atol in cs:
            assert variants["r4"](a, atol, "Q_d")[3] == variants["r5"](a, atol, "Q_d")[3]
    steps = {"eskf_step_vanloan": "van_loan", "eskf_step_firstorder": "first_order"}
    jobs = [(k, v) for k in (*sets, *steps) for v in variants]
    rng = np.random.default_rng(zlib.crc32(b"r6-cost"))
    rows = []
    for r in range(ROUNDS):
        row = {"round": r, "load": os.getloadavg()[0]}
        for i in rng.permutation(len(jobs)):
            key, v = jobs[i]
            fn = variants[v]
            row[f"{key}/{v}"] = t_eskf(fn, steps[key]) if key in steps else t_decide(sets[key], fn)
        rows.append(row)
        print(json.dumps(row), flush=True)
    summ = {}
    for key in (*sets, *steps):
        ratio = [x[f"{key}/r5"] / x[f"{key}/r4"] for x in rows]
        summ[key] = {
            "ratio_median": float(np.median(ratio)),
            "ratio_min": min(ratio),
            "ratio_max": max(ratio),
            "added_ms_median": float(np.median([x[f"{key}/r5"] - x[f"{key}/r4"] for x in rows])),
        }
    res = {
        "summary": summ,
        "load_range": [min(x["load"] for x in rows), max(x["load"] for x in rows)],
        "rounds": rows,
    }
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
