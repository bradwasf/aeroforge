"""Round-3 re-check of VD-11, VD-12 and VD-15: the 16-series TE blend (report, Part D).

Independent of the implementation. The 4-digit-modified half-thickness (I = 4, m = 0.5), the a = 1
mean line, the C2 weight and the surface derivatives are re-derived here (D.A.7). The code is
used only as the object under test. Expectations and tolerances were committed before these
tests were run (Part D.A, commit 9e4f8f6). Values marked "measured" were recorded from the first
run and are pinned so that any change is seen.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.types import cosine_stations

T_GRID = (0.001, 0.02, 0.12, 0.3, 0.3999)
CL_GRID = (0.01, 0.2, 0.9, 1.5, -0.01, -0.2, -0.9, -1.5)
MARGIN = 1e-3  # the code's documented criterion dx_surface/dx >= 1e-3 (module doc §3.1)


# ------------------------------------------------------------------------------------------
# Own building blocks (D.A.7)
# ------------------------------------------------------------------------------------------
def own_yt(t: float):
    """4-digit-modified half-thickness, I = 4, m = 0.5, d1 = 0.465 (TM-4741 table), own solve.

    t/c = 0.2 basis: aft y = d0 + d1 u + d2 u^2 + d3 u^3 (u = 1 - x), d0 = 0.002, with y(m) = 0.1 and
    y'(m) = 0; front y = a0 sqrt(x) + a1 x + a2 x^2 + a3 x^3, a0 = 0.2969 I/6, with y(m) = 0.1,
    y'(m) = 0 and y''(m) equal to the aft y''(m) (equal radius of curvature)."""
    m, a0, d0, d1 = 0.5, 0.2969 * 4.0 / 6.0, 0.002, 0.465
    u = 1.0 - m
    d2, d3 = np.linalg.solve(
        np.array([[u**2, u**3], [-2 * u, -3 * u**2]]), np.array([0.1 - d0 - d1 * u, d1])
    )
    a1, a2, a3 = np.linalg.solve(
        np.array([[m, m**2, m**3], [1.0, 2 * m, 3 * m**2], [0.0, 2.0, 6 * m]]),
        np.array(
            [
                0.1 - a0 * math.sqrt(m),
                -0.5 * a0 / math.sqrt(m),
                2 * d2 + 6 * d3 * u + 0.25 * a0 * m**-1.5,
            ]
        ),
    )
    s = t / 0.2

    def f(x):
        x = np.asarray(x, dtype=float)
        xs = np.maximum(x, 1e-300)
        w = 1.0 - x
        front = a0 * np.sqrt(x) + a1 * x + a2 * x**2 + a3 * x**3
        frontp = 0.5 * a0 / np.sqrt(xs) + a1 + 2 * a2 * x + 3 * a3 * x**2
        aft = d0 + d1 * w + d2 * w**2 + d3 * w**3
        aftp = -(d1 + 2 * d2 * w + 3 * d3 * w**2)
        return s * np.where(x < m, front, aft), s * np.where(x < m, frontp, aftp)

    return f


def own_mean_line(x, cl):
    """a = 1 mean line: y = -(c/4π)[(1-x)ln(1-x) + x ln x], y' = (c/4π)[ln(1-x) - ln x]."""
    x = np.asarray(x, dtype=float)
    k = cl / (4 * math.pi)
    with np.errstate(divide="ignore", invalid="ignore"):
        om = 1.0 - x
        y = -k * (np.where(om > 0, om * np.log(np.where(om > 0, om, 1)), 0.0)
                  + np.where(x > 0, x * np.log(np.where(x > 0, x, 1)), 0.0))  # fmt: skip
        yp = k * (np.log(om) - np.log(x))
    return y, yp


def own_w(s):
    s = np.asarray(s, dtype=float)
    c = np.clip(s, 0.0, 1.0)
    inside = s < 1.0
    return (np.where(inside, c**3 * (10 - 15 * c + 6 * c * c), 1.0),
            np.where(inside, 30 * c * c * (1 - c) ** 2, 0.0),
            np.where(inside, 60 * c * (1 - c) * (1 - 2 * c), 0.0))  # fmt: skip


def own_section(t: float, cl: float, x: np.ndarray, length: float):
    """The documented blend, own implementation: θ = w((1-x)/L)·arctan(y_c')."""
    yt, _ = own_yt(t)(x)
    yc, yp = own_mean_line(x, cl)
    th = own_w((1.0 - x) / length)[0] * np.arctan(yp)
    up = np.column_stack([x - yt * np.sin(th), yc + yt * np.cos(th)])
    lo = np.column_stack([x + yt * np.sin(th), yc - yt * np.cos(th)])
    return up, lo


_OM = np.logspace(-13, math.log10(0.95), 200_000)


def own_min_xprime(t: float, cl: float, length: float, n_blend: int = 20_000) -> float:
    """min over x >= 0.05 of x_u' and x_l' (D.A.7), on a grid that differs from the code's."""
    om = np.unique(np.concatenate([_OM, length * np.linspace(0, 1, n_blend + 1)[1:]]))
    x = 1.0 - om
    x = x[(x < 1.0) & (x >= 0.05)]
    om = 1.0 - x
    yt, ytp = own_yt(t)(x)
    k = cl / (4 * math.pi)
    sl = k * (np.log(om) - np.log(x))
    d = np.arctan(sl)
    dd = (-k / (x * om)) / (1 + sl * sl)
    w, ws, _ = own_w(om / length)
    th, thp = w * d, -ws / length * d + w * dd
    a = ytp * np.sin(th) + yt * np.cos(th) * thp
    return float(min((1 - a).min(), (1 + a).min()))


def own_min_length(t: float, cl: float) -> float:
    lo, hi = 1e-12, 0.5
    while hi / lo > 1 + 1e-7:
        mid = math.sqrt(lo * hi)
        if own_min_xprime(t, cl, mid) >= MARGIN:
            hi = mid
        else:
            lo = mid
    return hi


def te_angle(up: np.ndarray, lo: np.ndarray) -> float:
    tu, tl = up[-1] - up[-2], lo[-1] - lo[-2]
    return math.degrees(abs(math.atan2(tu[1], tu[0]) - math.atan2(tl[1], tl[0])))


# ------------------------------------------------------------------------------------------
# Self-checks of the own building blocks
# ------------------------------------------------------------------------------------------
def test_own_blocks_reproduce_the_unblended_code_ahead_of_the_blend() -> None:
    """Own y_t and mean line equal the code's to 1e-15 c ahead of 1 - L (closed forms)."""
    x = cosine_stations(400)
    for t, cl in ((0.12, 0.2), (0.39, -1.5), (0.02, 0.9)):
        sec = nm.naca16_section(t, cl, stations=x)
        up, lo = own_section(t, cl, x, nm.sixteen_te_blend_length(t, cl))
        np.testing.assert_allclose(sec.upper, up, rtol=0, atol=2e-15)
        np.testing.assert_allclose(sec.lower, lo, rtol=0, atol=2e-15)


# ------------------------------------------------------------------------------------------
# R11.1 C2 weight
# ------------------------------------------------------------------------------------------
def test_R11_1_weight_and_derivatives() -> None:
    s = np.linspace(0, 1.5, 3001)
    w, dw = nm.te_blend_weight(s)
    ow, odw, _ = own_w(s)
    # w itself is not toleranced in D.A; 4e-15 allows a few ulp for the different evaluation order
    np.testing.assert_allclose(w, ow, rtol=0, atol=4e-15)
    np.testing.assert_allclose(dw, odw, rtol=0, atol=1e-15)
    # w'' from central differences of the code's dw tends to 0 linearly at s = 1- and s = 0+
    for end in (1.0, 0.0):
        prev = None
        for h in (1e-2, 1e-3, 1e-4):
            sc = end - 2 * h if end == 1.0 else 2 * h
            d2 = (nm.te_blend_weight(sc + h)[1] - nm.te_blend_weight(sc - h)[1])[0] / (2 * h)
            if prev is not None:
                assert abs(d2) <= abs(prev) / 5
            prev = d2


# ------------------------------------------------------------------------------------------
# R11.2 smoothness of the code's surfaces at x = 1 - L (one-sided differences)
# ------------------------------------------------------------------------------------------
def _one_sided(t: float, cl: float, h: float):
    """Tangent angle (deg) and curvature jump across x0 = 1 - L, one-sided 3-point formulas."""
    x0 = 1.0 - nm.sixteen_te_blend_length(t, cl)
    st = np.array([0.0, x0 - 2 * h, x0 - h, x0, x0 + h, x0 + 2 * h, 1.0])
    sec = nm.naca16_section(t, cl, stations=st)
    out = []
    for p in (sec.upper, sec.lower):
        left, right = p[1:4], p[3:6]
        # derivatives with respect to the station parameter at the common point x0
        dl = (3 * left[2] - 4 * left[1] + left[0]) / (2 * h)
        dr = (-3 * right[0] + 4 * right[1] - right[2]) / (2 * h)
        ddl = (left[2] - 2 * left[1] + left[0]) / h**2
        ddr = (right[0] - 2 * right[1] + right[2]) / h**2
        ang = math.degrees(math.atan2(dr[1], dr[0]) - math.atan2(dl[1], dl[0]))
        kap = [
            (d[0] * dd[1] - d[1] * dd[0]) / math.hypot(*d) ** 3 for d, dd in ((dl, ddl), (dr, ddr))
        ]
        out.append((abs(ang), abs(kap[1] - kap[0]), abs(kap[0])))
    return out


SMOOTH_CASES = ((0.12, 0.2), (0.12, 0.5), (0.39, 1.5), (0.39, -1.5), (0.12, -0.5))


@pytest.mark.parametrize("case", SMOOTH_CASES)
def test_R11_2_surfaces_are_c2_at_the_blend_start(case) -> None:
    t, cl = case
    length = nm.sixteen_te_blend_length(t, cl)
    hs = [length * f for f in (1e-2, 1e-3, 1e-4)]
    rows = [_one_sided(t, cl, h) for h in hs]
    for side in (0, 1):
        for r1, r2 in itertools.pairwise(rows):
            (a1, k1, kap), (a2, k2, _) = r1[side], r2[side]
            assert a2 < 1e-6 or a1 / a2 >= 5.0, (case, side, a1, a2)
            assert k2 < 1e-3 * kap or k1 / k2 >= 3.0, (case, side, k1, k2, kap)


# ------------------------------------------------------------------------------------------
# R11.3 / R11.4 minimality of L and the passing set
# ------------------------------------------------------------------------------------------
L_CASES = ((0.12, 0.2), (0.12, 0.5), (0.3999, 1.5), (0.02, -0.9), (0.001, 0.2))


@pytest.mark.slow
@pytest.mark.parametrize("case", L_CASES)
def test_R11_3_code_length_is_the_smallest_on_a_denser_grid(case) -> None:
    # Round 3 (option B): the blend uses max(L_min, y_t(1)); the bisected minimum this test checks
    # is sixteen_te_min_monotone_length (was sixteen_te_blend_length in round 2, same value).
    t, cl = case
    lc, lo = nm.sixteen_te_min_monotone_length(t, cl), own_min_length(t, cl)
    assert nm.sixteen_te_blend_length(t, cl) == max(
        lc, nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness
    )
    assert 0.999 * lo <= lc <= lo * (1 + 1e-3)
    assert own_min_xprime(t, cl, lc) > 0.0  # never non-monotone at the code's L


@pytest.mark.slow
@pytest.mark.parametrize("case", L_CASES)
def test_R11_4_every_longer_blend_also_passes(case) -> None:
    t, cl = case
    lc = nm.sixteen_te_min_monotone_length(t, cl)  # L_min, as in round 2
    for length in np.logspace(math.log10(lc * (1 + 1e-3)), math.log10(0.5), 300):
        assert own_min_xprime(t, cl, float(length), 2000) >= MARGIN, length


# ------------------------------------------------------------------------------------------
# R11.5 dense monotonicity, R11.6 bit-identity
# ------------------------------------------------------------------------------------------
_DENSE = np.unique(np.concatenate([cosine_stations(1000), 1 - np.logspace(-15, -0.3, 100_000)]))


@pytest.mark.parametrize("t", T_GRID)
@pytest.mark.parametrize("cl", CL_GRID)
def test_R11_5_monotone_on_dense_stations(t: float, cl: float) -> None:
    sec = nm.naca16_section(t, cl, stations=_DENSE)
    sel = _DENSE >= 0.05
    gap = np.diff(_DENSE[sel])
    for p in (sec.upper, sec.lower):
        dx = np.diff(p[sel, 0])
        assert np.all(dx >= 0.0)
        assert np.all(dx[gap >= 1e-12] > 0.0)


def test_R11_6_bit_identical_ahead_of_the_blend() -> None:
    from aeroforge.airfoil import naca6 as n6
    from aeroforge.airfoil.types import combine_normal

    rng = np.random.default_rng(20261214)
    for _ in range(200):
        t = float(rng.uniform(0.005, 0.399))
        cl = float(rng.choice([-1, 1]) * rng.uniform(0.01, 1.5))
        x = (cosine_stations(int(rng.integers(10, 1200))) if rng.uniform() < 0.5 else
             np.unique(np.concatenate([[0.0, 1.0], rng.uniform(0, 1, 300),
                                       1 - rng.uniform(0, 0.01, 50)])))  # fmt: skip
        sec = nm.naca16_section(t, cl, stations=x)
        keep = x <= 1.0 - nm.sixteen_te_blend_length(t, cl)
        yt, _ = nm.four_digit_modified(t, 4.0, 0.5).half_thickness(x)
        up, lo = combine_normal(x, yt, *n6.mean_line_a(x, 1.0, cl))
        np.testing.assert_array_equal(sec.upper[keep], up[keep])
        np.testing.assert_array_equal(sec.lower[keep], lo[keep])


# ------------------------------------------------------------------------------------------
# R11.7 TE angles, code (A) and own re-implementation of the floor option (B)
# ------------------------------------------------------------------------------------------
TE_A = {0.2: {20: 30.87, 100: 49.80, 200: 33.72, 1000: 29.89},
        0.5: {20: 30.63, 100: 40.70, 200: 28.24, 1000: 24.43}}  # fmt: skip  # report §13.1
TE_B = {0.2: {20: 30.87, 100: 31.16, 200: 30.46, 1000: 29.88},
        0.5: {20: 30.63, 100: 31.04, 200: 27.15, 1000: 24.43}}  # fmt: skip


def test_R11_7_te_angles_reproduced() -> None:
    # Round 3: the code implements option B, L = max(L_min, y_t(1)). Round 2 checked the
    # code against TE_A (option A, L = L_min) and the own re-implementation of B against TE_B;
    # now option A is reproduced by the own re-implementation at L_min, and the code is checked
    # against TE_B (20-interval values added: equal to TE_A, the second-last station lies ahead of
    # both blends).
    for cl, row in TE_A.items():
        lmin = nm.sixteen_te_min_monotone_length(0.12, cl)
        for n, v in row.items():
            up, lo = own_section(0.12, cl, cosine_stations(n), lmin)
            assert te_angle(up, lo) == pytest.approx(v, abs=0.01)
    for cl, row in TE_B.items():
        yte = nm.four_digit_modified(0.12, 4.0, 0.5).te_half_thickness
        length = max(nm.sixteen_te_min_monotone_length(0.12, cl), yte)
        assert nm.sixteen_te_blend_length(0.12, cl) == length
        for n, v in row.items():
            sec = nm.naca16_section(0.12, cl, stations=n)
            assert te_angle(sec.upper, sec.lower) == pytest.approx(v, abs=0.01)
            up, lo = own_section(0.12, cl, cosine_stations(n), length)
            assert te_angle(up, lo) == pytest.approx(v, abs=0.01)


# ------------------------------------------------------------------------------------------
# R12 displacement figures
# ------------------------------------------------------------------------------------------
def _exact(t: float, cl: float, x: np.ndarray):
    yt, _ = own_yt(t)(x)
    yc, yp = own_mean_line(x, cl)
    d = np.arctan(yp)  # -π/2 at x = 1: the TM X-3284 end rule
    return (np.column_stack([x - yt * np.sin(d), yc + yt * np.cos(d)]),
            np.column_stack([x + yt * np.sin(d), yc - yt * np.cos(d)]))  # fmt: skip


@pytest.mark.parametrize("case", ((0.12, 0.2), (0.12, 0.5), (0.39, 1.5), (0.02, -0.9)))
def test_R12_1_maximum_is_sqrt2_te_half_thickness_at_x1(case) -> None:
    t, cl = case
    length = nm.sixteen_te_blend_length(t, cl)
    x = np.unique(np.concatenate([cosine_stations(1000), 1 - np.logspace(-16, math.log10(length), 20001),
                                  [math.nextafter(1.0, 0.0), 1.0]]))  # fmt: skip
    sec = nm.naca16_section(t, cl, stations=x)
    up, lo = _exact(t, cl, x)
    shift = np.maximum(np.hypot(*(sec.upper - up).T), np.hypot(*(sec.lower - lo).T))
    yte = 0.002 * t / 0.2
    assert shift[-1] == pytest.approx(math.sqrt(2) * yte, rel=1e-12)
    assert shift[:-1].max() < shift[-1]


# measured: max over doubles x <= 1 - 2^-53; own closed form 2 y_t sin(|δ|/2) at x = 1 - 2^-53
R12_2 = {(0.12, 0.2): 6.275e-4, (0.12, 0.5): 1.120e-3, (0.39, 1.5): 4.86e-3}


@pytest.mark.parametrize("case", sorted(R12_2))
def test_R12_2_quoted_sup_is_the_last_double_below_one(case) -> None:
    t, cl = case
    xl = math.nextafter(1.0, 0.0)
    yt, _ = own_yt(t)(np.array([xl]))
    _, yp = own_mean_line(np.array([xl]), cl)
    closed = 2 * yt[0] * math.sin(abs(math.atan(yp[0])) / 2)
    assert closed == pytest.approx(R12_2[case], rel=1e-2)
    # the real supremum over x < 1 is the x = 1 value: |δ| -> π/2 only as ln(1 - x) -> -∞
    k = cl / (4 * math.pi)
    om_needed = math.exp(-math.tan(math.radians(89.0)) / abs(k))  # |δ| = 89° needs 1 - x below this
    assert om_needed < 2.0**-53  # not representable next to x = 1 in binary64


# ------------------------------------------------------------------------------------------
# R15 c_li bound
# ------------------------------------------------------------------------------------------
T15 = (1e-9, 1e-6, 1e-3, 0.01, 0.03, 0.06, 0.09, 0.12, 0.18, 0.25, 0.33,
       math.nextafter(0.4, 0.0))  # fmt: skip


@pytest.mark.parametrize("t", T15)
def test_R15_2_whole_schema_domain_generates_clean_sections(t: float) -> None:
    for cl in np.linspace(-1.5, 1.5, 31):
        for n in (20, 100, 1000):
            sec = nm.naca16_section(t, float(cl), stations=n)
            assert np.all(np.isfinite(sec.upper)) and np.all(np.isfinite(sec.lower))
            assert sec.warnings == ()
            sel = sec.stations >= 0.05
            for p in (sec.upper, sec.lower):
                assert np.all(np.diff(p[sel, 0]) > 0.0)
        if cl != 0:
            assert nm.sixteen_te_blend_length(t, float(cl)) <= 0.0122


@pytest.mark.parametrize("case", ((0.39, 16.1), (0.12, 52.3), (0.02, 315.0)))
def test_R15_3_documented_generator_limits(case) -> None:
    t, lim = case
    nm.naca16_section(t, 0.99 * lim, stations=40)
    with pytest.raises(ValueError, match="no monotone"):
        nm.naca16_section(t, 1.01 * lim, stations=40)


# ------------------------------------------------------------------------------------------
# D.A.6 / R1.8: station-count stability of the TE (VD-18). Geometric proxy for the XFOIL
# evidence of D.B.2: over the station counts XFOIL can load (60-299 cosine intervals), the raw-
# panel XFOIL cl of 16-212 spreads 0.041 (inviscid) with the smallest-L blend (A) and 0.0056 with
# the floor L >= y_t(1) (B). The last-panel TE angle tracks it (A +59.8 % at 100 intervals).
# ------------------------------------------------------------------------------------------
XFOIL_COUNTS = (60, 80, 100, 130, 160, 200, 250, 299)


def _te_angle_ratio(cl: float, length: float, n: int) -> float:
    up, lo = own_section(0.12, cl, cosine_stations(n), length)
    s0 = nm.naca16_section(0.12, 0.0, stations=n)
    return te_angle(up, lo) / te_angle(s0.upper, s0.lower) - 1.0


def test_VD18_16_212_te_angle_stable_over_xfoil_station_counts() -> None:
    # strict xfail (VD-18) removed in round 3: the code now implements option B (L = max(L_min, y_t(1)))
    sec = [nm.naca16_section(0.12, 0.2, stations=n) for n in XFOIL_COUNTS]
    s0 = [nm.naca16_section(0.12, 0.0, stations=n) for n in XFOIL_COUNTS]
    for a, b in zip(sec, s0, strict=True):
        assert abs(te_angle(a.upper, a.lower) / te_angle(b.upper, b.lower) - 1.0) <= 0.10


def test_VD18_floor_option_meets_it_on_16_212() -> None:
    """Own re-implementation of the floor option B: within +4.2 % / -2.8 % at 60-299 intervals."""
    length = max(nm.sixteen_te_min_monotone_length(0.12, 0.2), 0.002 * 0.12 / 0.2)
    r = [_te_angle_ratio(0.2, length, n) for n in XFOIL_COUNTS]
    assert max(abs(v) for v in r) <= 0.10
    assert max(r) == pytest.approx(0.042, abs=1e-3) and min(r) == pytest.approx(-0.028, abs=1e-3)
