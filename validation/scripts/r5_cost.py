"""Round-5 re-check (report §19, item 7): cost of the round-4 declared verdict vs round 3.

Independent harness (not ``r4_fix_cost.py``). Round 3 is ``_linalg.py`` at ``4087c60`` loaded
from git into its own module; round 4 is the working tree. Inputs: 200 ESKF ``Q_d`` (tactical
IMU, Δt = 0.01 s) and 200 (VRW only, Δt = 1 s) from ``r4_cost.qd_cases`` (the round-4
verifier's inputs), plus a full ESKF ``propagate`` at Δt = 0.01 s with each rule patched in.
Per round the six (case, variant) timings run in a random order; each timing is the min of 9
repetitions. 8 rounds. The host is shared and loaded, so only per-round ratios and
differences are reported (median and range).

Run: ``uv run python validation/scripts/r5_cost.py`` (writes ``r5_cost_results.json``).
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
from aeroforge.estimation import GnssInsEskf, NavState
from aeroforge.estimation import _linalg as la
from aeroforge.estimation.quaternion import quat_from_euler

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from r4_cost import TACTICAL, VRW_ONLY, qd_cases  # noqa: E402

OUT = HERE / "r5_cost_results.json"
REPS, ROUNDS = 9, 8


def _round3():
    src = subprocess.run(
        ["git", "show", "4087c60:python/aeroforge/estimation/_linalg.py"],
        cwd=HERE.parents[1],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    spec = importlib.util.spec_from_loader("r5_linalg_round3", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(src, "4087c60:_linalg.py", "exec"), mod.__dict__)
    return mod


R3 = _round3()
VARIANTS = {"r3": R3._declared_decide, "r4": la._declared_decide}
ORIG = la._declared_decide


def t_decide(cases, fn):
    best = np.inf
    for _ in range(REPS):
        t0 = time.perf_counter()
        for a, atol in cases:
            fn(a, atol, "Q_d")
        best = min(best, time.perf_counter() - t0)
    return best / len(cases) * 1e3


def t_eskf(fn, steps=150):
    la._declared_decide = fn
    try:
        best = np.inf
        gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
        for _ in range(REPS):
            s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
            f = GnssInsEskf(s, np.eye(15) * 1e-2, TACTICAL)
            t0 = time.perf_counter()
            for _ in range(steps):
                f.propagate(gy, ac, gy, ac, 0.01)
            best = min(best, time.perf_counter() - t0)
        return best / steps * 1e3
    finally:
        la._declared_decide = ORIG


def main():
    sets = {"tactical_dt0.01": qd_cases(TACTICAL, 0.01), "vrw_only_dt1": qd_cases(VRW_ONLY, 1.0)}
    for cases in sets.values():  # same verdict on every input
        for a, atol in cases:
            assert VARIANTS["r3"](a, atol, "Q_d")[3] == VARIANTS["r4"](a, atol, "Q_d")[3]
    jobs = [(k, v) for k in (*sets, "eskf_step") for v in VARIANTS]
    rng = np.random.default_rng(zlib.crc32(b"r5-cost"))
    rows = []
    for r in range(ROUNDS):
        row = {"round": r, "load": os.getloadavg()[0]}
        for i in rng.permutation(len(jobs)):
            key, v = jobs[i]
            fn = VARIANTS[v]
            row[f"{key}/{v}"] = t_eskf(fn) if key == "eskf_step" else t_decide(sets[key], fn)
        rows.append(row)
        print(json.dumps(row), flush=True)
    summ = {}
    for key in (*sets, "eskf_step"):
        ratio = [x[f"{key}/r4"] / x[f"{key}/r3"] for x in rows]
        added = [x[f"{key}/r4"] - x[f"{key}/r3"] for x in rows]
        summ[key] = {
            "ratio_median": float(np.median(ratio)),
            "ratio_min": min(ratio),
            "ratio_max": max(ratio),
            "added_ms_median": float(np.median(added)),
            "added_ms_min": min(added),
            "added_ms_max": max(added),
        }
    res = {
        "rounds": rows,
        "summary": summ,
        "load_range": [min(x["load"] for x in rows), max(x["load"] for x in rows)],
    }
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
