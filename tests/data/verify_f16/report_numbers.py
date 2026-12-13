"""Print the numbers in Part 2 of validation/reports/f16-verification.md (V3-V8 tables).

Run from the repository root:

    uv run python tests/data/verify_f16/report_numbers.py

Reads only committed data (the verifier's digitisation, the repository's digitisation and
case files) and calls the verifier's code (tests/_verify_f16_*.py) and the repository's API.

The report records the repository's Fig. 15 reading as it was when verified. Since the FV-3 fix
(2026-12-12) that reading is kept as ``value_uncorrected`` in the repository's file, and this
script uses it, so the report's numbers still reproduce. The FV-3 section also prints the
corrected reading's differences.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests"))

import _verify_f16_flight as vf  # noqa: E402

from aeroforge.reference import f16_tp1538 as f16  # noqa: E402

ALPHAS = (5, 10, 15, 20, 25, 30)
TOL = {"dutch_roll.period": (0.05, 0.0), "dutch_roll.inv_t_half": (0.10, 0.02),
       "roll.inv_t_half": (0.10, 0.05), "spiral.inv_t_half": (0.20, 0.02)}  # fmt: skip
LN2 = math.log(2.0)


def repo_value(point: dict) -> float:
    """The repository's reading as verified (before the FV-3 deskew)."""
    return point.get("value_uncorrected", point["value"])


def srt(e):
    return sorted(e, key=lambda z: (round(z.real, 6), z.imag))


def modes(e) -> dict:
    c = vf.classify(np.asarray(e))
    out = {
        "dutch_roll.period": c["dutch_roll"]["period"],
        "dutch_roll.inv_t_half": c["dutch_roll"]["inv_t_half"],
    }
    if "roll" in c:
        out["roll.inv_t_half"] = c["roll"]["inv_t_half"]
        out["spiral.inv_t_half"] = c["spiral"]["inv_t_half"]
    else:
        out["pair"] = (c["roll_spiral_pair"]["re"], c["roll_spiral_pair"]["im"])
    return out


def main() -> None:
    dig = json.loads((ROOT / "tests/data/verify_f16/fig_digitisation.json").read_text())["panels"]
    rdig = json.loads(
        (ROOT / "data/reference/f16-tp1538/fig15-sas-off.digitised.json").read_text()
    )["panels"]
    model = f16.dynamics_model()
    print("== V3 trims (verifier | repository)")
    eig = {}
    for al in ALPHAS:
        tr = vf.trim_1g(al)
        st = f16.trim_1g_at_alpha(model, math.radians(al), 9144.0)
        rdh = math.degrees(st.trim.controls["stabilator"])
        rep = np.array([complex(*z) for z in f16.lateral_modes(model, st)["eigenvalues"]])
        mine = vf.lateral_eigs(tr)
        eig[al] = (tr, mine, rep)
        print(f"a {al:2d}  V {tr.v:.4f} | {st.spec['airspeed']:.4f} (rel {abs(tr.v / st.spec['airspeed'] - 1):.1e})"
              f"  dh {tr.dh:+.4f} | {rdh:+.4f}  lef {tr.lef:.4f} | {st.lef_deg:.4f}  M {tr.mach:.3f}"
              f"  T/W {tr.thrust / (vf.MASS * vf.G0):.4f}  residual {vf.residual(tr):.1e}")  # fmt: skip
    print("== V4 lateral roots (verifier), max |d lambda| vs repository")
    for al in ALPHAS:
        tr, mine, rep = eig[al]
        d = max(abs(a - b) for a, b in zip(srt(mine), srt(rep), strict=True))
        print(
            f"a {al:2d}  "
            + "  ".join(f"{z.real:+.5f}{z.imag:+.5f}j" for z in srt(mine))
            + f"   max|d| {d:.1e}"
        )
    print("== V5 Fig. 15 (verifier's reading): ref, tol, model, verdict; repository reading")
    npass = 0
    for q, (rel, floor) in TOL.items():
        for p, rp in zip(dig[q]["points"], rdig[q]["points"], strict=True):
            al = int(p["alpha_nominal"])
            tol = max(rel * abs(p["value"]), floor) + dig[q]["u_read"]
            m = modes(eig[al][1]).get(q)
            ok = m is not None and abs(m - p["value"]) <= tol
            npass += ok
            ms = f"{m:.4f}" if m is not None else "  --  "
            print(f"{q:22s} a {al:2d}  ref {p['value']:.4f} (local axis {p['value_local_axis']:.4f})"
                  f"  tol {tol:.4f}  model {ms}  {'PASS' if ok else 'FAIL'}   repo reading {repo_value(rp):.4f}")  # fmt: skip
    print(f"pass {npass} of 24")
    print("== V6 Cm zeros, lef 25")
    for dh in (-25.0, 25.0):
        print(f"dh {dh:+.0f}: {[(round(a, 4), s) for a, s in vf.cm_zeros(dh)]}")
    print("== V7 static margin and Fig. 9/10 checks")
    for m in ("schedule", "0", "25"):
        print(f"SM {m}: {vf.static_margin(m):.4%}")
    sched = lambda a: min(max(1.38 * a + 1.45, 0.0), 25.0)  # noqa: E731
    states = {"schedule": sched, "lef 0": lambda a: 0.0, "lef 25": lambda a: 25.0}
    for panel, idx in (("fig10.cm_dh0", 0), ("fig9.cl", 1)):
        for k, f in states.items():
            r = [
                vf.cm_cl(p["alpha_nominal"], f(p["alpha_nominal"]))[idx] - p["value"]
                for p in dig[panel]["points"]
            ]
            print(f"{panel} {k:8s} RMS {np.sqrt(np.mean(np.square(r))):.4f}  (u_read {dig[panel]['u_read']:.4f})"
                  f"  residuals {np.round(r, 4).tolist()}")  # fmt: skip
    f10 = {p["alpha_nominal"]: p["value"] for p in dig["fig10.cm_dh0"]["points"]}
    f9 = {p["alpha_nominal"]: p["value"] for p in dig["fig9.cl"]["points"]}
    f9[0.0] = dig["fig9.cl"]["alpha0_by_extents"]["value"]
    print(
        f"Fig. 10 Cm(0) {f10[0.0]:.4f} Cm(10) {f10[10.0]:.4f}; Fig. 9 CL(0) {f9[0.0]:.4f} CL(10) {f9[10.0]:.4f}"
    )
    print("== V8 roll/spiral pair: sum s, product p, (s^2-4p)/s^2")
    for al in ALPHAS:
        tr, mine, _ = eig[al]
        im_max = max(abs(z.imag) for z in mine)
        rs = [z for z in mine if abs(abs(z.imag) - im_max) > 1e-9]
        s, p = sum(rs).real, (rs[0] * rs[1]).real
        for who, d in (("verifier", dig), ("repo", None)):
            if d is None:
                roll = next(
                    repo_value(x) for x in rdig["roll.inv_t_half"]["points"] if x["alpha_deg"] == al
                )
                spir = next(
                    repo_value(x)
                    for x in rdig["spiral.inv_t_half"]["points"]
                    if x["alpha_deg"] == al
                )
            else:
                roll = next(
                    x["value"] for x in d["roll.inv_t_half"]["points"] if x["alpha_nominal"] == al
                )
                spir = next(
                    x["value"] for x in d["spiral.inv_t_half"]["points"] if x["alpha_nominal"] == al
                )
            lr, ls = -roll * LN2, -spir * LN2
            sf, pf = lr + ls, lr * ls
            print(f"a {al:2d} model s {s:+.4f} p {p:.5f} disc {(s * s - 4 * p) / s**2:+.3f} | Fig.15 ({who:8s})"
                  f" s {sf:+.4f} p {pf:.5f} disc {(sf * sf - 4 * pf) / sf**2:+.3f}  s ratio {s / sf:.3f}"
                  f" p ratio {p / pf:.3f}")  # fmt: skip
    for al in (25, 30):
        tr = eig[al][0]
        cases = {
            "base": eig[al][1],
            "(a) L=W": vf.lateral_eigs(vf.trim_1g(al, thrust_in_lift=False)),
            "(b) beta +-4": np.linalg.eigvals(
                vf.stability_lateral(tr, beta_step=math.radians(4.0))
            ),
            "(c) Ixz=0": vf.lateral_eigs(tr, ixz=0.0),
            "(d) stab axes": np.linalg.eigvals(vf.stability_lateral(tr)),
            "(e) lef 0": vf.lateral_eigs(vf.trim_1g(al, lef_fixed=0.0)),
            "(e) lef 25": vf.lateral_eigs(vf.trim_1g(al, lef_fixed=25.0)),
        }
        for k, e in cases.items():
            m = modes(e)
            pr = m.get("pair")
            print(f"a {al} {k:14s} roll/spiral pair {pr[0]:+.5f} +- {pr[1]:.5f}j  DR P {m['dutch_roll.period']:.4f}"
                  f" 1/t {m['dutch_roll.inv_t_half']:.4f}")  # fmt: skip
        d = max(
            abs(a - b) for a, b in zip(srt(cases["(d) stab axes"]), srt(cases["base"]), strict=True)
        )
        print(f"a {al} (d) stability axes vs body: max |d lambda| {d:.1e}")
    print("== FV-3 raw-render axis tilt (px per 1000 px) and repository-minus-verifier differences")
    for q in TOL:
        diffs = [
            repo_value(a) - b["value_local_axis"]
            for a, b in zip(rdig[q]["points"], dig[q]["points"], strict=True)
        ]
        print(
            f"{q:22s} tilt {dig[q]['raw_render_axis_tilt_px_per_1000']:+.2f}  diffs {np.round(diffs, 4).tolist()}"
        )
        if "value_uncorrected" in rdig[q]["points"][0]:
            fixed = [
                a["value"] - b["value_local_axis"]
                for a, b in zip(rdig[q]["points"], dig[q]["points"], strict=True)
            ]
            print(
                f"{'':22s} after the FV-3 fix (corrected reading): diffs {np.round(fixed, 4).tolist()}"
            )


if __name__ == "__main__":
    main()
