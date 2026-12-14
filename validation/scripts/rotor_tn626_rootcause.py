"""Root-cause study for the rotor element's NACA TN 626 thrust excess (issue #177).

The uniform-inflow rotor element (crates/aeroforge-dynamics/src/rotor.rs) overpredicts the
static thrust of the TN 626 rotors (Knight & Hefner 1937) at low collective on the 4- and
5-bladed rotors. The issue names three candidate causes: tip loss, the inflow model, and the
section lift curve at Re ≈ 2.4e5. This script evaluates each candidate correction with the same
a-priori inputs as ``rotor_naca_tn626.py`` (nothing fitted) and with the same pre-registered
thrust band, |C_T,model/C_T,meas − 1| ≤ 0.12 for 4° ≤ θ ≤ 10°:

``uniform``
    the element's closed form, C_T = (σa/2)(θ/3 − λ/2), λ = √(C_T/2).
``annular_prandtl``
    blade-element momentum theory solved per annulus, linear lift, Prandtl's tip-loss
    function F = (2/π) arccos(exp(−f)), f = (N_b/2)(1 − r)/λ(r) (hover: rφ = λ), with the
    annulus balance 4Fλ²r = (σ/2) c_l(θ − λ/r) r².
``annular_section``
    the same without tip loss, with c_l(α) interpolated in TN 626 Table VI (NACA 0015,
    Re = 242 000, the rotor's own section data).
``annular_section_prandtl``
    both.
``uniform_B_full_disk`` / ``uniform_B_effective_disk``
    the uniform-inflow closed form integrated to r = B with Prandtl's approximation
    B = 1 − √(2C_T)/N_b: C_T = (σa/2)(θB³/3 − λB²/2), with the inflow from momentum over the
    whole disk (λ = √(C_T/2)) or over the effective disk B²A (λ = √(C_T/2)/B).

It also records one sensitivity that is not a candidate with an a-priori input:

``kappa_inflow``
    the induced-power factor κ applied to the thrust inflow too, λ = κ√(C_T/2), so that
    C_T = (σa/2)(θ/3 − κ√(C_T/2)/2) and, with the induced power T·v_i (κ counted once),
    C_Q = κ C_T √(C_T/2) + σ c_d0/8, for κ = 1.05, 1.10, 1.15 and 1.20 against the thrust band
    and the torque band 0.70 ≤ C_Q,model/C_Q,meas ≤ 1.05 of ``rotor_naca_tn626.py``. The element
    uses κ in the power only. No κ is chosen here: the values only show the sensitivity.

Formulas: Prandtl's tip-loss function and its approximation B are the standard forms given in
J. G. Leishman, *Principles of Helicopter Aerodynamics*, 2nd ed. (2006), ch. 3 (SOURCES.md
[LEISHMAN2006]). The annular solver is checked against the closed form of the ideally twisted
blade (θ = θ_t/r gives uniform inflow, λ = (σa/16)(√(1 + 32θ_t/(σa)) − 1)).

Run (writes ``validation/results/rotor-tn626-rootcause.json``)::

    uv run python validation/scripts/rotor_tn626_rootcause.py
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rotor_naca_tn626 as RT

OUT = RT.ROOT / "validation" / "results" / "rotor-tn626-rootcause.json"
A = RT.KH_LIFT_SLOPE
N_ANNULI = 400
TABLES = ("table_I", "table_II", "table_III", "table_IV")


def _bisect(f: Callable[[float], float], lo: float, hi: float, n: int = 200) -> float:
    flo = f(lo)
    for _ in range(n):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
        if hi - lo <= 1e-16 * max(1.0, abs(hi)):
            break
    return 0.5 * (lo + hi)


def section_curve() -> Callable[[float], float]:
    """c_l(α) of NACA 0015 at Re = 242 000, linear interpolation in TN 626 Table VI."""
    t6 = np.array(RT.load_tn626()["section_data"]["table_VI"])[::-1]
    al, cl = np.radians(t6[:, 0]), t6[:, 1]
    return lambda a: float(np.interp(a, al, cl))


def linear_lift(a: float) -> float:
    return A * a


def prandtl_f(r: float, lam: float, blades: int) -> float:
    """Prandtl's tip-loss function in hover (inflow angle φ = λ/r)."""
    f = 0.5 * blades * (1.0 - r) / lam
    return 2.0 / math.pi * math.acos(math.exp(-f))


def annular(
    theta: Callable[[float], float],
    sigma: float,
    blades: int,
    cl: Callable[[float], float],
    tip_loss: bool,
    n: int = N_ANNULI,
) -> tuple[float, np.ndarray]:
    """Hover BEMT per annulus (midpoint rule on n annuli of 0 < r < 1): (C_T, λ(r))."""
    rs = (np.arange(n) + 0.5) / n
    lams = np.empty(n)
    ct = 0.0
    for i, r in enumerate(rs):
        th = theta(r)

        def resid(lam: float, r: float = r, th: float = th) -> float:
            f = prandtl_f(r, lam, blades) if tip_loss else 1.0
            return 4.0 * f * lam * lam * r - 0.5 * sigma * cl(th - lam / r) * r * r

        lam = _bisect(resid, 1e-12, max(th * r, 1e-6) + 0.5)
        lams[i] = lam
        ct += 0.5 * sigma * cl(th - lam / r) * r * r / n
    return ct, lams


def uniform(theta: float, sigma: float) -> float:
    k = 0.5 * sigma * A
    return _bisect(lambda c: c - k * (theta / 3.0 - 0.5 * math.sqrt(c / 2.0)), 1e-14, 1.0)


def uniform_b(theta: float, sigma: float, blades: int, effective_disk: bool) -> float:
    k = 0.5 * sigma * A

    def resid(c: float) -> float:
        b = 1.0 - math.sqrt(2.0 * c) / blades
        lam = math.sqrt(c / 2.0) / (b if effective_disk else 1.0)
        return c - k * (theta * b**3 / 3.0 - 0.5 * lam * b * b)

    return _bisect(resid, 1e-14, 0.1)


KAPPAS = (1.05, 1.10, 1.15, 1.20)


def kappa_inflow(theta: float, sigma: float, kappa: float) -> tuple[float, float]:
    """Hover (C_T, C_Q) with λ = κ√(C_T/2) in the blade-element thrust and P_i = T·v_i."""
    k = 0.5 * sigma * A
    ct = _bisect(lambda c: c - k * (theta / 3.0 - 0.5 * kappa * math.sqrt(c / 2.0)), 1e-14, 1.0)
    return ct, kappa * ct * math.sqrt(ct / 2.0) + sigma * RT.KH_CD0 / 8.0


def model_ct(name: str, theta: float, sigma: float, blades: int) -> float:
    const = lambda r: theta  # noqa: E731 - untwisted blade
    if name == "uniform":
        return uniform(theta, sigma)
    if name == "annular_prandtl":
        return annular(const, sigma, blades, linear_lift, True)[0]
    if name == "annular_section":
        return annular(const, sigma, blades, section_curve(), False)[0]
    if name == "annular_section_prandtl":
        return annular(const, sigma, blades, section_curve(), True)[0]
    if name == "uniform_B_full_disk":
        return uniform_b(theta, sigma, blades, False)
    if name == "uniform_B_effective_disk":
        return uniform_b(theta, sigma, blades, True)
    raise ValueError(name)


MODELS = (
    "uniform",
    "annular_prandtl",
    "annular_section",
    "annular_section_prandtl",
    "uniform_B_full_disk",
    "uniform_B_effective_disk",
)


def rows() -> list[dict[str, Any]]:
    """Every TN 626 row with θ > 0: θ, N_b, σ (= N_b c/(πR)), θ/σ, measured C_T (modern)."""
    d = RT.load_tn626()["static_thrust_tables"]
    out = []
    for key in TABLES:
        nb = d[key]["blades"]
        sigma = nb * RT.KH_CHORD / (math.pi * RT.KH_RADIUS)
        for r in d[key]["rows"]:
            if r[0] <= 0:
                continue
            th = math.radians(r[0])
            out.append(
                {
                    "table": key,
                    "blades": nb,
                    "sigma": sigma,
                    "theta_deg": r[0],
                    "theta_over_sigma": th / sigma,
                    "ct_meas": r[1] / 2.0,
                    "cq_meas": r[2] / 2.0,
                    "asserted": RT.R1_THETA_MIN <= r[0] <= RT.R1_THETA_MAX,
                }
            )
    return out


def run() -> dict[str, Any]:
    rs = rows()
    summary = {}
    for m in MODELS:
        for r in rs:
            r[m] = model_ct(m, math.radians(r["theta_deg"]), r["sigma"], r["blades"]) / r["ct_meas"]
        asserted = [r for r in rs if r["asserted"]]
        out = [r for r in asserted if abs(r[m] - 1.0) > RT.R1_CT_TOL]
        summary[m] = {
            "max_abs_dev": max(abs(r[m] - 1.0) for r in asserted),
            "n_outside": len(out),
            "outside": [(r["blades"], r["theta_deg"], round(float(r[m]), 3)) for r in out],
        }
    sens = {}
    for kap in KAPPAS:
        ct_out, cq_out, dev = [], [], 0.0
        for r in rs:
            ct, cq = kappa_inflow(math.radians(r["theta_deg"]), r["sigma"], kap)
            rt, rq = ct / r["ct_meas"], cq / r["cq_meas"]
            r[f"kappa_inflow_{kap:.2f}"] = (rt, rq)
            if not r["asserted"]:
                continue
            dev = max(dev, abs(rt - 1.0))
            if abs(rt - 1.0) > RT.R1_CT_TOL:
                ct_out.append((r["blades"], r["theta_deg"], round(rt, 3)))
            if not RT.R1_CQ_BAND[0] <= rq <= RT.R1_CQ_BAND[1]:
                cq_out.append((r["blades"], r["theta_deg"], round(rq, 3)))
        sens[f"{kap:.2f}"] = {
            "ct_max_abs_dev": dev,
            "ct_outside": ct_out,
            "cq_outside": cq_out,
        }
    return {
        "ct_tol": RT.R1_CT_TOL,
        "cq_band": RT.R1_CQ_BAND,
        "n_annuli": N_ANNULI,
        "summary": summary,
        "kappa_inflow": sens,
        "rows": rs,
    }


def main() -> int:
    res = run()
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    for m, s in res["summary"].items():
        print(
            f"{m:26s} max|ratio-1| {s['max_abs_dev']:.3f}  outside {s['n_outside']}: {s['outside']}"
        )
    for k, s in res["kappa_inflow"].items():
        print(
            f"kappa_inflow {k}  C_T max|ratio-1| {s['ct_max_abs_dev']:.3f} outside "
            f"{s['ct_outside']}  C_Q outside {s['cq_outside']}"
        )
    print("\nθ/σ   N  θ   ratio(uniform)")
    for r in sorted(res["rows"], key=lambda r: r["theta_over_sigma"]):
        print(
            f"{r['theta_over_sigma']:5.2f} {r['blades']} {r['theta_deg']:3.0f}  {r['uniform']:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
