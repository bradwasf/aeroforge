"""Frequency-domain numerics for SISO loops: crossover location and H-infinity peaks.

Used by :func:`aeroforge.control.lti.loop_margins` and friends. Two paths:

* **Exact path, loop order ``n <= EXACT_MAX_STATES`` (20).** The binary64 data (matrices, or
  transfer-function coefficients when a transfer function is handed in) are converted to an
  exact rational transfer function, and crossings, margins, closed-loop stability and peaks are
  computed in integer arithmetic (:mod:`aeroforge.control.exact`). Crossings come from real-root
  isolation of the gain and phase boundary polynomials, so none can be missed; margins carry
  enclosures; ``value <= peak <= upper`` is proven. Degenerate crossing sets (tangency, ``|L|``
  or ``Im L`` identically constant) are flagged ``crossing_unresolved``.
* **Floating-point path, ``n > 20``.** The grid / pencil / Brent search described below. Every
  result of this path carries the flag ``unverified`` (severity error, so ``status`` is
  ``unvalidated``): the evaluation-error model below is a first-order estimate, not a bound, so
  sign decisions based on it are not proven, and the peak's ``upper`` is a computed estimate.
* **Budget fallback, ``n <= 20``.** The exact work of one public call shares one wall-time
  budget (:mod:`aeroforge.control.exact`, "Budgets"). When it is exhausted, the call finishes
  on the floating-point path with the first-order error *estimate* below (no exact error
  evaluation), so its cost is bounded by that of the floating-point path; the results
  carry ``unverified`` with ``reason = "exact_budget"``. A failure of the floating-point path
  itself is returned as a flag (``float_failed``, ``peak_failed``), never raised from a
  valid loop.

Evaluation error (:func:`evaluate_with_error`)
----------------------------------------------
``G(p) = C (pI - A)^-1 B`` is computed by LU with partial pivoting. For ``n <= 20`` the returned
error is a proven bound: ``|G_float - G_exact|`` rounded up, with ``G_exact`` the exact rational
value of the same realisation at the same binary64 point. For ``n > 20``, and inside the
floating-point path of :func:`crossings` / :func:`hinf_norm` for any ``n``, it is the
first-order estimate

    err(p) = gamma (|y|' (|A| + |p| I) |x| + |y|' |B| + |C| |x|)
             + 4 [max((|y| + 2^-1074)' |r|, |C| |M^-1 r|) + 2^-1074 ||C||_1]
             + 2 u |G| + 2^-1074,
    r = B - M x,  gamma = 4 (3n + 4) u,  u = 2^-53,

with ``x = M^-1 B`` and ``y' = C M^-1`` (an adjoint solve). The first term is from LU
backward stability (Higham 2002, Thm 9.4 [HIGHAM2002]) and first-order componentwise
perturbation theory; it also covers the rounding of the residual. The bracket (#121, PR #123
review) rests on the identity ``C x - C x_exact = -y*' r = -C (M^-1 r)``, exact for the exact
adjoint ``y*`` and the exact ``M^-1``. It is estimated twice: with the computed adjoint, and
with one more solve for ``M^-1 r`` (a refinement step used only for the estimate). The
``2^-1074`` parts cover adjoint and solution components below the binary64 range
(:func:`_solve_error` has the derivation and what is not covered). The last two terms cover
the rounding of the value to binary64.

It is **not** a bound. Without the bracket, actual/estimate reached 26.7 on
companion forms and 1.1e14 on an all-pass. #121 found misses on 133 of 2300 extreme
realisations, and the first version of the bracket still missed on 8 of about 7100 points in
the PR #123 review corpus. Measured with the bracket: 0 misses in four seeded corpora
(18 881 evaluated points). Remaining limit: the solution, the adjoint and the correction
solve have a componentwise backward error of at most ``_CW_FACTOR n u`` where the check of
:func:`_csolve` applies (#124: ``n <= _CW_EXACT_MAX_N``, within the exact budget), so their
error is as small as the componentwise condition of ``M`` allows. A point where ``M`` is ill
conditioned componentwise, or beyond those limits, can still be missed, and ``G`` itself can
be wrong there.

Floating-point crossover search (:func:`crossings`, ``n > 20``)
---------------------------------------------------------------
1. **Realisation.** ``(A, B, C, D)`` is diagonally balanced by powers of two
   (``scipy.linalg.matrix_balance``, exact in floating point).
2. **Gain function.** ``f = |L|^2 - 1`` is evaluated as ``(D - 1)(D + 1) + 2 D Re G + |G|^2``
   with ``G = L - D``, with error estimate ``2 (|D| + |G|) err + err^2`` plus the rounding of
   the three terms.
3. **Range.** For a continuous loop, ``|L(jw) - D| <= ||C|| ||B|| / (w - ||A||)`` for
   ``w > ||A||`` (Neumann series of the resolvent), so no gain crossover lies above
   ``w_max = ||A|| + ||B|| ||C|| / | 1 - |D| |`` when ``|D| != 1``; for ``|D| = 1`` exactly a
   second-order bound is used (:func:`gain_crossover_bound`). For discrete loops the grid ends
   at the Nyquist frequency, evaluated at exactly ``z = -1``. ``w = 0`` is evaluated exactly
   too, unless ``L`` has a pole there.
4. **Seeds.** Imaginary-axis zeros of ``1 - L(-s)L(s)`` and of ``L(s) - L(-s)`` from Rosenbrock
   pencils (the SISO case of the Hamiltonian test of Boyd, Balakrishnan & Kabamba (1989) for the
   first; a direct construction for the second), Cayley-mapped for discrete loops. Each seed
   adds grid points at relative offsets ``1e-2 ... 1e-10``. A discrete loop with poles at both
   ``z = 1`` and ``z = -1`` has no Cayley centre and gets no seeds (exact path only
   below 21 states).
5. **Resonance refinement** around every lightly damped (``zeta < 0.5``) pole and zero.
6. **Bracketing.** A grid point's sign is *resolved* when ``|f| > err_f`` (``|Im L| > err``
   for phase), relative to the error *estimate*. Consecutive resolved points of opposite sign
   bracket an odd number of crossings; one is reported, polished with Brent's method (if Brent
   does not converge, bisection on the binary64 grid, at most 64 halvings). A loop of
   order ``n`` has at most ``n`` gain and ``n`` phase crossings in ``w > 0`` (the boundary
   polynomials have degree ``n`` in ``x = w^2``); brackets beyond ``2n + 8`` of a kind are
   evaluation noise and are flagged ``crossing_unresolved`` instead of polished, which bounds
   the cost of the search. Brackets
   wider than ``CROSSING_RTOL`` or with a margin spread above the tolerances below are flagged
   ``crossing_ill_conditioned``; equal-sign flanks with unresolved points of both computed signs
   between them are flagged ``crossing_unresolved`` and nothing is reported there.
7. **Phase crossings** need ``Re L < -err`` at the root; an undecidable side is flagged
   ``crossing_unresolved`` (endpoints ``w = 0`` and Nyquist included), except within
   ``1e-6`` of a boundary zero of ``L``. A continuous loop with ``D < 0`` has a phase
   crossing at ``w = inf`` (``L(inf) = D``, GM ``-1/D``).
8. **Poles on the stability boundary** (``|Re lambda| <= 1e-10 |lambda|`` or ``||z| - 1| <=
   1e-10``, eigenvalue or cluster mean, PBH-minimal) are excluded (Nyquist indentation).

H-infinity norm (:func:`hinf_norm`)
-----------------------------------
``n <= 20``: exact level-set iteration (:func:`aeroforge.control.exact.exact_peak`);
``value`` and ``upper`` are proven bounds. ``n > 20``: the floating-point level-set iteration in
the style of Bruinsma & Steinbuch (1990) [BRUINSMA-STEINBUCH1990] with pencil eigenvalues (the
test of [BBK1989]); ``value`` is ``|G|`` at the reported frequency minus its error estimate and
``upper`` the level at which the floating-point pencil shows no imaginary-axis eigenvalue (tol
``1e-6``), plus the estimate. Neither is proven, and a sharp resonance missed by the pencil and
the initial grid makes ``value`` far too low, which is why this path is flagged.

References: [BBK1989], [BRUINSMA-STEINBUCH1990], [HIGHAM2002] in SOURCES.md; the exact path's
references are listed in :mod:`aeroforge.control.exact`.
"""

from __future__ import annotations

import contextvars
import itertools
import math
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import numpy as np
import scipy.linalg as sla
import scipy.optimize as sopt

from aeroforge.control import exact as ex

_EPS = np.finfo(float).eps
_U = _EPS / 2.0  # unit roundoff of binary64
# Seed acceptance: |Re lambda| <= _SEED_TOL |lambda| (generous: seeds only add grid points).
_SEED_TOL = 1e-3
# Imaginary-axis pole test: |Re lambda| <= _AXIS_TOL |lambda| (continuous) or
# ||z| - 1| <= _AXIS_TOL (discrete).
_AXIS_TOL = 1e-10
# Relative offsets of the grid points added around every seed and axis pole.
_SEED_OFFSETS = 10.0 ** -np.arange(2.0, 10.5, 0.5)
# Resonance refinement: offsets in units of the pole/zero's |Re lambda|.
_FAN = np.concatenate([[0.0], np.geomspace(1e-2, 1e4, 121)])
# Relative offsets probed around a polished crossing to find its resolved bracket.
_PROBE = 10.0 ** -np.arange(15.0, -0.25, -0.5)
#: Safety factor on the first-order rounding-error model of :func:`evaluate_with_error`.
ERR_SAFETY = 4.0
#: A crossing is flagged when its resolved bracket is wider than this (relative), or when
#: the margin it defines changes across the bracket by more than the next two tolerances.
CROSSING_RTOL = 1e-6
CROSSING_PM_TOL_DEG = 1e-4
CROSSING_GM_RTOL = 1e-6
#: Largest loop order handled by the exact path.
EXACT_MAX_STATES = ex.EXACT_MAX_STATES


class NumericalConditioningWarning(UserWarning):
    """A frequency-domain result is limited by the conditioning of the evaluation of ``L``."""


@dataclass(frozen=True)
class Realisation:
    """Balanced SISO realisation ``(A, B, C, D)`` with sample time ``dt`` (``None`` = continuous).

    ``B`` is ``(n, 1)``, ``C`` is ``(1, n)``, ``D`` a float. Frequencies are rad/s.
    ``tf`` is the exact rational transfer function this realisation stands for. By default
    (``None``) it is formed from the realisation's own binary64 matrices on first use, for
    ``n <= EXACT_MAX_STATES``. A realisation formed in floating point from another one (the
    sensitivity ``1/(1 + L)``, or a realisation of a transfer function) passes the exact
    transfer function of the original, so exact results refer to the data handed in.

    A transfer function whose binary64 coefficients are finite but whose floating-point
    realisation overflows (``1e300/(1e-300 s + 1)``) keeps its exact ``tf``; its matrices are
    then not finite (``finite`` is false) and only the exact path can use it -- the
    floating-point path reports ``float_failed`` / ``peak_failed``. ``tf_stop`` is the
    reason the exact transfer function could not be formed within the budget (then
    :meth:`rational` raises :class:`aeroforge.control.exact.ExactBudgetExceeded`).
    """

    A: np.ndarray
    B: np.ndarray
    C: np.ndarray
    D: float
    dt: float | None
    tf: ex.RationalLoop | None = field(default=None, compare=False, repr=False)
    tf_stop: str | None = field(default=None, compare=False, repr=False)

    @property
    def n(self) -> int:
        return int(self.A.shape[0])

    @property
    def finite(self) -> bool:
        """All matrix entries are finite (the floating-point path can use the realisation)."""
        return bool(np.all(np.isfinite(self.A)) and np.all(np.isfinite(self.B))
                    and np.all(np.isfinite(self.C)) and math.isfinite(self.D))

    @property
    def exact_capable(self) -> bool:
        """The exact path applies (an exact ``tf``, or at most ``EXACT_MAX_STATES`` states)."""
        return self.tf is not None or self.n <= EXACT_MAX_STATES

    def require_finite(self) -> None:
        """Raise ``ValueError`` if the floating-point realisation is not finite."""
        if not self.finite:
            raise ValueError("the floating-point realisation of this transfer function "
                             "overflows; only the exact path can evaluate it")

    @property
    def nyquist(self) -> float:
        return math.pi / self.dt if self.dt else math.inf

    def points(self, w: np.ndarray) -> np.ndarray:
        """Boundary points ``jw`` or ``e^{jw dt}``; the Nyquist frequency maps to exactly -1."""
        w = np.asarray(w, float)
        if not self.dt:
            return 1j * w
        z = np.exp(1j * w * self.dt)
        return np.where(w == self.nyquist, -1.0 + 0.0j, z)

    def __call__(self, w: np.ndarray | float) -> np.ndarray:
        """``L`` at frequencies ``w`` (rad/s). A point exactly on a pole gives ``inf``."""
        return evaluate(self.A, self.B, self.C, self.D, self.points(np.atleast_1d(w)))

    def with_error(self, w: np.ndarray | float) -> tuple[np.ndarray, np.ndarray]:
        """``(G, err)``: ``G = L - D`` at the binary64 points ``points(w)`` and its error there
        (a proven bound for ``n <= 20``, an estimate above). For a discrete loop the point is
        the rounded ``e^{j w dt}``; its distance to the unit circle is not part of ``err``."""
        return evaluate_with_error(self.A, self.B, self.C, self.points(np.atleast_1d(w)))

    def rational(self) -> ex.RationalLoop | None:
        """Exact transfer function (``None`` above ``EXACT_MAX_STATES`` states).

        Forming it counts against the current budget (:func:`aeroforge.control.exact.budget`);
        raises :class:`aeroforge.control.exact.ExactBudgetExceeded` when that runs out.
        """
        if self.tf is not None:
            return self.tf
        if self.tf_stop is not None:
            raise ex.ExactBudgetExceeded(self.tf_stop)
        if self.n > EXACT_MAX_STATES:
            return None
        cached = getattr(self, "_rational", None)
        if cached is None:
            key = (self.A.shape, self.A.tobytes(), self.B.tobytes(), self.C.tobytes(),
                   float(self.D), self.dt)
            cached = _SS_CACHE.get(key)
            if cached is None:
                if len(_SS_CACHE) > 64:
                    _SS_CACHE.clear()
                cached = _SS_CACHE[key] = ex.RationalLoop.from_ss(self.A, self.B, self.C,
                                                                  self.D, self.dt)
            object.__setattr__(self, "_rational", cached)
        return cached

    def exact_value(self, re: Fraction, im: Fraction) -> tuple[Fraction, Fraction]:
        """Transfer function at ``re + j im`` in exact rational arithmetic."""
        lp = self.rational()
        if lp is not None:
            return lp.value(re, im)
        return exact_evaluate(self.A, self.B, self.C, self.D, re, im)


#: Exact transfer functions of recently seen realisations (the data bytes are the key; a
#: ``RationalLoop`` is immutable apart from its result cache).
_SS_CACHE: dict[tuple[Any, ...], ex.RationalLoop] = {}


def realisation(sys: object) -> Realisation:
    """Balanced realisation of a SISO python-control LTI object (or ``(A, B, C, D, dt)``)."""
    tf: ex.RationalLoop | None = None
    stop: str | None = None
    if isinstance(sys, tuple):
        A, B, C, D, dt = sys
    else:
        import control as ct

        if sys.ninputs != 1 or sys.noutputs != 1:
            raise ValueError("SISO system required")
        dt = None if sys.dt in (0, None) or sys.dt is True else float(sys.dt)
        if isinstance(sys, ct.TransferFunction):
            # exact path: the coefficients as given, not a floating-point realisation of them
            num, den = np.ravel(sys.num[0][0]), np.ravel(sys.den[0][0])
            if np.all(np.isfinite(num)) and np.all(np.isfinite(den)):
                nz = np.nonzero(den)[0]
                if nz.size and den.size - 1 - nz[0] <= EXACT_MAX_STATES:
                    try:  # the gcd counts against the caller's budget
                        tf = ex.RationalLoop.from_tf(num, den, dt)
                    except ex.ExactBudgetExceeded as exc:
                        stop = exc.reason
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # overflow: checked below
            ss = ct.ss(sys)
        A, B, C, D = ss.A, ss.B, ss.C, ss.D
    A = np.atleast_2d(np.asarray(A, float)) if np.size(A) else np.zeros((0, 0))
    n = A.shape[0]
    B = np.asarray(B, float).reshape(n, 1)
    C = np.asarray(C, float).reshape(1, n)
    d = float(np.asarray(D, float).ravel()[0])
    finite = all(np.all(np.isfinite(M)) for M in (A, B, C)) and math.isfinite(d)
    if not finite:
        if tf is None and stop is None:
            raise ValueError("system matrices must be finite")
        # finite transfer-function coefficients whose float realisation overflows;
        # the exact path needs only the coefficients (Realisation docstring)
        return Realisation(A, B, C, d, dt, tf, stop)
    if n:
        A, B, C = _balance_exact(A, B, C)
    return Realisation(A, B, C, d, dt, tf, stop)


def _scaled_exactly(x: np.ndarray, y: np.ndarray) -> bool:
    """``y`` is ``x`` times powers of two with no rounding.

    A product by a power of two is exact unless it overflows or lands in the subnormal range
    (or flushes to zero); this checks, conservatively, that every nonzero entry stays finite
    and normal and that zeros stay zeros.
    """
    nz = x != 0
    ay = np.abs(y)
    return bool(np.all(np.isfinite(y)) and np.all((ay >= _TINY) == nz) and np.all(y[~nz] == 0))


_TINY = np.finfo(float).tiny


def _balance_exact(A: np.ndarray, B: np.ndarray, C: np.ndarray
                   ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Diagonal power-of-two balancing (``scipy.linalg.matrix_balance``) only if it is exact.

    A similarity by a diagonal of powers of two leaves the transfer function unchanged exactly
    as long as no entry overflows or underflows. When one would, the data are kept unbalanced,
    so the exact transfer function and the floating-point evaluation both refer to the data
    handed in.
    """
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        _, sc = sla.matrix_balance(A, permute=False, separate=True)
        s = np.asarray(sc[0], float)
        A1 = A * (1.0 / s)[:, None]
        A2 = A1 * s[None, :]
        B2 = B / s[:, None]
        C2 = C * s[None, :]
    ok = (np.all(np.isfinite(s)) and np.all(s > 0) and np.all(np.frexp(s)[0] == 0.5)
          and _scaled_exactly(A, A1) and _scaled_exactly(A1, A2)
          and _scaled_exactly(B, B2) and _scaled_exactly(C, C2))
    return (A2, B2, C2) if ok else (A, B, C)


#: Binary exponent beyond which a pencil entry is rescaled before the complex LU solve.
#: LAPACK's complex division (Accelerate, reference ``zladiv``-free paths) forms ``|z|^2``,
#: which overflows for ``|z| > 2^511.5`` and loses precision below ``|z| ~ 2^-511``; 480 leaves
#: room for pivot growth.
_SOLVE_SAFE_EXP = 480

#: A solution of the unscaled LU is kept when its row-scaled backward error is at most
#: ``_RESID_FACTOR * n * u`` (issue #121; see :func:`_unscaled_accepted`).
_RESID_FACTOR = 32

_NO_EXP = -(1 << 30)  # stands for the exponent of 0 in max reductions
_EXP_CLIP = 4000  # shifts beyond this send every binary64 value to 0 or inf


def _shift(z: np.ndarray, k: np.ndarray) -> np.ndarray:
    """``z * 2^k`` for complex ``z``, each part by an exact ``ldexp`` (rounded only if it
    leaves the normal range)."""
    k = np.clip(k, -_EXP_CLIP, _EXP_CLIP)
    out = np.empty(np.broadcast_shapes(np.shape(z), np.shape(k)), complex)
    out.real = np.ldexp(z.real, k)
    out.imag = np.ldexp(z.imag, k)
    return out


def _unscaled_accepted(M: np.ndarray, R: np.ndarray, X: np.ndarray,
                       mag: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Which columns of ``X = np.linalg.solve(M, R)`` are kept (``(k, m)`` bool; issue #121),
    and which of them pass the componentwise test of :func:`_componentwise_accepted`, decided
    from the same residual (``(k, m)`` bool; ``False`` also where it cannot be decided there,
    #124).

    The test is the normwise backward error in the units of the power-of-two equilibration
    ``M2 = Dr M Dc`` (row exponents ``er_i = max_j e_ij``, column exponents ``ec_j =
    max_i (e_ij - er_i)``; every row and column maximum of ``M2`` lies in ``[1/2, 1)``), with
    ``z = Dc^-1 X`` and ``r = Dr R``:

        eta = ||r - M2 z||_inf / (||M2||_inf ||z||_inf + ||r||_inf) <= _RESID_FACTOR n u.

    It is evaluated after a common power-of-two shift of ``r`` and ``z`` that brings their
    largest entry into ``[1/2, 1)``, so an entry dropped below ``2^-1074`` by that shift is
    negligible against the denominator (``>= 1/4``). The denominator is taken from below
    (``||M2||_inf`` by box row sums, ``||z||`` and ``||r||`` by the exponent of their largest
    entry), which only makes the test stricter, by at most a factor ``2 sqrt 2``. If ``eta <= theta`` then
    ``||Dc^-1 (X - x)|| <= 2 kappa eta / (1 - kappa eta) ||Dc^-1 x||`` with ``kappa`` the
    condition number of ``M2`` (Rigal & Gaches 1967), the accuracy the equilibrated solve
    attains. The unscaled LU misses it when an intermediate leaves the binary64 range: in
    ``bad_12_558`` the forward substitution forms ``-l21 y1`` of about ``2^-1100`` (0 in
    binary64), the only source of ``x_2``, which comes back 0 instead of about ``-4.5e-194``. It
    also misses it when the rows are badly scaled for partial pivoting. Columns of ``R`` with a
    NaN or inf, and systems whose ``M`` is not finite, keep the unscaled result (its NaN and
    inf semantics are main's); a non-finite ``X`` from finite data is not kept.

    The componentwise test uses the same shifted residual ``v`` row by row, against
    ``(|R| + |M| |x|)_i 2^-top`` formed in the same units. It is decided only where the
    shifted solution entries stay normal or zero and the denominator is at least
    ``2^-1000``, so that what underflowed in forming the row (below
    ``n 2^-1074``) is negligible against it; other columns are left to
    :func:`_componentwise_accepted`.
    """
    n = M.shape[-1]
    with np.errstate(all="ignore"):
        # mag has entries in [2^-481, 2^480) or 0 here (main's unscaled path), so the
        # products with rs and cs are exact
        er = np.frexp(mag.max(axis=2))[1]  # (k, n)
        rs = np.ldexp(1.0, -er)
        m1 = mag * rs[:, :, None]
        ec = np.frexp(m1.max(axis=1))[1]  # (k, n)
        # ||M2||_inf from below by box row sums (|v| >= |v|_box): a smaller denominator
        # only makes the test stricter
        norm2 = (m1 * np.ldexp(1.0, -ec)[:, None, :]).sum(axis=2).max(axis=1)
        fin = np.isfinite(R).all(axis=1) & np.isfinite(mag).all(axis=(1, 2))[:, None]  # (k, m)
        xfin = np.isfinite(X).all(axis=1)
        Xs = np.where(np.isfinite(X), X, 0.0)
        Rs = np.where(np.isfinite(R), R, 0.0)
        rmag = np.maximum(np.abs(Rs.real), np.abs(Rs.imag))
        xmag = np.maximum(np.abs(Xs.real), np.abs(Xs.imag))
        rex = np.where(rmag > 0, np.frexp(rmag)[1] - er[:, :, None], _NO_EXP)
        xe = np.frexp(xmag)[1]
        xex = np.where(xmag > 0, xe + ec[:, :, None], _NO_EXP)
        rtop, xtop = rex.max(axis=1), xex.max(axis=1)  # (k, m)
        top = np.maximum(rtop, xtop)
        top = np.where(top == _NO_EXP, 0, top)
        # denominator from below: |r_i|, |z_j| >= 2^(exponent - 1) after the shift
        scale = (norm2[:, None] * np.ldexp(1.0, np.maximum(xtop - top - 1, -_EXP_CLIP))
                 + np.ldexp(1.0, np.maximum(rtop - top - 1, -_EXP_CLIP)))
        top = top[:, None, :]
        # r - M2 z = Dr (R - M x) 2^-top. With |M2|, |r|, |z| <= 1 after the shift, every
        # term of R 2^-top - M (x 2^-top) is below 2^(er_i) <= 2^480 (no overflow), and
        # what underflows is below 2^-1074 2^-er_i <= 2^-594 of the denominator (>= 1/4)
        Rt, Xt = _shift(Rs, -top), _shift(Xs, -top)
        v = Rt - np.einsum("kij,kjm->kim", M, Xt)
        res = _shift(v, -er[:, :, None])
        small = np.abs(res).max(axis=1) <= _RESID_FACTOR * n * _U * scale
        den = _boxabs(Rt) + np.einsum("kij,kjm->kim", mag, _boxabs(Xt))
        num = _boxabs(v)
        # A large M_ij can amplify a term lost when shifting x_j before
        # multiplication. Defer such columns to the row-scaled check.
        safe_shift = (xmag == 0) | (xe - top >= -1021)
        cw = np.all(safe_shift & (den >= 2.0**-1000) & (num <= _CW_FACTOR * n * _U * den), axis=1)
    return ~fin | (xfin & small), fin & xfin & cw


def _csolve(M: np.ndarray, R: np.ndarray) -> np.ndarray:
    """``np.linalg.solve(M, R)`` (complex; batched ``(k, n, n)`` or single ``(n, n)``), robust
    to pencils scaled far from 1 and to right-hand sides and solutions that span the
    binary64 range (#85 F1, #121).

    **Unscaled path.** A matrix whose nonzero entries all have binary exponents within
    ``+-_SOLVE_SAFE_EXP`` is solved as is. A column of that solution is kept, bit-identical to
    a plain ``np.linalg.solve``, when its backward error in equilibrated units is at most
    ``_RESID_FACTOR n u`` (:func:`_unscaled_accepted`), or when its right-hand side or the
    matrix is not finite. Otherwise (#121) it is recomputed on the scaled path below. Example
    ``bad_12_558``: entry exponents ``[[57, -343], [-60, -457]]``, ``R = (1.03e-296, 0)``;
    the forward substitution underflowed and ``x_2`` came back 0 instead of about ``-4.5e-194``.
    A matrix that the unscaled LU finds exactly singular (a pivot lost to underflow) goes to
    the scaled path too, which raises only if it is singular there as well; a recomputed
    column whose scaled factorisation is exactly singular raises too (it is not kept
    silently).

    **Scaled path** (other matrices, and the columns not kept above). Rows and then columns
    are scaled by powers of two (``M2 = Dr M Dc``, row and column maxima in ``[1/2, 1)``; row
    exponents clipped to ``+-1020``) and ``x = Dc solve(M2, Dr R)``. ``M2`` is formed as
    ``(M Dr) Dc`` unless an entry of ``M Dr`` that matters would leave the normal range or a
    column exponent would exceed ``1020``; then it is formed by one exact ``ldexp`` per entry
    from the exponents (#121: before, a column could underflow to 0 and raise
    ``LinAlgError`` for a nonsingular ``M``). A right-hand-side column whose scaled entries
    ``Dr R`` are all normal and within ``2^+-_SOLVE_SAFE_EXP`` (some of them at least
    ``2^-_SOLVE_SAFE_EXP``), of a matrix whose ``M2`` is ``(M Dr) Dc``, is solved exactly that
    way, bit-identical to before #85 F1. Any other column is formed in exponent arithmetic and
    solved in passes (#85 F1): each pass shifts by the least ``2^-k`` that brings the largest
    remaining entry within ``2^+-_SOLVE_SAFE_EXP``, solves for the entries that stay normal
    after the shift, and the passes are summed (linearity), so a large right-hand side cannot
    overflow and a small entry beside it is not flushed to 0. Only unfinished columns are
    solved in a pass (#121), and a NaN entry is carried (#121: it used to be dropped). Example:
    ``M = 1e300 + j w`` used to give ``x = 0`` (the complex reciprocal of the pivot
    underflowed), so the peak gain of ``2/(1e-300 s + 1)`` was evaluated as 0 everywhere.

    Power-of-two scalings are exact unless an entry leaves the binary64 range, so the solution
    is that of the data handed in. Raises ``LinAlgError`` like ``np.linalg.solve``.

    Accuracy (#121) is normwise in the units of ``M2``: ``||Dc^-1 (x^ - x)||_inf`` is at most
    ``128 n u kappa(M2) ||Dc^-1 x||_inf``, plus ``4 * 2^-1074`` per component for subnormal
    results. This holds by proof for accepted unscaled columns and was measured for the
    scaled path (0 failures in 1920 well-conditioned extreme systems, worst 0.13 of the
    bound).

    **Componentwise check** (#124). Normwise accuracy in those units can leave a component
    whose column of ``M2`` is small relative to the others wrong in absolute terms, also for
    ordinary data: partial pivoting on ``[[0.0625, 0], [-0.0911, 2.125]]`` with ``b = (-1.197,
    -3.39e17)`` gave ``x_1 = -301.2`` for an exact ``-19.16``. So every column with finite data
    is then checked for a componentwise (Oettli-Prager) backward error of at most ``_CW_FACTOR
    n u`` (:func:`_componentwise_accepted`; for an unscaled column the check is decided from
    the residual already formed by :func:`_unscaled_accepted` where it can be). A column that
    passes is unchanged, so columns of main that pass both tests keep its bits. A column that
    fails is re-solved in units scaled by its current solution (:func:`_solution_scaled_solve`,
    up to ``_CW_REFINE_STEPS`` times, kept where the backward error drops), and if it still
    fails, replaced by the exact solution of the binary64 data, each part correctly rounded
    (:func:`_exact_column`), for ``n <= _CW_EXACT_MAX_N`` and within ``_CW_EXACT_SECONDS`` per
    call (or the active exact budget). Otherwise, or for an exactly singular ``M``, the best
    floating-point column is kept. The rounded exact solution can itself fail the check when
    the solution leaves the binary64 range (overflow, or components below the normal range).
    A matrix whose scaled factorisation loses a pivot (``LinAlgError`` there, e.g. from
    LAPACK's complex division of a pivot formed in the elimination whose ``|z|^2``
    underflows) is solved exactly too, and raises only if it is exactly singular, beyond those
    limits, or its data are not finite.
    """
    M = np.asarray(M, complex)
    single = M.ndim == 2
    if single:
        M = M[None]
        R = np.asarray(R, complex)[None]
    R = np.broadcast_to(np.asarray(R, complex), (M.shape[0], *np.shape(R)[1:]))
    if M.shape[-1] == 0:
        out = np.linalg.solve(M, R)
        return out[0] if single else out
    with np.errstate(all="ignore"):
        mag = np.maximum(np.abs(M.real), np.abs(M.imag))
        nz = mag > 0
        e = np.frexp(np.where(nz, mag, 1.0))[1]
    bad = np.any(nz & (np.abs(e) > _SOLVE_SAFE_EXP), axis=(1, 2))
    ok = ~bad
    redo = np.zeros((M.shape[0], R.shape[2]), bool)  # (batch, column) pairs to recompute
    sing = np.zeros(M.shape[0], bool)  # exactly singular in the unscaled LU
    cw_ok = np.zeros(redo.shape, bool)  # columns known to pass the componentwise test
    if not bad.any():
        out, sing = _unscaled_solve(M, R)
        acc, cw_ok = _unscaled_accepted(M, R, out, mag)
        redo = ~acc | sing[:, None]
    else:
        out = np.empty(R.shape, complex)
        if ok.any():
            out[ok], sing[ok] = xo, so = _unscaled_solve(M[ok], R[ok])
            acc, cw_ok[ok] = _unscaled_accepted(M[ok], R[ok], xo, mag[ok])
            redo[ok] = ~acc | so[:, None]
    cw_ok &= ~redo
    pairs = redo | bad[:, None]
    if not pairs.any():
        _componentwise_fix(M, R, out, mag, ok, cw_ok)
        return out[0] if single else out
    items = pairs.any(axis=1)
    # A matrix that the scaled path finds exactly singular raises LinAlgError like
    # np.linalg.solve, even if the unscaled LU did not (its column failed the residual test,
    # so it is not kept); callers report a pole, as for any singular matrix.
    try:
        xs = _scaled_solve(M[items], R[items], mag[items], e[items], nz[items], pairs[items])
    except np.linalg.LinAlgError:
        xs = _scaled_or_exact(M[items], R[items], mag[items], e[items], nz[items],
                              pairs[items])
    out[items] = np.where(pairs[items][:, None, :], xs, out[items])
    _componentwise_fix(M, R, out, mag, ok, cw_ok)
    return out[0] if single else out


#: A column of :func:`_csolve` is kept when its componentwise backward error is at most
#: ``_CW_FACTOR n u`` (:func:`_componentwise_accepted`, #124); otherwise it is solved exactly.
_CW_FACTOR = 32

#: Largest order solved exactly for a column that fails the componentwise test (#124). The
#: exact solve costs ``O(n^3)`` operations on integers of up to ``n`` times about 2100 bits.
_CW_EXACT_MAX_N = 64

#: Solution-scaled re-solves of a column that fails the componentwise test (#124).
_CW_REFINE_STEPS = 2

#: Wall-time budget (s) of the exact solves of one :func:`_csolve` call when no exact budget
#: is active (:func:`aeroforge.control.exact.budget`); within one, the outer budget applies.
_CW_EXACT_SECONDS = 1.0


#: Exponent range of ``x`` and ``b`` on the direct path of :func:`_componentwise_accepted`
#: (with ``M`` within ``2^+-_SOLVE_SAFE_EXP``, every term lies within ``2^+-781``).
_CW_DIRECT_EXP = 300


def _boxabs(v: np.ndarray) -> np.ndarray:
    return np.maximum(np.abs(v.real), np.abs(v.imag))


def _box_exp(v: np.ndarray) -> np.ndarray:
    """Binary exponent of ``|v|_box`` (``2^(e-1) <= |v|_box < 2^e``); ``_NO_EXP`` for 0."""
    m = np.maximum(np.abs(v.real), np.abs(v.imag))
    return np.where(m > 0, np.frexp(np.where(m > 0, m, 1.0))[1], _NO_EXP)


def _componentwise_accepted(M: np.ndarray, R: np.ndarray, X: np.ndarray,
                            mag: np.ndarray, m_ok: np.ndarray) -> np.ndarray:
    """Which columns of ``X`` pass the componentwise test of :func:`_cw_omega` (``(k, m)``
    bool; #124)."""
    return _cw_omega(M, R, X, mag, m_ok) <= _CW_FACTOR * M.shape[-1] * _U


def _cw_omega(M: np.ndarray, R: np.ndarray, X: np.ndarray, mag: np.ndarray,
              m_ok: np.ndarray) -> np.ndarray:
    """Componentwise backward error of the columns of ``X`` (``M X ~ R``, batched ``(k, n,
    n)``, ``(k, n, m)``; ``mag = |M|_box``; ``m_ok``: the nonzero entries of ``M`` lie within
    ``2^+-_SOLVE_SAFE_EXP``; #124): ``(k, m)``, ``inf`` where ``b``, ``M`` or ``x`` is not
    finite.

    The Oettli-Prager backward error, with box moduli, is ``omega = max_i |r_i| / (|M| |x| +
    |b|)_i`` with ``r = b - M x`` (``0/0 = 0``): the smallest ``w`` such that ``x`` solves
    ``(M + dM) x = b + db`` with ``|dM| <= w |M|``, ``|db| <= w |b|`` (to a factor of at most 2
    from the box moduli). Then ``|x_i - x*_i| <= omega (|M^-1| (|M| |x| + |b|))_i`` to first
    order, i.e. the solution is as accurate componentwise as the data allow. No absolute
    allowance is made for components below the normal range (a per-row allowance can hide an
    error in another component of the row), so the correctly rounded exact solution of a
    system whose solution leaves the binary64 range can fail the test; :func:`_csolve` keeps
    that rounded solution.

    When ``m_ok`` and every nonzero ``|x_j|``, ``|b_i|`` lies within ``2^+-_CW_DIRECT_EXP``,
    every term lies within ``2^+-781`` and the residual is formed directly. Otherwise each row is
    formed after an exact power-of-two shift by its largest term (``|M_ij x_j|`` or
    ``|b_i|``), so no term that matters over- or underflows: what underflows is below
    ``2^-1074`` of a denominator of at least ``1/8``. The rounding of the computed ratio is at
    most about ``2 (n + 3) u``, well inside the threshold ``_CW_FACTOR n u``.
    """
    k, _, m = X.shape
    omega = np.full((k, m), np.inf)
    hi, lo = 2.0**_CW_DIRECT_EXP, 2.0**-_CW_DIRECT_EXP
    with np.errstate(all="ignore"):
        xm, rm = _boxabs(X), _boxabs(R)
        fin = (np.isfinite(rm).all(axis=1) & np.isfinite(xm).all(axis=1)
               & np.isfinite(mag).all(axis=(1, 2))[:, None])

        def in_range(v: np.ndarray, axes: tuple[int, ...]) -> np.ndarray:
            return np.all((v == 0) | ((v >= lo) & (v <= hi)), axis=axes)

        def ratio(num: np.ndarray, den: np.ndarray) -> np.ndarray:
            q = np.where(num == 0, 0.0, num / np.where(den > 0, den, 1.0))
            return np.where((num > 0) & ~(den > 0), np.inf, q).max(axis=1)

        direct = m_ok & in_range(xm, (1, 2)) & in_range(rm, (1, 2))
        if direct.any():
            Md, Xd, Rd = M[direct], X[direct], R[direct]
            omega[direct] = ratio(_boxabs(Rd - Md @ Xd), rm[direct] + mag[direct] @ xm[direct])
        sel = ~direct & fin.any(axis=1)
        if sel.any():
            Xs = np.where(np.isfinite(X[sel]), X[sel], 0.0)
            Rs = np.where(np.isfinite(R[sel]), R[sel], 0.0)
            Ms = np.where(np.isfinite(M[sel]), M[sel], 0.0)
            ex = _box_exp(Xs)  # (k', n, m)
            em = _box_exp(Ms)  # (k', n, n)
            eb = _box_exp(Rs)  # (k', n, m)
            pe = em[:, :, :, None] + ex[:, None, :, :]  # (k', i, j, m)
            pe = np.where((em[:, :, :, None] > _NO_EXP) & (ex[:, None, :, :] > _NO_EXP), pe,
                          2 * _NO_EXP)
            P = np.maximum(pe.max(axis=2), eb)  # (k', n, m)
            P = np.where(P <= _NO_EXP, 0, P)
            exs = np.where(ex > _NO_EXP, ex, 0)
            xn = _shift(Xs, -exs)  # |xn|_box in [1/2, 1) or 0
            scaled = _shift(Ms[:, :, :, None], exs[:, None, :, :] - P[:, :, None, :])
            scaled = np.where(pe > _NO_EXP, scaled, 0.0)  # no inf * 0
            T = scaled * xn[:, None, :, :]  # M_ij x_j 2^-P_i
            den = (_boxabs(scaled) * _boxabs(xn)[:, None, :, :]).sum(axis=2)
            bs = _shift(Rs, -P)
            omega[sel] = ratio(_boxabs(bs - T.sum(axis=2)), _boxabs(bs) + den)
    return np.where(fin, omega, np.inf)


def _exact_column(M: np.ndarray, b: np.ndarray) -> np.ndarray | None:
    """The exact solution of ``M x = b`` (one ``(n, n)`` system, binary64 data), each part
    correctly rounded to binary64; ``None`` if ``M`` is exactly singular.

    Each row of ``[M | b]`` is scaled by a power of two to Gaussian integers (exact; row
    scaling does not change ``x``), then reduced by fraction-free Gauss-Jordan elimination
    (Bareiss 1968 [BAREISS1968]: every division is exact in the Gaussian integers), so
    ``x_i = a_i / d`` with ``d = det``. Ticks the exact budget
    (:func:`aeroforge.control.exact.budget`) once per pivot.
    """
    n = M.shape[0]
    rows: list[list[tuple[int, int]]] = []
    for i in range(n):
        parts = [(float(v.real), float(v.imag)) for v in (*M[i], b[i])]
        ratios = [(t.as_integer_ratio(), s.as_integer_ratio()) for t, s in parts]
        sh = max(max(a[1], c[1]).bit_length() for a, c in ratios) - 1  # dens are 2^k
        rows.append([(a[0] << (sh - a[1].bit_length() + 1), c[0] << (sh - c[1].bit_length() + 1))
                     for a, c in ratios])
    prev = (1, 0)
    for k in range(n):
        ex._tick()
        piv = min((i for i in range(k, n) if rows[i][k] != (0, 0)),
                  key=lambda i: max(abs(rows[i][k][0]), abs(rows[i][k][1])).bit_length(),
                  default=None)
        if piv is None:
            return None
        rows[k], rows[piv] = rows[piv], rows[k]
        pr, pi = rows[k][k]
        qr, qi = prev
        nq = qr * qr + qi * qi
        for i in range(n):
            if i == k:
                continue
            ar, ai = rows[i][k]
            new = []
            for j in range(n + 1):
                if j == k:
                    new.append((0, 0))
                    continue
                cr, ci = rows[i][j]
                dr, di = rows[k][j]
                # (p c - a d) / prev, exact in Z[i]
                tr = pr * cr - pi * ci - (ar * dr - ai * di)
                ti = pr * ci + pi * cr - (ar * di + ai * dr)
                sr, rr = divmod(tr * qr + ti * qi, nq)
                si, ri = divmod(ti * qr - tr * qi, nq)
                if rr or ri:  # pragma: no cover - Bareiss divisions are exact
                    raise ArithmeticError("inexact Bareiss division")
                new.append((sr, si))
            rows[i] = new
        rows[k] = [(0, 0) if j < k else v for j, v in enumerate(rows[k])]
        prev = (pr, pi)
    out = np.empty(n, complex)
    for i in range(n):
        ar, ai = rows[i][n]
        dr, di = rows[i][i]
        nd = dr * dr + di * di
        parts = []
        for num in (ar * dr + ai * di, ai * dr - ar * di):
            try:
                parts.append(num / nd)  # int / int: correctly rounded
            except OverflowError:
                parts.append(math.inf if num > 0 else -math.inf)
        out[i] = complex(parts[0], parts[1])
    return out


def _solution_scaled_solve(M: np.ndarray, b: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Re-solve ``M x = b`` (``(p, n, n)``, ``(p, n)``) in units scaled by the current
    solution estimate ``x`` (``(p, n)``; #124): ``A = Dr M Dx``, ``Dr_i = 2^-P_i`` with ``P_i``
    the exponent of the largest of ``|M_ij| Dx_j`` and ``|b_i|``, ``x = Dx solve(A, Dr b)``.
    ``Dx_j = 2^e(x_j)``; a zero or non-finite ``x_j`` gets the largest scale at which none of
    its terms ``|M_ij| Dx_j`` exceeds the largest term of row ``i`` from the other components
    and ``b`` (a larger ``|x_j|`` would dominate some row).

    All scalings are exact powers of two; every entry of ``A`` and ``Dr b`` is at most 1 in box
    modulus, and each row has one of at least 1/2 (an entry that underflows is below
    ``2^-1074`` of that row's largest term). Partial pivoting is normwise backward stable in
    these units, ``||Dr (b - M x)||_inf <= c u ||A||_inf ||Dx^-1 x||_inf`` (up to pivot
    growth; Higham 2002 Thm 9.4 [HIGHAM2002]). When ``Dx`` matches ``|x|`` to within a few
    powers of two, ``||A||_inf ||Dx^-1 x||_inf`` is within a modest factor of every row's
    ``(|A| |Dx^-1 x| + |Dr b|)_i >= 1/2``, so the bound is componentwise. A component that came
    back far too large sets a scale at which its true value is lost, so the result is not
    always better; the caller checks it (:func:`_cw_omega`) and keeps it only where it
    improves. A system whose ``A`` is exactly singular gets NaN."""
    with np.errstate(all="ignore"):
        xs = np.where(np.isfinite(x), x, 0.0)
        ex = _box_exp(xs)
        em = _box_exp(M)
        eb = _box_exp(b)
        known = ex > _NO_EXP
        has = em > _NO_EXP
        # largest term of each row from the nonzero components and b
        pe = np.where(has & known[:, None, :], em + ex[:, None, :], 2 * _NO_EXP)
        P0 = np.maximum(pe.max(axis=2), eb)  # (p, n)
        lim = np.where(has & (P0[:, :, None] > _NO_EXP), P0[:, :, None] - em,
                       -_NO_EXP).min(axis=1)  # (p, n)
        top = np.where(known, ex, _NO_EXP).max(axis=1, keepdims=True)
        top = np.where(top > _NO_EXP, top, 0)
        ex = np.where(known, ex, np.where(lim < -_NO_EXP, lim, top))
        pe = np.where(has, em + ex[:, None, :], 2 * _NO_EXP)
        P = np.maximum(pe.max(axis=2), eb)
        P = np.where(P <= _NO_EXP, 0, P)
        A = _shift(M, ex[:, None, :] - P[:, :, None])
        rhs = _shift(b, -P)[:, :, None]
        try:
            z = np.linalg.solve(A, rhs)[:, :, 0]
        except np.linalg.LinAlgError:  # one singular A: the others are still solved
            z = np.full(b.shape, np.nan, complex)
            for q in range(A.shape[0]):
                try:
                    z[q] = np.linalg.solve(A[q], rhs[q])[:, 0]
                except np.linalg.LinAlgError:
                    pass
        return _shift(z, ex)


def _componentwise_fix(M: np.ndarray, R: np.ndarray, out: np.ndarray, mag: np.ndarray,
                       m_ok: np.ndarray, known: np.ndarray) -> None:
    """Bring, in place, every column of ``out`` (finite data) that fails the componentwise
    test (:func:`_componentwise_accepted`; columns in ``known`` passed it already) within it
    (#124).

    First by re-solving in units scaled by the current solution
    (:func:`_solution_scaled_solve`), at most ``_CW_REFINE_STEPS`` times; a new value is kept
    only where it lowers the componentwise backward error. A column still failing then is
    replaced by the exact solution (:func:`_exact_column`), for ``n <= _CW_EXACT_MAX_N`` and
    within the exact budget (``_CW_EXACT_SECONDS`` per call, or the active one; a safety net,
    rarely reached: the high-order loop family of the margin tests needs 2 exact columns in
    a whole crossing search). A column beyond these limits, or of an exactly singular ``M``,
    keeps its best floating-point value."""
    n = M.shape[-1]
    if n == 0:
        return
    cand = (np.isfinite(R).all(axis=1) & np.isfinite(mag).all(axis=(1, 2))[:, None]) & ~known
    if not cand.any():
        return
    thr = _CW_FACTOR * n * _U
    items = np.nonzero(cand.any(axis=1))[0]
    bad = cand[items] & ~_componentwise_accepted(M[items], R[items], out[items], mag[items],
                                                  m_ok[items])
    bi, ci = np.nonzero(bad)
    if bi.size == 0:
        return
    k = items[bi]
    Mp, bp, xp, magp, okp = M[k], R[k, :, ci], out[k, :, ci], mag[k], m_ok[k]
    omega = _cw_omega(Mp, bp[:, :, None], xp[:, :, None], magp, okp)[:, 0]
    for _ in range(_CW_REFINE_STEPS):
        act = np.nonzero(omega > thr)[0]
        if act.size == 0:
            break
        xn = _solution_scaled_solve(Mp[act], bp[act], xp[act])
        on = _cw_omega(Mp[act], bp[act][:, :, None], xn[:, :, None], magp[act],
                       okp[act])[:, 0]
        take = on < omega[act]
        xp[act[take]] = xn[take]
        omega[act[take]] = on[take]
    still = np.nonzero(~(omega <= thr))[0]
    if still.size and n <= _CW_EXACT_MAX_N:
        # finite estimates first: a non-finite one is often a solution beyond binary64
        still = still[np.argsort(~np.isfinite(xp[still]).all(axis=1), kind="stable")]
        try:
            with ex.budget(_CW_EXACT_SECONDS):
                for q in still:
                    x = _exact_column(Mp[q], bp[q])
                    if x is not None:
                        xp[q] = x
        except ex.ExactBudgetExceeded:
            pass
    out[k, :, ci] = xp


def _scaled_or_exact(M: np.ndarray, R: np.ndarray, mag: np.ndarray, e: np.ndarray,
                     nz: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """:func:`_scaled_solve` matrix by matrix; a matrix whose scaled LU loses a pivot (a
    pivot formed in the elimination that underflows, or whose ``|z|^2`` does in LAPACK's
    complex division) is solved exactly (:func:`_exact_column`, #124). ``LinAlgError`` if it
    is exactly singular, beyond ``_CW_EXACT_MAX_N`` or the exact budget, or if the matrix or a
    requested right-hand-side column is not finite."""
    out = np.zeros(R.shape, complex)
    for i in range(M.shape[0]):
        try:
            out[i] = _scaled_solve(M[i:i + 1], R[i:i + 1], mag[i:i + 1], e[i:i + 1],
                                   nz[i:i + 1], cols[i:i + 1])[0]
            continue
        except np.linalg.LinAlgError:
            # exact only for finite data: a NaN or inf keeps main's semantics (raise)
            cs = np.nonzero(cols[i])[0]
            if (M.shape[-1] > _CW_EXACT_MAX_N or not np.isfinite(M[i]).all()
                    or not np.isfinite(R[i][:, cs]).all()):
                raise
        try:
            with ex.budget(_CW_EXACT_SECONDS):
                for c in cs:
                    x = _exact_column(M[i], R[i, :, c])
                    if x is None:
                        raise np.linalg.LinAlgError("Singular matrix")
                    out[i, :, c] = x
        except ex.ExactBudgetExceeded as exc:
            raise np.linalg.LinAlgError("Singular matrix (scaled LU; exact budget)") from exc
    return out


def _unscaled_solve(M: np.ndarray, R: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``np.linalg.solve(M, R)`` and which matrices of the batch it found exactly singular
    (their solutions are NaN). A matrix that is nonsingular can still lose a pivot to
    underflow in the unscaled LU (#121: ``[[-4.1e-137, 0], [-8.3e106, 9.9e-91]]``); the
    scaled path then decides."""
    try:
        return np.linalg.solve(M, R), np.zeros(M.shape[0], bool)
    except np.linalg.LinAlgError:
        X = np.full(R.shape, np.nan, complex)
        sing = np.zeros(M.shape[0], bool)
        for i in range(M.shape[0]):
            try:
                X[i] = np.linalg.solve(M[i], R[i])
            except np.linalg.LinAlgError:
                sing[i] = True
        return X, sing


def _scaled_solve(M: np.ndarray, R: np.ndarray, mag: np.ndarray, e: np.ndarray,
                  nz: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """The scaled path of :func:`_csolve` for the ``(batch, column)`` pairs in ``cols``
    (other columns of the result are unspecified)."""

    def pow2_inv(v: np.ndarray) -> np.ndarray:
        ex = np.frexp(np.where(v > 0, v, 1.0))[1]
        return np.ldexp(1.0, -np.clip(ex, -1020, 1020))

    out = np.zeros(R.shape, complex)
    with np.errstate(all="ignore"):
        rs = pow2_inv(mag.max(axis=2))
        M1 = M * rs[:, :, None]
        cs = pow2_inv(np.maximum(np.abs(M1.real), np.abs(M1.imag)).max(axis=1))
        M2 = M1 * cs[:, None, :]
        ers = np.frexp(rs)[1] - 1  # rs = 2^ers exactly
        ecs = np.frexp(cs)[1] - 1  # cs = 2^ecs exactly
        # Exponent of |M Dr|_ij and the exact column exponents. (M Dr) Dc is exact unless an
        # entry of M Dr that ends up normal in M2 is not normal itself (it was rounded or
        # flushed before the column scaling brought it back), or a column exponent exceeds
        # the clip; then M2 is formed by one ldexp per entry (#121).
        d = np.where(nz, e + ers[:, :, None], _NO_EXP)
        col = d.max(axis=1)
        lost = nz & (d < -1021) & (d - col[:, None, :] >= -1021)
        exotic = np.any(lost, axis=(1, 2)) | np.any(np.abs(col) > 1020, axis=1)
        if exotic.any():
            M2[exotic] = _shift(M[exotic], ers[exotic][:, :, None] - col[exotic][:, None, :])
            ecs[exotic] = -col[exotic]
        rmag = np.maximum(np.abs(R.real), np.abs(R.imag))
        rnz = (rmag > 0) | np.isnan(rmag)  # a NaN entry is carried (#121)
        er = np.frexp(np.where(rnz, rmag, 1.0))[1] + ers[:, :, None]  # |Dr R| < 2^er
        low = -1021  # 2^(er - 1) >= 2^-1022, the smallest normal number
        out_of_range = rnz & ((er > _SOLVE_SAFE_EXP) | (er < low))
        all_small = np.all(~rnz | (er < -_SOLVE_SAFE_EXP), axis=1) & np.any(rnz, axis=1)
        needy = (np.any(out_of_range, axis=1) | all_small | exotic[:, None]) & cols
        # Main's formula, kept bit for bit (signed zeros included) for every right-hand-side
        # column whose scaled entries Dr R stay inside the normal binary64 range and within
        # 2^+-_SOLVE_SAFE_EXP; only the matrices that have such a column are factored (#121).
        bsel = np.any(cols & ~needy, axis=1)
        if bsel.any():
            out[bsel] = (np.linalg.solve(M2[bsel], R[bsel] * rs[bsel][:, :, None])
                         * cs[bsel][:, :, None])
        # Other columns (#85 F1): with row scales up to 2^1020, R * rs can overflow (large
        # right-hand side) or underflow, so Dr R is formed in exponent arithmetic instead.
        # Each pass takes the largest remaining |Dr R| exponent kmax of a column, shifts by
        # the least 2^-k that brings it within 2^+-_SOLVE_SAFE_EXP (k = kmax -+ 480, or 0),
        # and solves for the remaining entries that stay normal after that shift (the
        # others are zeroed in this pass). By linearity the solutions of the passes sum to
        # x; an entry below 2^-1021 of the largest one is solved in a later pass instead
        # of being flushed to 0. Every scaling is an exact ldexp. A pass solves only the
        # columns that still have entries left (#121).
        if needy.any():
            bi, ci = np.nonzero(needy)
            Rn = R[bi, :, ci]  # (pairs, n)
            ern = er[bi, :, ci]
            left = rnz[bi, :, ci]
            sh_r = ers[bi]  # (pairs, n): row scale exponents
            Mn = M2[bi]
            ox_c = ecs[bi]  # (pairs, n): column scale exponents
            xr = np.zeros(Rn.shape)
            xi = np.zeros(Rn.shape)
            act = left.any(axis=1)
            while act.any():
                a = np.nonzero(act)[0]
                la, ea = left[a], ern[a]
                kmax = np.where(la, ea, _NO_EXP).max(axis=1)
                k = np.where(kmax > _SOLVE_SAFE_EXP, kmax - _SOLVE_SAFE_EXP,
                             np.where(kmax < -_SOLVE_SAFE_EXP, kmax + _SOLVE_SAFE_EXP, 0))
                take = la & (ea - k[:, None] >= low)
                sh = sh_r[a] - k[:, None]
                rhs = np.zeros((a.size, Rn.shape[1]), complex)
                rhs.real = np.where(take, np.ldexp(Rn[a].real, sh), 0.0)
                rhs.imag = np.where(take, np.ldexp(Rn[a].imag, sh), 0.0)
                y = np.linalg.solve(Mn[a], rhs[:, :, None])[:, :, 0]
                ox = ox_c[a] + k[:, None]
                xr[a] += np.ldexp(y.real, ox)
                xi[a] += np.ldexp(y.imag, ox)
                left[a] = la & ~take
                act = left.any(axis=1)
            xn = np.empty(Rn.shape, complex)
            xn.real = xr
            xn.imag = xi
            out[bi, :, ci] = xn
    return out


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
            x = _csolve(M, np.broadcast_to(B.astype(complex), (p.size, n, 1)))
            out[k:k + chunk] = (C @ x)[:, 0, 0] + D
        except np.linalg.LinAlgError:
            for j, pj in enumerate(p):
                try:
                    out[k + j] = (C @ _csolve(pj * eye - A, B))[0, 0] + D
                except np.linalg.LinAlgError:
                    out[k + j] = complex(math.inf, 0.0)
    return out


#: Rounding a value to binary64 errs by at most ``u |G|`` in the normal range and by at most
#: ``2^-1075`` in the subnormal range; the estimate adds ``2 u |G|`` and this (#121).
_SUBNORMAL = 2.0**-1074


def _log2sum(t: np.ndarray) -> np.ndarray:
    """``log2(sum_i 2^t_i)`` over the last axis (``-inf`` entries allowed)."""
    tmax = t.max(axis=-1)
    safe = np.where(np.isfinite(tmax), tmax, 0.0)
    return tmax + np.log2(np.sum(np.exp2(t - safe[..., None]), axis=-1))


def _solve_error(M: np.ndarray, x: np.ndarray, y: np.ndarray, b: np.ndarray,
                 c: np.ndarray) -> np.ndarray:
    """Solve-error term of the estimate, per point (#121, PR #123 review):

        max((|y| + 2^-1074)' |r|,  |c|' |M^-1 r|) + 2^-1074 sum_j |c_j|,   r = b - M x.

    ``M`` is ``(k, n, n)``; the computed ``x`` (``M x ~ b``) and ``y`` (``y' M ~ c'``) are
    ``(k, n)``; ``b`` and ``c`` are ``(n,)``. The caller multiplies the term by
    ``ERR_SAFETY = 4``.

    Derivation. For the exact residual ``r`` of the computed ``x`` and the exact adjoint
    ``y*``, ``c'x - c'x_exact = c' M^-1 (M x - b) = -y*' r = -c' (M^-1 r)`` exactly, whatever
    the backward error of the LU was: pivot growth ``|L||U| >> |M|``, or the normwise but not
    componentwise accuracy of the equilibrated solve. Two estimates of that one quantity are
    formed, and the larger is used:

    * ``(|y| + 2^-1074)' |r|`` with the computed ``y``. Times 4, it covers adjoint errors
      ``|y*_i - y_i| <= 3 |y_i| + 4 * 2^-1074``. The ``2^-1074`` part is for adjoint components
      below the binary64 range or in its subnormal part, which come back as 0 or off by
      units of ``2^-1074`` however large ``r_i`` is. In the review's repro, ``y*_2`` ≈ 1e-456 came
      back 0 and hid ``r_2`` ≈ 2.6e252.
    * ``|c|' |d|`` with ``d = M^-1 r`` from one more :func:`_csolve` (one step of iterative
      refinement, used only for the estimate). The solver is accurate in equilibrated
      units, so ``d`` approximates ``x - x_exact`` up to a relative weighted error of the same
      size. That error is second order where the first estimate is first order, which covers
      an adjoint that is wrong componentwise (#121 E1: ``y_2`` off by 20 orders).

    ``2^-1074 sum |c_j|`` covers solution components below the binary64 range. Their rounding
    (at most a few units of ``2^-1074``, the allowance of test C1) is lost to cancellation in
    the computed residual, but ``c`` can amplify it (#121 E1: exact ``x_1`` ≈ 5e-448, ``c_1`` ≈
    2^463).

    Not covered: a correction ``d`` that is itself inaccurate, which needs ``M`` to be ill
    conditioned in equilibrated units, or componentwise errors beyond these allowances. The
    rounding of the computed residual is covered by the componentwise term of the estimate.
    Each row of the residual is formed after an exact power-of-two shift by its largest term
    (no product over- or underflows that matters). The right-hand side of the correction
    solve is shifted by one power of two per point, only when its largest entry lies outside
``[2^-1000, 2^1000]``. Sums are taken in base-2 logarithms.
    """
    with np.errstate(all="ignore"):
        xm = np.maximum(np.abs(x.real), np.abs(x.imag))
        # a zero x_j gets the lowest exponent, so its column of M is shifted to 0 (not inf)
        ex = np.where(xm > 0, np.frexp(xm)[1], -_EXP_CLIP)  # (k, n)
        xn = _shift(x, -ex)  # |xn|_box in [1/2, 1) or 0
        mm = np.maximum(np.abs(M.real), np.abs(M.imag))
        em = np.where(mm > 0, np.frexp(mm)[1], _NO_EXP)
        pe = np.where((xm[:, None, :] > 0) & (mm > 0), em + ex[:, None, :], _NO_EXP)
        bm = np.abs(b)
        eb = np.where(bm > 0, np.frexp(bm)[1], _NO_EXP)
        P = np.maximum(pe.max(axis=2), eb[None, :])  # (k, n)
        P = np.where(P <= _NO_EXP, 0, P)
        Ms = _shift(M, ex[:, None, :] - P[:, :, None])  # |M_ij x_j| 2^-P_i <= 1 after xn
        rs = _shift(np.asarray(b, complex)[None, :], -P) - np.einsum("kij,kj->ki", Ms, xn)
        # r_i = rs_i 2^P_i
        lr = np.log2(np.abs(rs)) + P  # log2 |r_i|
        ty = _log2sum(np.log2(np.abs(y) + _SUBNORMAL) + lr)
        # correction d = M^-1 r, solved for r 2^-top: the largest |r_i| is shifted into
        # [2^-1000, 2^1000] only if it lies outside (no shift otherwise); d = M^-1 r can be
        # far larger or smaller than r, so r is not normalised further
        rsm = np.maximum(np.abs(rs.real), np.abs(rs.imag))
        er = np.where(rsm > 0, np.frexp(rsm)[1] + P, _NO_EXP)
        emax = er.max(axis=1)
        top = np.where(emax > 1000, emax - 1000,
                       np.where((emax < -1000) & (emax > _NO_EXP), emax + 1000, 0))
        try:
            d = _csolve(M, _shift(rs, P - top[:, None])[:, :, None])[:, :, 0]
            tc = _log2sum(np.log2(np.abs(c))[None, :] + np.log2(np.abs(d))) + top
        except np.linalg.LinAlgError:
            tc = np.full(ty.shape, np.inf)
        csum = float(np.sum(np.abs(c)))
        tsub = math.log2(csum) - 1074.0 if 0.0 < csum < math.inf else (
            -math.inf if csum == 0.0 else math.inf)
        out = np.exp2(np.maximum(ty, tc)) + np.exp2(tsub)
    return np.where(np.isnan(out), np.inf, out)  # NaN only from inf * 0: undetermined


def evaluate_with_error(A: np.ndarray, B: np.ndarray, C: np.ndarray,
                        pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``G = C (pI - A)^-1 B`` (no feedthrough) at ``pts`` and its evaluation error.

    For ``n <= EXACT_MAX_STATES`` the error is a proven bound (the actual error against the exact
    rational value, rounded up); above, and inside the floating-point path of a budget
    fallback (:func:`estimates_only`), a first-order estimate that is not a bound (module
    docstring, "Evaluation error"). A point on a pole gives ``inf`` for both.
    """
    pts = np.asarray(pts, complex).ravel()
    n = A.shape[0]
    if n == 0:
        return np.zeros(pts.shape, complex), np.zeros(pts.shape)
    if n <= EXACT_MAX_STATES and not _ESTIMATE_ONLY.get():
        G = evaluate(A, B, C, 0.0, pts)
        return G, _exact_errors(A, B, C, pts, G)
    G = np.empty(pts.shape, complex)
    err = np.empty(pts.shape)
    eye = np.eye(n)
    absA, absB, absC = np.abs(A), np.abs(B[:, 0]), np.abs(C[0])
    gam = ERR_SAFETY * (3 * n + 4) * _U
    Bc = B.astype(complex)
    Ct = C.T.astype(complex)
    chunk = max(1, 100_000 // (n * n))

    def one(pj: complex) -> tuple[complex, float]:
        try:
            Mj = pj * eye - A
            xj = _csolve(Mj, Bc)[:, 0]
            yj = _csolve(Mj.T, Ct)[:, 0]
        except np.linalg.LinAlgError:
            return complex(math.inf, 0.0), math.inf
        gj = complex(C[0] @ xj)
        ax, ay = np.abs(xj), np.abs(yj)
        t = ay @ absA @ ax + abs(pj) * (ay @ ax) + ay @ absB + ax @ absC
        rt = ERR_SAFETY * _solve_error(Mj[None], xj[None], yj[None], B[:, 0], C[0])[0]
        return gj, float(gam * t + rt + 2.0 * _U * abs(gj) + _SUBNORMAL)

    with np.errstate(all="ignore"):
        for k in range(0, pts.size, chunk):
            p = pts[k:k + chunk]
            M = p[:, None, None] * eye - A
            try:
                x = _csolve(M, np.broadcast_to(Bc, (p.size, n, 1)))[..., 0]
                y = _csolve(M.transpose(0, 2, 1), np.broadcast_to(Ct, (p.size, n, 1)))[..., 0]
            except np.linalg.LinAlgError:
                for j, pj in enumerate(p):
                    G[k + j], err[k + j] = one(complex(pj))
                continue
            g = x @ C[0]
            ax, ay = np.abs(x), np.abs(y)
            t = (np.einsum("ki,ij,kj->k", ay, absA, ax) + np.abs(p) * np.sum(ay * ax, axis=1)
                 + ay @ absB + ax @ absC)
            G[k:k + chunk] = g
            err[k:k + chunk] = (gam * t + ERR_SAFETY * _solve_error(M, x, y, B[:, 0], C[0])
                                + 2.0 * _U * np.abs(g) + _SUBNORMAL)
    bad = ~(np.isfinite(G) & np.isfinite(err))
    G[bad] = complex(math.inf, 0.0)
    err[bad] = math.inf
    return G, err


_TF_CACHE: dict[tuple[Any, ...], ex.RationalLoop] = {}

_ESTIMATE_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "aeroforge_estimate_only", default=False)


@contextmanager
def estimates_only() -> Iterator[None]:
    """Within the block, :func:`evaluate_with_error` returns the first-order error estimate for
    every ``n`` (no exact rational evaluation). The floating-point paths of :func:`crossings`
    and :func:`hinf_norm` run inside it, so a budget fallback costs no exact arithmetic.
    """
    tok = _ESTIMATE_ONLY.set(True)
    try:
        yield
    finally:
        _ESTIMATE_ONLY.reset(tok)


def _strictly_proper_tf(A: np.ndarray, B: np.ndarray, C: np.ndarray) -> ex.RationalLoop:
    key = (A.shape, A.tobytes(), np.asarray(B, float).tobytes(), np.asarray(C, float).tobytes())
    lp = _TF_CACHE.get(key)
    if lp is None:
        if len(_TF_CACHE) > 256:
            _TF_CACHE.clear()
        lp = _TF_CACHE[key] = ex.RationalLoop.from_ss(A, B, C, 0.0, None)
    return lp


def _exact_errors(A: np.ndarray, B: np.ndarray, C: np.ndarray, pts: np.ndarray,
                  G: np.ndarray) -> np.ndarray:
    """``|G - G_exact|`` rounded up, plus ``2 u |G|`` (so the bound also covers rounding
    ``G_exact`` itself to binary64); ``G_exact`` is the exact value of the realisation."""
    lp = _strictly_proper_tf(A, B, C)
    err = np.empty(pts.shape)
    for k, (p, g) in enumerate(zip(pts, G, strict=True)):
        if not np.isfinite(g):
            err[k] = math.inf
            continue
        try:
            gr, gi = lp.value(Fraction(float(p.real)), Fraction(float(p.imag)))
        except ZeroDivisionError:
            err[k] = math.inf
            continue
        dr, di = Fraction(float(g.real)) - gr, Fraction(float(g.imag)) - gi
        err[k] = ex.sqrt_up(dr * dr + di * di) + 2.0 * _U * abs(g)
    G[~np.isfinite(err)] = complex(math.inf, 0.0)
    return err


def exact_evaluate(A: np.ndarray, B: np.ndarray, C: np.ndarray, D: float,
                   re: Fraction, im: Fraction) -> tuple[Fraction, Fraction]:
    """``C (pI - A)^-1 B + D`` at ``p = re + j im`` in exact rational arithmetic.

    Every binary64 entry is a rational number, so for a rational ``p`` the result is exact.
    Gaussian elimination on complex rationals; cost grows quickly with ``n`` (about 55 ms
    at ``n = 16``). Raises ``ZeroDivisionError`` if ``p`` is a pole.
    """
    n = A.shape[0]
    zero = Fraction(0)
    M: list[list[tuple[Fraction, Fraction]]] = []
    for i in range(n):
        row = [((re - Fraction(float(A[i, j]))) if i == j else -Fraction(float(A[i, j])),
                im if i == j else zero) for j in range(n)]
        row.append((Fraction(float(B[i, 0])), zero))
        M.append(row)
    for k in range(n):
        piv = next((i for i in range(k, n) if M[i][k] != (0, 0)), None)
        if piv is None:
            raise ZeroDivisionError("evaluation point is a pole")
        M[k], M[piv] = M[piv], M[k]
        ar, ai = M[k][k]
        d = ar * ar + ai * ai
        inv_r, inv_i = ar / d, -ai / d
        rk = M[k]
        for i in range(k + 1, n):
            br, bi = M[i][k]
            if br == 0 and bi == 0:
                continue
            fr_, fi = br * inv_r - bi * inv_i, br * inv_i + bi * inv_r
            ri = M[i]
            for j in range(k + 1, n + 1):
                cr, ci = rk[j]
                if cr == 0 and ci == 0:
                    continue
                ri[j] = (ri[j][0] - (fr_ * cr - fi * ci), ri[j][1] - (fr_ * ci + fi * cr))
    x: list[tuple[Fraction, Fraction]] = [(zero, zero)] * n
    for i in range(n - 1, -1, -1):
        sr, si = M[i][n]
        for j in range(i + 1, n):
            ar, ai = M[i][j]
            xr, xi = x[j]
            sr -= ar * xr - ai * xi
            si -= ar * xi + ai * xr
        ar, ai = M[i][i]
        d = ar * ar + ai * ai
        x[i] = ((sr * ar + si * ai) / d, (si * ar - sr * ai) / d)
    gr, gi = Fraction(float(D)), zero
    for j in range(n):
        c = Fraction(float(C[0, j]))
        gr += c * x[j][0]
        gi += c * x[j][1]
    return gr, gi


_sqrt_down = ex.sqrt_down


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


def _continuous_form(r: Realisation) -> tuple[tuple, Any, bool] | None:
    """Continuous realisation with the same boundary values, the nu -> w map, and ``flip``."""
    if not r.dt:
        return (r.A, r.B, r.C, r.D), (lambda nu: np.asarray(nu, float)), False
    n = r.n
    eig = np.linalg.eigvals(r.A) if n else np.array([])
    near_m1 = np.any(np.abs(eig + 1.0) < 1e-8) if n else False
    near_p1 = np.any(np.abs(eig - 1.0) < 1e-8) if n else False
    dt = r.dt
    try:
        if not near_m1:
            return (cayley(r.A, r.B, r.C, r.D),
                    (lambda nu: 2.0 * np.arctan(np.abs(nu)) / dt), False)
        if not near_p1:
            return (cayley(r.A, r.B, r.C, r.D, flip=True),
                    (lambda nu: (math.pi - 2.0 * np.arctan(np.abs(nu))) / dt), True)
    except np.linalg.LinAlgError:  # A + I (or I - A) singular: a pole at z = -1 (z = 1)
        return None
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


#: Largest multiplicity of a pole on the stability boundary detected by cluster means.
_MAX_MULTIPLICITY = 4


def _cluster_mean(lam: np.ndarray, i: int, nA: float) -> complex | None:
    """Mean of the eigenvalue cluster of ``lam[i]``, or ``None`` if it is not in one.

    A pole of multiplicity ``m`` (a Jordan block) is perturbed by about ``(u ||A||^m)^(1/m)``
    by rounding, so its computed eigenvalues may leave the axis by far more than
    ``_AXIS_TOL`` (``(s^2 + 4)^2``: 2.9e-8), while their mean (``trace/m`` of the block) stays
    within ``O(u)``. The cluster is the smallest ``m`` in ``2 ... _MAX_MULTIPLICITY`` for
    which exactly ``m`` eigenvalues lie within ``10 u^(1/m) max(||A||, |lambda|)`` of
    ``lam[i]``.
    """
    li = lam[i]
    for m in range(2, min(_MAX_MULTIPLICITY, lam.size) + 1):
        rad = 10.0 * _U ** (1.0 / m) * max(nA, abs(li))
        members = np.nonzero(np.abs(lam - li) <= rad)[0]
        if members.size == m:
            return complex(np.mean(lam[members]))
    return None


def _on_boundary(lam: complex, dt: float | None) -> tuple[bool, float]:
    if dt:
        return abs(abs(lam) - 1.0) <= _AXIS_TOL, abs(np.angle(lam)) / dt
    on = abs(lam.real) <= _AXIS_TOL * max(abs(lam), 1e-300) or abs(lam) <= 1e-14
    return on, abs(lam.imag)


def axis_pole_frequencies(r: Realisation) -> np.ndarray:
    """Frequencies (rad/s, ``>= 0``) of poles of ``L`` on the stability boundary.

    Eigenvalues of ``A`` on the imaginary axis (unit circle) that are both controllable and
    observable (PBH test), i.e. genuine poles of ``L``. An eigenvalue in a cluster whose mean
    is on the boundary (a repeated pole, :func:`_cluster_mean`) is represented by that mean.
    """
    n = r.n
    if n == 0:
        return np.array([])
    lam = np.linalg.eigvals(r.A)
    nA = float(np.linalg.norm(r.A, 2))
    out: list[float] = []
    for i in range(lam.size):
        cand = complex(lam[i])
        mean = _cluster_mean(lam, i, nA)
        if mean is not None and _on_boundary(mean, r.dt)[0]:
            cand = mean
        on, w = _on_boundary(cand, r.dt)
        if not on:
            continue
        M1 = np.vstack([cand * np.eye(n) - r.A, r.C])
        M2 = np.hstack([cand * np.eye(n) - r.A, r.B])
        if _rank_full(M1, n) and _rank_full(M2, n):
            out.append(0.0 if w < 1e-300 else float(w))
    return _dedupe(out, rel=1e-8)


# -----------------------------------------------------------------------------------
# crossings
# -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class CrossingSet:
    """Located crossings (rad/s) and the frequency data used to find them.

    ``gain_bounds`` / ``phase_bounds`` are ``(k, 2)`` arrays: the bracket of each crossing
    (exact path: proven to contain it; float path: resolved against the error estimate).
    ``flags`` are accuracy/conditioning findings (``code``, ``severity``, ``kind``, ``interval``,
    ``message``). ``eval_error`` is the largest evaluation-error estimate of ``L`` on the grid,
    divided by ``max(|L|, 1)`` (0 on the exact path). ``L_gain`` / ``L_phase`` are ``L`` at the
    crossings and ``pm_bounds`` (deg) / ``gm_bounds`` the per-crossing margin intervals
    (exact path: enclosures; float path: estimates). ``method`` is ``"exact"`` or ``"float"``.
    """

    gain: np.ndarray
    phase: np.ndarray
    omega_range: tuple[float, float]
    axis_poles: np.ndarray
    n_points: int
    gain_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    phase_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    flags: tuple[dict[str, Any], ...] = ()
    eval_error: float = 0.0
    L_gain: np.ndarray | None = None
    L_phase: np.ndarray | None = None
    pm_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    gm_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    method: str = "float"


def _markov2(r: Realisation) -> tuple[float, float, float, float]:
    """``h1 = CB``, ``h2 = CAB``, ``c2 = h1^2 - 2 D h2`` and a rounding bound on ``c2``."""
    aA, aB, aC = np.abs(r.A), np.abs(r.B), np.abs(r.C)
    h1 = float((r.C @ r.B)[0, 0])
    h2 = float((r.C @ (r.A @ r.B))[0, 0])
    n = r.n
    e1 = (n + 1) * _EPS * float((aC @ aB)[0, 0])
    e2 = (2 * n + 1) * _EPS * float((aC @ aA @ aB)[0, 0])
    c2 = h1 * h1 - 2.0 * r.D * h2
    err = 2 * abs(h1) * e1 + e1 * e1 + 2 * abs(r.D) * e2 + 4 * _U * (h1 * h1 + 2 * abs(r.D * h2))
    return h1, h2, c2, err


def gain_crossover_bound(r: Realisation) -> float:
    """Upper bound on continuous gain-crossover frequencies (rad/s); ``inf`` if none is known.

    ``|D| != 1``: ``|L(jw) - D| <= ||C|| ||B|| / (w - ||A||)`` for ``w > ||A||`` (2-norms), so
    ``|L| = 1`` needs ``w <= ||A|| + ||B|| ||C|| / | 1 - |D| |``.

    ``|D| = 1`` exactly: with Markov parameters ``h_k = C A^{k-1} B``,
    ``G = L - D = -j h1/w - h2/w^2 + R``, ``|R| <= K/(w^2 (w - ||A||)) <= 2K/w^3`` for
    ``w >= 2||A||`` (``K = ||C|| ||B|| ||A||^2``). Then ``|L|^2 - 1 = 2 D Re G + |G|^2 =
    c2/w^2 + E`` with ``c2 = h1^2 - 2 D h2`` and
    ``|E| <= 2|R| + (|h2|/w^2 + |R|)^2 + 2 |h1| |R| / w``
    (``Re(conj(-j h1/w) (-h2/w^2)) = 0``). The sign of ``|L|^2 - 1`` is ``sign(c2)`` wherever
    ``|E| w^2 < |c2|``, i.e. for ``w`` above the returned bound (found by doubling from
    ``2||A||``). ``inf`` if ``c2`` is not distinguishable from 0 in binary64.
    """
    if r.n == 0:
        return 0.0
    nA = float(np.linalg.norm(r.A, 2))
    nB, nC = float(np.linalg.norm(r.B)), float(np.linalg.norm(r.C))
    gap = abs(1.0 - abs(r.D))
    if gap > 0:
        return nA + nB * nC / gap
    h1, h2, c2, err = _markov2(r)
    m = abs(c2) - err
    if not m > 0:
        return math.inf
    K = nC * nB * nA * nA
    w = max(2.0 * nA, 1e-300)
    for _ in range(4000):
        if 4 * K / w + (abs(h2) / w + 2 * K / (w * w)) ** 2 + 4 * abs(h1) * K / (w * w) < m:
            return float(w)
        w *= 2.0
    return math.inf


def _seed_points(seeds: np.ndarray, lo: float, hi: float) -> list[np.ndarray]:
    pts = []
    for x in seeds:
        if not (np.isfinite(x) and x > 0):
            continue
        p = np.concatenate([[x], x * (1 - _SEED_OFFSETS), x * (1 + _SEED_OFFSETS)])
        pts.append(p[(p > 0) & (p < hi)])
    return pts


#: Boundary-zero test (relative): zeros are pencil eigenvalues, less accurate than poles.
_ZERO_AXIS_TOL = 1e-6
#: A phase-crossing root within this relative distance of a boundary zero passes through 0.
_ZERO_MATCH = 1e-6


def boundary_zero_frequencies(r: Realisation) -> np.ndarray:
    """Frequencies (rad/s, > 0) of finite invariant zeros of ``L`` on the stability boundary.

    Continuous: ``|Re z| <= 1e-6 |z|``; discrete: ``||z| - 1| <= 1e-6``. At such a frequency
    ``L`` passes through the origin, where ``Im L`` changes sign without a crossing of the
    negative real axis.
    """
    if not r.n:
        return np.array([])
    zs = zeros(r.A, r.B, r.C, r.D)
    zs = zs[np.isfinite(zs)]
    if r.dt:
        on = np.abs(np.abs(zs) - 1.0) <= _ZERO_AXIS_TOL
        w = np.abs(np.angle(zs[on])) / r.dt
    else:
        on = np.abs(zs.real) <= _ZERO_AXIS_TOL * np.abs(zs)
        w = np.abs(zs[on].imag)
    return np.unique(w[w > 0])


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
        (Ac, Bc, Cc, Dc), to_w, _ = cf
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


def _brent(f: Callable[[float], float], a: float, b: float) -> float:
    """A root of ``f`` in ``[a, b]`` (``0 <= a < b``, ``f(a)``, ``f(b)`` of opposite signs).

    Brent's method (``scipy.optimize.brentq``, at most 200 iterations). If it does not converge
    or rejects the bracket (``RuntimeError`` / ``ValueError``), :func:`_bisect_bits` finishes
    the search; this never raises.
    """
    try:
        with np.errstate(all="ignore"):
            return float(sopt.brentq(f, a, b, xtol=max(1e-15 * abs(a), 1e-300),
                                     rtol=4 * _EPS, maxiter=200))
    except (RuntimeError, ValueError):
        return _bisect_bits(f, a, b)


def _bisect_bits(f: Callable[[float], float], a: float, b: float) -> float:
    """Bisection of ``[a, b]`` (``0 <= a <= b`` finite) on the binary64 grid.

    The midpoint is taken between the bit patterns, which are ordered like the values for
    non-negative floats, so every step halves the number of floats in the bracket: at most 64
    evaluations. The bracket keeps the points where ``f > 0`` equals ``f(a) > 0`` on the
    left (a NaN compares as not positive); the left end is returned. ``a = -0.0`` is treated
    as ``+0.0``; with a NaN end the other end is returned.
    """
    if math.isnan(a) or math.isnan(b):
        # no bracket; return the end that is a number (NaN only if both are NaN)
        return b if math.isnan(a) else a
    if not (0.0 <= a <= b and math.isfinite(b)):
        return a
    a = abs(a)  # -0.0 has the sign bit set, so its bit pattern is not ordered with b's
    ia, ib = (int(v) for v in np.array([a, b], float).view(np.int64))
    with np.errstate(all="ignore"):
        side = f(a) > 0
        while ib - ia > 1:
            im = (ia + ib) // 2
            m = float(np.array([im], np.int64).view(np.float64)[0])
            if (f(m) > 0) == side:
                ia = im
            else:
                ib = im
    return float(np.array([ia], np.int64).view(np.float64)[0])


def _dedupe(x: list[float], rel: float = 1e-10) -> np.ndarray:
    out: list[float] = []
    for v in sorted(x):
        if not out or abs(v - out[-1]) > rel * max(abs(v), 1e-300):
            out.append(v)
    return np.array(out, float)


def _gain_fn(D: float, G: np.ndarray, eG: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``f = |D + G|^2 - 1`` evaluated as ``(D-1)(D+1) + 2 D Re G + |G|^2``, and its error."""
    dm1 = (D - 1.0) * (D + 1.0)
    with np.errstate(all="ignore"):
        g2 = G.real * G.real + G.imag * G.imag
        f = dm1 + 2.0 * D * G.real + g2
        ef = (2.0 * (abs(D) + np.abs(G)) * eG + eG * eG
              + 4.0 * _U * (abs(dm1) + 2.0 * abs(D) * np.abs(G.real) + g2))
    return f, ef


def _resolved(v: np.ndarray, e: np.ndarray) -> np.ndarray:
    return np.where(np.abs(v) > e, np.sign(v), 0.0).astype(int)


def _mixed(cs: np.ndarray) -> bool:
    return bool(np.any(cs > 0) and np.any(cs < 0))


def _scan(v: np.ndarray, e: np.ndarray, cut: np.ndarray, right_sign: int = 0
          ) -> tuple[list[tuple[int, int | None]], list[tuple[int, int | None]]]:
    """Brackets of resolved sign changes (against the error estimate) and unresolved index ranges (module docstring, 6).

    ``cut[i]`` forbids a bracket across ``(i, i + 1)`` (axis pole, non-finite value).
    ``right_sign`` is the analytically known sign beyond the last point (0 if unknown);
    ``None`` as a right index means "up to infinity".
    """
    n = v.size
    s = _resolved(v, e)
    cs = np.sign(np.where(np.isfinite(v), v, 0.0))
    brackets: list[tuple[int, int | None]] = []
    unresolved: list[tuple[int, int | None]] = []
    cuts = np.nonzero(cut)[0]
    starts = np.concatenate([[0], cuts + 1]).astype(int)
    ends = np.concatenate([cuts, [n - 1]]).astype(int)
    for a0, b0 in zip(starts, ends, strict=True):
        if b0 < a0:
            continue
        last = b0 == n - 1
        ver = a0 + np.nonzero(s[a0:b0 + 1])[0]
        if ver.size == 0:
            if last and right_sign and np.any(cs[a0:b0 + 1] == -right_sign):
                unresolved.append((int(a0), None))
            elif _mixed(cs[a0:b0 + 1]):
                unresolved.append((int(a0), int(b0)))
            continue
        if ver[0] > a0 and _mixed(cs[a0:ver[0] + 1]):
            unresolved.append((int(a0), int(ver[0])))
        for a, b in itertools.pairwise(ver):
            if s[a] != s[b]:
                brackets.append((int(a), int(b)))
            elif b > a + 1 and _mixed(cs[a:b + 1]):
                unresolved.append((int(a), int(b)))
        z = int(ver[-1])
        if last and right_sign and s[z] != right_sign:
            brackets.append((z, None))
        elif z < b0 and _mixed(cs[z:b0 + 1]):
            unresolved.append((z, int(b0)))
    return brackets, unresolved


def _probe_bounds(x: float, lo: float, hi: float, s_lo: int, s_hi: int,
                  fe: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]]
                  ) -> tuple[float, float]:
    """Closest resolved points of sign ``s_lo`` below and ``s_hi`` above ``x`` (within ``[lo, hi]``)."""
    if not x > 0:
        return lo, hi
    left = x * (1.0 - _PROBE)
    right = x * (1.0 + _PROBE)
    left = left[left > lo]
    right = right[right < hi]
    pts = np.concatenate([left, right])
    if pts.size == 0:
        return lo, hi
    v, e = fe(pts)
    sv = _resolved(v, e)
    li = np.nonzero(sv[:left.size] == s_lo)[0]
    ri = np.nonzero(sv[left.size:] == s_hi)[0]
    return (float(left[li[0]]) if li.size else float(lo),
            float(right[ri[0]]) if ri.size else float(hi))


def unverified_flag(what: str, reason: str | None = None, kind: str = "all") -> dict[str, Any]:
    """Error-severity flag attached to every floating-point-path result.

    ``reason`` is ``None`` for ``n > EXACT_MAX_STATES``; otherwise why the exact path stopped
    (:class:`aeroforge.control.exact.ExactBudgetExceeded`).
    """
    why = (f"the loop has more than {EXACT_MAX_STATES} states" if reason is None
           else f"the exact path stopped ({reason})")
    return {"code": "unverified", "severity": "error", "kind": kind,
            "interval": [0.0, math.inf],
            "reason": "order_above_20" if reason is None else "exact_budget",
            "message": f"{what}: {why}, so the floating-point path was used; its sign "
                       "decisions rest on an error estimate that is not a bound above 20 "
                       "states, so crossings or peaks may be missed"}


def exact_loop(r: Realisation) -> tuple[ex.RationalLoop | None, str | None]:
    """``(r.rational(), None)``, or ``(None, reason)`` if forming it exhausted the budget."""
    try:
        return r.rational(), None
    except ex.ExactBudgetExceeded as exc:
        return None, exc.reason


#: Exceptions of the floating-point path that are returned as flags, never raised.
#: ``ArithmeticError`` covers overflow, floating-point and zero-division errors.
FLOAT_FAILURES = (ValueError, np.linalg.LinAlgError, ArithmeticError, RuntimeError)


def crossings(r: Realisation, n_grid: int = 20000) -> CrossingSet:
    """Gain crossings ``|L| = 1`` and negative-real-axis crossings of ``L`` (rad/s).

    Exact path for ``n <= EXACT_MAX_STATES``, otherwise the floating-point path with the flag
    ``unverified`` (module docstring). ``n_grid`` only affects the floating-point path. Runs
    under the exact budget (:func:`aeroforge.control.exact.budget`; a caller's budget is
    shared).
    """
    with ex.budget():
        lp, reason = exact_loop(r)
        if lp is not None:
            try:
                return _exact_crossings(lp)
            except ex.ExactBudgetExceeded as exc:  # degrade to the flagged float path
                reason = exc.reason
    return _fallback_crossings(r, n_grid, reason)


def _fallback_crossings(r: Realisation, n_grid: int, reason: str | None) -> CrossingSet:
    try:
        with estimates_only():
            r.require_finite()
            cs = _float_crossings(r, n_grid)
    except FLOAT_FAILURES as exc:
        # the floating-point search itself failed (e.g. overflow in the pencil): no crossing
        # information at all, flagged -- never raised from a valid loop
        e = np.zeros((0, 2))
        fail = {"code": "crossing_unresolved", "severity": "error", "kind": "all",
                "reason": "float_failed", "interval": [0.0, r.nyquist],
                "message": f"crossovers and margins: the floating-point search failed ({exc}); "
                           "no crossing is reported, and none is excluded"}
        return CrossingSet(np.zeros(0), np.zeros(0), (0.0, r.nyquist), np.zeros(0), 0, e, e,
                           (fail, unverified_flag("crossovers and margins", reason)), math.inf,
                           np.zeros(0, complex), np.zeros(0, complex), e, e, "float")
    return CrossingSet(cs.gain, cs.phase, cs.omega_range, cs.axis_poles, cs.n_points,
                       cs.gain_bounds, cs.phase_bounds,
                       (*cs.flags, unverified_flag("crossovers and margins", reason)),
                       cs.eval_error, cs.L_gain, cs.L_phase, cs.pm_bounds, cs.gm_bounds, "float")


def _exact_crossings(lp: ex.RationalLoop) -> CrossingSet:
    xc = lp.crossings()

    def arr(c: list[dict[str, Any]], *keys: str) -> np.ndarray:
        return np.array([[d[k] for k in keys] for d in c], float).reshape(-1, len(keys))

    return CrossingSet(
        arr(xc.gain, "w")[:, 0], arr(xc.phase, "w")[:, 0], (0.0, lp.nyquist),
        np.array(xc.axis_poles, float), 0, arr(xc.gain, "lo", "hi"),
        arr(xc.phase, "lo", "hi"), tuple(xc.flags), 0.0,
        np.array([d["L"] for d in xc.gain], complex),
        np.array([d["L"] for d in xc.phase], complex),
        arr(xc.gain, "margin_lo", "margin_hi"), arr(xc.phase, "margin_lo", "margin_hi"),
        "exact")


def _float_margin_bounds(L: np.ndarray, err: np.ndarray, kind: str) -> np.ndarray:
    """Per-crossing margin intervals from the error *estimate* (float path; not proven)."""
    out = np.empty((L.size, 2))
    for k, (v, e) in enumerate(zip(L, err, strict=True)):
        a = abs(v)
        if kind == "gain":
            pm = math.degrees(np.angle(-v))
            d = 180.0 if not (e < a) else math.degrees(math.asin(min(e / a, 1.0)))
            out[k] = (pm - d, pm + d)
        else:
            out[k] = (1.0 / (a + e) if a + e > 0 else math.inf,
                      1.0 / (a - e) if a > e else math.inf)
    return out


def _float_crossings(r: Realisation, n_grid: int = 20000) -> CrossingSet:
    """Floating-point crossover search (module docstring); results are not proven."""
    w, axis, rng = frequency_grid(r, n_grid)
    D = r.D
    nyq = r.nyquist

    def at_axis(x: float) -> bool:
        return any(abs(x - wp) <= 1e-12 * max(wp, 1.0) for wp in axis)

    # grid plus the exact endpoints w = 0 and (discrete) Nyquist, unless L has a pole there
    left = [] if at_axis(0.0) else [0.0]
    right = [nyq] if (r.dt and not at_axis(nyq)) else []
    W = np.concatenate([left, w, right])
    G, eG = r.with_error(W)
    finite = np.isfinite(G) & np.isfinite(eG)
    L = G + D
    cut = ~finite[:-1] | ~finite[1:]
    for wp in axis:
        k = int(np.searchsorted(W, wp))
        if 0 < k < W.size:
            cut[k - 1] = True
    fin_L = np.abs(L[finite])
    eval_error = float(np.max((eG[finite] + _U * fin_L) / np.maximum(fin_L, 1.0),
                              initial=0.0))

    def f_err(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        g, e = r.with_error(x)
        return _gain_fn(D, g, e)

    def im_err(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        g, e = r.with_error(x)
        return g.imag, e

    def fsc(x: float) -> float:
        return float(f_err(np.array([x]))[0][0])

    def imsc(x: float) -> float:
        return float(r(x)[0].imag)

    flags: list[dict[str, Any]] = []

    def flag_bracket(kind: str, x: float, lo: float, hi: float) -> None:
        # Margin at the crossing vs at the ends of its resolved bracket (L(inf) = D).
        ends = np.array([lo, hi])
        Le = np.where(np.isinf(ends), complex(D),
                      r(np.where(np.isinf(ends), 0.0, ends)))
        Lx = r(x)[0]
        with np.errstate(all="ignore"):
            if kind == "gain":
                spread = float(np.max(np.abs(np.degrees(np.angle(Le / Lx)))))
                bad = spread > CROSSING_PM_TOL_DEG
                what = f"PM varies by up to {spread:.3g} deg"
            else:
                spread = float(np.max(np.abs(np.abs(Lx) / np.abs(Le) - 1.0)))
                bad = spread > CROSSING_GM_RTOL
                what = f"GM varies by up to {spread:.3g} (relative)"
        if hi - lo > CROSSING_RTOL * x or bad:
            flags.append({
                "code": "crossing_ill_conditioned", "severity": "warning", "kind": kind,
                "omega": x, "interval": [lo, hi], "margin_spread": spread,
                "message": f"{kind} crossover at {x:.10g} rad/s is located only to "
                           f"[{lo:.10g}, {hi:.10g}] rad/s ({what} across it): the "
                           "evaluation of L is ill-conditioned there"})

    def flag_unresolved(kind: str, lo: float, hi: float) -> None:
        what = "|L| - 1" if kind == "gain" else "Im L (with Re L <= 0)"
        flags.append({
            "code": "crossing_unresolved", "severity": "error", "kind": kind,
            "interval": [lo, hi],
            "message": f"sign of {what} cannot be resolved on [{lo:.6g}, {hi:.6g}] rad/s: L "
                       "is evaluated there with an error comparable to the quantity tested "
                       "(ill-conditioned realisation, or |D| close to 1); "
                       f"{kind} crossovers there may be missing (ill-conditioned evaluation)"})

    # -- gain crossings --
    f, ef = _gain_fn(D, G, eG)
    f = np.where(finite, f, 0.0)
    ef = np.where(finite, ef, math.inf)
    right_sign = 0
    if not r.dt:
        dm1 = (D - 1.0) * (D + 1.0)
        if dm1 != 0:
            right_sign = int(np.sign(dm1))
        elif r.n and math.isfinite(gain_crossover_bound(r)):
            right_sign = int(np.sign(_markov2(r)[2]))
    # A loop of order n has at most n crossings of each kind in w > 0 (module docstring, 6):
    # brackets beyond the cap are noise and are flagged, not polished (bounded cost).
    cap = 2 * r.n + 8
    gc: list[tuple[float, float, float]] = []
    brackets, unresolved = _scan(f, ef, cut, right_sign)
    if len(brackets) > cap:
        unresolved = [*unresolved, (brackets[cap][0], brackets[-1][1])]
        brackets = brackets[:cap]
    sv = _resolved(f, ef)
    for a, b in brackets:
        if b is None:  # crossing beyond the last resolved point, below the bound
            cand = np.nonzero(np.sign(f[a + 1:]) == right_sign)[0]
            if cand.size == 0:
                flag_unresolved("gain", float(W[a]), math.inf)
                continue
            b2 = a + 1 + int(cand[-1])
            x = _brent(fsc, W[a], W[b2])
            lo, hi = _probe_bounds(x, W[a], math.inf, sv[a], right_sign, f_err)
        else:
            x = _brent(fsc, W[a], W[b])
            lo, hi = _probe_bounds(x, W[a], W[b], sv[a], sv[b], f_err)
        gc.append((x, lo, hi))
        flag_bracket("gain", x, lo, hi)
    for a, b in unresolved:
        flag_unresolved("gain", float(W[a]), math.inf if b is None else float(W[b]))

    # -- phase (negative real axis) crossings --
    zero_w = boundary_zero_frequencies(r)
    im = np.where(finite, G.imag, 0.0)
    eim = np.where(finite, eG, math.inf)
    pc: list[tuple[float, float, float]] = []
    brackets, unresolved = _scan(im, eim, cut, 0)
    if len(brackets) > cap:
        unresolved = [*unresolved, (brackets[cap][0], brackets[-1][1])]
        brackets = brackets[:cap]
    si = _resolved(im, eim)
    for a, b in brackets:
        assert b is not None
        x = _brent(imsc, W[a], W[b])
        g, e = r.with_error(x)
        v = g[0] + D
        ev = e[0] + _U * abs(v)
        # The resolved bracket shows a zero of Im L (relative to the error estimate) (continuous between the flanks:
        # non-finite points and boundary poles are cut). At the root, Im L must be zero within
        # 1e-6 |L| or within its own error bound (ill-conditioned evaluation), and Re L must be
        # verifiably negative.
        real = np.isfinite(v) and abs(v.imag) <= max(1e-6 * abs(v), ev)
        if real and v.real < -ev:
            pass
        elif real and v.real > ev:
            continue  # positive real axis: not a phase crossover
        elif any(abs(x - z) <= _ZERO_MATCH * z for z in zero_w):
            continue  # passage through the origin at an imaginary-axis zero of L
        else:
            # the side of the real axis cannot be resolved: report, do not drop silently
            flag_unresolved("phase", float(W[a]), float(W[b]))
            continue
        lo, hi = _probe_bounds(x, W[a], W[b], si[a], si[b], im_err)
        pc.append((x, lo, hi))
        flag_bracket("phase", x, lo, hi)
    for a, b in unresolved:
        hi_i = W.size - 1 if b is None else b
        seg = slice(a, hi_i + 1)
        if np.any(L[seg].real <= eG[seg] + _U * np.abs(L[seg])):
            flag_unresolved("phase", float(W[a]), float(W[hi_i]))
    # endpoints: w = 0 and (discrete) the Nyquist frequency, where L is real
    ends = [0.0] + ([nyq] if r.dt else [])
    pc = [c for c in pc if not any(abs(c[0] - e) <= 1e-9 * max(e, 1e-300) for e in ends[1:])]
    for x in ends:
        if at_axis(x):
            continue  # pole at the endpoint (integrator / Nyquist pole): excluded
        g, e = r.with_error(x)
        v = g[0] + D
        ev = e[0] + _U * abs(v)
        if np.isfinite(v) and abs(v.imag) <= ev and v.real < -ev:
            pc.append((x, x, x))
        elif not (np.isfinite(v) and v.real > ev):
            # L is real at the endpoint, but the side of the origin is not resolved: flag,
            # never drop silently
            flag_unresolved("phase", float(x), float(x))
    gc.sort()
    pc.sort()

    def pack(c: list[tuple[float, float, float]]) -> tuple[np.ndarray, np.ndarray]:
        out: list[tuple[float, float, float]] = []
        for t in c:
            if not out or abs(t[0] - out[-1][0]) > 1e-10 * max(abs(t[0]), 1e-300):
                out.append(t)
        return (np.array([t[0] for t in out], float),
                np.array([[t[1], t[2]] for t in out], float).reshape(-1, 2))

    g_x, g_b = pack(gc)
    p_x, p_b = pack(pc)
    # continuous loop, w -> inf: L -> D (real for a SISO realisation); D < 0 is a phase
    # crossing with GM -1/D, where a closed-loop pole passes through infinity (exact-path
    # convention, aeroforge.control.exact). L(inf) = D exactly: no evaluation error.
    inf_pc = not r.dt and D.real < 0
    Lg, eg = r.with_error(g_x) if g_x.size else (np.array([], complex), np.array([]))
    Lp, ep = r.with_error(p_x) if p_x.size else (np.array([], complex), np.array([]))
    Lg, Lp = Lg + D, Lp + D
    if inf_pc:
        p_x = np.append(p_x, math.inf)
        p_b = np.vstack([p_b, [math.inf, math.inf]])
        Lp = np.append(Lp, complex(D))
        ep = np.append(ep, 0.0)
    return CrossingSet(g_x, p_x, rng, axis, int(W.size), g_b, p_b, tuple(flags), eval_error,
                       Lg, Lp, _float_margin_bounds(Lg, eg, "gain"),
                       _float_margin_bounds(Lp, ep, "phase"), "float")


# -----------------------------------------------------------------------------------
# H-infinity norm
# -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class PeakGain:
    """``sup_w |G|`` with ``value <= sup <= upper``, at frequency ``omega``.

    ``exact = True`` (``n <= EXACT_MAX_STATES``): both bounds are proven -- ``value`` is ``|G|``
    at an exact boundary point rounded down, ``upper`` the level of the exact level-set test
    rounded up (:func:`aeroforge.control.exact.exact_peak`). ``exact = False`` (``n > 20``):
    ``value`` is ``|G|`` at the reported frequency minus its error estimate and ``upper`` the
    level at which the floating-point pencil shows no imaginary-axis eigenvalue plus that
    estimate; neither is proven and a sharp resonance can be missed entirely.
    ``eval_error`` is the error estimate at the peak (0 on the exact path). ``fallback`` is
    the reason the exact path stopped (budget) when a loop of at most 20 states was
    handled by the floating-point path, else ``None``.
    """

    value: float
    upper: float
    omega: float
    iterations: int
    eval_error: float = 0.0
    exact: bool = False
    fallback: str | None = None


def _boundary_value(r: Realisation, nu: float, flip: bool) -> tuple[float, float]:
    """Float ``|G|`` at the boundary point of Cayley parameter ``nu`` and its error estimate."""
    if not r.dt:
        if math.isinf(nu):
            return abs(r.D), 0.0
        p = complex(0.0, nu)
    elif math.isinf(nu):
        p = complex(1.0 if flip else -1.0, 0.0)
    else:
        t2 = nu * nu
        p = complex((1.0 - t2) / (1.0 + t2), 2.0 * nu / (1.0 + t2))
        if flip:
            p = -p
    g, e = evaluate_with_error(r.A, r.B, r.C, np.array([p]))
    v = g[0] + r.D
    return float(abs(v)), float(e[0] + 2.0 * _U * abs(v))


def hinf_norm(r: Realisation, rtol: float = 1e-10, max_iter: int = 60) -> PeakGain:
    """Peak gain ``sup_w |G(jw)|`` (``|G(e^{jw dt})|``) of a SISO system with no boundary poles.

    Exact level-set iteration with proven bounds for ``n <= EXACT_MAX_STATES``, otherwise the
    floating-point iteration (module docstring). Raises ``ValueError`` if ``G`` has a pole on
    the stability boundary (the peak is infinite). Runs under the exact budget (a caller's
    budget is shared). After a budget fallback the floating-point search can also raise
    ``ValueError`` (a pole on the boundary within the floating-point tolerance ``1e-10``
    (relative) -- the peak may then be finite but too large to bound, N9 --, no Cayley centre,
    a realisation that is not finite, or ``|G|`` evaluated as 0 at every sample while ``G``
    is not proven identically zero -- a ``G`` proven zero, e.g. only through uncontrollable
    or unobservable modes, returns a peak of 0, #85 F2) or
    ``LinAlgError`` (a ``ValueError`` subclass), and no other exception;
    :func:`aeroforge.control.lti.loop_margins` and :func:`aeroforge.control.lti.disk_margin`
    turn those into the flag ``peak_failed``.
    """
    with ex.budget():
        lp, reason = exact_loop(r)
        if lp is not None:
            try:
                pk = ex.exact_peak(list(lp.num), list(lp.den), lp.dt, rtol=rtol)
            except ex.ExactBudgetExceeded as exc:  # degrade to the flagged float path
                reason = exc.reason
            else:
                return PeakGain(pk.value, pk.upper, pk.omega, pk.iterations, 0.0, True)
    with estimates_only():
        r.require_finite()
        fpk = _float_hinf_norm(r, rtol, max_iter)
    return PeakGain(fpk.value, fpk.upper, fpk.omega, fpk.iterations, fpk.eval_error, False,
                    reason)


def _identically_zero(r: Realisation) -> bool | None:
    """Whether ``G = C (pI - A)^-1 B + D`` is identically zero, decided exactly (#85 F2).

    ``True`` (proven zero), ``False`` (proven nonzero) or ``None`` (not decided within the
    exact budget). ``G = 0`` identically if and only if ``D = 0`` and every Markov parameter
    ``C A^k B`` is zero, ``k = 0 .. n-1`` (Cayley--Hamilton). Only states on a path of the
    sparsity graph of ``A`` from a nonzero entry of ``B`` to a nonzero entry of ``C`` can
    contribute (``C A^k B = C_S A_SS^k B_S`` on that set ``S``), so a ``G`` that is zero only
    through uncontrollable or unobservable modes in a decoupled (block / Kalman-form)
    realisation is proven zero without arithmetic: ``S`` is empty. Otherwise the Markov
    parameters of ``(A_SS, B_S, C_S)`` are formed in exact integer arithmetic (binary64 values
    are dyadic rationals; each Krylov vector is divided by its content, which leaves the zero
    test unchanged) under the exact budget. A realisation that carries the exact transfer
    function of another one (``r.tf``) is decided on that transfer function.
    """
    if r.tf is not None:
        return not r.tf.num
    if r.D != 0:
        return False
    A, b, c = np.asarray(r.A), np.asarray(r.B)[:, 0], np.asarray(r.C)[0]
    nz = A != 0
    fwd, bwd = set(np.flatnonzero(b).tolist()), set(np.flatnonzero(c).tolist())
    for seen, adj in ((fwd, nz), (bwd, nz.T)):  # x_i feeds x_j when A[j, i] != 0
        stack = list(seen)
        while stack:
            i = stack.pop()
            for j in np.flatnonzero(adj[:, i]).tolist():
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
    S = sorted(fwd & bwd)
    if not S:
        return True
    if not (np.all(np.isfinite(A[np.ix_(S, S)])) and np.all(np.isfinite(b[S]))
            and np.all(np.isfinite(c[S]))):
        return None

    def ints(v: np.ndarray) -> list[int]:
        fr = [Fraction(float(x)) for x in v.ravel()]
        den = max((f.denominator for f in fr), default=1)  # all powers of two
        return [int(f * den) for f in fr]

    m = len(S)
    Ai = ints(A[np.ix_(S, S)])
    rows = [[(j, Ai[i * m + j]) for j in range(m) if Ai[i * m + j]] for i in range(m)]
    v, ci = ints(b[S]), ints(c[S])
    try:
        with ex.budget():
            for _ in range(m):
                ex._tick()
                if sum(x * y for x, y in zip(ci, v, strict=True)):
                    return False
                w = []
                for row in rows:  # the clock is read per row: a step is O(nnz(A_S))
                    ex._tick()
                    w.append(sum(a * v[j] for j, a in row))
                v = w
                g = math.gcd(*v)
                if g == 0:
                    return True  # A^k B = 0 on S: every later Markov parameter is zero
                v = [x // g for x in v]
                if max(abs(x).bit_length() for x in v) > ex.EXACT_MAX_BITS:
                    return None
    except ex.ExactBudgetExceeded:
        return None
    return True


def _float_hinf_norm(r: Realisation, rtol: float = 1e-10, max_iter: int = 60) -> PeakGain:
    """Floating-point level-set iteration (``n > 20``); bounds are estimates, not proven."""
    if r.n and axis_pole_frequencies(r).size:
        # a floating-point tolerance test, not a proof that the peak is infinite
        raise ValueError(
            "floating-point peak search: a controllable and observable eigenvalue of A (or "
            "the mean of a cluster of eigenvalues, i.e. a numerically split repeated pole) is "
            f"on the stability boundary within the relative tolerance {_AXIS_TOL:g}; the peak "
            "gain may be infinite, or finite but too large for the floating-point path to "
            "bound")
    cf = _continuous_form(r)
    if cf is None:
        raise ValueError("system has poles at (or within 1e-8 of) both z = 1 and z = -1: the "
                         "floating-point peak search has no Cayley centre")
    (A, B, C, D), to_w, flip = cf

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
    if not best > 0:
        # The level-set test needs a positive attained sample (it divides by the level).
        zero = _identically_zero(r)
        if zero is True:
            return PeakGain(0.0, 0.0, 0.0, 0, 0.0, False)  # G = 0 identically (proven)
        why = ("G is not identically zero, so its evaluation underflowed" if zero is False
               else "whether G is identically zero could not be decided within the exact "
                    "budget")
        raise ValueError("floating-point peak search: |G| evaluated to 0 at every sample, so "
                         f"there is no positive level to start the level-set test ({why}); "
                         "the peak is not bounded")
    it = 0
    level = math.inf
    while it < max_iter:
        it += 1
        gam = best * (1.0 + 2.0 * rtol)
        nus = unit_level_frequencies(A, B / math.sqrt(gam), C / math.sqrt(gam), D / gam,
                                     tol=1e-6)
        if nus.size == 0:
            level = gam
            break
        pts = np.concatenate([[0.0], np.sort(nus)])
        mids = np.concatenate([0.5 * (pts[:-1] + pts[1:]), nus])
        mv = gabs(mids)
        j = int(np.argmax(mv))
        if mv[j] <= best * (1.0 + rtol):
            break  # stagnation: remaining candidates are spurious or within rtol
        best, best_nu = float(mv[j]), float(mids[j])
    # polish the frequency of the peak (float value can only increase)
    if math.isfinite(best_nu) and best_nu > 0:
        a, b = best_nu * (1 - 1e-3), best_nu * (1 + 1e-3)
        res = sopt.minimize_scalar(lambda x: -gabs(np.array([x]))[0], bounds=(a, b),
                                   method="bounded", options={"xatol": 1e-13 * b})
        if -res.fun > best:
            best, best_nu = float(-res.fun), float(res.x)
    if not math.isfinite(level):
        # Near the peak the level set is numerically degenerate; try wider levels and accept
        # one only if every pencil frequency is (by the float estimate) below the level.
        for gap in (1e-8, 1e-6, 1e-4):
            lev = best * (1.0 + gap)
            nus = unit_level_frequencies(A, B / math.sqrt(lev), C / math.sqrt(lev), D / lev,
                                         tol=1e-6)
            if nus.size == 0:
                level = lev
                break
            g, e = evaluate_with_error(A, B, C, 1j * np.asarray(nus, float))
            hi = np.abs(g + D) + e
            if np.all(hi < lev * (1.0 - 0.5 * gap)):
                level = lev
                break
    omega = float(to_w(np.array([best_nu]))[0])  # nu = inf -> w = inf / Nyquist (or 0, flip)
    g_val, g_err = _boundary_value(r, best_nu, flip)
    value = max(g_val - g_err, 0.0)
    upper = level + g_err if math.isfinite(level) else math.inf
    upper = max(upper, value)
    return PeakGain(value, upper, omega, it, g_err, False)


def closed_loop_stable(r: Realisation) -> bool | None:
    """Stability of the unity negative-feedback loop around ``r`` (internal, all states).

    Exact (Routh / bilinear map) for ``n <= EXACT_MAX_STATES``; above, floating-point
    eigenvalues of ``A - B C / (1 + D)``. ``None`` if ``1 + D = 0`` (ill-posed loop). See
    :func:`closed_loop_stability` for the flag of a budget fallback.
    """
    return closed_loop_stability(r)[0]


def closed_loop_stability(r: Realisation) -> tuple[bool | None, dict[str, Any] | None]:
    """``(stable, flag)``: :func:`closed_loop_stable` and any fallback accuracy flag.

    ``flag`` is ``None`` on the exact path and above 20 states (that path is flagged by its
    callers); ``unverified`` (``reason = "exact_budget"``, kind ``"stability"``) when the exact
    test ran out of budget and floating-point eigenvalues decided;
    ``stability_unresolved`` (error; ``stable = False``) when no decision was possible.
    """
    with ex.budget():
        lp, reason = exact_loop(r)
        if lp is not None:
            try:
                return lp.closed_loop_stable(), None
            except ex.ExactBudgetExceeded as exc:
                reason = exc.reason
    k = 1.0 + r.D
    if k == 0:
        return None, None
    flag = None if reason is None else unverified_flag("closed-loop stability", reason,
                                                        "stability")
    if r.n == 0:
        return True, flag
    try:
        r.require_finite()
        with np.errstate(all="ignore"):
            p = np.linalg.eigvals(r.A - r.B @ r.C / k)
        if not np.all(np.isfinite(p)):
            raise ValueError("non-finite closed-loop eigenvalues")
    except (ValueError, np.linalg.LinAlgError) as exc:
        return False, {"code": "stability_unresolved", "severity": "error",
                       "kind": "stability", "reason": "float_failed",
                       "interval": [0.0, math.inf],
                       "message": "closed-loop stability: "
                                  + ("" if reason is None else
                                     f"the exact test stopped ({reason}) and ")
                                  + f"the floating-point test failed ({exc}); the loop is "
                                  "treated as unstable"}
    stable = bool(np.all(np.abs(p) < 1.0)) if r.dt else bool(np.all(p.real < 0.0))
    return stable, flag
