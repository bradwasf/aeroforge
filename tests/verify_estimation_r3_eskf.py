# ruff: noqa: RUF002, RUF003
"""Round-3 re-check of ba3866f: the ESKF's Q_d through the declared path (report §15, item 2).

Expectations and tolerances were committed before these tests were run (report §15.1, 2c–2e).
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    GnssInsEskf,
    InsNoise,
    NavState,
    PositionMeasurement,
    check_noise_covariance,
    van_loan_bounded,
)
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

GY, AC = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
NOISE = InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0)


def _filter():
    s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
    return GnssInsEskf(s, np.eye(15) * 1e-2, NOISE, history=5.0)


def _snapshot(f):
    """Everything a failed step must leave untouched (arrays copied; last_process_noise by id)."""

    def nav(s):
        return tuple(np.array(getattr(s, k), copy=True) for k in ("p", "v", "q", "bg", "ba"))

    return {
        "state": nav(f.state),
        "P": f.P.copy(),
        "t": f.t,
        "epochs": [
            (
                e.t,
                nav(e.prior),
                e.p_prior.copy(),
                [id(m) for m in e.measurements],
                None if e.imu is None else tuple(np.array(v, copy=True) for v in e.imu),
            )
            for e in f._epochs
        ],
        "rejections": len(f.rejections),
        "dropped": f.dropped_measurements,
        "last_process_noise_id": id(f.last_process_noise),
    }


def _same(a, b, path="") -> list[str]:
    if isinstance(a, dict):
        return [d for k in a for d in _same(a[k], b[k], f"{path}.{k}")]
    if isinstance(a, (list, tuple)):
        if len(a) != len(b):
            return [f"{path}: length {len(a)} != {len(b)}"]
        return [
            d
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for d in _same(x, y, f"{path}[{i}]")
        ]
    if isinstance(a, np.ndarray):
        return [] if np.array_equal(a, b) else [f"{path}: array differs"]
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def _poison(filt, fail_on_call: int):
    """Patch the discretisation hook: on call ``fail_on_call`` return a Q_d that is indefinite
    far beyond its declared atol (variance −1 m² against atol ~1e-20)."""
    real = filt._disc
    calls = {"n": 0}

    def disc(f, qc, dt, g):
        calls["n"] += 1
        res = real(f, qc, dt, g)
        if calls["n"] == fail_on_call:
            qd = res.qd.copy()
            qd[0, 0] = -1.0
            return dataclasses.replace(res, qd=qd)
        return res

    filt._disc = disc
    return calls


def test_failed_qd_check_in_propagate_changes_nothing_and_surfaces():
    """2c, first part: propagate raises CovarianceError and commits nothing."""
    f = _filter()
    for _ in range(3):
        f.propagate(GY, AC, GY, AC, 0.01)
    before = _snapshot(f)
    _poison(f, 1)
    with pytest.raises(CovarianceError, match="ESKF discretised process noise Q_d"):
        f.propagate(GY, AC, GY, AC, 0.01)
    assert _same(before, _snapshot(f)) == []


@pytest.mark.parametrize(
    ("arw", "expected"),
    [
        # Python float: ``1e160**2`` raises OverflowError inside error_dynamics (pre-existing,
        # report §15 nit N2); a NumPy float gives inf and the strict rule rejects Qc.
        (1e160, OverflowError),
        (np.float64(1e160), CovarianceError),
    ],
)
@pytest.mark.parametrize("disc", ["van_loan", "first_order"])
def test_natural_qd_overflow_surfaces_without_state_change(arw, expected, disc):
    """2c: a density whose square overflows (σ = 1e160) must raise and change nothing.

    Pre-registered: "must also surface as an exception". The exception types were recorded
    after the first run (the first version expected CovarianceError/ValueError only)."""
    s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
    f = GnssInsEskf(s, np.eye(15) * 1e-2, InsNoise(arw, 1e-3), discretization=disc)
    before = _snapshot(f)
    with np.errstate(over="ignore"), pytest.raises(expected):
        f.propagate(GY, AC, GY, AC, 0.01)
    assert _same(before, _snapshot(f)) == []


def _replay_case():
    f = _filter()
    for _ in range(5):
        f.propagate(GY, AC, GY, AC, 0.01)
    t_valid = f._epochs[2].t
    meas = PositionMeasurement(f._epochs[2].prior.p + 0.01, np.eye(3) * 4.0)
    before = _snapshot(f)
    _poison(f, 2)  # the replay propagates epochs 2→3→4→5; its second step fails
    with pytest.raises(CovarianceError, match="ESKF discretised process noise Q_d"):
        f.update(meas, t_valid=t_valid)
    return before, _snapshot(f)


def test_failed_qd_check_during_replay_leaves_filter_state_unchanged():
    """2c, second part: the transactional replay keeps state, P, t and the whole history."""
    before, after = _replay_case()
    diffs = [d for d in _same(before, after) if "last_process_noise" not in d]
    assert diffs == []


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R3-D3: a failed delayed-measurement replay overwrites last_process_noise with a "
    "step of the aborted replay (update() docstring: 'if anything raises, the filter state and "
    "its history are left exactly as they were')",
)
def test_failed_replay_leaves_last_process_noise_unchanged():
    before, after = _replay_case()
    assert before["last_process_noise_id"] == after["last_process_noise_id"]


# --- 2d: the 60/300 measurement, re-implemented -----------------------------------------------
DTS = (0.0025, 0.01, 0.1, 1.0)


def _states(seed, n_cases=300):
    """Same state distribution as validation/scripts/eskf_qd_declared.py::_cases (re-implemented)."""
    rng = np.random.default_rng(seed)
    for k in range(n_cases):
        e = rng.uniform(-np.pi, np.pi, 3)
        e[1] /= 2.0
        s = NavState(
            p=rng.normal(size=3) * 1e3,
            v=rng.normal(size=3) * 50.0,
            q=quat_from_euler(*e),
            bg=rng.normal(size=3) * 1e-3,
            ba=rng.normal(size=3) * 1e-2,
        )
        gyro = rng.normal(size=3) * 0.5
        accel = rng.normal(size=3) * 3 + [0, 0, -9.8]
        yield s, gyro, accel, DTS[k % 4]


def _count(seed):
    noise = InsNoise(1e-3, 1e-4)  # VRW + ARW only, zero bias-noise densities
    strict_by_dt = dict.fromkeys(DTS, 0)
    declared_rej, worst, min_var = 0, 0.0, 0.0
    for s, gyro, accel, dt in _states(seed):
        f, g, qc = error_dynamics(s, gyro, accel, noise)
        r = van_loan_bounded(f, qc, dt, g)
        try:
            check_noise_covariance(r.qd, 15, "Qd")
        except CovarianceError:
            strict_by_dt[dt] += 1
            min_var = min(min_var, float(np.min(np.diag(r.qd))))
        try:
            _, info = check_noise_covariance(r.qd, 15, "Qd", atol=r.atol)
            worst = max(worst, info.max_change_ratio)
        except CovarianceError:
            declared_rej += 1
    return strict_by_dt, declared_rej, worst, min_var


def test_sixty_of_three_hundred_reproduced_with_the_scripts_seed():
    by_dt, declared_rej, worst, min_var = _count(1)
    assert by_dt == {0.0025: 0, 0.01: 0, 0.1: 0, 1.0: 60}
    assert declared_rej == 0
    assert worst == pytest.approx(1.4280338814411827e-11, rel=1e-6)
    assert -1e-36 < min_var < 0.0  # "variances ≈ −1e-38"


def test_declared_path_accepts_qd_with_an_independent_seed():
    by_dt, declared_rej, worst, min_var = _count(2026_3)
    assert by_dt[0.0025] == by_dt[0.01] == by_dt[0.1] == 0
    assert by_dt[1.0] > 0
    assert declared_rej == 0
    assert worst <= 1e-9
    # Pre-registered "of order −1e-38" was NOT met with this seed: −1.6e-36 measured (report
    # §15.3). The published "≈ −1e-38" holds for the script's seed only; either way the
    # negative variances are round-off far inside the declared atol (checked by declared_rej).
    assert -1e-34 < min_var < 0.0
