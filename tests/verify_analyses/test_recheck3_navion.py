"""Round-3 re-check of R6 (report §8 wording and the C_Lα ≈ −C_Zα bound) and of the D5 σ.

Everything is recomputed from data/reference/navion/source-data.json with the verifier's own
algebra (the helpers of ``test_recheck_d5_navion``, verifier code). Tolerances fixed BEFORE
the first run: algebra 1e-12; printed statements to half a unit of the last printed digit.
"""

from __future__ import annotations

import math
import re

import pytest
from test_recheck_d5_navion import REPORT, SUIT, VAL, X_NP_TEPER, _sig, _x_test, _xnp

ALPHA = 0.1  # rad: the report's stated assumption on trim α
CX = 0.1  # the report's stated (assumed) bound on |C_X|


def _section() -> str:
    sec = REPORT[REPORT.index("Not the C_Lα ≈ −C_Zα approximation") :]
    return sec[: sec.index("Plausible causes")]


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


def test_section_8_states_the_terms_and_sources_the_power_state() -> None:
    sec = _section()
    assert "C_X cos α" in sec and "C_Z sin α" in sec and "C_Xα sin α" in sec
    assert "power on" not in REPORT.lower() and "power-on" not in REPORT.lower()
    for c, txt in (("I", "0.02255 (FTC I)"), ("II", "0.05716 (FTC II)")):
        tc = VAL[f"ftc.{c}.Tc_prime"]["value"]
        assert tc > 0 and f"{tc:.5f}" in txt and txt in REPORT, c
    assert VAL["ftc.I.flap"]["value"] == 0 and "FTC I (flight, flaps 0°)" in REPORT
    assert VAL["ftc.II.flap"]["value"] == 20 and "FTC II (flight, flaps 20°)" in REPORT
    # the inputs the bound quotes are the JSON's
    assert "0.271 / 0.753" in sec and "0.262 / 1.37" in sec
    assert f"{_cl('I'):.3f} / {_cl('II'):.3f}" == "0.271 / 0.753"


def test_report_bound_reproduces_from_its_stated_terms() -> None:
    """3.5 % / 6.4 % of C_Lα and 0.5 / 0.9 %MAC, from the three terms the report lists."""
    pct = {c: 100 * _report_three_terms(c) / SUIT[c]["cla"] for c in ("I", "II")}
    assert round(pct["I"], 1) == 3.5 and round(pct["II"], 1) == 6.4
    mac = {c: _shift_mac(c, _report_three_terms(c)) for c in ("I", "II")}
    assert round(mac["I"], 1) == 0.5 and round(mac["II"], 1) == 0.9
    assert "at most 3.5 % / 6.4 %" in _section() and "0.5 / 0.9 %MAC" in _section()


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


@pytest.mark.xfail(
    strict=True,
    reason="defect T1 (nit, report wording): §8 says C_Lα ≈ −C_Zα neglects 'the last three "
    "terms', but it also replaces cos α by 1 in −C_Zα cos α. That fourth term, |C_Zα|(1 − cos α) "
    "≈ 0.5 % of C_Lα at α = 0.1, is omitted from the bound: with it the bound is 4.0 % / 6.9 % "
    "of C_Lα and 0.6 / 1.0 %MAC, not 3.5 % / 6.4 % and 0.5 / 0.9 (conclusion unchanged)",
)
def test_report_bound_covers_every_neglected_term() -> None:
    sec = _section()
    m = re.search(
        r"at most ([0-9.]+) % / ([0-9.]+) %, which moves x_np by\s+at\s+most\s+"
        r"([0-9.]+) / ([0-9.]+) %MAC",
        sec,
    )
    assert m, sec
    pct_i, pct_ii, mac_i, mac_ii = (float(g) for g in m.groups())
    half = 0.05  # half a unit of the printed digit
    assert pct_i + half >= 100 * _full_bound("I") / SUIT["I"]["cla"]
    assert pct_ii + half >= 100 * _full_bound("II") / SUIT["II"]["cla"]
    assert mac_i + half >= _shift_mac("I", _full_bound("I"))
    assert mac_ii + half >= _shift_mac("II", _full_bound("II"))


def test_d5_sigma_uses_test_cg_c_m_alpha_and_the_report_says_so() -> None:
    sig = {c: 100 * _sig(c, SUIT[c]["cm_test"]) for c in ("I", "II")}
    assert round(sig["I"], 3) == 0.141 and round(sig["II"], 3) == 0.350
    n = {c: 100 * (X_NP_TEPER - _xnp(c)) / sig[c] for c in ("I", "II")}
    assert round(n["I"], 1) == 14.9 and round(n["II"], 1) == 7.4
    assert "| 42.8 | 0.14 | 17.8 |" in REPORT and "| 42.3 | 0.35 | 17.3 |" in REPORT
    assert "(14.9σ / 7.4σ)" in REPORT and "0.14 / 0.35 %MAC" in REPORT
    # first-order propagation identity (1e-12): x_np = x_test − C_mα,test / C_Lα
    for c in ("I", "II"):
        s = SUIT[c]
        assert _x_test(c) - s["cm_test"] / s["cla"] == pytest.approx(_xnp(c), rel=1e-12)
