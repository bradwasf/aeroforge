"""Report formatting rounds interval ends outward (verification RS3, docs/api.md "Compliance").

Property, checked with exact rationals (``Fraction`` of the printed decimal string and of the
float, no float re-parsing): the printed lower end is ≤ the value and the printed upper end /
half-width is ≥ it, and each is within one unit of the 6th significant digit.
"""

from __future__ import annotations

import math
from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from aeroforge.service.report import _cq, _lo, _up

finite = st.floats(allow_nan=False, allow_infinity=False)


@given(finite)
def test_directed_formatting_brackets_the_exact_value(x):
    lo, hi, exact = Fraction(_lo(x)), Fraction(_up(x)), Fraction(x)
    assert lo <= exact <= hi
    if x != 0:
        ulp6 = Fraction(10) ** (math.floor(math.log10(abs(x))) - 5)
        assert exact - lo <= ulp6 and hi - exact <= ulp6


def test_examples():
    assert (_lo(0.30000000000000004), _up(0.30000000000000004)) == ("0.3", "0.300001")
    assert (_lo(-0.1), _up(-0.1)) == ("-0.100001", "-0.1")
    assert (_lo(12.0), _up(12.0), _lo(0.0)) == ("12", "12", "0")
    assert _up(1234567.0) == "1.23457e+06" and _lo(1234567.0) == "1.23456e+06"
    assert _lo(float("inf")) == "inf"


def test_constraint_line_prints_an_outward_enclosure():
    c = {"value": {"value": 0.1, "uncertainty": 0.20000000000000004, "unit": "1",
                   "interval": [-0.1, 0.30000000000000004]}}
    assert _cq(c, "value") == "0.1 ± 0.200001 1 (enclosure [-0.100001, 0.300001])"
