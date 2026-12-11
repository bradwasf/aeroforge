# ruff: noqa: RUF001, RUF002
"""Round-6 re-check of 253ea5a: ``_check_dt`` (R5-D2) and the overflow refusal of the four
discretisations (R5-D3), report §21, items 2–4.

Expectations were committed before these tests were run (report §21.1). Every defect has a
strict xfail naming its ID (``R6-Dk``; nits ``R6-Nk``).
"""

from __future__ import annotations

import warnings
from decimal import Decimal
from fractions import Fraction

import numpy as np
import pytest
from aeroforge.estimation import first_order, first_order_bounded, van_loan, van_loan_bounded

MAXF = float(np.finfo(float).max)
FNS = [van_loan, first_order, van_loan_bounded, first_order_bounded]
F2 = [[0.0, 1.0], [-0.5, -0.1]]
QC2 = [[1.0, 0.2], [0.2, 0.5]]


def _arrays(r):
    if isinstance(r, tuple):
        return r
    return (r.phi, r.qd, r.atol, r.atol_rigorous, r.atol_estimated)


# --- item 2: _check_dt ----------------------------------------------------------------------

REFUSED = [
    10**400,
    -(10**400),
    2**1024,
    True,
    False,
    np.True_,
    "0.01",
    np.str_("0.01"),
    b"0.01",
    np.bytes_(b"0.01"),
    float("nan"),
    np.float32("nan"),
    float("inf"),
    np.float32("inf"),
    -float("inf"),
    0.0,
    -0.0,
    np.float64(-0.0),
    -1.0,
    np.int8(-1),
    Fraction(10**400),
    Fraction(-1, 3),
    Decimal("NaN"),
    Decimal("sNaN"),
    Decimal("Infinity"),
    Decimal("1e400"),
    1j,
    None,
    [0.01, 0.02],
    np.timedelta64(5, "s"),
]


@pytest.mark.parametrize("fn", FNS)
@pytest.mark.parametrize("dt", REFUSED, ids=lambda v: f"{type(v).__name__}:{str(v)[:12]}")
def test_non_numbers_and_invalid_values_raise_value_error(fn, dt):
    """Item 2 (pre-registered): documented ``ValueError`` for every one of these, under the
    default warning filter and with every warning an error."""
    with pytest.raises(ValueError):
        fn(F2, QC2, dt)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError):
            fn(F2, QC2, dt)


ACCEPTED = [
    np.float16(0.01),
    np.float32(0.01),
    np.float64(0.01),
    np.longdouble(0.01),
    np.int8(1),
    np.uint64(3),
    Fraction(1, 100),
    Decimal("0.01"),
    10**300,
]


@pytest.mark.parametrize("fn", [first_order, first_order_bounded])
@pytest.mark.parametrize("dt", ACCEPTED, ids=lambda v: f"{type(v).__name__}:{str(v)[:12]}")
def test_real_numeric_scalars_are_accepted(fn, dt):
    """Item 2: real positive scalars of every numeric type are accepted. Only ``first_order*``
    is used, because it is affine in ``Δt``, so ``Δt = 10**300`` still gives a finite result."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = fn(F2, QC2, dt)
    assert all(np.all(np.isfinite(x)) for x in _arrays(out))


@pytest.mark.xfail(
    strict=True,
    reason="R6-D3: a NumPy complex Δt is accepted (imaginary part discarded with a "
    "ComplexWarning); under -W error the ComplexWarning escapes instead of ValueError",
)
@pytest.mark.parametrize("fn", FNS)
@pytest.mark.parametrize("dt", [np.complex128(0.01 + 0.5j), np.complex64(0.01)])
def test_numpy_complex_dt_raises_value_error(fn, dt):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(ValueError):
            fn(F2, QC2, dt)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError):
            fn(F2, QC2, dt)


@pytest.mark.xfail(
    strict=True,
    reason="R6-N1: bytes-like strings and 0-d bool/str arrays pass _check_dt "
    "(it refuses str, bytes, bool, np.bool_ by type only; float() parses the rest)",
)
@pytest.mark.parametrize("fn", FNS)
@pytest.mark.parametrize(
    "dt",
    [bytearray(b"0.01"), memoryview(b"0.01"), np.array(True), np.array("0.01")],
    ids=["bytearray", "memoryview", "0d_bool", "0d_str"],
)
def test_bytes_like_and_0d_bool_or_str_dt_are_refused(fn, dt):
    with pytest.raises(ValueError):
        fn(F2, QC2, dt)


# --- item 3: overflow refusal ---------------------------------------------------------------


def _f2i(x: float) -> int:
    return int(np.float64(x).view(np.int64))


def _i2f(i: int) -> float:
    return float(np.int64(i).view(np.float64))


def _outcome(fn, f, qc, dt, **kw):
    try:
        return fn(f, qc, dt, **kw)
    except ValueError as e:
        return e


def _largest_working_dt(fn, f, qc, hi_dt=MAXF, **kw):
    """The largest double ``Δt`` in ``[1e-9, hi_dt]`` for which ``fn`` returns (bisection on
    the binary64 grid)."""
    lo, hi = _f2i(1e-9), _f2i(hi_dt)
    if isinstance(_outcome(fn, f, qc, _i2f(lo), **kw), ValueError):
        return None
    if not isinstance(_outcome(fn, f, qc, _i2f(hi), **kw), ValueError):
        return _i2f(hi)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if isinstance(_outcome(fn, f, qc, _i2f(mid), **kw), ValueError):
            hi = mid
        else:
            lo = mid
    return _i2f(lo)


_SWEEP_FNS = [
    (van_loan, {}),
    (first_order, {}),
    (van_loan_bounded, {}),
    (first_order_bounded, {}),
]


@pytest.mark.parametrize("fn,kw", _SWEEP_FNS, ids=lambda v: getattr(v, "__name__", ""))
def test_at_the_overflow_boundary_output_is_finite_or_value_error(fn, kw):
    """Item 3: random models (n = 1–4, ``F`` scales 1e-3–1e2 and ``F = 0``). At the largest
    ``Δt`` that still returns (exact bisection), and on a grid, every return is finite in
    ``Φ``, ``Q_d``, ``atol``, ``atol_rigorous`` and ``atol_estimated``, and every refusal is
    ``ValueError``. All warnings are errors.

    *Scope (harness correction, recorded in §21).*
    - For the Van Loan pair, ``Qc`` scales stay in 1e±3 and ``Δt ≤ 1e6`` (so
      ``‖MΔt‖ ≲ 1e8``). Beyond that, SciPy's ``expm`` can run for minutes or return finite
      garbage (R6-D6, reproduced on its own below). The ``Φ`` overflow boundary
      (``‖F‖Δt ≈ 710``) is inside this range.
    - ``first_order*`` keeps ``Qc`` 1e±200 and ``Δt`` up to the largest double.
    - The ``van_loan_bounded`` sum overflow (R6-D1) needs ``e_est`` within ``e_round`` of the
      largest double; the random draws here do not hit it."""
    vl = fn in (van_loan, van_loan_bounded)
    rng = np.random.default_rng(20261210)
    checked = 0
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for _ in range(25):
            n = int(rng.integers(1, 5))
            f = rng.standard_normal((n, n)) * 10.0 ** rng.uniform(-3, 2)
            if rng.random() < 0.3:
                f = np.zeros((n, n))
            qc = np.diag(rng.uniform(0.1, 1.0, n)) * 10.0 ** rng.uniform(
                *((-3, 3) if vl else (-200, 200))
            )
            hi_dt = 1e6 if vl else MAXF
            dts = (
                [10.0**k for k in range(0, 7)]
                if vl
                else [10.0**k for k in range(0, 309, 20)] + [MAXF]
            )
            b = _largest_working_dt(fn, f, qc, hi_dt, **kw)
            if b is not None:
                dts.append(b)
            for dt in dts:
                r = _outcome(fn, f, qc, dt, **kw)
                if isinstance(r, ValueError):
                    continue
                checked += 1
                arrs = _arrays(r)
                assert all(np.all(np.isfinite(x)) for x in arrs), (fn.__name__, n, dt)
                if hasattr(r, "is_rigorous") and r.is_rigorous:
                    assert np.all(np.isfinite(r.atol))
    assert checked >= 25


@pytest.mark.xfail(
    strict=True,
    reason="R6-D1: van_loan_bounded returns atol = e_round + e_est = inf; the finiteness check "
    "runs on the two parts, and the sum is formed after it (and emits a RuntimeWarning)",
)
def test_van_loan_bounded_atol_is_finite_at_its_overflow_boundary():
    """Found by bisection on ``Qc`` at a fixed ``Δt``. ``e_est = 1.7976931348623157e308``
    (the largest double) and ``e_round = 2.09e292``, which is more than half an ulp of it.
    ``Φ``, ``Q_d`` and both parts are finite, so the call returns."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = van_loan_bounded([[1.0]], [[3.0454157328279324e-14]], 370.129543405548)
    assert np.all(np.isfinite(r.atol_rigorous)) and np.all(np.isfinite(r.atol_estimated))
    assert np.all(np.isfinite(r.atol)), "atol overflows to inf"


def test_van_loan_bounded_r6_d1_case_parts_are_as_described():
    """Companion (passes): the R6-D1 reproducer's parts are finite and near the limit, so
    the defect is the unchecked sum, not the parts."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = van_loan_bounded([[1.0]], [[3.0454157328279324e-14]], 370.129543405548)
    assert float(r.atol_estimated[0, 0]) == MAXF
    assert float(r.atol_rigorous[0, 0]) > 2.0**970  # more than half an ulp of MAXF
    assert np.all(np.isfinite(r.phi)) and np.all(np.isfinite(r.qd))
    assert not r.is_rigorous


@pytest.mark.xfail(
    strict=True,
    reason="R6-D2: van_loan_bounded(expm_conditioning='exact') with F·Δt finite but expm "
    "overflowing leaks SciPy's 'array must not contain infs or NaNs' (from expm_cond, which "
    "runs before the finiteness check); §20.1 says this path now raises the overflow error",
)
@pytest.mark.parametrize("dt", [1e100, 1e300, 1e307])
def test_exact_conditioning_reports_the_overflow_error_not_scipys(dt):
    with pytest.raises(ValueError, match="overflows"):
        van_loan_bounded([[1.0]], [[1.0]], dt, expm_conditioning="exact")


@pytest.mark.xfail(
    strict=True,
    reason="R6-D2: at Δt = 1.7e308, SciPy's expm_frechet raises OverflowError "
    "('cannot convert float infinity to integer'), not the documented ValueError",
)
def test_exact_conditioning_never_raises_overflow_error():
    with pytest.raises(ValueError):
        van_loan_bounded([[1.0]], [[1.0]], 1.7e308, expm_conditioning="exact")


# --- R6-D6: SciPy's expm far outside its range ------------------------------------------------

_SLOW_CALL = (
    "import numpy as np; from aeroforge.estimation import {fn}; "
    "{fn}(np.eye(2) * 1e-3, np.eye(2), 1e60)"
)


@pytest.mark.xfail(
    strict=True,
    reason="R6-D6: van_loan / van_loan_bounded call scipy.linalg.expm on ‖MΔt‖ ≈ 1e57 before any "
    "range check; expm then runs for minutes (101 s measured for van_loan) before the result is "
    "refused; van_loan_bounded checks ‖FΔt‖ > 700 only after expm",
)
@pytest.mark.parametrize("fn", ["van_loan", "van_loan_bounded"])
def test_huge_dt_is_refused_quickly(fn):
    import subprocess
    import sys

    try:
        subprocess.run(
            [sys.executable, "-c", _SLOW_CALL.format(fn=fn)], timeout=20, capture_output=True
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{fn}(0.001·I, I, 1e60) did not finish in 20 s")


@pytest.mark.xfail(
    strict=True,
    reason="R6-D6: van_loan(F, I, 1e100) with F = [[0.5, 1], [-1, 0.5]] (eigenvalues 0.5 ± i, so "
    "the true Φ overflows) returns a finite but wrong Φ = −I and Q_d = 0, with no warning: "
    "SciPy's expm returns garbage far outside its range and the finiteness check cannot see it",
)
def test_van_loan_refuses_a_growing_model_at_huge_dt():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ValueError):
            van_loan([[0.5, 1.0], [-1.0, 0.5]], np.eye(2), 1e100)
