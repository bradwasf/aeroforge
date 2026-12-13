"""Rigorous range bounds and dimensional analysis for uncertainty-aware constraint expressions.

Interval evaluation
-------------------
Each input ``x_i`` with half-width ``u_i`` is the interval ``[x_i − u_i, x_i + u_i]``. The
expression is evaluated with interval arithmetic (Moore, Kearfott & Cloud, *Introduction to
Interval Analysis*, SIAM 2009, ch. 2–4; the inclusion property, Theorem 5.1 / "fundamental
theorem of interval analysis"): the result interval **contains every value the expression
takes over the input box**. It may be wider than the true range (the *dependency problem*:
``x*x`` over ``[−1, 1]`` gives ``[−1, 1]``, not ``[0, 1]``), never narrower, so a verdict from
it can be ``indeterminate`` where the truth is ``met``, but never a false ``met``/``violated``.

Endpoints are exact rationals (:class:`fractions.Fraction`; every float is one), so the input
box ``[x_i − u_i, x_i + u_i]`` and ``+ − × ÷`` and integer powers are evaluated exactly, with
no rounding at all. Rounding happens only where an exact rational result does not exist or
would grow too large, and it is always *outward* (lower ends down, upper ends up, by
``math.nextafter`` where the float result is not already on the safe side): ``sqrt`` (the
correctly rounded IEEE square root, direction checked exactly), endpoints above 4096 bits, the
float endpoints reported to clients, and non-integer powers, which use the platform ``pow``
widened by 4 ulp on each side (``pow`` is not required to be correctly rounded; common libms
are accurate to < 1 ulp). The verdict compares the exact margin endpoints with 0.

Rules: ``abs`` and even integer powers are evaluated exactly over intervals containing 0
(``[0, max(|lo|, |hi|)ⁿ]``), odd powers monotonically, ``min``/``max`` endpoint-wise. Division
by an interval containing 0, ``sqrt`` of an interval reaching below 0, a non-integer power of
an interval reaching ≤ 0 and a bound beyond the floating-point range raise :class:`Unbounded`,
which the caller reports as ``indeterminate``.

Dimensional analysis
--------------------
:func:`expression_dimension` propagates the unit dimension of every ``analysis.output``
(from the unit registry, :mod:`aeroforge.model.units`) through the expression tree: ``+``,
``−``, ``min``, ``max`` need equal dimensions; ``×``/``÷`` add/subtract exponents; ``x**n``
needs a constant exponent ``n`` (dimensionless) and integer resulting exponents; ``sqrt`` needs
even exponents. A bare number is a plain SI value (project convention: "bare numbers are
SI"), so in ``+``/``−``/``min``/``max`` it takes the other operand's dimension, and in ``×``/``÷``
it is dimensionless.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from aeroforge.model.aircraft import parse_expression
from aeroforge.model.units import DIMENSIONLESS, Dimension, si_unit_symbol

__all__ = [
    "Interval",
    "Unbounded",
    "UnitMismatch",
    "centred_halfwidth",
    "expression_dimension",
    "interval_evaluate",
]

_INF = math.inf
_MAX_INT_POWER = 64  # larger integer exponents are evaluated as general powers


class Unbounded(ArithmeticError):
    """The expression has no finite enclosure over the input box (pole, domain edge)."""


class UnitMismatch(ValueError):
    """The expression combines incompatible dimensions."""


# =========================================================================================
# directed rounding of exact rationals
# =========================================================================================
def _down(q: Fraction) -> float:
    """Largest float ≤ ``q`` (−inf/-max on overflow)."""
    try:
        f = float(q)  # correctly rounded (int/int true division)
    except OverflowError:
        return -_INF if q < 0 else math.nextafter(_INF, 0.0)
    if Fraction(f) > q:
        f = math.nextafter(f, -_INF)
    return f


def _up(q: Fraction) -> float:
    """Smallest float ≥ ``q`` (+inf/+max on overflow)."""
    try:
        f = float(q)
    except OverflowError:
        return _INF if q > 0 else math.nextafter(-_INF, 0.0)
    if Fraction(f) < q:
        f = math.nextafter(f, _INF)
    return f


def _q(x: float) -> Fraction:
    if not math.isfinite(x):
        raise Unbounded("an intermediate bound is infinite")
    return Fraction(x)


_MAX_BITS = 4096  # endpoint size cap: larger rationals are rounded outward to floats


def _cap_down(q: Fraction) -> Fraction:
    if q.numerator.bit_length() + q.denominator.bit_length() <= _MAX_BITS:
        return q
    return _q(_down(q))


def _cap_up(q: Fraction) -> Fraction:
    if q.numerator.bit_length() + q.denominator.bit_length() <= _MAX_BITS:
        return q
    return _q(_up(q))


@dataclass(frozen=True)
class Interval:
    """Closed interval ``[lo, hi]`` with exact rational endpoints (``lo ≤ hi``).

    ``+ − × ÷`` and integer powers are exact on the endpoints; ``sqrt``, non-integer powers
    and endpoints larger than the size cap are rounded outward to floating-point numbers.
    """

    lo: Fraction
    hi: Fraction

    def __post_init__(self) -> None:
        if self.lo > self.hi:
            raise Unbounded(f"invalid interval [{self.lo}, {self.hi}]")

    @staticmethod
    def around(x: float, u: float) -> Interval:
        """``[x − u, x + u]`` exactly (``u ≥ 0``; ``x``, ``u`` finite)."""
        if not (math.isfinite(x) and math.isfinite(u)) or u < 0:
            raise ValueError("input value and uncertainty must be finite, uncertainty ≥ 0")
        return Interval(_q(x) - _q(u), _q(x) + _q(u))

    @staticmethod
    def point(x: float) -> Interval:
        return Interval(_q(x), _q(x))

    @property
    def contains_zero(self) -> bool:
        return self.lo <= 0 <= self.hi

    def floats(self) -> tuple[float, float]:
        """Endpoints rounded outward to floats (raises :class:`Unbounded` on overflow)."""
        lo, hi = _down(self.lo), _up(self.hi)
        if not (math.isfinite(lo) and math.isfinite(hi)):
            raise Unbounded("the range bound overflows the floating-point range")
        return lo, hi

    # --- arithmetic ---------------------------------------------------------------------------
    def __neg__(self) -> Interval:
        return Interval(-self.hi, -self.lo)

    def __add__(self, o: Interval) -> Interval:
        return Interval(_cap_down(self.lo + o.lo), _cap_up(self.hi + o.hi))

    def __sub__(self, o: Interval) -> Interval:
        return Interval(_cap_down(self.lo - o.hi), _cap_up(self.hi - o.lo))

    def __mul__(self, o: Interval) -> Interval:
        ps = [a * b for a in (self.lo, self.hi) for b in (o.lo, o.hi)]
        return Interval(_cap_down(min(ps)), _cap_up(max(ps)))

    def __truediv__(self, o: Interval) -> Interval:
        if o.contains_zero:
            raise Unbounded("division by an interval containing zero")
        qs = [a / b for a in (self.lo, self.hi) for b in (o.lo, o.hi)]
        return Interval(_cap_down(min(qs)), _cap_up(max(qs)))

    def abs(self) -> Interval:
        if self.lo >= 0:
            return self
        if self.hi <= 0:
            return -self
        return Interval(Fraction(0), max(-self.lo, self.hi))

    def sqrt(self) -> Interval:
        if self.lo < 0:
            raise Unbounded("sqrt of an interval reaching below zero")

        def root(x: Fraction, upward: bool) -> Fraction:
            xf = _up(x) if upward else _down(x)  # monotone: round the argument the same way
            if not math.isfinite(xf):
                raise Unbounded("sqrt argument overflows")
            r = math.sqrt(xf)  # correctly rounded (IEEE 754); direction checked exactly
            sq = Fraction(r) ** 2
            if upward and sq < Fraction(xf):
                r = math.nextafter(r, _INF)
            if not upward and sq > Fraction(xf):
                r = math.nextafter(r, 0.0)
            return Fraction(r)

        return Interval(root(self.lo, False), root(self.hi, True))

    def int_pow(self, n: int) -> Interval:
        if n == 0:
            return Interval(Fraction(1), Fraction(1))
        if n < 0:
            return Interval(Fraction(1), Fraction(1)) / self.int_pow(-n)
        lo, hi = self.lo, self.hi
        if n % 2 == 1 or lo >= 0:
            return Interval(_cap_down(lo**n), _cap_up(hi**n))
        if hi <= 0:
            return Interval(_cap_down(hi**n), _cap_up(lo**n))
        return Interval(Fraction(0), _cap_up(max(-lo, hi) ** n))

    def pow(self, e: Interval) -> Interval:
        """General power ``self ** e``."""
        if e.lo == e.hi and e.lo.denominator == 1 and abs(e.lo) <= _MAX_INT_POWER:
            return self.int_pow(int(e.lo))
        if e.lo == e.hi == Fraction(1, 2):
            return self.sqrt()
        if self.lo <= 0:
            raise Unbounded("non-integer power of an interval reaching zero or below")
        # x**y for x > 0 is monotonic in x and in y separately: extremes at the corners.
        # The platform pow is not correctly rounded: widen each candidate by 4 ulp.
        los, his = [], []
        for a in (self.lo, self.hi):
            for b in (e.lo, e.hi):
                for af in {_down(a), _up(a)}:
                    for bf in {_down(b), _up(b)}:
                        try:
                            r = math.pow(af, bf)
                        except OverflowError:
                            r = _INF
                        lo_r, hi_r = r, r
                        for _ in range(4):
                            lo_r, hi_r = math.nextafter(lo_r, 0.0), math.nextafter(hi_r, _INF)
                        los.append(lo_r)
                        his.append(hi_r)
        lo_f, hi_f = min(los), max(his)
        if not math.isfinite(hi_f):
            raise Unbounded("power overflows the floating-point range")
        return Interval(Fraction(lo_f), Fraction(hi_f))


def _min(xs: list[Interval]) -> Interval:
    return Interval(min(x.lo for x in xs), min(x.hi for x in xs))


def _max(xs: list[Interval]) -> Interval:
    return Interval(max(x.lo for x in xs), max(x.hi for x in xs))


_FUNCS: dict[str, Callable[[list[Interval]], Interval]] = {
    "abs": lambda a: a[0].abs(),
    "sqrt": lambda a: a[0].sqrt(),
    "min": _min,
    "max": _max,
}


def interval_evaluate(expression: str, boxes: dict[str, Interval]) -> Interval:
    """Enclosure of ``expression`` over the box ``boxes`` (``analysis.output`` → interval).

    Raises :class:`Unbounded` if no finite enclosure exists and ``ValueError`` for an invalid
    expression (validated by :func:`aeroforge.model.aircraft.parse_expression`).
    """
    tree = parse_expression(expression)

    def ev(n: ast.AST) -> Interval:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return Interval.point(float(n.value))  # the float the nominal evaluation uses
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            return boxes[f"{n.value.id}.{n.attr}"]
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            match n.op:
                case ast.Add():
                    return a + b
                case ast.Sub():
                    return a - b
                case ast.Mult():
                    return a * b
                case ast.Div():
                    return a / b
                case ast.Pow():
                    return a.pow(b)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            return _FUNCS[n.func.id]([ev(a) for a in n.args])
        raise ValueError(f"cannot evaluate {type(n).__name__}")

    return ev(tree)


def centred_halfwidth(nominal: float, iv: Interval) -> float:
    """Smallest float ``h`` with ``[nominal − h, nominal + h] ⊇ iv`` (rounded upward)."""
    c = _q(nominal)
    h = _up(max(c - iv.lo, iv.hi - c, Fraction(0)))
    if not math.isfinite(h):
        raise Unbounded("the uncertainty overflows the floating-point range")
    return h


# =========================================================================================
# dimensions
# =========================================================================================
_Dim = Dimension | None  # None: a bare number (SI value of whatever it is combined with)


def _fmt(d: _Dim) -> str:
    return "a bare number" if d is None else repr(si_unit_symbol(d) or "1")


def _same(a: _Dim, b: _Dim, what: str) -> _Dim:
    if a is None:
        return b
    if b is None or a == b:
        return a
    raise UnitMismatch(f"cannot {what} {_fmt(a)} and {_fmt(b)}")


def _scale(d: Dimension, k: Fraction) -> Dimension:
    out = []
    for e in d:
        v = Fraction(e) * k
        if v.denominator != 1:
            raise UnitMismatch(f"{_fmt(d)} raised to {k} has a fractional dimension")
        out.append(int(v))
    return tuple(out)  # type: ignore[return-value]


def _constant_value(n: ast.AST) -> float | None:
    """Value of a sub-expression made only of numbers and operators (else None)."""
    try:
        if any(isinstance(x, ast.Attribute) for x in ast.walk(n)):
            return None
        from aeroforge.model.aircraft import _ALLOWED_FUNCS

        def ev(m: ast.AST) -> float:
            if isinstance(m, ast.Constant):
                return float(m.value)
            if isinstance(m, ast.UnaryOp):
                return -ev(m.operand) if isinstance(m.op, ast.USub) else ev(m.operand)
            if isinstance(m, ast.BinOp):
                a, b = ev(m.left), ev(m.right)
                ops: dict[type, Callable[[float, float], float]] = {
                    ast.Add: float.__add__, ast.Sub: float.__sub__, ast.Mult: float.__mul__,
                    ast.Div: float.__truediv__, ast.Pow: lambda x, y: float(x**y),
                }
                return ops[type(m.op)](a, b)
            if isinstance(m, ast.Call) and isinstance(m.func, ast.Name):
                return float(_ALLOWED_FUNCS[m.func.id](*(ev(a) for a in m.args)))
            raise ValueError
        return ev(n)
    except (ArithmeticError, ValueError, TypeError):
        return None


def expression_dimension(expression: str, dims: dict[str, Dimension]) -> Dimension | None:
    """Dimension of ``expression`` given each ``analysis.output``'s dimension.

    Returns ``None`` only for an expression without dimensional terms. Raises
    :class:`UnitMismatch` with a readable message when the expression is inconsistent.
    """
    tree = parse_expression(expression)

    def dim(n: ast.AST) -> _Dim:
        if isinstance(n, ast.Expression):
            return dim(n.body)
        if isinstance(n, ast.Constant):
            return None
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            return dims[f"{n.value.id}.{n.attr}"]
        if isinstance(n, ast.UnaryOp):
            return dim(n.operand)
        if isinstance(n, ast.BinOp):
            a, b = dim(n.left), dim(n.right)
            match n.op:
                case ast.Add():
                    return _same(a, b, "add")
                case ast.Sub():
                    return _same(a, b, "subtract")
                case ast.Mult():
                    if a is None and b is None:
                        return None
                    return tuple(x + y for x, y in zip(a or DIMENSIONLESS, b or DIMENSIONLESS,
                                                       strict=True))  # type: ignore[return-value]
                case ast.Div():
                    if a is None and b is None:
                        return None
                    return tuple(x - y for x, y in zip(a or DIMENSIONLESS, b or DIMENSIONLESS,
                                                       strict=True))  # type: ignore[return-value]
                case ast.Pow():
                    if b not in (None, DIMENSIONLESS):
                        raise UnitMismatch(f"an exponent must be dimensionless, not {_fmt(b)}")
                    if a is None or a == DIMENSIONLESS:
                        return a
                    k = _constant_value(n.right)
                    if k is None or not math.isfinite(k):
                        raise UnitMismatch(
                            f"{_fmt(a)} may only be raised to a constant number"
                        )
                    exp = Fraction(k).limit_denominator(1000)
                    if abs(float(exp) - k) > 1e-12 * max(1.0, abs(k)):
                        raise UnitMismatch(
                            f"{_fmt(a)} raised to {k!r} has a fractional dimension"
                        )
                    return _scale(a, exp)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            args = [dim(x) for x in n.args]
            if n.func.id == "abs":
                return args[0]
            if n.func.id == "sqrt":
                return None if args[0] is None else _scale(args[0], Fraction(1, 2))
            out: _Dim = None
            for d in args:
                out = _same(out, d, f"take {n.func.id}() of")
            return out
        raise ValueError(f"cannot analyse {type(n).__name__}")

    return dim(tree)
