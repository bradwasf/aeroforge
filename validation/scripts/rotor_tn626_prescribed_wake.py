"""Prescribed-wake hover inflow against NACA TN 626 (issue #177).

The uniform-inflow rotor element overpredicts the static thrust of the TN 626 rotors (Knight &
Hefner 1937) at low θ/σ. TN 626 lists the assumptions of its own analysis (PDF p. 5, printed
p. 3): "the number of blades may be taken as infinite", tip effects "may be neglected" and "the
slipstream contraction may be neglected". Its induced-velocity result is "identical with the
result obtainable by the use of the momentum equation" (PDF p. 9, printed p. 7). On PDF p. 22
(printed p. 20) it names the neglected contraction as the only assumption that "might account
for the thrust and torque discrepancies", adding that "further study is required".

This script tests the model that restores what TN 626 neglected, with geometry taken from
measurements of other rotors (nothing from TN 626): a lifting line per blade whose trailed
vortex filaments follow Landgrebe's generalized hover tip-vortex geometry, which has a finite
number of blades, a slow descent until the next blade passes, and radial contraction.

Model (fixed before any comparison with TN 626)
------------------------------------------------
* Each of the N_b blades is a lifting line on its radial quarter-chord line, 0 ≤ r ≤ 1 (the
  same span as the element), with N_R panels on a full-cosine spacing. Section lift is linear,
  c_l = a(θ − λ(r)/r), a = 5.75 /rad, small angles. The inputs are the same as the element's:
  a = 5.75, c_d0 = 0.0113, TN 626 geometry.
* Circulation Γ = ½ c (Ω r R) c_l. Every panel edge trails a filament of strength
  Γ_inboard − Γ_outboard, so the tip edge trails the tip vortex.
* Wake geometry: Landgrebe's tip-vortex trajectory, written in A. J. Landgrebe, "The Wake
  Geometry of a Hovering Helicopter Rotor and Its Influence on Rotor Performance", JAHS 17(4),
  1972, and restated with equations in M. Ramasamy, N. P. Gold and M. J. Bhagwat, "Rotor Hover
  Performance and Flowfield Measurements with Untwisted and Highly-twisted Blades", 36th
  European Rotorcraft Forum, 2010, paper 836 (NASA Ames; PDF p. 10, eqs. 1–3):

      z/R = k1 ψ_w                                 for 0 ≤ ψ_w ≤ 2π/N_b
      z/R = k1 (2π/N_b) + k2 (ψ_w − 2π/N_b)        for ψ_w ≥ 2π/N_b
      r/R = A + (1 − A) exp(−γ ψ_w)
      k1 = −0.25 (C_T/σ + 0.001 θ_tw),  k2 = −(1.41 + 0.0141 θ_tw) √(C_T/2),
      γ = 0.145 + 27 C_T,  A = 0.78

  (θ_tw = 0 here: the TN 626 blades are untwisted.) Ramasamy et al. find that for their
  untwisted blades "both models [Landgrebe, Kocurek-Tangler] produced identical results and
  showed a relatively good correlation with the measurements" of k1 and k2 over
  C_T = 0.0013–0.0076 (PDF p. 11, Fig. 12).
  Every trailed filament follows the same axial law, and its radius contracts in the same
  ratio as the tip vortex (r = r_shed (A + (1 − A) e^(−γψ_w))). Landgrebe's separate
  inboard-sheet geometry was not available to read and is not used. The wake is truncated at
  60 revolutions (5° steps for the first 4 revolutions, then 20°); vertex radii are scaled so
  that each polygonal turn encloses the area of the circle it replaces.
* Vortex filaments are straight segments with a Vatistas n = 2 core of radius R_CORE_C chords.
* The bound vortices of the other blades are included. C_T enters the geometry, so C_T is
  solved by bisection on C_T,lifting-line(geometry(C_T)) − C_T.
* Thrust C_T = (σ/2)∫c_l r² dr; torque C_Q = (σ/2)∫c_l (λ/r) r³ dr + σ c_d0/8 (induced plus the
  element's profile term; κ does not appear: the induced power comes from the inflow).

Pre-registered acceptance criterion (the bands of rotor_naca_tn626.py)
---------------------------------------------------------------------
For the 19 points 4° ≤ θ ≤ 10°:
* thrust |C_T,model/C_T,meas − 1| ≤ 0.12;
* torque 0.70 ≤ C_Q,model/C_Q,meas ≤ 1.05;
* robustness: C_T changes by less than 2 % at every point when the core radius is halved or
  doubled (0.05 c, 0.2 c), and by less than 0.5 % when N_R is doubled and the wake steps are
  halved (checked at the 2- and 5-bladed rotors at 4° and 10°).
A model that misses any of these leaves the TN 626 xfails in place.

Outcome (recorded after the run; the pre-registration above is unchanged)
--------------------------------------------------------------------------
The model fails. It overpredicts thrust far more than the uniform-inflow element: 17 of the 19
points are outside the band, the worst is the 5-bladed rotor at 4° (1.676), the same rotor's
torque at 4° is 1.155, and the core sensitivity is 2.7 % (limit 2 %). Discretization
convergence is 0.45 % (limit 0.5 %). Two diagnostics (``DIAGNOSTICS``; added after the run,
not candidates) locate the cause:

* ``rigid_momentum``: the same lifting line with a rigid helical wake descending at the
  momentum inflow √(C_T/2) and no contraction (finite blades, TN 626's own wake picture)
  reproduces the element's pattern: 2 points outside (4 blades at 4°: 1.123; 5 blades at 4°:
  1.172).
* ``landgrebe_no_contraction``: Landgrebe's axial law without contraction already raises the
  5-bladed rotor at 4° to 1.377, and the contraction takes it to 1.676.

Landgrebe's slow descent before the first blade passage (k1 = −0.25 C_T/σ, about a quarter of
the momentum rate at these loadings) and the contraction of the wake inboard of the tip both
reduce the inflow at the outer blade, where most of the thrust is produced. On these
untwisted rotors the measured wake geometry of other rotors therefore moves the prediction
away from the TN 626 data, not toward it.

Run (writes ``validation/results/rotor-tn626-prescribed-wake.json``)::

    uv run python validation/scripts/rotor_tn626_prescribed_wake.py
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rotor_naca_tn626 as RT
import rotor_tn626_rootcause as RC

OUT = RT.ROOT / "validation" / "results" / "rotor-tn626-prescribed-wake.json"
A_SLOPE = RT.KH_LIFT_SLOPE
CHORD_R = RT.KH_CHORD / RT.KH_RADIUS  # c/R = 1/15

# Landgrebe generalized hover wake (Ramasamy, Gold & Bhagwat 2010, PDF p. 10, eqs. 1–3)
LG_A = 0.78


@dataclass(frozen=True)
class Numerics:
    n_r: int = 40
    dpsi_near: float = math.radians(5.0)
    n_rev_near: int = 4
    dpsi_far: float = math.radians(20.0)
    n_rev_far: int = 60
    core_c: float = 0.1  # Vatistas n = 2 core radius, in chords


BASE = Numerics()


@dataclass(frozen=True)
class Wake:
    """Trajectory of a trailed filament: z(ψ_w) (shared by every filament) and the contraction
    ratio ρ(ψ_w), so that a filament shed at r has radius r ρ(ψ_w)."""

    z: Callable[[np.ndarray], np.ndarray]
    ratio: Callable[[np.ndarray], np.ndarray]


def landgrebe(ct: float, sigma: float, blades: int, twist_deg: float = 0.0) -> Wake:
    k1 = -0.25 * (ct / sigma + 0.001 * twist_deg)
    k2 = -(1.41 + 0.0141 * twist_deg) * math.sqrt(ct / 2.0)
    gam = 0.145 + 27.0 * ct
    psi_b = 2.0 * math.pi / blades

    def z(psi: np.ndarray) -> np.ndarray:
        return np.where(psi <= psi_b, k1 * psi, k1 * psi_b + k2 * (psi - psi_b))

    def ratio(psi: np.ndarray) -> np.ndarray:
        return LG_A + (1.0 - LG_A) * np.exp(-gam * psi)

    return Wake(z, ratio)


def rigid(descent_per_rad: float) -> Wake:
    """Undistorted helical wake: no contraction, constant descent (verification only)."""
    return Wake(lambda psi: -descent_per_rad * psi, lambda psi: np.ones_like(psi))


def wake_ages(num: Numerics) -> np.ndarray:
    near = np.arange(0.0, num.n_rev_near * 2 * math.pi + 1e-12, num.dpsi_near)
    far = np.arange(near[-1] + num.dpsi_far, num.n_rev_far * 2 * math.pi + 1e-12, num.dpsi_far)
    return np.concatenate([near, far])


def stations(num: Numerics) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Panel edges, control points (panel midpoints in the cosine parameter), panel widths."""
    t = np.linspace(0.0, math.pi, num.n_r + 1)
    edges = 0.5 * (1.0 - np.cos(t))
    tm = 0.5 * (t[:-1] + t[1:])
    ctrl = 0.5 * (1.0 - np.cos(tm))
    return edges, ctrl, np.diff(edges)


def segment_vz(x: np.ndarray, p1: np.ndarray, p2: np.ndarray, core: float) -> np.ndarray:
    """Axial (z) velocity at points ``x`` (n, 3) induced by unit-circulation straight segments
    p1 → p2 (m, 3); Biot-Savart with a Vatistas n = 2 core of radius ``core``. Shape (n, m)."""
    r1 = x[:, None, :] - p1[None, :, :]
    r2 = x[:, None, :] - p2[None, :, :]
    r0 = p2 - p1
    cr = np.cross(r1, r2)
    cr2 = np.einsum("nmk,nmk->nm", cr, cr)
    n1 = np.linalg.norm(r1, axis=2)
    n2 = np.linalg.norm(r2, axis=2)
    l2 = np.einsum("mk,mk->m", r0, r0)[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        dot = np.einsum("mk,nmk->nm", r0, r1 / n1[..., None] - r2 / n2[..., None])
        h2 = cr2 / l2  # squared distance to the segment's line
        k = h2 / np.sqrt(core**4 + h2 * h2) if core > 0 else 1.0  # h²/√(r_c⁴ + h⁴)
        v = np.where(cr2 > 1e-300, cr[..., 2] / cr2 * dot * k, 0.0)
    return v / (4.0 * math.pi)


def influence(
    wake: Wake, blades: int, num: Numerics, chord_r: float = CHORD_R
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Matrix M with λ = M Γ̂ (λ positive down, Γ̂ = Γ/(ΩR²)) at the control points of blade 0,
    from the trailed filaments of all blades and the bound vortices of the other blades."""
    edges, ctrl, dr = stations(num)
    n = len(ctrl)
    x = np.column_stack([ctrl, np.zeros(n), np.zeros(n)])
    psi = wake_ages(num)
    zs, rho = wake.z(psi), wake.ratio(psi)
    # straight chords of an arc enclose less area than the arc: scale each vertex radius so
    # that the polygon encloses the circle's area (far field of a ring ∝ its area)
    step = np.diff(psi, prepend=0.0)
    step[0] = step[1]
    rho = rho * np.sqrt(step / np.sin(step))
    core = num.core_c * chord_r
    w_edge = np.zeros((n, n + 1))  # unit strength trailer at each edge, all blades
    m_bound = np.zeros((n, n))
    for k in range(blades):
        psik = 2.0 * math.pi * k / blades
        az = psik - psi
        for e, re in enumerate(edges):
            pts = np.column_stack([re * rho * np.cos(az), re * rho * np.sin(az), zs])
            # trailer from the blade into the wake (direction of increasing wake age)
            w_edge[:, e] += segment_vz(x, pts[:-1], pts[1:], core).sum(axis=1)
        if k > 0:
            c, s = math.cos(psik), math.sin(psik)
            p1 = np.column_stack([edges[:-1] * c, edges[:-1] * s, np.zeros(n)])
            p2 = np.column_stack([edges[1:] * c, edges[1:] * s, np.zeros(n)])
            m_bound += segment_vz(x, p1, p2, core)
    # trailer strengths g = D Γ̂: g_0 = −Γ_0, g_e = Γ_{e−1} − Γ_e, g_N = Γ_{N−1}
    d = np.zeros((n + 1, n))
    for e in range(n + 1):
        if e - 1 >= 0:
            d[e, e - 1] += 1.0
        if e < n:
            d[e, e] -= 1.0
    m = -(w_edge @ d + m_bound)  # λ = −v_z
    return m, edges, ctrl, dr


def lifting_line(
    theta: Callable[[np.ndarray], np.ndarray],
    sigma: float,
    blades: int,
    wake: Wake,
    num: Numerics = BASE,
    lift_slope: float = A_SLOPE,
) -> dict[str, Any]:
    """Solve Γ̂ = ½(c/R) r a(θ − λ/r), λ = M Γ̂, for a fixed wake; return C_T, C_Q,i, λ(r)."""
    chord_r = sigma * math.pi / blades
    m, edges, r, dr = influence(wake, blades, num, chord_r)
    q = 0.5 * chord_r * lift_slope
    lhs = np.eye(len(r)) + q * m
    gam = np.linalg.solve(lhs, q * r * theta(r))
    lam = m @ gam
    ct = blades / math.pi * float(np.sum(r * gam * dr))
    # induced torque: (σ/2)∫c_l (λ/r) r³ dr = (N_b/π)∫Γ̂ λ r dr
    cqi = blades / math.pi * float(np.sum(gam * lam * r * dr))
    return {"ct": ct, "cq_induced": cqi, "r": r, "lam": lam, "gamma": gam, "edges": edges}


def solve_ct(
    theta: Callable[[np.ndarray], np.ndarray],
    sigma: float,
    blades: int,
    wake_of_ct: Callable[[float], Wake],
    num: Numerics = BASE,
    tol: float = 1e-7,
) -> dict[str, Any]:
    """C_T consistent with the wake geometry it sets: secant iteration on
    g(C) = C_T,LL(wake(C)) − C, started from the uniform-momentum value of the mean pitch."""
    th75 = float(theta(np.array([0.75]))[0])
    c0 = RC._bisect(
        lambda c: c - 0.5 * sigma * A_SLOPE * (th75 / 3.0 - 0.5 * math.sqrt(c / 2.0)), 1e-14, 1.0
    )
    res0 = lifting_line(theta, sigma, blades, wake_of_ct(c0), num)
    c1 = res0["ct"]
    g0 = c1 - c0
    res = res0
    for _ in range(40):
        res = lifting_line(theta, sigma, blades, wake_of_ct(c1), num)
        g1 = res["ct"] - c1
        if abs(g1) <= tol * c1:
            res["ct_geometry"] = c1
            return res
        c2 = c1 - g1 * (c1 - c0) / (g1 - g0) if g1 != g0 else res["ct"]
        c0, g0, c1 = c1, g1, max(c2, 1e-8)
    raise RuntimeError("C_T iteration did not converge")


def pw_point(theta_deg: float, blades: int, num: Numerics = BASE) -> dict[str, float]:
    sigma = blades * RT.KH_CHORD / (math.pi * RT.KH_RADIUS)
    th = math.radians(theta_deg)
    res = solve_ct(
        lambda r: np.full_like(r, th), sigma, blades, lambda c: landgrebe(c, sigma, blades), num
    )
    return {
        "ct": res["ct"],
        "cq": res["cq_induced"] + sigma * RT.KH_CD0 / 8.0,
        "ct_geometry": res["ct_geometry"],
    }


CONVERGENCE_POINTS = (("table_I", 4.0), ("table_I", 10.0), ("table_IV", 4.0), ("table_IV", 10.0))
FINE = replace(BASE, n_r=80, dpsi_near=math.radians(2.5), dpsi_far=math.radians(7.5))
CORE_LO = replace(BASE, core_c=0.05)
CORE_HI = replace(BASE, core_c=0.2)
CORE_TOL = 0.02
CONV_TOL = 0.005


def _no_contraction(ct: float, sigma: float, blades: int) -> Wake:
    w = landgrebe(ct, sigma, blades)
    return Wake(w.z, lambda psi: np.ones_like(psi))


#: Post-hoc diagnostics (not candidates): which part of the wake geometry moves the result.
DIAGNOSTICS: dict[str, Callable[[float, float, int], Wake]] = {
    "rigid_momentum": lambda ct, sigma, blades: rigid(math.sqrt(ct / 2.0)),
    "landgrebe_no_contraction": _no_contraction,
}


def diagnostic_ct(name: str, theta_deg: float, blades: int) -> float:
    sigma = blades * RT.KH_CHORD / (math.pi * RT.KH_RADIUS)
    th = math.radians(theta_deg)
    wk = DIAGNOSTICS[name]
    return solve_ct(lambda r: np.full_like(r, th), sigma, blades, lambda c: wk(c, sigma, blades))[
        "ct"
    ]


def run() -> dict[str, Any]:
    rows = RC.rows()
    for r in rows:
        r["uniform"] = RC.uniform(math.radians(r["theta_deg"]), r["sigma"]) / r["ct_meas"]
        p = pw_point(r["theta_deg"], r["blades"])
        r["ct_model"], r["cq_model"] = p["ct"], p["cq"]
        r["ct_ratio"], r["cq_ratio"] = p["ct"] / r["ct_meas"], p["cq"] / r["cq_meas"]
        if r["asserted"]:
            lo = pw_point(r["theta_deg"], r["blades"], CORE_LO)["ct"]
            hi = pw_point(r["theta_deg"], r["blades"], CORE_HI)["ct"]
            r["core_sensitivity"] = max(abs(lo / p["ct"] - 1.0), abs(hi / p["ct"] - 1.0))
            for name in DIAGNOSTICS:
                r[name] = diagnostic_ct(name, r["theta_deg"], r["blades"]) / r["ct_meas"]
        if (r["table"], r["theta_deg"]) in CONVERGENCE_POINTS:
            r["convergence"] = abs(pw_point(r["theta_deg"], r["blades"], FINE)["ct"] / p["ct"] - 1)
    a = [r for r in rows if r["asserted"]]
    ct_out = [
        (r["blades"], r["theta_deg"], round(r["ct_ratio"], 3))
        for r in a
        if abs(r["ct_ratio"] - 1.0) > RT.R1_CT_TOL
    ]
    cq_out = [
        (r["blades"], r["theta_deg"], round(r["cq_ratio"], 3))
        for r in a
        if not RT.R1_CQ_BAND[0] <= r["cq_ratio"] <= RT.R1_CQ_BAND[1]
    ]
    core = max(r["core_sensitivity"] for r in a)
    conv = max(r["convergence"] for r in rows if "convergence" in r)
    diag = {
        name: {
            "max_abs_dev": max(abs(r[name] - 1.0) for r in a),
            "outside": [
                (r["blades"], r["theta_deg"], round(r[name], 3))
                for r in a
                if abs(r[name] - 1.0) > RT.R1_CT_TOL
            ],
        }
        for name in DIAGNOSTICS
    }
    return {
        "ct_tol": RT.R1_CT_TOL,
        "cq_band": RT.R1_CQ_BAND,
        "numerics": BASE.__dict__,
        "ct_outside": ct_out,
        "cq_outside": cq_out,
        "ct_max_abs_dev": max(abs(r["ct_ratio"] - 1.0) for r in a),
        "core_sensitivity_max": core,
        "convergence_max": conv,
        "pass": not ct_out and not cq_out and core < CORE_TOL and conv < CONV_TOL,
        "diagnostics": diag,
        "rows": rows,
    }


def main() -> int:
    res = run()
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print(f"C_T outside {res['ct_outside']}  max|ratio-1| {res['ct_max_abs_dev']:.3f}")
    print(f"C_Q outside {res['cq_outside']}")
    print(
        f"core sensitivity {res['core_sensitivity_max']:.4f}  convergence "
        f"{res['convergence_max']:.4f}  pass {res['pass']}"
    )
    for name, d in res["diagnostics"].items():
        print(f"diagnostic {name}: outside {d['outside']}  max|ratio-1| {d['max_abs_dev']:.3f}")
    print("\nθ/σ   N  θ   C_T ratio  C_Q ratio  uniform")
    for r in sorted(res["rows"], key=lambda r: r["theta_over_sigma"]):
        print(
            f"{r['theta_over_sigma']:5.2f} {r['blades']} {r['theta_deg']:3.0f}  "
            f"{r['ct_ratio']:.3f}      {r['cq_ratio']:.3f}      {r['uniform']:.3f}"
            f"{'  *' if r['asserted'] else ''}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
