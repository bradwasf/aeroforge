"""Independent verification: unit conversion factors, dimension algebra, rejection.

References
----------
* Exact defining values (used with ``fractions.Fraction``, so the reference is exact):
  ft ≡ 0.3048 m, in ≡ 0.0254 m, mi ≡ 1609.344 m, nmi ≡ 1852 m, lb ≡ 0.45359237 kg,
  g_n ≡ 9.80665 m/s², hp ≡ 550 ft·lbf/s, US gal ≡ 231 in³, °R ≡ 5/9 K, W·h ≡ 3600 J.
  These are the factors NIST SP 811 (2008) Appendix B.8/B.9 prints in **bold** (exact):
  ft 3.048E-01, in 2.54E-02, mi 1.609344E+03, nmi 1.852E+03, ft/min 5.08E-03, W·h 3.6E+03,
  g_n 9.80665E+00 (pages read 2026-12-10, see SOURCES.md [NIST-SP811]).
* NIST SP 811 Appendix B.9 printed (rounded, 7 significant digit) factors, read 2026-12-10:
  knot 5.144 444E-01, lb 4.535 924E-01, lbf 4.448 222E+00, slug 1.459 390E+01,
  lbf/ft² 4.788 026E+01, psi 6.894 757E+03, hp 7.456 999E+02, gal 3.785 412E-03,
  degree 1.745 329E-02, °R 5.555 556E-01, lb/h 1.259 979E-04, lb/(hp·h) 1.689 659E-07.

These tests do NOT compare against units.rs (the implementer's parity test already does).
"""

from __future__ import annotations

import math
from fractions import Fraction as F

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.model import units as U
from aeroforge.model.quantity import Quantity, parse_unit_expression

# exact definitions
FT = F("0.3048")
IN = F("0.0254")
MI = F("1609.344")
NMI = F(1852)
LB = F("0.45359237")
GN = F("9.80665")
LBF = LB * GN
SLUG = LBF / FT  # lbf·s²/ft
HP = 550 * FT * LBF
GAL = 231 * IN**3
H = F(3600)
PI = F(math.pi)  # degree reference uses the same float π (π is not a rational)

EXACT = {
    "ft": FT,
    "in": IN,
    "mi": MI,
    "nmi": NMI,
    "kt": NMI / H,
    "ft/min": FT / 60,
    "ft/s": FT,
    "mph": MI / H,
    "km/h": F(1000) / H,
    "lb": LB,
    "lbf": LBF,
    "slug": SLUG,
    "slug*ft^2": SLUG * FT**2,
    "ft^2": FT**2,
    "in^2": IN**2,
    "psf": LBF / FT**2,
    "psi": LBF / IN**2,
    "hp": HP,
    "gal": GAL,
    "delta_degR": F(5, 9),
    "delta_degF": F(5, 9),
    "Wh": H,
    "kWh": 1000 * H,
    "Ah": H,
    "lb/h": LB / H,
    "lb/gal": LB / GAL,
    "lb/(lbf*h)": LB / (LBF * H),
    "lb/(hp*h)": LB / (HP * H),
    "g/kWh": F(1, 1000) / (1000 * H),
    "lbf/ft": LBF / FT,
    "lbf/in": LBF / IN,
    "lbf*s/ft": LBF / FT,
    "ft/s^2": FT,
    "kg/L": F(1000),
    "L": F(1, 1000),
    "t": F(1000),
    "Wh/kg": H,
}


@pytest.mark.parametrize("sym", sorted(EXACT))
def test_factor_matches_exact_definition(sym):
    # Tolerance: each library factor is a float expression of <= 5 correctly rounded
    # operations on exact decimal inputs, so |rel err| <= ~5 * 2^-53 ≈ 5.6e-16; use 1e-15.
    got = U.unit_def(sym).factor
    want = float(EXACT[sym])
    assert got == pytest.approx(want, rel=1e-15, abs=0), (sym, got, want)


NIST_PRINTED = {  # NIST SP 811 App. B.9, 7 significant digits (rounded unless exact)
    "kt": 5.144444e-01,
    "lb": 4.535924e-01,
    "lbf": 4.448222e00,
    "slug": 1.459390e01,
    "psf": 4.788026e01,
    "psi": 6.894757e03,
    "hp": 7.456999e02,
    "gal": 3.785412e-03,
    "deg": 1.745329e-02,
    "delta_degR": 5.555556e-01,
    "lb/h": 1.259979e-04,
    "lb/(hp*h)": 1.689659e-07,
    "ft": 3.048e-01,
    "in": 2.54e-02,
    "mi": 1.609344e03,
    "nmi": 1.852e03,
    "ft/min": 5.08e-03,
    "Wh": 3.6e03,
}


@pytest.mark.parametrize("sym", sorted(NIST_PRINTED))
def test_factor_matches_nist_printed_value(sym):
    # Tolerance: half a unit in the 7th significant digit of the printed value: 5e-7 relative
    # (slightly generous: 0.5e-6 / mantissa >= 0.5e-6 / 9.99 in the worst case).
    assert U.unit_def(sym).factor == pytest.approx(NIST_PRINTED[sym], rel=5e-7)


def test_angle_units():
    assert U.unit_def("deg").factor == pytest.approx(float(PI / 180), rel=1e-16)
    assert U.unit_def("rpm").factor == pytest.approx(2 * math.pi / 60, rel=1e-16)
    assert U.unit_def("rpm").dim == U.ANGULAR_RATE
    # angle is a separate dimension: cannot be fed where a ratio is expected, nor vice versa
    with pytest.raises(U.UnitError):
        U.parse_quantity("3 deg", U.DIMENSIONLESS)
    with pytest.raises(U.UnitError):
        U.parse_quantity("3 %", U.ANGLE)
    with pytest.raises(U.UnitError):  # Hz is cycles/s without the angle; rotor speed needs rpm
        U.parse_quantity("50 Hz", U.ANGULAR_RATE)
    # lift-curve slope per degree -> per radian multiplies by 180/π
    f, d = parse_unit_expression("1/deg")
    assert d == (0, 0, 0, 0, 0, -1) and f == pytest.approx(180 / math.pi, rel=1e-15)


# --- dimension algebra of compound expressions (independent derivation) -----------------
ATOMS = {  # symbol -> (exact factor, dimension (m, kg, s, K, A, rad))
    "m": (F(1), (1, 0, 0, 0, 0, 0)),
    "ft": (FT, (1, 0, 0, 0, 0, 0)),
    "in": (IN, (1, 0, 0, 0, 0, 0)),
    "kg": (F(1), (0, 1, 0, 0, 0, 0)),
    "lb": (LB, (0, 1, 0, 0, 0, 0)),
    "s": (F(1), (0, 0, 1, 0, 0, 0)),
    "h": (H, (0, 0, 1, 0, 0, 0)),
    "N": (F(1), (1, 1, -2, 0, 0, 0)),
    "lbf": (LBF, (1, 1, -2, 0, 0, 0)),
    "rad": (F(1), (0, 0, 0, 0, 0, 1)),
    "K": (F(1), (0, 0, 0, 1, 0, 0)),
    "A": (F(1), (0, 0, 0, 0, 1, 0)),
}


@settings(max_examples=300, deadline=None)
@given(
    st.lists(
        st.tuples(st.sampled_from(sorted(ATOMS)), st.integers(-3, 3).filter(bool)),
        min_size=1,
        max_size=4,
    )
)
def test_compound_expression_algebra(terms):
    """Build ``a^p*b^q*...`` and compare factor/dimension with exact rational arithmetic."""
    expr = "*".join(f"{a}^{p}" for a, p in terms)
    f_want, d_want = F(1), [0] * 6
    for a, p in terms:
        f, d = ATOMS[a]
        f_want *= f**p
        d_want = [x + p * y for x, y in zip(d_want, d, strict=True)]
    f_got, d_got = parse_unit_expression(expr)
    assert tuple(d_got) == tuple(d_want)
    # Tolerance: up to 12 multiplications / integer powers in float: 1e-14 relative.
    assert f_got == pytest.approx(float(f_want), rel=1e-14)


def test_compound_quotients_and_parentheses():
    for expr, want, dim in [
        ("lbf*s^2/ft", SLUG, (0, 1, 0, 0, 0, 0)),
        ("kg/(N*s)", F(1), U.TSFC),
        ("lb/(lbf*h)", LB / (LBF * H), U.TSFC),
        ("N*m", F(1), U.ENERGY),
        ("ft*lbf", FT * LBF, U.ENERGY),
        ("rad/(rad/s)", F(1), U.TIME),
        ("kg*m^2", F(1), U.INERTIA),
        ("slug*ft^2", SLUG * FT**2, U.INERTIA),
    ]:
        f, d = parse_unit_expression(expr)
        assert d == dim, expr
        assert f == pytest.approx(float(want), rel=1e-15), expr


@pytest.mark.parametrize(
    "bad",
    ["furlong", "m^", "m^1.5", "(m", "m)", "m**2", "kg m", "degC", "°F", "1 0", "", "m//s", "*m"],
)
def test_malformed_or_unknown_units_rejected(bad):
    with pytest.raises(U.UnitError):
        parse_unit_expression(bad)


@pytest.mark.parametrize(
    "raw, dim",
    [
        ("36 kg", U.LENGTH),
        ("nan m", U.LENGTH),
        ("inf m", U.LENGTH),
        ("1e400 m", U.LENGTH),
        ({"value": True, "unit": "m"}, U.LENGTH),
        ({"value": "3", "unit": "m"}, U.LENGTH),
        ({"value": 3, "unit": "m", "extra": 1}, U.LENGTH),
        ("1,000 ft", U.LENGTH),
        ("20 degC", U.TEMPERATURE),
        ("3 m/s", U.ANGULAR_RATE),
    ],
)
def test_parse_quantity_rejects(raw, dim):
    with pytest.raises(U.UnitError):
        U.parse_quantity(raw, dim)


def test_generic_quantity_rejects_overflow_and_extra_keys():
    """Regression (fixed in this branch, quantity.py ``_parse``): the compound-unit path
    skipped the finiteness check and ignored extra keys that the simple path rejects."""
    for raw in (
        "1e308 km*km",
        {"value": 1e308, "unit": "km*km"},
        {"value": 1, "unit": "lbf*s", "x": 1},
    ):
        with pytest.raises(ValueError):
            Quantity.model_validate(raw)


@settings(max_examples=300, deadline=None)
@given(
    st.sampled_from(sorted(U.UNITS)),
    st.floats(min_value=-1e9, max_value=1e9, allow_nan=False).filter(lambda v: abs(v) > 1e-9),
)
def test_round_trip_through_si(sym, v):
    """value -> SI -> value; Tolerance: two roundings, 4.5e-16 relative; use 1e-15."""
    u = U.unit_def(sym)
    si, dim = U.parse_quantity({"value": v, "unit": sym}, None)
    assert dim == u.dim
    assert si / u.factor == pytest.approx(v, rel=1e-15)
    # the generic stored form re-validates to the identical SI value
    q = Quantity.model_validate({"value": v, "unit": sym})
    assert Quantity.model_validate(q.model_dump()).value == q.value


@pytest.mark.xfail(
    strict=True,
    reason="defect (minor): 'kg/m*s' and 'm/s/s' are accepted and silently read "
    "left-to-right as kg·s/m and m/s²; a solidus followed by * or / without parentheses is "
    "ambiguous to a human reader and should be rejected (quantity.py:123-133)",
)
@pytest.mark.parametrize("ambiguous", ["kg/m*s", "m/s/s"])
def test_ambiguous_solidus_rejected(ambiguous):
    with pytest.raises(U.UnitError):
        parse_unit_expression(ambiguous)
