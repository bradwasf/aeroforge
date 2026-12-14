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


# ---------------------------------------------------------------- near-repeated TE row
_SECTIONS = {
    "0012o40": lambda: S.naca4(0, 0, 0.12, 40),
    "4415o80": lambda: S.naca4(0.04, 0.4, 0.15, 80),
}


@pytest.mark.parametrize("sname", sorted(_SECTIONS))
@pytest.mark.parametrize("which", ["lower", "upper"])
@pytest.mark.parametrize("dy", [UNIT, -UNIT])
def test_near_repeated_te_row_is_not_taken_as_the_gap(sname, which, dy):
    loop, le = _SECTIONS[sname]()
    loop = np.array([[float(f"{v:.6f}") for v in r] for r in loop])  # the printed rows
    # repeat one TE row one printed unit away (towards or away from the other TE row)
    if which == "lower":
        sel = np.insert(loop, len(loop), loop[-1] + [0.0, dy], axis=0)
    else:
        sel = np.insert(loop, 0, loop[0] + [0.0, dy], axis=0)
        le += 1
    true_gap = float(np.hypot(*(loop[0] - loop[-1])))
    te_start = import_airfoil(_txt(sel), normalise=False, raise_on_error=False)
    r = import_airfoil(_txt(_le_start(sel, le)), normalise=False, raise_on_error=False)
    if not te_start.ok:  # e.g. the repeated row makes x run backwards at a cambered TE
        assert not r.ok
        return
    assert r.ok and "order_le_start_loop" in r.codes()
    assert "le_start_base_split" in r.codes()
    assert abs(r.te_gap - true_gap) <= UNIT * 1.5, (r.te_gap, true_gap)
    assert len(r.coordinates) == len(te_start.coordinates) == len(sel)
    assert _same_airfoil(r, te_start) <= 1e-12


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


def test_sampled_flatback_base_split_is_rotation_invariant():
    """LE-start rows rotated by 0°, 31° and −64°: each file imports as the TE-start file (own
    brute-force contour distance ≤ 1e-4 c) or is refused with a typed error."""
    loop, le = S.flatback(0.25, 0.05, 60, 3)
    ref = np.asarray(import_airfoil(_txt(loop)).coordinates)
    accepted = 0
    for deg in (0.0, 31.0, -64.0):
        try:
            r = import_airfoil(_txt(S.rot(_le_start(loop, le), deg)))
        except AirfoilImportError as e:
            assert e.diagnostic.severity == "error" and e.code
            continue
        accepted += 1
        assert S.sym_dist(np.asarray(r.coordinates), ref) <= 1e-4, deg
    assert accepted >= 1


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


def test_bowed_base_le_start_is_refused():
    """A sampled cut TE bowed outward by 0.002 c at its middle (a blunt round TE, not a
    straight cut) has no midpoint to take as the TE: refused."""
    loop, le = S.flatback(0.25, 0.05, 60, 3)
    loop = loop.copy()
    base = np.r_[0:4, len(loop) - 4 : len(loop)]  # mid, 3 points up; 3 points up, mid
    eta = loop[base, 1] / 0.025  # −1 … 1 across the base
    loop[base, 0] += 0.002 * (1 - eta**2)
    e = _refusal(_txt(_le_start(loop, le)))
    assert e.code == "ambiguous_order"
    assert "not a straight cut" in e.diagnostic.message


def test_single_gap_segment_is_unchanged():
    """An open TE with one gap segment still splits there, with no base diagnostic."""
    loop, le = S.naca4(0, 0, 0.12, 40)
    r = import_airfoil(_txt(_le_start(loop, le)), normalise=False)
    assert "le_start_base_split" not in r.codes()
    assert _same_airfoil(r, import_airfoil(_txt(loop), normalise=False)) <= 1e-12
