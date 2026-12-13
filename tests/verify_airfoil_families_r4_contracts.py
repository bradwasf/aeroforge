"""Round-4 re-check of VD-16 (extended), the MAX_COUNT cap, VD-17 and the NACA TN 1546 Table II
printed check (report Part E). Expectations and tolerances were committed before these tests
were run (Part E.A, commit a2afe53). Defects are strict xfails that name the defect ID.
"""

from __future__ import annotations

import importlib
import inspect
import math
import pkgutil
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import minimize_scalar
from verify_airfoil_families_r3_contracts import (
    TN1546_16_009,
    TN1546_A1_SLOPE,
    TN1546_A1_Y,
    TN1546_STATIONS,
)
from verify_airfoil_families_r3_te16 import own_mean_line, own_yt
from verify_airfoil_families_r4_routes import COVERED, EXCLUDED, ROUTES, matrix

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline as bs
from aeroforge.airfoil.families import cst
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.families import parsec as pa
from aeroforge.airfoil.types import combine_normal, cosine_stations, monotonicity_warnings

ROOT = Path(__file__).resolve().parents[1]
X = np.linspace(0.05, 0.95, 5)


# ------------------------------------------------------------------------------------------
# V2: route table coverage and the extended probe matrix
# ------------------------------------------------------------------------------------------
def _public_numeric_callables() -> dict[str, set[str]]:
    pkg = importlib.import_module("aeroforge.airfoil.families")
    mods = ["aeroforge.airfoil.types", "aeroforge.airfoil.naca6"] + [
        f"aeroforge.airfoil.families.{m.name}" for m in pkgutil.iter_modules(pkg.__path__)
    ]
    out: dict[str, set[str]] = {}
    for mn in mods:
        m = importlib.import_module(mn)
        names = {
            n for n, o in vars(m).items()
            if not n.startswith("_") and (inspect.isfunction(o) or inspect.isclass(o))
            and o.__module__ == mn
        }  # fmt: skip
        out[mn.rsplit(".", 1)[-1]] = names
    return out


def test_R4_V2_route_table_covers_every_public_numeric_callable() -> None:
    found = _public_numeric_callables()
    assert set(found) == set(COVERED)
    for mod, names in found.items():
        assert names - EXCLUDED == COVERED[mod], mod


# Measured at 0a201d4 (first run): 136 routes x 14-16 bad values = 2124 probes; 300 were not
# "ok" (ValueError naming the slot), all in these 20 routes of 12 callables (VD-19). Every other
# route (116, including all 22 round-3 VD-16 routes) was clean. Kept for the record:
NOT_OK_AT_0A201D4 = {
    "monotonicity_warnings.stations": 16, "monotonicity_warnings.upper": 16,
    "monotonicity_warnings.lower": 16, "cosine_stations.n": 9, "combine_normal.x": 16,
    "combine_normal.yt": 16, "combine_normal.yc": 16, "combine_normal.dyc": 16,
    "NumericalError.value": 16, "SectionCoordinates.stations": 16, "SectionCoordinates.upper": 16,
    "SectionCoordinates.lower": 16, "ThicknessForm.half_thickness.x": 15,
    "ThicknessForm.upper_curve.n": 12, "a0_from_le_index.index": 11,
    "FourDigitModified.half_thickness.x": 15, "k2_over_k1.p": 16, "k2_over_k1.m": 16,
    "te_blend_weight.s": 14, "recover_parameters.coefficients": 16,
}  # fmt: skip
KINDS_AT_0A201D4 = {"leak": 127, "accepted": 101, "unnamed": 37, "nonfinite": 35}
assert sum(NOT_OK_AT_0A201D4.values()) == sum(KINDS_AT_0A201D4.values()) == 300

# VD-19 fixed (issue #43): the 12 callables validate through finite_array / finite_scalar /
# require_int. VD-21 added the public finite_scalar (route finite_scalar.x, 16 probes), so the
# matrix is 137 routes, 2140 probes, and every probe must now be "ok".
# combine_normal.dyc accepts ±inf in an array of the stations' shape by design (the a-series mean
# lines' vertical tangents, δ = ±π/2); the matrix's inf_in probe has the wrong length and is
# rejected by the shape check, and test_airfoil_families_vd19_vd21 covers the ±inf case.


def test_R4_V2_extended_probe_matrix_measured() -> None:
    res = matrix()
    assert len(res) == len(ROUTES) == 137
    assert sum(len(o) for o in res.values()) == 2140
    not_ok = {r: sum(v != "ok" for v in o.values()) for r, o in res.items()}
    assert {r: n for r, n in not_ok.items() if n} == {}
    kinds = Counter(v.split(":")[0] for o in res.values() for v in o.values() if v != "ok")
    assert dict(kinds) == {}


# VD-19 (Minor, fixed for #43): the PR says "every public numeric function in aeroforge.airfoil validates
# through" finite_array, and report §14.2 "every public generator, mean-line, basis and fit
# function". These public callables were not converted (300 of 2124 probes, NOT_OK above). One
# minimal reproducer each; the expected behaviour is a ValueError naming the parameter.
VD19 = {
    "a0_from_le_index(None)": ("index", lambda: nm.a0_from_le_index(None)),  # TypeError
    "k2_over_k1('0.15', 0.2)": ("p", lambda: nm.k2_over_k1("0.15", 0.2)),  # TypeError
    "k2_over_k1(0.15, nan)": ("m", lambda: nm.k2_over_k1(0.15, math.nan)),  # returns nan
    "te_blend_weight(None)": ("s", lambda: nm.te_blend_weight(None)),  # returns (1, 0)
    "te_blend_weight('0.5')": ("s", lambda: nm.te_blend_weight("0.5")),  # converts the string
    "FourDigitModified.half_thickness(None)": (
        "x", lambda: nm.four_digit_modified(0.12).half_thickness(None)),  # returns nan
    "ThicknessForm.half_thickness('0.5')": (
        "x", lambda: n6.thickness_form("64", 0.12).half_thickness("0.5")),  # converts it
    "ThicknessForm.upper_curve(2.5)": (
        "n", lambda: n6.thickness_form("64", 0.12).upper_curve(2.5)),  # TypeError
    "cosine_stations(2.5)": ("n", lambda: cosine_stations(2.5)),  # TypeError
    "combine_normal(None, ...)": ("x", lambda: combine_normal(None, X, X, X)),  # TypeError
    "combine_normal(..., dyc=nan)": ("dyc", lambda: combine_normal(X, X, X, np.full(5, math.nan))),
    "monotonicity_warnings(None, ...)": (
        "stations", lambda: monotonicity_warnings(None, np.c_[X, X], np.c_[X, -X])),
    "recover_parameters(10**400)": ("coefficients", lambda: pa.recover_parameters(10**400)),
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(VD19))
def test_VD19_public_helpers_raise_value_error_naming_the_parameter(case: str) -> None:
    slot, call = VD19[case]
    with pytest.raises(ValueError, match=slot):
        call()


# ------------------------------------------------------------------------------------------
# V3: valid non-float inputs still accepted (and VD-21)
# ------------------------------------------------------------------------------------------
def test_R4_V3_other_real_types_give_the_float_result_in_the_generators() -> None:
    ref = nm.naca16_section(0.12, 0.2, stations=40)
    for v in (np.float64(0.12), np.float32(0.12), Decimal("0.12"), Fraction(3, 25), np.array(0.12)):
        sec = nm.naca16_section(v, 0.2, stations=40)
        assert np.array_equal(sec.upper, nm.naca16_section(float(v), 0.2, stations=40).upper)
    assert np.array_equal(nm.naca16_section(0.12, 0.2, stations=np.int64(40)).upper, ref.upper)
    a = n6.naca6_section("64", Decimal("0.12"), [(Fraction(4, 5), np.float64(0.2))])
    b = n6.naca6_section("64", 0.12, [(0.8, 0.2)])
    assert np.array_equal(a.upper, b.upper)
    a = nm.naca4_modified_section(Fraction(3, 25), np.int64(6), Decimal("0.3"))
    assert np.array_equal(a.upper, nm.naca4_modified_section(0.12, 6.0, 0.3).upper)
    c = cst.CSTAirfoil((Decimal("0.1"), 0.1), (np.float64(-0.1), -0.1), Fraction(1, 1000))
    assert np.array_equal(c.section(np.int64(20)).upper,
                          cst.CSTAirfoil((0.1, 0.1), (-0.1, -0.1), 0.001).section(20).upper)  # fmt: skip
    assert n6.thickness_form("64", 0.12, max_iter=np.int64(60)).thickness == 0.12


PU = (0.35, 0.062, -0.45, 0.0012, -0.18, 0.0145)


@pytest.mark.parametrize("i", range(1, 6))
def test_VD21_parsec_decimal_parameters_evaluate(i: int) -> None:
    """VD-21 (fixed for #44). finite_array accepts Decimal and Fraction (module doc §1, report
    §14.2), and the constructor's require_scalar passed them, but ParsecSurface.coefficients
    built an object array from the raw fields, so evaluation raised UFuncTypeError (z_crest ...
    slope_te) or TypeError (le_radius). The fields are now stored as floats."""
    p = list(PU)
    p[i] = Decimal(str(PU[i]))
    assert pa.ParsecSurface(*p)(0.5) == pytest.approx(pa.ParsecSurface(*PU)(0.5), rel=1e-15)


@pytest.mark.parametrize("v", (Decimal("0.001"), Fraction(1, 1000)), ids=("Decimal", "Fraction"))
def test_VD21_fit_cst_surface_decimal_te_offset(v) -> None:
    got = cst.fit_cst_surface(X, X, 2, te_offset=v)
    assert np.allclose(got.parameters, cst.fit_cst_surface(X, X, 2, te_offset=0.001).parameters)


# ------------------------------------------------------------------------------------------
# V4: the MAX_COUNT = 1e4 cap (and VD-20)
# ------------------------------------------------------------------------------------------
def test_R4_V4_station_counts_are_not_limited_by_max_count() -> None:
    """Station counts go through MAX_STATIONS (1e7), not MAX_COUNT: XFOIL needs <= 299 intervals,
    grid generators a few hundred to a few thousand."""
    for n in (299, 20_000, 1_000_000):
        assert nm.naca16_section(0.12, 0.2, stations=n).upper.shape == (n + 1, 2)
    assert n6.naca6_section("64", 0.12, [(0.8, 0.2)], stations=20_000).upper.shape == (20_001, 2)
    assert bs.BSplineAirfoil(bs.BSplineSurface((0.02, 0.06, 0.05, 0.001)),
                             bs.BSplineSurface((-0.02, -0.04, -0.03, -0.001))
                             ).section(20_000).upper.shape == (20_001, 2)  # fmt: skip
    for fn in (bs.clamped_knots,):
        with pytest.raises(ValueError, match="n_control"):
            fn(10_001, 3)


@pytest.mark.parametrize("order", (1030, 10_000))
def test_VD20_cst_orders_inside_the_cap_are_valid_or_value_error(order: int) -> None:
    """VD-20 (fixed for #44). require_int admits orders up to MAX_COUNT = 1e4, but bernstein
    converted math.comb(order, i) to float, which overflows from order 1030 (comb(1030, 515) >
    1.8e308): OverflowError. Orders above 1000 now use the log form with exact ln K."""
    try:
        b = cst.bernstein(X, order)
    except ValueError:
        return
    assert np.all(np.isfinite(b))


def test_VD20_parsec_basis_high_derivative_is_finite_or_value_error() -> None:
    """VD-20 (fixed for #44). basis(x, derivative=400) returned inf (silent non-finite); the
    true values (~10^1384 at x = 0.05) are beyond the double range, so it now raises."""
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            b = pa.basis(X, 400)
    except ValueError:
        return
    assert np.all(np.isfinite(b))


def test_R4_V4_cst_orders_up_to_1029_are_finite() -> None:
    assert np.all(np.isfinite(cst.bernstein(X, 1029)))


# ------------------------------------------------------------------------------------------
# S1-S3: VD-17, own PARSEC basis (x^(j-1/2)), independent of parsec.py
# ------------------------------------------------------------------------------------------
_E = np.arange(1, 7) - 0.5


def _own_basis(x, k: int = 0) -> np.ndarray:
    x = np.atleast_1d(np.asarray(x, dtype=float))
    c, e = np.ones(6), _E.copy()
    for _ in range(k):
        c, e = c * e, e - 1.0
    return c * x[:, None] ** e


def _own_sensitivity(xc: float) -> tuple[float, int, float]:
    """max over x in [0, 1] and parameters of |ds/dp_i|: (value, parameter index, argmax x)."""
    m = np.vstack([_own_basis(xc)[0], _own_basis(1.0)[0], _own_basis(xc, 1)[0],
                   _own_basis(1.0, 1)[0], _own_basis(xc, 2)[0], np.eye(6)[0]])  # fmt: skip
    mi = np.linalg.inv(m)
    x = np.unique(np.r_[np.linspace(0, 1, 20001), np.logspace(-10, 0, 5000)])
    g = np.abs(_own_basis(x) @ mi)
    best = (0.0, -1, 0.0)
    for i in range(6):
        j = int(g[:, i].argmax())
        lo, hi = x[max(j - 1, 0)], x[min(j + 1, x.size - 1)]
        r = minimize_scalar(lambda t, i=i: -abs((_own_basis(t) @ mi)[0, i]), bounds=(lo, hi),
                            method="bounded", options={"xatol": 1e-14})  # fmt: skip
        v = max(-r.fun, g[j, i])
        if v > best[0]:
            best = (float(v), i, float(r.x))
    return best


# module doc §5 table (4 printed figures; 1.44 to 1 %)
S1 = {0.004: (1.239e7, 1e-3), 0.01: (4.895e5, 1e-3), 0.05: (1.481e3, 1e-3), 0.3: (1.44, 1e-2),
      0.95: (1.621e4, 1e-3)}  # fmt: skip


def test_S1_S2_parsec_sensitivity_table_and_growth() -> None:
    got = {}
    for xc, (doc, rel) in S1.items():
        v, i, xs = _own_sensitivity(xc)
        got[xc] = v
        assert v == pytest.approx(doc, rel=rel), xc
        assert i == 0  # z_crest (row order s(l), s(1), s'(l), s'(1), s''(l), a_1)
        if xc <= 0.05:
            assert xs == pytest.approx(0.64, abs=0.02)  # "near x ≈ 0.64 for small x_crest"
    assert got[0.004] / got[0.01] == pytest.approx(25.3, rel=1e-2)
    assert got[0.01] / got[0.05] == pytest.approx(331, rel=1e-2)
    slope = math.log(got[0.05] / got[0.004]) / math.log(0.05 / 0.004)
    assert -4.0 <= slope <= -3.0  # "about x_crest^-3.5" (measured -3.58)


def test_S3_schema_and_doc_state_the_measured_figures() -> None:
    schema = (ROOT / "docs/contracts/schemas/airfoil_definition-1.schema.json").read_text()
    assert "1.5e3 c at 0.05 and 1.6e4 c at 0.95, and by 4.895e5 c at 0.01" in schema
    doc = (ROOT / "docs/modules/airfoil-geometry.md").read_text()
    assert "| 1.239\u00d710⁷ | **4.895\u00d710⁵** | 1.481\u00d710³ | 1.44 | 1.621\u00d710⁴ |" in doc
    assert "1.2e7" not in schema and "1.2\u00d710⁷" not in doc


# ------------------------------------------------------------------------------------------
# T2 / T3: TN 1546 Table II printed check, own oracle
# ------------------------------------------------------------------------------------------
# The verifier's own reading of the page image (PDF p. 18, rendered at 3x, SHA-256 7c8439ab...);
# equal to the round-3 transcription entry by entry (T2).
OWN_READING_SPOT = {0.6: (0.676, 0.295, 0.40665), 25: (3.812, 4.475, 0.08743),
                    100: (0.090, 0.0, -0.62234)}  # fmt: skip


def test_T2_transcription_spot_entries_match_own_reading() -> None:
    for st, (thk, y, s) in OWN_READING_SPOT.items():
        k = TN1546_STATIONS.index(st)
        assert (TN1546_16_009[k], TN1546_A1_Y[k], TN1546_A1_SLOPE[k]) == (thk, y, s)
    assert len(TN1546_STATIONS) == len(TN1546_16_009) == len(TN1546_A1_Y) == 19


def test_T3_eleven_discrepancies_from_own_formulas() -> None:
    """Own 4-digit-modified 16-009 and own a = 1 closed form; in printed units (0.001 % chord for
    the ordinates, 1e-5 for the slopes). Recorded source discrepancies (SOURCES.md): 11 entries, 0.5-3.1 units;
    thickness about 1.0 and 1.5, a = 1 ordinate about 3, 8 slopes 0.5-1.3."""
    x = np.array(TN1546_STATIONS, dtype=float) / 100
    yt = own_yt(0.09)(x)[0] * 100
    yc, yp = own_mean_line(x, 1.0)
    found = {}
    for name, own, printed, unit in (("thk", yt, TN1546_16_009, 1e-3),
                                     ("y", yc * 100, TN1546_A1_Y, 1e-3),
                                     ("slope", yp, TN1546_A1_SLOPE, 1e-5)):  # fmt: skip
        for k, (o, p) in enumerate(zip(own, printed, strict=True)):
            if name == "slope" and k in (0, 18):
                continue  # the printed end slopes are finite; the formula's are infinite
            u = (o - p) / unit
            if abs(u) > 0.5 + 1e-6:
                found[(name, TN1546_STATIONS[k])] = u
    assert len(found) == 11
    mags = sorted(abs(u) for u in found.values())
    assert mags[0] == pytest.approx(0.521, abs=1e-3) and mags[-1] == pytest.approx(3.126, abs=1e-3)
    assert found[("thk", 0.6)] == pytest.approx(1.0, abs=0.05)
    assert found[("thk", 25)] == pytest.approx(1.46, abs=0.05)
    assert found[("y", 0.6)] == pytest.approx(-3.13, abs=0.05)
    slopes = [abs(u) for (n, _), u in found.items() if n == "slope"]
    assert len(slopes) == 8 and 0.5 <= min(slopes) and max(slopes) <= 1.31
    x0 = 1.0 / (1.0 + math.exp(0.62234 * 4 * math.pi))
    assert x0 == pytest.approx(4.0124e-4, rel=1e-4)
    assert own_mean_line(np.array([x0]), 1.0)[1][0] == pytest.approx(0.62234, rel=1e-12)


def test_T4_sources_entry_matches_the_title_page() -> None:
    """Title page (PDF p. 1): NACA TN No. 1546, 'Aerodynamic Characteristics of 24 NACA 16-Series
    Airfoils at Mach Numbers Between 0.3 and 0.8', W. F. Lindsey, D. B. Stevenson and Bernard N.
    Daley, Langley, September 1948."""
    src = (ROOT / "SOURCES.md").read_text()
    entry = src[src.index("- [NACA-TN1546]") :].split("\n- [", 1)[0]
    flat = " ".join(entry.split())
    assert "W. F. Lindsey, D. B. Stevenson, B. N. Daley" in flat
    assert (
        "*Aerodynamic Characteristics of 24 NACA 16-Series Airfoils at Mach Numbers Between 0.3 and 0.8*"
        in flat
    )
    assert "NACA TN 1546, 1948" in flat and "19930082349" in flat
    assert "7c8439ab42d4ccaa4e744b1bb23dc80a6a539c796dda02b7bc67374493f5ee55" in flat
    assert "0.5\u20133.1 units" in flat and "11 entries" in flat
