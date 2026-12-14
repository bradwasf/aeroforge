"""Round-3 re-check of R6 (report §8 wording and the C_Lα ≈ −C_Zα bound) and of the D5 σ.

Everything is recomputed from data/reference/navion/source-data.json with the verifier's own
algebra (the helpers of ``test_recheck_d5_navion``, verifier code). Tolerances fixed BEFORE
the first run: algebra 1e-12; printed statements to half a unit of the last printed digit.
"""

from __future__ import annotations

import math

import pytest
from test_recheck_d5_navion import SUIT, VAL, X_NP_TEPER, _sig, _x_test, _xnp

ALPHA = 0.1  # rad: the report's stated assumption on trim α
CX = 0.1  # the report's stated (assumed) bound on |C_X|


def _cl(c: str) -> float:
    return VAL[f"ftc.{c}.CL"]["value"]


def _cxa(c: str) -> float:
    return VAL[f"deriv.suit.{c}.CX_alpha"]["value"]


def _report_three_terms(c: str) -> float:
    """The report's three neglected terms, as it states them (C_Z ≈ −C_L)."""
    return _cl(c) * math.sin(ALPHA) + abs(_cxa(c)) * math.sin(ALPHA) + CX * math.cos(ALPHA)


def _shift_mac(c: str, d_cla: float) -> float:
    s = SUIT[c]
    return 100 * abs(s["cm_test"]) * d_cla / s["cla"] ** 2


def test_report_bound_reproduces_from_its_stated_terms() -> None:
    """The §8 bound reproduces from the four terms the report now lists (T1 fix): the printed
    values are the exact bound rounded UP to the printed digit (4.1 % / 7.0 % of C_Lα,
    0.6 / 1.0 %MAC). Before T1 this pinned the three-term 3.5 % / 6.4 % and 0.5 / 0.9."""
    up = lambda x: math.ceil(10 * x - 1e-9) / 10  # noqa: E731
    pct = {c: up(100 * _full_bound(c) / SUIT[c]["cla"]) for c in ("I", "II")}
    assert (pct["I"], pct["II"]) == (4.1, 7.0)
    mac = {c: up(_shift_mac(c, _full_bound(c))) for c in ("I", "II")}
    assert (mac["I"], mac["II"]) == (0.6, 1.0)


def _full_bound(c: str, alpha: float = ALPHA) -> float:
    """All four neglected terms of C_Lα − (−C_Zα): −C_Zα(cos α − 1), C_Z sin α (with
    |C_Z| ≤ C_L cos α + |C_X| sin α ≤ C_L + |C_X| sin α), C_Xα sin α, C_X cos α."""
    s = SUIT[c]
    return (
        s["cla"] * (1 - math.cos(alpha))
        + (_cl(c) + CX * math.sin(alpha)) * math.sin(alpha)
        + abs(_cxa(c)) * math.sin(alpha)
        + CX * math.cos(alpha)
    )


def test_conclusion_holds_with_every_neglected_term_and_a_larger_alpha() -> None:
    gap = {c: 100 * (X_NP_TEPER - _xnp(c)) for c in ("I", "II")}
    for c in ("I", "II"):
        assert _shift_mac(c, _full_bound(c)) < gap[c]
        # even if α equalled the whole angle above zero lift, C_L/C_Lα (0.063 / 0.155 rad)
        a = _cl(c) / SUIT[c]["cla"]
        assert _shift_mac(c, _full_bound(c, max(a, ALPHA))) < gap[c]


def test_d5_sigma_uses_test_cg_c_m_alpha_and_the_report_says_so() -> None:
    sig = {c: 100 * _sig(c, SUIT[c]["cm_test"]) for c in ("I", "II")}
    assert round(sig["I"], 3) == 0.141 and round(sig["II"], 3) == 0.350
    n = {c: 100 * (X_NP_TEPER - _xnp(c)) / sig[c] for c in ("I", "II")}
    assert round(n["I"], 1) == 14.9 and round(n["II"], 1) == 7.4
    # first-order propagation identity (1e-12): x_np = x_test − C_mα,test / C_Lα
    for c in ("I", "II"):
        s = SUIT[c]
        assert _x_test(c) - s["cm_test"] / s["cla"] == pytest.approx(_xnp(c), rel=1e-12)
