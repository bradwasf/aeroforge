"""Unit registry and unit-aware quantity parsing for the canonical aircraft model.

The model stores every quantity in SI (conventions.md). Users and tools may supply values
in other units, either as ``"36 ft"`` or ``{"value": 36, "unit": "ft"}``; they are converted
exactly at validation time. A plain number is taken to be in the field's SI unit.

Conversion factors are written with *the same floating-point expressions* as
``crates/aeroforge-core/src/units.rs`` (NIST SP 811 (2008) Appendix B exact definitions), so
the Python and Rust factors are bit-identical; ``tests/test_units.py`` asserts this parity by
evaluating the Rust source.

Dimensions are exponent vectors over the base dimensions ``(m, kg, s, K, A, rad)``. Plane
angle is treated as its own dimension (although SI calls it dimensionless) so that an angle
cannot silently be entered where a ratio is expected, and vice versa.

Only multiplicative units are supported. Affine temperature scales (degC, degF) are rejected
with an explicit message: absolute temperatures must be given in K, temperature *differences*
may be given in K or ``delta_degC``/``delta_degF``/``delta_degR``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DIMENSIONLESS",
    "UNITS",
    "Dimension",
    "UnitDef",
    "UnitError",
    "dimension_name",
    "parse_quantity",
    "si_unit_symbol",
    "to_si",
    "unit_def",
]

# --- exact factors (keep the expression forms identical to aeroforge-core/src/units.rs) ---
FT = 0.3048
INCH = 0.0254
NMI = 1852.0
MILE = 1609.344
KNOT = 1852.0 / 3600.0
FPM = 0.3048 / 60.0
LBM = 0.453_592_37
LBF = 0.453_592_37 * 9.806_65
SLUG = LBF / FT
SLUG_FT2 = SLUG * FT * FT
FT2 = FT * FT
PSF = LBF / FT2
PSI = LBF / (INCH * INCH)
HP = 550.0 * FT * LBF
DEG = math.pi / 180.0
HOUR = 3600.0
RANKINE = 5.0 / 9.0
US_GALLON = 231.0 * INCH * INCH * INCH

#: Python name -> Rust constant name in ``aeroforge_core::units`` (used by the parity test).
RUST_PARITY: dict[str, str] = {
    "FT": "FT",
    "INCH": "INCH",
    "NMI": "NMI",
    "MILE": "MILE",
    "KNOT": "KNOT",
    "FPM": "FPM",
    "LBM": "LBM",
    "LBF": "LBF",
    "SLUG": "SLUG",
    "SLUG_FT2": "SLUG_FT2",
    "FT2": "FT2",
    "PSF": "PSF",
    "PSI": "PSI",
    "HP": "HP",
    "DEG": "DEG",
    "HOUR": "HOUR",
    "RANKINE": "RANKINE",
    "US_GALLON": "US_GALLON",
}


class UnitError(ValueError):
    """Unknown unit, malformed quantity, or dimension mismatch."""


Dimension = tuple[int, int, int, int, int, int]
"""Exponents of (m, kg, s, K, A, rad)."""

_BASE = ("m", "kg", "s", "K", "A", "rad")


def _d(m: int = 0, kg: int = 0, s: int = 0, K: int = 0, A: int = 0, rad: int = 0) -> Dimension:
    return (m, kg, s, K, A, rad)


DIMENSIONLESS: Dimension = _d()
LENGTH = _d(m=1)
AREA = _d(m=2)
VOLUME = _d(m=3)
MASS = _d(kg=1)
TIME = _d(s=1)
TEMPERATURE = _d(K=1)
ANGLE = _d(rad=1)
SPEED = _d(m=1, s=-1)
ACCEL = _d(m=1, s=-2)
FORCE = _d(m=1, kg=1, s=-2)
PRESSURE = _d(m=-1, kg=1, s=-2)
ENERGY = _d(m=2, kg=1, s=-2)
POWER = _d(m=2, kg=1, s=-3)
DENSITY = _d(m=-3, kg=1)
INERTIA = _d(m=2, kg=1)
ANGULAR_RATE = _d(s=-1, rad=1)
SPECIFIC_ENERGY = _d(m=2, s=-2)
TSFC = _d(m=-1, s=1)  # kg/(N*s) = s/m
BSFC = _d(m=-2, s=2)  # kg/J = s^2/m^2
VOLTAGE = _d(m=2, kg=1, s=-3, A=-1)
CHARGE = _d(s=1, A=1)
CURRENT = _d(A=1)
FREQUENCY = _d(s=-1)
MASS_FLOW = _d(kg=1, s=-1)
STIFFNESS = _d(kg=1, s=-2)
DAMPING = _d(kg=1, s=-1)  # N*s/m; same dimension as mass flow, named by use

_DIM_NAMES: dict[Dimension, tuple[str, str]] = {
    DIMENSIONLESS: ("dimensionless", "1"),
    LENGTH: ("length", "m"),
    AREA: ("area", "m^2"),
    VOLUME: ("volume", "m^3"),
    MASS: ("mass", "kg"),
    TIME: ("time", "s"),
    TEMPERATURE: ("temperature", "K"),
    ANGLE: ("angle", "rad"),
    SPEED: ("speed", "m/s"),
    ACCEL: ("acceleration", "m/s^2"),
    FORCE: ("force", "N"),
    PRESSURE: ("pressure", "Pa"),
    ENERGY: ("energy", "J"),
    POWER: ("power", "W"),
    DENSITY: ("density", "kg/m^3"),
    INERTIA: ("moment of inertia", "kg*m^2"),
    ANGULAR_RATE: ("angular rate", "rad/s"),
    SPECIFIC_ENERGY: ("specific energy", "J/kg"),
    TSFC: ("thrust-specific fuel consumption", "kg/(N*s)"),
    BSFC: ("brake-specific fuel consumption", "kg/J"),
    VOLTAGE: ("voltage", "V"),
    CHARGE: ("electric charge", "C"),
    CURRENT: ("electric current", "A"),
    FREQUENCY: ("frequency", "1/s"),
    MASS_FLOW: ("mass flow rate", "kg/s"),
    STIFFNESS: ("stiffness", "N/m"),
}


@dataclass(frozen=True, slots=True)
class UnitDef:
    """A multiplicative unit: ``value_SI = value * factor``."""

    symbol: str
    factor: float
    dim: Dimension


def _units() -> dict[str, UnitDef]:
    table: dict[str, tuple[float, Dimension]] = {
        # dimensionless
        "1": (1.0, DIMENSIONLESS),
        "-": (1.0, DIMENSIONLESS),
        "%": (0.01, DIMENSIONLESS),
        # length
        "m": (1.0, LENGTH),
        "mm": (1e-3, LENGTH),
        "cm": (1e-2, LENGTH),
        "km": (1e3, LENGTH),
        "ft": (FT, LENGTH),
        "in": (INCH, LENGTH),
        "nmi": (NMI, LENGTH),
        "mi": (MILE, LENGTH),
        # area
        "m^2": (1.0, AREA),
        "cm^2": (1e-4, AREA),
        "mm^2": (1e-6, AREA),
        "ft^2": (FT2, AREA),
        "in^2": (INCH * INCH, AREA),
        # volume
        "m^3": (1.0, VOLUME),
        "L": (1e-3, VOLUME),
        "gal": (US_GALLON, VOLUME),
        # mass
        "kg": (1.0, MASS),
        "g": (1e-3, MASS),
        "t": (1e3, MASS),
        "lb": (LBM, MASS),
        "slug": (SLUG, MASS),
        # time
        "s": (1.0, TIME),
        "min": (60.0, TIME),
        "h": (HOUR, TIME),
        # temperature (absolute K, and temperature *differences*)
        "K": (1.0, TEMPERATURE),
        "delta_degC": (1.0, TEMPERATURE),
        "delta_degR": (RANKINE, TEMPERATURE),
        "delta_degF": (RANKINE, TEMPERATURE),
        # angle
        "rad": (1.0, ANGLE),
        "deg": (DEG, ANGLE),
        # speed
        "m/s": (1.0, SPEED),
        "km/h": (1e3 / HOUR, SPEED),
        "kt": (KNOT, SPEED),
        "ft/s": (FT, SPEED),
        "ft/min": (FPM, SPEED),
        "mph": (MILE / HOUR, SPEED),
        # acceleration
        "m/s^2": (1.0, ACCEL),
        "ft/s^2": (FT, ACCEL),
        # force
        "N": (1.0, FORCE),
        "kN": (1e3, FORCE),
        "lbf": (LBF, FORCE),
        # pressure / stress
        "Pa": (1.0, PRESSURE),
        "hPa": (1e2, PRESSURE),
        "kPa": (1e3, PRESSURE),
        "MPa": (1e6, PRESSURE),
        "GPa": (1e9, PRESSURE),
        "psf": (PSF, PRESSURE),
        "psi": (PSI, PRESSURE),
        # energy
        "J": (1.0, ENERGY),
        "kJ": (1e3, ENERGY),
        "MJ": (1e6, ENERGY),
        "Wh": (HOUR, ENERGY),
        "kWh": (1e3 * HOUR, ENERGY),
        # power
        "W": (1.0, POWER),
        "kW": (1e3, POWER),
        "hp": (HP, POWER),
        # density
        "kg/m^3": (1.0, DENSITY),
        "kg/L": (1e3, DENSITY),
        "lb/gal": (LBM / US_GALLON, DENSITY),
        # moment of inertia
        "kg*m^2": (1.0, INERTIA),
        "slug*ft^2": (SLUG_FT2, INERTIA),
        # angular rate / rotational speed
        "rad/s": (1.0, ANGULAR_RATE),
        "deg/s": (DEG, ANGULAR_RATE),
        "rpm": (2.0 * math.pi / 60.0, ANGULAR_RATE),
        # specific energy
        "J/kg": (1.0, SPECIFIC_ENERGY),
        "Wh/kg": (HOUR, SPECIFIC_ENERGY),
        "MJ/kg": (1e6, SPECIFIC_ENERGY),
        # fuel consumption
        "kg/(N*s)": (1.0, TSFC),
        "lb/(lbf*h)": (LBM / (LBF * HOUR), TSFC),
        "kg/J": (1.0, BSFC),
        "lb/(hp*h)": (LBM / (HP * HOUR), BSFC),
        "g/kWh": (1e-3 / (1e3 * HOUR), BSFC),
        # electrical
        "V": (1.0, VOLTAGE),
        "A": (1.0, CURRENT),
        "C": (1.0, CHARGE),
        "Ah": (HOUR, CHARGE),
        # frequency
        "1/s": (1.0, FREQUENCY),
        "Hz": (1.0, FREQUENCY),
        # spring stiffness and damping
        "N/m": (1.0, STIFFNESS),
        "kN/m": (1e3, STIFFNESS),
        "lbf/ft": (LBF / FT, STIFFNESS),
        "lbf/in": (LBF / INCH, STIFFNESS),
        "N*s/m": (1.0, DAMPING),
        "lbf*s/ft": (LBF / FT, DAMPING),
        # mass flow
        "kg/s": (1.0, MASS_FLOW),
        "kg/h": (1.0 / HOUR, MASS_FLOW),
        "lb/h": (LBM / HOUR, MASS_FLOW),
    }
    aliases = {
        "lbm": "lb",
        "degree": "deg",
        "degrees": "deg",
        "°": "deg",
        "kts": "kt",
        "knot": "kt",
        "knots": "kt",
        "fpm": "ft/min",
        "sec": "s",
        "hr": "h",
        "ft2": "ft^2",
        "m2": "m^2",
        "m3": "m^3",
        "sq ft": "ft^2",
        "kmh": "km/h",
        "kph": "km/h",
        "mps": "m/s",
        "kg m^2": "kg*m^2",
        "slug ft^2": "slug*ft^2",
        "US gal": "gal",
    }
    out = {sym: UnitDef(sym, f, d) for sym, (f, d) in table.items()}
    for alias, target in aliases.items():
        u = out[target]
        out[alias] = UnitDef(alias, u.factor, u.dim)
    return out


UNITS: dict[str, UnitDef] = _units()
"""All accepted unit symbols (including aliases)."""

_AFFINE = {"degC", "degF", "°C", "°F", "C_abs", "F"}


def unit_def(symbol: str) -> UnitDef:
    """Return the :class:`UnitDef` for ``symbol`` or raise :class:`UnitError`."""
    sym = symbol.strip()
    try:
        return UNITS[sym]
    except KeyError:
        if sym in _AFFINE:
            raise UnitError(
                f"affine temperature unit {sym!r} is not accepted: give absolute temperature in K "
                "or a temperature difference in K / delta_degC / delta_degF"
            ) from None
        raise UnitError(f"unknown unit {sym!r}") from None


def dimension_name(dim: Dimension) -> str:
    """Human-readable name of a dimension (or its exponent form)."""
    if dim in _DIM_NAMES:
        return _DIM_NAMES[dim][0]
    return si_unit_symbol(dim)


def si_unit_symbol(dim: Dimension) -> str:
    """Canonical SI symbol for a dimension (``"m/s"``, ``"N"``…, else an exponent form)."""
    if dim in _DIM_NAMES:
        return _DIM_NAMES[dim][1]
    parts = [f"{b}^{e}" if e != 1 else b for b, e in zip(_BASE, dim, strict=True) if e != 0]
    return "*".join(parts) if parts else "1"


def to_si(value: float, unit: str) -> float:
    """Convert ``value`` given in ``unit`` to SI."""
    return float(value) * unit_def(unit).factor


_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_QTY_RE = re.compile(rf"^\s*({_NUM})\s*(.*?)\s*$")


def _as_number(v: Any) -> float:
    if isinstance(v, bool):
        raise UnitError("a boolean is not a quantity")
    if isinstance(v, int | float):
        f = float(v)
    else:
        raise UnitError(f"expected a number, got {type(v).__name__}")
    if not math.isfinite(f):
        raise UnitError("quantity must be finite")
    return f


def parse_quantity(raw: Any, expected: Dimension | None) -> tuple[float, Dimension]:
    """Parse a quantity input and return ``(value_SI, dimension)``.

    Parameters
    ----------
    raw
        A number (already in the SI unit of ``expected``), a string ``"<number> <unit>"``,
        or a mapping ``{"value": <number>, "unit": "<unit>"}``.
    expected
        Required dimension, or ``None`` to accept any dimension (a bare number is then
        dimensionless).

    Raises
    ------
    UnitError
        Malformed input, unknown unit, non-finite value, or dimension mismatch.
    """
    if isinstance(raw, dict):
        if set(raw) - {"value", "unit"} or "value" not in raw:
            raise UnitError('quantity object must be {"value": <number>, "unit": "<unit>"}')
        value = _as_number(raw["value"])
        unit = raw.get("unit", None)
        if unit is None:
            unit_s = None
        elif isinstance(unit, str):
            unit_s = unit
        else:
            raise UnitError("quantity unit must be a string")
    elif isinstance(raw, str):
        m = _QTY_RE.match(raw)
        if not m:
            raise UnitError(f"cannot parse quantity {raw!r}; expected e.g. '36 ft'")
        value = _as_number(float(m.group(1)))
        unit_s = m.group(2) or None
    else:
        value = _as_number(raw)
        unit_s = None

    if unit_s is None:
        dim = expected if expected is not None else DIMENSIONLESS
        return value, dim
    u = unit_def(unit_s)
    if expected is not None and u.dim != expected:
        raise UnitError(
            f"unit {unit_s!r} has dimension {dimension_name(u.dim)}, "
            f"expected {dimension_name(expected)} ({si_unit_symbol(expected)})"
        )
    out = value * u.factor
    if not math.isfinite(out):
        raise UnitError("quantity overflows after unit conversion")
    return out, u.dim
