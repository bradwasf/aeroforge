"""Round-2 independent re-check of the XFOIL adapter fix round (PR #34): D2, D4, D8.

Written by the round-2 verifier. Expectations and tolerances: validation/reports/
avl-xfoil-verification.md §14.1 (R2-3, R2-5, R2-7), written before these checks ran.

Oracles:
* D2: XFOIL itself with its ``NORM`` toggle (xfoil.f: LNORM → ``CALL NORM`` on LOAD;
  xgeom.f NORM/LEFIND), driven by keystroke scripts written here, never by the adapter.
* D4: Ladson, NASA TM-4074 (1988) Table I (M = 0.15, free transition), printed pp. 6-7,
  **read by this verifier from the NTRS PDF** (SHA-256 8e466706…06902, the hash recorded in
  the benchmark case). Only the rows the three metrics use are transcribed below; they equal
  the benchmark database's rows. XFOIL polars come from this file's own driver.
"""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers import RunLimits, execute
from aeroforge.solvers.aero.xfoil import (
    MODEL_FORM,
    XfoilAdapter,
    naca_coordinates,
    normalise_coordinates,
    parse_polar,
)
from aeroforge.solvers.base import SolverError

ADAPTER = XfoilAdapter()
_AV = ADAPTER.detect()
HAVE_XFOIL = _AV.available
needs_xfoil = pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh")
R = math.radians


def xfoil_script(lines: list[str], wd: Path, timeout: float = 120.0) -> str:
    """Run the project-local XFOIL binary on a keystroke script; return stdout."""
    res = subprocess.run([_AV.location], input="\n".join(lines) + "\n", cwd=wd,
                         capture_output=True, text=True, timeout=timeout,
                         env={"DISPLAY": "", "PATH": "/usr/bin:/bin"})
    return res.stdout


def _write_dat(path: Path, xy: np.ndarray) -> None:
    with open(path, "w") as f:
        f.write("raw-airfoil\n")
        for x, y in xy:
            f.write(f"{x:.10f} {y:.10f}\n")


def _read_dat(path: Path) -> np.ndarray:
    lines = path.read_text().splitlines()[1:]
    return np.array([[float(t) for t in ln.split()[:2]] for ln in lines if ln.strip()])


# ---------------------------------------------------------------------------------------------
# R2-3  D2: normalisation vs XFOIL's own NORM
# ---------------------------------------------------------------------------------------------
def _rot(xy, deg):
    c, s = math.cos(R(deg)), math.sin(R(deg))
    return xy @ np.array([[c, s], [-s, c]])


TRANSFORMS = {
    "scale2": lambda xy: 2.0 * xy,
    "shift": lambda xy: xy + np.array([0.3, -0.1]),
    "scale_shift": lambda xy: 2.0 * xy + np.array([0.3, -0.1]),
    "reversed": lambda xy: 1.5 * xy[::-1],
    "rotated3_scaled": lambda xy: 1.3 * _rot(xy, 3.0) + [0.05, 0.02],
}


@pytest.fixture(scope="module")
def base2412():
    if not HAVE_XFOIL:
        pytest.skip("XFOIL binary not built")
    return naca_coordinates("2412", 160)


def xfoil_norm(xy_raw: np.ndarray) -> np.ndarray:
    """XFOIL's NORM applied on LOAD, buffer saved unpaneled."""
    with tempfile.TemporaryDirectory(prefix="r2-norm-") as td:
        wd = Path(td)
        _write_dat(wd / "raw.dat", xy_raw)
        log = xfoil_script(["plop", "g", "", "norm", "load raw.dat", "save norm.dat", "",
                            "quit"], wd)
        assert "will  be normalized" in log, log[-2000:]
        return _read_dat(wd / "norm.dat")


@needs_xfoil
@pytest.mark.parametrize("name", list(TRANSFORMS))
def test_normalised_coordinates_equal_xfoil_norm(base2412, name):
    # R2-3: |adapter − XFOIL NORM| ≤ 2e-5 chord point by point (LEFIND DSEPS ≈ 2e-5 chord;
    # SAVE prints 6-7 significant digits).
    raw = TRANSFORMS[name](base2412)
    ours, rec = normalise_coordinates(raw)
    ref = xfoil_norm(raw)
    if rec["reversed"]:  # XFOIL's SAVE writes clockwise input back in its original order
        ref = ref[::-1]
    assert rec["changed"]
    assert ours.shape == ref.shape
    err = float(np.max(np.abs(ours - ref)))
    assert err <= 2e-5, err


def xfoil_polar_norm(xy_raw: np.ndarray, alphas: list[float], re: float = 3e6) -> np.ndarray:
    """XFOIL polar with NORM on LOAD, the adapter's default paneling and BL settings."""
    with tempfile.TemporaryDirectory(prefix="r2-normpol-") as td:
        wd = Path(td)
        _write_dat(wd / "raw.dat", xy_raw)
        cmd = ["plop", "g", "", "norm", "load raw.dat", "ppar", "n 160", "p 1", "t 0.15", "",
               "", "oper", "iter 100", f"visc {re:.10g}", "mach 0", "vpar", "n 9",
               "xtr 1 1", "", "pacc", "polar.txt", ""]
        cmd += [f"alfa {a:.3f}" for a in alphas] + ["pacc", "", "quit"]
        xfoil_script(cmd, wd)
        return parse_polar((wd / "polar.txt").read_text())


ALPHAS = [0.0, 2.0, 4.0, 6.0]


@needs_xfoil
@pytest.mark.parametrize("name", list(TRANSFORMS))
def test_normalised_polar_equals_xfoil_norm_polar(base2412, name):
    # R2-3: cl, cm within 2e-4; cd within 2e-5 (two counts of the polar-file resolution).
    raw = TRANSFORMS[name](base2412)
    ref = xfoil_polar_norm(raw, ALPHAS)
    assert ref.shape[0] == len(ALPHAS)
    o = execute(ADAPTER, {"coordinates": raw}, {"alpha": np.radians(ALPHAS),
                                                "reynolds": 3e6, "retry": False})
    assert np.all(o["converged"])
    np.testing.assert_allclose(o["cl"], ref[:, 1], atol=2e-4, rtol=0)
    np.testing.assert_allclose(o["cd"], ref[:, 2], atol=2e-5, rtol=0)
    np.testing.assert_allclose(o["cm"], ref[:, 4], atol=2e-4, rtol=0)


@needs_xfoil
@pytest.mark.parametrize("kind", ["shift", "scale"])
def test_pass_through_threshold_is_below_polar_resolution(base2412, kind):
    # R2-3: an input 0.9e-5 chord off normalised is passed unchanged; its polar differs from
    # the exactly normalised input by ≤ one count (cl, cm 1e-4; cd 1e-5).
    xy, _ = normalise_coordinates(base2412 * 1.0)
    pert = xy + np.array([0.9e-5, 0.0]) if kind == "shift" else xy * (1.0 + 0.9e-5)
    out, rec = normalise_coordinates(pert)
    assert not rec["changed"] and out is pert
    a = np.radians(ALPHAS)
    p0 = execute(ADAPTER, {"coordinates": xy}, {"alpha": a, "reynolds": 3e6, "retry": False})
    p1 = execute(ADAPTER, {"coordinates": pert}, {"alpha": a, "reynolds": 3e6, "retry": False})
    for k, tol in (("cl", 1e-4), ("cm", 1e-4), ("cd", 1e-5)):
        assert np.max(np.abs(p1[k] - p0[k])) <= tol + 1e-12, (k, p1[k] - p0[k])


@needs_xfoil
@pytest.mark.parametrize("des", ["0012", "2412", "4412", "23012"])
def test_xfoil_naca_ordinates_pass_through(des):
    # R2-3: XFOIL-generated ordinates are already normalised within the 1e-5 threshold
    # (the implementer states ≤ 1.5e-6 for the spline LE).
    xy = naca_coordinates(des, 160)
    _, rec = normalise_coordinates(xy)
    assert not rec["changed"]
    assert max(abs(v) for v in rec["input_leading_edge"]) <= 1e-5
    assert abs(rec["input_chord"] - 1.0) <= 1e-5


# ---------------------------------------------------------------------------------------------
# R2-5  D4: own Ladson comparison
# ---------------------------------------------------------------------------------------------
#: TM-4074 Table I, as read by this verifier (printed pp. 6-7): (α°, c_d, c_l) for every
#: |α| ≤ 4.3° row, and the c_l maximum row of each block with the row after it (the peak is
#: resolved when a lower c_l follows).
LADSON = {
    2.00e6: {"lin": [(-4.25, .00730, -.4300), (-2.10, .00620, -.2150), (.00, .00620, .0000),
                     (1.85, .00620, .1940), (4.25, .00670, .4450)],
             "max": (15.25, 1.4080), "next": (16.25, .7530)},
    3.94e6: {"lin": [(-4.06, .00701, -.4019), (-.04, .00659, -.0033), (3.96, .00631, .4203)],
             "max": (15.14, 1.4844), "next": (18.09, 1.0946)},
    5.97e6: {"lin": [(-4.05, .00700, -.4280), (-2.00, .00650, -.2150), (.05, .00650, .0040),
                     (1.98, .00680, .2080), (4.18, .00760, .4520)],
             "max": (17.35, 1.6600), "next": (17.65, 1.6450)},
    8.86e6: {"lin": [(-4.00, .00680, -.4300), (-1.98, .00630, -.2150), (-.10, .00630, -.0050),
                     (2.13, .00650, .2300), (4.13, .00700, .4500)],
             "max": (18.42, 1.6930), "next": None},  # table ends at its maximum
    11.9e6: {"lin": [(-4.20, .00684, -.4665), (-2.01, .00611, -.2286), (-.05, .00637, -.0111),
                     (-.03, .00634, -.0090), (2.00, .00692, .2159), (4.17, .00687, .4575)],
             "max": (18.04, 1.6174), "next": (18.25, 1.2188)},
    18.9e6: {"lin": [(-2.07, .00617, -.2369), (-.03, .00655, -.0091), (.03, .00664, -.0019),
                     (1.99, .00716, .2177), (4.20, .00716, .4644)],
             "max": (17.84, 1.6593), "next": (18.69, 1.0867)},
}

#: The implementer's measured errors (xfoil.MODEL_FORM comment), the claims under test, in %.
CLAIMED = {
    "cl_alpha": [7.34, 10.09, 6.64, 5.93, 4.23, 3.56],
    "cd_min": [-16.29, -19.18, -21.69, -19.37, -17.02, -17.99],
    "cl_max": [7.75, 12.72, 5.53, None, 15.40, 17.09],
}


def own_polar(re: float, alphas: np.ndarray, mach: float = 0.15) -> dict[float, tuple]:
    """XFOIL 6.99, NACA generator, 160 nodes, Ncrit 9, free transition; sweep outward from
    the α nearest 0 (positive branch, then INIT and the negative branch) in one process.
    Returns {α: (cl, cd)} for converged points (XFOIL writes only those to the polar)."""
    a = np.round(np.asarray(alphas, float), 3)
    i0 = int(np.argmin(np.abs(a)))
    up, down = list(a[i0:]), list(a[:i0][::-1])
    with tempfile.TemporaryDirectory(prefix="r2-ladson-") as td:
        wd = Path(td)
        cmd = ["plop", "g", "", "naca 0012", "ppar", "n 160", "p 1", "t 0.15", "", "",
               "oper", "iter 100", f"visc {re:.10g}", f"mach {mach:.10g}", "vpar", "n 9",
               "xtr 1 1", "", "pacc", "polar.txt", ""]
        cmd += [f"alfa {v:.3f}" for v in up]
        if down:
            cmd += ["init"] + [f"alfa {v:.3f}" for v in down]
        cmd += ["pacc", "", "quit"]
        xfoil_script(cmd, wd, timeout=600)
        pol = parse_polar((wd / "polar.txt").read_text())
    return {round(float(r[0]), 3): (float(r[1]), float(r[2])) for r in pol}


#: cd_min sweep grids: this verifier's (−4.25 … 4.25, includes α = 0) and the implementer's
#: (np.arange(−4.3, 4.3, 0.25) in verify_avl_xfoil_xfoil.ladson_metrics: −4.3, −4.05, …, 4.2,
#: no α = 0). Found after the first run: the 8.86e6 cd_min differs by one polar count
#: (1e-5 = 0.16 pp) between them; §14.3.
CDMIN_GRID = {"own": np.arange(-4.25, 4.2501, 0.25), "implementer": np.arange(-4.3, 4.3 + 1e-9,
                                                                               0.25)}


def own_metrics(re: float, mach: float = 0.15, grid: str = "own") -> dict[str, float | None]:
    blk = LADSON[re]
    lin = np.array(blk["lin"])
    e_slope = np.polyfit(np.radians(lin[:, 0]), lin[:, 2], 1)[0]
    e_cdmin = float(lin[:, 1].min())
    pts = own_polar(re, lin[:, 0], mach)
    al = np.array([a for a in np.round(lin[:, 0], 3) if a in pts])
    assert al.size >= 3
    x_slope = np.polyfit(np.radians(al), [pts[a][0] for a in al], 1)[0]
    sweep = own_polar(re, CDMIN_GRID[grid], mach)
    x_cdmin = min(v[1] for v in sweep.values())
    hi = own_polar(re, np.arange(0.0, 24.001, 0.25), mach)
    ks = sorted(hi)
    j = int(np.argmax([hi[k][0] for k in ks]))
    x_clmax, x_res = hi[ks[j]][0], j < len(ks) - 1
    e_res = blk["next"] is not None and blk["next"][1] < blk["max"][1]
    return {"cl_alpha": 100 * (x_slope / e_slope - 1), "cd_min": 100 * (x_cdmin / e_cdmin - 1),
            "cl_max": 100 * (x_clmax / blk["max"][1] - 1) if (e_res and x_res) else None,
            "xf_alpha_clmax": ks[j], "exp_alpha_clmax": blk["max"][0],
            "xf": {"cl_alpha": x_slope, "cd_min": x_cdmin, "cl_max": x_clmax},
            "exp": {"cl_alpha": e_slope, "cd_min": e_cdmin, "cl_max": blk["max"][1]}}


@pytest.fixture(scope="module")
def own_ladson():
    if not HAVE_XFOIL:
        pytest.skip("XFOIL binary not built")
    return {g: {re: own_metrics(re, grid=g) for re in LADSON} for g in CDMIN_GRID}


@needs_xfoil
@pytest.mark.slow
@pytest.mark.parametrize("metric", ["cl_alpha", "cd_min", "cl_max"])
def test_own_ladson_errors_reproduce_the_claimed_values(own_ladson, metric):
    # R2-5: each of the 17 errors within 0.15 percentage points of the stated value, with the
    # implementer's α grid for cd_min (the claim's own definition; see CDMIN_GRID).
    for k, re in enumerate(LADSON):
        got, want = own_ladson["implementer"][re][metric], CLAIMED[metric][k]
        if want is None:
            assert got is None, (re, got)
            continue
        assert got is not None and abs(got - want) <= 0.15, (metric, re, got, want)


@needs_xfoil
@pytest.mark.slow
def test_own_ladson_errors_lie_in_every_manifest_band(own_ladson):
    # R2-5: every block in its metric's envelope and in its Reynolds sub-band: 28 checks, with
    # either cd_min grid.
    checked = 0
    for re, m in [*own_ladson["own"].items(), *own_ladson["implementer"].items()]:
        for metric in ("cl_alpha", "cd_min", "cl_max"):
            e = m[metric]
            if e is None:
                continue
            bands = [b for b in MODEL_FORM if b.metric == metric
                     and b.applies({"reynolds": re, "mach": 0.15})]
            assert bands, (metric, re)
            for b in bands:
                assert 100 * b.rel_error_lo <= e <= 100 * b.rel_error_hi, (metric, re, e, b)
                checked += 1
    assert checked == 2 * 28, checked


@needs_xfoil
def test_flags_at_mach_zero_and_near_the_compared_mach():
    # R2-5 regime: M = 0 (the default) is flagged unvalidated; the comparison was at M 0.15
    # only (TM-4074 free-transition tables I-V are M 0.15-0.36; M 0.05 exists only with
    # grit-fixed transition, Table VI). Observed behaviour, recorded for the report.
    def flags(mach):
        o = execute(ADAPTER, {"naca": "0012"}, {"alpha": [0.0], "reynolds": 6e6,
                                                "mach": mach, "retry": False})
        return {f.code for f in o.flags}
    assert "xfoil.outside_benchmark_regime" in flags(0.0)
    assert "xfoil.outside_benchmark_regime" not in flags(0.15)
    # a point regime: M = 0.149 and 0.151 are outside it as well (Ladson's M is an average)
    assert "xfoil.outside_benchmark_regime" in flags(0.149)


# ---------------------------------------------------------------------------------------------
# R2-7  D8: XFOIL memory-limit kill names the limit
# ---------------------------------------------------------------------------------------------
@needs_xfoil
def test_xfoil_rss_kill_names_runlimits_max_rss_bytes():
    with pytest.raises(SolverError, match=r"RunLimits\.max_rss_bytes"):
        execute(ADAPTER, {"naca": "2412"},
                {"alpha": np.radians(np.arange(-10.0, 15.01, 0.25)), "reynolds": 1e6,
                 "npan": 360,
                 "retry": False}, limits=RunLimits(max_rss_bytes=1_000_000))
