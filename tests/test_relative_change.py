"""Revision comparison of zero-target diagnostics, independent of any AVL build."""

from __future__ import annotations

import math
import runpy
from pathlib import Path

import pytest

from aeroforge.analyses.nodes.aero_solver import AeroDerivativesNode
from aeroforge.analyses.nodes.flight_dynamics import DynamicStabilityNode, Simulation6DofNode
from aeroforge.server.schemas import OutputDelta
from aeroforge.service.service import _delta


def test_resolution_only_applies_to_outputs_with_a_known_scale() -> None:
    # The iterated solver checks |Cm| <= 1e-8 (aero_solver._TRIM_TOL).
    # Single-step or elevator-free cases have no such stopping criterion.
    assert AeroDerivativesNode.relative_change_floors({"refine_trim": True}) == {"/Cm_trim": 1e-8}
    assert AeroDerivativesNode.relative_change_floors({"refine_trim": False}) == {}
    # The scaled 2-norm is compared with tol_d in aeroforge-dynamics/src/trim.rs.
    assert DynamicStabilityNode.relative_change_floors({}) == {"/trim_residual": 1e-10}
    # One ulp of the unit quaternion norm is 2^-52. Half the 52 fraction
    # bits remain at a defect of 2^-26 since 2^-52 / 2^-26 = 2^-26.
    assert Simulation6DofNode.relative_change_floors({}) == {"/max_quaternion_norm_error": 2.0**-26}
    # Both numbers are exactly representable. Tiny values by themselves
    # do not imply a comparison limit, regardless of their sign.
    a = -(2.0**-80)
    assert _delta(a, 2 * a) == {"delta": a, "rel_delta": -1.0}


@pytest.mark.parametrize("sign", [-1.0, 1.0])
def test_resolution_is_inclusive_and_preserves_absolute_evidence(sign: float) -> None:
    # Synthetic binary scale. Test both neighbours of the cutoff. There
    # is no error allowance for a reporting decision or the signed delta.
    floor = 2.0**-20
    for a in (0.0, sign * math.nextafter(floor, 0), sign * floor):
        b = 1.0
        out = _delta(a, b, floor=floor)
        assert out == {
            "delta": b - a,
            "rel_delta": None,
            "rel_delta_floor": floor,
            "rel_delta_reason": "within_resolution",
        }
        row = OutputDelta(
            path="/residual",
            a=a,
            b=b,
            unit="1",
            provenance_a="solver_output",
            provenance_b="solver_output",
            **out,
        )
        assert OutputDelta.model_validate_json(row.model_dump_json()) == row
    a = sign * math.nextafter(floor, math.inf)
    assert _delta(a, 0.0, floor=floor) == {
        "delta": -a,
        "rel_delta": -sign,
        "rel_delta_floor": floor,
    }


def test_zero_and_overflow_have_distinct_reasons() -> None:
    assert _delta(0.0, 1.0) == {
        "delta": 1.0,
        "rel_delta": None,
        "rel_delta_reason": "zero_baseline",
    }
    assert _delta(math.ulp(0.0), 1.0) == {
        "delta": 1.0,
        "rel_delta": None,
        "rel_delta_reason": "overflow",
    }
    for invalid in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(ValueError, match="finite and positive"):
            _delta(1.0, 1.0, floor=invalid)


def test_speed_audit_rejects_inconsistent_relative_change_decisions() -> None:
    # A different status must fail even with identical absolute values.
    script = Path(__file__).resolve().parents[1] / "validation/scripts/avl_speed_check.py"
    check = runpy.run_path(str(script))
    a = _delta(0.0, 1.0, floor=2.0**-20)
    for key, bad in [("rel_delta_reason", "zero_baseline"), ("rel_delta", 0.0)]:
        issues: list[str] = []
        check["_compare"](a, {**a, key: bad}, "diagnostic", check["DERIVED"], issues)
        assert any(f"diagnostic/{key}" in s for s in issues)
