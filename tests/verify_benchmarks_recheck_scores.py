"""Re-check of the PR #32 fix round: independent re-scoring, report numbers, fresh solver runs and
the verifier tests the implementer changed.

Independent re-checker. Criteria R6/R7 were committed in
validation/reports/benchmarks-verification.md ("Re-check of fixes", R0) before any check ran.
Statistics are recomputed with the re-checker's own code (no import of score.py or benchlib);
fresh runs call AeroSandbox / NeuralFoil directly (not score.py, not the adapters). Defects are
``xfail(strict=True)`` with their re-check ID.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "validation" / "benchmarks"
RES = BENCH / "results"
SOLVERS = ("neuralfoil", "asb.liftingline", "asb.aerobuildup", "asb.vlm")


def _doc(s: str) -> dict:
    return json.loads((RES / f"{s}.json").read_text(encoding="utf-8"))


def _case(cid: str) -> dict:
    return json.loads((BENCH / "cases" / f"{cid}.json").read_text(encoding="utf-8"))


def _st(errs: list[float]) -> tuple[int, float, float, float]:
    e = [x for x in errs if math.isfinite(x)]
    n = len(e)
    return n, sum(e) / n, math.sqrt(sum(x * x for x in e) / n), max(abs(x) for x in e)


def _within(ps: list[dict]) -> float | None:
    k = [p for p in ps if p.get("u_measured") is not None]
    return None if not k else sum(math.isfinite(p["error"]) and abs(p["error"]) <= p["u_measured"]
                                  for p in k) / len(k)


def _dec(s: str) -> int:
    s = s.lstrip("+-")
    return len(s.split(".")[1]) if "." in s else 0


def _at_print(mine: float, printed: str) -> bool:
    return abs(mine - float(printed)) <= 0.5 * 10.0 ** -_dec(printed) + 1e-12


# ---- R7a: statistics from the stored predictions --------------------------------------------------


@pytest.mark.parametrize("solver", SOLVERS)
def test_r7a_all_level_statistics_recompute(solver):
    """Every all-level n / bias / RMS / max / within-u in both blocks, within 1e-9."""
    d = _doc(solver)
    for sk, pk in (("statistics", "points"), ("reference_statistics", "reference_points")):
        for q, ent in d[sk].items():
            ps = [p for p in d[pk] if p["quantity"] == q]
            n, b, r, m = _st([p["predicted"] - p["measured"] for p in ps])
            a = ent["all"]
            assert a["n"] == n and a["n_non_finite"] == 0
            assert abs(a["bias"] - b) <= 1e-9 and abs(a["rms"] - r) <= 1e-9
            assert abs(a["max_abs"] - m) <= 1e-9
            w = _within(ps)
            assert (w is None) == ("frac_within_meas_uncertainty" not in a)
            if w is not None:
                assert abs(a["frac_within_meas_uncertainty"] - w) <= 1e-9


def _stall() -> dict[tuple[str, str], float]:
    out = {}
    for f in (BENCH / "cases").glob("ladson1988.*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        for ds in c["measurements"]:
            ci = {x["quantity"]: i for i, x in enumerate(ds["columns"])}
            row = max(ds["rows"], key=lambda r: r[ci["cl"]])
            out[(c["id"], ds["id"])] = row[ci["alpha"]]
    return out


STALL = _stall()


def _pre(p: dict) -> bool:
    return p["alpha_deg"] <= STALL[(p["case"], p["dataset"])]


#: benchmarks.md §4.1/§4.2 rows: (block, quantity, selector, n, bias, RMS, max|e|, within u).
_SEL = {
    "pre": _pre, "post": lambda p: not _pre(p), "all": lambda p: True,
    "a4": lambda p: abs(p["alpha_deg"]) <= 4.0,
    "a8_12": lambda p: 8.0 < abs(p["alpha_deg"]) <= 12.0,
    "ge3": lambda p: p["reynolds"] >= 3e6, "lt1": lambda p: p["reynolds"] < 1e6,
}
REPORT_2D = [
    ("points", "cl", "pre", 130, "+0.036", "0.056", "0.14", "0.06"),
    ("points", "cl", "a4", 31, "+0.003", "0.012", "0.024", "0.19"),  # max: test_rd5_*
    ("points", "cl", "a8_12", 27, "+0.059", "0.063", "0.11", "0.00"),
    ("points", "cl", "post", 14, "+0.41", "0.45", "0.75", "0.00"),
    ("points", "cd", "pre", 130, "-0.0007", "0.0027", "0.019", "0.18"),
    ("points", "cd", "a4", 31, "-0.0008", "0.0010", "0.0019", "0.29"),
    ("points", "cd", "post", 11, "-0.20", "0.20", "0.23", "0.00"),
    ("points", "cm_c4", "a4", 31, "-0.0004", "0.0010", "0.0027", "0.29"),
    ("points", "cm_c4", "pre", 130, "-0.012", "0.022", "0.11", "0.08"),
    ("points", "alpha_l0", "all", 16, "-0.092", "0.125", "0.28", "0.94"),
    ("points", "cm_ac", "all", 16, "-0.0050", "0.0072", "0.014", "0.56"),
    ("reference_points", "cl_alpha", "all", 21, "+0.0147", "0.0148", "0.020", None),
    ("reference_points", "cd_min", "all", 21, "-0.0026", "0.0027", "0.0040", None),
    ("reference_points", "cl_max", "all", 21, "+0.10", "0.17", "0.42", None),
    ("reference_points", "cl_max", "ge3", 13, "+0.021", "0.078", "0.13", None),
    ("reference_points", "cl_max", "lt1", 4, "+0.28", "0.30", "0.42", None),
    ("reference_points", "cl_opt", "all", 21, "+0.17", "0.26", "0.66", None),
    ("reference_points", "x_ac_ahead", "all", 20, "-1.1", "1.2", "2.5", None),
    ("reference_points", "alpha_l0", "all", 5, "-0.083", "0.099", "0.16", None),
    ("reference_points", "cm_ac", "all", 4, "-0.0040", "0.0055", "0.0082", None),
]


@pytest.mark.parametrize("blk,q,sel,n,bias,rms,mx,wu", REPORT_2D)
def test_r7a_report_2d_rows_at_printed_precision(blk, q, sel, n, bias, rms, mx, wu):
    ps = [p for p in _doc("neuralfoil")[blk] if p["quantity"] == q and _SEL[sel](p)]
    got = _st([p["predicted"] - p["measured"] for p in ps])
    assert got[0] == n
    assert _at_print(got[1], bias) and _at_print(got[2], rms)
    assert mx is None or _at_print(got[3], mx)
    assert (wu is None) == (_within(ps) is None)
    if wu is not None:
        assert _at_print(_within(ps), wu)


#: benchmarks.md §4.3: quantity -> (VLM, lifting line, AeroBuildup) bias / RMS; None = not run.
REPORT_3D = {
    "CL_alpha": [("+0.0027", "0.0029"), ("+0.0083", "0.0083"), ("+0.0079", "0.0079")],
    "alpha_L0": [("+0.68", "0.72"), ("+0.30", "0.35"), ("-0.51", "0.57")],
    "Cm_L0": [("-0.011", "0.012"), ("-0.0057", "0.0072"), ("-0.0056", "0.0071")],
    "dCm_dCL_L0": [("-0.010", "0.013"), ("-0.015", "0.017"), ("-0.0045", "0.0083")],
    "CD_min": [None, ("-0.00121", "0.00126"), ("-0.00157", "0.00165")],  # see test_rd5_*
    "CL_max": [None, ("-0.11", "0.15"), ("+0.22", "0.23")],
    "LD_max": [None, ("+2.6", "2.7"), ("+0.59", "1.01")],
}


def test_r7a_report_3d_table_at_printed_precision():
    n = 0
    for q, cells in REPORT_3D.items():
        for s, cell in zip(("asb.vlm", "asb.liftingline", "asb.aerobuildup"), cells, strict=True):
            ps = [p for p in _doc(s)["points"] if p["quantity"] == q]
            if cell is None:
                assert s != "asb.vlm" or not ps
                continue
            got = _st([p["predicted"] - p["measured"] for p in ps])
            assert got[0] == 7 and _at_print(got[1], cell[0]) and _at_print(got[2], cell[1]), (s, q)
            n += 1
    assert n == 18


def _report_row(prefix: str, contains: str = "") -> list[str]:
    """Cells of the one benchmarks.md table row that starts with ``prefix`` and contains
    ``contains``; escaped pipes (``\\|``) stay inside their cell, U+2212 becomes '-'."""
    import re

    text = (ROOT / "validation" / "reports" / "benchmarks.md").read_text(encoding="utf-8")
    rows = [ln for ln in text.splitlines() if ln.startswith(prefix) and contains in ln]
    assert len(rows) == 1, (prefix, rows)
    cells = re.split(r"(?<!\\)\|", rows[0].strip().strip("|"))
    return [c.strip().replace("\u2212", "-") for c in cells]


def test_rd5_report_cells_rounded_once():
    """R-D5 (fixed in the implementer's resolution; strict xfail removed). The three cells are
    read from the report itself, so a re-rounded cell fails whatever it is changed to. Before the
    fix: c_l |alpha|<=4 max |e| 0.024499 printed 0.025; AeroBuildup C_Dmin bias -0.0015748
    printed -0.00158 in §4.3 and in the first-run comparison table."""
    ps = [p for p in _doc("neuralfoil")["points"] if p["quantity"] == "cl"
          and abs(p["alpha_deg"]) <= 4.0]
    cell = _report_row("| c_l | \\|α\\| ≤ 4° |")[5]
    assert _at_print(_st([p["predicted"] - p["measured"] for p in ps])[3], cell), cell
    ab = [p for p in _doc("asb.aerobuildup")["points"] if p["quantity"] == "CD_min"]
    bias = _st([p["predicted"] - p["measured"] for p in ab])[1]
    cell = _report_row("| C_Dmin |")[3].split("/")[0].strip()
    assert _at_print(bias, cell), cell
    cell = _report_row("| C_Dmin bias |", "→")[2].split("→")[1].strip()
    assert _at_print(bias, cell), cell


def test_r7a_mach_table_at_printed_precision():
    tab = {"CL_alpha": (("+0.0074", "+0.0101"), ("+0.0072", "+0.0093"), "0.0019"),
           "Cm_L0": (("-0.0048", "-0.0077"), ("-0.0047", "-0.0076"), "0.0020"),
           "CL_max": (("-0.12", "-0.088"), ("+0.21", "+0.25"), "0.032"),
           "alpha_L0": (("+0.30", "+0.30"), ("-0.50", "-0.53"), "0.021"),
           "CD_min": (("-0.00121", "-0.00119"), ("-0.00158", "-0.00157"), "0.000034"),
           "LD_max": (("+2.6", "+2.5"), ("+0.60", "+0.58"), "0.092")}
    for q, (ll, ab, shift) in tab.items():
        shifts = []
        for s, pair in (("asb.liftingline", ll), ("asb.aerobuildup", ab)):
            ps = [p for p in _doc(s)["points"] if p["quantity"] == q]
            for m, printed in zip(("0.06", "0.25"), pair, strict=True):
                b = sum(p["mach_sensitivity"][m] - p["measured"] for p in ps) / len(ps)
                assert _at_print(b, printed), (s, q, m, b)
                shifts += [abs(p["mach_sensitivity"][m] - p["predicted"]) for p in ps]
        assert _at_print(max(shifts), shift), (q, max(shifts))
    vlm = [abs(p["mach_sensitivity"][m] - p["predicted"]) for p in _doc("asb.vlm")["points"]
           for m in ("0.06", "0.25")]
    assert max(vlm) < 4e-9


def test_r7a_slope_excess_quoted_in_the_report():
    dg = _doc("neuralfoil")["diagnostics"]["lift_slope_vs_measured"]
    lo = [d["ratio"] for d in dg if d["reynolds"] <= 6.1e6]
    hi = [d["ratio"] for d in dg if d["reynolds"] > 6.1e6]
    assert (round(100 * (min(lo) - 1), 1), round(100 * (max(lo) - 1), 1)) == (5.6, 8.7)
    assert (round(100 * (min(hi) - 1), 1), round(100 * (max(hi) - 1), 1)) == (2.4, 4.9)


# ---- R7b: fresh solver runs, direct calls --------------------------------------------------------


def _wing_direct(case: dict, k: float, solver: str) -> dict[str, float]:
    """The documented wing method, re-implemented: 9 sections, linear chord/twist/thickness,
    ISA sea level M 0.15, every length × k, alpha -6..22, fits over -4..6 deg."""
    import aerosandbox as asb
    from aerosandbox.geometry.airfoil.airfoil_families import get_NACA_coordinates

    g = case["geometry"]
    s0, s1 = g["sections"][0], g["sections"][-1]
    m, p = int(s0["airfoil"]["naca"][0]) / 100, int(s0["airfoil"]["naca"][1]) / 10
    t0, t1 = float(s0["airfoil"]["naca"][2:]) / 100, float(s1["airfoil"]["naca"][2:]) / 100
    xs = []
    for eta in np.linspace(0.0, 1.0, 9):
        def lin(key, eta=eta):
            return s0[key] + eta * (s1[key] - s0[key])
        xy = get_NACA_coordinates(max_camber=m, camber_loc=p, thickness=t0 + eta * (t1 - t0))
        xs.append(asb.WingXSec(xyz_le=[k * lin("x_le_m"), k * lin("y_m"), k * lin("z_le_m")],
                               chord=k * lin("chord_m"), twist=lin("twist_deg"),
                               airfoil=asb.Airfoil(name="x", coordinates=xy)))
    r = g["reference"]
    ref = [k * x for x in r["moment_ref_m"]]
    ap = asb.Airplane(name="w", xyz_ref=ref, wings=[asb.Wing(name="w", symmetric=True, xsecs=xs)],
                      s_ref=k * k * r["area_m2"], b_ref=k * r["span_m"], c_ref=k * r["chord_m"])
    atm = asb.Atmosphere(altitude=0.0, method="isa")
    al = np.arange(-6.0, 22.0 + 1e-9, 1.0)
    cl, cd, cm = [], [], []
    for a in al:
        op = asb.OperatingPoint(atmosphere=atm, velocity=0.15 * atm.speed_of_sound(), alpha=float(a))
        if solver == "asb.liftingline":
            res = asb.LiftingLine(airplane=ap, op_point=op, xyz_ref=ref, model_size="large",
                                  spanwise_resolution=8).run()
        elif solver == "asb.aerobuildup":
            res = asb.AeroBuildup(airplane=ap, op_point=op, xyz_ref=ref, model_size="large",
                                  include_wave_drag=True).run()
        else:
            res = asb.VortexLatticeMethod(airplane=ap, op_point=op, xyz_ref=ref,
                                          spanwise_resolution=10, chordwise_resolution=10).run()
        cl.append(float(np.ravel(res["CL"])[0]))
        cd.append(float(np.ravel(res["CD"])[0]))
        cm.append(float(np.ravel(res["Cm"])[0]))
    cl_, cd_, cm_ = np.array(cl), np.array(cd), np.array(cm)
    w = (al >= -4.0) & (al <= 6.0)
    i = int(np.argmax(cl_ > 0))
    a0 = al[i - 1] - cl_[i - 1] * (al[i] - al[i - 1]) / (cl_[i] - cl_[i - 1])
    out = {"CL_alpha": float(np.polyfit(al[w], cl_[w], 1)[0]), "alpha_L0": float(a0),
           "Cm_L0": float(np.interp(a0, al, cm_)),
           "dCm_dCL_L0": float(np.polyfit(cl_[w], cm_[w], 1)[0])}
    if solver != "asb.vlm":
        pos = cd_ > 0
        out |= {"CD_min": float(cd_.min()), "CL_max": float(cl_.max()),
                "LD_max": float(np.max(cl_[pos] / cd_[pos]))}
    return out


@pytest.mark.slow
@pytest.mark.parametrize("cid", ["neely1947.wing-2.5-8-44.16", "neely1947.wing-3.5-12-44.22.1"])
@pytest.mark.parametrize("solver", ["asb.liftingline", "asb.aerobuildup", "asb.vlm"])
def test_r7b_fresh_wing_runs_reproduce_stored_predictions(cid, solver):
    pytest.importorskip("aerosandbox")
    pts = [p for p in _doc(solver)["points"] if p["case"] == cid]
    got = _wing_direct(_case(cid), pts[0]["length_scale"], solver)
    assert len(pts) == len(got)
    for p in pts:
        assert got[p["quantity"]] == pytest.approx(p["predicted"], rel=1e-6, abs=1e-9), p["quantity"]


@pytest.mark.slow
def test_r7b_fresh_neuralfoil_polar_and_section_block():
    pytest.importorskip("aerosandbox")
    import aerosandbox as asb

    nf = _doc("neuralfoil")
    c = _case("ladson1988.naca0012.m015.free")
    ds = next(d for d in c["measurements"] if d["id"] == "table-I.re-2.00e6")
    ci = {x["quantity"]: i for i, x in enumerate(ds["columns"])}
    al = np.array([r[ci["alpha"]] for r in ds["rows"]], float)
    aero = asb.Airfoil("naca0012").get_aero_from_neuralfoil(
        alpha=al, Re=2.0e6, mach=0.15, n_crit=9.0, xtr_upper=1.0, xtr_lower=1.0,
        model_size="xlarge", include_360_deg_effects=True)
    pts = [p for p in nf["points"] if p["case"] == c["id"] and p["dataset"] == ds["id"]]
    assert len(pts) == 41
    for p in pts:
        i = int(np.argmin(np.abs(al - p["alpha_deg"])))
        key = {"cl": "CL", "cd": "CD", "cm_c4": "CM"}[p["quantity"]]
        assert abs(float(np.ravel(aero[key])[i]) - p["predicted"]) <= 1e-9
    # Report 586 NACA 4412, highest effective Re block (7.92 M), section characteristics
    c = _case("jacobs1937.naca4412.vdt")
    ds = c["measurements"][0]
    a = np.arange(-10.0, 24.0 + 1e-9, 0.25)
    o = asb.Airfoil("naca4412").get_aero_from_neuralfoil(
        alpha=a, Re=ds["conditions"]["reynolds"], mach=0.0, n_crit=9.0, xtr_upper=1.0,
        xtr_lower=1.0, model_size="xlarge", include_360_deg_effects=True)
    cl, cd, cm = (np.asarray(o[k], float) for k in ("CL", "CD", "CM"))
    i = int(np.argmax(cl > 0))
    a0 = a[i - 1] - cl[i - 1] * (a[i] - a[i - 1]) / (cl[i] - cl[i - 1])
    w = (a >= a0 - 2.0) & (a <= a0 + 8.0)
    im = int(np.argmin(np.where((a >= -10.0) & (a <= 12.0), cd, np.inf)))
    mine = {"alpha_l0": a0, "cl_alpha": np.polyfit(a[w], cl[w], 1)[0], "cl_max": cl.max(),
            "cd_min": cd[im], "cl_opt": cl[im], "cm_ac": np.interp(a0, a, cm),
            "x_ac_ahead": 100.0 * np.polyfit(cl[w], cm[w], 1)[0]}
    stored = {p["quantity"]: p["predicted"] for p in nf["points"] + nf["reference_points"]
              if p["case"] == c["id"] and p["dataset"] == ds["id"]}
    assert set(stored) == set(mine)
    for q, v in stored.items():
        assert abs(float(mine[q]) - v) <= 1e-9, q


def test_r7c_results_were_generated_at_a_clean_commit_with_the_current_inputs():
    """R7c. Originally pinned the 582a6fc run. The implementer's resolution of R-D1 re-scored
    (the uncertainty data changed), so the check is now durable: the recorded SHA is a full
    commit without '-dirty', it is an ancestor of HEAD, and the scoring inputs are unchanged
    between it and HEAD."""
    import subprocess

    run = json.loads((RES / "run.json").read_text(encoding="utf-8"))
    sha = run["git_sha"]
    assert len(sha) == 40 and all(ch in "0123456789abcdef" for ch in sha), sha  # no '-dirty'
    for s in SOLVERS:
        assert _doc(s)["run"]["git_sha"] == sha
    git = ["git", "-C", str(ROOT)]
    if subprocess.run([*git, "cat-file", "-e", f"{sha}^{{commit}}"]).returncode != 0:
        pytest.skip(f"commit {sha} not in this clone (shallow history)")
    assert subprocess.run([*git, "merge-base", "--is-ancestor", sha, "HEAD"]).returncode == 0
    diff = subprocess.run([*git, "diff", "--name-only", sha, "HEAD", "--",
                           "validation/benchmarks", "python/aeroforge/solvers",
                           ":(exclude)validation/benchmarks/results"],
                          capture_output=True, text=True, check=True).stdout.split()
    # A change made only of string-literal lines (user-facing messages, e.g. PR #143's AVL
    # availability text) cannot change a score; any other changed line still fails here.
    literal = re.compile(r"""^\s*(reason=)?f?"[^"]*"[),]*$""")

    def message_only(path: str) -> bool:
        out = subprocess.run([*git, "diff", "-U0", sha, "HEAD", "--", path],
                             capture_output=True, text=True, check=True).stdout.splitlines()
        changed = [ln[1:] for ln in out if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
        return bool(changed) and all(literal.match(ln) for ln in changed)

    diff = [f for f in diff if not (f.startswith("python/aeroforge/solvers/") and message_only(f))]
    assert diff == [], diff


# ---- R6: verifier tests the implementer changed or un-xfailed ------------------------------------


def test_rd3_original_d2_d4_verifier_tests_execute_assertions():
    """R-D3 (fixed in the implementer's resolution; strict xfail removed): test_d2 and test_d4
    were ported to schema /2 and assert that they examined at least one value."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "verifier_scorer", ROOT / "tests" / "test_verify_benchmarks_scorer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r586 = [c for c in mod.CASES.values() if c["source"]["key"] == "JACOBS-SHERMAN-R586"]
    # The schema /1 helper (_print_res_u, kind 'print_resolution') is gone; the ported tests use
    # _r586_values. Count what each test examines: D2 the printed zeros, D4 the slope/drag values.
    n_d2 = sum(1 for c in r586 for q in ("alpha_l0", "cl_opt", "cm_ac")
               for v in mod._r586_values(c, q) if mod._is_zero(v["as_printed"]))
    n_d4 = sum(len(mod._r586_values(c, q)) for c in r586 for q in ("cl_alpha", "cd_min"))
    assert n_d2 > 0 and n_d4 > 0, (n_d2, n_d4)
    assert (n_d2, n_d4) == (19, 61)
    src = (ROOT / "tests" / "test_verify_benchmarks_scorer.py").read_text(encoding="utf-8")
    for name in ("test_d2_zero_printed", "test_d4_report586_slope"):
        body = src[src.index(f"def {name}"):]
        body = body[:body.index("\ndef ", 1)]
        assert '"print_resolution"' not in body and "assert n >= 1" in body, name
