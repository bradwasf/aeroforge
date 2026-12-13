"""Round-2 re-check of VD-02 (mean-line end limits), VD-03 (non-finite entry routes) and VD-09
(4-digit-modified positivity) (report, Part C).

References are independent of the implementation:

* VD-02: the log coefficient C of each line follows from the loading (L0 = 2 c_li/(1 + a) at
  xi = 0, so C = L0/4π; a = 1 also carries c_li at xi = 1). The finite parts F below were
  computed in 60-digit arithmetic (mpmath, outside the locked environment) from the slope closed
  form that round 1 confirmed against the loading quadrature (A2.1), as s(x) + C ln x at
  x = 1e-45. Script and output are quoted in the report (C.B.2).
* VD-09: an exact oracle. The code's float coefficients are converted to `Fraction` and the
  real roots in the open interval are counted with a square-free Sturm sequence.
"""

from __future__ import annotations

import itertools
import math
from decimal import Decimal
from fractions import Fraction as Fr

import numpy as np
import pytest

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families import naca_modified as nm

# ============================================================================================
# VD-02
# ============================================================================================
# (lines) -> (F0, F1) from mpmath, 60 digits (C.B.2); None where the limit is infinite.
MP_FINITE = {
    ((0.0, 1.0), (1.0, -2.0)): (-0.07957747154594767, None),
    ((0.5, 0.3), (0.0, -0.2)): (0.02206356001526516, -0.022063560015265157),
    ((1.0, 0.4), (1.0, -0.4)): (0.0, 0.0),
    ((0.4, 0.3), (1.0, 0.2), (1.0, -0.2)): (None, -0.033414013058672865),
    ((0.3, 0.26), (0.8, -0.36)): (-0.004235494721521693, 0.047628289311054554),
    ((0.5, 0.4), (1.0, -0.1)): (None, None),
    ((0.0, -0.2), (0.8, 0.5)): (None, -0.08601103616585917),
}


def _c(a: float, cl: float) -> float:
    return cl / (4 * math.pi) if a == 1.0 else cl / (2 * math.pi * (a + 1.0))


@pytest.mark.parametrize("lines", sorted(MP_FINITE))
def test_R2_2_R2_3_end_slopes_against_60_digit_limits(lines) -> None:
    _, s = n6.mean_lines_combined(np.array([0.0, 1.0]), list(lines))
    scale = sum(abs(_c(a, c)) for a, c in lines)
    c0 = sum(_c(a, c) for a, c in lines)
    c1 = sum(_c(a, c) for a, c in lines if a == 1.0)
    for end, (got, ref, cc, sign) in enumerate(
        ((s[0], MP_FINITE[lines][0], c0, 1.0), (s[1], MP_FINITE[lines][1], c1, -1.0))
    ):
        if ref is None:  # R2.2: infinite with the sign fixed by the loading
            assert got == math.copysign(math.inf, sign * cc), (lines, end)
        else:  # R2.3: exact cancellation, finite part
            assert abs(got - ref) <= 1e-9 * scale, (lines, end)


@pytest.mark.parametrize("r", [1e-15, 1e-13, 1e-12, 2e-12])
def test_R2_4_near_cancellation_below_threshold_is_consistent_with_neighbours(r: float) -> None:
    """Mathematically the limit is -inf for any r > 0; the code returns the finite part. For
    every representable x > 0 the slope differs from it by <= |ΣC| ln(5e-324) (Note)."""
    lines = [(0.0, 1.0), (1.0, -2.0 * (1 + r))]
    _, s = n6.mean_lines_combined(np.array([0.0, 5e-324, 1e-300]), lines)
    scale = sum(abs(_c(a, c)) for a, c in lines)
    assert math.isfinite(s[0])
    assert abs(s[1] - s[0]) <= 1e-9 * scale
    assert abs(s[2] - s[0]) <= 1e-9 * scale


@pytest.mark.parametrize("r", [1e-11, 1e-9])
def test_R2_4_near_cancellation_above_threshold_is_infinite(r: float) -> None:
    _, s = n6.mean_lines_combined(np.array([0.0]), [(0.0, 1.0), (1.0, -2.0 * (1 + r))])
    assert s[0] == -math.inf


def test_R2_1_R2_5_end_ordinates_and_sections() -> None:
    rng = np.random.default_rng(5)
    worst = 0.0
    for _ in range(30):
        k = int(rng.integers(1, 5))
        lines = [
            (float(rng.choice([0.0, 1.0, rng.uniform()])), float(rng.uniform(-1.5, 1.5)))
            for _ in range(k)
        ]
        y, s = n6.mean_lines_combined(np.array([0.0, 1.0]), lines)
        worst = max(worst, float(np.max(np.abs(y))) / sum(abs(c) for _, c in lines))
        assert not np.any(np.isnan(s))
        sec = n6.naca6_section("64", 0.12, lines, stations=40)
        assert np.all(np.isfinite(sec.selig()))
        assert sec.upper[0, 0] == 0.0 and sec.lower[0, 0] == 0.0
    assert worst <= 1e-15  # R2.1
    # R2.5 as pre-registered expected the LE point to be exactly (0, 0); the closed form leaves
    # y(0) = 1.9e-18 for a < 1 (pre-existing rounding, documented as ~1e-17): Note, not a defect
    y0 = n6.mean_lines_combined(np.array([0.0]), [(0.4, 0.3), (1.0, 0.2), (1.0, -0.2)])[0][0]
    assert 0.0 < abs(y0) <= 1e-17


# ============================================================================================
# VD-03 entry routes
# ============================================================================================
_P = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0, "slope_te": -0.2,
      "le_radius": 0.01}  # fmt: skip
_PL = {"x_crest": 0.3, "z_crest": -0.04, "curvature_crest": 0.3, "z_te": 0.0, "slope_te": 0.1,
       "le_radius": 0.008}  # fmt: skip


def _routes(v):
    return {
        "naca6 t": lambda: n6.naca6_section("64", v, [(0.5, 0.2)], stations=20),
        "naca6 cl": lambda: n6.naca6_section("64", 0.12, [(0.5, v)], stations=20),
        "naca6 a": lambda: n6.naca6_section("64", 0.12, [(v, 0.2)], stations=20),
        "naca6a cl": lambda: n6.naca6a_section("64A", 0.1, v, stations=20),
        "naca16 t": lambda: nm.naca16_section(v, 0.2, stations=20),
        "naca16 cl": lambda: nm.naca16_section(0.12, v, stations=20),
        "4m t": lambda: nm.naca4_modified_section(v, 6, 0.4, stations=20),
        "4m I": lambda: nm.naca4_modified_section(0.12, v, 0.4, stations=20),
        "4m xmax": lambda: nm.naca4_modified_section(0.12, 6, v, d1=0.3, stations=20),
        "4m a0": lambda: nm.naca4_modified_section(0.12, 6, 0.4, a0=v, stations=20),
        "4m d1": lambda: nm.naca4_modified_section(0.12, 6, 0.4, d1=v, stations=20),
        "reflexed k1": lambda: nm.reflexed_mean_line(np.linspace(0, 1, 5), 0.15, 0.2, v),
        "cst w": lambda: cst.CSTAirfoil(upper=(0.2, v), lower=(-0.1, -0.1)).section(20),
        "cst te": lambda: cst.CSTAirfoil(upper=(0.2,), lower=(-0.1,), te_upper=v).section(20),
        "cst n1": lambda: cst.CSTAirfoil(upper=(0.2,), lower=(-0.1,), n1=v).section(20),
        "parsec z": lambda: parsec.ParsecAirfoil(
            parsec.ParsecSurface(**{**_P, "z_crest": v}), parsec.ParsecSurface(**_PL, upper=False)
        ).section(20),
        "bspline c": lambda: bspline.BSplineAirfoil(
            bspline.BSplineSurface((0.0, 0.05, v, 0.0)),
            bspline.BSplineSurface((0.0, -0.03, -0.02, 0.0)),
        ).section(20),
    }


def _outcome(f) -> str:
    try:
        with np.errstate(all="ignore"):
            r = f()
    except ValueError:
        return "ValueError"
    except Exception as exc:
        return type(exc).__name__
    a = r.selig() if hasattr(r, "selig") else np.concatenate([np.ravel(v) for v in r])
    return "finite" if np.all(np.isfinite(a)) else "NONFINITE"


NONFINITE_VALUES = [np.float64("nan"), np.float32("inf"), Decimal("NaN"), Decimal("Infinity"),
                    "nan", "inf", "-Infinity"]  # fmt: skip


@pytest.mark.parametrize("value", NONFINITE_VALUES, ids=repr)
def test_R3_1_nonfinite_in_any_type_raises_value_error(value) -> None:
    got = {k: _outcome(f) for k, f in _routes(value).items()}
    assert set(got.values()) == {"ValueError"}, got


def test_R3_1_signalling_nan_decimal_measured() -> None:
    """Decimal('sNaN') at a0/d1 reached the lru_cache hash before require_finite (C.B.3):
    round 1 measured {"4m a0": "TypeError", "4m d1": "TypeError"}. Since round 2 (VD-13) the
    arguments are checked before the cache lookup, so every route raises ValueError."""
    got = {k: _outcome(f) for k, f in _routes(Decimal("sNaN")).items()}
    other = {k: v for k, v in got.items() if v != "ValueError"}
    assert other == {}


def test_R3_2_huge_int_measured() -> None:
    # round 1: OverflowError at every route; round 2 (VD-13): ValueError
    got = {k: _outcome(f) for k, f in _routes(10**400).items()}
    assert set(got.values()) == {"ValueError"}, got


# Finite values (C.B.3), measured outcome. Round 1: the three PARSEC cases were NONFINITE
# (schema-valid then; VD-14) and the 4-digit-modified case raised ZeroDivisionError (VD-13).
# Round 2: the PARSEC values are outside the new schema bounds and the code raises ValueError on
# overflow; the 4-digit-modified solve raises ValueError.
# Since the PARSEC solve and evaluation run at a power-of-two scale (Windows CI, #131), overflow
# is decided by the values themselves: z_crest 1e305 and curvature_crest 1e307 have exact
# coefficients of 0.24 and 0.90·DBL_MAX and ordinates of 8.0e-4 and 2.9e-3·DBL_MAX (rational
# elimination at x_crest 0.3), so they are finite; whether they raised before depended on
# LAPACK's intermediates (Accelerate: both, OpenBLAS: one). z_crest 1e307 (24·DBL_MAX) and
# curvature_crest 1e308 (9.0·DBL_MAX) overflow in exact arithmetic and keep the ValueError.
OVERFLOW_RECORDED = {
    "parsec z_crest 1e305": "finite",
    "parsec z_crest 1e307": "ValueError",
    "parsec le_radius 1e308": "ValueError",
    "parsec curvature_crest 1e307": "finite",
    "parsec curvature_crest 1e308": "ValueError",
    "4m x_max 1e-300 with d1": "ValueError",
    "naca6 two lines cl 1e308": "finite",
    "cst weights 1e308": "finite",
    "naca16 cl 100": "ValueError",
}


def _overflow_cases():
    def ps(**kw):
        return parsec.ParsecAirfoil(
            parsec.ParsecSurface(**{**_P, **kw}), parsec.ParsecSurface(**_PL, upper=False)
        ).section(40)

    return {
        "parsec z_crest 1e305": lambda: ps(z_crest=1e305),
        "parsec z_crest 1e307": lambda: ps(z_crest=1e307),
        "parsec le_radius 1e308": lambda: ps(le_radius=1e308),
        "parsec curvature_crest 1e307": lambda: ps(curvature_crest=1e307),
        "parsec curvature_crest 1e308": lambda: ps(curvature_crest=1e308),
        "4m x_max 1e-300 with d1": lambda: nm.naca4_modified_section(
            0.12, 6, 1e-300, d1=0.3, stations=40
        ),
        "naca6 two lines cl 1e308": lambda: n6.naca6_section(
            "64", 0.12, [(0.5, 1e308), (0.5, 1e308)], stations=40
        ),
        "cst weights 1e308": lambda: cst.CSTAirfoil(upper=(1e308, 1e308), lower=(-0.1,)).section(
            40
        ),
        "naca16 cl 100": lambda: nm.naca16_section(0.12, 100.0, stations=40),
    }


def test_R3_3_finite_values_overflowing_inside_measured() -> None:
    got = {k: _outcome(f) for k, f in _overflow_cases().items()}
    assert got == OVERFLOW_RECORDED


def test_R3_2_only_value_error_escapes() -> None:
    outs = [_outcome(f) for f in _routes(10**400).values()]
    outs += [_outcome(_routes(Decimal("sNaN"))["4m a0"])]
    outs += [_outcome(_overflow_cases()["4m x_max 1e-300 with d1"])]
    assert set(outs) <= {"ValueError", "finite"}


def test_R3_3_schema_valid_finite_inputs_never_give_nonfinite_output() -> None:
    assert "NONFINITE" not in {_outcome(f) for f in _overflow_cases().values()}


# ============================================================================================
# VD-09 exact oracle
# ============================================================================================
def _trim(p):
    p = list(p)
    while len(p) > 1 and p[-1] == 0:
        p.pop()
    return p


def _ev(p, x):
    r = Fr(0)
    for c in reversed(p):
        r = r * x + c
    return r


def _deriv(p):
    return _trim([i * c for i, c in enumerate(p)][1:] or [Fr(0)])


def _divmod(a, b):
    a, b = _trim(a), _trim(b)
    q = [Fr(0)] * max(1, len(a) - len(b) + 1)
    while len(a) >= len(b) and any(a):
        c = a[-1] / b[-1]
        sh = len(a) - len(b)
        q[sh] = c
        a = _trim([ai - (c * b[i - sh] if 0 <= i - sh < len(b) else 0) for i, ai in enumerate(a)])
        if len(a) == 1 and a[0] == 0:
            break
    return _trim(q), a


def _raw_sturm(p):
    s = [_trim(p), _deriv(p)]
    while len(s[-1]) > 1 or s[-1][0] != 0:
        r = [-c for c in _divmod(s[-2], s[-1])[1]]
        if all(c == 0 for c in r):
            break
        s.append(_trim(r))
    return s


def _changes(seq, x):
    v = [w for w in (_ev(q, x) for q in seq) if w != 0]
    return sum(1 for a, b in itertools.pairwise(v) if (a > 0) != (b > 0))


def roots_open(coeffs, lo, hi) -> int:
    """Distinct real roots of the polynomial (low-first float coefficients, taken exactly) in
    the open interval (lo, hi); square-free Sturm sequence, so endpoint roots of any
    multiplicity are handled."""
    p = _trim([Fr(c) for c in coeffs])
    if len(p) == 1:
        return 0
    g = _raw_sturm(p)[-1]
    if len(g) > 1:
        p, rem = _divmod(p, g)
        assert not any(rem)
    seq = _raw_sturm(p)
    lo, hi = Fr(lo), Fr(hi)
    return _changes(seq, lo) - _changes(seq, hi) - (1 if _ev(p, hi) == 0 else 0)


def test_R4_oracle_self_check() -> None:
    assert roots_open([-6, 11, -6, 1], 0, 4) == 3
    assert roots_open([-6, 11, -6, 1], 1.5, 2.5) == 1
    assert roots_open([1, -2, 1], 0, 2) == 1  # double root at 1
    assert roots_open([1, -2, 1], 1, 2) == 0
    assert roots_open([0, 0, 26.6, 0, -93.9], 0, 0.7) == 1  # double root at the left endpoint
    assert roots_open([0, 0, 0, 1, -1], 0, 2) == 1


_RAW = nm.four_digit_modified.__wrapped__


def _coeffs(m, d1, a0, t=0.2):
    """The code's solved constants without its positivity check (introspection only)."""
    saved = nm._check_positive
    nm._check_positive = lambda form: None
    try:
        return _RAW(t, 6.0, m, a0=a0, d1=d1)
    finally:
        nm._check_positive = saved


def _accepts(m, d1, a0, t=0.2) -> bool:
    try:
        _RAW(t, 6.0, m, a0=a0, d1=d1)
    except ValueError as exc:
        assert "crosses zero" in str(exc)
        return False
    return True


def _exact_crosses(f) -> bool:
    a0, a1, a2, a3 = f.a
    d0, d1, d2, d3 = f.d
    m = f.x_max
    return (
        roots_open([a0, a1, 0.0, a2, 0.0, a3], 0, math.sqrt(m)) > 0
        or roots_open([d0, d1, d2, d3], 0, 1.0 - m) > 0
    )


def test_R4_1_tabulated_forms_never_rejected() -> None:
    for index in range(10):
        for m in (0.2, 0.3, 0.4, 0.5, 0.6):
            f = _RAW(0.12, float(index), m)
            assert not _exact_crosses(f)


@pytest.mark.slow
def test_R4_2_random_forms_match_the_exact_decision() -> None:
    rng = np.random.default_rng(20261211)
    rejected = 0
    for _ in range(2000):
        m, d1, a0 = rng.uniform(0.05, 0.95), rng.uniform(0.02, 3.0), rng.uniform(0.0, 1.0)
        acc = _accepts(m, d1, a0)
        assert acc == (not _exact_crosses(_coeffs(m, d1, a0))), (m, d1, a0)
        rejected += not acc
    assert rejected == 326  # measured (C.B.4)


@pytest.mark.slow
def test_R4_3_near_double_roots() -> None:
    """For random (m, a0), bisect d1 to the tangential (double-root) boundary of the exact
    decision, then perturb by relative 1e-15 ... 1e-6. Round 2 measured (C.B.4) 0 false accepts
    and 1 false reject, a form whose exact interior minimum is +2.25e-17 (t/c = 0.2 basis), where
    np.roots returned a complex pair with |Im| <= 1e-12 that the code counted as real; Windows
    arm64's LAPACK gave 2 false rejects. Within rounding of a double root that float decision
    is not determined by the polynomial (a coefficient change of u moves a double root by about
    √u), so the code now counts the roots exactly (Sturm, in rationals) and must agree with this
    oracle on every case."""
    rng = np.random.default_rng(3)
    false_accept = false_reject = cases = 0
    for _ in range(20):
        m, a0 = rng.uniform(0.35, 0.9), rng.uniform(0.1, 0.6)
        lo, hi = 0.01, 5.0
        blo = _exact_crosses(_coeffs(m, lo, a0))
        if blo == _exact_crosses(_coeffs(m, hi, a0)):
            continue
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            if _exact_crosses(_coeffs(m, mid, a0)) == blo:
                lo = mid
            else:
                hi = mid
            if hi - lo <= 4e-16 * hi:
                break
        cases += 1
        d1s = 0.5 * (lo + hi)
        for r in (0.0, 1e-15, -1e-15, 1e-14, -1e-14, 1e-13, -1e-13, 1e-12, -1e-12, 1e-10,
                  -1e-10, 1e-8, -1e-8, 1e-6, -1e-6):  # fmt: skip
            d1 = d1s * (1 + r)
            bad = _exact_crosses(_coeffs(m, d1, a0))
            acc = _accepts(m, d1, a0)
            false_accept += acc and bad
            false_reject += (not acc) and (not bad)
    assert (cases, false_accept, false_reject) == (9, 0, 0)


def test_R4_4_curvature_argument_holds() -> None:
    """The implementer's reason for positivity rather than 'no curvature reversal': the
    tabulated I = 9 forms at m = 0.5 and 0.6 have y'' > 0 on the front part. Measured on a dense
    grid (2e6 points; confirmed in exact arithmetic for the sign): max y'' = +0.0373 at
    x = 0.279 (m 0.5) and +0.0473 at x = 0.375 (m 0.6); every other tabulated form has y'' < 0
    on (0, 1); the aft parts never reverse."""
    reversed_forms = []
    for index in range(10):
        for m in (0.2, 0.3, 0.4, 0.5, 0.6):
            f = _RAW(0.2, float(index), m)
            a0, _, a2, a3 = f.a
            _, _, d2, d3 = f.d
            # front: 4 x^1.5 y'' = -a0 + 8 a2 s^3 + 24 a3 s^5, s = sqrt(x) in (0, sqrt(m))
            front = roots_open([-a0, 0.0, 0.0, 8 * a2, 0.0, 24 * a3], 0, math.sqrt(m)) > 0
            aft = max(2 * d2, 2 * d2 + 6 * d3 * (1 - m)) > 0
            if front or aft:
                reversed_forms.append((index, m, front, aft))
    assert reversed_forms == [(9, 0.5, True, False), (9, 0.6, True, False)]
