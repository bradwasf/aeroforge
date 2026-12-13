"""Independent verification of PR #35: geometric properties, degenerate inputs and fuzzing.

The IDs (A5.x) refer to the pre-registered table in
validation/reports/airfoil-families-verification.md. Defects found are strict xfails named
VD-nn; the report's defects table describes each one.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import SectionCoordinates


# --------------------------------------------------------------------------------------------
# Geometry helpers (verifier's own)
# --------------------------------------------------------------------------------------------
def closed_polygon(sec: SectionCoordinates) -> np.ndarray:
    """Selig order with the TE closure segment (last lower point -> first upper point)."""
    p = sec.selig()
    return np.vstack([p, p[:1]])


def self_intersections(poly: np.ndarray) -> int:
    """Number of proper crossings between non-adjacent segments of a closed polyline."""
    a, b = poly[:-1], poly[1:]
    n = len(a)

    def orient(p, q, r):
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (
            r[..., 0] - p[..., 0]
        )

    i, j = np.triu_indices(n, k=2)
    keep = ~((i == 0) & (j == n - 1))  # first and last segments share the closing vertex
    i, j = i[keep], j[keep]
    d1 = orient(a[i], b[i], a[j])
    d2 = orient(a[i], b[i], b[j])
    d3 = orient(a[j], b[j], a[i])
    d4 = orient(a[j], b[j], b[i])
    return int(np.sum((d1 * d2 < 0) & (d3 * d4 < 0)))


def monotone_beyond_nose(sec: SectionCoordinates, x_nose: float = 0.05) -> bool:
    """Design §2.5: x strictly increasing on each surface beyond the nose region."""
    ok = True
    for surf in (sec.upper, sec.lower):
        sel = sec.stations >= x_nose
        ok &= bool(np.all(np.diff(surf[sel, 0]) > 0))
    return ok


# --------------------------------------------------------------------------------------------
# A5.1 TE closure
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fam", ["63", "64", "65", "66", "67"])
def test_A5_1_six_series_closed_te(fam: str) -> None:
    for lines in ([], [(1.0, 0.4)], [(0.5, 0.3)]):
        sec = n6.naca6_section(fam, 0.12, lines, stations=80)
        assert sec.te_gap == 0.0


@pytest.mark.parametrize("fam", ["63A", "64A", "65A"])
def test_A5_1_six_a_te_closed_by_mapping_unlike_r903(fam: str) -> None:
    """R903 prints an open 6A TE (0.021 % c, TE radius 0.023 % c). The code closes it.
    Documented: module doc §2.1/§8 and a TM-4741 p. 11 warning on every 6A section."""
    sec = n6.naca6a_section(fam, 0.10, 0.2, stations=80)
    assert sec.te_gap == 0.0
    assert any("0.95" in w for w in sec.warnings)


@pytest.mark.parametrize("t", [0.06, 0.12, 0.21])
def test_A5_1_open_te_of_four_digit_families(t: float) -> None:
    sec = nm.naca4_modified_section(t, 6.0, 0.4, stations=60)
    assert abs(sec.te_gap - 2 * 0.002 * t / 0.2) <= 1e-15
    sec = nm.naca16_section(t, 0.0, stations=60)
    assert abs(sec.te_gap - 2 * 0.002 * t / 0.2) <= 1e-15
    sec = nm.naca5_reflexed_section(f"231{round(100 * t):02d}", stations=60)
    yt1 = t / 0.2 * (0.2969 - 0.1260 - 0.3516 + 0.2843 - 0.1015)
    assert abs(sec.te_gap - 2 * yt1) <= 1e-15


def test_A5_1_A5_2_cambered_sixteen_series_te_is_well_formed() -> None:
    t, cl = 0.12, 0.2
    sec = nm.naca16_section(t, cl, stations=100)
    up, lo = sec.upper[-1], sec.lower[-1]
    # a TE base should be roughly across the chord, not along it
    assert abs(up[0] - lo[0]) <= 0.5 * abs(up[1] - lo[1])
    assert monotone_beyond_nose(sec)


def test_A5_1_cambered_sixteen_series_te_measured() -> None:
    """Records the VD-01 resolution exactly (implementer, fix round): the TE points are
    (1, y_c(1) ± y_t(1)) (naca456's end-station convention), x is monotone on both surfaces, and
    the thickness direction departs from the mean-line normal only over the last
    L = sixteen_te_blend_length(t, c_li) of chord. L was y_t(1) = 0.0012 with the round-1 linear
    blend; in round 2 (VD-11: C2 weight, L the bisected minimum L_min) it was 3.100e-4 here; since
    round 3 (option B, VD-18: L = max(L_min, y_t(1))) it is y_t(1) = 0.0012 again, with L_min still
    3.100e-4."""
    t, cl = 0.12, 0.2
    sec = nm.naca16_section(t, cl, stations=100)
    ytte = 0.002 * t / 0.2
    np.testing.assert_allclose(sec.upper[-1], [1.0, ytte], atol=1e-15)
    np.testing.assert_allclose(sec.lower[-1], [1.0, -ytte], atol=1e-15)
    assert monotone_beyond_nose(sec) and sec.warnings == ()
    assert self_intersections(closed_polygon(sec)) == 0
    length = nm.sixteen_te_blend_length(t, cl)
    # round 1: ytte (0.0012); round 2: 3.100008e-4 (L_min); round 3: max(L_min, ytte) = ytte
    assert length == pytest.approx(ytte, rel=1e-15)
    assert nm.sixteen_te_min_monotone_length(t, cl) == pytest.approx(3.100008e-4, rel=1e-6)
    x = sec.stations
    keep = x <= 1.0 - length  # outside the blend: the exact normal combination (R824 eqs. 1-4)
    yt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)[0]
    yc, dyc = n6.mean_line_a(x, 1.0, cl)
    up, lo = n6.combine_normal(x[keep], yt[keep], yc[keep], dyc[keep])
    np.testing.assert_array_equal(sec.upper[keep], up)
    np.testing.assert_array_equal(sec.lower[keep], lo)


# --------------------------------------------------------------------------------------------
# A5.2 monotone x, A5.3 no self-intersection, A5.4 symmetry
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sec",
    [
        n6.naca6("64-012", stations=120),
        n6.naca6("65-410", stations=120),
        n6.naca6("63-618 a=0.5", stations=120),
        n6.naca6("64A210", stations=120),
        nm.naca_modified("0012-64", stations=120),
        nm.naca_modified("16-009", stations=120),
        nm.naca_modified("23112", stations=120),
        nm.naca_modified("25118", stations=120),
    ],
    ids=lambda s: s.name,
)
def test_A5_2_A5_3_standard_sections(sec: SectionCoordinates) -> None:
    assert monotone_beyond_nose(sec)
    assert self_intersections(closed_polygon(sec)) == 0
    x = closed_polygon(sec)[:-1, 0]
    i = int(np.argmin(x))  # Selig x: decreasing to one minimum, then increasing (strict)
    assert np.all(np.diff(x[: i + 1]) < 0) and np.all(np.diff(x[i:]) > 0)


@pytest.mark.parametrize(
    "sec",
    [
        n6.naca6("66-015", stations=90),
        n6.naca6("63A010", stations=90),
        nm.naca_modified("0009-35", stations=90),
    ],
    ids=lambda s: s.name,
)
def test_A5_4_symmetry_exact(sec: SectionCoordinates) -> None:
    assert np.array_equal(sec.upper[:, 0], sec.lower[:, 0])
    assert np.array_equal(sec.upper[:, 1], -sec.lower[:, 1])


# --------------------------------------------------------------------------------------------
# A5.5 scaling
# --------------------------------------------------------------------------------------------
def test_A5_5_linear_scaling() -> None:
    x = np.linspace(0, 1, 301)
    base = nm.four_digit_modified(0.10, 6.0, 0.4).half_thickness(x)[0]
    for t in (0.03, 0.17, 0.33):
        y = nm.four_digit_modified(t, 6.0, 0.4).half_thickness(x)[0]
        np.testing.assert_allclose(y, base * t / 0.10, rtol=1e-15, atol=1e-17)
    for a in (0.0, 0.5, 1.0):
        y1 = n6.mean_line_a(x[1:-1], a, 0.3)[0]
        y2 = n6.mean_line_a(x[1:-1], a, 0.9)[0]
        np.testing.assert_allclose(y2, 3 * y1, rtol=1e-14, atol=1e-17)
    y1 = n6.mean_line_6a_modified(x, 0.3)[0]
    np.testing.assert_allclose(n6.mean_line_6a_modified(x, 0.9)[0], 3 * y1, rtol=1e-14, atol=1e-17)


# --------------------------------------------------------------------------------------------
# A5.7 leading-edge radius
# --------------------------------------------------------------------------------------------
def _radius_limit(yfun) -> float:
    """R = lim y²/(2x) as x -> 0, extrapolated from x = 1e-8 and 4e-8 (error O(√x))."""
    x1, x2 = 1e-8, 4e-8
    r1 = float(yfun(x1)) ** 2 / (2 * x1)
    r2 = float(yfun(x2)) ** 2 / (2 * x2)
    return 2 * r1 - r2  # Richardson for an error ∝ √x (h doubles in √x)


@pytest.mark.parametrize(("t", "index"), [(0.12, 6.0), (0.09, 3.0), (0.15, 9.0)])
def test_A5_7_four_modified_le_radius(t: float, index: float) -> None:
    f = nm.four_digit_modified(t, index, 0.4)
    r = _radius_limit(lambda x: f.half_thickness(x)[0][0])
    assert abs(r / f.leading_edge_radius - 1) <= 0.01


@pytest.mark.parametrize(("fam", "t"), [("64", 0.10), ("63", 0.18), ("65", 0.08), ("64A", 0.10)])
def test_A5_7_six_series_reported_le_radius(fam: str, t: float) -> None:
    tf = n6.thickness_form(fam, t)
    r = _radius_limit(lambda x: tf.half_thickness(x)[0][0])
    assert abs(r / tf.leading_edge_radius - 1) <= 0.01


# --------------------------------------------------------------------------------------------
# A5.8 degenerate parameters
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "call",
    [
        lambda: n6.thickness_form("64", 0.0),
        lambda: n6.thickness_form("64", 0.4),
        lambda: n6.thickness_form("64", -0.1),
        lambda: n6.thickness_form("64", float("nan")),
        lambda: n6.thickness_form("62", 0.1),
        lambda: n6.mean_line_a(0.5, 1.1, 0.2),
        lambda: n6.mean_line_a(0.5, -0.1, 0.2),
        lambda: n6.mean_line_a(0.5, float("nan"), 0.2),
        lambda: n6.mean_line_a(1.2, 0.5, 0.2),
        lambda: n6.naca6a_section("64", 0.1, 0.2),
        lambda: nm.four_digit_modified(0.0, 6.0, 0.4),
        lambda: nm.four_digit_modified(0.12, 6.0, 0.0),
        lambda: nm.four_digit_modified(0.12, 6.0, 1.0),
        lambda: nm.four_digit_modified(0.12, 6.0, 0.45),
        lambda: nm.four_digit_modified(0.12, 8.5, 0.4),
        lambda: nm.four_digit_modified(0.12, -1.0, 0.4),
        lambda: nm.naca16_section(0.0, 0.2),
        lambda: nm.naca_modified("10112"),
        lambda: nm.naca_modified("0012-07"),
        lambda: parsec.ParsecSurface(0.0, 0.06, -0.4, 0.0, -0.1, 0.01).coefficients(),
        lambda: parsec.ParsecSurface(1.0, 0.06, -0.4, 0.0, -0.1, 0.01).coefficients(),
        lambda: parsec.ParsecSurface(0.4, 0.06, -0.4, 0.0, -0.1, -0.01).coefficients(),
        lambda: bspline.clamped_knots(3, 3),
        lambda: cst.bernstein(0.5, -1),
    ],
)
def test_A5_8_degenerate_inputs_raise_value_error(call) -> None:
    with pytest.raises(ValueError):
        call()


def test_A5_8_degenerate_inputs_handled() -> None:
    """Documented or physically meaningful limits that must return finite geometry."""
    sec = n6.naca6("64-012", stations=40)  # c_li = 0 -> symmetric
    assert np.all(np.isfinite(sec.selig()))
    y, s = n6.mean_line_a(np.array([0.0, 0.5, 1.0]), 0.5, 0.0)
    assert np.all(y == 0) and np.all(s == 0)  # zero lift: flat, 0*inf = 0
    for a in (0.0, 1.0):
        y, _ = n6.mean_line_a(np.array([0.0, 1.0]), a, 0.4)
        assert np.all(y == 0)
    f = nm.four_digit_modified(0.12, 0.0, 0.4)  # I = 0: sharp nose
    assert f.a[0] == 0 and f.leading_edge_radius == 0
    c = cst.CSTAirfoil((0.0, 0.0), (0.0, 0.0))
    assert np.all(c.surfaces(np.linspace(0, 1, 11))[0] == 0)


@pytest.mark.parametrize("cl", [float("nan"), float("inf")])
def test_A5_8_non_finite_design_lift_rejected(cl: float) -> None:
    with pytest.raises(ValueError):
        n6.naca6_section("64", 0.12, [(0.5, cl)], stations=20)


@pytest.mark.parametrize("des", ["23100", "23145", "23199"])
def test_A5_8_reflexed_thickness_range_checked(des: str) -> None:
    with pytest.raises(ValueError):
        nm.naca5_reflexed_section(des, stations=20)


# --------------------------------------------------------------------------------------------
# A5.9 fuzzing within the schema domain
# --------------------------------------------------------------------------------------------
N_FUZZ = 2000
T_GRID = np.round(np.arange(0.02, 0.40, 0.01), 2)  # cache-friendly t/c values in (0, 0.4)


def _check_section(sec: SectionCoordinates) -> dict[str, bool]:
    p = closed_polygon(sec)
    return {
        "finite": bool(np.all(np.isfinite(p))),
        "self_intersection": self_intersections(p) > 0,
        "non_monotone": not monotone_beyond_nose(sec),
    }


def _fuzz(make, rng: np.random.Generator) -> dict[str, int]:
    out = {"ok": 0, "value_error": 0, "nonfinite": 0, "self_intersection": 0, "non_monotone": 0}
    for _ in range(N_FUZZ):
        try:
            sec = make(rng)
        except ValueError:
            out["value_error"] += 1
            continue
        r = _check_section(sec)
        if not r["finite"]:
            out["nonfinite"] += 1
            continue
        out["self_intersection"] += r["self_intersection"]
        out["non_monotone"] += r["non_monotone"]
        out["ok"] += not (r["self_intersection"] or r["non_monotone"])
    return out


def _six(rng):
    fam = str(rng.choice(["63", "64", "65", "66", "67"]))
    lines = [
        (float(rng.uniform(0, 1)), float(rng.uniform(-0.5, 1.5)))
        for _ in range(int(rng.integers(0, 3)))
    ]
    return n6.naca6_section(fam, float(rng.choice(T_GRID)), lines, stations=60)


def _six_a(rng):
    fam = str(rng.choice(["63A", "64A", "65A"]))
    return n6.naca6a_section(
        fam, float(rng.choice(T_GRID)), float(rng.uniform(-0.5, 1.5)), stations=60
    )


def _sixteen(rng):
    return nm.naca16_section(
        float(rng.uniform(0.01, 0.39)), float(rng.uniform(-0.5, 1.5)), stations=60
    )


def _four_mod(rng):
    return nm.naca4_modified_section(
        float(rng.uniform(0.01, 0.39)),
        float(rng.uniform(0, 9)),
        float(rng.choice([0.2, 0.3, 0.4, 0.5, 0.6])),
        stations=60,
    )


def _reflexed(rng):
    return nm.naca5_reflexed_section(
        f"{rng.integers(0, 10)}{rng.integers(2, 6)}1{rng.integers(1, 40):02d}", stations=60
    )


# Fuzz results measured on the first run (counts). They are recorded, not tolerated: a change
# in either direction fails. Analysis in the report §B.5. Updated by the implementer's fix round
# (report, "Implementer resolution of verification"): naca6 and naca16 re-measured after the
# VD-02 and VD-01 fixes; the other three are unchanged.
FUZZ_RECORDED: dict[str, dict[str, int]] = {
    # was 1708 ok / 292 non-finite (VD-02, opposite-sign lines); 0 after the fix
    "naca6": {
        "ok": 2000,
        "value_error": 0,
        "nonfinite": 0,
        "self_intersection": 0,
        "non_monotone": 0,
    },
    "naca6a": {
        "ok": 2000,
        "value_error": 0,
        "nonfinite": 0,
        "self_intersection": 0,
        "non_monotone": 0,
    },
    # was 669 ok / 1331 non-monotone (VD-01, every cambered 16-series section); 0 after the fix
    "naca16": {
        "ok": 2000,
        "value_error": 0,
        "nonfinite": 0,
        "self_intersection": 0,
        "non_monotone": 0,
    },
    # 209 ValueError: le_index in (8, 9), which the schema allows (VD-08)
    "naca4_modified": {
        "ok": 1791,
        "value_error": 209,
        "nonfinite": 0,
        "self_intersection": 0,
        "non_monotone": 0,
    },
    # 36 non-monotone: thick, highly cambered reflexed sections (VD-06 note; they now carry a
    # warning, see test_A5_3_extreme_reflexed_sections_are_non_monotone_with_warning)
    "naca5_reflexed": {
        "ok": 1964,
        "value_error": 0,
        "nonfinite": 0,
        "self_intersection": 0,
        "non_monotone": 36,
    },
}


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "make"),
    [
        ("naca6", _six),
        ("naca6a", _six_a),
        ("naca16", _sixteen),
        ("naca4_modified", _four_mod),
        ("naca5_reflexed", _reflexed),
    ],
)
def test_A5_9_fuzz(name: str, make) -> None:
    with np.errstate(invalid="ignore"):
        res = _fuzz(make, np.random.default_rng(20261210))
    # A5.9 expects nonfinite == 0 everywhere (naca6 failed it before the VD-02 fix). The counts
    # are pinned so any change in either direction is noticed.
    assert res == FUZZ_RECORDED[name], res


@pytest.mark.parametrize(
    "lines", [[(0.5, 0.4), (1.0, -0.1)], [(1.0, 0.4), (1.0, -0.1)], [(0.0, -0.2), (0.8, 0.5)]]
)
def test_A5_8_multiple_mean_lines_of_opposite_sign_are_finite(lines) -> None:
    with np.errstate(invalid="ignore"):
        sec = n6.naca6_section("64", 0.12, lines, stations=40)
    assert np.all(np.isfinite(sec.selig()))


def test_A5_3_no_self_intersection_found_for_naca6_and_6a_extremes() -> None:
    """The verifier expected extreme camber on thick sections to self-intersect (TM-4741 p. 9
    warns of 'geometrically discontinuous' profiles). It did not for these 6/6A extremes. The
    fuzz below records where non-monotone surfaces do occur."""
    for fam, t, lines in (
        ("63", 0.39, [(0.0, 1.5)]),
        ("67", 0.39, [(1.0, 1.5)]),
        ("64", 0.02, [(0.3, 1.5)]),
        ("65", 0.39, [(0.5, -0.5)]),
    ):
        sec = n6.naca6_section(fam, t, lines, stations=120)
        assert self_intersections(closed_polygon(sec)) == 0 and monotone_beyond_nose(sec)
    # 6A at the extreme: no self-intersection, but the upper surface overshoots x = 1 by
    # 1.66e-4 c just ahead of the TE and comes back (closed TE + steep straight-line slope).
    sec = n6.naca6a_section("65A", 0.39, 1.5, stations=120)
    assert self_intersections(closed_polygon(sec)) == 0
    assert not monotone_beyond_nose(sec)
    assert sec.upper[:, 0].max() - 1.0 == pytest.approx(1.6635e-4, abs=1e-8)
    # VD-06 fix: the non-monotone surface is reported, not silent
    assert any("upper surface x is not monotonic" in w for w in sec.warnings)


def test_A5_3_extreme_reflexed_sections_are_non_monotone_with_warning() -> None:
    """Thick, highly cambered reflexed sections (e.g. 82137: c_li = 1.2, t/c = 0.37) have a
    non-monotone surface beyond the nose region. TM-4741 p. 9 acknowledges such profiles. Before
    the fix round the code attached no warning (VD-06); it now reports the largest reversal."""
    sec = nm.naca5_reflexed_section("82137", stations=60)
    assert not monotone_beyond_nose(sec)
    assert any("not monotonic beyond the nose region" in w for w in sec.warnings)
    assert nm.naca5_reflexed_section("23112", stations=60).warnings == ()


def test_A5_cosine_and_explicit_stations_agree() -> None:
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 41)))
    a = n6.naca6("65-210", stations=40)
    b = n6.naca6("65-210", stations=x)
    np.testing.assert_array_equal(a.upper, b.upper)
