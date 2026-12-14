"""JSBSim cross-validation of the AeroForge 6-DOF, round 2 (cases J1-J5).

New cases, fixed before any of them was run: a torque-free tumbling body with gravity off in
both tools (J1), two aircraft manoeuvres on the academic GA with JSBSim forces in AeroForge's
stability-axis convention and a finer JSBSim step ladder (J2, J3), steady trims other than level
flight checked in JSBSim's equations of motion (J4), and the linearisation compared with a
central-difference Jacobian of JSBSim's equations (J5).

The tolerance rule is the one of round 1 (``jsbsim_crossval.py``, rule A.4): per state group,
``tol = 3·(E_AF + E_JSB + E_planet) + floor`` with each tool's measured Richardson error, and a
sharpness cap. Helpers (units, frames, JSBSim runner, GA emitters) are reused from that module.
JSBSim is an oracle: nothing here is imported by ``python/aeroforge``.

Run (writes ``validation/results/jsbsim-crossval-r2.json``)::

    uv run python validation/scripts/jsbsim_crossval_r2.py
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jsbsim_crossval as X

from aeroforge import dynamics as af

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "validation" / "results" / "jsbsim-crossval-r2.json"

#: JSBSim ladder of every round-2 trajectory case (fixed before the runs).
JSB_LADDER_R2 = (1 / 1000, 1 / 2000, 1 / 4000)

# J1 body
J1_JP = np.diag([1.5, 2.5, 3.2])
J1_R = X.rz(-0.7) @ X.ry(0.35) @ X.rx(-0.5)
J1_JB = J1_R @ J1_JP @ J1_R.T
J1_W_P0 = np.array([0.0, 1.5, 0.03])
J1_EULER = (-0.2, 0.4, 1.0)
J1_VB0 = (5.0, -2.0, 1.0)
J1_DUR = 40.0

#: J4/J5 trim tolerances (pre-registered).
J4_ACC_TOL = 1e-8
J5_A_REL = 1e-5
J5_EIG_REL, J5_EIG_ABS = 1e-5, 1e-7
J5_STEP = 1e-4


def _straight(grid: np.ndarray, c_nb0: np.ndarray, v_b0: np.ndarray, h0: float) -> X.Traj:
    """Closed-form position of a force-free body (velocity constant in NED)."""
    v_n = c_nb0 @ v_b0
    p = np.outer(grid, v_n) + np.array([0.0, 0.0, -h0])
    n = len(grid)
    return X.Traj(grid, p, np.zeros((n, 3)), np.repeat(np.eye(3)[None], n, 0), np.zeros((n, 3)))


# --------------------------------------------------------------------------------------------
# J1
# --------------------------------------------------------------------------------------------
def case_j1(radius: float = X.R_FLAT, name: str = "J1") -> dict[str, Any]:
    """J1; ``radius`` = JSBSim planet radius (GM = 0, so it has no physical effect).

    J1 (pre-registered) uses the round-1 flat-matched radius 1e10 m. ``J1r`` (amendment, post
    hoc) uses 1e4 m: at 1e10 m the ECEF coordinate along the local vertical has an ulp of
    7.6e-6 ft, and every fixed-size step rounds the same way, which biases JSBSim's position
    by a drift proportional to the steps taken (its velocity is unaffected).
    """
    body = X.Body(mass=10.0, j_body=J1_JB)
    ini = X.Initial(h0=10_000.0, euler=J1_EULER, v_b=J1_VB0, w_b=tuple(J1_R @ J1_W_P0))
    env = {**X.ENV_FLAT, "gravity": {"type": "constant", "g": 0.0}}
    pl = X.Planet(radius=radius, gm=0.0, gravity_model=0)
    model = X.af_body_model(body, "jsbsim-crossval-r2-j1")
    st = {"type": "state", "state": X.af_state(ini)}
    af_l = X.ladder_af(lambda dt: X.run_af(model, st, dt, J1_DUR, env)[0])
    xml = X.jsb_aircraft_xml("afbody", body, pl)
    js_l = X.ladder_jsb(lambda h: X.run_jsbsim(xml, pl, ini, h, J1_DUR, quiet=True), JSB_LADDER_R2)
    grid = X.grid_for(J1_DUR)
    res = X.agreement(name, af_l, js_l, grid, js_planet_coarse=None, caps=X.CAPS_TIGHT)

    i_p = np.diag(J1_JP)
    w_ref = X.euler_free_closed_form(i_p, J1_W_P0[1], J1_W_P0[2], grid) @ J1_R.T
    res["closed_form_residual"] = X.euler_residual(i_p, J1_W_P0[1], J1_W_P0[2], grid)
    p_ref = _straight(grid, ini.dcm(), np.array(J1_VB0), ini.h0).p
    for who, ladder, key in (("af", af_l, "e_af"), ("jsb", js_l, "e_jsb")):
        tr = ladder[-1].sample(grid)
        out = {}
        for g, err in (
            ("rate", np.linalg.norm(tr.w - w_ref, axis=1)),
            ("pos", np.linalg.norm(tr.p - p_ref, axis=1)),
        ):
            tol = 3.0 * res[key][g]["E"] + X.FLOORS[g] + 1e-12 * X.group_scale(tr)[g]
            e = float(np.max(err))
            out[g] = {"max": e, "tol": tol, "pass": bool(e <= tol and tol <= X.CAPS_TIGHT[g])}
        res[f"closed_{who}"] = out
        drifts = []
        for lv in ladder:
            s = lv.sample(grid)
            jw = s.w @ J1_JB.T
            en = 0.5 * np.einsum("ni,ni->n", s.w, jw)
            hn = np.einsum("nij,nj->ni", s.c, jw)
            drifts.append(
                (
                    float(np.max(np.abs(en - en[0]))),
                    float(np.max(np.linalg.norm(hn - hn[0], axis=1))),
                    float(en[0]),
                    float(np.linalg.norm(hn[0])),
                )
            )
        res[f"invariants_{who}"] = {
            "energy": X.drift_check([d[0] for d in drifts], drifts[-1][2]),
            "H_n": X.drift_check([d[1] for d in drifts], drifts[-1][3]),
        }
        w2 = (tr.w @ J1_R)[:, 1]
        res[f"flips_{who}"] = X._sign_changes(grid, w2)
    res["flips_closed"] = X._sign_changes(
        grid, X.euler_free_closed_form(i_p, J1_W_P0[1], J1_W_P0[2], grid)[:, 1]
    )
    fl = [res["flips_closed"], res["flips_af"], res["flips_jsb"]]
    same_n = len(fl[0]) == len(fl[1]) == len(fl[2])
    res["flips_pass"] = bool(
        same_n
        and all(
            abs(a - b) <= X.OUT_DT for other in fl[1:] for a, b in zip(fl[0], other, strict=True)
        )
    )
    res["pass"] = bool(
        res["verdict"]["overall"] == "pass"
        and all(res[f"closed_{w}"][g]["pass"] for w in ("af", "jsb") for g in ("rate", "pos"))
        and all(res[f"invariants_{w}"][k]["pass"] for w in ("af", "jsb") for k in ("energy", "H_n"))
        and res["flips_pass"]
        and res["closed_form_residual"] <= 1e-9
    )
    return res


# --------------------------------------------------------------------------------------------
# J2, J3: GA manoeuvres
# --------------------------------------------------------------------------------------------
def j_ga_cases() -> list[X.GaCase]:
    j2 = {
        "rudder": [{"type": "doublet", "t0": 1.0, "width": 1.5, "amplitude": 0.03}],
        "aileron": [{"type": "doublet", "t0": 5.0, "width": 1.0, "amplitude": 0.04}],
    }
    j3 = {
        "elevator": [{"type": "doublet", "t0": 1.0, "width": 0.8, "amplitude": -0.03}],
        "rudder": [{"type": "step", "t0": 4.0, "amplitude": 0.01}],
        "aileron": [{"type": "doublet", "t0": 8.0, "width": 1.0, "amplitude": 0.02}],
    }
    return [
        X.GaCase(
            "J2",
            alphadot=False,
            body_axes=True,
            duration=12.0,
            signal=j2,
            caps=X.CAPS_AIRCRAFT,
            nondim="vt",
            jsb_ladder=JSB_LADDER_R2,
        ),
        X.GaCase(
            "J3",
            alphadot=False,
            body_axes=True,
            duration=15.0,
            signal=j3,
            caps=X.CAPS_AIRCRAFT,
            nondim="vt",
            jsb_ladder=JSB_LADDER_R2,
        ),
    ]


def case_ga(gc: X.GaCase) -> dict[str, Any]:
    try:
        res = X.run_ga_case(gc)
    except RuntimeError as e:  # flagged AeroForge telemetry: run invalid (pre-registered)
        return {"case": gc.name, "invalid": str(e), "pass": False}
    res["pass"] = bool(res["verdict"]["overall"] == "pass")
    return res


# --------------------------------------------------------------------------------------------
# J4, J5: trims and linearisation in JSBSim's equations
# --------------------------------------------------------------------------------------------
ACC_KEYS = (
    "accelerations/udot-ft_sec2",
    "accelerations/vdot-ft_sec2",
    "accelerations/wdot-ft_sec2",
    "accelerations/pdot-rad_sec2",
    "accelerations/qdot-rad_sec2",
    "accelerations/rdot-rad_sec2",
)


def _ga_env() -> tuple[dict, float]:
    rho = X.rho0()
    return (
        {
            "atmosphere": {"type": "constant", "density": rho, "speed_of_sound": 340.0},
            "gravity": {"type": "constant"},
        },
        rho,
    )


def _jsb_xml(model: dict, der: dict, rho: float, h0: float) -> tuple[str, X.Body, X.Planet]:
    body = X.Body(
        mass=model["mass"]["mass"],
        j_body=X.tensor_from_af(model["mass"]["inertia"]),
        cg_struct=X.CG_STRUCT,
    )
    ref = model["reference"]
    metrics = {"S": ref["S"], "b": ref["b"], "cbar": ref["cbar"], "mrp_struct": X.MRP_STRUCT}
    pl = X.flat_planet(h0)
    xml = X.jsb_aircraft_xml(
        "afbody",
        body,
        pl,
        metrics=metrics,
        aero_xml=X.jsb_ga_aero(der, ref, rho, True, "vt"),
        external_extra=X.jsb_thrust_xml(),
    )
    return xml, body, pl


def jsb_accelerations(xml: str, pl: X.Planet, ini: X.Initial, ctrl: dict[str, float]) -> np.ndarray:
    """JSBSim body accelerations (SI) after ``run_ic`` at a state with fixed control positions."""

    def inputs(_t: float) -> dict[str, float]:
        d = {f"aeroforge/{c}-rad": ctrl.get(c, 0.0) for c in X.SURFACES}
        d["aeroforge/throttle"] = ctrl["throttle"]
        return d

    tr = X.run_jsbsim(
        xml,
        pl,
        ini,
        JSB_LADDER_R2[-1],
        JSB_LADDER_R2[-1],
        inputs=inputs,
        record=ACC_KEYS,
        out_dt=JSB_LADDER_R2[-1],
    )
    acc = np.array([tr.extra[k][0] for k in ACC_KEYS])
    return acc * np.array([X.FT, X.FT, X.FT, 1.0, 1.0, 1.0])


J4_SPECS = {
    "J4a_bank30": {"turn": {"type": "bank", "phi": math.radians(30.0)}},
    "J4b_climb": {"gamma": 0.05},
    "J4c_rate_descending": {"turn": {"type": "rate", "psi_dot": 0.1}, "gamma": -0.03},
}


def case_j4() -> dict[str, Any]:
    env, rho = _ga_env()
    model, der = X.ga_model(False)
    out: dict[str, Any] = {"rho0": rho, "tol": J4_ACC_TOL}
    ok = True
    for name, extra in J4_SPECS.items():
        spec = {"airspeed": X.V_TRIM, "altitude": X.RHO0_ALT, **extra}
        tr = af.trim(model, spec, env)
        x0 = np.asarray(tr.state, dtype=float)
        ini = X.Initial(
            h0=-x0[2], c_nb=X.c_nb_from_quat(x0[6:10]), v_b=tuple(x0[3:6]), w_b=tuple(x0[10:13])
        )
        xml, _, pl = _jsb_xml(model, der, rho, ini.h0)
        acc = jsb_accelerations(xml, pl, ini, dict(tr.controls))
        m = float(np.max(np.abs(acc)))
        passed = bool(m <= J4_ACC_TOL and tr.residual_norm <= 1e-10)
        ok &= passed
        out[name] = {
            "spec": spec,
            "alpha": tr.alpha,
            "theta": tr.theta,
            "phi": tr.phi,
            "beta": tr.beta,
            "psi_dot": tr.psi_dot,
            "controls": dict(tr.controls),
            "residual_norm": tr.residual_norm,
            "jsb_acc": acc.tolist(),
            "max_abs_jsb_acc": m,
            "pass": passed,
        }
    out["pass"] = ok
    return out


J5_STATES = ("u", "v", "w", "p", "q", "r", "phi", "theta")


def _kin(phi: float, theta: float, p: float, q: float, r: float) -> tuple[float, float]:
    return (
        p + math.tan(theta) * (q * math.sin(phi) + r * math.cos(phi)),
        q * math.cos(phi) - r * math.sin(phi),
    )


def case_j5() -> dict[str, Any]:
    env, rho = _ga_env()
    model, der = X.ga_model(False)
    spec = {"airspeed": X.V_TRIM, "altitude": X.RHO0_ALT}
    lin = af.linearize(model, spec, {"velocity": "body", "step_study": False}, env)
    names = lin.full.state_names
    idx = [names.index(s) for s in J5_STATES]
    a_af = lin.full.A[np.ix_(idx, idx)]
    x0 = np.asarray(lin.trim.state, dtype=float)
    c0 = X.c_nb_from_quat(x0[6:10])
    phi0, th0, psi0 = X.Initial(h0=0.0, c_nb=c0).euler_angles()
    base = {
        "u": x0[3],
        "v": x0[4],
        "w": x0[5],
        "p": x0[10],
        "q": x0[11],
        "r": x0[12],
        "phi": phi0,
        "theta": th0,
    }
    ctrl = dict(lin.trim.controls)
    h0 = -x0[2]
    xml, _, pl = _jsb_xml(model, der, rho, h0)

    def f(s: dict[str, float]) -> np.ndarray:
        ini = X.Initial(
            h0=h0,
            euler=(s["phi"], s["theta"], psi0),
            v_b=(s["u"], s["v"], s["w"]),
            w_b=(s["p"], s["q"], s["r"]),
        )
        acc = jsb_accelerations(xml, pl, ini, ctrl)
        return np.concatenate([acc, _kin(s["phi"], s["theta"], s["p"], s["q"], s["r"])])

    a_js = np.empty((8, 8))
    for j, k in enumerate(J5_STATES):
        h = J5_STEP * max(abs(base[k]), 1.0)
        sp, sm = dict(base), dict(base)
        sp[k] += h
        sm[k] -= h
        a_js[:, j] = (f(sp) - f(sm)) / (2 * h)
    dmax = float(np.max(np.abs(a_af - a_js)))
    scale = float(np.max(np.abs(a_js)))
    ev_af = np.linalg.eigvals(a_af)
    ev_js = np.linalg.eigvals(a_js)
    pairs = []
    used: set[int] = set()
    eig_ok = True
    for lam in sorted(ev_af, key=lambda z: (z.real, z.imag)):
        j = min((i for i in range(len(ev_js)) if i not in used), key=lambda i: abs(ev_js[i] - lam))
        used.add(j)
        d = abs(ev_js[j] - lam)
        tol = J5_EIG_REL * abs(lam) + J5_EIG_ABS
        eig_ok &= bool(d <= tol)
        pairs.append(
            {
                "af": [lam.real, lam.imag],
                "jsb": [ev_js[j].real, ev_js[j].imag],
                "abs_diff": float(d),
                "tol": tol,
            }
        )
    a_ok = dmax <= J5_A_REL * scale
    return {
        "states": list(J5_STATES),
        "A_af": a_af.tolist(),
        "A_jsb": a_js.tolist(),
        "max_abs_diff": dmax,
        "max_abs_A": scale,
        "rel_diff": dmax / scale,
        "A_pass": bool(a_ok),
        "eigen": pairs,
        "eig_pass": eig_ok,
        "pass": bool(a_ok and eig_ok),
    }


def _print_j1(nm: str, j1: dict[str, Any]) -> None:
    print(
        f"{nm} closed form:",
        {
            w: {
                g: (f"{v['max']:.3e}", f"{v['tol']:.3e}", v["pass"])
                for g, v in j1[f"closed_{w}"].items()
            }
            for w in ("af", "jsb")
        },
    )
    print(
        f"{nm} invariants:",
        {
            w: {
                k: (f"{v['drift']:.3e}", f"{v['bound']:.3e}", v["pass"])
                for k, v in j1[f"invariants_{w}"].items()
            }
            for w in ("af", "jsb")
        },
    )
    print(
        f"{nm} flips closed/af/jsb:",
        [len(j1[f"flips_{w}"]) for w in ("closed", "af", "jsb")],
        "pass",
        j1["flips_pass"],
        "residual",
        f"{j1['closed_form_residual']:.2e}",
    )


def main() -> int:
    t0 = time.time()
    res: dict[str, Any] = {
        "jsbsim_version": __import__("jsbsim").__version__,
        "physics_revision": getattr(af, "PHYSICS_REVISION", None),
    }
    res["J1"] = case_j1()
    res["J1r"] = case_j1(1.0e4, "J1r")
    res["J1r"]["post_hoc"] = "amendment 1: planet radius 1e4 m (round-off of the 1e10 m planet)"
    for gc in j_ga_cases():
        res[gc.name] = case_ga(gc)
    res["J4"] = case_j4()
    res["J5"] = case_j5()
    res["all_pass"] = bool(all(res[k]["pass"] for k in ("J1", "J2", "J3", "J4", "J5")))
    res["runtime_s"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1, default=float) + "\n")
    for k in ("J1", "J1r", "J2", "J3"):
        r = res[k]
        if "verdict" in r:
            print(k, r["verdict"])
            for g in X.GROUPS:
                print(
                    f"  {g:4s} e_max {r['cmp'][g]['max']:.3e}  tol {r['tol'][g]:.3e}  "
                    f"E_AF {r['e_af'][g]['E']:.2e} (p {r['e_af'][g]['p_obs']:.2f})  "
                    f"E_JSB {r['e_jsb'][g]['E']:.2e} (p {r['e_jsb'][g]['p_obs']:.2f})  "
                    f"E_pl {r['e_planet'][g]:.2e}"
                )
        else:
            print(k, r)
        print(f"  pass: {r['pass']}")
    for nm in ("J1", "J1r"):
        _print_j1(nm, res[nm])
    for name in J4_SPECS:
        r = res["J4"][name]
        print(
            name,
            f"alpha {r['alpha']:.6f} phi {r['phi']:.6f} residual "
            f"{r['residual_norm']:.2e} max|a_JSB| {r['max_abs_jsb_acc']:.3e} pass {r['pass']}",
        )
    j5 = res["J5"]
    print(
        f"J5 max|dA| {j5['max_abs_diff']:.3e} (rel {j5['rel_diff']:.2e}) A_pass "
        f"{j5['A_pass']} eig_pass {j5['eig_pass']}"
    )
    for p in j5["eigen"]:
        print(
            f"   {p['af'][0]: .8f}{p['af'][1]:+.8f}j  |d| {p['abs_diff']:.2e}  tol {p['tol']:.2e}"
        )
    print("ALL PASS:", res["all_pass"], f"({res['runtime_s']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
