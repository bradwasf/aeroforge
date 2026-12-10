"""Score AeroForge solver adapters against the experimental benchmark cases.

For every active case and every registered adapter that can represent it, run the adapter at the
case conditions, compare with the transcribed measurements, and write per-solver error statistics
(bias = mean(pred − meas), RMS, max |error|) overall and by regime (Reynolds band, angle-of-attack
band, pre/post stall) to ``validation/benchmarks/results/<solver>.json`` plus ``summary.md``.

Solvers that are not installed, not registered on this branch, or cannot represent a case are
skipped with a recorded reason — never substituted. Scorer modelling choices that the sources do
not fix (transition model, Mach for unspecified tests, wing twist/thickness interpolation) are
written into the results next to the numbers they affect. Method: docs/modules/benchmarks.md.

Usage::

    uv run --extra aero python validation/benchmarks/score.py [--out DIR] [--solvers a,b]
"""

from __future__ import annotations

import argparse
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

#: Adapters expected later on other branches; listed so the skip is explicit in the results.
PLANNED_ADAPTERS = {
    "avl": "adapter not on this branch (arrives on feat/avl-xfoil)",
    "xfoil": "adapter not on this branch (arrives on feat/avl-xfoil)",
}

#: NeuralFoil free-transition amplification factor. The sources do not give a turbulence-based
#: N; 9 is the conventional e^N value for a low-turbulence tunnel and NeuralFoil's default.
N_CRIT_FREE = 9.0
#: Mach used for the 3-D wing tests, whose per-wing Mach is only plotted (TN 1270 Fig. 3,
#: range 0.06-0.25 stated on p.5). Prandtl-Glauert sensitivity over that range is < 3.2 %.
WING_MACH = 0.15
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


def point(case: dict, ds: dict, quantity: str, measured: float, predicted: float,
          tags: dict[str, str], u_meas: float | None, extra: dict | None = None) -> dict:
    err = predicted - measured if math.isfinite(predicted) else float("nan")
    return {"case": case["id"], "dataset": ds["id"], "quantity": quantity,
            "measured": measured, "predicted": predicted, "error": err,
            "u_measured": u_meas, "tags": tags, **(extra or {})}


# ---- 2-D airfoil: polar tables (NeuralFoil) ---------------------------------------------------


def score_polar(adapter_id: str, case: dict, ds: dict, run: Callable) -> list[dict]:
    cols = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
    unc = {c["quantity"]: c.get("uncertainty", {}).get("value") for c in ds["columns"]}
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
                              "analysis_confidence": float(out["analysis_confidence"][i])}))
    return pts


# ---- 2-D airfoil: summary characteristics (NeuralFoil) ----------------------------------------


def section_characteristics(adapter_id: str, view: dict, re: float, mach: float,
                            run: Callable) -> dict[str, float]:
    """Derived section characteristics from one α sweep (definitions in docs/modules/benchmarks.md)."""
    a = SECTION_ALPHAS
    o = run(adapter_id, view, {"alpha": np.radians(a), "reynolds": re, "mach": mach,
                               "n_crit": N_CRIT_FREE})
    cl, cd, cm = np.asarray(o["cl"]), np.asarray(o["cd"]), np.asarray(o["cm"])
    a0 = zero_crossing(a, cl)
    win = (a >= a0 - 2.0) & (a <= a0 + 8.0)
    slope, _ = linear_fit(a[win], cl[win])
    dcm_dcl, _ = linear_fit(cl[win], cm[win])
    low = (a >= -10.0) & (a <= 12.0)
    i_min = int(np.argmin(np.where(low, cd, np.inf)))
    return {"alpha_l0": a0, "cl_alpha": slope, "cl_max": float(cl.max()),
            "cd_min": float(cd[i_min]), "cl_opt": float(cl[i_min]),
            "cm_ac": interp_at(a0, a, cm), "x_ac_ahead": 100.0 * dcm_dcl}


def score_section_scalars(adapter_id: str, case: dict, ds: dict, run: Callable) -> list[dict]:
    view, _ = airfoil_spec(case["geometry"]["definition"]["naca"])
    re = ds["conditions"]["reynolds"]
    pred = section_characteristics(adapter_id, view, re, 0.0, run)
    regime = {"alpha_l0": "linear", "cl_alpha": "linear", "cm_ac": "linear", "x_ac_ahead": "linear",
              "cd_min": "drag", "cl_opt": "drag", "cl_max": "stall"}
    pts = []
    for v in ds["values"]:
        q = v["quantity"]
        if q not in pred or v.get("annotation") == "fn3":
            continue  # y_ac not scored; footnote-3 values come from another report
        pts.append(point(case, ds, q, v["value"], pred[q],
                         {"re_band": re_band(re), "regime": regime[q]},
                         v.get("uncertainty", {}).get("value"), {"reynolds": re}))
    return pts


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


def wing_characteristics(adapter_id: str, case: dict, run3d: Callable) -> dict[str, float]:
    from aeroforge.solvers.aero._asb import FlightCondition

    ap = wing_airplane(case)
    base = FlightCondition.from_mach(WING_MACH)
    conds = [{"velocity": base.velocity, "alpha": math.radians(a)} for a in WING_ALPHAS]
    o = run3d(adapter_id, {"airplane": ap, "moment_ref_struct": case["geometry"]["reference"]
                           ["moment_ref_m"]}, {"conditions": conds})
    a = WING_ALPHAS
    CL, CD, Cm = (np.asarray(o[k], float) for k in ("CL", "CD", "Cm"))
    win = (a >= WING_FIT[0]) & (a <= WING_FIT[1])
    slope, _ = linear_fit(a[win], CL[win])
    a0 = zero_crossing(a, CL)
    dcm, _ = linear_fit(CL[win], Cm[win])
    res = {"CL_alpha": slope, "alpha_L0": a0, "Cm_L0": interp_at(a0, a, Cm), "dCm_dCL_L0": dcm,
           "reynolds_mac": base.velocity * case["geometry"]["reference"]["chord_m"]
           / _nu_sea_level()}
    if adapter_id != "asb.vlm":  # VLM drag is inviscid induced drag only; no stall
        res |= {"CD_min": float(CD.min()), "CL_max": float(CL.max()),
                "LD_max": float(np.max(np.where(CD > 0, CL / CD, -np.inf)))}
    return res


def _nu_sea_level() -> float:
    from aeroforge.solvers.aero._asb import atmosphere

    atm = atmosphere(0.0, 0.0)
    return float(atm.dynamic_viscosity() / atm.density())


def score_wing(adapter_id: str, case: dict, run3d: Callable) -> list[dict]:
    pred = wing_characteristics(adapter_id, case, run3d)
    ds = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
    regime = {"CL_alpha": "linear", "alpha_L0": "linear", "Cm_L0": "linear",
              "dCm_dCL_L0": "linear", "CD_min": "drag", "LD_max": "drag", "CL_max": "stall"}
    pts = []
    for v in ds["values"]:
        q = v["quantity"]
        if q not in pred:
            continue
        pts.append(point(case, ds, q, v["value"], pred[q],
                         {"re_band": re_band(ds["conditions"]["reynolds"]), "regime": regime[q]},
                         v.get("uncertainty", {}).get("value"),
                         {"reynolds": ds["conditions"]["reynolds"],
                          "reynolds_solver": pred["reynolds_mac"]}))
    return pts


# ---- statistics -------------------------------------------------------------------------------


def stats(points: Iterable[dict]) -> dict[str, Any]:
    pts = [p for p in points if math.isfinite(p["error"])]
    if not pts:
        return {"n": 0}
    e = np.array([p["error"] for p in pts])
    i = int(np.argmax(np.abs(e)))
    within = [abs(p["error"]) <= p["u_measured"] for p in pts if p.get("u_measured")]
    out = {"n": len(pts), "bias": float(e.mean()), "rms": float(np.sqrt(np.mean(e**2))),
           "max_abs": float(abs(e[i])),
           "max_at": {k: pts[i].get(k) for k in ("case", "dataset", "alpha_deg", "measured",
                                                  "predicted") if pts[i].get(k) is not None}}
    if within:
        out["frac_within_meas_uncertainty"] = float(np.mean(within))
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


# ---- driver -----------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument("--solvers", default="", help="comma-separated adapter ids (default: all)")
    a = ap.parse_args(argv)

    from aeroforge.solvers import default_registry, execute

    reg = default_registry()
    cache: dict[str, Any] = {}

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
            "cd_min; cl_max = max over the sweep; Mach 0 (VDT Mach not stated)",
            "wing_conditions": f"ISA sea level, M = {WING_MACH}; alpha sweep -6..22 deg step 1 "
            f"(root chord); slopes over {WING_FIT} deg; 9 sections with linear chord, twist and "
            "thickness (geometry.interpolation of each case)",
        },
        "skipped": [],
    }
    for sid, why in PLANNED_ADAPTERS.items():
        if sid not in reg.ids():
            run_meta["skipped"].append({"solver": sid, "reason": why})

    per_solver: dict[str, list[dict]] = defaultdict(list)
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
                        elif ds["kind"] == "scalars":
                            per_solver[sid] += score_section_scalars(sid, case, ds, run)
                elif case["category"] == "wing_3d" and sid.startswith("asb."):
                    per_solver[sid] += score_wing(sid, case, run)
                else:
                    continue  # adapter does not model this category: not a skip, not applicable
            except Exception as e:  # recorded, never hidden
                run_meta["skipped"].append({"solver": sid, "case": case["id"],
                                            "reason": f"error: {type(e).__name__}: {e}"})
    del cache
    a.out.mkdir(parents=True, exist_ok=True)
    for sid, pts in sorted(per_solver.items()):
        doc = {"solver": sid, "solver_version": avail[sid].version, "run": run_meta,
               "statistics": aggregate(pts), "points": pts}
        (a.out / f"{sid}.json").write_text(json.dumps(doc, indent=1, default=float) + "\n")
    (a.out / "run.json").write_text(json.dumps(run_meta, indent=1) + "\n")
    (a.out / "summary.md").write_text(summary_md(per_solver, run_meta))
    print(f"scored {sum(len(v) for v in per_solver.values())} points for "
          f"{len(per_solver)} solvers; {len(run_meta['skipped'])} skips -> {a.out}")
    return 0


def _fmt(x: Any, nd: int = 4) -> str:
    return "—" if x is None or (isinstance(x, float) and not math.isfinite(x)) else f"{x:.{nd}g}"


def summary_md(per_solver: dict[str, list[dict]], meta: dict) -> str:
    lines = ["# Benchmark scores (generated by validation/benchmarks/score.py — do not edit)", "",
             f"Run {meta['date_utc']}, git `{meta['git_sha']}`, Python {meta['python']}.", "",
             "Error = predicted − measured, in the quantity's unit (angles deg, slopes 1/deg, "
             "x_ac in % chord). `n` = compared points; `within u` = fraction of points whose "
             "|error| is within the stated/print-resolution measurement half-width.", ""]
    for sid, pts in sorted(per_solver.items()):
        agg = aggregate(pts)
        lines += [f"## {sid} ({meta['solver_versions'].get(sid)})", "",
                  "| quantity | regime | n | bias | RMS | max abs | within u |",
                  "|---|---|---|---|---|---|---|"]
        for q, ent in agg.items():
            rows = [("all", ent["all"])]
            for dim in ("stall", "re_band", "alpha_band", "transition", "regime"):
                rows += [(f"{dim}: {k}", v) for k, v in ent.get(dim, {}).items()]
            for lbl, s in rows:
                if s.get("n", 0) == 0:
                    continue
                lines.append(f"| {q} | {lbl} | {s['n']} | {_fmt(s['bias'])} | {_fmt(s['rms'])} | "
                             f"{_fmt(s['max_abs'])} | {_fmt(s.get('frac_within_meas_uncertainty'), 2)} |")
        lines.append("")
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
