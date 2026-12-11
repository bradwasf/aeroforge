"""Oracle: AeroForge ``normalise_coordinates(mode="xfoil_norm")`` vs XFOIL 6.99 ``NORM`` (T22-06).

XFOIL is driven as a black box: ``NORM`` (normalise on load), ``LOAD`` a Selig file, ``SAVE``.
Its ``NORM`` subroutine (``xgeom.f``) finds the leading edge with ``LEFIND`` on its own
arc-length spline, translates it to the origin and scales by ``1/(x_TE − x_LE)`` without
rotation. AeroForge re-implements the same definition independently (``aeroforge.airfoil.
normalise``), so agreement checks the leading-edge solve and the transform.

Tolerance (fixed before the checks were written; one exploratory NACA 2412 comparison had
been run while developing the normaliser, max |Δ| = 2.0e-7, recorded in the validation
report): 5e-5 chord on every normalised ordinate and on the recovered leading edge. Budget:
XFOIL stops its Newton iteration on the LE arc length at ``DSEPS = 1e-5 × perimeter``
(≈ 2e-5 c), which moves the LE by at most that amount along the nose tangent; XFOIL writes
``SAVE`` output to 7 significant digits (≤ 5e-7 c); the two splines differ only in end
conditions (XFOIL: zero third derivative; SciPy ``not-a-knot``), which affects the nose at
O(h⁴). The sum is below 2.1e-5; 5e-5 leaves a factor ≈ 2.

The binary is found at ``$AEROFORGE_XFOIL``, then ``<repo>/.tools/bin/xfoil``, then on
``PATH``; without one the module is skipped (no result is reported).
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil import normalise_coordinates
from aeroforge.geometry.airfoil import naca

TOL = 5e-5


def _xfoil() -> str | None:
    env = os.environ.get("AEROFORGE_XFOIL")
    if env:
        return env if Path(env).is_file() else None
    local = Path(__file__).resolve().parents[1] / ".tools" / "bin" / "xfoil"
    if local.is_file():
        return str(local)
    return shutil.which("xfoil")


XFOIL = _xfoil()
pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(XFOIL is None, reason="XFOIL binary not found (set AEROFORGE_XFOIL)"),
]


def _xfoil_norm(coords: np.ndarray, workdir: Path) -> np.ndarray:
    """Run XFOIL NORM on ``coords`` (Selig order) and return the saved coordinates."""
    lines = ["ORACLE"] + [f"{x:.17g} {y:.17g}" for x, y in coords]
    (workdir / "in.dat").write_text("\n".join(lines) + "\n")
    script = "plop\ng\n\nnorm\nload in.dat\nsave out.dat\n\nquit\n"
    proc = subprocess.run(
        [XFOIL], input=script, capture_output=True, text=True, cwd=workdir, timeout=60,
        check=False,
    )
    out = workdir / "out.dat"
    assert out.is_file(), f"XFOIL wrote no output; stdout tail:\n{proc.stdout[-2000:]}"
    assert "normalized" in proc.stdout, "XFOIL did not report normalising the airfoil"
    rows = [ln.split() for ln in out.read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows])


def _transform(c: np.ndarray, scale: float, deg: float, off: tuple[float, float]) -> np.ndarray:
    a = math.radians(deg)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return scale * c @ r.T + np.asarray(off)


CASES = {
    # designation, stations, closed TE, (scale, rotation deg, offset)
    "2412": ("2412", 40, False, (1.0, 0.0, (0.0, 0.0))),
    "0012_closed": ("0012", 60, True, (1.0, 0.0, (0.0, 0.0))),
    "4415_scaled_offset": ("4415", 50, False, (2.5, 0.0, (3.0, -1.0))),
    "23012_rotated": ("23012", 70, False, (0.3, 4.0, (-0.2, 0.05))),
    "6409_rotated_neg": ("6409", 80, True, (120.0, -6.0, (500.0, 20.0))),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_xfoil_norm_matches_xfoil(case, tmp_path):
    code, n, closed, (scale, deg, off) = CASES[case]
    raw = _transform(naca(code, n, closed_te=closed).selig(), scale, deg, off)
    ref = _xfoil_norm(raw, tmp_path)
    assert ref.shape == raw.shape, "XFOIL changed the point count"

    ours, rec = normalise_coordinates(raw, mode="xfoil_norm")
    err = float(np.max(np.abs(ours - ref)))
    assert err <= TOL * 1.0, f"max |Δ| = {err:.3e} > {TOL}"

    # Leading edge implied by XFOIL's output: ref = (raw − le) · f, f from the x-spread.
    f = float((ref[:, 0].max() - ref[:, 0].min()) / (raw[:, 0].max() - raw[:, 0].min()))
    le_xf = np.mean(raw - ref / f, axis=0)
    chord = 1.0 / f
    le_err = float(np.hypot(*(np.asarray(rec.leading_edge) - le_xf))) / chord
    assert le_err <= TOL, f"LE differs by {le_err:.3e} chord"
    print(f"{case}: max|Δ|={err:.2e} LE Δ={le_err:.2e} c")


# ======================================================================================
# GDES FLAP and HIGH (T22-06 follow-up). Tolerances fixed before these tests were run.
# ======================================================================================
def _xfoil_gdes(coords: np.ndarray, command: str, workdir: Path) -> tuple[np.ndarray, str]:
    """Load ``coords`` unnormalised, run one GDES command, EXEC, SAVE; return (coords, log)."""
    lines = ["ORACLE"] + [f"{x:.17g} {y:.17g}" for x, y in coords]
    (workdir / "in.dat").write_text("\n".join(lines) + "\n")
    script = f"plop\ng\n\nload in.dat\ngdes\n{command}\nexec\n\nsave out.dat\n\nquit\n"
    proc = subprocess.run([XFOIL], input=script, capture_output=True, text=True, cwd=workdir,
                          timeout=60, check=False)
    out = workdir / "out.dat"
    assert out.is_file(), f"XFOIL wrote no output; stdout tail:\n{proc.stdout[-2000:]}"
    rows = [ln.split() for ln in out.read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows]), proc.stdout


def _pairs(line: str) -> list[float]:
    return [float(v) for v in line.split("=")[1].split()]


#: Break points: XFOIL prints them with F9.5 (±5e-6) after its SSS Newton loop
#: (|ΔS| < 1e-5·perimeter ≈ 2e-5 c, quadratic convergence); same budget as NORM → 5e-5 c.
FLAP_BREAK_TOL = 5e-5
#: Samples away from the breaks are the same input points rotated (or not) by the same
#: rotation in double precision; XFOIL SAVE keeps 7 significant digits (≤ 5e-7 per
#: coordinate, ≤ 7.1e-7 in distance) → 2e-6.
FLAP_POINT_TOL = 2e-6
#: Every XFOIL output point (including its added arc points and the points it relocates
#: next to the breaks) lies on AeroForge's deflected curve (union of the fixed spline, the
#: rotated flap spline and the gap arc), within the break-location budget → 5e-5.
#: Exception found on the first run (recorded in the validation report): XFOIL's ``SCHECK``
#: post-pass replaces two nodes of a short segment by their midpoint, which lies off the curve
#: by the segment's sagitta (8.0e-5 c for 2412 at 15°). Those nodes, named in XFOIL's log
#: ("SCHECK segment removed at I"), are not part of the flap definition and are excluded
#: from the curve check; their distance is printed.
FLAP_CURVE_TOL = 5e-5

FLAP_CASES = {
    # designation, intervals, closed TE, hinge, delta (deg)
    "2412_down5": ("2412", 60, False, (0.7, 0.015), 5.0),
    "2412_up5": ("2412", 60, False, (0.7, 0.015), -5.0),
    "2412_down15": ("2412", 60, False, (0.7, 0.015), 15.0),
    "0012_down10": ("0012", 80, False, (0.75, 0.0), 10.0),
    "4415c_up10": ("4415", 80, True, (0.8, 0.02), -10.0),
}


def _deflected_curve(c: np.ndarray, data: dict, n: int = 200_001) -> np.ndarray:
    from aeroforge.airfoil.normalise import LoopSpline
    from aeroforge.airfoil.shape_edits import _rot

    sp = LoopSpline(c)
    h = np.asarray(data["hinge"], dtype=float)
    d = float(data["delta_rad"])
    sf = float(data["gap_break_s"])
    s1, s2 = (float(v) for v in data["overlap_breaks_s"])
    s = np.linspace(0.0, sp.length, n)
    lo, hi = sorted((s1, s2))
    keep = (s < lo) | (s > hi)
    s = s[keep]
    pts = sp(s)
    # flap side = the trailing-edge side of each break
    flap = (s < sf) if data["gap_surface"] == "upper" else (s > sf)
    flap |= (s < min(s1, s2)) if data["overlap_surface"] == "upper" else (s > max(s1, s2))
    pts[flap] = _rot(pts[flap], h, d)
    pf = np.asarray(data["gap_break"])
    arc = np.vstack([_rot(pf, h, t)[0] for t in np.linspace(0.0, d, 20001)])
    return np.vstack([pts, arc])


@pytest.mark.parametrize("case", sorted(FLAP_CASES))
def test_deflect_flap_matches_xfoil_flap(case, tmp_path):
    from scipy.spatial import cKDTree

    from aeroforge.airfoil.edits import edit_coordinates

    code, n, closed, (xh, yh), deg = FLAP_CASES[case]
    c = normalise_coordinates(naca(code, n, closed_te=closed).selig())[0]
    ref, log = _xfoil_gdes(c, f"flap {xh} {yh} {deg}", tmp_path)
    res = edit_coordinates(c, {"op": "deflect_flap", "x_hinge": xh, "y_hinge": yh,
                               "delta": math.radians(deg)})
    data = next(d for d in res.diagnostics if d.code == "flap_deflected").data
    top = _pairs(next(ln for ln in log.splitlines() if "Top breaks" in ln))
    bot = _pairs(next(ln for ln in log.splitlines() if "Bot breaks" in ln))
    up_open = data["gap_surface"] == "upper"
    ours_top = [*data["gap_break"], *data["gap_break"]] if up_open else [
        *data["overlap_breaks"][0], *data["overlap_breaks"][1]]
    ours_bot = [*data["overlap_breaks"][0], *data["overlap_breaks"][1]] if up_open else [
        *data["gap_break"], *data["gap_break"]]
    brk = float(np.max(np.abs(np.r_[np.subtract(top, ours_top), np.subtract(bot, ours_bot)])))
    assert brk <= FLAP_BREAK_TOL, (brk, top, ours_top, bot, ours_bot)

    ours = res.coordinates
    breaks = np.array([data["gap_break"], *data["overlap_breaks"]])
    hinge = np.array([xh, yh])
    from aeroforge.airfoil.shape_edits import _rot

    breaks = np.vstack([breaks, _rot(breaks, hinge, math.radians(deg))])
    far = np.min(np.hypot(*(ref[:, None, :] - breaks[None, :, :]).transpose(2, 0, 1)),
                 axis=1) > 0.02
    d_pts, _ = cKDTree(ours).query(ref[far])
    pt_err = float(d_pts.max())
    assert pt_err <= FLAP_POINT_TOL, pt_err

    d_curve, _ = cKDTree(_deflected_curve(c, data)).query(ref)
    merged = [int(ln.split()[-1]) - 1 for ln in log.splitlines() if "SCHECK segment removed" in ln]
    assert len(merged) <= 2
    on = np.ones(len(ref), bool)
    on[merged] = False
    curve_err = float(d_curve[on].max())
    assert curve_err <= FLAP_CURVE_TOL, curve_err
    print(f"{case}: breaks {brk:.2e}, far points {pt_err:.2e} ({int(far.sum())}), "
          f"curve {curve_err:.2e} ({len(ref)} XFOIL pts, {len(ours)} ours); SCHECK midpoints "
          f"{[f'{d_curve[i]:.1e}' for i in merged]}")


#: HIGH: both codes keep every point's x and rebuild y from the remapped thickness and camber.
#: The difference comes from the old high-point x, a flat maximum: an O(ε) difference between
#: the two splits (ε ≈ 1e-7 interpolation) moves it by ≈ √(2ε/|f''|) ≲ 1e-3 c; the map
#: carries that to Δy ≈ |f'|·(∂m/∂x_old)·δx ≲ 0.35 · 1.2 · 1e-3 ≈ 4e-4 for x ≥ 0.05 (half-
#: thickness slope ≤ 0.35 there). Tolerance 5e-4 c for 0.05 ≤ x ≤ 0.95; the nose (XFOIL
#: splines thickness in x, ∝ √x there) is reported, not tested.
HIGH_TOL = 5e-4
#: The moved high points of XFOIL's result, measured with AeroForge's definition, sit at the
#: requested x within the flat-maximum resolution of the repanel tolerance (2e-3 c).
HIGH_X_TOL = 2e-3

HIGH_CASES = {
    "2412": ("2412", 60, 0.35, 0.5),
    "0012": ("0012", 80, 0.40, None),
    "4415": ("4415", 80, 0.25, 0.30),
}


@pytest.mark.parametrize("case", sorted(HIGH_CASES))
def test_move_highpoints_matches_xfoil_high(case, tmp_path):
    from aeroforge.airfoil.checks import geometry_properties
    from aeroforge.airfoil.edits import edit_coordinates

    code, n, xt, xc = HIGH_CASES[case]
    c = normalise_coordinates(naca(code, n).selig())[0]
    ref, _ = _xfoil_gdes(c, f"high {xt} {xc if xc is not None else 0}", tmp_path)
    edit = {"op": "move_highpoints", "x_thickness": xt}
    if xc is not None:
        edit["x_camber"] = xc
    ours = edit_coordinates(c, edit).coordinates
    assert ref.shape == ours.shape
    assert float(np.max(np.abs(ref[:, 0] - c[:, 0]))) <= 1e-6  # XFOIL keeps x (7 digits)
    band = (c[:, 0] >= 0.05) & (c[:, 0] <= 0.95)
    err = float(np.max(np.abs(ref[band, 1] - ours[band, 1])))
    nose = float(np.max(np.abs(ref[~band, 1] - ours[~band, 1])))
    assert err <= HIGH_TOL, err
    px = geometry_properties(ref)
    assert abs(px.x_max_thickness - xt) <= HIGH_X_TOL
    if xc is not None:
        assert abs(px.x_max_camber - xc) <= HIGH_X_TOL
    print(f"{case}: max|Δy| 0.05–0.95 {err:.2e}; outside {nose:.2e}; XFOIL high points "
          f"{px.x_max_thickness:.4f}, {px.x_max_camber:.4f}")
