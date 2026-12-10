"""Independent verification of the XFOIL 6.99 adapter (PR #34, T13).

Written by the verifier, not the implementer. Expectations and tolerances were fixed in
writing before each check ran (validation/reports/avl-xfoil-verification.md §1). References:
XFOIL's own log read by this file's parser (convergence), analytic trends (compressibility,
transition), and experiment: Ladson, NASA TM-4074 (1988), Table I, as transcribed in the
benchmark database (validation/benchmarks/cases/ladson1988.naca0012.m015.free.json on
``feat/benchmarks``; read from the working tree when merged, else from ``git show``).
Confirmed defects are ``xfail(strict=True)`` with their defect ID.
"""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers import CancelToken, RunLimits, execute
from aeroforge.solvers.aero.xfoil import XfoilAdapter, naca_coordinates, polar
from aeroforge.solvers.base import (
    SolverCancelledError,
    SolverInputError,
    SolverTimeoutError,
    SolverUnavailableError,
)

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = XfoilAdapter()
HAVE_XFOIL = ADAPTER.detect().available
needs_xfoil = pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh")
R = np.radians


# ---------------------------------------------------------------------------------------------
# 3a. convergence: NaN + flag, checked against XFOIL's own log
# ---------------------------------------------------------------------------------------------
def _log_verdicts(log: str) -> list[bool]:
    """Per ALFA command, in order: True if XFOIL added the point to the polar, False if it
    printed 'VISCAL:  Convergence failed' (xoper.f). Own parser of the raw log."""
    out = []
    for ln in log.splitlines():
        if "Point added to stored polar" in ln:
            out.append(True)
        elif "VISCAL:" in ln and "Convergence failed" in ln:
            out.append(False)
    return out


def _command_order(alpha_deg: np.ndarray) -> list[float]:
    a = np.unique(np.round(alpha_deg, 3))
    i0 = int(np.argmin(np.abs(a)))
    return [float(v) for v in a[i0:]] + [float(v) for v in a[:i0][::-1]]


HARD = [("0012", 1e6, np.arange(-4.0, 28.01, 2.0)),       # post-stall at high α
        ("4412", 6e4, np.arange(-6.0, 20.01, 1.0)),       # low Re, laminar separation
        ("2412", 1e6, np.arange(-6.0, 20.01, 0.5))]


@needs_xfoil
@pytest.mark.parametrize("des,re,alpha", HARD, ids=[f"{d}-{r:g}" for d, r, _ in HARD])
def test_unconverged_points_match_xfoil_log_and_are_nan(des, re, alpha, tmp_path):
    # E-X1: with the retry off, converged flags must coincide point for point with XFOIL's own
    # verdicts in its log; unconverged → NaN in every coefficient and a warning; the polar file
    # has exactly one row per converged point (E-X4: the patched append works).
    o = execute(ADAPTER, {"naca": des}, {"alpha": R(alpha), "reynolds": re, "retry": False},
                project_dir=tmp_path)
    wd = next(tmp_path.glob("runs/xfoil/*"))
    verdicts = _log_verdicts((wd / "xfoil.log").read_text())
    order = _command_order(alpha)
    assert len(verdicts) == len(order)
    log_ok = dict(zip(order, verdicts, strict=True))
    a_out = np.round(np.degrees(o["alpha"]), 3)
    conv = np.asarray(o["converged"])
    assert [log_ok[float(a)] for a in a_out] == conv.tolist()
    for k in ("cl", "cd", "cdp", "cm", "top_xtr", "bot_xtr"):
        assert np.all(np.isnan(o[k][~conv])) and np.all(np.isfinite(o[k][conv]))
    n_bad = int((~conv).sum())
    assert (n_bad == 0) or any(f"{n_bad} of" in w for w in o.warnings)
    from aeroforge.solvers.aero.xfoil import parse_polar

    assert parse_polar((wd / "polar.txt").read_text()).shape[0] == int(conv.sum())


@needs_xfoil
def test_some_hard_case_actually_fails():
    # Guard that E-X1 exercised the failure path at all: the 0012 Re 1e6 post-stall sweep
    # must contain at least one unconverged point (observed: 22°).
    o = polar({"naca": "0012"}, R(np.arange(-4.0, 28.01, 2.0)), reynolds=1e6, retry=False)
    assert not np.all(o["converged"])


@needs_xfoil
def test_retry_flags_and_never_reports_unconverged_values():
    # The retry pass may recover points; recovered points are flagged 'retried', finite and
    # unique; anything still failing stays NaN.
    o = polar({"naca": "0012"}, R(np.arange(-4.0, 28.01, 2.0)), reynolds=1e6)
    conv, ret = np.asarray(o["converged"]), np.asarray(o["retried"])
    assert np.all(conv[ret])
    assert np.all(np.isnan(o["cl"][~conv])) and np.all(np.isfinite(o["cl"][conv]))


# ---------------------------------------------------------------------------------------------
# 3b. inputs: airfoil, paneling, Re, Mach, Ncrit, transition
# ---------------------------------------------------------------------------------------------
@needs_xfoil
def test_naca_keyword_and_coordinates_and_order_agree():
    # Same ordinates via NACA keyword, via LOAD, and reversed (clockwise) order: identical
    # polar-file values (XFOIL re-panels both with PPAR).
    xy = naca_coordinates("2412")
    a = R([0.0, 4.0])
    r1 = polar({"naca": "2412"}, a, reynolds=3e6)
    r2 = polar({"coordinates": xy}, a, reynolds=3e6)
    r3 = polar({"coordinates": xy[::-1]}, a, reynolds=3e6)
    for k in ("cl", "cd", "cm"):
        np.testing.assert_array_equal(r1[k], r2[k])
        np.testing.assert_array_equal(r1[k], r3[k])


@needs_xfoil
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D2: coordinates are passed to XFOIL without "
                   "normalisation or a unit-chord check; chord 2 doubles cl/cd and corrupts cm, "
                   "a shifted LE corrupts cm (moment about x = 0.25 of the raw coordinates), "
                   "with no error or warning (xfoil.py:128-134, 144-148)")
def test_unnormalised_coordinates_are_normalised_or_rejected():
    # The canonical model documents (x/c, y/c) but does not enforce it; direct dict input is
    # unchecked. Expected: the same result as unit-chord ordinates (cl to 1e-4, the polar
    # file's resolution), or SolverInputError.
    xy = naca_coordinates("2412")
    a = R([0.0, 4.0])
    ref = polar({"coordinates": xy}, a, reynolds=3e6)
    for bad in (xy * 2.0, xy + np.array([1.0, 0.0])):
        try:
            o = polar({"coordinates": bad}, a, reynolds=3e6)
        except SolverInputError:
            continue
        np.testing.assert_allclose(o["cl"], ref["cl"], atol=1e-4)
        np.testing.assert_allclose(o["cm"], ref["cm"], atol=1e-4)


@needs_xfoil
def test_paneling_setting_reaches_xfoil(tmp_path):
    # PPAR node count: XFOIL prints "Number of panel nodes  N" after re-paneling.
    execute(ADAPTER, {"naca": "0012"}, {"alpha": [0.0], "reynolds": 1e6, "npan": 240},
            project_dir=tmp_path)
    log = next(tmp_path.glob("runs/xfoil/*/xfoil.log")).read_text()
    assert "Number of panel nodes       240" in log


@needs_xfoil
def test_mach_kármán_tsien_bounds():
    # E-X2: inviscid NACA 0012 α = 4°: cl(0.3)/cl(0) between Prandtl–Glauert 1/√(1−M²) =
    # 1.0483 and 1.09 (Kármán–Tsien ≥ PG for suction-dominated lift).
    c0 = polar({"naca": "0012"}, R([4.0]), viscous=False, mach=0.0)["cl"][0]
    c3 = polar({"naca": "0012"}, R([4.0]), viscous=False, mach=0.3)["cl"][0]
    assert 1.0 / math.sqrt(1 - 0.09) - 1e-3 <= c3 / c0 <= 1.09


@needs_xfoil
def test_ncrit_transition_and_reynolds_trends():
    # E-X3: lower Ncrit → earlier free transition; forced xtr 0.05 → transition ≤ 0.06 on both
    # sides and higher cd; higher Re → lower cd (attached, α = 2°).
    a = R([2.0])
    n9 = polar({"naca": "0012"}, a, reynolds=3e6, n_crit=9.0)
    n3 = polar({"naca": "0012"}, a, reynolds=3e6, n_crit=3.0)
    fx = polar({"naca": "0012"}, a, reynolds=3e6, xtr_upper=0.05, xtr_lower=0.05)
    r1 = polar({"naca": "0012"}, a, reynolds=1e6)
    r6 = polar({"naca": "0012"}, a, reynolds=6e6)
    assert n3["top_xtr"][0] < n9["top_xtr"][0]
    assert fx["top_xtr"][0] <= 0.06 and fx["bot_xtr"][0] <= 0.06
    assert fx["cd"][0] > n9["cd"][0]
    assert r6["cd"][0] < r1["cd"][0]


# ---------------------------------------------------------------------------------------------
# 3c. experiment: Ladson TM-4074 NACA 0012, M = 0.15, free transition
# ---------------------------------------------------------------------------------------------
CASE = "validation/benchmarks/cases/ladson1988.naca0012.m015.free.json"


def ladson_case() -> dict | None:
    p = ROOT / CASE
    if p.is_file():
        return json.loads(p.read_text())
    try:
        txt = subprocess.run(["git", "show", f"origin/feat/benchmarks:{CASE}"], cwd=ROOT,
                             capture_output=True, text=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return json.loads(txt)


#: Pre-registered (report §1, E-EXP) model-form tolerances: XFOIL vs experiment.
EXP_TOL = {"cl_alpha": 0.10, "cd_min": 0.25, "cl_max": 0.15}
LIN = 4.3  # |α| range of the slope fit and cd_min [deg] (tabulated points −4.25 … 4.25)


def ladson_metrics(case: dict) -> list[dict]:
    """Per Reynolds block: experiment and XFOIL cl_α [1/rad] (LSQ over |α| ≤ 4.3° at the
    tabulated α), cd_min over |α| ≤ 4.3°, cl_max (tabulated max; resolved if a lower cl
    follows). XFOIL: NACA generator, 160 nodes, Ncrit 9, M 0.15, not tuned."""
    out = []
    for m in case["measurements"]:
        cols = [c["quantity"] for c in m["columns"]]
        rows = np.array([[np.nan if v is None else v for v in r] for r in m["rows"]], float)
        a, cl, cd = (rows[:, cols.index(k)] for k in ("alpha", "cl", "cd"))
        re = m["conditions"]["reynolds"]
        lin = np.abs(a) <= LIN
        e_slope = np.polyfit(np.radians(a[lin]), cl[lin], 1)[0]
        e_cdmin = float(np.nanmin(cd[lin]))
        i = int(np.nanargmax(cl))
        e_clmax, e_res = float(cl[i]), bool(i < a.size - 1)
        xa = polar({"naca": "0012"}, np.radians(a[lin]), reynolds=re, mach=0.15)
        ok = np.asarray(xa["converged"])
        x_slope = np.polyfit(xa["alpha"][ok], xa["cl"][ok], 1)[0]
        sweep = np.arange(-LIN, LIN + 1e-9, 0.25)
        xs = polar({"naca": "0012"}, np.radians(sweep), reynolds=re, mach=0.15)
        x_cdmin = float(np.nanmin(xs["cd"]))
        hi = polar({"naca": "0012"}, np.radians(np.arange(0.0, 24.01, 0.25)), reynolds=re,
                   mach=0.15)
        ch = np.asarray(hi["cl"])
        j = int(np.nanargmax(ch))
        x_res = bool(np.any(np.isfinite(ch[j + 1:])))
        out.append({"re": re, "exp_cl_alpha": e_slope, "xf_cl_alpha": x_slope,
                    "exp_cd_min": e_cdmin, "xf_cd_min": x_cdmin,
                    "exp_cl_max": e_clmax, "exp_cl_max_resolved": e_res,
                    "exp_alpha_cl_max": float(a[i]),
                    "xf_cl_max": float(ch[j]), "xf_alpha_cl_max": float(np.degrees(
                        hi["alpha"][j])), "xf_cl_max_resolved": x_res,
                    "n_lin": int(lin.sum())})
    return out


@pytest.fixture(scope="module")
def ladson():
    if not HAVE_XFOIL:
        pytest.skip("XFOIL binary not built")
    case = ladson_case()
    if case is None:
        pytest.skip("benchmark case not available (needs feat/benchmarks)")
    return {round(r["re"]): r for r in ladson_metrics(case)}


_D4 = ("defect D4 (model-form, XFOIL physics; the adapter is correct): outside the "
       "pre-registered XFOIL-vs-experiment bound: ")
LADSON_RE = (2.0e6, 3.94e6, 5.97e6, 8.86e6, 11.9e6, 18.9e6)
EXP_CASES = []
for _re in LADSON_RE:
    for _m in ("cl_alpha", "cd_min", "cl_max"):
        marks = []
        if (_m, _re) == ("cl_alpha", 3.94e6):
            marks = [pytest.mark.xfail(strict=True, raises=AssertionError, reason=_D4 + "cl_α +10.1 % > 10 % "
                                       "(experiment slope repeatability ±0.7 %)")]
        if _m == "cl_max" and _re in (11.9e6, 18.9e6):
            marks = [pytest.mark.xfail(strict=True, raises=AssertionError, reason=_D4 + "cl_max +15–17 % > 15 % at "
                                       "Re ≥ 1.2e7; XFOIL peak 1.7–2.2° late")]
        EXP_CASES.append(pytest.param(_m, _re, marks=marks, id=f"{_m}-{_re:.3g}"))


@pytest.mark.slow
@pytest.mark.parametrize("metric,re", EXP_CASES)
def test_xfoil_vs_ladson_tm4074(ladson, metric, re):
    # E-EXP: |XFOIL/experiment − 1| ≤ EXP_TOL[metric]. cl_max only where both peaks are
    # resolved (a lower cl follows the maximum); the Re 8.86e6 block ends at its maximum.
    r = ladson[round(re)]
    if metric == "cl_max" and not (r["exp_cl_max_resolved"] and r["xf_cl_max_resolved"]):
        pytest.skip("cl_max peak not resolved in the experiment table (last row is the max)")
    e = r[f"xf_{metric}"] / r[f"exp_{metric}"] - 1
    assert abs(e) <= EXP_TOL[metric], f"{metric} {e:+.1%}"


# ---------------------------------------------------------------------------------------------
# 6. robustness
# ---------------------------------------------------------------------------------------------
def _children(exe: str) -> set[str]:
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return {ln for ln in out.splitlines() if ln.strip().endswith(exe)}


LONG = {"alpha": R(np.arange(-10.0, 25.01, 0.25)), "reynolds": 1e5, "npan": 360}


@needs_xfoil
def test_xfoil_timeout_and_cancel_kill_and_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    exe = str(ADAPTER.detect().location)
    before = _children(exe)
    t0 = time.monotonic()
    with pytest.raises(SolverTimeoutError):
        execute(ADAPTER, {"naca": "4412"}, LONG, limits=RunLimits(timeout_s=0.3))
    assert time.monotonic() - t0 < 5.3
    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    with pytest.raises(SolverCancelledError):
        execute(ADAPTER, {"naca": "4412"}, LONG, cancel=tok)
    assert _children(exe) - before == set()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("aeroforge-")] == []


@needs_xfoil
def test_naca_generator_and_success_paths_leave_no_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    naca_coordinates("23012")
    polar({"naca": "0012"}, R([0.0]), reynolds=1e6)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("aeroforge-")] == []


def test_missing_xfoil_is_a_clear_error(tmp_path, monkeypatch):
    import aeroforge.solvers.aero.xfoil as xf

    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    av = xf.XfoilAdapter().detect()
    assert not av.available and "build_xfoil.sh" in (av.reason or "")
    with pytest.raises(SolverUnavailableError, match=r"build_xfoil\.sh"):
        execute(xf.XfoilAdapter(), {"naca": "0012"}, {"alpha": [0.0], "reynolds": 1e6})
    with pytest.raises(SolverInputError, match="XFOIL unavailable"):
        xf.naca_coordinates("23012")


@needs_xfoil
def test_concurrent_xfoil_runs_match_serial(tmp_path):
    cases = [("0012", 1e6), ("2412", 3e6), ("4412", 6e6), ("23012", 1e6)]
    a = R([0.0, 3.0, 6.0])
    serial = {c: polar({"naca": c[0]}, a, reynolds=c[1])["cl"].tolist() for c in cases}
    got: dict = {}
    errs: list = []

    def work(c):
        try:
            got[c] = execute(ADAPTER, {"naca": c[0]}, {"alpha": a, "reynolds": c[1]},
                             project_dir=tmp_path)["cl"].tolist()
        except BaseException as e:  # pragma: no cover
            errs.append(e)

    th = [threading.Thread(target=work, args=(c,)) for c in cases]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert not errs and got == serial
    assert len(list((tmp_path / "runs" / "xfoil").iterdir())) == 4


# ---------------------------------------------------------------------------------------------
# 5. cost model
# ---------------------------------------------------------------------------------------------
def test_xfoil_cost_model_label_and_fit_errors():
    # E-C: stated maxima CPU 29 %, memory 6 %, disk 7 % (+1 % for coefficient rounding).
    from aeroforge.solvers.aero.xfoil import COST_MODEL

    est = COST_MODEL.estimate(npan=160, n_points=10)
    assert "LOADED" in est.basis and "not for system requirements" in est.basis
    res = json.loads((ROOT / "benchmarks/results/avl_xfoil-darwin-arm64.json").read_text())
    rows = [r for r in res["rows"] if r["solver"] == "xfoil"]
    assert rows
    cpu, mem, disk = [], [], []
    for r in rows:
        e = COST_MODEL.estimate(npan=r["npan"], n_points=r["n_points"])
        cpu.append(abs(e.cpu_seconds / r["cpu_s"] - 1))
        mem.append(abs(e.peak_memory_bytes / r["peak_rss_bytes"] - 1))
        disk.append(abs(e.disk_bytes / r["disk_bytes"] - 1))
    assert max(cpu) <= 0.30 and max(mem) <= 0.07 and max(disk) <= 0.08
