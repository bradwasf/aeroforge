"""Wall/CPU time of the exact-path budget fallback (R5-D5; report §19).

Usage (from the repository root; CPU-heavy, run through the CPU-slot wrapper)::

    uv run python validation/scripts/control_fallback_timing.py [--real [--budget S]]

Default: ``EXACT_TIME_BUDGET = 0`` (the budget is exhausted at the first check), so every call
measures the floating-point fallback alone -- ``loop_margins`` (crossings, stability, Ms, Mt,
disk) and ``disk_margin`` -- over the round-5 verifier's families
(``tests/control_r5_families.py``, 15 seeds each), dense ``n = 20`` realisations with
entries ``2^+-e`` (the verifier's ``_dense_spread``, ``e`` up to 300) and the two R5
reproducers. ``--real`` instead runs dense ``n = 20`` cases (``e = 200 ... 1000``, also
without the hidden block) with a real budget (default 20 s, or ``--budget S``), so that a
deadline that expires in the middle of the exact work is measured: total = exact work up to
the deadline + the overshoot to the next budget check + the floating-point fallback.

Prints one line per case with the largest times last; no output file is written.
"""

from __future__ import annotations

import argparse
import sys
import time
import warnings
from pathlib import Path

import control as ct
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import control_r5_families as F  # noqa: E402

from aeroforge.control import exact as ex  # noqa: E402
from aeroforge.control import frequency as fr  # noqa: E402
from aeroforge.control import lti  # noqa: E402


def dense_spread(e: int = 300, n: int = 20, seed: int = 1, hidden: bool = True
                 ) -> ct.StateSpace:
    rng = np.random.default_rng(seed)
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-e, e + 1, (n, n))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-e, e + 1, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-e, e + 1, (1, n))
    if hidden:
        A[:10, 10:] = 0.0
        B[10:, 0] = 0.0
    return ct.ss(A, B, C, 0.0)


def timed(fn, L):
    fr._SS_CACHE.clear()
    fr._TF_CACHE.clear()
    w0, c0 = time.perf_counter(), time.process_time()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = fn(L)
    return time.perf_counter() - w0, time.process_time() - c0, res


def cases(real: bool):
    if real:
        for e, seed, hidden in ((300, 1, True), (300, 2, True), (200, 1, True),
                                (500, 1, True), (1000, 1, True), (300, 1, False),
                                (1000, 1, False), (600, 1, True), (600, 3, True),
                                (700, 1, True), (700, 3, True)):
            yield (f"dense_spread(e={e}, seed={seed}, hidden={hidden})",
                   dense_spread(e, 20, seed, hidden))
        return
    for fam, make in F.FAMILIES.items():
        for k in range(15):
            yield f"{fam}-{6200000 + k}", make(6200000 + k)[0]
    for e in (60, 150, 300):
        for seed in range(1, 6):
            yield f"dense_spread(e={e}, seed={seed})", dense_spread(e, 20, seed)
    yield "balance_uf-6400119 (R5-D6)", F.balance_uf(6400119)[0]
    yield "balance_edge-6110180 (R5-D3)", F.balance_edge(6110180)[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="real budget on the dense cases")
    ap.add_argument("--budget", type=float, default=None, help="budget (s) with --real")
    args = ap.parse_args()
    if not args.real:
        ex.EXACT_TIME_BUDGET = 0.0
    elif args.budget is not None:
        ex.EXACT_TIME_BUDGET = args.budget
    print(f"EXACT_TIME_BUDGET = {ex.EXACT_TIME_BUDGET:g} s", flush=True)
    rows = []
    for name, L in cases(args.real):
        wm, cm, m = timed(lti.loop_margins, L)
        wd, cd, _ = timed(lti.disk_margin, L)
        rows.append((wm, cm, wd, cd, name, m.method, len(m.flags)))
        print(f"{name:40s} loop_margins {wm:7.3f} s wall {cm:7.3f} s cpu  "
              f"disk_margin {wd:7.3f} s wall  method={m.method} flags={len(m.flags)}",
              flush=True)
    rows.sort()
    print("\nlargest loop_margins wall times:")
    for wm, cm, _wd, _cd, name, method, _nf in rows[-5:]:
        print(f"  {wm:7.3f} s wall  {cm:7.3f} s cpu  {name} ({method})")
    print(f"cases: {len(rows)}; max loop_margins wall {max(r[0] for r in rows):.3f} s, "
          f"max disk_margin wall {max(r[2] for r in rows):.3f} s")


if __name__ == "__main__":
    main()
