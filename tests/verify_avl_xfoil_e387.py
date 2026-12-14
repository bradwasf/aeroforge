"""XFOIL adapter against the Eppler 387 low-Reynolds-number experiment of NASA TM-4062.

Reference: McGhee, Walker, Millard, NASA TM-4062 (1988), Langley Low-Turbulence Pressure Tunnel,
Table B1 (15 psi runs, increasing α) at R = 100 000, 200 000, 300 000 and 460 000; airfoil from
the design coordinates of Table I. Transcribed in ``validation/reference/eppler387_tm4062.json``
(provenance and transcription method in the file).

The oracle is the measurement only. XFOIL runs with the adapter defaults (160 panel nodes, n_crit
9, free transition), at the block's Reynolds and Mach numbers, at the measured angles of attack;
nothing is tuned. Metrics and tolerances were fixed before the first run:

- X1 cl_α, least-squares slope over the measured points with −2° ≤ α ≤ 4°: within 10 %.
- X2 cl at α = 0 (mean of the measured points with |α| ≤ 0.02°): within 0.05.
- X3 cm about c/4, mean over −2° ≤ α ≤ 4°: within 0.010.
- X4 cd at every measured point with −2° ≤ α ≤ 4°: within 20 % (R ≥ 200 000), 30 % (R = 100 000).
- X5 cl_max (tabulated maximum; XFOIL maximum over 0…16° in 0.25° steps): within 10 %.

A point that XFOIL does not converge inside a window fails that metric (it is not dropped); a
cl_max sweep that exceeds its CPU budget (STALL_CPU_S) or wall limit (STALL_WALL_S) fails X5. Results outside a tolerance
are strict xfails with the measured value in the reason.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import sys
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers.aero.xfoil import (
    FLAG_POINT_STOPPED,
    NONFINITE_PATCH,
    STOPPED_CLASS,
    XfoilAdapter,
    build_record,
    model_form_flags,
    polar,
)
from aeroforge.solvers.base import SolverError, SolverTimeoutError
from aeroforge.solvers.execution import RunLimits
from aeroforge.solvers.registry import execute

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "validation" / "reference" / "eppler387_tm4062.json"
HAVE_XFOIL = XfoilAdapter().detect().available
pytestmark = pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                "scripts/build_xfoil.sh (installs .tools/bin/xfoil)")



def nonfinite_patch_in_use() -> tuple[bool, str]:
    """Whether the XFOIL in use carries patches/xfoil/0002 (the plotlib guard of #200), read
    from the build record scripts/build_xfoil.sh writes beside the binary, and the evidence.

    Without a record (the component's revision 1 was built before 0002 and before the record
    existed; revision 2 ships both, #246), or with a record that does not list this patch with
    the in-repo SHA-256,
    the binary is treated as lacking it: XFOIL then hangs at the diverging point and the
    adapter's CPU limit stops it (xfoil.point_timeout, the rest of the polar kept)."""
    av = XfoilAdapter().detect()
    if not av.available or av.location is None:
        return False, f"XFOIL unavailable: {av.reason}"
    want = hashlib.sha256((ROOT / "patches" / "xfoil" / NONFINITE_PATCH).read_bytes()).hexdigest()
    rec = build_record(av.location)
    if rec is None:
        return False, f"no build record beside {av.location}"
    if rec.get(NONFINITE_PATCH) != want:
        return False, (f"build record of {av.location} lists {sorted(rec)}, not "
                       f"{NONFINITE_PATCH} with SHA-256 {want}")
    return True, f"build record of {av.location} lists {NONFINITE_PATCH} ({want[:12]}…)"


WINDOW = (-2.0, 4.0)
TOL = {"cl_alpha": 0.10, "cl0": 0.05, "cm": 0.010, "cl_max": 0.10}
TOL_CD = {100000: 0.30, 200000: 0.20, 300000: 0.20, 460000: 0.20}
REYNOLDS = (100000, 200000, 300000, 460000)
SWEEP = np.arange(0.0, 16.0 + 1e-9, 0.25)
#: The 0…16° sweep takes about 3 s of CPU; an XFOIL process past this CPU budget has hung
#: (issue #200; the adapter then keeps the other points and flags the stopped one, so X5 is
#: still computed). CPU time, not wall time, so machine load cannot fail the check; the wall
#: limit only backs it up.
STALL_CPU_S = 30
STALL_WALL_S = 900.0

# Pre-registered metrics that exceed their tolerance: (metric, Re) -> measured value. Filled from
# the first run of this file and never used to change a tolerance.
OUTSIDE: dict[tuple[str, int], str] = {
    ("X1", 100000): "XFOIL 0.1072 vs exp 0.0963 /deg (+11.4 %, tol 10 %); +4.9 … +5.5 % at "
                    "R ≥ 200 000",
    ("X4", 300000): "XFOIL −21.0 % at α = −1.00° (tol 20 %); −7 … −16 % at the other points. XFOIL "
                    "under-predicts cd at every compared point of every block",
    ("X4", 460000): "XFOIL −20.7 % at α = −0.50° (tol 20 %); −5 … −17 % at the other points",
    ("X5", 100000): "XFOIL 1.333 at 11° vs exp 1.207 at 9.02° (+10.4 %, tol 10 %)",
    # ("X5", 460000) was here until #200: XFOIL hung at α = 16° (a plot label of CD = Infinity
    # looped forever in plotlib) and no polar was returned. With the plotlib patch the sweep
    # returns: cl_max 1.365 at 11.75° vs exp 1.284 at 11° (+6.3 %), inside the tolerance.
}


#: XFOIL on Windows arm64 is built with LLVM flang (MSYS2 has no GNU Fortran there;
#: scripts/build_xfoil.sh), every other build with GNU Fortran. The flang build does not hang
#: at α = 16° at R = 460 000: in the Windows arm64 tests it returns the sweep, cl_max 1.365 at
#: 11.75° (+6.3 %, inside the 10 % tolerance). The X5 entry at R = 460 000 describes the GNU
#: Fortran builds, so for the flang build X5 there is checked against the tolerance.
FLANG_BUILD = sys.platform == "win32" and platform.machine().upper() == "ARM64"
GNU_FORTRAN_ONLY = {("X5", 460000)}


def _num(s: str) -> float:
    return math.nan if s.startswith("*") else float(s)


@cache
def reference() -> dict:
    return json.loads(DATA.read_text())


def coordinates() -> np.ndarray:
    """Selig order (TE → upper → LE → lower → TE) from the printed design ordinates."""
    af = reference()["airfoil"]
    up = np.array([[float(x), float(z)] for x, z in af["upper_as_printed"]])
    lo = np.array([[float(x), float(z)] for x, z in af["lower_as_printed"]])
    return np.vstack([up[::-1], lo[1:]])


def block(re: int) -> dict:
    (b,) = [b for b in reference()["blocks"] if b["reynolds"] == re]
    rows = np.array([[_num(v) for v in r] for r in b["rows_as_printed"]])
    return {"re": re, "mach": b["mach"], "a": rows[:, 0], "cl": rows[:, 1], "cd": rows[:, 2],
            "cm": rows[:, 3]}


def _run(alpha_deg: np.ndarray, re: int, mach: float) -> dict[float, tuple]:
    ua = np.unique(np.round(alpha_deg, 3))
    o = polar({"coordinates": coordinates()}, np.radians(ua), reynolds=re, mach=mach)
    conv = np.asarray(o["converged"], bool)
    return {float(a): (float(cl), float(cd), float(cm), bool(c)) for a, cl, cd, cm, c in
            zip(ua, o["cl"], o["cd"], o["cm"], conv, strict=True)}


@cache
def metrics(re: int) -> dict:
    b = block(re)
    a = b["a"]
    win = (a >= WINDOW[0] - 1e-9) & (a <= WINDOW[1] + 1e-9)
    pts = _run(a[win], re, b["mach"])
    x = np.array([pts[float(round(v, 3))] for v in a[win]])
    xcl, xcd, xcm, ok = x[:, 0], x[:, 1], x[:, 2], x[:, 3].astype(bool)
    e_slope = np.polyfit(a[win], b["cl"][win], 1)[0]
    x_slope = np.polyfit(a[win], xcl, 1)[0] if ok.all() else math.nan
    z = np.abs(a[win]) <= 0.02 + 1e-9
    e_cl0, x_cl0 = float(np.mean(b["cl"][win][z])), float(np.mean(xcl[z]))
    e_cm, x_cm = float(np.mean(b["cm"][win])), float(np.mean(xcm)) if ok.all() else math.nan
    cd_rel = xcd / b["cd"][win] - 1.0
    return {
        "re": re, "mach": b["mach"], "n_window": int(win.sum()), "n_converged": int(ok.sum()),
        "cl_alpha_exp_per_deg": e_slope, "cl_alpha_xfoil_per_deg": x_slope,
        "cl_alpha_rel": x_slope / e_slope - 1.0,
        "cl0_exp": e_cl0, "cl0_xfoil": x_cl0,
        "cm_exp": e_cm, "cm_xfoil": x_cm,
        "cd_alpha": a[win].tolist(), "cd_exp": b["cd"][win].tolist(), "cd_xfoil": xcd.tolist(),
        "cd_rel": cd_rel.tolist(),
        "cd_rel_max_abs": float(np.max(np.abs(cd_rel))) if ok.all() else math.nan,
    }


@cache
def stall(re: int) -> dict:
    b = block(re)
    i = int(np.nanargmax(b["cl"]))
    out = {"cl_max_exp": float(b["cl"][i]), "alpha_cl_max_exp": float(b["a"][i])}
    try:
        hi = execute(XfoilAdapter(), {"coordinates": coordinates()},
                     {"alpha": list(np.radians(SWEEP)), "reynolds": re, "mach": b["mach"]},
                     limits=RunLimits(timeout_s=STALL_WALL_S, cpu_seconds=STALL_CPU_S))
    except SolverTimeoutError:
        return out | {"timeout": True, "cl_max_rel": math.nan}
    except SolverError as exc:
        if "cpu_seconds" not in str(exc):
            raise
        return out | {"timeout": True, "cl_max_rel": math.nan}
    # pre-registered: a sweep whose XFOIL exceeds its CPU budget fails X5, also now that the
    # adapter returns the other points (#200); cl_max over the points kept is still recorded
    stopped = FLAG_POINT_STOPPED in [f.code for f in hi.flags]
    ch = np.asarray(hi["cl"], float)
    j = int(np.nanargmax(ch))
    kept_rel = float(ch[j]) / out["cl_max_exp"] - 1.0
    return out | {
        "timeout": stopped, "cl_max_xfoil": float(ch[j]), "alpha_cl_max_xfoil": float(SWEEP[j]),
        "cl_max_xfoil_resolved": bool(np.any(np.isfinite(ch[j + 1:]))),
        "cl_max_rel": math.nan if stopped else kept_rel, "cl_max_rel_kept": kept_rel,
        "sweep_unconverged_deg": SWEEP[~np.asarray(hi["converged"], bool)].tolist(),
        "sweep_stopped_deg": SWEEP[np.asarray(hi["nonconvergence"]) == STOPPED_CLASS].tolist(),
    }


def _check(metric: str, re: int, ok: bool, detail: str) -> None:
    if (metric, re) in OUTSIDE and not (FLANG_BUILD and (metric, re) in GNU_FORTRAN_ONLY):
        assert not ok, f"{metric} at R = {re} now within tolerance ({detail})"
        pytest.xfail(f"{metric} at R = {re} outside the pre-registered tolerance: "
                     f"{OUTSIDE[(metric, re)]}")
    assert ok, detail


def test_transcription_is_consistent():
    # Coordinates: unit chord, LE at the origin, upper above lower; rows complete.
    xy = coordinates()
    assert xy[0, 0] == 1.0 and xy[-1, 0] == 1.0 and xy[:, 0].min() == 0.0
    assert xy.shape == (56, 2)
    for re in REYNOLDS:
        b = block(re)
        assert np.all(np.diff(b["a"]) >= -1e-9), "increasing-α runs"
        assert np.all(np.isfinite(b["cl"])) and np.all(np.isfinite(b["cm"]))


@pytest.mark.parametrize("re", REYNOLDS)
def test_x1_lift_curve_slope(re):
    m = metrics(re)
    _check("X1", re, abs(m["cl_alpha_rel"]) <= TOL["cl_alpha"],
           f"cl_α XFOIL {m['cl_alpha_xfoil_per_deg']:.4f} vs exp {m['cl_alpha_exp_per_deg']:.4f}"
           f" /deg ({m['cl_alpha_rel']:+.1%}), converged {m['n_converged']}/{m['n_window']}")


@pytest.mark.parametrize("re", REYNOLDS)
def test_x2_lift_at_zero_alpha(re):
    m = metrics(re)
    _check("X2", re, abs(m["cl0_xfoil"] - m["cl0_exp"]) <= TOL["cl0"],
           f"cl(0) XFOIL {m['cl0_xfoil']:.3f} vs exp {m['cl0_exp']:.3f}")


@pytest.mark.parametrize("re", REYNOLDS)
def test_x3_pitching_moment(re):
    m = metrics(re)
    _check("X3", re, abs(m["cm_xfoil"] - m["cm_exp"]) <= TOL["cm"],
           f"mean cm XFOIL {m['cm_xfoil']:.4f} vs exp {m['cm_exp']:.4f}")


@pytest.mark.parametrize("re", REYNOLDS)
def test_x4_drag(re):
    m = metrics(re)
    _check("X4", re, m["cd_rel_max_abs"] <= TOL_CD[re],
           f"max |cd error| {m['cd_rel_max_abs']:.1%} (tol {TOL_CD[re]:.0%}); per point "
           + ", ".join(f"{a:g}°: {r:+.0%}" for a, r in zip(m["cd_alpha"], m["cd_rel"],
                                                           strict=True)))


@pytest.mark.parametrize("re", REYNOLDS)
def test_x5_maximum_lift(re):
    m = stall(re)
    patched, why = nonfinite_patch_in_use()
    if re == 460000 and not patched:
        # #200 without patch 0002: XFOIL hangs at 16° (the label of CD = Infinity). Documented
        # behaviour: the CPU limit stops that point only and the rest of the polar is kept.
        assert m["timeout"] and m["sweep_stopped_deg"] == [16.0], (why, m)
        assert m["sweep_unconverged_deg"] == [16.0], (why, m)
        pytest.xfail(f"X5 at R = 460 000 with an XFOIL lacking patch 0002 ({why}): 16° stopped "
                     f"by the {STALL_CPU_S} s CPU limit (xfoil.point_timeout), the other "
                     f"{SWEEP.size - 1} points kept (cl_max {m['cl_max_xfoil']:.3f} at "
                     f"{m['alpha_cl_max_xfoil']:g}°); a stopped sweep fails X5 as pre-registered")
    if m["timeout"]:
        detail = (f"the 0…16° sweep did not return within {STALL_CPU_S} s of CPU "
                  f"(exp cl_max {m['cl_max_exp']:.3f} at {m['alpha_cl_max_exp']:g}°)")
    else:
        detail = (f"cl_max XFOIL {m['cl_max_xfoil']:.3f} at {m['alpha_cl_max_xfoil']:g}° vs exp "
                  f"{m['cl_max_exp']:.3f} at {m['alpha_cl_max_exp']:g}° ({m['cl_max_rel']:+.1%})")
    _check("X5", re, not m["timeout"] and abs(m["cl_max_rel"]) <= TOL["cl_max"], detail)


@pytest.mark.parametrize("re", REYNOLDS)
def test_x6_errors_lie_in_the_model_form_bands(re):
    """#202: the E387 entries of xfoil.MODEL_FORM hold these errors. Every re-measured
    XFOIL / experiment − 1 lies in the band of its metric that applies at the block's (Re, M),
    and the band applies to the adapter's own E387 case there."""
    m, st = metrics(re), stall(re)
    errs = {"cl_alpha": [m["cl_alpha_rel"]], "cl_at_zero_alpha": [m["cl0_xfoil"] / m["cl0_exp"] - 1],
            "cm_mean": [m["cm_xfoil"] / m["cm_exp"] - 1], "cd": m["cd_rel"],
            "cl_max": [st["cl_max_rel_kept"]]}
    case = XfoilAdapter().translate({"coordinates": coordinates()},
                                    {"alpha": list(np.radians(m["cd_alpha"])), "reynolds": re,
                                     "mach": m["mach"]})
    flags, applicable = model_form_flags(case)
    assert [f.code for f in flags] == ["xfoil.quantity_not_benchmarked"]
    assert sorted(b.metric for b in applicable) == sorted(errs)
    for b in applicable:
        for e in errs[b.metric]:
            assert b.rel_error_lo <= e <= b.rel_error_hi, (re, b.metric, e, b)


def test_write_results(tmp_path):
    """Writes every metric to $AEROFORGE_VERIFY_OUT (if set) for the record."""
    out = os.environ.get("AEROFORGE_VERIFY_OUT")
    res = {re: metrics(re) | stall(re) for re in REYNOLDS}
    if out:
        Path(out).write_text(json.dumps(res, indent=1))
    assert len(res) == 4
