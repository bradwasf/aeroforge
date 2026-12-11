"""Print the measured values quoted in validation/reports/airfoil-families.md.

Run: ``uv run python validation/scripts/airfoil_families_report.py``. Every number in the report
comes from this output; the pass/fail decisions are made by the tests named in the report, with
tolerances fixed in the test sources.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import test_airfoil_families as tf  # noqa: E402
import test_airfoil_naca6 as t6  # noqa: E402
import test_airfoil_naca6_data as td  # noqa: E402

from aeroforge.airfoil import _naca6_data as data  # noqa: E402
from aeroforge.airfoil.families import bspline, cst, parsec  # noqa: E402
from aeroforge.airfoil.families.naca_modified import (  # noqa: E402
    four_digit_modified,
    k2_over_k1,
    naca4_half_thickness,
    reflexed_line_from_designation,
    reflexed_mean_line,
)
from aeroforge.airfoil.naca6 import (  # noqa: E402
    SIX_A_SWITCH_X,
    mean_line_6a_modified,
    mean_line_a,
    naca6,
    naca6_section,
    naca6a_section,
    thickness_form,
)
from aeroforge.airfoil.types import cosine_stations  # noqa: E402


def h(title: str) -> None:
    print(f"\n## {title}")


def main() -> None:
    oracle = t6.ORACLE
    x = np.array(oracle["x"])

    h("1. naca456 oracle, 6/6A thickness at the oracle's achieved t/c")
    print("family  t/c   achieved-t/c rel  raw max|dy|  with station allowance")
    per_family: dict[str, float] = {}
    for case in oracle["cases"]:
        if case["kind"] != "six-thickness":
            continue
        fam, toc = case["profile"], case["toc"]
        up = np.array(case["upper"])
        yt = thickness_form(fam, case["achieved_toc"]).half_thickness(x)[0]
        raw = float(np.max(np.abs(yt - up[:, 1])))
        adj = float(np.max(t6._station_allowance_distance(fam, case["achieved_toc"], x, up[:, 1])))
        inner = (x >= 0.01) & (x <= 0.99)
        inn = float(np.max(np.abs(yt - up[:, 1])[inner]))
        per_family[fam] = max(per_family.get(fam, 0.0), adj)
        print(
            f"{fam:4s} {toc:5.2f} {case['achieved_toc'] / toc - 1:+.2e} "
            f"raw {raw:.2e} adj {adj:.2e} (0.01<=x<=0.99: {inn:.2e})"
        )
    print("max per family (adjusted):", {k: f"{v:.2e}" for k, v in per_family.items()})

    h("2. naca456 oracle, cambered 6/6A")
    for case in oracle["cases"]:
        if case["kind"] != "six-cambered":
            continue
        ref = np.array([[np.nan if v is None else v for v in r] for r in case["mean_line"]])
        y, s = t6._my_mean_line(case, x)
        special = t6._definitional_6a_interval(case, x)
        ok = (x > 0) & (x < 1) & ~special
        fam, toc = case["profile"], case["achieved_toc"]
        if case["camber"] == "6M":
            sec = naca6a_section(fam, toc, case["cl"], stations=x)
        else:
            sec = naca6_section(fam, toc, [(case["a"], case["cl"])], stations=x)
        comb = np.array(case["combined"])
        d = np.maximum(np.abs(sec.upper - comb[:, 0:2]), np.abs(sec.lower - comb[:, 2:4]))
        sp = ""
        if special.any():
            sp = f"; 0.86<x<{SIX_A_SWITCH_X:.4f}: {int(special.sum())} stations, max |dy_c| {np.max(np.abs(y - ref[:, 0])[special]):.2e}"
        print(
            f"{fam:4s} {case['camber']:2s} a={case['a']} cl={case['cl']}: mean line max|dy| "
            f"{np.max(np.abs(y - ref[:, 0])[ok]):.2e}, max|dslope| {np.max(np.abs(s - ref[:, 1])[ok]):.2e}; "
            f"combined max|dx| {np.max(d[~special, 0]):.2e} max|dy| {np.max(d[~special, 1]):.2e}{sp}"
        )

    h("3. naca456 at the published-table stations (matched t/c)")
    for case in oracle["cases"]:
        if case["kind"] == "table-stations":
            xs = np.array(case["x"])
            dd = t6._station_allowance_distance(
                case["profile"], case["achieved_toc"], xs, np.array(case["upper"])[:, 1]
            )
            print(f"{case['table']:16s} max {np.max(dd):.2e}")

    h("4. Published tables (section 7.1 tolerances)")
    for name, (xs, dev, tol) in sorted(t6.TABLE_CHECKS.items()):
        over = dev > tol
        worst = int(np.argmax(dev))
        print(
            f"{name:26s} n={xs.size:2d} max {dev.max():.2e} at x={xs[worst]:.4f} tol {tol[worst]:.1e} "
            f"exceed {int(over.sum())}"
            + (
                ""
                if not over.any()
                else " at "
                + ", ".join(f"{a:g}:{b:.2e}" for a, b in zip(xs[over], dev[over], strict=True))
            )
        )
    m = t6.R824_M["tables"]
    a1 = next(t for t in m if t["a"] == 1.0)
    xa = np.array(a1["x_percent"]) / 100
    ya = 100 * mean_line_a(xa, 1.0, 1.0)[0]
    print(
        "a=1.0 table vs formula rounded to 0.005 %: max",
        np.max(np.abs(np.round(ya / 0.005) * 0.005 - a1["y_percent"])),
    )
    a5 = next(t for t in m if t["a"] == 0.5)
    xa5 = np.array(a5["x_percent"]) / 100
    ya5 = 100 * mean_line_a(xa5, 0.5, 1.0)[0]
    print(
        "a=0.5 table vs formula rounded to 0.005 %: max",
        f"{np.max(np.abs(np.round(ya5 / 0.005) * 0.005 - a5['y_percent'])):.4f}",
    )
    print(
        f"R824 a=1.0 at x=0.5: printed {a1['y_percent'][15]}, formula {100 * math.log(2) / (4 * math.pi):.5f} %"
    )
    rles = []
    for t in t6.R824_T["tables"] + t6.R903["tables"][:2]:
        tfm = thickness_form(t["family"], t["thickness"])
        rles.append(f"{t['name']}: {100 * tfm.leading_edge_radius:.3f} vs {t['le_radius_percent']}")
    print("LE radius (% c), mapping vs published (hand-faired, TM-4741 p. 5; not a check):")
    print("  " + "; ".join(rles))

    h("5. Errata evidence")
    for a in (0.0, 0.4):
        t = next(t for t in m if t["a"] == a)
        xx = np.array(t["x_percent"]) / 100
        yr = np.array(t["y_percent"]) / 100
        print(
            f"a={a}: ln form max|dy| {np.max(np.abs(mean_line_a(xx, a, 1.0)[0] - yr)):.2e} c; "
            f"TM-4741 printed log2 form max|dy| {np.max(np.abs(t6._tm4741_printed_a_line(xx, a) - yr)):.2e} c"
        )
    with np.errstate(divide="ignore", invalid="ignore"):
        printed = np.where(xa < 1, (1 - xa) ** 2 * np.log(1 - xa), 0.0) / (4 * math.pi)
    print(
        f"16-series line: TM-4741 printed form max|dy| vs a=1.0 table {np.max(np.abs(printed - np.array(a1['y_percent']) / 100)):.4f} c "
        f"(min value {printed.min():.4f}); listing form {np.max(np.abs(mean_line_a(xa, 1.0, 1.0)[0] - np.array(a1['y_percent']) / 100)):.2e} c"
    )
    for row in tf.R537["rows"]:
        p, mm = row["p"], row["m"]
        mis = 3.0 / (1.0 - mm) * (mm - p) ** 2 - mm**3
        print(
            f"R537 {row['line']}: printed x1e4 {row['k2_over_k1_printed']}, R537 formula {1e4 * k2_over_k1(p, mm):.4f}, "
            f"TM-4741 printed form {1e4 * mis:.4f}"
        )

    h("6. psi/eps data lineage")
    phi, eps = td._pairs("tmx3069_phep63.txt")
    stored = np.array(data.EPSILON["63"])
    print(
        f"PHEP63: {int(np.sum(eps == stored))}/201 identical; differing indices {np.flatnonzero(eps != stored).tolist()}"
    )
    print(
        f"max |printed phi - i pi/200| = {np.max(np.abs(phi - np.arange(201) * np.pi / 200)):.2e}"
    )

    h("7. NACA 4-digit-modified, 4-digit, reflexed lines vs naca456")
    for case in tf._cases("four-modified"):
        xs = np.array(case["x"])
        a, d = case["oracle_a"], case["oracle_d"]
        # naca456's a0 is linear in I, so 0 for I = 0; the least-squares recovery leaves
        # rounding noise (-1.8e-8) that the positivity check (VD-09) rejects as a negative a0.
        a0 = 0.0 if case["le_index"] == 0 and abs(a[0]) < 1e-6 else a[0]
        f = four_digit_modified(case["toc"], case["le_index"], case["x_max"], a0=a0, d1=d[1])
        diff = np.max(np.abs(f.half_thickness(xs)[0] - np.array(case["upper"])[:, 1]))
        g = four_digit_modified(case["toc"], case["le_index"], case["x_max"])
        own = np.max(np.abs(g.half_thickness(xs)[0] - np.array(case["upper"])[:, 1]))
        print(
            f"I={case['le_index']:g} m={case['x_max']} t={case['toc']}: oracle a0 {a[0]:.6f} (TM-4741 {g.a[0]:.6f}), "
            f"d1 {d[1]:.6f} (table {g.d[1]:.3f}); like-for-like {diff:.2e}; with TM-4741 a0/d1 {own:.2e}"
        )
    for case in tf._cases("four-digit"):
        xs = np.array(case["x"])
        print(
            f"4-digit t={case['toc']}: {np.max(np.abs(naca4_half_thickness(xs, case['toc'])[0] - np.array(case['upper'])[:, 1])):.2e}"
        )
    for case in tf._cases("reflexed-mean-line"):
        xs = np.array(case["x"])
        ref = np.array([[np.nan if v is None else v for v in r] for r in case["mean_line"]])
        y, s = reflexed_mean_line(xs, *reflexed_line_from_designation(case["line"]))
        inner = (xs > 0) & (xs < 1)
        print(
            f"reflexed {case['line']}: y {np.max(np.abs(y - ref[:, 0])):.2e}, slope {np.max(np.abs(s - ref[:, 1])[inner]):.2e}"
        )

    h("8. CST / PARSEC / B-spline")
    worst = 0.0
    for seed in (0, 1, 2):
        for order in (4, 8, 12):
            rng = np.random.default_rng(seed)
            wu = rng.uniform(0.05, 0.3, order + 1)
            wl = -rng.uniform(0.02, 0.2, order + 1)
            af = cst.CSTAirfoil(tuple(wu), tuple(wl), 0.0015, -0.0005)
            xs = cosine_stations(200)
            zu, zl = af.surfaces(xs)
            fit, fu, _ = cst.fit_cst(xs, zu, zl, order)
            worst = max(
                worst,
                np.max(np.abs(np.array(fit.upper) - wu)),
                np.max(np.abs(np.array(fit.lower) - wl)),
            )
            if seed == 0:
                print(f"CST order {order}: condition number {fu.condition:.2e}")
    print(f"CST max |weight error| over 9 cases: {worst:.2e}")
    xs = cosine_stations(200)
    y = four_digit_modified(0.12, 6, 0.4).half_thickness(xs)[0]
    print(
        "CST fit to NACA 0012-64 thickness, max residual by order:",
        {
            n: f"{cst.fit_cst_surface(xs, y, n, te_offset=float(y[-1])).residual_max:.2e}"
            for n in (2, 4, 6, 8, 10)
        },
    )
    for s in (tf.UPPER, tf.LOWER):
        back = parsec.recover_parameters(s.coefficients(), upper=s.upper)
        err = max(
            abs(getattr(back, k) - getattr(s, k))
            for k in ("x_crest", "z_crest", "curvature_crest", "z_te", "slope_te", "le_radius")
        )
        fit, _res = parsec.fit_parsec_surface(xs, s(xs))
        print(
            f"PARSEC {'upper' if s.upper else 'lower'}: parameter recovery {err:.2e}, coefficient recovery {np.max(np.abs(fit - s.coefficients())):.2e}"
        )
    ctrl = (0.0, 0.035, 0.06, 0.07, 0.055, 0.03, 0.012, 0.001)
    fit, _res = bspline.fit_bspline_surface(xs, bspline.BSplineSurface(ctrl)(xs), len(ctrl))
    print(f"B-spline control-point recovery {np.max(np.abs(np.array(fit.control) - ctrl)):.2e}")

    h("9. D-015 numerical-error records and cost")
    for d in ("64-010", "63-018", "65-021", "64A010", "66-006"):
        sec = naca6(d)
        print(d, {e.quantity: f"{e.value:.2e}" for e in sec.numerical_error})
    tfm = thickness_form("64", 0.10)
    print(
        f"64-010: k={tfm.scale_factor:.6f} iterations {tfm.iterations} (TM-4741 criterion {tfm.tm4741_iterations}), x_max {tfm.x_max_thickness:.5f}"
    )
    thickness_form.cache_clear()
    t0 = time.perf_counter()
    for t in np.linspace(0.06, 0.21, 16):
        naca6_section("65", float(t), [(0.5, 0.4)])
    print(
        f"16 sections of a new thickness, uncached: {(time.perf_counter() - t0) / 16 * 1e3:.1f} ms each"
    )
    print(
        f"6A switch x = {SIX_A_SWITCH_X:.6f}; jump at switch for c_li=1: "
        f"{float(mean_line_6a_modified(SIX_A_SWITCH_X, 1.0)[0][0] - 0.97948 * mean_line_a(SIX_A_SWITCH_X, 0.8, 1.0)[0][0]):.3e}"
    )
    print(json.dumps(oracle["provenance"]["compiler"]))


if __name__ == "__main__":
    main()
