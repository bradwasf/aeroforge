"""LE-start (LE → TE → LE) files whose far end is more than one across-chord segment (issue #175).

Crafted files: a TE row listed twice one printed unit apart, and a cut (flatback) TE sampled with
points. Each LE-start file must import as the same airfoil as the TE-start file of the same rows,
or be refused with a typed ``ambiguous_order`` error. Tolerances are fixed before the run: the
same rows in another order give the same points to float64 round-off (1e-12), and the TE gap is
the printed one to one printed unit (1e-6 at 6 decimals).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "validation" / "scripts"))
import airfoil_import_r4_study as S  # noqa: E402

from aeroforge.airfoil import AirfoilImportError, import_airfoil  # noqa: E402

UNIT = 1e-6  # one printed unit at 6 decimals


def _txt(rows: np.ndarray) -> str:
    return S.fmt(rows, ".6f")[0]


def _le_start(rows: np.ndarray, le: int) -> np.ndarray:
    """Selig rows (TE_u → LE → TE_l) rewritten LE → lower → TE_l → TE_u → upper → (before LE)."""
    return np.vstack([rows[le:], rows[:le]])


def _same_airfoil(a, b) -> float:
    return float(np.max(np.abs(np.asarray(a.coordinates) - np.asarray(b.coordinates))))


def _errors(r) -> set[str]:
    return {d.code for d in r.diagnostics if d.severity == "error"}


def _le_vs_te_start(te_rows: np.ndarray, le_rows: np.ndarray, fmt: str) -> str:
    """Import the same printed rows in LE-start order and, as the reference, in TE-start order
    read as a loop (no normalisation, checks reported, not raised). The LE-start file must be refused outright with a typed error
    (``"refused"``) or split exactly where the TE-start file starts: same points, same TE gap,
    same check errors (``"same"``). Anything else is a silent mis-split and fails."""
    try:
        r = import_airfoil(S.fmt(le_rows, fmt)[0], normalise=False, raise_on_error=False)
    except AirfoilImportError as e:
        assert e.diagnostic.severity == "error" and e.code
        return "refused"
    # the TE-start rows read as a loop (stated, so a rotation the order rule cannot read is
    # still a reference)
    te = import_airfoil(
        S.fmt(te_rows, fmt)[0], normalise=False, raise_on_error=False, surface_order="loop"
    )
    assert "order_le_start_loop" in r.codes()
    assert len(r.coordinates) == len(te.coordinates)
    assert _same_airfoil(r, te) <= 1e-12
    assert r.te_gap == te.te_gap and _errors(r) == _errors(te)
    return "same"


# ---------------------------------------------------------------- near-repeated TE row
_SECTIONS = {
    "0012o40": lambda: S.naca4(0, 0, 0.12, 40),
    "4415o80": lambda: S.naca4(0.04, 0.4, 0.15, 80),
}


@pytest.mark.parametrize("sname", sorted(_SECTIONS))
@pytest.mark.parametrize("which", ["lower", "upper"])
@pytest.mark.parametrize("dy", [UNIT, -UNIT])
def test_near_repeated_te_row_is_not_taken_as_the_gap(sname, which, dy):
    """The LE-start file splits where the TE-start file of the same rows starts, also when
    the checks then refuse both (a row repeated away from the other TE row makes x run
    backwards at a cambered TE): same points, same gap, same error codes."""
    loop, le = _SECTIONS[sname]()
    loop = np.array([[float(f"{v:.6f}") for v in r] for r in loop])  # the printed rows
    # repeat one TE row one printed unit away (towards or away from the other TE row)
    if which == "lower":
        sel = np.insert(loop, len(loop), loop[-1] + [0.0, dy], axis=0)
    else:
        sel = np.insert(loop, 0, loop[0] + [0.0, dy], axis=0)
        le += 1
    true_gap = float(np.hypot(*(sel[0] - sel[-1])))
    te_start = import_airfoil(_txt(sel), normalise=False, raise_on_error=False)
    r = import_airfoil(_txt(_le_start(sel, le)), normalise=False, raise_on_error=False)
    assert "order_le_start_loop" in r.codes()
    assert "le_start_base_split" in r.codes()
    assert _errors(r) == _errors(te_start)
    assert abs(r.te_gap - true_gap) <= 1e-12, (r.te_gap, true_gap)
    assert len(r.coordinates) == len(te_start.coordinates) == len(sel)
    assert _same_airfoil(r, te_start) <= 1e-12


def test_near_repeated_te_row_cases_include_refused_and_accepted_files():
    """The eight cases above are not vacuous: the TE-start file is accepted in some and
    refused by the checks in others, and both kinds are compared point by point."""
    oks = set()
    for mk in _SECTIONS.values():
        for dy in (UNIT, -UNIT):
            loop, _ = mk()
            loop = np.array([[float(f"{v:.6f}") for v in r] for r in loop])
            sel = np.insert(loop, len(loop), loop[-1] + [0.0, dy], axis=0)
            oks.add(import_airfoil(_txt(sel), normalise=False, raise_on_error=False).ok)
    assert oks == {True, False}


# ---------------------------------------------------------------- flatback with a sampled base
def _base_without_mid(loop: np.ndarray, k: int) -> np.ndarray:
    """Open cut TE closed through the base with 2k points and no mid point; Selig TE-start
    rows start and end at the two base points nearest the middle."""
    tu, tl = loop[0], loop[-1]
    f = np.linspace(0, 1, 2 * k + 2)[1:-1]
    base = tl + f[:, None] * (tu - tl)  # lower corner → upper corner
    return np.vstack([base[k:], loop, base[:k]])


@pytest.mark.parametrize("k", [1, 2, 3])
@pytest.mark.parametrize("mid", [True, False])
def test_sampled_flatback_base_imports_as_the_te_start_file(k, mid):
    open_loop, le0 = S.naca4(0, 0, 0.25, 60, closed=True, gap=0.05)
    if mid:
        loop, le = S.flatback(0.25, 0.05, 60, k)
    else:
        loop, le = _base_without_mid(open_loop, k), le0 + k
    loop = np.array([[float(f"{v:.6f}") for v in r] for r in loop])
    te_start = import_airfoil(_txt(loop), normalise=False)
    r = import_airfoil(_txt(_le_start(loop, le)), normalise=False)
    assert r.ok and "le_start_base_split" in r.codes()
    assert _same_airfoil(r, te_start) <= 1e-12
    if mid:  # closed at the base mid row
        assert r.te_gap == 0.0
    else:  # the gap is the middle base segment
        assert abs(r.te_gap - 0.05 / (2 * k + 1)) <= 2 * UNIT


@pytest.mark.parametrize("k", [1, 3])
@pytest.mark.parametrize("dec", [4, 5])
def test_rotated_sampled_base_splits_as_the_te_start_file_or_is_refused(k, dec):
    """A sampled flatback base in LE-start order, rotated −90°…90° in 3° steps and printed at
    4 or 5 decimals: rounding moves base points off the line through the base ends by up to
    √2 printed units, which must not turn the straight cut into a 'round' end. Every file is
    refused with a typed error or split where the TE-start file of the same rows starts (here
    the base mid row). With the straightness tolerance at half a printed unit, 19 of the 61
    angles at 4 decimals (k = 3) fell back to the single-segment rule and were accepted with a
    0.006 c gap."""
    loop, le = S.flatback(0.25, 0.05, 60, k)
    seen = {"same": 0, "refused": 0}
    for deg in range(-90, 91, 3):
        rot = S.rot(loop, float(deg))
        seen[_le_vs_te_start(rot, _le_start(rot, le), f".{dec}f")] += 1
    assert seen["same"] >= 25, seen  # not vacuous: measured 28 split at the base midpoint


# ---------------------------------------------------------------- repeated TE rows, tilted gap
def _repeated_te_rows(loop: np.ndarray, le: int, unit: float, mults=(1, 5, 30)):
    """A TE row repeated `mult` printed units across the chord (up or down), on either
    surface, before or after the row it repeats."""
    for mult in mults:
        for dy in (1.0, -1.0):
            dv = np.array([0.0, dy * mult * unit])
            yield np.vstack([loop[0] + dv, loop]), le + 1  # before the upper TE row
            yield np.insert(loop, 1, loop[0] + dv, axis=0), le + 1  # after it
            yield np.vstack([loop, loop[-1] + dv]), le  # after the lower TE row
            yield np.insert(loop, len(loop) - 1, loop[-1] + dv, axis=0), le  # before it


def _shape_verdict(te_rows: np.ndarray, le_rows: np.ndarray, fmt: str, tol: float) -> str:
    """``"refused"`` if the LE-start file is refused (typed error, or a check error); else the
    normalised shape must match the TE-start file's (read as a loop if the order rule cannot
    read it) to ``tol`` (own brute-force contour distance): ``"same"``. A split at another
    segment moves the TE midpoint, which the normalisation turns into a contour change."""
    try:
        r = import_airfoil(S.fmt(le_rows, fmt)[0], raise_on_error=False)
    except AirfoilImportError as e:
        assert e.diagnostic.severity == "error" and e.code
        return "refused"
    if not r.ok:
        return "refused"
    try:
        te = import_airfoil(S.fmt(te_rows, fmt)[0], raise_on_error=False)
    except AirfoilImportError:
        te = import_airfoil(S.fmt(te_rows, fmt)[0], raise_on_error=False, surface_order="loop")
    d = S.sym_dist(np.asarray(r.coordinates), np.asarray(te.coordinates))
    assert d <= tol, f"silent mis-split: {d:.2e} c from the TE-start file"
    return "same"


@pytest.mark.parametrize("dec", [4, 5])
@pytest.mark.parametrize(
    ("m", "p", "t"), [(0.06, 0.4, 0.18), (0.09, 0.4, 0.12), (0.04, 0.4, 0.30), (0.08, 0.3, 0.04)]
)
def test_repeated_te_row_across_a_tilted_gap_is_never_mis_split(m, p, t, dec):
    """Cambered sections with a 0.02 c open TE: the camber slope tilts the gap line, so a TE
    row repeated 1, 5 or 30 printed units across the chord lies off it and the far end is not a
    straight cut. Every LE-start file (24 per case) is refused or has the TE-start file's shape
    to 3 printed units + 1e-4 c (the tolerance of the sweep that found the defect). Without the
    near-duplicate rule 6 of the 24 in every case were accepted with another shape (measured
    on the importer before this rule)."""
    loop, le = S.naca4(m, p, t, 60, closed=True, gap=0.02)
    u = 10.0**-dec
    seen = {"same": 0, "refused": 0}
    for rows, lle in _repeated_te_rows(np.round(loop, dec), le, u):
        seen[_shape_verdict(rows, _le_start(rows, lle), f".{dec}f", 3 * u + 1e-4)] += 1
    assert seen["same"] >= 10, seen  # not vacuous: measured 12–14 per case


def test_repeated_te_row_off_the_gap_line_is_not_the_gap():
    """NACA 6418, open TE gap 0.02 c, upper TE row repeated 5 printed units below itself at 4
    decimals: the repeat is 1e-4 off the tilted gap line, and the far-end run TE_l → repeat →
    TE_u has one long segment (0.0195 c) and one short one. The long one is the gap (it was
    0.0005 c)."""
    loop, le = S.naca4(0.06, 0.4, 0.18, 60, closed=True, gap=0.02)
    loop = np.round(loop, 4)
    rows = np.vstack([loop[0] + [0.0, -5e-4], loop])
    te_start = import_airfoil(S.fmt(rows, ".4f")[0], normalise=False)
    r = import_airfoil(S.fmt(_le_start(rows, le + 1), ".4f")[0], normalise=False)
    assert r.te_gap == te_start.te_gap and abs(r.te_gap - 0.0195) <= 1e-4
    assert _same_airfoil(r, te_start) <= 1e-12


@pytest.mark.parametrize(
    ("m", "p", "t", "gap", "dec", "dy", "deg"),
    [(0.06, 0.4, 0.18, 2e-5, 5, -1, 0.0), (0.0, 0.0, 0.18, 1e-4, 4, 5, 31.0)],
)
def test_repeated_te_row_at_print_resolution_keeps_the_single_segment_split(
    m, p, t, gap, dec, dy, deg
):
    """An open TE a few printed units wide with the upper TE row repeated `dy` units across
    the chord, before it: NACA 6418 with a 2e-5 c gap at 5 decimals (repeat one unit below),
    and NACA 0018 with a 1e-4 c gap at 4 decimals (repeat 5 units above, rotated 31°). The far
    rows lie within a few printed units, below any resolvable midpoint, so the single-segment
    rule decides (as before the base rule) and the file imports as its TE-start twin instead of
    being refused. In the second file the run's two ends are one unit apart: closer than the
    straightness tolerance, but not one row."""
    loop, le = S.naca4(m, p, t, 60, closed=True, gap=gap)
    u = 10.0**-dec
    rows = S.rot(np.vstack([loop[0] + [0.0, dy * u], loop]), deg)
    fmt = f".{dec}f"
    te_start = import_airfoil(S.fmt(rows, fmt)[0], normalise=False)
    r = import_airfoil(S.fmt(_le_start(rows, le + 1), fmt)[0], normalise=False)
    assert r.ok and r.te_gap == te_start.te_gap
    assert _same_airfoil(r, te_start) <= 1e-12


# ---------------------------------------------------------------- refusals
def _refusal(txt: str) -> AirfoilImportError:
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(txt)
    return ei.value


def test_round_te_le_start_is_refused_with_a_typed_diagnostic():
    """An elliptic section's far end is a run of across-chord segments that is not straight:
    there is no cut whose midpoint is the TE, so the LE-start file is refused."""
    loop, le = S.ellipse(0.12, 60)
    e = _refusal(_txt(_le_start(loop, le)))
    assert e.code == "ambiguous_order"
    assert e.diagnostic.severity == "error"
    assert "not a straight cut" in e.diagnostic.message


@pytest.mark.parametrize("bow", [2.5e-4, 1e-3, 2e-3])
def test_bowed_base_le_start_is_refused(bow):
    """A sampled cut TE bowed outward at its middle by 0.5 %, 2 % or 4 % of the base height
    (a blunt round TE, not a straight cut) has no midpoint to take as the TE: refused. The run
    is not curved enough to be a round nose (``LE_LOOP_BASE_CURVED`` = 5 %), so it does not fall
    back to the single-segment rule, which would accept it with a 0.006 c gap at a corner."""
    loop, le = S.flatback(0.25, 0.05, 60, 3)
    loop = loop.copy()
    base = np.r_[0:4, len(loop) - 4 : len(loop)]  # mid, 3 points up; 3 points up, mid
    eta = loop[base, 1] / 0.025  # −1 … 1 across the base
    loop[base, 0] += bow * (1 - eta**2)
    e = _refusal(_txt(_le_start(loop, le)))
    assert e.code == "ambiguous_order"
    assert "not a straight cut" in e.diagnostic.message


def test_single_gap_segment_is_unchanged():
    """An open TE with one gap segment still splits there, with no base diagnostic."""
    loop, le = S.naca4(0, 0, 0.12, 40)
    r = import_airfoil(_txt(_le_start(loop, le)), normalise=False)
    assert "le_start_base_split" not in r.codes()
    assert _same_airfoil(r, import_airfoil(_txt(loop), normalise=False)) <= 1e-12
