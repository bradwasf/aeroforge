"""Frequency-domain numerics for SISO loops: crossover location and H-infinity peaks.

Used by :func:`aeroforge.control.lti.loop_margins` and friends. No polynomial (transfer-
function coefficient) arithmetic is used anywhere: ``L`` is always evaluated from a balanced
state-space realisation by a dense complex LU solve, and every reported crossover is a
sign change of ``|L| - 1`` or ``Im L`` that was bracketed on a frequency grid and polished
with Brent's method on freshly evaluated ``L``.

Crossover location (:func:`crossings`)
--------------------------------------
1. **Realisation.** ``(A, B, C, D)`` is diagonally balanced by powers of two
   (``scipy.linalg.matrix_balance``, exact in floating point).
2. **Range.** For a continuous loop, ``|L(jw) - D| <= ||C|| ||B|| / (w - ||A||)`` for
   ``w > ||A||`` (Neumann series of the resolvent), so no gain crossover lies above
   ``w_max = ||A|| + ||B|| ||C|| / | 1 - |D| |`` (``|D| != 1``). The base log grid always
   extends to ``max(w_max, 100 max|p|, 100 max|z|)``; for discrete loops it ends at the
   Nyquist frequency ``pi/dt`` (excluded from the grid and checked exactly, ``z = -1``).
3. **Seeds (grid-free).** All imaginary-axis zeros of ``1 - L(-s)L(s)`` (gain crossings)
   and of ``L(s) - L(-s)`` (real-axis crossings) are computed as finite generalised
   eigenvalues of Rosenbrock pencils -- the Hamiltonian characterisation of Boyd,
   Balakrishnan & Kabamba (1989) written for SISO. Discrete loops use the exact Cayley map
   ``z = (1+s)/(1-s)`` (or ``z = -(1+s)/(1-s)`` if ``L`` has a pole at ``z = -1``). Each
   seed adds grid points at relative offsets ``1e-2 ... 1e-10`` around it. Seeds are never
   reported as crossings themselves.
4. **Resonance refinement.** Around each lightly damped (``zeta < 0.5``) pole and zero
   ``lambda`` of ``L`` (continuous equivalent ``ln(z)/dt`` for discrete loops) grid points
   are added at ``|Im lambda| + |Re lambda| u`` for ``|u|`` in ``[0, 1e-2 ... 1e4]``: the
   resonance's half-power bandwidth is ``|Re lambda| ~ zeta wn``, so the refinement is
   derived from the pole/zero, not from a fixed grid density.
5. **Bracketing and polishing.** Every adjacent pair of grid points with a sign change is
   polished with ``scipy.optimize.brentq`` on re-evaluated ``L``. A phase crossing is kept
   only if ``Re L < 0`` and ``|Im L| <= 1e-6 |L|`` at the polished root (this rejects a
   sign change through a pole).
6. **Imaginary-axis poles** of ``L`` (``|Re lambda| <= 1e-10 |lambda|``, or ``||z| - 1|``
   for discrete loops, and controllable and observable by the PBH test) are *excluded*: no
   bracket may contain one. This corresponds to indenting the Nyquist contour around the
   pole with an infinitesimal semicircle, on which ``|L| = inf``; such a semicircle carries
   no finite gain or phase crossover. ``w = 0`` with a pole there (integrators) is treated
   the same way.

Limitations: a tangency (``|L|`` touching 1 without crossing) is not a crossover and is not
reported. If ``|D| = 1`` there is no finite gain-crossover bound; the grid then extends to
``1e3`` times the largest pole/zero magnitude and relies on the seeds above that.

H-infinity norm (:func:`hinf_norm`)
-----------------------------------
Bruinsma & Steinbuch (1990) level-set iteration (quadratically convergent refinement of the
bisection of Boyd, Balakrishnan & Kabamba 1989): with a lower bound ``g``, the frequencies
where ``|G(jw)| = (1 + 2 rtol) g`` are the imaginary-axis zeros of ``1 - G~G/g^2`` (pencil
eigenvalues as above); ``|G|`` is evaluated at the midpoints between consecutive ones and the
largest value becomes the new lower bound. When no imaginary-axis zero remains, the peak lies
in ``[g, (1 + 2 rtol) g)``. The lower bound is always a value of ``|G|`` actually evaluated
at a frequency, so the result is never larger than the true norm. Discrete systems are
mapped by the Cayley transform, which preserves the set of values on the boundary.

References: [BBK1989], [BRUINSMA-STEINBUCH1990] in SOURCES.md.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass

import numpy as np
import scipy.linalg as sla
import scipy.optimize as sopt

_EPS = np.finfo(float).eps
# Seed acceptance: |Re lambda| <= _SEED_TOL |lambda| (generous: seeds only add grid points).
_SEED_TOL = 1e-3
# Imaginary-axis pole test: |Re lambda| <= _AXIS_TOL |lambda| (continuous) or
# ||z| - 1| <= _AXIS_TOL (discrete).
_AXIS_TOL = 1e-10
# Relative offsets of the grid points added around every seed and axis pole.
_SEED_OFFSETS = 10.0 ** -np.arange(2.0, 10.5, 0.5)
# Resonance refinement: offsets in units of the pole/zero's |Re lambda|.
_FAN = np.concatenate([[0.0], np.geomspace(1e-2, 1e4, 121)])


@dataclass(frozen=True)
class Realisation:
    """Balanced SISO realisation ``(A, B, C, D)`` with sample time ``dt`` (``None`` = continuous).

    ``B`` is ``(n, 1)``, ``C`` is ``(1, n)``, ``D`` a float. Frequencies are rad/s.
    """

    A: np.ndarray
    B: np.ndarray
    C: np.ndarray
    D: float
    dt: float | None

    @property
    def n(self) -> int:
        return int(self.A.shape[0])

    @property
    def nyquist(self) -> float:
        return math.pi / self.dt if self.dt else math.inf

    def points(self, w: np.ndarray) -> np.ndarray:
        w = np.asarray(w, float)
        return np.exp(1j * w * self.dt) if self.dt else 1j * w

    def __call__(self, w: np.ndarray | float) -> np.ndarray:
        """``L`` at frequencies ``w`` (rad/s). A point exactly on a pole gives ``inf``."""
        return evaluate(self.A, self.B, self.C, self.D, self.points(np.atleast_1d(w)))


def realisation(sys: object) -> Realisation:
    """Balanced realisation of a SISO python-control LTI object (or ``(A, B, C, D, dt)``)."""
    if isinstance(sys, tuple):
        A, B, C, D, dt = sys
    else:
        import control as ct

        ss = ct.ss(sys)
        if ss.ninputs != 1 or ss.noutputs != 1:
            raise ValueError("SISO system required")
        A, B, C, D = ss.A, ss.B, ss.C, ss.D
        dt = None if ss.dt in (0, None) or ss.dt is True else float(ss.dt)
    A = np.atleast_2d(np.asarray(A, float)) if np.size(A) else np.zeros((0, 0))
    n = A.shape[0]
    B = np.asarray(B, float).reshape(n, 1)
    C = np.asarray(C, float).reshape(1, n)
    d = float(np.asarray(D, float).ravel()[0])
    for M in (A, B, C):
        if not np.all(np.isfinite(M)):
            raise ValueError("system matrices must be finite")
    if not math.isfinite(d):
        raise ValueError("system matrices must be finite")
    if n:
        _, sc = sla.matrix_balance(A, permute=False, separate=True)
        s = sc[0]
        A = A * (1.0 / s)[:, None] * s[None, :]
        B = B / s[:, None]
        C = C * s[None, :]
    return Realisation(A, B, C, d, dt)


def evaluate(A: np.ndarray, B: np.ndarray, C: np.ndarray, D: float,
             pts: np.ndarray) -> np.ndarray:
    """``C (pI - A)^-1 B + D`` at complex points ``pts`` (batched LU; ``inf`` on a pole)."""
    pts = np.asarray(pts, complex).ravel()
    n = A.shape[0]
    if n == 0:
        return np.full(pts.shape, complex(D))
    out = np.empty(pts.shape, complex)
    eye = np.eye(n)
    chunk = max(1, 200_000 // (n * n))
    for k in range(0, pts.size, chunk):
        p = pts[k:k + chunk]
        M = p[:, None, None] * eye - A
        try:
            x = np.linalg.solve(M, np.broadcast_to(B.astype(complex), (p.size, n, 1)))
            out[k:k + chunk] = (C @ x)[:, 0, 0] + D
        except np.linalg.LinAlgError:
            for j, pj in enumerate(p):
                try:
                    out[k + j] = (C @ np.linalg.solve(pj * eye - A, B))[0, 0] + D
                except np.linalg.LinAlgError:
                    out[k + j] = complex(math.inf, 0.0)
    return out


# -----------------------------------------------------------------------------------
# pencils
# -----------------------------------------------------------------------------------
def _finite_pencil_eigs(M: np.ndarray, N: np.ndarray) -> np.ndarray:
    if M.size == 0:
        return np.array([], complex)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        a, b = sla.eigvals(M, N, homogeneous_eigvals=True)
    scale = max(np.linalg.norm(M, 1), 1.0)
    fin = np.abs(b) * scale * 1e14 > np.abs(a)
    fin &= np.abs(b) > 0
    return a[fin] / b[fin]


def zeros(A: np.ndarray, B: np.ndarray, C: np.ndarray, D: float) -> np.ndarray:
    """Finite invariant zeros of a SISO realisation (Rosenbrock pencil)."""
    n = A.shape[0]
    M = np.block([[A, B], [C, np.array([[D]])]])
    N = sla.block_diag(np.eye(n), np.zeros((1, 1)))
    return _finite_pencil_eigs(M, N)


def _axis_values(vals: np.ndarray, tol: float) -> np.ndarray:
    vals = vals[np.isfinite(vals)]
    keep = np.abs(vals.real) <= tol * np.maximum(np.abs(vals), 1e-300)
    nu = np.abs(vals[keep].imag)
    return np.unique(nu[nu > 0])


def unit_level_frequencies(A: np.ndarray, B: np.ndarray, C: np.ndarray, D: float,
                           tol: float = _SEED_TOL) -> np.ndarray:
    """Candidate ``nu > 0`` with ``|G(j nu)| = 1`` (continuous realisation).

    Imaginary-axis zeros of ``Phi(s) = 1 - G(-s) G(s)``: ``G(-s)`` is ``(-A, B, -C, D)``,
    the series product ``G(-s)G(s)`` is ``([[A, 0], [B C, -A]], [B; B D], [D C, -C], D^2)``
    and ``Phi`` its negation plus one; zeros are the finite eigenvalues of the pencil.
    """
    n = A.shape[0]
    if n == 0:
        return np.array([])
    Ap = np.block([[A, np.zeros((n, n))], [B @ C, -A]])
    Bp = np.vstack([B, B * D])
    Cp = np.hstack([D * C, -C])
    M = np.block([[Ap, Bp], [-Cp, np.array([[1.0 - D * D]])]])
    N = sla.block_diag(np.eye(2 * n), np.zeros((1, 1)))
    return _axis_values(_finite_pencil_eigs(M, N), tol)


def real_axis_frequencies(A: np.ndarray, B: np.ndarray, C: np.ndarray,
                          tol: float = _SEED_TOL) -> np.ndarray:
    """Candidate ``nu > 0`` with ``Im G(j nu) = 0``: axis zeros of ``G(s) - G(-s)``.

    Realisation ``(blkdiag(A, -A), [B; B], [C, C], 0)``.
    """
    n = A.shape[0]
    if n == 0:
        return np.array([])
    Az = sla.block_diag(A, -A)
    M = np.block([[Az, np.vstack([B, B])], [np.hstack([C, C]), np.zeros((1, 1))]])
    N = sla.block_diag(np.eye(2 * n), np.zeros((1, 1)))
    return _axis_values(_finite_pencil_eigs(M, N), tol)


def cayley(A: np.ndarray, B: np.ndarray, C: np.ndarray, D: float,
           flip: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Continuous realisation ``Gc(s) = G(z)`` with ``z = (1+s)/(1-s)`` (``flip``: ``-(1+s)/(1-s)``).

    ``Ac = (A+I)^-1 (A-I)``, ``Bc = sqrt(2) (A+I)^-1 B``, ``Cc = sqrt(2) C (A+I)^-1``,
    ``Dc = D - C (A+I)^-1 B``. ``z = e^{j w dt}`` maps to ``s = j tan(w dt / 2)``; with
    ``flip`` the realisation ``(-A, B, -C, D)`` is mapped, so ``w dt = pi - 2 atan|nu|``.
    """
    if flip:
        A, C = -A, -C
    n = A.shape[0]
    M = np.linalg.inv(A + np.eye(n))
    return (M @ (A - np.eye(n)), math.sqrt(2.0) * M @ B, math.sqrt(2.0) * C @ M,
            float(D - (C @ M @ B)[0, 0]))


def _continuous_form(r: Realisation) -> tuple[tuple, object] | None:
    """Continuous realisation with the same boundary values, and the nu -> w map."""
    if not r.dt:
        return (r.A, r.B, r.C, r.D), (lambda nu: np.asarray(nu, float))
    n = r.n
    eig = np.linalg.eigvals(r.A) if n else np.array([])
    near_m1 = np.any(np.abs(eig + 1.0) < 1e-8) if n else False
    near_p1 = np.any(np.abs(eig - 1.0) < 1e-8) if n else False
    dt = r.dt
    if not near_m1:
        return cayley(r.A, r.B, r.C, r.D), (lambda nu: 2.0 * np.arctan(np.abs(nu)) / dt)
    if not near_p1:
        return (cayley(r.A, r.B, r.C, r.D, flip=True),
                (lambda nu: (math.pi - 2.0 * np.arctan(np.abs(nu))) / dt))
    return None  # poles at both z = 1 and z = -1: no real Cayley centre; grid only


# -----------------------------------------------------------------------------------
# poles / zeros used for range and refinement
# -----------------------------------------------------------------------------------
def _continuous_equivalent(vals: np.ndarray, dt: float | None) -> np.ndarray:
    vals = np.asarray(vals, complex)
    if not dt:
        return vals
    out = []
    for z in vals:
        if z == 0:
            continue  # deadbeat: no finite continuous equivalent, no resonance
        out.append(np.log(z) / dt)
    return np.array(out, complex)


def _rank_full(M: np.ndarray, n: int) -> bool:
    s = np.linalg.svd(M, compute_uv=False)
    return bool(s.size >= n and s[n - 1] > 1e-10 * max(s[0], 1.0))


def axis_pole_frequencies(r: Realisation) -> np.ndarray:
    """Frequencies (rad/s, ``>= 0``) of poles of ``L`` on the stability boundary.

    Eigenvalues of ``A`` on the imaginary axis (unit circle) that are both controllable and
    observable (PBH test), i.e. genuine poles of ``L``.
    """
    n = r.n
    if n == 0:
        return np.array([])
    out = []
    for lam in np.linalg.eigvals(r.A):
        if r.dt:
            on = abs(abs(lam) - 1.0) <= _AXIS_TOL
            w = abs(np.angle(lam)) / r.dt
        else:
            on = abs(lam.real) <= _AXIS_TOL * max(abs(lam), 1e-300) or abs(lam) <= 1e-14
            w = abs(lam.imag)
        if not on:
            continue
        M1 = np.vstack([lam * np.eye(n) - r.A, r.C])
        M2 = np.hstack([lam * np.eye(n) - r.A, r.B])
        if _rank_full(M1, n) and _rank_full(M2, n):
            out.append(w)
    return np.unique(np.array(out, float))


# -----------------------------------------------------------------------------------
# crossings
# -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class CrossingSet:
    """Located crossings (rad/s) and the frequency data used to find them."""

    gain: np.ndarray
    phase: np.ndarray
    omega_range: tuple[float, float]
    axis_poles: np.ndarray
    n_points: int


def gain_crossover_bound(r: Realisation) -> float:
    """Upper bound on continuous gain-crossover frequencies (rad/s); ``inf`` if ``|D| = 1``.

    ``|L(jw) - D| <= ||C|| ||B|| / (w - ||A||)`` for ``w > ||A||`` (2-norms), so ``|L| = 1``
    needs ``w <= ||A|| + ||B|| ||C|| / | 1 - |D| |``.
    """
    gap = abs(1.0 - abs(r.D))
    if r.n == 0:
        return 0.0
    if gap <= 1e-12:
        return math.inf
    return float(np.linalg.norm(r.A, 2) + np.linalg.norm(r.B) * np.linalg.norm(r.C) / gap)


def _seed_points(seeds: np.ndarray, lo: float, hi: float) -> list[np.ndarray]:
    pts = []
    for x in seeds:
        if not (np.isfinite(x) and x > 0):
            continue
        p = np.concatenate([[x], x * (1 - _SEED_OFFSETS), x * (1 + _SEED_OFFSETS)])
        pts.append(p[(p > 0) & (p < hi)])
    return pts


def frequency_grid(r: Realisation, n_grid: int = 20000) -> tuple[np.ndarray, np.ndarray,
                                                                  tuple[float, float]]:
    """Sorted grid (rad/s) for bracketing crossings, and the axis-pole frequencies."""
    n = r.n
    poles = np.linalg.eigvals(r.A) if n else np.array([], complex)
    zs = zeros(r.A, r.B, r.C, r.D) if n else np.array([], complex)
    pz = _continuous_equivalent(np.concatenate([poles, zs]), r.dt)
    pz = pz[np.isfinite(pz)]
    mags = np.abs(pz)
    mags = mags[mags > 1e-12 * max(mags.max(initial=0.0), 1.0)]
    if r.dt:
        hi = r.nyquist
        lo = 1e-6 * hi if mags.size == 0 else min(mags.min() / 100.0, 1e-3 * hi)
    else:
        bound = gain_crossover_bound(r)
        top = mags.max() * 100.0 if mags.size else 1e3
        hi = max(top, bound * 2.0) if math.isfinite(bound) else top * 10.0
        lo = mags.min() / 100.0 if mags.size else 1e-3
        lo = min(lo, hi * 1e-6)
    axis = axis_pole_frequencies(r)
    parts: list[np.ndarray] = [np.geomspace(lo, hi, n_grid)]
    # resonance refinement around lightly damped poles and zeros
    for lam in pz:
        wn = abs(lam)
        if wn == 0:
            continue
        beta, wd = abs(lam.real), abs(lam.imag)
        if beta >= 0.5 * wn or wd == 0:
            continue
        width = max(beta, 1e-12 * wn)
        f = np.concatenate([wd - width * _FAN, wd + width * _FAN])
        parts.append(f)
    # seeds: grid-free candidate crossings
    cf = _continuous_form(r)
    seeds = np.array([])
    if cf is not None:
        (Ac, Bc, Cc, Dc), to_w = cf
        with np.errstate(all="ignore"):
            nu = np.concatenate([unit_level_frequencies(Ac, Bc, Cc, Dc),
                                 real_axis_frequencies(Ac, Bc, Cc)])
        seeds = np.asarray(to_w(nu), float)
    parts += _seed_points(seeds, 0.0, hi if r.dt else math.inf)
    parts += _seed_points(axis, 0.0, hi if r.dt else math.inf)
    w = np.unique(np.concatenate(parts))
    upper = r.nyquist if r.dt else math.inf
    w = w[(w > 0) & np.isfinite(w) & (w < upper * (1 - 1e-12))]
    # never place a grid point exactly on an axis pole
    for wp in axis:
        w = w[np.abs(w - wp) > 1e-13 * max(wp, 1e-300)]
    return w, axis, (float(lo), float(hi))


def _brent(f, a: float, b: float) -> float:
    return float(sopt.brentq(f, a, b, xtol=1e-15 * max(abs(a), 1e-300), rtol=4 * _EPS,
                             maxiter=200))


def _dedupe(x: list[float], rel: float = 1e-10) -> np.ndarray:
    out: list[float] = []
    for v in sorted(x):
        if not out or abs(v - out[-1]) > rel * max(abs(v), 1e-300):
            out.append(v)
    return np.array(out, float)


def crossings(r: Realisation, n_grid: int = 20000) -> CrossingSet:
    """Gain crossings ``|L| = 1`` and negative-real-axis crossings of ``L`` (rad/s)."""
    w, axis, rng = frequency_grid(r, n_grid)
    with np.errstate(all="ignore"):
        Lw = r(w)
    blocked = np.zeros(max(w.size - 1, 0), bool)
    for wp in axis:
        k = np.searchsorted(w, wp)
        if 0 < k < w.size:
            blocked[k - 1] = True

    def mag1(x: float) -> float:
        return float(abs(r(x)[0]) - 1.0)

    def imag(x: float) -> float:
        return float(r(x)[0].imag)

    finite = np.isfinite(Lw)
    gc: list[float] = []
    g = np.abs(Lw) - 1.0
    idx = np.nonzero((np.sign(g[:-1]) * np.sign(g[1:]) < 0) & ~blocked
                     & finite[:-1] & finite[1:])[0]
    for i in idx:
        gc.append(_brent(mag1, w[i], w[i + 1]))
    gc += [float(x) for x in w[(g == 0) & finite]]
    pc: list[float] = []
    im = Lw.imag
    idx = np.nonzero((np.sign(im[:-1]) * np.sign(im[1:]) < 0) & ~blocked
                     & finite[:-1] & finite[1:])[0]
    for i in idx:
        x = _brent(imag, w[i], w[i + 1])
        v = r(x)[0]
        if np.isfinite(v) and v.real < 0 and abs(v.imag) <= 1e-6 * abs(v):
            pc.append(x)
    # endpoints: w = 0 and (discrete) the Nyquist frequency, where L is real
    ends = [0.0] + ([r.nyquist] if r.dt else [])
    pc = [x for x in pc if not any(abs(x - e) <= 1e-9 * max(e, 1e-300) for e in ends[1:])]
    for x in ends:
        if any(abs(x - wp) <= 1e-12 * max(wp, 1.0) for wp in axis):
            continue  # pole at the endpoint (integrator / Nyquist pole): excluded
        with np.errstate(all="ignore"):
            v = r(x)[0]
        if np.isfinite(v) and abs(v) < 1e12 and abs(v.imag) <= 1e-12 * max(abs(v), 1.0) \
                and v.real < 0:
            pc.append(x)
    return CrossingSet(_dedupe(gc), _dedupe(pc), rng, axis, int(w.size))


# -----------------------------------------------------------------------------------
# H-infinity norm
# -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class PeakGain:
    """``sup_w |G|``: ``value`` (attained lower bound), certified ``upper`` bound, ``omega``.

    ``upper`` is ``(1 + 2 rtol) value`` when the level-set iteration ended without boundary
    crossings, else the smallest of ``(1 + 1e-8, 1e-6, 1e-4) value`` at which a verified
    level-set test found none, else ``inf``.
    """

    value: float
    upper: float
    omega: float
    iterations: int


def hinf_norm(r: Realisation, rtol: float = 1e-10, max_iter: int = 60) -> PeakGain:
    """Peak gain ``sup_w |G(jw)|`` (``|G(e^{jw dt})|``) of a SISO system with no boundary poles.

    Bruinsma-Steinbuch level-set iteration (see module docstring). ``value`` is ``|G|`` at
    ``omega`` (a true value, hence a lower bound); ``upper`` is ``(1 + 2 rtol) value`` when the
    final level-set test found no boundary crossing, else ``inf`` (not certified).
    """
    if r.n and axis_pole_frequencies(r).size:
        raise ValueError("system has a pole on the stability boundary: peak gain is infinite")
    cf = _continuous_form(r)
    if cf is None:
        raise ValueError("system has poles at both z = 1 and z = -1")
    (A, B, C, D), to_w = cf

    def gabs(nu: np.ndarray) -> np.ndarray:
        return np.abs(evaluate(A, B, C, D, 1j * np.asarray(nu, float)))

    # initial lower bound: nu = 0, nu = inf, and the refinement grid of poles/zeros
    rc = Realisation(A, B, C, D, None)
    w0, _, _ = frequency_grid(rc, 2000)
    cand = np.concatenate([[0.0], w0])
    vals = gabs(cand)
    k = int(np.argmax(vals))
    best, best_nu = float(vals[k]), float(cand[k])
    if abs(D) > best:
        best, best_nu = abs(D), math.inf
    it = 0
    certified = False
    while it < max_iter and best > 0:
        it += 1
        gam = best * (1.0 + 2.0 * rtol)
        nus = unit_level_frequencies(A, B / math.sqrt(gam), C / math.sqrt(gam), D / gam,
                                     tol=1e-6)
        if nus.size == 0:
            certified = True
            break
        pts = np.concatenate([[0.0], np.sort(nus)])
        mids = np.concatenate([0.5 * (pts[:-1] + pts[1:]), nus])
        mv = gabs(mids)
        j = int(np.argmax(mv))
        if mv[j] <= best * (1.0 + rtol):
            break  # stagnation: remaining candidates are spurious or within rtol
        best, best_nu = float(mv[j]), float(mids[j])
    # polish the frequency of the peak (value can only increase)
    if math.isfinite(best_nu) and best_nu > 0:
        a, b = best_nu * (1 - 1e-3), best_nu * (1 + 1e-3)
        res = sopt.minimize_scalar(lambda x: -gabs(np.array([x]))[0], bounds=(a, b),
                                   method="bounded", options={"xatol": 1e-13 * b})
        if -res.fun > best:
            best, best_nu = float(-res.fun), float(res.x)
    omega = float(to_w(np.array([best_nu]))[0])  # nu = inf -> w = inf / Nyquist (or 0, flip)
    upper = best * (1.0 + 2.0 * rtol) if certified else math.inf
    if not certified:
        # Near the peak the level set is numerically degenerate (a pair of near-axis
        # eigenvalues whose real parts are O(sqrt(gap))). Certify at a wider level instead:
        # a candidate counts only if |G| there is within half the gap of the level (a genuine
        # crossing has |G| = level; a spurious near-peak eigenvalue has |G| ~ peak).
        for gap in (1e-8, 1e-6, 1e-4):
            lev = best * (1.0 + gap)
            nus = unit_level_frequencies(A, B / math.sqrt(lev), C / math.sqrt(lev), D / lev,
                                         tol=1e-6)
            if nus.size == 0 or np.all(gabs(nus) < lev * (1.0 - 0.5 * gap)):
                upper = lev
                break
    return PeakGain(best, upper, omega, it)
