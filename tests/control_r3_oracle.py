"""Exact oracle for the round-3 control re-check (helper module, not collected by pytest).

Written by the round-3 re-checker. It shares no code and no method with
``aeroforge.control.frequency``, with ``tests/control_verify_oracle.py`` (pencils, Brent) or with
``tests/control_recheck_oracle.py`` (Faddeev-LeVerrier, Sturm sequences).

Method (all in exact rational / integer arithmetic; every binary64 number is a rational):

* Transfer function. For a SISO realisation ``(A, B, C, D)`` the matrix determinant lemma gives
  ``det(sI - A + BC) = det(sI - A) (1 + C (sI - A)^-1 B)``, so
  ``L(s) = D + (chi_{A - BC}(s) - chi_A(s)) / chi_A(s)``. Characteristic polynomials are
  computed by an exact similarity reduction to upper Hessenberg form followed by the
  Hessenberg determinant recurrence. Hidden modes are removed by an exact polynomial gcd.
* Boundary. Continuous: ``s = j w``. Discrete: ``z = (1 + j t)/(1 - j t)`` with
  ``t = tan(w dt / 2)``; numerator and denominator are multiplied by ``(1 - j t)^m``.
  ``N = Nr + j Ni``, ``Dn = Dr + j Di`` are polynomials in ``w`` (or ``t``) with rational
  coefficients.
* Gain crossings: real roots ``> 0`` of odd multiplicity of ``P = |N|^2 - |Dn|^2``.
  Phase crossings: roots of odd multiplicity of ``Q = Im(N conj Dn)`` with
  ``R = Re(N conj Dn) < 0`` there. A common root of ``Q`` and ``R`` is ``L = 0`` or a pole,
  not a crossing. ``w = 0``, (discrete) the Nyquist frequency and (continuous) ``w = inf``
  (``L = D``) are phase crossings when ``L`` is finite, real and negative there (the module's
  convention).
* Real roots are isolated by Descartes' rule of signs with interval bisection (the
  Vincent-Collins-Akritas scheme) on the square-free part, and refined by exact bisection.
  Odd multiplicity is decided from the sign of the full polynomial at the ends of the
  isolating interval.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from fractions import Fraction as Fr

import numpy as np

Poly = list[Fr]  # coefficients, lowest degree first


# ------------------------------------------------------------------------------------------
# polynomial arithmetic over Q
# ------------------------------------------------------------------------------------------
def _trim(p: Poly) -> Poly:
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def padd(p: Poly, q: Poly) -> Poly:
    n = max(len(p), len(q))
    return _trim([(p[i] if i < len(p) else 0) + (q[i] if i < len(q) else 0) for i in range(n)])


def pneg(p: Poly) -> Poly:
    return [-c for c in p]


def psub(p: Poly, q: Poly) -> Poly:
    return padd(p, pneg(q))


def pmul(p: Poly, q: Poly) -> Poly:
    if not p or not q:
        return []
    out = [Fr(0)] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        if a == 0:
            continue
        for j, b in enumerate(q):
            if b:
                out[i + j] += a * b
    return _trim(out)


def pscale(p: Poly, c: Fr) -> Poly:
    return _trim([c * a for a in p])


def pdivmod(p: Poly, q: Poly) -> tuple[Poly, Poly]:
    p, q = _trim(p), _trim(q)
    if not q:
        raise ZeroDivisionError
    r = list(p)
    out = [Fr(0)] * max(len(p) - len(q) + 1, 1)
    lq = q[-1]
    while len(r) >= len(q) and r:
        c = r[-1] / lq
        k = len(r) - len(q)
        out[k] = c
        for i, b in enumerate(q):
            r[i + k] -= c * b
        r = _trim(r)
    return _trim(out), r


def pgcd(p: Poly, q: Poly) -> Poly:
    p, q = _trim(p), _trim(q)
    while q:
        _, r = pdivmod(p, q)
        p, q = q, _primitive(r)
    if not p:
        return []
    return pscale(p, 1 / p[-1])


def _primitive(p: Poly) -> Poly:
    """Scale to integer coefficients with gcd 1 (keeps sizes down in Euclid)."""
    p = _trim(p)
    if not p:
        return p
    den = 1
    for c in p:
        den = den * c.denominator // math.gcd(den, c.denominator)
    ints = [int(c * den) for c in p]
    g = 0
    for c in ints:
        g = math.gcd(g, c)
    return [Fr(c // g) for c in ints]


def pderiv(p: Poly) -> Poly:
    return _trim([i * p[i] for i in range(1, len(p))])


def peval(p: Poly, x: Fr) -> Fr:
    acc = Fr(0)
    for c in reversed(p):
        acc = acc * x + c
    return acc


def squarefree(p: Poly) -> Poly:
    p = _trim(p)
    if len(p) <= 2:
        return p
    g = pgcd(p, pderiv(p))
    return pdivmod(p, g)[0] if len(g) > 1 else p


# ------------------------------------------------------------------------------------------
# characteristic polynomial: exact Hessenberg reduction + recurrence
# ------------------------------------------------------------------------------------------
def charpoly(M: list[list[Fr]]) -> Poly:
    n = len(M)
    H = [row[:] for row in M]
    for k in range(n - 2):
        piv = next((i for i in range(k + 1, n) if H[i][k] != 0), None)
        if piv is None:
            continue
        if piv != k + 1:
            H[piv], H[k + 1] = H[k + 1], H[piv]
            for row in H:
                row[piv], row[k + 1] = row[k + 1], row[piv]
        for i in range(k + 2, n):
            if H[i][k] == 0:
                continue
            m = H[i][k] / H[k + 1][k]
            # row_i -= m row_{k+1};  col_{k+1} += m col_i  (similarity)
            for j in range(n):
                H[i][j] -= m * H[k + 1][j]
            for r in range(n):
                H[r][k + 1] += m * H[r][i]
    # p_0 = 1; p_m = (x - h_mm) p_{m-1} - sum_{i<m} h_{i,m} prod_{j=i+1..m} h_{j,j-1} p_{i-1}
    ps: list[Poly] = [[Fr(1)]]
    for m in range(n):
        pm = pmul([-H[m][m], Fr(1)], ps[m])
        prod = Fr(1)
        for i in range(m - 1, -1, -1):
            prod *= H[i + 1][i]
            if prod == 0:
                break
            if H[i][m] != 0:
                pm = psub(pm, pscale(ps[i], H[i][m] * prod))
        ps.append(pm)
    return ps[n]


# ------------------------------------------------------------------------------------------
# root isolation (Descartes / VCA bisection)
# ------------------------------------------------------------------------------------------
def _to_int(p: Poly) -> list[int]:
    return [int(c) for c in _primitive(p)]


def _taylor_shift1(c: list[int]) -> list[int]:
    """Coefficients of ``p(x + 1)``."""
    c = list(c)
    n = len(c)
    for i in range(n):
        for k in range(n - 2, i - 1, -1):
            c[k] += c[k + 1]
    return c


def _var(c: list[int]) -> int:
    s = [x for x in c if x != 0]
    return sum(1 for a, b in itertools.pairwise(s) if (a > 0) != (b > 0))


def _on01(c: list[int]) -> int:
    """Descartes bound for roots of ``c`` in (0, 1): variations of (1+x)^d c(1/(1+x))."""
    return _var(_taylor_shift1(list(reversed(c))))


def _affine(p: Poly, a: Fr, w: Fr) -> list[int]:
    """Integer coefficients of ``p(a + w x)``."""
    q: Poly = []
    for c in reversed(p):  # Horner in the polynomial ring
        q = padd(pmul(q, [a, w]), [c])
    return _to_int(q)


def isolate_positive(p: Poly) -> list[tuple[Fr, Fr]]:
    """Disjoint isolating intervals ``(a, b)`` (``a == b`` for an exact rational root) of the
    positive real roots of the square-free polynomial ``p``."""
    p = _trim(p)
    if len(p) <= 1:
        return []
    # strip roots at 0
    while p and p[0] == 0:
        p = p[1:]
    if len(p) <= 1:
        return []
    lc = abs(p[-1])
    bound = 1 + max(abs(c) / lc for c in p[:-1])
    B = Fr(1)
    while B < bound:
        B *= 2
    out: list[tuple[Fr, Fr]] = []
    stack = [(Fr(0), B)]
    while stack:
        a, b = stack.pop()
        v = _on01(_affine(p, a, b - a))
        if v == 0:
            continue
        if v == 1:
            out.append((a, b))
            continue
        m = (a + b) / 2
        if peval(p, m) == 0:
            out.append((m, m))
        stack.append((a, m))
        stack.append((m, b))
    out.sort()
    return out


def refine(p: Poly, a: Fr, b: Fr, rel: Fr = Fr(1, 2 ** 90)) -> tuple[Fr, Fr]:
    """Bisect the isolating interval of the single root of square-free ``p`` in ``(a, b)``."""
    if a == b:
        return a, b
    p = _strip0(p)  # a root at 0 would make the sign at a = 0 useless
    fa = peval(p, a)
    while b - a > rel * b:
        m = (a + b) / 2
        fm = peval(p, m)
        if fm == 0:
            return m, m
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return a, b


def _strip0(p: Poly) -> Poly:
    p = _trim(p)
    while p and p[0] == 0:
        p = p[1:]
    return p


def _sign(x: Fr) -> int:
    return (x > 0) - (x < 0)


def odd_roots(P: Poly) -> list[tuple[Fr, Fr]]:
    """Isolating intervals of the positive roots of odd multiplicity of ``P``."""
    P = _trim(P)
    while P and P[0] == 0:  # roots at 0 are not positive roots; keep ends of (0, b) nonzero
        P = P[1:]
    sf = squarefree(P)
    out = []
    for a, b in isolate_positive(sf):
        if a == b:
            # exact rational root: multiplicity by repeated exact division
            m, q = 0, P
            while True:
                quo, rem = pdivmod(q, [-a, Fr(1)])
                if rem:
                    break
                m, q = m + 1, quo
            if m % 2:
                out.append((a, b))
        else:
            a, b = _strict(sf, a, b)
            if _sign(peval(P, a)) * _sign(peval(P, b)) < 0:
                out.append((a, b))
    return out


def _strict(sf: Poly, a: Fr, b: Fr) -> tuple[Fr, Fr]:
    """Shrink ``(a, b)`` (one root of square-free ``sf`` inside) so that neither end is a root
    of ``sf`` (an end may be an exactly found neighbouring root)."""
    if peval(sf, a) == 0:
        k = 1
        while True:
            a2 = a + (b - a) / 2 ** k
            if peval(sf, a2) != 0 and _on01(_affine(sf, a2, b - a2)) == 1:
                a = a2
                break
            k += 1
    if peval(sf, b) == 0:
        k = 1
        while True:
            b2 = b - (b - a) / 2 ** k
            if peval(sf, b2) != 0 and _on01(_affine(sf, a, b2 - a)) == 1:
                b = b2
                break
            k += 1
    return a, b


# ------------------------------------------------------------------------------------------
# loop
# ------------------------------------------------------------------------------------------
def _cpoly_pow(re: Poly, im: Poly, k: int) -> tuple[Poly, Poly]:
    """``(re + j im)^k`` as a pair of real polynomials."""
    r, i = [Fr(1)], []
    for _ in range(k):
        r, i = psub(pmul(r, re), pmul(i, im)), padd(pmul(r, im), pmul(i, re))
    return r, i


@dataclass
class ExactLoop:
    """Exact transfer function ``num/den`` of a binary64 SISO realisation."""

    num: Poly
    den: Poly
    dt: float | None
    D: Fr
    order_removed: int = 0
    _bnd: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_ss(cls, A, B, C, D, dt=None) -> ExactLoop:
        A = np.atleast_2d(np.asarray(A, float))
        n = A.shape[0] if A.size else 0
        B = np.asarray(B, float).reshape(n, 1)
        C = np.asarray(C, float).reshape(1, n)
        d = Fr(float(np.asarray(D, float).ravel()[0]))
        Af = [[Fr(float(A[i, j])) for j in range(n)] for i in range(n)]
        Bf = [Fr(float(B[i, 0])) for i in range(n)]
        Cf = [Fr(float(C[0, j])) for j in range(n)]
        ABC = [[Af[i][j] - Bf[i] * Cf[j] for j in range(n)] for i in range(n)]
        chiA = charpoly(Af) if n else [Fr(1)]
        chiABC = charpoly(ABC) if n else [Fr(1)]
        nn = psub(chiABC, chiA)
        num = padd(pscale(chiA, d), nn)
        den = chiA
        g = pgcd(num, den) if num else den
        removed = 0
        if num and len(g) > 1:
            num, den = pdivmod(num, g)[0], pdivmod(den, g)[0]
            removed = len(g) - 1
        if not num:
            den = [Fr(1)]
        return cls(num, den, None if not dt else float(dt), d, removed)

    # -- evaluation -------------------------------------------------------------------
    def value(self, re: Fr, im: Fr) -> tuple[Fr, Fr]:
        """``L`` at the complex rational point ``re + j im`` (exact)."""
        def ev(p):
            ar, ai = Fr(0), Fr(0)
            for c in reversed(p):
                ar, ai = ar * re - ai * im + c, ar * im + ai * re
            return ar, ai
        nr, ni = ev(self.num)
        dr, di = ev(self.den)
        d = dr * dr + di * di
        if d == 0:
            raise ZeroDivisionError("pole")
        return (nr * dr + ni * di) / d, (ni * dr - nr * di) / d

    def boundary(self) -> tuple[Poly, Poly, Poly, Poly]:
        """``Nr, Ni, Dr, Di`` as polynomials in ``w`` (continuous) or ``t`` (discrete)."""
        if "b" in self._bnd:
            return self._bnd["b"]
        if not self.dt:
            def split(p):
                re, im = [], []
                for k, c in enumerate(p):
                    sgn = 1 if (k // 2) % 2 == 0 else -1
                    if k % 2 == 0:
                        re = padd(re, [Fr(0)] * k + [sgn * c])
                    else:
                        im = padd(im, [Fr(0)] * k + [sgn * c])
                return re, im
            out = (*split(self.num), *split(self.den))
        else:
            m = max(len(self.num), len(self.den)) - 1

            def sub(p):
                re, im = [], []
                for k, c in enumerate(p):
                    if c == 0:
                        continue
                    ar, ai = _cpoly_pow([Fr(1)], [Fr(0), Fr(1)], k)  # (1 + j t)^k
                    br, bi = _cpoly_pow([Fr(1)], [Fr(0), Fr(-1)], m - k)  # (1 - j t)^(m-k)
                    pr, pi = psub(pmul(ar, br), pmul(ai, bi)), padd(pmul(ar, bi), pmul(ai, br))
                    re, im = padd(re, pscale(pr, c)), padd(im, pscale(pi, c))
                return re, im
            out = (*sub(self.num), *sub(self.den))
        self._bnd["b"] = out
        return out

    def _w(self, x: Fr) -> float:
        if not self.dt:
            return float(x)
        return 2.0 * math.atan(float(x)) / self.dt

    def point(self, x: Fr) -> tuple[Fr, Fr]:
        """Boundary point (exact) for parameter ``x`` (``w`` or ``t``)."""
        if not self.dt:
            return Fr(0), x
        d = 1 + x * x
        return (1 - x * x) / d, 2 * x / d

    # -- crossings ---------------------------------------------------------------------
    def crossings(self) -> dict[str, list[dict]]:
        Nr, Ni, Dr, Di = self.boundary()
        P = psub(padd(pmul(Nr, Nr), pmul(Ni, Ni)), padd(pmul(Dr, Dr), pmul(Di, Di)))
        Q = psub(pmul(Ni, Dr), pmul(Nr, Di))
        R = padd(pmul(Nr, Dr), pmul(Ni, Di))
        gain = []
        for a, b in odd_roots(P):
            a, b = refine(squarefree(P), a, b)
            x = (a + b) / 2
            lr, li = self.value(*self.point(x))
            gain.append({"w": self._w(x), "x": x, "pm": _pm(lr, li)})
        phase = []
        Qsf = _strip0(squarefree(Q)) if Q else []
        G = pgcd(Qsf, R) if (Q and R) else []
        Gsf = squarefree(G) if len(G) > 1 else []
        for a, b in (odd_roots(Q) if Q else []):
            if Gsf and a != b and _sign(peval(Gsf, a)) * _sign(peval(Gsf, b)) < 0:
                continue  # common root of Q and R: L = 0 or a pole
            if Gsf and a == b and peval(Gsf, a) == 0:
                continue
            a, b = refine(Qsf, a, b, Fr(1, 2 ** 60))
            # shrink until R has no root in [a, b]
            for _ in range(400):
                if a == b or (_on01(_affine(R, a, b - a)) == 0 and peval(R, a) != 0
                               and peval(R, b) != 0):
                    break
                m = (a + b) / 2
                if peval(Qsf, m) == 0:
                    a = b = m
                    break
                if _sign(peval(Qsf, m)) == _sign(peval(Qsf, a)):
                    a = m
                else:
                    b = m
            rs = _sign(peval(R, a))
            if rs < 0:
                x = (a + b) / 2
                lr, li = self.value(*self.point(x))
                phase.append({"w": self._w(x), "x": x, "gm": float(1 / abs(lr))})
        # endpoints
        ends = [(Fr(0), 0.0)]
        if self.dt:
            ends.append((None, math.pi / self.dt))
        for x, w in ends:
            try:
                if x is None:
                    lr, li = self.value(Fr(-1), Fr(0))
                else:
                    lr, li = self.value(*self.point(x))
            except ZeroDivisionError:
                continue
            if li == 0 and lr < 0:
                phase.append({"w": w, "x": x, "gm": float(1 / abs(lr))})
        # continuous: w -> inf, L -> D; D < 0 is a phase crossing (GM -1/D)
        if not self.dt and self.D < 0:
            phase.append({"w": math.inf, "x": None, "gm": float(1 / abs(self.D))})
        phase.sort(key=lambda c: c["w"])
        return {"gain": gain, "phase": phase}

    def G_minus_D(self, p: complex) -> complex:
        """Exact ``L(p) - D`` at the binary64 complex point ``p``, rounded to complex."""
        lr, li = self.value(Fr(p.real), Fr(p.imag))
        return complex(float(lr - self.D), float(li))


def _pm(lr: Fr, li: Fr) -> float:
    ang = math.degrees(math.atan2(float(li), float(lr)))
    pm = ang + 180.0
    pm = (pm + 180.0) % 360.0 - 180.0
    return 180.0 if pm == -180.0 else pm


# ------------------------------------------------------------------------------------------
# comparison with the module
# ------------------------------------------------------------------------------------------
FREQ_RTOL = 1e-9  # unflagged crossing frequency, relative (expectation X1)
_SLACK = 1e-12    # relative slack when testing membership in an interval


def _near(w: float, y: float) -> bool:
    return w == y or (math.isfinite(w) and math.isfinite(y)
                      and abs(w - y) <= FREQ_RTOL * max(w, 1e-300))


def _inside(w: float, lo: float, hi: float) -> bool:
    if math.isinf(w):  # the w = inf endpoint (continuous loops, L(inf) = D < 0)
        return lo <= w <= hi
    s = _SLACK * max(abs(w), 1e-300)
    return lo - s <= w <= hi + s


def compare(cr, ex: dict[str, list[dict]]) -> dict[str, list]:
    """Classify the module's ``lti.Crossovers`` ``cr`` against the exact crossings ``ex``.

    Returns lists: ``silent`` (exact crossings neither reported nor in a flagged interval of
    their kind), ``flagged`` (exact crossings covered only by a flag), ``spurious`` (reported
    crossings whose bracket holds no exact crossing), ``inaccurate`` (unflagged reported
    crossings farther than ``FREQ_RTOL`` from every exact one).
    """
    out: dict[str, list] = {"silent": [], "flagged": [], "spurious": [], "inaccurate": []}
    rep = {"gain": (np.asarray(cr.omega_gc), np.asarray(cr.omega_gc_bounds).reshape(-1, 2)),
           "phase": (np.asarray(cr.omega_pc), np.asarray(cr.omega_pc_bounds).reshape(-1, 2))}
    for kind in ("gain", "phase"):
        ws, bnds = rep[kind]
        fl = [f for f in cr.flags if f.get("kind") == kind]
        ill = [(f["interval"][0], f["interval"][1]) for f in fl
               if f["code"] == "crossing_ill_conditioned"]
        unres = [(f["interval"][0], f["interval"][1]) for f in fl
                 if f["code"] == "crossing_unresolved"]
        exw = [c["w"] for c in ex[kind]]
        for w in exw:
            near = any(_near(w, y) for y in ws)
            inb = any(_inside(w, lo, hi) for lo, hi in bnds) and any(
                _inside(w, lo, hi) for lo, hi in ill)
            if near or inb:
                continue
            if any(_inside(w, lo, hi) for lo, hi in unres):
                out["flagged"].append((kind, w))
            else:
                out["silent"].append((kind, w))
        for y, (lo, hi) in zip(ws, bnds, strict=True):
            if not any(_inside(w, min(lo, y), max(hi, y)) for w in exw) and not any(
                    _near(w, y) for w in exw):
                out["spurious"].append((kind, float(y)))
                continue
            is_ill = any(_inside(y, lo2, hi2) for lo2, hi2 in ill)
            if not is_ill and not any(_near(w, y) for w in exw):
                out["inaccurate"].append((kind, float(y)))
    return out


# ------------------------------------------------------------------------------------------
# exact peaks |S|, |T|, |S - 1/2| (H-infinity norms on the boundary)
# ------------------------------------------------------------------------------------------
def _peak_ratio(U: Poly, V: Poly, at_end: Fr | None) -> tuple[Fr, float]:
    """``sup_{x >= 0} U(x)/V(x)`` (``V > 0`` on the boundary) and the maximising ``w``.

    Candidates: ``x = 0``, the end value ``at_end`` (``x -> inf``) and every positive root of
    ``U'V - UV'`` (refined to 2^-90 relative; the value there is exact at the refined
    midpoint, so the supremum is approached from below by at most O(2^-180) relative).
    Returns the squared peak (exact rational) and the frequency as a float.
    """
    best = peval(U, Fr(0)) / peval(V, Fr(0))
    bx: Fr | None = Fr(0)
    if at_end is not None and at_end > best:
        best, bx = at_end, None
    crit = psub(pmul(pderiv(U), V), pmul(U, pderiv(V)))
    if crit:
        sf = _strip0(squarefree(crit))
        for a, b in isolate_positive(sf):
            a, b = refine(sf, a, b)
            x = (a + b) / 2
            v = peval(U, x) / peval(V, x)
            if v > best:
                best, bx = v, x
    return best, bx


def exact_peaks(loop: ExactLoop) -> dict[str, tuple[float, float, Fr]]:
    """Exact ``(peak, w, peak^2)`` of ``|S|``, ``|T|`` and ``|S - 1/2|`` (closed loop assumed
    stable by the caller). ``peak`` is ``sqrt`` of the exact rational, rounded to binary64."""
    Nr, Ni, Dr, Di = loop.boundary()
    Sr, Si = padd(Nr, Dr), padd(Ni, Di)          # 1 + L numerator: Num + Den
    V = padd(pmul(Sr, Sr), pmul(Si, Si))
    Us = padd(pmul(Dr, Dr), pmul(Di, Di))
    Ut = padd(pmul(Nr, Nr), pmul(Ni, Ni))
    Hr, Hi = psub(Dr, Nr), psub(Di, Ni)
    Uh = pscale(padd(pmul(Hr, Hr), pmul(Hi, Hi)), Fr(1, 4))
    out = {}
    for name, U in (("ms", Us), ("mt", Ut), ("s_half", Uh)):
        if loop.dt:
            lr, li = loop.value(Fr(-1), Fr(0))  # Nyquist, z = -1
            if name == "ms":
                e = 1 / ((1 + lr) ** 2 + li ** 2)
            elif name == "mt":
                e = (lr * lr + li * li) / ((1 + lr) ** 2 + li ** 2)
            else:
                e = ((1 - lr) ** 2 + li ** 2) / (4 * ((1 + lr) ** 2 + li ** 2))
        else:
            dU, dV = len(_trim(U)), len(_trim(V))
            e = (U[-1] / V[-1]) if dU == dV else (Fr(0) if dU < dV else None)
        sq, x = _peak_ratio(U, V, e)
        w = math.inf if x is None and not loop.dt else (math.pi / loop.dt if x is None
                                                         else loop._w(x))
        out[name] = (math.sqrt(float(sq)), w, sq)
    return out


def frac_le(x: float, sq: Fr) -> bool:
    """``x <= sqrt(sq)`` exactly (``x`` a binary64 number, ``sq`` an exact square)."""
    if x <= 0:
        return True
    if math.isinf(x):
        return False
    return Fr(x) * Fr(x) <= sq


def frac_ge(x: float, sq: Fr) -> bool:
    """``x >= sqrt(sq)`` exactly."""
    if math.isinf(x) and x > 0:
        return True
    if x < 0:
        return sq == 0 and False
    return Fr(x) * Fr(x) >= sq
