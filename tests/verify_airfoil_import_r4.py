"""Round-4 independent verification of PR #41 fix round 3 (c172c9a): focused re-check.

Pre-registered criteria: ``validation/reports/airfoil-import-verification.md``, "Round 4".
Sections, files and the reference rows come from this verifier's own generators
(``validation/scripts/airfoil_import_r4_study.py``); the reference distance is an own
brute-force point-to-polygon distance. Follow-ups (not merge-blocking under the round-4 brief)
are strict xfails whose reason starts with ``VD-F``.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "validation" / "scripts"))
import airfoil_import_r4_study as S  # noqa: E402

from aeroforge.airfoil import AirfoilImportError, import_airfoil, repanel  # noqa: E402
from aeroforge.airfoil.checks import _contour_distance, orientation_invariant  # noqa: E402
from aeroforge.airfoil.normalise import normalise_coordinates  # noqa: E402


def xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


def _outcome(txt: str, **kw):
    try:
        r = import_airfoil(txt, raise_on_error=False, **kw)
    except AirfoilImportError as e:
        return "refused:" + e.code, None
    errs = [d.code for d in r.diagnostics if d.severity == "error"]
    if errs:
        return "refused:" + errs[0], r
    return ("warned" if "backwards_suspected" in r.codes() else "silent"), r


# ======================================================================================
# R4.1 VC-1: duplicate rows
# ======================================================================================
_DUP_SECTIONS = {
    "0012o40": lambda: S.naca4(0, 0, 0.12, 40),
    "2412c100": lambda: S.naca4(0.02, 0.4, 0.12, 100, closed=True),
    "4415gap2e-5": lambda: S.naca4(0.04, 0.4, 0.15, 120, closed=True, gap=2e-5),
}


# a 1e-3 chord at 1e4 is only resolved by full-precision rows
_DUP_CASES = [(s, f, t) for s in sorted(_DUP_SECTIONS) for f in ("repr", ".6f", ".5f")
              for t in ("id", "rot", "far") if not (t == "far" and f != "repr")]


@pytest.mark.parametrize(("sname", "fmt", "tname"), _DUP_CASES)
def test_r4_repeated_rows_import_as_the_section_or_are_refused(sname, fmt, tname):
    """Every file kind (TE-start CCW/CW, LE-start CCW/CW, LE at both ends, closed TE listed
    once) × every repeated row (LE, two interior rows, each TE row, the TE row three times,
    both TE rows): accepted files have exactly the canonical Selig rows (first printed copy of
    each row, index identity), within 64 ulp of the largest coordinate. Refusals are allowed."""
    loop, le = _DUP_SECTIONS[sname]()
    sc, deg, off = S.DUP_TRANSFORMS[tname]
    bad, accepted = [], 0
    for kname, order in S.DUP_kinds(loop, le):
        for dname, dups in S.DUP_dup_positions(order, loop, le):
            rows, tags = S.DUP_build(loop, le, order, dups)
            q = S.rot(rows * sc, deg) + np.array(off)
            txt, printed = S.fmt(q, fmt)
            exp = S.DUP_expected(printed, tags, len(loop))
            keep = np.ones(len(exp), bool)
            keep[1:] = np.any(exp[1:] != exp[:-1], axis=1)
            exp = exp[keep]
            o, r = _outcome(txt, normalise=False)
            if o.startswith("refused"):
                continue
            accepted += 1
            c = np.asarray(r.coordinates)
            tol = 64 * np.finfo(float).eps * float(np.max(np.abs(printed)))
            if c.shape != exp.shape or float(np.max(np.abs(c - exp))) > tol:
                bad.append((kname, dname, o, len(c), len(exp)))
    assert accepted >= 10
    assert not bad, bad


def test_r4_tolerance_never_merges_distinct_printed_rows():
    """Thin TE (gap 2 printed units at 5 decimals) and dense cosine LE clustering (NACA 0006,
    400 intervals, 5 decimals; first x spacing 1.5e-5 c): the number of points kept equals
    the number of distinct consecutive printed rows exactly, and the TE gap is the printed one."""
    for loop, _ in (S.naca4(0.04, 0.4, 0.15, 120, closed=True, gap=2e-5), S.naca4(0, 0, 0.06, 400)):
        txt, printed = S.fmt(loop, ".5f")
        distinct = 1 + int(np.sum(np.any(printed[1:] != printed[:-1], axis=1)))
        r = import_airfoil(txt, normalise=False)
        assert len(r.coordinates) == distinct
        c = np.asarray(r.coordinates)
        assert np.array_equal(c[[0, -1]], printed[[0, -1]])


@xfail("VD-F1 (issue #175; follow-up, not merge-blocking: rare file kind): in an LE-start "
       "file with an open TE, a TE row listed twice with a one-unit difference (1e-6 c at 6 decimals) is a "
       "distinct row, so the duplicate tolerance rightly keeps it; _split_le_start_loop then "
       "scores the 1e-6 segment (steepness 0) as the TE gap. Result: ok=True, no warning, the TE "
       "gap 1e-6 c instead of 2.52e-3 c and the real gap made a surface segment (the VC-1 "
       "signature, one printed unit away from VC-1's exact repeat). NACA 0012 (own, 40 "
       "intervals), LE-start rows, lower TE row repeated with y + 1e-6, 6 decimals")
def test_vdf1_le_start_near_repeat_of_te_row_is_not_the_gap():
    loop, le = S.naca4(0, 0, 0.12, 40)
    idx = np.arange(len(loop))
    order = np.concatenate([idx[le:], idx[:le]])
    rows = loop[order]
    k = int(np.nonzero(order == len(loop) - 1)[0][0])
    rows = np.insert(rows, k + 1, rows[k] + [0.0, 1e-6], axis=0)
    o, r = _outcome(S.fmt(rows, ".6f")[0])
    true_gap = float(np.hypot(*(loop[0] - loop[-1])))
    assert o != "silent" or abs(r.te_gap - true_gap) < 1e-4, (o, r.te_gap if r else None)


# ======================================================================================
# R4.2 VC-2: own backward set
# ======================================================================================
def _ref(loop, le):
    o, r = _outcome(S.fmt(loop, ".6f")[0])
    if r is not None and not o.startswith("refused"):
        return np.asarray(r.coordinates), o
    te = 0.5 * (loop[0] + loop[-1])
    ch = te - loop[le]
    c = float(np.hypot(*ch))
    u = ch / c
    rm = np.array([[u[0], u[1]], [-u[1], u[0]]])
    return ((loop - loop[le]) @ rm.T) / c, o


_VDF2 = xfail("VD-F2 (issue #175; follow-up, not merge-blocking: rare file kind; also on the "
              "pre-fix-round-3 code 31077f5, so not a regression): an LE-start file of a flatback whose cut TE "
              "is sampled with points (closed through the base; round nose, t = 25 %, base "
              "0.05 c, 3 points per half + mid point), read forwards, 0° or 31°: "
              "_split_le_start_loop takes a base panel next to the far corner as the TE gap, "
              "so the base is split off-centre (gap 0.0062 c reported, true closed at the base "
              "mid row) and the lower half of the base lands in the wrong place: ok=True, no "
              "warning, 0.021 c from the TE-start import of the same rows")


@pytest.mark.parametrize("sname", [pytest.param(n, marks=_VDF2) if n == "flatback25_5b3" else n
                                   for n in sorted(S.BACK_SECTIONS)])
def test_r4_no_silent_reading_is_a_different_airfoil(sname):
    """Forward and backward (mirrored, 180°-rotated) files, TE-start and LE-start, at 0°, 31°
    and −64°, 6 decimals: a file imported without an error or a ``backwards_suspected``
    warning is the forward airfoil within 1e-4 c (own brute-force distance), unless the
    section's own forward Selig file is refused by the heuristic (a TE blunter than the
    nose; the user must turn the heuristic off)."""
    loop, le = S.BACK_SECTIONS[sname]()
    ref, o_ref = _ref(loop, le)
    bad = []
    for fk, p in S.BACK_forward_kinds(loop, le):
        for sense, q0 in (("fwd", p), ("mirror", p * [-1, 1]), ("rot180", -p)):
            for ang in S.BACK_ANGLES:
                o, r = _outcome(S.fmt(S.rot(q0, ang), ".6f")[0])
                if o != "silent":
                    continue
                d = S.sym_dist(np.asarray(r.coordinates), ref)
                if d > 1e-4 and o_ref != "refused:backwards_section":
                    bad.append((fk, sense, ang, round(d, 5)))
    assert not bad, bad


# ======================================================================================
# R4.5 the two extra fixes
# ======================================================================================
def test_r4_contour_distance_equals_brute_force():
    rng = np.random.default_rng(4)
    for trial in range(200):
        n = int(rng.integers(4, 50))
        a = rng.normal(size=(n, 2)) * rng.uniform(0.01, 10)
        if trial % 3 == 0:
            a[: n // 2] *= 1e-3
        b = rng.normal(size=(int(rng.integers(3, 50)), 2))
        d1, d2 = _contour_distance(a, b), S.polydist_bruteforce(a, b)
        assert abs(d1 - d2) <= 1e-12 * max(d2, 1e-300)


def test_r4_orientation_invariance_own_shapes():
    for mk, inv in ((lambda: S.biconvex(0.06, 0, 40), True), (lambda: S.ellipse(0.12, 60), True),
                    (lambda: S.biconvex(0.06, 0.02, 40), False),
                    (lambda: S.naca4(0, 0, 0.12, 40, closed=True), False)):
        assert orientation_invariant(mk()[0])[0] is inv


@pytest.mark.parametrize("reverse", [False, True])
def test_r4_far_from_origin_orientation(reverse):
    """Chord 1e-3 at (1e4, 3e3), repr rows, either direction: no false zero_area, same airfoil as
    at the origin to the float64 resolution of the input (1.8e-12 / 1e-3 c)."""
    p, _ = S.naca4(0.02, 0.4, 0.12, 40)
    ref = np.asarray(import_airfoil(S.fmt(p, "repr")[0]).coordinates)
    q = (p[::-1] if reverse else p) * 1e-3 + [1e4, 3e3]
    r = import_airfoil(S.fmt(q, "repr")[0])
    assert ("order_reversed" in r.codes()) is reverse
    assert float(np.max(np.abs(np.asarray(r.coordinates) - ref))) < 1e-8


# ======================================================================================
# R4.4 VC-4: sign of the kink error (own nose family)
# ======================================================================================
@pytest.mark.parametrize("ba", [-0.4, -0.2, 0.2, 0.4])
def test_r4_kink_error_has_the_sign_of_b(ba):
    """y = ±(a|u| + b·u² − c·u⁴), x = u² (own family, r = a²/2), 160 uniform u-intervals with the
    LE half-way between nodes: the 7-node radius error has the sign of b."""
    a = 0.178
    b = ba * a
    c = a + b - 0.001
    u = np.linspace(1, -1, 162)
    p = np.column_stack([u**2, np.sign(u) * (a * np.abs(u) + b * u**2 - c * u**4)])
    rp = repanel(normalise_coordinates(p)[0], 401, "cosine")
    e = rp.before.le_radius / (a * a / 2) - 1
    assert math.copysign(1.0, e) == math.copysign(1.0, ba)


# ======================================================================================
# R4.2c the new ambiguous_order refusals do not reach common database formats
# ======================================================================================
def _lednicer(loop, le, counts):
    up, lo = loop[: le + 1][::-1], loop[le:]
    s = "LEDNICER probe\n" + (f"{len(up)}. {len(lo)}.\n" if counts else "")
    s += "\n" + "\n".join(f"{x:.6f} {y:.6f}" for x, y in up)
    return s + "\n\n" + "\n".join(f"{x:.6f} {y:.6f}" for x, y in lo) + "\n"


@pytest.mark.parametrize("mk", [lambda: S.ellipse(0.12, 60), lambda: S.naca4(0, 0, 0.12, 60, closed=True),
                                lambda: S.flatback(0.25, 0.05, 60, 3)])
def test_r4_closed_round_or_cut_te_imports_from_selig_and_lednicer(mk):
    loop, le = mk()
    for txt in (S.fmt(loop, ".6f")[0], _lednicer(loop, le, True), _lednicer(loop, le, False)):
        o, _ = _outcome(txt)
        assert not o.startswith("refused"), o
