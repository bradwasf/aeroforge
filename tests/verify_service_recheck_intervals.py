"""Independent re-check (PR #31, second round): D6 interval verdicts, D8 units, D11 limits.

Expectations and tolerances are written in ``validation/reports/service-verification.md`` §9.1
(R12–R15) before these tests were run.

Oracle (R12). The implementation evaluates with exact ``Fraction`` endpoints plus outward
float rounding for ``sqrt`` and non-integer powers. This oracle is independent of it: each
sample point of the input box is evaluated in ``decimal`` at 110 significant digits with
directed rounding (``ROUND_FLOOR`` for lower ends, ``ROUND_CEILING`` for upper ends) for
``+ − × ÷`` and integer powers. ``sqrt`` and non-integer ``**`` are computed round-half-even
at 110 digits and then widened by a relative 1e-100 on each side. CPython documents
``Decimal.sqrt`` as correctly rounded and non-integer ``power`` as "almost always correctly
rounded", so the widening covers a few units in the last of 110 digits, which is 10^90 times
smaller than one double ulp. The result is a rigorous enclosure of the exact real value at the
point, about 1e-100 wide. mpmath is not in the locked environment; ``decimal`` replaces it.

Pass rule: zero tolerance. The implementation's enclosure ``[lo, hi]`` must intersect the
oracle's point enclosure for every sampled point. A sound implementation always passes; an
error of one double ulp in the wrong direction is detected.
"""

from __future__ import annotations

import math
import re
import sys
import time
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Context, Decimal
from fractions import Fraction
from itertools import product

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.model.aircraft import Constraint, output_names
from aeroforge.model.units import unit_def
from aeroforge.service.constraint_math import (
    Interval,
    Unbounded,
    UnitMismatch,
    expression_dimension,
    interval_evaluate,
)
from aeroforge.service.service import evaluate_constraint

PREC = 110
DN = Context(prec=PREC, rounding=ROUND_FLOOR, Emax=10**6, Emin=-(10**6))
UP = Context(prec=PREC, rounding=ROUND_CEILING, Emax=10**6, Emin=-(10**6))
NE = Context(prec=PREC, rounding=ROUND_HALF_EVEN, Emax=10**6, Emin=-(10**6))
WIDEN = Decimal("1e-100")


class Undecided(Exception):
    """The oracle cannot decide at this point (e.g. a divisor enclosure straddles 0)."""


class DomainError(Exception):
    """The exact value at this point does not exist (pole, sqrt of a negative, ...)."""


# =========================================================================================
# oracle: point enclosures in decimal with directed rounding
# =========================================================================================
def _frac_to_dec(q: Fraction) -> tuple[Decimal, Decimal]:
    n, d = Decimal(q.numerator), Decimal(q.denominator)
    return DN.divide(n, d), UP.divide(n, d)


def _mul(a, b):
    lo = min(DN.multiply(x, y) for x in a for y in b)
    hi = max(UP.multiply(x, y) for x in a for y in b)
    return lo, hi


def _div(a, b):
    if b[0] <= 0 <= b[1]:
        if b[0] == 0 == b[1]:
            raise DomainError("division by exact zero")
        raise Undecided("divisor straddles zero")
    lo = min(DN.divide(x, y) for x in a for y in b)
    hi = max(UP.divide(x, y) for x in a for y in b)
    return lo, hi


def _widen(lo: Decimal, hi: Decimal):
    return (DN.subtract(lo, DN.multiply(abs(lo), WIDEN)),
            UP.add(hi, UP.multiply(abs(hi), WIDEN)))


def _ipow(a, n: int):
    if n == 0:
        return Decimal(1), Decimal(1)
    if n < 0:
        return _div((Decimal(1), Decimal(1)), _ipow(a, -n))
    r = (Decimal(1), Decimal(1))
    for _ in range(n):
        r = _mul(r, a)
    if n % 2 == 0 and a[0] < 0 < a[1]:
        r = (max(r[0], Decimal(0)), r[1])
    return r


def oracle(expr: str, point: dict[str, Fraction]) -> tuple[Decimal, Decimal]:
    """Rigorous ~1e-100-wide enclosure of the exact value of ``expr`` at ``point``."""
    import ast

    tree = ast.parse(expr, mode="eval")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            v = float(n.value)
            if not math.isfinite(v):
                raise DomainError("non-finite constant")
            return _frac_to_dec(Fraction(v))
        if isinstance(n, ast.Attribute):
            return _frac_to_dec(point[f"{n.value.id}.{n.attr}"])
        if isinstance(n, ast.UnaryOp):
            lo, hi = ev(n.operand)
            # copy_negate is exact (unary minus would round in the default 28-digit context)
            return (hi.copy_negate(), lo.copy_negate()) if isinstance(n.op, ast.USub) else (lo, hi)
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add):
                return DN.add(a[0], b[0]), UP.add(a[1], b[1])
            if isinstance(n.op, ast.Sub):
                return DN.subtract(a[0], b[1]), UP.subtract(a[1], b[0])
            if isinstance(n.op, ast.Mult):
                return _mul(a, b)
            if isinstance(n.op, ast.Div):
                return _div(a, b)
            if isinstance(n.op, ast.Pow):
                if b[0] == b[1] and b[0] == b[0].to_integral_value() and abs(b[0]) <= 64:
                    return _ipow(a, int(b[0]))
                if a[0] == 0 == a[1] and b[0] > 0:
                    return Decimal(0), Decimal(0)  # 0 ** y = 0 for y > 0 (Python agrees)
                if a[1] <= 0:
                    raise DomainError("non-integer power of a non-positive base")
                if a[0] <= 0:
                    raise Undecided("base straddles zero")
                cands = [NE.power(x, y) for x in a for y in b]
                return _widen(min(cands), max(cands))
        if isinstance(n, ast.Call):
            args = [ev(x) for x in n.args]
            f = n.func.id
            if f == "abs":
                lo, hi = args[0]
                if lo >= 0:
                    return lo, hi
                if hi <= 0:
                    return hi.copy_negate(), lo.copy_negate()
                return Decimal(0), max(lo.copy_negate(), hi)
            if f == "sqrt":
                lo, hi = args[0]
                if hi < 0:
                    raise DomainError("sqrt of a negative number")
                if lo < 0:
                    raise Undecided("sqrt argument straddles zero")
                return _widen(NE.sqrt(lo), NE.sqrt(hi))
            if f == "min":
                return min(x[0] for x in args), min(x[1] for x in args)
            if f == "max":
                return max(x[0] for x in args), max(x[1] for x in args)
        raise AssertionError(f"oracle cannot evaluate {ast.dump(n)}")

    return ev(tree)


def _consistent(iv: Interval, o: tuple[Decimal, Decimal]) -> bool:
    return not (Fraction(o[1]) < iv.lo or Fraction(o[0]) > iv.hi)


def test_oracle_self_check():
    """The oracle itself: known exact values and a known domain error."""
    o = oracle("sqrt(a.x)", {"a.x": Fraction(2)})
    assert Fraction(o[0]) ** 2 <= 2 <= Fraction(o[1]) ** 2
    assert Fraction(o[1]) - Fraction(o[0]) < Fraction(1, 10**90)
    o = oracle("-(a.x)", {"a.x": Fraction(2251822331683385, 2**51)})
    assert Fraction(o[0]) == Fraction(o[1]) == -Fraction(2251822331683385, 2**51)
    o = oracle("a.x ** 3 - 1 / a.x", {"a.x": Fraction(1, 3)})
    assert Fraction(o[0]) <= Fraction(1, 27) - 3 <= Fraction(o[1])
    assert Fraction(o[1]) - Fraction(o[0]) < Fraction(1, 10**90)
    with pytest.raises(DomainError):
        oracle("1 / a.x", {"a.x": Fraction(0)})
    # control: a deliberately inward-rounded enclosure is caught
    bad = Interval(Fraction(1), Fraction(math.nextafter(math.sqrt(2.0), 0.0)))
    assert not _consistent(bad, oracle("sqrt(a.x)", {"a.x": Fraction(2)}))


# =========================================================================================
# R12: random expression trees, inclusion property against the oracle
# =========================================================================================
LEAVES = ["a.x", "b.y", "0.5", "2", "3", "0.1", "1.5", "10", "7e-3"]
EXPONENTS = ["2", "3", "-1", "-2", "0.5", "1.5", "0.3", "2.5", "4", "b.y"]


@st.composite
def expressions(draw, depth=0):
    if depth >= 3 or draw(st.integers(0, 3)) == 0:
        return draw(st.sampled_from(LEAVES))
    kind = draw(st.sampled_from(["+", "-", "*", "/", "**", "abs", "sqrt", "min", "max", "neg"]))
    a = draw(expressions(depth + 1))
    if kind == "**":
        return f"({a}) ** ({draw(st.sampled_from(EXPONENTS))})"
    if kind in ("abs", "sqrt"):
        return f"{kind}({a})"
    if kind == "neg":
        return f"-({a})"
    b = draw(expressions(depth + 1))
    if kind in ("min", "max"):
        return f"{kind}({a}, {b})"
    return f"({a}) {kind} ({b})"


finite = st.floats(-6.0, 6.0, allow_nan=False, allow_infinity=False)
halfw = st.floats(0.0, 3.0, allow_nan=False, allow_infinity=False)
frac01 = st.fractions(min_value=0, max_value=1, max_denominator=997)

STATS = {"examples": 0, "unbounded": 0, "points": 0, "undecided": 0}


@settings(max_examples=1500, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])
@given(expressions(), finite, halfw, finite, halfw, frac01, frac01)
def test_enclosure_contains_exact_value_at_every_sampled_point(expr, x, ux, y, uy, t, s):
    if "a.x" not in expr and "b.y" not in expr:
        expr = f"({expr}) + a.x"
    try:
        output_names(expr)
    except ValueError:
        return  # over the size limits: rejected at validation, not evaluated
    box = {"a.x": Interval.around(x, ux), "b.y": Interval.around(y, uy)}
    STATS["examples"] += 1
    try:
        iv = interval_evaluate(expr, box)
    except Unbounded:
        STATS["unbounded"] += 1
        return  # reported "indeterminate": always sound
    ax, bx = box["a.x"].lo, box["a.x"].hi
    ay, by = box["b.y"].lo, box["b.y"].hi
    xs = [ax, bx, ax + t * (bx - ax), Fraction(x)]
    ys = [ay, by, ay + s * (by - ay), Fraction(y)]
    for px, py in product(xs, ys):
        STATS["points"] += 1
        try:
            o = oracle(expr, {"a.x": px, "b.y": py})
        except Undecided:
            STATS["undecided"] += 1
            continue
        except DomainError as e:
            pytest.fail(f"{expr}: finite enclosure {iv} but the box holds a point with no "
                        f"value ({e}) at a.x={px}, b.y={py}")
        assert _consistent(iv, o), (expr, float(px), float(py), iv.floats(), o)


def test_oracle_coverage_is_meaningful():
    """Guard against a vacuous property test: most sampled points must be decided."""
    if STATS["points"] == 0:
        pytest.skip("run together with the property test")
    decided = STATS["points"] - STATS["undecided"]
    print(f"\nR12 coverage: {STATS}")
    assert decided >= 0.9 * STATS["points"]
    assert STATS["examples"] - STATS["unbounded"] >= 300


WIDE = st.floats(-1e300, 1e300, allow_nan=False, allow_infinity=False, allow_subnormal=True)
WIDEU = st.floats(0.0, 1e300, allow_nan=False, allow_infinity=False, allow_subnormal=True)
RATIONAL = ["a.x * b.y - a.x", "(a.x - b.y) * (a.x + b.y)", "a.x / (b.y * b.y + 1)",
            "a.x ** 3 - 3 * a.x * b.y", "(a.x + 1e-300) * 1e300", "a.x * a.x * a.x * a.x"]


@settings(max_examples=600, deadline=None, derandomize=True)
@given(st.sampled_from(RATIONAL), WIDE, WIDEU, WIDE, WIDEU, frac01)
def test_rational_expressions_at_extreme_magnitudes(expr, x, ux, y, uy, t):
    """Huge, tiny and subnormal endpoints: exact Fraction oracle (no rounding at all)."""
    if not (math.isfinite(x - ux) and math.isfinite(x + ux) and math.isfinite(y - uy)
            and math.isfinite(y + uy)):
        return
    box = {"a.x": Interval.around(x, ux), "b.y": Interval.around(y, uy)}
    try:
        iv = interval_evaluate(expr, box)
    except Unbounded:
        return
    bx = box["a.x"]
    by = box["b.y"]
    for px, py in product([bx.lo, bx.hi, bx.lo + t * (bx.hi - bx.lo)], [by.lo, by.hi]):
        o = oracle(expr, {"a.x": px, "b.y": py})
        assert _consistent(iv, o), (expr, x, ux, y, uy)
    try:
        lo, hi = iv.floats()
    except Unbounded:  # reported as indeterminate; only legitimate beyond the double range
        assert max(abs(iv.lo), abs(iv.hi)) > Fraction(sys.float_info.max)
        return
    assert lo <= hi and math.isfinite(lo) and math.isfinite(hi)
    assert Fraction(lo) <= iv.lo and Fraction(hi) >= iv.hi  # floats rounded outward


# =========================================================================================
# R12 end to end: evaluate_constraint verdicts never contradict the oracle
# =========================================================================================
def _inp(name, value, u):
    return {"name": name, "value": value, "total_uncertainty": u, "provenance": "analytical",
            "validity": "unvalidated"}


@settings(max_examples=600, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow])
@given(expressions(), finite, halfw, finite, halfw, st.sampled_from(["<=", ">="]),
       st.floats(-20, 20, allow_nan=False), frac01)
def test_verdicts_never_contradict_the_oracle(expr, x, ux, y, uy, comp, bound, t):
    if "a.x" not in expr or "b.y" not in expr:
        expr = f"({expr}) + 0 * a.x + 0 * b.y"
    try:
        c = Constraint(expression=expr, comparator=comp, bound=bound)
    except ValueError:
        return
    r = evaluate_constraint(c, [_inp("a.x", x, ux), _inp("b.y", y, uy)])
    if r["status"] not in ("met", "violated"):
        return
    assert r["basis"] == "within_uncertainty"
    b = Fraction(bound)
    ax, bx = Fraction(x) - Fraction(ux), Fraction(x) + Fraction(ux)
    ay, by = Fraction(y) - Fraction(uy), Fraction(y) + Fraction(uy)
    for px, py in product([ax, bx, ax + t * (bx - ax)], [ay, by, ay + t * (by - ay)]):
        try:
            lo, hi = oracle(expr, {"a.x": px, "b.y": py})
        except Undecided:
            continue
        except DomainError as e:
            pytest.fail(f"{expr} {comp} {bound}: {r['status']} although the box holds a "
                        f"point with no value ({e})")
        lo, hi = Fraction(lo), Fraction(hi)
        ok = (hi <= b) if comp == "<=" else (lo >= b)
        bad = (lo > b) if comp == "<=" else (hi < b)
        if r["status"] == "met":
            assert not bad, (expr, comp, bound, x, ux, y, uy, float(px), float(py))
        else:
            assert not ok, (expr, comp, bound, x, ux, y, uy, float(px), float(py))


# =========================================================================================
# R13: verdicts at the boundary
# =========================================================================================
ONE_UP = math.nextafter(1.0, math.inf)
ONE_DN = math.nextafter(1.0, -math.inf)
SQRT2_F = math.sqrt(2.0)  # 1.4142135623730951 > √2 (exact check in the test below)


@pytest.mark.parametrize("expr,comp,bound,boxes,expected", [
    # margin [0, 1]: touches 0 from above → met (≤ is inclusive)
    ("a.x", "<=", 1.0, [(0.5, 0.5)], {"met"}),
    # margin [-1, 0]: hi == 0 → indeterminate (met only at x = 1)
    ("a.x", ">=", 1.0, [(0.5, 0.5)], {"indeterminate"}),
    # one ulp above the box top → violated everywhere
    ("a.x", ">=", ONE_UP, [(0.5, 0.5)], {"violated"}),
    # one ulp below the box top → indeterminate
    ("a.x", "<=", ONE_DN, [(0.5, 0.5)], {"indeterminate"}),
    # float semantics: 0.1 + 0.2 (exact sum of the doubles) exceeds the double 0.3
    ("a.x", "<=", 0.3, [(0.1, 0.2)], {"indeterminate"}),
    # dependency problem: x*x over [-1, 1] encloses as [-1, 1] → indeterminate, never violated
    ("a.x * a.x", ">=", 0.0, [(0.0, 1.0)], {"indeterminate"}),
    ("a.x ** 2", ">=", 0.0, [(0.0, 1.0)], {"met"}),
    ("a.x - a.x", "<=", 0.0, [(1.0, 1.0)], {"indeterminate"}),
    # sqrt: exact at perfect squares; √2 vs its rounded-up double
    ("sqrt(a.x)", ">=", 2.0, [(4.0, 0.0)], {"met"}),
    ("sqrt(a.x)", "<=", SQRT2_F, [(2.0, 0.0)], {"met"}),
    ("sqrt(a.x)", ">=", SQRT2_F, [(2.0, 0.0)], {"violated", "indeterminate"}),
    # domain edges: never met
    ("1 / a.x", "<=", 1e9, [(1.0, 1.0)], {"indeterminate"}),
    ("sqrt(a.x)", ">=", -1.0, [(0.0, 1e-300)], {"indeterminate"}),
    ("a.x ** 1.5", ">=", 0.0, [(0.0, 0.0)], {"indeterminate"}),
    ("a.x ** 0.5", ">=", 0.0, [(0.0, 0.0)], {"met"}),
    # non-finite constant inside the expression
    ("min(a.x, 1e309)", "<=", 10.0, [(1.0, 0.1)], {"indeterminate", "error"}),
    # tiny bound differences decided exactly
    ("a.x + b.y", "<=", 0.30000000000000004, [(0.1, 0.0), (0.2, 0.0)], {"met"}),
    ("a.x + b.y", "<=", 0.3, [(0.1, 0.0), (0.2, 0.0)], {"violated"}),
])
def test_boundary_verdicts(expr, comp, bound, boxes, expected):
    names = sorted(output_names(expr))
    c = Constraint(expression=expr, comparator=comp, bound=bound)
    r = evaluate_constraint(c, [_inp(n, x, u) for n, (x, u) in zip(names, boxes, strict=True)])
    assert r["status"] in expected, r


def test_sqrt2_double_is_above_sqrt2():
    """Fact used above: (1.4142135623730951)^2 > 2 exactly."""
    assert Fraction(SQRT2_F) ** 2 > 2


@pytest.mark.parametrize("u", [math.inf, math.nan, -0.1])
def test_bad_uncertainties_are_errors_not_verdicts(u):
    c = Constraint(expression="a.x", comparator="<=", bound=10.0)
    r = evaluate_constraint(c, [_inp("a.x", 1.0, u)])
    assert r["status"] == "error", r


def test_reported_intervals_contain_the_exact_enclosure_and_the_nominal():
    c = Constraint(expression="a.x * b.y + 1 / b.y", comparator=">=", bound=0.0)
    r = evaluate_constraint(c, [_inp("a.x", 0.1, 0.3), _inp("b.y", 3.0, 0.7)])
    box = {"a.x": Interval.around(0.1, 0.3), "b.y": Interval.around(3.0, 0.7)}
    iv = interval_evaluate(c.expression, box)
    lo, hi = r["value"]["interval"]
    assert Fraction(lo) <= iv.lo and Fraction(hi) >= iv.hi
    v, h = r["value"]["value"], r["value"]["uncertainty"]
    assert Fraction(v) - Fraction(h) <= iv.lo and Fraction(v) + Fraction(h) >= iv.hi
    mlo, mhi = r["margin"]["interval"]
    assert Fraction(mlo) <= iv.lo - 0 and Fraction(mhi) >= iv.hi - 0  # bound 0: same
    assert r["method"] == "interval_arithmetic"
    assert "not a bound" in r["linearised_estimate"]["label"]


# =========================================================================================
# R14: report display of enclosures
# =========================================================================================
@pytest.mark.xfail(strict=True, reason="RS3: report prints enclosure endpoints with %.6g "
                   "round-to-nearest, so the printed 'enclosure' can be narrower than the "
                   "real one (report.py _cq/_fmt)")
def test_printed_enclosure_is_not_narrower_than_the_real_one():
    from aeroforge.service.report import _cq

    c = Constraint(expression="a.x", comparator="<=", bound=0.3)
    r = evaluate_constraint(c, [_inp("a.x", 0.1, 0.2)])
    assert r["status"] == "indeterminate"
    true_lo, true_hi = r["value"]["interval"]
    text = _cq(r, "value")
    m = re.search(r"enclosure \[([^,]+), ([^\]]+)\]", text)
    assert m, text
    shown_lo, shown_hi = float(m.group(1)), float(m.group(2))
    # an enclosure may be printed wider, never narrower
    assert shown_lo <= true_lo and shown_hi >= true_hi, (text, true_lo, true_hi)


# =========================================================================================
# R15 (D8): compound-expression dimensions
# =========================================================================================
M = unit_def("m").dim
KG = unit_def("kg").dim
ONE = unit_def("1").dim
DIMS = {"n.span": M, "n.area": tuple(2 * e for e in M), "n.mass": KG,
        "n.load": tuple(k - 2 * m for k, m in zip(KG, M, strict=True)), "n.ratio": ONE}


@pytest.mark.parametrize("expr", [
    "min(n.area, n.load)", "max(n.span, n.mass)", "abs(n.area - n.load)",
    "n.span * 0 + n.mass", "n.span ** n.ratio", "n.ratio ** n.span", "n.area ** (1/3)",
    "n.area ** 0.25", "sqrt(sqrt(n.area))", "sqrt(n.span)", "n.span ** 2 ** 0.5",
    "n.span + n.area / n.span + n.mass",
])
def test_inconsistent_compound_dimensions_are_rejected(expr):
    with pytest.raises(UnitMismatch):
        expression_dimension(expr, DIMS)


@pytest.mark.parametrize("expr,dim", [
    ("sqrt(n.area) + n.span", M), ("n.area ** 0.5 + n.span", M), ("max(n.span, 3)", M),
    ("n.span ** -1 * n.span", ONE), ("n.load * n.area / n.mass", ONE),
    ("min(n.area / n.span, n.span, 2)", M),
])
def test_consistent_compound_dimensions_are_accepted(expr, dim):
    assert expression_dimension(expr, DIMS) == dim


# =========================================================================================
# R15 (D11): size limits and pathological-but-valid expressions are contained
# =========================================================================================
def test_size_limits_hold_at_and_beyond_the_edge():
    from aeroforge.model.aircraft import (
        MAX_EXPRESSION_CHARS,
        MAX_EXPRESSION_DEPTH,
    )

    deep_ok = "-" * (MAX_EXPRESSION_DEPTH - 10) + "a.x"
    output_names(deep_ok)
    with pytest.raises(ValueError):
        output_names("-" * (MAX_EXPRESSION_DEPTH + 5) + "a.x")
    with pytest.raises(ValueError):
        output_names("a.x" + " + 1" * (MAX_EXPRESSION_CHARS // 4 + 1))
    with pytest.raises(ValueError):
        output_names("+".join(["a.x"] * 300))  # > 400 nodes
    with pytest.raises(ValueError):
        output_names("max(" + ", ".join(["a.x"] * 65) + ")")  # arity cap


@pytest.mark.parametrize("expr", ["a.x + 9 ** 9 ** 9", "a.x * 10 ** 400", "a.x ** 1e308",
                                  "(a.x ** 64) ** 64 ** 64", "a.x / 0", "sqrt(-1) + a.x"])
def test_pathological_expressions_give_error_or_indeterminate(expr):
    c = Constraint(expression=expr, comparator="<=", bound=1.0)
    r = evaluate_constraint(c, [_inp("a.x", 3.0, 0.5)])
    assert r["status"] in ("error", "indeterminate"), r


def test_worst_case_valid_expression_evaluates_quickly():
    """Tolerance (stated before running): < 5 s on this machine for a 400-node-budget
    expression designed to grow exact rationals (repeated ^64 and division by 3)."""
    term = "(a.x / 3) ** 64"
    expr = "max(" + ", ".join([term] * 30) + ")"
    output_names(expr)
    c = Constraint(expression=expr, comparator="<=", bound=1.0)
    t0 = time.perf_counter()
    r = evaluate_constraint(c, [_inp("a.x", 1.0 / 3.0, 0.1)])
    dt = time.perf_counter() - t0
    print(f"\nworst-case expression: {dt:.3f} s, status {r['status']}")
    assert dt < 5.0
    assert r["status"] in ("met", "violated", "indeterminate")


def test_oracle_detects_a_one_ulp_inward_sqrt(monkeypatch):
    """Control: an Interval.sqrt that rounds to nearest instead of outward (≤ 1 ulp inward)
    must be caught by the same consistency rule the property test uses."""
    from aeroforge.service import constraint_math as CM

    def nearest(self):
        return CM.Interval(Fraction(math.sqrt(float(self.lo))), Fraction(math.sqrt(float(self.hi))))

    monkeypatch.setattr(CM.Interval, "sqrt", nearest)
    box = {"a.x": Interval.around(0.5, 0.0)}
    iv = interval_evaluate("sqrt(a.x)", box)
    assert not _consistent(iv, oracle("sqrt(a.x)", {"a.x": Fraction(0.5)}))
