# ruff: noqa: RUF002
"""Round-5 fixes (report §20): slip rates and cost of the declared verdict after round 5.

* ``slip``: re-runs the round-5 verifier's own harness (:mod:`r5_slip_rates`: its F1–F3
  families, seeds and exact classifier :mod:`r5_exact`, plus the implementer's three round-4
  families) against the working tree. Nothing in the generators or the classifier is changed;
  only the library under test is newer. Writes ``r5_fix_slip_results.json``.
* ``cost``: round 4 (``_linalg.py`` at ``00c3f86``, loaded from git into its own module) vs the
  working tree, on the round-4 verifier's ESKF ``Q_d`` inputs (:func:`r4_cost.qd_cases`: 200
  tactical-IMU at Δt = 0.01 s, 200 VRW-only at Δt = 1 s) and a full ESKF ``propagate``. Same
  method as :mod:`r5_cost`: per round the jobs run in a random order, each timing is the min of
  9 repetitions, 8 rounds; only per-round ratios are reported (the host is shared and loaded).
  Writes ``r5_fix_cost_results.json``.

Run: ``uv run python validation/scripts/r5_fix_measure.py slip|cost [per_family]``.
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

ROUND4 = "00c3f86"


def slip(per: int) -> None:
    import r5_slip_rates as R

    t0 = time.perf_counter()
    res: dict = {"per_family": per}
    for name, gen in (
        ("F1_offdiag", R.f1_offdiag),
        ("F2_large_n", R.f2_large_n),
        ("F3_cluster", R.f3_cluster),
    ):
        res[name] = R.tally(R.run_new(name, gen, per))
        print(name, json.dumps({k: v for k, v in res[name].items() if k != "by_class"}), flush=True)
    res["implementer_families"] = R.run_theirs()
    res["runtime_s"] = time.perf_counter() - t0
    (HERE / "r5_fix_slip_results.json").write_text(json.dumps(res, indent=1) + "\n")


def _round4():
    src = subprocess.run(
        ["git", "show", f"{ROUND4}:python/aeroforge/estimation/_linalg.py"],
        cwd=HERE.parents[1],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    spec = importlib.util.spec_from_loader("r5_fix_linalg_round4", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(src, f"{ROUND4}:_linalg.py", "exec"), mod.__dict__)
    return mod


def cost() -> None:
    from aeroforge.estimation import GnssInsEskf, NavState
    from aeroforge.estimation import _linalg as la
    from aeroforge.estimation.quaternion import quat_from_euler
    from r4_cost import TACTICAL, VRW_ONLY, qd_cases

    reps, rounds = 9, 8
    variants = {"r4": _round4()._declared_decide, "r5": la._declared_decide}
    orig = la._declared_decide

    def t_decide(cases, fn):
        best = np.inf
        for _ in range(reps):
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
            for _ in range(reps):
                s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
                f = GnssInsEskf(s, np.eye(15) * 1e-2, TACTICAL)
                t0 = time.perf_counter()
                for _ in range(steps):
                    f.propagate(gy, ac, gy, ac, 0.01)
                best = min(best, time.perf_counter() - t0)
            return best / steps * 1e3
        finally:
            la._declared_decide = orig

    sets = {"tactical_dt0.01": qd_cases(TACTICAL, 0.01), "vrw_only_dt1": qd_cases(VRW_ONLY, 1.0)}
    for cases in sets.values():  # same verdict on every input
        for a, atol in cases:
            assert variants["r4"](a, atol, "Q_d")[3] == variants["r5"](a, atol, "Q_d")[3]
    jobs = [(k, v) for k in (*sets, "eskf_step") for v in variants]
    rng = np.random.default_rng(zlib.crc32(b"r5-fix-cost"))
    rows = []
    for r in range(rounds):
        row = {"round": r, "load": os.getloadavg()[0]}
        for i in rng.permutation(len(jobs)):
            key, v = jobs[i]
            fn = variants[v]
            row[f"{key}/{v}"] = t_eskf(fn) if key == "eskf_step" else t_decide(sets[key], fn)
        rows.append(row)
        print(json.dumps(row), flush=True)
    summ = {}
    for key in (*sets, "eskf_step"):
        ratio = [x[f"{key}/r5"] / x[f"{key}/r4"] for x in rows]
        summ[key] = {
            "ratio_median": float(np.median(ratio)),
            "ratio_min": min(ratio),
            "ratio_max": max(ratio),
            "r4_ms_min": min(x[f"{key}/r4"] for x in rows),
            "r5_ms_min": min(x[f"{key}/r5"] for x in rows),
        }
    res = {
        "rounds": rows,
        "summary": summ,
        "load_range": [min(x["load"] for x in rows), max(x["load"] for x in rows)],
    }
    (HERE / "r5_fix_cost_results.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "slip"
    if mode == "cost":
        cost()
    else:
        slip(int(sys.argv[2]) if len(sys.argv) > 2 else 400)
