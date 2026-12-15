"""Score AeroForge solver adapters against the experimental benchmark cases.

For every active case and every registered adapter that can represent it, run the adapter at the
case conditions, compare with the transcribed measurements, and write per-solver error statistics
(bias = mean(pred − meas), RMS, max |error|) overall and by regime (Reynolds band, angle-of-attack
band, pre/post stall) to ``validation/benchmarks/results/<solver>.json`` plus ``summary.md``.

Solvers that are not installed, not registered on this branch, or cannot represent a case are
skipped with a recorded reason — never substituted. Scorer modelling choices that the sources do
not fix (transition model, Mach for unspecified tests, wing twist/thickness interpolation) are
written into the results next to the numbers they affect. Method: docs/modules/benchmarks.md.

Each transcribed scalar carries a ``use`` (schema /2): ``scored`` values form the statistics that
may set validated domains; ``reference_only`` values are compared and reported separately
(``reference_statistics``); ``excluded`` and ``not_scored`` values are listed under ``unscored``
with their reason. "Within uncertainty" uses the *measurement* uncertainty only (never print
resolution) and is reported as indeterminate where that is unknown. Wings are run at the test
Reynolds number (geometry scaled; coefficients are scale-invariant).

Usage::

    uv run --extra aero python validation/benchmarks/score.py [--out DIR] [--solvers a,b]
"""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import math
import platform
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchlib as bl

RESULTS_DIR = bl.BENCH_DIR / "results"
FT = 0.3048

#: Adapters the scorer runs where registered; listed so that a missing one is an explicit skip
#: in the results.
PLANNED_ADAPTERS = {
    "avl": "adapter not registered (aeroforge.solvers.default_registry)",
    "xfoil": "adapter not registered (aeroforge.solvers.default_registry)",
}

#: NeuralFoil free-transition amplification factor. The sources do not give a turbulence-based
#: N; 9 is the conventional e^N value for a low-turbulence tunnel and NeuralFoil's default.
N_CRIT_FREE = 9.0
#: Nominal Mach for the 3-D wing tests. The per-wing test Mach is unknown (TN 1270 Fig. 3 is a
#: plot); the cases bound it (``conditions.mach_bounds``, 0.06-0.25 on p.5) and the scorer re-runs
#: every wing at both bounds, at the same Reynolds number, to report the sensitivity.
WING_MACH = 0.15
#: 3-D adapters without profile drag or stall (inviscid lattices): C_Dmin, (L/D)max and C_Lmax are
#: not compared for them.
INVISCID_3D = ("asb.vlm", "avl")
#: Pre-registered acceptance tolerances (docs/modules/benchmarks.md "AVL scoring and pre-registered
#: acceptance tolerances", committed before the first AVL score): absolute, except C_Lα (relative
#: to the measured value). Pre-registered for AVL only; evaluated for asb.vlm for comparison.
ACCEPTANCE_TOL = {"CL_alpha": ("rel", 0.10), "alpha_L0": ("abs", 0.5), "Cm_L0": ("abs", 0.025),
                  "dCm_dCL_L0": ("abs", 0.03)}
ACCEPTANCE_SOLVERS = {"avl": "pre-registered", "asb.vlm": "not pre-registered (comparison only)"}
#: AVL ordinates: AeroSandbox's analytic NACA 4-digit generator, 100 points per side (199 in all,
#: below AVL's 299-point AIRFOIL limit).
AVL_AIRFOIL_POINTS_PER_SIDE = 100
#: Angle-of-attack sweep for derived 3-D characteristics [deg, root chord].
WING_ALPHAS = np.arange(-6.0, 22.0 + 1e-9, 1.0)
#: Linear-fit window for slopes / zero-lift quantities of the wings [deg].
WING_FIT = (-4.0, 6.0)
#: 2-D sweep for derived section characteristics [deg].
SECTION_ALPHAS = np.arange(-10.0, 24.0 + 1e-9, 0.25)

RE_BANDS = ((0.0, 1e6, "Re<1e6"), (1e6, 3e6, "1e6<=Re<3e6"), (3e6, 1e7, "3e6<=Re<1e7"),
            (1e7, math.inf, "Re>=1e7"))
ALPHA_BANDS = ((0.0, 4.0, "|a|<=4"), (4.0, 8.0, "4<|a|<=8"), (8.0, 12.0, "8<|a|<=12"),
               (12.0, math.inf, "|a|>12"))


def re_band(re: float) -> str:
    return next(lbl for lo, hi, lbl in RE_BANDS if lo <= re < hi)


def alpha_band(a_deg: float) -> str:
    a = abs(a_deg)
    return next(lbl for lo, hi, lbl in ALPHA_BANDS if (lo < a <= hi) or (lo == 0.0 and a <= hi))


# ---- helpers ----------------------------------------------------------------------------------


def _git_sha() -> str | None:
    """HEAD SHA, suffixed ``-dirty`` when tracked scorer/case files have uncommitted changes."""
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=bl.ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "validation/benchmarks",
                                "python/aeroforge/solvers"], cwd=bl.ROOT, capture_output=True,
                               text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    changed = [ln for ln in dirty.splitlines() if "validation/benchmarks/results/" not in ln]
    return sha + ("-dirty" if changed else "")


def airfoil_spec(naca: str) -> tuple[dict[str, Any], str]:
    """NeuralFoil adapter model view for a NACA designation, plus a provenance note."""
    if len(naca) == 4 and naca.isdigit():
        return {"naca": naca}, f"NACA {naca} generated analytically by AeroSandbox"
    import aerosandbox as asb

    af = asb.Airfoil(f"naca{naca}")
    if af.coordinates is None:
        raise ValueError(f"no coordinates for NACA {naca}")
    return ({"coordinates": np.asarray(af.coordinates), "name": f"NACA {naca}"},
            f"NACA {naca} coordinates from AeroSandbox's bundled airfoil database "
            f"({len(af.coordinates)} points)")


def linear_fit(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Least-squares y = a x + b; returns (a, b)."""
    a, b = np.polyfit(np.asarray(x, float), np.asarray(y, float), 1)
    return float(a), float(b)


def zero_crossing(x: np.ndarray, y: np.ndarray) -> float:
    """First upward zero crossing of y(x) by linear interpolation (NaN if none)."""
    for i in range(len(x) - 1):
        if y[i] <= 0.0 < y[i + 1] or y[i] < 0.0 <= y[i + 1]:
            return float(x[i] - y[i] * (x[i + 1] - x[i]) / (y[i + 1] - y[i]))
    return float("nan")


def interp_at(xq: float, x: np.ndarray, y: np.ndarray) -> float:
    return float(np.interp(xq, x, y)) if math.isfinite(xq) else float("nan")


# ---- point records ----------------------------------------------------------------------------


def meas_u(unc: dict | None) -> tuple[float | None, str]:
    """(half-width, kind) of a *measurement* uncertainty; (None, kind) when it is not known."""
    if not unc:
        return None, "missing"
    kind = unc.get("kind", "missing")
    if kind == "not_stated" or "value" not in unc:
        return None, kind
    return float(unc["value"]), kind


def point(case: dict, ds: dict, quantity: str, measured: float, predicted: float,
          tags: dict[str, str], unc: dict | None, extra: dict | None = None) -> dict:
    """One compared value. ``u_measured`` is the measurement uncertainty (None = unknown)."""
    err = predicted - measured if math.isfinite(predicted) else float("nan")
    u, kind = meas_u(unc)
    return {"case": case["id"], "dataset": ds["id"], "quantity": quantity,
            "measured": measured, "predicted": predicted, "error": err,
            "u_measured": u, "u_kind": kind, "tags": tags, **(extra or {})}


def unscored(case: dict, ds: dict, quantity: str, use: str, reason: str,
             name: str | None = None) -> dict:
    """A transcribed value that was deliberately not compared, with the reason."""
    return {"case": case["id"], "dataset": ds["id"], "quantity": quantity,
            **({"name": name} if name else {}), "use": use, "reason": reason}


# ---- 2-D airfoil: polar tables (NeuralFoil) ---------------------------------------------------


def score_polar(adapter_id: str, case: dict, ds: dict, run: Callable) -> list[dict]:
    cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
    unc = {c["quantity"]: c.get("uncertainty") for c in ds["columns"]}
    rows = ds["rows"]
    alpha = np.array([r[cols["alpha"]] for r in rows], float)
    cond = ds["conditions"]
    tr = cond["transition"]
    settings: dict[str, Any] = {"alpha": np.radians(alpha), "reynolds": cond["reynolds"],
                                "mach": cond.get("mach", 0.0), "n_crit": N_CRIT_FREE}
    if tr["type"] == "fixed":
        settings["xtr_upper"] = tr["x_over_c_upper"]
        settings["xtr_lower"] = tr["x_over_c_lower"]
    view, _ = airfoil_spec(case["geometry"]["definition"]["naca"])
    out = run(adapter_id, view, settings)
    # NeuralFoil reports a per-point analysis_confidence; XFOIL does not (None). XFOIL leaves
    # non-converged angles as NaN, which point() counts as failures.
    conf = np.asarray(out["analysis_confidence"], float) if _has(out, "analysis_confidence") \
        else None
    cl_meas = np.array([r[cols["cl"]] for r in rows], float)
    a_clmax = alpha[int(np.nanargmax(cl_meas))]
    pts = []
    for i, r in enumerate(rows):
        tags = {"re_band": re_band(cond["reynolds"]), "alpha_band": alpha_band(alpha[i]),
                "stall": "pre_stall" if alpha[i] <= a_clmax else "post_stall",
                "transition": tr["type"]}
        for q, key in (("cl", "cl"), ("cd", "cd"), ("cm_c4", "cm")):
            m = r[cols[q]]
            if m is None:
                continue
            pts.append(point(case, ds, q, m, float(out[key][i]), tags, unc.get(q),
                             {"alpha_deg": float(alpha[i]), "reynolds": cond["reynolds"],
                              "analysis_confidence": None if conf is None else float(conf[i])}))
    return pts


# ---- 2-D airfoil: summary characteristics (NeuralFoil) ----------------------------------------


#: Incomplete-sweep rule (#241; docs/modules/benchmarks.md "Incomplete sweeps"), fixed before
#: any re-score with it: at most this fraction of the sweep may be missing (rule 1) ...
SWEEP_MAX_MISSING_FRAC = 0.05
#: ... at most this many angles of the [α_L0 − 2°, α_L0 + 8°] fit window (rule 4) ...
FIT_MAX_MISSING = 2
#: ... and no missing angle within this distance of a sweep extremum [deg] (rule 5).
EXTREMUM_CLEARANCE_DEG = 1.0


def section_characteristics(adapter_id: str, view: dict, re: float, mach: float,
                            run: Callable) -> dict[str, Any]:
    """Derived section characteristics from one α sweep (definitions in docs/modules/benchmarks.md).

    Angles with a non-finite c_l, c_d or c_m are *missing*; the characteristics come from the
    converged angles under the incomplete-sweep rules (:data:`SWEEP_MAX_MISSING_FRAC`,
    :data:`FIT_MAX_MISSING`, :data:`EXTREMUM_CLEARANCE_DEG`). A characteristic a rule refuses
    is NaN (scored as a failed point). ``missing_alpha_deg`` lists the missing angles and
    ``refused`` the refused characteristics with the rule.
    """
    a = SECTION_ALPHAS
    o = run(adapter_id, view, {"alpha": np.radians(a), "reynolds": re, "mach": mach,
                               "n_crit": N_CRIT_FREE})
    cl, cd, cm = np.asarray(o["cl"]), np.asarray(o["cd"]), np.asarray(o["cm"])
    ok = np.isfinite(cl) & np.isfinite(cd) & np.isfinite(cm)
    missing = [float(x) for x in a[~ok]]
    names = ("alpha_l0", "cl_alpha", "cl_max", "cd_min", "cl_opt", "cm_ac", "x_ac_ahead")
    res: dict[str, Any] = {k: float("nan") for k in names}
    res["missing_alpha_deg"] = missing
    refused: dict[str, str] = {}
    res["refused"] = refused
    if (~ok).sum() > SWEEP_MAX_MISSING_FRAC * a.size:
        refused.update(dict.fromkeys(names, f"rule 1: {len(missing)} of {a.size} angles missing"))
        return res
    if np.any(~ok[:-1] & ~ok[1:]):
        refused.update(dict.fromkeys(names, "rule 2: two consecutive angles missing"))
        return res
    step = float(a[1] - a[0])
    ac, clc, cdc, cmc = a[ok], cl[ok], cd[ok], cm[ok]
    a0 = zero_crossing(ac, clc)
    j = next((i for i in range(len(ac) - 1) if ac[i] <= a0 <= ac[i + 1]), None)
    if not math.isfinite(a0) or j is None or ac[j + 1] - ac[j] > step + 1e-9:
        refused.update(dict.fromkeys(("alpha_l0", "cm_ac", "cl_alpha", "x_ac_ahead"),
                                     "rule 3: zero crossing not between adjacent converged angles"))
    else:
        res["alpha_l0"], res["cm_ac"] = a0, interp_at(a0, ac, cmc)
        full = (a >= a0 - 2.0) & (a <= a0 + 8.0)
        n_miss = int((full & ~ok).sum())
        if n_miss > FIT_MAX_MISSING:
            refused.update(dict.fromkeys(("cl_alpha", "x_ac_ahead"),
                                         f"rule 4: {n_miss} of {int(full.sum())} fit-window "
                                         "angles missing"))
        else:
            win = (ac >= a0 - 2.0) & (ac <= a0 + 8.0)
            res["cl_alpha"], _ = linear_fit(ac[win], clc[win])
            dcm_dcl, _ = linear_fit(clc[win], cmc[win])
            res["x_ac_ahead"] = 100.0 * dcm_dcl
    miss = np.asarray(missing)

    def clear(at: float) -> bool:
        return not np.any(np.abs(miss - at) <= EXTREMUM_CLEARANCE_DEG + 1e-9)

    low = (ac >= -10.0) & (ac <= 12.0)
    i_min = int(np.argmin(np.where(low, cdc, np.inf)))
    if clear(float(ac[i_min])):
        res["cd_min"], res["cl_opt"] = float(cdc[i_min]), float(clc[i_min])
    else:
        refused.update(dict.fromkeys(("cd_min", "cl_opt"), "rule 5: a missing angle within "
                                     f"{EXTREMUM_CLEARANCE_DEG:g} deg of the c_d minimum"))
    i_max = int(np.argmax(clc))
    if clear(float(ac[i_max])):
        res["cl_max"] = float(clc[i_max])
    else:
        refused["cl_max"] = (f"rule 5: a missing angle within {EXTREMUM_CLEARANCE_DEG:g} deg of "
                             "the c_l maximum")
    return res


SECTION_REGIME = {"alpha_l0": "linear", "cl_alpha": "linear", "cm_ac": "linear",
                  "x_ac_ahead": "linear", "cd_min": "drag", "cl_opt": "drag", "cl_max": "stall"}


def score_section_scalars(adapter_id: str, case: dict, ds: dict,
                          run: Callable) -> tuple[list[dict], list[dict], list[dict]]:
    """Compare section characteristics; returns (scored, reference-only, unscored) records."""
    re = ds["conditions"]["reynolds"]
    compared = [v for v in ds["values"] if v["use"] in bl.COMPARED_USES]
    skipped = [unscored(case, ds, v["quantity"], v["use"], v.get("use_note", ""), v["name"])
               for v in ds["values"] if v["use"] not in bl.COMPARED_USES]
    if not compared:
        return [], [], skipped
    view, _ = airfoil_spec(case["geometry"]["definition"]["naca"])
    pred = section_characteristics(adapter_id, view, re, 0.0, run)
    scored, ref = [], []
    for v in compared:
        q = v["quantity"]
        if q not in pred:
            skipped.append(unscored(case, ds, q, "not_applicable",
                                    f"{adapter_id} section sweep has no {q} output", v["name"]))
            continue
        extra: dict[str, Any] = {"reynolds": re, "use": v["use"]}
        if pred["missing_alpha_deg"]:
            extra["missing_alpha_deg"] = pred["missing_alpha_deg"]
        if q in pred["refused"]:
            extra["refused"] = pred["refused"][q]
        p = point(case, ds, q, v["value"], pred[q],
                  {"re_band": re_band(re), "regime": SECTION_REGIME[q]},
                  v.get("uncertainty"), extra)
        (scored if v["use"] == "scored" else ref).append(p)
    return scored, ref, skipped


def lift_slope_vs_measured(adapter_id: str, case: dict, ds: dict, run: Callable) -> dict:
    """Lift-curve slope of a measured polar against the solver at the same conditions.

    Measured: least squares over the tabulated points with |alpha| <= 6 deg. Solver: least squares
    over alpha = -4..6 deg in 0.25 deg steps at the dataset's Re, Mach and transition (the method
    of validation/scripts/verify_benchmarks_neuralfoil.py, so the two can be compared).
    """
    cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
    a = np.array([r[cols["alpha"]] for r in ds["rows"]], float)
    cl = np.array([r[cols["cl"]] for r in ds["rows"]], float)
    w = np.abs(a) <= 6.0
    meas, _ = linear_fit(a[w], cl[w])
    grid = np.arange(-4.0, 6.0 + 1e-9, 0.25)
    cond = ds["conditions"]
    st: dict[str, Any] = {"alpha": np.radians(grid), "reynolds": cond["reynolds"],
                          "mach": cond.get("mach", 0.0), "n_crit": N_CRIT_FREE}
    if cond["transition"]["type"] == "fixed":
        st["xtr_upper"] = cond["transition"]["x_over_c_upper"]
        st["xtr_lower"] = cond["transition"]["x_over_c_lower"]
    view, _ = airfoil_spec(case["geometry"]["definition"]["naca"])
    pred, _ = linear_fit(grid, np.asarray(run(adapter_id, view, st)["cl"], float))
    return {"case": case["id"], "dataset": ds["id"], "reynolds": cond["reynolds"],
            "transition": cond["transition"]["type"], "n_measured": int(w.sum()),
            "cl_alpha_measured": meas, "cl_alpha_predicted": pred, "ratio": pred / meas}


# ---- 3-D wings (AeroSandbox VLM / LiftingLine / AeroBuildup) ----------------------------------


def wing_airplane(case: dict, n_sections: int = 9):
    """asb.Airplane for a ``geometry.kind == 'wing'`` case (interpolation per geometry.interpolation)."""
    import aerosandbox as asb
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates

    g = case["geometry"]
    root, tip = g["sections"][0], g["sections"][-1]

    def naca_params(d: str) -> tuple[float, float, float]:
        return int(d[0]) / 100, int(d[1]) / 10, float(d[2:]) / 100

    pr, pt = naca_params(root["airfoil"]["naca"]), naca_params(tip["airfoil"]["naca"])
    if pr[:2] != pt[:2]:
        raise ValueError("root and tip mean lines differ; interpolation not defined")
    xsecs = []
    for s in np.linspace(0.0, 1.0, n_sections):
        lerp = lambda k, s=s: root[k] + s * (tip[k] - root[k])  # noqa: E731
        t = pr[2] + s * (pt[2] - pr[2])
        xy = get_NACA_coordinates(max_camber=pr[0], camber_loc=pr[1], thickness=t)
        xsecs.append(asb.WingXSec(xyz_le=[lerp("x_le_m"), lerp("y_m"), lerp("z_le_m")],
                                  chord=lerp("chord_m"), twist=lerp("twist_deg"),
                                  airfoil=asb.Airfoil(name=f"naca44{100 * t:.1f}", coordinates=xy)))
    ref = g["reference"]
    return asb.Airplane(name=case["id"], xyz_ref=ref["moment_ref_m"],
                        wings=[asb.Wing(name="wing", symmetric=g["symmetric"], xsecs=xsecs)],
                        s_ref=ref["area_m2"], b_ref=ref["span_m"], c_ref=ref["chord_m"])


def wing_aircraft(case: dict):
    """Canonical ``aeroforge.model.Aircraft`` for a ``geometry.kind == 'wing'`` case (AVL).

    Two sections, root and construction tip, with the case's leading edges, chords, twist and
    reference quantities, interpolated linearly as the cases are. AVL itself interpolates
    incidence and camber chord-weighted; its adapter inserts sections so that the deck follows
    the linear interpolation within ``SECTION_INTERP_TOL_DEG`` (#176). Airfoils are the ordinates of
    AeroSandbox's NACA 4-digit generator at each section's printed thickness (fractional allowed),
    the generator :func:`wing_airplane` uses (docs/modules/benchmarks.md, #62).
    """
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates

    from aeroforge.model import load_aircraft

    g = case["geometry"]
    if not g.get("symmetric", True):
        raise ValueError("wing_aircraft expects a symmetric (half-span) wing case")
    secs, afs = [], {}
    for i, sec in enumerate((g["sections"][0], g["sections"][-1])):
        d = sec["airfoil"]["naca"]
        if len(d) < 4 or not d[:2].isdigit():
            raise ValueError(f"not a NACA 4-digit designation: {d!r}")
        xy = get_NACA_coordinates(max_camber=int(d[0]) / 100, camber_loc=int(d[1]) / 10,
                                  thickness=float(d[2:]) / 100,
                                  n_points_per_side=AVL_AIRFOIL_POINTS_PER_SIDE)
        key = f"s{i}"
        afs[key] = {"coordinates": [[float(x), float(y)] for x, y in np.asarray(xy)]}
        secs.append({"leading_edge": [float(sec["x_le_m"]), float(sec["y_m"]),
                                      float(sec["z_le_m"])],
                     "chord": float(sec["chord_m"]), "twist": math.radians(sec["twist_deg"]),
                     "airfoil": key})
    ref = g["reference"]
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": case["id"], "data_status": "public_reference",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {"wing": {"role": "main_wing", "symmetric": True,
                                        "sections": secs}},
                     "reference": {"area": float(ref["area_m2"]), "span": float(ref["span_m"]),
                                   "chord": float(ref["chord_m"]),
                                   "moment_reference": [float(v) for v in ref["moment_ref_m"]]}},
        "airfoils": afs})


def avl_indicator(o: Any, a: np.ndarray, win: np.ndarray, a0: float, slope: float,
                  dcm: float) -> dict[str, Any]:
    """AVL's lattice error indicator propagated to the derived wing quantities (#39, #62).

    AVL reports ``<q>_num_err`` (an indicator, not a bound: ``num_err_kind``) for every scalar
    output. The derived quantities take: C_Lα the largest ``CL_alpha_num_err`` over the fit
    window (AVL is linear, so its analytic C_Lα is the fitted slope); α_L0 ``CL_num_err`` at
    α_L0 divided by the slope [deg]; C_m(L=0) ``Cm_num_err`` at α_L0 plus |dC_m/dC_L| ×
    ``CL_num_err``; dC_m/dC_L the first-order propagation of ``Cm_alpha_num_err`` and
    ``CL_alpha_num_err`` through C_mα / C_Lα.
    """
    def arr(k: str) -> np.ndarray:
        return np.asarray(o[k], float)

    cla, cma = arr("CL_alpha"), arr("Cm_alpha")  # per rad
    e_cla, e_cma = arr("CL_alpha_num_err"), arr("Cm_alpha_num_err")
    e_cl, e_cm = arr("CL_num_err"), arr("Cm_num_err")
    e_slope_rad = float(np.max(e_cla[win]))
    i = int(np.argmin(np.abs(a - a0))) if math.isfinite(a0) else 0
    ratio = np.abs(e_cma / cla) + np.abs(cma * e_cla / cla**2)
    return {"CL_alpha": e_slope_rad * math.pi / 180.0,
            "alpha_L0": float(interp_at(a0, a, e_cl)) / slope if slope else float("nan"),
            "Cm_L0": float(interp_at(a0, a, e_cm)) + abs(dcm) * float(e_cl[i]),
            "dCm_dCL_L0": float(np.max(ratio[win])),
            "lattice_converged_all": bool(np.all(np.asarray(o["lattice_converged"], bool))),
            "unconverged": list(o.settings.get("lattice_study", {}).get("unconverged", [])),
            "num_err_kind": o.settings.get("lattice_study", {}).get("num_err_kind"),
            "lattices": o.settings.get("lattice_study", {}).get("lattices")}


def wing_characteristics(adapter_id: str, case: dict, run3d: Callable,
                         mach: float = WING_MACH) -> dict[str, float]:
    """Derived wing characteristics at ISA sea level and ``mach`` for the geometry as given.

    ``reynolds_mac`` / ``mach_solver`` are the values the solver reports for its run
    (``reynolds_cref`` on the reference chord); where an adapter does not report them they are
    computed from the same ISA atmosphere.
    """
    from aeroforge.solvers.aero._asb import FlightCondition

    base = FlightCondition.from_mach(mach)
    conds = [{"velocity": base.velocity, "alpha": math.radians(a)} for a in WING_ALPHAS]
    mref = case["geometry"]["reference"]["moment_ref_m"]
    if adapter_id == "avl":  # canonical model (AVL default lattice and lattice study)
        o = run3d(adapter_id, {"aircraft": wing_aircraft(case), "moment_ref_struct": mref},
                  {"conditions": conds, "derivatives": True, "derivative_vars": ["alpha"],
                   "strips": False, "hinge_moments": False})
    else:
        o = run3d(adapter_id, {"airplane": wing_airplane(case), "moment_ref_struct": mref},
                  {"conditions": conds})
    a = WING_ALPHAS
    CL, CD, Cm = (np.asarray(o[k], float) for k in ("CL", "CD", "Cm"))
    win = (a >= WING_FIT[0]) & (a <= WING_FIT[1])
    slope, _ = linear_fit(a[win], CL[win])
    a0 = zero_crossing(a, CL)
    dcm, _ = linear_fit(CL[win], Cm[win])
    re_mac = (float(np.asarray(o["reynolds_cref"], float)[0]) if _has(o, "reynolds_cref") else
              base.velocity * case["geometry"]["reference"]["chord_m"] / _nu_sea_level())
    m_sol = float(np.asarray(o["mach"], float)[0]) if _has(o, "mach") else mach
    res: dict[str, Any] = {"CL_alpha": slope, "alpha_L0": a0, "Cm_L0": interp_at(a0, a, Cm),
                           "dCm_dCL_L0": dcm, "reynolds_mac": re_mac, "mach_solver": m_sol}
    if adapter_id == "avl":
        res["_indicator"] = avl_indicator(o, a, win, a0, slope, dcm)
    if adapter_id not in INVISCID_3D:  # lattice drag is inviscid induced drag only; no stall
        res |= {"CD_min": float(CD.min()), "CL_max": float(CL.max()),
                "LD_max": float(np.max(np.where(CD > 0, CL / CD, -np.inf)))}
    return res


#: AVL outputs each derived wing quantity is computed from (for its lattice-study verdict).
_AVL_SOURCES = {"CL_alpha": ("CL", "CL_alpha"), "alpha_L0": ("CL",), "Cm_L0": ("CL", "Cm"),
                "dCm_dCL_L0": ("CL_alpha", "Cm_alpha")}


def acceptance(points: list[dict]) -> dict[str, Any]:
    """Pre-registered acceptance (:data:`ACCEPTANCE_TOL`) of scored wing points, per quantity."""
    out: dict[str, Any] = {}
    for q, (kind, tol) in ACCEPTANCE_TOL.items():
        ps = [p for p in points if p["quantity"] == q]
        if not ps:
            continue
        rows = []
        for p in ps:
            t = tol * abs(p["measured"]) if kind == "rel" else tol
            ok = math.isfinite(p["error"]) and abs(p["error"]) <= t
            rows.append({"case": p["case"], "measured": p["measured"],
                         "predicted": p["predicted"], "error": p["error"], "tol": t,
                         "within": bool(ok)})
        out[q] = {"tolerance": {"kind": kind, "value": tol}, "n": len(rows),
                  "n_within": sum(r["within"] for r in rows),
                  "all_within": all(r["within"] for r in rows), "cases": rows}
    return out


def _has(o: Any, key: str) -> bool:
    try:
        o[key]
    except (KeyError, IndexError, TypeError):
        return False
    return True


def scaled_wing_case(case: dict, k: float) -> dict:
    """Copy of a wing case with every length multiplied by ``k`` (areas by k^2).

    Force and moment coefficients are invariant under geometric scaling at fixed Re and Mach, so
    scaling the model is how the scorer reaches the test Reynolds number at a chosen Mach number
    in ISA sea-level air.
    """
    big = copy.deepcopy(case)
    g = big["geometry"]
    for s in g["sections"]:
        for key in ("y_m", "x_le_m", "z_le_m", "chord_m"):
            s[key] *= k
    r = g["reference"]
    r["area_m2"] *= k * k
    r["span_m"] *= k
    r["chord_m"] *= k
    r["moment_ref_m"] = [x * k for x in r["moment_ref_m"]]
    return big


def sea_level_reynolds(case: dict, mach: float) -> float:
    """Re on the reference chord of the case geometry as given, ISA sea level, at ``mach``."""
    from aeroforge.solvers.aero._asb import FlightCondition

    v = FlightCondition.from_mach(mach).velocity
    return v * case["geometry"]["reference"]["chord_m"] / _nu_sea_level()


def wing_at_test_reynolds(adapter_id: str, case: dict, re_test: float, mach: float,
                          run3d: Callable) -> tuple[dict[str, float], float, float]:
    """Characteristics at Re_MAC = ``re_test`` and ``mach``: (results, length scale, Re unscaled)."""
    re0 = sea_level_reynolds(case, mach)
    k = re_test / re0
    return wing_characteristics(adapter_id, scaled_wing_case(case, k), run3d, mach), k, re0


def _nu_sea_level() -> float:
    from aeroforge.solvers.aero._asb import atmosphere

    atm = atmosphere(0.0, 0.0)
    return float(atm.dynamic_viscosity() / atm.density())


WING_REGIME = {"CL_alpha": "linear", "alpha_L0": "linear", "Cm_L0": "linear",
               "dCm_dCL_L0": "linear", "CD_min": "drag", "LD_max": "drag", "CL_max": "stall"}


def score_wing(adapter_id: str, case: dict,
               run3d: Callable) -> tuple[list[dict], list[dict], list[dict]]:
    """Score one wing at its test Re; returns (scored, reference-only, unscored) records.

    The wing is run at the nominal Mach ``WING_MACH`` and, when the case bounds an unknown test
    Mach (``conditions.mach_bounds``), again at each bound with the Re still matched; each point
    records the predictions at the bounds (``mach_sensitivity``).
    """
    ds = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
    cond = ds["conditions"]
    re_test = cond["reynolds"]
    pred, k, re0 = wing_at_test_reynolds(adapter_id, case, re_test, WING_MACH, run3d)
    bounds = cond.get("mach_bounds")
    sens: dict[str, dict[str, float]] = {}
    if bounds:
        if not bounds["min"] <= WING_MACH <= bounds["max"]:
            raise ValueError(f"nominal Mach {WING_MACH} outside the case bounds {bounds}")
        for m in (bounds["min"], bounds["max"]):
            sens[f"{m:g}"] = wing_at_test_reynolds(adapter_id, case, re_test, m, run3d)[0]
    common = {"reynolds": re_test, "reynolds_solver": pred["reynolds_mac"],
              "reynolds_unscaled": re0, "length_scale": k, "mach_solver": pred["mach_solver"],
              "mach_test": cond.get("mach"),
              **({"mach_test_bounds": [bounds["min"], bounds["max"]]} if bounds else {})}
    scored, ref, skipped = [], [], []
    for v in ds["values"]:
        q = v["quantity"]
        if v["use"] not in bl.COMPARED_USES:
            skipped.append(unscored(case, ds, q, v["use"], v.get("use_note", ""), v["name"]))
            continue
        if q not in pred:
            skipped.append(unscored(case, ds, q, "not_applicable",
                                    f"{adapter_id} does not model {q} (inviscid: no profile drag "
                                    "or stall)" if adapter_id in INVISCID_3D else
                                    f"{adapter_id} has no {q} output", v["name"]))
            continue
        extra = dict(common, use=v["use"])
        if sens:
            extra["mach_sensitivity"] = {m: s[q] for m, s in sens.items()}
        if "_indicator" in pred:  # AVL: lattice error indicator of this derived quantity (#39)
            ind = pred["_indicator"]
            extra["num_err_indicator"] = ind[q]
            extra["lattice_converged"] = q not in _AVL_SOURCES or not (
                set(_AVL_SOURCES[q]) & set(ind["unconverged"]))
        p = point(case, ds, q, v["value"], pred[q],
                  {"re_band": re_band(re_test), "regime": WING_REGIME[q]}, v.get("uncertainty"),
                  extra)
        (scored if v["use"] == "scored" else ref).append(p)
    return scored, ref, skipped


# ---- statistics -------------------------------------------------------------------------------


def stats(points: Iterable[dict]) -> dict[str, Any]:
    """Error statistics over compared points.

    ``n`` counts finite predictions (bias/RMS/max are over these). ``n_non_finite`` counts points
    whose prediction was NaN/inf: solver failures, reported, never dropped silently. The
    "within measurement uncertainty" fraction is over the points with a *known* measurement
    uncertainty (``u_measured`` not None), a failed point counting as outside;
    ``n_meas_uncertainty_unknown`` counts the rest. With no known uncertainty the fraction is
    absent and the summary prints "indeterminate".
    """
    allp = list(points)
    pts = [p for p in allp if math.isfinite(p["error"])]
    n_bad = len(allp) - len(pts)
    known = [p for p in allp if p.get("u_measured") is not None]
    out: dict[str, Any] = {"n": len(pts), "n_non_finite": n_bad,
                           "n_meas_uncertainty_unknown": len(allp) - len(known)}
    if known:
        out["frac_within_meas_uncertainty"] = float(np.mean(
            [math.isfinite(p["error"]) and abs(p["error"]) <= p["u_measured"] for p in known]))
    if not pts:
        return out
    e = np.array([p["error"] for p in pts])
    i = int(np.argmax(np.abs(e)))
    out |= {"bias": float(e.mean()), "rms": float(np.sqrt(np.mean(e**2))),
            "max_abs": float(abs(e[i])),
            "max_at": {k: pts[i].get(k) for k in ("case", "dataset", "alpha_deg", "measured",
                                                   "predicted") if pts[i].get(k) is not None}}
    return out


def mach_sensitivity(points: list[dict]) -> dict[str, dict[str, dict[str, float]]]:
    """Per quantity and Mach bound: bias/RMS if scored there, and max |shift| from nominal."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    by_q: dict[str, list[dict]] = defaultdict(list)
    for p in points:
        if p.get("mach_sensitivity"):
            by_q[p["quantity"]].append(p)
    for q, ps in sorted(by_q.items()):
        out[q] = {}
        for m in sorted({m for p in ps for m in p["mach_sensitivity"]}, key=float):
            e = np.array([p["mach_sensitivity"][m] - p["measured"] for p in ps], float)
            d = np.array([p["mach_sensitivity"][m] - p["predicted"] for p in ps], float)
            out[q][m] = {"n": len(ps), "bias": float(e.mean()),
                         "rms": float(np.sqrt(np.mean(e**2))),
                         "max_abs_shift_from_nominal": float(np.max(np.abs(d)))}
    return out


def aggregate(points: list[dict]) -> dict[str, Any]:
    by_q: dict[str, list[dict]] = defaultdict(list)
    for p in points:
        by_q[p["quantity"]].append(p)
    out: dict[str, Any] = {}
    for q, ps in sorted(by_q.items()):
        entry: dict[str, Any] = {"all": stats(ps)}
        for dim in sorted({k for p in ps for k in p["tags"]}):
            groups: dict[str, list[dict]] = defaultdict(list)
            for p in ps:
                if dim in p["tags"]:
                    groups[p["tags"][dim]].append(p)
            entry[dim] = {k: stats(v) for k, v in sorted(groups.items())}
        out[q] = entry
    return out


# ---- driver ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument("--solvers", default="", help="comma-separated adapter ids (default: all)")
    a = ap.parse_args(argv)

    from aeroforge.solvers import default_registry, execute

    reg = default_registry()

    def run(adapter_id: str, view: Any, settings: dict) -> Any:
        return execute(reg.get(adapter_id), view, settings)

    wanted = [s for s in a.solvers.split(",") if s] or reg.ids()
    avail = {i: reg.get(i).detect() for i in reg.ids()}
    cases = [c for c in bl.load_cases() if not bl.validate_case(c)]
    run_meta = {
        "date_utc": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(), "python": sys.version.split()[0], "platform": platform.platform(),
        "solver_versions": {k: v.version for k, v in avail.items()},
        "scorer_choices": {
            "neuralfoil_n_crit_free": N_CRIT_FREE,
            "neuralfoil_model_size": "adapter default (xlarge)",
            "section_characteristics": "sweep -10..24 deg step 0.25; alpha_l0 = zero crossing; "
            "cl_alpha and dcm/dcl = least squares over [alpha_l0-2, alpha_l0+8] deg; cm_ac = cm_c/4 "
            "at cl = 0; x_ac_ahead = 100 dcm_c/4/dcl; cd_min over -10..12 deg; cl_opt = cl at "
            "cd_min; cl_max = max over the sweep; Mach 0 (VDT Mach not stated); angles with a "
            "non-finite result are missing and the characteristics come from the converged "
            "angles under the incomplete-sweep rules of docs/modules/benchmarks.md (at most 5 % "
            "missing, none consecutive; zero crossing between adjacent converged angles; at "
            "most 2 of the 40 or 41 fit-window angles missing; no missing angle within 1 deg of an "
            "extremum); a refused characteristic is a failed point",
            "value_use": "per-value 'use' in the case files: scored -> statistics (may set "
            "validated domains); reference_only -> reference_statistics (never validated "
            "domains); excluded / not_scored -> listed under 'unscored' with the reason",
            "within_uncertainty": "fraction of points with |error| <= the MEASUREMENT uncertainty "
            "(stated, stated repeatability or a labelled estimate); print resolution is never "
            "used; indeterminate where the measurement uncertainty is unknown; a non-finite "
            "prediction counts as a failure (n_non_finite) and as outside",
            "wing_conditions": f"ISA sea level at M = {WING_MACH} with every length scaled by "
            "k = Re_test / Re_sea-level(M) so that Re on the M.A.C. equals the test Re; re-run at "
            "the case's Mach bounds (TN 1270: 0.06 and 0.25, Re still matched) for the Mach "
            f"sensitivity; alpha sweep -6..22 deg step 1 (root chord); slopes over {WING_FIT} deg; "
            "9 sections with linear chord, twist and thickness; parabolic tips (outer 5 % of the "
            "semispan) replaced by the straight construction tip (geometry.interpolation of each "
            "case)",
            "avl_wings": "canonical Aircraft from the case (score.wing_aircraft): two sections "
            "(root, construction tip), linear chord/twist/camber (the AVL adapter inserts "
            "sections so that AVL's chord-weighted interpolation follows it within 0.01 deg); NACA "
            "ordinates from AeroSandbox's analytic generator at each section's printed thickness "
            f"({2 * AVL_AIRFOIL_POINTS_PER_SIDE - 1} points); AVL default lattice 12 x 24 with its "
            "lattice study; Prandtl-Glauert at the run Mach; error indicator of each derived "
            "quantity in diagnostics.avl_lattice_indicator (an indicator, not a bound)",
            "acceptance": "pre-registered tolerances (docs/modules/benchmarks.md, committed before "
            "the first AVL score): C_La 10 % of measured, alpha_L0 0.5 deg, C_m(L=0) 0.025, "
            "dC_m/dC_L 0.03; pre-registered for AVL, evaluated for asb.vlm for comparison",
            "lift_slope_diagnostic": "polar cl_alpha: measured least squares over tabulated "
            "|alpha| <= 6 deg; solver least squares over alpha -4..6 deg step 0.25 at the same "
            "Re, Mach and transition",
        },
        "skipped": [],
    }
    for sid, why in PLANNED_ADAPTERS.items():
        if sid not in reg.ids():
            run_meta["skipped"].append({"solver": sid, "reason": why})

    per_solver: dict[str, list[dict]] = defaultdict(list)
    per_solver_ref: dict[str, list[dict]] = defaultdict(list)
    per_solver_uns: dict[str, list[dict]] = defaultdict(list)
    diagnostics: dict[str, dict[str, Any]] = defaultdict(dict)
    for case in cases:
        if case["status"] != "active":
            run_meta["skipped"].append({"case": case["id"], "reason": case.get("status_note", "")})
            continue
        for sid in wanted:
            if not avail[sid].available:
                run_meta["skipped"].append({"solver": sid, "case": case["id"],
                                            "reason": f"not available: {avail[sid].reason}"})
                continue
            types = reg.manifest(sid).analysis_types
            try:
                if case["category"] == "airfoil_2d" and "airfoil_polar" in types:
                    for ds in case["measurements"]:
                        if ds["kind"] == "polar":
                            per_solver[sid] += score_polar(sid, case, ds, run)
                            diagnostics[sid].setdefault("lift_slope_vs_measured", []).append(
                                lift_slope_vs_measured(sid, case, ds, run))
                        elif ds["kind"] == "scalars":
                            sc, rf, un = score_section_scalars(sid, case, ds, run)
                            per_solver[sid] += sc
                            per_solver_ref[sid] += rf
                            per_solver_uns[sid] += un
                elif case["category"] == "wing_3d" and (sid.startswith("asb.") or sid == "avl"):
                    sc, rf, un = score_wing(sid, case, run)
                    per_solver[sid] += sc
                    per_solver_ref[sid] += rf
                    per_solver_uns[sid] += un
                elif case["category"] == "wing_3d" and "aero_coefficients" in types:
                    # a 3-D adapter the wing scorer cannot drive: recorded, not silently dropped
                    run_meta["skipped"].append({"solver": sid, "case": case["id"], "reason": (
                        "not scored: the wing scorer builds an AeroSandbox Airplane "
                        "(wing_airplane); this adapter needs the canonical aeroforge.model "
                        "Aircraft (follow-up)")})
                else:
                    continue  # adapter does not model this category: not a skip, not applicable
            except Exception as e:  # recorded, never hidden
                run_meta["skipped"].append({"solver": sid, "case": case["id"],
                                            "reason": f"error: {type(e).__name__}: {e}"})
    for sid, pts in per_solver.items():
        if any(p.get("mach_sensitivity") for p in pts):
            diagnostics[sid]["mach_sensitivity"] = mach_sensitivity(pts)
        if sid in ACCEPTANCE_SOLVERS:
            acc = acceptance([p for p in pts if "length_scale" in p])
            if acc:
                diagnostics[sid]["acceptance"] = {"status": ACCEPTANCE_SOLVERS[sid], **acc}
        ind = [p for p in pts if "num_err_indicator" in p]
        if ind:
            diagnostics[sid]["avl_lattice_indicator"] = [
                {k: p.get(k) for k in ("case", "quantity", "predicted", "num_err_indicator",
                                       "lattice_converged")} for p in ind]
    a.out.mkdir(parents=True, exist_ok=True)
    solvers = sorted(set(per_solver) | set(per_solver_ref))
    # versions of the solvers this run scored (one result file each); a registered adapter that
    # scored nothing is in ``skipped`` with its reason instead
    run_meta["solver_versions"] = {sid: avail[sid].version for sid in solvers}
    for sid in solvers:
        doc = {"solver": sid, "solver_version": avail[sid].version, "run": run_meta,
               "statistics": aggregate(per_solver[sid]),
               "reference_statistics": aggregate(per_solver_ref[sid]),
               "points": per_solver[sid], "reference_points": per_solver_ref[sid],
               "unscored": per_solver_uns[sid], "diagnostics": diagnostics.get(sid, {})}
        (a.out / f"{sid}.json").write_text(json.dumps(doc, indent=1, default=float) + "\n")
    (a.out / "run.json").write_text(json.dumps(run_meta, indent=1) + "\n")
    (a.out / "summary.md").write_text(summary_md(per_solver, run_meta, per_solver_ref,
                                                 per_solver_uns, diagnostics, cases))
    n_ref = sum(len(v) for v in per_solver_ref.values())
    print(f"scored {sum(len(v) for v in per_solver.values())} points (+{n_ref} reference-only) "
          f"for {len(solvers)} solvers; {len(run_meta['skipped'])} skips -> {a.out}")
    return 0


def _fmt(x: Any, nd: int = 4) -> str:
    return "—" if x is None or (isinstance(x, float) and not math.isfinite(x)) else f"{x:.{nd}g}"


def _within(s: dict[str, Any]) -> str:
    """Summary cell for the within-measurement-uncertainty fraction."""
    total = s.get("n", 0) + s.get("n_non_finite", 0)
    unknown = s.get("n_meas_uncertainty_unknown", 0)
    if "frac_within_meas_uncertainty" not in s:
        return "indeterminate"
    txt = _fmt(s["frac_within_meas_uncertainty"], 2)
    return txt if unknown == 0 else f"{txt} (u known for {total - unknown}/{total})"


def _incomplete_sweeps(pts: list[dict]) -> dict[tuple[str, str], tuple[list[float], dict]]:
    """(case, dataset) → (missing angles, refused characteristics) for section points whose
    sweep had angles without a converged solution (#241)."""
    out: dict[tuple[str, str], tuple[list[float], dict]] = {}
    for p in pts:
        if not p.get("missing_alpha_deg"):
            continue
        _, refused = out.setdefault((p["case"], p["dataset"]),
                                    (list(p["missing_alpha_deg"]), {}))
        if p.get("refused"):
            refused[p["quantity"]] = p["refused"]
    return out


def _stat_table(agg: dict[str, Any]) -> list[str]:
    lines = ["| quantity | regime | n | failed | bias | RMS | max abs | within u |",
             "|---|---|---|---|---|---|---|---|"]
    for q, ent in agg.items():
        rows = [("all", ent["all"])]
        for dim in ("stall", "re_band", "alpha_band", "transition", "regime"):
            rows += [(f"{dim}: {k}", v) for k, v in ent.get(dim, {}).items()]
        for lbl, s in rows:
            if s.get("n", 0) + s.get("n_non_finite", 0) == 0:
                continue
            lines.append(f"| {q} | {lbl} | {s['n']} | {s.get('n_non_finite', 0)} | "
                         f"{_fmt(s.get('bias'))} | {_fmt(s.get('rms'))} | "
                         f"{_fmt(s.get('max_abs'))} | {_within(s)} |")
    return lines


def summary_md(per_solver: dict[str, list[dict]], meta: dict,
               per_solver_ref: dict[str, list[dict]] | None = None,
               per_solver_uns: dict[str, list[dict]] | None = None,
               diagnostics: dict[str, dict[str, Any]] | None = None,
               cases: list[dict] | None = None) -> str:
    per_solver_ref = per_solver_ref or {}
    per_solver_uns = per_solver_uns or {}
    diagnostics = diagnostics or {}
    lines = ["# Benchmark scores (generated by validation/benchmarks/score.py — do not edit)", "",
             f"Run {meta['date_utc']}, git `{meta['git_sha']}`, Python {meta['python']}.", "",
             "Error = predicted − measured, in the quantity's unit (angles deg, slopes 1/deg, "
             "x_ac in % chord). `n` = compared points with a finite prediction; `failed` = points "
             "whose prediction was non-finite (solver failures; counted, not dropped). `within u` "
             "= fraction of points whose |error| is within the **measurement** uncertainty "
             "(stated, stated repeatability or a labelled estimate — never print resolution); "
             "`indeterminate` where the measurement uncertainty is unknown, and the known count "
             "is shown when only some points have one.", "",
             "Only the **scored** tables may inform validated domains. **Reference-only** tables "
             "compare values the case files mark `reference_only` (reason in each case's "
             "`use_note`); they must not set validated domains or model-form uncertainty.", ""]
    for sid in sorted(set(per_solver) | set(per_solver_ref)):
        lines += [f"## {sid} ({meta['solver_versions'].get(sid)})", "", "### Scored", ""]
        if sid == "xfoil":
            lines += ["A restart can recover a finite prediction after divergence. XFOIL can "
                      "still miss leading-edge stall and overpredict lift on the NACA 0012 "
                      "grit-80 runs. Check the `post_stall` errors separately.", ""]
        pts = per_solver.get(sid, [])
        lines += _stat_table(aggregate(pts)) if pts else ["none"]
        lines.append("")
        ref = per_solver_ref.get(sid, [])
        if ref:
            lines += ["### Reference only (not for validated domains)", ""]
            lines += [*_stat_table(aggregate(ref)), ""]
        uns = per_solver_uns.get(sid, [])
        if uns:
            groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
            for u in uns:
                groups[(u["use"], u["quantity"], u["reason"])].append(u)
            lines += ["### Not compared", "", "| use | quantity | n | reason |", "|---|---|---|---|"]
            for (use, q, why), us in sorted(groups.items()):
                lines.append(f"| {use} | {q} | {len(us)} | {why} |")
            lines.append("")
        inc = _incomplete_sweeps([*pts, *ref])
        if inc:
            lines += ["### Incomplete section sweeps", "",
                      "Angles of the section sweep without a converged solution (excluded from "
                      "the characteristics) and the characteristics refused by the rules in "
                      "docs/modules/benchmarks.md (scored as failed points).", "",
                      "| case | dataset | missing α [deg] | refused |", "|---|---|---|---|"]
            for (cid, dsid), (miss, refused) in sorted(inc.items()):
                why = "; ".join(f"{q} ({r})" for q, r in sorted(refused.items())) or "none"
                lines.append(f"| {cid} | {dsid} | {', '.join(f'{a:g}' for a in miss)} | {why} |")
            lines.append("")
        diag = diagnostics.get(sid, {})
        if diag.get("lift_slope_vs_measured"):
            lines += ["### Lift-curve slope against measured polars", "",
                      "| case | dataset | Re | transition | n | measured [1/deg] | "
                      "predicted [1/deg] | predicted/measured |", "|---|---|---|---|---|---|---|---|"]
            for d in diag["lift_slope_vs_measured"]:
                lines.append(f"| {d['case']} | {d['dataset']} | {d['reynolds']:.3g} | "
                             f"{d['transition']} | {d['n_measured']} | "
                             f"{d['cl_alpha_measured']:.4f} | {d['cl_alpha_predicted']:.4f} | "
                             f"{d['ratio']:.3f} |")
            lines.append("")
        wing_pts = [p for p in pts + ref if "length_scale" in p]
        if wing_pts:
            lines += ["### Wing flow conditions (test vs solver)", "",
                      "| case | Re test | Re solver | Re solver/test | length scale | Re unscaled "
                      "(model size) | Mach solver | Mach test |", "|---|---|---|---|---|---|---|---|"]
            seen = set()
            for p in wing_pts:
                if p["case"] in seen:
                    continue
                seen.add(p["case"])
                mt = (_fmt(p["mach_test"], 3) if p.get("mach_test") is not None else
                      "unknown" + (f", bounds {p['mach_test_bounds'][0]:g}–"
                                   f"{p['mach_test_bounds'][1]:g}"
                                   if p.get("mach_test_bounds") else ""))
                lines.append(f"| {p['case']} | {p['reynolds']:.4g} | {p['reynolds_solver']:.4g} | "
                             f"{p['reynolds_solver'] / p['reynolds']:.4f} | "
                             f"{p['length_scale']:.4f} | {p['reynolds_unscaled']:.4g} | "
                             f"{p['mach_solver']:.4g} | {mt} |")
            lines.append("")
        if diag.get("mach_sensitivity"):
            lines += ["### Mach sensitivity (test Mach unknown; Re held at the test value)", "",
                      "| quantity | Mach | bias | RMS | max \\|shift\\| from nominal |",
                      "|---|---|---|---|---|"]
            for q, ms in diag["mach_sensitivity"].items():
                for m, st in ms.items():
                    lines.append(f"| {q} | {m} | {_fmt(st['bias'])} | {_fmt(st['rms'])} | "
                                 f"{_fmt(st['max_abs_shift_from_nominal'])} |")
            lines.append("")
        if diag.get("acceptance"):
            acc = diag["acceptance"]
            lines += [f"### Acceptance tolerances ({acc['status']})", "",
                      "| quantity | tolerance | wings within | worst case (error / tol) |",
                      "|---|---|---|---|"]
            for q, ent in acc.items():
                if q == "status":
                    continue
                tl = ent["tolerance"]
                txt = (f"{100 * tl['value']:g} % of measured" if tl["kind"] == "rel"
                       else f"{tl['value']:g}")
                worst = max(ent["cases"], key=lambda r: abs(r["error"]) / r["tol"]
                            if math.isfinite(r["error"]) else math.inf)
                lines.append(f"| {q} | {txt} | {ent['n_within']}/{ent['n']} | {worst['case']} "
                             f"({_fmt(worst['error'])} / {_fmt(worst['tol'])}) |")
            lines.append("")
        if diag.get("avl_lattice_indicator"):
            lines += ["### AVL lattice error indicator (nominal Mach; an indicator, not a bound)",
                      "", "On these wings (unscaled, AVL 24 x 96 as truth) AVL's coupled "
                      "indicator under-estimates the CL_alpha error by up to 70x (true error "
                      "5.7e-4 /rad, 1.1e-4 relative, on 2.5-12-44.24; #39 round 2, "
                      "validation/reports/aero62r2-d9-eval.json): read it as a size hint, "
                      "never as an error bar.", "",
                      "| case | quantity | predicted | indicator | lattice study |",
                      "|---|---|---|---|---|"]
            for r in diag["avl_lattice_indicator"]:
                lines.append(f"| {r['case']} | {r['quantity']} | {_fmt(r['predicted'])} | "
                             f"{_fmt(r['num_err_indicator'], 3)} | "
                             f"{'converged' if r['lattice_converged'] else 'NOT converged'} |")
            lines.append("")
    if cases:
        wing_notes: dict[str, list[str]] = defaultdict(list)
        for c in cases:
            if c["category"] == "wing_3d" and c["status"] == "active":
                wing_notes[c["geometry"]["interpolation"]].append(c["id"])
        if wing_notes:
            lines += ["## Wing modelling assumptions (not stated in the source)", ""]
            for txt, ids in wing_notes.items():
                lines.append(f"- {len(ids)} wing case(s): {txt}")
            lines += ["- Reynolds number: each wing is run at its tested Reynolds number on the "
                      "M.A.C. by scaling the geometry (coefficients are scale-invariant).",
                      f"- Mach number: the test Mach is unknown (TN 1270 Fig. 3 is a plot, bounds "
                      f"0.06–0.25 on p.5); nominal M = {WING_MACH}, sensitivity at both bounds "
                      "above.", ""]
    lines += ["## Skipped", ""]
    lines += [
        "- " + " / ".join(f"`{s[k]}`" for k in ("solver", "case") if k in s) + f": {s['reason']}"
        for s in meta["skipped"]
    ] or ["- none"]
    lines += ["", "## Scorer choices", ""]
    lines += [f"- **{k}**: {v}" for k, v in meta["scorer_choices"].items()]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
