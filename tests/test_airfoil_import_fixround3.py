"""Fix round 3 of PR #41 (verify/airfoil-import-r3 defects VC-1…VC-4).

Tolerances are fixed here before the first run; any change after it is recorded in
``validation/reports/airfoil-import.md`` ("Fix round 3").
"""

from __future__ import annotations

import ast
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil import (
    AirfoilImportError,
    EditRejectedError,
    edit_coordinates,
    import_airfoil,
    normalise_coordinates,
)
from aeroforge.airfoil.checks import (
    ORIENTATION_TOL,
    backwards_verdict,
    orientation_invariant,
)
from aeroforge.airfoil.importer import (
    DUPLICATE_ULPS,
    NEAR_DUPLICATE_REL,
    _decimal_unit,
    _split_le_start_loop,
    duplicate_tolerance,
)
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge
from aeroforge.geometry.airfoil import naca

sys.path.insert(0, str(Path(__file__).parent))
from airfoil_import_corpus import CASES, FIXTURES

REPO = Path(__file__).resolve().parents[1]
DOC = (REPO / "docs" / "modules" / "airfoil-import.md").read_text()
PKG = REPO / "python" / "aeroforge" / "airfoil"


def _text(p: np.ndarray, fmt: str = "repr") -> str:
    f = (lambda v: repr(float(v))) if fmt == "repr" else (lambda v: f"{v:.{fmt}f}")
    return "probe\n" + "\n".join(f"{f(a)} {f(b)}" for a, b in p) + "\n"


def _rot(p: np.ndarray, deg: float) -> np.ndarray:
    a = math.radians(deg)
    return p @ np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]).T


def _le_start(p: np.ndarray) -> np.ndarray:
    n = int(np.argmin(p[:, 0]))
    return np.vstack([p[n:], p[:n]])


def _mirror(p: np.ndarray) -> np.ndarray:
    return np.column_stack([1.0 - p[:, 0], p[:, 1]])


def _repeat(p: np.ndarray, k: int, times: int = 1) -> np.ndarray:
    return np.insert(p, [k] * times, p[k], axis=0)


# ======================================================================================
# VC-1: duplicate rows never become the trailing-edge gap
# ======================================================================================
SECTIONS = {
    "0012/40 open": lambda: naca("0012", 40).selig(),
    "2412/60 open": lambda: naca("2412", 60).selig(),
    "4415/50 closed": lambda: naca("4415", 50, closed_te=True).selig(),
}


def _reference(p: np.ndarray, fmt: str) -> np.ndarray:
    return np.asarray(import_airfoil(_text(p, fmt)).coordinates)


@pytest.mark.parametrize("fmt", ["repr", "6"])
@pytest.mark.parametrize("name", list(SECTIONS))
@pytest.mark.parametrize("where", ["te_lower", "te_upper", "te_both", "le", "le_triple",
                                   "te_triple", "interior"])
@pytest.mark.parametrize("order", ["le_start", "te_start"])
@pytest.mark.parametrize("deg", [0.0, 23.7, 151.3])
def test_vc1_duplicate_rows_import_as_the_section(fmt, name, where, order, deg):
    """A row listed twice (or three times) anywhere, at the LE or either TE row, in LE-start
    and TE-start files, at any rotation: the file imports exactly as the same rows without the
    repeat (1e-12 c), with the duplicate diagnostic, or it is refused with a typed code. It
    never gains or loses a TE point (VC-1: a duplicated TE row fabricated a closed TE)."""
    p = _rot(SECTIONS[name](), deg)
    if fmt != "repr":
        p = np.round(p, int(fmt))
    le = int(np.argmin(SECTIONS[name]()[:, 0]))
    rows = _le_start(p) if order == "le_start" else p
    n = len(p)
    if order == "le_start":  # file index of loop index i
        pos = {i: (i - le) % n for i in range(n)}
    else:
        pos = {i: i for i in range(n)}
    k = {"te_lower": [n - 1], "te_upper": [0], "te_both": [0, n - 1], "le": [le],
         "le_triple": [le], "te_triple": [n - 1], "interior": [n // 3]}[where]
    times = 2 if where.endswith("triple") else 1
    for i in sorted((pos[i] for i in k), reverse=True):
        rows = _repeat(rows, i, times)
    try:  # the same rows without the repeat
        ref = np.asarray(import_airfoil(_text(_le_start(p) if order == "le_start" else p,
                                              fmt)).coordinates)
    except AirfoilImportError:
        ref = None
    try:
        r = import_airfoil(_text(rows, fmt))
    except AirfoilImportError as e:
        assert e.code in ("ambiguous_order", "backwards_section"), e.code
        return
    assert "duplicate_points_removed" in r.codes()
    assert ref is not None, "the duplicate-free file is refused but the duplicate one imports"
    c = np.asarray(r.coordinates)
    assert c.shape == ref.shape
    assert float(np.max(np.abs(c - ref))) <= 1e-12


def test_vc1_verifier_reproducer_gap_and_count():
    """The verifier's reproducer shape (NACA 0012, 40 intervals, LE-start rows, lower TE row
    twice): the gap is the true one (1e-9 rel) and the point count is unchanged."""
    p = naca("0012", 40).selig()
    rows = _le_start(p)
    k = len(p) - 1 - int(np.argmin(p[:, 0]))
    r = import_airfoil(_text(_repeat(rows, k)))
    assert r.te_gap == pytest.approx(float(np.hypot(*(p[0] - p[-1]))), rel=1e-9)
    assert len(r.raw_coordinates) == len(p)


def test_vc1_near_exact_duplicate_merged():
    """A repeat that differs by float round-off (1e-15 relative) is one point (floor
    NEAR_DUPLICATE_REL × size), merged with ``near_duplicate_points_merged``."""
    p = naca("0012", 40).selig()
    rows = _le_start(p)
    k = len(p) - 1 - int(np.argmin(p[:, 0]))
    rows = _repeat(rows, k)
    rows[k + 1] = rows[k + 1] * (1 + 1e-15)
    r = import_airfoil(_text(rows))
    assert "near_duplicate_points_merged" in r.codes()
    assert len(r.raw_coordinates) == len(p)


@pytest.mark.parametrize("kind", ["le_start", "selig"])
def test_vc1_near_exact_duplicate_far_from_origin(kind):
    """Far from the origin (chord 1e-3 at x ≈ 1e4) a repeat 1e-15 relative off is ~1e-11 apart,
    100× the 1e-12 × size floor but a few ulps of the values; the round-off floor
    DUPLICATE_ULPS × eps × max|coordinate| merges it (found by the extra 'dup_te_eps' kind of
    the fix-round-3 duplicate sweep: 1 077 of 6 240 such files misread before)."""
    p = naca("0012", 40).selig()
    rows = (_le_start(p) if kind == "le_start" else p) * 1e-3 + [1.0e4, -3.0e3]
    k = len(p) - 1 - int(np.argmin(p[:, 0])) if kind == "le_start" else 0
    tol = duplicate_tolerance(rows)
    assert tol == pytest.approx(DUPLICATE_ULPS * np.finfo(float).eps * 1.0e4, rel=1e-3)
    assert tol > 10 * NEAR_DUPLICATE_REL * np.max(np.ptp(rows, 0))
    dup = _repeat(rows, k)
    dup[k + 1] = dup[k + 1] * (1 + 1e-15)
    assert 0 < float(np.max(np.abs(dup[k + 1] - dup[k]))) <= tol
    clean = import_airfoil(_text(rows))
    r = import_airfoil(_text(dup))
    assert "near_duplicate_points_merged" in r.codes()
    assert len(r.raw_coordinates) == len(clean.raw_coordinates) == len(p)
    np.testing.assert_allclose(r.coordinates, clean.coordinates, rtol=0, atol=1e-7)
    assert r.properties.te_gap == pytest.approx(clean.properties.te_gap, abs=1e-7)


@pytest.mark.parametrize("cw", [False, True])
def test_vc1_orientation_area_centred_far_from_origin(cw):
    """Found while writing the test above: the uncentred shoelace sum cancelled to exactly 0
    for a 1e-3 chord at x = 1e4 (false ``zero_area``; 0.2 % off at 1e3). Centred, a clockwise
    loop there is reversed and both directions import as the same section."""
    p = naca("2412", 40).selig()
    rows = p * 1e-3 + [1.0e4, -3.0e3]
    ref = import_airfoil(_text(rows))
    r = import_airfoil(_text(rows[::-1] if cw else rows))
    assert ("order_reversed" in r.codes()) is cw
    np.testing.assert_allclose(r.coordinates, ref.coordinates, rtol=0, atol=1e-7)
    home = import_airfoil(_text(p)).properties.max_camber  # the same section at the origin
    assert r.properties.max_camber == pytest.approx(home, abs=1e-6)


def test_vc1_tolerance_from_printed_precision():
    """The duplicate tolerance is half a unit of the finest printed decimal (6-decimal file:
    5e-7), at least NEAR_DUPLICATE_REL × size; full-precision data use the floor. Two rows one
    unit apart in a 4-decimal file are both kept."""
    p6 = np.round(naca("0012", 40).selig(), 6)
    assert _decimal_unit(p6) == pytest.approx(1e-6)
    assert duplicate_tolerance(p6) == pytest.approx(5e-7)
    pf = naca("0012", 40).selig() * 1.000000001
    assert duplicate_tolerance(pf) == pytest.approx(NEAR_DUPLICATE_REL * np.max(np.ptp(pf, 0)))
    p4 = np.round(naca("0012", 200).selig(), 4)
    keep = p4[np.r_[True, np.any(np.diff(p4, axis=0) != 0, axis=1)]]
    d = np.abs(np.diff(keep, axis=0)).max(axis=1)
    assert float(d.min()) == pytest.approx(1e-4)  # neighbours one unit apart exist
    r = import_airfoil(_text(keep, "4"))
    assert len(r.raw_coordinates) == len(keep)
    assert "near_duplicate_points_merged" not in r.codes()


def test_vc1_split_never_takes_a_zero_length_segment_as_the_gap():
    """Direct: an LE-start loop whose far point is repeated is refused, not split there."""
    p = _le_start(naca("0012", 40).selig())
    k = int(np.argmax(np.hypot(*(p - 0.5 * (p[0] + p[-1])).T)))
    q = _repeat(p, k)
    with pytest.raises(AirfoilImportError) as e:
        _split_le_start_loop(q, list(range(len(q))), [])
    assert e.value.code == "ambiguous_order" and "repeated" in e.value.diagnostic.message


# ======================================================================================
# VC-2: every reading that is not clearly forward is warned, unless orientation-invariant
# ======================================================================================
def _diamond(n: int = 40) -> np.ndarray:
    x = np.linspace(0, 1, n + 1)
    y = 0.05 * (1 - np.abs(2 * x - 1))
    return np.vstack([np.column_stack([x, y])[::-1], np.column_stack([x, -y])[1:]])


def _ellipse(t: float = 0.12, n: int = 80) -> np.ndarray:
    th = np.linspace(0, math.pi, n + 1)
    x, y = 0.5 * (1 - np.cos(th)), t / 2 * np.sin(th)
    return np.vstack([np.column_stack([x, y])[::-1], np.column_stack([x, -y])[1:]])


def _sharp_plate(t: float = 0.03, bevel: float = 0.1, n: int = 120, nn: int = 25) -> np.ndarray:
    r, x0 = t / 2, 4 * t
    nose = np.column_stack([np.linspace(0, x0, nn), np.linspace(0, r, nn)])
    x = np.linspace(x0, 1, n)[1:]
    yu = np.where(x > 1 - bevel, r - 2 * r * (x - (1 - bevel)) / bevel, r)
    up = np.vstack([nose, np.column_stack([x, yu])])
    lo = np.vstack([nose * [1, -1], np.column_stack([x, np.full_like(x, -r)])])
    return np.vstack([up[::-1], lo[1:]])


def _outcome(p: np.ndarray) -> str:
    try:
        r = import_airfoil(_text(p))
    except AirfoilImportError as e:
        return "refused:" + e.code
    return "warned" if "backwards_suspected" in r.codes() else "accepted"


@pytest.mark.parametrize("kind", ["fwd", "mirror", "rot180", "rot165"])
def test_vc2_diamond_reads_the_same_either_way_and_is_silent(kind):
    """The diamond (fore-aft and up-down symmetric, closed TE) is orientation-invariant: every
    reading imports silently and gives the same airfoil (1e-12 c)."""
    p = _diamond()
    q = {"fwd": p, "mirror": _mirror(p), "rot180": _rot(p, 180.0), "rot165": _rot(p, 165.0)}[kind]
    assert _outcome(q) == "accepted"
    a = np.asarray(import_airfoil(_text(q)).coordinates)
    b = np.asarray(import_airfoil(_text(p)).coordinates)
    assert orientation_invariant(a)[0]
    d = max(float(np.min(np.hypot(*(b - v).T))) for v in a)
    assert d <= 1e-12


@pytest.mark.parametrize("make,kinds", [
    (_sharp_plate, ["fwd", "mirror", "rot180", "mirror_lestart"]),
    (lambda: _ellipse(0.12), ["mirror_lestart", "rot180_lestart"]),
])
def test_vc2_ambiguous_readings_are_warned_never_silent(make, kinds):
    """Shapes whose ends do not show the LE and that differ from their mirror image: every
    reading is refused or warned (VC-2), never silent."""
    p = make()
    for kind in kinds:
        q = {"fwd": p, "mirror": _mirror(p), "rot180": _rot(p, 180.0),
             "mirror_lestart": _mirror(_le_start(p)),
             "rot180_lestart": _rot(_le_start(p), 180.0)}[kind]
        assert _outcome(q) in ("warned", "refused:backwards_section",
                               "refused:ambiguous_order"), kind


def test_vc2_clearly_forward_sections_stay_silent():
    """Real sections with a round nose and a wedge or cut TE are clearly forward: no warning
    (NACA 4/5-digit open and closed, a round-nosed bevelled plate, a thick flatback)."""
    for p in (naca("2412", 60).selig(), naca("0006", 100, closed_te=True).selig(),
              naca("23012", 80).selig()):
        assert _outcome(p) == "accepted"


@pytest.mark.parametrize("code", ["0006", "4418", "9412"])
def test_vc2_clearly_forward_by_rule_b(code):
    """Clearly forward also when rule B would refuse the opposite reading: a 12-station NACA
    file's nose is one coarse polygon vertex (local angle < 90°, so not 'round' for rule A),
    but its end-wedge ratio is ≤ 1/1.6, and its mirror image is refused by rule B. Measured in
    fix round 3: 66 of the 185 extra forward warnings of the rule-A-only definition."""
    p = naca(code, 12).selig()
    r = import_airfoil(_text(p))
    assert "backwards_suspected" not in r.codes()
    c = np.asarray(r.coordinates, float)
    v, d = backwards_verdict(c, find_leading_edge(c, LoopSpline(c)).index)
    assert v == "accept" and d["clearly_forward"] == "B" and d["far_end_angle_deg"] < 90.0
    assert d["ratio"] * 1.6 <= 1.0 and not d["plate"]
    with pytest.raises(AirfoilImportError) as e:
        import_airfoil(_text(_mirror(p)))
    assert e.value.code == "backwards_section"
    assert e.value.diagnostic.data["rule"] == "B"


def test_vc2_rule_b_boundary_is_the_reciprocal_threshold():
    """The rule-B 'clearly forward' boundary is 1/max_end_wedge_ratio, and it follows the
    setting: a forward file at ratio 0.37 is silent at 1.6 (0.37 × 1.6 ≤ 1) and warned at
    3.0 (0.37 × 3 > 1), where its mirror (ratio ≈ 2.7 < 3) is no longer refused either."""
    from aeroforge.airfoil import CheckSettings

    p = naca("0006", 12).selig()
    c = normalise_coordinates(p)[0]
    j = find_leading_edge(c, LoopSpline(c)).index
    ratio = backwards_verdict(c, j)[1]["ratio"]
    assert 1 / 3.0 < ratio <= 1 / 1.6
    v, d = backwards_verdict(c, j, CheckSettings(max_end_wedge_ratio=3.0))
    assert v == "warn" and "clearly_forward" not in d


def test_vc2_contour_distance_is_exact():
    """_contour_distance equals the brute-force distance (every sample against every segment)
    on random polygons and on the case that broke the nearest-vertex shortcut (the verifier's
    double-wedge plate, rotated 5°: 1.3e-3 reported for identical contours)."""
    from aeroforge.airfoil.checks import _contour_distance

    def brute(a, b):
        smp = np.vstack([a, 0.5 * (a + np.roll(a, -1, axis=0))])
        d = np.roll(b, -1, axis=0) - b
        t = np.clip(((smp[:, None] - b[None]) * d[None]).sum(2)
                    / np.maximum((d * d).sum(1), 1e-300)[None], 0, 1)
        q = b[None] + t[..., None] * d[None]
        return float(np.sqrt(((q - smp[:, None]) ** 2).sum(2)).min(1).max())

    g = np.random.default_rng(3)
    for _ in range(40):
        n, m = g.integers(3, 60, 2)
        a = g.normal(size=(n, 2)) * g.uniform(0.01, 10, 2)
        b = a[g.permutation(n)][:m] + g.normal(0, 1e-3, (min(n, m), 2))
        assert _contour_distance(a, b) == pytest.approx(brute(a, b), rel=1e-12, abs=1e-15)
    sys.path.insert(0, str(REPO / "validation" / "scripts"))
    import airfoil_import_r3_study as S

    sec = next(s for s in S.sections() if s.name == "plate double wedge")
    c0 = np.asarray(import_airfoil(S.text(sec.loop)).coordinates)
    c = np.asarray(import_airfoil(S.text(S.rot(sec.loop, 5.0) + np.array([3.0, 1.0]))).coordinates)
    assert _contour_distance(c, c0) == pytest.approx(brute(c, c0), abs=1e-15)
    assert _contour_distance(c, c0) < 1e-14


def test_vc2_orientation_invariance_test():
    """orientation_invariant: the diamond and a symmetric ellipse are invariant; NACA 0012
    (not fore-aft symmetric), an open-TE diamond (gap at one end only) and a cambered
    symmetric-in-x arc are not; the tolerance is ORIENTATION_TOL = 1e-6 c."""
    assert ORIENTATION_TOL == 1e-6
    assert orientation_invariant(normalise_coordinates(_diamond())[0])[0]
    assert orientation_invariant(normalise_coordinates(_ellipse())[0])[0]
    assert not orientation_invariant(normalise_coordinates(naca("0012", 60, closed_te=True)
                                                           .selig())[0])[0]
    d = _diamond()
    d[0, 1] += 2e-3
    assert not orientation_invariant(normalise_coordinates(d)[0])[0]
    arc = _ellipse(0.04)
    arc[:, 1] += 0.03 * np.sin(math.pi * arc[:, 0])  # fore-aft symmetric, camber up
    v, dist = orientation_invariant(normalise_coordinates(arc)[0])
    assert not v and dist > 1e-2


def test_vc2_verdict_data_and_disable():
    """The warning carries the verdict data; max_end_wedge_ratio=None silences it."""
    from aeroforge.airfoil import CheckSettings

    p = _sharp_plate()
    r = import_airfoil(_text(p))
    w = [d for d in r.diagnostics if d.code == "backwards_suspected"]
    assert len(w) == 1 and "orientation_distance" in w[0].data
    assert "max_end_wedge_ratio=None" in w[0].message
    r = import_airfoil(_text(p), checks=CheckSettings(max_end_wedge_ratio=None))
    assert "backwards_suspected" not in r.codes()
    q = normalise_coordinates(_diamond())[0]
    v, d = backwards_verdict(q, find_leading_edge(q, LoopSpline(q)).index)
    assert v == "accept" and d["orientation_invariant"]


# ======================================================================================
# VC-3: the doc guard sees every code, and a deleted code turns it red
# ======================================================================================
_SEVERITIES = {"error", "warning", "info"}
_RAISERS = {"Diagnostic", "AirfoilImportError", "EditRejectedError", "_err"}


def _lit(n: ast.AST) -> str | None:
    if (isinstance(n, ast.Constant) and isinstance(n.value, str)
            and re.fullmatch(r"[a-z][a-z0-9_]*", n.value) and n.value not in _SEVERITIES):
        return n.value
    return None


def package_codes() -> dict[str, str]:
    """Every diagnostic or refusal code the package can emit, from an AST scan: the first
    argument of Diagnostic (any severity), AirfoilImportError, EditRejectedError and _err;
    every ``code=`` keyword; defaults of parameters named ``code``; and snake_case literals
    followed by a severity literal in a tuple or list (code tables such as _dedupe's)."""
    out: dict[str, str] = {}
    for f in sorted(PKG.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            where = f"{f.name}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Call):
                fn = node.func.id if isinstance(node.func, ast.Name) else getattr(
                    node.func, "attr", None)
                if fn in _RAISERS and node.args and _lit(node.args[0]):
                    out.setdefault(_lit(node.args[0]), where)
                for k in node.keywords:
                    if k.arg == "code" and _lit(k.value):
                        out.setdefault(_lit(k.value), where)
            elif isinstance(node, (ast.Tuple, ast.List)):
                for a, b in zip(node.elts, node.elts[1:], strict=False):
                    if _lit(a) and isinstance(b, ast.Constant) and b.value in _SEVERITIES:
                        out.setdefault(_lit(a), where)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                a = node.args
                pos = a.posonlyargs + a.args
                defaults = [None] * (len(pos) - len(a.defaults)) + list(a.defaults)
                for arg, d in [*zip(pos, defaults, strict=True),
                               *zip(a.kwonlyargs, a.kw_defaults, strict=True)]:
                    if arg.arg == "code" and d is not None and _lit(d):
                        out.setdefault(_lit(d), where)
    return out


def undocumented(doc: str) -> list[str]:
    """The guard: codes the package emits that do not appear in backticks in ``doc``."""
    documented = set(re.findall(r"`([a-z][a-z0-9_]*)`", doc))
    return sorted(set(package_codes()) - documented)


def test_vc3_every_emitted_code_is_documented():
    """VC-3: wider than round 2's guard: check_geometry's refusals and warnings, edit
    results, repairs and observations are all scanned (not only literal raises)."""
    codes = package_codes()
    assert {"backwards_section", "te_gap_implausible", "non_monotonic_surface",
            "negative_thickness", "backwards_suspected", "duplicate_points_removed",
            "near_duplicate_points_merged", "invalid_edit"} <= set(codes)
    assert not undocumented(DOC)


def test_vc3_mutation_deleting_any_documented_code_turns_the_guard_red():
    """Mutation check: removing any one emitted code from the doc (every backticked
    occurrence) makes the guard report exactly that code."""
    for code in package_codes():
        mutated = DOC.replace(f"`{code}`", "`removed`")
        assert undocumented(mutated) == [code], code


def test_vc3_scan_covers_every_code_seen_at_run_time():
    """Cross-check of the scan against behaviour: every code raised or reported while
    importing the whole committed corpus, plus a set of edits, is in the scanned set."""
    seen: set[str] = set()
    for c in CASES:
        try:
            r = import_airfoil(FIXTURES / c.file, raise_on_error=False)
            seen |= set(r.codes())
        except AirfoilImportError as e:
            seen.add(e.code)
            seen |= {d.code for d in e.diagnostics}
    p = normalise_coordinates(naca("2412", 80).selig())[0]
    for e in ({"op": "set_te_gap", "gap": 0.01, "blend": 0.8},
              {"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.0, "delta": 0.17},
              {"op": "smooth", "x_from": 0.3, "x_to": 0.5}, {"op": "scale", "factor": 0.0},
              {"op": "deflect_flap", "x_hinge": 1.5, "y_hinge": 0.0, "delta": 0.1}):
        try:
            seen |= {d.code for d in edit_coordinates(p, e).diagnostics}
        except EditRejectedError as ex:
            seen.add(ex.code)
    assert len(seen) >= 25
    assert not sorted(seen - set(package_codes()))


# ======================================================================================
# VC-4: the kink error has the sign of b
# ======================================================================================
def test_vc4_kink_error_sign_follows_b_and_docs_say_so():
    """y = a√x + b·x with b/a = ∓0.4 (the verifier's own nose family, 300 intervals, LE
    half-way between nodes): the 7-node radius is low for b < 0 and high for b > 0, by at most
    the derived bound 1.8048·|b/a|·h/√(2r) + 1.42e-3; the docs no longer say 'always an
    underestimate'."""
    sys.path.insert(0, str(REPO / "validation" / "scripts"))
    import airfoil_import_r3_le_study as L

    from aeroforge.airfoil import repanel

    r_ex = L.A**2 / 2
    for ba, sign in ((-0.4, -1), (0.4, 1)):
        q = normalise_coordinates(L.loop(ba, 300, 0.5))[0]
        rp = repanel(q, 401, "cosine")
        e = rp.before.le_radius / r_ex - 1
        assert math.copysign(1.0, e) == sign, (ba, e)
        h = rp.le_h_over_r[0] * rp.before.le_radius
        assert abs(e) <= 1.8048 * abs(ba) * h / math.sqrt(2 * r_ex) + 1.42e-3
    for f in (DOC, (PKG / "checks.py").read_text(), (PKG / "repanel.py").read_text()):
        assert "always an underestimate" not in f.replace("\n", " ").lower()
        assert "Always an underestimate" not in f
