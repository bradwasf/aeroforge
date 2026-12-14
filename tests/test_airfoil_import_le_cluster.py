"""LE-start (LE → TE → LE) files whose far-end rows lie within a few printed units (issue #244).

A TE row repeated a few printed units away, next to a narrow open TE, makes the far end of an
LE-start file a cluster of rows at the resolution of the print. Each such file must import as
the TE-start file of the same rows, or be refused with a typed ``ambiguous_order`` error. The
rule for the cluster: a segment at the far point that is read as a surface, but that rounding
the printed values (±½ unit per coordinate) could turn across the chord, gives a second reading;
if that reading puts the TE more than √2 printed units away, the file is refused.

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


# ---------------------------------------------------------------- imported as the TE-start file
def test_one_unit_repeat_inside_a_narrow_gap_takes_the_long_segment():
    """NACA 0018 with a 5e-4 c gap at 4 decimals, the lower TE row repeated one unit up: the far
    run TE_l → repeat → TE_u is 1 + 4 units, below the resolved size, and does not fold back.
    The near-duplicate rule now applies there too: the 4-unit segment is the gap, as in the
    TE-start file (it was the 1-unit segment)."""
    rows, le = _repeat("0018gap5e-4", "L", (0, 1), 1, 4)
    te_txt, le_txt = _texts(rows, le, 4, 0.0)
    te = import_airfoil(te_txt, normalise=False, surface_order="loop")
    r = import_airfoil(le_txt, normalise=False)
    assert "le_start_near_duplicate_row" in r.codes()
    assert r.te_gap == te.te_gap
    assert float(np.max(np.abs(np.asarray(r.coordinates) - np.asarray(te.coordinates)))) <= 1e-12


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
    repeating either TE row (the TE-start file reads a 1-unit gap, the section has 4 units), so
    the near-duplicate rule is not applied and the file is refused, as before."""
    rows, le = _repeat("6418gap5e-4", "U", (0, -1), 5, 4)
    _, le_txt = _texts(rows, le, 4, 0.0)
    assert _refusal(le_txt).code == "ambiguous_order"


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
def _gap_could_be_across(te_rows: np.ndarray, le_rows: np.ndarray, unit: float) -> bool:
    """Whether the TE-start file's gap segment (last row → first row) is at least 60° from the
    chord for some rounding of the printed values (worst case: the angle + asin(√2 u/ℓ))."""
    g = te_rows[0] - te_rows[-1]
    length = float(np.hypot(*g))
    if length == 0.0:
        return False
    mid = 0.5 * (le_rows[0] + le_rows[-1])
    far = le_rows[int(np.argmax(np.hypot(*(le_rows - mid).T)))]
    c = (far - mid) / float(np.hypot(*(far - mid)))
    theta = math.degrees(math.acos(min(1.0, abs(float(g @ c)) / length)))
    slack = math.degrees(math.asin(min(1.0, math.sqrt(2.0) * unit / length)))
    return theta + slack >= 60.0


@pytest.mark.parametrize("name", ["8304o", "0018gap5e-4", "6418gap5e-4"])
def test_remaining_differences_are_readings_the_le_start_rows_cannot_give(name):
    """TE rows repeated 1 or 5 printed units (across, along and diagonal to the chord, either
    surface) at 4 decimals, 0° and 31°. Every LE-start file is refused, or has its TE-start
    twin's shape (1e-4 c, the sweep's criterion), or has a twin that is itself refused, or is
    one of two cases the LE-start rows cannot decide:

    - the TE-start file's gap is within 60° of the chord even after worst-case rounding, so in
      LE-start order it is a surface by the split rules (a TE row repeated diagonally aft: the
      TE-start file reads a 5-unit 'gap' 9–42° from the chord, the LE-start file a closed TE);
    - after duplicate removal the LE-start rows are those of the section without the repeat,
      and the import equals that section's import."""
    u = 1e-4
    seen = {"same": 0, "refused": 0, "no reference": 0, "undecidable": 0}
    plain_loop, plain_le = _section(name)
    for which in ("U", "L"):
        for d in ((0, 1), (0, -1), (-1, 0), (1, 1)):
            for mult in (1, 5):
                rows, le = _repeat(name, which, d, mult, 4)
                for deg in (0.0, 31.0):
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
                    d_te = S.sym_dist(np.asarray(r.coordinates), np.asarray(te.coordinates))
                    if d_te <= 1e-4:
                        seen["same"] += 1
                        continue
                    rot = S.rot(rows, deg)
                    te_rows = S.fmt(rot, ".4f")[1]
                    le_rows = S.fmt(_le_start(rot, le), ".4f")[1]
                    _, plain_txt = _texts(plain_loop, plain_le, 4, deg)
                    plain = import_airfoil(plain_txt, raise_on_error=False)
                    same_as_plain = (
                        len(plain.coordinates) == len(r.coordinates)
                        and float(
                            np.max(
                                np.abs(np.asarray(plain.coordinates) - np.asarray(r.coordinates))
                            )
                        )
                        <= 1e-12
                    )
                    assert same_as_plain or not _gap_could_be_across(te_rows, le_rows, u), (
                        which,
                        d,
                        mult,
                        deg,
                        d_te,
                    )
                    seen["undecidable"] += 1
    assert sum(seen.values()) == 32, seen
    assert seen["same"] > 0, seen
