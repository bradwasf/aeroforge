"""#202: the Eppler 387 (NASA TM-4062) comparison in XFOIL's model-form flags.

The E387 entries apply only to the E387 (identified by its TM-4062 design ordinates), only with
the compared solver settings, and only at a compared (Re, M) block; the NACA 0012 entries only
to XFOIL's NACA 0012. Pure: no XFOIL build needed (cases are constructed directly).
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers.aero._xfoil_benchmarks import E387_TM4062_LOWER, E387_TM4062_UPPER
from aeroforge.solvers.aero.xfoil import (
    AIRFOIL_E387_TM4062,
    DEFAULTS,
    E387_MODEL_FORM,
    LADSON_MODEL_FORM,
    MODEL_FORM,
    XfoilAdapter,
    XfoilCase,
    airfoil_identity,
    e387_tm4062_coordinates,
    model_form_flags,
    normalise_coordinates,
)

ROOT = Path(__file__).resolve().parents[1]
REF = json.loads((ROOT / "validation/reference/eppler387_tm4062.json").read_text())
OUTSIDE, NOT_BENCH, ALPHA = ("xfoil.outside_benchmark_regime", "xfoil.quantity_not_benchmarked",
                             "xfoil.alpha_outside_benchmarked_range")


def _case(airfoil=None, alpha_deg=(-1.0, 0.0, 2.0), reynolds=200_000.0, mach=0.06,
          **kw) -> XfoilCase:
    if airfoil is None:
        airfoil = ("coords", normalise_coordinates(e387_tm4062_coordinates())[0])
    s = {**DEFAULTS, **kw}
    return XfoilCase(
        airfoil=airfoil, label="test", alpha_deg=np.asarray(alpha_deg, float),
        reynolds=reynolds, mach=mach, n_crit=s["n_crit"], xtr_upper=s["xtr_upper"],
        xtr_lower=s["xtr_lower"], viscous=s["viscous"], npan=s["npan"], bunching=s["bunching"],
        te_le_ratio=s["te_le_ratio"], iter=s["iter"], retry=s["retry"],
        retry_step_deg=s["retry_step_deg"], retry_fine_step_deg=s["retry_fine_step_deg"],
        executable=Path("xfoil"), version="6.99")


def _naca0012_like(n: int) -> np.ndarray:
    """A 2n−1-point NACA 0012 (NACA 4-digit thickness formula), Selig order."""
    x = 0.5 * (1 - np.cos(np.linspace(0.0, math.pi, n)))
    t = 0.6 * (0.2969 * np.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
    return np.vstack([np.c_[x, t][::-1], np.c_[x, -t][1:]])


# ------------------------------------------------------------------ data
def test_embedded_ordinates_are_the_transcribed_ones():
    af = REF["airfoil"]
    assert [list(p) for p in E387_TM4062_UPPER] == af["upper_as_printed"]
    assert [list(p) for p in E387_TM4062_LOWER] == af["lower_as_printed"]
    xy = e387_tm4062_coordinates()
    assert xy.shape == (56, 2) and xy[0, 0] == xy[-1, 0] == 1.0


def test_manifest_lists_both_benchmarks():
    assert XfoilAdapter.manifest.model_form_uncertainty == MODEL_FORM
    assert MODEL_FORM == LADSON_MODEL_FORM + E387_MODEL_FORM
    assert {m.metric for m in E387_MODEL_FORM} == {"cl_alpha", "cl_at_zero_alpha", "cm_mean",
                                                   "cd", "cl_max"}
    blocks = {(b.lo, b.hi) for m in E387_MODEL_FORM for b in m.regime if b.variable == "reynolds"}
    assert blocks == {(1e5, 1e5), (2e5, 2e5), (3e5, 3e5), (4.6e5, 4.6e5)}
    for m in E387_MODEL_FORM:
        assert "TM-4062" in m.benchmark and m.n_cases == 1 and m.rel_error_lo <= m.rel_error_hi
        json.dumps(m.to_json_dict())


# ------------------------------------------------------------------ airfoil identity
def test_identity_of_the_tm4062_ordinates_under_scaling_shift_and_order():
    xy = e387_tm4062_coordinates()
    assert airfoil_identity(("coords", xy)) == AIRFOIL_E387_TM4062
    assert airfoil_identity(("coords", 2.0 * xy + [0.3, -0.1])) == AIRFOIL_E387_TM4062
    assert airfoil_identity(("coords", xy[::-1])) == AIRFOIL_E387_TM4062
    assert airfoil_identity(("naca", "0012")) == "naca0012"


@pytest.mark.parametrize("make", [
    lambda xy: _naca0012_like(28),                                     # another airfoil, 55 pts
    lambda xy: np.vstack([xy[:20], xy[19:20] + np.array([0.0, 2e-5]), xy[21:]]),  # off by 2e-5
    lambda xy: np.vstack([xy[:20], 0.5 * (xy[19:20] + xy[20:21]), xy[20:]]),  # extra point
])
def test_other_coordinates_are_not_the_e387(make):
    assert airfoil_identity(("coords", make(e387_tm4062_coordinates()))) is None


# ------------------------------------------------------------------ flags
def test_e387_inside_a_compared_block():
    flags, applicable = model_form_flags(_case())
    assert [f.code for f in flags] == [NOT_BENCH]
    assert set(flags[0].quantities) == {"cdp", "top_xtr", "bot_xtr"}  # cm was compared
    assert sorted(m.metric for m in applicable) == ["cd", "cl_alpha", "cl_at_zero_alpha",
                                                    "cl_max", "cm_mean"]
    assert all(m in E387_MODEL_FORM for m in applicable)
    flags, _ = model_form_flags(_case(alpha_deg=(0.0, 10.0)))
    (a,) = [f for f in flags if f.code == ALPHA]
    assert set(a.quantities) == {"cl", "cd", "cm"} and "10" in a.message


@pytest.mark.parametrize("change,why", [
    ({"reynolds": 250_000.0}, "Re"),            # between blocks
    ({"mach": 0.0}, "M = 0"),                   # the block's Re at another Mach
    ({"reynolds": 2.0e6, "mach": 0.15}, "Re"),  # Ladson's regime, E387 airfoil
    ({"n_crit": 7.0}, "n_crit"), ({"npan": 200}, "npan"),
])
def test_e387_outside_the_compared_regime(change, why):
    flags, applicable = model_form_flags(_case(**change))
    assert applicable == [] and [f.code for f in flags] == [OUTSIDE]
    assert why in flags[0].message


@pytest.mark.parametrize("airfoil", [("naca", "0012"), ("naca", "4412"),
                                     ("coords", _naca0012_like(28))])
def test_other_airfoils_in_the_e387_regime_get_no_e387_entries(airfoil):
    flags, applicable = model_form_flags(_case(airfoil=airfoil))
    assert applicable == [] and [f.code for f in flags] == [OUTSIDE]
    assert "airfoil" in flags[0].message or "Re" in flags[0].message


def test_naca0012_keeps_its_ladson_entries_only():
    flags, applicable = model_form_flags(_case(airfoil=("naca", "0012"), reynolds=6.0e6,
                                               mach=0.15, alpha_deg=(-4.0, 0.0, 4.0)))
    assert [f.code for f in flags] == [NOT_BENCH]
    assert applicable and all(m in LADSON_MODEL_FORM for m in applicable)
    assert set(flags[0].quantities) == {"cm", "cdp", "top_xtr", "bot_xtr"}


def test_e387_case_from_translate_is_identified():
    """The adapter's own path: coordinates as given in the reference file, normalised by
    translate (skipped without XFOIL, which translate needs)."""
    ad = XfoilAdapter()
    if not ad.detect().available:
        pytest.skip("XFOIL binary not built: run scripts/build_xfoil.sh")
    c = ad.translate({"coordinates": e387_tm4062_coordinates()},
                     {"alpha": [0.0], "reynolds": 460_000, "mach": 0.13})
    assert airfoil_identity(c.airfoil) == AIRFOIL_E387_TM4062
    _, applicable = model_form_flags(replace(c))
    assert {m.metric for m in applicable} == {"cl_alpha", "cl_at_zero_alpha", "cm_mean", "cd",
                                              "cl_max"}
