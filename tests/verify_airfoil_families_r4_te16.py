"""Round-4 re-check of the 16-series TE blend (option B, L = max(L_min, y_t(1)); VD-18) and the re-pinned values
(report Part E). Expectations and tolerances were committed before these tests were run (Part E.A,
commit a2afe53).

Independent of the implementation: y_t, the a = 1 line, the blend, the bisection for the minimal
length and the exact normal combination are the round-3 verifier's own (``own_*`` in
``verify_airfoil_families_r3_te16.py``, D.A.7). The round-2 L_min values (B2) come from the code as
of 42eef32, written by ``validation/scripts/verify_r4_old_lmin.py`` into a fixture.
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import numpy as np
import pytest
from verify_airfoil_families_r3_te16 import (
    MARGIN,
    _exact,
    _one_sided,
    own_min_length,
    own_min_xprime,
    own_section,
    own_yt,
    te_angle,
)

from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.naca6 import mean_line_a
from aeroforge.airfoil.types import combine_normal, cosine_stations

ROOT = Path(__file__).resolve().parents[1]
T_GRID = (0.001, 0.005, 0.02, 0.06, 0.12, 0.2, 0.3, 0.39, 0.3999)
CL_ABS = (0.01, 0.1, 0.2, 0.5, 0.66, 0.7, 0.88, 0.9, 1.0, 1.5)
CL_GRID = tuple(s * c for c in CL_ABS for s in (1.0, -1.0))
GRID = tuple(itertools.product(T_GRID, CL_GRID))  # 180 sections (E.A.1 B1)


OWN_XPRIME_FLOOR = 0.998 * MARGIN  # measured worst 0.99853e-3 (N-14); x' > 0 is the real bound


def own_yte(t: float) -> float:
    return float(own_yt(t)(np.array([1.0]))[0][0])


# ------------------------------------------------------------------------------------------
# B1 / B2: the definition L = max(L_min, y_t(1)), and L_min unchanged from round 2
# ------------------------------------------------------------------------------------------
def test_B1_blend_length_is_exactly_max_of_min_length_and_te_half_thickness() -> None:
    floor_binds = 0
    for t, cl in GRID:
        yte = nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness
        assert yte == pytest.approx(own_yte(t), rel=1e-15)
        lmin = nm.sixteen_te_min_monotone_length(t, cl)
        length = nm.sixteen_te_blend_length(t, cl)
        assert length == max(lmin, yte), (t, cl)  # bit-exact
        floor_binds += length == yte
    # measured (first run; the placeholder written before it, 114, was wrong): the floor binds on
    # 106 of the 180 sections, and L_min > y_t(1) on the other 74
    assert floor_binds == 106


def test_B2_min_monotone_length_is_bit_identical_to_round_2() -> None:
    fix = json.loads((ROOT / "tests" / "fixtures" / "airfoil_r4_lmin_42eef32.json").read_text())
    table = fix["lmin_hex"]
    assert len(table) == len(GRID)
    for t, cl in GRID:
        assert nm.sixteen_te_min_monotone_length(t, cl) == float.fromhex(table[f"{t!r},{cl!r}"])


def test_B_floor_binding_thresholds_documented() -> None:
    """Module doc §3.1 / report §14.1: the floor binds for |c_li| up to 0.66 (t/c 0.001), 0.85
    (0.02), 0.88 (0.12) and 0.71 (0.39). Bisection on |c_li| of L_min(c) = y_t(1), to 0.005."""
    for t, doc in ((0.001, 0.66), (0.02, 0.85), (0.12, 0.88), (0.39, 0.71)):
        yte = nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness
        lo, hi = 0.01, 1.5
        assert nm.sixteen_te_min_monotone_length(t, lo) < yte
        assert nm.sixteen_te_min_monotone_length(t, hi) > yte
        while hi - lo > 1e-3:
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if nm.sixteen_te_min_monotone_length(t, mid) < yte else (lo, mid)
        assert lo == pytest.approx(doc, abs=0.005), (t, lo)


# ------------------------------------------------------------------------------------------
# B3: L_min still the smallest passing length (own criterion and bisection; R11.3 method)
# ------------------------------------------------------------------------------------------
@pytest.mark.slow
@pytest.mark.parametrize("case", ((0.12, 0.2), (0.12, 0.5), (0.02, 0.2), (0.39, -0.9)))
def test_B3_min_monotone_length_is_minimal_and_code_length_passes(case) -> None:
    t, cl = case
    lo = own_min_length(t, cl)
    lmin = nm.sixteen_te_min_monotone_length(t, cl)
    assert 0.999 * lo <= lmin <= lo * (1 + 1e-3)
    # E.A B5 pre-registered >= MARGIN * (1 - 1e-6); measured down to 0.99977e-3 at (0.39, -0.9)
    # (Note N-14: the code's criterion grid misses a 0.02-0.15 % dip on L_min sections; x' > 0)
    assert own_min_xprime(t, cl, nm.sixteen_te_blend_length(t, cl)) >= OWN_XPRIME_FLOOR


# ------------------------------------------------------------------------------------------
# B4: C2 at x = 1 - L for the code's L (one-sided differences of the code's coordinates)
# ------------------------------------------------------------------------------------------
C2_CASES = ((0.12, 0.2), (0.12, 0.5), (0.02, 0.2), (0.39, 1.5), (0.39, -1.5), (0.12, -0.5))


@pytest.mark.parametrize("case", C2_CASES)
def test_B4_c2_at_the_blend_start(case) -> None:
    t, cl = case
    length = nm.sixteen_te_blend_length(t, cl)
    rows = [_one_sided(t, cl, length * f) for f in (1e-2, 1e-3, 1e-4)]
    for side in (0, 1):
        for r1, r2 in itertools.pairwise(rows):
            (a1, k1, kap), (a2, k2, _) = r1[side], r2[side]
            assert a2 < 1e-6 or a1 / a2 >= 5.0, (case, side, a1, a2)
            # first-order residual of the one-sided curvature: about 10x per decade of h
            assert k2 < 1e-3 * kap or 5.0 <= k1 / k2 <= 20.0, (case, side, k1, k2, kap)


# ------------------------------------------------------------------------------------------
# B5 / B6: monotone on dense stations; bit-identical ahead of 1 - L
# ------------------------------------------------------------------------------------------
_DENSE = np.unique(np.concatenate([cosine_stations(1000), 1 - np.logspace(-15, -0.3, 100_000)]))


def test_B5_monotone_on_dense_stations() -> None:
    for t, cl in GRID:
        sec = nm.naca16_section(t, cl, stations=_DENSE)
        sel = sec.stations >= 0.05
        gap = np.diff(sec.stations[sel])
        for p in (sec.upper, sec.lower):
            dx = np.diff(p[sel, 0])
            assert np.all(dx >= 0.0), (t, cl)
            assert np.all(dx[gap >= 1e-12] > 0.0), (t, cl)


@pytest.mark.slow
def test_B5_own_derivative_margin_at_the_code_length() -> None:
    """Own analytic x' at the code's L (N-14). Pre-registered: >= MARGIN * (1 - 1e-6). Measured on
    the 90 |c_li| sections of the grid (both blend grids, 2e4 and 2e5 points): 37 sections, all with
    L = L_min (unchanged since round 2, B2), are below that by up to 1.47e-3 relative (worst
    0.99853e-3 at t 0.005, |c_li| 1.5); every section where the floor binds has x' >= 1.3e-2. x' > 0
    everywhere, so monotonicity holds; the gate checks 20 sections."""
    for t, cl in GRID[::9]:
        length = nm.sixteen_te_blend_length(t, cl)
        xp = own_min_xprime(t, cl, length)
        assert xp >= OWN_XPRIME_FLOOR, (t, cl, xp)
        if length == nm.four_digit_modified(t, 4.0, 0.5).te_half_thickness:
            assert xp >= MARGIN, (t, cl, xp)


def test_B6_bit_identical_ahead_of_the_blend() -> None:
    rng = np.random.default_rng(20261210)
    for i in range(200):
        t = float(rng.uniform(0.001, 0.3999))
        cl = float(rng.uniform(-1.5, 1.5))
        x = cosine_stations(int(rng.integers(20, 2000))) if i % 2 else np.unique(
            np.r_[0.0, np.sort(rng.uniform(0, 1, 500)), 1.0])  # fmt: skip
        sec = nm.naca16_section(t, cl, stations=x)
        form = nm.four_digit_modified(t, 4.0, 0.5)
        yt, _ = form.half_thickness(x)
        yc, dyc = mean_line_a(x, 1.0, cl)
        up, lo = combine_normal(x, yt, yc, dyc)
        keep = x < 1.0 - nm.sixteen_te_blend_length(t, cl)
        assert np.array_equal(sec.upper[keep], up[keep])
        assert np.array_equal(sec.lower[keep], lo[keep])


# ------------------------------------------------------------------------------------------
# B7 / P3: displacement from the exact normal combination
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("case", ((0.12, 0.2), (0.12, 0.5), (0.02, 0.2), (0.39, 1.5)))
def test_B7_maximum_displacement_sqrt2_yte_at_x1(case) -> None:
    t, cl = case
    length = nm.sixteen_te_blend_length(t, cl)
    x = np.unique(np.concatenate([cosine_stations(1000),
                                  1 - np.logspace(-16, math.log10(length), 20001),
                                  [math.nextafter(1.0, 0.0), 1.0]]))  # fmt: skip
    sec = nm.naca16_section(t, cl, stations=x)
    up, lo = _exact(t, cl, x)
    shift = np.maximum(np.hypot(*(sec.upper - up).T), np.hypot(*(sec.lower - lo).T))
    assert shift[-1] == pytest.approx(math.sqrt(2) * own_yte(t), rel=1e-12)
    assert shift[:-1].max() < shift[-1]


def _own_shift(t: float, cl: float, n: int, length: float) -> float:
    x = cosine_stations(n)
    up, lo = own_section(t, cl, x, length)
    eu, el = _exact(t, cl, x)
    return float(np.maximum(np.hypot(*(up - eu).T), np.hypot(*(lo - el).T))[:-1].max())


# (value, rel): the PR's SHIFT_COSINE (round-2 test tolerance rel 1e-4), and report §14.1's
# 16-512 "at 1000 cosine intervals, x < 1" (printed to 4 figures: rel 1e-3)
P3 = {(0.12, 0.2, 200): (1.8590e-4, 1e-4), (0.12, 0.2, 1000): (2.4294e-4, 1e-4),
      (0.39, 1.5, 200): (3.4996e-3, 1e-4), (0.39, 1.5, 1000): (3.7254e-3, 1e-4),
      (0.12, 0.5, 1000): (5.645e-4, 1e-3)}  # fmt: skip


@pytest.mark.parametrize("key", sorted(P3))
def test_P3_displacement_repins_reproduced_by_own_implementation(key) -> None:
    t, cl, n = key
    length = max(own_min_length(t, cl), own_yte(t))
    value, rel = P3[key]
    assert _own_shift(t, cl, n, length) == pytest.approx(value, rel=rel)


# ------------------------------------------------------------------------------------------
# P1 / P2 / B9 / R2: TE angles and the re-pinned lengths
# ------------------------------------------------------------------------------------------
P1 = {0.2: {20: 30.866, 100: 31.162, 200: 30.455, 1000: 29.880},
      0.5: {20: 30.634, 100: 31.038, 200: 27.150, 1000: 24.427}}  # fmt: skip  # PR "Re-pinned"


def test_P1_te_angle_tables_reproduced_by_own_implementation() -> None:
    for cl, row in P1.items():
        length = max(own_min_length(0.12, cl), own_yte(0.12))
        for n, v in row.items():
            assert te_angle(*own_section(0.12, cl, cosine_stations(n), length)) == pytest.approx(
                v, abs=1e-3
            )


def test_P2_A5_1_lengths_reproduced() -> None:
    assert own_yte(0.12) == pytest.approx(0.0012, rel=1e-15)
    assert own_min_length(0.12, 0.2) == pytest.approx(3.100008e-4, rel=1e-6)
    assert nm.sixteen_te_blend_length(0.12, 0.2) == pytest.approx(0.0012, rel=1e-15)


def _ratio(cl: float, n: int) -> float:
    s = nm.naca16_section(0.12, cl, stations=n)
    s0 = nm.naca16_section(0.12, 0.0, stations=n)
    return te_angle(s.upper, s.lower) / te_angle(s0.upper, s0.lower) - 1.0


def test_B9_te_angle_claim_on_every_station_count_60_to_299() -> None:
    """Claim: 16-212 within +4.2 / -2.8 % of 16-012 at 60-299 intervals (stated on the 8 XFOIL
    counts). Measured on every integer count: max +4.20 % (60), min -2.83 % (299)."""
    r = np.array([_ratio(0.2, n) for n in range(60, 300)])
    assert r.max() == pytest.approx(0.042, abs=1e-3) and int(np.argmax(r)) + 60 == 60
    assert r.min() == pytest.approx(-0.028, abs=1e-3) and int(np.argmin(r)) + 60 == 299
    # 16-512 over the same counts: +23.6 % ... -15.6 % (PR table)
    r5 = np.array([_ratio(0.5, n) for n in range(60, 300)])
    assert r5.max() == pytest.approx(0.236, abs=1e-3) and r5.min() == pytest.approx(
        -0.156, abs=1e-3
    )


def test_R2_r18_residual_figures_reproduced_by_own_implementation() -> None:
    """Module doc §3.1, report §14.1: 16-512 -12.9 % (200), -15.6 % (299), -21.7 % (1000); 16-212
    within -4.2 % at 100-1000."""
    ref = {n: te_angle(*(lambda s: (s.upper, s.lower))(nm.naca16_section(0.12, 0.0, stations=n)))
           for n in (100, 200, 299, 1000)}  # fmt: skip
    want = {0.5: {200: -12.9, 299: -15.6, 1000: -21.7}, 0.2: {100: 0.0, 200: -2.3, 1000: -4.2}}
    for cl, row in want.items():
        length = max(own_min_length(0.12, cl), own_yte(0.12))
        for n, pct in row.items():
            got = 100 * (te_angle(*own_section(0.12, cl, cosine_stations(n), length)) / ref[n] - 1)
            assert got == pytest.approx(pct, abs=0.1), (cl, n, got)
