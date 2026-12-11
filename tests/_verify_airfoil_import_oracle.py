"""Independent oracles for the T22-06 verification (verifier's own code; not collected).

Nothing here imports ``aeroforge``. Sources:

* NACA 4-digit thickness and mean line: [NACA-R460] (equations as quoted in
  ``docs/design/airfoil-workspace.md`` §2.3, which cites the printed pages);
* NACA 5-digit simple mean line: [NACA-R537] p. 521, constants m, k1 of Table I p. 522
  (the 210–250 lines; values as transcribed in ``SOURCES.md`` [NACA-R537]);
* combination of thickness normal to the mean line: [NACA-R460];
* closed TE: ``y_t(x) − x·y_t(1)`` (the feat/geometry construction, stated as such; used only
  to make closed-TE test sections, never as a published value);
* leading edge: the XFOIL ``LEFIND`` definition ``(r - r_TE).r' = 0`` (design §2.2).

Functions:

``naca_surfaces``      exact upper/lower points at cosine-spaced x (float64)
``selig``              Selig-ordered loop of those points
``spline_le``          LE of the not-a-knot cubic arc-length spline, by SciPy
                       ``make_interp_spline`` (B-spline form) and bisection to machine precision
``analytic_le``        LE of the exact NACA curve (complex-step derivatives, float64)
``exact_properties``   max thickness/camber (vertical, at equal x) and positions, area, LE
                       radius of the exact curve in its own normalised frame
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass

import numpy as np
from scipy.integrate import quad
from scipy.interpolate import make_interp_spline
from scipy.optimize import brentq, minimize_scalar

# [NACA-R537] Table I (210–250 simple mean lines): designation -> (m, k1)
R537_TABLE_I = {
    1: (0.0580, 361.4),
    2: (0.1260, 51.64),
    3: (0.2025, 15.957),
    4: (0.2900, 6.643),
    5: (0.3910, 3.230),
}


@dataclass(frozen=True)
class Naca:
    """A NACA section: ``kind`` '4' (m, p, t) or '5' (L, P, t) — t as a fraction."""

    kind: str
    a: float
    b: float
    t: float
    closed: bool = False

    @staticmethod
    def parse(code: str, closed: bool = False) -> Naca:
        if len(code) == 4:
            return Naca("4", int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100, closed)
        if len(code) == 5 and code[2] == "0":
            return Naca("5", int(code[0]), int(code[1]), int(code[3:]) / 100, closed)
        raise ValueError(code)

    def point(self, beta: float, upper: bool) -> tuple[float, float]:
        """Surface point at x = (1 − cos β)/2 (β ∈ [0, π]); smooth in β at the LE."""
        x, y = _pt_c(self, complex(beta, 0.0), upper)
        return x.real, y.real


def naca_surfaces(sec: Naca, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Upper and lower surfaces LE → TE at n cosine intervals (n + 1 points each)."""
    b = np.linspace(0.0, math.pi, n + 1)
    up = np.array([sec.point(v, True) for v in b])
    lo = np.array([sec.point(v, False) for v in b])
    return up, lo


def selig(sec: Naca, n: int) -> np.ndarray:
    up, lo = naca_surfaces(sec, n)
    return np.vstack([up[::-1], lo[1:]])


# ----------------------------------------------------------------------------------------
# independent spline LE (same definition, different code)
# ----------------------------------------------------------------------------------------
def spline_le(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    bx = make_interp_spline(s, p[:, 0], k=3)
    by = make_interp_spline(s, p[:, 1], k=3)
    dx, dy = bx.derivative(), by.derivative()
    te = 0.5 * (p[0] + p[-1])

    def g(v: float) -> float:
        return (float(bx(v)) - te[0]) * float(dx(v)) + (float(by(v)) - te[1]) * float(dy(v))

    i = int(np.argmax(np.hypot(*(p - te).T)))
    for w in range(1, 6):
        lo, hi = s[max(i - w, 0)], s[min(i + w, len(s) - 1)]
        if g(lo) > 0 > g(hi):
            break
    else:
        raise RuntimeError("no LE bracket")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if mid in (lo, hi):
            break
        if g(mid) > 0:
            lo = mid
        else:
            hi = mid
    v = 0.5 * (lo + hi)
    return np.array([float(bx(v)), float(by(v))])


def normalise_with(p: np.ndarray, le: np.ndarray) -> np.ndarray:
    """Chord-line normalisation (LE → (0,0), TE midpoint → (1,0)) for a given LE."""
    p = np.asarray(p, dtype=float)
    te = 0.5 * (p[0] + p[-1])
    v = te - le
    c = math.hypot(*v)
    ca, sa = v[0] / c, v[1] / c
    d = p - le
    return np.column_stack([(d[:, 0] * ca + d[:, 1] * sa) / c, (-d[:, 0] * sa + d[:, 1] * ca) / c])


# ----------------------------------------------------------------------------------------
# analytic LE and exact properties (float64; first derivatives by complex step, exact to
# round-off; the verifier cross-checked analytic_le once against a 30-digit mpmath solution,
# see the verification report)
# ----------------------------------------------------------------------------------------
_H = 1e-30


def _pt_c(sec: Naca, beta: complex, upper: bool) -> tuple[complex, complex]:
    """Complex-analytic version of :meth:`Naca.point` (for complex-step derivatives)."""
    r = cmath.sin(beta / 2)  # sqrt(x), analytic in beta
    x = r * r
    T = sec.t / 0.2
    yt = T * (0.2969 * r - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
    if sec.closed:
        yt = yt - x * T * (0.2969 - 0.1260 - 0.3516 + 0.2843 - 0.1015)
    if sec.kind == "4":
        m, p = sec.a, sec.b
        if m == 0 or p == 0:
            yc, dyc = 0 * x, 0 * x
        elif x.real < p:
            yc, dyc = m / p**2 * (2 * p * x - x**2), 2 * m / p**2 * (p - x)
        else:
            yc = m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x**2)
            dyc = 2 * m / (1 - p) ** 2 * (p - x)
    else:
        L, P = sec.a, sec.b
        m, k1 = R537_TABLE_I[P]
        s = (0.15 * L) / 0.3
        if x.real < m:
            yc = s * k1 / 6 * (x**3 - 3 * m * x**2 + m**2 * (3 - m) * x)
            dyc = s * k1 / 6 * (3 * x**2 - 6 * m * x + m**2 * (3 - m))
        else:
            yc, dyc = s * k1 * m**3 / 6 * (1 - x), -s * k1 * m**3 / 6 + 0 * x
    th = cmath.atan(dyc)
    sg = 1 if upper else -1
    return x - sg * yt * cmath.sin(th), yc + sg * yt * cmath.cos(th)


def point_d1(sec: Naca, beta: float, upper: bool) -> tuple[float, float, float, float]:
    """(x, y, dx/dbeta, dy/dbeta), derivatives by complex step (exact to round-off)."""
    x, y = _pt_c(sec, complex(beta, _H), upper)
    return x.real, y.real, x.imag / _H, y.imag / _H


def _d2(sec: Naca, beta: float, upper: bool, h: float = 1e-4) -> tuple[float, float]:
    """Second derivatives: 4th-order central difference of the complex-step first derivative."""
    f = [point_d1(sec, beta + k * h, upper)[2:] for k in (-2, -1, 1, 2)]
    return tuple((-f[3][i] + 8 * f[2][i] - 8 * f[1][i] + f[0][i]) / (12 * h) for i in (0, 1))


def _te(sec: Naca) -> np.ndarray:
    up, lo = sec.point(math.pi, True), sec.point(math.pi, False)
    return np.array([(up[0] + lo[0]) / 2, (up[1] + lo[1]) / 2])


def analytic_le(sec: Naca) -> tuple[float, float, bool, float]:
    """(x, y, on_upper, beta) of the LEFIND point of the exact curve."""
    te = _te(sec)
    best = None
    for upper in (True, False):
        def g(b, upper=upper):
            x, y, dx, dy = point_d1(sec, b, upper)
            return (x - te[0]) * dx + (y - te[1]) * dy
        a, bnd = 1e-14, 0.6
        if g(a) * g(bnd) < 0:
            r = brentq(g, a, bnd, xtol=1e-17, rtol=8.9e-16, maxiter=500)
            x, y = sec.point(r, upper)
            d = math.hypot(x - te[0], y - te[1])
            if best is None or d > best[0]:
                best = (d, x, y, upper, r)
    if best is None:  # symmetric: the LE is the common point beta = 0
        return 0.0, 0.0, True, 0.0
    return best[1], best[2], best[3], best[4]


@dataclass(frozen=True)
class ExactProps:
    le: tuple[float, float]
    chord: float
    max_thickness: float
    x_max_thickness: float
    max_camber: float
    x_max_camber: float
    area: float
    le_radius: float
    te_gap: float


def exact_properties(sec: Naca) -> ExactProps:
    """Properties of the exact curve in its normalised frame (analytic LE → (0,0), TE midpoint
    → (1,0)), defined as aeroforge.airfoil.checks defines them (vertical thickness and mean of
    the surfaces at equal normalised x; enclosed area with straight TE closure; osculating
    radius at the LE)."""
    lx, ly, on_up, lb = analytic_le(sec)
    te_up, te_lo = sec.point(math.pi, True), sec.point(math.pi, False)
    te = _te(sec)
    le = np.array([lx, ly])
    v = te - le
    c = float(np.hypot(*v))
    ca, sa = v[0] / c, v[1] / c

    def nrm(pt):
        d = np.asarray(pt) - le
        return np.array([(d[0] * ca + d[1] * sa) / c, (-d[0] * sa + d[1] * ca) / c])

    def y_at(x: float, upper: bool) -> float:
        # beyond the LE parameter the normalised x(beta) is monotone on each surface
        b0 = lb if upper == on_up else 0.0
        h = lambda b: nrm(sec.point(b, upper))[0] - x  # noqa: E731
        return float(nrm(sec.point(brentq(h, b0, math.pi, xtol=1e-16, rtol=8.9e-16),
                                   upper))[1])

    x_end = min(nrm(te_up)[0], nrm(te_lo)[0])

    def thick(x):
        return y_at(x, True) - y_at(x, False)

    def camb(x):
        return 0.5 * (y_at(x, True) + y_at(x, False))

    def argmax(f, a=1e-2):  # maxima of the tested sections lie beyond 0.05 c
        b = x_end - 1e-9
        xs = a + (b - a) * 0.5 * (1 - np.cos(np.linspace(0, math.pi, 801)))
        vals = [f(x) for x in xs]
        j = int(np.argmax(vals))
        lo, hi = xs[max(j - 1, 0)], xs[min(j + 1, len(xs) - 1)]
        r = minimize_scalar(lambda x: -f(x), bounds=(lo, hi), method="bounded",
                            options={"xatol": 1e-13})
        return float(-r.fun), float(r.x)

    tmax, xt = argmax(thick)
    cmax_p, xc_p = argmax(camb)
    cmax_n, xc_n = argmax(lambda x: -camb(x))
    if abs(cmax_p) >= abs(cmax_n):
        cmax, xc = cmax_p, xc_p
    else:
        cmax, xc = -cmax_n, xc_n
    if abs(cmax) < 1e-12:
        cmax, xc = 0.0, 0.0

    # area: ½∮(x dy − y dx) along upper TE→LE and lower LE→TE, plus the straight TE closure
    def integrand(b, upper):
        x, y, dx, dy = point_d1(sec, b, upper)
        return x * dy - y * dx

    brk = []
    if sec.kind == "4" and sec.a > 0:
        brk = [2 * math.asin(math.sqrt(sec.b))]
    elif sec.kind == "5":
        brk = [2 * math.asin(math.sqrt(R537_TABLE_I[int(sec.b)][0]))]
    kw = dict(limit=400, epsabs=1e-14, epsrel=1e-13, points=brk or None)
    up_int = -quad(lambda b: integrand(b, True), 0.0, math.pi, **kw)[0]
    lo_int = quad(lambda b: integrand(b, False), 0.0, math.pi, **kw)[0]
    closure = te_lo[0] * te_up[1] - te_up[0] * te_lo[1]
    area = abs(0.5 * (up_int + lo_int + closure)) / c**2

    # LE radius: osculating circle of the exact curve at the LE
    _, _, x1, y1 = point_d1(sec, lb, on_up)
    if lb < 3e-4:  # symmetric LE at beta = 0: use the one-sided (upper) expansion
        bb = 3e-4
        x2, y2 = _d2(sec, bb, True, 1e-4)
        x1b, y1b = point_d1(sec, bb, True)[2:]
        # curvature is continuous at beta = 0 (C2 curve); extrapolate linearly from 3e-4, 6e-4
        x2b, y2b = _d2(sec, 2 * bb, True, 1e-4)
        x1c, y1c = point_d1(sec, 2 * bb, True)[2:]
        k1 = abs(x1b * y2 - y1b * x2) / (x1b**2 + y1b**2) ** 1.5
        k2 = abs(x1c * y2b - y1c * x2b) / (x1c**2 + y1c**2) ** 1.5
        kappa = 2 * k1 - k2
    else:
        x2, y2 = _d2(sec, lb, on_up)
        kappa = abs(x1 * y2 - y1 * x2) / (x1**2 + y1**2) ** 1.5
    r_le = 1.0 / kappa / c
    gap = float(np.hypot(te_up[0] - te_lo[0], te_up[1] - te_lo[1])) / c
    return ExactProps((lx, ly), c, tmax, xt, cmax, xc, area, r_le, gap)


def fmt_points(p: np.ndarray, digits: int = 10, sep: str = " ", fmt: str = "f") -> list[str]:
    """Format points as text rows (``f``: fixed decimals; ``e``: scientific; ``D``: Fortran)."""
    rows = []
    for x, y in p:
        if fmt == "f":
            rows.append(f"{x:.{digits}f}{sep}{y:.{digits}f}")
        elif fmt == "e":
            rows.append(f"{x:.{digits}e}{sep}{y:.{digits}e}")
        elif fmt == "D":
            rows.append(f"{x:.{digits}e}{sep}{y:.{digits}e}".replace("e", "D"))
        else:
            raise ValueError(fmt)
    return rows


def parse_rows(rows: list[str]) -> np.ndarray:
    """Python-float parse of the verifier's own rows (the bitwise reference)."""
    out = []
    for r in rows:
        a, b = r.replace("D", "e").replace(",", " ").replace(";", " ").split()[:2]
        out.append((float(a), float(b)))
    return np.array(out)
