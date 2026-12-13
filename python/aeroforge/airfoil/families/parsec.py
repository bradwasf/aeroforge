"""PARSEC surfaces, as given by a secondary source.

**Source status.** The original definition (H. Sobieczky, "Parametric Airfoils and Wings", Notes
on Numerical Fluid Mechanics 68, Vieweg 1999, doi:10.1007/978-3-322-89952-1_4) is paywalled and
was not read. Everything here follows [GREY-CONSTANTINE-2017] (arXiv:1702.02909v1): eq. 8
(p. 8) and Appendix A (pp. 33-34).

* Each surface is ``s(l) = Σ_{j=1}^{6} a_j l^(j-1/2)`` (eq. 8), with its own coefficients.
* The six coefficients solve ``M a = p`` (Appendix A) built from six constraints:
  ``s(l_int)`` (crest ordinate at the interior point l_int), ``s(1)`` (TE ordinate),
  ``s'(l_int) = 0`` (crest), ``s'(1)`` (TE slope), ``s''(l_int)`` (crest curvature) and
  ``a_1 = ±sqrt(2 ε)`` with ε the leading-edge radius (+ upper, - lower; App. A proof).

The source's Table 1 lists eleven airfoil-level parameters (domain and shape coordinates of each
crest, TE offset/"shape coord.", TE half-thickness, wedge angle and half-angle, two "inflection"
(curvature) values, LE radius), but it does **not** state how the TE offset, half-thickness and
the two angles enter ``s(1)`` and ``s'(1)`` of each surface, nor the angle units. This module
therefore takes the per-surface TE ordinate and TE slope directly and does not provide an
eleven-parameter mapping (no formula is invented; to be added when the primary source is read).
"""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass

import numpy as np

from aeroforge.airfoil.types import (
    SectionCoordinates,
    finite_array,
    finite_scalar,
    require_finite,
    require_int,
    resolve_stations,
)

SOURCES = ("GREY-CONSTANTINE-2017",)
_EXP = np.arange(1, 7) - 0.5  # j - 1/2
_LOG_MAX = math.log(np.finfo(float).max)
_TINY = np.finfo(float).tiny  # smallest normal double
#: Right-hand sides with an entry beyond this are solved at a power-of-two scale (VD-14)
_SCALE_ABOVE = 2.0**512


@functools.cache
def _log_coefficients(k: int) -> tuple[np.ndarray, np.ndarray]:
    """``ln|c_j|`` and ``sign(c_j)`` of ``c_j = Π_{m<k} (j - 1/2 - m)``, j = 1..6, from exact
    integers: ``c_j = Π_{m<k} (2j - 1 - 2m) / 2^k`` (the numerator is an odd integer, never 0)."""
    logs, signs = np.empty(6), np.empty(6)
    for j in range(1, 7):
        num = math.prod(2 * j - 1 - 2 * m for m in range(k))
        logs[j - 1] = math.log(abs(num)) - k * math.log(2.0)
        signs[j - 1] = 1.0 if num > 0 else -1.0
    return logs, signs


def basis(x: np.ndarray | float, derivative: int = 0) -> np.ndarray:
    """``(len(x), 6)`` matrix of ``d^k/dx^k x^(j-1/2)``, j = 1..6, for ``x >= 0``.

    ``c_j x^(j-1/2-k)`` with ``c_j = Π_{m<k} (j - 1/2 - m)``. Entries whose direct evaluation
    overflows or underflows (``c_j`` beyond the double range from k ≈ 170, or the power outside
    the normal range) are recomputed as ``sign(c_j) exp(ln|c_j| + (j - 1/2 - k) ln x)`` with
    ``ln|c_j|`` from exact integers (relative error ≈ (|ln|c_j|| + |(j-1/2-k) ln x|)·ε). If the
    true value of an entry at ``x > 0`` exceeds the double range, ``ValueError`` is raised
    (VD-20): no ``inf`` is returned for ``x > 0``. At ``x = 0`` the derivatives with
    ``j - 1/2 < k`` are ``±inf`` by definition (the limit), the others 0.
    """
    x = np.atleast_1d(finite_array("x", x))
    require_int(0, derivative=derivative)
    if np.any(x < 0.0):
        raise ValueError(
            f"x must be >= 0: x^(j-1/2) is not real for x < 0 (got min x = {float(x.min())!r})"
        )
    k = int(derivative)
    coef = np.ones(6)
    e = _EXP.copy()
    with np.errstate(over="ignore"):
        for _ in range(k):
            coef = coef * e
            e = e - 1.0
    xx = x[:, None]
    with np.errstate(divide="ignore", over="ignore", under="ignore", invalid="ignore"):
        pw = np.power(xx, e)
        out = coef * pw
    redo = (xx > 0.0) & (~np.isfinite(out) | (pw < _TINY) | ~np.isfinite(coef))
    if np.any(redo):
        logc, sign = _log_coefficients(k)
        shape = out.shape
        lg = (np.broadcast_to(logc, shape) + np.broadcast_to(e, shape) * np.log(
            np.broadcast_to(xx, shape)))[redo]  # fmt: skip
        if np.max(lg) > _LOG_MAX:
            i = int(np.argmax(lg))
            xi = float(np.broadcast_to(xx, shape)[redo][i])
            raise ValueError(
                f"basis: the derivative of order {k} (derivative = {k}) of x^(j-1/2) at x = "
                f"{xi!r} is about 10^{lg[i] / math.log(10.0):.1f}, beyond the double range "
                "(overflow); see the schema bounds (VD-14, VD-20)"
            )
        with np.errstate(under="ignore"):
            out[redo] = np.broadcast_to(sign, shape)[redo] * np.exp(lg)
    return out


@dataclass(frozen=True)
class ParsecSurface:
    """One PARSEC surface by its six constraints ([GREY-CONSTANTINE-2017] App. A).

    Attributes
    ----------
    x_crest, z_crest, curvature_crest
        Interior point l_int, ``s(l_int)`` and ``s''(l_int)`` (``s'(l_int) = 0``).
    z_te, slope_te
        ``s(1)`` and ``s'(1)``.
    le_radius
        ε > 0; ``a_1 = +sqrt(2ε)`` for an upper and ``-sqrt(2ε)`` for a lower surface.
    upper
        Surface side (sign of ``a_1``).
    """

    x_crest: float
    z_crest: float
    curvature_crest: float
    z_te: float
    slope_te: float
    le_radius: float
    upper: bool = True

    def __post_init__(self) -> None:
        # VD-21: validated and stored as floats, so Decimal/Fraction inputs behave exactly like
        # their float (the raw values used to reach the solve as an object array).
        for name in ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius"):
            object.__setattr__(self, name, finite_scalar(name, getattr(self, name)))

    def _scaled_coefficients(self) -> tuple[np.ndarray, int]:
        """``(â, k)`` with ``a = â·2^k`` the solution of ``M a = p`` (App. A row order: s(l_int),
        s(1), s'(l_int), s'(1), s''(l_int), a_1).

        ``k = 0`` unless an entry of ``p`` exceeds ``_SCALE_ABOVE``; then ``p`` is divided by the
        power of two ``2^k`` that brings its largest entry into ``[1/2, 1)`` before the solve.
        ``‖M⁻¹‖_∞ ≈ 681`` at ``x_crest = 0.3`` (and finite for every ``0 < x_crest < 1``), so
        ``â`` cannot overflow, and whether ``a`` or an ordinate overflows is decided by its value,
        not by how LAPACK's elimination happens to order its intermediates (VD-14: before,
        ``z_crest = 1e305``, whose coefficients are at most 0.24·DBL_MAX and whose ordinates are
        at most 8·10⁻⁴·DBL_MAX, raised with Accelerate's ``dgesv`` and not with OpenBLAS's).
        A power-of-two scaling is exact, so for ``k = 0`` (every schema-valid surface) nothing
        changes, bit for bit.
        """
        if not (0.0 < self.x_crest < 1.0):
            raise ValueError("x_crest must be in (0, 1)")
        if self.le_radius < 0.0:
            raise ValueError("le_radius must be >= 0")
        xi = self.x_crest
        m = np.vstack(
            [
                basis(xi)[0],
                basis(1.0)[0],
                basis(xi, 1)[0],
                basis(1.0, 1)[0],
                basis(xi, 2)[0],
                np.eye(6)[0],
            ]
        )
        sign = 1.0 if self.upper else -1.0
        with np.errstate(over="ignore"):
            p = np.array(
                [
                    self.z_crest,
                    self.z_te,
                    0.0,
                    self.slope_te,
                    self.curvature_crest,
                    sign * np.sqrt(2.0 * self.le_radius),
                ]
            )
        big = float(np.max(np.abs(p)))
        k = int(np.frexp(big)[1]) if np.isfinite(big) and big > _SCALE_ABOVE else 0
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            a_hat = np.linalg.solve(m, np.ldexp(p, -k))
        return a_hat, k

    def _overflow(self) -> ValueError:
        return ValueError(
            "PARSEC coefficients overflow for these parameters (x_crest = "
            f"{self.x_crest:g}, z_crest = {self.z_crest:g}, curvature_crest = "
            f"{self.curvature_crest:g}, z_te = {self.z_te:g}, slope_te = {self.slope_te:g}, "
            f"le_radius = {self.le_radius:g}); see the schema bounds (VD-14)"
        )

    def coefficients(self) -> np.ndarray:
        """Solve ``M a = p`` (App. A row order: s(l_int), s(1), s'(l_int), s'(1), s''(l_int), a_1).

        ``ValueError`` if a coefficient is beyond the double range (decided on the scaled solve,
        :meth:`_scaled_coefficients`)."""
        a_hat, k = self._scaled_coefficients()
        with np.errstate(over="ignore", invalid="ignore"):
            a = np.ldexp(a_hat, k)
        if not np.all(np.isfinite(a)):
            raise self._overflow()
        return a

    def __call__(self, x: np.ndarray | float, derivative: int = 0) -> np.ndarray:
        """Surface ordinate (or derivative) at x; ``ValueError`` if any value is not finite.

        Evaluated as ``2^k (B â)`` (:meth:`_scaled_coefficients`), so the six-term sums cannot
        overflow in an intermediate when the result itself is within the double range."""
        xs = np.atleast_1d(finite_array("x", x))
        b = basis(xs, derivative)
        a_hat, k = self._scaled_coefficients()
        with np.errstate(over="ignore", invalid="ignore"):
            if not np.all(np.isfinite(np.ldexp(a_hat, k))):
                raise self._overflow()
            out = np.ldexp(b @ a_hat, k)
        # derivatives of x^(1/2) are infinite at x = 0 by definition; only ordinates must be finite
        check = out if derivative == 0 else out[xs > 0.0]
        if not np.all(np.isfinite(check)):
            raise ValueError(
                "PARSEC surface ordinates overflow for these parameters; see the schema bounds "
                "(VD-14)"
            )
        return out


@dataclass(frozen=True)
class ParsecAirfoil:
    """Upper and lower PARSEC surfaces (independent coefficient vectors, eq. 8)."""

    upper: ParsecSurface
    lower: ParsecSurface

    def __post_init__(self) -> None:
        if not self.upper.upper or self.lower.upper:
            raise ValueError("upper must have upper=True and lower upper=False")

    def section(self, stations: np.ndarray | int = 100, name: str = "PARSEC") -> SectionCoordinates:
        x = resolve_stations(stations)
        return SectionCoordinates(
            name,
            x,
            np.column_stack([x, self.upper(x)]),
            np.column_stack([x, self.lower(x)]),
            sources=SOURCES,
        )


def recover_parameters(coefficients: np.ndarray, *, upper: bool = True) -> ParsecSurface:
    """Recover the six constraints from coefficients (crest = interior zero of s').

    The crest is the root of ``s'`` in (0, 1) nearest to the maximum of ``|s|`` on a grid.
    ``coefficients`` must be six finite real numbers; ``ValueError`` names them otherwise, and
    when ``s'`` has no sign change around that maximum (no interior crest).
    """
    from scipy.optimize import brentq

    a = finite_array("coefficients", coefficients)
    if a.shape != (6,):
        raise ValueError(f"coefficients must be 6 numbers a_1..a_6 (got shape {a.shape})")

    def ds(x: float) -> float:
        return float(basis(x, 1)[0] @ a)

    grid = np.linspace(1e-4, 1.0 - 1e-4, 4001)
    vals = basis(grid) @ a
    k = int(np.argmax(np.abs(vals)))
    lo, hi = grid[max(k - 1, 0)], grid[min(k + 1, grid.size - 1)]
    if np.sign(ds(lo)) * np.sign(ds(hi)) > 0.0:
        raise ValueError(
            "coefficients: s' has no sign change around the largest |s| in (0, 1), so the "
            f"surface has no interior crest to recover (coefficients = {a.tolist()!r})"
        )
    xc = brentq(ds, lo, hi, xtol=1e-15)
    return ParsecSurface(
        x_crest=float(xc),
        z_crest=float(basis(xc)[0] @ a),
        curvature_crest=float(basis(xc, 2)[0] @ a),
        z_te=float(basis(1.0)[0] @ a),
        slope_te=float(basis(1.0, 1)[0] @ a),
        le_radius=float(a[0] ** 2 / 2.0),
        upper=upper,
    )


def fit_parsec_surface(x: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, float]:
    """Linear least-squares fit of the six coefficients to one surface; returns (a, max residual)."""
    require_finite(x=x, z=z)
    b = basis(np.asarray(x, dtype=float))
    a, *_ = np.linalg.lstsq(b, np.asarray(z, dtype=float), rcond=None)
    return a, float(np.max(np.abs(b @ a - z)))
