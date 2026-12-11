"""Round-2 re-check of VD-01: the 16-series trailing-edge convention (report, Part C).

Independent of the implementation: the source conventions (TM X-3284 label 330, naca456
``MeanLine6``) are re-implemented here from the listings as read on the page images / source
text, and the blend's one-sided derivatives at x = 1 - L are derived here, not taken from the
code. Expectations and tolerances were committed before these tests were run (C.A.1).
Defects are strict xfails naming the defect ID (C.B, defects table).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import combine_normal, cosine_stations

STANDARD = (20, 60, 100, 200, 400, 1000)


def _w(s):
    """Blend weight and dw/ds as stated in the module doc after round 2 (VD-11): the quintic
    smootherstep 10s^3 - 15s^4 + 6s^5 on [0, 1), 1 beyond (re-implemented here, not imported).
    Round 1 used w = s (linear); the round-1 measurements are kept in comments below."""
    s = np.asarray(s, dtype=float)
    sc = np.clip(s, 0.0, 1.0)
    inside = s < 1.0
    return (np.where(inside, sc**3 * (10 - 15 * sc + 6 * sc * sc), 1.0),
            np.where(inside, 30 * sc * sc * (1 - sc) ** 2, 0.0))  # fmt: skip


def _parts(t: float, cl: float, x: np.ndarray):
    yt, dyt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)
    yc, dyc = n6.mean_line_a(x, 1.0, cl)
    return yt, dyt, yc, dyc


def _convention(t: float, cl: float, x: np.ndarray, kind: str):
    """Thickness laid off by a source's end rule (verifier's own implementation)."""
    yt, _, yc, dyc = _parts(t, cl, x)
    d = dyc.copy()
    if kind == "tmx3284":  # label 330 (A2550, A3010): Z1 = -1e10 at a = 1, x = 1
        d[x == 1.0] = -1e10 * math.copysign(1.0, cl)
    elif kind == "naca456":  # MeanLine6: ym = ymp = 0 for x < 1e-7 or 1 - x < 1e-7
        d[(x < 1e-7) | ((1.0 - x) < 1e-7)] = 0.0
    elif kind != "exact":
        raise KeyError(kind)
    return combine_normal(x, yt, yc, d)


def _monotone(x: np.ndarray, up: np.ndarray, lo: np.ndarray) -> bool:
    sel = x >= 0.05
    return all(bool(np.all(np.diff(p[sel, 0]) > 0.0)) for p in (up, lo))


def _one_sided_tangents(t: float, cl: float, x0: float, length: float):
    """Surface tangent angles (deg) just ahead of and just aft of x0, analytic (own derivation).

    x_u = x - y_t sin(w δ), y_u = y_c + y_t cos(w δ); lower with the signs swapped;
    tan δ = y_c', δ' = y_c''/(1 + y_c'^2), y_c'' = -(c_li/4π)/(x(1-x)); w = 1 ahead of 1 - L and
    w(s), s = (1-x)/L, aft, so w' jumps from 0 to -w_s(1)/L. Round 1 (linear weight) had
    w_s(1) = 1; the C2 weight of round 2 has w_s(1) = 0.
    """
    x = np.array([x0])
    yt, dyt, _, _ = _parts(t, cl, x)
    k = cl / (4.0 * math.pi)
    yp = k * (math.log1p(-x0) - math.log(x0))
    ypp = -k / (x0 * (1.0 - x0))
    d = math.atan(yp)
    dd = ypp / (1.0 + yp * yp)
    out = {}
    for side, sg in (("upper", -1.0), ("lower", 1.0)):
        angles = []
        for wp in (
            0.0,
            -float(_w(np.nextafter(1.0, 0.0))[1]) / length,
        ):  # ahead, aft (w_s at s -> 1-)
            w = 1.0
            de, dde = w * d, wp * d + w * dd
            xp = 1.0 + sg * (dyt[0] * math.sin(de) + yt[0] * math.cos(de) * dde)
            ypr = yp - sg * (dyt[0] * math.cos(de) - yt[0] * math.sin(de) * dde)
            angles.append(math.degrees(math.atan2(ypr, xp)))
        out[side] = angles
    return out


# --------------------------------------------------------------------------------------------
# R1.2 source conventions vs the code's blend
# --------------------------------------------------------------------------------------------
# Measured (C.B.1), recorded: monotone beyond x = 0.05 at n cosine intervals.
CONVENTION_MONOTONE = {
    (0.12, 0.2): {"exact": [True, False, False, False, False, False],
                  "tmx3284": [True, False, False, False, False, False],
                  "naca456": [True, True, True, False, False, False]},
    (0.39, 1.5): {"exact": [True, False, False, False, False, False],
                  "tmx3284": [True, False, False, False, False, False],
                  "naca456": [True, False, False, False, False, False]},
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(CONVENTION_MONOTONE))
def test_R1_2_source_conventions_fold_the_te_and_the_blend_does_not(case) -> None:
    t, cl = case
    got = {k: [] for k in CONVENTION_MONOTONE[case]}
    for n in STANDARD:
        x = cosine_stations(n)
        for kind in got:
            got[kind].append(_monotone(x, *_convention(t, cl, x, kind)))
        sec = nm.naca16_section(t, cl, stations=n)
        assert _monotone(x, sec.upper, sec.lower), (t, cl, n)
    assert got == CONVENTION_MONOTONE[case]


@pytest.mark.parametrize(("t", "cl"), [(0.12, 0.2), (0.39, 1.5), (0.06, -0.5)])
def test_R1_2_te_points_and_gap(t: float, cl: float) -> None:
    yte = 0.002 * t / 0.2
    for n in STANDARD:
        sec = nm.naca16_section(t, cl, stations=n)
        np.testing.assert_allclose(sec.upper[-1], [1.0, yte], rtol=0, atol=1e-15)
        np.testing.assert_allclose(sec.lower[-1], [1.0, -yte], rtol=0, atol=1e-15)
        # the TM X-3284 rule lays it along the chord, naca456's across it (the code's TE points)
        u, _ = _convention(t, cl, sec.stations, "tmx3284")
        assert abs(u[-1, 0] - (1.0 + math.copysign(yte, cl))) <= 1e-12
        u, _ = _convention(t, cl, sec.stations, "naca456")
        np.testing.assert_allclose(u[-1], sec.upper[-1], atol=1e-15)


# --------------------------------------------------------------------------------------------
# R1.3 bit-identity ahead of 1 - L
# --------------------------------------------------------------------------------------------
def test_R1_3_bit_identical_ahead_of_the_blend() -> None:
    rng = np.random.default_rng(20261212)
    for _ in range(200):
        t = float(rng.uniform(0.01, 0.39))
        cl = float(rng.choice([-1, 1]) * rng.uniform(0.01, 1.5))
        if rng.uniform() < 0.5:
            x = cosine_stations(int(rng.integers(10, 1200)))
        else:
            x = np.unique(
                np.concatenate([[0.0, 1.0], rng.uniform(0, 1, 300), 1 - rng.uniform(0, 0.01, 50)])
            )
        sec = nm.naca16_section(t, cl, stations=x)
        keep = x <= 1.0 - nm.sixteen_te_blend_length(t, cl)
        up, lo = _convention(t, cl, x, "exact")
        np.testing.assert_array_equal(sec.upper[keep], up[keep])
        np.testing.assert_array_equal(sec.lower[keep], lo[keep])


# --------------------------------------------------------------------------------------------
# R1.4 displacement from the exact normal combination
# --------------------------------------------------------------------------------------------
def _shift(t: float, cl: float, x: np.ndarray) -> np.ndarray:
    sec = nm.naca16_section(t, cl, stations=x)
    up, lo = _convention(t, cl, x, "exact")
    return np.maximum(np.hypot(*(sec.upper - up).T), np.hypot(*(sec.lower - lo).T))


def _sup_shift(t: float, cl: float) -> tuple[float, float]:
    length = nm.sixteen_te_blend_length(t, cl)
    tail = 1.0 - np.logspace(-16, math.log10(length), 20001)[::-1]
    x = np.unique(np.concatenate([np.linspace(0, 1 - length, 50), tail, [1.0]]))
    s = _shift(t, cl, x)
    return float(s[x < 1.0].max()), float(s[-1])


# Measured (C.B.1): sup over x < 1 and the value at x = 1, where the exact normal (slope -inf)
# puts the points at (1 ± y_t(1), 0) and the blend at (1, ±y_t(1)), i.e. √2·y_t(1).
SHIFT_RECORDED = {(0.12, 0.2): (6.2752e-4, 1.6971e-3), (0.39, 1.5): (4.8638e-3, 5.5154e-3)}
# at cosine stations, excluding x = 1 (where the implementer's round-1 figures came from).
# Round 1 (linear weight, ladder L): 16-212 1.7658e-4 / 2.4245e-4, t 0.39 c_li 1.5
# 3.2663e-3 / 3.7243e-3. Re-measured after the round-2 C2 weight and bisected L (VD-11); the sup
# over x < 1 and the value at x = 1 above do not depend on the weight and are unchanged.
# Round 3 (D-047, VD-18: L = max(L_min, y_t(1))): 16-212 at 200 intervals 1.7552e-4 -> 1.8590e-4
# (its L is now y_t(1) = 0.0012, so the station at 1 - x = 6.2e-5 sits deeper in the blend);
# 1000 intervals and t 0.39 c_li 1.5 (L_min > y_t(1) there, so L is unchanged) are unchanged.
SHIFT_COSINE = {(0.12, 0.2): {200: 1.8590e-4, 1000: 2.4294e-4},
                (0.39, 1.5): {200: 3.4996e-3, 1000: 3.7254e-3}}  # fmt: skip


@pytest.mark.parametrize("case", sorted(SHIFT_RECORDED))
def test_R1_4_displacement_measured(case) -> None:
    t, cl = case
    sup, at1 = _sup_shift(t, cl)
    assert sup == pytest.approx(SHIFT_RECORDED[case][0], rel=1e-4)
    assert at1 == pytest.approx(SHIFT_RECORDED[case][1], rel=1e-4)
    assert at1 == pytest.approx(math.sqrt(2) * 0.002 * t / 0.2, rel=1e-12)
    for n, v in SHIFT_COSINE[case].items():
        assert float(_shift(t, cl, cosine_stations(n))[:-1].max()) == pytest.approx(v, rel=1e-4)


# The documented figures (module doc §3.1 and §8, report §13 after VD-12): the largest shift is
# at x = 1 itself, sqrt(2) y_t(1); the sup over x < 1 is stated separately. Round 1 documented
# 2.4e-4 c (16-212) and 3.3e-3 c, values at particular cosine station sets with x = 1 excluded;
# this test held those figures and failed (VD-12 strict xfail). Only the figures were updated.
DOC_SHIFT = {(0.12, 0.2): (6.28e-4, 1.70e-3), (0.39, 1.5): (4.86e-3, 5.52e-3)}


def test_R1_4_documented_displacement_bounds_hold() -> None:
    for (t, cl), (doc_sup, doc_max) in DOC_SHIFT.items():
        sup, at1 = _sup_shift(t, cl)
        assert sup <= doc_sup * 1.05
        assert max(sup, at1) <= doc_max * 1.05


# --------------------------------------------------------------------------------------------
# R1.5 L against the true infimum of the same monotonicity criterion
# --------------------------------------------------------------------------------------------
# the code's own floor (1 - x >= 1e-13, sixteen_te_blend_length docstring)
_GRID = np.unique(
    np.concatenate([1 - np.logspace(-13, math.log10(0.95), 60000), np.linspace(0.05, 1, 4001)[:-1]])
)
_GRID_BELOW = 1 - np.logspace(-15.95, -13, 5000)  # 1 - x from 1.1e-16 to 1e-13


def _min_xprime(t: float, cl: float, length: float, x: np.ndarray) -> float:
    yt, dyt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)
    k = cl / (4 * math.pi)
    yp = k * (np.log1p(-x) - np.log(x))
    d = np.arctan(yp)
    dd = (-k / (x * (1 - x))) / (1 + yp * yp)
    w, ws = _w((1 - x) / length)
    de, dde = w * d, -ws / length * d + w * dd
    s, c = np.sin(de), np.cos(de)
    return float(min(np.min(1 - dyt * s - yt * c * dde), np.min(1 + dyt * s + yt * c * dde)))


def _criterion(t: float, cl: float, length: float) -> bool:
    return _min_xprime(t, cl, length, _GRID) > 0.0


# Measured: L*/L, L* the bisected infimum of the verifier's criterion (x' > 0 on _GRID) with the
# round-2 C2 weight. Round 1 (linear weight, L from the ladder y_t(1)·1.1^k) measured 0.2263,
# 0.4316, 0.8559, 0.9686, 0.9434, 0.8559 and 0.9598 (Note N-6: up to 4.4 times too long). Since
# round 2 L is bisected per section with x' >= 1e-3 (module doc §3.1), so L* is just below L.
# Round 3 (D-047): the blend uses max(L_min, y_t(1)); the bisected minimum is
# sixteen_te_min_monotone_length, which this test now measures (values unchanged).
L_RATIO = {(0.12, 0.1): 0.9991, (0.12, 0.2): 0.9991, (0.12, 0.5): 0.9990, (0.12, 1.5): 0.9988,
           (0.39, 1.5): 0.9978, (0.02, -0.5): 0.9991, (0.12, 1.0): 0.9989}  # fmt: skip


@pytest.mark.parametrize("case", sorted(L_RATIO))
def test_R1_5_blend_length_against_infimum(case) -> None:
    t, cl = case
    length = nm.sixteen_te_min_monotone_length(t, cl)
    assert nm.sixteen_te_blend_length(t, cl) == max(
        length, nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness
    )
    assert _criterion(t, cl, length)
    lo, hi = 1e-7, length
    for _ in range(50):
        mid = math.sqrt(lo * hi)
        lo, hi = (lo, mid) if _criterion(t, cl, mid) else (mid, hi)
    assert hi / length == pytest.approx(L_RATIO[case], abs=2e-3)


# Measured: below the code's grid floor (1 - x < 1e-13). Round 1 (linear weight): 0.4828, 0.0419,
# -0.0189, -0.0073 (Note N-2: x' dipped below 0 within 1 - x < ~1e-15). With the C2 weight
# w ~ 10 s^3 near the TE the blend term vanishes there and x' -> 1.
BELOW_FLOOR = {(0.12, 0.2): 1.0, (0.12, 0.5): 1.0, (0.12, 1.0): 1.0, (0.12, 1.5): 1.0}


@pytest.mark.parametrize("case", sorted(BELOW_FLOOR))
def test_R1_5_analytic_criterion_below_the_grid_floor_measured(case) -> None:
    t, cl = case
    m = _min_xprime(t, cl, nm.sixteen_te_blend_length(t, cl), _GRID_BELOW)
    assert m == pytest.approx(BELOW_FLOOR[case], abs=2e-4)


# --------------------------------------------------------------------------------------------
# R1.6 dense monotonicity
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t", [0.02, 0.12, 0.39])
@pytest.mark.parametrize("cl", [-1.5, -0.5, -0.1, 0.1, 0.5, 1.5])
def test_R1_6_monotone_at_dense_stations_down_to_one_ulp_scale(t: float, cl: float) -> None:
    """Strictly increasing for station gaps >= 1e-12; at gaps of 1-2 ulp near x = 1 the computed
    x can be *equal* (never smaller): x_u' is about 0.5 there, so the step is below half an ulp
    (Note, C.B.1)."""
    tail = 1 - np.logspace(-15, math.log10(0.95), 100000)
    x = np.unique(np.concatenate([cosine_stations(1000), tail]))
    sec = nm.naca16_section(t, cl, stations=x)
    sel = x >= 0.05
    for p in (sec.upper, sec.lower):
        dx = np.diff(p[sel, 0])
        assert np.all(dx >= 0.0)  # never decreasing
        gaps = np.diff(x[sel])
        assert np.all(dx[gaps >= 1e-12] > 0.0)  # strictly increasing at resolvable spacing


# --------------------------------------------------------------------------------------------
# R1.7 continuity at 1 - L, R1.8 TE angle
# --------------------------------------------------------------------------------------------
def test_R1_7_c0_at_the_blend_start() -> None:
    for t, cl in ((0.12, 0.2), (0.39, 1.5), (0.06, -0.5)):
        x0 = 1.0 - nm.sixteen_te_blend_length(t, cl)
        x = np.array([0.0, np.nextafter(x0, 0.0), x0, np.nextafter(x0, 1.0), 1.0])
        sec = nm.naca16_section(t, cl, stations=x)
        for p in (sec.upper, sec.lower):
            assert np.max(np.abs(np.diff(p[1:4], axis=0))) <= 1e-15


# Measured: tangent-angle jump at x = 1 - L in degrees (upper, lower), analytic and confirmed by
# finite differences of the code's own output. Round 1 (linear weight): (2.192, 1.835),
# (10.978, 4.703), (12.862, 27.733), (0.413, 0.333) (VD-11). Round 2 (C2 weight): none; the
# finite-difference residual at h = 1e-7 is <= 1.3e-3 deg and falls in proportion to h.
KINK_RECORDED = {(0.12, 0.2): (0.0, 0.0), (0.12, 1.5): (0.0, 0.0),
                 (0.30, -1.5): (0.0, 0.0), (0.02, 0.2): (0.0, 0.0)}  # fmt: skip


@pytest.mark.parametrize("case", sorted(KINK_RECORDED))
def test_R1_7_tangent_jump_at_blend_start_measured(case) -> None:
    t, cl = case
    length = nm.sixteen_te_blend_length(t, cl)
    tang = _one_sided_tangents(t, cl, 1.0 - length, length)
    jumps = tuple(abs(a - b) for a, b in (tang["upper"], tang["lower"]))
    assert jumps == pytest.approx(KINK_RECORDED[case], abs=2e-3)
    # finite differences of the code's own coordinates agree
    h = 1e-7
    x0 = 1.0 - length
    x = np.array([0.0, x0 - h, x0, x0 + h, 1.0])
    sec = nm.naca16_section(t, cl, stations=x)
    for p, j in zip((sec.upper, sec.lower), jumps, strict=True):
        a1 = math.degrees(math.atan2(*(p[2] - p[1])[::-1]))
        a2 = math.degrees(math.atan2(*(p[3] - p[2])[::-1]))
        assert abs(a2 - a1) == pytest.approx(j, abs=0.01)


def test_R1_7_blend_is_c1_within_one_degree_on_16_212() -> None:
    length = nm.sixteen_te_blend_length(0.12, 0.2)
    tang = _one_sided_tangents(0.12, 0.2, 1.0 - length, length)
    assert max(abs(a - b) for a, b in tang.values()) < 1.0
    # and on the code's own coordinates (one-sided differences, h = 1e-7), not only the model
    x0, h = 1.0 - length, 1e-7
    sec = nm.naca16_section(0.12, 0.2, stations=np.array([0.0, x0 - h, x0, x0 + h, 1.0]))
    for p in (sec.upper, sec.lower):
        a1 = math.degrees(math.atan2(*(p[2] - p[1])[::-1]))
        a2 = math.degrees(math.atan2(*(p[3] - p[2])[::-1]))
        assert abs(a2 - a1) < 1.0


def _te_angle(sec) -> float:
    tu = sec.upper[-1] - sec.upper[-2]
    tl = sec.lower[-1] - sec.lower[-2]
    return math.degrees(abs(math.atan2(tu[1], tu[0]) - math.atan2(tl[1], tl[0])))


# Measured: last-panel included TE angle (deg) at n cosine intervals. Round 1 (linear weight,
# ladder L): 16-212 30.866 / 32.735 / 33.318 / 34.854 and 16-512 30.634 / 39.535 / 41.968 /
# 47.197. Round 2 (C2 weight, L = L_min): 16-212 30.866 / 49.804 / 33.719 / 29.889 and 16-512
# 30.634 / 40.697 / 28.240 / 24.431. Round 3 (D-047, L = max(L_min, y_t(1))) below.
TE_ANGLE = {0.0: {20: 30.910, 100: 31.167, 200: 31.176, 1000: 31.178},
            0.2: {20: 30.866, 100: 31.162, 200: 30.455, 1000: 29.880},
            0.5: {20: 30.634, 100: 31.038, 200: 27.150, 1000: 24.427}}  # fmt: skip


def test_R1_8_te_angle_measured() -> None:
    for cl, row in TE_ANGLE.items():
        for n, v in row.items():
            assert _te_angle(nm.naca16_section(0.12, cl, stations=n)) == pytest.approx(v, abs=1e-3)


@pytest.mark.xfail(
    strict=True,
    reason="R1.8 residual (known limitation, D-047): with L = max(L_min, y_t(1)) 16-212 is "
    "within -4.2 % at 100-1000 intervals, but 16-512 is -12.9 % at 200 and -21.7 % at 1000. "
    "The fine-spacing shrinkage is the a = 1 mean line's own: its slope diverges at x = 1, and "
    "no constant thickness direction over the last panel gives more than 27.4 deg (-12 %) for "
    "16-512 at 1000 intervals (report §13-§14). Round 2 (L = L_min): 16-212 +59.8 % at 100, "
    "16-512 -21.6 % at 1000; round 1: 16-212 +11.8 %, 16-512 +51 % at 1000",
)
def test_R1_8_te_angle_within_ten_percent_of_uncambered() -> None:
    for n in (100, 200, 1000):
        ref = _te_angle(nm.naca16_section(0.12, 0.0, stations=n))
        for cl in (0.2, 0.5):
            assert abs(_te_angle(nm.naca16_section(0.12, cl, stations=n)) / ref - 1) <= 0.10


# --------------------------------------------------------------------------------------------
# R1.2 recommendation evidence: a C1 (smoothstep) weight is also monotone with a similar L
# --------------------------------------------------------------------------------------------
def _smoothstep_min_length(t: float, cl: float) -> float:
    x = _GRID
    yt, dyt = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)
    k = cl / (4 * math.pi)
    yp = k * (np.log1p(-x) - np.log(x))
    d = np.arctan(yp)
    dd = (-k / (x * (1 - x))) / (1 + yp * yp)
    length = 0.002 * t / 0.2
    while True:
        s = np.clip((1 - x) / length, 0, 1)
        w, ws = s * s * (3 - 2 * s), np.where(s < 1, 6 * s * (1 - s), 0.0)
        de, dde = w * d, -ws / length * d + w * dd
        sn, cs = np.sin(de), np.cos(de)
        if np.min(1 - dyt * sn - yt * cs * dde) > 0 and np.min(1 + dyt * sn + yt * cs * dde) > 0:
            return length
        length *= 1.1


def test_R1_2_smoothstep_alternative_is_monotone_with_similar_length() -> None:
    """w = 3s² - 2s³ (s = (1-x)/L) is C1 at 1 - L. Measured ladder lengths (C.B.1)."""
    got = {c: round(_smoothstep_min_length(*c), 5) for c in ((0.12, 0.2), (0.12, 1.5), (0.39, 1.5))}
    assert got == {(0.12, 0.2): 0.0012, (0.12, 1.5): 0.0016, (0.39, 1.5): 0.00836}
