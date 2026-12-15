"""Pydantic field types for unit-carrying numbers.

``Annotated[float, Q("m")]`` is a float stored in metres that also accepts ``"36 ft"`` or
``{"value": 36, "unit": "ft"}`` at validation time. Its JSON Schema carries ``"unit": "m"``
(and ``"x-dimension"``), so every numeric leaf of the canonical model is self-describing.

:class:`Quantity` is the *generic* form used where the dimension is not fixed by the field
(requirement targets, constraint bounds, gains): it is stored as ``{"value": v, "unit": u}``
with ``u`` the canonical SI symbol of the value's dimension.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import PydanticCustomError, core_schema

from aeroforge.model import units as U
from aeroforge.model.units import Dimension, UnitError

__all__ = [
    "Angle",
    "AngularRate",
    "Area",
    "Bsfc",
    "Density",
    "Energy",
    "Force",
    "Fraction",
    "Length",
    "Mass",
    "MomentOfInertia",
    "NonNegLength",
    "NonNegMass",
    "PosLength",
    "PosMass",
    "Power",
    "Pressure",
    "Q",
    "Quantity",
    "Ratio",
    "Speed",
    "TemperatureDelta",
    "Time",
    "Tsfc",
    "Vec3",
    "Voltage",
    "Volume",
    "parse_unit_expression",
]


# ---------------------------------------------------------------------------------------
# compound unit expressions ("lbf*s^2/ft", "rad/(rad/s)") built from table atoms
# ---------------------------------------------------------------------------------------
_TOKEN = re.compile(r"\s*(?:(\()|(\))|([*/])|(\^\s*[+-]?\d+)|([A-Za-z%°][A-Za-z0-9_%°]*|1))")


def _dim_scale(d: Dimension, k: int) -> Dimension:
    return tuple(e * k for e in d)  # type: ignore[return-value]


def _dim_add(a: Dimension, b: Dimension) -> Dimension:
    return tuple(x + y for x, y in zip(a, b, strict=True))  # type: ignore[return-value]


def parse_unit_expression(expr: str) -> tuple[float, Dimension]:
    """Return ``(factor_to_SI, dimension)`` for a unit symbol or compound expression.

    Exact table symbols (including ones containing ``/`` such as ``"km/h"``) are looked up
    first; otherwise the expression is parsed as products/quotients of table atoms with
    integer powers and parentheses, e.g. ``"lbf*s^2/ft"`` or ``"m^-1*rad"``. At most one
    ``/`` per parenthesis level, and only as the last operator (``kg/m*s`` and ``m/s/s`` are
    rejected as ambiguous).
    """
    s = expr.strip()
    if s in U.UNITS:
        u = U.UNITS[s]
        return u.factor, u.dim
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(s):
        m = _TOKEN.match(s, pos)
        if not m or m.end() == pos:
            raise UnitError(f"unknown unit {expr!r}")
        pos = m.end()
        kinds = ("(", ")", "op", "pow", "atom")
        for kind, g in zip(kinds, m.groups(), strict=True):
            if g is not None:
                tokens.append((kind, g.replace(" ", "")))
                break
    it = iter([*tokens, ("end", "")])
    cur = [next(it)]

    def advance() -> None:
        cur[0] = next(it)

    def term() -> tuple[float, Dimension]:
        kind, val = cur[0]
        if kind == "(":
            advance()
            f, d = expression()
            if cur[0][0] != ")":
                raise UnitError(f"unbalanced parentheses in unit {expr!r}")
            advance()
        elif kind == "atom":
            if val == "1":
                f, d = 1.0, U.DIMENSIONLESS
            else:
                u = U.unit_def(val)
                f, d = u.factor, u.dim
            advance()
        else:
            raise UnitError(f"unknown unit {expr!r}")
        if cur[0][0] == "pow":
            k = int(cur[0][1][1:])
            f, d = f**k, _dim_scale(d, k)
            advance()
        return f, d

    def expression() -> tuple[float, Dimension]:
        f, d = term()
        divided = False
        while cur[0][0] == "op":
            op = cur[0][1]
            if divided:  # "kg/m*s", "m/s/s": precedence is ambiguous to a human reader
                raise UnitError(
                    f"ambiguous unit {expr!r}: nothing may follow a '/' term without "
                    "parentheses, write e.g. 'kg/(m*s)' or 'm/s^2'"
                )
            divided = op == "/"
            advance()
            f2, d2 = term()
            if op == "*":
                f, d = f * f2, _dim_add(d, d2)
            else:
                f, d = f / f2, _dim_add(d, _dim_scale(d2, -1))
        return f, d

    f, d = expression()
    if cur[0][0] != "end":
        raise UnitError(f"unknown unit {expr!r}")
    return f, d


def _parse(raw: Any, expected: Dimension | None) -> tuple[float, Dimension]:
    """Like :func:`units.parse_quantity` but accepts compound unit expressions."""
    if isinstance(raw, dict) and isinstance(raw.get("unit"), str):
        unit = raw["unit"]
        if unit not in U.UNITS:
            factor, dim = parse_unit_expression(unit)
            # same key/number checks as the simple path (extra keys are rejected there)
            value, _ = U.parse_quantity({k: v for k, v in raw.items() if k != "unit"}, None)
            return _check(value * factor, dim, expected, unit)
    if isinstance(raw, str):
        m = U._QTY_RE.match(raw)
        if m and m.group(2) and m.group(2) not in U.UNITS:
            factor, dim = parse_unit_expression(m.group(2))
            value, _ = U.parse_quantity(float(m.group(1)), None)
            return _check(value * factor, dim, expected, m.group(2))
    return U.parse_quantity(raw, expected)


def _check(
    v: float, dim: Dimension, expected: Dimension | None, unit: str
) -> tuple[float, Dimension]:
    if not math.isfinite(v):
        raise UnitError("quantity overflows after unit conversion")
    if expected is not None and dim != expected:
        raise UnitError(
            f"unit {unit!r} has dimension {U.dimension_name(dim)}, "
            f"expected {U.dimension_name(expected)} ({U.si_unit_symbol(expected)})"
        )
    return v, dim


_INPUT_FORMS: list[JsonSchemaValue] = [
    {"type": "number"},
    {"type": "string", "description": "number followed by a unit, e.g. '36 ft'"},
    {
        "type": "object",  # a unit omitted or null means the SI unit
        "properties": {"value": {"type": "number"}, "unit": {"type": ["string", "null"]}},
        "required": ["value"],
        "additionalProperties": False,
    },
]


@lru_cache(maxsize=128)
def _dimension_validator(dim: Dimension) -> Callable[[Any], float]:
    """Share conversion across fields of one dimension. Bounds stay on each field."""
    def validate(v: Any) -> float:
        try:
            return _parse(v, dim)[0]
        except UnitError as e:
            raise PydanticCustomError("unit_error", "{msg}", {"msg": str(e)}) from None

    return validate


@dataclass(frozen=True, slots=True)
class Q:
    """Annotation marking a float field as a quantity stored in SI unit ``unit``."""

    unit: str
    gt: float | None = None
    ge: float | None = None
    lt: float | None = None
    le: float | None = None

    @property
    def dim(self) -> Dimension:
        return parse_unit_expression(self.unit)[1]

    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        factor, dim = parse_unit_expression(self.unit)
        if factor != 1.0:
            raise TypeError(f"Q({self.unit!r}): storage unit must be SI")

        inner = core_schema.float_schema(
            gt=self.gt, ge=self.ge, lt=self.lt, le=self.le, allow_inf_nan=False
        )
        return core_schema.no_info_before_validator_function(_dimension_validator(dim), inner)

    def __get_pydantic_json_schema__(
        self, cs: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        js = handler(cs)
        dim = self.dim
        extra = {"unit": self.unit, "x-dimension": U.dimension_name(dim)}
        if handler.mode == "validation":
            bounds = {k: v for k, v in js.items() if k not in ("type",)}
            return {"anyOf": [{**_INPUT_FORMS[0], **bounds}, *_INPUT_FORMS[1:]], **extra}
        return {**js, **extra}


# --- concrete field types --------------------------------------------------------------
Length = Annotated[float, Q("m")]
PosLength = Annotated[float, Q("m", gt=0.0)]
NonNegLength = Annotated[float, Q("m", ge=0.0)]
Area = Annotated[float, Q("m^2", gt=0.0)]
Volume = Annotated[float, Q("m^3", ge=0.0)]
Mass = Annotated[float, Q("kg")]
PosMass = Annotated[float, Q("kg", gt=0.0)]
NonNegMass = Annotated[float, Q("kg", ge=0.0)]
Time = Annotated[float, Q("s", gt=0.0)]
Angle = Annotated[float, Q("rad")]
AngularRate = Annotated[float, Q("rad/s", gt=0.0)]
Speed = Annotated[float, Q("m/s")]
Force = Annotated[float, Q("N", gt=0.0)]
Power = Annotated[float, Q("W", gt=0.0)]
Pressure = Annotated[float, Q("Pa", gt=0.0)]
Density = Annotated[float, Q("kg/m^3", gt=0.0)]
Energy = Annotated[float, Q("J", gt=0.0)]
MomentOfInertia = Annotated[float, Q("kg*m^2")]
Tsfc = Annotated[float, Q("kg/(N*s)", gt=0.0)]
Bsfc = Annotated[float, Q("kg/J", gt=0.0)]
Voltage = Annotated[float, Q("V", gt=0.0)]
TemperatureDelta = Annotated[float, Q("K")]
Ratio = Annotated[float, Q("1")]
Fraction = Annotated[float, Q("1", ge=0.0, le=1.0)]

Vec3 = tuple[Length, Length, Length]
"""A position in metres, ``[x, y, z]`` in the structural frame (x aft, y right, z up)."""


class Quantity(BaseModel):
    """A value of any dimension, stored in SI with its canonical SI unit symbol.

    Accepts ``"500 nmi"``, ``{"value": 500, "unit": "nmi"}``, the stored form
    ``{"value": 926000.0, "unit": "m"}``, or a bare number (dimensionless).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float
    """Magnitude in the SI unit given by ``unit``."""
    unit: str
    """Canonical SI unit symbol of the value's dimension (e.g. ``"m"``, ``"m/s"``, ``"1"``)."""

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source: Any, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        def validate(v: Any) -> Any:
            if isinstance(v, Quantity):
                return v
            try:
                value, dim = _parse(v, None)
            except UnitError as e:
                raise PydanticCustomError("unit_error", "{msg}", {"msg": str(e)}) from None
            return {"value": value, "unit": U.si_unit_symbol(dim)}

        return core_schema.no_info_before_validator_function(validate, handler(source))

    @classmethod
    def __get_pydantic_json_schema__(
        cls, cs: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # The validation-mode schema describes what the validator above accepts: a bare
        # number, a "<number> <unit>" string, or a {value, unit} object (the stored form).
        # pydantic calls this hook for the model and again for the validator wrapping it, so
        # only the bare object form (a reference to the definition) is replaced: as input,
        # the unit of the object form may be omitted, like a quantity field's.
        js = handler(cs)
        if handler.mode == "validation" and "anyOf" not in js:
            return {"anyOf": list(_INPUT_FORMS)}
        return js

    @property
    def dim(self) -> Dimension:
        """Dimension exponent vector of :attr:`unit`."""
        return parse_unit_expression(self.unit)[1]
