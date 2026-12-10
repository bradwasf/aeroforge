"""Exact rational frequency-domain analysis of SISO loops of order ``n <= 20`` (DECISIONS D-041).

Every binary64 number is a rational, so a loop handed in as binary64 matrices ``(A, B, C, D)``
or binary64 transfer-function coefficients has an exact rational transfer function. For loops
of order ``n <= EXACT_MAX_STATES`` this module computes crossovers, margins, closed-loop
stability and the H-infinity peaks of that exact transfer function with integer arithmetic
only (Python integers; no floating-point step decides a sign). "Exact" refers to the binary64
data handed in. Rounding that happened upstream (e.g. a float TF-to-SS conversion) is a
modelling error and outside this computation.

Transfer function
-----------------
* State space: entries are scaled by a common power of two to integers (exact). The
  characteristic polynomials ``chi_A`` and ``chi_{A - BC}`` are computed by Berkowitz's
  division-free algorithm [BERKOWITZ1984] in integer arithmetic. By the matrix determinant
  lemma, ``det(sI - A + BC) = det(sI - A) (1 + C (sI - A)^-1 B)``, so
  ``L = D + (chi_{A-BC} - chi_A) / chi_A``.
* Transfer function: the binary64 coefficients are used as given (no realisation).
* Common factors of numerator and denominator (hidden modes) are cancelled by an exact gcd;
  they are kept for the closed-loop stability test (internal stability).

Boundary polynomials
--------------------
Continuous loops use ``s = j v`` with ``v = w``. Discrete loops use the bilinear map
``z = (1 + w')/(1 - w')`` with ``w' = j v``, ``v = tan(w dt / 2)``: a polynomial ``P(z)`` of
degree ``<= m`` becomes ``P_b(w') = sum c_i (1 + w')^i (1 - w')^(m - i)`` (integer
coefficients), with the same ratio ``N/Dn``. ``v = 0`` is ``z = 1`` and ``v -> inf`` is
``z = -1`` (the Nyquist frequency). For a real polynomial ``P(j v) = E(x) + j v O(x)`` with
``x = v^2``. With ``N = E_N + j v O_N`` and ``Dn = E_D + j v O_D``:

* gain crossings: positive roots of odd multiplicity of ``F = E_N^2 + x O_N^2 - E_D^2 - x O_D^2``
  (``|L|^2 - 1`` times ``|Dn|^2``);
* phase crossings: positive roots of odd multiplicity of ``H = O_N E_D - E_N O_D``
  (``Im(N conj Dn) = v H``) at which ``R = E_N E_D + x O_N O_D`` (``Re(N conj Dn)``) is
  negative. Roots common to ``H`` and ``R`` (``L = 0`` or a pole on the boundary) are removed
  first by exact division.
* ``v = 0`` and (discrete) ``z = -1`` are phase crossings when ``L`` is finite, real and
  negative there (the module's convention); boundary poles are excluded (Nyquist indentation).

Real roots
----------
Square-free decomposition by Yun's algorithm [YUN1976] (integer arithmetic, exact division);
when ``gcd(f, f')`` is proven constant by a modular test, ``f`` is used as is. The modular
test is proven: if a prime ``p`` does not divide the leading coefficient of ``f`` and
``gcd(f mod p, g mod p)`` is constant, then ``gcd(f, g)`` over ``Q`` is constant, because the
primitive integer gcd ``h`` divides ``f`` and ``g`` with ``p`` not dividing its leading
coefficient, so ``h mod p`` has the same degree and divides both reductions. Positive real roots
of each square-free factor are isolated by the Descartes / Vincent-Collins-Akritas bisection
[COLLINS-AKRITAS1976] on ``(0, B)``, ``B`` a power-of-two Cauchy bound, and refined by exact
bisection. Roots of even multiplicity of ``F`` (``|L|`` touching 1) or of ``H`` with ``R < 0``
(``L`` touching the negative real axis), ``F = 0`` identically (all-pass ``|L| = 1``) and
``H = 0`` identically (``L`` real on the whole boundary) are *degenerate*: the crossing set
changes under an arbitrarily small perturbation of the data, so the margin is not a continuous
function of the model there. They are flagged ``crossing_unresolved`` (severity error,
``reason`` ``tangency`` / ``identically_one`` / ``identically_real``) and not reported as
crossings.

Margins
-------
Each crossing is bracketed by an isolating interval ``[a, b]`` in ``x``. ``R``, ``H`` and
``|Dn|^2`` are enclosed on it by exact interval evaluation (``x >= 0``: positive and negative
coefficients take their extremes at opposite ends). GM ``= |Dn|^2 / (-R)`` at a phase
crossing, so its interval is an exact rational enclosure rounded outwards (proven). PM
``= atan2(-v H, -R)`` at a gain crossing: the enclosure of ``(-R, -v H)`` is exact, the angle
of its corners is evaluated in binary64 and the interval widened by ``1e-12`` deg for the
rounding of ``atan2`` (libm accuracy is assumed, not proven). The frequency bracket is
``sqrt`` of ``[a, b]`` rounded outwards (continuous, proven), or ``2 atan(sqrt x)/dt`` widened
by 4 ulps (discrete; libm ``atan`` assumed).

Stability and H-infinity peaks
------------------------------
Closed-loop stability: the closed-loop characteristic polynomial ``hidden * (N + Dn)`` is
tested with the Routh array in exact rational arithmetic (continuous; a zero in the first
column means not strictly stable) or, for discrete loops, after the bilinear map (a degree
drop means a root at ``z = -1``) [HURWITZ1895].

Peaks ``sup |P/Q|`` on the boundary (``Q`` without boundary roots): ``|P/Q|^2 = U(x)/V(x)``.
The level-set iteration of Bruinsma & Steinbuch [BRUINSMA-STEINBUCH1990] is carried out
exactly: for a level ``g`` the polynomial ``g V - U`` is tested for positive real roots of odd
multiplicity (Descartes' rule of signs, then exact isolation); ``U/V`` is evaluated exactly at
the midpoints of the intervals where ``g V - U < 0``, and the largest value becomes the new
lower bound. The iteration stops when ``g = best (1 + 2 rtol)^2`` has no such root, which
proves ``U/V <= g`` on the whole boundary (``x = 0`` and ``x -> inf`` are compared directly).
``value = sqrt(best)`` rounded down is attained at an exact boundary point; ``upper =
sqrt(g)`` rounded up is a proven upper bound.

References: [BERKOWITZ1984], [YUN1976], [COLLINS-AKRITAS1976], [HURWITZ1895],
[BRUINSMA-STEINBUCH1990] in SOURCES.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import numpy as np

#: Largest loop order (state dimension / denominator degree) handled exactly (D-041).
EXACT_MAX_STATES = 20

Poly = list[int]  # integer coefficients, lowest degree first; [] is the zero polynomial

_PRIMES = ((1 << 61) - 1, (1 << 31) - 1, 1_000_000_007, 998_244_353)
#: PM intervals are widened by this (deg) for the binary64 atan2 / degrees conversion.
_PM_ROUND_DEG = 1e-12


# -----------------------------------------------------------------------------------
# integer polynomials
# -----------------------------------------------------------------------------------
def _trim(p: Poly) -> Poly:
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def _add(p: Poly, q: Poly) -> Poly:
    if len(p) < len(q):
        p, q = q, p
    r = list(p)
    for i, c in enumerate(q):
        r[i] += c
    return _trim(r)


def _sub(p: Poly, q: Poly) -> Poly:
    return _add(p, [-c for c in q])


def _mul(p: Poly, q: Poly) -> Poly:
    if not p or not q:
        return []
    r = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        if a:
            for j, b in enumerate(q):
                if b:
                    r[i + j] += a * b
    return _trim(r)


def _scale(p: Poly, c: int) -> Poly:
    return _trim([c * a for a in p])


def _deriv(p: Poly) -> Poly:
    return _trim([i * p[i] for i in range(1, len(p))])


def _content(p: Poly) -> int:
    return math.gcd(*p) if p else 0


def _prim(p: Poly) -> Poly:
    g = _content(p)
    return [c // g for c in p] if g > 1 else list(p)


def _normal(p: Poly) -> Poly:
    p = _prim(_trim(p))
    return [-c for c in p] if p and p[-1] < 0 else p


def _hval(p: Poly, num: int, den: int) -> int:
    """``den^deg(p) * p(num/den)`` (exact integer, ``den > 0``)."""
    d = len(p) - 1
    if d < 0:
        return 0
    acc = p[d]
    dp = 1
    for i in range(d - 1, -1, -1):
        dp *= den
        acc = acc * num + p[i] * dp
    return acc


def _sign(v: int | Fraction) -> int:
    return (v > 0) - (v < 0)


def _sign_at(p: Poly, x: Fraction) -> int:
    return _sign(_hval(p, x.numerator, x.denominator))


def _fval(p: Poly, x: Fraction) -> Fraction:
    if not p:
        return Fraction(0)
    return Fraction(_hval(p, x.numerator, x.denominator), x.denominator ** (len(p) - 1))


def _ieval(p: Poly, a: Fraction, b: Fraction) -> tuple[Fraction, Fraction]:
    """Exact enclosure of ``p`` on ``[a, b]`` with ``0 <= a <= b``."""
    lo = hi = Fraction(0)
    pa = pb = Fraction(1)
    for c in p:
        if c > 0:
            lo += c * pa
            hi += c * pb
        elif c < 0:
            lo += c * pb
            hi += c * pa
        pa *= a
        pb *= b
    return lo, hi


def _cval(p: Poly, re: Fraction, im: Fraction) -> tuple[Fraction, Fraction]:
    """``p(re + j im)`` in exact rational arithmetic."""
    ar = ai = Fraction(0)
    for c in reversed(p):
        ar, ai = ar * re - ai * im + c, ar * im + ai * re
    return ar, ai


def _pmod_gcd_deg(f: Poly, g: Poly, prime: int) -> int:
    a = _trim([c % prime for c in f])
    b = _trim([c % prime for c in g])
    while b:
        inv = pow(b[-1], prime - 2, prime)
        db = len(b) - 1
        while a and len(a) - 1 >= db:
            q = a[-1] * inv % prime
            sh = len(a) - 1 - db
            for i, c in enumerate(b):
                a[sh + i] = (a[sh + i] - q * c) % prime
            a = _trim(a)
        a, b = b, a
    return len(a) - 1


def _coprime(f: Poly, g: Poly) -> bool:
    """``True`` only if ``gcd(f, g)`` over Q is proven constant (modular test, module doc)."""
    if not f or not g:
        return False
    for p in _PRIMES:
        if f[-1] % p or g[-1] % p:
            if _pmod_gcd_deg(f, g, p) == 0:
                return True
    return False


def _prem(f: Poly, g: Poly) -> Poly:
    r = list(f)
    dg = len(g) - 1
    lg = g[-1]
    while r and len(r) - 1 >= dg:
        lr = r[-1]
        sh = len(r) - 1 - dg
        r = [c * lg for c in r]
        for i, c in enumerate(g):
            r[sh + i] -= lr * c
        r = _trim(r)
    return r


def _gcd(f: Poly, g: Poly) -> Poly:
    """Primitive gcd over Z (positive leading coefficient); primitive PRS."""
    a, b = _prim(_trim(f)), _prim(_trim(g))
    if len(a) < len(b):
        a, b = b, a
    if not a:
        return []
    if b and _coprime(a, b):
        return [1]
    while b:
        r = _prem(a, b)
        a, b = b, (_prim(r) if r else [])
    return _normal(a)


def _div(f: Poly, g: Poly) -> Poly:
    """Exact quotient ``f / g`` for primitive ``g`` dividing ``f`` (Gauss: it is in Z[x])."""
    r = list(f)
    dg = len(g) - 1
    q = [0] * max(len(f) - dg, 0)
    while r and len(r) - 1 >= dg:
        sh = len(r) - 1 - dg
        c, rem = divmod(r[-1], g[-1])
        if rem:
            raise ArithmeticError("inexact polynomial division")
        q[sh] = c
        for i, gc in enumerate(g):
            r[sh + i] -= c * gc
        r = _trim(r)
    if r:
        raise ArithmeticError("inexact polynomial division")
    return _trim(q)


def _sqf(f: Poly) -> list[tuple[int, Poly]]:
    """Square-free decomposition ``f = c prod a_i^i`` (Yun), as ``[(i, a_i)]`` with deg >= 1."""
    f = _trim(f)
    if len(f) <= 1:
        return []
    df = _deriv(f)
    if _coprime(f, df):
        return [(1, f)]
    a0 = _gcd(f, df)
    b, c = _div(f, a0), _div(df, a0)
    d = _sub(c, _deriv(b))
    out: list[tuple[int, Poly]] = []
    i = 1
    while len(b) > 1:
        a = _gcd(b, d) if d else _normal(b)
        b, c = _div(b, a), (_div(d, a) if d else [])
        if len(a) > 1:
            out.append((i, a))
        d = _sub(c, _deriv(b))
        i += 1
    return out


def _common(ev: Poly, od: Poly) -> Poly:
    """Polynomial whose roots are the common roots of ``ev`` and ``od`` (``[1]`` if none)."""
    if not ev:
        return _normal(od) if od else []
    if not od:
        return _normal(ev)
    return [1] if _coprime(ev, od) else _gcd(ev, od)


def _boundary_roots(ev: Poly, od: Poly) -> list[Root]:
    """Positive ``x`` with ``ev(x) = od(x) = 0`` (boundary roots of ``ev + j v od``)."""
    g = _strip0(_common(ev, od))
    return [r for _m, f in _sqf(g) for r in isolate_positive(f)] if len(g) > 1 else []


def _strip0(p: Poly) -> Poly:
    p = _trim(p)
    k = 0
    while k < len(p) and p[k] == 0:
        k += 1
    return p[k:]


# -----------------------------------------------------------------------------------
# real root isolation (Descartes / VCA bisection) and refinement
# -----------------------------------------------------------------------------------
def _var(seq: Poly) -> int:
    v, last = 0, 0
    for c in seq:
        if c:
            if last and (c > 0) != (last > 0):
                v += 1
            last = c
    return v


def _taylor1(p: Poly) -> Poly:
    """Coefficients of ``p(y + 1)``."""
    c = list(p)
    d = len(c) - 1
    for i in range(d):
        for k in range(d - 1, i - 1, -1):
            c[k] += c[k + 1]
    return c


def _var01(p: Poly) -> int:
    """Descartes bound on the number of roots of ``p`` in the open interval ``(0, 1)``."""
    return _var(_taylor1(p[::-1]))


def _div_y_minus_1(p: Poly) -> Poly:
    d = len(p) - 1
    s = [0] * d
    acc = 0
    for k in range(d, 0, -1):
        acc += p[k]
        s[k - 1] = acc
    if acc + p[0] != 0:
        raise ArithmeticError("y = 1 is not a root")
    return s


def _affine(p: Poly, a: Fraction, w: Fraction) -> Poly:
    """Integer coefficients proportional (positive factor) to ``p(a + w y)``."""
    den = math.lcm(a.denominator, w.denominator)
    A, W = a.numerator * (den // a.denominator), w.numerator * (den // w.denominator)
    d = len(p) - 1
    q: Poly = [p[d]] if d >= 0 else []
    pw = 1
    for i in range(d - 1, -1, -1):
        pw *= den
        # q <- q * (A + W y) + p_i den^(d - i)
        nq = [0] * (len(q) + 1)
        for k, c in enumerate(q):
            nq[k] += c * A
            nq[k + 1] += c * W
        nq[0] += p[i] * pw
        q = nq
    return q


class Root:
    """An isolated real root of a square-free integer polynomial, ``lo <= root <= hi``.

    ``q`` is the polynomial in local coordinates ``y`` on the isolating interval
    ``x = a + w y``, ``y in (0, 1)``, with ``q(0) != 0`` and ``q(1) != 0`` (one simple root);
    the current bracket is ``y in [lo_n, hi_n] / 2^k``. ``q is None`` for an exact root.
    """

    __slots__ = ("a", "hi_n", "k", "lo_n", "q", "s0", "w")

    def __init__(self, a: Fraction, w: Fraction, q: Poly | None) -> None:
        self.a, self.w, self.q = a, w, q
        self.lo_n, self.hi_n, self.k = 0, 1, 0
        self.s0 = _sign(q[0]) if q else 0

    @property
    def exact(self) -> bool:
        return self.q is None

    @property
    def lo(self) -> Fraction:
        return self.a + self.w * Fraction(self.lo_n, 1 << self.k)

    @property
    def hi(self) -> Fraction:
        return self.a + self.w * Fraction(self.hi_n, 1 << self.k)

    def bisect(self) -> None:
        """Halve the bracket (exact sign of ``q`` at the midpoint)."""
        if self.q is None:
            return
        self.k += 1
        self.lo_n *= 2
        self.hi_n *= 2
        m = self.lo_n + 1
        v = _hval(self.q, m, 1 << self.k)
        if v == 0:
            self.a = self.a + self.w * Fraction(m, 1 << self.k)
            self.w = Fraction(0)
            self.q = None
            self.lo_n, self.hi_n, self.k = 0, 0, 0
            return
        if (v > 0) == (self.s0 > 0):
            self.lo_n = m
        else:
            self.hi_n = m

    def refine(self, rel: Fraction) -> Root:
        """Bisect until ``hi - lo <= rel * lo`` (or the root is found exactly)."""
        for _ in range(4000):
            if self.q is None:
                break
            lo = self.lo
            if lo > 0 and self.hi - lo <= rel * lo:
                break
            self.bisect()
        return self


def _cauchy_exp(p: Poly) -> int:
    """``k`` with every root of ``p`` below ``2^k`` in modulus (Cauchy bound)."""
    bl = abs(p[-1]).bit_length()
    m = max((abs(c).bit_length() - bl + 1 for c in p[:-1] if c), default=0)
    return max(m, 0) + 1


def isolate_positive(p: Poly) -> list[Root]:
    """Positive real roots of a square-free ``p`` with ``p(0) != 0``, sorted, isolated."""
    p = _trim(p)
    if len(p) <= 1 or _var(p) == 0:
        return []
    k = _cauchy_exp(p)
    stack: list[tuple[Poly, Fraction, Fraction]] = [
        ([c << (k * i) for i, c in enumerate(p)], Fraction(0), Fraction(1 << k))]
    out: list[Root] = []
    while stack:
        q, a, w = stack.pop()
        if len(q) <= 1:
            continue
        v = _var01(q)
        if v == 0:
            continue
        if v == 1:
            out.append(Root(a, w, q))
            continue
        d = len(q) - 1
        ql = [c << (d - i) for i, c in enumerate(q)]  # 2^d q(y/2)
        qr = _taylor1(ql)  # 2^d q((y + 1)/2)
        h = w / 2
        if qr[0] == 0:  # the midpoint is a root
            out.append(Root(a + h, Fraction(0), None))
            qr = qr[1:]
            ql = _div_y_minus_1(ql)
        stack.append((qr, a + h, h))
        stack.append((ql, a, h))
    out.sort(key=lambda r: r.lo)
    return out


def _no_root_on(p: Poly, lo: Fraction, hi: Fraction) -> bool:
    """``p`` has no root in ``[lo, hi]`` (proven by Descartes' rule on the interval)."""
    if _sign_at(p, lo) == 0 or _sign_at(p, hi) == 0:
        return False
    if lo == hi:
        return True
    return _var01(_affine(p, lo, hi - lo)) == 0


def _sign_near(p: Poly, r: Root) -> int:
    """Sign of ``p`` at the root ``r`` (``p(r) != 0`` required), refining ``r`` as needed."""
    for _ in range(4000):
        if r.exact:
            return _sign_at(p, r.lo)
        if _no_root_on(p, r.lo, r.hi):
            return _sign_at(p, r.lo)
        r.bisect()
    raise ArithmeticError("sign not resolved")  # pragma: no cover - p(r) != 0 guarantees exit


# -----------------------------------------------------------------------------------
# float rounding helpers (directed)
# -----------------------------------------------------------------------------------
def f_down(q: Fraction) -> float:
    """Largest binary64 ``<= q``."""
    try:
        x = float(q)
    except OverflowError:
        return math.inf if q > 0 else -math.inf
    if math.isfinite(x) and Fraction(x) > q:
        x = math.nextafter(x, -math.inf)
    return x


def f_up(q: Fraction) -> float:
    """Smallest binary64 ``>= q``."""
    try:
        x = float(q)
    except OverflowError:
        return math.inf if q > 0 else -math.inf
    if math.isfinite(x) and Fraction(x) < q:
        x = math.nextafter(x, math.inf)
    return x


def sqrt_down(q: Fraction) -> float:
    """Largest binary64 ``x >= 0`` with ``x^2 <= q``."""
    if q <= 0:
        return 0.0
    try:
        x = math.sqrt(float(q))
    except OverflowError:
        return math.inf
    while x > 0 and Fraction(x) * Fraction(x) > q:
        x = math.nextafter(x, 0.0)
    while math.isfinite(x) and Fraction(math.nextafter(x, math.inf)) ** 2 <= q:
        x = math.nextafter(x, math.inf)
    return x


def sqrt_up(q: Fraction) -> float:
    """Smallest binary64 ``x >= 0`` with ``x^2 >= q``."""
    if q <= 0:
        return 0.0
    try:
        x = math.sqrt(float(q))
    except OverflowError:
        return math.inf
    while math.isfinite(x) and Fraction(x) * Fraction(x) < q:
        x = math.nextafter(x, math.inf)
    while x > 0 and Fraction(math.nextafter(x, 0.0)) ** 2 >= q:
        x = math.nextafter(x, 0.0)
    return x


def recip_up(v: float) -> float:
    """Smallest binary64 ``>= 1/v`` (``v > 0``)."""
    if v <= 0:
        return math.inf
    return f_up(1 / Fraction(v))


def recip_down(v: float) -> float:
    """Largest binary64 ``<= 1/v`` (``v > 0``; ``0`` for ``v = inf``)."""
    if v <= 0:
        return math.inf
    if math.isinf(v):
        return 0.0
    return f_down(1 / Fraction(v))


# -----------------------------------------------------------------------------------
# exact transfer functions
# -----------------------------------------------------------------------------------
def _dyadic_rows(M: Any) -> tuple[list[list[int]], int]:
    rows = [[Fraction(float(v)) for v in row] for row in M]
    e = max((v.denominator.bit_length() - 1 for row in rows for v in row), default=0)
    return [[v.numerator << (e - (v.denominator.bit_length() - 1)) for v in row]
            for row in rows], e


def charpoly(M: list[list[int]]) -> Poly:
    """``det(x I - M)`` of an integer matrix (Berkowitz, division-free), lowest degree first."""
    n = len(M)
    p = [1]  # highest degree first during the recursion
    for k in range(n):
        akk = M[k][k]
        row = M[k][:k]
        v = [M[i][k] for i in range(k)]
        q = [1, -akk]
        for t in range(k):
            q.append(-sum(row[i] * v[i] for i in range(k)))
            if t < k - 1:
                v = [sum(M[i][j] * v[j] for j in range(k)) for i in range(k)]
        p = [sum(q[i - j] * p[j] for j in range(max(0, i - len(q) + 1), min(i, k) + 1))
             for i in range(k + 2)]
    return p[::-1]


def _bilinear(p: Poly, m: int) -> Poly:
    """``sum c_i (1 + w)^i (1 - w)^(m - i)`` (``z = (1 + w)/(1 - w)`` times ``(1 - w)^m``)."""
    plus = [[1]]
    minus = [[1]]
    for _ in range(m):
        plus.append(_mul(plus[-1], [1, 1]))
        minus.append(_mul(minus[-1], [1, -1]))
    out: Poly = []
    for i, c in enumerate(p):
        if c:
            out = _add(out, _scale(_mul(plus[i], minus[m - i]), c))
    return out


def _even_odd(p: Poly) -> tuple[Poly, Poly]:
    """``p(j v) = E(v^2) + j v O(v^2)``."""
    ev = _trim([c if (i // 2) % 2 == 0 else -c for i, c in enumerate(p) if i % 2 == 0])
    od = _trim([c if (i // 2) % 2 == 0 else -c for i, c in enumerate(p) if i % 2 == 1])
    return ev, od


def _hurwitz(p: Poly) -> bool:
    """Every root of ``p`` in the open left half-plane (exact Routh array)."""
    p = _trim(p)
    d = len(p) - 1
    if d < 0:
        return False
    if d == 0:
        return True
    a = p[::-1]
    if any(c == 0 for c in a) or not (all(c > 0 for c in a) or all(c < 0 for c in a)):
        return False
    width = (d + 2) // 2
    prev = [Fraction(c) for c in a[0::2]] + [Fraction(0)] * width
    cur = [Fraction(c) for c in a[1::2]] + [Fraction(0)] * width
    prev, cur = prev[:width], cur[:width]
    col = [prev[0], cur[0]]
    for _ in range(d - 1):
        if cur[0] == 0:
            return False
        nxt = [(cur[0] * prev[i + 1] - prev[0] * cur[i + 1]) / cur[0] for i in range(width - 1)]
        nxt.append(Fraction(0))
        prev, cur = cur, nxt
        col.append(cur[0])
    s = _sign(col[0])
    return all(_sign(c) == s and c != 0 for c in col)


def _schur(p: Poly) -> bool:
    """Every root of ``p`` strictly inside the unit circle (bilinear map + Routh)."""
    p = _trim(p)
    m = len(p) - 1
    if m < 0:
        return False
    if m == 0:
        return True
    q = _bilinear(p, m)
    return len(q) - 1 == m and _hurwitz(q)


def _to_ints(coeffs: list[Fraction]) -> Poly:
    den = math.lcm(*(c.denominator for c in coeffs)) if coeffs else 1
    return _trim([int(c * den) for c in coeffs])


@dataclass(frozen=True)
class RationalLoop:
    """Exact transfer function ``num / den`` (integer coefficients, lowest degree first).

    ``num`` and ``den`` are coprime, ``den`` has a positive leading coefficient;
    ``hidden`` is the cancelled common factor (``[1]`` if none). ``dt`` is the sample time
    (``None``: continuous, variable ``s``; otherwise variable ``z``). ``order`` is the state
    dimension (or denominator degree) of the data it was formed from.
    """

    num: tuple[int, ...]
    den: tuple[int, ...]
    hidden: tuple[int, ...]
    dt: float | None
    order: int
    _cache: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    # -- construction --------------------------------------------------------------
    @staticmethod
    def from_polys(num: Poly, den: Poly, dt: float | None, order: int) -> RationalLoop:
        """Reduced ``num / den`` from integer polynomials (lowest degree first)."""
        num, den = _trim(num), _trim(den)
        if not den:
            raise ValueError("transfer-function denominator is zero")
        if not num:
            return RationalLoop((), (1,), tuple(_normal(den)), dt, order)
        g = [1] if (len(num) == 1 or len(den) == 1 or _coprime(num, den)) else _gcd(num, den)
        if len(g) > 1:
            num, den = _div(num, g), _div(den, g)
        c = math.gcd(_content(num), _content(den))
        num, den = [x // c for x in num], [x // c for x in den]
        if den[-1] < 0:
            num, den = [-x for x in num], [-x for x in den]
        return RationalLoop(tuple(num), tuple(den), tuple(g), dt, order)

    @classmethod
    def from_ss(cls, A: Any, B: Any, C: Any, D: float, dt: float | None) -> RationalLoop:
        """Exact transfer function of a SISO realisation with binary64 entries."""
        A = np.atleast_2d(np.asarray(A, float)) if np.size(A) else np.zeros((0, 0))
        n = A.shape[0]
        dfr = Fraction(float(np.asarray(D, float).ravel()[0]))
        dn, ed = dfr.numerator, dfr.denominator.bit_length() - 1
        if n == 0:
            return cls.from_polys([dn], [1 << ed], dt, 0)
        Ai, ea = _dyadic_rows(A)
        Bi, eb = _dyadic_rows(np.asarray(B, float).reshape(n, 1))
        Ci, ec = _dyadic_rows(np.asarray(C, float).reshape(1, n))
        K = max(ea, eb + ec)
        A2 = [[a << (K - ea) for a in row] for row in Ai]
        sh = K - eb - ec
        M = [[A2[i][j] - ((Bi[i][0] * Ci[0][j]) << sh) for j in range(n)] for i in range(n)]
        pa, pm = charpoly(A2), charpoly(M)
        # chi(s) = 2^(-K n) p(2^K s): coefficient i scales by 2^(K i)
        den = [c << (K * i) for i, c in enumerate(pa)]
        g = [(cm - ca) << (K * i) for i, (cm, ca) in enumerate(zip(pm, pa, strict=True))]
        num = _add(_scale(den, dn), _scale(g, 1 << ed))
        return cls.from_polys(num, _scale(den, 1 << ed), dt, n)

    @classmethod
    def from_tf(cls, num: Any, den: Any, dt: float | None) -> RationalLoop:
        """Exact transfer function from binary64 coefficients (highest degree first)."""
        nf = [Fraction(float(c)) for c in np.ravel(num)][::-1]
        df = [Fraction(float(c)) for c in np.ravel(den)][::-1]
        allc = nf + df
        den_l = math.lcm(*(c.denominator for c in allc)) if allc else 1
        ni = _trim([int(c * den_l) for c in nf])
        di = _trim([int(c * den_l) for c in df])
        if not di:
            raise ValueError("transfer-function denominator is zero")
        if len(ni) > len(di):
            raise ValueError("improper transfer function")
        return cls.from_polys(ni, di, dt, len(di) - 1)

    # -- evaluation ----------------------------------------------------------------
    def value(self, re: Fraction, im: Fraction) -> tuple[Fraction, Fraction]:
        """``L(re + j im)`` exactly. Raises ``ZeroDivisionError`` at a pole."""
        nr, ni = _cval(list(self.num), re, im)
        dr, di = _cval(list(self.den), re, im)
        d = dr * dr + di * di
        if d == 0:
            raise ZeroDivisionError("evaluation point is a pole")
        return (nr * dr + ni * di) / d, (ni * dr - nr * di) / d

    @property
    def m(self) -> int:
        return max(len(self.num), len(self.den)) - 1

    def _bpoly(self, p: Poly) -> Poly:
        return _bilinear(p, self.m) if self.dt else list(p)

    def boundary(self) -> tuple[Poly, Poly, Poly, Poly]:
        """``(E_N, O_N, E_D, O_D)`` in ``x = v^2`` (module docstring)."""
        if "bnd" not in self._cache:
            EN, ON = _even_odd(self._bpoly(list(self.num)))
            ED, OD = _even_odd(self._bpoly(list(self.den)))
            self._cache["bnd"] = (EN, ON, ED, OD)
        return self._cache["bnd"]

    @property
    def nyquist(self) -> float:
        return math.pi / self.dt if self.dt else math.inf

    def to_w(self, x: Fraction) -> float:
        """Frequency (rad/s) of the boundary parameter ``x = v^2`` (rounded)."""
        v = math.sqrt(float(x))
        return 2.0 * math.atan(v) / self.dt if self.dt else v

    def w_bounds(self, lo: Fraction, hi: Fraction) -> tuple[float, float]:
        """Outward-rounded frequency bracket of ``x in [lo, hi]`` (module docstring)."""
        vl, vh = sqrt_down(lo), sqrt_up(hi)
        if not self.dt:
            return vl, vh
        wl = 2.0 * math.atan(vl) / self.dt
        wh = 2.0 * math.atan(vh) / self.dt
        for _ in range(4):
            wl = math.nextafter(wl, 0.0)
            wh = math.nextafter(wh, math.inf)
        return max(wl, 0.0), min(wh, self.nyquist)

    def endpoint_values(self) -> list[tuple[float, Fraction | None]]:
        """``[(w, L)]`` at ``w = 0`` and (discrete) Nyquist; ``L = None`` at a pole."""
        out: list[tuple[float, Fraction | None]] = []
        pts = [(0.0, Fraction(1) if self.dt else Fraction(0))]
        if self.dt:
            pts.append((self.nyquist, Fraction(-1)))
        for w, z in pts:
            d = _fval(list(self.den), z)
            out.append((w, None if d == 0 else _fval(list(self.num), z) / d))
        return out

    def closed_loop_poly(self) -> Poly | None:
        """``hidden * (num + den)`` (unity negative feedback); ``None`` if ill-posed."""
        s = _add(list(self.num), list(self.den))
        if len(s) < len(self.den):
            return None  # 1 + L(inf) = 0: algebraic loop
        return _mul(list(self.hidden), s)

    def closed_loop_stable(self) -> bool | None:
        """Exact (internal) closed-loop stability; ``None`` if the loop is ill-posed."""
        p = self.closed_loop_poly()
        if p is None:
            return None
        return _schur(p) if self.dt else _hurwitz(p)

    def feedback_tf(self, kind: str, shift: Fraction = Fraction(0)) -> tuple[Poly, Poly]:
        """``(P, Q)`` of ``S + shift`` (``kind='S'``) or ``T`` (``kind='T'``)."""
        n, d = list(self.num), list(self.den)
        q = _add(n, d)
        if kind == "T":
            return n, q
        p = _add(_scale(d, shift.denominator), _scale(q, shift.numerator))
        return p, _scale(q, shift.denominator)

    # -- crossings ------------------------------------------------------------------
    def crossings(self) -> ExactCrossings:
        """All gain / phase crossings with enclosures and degeneracy flags."""
        if "cr" not in self._cache:
            self._cache["cr"] = _crossings(self)
        return self._cache["cr"]


@dataclass(frozen=True)
class ExactCrossings:
    """Exact crossings. Each entry: ``w``, ``lo``, ``hi`` (rad/s), ``L`` (complex, rounded),
    ``margin``, ``margin_lo``, ``margin_hi`` (PM in deg or GM)."""

    gain: list[dict[str, Any]]
    phase: list[dict[str, Any]]
    axis_poles: list[float]
    flags: list[dict[str, Any]]


def _degenerate(kind: str, reason: str, lo: float, hi: float, msg: str) -> dict[str, Any]:
    return {"code": "crossing_unresolved", "severity": "error", "kind": kind,
            "reason": reason, "interval": [lo, hi],
            "message": msg + " (exact arithmetic on the binary64 data; D-015 flag)"}


def _atan2q(y: Fraction, x: Fraction) -> float:
    """``atan2(y, x)`` of exact rationals (scaled into [-1, 1] first: no overflow)."""
    m = max(abs(x), abs(y))
    if m == 0:
        return 0.0
    return math.atan2(float(y / m), float(x / m))


def _pm_enclosure(lp: RationalLoop, r: Root, R: Poly, H: Poly
                  ) -> tuple[float, float, float, complex]:
    """PM (deg) at a gain crossing in ``r``: (value, lo, hi, L rounded)."""
    corners = [-math.pi, math.pi]
    for _ in range(256):
        lo, hi = r.lo, r.hi
        Rl, Rh = _ieval(R, lo, hi)
        Hl, Hh = _ieval(H, lo, hi)
        vl, vh = Fraction(sqrt_down(lo)), Fraction(sqrt_up(hi))
        prods = [vl * Hl, vl * Hh, vh * Hl, vh * Hh]
        X = (-Rh, -Rl)
        Y = (-max(prods), -min(prods))
        if not (X[0] <= 0 <= X[1] and Y[0] <= 0 <= Y[1]):
            corners = [_atan2q(y, x) for x in X for y in Y]
            spread = max(corners) - min(corners)
            if r.exact or spread <= 1e-13 or spread > math.pi:
                break
        if r.exact:
            break
        r.bisect()
    mid = (r.lo + r.hi) / 2
    vm = Fraction(math.sqrt(float(mid)))
    Rm, Hm = _fval(R, mid), _fval(H, mid)
    c = _atan2q(-Hm * vm, -Rm)
    # unwrap the corner angles around the centre
    rel = [c + math.remainder(a - c, 2 * math.pi) for a in corners]
    lo_d = math.degrees(min([*rel, c])) - _PM_ROUND_DEG
    hi_d = math.degrees(max([*rel, c])) + _PM_ROUND_DEG
    pm = math.degrees(c)
    if pm == -180.0:
        pm = 180.0
    # |L| = 1 at the crossing: L = -e^{j PM}
    L = complex(-math.cos(c), -math.sin(c))
    return pm, lo_d, hi_d, L


def _gm_enclosure(r: Root, R: Poly, V: Poly) -> tuple[float, float, float, complex]:
    """GM at a phase crossing in ``r`` (``R < 0`` there): (value, lo, hi, L rounded)."""
    for _ in range(400):
        lo, hi = r.lo, r.hi
        Vl, Vh = _ieval(V, lo, hi)
        Rl, Rh = _ieval(R, lo, hi)
        if Vl > 0 and Rh < 0:
            glo, ghi = Vl / (-Rl), Vh / (-Rh)
            if r.exact or ghi - glo <= glo * Fraction(1, 1 << 52):
                break
        r.bisect()
    mid = (r.lo + r.hi) / 2
    Lm = _fval(R, mid) / _fval(V, mid)
    gm = float(-1 / Lm)
    lo_g, hi_g = f_down(glo), f_up(ghi)
    return min(max(gm, lo_g), hi_g), lo_g, hi_g, complex(float(Lm), 0.0)


def _crossings(lp: RationalLoop) -> ExactCrossings:
    EN, ON, ED, OD = lp.boundary()
    xr = [0, 1]
    N2 = _add(_mul(EN, EN), _mul(xr, _mul(ON, ON)))
    V = _add(_mul(ED, ED), _mul(xr, _mul(OD, OD)))
    F = _sub(N2, V)
    R = _add(_mul(EN, ED), _mul(xr, _mul(ON, OD)))
    H = _sub(_mul(ON, ED), _mul(EN, OD))
    wmax = lp.nyquist
    rel = Fraction(1, 1 << 64)
    flags: list[dict[str, Any]] = []
    const = len(lp.den) <= 1 and len(lp.num) <= 1

    # boundary poles (Nyquist indentation)
    axis: list[float] = []
    for w, val in lp.endpoint_values():
        if val is None:
            axis.append(w)
    for r in _boundary_roots(ED, OD):
        r.refine(rel)
        axis.append(lp.to_w((r.lo + r.hi) / 2))
    axis.sort()

    # gain crossings
    gain: list[dict[str, Any]] = []
    if not F:
        if not const:
            flags.append(_degenerate(
                "gain", "identically_one", 0.0, wmax,
                "|L| = 1 at every frequency (all-pass): gain crossovers are not isolated and "
                "the phase margin is not defined by isolated crossings"))
    else:
        for mult, fac in _sqf(_strip0(F)):
            for r in isolate_positive(fac):
                r.refine(rel)
                lo, hi = lp.w_bounds(r.lo, r.hi)
                if mult % 2 == 0:
                    flags.append(_degenerate(
                        "gain", "tangency", lo, hi,
                        f"|L| touches 1 at {lp.to_w(r.lo):.10g} rad/s without crossing "
                        f"(root of multiplicity {mult}): an arbitrarily small change of the "
                        "loop creates or removes gain crossovers there"))
                    continue
                pm, plo, phi, L = _pm_enclosure(lp, r, R, H)
                lo, hi = lp.w_bounds(r.lo, r.hi)
                w = min(max(lp.to_w((r.lo + r.hi) / 2), lo), hi)
                gain.append({"w": w, "lo": lo, "hi": hi, "L": L, "margin": pm,
                             "margin_lo": plo, "margin_hi": phi})

    # phase crossings
    phase: list[dict[str, Any]] = []
    if not H:
        if not const:
            flags.append(_degenerate(
                "phase", "identically_real", 0.0, wmax,
                "L is real at every frequency: phase crossovers are not isolated"))
    else:
        H0 = _strip0(H)
        if not R:
            H0 = []  # L purely imaginary: every root of H is a zero or a pole of L
        elif len(H0) > 1 and not _coprime(H0, R):
            gg = _gcd(H0, R)
            while len(gg) > 1:
                H0 = _div(H0, gg)
                gg = _gcd(H0, gg)
        for mult, fac in _sqf(H0):
            for r in isolate_positive(fac):
                if _sign_near(R, r) > 0:
                    continue
                r.refine(rel)
                lo, hi = lp.w_bounds(r.lo, r.hi)
                if mult % 2 == 0:
                    flags.append(_degenerate(
                        "phase", "tangency", lo, hi,
                        f"L touches the negative real axis at {lp.to_w(r.lo):.10g} rad/s "
                        f"without crossing (root of multiplicity {mult}): an arbitrarily small "
                        "change of the loop creates or removes phase crossovers there"))
                    continue
                gm, glo, ghi, L = _gm_enclosure(r, R, V)
                lo, hi = lp.w_bounds(r.lo, r.hi)
                w = min(max(lp.to_w((r.lo + r.hi) / 2), lo), hi)
                phase.append({"w": w, "lo": lo, "hi": hi, "L": L, "margin": gm,
                              "margin_lo": glo, "margin_hi": ghi})
    for w, val in lp.endpoint_values():
        if val is not None and val < 0:
            gmq = -1 / val
            phase.append({"w": w, "lo": w, "hi": w, "L": complex(float(val), 0.0),
                          "margin": float(gmq), "margin_lo": f_down(gmq),
                          "margin_hi": f_up(gmq)})
    gain.sort(key=lambda c: c["w"])
    phase.sort(key=lambda c: c["w"])
    return ExactCrossings(gain, phase, axis, flags)


# -----------------------------------------------------------------------------------
# H-infinity peak
# -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ExactPeak:
    """``value <= sup |P/Q| <= upper`` on the boundary (both proven), at frequency ``omega``."""

    value: float
    upper: float
    omega: float
    iterations: int


def _odd_part(p: Poly) -> Poly:
    out: Poly = [1]
    for mult, fac in _sqf(p):
        if mult % 2:
            out = _mul(out, fac)
    return out


def _float_poly_roots(p: Poly) -> np.ndarray:
    p = _trim(p)
    if len(p) <= 1:
        return np.array([], complex)
    top = max(abs(c).bit_length() for c in p)
    sh = max(top - 900, 0)
    co = np.array([float(c >> sh) if c >= 0 else -float((-c) >> sh) for c in p[::-1]])
    co = co[np.argmax(co != 0):]
    with np.errstate(all="ignore"):
        try:
            r = np.roots(co)
        except (np.linalg.LinAlgError, ValueError):
            return np.array([], complex)
    return r[np.isfinite(r)]


def exact_peak(P: Poly, Q: Poly, dt: float | None, rtol: float = 1e-10,
               max_iter: int = 200) -> ExactPeak:
    """Proven bounds of ``sup |P/Q|`` on the stability boundary (module docstring).

    ``P``, ``Q`` integer polynomials in ``s`` (``dt is None``) or ``z``. Raises ``ValueError``
    if ``Q`` has a root on the boundary (the peak is infinite).
    """
    P, Q = _trim(P), _trim(Q)
    if not Q:
        raise ValueError("zero denominator")
    if not P:
        return ExactPeak(0.0, 0.0, 0.0, 0)
    m = max(len(P), len(Q)) - 1
    Pb, Qb = (_bilinear(P, m), _bilinear(Q, m)) if dt else (P, Q)
    EP, OP = _even_odd(Pb)
    EQ, OQ = _even_odd(Qb)
    xr = [0, 1]
    U = _add(_mul(EP, EP), _mul(xr, _mul(OP, OP)))
    V = _add(_mul(EQ, EQ), _mul(xr, _mul(OQ, OQ)))
    nyq = math.pi / dt if dt else math.inf

    def to_w(x: Fraction | None) -> float:
        if x is None:
            return nyq
        v = math.sqrt(float(x))
        return 2.0 * math.atan(v) / dt if dt else v

    # boundary poles: V(0) = 0, a positive common root of EQ and OQ, or deg U > deg V
    if not V or V[0] == 0 or len(U) > len(V):
        raise ValueError("system has a pole on the stability boundary: peak gain is infinite")
    if _boundary_roots(EQ, OQ):
        raise ValueError("system has a pole on the stability boundary: peak gain is infinite")

    def f(x: Fraction) -> Fraction:
        return _fval(U, x) / _fval(V, x)

    best, bx = Fraction(U[0], V[0]), Fraction(0)
    end = Fraction(U[-1], V[-1]) if len(U) == len(V) else Fraction(0)
    if end > best:
        best, bx = end, None
    # starting points: boundary frequencies of the poles (float estimates; only hints)
    for lam in _float_poly_roots(Q):
        if dt:
            ang = abs(np.angle(lam))
            if not ang < math.pi * (1 - 1e-12):
                continue
            t = math.tan(ang / 2.0)
        else:
            t = abs(lam.imag)
        for v in (t, abs(lam) if not dt else t):
            if math.isfinite(v) and v > 0:
                x = Fraction(v) ** 2
                fx = f(x)
                if fx > best:
                    best, bx = fx, x
    grow = Fraction(1.0 + 2.0 * rtol) ** 2
    it = 0
    while True:
        it += 1
        lev = best * grow
        Pg = _sub(_scale(V, lev.numerator), _scale(U, lev.denominator))
        if _var(Pg) == 0:
            break
        roots = isolate_positive(_strip0(_odd_part(Pg))) if len(Pg) > 1 else []
        if not roots:
            break
        for r in roots:
            r.refine(Fraction(1, 1 << 30))
        pts = [(roots[i].hi + roots[i + 1].lo) / 2 for i in range(0, len(roots) - 1, 2)]
        if len(roots) % 2:
            pts.append(roots[-1].hi * 2)
        improved = False
        for x in pts:
            fx = f(x)
            if fx > best:
                best, bx, improved = fx, x, True
        if not improved or it >= max_iter:  # pragma: no cover - Pg < 0 at every pt
            return ExactPeak(sqrt_down(best), math.inf, to_w(bx), it)
    return ExactPeak(sqrt_down(best), sqrt_up(lev), to_w(bx), it)
