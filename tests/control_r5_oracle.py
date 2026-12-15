"""Independent exact oracle of the round-5 re-check. Not a test module.

Written by the round-5 verifier. It imports nothing from :mod:`aeroforge.control` and shares no
method with ``exact.py`` (Berkowitz, bilinear map, Descartes/VCA, Routh, Taylor form):

* transfer function of ``(A, B, C, D)``: integer Faddeev-LeVerrier (adjugate expansion)
  on the binary64 entries scaled by a power of two;
* continuous boundary in ``x = w^2``; **discrete boundary in ``c = cos(theta)``** through
  Chebyshev series of the autocorrelations ``N(z) D(1/z)`` (no bilinear map);
* real roots: square-free part by a primitive PRS gcd, **Sturm sequences** for counting,
  bisection with exact signs for refinement, multiplicity parity from the sign of the
  original polynomial on both sides of the isolating interval;
* enclosures: exact rational interval Horner evaluation on brackets of relative width
  <= 2^-200, and certified rational bounds of ``sqrt`` (integer square root), ``atan``
  (argument halving plus the alternating series), ``pi`` (Machin) and ``acos``; standard
  library only (mpmath is not in ``uv.lock``), so every comparison with the module is an exact
  rational comparison;
* peaks ``sup U/V``: critical points (roots of ``U'V - UV'``) plus end points, each enclosed
  by interval evaluation;
* closed-loop stability: continuous by the Cauchy index of ``Re p(jw) / Im p(jw)`` from a
  Sturm chain (argument principle); discrete by the Schur-Cohn recursion. Neither is the
  module's Routh array.
"""

from __future__ import annotations

import math
from fractions import Fraction as Fr

REFINE_BITS = 200
TBITS = 170  # precision (bits) of the transcendental bounds

Poly = list[int]  # integer coefficients, lowest degree first


# ------------------------------------------------------------------------------------------
# integer polynomials
# ------------------------------------------------------------------------------------------
def trim(p):
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def padd(p, q):
    n = max(len(p), len(q))
    return trim([(p[i] if i < len(p) else 0) + (q[i] if i < len(q) else 0) for i in range(n)])


def psub(p, q):
    return padd(p, [-c for c in q])


def pmul(p, q):
    if not p or not q:
        return []
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        if a:
            for j, b in enumerate(q):
                out[i + j] += a * b
    return trim(out)


def pscale(p, c):
    return trim([c * a for a in p])


def pderiv(p):
    return trim([i * p[i] for i in range(1, len(p))])


def content(p):
    return math.gcd(*p) if p else 0


def prim(p):
    p = trim(p)
    g = content(p)
    if g > 1:
        p = [c // g for c in p]
    return p


def sgn(v):
    return (v > 0) - (v < 0)


def hsign(p, x: Fr):
    """Sign of ``p(x)`` (homogenised Horner, positive denominator power)."""
    if not p:
        return 0
    n, d = x.numerator, x.denominator
    acc = p[-1]
    dp = 1
    for c in reversed(p[:-1]):
        dp *= d
        acc = acc * n + c * dp
    return sgn(acc)


def peval(p, x: Fr) -> Fr:
    acc = Fr(0)
    for c in reversed(p):
        acc = acc * x + c
    return acc


def prem_pos(a, b):
    """Remainder of ``|lc(b)|^k a`` by ``b`` (a positive multiple of the true remainder)."""
    r = list(a)
    lb = b[-1]
    alb, sb = abs(lb), sgn(lb)
    db = len(b) - 1
    while r and len(r) - 1 >= db:
        lr = r[-1]
        sh = len(r) - 1 - db
        r = [c * alb for c in r]
        f = lr * sb
        for i, c in enumerate(b):
            r[sh + i] -= f * c
        r = trim(r)
        if r:
            g = content(r)
            if g > 1:
                r = [c // g for c in r]
    return r


def pgcd(f, g):
    a, b = prim(f), prim(g)
    if len(a) < len(b):
        a, b = b, a
    while b:
        r = prem_pos(a, b)
        a, b = b, prim(r)
    a = prim(a)
    return [-c for c in a] if a and a[-1] < 0 else a


def pdivexact(f, g):
    """Exact quotient f/g over Q, returned as an integer polynomial up to a positive factor."""
    r = [Fr(c) for c in f]
    dg = len(g) - 1
    q = [Fr(0)] * max(len(f) - dg, 1)
    while r and len(r) - 1 >= dg:
        sh = len(r) - 1 - dg
        c = r[-1] / g[-1]
        q[sh] = c
        for i, gc in enumerate(g):
            r[sh + i] -= c * gc
        while r and r[-1] == 0:
            r.pop()
    if any(r):
        raise ArithmeticError("not divisible")
    L = math.lcm(*(c.denominator for c in q))
    return trim([int(c * L) for c in q])


def sqfree(p):
    p = trim(p)
    if len(p) <= 1:
        return p
    g = pgcd(p, pderiv(p))
    return prim(pdivexact(p, g)) if len(g) > 1 else prim(p)


def strip_x(p):
    p = trim(p)
    k = 0
    while k < len(p) and p[k] == 0:
        k += 1
    return p[k:], k


# ------------------------------------------------------------------------------------------
# Sturm sequences and isolation
# ------------------------------------------------------------------------------------------
class Sturm:
    def __init__(self, g):
        seq = [prim(g), prim(pderiv(g))]
        while len(seq[-1]) > 1:
            r = prem_pos(seq[-2], seq[-1])
            if not r:
                break
            seq.append(prim([-c for c in r]))
        self.seq = [s for s in seq if s]
        self.cache: dict = {}

    def var(self, x):
        if x in self.cache:
            return self.cache[x]
        if x == "inf":
            signs = [sgn(s[-1]) for s in self.seq]
        elif x == "-inf":
            signs = [sgn(s[-1]) * (-1) ** (len(s) - 1) for s in self.seq]
        else:
            signs = [hsign(s, x) for s in self.seq]
        v, last = 0, 0
        for s in signs:
            if s:
                if last and s != last:
                    v += 1
                last = s
        self.cache[x] = v
        return v

    def count(self, a, b):
        """Distinct roots in ``(a, b]``."""
        return self.var(a) - self.var(b)


def pow2(e):
    return Fr(2) ** e


def cauchy_exp(p):
    """``k`` with all roots of ``p`` below ``2^k`` in modulus (Cauchy: ``1 + max|a_i/a_n|``)."""
    lc = abs(Fr(p[-1]))
    m = max((abs(Fr(c)) / lc for c in p[:-1]), default=Fr(0))
    b = 1 + m
    return b.numerator.bit_length() - b.denominator.bit_length() + 1


def isolate(g, lo: Fr, hi: Fr, tick=None):
    """Roots of square-free ``g`` in the open interval ``(lo, hi)`` (``hi`` may be None = inf).

    Returns a list of ``(a, b)`` with exactly one root in ``(a, b)`` and ``g(a), g(b) != 0``,
    or ``(r, r)`` for an exact rational root. Sorted.
    """
    if hi is not None:  # open interval: divide out roots exactly at the end points
        for e in (lo, hi):
            while len(g) > 1 and hsign(g, e) == 0:
                q = _qdiv(g, [-e.numerator, e.denominator])
                den_ = math.lcm(*(c.denominator for c in q))
                g = prim(trim([int(c * den_) for c in q]))
        if len(g) <= 1:
            return []
    S = Sturm(g)
    out = []
    if hi is None:  # (0, inf): geometric split at powers of two first
        assert lo == 0
        k2 = cauchy_exp(g)
        rev = trim(g[::-1])
        k1 = cauchy_exp(rev)
        stack = [(-k1 - 1, k2 + 1)]
        segs = []
        while stack:
            e0, e1 = stack.pop()
            a, b = pow2(e0), pow2(e1)
            n = S.count(a, b)
            if n == 0:
                continue
            if e1 - e0 == 1 or n == 1:
                segs.append((a, b, n))
                continue
            m = (e0 + e1) // 2
            stack.append((m, e1))
            stack.append((e0, m))
        # include possible root exactly at the lower edge 2^(-k1-1): none (Cauchy bound strict)
        work = [(a, b) for a, b, _ in segs]
    else:
        work = [(lo, hi)]
    while work:
        if tick:
            tick()
        a, b = work.pop()
        n = S.count(a, b)
        if hi is not None and b == hi and hsign(g, b) == 0:
            n -= 1  # open at hi
        if n == 0:
            continue
        if n == 1:
            if hsign(g, b) == 0:
                out.append((b, b))
            else:
                out.append((a, b))
            continue
        m = (a + b) / 2
        work.append((m, b))
        work.append((a, m))
    # split (a, b] roots at b exactly were handled; make brackets open-isolating
    res = []
    for a, b in out:
        if a == b:
            res.append((a, b))
            continue
        if hsign(g, a) == 0:
            # root counted in (a, b] cannot be at a (it belongs to the previous interval)
            k = 1
            while True:
                m2 = a + (b - a) / Fr(2) ** k
                if hsign(g, m2) != 0 and S.count(m2, b) == 1:
                    a = m2
                    break
                k += 1
        res.append((a, b))
    res = sorted(set(res), key=lambda t: t[0])
    return res


def _log2_floor(q: Fr) -> int:
    e = q.numerator.bit_length() - q.denominator.bit_length()
    return e if Fr(2) ** e <= q else e - 1


def refine(g, a: Fr, b: Fr, rel_bits=REFINE_BITS, scale: Fr | None = None):
    """Bisect the isolating interval of the simple root of ``g`` in ``(a, b)``.

    Positive brackets spanning more than an octave are first split at powers of two
    (geometric phase); then linear bisection until ``b - a <= scale 2^-rel_bits`` with
    ``scale = a`` (relative) unless given.
    """
    if a == b:
        return a, b
    sa = hsign(g, a)

    def cut(m):
        nonlocal a, b
        sm = hsign(g, m)
        if sm == 0:
            return True
        if sm == sa:
            a = m
        else:
            b = m
        return False

    while a > 0 and b > 2 * a:
        e = (_log2_floor(a) + _log2_floor(b) + 1) // 2
        m = Fr(2) ** e
        if not a < m < b:
            m = (a + b) / 2
        if cut(m):
            return m, m
    while True:
        ref = scale if scale is not None else (a if a > 0 else max(abs(a), abs(b)))
        if b - a <= ref / (Fr(2) ** rel_bits):
            return a, b
        m = (a + b) / 2
        if cut(m):
            return m, m


def multiplicity_at(p, r: Fr):
    k = 0
    q = trim(p)
    while q and peval(q, r) == 0:
        q = pderiv(q)
        k += 1
    return k


def odd_roots(p, lo, hi, tick=None):
    """``(odd, even)``: brackets of the roots of ``p`` in ``(lo, hi)`` by multiplicity parity."""
    p, _ = strip_x(p) if lo == 0 else (trim(p), 0)
    if len(p) <= 1:
        return [], []
    g = sqfree(p)
    odd, even = [], []
    for a, b in isolate(g, lo, hi, tick):
        if a == b:
            (odd if multiplicity_at(p, a) % 2 else even).append((a, b))
            continue
        sa, sb = hsign(p, a), hsign(p, b)
        (odd if sa != sb else even).append((a, b))
    return odd, even


# ------------------------------------------------------------------------------------------
# exact transfer function (integer Faddeev-LeVerrier)
# ------------------------------------------------------------------------------------------
def _fr(v):
    return Fr(float(v))


def tf_from_ss(A, B, C, D):
    """``(num, den)`` integer polynomials (lowest degree first), not reduced.

    ``den = det(sI - A)`` up to a positive factor and ``num + den`` is the closed-loop
    characteristic polynomial ``(1 + D) det(sI - A + BC/(1 + D))`` (determinant lemma).
    """
    n = len(A)
    Df = _fr(D)
    if n == 0:
        return [Df.numerator], [Df.denominator]
    Af = [[_fr(A[i][j]) for j in range(n)] for i in range(n)]
    Bf = [_fr(B[i]) for i in range(n)]
    Cf = [_fr(C[j]) for j in range(n)]
    a = math.lcm(*(x.denominator for row in Af for x in row))
    Ai = [[int(x * a) for x in row] for row in Af]
    # Faddeev-LeVerrier in t = a s
    c = [0] * (n + 1)
    c[n] = 1
    M = [[0] * n for _ in range(n)]
    adj_coeffs = []  # M_k, k = 1..n, multiplies t^(n-k)
    for k in range(1, n + 1):
        AM = [[sum(Ai[i][q] * M[q][j] for q in range(n) if M[q][j]) for j in range(n)]
              for i in range(n)]
        M = [[AM[i][j] + (c[n - k + 1] if i == j else 0) for j in range(n)] for i in range(n)]
        adj_coeffs.append(M)
        AMk = [[sum(Ai[i][q] * M[q][j] for q in range(n)) for j in (range(n))] for i in range(n)]
        tr = sum(AMk[i][i] for i in range(n))
        if tr % k:
            raise ArithmeticError("Faddeev-LeVerrier: non-integral coefficient")
        c[n - k] = -tr // k
    # p(t) = sum c_i t^i ; G(s) = a C adj(tI - A_i) B / p(t), t = a s
    q = [Fr(0)] * n  # coefficient of t^(n-k) is a C M_k B
    for k, Mk in enumerate(adj_coeffs, start=1):
        MB = [sum(Mk[i][j] * Bf[j] for j in range(n)) for i in range(n)]
        q[n - k] = a * sum(Cf[i] * MB[i] for i in range(n))
    den_s = [Fr(c[i]) * Fr(a) ** i for i in range(n + 1)]
    num_s = [Df * den_s[i] + (q[i] * Fr(a) ** i if i < n else 0) for i in range(n + 1)]
    L = math.lcm(*(x.denominator for x in den_s + num_s))
    return trim([int(x * L) for x in num_s]), trim([int(x * L) for x in den_s])


def tf_from_coeffs(num_hi_first, den_hi_first):
    nf = [_fr(v) for v in num_hi_first][::-1]
    df = [_fr(v) for v in den_hi_first][::-1]
    L = math.lcm(*(x.denominator for x in nf + df))
    return trim([int(x * L) for x in nf]), trim([int(x * L) for x in df])


def _qdiv(f, g):
    """Exact quotient ``f/g`` over Q (Fraction coefficients)."""
    r = [Fr(c) for c in f]
    dg = len(g) - 1
    q = [Fr(0)] * max(len(f) - dg, 1)
    while r and len(r) - 1 >= dg:
        sh = len(r) - 1 - dg
        c = r[-1] / g[-1]
        q[sh] = c
        for i, gc in enumerate(g):
            r[sh + i] -= c * gc
        while r and r[-1] == 0:
            r.pop()
    if any(r):
        raise ArithmeticError("not divisible")
    return q


def reduce_tf(num, den):
    """``num/den`` with the common factor removed (own PRS gcd), same ratio. The frequency
    response is this reduced ratio; the cancelled factor matters only for stability."""
    num, den = trim(num), trim(den)
    if not num:
        return [], [1]
    g = pgcd(num, den)
    if len(g) <= 1:
        return num, den
    qn, qd = _qdiv(num, g), _qdiv(den, g)
    L = math.lcm(*(c.denominator for c in qn + qd))
    return trim([int(c * L) for c in qn]), trim([int(c * L) for c in qd])


def same_tf(n1, d1, n2, d2):
    return pmul(list(n1), list(d2)) == pmul(list(n2), list(d1))


# ------------------------------------------------------------------------------------------
# certified rational bounds of sqrt, atan, pi, acos
# ------------------------------------------------------------------------------------------
def sqrt_lo(q: Fr, bits=TBITS) -> Fr:
    if q <= 0:
        return Fr(0)
    k = bits + max(0, q.denominator.bit_length() - q.numerator.bit_length()) // 2 + 2
    n = (q.numerator << (2 * k)) // q.denominator  # floor(q 4^k)
    return Fr(math.isqrt(n), 1 << k)


def sqrt_hi(q: Fr, bits=TBITS) -> Fr:
    if q <= 0:
        return Fr(0)
    k = bits + max(0, q.denominator.bit_length() - q.numerator.bit_length()) // 2 + 2
    n = -((-q.numerator << (2 * k)) // q.denominator)  # ceil(q 4^k)
    r = math.isqrt(n)
    if r * r < n:
        r += 1
    return Fr(r, 1 << k)


def _atan_series(y: Fr, bits):
    """``(lo, hi)`` of ``atan(y)`` for ``0 <= y <= 1/4`` (alternating series; the terms are
    rounded up to ``2^-(2 bits)`` and the accumulated rounding is added to the enclosure)."""
    if y == 0:
        return Fr(0), Fr(0)
    tol = Fr(1, 1 << (bits + 8))
    ulp = Fr(1, 1 << (2 * bits))
    s = Fr(0)
    err = Fr(0)
    term = y
    k = 0
    y2 = y * y
    while True:
        t = term / (2 * k + 1)
        if t < tol:
            lo, hi = (s - t, s) if k % 2 else (s, s + t)
            return lo - err, hi + err
        s += t if k % 2 == 0 else -t
        term *= y2
        k += 1
        if term.denominator.bit_length() > 2 * bits + 2:
            term = Fr(-((-term.numerator << (2 * bits)) // term.denominator), 1 << (2 * bits))
            # rounded up by < ulp; that error enters every later term scaled by y^2j/(2k+1) <= 1,
            # and there are fewer than 64 terms (y <= 1/4, tol 2^-(bits+8), bits <= 200)
            err += ulp * 64
        if s.denominator.bit_length() > 6 * bits:
            raise ArithmeticError("atan series: unbounded growth")


_PI_CACHE: dict[int, tuple[Fr, Fr]] = {}


def pi_bounds(bits=TBITS):
    if bits not in _PI_CACHE:
        a5 = _atan_exact_small(Fr(1, 5), bits + 8)
        a239 = _atan_exact_small(Fr(1, 239), bits + 8)
        _PI_CACHE[bits] = (16 * a5[0] - 4 * a239[1], 16 * a5[1] - 4 * a239[0])
    return _PI_CACHE[bits]


def _atan_exact_small(y: Fr, bits):
    """Exact-rational alternating series for small rational ``y`` (no rounding)."""
    tol = Fr(1, 1 << (bits + 8))
    s = Fr(0)
    term = y
    k = 0
    while True:
        t = term / (2 * k + 1)
        if t < tol:
            return (s - t, s) if k % 2 else (s, s + t)
        s += t if k % 2 == 0 else -t
        term *= y * y
        k += 1


def atan_bounds(ylo: Fr, yhi: Fr, bits=TBITS):
    """Rational ``(lo, hi)`` with ``lo <= atan(y) <= hi`` for every ``y in [ylo, yhi]``."""
    if yhi < 0:
        a, b = atan_bounds(-yhi, -ylo, bits)
        return -b, -a
    if ylo < 0:
        raise ValueError("interval across 0 not supported")
    if ylo > 1:
        pl, ph = pi_bounds(bits)
        a, b = atan_bounds(1 / yhi, 1 / ylo, bits)
        return pl / 2 - b, ph / 2 - a
    if yhi > 1:  # split at 1
        a, _ = atan_bounds(ylo, Fr(1), bits)
        _, b = atan_bounds(Fr(1), yhi, bits)
        return a, b
    lo, hi = _round_dn(ylo, bits + 16), _round_up(yhi, bits + 16)
    m = 0
    while hi > Fr(1, 4):
        # atan(y) = 2 atan(y / (1 + sqrt(1 + y^2))), increasing in y
        lo = _round_dn(lo / (1 + sqrt_hi(1 + lo * lo, bits + 16)), bits + 16)
        hi = _round_up(hi / (1 + sqrt_lo(1 + hi * hi, bits + 16)), bits + 16)
        m += 1
    a, _ = _atan_series(lo, bits + 8)
    _, b = _atan_series(hi, bits + 8)
    return a * (1 << m), b * (1 << m)


def _round_dn(q: Fr, bits):
    if q.denominator.bit_length() <= bits + 2:
        return q
    return Fr((q.numerator << bits) // q.denominator, 1 << bits)


def _round_up(q: Fr, bits):
    if q.denominator.bit_length() <= bits + 2:
        return q
    return Fr(-((-q.numerator << bits) // q.denominator), 1 << bits)


def atan2_bounds(y: Fr, x: Fr, bits=TBITS):
    """Bounds of ``atan2(y, x)`` (point ``(x, y) != 0``), in ``(-pi, pi]``."""
    pl, ph = pi_bounds(bits)
    if x > 0:
        return atan_bounds(y / x, y / x, bits)
    if x == 0:
        return (pl / 2, ph / 2) if y > 0 else (-ph / 2, -pl / 2)
    a, b = atan_bounds(y / x, y / x, bits)
    if y >= 0:
        return a + pl, b + ph
    return a - ph, b - pl


def acos_bounds(c_lo: Fr, c_hi: Fr, bits=TBITS):
    """Bounds of ``acos(c)`` for ``c in [c_lo, c_hi] subset [-1, 1]`` (decreasing)."""
    def one(c, up):
        if c <= -1:
            return pi_bounds(bits)[1 if up else 0]
        if c >= 1:
            return Fr(0)
        q = (1 - c) / (1 + c)
        t = sqrt_hi(q, bits + 8) if up else sqrt_lo(q, bits + 8)
        a, b = atan_bounds(t, t, bits)
        return 2 * (b if up else a)
    return one(c_hi, False), one(c_lo, True)


# ------------------------------------------------------------------------------------------
# interval evaluation
# ------------------------------------------------------------------------------------------
def imul(a, b):
    p = (a[0] * b[0], a[0] * b[1], a[1] * b[0], a[1] * b[1])
    return min(p), max(p)


def ipoly(p, a: Fr, b: Fr):
    """Exact rational enclosure of ``p`` on ``[a, b]`` (interval Horner)."""
    if a == b:
        v = peval(p, a)
        return v, v
    acc = (Fr(0), Fr(0))
    for c in reversed(p):
        lo, hi = imul(acc, (a, b))
        acc = (lo + c, hi + c)
    return acc


def idiv(n, d):
    if d[0] <= 0 <= d[1]:
        raise ZeroDivisionError
    return imul(n, (1 / d[1], 1 / d[0]))


# ------------------------------------------------------------------------------------------
# boundary polynomials
# ------------------------------------------------------------------------------------------
def _ev_od(p):
    E = trim([p[i] * (-1) ** (i // 2) for i in range(0, len(p), 2)])
    Od = trim([p[i] * (-1) ** (i // 2) for i in range(1, len(p), 2)])
    return E, Od


_T = {0: [1], 1: [0, 1]}
_U = {0: [1], 1: [0, 2]}


def cheb_T(k):
    while k not in _T:
        m = max(_T)
        _T[m + 1] = psub(pmul([0, 2], _T[m]), _T[m - 1])
    return _T[k]


def cheb_U(k):
    while k not in _U:
        m = max(_U)
        _U[m + 1] = psub(pmul([0, 2], _U[m]), _U[m - 1])
    return _U[k]


def _xcorr(p, q):
    """``a_k = sum_i p_(i+k) q_i`` as a dict over ``k``."""
    out: dict[int, int] = {}
    for i, qi in enumerate(q):
        if qi:
            for j, pj in enumerate(p):
                if pj:
                    out[j - i] = out.get(j - i, 0) + pj * qi
    return out


def cos_series(p, q):
    """``Re(p conj q)`` and ``Im(p conj q) / sin(theta)`` at ``z = e^{j theta}``, as
    polynomials in ``c = cos(theta)`` (Chebyshev ``T_k`` and ``U_{k-1}``)."""
    a = _xcorr(p, q)
    K = max([abs(k) for k in a] + [0])
    re: Poly = trim([a.get(0, 0)])
    im: Poly = []
    for k in range(1, K + 1):
        ck = a.get(k, 0) + a.get(-k, 0)
        sk = a.get(k, 0) - a.get(-k, 0)
        if ck:
            re = padd(re, pscale(cheb_T(k), ck))
        if sk:
            im = padd(im, pscale(cheb_U(k - 1), sk))
    return trim(re), trim(im)


def abs2(p, dt):
    """``|p|^2`` on the boundary as a polynomial in ``t`` (``x = w^2`` or ``c = cos``)."""
    p = trim(p)
    if dt is None:
        E, Od = _ev_od(p)
        return padd(pmul(E, E), pmul([0, 1], pmul(Od, Od)))
    return cos_series(p, p)[0]


class Boundary:
    """``F = |N|^2 - |D|^2``, ``R = Re(N conj D)``, ``H`` with ``Im(N conj D) = h(t) H(t)``
    (``h = w`` continuous, ``sin(theta)`` discrete) and ``V = |D|^2``, in ``t``."""

    def __init__(self, num, den, dt):
        self.dt = None if dt is None else Fr(float(dt))
        num, den = trim(num), trim(den)
        if dt is None:
            EN, ON = _ev_od(num)
            ED, OD = _ev_od(den)
            X = [0, 1]
            self.V = padd(pmul(ED, ED), pmul(X, pmul(OD, OD)))
            N2 = padd(pmul(EN, EN), pmul(X, pmul(ON, ON)))
            self.R = padd(pmul(EN, ED), pmul(X, pmul(ON, OD)))
            self.H = psub(pmul(ON, ED), pmul(EN, OD))
            self.lo, self.hi = Fr(0), None
        else:
            N2, _ = cos_series(num, num)
            self.V, _ = cos_series(den, den)
            self.R, self.H = cos_series(num, den)
            self.lo, self.hi = Fr(-1), Fr(1)
        self.F = psub(N2, self.V)

    def omega_bounds(self, a: Fr, b: Fr):
        """Rational bounds of the frequency (rad/s) for ``t in [a, b]``."""
        if self.dt is None:
            return sqrt_lo(a), sqrt_hi(b)
        lo, hi = acos_bounds(a, b)
        return lo / self.dt, hi / self.dt

    def imag_factor(self, a: Fr, b: Fr):
        if self.dt is None:
            return sqrt_lo(a), sqrt_hi(b)
        # sin(theta) = sqrt(1 - c^2) on [a, b] subset (-1, 1)
        vals = [1 - a * a, 1 - b * b]
        lo2 = min(vals)
        hi2 = Fr(1) if a <= 0 <= b else max(vals)
        return sqrt_lo(lo2), sqrt_hi(hi2)

    def scale(self, a, b):
        if self.dt is None:
            return None  # relative to the lower end (refine)
        return min(1 - max(a, b), 1 + min(a, b), Fr(1))


def _tight(iv_, rel=Fr(1, 1 << 100)):
    lo, hi = iv_
    m = max(abs(lo), abs(hi), Fr(1, 1 << 40))
    return hi - lo <= rel * m


def _enclose(g, a, b, bd, fn):
    """Refine the bracket of the root of ``g`` until ``fn(a, b)`` is tight; returns both."""
    bits = REFINE_BITS
    while True:
        sc = bd.scale(a, b)
        a, b = refine(g, a, b, rel_bits=bits, scale=sc if sc is None or sc > 0 else Fr(1, 1 << 2000))
        try:
            v = fn(a, b)
            if v is not None and (a == b or _tight(v[0] if isinstance(v[0], tuple) else v)):
                return a, b, v
        except ZeroDivisionError:
            pass
        bits *= 2
        if bits > 6400:
            raise ArithmeticError("oracle enclosure not tight")


# ------------------------------------------------------------------------------------------
# crossings, margins
# ------------------------------------------------------------------------------------------
def crossings(num, den, dt):
    """Exact crossing set of ``num/den`` (``num``, ``den`` integer, lowest degree first).

    Returns ``gain`` / ``phase`` lists of dicts with ``w`` (rational bounds, rad/s) and
    ``margin`` (rational bounds: PM in deg / GM), ``gain_tangent`` / ``phase_tangent`` counts
    and the degeneracy booleans.
    """
    num, den = _reduced_signed(num, den)
    bd = Boundary(num, den, dt)
    out = {"gain": [], "phase": [], "gain_tangent": 0, "phase_tangent": 0,
           "identically_one": False, "identically_real": False}
    const = len(trim(num)) <= 1 and len(trim(den)) <= 1
    if not bd.F:
        out["identically_one"] = not const
    else:
        odd, even = odd_roots(bd.F, bd.lo, bd.hi)
        out["gain_tangent"] = len(even)
        gF = sqfree(strip_x(bd.F)[0] if dt is None else bd.F)
        for a, b in odd:
            a, b, pm = _enclose(gF, a, b, bd, lambda a, b: _pm(bd, a, b))
            out["gain"].append({"t": (a, b), "w": bd.omega_bounds(a, b), "margin": pm})
    if not bd.H:
        out["identically_real"] = not const
    else:
        Hs = strip_x(bd.H)[0] if dt is None else trim(bd.H)
        if bd.R:
            g = pgcd(Hs, bd.R)
            while len(g) > 1:
                Hs = pdivexact(Hs, g)
                g = pgcd(Hs, g)
        else:
            Hs = []
        if len(Hs) > 1:
            odd, even = odd_roots(Hs, bd.lo, bd.hi)
            gq = sqfree(Hs)
            for lst, tag in ((odd, "odd"), (even, "even")):
                for a, b in lst:
                    def rv(a, b):
                        R = ipoly(bd.R, a, b)
                        return None if R[0] <= 0 <= R[1] else R
                    a, b, R = _enclose(gq, a, b, bd, rv)
                    if R[0] > 0:
                        continue
                    if tag == "even":
                        out["phase_tangent"] += 1
                        continue
                    a, b, gm = _enclose(gq, a, b, bd, lambda a, b: idiv(
                        ipoly(bd.V, a, b), (-ipoly(bd.R, a, b)[1], -ipoly(bd.R, a, b)[0])))
                    out["phase"].append({"t": (a, b), "w": bd.omega_bounds(a, b),
                                         "margin": gm})
    if dt is None:
        pts = [(Fr(0), (Fr(0), Fr(0)))]
    else:
        pl, ph = pi_bounds()
        pts = [(Fr(1), (Fr(0), Fr(0))), (Fr(-1), (pl / bd.dt, ph / bd.dt))]
    for z, w in pts:
        dv = peval(den, z)
        if dv != 0:
            L = peval(num, z) / dv
            if L < 0:
                g = -1 / L
                out["phase"].append({"t": None, "w": w, "margin": (g, g), "endpoint": True})
    # continuous: w -> inf, L -> D (ratio of the leading coefficients); D < 0 is a phase
    # crossing with GM -1/D
    if dt is None and len(trim(num)) == len(trim(den)):
        L = Fr(trim(num)[-1]) / trim(den)[-1]
        if L < 0:
            g = -1 / L
            out["phase"].append({"t": None, "w": (math.inf, math.inf), "margin": (g, g),
                                 "endpoint": True})
    out["phase"].sort(key=lambda c: c["w"][0])
    out["gain"].sort(key=lambda c: c["w"][0])
    return out


def _reduced_signed(num, den):
    n2, d2 = reduce_tf(num, den)
    if not same_tf(n2, d2, num, den):
        raise ArithmeticError("oracle reduction failed")
    return n2, d2


def _pm(bd, a, b):
    """PM (deg) bounds ``180 + arg L`` on ``t in [a, b]``, wrapped to (-180, 180] by the
    centre; ``None`` if the box of ``(Re, Im)`` contains the origin."""
    R = ipoly(bd.R, a, b)
    Hh = ipoly(bd.H, a, b)
    h = bd.imag_factor(a, b)
    Im = imul(Hh, h)
    if R[0] <= 0 <= R[1] and Im[0] <= 0 <= Im[1]:
        return None
    pl, ph = pi_bounds()
    angs = [atan2_bounds(y, x) for x in R for y in Im]
    ref = (angs[0][0] + angs[0][1]) / 2
    los, his = [], []
    for lo, hi in angs:
        c = (lo + hi) / 2
        k = 0
        while c + k * pl * 2 - ref > pl:  # unwrap to within pi of the reference
            k -= 1
        while c + k * pl * 2 - ref < -pl:
            k += 1
        los.append(lo + (2 * k * (pl if k > 0 else ph)))
        his.append(hi + (2 * k * (ph if k > 0 else pl)))
    lo, hi = min(los), max(his)
    # degrees and +180
    dlo = lo * 180 / (ph if lo > 0 else pl) + 180
    dhi = hi * 180 / (pl if hi > 0 else ph) + 180
    mid = (dlo + dhi) / 2
    k = math.floor((mid + 180) / 360)
    if mid - 360 * k <= -180:
        k -= 1
    return dlo - 360 * k, dhi - 360 * k


# ------------------------------------------------------------------------------------------
# peaks
# ------------------------------------------------------------------------------------------
def sup_ratio(P, Q, dt):
    """Rational bounds ``(lo, hi)`` of ``sup |P/Q|`` on the boundary (no boundary root of Q)."""
    U, V = abs2(P, dt), abs2(Q, dt)
    if not U:
        return Fr(0), Fr(0)
    cands = []
    if dt is None:
        if V[0]:
            cands.append((Fr(U[0], V[0]),) * 2)
        cands.append((Fr(U[-1], V[-1]),) * 2 if len(U) == len(V) else (Fr(0), Fr(0)))
        lo, hi = Fr(0), None
    else:
        for e in (Fr(1), Fr(-1)):
            v = peval(U, e) / peval(V, e)
            cands.append((v, v))
        lo, hi = Fr(-1), Fr(1)
    W = psub(pmul(pderiv(U), V), pmul(U, pderiv(V)))
    bd = type("B", (), {})()
    bd.scale = (lambda a, b: None) if dt is None else (
        lambda a, b: min(1 - max(a, b), 1 + min(a, b), Fr(1)))
    if W:
        Ws = strip_x(W)[0] if dt is None else trim(W)
        if len(Ws) > 1:
            g = sqfree(Ws)
            for a, b in isolate(g, lo, hi):
                a, b, v = _enclose(g, a, b, bd, lambda a, b: idiv(ipoly(U, a, b),
                                                                   ipoly(V, a, b)))
                cands.append(v)
    s_lo = max(c[0] for c in cands)
    s_hi = max(c[1] for c in cands)
    return sqrt_lo(s_lo), sqrt_hi(s_hi)


# ------------------------------------------------------------------------------------------
# closed-loop stability (not Routh)
# ------------------------------------------------------------------------------------------
def _chain(f0, f1):
    """Generalised Sturm chain: ``V(a) - V(b)`` is the Cauchy index of ``f1/f0`` on ``(a, b)``."""
    seq = [prim(f0), prim(f1)]
    while True:
        r = prem_pos(seq[-2], seq[-1])
        if not r:
            break
        seq.append(prim([-c for c in r]))
    return seq


def _var_at_inf(seq, sign):
    signs = [sgn(s[-1]) * (sign ** (len(s) - 1)) for s in seq if s]
    v, last = 0, 0
    for s in signs:
        if last and s != last:
            v += 1
        last = s
    return v


def _cauchy_index(num, den):
    seq = _chain(den, num)
    return _var_at_inf(seq, -1) - _var_at_inf(seq, 1)


def hurwitz(p):
    """All roots of ``p`` (integer, lowest first) in the open left half-plane.

    Argument principle on ``p(jw) = X(w) + j Y(w)``: with no root on the imaginary axis, the
    argument increases by ``(n - 2k) pi`` over the real line (``k`` roots in the right
    half-plane). It is the Cauchy index of ``X/Y`` (``n`` odd: ``deg Y > deg X``) or minus
    that of ``Y/X`` (``n`` even), so neither ratio jumps at infinity.
    """
    p = trim(p)
    n = len(p) - 1
    if n <= 0:
        return n == 0
    X = trim([p[i] * (-1) ** (i // 2) if i % 2 == 0 else 0 for i in range(n + 1)])
    Y = trim([p[i] * (-1) ** (i // 2) if i % 2 == 1 else 0 for i in range(n + 1)])
    if not X or not Y:
        return False
    g = pgcd(X, Y)
    if len(g) > 1:
        S = Sturm(sqfree(g))
        if S.var("-inf") - S.var("inf") > 0:
            return False  # a root on the imaginary axis
    turn = _cauchy_index(X, Y) if n % 2 else -_cauchy_index(Y, X)
    return turn == n


def schur(p):
    """All roots strictly inside the unit circle (Schur-Cohn recursion).

    ``p_{k-1}(z) = (a_n p(z) - a_0 p*(z)) / z`` with ``p*(z) = z^n p(1/z)`` keeps the number
    of roots inside the circle while ``|a_0| < |a_n|``. Integer coefficients divided by their
    content each step (a nonzero scaling changes no root).
    """
    a = prim(trim(p))
    while len(a) > 1:
        n = len(a) - 1
        if abs(a[0]) >= abs(a[n]):
            return False
        b = trim([a[n] * a[i + 1] - a[0] * a[n - 1 - i] for i in range(n)])
        if len(b) - 1 != n - 1:
            return False
        a = prim(b)
    return True


def stable(clpoly, dt):
    return schur(clpoly) if dt is not None else hurwitz(clpoly)
