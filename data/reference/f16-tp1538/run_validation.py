"""Run the pre-registered TP 1538 comparisons (validation-plan.json) and print the results.

Run: ``uv run python data/reference/f16-tp1538/run_validation.py [--json OUT]``. The tables
in validation/reports/f16-reference.md are this script's output. tests/test_f16_tp1538.py
asserts the same comparisons with the same tolerances.

Diagnostics marked POST HOC are not part of the plan. They are computed after the
pre-registered result to find the root cause of a disagreement, and they change no verdict.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.reference import f16_tp1538 as f16

HERE = Path(__file__).resolve().parent
ALPHAS = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
H = 9144.0
QUANTITY = {
    "dutch_roll.period": ("dutch_roll", "period"),
    "dutch_roll.inv_t_half": ("dutch_roll", "inv_t_half"),
    "roll.inv_t_half": ("roll_subsidence", "inv_t_half"),
    "spiral.inv_t_half": ("spiral", "inv_t_half"),
}


def plan() -> dict:
    return json.loads((HERE / "validation-plan.json").read_text(encoding="utf-8"))


def digitised() -> dict:
    return json.loads((HERE / "fig15-sas-off.digitised.json").read_text(encoding="utf-8"))


def fig15(model: dict) -> list[dict]:
    """Model lateral modes at the Fig. 15 conditions (1g, h = 9144 m, scheduled flap)."""
    out = []
    for a in ALPHAS:
        st = f16.trim_1g_at_alpha(model, math.radians(a), H)
        lm = f16.lateral_modes(model, st)
        out.append({"alpha_deg": a, "airspeed": st.trim.airspeed, "mach": st.mach,
                    "lef_deg": st.lef_deg,
                    "stabilator_deg": math.degrees(st.trim.controls["stabilator"]),
                    "flags": st.trim.raw.get("flags", 0), "modes": lm})  # fmt: skip
    return out


def compare_fig15(rows: list[dict]) -> list[dict]:
    p = plan()["comparisons"]["fig15_lateral_modes_sas_off"]["tolerances"]
    dig = digitised()["panels"]
    res = []
    for i, r in enumerate(rows):
        for q, (label, field) in QUANTITY.items():
            ref = dig[q]["points"][i]["value"]
            tol = max(p[q]["rel"] * abs(ref), p[q]["abs_floor"]) + dig[q]["reading_uncertainty"]
            got = r["modes"]["labels"].get(label, {}).get(field)
            ok = got is not None and abs(got - ref) <= tol
            res.append({"alpha_deg": r["alpha_deg"], "quantity": q, "model": got,
                        "fig15": ref, "tolerance": tol, "pass": ok,
                        "note": None if got is not None else
                        f"model has no '{label}' root: labels {sorted(r['modes']['labels'])}"})  # fmt: skip
    return res


def roll_spiral_pair(rows: list[dict]) -> list[dict]:
    """POST HOC: sum and product of the roll and spiral roots, model vs Fig. 15.

    For Fig. 15 the roots are λ = −ln2·(1/t½). A real pair λ1, λ2 and a complex pair λ, λ̄ are
    compared through s = λ1 + λ2 (trace) and P = λ1·λ2. The pair is real iff s² ≥ 4P.

    Also given: the relative reading uncertainty of Fig. 15's s and P (from the roll and spiral
    panels' ``reading_uncertainty``), and the normalised discriminant of each mixed pair (the
    model's s with Fig. 15's P, and Fig. 15's s with the model's P).
    """
    dig = digitised()["panels"]
    out = []
    for i, r in enumerate(rows):
        vr = dig["roll.inv_t_half"]["points"][i]["value"]
        vs = dig["spiral.inv_t_half"]["points"][i]["value"]
        ur = dig["roll.inv_t_half"]["reading_uncertainty"]
        us = dig["spiral.inv_t_half"]["reading_uncertainty"]
        lr, ls = -math.log(2.0) * vr, -math.log(2.0) * vs
        eig = [complex(*e) for e in r["modes"]["eigenvalues"]]
        lat = sorted((e for e in eig if abs(e.imag) < 1.0), key=lambda e: e.real)  # not the DR
        s_m = sum(lat).real
        p_m = (lat[0] * lat[1]).real
        out.append({"alpha_deg": r["alpha_deg"], "fig15_sum": lr + ls, "fig15_product": lr * ls,
                    "fig15_disc_over_s2": ((lr + ls) ** 2 - 4 * lr * ls) / (lr + ls) ** 2,
                    "model_sum": s_m, "model_product": p_m,
                    "model_disc_over_s2": (s_m**2 - 4 * p_m) / s_m**2,
                    "fig15_sum_rel_reading_unc": (ur + us) / (vr + vs),
                    "fig15_product_rel_reading_unc": ur / vr + us / vs,
                    "disc_model_sum_fig15_product": (s_m**2 - 4 * lr * ls) / s_m**2,
                    "disc_fig15_sum_model_product": ((lr + ls) ** 2 - 4 * p_m) / (lr + ls) ** 2,
                    "model_roots": [[e.real, e.imag] for e in lat]})  # fmt: skip
    return out


def roll_spiral_sensitivity(model: dict, alphas: tuple[float, ...] = (25.0, 30.0)) -> list[dict]:
    """POST HOC (issue #95): do two 3-DOF details TP 1538 leaves open separate the roll and
    spiral roots at α 25° and 30°?

    TP 1538 says only that Fig. 15 comes from "three degree-of-freedom linearized
    lateral-directional equations and the aerodynamic data of appendix B" (PDF p.19, printed
    p.13), at 1g level flight, h = 9144 m (Fig. 15 caption). For Fig. 12 it states that Cnβ and
    Clβ "were computed by sloping Cn and Cl between β = ±4°" (PDF p.18, printed p.12). The
    pre-registered linearisation takes central differences of a few 1e-6 rad at β = 0, a table
    breakpoint (β = 0, ±2°, ±4° …), which equals the ±2° secant there. Variants of the
    pre-registered lateral 4×4 ``[β, p, r, φ]``:

    * ``beta_pm<d>``: the β slopes of CY, Cl and Cn (whole build-up at the trim controls)
      replaced by the secant over ±d° (d = 2 must reproduce the base);
    * ``ixz_dropped``: the roll and yaw equations without the product of inertia.

    Each entry gives the roll/spiral pair (the two roots with |Im| < 1 rad/s) of each variant.
    """
    from aeroforge import dynamics

    doc = model["elements"][0]["table"]
    rf, ms = model["reference"], model["mass"]
    s_ref, span, mass, i = rf["S"], rf["b"], ms["mass"], ms["inertia"]
    jm = np.array([[i["ixx"], -i["ixz"]], [-i["ixz"], i["izz"]]])
    j0 = np.diag([i["ixx"], i["izz"]])

    def pair(a: np.ndarray) -> list[list[float]]:
        ev = sorted((e for e in np.linalg.eigvals(a) if abs(e.imag) < 1.0), key=lambda e: (e.real, e.imag))
        return [[float(e.real), float(e.imag)] for e in ev]

    out = []
    for a_deg in alphas:
        st = f16.trim_1g_at_alpha(model, math.radians(a_deg), H)
        tr = st.trim
        lat = dynamics.linearize(model, st.spec, {"velocity": "wind"},
                                 lat_inputs=["aileron", "rudder"]).lateral  # fmt: skip
        assert lat is not None and lat.state_names[:4] == ["beta", "p", "r", "phi"]
        a0 = np.asarray(lat.A)

        def coef(beta: float, tr: Any = tr, st: Any = st) -> np.ndarray:
            c = f16.evaluate_buildup(doc, alpha=tr.alpha, beta=beta, controls=tr.controls, mach=st.mach)
            return np.array([c["CY"], c["Cl"], c["Cn"]])

        h = 1e-7
        slope0 = (coef(h) - coef(-h)) / (2 * h)
        qs = st.qbar * s_ref
        row: dict[str, Any] = {"alpha_deg": a_deg, "airspeed": tr.airspeed, "lef_deg": st.lef_deg,
                               "base": pair(a0)}  # fmt: skip
        for d in (2.0, 4.0, 5.0):
            db = math.radians(d)
            dd = (coef(db) - coef(-db)) / (2 * db) - slope0
            a = a0.copy()
            a[0, 0] += qs * dd[0] / (mass * tr.airspeed)
            a[1:3, 0] += np.linalg.solve(jm, qs * span * dd[1:])
            row[f"beta_pm{d:g}"] = pair(a)
        a = a0.copy()
        a[1:3, :] = np.linalg.solve(j0, jm @ a0[1:3, :])
        row["ixz_dropped"] = pair(a)
        out.append(row)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    model = f16.dynamics_model()
    doc = model["elements"][0]["table"]
    pl = plan()["comparisons"]
    result: dict = {}

    rows = fig15(model)
    cmp = compare_fig15(rows)
    result["fig15_trims"] = [{k: v for k, v in r.items() if k != "modes"} for r in rows]
    result["fig15"] = cmp
    print("Fig. 15 SAS-off, 1g at h = 9144 m (flap on schedule)")
    print(" alpha   V m/s   Mach  lef deg  dh deg")
    for r in rows:
        print(f" {r['alpha_deg']:5.0f} {r['airspeed']:7.2f} {r['mach']:6.3f} {r['lef_deg']:8.3f}"
              f" {r['stabilator_deg']:7.3f}  flags {r['flags']}")  # fmt: skip
    print(" alpha quantity                model     Fig.15    diff      tol    verdict")
    for c in cmp:
        m = "   --   " if c["model"] is None else f"{c['model']:8.4f}"
        d = "   --   " if c["model"] is None else f"{c['model'] - c['fig15']:+8.4f}"
        print(f" {c['alpha_deg']:5.0f} {c['quantity']:22s} {m}  {c['fig15']:8.4f} {d} {c['tolerance']:7.4f}"
              f"  {'PASS' if c['pass'] else 'FAIL'}{'  (' + c['note'] + ')' if c['note'] else ''}")  # fmt: skip
    print(f" pass {sum(c['pass'] for c in cmp)} of {len(cmp)}")
    stable = all(e[0] < 0.0 for r in rows for e in r["modes"]["eigenvalues"])
    result["fig15_text_all_stable"] = stable
    print(f"text: all SAS-off lateral roots stable for alpha 5-30: {'PASS' if stable else 'FAIL'}")

    sm = f16.static_margin(doc)
    p = pl["static_margin"]
    result["static_margin"] = {"model": sm, "reference": p["value"], "tolerance": p["tolerance"],
                               "pass": abs(sm - p["value"]) <= p["tolerance"]}  # fmt: skip
    print(f"static margin: model {100 * sm:+.2f} %  TP 1538 {100 * p['value']:+.1f} %  "
          f"tol {100 * p['tolerance']:.1f}  {'PASS' if result['static_margin']['pass'] else 'FAIL'}")  # fmt: skip

    ds = pl["deep_stall_trim"]
    result["deep_stall"] = {}
    for key, c in ds["cases"].items():
        zs = f16.pitch_trim_alphas(doc, math.radians(c["delta_h_deg"]))
        stable = [z for z in zs if z["stable"]]
        near = min(stable, key=lambda z: abs(z["alpha_deg"] - c["alpha_deg"])) if stable else None
        ok = near is not None and abs(near["alpha_deg"] - c["alpha_deg"]) <= ds["tolerance_deg"]
        result["deep_stall"][key] = {"zeros": zs, "model": near, "reference": c["alpha_deg"], "pass": ok}
        print(f"deep stall {key}: zeros {[(round(z['alpha_deg'], 2), z['stable']) for z in zs]}  "
              f"stable trim {near['alpha_deg'] if near else None:.2f} deg vs {c['alpha_deg']} "
              f"+- {ds['tolerance_deg']}  {'PASS' if ok else 'FAIL'}")  # fmt: skip

    st = f16.trim_1g_at_alpha(model, math.radians(10.0), H)
    lon = f16.longitudinal_modes(model, st)
    tel = f16.stabilator_doublet(model, st)
    result["doublet"] = {"trim_airspeed": st.trim.airspeed, "lef_deg": st.lef_deg,
                         "longitudinal_modes": lon,
                         "alpha_deg_at": {str(t): math.degrees(float(tel["alpha"][round(t / 0.005)]))
                                          for t in (0, 1, 2, 3, 4, 6, 8, 10)},
                         "flags": int(max(tel.flags))}  # fmt: skip
    print("open-loop stabilator doublet (+-1 deg, 1 s each, from t = 1 s) at alpha 10 deg, h 9144 m:")
    for md in lon:
        print(f"  {md['label']:18s} re {md['re']:+.4f} im {md['im']:+.4f} "
              f"{'t_double' if md['re'] > 0 else 't_half'} {md['t_half_or_double']:.3f} s")  # fmt: skip
    print("  alpha(t):", {k: round(v, 3) for k, v in result["doublet"]["alpha_deg_at"].items()})

    print("POST HOC diagnostics (not part of the plan):")
    for lef in (0.0, 25.0):
        pts = []
        for a_deg in (0.0, 10.0):
            al = math.radians(a_deg)
            c = f16.evaluate_buildup(doc, alpha=al, controls={
                "stabilator": 0.0, "aileron": 0.0, "rudder": 0.0, "lef": math.radians(lef),
                "speedbrake": 0.0})
            pts.append((c["Cm"], f16.lift_coefficient(c, al)))
        smf = -(pts[1][0] - pts[0][0]) / (pts[1][1] - pts[0][1])
        result.setdefault("post_hoc", {})[f"static_margin_flap_fixed_{lef:g}"] = smf
        print(f"  static margin with the flap held at {lef:g} deg (alpha 0-10): {100 * smf:+.2f} %")
    pairs = roll_spiral_pair(rows)
    result.setdefault("post_hoc", {})["roll_spiral_pair"] = pairs
    for q in pairs:
        print(f"  alpha {q['alpha_deg']:4.0f}: roll+spiral sum model {q['model_sum']:+.4f} Fig.15 {q['fig15_sum']:+.4f};"
              f" product model {q['model_product']:.5f} Fig.15 {q['fig15_product']:.5f};"
              f" disc/s^2 model {q['model_disc_over_s2']:+.3f} Fig.15 {q['fig15_disc_over_s2']:+.3f}")  # fmt: skip
        print(f"      model/Fig.15 - 1: sum {q['model_sum'] / q['fig15_sum'] - 1:+.3f}"
              f" (reading unc {q['fig15_sum_rel_reading_unc']:.3f}), product"
              f" {q['model_product'] / q['fig15_product'] - 1:+.3f}"
              f" (reading unc {q['fig15_product_rel_reading_unc']:.3f}); disc/s^2 of model s with"
              f" Fig.15 P {q['disc_model_sum_fig15_product']:+.3f}, of Fig.15 s with model P"
              f" {q['disc_fig15_sum_model_product']:+.3f}")  # fmt: skip
    sens = roll_spiral_sensitivity(model)
    result["post_hoc"]["roll_spiral_sensitivity"] = sens
    for q in sens:
        print(f"  alpha {q['alpha_deg']:4.0f} roll/spiral pair (re, im): base {q['base']}")
        for k in ("beta_pm2", "beta_pm4", "beta_pm5", "ixz_dropped"):
            print(f"      {k:12s} {[[round(x, 5) for x in e] for e in q[k]]}")
    if a.json:
        a.json.write_text(json.dumps(result, indent=1, default=float) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
