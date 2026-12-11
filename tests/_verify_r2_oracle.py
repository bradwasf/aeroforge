"""Round-2 verifier oracles for T22-06 (PR #41 fix round 1). Verifier's own code; not collected.

Nothing here imports ``aeroforge``. The arithmetic is generic: every function works on
Python ``float`` and on ``mpmath.mpf`` (the observation scripts cross-check the float64
results at 40 digits with ``uv run --with mpmath``; the gate runs the float64 path).

Curves
------
NACA 4-digit and 5-digit sections are parametrised by u ∈ [−1, 1], x = u² (upper u > 0,
lower u < 0), with the signed half-thickness Y_t(u) = 5t·(a0·u + a1·u|u| + a2·u|u|³ + a3·u|u|⁵
+ a4·u|u|⁷) = sign(u)·y_t(u²), so that both surfaces are one curve
X = x − Y_t·sin θ, Y = y_c + Y_t·cos θ  ([NACA-R460]: thickness normal to the mean line).
Each surface is a polynomial in u (analytic); at u = 0 only the a1·u|u| term changes form:
that is the |y|³ kink of the nose. Thickness coefficients a0…a4 = 0.2969, −0.1260, −0.3516,
0.2843, −0.1015 ([NACA-R460]); 4-digit mean line ([NACA-R460]); 5-digit simple mean line
([NACA-R537] p. 521, (m, k1) from Table I for design c_l 0.3, k1 scaled by L/2). All
derivatives are taken exactly by second-order jets (value, d/du, d²/du²) — no finite
differences.

Exact properties
----------------
``exact_le``: the LEFIND point of the exact curve, (P(u) − P_TE)·P'(u) = 0 with P_TE the
midpoint of the two TE points (design §2.2), solved by bisection + Newton on the side of
u = 0 where the root lies. ``exact_radius``: 1/κ at that point, in units of the normalised
chord |P_LE − P_TE|.

Closed forms used as exact references: NACA 00xx nose radius r = a²/2 with a = 5t·0.2969
(the curve is y = a√x + …, whose osculating circle at x = 0 has radius a²/2; the chord of
the normalised symmetric open section is 1 because LE = (0, 0) and P_TE = (1, 0));
ellipse with semi-axes (½, b): r = b²/(½) = 2b² at the nose.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

import numpy as np

A_THICK = (0.2969, -0.1260, -0.3516, 0.2843, -0.1015)  # [NACA-R460]
R537_TABLE_I = {1: (0.0580, 361.4), 2: (0.1260, 51.64), 3: (0.2025, 15.957),
                4: (0.2900, 6.643), 5: (0.3910, 3.230)}  # [NACA-R537] Table I


class J:
    """Second-order jet: value and first two derivatives with respect to one parameter."""

    __slots__ = ("d", "dd", "v")

    def __init__(self, v: Any, d: Any = 0, dd: Any = 0) -> None:
        self.v, self.d, self.dd = v, d, dd

    @staticmethod
    def c(x: Any) -> J:
        return x if isinstance(x, J) else J(x, 0 * x, 0 * x)

    def __add__(self, o: Any) -> J:
        o = J.c(o)
        return J(self.v + o.v, self.d + o.d, self.dd + o.dd)

    __radd__ = __add__

    def __neg__(self) -> J:
        return J(-self.v, -self.d, -self.dd)

    def __sub__(self, o: Any) -> J:
        return self + (-J.c(o))

    def __rsub__(self, o: Any) -> J:
        return J.c(o) - self

    def __mul__(self, o: Any) -> J:
        o = J.c(o)
        return J(self.v * o.v, self.d * o.v + self.v * o.d,
                 self.dd * o.v + 2 * self.d * o.d + self.v * o.dd)

    __rmul__ = __mul__

    def f(self, f0: Any, f1: Any, f2: Any) -> J:
        """Chain rule for a scalar function with value f0 and derivatives f1, f2 at self.v."""
        return J(f0, f1 * self.d, f2 * self.d * self.d + f1 * self.dd)


def _atan(j: J, lib: Any) -> J:
    v = j.v
    return j.f(lib.atan(v), 1 / (1 + v * v), -2 * v / (1 + v * v) ** 2)


def _sin(j: J, lib: Any) -> J:
    return j.f(lib.sin(j.v), lib.cos(j.v), -lib.sin(j.v))


def _cos(j: J, lib: Any) -> J:
    return j.f(lib.cos(j.v), -lib.sin(j.v), -lib.cos(j.v))


@dataclass(frozen=True)
class NacaR2:
    """kind '4': (m, p, t); kind '5': (L, P, t) with the simple mean line. ``closed`` uses
    y_t(x) − x·y_t(1) (feat/geometry closed-TE construction, a test shape only)."""

    kind: str
    a: float
    b: float
    t: float
    closed: bool = False

    @staticmethod
    def parse(code: str, closed: bool = False) -> NacaR2:
        if len(code) == 4:
            return NacaR2("4", int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100, closed)
        if len(code) == 5 and code[2] == "0":
            return NacaR2("5", int(code[0]), int(code[1]), int(code[3:]) / 100, closed)
        raise ValueError(code)

    # ---- mean line: (yc, dyc/dx, d2yc/dx2) at x (exact pieces) ----
    def camber(self, x: Any) -> tuple[Any, Any, Any]:
        z = 0 * x
        if self.kind == "4":
            m, p = self.a, self.b
            if m == 0 or p == 0:
                return z, z, z
            if x <= p:
                return (m / p**2 * (2 * p * x - x * x), m / p**2 * (2 * p - 2 * x),
                        -2 * m / p**2 + z)
            q = (1 - p) ** 2
            return m / q * (1 - 2 * p + 2 * p * x - x * x), m / q * (2 * p - 2 * x), -2 * m / q + z
        mm, k1 = R537_TABLE_I[int(self.b)]
        k1 = k1 * self.a / 2
        if x <= mm:
            return (k1 / 6 * (x**3 - 3 * mm * x * x + mm * mm * (3 - mm) * x),
                    k1 / 6 * (3 * x * x - 6 * mm * x + mm * mm * (3 - mm)),
                    k1 / 6 * (6 * x - 6 * mm))
        return k1 * mm**3 / 6 * (1 - x), -k1 * mm**3 / 6 + z, z

    def point(self, u: Any, lib: Any = math) -> tuple[J, J]:
        """Exact surface point and its u-derivatives (u > 0 upper, u < 0 lower)."""
        uj = J(u, 1 + 0 * u, 0 * u)
        x = uj * uj
        sg = 1 if u >= 0 else -1
        a0, a1, a2, a3, a4 = A_THICK
        au = uj * sg  # |u| as a jet on this side
        p2 = au * au
        yt = 5 * self.t * (a0 * uj + a1 * uj * au + a2 * uj * p2 * au + a3 * uj * p2 * p2 * au
                           + a4 * uj * p2 * p2 * p2 * au)
        if self.closed:
            yt1 = 5 * self.t * sum(A_THICK)
            yt = yt - uj * au * yt1  # sign(u)·x·y_t(1)
        c0, c1, c2 = self.camber(u * u)
        yc = x.f(c0, c1, c2)
        th = _atan(x.f(c1, c2, 0 * u), lib)
        return x - yt * _sin(th, lib), yc + yt * _cos(th, lib)

    def te_mid(self, lib: Any = math) -> tuple[Any, Any]:
        xu, yu = self.point(1 + 0 * self.t, lib)
        xl, yl = self.point(-1 + 0 * self.t, lib)
        return (xu.v + xl.v) / 2, (yu.v + yl.v) / 2


def _g(sec: NacaR2, u: Any, te: tuple[Any, Any], lib: Any) -> tuple[Any, Any]:
    X, Y = sec.point(u, lib)
    g = (X.v - te[0]) * X.d + (Y.v - te[1]) * Y.d
    dg = X.d * X.d + Y.d * Y.d + (X.v - te[0]) * X.dd + (Y.v - te[1]) * Y.dd
    return g, dg


def exact_le(sec: NacaR2, lib: Any = math, tol: float = 1e-15) -> Any:
    """Parameter u of the exact LEFIND point."""
    te = sec.te_mid(lib)
    one = 1 + 0 * sec.t
    # g(u) = (P − P_TE)·P' changes sign across the LE; bracket on a grid around u = 0
    grid = [one * k / 400 for k in range(-120, 121)]
    vals = [_g(sec, u, te, lib)[0] for u in grid]
    lo = hi = None
    best = None
    for i in range(len(grid) - 1):
        if (vals[i] <= 0) != (vals[i + 1] <= 0):
            cand = (grid[i], grid[i + 1])
            if best is None or abs(cand[0]) < abs(best[0]):
                best = cand
    lo, hi = best
    for _ in range(400):
        mid = (lo + hi) / 2
        if (_g(sec, mid, te, lib)[0] <= 0) == (_g(sec, lo, te, lib)[0] <= 0):
            lo = mid
        else:
            hi = mid
        if abs(hi - lo) < tol:
            break
    u = (lo + hi) / 2
    for _ in range(3):  # Newton polish on the same side
        g, dg = _g(sec, u, te, lib)
        un = u - g / dg
        if (un >= 0) == (u >= 0) and abs(un - u) < 1e-6:
            u = un
    return u


def exact_radius(sec: NacaR2, lib: Any = math) -> tuple[Any, Any]:
    """(LE radius, LE-to-TE chord) of the exact curve at its LEFIND point; radius in units of
    that chord (i.e. in the normalised frame)."""
    u = exact_le(sec, lib)
    X, Y = sec.point(u, lib)
    k = abs(X.d * Y.dd - Y.d * X.dd) / (X.d * X.d + Y.d * Y.d) ** (3 * one_half(lib))
    te = sec.te_mid(lib)
    ch = lib.sqrt((X.v - te[0]) ** 2 + (Y.v - te[1]) ** 2)
    return 1 / k / ch, ch


def one_half(lib: Any) -> Any:
    return lib.mpf(1) / 2 if hasattr(lib, "mpf") else 0.5


def naca00_radius_exact(t: Fraction) -> Fraction:
    """r = a²/2, a = 5t·0.2969 (exact rational for rational t)."""
    a = 5 * t * Fraction(2969, 10000)
    return a * a / 2


def symmetric_points(t: float, n: int, *, offset: float = 0.0, closed: bool = False) -> np.ndarray:
    """NACA 00xx Selig loop at cosine stations β_k = (k + offset)·π/n (k = 0…n, β < π) plus the
    TE. offset = 0 has a node at the LE; offset = ½ has none (LE midway between two nodes)."""
    beta = (np.arange(n + 1) + offset) * math.pi / n
    beta = np.append(beta[beta < math.pi - 1e-12], math.pi)
    x = 0.5 * (1 - np.cos(beta))
    a = A_THICK
    y = 5 * t * (a[0] * np.sqrt(x) + a[1] * x + a[2] * x**2 + a[3] * x**3 + a[4] * x**4)
    if closed:
        y = y - x * 5 * t * sum(a)
    up = np.column_stack([x, y])
    lo = np.column_stack([x, -y])
    if offset == 0.0:
        return np.vstack([up[::-1], lo[1:]])
    return np.vstack([up[::-1], lo])


def section_points(sec: NacaR2, us: np.ndarray) -> np.ndarray:
    """Exact points at parameters ``us`` (any order), as an (n, 2) float array."""
    out = []
    for u in us:
        X, Y = sec.point(float(u))
        out.append((X.v, Y.v))
    return np.array(out)


def selig_u(n: int, offset: float = 0.0) -> np.ndarray:
    """Selig-ordered parameters: upper u = sin(β/2) from TE to LE, then lower; cosine stations
    x = u² = (1 − cos β)/2, β_k = (k + offset)·π/n."""
    beta = (np.arange(n + 1) + offset) * math.pi / n
    beta = np.append(beta[beta < math.pi - 1e-12], math.pi)
    u = np.sin(beta / 2)
    if offset == 0.0:
        return np.concatenate([u[::-1], -u[1:]])
    return np.concatenate([u[::-1], -u])


def ellipse_points(b: float, n: int, offset: float = 0.0) -> np.ndarray:
    """Ellipse with semi-axes ½ (x) and b (y), centre (½, 0), closed TE at (1, 0), Selig order,
    at angles φ = 0 and φ_k = (k + offset)·π/n < π from the TE, plus the LE (φ = π) when
    offset = 0. Nose radius 2b² (closed form)."""
    phi = (np.arange(n + 1) + offset) * math.pi / n
    phi = phi[(phi > 0) & (phi < math.pi - 1e-12)]
    phi = np.concatenate([[0.0], phi] + ([[math.pi]] if offset == 0.0 else []))
    up = np.column_stack([0.5 + 0.5 * np.cos(phi), b * np.sin(phi)])
    lo = np.column_stack([0.5 + 0.5 * np.cos(phi), -b * np.sin(phi)])
    if offset == 0.0:
        return np.vstack([up, lo[::-1][1:]])
    return np.vstack([up, lo[::-1]])


def modified_thickness(t: float, le_index: float, x_max: float, d1: float) -> tuple[Any, float, float]:
    """Half-thickness function of a NACA 4-digit-modified-type section, its exact LE radius and
    its nose ratio b/a. Construction (the TM-4741 conditions as transcribed on
    feat/airfoil-families 6300372 ``naca_modified.py``; the verifier did not read the TM, and the
    tests below do not depend on it: they only need *some* smooth section with nose
    y = a√x + b·x + …, whose radius a²/2 is exact by construction):

    * aft (x ≥ m), u = 1 − x: y = d0 + d1·u + d2·u² + d3·u³ with d0 = 0.002, y(1−m) = 0.1,
      y'(1−m) = 0;
    * front (x < m): y = a0·√x + a1·x + a2·x² + a3·x³ with a0 = 0.2969·I/6 (I = 9: 0.2969·√3),
      y(m) = 0.1, y'(m) = 0 and y''(m) equal to the aft value;
    * ordinates scaled by t/0.2. Exact nose radius ½(a0·t/0.2)².
    """
    m = x_max
    d0 = 0.002
    u = 1.0 - m
    d2, d3 = np.linalg.solve(np.array([[u * u, u**3], [2 * u, 3 * u * u]]),
                             np.array([0.1 - d0 - d1 * u, -d1]))
    ypp = 2 * d2 + 6 * d3 * u
    a0 = 0.2969 * math.sqrt(3.0) if le_index == 9 else 0.2969 * le_index / 6
    sm = math.sqrt(m)
    a1, a2, a3 = np.linalg.solve(
        np.array([[m, m * m, m**3], [1.0, 2 * m, 3 * m * m], [0.0, 2.0, 6 * m]]),
        np.array([0.1 - a0 * sm, -a0 / (2 * sm), ypp + a0 / (4 * m * sm)]))
    sc = t / 0.2

    def y(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        uu = 1.0 - x
        front = a0 * np.sqrt(x) + a1 * x + a2 * x * x + a3 * x**3
        aft = d0 + d1 * uu + d2 * uu * uu + d3 * uu**3
        return sc * np.where(x < m, front, aft)

    return y, 0.5 * (a0 * sc) ** 2, a1 / a0


def symmetric_from(y: Any, n: int, offset: float = 0.0) -> np.ndarray:
    """Symmetric Selig loop of half-thickness function ``y`` at cosine stations
    β_k = (k + offset)·π/n (LE node only for offset 0)."""
    beta = (np.arange(n + 1) + offset) * math.pi / n
    beta = np.append(beta[beta < math.pi - 1e-12], math.pi)
    x = 0.5 * (1 - np.cos(beta))
    yy = y(x)
    up, lo = np.column_stack([x, yy]), np.column_stack([x, -yy])
    return np.vstack([up[::-1], lo[1:]]) if offset == 0.0 else np.vstack([up[::-1], lo])
