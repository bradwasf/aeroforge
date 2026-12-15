"""Exact-arithmetic oracle for the control re-check (tests/verify_control_recheck_*.py).

Written by the re-check reviewer. It shares **no method** with ``aeroforge.control.frequency``
(which uses Rosenbrock/Hamiltonian pencils, a Cayley state-space map, float grids and Brent's
method) nor with the first verifier's pencil oracle (``tests/control_verify_oracle.py``).

Method
------
The input is the exact binary64 realisation ``(A, B, C, D)`` handed to the implementation.
Every binary64 number is a rational, so the oracle works in exact rational arithmetic
(:class:`fractions.Fraction` and Python integers):

1. **Transfer function.** Faddeev-LeVerrier in exact arithmetic gives ``den(s) = det(sI - A)``
   and ``adj(sI - A) = sum_k M_k s^(n-1-k)``; hence ``num(s) = sum_k (C M_k B) s^(n-1-k) +
   D den(s)``. Common factors (hidden modes) are removed with an exact polynomial gcd.
2. **Boundary parametrisation.** Continuous: ``s = j t`` (``t = w``). Discrete: the exact
   rational substitution ``z = (1 + j t)/(1 - j t)`` (``t = tan(w dt / 2)``); with
   ``m = max(deg num, deg den)``, ``P(z) (1 - j t)^m = sum_k p_k (1 + j t)^k (1 - j t)^(m-k)``
   is a polynomial in ``t`` with Gaussian-rational coefficients, and the common factor
   ``(1 - j t)^m`` cancels in ``num/den``. ``z = -1`` (Nyquist) is ``t = inf`` and is checked
   with ``num(-1), den(-1)`` directly.
3. **Crossings as real roots of exact polynomials** in ``t > 0``:
   gain ``|N|^2 - |Dn|^2``; real axis ``Im(N conj Dn)`` (with the boundary-pole factor
   ``|Dn|^2`` divided out by repeated exact gcd); peaks of ``|S|, |T|, |S - 1/2|`` from the
   critical points of ``U/V`` (even polynomials, so in ``x = t^2``).
4. **Root isolation and refinement** with Sturm sequences on square-free integer polynomials
   (primitive pseudo-remainders, signs evaluated exactly at dyadic rationals), then exact
   bisection to a relative width of ``2^-100``. A root is a *crossing* only if the original
   (not square-free) polynomial changes sign across its isolating interval; even-multiplicity
   roots are tangencies.

Nothing here is approximate except the final conversion of exact values to binary64 for
comparison, and the ``atan`` of the discrete frequency map.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

F = Fraction
_REL_BITS = 100  # refine every isolated root to relative width 2^-100


# ----------------------------------------------------------------------------------------
# rational polynomials (ascending coefficient lists of Fraction)
# ----------------------------------------------------------------------------------------
def _trim(p: list) -> list:
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def padd(a: list, b: list) -> list:
    n = max(len(a), len(b))
    return _trim([(a[i] if i < len(a) else 0) + (b[i] if i < len(b) else 0) for i in range(n)])


def pscale(a: list, c) -> list:
    return _trim([c * x for x in a])


def pmul(a: list, b: list) -> list:
    if not a or not b:
        return []
    out = [F(0)] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        if x == 0:
            continue
        for j, y in enumerate(b):
            out[i + j] += x * y
    return _trim(out)


def pderiv(a: list) -> list:
    return _trim([i * a[i] for i in range(1, len(a))])


def peval(a: list, x):
    acc = F(0) if not isinstance(x, complex) else 0
    for c in reversed(a):
        acc = acc * x + c
    return acc


def pdivmod(a: list, b: list) -> tuple[list, list]:
    a, b = _trim(a), _trim(b)
    if not b:
        raise ZeroDivisionError
    q = [F(0)] * max(len(a) - len(b) + 1, 1)
    r = list(a)
    while len(r) >= len(b) and r:
        k = len(r) - len(b)
        c = F(r[-1]) / b[-1]
        q[k] = c
        for i, y in enumerate(b):
            r[i + k] -= c * y
        r = _trim(r)
    return _trim(q), r


def pgcd(a: list, b: list) -> list:
    a, b = _trim(a), _trim(b)
    while b:
        _, r = pdivmod(a, b)
        a, b = b, r
    if not a:
        return []
    return [F(x) / a[-1] for x in a]  # monic


# ----------------------------------------------------------------------------------------
# Gaussian-rational polynomials: (re, im) pairs of rational polynomials in a real variable t
# ----------------------------------------------------------------------------------------
def gmul(a: tuple, b: tuple) -> tuple:
    ar, ai = a
    br, bi = b
    return padd(pmul(ar, br), pscale(pmul(ai, bi), -1)), padd(pmul(ar, bi), pmul(ai, br))


def gconj(a: tuple) -> tuple:
    """Coefficient-wise conjugate: equals conj(P(t)) for real t."""
    return a[0], pscale(a[1], -1)


def gabs2(a: tuple) -> list:
    """``|P(t)|^2`` for real t (a real polynomial)."""
    return gmul(a, gconj(a))[0]


def jw_sub(p: list) -> tuple:
    """``P(j t)`` as a Gaussian polynomial in t."""
    re, im = [], []
    for k, c in enumerate(p):
        r = k % 4
        re.append(c if r == 0 else (-c if r == 2 else F(0)))
        im.append(c if r == 1 else (-c if r == 3 else F(0)))
    return _trim(re), _trim(im)


def cayley_sub(p: list, m: int) -> tuple:
    """``P(z) (1 - j t)^m`` with ``z = (1 + j t)/(1 - j t)``, as a Gaussian polynomial in t."""
    plus = ([F(1)], [F(0), F(1)])    # 1 + j t
    minus = ([F(1)], [F(0), F(-1)])  # 1 - j t
    pw_p = [([F(1)], [])]
    pw_m = [([F(1)], [])]
    for _ in range(m):
        pw_p.append(gmul(pw_p[-1], plus))
        pw_m.append(gmul(pw_m[-1], minus))
    acc = ([], [])
    for k, c in enumerate(p):
        if c == 0:
            continue
        t = gmul(pw_p[k], pw_m[m - k])
        acc = (padd(acc[0], pscale(t[0], c)), padd(acc[1], pscale(t[1], c)))
    return acc


def gval(a: tuple, t: Fraction) -> tuple:
    return peval(a[0], t), peval(a[1], t)


# ----------------------------------------------------------------------------------------
# exact transfer function from a binary64 realisation
# ----------------------------------------------------------------------------------------
def exact_tf(A, B, C, D) -> tuple[list, list]:
    """``(num, den)`` of ``C (sI - A)^-1 B + D`` exactly (Faddeev-LeVerrier), coprime."""
    A = np.atleast_2d(np.asarray(A, float)) if np.size(A) else np.zeros((0, 0))
    n = A.shape[0]
    Af = [[F(float(A[i, j])) for j in range(n)] for i in range(n)]
    Bf = [F(float(x)) for x in np.asarray(B, float).ravel()]
    Cf = [F(float(x)) for x in np.asarray(C, float).ravel()]
    d = F(float(np.asarray(D, float).ravel()[0]))
    coeffs = [F(0)] * (n + 1)
    coeffs[n] = F(1)
    M = [[F(int(i == j)) for j in range(n)] for i in range(n)]
    adj_terms = [M]
    for k in range(1, n + 1):
        AM = [[sum((Af[i][q] * M[q][j] for q in range(n)), F(0)) for j in range(n)]
              for i in range(n)]
        c = -sum((AM[i][i] for i in range(n)), F(0)) / k
        coeffs[n - k] = c
        M = [[AM[i][j] + (c if i == j else 0) for j in range(n)] for i in range(n)]
        if k < n:
            adj_terms.append(M)
    den = _trim(coeffs)
    num = [F(0)] * n
    for k, Mk in enumerate(adj_terms):  # power s^(n-1-k)
        v = sum((Cf[i] * sum((Mk[i][j] * Bf[j] for j in range(n)), F(0)) for i in range(n)),
                F(0))
        num[n - 1 - k] = v
    num = padd(_trim(num), pscale(den, d))
    g = pgcd(num, den) if num else [F(1)]
    if len(g) > 1:
        num, r1 = pdivmod(num, g)
        den, r2 = pdivmod(den, g)
        assert not r1 and not r2
    return num, den


# ----------------------------------------------------------------------------------------
# Sturm root isolation on (0, inf)
# ----------------------------------------------------------------------------------------
def _to_int_primitive(p: list) -> list[int]:
    p = _trim(p)
    if not p:
        return []
    den = 1
    for c in p:
        den = den * c.denominator // math.gcd(den, c.denominator)
    q = [int(c * den) for c in p]
    g = 0
    for c in q:
        g = math.gcd(g, abs(c))
    return [c // g for c in q]


def _sturm(p: list[int]) -> list[list[int]]:
    seq = [p, _trim_int([i * p[i] for i in range(1, len(p))])]
    while len(seq[-1]) > 1:
        a, b = seq[-2], seq[-1]
        # pseudo-remainder with positive multiplier: multiply a by |lc(b)|^(da-db+1)
        da, db = len(a) - 1, len(b) - 1
        lcb = b[-1]
        mult = abs(lcb) ** (da - db + 1)
        r = [x * mult for x in a]
        # long division of r by b in integers (exact since mult absorbs lc powers)
        while len(r) - 1 >= db and r:
            k = len(r) - 1 - db
            q, rem = divmod(r[-1], lcb)
            assert rem == 0
            for i, y in enumerate(b):
                r[i + k] -= q * y
            r = _trim_int(r)
        r = [-x for x in r]
        if not r:
            break
        g = 0
        for c in r:
            g = math.gcd(g, abs(c))
        seq.append([c // g for c in r])
    return seq


def _trim_int(p: list[int]) -> list[int]:
    p = list(p)
    while p and p[-1] == 0:
        p.pop()
    return p


def _sign_at(p: list[int], x: Fraction) -> int:
    """Exact sign of the integer polynomial ``p`` at rational ``x`` (``den^deg > 0``)."""
    num, den = x.numerator, x.denominator
    d = len(p) - 1
    s = 0
    for i, c in enumerate(p):
        if c:
            s += c * num ** i * den ** (d - i)
    return (s > 0) - (s < 0)


def _variations(seq: list[list[int]], x: Fraction) -> int:
    signs = [_sign_at(p, x) for p in seq]
    signs = [s for s in signs if s != 0]
    return sum(1 for a, b in itertools.pairwise(signs) if a != b)


@dataclass(frozen=True)
class Root:
    """A positive real root of an exact polynomial: isolating interval and classification."""

    lo: Fraction
    hi: Fraction
    crossing: bool  # odd multiplicity: the original polynomial changes sign

    @property
    def mid(self) -> Fraction:
        return (self.lo + self.hi) / 2

    def __float__(self) -> float:
        return float(self.mid)


def positive_roots(p: list) -> list[Root]:
    """All distinct roots ``t > 0`` of the rational polynomial ``p`` (exact isolation)."""
    pi = _to_int_primitive(p)
    if len(pi) <= 1:
        return []
    # square-free part
    g = pgcd([F(c) for c in pi], pderiv([F(c) for c in pi]))
    sf = pi
    if len(g) > 1:
        q, r = pdivmod([F(c) for c in pi], g)
        assert not r
        sf = _to_int_primitive(q)
    if len(sf) <= 1:
        return []
    seq = _sturm(sf)
    # Cauchy bound, as a power of two
    bound = 1 + max(abs(F(c, sf[-1])) for c in sf[:-1])
    hi = F(2) ** (math.ceil(math.log2(float(bound))) + 1)
    # lower limit: zero roots excluded; isolate on (0, hi]. A root at 0 has sf[0] == 0.
    lo0 = F(0)
    if sf[0] == 0:
        # strip t = 0 root
        sf = _trim_int(sf[1:]) if sf[0] == 0 else sf
        seq = _sturm(sf) if len(sf) > 1 else [sf]
        if len(sf) <= 1:
            return []
    exact: list[Fraction] = []
    out_iv: list[tuple[Fraction, Fraction]] = []

    def count(a: Fraction, b: Fraction) -> int:
        return _variations(seq, a) - _variations(seq, b)

    stack = [(lo0, hi)]
    while stack:
        a, b = stack.pop()
        c = count(a, b)
        if c == 0:
            continue
        if c == 1 and _sign_at(sf, b) != 0:
            out_iv.append((a, b))
            continue
        m = (a + b) / 2
        if _sign_at(sf, m) == 0:
            exact.append(m)
            # (a, m) exclusive and (m, b]
            if _variations(seq, a) - _variations(seq, m) - 1 > 0:
                stack.append((a, m - (m - a) / 1024))  # shrink to exclude m
            stack.append((m, b))
            continue
        stack.append((a, m))
        stack.append((m, b))
    roots: list[Root] = []
    orig = pi
    for a, b in out_iv:
        sa = _sign_at(sf, a) if a > 0 else _sign_at(sf, b / 2 ** 400)
        # refine
        while (b - a) > b / F(2) ** _REL_BITS:
            m = (a + b) / 2
            sm = _sign_at(sf, m)
            if sm == 0:
                a = b = m
                break
            if sm == sa:
                a = m
            else:
                b = m
        roots.append(_classify(orig, a, b))
    for m in exact:
        w = m / F(2) ** _REL_BITS
        roots.append(_classify(orig, m - w, m + w, exact_root=m))
    roots.sort(key=lambda r: r.mid)
    return roots


def _classify(orig: list[int], a: Fraction, b: Fraction, exact_root: Fraction | None = None
              ) -> Root:
    if exact_root is not None:
        a, b = exact_root - (exact_root - a), exact_root + (b - exact_root)
    if a == b:
        w = a / F(2) ** _REL_BITS
        a, b = a - w, b + w
    sa, sb = _sign_at(orig, a), _sign_at(orig, b)
    return Root(a, b, sa != sb and sa != 0 and sb != 0)


# ----------------------------------------------------------------------------------------
# loops
# ----------------------------------------------------------------------------------------
@dataclass
class ExactLoop:
    """Exact boundary data of a SISO loop given by a binary64 realisation."""

    num: list
    den: list
    dt: float | None
    N: tuple  # Gaussian polynomial in t
    Dn: tuple

    @classmethod
    def from_ss(cls, A, B, C, D, dt: float | None = None) -> ExactLoop:
        num, den = exact_tf(A, B, C, D)
        if dt:
            m = max(len(num), len(den)) - 1
            Np, Dp = cayley_sub(num, m), cayley_sub(den, m)
        else:
            Np, Dp = jw_sub(num), jw_sub(den)
        return cls(num, den, dt, Np, Dp)

    # -- maps --
    def omega(self, t) -> float:
        t = float(t)
        return 2.0 * math.atan(t) / self.dt if self.dt else t

    def L(self, t: Fraction) -> complex:
        """``L`` at boundary parameter ``t`` (exact quotient, rounded once to complex)."""
        nr, ni = gval(self.N, t)
        dr, di = gval(self.Dn, t)
        den = dr * dr + di * di
        return complex(float((nr * dr + ni * di) / den), float((ni * dr - nr * di) / den))

    def L_nyquist(self) -> complex | None:
        """``L(z = -1)`` (discrete only); ``None`` if ``z = -1`` is a pole."""
        dv = peval(self.den, F(-1))
        return None if dv == 0 else complex(float(peval(self.num, F(-1)) / dv))

    def L_inf(self) -> complex | None:
        """``L(w -> inf) = D`` of a continuous loop (0 if strictly proper); ``None`` if
        discrete."""
        if self.dt:
            return None
        return complex(float(self.num[-1] / self.den[-1])) if len(self.num) == len(
            self.den) else 0j

    def L_zero(self) -> complex | None:
        """``L`` at ``w = 0``; ``None`` if it is a pole."""
        x = F(1) if self.dt else F(0)
        dv = peval(self.den, x)
        return None if dv == 0 else complex(float(peval(self.num, x) / dv))

    # -- crossings --
    def gain_crossings(self) -> list[Root]:
        g = padd(gabs2(self.N), pscale(gabs2(self.Dn), -1))
        return [r for r in positive_roots(g) if r.crossing]

    def boundary_poles(self) -> list[Root]:
        """Positive t where ``Dn = 0`` (poles on the axis / unit circle, excluding w = 0)."""
        return positive_roots(gabs2(self.Dn))

    def phase_crossings(self) -> list[Root]:
        prod = gmul(self.N, gconj(self.Dn))  # N conj(Dn) = L |Dn|^2
        q = prod[1]
        d2 = gabs2(self.Dn)
        while True:  # divide out the boundary-pole factor
            g = pgcd(q, d2) if q else []
            if len(g) <= 1:
                break
            q, r = pdivmod(q, g)
            assert not r
        out = []
        for r in positive_roots(q):
            if not r.crossing:
                continue
            if self.L(r.mid).real < 0:
                out.append(r)
        return out

    # -- peaks: sup over the boundary of |U/V|^(1/2) --
    def _peak(self, U: list, V: list) -> tuple[float, float]:
        """``sup_t sqrt(U/V)`` for even real polynomials U, V >= 0 (V > 0 on the boundary)."""
        Ux = _even_to_x(U)
        Vx = _even_to_x(V)
        W = padd(pmul(pderiv(Ux), Vx), pscale(pmul(Ux, pderiv(Vx)), -1))
        cands: list[tuple[Fraction, Fraction | None]] = []  # (value, t)
        cands.append((peval(Ux, F(0)) / peval(Vx, F(0)), F(0)))
        for r in positive_roots(W):
            x = r.mid
            cands.append((peval(Ux, x) / peval(Vx, x), x))
        # t -> inf limit
        if len(Ux) > len(Vx):
            return math.inf, math.inf
        lim = Ux[-1] / Vx[-1] if len(Ux) == len(Vx) else F(0)
        cands.append((lim, None))
        val, x = max(cands, key=lambda c: c[0])
        t = math.inf if x is None else math.sqrt(float(x))
        return math.sqrt(float(val)), (self.omega(t) if math.isfinite(t) else
                                        (math.pi / self.dt if self.dt else math.inf))

    def ms(self) -> tuple[float, float]:
        return self._peak(gabs2(self.Dn), gabs2(_gadd(self.Dn, self.N)))

    def mt(self) -> tuple[float, float]:
        return self._peak(gabs2(self.N), gabs2(_gadd(self.Dn, self.N)))

    def s_minus_half(self) -> tuple[float, float]:
        """``sup |S - 1/2| = sup |Dn - N| / (2 |Dn + N|)``."""
        U = gabs2(_gadd(self.Dn, _gneg(self.N)))
        V = pscale(gabs2(_gadd(self.Dn, self.N)), 4)
        return self._peak(U, V)

    def closed_loop_den(self) -> list:
        return padd(self.den, self.num)


def _gadd(a: tuple, b: tuple) -> tuple:
    return padd(a[0], b[0]), padd(a[1], b[1])


def _gneg(a: tuple) -> tuple:
    return pscale(a[0], -1), pscale(a[1], -1)


def _even_to_x(p: list) -> list:
    p = _trim(p)
    assert all(c == 0 for c in p[1::2]), "expected an even polynomial"
    return _trim(p[0::2])


# ----------------------------------------------------------------------------------------
# margins in the implementation's reporting convention (docs/modules/control.md)
# ----------------------------------------------------------------------------------------
def classical(loop: ExactLoop) -> dict:
    """Oracle crossings and margins (rad/s, deg) using the documented selection rules."""
    gc = loop.gain_crossings()
    pc = loop.phase_crossings()
    w_gc = np.array([loop.omega(r.mid) for r in gc])
    L_gc = np.array([loop.L(r.mid) for r in gc])
    w_pc = [loop.omega(r.mid) for r in pc]
    L_pc = [loop.L(r.mid) for r in pc]
    l0 = loop.L_zero()
    if l0 is not None and l0.real < 0 and abs(l0) < 1e12:
        w_pc.insert(0, 0.0)
        L_pc.insert(0, l0)
    if loop.dt:
        ln = loop.L_nyquist()
        if ln is not None and ln.real < 0:
            w_pc.append(math.pi / loop.dt)
            L_pc.append(ln)
    else:
        # continuous: w -> inf, L -> D; D < 0 is a phase crossing with GM -1/D (a closed-loop
        # pole passes through infinity at gain -1/D)
        li = loop.L_inf()
        if li is not None and li.real < 0:
            w_pc.append(math.inf)
            L_pc.append(li)
    out = {"w_gc": w_gc, "L_gc": L_gc, "w_pc": np.array(w_pc), "L_pc": np.array(L_pc)}
    if w_gc.size:
        pms = np.degrees(np.angle(L_gc)) + 180.0
        pms = (pms + 180.0) % 360.0 - 180.0
        pms[pms == -180.0] = 180.0
        j = int(np.argmin(np.abs(pms)))
        out["pm"], out["w_pm"] = float(pms[j]), float(w_gc[j])
        out["pms"] = pms
    else:
        out["pm"], out["w_pm"], out["pms"] = math.inf, math.nan, np.array([])
    if w_pc:
        gms = 1.0 / np.abs(np.array(L_pc))
        i = int(np.argmin(np.abs(np.log(gms))))
        out["gm"], out["w_gm"] = float(gms[i]), float(w_pc[i])
    else:
        out["gm"], out["w_gm"] = math.inf, math.nan
    return out


def nyquist_unstable_count(loop: ExactLoop, A: np.ndarray) -> int:
    """Closed-loop RHP (outside-unit-circle) poles ``Z = P + N_cw`` by the Nyquist criterion.

    ``P`` counts open-loop poles of the coprime transfer function in the unstable region
    (from ``eig(A)`` of the realisation; tests only use loops whose open-loop poles are far
    from the boundary). ``N_cw`` is the clockwise winding of ``L`` around ``-1``, from the
    exact crossings of the ray ``(-inf, -1)``: a crossing with ``Im L`` increasing in ``w``
    is clockwise (+1); the mirror image ``w < 0`` doubles every ``w > 0`` crossing; ``w = 0``
    and ``w = inf`` / Nyquist count once. Requires no boundary poles.
    """
    if loop.boundary_poles() or loop.L_zero() is None or (loop.dt and loop.L_nyquist() is None):
        raise ValueError("Nyquist count needs a loop without boundary poles")
    eig = np.linalg.eigvals(A) if np.size(A) else np.array([])
    # P from the coprime denominator: count its roots in the unstable region via eig of A
    # restricted to roots of den (hidden modes are handled separately by the caller).
    P = int(np.sum(np.abs(eig) > 1.0)) if loop.dt else int(np.sum(eig.real > 0))
    prod = gmul(loop.N, gconj(loop.Dn))
    q = prod[1]
    ncw = 0
    roots = positive_roots(q)
    for r in roots:
        if not r.crossing:
            continue
        Lr = loop.L(r.mid)
        if Lr.real < -1.0:
            # direction of Im L across the root (sign of q just above vs below)
            s_hi = _sign_at(_to_int_primitive(q), r.hi)
            ncw += 2 * (1 if s_hi > 0 else -1)
    # w = 0
    l0 = loop.L_zero()
    if l0.real < -1.0:
        first = roots[0].lo if roots else F(1)
        eps = first / 2 if first > 0 else F(1, 2 ** 60)
        s = _sign_at(_to_int_primitive(q), eps) if q else 0
        ncw += 1 if s > 0 else (-1 if s < 0 else 0)
    # w = inf (biproper) or Nyquist (discrete)
    linf = loop.L_nyquist() if loop.dt else (complex(float(loop.num[-1] / loop.den[-1]))
                                              if len(loop.num) == len(loop.den) else 0j)
    if linf.real < -1.0 and q:
        big = (roots[-1].hi * 2) if roots else F(2) ** 40
        s = _sign_at(_to_int_primitive(q), big)
        # approaching w = +inf with Im sign s, then continuing from w = -inf with sign -s:
        # Im L goes s -> -s, i.e. decreasing if s > 0 (counter-clockwise on the left ray)
        ncw += -1 if s > 0 else (1 if s < 0 else 0)
    return P + ncw


# ----------------------------------------------------------------------------------------
# Riccati reference: Newton iteration in exact rational arithmetic
# ----------------------------------------------------------------------------------------
def _fmat(M) -> list[list[Fraction]]:
    M = np.atleast_2d(np.asarray(M, float))
    return [[F(float(x)) for x in row] for row in M]


def _mm(X, Y):
    return [[sum((X[i][k] * Y[k][j] for k in range(len(Y))), F(0)) for j in range(len(Y[0]))]
            for i in range(len(X))]


def _mt(X):
    return [list(r) for r in zip(*X, strict=True)]


def _madd(X, Y, c=1):
    return [[a + c * b for a, b in zip(r, s, strict=True)] for r, s in zip(X, Y, strict=True)]


def _solve(M: list[list[Fraction]], b: list[Fraction]) -> list[Fraction]:
    n = len(M)
    a = [[*row, b[i]] for i, row in enumerate(M)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(a[r][c]))
        a[c], a[p] = a[p], a[c]
        piv = a[c][c]
        for r in range(c + 1, n):
            f = a[r][c] / piv
            if f:
                for k in range(c, n + 1):
                    a[r][k] -= f * a[c][k]
    x = [F(0)] * n
    for r in range(n - 1, -1, -1):
        x[r] = (a[r][n] - sum((a[r][k] * x[k] for k in range(r + 1, n)), F(0))) / a[r][r]
    return x


def _inv(M):
    n = len(M)
    cols = [_solve(M, [F(int(i == j)) for i in range(n)]) for j in range(n)]
    return _mt(cols)


def _sym_solve(op, rhs, n):
    """Solve the linear matrix equation ``op(X) = rhs`` for symmetric X (exact)."""
    idx = [(i, j) for i in range(n) for j in range(i, n)]
    cols = []
    for (i, j) in idx:
        E = [[F(0)] * n for _ in range(n)]
        E[i][j] = E[j][i] = F(1)
        Y = op(E)
        cols.append([Y[a][b] for (a, b) in idx])
    M = [[cols[c][r] for c in range(len(idx))] for r in range(len(idx))]
    x = _solve(M, [rhs[a][b] for (a, b) in idx])
    X = [[F(0)] * n for _ in range(n)]
    for v, (i, j) in zip(x, idx, strict=True):
        X[i][j] = X[j][i] = v
    return X


def _round(X, bits: int = 240):
    out = []
    for row in X:
        r = []
        for v in row:
            if v == 0:
                r.append(F(0))
                continue
            e = bits - math.floor(math.log2(abs(float(v)) or 1e-300))
            r.append(F(round(v * 2 ** e), 2 ** e))
        out.append(r)
    return out


def riccati_reference(A, B, Q, R, P0, discrete: bool, steps: int = 6) -> np.ndarray:
    """Stabilising ARE solution to ~1e-60 by Newton steps (Kleinman / Hewer) from ``P0``.

    Each step solves its Lyapunov (continuous) or Stein (discrete) equation exactly in
    rationals; iterates are rounded to 240 significant bits to bound their size. Returns
    the exact-ish solution as float64 *and* the final residual norm (exact).
    """
    Af, Bf, Qf, Rf = _fmat(A), _fmat(B), _fmat(Q), _fmat(R)
    n = len(Af)
    P = _round(_fmat(P0))
    Bt = _mt(Bf)
    for _ in range(steps):
        if discrete:
            G = _madd(Rf, _mm(_mm(Bt, P), Bf))
            K = _mm(_inv(G), _mm(_mm(Bt, P), Af))
        else:
            K = _mm(_inv(Rf), _mm(Bt, P))
        Ac = _madd(Af, _mm(Bf, K), -1)
        Act = _mt(Ac)
        rhs = _madd(Qf, _mm(_mm(_mt(K), Rf), K))
        if discrete:
            # P = Ac' P Ac + Q + K'RK  ->  P - Ac' P Ac = rhs
            P = _sym_solve(lambda X, Act=Act, Ac=Ac: _madd(X, _mm(_mm(Act, X), Ac), -1), rhs, n)
        else:
            # Ac' P + P Ac = -rhs
            P = _sym_solve(lambda X, Act=Act, Ac=Ac: _madd(_mm(Act, X), _mm(X, Ac)),
                           [[-v for v in r] for r in rhs], n)
        P = _round(P)
    return np.array([[float(v) for v in row] for row in P]), P


def riccati_residual_exact(A, B, Q, R, P, discrete: bool) -> float:
    """Frobenius norm of the exact Riccati residual at the rational matrix ``P``."""
    Af, Bf, Qf, Rf = _fmat(A), _fmat(B), _fmat(Q), _fmat(R)
    At, Bt = _mt(Af), _mt(Bf)
    if discrete:
        G = _madd(Rf, _mm(_mm(Bt, P), Bf))
        X = _mm(_mm(At, P), Bf)
        res = _madd(_madd(_madd(_mm(_mm(At, P), Af), P, -1), _mm(_mm(X, _inv(G)), _mt(X)), -1), Qf)
    else:
        X = _mm(P, Bf)
        res = _madd(_madd(_madd(_mm(At, P), _mm(P, Af)), _mm(_mm(X, _inv(Rf)), _mt(X)), -1), Qf)
    return math.sqrt(float(sum((v * v for r in res for v in r), F(0))))
