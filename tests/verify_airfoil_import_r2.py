"""Round-2 independent verification of T22-06 airfoil import (PR #41 fix round 1, 0af532b).

Expectations and pass/fail criteria were committed before any run, in
``validation/reports/airfoil-import-verification.md`` ("Round 2", R2 Part 1; IDs R2.1–R2.8).
Results are in "R2 Part 2" of that report.

Oracles: ``tests/_verify_r2_oracle.py`` (exact rationals, closed-form NACA derivatives by
second-order jets, cross-checked against 40-digit mpmath in scratch: ≤ 6.5e-16 relative);
the round-1 oracle ``tests/_verify_airfoil_import_oracle.py`` only for its independent spline
LE (B-spline + bisection); ``tests/_verify_r2_fuzzgen.py`` (the round-2 verifier's own
grammar-aware generator).

Every defect is a strict ``xfail`` whose reason starts with its ID (``VB-n``).
"""

from __future__ import annotations

import math
import re
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.airfoil import (
    AirfoilImportError,
    apply_edit,
    edit_coordinates,
    export_text,
    import_airfoil,
    normalise_coordinates,
)
from aeroforge.airfoil.checks import geometry_properties
from aeroforge.airfoil.repanel import _le_h_over_r, _le_resolved, repanel
from aeroforge.geometry.airfoil import AirfoilError
from aeroforge.geometry.airfoil import parse_dat as new_parse_dat

sys.path.insert(0, str(Path(__file__).parent))
import _verify_airfoil_import_oracle as O1
import _verify_r2_fuzzgen as FG
import _verify_r2_oracle as R

REPO = Path(__file__).resolve().parents[1]


def xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


def _text(p: np.ndarray, name: str = "R2 probe") -> str:
    return name + "\n" + "\n".join(f"{float(a)!r} {float(b)!r}" for a, b in p) + "\n"


def _own_norm(raw: np.ndarray) -> np.ndarray:
    return O1.normalise_with(raw, O1.spline_le(raw))


def _documented_codes() -> set[str]:
    doc = (REPO / "docs" / "modules" / "airfoil-import.md").read_text()
    seg = doc[doc.index("**Refusal codes:**"):doc.index("**Repairs and observations:**")]
    chk = doc[doc.index("## Checks (design §2.5)"):doc.index("## Diagnostics")]
    return set(re.findall(r"`([a-z_]+)`", seg)) | set(re.findall(r"\| `([a-z_]+)` \| error", chk))


DOCUMENTED = _documented_codes()


def _resolved(p: np.ndarray) -> tuple[bool, float, str]:
    g = geometry_properties(p)
    hr = _le_h_over_r(p, g.le_radius)
    return _le_resolved(hr, g.le_radius), g.le_radius, g.le_radius_method


# ======================================================================================
# R2.1 VA-11: LE-radius estimator — re-derivations (exact)
# ======================================================================================
def _solve(a: list[list[Fraction]], b: list[Fraction]) -> list[Fraction]:
    n = len(a)
    m = [[*row, bb] for row, bb in zip(a, b, strict=True)]
    for i in range(n):
        p = next(r for r in range(i, n) if m[r][i] != 0)
        m[i], m[p] = m[p], m[i]
        for r in range(n):
            if r != i and m[r][i] != 0:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i], strict=True)]
    return [m[i][n] / m[i][i] for i in range(n)]


def _kink_g(nodes: list[Fraction], kink: Fraction = Fraction(0)) -> Fraction:
    """Error of p''(0) for the degree-6 interpolant p of |y − kink|³ on ``nodes``."""
    c = _solve([[y**k for k in range(7)] for y in nodes], [abs(y - kink) ** 3 for y in nodes])
    return 2 * c[2] - 6 * abs(kink)


def test_r2_series_reversion_cubic_term():
    """x(y) = y²/a² − (2b/a⁴)|y|³ + … for y = a√x + b·x + c·x^{3/2} (exact, two rational sets)."""
    for a, b, c in [(Fraction(2969, 10000), Fraction(-1260, 10000), Fraction(3, 7)),
                    (Fraction(5, 3), Fraction(2, 11), Fraction(-1, 5))]:
        d1 = 1 / a
        d2 = -b * d1**2 / a  # s = y/a + d2·y² + …, x = s²
        assert d1 * d1 == 1 / a**2 and 2 * d1 * d2 == -2 * b / a**4
        _ = c  # the x^{3/2} term enters only at O(y⁴)


def test_r2_kink_constant_centred_is_six_fifths():
    nodes = [Fraction(k) for k in range(-3, 4)]
    assert _kink_g(nodes) == Fraction(6, 5)
    # interpolant (3/5)y² + (5/12)y⁴ − (1/60)y⁶ (implementer's statement)
    c = _solve([[y**k for k in range(7)] for y in nodes], [abs(y) ** 3 for y in nodes])
    assert c == [0, 0, Fraction(3, 5), 0, Fraction(5, 12), 0, Fraction(-1, 60)]
    # E_k = G·|b/a|·h/a with a = √(2r): 0.509·h/√(2r)
    assert round(float(Fraction(6, 5) * Fraction(1260, 2969)), 3) == 0.509
    assert round(0.0172 / 0.509, 4) == 0.0338 and math.isclose(0.02 - 2 * 0.0014, 0.0172)


def test_r2_kink_constant_off_node_hypothesis_h_r1():
    """H-R1: with the LE a fraction σ of a spacing from the centre node (stencil j−3…j+3), the
    constant grows to 1.805 at σ = ½ — the derivation's 6/5 is the minimum, not the maximum."""
    g = {s: float(_kink_g([Fraction(k) - Fraction(s) for k in range(-3, 4)]))
         for s in (Fraction(0), Fraction(1, 5), Fraction(3, 10), Fraction(1, 2))}
    assert round(g[Fraction(0)], 3) == 1.2
    assert round(g[Fraction(1, 5)], 3) == 1.365
    assert round(g[Fraction(3, 10)], 3) == 1.523
    assert round(g[Fraction(1, 2)], 3) == 1.805
    assert round(1.805 * 1260 / 2969 * 0.0338, 4) == 0.0259  # E_k at the domain edge


def test_r2_circle_smooth_nose_error():
    """Implementer: worst (node offset) circle error 1.4e-3 at h/r = 0.2; own float64 solve."""
    def err(hr: float, sig: float) -> float:
        th = np.array([(k - sig) * hr for k in range(-3, 4)])
        ys, xs = np.sin(th), 1 - np.cos(th)
        c = np.linalg.solve(np.vander(ys, 7, increasing=True), xs)
        return abs((1 + c[1] ** 2) ** 1.5 / (2 * c[2]) - 1)

    worst = max(err(0.2, s) for s in np.linspace(0, 0.5, 51))
    assert 1.26e-3 <= worst <= 1.54e-3  # 1.4e-3 ± 10 %


# ======================================================================================
# R2.1 VA-11: measurements
# ======================================================================================
def _naca_loop(code: str, n: int, kind: str, seed: int = 0) -> np.ndarray:
    k = np.arange(n + 1)
    if kind == "cos":
        b = k * math.pi / n
    elif kind == "off25":
        b = (k + 0.25) * math.pi / n
    elif kind == "jit":
        rng = np.random.default_rng(seed)
        b = (k + rng.uniform(-0.2, 0.2, n + 1)) * math.pi / n
        b[0] = 0.0
    else:  # "arcu": nearly uniform arc length at the nose
        b = 2 * np.arcsin(k / n)
    b = np.append(b[(b >= 0) & (b < math.pi - 1e-12)], math.pi)
    u = np.sin(b / 2)
    us = np.concatenate([u[::-1], -u[1:] if u[0] == 0 else -u])
    return R.section_points(R.NacaR2.parse(code), us)


@pytest.mark.slow
def test_r2_preservation_claim_naca_families():
    """R2.1a/c/d on NACA 4/5-digit inputs (cosine with LE node, jitter, uniform arc, LE between
    nodes): resolved ⇒ |Δr/r| ≤ 2 % and both radii from the poly6 estimator; unresolved never ok.
    (Round-2 scratch sweep: 6 660 resolved of 8 580 cases, worst 0.92 %.)"""
    bad, n_res = [], 0
    for code in ["0006", "0012", "0018", "0024", "2412", "4415", "6409", "9412", "23012",
                 "23021"]:
        for kind in ("cos", "off25", "jit", "arcu"):
            for n in (40, 100, 220):
                p = normalise_coordinates(_naca_loop(code, n, kind, seed=n))[0]
                for m in (121, 161, 401):
                    for sp in ("cosine", "curvature"):
                        rp = repanel(p, m, sp)
                        le = rp.preserved["le_radius"]
                        if not le["resolved"]:
                            assert not le["ok"]
                            continue
                        n_res += 1
                        if abs(le["delta"]) > 0.02:
                            bad.append((code, kind, n, m, sp, le["delta"]))
                        if {rp.before.le_radius_method, rp.after.le_radius_method} != {"poly6"}:
                            bad.append((code, kind, n, m, sp, "fallback"))
    assert not bad, bad
    assert n_res >= 300, n_res


@pytest.mark.slow
def test_r2_accuracy_claim_with_le_node_and_smooth_noses():
    """R2.1b where the derivation's assumption holds (a node at the LE): NACA 4/5-digit with a
    cosine LE node, and ellipses (smooth nose, exact r = 2b²) with or without an LE node:
    resolved ⇒ |r/r_exact − 1| ≤ 1.86 %."""
    bad = []
    for code in ["0006", "0012", "0024", "0030", "2412", "4415", "9412", "23015", "23021"]:
        r_ex = R.exact_radius(R.NacaR2.parse(code))[0]
        for n in range(30, 301, 15):
            p = normalise_coordinates(_naca_loop(code, n, "cos"))[0]
            res, r, _ = _resolved(p)
            if res and abs(r / r_ex - 1) > 0.0186:
                bad.append((code, n, r / r_ex - 1))
    for b in (0.03, 0.06, 0.1, 0.15):
        for off in (0.0, 0.5):
            for n in range(20, 301, 20):
                p = normalise_coordinates(R.ellipse_points(b, n, off))[0]
                res, r, _ = _resolved(p)
                if res and abs(r / (2 * b * b) - 1) > 0.0186:
                    bad.append(("ellipse", b, off, n, r / (2 * b * b) - 1))
    assert not bad, bad


def test_r2_naca00_exact_radius_oracle():
    """The jet oracle reproduces the closed form r = (5t·0.2969)²/2 for NACA 00xx."""
    for t in (Fraction(6, 100), Fraction(12, 100), Fraction(24, 100)):
        r = R.exact_radius(R.NacaR2("4", 0.0, 0.0, float(t)))[0]
        assert r == pytest.approx(float(R.naca00_radius_exact(t)), rel=1e-14)


@xfail("VB-1: the 1.86 % accuracy claim (D-044, module doc) assumes the |y|³ kink sits on the "
       "centre node of the 7-node stencil (G = 6/5). With the LE between two samples G rises to "
       "1.805 (σ = ½), so resolved point sets miss the exact radius by up to 2.6 %: NACA 0024 at "
       "offset-cosine stations β = (k + ¼)π/36 is resolved and 2.57 % low")
def test_vb1_accuracy_le_between_nodes():
    p = normalise_coordinates(_naca_loop("0024", 36, "off25"))[0]
    res, r, how = _resolved(p)
    assert res and how == "poly6"
    r_ex = float(R.naca00_radius_exact(Fraction(24, 100)))
    assert abs(r / r_ex - 1) <= 0.0186, r / r_ex - 1


def _with_extra_le_point(code: str, n: int, e: float) -> np.ndarray:
    b = np.arange(n + 1) * math.pi / n
    u = np.sin(b / 2)
    uu = np.concatenate([u[:0:-1], [u[1] * e], [0.0]])
    return R.section_points(R.NacaR2.parse(code), np.concatenate([uu, -u[1:]]))


@xfail("VB-2: the resolution test uses h = the mean of the two panels at the LE node, but the "
       "estimator's stencil spans three nodes each side. One extra point near the LE on one "
       "surface halves h, so a point set twice too coarse is 'resolved'; the claimed 2 % "
       "preservation then fails (NACA 0012, 54 cosine intervals plus one upper point at 0.2 "
       "of the first parameter step, repanel 401 cosine: Δ = −2.33 %; worst found −4.7 %)")
def test_vb2_extra_point_near_le_breaks_preservation():
    p = normalise_coordinates(_with_extra_le_point("0012", 54, 0.2))[0]
    le = repanel(p, 401, "cosine").preserved["le_radius"]
    assert le["resolved"]
    assert abs(le["delta"]) <= 0.02, le["delta"]


@xfail("VB-3: the derived domain covers NACA-type noses with |b/a| ≤ 0.4244 only (module doc), "
       "but the runtime cannot see b/a and claims 'resolved' for any nose. A 4-digit-modified-"
       "type nose (I = 9, m = 0.3, t = 21 %, b/a = −1.63) at 60 cosine intervals, repanelled to "
       "401 cosine nodes, is resolved and changes by 5.7 %; the D-044 text omits the restriction")
def test_vb3_modified_nose_breaks_preservation():
    y, _, ba = R.modified_thickness(0.21, 9, 0.3, 0.234)
    assert abs(ba) > 0.4244
    p = normalise_coordinates(R.symmetric_from(y, 60))[0]
    le = repanel(p, 401, "cosine").preserved["le_radius"]
    assert le["resolved"]
    assert abs(le["delta"]) <= 0.02, le["delta"]


def test_r2_modified_nose_oracle_radius():
    """Oracle check: the modified-type construction's closed-form radius is what dense sampling
    gives (7-node fit at shrinking spacing converges to it at first order, as the kink predicts)."""
    y, r_ex, _ = R.modified_thickness(0.12, 3, 0.4, 0.315)
    errs = []
    for d in (2e-3, 1e-3, 5e-4):
        a = math.sqrt(2 * r_ex)
        x = (np.arange(4) * d / a) ** 2
        yy = y(x)
        ys = np.concatenate([-yy[:0:-1], yy])
        xs = np.concatenate([x[:0:-1], x])
        c = np.linalg.solve(np.vander(ys / ys.max(), 7, increasing=True), xs)
        errs.append(abs(1 / (2 * c[2] / ys.max() ** 2) / r_ex - 1))
    assert errs[-1] < 0.01 and errs[0] / errs[1] == pytest.approx(2, rel=0.15)


# ======================================================================================
# R2.2 VA-3: backwards-section heuristic
# ======================================================================================
def _cosx(n: int) -> np.ndarray:
    return 0.5 * (1 - np.cos(np.linspace(0, math.pi, n + 1)))


def _loop(up: np.ndarray, lo: np.ndarray) -> np.ndarray:
    return np.vstack([up[::-1], lo[1:]])


def _plate(t: float = 0.03, bevel: float = 0.1, n: int = 120) -> np.ndarray:
    """Flat plate, thickness t, semicircular nose, upper-side TE bevel over ``bevel`` chord."""
    r = t / 2
    ang = np.linspace(math.pi, math.pi / 2, 25)
    nose = np.column_stack([r + r * np.cos(ang), r * np.sin(ang)])
    x = np.linspace(r, 1, n)[1:]
    yu = np.where(x > 1 - bevel, r - 2 * r * (x - (1 - bevel)) / bevel, r)
    up = np.vstack([nose, np.column_stack([x, yu])])
    lo = np.vstack([nose * [1, -1], np.column_stack([x, -np.full_like(x, r)])])
    return _loop(up, lo)


def _karman_trefftz(eps: float, mu: float, kn: float, n: int = 160) -> np.ndarray:
    """Kármán–Trefftz section (circle through z = 1, centre (−eps, mu); TE angle (2 − kn)π)."""
    c = complex(-eps, mu)
    rr = abs(1 - c)
    th0 = math.atan2(-c.imag, 1 - c.real)
    z = c + rr * np.exp(1j * (th0 + np.linspace(0, 2 * math.pi, 2 * n + 1)))
    w = kn * ((z + 1) ** kn + (z - 1) ** kn) / ((z + 1) ** kn - (z - 1) ** kn)
    p = np.column_stack([w.real, w.imag])
    if p[len(p) // 4, 1] < 0:
        p = p[::-1]
    p[-1] = p[0]
    return p


def _cst(au: list[float], al: list[float], n: int = 160, dz: float = 0.0) -> np.ndarray:
    """Kulfan CST section, class function x^0.5(1 − x) (round nose, sharp TE)."""
    x = _cosx(n)
    cl = np.sqrt(x) * (1 - x)

    def s(a: list[float]) -> np.ndarray:
        k = len(a) - 1
        return sum(a[i] * math.comb(k, i) * x**i * (1 - x) ** (k - i) for i in range(k + 1))

    return _loop(np.column_stack([x, cl * s(au) + x * dz / 2]),
                 np.column_stack([x, cl * s(al) - x * dz / 2]))


def _flatback(gap: float) -> np.ndarray:
    a = R.A_THICK
    x = _cosx(100)
    yt = 0.9 * (a[0] * np.sqrt(x) + a[1] * x + a[2] * x**2 + a[3] * x**3 + a[4] * x**4) + x * gap / 2
    return _loop(np.column_stack([x, yt]), np.column_stack([x, -yt]))


def _mirror(p: np.ndarray) -> np.ndarray:
    return np.column_stack([1 - p[:, 0], p[:, 1]])


def _rot(p: np.ndarray, deg: float) -> np.ndarray:
    a = math.radians(deg)
    return p @ np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]).T


FORWARD = {
    "joukowski_kt195": lambda: _karman_trefftz(0.1, 0.0, 1.95),
    "kt_thick_n178": lambda: _karman_trefftz(0.15, 0.0, 1.78),
    "cst_supercritical": lambda: _cst([0.13, 0.12, 0.17, 0.15, 0.20],
                                      [-0.13, -0.15, -0.20, -0.05, 0.25], dz=0.005),
    "naca0004_12st": lambda: R.section_points(R.NacaR2.parse("0004"), R.selig_u(12)),
    "naca0035": lambda: R.section_points(R.NacaR2("4", 0.0, 0.0, 0.35), R.selig_u(100)),
    "naca9424": lambda: R.section_points(R.NacaR2.parse("9424"), R.selig_u(100)),
    "naca9409_12st": lambda: R.section_points(R.NacaR2.parse("9409"), R.selig_u(12)),
    "flatback_0.1": lambda: _flatback(0.1),
    "flatback_0.24": lambda: _flatback(0.24),
    "naca23012": lambda: R.section_points(R.NacaR2.parse("23012"), R.selig_u(80)),
}


@pytest.mark.parametrize("name", sorted(FORWARD))
def test_r2_backwards_check_on_other_families(name):
    """R2.2a/b on families outside the implementer's measurement set: the forward file imports;
    mirrored and 180°/165°-rotated copies are refused (any code)."""
    p = FORWARD[name]()
    assert import_airfoil(_text(p)).ok
    for q in (_mirror(p), _rot(p, 180.0), _rot(p, 165.0)):
        with pytest.raises(AirfoilImportError):
            import_airfoil(_text(q))


@xfail("VB-4a: a round-nosed flat plate with a bevelled TE (3 % thick, 10 % bevel) is a real "
       "forward section, but its surfaces are parallel over the LE-end arc 0.03–0.06, so the "
       "LE-end wedge is ≈ 0° and the plate is refused as backwards_section")
def test_vb4a_forward_plate_refused():
    assert import_airfoil(_text(_plate(0.03, 0.10))).ok


@xfail("VB-4b: the same plate mirrored in x (LE at +x) or rotated 180° imports ok=True as a "
       "backwards section (bevel taken as the LE): a silent misread the check was meant to stop")
@pytest.mark.parametrize("kind", ["mirror", "rot180"])
def test_vb4b_backwards_plate_accepted(kind):
    p = _plate(0.03, 0.10)
    q = _mirror(p) if kind == "mirror" else _rot(p, 180.0)
    with pytest.raises(AirfoilImportError):
        import_airfoil(_text(q))


@xfail("VB-4c: a thin cambered Kármán–Trefftz section with a 32° TE angle (n = 1.82, centre "
       "(−0.05, 0.03)) has a forward end-wedge ratio 0.63 (> 1/1.6), so its mirror image and its "
       "180° rotation import ok=True backwards")
@pytest.mark.parametrize("kind", ["mirror", "rot180"])
def test_vb4c_thin_kt_backwards_accepted(kind):
    p = _karman_trefftz(0.05, 0.03, 1.82)
    assert import_airfoil(_text(p)).ok
    q = _mirror(p) if kind == "mirror" else _rot(p, 180.0)
    with pytest.raises(AirfoilImportError):
        import_airfoil(_text(q))


# ======================================================================================
# R2.3 VA-14: TGAP
# ======================================================================================
def _bracket(d: float, k: float) -> float:
    return (1 + d) * math.exp(d * k) + (1 - d) * math.exp(-d * k) - 2


@pytest.mark.parametrize("code", ["2412", "4415", "9412"])
@pytest.mark.parametrize("closed", [False, True])
def test_r2_tgap_miss_equals_xfoil_derivation(code, closed):
    """XFOIL 6.99 TGAP (xgdes.f): point i moves by ½·Δg·x̄·e^{−(1−x̄)k} along the gap direction,
    so the end points (x̄ = 1 ± δ, δ = ½(x₁ − x_N) in the normalised frame) give the gap
    g + ½Δg[(1+δ)e^{δk} + (1−δ)e^{−δk}] exactly. Tolerance 1e-15 c + 1e-9 relative (round-off)."""
    p = normalise_coordinates(R.section_points(R.NacaR2.parse(code, closed), R.selig_u(100)))[0]
    for target in (0.0, 0.002, 0.01):
        for blend in (1.0, 0.5, 0.1, 0.05, 0.01):
            g0 = float(np.hypot(*(p[0] - p[-1])))
            d = 0.5 * float(p[0, 0] - p[-1, 0])
            q = apply_edit(p, {"op": "set_te_gap", "gap": target, "blend": blend})
            pred = abs(target + 0.5 * (target - g0) * _bracket(d, 1 / blend - 1))
            got = float(np.hypot(*(q[0] - q[-1])))
            assert got == pytest.approx(pred, rel=1e-9, abs=1e-15), (target, blend)


def test_r2_tgap_second_application_9412():
    """D-044: 4.7e-6 c at blend 0.01 on NACA 9412 (gap 0.01), 4.7e-8 c after a second
    application; the second miss is predicted by the same bracket at the new δ."""
    p = normalise_coordinates(R.section_points(R.NacaR2.parse("9412"), R.selig_u(100)))[0]
    e = {"op": "set_te_gap", "gap": 0.01, "blend": 0.01}
    q1 = apply_edit(p, e)
    m1 = float(np.hypot(*(q1[0] - q1[-1]))) - 0.01
    q2 = apply_edit(q1, e)
    m2 = float(np.hypot(*(q2[0] - q2[-1]))) - 0.01
    pred2 = 0.5 * (-m1) * _bracket(0.5 * float(q1[0, 0] - q1[-1, 0]), 99.0)
    assert m1 == pytest.approx(4.7e-6, rel=0.01)
    assert abs(m2) == pytest.approx(4.7e-8, rel=0.02)
    assert m2 == pytest.approx(pred2, rel=0.01)


@xfail("VB-5: closing the TE (set_te_gap gap=0) at blend 0.01 overshoots by the TGAP miss, so "
       "the TE points cross (NACA 9412: 1.6e-6 c). The edit returns this with only "
       "te_gap_changed; the importer's own checks refuse the result (self_intersection; NACA "
       "4415: negative_thickness). D-044's TGAP note does not mention the crossing")
@pytest.mark.parametrize("code", ["9412", "4415"])
def test_vb5_tgap_close_at_small_blend_crosses(code):
    p = normalise_coordinates(R.section_points(R.NacaR2.parse(code), R.selig_u(100)))[0]
    r = edit_coordinates(p, {"op": "set_te_gap", "gap": 0.0, "blend": 0.01})
    flagged = any(d.severity in ("warning", "error") for d in r.diagnostics)
    assert flagged or import_airfoil(export_text(r.coordinates, code)).ok


# ======================================================================================
# R2.4 VA-15: refusal boundary
# ======================================================================================
DOC_REFUSED_60 = ({f"9{1}{t:02d}{c}" for t in range(18, 31) for c in "oc"}
                  | {"8119o"} | {f"81{t:02d}{c}" for t in range(20, 31) for c in "oc"}
                  | {f"71{t:02d}{c}" for t in range(22, 31) for c in "oc"}
                  | {f"61{t:02d}{c}" for t in range(25, 31) for c in "oc"}
                  | {"5130o", "5130c"})


@pytest.mark.slow
def test_r2_va15_exhaustive_scan_60():
    """m 0–9, p 1–9, t 1–30 %, open and closed TE, 60-interval cosine: the refused set equals the
    documented list exactly, always non_monotonic_surface."""
    refused, other = set(), []
    for m in range(10):
        for p in range(1, 10):
            for t in range(1, 31):
                for closed in (False, True):
                    code = f"{m}{p}{t:02d}"
                    pts = R.section_points(R.NacaR2.parse(code, closed), R.selig_u(60))
                    try:
                        import_airfoil(export_text(pts, code))
                    except AirfoilImportError as e:
                        refused.add(code + ("c" if closed else "o"))
                        if e.code != "non_monotonic_surface":
                            other.append((code, closed, e.code))
    assert not other, other
    assert refused == DOC_REFUSED_60, (sorted(refused - DOC_REFUSED_60),
                                       sorted(DOC_REFUSED_60 - refused))


# ======================================================================================
# R2.5 normalisation (E-5 fix)
# ======================================================================================
EPS = float(np.finfo(float).eps)


@pytest.mark.parametrize("code", ["2412", "0012", "9412"])
def test_r2_normalisation_conditioning(code):
    """R2.5a–c: scale 1e-6…1e6, offset ≤ 1e9, rotations k·90° ± {0, 1e-12, 1e-9, 1e-6, 1e-3}°.
    Imported (not refused) results: re-found LE ≤ 1e-13 c and re-normalisation ≤ 1e-12 c for
    |offset|/scale ≤ 1e5; vs own normalisation ≤ 4ε(1 + |offset|/scale) + 1e-13 c."""
    p = R.section_points(R.NacaR2.parse(code), R.selig_u(100))
    own = _own_norm(p)
    bad, n_ok = [], 0
    for s in (1e-6, 1e-3, 1.0, 1e3, 1e6):
        for om in (0.0, 1e3, 1e6, 1e9):
            if om / s > 1e12 or om + s > 1e12:
                continue
            for k in range(4):
                for e in (0.0, 1e-12, -1e-9, 1e-6, -1e-3):
                    a = math.radians(k * 90 + e)
                    raw = np.column_stack([
                        s * (math.cos(a) * p[:, 0] - math.sin(a) * p[:, 1]) + 0.6 * om,
                        s * (math.sin(a) * p[:, 0] + math.cos(a) * p[:, 1]) - 0.8 * om])
                    try:
                        q = import_airfoil(export_text(raw, code)).coordinates
                    except AirfoilImportError:
                        continue
                    n_ok += 1
                    cond = 1 + om / s
                    dc = float(np.max(np.abs(q - own)))
                    if dc > 4 * EPS * cond + 1e-13:
                        bad.append(("c", s, om, k, e, dc))
                    if cond <= 1e5 + 1:
                        da = float(np.hypot(*O1.spline_le(q)))
                        db = float(np.max(np.abs(normalise_coordinates(q)[0] - q)))
                        if da > 1e-13 or db > 1e-12:
                            bad.append(("ab", s, om, k, e, da, db))
    assert not bad, bad
    assert n_ok >= 60


def test_r2_every_degree_correct_or_refused():
    """R2.5d: rotations 0–359° (NACA 2412, scale 3.7, offset (40, −7)): correct to 1e-10 c or
    refused; zero silent misreads."""
    p = R.section_points(R.NacaR2.parse("2412"), R.selig_u(100))
    own = _own_norm(p)
    mis = []
    for deg in range(360):
        a = math.radians(deg)
        raw = 3.7 * p @ np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]).T
        raw = raw + np.array([40.0, -7.0])
        try:
            q = import_airfoil(export_text(raw, "x")).coordinates
        except AirfoilImportError:
            continue
        if q.shape != own.shape or float(np.max(np.abs(q - own))) > 1e-10:
            mis.append(deg)
    assert not mis, mis


# ======================================================================================
# R2.7 own grammar-aware fuzzing; typed errors; documented codes
# ======================================================================================
def _is_vb6(r, loop: np.ndarray) -> bool:
    """Known signature of VB-6: LE-start loop gains the lower TE point at its start (fake
    closed TE)."""
    return ("order_le_start_loop" in r.codes() and len(r.raw_coordinates) == len(loop) + 1
            and np.array_equal(r.raw_coordinates[0], r.raw_coordinates[-1]))


@settings(max_examples=400, derandomize=True, deadline=None, database=None,
          suppress_health_check=list(HealthCheck))
@given(FG.airfoil_file())
def test_r2_fuzz_generated_files_read_exactly(case):
    """Every generated valid file (all formats and quirks) imports and reproduces the intended
    geometry (own normalisation, 1e-9 c); no refusal of a valid file; any refusal code is
    documented. Known defect signature VB-6 is tolerated here and pinned by its own xfail."""
    data, loop, fmt, kw = case
    r = import_airfoil(data, **kw)
    if _is_vb6(r, loop):
        return
    exp = _own_norm(loop)
    assert r.coordinates.shape == exp.shape, fmt
    assert float(np.max(np.abs(r.coordinates - exp))) <= 1e-9, fmt


@settings(max_examples=600, derandomize=True, deadline=None, database=None,
          suppress_health_check=list(HealthCheck))
@given(FG.mutated_file())
def test_r2_fuzz_mutated_files_typed(data):
    """Mutated files: ImportResult or AirfoilImportError with a documented code (VB-7's
    undocumented 'leading_edge_not_interior' is tolerated here and pinned by its own xfail)."""
    try:
        import_airfoil(data)
    except AirfoilImportError as e:
        assert e.code in DOCUMENTED | {"leading_edge_not_interior"}, e.code


def _le_start_rows(code: str, n: int, deg: float) -> tuple[np.ndarray, str]:
    loop = _rot(R.section_points(R.NacaR2.parse(code), R.selig_u(n)), deg)
    return loop, _text(np.vstack([loop[n:], loop[:n]]))


@xfail("VB-6: an LE-start loop (LE → lower → TE, TE → upper) of a symmetric open-TE section "
       "rotated ≥ 12° imports ok=True with the lower TE point prepended: a fabricated closed TE "
       "(gap 0 instead of 0.0025 c) and an extra panel across the base, with only the "
       "order_le_start_loop warning. The LE-start split finds the gap by absolute steepness "
       "|Δx|/|Δ| < 0.2, which a 12° tilt exceeds (sin 12° = 0.208) — the flaw fixed in "
       "end_wedges this round. Found by the round-2 generator (9 of 600 cases)")
@pytest.mark.parametrize("code,n", [("0009", 24), ("0012", 60)])
def test_vb6_le_start_loop_rotated_gains_fake_closed_te(code, n):
    loop, text = _le_start_rows(code, n, 12.0)
    try:
        r = import_airfoil(text)
    except AirfoilImportError:
        return  # a refusal is acceptable
    assert r.coordinates.shape == loop.shape
    assert float(np.max(np.abs(r.coordinates - _own_norm(loop)))) <= 1e-9


def test_r2_le_start_loop_small_rotation_exact():
    loop, text = _le_start_rows("0012", 60, 11.0)
    r = import_airfoil(text)
    assert float(np.max(np.abs(r.coordinates - _own_norm(loop)))) <= 1e-12


def _lednicer(up: np.ndarray, lo: np.ndarray) -> str:
    rows = [f"{float(a)!r} {float(b)!r}" for a, b in up], [f"{float(a)!r} {float(b)!r}" for a, b in lo]
    return "\n".join(["N", f"{len(up)}. {len(lo)}.", "", *rows[0], "", *rows[1]]) + "\n"


@xfail("VB-7: a Lednicer file whose lower block runs TE → LE (a common hand-editing slip) is "
       "refused with 'leading_edge_not_interior', a code missing from the documented refusal "
       "list ('every failure ... with one of these codes'); 'degenerate_points' (LoopSpline) is "
       "also raised by the code and undocumented. Found by the round-2 mutation fuzzer")
def test_vb7_undocumented_refusal_code():
    loop = R.section_points(R.NacaR2.parse("2412"), R.selig_u(20))
    up, lo = loop[:21][::-1], loop[20:]
    with pytest.raises(AirfoilImportError) as e:
        import_airfoil(_lednicer(up, lo[::-1]))
    assert e.value.code in DOCUMENTED, e.value.code


# ======================================================================================
# R2.7 legacy parse_dat: byte-for-byte differential against feat/geometry 666356c
# ======================================================================================
# feat/geometry 666356c python/aeroforge/geometry/airfoil.py lines 294–361, extracted by the
# round-2 verifier with `git show 666356c:python/aeroforge/geometry/airfoil.py` (verbatim; the
# exception class renamed to the current AirfoilError so that refusals compare by type).
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?"


def _floats(line: str) -> list[float] | None:
    toks = line.replace(",", " ").split()
    if not toks or not all(re.fullmatch(_NUM, t) for t in toks):
        return None
    return [float(t.replace("d", "e").replace("D", "e")) for t in toks]


def old_parse_dat(text: str) -> tuple[str, np.ndarray, str]:
    lines = [ln.strip() for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise AirfoilError("empty airfoil file")
    name = lines[0] if _floats(lines[0]) is None else ""
    body = lines[1:] if name else lines
    rows: list[list[float]] = []
    blocks: list[list[list[float]]] = [[]]
    for i, ln in enumerate(body):
        if not ln:
            if blocks[-1]:
                blocks.append([])
            continue
        v = _floats(ln)
        if v is None or len(v) != 2:
            raise AirfoilError(f"line {i + 1 + bool(name)}: expected two numbers, got {ln!r}")
        rows.append(v)
        blocks[-1].append(v)
    blocks = [b for b in blocks if b]
    if not rows:
        raise AirfoilError("no coordinates")
    first = rows[0]
    if (
        first[0] > 1.5
        and first[1] > 1.5
        and first[0] == int(first[0])
        and first[1] == int(first[1])
    ):
        nu, nl = int(first[0]), int(first[1])
        rest = rows[1:]
        if len(rest) != nu + nl:
            raise AirfoilError(f"Lednicer header announces {nu}+{nl} points, found {len(rest)}")
        up = np.array(rest[:nu])
        lo = np.array(rest[nu:])
        coords = np.vstack([up[::-1], lo[1:] if np.allclose(lo[0], up[0]) else lo])
        fmt = "lednicer"
    else:
        coords = np.array(rows)
        fmt = "selig"
    if len(coords) < 5:
        raise AirfoilError("need at least 5 coordinate points")
    if not np.all(np.isfinite(coords)):
        raise AirfoilError("non-finite coordinate")
    return name, coords, fmt


_LEG_NUMS = ["0", "1", "0.5", "-0.25", ".5", "5.", "1e-3", "1E2", "2D-1", "1d1", "3", "4",
             "61.", "61", "6.1E1", "1e999", "-1e999", "nan", "inf", "0x1", "1,5", "+2", "7"]
_LEG_LINE = st.one_of(
    st.lists(st.sampled_from(_LEG_NUMS), min_size=1, max_size=3).map(" ".join),
    st.lists(st.sampled_from(_LEG_NUMS), min_size=2, max_size=2).map(", ".join),
    st.sampled_from(["", "  ", "NACA 2412", "# comment", "! bang", "0.5 0.1 # c", "x y",
                     "\t1\t2", "1e999 1e999", "3 3", "2 2", "1.0 0.0"]),
)


@settings(max_examples=1500, derandomize=True, deadline=None, database=None,
          suppress_health_check=list(HealthCheck))
@given(st.lists(_LEG_LINE, min_size=0, max_size=14),
       st.sampled_from(["\n", "\r\n", "\r"]))
def test_r2_legacy_parse_dat_differential(lines, eol):
    """Where the pre-PR function returns, the current one returns the same name, the same
    coordinate bits and the same format; where it raises, the current one raises AirfoilError.
    The one documented difference: the pre-PR function crashed with OverflowError on an
    infinite count line, which is now refused."""
    text = eol.join(lines)
    try:
        old = old_parse_dat(text)
    except OverflowError:
        with pytest.raises(AirfoilError):
            new_parse_dat(text)
        return
    except AirfoilError:
        with pytest.raises(AirfoilError):
            new_parse_dat(text)
        return
    new = new_parse_dat(text)
    assert new[0] == old[0] and new[2] == old[2]
    assert new[1].dtype == old[1].dtype and new[1].shape == old[1].shape
    assert new[1].tobytes() == old[1].tobytes()


def test_r2_legacy_copy_is_verbatim():
    """The copy above matches the round-1 verifier's independent copy line for line (two
    extractions of 666356c)."""
    import inspect

    import verify_airfoil_import as V1

    def body(src: str) -> list[str]:
        out = []
        for ln in src[src.index("    lines = [ln.strip()"):].splitlines():
            out.append(re.sub(r"^(\s*\w+): [^=]+ =", r"\1 =", ln))
        return [ln for ln in out if ln.strip()]

    theirs = V1._OLD_SRC[V1._OLD_SRC.index("def parse_dat"):]
    assert body(inspect.getsource(old_parse_dat)) == body(theirs)
