"""Unit parsing, dimension checking and exact parity with aeroforge-core/src/units.rs."""

from __future__ import annotations

import ast
import math
import operator
import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aeroforge.model import units as U
from aeroforge.model.quantity import parse_unit_expression

RUST_UNITS = Path(__file__).resolve().parents[1] / "crates" / "aeroforge-core" / "src" / "units.rs"


def _rust_constants() -> dict[str, float]:
    """Evaluate every ``pub const NAME: f64 = expr;`` in units.rs, in source order.

    The expressions are evaluated with IEEE-754 double arithmetic in the same left-to-right
    order Rust uses for const evaluation, so the results are the values Rust compiles in.
    """
    src = RUST_UNITS.read_text(encoding="utf-8")
    env: dict[str, float] = {"PI": math.pi}
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
    }

    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float):
            return float(n.value)
        if isinstance(n, ast.Name):
            return env[n.id]
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            return ops[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        raise AssertionError(f"unsupported Rust const expression node {ast.dump(n)}")

    out: dict[str, float] = {}
    for name, expr in re.findall(r"pub const (\w+): f64 = (.*?);", src, flags=re.S):
        py = expr.replace("std::f64::consts::PI", "PI")
        val = ev(ast.parse(py.strip(), mode="eval"))
        env[name] = val
        out[name] = val
    return out


def test_factors_bit_identical_to_rust_core():
    rust = _rust_constants()
    assert rust, "no constants parsed from units.rs"
    for py_name, rust_name in U.RUST_PARITY.items():
        assert rust_name in rust, f"{rust_name} missing from units.rs"
        # exact equality: both sides are the same IEEE expression; any difference is a bug
        assert getattr(U, py_name) == rust[rust_name], py_name
    # every Rust constant is mirrored (so a new Rust unit cannot drift silently)
    assert set(rust) <= set(U.RUST_PARITY.values())


def test_exact_definitions():
    # NIST SP 811 exact definitions (as encoded in units.rs)
    assert U.to_si(1, "ft") == 0.3048
    assert U.to_si(1, "nmi") == 1852.0
    assert U.to_si(1, "lb") == 0.45359237
    assert U.to_si(1, "kt") == 1852.0 / 3600.0
    assert U.to_si(180, "deg") == pytest.approx(math.pi, rel=1e-15)  # one rounding of pi/180


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("36 ft", 36 * 0.3048),
        ({"value": 36, "unit": "ft"}, 36 * 0.3048),
        ("36ft", 36 * 0.3048),
        (" 1e3 m ", 1000.0),
        (5, 5.0),
        ("5", 5.0),
        ({"value": 2.5}, 2.5),
    ],
)
def test_parse_forms(raw, expected):
    v, dim = U.parse_quantity(raw, U.LENGTH)
    assert v == expected
    assert dim == U.LENGTH


@pytest.mark.parametrize(
    "raw",
    [
        "3 furlong",
        "3 degC",
        "3 kg",
        "abc",
        {"value": 1, "unit": 3},
        {"unit": "m"},
        {"value": 1, "unit": "m", "x": 1},
        float("inf"),
        True,
        "nan m",
    ],
)
def test_rejects(raw):
    with pytest.raises(U.UnitError):
        U.parse_quantity(raw, U.LENGTH)


def test_affine_message():
    with pytest.raises(U.UnitError, match="affine"):
        U.unit_def("degF")


@pytest.mark.parametrize(
    ("expr", "dim"),
    [
        ("lbf*s^2/ft", U.MASS),
        ("rad/(rad/s)", U.TIME),
        ("m^-1*rad", (-1, 0, 0, 0, 0, 1)),
        ("kg*m^2", U.INERTIA),
        ("1/s", U.FREQUENCY),
    ],
)
def test_compound_expressions(expr, dim):
    _, d = parse_unit_expression(expr)
    assert d == dim


def test_compound_slug_equals_slug():
    # slug is defined as lbf*s^2/ft; the compound parse must give the same factor
    f, _ = parse_unit_expression("lbf*s^2/ft")
    assert f == U.SLUG


def test_si_symbols_reparse():
    for dim in [U.LENGTH, U.TSFC, U.BSFC, (-1, 0, 0, 0, 0, 1), (3, -2, 1, 0, 0, 0)]:
        f, d = parse_unit_expression(U.si_unit_symbol(dim))
        assert (f, d) == (1.0, dim)


@given(
    st.floats(min_value=-1e12, max_value=1e12, allow_nan=False),
    st.sampled_from(sorted(U.UNITS)),
)
def test_string_and_object_forms_agree(x, unit):
    a, da = U.parse_quantity({"value": x, "unit": unit}, None)
    b, db = U.parse_quantity(f"{x!r} {unit}", None)
    assert (a, da) == (b, db)
    assert a == x * U.UNITS[unit].factor
