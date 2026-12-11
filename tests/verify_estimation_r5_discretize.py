# ruff: noqa: RUF002
"""Round-5 re-check of 00c3f86: Δt validation of the four discretisations (R4-D3), extreme
but valid Δt, the ESKF at huge Δt, and the RuntimeWarning nit of the declared verdict
(report §19, items 3 and 1e).

Expectations were committed before these tests were run (report §19.1). Exact oracle for
``first_order_bounded``: ``Fraction`` of every float (no ``G``, symmetric ``Qc``: ``W* = Qc``).
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction

import numpy as np
import pytest
from aeroforge.estimation import (
    GnssInsEskf,
    InsNoise,
    NavState,
    check_noise_covariance,
    first_order,
    first_order_bounded,
    van_loan,
    van_loan_bounded,
)
from aeroforge.estimation.quaternion import quat_from_euler

ETA = 2.0**-1074
MAXF = float(np.finfo(float).max)
FNS = [van_loan, first_order, van_loan_bounded, first_order_bounded]
F2 = [[0.0, 1.0], [0.0, 0.0]]
QC = [[1.0, 0.3], [0.2, 1.0]]
G2 = [[1.0, 0.1], [0.7, 1 / 3]]


def _arrays(r):
    return r if isinstance(r, tuple) else (r.phi, r.qd, r.atol)


@pytest.mark.parametrize("fn", FNS)
@pytest.mark.parametrize(
    "dt",
    [
        float("nan"),
        np.float64("nan"),
        float("inf"),
        -float("inf"),
        np.float32("inf"),
        0.0,
        -0.0,
        np.float64(-0.0),
        0,
        False,
        -1.0,
        -ETA,
        -MAXF,
        np.float32(-1e-3),
        "x",
        None,
        1j,
        [0.01],
        np.array([0.01]),
    ],
)
def test_invalid_dt_raises_value_error(fn, dt):
    """3: NaN, ±inf, 0, −0.0, negatives (−η, −max), non-numbers and sized arrays raise
    ``ValueError`` for all four discretisations, with or without ``G``. (A Python int too
    large for a float is R5-D2.)"""
    for g in (None, G2):
        with pytest.raises(ValueError, match="dt must be"):
            fn(F2, QC, dt, g=g)


@pytest.mark.parametrize("fn", FNS)
@pytest.mark.parametrize("dt", [ETA, 2 * ETA, 2.0**-1060, 2.0**-1022, np.float64(ETA)])
def test_subnormal_dt_is_accepted_with_finite_output(fn, dt):
    """3: a subnormal Δt is finite and > 0: accepted, with finite ``Φ``, ``Q_d`` (and ``atol``)."""
    for g in (None, G2):
        out = _arrays(fn(F2, QC, dt, g=g))
        assert all(np.all(np.isfinite(x)) for x in out)


@pytest.mark.parametrize("dt", [ETA, 3 * ETA, 2.0**-1060, 2.0**-1030, 2.0**-1022, 1e-300])
@pytest.mark.parametrize(
    "qc",
    [[[1.0, 0.3], [0.3, 1.0]], [[3 * ETA, ETA], [ETA, 5 * ETA]], [[0.3, 0.0], [0.0, 2.0**-1000]]],
)
def test_first_order_bounded_rigorous_at_subnormal_dt(dt, qc):
    """3: at subnormal / tiny Δt the rigorous bound holds exactly: ``|Q̂_d − Qc·Δt| ≤ atol``
    entrywise in rationals (symmetric ``Qc``, no ``G``: ``W* = Qc``)."""
    r = first_order_bounded(F2, qc, dt)
    assert r.is_rigorous
    for i in range(2):
        for j in range(2):
            exact = Fraction(qc[i][j]) * Fraction(dt)
            assert abs(Fraction(r.qd[i, j]) - exact) <= Fraction(r.atol[i, j])


@pytest.mark.parametrize("fn", FNS)
def test_dt_validation_is_the_same_for_numpy_and_python_scalars(fn):
    for dt in (0.25, np.float64(0.25), np.float32(0.25), Fraction(1, 4)):
        out = _arrays(fn(F2, QC, dt, g=G2))
        ref = _arrays(fn(F2, QC, 0.25, g=G2))
        assert all(np.array_equal(x, y) for x, y in zip(out, ref, strict=True))


@pytest.mark.xfail(
    strict=True,
    raises=OverflowError,
    reason="R5-D2: _check_dt catches only TypeError/ValueError from float(dt); a Python int (or "
    "Fraction) too large for a float raises OverflowError, not the documented ValueError",
)
@pytest.mark.parametrize("fn", FNS)
def test_huge_python_int_dt_raises_value_error(fn):
    with pytest.raises(ValueError, match="dt must be"):
        fn(F2, QC, 10**400)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-D3: for a finite Δt > 0 large enough to overflow, van_loan, first_order and "
    "first_order_bounded return non-finite Φ / Q_d / atol without an error (first_order_bounded "
    "with is_rigorous True and atol = inf); van_loan_bounded raises ValueError",
)
@pytest.mark.parametrize("fn", [van_loan, first_order, first_order_bounded])
def test_huge_finite_dt_never_returns_non_finite_output(fn):
    """3 (pre-registered): huge Δt gives a finite valid result or ``ValueError`` /
    ``CovarianceError``, never a non-finite ``Φ``, ``Q_d`` or ``atol``."""
    for dt in (1e200, 1e300, MAXF):
        with np.errstate(all="ignore"):
            try:
                out = _arrays(fn(F2, QC, dt, g=G2))
            except ValueError:
                continue
        assert all(np.all(np.isfinite(x)) for x in out), dt


def test_van_loan_bounded_refuses_huge_dt():
    for dt in (1e200, 1e300, MAXF):
        with pytest.raises(ValueError):
            van_loan_bounded(F2, QC, dt, g=G2)


@pytest.mark.parametrize("disc", ["van_loan", "first_order"])
def test_eskf_fails_cleanly_at_huge_dt(disc):
    """3: the ESKF never commits a non-finite state: at huge Δt ``propagate`` either commits
    finite values or raises with nothing changed (the R5-D3 outputs never reach it)."""
    gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
    for dt in (1e3, 1e20, 1e150, 1e300, MAXF):
        s0 = NavState(np.zeros(3), np.array([50.0, 0.0, 0.0]), quat_from_euler(0.1, 0.05, 1.0))
        f = GnssInsEskf(
            s0, np.eye(15) * 1e-2, InsNoise(1e-3, 1e-3, 1e-5, 1e-5), discretization=disc
        )
        p0, t0 = f.P.copy(), f.t
        with np.errstate(all="ignore"):
            try:
                f.propagate(gy, ac, gy, ac, dt)
            except ValueError:
                assert np.array_equal(f.P, p0) and f.t == t0
                continue
        assert np.all(np.isfinite(f.P))
        assert all(np.all(np.isfinite(getattr(f.state, k))) for k in ("p", "v", "q", "bg", "ba"))


# --- 1e: RuntimeWarnings of the declared verdict ------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    raises=RuntimeWarning,
    reason="R5-N1 (nit): float operations outside np.errstate in the declared rule (_linalg.py "
    "lines 213, 259, 267, 567-568, 735) emit RuntimeWarning when atol is near the largest double; "
    "under -W error::RuntimeWarning the call raises instead of returning its verdict (87 of 1,200 "
    "in the atol = max family)",
)
def test_declared_verdict_emits_no_runtime_warning_at_extreme_atol():
    m = np.array([[-0.0, 7.022238808055922e305], [1.985029e-316, 1.3505284969320053e305]])
    atol = np.array([[MAXF, 7.022238808055922e305], [1.985029e-316, MAXF]])
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        _, info = check_noise_covariance(m, 2, "M", atol=atol)
    assert info.decision in ("within_atol", "not_excluded")


def test_runtime_warning_case_verdict_in_default_state():
    """Companion of R5-N1: in NumPy's default state the same call returns a verdict (accepted:
    ``P = 0`` is within this ``atol``)."""
    m = np.array([[-0.0, 7.022238808055922e305], [1.985029e-316, 1.3505284969320053e305]])
    atol = np.array([[MAXF, 7.022238808055922e305], [1.985029e-316, MAXF]])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        _, info = check_noise_covariance(m, 2, "M", atol=atol)
    assert info.decision in ("within_atol", "not_excluded")
    assert math.isfinite(info.max_change) or info.decision == "not_excluded"
