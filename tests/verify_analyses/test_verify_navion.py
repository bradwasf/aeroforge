"""Independent recomputation of the Navion comparisons in validation/reports/analyses.md §8
from data/reference/navion/source-data.json, plus source-hygiene checks.

Tolerances, fixed BEFORE the first run:

* recomputed numbers vs numbers printed in the report: half a unit of the last printed digit
  (Ixx to 0.5 kg·m², errors to 0.05 %, %MAC values to 0.05 %MAC);
* checks against source tables: propagated printed precision (stated per test);
* unit conversions: exact definitions, 1e-12 relative.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "reference" / "navion" / "source-data.json"
REPORT = ROOT / "validation" / "reports" / "analyses.md"

# exact definitions: ft = 0.3048 m, slug = lbf·s²/ft = 0.45359237·9.80665/0.3048 kg
FT_ = 0.3048
SLUG_ = 0.45359237 * 9.80665 / FT_

DOC = json.loads(DATA.read_text())
V = {v["id"]: v["value"] for v in DOC["values"]}
R_X_LIGHT_GA_1ENG = 0.27  # JSBSim aeromatic++ AeroLightGA (as transcribed by the implementer)


def _report() -> str:
    return REPORT.read_text()


def test_ixx_errors_recomputed_and_honestly_reported() -> None:
    # Suit Table I: b = sqrt(AR·S); I = m (R̄x b/2)²
    b_s = math.sqrt(V["wing.aspect_ratio"] * V["wing.area"])
    est_s = V["mass.gross"] * (R_X_LIGHT_GA_1ENG * b_s / 2) ** 2
    err_s = est_s / V["inertia.Ixx"] - 1
    # Teper Table X-A: slug, ft, slug·ft² as printed
    m_t = V["teper.m"] * SLUG_
    b_t = V["teper.b"] * FT_
    ref_t = V["teper.Ix"] * SLUG_ * FT_**2
    est_t = m_t * (R_X_LIGHT_GA_1ENG * b_t / 2) ** 2
    err_t = est_t / ref_t - 1
    assert round(est_s) == 2516 and round(ref_t) == 1421 and round(est_t) == 2354
    assert 100 * err_s == pytest.approx(44.4, abs=0.05)
    assert 100 * err_t == pytest.approx(65.7, abs=0.05)
    rep = _report()
    # reported, prominent and not tuned away: both errors appear verbatim, nothing claims
    # validation of the inertia estimate
    assert "+44.4 %" in rep and "+65.7 %" in rep
    assert "order-of-magnitude only" in rep
    from aeroforge.analyses.mass_properties import ROSKAM_RADII_AEROMATIC

    assert ROSKAM_RADII_AEROMATIC["light_ga"][1][0] == R_X_LIGHT_GA_1ENG  # not re-tuned


def test_teper_nondimensional_derivatives_use_184_sqft() -> None:
    """Teper's dimensional derivatives are reproduced with S = 184 ft² (Fig. X-1), not 180.

    Stability-axis relations (Teper App. A): M_w = q̄ S c̄ C_mα/(I_y V),
    Z_w = −q̄ S (C_Lα + C_D)/(m V). Printed-precision bound: q̄ 36.8 (±0.14 %), V 176
    (±0.28 %), c̄ 5.7 (±0.88 %), C_mα −0.683 (±0.07 %), I_y 3000 (±0.02 %), m 85.4 (±0.06 %),
    C_Lα 4.44 (±0.11 %) ⇒ worst case 1.4 % (M_w), 0.6 % (Z_w).
    """
    q, vt, c = V["teper.flight.qbar"], V["teper.flight.vt"], V["teper.c"]
    iy, m = V["teper.Iy"], V["teper.m"]
    cma, cla, cd = V["deriv.teper.Cm_alpha"], V["deriv.teper.CL_alpha"], V["deriv.teper.CD"]
    for s, ok in ((V["teper.S_fig"], True), (V["teper.S"], False)):
        mw = q * s * c * cma / (iy * vt)
        zw = -q * s * (cla + cd) / (m * vt)
        e_mw = abs(mw / V["dimderiv.teper.Mw"] - 1)
        e_zw = abs(zw / V["dimderiv.teper.Zw"] - 1)
        assert (e_mw <= 0.014 and e_zw <= 0.006) is ok, (s, e_mw, e_zw)
    assert V["teper.S_fig"] == 184


def test_conflicting_flap20_lateral_values_not_used_as_targets() -> None:
    ids = [
        "deriv.suit.II.Cl_dr",
        "deriv.suit.II.Cn_beta",
        "deriv.suit.II.Cn_r",
        "deriv.suit.II.Cn_dr",
    ]
    conflict = next(c for c in DOC["conflicts"] if "flap-20 lateral" in c["quantity"])
    assert len(conflict["values"]) == 4
    files = [
        *ROOT.glob("python/aeroforge/analyses/**/*.py"),
        *ROOT.glob("tests/test_analyses_*.py"),
        *ROOT.glob("validation/scripts/analyses_*.py"),
        REPORT,
    ]
    for f in files:
        text = f.read_text()
        for i in ids:
            assert i not in text, (f, i)


def _suit_cm_alpha_at_25pct() -> tuple[float, float]:
    """Suit Table VII: '−0.77 / −0.84 corrected to 25% c.g.' (JSON conflicts, transcribed)."""
    c = next(c for c in DOC["conflicts"] if "Suit test CG" in c["quantity"])
    m = re.search(r"-0\.(\d+) / -0\.(\d+) corrected to 25% c\.g\.", " ".join(c["values"]))
    assert m, c
    return -float("0." + m.group(1)), -float("0." + m.group(2))


def test_suit_cm_alpha_correction_implies_test_cg_not_25pct() -> None:
    # moment transfer: Cmα(x) = Cmα(x_test) + CLα (x − x_test)  (x in MAC fractions, x aft)
    cma25, _ = _suit_cm_alpha_at_25pct()
    cla = -V["deriv.suit.I.CZ_alpha"]
    x_test = 0.25 - (cma25 - V["deriv.suit.I.Cm_alpha"]) / cla
    assert x_test == pytest.approx(0.282, abs=0.002)  # printed precision of Cmα (±0.005/4.33)


@pytest.mark.xfail(
    strict=True,
    reason="defect D5: report §8 pairs Suit's Cmα at the (unstated) test CG with x_cg = 25 % "
    "MAC, ignoring source conflict 4; with Cmα corrected to 25 % (Table VII) x_np ≈ 42.8 / 42.3 "
    "%MAC, not 39.5 / 39.4",
)
def test_suit_neutral_point_uses_consistent_cg_reference() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "navion_ref", ROOT / "validation" / "scripts" / "analyses_navion_reference.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = mod.compare()["neutral_point"]
    cma = _suit_cm_alpha_at_25pct()
    for row, cm25, key in zip(rows[:2], cma, ("I", "II"), strict=True):
        cla = -V[f"deriv.suit.{key}.CZ_alpha"]
        x_np = 0.25 - cm25 / cla  # Cmα and x_cg both referenced to 25 % MAC
        # printed precision: Cmα ±0.005 ⇒ x_np ±0.0012 MAC; use 0.002
        assert row["x_np_mac"] == pytest.approx(x_np, abs=0.002), row


# ----------------------------------------------------------------------------- hygiene
@pytest.mark.xfail(
    strict=True,
    reason="defect D10: literal conversion factors / constants outside aeroforge.units and the "
    "core constants (performance.py `100 * 0.3048 / 60`; `g = 9.80665` defaults in "
    "electric.py and rotorcraft/momentum.py)",
)
def test_no_literal_conversion_factors_in_analyses() -> None:
    bad = []
    for f in ROOT.glob("python/aeroforge/analyses/**/*.py"):
        if f.name == "_atmosphere.py":  # defines G0 once (documented stand-in)
            continue
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"0\.3048|9\.80665|0\.45359|4\.44822", line):
                bad.append(f"{f.name}:{n}: {line.strip()}")
    assert bad == []
