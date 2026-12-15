"""Exact oracle for the round-4 control re-check (helper module, not collected by pytest).

Written by the round-4 verifier. It shares no code and no method with
``aeroforge.control.exact`` (Berkowitz characteristic polynomials, Descartes / VCA isolation,
Routh array, bilinear-map Schur test) or with ``tests/control_r3_oracle.py`` (Hessenberg
characteristic polynomials, Descartes isolation).

Method (exact integer / rational arithmetic; every binary64 number is a dyadic rational):

* Characteristic polynomials by **interpolation**: ``det(k I - M)`` for ``k = 0 .. n`` by
  fraction-free Bareiss elimination on integer matrices, then Newton divided differences.
  ``L = D + (chi_{A-BC} - chi_A) / chi_A`` (matrix determinant lemma), reduced by an exact gcd
  over Q. Disputed points are additionally confirmed by an exact complex-rational **resolvent
  solve** ``C (pI - A)^-1 B + D`` that uses no transfer function at all.
* Boundary in the variable ``v > 0`` itself (not ``v^2``): ``s = j v`` (continuous) or
  ``z = (1 + j v)/(1 - j v)`` (discrete, ``v = tan(w dt/2)``), numerator and denominator
  multiplied by ``(1 - j v)^m``. ``P = |N|^2 - |Dn|^2``, ``Q = Im(N conj Dn)``,
  ``R = Re(N conj Dn)``.
* Real roots by **Sturm sequences** (primitive integer pseudo-remainder chain with positive
  multipliers, which keeps the Sturm property) and bisection; multiplicity parity from the sign
  of the full polynomial at the ends of the isolating interval.
* Stability by **Hurwitz minors** (continuous; Bareiss determinants) and the **Schur-Cohn**
  reduction (discrete), not Routh / bilinear map.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from fractions import Fraction as Fr

import numpy as np

IPoly = list[int]  # integer coefficients, lowest degree first


# ------------------------------------------------------------------------------------------
# integer polynomials
# ------------------------------------------------------------------------------------------
def trim(p):
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def add(p, q):
    n = max(len(p), len(q))
    return trim([(p[i] if i < len(p) else 0) + (q[i] if i < len(q) else 0) for i in range(n)])


def sub(p, q):
    return add(p, [-c for c in q])


def mul(p, q):
    if not p or not q:
        return []
    r = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        if a:
            for j, b in enumerate(q):
                r[i + j] += a * b
    return trim(r)


def scale(p, c):
    return trim([c * a for a in p])


def deriv(p):
    return trim([i * p[i] for i in range(1, len(p))])


def prim(p):
    p = trim(p)
    if not p:
        return []
    g = math.gcd(*p)
    p = [c // g for c in p]
    return p


def prim_pos(p):
    """Primitive part with a positive leading coefficient."""
    p = prim(p)
    return [-c for c in p] if p and p[-1] < 0 else p


def prem_pos(f, g):
    """``|lc g|^(df - dg + 1) f mod g`` (positive multiplier: sign of f is preserved)."""
    r = list(trim(f))
    dg = len(g) - 1
    lg = g[-1]
    alg = abs(lg)
    sg = 1 if lg > 0 else -1
    while r and len(r) - 1 >= dg:
        lr = r[-1]
        sh = len(r) - 1 - dg
        # r <- |lg| r - sign(lg) lr x^sh g
        r = [c * alg for c in r]
        for i, c in enumerate(g):
            r[sh + i] -= sg * lr * c
        r = trim(r)
    # the loop multiplied by |lg| once per step; pad the remaining steps so that the total
    # multiplier is a positive constant (it does not matter for Sturm, which only needs > 0)
    return r


def pgcd(f, g):
    a, b = prim_pos(f), prim_pos(g)
    if len(a) < len(b):
        a, b = b, a
    while b:
        r = prem_pos(a, b)
        a, b = b, prim(r)
    return prim_pos(a)


def exact_div(f, g):
    """``f / g`` for ``g`` dividing ``f`` over Q with integer result (``g`` primitive)."""
    r = list(trim(f))
    dg = len(g) - 1
    q = [0] * max(len(r) - dg, 0)
    while r and len(r) - 1 >= dg:
        sh = len(r) - 1 - dg
        c, rem = divmod(r[-1], g[-1])
        assert rem == 0, "inexact division"
        q[sh] = c
        for i, gc in enumerate(g):
            r[sh + i] -= c * gc
        r = trim(r)
    assert not r, "inexact division (nonzero remainder)"
    return trim(q)


def hval(p, num, den):
    """``den^deg p * p(num/den)``."""
    d = len(p) - 1
    if d < 0:
        return 0
    acc, dp = p[d], 1
    for i in range(d - 1, -1, -1):
        dp *= den
        acc = acc * num + p[i] * dp
    return acc


def sgn_at(p, x: Fr) -> int:
    v = hval(p, x.numerator, x.denominator)
    return (v > 0) - (v < 0)


def fval(p, x: Fr) -> Fr:
    if not p:
        return Fr(0)
    return Fr(hval(p, x.numerator, x.denominator), x.denominator ** (len(p) - 1))


def strip0(p):
    p = trim(p)
    k = 0
    while k < len(p) and p[k] == 0:
        k += 1
    return p[k:]


_SQF_CACHE: dict = {}


def squarefree(p):
    key = tuple(p)
    if key in _SQF_CACHE:
        return _SQF_CACHE[key]
    if len(_SQF_CACHE) > 512:
        _SQF_CACHE.clear()
    _SQF_CACHE[key] = res = _squarefree(p)
    return res


def _squarefree(p):
    p = prim_pos(p)
    if len(p) <= 1:
        return p
    g = pgcd(p, deriv(p))
    return prim_pos(exact_div(p, g)) if len(g) > 1 else p


# ------------------------------------------------------------------------------------------
# Sturm sequences
# ------------------------------------------------------------------------------------------
_STURM_CACHE: dict = {}


def sturm_chain(p):
    key = tuple(p)
    if key not in _STURM_CACHE:
        if len(_STURM_CACHE) > 512:
            _STURM_CACHE.clear()
        _STURM_CACHE[key] = _sturm_chain(p)
    return _STURM_CACHE[key]


def _sturm_chain(p):
    p = prim_pos(p)
    seq = [p, prim_pos(deriv(p)) if len(p) > 1 else []]
    seq = [s for s in seq if s]
    while len(seq) >= 2 and len(seq[-1]) > 1:
        r = prem_pos(seq[-2], seq[-1])
        if not r:
            break
        seq.append(prim([-c for c in r]))
    return seq


def _var_at(seq, x: Fr | None) -> int:
    signs = []
    for q in seq:
        if x is None:  # +inf
            s = (q[-1] > 0) - (q[-1] < 0)
        else:
            s = sgn_at(q, x)
        if s:
            signs.append(s)
    return sum(1 for a, b in itertools.pairwise(signs) if a != b)


def count_roots(seq, a: Fr, b: Fr | None) -> int:
    """Number of distinct real roots in ``(a, b]`` (``b = None``: ``+inf``); square-free p."""
    return _var_at(seq, a) - _var_at(seq, b)


def cauchy(p) -> Fr:
    lead = abs(p[-1])
    m = max((Fr(abs(c), lead) for c in p[:-1]), default=Fr(0))
    b = 1
    while b <= 1 + m:
        b *= 2
    return Fr(b)


def isolate(p, lo: Fr = Fr(0)) -> list[tuple[Fr, Fr]]:
    """Isolating intervals ``[a, b]`` (``[r, r]`` for an exact root) of the distinct real roots
    of ``p`` greater than ``lo``. Ends of non-degenerate intervals are not roots."""
    sf = squarefree(p)
    if len(sf) <= 1:
        return []
    seq = sturm_chain(sf)
    hi = cauchy(sf)
    exact: set[Fr] = set()
    out: list[tuple[Fr, Fr]] = []
    stack = [(lo, hi)]
    while stack:
        a, b = stack.pop()
        c = count_roots(seq, a, b)
        if c == 0:
            continue
        if sgn_at(sf, b) == 0:
            exact.add(b)
            if c == 1:
                continue
        elif c == 1 and sgn_at(sf, a) != 0:
            out.append((a, b))
            continue
        m = (a + b) / 2
        stack += [(a, m), (m, b)]
    return sorted(out + [(r, r) for r in exact])


def refine(p, a: Fr, b: Fr, rel: Fr = Fr(1, 2 ** 90)) -> tuple[Fr, Fr]:
    """Bisect the isolating interval of a simple root of square-free ``p``."""
    if a == b:
        return a, b
    sb = sgn_at(p, b)
    while b - a > rel * max(a, Fr(1, 2 ** 1100)) or sgn_at(p, a) == 0:
        m = (a + b) / 2
        sm = sgn_at(p, m)
        if sm == 0:
            return m, m
        if sm == sb:
            b = m
        else:
            a = m
    return a, b


def odd_positive_roots(p) -> tuple[list[tuple[Fr, Fr]], list[tuple[Fr, Fr]]]:
    """(odd, even) multiplicity positive roots of ``p``; intervals refined to 2^-90."""
    p = strip0(p)
    if len(p) <= 1:
        return [], []
    sf = squarefree(p)
    odd, even = [], []
    for a, b in isolate(sf):
        a, b = refine(sf, a, b)
        if a == b:
            # exact root: multiplicity from the derivative chain
            k, q = 0, p
            while q and sgn_at(q, a) == 0:
                q = deriv(q)
                k += 1
            (odd if k % 2 else even).append((a, b))
            continue
        (odd if sgn_at(p, a) != sgn_at(p, b) else even).append((a, b))
    return odd, even


# ------------------------------------------------------------------------------------------
# exact transfer function by interpolated determinants
# ------------------------------------------------------------------------------------------
def bareiss_det(M):
    M = [list(r) for r in M]
    n = len(M)
    if n == 0:
        return 1
    sign, prev = 1, 1
    for k in range(n - 1):
        if M[k][k] == 0:
            sw = next((i for i in range(k + 1, n) if M[i][k] != 0), None)
            if sw is None:
                return 0
            M[k], M[sw] = M[sw], M[k]
            sign = -sign
        for i in range(k + 1, n):
            for j in range(k + 1, n):
                M[i][j] = (M[i][j] * M[k][k] - M[i][k] * M[k][j]) // prev
        prev = M[k][k]
    return sign * M[n - 1][n - 1]


def charpoly_interp(Mi):
    """``det(x I - Mi)`` (integer matrix) by evaluation at ``0..n`` and Newton interpolation."""
    n = len(Mi)
    ys = [bareiss_det([[(k if i == j else 0) - Mi[i][j] for j in range(n)] for i in range(n)])
          for k in range(n + 1)]
    # divided differences on integer nodes
    dd = [Fr(y) for y in ys]
    coef = [dd[0]]
    for lvl in range(1, n + 1):
        dd = [(dd[i + 1] - dd[i]) / lvl for i in range(len(dd) - 1)]
        coef.append(dd[0])
    # Newton form -> monomial
    poly = [Fr(0)]
    for k in range(n, -1, -1):
        # poly <- poly * (x - k) + coef[k]
        new = [Fr(0)] * (len(poly) + 1)
        for i, c in enumerate(poly):
            new[i + 1] += c
            new[i] -= k * c
        new[0] += coef[k]
        poly = new
    poly = [c for c in poly]
    while poly and poly[-1] == 0:
        poly.pop()
    assert all(c.denominator == 1 for c in poly)
    return [int(c) for c in poly]


def _dy(x: float) -> Fr:
    return Fr(float(x))


@dataclass
class Oracle:
    num: IPoly
    den: IPoly
    hidden: IPoly
    dt: float | None

    # ---- construction ------------------------------------------------------------------
    @classmethod
    def from_ss(cls, A, B, C, D, dt=None) -> Oracle:
        A = np.atleast_2d(np.asarray(A, float)) if np.size(A) else np.zeros((0, 0))
        n = A.shape[0]
        d = _dy(np.asarray(D, float).ravel()[0])
        if n == 0:
            return cls.from_q([d], [Fr(1)], dt)
        B = np.asarray(B, float).reshape(n, 1)
        C = np.asarray(C, float).reshape(1, n)
        Af = [[_dy(A[i, j]) for j in range(n)] for i in range(n)]
        Mf = [[Af[i][j] - _dy(B[i, 0]) * _dy(C[0, j]) for j in range(n)] for i in range(n)]
        den_l = math.lcm(*(x.denominator for r in Af + Mf for x in r))
        # chi_X(s) = det(sI - X); with Y = den_l X: det(x I - Y) = den_l^n chi_X(x / den_l)
        Ai = [[int(x * den_l) for x in r] for r in Af]
        Mi = [[int(x * den_l) for x in r] for r in Mf]
        pa, pm = charpoly_interp(Ai), charpoly_interp(Mi)
        # chi_X(s) coefficients: c_i / den_l^(n - i)
        ca = [Fr(c, den_l ** (n - i)) for i, c in enumerate(pa)]
        cm = [Fr(c, den_l ** (n - i)) for i, c in enumerate(pm)]
        numq = [d * a + (m - a) for a, m in zip(ca, cm, strict=True)]
        return cls.from_q(numq, ca, dt)

    @classmethod
    def from_tf(cls, num, den, dt=None) -> Oracle:
        nq = [_dy(c) for c in np.ravel(num)][::-1]
        dq = [_dy(c) for c in np.ravel(den)][::-1]
        return cls.from_q(nq, dq, dt)

    @classmethod
    def from_q(cls, numq, denq, dt) -> Oracle:
        lc = math.lcm(*(c.denominator for c in list(numq) + list(denq)))
        ni = trim([int(c * lc) for c in numq])
        di = trim([int(c * lc) for c in denq])
        if not ni:
            return cls([], prim_pos(di), prim_pos(di), dt)
        g = pgcd(ni, di)
        if len(g) > 1:
            ni, di = exact_div(ni, g), exact_div(di, g)
        else:
            g = [1]
        if di[-1] < 0:
            ni, di = [-c for c in ni], [-c for c in di]
        return cls(ni, di, g, dt)

    # ---- evaluation --------------------------------------------------------------------
    def L_at(self, pr: Fr, pi: Fr) -> tuple[Fr, Fr]:
        def cv(p):
            ar = ai = Fr(0)
            for c in reversed(p):
                ar, ai = ar * pr - ai * pi + c, ar * pi + ai * pr
            return ar, ai
        nr, ni = cv(self.num)
        dr, di = cv(self.den)
        q = dr * dr + di * di
        return (nr * dr + ni * di) / q, (ni * dr - nr * di) / q

    def boundary_point(self, v: Fr) -> tuple[Fr, Fr]:
        """Complex boundary point for parameter ``v`` (``jv`` or ``(1+jv)/(1-jv)``)."""
        if not self.dt:
            return Fr(0), v
        q = 1 + v * v
        return (1 - v * v) / q, 2 * v / q

    def w_of(self, v: Fr) -> float:
        return 2 * math.atan(float(v)) / self.dt if self.dt else float(v)

    # ---- boundary polynomials in v -----------------------------------------------------
    def _cpoly(self, p, m):
        """``p`` on the boundary as (real, imag) integer polynomials in ``v``."""
        if not self.dt:
            re, im = [], []
            for k, c in enumerate(p):
                mono = [0] * k + [c]
                ph = k % 4  # j^k
                if ph == 0:
                    re = add(re, mono)
                elif ph == 1:
                    im = add(im, mono)
                elif ph == 2:
                    re = sub(re, mono)
                else:
                    im = sub(im, mono)
            return re, im

        # (1 + jv)^k (1 - jv)^(m - k)
        def cmul(a, b):
            return sub(mul(a[0], b[0]), mul(a[1], b[1])), add(mul(a[0], b[1]), mul(a[1], b[0]))
        plus, minus = [([1], [])], [([1], [])]
        for _ in range(m):
            plus.append(cmul(plus[-1], ([1], [0, 1])))
            minus.append(cmul(minus[-1], ([1], [0, -1])))
        re, im = [], []
        for k, c in enumerate(p):
            if c:
                t = cmul(plus[k], minus[m - k])
                re, im = add(re, scale(t[0], c)), add(im, scale(t[1], c))
        return re, im

    def boundary(self):
        m = max(len(self.num), len(self.den)) - 1
        Nr, Ni = self._cpoly(self.num, m)
        Dr, Di = self._cpoly(self.den, m)
        return Nr, Ni, Dr, Di

    def PQR(self):
        if getattr(self, "_pqr", None) is not None:
            return self._pqr
        self._pqr = self._PQR()
        return self._pqr

    def _PQR(self):
        Nr, Ni, Dr, Di = self.boundary()
        N2 = add(mul(Nr, Nr), mul(Ni, Ni))
        V = add(mul(Dr, Dr), mul(Di, Di))
        P = sub(N2, V)
        R = add(mul(Nr, Dr), mul(Ni, Di))
        Q = sub(mul(Ni, Dr), mul(Nr, Di))
        return P, Q, R, V

    # ---- crossings ---------------------------------------------------------------------
    def crossings(self) -> dict:
        P, Q, R, V = self.PQR()
        out = {"gain": [], "phase": [], "gain_tangent": [], "phase_tangent": [],
               "P_zero": not P, "Q_zero": not Q}
        if P:
            odd, even = odd_positive_roots(P)
            for a, b in odd:
                out["gain"].append(self._gain_entry(a, b, Q, R))
            for a, b in even:
                out["gain_tangent"].append((a, b, self.w_of(a)))
        if Q and R:
            Qr = strip0(Q)
            g = pgcd(Qr, R)
            while len(g) > 1:
                Qr = exact_div(Qr, g)
                g = pgcd(Qr, g)
            odd, even = odd_positive_roots(Qr)
            Rs = squarefree(strip0(R)) if len(strip0(R)) > 1 else strip0(R)
            for kind, lst in (("phase", odd), ("phase_tangent", even)):
                for a, b in lst:
                    a, b = self._sep(Rs, R, a, b, Qr)
                    if sgn_at(R, a) < 0:
                        if kind == "phase":
                            out["phase"].append(self._phase_entry(a, b, R, V))
                        else:
                            out["phase_tangent"].append((a, b, self.w_of(a)))
        # endpoints: w = 0 and (discrete) Nyquist, when L is finite, real and negative there
        ends = [(0.0, Fr(1) if self.dt else Fr(0))]
        if self.dt:
            ends.append((math.pi / self.dt, Fr(-1)))
        for w, z in ends:
            dv = fval(self.den, z)
            if dv != 0:
                lv = fval(self.num, z) / dv
                if lv < 0:
                    out["phase"].append({"w": w, "v": None, "gm": -1 / lv, "endpoint": True})
        # continuous: w -> inf, L -> D (ratio of the leading coefficients); D < 0 is a phase
        # crossing with GM -1/D
        if not self.dt and len(trim(self.num)) == len(trim(self.den)):
            lv = trim(self.num)[-1] / trim(self.den)[-1]
            if lv < 0:
                out["phase"].append({"w": math.inf, "v": None, "gm": -1 / lv,
                                     "endpoint": True})
        out["gain"].sort(key=lambda e: e["w"])
        out["phase"].sort(key=lambda e: e["w"])
        return out

    def _sep(self, Rs, R, a, b, Qr):
        """Shrink ``[a, b]`` (one simple root of Qr's square-free part) until R has no root."""
        if a == b:
            return a, b
        sfq = squarefree(Qr)
        seq = sturm_chain(Rs) if len(Rs) > 1 else None
        for _ in range(3000):
            if sgn_at(R, a) != 0 and (seq is None or count_roots(seq, a, b) == 0):
                return a, b
            m = (a + b) / 2
            sm = sgn_at(sfq, m)
            if sm == 0:
                return m, m
            if sm == sgn_at(sfq, b):
                b = m
            else:
                a = m
        raise AssertionError("R not separated")

    def _tighten(self, sf, a, b, fn, rel=Fr(1, 2 ** 100)):
        """Refine ``[a, b]`` (one root of square-free ``sf``) until ``fn`` agrees at both ends
        to ``rel`` (near a boundary pole the margin varies fast with the frequency)."""
        if a == b:
            return a, b
        sb = sgn_at(sf, b)
        for _ in range(4000):
            fa, fb = fn(a), fn(b)
            if abs(fa - fb) <= rel * max(abs(fa), abs(fb)):
                break
            m = (a + b) / 2
            sm = sgn_at(sf, m)
            if sm == 0:
                return m, m
            if sm == sb:
                b = m
            else:
                a = m
        return a, b

    def _gain_entry(self, a, b, Q, R):
        P = self.PQR()[0]
        sf = squarefree(strip0(P))

        def ang(v):
            lr, li = self.L_at(*self.boundary_point(v))
            m = max(abs(lr), abs(li))
            return Fr(math.atan2(float(-li / m), float(-lr / m)))
        a, b = self._tighten(sf, a, b, lambda v: self.L_at(*self.boundary_point(v))[0])
        a, b = self._tighten(sf, a, b, lambda v: self.L_at(*self.boundary_point(v))[1])
        mid = (a + b) / 2
        lr, li = self.L_at(*self.boundary_point(mid))
        m = max(abs(lr), abs(li))
        pm = math.degrees(math.atan2(float(-li / m), float(-lr / m)))
        return {"w": self.w_of(mid), "v": (a, b), "pm": pm, "L": (lr, li)}

    def _phase_entry(self, a, b, R, V):
        Q = self.PQR()[1]
        Qr = strip0(Q)
        sf = squarefree(Qr)
        a, b = self._tighten(sf, a, b, lambda v: self.L_at(*self.boundary_point(v))[0])
        mid = (a + b) / 2
        lr, _li = self.L_at(*self.boundary_point(mid))
        return {"w": self.w_of(mid), "v": (a, b), "gm": -1 / lr, "endpoint": False}

    # ---- stability ---------------------------------------------------------------------
    def closed_loop_poly(self):
        s = add(self.num, self.den)
        if len(s) < len(self.den):
            return None
        return mul(self.hidden, s)

    def closed_loop_stable(self):
        p = self.closed_loop_poly()
        if p is None:
            return None
        return schur_cohn(p) if self.dt else hurwitz_minors(p)

    def sensitivity_parts(self, kind, shift=Fr(0)):
        n, d = self.num, self.den
        q = add(n, d)
        if kind == "T":
            return n, q
        return add(scale(d, shift.denominator), scale(q, shift.numerator)), scale(q, shift.denominator)


def hurwitz_minors(p) -> bool:
    """All roots in the open LHP via leading principal minors of the Hurwitz matrix."""
    p = trim(p)
    n = len(p) - 1
    if n <= 0:
        return n == 0
    if p[-1] < 0:
        p = [-c for c in p]
    a = p[::-1]  # a0 s^n + a1 s^(n-1) + ...
    if any(c <= 0 for c in a):
        return False

    def coef(k):
        return a[k] if 0 <= k <= n else 0
    H = [[coef(2 * (j + 1) - (i + 1)) for j in range(n)] for i in range(n)]
    return all(bareiss_det([row[:k] for row in H[:k]]) > 0 for k in range(1, n + 1))


def schur_cohn(p) -> bool:
    """All roots strictly inside the unit circle (Schur-Cohn reduction, exact)."""
    q = [Fr(c) for c in trim(p)]
    while len(q) > 1:
        a0, an = q[0], q[-1]
        if abs(a0) >= abs(an):
            return False
        rev = q[::-1]
        # (an q - a0 q*) / z
        r = [an * x - a0 * y for x, y in zip(q, rev, strict=True)]
        assert r[0] == 0
        q = r[1:]
        while q and q[-1] == 0:
            return False  # degree drop: cannot happen when |a0| < |an|
    return len(q) == 1 and q[0] != 0


# ------------------------------------------------------------------------------------------
# resolvent check (no transfer function)
# ------------------------------------------------------------------------------------------
def resolvent(A, B, C, D, pr: Fr, pi: Fr) -> tuple[Fr, Fr]:
    """``C (pI - A)^-1 B + D`` by complex-rational Gauss-Jordan with full pivot search."""
    A = np.atleast_2d(np.asarray(A, float))
    n = A.shape[0]
    B = np.asarray(B, float).reshape(n)
    C = np.asarray(C, float).reshape(n)
    M = [[((pr if i == j else Fr(0)) - _dy(A[i, j]), pi if i == j else Fr(0)) for j in range(n)]
         + [(_dy(B[i]), Fr(0))] for i in range(n)]
    for k in range(n):
        piv = next(i for i in range(k, n) if M[i][k] != (0, 0))
        M[k], M[piv] = M[piv], M[k]
        ar, ai = M[k][k]
        q = ar * ar + ai * ai
        ir, ii = ar / q, -ai / q
        M[k] = [(x * ir - y * ii, x * ii + y * ir) for x, y in M[k]]
        for i in range(n):
            if i != k and M[i][k] != (0, 0):
                fr_, fi = M[i][k]
                M[i] = [(x - (fr_ * u - fi * w), y - (fr_ * w + fi * u))
                        for (x, y), (u, w) in zip(M[i], M[k], strict=True)]
    gr, gi = _dy(np.asarray(D, float).ravel()[0]), Fr(0)
    for j in range(n):
        gr += _dy(C[j]) * M[j][n][0]
        gi += _dy(C[j]) * M[j][n][1]
    return gr, gi


# ------------------------------------------------------------------------------------------
# peaks
# ------------------------------------------------------------------------------------------
def peak_polys(o: Oracle, P, Q):
    """``U = |P|^2``, ``V = |Q|^2`` on the boundary, polynomials in ``v``."""
    m = max(len(P), len(Q)) - 1
    Pr, Pi = o._cpoly(P, m)
    Qr, Qi = o._cpoly(Q, m)
    return add(mul(Pr, Pr), mul(Pi, Pi)), add(mul(Qr, Qr), mul(Qi, Qi))


def bound_holds(U, V, g2: Fr) -> bool:
    """``U/V <= g2`` for all ``v >= 0`` (and the limit), proven by odd-root isolation."""
    G = sub(scale(V, g2.numerator), scale(U, g2.denominator))
    if not G:
        return True
    if sgn_at(G, Fr(0)) < 0 or G[-1] < 0:
        return False
    odd, _even = odd_positive_roots(G)
    return not odd


def attained(U, V, g2: Fr) -> bool:
    """``sup U/V >= g2`` over ``v >= 0`` including the limit ``v -> inf``."""
    G = sub(scale(V, g2.numerator), scale(U, g2.denominator))
    if not G or sgn_at(G, Fr(0)) <= 0 or G[-1] < 0:
        return True
    Gs = strip0(G)
    if len(Gs) > 1 and isolate(Gs):
        return True
    lim = Fr(U[-1], V[-1]) if len(U) == len(V) else Fr(0)
    return lim >= g2
