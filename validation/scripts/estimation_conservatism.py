# ruff: noqa: RUF002, RUF003
"""Investigation of the GNSS/INS ANEES shortfall reported in validation/reports/estimation.md.

Reproduces the PR's Monte Carlo scenario (tests/test_estimation_ins.py::_scenario, copied here
verbatim in behaviour) and records, per run and per epoch,

* the full 15-state NEES,
* the marginal block NEES ``e_bᵀ P_bb⁻¹ e_b`` for each 3-state block (χ²(3) if consistent),

then reports statistics whose sampling error is computed from *independent runs only* (each
run's time-average is one i.i.d. sample), so that the strong time-correlation of NEES within a
run does not have to be modelled.

Usage::

    uv run python validation/scripts/estimation_conservatism.py VARIANT N_RUNS SEED

VARIANT is one of
  baseline      – the PR scenario unchanged
  no_white      – truth IMU white noise (ARW, VRW) switched off, filter unchanged. For a
                  linear filter the expected NEES is affine and non-decreasing in the true
                  noise covariance, and the trapezoidal averaging removes at most half of the
                  per-step white-noise variance (none of its low-frequency power), so
                  |ΔANEES(trapezoid)| ≤ ½ |ΔANEES(no_white)|.
  no_bias_rw    – truth bias random walk switched off, filter unchanged (sensitivity).
  small_init    – initial attitude/bias σ reduced 10x in both the truth draw and P0
                  (initial-covariance / weak-observability hypothesis).
Output: one JSON line on stdout.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from aeroforge.estimation import (
    GnssInsEskf,
    GnssModel,
    ImuModel,
    InsNoise,
    gnss_events,
    manoeuvring_turn,
    run_rng,
)
from aeroforge.estimation._linalg import mahalanobis_sq
from aeroforge.estimation.gnss_ins import truth_state
from aeroforge.estimation.sensors import ILLUSTRATIVE_ACCEL, ILLUSTRATIVE_GYRO

DT = 0.01
T_END = 120.0
GNSS = GnssModel(
    (1.5, 1.5, 3.0), (0.1, 0.1, 0.2), rate_hz=5.0, latency=0.1, outages=((40.0, 70.0),)
)
BLOCKS = {
    "p": slice(0, 3),
    "v": slice(3, 6),
    "th": slice(6, 9),
    "bg": slice(9, 12),
    "ba": slice(12, 15),
}


def _sig0(variant: str) -> np.ndarray:
    s = np.r_[
        [3.0] * 3,
        [0.5] * 3,
        np.deg2rad([1.0, 1.0, 3.0]),
        [ILLUSTRATIVE_GYRO.bias_initial_sigma] * 3,
        [ILLUSTRATIVE_ACCEL.bias_initial_sigma] * 3,
    ]
    if variant == "small_init":
        s[6:] *= 0.1
    return s


def _one(args: tuple[str, int, int]) -> dict:
    variant, seed, j = args
    rng = run_rng(seed, j)
    sig0 = _sig0(variant)
    t = np.arange(0.0, T_END + DT / 2, DT)
    tr = manoeuvring_turn().sample(t)
    from dataclasses import replace

    gyro_p, accel_p = ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL
    if variant == "small_init":
        gyro_p = replace(gyro_p, bias_initial_sigma=gyro_p.bias_initial_sigma * 0.1)
        accel_p = replace(accel_p, bias_initial_sigma=accel_p.bias_initial_sigma * 0.1)
    elif variant == "no_white":
        gyro_p = replace(gyro_p, white_noise_density=0.0)
        accel_p = replace(accel_p, white_noise_density=0.0)
    elif variant == "no_bias_rw":
        gyro_p = replace(gyro_p, bias_random_walk=0.0)
        accel_p = replace(accel_p, bias_random_walk=0.0)
    elif variant != "baseline":
        raise ValueError(variant)
    imu = ImuModel(gyro_p, accel_p).simulate(tr.omega_b, tr.f_b, DT, rng)
    noise = InsNoise.from_sensor_params(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL)
    events = gnss_events(GNSS.measure(t, tr.p, tr.v, rng), GNSS)
    dx0 = rng.standard_normal(15) * sig0
    filt = GnssInsEskf(truth_state(tr, imu, 0).inject(-dx0), np.diag(sig0**2), noise)

    from aeroforge.estimation.gnss_ins import run_gnss_ins

    # Re-run while also recording block NEES: run_gnss_ins only returns full NEES, so wrap the
    # filter's error() to capture P at each record.
    recorded: list[tuple[np.ndarray, np.ndarray]] = []
    orig_error = filt.error

    def error_and_capture(truth):  # type: ignore[no-untyped-def]
        e = orig_error(truth)
        recorded.append((e, filt.P.copy()))
        return e

    filt.error = error_and_capture  # type: ignore[method-assign]
    r = run_gnss_ins(filt, tr, imu, events)
    blk = {k: np.empty(len(recorded)) for k in BLOCKS}
    for i, (e, p) in enumerate(recorded):
        for k, sl in BLOCKS.items():
            blk[k][i] = mahalanobis_sq(e[sl], p[sl, sl])
    nis = np.array([x[2] for x in r.nis])
    nis_dof = int(sum(x[1] for x in r.nis))
    return {
        "nees": r.nees,
        "blocks": blk,
        "nis_sum": float(nis.sum()),
        "nis_dof": nis_dof,
    }


def main() -> None:
    variant, n_runs, seed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    with ProcessPoolExecutor(max_workers=12) as ex:
        res = list(ex.map(_one, [(variant, seed, j) for j in range(n_runs)]))
    ne = np.array([r["nees"] for r in res])  # (N, K)
    per_run_mean = ne.mean(axis=1)
    out: dict = {
        "variant": variant,
        "n_runs": n_runs,
        "seed": seed,
        "time_mean_anees": float(ne.mean()),
        "per_run_time_mean_se": float(per_run_mean.std(ddof=1) / np.sqrt(n_runs)),
        "nis_per_dof": float(sum(r["nis_sum"] for r in res) / sum(r["nis_dof"] for r in res)),
    }
    from scipy import stats

    lo, hi = stats.chi2.ppf([0.025, 0.975], 15 * n_runs) / n_runs
    avg = ne.mean(axis=0)
    out["frac_in_95_band"] = float(np.mean((avg >= lo) & (avg <= hi)))
    # Windows: aided pre-outage (5–40 s), outage (40–70 s), post-outage (75–120 s)
    t = np.arange(ne.shape[1]) * DT
    for name, (a, b) in {"pre": (5, 40), "outage": (40, 70), "post": (75, 120)}.items():
        m = (t >= a) & (t < b)
        prm = ne[:, m].mean(axis=1)
        out[f"anees_{name}"] = float(prm.mean())
        out[f"anees_{name}_se"] = float(prm.std(ddof=1) / np.sqrt(n_runs))
    for k in BLOCKS:
        b = np.array([r["blocks"][k] for r in res])
        prm = b.mean(axis=1)
        out[f"block_{k}"] = float(prm.mean())
        out[f"block_{k}_se"] = float(prm.std(ddof=1) / np.sqrt(n_runs))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
