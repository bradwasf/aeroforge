"""6-DOF model of the reference quadcopter (Crazyflie 2.0) on the dynamics core.

**Model** (``aeroforge.dynamics_model/1``): rigid body (Förster mass and inertia) plus one
``propulsion_table`` element with four engines, one per motor. Why not the BEMT ``rotor``
element: it needs blade chord, twist, collective, lift-curve slope and profile drag of a
rectangular blade; the Crazyflie propeller is tapered and twisted (UIUC geometry), its section
data are not published, and identifying five BEMT parameters from two static curves would be a
fit, not a measurement. The table element carries the **measured** installed maps directly:

* control ``cmd_mK`` = motor command / 65535 (−), first-order lag ``τ`` from Förster's H2(z)
  (:func:`~aeroforge.analyses.multirotor.crazyflie2.motor_time_constant`), limits [0, 1];
* thrust ``f(cmd)`` (eq. 3.3) on a 50-count command grid up to the measured 64000 (linear
  interpolation of the quadratic: error ≤ a₂ h²/8 = 6.7e-9 N, 9.7e-8 of hover thrust;
  a 250-count grid gave 2.4e-6 and failed check A6, see validation/reports/multirotor.md);
* reaction torque ``∓τ(f)`` about the upward thrust axis (CCW rotors: −, the body is turned
  clockwise seen from above), power draw = shaft power ``τ Ω``;
* no airspeed or density dependence (static map; airspeed axis 0–4 m/s, the speed range of
  Förster's drag tests, altitude −1000 to 1000 m so that small sink from a sea-level trim
  stays inside the table; queries outside are clamped **and flagged**).

Not modelled in the 6-DOF (documented limitations): rotor drag (Förster K_aero; it is in the
forward-flight analysis), rotor gyroscopic moments (rotor inertia not published), ground
effect, battery voltage sag, sensor noise, the state estimator and the firmware's filters.

**Controller** (:class:`FirmwarePID`): the Crazyflie firmware's cascaded attitude → rate PID at
500 Hz with the stock gains, P on error, D on the measurement, clamped integral, int16 output
saturation and the legacy mixer, fed with the true attitude and rates (no estimator). Signs
follow controller_pid.c (source data ``controller_signs``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses.multirotor import crazyflie2 as cf

__all__ = [
    "FirmwarePID",
    "StepResponse",
    "analytic_roll_step_rate",
    "closed_loop_attitude_step",
    "dynamics_model",
    "hover_trim",
    "linear_closed_loop_attitude_step",
    "open_loop_roll_step",
]

CONTROLS = tuple(f"cmd_{m[0]}" for m in cf.MOTORS)
DT_CONTROL = 1.0 / 500.0


def _cmd_grid(step: int = 50) -> list[float]:
    grid = list(range(0, int(cf.CMD_MEASURED_MAX) + 1, step))
    return [g / cf.CMD_FULL for g in grid]


def dynamics_model(cmd_step: int = 50) -> dict[str, Any]:
    """The dynamics-model document of the reference quadcopter (module docs)."""
    tau_m = cf.motor_time_constant()
    thr = _cmd_grid(cmd_step)
    speeds = [0.0, 4.0]
    alts = [-1000.0, 1000.0]
    engines = []
    for name, x, y, ccw in cf.MOTORS:
        f = [cf.thrust_from_command(u * cf.CMD_FULL) for u in thr]
        om = [cf.omega_from_command(u * cf.CMD_FULL) for u in thr]
        tq = [cf.torque_from_thrust(v) for v in f]
        sign = -1.0 if ccw else 1.0
        rep = len(speeds) * len(alts)
        engines.append(
            {
                "id": name,
                "position_struct": [-x, -y, 0.0],
                "thrust_axis_struct": [0.0, 0.0, 1.0],
                "axes": {"throttle": thr, "airspeed": speeds, "altitude": alts},
                "thrust": [v for v in f for _ in range(rep)],
                "fuel_flow": [0.0] * (len(thr) * rep),
                "power_draw": [q * w for q, w in zip(tq, om, strict=True) for _ in range(rep)],
                "torque": [sign * q for q in tq for _ in range(rep)],
            }
        )
    hover_cmd = cf.command_from_thrust(cf.mass() * G0 / 4) / cf.CMD_FULL
    return {
        "schema": "aeroforge.dynamics_model/1",
        "name": "Crazyflie 2.0 (AeroForge reference quadcopter)",
        "vehicle_class": "multirotor",
        "description": (
            "Built from public measured data: Förster 2015 (mass, inertia, installed thrust, "
            "speed and torque maps, motor time constant) and Bitcraze firmware (arm length, motor "
            "layout). See aeroforge.analyses.multirotor.simulation for what is not modelled."
        ),
        "mass": {"mass": cf.mass(), "cg_struct": [0.0, 0.0, 0.0], "inertia": cf.inertia_body_frd()},
        "controls": [
            {"name": c, "unit": "-", "min": 0.0, "max": 1.0, "tau": tau_m, "default": hover_cmd}
            for c in CONTROLS
        ],
        "elements": [
            {
                "type": "propulsion_table",
                "name": "motors",
                "table": {
                    "schema": "aeroforge.propulsion_table/1",
                    "engines": engines,
                    "provenance": {
                        "source": "Förster 2015 eqs. 3.3-3.5 (crazyflie2_source_data.json)"
                    },
                },
                "throttle_controls": {m[0]: f"cmd_{m[0]}" for m in cf.MOTORS},
            }
        ],
        "provenance": {"module": "aeroforge.analyses.multirotor.simulation"},
    }


def hover_trim(model: dict[str, Any] | str | None = None, altitude: float = 0.0) -> Any:
    """Hover trim (``aeroforge.dynamics.trim``) at zero airspeed."""
    from aeroforge import dynamics as dyn

    return dyn.trim(model or dynamics_model(), {"airspeed": 0.0, "altitude": altitude})


@dataclass
class StepResponse:
    t: np.ndarray
    channels: dict[str, np.ndarray]
    commands: np.ndarray
    """Motor commands (counts) applied over each control period, shape (n, 4)."""
    flags: list[str] = field(default_factory=list)


def open_loop_roll_step(
    delta_counts: float, duration: float = 0.2, dt: float = 1e-3
) -> StepResponse:
    """Differential command step from hover trim: +Δ on the left motors (M3, M4), −Δ on the
    right (M1, M2), giving a positive (right-side-down) roll moment."""
    from aeroforge import dynamics as dyn

    model = dynamics_model()
    du = delta_counts / cf.CMD_FULL
    inputs = {
        c: [{"type": "step", "t0": 0.0, "amplitude": (du if c in ("cmd_m3", "cmd_m4") else -du)}]
        for c in CONTROLS
    }
    tel = dyn.simulate(
        model,
        {
            "initial": {"type": "trim", "spec": {"airspeed": 0.0, "altitude": 0.0}},
            "inputs": inputs,
            "dt": dt,
            "duration": duration,
        },
    )
    names = [
        "p",
        "q",
        "r",
        "phi",
        "theta",
        "psi",
        "L",
        "M",
        "N",
        "thrust",
        *(f"act_{c}" for c in CONTROLS),
    ]
    return StepResponse(
        np.asarray(tel["t"]),
        {k: np.asarray(tel[k]) for k in names},
        np.zeros((0, 4)),
        sorted({n for f in tel.flags for n in _flag_names(int(f))}),
    )


def analytic_roll_step_rate(delta_counts: float, t: np.ndarray) -> np.ndarray:
    """Linear reference for :func:`open_loop_roll_step` (check A7), rad/s.

    Command perturbation ``Δc_i = ±Δ`` through the first-order lag ``τ``; thrust and torque
    linearised at the trim command ``c₀`` (``Δf_i = f'(c₀) Δc_i``, ``Δτ_i = (dτ/df) Δf_i``,
    Förster eqs. 3.3 and 3.5); moment ``ΔM = B Δf`` (allocation effectiveness rows L, M, N);
    angular acceleration ``(J⁻¹ ΔM)_x`` with the full inertia tensor, gyroscopic coupling
    ``ω × Jω`` dropped (second order about hover). With ``k = (J⁻¹ ΔM)_x``:

    ``p(t) = k [t − τ (1 − e^(−t/τ))]``
    """
    from aeroforge.analyses.multirotor.allocation import effectiveness_matrix

    a2, a1, _ = cf.source_data()["values"]["thrust_vs_command"]["coefficients"]
    c0 = cf.command_from_thrust(cf.mass() * G0 / 4)
    dfdc = 2.0 * a2 * c0 + a1
    signs = np.array([-1.0 if c in ("cmd_m1", "cmd_m2") else 1.0 for c in CONTROLS])
    _, b = effectiveness_matrix(cf.rotor_layout())
    dm = b[1:] @ (dfdc * delta_counts * signs)
    i = cf.inertia_body_frd()
    jm = np.array(
        [
            [i["ixx"], -i["ixy"], -i["ixz"]],
            [-i["ixy"], i["iyy"], -i["iyz"]],
            [-i["ixz"], -i["iyz"], i["izz"]],
        ]
    )
    k = float(np.linalg.solve(jm, dm)[0])
    tau = cf.motor_time_constant()
    t = np.asarray(t, float)
    return k * (t - tau * (1.0 - np.exp(-t / tau)))


def _flag_names(bits: int) -> list[str]:
    from aeroforge import dynamics as dyn

    return [n for n, b in dyn.flag_bits().items() if bits & b]


class _PID:
    """pid.c ``pidUpdate``: P on error, D on the measurement, integral clamped (no filters)."""

    def __init__(self, kp: float, ki: float, kd: float, i_limit: float, dt: float) -> None:
        self.kp, self.ki, self.kd, self.i_limit, self.dt = kp, ki, kd, i_limit, dt
        self.integ = 0.0
        self.prev: float | None = None

    def update(self, desired: float, measured: float) -> float:
        err = desired - measured
        deriv = 0.0 if self.prev is None else -(measured - self.prev) / self.dt
        self.prev = measured
        self.integ += err * self.dt
        if self.i_limit != 0:
            self.integ = min(max(self.integ, -self.i_limit), self.i_limit)
        return self.kp * err + self.ki * self.integ + self.kd * deriv


class FirmwarePID:
    """Crazyflie cascaded attitude/rate PID with the legacy mixer (module docs).

    ``step(phi, theta, psi, p, q, r)`` takes FRD angles (rad) and rates (rad/s) and returns the
    four motor commands (counts, before the [0, 65535] cap) for M1..M4.
    """

    def __init__(self, thrust_counts: float, dt: float = DT_CONTROL) -> None:
        g = cf.source_data()["values"]["attitude_pid"]
        self.thrust = thrust_counts
        self.att = {a: _PID(**g[a], dt=dt) for a in ("roll", "pitch", "yaw")}
        self.rate = {a: _PID(**g[f"{a}_rate"], dt=dt) for a in ("roll", "pitch", "yaw")}
        self.setpoint = {"roll": 0.0, "pitch": 0.0, "yaw": 0.0}
        """Attitude setpoints, degrees, firmware conventions (roll right-down, pitch nose-up,
        yaw counter-clockwise from above)."""

    def step(
        self, phi: float, theta: float, psi: float, p: float, q: float, r: float
    ) -> np.ndarray:
        d = math.degrees
        meas_att = {"roll": d(phi), "pitch": d(theta), "yaw": -d(psi)}
        meas_rate = {"roll": d(p), "pitch": d(q), "yaw": -d(r)}
        out = {}
        for a in ("roll", "pitch", "yaw"):
            rate_des = self.att[a].update(self.setpoint[a], meas_att[a])
            u = self.rate[a].update(rate_des, meas_rate[a])
            out[a] = min(max(u, -32767.0), 32767.0)
        rr, pp, yy = out["roll"] / 2.0, out["pitch"] / 2.0, -out["yaw"]
        t = self.thrust
        return np.array([t - rr + pp + yy, t - rr - pp - yy, t + rr - pp + yy, t + rr + pp - yy])


def _state_from(tel: Any, i: int = -1) -> list[float]:
    names = ["pN", "pE", "pD", "u", "v", "w", "q0", "q1", "q2", "q3", "p", "q", "r"]
    return [float(tel[n][i]) for n in names] + [float(tel[f"act_{c}"][i]) for c in CONTROLS]


def closed_loop_attitude_step(
    axis: str = "roll",
    step_deg: float = 2.0,
    duration: float = 1.0,
    substeps: int = 2,
) -> StepResponse:
    """Nonlinear 6-DOF with the firmware PID closed at 500 Hz: attitude step on ``axis``.

    The rigid body is integrated by the dynamics core (RK4, ``substeps`` steps per control
    period) between controller updates; commands are held over each period (zero-order hold,
    as on the vehicle) and capped to [0, 65535].
    """
    from aeroforge import dynamics as dyn

    model = dyn.load_model(dynamics_model())
    tr = hover_trim(model)
    t_cmd = float(np.mean(list(tr.controls.values()))) * cf.CMD_FULL
    ctl = FirmwarePID(t_cmd)
    ctl.setpoint[axis] = step_deg
    state = [float(v) for v in tr.state]
    rows: dict[str, list[float]] = {k: [] for k in ("t", "phi", "theta", "psi", "p", "q", "r")}
    cmds = []
    flags: set[str] = set()
    t = 0.0
    n = round(duration / DT_CONTROL)
    for _ in range(n):
        q0, q1, q2, q3 = state[6:10]
        phi = math.atan2(2 * (q0 * q1 + q2 * q3), 1 - 2 * (q1 * q1 + q2 * q2))
        theta = math.asin(max(-1.0, min(1.0, 2 * (q0 * q2 - q3 * q1))))
        psi = math.atan2(2 * (q0 * q3 + q1 * q2), 1 - 2 * (q2 * q2 + q3 * q3))
        p, q, r = state[10:13]
        for k, v in (
            ("t", t),
            ("phi", phi),
            ("theta", theta),
            ("psi", psi),
            ("p", p),
            ("q", q),
            ("r", r),
        ):
            rows[k].append(v)
        m = np.clip(ctl.step(phi, theta, psi, p, q, r), 0.0, float(cf.CMD_FULL))
        cmds.append(m)
        tel = dyn.simulate(
            model,
            {
                "initial": {
                    "type": "state",
                    "state": state,
                    "controls": {
                        c: float(v) / cf.CMD_FULL for c, v in zip(CONTROLS, m, strict=True)
                    },
                },
                "dt": DT_CONTROL / substeps,
                "duration": DT_CONTROL,
            },
        )
        for f in tel.flags:
            flags.update(_flag_names(int(f)))
        state = _state_from(tel)
        t += DT_CONTROL
    return StepResponse(
        np.asarray(rows.pop("t")),
        {k: np.asarray(v) for k, v in rows.items()},
        np.asarray(cmds),
        sorted(flags),
    )


def linear_closed_loop_attitude_step(
    axis: str = "roll", step_deg: float = 2.0, duration: float = 1.0
) -> StepResponse:
    """The same loop on the linearised plant (``aeroforge.dynamics.linearize`` about hover,
    actuators included), discretised exactly by zero-order hold at 500 Hz, with the identical
    :class:`FirmwarePID` code (check A8)."""
    from scipy.linalg import expm

    from aeroforge import dynamics as dyn

    model = dynamics_model()
    lin = dyn.linearize(model, {"airspeed": 0.0, "altitude": 0.0}, {"include_actuators": True})
    sys_ = lin.full
    a, b = sys_.A, sys_.B
    ns, ni = a.shape[0], b.shape[1]
    mexp = np.zeros((ns + ni, ns + ni))
    mexp[:ns, :ns] = a * DT_CONTROL
    mexp[:ns, ns:] = b * DT_CONTROL
    e = expm(mexp)
    ad, bd = e[:ns, :ns], e[:ns, ns:]
    idx = {nm: i for i, nm in enumerate(sys_.state_names)}
    order = [sys_.input_names.index(c) for c in CONTROLS]
    u0 = np.asarray(sys_.u0)[order] * cf.CMD_FULL
    ctl = FirmwarePID(float(np.mean(u0)))
    ctl.setpoint[axis] = step_deg
    x = np.zeros(ns)
    rows: dict[str, list[float]] = {k: [] for k in ("t", "phi", "theta", "psi", "p", "q", "r")}
    cmds = []
    for k in range(round(duration / DT_CONTROL)):
        vals = {nm: float(x[idx[nm]]) for nm in ("phi", "theta", "psi", "p", "q", "r")}
        rows["t"].append(k * DT_CONTROL)
        for nm, v in vals.items():
            rows[nm].append(v)
        m = np.clip(ctl.step(**vals), 0.0, float(cf.CMD_FULL))
        cmds.append(m)
        du = np.zeros(ni)
        du[order] = m / cf.CMD_FULL - u0 / cf.CMD_FULL
        x = ad @ x + bd @ du
    return StepResponse(
        np.asarray(rows.pop("t")), {k: np.asarray(v) for k, v in rows.items()}, np.asarray(cmds)
    )
