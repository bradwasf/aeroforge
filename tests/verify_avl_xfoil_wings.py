"""AVL adapter against wind-tunnel data for isolated finite wings.

A1. NACA TN 1270 (Neely, Bollech, Westrick, Graham, 1947): seven unswept tapered NACA 44-series
    wings, AR 8–12, taper 2.5 and 3.5, Langley 19-ft pressure tunnel, Table II (smooth leading
    edge), as transcribed in ``validation/benchmarks/cases/neely1947.wing-*.json``.
A2. NACA RM A51G31 (Kolbe, Boltz, 1951): 45° swept wing, AR 3, taper 0.5, NACA 64A010 normal to
    the 45° line, Ames 12-ft pressure tunnel, R = 4 000 000, M = 0.25; Fig. 5 digitised
    (``validation/reference/kolbe_boltz_rma51g31.json``, provenance and digitisation error there).

The oracle is the measurement only. The wings are built here from the printed planforms (my own
analytic NACA 4-digit camber line; AVL uses the camber slope only), independently of the
benchmark scorer. Tolerances, fixed before the first run:

- C_Lα [1/deg] within 10 % of measured; α_L0 within 0.5° (A1); C_m(L=0) within 0.025 (A1);
  dC_m/dC_L within 0.03 (a 3 % c̄ shift of the aerodynamic centre) — the bases are in
  docs/modules/benchmarks.md ("Acceptance tolerances (AVL against TN 1270)").
- A2 C_L at α = 0 within 0.02 (symmetric section).

Lattice: A1 16 × 48 per semispan (cosine both ways), A2 20 × 40; each metric is also computed on a
1.5× finer lattice and must change by less than 1 % of its tolerance, so discretisation does not
enter the comparison. Results outside a tolerance are strict xfails with the measured value.
"""

from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import BENCHMARKED, MODEL_FORM, AvlAdapter, benchmark_point

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "validation" / "benchmarks" / "cases"
SWEPT = ROOT / "validation" / "reference" / "kolbe_boltz_rma51g31.json"
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
pytestmark = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                                "scripts/build_avl.sh (installs .tools/bin/avl)")

TN1270 = sorted(p.stem for p in CASES.glob("neely1947.wing-*.json"))
TOL = {"CL_alpha": 0.10, "alpha_L0": 0.5, "Cm_L0": 0.025, "dCm_dCL_L0": 0.03, "CL_0": 0.02}
ALPHA = (-4.0, -2.0, 0.0, 2.0, 4.0, 6.0)
MACH_A1 = 0.15
LATTICE_A1, LATTICE_A1_FINE = (16, 48), (24, 72)
LATTICE_A2, LATTICE_A2_FINE = (20, 40), (30, 60)
IN = 0.0254
#: A2 fit window in C_L (no leading-edge separation below C_L ≈ 0.3, RM A51G31 summary p. 1).
WINDOW_A2 = (-0.1, 0.3)

# Metrics outside the pre-registered tolerance: (case, quantity) -> measured result (filled
# after the first run; tolerances are never changed). Empty since the AVL translation inserts
# sections so that AVL's spanwise interpolation follows the model's linear twist (#176): the
# one entry, 2.5-8-44.24 alpha_L0 (AVL −3.825° vs measured −3.2°, error −0.625°), now measures
# −3.431° (error −0.231°). That rests on the cases' assumption that the twist is linear in span
# (TN 1270 does not state the twist law); for a ruled wing AVL's own interpolation applies and
# the error stays −0.625° (aeroforge.solvers.aero.avl.MODEL_FORM notes both readings).
OUTSIDE: dict[tuple[str, str], str] = {}


def naca4_coordinates(designation: str, n: int = 81) -> list[list[float]]:
    """NACA 4-digit ordinates (Abbott & von Doenhoff construction), cosine spacing, Selig order;
    trailing edge closed. Only the camber line matters to AVL."""
    m, p, t = int(designation[0]) / 100, int(designation[1]) / 10, float(designation[2:]) / 100
    x = 0.5 * (1 - np.cos(np.linspace(0.0, math.pi, n)))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3
                  - 0.1036 * x**4)
    if m == 0:
        yc = dy = np.zeros_like(x)
    else:
        yc = np.where(x < p, m / p**2 * (2 * p * x - x**2),
                      m / (1 - p)**2 * (1 - 2 * p + 2 * p * x - x**2))
        dy = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p)**2 * (p - x))
    th = np.arctan(dy)
    up = np.c_[x - yt * np.sin(th), yc + yt * np.cos(th)]
    lo = np.c_[x + yt * np.sin(th), yc - yt * np.cos(th)]
    xy = np.vstack([up[::-1], lo[1:]])
    return [[float(a), float(b)] for a, b in xy]


def wing(name: str, sections: list[dict], ref: dict) -> object:
    secs, afs = [], {}
    for i, s in enumerate(sections):
        afs[f"s{i}"] = {"coordinates": naca4_coordinates(s["naca"])}
        secs.append({"leading_edge": [s["x_le"], s["y"], 0.0], "chord": s["chord"],
                     "twist": math.radians(s["twist_deg"]), "airfoil": f"s{i}"})
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": name, "data_status": "public_reference", "vehicle_class": "fixed_wing"},
        "geometry": {"wings": {"wing": {"role": "main_wing", "symmetric": True,
                                        "sections": secs}},
                     "reference": ref},
        "airfoils": afs})


def fit(alpha_deg: np.ndarray, cl: np.ndarray, cm: np.ndarray) -> dict[str, float]:
    slope, icpt = np.polyfit(alpha_deg, cl, 1)
    dcm, cm0 = np.polyfit(cl, cm, 1)
    return {"CL_alpha": float(slope), "alpha_L0": float(-icpt / slope), "Cm_L0": float(cm0),
            "dCm_dCL_L0": float(dcm), "CL_0": float(np.interp(0.0, alpha_deg, cl))}


def run(aircraft: object, mach: float, lattice: tuple[int, int],
        alpha: tuple[float, ...] = ALPHA) -> dict[str, float]:
    o = execute(ADAPTER, aircraft, {
        "conditions": [FlightCondition(velocity=50.0, alpha=math.radians(a)) for a in alpha],
        "mach": mach, "derivatives": False, "strips": False, "hinge_moments": False,
        "convergence": False,
        "options": {"nchord": lattice[0], "nspan": lattice[1], "cspace": 1.0, "sspace": 1.0}})
    return fit(np.array(alpha), np.asarray(o["CL"], float), np.asarray(o["Cm"], float))


# ---- A1: TN 1270 ----------------------------------------------------------------------------
def tn1270(case_id: str) -> tuple[object, dict[str, float]]:
    c = json.loads((CASES / f"{case_id}.json").read_text())
    g = c["geometry"]
    ap = g["as_printed"]
    secs = [{"x_le": s["x_le_m"], "y": s["y_m"], "chord": s["chord_m"],
             "twist_deg": s["twist_deg"], "naca": s["airfoil"]["naca"]} for s in g["sections"]]
    assert secs[0]["naca"] == ap["root_section"] and secs[-1]["naca"] == ap["tip_section"]
    r = g["reference"]
    ref = {"area": r["area_m2"], "span": r["span_m"], "chord": r["chord_m"],
           "moment_reference": r["moment_ref_m"]}
    meas = {v["quantity"]: v["value"] for v in c["measurements"][1]["values"]}
    return wing(case_id, secs, ref), meas


@cache
def a1(case_id: str) -> dict:
    ac, meas = tn1270(case_id)
    pred = run(ac, MACH_A1, LATTICE_A1)
    fine = run(ac, MACH_A1, LATTICE_A1_FINE)
    mach = {m: run(ac, m, LATTICE_A1) for m in (0.06, 0.25)}
    return {"measured": meas, "predicted": pred, "fine": fine, "mach_bounds": mach}


def _err(q: str, pred: float, meas: float) -> float:
    return (pred / meas - 1.0) if q == "CL_alpha" else (pred - meas)


def _check(key: tuple[str, str], ok: bool, detail: str) -> None:
    if key in OUTSIDE:
        assert not ok, f"{key} now within tolerance ({detail})"
        pytest.xfail(f"{key[0]} {key[1]} outside the pre-registered tolerance: {OUTSIDE[key]}")
    assert ok, detail


@pytest.mark.parametrize("case_id", TN1270)
@pytest.mark.parametrize("q", ["CL_alpha", "alpha_L0", "Cm_L0", "dCm_dCL_L0"])
def test_a1_tn1270(case_id, q):
    r = a1(case_id)
    p, f, m = r["predicted"][q], r["fine"][q], r["measured"][q]
    # discretisation: the 1.5x finer lattice moves the metric by < 1 % of the tolerance
    d = abs(_err(q, f, m) - _err(q, p, m))
    assert d < 0.01 * TOL[q], f"lattice not converged for {q}: change {d:.3g}"
    e = _err(q, p, m)
    _check((case_id, q), abs(e) <= TOL[q],
           f"{q}: AVL {p:.5g} vs measured {m:.5g} (error {e:+.4g}, tol {TOL[q]:g})")


# ---- A2: RM A51G31 ----------------------------------------------------------------------------
def swept() -> tuple[object, dict]:
    d = json.loads(SWEPT.read_text())
    g = d["geometry_in"]
    tle = math.tan(math.radians(g["le_sweep_deg"]))
    b2, cr, ct = g["semispan"] * IN, g["root_chord"] * IN, g["tip_chord"] * IN
    secs = [{"x_le": 0.0, "y": 0.0, "chord": cr, "twist_deg": 0.0, "naca": "0010"},
            {"x_le": b2 * tle, "y": b2, "chord": ct, "twist_deg": 0.0, "naca": "0010"}]
    cbar = g["mac_ft"] * 12 * IN
    y_mac = g["mac_station"] * IN
    ref = {"area": 2 * g["area_semispan_ft2"] * (12 * IN) ** 2, "span": 2 * b2, "chord": cbar,
           "moment_reference": [y_mac * tle + 0.25 * cbar, 0.0, 0.0]}
    return wing("rm-a51g31", secs, ref), d


@cache
def a2() -> dict:
    ac, d = swept()
    pts = d["data"]
    lo, hi = WINDOW_A2
    cla = [p for p in pts["cl_alpha"] if lo <= p["CL"] <= hi]
    a = np.array([p["alpha_deg"] for p in cla])
    cl = np.array([p["CL"] for p in cla])
    cmcl = np.array([[p["CL"], p["Cm"]] for p in pts["cm_cl"] if lo <= p["CL"] <= hi])
    meas = {"CL_alpha": float(np.polyfit(a, cl, 1)[0]),
            "dCm_dCL_L0": float(np.polyfit(cmcl[:, 0], cmcl[:, 1], 1)[0]),
            "CL_0": float(np.polyval(np.polyfit(a, cl, 1), 0.0))}
    alpha = (-2.0, 0.0, 2.0, 4.0, 6.0)
    pred = run(ac, 0.25, LATTICE_A2, alpha)
    fine = run(ac, 0.25, LATTICE_A2_FINE, alpha)
    return {"measured": meas, "predicted": pred, "fine": fine, "n_points": [len(a), len(cmcl)]}


@pytest.mark.parametrize("q", ["CL_alpha", "dCm_dCL_L0", "CL_0"])
def test_a2_swept_wing(q):
    r = a2()
    p, f, m = r["predicted"][q], r["fine"][q], r["measured"][q]
    if q == "CL_0":
        assert abs(p) <= TOL[q] and abs(m) <= TOL[q], f"CL(0): AVL {p:.4f}, measured {m:.4f}"
        return
    d = abs(_err(q, f, m) - _err(q, p, m))
    assert d < 0.01 * TOL[q], f"lattice not converged for {q}: change {d:.3g}"
    e = _err(q, p, m)
    _check(("rm-a51g31", q), abs(e) <= TOL[q],
           f"{q}: AVL {p:.5g} vs measured {m:.5g} (error {e:+.4g}, tol {TOL[q]:g})")


def test_swept_planform_matches_the_printed_figures():
    # Fig. 1: S(semispan) 10.083 ft², c̄ 2.688 ft, TE sweep 34.50°, 45° line at 12.29 in.
    _, d = swept()
    g = d["geometry_in"]
    s = (g["root_chord"] + g["tip_chord"]) / 2 * g["semispan"] / 144
    assert s == pytest.approx(g["area_semispan_ft2"], rel=1e-3)
    lam = g["tip_chord"] / g["root_chord"]
    mac = 2 / 3 * g["root_chord"] * (1 + lam + lam**2) / (1 + lam) / 12
    assert mac == pytest.approx(g["mac_ft"], rel=1e-3)
    x_tip_te = g["semispan"] * math.tan(math.radians(g["le_sweep_deg"])) + g["tip_chord"]
    te = math.degrees(math.atan((x_tip_te - g["root_chord"]) / g["semispan"]))
    assert te == pytest.approx(34.50, abs=0.1)


# ---- the manifest's model-form uncertainty (#184) ------------------------------------------
_METRIC = {"CL_alpha": "CL_alpha", "dCm_dCL_L0": "dCm_dCL", "alpha_L0": "alpha_L0_deg",
           "Cm_L0": "Cm_L0"}


@pytest.mark.parametrize("case_id", [*TN1270, "rm-a51g31"])
def test_manifest_model_form_covers_the_measured_errors(case_id):
    """Each wing, at its test Reynolds number, lies inside a regime of ``MODEL_FORM`` whose
    envelopes contain its measured errors on the comparison lattice and on AVL's default
    12 × 24, and the AVL result there carries no model-form flag on C_Lα and the neutral
    point."""
    from aeroforge.solvers.aero._asb import atmosphere

    if case_id == "rm-a51g31":
        ac, _ = swept()
        r, mach, alpha, re_ = a2(), 0.25, (-2.0, 0.0, 2.0, 4.0, 6.0), 4.0e6
    else:
        ac, meas = tn1270(case_id)
        r, mach, alpha, re_ = a1(case_id), MACH_A1, ALPHA, meas["reynolds_millions"] * 1e6
    at = atmosphere(0.0)
    v = re_ * float(at.dynamic_viscosity()) / (float(at.density()) * ac.geometry.reference.chord)
    conds = [FlightCondition(velocity=v, alpha=math.radians(a)) for a in alpha]
    point, why = benchmark_point(ADAPTER.translate(ac, {"conditions": conds, "mach": mach}))
    assert point is not None, why
    inside = [m for m in MODEL_FORM
              if all(m.applies({k: float(vv[i]) for k, vv in point.items()})
                     for i in range(len(alpha)))]
    assert len({m.benchmark for m in inside}) == 1, point
    default = run(ac, mach, (12, 24), alpha)
    checked = 0
    for q, metric in _METRIC.items():
        if q not in r["measured"]:
            continue
        (m,) = [m for m in inside if m.metric == metric]
        assert m.error_kind == ("relative" if q == "CL_alpha" else "absolute")
        for pred in (r["predicted"][q], default[q]):
            e = _err(q, pred, r["measured"][q])
            assert m.rel_error_lo <= e <= m.rel_error_hi, (case_id, q, e, m.metric)
        checked += 1
    assert checked == (2 if case_id == "rm-a51g31" else 4)
    o = execute(ADAPTER, ac, {"conditions": conds, "mach": mach, "derivatives": True,
                              "strips": False, "convergence": False})
    (flag,) = [f for f in o.flags if f.code == "avl.no_experimental_benchmark"]
    assert not set(BENCHMARKED) & set(flag.quantities), flag.message
    assert "CL" in flag.quantities


def test_write_results():
    """Collects every metric (for the record; printed with -s)."""
    res = {c: a1(c) for c in TN1270}
    if SWEPT.exists():
        res["rm-a51g31"] = a2()
    print(json.dumps(res, indent=1))
