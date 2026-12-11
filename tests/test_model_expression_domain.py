"""Constraint expressions stay real-valued: a power outside the real domain is a ValueError
(found by Hypothesis in verify_service_recheck_intervals: ``sqrt((a.x) ** 0.5)`` with a
perturbed input below zero raised ``TypeError: must be real number, not complex``)."""

import pytest

from aeroforge.model.aircraft import evaluate_expression


@pytest.mark.parametrize("expr", ["a.x ** 0.5", "sqrt((a.x) ** (0.5))", "(a.x) ** (1 / 3)"])
def test_negative_base_with_fractional_exponent_is_a_value_error(expr):
    with pytest.raises(ValueError, match="not a real number"):
        evaluate_expression(expr, {"a.x": -1.0})


def test_real_powers_are_unchanged():
    assert evaluate_expression("a.x ** 0.5", {"a.x": 4.0}) == 2.0
    assert evaluate_expression("a.x ** 2", {"a.x": -3.0}) == 9.0
    assert evaluate_expression("a.x ** -1", {"a.x": -2.0}) == -0.5
