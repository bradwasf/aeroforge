"""Verifier's independent high-precision mission reference (re-check of D2).

Re-implements the quasi-steady mission equations of ``fixed_wing/mission.py`` (as documented
in its module docstring and in docs/modules/analyses.md) in 40-digit ``decimal`` arithmetic,
sharing no code with AeroForge:

* US1976 0–32 km layers with the stand-in's constants (R* = 8.31432, M0 = 0.0289644,
  r0 = 6 356 766 m), geometric → geopotential altitude;
* Gagg–Ferrar piston lapse ``(σ − 0.117)/0.883`` or a lapse-free electric motor;
* actuator-disk propeller: thrust at shaft power P solves the cubic
  ``T³ + 2kPVρA·T − 2k²P²ρA = 0`` (from ``kP = T(V + v_i)``,
  ``v_i = (−V + √(V² + 2T/(ρA)))/2``) by Cardano + Newton polishing — not by Brent;
  shaft power for thrust T is ``T(V + v_i)/k``;
* parabolic polar ``C_D = C_D0 + K (C_L − C_L,minD)²`` with ``C_L = m g/(qS)`` (L = W).

ODEs are integrated by classical RK4 on graded sub-intervals with two Richardson levels
(h⁴ then h⁵ eliminated); the returned error is the difference between the last two
extrapolants. The maximum-range cruise is found as the end-of-cruise mass ``m_c`` that leaves
exactly the available fuel (energy), by a secant iteration on the post-cruise segments; the
cruise itself is then integrated with mass (piston) or energy (electric) as the variable.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext

PREC = 40
Dec = Decimal

G0 = Dec("9.80665")
R_STAR = Dec("8.31432")
M0 = Dec("0.0289644")
R0 = Dec(6356766)
P0 = Dec(101325)
LAYERS = (
    (Dec(0), Dec("288.15"), Dec("-0.0065")),
    (Dec(11000), Dec("216.65"), Dec(0)),
    (Dec(20000), Dec("216.65"), Dec("0.001")),
)


def D(x: float | int | str | Decimal) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(x)


def _pressure(h: Decimal, hb: Decimal, tb: Decimal, lb: Decimal, pb: Decimal) -> Decimal:
    if lb == 0:
        return pb * (-(G0 * M0 * (h - hb)) / (R_STAR * tb)).exp()
    t = tb + lb * (h - hb)
    return pb * (tb / t) ** (G0 * M0 / (R_STAR * lb))


def _base_pressures() -> list[Decimal]:
    ps = [P0]
    for (hb, tb, lb), (hn, _, _) in itertools.pairwise(LAYERS):
        ps.append(_pressure(hn, hb, tb, lb, ps[-1]))
    return ps


class Atm:
    def __init__(self) -> None:
        self.pb = _base_pressures()
        self.r = R_STAR / M0
        self.rho_sl = self.density(Dec(0))

    def geopotential(self, z: Decimal) -> Decimal:
        return R0 * z / (R0 + z)

    def state(self, z: Decimal) -> tuple[Decimal, Decimal]:
        h = self.geopotential(z)
        i = max(k for k, (hb, _, _) in enumerate(LAYERS) if h >= hb)
        hb, tb, lb = LAYERS[i]
        p = _pressure(h, hb, tb, lb, self.pb[i])
        t = tb + lb * (h - hb)
        return p, t

    def density(self, z: Decimal) -> Decimal:
        p, t = self.state(z)
        return p / ((R_STAR / M0) * t)

    def tropopause_geometric(self) -> Decimal:
        hb = LAYERS[1][0]
        return R0 * hb / (R0 - hb)


@dataclass
class RefAircraft:
    wing_area: Decimal
    cd0: Decimal
    k: Decimal
    cl_min_drag: Decimal
    cl_max: Decimal
    kind: str  # "piston" | "electric"
    power: Decimal  # sea-level (piston) or max (electric) shaft power per engine, W
    n_engines: int
    disk_area: Decimal
    k_loss: Decimal
    bsfc: Decimal = Decimal(0)  # kg/J (piston)
    efficiency: Decimal = Decimal(1)  # battery-to-shaft

    def __post_init__(self) -> None:
        self.atm = Atm()

    # --- propulsion ------------------------------------------------------------------
    def avail_shaft_power(self, h: Decimal) -> Decimal:  # per engine
        if self.kind == "electric":
            return self.power
        sigma = self.atm.density(h) / self.atm.rho_sl
        return self.power * max(Dec(0), (sigma - Dec("0.117")) / Dec("0.883"))

    def thrust_from_power(self, p: Decimal, v: Decimal, rho: Decimal) -> Decimal:
        """Per-engine thrust at shaft power p: real root of T³ + aT + b = 0."""
        if p == 0:
            return Dec(0)
        a = 2 * self.k_loss * p * v * rho * self.disk_area
        b = -2 * self.k_loss**2 * p**2 * rho * self.disk_area
        disc = (b / 2) ** 2 + (a / 3) ** 3
        s = disc.sqrt()
        u, w = -b / 2 + s, -b / 2 - s

        def cbrt(x: Decimal) -> Decimal:
            return x ** (Dec(1) / 3) if x >= 0 else -((-x) ** (Dec(1) / 3))

        t = cbrt(u) + cbrt(w)
        for _ in range(4):  # Newton polish (Cardano cancels when a³ ≫ b²)
            t -= (t**3 + a * t + b) / (3 * t * t + a)
        return t

    def shaft_power_for_thrust(self, t: Decimal, v: Decimal, rho: Decimal) -> Decimal:
        if t <= 0:
            return Dec(0)
        vi = (-v + (v * v + 2 * t / (rho * self.disk_area)).sqrt()) / 2
        return t * (v + vi) / self.k_loss

    def max_thrust(self, v: Decimal, h: Decimal) -> Decimal:
        rho = self.atm.density(h)
        return self.n_engines * self.thrust_from_power(self.avail_shaft_power(h), v, rho)

    def rates_full_throttle(self, h: Decimal) -> tuple[Decimal, Decimal]:
        """(fuel flow kg/s, power draw W) at full throttle (exact: P_shaft = P_avail)."""
        p = self.n_engines * self.avail_shaft_power(h)
        return self.rates_for_shaft(p)

    def rates_for_shaft(self, p: Decimal) -> tuple[Decimal, Decimal]:
        if self.kind == "electric":
            return Dec(0), p / self.efficiency
        return self.bsfc * p, p

    def rates_for_thrust(self, t: Decimal, v: Decimal, h: Decimal) -> tuple[Decimal, Decimal]:
        rho = self.atm.density(h)
        p = self.n_engines * self.shaft_power_for_thrust(t / self.n_engines, v, rho)
        return self.rates_for_shaft(p)

    # --- aerodynamics ----------------------------------------------------------------
    def cd(self, cl: Decimal) -> Decimal:
        return self.cd0 + self.k * (cl - self.cl_min_drag) ** 2

    def drag(self, m: Decimal, v: Decimal, h: Decimal) -> Decimal:
        q = self.atm.density(h) * v * v / 2
        cl = m * G0 / (q * self.wing_area)
        return q * self.wing_area * self.cd(cl)


# --------------------------------------------------------------------------- integration
Vec = list[Decimal]
Rhs = Callable[[Decimal, Vec], Vec]


def _rk4(f: Rhs, a: Decimal, b: Decimal, y0: Vec, n: int) -> Vec:
    h = (b - a) / n
    y = list(y0)
    x = a
    for _ in range(n):
        k1 = f(x, y)
        k2 = f(x + h / 2, [yi + h / 2 * ki for yi, ki in zip(y, k1, strict=True)])
        k3 = f(x + h / 2, [yi + h / 2 * ki for yi, ki in zip(y, k2, strict=True)])
        k4 = f(x + h, [yi + h * ki for yi, ki in zip(y, k3, strict=True)])
        y = [
            yi + h / 6 * (p + 2 * q + 2 * r + s)
            for yi, p, q, r, s in zip(y, k1, k2, k3, k4, strict=True)
        ]
        x += h
    return y


def _richardson(f: Rhs, a: Decimal, b: Decimal, y0: Vec, n: int) -> tuple[Vec, Decimal]:
    y1, y2, y3 = (_rk4(f, a, b, y0, n * m) for m in (1, 2, 4))
    r1 = [(16 * q - p) / 15 for p, q in zip(y1, y2, strict=True)]
    r2 = [(16 * q - p) / 15 for p, q in zip(y2, y3, strict=True)]
    r3 = [(32 * q - p) / 31 for p, q in zip(r1, r2, strict=True)]
    return r3, [abs(p - q) for p, q in zip(r2, r3, strict=True)]


def integrate(f: Rhs, breaks: Sequence[Decimal], y0: Vec, n: int) -> tuple[Vec, Vec]:
    """Piecewise Richardson-RK4 over consecutive break points; per-component absolute error
    estimate (difference of the last two extrapolants, summed over sub-intervals)."""
    y, err = list(y0), [Dec(0)] * len(y0)
    for a, b in itertools.pairwise(breaks):
        if a == b:
            continue
        y, e = _richardson(f, a, b, y, n)
        err = [p + q for p, q in zip(err, e, strict=True)]
    return y, err


def graded(
    a: Decimal, b: Decimal, toward_b: bool = True, levels: int = 8, uniform: int = 8
) -> list[Decimal]:
    """Break points: ``uniform`` equal pieces, then halving repeatedly towards one end."""
    pts = [a + (b - a) * i / uniform for i in range(uniform + 1)]
    lo, hi = (pts[-2], b) if toward_b else (a, pts[1])
    for _ in range(levels):
        if toward_b:
            lo = (lo + hi) / 2
            pts.append(lo)
        else:
            hi = (lo + hi) / 2
            pts.append(hi)
    return sorted(set(pts), reverse=a > b)


# --------------------------------------------------------------------------- segments
@dataclass
class SegOut:
    m_end: Decimal
    fuel: Decimal
    energy: Decimal
    time: Decimal
    dist: Decimal
    reserve: bool
    err: Vec  # absolute errors of (distance, time, energy, mass)


N = 64  # RK4 steps per sub-interval at the coarsest Richardson level


def takeoff(
    ac: RefAircraft,
    m: Decimal,
    alt: Decimal,
    cl_ground: Decimal,
    mu: Decimal,
    vlof_ratio: Decimal,
    cl_max: Decimal,
    reserve: bool = False,
) -> SegOut:
    rho = ac.atm.density(alt)
    vlof = vlof_ratio * (2 * m * G0 / (rho * ac.wing_area * cl_max)).sqrt()
    cdg = ac.cd(cl_ground)
    ff, pd = ac.rates_full_throttle(alt)

    def rhs(v: Decimal, y: Vec) -> Vec:
        mass = y[3]
        q = rho * v * v / 2
        t = ac.max_thrust(v, alt)
        a = (t - q * ac.wing_area * cdg - mu * (mass * G0 - q * ac.wing_area * cl_ground)) / mass
        return [v / a, 1 / a, pd / a, -ff / a]

    y, err = integrate(rhs, graded(Dec(0), vlof, False, 4), [Dec(0)] * 3 + [m], N)
    return SegOut(y[3], m - y[3], y[2], y[1], y[0], reserve, err)


def climb(
    ac: RefAircraft, m: Decimal, h0: Decimal, h1: Decimal, v: Decimal, reserve: bool = False
) -> SegOut:
    def rhs(h: Decimal, y: Vec) -> Vec:
        mass = y[3]
        t = ac.max_thrust(v, h)
        rc = (t - ac.drag(mass, v, h)) * v / (mass * G0)
        if rc <= 0:
            raise ValueError("reference climb: no climb capability")
        ff, pd = ac.rates_full_throttle(h)
        sg = min(rc / v, Dec(1))
        return [v * (1 - sg * sg).sqrt() / rc, 1 / rc, pd / rc, -ff / rc]

    br = graded(h0, h1, True, 10)
    trop = ac.atm.tropopause_geometric()
    if h0 < trop < h1:  # integrate across the lapse-rate kink separately on each side
        br = sorted(set(graded(h0, trop, True, 6) + graded(trop, h1, True, 10)))
    y, err = integrate(rhs, br, [Dec(0)] * 3 + [m], N)
    return SegOut(y[3], m - y[3], y[2], y[1], y[0], reserve, err)


def descent(
    ac: RefAircraft,
    m: Decimal,
    h0: Decimal,
    h1: Decimal,
    v: Decimal,
    gamma: Decimal,
    reserve: bool = False,
) -> SegOut:
    sin_g = _sin(gamma)
    cos_g = _cos(gamma)
    hdot = v * sin_g

    def rhs(s: Decimal, y: Vec) -> Vec:
        mass = y[3]
        h = h0 - s
        t_req = ac.drag(mass, v, h) + mass * G0 * sin_g
        ff, pd = ac.rates_for_thrust(max(t_req, Dec(0)), v, h)
        return [v * cos_g / -hdot, 1 / -hdot, pd / -hdot, -ff / -hdot]

    br = graded(Dec(0), h0 - h1, True, 3)
    trop = ac.atm.tropopause_geometric()
    if h1 < trop < h0:  # split at the lapse-rate kink (s = h0 − h)
        br = sorted(set([*br, h0 - trop, *graded(h0 - trop, h0 - h1, True, 3)]))
    y, err = integrate(rhs, br, [Dec(0)] * 3 + [m], N)
    return SegOut(y[3], m - y[3], y[2], y[1], y[0], reserve, err)


def loiter(
    ac: RefAircraft,
    m: Decimal,
    alt: Decimal,
    v0: Decimal,
    duration: Decimal,
    constant_cl: bool = False,
    reserve: bool = False,
) -> SegOut:
    rho = ac.atm.density(alt)
    cl0 = m * G0 / (rho * v0 * v0 / 2 * ac.wing_area)

    def speed(mass: Decimal) -> Decimal:
        return (2 * mass * G0 / (rho * ac.wing_area * cl0)).sqrt() if constant_cl else v0

    def rhs(_t: Decimal, y: Vec) -> Vec:
        v = speed(y[3])
        ff, pd = ac.rates_for_thrust(ac.drag(y[3], v, alt), v, alt)
        return [v, Dec(1), pd, -ff]

    y, err = integrate(rhs, graded(Dec(0), duration, True, 2), [Dec(0)] * 3 + [m], N)
    return SegOut(y[3], m - y[3], y[2], duration, y[0], reserve, err)


def cruise_by_distance(
    ac: RefAircraft,
    m: Decimal,
    alt: Decimal,
    v0: Decimal,
    dist: Decimal,
    constant_cl: bool = False,
    reserve: bool = False,
) -> SegOut:
    rho = ac.atm.density(alt)
    cl0 = m * G0 / (rho * v0 * v0 / 2 * ac.wing_area)

    def speed(mass: Decimal) -> Decimal:
        return (2 * mass * G0 / (rho * ac.wing_area * cl0)).sqrt() if constant_cl else v0

    def rhs(_x: Decimal, y: Vec) -> Vec:
        v = speed(y[3])
        ff, pd = ac.rates_for_thrust(ac.drag(y[3], v, alt), v, alt)
        return [Dec(1), 1 / v, pd / v, -ff / v]

    y, err = integrate(rhs, graded(Dec(0), dist, True, 2), [Dec(0)] * 3 + [m], N)
    return SegOut(y[3], m - y[3], y[2], y[1], dist, reserve, err)


def cruise_to_mass(
    ac: RefAircraft, m0: Decimal, m1: Decimal, alt: Decimal, v0: Decimal, constant_cl: bool = False
) -> SegOut:
    """Piston cruise from mass m0 down to m1 (mass as the independent variable)."""
    rho = ac.atm.density(alt)
    cl0 = m0 * G0 / (rho * v0 * v0 / 2 * ac.wing_area)

    def speed(mass: Decimal) -> Decimal:
        return (2 * mass * G0 / (rho * ac.wing_area * cl0)).sqrt() if constant_cl else v0

    def rhs(mass: Decimal, y: Vec) -> Vec:  # d/dm of (x, t, E), m decreasing
        v = speed(mass)
        ff, pd = ac.rates_for_thrust(ac.drag(mass, v, alt), v, alt)
        return [v / -ff, 1 / -ff, pd / -ff]

    y, err = integrate(rhs, graded(m0, m1, True, 2), [Dec(0)] * 3, N)
    return SegOut(m1, m0 - m1, y[2], y[1], y[0], False, [*err, Dec(0)])


def _sin(x: Decimal) -> Decimal:
    with localcontext() as c:
        c.prec += 5
        s, term, k = Dec(0), x, 1
        while abs(term) > Dec(10) ** (-(c.prec + 2)):
            s += term
            term *= -x * x / ((k + 1) * (k + 2))
            k += 2
    return +s


def _cos(x: Decimal) -> Decimal:
    return (1 - _sin(x) ** 2).sqrt()


@dataclass
class MissionRef:
    range: Decimal
    fuel_used: Decimal
    time: Decimal
    energy_used: Decimal
    err: dict[str, Decimal]  # absolute error estimate of the reference per quantity
    segments: list[SegOut]


def totals(segs: list[SegOut], extra: dict[str, Decimal] | None = None) -> MissionRef:
    """Mission totals; ``err`` sums the segments' component errors (mass errors accumulate
    into every later segment's fuel, hence the sum over all segments for fuel) plus
    ``extra`` (errors propagated through the max-range root)."""
    nr = [s for s in segs if not s.reserve]
    err = {
        "range": sum((s.err[0] for s in nr), Dec(0)),
        "time": sum((s.err[1] for s in segs), Dec(0)),
        "energy_used": sum((s.err[2] for s in nr), Dec(0)),
        "fuel_used": sum((s.err[3] for s in segs), Dec(0)),
    }
    for k, v in (extra or {}).items():
        err[k] += v
    return MissionRef(
        sum((s.dist for s in nr), Dec(0)),
        sum((s.fuel for s in nr), Dec(0)),
        sum((s.time for s in segs), Dec(0)),
        sum((s.energy for s in nr), Dec(0)),
        err,
        segs,
    )


def secant(f: Callable[[Decimal], Decimal], x0: Decimal, x1: Decimal, tol: Decimal) -> Decimal:
    f0, f1 = f(x0), f(x1)
    for _ in range(60):
        if f1 == f0:
            return x1
        x2 = x1 - f1 * (x1 - x0) / (f1 - f0)
        x0, f0, x1, f1 = x1, f1, x2, f(x2)
        if abs(x1 - x0) <= tol:
            return x1
    raise RuntimeError("secant did not converge")


def run_with_context(fn: Callable[[], MissionRef]) -> MissionRef:
    with localcontext() as c:
        c.prec = PREC
        return fn()
