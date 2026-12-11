# ruff: noqa: RUF002
"""Round-6 re-check (report §21, item 5): cost of the "every k" variant (``r6_slip.EVERY_K``)
against the adopted ``k ∈ {2, 4, 8, n−1}`` on the ESKF's Van Loan ``Q_d``. Same method as
``r6_cost.py``: random order per round, min of 9, 8 rounds, ratios only.

Run: ``uv run python validation/scripts/r6_everyk_cost.py`` → ``r6_everyk_cost_results.json``.
"""

from __future__ import annotations

import json
import os
import sys
import time
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from aeroforge.estimation import _linalg as la  # noqa: E402
from aeroforge.estimation import van_loan_bounded  # noqa: E402
from r4_cost import TACTICAL, VRW_ONLY  # noqa: E402
from r6_eskf_gate import cases  # noqa: E402
from r6_slip import _ROUND5_TV, EVERY_K  # noqa: E402

OUT = HERE / "r6_everyk_cost_results.json"


def main():
    sets = {
        "tactical": cases(TACTICAL, 0.01, van_loan_bounded, count=100),
        "vrw_only": cases(VRW_ONLY, 1.0, van_loan_bounded, count=100),
    }
    tvs = {"adopted": _ROUND5_TV, "every_k": EVERY_K}

    def t(cs, tv):
        la._test_vectors = tv
        try:
            best = np.inf
            for _ in range(9):
                t0 = time.perf_counter()
                for a, atol in cs:
                    la._declared_decide(a, atol, "Q_d")
                best = min(best, time.perf_counter() - t0)
            return best / len(cs) * 1e3
        finally:
            la._test_vectors = _ROUND5_TV

    jobs = [(k, v) for k in sets for v in tvs]
    rng = np.random.default_rng(zlib.crc32(b"r6-everyk-cost"))
    rows = []
    for r in range(8):
        row = {"round": r, "load": os.getloadavg()[0]}
        for i in rng.permutation(len(jobs)):
            k, v = jobs[i]
            row[f"{k}/{v}"] = t(sets[k], tvs[v])
        rows.append(row)
        print(json.dumps(row), flush=True)
    summ = {}
    for k in sets:
        ratio = [x[f"{k}/every_k"] / x[f"{k}/adopted"] for x in rows]
        summ[k] = {
            "ratio_median": float(np.median(ratio)),
            "ratio_min": min(ratio),
            "ratio_max": max(ratio),
        }
    OUT.write_text(json.dumps({"summary": summ, "rounds": rows}, indent=1) + "\n")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
