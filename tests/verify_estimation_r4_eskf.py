# ruff: noqa: RUF002
"""Round-4 re-check of 4087c60: transactional ESKF steps (R3-D3) and InsNoise overflow (N2)
(report §17, items 3 and 6).

Expectations were committed before these tests were run (report §17.1).

Failures are injected by wrapping the functions that ``GnssInsEskf`` calls (module globals of
``aeroforge.estimation.ins`` and the instance's ``_disc`` hook) so that the k-th call raises a
private exception. For every stage and every k up to the number of calls a successful run
makes, the filter must be left exactly as it was and the injected exception must propagate.
"""

from __future__ import annotations

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    GnssInsEskf,
    InsNoise,
    NavState,
    PositionMeasurement,
    VelocityMeasurement,
)
from aeroforge.estimation import ins as ins_mod
from aeroforge.estimation.quaternion import quat_from_euler

GY, AC = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
NOISE = InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0)


class Injected(RuntimeError):
    """The injected failure (never raised by the library itself)."""


def _make(disc="van_loan"):
    """A filter with history: 6 IMU steps, stored measurements at epochs 2 and 4."""
    s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
    f = GnssInsEskf(
        s, np.eye(15) * 1e-2, NOISE, history=5.0, discretization=disc, gate_probability=None
    )
    for k in range(6):
        f.propagate(GY, AC, GY * (1 + 0.1 * k), AC, 0.01)
        if k in (1, 3):
            f.update(PositionMeasurement(f.state.p + 0.02, np.eye(3) * 4.0))
            f.update(VelocityMeasurement(f.state.v - 0.01, np.eye(3) * 0.01))
    return f


def _nav(s):
    return tuple(np.array(getattr(s, k), copy=True) for k in ("p", "v", "q", "bg", "ba"))


def _snapshot(f):
    return {
        "state": _nav(f.state),
        "P": f.P.copy(),
        "t": f.t,
        "epochs": [
            (
                e.t,
                _nav(e.prior),
                e.p_prior.copy(),
                [id(m) for m in e.measurements],
                None if e.imu is None else tuple(np.array(v, copy=True) for v in e.imu),
            )
            for e in f._epochs
        ],
        "rejections": [(r.t_valid, r.reason, r.kind) for r in f.rejections],
        "dropped": f.dropped_measurements,
        "lpn": f.last_process_noise,  # compared by identity
        "noise": f.noise,
    }


def _diff(a, b, path=""):
    if path.endswith("lpn"):
        return [] if a is b else [f"{path}: last_process_noise replaced"]
    if isinstance(a, dict):
        return [d for k in a for d in _diff(a[k], b[k], f"{path}.{k}")]
    if isinstance(a, (list, tuple)):
        if len(a) != len(b):
            return [f"{path}: length {len(a)} != {len(b)}"]
        return [
            d
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for d in _diff(x, y, f"{path}[{i}]")
        ]
    if isinstance(a, np.ndarray):
        return [] if np.array_equal(a, b) else [f"{path}: array differs"]
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


# Stages: module-level callees of GnssInsEskf (patched on the ins module) and the _disc hook.
MODULE_STAGES = (
    "error_dynamics",
    "check_noise_covariance",
    "strapdown_step",
    "joseph_update",
    "kalman_gain",
)
STAGES = (*MODULE_STAGES, "_disc", "linearize")


def _install(monkeypatch, f, stage, fail_on):
    calls = {"n": 0}

    def wrap(real):
        def inner(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == fail_on:
                raise Injected(f"{stage} call {fail_on}")
            return real(*args, **kwargs)

        return inner

    if stage in MODULE_STAGES:
        monkeypatch.setattr(ins_mod, stage, wrap(getattr(ins_mod, stage)))
    elif stage == "_disc":
        f._disc = wrap(f._disc)
    else:  # linearize of every measurement class used here (stored and new ones)
        for cls in (PositionMeasurement, VelocityMeasurement):
            monkeypatch.setattr(cls, "linearize", wrap(cls.linearize))
    return calls


def _actions(f):
    """The three paths; each returns a callable acting on ``f``."""
    t2 = f._epochs[2].t  # epoch with stored measurements at 2 (k = 1) and later at 4 (k = 3)
    t1 = f._epochs[1].t
    return {
        "propagate": lambda: f.propagate(GY, AC, GY, AC, 0.01),
        "update_now": lambda: f.update(PositionMeasurement(f.state.p - 0.03, np.eye(3) * 9.0)),
        "update_delayed_t2": lambda: f.update(
            PositionMeasurement(f._epochs[2].prior.p, np.eye(3) * 9.0), t_valid=t2
        ),
        "update_delayed_t1": lambda: f.update(
            VelocityMeasurement(f._epochs[1].prior.v, np.eye(3) * 0.04), t_valid=t1
        ),
    }


def _count_calls(path, stage, disc):
    f = _make(disc)
    with pytest.MonkeyPatch.context() as mp:
        calls = _install(mp, f, stage, fail_on=-1)
        _actions(f)[path]()
    return calls["n"]


CASES = [
    (path, stage, disc)
    for disc in ("van_loan", "first_order")
    for path in ("propagate", "update_now", "update_delayed_t2", "update_delayed_t1")
    for stage in STAGES
]


@pytest.mark.parametrize(("path", "stage", "disc"), CASES)
def test_injected_failure_at_every_call_leaves_filter_unchanged(path, stage, disc):
    """3: for every k ≤ the number of calls of ``stage`` in a successful ``path``, raising at
    the k-th call leaves state, P, t, every epoch, rejections, dropped count and
    last_process_noise (identity) unchanged, and the injected exception propagates."""
    n_calls = _count_calls(path, stage, disc)
    failures = []
    for k in range(1, n_calls + 1):
        f = _make(disc)
        before = _snapshot(f)
        with pytest.MonkeyPatch.context() as mp:
            _install(mp, f, stage, fail_on=k)
            with pytest.raises(Injected):
                _actions(f)[path]()
        if stage == "_disc":
            f._disc = (
                ins_mod.van_loan_bounded if disc == "van_loan" else ins_mod.first_order_bounded
            )
        failures += [f"k={k}: {d}" for d in _diff(before, _snapshot(f))]
    assert failures == []


def test_injection_reaches_every_replay_position():
    """Non-vacuity: epochs 0 … 6 exist; the delayed update at epoch 1 replays the 5 IMU steps
    1→6 and re-applies the 4 stored measurements, so the injection loops above run over all of
    them. (Harness arithmetic corrected after the first run: 5 steps, not 6.)"""
    assert _count_calls("update_delayed_t1", "_disc", "van_loan") == 5
    assert _count_calls("update_delayed_t1", "linearize", "van_loan") == 5  # 4 stored + new
    assert _count_calls("propagate", "_disc", "van_loan") == 1


def test_successful_replay_commits_last_process_noise_of_its_last_step():
    """Positive control: a successful replay replaces last_process_noise (it is the record of
    the replayed step into the current epoch), so the identity check above is not vacuous."""
    f = _make()
    before = f.last_process_noise
    _actions(f)["update_delayed_t2"]()
    assert f.last_process_noise is not before
    disc, info = f.last_process_noise
    assert disc.method == "van_loan" and info.decision in ("within_atol", "not_excluded")


# --- N2: a finite density whose Qc still overflows downstream -----------------------------------


def test_insnoise_overflow_boundary_is_exactly_sqrt_max():
    """N2: σ² = inf is rejected exactly at the binary64 boundary, for Python and NumPy floats."""
    lim = 1.3407807929942596e154  # largest double whose square is finite (checked below)
    with np.errstate(over="ignore"):
        assert np.isfinite(lim * lim) and not np.isfinite(np.nextafter(lim, np.inf) ** 2)
    InsNoise(lim, 1e-3)
    InsNoise(np.float64(lim), 1e-3)
    for bad in (np.nextafter(lim, np.inf), np.float64(np.nextafter(lim, np.inf)), 1e300):
        with pytest.raises(ValueError, match="overflows when squared"):
            InsNoise(bad, 1e-3)


@pytest.mark.parametrize("disc", ["van_loan", "first_order"])
@pytest.mark.parametrize("dt", [0.01, 10.0])
def test_huge_finite_densities_surface_at_propagate_without_state_change(disc, dt):
    """N2, the coverage the adapted test dropped: σ just below √max is accepted by InsNoise;
    W·Δt or the expm then overflows. ``propagate`` must raise (any library error) and change
    nothing; it must never accept a non-finite or unvalidated Q_d."""
    lim = 1.3407807929942596e154
    s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
    f = GnssInsEskf(s, np.eye(15) * 1e-2, InsNoise(lim, lim, lim, lim), discretization=disc)
    before = _snapshot(f)
    with np.errstate(all="ignore"):
        try:
            f.propagate(GY, AC, GY, AC, dt)
        except (CovarianceError, ValueError):
            assert _diff(before, _snapshot(f)) == []
            return
    # accepted: then every committed quantity must be finite
    assert np.all(np.isfinite(f.P))
    assert np.all(np.isfinite(f.last_process_noise[0].qd))
