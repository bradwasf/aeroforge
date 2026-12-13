"""Independent exact-arithmetic oracles for the structures verification
(validation/reports/structures-verification.md, Part 1 §1.1).

Nothing here imports or copies ``aeroforge.analyses.structures``. All arithmetic is exact
(``fractions.Fraction``): floats from the module are converted exactly with ``Fraction(x)``.

* :func:`green_moments` — raw area moments of a polygon by Green's theorem (O-green).
* :class:`ThinCell` — a thin-walled single cell: section properties as a sum of wall ribbons
  by Green's theorem minus the dropped ``L t³/12`` terms (O-green); shear flow from the
  equilibrium statements (O-flow); centre of twist from the Bredt-corrected warping function
  (O-warp).
* :func:`cantilever` — exact piecewise-polynomial cantilever (O-poly).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction as F
from functools import cached_property
from math import isqrt

# --------------------------------------------------------------------------------------------
# polynomials with Fraction coefficients, lowest degree first
# --------------------------------------------------------------------------------------------
Poly = list


def padd(a: Poly, b: Poly) -> Poly:
    n = max(len(a), len(b))
    return [(a[i] if i < len(a) else F(0)) + (b[i] if i < len(b) else F(0)) for i in range(n)]


def pscale(a: Poly, k) -> Poly:
    return [c * k for c in a]


def pmul(a: Poly, b: Poly) -> Poly:
    out = [F(0)] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[i + j] += x * y
    return out


def pint(a: Poly) -> Poly:
    """Antiderivative with zero constant."""
    return [F(0)] + [c / (i + 1) for i, c in enumerate(a)]


def peval(a: Poly, x) -> F:
    r = F(0)
    for c in reversed(a):
        r = r * x + c
    return r


def pdefint(a: Poly, lo, hi) -> F:
    P = pint(a)
    return peval(P, hi) - peval(P, lo)


def pderiv(a: Poly) -> Poly:
    return [c * i for i, c in enumerate(a)][1:] or [F(0)]


def rsqrt(x: F) -> F:
    """Exact square root of a rational perfect square (raises otherwise)."""
    x = F(x)
    n, d = x.numerator, x.denominator
    rn, rd = isqrt(n), isqrt(d)
    if rn * rn != n or rd * rd != d:
        raise ValueError(f"{x} is not a rational square")
    return F(rn, rd)


# --------------------------------------------------------------------------------------------
# Green's theorem (O-green)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Moments:
    """Raw moments about the origin: ∫dA, ∫x dA, ∫z dA, ∫x² dA, ∫z² dA, ∫xz dA."""

    A: F
    Sx: F
    Sz: F
    Ixx0: F
    Izz0: F
    Ixz0: F

    def __add__(self, o: Moments) -> Moments:
        return Moments(*(a + b for a, b in zip(self.astuple(), o.astuple(), strict=True)))

    def __sub__(self, o: Moments) -> Moments:
        return Moments(*(a - b for a, b in zip(self.astuple(), o.astuple(), strict=True)))

    def astuple(self):
        return (self.A, self.Sx, self.Sz, self.Ixx0, self.Izz0, self.Ixz0)

    def central(self) -> tuple[F, F, F, F, F]:
        """(cx, cz, Izz, Ixx, Ixz) about the centroid; Izz = ∫z̃², Ixx = ∫x̃², Ixz = ∫x̃z̃."""
        cx, cz = self.Sx / self.A, self.Sz / self.A
        return (cx, cz, self.Izz0 - self.A * cz * cz, self.Ixx0 - self.A * cx * cx,
                self.Ixz0 - self.A * cx * cz)


ZERO = Moments(F(0), F(0), F(0), F(0), F(0), F(0))


def green_moments(poly: list[tuple[F, F]]) -> Moments:
    """Moments of a simple polygon region (either orientation; returned positive) by Green's
    theorem: with c = x_i z_{i+1} − x_{i+1} z_i,
    A = Σc/2, ∫x = Σ(x_i + x_{i+1})c/6, ∫x² = Σ(x_i² + x_i x_{i+1} + x_{i+1}²)c/12,
    ∫xz = Σ(x_i z_{i+1} + 2x_i z_i + 2x_{i+1} z_{i+1} + x_{i+1} z_i)c/24."""
    A = Sx = Sz = Ixx = Izz = Ixz = F(0)
    n = len(poly)
    for i in range(n):
        x0, z0 = poly[i]
        x1, z1 = poly[(i + 1) % n]
        c = x0 * z1 - x1 * z0
        A += c / 2
        Sx += (x0 + x1) * c / 6
        Sz += (z0 + z1) * c / 6
        Ixx += (x0 * x0 + x0 * x1 + x1 * x1) * c / 12
        Izz += (z0 * z0 + z0 * z1 + z1 * z1) * c / 12
        Ixz += (x0 * z1 + 2 * x0 * z0 + 2 * x1 * z1 + x1 * z0) * c / 24
    s = 1 if A > 0 else -1
    return Moments(s * A, s * Sx, s * Sz, s * Ixx, s * Izz, s * Ixz)


def shoelace(poly) -> F:
    n = len(poly)
    return sum((poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1]
                for i in range(n)), F(0)) / 2


# --------------------------------------------------------------------------------------------
# thin-walled single cell (O-green, O-flow, O-warp)
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Flow:
    """Exact shear flow: ``q[i]`` is a polynomial in the arc length s ∈ [0, L_i] of wall i."""

    q: list[Poly]
    L: list[F]

    def at_ends(self):
        return [peval(p, 0) for p in self.q], [peval(p, L) for p, L in zip(self.q, self.L, strict=True)]

    def max_abs(self) -> list[F]:
        out = []
        for p, L in zip(self.q, self.L, strict=True):
            cands = [abs(peval(p, 0)), abs(peval(p, L))]
            if len(p) >= 3 and p[2] != 0:
                s = -p[1] / (2 * p[2])
                if 0 < s < L:
                    cands.append(abs(peval(p, s)))
            out.append(max(cands))
        return out

    def integrals(self) -> list[F]:
        return [pdefint(p, 0, L) for p, L in zip(self.q, self.L, strict=True)]


@dataclass
class ThinCell:
    nodes: list[tuple[F, F]]
    t: list[F]
    booms: list[F] = field(default_factory=list)
    walls_direct: bool = True

    def __post_init__(self):
        self.nodes = [(F(x), F(z)) for x, z in self.nodes]
        self.t = [F(v) for v in self.t]
        self.booms = [F(v) for v in self.booms] if self.booms else [F(0)] * len(self.nodes)

    @property
    def n(self) -> int:
        return len(self.nodes)

    @cached_property
    def walls(self):
        """(P_i, e_i, L_i) with exact rational unit direction e_i."""
        out = []
        for i in range(self.n):
            x0, z0 = self.nodes[i]
            x1, z1 = self.nodes[(i + 1) % self.n]
            L = rsqrt((x1 - x0) ** 2 + (z1 - z0) ** 2)
            out.append(((x0, z0), ((x1 - x0) / L, (z1 - z0) / L), L))
        return out

    # ---- O-green ----------------------------------------------------------------------
    def ribbon(self, i: int) -> list[tuple[F, F]]:
        (x0, z0), (ex, ez), L = self.walls[i]
        nx, nz = -ez, ex
        h = self.t[i] / 2
        x1, z1 = x0 + L * ex, z0 + L * ez
        return [(x0 - h * nx, z0 - h * nz), (x1 - h * nx, z1 - h * nz),
                (x1 + h * nx, z1 + h * nz), (x0 + h * nx, z0 + h * nz)]

    @cached_property
    def moments(self) -> Moments:
        """Direct-stress area moments: Σ Green(ribbon) − Σ (L t³/12)(n n) + booms."""
        m = ZERO
        if self.walls_direct:
            for i in range(self.n):
                _, (ex, ez), L = self.walls[i]
                nx, nz = -ez, ex
                k = L * self.t[i] ** 3 / 12
                m = m + green_moments(self.ribbon(i)) - Moments(
                    F(0), F(0), F(0), k * nx * nx, k * nz * nz, k * nx * nz)
        for (x, z), B in zip(self.nodes, self.booms, strict=True):
            m = m + Moments(B, B * x, B * z, B * x * x, B * z * z, B * x * z)
        return m

    @cached_property
    def props(self):
        return self.moments.central()

    @property
    def material_area(self) -> F:
        return sum((L * t for (_, _, L), t in zip(self.walls, self.t, strict=True)), F(0)) + sum(self.booms)

    @property
    def signed_area(self) -> F:
        return shoelace(self.nodes)

    @property
    def J(self) -> F:
        return 4 * self.signed_area ** 2 / sum((L / t for (_, _, L), t in zip(self.walls, self.t, strict=True)), F(0))

    def unit_bending(self) -> tuple[F, F]:
        """(a, b) of σ = a x̃ + b z̃ for M = 1: ∫σz̃ dA = −1 and ∫σx̃ dA = 0, i.e.
        a Ixz + b Izz = −1, a Ixx + b Ixz = 0 (Cramer)."""
        _, _, Izz, Ixx, Ixz = self.props
        # [[Ixz, Izz], [Ixx, Ixz]] [a, b]^T = [-1, 0]^T
        det = Ixz * Ixz - Izz * Ixx
        a = (-1 * Ixz - Izz * 0) / det
        b = (Ixz * 0 - Ixx * (-1)) / det
        return a, b

    def node_stress(self, M) -> list[F]:
        a, b = self.unit_bending()
        cx, cz = self.props[:2]
        return [F(M) * (a * (x - cx) + b * (z - cz)) for x, z in self.nodes]

    # ---- O-flow -----------------------------------------------------------------------
    @cached_property
    def open_unit(self) -> list[Poly]:
        """Open flow for S = 1, cut at the start of wall 0: dq/ds = t f(s) on a wall and a jump
        B f at each boom, with f = a x̃ + b z̃ of the unit moment (∂σ/∂y = −S f)."""
        a, b = self.unit_bending()
        cx, cz = self.props[:2]

        def f(x, z):
            return a * (x - cx) + b * (z - cz)

        q = F(0)
        out = []
        for i in range(self.n):
            (x0, z0), (ex, ez), L = self.walls[i]
            tw = self.t[i] if self.walls_direct else F(0)
            f0 = f(x0, z0)
            df = a * ex + b * ez  # df/ds
            p = [q, tw * f0, tw * df / 2]
            out.append(p)
            q = peval(p, L)
            j = (i + 1) % self.n
            q += self.booms[j] * f(*self.nodes[j])
        assert q == 0, f"oracle open flow does not close: {q}"
        return out

    def _arm(self, i) -> F:
        (x0, z0), (ex, ez), _ = self.walls[i]
        return z0 * ex - x0 * ez  # (P × e)_y = z e_x − x e_z

    def flow(self, S, x_S, T) -> Flow:
        """q = S q_b + q0 with Σ c_i ∫q ds = −x_S S + T (moment about +y of the applied
        loads about the origin)."""
        S, x_S, T = F(S), F(x_S), F(T)
        Ls = [L for _, _, L in self.walls]
        base = [pscale(p, S) for p in self.open_unit]
        mom_b = sum((self._arm(i) * pdefint(base[i], 0, Ls[i]) for i in range(self.n)), F(0))
        sum_cl = sum((self._arm(i) * Ls[i] for i in range(self.n)), F(0))
        q0 = (-x_S * S + T - mom_b) / sum_cl
        return Flow([padd(p, [q0]) for p in base], Ls)

    def resultants(self, fl: Flow):
        ints = fl.integrals()
        fx = sum((e[0] * v for (_, e, _), v in zip(self.walls, ints, strict=True)), F(0))
        fz = sum((e[1] * v for (_, e, _), v in zip(self.walls, ints, strict=True)), F(0))
        ty = sum((self._arm(i) * ints[i] for i in range(self.n)), F(0))
        return fx, fz, ty

    def line_q_over_t(self, fl: Flow) -> F:
        return sum((v / t for v, t in zip(fl.integrals(), self.t, strict=True)), F(0))

    @cached_property
    def shear_centre_flow(self) -> F:
        """O-flow: x at which a unit vertical shear gives ∮ q/t ds = 0."""
        fl0 = self.flow(1, 0, 0)
        # adding a constant c changes ∮q/t by c ∮ds/t and the moment by c Σ c_i L_i
        inv = sum((L / t for (_, _, L), t in zip(self.walls, self.t, strict=True)), F(0))
        c = -self.line_q_over_t(fl0) / inv
        fl = Flow([padd(p, [c]) for p in fl0.q], fl0.L)
        ty = self.resultants(fl)[2]
        return -ty  # ty = −x_sc · 1

    def twist_rate(self, fl: Flow, G) -> F:
        """θ' from ∮ q/t ds = 2 A G θ' with q positive along the node order and A the area
        swept in that order (counter-clockwise positive): θ' about +y (right-hand rule, x aft,
        z up) is −∮q/t ds /(2 A_s G) (a counter-clockwise flow in the x–z plane is a moment
        about −y)."""
        return -self.line_q_over_t(fl) / (2 * self.signed_area * F(G))

    def shear_flex(self) -> F:
        fl = self.flow(1, self.shear_centre_flow, 0)
        return sum((pdefint(pmul(p, p), 0, L) / t for p, L, t in zip(fl.q, fl.L, self.t, strict=True)), F(0))

    # ---- O-warp -----------------------------------------------------------------------
    @cached_property
    def centre_of_twist(self) -> tuple[F, F]:
        """Pole P with ∫ω_P x̃ dA = ∫ω_P z̃ dA = 0, ω_P(s) = ∫(r_P − ψ/t) ds from node 0,
        r_P = (x − p_x) e_z − (z − p_z) e_x, ψ = 2 A_s/∮ds/t. For a pole P,
        ω_P(s) = ω_O(s) − p_x (z(s) − z_0) + p_z (x(s) − x_0)."""
        inv = sum((L / t for (_, _, L), t in zip(self.walls, self.t, strict=True)), F(0))
        psi = 2 * self.signed_area / inv
        cx, cz = self.props[:2]
        # ω_O at nodes (linear along a wall)
        w = [F(0)]
        for i in range(self.n):
            (x0, z0), (ex, ez), L = self.walls[i]
            r = x0 * ez - z0 * ex
            w.append(w[-1] + (r - psi / self.t[i]) * L)
        assert w[-1] == 0, "warping not single-valued"
        # ∫ ω x̃ dA and ∫ ω z̃ dA: linear×linear on walls (Simpson exact), plus booms
        Iwx = Iwz = F(0)
        for i in range(self.n):
            (x0, z0), (ex, ez), L = self.walls[i]
            x1, z1 = x0 + L * ex, z0 + L * ez
            if self.walls_direct:
                dA = self.t[i] * L
                w0, w1 = w[i], w[i + 1]
                for (g0, g1), acc in (((x0 - cx, x1 - cx), "x"), ((z0 - cz, z1 - cz), "z")):
                    v = dA * (2 * w0 * g0 + w0 * g1 + w1 * g0 + 2 * w1 * g1) / 6
                    if acc == "x":
                        Iwx += v
                    else:
                        Iwz += v
            B = self.booms[i]
            xi, zi = self.nodes[i]
            Iwx += B * w[i] * (xi - cx)
            Iwz += B * w[i] * (zi - cz)
        _, _, Izz, Ixx, Ixz = self.props
        # ∫ω_P x̃ = Iwx − p_x ∫(z − z0) x̃ + p_z ∫(x − x0) x̃ = Iwx − p_x Ixz + p_z Ixx = 0
        # ∫ω_P z̃ = Iwz − p_x Izz + p_z Ixz = 0
        det = (-Ixz) * Ixz - Ixx * (-Izz)
        px = ((-Iwx) * Ixz - Ixx * (-Iwz)) / det
        pz = ((-Ixz) * (-Iwz) - (-Iwx) * (-Izz)) / det
        return px, pz


# --------------------------------------------------------------------------------------------
# cantilever (O-poly)
# --------------------------------------------------------------------------------------------
@dataclass
class BeamOracle:
    y: list[F]
    shear: list[F]
    moment: list[F]
    slope: list[F]
    deflection: list[F]
    shear_deflection: list[F]
    twist: list[F]
    total_load: F
    S_in: list[Poly]
    """Shear inside each element (excluding point loads at its inboard node)."""
    M_in: list[Poly]
    T_in: list[Poly]
    """Torque about x_ref inside each element."""


def cantilever(y, p_elem, tau_elem, point_f, point_t, ei, gj, fs, xsc, x_ref) -> BeamOracle:
    """Exact cantilever clamped at y[0]. ``p_elem[j]`` / ``tau_elem[j]``: load polynomials in
    the global coordinate y on element j; ``point_f``/``point_t``: dicts node index → value;
    ``ei, gj, fs, xsc``: per element (fs = f_s/G). Node shear/torque are inboard limits."""
    y = [F(v) for v in y]
    n = len(y)
    pf = [F(point_f.get(k, 0)) for k in range(n)]
    pt = [F(point_t.get(k, 0)) for k in range(n)]
    S_in: list[Poly] = [None] * (n - 1)
    T_in: list[Poly] = [None] * (n - 1)
    M_in: list[Poly] = [None] * (n - 1)
    s_out = pf[n - 1]  # outboard shear seen inside the last element
    t_out = pt[n - 1]
    m_out = F(0)
    shear = [F(0)] * n
    torque = [F(0)] * n
    moment = [F(0)] * n
    shear[n - 1], torque[n - 1] = pf[n - 1], pt[n - 1]
    for j in range(n - 2, -1, -1):
        b = y[j + 1]
        P = pint(p_elem[j])
        # S(y) = s_out + P(b) − P(y)
        S_in[j] = padd([s_out + peval(P, b)], pscale(P, -1))
        Tq = pint(tau_elem[j])
        T_in[j] = padd([t_out + peval(Tq, b)], pscale(Tq, -1))
        # M' = −S, M(b) = m_out → M(y) = m_out + ∫_y^b S
        IS = pint(S_in[j])
        M_in[j] = padd([m_out + peval(IS, b)], pscale(IS, -1))
        shear[j] = peval(S_in[j], y[j]) + pf[j]
        torque[j] = peval(T_in[j], y[j]) + pt[j]
        moment[j] = peval(M_in[j], y[j])
        s_out, t_out, m_out = shear[j], torque[j], moment[j]
    total = shear[0]
    slope = [F(0)] * n
    defl = [F(0)] * n
    wsh = [F(0)] * n
    tw = [F(0)] * n
    for j in range(n - 1):
        a, b = y[j], y[j + 1]
        kap = pscale(M_in[j], 1 / F(ei[j]))
        th = padd([slope[j] - peval(pint(kap), a)], pint(kap))  # slope(y)
        slope[j + 1] = peval(th, b)
        defl[j + 1] = defl[j] + pdefint(th, a, b)
        wsh[j + 1] = wsh[j] + F(fs[j]) * pdefint(S_in[j], a, b)
        tsc = padd(T_in[j], pscale(S_in[j], -(F(x_ref) - F(xsc[j]))))
        tw[j + 1] = tw[j] + pdefint(tsc, a, b) / F(gj[j])
    return BeamOracle(y, shear, moment, slope, defl, wsh, tw, total, S_in, M_in, T_in)


def poly_to_callable(polys: list[Poly]):
    """Element load callable ``f(s, j)`` for the module from exact polynomials (Horner in
    float; exact when the coefficients are dyadic)."""
    import numpy as np

    fl = [[float(c) for c in p] for p in polys]

    def f(s, j):
        s = np.asarray(s, float)
        r = np.zeros_like(s)
        for c in reversed(fl[j]):
            r = r * s + c
        return r

    return f


def rel(a, b, scale=None) -> float:
    """|a − b| / scale (default |b|), as float."""
    sc = abs(F(b)) if scale is None else abs(F(scale))
    d = abs(F(a) - F(b))
    if sc == 0:
        return float(d)
    return float(d / sc)
