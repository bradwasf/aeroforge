# ruff: noqa: RUF002
"""Re-check of D5 (innovation gate) on the PR's GNSS/INS Monte Carlo scenario, new seed.

Expectations (fixed before the first run)
-----------------------------------------
For a consistent filter each NIS of an m-dimensional update is χ²(m), and successive
innovations (also sequential position/velocity updates at one epoch) are independent. Hence for
any level ``a`` the number of measurements with NIS above ``χ²_{1−a}(m)`` is Binomial(n, a).
The gate at p = 0.9999 rejects exactly those above ``χ²_{0.9999}(m)``; its count is the
``a = 1e-4`` count. Because ``a = 1e-4`` gives only ≈ 4.5 expected events in n ≈ 45 000, the
tail is also tested at ``a = 1e-2`` and ``1e-3`` (≈ 450 and 45 expected events), which tests
the same χ² tail with far more power.

Acceptance: each of the three counts inside its two-sided Binomial interval at confidence
1 − 0.01/3 (Bonferroni, family-wise false alarm ≤ 1 %); the number of ``innovation_gate``
rejections must equal the ``a = 1e-4`` count exactly (consistency of the log), and no
``outside_history`` drops. N = 50 runs, seed 777, scenario identical to
tests/test_estimation_ins.py::_scenario (constants copied).
The NIS of a gated measurement is the one in its MeasurementRejection record (computed against
the same prior as an applied one).
"""

from __future__ import annotations

import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pytest
from aeroforge.estimation import (
    GnssInsEskf,
    GnssModel,
    ImuModel,
    InsNoise,
    gnss_events,
    manoeuvring_turn,
    run_gnss_ins,
    run_rng,
)
from aeroforge.estimation.gnss_ins import truth_state
from aeroforge.estimation.sensors import ILLUSTRATIVE_ACCEL, ILLUSTRATIVE_GYRO
from scipy import stats

DT = 0.01
GNSS = GnssModel(
    (1.5, 1.5, 3.0), (0.1, 0.1, 0.2), rate_hz=5.0, latency=0.1, outages=((40.0, 70.0),)
)
SIG0 = np.r_[
    [3.0] * 3,
    [0.5] * 3,
    np.deg2rad([1.0, 1.0, 3.0]),
    [ILLUSTRATIVE_GYRO.bias_initial_sigma] * 3,
    [ILLUSTRATIVE_ACCEL.bias_initial_sigma] * 3,
]
P0 = np.diag(SIG0**2)
NOISE = InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)
SEED, N_RUNS = 777, 50
LEVELS = (1e-2, 1e-3, 1e-4)


def one_run(j: int):
    rng = run_rng(SEED, j)
    t = np.arange(0.0, 120.0 + DT / 2, DT)
    tr = manoeuvring_turn().sample(t)
    imu = ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, DT, rng)
    events = gnss_events(GNSS.measure(t, tr.p, tr.v, rng), GNSS)
    dx0 = rng.standard_normal(15) * SIG0
    filt = GnssInsEskf(truth_state(tr, imu, 0).inject(-dx0), P0, NOISE)
    r = run_gnss_ins(filt, tr, imu, events)
    applied = [(dof, v) for (_t, dof, v) in r.nis]
    gated = [(x.dof, x.nis) for x in r.rejections if x.reason == "innovation_gate"]
    other = [x.reason for x in r.rejections if x.reason != "innovation_gate"]
    return applied, gated, other


@pytest.mark.slow
def test_gate_false_rejection_rate_and_nis_tail_are_binomially_consistent():
    with ProcessPoolExecutor(max_workers=8, mp_context=mp.get_context("spawn")) as ex:
        runs = list(ex.map(one_run, range(N_RUNS)))
    allm = [x for a, g, _ in runs for x in a + g]
    n = len(allm)
    dof = np.array([d for d, _ in allm])
    nis = np.array([v for _, v in allm])
    n_gated = sum(len(g) for _, g, _ in runs)
    assert all(not o for _, _, o in runs)
    per = 1.0 - 0.01 / len(LEVELS)
    counts = {}
    ok = True
    for a in LEVELS:
        c = int(np.sum(nis > stats.chi2.ppf(1.0 - a, dof)))
        lo, hi = stats.binom.ppf((1 - per) / 2, n, a), stats.binom.isf((1 - per) / 2, n, a)
        ci = stats.binomtest(c, n).proportion_ci(0.95, method="exact")
        counts[a] = c
        ok &= lo <= c <= hi
        print(
            f"\na={a:g}: {c} of {n} above χ²_(1-a) (expected {n * a:.1f}, accept [{lo:.0f}, "
            f"{hi:.0f}]); rate {c / n:.2e}, 95 % CP [{ci.low:.2e}, {ci.high:.2e}]"
        )
    print(f"gated {n_gated}; dof mix {np.bincount(dof)}")
    assert n_gated == counts[1e-4]
    assert ok
