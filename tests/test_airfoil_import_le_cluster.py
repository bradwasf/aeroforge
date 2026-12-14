"""LE-start (LE → TE → LE) files whose far-end rows lie within a few printed units (issue #244).

A TE row repeated a few printed units away, next to a narrow open TE, makes the far end of an
LE-start file a cluster of rows at the resolution of the print. Each such file must import as
the TE-start file of the same rows, or be refused with a typed ``ambiguous_order`` error. Two
rules: a segment next to the TE that is read as a surface, but that rounding the printed values
(±½ unit per coordinate) could turn across the chord, gives a second reading; and in a far run
below the print's resolution every segment is a reading of the gap. A reading that puts the TE
more than √2 printed units from the one taken makes the file refused.

Tolerances fixed before the runs: the same rows in another order give the same points to
float64 round-off (1e-12), and a shape comparison uses the sweep's 1e-4 c (normalised chord).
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

from aeroforge.airfoil import AirfoilImportError, import_airfoil  # noqa: E402


def _le_start(rows: np.ndarray, le: int) -> np.ndarray:
    return np.vstack([rows[le:], rows[:le]])


def _section(name: str):
    if name == "8304o":
        return S.naca4(0.08, 0.3, 0.04, 30)
    if name == "0018gap5e-4":
        return S.naca4(0, 0, 0.18, 60, closed=True, gap=5e-4)
    if name == "6418gap5e-4":
        return S.naca4(0.06, 0.4, 0.18, 60, closed=True, gap=5e-4)
    if name == "0018gap2e-5":
        return S.naca4(0, 0, 0.18, 60, closed=True, gap=2e-5)
    raise ValueError(name)


def _repeat(name: str, which: str, d: tuple[float, float], mult: int, dec: int):
    """Selig rows with the upper TE row repeated before it (``U``) or the lower TE row
    repeated after it (``L``), `mult` printed units along ``d``; and the LE index."""
    loop, le = _section(name)
    dv = np.array(d, float) * mult * 10.0**-dec
    if which == "U":
        return np.vstack([loop[0] + dv, loop]), le + 1
    return np.vstack([loop, loop[-1] + dv]), le


def _texts(rows: np.ndarray, le: int, dec: int, deg: float) -> tuple[str, str]:
    rot = S.rot(rows, deg)
    return S.fmt(rot, f".{dec}f")[0], S.fmt(_le_start(rot, le), f".{dec}f")[0]


def _refusal(txt: str) -> AirfoilImportError:
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(txt)
    return ei.value


# ---------------------------------------------------------------- one text, two TE-start files
def test_same_le_start_text_from_two_te_start_files_is_refused():
    """NACA 0018, 5e-4 c gap, 4 decimals, 0°: the upper TE row repeated 3 units down and the
    lower TE row repeated 1 unit up land on the same printed row inside the vertical gap. The
    two LE-start files are the same text, in every LE-start order, while their TE-start files
    read different gaps (1e-4 c and 3e-4 c). One import can match at most one of them, so the
    text is refused: the far run (1 + 3 units) is below the print's resolution, and its two
    segments read as the gap put the TE 2 units apart. On main the text imported with the
    3e-4 c gap, matching only the second file."""
    texts = {}
    for which, d, mult in (("U", (0, -1), 3), ("L", (0, 1), 1)):
        rows, le = _repeat("0018gap5e-4", which, d, mult, 4)
        te_txt, le_txt = _texts(rows, le, 4, 0.0)
        body = _le_start(rows, le)
        texts[which] = (te_txt, le_txt, S.fmt(np.vstack([body, body[:1]]), ".4f")[0])
    assert texts["U"][0] != texts["L"][0]
    assert texts["U"][1:] == texts["L"][1:]
    gaps = sorted(round(import_airfoil(t[0]).te_gap, 6) for t in texts.values())
    assert gaps == [1e-4, 3e-4]
    for txt in texts["U"][1:]:
        e = _refusal(txt)
        assert e.code == "ambiguous_order"
        assert "resolution of the printed values" in e.diagnostic.message


# ---------------------------------------------------------------- refused: rounding decides
@pytest.mark.parametrize(
    ("name", "which", "d", "deg"),
    [
        ("8304o", "U", (0, -1), 0.0),  # repeat inside the 8-unit gap
        ("8304o", "U", (0, -1), 31.0),
        ("8304o", "L", (1, 1), 0.0),  # repeat diagonally aft: a 45° segment at the far point
    ],
)
def test_cluster_that_rounding_could_read_two_ways_is_refused(name, which, d, deg):
    """NACA 8304 (open TE, 8 printed units at 4 decimals) with a TE row repeated 5 units away.
    A 3.6–4.2-unit segment at the far point is 45–56° from the chord; rounding alone could turn
    it past 60°, which makes it part of the gap and moves the TE by 2 or more units. Before this
    rule these files imported 2–4e-4 c from their TE-start twins without an error."""
    rows, le = _repeat(name, which, d, 5, 4)
    _, le_txt = _texts(rows, le, 4, deg)
    e = _refusal(le_txt)
    assert e.code == "ambiguous_order"
    assert e.diagnostic.severity == "error"
    assert "printed precision" in e.diagnostic.message


def test_ambiguous_segment_on_the_far_side_of_the_gap_is_refused():
    """The 8304 file above with the LE row repeated at the end: the far point is now the other
    TE row, so the 3.6-unit segment at 56° borders the gap on the side away from the far
    point. The rule checks the segments either side of the gap, not only those at the far
    point; this file imported 3.6e-4 c from its TE-start twin when only those were checked."""
    rows, le = _repeat("8304o", "U", (0, -1), 5, 4)
    body = _le_start(rows, le)
    txt = S.fmt(np.vstack([body, body[:1]]), ".4f")[0]
    e = _refusal(txt)
    assert e.code == "ambiguous_order"
    assert "printed precision" in e.diagnostic.message


def test_closed_reading_through_a_wide_gap_is_refused():
    """NACA 0012 (open TE, 2520 printed units at 6 decimals) with the lower TE row repeated one
    unit forward. The far point is the lower TE row; the 1-unit segment to the repeat lies
    along the chord, so the rows read as a closed TE there, with the 2520-unit gap as the first
    segment of the upper surface (TE gap 0 instead of 2.52e-3 c). Rounding alone could turn
    a 1-unit segment across the chord, and that reading puts the TE 1260 units away: refused.
    The TE-start file of the same rows is refused too (``non_monotonic_surface``)."""
    loop, le = S.naca4(0, 0, 0.12, 12)
    rows = np.vstack([loop, loop[-1] + [-1e-6, 0.0]])
    te_txt, le_txt = _texts(rows, le, 6, 0.0)
    e = _refusal(le_txt)
    assert e.code == "ambiguous_order"
    assert "printed precision" in e.diagnostic.message
    te = import_airfoil(te_txt, raise_on_error=False)
    assert not te.ok


def test_folded_short_run_stays_refused():
    """NACA 6418, 5e-4 c gap, 4 decimals, upper TE row repeated 5 units down: the repeat lands
    one unit beyond the lower TE row, so the short far run folds back. The same rows arise from
    repeating either TE row (the TE-start file reads a 1-unit gap, the section has 4 units):
    refused, as on main."""
    rows, le = _repeat("6418gap5e-4", "U", (0, -1), 5, 4)
    _, le_txt = _texts(rows, le, 4, 0.0)
    assert _refusal(le_txt).code == "ambiguous_order"


# ---------------------------------------------------------------- readings that do not compete
def test_other_reading_within_rounding_does_not_refuse():
    """NACA 0018, 2e-5 c gap (2 units at 5 decimals), upper TE row repeated 1 unit aft, -17°.
    The LE-start rows read a closed TE at the repeat; the 1.1-unit segment next to it could be
    turned across the chord by rounding, and that reading puts the TE 1.1 printed units away:
    no more than rounding alone moves a point pair (√2 units), so the file imports. Its contour
    is within 1e-4 c of the TE-start file's, and its TE point within √2 units of the TE-start
    file's TE (the midpoint of its 2.2-unit gap)."""
    u = 1e-5
    rows, le = _repeat("0018gap2e-5", "U", (1, 0), 1, 5)
    te_txt, le_txt = _texts(rows, le, 5, -17.0)
    r = import_airfoil(le_txt)
    te = import_airfoil(te_txt)
    assert r.ok and te.ok
    assert S.sym_dist(np.asarray(r.coordinates), np.asarray(te.coordinates)) <= 1e-4
    r_raw = np.asarray(import_airfoil(le_txt, normalise=False).coordinates)
    te_raw = np.asarray(import_airfoil(te_txt, normalise=False).coordinates)
    te_r = 0.5 * (r_raw[0] + r_raw[-1])
    te_t = 0.5 * (te_raw[0] + te_raw[-1])
    assert u < float(np.hypot(*(te_r - te_t))) <= math.sqrt(2.0) * u


def test_other_reading_the_split_rules_refuse_does_not_compete():
    """NACA 0018, 5e-4 c gap, 4 decimals, lower TE row repeated 1 unit aft, 0°. The LE-start
    rows read the 4-unit gap between the repeat and the upper TE row; the 1-unit segment from
    the lower TE row to the repeat, along the chord, could be turned across by rounding. Read
    that way the far end is a 1 + 4-unit run that its own rules refuse, so it is no competing
    reading: the file imports, as its TE-start file does (same coordinates)."""
    rows, le = _repeat("0018gap5e-4", "L", (1, 0), 1, 4)
    te_txt, le_txt = _texts(rows, le, 4, 0.0)
    r = import_airfoil(le_txt, normalise=False)
    te = import_airfoil(te_txt, normalise=False)
    assert r.ok and te.ok
    assert r.te_gap == pytest.approx(te.te_gap, abs=1e-12)
    assert len(r.coordinates) == len(te.coordinates)
    assert float(np.max(np.abs(np.asarray(r.coordinates) - np.asarray(te.coordinates)))) <= 1e-12


# ---------------------------------------------------------------- unchanged
@pytest.mark.parametrize(
    ("m", "p", "t", "n", "closed", "deg"),
    [
        (0.06, 0.4, 0.12, 80, True, 31.0),  # closed TE, 4-unit segments at 17° and 31°
        (0.09, 0.4, 0.12, 80, True, 31.0),
        (0.0, 0.0, 0.12, 160, True, 0.0),  # dense closed TE: 1–2-unit segments
        (0.0, 0.0, 0.12, 160, False, 0.0),  # dense open TE
        (0.08, 0.3, 0.04, 30, False, 0.0),  # 8-unit open TE, no repeat
    ],
)
def test_sections_without_a_repeated_row_still_import_at_4_decimals(m, p, t, n, closed, deg):
    """Dense or narrow trailing edges printed at 4 decimals keep importing as their TE-start
    twins: rounding could not move their segments at the far point across the 60° threshold
    by enough to change the TE by more than √2 units."""
    loop, le = S.naca4(m, p, t, n, closed=closed)
    te_txt, le_txt = _texts(loop, le, 4, deg)
    te = import_airfoil(te_txt, normalise=False, surface_order="loop", raise_on_error=False)
    r = import_airfoil(le_txt, normalise=False, raise_on_error=False)
    assert len(r.coordinates) == len(te.coordinates)
    assert float(np.max(np.abs(np.asarray(r.coordinates) - np.asarray(te.coordinates)))) <= 1e-12
    assert r.ok == te.ok


def test_full_precision_rows_are_not_affected():
    """With full-precision rows the rounding slack is ~1e-12 of a unit, so the repeated-row file
    that is refused at 4 decimals (8304, repeat inside the gap) is decided by the steepness
    rules alone, as before: it imports."""
    rows, le = _repeat("8304o", "U", (0, -1), 5, 4)
    r = import_airfoil(S.fmt(_le_start(rows, le), "repr")[0], raise_on_error=False)
    assert "order_le_start_loop" in r.codes()


# ---------------------------------------------------------------- what remains
_DIRECTIONS = ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _angle_range(p: np.ndarray, q: np.ndarray, c: np.ndarray, unit: float) -> tuple[float, float]:
    """The angle of segment p→q to the chord direction c, in degrees, widened by the most
    rounding the printed values (±½ unit per coordinate) can turn it: asin(√2 u/ℓ)."""
    g = q - p
    length = float(np.hypot(*g))
    theta = math.degrees(math.acos(min(1.0, abs(float(g @ c)) / length)))
    slack = math.degrees(math.asin(min(1.0, math.sqrt(2.0) * unit / length)))
    return theta - slack, theta + slack


def _kind_of_difference(te_rows: np.ndarray, le_rows: np.ndarray, te_dist: float, u: float) -> str:
    """Why an LE-start file that imports differs from its TE-start twin, from the twin's rows
    (gap: last row → first row; the segments either side of it are surfaces)."""
    if np.array_equal(te_rows[0], te_rows[-1]):
        return "twin closed by a copy of its first row"
    mid = 0.5 * (le_rows[0] + le_rows[-1])
    far = le_rows[int(np.argmax(np.hypot(*(le_rows - mid).T)))]
    c = (far - mid) / float(np.hypot(*(far - mid)))
    if _angle_range(te_rows[-1], te_rows[0], c, u)[1] < 60.0:
        return "twin's gap is a surface at every rounding"
    sides = (
        _angle_range(te_rows[0], te_rows[1], c, u),
        _angle_range(te_rows[-2], te_rows[-1], c, u),
    )
    if max(lo for lo, _ in sides) > 60.0:
        return "twin's surface is across the chord at every rounding"
    if te_dist <= math.sqrt(2.0) * u * (1 + 1e-9):
        return "TE within rounding"
    if any(lo <= 60.0 < 0.5 * (lo + hi) for lo, hi in sides):
        return "twin's surface is across the chord as printed (one-directional)"
    return "unexplained"


@pytest.mark.parametrize("name", ["8304o", "0018gap5e-4", "6418gap5e-4"])
def test_remaining_differences_are_readings_the_le_start_rows_cannot_give(name):
    """Each TE row repeated 1, 2, 3 and 5 printed units in 8 directions at 4 decimals, 0°, 31°
    and -17° (192 files). Every LE-start file is refused, or has its TE-start twin's shape
    (1e-4 c, the sweep's criterion), or has a twin that is itself refused, or differs for a
    reason the LE-start rows cannot resolve:

    - the twin's gap is within 60° of the chord even after worst-case rounding, so the
      LE-start rules read it as a surface (a TE row repeated aft: the TE-start file closes on
      a 'gap' along the chord);
    - the twin reads as a surface a segment next to its gap that is across the chord after any
      rounding, which no LE-start reading does;
    - the twin's last row is a copy of its first (a repeat printed onto the other TE row), so it
      reads a closed TE, while the LE-start file drops the copy as a duplicate;
    - the two TE points are within √2 printed units, what rounding alone moves a point pair
      (the sweep's 1e-4 c is one printed unit at 4 decimals);
    - the twin's reading needs a segment that is across the chord as printed to be a surface,
      which rounding could do; the rule considers rounding only the other way (a surface
      turned across), so such a file keeps its as-printed reading."""
    u = 1e-4
    seen: dict[str, int] = {"same": 0, "refused": 0, "no reference": 0}
    for which in ("U", "L"):
        for d in _DIRECTIONS:
            for mult in (1, 2, 3, 5):
                rows, le = _repeat(name, which, d, mult, 4)
                for deg in (0.0, 31.0, -17.0):
                    te_txt, le_txt = _texts(rows, le, 4, deg)
                    try:
                        r = import_airfoil(le_txt, raise_on_error=False)
                    except AirfoilImportError as e:
                        assert e.diagnostic.severity == "error"
                        seen["refused"] += 1
                        continue
                    if not r.ok:
                        seen["refused"] += 1
                        continue
                    try:
                        te = import_airfoil(te_txt, raise_on_error=False)
                    except AirfoilImportError:
                        te = None
                    if te is None or not te.ok:  # the TE-start file itself has no reading
                        seen["no reference"] += 1
                        continue
                    if S.sym_dist(np.asarray(r.coordinates), np.asarray(te.coordinates)) <= 1e-4:
                        seen["same"] += 1
                        continue
                    a = np.asarray(import_airfoil(le_txt, normalise=False).coordinates)
                    b = np.asarray(import_airfoil(te_txt, normalise=False).coordinates)
                    te_dist = float(np.hypot(*(0.5 * (a[0] + a[-1]) - 0.5 * (b[0] + b[-1]))))
                    rot = S.rot(rows, deg)
                    kind = _kind_of_difference(
                        S.fmt(rot, ".4f")[1], S.fmt(_le_start(rot, le), ".4f")[1], te_dist, u
                    )
                    assert kind != "unexplained", (which, d, mult, deg)
                    seen[kind] = seen.get(kind, 0) + 1
    assert sum(seen.values()) == 192, seen
    assert seen["same"] > 0, seen
