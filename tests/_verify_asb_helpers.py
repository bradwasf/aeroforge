"""Shared helpers for the AeroSandbox / NeuralFoil benchmark checks (tests/verify_asb_*.py).

Reference data are the transcribed public cases in validation/benchmarks/cases (NACA TN 1270
wings, NASA TM-4074 NACA 0012 polars) and XFOIL 6.99 (built by scripts/build_xfoil.sh). The
benchmark scorer (validation/benchmarks/score.py) is used only for what it shares with every
other adapter: the case geometry (``wing_airplane``), the Reynolds-number scaling and the 2-D
polar runner, so that these checks use the same conditions as the committed scores. Expected
values come from the cases and from XFOIL, never from the adapters under test.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"


def load_score():
    """validation/benchmarks/score.py as a module (it is a script, not a package)."""
    name = "aeroforge_validation_score_asb"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, BENCH / "score.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    sys.path.insert(0, str(BENCH))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(BENCH))
    return mod


# ---- NACA TN 1270 wings -----------------------------------------------------------------------

#: Acceptance tolerances written for AVL before its first score (docs/modules/benchmarks.md,
#: "AVL scoring and acceptance tolerances"): CL_α relative to the measured value, others absolute.
TN1270_TOL = {"CL_alpha": ("rel", 0.10), "alpha_L0": ("abs", 0.5), "Cm_L0": ("abs", 0.025),
              "dCm_dCL_L0": ("abs", 0.03)}
#: Fit window of the scorer [deg]; the lattice runs use only this window (VLM is linear in α).
FIT_ALPHAS = np.arange(-4.0, 6.0 + 1e-9, 1.0)
WING_MACH = 0.15


def tn1270_cases() -> list[dict]:
    score = load_score()
    return [c for c in score.bl.load_cases()
            if c["id"].startswith("neely1947.") and c["status"] == "active"]


def tn1270_measured(case: dict) -> dict[str, float]:
    """Scored TN 1270 values of a case, by quantity (as stored: deg, 1/deg)."""
    ds = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
    return {v["quantity"]: float(v["value"]) for v in ds["values"] if v["use"] == "scored"}


def tn1270_reynolds(case: dict) -> float:
    ds = next(d for d in case["measurements"] if d["conditions"].get("reynolds"))
    return float(ds["conditions"]["reynolds"])


def wing_run(adapter_id: str, case: dict, alphas_deg: np.ndarray,
             options: dict[str, Any] | None = None, *, canonical: bool = False) -> Any:
    """Run an AeroSandbox wing adapter on a TN 1270 case at its test Re and M 0.15.

    The geometry is scaled by k = Re_test / Re_sea-level(M) exactly as the scorer does, so that the
    Reynolds number on the M.A.C. equals the test value at the nominal Mach number.
    ``canonical=False``: the scorer's AeroSandbox wing (``wing_airplane``: 9 sections, twist
    linear in span). ``canonical=True``: the canonical two-section aircraft the scorer gives AVL
    (``wing_aircraft``: root and tip, the section between them a ruled surface with straight
    leading and trailing edges), through the adapter's canonical-model path.
    """
    from aeroforge.solvers import default_registry, execute
    from aeroforge.solvers.aero._asb import FlightCondition

    score = load_score()
    k = tn1270_reynolds(case) / score.sea_level_reynolds(case, WING_MACH)
    big = score.scaled_wing_case(case, k)
    v = FlightCondition.from_mach(WING_MACH).velocity
    settings: dict[str, Any] = {"conditions": [{"velocity": v, "alpha": math.radians(a)}
                                               for a in alphas_deg]}
    if options:
        settings["options"] = dict(options)
    mref = big["geometry"]["reference"]["moment_ref_m"]
    view = ({"aircraft": score.wing_aircraft(big), "moment_ref_struct": mref} if canonical else
            {"airplane": score.wing_airplane(big), "moment_ref_struct": mref})
    return execute(default_registry().get(adapter_id), view, settings)


def wing_quantities(alphas_deg: np.ndarray, CL: np.ndarray, Cm: np.ndarray,
                    CD: np.ndarray | None = None) -> dict[str, float]:
    """TN 1270 comparison quantities, written from the definitions in docs/modules/benchmarks.md:
    CL_α and dC_m/dC_L least squares over −4…6°, α_L0 the upward zero crossing of CL, C_m(L=0)
    linear interpolation at α_L0; viscous only: CD_min, CL_max, (L/D)max over the sweep."""
    a = np.asarray(alphas_deg, float)
    CL, Cm = np.asarray(CL, float), np.asarray(Cm, float)
    win = (a >= -4.0 - 1e-9) & (a <= 6.0 + 1e-9)
    slope = float(np.polyfit(a[win], CL[win], 1)[0])
    a0 = float("nan")
    for i in range(a.size - 1):
        if CL[i] <= 0.0 < CL[i + 1] or CL[i] < 0.0 <= CL[i + 1]:
            a0 = float(a[i] - CL[i] * (a[i + 1] - a[i]) / (CL[i + 1] - CL[i]))
            break
    out = {"CL_alpha": slope, "alpha_L0": a0,
           "Cm_L0": float(np.interp(a0, a, Cm)) if math.isfinite(a0) else float("nan"),
           "dCm_dCL_L0": float(np.polyfit(CL[win], Cm[win], 1)[0])}
    if CD is not None:
        CD = np.asarray(CD, float)
        out |= {"CD_min": float(CD.min()), "CL_max": float(CL.max()),
                "LD_max": float(np.max(np.where(CD > 0, CL / CD, -np.inf)))}
    return out


def within(quantity: str, predicted: float, measured: float) -> tuple[bool, float, float]:
    """(within tolerance, error, tolerance) under :data:`TN1270_TOL`."""
    kind, tol = TN1270_TOL[quantity]
    t = tol * abs(measured) if kind == "rel" else tol
    err = predicted - measured
    return bool(math.isfinite(err) and abs(err) <= t), err, t


# ---- NeuralFoil vs XFOIL ----------------------------------------------------------------------

#: Extended grid (disjoint from tests/test_cross_xfoil_neuralfoil.py's 0012/2412/4412/23012 at
#: 1e6/3e6/6e6), fixed before the first run.
EXT_AIRFOILS = ("0006", "0018", "2415", "4418", "6409", "23015")
EXT_REYNOLDS = (2e5, 5e5, 1e6, 6e6)

#: NeuralFoil 0.3.3 published test-set MAE vs XFoil (model xlarge): cl, cm, ln cd.
NF_MAE = {"cl": 0.013, "cm_c4": 0.002, "cd": 0.024}


def ladson_cases() -> list[dict]:
    score = load_score()
    return [c for c in score.bl.load_cases() if c["id"].startswith("ladson1988.")
            and c["status"] == "active"]


def polar_points(adapter_id: str, case: dict) -> list[dict]:
    """Scored polar points of every Ladson dataset of ``case``, run through the scorer's
    ``score_polar`` (tabulated α, Re, M; N 9 free / trip location fixed)."""
    from aeroforge.solvers import default_registry, execute

    score = load_score()
    reg = default_registry()

    def run(sid: str, view: Any, settings: dict) -> Any:
        return execute(reg.get(sid), view, settings)

    pts: list[dict] = []
    for ds in case["measurements"]:
        if ds["kind"] == "polar":
            pts += score.score_polar(adapter_id, case, ds, run)
    return pts


def paired_rms(nf: list[dict], xf: list[dict], quantity: str) -> dict[str, float]:
    """RMS errors vs measured of NeuralFoil and XFOIL, and RMS(NF − XFOIL), over the pre-stall
    points where both predictions are finite. cd in ln(pred/meas)."""
    key = lambda p: (p["dataset"], p["alpha_deg"], p["quantity"])  # noqa: E731
    xmap = {key(p): p for p in xf if p["quantity"] == quantity}
    en, ex, d = [], [], []
    for p in nf:
        if p["quantity"] != quantity or p["tags"]["stall"] != "pre_stall":
            continue
        q = xmap.get(key(p))
        if q is None or not (math.isfinite(p["predicted"]) and math.isfinite(q["predicted"])):
            continue
        if quantity == "cd":
            en.append(math.log(p["predicted"] / p["measured"]))
            ex.append(math.log(q["predicted"] / q["measured"]))
            d.append(math.log(p["predicted"] / q["predicted"]))
        else:
            en.append(p["predicted"] - p["measured"])
            ex.append(q["predicted"] - q["measured"])
            d.append(p["predicted"] - q["predicted"])
    rms = lambda e: float(np.sqrt(np.mean(np.square(e)))) if e else float("nan")  # noqa: E731
    return {"n": len(en), "rms_nf": rms(en), "rms_xfoil": rms(ex), "rms_nf_minus_xfoil": rms(d),
            "n_nf_pre_stall": sum(1 for p in nf if p["quantity"] == quantity
                                  and p["tags"]["stall"] == "pre_stall")}


def all_points_rms(nf: list[dict], xf: list[dict], quantity: str) -> dict[str, float]:
    """NeuralFoil's RMS error vs measured over every pre-stall point where NeuralFoil is finite
    (it needs no XFOIL convergence), and XFOIL's over its own converged pre-stall points.
    cd in ln(pred/meas)."""

    def errs(pts: list[dict]) -> list[float]:
        out = []
        for p in pts:
            if (p["quantity"] != quantity or p["tags"]["stall"] != "pre_stall"
                    or not math.isfinite(p["predicted"])):
                continue
            out.append(math.log(p["predicted"] / p["measured"]) if quantity == "cd"
                       else p["predicted"] - p["measured"])
        return out

    en, ex = errs(nf), errs(xf)
    rms = lambda e: float(np.sqrt(np.mean(np.square(e)))) if e else float("nan")  # noqa: E731
    return {"n_nf": len(en), "n_xfoil": len(ex), "rms_nf_all": rms(en), "rms_xfoil": rms(ex),
            "n_nf_pre_stall": sum(1 for p in nf if p["quantity"] == quantity
                                  and p["tags"]["stall"] == "pre_stall")}
