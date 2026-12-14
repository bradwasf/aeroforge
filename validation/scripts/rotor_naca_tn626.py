"""Rotor element (BEMT) checks: an independent oracle (R0) and NACA TN 626 hover data (R1).

R0 compares the dynamics-core rotor element, evaluated through the public Python API (first
telemetry sample of a single-rotor model whose hub sees a prescribed air-relative velocity),
with a re-implementation of the element's documented equations written here
(docs/modules/dynamics.md §6): uniform-inflow blade-element thrust, Glauert momentum inflow,
Johnson's baseline cubic in the turbulent-wake range and the windmill-brake root, and
``P = T(V_c + κ v_i) + ρA(ΩR)³σ c_d0/8``. The oracle uses plain bisection and does not call the
element.

R1 compares the element with the static-thrust tests of Knight & Hefner, NACA TN 626 (1937),
Tables I-IV (data/reference/rotor-naca-tn626/source-data.json). Every model input is taken from
the report a priori: geometry, the section lift slope 5.75 /rad and the minimum profile drag
0.0113 of their own NACA 0015 tests; κ = 1. Nothing is fitted to the rotor data.

Run (writes ``validation/results/rotor-naca-tn626.json``)::

    uv run python validation/scripts/rotor_naca_tn626.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from aeroforge import dynamics as af

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "reference" / "rotor-naca-tn626" / "source-data.json"
OUT = ROOT / "validation" / "results" / "rotor-naca-tn626.json"

RHO = 1.225
G0 = 9.80665
FT = 0.3048
IN = FT / 12.0

# ------------------------------------------------------------------------------------------
# Element evaluation through the public API
# ------------------------------------------------------------------------------------------


def rotor_model(
    *,
    radius: float,
    blades: int,
    chord: float,
    lift_slope: float,
    cd0: float,
    kappa: float,
    twist: float,
    collective: float,
    omega: float,
    cl_max: float,
) -> dict[str, Any]:
    """Single rotor at the CG, thrust along structural +z (body −z), right-handed."""
    return {
        "schema": "aeroforge.dynamics_model/1",
        "name": "rotor-check",
        "vehicle_class": "multirotor",
        "description": "Single-rotor test article for element checks (verification use only).",
        "mass": {
            "mass": 1.0e6,
            "cg_struct": [0.0, 0.0, 0.0],
            "inertia": {"ixx": 1.0e6, "iyy": 1.0e6, "izz": 1.0e6},
        },
        "elements": [
            {
                "type": "rotor",
                "id": "r",
                "hub_struct": [0.0, 0.0, 0.0],
                "axis_struct": [0.0, 0.0, 1.0],
                "rotation": "right_handed",
                "radius": radius,
                "blades": blades,
                "chord": chord,
                "lift_slope": lift_slope,
                "cd0": cd0,
                "kappa": kappa,
                "twist": twist,
                "collective": collective,
                "omega": omega,
                "cl_max": cl_max,
            }
        ],
    }


ENV = {
    "atmosphere": {"type": "constant", "density": RHO, "speed_of_sound": 340.0},
    "gravity": {"type": "constant"},
}


def element_point(model: dict[str, Any], v_climb: float, v_edge: float) -> dict[str, float]:
    """Thrust, power, yaw moment and flags of the element with the hub moving up at
    ``v_climb`` and forward at ``v_edge`` (level attitude, still air)."""
    state = [0.0, 0.0, -100.0, v_edge, 0.0, -v_climb, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    tel = af.simulate(
        model,
        {
            "initial": {"type": "state", "state": state},
            "dt": 1e-3,
            "duration": 1e-3,
            "environment": ENV,
        },
    )
    ch = tel.channels
    return {
        "thrust": float(ch["thrust"][0]),
        "power": float(ch["power"][0]),
        "Fz": float(ch["Fz"][0]),
        "N": float(ch["N"][0]),
        "flags": int(tel.flags[0]),
    }


# ------------------------------------------------------------------------------------------
# Independent oracle (docs/modules/dynamics.md §6)
# ------------------------------------------------------------------------------------------
A_CUBIC = math.sqrt(5.0) / 6.0
B_CUBIC = (4.0 * math.sqrt(5.0) - 3.0) / 6.0


def _bisect(f, lo: float, hi: float, n: int = 200) -> float:
    flo = f(lo)
    for _ in range(n):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
        if hi - lo <= 1e-17 * max(1.0, abs(hi)):
            break
    return 0.5 * (lo + hi)


def _lambda_total(ct: float, lam_c: float, mu: float) -> float:
    """Total inflow λ for thrust coefficient ``ct`` (inflow law in x = λ_c/λ_h, y = μ/λ_h)."""
    lam_h = math.sqrt(ct / 2.0)
    x = lam_c / lam_h
    if mu == 0.0 and -2.0 < x < -1.0:
        return lam_h * x * (A_CUBIC * x * x - B_CUBIC)
    if mu == 0.0 and x <= -2.0:
        return lam_h * (x / 2.0 - math.sqrt(x * x / 4.0 - 1.0))
    if x < 0.0 and mu == 0.0:
        return lam_h * (x / 2.0 + math.sqrt(x * x / 4.0 + 1.0))
    # momentum, normal-working branch: λ − λ_c = C_T / (2 √(μ² + λ²)), λ > λ_c (x ≥ 0 here)
    g = lambda lam: (lam - lam_c) * 2.0 * math.sqrt(mu * mu + lam * lam) - ct  # noqa: E731
    hi = lam_c + lam_h + 1.0
    return _bisect(g, lam_c, hi)


def oracle_point(
    *,
    radius: float,
    blades: int,
    chord: float,
    lift_slope: float,
    cd0: float,
    kappa: float,
    twist: float,
    collective: float,
    omega: float,
    v_climb: float,
    v_edge: float,
    rho: float = RHO,
) -> dict[str, float]:
    sigma = blades * chord / (math.pi * radius)
    tip = omega * radius
    lam_c, mu = v_climb / tip, v_edge / tip
    th_e = collective / 3.0 * (1.0 + 1.5 * mu * mu) + twist / 4.0 * (1.0 + mu * mu)
    k = sigma * lift_slope / 2.0

    def resid(ct: float) -> float:
        return ct - k * (th_e - _lambda_total(ct, lam_c, mu) / 2.0)

    ct = _bisect(resid, 1e-14, 1.0)
    area = math.pi * radius * radius
    thrust = ct * rho * area * tip * tip
    lam = _lambda_total(ct, lam_c, mu)
    v_i = (lam - lam_c) * tip
    p0 = rho * area * tip**3 * sigma * cd0 / 8.0
    power = thrust * (v_climb + kappa * v_i) + p0
    return {
        "thrust": thrust,
        "power": power,
        "torque": power / omega,
        "ct": ct,
        "x": lam_c / math.sqrt(ct / 2.0),
        "v_i": v_i,
    }


# R0 cases (fixed before the first run)
R0_ROTOR = {
    "radius": 0.5,
    "blades": 3,
    "chord": 0.04,
    "lift_slope": 5.8,
    "cd0": 0.009,
    "kappa": 1.12,
    "twist": 0.0,
    "collective": 0.20,
    "omega": 300.0,
}
R0_TOL = 1e-9


def r0_cases() -> list[dict[str, Any]]:
    hover = oracle_point(**R0_ROTOR, v_climb=0.0, v_edge=0.0)
    vh = math.sqrt(hover["thrust"] / (2 * RHO * math.pi * R0_ROTOR["radius"] ** 2))
    return [
        {"name": "hover", "rotor": {}, "v_climb": 0.0, "v_edge": 0.0},
        {"name": "climb_2", "rotor": {}, "v_climb": 2.0, "v_edge": 0.0},
        {"name": "climb_2_twist", "rotor": {"twist": -0.15}, "v_climb": 2.0, "v_edge": 0.0},
        {"name": "edgewise_3", "rotor": {}, "v_climb": 0.0, "v_edge": 3.0},
        {"name": "descent_x-1.5", "rotor": {}, "v_climb": -1.5 * vh, "v_edge": 0.0},
        {"name": "descent_x-2.5", "rotor": {}, "v_climb": -2.5 * vh, "v_edge": 0.0},
    ]


def run_r0() -> dict[str, Any]:
    bits = af.flag_bits()
    out: dict[str, Any] = {"tol": R0_TOL, "cases": []}
    ok = True
    for c in r0_cases():
        rot = {**R0_ROTOR, **c["rotor"]}
        m = rotor_model(**rot, cl_max=1.7)
        el = element_point(m, c["v_climb"], c["v_edge"])
        orc = oracle_point(**rot, v_climb=c["v_climb"], v_edge=c["v_edge"])
        rel = {
            "thrust": abs(el["thrust"] / orc["thrust"] - 1),
            "power": abs(el["power"] / orc["power"] - 1),
            "torque": abs(abs(el["N"]) / orc["torque"] - 1),
            "Fz": abs(-el["Fz"] / orc["thrust"] - 1),
        }
        passed = all(v <= R0_TOL for v in rel.values())
        ok &= passed
        out["cases"].append(
            {
                "name": c["name"],
                "v_climb": c["v_climb"],
                "v_edge": c["v_edge"],
                "element": el,
                "oracle": orc,
                "rel_err": rel,
                "pass": passed,
                "rotor_validity_flag": bool(el["flags"] & bits.get("rotor_validity", 0)),
            }
        )
    out["pass"] = ok
    return out


# ------------------------------------------------------------------------------------------
# R1: NACA TN 626
# ------------------------------------------------------------------------------------------
R1_THETA_MIN, R1_THETA_MAX = 4.0, 10.0
R1_CT_TOL = 0.12
R1_CQ_BAND = (0.70, 1.05)
KH_LIFT_SLOPE = 5.75
KH_CD0 = 0.0113
KH_CL_MAX = 0.955
KH_RADIUS = 2.5 * FT
KH_CHORD = 2.0 * IN
KH_OMEGA = 960.0 * 2.0 * math.pi / 60.0


def load_tn626() -> dict[str, Any]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def run_r1() -> dict[str, Any]:
    d = load_tn626()["static_thrust_tables"]
    area = math.pi * KH_RADIUS**2
    tip = KH_OMEGA * KH_RADIUS
    rows = []
    ok_t = ok_q = True
    for key in ("table_I", "table_II", "table_III", "table_IV"):
        tab = d[key]
        for r in tab["rows"]:
            th_deg, ct_kh, cq_kh = r[0], r[1], r[2]
            m = rotor_model(
                radius=KH_RADIUS,
                blades=tab["blades"],
                chord=KH_CHORD,
                lift_slope=KH_LIFT_SLOPE,
                cd0=KH_CD0,
                kappa=1.0,
                twist=0.0,
                collective=math.radians(th_deg),
                omega=KH_OMEGA,
                cl_max=KH_CL_MAX,
            )
            el = element_point(m, 0.0, 0.0)
            ct_m = el["thrust"] / (RHO * area * tip**2)
            cq_m = el["power"] / (RHO * area * tip**3)
            ct_d, cq_d = ct_kh / 2.0, cq_kh / 2.0
            asserted = R1_THETA_MIN <= th_deg <= R1_THETA_MAX
            rt = ct_m / ct_d if ct_d > 0 else None
            rq = cq_m / cq_d
            pt = (abs(rt - 1.0) <= R1_CT_TOL) if asserted else None
            pq = (R1_CQ_BAND[0] <= rq <= R1_CQ_BAND[1]) if asserted else None
            if asserted:
                ok_t &= bool(pt)
                ok_q &= bool(pq)
            rows.append(
                {
                    "table": key,
                    "blades": tab["blades"],
                    "sigma_printed": tab["sigma"],
                    "theta_deg": th_deg,
                    "ct_meas": ct_d,
                    "ct_model": ct_m,
                    "ct_ratio": rt,
                    "cq_meas": cq_d,
                    "cq_model": cq_m,
                    "cq_ratio": rq,
                    "asserted": asserted,
                    "ct_pass": pt,
                    "cq_pass": pq,
                }
            )
    n = sum(1 for r in rows if r["asserted"])
    return {
        "rows": rows,
        "n_asserted": n,
        "ct_tol": R1_CT_TOL,
        "cq_band": R1_CQ_BAND,
        "ct_pass": ok_t,
        "cq_pass": ok_q,
        "pass": bool(ok_t and ok_q),
        "inputs": {
            "radius_m": KH_RADIUS,
            "chord_m": KH_CHORD,
            "omega_rad_s": KH_OMEGA,
            "lift_slope": KH_LIFT_SLOPE,
            "cd0": KH_CD0,
            "kappa": 1.0,
            "cl_max": KH_CL_MAX,
            "rho": RHO,
        },
    }


def main() -> int:
    res = {"R0": run_r0(), "R1": run_r1()}
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print("R0 pass:", res["R0"]["pass"])
    for c in res["R0"]["cases"]:
        print(
            f"  {c['name']:14s} x={c['oracle']['x']:+.3f} T={c['element']['thrust']:.6f} "
            f"P={c['element']['power']:.6f} rel={max(c['rel_err'].values()):.2e} "
            f"flag={c['rotor_validity_flag']} pass={c['pass']}"
        )
    r1 = res["R1"]
    print(
        f"R1: {r1['n_asserted']} asserted points; C_T pass {r1['ct_pass']}; "
        f"C_Q pass {r1['cq_pass']}"
    )
    for r in r1["rows"]:
        rt = "  -   " if r["ct_ratio"] is None else f"{r['ct_ratio']:.3f}"
        print(
            f"  N={r['blades']} th={r['theta_deg']:4.0f}  CT meas {r['ct_meas']:.5f} "
            f"model {r['ct_model']:.5f} ratio {rt}  CQ meas {r['cq_meas']:.6f} model "
            f"{r['cq_model']:.6f} ratio {r['cq_ratio']:.3f}{'  *' if r['asserted'] else ''}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
