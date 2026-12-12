"""Result types shared by the airfoil generators.

Coordinates are in chord units (x/c, y/c): leading edge at (0, 0), trailing-edge station at
x/c = 1, y up on the upper surface (docs/design/airfoil-workspace.md §2.1). ``SectionCoordinates``
mirrors the field layout of ``aeroforge.geometry.airfoil.AirfoilSection`` (feat/geometry, PR #27)
so the two can be merged when that branch lands.
"""

from __future__ import annotations

import functools
import inspect
import reprlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TypeVar

import numpy as np

T = TypeVar("T")

NOSE_REGION = 0.05
"""Generating stations below this x/c form the "nose region" of design §2.5, where x need not be
monotone on a surface (a cambered nose wraps round the leading edge)."""


@dataclass(frozen=True)
class NumericalError:
    """A numerical-error estimate attached to a generated result (DECISIONS D-015 item 3a).

    Attributes
    ----------
    quantity
        What the estimate applies to, e.g. ``"ordinate"`` or ``"thickness_ratio"``.
    value
        Size of the estimate in ``unit``.
    unit
        ``"c"`` for chord fractions, ``"1"`` for dimensionless ratios, ``"rad"`` for angles.
    method
        How it was obtained (one sentence).
    """

    quantity: str
    value: float
    unit: str
    method: str

    def __post_init__(self) -> None:
        # VD-19: an estimate is a finite size >= 0, stored as a float.
        value = finite_scalar("value", self.value)
        if value < 0.0:
            raise ValueError(f"value is the size of an estimate and must be >= 0 (got {value!r})")
        object.__setattr__(self, "value", value)


@dataclass(frozen=True)
class SectionCoordinates:
    """An airfoil section sampled at shared stations of the generating abscissa.

    ``upper[i]`` and ``lower[i]`` belong to ``stations[i]``, the abscissa at which thickness and
    camber were evaluated (for cambered NACA sections the surface points lie on the normal to the
    mean line, so ``upper[i, 0] != stations[i]`` in general).

    Attributes
    ----------
    name
        Designation or description.
    stations
        Generating abscissae x/c, ascending, starting at 0 and ending at 1.
    upper, lower
        ``(n, 2)`` arrays of (x/c, y/c), leading edge to trailing edge.
    numerical_error
        D-015 numerical-error estimates of the generation step.
    sources
        SOURCES.md keys of the equations used.
    warnings
        Validity-domain notes (never silent).
    """

    name: str
    stations: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    numerical_error: tuple[NumericalError, ...] = field(default=())
    sources: tuple[str, ...] = field(default=())
    warnings: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        # VD-19: finite float arrays of matching shapes, stored as validated.
        x, up, lo = _section_arrays(self.stations, self.upper, self.lower)
        object.__setattr__(self, "stations", x)
        object.__setattr__(self, "upper", up)
        object.__setattr__(self, "lower", lo)

    @property
    def te_gap(self) -> float:
        """Distance between the upper and lower trailing-edge points (chord units)."""
        return float(np.hypot(*(self.upper[-1] - self.lower[-1])))

    def selig(self) -> np.ndarray:
        """Coordinates in Selig order (TE upper → LE → TE lower), the LE point once."""
        return np.vstack([self.upper[::-1], self.lower[1:]])


MAX_STATIONS = 10_000_000
"""Upper limit on the number of cosine intervals accepted by :func:`resolve_stations`."""


def _section_arrays(
    stations: object, upper: object, lower: object
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``stations`` (n,) and ``upper``, ``lower`` (n, 2) as finite float arrays (VD-19)."""
    x = finite_array("stations", stations)
    if x.ndim != 1 or x.size < 2:
        raise ValueError(f"stations must be a sequence of at least 2 values (got shape {x.shape})")
    out = [x]
    for name, value in (("upper", upper), ("lower", lower)):
        a = finite_array(name, value)
        if a.shape != (x.size, 2):
            raise ValueError(
                f"{name} must be an ({x.size}, 2) array of (x/c, y/c), one row per station "
                f"(got shape {a.shape})"
            )
        out.append(a)
    return out[0], out[1], out[2]


_CONVERSION_ERRORS = (TypeError, ValueError, OverflowError, ArithmeticError)


def _short(value: object) -> str:
    """``repr`` shortened for error messages (``10**400`` prints 400 digits otherwise)."""
    return reprlib.repr(value)


def _real_array(name: str, value: object) -> np.ndarray:
    """:func:`finite_array` without the finiteness check: ``value`` as a float array, NaN and
    infinities kept (the caller decides which non-finite values are meaningful)."""
    if value is None:
        raise ValueError(f"{name} is required (got None)")
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{name} must be a number, not a string (got {_short(value)})")
    try:
        raw = np.asarray(value)
    except _CONVERSION_ERRORS as exc:
        raise ValueError(
            f"{name} must be a finite real number (got {_short(value)}: {exc})"
        ) from None
    if raw.dtype.kind == "b":
        raise ValueError(f"{name} must be a number, not a bool (got {_short(value)})")
    if raw.dtype.kind == "c":
        raise ValueError(f"{name} must be real, not complex (got {_short(value)})")
    if raw.dtype.kind in "USV":
        raise ValueError(f"{name} must be numbers, not strings (got {_short(value)})")
    if raw.dtype.kind == "O" and any(isinstance(v, (str, bytes, bool, complex)) for v in raw.flat):
        raise ValueError(f"{name} must be real numbers (got {_short(value)})")
    try:
        return raw.astype(float)
    except _CONVERSION_ERRORS as exc:
        raise ValueError(
            f"{name} must be a finite real number (got {_short(value)}: {exc})"
        ) from None


def finite_array(name: str, value: object) -> np.ndarray:
    """Validate one numeric input and return it as a float array (the shared check, VD-13/VD-16).

    This is the single validation routine behind :func:`require_finite`,
    :func:`require_scalar` and :func:`finite_cache`. It raises ``ValueError`` naming ``name``,
    never ``TypeError``, ``OverflowError`` or a NumPy casting error, when ``value`` is:

    * ``None`` (an optional parameter that may be omitted is filtered by the caller, see
      :func:`given`);
    * a string or bytes, including numeric strings such as ``"0.12"`` (a number is required);
    * a bool, or a complex number (its imaginary part would otherwise be dropped);
    * not convertible to a double: an integer beyond the double range (``10**400``), a
      signalling-NaN ``Decimal``, an arbitrary object, a ragged sequence;
    * NaN or infinite anywhere.

    Scalars, sequences and arrays of real numbers (including ``Decimal``, ``Fraction`` and NumPy
    scalars) are accepted. Every value is converted to the nearest double (``float(value)``,
    correctly rounded for ``Decimal`` and ``Fraction``) and all later arithmetic is in double
    precision: a ``Decimal`` or ``Fraction`` input gives exactly the result of its ``float``,
    never extra precision (VD-21).
    """
    arr = _real_array(name, value)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must be finite (got {_short(value)})")
    return arr


def finite_scalar(name: str, value: object) -> float:
    """:func:`require_scalar` for one value, returning it as a ``float`` (VD-21).

    Records and functions store and compute with this float, never with the raw input, so
    ``Decimal`` and ``Fraction`` inputs behave exactly like their ``float`` everywhere.
    """
    arr = finite_array(name, value)
    if arr.ndim != 0:
        raise ValueError(f"{name} must be a single number, not a sequence (got {_short(value)})")
    return float(arr)


def require_finite(**values: float | Iterable[float]) -> None:
    """Raise ``ValueError`` unless every value is a finite real number or array (:func:`finite_array`).

    Used for array-valued inputs (stations, ordinates, weight vectors). Every generator entry
    point validates its numeric inputs with this or :func:`require_scalar` before any other use
    of them and before any cache lookup (verification VD-03, VD-13, VD-16). ``None`` is rejected;
    pass optional parameters through :func:`given`.
    """
    for name, value in values.items():
        finite_array(name, value)


def require_scalar(**values: float) -> None:
    """Raise ``ValueError`` unless every value is one finite real number (VD-16).

    As :func:`finite_array`, and the value must be a scalar: a list, tuple or array (even of one
    element) in a scalar slot is rejected rather than broadcast. Use :func:`finite_scalar` where
    the value is used afterwards, so that the float, not the raw input, is computed with.
    """
    for name, value in values.items():
        finite_scalar(name, value)


MAX_COUNT = 10_000
"""Upper limit for :func:`require_int` (polynomial orders, spline degrees and control counts,
derivative orders, iteration caps). It guards time and memory: ``parsec.basis(x, 10**400)``
would otherwise loop for ever."""


def require_int(minimum: int, maximum: int = MAX_COUNT, /, **values: int) -> None:
    """Raise ``ValueError`` unless every value is an integer in ``[minimum, maximum]`` (counts,
    orders, degrees). Python and NumPy integers are accepted; bools, floats (even integral
    ones), strings and ``None`` are rejected, with the same messages as :func:`finite_array`."""
    for name, value in values.items():
        if isinstance(value, (int, np.integer)) and not isinstance(value, (bool, np.bool_)):
            if not (minimum <= value <= maximum):
                raise ValueError(
                    f"{name} must be an integer in [{minimum}, {maximum}] (got {_short(value)})"
                )
            continue
        finite_array(name, value)  # names None / string / bool / non-numeric precisely
        raise ValueError(f"{name} must be an integer (got {_short(value)})")


def given(**values: object) -> dict[str, object]:
    """The keyword arguments whose value is not ``None``: optional parameters left at their
    ``None`` default are not validated (``require_scalar(t=t, **given(a0=a0))``)."""
    return {k: v for k, v in values.items() if v is not None}


def finite_cache(
    maxsize: int | None = 128, *, scalars: tuple[str, ...] = ()
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """``functools.lru_cache`` that validates the numeric arguments first (VD-13, VD-16).

    ``lru_cache`` hashes its arguments before the function body runs, so a value such as
    ``Decimal('sNaN')`` would raise ``TypeError`` from the hash instead of the function's own
    ``ValueError``, and a numeric string would reach the body unconverted. The parameters named
    in ``scalars`` are checked with :func:`require_scalar` before the cache lookup; ``None`` is
    accepted only for a parameter whose default is ``None``. Any other argument must be hashable
    (``ValueError`` otherwise). ``cache_clear``, ``cache_info`` and ``__wrapped__`` behave as for
    ``lru_cache``.
    """

    def decorate(fn: Callable[..., T]) -> Callable[..., T]:
        cached = functools.lru_cache(maxsize=maxsize)(fn)
        signature = inspect.signature(fn)
        unknown = set(scalars) - set(signature.parameters)
        if unknown:
            raise TypeError(f"finite_cache: {fn.__name__} has no parameter {sorted(unknown)}")
        optional = {k for k in scalars if signature.parameters[k].default is None}

        @functools.wraps(fn)
        def wrapper(*args: object, **kwargs: object) -> T:
            try:
                bound = signature.bind(*args, **kwargs)
            except TypeError as exc:
                raise ValueError(f"{fn.__name__}: {exc}") from None
            bound.apply_defaults()
            require_scalar(
                **{
                    k: bound.arguments[k]
                    for k in scalars
                    if not (k in optional and bound.arguments[k] is None)
                }
            )
            try:
                hash(tuple(bound.arguments.values()))
            except TypeError as exc:
                raise ValueError(f"{fn.__name__} takes scalar arguments ({exc})") from None
            return cached(*args, **kwargs)

        wrapper.cache_clear = cached.cache_clear  # type: ignore[attr-defined]
        wrapper.cache_info = cached.cache_info  # type: ignore[attr-defined]
        return wrapper

    return decorate


def resolve_stations(stations: np.ndarray | int) -> np.ndarray:
    """Generating stations: ``n`` cosine intervals, or an explicit ascending array from 0 to 1.

    ``n`` must lie in [2, ``MAX_STATIONS``]; the upper limit only guards memory.
    """
    if isinstance(stations, (int, np.integer)):
        if not (2 <= stations <= MAX_STATIONS):
            raise ValueError(
                f"stations: the number of station intervals must be in [2, {MAX_STATIONS}] "
                f"(got {_short(stations)})"
            )
        return cosine_stations(int(stations))
    x = finite_array("stations", stations)
    if x.ndim != 1 or x.size < 3 or x[0] != 0.0 or x[-1] != 1.0 or np.any(np.diff(x) <= 0.0):
        raise ValueError("stations must be finite, ascending from 0 to 1, with at least 3 values")
    return x


def monotonicity_warnings(
    stations: np.ndarray, upper: np.ndarray, lower: np.ndarray
) -> tuple[str, ...]:
    """Warnings for surfaces whose x is not strictly increasing beyond the nose region.

    Design §2.5 requires x to be monotonic on each surface beyond the nose region
    (stations >= :data:`NOSE_REGION`). Normal combination of thickness and camber can violate
    this for extreme parameters ([NASA-TM4741] p. 9: such profiles "are geometrically
    discontinuous and aerodynamically useless"); the geometry is returned as defined, with a
    warning that states the largest reversal (verification VD-06).
    """
    stations, upper, lower = _section_arrays(stations, upper, lower)
    sel = stations >= NOSE_REGION
    out: list[str] = []
    for side, pts in (("upper", upper), ("lower", lower)):
        x = pts[sel, 0]
        if x.size < 2:
            continue
        back = x[:-1] - x[1:]
        if np.any(back >= 0.0):
            i = int(np.argmax(back))
            out.append(
                f"{side} surface x is not monotonic beyond the nose region: x/c decreases by "
                f"{back[i]:.3g} after x/c = {x[i]:.6f} (max x/c on the surface {x.max():.6f}); "
                "design §2.5, NASA TM-4741 p. 9"
            )
    return tuple(out)


def cosine_stations(n: int) -> np.ndarray:
    """``n + 1`` cosine-spaced stations on [0, 1] (dense at both ends).

    Parameters
    ----------
    n
        Number of intervals, an integer in ``[2, MAX_STATIONS]``.
    """
    require_int(2, MAX_STATIONS, n=n)
    return 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, n + 1)))


def combine_normal(
    x: np.ndarray, yt: np.ndarray, yc: np.ndarray, dyc: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Lay a thickness distribution off normal to a mean line.

    ``x_u = x - y_t sin δ``, ``y_u = y_c + y_t cos δ``, ``x_l = x + y_t sin δ``,
    ``y_l = y_c - y_t cos δ`` with ``tan δ = dy_c/dx`` ([NACA-R824] eqs. 1-4 p. 4;
    [NASA-TMX3069] p. 5; [NASA-TM4741] p. 9).

    ``x``, ``yt`` and ``yc`` must be finite. ``dyc`` may be ``±inf``: the a-series mean lines
    have a vertical tangent at x = 0 (and at x = 1 for a = 1), where δ = ±π/2 exactly; NaN is
    rejected (VD-19). All four are 1-D arrays of the same length.

    Returns
    -------
    upper, lower
        ``(n, 2)`` arrays.
    """
    x, yt, yc = finite_array("x", x), finite_array("yt", yt), finite_array("yc", yc)
    dyc = _real_array("dyc", dyc)
    if np.any(np.isnan(dyc)):
        raise ValueError(f"dyc must not be NaN (got {_short(dyc)})")
    if x.ndim != 1:
        raise ValueError(f"x must be a 1-D array of stations (got shape {x.shape})")
    for name, a in (("yt", yt), ("yc", yc), ("dyc", dyc)):
        if a.shape != x.shape:
            raise ValueError(f"{name} must have the shape of x, {x.shape} (got {a.shape})")
    delta = np.arctan(dyc)
    s, c = np.sin(delta), np.cos(delta)
    upper = np.column_stack([x - yt * s, yc + yt * c])
    lower = np.column_stack([x + yt * s, yc - yt * c])
    return upper, lower
