"""Crazyflie 2.0 reference quadcopter: the pre-registered checks of
``validation/reports/multirotor.md`` (A1–A8 verification, B1–B6 validation).

Every reference value is read at run time from
``python/aeroforge/analyses/multirotor/crazyflie2_source_data.json`` (through
:mod:`aeroforge.analyses.multirotor.crazyflie2`); tolerances are the ones registered in the
report before the first run (commit 8b5269f) and are repeated here only to print pass/fail.

Run: ``uv run --all-extras python validation/scripts/multirotor_crazyflie2.py [out.json]``
(default output ``validation/results/multirotor-crazyflie2.json``).
"""

from __future__ import annotations

import json
import math
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor import simulation as sim
from aeroforge.analyses.multirotor.allocation import (
    allocate,
    attainable_moment_set,
    effectiveness_matrix,
    moment_limits_at_thrust,
)
from aeroforge.analyses.multirotor.forward_flight import forward_flight, glauert_induced_velocity
from aeroforge.analyses.multirotor.hover import hover
from aeroforge.analyses.multirotor.rotor_map import (
    figure_of_merit_propeller,
    figure_of_merit_rotorcraft,
    propeller_to_rotorcraft,
)

ROOT = Path(__file__).resolve().parents[2]
RHO = isa(0.0).density
W = cf.mass() * G0


def _row(cid: str, value: float, tol: float, what: str, **extra: object) -> dict[str, object]:
    return {
        "id": cid,
        "value": value,
        "tolerance": tol,
        "pass": bool(value <= tol),
        "what": what,
        **extra,
    }


def verification() -> list[dict[str, object]]:
    out = []
    maps = {"installed": cf.installed_rotor_map(), "uiuc1": cf.uiuc_rotor_map(1)}
    # A1
    worst = 0.0
    for rmap in maps.values():
        for rpm in np.linspace(rmap.rpm_min, rmap.rpm_max, 25):
            ct, cp = rmap.coefficients(float(rpm))
            fm_p = figure_of_merit_propeller(ct, cp)
            fm_rc = figure_of_merit_rotorcraft(*propeller_to_rotorcraft(ct, cp))
            t, p = rmap.thrust(float(rpm), RHO), rmap.power(float(rpm), RHO)
            fm_m = t * math.sqrt(t / (2 * RHO * math.pi * rmap.diameter**2 / 4)) / p
            worst = max(worst, abs(fm_rc / fm_p - 1), abs(fm_m / fm_p - 1))
    out.append(_row("A1", worst, 1e-12, "FM: momentum form vs coefficient forms, max rel. diff"))
    # A2
    worst = max(
        abs(rm.thrust(hover(cf.mass(), 4, rm, RHO).rpm, RHO) / (W / 4) - 1) for rm in maps.values()
    )
    out.append(_row("A2", worst, 1e-10, "hover: map thrust at solved rpm vs m g/4, rel."))
    # A3
    worst = 0.0
    for vh in (0.5, 3.0, 10.0):
        for v in (0.0, 0.3, 2.0, 15.0):
            ax = -v / 2 + math.sqrt((v / 2) ** 2 + vh**2)
            ed = vh**2 / math.sqrt(v**2 / 2 + math.sqrt(v**4 / 4 + vh**4))
            worst = max(
                worst,
                abs(glauert_induced_velocity(vh, v, 0.0) / ax - 1),
                abs(glauert_induced_velocity(vh, 0.0, v) / ed - 1),
            )
    out.append(_row("A3", worst, 1e-12, "Glauert inflow vs axial/edgewise closed forms, rel."))
    # A4
    rm = maps["installed"]
    h = hover(cf.mass(), 4, rm, RHO)
    res = max(
        forward_flight(cf.mass(), 4, rm, RHO, v, cda, rd).force_residual / W
        for v in (0.5, 2.0, 4.0)
        for cda, rd in ((0.0, None), (0.0, cf.rotor_drag()), (1e-3, cf.rotor_drag()))
    )
    out.append(_row("A4a", res, 1e-9, "forward-flight trim force residual / (m g)"))
    p0 = forward_flight(cf.mass(), 4, rm, RHO, 0.0, 0.0).total_shaft_power
    out.append(
        _row("A4b", abs(p0 / h.total_shaft_power - 1), 1e-9, "power at V = 0 vs hover, rel.")
    )
    # A5
    _, b = effectiveness_matrix(cf.rotor_layout())
    out.append(
        _row("A5a", float(4 - np.linalg.matrix_rank(b)), 0.0, "rank deficiency of B (4 − rank)")
    )
    out.append(
        _row(
            "A5b", float(np.max(np.abs(b @ np.linalg.pinv(b) - np.eye(4)))), 1e-12, "max |B B⁺ − I|"
        )
    )
    c = cf.source_data()["values"]["torque_vs_thrust"]["coefficients"][0]
    lx = ly = cf.ARM_LENGTH * math.cos(math.pi / 4)
    rng = np.random.default_rng(3)
    worst = 0.0
    for _ in range(200):
        d = np.array([0.28, *rng.normal(0, 1e-3, 3)])
        t = np.linalg.pinv(b) @ d
        for (_, x, y, ccw), ti in zip(cf.MOTORS, t, strict=True):
            s = 1.0 if ccw else -1.0
            closed = (
                d[0] / 4
                - np.sign(-y) * d[1] / (4 * ly)
                + np.sign(x) * d[2] / (4 * lx)
                + s * d[3] / (4 * c)
            )
            worst = max(worst, abs(ti / closed - 1))
    out.append(_row("A5c", worst, 1e-12, "B⁺ vs X-mixer closed form, rel."))
    worst = 0.0
    for d in ([W * 2.0, 3e-3, -2e-3, 4e-4], [0.56, 2e-3, 2e-3, 0.0], [0.58, 0.0, 0.0, 1e-3]):
        r = allocate(b, d, 0.0, 0.15, "firmware_cap")
        assert r.saturated and r.thrusts.min() > 0
        worst = max(worst, float(np.max(np.abs(r.achieved[1:] - np.asarray(d[1:])))))
    out.append(_row("A5d", worst, 1e-12, "firmware cap: moment change, N·m abs."))
    t_max = rm.thrust_range(RHO)[1]
    th = W / 4
    lim = moment_limits_at_thrust(b, W, 0.0, t_max)
    expect = 4 * lx * min(t_max - th, th)
    worst = max(abs(lim[a][1] / expect - 1) for a in ("roll", "pitch"))
    worst = max(worst, *(abs(-lim[a][0] / expect - 1) for a in ("roll", "pitch")))
    out.append(
        _row("A5e", worst, 1e-9, "LP roll/pitch bound vs 4 l min(Tmax − th, th − Tmin), rel.")
    )
    g = b[1:] * 0.15
    exact = sum(abs(np.linalg.det(g[:, list(cc)])) for cc in combinations(range(4), 3))
    vol = attainable_moment_set(b, 0.0, 0.15)["volume"]
    out.append(
        _row(
            "A5f*",
            abs(vol / exact - 1),
            1e-10,
            "AMS volume vs zonotope formula (additional, not pre-registered)",
        )
    )
    # A6
    model = sim.dynamics_model()
    tr = sim.hover_trim(model)
    tel = __import__("aeroforge.dynamics", fromlist=["simulate"]).simulate(
        model,
        {
            "initial": {"type": "trim", "spec": {"airspeed": 0.0, "altitude": 0.0}},
            "dt": 1e-3,
            "duration": 1e-3,
        },
    )
    out.append(
        _row("A6a", abs(float(tel["thrust"][0]) / W - 1), 1e-9, "trim thrust vs weight, rel.")
    )
    u_exact = cf.command_from_thrust(W / 4) / cf.CMD_FULL
    out.append(
        _row(
            "A6b",
            max(abs(u / u_exact - 1) for u in tr.controls.values()),
            1e-6,
            "trim command vs analytic inverse of eq. 3.3, rel.",
            note="first run with a 250-count table grid gave 1.35e-6 (fail); grid refined to 50 counts",
        )
    )
    out.append(_row("A6c", max(abs(tr.phi), abs(tr.theta)), 1e-9, "trim attitude, rad"))
    # A7
    c0 = cf.command_from_thrust(W / 4)
    r7 = sim.open_loop_roll_step(0.01 * c0, duration=0.2)
    p = r7.channels["p"]
    ref = sim.analytic_roll_step_rate(0.01 * c0, r7.t)
    out.append(
        _row(
            "A7",
            float(np.max(np.abs(p - ref)) / np.max(np.abs(p))),
            0.02,
            "open-loop roll step vs analytic lag response, max diff / max |p|",
            flags=r7.flags,
        )
    )
    # A8
    nl = sim.closed_loop_attitude_step("roll", 2.0, duration=1.0)
    li = sim.linear_closed_loop_attitude_step("roll", 2.0, duration=1.0)
    d8 = float(np.degrees(np.max(np.abs(nl.channels["phi"] - li.channels["phi"]))))
    phi = np.degrees(nl.channels["phi"])
    out.append(
        _row(
            "A8",
            d8 / 2.0,
            0.05,
            "closed-loop roll step: nonlinear vs linearised, max |Δφ| / step",
            flags=nl.flags,
            phi_final_deg=float(phi[-1]),
            phi_max_deg=float(phi.max()),
            t_90_s=float(nl.t[np.argmax(phi >= 1.8)]),
            cmd_min=float(nl.commands.min()),
            cmd_max=float(nl.commands.max()),
        )
    )
    return out


def validation() -> list[dict[str, object]]:
    out = []
    tab = cf.bitcraze_2015_table()
    rm = cf.installed_rotor_map()
    # B1
    rows, excluded = [], []
    for t_tot, rpm in zip(tab["thrust_total"], tab["rpm"], strict=True):
        if not (rm.rpm_min <= rpm <= rm.rpm_max):
            continue
        om = rpm * math.pi / 30
        a1, a0 = cf.source_data()["values"]["omega_vs_command"]["coefficients"]
        t_model = cf.thrust_from_command((om - a0) / a1)
        row = {
            "rpm": float(rpm),
            "data_N": float(t_tot / 4),
            "model_N": t_model,
            "rel": t_model / (t_tot / 4) - 1,
        }
        # pre-registered cut: total thrust >= 10 g (no reason was recorded, report §1.2)
        (excluded if t_tot < 0.010 * G0 else rows).append(row)
    worst = max(abs(r["rel"]) for r in rows)
    out.append(
        _row(
            "B1",
            worst,
            0.20,
            "Förster thrust at Bitcraze rpm vs table thrust/4, max |rel|",
            rows=rows,
            n=len(rows),
            excluded_below_10g=excluded,
            note=(
                "rows below 10 g total thrust are excluded by the pre-registration, which records "
                "no reason for the cut; they are listed for information and do not count"
            ),
        )
    )
    # B2
    rows2, wt, wp = [], 0.0, 0.0
    for spec in (1, 2):
        um = cf.uiuc_rotor_map(spec)
        for rpm in um.rpm:
            if not (rm.rpm_min <= rpm <= rm.rpm_max):
                continue
            tu, pu = um.thrust(rpm, RHO), um.power(rpm, RHO)
            ti, pi = rm.thrust(rpm, RHO), rm.power(rpm, RHO)
            rows2.append(
                {"specimen": spec, "rpm": rpm, "thrust_rel": tu / ti - 1, "power_rel": pu / pi - 1}
            )
            wt, wp = max(wt, abs(tu / ti - 1)), max(wp, abs(pu / pi - 1))
    out.append(
        _row(
            "B2-thrust",
            wt,
            0.25,
            "UIUC isolated vs Förster installed thrust, max |rel|",
            rows=rows2,
        )
    )
    out.append(_row("B2-power", wp, 0.35, "UIUC isolated vs Förster installed power, max |rel|"))
    # B3
    h = hover(cf.mass(), 4, rm, RHO)
    order = np.argsort(tab["thrust_total"])
    rpm_data = float(np.interp(W, tab["thrust_total"][order], tab["rpm"][order]))
    out.append(
        _row(
            "B3",
            abs(h.rpm / rpm_data - 1),
            0.10,
            "hover rpm vs Bitcraze table at 28.0 g",
            model_rpm=h.rpm,
            data_rpm=rpm_data,
        )
    )
    # B4
    tr = sim.hover_trim()
    cmd = float(np.mean(list(tr.controls.values()))) * cf.CMD_FULL
    base = cf.source_data()["values"]["hover_thrust_base"]["value"]
    out.append(
        _row(
            "B4",
            abs(cmd / base - 1),
            0.10,
            "6-DOF trim command vs firmware 36000",
            model_cmd=cmd,
            firmware_cmd=base,
        )
    )
    # B5 (through the graph node, the exposed path)
    from aeroforge.analyses.nodes import MultirotorEnduranceNode, MultirotorHoverNode
    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.model import Aircraft

    st = cf.node_settings()
    g = AnalysisGraph(
        [
            NodeSpec("hover", MultirotorHoverNode, settings=st["multirotor.hover"]),
            NodeSpec("endurance", MultirotorEnduranceNode, settings=st["multirotor.endurance"]),
        ]
    )
    rep = Engine(g).run(Aircraft.model_validate(cf.canonical_model()))
    e = rep.records["endurance"].outputs
    t_ds = cf.source_data()["values"]["flight_time"]["value"]
    out.append(
        _row(
            "B5",
            abs(e["endurance"] / t_ds - 1),
            0.25,
            "hover endurance vs datasheet 7 min",
            model_s=e["endurance"],
            datasheet_s=t_ds,
            efficiency=e["efficiency"],
            electrical_power_W=e["electrical_power"],
            avionics_W=e["avionics_power"],
            caveat=(
                "not an independent check of the shaft-power chain: efficiency and avionics "
                "power are derived from the Bitcraze table, so P_el = P_shaft/eta + P_av "
                "reduces to the table's measured V*I at 28.0 g and Förster's shaft power "
                "cancels; B5 checks battery energy / measured hover power against the datasheet"
            ),
        )
    )
    # B6
    tf = cf.source_data()["values"]["motor_transfer_function"]
    dc = tf["b0"] / (1 + tf["a1"])
    a2, a1c, _ = cf.source_data()["values"]["thrust_vs_command"]["coefficients"]
    slope = 2 * a2 * tf["offset_B"] + a1c
    out.append(
        _row(
            "B6",
            abs(dc / slope - 1),
            0.10,
            "H2(z) DC gain vs dT/dcmd at B = 30000",
            dc_gain=dc,
            slope=slope,
        )
    )
    return out


def inertia() -> dict[str, object]:
    """Informational (no tolerance): the inertia used by the 6-DOF and its cross-axis coupling,
    ``J⁻¹ e_j`` normalised by its own-axis entry (angular-acceleration response to a unit
    moment about body FRD axis j)."""
    i = cf.inertia_body_frd()
    j = np.array(
        [
            [i["ixx"], -i["ixy"], -i["ixz"]],
            [-i["ixy"], i["iyy"], -i["iyz"]],
            [-i["ixz"], -i["iyz"], i["izz"]],
        ]
    )
    ji = np.linalg.inv(j)
    axes = ("roll", "pitch", "yaw")
    return {
        "body_frd_kg_m2": i,
        "firmware_frame_kg_m2": cf.inertia_firmware_frame(),
        "axis_map_foerster_to_firmware": [list(r) for r in cf.FOERSTER_TO_FIRMWARE],
        "assumption": "Förster +y forward (crazyflie2.py, FOERSTER_TO_FIRMWARE)",
        "coupling": {
            f"{axes[c]}->{axes[r]}": float(ji[r, c] / ji[c, c])
            for c in range(3)
            for r in range(3)
            if r != c
        },
        "primary_response_per_N_m": {axes[c]: float(ji[c, c]) for c in range(3)},
    }


def main() -> None:
    dest = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else ROOT / "validation/results/multirotor-crazyflie2.json"
    )
    res = {"verification": verification(), "validation": validation(), "inertia": inertia()}
    for sec in (res["verification"], res["validation"]):
        for r in sec:
            print(
                f"{r['id']:10s} {'PASS' if r['pass'] else 'FAIL'}  {r['value']:.3e} (tol {r['tolerance']:g})  {r['what']}"
            )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(res, indent=1, default=float) + "\n")


if __name__ == "__main__":
    main()
