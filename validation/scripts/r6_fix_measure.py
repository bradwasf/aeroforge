# ruff: noqa: RUF002, RUF003
"""Round-6 fixes (report §22): gate margins, slip rates, cost and the exact-work budget.

* ``gate``: the spectral gate on the ESKF's ``Q_d`` with the round-6 code (zero rows removed,
  ``r̂`` from the scaled ``atol``), on the round-6 verifier's inputs
  (:func:`r6_eskf_gate.cases`: 200 random states each, Van Loan and first order). Reports the
  margin ``(λ̂ + r̂)/W`` (the gate opens iff ≤ 1), the number of exact ``LDLᵀ`` runs
  (``_exact_psd`` counted) and the ``spectral_test`` statuses of the public check.
  → ``r6_fix_gate_results.json``.
* ``slip``: the round-5 verifier's harness (F1–F3 and the implementer's three families, via
  :mod:`r5_slip_rates`) and the round-6 verifier's n > 8 generators G1–G4 (:mod:`r6_slip`,
  its generators, classifier and monotonicity checks; its in-memory "every k" variant is the
  library itself since round 6, so that one line is replaced when loading it).
  → ``r6_fix_slip_results.json``.
* ``cost``: rounds 4 (``00c3f86``) and 5 (``253ea5a``), loaded from git, against the working
  tree: the decision on Van Loan and first-order ``Q_d`` (100 each, tactical Δt = 0.01 and
  VRW-only Δt = 1) and a full ESKF step with each discretisation. Random order per round, min
  of 9, 8 rounds; ratios only (shared, loaded host). → ``r6_fix_cost_results.json``.
* ``budget``: wall time and ``spectral_test`` status of one public call on the worst inputs
  of the round-6 verifier's kind (dense, full mantissas, independent exponents, shifted to
  ``λ_min ≈ 0``, ``atol = 0``, feasible, so the exact test runs to completion), at the largest
  exponent spread the budget allows for each ``n``, plus the verifier's n = 30 and n = 45
  cases. → ``r6_fix_budget_results.json``.

* ``calib``: seconds per budget unit of the exact test (:func:`calib`).
  → ``r6_fix_calib_results.json``.

Run: ``uv run python validation/scripts/r6_fix_measure.py gate|slip|cost|budget|calib
[per_family]``.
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

from aeroforge.estimation import _linalg as la  # noqa: E402

ROUND4, ROUND5 = "00c3f86", "253ea5a"


def _write(name: str, res: dict) -> None:
    (HERE / name).write_text(json.dumps(res, indent=1) + "\n")


# --- gate ---------------------------------------------------------------------------------


def _margin(a, atol):
    """The gate margins ``(λ̂ + r̂)/W`` as :func:`aeroforge.estimation._linalg._spectral_test`
    forms them: on ``S`` and on ``S`` without its exactly zero rows. The gate opens iff both
    are ≤ 1, so the effective margin is the larger. Returns ``(effective, reduced, zeros)``."""
    n = a.shape[0]
    keep = ~np.all(a + a.T == 0.0, axis=1)
    idx = np.flatnonzero(keep)
    j = -int(np.frexp(float(np.max(np.abs(a))))[1])
    an = np.ldexp(a, j)
    sn = 0.5 * (an + an.T)
    w = la._SPECTRAL_GATE * n * la.UNIT_ROUNDOFF * float(np.linalg.norm(sn))
    at = np.ldexp(atol, j)
    rhat = float(np.max(np.sum(0.5 * at + 0.5 * at.T, axis=1)))
    full = (float(np.linalg.eigvalsh(sn)[0]) + rhat) / w
    red = (float(np.linalg.eigvalsh(sn[np.ix_(idx, idx)])[0]) + rhat) / w
    return max(full, red), red, n - idx.size


def gate() -> None:
    from aeroforge.estimation import first_order_bounded, van_loan_bounded
    from r4_cost import TACTICAL, VRW_ONLY
    from r6_eskf_gate import cases

    calls: list[int] = []
    orig = la._exact_psd

    def counted(rows):
        calls.append(len(rows))
        return orig(rows)

    res: dict = {}
    for name, noise, dt, disc in (
        ("tactical_vanloan_dt0.01", TACTICAL, 0.01, van_loan_bounded),
        ("vrw_only_vanloan_dt1", VRW_ONLY, 1.0, van_loan_bounded),
        ("tactical_firstorder_dt0.01", TACTICAL, 0.01, first_order_bounded),
        ("vrw_only_firstorder_dt1", VRW_ONLY, 1.0, first_order_bounded),
        ("vrw_only_firstorder_dt0.01", VRW_ONLY, 0.01, first_order_bounded),
    ):
        cs = cases(noise, dt, disc)
        ms = [_margin(a, t) for a, t in cs]
        calls.clear()
        status: dict = {}
        decisions: dict = {}
        la._exact_psd = counted
        try:
            for a, t in cs:
                info = la.check_noise_covariance(a, 15, "Q_d", atol=t)[1]
                status[info.spectral_test] = status.get(info.spectral_test, 0) + 1
                decisions[info.decision] = decisions.get(info.decision, 0) + 1
        finally:
            la._exact_psd = orig
        res[name] = {
            "count": len(cs),
            "min_margin": min(m for m, _, _ in ms),
            "median_margin": float(np.median([m for m, _, _ in ms])),
            "min_margin_reduced_matrix": min(r for _, r, _ in ms),
            "gate_opened": sum(m <= 1.0 for m, _, _ in ms),
            "zero_rows_removed": sorted({z for _, _, z in ms}),
            "exact_ldlt_runs": len(calls),
            "spectral_test": status,
            "decisions": decisions,
        }
        print(name, json.dumps(res[name]), flush=True)
    _write("r6_fix_gate_results.json", res)


# --- slip ---------------------------------------------------------------------------------


def _load_r6_slip():
    src = (HERE / "r6_slip.py").read_text()
    line = "EVERY_K = every_k_test_vectors()"
    assert src.count(line) == 1
    src = src.replace(line, "EVERY_K = _ROUND5_TV  # round 6: every k is the library itself")
    spec = importlib.util.spec_from_loader("r6_slip_now", loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__file__ = str(HERE / "r6_slip.py")
    sys.modules[spec.name] = mod
    exec(compile(src, "r6_slip.py (EVERY_K line replaced)", "exec"), mod.__dict__)
    return mod


def slip(per: int) -> None:
    import r5_slip_rates as r5

    t0 = time.perf_counter()
    res: dict = {"per_family": per}
    for name, gen in (
        ("F1_offdiag", r5.f1_offdiag),
        ("F2_large_n", r5.f2_large_n),
        ("F3_cluster", r5.f3_cluster),
    ):
        res[name] = r5.tally(r5.run_new(name, gen, per))
        print(name, json.dumps({k: v for k, v in res[name].items() if k != "by_class"}), flush=True)
    res["implementer_families"] = r5.run_theirs()
    r6 = _load_r6_slip()
    for name, gen in r6.GENS.items():
        rows = r6.run(name, gen, per)
        res[name] = {
            "summary": r6.summarise(rows, "verdict"),
            "monotone_violations": sum(r["mono_bad"] for r in rows),
            "monotone_checks": 3 * len(rows),
        }
        print(name, json.dumps(res[name]), flush=True)
    res["runtime_s"] = time.perf_counter() - t0
    _write("r6_fix_slip_results.json", res)


# --- cost ---------------------------------------------------------------------------------


def _from_git(rev: str):
    src = subprocess.run(
        ["git", "show", f"{rev}:python/aeroforge/estimation/_linalg.py"],
        cwd=HERE.parents[1],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    spec = importlib.util.spec_from_loader(f"r6_fix_linalg_{rev}", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(src, f"{rev}:_linalg.py", "exec"), mod.__dict__)
    return mod


def cost() -> None:
    from aeroforge.estimation import (
        GnssInsEskf,
        NavState,
        first_order_bounded,
        van_loan_bounded,
    )
    from aeroforge.estimation.quaternion import quat_from_euler
    from r4_cost import TACTICAL, VRW_ONLY
    from r6_eskf_gate import cases

    reps, rounds = 9, 8

    def five(fn):  # rounds 4–5 return 4 values; the round-6 caller expects 5
        return lambda a, t, name: (*fn(a, t, name), "closed")

    variants = {
        "r4": five(_from_git(ROUND4)._declared_decide),
        "r5": five(_from_git(ROUND5)._declared_decide),
        "r6": la._declared_decide,
    }
    orig = la._declared_decide
    sets = {
        "vanloan_tactical": cases(TACTICAL, 0.01, van_loan_bounded, count=100),
        "vanloan_vrw": cases(VRW_ONLY, 1.0, van_loan_bounded, count=100),
        "firstorder_tactical": cases(TACTICAL, 0.01, first_order_bounded, count=100),
        "firstorder_vrw": cases(VRW_ONLY, 1.0, first_order_bounded, count=100),
    }
    for cs in sets.values():  # same decision on every input
        for a, t in cs:
            ds = {v: fn(a, t, "Q_d")[3] for v, fn in variants.items()}
            assert len(set(ds.values())) == 1, ds

    def t_decide(cs, fn):
        best = np.inf
        for _ in range(reps):
            t0 = time.perf_counter()
            for a, t in cs:
                fn(a, t, "Q_d")
            best = min(best, time.perf_counter() - t0)
        return best / len(cs) * 1e3

    def t_eskf(fn, disc, steps=100):
        la._declared_decide = fn
        try:
            best = np.inf
            gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
            for _ in range(reps):
                s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
                f = GnssInsEskf(s, np.eye(15) * 1e-2, TACTICAL, discretization=disc)
                t0 = time.perf_counter()
                for _ in range(steps):
                    f.propagate(gy, ac, gy, ac, 0.01)
                best = min(best, time.perf_counter() - t0)
            return best / steps * 1e3
        finally:
            la._declared_decide = orig

    keys = [*sets, "eskf_step_vanloan", "eskf_step_firstorder"]
    jobs = [(k, v) for k in keys for v in variants]
    rng = np.random.default_rng(zlib.crc32(b"r6-fix-cost"))
    rows = []
    for r in range(rounds):
        row = {"round": r, "load": os.getloadavg()[0]}
        for i in rng.permutation(len(jobs)):
            key, v = jobs[i]
            fn = variants[v]
            if key == "eskf_step_vanloan":
                row[f"{key}/{v}"] = t_eskf(fn, "van_loan")
            elif key == "eskf_step_firstorder":
                row[f"{key}/{v}"] = t_eskf(fn, "first_order")
            else:
                row[f"{key}/{v}"] = t_decide(sets[key], fn)
        rows.append(row)
        print(json.dumps(row), flush=True)
    summ = {}
    for key in keys:
        summ[key] = {"ms_min": {v: min(x[f"{key}/{v}"] for x in rows) for v in variants}}
        for base in ("r4", "r5"):
            ratio = [x[f"{key}/r6"] / x[f"{key}/{base}"] for x in rows]
            summ[key][f"r6_over_{base}"] = {
                "median": float(np.median(ratio)),
                "min": min(ratio),
                "max": max(ratio),
            }
    res = {
        "rounds": rows,
        "summary": summ,
        "load_range": [min(x["load"] for x in rows), max(x["load"] for x in rows)],
    }
    _write("r6_fix_cost_results.json", res)
    print(json.dumps(summ, indent=1))


# --- budget -------------------------------------------------------------------------------


def _wide_singular_psd(rng, n, spread):
    """The round-6 verifier's worst case (``_wide_singular_psd`` of its tests) with exponents
    over ``2^±spread``."""
    e = rng.uniform(-spread, spread, (n, n)) - (8 if spread >= 1000 else 0)
    m = rng.uniform(0.5, 1, (n, n)) * rng.choice([-1, 1], (n, n)) * 2.0 ** np.round(e)
    m = np.triu(m, 1) + np.triu(m, 1).T
    return m - float(np.linalg.eigvalsh(m)[0]) * np.eye(n)


def _one(m):
    t0 = time.perf_counter()
    try:
        info = la.check_noise_covariance(m, m.shape[0], "M", atol=np.zeros(m.shape))[1]
        out = (info.decision, info.spectral_test)
    except la.CovarianceError:
        out = ("rejected", "-")
    return time.perf_counter() - t0, out


def budget() -> None:
    res: dict = {"budget_units": la._EXACT_BUDGET, "rows": []}
    for n in (10, 20, 30, 40, 60, 80):
        allowed = la._bits_allowed(n)
        # spread so that the bit spread of sym(M) (≈ 2·spread + 53 + log terms) is just inside
        spread = max(0, (allowed - 53 - 2 * (2 * n).bit_length() - 8) // 2)
        spread = min(spread, 1000)  # the binary64 range (with room for λ̂ and the shift)
        rng = np.random.default_rng(zlib.crc32(f"r6-fix-budget-{n}".encode()))
        times, outs, accepted = [], {}, 0
        for _ in range(20):  # until 3 accepted (the exact test then ran to completion)
            m = _wide_singular_psd(rng, n, spread)
            dt, out = _one(m)
            times.append(dt)
            outs[str(out)] = outs.get(str(out), 0) + 1
            accepted += out[0] != "rejected"
            if accepted == 3:
                break
        row = {
            "n": n,
            "bits_allowed": allowed,
            "spread": spread,
            "work_units_at_allowed": la._bareiss_work(n, allowed),
            "max_s": max(times),
            "outcomes": outs,
        }
        res["rows"].append(row)
        print(json.dumps(row), flush=True)
    for n in (30, 45):  # the verifier's test: its seed, the first accepted matrix
        rng = np.random.default_rng(zlib.crc32(b"r6-cost-worst"))
        tries = 0
        while tries < 40:
            tries += 1
            m = _wide_singular_psd(rng, n, 500)
            dt, out = _one(m)
            if out[0] != "rejected":
                break
        row = {"verifier_case_n": n, "spread": 500, "tries": tries, "s": dt, "outcome": list(out)}
        res["rows"].append(row)
        print(json.dumps(row), flush=True)
    _write("r6_fix_budget_results.json", res)


# --- calib --------------------------------------------------------------------------------


def calib() -> None:
    """Seconds per :func:`aeroforge.estimation._linalg._bareiss_work` unit: ``_exact_psd`` on
    dense integer matrices whose off-diagonal entries are 53-bit mantissas at independent
    offsets over ``B − 53`` bits, with a dominant diagonal (PSD, so the elimination runs to
    the end)."""
    rng = np.random.default_rng(zlib.crc32(b"r6-fix-calib"))
    res: dict = {"rows": []}
    for n, bits in (
        (10, 2150),
        (20, 2150),
        (25, 1500),
        (30, 1055),
        (40, 500),
        (45, 1055),
        (60, 200),
        (100, 60),
    ):
        span = max(bits - 53, 0)
        z = [[0] * n for _ in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                v = int(rng.integers(2**52, 2**53)) << int(rng.integers(0, span + 1))
                z[i][j] = z[j][i] = v if rng.random() < 0.5 else -v
            z[i][i] = 1 << (bits + n.bit_length() + 1)
        t0 = time.perf_counter()
        assert la._exact_psd(z)
        dt = time.perf_counter() - t0
        units = la._bareiss_work(n, bits)
        row = {"n": n, "bits": bits, "s": dt, "units": units, "s_per_unit": dt / units}
        res["rows"].append(row)
        print(json.dumps(row), flush=True)
    _write("r6_fix_calib_results.json", res)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "gate"
    if mode == "slip":
        slip(int(sys.argv[2]) if len(sys.argv) > 2 else 400)
    elif mode == "cost":
        cost()
    elif mode == "budget":
        budget()
    elif mode == "calib":
        calib()
    else:
        gate()
