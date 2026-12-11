# ruff: noqa: RUF002
"""Round-4 fix (report §18): slip rate of the declared verdict, round 3 vs round 4.

A *slip* is a matrix that is exactly certified to be farther than ``atol`` from every PSD
matrix but is accepted (as ``not_excluded``). Matrices are classified **independently of the
library** by the verifier's searches in ``r4_declared_verdict.py`` (a Gram witness within
``atol``, or a PSD ``Z = VVᵀ`` with ``⟨M, Z⟩ + ⟨atol, |Z|⟩ < 0``, both checked in exact
rationals); "undecided" means neither search succeeded.

Both verdicts run on the same matrices: round 3 is the library at ``4087c60`` (its
``_linalg.py`` loaded from git), round 4 the working tree.

Families:

* ``verifier``: the verifier's 800-matrix family of §17.3 (4c), reproduced with the same seed
  and the same sequence of random draws (587 certified infeasible).
* ``positive_diagonal``: the same construction, but only matrices with ``Mᵢᵢ > atolᵢᵢ`` for
  every ``i`` are kept, so no certificate can come from a single variance (``eᵢ``) and the
  infeasibility is spread over several components. 93 % of the verifier family's infeasible
  matrices have a negative variance, which favours the 2×2 test.
* ``spectral_gray``: the verifier's spectral family of §17.3 (4d; scalar ``atol = a``) restricted
  to the gray zone between ``λ_min(S) ≥ −a`` and ``λ_min(S) < −n·a`` (both decided exactly).

Run: ``uv run python validation/scripts/r4_fix_slip_rate.py`` (writes
``r4_fix_slip_rate_results.json`` next to this file; about 10 minutes).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
from aeroforge.estimation import CovarianceError, check_noise_covariance

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "r4_fix_slip_rate_results.json"
sys.path.insert(0, str(HERE))
import r4_declared_verdict as V  # noqa: E402  (the verifier's exact classifiers)

ROUND3_COMMIT = "4087c60"


def load_round3():
    """The round-3 ``_linalg`` module, from git (no working-tree change)."""
    src = subprocess.run(
        ["git", "show", f"{ROUND3_COMMIT}:python/aeroforge/estimation/_linalg.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    spec = importlib.util.spec_from_loader("aeroforge_linalg_round3", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve annotations through sys.modules
    exec(compile(src, f"{ROUND3_COMMIT}:_linalg.py", "exec"), mod.__dict__)
    return mod


R3 = load_round3()


def verdict_r4(m, atol):
    try:
        return check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except CovarianceError:
        return "rejected"


def verdict_r3(m, atol):
    try:
        return R3.check_noise_covariance(m, m.shape[0], "M", atol=atol)[1].decision
    except R3.CovarianceError:
        return "rejected"


def classify(m, atol, rng):
    if V.find_feasibility(m, atol, rng) is not None:
        return "feasible"
    if V.find_infeasibility(m, atol, rng) is not None:
        return "infeasible"
    return "undecided"


def tally(cases):
    """cases: (kind, cls, m, atol) → per class, the decisions of both rounds."""
    tab = {}
    for kind, cls, m, atol in cases:
        for rnd, fn in (("round3", verdict_r3), ("round4", verdict_r4)):
            key = f"{rnd}/{kind}/{cls}"
            tab.setdefault(key, {"rejected": 0, "within_atol": 0, "not_excluded": 0})
            tab[key][fn(m, atol)] += 1
    summ = {}
    for rnd in ("round3", "round4"):
        inf = [v for k, v in tab.items() if k.startswith(rnd) and k.endswith("/infeasible")]
        feas = [v for k, v in tab.items() if k.startswith(rnd) and k.endswith("/feasible")]
        n_inf = sum(sum(v.values()) for v in inf)
        slips = sum(v["within_atol"] + v["not_excluded"] for v in inf)
        summ[rnd] = {
            "certified_infeasible": n_inf,
            "slips": slips,
            "slip_rate": slips / n_inf if n_inf else None,
            "slips_labelled_within_atol": sum(v["within_atol"] for v in inf),
            "certified_feasible": sum(sum(v.values()) for v in feas),
            "feasible_rejected": sum(v["rejected"] for v in feas),
        }
    neg = sum(bool(np.any(np.diag(m) < 0)) for _, c, m, _ in cases if c == "infeasible")
    summ["infeasible_with_a_negative_variance"] = neg
    return {"by_class": tab, "summary": summ}


def verifier_family():
    """Exactly the loop of r4_declared_verdict.main (same seed, same order of draws)."""
    rng = np.random.default_rng(2026_47)
    out = []
    for kind in ("scalar", "entrywise"):
        for _ in range(400):
            m, atol, _c = V.family(rng, kind)
            out.append((kind, classify(m, atol, rng), m, atol))
    return out


def positive_diagonal_family(per_kind=300, seed=2026_48):
    rng = np.random.default_rng(seed)
    out = []
    for kind in ("scalar", "entrywise"):
        k = 0
        while k < per_kind:
            m, atol, _c = V.family(rng, kind)
            if not np.all(np.diag(m) > np.diag(atol)):
                continue
            k += 1
            out.append((kind, classify(m, atol, rng), m, atol))
    return out


def exact_psd_shift(m, shift):
    s = [[(Fraction(m[i, j]) + Fraction(m[j, i])) / 2 for j in range(len(m))] for i in range(len(m))]
    return V.exact_psd(
        [[s[i][j] + (shift if i == j else 0) for j in range(len(m))] for i in range(len(m))]
    )


def spectral_gray_family(seed=2026_45, count=800):
    """The verifier's tests/verify_estimation_r4_noise_cov.py::_spectral_cases, gray zone only."""
    rng = np.random.default_rng(seed)
    rng_cls = np.random.default_rng(seed + 1)
    out = []
    for _ in range(count):
        n = int(rng.integers(2, 7))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-2, 1, n)
        a = 10.0 ** rng.uniform(-3, -1)
        lam[0] = -a * rng.uniform(0.2, 2.0 * n)
        m = (q * lam) @ q.T
        near = exact_psd_shift(m, Fraction(a))
        far = not exact_psd_shift(m, n * Fraction(a))
        if near or far:
            continue
        atol = np.full((n, n), a)
        out.append(("scalar", classify(m, atol, rng_cls), m, atol))
    return out


def main():
    t0 = time.perf_counter()
    res = {"round3_commit": ROUND3_COMMIT}
    for name, gen in (
        ("verifier", verifier_family),
        ("positive_diagonal", positive_diagonal_family),
        ("spectral_gray", spectral_gray_family),
    ):
        res[name] = tally(gen())
        print(name, json.dumps(res[name]["summary"]), flush=True)
    res["runtime_s"] = time.perf_counter() - t0
    OUT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
