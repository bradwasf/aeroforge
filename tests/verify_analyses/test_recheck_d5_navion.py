"""Re-check of D5: the Navion neutral-point comparison (validation/reports/analyses.md §8).

Everything is recomputed from data/reference/navion/source-data.json with the verifier's own
algebra; nothing from validation/scripts is imported. Tolerances, fixed BEFORE the first run:
algebra 1e-12; report statements must equal the recomputed values rounded to the digits the
report prints (half a unit of the last printed digit).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "data/reference/navion/source-data.json").read_text())
VAL = {v["id"]: v for v in DATA["values"]}
REPORT = (ROOT / "validation/reports/analyses.md").read_text()


def _sigma(vid: str) -> float:
    return float(re.search(r"Standard deviation printed: ([0-9.]+[0-9])", VAL[vid]["note"])[1])


def _cm25(case: str) -> float:
    m = re.search(
        r"Source also gives (-0\.\d+) 'corrected to 25% c\.g\.'",
        VAL[f"deriv.suit.{case}.Cm_alpha"]["note"],
    )
    return float(m[1])


SUIT = {
    c: {
        "cla": -VAL[f"deriv.suit.{c}.CZ_alpha"]["value"],
        "s_cla": _sigma(f"deriv.suit.{c}.CZ_alpha"),
        "cm_test": VAL[f"deriv.suit.{c}.Cm_alpha"]["value"],
        "s_cm": _sigma(f"deriv.suit.{c}.Cm_alpha"),
        "cm25": _cm25(c),
    }
    for c in ("I", "II")
}
TEPER = {
    "cla": VAL["deriv.teper.CL_alpha"]["value"],
    "cma": VAL["deriv.teper.Cm_alpha"]["value"],
    "xcg": VAL["teper.cg"]["value"] / 100,
}
X_NP_TEPER = TEPER["xcg"] - TEPER["cma"] / TEPER["cla"]


def _xnp(c: str) -> float:
    s = SUIT[c]
    return 0.25 - s["cm25"] / s["cla"]


def _x_test(c: str) -> float:
    # C_mα(x) = C_mα(x_ref) + C_Lα (x − x_ref)/c̄ ⇒ x_test = 0.25 + (C_mα,test − C_mα,25)/C_Lα
    s = SUIT[c]
    return 0.25 + (s["cm_test"] - s["cm25"]) / s["cla"]


def test_neutral_points_and_implied_test_cg() -> None:
    assert round(100 * _xnp("I"), 1) == 42.8 and round(100 * _xnp("II"), 1) == 42.3
    assert round(100 * _x_test("I"), 1) == 28.2 and round(100 * _x_test("II"), 1) == 27.9
    assert round(100 * X_NP_TEPER, 1) == 44.9
    # x_np is reference-invariant: from the test-CG values it is the same point (1e-12)
    for c in ("I", "II"):
        s = SUIT[c]
        assert _x_test(c) - s["cm_test"] / s["cla"] == pytest.approx(_xnp(c), rel=1e-12)
    assert "| 42.8 |" in REPORT and "| 42.3 |" in REPORT and "| 44.9 |" in REPORT
    assert "28.2 / 27.9" in REPORT


def _sig(c: str, cm: float) -> float:
    s = SUIT[c]
    return math.hypot(s["s_cm"] / s["cla"], cm * s["s_cla"] / s["cla"] ** 2)


def test_sigma_and_n_sigma_statements() -> None:
    # Report prints σ 0.14 / 0.39 %MAC using the corrected C_mα in the C_Lα term
    assert round(100 * _sig("I", SUIT["I"]["cm25"]), 2) == 0.14
    assert round(100 * _sig("II", SUIT["II"]["cm25"]), 2) == 0.39
    gaps = {c: X_NP_TEPER - _xnp(c) for c in ("I", "II")}
    assert round(100 * gaps["I"], 1) == 2.1 and round(100 * gaps["II"], 1) == 2.6
    n = {c: gaps[c] / _sig(c, SUIT[c]["cm25"]) for c in gaps}
    assert round(n["I"]) == 15 and round(n["II"]) == 7  # "about 15σ / 7σ"
    # C_mα that would match Teper, and its distance in printed σ ("≈ 15σ / 11σ")
    need = {c: -(X_NP_TEPER - 0.25) * SUIT[c]["cla"] for c in gaps}
    assert round(need["I"], 2) == -0.86 and round(need["II"], 2) == -0.97
    k = {c: (SUIT[c]["cm25"] - need[c]) / SUIT[c]["s_cm"] for c in gaps}
    assert round(k["I"]) == 15 and round(k["II"]) == 11
    # C_Lα lower by "11 % / 13 %"
    cl_need = {c: -SUIT[c]["cm25"] / (X_NP_TEPER - 0.25) for c in gaps}
    assert round(100 * (1 - cl_need["I"] / SUIT["I"]["cla"])) == 11
    assert round(100 * (1 - cl_need["II"] / SUIT["II"]["cla"])) == 13
    # "a C_mα error of 0.09–0.13 (= C_Lα × 2.1–2.6 %MAC)" with Suit's C_Lα
    assert round(SUIT["I"]["cla"] * gaps["I"], 2) == 0.09
    assert round(SUIT["II"]["cla"] * gaps["II"], 2) == 0.13


def test_sigma_propagation_uses_the_correct_c_m_alpha_is_conservative() -> None:
    """x_np = x_test − C_mα,test/C_Lα with x_test fixed, so the C_Lα term of σ(x_np) carries
    C_mα,test, not the corrected value. The report's σ (corrected value) is larger, i.e.
    conservative: 0.392 vs 0.350 %MAC for FTC II (7σ becomes 7.4σ)."""
    for c in ("I", "II"):
        assert _sig(c, SUIT[c]["cm25"]) >= _sig(c, SUIT[c]["cm_test"])
    assert round(100 * _sig("II", SUIT["II"]["cm_test"]), 2) == 0.35


# Round-3 re-check (verify/analyses-r3): the strict xfail for R6 is retired and its second
# assertion re-targeted. R6 asked that the unsupported "power on" label be removed or sourced.
# The old assertion demanded the string "power on" in source-data.json, i.e. accepted only the
# "source it" branch, and only by a wording the transcription of Suit does not contain; it
# could never pass without inventing data. The implementer took the "remove" branch and now
# cites the transcribed thrust coefficients (ftc.I/II.Tc_prime). The re-targeted assertion
# checks exactly that: no unsourced power-state label anywhere in the report, and the power
# claim that remains matches the JSON. The first assertion is unchanged.
def test_report_wording_on_approximation_and_power_state() -> None:
    sec = REPORT[REPORT.index("Not the C_Lα ≈ −C_Zα approximation") :]
    sec = sec[: sec.index("Plausible causes")]
    assert "C_X cos α" in sec
    blob = json.dumps(DATA).lower()
    sourced = "power on" in blob or "power-on" in blob or "power_on" in blob
    assert sourced or not re.search(r"power[ -]on", REPORT, re.IGNORECASE)
    for case in ("I", "II"):
        tc = VAL[f"ftc.{case}.Tc_prime"]["value"]
        assert tc > 0 and f"{tc:.5f} (FTC {case})" in REPORT
